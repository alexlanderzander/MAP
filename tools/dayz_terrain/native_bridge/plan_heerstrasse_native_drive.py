#!/usr/bin/env python3
"""Bind measured Heerstraße wheel and roadway controls to one editable Berlin world."""

import argparse
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_build"))
from package_catalog import read_json, require_new, write_json
from verify_city_wrp import digest, require


START_WEST = -10
END_EAST = 110
NO_NATIVE_EVIDENCE = {"roadwayProbeVerified": False, "nativeWheelContactVerified": False,
                      "poweredDriveVerified": False, "windowsClientVerified": False}


def points(bridge, east, bridge_length):
    seen = {}
    for row in bridge:
        station = row["stationFromEastAbutmentM"]
        require(abs(station + bridge_length - row["stationFromWestAbutmentM"]) < 1e-8,
                "The west and east bridge station systems differ")
        key = round(station, 5), row["offsetM"]
        require(key not in seen and row["shellRoofY"] < row["pavementY"], "Malformed bridge and landing collision datum")
        seen[key] = {"alongFromEastAbutmentM": station, "laneOffsetM": row["offsetM"],
                     "expectedDayzXYZ": [row["dayzXZ"][0], row["pavementY"], row["dayzXZ"][1]],
                     "expectedRigidRoofM": row["shellRoofY"], "surfaceSource": row["model"]}
    bridge_count = len(seen)
    held = []
    for row in east:
        station, offset = row["stationM"], row["offsetM"]
        key = station, offset
        reference = row["expectedReferenceM"]
        source = row["sourceReadback"]
        if reference is None:
            held.append(row["id"])
            continue
        point = [row["dayzXZ"][0], reference, row["dayzXZ"][1]]
        if key in seen:
            require(math.dist(point, seen[key]["expectedDayzXYZ"]) < .001, "Conflicting roadway evidence at the east abutment")
            continue
        rigid = None
        if row.get("aboveCandidateRigidContactShellWithin3mm"):
            # The compiler can change the millimetric mesh buffer. This is the nominal cap.
            rigid = reference - .009
        require(source and all(abs(hit["heightM"]-reference) < .001 for hit in source.values()),
                "The previous driving grid differs from the exact authored roadway")
        seen[key] = {"alongFromEastAbutmentM": station, "laneOffsetM": offset,
                     "expectedDayzXYZ": point, "expectedRigidRoofM": rigid, "surfaceSource": sorted(source)}
    controls = sorted(seen.values(), key=lambda row: (row["alongFromEastAbutmentM"], row["laneOffsetM"]))
    for index, row in enumerate(controls):
        require(all(math.isfinite(value) for value in row["expectedDayzXYZ"]), "Non-finite measured roadway point")
        row["id"] = index
    require(len(held) == 5 and len(controls) > 400, "The reviewed source missed part of the old driving grid")
    return controls, bridge_count, held


def route_cases(controls, bridge_length):
    center = {round(row["alongFromEastAbutmentM"], 6): row["expectedDayzXYZ"]
              for row in controls if row["laneOffsetM"] == 0}
    east_station = float(END_EAST)
    west_station = round(START_WEST-bridge_length, 6)
    west, east = center[west_station], center[east_station]
    length = math.hypot(east[0]-west[0], east[2]-west[2])
    require(abs(length-(east_station-west_station)) < .002, "The measured Heerstraße line is not the expected straight crossing")
    survey_seam = [(-bridge_length, "west_landing"), (-bridge_length/2, "bridge_center"),
                   (0., "east_abutment"), (50., "east_grounded_road")]
    legs = []
    for label, direction, start, end, station in (
            ("west_to_east", 1, west, east, west_station),
            ("east_to_west", -1, east, west, east_station)):
        checks = sorted(({"id": name, "routeProgressM": (seam-station)*direction}
                         for seam, name in survey_seam), key=lambda row: row["routeProgressM"])
        require(len(checks) == 4 and 0 < checks[0]["routeProgressM"] < checks[-1]["routeProgressM"] < length,
                "The planned stock vehicle bypasses a measured seam")
        # A wheel can have contact on a lower road. Compare chassis altitude separately
        # against the measured deck along the complete route, including both landings.
        height_anchors = sorted(([(key-station)*direction, point[1]] for key, point in center.items()
                                 if -1e-6 <= (key-station)*direction <= length+1e-5), key=lambda row: row[0])
        require(height_anchors[0][0] == 0 and abs(height_anchors[-1][0]-length) < .001,
                "The surveyed height profile does not span the whole test route")
        legs.append({"id": label, "launchDayzXYZ": start, "stopDayzXYZ": end, "routeLengthM": length,
                     "seams": checks, "surveyedChassisRouteProfile": height_anchors,
                     "factoryStockVehicle": "Hatchback_02", "poweredDriverRequired": True})
    return legs


