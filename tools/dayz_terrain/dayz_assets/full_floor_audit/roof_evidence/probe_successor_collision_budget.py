#!/usr/bin/env python3
"""Test exact collision compaction for near-cap models in the sealed 391–419 cohort."""

import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess

from export_audited_entry_rooms import checked_export
from native_ground import NativeGround
from roof_probe import evaluators
from sweep import SUCCESS, digest, read_json, require, sha_file, write_json
from sweep_roofs import run_tile


NATIVE_COMPONENT_CAP = 160
MAX_ORIGINAL_COUNT = 180
SAMPLE_TILES = 3


def checked_holds(audit, args):
    report, plan = [read_json(audit / file) for file in ('progress.json', 'sweep-plan.json')]
    require(report['finished'] is True and report['checkpointRange'] == [391, 419]
            and report['planSha256'] == sha_file(audit / 'sweep-plan.json')
            and report['source'] == plan['source']
            and report['source']['sourcePlanSha256'] == sha_file(args.batch / 'batch-plan.json')
            and report['source']['terrainSha256'] == sha_file(args.terrain)
            and len(report['tiles']) == report['tilesEvaluated'] == len(plan['candidateTiles']) == 29,
            'Expected the original completed 391–419 entry-room sweep')
    groups, histogram, seen, original_passes = {}, Counter(), set(), set()
    for row in report['tiles']:
        tile = row['tile']
        path = audit / tile / 'tile-result.json'
        require(sha_file(path) == row['resultSha256']
                and sha_file(args.batch / tile / 'tile-state.json') == plan['newCheckpoints'][tile],
                f'Frozen checkpoint or tile result changed: {tile}')
        state = read_json(path)
        require(state['tile'] == tile and state['sweepPlanSha256'] == report['planSha256'], f'Bad tile result: {tile}')
        groups[tile] = []
        for model in state['buildings']:
            if model['result'] == SUCCESS:
                require(model['id'] not in original_passes, 'Repeated accepted whole-floor source ID')
                original_passes.add(model['id'])
            if model['result'] != 'collision_component_budget':
                continue
            parts = model['candidateComponents']
            require(parts > NATIVE_COMPONENT_CAP and model['sourceGeometrySha256'] == state['sourceGeometrySha256']
                    and model['id'] not in seen and model['tile'] == tile, 'Invalid collision-budget hold')
            seen.add(model['id'])
            histogram[parts] += 1
            if parts <= MAX_ORIGINAL_COUNT:
                groups[tile].append({**model, 'originalCandidateComponents': parts})
    require(sum(histogram.values()) == report['outcomes']['collision_component_budget'] == 225,
            'Expected 225 collision component holds')
    require(len(original_passes) == report['fullFloorsVerifiedSourceOnly'] == 715 and not seen & original_passes,
            'Compaction candidates must be disjoint from the primary editable cohort')
    return groups, histogram


def retain_remaining(groups, initial, prior_path, scope):
    prior = read_json(prior_path)
    expected_first_ids = {tile: [row['id'] for row in groups[tile]] for tile in initial}
    inputs = prior['inputs']
    recipe = {key: value for key, value in scope['algorithmSha256'].items()
              if key != 'probe_successor_collision_budget.py'}
    require(prior['format'] == 'berlin-successor-collision-budget-sample-1'
            and prior['planSha256'] == digest(json.dumps(inputs, sort_keys=True, separators=(',', ':')).encode())
            and all(value == inputs[key] for key, value in scope.items() if key != 'algorithmSha256')
            and all(value == inputs['algorithmSha256'][key] for key, value in recipe.items())
            and inputs['candidateIds'] == expected_first_ids and prior['nativeComponentCap'] == NATIVE_COMPONENT_CAP
            and prior['maxSampledOriginalComponentCount'] == MAX_ORIGINAL_COUNT,
            'Prior near-cap run does not bind the same measured source and acceptance gates')
    first_ids = {identifier for ids in expected_first_ids.values() for identifier in ids}
    prior_ids = {row['id'] for row in prior['rows'] if row['result'] == SUCCESS}
    require(len(prior['rows']) == prior['sampleSize'] == len(first_ids) == 21
            and {row['id'] for row in prior['rows']} == first_ids
            and len(prior_ids) == prior['verifiedEditableFloors']
            == sum(row['verifiedEditableFloors'] for row in prior['sampleTiles'].values()) == 13,
            'Prior compaction proof changed accepted counts or sample IDs')
    remaining = {tile: rows for tile, rows in groups.items() if rows and tile not in initial}
    require(sum(map(len, remaining.values())) == 35
            and not first_ids & {row['id'] for rows in remaining.values() for row in rows},
            'Remaining cohort must contain exactly 35 previously untested buildings')
    return remaining, prior_ids


