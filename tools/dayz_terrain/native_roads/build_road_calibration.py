#!/usr/bin/env python3
"""Prepare independent native asphalt tests with one measured stock P3D."""

import argparse
import json
import math
from pathlib import Path

from build_routes import (
    ASPHALT_NATIVE_Z_OFFSET, ASPHALT_P3D, ASPHALT_SHA, WORLD, asphalt_runtime_poses, digest, read, road_poses, route,
)


ROADWAY = {
    "localMin": [-2.9157188, 0, -6.25],
    "localMax": [2.9333172, 0, 6.25],
    "material": "concrete_ext",
    "visualWidthMeters": 7,
    "geometryVertices": 0,
    "roadwayVertices": 4,
}


def rounded(point):
    return [round(value, 3) for value in point]


def probe_lanes(identifier, start, end, deck):
    length = math.dist(start, end)
    dx, dz = (end[0] - start[0]) / length, (end[1] - start[1]) / length
    lanes = []
    for label, offset in (("center", 0), ("left", -2.4), ("right", 2.4),
                          ("outside_left", -3.6), ("outside_right", 3.6)):
        points = [rounded([x + dz * offset, z - dx * offset]) for x, z in (start, end)]
        covered = abs(offset) < 3
        lanes.append(route(
            f"{identifier}_{label}", label, "drive", points,
            "native_roadway" if covered else "outside_roadway", "native_test_required",
            fixedRoadwayHeight=True, roadwayHeight=deck, roadwayType=ROADWAY["material"],
            expectMaterialOnEverySample=covered,
        ))
    return {"world": WORLD, "routes": lanes}


def build(pilot, placements, model_sha):
    if (pilot["world"] != WORLD or pilot["roadModelPath"] != ASPHALT_P3D
            or pilot["roadModelSha256"] != ASPHALT_SHA or model_sha != ASPHALT_SHA
            or len(placements) != 3):
        raise ValueError("Calibration requires the measured DayZ asphalt model and original pilot")
    if any(item["name"] != ASPHALT_P3D or item["scale"] != 1
           or item["pos"][1] != pilot["roadwayHeight"] or item["ypr"][1:] != [0, 0]
           for item in placements):
        raise ValueError("Calibration requires three level, unscaled stock parts")

    start, end = pilot["roadBeginDayz"], pilot["roadEndDayz"]
    deck = round(pilot["roadwayHeight"] + 0.2, 3)
    lifted = [dict(item, pos=[item["pos"][0], deck, item["pos"][2]]) for item in placements]
    opposite_sign = [dict(item, ypr=[-item["ypr"][0] % 360, 0, 0]) for item in lifted]
    x, _, z = lifted[1]["pos"]
    north_control = [dict(lifted[1], ypr=[0, 0, 0])]
    return {
        "raised_aligned": (lifted, probe_lanes("raised_aligned", start, end, deck)),
        "raised_mirrored_yaw": (
            opposite_sign, probe_lanes("raised_mirrored_yaw", start, end, deck),
        ),
        "raised_north_control": (
            north_control, probe_lanes("raised_north_control", [x, z - 6], [x, z + 6], deck),
        ),
        "corrected_runtime": (
            asphalt_runtime_poses(lifted), probe_lanes("corrected_runtime", start, end, deck),
        ),
    }


def write(path, content):
    path.write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("pilot", "road-poses", "road-templates", "stock-model", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    pilot = read(args.pilot)
    trials = build(pilot, road_poses(pilot, args.road_poses, args.road_templates), digest(args.stock_model))
    args.out.mkdir(parents=True, exist_ok=False)
    for name, (objects, plan) in trials.items():
        trial = args.out / name
        trial.mkdir()
        write(trial / "berlin_road_pilot.json", {"Objects": objects})
        write(trial / "traversal.json", plan)
    write(args.out / "calibration.json", {
        "world": WORLD, "model": ASPHALT_P3D, "modelSha256": ASPHALT_SHA,
        "roadwayLod": ROADWAY, "forwardAxis": "local +Z",
        "heightDeltaMeters": 0.2,
        "runtimeRotationUnits": "radians",
        "runtimePositionOffsetDayz": [0, 0, ASPHALT_NATIVE_Z_OFFSET],
        "isolatedTrials": list(trials),
        "status": "native_test_required",
    })


if __name__ == "__main__":
    main()
