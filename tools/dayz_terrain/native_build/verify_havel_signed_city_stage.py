#!/usr/bin/env python3
"""Verify that the next Havel compiler inputs differ only by their signed city additions."""

import argparse
from pathlib import Path

from assemble_staged_city_world import compiler_inputs
from package_catalog import read_json, require_new, write_json
from verify_city_wrp import digest, require


WORLD_PROOF = Path("dependency-artifacts/verified-world.json")
WRP = Path("project/riffy/berlinfull/berlinfull.wrp")
MODELS = Path("world-models.txt")


def new_inputs(groups):
    models, configs, dependencies = {}, {}, {}
    for group in groups:
        descriptor = group["index"]
        index = Path(descriptor["path"])
        signature_proof = Path(group["signedShardProof"]["path"])
        require(digest(index) == descriptor["sha256"]
                and digest(signature_proof) == group["signedShardProof"]["sha256"], "Changed signed tile proofs")
        shard = index.parents[1]
        doc = read_json(index)
        parent = Path("dependency-artifacts/by-index", descriptor["sha256"])
        require({tile["tile"] for tile in doc["tiles"]} == group["tiles"].keys(), "Changed indexed tile membership")
        dependencies.update({parent / path.name: digest(path) for path in (index, signature_proof)})
        keys = set()
        for tile in doc["tiles"]:
            archive = tile["package"]["archive"]
            pbo = shard / "verified" / archive
            signature, = sorted(pbo.parent.glob(archive + ".*.bisign"))
            key = shard / (signature.name[len(archive) + 1:-len(".bisign")] + ".bikey")
            keys.add(key)
            require(digest(pbo) == group["tiles"][tile["tile"]]["archiveSha256"], "Changed signed city tile archive")
            dependencies.update({parent / path.name: digest(path) for path in (pbo, signature)})
            configs[Path("project", tile["package"]["prefix"], "config.bin")] = tile["configSha256"]
            models.update({Path("project", row["path"]): row["odolSha256"] for row in tile["models"]})
        require(len(keys) == 1, "A new signed group must use one verified public key")
        key, = keys
        dependencies[parent / key.name] = digest(key)
    return models, configs, dependencies


def verify(args):
    previous, stage, source = args.previous, args.stage, args.source
    require_new(args.output)
    inherited, current = (compiler_inputs(path) for path in (previous, stage))
    world = read_json(source / "verified-world.json")
    old_world = read_json(previous / WORLD_PROOF)
    prior_groups = old_world["signedTileIndexes"]
    signed_groups = world["signedTileIndexes"]
    original_pair = world["format"] == "berlin-havel-two-signed-city-editable-world-1"
    added_groups = signed_groups[len(prior_groups):]
    require((original_pair or world["format"] == "berlin-havel-additive-signed-city-world-1")
            and world["sourceWrpSha256"] == old_world["editableWrpSha256"] == inherited[WRP]
            and signed_groups[:len(prior_groups)] == prior_groups and added_groups
            and world["previousWorldProofSha256"] == inherited[WORLD_PROOF],
            "Use a frozen Havel predecessor and its independently reviewed additive city descendant")
    seed = args.asset_base / "compiler-seed"
    seed_proof = args.asset_base / "compiler-seed-proof.json"
    require(digest(args.asset_base / "proof.json") == world["previousAssetBaseProofSha256"]
            and digest(seed / "inputs.sha256") == world["previousAssetSeedInputsSha256"]
            == read_json(seed_proof)["compilerSeedInputsSha256"], "Changed immutable Havel native assets")
    models, configs, dependencies = new_inputs(added_groups)
    expected = {**models, **configs, **dependencies}
    require(current.keys() - inherited.keys() == expected.keys() and inherited.keys() <= current.keys()
            and all(current[path] == sha for path, sha in expected.items()),
            "Staged native city assets, configs or signed dependencies differ from the exact published indexes")
    changed = {path for path in inherited if inherited[path] != current[path]}
    require(changed == {WORLD_PROOF, WRP, MODELS},
            f"Unexpected changes to previous Havel compiler inputs: {sorted(map(str, changed))}")
    for path in (WRP, WORLD_PROOF, MODELS):
        require(digest(stage / path) == current[path], f"Staged file bytes changed: {path}")
    require(current[WRP] == world["editableWrpSha256"] and current[MODELS] == world["worldModelsSha256"]
            and current[WORLD_PROOF] == digest(source / "verified-world.json")
            and world["scopedTerrainEquivalenceSha256"] == digest(source / "terrain-equivalence-proof.json")
            and not any((stage / "output").iterdir()) and not any(stage.glob("binarize-direct.*")),
            "Wrong Havel terrain source, model inventory or compiler output state")
    for relative, link in (("project/binarize", stage / "Binarize"), ("compat/pfx/dosdevices/p:", stage / "project"),
                           ("compat/pfx/dosdevices/z:", stage)):
        handle = stage / relative
        require(handle.is_symlink() and handle.resolve(strict=True) == link, f"Wrong compiler drive alias: {relative}")
    write_json(args.output, {
        "format": ("berlin-havel-24-signed-city-whole-world-compiler-ready-1" if original_pair
                   else "berlin-havel-additive-signed-city-whole-world-compiler-ready-1"),
        "stageDirectory": str(stage),
        "compilerInputsSha256": digest(stage / "inputs.sha256"),
        "previousCompilerInputsSha256": digest(previous / "inputs.sha256"),
        "compilerSeedInputsSha256": world["previousAssetSeedInputsSha256"],
        "compilerSeedProofSha256": digest(seed_proof),
        "pinnedInputCount": len(current), "inheritedUnchangedInputCount": len(inherited) - len(changed),
        "newVerifiedModels": {path.as_posix(): value for path, value in models.items()},
        "newVerifiedConfigs": {path.as_posix(): value for path, value in configs.items()},
        "newSignedDependencyFiles": {path.as_posix(): value for path, value in dependencies.items()},
        "changedPredecessorInputs": {path.as_posix(): {"old": inherited[path], "new": current[path]} for path in sorted(changed)},
        "editableObjectCount": world["editableObjectCount"], "editableWrpSha256": world["editableWrpSha256"],
        "stagedWorldProofSha256": current[WORLD_PROOF],
        "scopedTerrainEquivalenceSha256": world["scopedTerrainEquivalenceSha256"],
        "editableTerrainAndMaterialPrefixSha256": world["terrainAndMaterialPrefixSha256"],
        "worldModelIndexSha256s": world["modelIndexSha256s"], "signedTiles": sum(len(group["tiles"]) for group in signed_groups),
        "emptyOutputVerified": True, "nativeCompilerRun": False,
    })
    print(f"Verified {len(current):,} pins and {len(configs)} signed tile additions. Existing Havel assets remain exact.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("previous", "stage", "source", "asset-base", "output"):
        parser.add_argument("--" + field, type=lambda value: Path(value).resolve(), required=True)
    verify(parser.parse_args())


if __name__ == "__main__":
    main()
