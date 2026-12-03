#!/usr/bin/env python3
"""Independently verify the diagnostic combined stage against accepted Havel-25 inputs."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from mmap import mmap, ACCESS_READ
from pathlib import Path

from assemble_staged_city_world import compiler_inputs
from package_catalog import BuildError, CITY, model_paths, read_json, require_new, write_json
from stage_additive_havel_compiler_inputs import READY_FORMATS, check_parent_package
from verify_city_wrp import digest, prefix_end, require
from verify_havel_signed_city_stage import MODELS, WORLD_PROOF, WRP, new_inputs


NORTH = 'lod2_384_5818'
SOUTH = 'lod2_384_5810'
DEP = Path('dependency-artifacts/by-index')


def verify_physics(group, after):
    root = Path(group['index']['path']).parents[1]
    signed = read_json(Path(group['signedShardProof']['path']))
    index = read_json(Path(group['index']['path']))
    tile, = index['tiles']
    prefix = tile['package']['prefix']
    report = root/'physics'/f"{tile['tile']}.jsonl"
    report_sha = digest(report)
    require(report_sha == signed['physicsReadbackSha256'][tile['tile']], 'Changed signed native physics report')
    rows = {}
    faces = Counter()
    model_counts = Counter()
    with report.open(encoding='utf-8') as stream:
        for line in stream:
            row = json.loads(line)
            name = row['model']
            require(name not in rows and row['status'] == 'verified'
                    and row['verification'] == 'city_odol_exact_physics_v1'
                    and after[Path('project', prefix, f'{name}.p3d')] == row['odolSha256']
                    and len({lod['resolution'] for lod in row['physicsLods']}) == len(row['physicsLods']),
                    f'Native staged collision data does not match signed physics: {name}')
            for lod in row['physicsLods']:
                faces[lod['resolution']] += lod['faces']
                model_counts[lod['resolution']] += 1
            rows[name] = (row['mlodSha256'], row['odolSha256'])
    require(rows == {Path(row['path']).stem: (row['mlodSha256'], row['odolSha256']) for row in tile['models']},
            'Physics report membership differs from exact staged city models')
    return {'nativePhysicsReadbackSha256': report_sha, 'modelsByPhysicsLod': model_counts,
            'facesByPhysicsLod': faces, 'verifiedModels': len(rows)}


def stage_proof(args):
    require_new(args.output)
    old_ready = read_json(args.previous_ready)
    old_world = read_json(args.previous / WORLD_PROOF)
    bundle = read_json(args.source/'combined-candidate-proof.json')
    current_proof = args.source/'verified-world.json'
    current = read_json(current_proof)
    pin_source = args.stage/'inputs.sha256'
    require(old_ready['format'] in READY_FORMATS and Path(old_ready['stageDirectory']) == args.previous
            and old_ready['signedTiles'] == 25 and old_ready['editableWrpSha256'] == old_world['editableWrpSha256']
            and old_ready['compilerInputsSha256'] == digest(args.previous/'inputs.sha256')
            and old_ready['stagedWorldProofSha256'] == digest(args.previous/WORLD_PROOF),
            'Previous Havel-25 compiler inputs do not bind to accepted immutable pins')
    prior_package = check_parent_package(args, old_world, old_ready)
    require(bundle['format'] == 'berlin-havel26-floor-combined-candidate-1'
            and current['format'] == 'berlin-havel26-floor-combined-diagnostic-world-1'
            and current['diagnosticOnly'] is True and current['releaseApproval'] is False
            and current['previousWorldProofSha256'] == old_ready['stagedWorldProofSha256']
            and current['sourceWrpSha256'] == old_ready['editableWrpSha256']
            and current['terrainAndMaterialPrefixSha256'] == old_ready['editableTerrainAndMaterialPrefixSha256']
            and current['scopedTerrainEquivalenceSha256'] == digest(args.source/'terrain-equivalence-proof.json')
            and bundle['combinedWorldProofSha256'] == digest(current_proof)
            and bundle['combinedEditableWrpSha256'] == current['editableWrpSha256']
            and bundle['signedCityTiles'] == 26 and bundle['signedCityModels'] == 11147,
            'Use only the exact independently verified combined diagnostic candidate')
    old_south, = [group for group in old_world['signedTileIndexes'] if SOUTH in group['tiles']]
    south, = [group for group in current['signedTileIndexes'] if SOUTH in group['tiles']]
    north, = [group for group in current['signedTileIndexes'] if NORTH in group['tiles']]
    require(old_world['modelIndexSha256s'] == [group['index']['sha256'] for group in old_world['signedTileIndexes']]
            and current['modelIndexSha256s'] == [group['index']['sha256'] for group in current['signedTileIndexes']]
            and sorted(south['tiles']) == [SOUTH] and sorted(north['tiles']) == [NORTH]
            and [south if group == old_south else group for group in old_world['signedTileIndexes']] + [north]
            == current['signedTileIndexes'], 'Inherited dependencies other than the approved floor group changed')
    before, after = compiler_inputs(args.previous), compiler_inputs(args.stage)
    signed_models, configs, added_dependencies = new_inputs([north])
    south_models, south_config, replacement_dependencies = new_inputs([south])
    updated = {Path('project', name) for name in bundle['updatedFloorsWithPreservedRecords']}
    replaced = DEP / old_south['index']['sha256']
    old_dependencies = {path for path in before if path.is_relative_to(replaced)}
    incoming = {**signed_models, **configs, **added_dependencies, **replacement_dependencies}
    expected_changed = {WRP, WORLD_PROOF, MODELS} | updated
    manifest_changes = {path for path in before.keys() & after.keys() if after[path] != before[path]}
    require(len(before) == old_ready['pinnedInputCount'] and len(signed_models) == 713 and len(south_models) == 1107
            and len(updated) == 9 and len(configs) == len(south_config) == 1
            and after.keys() - before.keys() == incoming.keys()
            and before.keys() - after.keys() == old_dependencies and len(old_dependencies) == 5
            and manifest_changes == expected_changed
            and all(after[path] == value for path, value in (incoming | south_models | south_config).items()),
            'Compiler input differences exceed one signed tile addition, nine floor ODOLs and their exact receipts')
    require(set(model_paths(args.stage/MODELS)) == set(model_paths(args.source/'world-models.txt'))
            and all(digest(args.stage/path) == after[path] for path in (WRP, WORLD_PROOF, MODELS))
            and after[WRP] == current['editableWrpSha256'] and after[WORLD_PROOF] == digest(current_proof)
            and after[MODELS] == current['worldModelsSha256']
            and not any((args.stage/'output').iterdir()) and not any(args.stage.glob('binarize-direct.*')),
            'Wrong staged world, required model inventory or compiler launch state')
    for relative, link in (('project/binarize', args.stage/'Binarize'),
                           ('compat/pfx/dosdevices/p:', args.stage/'project'),
                           ('compat/pfx/dosdevices/z:', args.stage)):
        alias = args.stage/relative
        require(alias.is_symlink() and alias.resolve(strict=True) == link, f'Native compiler alias is invalid: {relative}')
    with (args.stage/WRP).open('rb') as stream, mmap(stream.fileno(),0,access=ACCESS_READ) as data, memoryview(data) as view:
        prefix_sha = sha256(view[:prefix_end(data)]).hexdigest()
    require(prefix_sha == current['terrainAndMaterialPrefixSha256'], 'Staged editable terrain/material bytes changed')
    inherited_colliders = {p.as_posix():value for p,value in after.items()
                           if p in before and p.suffix.lower() == '.p3d' and p not in updated}
    non_city_colliders = {p: value for p,value in inherited_colliders.items() if not p.startswith(f'project/{CITY}/')}
    require(inherited_colliders and non_city_colliders, 'No inherited signed or terrain collision models pinned')
    canonical_sha = lambda pins: sha256(json.dumps(pins, sort_keys=True, separators=(',',':')).encode()).hexdigest()
    physics = {NORTH: verify_physics(north, after), SOUTH: verify_physics(south, after)}
    write_json(args.output, {
        'format': 'berlin-havel26-nine-floors-diagnostic-compiler-input-1', 'diagnosticOnly': True, 'releaseApproval': False,
        'stageDirectory': str(args.stage), 'compilerInputsSha256': digest(pin_source),
        'acceptedPreviousReadyProofSha256': digest(args.previous_ready), **prior_package,
        'verifiedCombinedCandidateProofSha256': digest(args.source/'combined-candidate-proof.json'),
        'stagedWorldProofSha256': after[WORLD_PROOF], 'editableWrpSha256': after[WRP], 'requiredModelListSha256': after[MODELS],
        'editableTerrainAndMaterialsSha256': prefix_sha, 'nativeWorldBrushOutputVerified': False,
        'signedTiles': 26, 'verifiedSignedCityModels': 11147, 'editableObjects': current['editableObjectCount'],
        'includedNewCharlottenburgModels': len(signed_models), 'updatedHavelFloorModels': len(updated),
        'pins': len(after), 'retainedPredecessorPinsExact': len(before)-len(old_dependencies)-len(expected_changed),
        'newPins': len(incoming), 'retiredOldFloorDependencyPins': len(old_dependencies),
        'changedPredecessorPins': sorted(path.as_posix() for path in expected_changed),
        'inheritedNativeP3dPinCount': len(inherited_colliders), 'inheritedNativeP3dPinsSha256': canonical_sha(inherited_colliders),
        'inheritedNonCityP3dPinCount': len(non_city_colliders), 'inheritedNonCityP3dPinsSha256': canonical_sha(non_city_colliders),
        'changedGroupNativePhysics': physics, 'emptyCompilerOutputVerified': True,
        'nativeCompilerRun': False, 'nativeGameRun': False,
    })
    print(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('previous','previous-ready','previous-package-acceptance','source','stage','output'):
        parser.add_argument('--'+field, type=lambda value: Path(value).resolve(), required=True)
    try:
        stage_proof(parser.parse_args())
    except (BuildError, KeyError, OSError, TypeError, ValueError, StopIteration) as error:
        parser.exit(1, f'Verify Havel-26 diagnostic compiler inputs: {error}\n')


if __name__ == '__main__':
    main()
