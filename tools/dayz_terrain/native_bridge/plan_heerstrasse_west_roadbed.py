#!/usr/bin/env python3
"""Fit the planned west-road support bed below independently measured road heights."""

import argparse
from collections import defaultdict
from hashlib import sha256
import math
from pathlib import Path
from struct import pack, unpack
import subprocess
import sys

from shapely import union_all
from shapely.geometry import Point, Polygon, shape

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend(str(ROOT / part) for part in ("native_build", "dayz_assets"))
from native_ground import NativeGround
from package_catalog import read_json, require_new, write_json
from verify_city_wrp import digest, require


FRAME = (368000., 5796000., 417152., 5845152.)
CLEARANCE = .11
MAX_NODE_CUT = .80
NEIGHBOR_DELTA_LIMIT = .58


def triangle(east, north, step):
    x, y = (east-FRAME[0])/step, (north-FRAME[1])/step
    col, row = math.floor(x), math.floor(y)
    a, b = x-col, y-row
    if a+b <= 1:
        return (((col,row), 1-a-b), ((col+1,row), a), ((col,row+1), b))
    return (((col+1,row+1), a+b-1), ((col+1,row), 1-b), ((col,row+1), 1-a))


def support_footprint(node, step):
    x, y = FRAME[0]+node[0]*step, FRAME[1]+node[1]*step
    return Polygon([(x-step,y), (x,y-step), (x+step,y-step), (x+step,y), (x,y+step), (x-step,y+step)])


def linear_combination(values):
    return " ".join(f"{coefficient:+.14g} {name}" for name, coefficient in values.items())


def solver(controls, ground, road, protected):
    triangles = []
    possible = set()
    native_heights = {}
    for row in controls:
        weighted = triangle(*row["utm"], ground.step)
        height = ground.height(*row["utm"])
        for node, _ in weighted:
            if node not in native_heights:
                native_heights[node] = ground._vertex(*node)
                xy = Point(FRAME[0]+node[0]*ground.step, FRAME[1]+node[1]*ground.step)
                if xy.distance(road) <= ground.step and not support_footprint(node, ground.step).intersects(protected):
                    possible.add(node)
        triangles.append((row, weighted, height))
    names = {node: f"cut_{node[0]}_{node[1]}" for node in sorted(possible)}
    require(len(names) > 15, "No correctable western roadbed vertices outside the protected landing")
    formula = ["min: "+" + ".join(names.values())+";"]
    for name in names.values():
        formula.append(f"0 <= {name} <= {MAX_NODE_CUT};")
    for row, weighted, height in triangles:
        limit = height-row["observedRoadM"]+CLEARANCE+.001
        if limit <= 0:
            continue
        variables = {names[node]: weight for node, weight in weighted if node in names and weight > 1e-10}
        require(variables, f"A fixed terrain triangle already crowds the measured surface at {row['utm']}")
        formula.append(f"{linear_combination(variables)} >= {limit:.12f};")
    for node, name in names.items():
        col, row = node
        for adjacent in ((col-1,row),(col+1,row),(col,row-1),(col,row+1)):
            if adjacent in names:
                formula.append(f"{name} - {names[adjacent]} <= {NEIGHBOR_DELTA_LIMIT};")
            else:
                formula.append(f"{name} <= {NEIGHBOR_DELTA_LIMIT};")
    problem = "\n".join(formula)+"\n"
    result = subprocess.run(("lp_solve", "-S2"), input=problem, text=True, capture_output=True, timeout=45)
    require(result.returncode == 0, f"Could not fit measured west roadbed safely: {result.stdout.strip()[-300:]}")
    solution = dict((parts[0], float(parts[1])) for line in result.stdout.splitlines()
                    if (parts := line.split()) and parts[0].startswith("cut_"))
    require(solution.keys() == set(names.values()), "Missing absolute native terrain solution values")
    next_heights = {}
    for node, name in names.items():
        value = solution[name]
        require(0 <= value <= MAX_NODE_CUT, "Calculated cut exceeds the reviewed native roadbed window")
        prev = native_heights[node]
        if value > .00005:
            next_heights[node] = unpack("<f", pack("<f", prev-value))[0]
    restored = lambda node: next_heights.get(node, native_heights[node])
    minimum = float("inf")
    for row, weighted, old in triangles:
        fixed = sum(restored(node)*weight for node,weight in weighted)
        gap = row["observedRoadM"]-fixed
        require(gap >= CLEARANCE-.0002, f"Actual Float32 solution crowds the observed road at {row['utm']}")
        minimum = min(gap, minimum)
    return (next_heights, native_heights, minimum, sha256(problem.encode()).hexdigest(),
            max(height-row["observedRoadM"] for row, _, height in triangles))


