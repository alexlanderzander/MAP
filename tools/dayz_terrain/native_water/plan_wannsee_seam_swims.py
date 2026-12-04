#!/usr/bin/env python3
"""Find distinct East Wannsee dry-bank swims that cross several baked-water model seams."""

import argparse
from math import cos, radians, sin
from pathlib import Path

from shapely import STRtree, get_parts, union_all
from shapely.geometry import LineString, Point
from shapely.prepared import prep

from plan_surveyed_water_swim import shoreline_samples
from plan_wannsee_pond_mesh_probe import FRAME, NativeGround, digest, meshes, read_json, require, require_new, write_json


MIN_DEEP_DISTANCE = 24
DEEP = 1.80


def direction_profiles(ground, cover, safe_water, level, shore):
    east, north, nx, nz = shore
    for angle in (0, 20, -20, 40, -40, 58, -58, 70, -70):
        cx, cz = cos(radians(angle)), sin(radians(angle))
        vx, vz = nx*cx - nz*cz, nx*cz + nz*cx
        inside = cover.covers(Point(east + 2.5*vx, north + 2.5*vz))
        outside = cover.covers(Point(east - 2.5*vx, north - 2.5*vz))
        if inside == outside:
            continue
        if outside:
            vx, vz = -vx, -vz
        profile = []
        waded = False
        entered = False
        deep_start = None
        for offset in range(-7, 71):
            x, z = east + offset*vx, north + offset*vz
            point = Point(x, z)
            terrain = ground.height(x, z)
            wet = cover.covers(point)
            depth = max(0, level-terrain) if wet else 0
            if offset == -7 and (wet or terrain < level + .15):
                break
            if (entered and not wet) or (profile and not waded and abs(terrain-profile[-1][1]) > .46):
                break
            entered |= wet
            waded |= wet and .10 <= depth <= .80
            profile.append((x, terrain, z, depth))
            if waded and depth >= DEEP and safe_water.covers(point):
                deep_start = len(profile)-1 if deep_start is None else deep_start
            else:
                deep_start = None
        if deep_start is not None and len(profile)-1-deep_start >= MIN_DEEP_DISTANCE:
            yield profile, deep_start


def plan(args):
    require_new(args.output)
    wrp = args.world / 'berlinfull.wrp'
    stage = args.world / 'proof.json'
    stage_data = read_json(stage)
    require(stage_data['releaseApproval'] is False and digest(wrp) == stage_data['editableWrpSha256'],
            'The water route must use the exact combined editable Berlin world')
    objects = meshes(args.surface, wrp)
    levels = {row[2][1] for row in objects}
    require(max(levels)-min(levels) < .02, 'The same reservoir should use one surveyed water level')
    level = min(levels)
    geometry = union_all([row[3] for row in objects])
    cover, safe = prep(geometry), prep(geometry.buffer(-.85))
    tree = STRtree([row[3] for row in objects])
    candidates = []
    with NativeGround(wrp, FRAME) as ground:
        for shore in shoreline_samples(geometry):
            for profile, deep_start in direction_profiles(ground, cover, safe, level, shore):
                line = LineString([(x,z) for x,_,z,_ in profile[deep_start:]])
                if not safe.covers(line):
                    continue
                sections = {}
                for i in tree.query(line, predicate='intersects'):
                    runs = [segment for segment in get_parts(tree.geometries[i].intersection(line))
                            if segment.geom_type == 'LineString' and segment.length >= 1.]
                    if runs:
                        section = max(runs, key=lambda segment: segment.length)
                        sections[objects[i][0]] = sorted(round(line.project(Point(point))+deep_start,4)
                                                        for point in (section.coords[0], section.coords[-1]))
                if len(sections) < 3:
                    continue
                candidates.append((len(sections), line.length, profile, deep_start, sections))
    chosen = []
    for _, length, profile, deep_start, sections in sorted(candidates, key=lambda row: row[:2], reverse=True):
        if any(Point(profile[0][0], profile[0][2]).distance(bank) < 85 for bank, _ in chosen):
            continue
        coords = [[round(x-FRAME[0],4), round(y,4), round(z-FRAME[1],4), round(depth,4)] for x,y,z,depth in profile]
        chosen.append((Point(profile[0][0], profile[0][2]), {
            'reach': f'wannsee_east_seam_swim_{len(chosen)+1}', 'status': 'reviewed_geometric_swim_route',
            'waterSurfaceM': level, 'bankDayzXYZ': coords[0][:3], 'targetDayzXYZ': coords[-1][:3],
            'straightLineLengthM': len(profile)-1, 'profileDayzXYZDepthM': coords,
            'deepStartOffsetM': deep_start, 'deepContinuousDistanceM': round(length,4),
            'nativeWaterModelsInDeepSection': sorted(sections), 'modelSectionProgressM': sections,
        }))
        if len(chosen) == args.limit:
            break
    require(chosen, 'No dry-bank route spans three or more pond models with a continuous deep section')
    write_json(args.output, {'format': 'berlin-surveyed-water-swim-plan-1', 'editableWrpSha256': stage_data['editableWrpSha256'],
                             'waterWorldProofSha256': digest(stage), 'surfaceManifestSha256s': [digest(path) for path in args.surface],
                             'nativeReviewedWaterModels': sorted(item[0] for item in objects),
                             'routeCandidatesBeforeSeparation': len(candidates),
                             'sampleSpacingM': 1, 'minimumPlannedDeepSectionM': MIN_DEEP_DISTANCE,
                             'isolatedEngineTestsPending': True, 'cases': [row for _,row in chosen]})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--world', type=Path, required=True)
    parser.add_argument('--surface', type=Path, action='append', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--limit', type=int, default=3, choices=(1, 2, 3))
    try:
        plan(parser.parse_args())
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(2, f'Wannsee seam-swim planning: {error}\n')


if __name__ == '__main__':
    main()
