#!/usr/bin/env python3
"""Bind surveyed water compiler groups to a bed WRP, then append verified native ponds."""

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

from compose_wannsee_candidate import pose, transform_key
from prepare_surface import CRS, FRAME, ORIGIN, digest, json_file
from verify_city_wrp import canonical, objects, odol_bounds, prefix_end, require


WORLD = Path("project/riffy/berlinfull/berlinfull.wrp")
WRP_HEADER = struct.Struct("<4s4If")
RESOURCES = {
    "roadwayTexture": "dz/surfaces/data/roadway/water_ext.paa",
    "renderTexture": "dz/data/data/normalmap1_dxt5.paa",
    "renderMaterial": "dz/water/ponds/data/water_lake.rvmat",
}
LOD_NAMES = ["Resolution 1", "Geometry", "Memory", "Roadway"]


def load(path):
    return json.loads(path.read_bytes())


def ledger(path, root):
    rows = {}
    for line in path.read_text().splitlines():
        sha, filename = line.split("  ", 1)
        item = Path(filename)
        require(item.is_absolute() and item.resolve().is_relative_to(root)
                and len(sha) == 64 and all(char in "0123456789abcdef" for char in sha) and item not in rows,
                f"Invalid ledger entry in {path}")
        rows[item] = sha
    return rows


def checked(path, expected, magic=None):
    require(path.is_file() and not path.is_symlink() and digest(path) == expected,
            f"Missing, linked or unpinned file: {path}")
    if magic is not None:
        with path.open("rb") as file:
            require(file.read(len(magic)) == magic, f"Unexpected model format: {path}")
    return path


def existing_terrain(base, edited, edits, object_count):
    changes = {}
    with edits.open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file, delimiter="\t"):
            col, depth_row = int(row["column"]), int(row["southRow"])
            e, n = float(row["dayzX"]), float(row["dayzZ"])
            before, after = float(row["expectedOldHeightMNHN"]), float(row["proposedHeightMNHN"])
            offset = WRP_HEADER.size + 4 * (depth_row * 4096 + col)
            require(0 <= col < 4096 and 0 <= depth_row < 4096 and (e, n) == (col * 12, depth_row * 12)
                    and all(map(math.isfinite, (before, after))) and after < before and offset not in changes,
                    "Invalid or repeated surveyed terrain vertex")
            changes[offset] = struct.pack("<f", before), struct.pack("<f", after)
    with (base.open("rb") as old_stream, edited.open("rb") as new_stream,
          mmap(old_stream.fileno(), 0, access=ACCESS_READ) as old,
          mmap(new_stream.fileno(), 0, access=ACCESS_READ) as new):
        prefix = prefix_end(old)
        require(prefix == prefix_end(new) and len(old) == len(new), "Terrain material table or WRP size changed")
        with memoryview(old) as before, memoryview(new) as after:
            cursor = 0
            for offset, (expected, revised) in sorted(changes.items()):
                require(before[cursor:offset] == after[cursor:offset] and before[offset:offset + 4] == expected
                        and after[offset:offset + 4] == revised and expected != revised,
                        f"Unapproved terrain bytes or height word at offset {offset}")
                cursor = offset + 4
            require(before[cursor:] == after[cursor:], "A WRP material, object or other inherited byte changed")
        count, largest = 0, 0
        models = set()
        for identifier, model, _, _ in objects(new, prefix):
            count += 1
            largest = max(largest, identifier)
            models.add(model)
    require(count == object_count and 0 < largest < 2**32 - 1, "Signed editable object inventory changed")
    return len(changes), largest, models


def named_property(name, value):
    return b"\x01#Property#\0" + struct.pack("<I", 128) + name.ljust(64, b"\0") + value.ljust(64, b"\0")


