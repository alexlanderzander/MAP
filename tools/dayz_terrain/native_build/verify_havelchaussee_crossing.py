#!/usr/bin/env python3
"""Independently verify the Havelchaussee model geometry and sparse WRP-height proposal."""

import argparse
import json
from mmap import ACCESS_READ, mmap
from pathlib import Path
from struct import unpack_from

from shapely import union_all
from shapely.geometry import Point, Polygon, box

from verify_fischerhuettenweg_world import binary_lods
from prepare_detailnetz import sha256
from prepare_huettenweg_crossing import get_features
from prepare_potsdamer_survey import triangle_height, write_json
from prepare_street_surfaces import FRAME, NativeGround
from verify_city_wrp import IDENTITY, objects, prefix_end


ROLES = ('highway', 'lower', 'railway')
BLOCK = box(377600, 5811360, 378560, 5812320)


def validate(candidate, terrain, structures, old_patches):
    source = lambda name: json.loads((candidate / name).read_bytes())
    proof = source('survey-proof.json')
    patch = source('terrain-height-patch.json')
    if patch != proof['terrainPatch'] or patch['baseWrpSha256'] != sha256(terrain):
        raise ValueError('The project patch targets a different editable WRP')
    new = {row['byteOffset']: row for row in patch['changedVertices']}
    old = {row['byteOffset']: row for filename in old_patches
           for row in json.loads(filename.read_bytes())['changedVertices']}
    if len(new) != len(patch['changedVertices']) or new.keys() & old.keys():
        raise ValueError('Patch would touch duplicate or formerly corrected terrain vertices')
    affected = {(row['column'], row['rowFromSouth']): row['newMnhn'] for row in new.values()}

    class Corrected(NativeGround):
        def _vertex(self, column, row):
            value = affected.get((column, row))
            return super()._vertex(column, row) if value is None else value

    footprints = {}
    models = {}
    walls = []
    probes = 0
    minimum_clear = float('inf')
    patch_extent = union_all([box(e-12., n-12., e+12., n+12.) for e, n in (row['utm'] for row in new.values())])
    with NativeGround(terrain, FRAME) as before, Corrected(terrain, FRAME) as after:
        for offset, row in old.items():
            if unpack_from('<f', before.wrp, offset)[0] != row['newMnhn']:
                raise ValueError(f'Prior crossing patch differs in named base WRP at {offset}')
        for offset, row in new.items():
            if unpack_from('<f', before.wrp, offset)[0] != row['oldMnhn'] or row['newMnhn'] >= row['oldMnhn']:
                raise ValueError(f'Invalid lowered native terrain sample at {offset}')
        for role in ROLES:
            geometry = f'{role}-geometry.json'
            model = source(geometry)
            manifest = candidate / f'{role}-mlod' / 'manifest.json'
            exported = manifest.parent / 'models' / f"{model['name']}.p3d"
            if not json.loads(manifest.read_bytes())['exactSourceMeshVerified']:
                raise ValueError(f'MLOD parser did not verify {role} geometry')
            origin_e, origin_n, origin_z = model['originUtm']
            pose = (*IDENTITY, origin_e-FRAME[0], origin_z, origin_n-FRAME[1])
            lods = binary_lods(exported, pose)
            surfaces = lods['roadway']
            if len(surfaces) != len(model['roadway']['faces']) or not lods.get('geometry'):
                raise ValueError(f'Native mesh count or collision differs from survey for {role}')
            footprint = []
            intrude = 0.
            for xyz in surfaces:
                xy, heights = [v[:2] for v in xyz], [v[2] for v in xyz]
                triangle = Polygon(xy)
                footprint.append(triangle)
                for native in before.floor_parts(triangle, (0, 0, 0)):
                    for e, n in native.exterior.coords[:-1]:
                        height = triangle_height(xy, heights, e, n)
                        minimum_clear = min(minimum_clear, height - after.height(e, n))
                        intrude = max(intrude, before.height(e, n) - height)
                        probes += 1
            footprints[role] = union_all(footprint)
            for collider in model['colliders']:
                vertices = collider['vertices']
                if vertices[0][2] - vertices[3][2] > 1.7:
                    walls.append(Polygon([(origin_e+x, origin_n+y) for x, y, _ in vertices[:3]]))
            models[role] = {'geometrySha256': sha256(candidate / geometry), 'mlodSha256': sha256(exported),
                            'mlodManifestSha256': sha256(manifest), 'roadwayFaces': len(surfaces),
                            'colliderComponents': len(model['colliders']), 'baselineTerrainIntrusionM': intrude,
                            'dayzXYZ': [origin_e-FRAME[0], origin_z, origin_n-FRAME[1]]}
        presurvey = get_features(structures)
        missing = {role: presurvey[identifier].difference(footprints[role]).area
                   for role, identifier in (('highway', 'bauwerkeflaechen.DEBE06YYA00037I5'),
                                            ('railway', 'bauwerkeflaechen.DEBE06YYA00037Ke'))}
        overlap = union_all(walls).intersection(footprints['lower']).area
        if min(probes, len(walls)) <= 0 or minimum_clear < .024 or max(missing.values()) > .005 or overlap > 1e-6:
            raise ValueError(f'Roadway verification failed: clearance={minimum_clear}, deck gaps={missing}, walls={overlap}')
        if not BLOCK.covers(union_all(list(footprints.values()) + [patch_extent])):
            raise ValueError('Havelchaussee candidate leaves its intended native block')

        anchors = []
        west, south, east, north = patch_extent.bounds
        with terrain.open('rb') as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as wrp:
            for ident, path, pose, _ in objects(wrp, prefix_end(wrp)):
                e, n = pose[9] + FRAME[0], pose[11] + FRAME[1]
                if west <= e <= east and south <= n <= north and patch_extent.covers(Point(e, n)):
                    delta = after.height(e, n) - before.height(e, n)
                    if abs(delta) > .005:
                        anchors.append({'id': ident, 'model': path, 'utm': [e, n], 'groundDeltaM': delta})
    return {'models': models, 'deckPlanAreaMissingM2': missing, 'lowerPavementWallOverlapM2': overlap,
            'affectedAnchors': anchors, 'terrainPatchInfluenceUtmBounds': patch_extent.bounds,
            'baselineWrpSha256': patch['baseWrpSha256'], 'priorPatchValuesPreserved': len(old),
            'roadwayTerrainProbeCount': probes, 'minimumRoadwayTerrainClearanceM': minimum_clear}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('candidate', 'terrain', 'structures', 'out'):
        parser.add_argument('--' + key, type=Path, required=True)
    parser.add_argument('--prior-patch', type=Path, action='append', required=True)
    args = parser.parse_args()
    if args.out.exists():
        parser.error('Choose an unused proof file')
    write_json(args.out, validate(args.candidate, args.terrain, args.structures, args.prior_patch))


if __name__ == '__main__':
    main()
