#!/usr/bin/env python3
"""Append the verified stock and custom Wannsee water cohort to an editable WRP."""

import argparse
import csv
import json
import math
from mmap import ACCESS_READ, mmap
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

from audit_wannsee_candidate import STOCK_MODEL
from prepare_surface import digest, json_file

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_build"))
from verify_city_wrp import canonical, objects, odol_bounds, prefix_end, require


STOCK_SHA256 = "83fdabb338ab006016581ce2f05f4facfc12721de73e10e420cace2eb44dc4f4"


def rows(path):
    with path.open(newline="", encoding="utf-8") as source:
        return list(csv.DictReader(source, delimiter="\t"))


def transform_key(values):
    return struct.pack("<12f", *(0. if value == 0. else value for value in values))


def pose(row, model_center):
    scale = float(row["scale"])
    xyz = tuple(float(row[field]) for field in ("x", "y", "z"))
    require(scale in (0.5, 1.) and float(row["yaw"]) == 0.
            and all(map(math.isfinite, xyz)), "Invalid Wannsee placement transform")
    placed = tuple(x + scale * center for x, center in zip(xyz, model_center, strict=True))
    transform = (scale, 0., 0., 0., scale, 0., 0., 0., scale, *placed)
    return transform_key(transform)


def verify_append(original, composed, expected, pilot):
    with (original.open("rb") as old_stream, composed.open("rb") as new_stream,
          mmap(old_stream.fileno(), 0, access=ACCESS_READ) as old,
          mmap(new_stream.fileno(), 0, access=ACCESS_READ) as new):
        start = prefix_end(old)
        require(start == prefix_end(new), "Terrain or material extent changed")
        for offset in range(0, start, 1024 * 1024):
            stop = min(offset + 1024 * 1024, start)
            require(old[offset:stop] == new[offset:stop], "Terrain or material bytes changed")
        before, after = objects(old, start), objects(new, start)
        count, largest_id, found_pilot = 0, 0, False
        for identifier, model, _, payload in before:
            inherited = next(after, None)
            require(inherited is not None and inherited[3] == payload, f"Inherited WRP object changed: {identifier}")
            found_pilot |= identifier == pilot and model == STOCK_MODEL
            largest_id = max(largest_id, identifier)
            count += 1
        require(found_pilot, "The accepted stock Wannsee pilot is missing")
        additions, used = {}, set()
        for identifier, model, transform, _ in after:
            key = (model, transform_key(transform))
            require(identifier > largest_id and identifier not in used and key in expected,
                    f"Unexpected appended water object: {identifier} {model}")
            name = expected.pop(key)
            used.add(identifier)
            additions[name] = {"objectId": identifier, "model": model, "matrix": transform}
        require(not expected, "The WRP is missing planned Wannsee water objects")
    return count, additions


def compose(wrp, source, terrain_proof, native_proof, compiled, stock, importer, output):
    manifests = [json.loads(path.read_bytes()) for path in (source, terrain_proof, native_proof)]
    surface, depth, native = manifests
    wrp_sha, source_sha = digest(wrp), digest(source)
    pin = surface["placementCandidate"]
    table = source.parent / "candidate-placements.tsv"
    table_sha = digest(table)
    require(wrp_sha == surface["targetEditableWrpSha256"] == depth["editableWrpSha256"]
            and source_sha == depth["surfaceManifestSha256"] == native["sourceSurfaceSha256"]
            and pin["sha256"] == depth["placementSha256"] == table_sha
            and depth["format"] == "berlin-wannsee-candidate-terrain-audit-1"
            and native["format"] == "berlin-water-native-odol-1"
            and native["nativeWaterAcceptancePending"] is True,
            "Water inputs or proofs refer to a different world, surface, or placement table")

    planned = {row["model"]: row for row in surface["tiles"]}
    verified = {row["model"]: row for row in native["models"]}
    require(verified.keys() == planned.keys() and len(verified) == len(native["models"]) == pin["customCount"],
            "Incomplete verified ODOL water cohort")
    require(digest(stock) == STOCK_SHA256, "Stock ODOL differs from the measured square water model")
    centers = {STOCK_MODEL: odol_bounds(stock)[2]}
    files = {STOCK_MODEL: (stock, STOCK_SHA256)}
    expected_names = {STOCK_MODEL, *planned}
    for model, report in verified.items():
        require(canonical(model) == model and model.startswith("riffy/berlinfull/models/water/wannsee_adjacent/")
                and len(model.split("/")) == 6 and model.endswith(".p3d"), f"Invalid water model path: {model}")
        path = compiled / Path(model).name
        require(digest(path) == report["nativeSha256"], f"Verified native model changed: {model}")
        centers[model] = odol_bounds(path)[2]
        require(list(centers[model]) == report["modelCenter"], f"Native model centre changed: {model}")
        files[model] = (path, report["nativeSha256"])

    expected = {}
    placements = rows(table)
    names = {row["id"] for row in placements}
    require(len(names) == len(placements) == pin["stockCount"] + pin["customCount"], "Invalid water placement count")
    for row in placements:
        model = row["model"]
        require(model in expected_names, f"No verified native source for {model}")
        key = (model, pose(row, centers[model]))
        require(key not in expected, "Duplicate Wannsee model transform")
        expected[key] = row["id"]
    require(not output.exists() and not output.is_symlink(), "Use a new water candidate directory")

    with TemporaryDirectory(prefix=".wannsee-world-", dir=output.parent) as temp:
        stage = Path(temp) / "candidate"
        stage.mkdir()
        model_root = stage / "model-root"
        for model, (source_file, checksum) in files.items():
            destination = model_root / model
            destination.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(source_file, destination)
            require(digest(destination) == checksum, f"Native model changed during staging: {model}")
        shutil.copyfile(table, stage / table.name)
        require(digest(stage / table.name) == table_sha, "Placement table changed during staging")
        plan = stage / "import-plan.json"
        json_file(plan, {"version": 1, "source_wrp_sha256": wrp_sha, "placements": [table.name], "remove_ids": []})
        composed = stage / "berlinfull.wrp"
        subprocess.run([importer, "compose", wrp, plan, model_root, composed], check=True)
        subprocess.run([importer, "world-models", composed, stage / "world-models.txt"], check=True)
        count, additions = verify_append(wrp, composed, expected, pin["retainedStockPilotObjectId"])
        json_file(stage / "wannsee-world-proof.json", {
            "format": "berlin-wannsee-cohort-world-1",
            "sourceWrpSha256": wrp_sha, "editableWrpSha256": digest(composed),
            "terrainAuditSha256": digest(terrain_proof), "nativeWaterAuditSha256": digest(native_proof),
            "terrainMaterialsAndExistingObjectsByteIdentical": True, "preservedObjects": count,
            "newObjects": additions, "nativeWorldBuildAndWaterAcceptancePending": True,
        })
        require(not output.exists() and not output.is_symlink(), "Water candidate output already exists")
        stage.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("wrp", "surface_manifest", "terrain_proof", "native_proof", "compiled_models", "stock_model",
                 "importer", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        output = args.output.parent.resolve(strict=True) / args.output.name
        compose(args.wrp, args.surface_manifest, args.terrain_proof, args.native_proof,
                args.compiled_models, args.stock_model, args.importer, output)
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Wannsee world composition: {error}\n")


if __name__ == "__main__":
    main()