def source_group(directory, surfaces):
    base = directory / "project"
    inputs = directory / "inputs.sha256"
    pins = ledger(inputs, directory)
    receipt = directory / "water-compiler-input.json"
    stage = load(receipt)
    folder = stage["waterFolder"]
    require(stage["format"] == "berlin-water-compiler-input-1" and stage["nativeCompilationPending"] is True
            and folder == canonical(folder) and folder.replace("_", "").isalnum(), "Invalid water compiler group")
    surface_path = checked(directory / "source-surface.json", stage["sourceSurfaceSha256"])
    proof_path = checked(directory / "source-models.json", stage["sourceModelProofSha256"])
    surface, proof = load(surface_path), load(proof_path)
    require(pins[surface_path] == stage["sourceSurfaceSha256"] and pins[proof_path] == stage["sourceModelProofSha256"]
            and stage["sourceSurfaceSha256"] in surfaces and surface["reachName"] == folder
            and surface["world"] == proof["world"] == "berlinfull" and surface["crs"] == "EPSG:25833"
            and surface["originUtm"] == list(ORIGIN) and surface["verticalDatum"] == "m NHN"
            and surface["terrainBedWritten"] is False and surface["nativeStatus"] == "source_fixture_only"
            and proof["sourceManifestSha256"] == stage["sourceSurfaceSha256"] and proof["geometryClass"] == "pond"
            and proof["lods"] == LOD_NAMES and proof["status"] == "mlod_source_readback_only"
            and surface["stage"]["stageM"] == surfaces[stage["sourceSurfaceSha256"]]["sourceStageM"],
            "Water group does not match the saved bed terrain and MLOD source proof")
    resources = {}
    for key, name in RESOURCES.items():
        require(canonical(proof[key]) == name, f"Unexpected {key}: {proof[key]}")
        resource = base / "DZ" / name.removeprefix("dz/")
        checked(resource, pins[resource])
        resources[name] = pins[resource]
    models = {}
    for tile, source in zip(surface["tiles"], proof["tiles"], strict=True):
        name, identifier = tile["model"], tile["id"]
        coords = tile["dayzXYZ"]
        require(identifier == canonical(identifier) and identifier.startswith("berlin_water_")
                and identifier.replace("_", "").isalnum() and name == f"riffy/berlinfull/models/water/{folder}/{identifier}.p3d"
                and name == source["model"] and name not in models and coords == source["dayzXYZ"]
                and coords[1] == surface["stage"]["stageM"] and all(math.isfinite(value) for value in coords)
                and all(0 <= coords[i] < FRAME for i in (0, 2)) and tile["triangles"] == source["triangles"] > 0,
                f"Invalid or repeated surveyed pond placement: {name}")
        model = base / name
        require(pins[model] == source["sourceMlodSha256"], f"Changed MLOD receipt: {model}")
        data = checked(model, pins[model], b"MLOD").read_bytes()
        require(all(data.count(named_property(key, value)) == 1 for key, value in
                    ((b"class", b"pond"), (b"autocenter", b"0"))), f"Missing explicit fixed-origin pond source: {model}")
        models[name] = {"id": identifier, "dayzXYZ": coords, "triangles": tile["triangles"],
                        "sourceMlodSha256": pins[model]}
    require(models and len(models) == stage["models"], "Compiler-stage water model set differs")
    return {"directory": str(directory), "folder": folder, "models": models, "resources": resources,
            "sourceSurfaceSha256": stage["sourceSurfaceSha256"], "sourceModelProofSha256": stage["sourceModelProofSha256"],
            "waterCompilerInputSha256": digest(receipt), "inputsSha256": digest(inputs),
            "compilerSha256": pins[directory / "Binarize/binarize.exe"]}


