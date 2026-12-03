#!/usr/bin/env python3
"""Append survey-bound buildings with screened entrances to an editable Berlin world."""

import argparse
import csv
from mmap import ACCESS_READ, mmap
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from compose_havel_signed_city import read_plan
from package_catalog import (
    BuildError, CITY, CITY_MODEL_INDEX_FORMAT, MODEL_LIST, model_paths, read_json, require_new, write_json,
)
from stage_reviewed_city_world import RECEIPT
from stage_wannsee_water_world import WORLD
from verify_city_wrp import appended_record, canonical, digest, next_record, objects, prefix_end, require


def select_buildings(args):
    world = args.base / WORLD
    stage_file = args.base / "stage-proof.json"
    ledger = args.base / "inputs.sha256"
    stage, site, local, global_review = map(read_json, (stage_file, args.site, args.bounds, args.clearance))
    extents = read_json(args.model_extents)
    world_sha, stage_sha, ledger_sha = map(digest, (world, stage_file, ledger))
    require(stage["format"] == RECEIPT and stage["releaseApproval"] is False
            and site["format"] == "riffy-berlin-adjacent-signed-city-site-preflight-1"
            and local["format"] == "riffy-berlin-388-5818-signed-component-and-local-odol-bounds-review-1"
            and global_review["format"] == "riffy-berlin-388-5818-global-native-envelope-review-1"
            and extents["format"] == "berlin-world-native-model-extents-1"
            and stage["editableWrpSha256"] == world_sha
            and all(proof["post29EditableWrpSha256"] == world_sha for proof in (site, local, global_review))
            and all(proof["worldModified"] is False and proof["placementApproved"] is False
                    for proof in (site, local, global_review))
            and site["post29StageProofSha256"] == local["stageProofSha256"] == stage_sha
            and global_review["compilerInputLedgerSha256"] == local["verifiedCompilerAssetPinsSha256"] == ledger_sha
            and local["preflightSha256"] == digest(args.site)
            and global_review["previousLocalReviewSha256"] == digest(args.bounds)
            and global_review["modelExtentIndexSha256"] == digest(args.model_extents)
            and extents["editableWrpSha256"] == world_sha and extents["compilerStageProofSha256"] == stage_sha
            and extents["compilerInputLedgerSha256"] == ledger_sha and extents["globalModelBoundsComplete"] is True
            and extents["counts"]["worldObjects"] == stage["editableObjectCount"]
            and not (extents["unresolvedModels"] or local["unresolvedLocalNativeRecords"]
                     or global_review["unresolvedPaths"] or global_review["remoteHolds"] or local["removals"]),
            "The site, native bounds and global scene must describe the exact editable parent")
    source = read_json(args.placements)
    tile_name = source["tile"]
    require(source["world"] == "berlinfull" and source["crs"] == "EPSG:25833"
            and site["tile"] == local["tile"] == global_review["tile"] == tile_name
            and site["officialPlacementSha256"] == digest(args.placements)
            and site["terrain"]["heightGridDifferencesInWindow"] == []
            and site["terrain"]["buildingFootprintsIntersectingHeightChanges"] == []
            and site["terrain"]["maximumBuildingAnchorTerrainDeltaM"] == site["terrain"]["maximumDoorwayTerrainDeltaM"] == 0,
            "The survey placements and terrain proof changed")
    index_file, proof_file = args.signed / "shard/city-model-index.json", args.signed / "proof.json"
    index, signed = read_json(index_file), read_json(proof_file)
    tile, = [tile for tile in index["tiles"] if tile["tile"] == tile_name.lower()]
    package = tile["package"]
    require(index["format"] == CITY_MODEL_INDEX_FORMAT and signed["format"] == "berlin-signed-city-shards-1"
            and signed["signatureVerifiedWithFixtureKey"] is True
            and site["signedIndexSha256"] == local["signedIndexSha256"] == signed["cityModelIndexSha256"] == digest(index_file)
            and site["signedBatchProofSha256"] == local["signedBatchProofSha256"] == digest(proof_file)
            and site["nativeArchiveSha256"] == local["signedArchiveSha256"] == signed["archivesSha256"][package["archive"]]
            == digest(args.signed / "verified" / package["archive"])
            and local["nativePhysicsReceiptSha256"] == signed["physicsReadbackSha256"][tile["tile"]]
            and package["prefix"] == f"{CITY}/{tile['tile']}" and package["source"] == f"city/{tile['tile']}",
            "The screened bodies are not from the exact signed native tile")
    official = {row["id"]: row for row in source["buildings"]}
    models = {row["cityGmlId"]: row for row in tile["models"]}
    site_rows = {row["id"]: row for row in site["placements"]}
    bound_rows = {row["id"]: row for row in local["candidateRecords"]}
    clear = set(global_review["candidateIdsWithoutObservedGeometricHold"])
    require(len(official) == len(source["buildings"]) == len(tile["models"]) == len(site["placements"])
            and official.keys() == models.keys() == site_rows.keys()
            and clear <= bound_rows.keys() <= official.keys()
            and clear == set(local["candidateWithoutObservedLocalHold"])
            and len(clear) == len(global_review["candidateIdsWithoutObservedGeometricHold"])
            == global_review["counts"]["geometryScreenedCandidates"]
            and len(bound_rows) == len(local["candidateRecords"]), "The screened building inventory changed")
    chosen = {}
    for ident in sorted(clear):
        candidate, row, model = bound_rows[ident], official[ident], models[ident]
        require(not (candidate["holdReasons"] or site_rows[ident]["reviewFlags"])
                and candidate["path"] == model["path"] == canonical(row["model"])
                and candidate["surveyDayzXYZ"] == row["dayzXYZ"] == site_rows[ident]["surveyDayzXYZ"]
                and candidate["nativeOdolSha256"] == model["odolSha256"] and candidate["sourceMlodSha256"] == model["mlodSha256"],
                f"The native model or surveyed origin changed for {ident}")
        if candidate["entranceApproachTested"]:
            interior = row["interior"]
            require(interior["entrance"] and interior["clearFloorAreaM2"] > 0 and interior["lootSlots"],
                    f"The screened entrance has no authored interior or loot points: {ident}")
            chosen[model["path"]] = row
    require(chosen and len(chosen) == global_review["counts"]["authoredDoorApproaches"],
            "The independently screened entrances differ from the selected models")
    return world, stage, source, tile, models, chosen, clear


