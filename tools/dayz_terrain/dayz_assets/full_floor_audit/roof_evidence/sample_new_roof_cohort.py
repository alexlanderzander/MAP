#!/usr/bin/env python3
"""Replay measured overhead fitting on a bounded sample of a sealed successor sweep."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
from statistics import median
from subprocess import run

from expand import digest, read_json, sha_file, write_json
from native_ground import NativeGround
from roof_probe import evaluators
from sweep_roofs import SUCCESS, require, run_tile


SAMPLE_TILES = 8
REQUIRED_MISSING_ROOF_ROWS = 465


def frozen_rows(baseline, batch):
    report_path = baseline/'progress.json'
    plan_path = baseline/'sweep-plan.json'
    report, plan = read_json(report_path),read_json(plan_path)
    batch_path = batch/'batch-plan.json'
    require(report['format']=='berlin-new-entry-room-sweep-progress-1' and report['finished'] is True
            and report['checkpointRange']==[359,390] and report['tilesEvaluated']==len(report['tiles'])==32
            and report['planSha256']==sha_file(plan_path) and report['source']==plan['source']
            and report['source']['sourcePlanSha256']==sha_file(batch_path), 'Expected the original completed 359–390 sweep')
    directory = Path(__file__).parent
    asset = directory.parent.parent
    for stable, expected in plan['algorithmSha256'].items():
        at = directory.parent/stable if stable in ('advance_entry_rooms.py','sweep.py','expand.py') else asset/stable
        require(sha_file(at)==expected, f'Baseline evaluation logic changed: {stable}')
    rows = {}
    for tile in report['tiles']:
        name = tile['tile']
        require(name not in rows,'Duplicate input tile receipt')
        result_path = baseline/name/'tile-result.json'
        require(sha_file(result_path)==tile['resultSha256'] and sha_file(batch/name/'tile-state.json')==plan['newCheckpoints'][name],
                f'Frozen result or geometry checkpoint hash differs: {name}')
        result = read_json(result_path)
        require(result['tile']==name and result['sweepPlanSha256']==report['planSha256']
                and len(result['buildings'])==tile['candidateCount'], f'Bad source scope: {name}')
        rows[name] = [row for row in result['buildings'] if row['result']=='surveyed_roof_evidence_incomplete']
        require(all(row['tile']==name and row['sourceGeometrySha256']==result['sourceGeometrySha256'] for row in rows[name]),
                'A roof candidate belongs to another original geometry')
    count = sum(map(len,rows.values()))
    require(count==report['outcomes']['surveyed_roof_evidence_incomplete']==REQUIRED_MISSING_ROOF_ROWS
            ==len({row['id'] for group in rows.values() for row in group}), 'Roof cohort changed or contains duplicate IDs')
    return report,plan,read_json(batch_path),rows


def spatial_sample(by_tile):
    tiles = {name:group for name,group in by_tile.items() if len(group)>=2}
    district_counts = Counter(row['district'] for group in by_tile.values() for row in group)
    by_district = defaultdict(Counter)
    for name, group in tiles.items():
        for row in group:
            by_district[row['district']][name] += 1
    picked = {}
    for district in sorted(by_district, key=lambda value:(district_counts[value],value)):
        name = min((name for name in by_district[district] if name not in picked),
                   key=lambda value:(-by_district[district][value],value))
        picked[name] = district

    def position(name):
        return tuple(map(int,name.split('_')[-2:]))

    def nearness(name):
        x,y = position(name)
        return min((x-a)**2+(y-b)**2 for a,b in map(position,picked))

    while len(picked)<SAMPLE_TILES:
        name = min(tiles.keys()-picked.keys(),key=lambda value:(-nearness(value),-len(tiles[value]),value))
        picked[name] = None
    result = {}
    for name,district in sorted(picked.items()):
        candidates = sorted(tiles[name],key=lambda row:(row['roomAreaM2'],row['id']))
        first = [row for row in candidates if row['district']==district] or candidates
        a = min(first,key=lambda row:digest(row['id'].encode()))
        mid = median(row['roomAreaM2'] for row in candidates)
        opposite = [row for row in candidates if (row['roomAreaM2']>mid)!=(a['roomAreaM2']>mid)]
        b = min(opposite or [row for row in candidates if row!=a],key=lambda row:digest(row['id'].encode()))
        result[name] = [a,b]
    require({row['district'] for rows in result.values() for row in rows}==district_counts.keys(),
            'At least one sample building per observed district is required')
    return result


def evidence_class(row):
    if row['originalRoofGapM2']>.05 or not row['originalRoofWithinOneMillimetre']:
        return 'original_survey_missing_larger_projection'
    if row['class']=='filteredPositiveMeshFaces':
        return 'original_fitter_dropped_positive_mesh_fragments'
    if row['originalRoofGapM2']>0.00000001:
        return 'original_survey_has_only_submillimetre_seams'
    return 'original_roof_complete_but_frozen_mesh_has_numerical_seams'


def native_audit(binary, file, rows, out):
    audited = run([binary,'audit',file],capture_output=True,text=True)
    require(audited.stdout.strip(), f'No editable model readback from {file}: {audited.stderr.strip()}')
    observed = json.loads(audited.stdout)
    require(observed['requested']==len(rows),'Rust did not report all reconstructed models')
    invalid = {row['cityGmlId']:row for row in observed['invalid']+observed['repaired']}
    require(observed['valid']==len(rows)-len(observed['invalid']) and audited.returncode==int(bool(observed['invalid'])),
            f'Unexpected editable model reader status: {audited.stderr}')
    write_json(out,observed)
    for row in rows:
        row['rustEditableReadbackPassedWithoutRepairs'] = row['id'] not in invalid
        if row['id'] in invalid:
            row['rustRejectedOrRepaired'] = invalid[row['id']]
    return observed


def audit(args):
    current_proof = args.baseline/'progress.json'
    baseline_sha = sha_file(current_proof)
    report,plan,batch,by_tile = frozen_rows(args.baseline,args.batch)
    require(sha_file(args.terrain)==batch['terrainWrpSha256']==report['source']['terrainSha256'],
            'The exact native terrace heights changed')
    sample = spatial_sample(by_tile)
    fixed_scope = {'entryRoomSweepSha256':baseline_sha,'entryRoomSweepPlanSha256':report['planSha256'],
                   'geometryPlanSha256':report['source']['sourcePlanSha256'],'terrainSha256':batch['terrainWrpSha256'],
                   'auditedRoofProjectionSha256':sha_file(Path(__file__).parent/'roof_overhead.py'),
                   'auditedRoofEvaluatorSha256':sha_file(Path(__file__).parent/'roof_probe.py'),
                   'nativeReaderSha256':sha_file(args.reader),'scriptSha256':sha_file(Path(__file__)),
                   'sampleIds':{name:[row['id'] for row in rows] for name,rows in sample.items()}}
    pin = digest(json.dumps(fixed_scope,sort_keys=True,separators=(',',':')).encode())
    args.output.mkdir(exist_ok=False)
    fit, verify = evaluators()
    covered = []
    receipts = {}
    with NativeGround(args.terrain,batch['terrainBounds']) as ground:
        for tile,rows in sample.items():
            observed = run_tile(args,tile,rows,pin,ground,fit,verify)
            material = args.output/tile
            report_rows = observed['buildings']
            accepted = [row for row in report_rows if row['result']==SUCCESS]
            compiled_proof = None
            if accepted:
                file = material/'geometry.json'
                require(sha_file(file)==observed['replacementSha256'],'Replacement source differs from independent verification')
                report_path = material/'rust-editable-readback.json'
                native_audit(args.reader,file,accepted,report_path)
                compiled_proof = sha_file(report_path)
            for row in report_rows:
                row['evidenceClass'] = evidence_class(row)
            covered.extend(report_rows)
            receipts[tile] = {'observedCityGmlArchiveSha256':observed['sourceArchiveSha256'],
                             'tileOutcomeSha256':sha_file(material/'tile-result.json'),
                             'replacementGeometrySha256':observed['replacementSha256'],
                             'rustEditableReadbackSha256':compiled_proof}
            print(tile, '; '.join(f'{row["id"]} {row["result"]}' for row in report_rows), flush=True)
    require(sha_file(current_proof)==baseline_sha,'The exact source sweep changed during review')
    successes = [row for row in covered if row.get('rustEditableReadbackPassedWithoutRepairs')]
    final = {'format':'berlin-new-roof-measured-plane-sample-1','scope':fixed_scope,'sampleScopeSha256':pin,
             'sourceIncompleteRows':REQUIRED_MISSING_ROOF_ROWS,'sourceDistrictCounts':Counter(row['district'] for rs in by_tile.values() for row in rs),
             'examinedDistinctDistricts':sorted({row['district'] for row in covered}),'examinedTiles':len(sample),'examinedRows':len(covered),
             'outcomes':Counter(row['result'] for row in covered),'evidenceClasses':Counter(row['evidenceClass'] for row in covered),
             'wholeFloorsPassedIndependentSourceAndRustReadback':len(successes),
             'sourceOnlyAcceptedIds':sorted(row['id'] for row in successes),'tileEvidence':receipts,'rows':covered,
             'maxAcceptedOpenCeilingM2':max((row['ceilingCollisionGapM2'] for row in successes),default=0.),
             'maxAcceptedCollisionOutsideMeasuredPlanesM2':max((row['ceilingCollisionOutsideSurveyM2'] for row in successes),default=0.),
             'maxAcceptedNativeFloorGrade':max((row['maxRoadwayGrade'] for row in successes),default=0.),
             'exactInputAndDoorsPreserved':True,'compiledModelOrGameRun':False,'populationRateInferred':False}
    write_json(args.output/'roof-plane-sample-proof.json',final)
    print(json.dumps({key:final[key] for key in ('examinedRows','outcomes','evidenceClasses','wholeFloorsPassedIndependentSourceAndRustReadback')},indent=2))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('batch','cache','terrain','baseline','reader','output'):
        parser.add_argument(name,type=Path)
    audit(parser.parse_args())


if __name__=='__main__':
    main()
