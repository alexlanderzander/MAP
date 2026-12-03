#!/usr/bin/env python3
"""Prepare bounded native navigation capture ranges and signed floor approach test cases."""

import argparse
from hashlib import sha256
import math
from pathlib import Path
import re
import struct
import sys
from tempfile import TemporaryDirectory

from shapely.geometry import Point, shape

from package_catalog import CITY, ROOT, BuildError, pbo_members, pbo_prefix, read_json, require_new, write_json
from verify_city_wrp import digest, require

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dayz_assets"))
from native_ground import NativeGround


FRAME = (368000., 5796000., 417152., 5845152.)
LABEL = re.compile(r"[a-z0-9][a-z0-9-]*")
FLOOR_LOOT_OFFSET_M = .05
OUTSIDE_DISTANCE_M = 1.25
NEAR_INSIDE_RANGE_M = (.6, 6.)
MAX_SILL_HEIGHT_DIFFERENCE_M = .30
MIN_EDGE_CLEARANCE_M = .25


def bound_path(directory, row):
    path = (directory / row["path"]).resolve(strict=True)
    require(digest(path) == row["sha256"], f"Changed approved placement evidence: {path.name}")
    return path


def package_members(path, prefix):
    with path.open("rb") as file:
        require(pbo_prefix(file) == prefix, f"Unexpected signed PBO prefix: {path.name}")
        return {name.lower().replace("\\", "/") for name, _, _ in pbo_members(file)}


def previous_grid(path):
    with path.open("rb") as file:
        raw = file.read(36)
    require(raw[:8] == b"DZGC\1\0\0\0" and len(raw) == 36 and struct.unpack_from("<I", raw, 8)[0] >= 24,
            "Expected the existing Berlin native geometry capture header")
    world_x, world_z, width, length, columns, rows = struct.unpack_from("<4f2i", raw, 12)
    require((world_x, world_z, width, length, columns, rows) == (49150., 49150., 50., 50., 983, 983),
            "The historical native grid does not match the Berlin planning convention")
    return {"columns": columns, "rows": rows, "tileWidthM": width, "tileLengthM": length,
            "planningOriginDayzXZ": [0, 0], "legacyReferenceHeaderOnly": True,
            "legacyCaptureHeaderSha256": sha256(raw).hexdigest(),
            "captureAgainstThisExactSignedWorldPending": True}


