"""Verify the completed roof sweep and check every accepted source mesh with the existing MLOD reader."""

import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess

from expand import read_json, sha_file, write_json


SUCCESS = 'expanded_full_ground_floor'


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def prior_acceptance(path, merge):
    main = read_json(path)
    merged = read_json(merge)
    approved = {uid for tile in main['tiles'] for uid in tile['verifiedGroundFloorIDs']}
    for row in merged['rows']:
        if row['result'] == SUCCESS:
            require(row['id'] not in approved, 'original sweep and collision probe overlap')
            approved.add(row['id'])
    require(len(approved) == 734, 'original geometry proof has an unexpected accepted ID set')
    return main, approved


def verify(args):
    baseline, approved = prior_acceptance(args.prior, args.prior_collision)
    sweep = read_json(args.sweep / 'progress.json')
    plan_path = args.sweep / 'plan.json'
    plan = read_json(plan_path)
    require(sweep['finished'] and sweep['tilesPlanned'] == sweep['tilesChecked'], 'roof sweep is incomplete')
    require(sweep['source'] == baseline['source'] and sweep['sourceFullFloorSweepSha256'] == baseline['sealedProgressSha256'],
            'roof and original census source sets differ')
    require(sha_file(plan_path) == sweep['sweepPlanSha256'], 'roof plan digest changed')
    checked, new, model_invalid, audit, accepted_rows = set(), set(), set(), {}, []
    outcomes = Counter()
    for tile, source in sweep['evidence'].items():
        path = args.sweep / tile / 'tile-result.json'
        require(sha_file(path) == source['resultSha256'], 'sealed roof result digest changed')
        receipt = read_json(path)
        require(receipt['tile'] == tile and receipt['sweepPlanSha256'] == sweep['sweepPlanSha256'], 'wrong sealed roof receipt')
        rows = [row for row in receipt['buildings'] if row['result'] == SUCCESS]
        promoted = {row['id'] for row in rows}
        require(len(promoted) == len(rows) and not promoted & (new | approved), 'roof upgrade ID repeated')
        ids = {row['id'] for row in receipt['buildings']}
        require(len(ids) == len(receipt['buildings']) and not ids & checked, 'roof case IDs repeated')
        checked.update(ids)
        require(promoted == set(source['buildingIds']), 'replacement manifest ID mismatch')
        outcomes.update(row['result'] for row in receipt['buildings'])
        new.update(promoted)
        model_path = args.sweep / tile / 'geometry.json'
        require(bool(promoted) == model_path.exists(), 'inconsistent replacement file exists')
        if not promoted:
            continue
        require(sha_file(model_path) == source['replacementSha256'] == receipt['replacementSha256'], 'roof geometry digest changed')
        process = subprocess.run([args.mlod_reader, 'audit', model_path], text=True, capture_output=True, check=False)
        require(bool(process.stdout), process.stderr.strip() or 'MLOD source audit failed')
        result = json.loads(process.stdout)
        require(result['requested'] == len(promoted) and result['sourceGeometrySha256'] == source['replacementSha256'],
                'MLOD source audit target drift')
        failures = {row['cityGmlId'] for row in result['invalid']}
        require(failures <= promoted and result['valid'] + len(failures) == len(rows), 'MLOD source audit counts do not reconcile')
        model_invalid.update(failures)
        accepted_rows.extend(row for row in rows if row['id'] not in failures)
        audit[tile] = {**result, 'acceptedIds': sorted(promoted - failures)}
    require(len(checked) == sweep['casesChecked'] == 348, 'approved roof evidence set incomplete')
    require(outcomes == sweep['outcomes'], 'per-tile roof rejection counts do not reconcile')
    require(len(new) == sweep['verifiedNewGroundFloors'], 'verified roof geometry count does not reconcile')
    require(len(accepted_rows) == len(new) - len(model_invalid), 'MLOD-readback candidate count differs')
    usable = len(new) - len(model_invalid)
    original_eligible = baseline['acceptance']['eligibleFootprints']
    floor_count = baseline['acceptance']['baselineWholeFloors'] + len(approved) + usable
    district = Counter(row['district'] for row in accepted_rows)
    target = (9 * original_eligible + 9) // 10
    return {'format': 1, 'source': sweep['source'], 'sourceFullFloorSweepSha256': sweep['sourceFullFloorSweepSha256'],
            'roofPlanSha256': sweep['sweepPlanSha256'], 'roofProgressSha256': sha_file(args.sweep / 'progress.json'),
            'sourceMlodReaderSha256': sha_file(args.mlod_reader), 'algorithmSha256': plan['algorithm'],
            'originalWholeGroundFloors': baseline['acceptance']['baselineWholeFloors'],
            'eligibleFootprints': original_eligible, 'priorVerifiedReplacements': len(approved),
            'roofCasesAudited': len(checked), 'sourceGeometryApproved': len(new), 'nativeSourceAuditApproved': usable,
            'nativeSourceAuditRejectedIds': sorted(model_invalid), 'exactRoofMethods': sweep['methods'],
            'verifiedByDistrict': district, 'outcomes': outcomes,
            'potentialWholeGroundFloorsAfterCheckedReplacements': floor_count,
            'potentialFractionAfterCheckedReplacements': floor_count / original_eligible,
            'exactTarget90Percent': target, 'differenceFrom90Percent': floor_count - target,
            'lootSlots': sum(row['lootSlots'] for row in accepted_rows),
            'maxUnroofedCeilingAreaM2': max((row['ceilingCollisionGapM2'] for row in accepted_rows), default=0),
            'maxTerrainSupportErrorM': max((row['maxTerrainSupportErrorM'] for row in accepted_rows), default=0),
            'examples': sorted(accepted_rows, key=lambda row: (-row['roomAreaM2'], row['id']))[:3],
            'perTileMlodAudit': audit,
            'open': ['PBO and signed ODOL compilation', 'Windows DayZ runtime and traversal']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('sweep','prior','prior_collision','mlod_reader','output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    require(not args.output.exists(), 'proof destination already exists')
    proof = verify(args)
    write_json(args.output, proof)
    print(json.dumps({key: value for key, value in proof.items() if key not in ('examples', 'perTileMlodAudit')}, indent=2))


if __name__ == '__main__':
    main()
