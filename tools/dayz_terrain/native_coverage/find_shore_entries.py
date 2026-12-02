#!/usr/bin/env python3
"""Find dry-to-wade-to-swim shore profiles from mapped Berlin paths and the planned bed."""

import argparse
from collections import defaultdict
import gzip
import json
import math
from pathlib import Path

import shapely
from shapely.geometry import LineString, Point, shape
from shapely.ops import nearest_points

from build_boundaries import ROOT
from build_coverage import lines
from build_wannsee_water import digest
from build_watershed import Frame, LakeSurvey, load_surveys
from check_water_boundaries import TerrainSamples, depth_reading, lake_footprints, load_patches


STEP = 2
MAX_MAPPED_PATH_TO_SHORE = 35
MAX_TESTED_WALK_SLOPE = 0.35


def read_path_candidates(path, water, gaps, frame):
    lakes = {key: shapely.union_all([water[key], gaps[key]]) for key in water}
    bounds = {key: lake.buffer(MAX_MAPPED_PATH_TO_SHORE).bounds for key, lake in lakes.items()}
    candidates = defaultdict(list)
    seen = defaultdict(set)
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            data = json.loads(line)
            info = data["properties"]
            if not info["walkableHint"] or info["structureReview"]:
                continue
            coords = data["geometry"]["coordinates"]
            x, z = zip(*coords)
            options = [key for key, (a, b, c, d) in bounds.items()
                       if max(x) >= a and min(x) <= c and max(z) >= b and min(z) <= d]
            if not options:
                continue
            footpath = LineString(coords)
            for key in options:
                lake = lakes[key]
                distance = footpath.distance(lake)
                if not 2 <= distance <= MAX_MAPPED_PATH_TO_SHORE:
                    continue
                dry, bank = nearest_points(footpath, lake)
                dx, dz = (bank.x - dry.x) / distance, (bank.y - dry.y) / distance
                proposed = LineString([dry, Point(bank.x + 65 * dx, bank.y + 65 * dz)])
                interior = proposed.intersection(lake)
                if not any(part.length >= 25 for part in lines(interior)):
                    continue
                entry_key = (round(dry.x / 5), round(dry.y / 5))
                if entry_key in seen[key]:
                    continue
                seen[key].add(entry_key)
                stations = [proposed.interpolate(s) for s in range(0, math.floor(proposed.length), STEP)]
                local = [frame.dayz_position(point) for point in stations]
                candidates[key].append((info, distance, local))
    return candidates, lakes


def evaluate(candidates, wet, surveys, terrain, level):
    passed = defaultdict(list)
    rejected = defaultdict(lambda: defaultdict(int))
    for key, choices in candidates.items():
        for info, landside, local in choices:
            profile = [depth_reading(x, z, level, surveys[key], terrain, wet[key]) for x, z in local]
            depths = [entry["approxWaterDepthMeters"] for entry in profile]
            start = next((i for i, depth in enumerate(depths) if depth >= 0.1), len(depths))
            if start == len(depths):
                rejected[key]["no water model with positive depth"] += 1
                continue
            if depths[start] >= 1.5:
                rejected[key]["jumps past shallow entry"] += 1
                continue
            swim = next((i for i in range(start + 1, len(depths) - 2)
                         if min(depths[i:i + 3]) >= 1.5), len(depths))
            if swim >= len(depths) or min(depths[start:swim]) < 0.1:
                rejected[key]["no continuous shallow to swimming depth"] += 1
                continue
            ground_y = [entry["approxGroundMeters"] for entry in profile[:swim + 1]]
            gradient = max(abs(a - b) / STEP for a, b in zip(ground_y, ground_y[1:]))
            if gradient > MAX_TESTED_WALK_SLOPE:
                rejected[key]["steep approach in 12 m terrain grid"] += 1
                continue
            passed[key].append({
                "osmPathId": info["osmId"], "pathName": info["name"], "landsideWalkMeters": round(landside, 2),
                "shoreSkipMeters": round(start * STEP - landside, 2), "maximumGroundGradient": round(gradient, 3),
                "dryDayz": local[0], "firstWadeDayz": local[start], "swimStartDayz": local[swim],
                "swimContinuationDayz": local[swim + 2], "profilesEveryTwoMeters": profile[:swim + 3],
                "status": "suitable_source_profile_requires_a_live_walk_and_swim",
            })
    return passed, rejected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("package", "heightmap", "depth", "footpaths", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    frame = Frame(json.loads((ROOT / "DataSources/berlin_dayz_area.json").read_text(encoding="utf-8")))
    manifest = json.loads((args.package / "manifest.json").read_text(encoding="utf-8"))
    if digest(args.heightmap) != manifest["sourceHeightSha256"] or digest(args.depth) != manifest["depthSourceSha256"]:
        raise ValueError("This shoreline plan must use the exact end-to-end water and native height inputs")
    wet, gaps = lake_footprints(args.package)
    choices, lakes = read_path_candidates(args.footpaths, wet, gaps, frame)
    surveys = load_surveys(args.depth)
    by_lake = {key: LakeSurvey(lake, surveys) for key, lake in lakes.items()}
    selected = [point for routes in choices.values() for _, _, points in routes for point in points]
    terrain = TerrainSamples(args.heightmap, frame, selected, load_patches(args.package))
    passed, rejected = evaluate(choices, wet, by_lake, terrain, manifest["surfaceHeight"])
    waters = []
    for body in manifest["waterBodies"]:
        key = body["osmId"]
        routes = sorted(passed[key], key=lambda route: (
            route["shoreSkipMeters"] > frame.step, route["maximumGroundGradient"], route["shoreSkipMeters"], route["osmPathId"],
        ))
        waters.append({
            "osmId": key, "name": body["name"], "nearshorePathsChecked": len(choices[key]),
            "candidateCount": len(routes), "reasonsOtherProfilesFail": rejected[key],
            "bestSourceProfiles": routes[:5],
        })
    with args.out.open("x", encoding="utf-8") as stream:
        json.dump({"world": manifest["world"], "heightSourceSha256": manifest["sourceHeightSha256"],
                   "status": "planning_data_no_native_water_gameplay_claim", "waterBodies": waters},
                  stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    for row in waters:
        print(f"{row['name']}: {row['candidateCount']} gradual dry-to-wade-to-swim candidates from {row['nearshorePathsChecked']} mapped shore approaches")


if __name__ == "__main__":
    main()
