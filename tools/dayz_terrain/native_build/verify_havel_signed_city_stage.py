#!/usr/bin/env python3
"""Verify that the 24-tile Havel compiler inputs differ only by the two signed city additions."""

import argparse
from pathlib import Path

from assemble_staged_city_world import compiler_inputs
from package_catalog import read_json, require_new, write_json
from verify_city_wrp import digest, require


WORLD_PROOF = Path("dependency-artifacts/verified-world.json")
WRP = Path("project/riffy/berlinfull/berlinfull.wrp")
MODELS = Path("world-models.txt")


def new_inputs(world):
    models, configs, dependencies = {}, {}, {}
    for group in world["signedTileIndexes"][-2:]:
        descriptor = group["index"]
        index = Path(descriptor["path"])
        signature_proof = Path(group["signedShardProof"]["path"])
        require(digest(index) == descriptor["sha256"]
                and digest(signature_proof) == group["signedShardProof"]["sha256"], "Changed signed tile proofs")
        shard = index.parents[1]
        doc = read_json(index)
        require(len(doc["tiles"]) == 1, "The new Havel groups must bind exactly one native tile each")
        tile = doc["tiles"][0]
        archive = tile["package"]["archive"]
        pbo = shard / "verified" / archive
        signature, = sorted(pbo.parent.glob(archive + ".*.bisign"))
        key = shard / (signature.name[len(archive) + 1:-len(".bisign")] + ".bikey")
        require(digest(pbo) == group["tiles"][tile["tile"]]["archiveSha256"], "Changed signed city tile archive")
        parent = Path("dependency-artifacts/by-index", descriptor["sha256"])
        dependencies.update({parent / path.name: digest(path) for path in (index, signature_proof, pbo, signature, key)})
        configs[Path("project", tile["package"]["prefix"], "config.bin")] = tile["configSha256"]
        models.update({Path("project", row["path"]): row["odolSha256"] for row in tile["models"]})
    require(len(models) == 106 and len(configs) == 2 and len(dependencies) == 10,
            "The two signed groups must add 106 ODOLs, two configs and ten signed dependency files")
    return models, configs, dependencies


def verify(args):
    previous, stage, source = args.previous, args.stage, args.source
    require_new(args.output)
    inherited, current = (compiler_inputs(path) for path in (previous, stage))
    world = read_json(source / "verified-world.json")
    old_world = read_json(previous / WORLD_PROOF)
    require(world["format"] == "berlin-havel-two-signed-city-editable-world-1"
            and world["sourceWrpSha256"] == old_world["editableWrpSha256"] == inherited[WRP]
            and world["signedTileIndexes"][:7] == old_world["signedTileIndexes"]
            and len(world["signedTileIndexes"]) == 9
            and len(inherited) == 12285 and world["editableObjectCount"] == 299514,
            "Use the frozen 22-tile predecessor and independently checked 24-tile source")
    seed = args.asset_base / "compiler-seed"
    seed_proof = args.asset_base / "compiler-seed-proof.json"
    require(digest(args.asset_base / "proof.json") == world["previousAssetBaseProofSha256"]
            and digest(seed / "inputs.sha256") == world["previousAssetSeedInputsSha256"]
            == read_json(seed_proof)["compilerSeedInputsSha256"], "Changed immutable Havel native assets")
    models, configs, dependencies = new_inputs(world)
    expected = {**models, **configs, **dependencies}
    require(current.keys() - inherited.keys() == expected.keys() and inherited.keys() <= current.keys()
            and all(current[path] == sha for path, sha in expected.items()),
            "Staged native city assets, configs or signed dependencies differ from the exact published indexes")
    changed = {path for path in inherited if inherited[path] != current[path]}
    require(changed == {WORLD_PROOF, WRP, MODELS} and len(current) == 12403,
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
        "format": "berlin-havel-24-signed-city-whole-world-compiler-ready-1",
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
        "worldModelIndexSha256s": world["modelIndexSha256s"], "signedTiles": 24,
        "emptyOutputVerified": True, "nativeCompilerRun": False,
    })
    print("Verified 12,403 pins, exactly two signed tile additions, and no existing Havel asset change.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("previous", "stage", "source", "asset-base", "output"):
        parser.add_argument("--" + field, type=lambda value: Path(value).resolve(), required=True)
    verify(parser.parse_args())


if __name__ == "__main__":
    main()
