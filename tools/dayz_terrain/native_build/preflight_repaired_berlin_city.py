#!/usr/bin/env python3
"""Read-only terrain, survey and proxy checks for Berlin's repaired city batch."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
from math import hypot
from pathlib import Path

from shapely import STRtree, union_all
from shapely.geometry import LineString, Point, box, shape

from carry_fischerhuettenweg import grid_window
from package_catalog import file_sha256, model_paths, read_json, require_new, write_json
from prepare_havelchaussee_ties import FRAME, affected_ground
from prepare_street_surfaces import NativeGround
from street_index import LAYERS, StreetIndex
from verify_city_wrp import canonical, objects, prefix_end, require


COUNTS = {'LoD2_384_5818': 713, 'LoD2_384_5810': 1107}
BASE = '5953de09007d8e8df0956ca5fa227bc36e0664404fb5022659a4a1c1173f2adc'
OLD_GROUND = '792811ab2bab8bed695513869466cd7f4e4dbf4308c910911f3bf4d629d1cfb0'
EPSILON = .00001
STREETS = ('/streets/', '/bridge/', '/roads/', '/road/')


def approved_city(world):
    groups = world['signedTileIndexes']
    ids, classes, paths, tiles, hashes = set(), set(), set(), set(), []
    for group in groups:
        index, package = group['index'], group['signedShardProof']
        idx, receipt = Path(index['path']), Path(package['path'])
        require(file_sha256(idx) == index['sha256'] and file_sha256(receipt) == package['sha256'],
                f'Existing signed city authority changed: {idx}')
        hashes.append(index['sha256'])
        for tile in read_json(idx)['tiles']:
            require(tile['tile'] not in tiles and tile['tile'] in group['tiles'], f'Unexpected signed tile {tile["tile"]}')
            tiles.add(tile['tile'])
            for row in tile['models']:
                ids.add(row['cityGmlId'])
                classes.add(row['className'].lower())
                paths.add(canonical(row['path']))
    require(len(tiles) == 24 and len(groups) == 9 and hashes == world['modelIndexSha256s'],
            'Expected the checked Havelchaussee world with 24 signed city tiles')
    return ids, classes, paths, tiles


def model_sources(args):
    count = COUNTS[args.tile]
    source_root = args.geometry / args.tile
    state_path = source_root / 'tile-state.json'
    tile_state, coverage, placements = (read_json(source_root / f) for f in ('tile-state.json', 'coverage.json', 'placements.json'))
    recovery = next(row for row in read_json(args.recovery / 'recovery-proof.json')['tiles'] if row['tile'] == args.tile)
    native_root = args.recovery / 'exported' / args.tile
    native_path, manifest_path = native_root / 'mlod-tile-state.json', native_root / 'manifest.json'
    native_state, manifest = read_json(native_path), read_json(manifest_path)
    require(file_sha256(state_path) == recovery['sealedCheckpointSha256'] == native_state['sourceTileStateSha256']
            and tile_state['sha256']['placements.json'] == recovery['unchangedPlacementFileSha256']
            == native_state['originalPlacementFileSha256']
            and all(file_sha256(source_root / f) == digest for f, digest in tile_state['sha256'].items())
            and file_sha256(manifest_path) == native_state['files']['manifest.json'] == recovery['exportManifestSha256']
            and file_sha256(args.recovery / 'recovery-proof.json') == native_state['sourceRecoveryProofSha256']
            and manifest['sourceGeometrySha256'] == tile_state['sha256']['geometry.json']
            and placements['tile'] == native_state['tile'] == coverage['tile'] == args.tile,
            'The recovered MLOD checkpoint no longer matches the original official positions')
    rows = placements['buildings']
    bindings = {canonical(row['nativeModelPath']): row for row in manifest['buildings']}
    require(len(rows) == len(bindings) == len(manifest['buildings']) == native_state['models'] == recovery['validModels'] == count,
            'Missing or repeated source placements after visual repair')
    staged_path = args.recovery / 'compiler-input/inputs.sha256'
    compiler_pins = {Path(path): digest for digest, path in (line.split('  ', 1) for line in staged_path.read_text().splitlines())}
    repaired = []
    for row in rows:
        path = canonical(row['model'])
        binding = bindings[path]
        key = args.recovery / 'compiler-input/project' / path
        require(row['id'] == binding['cityGmlId'] and row['className'] == binding['className']
                and row['name'] == binding['name'] and row['dayzXYZ'] == binding['dayzXYZ']
                and native_state['files'][binding['file']] == binding['sha256'] == compiler_pins[key],
                f'Changed exact model identity, surveyed position, or pinned native source: {path}')
        if row['id'] == recovery['repairedModel']:
            require(binding['sha256'] == recovery['repairedModelSha256'] == file_sha256(native_root / binding['file']),
                    f'The repaired source MLOD changed: {path}')
            repaired.append(path)
    require(len(repaired) == 1, 'Expected exactly one repaired original model in this tile')
    return rows, tile_state, manifest_path, bindings, coverage['issues'], staged_path


def table_positions(args, rows, base):
    plan_path = args.plan / 'import-plan.json'
    plan = read_json(plan_path)
    require(plan['source_wrp_sha256'] == base, 'The standard proxy plan belongs to a different source WRP')
    with (args.plan / 'models.tsv').open(newline='', encoding='utf-8') as stream:
        positions = {canonical(row['model']): row for row in csv.DictReader(stream, delimiter='\t')}
    require(len(rows) == len(positions) and all(positions[canonical(row['model'])]['id'] == row['id']
            and [float(positions[canonical(row['model'])][axis]) for axis in ('x', 'y', 'z')] == row['dayzXYZ']
            for row in rows), 'Rust plan changed an official model ID or placement coordinate')
    return plan['remove_ids'], plan_path


def survey_shapes(index, bounds):
    surfaces = {}
    with StreetIndex(index) as roads:
        markers = roads.metadata
        for kind, layer in LAYERS:
            items = [(key, geometry) for key, geometry in roads.features(layer, bounds) if geometry.area > 0.]
            surfaces[kind] = (items, STRtree([geometry for _, geometry in items]))
    return surfaces, markers


def overlap_records(rows, footprints, doors, surveys):
    overlaps, streets, approaches = [], [], []
    tree = STRtree(footprints)
    doorstep_tree = STRtree(list(doors.values()))
    entrances = list(doors)
    for i, footprint in enumerate(footprints):
        for j in tree.query(footprint, predicate='intersects'):
            if j <= i:
                continue
            area = footprint.intersection(footprints[j])
            if area.area < EPSILON:
                continue
            ring = list(area.minimum_rotated_rectangle.exterior.coords)
            width = min(hypot(a[0]-b[0], a[1]-b[1]) for a, b in zip(ring[:-1], ring[1:], strict=True))
            nearest = entrances[doorstep_tree.nearest(area)] if entrances else None
            near = area.distance(doors[nearest]) if nearest else None
            overlaps.append({'first': rows[i]['id'], 'second': rows[j]['id'], 'overlapM2': area.area,
                             'minimumBoundingStripWidthM': width, 'nearestDoorBuildingId': nearest,
                             'nearestDoorDistanceM': near,
                             'observedClass': 'narrow_footprint_seam' if width < .02 else 'survey_part_or_duplicate_check'})
        for kind, (items, search) in surveys.items():
            for j in search.query(footprint, predicate='intersects'):
                feature, street = items[j]
                overlap = footprint.intersection(street)
                if overlap.area < EPSILON:
                    continue
                if kind == 'carriageway':
                    core = street.buffer(-.25).intersection(footprint).area
                    status = 'carriageway_core_review' if core > EPSILON else 'carriageway_edge_review'
                else:
                    core = 0.
                    status = 'pedestrian_surface_trim_review'
                streets.append({'id': rows[i]['id'], 'roadFeature': feature, 'kind': kind,
                                'intersectionAreaM2': overlap.area, 'intersectionWithQuarterMetreCarriagewayInsetM2': core,
                                'roadPlanReadiness': status})
    for i, door in doors.items():
        vector = rows[i]['interior']['entrance']['inwardXY']
        magnitude = hypot(*vector)
        require(magnitude > .98, 'Surveyed entrance lacks a stable outward route')
        forecourt = LineString([door.coords[0], (door.x - vector[0]/magnitude * 2., door.y - vector[1]/magnitude * 2.)])
        hits = [(rows[j]['id'], forecourt.intersection(footprints[j]).length) for j in tree.query(forecourt, predicate='intersects') if j != i]
        for other, length in hits:
            if length > .01:
                approaches.append({'buildingId': rows[i]['id'], 'neighbor': other, 'outwardLineBlockedM': length})
    return overlaps, streets, approaches


def terrain_and_world(args, rows, state, retirements):
    footprints = [shape(row['footprintUtm']) for row in rows]
    require(all(g.is_valid and g.area > 0 for g in footprints), 'Invalid original surveyed ground shape')
    shape_index = STRtree(footprints)
    envelope = union_all(footprints).envelope
    scope = box(*state['tile']['bounds']).union(envelope).envelope
    west, south, east, north = grid_window(scope.bounds)
    terrain_changes, loss, preserved, local_models = [], [], [], []
    doors, anchor_deltas, door_deltas = {}, [], []
    plans = set(retirements)
    require(len(plans) == len(retirements), 'Duplicate stock retirements in this tile')
    with NativeGround(args.source_wrp, FRAME) as source, NativeGround(args.world / 'berlinfull.wrp', FRAME) as current:
        for n in range(south, north+1):
            for e in range(west, east+1):
                old, actual = source._vertex(e, n), current._vertex(e, n)
                if old != actual:
                    terrain_changes.append({'utm': [FRAME[0]+12*e, FRAME[1]+12*n], 'oldMnhn': old, 'newMnhn': actual})
        for i, row in enumerate(rows):
            x, _, z = row['dayzXYZ']
            e, n = FRAME[0]+x, FRAME[1]+z
            anchor_deltas.append(current.height(e, n)-source.height(e, n))
            if 'entrance' in row['interior']:
                u, v, _ = row['interior']['entrance']['localXYZ']
                doors[i] = Point(e+u, n+v)
                door_deltas.append(current.height(e+u, n+v)-source.height(e+u, n+v))
        influence = affected_ground(source, terrain_changes) if terrain_changes else None
        ground_conflicts = [row['id'] for row, geom in zip(rows, footprints, strict=True) if influence is not None and geom.intersects(influence)]
        w, s, e, n = envelope.bounds
        for ident, path, pose, raw in objects(current.wrp, prefix_end(current.wrp)):
            if ident in plans:
                require(path.startswith('dz/'), f'Expected only stock proxy retirements, got {path}')
                loss.append({'id': ident, 'model': path, 'rawRecordSha256': sha256(raw).hexdigest(), 'storedDayzXYZ': pose[9:]})
                continue
            x, z = FRAME[0]+pose[9], FRAME[1]+pose[11]
            if w-125. <= x <= e+125. and s-125. <= z <= n+125. and any(_ in path for _ in (*STREETS, '/city/')):
                local_models.append({'id': ident, 'model': path, 'utm': [x,z], 'rawRecordSha256': sha256(raw).hexdigest()})
            if w <= x <= e and s <= z <= n:
                for i in shape_index.query(Point(x,z), predicate='within'):
                    preserved.append({'wrpId': ident, 'model': path, 'buildingId': rows[i]['id'], 'utm': [x,z],
                                      'rawRecordSha256': sha256(raw).hexdigest()})
    require(len(loss) == len(plans), 'An exact proposed stock record was absent from the source WRP')
    footprint_hash = sha256(''.join(f'{row["id"]} {canonical(row["model"])}\n' for row in rows).encode()).hexdigest()
    return footprints, doors, scope, {
        'candidateIdentityListSha256': footprint_hash, 'terrainGridValuesCompared': (east-west+1)*(north-south+1),
        'terrainGridWindow': [west,south,east,north], 'heightGridDifferencesInWindow': terrain_changes,
        'buildingFootprintsIntersectingHeightChanges': ground_conflicts,
        'buildingAnchorCount': len(anchor_deltas), 'maximumBuildingAnchorTerrainDeltaM': max(map(abs, anchor_deltas), default=0),
        'surveyDoorCount': len(door_deltas), 'maximumDoorwayTerrainDeltaM': max(map(abs, door_deltas), default=0),
        'proposedExactStockRetirements': loss, 'retirementsByStockAsset': dict(Counter(x['model'] for x in loss)),
        'remainingAnchorOverlaps': preserved, 'activeRoadOrCityObjectsWithin125mOfCandidateBounds': local_models,
    }


def run(args):
    world_proof = args.world / 'verified-world.json'
    world = read_json(world_proof)
    require(file_sha256(args.world / 'berlinfull.wrp') == world['editableWrpSha256'] == BASE
            and file_sha256(args.source_wrp) == OLD_GROUND
            and file_sha256(args.world / 'world-models.txt') == world['worldModelsSha256'],
            'Wrong signed-index Havelchaussee base or official source terrain')
    ids, classes, paths, tiles = approved_city(world)
    rows, state, manifest, bindings, holds, staged = model_sources(args)
    retirements, plan = table_positions(args, rows, world['editableWrpSha256'])
    require(set(bindings).isdisjoint(model_paths(args.world / 'world-models.txt')) and args.tile.lower() not in tiles,
            'A candidate namespace is already placed in this WRP')
    footprints, doors, scope, checked = terrain_and_world(args, rows, state, retirements)
    surveys, markers = survey_shapes(args.street_index, scope.bounds)
    overlaps, street_overlaps, approach_holds = overlap_records(rows, footprints, doors, surveys)
    return {
        'format': 'berlin-repaired-city-havel-24-source-preflight-1', 'tile': args.tile, 'buildingCount': len(rows),
        'sealedSourceCheckpointSha256': file_sha256(args.geometry / args.tile / 'tile-state.json'),
        'officialSourceArchiveSha256': state['tile']['sourceSha256'], 'sourceCoverageHolds': holds,
        'placementManifestSha256': state['sha256']['placements.json'], 'recoveredMlodManifestSha256': file_sha256(manifest),
        'verifiedCompilerInputLedgerSha256': file_sha256(staged), 'baseWrpSha256': BASE, 'sourceSurveyWrpSha256': OLD_GROUND,
        'baseWorldProofSha256': file_sha256(world_proof), 'plannedProxyAndModelSheetSha256': file_sha256(plan),
        'plannedModelsTsvSha256': file_sha256(args.plan / 'models.tsv'), 'priorSignedTileCount': len(tiles),
        'priorSignedModelCount': len(paths), 'modificationsToWorld': False,
        'priorSignedIdentityOrClassConflicts': [row['id'] for row in rows if row['id'] in ids or row['className'].lower() in classes],
        'officialStreetIndexMetadata': markers, 'officialFutureRoadFeaturesExamined': {kind: len(data[0]) for kind, data in surveys.items()},
        'officialFutureRoadOverlap': street_overlaps, 'surveyFootprintPairsOverlap': overlaps,
        'outwardTwoMetreDoorlineNeighborOverlaps': approach_holds,
        **checked,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tile', choices=COUNTS, required=True)
    for key in ('geometry', 'recovery', 'source-wrp', 'world', 'street-index', 'plan', 'out'):
        parser.add_argument('--' + key, type=Path, required=True)
    args = parser.parse_args()
    require_new(args.out)
    write_json(args.out, run(args))


if __name__ == '__main__':
    main()