def verify_append(before, after, total, selected, signed, model_root):
    with (before.open("rb") as a, after.open("rb") as b, mmap(a.fileno(), 0, access=ACCESS_READ) as original,
          mmap(b.fileno(), 0, access=ACCESS_READ) as result, memoryview(original) as left, memoryview(result) as right):
        prefix = prefix_end(original)
        terminator = len(original) - 56
        require(prefix < terminator and original[-56:] == result[-56:] and left[:terminator] == right[:terminator],
                "An inherited terrain, material, world record or terminator was changed")
        ids = set()
        for ident, _, _, _ in objects(original, prefix):
            require(ident not in ids, f"Duplicate inherited WRP object {ident}")
            ids.add(ident)
        require(len(ids) == total, "The inherited world object count changed")
        maximum = max(ids)
        entries = objects(result, terminator)
        appended = [appended_record(next_record(entries), selected, maximum + number, signed, model_root)
                    for number in range(1, len(selected) + 1)]
        require(next(entries, None) is None, "Unexpected additional world object")
        return {"appendedBuildings": appended, "preservedObjectsExact": total, "removedObjects": [],
                "inheritedTerrainAndObjectsByteIdentical": True}


def compose(args):
    require_new(args.output)
    world, stage, source, tile, models, chosen, clear = select_buildings(args)
    lister = args.base / MODEL_LIST
    require(stage["worldModelsSha256"] == digest(lister), "The parent model listing changed")
    inherited = set(model_paths(lister))
    inherited_stems = {Path(path).stem for path in inherited}
    entrance_ids = {row["id"] for row in chosen.values()}
    class_holds = {row["id"]: path for path, row in chosen.items() if Path(path).stem in inherited_stems}
    chosen = {path: row for path, row in chosen.items() if row["id"] not in class_holds}
    require(chosen and len({Path(path).stem for path in chosen}) == len(chosen),
            "No unique screened entrance classes remain for placement")
    signed = {path: models[row["id"]] for path, row in chosen.items()}
    placement_manifest = {**source, "buildings": list(chosen.values())}
    added_ids = {row["id"] for row in chosen.values()}
    with TemporaryDirectory(prefix="screened-city-entrances-", dir=args.output.parent) as temp:
        scratch = Path(temp)
        output = scratch / "world"
        output.mkdir()
        plan = output / "import-plan.json"
        write_json(plan, {"version": 1, "source_wrp_sha256": stage["editableWrpSha256"],
                          "placements": ["models.tsv"], "remove_ids": []})
        with (output / "models.tsv").open("x", encoding="utf-8", newline="") as placements:
            writer = csv.writer(placements, delimiter="\t", lineterminator="\n")
            writer.writerow(("id", "model", "x", "y", "z", "yaw", "scale", "height", "pitch", "roll"))
            for path, row in chosen.items():
                writer.writerow((row["id"], path, *row["dayzXYZ"], 0, 1, "", 0, 0))
        _, planned = read_plan(plan, signed, len(chosen), stage["editableWrpSha256"])
        require(all(row["dayzXYZ"] == chosen[path]["dayzXYZ"] for path, row in planned.items()), "Changed survey origin")
        model_root = scratch / "models"
        link = model_root / tile["package"]["prefix"]
        link.parent.mkdir(parents=True)
        link.symlink_to(args.signed / "shard/compiled" / tile["package"]["source"], target_is_directory=True)
        candidate = output / "berlinfull-diagnostic.wrp"
        subprocess.run([args.importer, "compose", world, plan, model_root, candidate], check=True)
        listing = output / MODEL_LIST
        subprocess.run([args.importer, "world-models", candidate, listing], check=True)
        require(set(model_paths(listing)) == inherited | chosen.keys(), "Unexpected model path in the composed world")
        result = verify_append(world, candidate, stage["editableObjectCount"], chosen.copy(), signed, model_root)
        readback = output / "placement-readback.json"
        write_json(readback, result)
        write_json(output / "official-selected-placements.json", placement_manifest)
        write_json(output / "proof.json", {
            "format": "riffy-berlin-signed-city-clear-placements-diagnostic-1", "tile": tile["tile"],
            "releaseApproval": False, "nativeBuildRun": False, "windowsPlaytestRun": False,
            "oldWorldSha256": stage["editableWrpSha256"], "diagnosticEditableWrpSha256": digest(candidate),
            "allSignedShardMembersPreserved": True, "fullSignedCityModelCount": len(models),
            "addedObjectCount": len(chosen), "scopedNativeWorldReferences": len(chosen),
            "diagnosticObjectCount": stage["editableObjectCount"] + len(chosen),
            "preservedWorldObjectRecordsExact": result["preservedObjectsExact"], "removedStockProxyRecords": {},
            "terrainAndMaterialPrefixSha256": stage["terrainAndMaterialPrefixSha256"],
            "appendedCityGmlIds": sorted(added_ids), "heldCityGmlIds": sorted(models.keys() - added_ids),
            "screenedWithoutAuthoredApproachIds": sorted(clear - entrance_ids),
            "inheritedBuildingClassHolds": class_holds,
            "sourceCompilerStageProofSha256": digest(args.base / "stage-proof.json"),
            "signedCityArchiveSha256": digest(args.signed / "verified" / tile["package"]["archive"]),
            "signedCityModelIndexSha256": digest(args.signed / "shard/city-model-index.json"),
            "siteReviewSha256": digest(args.site), "localBoundsReviewSha256": digest(args.bounds),
            "globalBoundsReviewSha256": digest(args.clearance), "worldModelListSha256": digest(listing),
            "sourcePlacementManifestSha256": digest(args.placements), "placementReadbackSha256": digest(readback),
            "scopedImportPlanSha256": digest(plan), "placementTableSha256": digest(output / "models.tsv"),
        })
        require_new(args.output)
        output.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "signed", "site", "placements", "bounds", "clearance", "model-extents", "importer", "output"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    args = parser.parse_args()
    try:
        compose(args)
    except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Cannot compose screened Berlin entrances: {error}\n")
    print(args.output / "proof.json")


if __name__ == "__main__":
    main()
