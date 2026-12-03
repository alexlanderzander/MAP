#!/usr/bin/env python3
"""Recheck old Berlin entry-room holds with the measured-roof and P3D gates."""

import argparse
from collections import Counter
import fcntl
from pathlib import Path
from tempfile import TemporaryDirectory

from native_ground import NativeGround
from roof_probe import evaluators
from sweep import SUCCESS, read_json, require, sha_file
from sweep_roofs import run_tile, save_json
from sweep_successor_roofs import (
    DIRECTORY, ROOF_HOLD, audited_result, export_tile, report_progress,
)


CHECKPOINT_RANGE = [172, 358]
EXPECTED_ROOF_HOLDS = 1720
EXPECTED_PRIMARY_FLOORS = 2245
PRIMARY_RECEIPT = DIRECTORY.parent / 'cohorts' / 'berlin-172-358-all-171-tile-entry-room-audit.json'
RECIPE_FILES = (
    'sweep_older_roofs.py', 'sweep_successor_roofs.py', 'roof_overhead.py',
    'roof_probe.py', 'sweep_roofs.py', 'measure_roofs.py', '../sweep.py', '../expand.py',
    '../exact_collision_probe.py', '../export_audited_entry_rooms.py',
    '../../native_ground.py', '../../native_room_fit.py',
)


def bound_plan(args):
    progress_path = args.primary_audit / 'progress.json'
    plan_path = args.primary_audit / 'sweep-plan.json'
    city_plan_path = args.batch / 'batch-plan.json'
    proof = read_json(progress_path)
    plan = read_json(plan_path)
    city = read_json(city_plan_path)
    require(sha_file(progress_path) == sha_file(PRIMARY_RECEIPT)
            and proof['format'] == 'berlin-new-entry-room-sweep-progress-1' and proof['finished']
            and proof['checkpointRange'] == CHECKPOINT_RANGE
            and (plan['startAfterSealedTiles'], plan['endSealedTiles']) == (171, 358)
            and len(plan['newCheckpoints']) == 187
            and proof['candidateTiles'] == proof['tilesEvaluated'] == len(proof['tiles']) == 171
            and [row['tile'] for row in proof['tiles']] == plan['candidateTiles']
            and proof['planSha256'] == sha_file(plan_path) and proof['source'] == plan['source']
            and proof['source']['sourcePlanSha256'] == sha_file(city_plan_path)
            and proof['source']['terrainSha256'] == city['terrainWrpSha256'],
            'Wrong frozen primary cohort, geometry plan or terrain')

    for filename, expected in plan['algorithmSha256'].items():
        root = DIRECTORY.parent if filename in ('advance_entry_rooms.py', 'sweep.py', 'expand.py') else DIRECTORY.parent.parent
        require(sha_file(root / filename) == expected, f'Primary acceptance recipe changed: {filename}')

    groups = {}
    statuses = {}
    for tile, state_sha in plan['newCheckpoints'].items():
        require(sha_file(args.batch / tile / 'tile-state.json') == state_sha, f'Original tile checkpoint changed: {tile}')
    for row in proof['tiles']:
        tile = row['tile']
        receipt_path = args.primary_audit / tile / 'tile-result.json'
        receipt = read_json(receipt_path)
        state = read_json(args.batch / tile / 'tile-state.json')
        require(sha_file(receipt_path) == row['resultSha256']
                and receipt['tile'] == tile and receipt['sweepPlanSha256'] == proof['planSha256']
                and receipt['sourceGeometrySha256'] == state['sha256']['geometry.json']
                and len(receipt['buildings']) == row['candidateCount'], f'Bad original tile receipt: {tile}')
        for building in receipt['buildings']:
            uid = building['id']
            require(uid not in statuses and building['tile'] == tile
                    and building['sourceGeometrySha256'] == receipt['sourceGeometrySha256'],
                    f'Repeated or misplaced original ID: {uid}')
            statuses[uid] = building['result']
            if building['result'] == ROOF_HOLD:
                groups.setdefault(tile, []).append(building)
    counts = Counter(statuses.values())
    require(counts == proof['outcomes'] and counts[ROOF_HOLD] == EXPECTED_ROOF_HOLDS
            and counts[SUCCESS] == EXPECTED_PRIMARY_FLOORS, 'Original outcomes do not reconcile')

    order = sorted(groups, key=lambda tile: (-len(groups[tile]), tile))
    result = {'format': 'berlin-older-roofs-plan-1', 'checkpointRange': CHECKPOINT_RANGE,
              'primaryAuditSha256': sha_file(PRIMARY_RECEIPT), 'primaryAuditPlanSha256': proof['planSha256'],
              'terrainWrpSha256': city['terrainWrpSha256'], 'sourceGeometryPlanSha256': sha_file(city_plan_path),
              'writerSha256': sha_file(args.writer), 'algorithmSha256': dict((name, sha_file(DIRECTORY / name)) for name in RECIPE_FILES),
              'primaryEditableFloorIdsExcluded': EXPECTED_PRIMARY_FLOORS, 'priorSourceOnlyRoofIdsToReevaluate': [],
              'roofHolds': EXPECTED_ROOF_HOLDS, 'orderedTiles': order,
              'candidateIds': {tile: [row['id'] for row in groups[tile]] for tile in order}}
    return result, city['terrainBounds'], groups


def sweep(args):
    require(args.max_new_tiles > 0, 'Expected a positive limit on new tiles')
    plan, terrain_bounds, groups = bound_plan(args)
    args.output.mkdir(exist_ok=True)
    with (args.output / '.roof-audit.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        pin = args.output / 'plan.json'
        if pin.exists():
            require(read_json(pin) == plan, 'Output directory belongs to another cohort or recipe')
        else:
            save_json(pin, plan)
        pin_sha = sha_file(pin)
        if args.plan_only:
            print(f"Pinned {plan['roofHolds']} old roof candidates across {len(groups)} tiles at {pin_sha}")
            return
        require(sha_file(args.terrain) == plan['terrainWrpSha256'], 'Native terrain bytes changed')
        pending = []
        for tile in plan['orderedTiles']:
            if (args.output / tile).exists():
                audited_result(args, tile, pin_sha, groups[tile], verify_models=False)
            else:
                pending.append(tile)
        with NativeGround(args.terrain, terrain_bounds) as ground:
            fit, verify = evaluators()
            for tile in pending[:args.max_new_tiles]:
                with TemporaryDirectory(prefix='.unsealed-', dir=args.output) as stage:
                    staged = argparse.Namespace(batch=args.batch, cache=args.cache, output=Path(stage))
                    roof = run_tile(staged, tile, groups[tile], pin_sha, ground, fit, verify)
                    candidate = staged.output / tile
                    export_tile(args, candidate, roof)
                    candidate.rename(args.output / tile)
                print(f'Sealed older roof tile {tile}', flush=True)
        count = report_progress(args, plan, pin_sha, groups)
        print(f'{count} verified editable whole-floor P3Ds in {args.output}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('batch', 'cache', 'terrain', 'primary_audit', 'writer', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--max-new-tiles', type=int, default=6)
    parser.add_argument('--plan-only', action='store_true')
    sweep(parser.parse_args())
