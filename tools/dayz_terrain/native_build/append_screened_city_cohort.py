#!/usr/bin/env python3
"""Append screened signed building assets to an offline, byte-verified WRP candidate."""

import argparse
import csv
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from shapely.geometry import shape

from compose_screened_city_entrances import verify_append
from package_catalog import BuildError, MODEL_LIST, model_paths, require_new, write_json
from screen_city_building_cohort import FRAME, NativeGround, official_water, read, require, sha
from stage_wannsee_water_world import WORLD


def dry_approach(survey, ground, water):
    footprint = shape(survey["footprintUtm"])
    if any(water.geometries[index].intersection(footprint).area > .001
           for index in water.query(footprint, predicate="intersects")):
        return "surveyed_open_water_overlap"
    x, y, z = survey["dayzXYZ"]
    entry = survey["interior"]["entrance"]
    e, n, h = entry["localXYZ"]
    i, j = entry["inwardXY"]
    levels = [ground.height(FRAME[0] + x + e - i * distance, FRAME[1] + z + n - j * distance)
              for distance in (.1, .4, .7, 1., 1.3, 1.6, 1.9)]
    if abs(levels[0] - (y + h)) > .28 or any(abs(a - b) > .21 for a, b in zip(levels, levels[1:])):
        return "doorway_threshold_or_approach_requires_grading"
    return None


def assets(args, screen, ground):
    index = read(args.plan)
    cohorts = {tile: args.shards / batch["compilerInput"] for batch in index["batches"] for tile in batch["tiles"]}
    selected, verified, source_files, held = {}, {}, {}, {}
    _, water = official_water(args.water_manifest)
    for tile, ids in sorted(screen["clearByTile"].items()):
        rows = screen["tileResults"][tile]
        batch, placements = cohorts[tile], args.geometry / tile / "placements.json"
        batch_proof, model_index = batch / "proof.json", batch / "shard/city-model-index.json"
        require(sha(batch_proof) == rows["signedBatchProofSha256"]
                and sha(model_index) == rows["signedModelIndexSha256"]
                and sha(placements) == rows["surveyedPlacementsSha256"], f"Changed native sources for {tile}")
        native, = (row for row in read(model_index)["tiles"] if row["tile"] == tile.lower())
        by_id = {row["cityGmlId"]: row for row in native["models"]}
        surveys = {row["id"]: row for row in read(placements)["buildings"]}
        for ident in sorted(ids):
            survey, model, prior = surveys[ident], by_id[ident], screen["buildingResults"][ident]
            path = model["path"]
            require(not (prior["worldContacts"] or prior["candidateContacts"] or prior["projectedTrafficContacts"])
                    and prior["nativeModelPath"] == path and model["odolSha256"] == prior["nativeOdolSha256"]
                    and survey["dayzXYZ"] == prior["dayzXYZ"] and path not in verified,
                    f"The exact clear site or model changed for {ident}")
            problem = dry_approach(survey, ground, water)
            if problem:
                held[ident] = problem
                continue
            native_file = batch / "shard/compiled" / native["package"]["source"] / Path(path).name
            require(sha(native_file) == model["odolSha256"], f"Changed verified model at {path}")
            selected[path], verified[path], source_files[path] = survey, model, native_file
    return selected, verified, source_files, held


def append(args):
    require_new(args.output)
    screen, stage = read(args.screen), read(args.stage / "stage-proof.json")
    original = args.stage / WORLD
    parent_sha = stage["editableWrpSha256"]
    require(screen["format"] == "berlin-bulk-native-building-placement-screen-1"
            and screen["editableWorldSha256"] == parent_sha == sha(original)
            and screen["signedPlanSha256"] == sha(args.plan)
            and screen["worldPlacementsRead"] == stage["editableObjectCount"],
            "The placement screen must bind the exact world and signed source plan")
    with NativeGround(original, FRAME) as ground:
        selected, verified, sources, held = assets(args, screen, ground)
    require(selected, "No signed sites remain after the final water and doorway checks")
    with TemporaryDirectory(prefix="berlin-city-offline-append-", dir=args.output.parent) as temp:
        ready = Path(temp) / "candidate"
        ready.mkdir()
        model_root = ready / "native-models"
        for path, source in sources.items():
            dest = model_root / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.symlink_to(source)
        with (ready / "models.tsv").open("x", newline="") as out:
            writer = csv.writer(out, delimiter="\t", lineterminator="\n")
            writer.writerow(("id", "model", "x", "y", "z", "yaw", "scale", "pitch", "roll", "height"))
            for path, row in selected.items():
                writer.writerow((row["id"], path, *row["dayzXYZ"], 0, 1, 0, 0, ""))
        plan = ready / "append-plan.json"
        write_json(plan, {"version": 1, "source_wrp_sha256": parent_sha, "placements": ["models.tsv"], "remove_ids": []})
        child = ready / "berlinfull.wrp"
        subprocess.run([args.importer, "compose", original, plan, model_root, child], check=True)
        exact = verify_append(original, child, stage["editableObjectCount"], selected.copy(), verified.copy(), model_root)
        listing = ready / MODEL_LIST
        subprocess.run([args.importer, "world-models", child, listing], check=True)
        require(set(model_paths(listing)) == set(model_paths(args.stage / MODEL_LIST)) | selected.keys(),
                "Unexpected model path delta in the editable successor")
        write_json(ready / "proof.json", {
            "format": "berlin-bulk-screened-city-append-1", "parentEditableWrpSha256": parent_sha,
            "parentStageProofSha256": sha(args.stage / "stage-proof.json"), "screenSha256": sha(args.screen),
            "officialWaterManifestSha256": sha(args.water_manifest), "editableWrpSha256": sha(child),
            "modelListSha256": sha(listing), "appendPlanSha256": sha(plan), "placementTableSha256": sha(ready / "models.tsv"),
            "safelyAppended": len(selected), "heldByWaterOrDoorway": held, "readback": exact,
            "nativeTerrainCompiled": False, "releaseApproval": False,
        })
        require_new(args.output)
        ready.rename(args.output)
    print(f"Appended {len(selected)} screened buildings to the exact editable WRP; held {len(held)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("stage", "screen", "plan", "shards", "geometry", "water-manifest", "importer", "output"):
        parser.add_argument("--" + option, type=lambda value: Path(value).resolve(), required=True)
    try:
        append(parser.parse_args())
    except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f"Berlin native building append: {error}")


if __name__ == "__main__":
    main()
