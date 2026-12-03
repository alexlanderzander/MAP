#!/usr/bin/env python3
"""Expand eligible entry rooms from newly sealed city tiles in a resumable source audit."""

import argparse
from collections import Counter
import fcntl
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from shapely import STRtree, affinity
from shapely.geometry import Point, shape

import city_interiors
import citygml
import native_ground
import native_room_fit
from city_interiors import FULL_ROOM_AREA, WALL_THICKNESS
from native_ground import NativeGround
from report_city_districts import checked_placements, district_polygons, sealed_manifest
from sweep import SUCCESS, digest, fit, read_json, require, run_tile, sha_file, validate_receipt, write_json


NON_INTERIOR_FUNCTIONS = {'51009_1610', '51009_1700', '53001_1800'}


def checkpoint_digest(states):
    return digest(json.dumps(states, sort_keys=True, separators=(',', ':')).encode())


def select_entries(buildings, tile, districts, district_index, origin, geometry_hash):
    records = []
    for building in buildings:
        interior = building['interior']
        if interior.get('mode') != 'entry_room' or not interior['terrainAdapted']:
            continue
        footprint = shape(building['footprintUtm'])
        if footprint.area <= FULL_ROOM_AREA:
            continue
        x, _, z = building['dayzXYZ']
        room = affinity.translate(footprint, xoff=-origin[0] - x, yoff=-origin[1] - z).buffer(-WALL_THICKNESS, join_style=2)
        if room.geom_type != 'Polygon':
            continue
        entrance = interior['entrance']
        cx, cz, _ = entrance['localXYZ']
        nx, nz = entrance['inwardXY']
        core = room.buffer(-.45)
        if core.geom_type != 'Polygon' or not core.covers(Point(cx + nx * .95, cz + nz * .95)):
            continue
        matches = [(area, int(index)) for index in district_index.query(footprint)
                   if (area := footprint.intersection(district_index.geometries[index]).area) > 0.]
        if not matches:
            continue
        _, index = max(matches, key=lambda match: (match[0], -match[1]))
        records.append({'id': building['id'], 'tile': tile, 'district': districts[index][0], 'name': building['name'],
                        'anchor': building['dayzXYZ'], 'door': entrance, 'sourceGeometrySha256': geometry_hash})
    return records


def make_plan(args, plan_file):
    batch_plan_path = args.batch / 'batch-plan.json'
    batch_plan = read_json(batch_plan_path)
    existing = read_json(plan_file) if plan_file.exists() else None
    manifest, states = sealed_manifest(args.batch, batch_plan)
    parent = read_json(args.after_report)
    start = parent['scope']['completedTiles']
    if existing is not None:
        end = existing['endSealedTiles']
    else:
        end = args.through_sealed_tiles or manifest['completedTiles']
    require(args.through_sealed_tiles in (None, end), 'The requested checkpoint limit differs from the frozen sweep')
    require(parent['format'] == 'berlin-building-district-candidates-1'
            and parent['geometryPlanSha256'] == sha_file(batch_plan_path)
            and parent['districtBoundariesSha256'] == sha_file(args.districts)
            and parent['terrainWrpSha256'] == manifest['terrainWrpSha256'] == sha_file(args.terrain)
            and 0 <= start < end <= manifest['completedTiles'], 'Unverified or empty source expansion scope')
    previous_names = [row['tile'] for row in manifest['tiles'][:start]]
    require(checkpoint_digest({name: states[name] for name in previous_names}) == parent['geometryCheckpointSetSha256'],
            'The existing district checkpoint prefix changed')
    successor = manifest['tiles'][start:end]
    eligible = [row for row in successor if row['counts']['localizedEntryRoomCandidates'] > 0]
    eligible.sort(key=lambda row: (-row['counts']['localizedEntryRoomCandidates'], row['tile']))
    source = {'sourcePlanSha256': parent['geometryPlanSha256'], 'priorDistrictProofSha256': sha_file(args.after_report),
              'districtBoundarySha256': parent['districtBoundariesSha256'], 'terrainSha256': manifest['terrainWrpSha256']}
    algorithm = {Path(path).name: sha_file(Path(path)) for path in (
        __file__, run_tile.__code__.co_filename, fit.__code__.co_filename, city_interiors.__file__,
        citygml.__file__, native_ground.__file__, native_room_fit.__file__)}
    prepared = {'format': 'berlin-new-entry-room-sweep-plan-1', 'source': source, 'startAfterSealedTiles': start,
                'endSealedTiles': end, 'algorithmSha256': algorithm,
                'newCheckpoints': {row['tile']: states[row['tile']] for row in successor},
                'candidateTiles': [row['tile'] for row in eligible]}
    if existing is not None:
        require(existing == prepared, 'An immutable sweep plan no longer matches the same checkpoints')
    else:
        write_json(plan_file, prepared)
    return batch_plan, prepared, eligible


