#!/usr/bin/env python3
"""Carry a sealed ground-floor accounting report forward after editable export."""

import argparse
from collections import Counter
from pathlib import Path

from export_audited_entry_rooms import checked_export, checked_geometry
from sweep import SUCCESS, read_json, require, sha_file, write_json


def room_counts(eligible, baseline, accepted):
    total = baseline + accepted
    require(0 <= baseline <= total <= eligible, 'More whole floors than eligible footprints')
    return {'eligibleFootprints': eligible, 'baselineWholeFloorCandidates': baseline,
            'verifiedReplacementSources': accepted, 'wholeFloorCandidatesAfterSourceReplacements': total,
            'sourceWholeFloorCandidateFraction': round(total / eligible, 6) if eligible else None,
            'shortOf90PercentOnThisSourceScope': max(0, (9 * eligible + 9) // 10 - total)}


def carry_forward(previous_path, district_path, audit, exports):
    previous, districts = read_json(previous_path), read_json(district_path)
    progress_path, plan_path = audit / 'progress.json', audit / 'sweep-plan.json'
    export_path = exports / 'proof.json'
    progress, plan, exported = map(read_json, (progress_path, plan_path, export_path))
    plan_hash = sha_file(plan_path)
    old_count, new_count = [item['scope']['completedTiles'] for item in (previous, districts)]
    previous_cohorts = previous.get('cohorts')
    require(isinstance(previous_cohorts, list) and previous_cohorts
            and previous_cohorts[-1]['checkpointRange'][1] == old_count
            and sum(row['verifiedEditableModels'] for row in previous_cohorts) == previous['verifiedReplacementSources'],
            'Expected the earlier coverage report and its editable cohort receipts')
    require(progress['finished'] is True and progress['planSha256'] == plan_hash
            and progress['checkpointRange'] == [old_count + 1, new_count]
            and previous['scope']['catalogSha256'] == districts['scope']['catalogSha256']
            and (plan['startAfterSealedTiles'], plan['endSealedTiles']) == (old_count, new_count)
            and plan['source'] == progress['source']
            and plan['source']['priorDistrictProofSha256'] == previous['districtReportSha256']
            and plan['source']['sourcePlanSha256'] == districts['geometryPlanSha256']
            and plan['source']['districtBoundarySha256'] == districts['districtBoundariesSha256']
            and plan['source']['terrainSha256'] == districts['terrainWrpSha256'],
            'Original district proof, successor audit, and new district scope do not agree')
    require(exported['progressSha256'] == sha_file(progress_path) and exported['sourcePlanSha256'] == plan_hash,
            'Editable models were built from a different report')
    rows = progress['tiles']
    require([row['tile'] for row in rows] == plan['candidateTiles']
            and len(rows) == progress['tilesEvaluated'] == progress['candidateTiles'] == len(set(plan['candidateTiles'])),
            'Some planned tiles were omitted or duplicated')
    export_by_tile = {entry['tile']: entry for entry in exported['entries']}
    require(len(export_by_tile) == len(exported['entries'])
            and export_by_tile.keys() == {row['tile'] for row in rows if row['verifiedModels']},
            'Editable report must retain every tile with verified source geometry')
    counts = Counter()
    accepted = set()
    for row in rows:
        tile = row['tile']
        geometry, identities = checked_geometry(audit, row, plan_hash)
        if geometry is None:
            continue
        entry = export_by_tile[tile]
        if not entry['exported']:
            require('error' in entry, f'Editable export skipped without cause: {tile}')
            continue
        require(entry['verifiedSourceModels'] == entry['exported'] == len(identities)
                and entry['sourceGeometrySha256'] == sha_file(geometry)
                and entry['manifestSha256'] == checked_export(exports / tile, geometry, identities, tile),
                f'Editable model files differ from their report: {tile}')
        for model in read_json(audit / tile / 'tile-result.json')['buildings']:
            if model['result'] == SUCCESS:
                require(model['id'] not in accepted, f'Duplicate building identity: {model["id"]}')
                accepted.add(model['id'])
                counts[model['district']] += 1
    require(len(accepted) == exported['editableFloorModels']
            and sum(row['verifiedModels'] for row in rows) == exported['verifiedSourceModels']
            == progress['fullFloorsVerifiedSourceOnly'], 'Editable and verified source counts disagree')
    prior = {row['id']: row for row in previous['districts']}
    require(prior.keys() == {row['id'] for row in districts['districts']} and counts.keys() <= prior.keys()
            and sum(row['verifiedReplacementSources'] for row in prior.values()) == previous['verifiedReplacementSources'],
            'District IDs or earlier counts changed')
    results = []
    for row in districts['districts']:
        key = row['id']
        baseline = row['interiors'].get('ground_floor', 0)
        require(row['name'] == prior[key]['name'] and row['eligibleFootprints'] >= prior[key]['eligibleFootprints']
                and baseline >= prior[key]['baselineWholeFloorCandidates'], f'District prefix changed: {key}')
        results.append({'id': key, 'name': row['name'], **room_counts(
            row['eligibleFootprints'], baseline, prior[key]['verifiedReplacementSources'] + counts[key])})
    totals = room_counts(*(sum(row[field] for row in results) for field in
                          ('eligibleFootprints', 'baselineWholeFloorCandidates', 'verifiedReplacementSources')))
    totals['existingWholeFloorCandidates'] = totals.pop('baselineWholeFloorCandidates')
    return {'format': f'berlin-{new_count}-tile-verified-source-floor-coverage-1', 'scope': districts['scope'],
            'districtReportSha256': sha_file(district_path), 'priorCoverageSha256': sha_file(previous_path),
            'cohorts': previous_cohorts + [{'checkpointRange': progress['checkpointRange'], 'candidateTiles': len(rows),
                'sourceAuditSha256': sha_file(progress_path), 'editableExportProofSha256': sha_file(export_path),
                'verifiedEditableModels': len(accepted)}], 'districts': results, **totals, 'runtimeCoverageVerified': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('previous', 'districts', 'audit', 'exports', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        require(not args.output.exists() and not args.output.is_symlink(), 'Choose a new accounting output path')
        write_json(args.output, carry_forward(args.previous, args.districts, args.audit, args.exports))
    except (OSError, KeyError, ValueError, TypeError) as error:
        parser.exit(1, f'Record verified Berlin floor progress: {error}\n')


if __name__ == '__main__':
    main()
