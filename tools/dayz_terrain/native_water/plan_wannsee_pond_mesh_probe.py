#!/usr/bin/env python3
"""Select native water-depth controls from each reviewed Wannsee mesh and wet seam."""

import argparse
import math
from mmap import ACCESS_READ, mmap
from pathlib import Path
from struct import pack, unpack
import sys

from shapely import STRtree, get_parts, union_all
from shapely.geometry import Point, Polygon

ROOT = Path(__file__).resolve().parents[1]
sys.path.extend(str(ROOT / part) for part in ('dayz_assets', 'native_build'))
from native_ground import NativeGround
from package_catalog import read_json, require_new, write_json
from verify_city_wrp import IDENTITY, digest, objects, prefix_end, require


FRAME = (368000., 5796000., 417152., 5845152.)
EDGE_CLEARANCE = .125
DEPTH_OFFSET = .05
MIN_DEPTH = .12


def f32(value):
    return unpack('<f', pack('<f', value))[0]


def meshes(manifests, wrp):
    models = {}
    for path in manifests:
        document = read_json(path)
        require(document['world'] == 'berlinfull' and document['crs'] == 'EPSG:25833',
                'Unexpected pond mesh coordinate frame')
        for tile in document['tiles']:
            name, local_path = tile['model'], Path(tile['meshPath'])
            require(name not in models and not local_path.is_absolute() and '..' not in local_path.parts,
                    'Unexpected shared pond model or unbound mesh path')
            source = path.parent / local_path
            data = read_json(source)
            require(digest(source) == tile['meshSha256'] and len(data['triangles']) == tile['triangles'],
                    f'The surveyed mesh changed: {name}')
            origin = tuple(map(f32, tile['dayzXYZ']))
            require(abs(data['stageM'] - origin[1]) < .001, f'Unexpected pond elevation: {name}')
            east, north = data['origin']
            require((east, north) == (FRAME[0]+origin[0], FRAME[1]+origin[2]), f'Unexpected pond anchor: {name}')
            points = [(east+x, north+z) for x,z in data['points']]
            geometry = union_all([Polygon([points[index] for index in triangle]) for triangle in data['triangles']])
            require(geometry.is_valid and geometry.area > 0, f'Invalid reviewed pond footprint: {name}')
            models[name] = (origin, geometry)
    with wrp.open('rb') as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as data:
        encountered = {}
        for ident, model, transform, _ in objects(data, prefix_end(data)):
            if model in models:
                require(model not in encountered and transform == IDENTITY + models[model][0],
                        f'Missing reviewed world transform or repeated pond instance: {model}')
                encountered[model] = ident
    require(len(models) == 60 and encountered.keys() == models.keys(), 'Expected 60 exact placed east-shore pond models')
    return [(name, encountered[name], *models[name]) for name in sorted(models)]


def measurement(ground, stage, point):
    x, z = f32(point.x-FRAME[0]), f32(point.y-FRAME[1])
    terrain = ground.height(x+FRAME[0], z+FRAME[1])
    return {'atDayzXZ': [x,z], 'groundM': terrain, 'waterSurfaceM': stage,
            'expectedDepthM': stage-terrain-DEPTH_OFFSET}


def interior_control(geometry, stage, ground):
    best = None
    inside = geometry.buffer(-EDGE_CLEARANCE)
    if inside.is_empty:
        return None
    for piece in ground.floor_parts(inside, (0,0,0)):
        for area in get_parts(piece):
            if area.area < 1e-8:
                continue
            centre = area.representative_point()
            # The maximum water depth on a native terrain triangle is at a clipped corner.
            # Move inward from a corner so the sample remains inside the pond model.
            for x,z in area.exterior.coords[:-1]:
                point = Point(x*.9+centre.x*.1, z*.9+centre.y*.1)
                sample = measurement(ground, stage, point)
                if best is None or sample['expectedDepthM'] > best['expectedDepthM']:
                    best = sample
    return best


