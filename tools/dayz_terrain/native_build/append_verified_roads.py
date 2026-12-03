#!/usr/bin/env python3
"""Append independently checked native roads to an existing editable Berlin world."""

import argparse
import csv
from hashlib import sha256
import math
from mmap import ACCESS_READ, mmap
from pathlib import Path
import re
from shutil import copyfile
from struct import pack, unpack
import subprocess
from tempfile import TemporaryDirectory

from package_catalog import BuildError, checked_file, file_sha256, model_paths, read_json, require_new, write_json
from verify_city_wrp import IDENTITY, objects, prefix_end, require


ROAD_PREFIX = "riffy/berlinfull/models/streets"
ROAD_NAME = re.compile(r"berlin_road_[a-z0-9_]+")
WRP_END_BYTES = 56


def terrain_digest(path):
    with checked_file(path).open("rb") as file, mmap(file.fileno(), 0, access=ACCESS_READ) as data:
        return sha256(memoryview(data)[:prefix_end(data)]).hexdigest()


def road_models(proof, output, existing):
    require(proof["format"] == "berlin-street-native-odol-1"
            and proof["status"] == "verified_exact_native_road_models"
            and proof["world"] == "berlinfull"
            and proof["protonExit"] == proof["windowsCompilerExit"] == 0
            and proof["verifiedModelCount"] == len(proof["models"]) > 0,
            "Expected a successful native road verification")
    seen = set(existing)
    models = []
    for row in proof["models"]:
        name, model, anchor = row["name"], row["model"], row["dayzXYZ"]
        require(ROAD_NAME.fullmatch(name) and model == f"{ROAD_PREFIX}/{name}.p3d" and model not in seen,
                f"Invalid or repeated road model: {model}")
        require(row["modelCenter"] == [0, 0, 0] and len(anchor) == 3 and all(map(math.isfinite, anchor))
                and row["resolution0Faces"] == row["roadwayFaces"] > 0 and row["geometryFaces"] == 0,
                f"Invalid verified road properties: {model}")
        native = checked_file(output / f"{name}.p3d")
        with native.open("rb") as file:
            require(file.read(4) == b"ODOL" and file_sha256(native) == row["odolSha256"],
                    f"Changed native road: {native}")
        seen.add(model)
        models.append((row, native))
    return models


def verify_append(base, combined, models, count):
    with (base.open("rb") as src, combined.open("rb") as dst,
          mmap(src.fileno(), 0, access=ACCESS_READ) as before, mmap(dst.fileno(), 0, access=ACCESS_READ) as after):
        end = len(before) - WRP_END_BYTES
        with memoryview(before) as earlier, memoryview(after) as latest:
            require(earlier[:end] == latest[:end] and earlier[end:] == latest[-WRP_END_BYTES:],
                    "Existing WRP records or terminator changed during road append")
        scanned = maximum = 0
        for object_id, _, _, _ in objects(before, prefix_end(before)):
            scanned += 1
            maximum = max(maximum, object_id)
        require(scanned == count, "Base WRP object count differs from its receipt")
        for index, (record, (row, _)) in enumerate(zip(objects(after, end), models, strict=True), 1):
            object_id, model, pose, _ = record
            anchor = unpack("<3f", pack("<3f", *row["dayzXYZ"]))
            require(object_id == maximum + index and model == row["model"] and pose == (*IDENTITY, *anchor),
                    f"Native road transform differs from verified position: {row['model']}")


def compose(args):
    base = args.base / "berlinfull.wrp"
    receipt = read_json(args.base / "verified-world.json")
    proof = read_json(args.road_proof)
    prefix_hash = terrain_digest(base)
    require(file_sha256(base) == receipt["editableWrpSha256"]
            and file_sha256(checked_file(args.road_terrain)) == proof["terrainSha256"]
            and terrain_digest(args.road_terrain) == prefix_hash == receipt["preservedTerrainAndMaterialPrefixSha256"],
            "Road survey and editable world do not share the verified terrain and materials")
    existing = args.base / "world-models.txt"
    require(file_sha256(checked_file(existing)) == receipt["worldModelsSha256"], "Changed base model inventory")
    existing_models = set(model_paths(existing))
    models = road_models(proof, args.road_models, existing_models)
    target = args.output.parent.resolve(strict=True) / args.output.name
    require_new(target)
    with TemporaryDirectory(prefix="berlin-verified-roads-", dir=target.parent) as temp:
        stage = Path(temp) / "build"
        model_root = stage / "road-assets"
        native_dir = model_root / ROAD_PREFIX
        native_dir.mkdir(parents=True)
        placements = stage / "roads.tsv"
        with placements.open("x", newline="", encoding="utf-8") as file:
            writer = csv.writer(file, delimiter="\t", lineterminator="\n")
            writer.writerow(["id", "model", "x", "y", "z", "yaw", "scale", "height"])
            for row, native in models:
                copyfile(native, native_dir / native.name)
                require(file_sha256(native_dir / native.name) == row["odolSha256"],
                        f"Changed copy: {native.name}")
                writer.writerow([row["name"], row["model"], *row["dayzXYZ"], 0, 1, ""])
        plan = stage / "road-plan.json"
        write_json(plan, {"version": 1, "source_wrp_sha256": receipt["editableWrpSha256"],
                          "remove_ids": [], "placements": [placements.name]})
        combined = stage / "berlinfull.wrp"
        subprocess.run([args.importer, "compose", base, plan, model_root, combined], check=True)
        verify_append(base, combined, models, receipt["editableObjectCount"])
        references = stage / "world-models.txt"
        subprocess.run([args.importer, "world-models", combined, references], check=True)
        added = {row["model"]: row["odolSha256"] for row, _ in models}
        require(set(model_paths(references)) == existing_models | added.keys(), "Unexpected combined model inventory")
        write_json(stage / "added-road-package-hashes.json", added)
        write_json(stage / "verified-world.json", {
            **receipt, "format": "berlin-surveyed-road-extension-world-1",
            "sourceWrpSha256": receipt["editableWrpSha256"], "editableWrpSha256": file_sha256(combined),
            "editableObjectCount": receipt["editableObjectCount"] + len(models),
            "surveyedRoadModels": receipt["surveyedRoadModels"] + len(models),
            "previousWorldProofSha256": file_sha256(args.base / "verified-world.json"),
            "verifiedAdditionalRoadModelsSha256": file_sha256(args.road_proof),
            "worldModelsSha256": file_sha256(references),
        })
        require_new(target)
        stage.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "road_terrain", "road_proof", "road_models", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--importer", required=True, type=Path)
    args = parser.parse_args()
    try:
        compose(args)
    except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Cannot append native Berlin roads: {error}\n")


if __name__ == "__main__":
    main()
