#!/usr/bin/env python3
"""Prepare and bind follow-up floor surveys without launching DayZ."""

import argparse
from collections import Counter
from math import floor, hypot, isfinite
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from shapely.geometry import Point, shape

from extend_city_loot_batches import indexed_proposals
from package_catalog import MANIFEST, TERRAIN, BuildError, model_reference, read_json, require_new, write_json
from stage_reviewed_city_world import require, sha
from verify_city_wrp import ORIGIN


CE_FILES = ("mapgrouppos.xml", "mapgroupproto.xml", "ce-building-ids.txt")
BASELINE = "berlin-bulk-followup-inherited-ce-1"
SOURCE = "berlin-bulk-followup-floor-and-approach-source-1"
UNION = "berlin-city-and-ivy-editable-successor-1"
NAV_TILE_SIZE_M = 50
APPROACH_NAV_PAD_M = 2.


def reviewed_ce_baseline(package_dir, reviewed_dir):
    pfile = package_dir / "package-proof.json"
    package = read_json(pfile)
    ce_root = reviewed_dir / "amended"
    plan_path = ce_root / "ce-plan.json"
    plan = read_json(plan_path)
    amendment_path = reviewed_dir / "amended-loot-integration-proof.json"
    amendment = read_json(amendment_path)
    preflight_path = reviewed_dir / "reviewed-encounter-preflight.json"
    preflight = read_json(preflight_path)
    runtime = reviewed_dir / "reviewed-encounter-engine"
    launch_path, result_path, review_path = (runtime / name for name in (
        "launch.json", "result.json", "encounter-review.json"))
    launch, result, review = map(read_json, (launch_path, result_path, review_path))
    world = preflight["signedRelease"]
    models = {name: checksum for name, checksum in package["archives_sha256"].items()
              if name != TERRAIN}
    group_count = plan["selectedGroups"]
    require(package["releaseApproval"] is False
            and amendment["packageProofSha256"] == sha(pfile)
            and amendment["amendedPlanSha256"] == sha(plan_path)
            and amendment["amendedGroups"] == group_count == preflight["ce"]["retainedLootGroups"]
            == launch["expectedLootGroups"] == review["expectedLootGroups"] == review["nativeLootGroupsLoaded"]
            and plan["terrainSha256"] == package["archives_sha256"][TERRAIN]
            and plan["verifiedNativeObjectCount"] == package["nativeObjectCount"]
            and package["wrp_sha256"] == world["wrp_sha256"] == launch["compiledWrpSha256"]
            and models == world["model_archives_sha256"] == launch["modelArchivesSha256"]
            and sorted(models.values()) == sorted(plan["modelPboSha256"])
            and world["terrain_archive_sha256"] == launch["terrainArchiveSha256"]
            and launch["networkIsolated"] and launch["preflightSha256"] == sha(preflight_path)
            and result["outcome"] == "probe_reported_done"
            and result["launchSha256"] == review["launchSha256"] == sha(launch_path)
            and result["logSha256"]["engine.log"] == review["consoleSha256"] == sha(runtime / "engine.log")
            and review["format"] == "berlin-reviewed-encounter-runtime-review-1"
            and review["nativeHiveInitFinished"] and review["nativeGroupFailures"] == 0
            and review["nativeInitialLootItems"] > 0, "Previous native CE evidence does not bind")
    mission = runtime / "runtime/mpmissions" / launch["mission"]
    files = {name: sha(ce_root / name) for name in CE_FILES}
    require(files == {name: plan["files"][name] for name in CE_FILES}
            and all(files[name] == launch["missionFilesSha256"][name] == sha(mission / name)
                    for name in CE_FILES[:2]), "The measured mission used different CE files")
    groups = ET.parse(ce_root / CE_FILES[0]).getroot().findall("group")
    ids = set((ce_root / CE_FILES[2]).read_text().splitlines())
    require(len(groups) == group_count and len(ids) == plan["selectedSurveyedGroups"],
            "Incomplete inherited CE groups or IDs")
    return {
        "format": BASELINE,
        "basePackageProofSha256": sha(pfile),
        "baseEditableWrpSha256": package["editableWrpSha256"],
        "compiledWrpSha256": package["wrp_sha256"],
        "baseTerrainArchiveSha256": plan["terrainSha256"],
        "nativeMeasuredTerrainArchiveSha256": launch["terrainArchiveSha256"],
        "ceExport": str(ce_root),
        "cePlanSha256": sha(plan_path),
        "ceFilesSha256": files,
        "inheritedCeGroupCount": group_count,
        "nativeInitialLootItems": review["nativeInitialLootItems"],
        "nativeRuntimeProofsSha256": {path.name: sha(path) for path in (launch_path, result_path, review_path)},
        "releaseApproval": False,
    }


