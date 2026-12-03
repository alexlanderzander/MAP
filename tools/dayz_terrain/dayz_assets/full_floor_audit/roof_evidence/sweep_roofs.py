"""Resume the roof-plane and open-seam audit of frozen LoD2 ground-floor cases."""

import argparse
from collections import Counter, defaultdict
import fcntl
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from citygml import GML, buildings
from expand import digest, read_json, sha_file, write_json
from measure_roofs import measure
from native_ground import NativeGround
from roof_probe import evaluators


SUCCESS = 'expanded_full_ground_floor'


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def save_json(path, value):
    temp = path.with_suffix('.tmp')
    write_json(temp, value)
    temp.replace(path)


def original_records(args):
    baseline = read_json(args.baseline / 'progress.json')
    require(baseline['progress']['finished'], 'baseline ground-floor audit incomplete')
    groups = defaultdict(list)
    for tile, source in baseline['evidence'].items():
        path = args.baseline / tile / 'tile-result.json'
        require(sha_file(path) == source['resultSha256'], 'baseline outcome digest changed')
        for row in read_json(path)['buildings']:
            if row['result'] == 'surveyed_roof_evidence_incomplete':
                require(row['tile'] == tile, 'unexpected baseline source tile')
                groups[tile].append(row)
    count = sum(map(len, groups.values()))
    require(count == 348 == len({row['id'] for rows in groups.values() for row in rows}), 'unexpected frozen case count')
    return baseline, groups


def run_tile(args, tile, records, pin, terrain, fit, verify):
    source = args.batch / tile / 'geometry.json'
    source_sha = sha_file(source)
    archive = args.cache / f'{tile}.zip'
    archive_sha = sha_file(archive)
    original_tile = read_json(args.batch / tile / 'tile-state.json')
    require(source_sha == original_tile['sha256']['geometry.json'] and archive_sha == original_tile['tile']['sourceSha256'],
            'official tile bytes or frozen model changed')
    ids = {row['id'] for row in records}
    require(all(row['sourceGeometrySha256'] == source_sha for row in records), 'baseline model digest changed')
    document = read_json(source)
    selected = {row['cityGmlId']: row for row in document.pop('buildings') if row['cityGmlId'] in ids}
    measurements = {}
    for building in buildings(archive):
        city_id = building.get(GML + 'id')
        if city_id in selected:
            require(city_id not in measurements, 'official archive repeats a building identifier')
            measurements[city_id] = measure(selected[city_id], building)
    require(measurements.keys() == ids == selected.keys(), 'official roof evidence missing from verified archive')
    output, candidates = {}, []
    for row in records:
        city_id = row['id']
        original = selected[city_id]
        observed = {**row, **measurements[city_id], 'originalArchiveSha256': archive_sha}
        if observed['originalRoofGapM2'] > .05 or not observed['originalRoofWithinOneMillimetre']:
            output[city_id] = {**observed, 'result': 'original_raw_survey_gap_too_large'}
            continue
        status, evidence, candidate = fit(original, observed, terrain)
        output[city_id] = {**observed, **evidence, 'result': status}
        if candidate is not None:
            candidates.append(candidate)
    with TemporaryDirectory(prefix='.unsealed-', dir=args.output) as directory:
        stage = Path(directory) / tile
        stage.mkdir()
        model_path = stage / 'geometry.json'
        accepted = []
        if candidates:
            write_json(model_path, {**document, 'buildings': candidates})
            reopened = read_json(model_path)
            for candidate in reopened['buildings']:
                city_id = candidate['cityGmlId']
                row = output[city_id]
                try:
                    support = verify(row, candidate, selected[city_id], terrain)
                except ValueError as error:
                    output[city_id] = {**row, 'result': 'readback_rejection', 'rejectedCheck': str(error)}
                else:
                    output[city_id] = {**row, 'maxTerrainSupportErrorM': support}
                    accepted.append(candidate)
            if not accepted:
                model_path.unlink()
            elif len(accepted) != len(candidates):
                write_json(model_path, {**document, 'buildings': accepted})
        receipt = {'tile': tile, 'sweepPlanSha256': pin, 'frozenGeometrySha256': source_sha, 'sourceArchiveSha256': archive_sha,
                   'replacementSha256': sha_file(model_path) if accepted else None,
                   'buildings': [output[row['id']] for row in records]}
        write_json(stage / 'tile-result.json', receipt)
        stage.rename(args.output / tile)
    return receipt


def check_receipt(args, tile, pin, required):
    path = args.output / tile
    receipt = read_json(path / 'tile-result.json')
    require(receipt['tile'] == tile and receipt['sweepPlanSha256'] == pin, 'tile belongs to different roof audit')
    require([row['id'] for row in receipt['buildings']] == [row['id'] for row in required], 'roof audit membership changed')
    require(all(row['sourceGeometrySha256'] == receipt['frozenGeometrySha256'] for row in required), 'roof input digest changed')
    model = path / 'geometry.json'
    require((sha_file(model) if model.exists() else None) == receipt['replacementSha256'], 'roof replacement digest changed')
    return receipt