def authenticated_sources(args):
    world_file = args.world / "verified-world.json"
    world = read_json(world_file)
    edited = args.world / "berlinfull.wrp"
    require(digest(edited) == world["editableWrpSha256"], "Unexpected editable WRP")
    readback_file = args.world / "city-placement-readback.json"
    require(world["mergedCityPlacementReadbackSha256"] == digest(readback_file), "Changed native city placement readback")
    placement_readback = {row["cityGmlId"]: row for row in read_json(readback_file)["appendedModelPlacements"]}

    receipt_file = args.accepted / "package-acceptance-proof.json"
    package = args.accepted / "package"
    signed_file = package / "package-proof.json"
    accepted, signed = read_json(receipt_file), read_json(signed_file)
    loot = args.accepted / "loot-diagnostics"
    staged_file = loot / "offline-stage-proof.json"
    source_file = args.loot_source / "source-extension-proof.json"
    staged, source = read_json(staged_file), read_json(source_file)
    shelf = signed["archives_sha256"]
    require(accepted["packageProofSha256"] == staged["packageProofSha256"] == digest(signed_file)
            and world["editableWrpSha256"] == staged["editableWrpSha256"] == source["editableWrpSha256"]
            and accepted["primaryNative"]["bakedWrpSha256"] == staged["bakedWrpSha256"] == signed["wrp_sha256"]
            and staged["sourceExtensionProofSha256"] == digest(source_file)
            and source["signedModelIndexSha256s"] == world["modelIndexSha256s"],
            "The source placements, signed native world and staged loot runs do not describe the same build")
    tile = read_json(args.tile_review)
    name = tile["tile"]
    group = next(group for group in world["signedTileIndexes"] if name in group["tiles"])
    cohort = next(row for row in world["newCityCohorts"] if row["tile"] == name)
    require(tile["placementApproved"] is True and not tile["unresolvedDoorwayChecks"]
            and not tile["unresolvedTerrainChecks"] and not tile["unresolvedExistingObjectConflicts"]
            and cohort["surveyPreflightSha256"] == digest(args.tile_review)
            and tile["nativeIndexSha256"] == group["index"]["sha256"]
            and shelf[f"berlin_city_{name}.pbo"] == tile["signedArchiveSha256"],
            "The selected tile no longer matches its placement and signing approval")
    official = read_json(args.placements)
    matching = [row for row in source["newSourceTiles"] if row["tile"].lower() == name]
    require(official["tile"].lower() == name and official["crs"] == "EPSG:25833"
            and len(matching) == 1 and matching[0]["placementsSha256"] == digest(args.placements),
            "The selected entrances do not belong to the authenticated signed loot source")
    door_review = bound_path(args.tile_review.parent, tile["placementEvidence"]["doorways"])
    bound_path(args.tile_review.parent, tile["placementEvidence"]["terrain"])
    doors = {row["buildingId"]: row for row in read_json(door_review)["priorOutwardDoorlineCases"]}
    index = package / "catalog/city-model-index.json"
    if not index.is_file():
        index = Path(group["index"]["path"])
    require(digest(index) == group["index"]["sha256"], "Changed native ODOL model index")
    indexed = next(record for record in read_json(index)["tiles"] if record["tile"] == name)
    model_index = {row["cityGmlId"]: row for row in indexed["models"]}

    addons = package / "release/@BerlinFull/addons"
    terrain_pbo, model_pbo = addons / "berlinfull.pbo", addons / f"berlin_city_{name}.pbo"
    require(digest(terrain_pbo) == staged["terrainPboSha256"] == shelf[terrain_pbo.name]
            and digest(model_pbo) == shelf[model_pbo.name], "The signed terrain or proposed floor archive changed")
    terrain_members = package_members(terrain_pbo, ROOT)
    require("berlinfull.wrp" in terrain_members, "Missing signed Havel native WRP")
    members = package_members(model_pbo, f"{CITY}/{name}")
    require(members == {"config.bin"} | {Path(row["path"]).name for row in model_index.values()},
            "The signed Havel model archive has different P3D membership")

    batch_rows = {}
    for batch, record in staged["batches"].items():
        plan = loot / "plans" / f"{batch}.json"
        runtime = loot / f"runtime-{batch}"
        require(record["planSha256"] == digest(plan)
                and record["stagedSignedContentSha256"] == digest(runtime / "signed-content.sha256"),
                f"Changed staged loot plan or runtime receipt: {batch}")
        doc = read_json(plan)
        require(doc["terrainSha256"] == shelf["berlinfull.pbo"] and doc["bakedWrpSha256"] == signed["wrp_sha256"]
                and doc["modelPbos"] == {key: value for key, value in shelf.items() if key != "berlinfull.pbo"},
                f"Staged loot plan uses another loadout: {batch}")
        for row in doc["buildings"]:
            if row["model"].rsplit("/", 2)[1] == name:
                require(row["id"] not in batch_rows, f"Repeated native floor building: {row['id']}")
                batch_rows[row["id"]] = (row, batch, record["planSha256"])
    original = {row["id"]: row for row in official["buildings"]}
    matching_floor_rows = {key for key, row in original.items() if row["interior"].get("lootSlots")}
    require(batch_rows.keys() == matching_floor_rows and all(key in placement_readback for key in batch_rows),
            "A signed current tile floor or placed ODOL origin is missing from the staged native plans")
    scope = {
        "editableWrpSha256": world["editableWrpSha256"], "bakedWrpSha256": signed["wrp_sha256"],
        "terrainPboSha256": shelf[terrain_pbo.name],
        "modelPbos": {archive: value for archive, value in shelf.items() if archive != terrain_pbo.name},
        "packageProofSha256": digest(signed_file), "offlineLootStageProofSha256": digest(staged_file),
        "tileReviewSha256": digest(args.tile_review), "sourcePlacementsSha256": digest(args.placements),
        "doorwaySourceReviewSha256": digest(door_review), "signedIndexSha256": digest(index),
        "terrainAlreadyContainsNavmesh": any(value.endswith(".nm") for value in terrain_members),
        "nativeSignedTile": name, "tileFloorBuildings": len(batch_rows),
        "tileLootFloorPoints": sum(len(row["points"]) for row, _, _ in batch_rows.values()),
    }
    return edited, scope, original, model_index, batch_rows, placement_readback, doors