def baseline(args):
    require_new(args.output)
    write_json(args.output, reviewed_ce_baseline(args.package, args.reviewed))


def approach(row, placement):
    entry = row["interior"]["entrance"]
    east, north, up = entry["localXYZ"]
    inward_x, inward_z = entry["inwardXY"]
    require(abs(hypot(inward_x, inward_z)-1.) <= 1e-6 and entry["widthM"] >= 1.30
            and entry["clearHeightM"] >= 2.10, f"Invalid surveyed doorway: {row['id']}")
    base_x, base_y, base_z = placement["restoredOriginDayzXYZ"]
    x, y, z = base_x + east, base_y + up, base_z + north
    requested = [x, y, z]
    return {
        "cityGmlId": row["id"], "worldObjectId": placement["wrpId"], "nativeClass": row["className"],
        "openingWidthM": entry["widthM"], "openingHeightM": entry["clearHeightM"],
        "inwardDirectionXZ": [inward_x, inward_z], "thresholdDayzXYZ": requested,
        "nearInsideDayzXYZ": [x + inward_x*.65, y, z + inward_z*.65],
        "exteriorGroundQueriesDayzXZ": [[x-inward_x*d, z-inward_z*d]
                                       for d in (1.9, 1.6, 1.3, 1., .7, .4, .1)],
        "approachMovementAndOpeningVerifiedInGame": False,
    }


def approach_tiles(anchors):
    tiles = set()
    for row in anchors:
        near_x, _, near_z = row["nearInsideDayzXYZ"]
        points = [*row["exteriorGroundQueriesDayzXZ"], (near_x, near_z)]
        x, z = zip(*points, strict=True)
        ranges = [(floor((min(values) - APPROACH_NAV_PAD_M) / NAV_TILE_SIZE_M),
                   floor((max(values) + APPROACH_NAV_PAD_M) / NAV_TILE_SIZE_M)) for values in (x, z)]
        (west, east), (south, north) = ranges
        require(0 <= west <= east < 983 and 0 <= south <= north < 983, "Approach outside Berlin capture grid")
        tiles.update((column, index) for column in range(west, east + 1) for index in range(south, north + 1))
    return sorted(tiles, key=lambda tile: (tile[1], tile[0]))


