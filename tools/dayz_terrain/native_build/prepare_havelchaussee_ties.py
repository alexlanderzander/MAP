#!/usr/bin/env python3
"""Preserve inherited Roadway over the isolated Havelchaussee terrain-cut support."""

import argparse
from pathlib import Path
from struct import pack, unpack
import sys

from shapely import union_all
from shapely.geometry import Polygon, box

from package_catalog import file_sha256, read_json, require_new, write_json
from verify_city_wrp import require

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'native_roads'))
from prepare_havelchaussee_crossing import AVUS
from prepare_huettenweg_crossing import RoadModel, get_features, retained
from prepare_potsdamer_survey import triangle_height
from prepare_street_batch import read_checkpoint
from prepare_street_surfaces import FRAME, OFFSET, NativeGround, triangulated
from stage_street_mask_patch import bridge_mask, checked_header
from verify_fischerhuettenweg_world import binary_lods, stored_poses


BLOCK = (16, 10)
BLOCK_NAME = 'r0016-c0010'
ROLES = ('highway', 'lower', 'railway')
PREFIX = 'riffy/berlinfull/models/streets'
MATERIALS = {'carriageway': 'deck', 'cycleway': 'deck', 'sidewalk': 'stone'}


class CutGround(NativeGround):
    def __init__(self, wrp, rows):
        super().__init__(wrp, FRAME)
        self.adjusted = {(row['column'], row['rowFromSouth']): row['newMnhn'] for row in rows}

    def _vertex(self, column, row):
        value = self.adjusted.get((column, row))
        return super()._vertex(column, row) if value is None else value


def affected_ground(ground, rows):
    # The terrain uses two fixed triangles per 12 m cell. The untouched
    # outer edges of this union have exactly the original terrain height.
    candidates = union_all([box(e-12., n-12., e+12., n+12.) for e, n in (row['utm'] for row in rows)])
    changed = {tuple(row['utm']) for row in rows}
    triangles = [piece for piece in ground.floor_parts(candidates, (0, 0, 0))
                 if any(point in changed for point in piece.exterior.coords[:-1])]
    return union_all(triangles)


def inputs(args):
    wrp = args.baseline / 'berlinfull.wrp'
    world_proof = read_json(args.baseline / 'verified-world.json')
    patch = read_json(args.crossing / 'terrain-height-patch.json')
    crossing = read_json(args.crossing / 'independent-proof.json')
    source = read_json(args.crossing / 'survey-proof.json')
    require(world_proof['editableWrpSha256'] == file_sha256(wrp) and world_proof['editableObjectCount'] == 299439,
            'Expected the sealed Fischer-descendant world')
    require(patch == source['terrainPatch'] and patch['baseWrpSha256'] == crossing['baselineWrpSha256'],
            'Expected the independently checked Havelchaussee terrain heights')
    crossings = [args.crossing / f'{role}-geometry.json' for role in ROLES]
    require(all(file_sha256(path) == crossing['models'][role]['geometrySha256']
                for path, role in zip(crossings, ROLES, strict=True)), 'Changed Havelchaussee source model')
    require(file_sha256(args.structures) == source['sourceVectorsSha256']['bauwerkeflaechen'],
            'Changed official survey anchors')
    _, batch = checked_header(args.old_roads / 'batch')
    check = read_checkpoint(args.old_roads / 'batch', BLOCK, batch, set())
    require(check is not None, 'Missing sealed AVUS block r0016-c0010')
    mesh = read_json(args.old_roads / 'batch' / BLOCK_NAME / 'mesh.json')
    old_paths = {f"{PREFIX}/{tile['name']}.p3d": tile for tile in mesh['tiles']}
    require(len(old_paths) == len(mesh['tiles']), 'Duplicate model in the inherited AVUS block')
    poses = stored_poses(wrp, old_paths.keys())
    return wrp, patch, check, crossings, old_paths, poses


def selected_faces(args, poses, roads, area):
    certificate = read_json(args.native_assets / 'proof.json')['roads']
    for path, tile in sorted(roads.items(), key=lambda item: (list(MATERIALS).index(item[1]['kind']), item[0])):
        e, n, _ = tile['originUtm']
        if not area.intersects(box(e-48., n-48., e+48., n+48.)):
            continue
        ident, pose = poses[path]
        native = certificate[path]
        source = args.old_roads / 'mlod' / BLOCK_NAME / 'models' / Path(path).name
        native_anchor = unpack('<3f', pack('<3f', *native['dayzXYZ']))
        require(pose[9:] == tuple(tile['dayzXYZ']) == native_anchor and native['model'] == path
                and native['mlodSha256'] == file_sha256(source)
                and native['odolSha256'] == file_sha256(args.native_assets / 'assets' / path),
                f'Inherited AVUS model or placed transform changed: {path}')
        road = binary_lods(source, pose)['roadway']
        require(len(road) == native['roadwayFaces'], f'Inherited source Roadway count changed: {path}')
        yield path, tile['kind'], {'id': ident, 'dayzXYZ': list(pose[9:]), 'odolSha256': native['odolSha256'],
                                  'mlodSha256': native['mlodSha256']}, road