def write_empty_receipt(folder, tile, geometry_hash, plan_sha):
    with TemporaryDirectory(prefix='.unsealed-', dir=folder.parent) as scratch:
        stage = Path(scratch) / tile
        stage.mkdir()
        write_json(stage / 'tile-result.json', {'sweepPlanSha256': plan_sha, 'sourceGeometrySha256': geometry_hash,
                                              'tile': tile, 'verifiedModels': 0, 'replacementGeometrySha256': None,
                                              'buildings': []})
        stage.rename(folder)


def filter_infrastructure(rows, city_archive, archive_sha):
    if not rows:
        return rows, []
    require(sha_file(city_archive) == archive_sha, f'Changed official classification source: {city_archive}')
    selected = {row['id'] for row in rows}
    require(len(selected) == len(rows), f'Repeated entry-room candidate ID in {city_archive}')
    matching = {}
    for building in citygml.buildings(city_archive):
        identifier = building.get(citygml.GML + 'id')
        if identifier in selected:
            require(identifier not in matching, f'Repeated official entity ID: {identifier}')
            codes = {element.text for field in ('class', 'function', 'usage')
                     for element in building.findall(citygml.BLDG + field)}
            matching[identifier] = codes & NON_INTERIOR_FUNCTIONS
    require(matching.keys() == selected, f'Official classification records are incomplete: {city_archive}')
    excluded = [{'id': identifier, 'officialFunctionCodes': sorted(codes)}
                for identifier, codes in sorted(matching.items()) if codes]
    return [row for row in rows if not matching[row['id']]], excluded


def evaluate(args):
    require(args.max_new_tiles > 0, 'Select at least one new tile')
    args.output.mkdir(exist_ok=True)
    with (args.output / '.sweep.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        plan_file = args.output / 'sweep-plan.json'
        batch, plan, tiles = make_plan(args, plan_file)
        plan_sha = sha_file(plan_file)
        districts = district_polygons(args.districts)
        district_index = STRtree([polygon for _, (_, polygon) in districts])
        origin = batch['terrainBounds'][:2]
        completed = []
        new_tiles = 0
        counts = Counter()
        with NativeGround(args.terrain, batch['terrainBounds']) as ground:
            for tile in tiles:
                name = tile['tile']
                folder = args.output / name
                if not folder.exists() and new_tiles == args.max_new_tiles:
                    break
                checkpoint = args.batch / name / 'tile-state.json'
                state = read_json(checkpoint)
                geometry_hash = state['sha256']['geometry.json']
                placements = checked_placements(args.batch, tile, plan['newCheckpoints'][name])
                rows = select_entries(placements, name, districts, district_index, origin, geometry_hash)
                rows, exclusions = filter_infrastructure(rows, args.lod2_cache / (name + '.zip'), tile['sourceSha256'])
                if folder.exists():
                    if rows:
                        result = validate_receipt(folder, plan_sha, rows)
                    else:
                        result = read_json(folder / 'tile-result.json')
                        require(result['sweepPlanSha256'] == plan_sha and result['sourceGeometrySha256'] == geometry_hash
                                and not result['buildings'] and not result['verifiedModels']
                                and not (folder / 'geometry.json').exists(), 'Changed empty tile result')
                else:
                    if rows:
                        result = run_tile(args, name, rows, plan_sha, ({}, {}), ground)
                    else:
                        write_empty_receipt(folder, name, geometry_hash, plan_sha)
                        result = read_json(folder / 'tile-result.json')
                    new_tiles += 1
                counts.update(row['result'] for row in result['buildings'])
                completed.append({'tile': name, 'resultSha256': sha_file(folder / 'tile-result.json'),
                                  'officialInfrastructureExcluded': exclusions,
                                  'candidateCount': len(result['buildings']), 'verifiedModels': result['verifiedModels']})
        report = {'format': 'berlin-new-entry-room-sweep-progress-1', 'planSha256': plan_sha, 'source': plan['source'],
                  'checkpointRange': [plan['startAfterSealedTiles'] + 1, plan['endSealedTiles']],
                  'candidateTiles': len(tiles), 'tilesEvaluated': len(completed), 'outcomes': counts,
                  'officialInfrastructureExcluded': sum(len(tile['officialInfrastructureExcluded']) for tile in completed),
                  'fullFloorsVerifiedSourceOnly': counts[SUCCESS], 'finished': len(completed) == len(tiles), 'tiles': completed}
        temporary = args.output / '.progress.tmp'
        write_json(temporary, report)
        temporary.replace(args.output / 'progress.json')
    print(f"Checked {len(completed)}/{len(tiles)} tiles, {counts[SUCCESS]} independently verified whole-floor source models.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('batch', 'terrain', 'districts', 'after-report', 'lod2-cache', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--through-sealed-tiles', type=int, help='Reproduce a specific verified checkpoint prefix')
    parser.add_argument('--max-new-tiles', type=int, default=8)
    try:
        evaluate(parser.parse_args())
    except (OSError, KeyError, ValueError, TypeError) as error:
        parser.exit(1, f'Advance Berlin ground floors: {error}\n')


if __name__ == '__main__':
    main()