def source(args):
    append_path = args.candidate / "proof.json"
    append = read_json(append_path)
    screen = read_json(args.screen)
    carried = read_json(args.inherited_ce)
    readback = append["readback"]
    require(append["format"] == "berlin-bulk-screened-city-append-1"
            and screen["format"] == "berlin-bulk-native-building-placement-screen-1"
            and carried["format"] == BASELINE
            and carried["baseEditableWrpSha256"] == append["parentEditableWrpSha256"] == screen["editableWorldSha256"]
            and append["screenSha256"] == sha(args.screen)
            and readback["inheritedTerrainAndObjectsByteIdentical"] and not readback["removedObjects"]
            and append["releaseApproval"] is False and carried["releaseApproval"] is False,
            "Expected an exact append on the inherited CE world")
    placed = {row["cityGmlId"]: row for row in readback["appendedBuildings"]}
    require(placed and len(placed) == len(readback["appendedBuildings"]) == append["safelyAppended"]
            and len({row["wrpId"] for row in placed.values()}) == len(placed), "Incomplete or repeated append")
    old_ce = Path(carried["ceExport"])
    require(sha(old_ce / "ce-plan.json") == carried["cePlanSha256"]
            and all(sha(old_ce / name) == checksum for name, checksum in carried["ceFilesSha256"].items()),
            "Inherited CE files changed since the native check")
    inherited_ids = set((old_ce / CE_FILES[2]).read_text().splitlines())
    inherited_classes = {row.attrib["name"].casefold()
                         for row in ET.parse(old_ce / CE_FILES[1]).getroot().findall("group")}
    require(placed.keys().isdisjoint(inherited_ids), "New city sites overlap previously measured IDs")
    source_files, attached, eligible, anchors = {}, {}, [], []
    point_ids, source_classes, held = set(), set(), {}
    coverage = Counter()
    for tile, ids in sorted(screen["clearByTile"].items()):
        wanted = placed.keys() & set(ids)
        if not wanted:
            continue
        path = args.geometry / tile / "placements.json"
        selected_proof = screen["tileResults"][tile]
        source_files[tile] = sha(path)
        original = read_json(path)
        require(source_files[tile] == selected_proof["surveyedPlacementsSha256"]
                and original["world"] == "berlinfull" and original["tile"] == tile,
                f"Changed official building site survey {tile}")
        for row in original["buildings"]:
            identity = row["id"]
            if identity not in wanted:
                continue
            placement = placed[identity]
            checked = screen["buildingResults"][identity]
            model_path = model_reference(row["model"])
            class_name = row["className"]
            require(identity not in attached and class_name.casefold() not in source_classes | inherited_classes
                    and class_name == f"Land_{Path(model_path).stem}"
                    and model_path == checked["nativeModelPath"] == placement["name"]
                    and row["dayzXYZ"] == placement["requestedDayzXYZ"] == checked["dayzXYZ"]
                    and not (checked["worldContacts"] or checked["candidateContacts"] or checked["projectedTrafficContacts"])
                    and max(placement["axisErrorM"]) <= .002, f"Changed screened building placement {identity}")
            attached[identity] = placement | {"nativeClass": class_name, "nativeOdolSha256": checked["nativeOdolSha256"],
                                              "sourceTile": tile}
            source_classes.add(class_name.casefold())
            slots = row["interior"].get("lootSlots") or []
            if not row["interior"].get("entrance") or not slots:
                held[identity] = "no_authored_door_or_floor_slots"
                continue
            current_ids = {slot["id"] for slot in slots}
            require(len(current_ids) == len(slots) and point_ids.isdisjoint(current_ids),
                    f"Malformed or repeated floor point in {identity}")
            footprint = shape(row["footprintUtm"])
            require(footprint.is_valid, f"Invalid surveyed footprint: {identity}")
            for slot in slots:
                east, north, up = slot["localXYZ"]
                nominal = slot["dayzXYZ"]
                recovered = [base+offset for base, offset in
                             zip(placement["restoredOriginDayzXYZ"], (east, up, north), strict=True)]
                require(slot["usage"] == "floor" and all(map(isfinite, nominal))
                        and max(abs(actual-expected) for actual, expected in zip(recovered, nominal, strict=True)) <= .002
                        and footprint.covers(Point(nominal[0]+ORIGIN[0], nominal[2]+ORIGIN[1])),
                        f"Proposed floor point leaves its surveyed building: {slot['id']}")
            point_ids.update(current_ids)
            eligible.append(row)
            anchors.append(approach(row, placement))
            coverage[tile] += 1
    require(attached.keys() == placed.keys() and point_ids, "Incomplete authoritative placed cohort")
    require_new(args.output)
    with TemporaryDirectory(prefix="berlin-placed-floor-handoff-", dir=args.output.parent) as temp:
        temp = Path(temp)
        proposal = temp / "proposals.json"
        batch = temp / "batches"
        write_json(proposal, {"world": "berlinfull", "buildings": eligible})
        subprocess.run([args.importer, "loot-source-batches", batch, proposal], check=True)
        manifest_path = batch / "placement-batches.json"
        manifest = read_json(manifest_path)
        signed = {row["name"]: (identity, row["nativeClass"]) for identity, row in attached.items()}
        split = [batch / row["placements"] for row in manifest["batches"]]
        require(indexed_proposals(split, signed) == indexed_proposals([proposal], signed)
                and manifest["floorPoints"] == len(point_ids) and manifest["buildings"] == len(eligible),
                "Rust batch export changed the exact selected cohort")
        manifest["sources"][0]["path"] = str(args.output / proposal.name)
        require(manifest["sources"][0]["sha256"] == sha(proposal), "Rust source hash mismatch")
        manifest_path.unlink()
        write_json(manifest_path, manifest)
        proposal.rename(batch / proposal.name)
        write_json(batch / "placed-buildings.json", attached)
        write_json(batch / "entrance-anchors.json", {
            "format": "berlin-signed-followup-unmeasured-entrance-anchors-1", "cases": anchors,
        })
        tiles = approach_tiles(anchors)
        tiles_path = batch / "required-approach-tiles.tsv"
        tiles_path.write_text("x\tz\n" + "".join(f"{x}\t{z}\n" for x, z in tiles), encoding="utf-8")
        write_json(batch / "proof.json", {
            "format": SOURCE,
            "cityPlacementProofSha256": sha(append_path), "cityCandidateEditableWrpSha256": append["editableWrpSha256"],
            "parentEditableWrpSha256": append["parentEditableWrpSha256"],
            "inheritedPlacementCount": readback["preservedObjectsExact"],
            "inheritedCeProofSha256": sha(args.inherited_ce), "inheritedCeGroupCount": carried["inheritedCeGroupCount"],
            "placementScreenSha256": sha(args.screen), "officialTileSourcesSha256": source_files,
            "appendedBuildingCount": len(placed), "floorPointCount": len(point_ids), "buildingsByTile": dict(coverage),
            "heldSites": held, "placedBuildingsSha256": sha(batch / "placed-buildings.json"),
            "entranceAnchorsSha256": sha(batch / "entrance-anchors.json"),
            "requiredApproachTilesSha256": sha(tiles_path), "requiredApproachTileCount": len(tiles),
            "placementBatchesSha256": sha(manifest_path), "nativeSameWorldVerificationPending": True,
            "releaseApproval": False,
        })
        require_new(args.output)
        batch.rename(args.output)


