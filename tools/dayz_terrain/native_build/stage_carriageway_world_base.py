#!/usr/bin/env python3
"""Install the four verified Zehlendorf carriageway replacements into a fresh Charlottenburg compiler base."""

import argparse
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from append_verified_roads import checked_replacements, road_models, terrain_digest
from assemble_staged_city_world import compiler_inputs, copy_tree
from city_shards import digest, read_compiler_receipt
from package_catalog import ROOT, BuildError, model_paths, read_json, require_new, write_json
from stage_avus_world_base import replace_native_asset, seal_compiler_seed
from stage_fischerhuettenweg_native import anchored_records


def verify_inputs(predecessor, world, overlay, roads):
    previous_receipt = predecessor / "proof.json"
    previous = read_json(previous_receipt)
    seed = predecessor / "compiler-seed"
    seed_receipt = read_json(predecessor / "compiler-seed-proof.json")
    require_world = world / "berlinfull.wrp"
    world_receipt = world / "verified-world.json"
    original = read_json(world_receipt)
    checked = read_json(overlay / "verified-world.json")
    inventory = world / "world-models.txt"
    if (previous["editableWrpSha256"] != original["editableWrpSha256"]
            or previous["replacedSidewalkModels"] != 21
            or seed_receipt["format"] != "berlin-relocated-verified-compiler-seed-1"
            or seed_receipt["assetBaseProofSha256"] != digest(previous_receipt)
            or seed_receipt["compilerSeedInputsSha256"] != digest(seed / "inputs.sha256")
            or checked["format"] != "berlin-surveyed-road-extension-world-1"
            or checked["previousWorldProofSha256"] != digest(world_receipt)
            or checked["editableObjectCount"] != original["editableObjectCount"]
            or checked["editableWrpSha256"] != checked["sourceWrpSha256"]
            or not (checked["editableWrpSha256"] == original["editableWrpSha256"]
                    == digest(require_world) == digest(overlay / "berlinfull.wrp"))
            or not (checked["worldModelsSha256"] == original["worldModelsSha256"]
                    == digest(inventory) == digest(overlay / "world-models.txt"))):
        raise BuildError("The four replacement roads must preserve the pinned Charlottenburg seed and 21 sidewalk repairs")

    proof_file = roads / "native-proof.json"
    compiler_ready = roads / "compiler-ready-proof.json"
    native, source = read_json(proof_file), read_json(compiler_ready)
    mask = roads / "carriageway-mask-patch.json"
    build = roads / "compile-input"
    manifest = build / "src/manifest.json"
    native_receipt = read_compiler_receipt(build, shared=True)
    if (checked["verifiedAdditionalRoadModelsSha256"] != digest(proof_file)
            or not (checked["roadMaskPatchSha256"] == source["replacementPatchSha256"] == digest(mask))
            or source["editableWrpSha256"] != original["editableWrpSha256"]
            or not (source["compilerRoadSourceManifestSha256"] == native["sourceManifestSha256"] == digest(manifest))
            or not (source["compilerInputsSha256"] == native["compilerInputsSha256"] == native_receipt.input_sha)
            or native["compilerOutputsSha256"] != native_receipt.output_sha
            or native["terrainSha256"] != original["editableWrpSha256"]
            or terrain_digest(require_world) != original["preservedTerrainAndMaterialPrefixSha256"]):
        raise BuildError("The native carriageway result has different reviewed terrain, mesh or compiler evidence")
    paths = checked_replacements(mask, manifest, native, set(model_paths(inventory)))
    exact_input = Path(original["roadRepairExactInput"]["path"])
    if digest(exact_input) != original["roadRepairExactInput"]["sha256"]:
        raise BuildError("The Charlottenburg carriageway building holds changed")
    holds = read_json(exact_input)["carriagewayHold"]
    models = road_models(native, build / "output", set())
    hashes = read_json(overlay / "replaced-road-package-hashes.json")
    expected_outputs = {path: model["odolSha256"] for model, path in models}
    if (len(paths) != 4 or paths != holds.keys() or paths != hashes.keys() or paths != source["records"].keys()
            or hashes != {model["model"]: model["odolSha256"] for model, _ in models}
            or expected_outputs != native_receipt.outputs
            or any(not path.startswith(ROOT + "/models/streets/berlin_road_carriageway_") for path in paths)):
        raise BuildError("The replacement set differs from the four held carriageways")
    anchors = anchored_records(require_world, paths)
    pins = compiler_inputs(seed)
    bindings = {}
    for model, compiled in models:
        path, new = model["model"], model["odolSha256"]
        record = source["records"][path]
        held = holds[path]
        object_id, coordinates, raw = anchors[path]
        key = Path("project", path)
        previous_sha = pins[key]
        if (object_id != held["wrpId"]
                or not (coordinates == tuple(held["roadDayzAnchor"]) == tuple(model["dayzXYZ"])
                        == tuple(record["unchangedAnchorDayzXYZ"]))
                or not (record["modelMlodSha256"] == model["mlodSha256"] == native_receipt.inputs.get(build / key))
                or digest(overlay / "road-assets" / path) != new or previous_sha == new):
            raise BuildError(f"Changed placement, source or published bytes for {path}")
        bindings[path] = {"wrpId": object_id, "storedDayzXYZ": coordinates,
                          "rawRecordSha256": sha256(raw).hexdigest(),
                          "previousOdolSha256": previous_sha, "verifiedOdolSha256": new,
                          "verifiedRoadwayFaces": model["roadwayFaces"]}
    return previous, models, bindings, {"nativeCarriagewayProofSha256": digest(proof_file),
                                       "carriagewayCompilerReadyProofSha256": digest(compiler_ready),
                                       "carriagewayOverlayProofSha256": digest(overlay / "verified-world.json")}