def prepare(compiler_base, bed, edits, group_dirs, out):
    require(not out.exists() and not out.is_symlink(), "Use a new handoff directory")
    compiler = load(compiler_base / "stage-proof.json")
    bed_proof = load(bed / "verified-bed-variant-proof.json")
    require(bed_proof["baselineEditableWrpSha256"] == compiler["editableWrpSha256"]
            and bed_proof["materialsAndObjectRecordsByteInvariant"] is True
            and bed_proof["appliedBedHeightUpdatesOnly"] is True and bed_proof["sourceEditsSha256"] == digest(edits),
            "Bed variant does not extend the signed compound source with the approved height words")
    base = checked(compiler_base / WORLD, compiler["editableWrpSha256"], b"1WZD")
    terrain = checked(bed / "berlinfull.wrp", bed_proof["stagedEditableWrpSha256"], b"1WZD")
    changed, largest, existing = existing_terrain(base, terrain, edits, compiler["editableObjectCount"])
    require(changed == bed_proof["changedFloat32HeightVertices"] > 0, "Bed height count changed")
    audit = {row["surfaceManifestSha256"]: row for row in bed_proof["actualSavedEditableTerrainAudit"]}
    groups = [source_group(directory, audit) for directory in group_dirs]
    require(len({group["folder"] for group in groups}) == len(groups)
            and {group["sourceSurfaceSha256"] for group in groups} == set(audit),
            "Compiler groups must cover the audited water cohorts exactly once")
    all_models = [model for group in groups for model in group["models"]]
    require(len(all_models) == len(set(all_models)) and existing.isdisjoint(all_models),
            "A surveyed water model is repeated or already placed")
    require(largest + len(all_models) < 2**32, "The editable WRP has no IDs for this water batch")
    require(all(group["resources"] == groups[0]["resources"] and group["compilerSha256"] == groups[0]["compilerSha256"]
                for group in groups), "Water groups use different certified stock resources or compiler")
    with TemporaryDirectory(prefix=".surveyed-water-batch-", dir=out.parent) as temp:
        staging = Path(temp) / "handoff"
        staging.mkdir()
        json_file(staging / "surveyed-water-handoff.json", {
            "format": "berlin-surveyed-water-batch-handoff-1", "world": "berlinfull", "crs": CRS,
            "bedWrp": str(terrain), "bedWrpSha256": bed_proof["stagedEditableWrpSha256"],
            "baseWrpSha256": compiler["editableWrpSha256"], "baseStageProofSha256": digest(compiler_base / "stage-proof.json"),
            "existingObjectCount": compiler["editableObjectCount"], "highestObjectId": largest,
            "verifiedBedVertexCount": changed, "waterColumnAudit": list(audit.values()),
            "compilerGroups": groups, "nativePlacementRequiresVerifiedOdol": True,
        })
        require(not out.exists() and not out.is_symlink(), "Handoff target already exists")
        staging.rename(out)
    print(f"Prepared {len(all_models)} source water models across {len(groups)} compiler groups. Verified native ODOL required for WRP placement.")


def native_models(group, native_proof):
    directory = Path(group["directory"])
    native = load(native_proof)
    output_ledger = directory / "output.sha256"
    require(native["format"] == "berlin-water-native-odol-1" and native["geometryClass"] == "pond"
            and native["nativeWaterAcceptancePending"] is True and native["windowsCompilerExit"] == native["protonExit"] == 0
            and native["compilerResourceSha256"] == group["resources"] and native["outputsSha256"] == digest(output_ledger)
            and native["inputsSha256"] == digest(directory / "inputs.sha256")
            and native["waterCompilerInputSha256"] == digest(directory / "water-compiler-input.json")
            and all(native[key] == group[key] for key in ("compilerSha256", "inputsSha256", "waterCompilerInputSha256",
                                                         "sourceSurfaceSha256", "sourceModelProofSha256")),
            "Native ODOL proof differs from the prepared compiler group")
    reports = {row["model"]: row for row in native["models"]}
    require(reports.keys() == group["models"].keys() and len(reports) == native["verifiedModels"] == len(native["models"]),
            "Native water proof does not cover the planned model set")
    outputs = ledger(output_ledger, directory)
    resolved = {}
    for name, model in group["models"].items():
        row = reports[name]
        path = directory / "output" / Path(name).name
        require(outputs[path] == row["nativeSha256"] and row["sourceMlodSha256"] == model["sourceMlodSha256"]
                and row["renderDirectedFaceCount"] == row["roadwayDirectedFaceCount"] == model["triangles"]
                and row["memoryPointCount"] == 4, f"Native pond geometry differs from the authored mesh: {name}")
        checked(path, row["nativeSha256"], b"ODOL")
        center = odol_bounds(path)[2]
        require(list(center) == row["modelCenter"] == [0, 0, 0], f"Unexpected native pond model center: {name}")
        resolved[name] = path, center, row["nativeSha256"]
    return resolved


def verify_append(base, combined, expected, largest):
    with (base.open("rb") as first, combined.open("rb") as last,
          mmap(first.fileno(), 0, access=ACCESS_READ) as before,
          mmap(last.fileno(), 0, access=ACCESS_READ) as after):
        boundary = len(before) - 56
        with memoryview(before) as parent, memoryview(after) as result:
            require(parent[:boundary] == result[:boundary] and parent[boundary:] == result[-56:],
                    "The compiler candidate changed existing terrain, materials, object records or the WRP terminator")
        appended = {}
        for index, (object_id, model, matrix, _) in enumerate(objects(after, boundary), 1):
            require(model in expected and model not in appended and object_id == largest + index
                    and transform_key(matrix) == expected[model], f"Unexpected verified pond placement: {model}")
            appended[model] = {"objectId": object_id, "matrix": matrix}
        require(appended.keys() == expected.keys(), "Some verified water placements are absent")
    return appended