def probe(args):
    groups, histogram = checked_holds(args.audit, args)
    near_cap_count = sum(map(len, groups.values()))
    initial = sorted(groups, key=lambda tile: (-len(groups[tile]), tile))[:SAMPLE_TILES]
    fit, verify = evaluators()
    inputs = {'sourceAuditSha256': sha_file(args.audit / 'progress.json'),
              'sourceGeometryPlanSha256': sha_file(args.batch / 'batch-plan.json'),
              'terrainWrpSha256': sha_file(args.terrain), 'editableWriterSha256': sha_file(args.writer),
              'algorithmSha256': {name: sha_file(Path(__file__).parent / name) for name in (
                  'probe_successor_collision_budget.py', 'roof_probe.py', 'roof_overhead.py', 'measure_roofs.py',
                  'sweep_roofs.py', '../expand.py', '../sweep.py', '../exact_collision_probe.py', '../../native_ground.py')}}
    prior_ids = set()
    selected = initial
    if args.after_proof:
        groups, prior_ids = retain_remaining(groups, initial, args.after_proof, inputs)
        selected = sorted(groups, key=lambda tile: (-len(groups[tile]), tile))
        inputs['priorNearCapProofSha256'] = sha_file(args.after_proof)
    inputs['candidateIds'] = {tile: [row['id'] for row in groups[tile]] for tile in selected}
    pin = digest(json.dumps(inputs, sort_keys=True, separators=(',', ':')).encode())
    args.output.mkdir(exist_ok=False)
    results, tiles = [], {}
    with NativeGround(args.terrain, read_json(args.batch / 'batch-plan.json')['terrainBounds']) as ground:
        for tile in selected:
            rows = groups[tile]
            proof = run_tile(args, tile, rows, pin, ground, fit, verify)
            results.extend(proof['buildings'])
            folder = args.output / tile
            count = sum(row['result'] == SUCCESS for row in proof['buildings'])
            editable = None
            if count:
                geometry = folder / 'geometry.json'
                models = read_json(geometry)['buildings']
                identities = {row['cityGmlId']: (row['name'], row['nativeModelPath']) for row in models}
                require(count == len(models) == len(identities)
                        and {row['id'] for row in proof['buildings'] if row['result'] == SUCCESS} == identities.keys()
                        and all(len(row['collisionComponents']) <= NATIVE_COMPONENT_CAP for row in models)
                        and sha_file(geometry) == proof['replacementSha256'], 'Accepted source or component cap changed')
                target = folder / 'editable'
                with (folder / 'export.log').open('wb') as log:
                    subprocess.run([args.writer, 'export', geometry, target], stdout=log, stderr=subprocess.STDOUT, check=True)
                editable = checked_export(target, geometry, identities, tile)
            tiles[tile] = {'tileReceiptSha256': sha_file(folder / 'tile-result.json'),
                           'replacementSha256': proof['replacementSha256'], 'editableManifestSha256': editable,
                           'verifiedEditableFloors': count}
    accepted = [row for row in results if row['result'] == SUCCESS]
    report = {'format': 'berlin-successor-collision-budget-sample-1', 'inputs': inputs, 'planSha256': pin,
              'nativeComponentCap': NATIVE_COMPONENT_CAP, 'maxSampledOriginalComponentCount': MAX_ORIGINAL_COUNT,
              'sourceBudgetHolds': sum(histogram.values()), 'sourceComponentCountHistogram': dict(sorted(histogram.items())),
              'sourceNearCapHolds': near_cap_count, 'sampleSize': len(results), 'sampleTiles': tiles,
              'verifiedEditableFloors': len(accepted), 'outcomes': Counter(row['result'] for row in results),
              'rows': results, 'runtimeCoverageVerified': False}
    if args.after_proof:
        accepted_ids = {row['id'] for row in accepted}
        require(len(accepted_ids) == len(accepted) and not accepted_ids & prior_ids,
                'Reused earlier editable identity')
        report['completeNearCapCoverage'] = {'checked': 21 + len(results),
            'editableFloors': len(prior_ids | accepted_ids), 'acceptedIds': sorted(prior_ids | accepted_ids),
            'disjointFromPrimaryEditableCohort': True}
    write_json(args.output / 'collision-budget-sample-proof.json', report)
    print(json.dumps({key: report[key] for key in ('sampleSize', 'verifiedEditableFloors', 'outcomes')}, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('batch', 'cache', 'terrain', 'audit', 'writer', 'output'):
        parser.add_argument(key, type=Path)
    parser.add_argument('--after-proof', type=Path, help='Reopen only the remaining near-cap buildings after the verified initial sample')
    probe(parser.parse_args())


if __name__ == '__main__':
    main()