def prepare(args):
    require_new(args.output)
    join_path, world_path = args.join / "proof.json", args.world / "proof.json"
    join, world, road = map(read_json, (join_path, world_path, args.road_proof))
    bridge_grid = args.join / "extended-bridge-static-grid.json"
    require(world["releaseApproval"] is False and world["exactHeerstrasseSourceProofSha256"] == digest(join_path)
            and world["retainedTerrainMaterialsAnd303438ObjectsByteExact"] is True
            and world["westToeStillHeld"]
            and digest(args.world / "berlinfull.wrp") == world["editableWrpSha256"]
            and join["extendedBridgeStaticGridSha256"] == digest(bridge_grid)
            and road["drivingGridSourceReadbackSha256"] == digest(args.road_grid)
            and join["westShoreAndRiseGuards"]["westernToeExtensionApproved"] is False,
            "The road grades, joined geometry, and exact merged world no longer match their survey")
    length = join["surveyedBridgeLengthM"]
    controls, bridge_count, held = points(read_json(bridge_grid), read_json(args.road_grid), length)
    legs = route_cases(controls, length)
    if args.successor:
        successor_file = args.successor / "proof.json"
        successor, disjoint = map(read_json, (successor_file, args.disjoint_review))
        require(successor["releaseApproval"] is False
                and successor["parentEditableWrpSha256"] == world["editableWrpSha256"] == disjoint["mergedAppendOnlyParentSha256"]
                and successor["parentPlacementProofSha256"] == digest(world_path) == disjoint["mergedParentProofSha256"]
                and successor["mergeDisjointReviewSha256"] == digest(args.disjoint_review)
                and successor["preservedTerrainMaterialAndInheritedObjectsByteExact"] is True
                and disjoint["mergedTerrainMaterialsAndAll303438AncestorObjectsExact"] is True
                and digest(args.successor / "berlinfull.wrp") == successor["editableWrpSha256"],
                "The further city placements do not have a verified disjoint native route handoff")
        world_path, world = successor_file, successor
    write_json(args.output, {"format": "riffy-berlin-heerstrasse-native-drive-plan-1",
                             "editableWrpSha256": world["editableWrpSha256"], "worldProofSha256": digest(world_path),
                             "joinedRoadProofSha256": digest(join_path), "bridgeGridSha256": digest(bridge_grid),
                             "eastGridSha256": digest(args.road_grid), "eastRoadProofSha256": digest(args.road_proof),
                             "bridgeSurveyLengthM": length, "westToeHeldAtWestStationM": -15,
                             "roadwayQueryMetresAboveExpectedRoad": 1.5, "roadwayControlToleranceM": .085,
                             "rigidGeometryToleranceM": .055, "staticControlCount": len(controls),
                             "measuredBridgeAndWestLandingControlCount": bridge_count, "eastNoReferencePointIds": held,
                             "targetMaxLateralOffsetM": 2.4, "minimumLoadedWheelsAtSeam": 2,
                             "minimumFractionTicksWithThreeLoadedWheels": .80, "maxExpectedSpeedKmh": 24,
                             "controls": controls, "drives": legs, **NO_NATIVE_EVIDENCE, "releaseApproval": False})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("world", "join", "road-grid", "road-proof", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--successor", type=Path)
    parser.add_argument("--disjoint-review", type=Path)
    try:
        args = parser.parse_args()
        require(bool(args.successor) == bool(args.disjoint_review), "Give both the descendant and its exact disjoint proof")
        prepare(args)
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(2, f"Heerstraße drive plan: {error}\n")


if __name__ == "__main__":
    main()
