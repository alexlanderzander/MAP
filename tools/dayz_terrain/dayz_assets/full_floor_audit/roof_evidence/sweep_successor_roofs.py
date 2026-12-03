#!/usr/bin/env python3
"""Resume all 854 measured-roof holds from the sealed 359–419 floor audits."""

import argparse
from collections import Counter
import fcntl
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from export_audited_entry_rooms import checked_export
from native_ground import NativeGround
from roof_probe import evaluators
from sweep import SUCCESS, digest, read_json, require, sha_file, write_json
from sweep_roofs import check_receipt, run_tile, save_json


ROOF_HOLD = 'surveyed_roof_evidence_incomplete'
COLLISION_HOLD = 'collision_component_budget'
DIRECTORY = Path(__file__).parent


def sealed_candidates(audit, args, expected_range, expected_holds):
    report_path, plan_path = audit / 'progress.json', audit / 'sweep-plan.json'
    report, plan = read_json(report_path), read_json(plan_path)
    expected_tiles = expected_range[1] - expected_range[0] + 1
    require(report['format'] == 'berlin-new-entry-room-sweep-progress-1' and report['finished'] is True
            and report['checkpointRange'] == expected_range and report['tilesEvaluated'] == expected_tiles
            == len(report['tiles']) == len(plan['newCheckpoints'])
            and report['planSha256'] == sha_file(plan_path) and report['source'] == plan['source']
            and report['source']['sourcePlanSha256'] == sha_file(args.batch / 'batch-plan.json')
            and [row['tile'] for row in report['tiles']] == plan['candidateTiles'], 'Wrong sealed primary entry-room audit')
    for filename, expected in plan['algorithmSha256'].items():
        local = DIRECTORY.parent if filename in ('advance_entry_rooms.py', 'sweep.py', 'expand.py') else DIRECTORY.parent.parent
        require(sha_file(local / filename) == expected, f'Primary acceptance recipe changed: {filename}')
    groups, statuses, tiles = {}, {}, set()
    for row in report['tiles']:
        tile = row['tile']
        require(tile not in tiles, f'Repeated primary tile: {tile}')
        tiles.add(tile)
        receipt_path = audit / tile / 'tile-result.json'
        state_path = args.batch / tile / 'tile-state.json'
        require(sha_file(receipt_path) == row['resultSha256'] and sha_file(state_path) == plan['newCheckpoints'][tile],
                f'Primary result or original source checkpoint changed: {tile}')
        receipt = read_json(receipt_path)
        require(receipt['tile'] == tile and receipt['sweepPlanSha256'] == report['planSha256']
                and receipt['sourceGeometrySha256'] == read_json(state_path)['sha256']['geometry.json']
                and len(receipt['buildings']) == row['candidateCount'], f'Bad primary tile result: {tile}')
        for model in receipt['buildings']:
            uid = model['id']
            require(uid not in statuses and model['tile'] == tile and model['sourceGeometrySha256'] == receipt['sourceGeometrySha256'],
                    f'Primary identity duplicated or attached to the wrong source: {uid}')
            statuses[uid] = model['result']
            if model['result'] == ROOF_HOLD:
                groups.setdefault(tile, []).append(model)
    counts = Counter(statuses.values())
    require(counts == report['outcomes'] and counts[ROOF_HOLD] == expected_holds and counts[SUCCESS] == report['fullFloorsVerifiedSourceOnly'],
            'Primary audit outcome totals no longer reconcile')
    return report, groups, statuses