def union_inputs(args):
    prepared_path = args.source / "proof.json"
    prepared = read_json(prepared_path)
    final = read_json(args.union)
    require(prepared["format"] == SOURCE and final["format"] == UNION
            and prepared["cityPlacementProofSha256"] == final["cityPlacementProofSha256"]
            and prepared["cityCandidateEditableWrpSha256"] == final["cityEditableWrpSha256"]
            and prepared["parentEditableWrpSha256"] == final["parentEditableWrpSha256"]
            and prepared["appendedBuildingCount"] == final["appendedCityBuildings"]
            and prepared["inheritedPlacementCount"] + prepared["appendedBuildingCount"] == final["preservedCityCandidatePlacements"]
            and final["preservedCityCandidatePlacements"] + final["appendedIvyPlants"] == final["editableWorldPlacements"]
            and final["inheritedTerrainAndCityPlacementBytesIdentical"]
            and all(row["releaseApproval"] is False for row in (prepared, final)),
            "The exact city placement and combined editable union do not match")
    for name, key in (("placed-buildings.json", "placedBuildingsSha256"),
                      ("entrance-anchors.json", "entranceAnchorsSha256"),
                      ("required-approach-tiles.tsv", "requiredApproachTilesSha256"),
                      ("placement-batches.json", "placementBatchesSha256")):
        require(sha(args.source / name) == prepared[key], f"Changed staged input {name}")
    manifest = read_json(args.source / "placement-batches.json")
    for batch in manifest["batches"]:
        relative = Path(batch["placements"])
        require(len(relative.parts) == 1 and sha(args.source / relative) == batch["sha256"],
                f"Changed floor batch {relative}")
    return prepared_path, prepared, final, manifest


def emit_bound(output, source, manifest, editable_sha, proof):
    require_new(output)
    with TemporaryDirectory(prefix="berlin-followup-bound-", dir=output.parent) as temp:
        ready = Path(temp) / "bound"
        ready.mkdir()
        proposals = source / "proposals.json"
        require(len(manifest["sources"]) == 1 and manifest["sources"][0]["sha256"] == sha(proposals),
                "Changed authoritative floor proposals")
        manifest["sources"][0]["path"] = str(output / proposals.name)
        manifest["editableWrpSha256"] = editable_sha
        for name in (proposals.name, "entrance-anchors.json", "required-approach-tiles.tsv",
                     *(row["placements"] for row in manifest["batches"])):
            shutil.copyfile(source / name, ready / name)
        write_json(ready / "placement-batches.json", manifest)
        write_json(ready / "proof.json", proof | {"boundPlacementBatchesSha256": sha(ready / "placement-batches.json")})
        require_new(output)
        ready.rename(output)