def stage(args):
    require_new(args.output)
    world_path = args.world / "proof.json"
    world, survey, deck = map(read_json, (world_path, args.survey, args.deck_proof))
    no_change = world["preservedTerrainMaterialAndInheritedObjectsByteExact"]
    wrp = args.world / "berlinfull.wrp"
    require(no_change and world["releaseApproval"] is False and digest(wrp) == world["editableWrpSha256"]
            and len(survey["controls"]) == survey["controlCount"] == 1799,
            "The reviewed Berlin terrain or western survey has changed")
    captured = read_json(args.road)
    road = shape(captured["features"][0]["geometry"])
    landing_data = read_json(args.landing)
    landing = shape(landing_data["geometry"])
    water = union_all([shape(row["geometry"]) for row in captured["features"][1:]])
    require(road.is_valid and landing.is_valid and not landing.is_empty and not water.is_empty,
            "Missing authoritative corridor, chosen landing or water safety envelopes")
    abutments = deck["geom"]["endsUtmWestEast"]
    require(len(abutments) == 2 and math.dist(*abutments) > 100, "Missing authoritative bridge route axis")
    west, east = abutments
    scale = math.dist(west, east)
    axis = [(east[i]-west[i])/scale for i in range(2)]
    side = [-axis[1],axis[0]]
    abutment_keep = Polygon([tuple(west[i]+axis[i]*offset+side[i]*cross for i in range(2))
                             for offset,cross in ((0,-35), (scale+2,-35), (scale+2,35), (0,35))])
    protected = abutment_keep.union(water)
    accepted = []
    for row in survey["controls"]:
        als = row["alsGroundM"]
        if -120 <= row["stationM"] < -15 and als is not None and abs(als-row["dgm1M"]) <= .20:
            # Independently measured ground returns agree. Do not follow bDOM spikes
            # from vehicles or overhanging objects when calculating the clearance.
            reference = min(als,row["dgm1M"])
            accepted.append(row | {"observedRoadM": reference})
    require(len(accepted) > 1450 and all(road.covers(Point(row["utm"])) for row in accepted),
            "Measured ground controls are missing part of the western approach")
    with NativeGround(wrp, FRAME) as ground:
        require(max(abs(ground.height(*row["utm"])-row["wrpM"]) for row in accepted) <= .00001,
                "The ground used by the source survey changed despite the retained world claim")
        corrected, before, minimum, solver_sha, worst = solver(accepted,ground,road,protected)
        changed_terrain = union_all([support_footprint(node,ground.step) for node in corrected])
        require(not changed_terrain.intersects(protected), "The changed triangles touch the surveyed abutment or water")
    write_json(args.output, {"format": "riffy-berlin-heerstrasse-west-roadbed-study-1",
                             "editableWrpSha256": world["editableWrpSha256"], "worldProofSha256": digest(world_path),
                             "surveySha256": digest(args.survey), "roadFootprintSha256": digest(args.road),
                             "immutableLandingFootprintSha256": digest(args.landing), "bridgeSurveySha256": digest(args.deck_proof),
                             "reviewedStationRangeM": [-120,-15], "surveyedIndependentGroundControls": len(accepted),
                             "originalHighestTerrainOverMeasuredRoadM": worst, "smallestSolvedRoadClearanceM": minimum,
                             "solverProblemSha256": solver_sha, "unchangedAbutmentAndWaterTerrain": True,
                             "affectedTerrainAreaM2": changed_terrain.area,
                             "candidateGroundAreaBeneathOuterLandingM2": changed_terrain.intersection(landing).area,
                             "nativeVertexEdits": [{"column": col, "row": row, "beforeM": before[col,row], "candidateM": height}
                                                   for (col,row), height in sorted(corrected.items())],
                             "editableWorldChanged": False, "nativeObjectAndAdjacentRouteChecksPending": True,
                             "newRoadModelBuilt": False, "nativeVehicleTested": False, "releaseApproval": False})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("world", "survey", "deck-proof", "road", "landing", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    try:
        stage(parser.parse_args())
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(2, f"Heerstraße west roadbed fit: {error}\n")


if __name__ == "__main__":
    main()
