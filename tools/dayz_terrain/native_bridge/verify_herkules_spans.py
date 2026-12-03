#!/usr/bin/env python3
"""Reconcile the two Herkulesbrücke models with the WSA bridge names."""

import argparse
import hashlib
import json
from pathlib import Path
from statistics import median
import sys

from shapely import union_all
from shapely.geometry import LineString, Point, Polygon, mapping, shape

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dayz_assets"))
from citygml import CRS, GML, buildings, rings


SPAN_IDS = ("DEBEATKB10000FFL", "DEBE3DZ41D1qkLPV")
CONTROL_IDS = ("DEBEATKB10000FDj", "DEBEATKB10000FNj", "DEBEATKB10000FIn", "DEBEATKB10000Enn")
WSA_SPAN_NAMES = ("Herkulesbrücke (Plattenbrücke)", "Herkulesbrücke (Bogenbrücke)")
AXIS_LNAM = "1F3068B575410092"
ROUTE_ID = "24988317"
STATION_MATCH_TOLERANCE_M = 10.0
AREA_TOLERANCE_M2 = 0.001
LENGTH_TOLERANCE_M = 0.001


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def project_source(building):
    faces = []
    heights = []
    for polygon in building.iter(GML + "Polygon"):
        outer, *holes = list(rings(polygon))
        heights.extend(z for ring in [outer, *holes] for _, _, z in ring)
        projected = Polygon([(x, y) for x, y, _ in outer],
                            [[(x, y) for x, y, _ in ring] for ring in holes])
        if projected.area > 1e-8:
            require(projected.is_valid, "Projected CityGML face is invalid")
            faces.append(projected)
    footprint = union_all(faces)
    require(footprint.geom_type == "Polygon" and footprint.is_valid,
            "Expected one valid contiguous projected source shell")
    return footprint, [min(heights), max(heights)]


def source_shells(worklist, cache):
    relevant = set(SPAN_IDS + CONTROL_IDS)
    declared = {row["id"]: row for row in worklist["records"] if row["id"] in relevant}
    require(declared.keys() == relevant, "Bridge worklist is missing an expected source case")
    shells = {}
    hashes = {}
    for tile in sorted({row["tile"] for row in declared.values()}):
        source = cache / f"{tile}.zip"
        hashes[tile] = digest(source)
        for building in buildings(source):
            identity = building.get(GML + "id")
            if identity not in declared:
                continue
            row = declared[identity]
            prior = row["officialLoD2Shape"]
            require(identity not in shells and row["tile"] == tile
                    and prior["inputZipSha256"] == hashes[tile], "Wrong CityGML source tile")
            footprint, heights = project_source(building)
            require(abs(footprint.area - prior["projectedFaceUnionM2"]) <= AREA_TOLERANCE_M2
                    and list(footprint.bounds) == prior["projectedBoundsEpsg25833"]
                    and heights == prior["allSourceSurfaceHeightRangeMNHN"],
                    "Bridge source footprint disagrees with the audited worklist")
            shells[identity] = footprint, heights
    require(shells.keys() == relevant, "Could not read all six bridge source shells")
    return shells, declared, hashes


def axis_intersection(footprint, axis):
    line = footprint.intersection(axis)
    require(line.geom_type == "LineString" and line.length > 0,
            "Expected one continuous axis crossing of each shell")
    start, end = sorted(axis.project(Point(xy)) for xy in (line.coords[0], line.coords[-1]))
    require(abs((end - start) - line.length) <= LENGTH_TOLERANCE_M,
            "Axis interval and measured crossing length disagree")
    return start, (start + end) / 2, end


def match_spans(rows, stations):
    wsa_by_source = {
        identity: row for row in rows
        for identity in row["joinedExistingSourceFeatureIds"] if identity in CONTROL_IDS
    }
    require(wsa_by_source.keys() == set(CONTROL_IDS), "Missing independent named WSA control")
    controls = sorted((row["wsaChainageKm"] * 1000, stations[identity][1], identity)
                      for identity, row in wsa_by_source.items())
    deltas = [b[1] - a[1] for a, b in zip(controls, controls[1:])]
    require(all(delta > 0 for delta in deltas) or all(delta < 0 for delta in deltas),
            "The named WSA controls do not establish a consistent axis direction")
    direction = 1 if deltas[0] > 0 else -1
    offset = median(wsa - direction * axis for wsa, axis, _ in controls)
    residuals = [direction * axis + offset - wsa for wsa, axis, _ in controls]
    require(max(map(abs, residuals)) <= STATION_MATCH_TOLERANCE_M,
            "The official axis does not fit the named WSA controls")

    wsa_spans = {row["name"]: row for row in rows if row["name"] in WSA_SPAN_NAMES}
    require(wsa_spans.keys() == set(WSA_SPAN_NAMES), "Missing separate Herkulesbrücke WSA rows")
    assignments = {}
    for identity in SPAN_IDS:
        predicted = direction * stations[identity][1] + offset
        errors = {name: predicted - row["wsaChainageKm"] * 1000 for name, row in wsa_spans.items()}
        matches = [name for name, error in errors.items() if abs(error) <= STATION_MATCH_TOLERANCE_M]
        require(len(matches) == 1, "The shell has no unique chainage match")
        name, = matches
        assignments[identity] = (wsa_spans[name], predicted, errors)
    require(len({row["name"] for row, _, _ in assignments.values()}) == len(SPAN_IDS),
            "The two source shells map to the same WSA crossing")
    proof = {
        "axisDirectionRelativeToWSA": direction,
        "axisStationToWSAOffsetM": round(offset, 3),
        "matchToleranceM": STATION_MATCH_TOLERANCE_M,
        "maximumCalibrationResidualM": round(max(map(abs, residuals)), 3),
        "controls": [
            {"id": identity, "wsaChainageM": wsa, "axisMidpointStationM": round(axis, 3),
             "residualM": round(error, 3)}
            for (wsa, axis, identity), error in zip(controls, residuals, strict=True)
        ],
    }
    return assignments, proof


