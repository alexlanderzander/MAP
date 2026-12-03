#!/usr/bin/env python3
"""Prepare verified whole floors as a delta over an existing signed city tile."""

import argparse
import json
import math
from hashlib import sha256
from pathlib import Path
import subprocess
import sys

from shapely import affinity
from shapely.geometry import Polygon, shape

from stage_cohort_mlods import interiors_match
from stage_source_cohort import MODEL_KEYS, canonical, index
from native_ground import NativeGround

NATIVE_BUILD = Path(__file__).resolve().parents[2] / 'native_build'
sys.path.insert(0, str(NATIVE_BUILD))
from city_shards import CITY, compiler_assets, config, digest, observations, previous_city_models, resolve
from package_catalog import read_json, require_new, write_json
from stage_city_batch import reflink_file, stage as build_inputs
from stage_city_repair import stage as build_delta
from verify_city_wrp import require


def verify_terrain(current, survey, old_geometry, models, placements):
    frame = (368000., 5796000., 417152., 5845152.)
    proof, vertices = {}, set()
    with NativeGround(current, frame) as deployed, NativeGround(survey, frame) as original:
        for uid, model in models.items():
            footprint = shape(model['footprintUtm'])
            west, south, east, north = footprint.bounds
            valid = footprint.buffer(.001)
            col0, row0 = (math.floor((coord-zero)/12) for coord, zero in zip((west-.002, south-.002), frame))
            col1, row1 = (math.ceil((coord-zero)/12) for coord, zero in zip((east+.002, north+.002), frame))
            require(0 <= col0 < col1 < original.grid and 0 <= row0 < row1 < original.grid,
                    f'Invalid support extent: {uid}')
            for row in range(row0, row1 + 1):
                lo = 24 + 4*(row*original.grid + col0)
                hi = lo + 4*(col1 - col0 + 1)
                require(original.wrp[lo:hi] == deployed.wrp[lo:hi], f'Floor terrain changed: {uid}')
                vertices.update((row, col) for col in range(col0, col1 + 1))
            easting, northing, height = model['originUtm']
            collision = model['collisionComponents']
            require(collision and all(valid.covers(affinity.translate(Polygon(ring), easting, northing))
                                      for ring in collision), f'Collision extends beyond the surveyed footprint: {uid}')
            x, y, z = placements[uid]['restoredOriginDayzXYZ']
            errors = [abs(local_y - max(.06, deployed.height(frame[0]+x+local_x, frame[1]+z+local_z)-y+.06))
                      for local_x, local_z, local_y in model['roadway']['vertices']]
            require(errors and max(errors) <= .0005, f'Actual float32 placement loses terrain support: {uid}')
            old = old_geometry[uid]['interior']
            proof[uid] = {'oldLootSlots': len(old['lootSlots']), 'newLootSlots': len(model['interior']['lootSlots']),
                          'newFloorAreaM2': model['interior']['clearFloorAreaM2'],
                          'actualAnchorDayzXYZ': [x,y,z], 'wrpId': placements[uid]['wrpId'],
                          'maxFloat32PlacedRoadwaySupportErrorM': max(errors)}
    return proof, len(vertices)