def prior_roof_sample(args, report, groups):
    prior = read_json(args.pilot_proof)
    scope = prior['scope']
    require(prior['format'] == 'berlin-new-roof-measured-plane-sample-1'
            and prior['sampleScopeSha256'] == digest(json.dumps(scope, sort_keys=True, separators=(',', ':')).encode())
            and scope['entryRoomSweepSha256'] == sha_file(args.first_audit / 'progress.json')
            and scope['entryRoomSweepPlanSha256'] == report['planSha256']
            and scope['geometryPlanSha256'] == report['source']['sourcePlanSha256']
            and scope['terrainSha256'] == report['source']['terrainSha256']
            and scope['auditedRoofProjectionSha256'] == sha_file(DIRECTORY / 'roof_overhead.py')
            and scope['auditedRoofEvaluatorSha256'] == sha_file(DIRECTORY / 'roof_probe.py'), 'Prior roof sample has different source or gates')
    selected = {uid for ids in scope['sampleIds'].values() for uid in ids}
    accepted = {row['id'] for row in prior['rows'] if row.get('rustEditableReadbackPassedWithoutRepairs') is True}
    require(all(set(ids) <= {row['id'] for row in groups[tile]} for tile, ids in scope['sampleIds'].items())
            and {row['id'] for row in prior['rows']} == selected and len(selected) == prior['examinedRows'] == 16
            and accepted == set(prior['sourceOnlyAcceptedIds']) and accepted <= selected
            and len(accepted) == prior['wholeFloorsPassedIndependentSourceAndRustReadback'] == 12,
            'Prior source-only sample differs from frozen roof IDs')
    return sorted(accepted)


def bound_plan(args):
    batch = read_json(args.batch / 'batch-plan.json')
    first, first_groups, first_status = sealed_candidates(args.first_audit, args, [359, 390], 465)
    second, second_groups, second_status = sealed_candidates(args.second_audit, args, [391, 419], 389)
    require(not first_status.keys() & second_status.keys()
            and not {row['tile'] for row in first['tiles']} & {row['tile'] for row in second['tiles']}
            and batch['terrainWrpSha256'] == first['source']['terrainSha256'] == second['source']['terrainSha256'],
            'Successor audits overlap or derive from different terrain')
    groups = first_groups | second_groups
    order = sorted(groups, key=lambda tile: (-len(groups[tile]), tile))
    statuses = first_status | second_status
    collision = read_json(args.collision_proof)
    separate = collision['completeNearCapCoverage']
    collision_ids = set(separate['acceptedIds'])
    require(collision['inputs']['sourceAuditSha256'] == sha_file(args.second_audit / 'progress.json')
            and separate['disjointFromPrimaryEditableCohort'] is True and separate['checked'] == 56
            and len(collision_ids) == separate['editableFloors'] == 41
            and all(statuses[uid] == COLLISION_HOLD for uid in collision_ids), 'Prior near-cap approvals differ from frozen collision IDs')
    recipes = ('roof_overhead.py', 'roof_probe.py', 'sweep_roofs.py', 'measure_roofs.py',
               '../sweep.py', '../expand.py', '../exact_collision_probe.py', '../export_audited_entry_rooms.py',
               '../../native_ground.py', '../../native_room_fit.py', 'sweep_successor_roofs.py')
    plan = {'format': 'berlin-successor-roof-cohort-plan-1', 'checkpointRange': [359, 419],
            'primaryAuditSha256': [sha_file(audit / 'progress.json') for audit in (args.first_audit, args.second_audit)],
            'sourceGeometryPlanSha256': sha_file(args.batch / 'batch-plan.json'), 'terrainWrpSha256': batch['terrainWrpSha256'],
            'priorRoofSampleSha256': sha_file(args.pilot_proof), 'priorNearCapProofSha256': sha_file(args.collision_proof),
            'priorSourceOnlyRoofIdsToReevaluate': prior_roof_sample(args, first, first_groups),
            'primaryEditableFloorIdsExcluded': sum(result == SUCCESS for result in statuses.values()),
            'ordinaryCollisionHoldIdsExcluded': sum(result == COLLISION_HOLD for result in statuses.values()),
            'separatelyExportedNearCapIdsExcluded': len(collision_ids), 'writerSha256': sha_file(args.writer),
            'algorithmSha256': {name: sha_file(DIRECTORY / name) for name in recipes},
            'roofHoldsByRange': {'359–390': 465, '391–419': 389}, 'roofHolds': sum(map(len, groups.values())),
            'orderedTiles': order, 'candidateIds': {tile: [row['id'] for row in groups[tile]] for tile in order}}
    require(plan['roofHolds'] == 854 and plan['primaryEditableFloorIdsExcluded'] == 1301
            and plan['ordinaryCollisionHoldIdsExcluded'] == 509, 'Combined category totals do not reconcile')
    return plan, batch['terrainBounds'], groups


