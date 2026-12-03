#!/usr/bin/env python3
"""Stage trim-only MLODs and an exact old-road retirement plan for Havelchaussee."""

import argparse
from math import ceil
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from shapely import union_all
from shapely.affinity import translate
from shapely.geometry import Point, Polygon, box

from package_catalog import file_sha256, read_json, require_new, write_json
from prepare_havelchaussee_ties import BLOCK_NAME, FRAME, inputs, selected_faces
from prepare_detailnetz import geometry_parts
from prepare_street_surfaces import NativeGround, tile_mesh, write_mesh
from stage_street_mask_patch import bridge_mask, footprint
from street_index import TILE
from verify_city_wrp import require
from verify_fischerhuettenweg_world import Surface, binary_lods
from verify_havelchaussee_ties import area, positioned


def road_tiles(args, wrp, mask, old_roads, poses):
    replacement, retirement, reports = [], [], {}
    with NativeGround(wrp, FRAME) as ground:
        for model, kind, pins, faces in selected_faces(args, poses, old_roads, mask):
            previous = old_roads[model]
            e, n, _ = previous['originUtm']
            prior = translate(footprint(previous), e, n)
            removed = prior.intersection(mask).area
            if removed <= .00002:
                continue
            after = prior.difference(mask)
            row, col = map(int, previous['name'].rsplit('_', 2)[1:])
            new, omitted = tile_mesh(after, ground, kind, row, col, e - TILE/2, n - TILE/2)
            record = {**pins, 'model': model, 'priorOrdinaryRoadwayAreaM2': prior.area,
                      'coveredByNewModelsM2': removed, 'ordinaryRemainderM2': after.area,
                      'smallFragmentOmissionM2': omitted}
            if new is None:
                require(after.area < .00024, f'An old road cannot be retired with usable remaining area: {model}')
                retirement.append(record)
            else:
                require(new['originUtm'] == previous['originUtm'] and new['dayzXYZ'] == previous['dayzXYZ'],
                        f'Descendant road anchor changed: {model}')
                reconstructed = translate(footprint(new), e, n)
                require(reconstructed.symmetric_difference(after).area < omitted + 1e-5,
                        f'Remesh changed an ordinary surface outside the reviewed mask: {model}')
                replacement.append(new)
                reports[model] = (record, faces, after)
    return replacement, retirement, reports


def independent_readback(folder, mesh, reports, mask, poses):
    exported = read_json(folder / 'manifest.json')
    require(exported['sourceManifestSha256'] == file_sha256(mesh) and len(exported['tiles']) == len(reports),
            'Rust road source receipt differs from the exact replacement mesh')
    model_proofs = []
    for asset in exported['tiles']:
        model = asset['model']
        previous, inherited_faces, planned = reports[model]
        ident, pose = poses[model]
        asset_path = folder / asset['file']
        require(file_sha256(asset_path) == asset['sha256'] and ident == previous['id'], f'Bad MLOD receipt: {model}')
        actual = binary_lods(asset_path, pose)['roadway']
        inherited = Surface(inherited_faces)
        polygons = union_all([Polygon([p[:2] for p in face]) for face in actual])
        max_height, max_gap = 0., 0.
        for face in actual:
            for e, n, height in face:
                known, gap = inherited.contact((e, n))
                max_height = max(max_height, abs(height - known))
                max_gap = max(max_gap, gap)
        difference = polygons.symmetric_difference(planned).area
        overlap = polygons.intersection(mask).area
        require(max_height < .0003 and max_gap < .0005 and overlap < .001 and difference < .001,
                f'Raw MLOD changed its retained old Roadway: {model}, {max_height}, {max_gap}, {overlap}, {difference}')
        model_proofs.append({**previous, 'replacementMlodSha256': asset['sha256'], 'replacementRelativeFile': asset['file'],
                             'roadwayFaces': len(actual), 'readBackMaxHeightDeltaM': max_height,
                             'readBackMaxHorizontalGapM': max_gap, 'readBackMaskOverlapM2': overlap,
                             'readBackFootprintDifferenceM2': difference})
    return model_proofs