def stage(args):
    target = args.output.resolve()
    require_new(target)
    predecessor, world, overlay, roads = (path.resolve(strict=True) for path in
                                           (args.predecessor, args.world, args.overlay, args.roads))
    prior, models, bindings, evidence = verify_inputs(predecessor, world, overlay, roads)
    previous_seed = predecessor / "compiler-seed"
    with TemporaryDirectory(prefix="berlin-carriageway-base-", dir=target.parent) as temp:
        base = Path(temp, "base")
        base.mkdir()
        compiler = base / "compiler-seed"
        compiler.mkdir()
        for folder in ("Binarize", "compat", "project"):
            copy_tree(previous_seed / folder, compiler / folder)
        terrain = base / "terrain-assets"
        copy_tree(predecessor / "terrain-assets", terrain)
        for model, compiled in models:
            path = model["model"]
            binding = bindings[path]
            replace_native_asset(compiler, terrain, path, compiled, binding["previousOdolSha256"], binding["verifiedOdolSha256"])
        replacements = {path: row["verifiedOdolSha256"] for path, row in bindings.items()}
        pins = seal_compiler_seed(previous_seed, compiler, target / "compiler-seed", {}, replacements)
        proof = base / "proof.json"
        write_json(proof, {**prior, **pins, **evidence, "scope": "charlottenburg-native-carriageway-replacement-base",
                           "previousAssetBaseProofSha256": digest(predecessor / "proof.json"),
                           "replacedCarriagewayModels": len(bindings), "carriagewayBindings": bindings})
        write_json(base / "compiler-seed-proof.json",
                   {**pins, "format": "berlin-relocated-verified-compiler-seed-1",
                    "assetBaseProofSha256": digest(proof)})
        require_new(target)
        base.rename(target)
    print(f"Sealed {len(bindings)} native carriageway replacements without changing the editable WRP.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("predecessor", "world", "overlay", "roads", "output"):
        parser.add_argument("--" + field, type=Path, required=True)
    try:
        stage(parser.parse_args())
    except (BuildError, KeyError, OSError, TypeError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Carriageway compiler base: {error}\n")


if __name__ == "__main__":
    main()