def union_receipt(args, prepared_path, prepared, final):
    return {
        "sourceProofSha256": sha(prepared_path), "unionProofSha256": sha(args.union),
        "editableWrpSha256": final["editableWrpSha256"], "editableWorldPlacements": final["editableWorldPlacements"],
        "entranceAnchorsSha256": prepared["entranceAnchorsSha256"],
        "requiredApproachTilesSha256": prepared["requiredApproachTilesSha256"],
        "inheritedCeGroupCount": prepared["inheritedCeGroupCount"],
        "floorPointCount": prepared["floorPointCount"], "requiredApproachTileCount": prepared["requiredApproachTileCount"],
        "nativeFloorAndEntranceRunsPending": True,
        "releaseApproval": False,
    }


def unite(args):
    prepared_path, prepared, final, manifest = union_inputs(args)
    emit_bound(args.output, args.source, manifest, final["editableWrpSha256"],
               union_receipt(args, prepared_path, prepared, final) | {
                   "format": "berlin-bulk-followup-exact-editable-runtime-input-1",
                   "signedPackageBindingPending": True,
               })


def bind(args):
    prepared_path, prepared, final, manifest = union_inputs(args)
    package_path = args.package / "package-proof.json"
    package = read_json(package_path)
    compiler = read_json(args.compiler)
    catalog = args.package / "catalog"
    catalog_manifest = read_json(catalog / MANIFEST)
    nonterrain = {name: checksum for name, checksum in package["archives_sha256"].items()
                  if name != TERRAIN}
    archive_names = [row["archive"] for row in catalog_manifest["packages"]]
    require(package["format"] == "berlin-city-and-ivy-signed-private-1"
            and compiler["format"] == "berlin-city-and-ivy-native-compiler-input-1"
            and package["combinedPlacementProofSha256"] == compiler["combinedPlacementProofSha256"] == sha(args.union)
            and final["editableWrpSha256"] == compiler["editableWrpSha256"] == package["editableWrpSha256"]
            and package["compilerStageProofSha256"] == sha(args.compiler)
            and package["catalog_sha256"] == sha(catalog / MANIFEST)
            and len(archive_names) == len(set(archive_names)) == len(package["archives_sha256"])
            and set(archive_names) == package["archives_sha256"].keys()
            and nonterrain == compiler["expectedNonTerrainArchivesSha256"]
            and package["nativeObjectCount"] == compiler["editableObjectCount"] == final["editableWorldPlacements"]
            and "object IDs/transforms" in package["physicalCheckOutput"]
            and package["releaseApproval"] is False, "The compiler and final signed package do not match the union")
    expected = read_json(args.source / "placed-buildings.json")
    actual = {}
    for digest in catalog_manifest["city_model_indexes"]:
        index = catalog / f"city-model-index-{digest}.json"
        require(sha(index) == digest, f"Changed native model index {index.name}")
        for tile in read_json(index)["tiles"]:
            archive = tile["package"]["archive"]
            require(archive in package["archives_sha256"], f"Unsigned selected model archive {archive}")
            for model in tile["models"]:
                identity = model["cityGmlId"]
                if identity not in expected:
                    continue
                wanted = expected[identity]
                require(identity not in actual and model["path"] == wanted["name"]
                        and model["className"] == wanted["nativeClass"]
                        and model["odolSha256"] == wanted["nativeOdolSha256"],
                        f"Final signed model changed for {identity}")
                actual[identity] = archive
    require(actual.keys() == expected.keys(), "Final signed catalogue lacks a selected building")
    emit_bound(args.output, args.source, manifest, package["editableWrpSha256"],
               union_receipt(args, prepared_path, prepared, final) | {
                   "format": "berlin-bulk-followup-exact-signed-runtime-input-1",
                   "packageProofSha256": sha(package_path), "compiledWrpSha256": package["wrp_sha256"],
                   "terrainArchiveSha256": package["archives_sha256"][TERRAIN],
                   "archiveInventorySha256": package["archives_sha256"], "signedSurveyedBuildingArchiveMap": actual,
               })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for function, names in (
        (baseline, ("reviewed", "package", "output")),
        (source, ("candidate", "screen", "geometry", "inherited-ce", "importer", "output")),
        (unite, ("source", "union", "output")),
        (bind, ("source", "union", "package", "compiler", "output")),
    ):
        command = commands.add_parser(function.__name__)
        for name in names:
            command.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
        command.set_defaults(function=function)
    args = parser.parse_args()
    try:
        args.function(args)
    except (BuildError, KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Berlin follow-up staging: {error}\n")


if __name__ == "__main__":
    main()
