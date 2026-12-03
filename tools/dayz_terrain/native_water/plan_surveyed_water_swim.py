#!/usr/bin/env python3
"""Find measured dry-bank to deep-water routes for the isolated Berlin swim probe."""

import argparse
import math
from pathlib import Path

from shapely import Point, union_all
from shapely.prepared import prep

from audit_reach_terrain import ORIGIN, TERRAIN_FRAME, NativeGround, checked_surface
from compose_surveyed_water_batch import digest, load, require
from prepare_surface import json_file


def shoreline_samples(surface):
    polygons = surface.geoms if surface.geom_type == "MultiPolygon" else (surface,)
    for polygon in polygons:
        ring = list(polygon.exterior.coords)
        for (x0, z0), (x1, z1) in zip(ring, ring[1:]):
            length = math.hypot(x1 - x0, z1 - z0)
            if length < 1:
                continue
            dx, dz = (x1 - x0) / length, (z1 - z0) / length
            samples = max(1, math.ceil(length / 6))
            for index in range(samples):
                position = length * (index + 0.5) / samples
                yield x0 + dx * position, z0 + dz * position, -dz, dx


def forward_profile(ground, all_water, reach, height, bank):
    x, z, nx, nz = bank
    for side in (-1, 1):
        ne, nn = nx * side, nz * side
        if not reach.covers(Point(x + ne * 2, z + nn * 2)) or all_water.covers(Point(x - ne * 2, z - nn * 2)):
            continue
        for start in (-6, -10):
            profile = []
            deep = 0
            waded = False
            entered = False
            for offset in range(start, 46):
                e, n = x + ne * offset, z + nn * offset
                terrain = ground.height(e, n)
                point = Point(e, n)
                wet = reach.covers(point)
                depth = height - terrain if wet else 0
                if offset == start and (all_water.covers(point) or terrain < height + 0.12):
                    break
                if (entered and not wet) or (not wet and all_water.covers(point)):
                    break
                if profile and not waded and abs(terrain - profile[-1][1]) > 0.45:
                    break
                entered = entered or wet
                waded = waded or 0.10 <= depth <= 0.80
                deep = deep + 1 if depth >= 1.55 else 0
                profile.append((e, terrain, n, depth))
                if waded and deep >= 6:
                    yield profile, -start
                    break


def plan(args):
    source = load(args.world_proof)
    review = load(args.handoff)
    require(digest(args.handoff) == source["handoffSha256"]
            and digest(args.world) == source["editableWrpSha256"]
            and len(args.surface) == len(review["compilerGroups"])
            and {digest(path) for path in args.surface} == {group["sourceSurfaceSha256"] for group in review["compilerGroups"]},
            "The swim routes must use the exact composed world and the original surveyed surfaces")
    waters = [checked_surface(path) for path in args.surface]
    all_water = prep(union_all([water for _, _, water in waters]))
    heights = {row["reach"]: row["float32StageM"] for row in review["waterColumnAudit"]}
    cases = []
    with NativeGround(args.world, TERRAIN_FRAME) as ground:
        for manifest, _, water in waters:
            name = manifest["reachName"]
            reach = prep(water)
            height = heights[name]
            profile = min((selected for bank in shoreline_samples(water)
                           for selected in forward_profile(ground, all_water, reach, height, bank)),
                          key=lambda result: (len(result[0]), result[1]), default=None)
            if profile is None:
                cases.append({"reach": name, "status": "needs_reviewed_dry_bank_to_swim_route"})
                continue
            samples = [[round(x - ORIGIN[0], 4), round(y, 4), round(z - ORIGIN[1], 4), round(depth, 4)]
                       for x, y, z, depth in profile[0]]
            cases.append({"reach": name, "status": "reviewed_geometric_swim_route",
                          "waterSurfaceM": height, "bankDayzXYZ": samples[0][:3], "targetDayzXYZ": samples[-1][:3],
                          "straightLineLengthM": len(samples) - 1, "profileDayzXYZDepthM": samples})
    json_file(args.output, {"format": "berlin-surveyed-water-swim-plan-1", "editableWrpSha256": source["editableWrpSha256"],
                            "waterWorldProofSha256": digest(args.world_proof), "sampleSpacingM": 1,
                            "isolatedEngineTestsPending": True, "cases": cases})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("world", "world-proof", "handoff", "output"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--surface", type=Path, action="append", required=True)
    args = parser.parse_args()
    require(not args.output.exists() and not args.output.is_symlink(), "Choose a new swim plan path")
    plan(args)


if __name__ == "__main__":
    main()
