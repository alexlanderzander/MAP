"""Resume whole-floor verification from frozen per-tile geodata in an isolated output."""

import argparse
from collections import Counter, defaultdict
import fcntl
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import shapely
from shapely import affinity
from shapely.geometry import Point, Polygon, shape

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import city_interiors
import native_ground
import native_room_fit
from expand import digest, fit, read_json, sha_file, write_json


SUCCESS = 'expanded_full_ground_floor'
DISTRICTS = ('01', '02', '03', '04', '05', '06', '07', '08', '09', '10', '11', '12')


def require(condition, label):
    if not condition:
        raise ValueError(label)


def verify_pair(record, candidate, original, ground):
    for key in ('originUtm', 'dayzXYZ', 'footprintUtm', 'nativeModelPath', 'className', 'collisionTop'):
        require(candidate[key] == original[key], f'surveyed_{key}_changed')
    require(candidate['interior']['entrance'] == original['interior']['entrance'], 'existing_entrance_changed')
    measured = [mesh for mesh in original['visualSurfaces'] if mesh.get('kind') not in (None, 'interior_wall')]
    require(candidate['visualSurfaces'][:len(measured)] == measured, 'surveyed_face_mesh_changed')
    require(digest(json.dumps(measured).encode()) == record['surveyedMeshSha256'], 'surveyed_face_digest')
    require(candidate['interior']['mode'] == 'ground_floor' and original['interior']['mode'] == 'entry_room', 'mode')
    start_pairs = list(zip(original['collisionComponents'], original['collisionLimits'], strict=True))
    final_pairs = list(zip(candidate['collisionComponents'], candidate['collisionLimits'], strict=True))
    require(len(final_pairs) <= 160, 'collision_budget')
    for ring, (lower, upper) in final_pairs:
        polygon = Polygon(ring)
        require(polygon.is_valid and polygon.exterior.is_ccw and lower < upper, 'invalid_collision_prism')
    lintel = [(ring, limits) for ring, limits in final_pairs if limits[0] > 0 and limits[1] == original['collisionTop']]
    require(len(lintel) == record['retainedLintelComponents'] and all(ref in start_pairs for ref in lintel), 'lintel_changed')
    require(digest(json.dumps(lintel).encode()) == record['retainedLintelSha256'], 'lintel_digest')

    east, north, base = candidate['originUtm']
    local = affinity.translate(shape(candidate['footprintUtm']), xoff=-east, yoff=-north)
    room = local.buffer(-city_interiors.WALL_THICKNESS, join_style=2)
    core = room.buffer(-.45).buffer(.00008)
    road = candidate['roadway']
    vertices = road['vertices']
    require(max(city_interiors.terrain_grade(*(vertices[i] for i in ring)) for ring in road['faces']) <= city_interiors.MAX_GRADE,
            'native_roadway_grade')
    support_error = max(abs(y - max(.06, ground.height(east + x, north + z) - base + .06)) for x, z, y in vertices)
    require(support_error <= .00019, 'native_roadway_support')
    ceiling_height = record['ceilingBottomM']
    top = original['collisionTop']
    slabs = [Polygon(ring) for ring, (lower, upper) in final_pairs if lower == ceiling_height and upper < top]
    require(shapely.union_all(slabs).buffer(.00016).covers(room), 'collision_ceiling_coverage')
    require(record['surveyedRoofMarginM'] >= .0002 and record['floorToCeilingM'] >= 2.58, 'roof_headroom')
    slots = candidate['interior']['lootSlots']
    require(len(slots) == record['lootSlots'] > 0, 'loot_count')
    de, dh, dn = candidate['dayzXYZ']
    for slot in slots:
        x, z, y = slot['localXYZ']
        expected = max(.06, ground.height(east + x, north + z) - base + .06) + .05
        require(core.covers(Point(x, z)) and abs(y - expected) <= .00019, 'loot_native_floor_support')
        require(slot['dayzXYZ'] == [round(de + x, 4), round(dh + y, 4), round(dn + z, 4)], 'loot_world_coordinates')
    return support_error


