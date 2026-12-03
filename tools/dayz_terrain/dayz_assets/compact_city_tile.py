#!/usr/bin/env python3
"""Repair selected oversized exterior collisions in a separate editable city-tile export."""

import argparse
import json
from math import ulp
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from city_batch import artifact_names, sha256, write_json
from city_collision_union import check, coalesce, collision_area, selection_bytes, weights


COMPONENT_SELECTION_LIMIT = 8 * 1024 * 1024
FORMAT = "berlin-exterior-collision-compaction-1"
EXPORT_METADATA = {"manifest.json", "cfgVehicles-city.hpp", "terrain-builder-pilot.txt", "template-names.csv"}


def read_json(path):
    return json.loads(path.read_bytes())


def indexed(rows, key):
    items = {row[key]: row for row in rows}
    check(len(items) == len(rows), f"Repeated {key} in source model records")
    return items


def read_source(tile, source_sha):
    checkpoint = tile / "tile-state.json"
    check(tile.is_dir() and not tile.is_symlink() and not checkpoint.is_symlink()
          and sha256(checkpoint) == source_sha, "Source does not match the pinned tile checkpoint")
    state = read_json(checkpoint)
    record = state["tile"]
    name = record["tile"]
    check(re.fullmatch(r"LoD2_[0-9]{3}_[0-9]{4}", name) and tile.name == name
          and record["geometry"] == f"{name}/geometry.json" and record["placements"] == f"{name}/placements.json",
          "Source records do not match the named LoD2 tile")
    check(set(state["sha256"]) == set(artifact_names(False)), "Incomplete sealed geometry inventory")
    for kind, digest in state["sha256"].items():
        path = tile / kind
        check(not path.is_symlink() and sha256(path) == digest, f"Sealed {kind} has changed")
    return state


def match_model_and_place(model, placement, tile):
    fields = {"cityGmlId": "id", "name": "name", "className": "className", "nativeModelPath": "model",
              "dayzXYZ": "dayzXYZ", "footprintUtm": "footprintUtm", "interior": "interior"}
    check(model["tile"] == tile and all(model[key] == placement[value] for key, value in fields.items()),
          "Sealed placement disagrees with its source model")
    check("modelPart" not in model and "modelPart" not in placement, "Expected the original unsplit model identity")


def compact_building(model):
    interior = model["interior"]
    check(interior.get("status") == "exterior_only" and not model.get("roadway")
          and not any(interior.get(key) for key in ("entrance", "lootSlots", "upperFloors")),
          "Expected a wholly exterior model without an authored entrance, floor or loot layout")
    outlines = model["collisionComponents"]
    height = [model["collisionBottom"], model["collisionTop"]]
    limits = model.get("collisionLimits")
    check(not limits or (len(limits) == len(outlines) and all(limit == height for limit in limits)),
          "Compaction needs one unchanged common collision height interval")
    previous_size = selection_bytes(outlines)
    check(len(outlines) >= 2 and previous_size > COMPONENT_SELECTION_LIMIT, "Model has no large collision to compact")
    merged = coalesce(outlines)
    previous_area = collision_area(outlines)
    source_area = collision_area(merged)
    previous_native = collision_area(outlines, native=True)
    native_area = collision_area(merged, native=True)
    source_delta = previous_area.symmetric_difference(source_area).area
    native_delta = previous_native.symmetric_difference(native_area).area
    check(previous_area.equals(source_area) and previous_native.equals(native_area) and source_delta == native_delta == 0,
          "Compaction requires exact original and native collision unions")
    new_size = selection_bytes(merged)
    check(new_size <= COMPONENT_SELECTION_LIMIT and weights(merged) <= 65535,
          "Compacted single model still exceeds the native collision profile")
    repaired = {**model, "collisionComponents": merged}
    if limits:
        repaired["collisionLimits"] = [height] * len(merged)
    return repaired, {**{key: model[key] for key in ("cityGmlId", "name", "className", "nativeModelPath", "dayzXYZ", "originUtm")},
                      "collisionInterval": height, "collisionAreaM2": previous_area.area,
                      "originalPrisms": len(outlines), "compactedPrisms": len(merged),
                      "originalSelectionBytes": previous_size, "compactedSelectionBytes": new_size,
                      "sourceOutlineSymmetricDifferenceM2": source_delta, "nativeOutlineSymmetricDifferenceM2": native_delta}