def export_tile(args, path, roof):
    geometry = path / 'geometry.json'
    ids = {row['id'] for row in roof['buildings'] if row['result'] == SUCCESS}
    entry = {'sourceGeometrySha256': roof['replacementSha256'], 'verifiedSourceModels': len(ids),
             'editableModels': 0, 'editableIds': [], 'manifestSha256': None, 'mlodAuditSha256': None}
    if ids:
        models = read_json(geometry)['buildings']
        identities = {row['cityGmlId']: (row['name'], row['nativeModelPath']) for row in models}
        require(len(models) == len(identities) == len(ids) and identities.keys() == ids, 'Verified roof geometry identity drift')
        audit = subprocess.run([args.writer, 'audit', geometry], capture_output=True, text=True)
        require(bool(audit.stdout.strip()), audit.stderr.strip() or 'No Rust audit returned for verified source geometry')
        observed = json.loads(audit.stdout)
        rejected = {row['cityGmlId'] for row in observed['invalid'] + observed['repaired']}
        require(observed['sourceGeometrySha256'] == roof['replacementSha256'] and observed['requested'] == len(ids)
                and observed['valid'] == len(ids) - len(observed['invalid']) and rejected <= ids
                and audit.returncode == int(bool(observed['invalid'])), 'Rust source audit differs from the accepted input')
        audit_path = path / 'mlod-audit.json'
        write_json(audit_path, observed)
        entry['mlodAuditSha256'] = sha_file(audit_path)
        exact = {uid: identity for uid, identity in identities.items() if uid not in rejected}
        if exact:
            target = path / 'editable'
            log = path / 'export.log'
            selected = sorted(identity[0] for identity in exact.values()) if rejected else []
            with log.open('wb') as stream:
                result = subprocess.run([args.writer, 'export', geometry, target, *selected], stdout=stream, stderr=subprocess.STDOUT)
            if result.returncode == 0:
                entry.update(editableModels=len(exact), editableIds=sorted(exact),
                             manifestSha256=checked_export(target, geometry, exact, roof['tile']))
            else:
                entry.update(exportExitCode=result.returncode, exportLogSha256=sha_file(log))
    write_json(path / 'editable-result.json', entry)


def audited_result(args, tile, plan_hash, candidates, verify_models):
    folder = args.output / tile
    receipt = check_receipt(args, tile, plan_hash, candidates)
    export = read_json(folder / 'editable-result.json')
    count = sum(row['result'] == SUCCESS for row in receipt['buildings'])
    require(export['sourceGeometrySha256'] == receipt['replacementSha256'] and export['verifiedSourceModels'] == count,
            f'Roof and editable-receipt counts differ: {tile}')
    exportable = {row['id'] for row in receipt['buildings'] if row['result'] == SUCCESS}
    if count:
        audit_path = folder / 'mlod-audit.json'
        require(sha_file(audit_path) == export['mlodAuditSha256'], f'Rust audit changed: {tile}')
        audit = read_json(audit_path)
        exportable.difference_update(row['cityGmlId'] for row in audit['invalid'] + audit['repaired'])
    ids = set(export['editableIds'])
    require(len(ids) == len(export['editableIds']) == export['editableModels'], f'Editable model ID count changed: {tile}')
    if ids:
        target = folder / 'editable'
        geometry = folder / 'geometry.json'
        require(ids == exportable and sha_file(target / 'manifest.json') == export['manifestSha256'], f'Editable manifest changed: {tile}')
        if verify_models:
            models = read_json(geometry)['buildings']
            identities = {model['cityGmlId']: (model['name'], model['nativeModelPath']) for model in models if model['cityGmlId'] in ids}
            require(export['manifestSha256'] == checked_export(target, geometry, identities, tile), f'Editable model changed: {tile}')
    elif exportable:
        require(export['exportExitCode'] != 0 and sha_file(folder / 'export.log') == export['exportLogSha256'],
                f'Editable export skipped without a retained error: {tile}')
    return receipt, export