def validate_receipt(folder, plan_sha, rows):
    state = read_json(folder / 'tile-result.json')
    require(state['sweepPlanSha256'] == plan_sha, 'tile belongs to different sweep inputs')
    require([row['id'] for row in state['buildings']] == [row['id'] for row in rows], 'tile candidate list changed')
    require(state['sourceGeometrySha256'] == rows[0]['sourceGeometrySha256'], 'tile source geometry changed')
    require(state['verifiedModels'] == sum(row['result'] == SUCCESS for row in state['buildings']), 'tile acceptance count changed')
    target = folder / 'geometry.json'
    if state['verifiedModels']:
        require(sha_file(target) == state['replacementGeometrySha256'], 'tile replacement geometry checksum mismatch')
    else:
        require(state['replacementGeometrySha256'] is None and not target.exists(), 'unaccepted replacement geometry')
    return state


def run_tile(args, tile, records, plan_sha, cached, ground):
    source = (args.batch / tile / 'geometry.json').read_bytes()
    source_sha = digest(source)
    require(all(row['sourceGeometrySha256'] == source_sha for row in records), 'frozen source checksum mismatch')
    document = json.loads(source)
    del source
    source_ids = {row['id'] for row in records}
    selection = [model for model in document.pop('buildings') if model['cityGmlId'] in source_ids]
    originals = {model['cityGmlId']: model for model in selection}
    require(len(selection) == len(originals) == len(records), 'candidate source ID missing or duplicated')
    cached_rows, cached_models = cached
    rows, models = [], []
    for row in records:
        city_id = row['id']
        original = originals[city_id]
        if city_id in cached_rows:
            evidence = cached_rows[city_id]
            require(all(evidence[key] == value for key, value in row.items()), 'sample evidence source changed')
            model = cached_models.get(city_id)
        else:
            status, details, model = fit(original, row, ground)
            evidence = {**row, **details, 'result': status}
        require((model is not None) == (evidence['result'] == SUCCESS), 'sample acceptance geometry missing')
        if model is not None:
            models.append(model)
        rows.append(evidence)

    with TemporaryDirectory(prefix='.unsealed-', dir=args.output) as scratch:
        stage = Path(scratch) / tile
        stage.mkdir()
        by_id = {row['id']: row for row in rows}
        if models:
            candidate_file = stage / 'geometry.json'
            write_json(candidate_file, {**document, 'buildings': models})
            readback = read_json(candidate_file)
            verified = []
            for candidate in readback['buildings']:
                city_id = candidate['cityGmlId']
                evidence = by_id[city_id]
                try:
                    support_error = verify_pair(evidence, candidate, originals[city_id], ground)
                except ValueError as error:
                    by_id[city_id] = {**evidence, 'result': 'independent_readback_rejection', 'rejectedCheck': str(error)}
                else:
                    by_id[city_id] = {**evidence, 'maxTerrainSupportErrorM': support_error}
                    verified.append(candidate)
            if not verified:
                candidate_file.unlink()
            elif len(verified) != len(models):
                write_json(candidate_file, {**document, 'buildings': verified})
            count = len(verified)
            output_sha = sha_file(candidate_file) if count else None
        else:
            count, output_sha = 0, None
        state = {'sweepPlanSha256': plan_sha, 'sourceGeometrySha256': source_sha, 'tile': tile,
                 'verifiedModels': count, 'replacementGeometrySha256': output_sha,
                 'buildings': [by_id[row['id']] for row in records]}
        write_json(stage / 'tile-result.json', state)
        stage.rename(args.output / tile)
    return state


def load_cache(args, census):
    sample_report = read_json(args.sample / 'fit-report.json')
    readback = read_json(args.sample / 'readback-proof.json')
    require(sample_report['candidateSourceSha256'] == sha_file(Path(fit.__code__.co_filename)), 'pilot and sweep evaluator mismatch')
    require(readback['fitReportSha256'] == sha_file(args.sample / 'fit-report.json'), 'pilot independent readback mismatch')
    require(all(census[key] == value for key, value in sample_report['source'].items()), 'pilot input pin changed')
    outputs = {}
    for filename, file_sha in sample_report['verifiedOutputSha256'].items():
        path = args.sample / filename
        require(sha_file(path) == file_sha, 'pilot replacement geometry changed')
        outputs.update({model['cityGmlId']: model for model in read_json(path)['buildings']})
    require(outputs.keys() == readback['verifiedIDs'].keys(), 'independent pilot accepted model set changed')
    return {row['id']: row for row in sample_report['buildings']}, outputs


