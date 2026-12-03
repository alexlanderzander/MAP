#!/usr/bin/env python3
"""Prepare only the sealed Fischerhüttenweg bridge group and road replacements."""

import argparse
from mmap import ACCESS_READ, mmap
from pathlib import Path
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory

from city_shards import check_magic, digest
from package_catalog import model_paths, read_json, require_new, write_json
from stage_avus_native import INPUT_FORMAT, relocate_pins, stage_bridges
from stage_road_group import stage as stage_roads
from verify_city_wrp import IDENTITY, objects, prefix_end, require


def anchored_records(path, watched):
    found = {}
    with path.open("rb") as file, mmap(file.fileno(), 0, access=ACCESS_READ) as wrp:
        for identifier, model, pose, raw in objects(wrp, prefix_end(wrp)):
            if model in watched:
                require(model not in found and pose[:9] == IDENTITY, f"Unexpected or duplicate surveyed placement: {model}")
                found[model] = (identifier, pose[9:], raw)
    require(found.keys() == watched, "A verified native input is missing from the editable WRP")
    return found


def prepare(args):
    output = args.output.resolve()
    require_new(output)
    world, base = args.world / "berlinfull.wrp", args.previous_world / "berlinfull.wrp"
    wrapped = args.world / "verified-world.json"
    proof = read_json(wrapped)
    independent_path = args.world / "placed-readback.json"
    independent = read_json(independent_path)
    require(proof["format"] == "berlin-avus-fischerhuettenweg-editable-world-1" and proof["world"] == "berlinfull"
            and proof["patchedRoadBlock"] == "r0017-c0011" and digest(world) == proof["editableWrpSha256"]
            and digest(base) == proof["sourceWrpSha256"] and independent["wrpProofSha256"] == digest(wrapped)
            and independent["editableWrpSha256"] == proof["editableWrpSha256"]
            and len(independent["actualMlodRoadwayJoins"]) == 30,
            "The Fischerhüttenweg input differs from its sealed editable-world readback")
    require(digest(args.world / "world-models.txt") == proof["worldModelsSha256"], "The sealed model inventory changed")
    bridge_set = set(proof["addedPlacements"])
    road_set = set(proof["roadAssetHashes"])
    require(len(bridge_set) == 4 and len(road_set) == 7 and bridge_set.isdisjoint(road_set)
            and bridge_set | road_set <= set(model_paths(args.world / "world-models.txt")),
            "Unexpected Fischer-only model membership")
    current = anchored_records(world, bridge_set | road_set)
    prior = anchored_records(base, road_set)
    require(all(current[path][2] == raw for path, (_, _, raw) in prior.items()),
            "An existing ordinary road anchor changed during Fischerhüttenweg composition")
    for path in bridge_set:
        actual = current[path]
        row = proof["addedPlacements"][path]
        require(actual[0] == row["wrpId"] and list(actual[1]) == row["storedDayzXYZ"], f"Changed Fischer bridge anchor: {path}")

    replacement_path = args.world / "junction-source-mlod/manifest.json"
    replacement = read_json(replacement_path)
    require(replacement["sourceManifestSha256"] == proof["replacedRoadSourceMeshSha256"]
            == digest(args.world / "junction-replacement-mesh.json")
            and {row["model"] for row in replacement["tiles"]} == road_set and len(replacement["tiles"]) == len(road_set),
            "The regular-road MLODs do not match the final junction source proof")
    with TemporaryDirectory(prefix="berlin-fischerhuettenweg-source-", dir=output.parent) as temp:
        root = Path(temp, "build")
        root.mkdir()
        block = Path(temp, "r0017-c0011")
        (block / "models").mkdir(parents=True)
        for row in replacement["tiles"]:
            path = row["model"]
            require(row["file"] == f"models/{Path(path).name}", f"Invalid road source path {path}")
            source = args.world / "source-models" / path
            require(row["sha256"] == proof["roadAssetHashes"][path] == digest(source), f"Changed road source {path}")
            require(tuple(row["dayzXYZ"]) == current[path][1], f"Native road source anchor changed: {path}")
            check_magic(source, b"MLOD")
            copyfile(source, block / row["file"])
        copyfile(replacement_path, block / "manifest.json")
        stage_roads(args.seed, root / "roads", [block])
        groups = {name: args.crossing_sources / name for name in ("highway-mlod", "lower-mlod", "railway-mlod")}
        groups["ties-mlod"] = args.tie_mlod
        bridges = stage_bridges(args.world, proof, args.seed, args.crossing_sources, root / "bridges", exports=groups)
        require(bridges.keys() == bridge_set, "Bridge compiler inputs differ from the sealed four-model set")
        pins = {name: relocate_pins(root / name, output / name) for name in ("roads", "bridges")}
        write_json(root / "compiler-input-proof.json", {
            "format": INPUT_FORMAT, "scope": "fischerhuettenweg-overlay-only", "editableWrpSha256": proof["editableWrpSha256"],
            "editableProofSha256": digest(wrapped), "placedReadbackSha256": digest(independent_path),
            "roads": sorted(road_set), "bridges": bridges, "compilerInputsSha256": pins,
            "roadAnchorsPreservedByteForByte": {path: {"wrpId": prior[path][0], "storedDayzXYZ": prior[path][1]} for path in sorted(road_set)},
            "bridgeAnchors": {path: {"wrpId": current[path][0], "storedDayzXYZ": current[path][1]} for path in sorted(bridge_set)},
        })
        require_new(output)
        root.rename(output)
    for group in ("roads", "bridges"):
        subprocess.run(["sha256sum", "--strict", "--quiet", "--check", str(output / group / "inputs.sha256")], check=True)
    print("Prepared 4 bridge models and 7 surveyed road replacements. Both compiler output directories are fresh.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("world", "previous-world", "crossing-sources", "tie-mlod", "seed", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    prepare(parser.parse_args())


if __name__ == "__main__":
    main()