def proposal(building, signed, staged, receipt, ground):
    room, anchor = building["interior"], building["dayzXYZ"]
    points = {row["id"]: row["dayzXYZ"] for row in room["lootSlots"]}
    require(room["axes"] == "x_east_y_north_z_up_metres"
            and signed["path"] == staged["model"] == receipt["name"]
            and receipt["wrpId"] == staged["wrpId"] and signed["className"] == staged["className"]
            and anchor == receipt["requestedDayzXYZ"] == staged["origin"]
            and points == {row["id"]: row["dayzXYZ"] for row in staged["points"]},
            f"Different signed model origin or floor data for {building['id']}")
    portal = room["entrance"]
    east, north, up = portal["localXYZ"]
    u, v = portal["inwardXY"]
    require(abs(math.hypot(u, v) - 1.) < 1e-6 and portal["widthM"] > 2 * MIN_EDGE_CLEARANCE_M,
            f"Invalid surveyed doorway orientation or width: {building['id']}")
    x, y, z = (sum(pair) for pair in zip(anchor, (east, up, north), strict=True))
    outside_x, outside_z = x - OUTSIDE_DISTANCE_M * u, z - OUTSIDE_DISTANCE_M * v
    outside_y = ground.height(outside_x + FRAME[0], outside_z + FRAME[1])
    footprint = shape(building["footprintUtm"])
    require(not footprint.covers(Point(outside_x + FRAME[0], outside_z + FRAME[1]))
            and abs(outside_y - y) <= MAX_SILL_HEIGHT_DIFFERENCE_M,
            f"Exterior trial point absent or too far from the surveyed threshold height: {building['id']}")
    candidates = []
    for name, point in points.items():
        fx, fy, fz = point
        depth = (fx - x) * u + (fz - z) * v
        side = (fx - x) * v - (fz - z) * u
        if not NEAR_INSIDE_RANGE_M[0] <= depth <= NEAR_INSIDE_RANGE_M[1]:
            continue
        opening_side = abs(side) * OUTSIDE_DISTANCE_M / (depth + OUTSIDE_DISTANCE_M)
        edge = portal["widthM"] / 2. - opening_side
        floor_y = fy - FLOOR_LOOT_OFFSET_M
        if (edge >= MIN_EDGE_CLEARANCE_M and abs(floor_y - y) <= MAX_SILL_HEIGHT_DIFFERENCE_M
                and footprint.covers(Point(fx + FRAME[0], fz + FRAME[1]))):
            candidates.append((math.hypot(depth, side), name, point, floor_y, depth, edge))
    require(candidates, f"No signed near-door floor point fits the screened doorway aperture: {building['id']}")
    _, name, point, floor_y, depth, edge = min(candidates)
    return {
        "doorThresholdDayzXYZ": [x, y, z], "doorInwardDayzXZ": [u, v],
        "doorSourceWidthM": portal["widthM"], "doorSourceClearHeightM": portal["clearHeightM"],
        "exteriorApproachDayzXYZ": [outside_x, outside_y, outside_z],
        "lootPointId": name, "lootPointDayzXYZ": point, "requestedFloorDayzXYZ": [point[0], floor_y, point[2]],
        "signedFloorDistanceInsideM": depth, "plannedCentrelineDoorEdgeClearanceM": edge,
        "approachTerrainToThresholdDeltaM": outside_y - y, "floorToThresholdDeltaM": floor_y - y,
    }


