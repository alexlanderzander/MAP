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
    groups, histogram, seen = {}, Counter(), set()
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
    return groups, histogram


def probe(args):
    groups, histogram = checked_holds(args.audit, args)
    selected = sorted(groups, key=lambda tile: (-len(groups[tile]), tile))[:SAMPLE_TILES]
    fit, verify = evaluators()
    inputs = {'sourceAuditSha256': sha_file(args.audit / 'progress.json'),
              'sourceGeometryPlanSha256': sha_file(args.batch / 'batch-plan.json'),
              'terrainWrpSha256': sha_file(args.terrain), 'editableWriterSha256': sha_file(args.writer),
              'algorithmSha256': {name: sha_file(Path(__file__).parent / name) for name in (
                  'probe_successor_collision_budget.py', 'roof_probe.py', 'roof_overhead.py', 'measure_roofs.py',
                  'sweep_roofs.py', '../expand.py', '../sweep.py', '../exact_collision_probe.py', '../../native_ground.py')},
              'candidateIds': {tile: [row['id'] for row in groups[tile]] for tile in selected}}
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
              'sourceNearCapHolds': sum(map(len, groups.values())), 'sampleSize': len(results), 'sampleTiles': tiles,
              'verifiedEditableFloors': len(accepted), 'outcomes': Counter(row['result'] for row in results),
              'rows': results, 'runtimeCoverageVerified': False}
    write_json(args.output / 'collision-budget-sample-proof.json', report)
    print(json.dumps({key: report[key] for key in ('sampleSize', 'verifiedEditableFloors', 'outcomes')}, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('batch', 'cache', 'terrain', 'audit', 'writer', 'output'):
        parser.add_argument(key, type=Path)
    probe(parser.parse_args())


if __name__ == '__main__':
    main()
