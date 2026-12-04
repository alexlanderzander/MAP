#!/usr/bin/env python3
"""Assemble the screened buildings and reviewed facade overlays on one Berlin WRP."""

import argparse
from hashlib import sha256
from mmap import ACCESS_READ, mmap
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from carry_append_only_mission import verify_preserved_records
from package_catalog import BuildError, MODEL_LIST, model_paths, read_json, require_new, write_json
from prepare_huth_facade_ivy import MODEL_ROOT, stock_box, verify_append
from stage_reviewed_city_world import require, sha
from stage_wannsee_water_world import WORLD
from verify_city_wrp import objects, odol_bounds


FORMAT = "berlin-city-and-ivy-editable-successor-1"


def append_inputs(args):
    base_file, package_file = args.base / "stage-proof.json", args.parent / "package-proof.json"
    city_file, ivy_file = (folder / "proof.json" for folder in (args.city, args.ivy))
    stage, parent, city, ivy = map(read_json, (base_file, package_file, city_file, ivy_file))
    base_wrp = args.base / WORLD
    city_wrp, ivy_wrp = (folder / WORLD.name for folder in (args.city, args.ivy))
    building_rows = city["readback"]["appendedBuildings"]
    require(stage["releaseApproval"] is parent["releaseApproval"] is city["releaseApproval"] is ivy["releaseApproval"] is False
            and city["nativeTerrainCompiled"] is False and ivy["nativeVisualCheckPending"] is True
            and city["format"] == "berlin-bulk-screened-city-append-1"
            and ivy["format"] == "berlin-diverse-facade-ivy-editable-1"
            and stage["editableWrpSha256"] == parent["editableWrpSha256"] == city["parentEditableWrpSha256"]
            == ivy["parentEditableWrpSha256"] == sha(base_wrp)
            and parent["compilerStageProofSha256"] == city["parentStageProofSha256"] == sha(base_file)
            and ivy["parentSignedPackageProofSha256"] == sha(package_file)
            and city["editableWrpSha256"] == sha(city_wrp) and ivy["editableWrpSha256"] == sha(ivy_wrp)
            and city["readback"]["preservedObjectsExact"] == stage["editableObjectCount"]
            and city["readback"]["inheritedTerrainAndObjectsByteIdentical"] is True
            and city["readback"]["removedObjects"] == [] and city["safelyAppended"] == len(building_rows) > 0
            and ivy["terrainAndInheritedObjectBytesIdentical"] is True
            and ivy["editableObjectCount"] == stage["editableObjectCount"] + ivy["newPlacements"]
            and ivy["newPlacements"] == len(ivy["objects"]) > 0
            and ivy["placementsSha256"] == sha(args.ivy / "placements.tsv"),
            "The exact city and ivy appends must extend the same private Berlin parent")
    for leaf in (city_wrp, ivy_wrp):
        verify_preserved_records(base_wrp, leaf)
    inherited = set(model_paths(args.base / MODEL_LIST))
    city_models = {row["name"] for row in building_rows}
    city_list = args.city / MODEL_LIST
    require(inherited.isdisjoint(city_models) and sha(city_list) == city["modelListSha256"]
            and set(model_paths(city_list)) == inherited | city_models
            and set(model_paths(args.ivy / MODEL_LIST)) == inherited,
            "The city append must be the entire custom model change")
    pins = {"parentEditableWrpSha256": stage["editableWrpSha256"], "parentSignedPackageProofSha256": sha(package_file),
            "parentCompilerStageProofSha256": sha(base_file), "cityPlacementProofSha256": sha(city_file),
            "ivyPlacementProofSha256": sha(ivy_file)}
    return base_wrp, city_wrp, ivy_wrp, city, ivy, pins