def prepare(source, output, source_sha, selected):
    check(not output.exists() and not output.is_symlink(), "Choose a fresh derived tile folder")
    state = read_source(source, source_sha)
    tile = state["tile"]["tile"]
    geometry = read_json(source / "geometry.json")
    placements = read_json(source / "placements.json")
    models = indexed(geometry["buildings"], "cityGmlId")
    rows = indexed(placements["buildings"], "id")
    checked_names = indexed(placements["buildings"], "name")
    check(models.keys() == rows.keys() and set(selected) <= models.keys() and len(selected) == len(set(selected))
          and placements["tile"] == tile and len(checked_names) == state["tile"]["counts"]["exportedBuildings"],
          "Recovery IDs and placements must match the source inventory")
    deltas = []
    for identity, model in models.items():
        match_model_and_place(model, rows[identity], tile)
        if identity in selected:
            models[identity], audit = compact_building(model)
            deltas.append(audit)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".city-compact-", dir=output.parent) as temp:
        target = Path(temp) / "derived"
        target.mkdir()
        write_json(target / "geometry.json", {**geometry, "buildings": list(models.values())})
        (target / "placements.json").write_bytes((source / "placements.json").read_bytes())
        placement_sha = state["sha256"]["placements.json"]
        check(sha256(target / "placements.json") == placement_sha, "Copied placement bytes differ from the checkpoint")
        write_json(target / "compaction.json", {
            "format": FORMAT, "tile": tile, "sourceTileStateSha256": source_sha, "sourceSha256": state["sha256"],
            "derivedSha256": {"geometry.json": sha256(target / "geometry.json"), "placements.json": placement_sha},
            "officialBuildings": len(rows), "physicalAssets": len(models), "compactedBuildings": deltas,
        })
        check(not output.exists() and not output.is_symlink(), "Derived destination appeared during preparation")
        target.rename(output)


def same_export_value(source, exported):
    """Allow the Rust JSON parser's adjacent f64 representation in interior data."""
    if type(source) in (int, float) and type(exported) in (int, float):
        return source == exported or (not (type(source) is type(exported) is int)
                                      and abs(source - exported) <= max(ulp(source), ulp(exported)))
    if type(source) is not type(exported):
        return False
    if isinstance(source, dict):
        return source.keys() == exported.keys() and all(same_export_value(value, exported[key]) for key, value in source.items())
    if isinstance(source, list):
        return len(source) == len(exported) and all(same_export_value(a, b) for a, b in zip(source, exported, strict=True))
    return source == exported


def seal_export(derived, exported):
    receipt_path = derived / "compaction.json"
    receipt = read_json(receipt_path)
    check(receipt["format"] == FORMAT and exported.name == receipt["tile"], "Expected a matching compacted tile receipt")
    check(receipt["derivedSha256"]["placements.json"] == receipt["sourceSha256"]["placements.json"],
          "Compaction changed the source placements")
    for name in ("geometry.json", "placements.json"):
        check(sha256(derived / name) == receipt["derivedSha256"][name], f"Compacted {name} has changed")
    models = indexed(read_json(derived / "geometry.json")["buildings"], "name")
    report = read_json(exported / "manifest.json")
    rows = indexed(report["buildings"], "name")
    check(report["format"] == "berlin-city-direct-mlod-1"
          and report["status"] == "verified_editable_mlod_native_validation_pending"
          and report["sourceGeometrySha256"] == receipt["derivedSha256"]["geometry.json"]
          and models.keys() == rows.keys() and len(rows) == receipt["physicalAssets"] == receipt["officialBuildings"],
          "Expected a complete verified editable export of this compacted tile")
    check({child.name for child in exported.iterdir()} == EXPORT_METADATA | {"models"},
          "Unexpected or previously sealed editable export artifact")
    files = {}
    for name, row in rows.items():
        original = models[name]
        identity = ("cityGmlId", "className", "nativeModelPath", "tile", "originUtm", "dayzXYZ")
        check(all(row[field] == original[field] for field in identity)
              and same_export_value(original["interior"], row["interior"]), f"Editable export changed identity for {name}")
        relative = f"models/{name}.p3d"
        check(re.fullmatch(r"berlin_[a-z0-9_]{1,56}", name) and row["file"] == relative,
              f"Unexpected editable model path for {name}")
        path = exported / relative
        check(not path.is_symlink() and sha256(path) == row["sha256"], f"Editable export bytes changed for {name}")
        with path.open("rb") as stream:
            check(stream.read(4) == b"MLOD", f"Missing editable MLOD header for {name}")
        files[relative] = row["sha256"]
    check({child.name for child in (exported / "models").iterdir()} == {Path(path).name for path in files},
          "Unexpected or missing editable models")
    files.update({name: sha256(exported / name) for name in sorted(EXPORT_METADATA)})
    write_json(exported / "mlod-tile-state.json", {"format": "berlin-city-mlod-tile-1", "tile": receipt["tile"],
               "models": len(rows), "files": files, "nativeValidationPending": True,
               "scope": "isolated_collision_compaction", "sourceCompactionSha256": sha256(receipt_path)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("prepare", help="Compact selected IDs from one pinned tile")
    build.add_argument("source", type=Path)
    build.add_argument("output", type=Path)
    build.add_argument("--source-checkpoint-sha256", required=True)
    build.add_argument("city_gml_id", nargs="+")
    seal = commands.add_parser("seal-export", help="Verify an editable MLOD export for compiler staging")
    seal.add_argument("derived", type=Path)
    seal.add_argument("exported", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            prepare(args.source, args.output, args.source_checkpoint_sha256, args.city_gml_id)
        else:
            seal_export(args.derived, args.exported)
    except (ValueError, KeyError, OSError) as exc:
        parser.exit(1, f"compact-city-tile: {exc}\n")


if __name__ == "__main__":
    main()