def verify_placed_joins(args, road_folder, proof, mask, old_roads, poses, roads, retirements):
    replacement = {row['model']: row for row in roads}
    retired = {row['model'] for row in retirements}
    ordinary = []
    for name, _, _, inherited in selected_faces(args, poses, old_roads, mask.buffer(6.)):
        if name in replacement:
            ordinary.extend(binary_lods(road_folder / replacement[name]['replacementRelativeFile'], poses[name][1])['roadway'])
        elif name not in retired:
            ordinary.extend(inherited)
    ordinary_surface = Surface(ordinary)
    ordinary_plan = area(ordinary)
    definition = read_json(args.ties / 'ties-geometry.json')
    tie_mlod = args.ties / 'mlod/models' / f"{definition['name']}.p3d"
    require(file_sha256(tie_mlod) == proof['tiesMlodSha256'], 'The final tie file differs from its surveyed proof')
    tie = positioned(tie_mlod, definition['originUtm'])['roadway']
    ties = Surface(tie)
    tie_plan = area(tie)
    approach_surfaces = {}
    hashes = read_json(args.crossing / 'independent-proof.json')['models']
    for role in ('highway', 'lower'):
        geometry = read_json(args.crossing / f'{role}-geometry.json')
        source = args.crossing / f"{role}-mlod/models/{geometry['name']}.p3d"
        require(file_sha256(source) == hashes[role]['mlodSha256'], f'Changed crossing source MLOD: {role}')
        approach_surfaces[role] = Surface(positioned(source, geometry['originUtm'])['roadway'])
    maximum_seam = max_plan_offset = 0.
    checked = 0
    for join in proof['joins']:
        point = tuple(join['utm'])
        local, ordinary_gap = (ties if join['source'] == 'closed-tie' else ordinary_surface).contact(point)
        role = 'lower' if join['join'].startswith('lower-') else 'highway'
        direct, approach_gap = approach_surfaces[role].contact(point)
        maximum_seam = max(maximum_seam, abs(local - direct))
        max_plan_offset = max(max_plan_offset, ordinary_gap + approach_gap)
        checked += 1
    require(checked == 18 and maximum_seam < .002 and max_plan_offset < .002, 'An inner crossing seam was lost after trimming')

    paired_edges = list(geometry_parts(tie_plan.boundary.intersection(ordinary_plan.buffer(.0008)), 'LineString'))
    length = max_height = max_gap = 0.
    outer_samples = 0
    for edge in paired_edges:
        if edge.length < .004:
            continue
        length += edge.length
        count = ceil(edge.length / .40)
        for index in range(count):
            at = edge.interpolate((index + .5) / count, normalized=True).coords[0]
            old_z, old_gap = ordinary_surface.contact(at)
            tie_z, tie_gap = ties.contact(at)
            max_height = max(max_height, abs(old_z - tie_z))
            max_gap = max(max_gap, old_gap + tie_gap)
            outer_samples += 1
    overlap = ordinary_plan.intersection(tie_plan).area
    require(length > 25. and outer_samples > 60 and max_height < .002 and max_gap < .002 and overlap < .004,
            f'Old-road outer joins did not survive the mask: {length:.3f}m, {max_height:.6f}m, {max_gap:.6f}m')
    return {'innerJoinSamples': checked, 'maximumInnerPlanGapM': max_plan_offset, 'maximumInnerHeightStepM': maximum_seam,
            'pairedOuterEdgeLengthM': length, 'outerJoinSamples': outer_samples, 'maximumOuterPlanGapM': max_gap,
            'maximumOuterHeightStepM': max_height, 'ordinaryTiePlanOverlapM2': overlap}


def stage(args):
    wrp, _, checkpoint, crossings, old_roads, poses = inputs(args)
    tie_geometry = args.ties / 'ties-geometry.json'
    tie_proof = read_json(args.tie_readback)
    require(tie_proof['tiesGeometrySha256'] == file_sha256(tie_geometry)
            and tie_proof['baselineWrpSha256'] == file_sha256(wrp) and tie_proof['evaluatedDayzFloat32Anchor'],
            'Ties must be the exact checked Fischer-descendant source with float32 placement')
    masks = [*crossings, tie_geometry]
    mask = union_all([bridge_mask(p) for p in masks])
    require(box(*checkpoint['boundsUtm']).covers(mask), 'The combined exclusion mask leaves its authorized road block')
    replacement, retirement, reports = road_tiles(args, wrp, mask, old_roads, poses)
    require(replacement and reports, 'No ordinary road models intersected the reviewed plan')

    content = read_json(args.old_roads / 'batch' / BLOCK_NAME / 'mesh.json')
    keys = ('format', 'world', 'horizontalCrs', 'verticalCrs', 'surfaceOffsetM', 'sourceSurvey', 'boundsUtm')
    require_new(args.out)
    with TemporaryDirectory(prefix='havelchaussee-road-replacements.', dir=args.out.parent) as temp:
        candidate = Path(temp, 'output')
        candidate.mkdir()
        mesh = candidate / 'mesh.json'
        mlod = candidate / 'mlod'
        write_mesh(mesh, {key: content[key] for key in keys} | {
            'terrainSha256': tie_proof['baselineWrpSha256'], 'sourceStatus': 'native_validation_pending', 'tiles': replacement,
        })
        subprocess.run([args.exporter, mesh, mlod], check=True)
        model_proofs = independent_readback(mlod, mesh, reports, mask, poses)
        continuity = verify_placed_joins(args, mlod, tie_proof, mask, old_roads, poses, model_proofs, retirement)
        touched = {row['model'] for row in [*model_proofs, *retirement]}
        write_json(candidate / 'proof.json', {
            'format': 'berlin-havelchaussee-street-exclusion-source-replacements-1', 'nativeBlock': BLOCK_NAME,
            'baselineWrpSha256': tie_proof['baselineWrpSha256'], 'tiesIndependentReadbackSha256': file_sha256(args.tie_readback),
            'originalBlockMeshSha256': checkpoint['meshSha256'], 'meshSha256': file_sha256(mesh),
            'maskSourceHashesSha256': [file_sha256(p) for p in masks], 'maskAreaM2': mask.area,
            'newModelReadbackManifestSha256': file_sha256(mlod / 'manifest.json'), 'replacements': model_proofs,
            'retirements': retirement, 'originalModelCount': len(old_roads), 'combinedSourceJoinReadback': continuity,
            'retainedByteExactOldModels': sorted(old_roads.keys() - touched), 'sourceGeometryOnly': True,
        })
        candidate.rename(args.out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('baseline', 'crossing', 'old-roads', 'native-assets', 'structures', 'ties', 'tie-readback', 'exporter', 'out'):
        parser.add_argument('--' + key, type=Path, required=True)
    stage(parser.parse_args())


if __name__ == '__main__':
    main()