def stage(args):
    require_new(args.output)
    tile = args.tile.lower()
    prefix = f'{CITY}/{tile}'
    prior_full, receipt, native = previous_city_models(args.previous, tile)
    prior_plan = read_json(prior_full/'batch.json')
    prior = resolve(prior_full, prior_plan['tiles'][0]['exports'][0]).parent
    world_proof = args.world/'verified-world.json'
    world = read_json(world_proof)
    wrp, readback = args.world/'berlinfull.wrp', args.world/'city-placement-readback.json'
    require(world['editableWrpSha256'] == digest(wrp) and world['mergedCityPlacementReadbackSha256'] == digest(readback),
            'Changed production world or placement records')
    poses = index(read_json(readback)['appendedModelPlacements'], 'cityGmlId')
    binding, = [group for group in world['signedTileIndexes'] if tile in group['tiles']]
    signed_path = Path(binding['index']['path'])
    signed_proof = Path(binding['signedShardProof']['path'])
    package = args.package/'package-proof.json'
    archive = signed_path.parent.parent/'verified'/f'berlin_city_{tile}.pbo'
    require(binding['index']['sha256'] == digest(signed_path)
            and binding['signedShardProof']['sha256'] == digest(signed_proof)
            and read_json(signed_proof)['cityModelIndexSha256'] == digest(signed_path)
            and binding['tiles'][tile]['archiveSha256'] == read_json(signed_proof)['archivesSha256'][archive.name]
            == read_json(package)['archives_sha256'][archive.name] == digest(archive),
            'Prior native model inventory does not bind to the accepted package')
    signed, = [row for row in read_json(signed_path)['tiles'] if row['tile'] == tile]
    signed_models = index(signed['models'], 'cityGmlId')
    manifest_path = prior/'manifest.json'
    manifest = read_json(manifest_path)
    before = index(manifest['buildings'], 'cityGmlId')
    state = read_json(prior/'mlod-tile-state.json')
    configuration = config(tile, prefix, index(manifest['buildings'], 'name'))
    require(len(before) == len(native) == len(signed_models) == state['models'] == binding['tiles'][tile]['models']
            and state['files']['manifest.json'] == digest(manifest_path)
            and sha256(configuration.encode()).hexdigest() == signed['configSourceSha256'],
            'Unexpected model membership or configuration')
    for uid, row in before.items():
        leaf, name = Path(row['file']).name, row['name']
        native_model = signed_models[uid]
        require(canonical(row['nativeModelPath']) == native_model['path'] == poses[uid]['name']
                and row['className'] == native_model['className'] and row['dayzXYZ'] == poses[uid]['requestedDayzXYZ']
                and native[leaf].name == f'{name}.p3d'
                and row['sha256'] == receipt.inputs[prior_full/'project'/prefix/leaf] == native_model['mlodSha256']
                and receipt.outputs[native[leaf]] == native_model['odolSha256']
                and state['files'][row['file']] == digest(prior/row['file']) == row['sha256'],
                f'Prior model or WRP anchor changed: {uid}')

    audit_tile = args.audit/'entry-room-sweep'/args.tile
    progress_path = args.audit/'full-171-tile-verified-progress.json'
    progress = read_json(progress_path)
    audited_tile, = [row for row in progress['tiles'] if row['tile'] == args.tile]
    export_proof = read_json(args.export_proof)
    export, = [row for row in export_proof['entries'] if row['tile'] == args.tile]
    audit_result_path, delta_geometry_path = audit_tile/'tile-result.json', audit_tile/'geometry.json'
    audited = read_json(audit_result_path)
    delta_source = args.audit/'full-171-tile-editable-mlods'/args.tile
    delta_manifest = read_json(delta_source/'manifest.json')
    require(progress['finished'] is True and export_proof['progressSha256'] == digest(progress_path)
            and progress['source']['terrainSha256'] == digest(args.survey_wrp)
            and audited_tile['resultSha256'] == digest(audit_result_path)
            and audited['replacementGeometrySha256'] == export['sourceGeometrySha256']
            == delta_manifest['sourceGeometrySha256'] == digest(delta_geometry_path)
            and export['manifestSha256'] == digest(delta_source/'manifest.json')
            and manifest['sourceGeometrySha256'] == digest(args.previous_geometry)
            and audited['sourceGeometrySha256'] == digest(args.audit_baseline_geometry)
            and all(delta_manifest[k] == manifest[k] for k in delta_manifest.keys()-{'sourceGeometrySha256','buildings'}),
            'Audited delta source or installed predecessor changed')
    delta_geo = index(read_json(delta_geometry_path)['buildings'], 'cityGmlId')
    delta = index(delta_manifest['buildings'], 'cityGmlId')
    approved = index([row for row in audited['buildings'] if row['result'] == 'expanded_full_ground_floor'], 'id')
    require(delta.keys() == delta_geo.keys() == approved.keys() and delta.keys() < before.keys()
            and len(delta) == export['exported'] == audited['verifiedModels'] == audited_tile['verifiedModels'],
            'Changed model/geometry/approval membership')
    combined = read_json(args.previous_geometry)
    old_geo = index(combined['buildings'], 'cityGmlId')
    raw = index([row for row in read_json(args.audit_baseline_geometry)['buildings']
                 if row['cityGmlId'] in delta], 'cityGmlId')
    require(old_geo.keys() == before.keys(), 'Incomplete predecessor geometry')
    for uid, row in delta.items():
        old, new = old_geo[uid], delta_geo[uid]
        exterior = [part for part in raw[uid]['visualSurfaces'] if part.get('kind') not in (None, 'interior_wall')]
        require(old == raw[uid] and all(row[k] == new[k] == old[k] == before[uid][k] for k in MODEL_KEYS)
                and row['file'] == before[uid]['file']
                and row['sha256'] == digest(delta_source/row['file']) != before[uid]['sha256']
                and all(new[k] == old[k] for k in ('footprintUtm', 'collisionTop'))
                and old['interior']['mode'] == 'entry_room' and new['interior']['mode'] == 'ground_floor'
                and new['interior']['entrance'] == old['interior']['entrance']
                and interiors_match(row['interior'], new['interior'])
                and new['visualSurfaces'][:len(exterior)] == exterior
                and sha256(json.dumps(exterior).encode()).hexdigest() == approved[uid]['surveyedMeshSha256'],
                f'Changed exterior, door, placement, identity or audited geometry: {uid}')
    floor_results, vertex_count = verify_terrain(wrp, args.survey_wrp, old_geo, delta_geo, poses)

    target = args.output/'mlods'/args.tile
    (target/'models').mkdir(parents=True)
    combined['buildings'] = [delta_geo.get(row['cityGmlId'], row) for row in combined['buildings']]
    combined_path = args.output/'full-geometry.json'
    write_json(combined_path, combined)
    del combined, old_geo
    files = state['files'].copy()
    replacements = {row['file']: row for row in delta.values()}
    for name in sorted(files):
        if name == 'manifest.json':
            continue
        leaf = Path(name).name
        replacement = replacements.get(name)
        origin = delta_source/name if replacement else prior/name
        reflink_file(origin, target/name)
        if replacement:
            files[name] = replacement['sha256']
        require(digest(target/name) == files[name], f'Changed staged MLOD or metadata: {leaf}')
    manifest['buildings'] = [delta.get(row['cityGmlId'], row) for row in manifest['buildings']]
    manifest['sourceGeometrySha256'] = digest(combined_path)
    write_json(target/'manifest.json', manifest)
    files['manifest.json'] = digest(target/'manifest.json')
    write_json(target/'mlod-tile-state.json', {
        **state, 'files': files, 'sourceGeometrySha256': digest(combined_path),
        'scope': 'published_model_identities_with_verified_whole_ground_floor_delta',
        'priorMlodTileStateSha256': digest(prior/'mlod-tile-state.json'),
    })
    full, patch = args.output/'compiler-full', args.output/'compiler-delta'
    build_inputs(target.parent, prior_full, full, [args.tile], reflink=True)
    build_delta(full, args.previous, tile, patch)
    delta_receipt = read_json(patch/'repair-preflight.json')
    require(delta_receipt['recompiledModels'] == {Path(row['file']).name: row['sha256'] for row in delta.values()}
            and delta_receipt['reusedModels'] == len(before)-len(delta)
            and not any((patch/'output').iterdir()) and not (patch/'binarize-direct.exit').exists(),
            'Staged compiler delta does not match the exact floor approvals')
    pins = observations(patch/'inputs.sha256')
    require(len(pins) == len(delta) + len(compiler_assets(patch, pins)), 'Unpinned or unexpected compiler files')
    for row in delta.values():
        staged = patch/'project'/prefix/Path(row['file']).name
        decoded = subprocess.run([args.mlod_tool, 'compare', delta_source/row['file'], staged],
                                 check=True, text=True, capture_output=True)
        result = json.loads(decoded.stdout)
        require(result['equalCoreMlodGeometry'] and result['direct'] == result['blender'] == row['lods'],
                f"The compiler input has different edited LODs: {row['cityGmlId']}")
    write_json(args.output/'floor-native-ready.json', {
        'format': 'berlin-signed-floor-delta-compiler-ready-1', 'tile': args.tile,
        'editableWrpSha256': world['editableWrpSha256'], 'verifiedWorldSha256': digest(world_proof),
        'cityPlacementReadbackSha256': digest(readback), 'priorArchiveSha256': digest(archive),
        'priorConfigSourceSha256': signed['configSourceSha256'], 'priorSignedIndexSha256': digest(signed_path),
        'priorCompilerBatchSha256': digest(args.previous), 'priorMlodManifestSha256': digest(manifest_path),
        'auditedFloorExportProofSha256': digest(args.export_proof), 'auditedTileResultSha256': digest(audit_result_path),
        'auditedBaselineGeometrySha256': audited['sourceGeometrySha256'],
        'auditedDeltaMlodManifestSha256': export['manifestSha256'],
        'editableMlodComparatorSha256': digest(args.mlod_tool),
        'sourceTerrainSha256': progress['source']['terrainSha256'], 'matchingTerrainVertices': vertex_count,
        'untouchedModelsAndNativeOutputs': len(before)-len(delta), 'replacementModels': floor_results,
        'installedGeometrySha256': digest(combined_path), 'fullStagedManifestSha256': files['manifest.json'],
        'compilerDeltaInputsSha256': digest(patch/'inputs.sha256'),
        'compilerDeltaPlanSha256': digest(patch/'batch.json'), 'compilerPreflightSha256': digest(patch/'repair-preflight.json'),
        'nativeCompilationPending': True, 'nativeGameRun': False,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tile', required=True)
    for arg in ('previous','previous-geometry','world','package','audit','audit-baseline-geometry',
                'export-proof','survey-wrp','mlod-tool','output'):
        parser.add_argument('--'+arg, type=Path, required=True)
    args = parser.parse_args()
    for name, value in vars(args).items():
        if isinstance(value, Path):
            setattr(args, name, value.resolve(strict=name != 'output'))
    stage(args)
    print(args.output/'floor-native-ready.json')


if __name__ == '__main__':
    main()