def compose(handoff, proof_paths, importer, out):
    require(not out.exists() and not out.is_symlink(), "Use a new editable world output directory")
    state = load(handoff / "surveyed-water-handoff.json")
    require(state["format"] == "berlin-surveyed-water-batch-handoff-1", "Unexpected water batch handoff")
    groups = state["compilerGroups"]
    by_surface = {load(path)["sourceSurfaceSha256"]: path for path in proof_paths}
    require(len(by_surface) == len(proof_paths) == len(groups)
            and by_surface.keys() == {group["sourceSurfaceSha256"] for group in groups},
            "Compile all prepared model groups and supply exactly one verified native ODOL receipt per group")
    native = {}
    models = {}
    for group in groups:
        native.update(native_models(group, by_surface[group["sourceSurfaceSha256"]]))
        models.update(group["models"])
    base = checked(Path(state["bedWrp"]), state["bedWrpSha256"], b"1WZD")
    require(native.keys() == models.keys(), "Incomplete water model batch")
    with TemporaryDirectory(prefix=".surveyed-water-world-", dir=out.parent) as temp:
        staging = Path(temp) / "world"
        staging.mkdir()
        model_root = staging / "model-root"
        expected = {}
        with (staging / "placements.tsv").open("x", newline="", encoding="utf-8") as file:
            table = csv.DictWriter(file, ("id", "model", "x", "y", "z", "yaw", "scale", "height"),
                                   delimiter="\t", lineterminator="\n")
            table.writeheader()
            for name, model in models.items():
                source, center, expected_sha = native[name]
                target = model_root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
                checked(target, expected_sha, b"ODOL")
                x, y, z = model["dayzXYZ"]
                row = {"id": model["id"], "model": name, "x": x, "y": y, "z": z, "yaw": 0, "scale": 1, "height": ""}
                expected[name] = pose(row, center)
                table.writerow(row)
        plan = staging / "import-plan.json"
        json_file(plan, {"version": 1, "source_wrp_sha256": state["bedWrpSha256"], "placements": ["placements.tsv"],
                         "remove_ids": []})
        wrp = staging / "berlinfull.wrp"
        subprocess.run([importer, "compose", base, plan, model_root, wrp], check=True)
        appended = verify_append(base, wrp, expected, state["highestObjectId"])
        subprocess.run([importer, "world-models", wrp, staging / "world-models.txt"], check=True)
        json_file(staging / "surveyed-water-world-proof.json", {
            "format": "berlin-surveyed-water-batch-world-1", "handoffSha256": digest(handoff / "surveyed-water-handoff.json"),
            "sourceWrpSha256": state["bedWrpSha256"], "editableWrpSha256": digest(wrp),
            "terrainMaterialsAndExistingObjectsByteIdentical": True, "preservedObjects": state["existingObjectCount"],
            "newObjects": appended, "nativeWaterAuditSha256": [digest(path) for path in proof_paths],
            "modelAssetsSha256": {name: digest(model_root / name) for name in models},
            "nativeWorldBuildAndWaterAcceptancePending": True,
        })
        require(not out.exists() and not out.is_symlink(), "World output already exists")
        staging.rename(out)
    print(f"Appended {len(models)} exactly verified water models to a new editable WRP")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    prepare_parser = subcommands.add_parser("prepare")
    for arg in ("compiler-base", "bed", "edits", "out"):
        prepare_parser.add_argument(f"--{arg}", type=lambda p: Path(p).resolve(), required=True)
    prepare_parser.add_argument("--group", type=lambda p: Path(p).resolve(), action="append", required=True)
    compose_parser = subcommands.add_parser("compose")
    for arg in ("handoff", "importer", "out"):
        compose_parser.add_argument(f"--{arg}", type=lambda p: Path(p).resolve(), required=True)
    compose_parser.add_argument("--native-proof", type=lambda p: Path(p).resolve(), action="append", required=True)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            prepare(args.compiler_base, args.bed, args.edits, args.group, args.out)
        else:
            compose(args.handoff, args.native_proof, args.importer, args.out)
    except (OSError, ValueError, KeyError, TypeError, struct.error, subprocess.SubprocessError) as error:
        parser.exit(1, f"Surveyed water batch: {error}\n")


if __name__ == "__main__":
    main()