def summarize(args, baseline, plan, pin, complete):
    data = [row for result in complete for row in result['buildings']]
    counts = Counter(row['result'] for row in data)
    rows = [row for row in data if row['result'] == SUCCESS]
    by_district = Counter(row['district'] for row in rows)
    methods = Counter(row['exactRoofMethod'] for row in rows)
    checksums = {receipt['tile']: {'resultSha256': sha_file(args.output / receipt['tile'] / 'tile-result.json'),
                                    'frozenGeometrySha256': receipt['frozenGeometrySha256'],
                                    'sourceArchiveSha256': receipt['sourceArchiveSha256'],
                                    'replacementSha256': receipt['replacementSha256'],
                                    'buildingIds': [row['id'] for row in receipt['buildings'] if row['result'] == SUCCESS]}
                 for receipt in complete}
    proof = {'sweepPlanSha256': pin, 'source': baseline['source'], 'sourceFullFloorSweepSha256': plan['sourceFullFloorSweepSha256'],
             'verifiedNewGroundFloors': len(rows), 'caseCount': plan['caseCount'], 'casesChecked': len(data),
             'finished': len(data) == plan['caseCount'], 'tilesChecked': len(complete), 'tilesPlanned': len(plan['orderedTiles']),
             'outcomes': counts, 'methods': methods, 'verifiedByDistrict': by_district,
             'metrics': {'newLootSlots': sum(row['lootSlots'] for row in rows),
                         'maxUnroofedCeilingAreaM2': max((row['ceilingCollisionGapM2'] for row in rows), default=0),
                         'maxTerrainSupportErrorM': max((row['maxTerrainSupportErrorM'] for row in rows), default=0)},
             'evidence': checksums,
             'scope': 'Actual exact terrain, official roof planes and original model receipt. Native model build and client validation pending.'}
    save_json(args.output / 'progress.json', proof)
    return proof


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('batch', 'cache', 'terrain', 'baseline', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--max-new-tiles', type=int, default=348)
    args = parser.parse_args()
    require(args.max_new_tiles > 0, 'maximum new tiles must be positive')
    baseline, groups = original_records(args)
    geometry_plan = read_json(args.batch / 'batch-plan.json')
    require(sha_file(args.batch / 'batch-plan.json') == baseline['source']['sourcePlanSha256'], 'full source plan changed')
    require(sha_file(args.terrain) == geometry_plan['terrainWrpSha256'], 'native terrain changed')
    fit, verify = evaluators()
    root = Path(__file__).parent
    algorithm = {name: sha_file(root / name) for name in ('measure_roofs.py', 'roof_overhead.py', 'roof_probe.py', 'sweep_roofs.py')}
    algorithm.update({name: sha_file(root.parent / name) for name in ('expand.py', 'sweep.py', 'exact_collision_probe.py')})
    order = sorted(groups, key=lambda tile: (-len(groups[tile]), tile))
    plan = {'format': 1, 'source': baseline['source'], 'sourceFullFloorSweepSha256': sha_file(args.baseline / 'progress.json'),
            'terrainSha256': geometry_plan['terrainWrpSha256'], 'algorithm': algorithm, 'orderedTiles': order,
            'caseCount': sum(map(len, groups.values()))}
    args.output.mkdir(exist_ok=True)
    with (args.output / '.roof-audit.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        plan_path = args.output / 'plan.json'
        if plan_path.exists():
            require(read_json(plan_path) == plan, 'output is bound to another roof audit')
        else:
            save_json(plan_path, plan)
        pin = sha_file(plan_path)
        complete, pending = [], []
        for tile in order:
            if (args.output / tile).exists():
                complete.append(check_receipt(args, tile, pin, groups[tile]))
            else:
                pending.append(tile)
        summarize(args, baseline, plan, pin, complete)
        with NativeGround(args.terrain, geometry_plan['terrainBounds']) as terrain:
            for tile in pending[:args.max_new_tiles]:
                receipt = run_tile(args, tile, groups[tile], pin, terrain, fit, verify)
                complete.append(receipt)
                state = summarize(args, baseline, plan, pin, complete)
                print(f'{len(complete)}/{len(order)} {tile}; {state["verifiedNewGroundFloors"]}/{state["casesChecked"]} verified roofs', flush=True)
        state = summarize(args, baseline, plan, pin, complete)
        print(json.dumps({key: value for key, value in state.items() if key != 'evidence'}, indent=2), flush=True)


if __name__ == '__main__':
    main()