def new_footprints(world, predecessor, model_root, by_id, model_key, *, ivy=False):
    polygons = []
    stock = {}
    with world.open("rb") as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as data:
        for ident, model, transform, raw in objects(data, predecessor.stat().st_size - 56):
            row = by_id.pop(ident)
            require(row[model_key] == model, f"Changed appended model {ident}")
            if ivy:
                require(model.startswith(MODEL_ROOT + "/") and list(transform) == row["wrpTransform"]
                        and sha256(raw).hexdigest() == row["worldRecordSha256"], f"Changed ivy placement {ident}")
            if model not in stock:
                stock[model] = odol_bounds(model_root / model)
            polygons.append(stock_box(*stock[model][:2], transform)[0])
    require(not by_id, "The supplied placement ledger is incomplete")
    return polygons


def combine(args):
    require_new(args.output)
    base_wrp, city_wrp, ivy_wrp, city, ivy, pins = append_inputs(args)
    city_ids = {row["wrpId"]: row for row in city["readback"]["appendedBuildings"]}
    ivy_ids = {row["worldObjectId"]: row for row in ivy["objects"]}
    require(len(city_ids) == city["safelyAppended"] and len(ivy_ids) == ivy["newPlacements"], "Repeated placement ID")
    for model, stock in ivy["stockAssetSha256BySide"].items():
        require(model.startswith(MODEL_ROOT + "/") and sha(args.ivy / "model-root" / model) == stock["server"],
                f"The installed stock model no longer matches the ivy placement: {model}")
    city_shapes = new_footprints(city_wrp, base_wrp, args.city / "native-models", city_ids.copy(), "name")
    ivy_shapes = new_footprints(ivy_wrp, base_wrp, args.ivy / "model-root", ivy_ids.copy(), "model", ivy=True)
    distance = min(shrub.distance(building) for shrub in ivy_shapes for building in city_shapes)
    # Protect the city screen's short entrance approaches as well as native model extents.
    require(distance > 5, "The facade overlays overlap screened city assets or their entrances")
    with TemporaryDirectory(prefix="berlin-city-ivy-", dir=args.output.parent) as temp:
        result = Path(temp) / "ready"
        result.mkdir()
        shutil.copyfile(args.ivy / "placements.tsv", result / "placements.tsv")
        plan = result / "import-plan.json"
        write_json(plan, {"version": 1, "source_wrp_sha256": city["editableWrpSha256"],
                          "placements": ["placements.tsv"], "remove_ids": []})
        combined = result / WORLD.name
        subprocess.run((args.importer, "compose", city_wrp, plan, args.ivy / "model-root", combined), check=True)
        rows = [row.copy() for row in ivy["objects"]]
        inherited = verify_append(city_wrp, combined, rows)
        require(inherited == city["readback"]["preservedObjectsExact"] + len(city_ids)
                and all(previous["wrpTransform"] == list(row["wrpTransform"])
                        for previous, row in zip(ivy["objects"], rows, strict=True)),
                "The combined world changed an accepted city or ivy transform")
        listing = result / MODEL_LIST
        shutil.copyfile(args.city / MODEL_LIST, listing)
        write_json(result / "proof.json", {
            "format": FORMAT, **pins, "releaseApproval": False, "nativeTerrainCompiled": False,
            "cityEditableWrpSha256": city["editableWrpSha256"], "editableWrpSha256": sha(combined),
            "worldModelsSha256": sha(listing), "preservedCityCandidatePlacements": inherited,
            "appendedCityBuildings": len(city_ids), "appendedIvyPlants": len(rows),
            "editableWorldPlacements": inherited + len(rows), "newIvyCityEnvelopeClearanceM": distance,
            "inheritedTerrainAndCityPlacementBytesIdentical": True,
            "ivyStockAssetsSha256BySide": ivy["stockAssetSha256BySide"], "ivyPlacements": rows,
        })
        require_new(args.output)
        result.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "parent", "city", "ivy", "importer", "output"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    try:
        combine(parser.parse_args())
    except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(2, f"Berlin city and ivy successor: {error}\n")


if __name__ == "__main__":
    main()