def build(args):
    wrp, patch, check, crossings, roads, poses = inputs(args)
    center = get_features(args.structures)[AVUS].centroid
    model = RoadModel('berlin_havelchaussee_grade_ties', [center.x, center.y, 43.])
    used, omitted, worst_height = [], 0., 0.
    partition = union_all([])
    full_crossing = union_all([bridge_mask(path) for path in crossings])
    rows = patch['changedVertices']
    with NativeGround(wrp, FRAME) as original, CutGround(wrp, rows) as ground:
        require(all(original._vertex(row['column'], row['rowFromSouth']) == row['oldMnhn'] for row in rows),
                'The descendant changed an exact Havelchaussee terrain height')
        influence = affected_ground(original, rows)
        support_area = influence.difference(full_crossing)
        for path, kind, provenance, faces in selected_faces(args, poses, roads, support_area):
            parts, replacements, depth = [], 0, 0.
            for xyz in faces:
                xy, heights = [v[:2] for v in xyz], [v[2] for v in xyz]
                require(len(xy) == 3, f'Unexpected live Roadway face in {path}')
                clip = Polygon(xy).intersection(support_area).difference(partition)
                if clip.area <= 1e-10:
                    continue

                def level(point):
                    return triangle_height(xy, heights, *point)

                # Binarize has already verified that this inherited Roadway is
                # the ordinary ground-following object at the exact WRP anchor.
                parts.append(clip)
                for under in ground.floor_parts(clip, (0, 0, 0)):
                    for face in triangulated(under):
                        polygon = Polygon(face)
                        if not retained(face):
                            omitted += polygon.area
                            continue
                        offset_error = max(abs(level(p) - original.height(*p) - OFFSET) for p in face)
                        require(offset_error < .004, f'Signed predecessor Roadway is no longer ground-bound: {path}')
                        worst_height = max(worst_height, offset_error)
                        below = max(.17, max(level(p) - ground.height(*p) for p in face) + .08)
                        depth = max(depth, below)
                        model.add_slab(face, level, below, MATERIALS[kind], collision=True)
                        replacements += 1
            if parts:
                footprint = union_all(parts)
                partition = partition.union(footprint)
                used.append({'path': path, **provenance, 'coveredPlanM2': footprint.area,
                             'tiesFaceCount': replacements, 'maxClosedSupportDepthM': depth})

    require(model.roadway['faces'] and omitted < .008, f'Havelchaussee support leaves {omitted:.6f} m² unmeshed')
    return model.data(), {
        'format': 'berlin-havelchaussee-surveyed-old-height-ties-1', 'nativeBlock': BLOCK_NAME,
        'baselineWrpSha256': file_sha256(wrp), 'baselineWorldProofSha256': file_sha256(args.baseline / 'verified-world.json'),
        'crossingIndependentProofSha256': file_sha256(args.crossing / 'independent-proof.json'),
        'proposedHeightPatchSha256': file_sha256(args.crossing / 'terrain-height-patch.json'),
        'nativeRoadVerificationSha256': file_sha256(args.native_assets / 'proof.json'),
        'inheritedBlockMeshSha256': check['meshSha256'], 'inheritedBlockCheckpointSha256': check['checkpointSha256'],
        'affectedTerrainAreaM2': influence.area, 'convertedOldRoadAreaM2': partition.area,
        'maximumReplayedElevationVsOldTerrainM': worst_height, 'tinyTriangleOmittedAreaM2': omitted,
        'oldRoadSupportAuthority': used, 'newRoadwayFaces': len(model.roadway['faces']),
        'collisionComponents': len(model.colliders), 'sourceGeometryOnly': True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('baseline', 'crossing', 'old-roads', 'native-assets', 'structures', 'out'):
        parser.add_argument('--' + key, type=Path, required=True)
    args = parser.parse_args()
    require_new(args.out)
    data, proof = build(args)
    args.out.mkdir()
    geometry = args.out / 'ties-geometry.json'
    write_json(geometry, data)
    proof['tiesGeometrySha256'] = file_sha256(geometry)
    write_json(args.out / 'ties-proof.json', proof)


if __name__ == '__main__':
    main()