def paired_seam(a, b, fallback_stage, ground):
    joined = a.boundary.intersection(b.boundary)
    segments = [part for part in get_parts(joined) if part.geom_type == 'LineString' and part.length >= .8]
    for line in sorted(segments, key=lambda row: row.length, reverse=True):
        for t in (.5,.25,.75):
            centre = line.interpolate(t, normalized=True)
            start = line.interpolate(t-.08, normalized=True)
            finish = line.interpolate(t+.08, normalized=True)
            dx, dz = finish.x-start.x, finish.y-start.y
            length = math.hypot(dx,dz)
            if not length:
                continue
            nx, nz = -dz*.24/length, dx*.24/length
            points = [Point(centre.x-nx, centre.y-nz),Point(centre.x+nx, centre.y+nz)]
            for first, second in (points, points[::-1]):
                if (a.contains(first) and b.contains(second) and a.boundary.distance(first) >= EDGE_CLEARANCE
                        and b.boundary.distance(second) >= EDGE_CLEARANCE):
                    result = [measurement(ground, stage, point) for stage,point in zip(fallback_stage, (first,second), strict=True)]
                    if all(row['expectedDepthM'] >= MIN_DEPTH for row in result):
                        return result
    return None


def plan(args):
    require_new(args.output)
    wrp, edit_proof = args.world / 'berlinfull.wrp', args.world / 'proof.json'
    edited = read_json(edit_proof)
    require(edited['releaseApproval'] is False and digest(wrp) == edited['editableWrpSha256'],
            'The planned pond samples must use the exact current editable candidate')
    native = meshes(args.surface, wrp)
    bounds = STRtree([row[3] for row in native])
    samples, per_model, seams = [], [], []
    with NativeGround(wrp, FRAME) as ground:
        for i, (name, ident, anchor, geometry) in enumerate(native):
            sample = interior_control(geometry, anchor[1], ground)
            accepted = sample is not None and sample['expectedDepthM'] >= MIN_DEPTH
            control = f'pond_{i:03d}' if accepted else None
            per_model.append({'model': name, 'worldId': ident, 'sampleId': control, 'observedInterior': sample})
            if accepted:
                samples.append({'id': control, 'kind': 'model_interior', **sample})
            for j in sorted(bounds.query(geometry, predicate='intersects')):
                if j <= i:
                    continue
                other, _, pose, other_shape = native[j]
                pair = paired_seam(geometry, other_shape, (anchor[1],pose[1]), ground)
                if pair:
                    labels = [f'seam_{i:03d}_{j:03d}_{side}' for side in ('a','b')]
                    seams.append({'models': [name, other], 'sampleIds': labels})
                    samples.extend({'id': label, 'kind': 'seam_side', **row} for label,row in zip(labels,pair,strict=True))
    require(any(row['sampleId'] for row in per_model) and seams and len(samples) <= 1024,
            'No bounded positive depth controls at the east-shore pond meshes and seams')
    write_json(args.output, {
        'format': 'berlin-wannsee-native-water-mesh-samples-1', 'world': 'berlinfull',
        'editableWrpSha256': edited['editableWrpSha256'], 'editableProofSha256': digest(edit_proof),
        'surfaceManifestSha256s': [digest(path) for path in args.surface], 'models': per_model,
        'wetSeams': seams, 'samples': samples, 'depthOffsetM': DEPTH_OFFSET,
        'modelCount': len(native), 'nativeModelSamples': sum(row['sampleId'] is not None for row in per_model),
        'nativeSeamPairs': len(seams), 'nativeRuntimeVerified': False, 'releaseApproval': False,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--world', type=Path, required=True)
    parser.add_argument('--surface', type=Path, action='append', required=True)
    parser.add_argument('--output', type=Path, required=True)
    try:
        plan(parser.parse_args())
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(2, f'Wannsee pond mesh controls: {error}\n')


if __name__ == '__main__':
    main()