def summarize(args, plan, plan_sha, records, completed):
    by_district = {district: Counter(reachableCandidates=sum(record['district'] == district for record in records))
                   for district in DISTRICTS}
    outcomes = Counter()
    examples = {}
    all_rows = [row for state in completed for row in state['buildings']]
    for row in all_rows:
        district = by_district[row['district']]
        district['checked'] += 1
        district['verifiedWholeGroundFloors'] += row['result'] == SUCCESS
        outcomes[row['result']] += 1
        if len(examples.setdefault(row['result'], [])) < 3:
            examples[row['result']].append(row)
    report = {'sweepPlanSha256': plan_sha, 'source': plan['source'],
              'progress': {'checkedCandidates': len(all_rows), 'reachableCandidates': len(records),
                           'tilesSealed': len(completed), 'tilesPlanned': len(plan['orderedTiles']),
                           'finished': len(all_rows) == len(records)},
              'outcomes': outcomes, 'districts': by_district, 'examples': examples,
              'evidence': {state['tile']: {'resultSha256': sha_file(args.output / state['tile'] / 'tile-result.json'),
                                          'replacementGeometrySha256': state['replacementGeometrySha256']}
                           for state in completed},
              'status': 'Offline native terrain and surveyed geometry proof. DayZ model export and client traversal pending.'}
    temp = args.output / '.progress.tmp'
    write_json(temp, report)
    temp.replace(args.output / 'progress.json')
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('batch', 'terrain', 'census', 'sample', 'output'):
        cli.add_argument(name, type=Path)
    cli.add_argument('--max-new-tiles', type=int, default=115)
    args = cli.parse_args()
    require(args.max_new_tiles > 0, 'maximum new tiles must be positive')
    geometry_plan = read_json(args.batch / 'batch-plan.json')
    census = read_json(args.census)
    require(sha_file(args.batch / 'batch-plan.json') == census['sourcePlanSha256'], 'source batch plan changed')
    require(sha_file(args.terrain) == geometry_plan['terrainWrpSha256'], 'native terrain changed')
    records = census['viableCorePool']
    require(len({record['id'] for record in records}) == 1486, 'unexpected candidate IDs in frozen census')
    groups = defaultdict(list)
    for record in records:
        groups[record['tile']].append(record)
    order = sorted(groups, key=lambda tile: (sum(row['district'] != '05' for row in groups[tile]), -len(groups[tile]), tile))
    plan = {'format': 1, 'source': {k: census[k] for k in ('sourcePlanSha256', 'source171CheckpointsSha256', 'districtProofSha256')},
            'inputSha256': {'census': sha_file(args.census), 'terrain': geometry_plan['terrainWrpSha256'],
                            'pilot': sha_file(args.sample / 'fit-report.json'), 'pilotVerified': sha_file(args.sample / 'readback-proof.json')},
            'algorithmSha256': {Path(path).name: sha_file(Path(path)) for path in (
                __file__, fit.__code__.co_filename, city_interiors.__file__, native_ground.__file__, native_room_fit.__file__)},
            'orderedTiles': order, 'reachableCandidates': len(records)}
    args.output.mkdir(exist_ok=True)
    with (args.output / '.sweep.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        plan_path = args.output / 'sweep-plan.json'
        if plan_path.exists():
            require(read_json(plan_path) == plan, 'output is bound to another sweep plan')
        else:
            temp_plan = args.output / '.sweep-plan.tmp'
            write_json(temp_plan, plan)
            temp_plan.rename(plan_path)
        plan_sha = sha_file(plan_path)
        cached = load_cache(args, census)
        completed, pending = [], []
        for tile in order:
            path = args.output / tile
            if path.exists():
                completed.append(validate_receipt(path, plan_sha, groups[tile]))
            else:
                pending.append(tile)
        summarize(args, plan, plan_sha, records, completed)
        with native_ground.NativeGround(args.terrain, geometry_plan['terrainBounds']) as ground:
            for tile in pending[:args.max_new_tiles]:
                result = run_tile(args, tile, groups[tile], plan_sha, cached, ground)
                completed.append(result)
                report = summarize(args, plan, plan_sha, records, completed)
                print(f'{len(completed):03}/{len(order)} {tile} imported {result["verifiedModels"]}/{len(groups[tile])}; '
                      f'{report["outcomes"].get(SUCCESS, 0)}/{report["progress"]["checkedCandidates"]} verified total', flush=True)
        final = summarize(args, plan, plan_sha, records, completed)
        print(json.dumps({key: final[key] for key in ('progress', 'outcomes', 'districts')}, indent=2), flush=True)


if __name__ == '__main__':
    main()