def mapped_route(connections):
    require(connections["world"] == "berlinfull" and connections["crs"] == "EPSG:25833",
            "The mapped transport route refers to the wrong world")
    west, south, *_ = connections["bbox"]
    route, = (row for row in connections["structures"] if row["osmWayId"] == ROUTE_ID)
    require(route["kind"] == "bridge" and route["name"] == "Herkulesbrücke",
            "Mapped route identity or type changed")
    return LineString([(x + west, z + south) for x, z in route["dayzPoints"]])


def build(args):
    worklist = read_json(args.worklist)
    nautical = read_json(args.nautical)
    wsa = read_json(args.wsa)
    connections = read_json(args.connections)
    require(worklist["world"] == "berlinfull" and worklist["crs"] == "EPSG:25833"
            and worklist["verticalCrs"] == "DHHN2016", "Wrong bridge worklist coordinate frame")
    axis_row, = (row for row in nautical["rows"]
                 if row["layer"] == "wtwaxs" and row["properties"]["LNAM"] == AXIS_LNAM)
    require(axis_row["properties"]["OBJNAM"] == wsa["canal"] == "Landwehrkanal",
            "The nautical axis and WSA table refer to different watercourses")
    axis = shape(axis_row["geometryEpsg25833"])
    require(axis.geom_type == "LineString" and axis.is_simple and not axis.has_z,
            "Expected a single, horizontal official waterway axis")
    shells, declared, hashes = source_shells(worklist, args.lod2_cache)
    stations = {identity: axis_intersection(footprint, axis) for identity, (footprint, _) in shells.items()}
    assignments, calibration = match_spans(wsa["records"], stations)
    route = mapped_route(connections)
    spans = []
    for identity in SPAN_IDS:
        footprint, heights = shells[identity]
        row, predicted, errors = assignments[identity]
        axis_points = [[round(value, 3) for value in axis.interpolate(station).coords[0]]
                       for station in stations[identity]]
        spans.append({
            "id": identity,
            "tile": declared[identity]["tile"],
            "wsaName": row["name"],
            "wsaChainageKm": row["wsaChainageKm"],
            "wsaReportedUndersideLeftCentreRightMAboveNHN": row["reportedUndersideLeftCentreRightMAboveNHN"],
            "wsaNavigationWidthM": row["navigationWidthM"],
            "wsaPage": row["page"],
            "wsaSourcePositionsGeoreferenced": False,
            "estimatedCrossingChainageM": round(predicted, 3),
            "residualByCandidateWSANameM": {name: round(error, 3) for name, error in errors.items()},
            "axisCrossingEntryMidpointExitEpsg25833": axis_points,
            "axisCrossingLengthM": round(stations[identity][2] - stations[identity][0], 3),
            "sourceShellHeightRangeDHHN2016M": heights,
            "sourceShellFootprintEpsg25833": mapping(footprint),
            "mappedTransportRouteOverlapM": round(route.intersection(footprint).length, 3),
            "mappedTransportRouteDistanceM": round(route.distance(footprint), 3),
        })
    require(sum(span["mappedTransportRouteOverlapM"] > 0 for span in spans) == 1,
            "The mapped transport route does not corroborate a distinct crossing")
    return {
        "format": "riffy-berlin-herkules-source-span-join-1",
        "world": worklist["world"],
        "crs": worklist["crs"],
        "cityGmlCrs": CRS,
        "sourceCaseLedger": worklist["sourceCaseLedger"],
        "sourceFileSha256": {
            "bridgeWorklist": digest(args.worklist), "nauticalReference": digest(args.nautical),
            "wsaUndersideControls": digest(args.wsa), "mappedTransportConnections": digest(args.connections),
            "lod2Archives": hashes,
        },
        "nauticalAxis": {"publisher": nautical["publisher"], "cell": nautical["cell"], "lnam": AXIS_LNAM},
        "wsaSource": {"publisher": wsa["creditedAuthority"], "asOfDate": wsa["publisherAsOfDate"],
                      "verticalCrsStatus": wsa["verticalCrsStatus"]},
        "chainageCalibration": calibration,
        "mappedTransportRoute": {"id": ROUTE_ID, "attribution": connections["attribution"],
                                 "purpose": "Horizontal corroboration of one mapped road crossing"},
        "spans": spans,
        "nativeCollisionApproved": False,
        "nativeRoadwayApproved": False,
        "nativeGameplayAccepted": False,
        "remainingEvidence": [
            "Official grade-resolved traffic routes for both spans and their approaches",
            "Upper driving surface and road tie-in elevations for both ends of each span",
            "Georeferenced observed WSA underside sections and their vertical datum realization",
            "Native Roadway, collision, and in-game approach tests",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("worklist", "nautical", "wsa", "connections", "lod2-cache", "out"):
        parser.add_argument(f"--{argument}", type=Path, required=True)
    args = parser.parse_args()
    proof = build(args)
    with args.out.open("x", encoding="utf-8") as output:
        json.dump(proof, output, ensure_ascii=False, indent=2, allow_nan=False)
        output.write("\n")


if __name__ == "__main__":
    main()