def capture_ranges(cases, grid):
    areas = {}
    for case in cases:
        seen = areas.setdefault(case["captureArea"], set())
        for name in ("exteriorApproachDayzXYZ", "doorThresholdDayzXYZ", "requestedFloorDayzXYZ"):
            x, _, z = case[name]
            seen.add((math.floor(x / grid["tileWidthM"]), math.floor(z / grid["tileLengthM"])))
    result = {}
    for scope, indices in sorted(areas.items()):
        x, z = zip(*indices, strict=True)
        x0, z0, x1, z1 = min(x) - 1, min(z) - 1, max(x) + 1, max(z) + 1
        require(0 <= x0 <= x1 < grid["columns"] and 0 <= z0 <= z1 < grid["rows"], f"Capture range leaves Berlin: {scope}")
        tiles = [(col, row) for row in range(z0, z1 + 1) for col in range(x0, x1 + 1)]
        result[scope] = {"inclusiveRangeX0Z0X1Z1": [x0, z0, x1, z1], "requiredCaptureTiles": len(tiles),
                         "coordinates": tiles}
    return result


def requested_case(text):
    pieces = text.split(":")
    if len(pieces) != 3 or not pieces[0] or not all(LABEL.fullmatch(s) for s in pieces[1:]):
        raise argparse.ArgumentTypeError("Use CITYGML_ID:case-label:capture-area")
    return tuple(pieces)


def prepare(args):
    require_new(args.output)
    require(len({case[0] for case in args.case}) == len({case[1] for case in args.case}) == len(args.case),
            "Use unique building IDs and labels in the navigation pilot")
    edited, scope, buildings, models, batches, placements, doors = authenticated_sources(args)
    grid = previous_grid(args.nav_reference)
    cases = []
    with NativeGround(edited, FRAME) as ground:
        for identity, tag, area in args.case:
            row, batch, plan = batches[identity]
            model = models[identity]
            path = proposal(buildings[identity], model, row, placements[identity], ground)
            case = {
                "buildingId": identity, "wrpId": row["wrpId"], "className": row["className"], "nativeModelPath": model["path"],
                "signedOdolSha256": model["odolSha256"], "captureArea": area, "tag": tag, "lootBatch": batch,
                "lootBatchPlanSha256": plan, **path,
                "checks": [f"{tag}-runtime-roadway-floor", f"{tag}-open-ingress", f"{tag}-open-egress"],
            }
            if identity in doors:
                case["reviewedSourceDoorObstruction"] = doors[identity]
            cases.append(case)
    captures = capture_ranges(cases, grid)
    with TemporaryDirectory(prefix="signed-floor-nav-", dir=args.output.parent) as temp:
        out = Path(temp, "out")
        out.mkdir()
        for name, row in captures.items():
            path = out / f"capture-{name}.tsv"
            with path.open("x", encoding="ascii") as file:
                file.write("x\tz\n")
                file.writelines(f"{x}\t{z}\n" for x, z in row["coordinates"])
            row["suggestedTilesTsv"] = path.name
            row["suggestedTilesTsvSha256"] = digest(path)
        write_json(out / "navigation-pilot.json", {
            "format": "berlin-signed-floor-navigation-pilot-1", **scope, "grid": grid, "captureAreas": captures, "cases": cases,
            "pathQuery": {"snapRadiusM": .50, "maximumHorizontalSnapM": .50, "maximumVerticalSnapM": .35,
                          "openPassageFlags": ["WALK", "INSIDE", "DOOR"],
                          "minimumRouteWaypoints": 2, "maximumFinalWaypointErrorM": .50},
            "nativeCaptureRun": False, "nativeMeshBuilt": False, "enginePathTestsRun": False, "runtimeFloorTestsRun": False,
        })
        require_new(args.output)
        out.rename(args.output)
    print(f"Prepared {len(cases)} signed floor approaches in {len(captures)} offline nav capture areas.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("accepted", "world", "placements", "loot-source", "tile-review", "nav-reference", "output"):
        parser.add_argument("--" + field, type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--case", type=requested_case, action="append", required=True)
    try:
        prepare(parser.parse_args())
    except (BuildError, KeyError, OSError, StopIteration, TypeError, ValueError) as error:
        parser.exit(1, f"Signed floor navigation pilot: {error}\n")


if __name__ == "__main__":
    main()