def report_progress(args, plan, plan_hash, groups):
    tiles = [tile for tile in plan['orderedTiles'] if (args.output / tile).exists()]
    finished = len(tiles) == len(plan['orderedTiles'])
    outcomes, evidence, valid = Counter(), {}, set()
    for tile in tiles:
        receipt, export = audited_result(args, tile, plan_hash, groups[tile], verify_models=finished)
        folder = args.output / tile
        outcomes.update(row['result'] for row in receipt['buildings'])
        valid.update(export['editableIds'])
        evidence[tile] = {'roofReceiptSha256': sha_file(folder / 'tile-result.json'),
                          'editableReceiptSha256': sha_file(folder / 'editable-result.json'), **export}
    require(len(valid) == sum(row['editableModels'] for row in evidence.values()), 'Roof editable IDs were credited twice')
    prior = set(plan['priorSourceOnlyRoofIdsToReevaluate'])
    save_json(args.output / 'progress.json', {'format': 'berlin-successor-roof-cohort-progress-1', 'planSha256': plan_hash,
              'checkpointRange': plan['checkpointRange'], 'totalRoofHolds': plan['roofHolds'], 'checkedRoofHolds': sum(outcomes.values()),
              'outcomes': outcomes, 'verifiedEditableFloors': len(valid), 'verifiedEditableIds': sorted(valid),
              'formerlySourceOnlyIdsNowExported': sorted(prior & valid), 'remainingPreviouslySourceOnlyIds': sorted(prior - valid),
              'finished': finished, 'allEditableModelBytesReopened': finished, 'tiles': evidence, 'runtimeCoverageVerified': False})
    return len(valid)


def run(args):
    require(args.max_new_tiles > 0, 'Expected a positive number of new tiles')
    plan, terrain_bounds, groups = bound_plan(args)
    args.output.mkdir(exist_ok=True)
    with (args.output / '.roof-audit.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        plan_path = args.output / 'plan.json'
        if plan_path.exists():
            require(read_json(plan_path) == plan, 'Output directory belongs to another roof cohort or recipe')
        else:
            save_json(plan_path, plan)
        plan_hash = sha_file(plan_path)
        if args.plan_only:
            print(f"Pinned {plan['roofHolds']} holds over {len(groups)} tiles at {plan_hash}; source-only selection")
            return
        require(sha_file(args.terrain) == plan['terrainWrpSha256'], 'Native terrain bytes changed')
        pending = [tile for tile in plan['orderedTiles'] if not (args.output / tile).exists()]
        for tile in plan['orderedTiles']:
            if (args.output / tile).exists():
                audited_result(args, tile, plan_hash, groups[tile], verify_models=False)
        with NativeGround(args.terrain, terrain_bounds) as ground:
            fit, verify = evaluators()
            for tile in pending[:args.max_new_tiles]:
                with TemporaryDirectory(prefix='.unsealed-', dir=args.output) as stage:
                    stage_args = argparse.Namespace(batch=args.batch, cache=args.cache, output=Path(stage))
                    roof = run_tile(stage_args, tile, groups[tile], plan_hash, ground, fit, verify)
                    candidate = stage_args.output / tile
                    export_tile(args, candidate, roof)
                    candidate.rename(args.output / tile)
                print(f'Sealed {tile}', flush=True)
        count = report_progress(args, plan, plan_hash, groups)
        print(f'{count} verified editable whole-floor P3Ds in {args.output}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('batch', 'cache', 'terrain', 'first_audit', 'second_audit', 'writer', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--pilot-proof', type=Path, default=DIRECTORY / 'roof-359-390-sample-proof.json')
    parser.add_argument('--collision-proof', type=Path, default=DIRECTORY / 'collision-391-419-near-cap-complete-proof.json')
    parser.add_argument('--max-new-tiles', type=int, default=6)
    parser.add_argument('--plan-only', action='store_true', help='Seal only the exact candidate IDs; skip archive, terrain and model reads')
    args = parser.parse_args()
    try:
        run(args)
    except (OSError, KeyError, ValueError, TypeError) as error:
        parser.exit(1, f'Sweep remaining measured Berlin roofs: {error}\n')


if __name__ == '__main__':
    main()
