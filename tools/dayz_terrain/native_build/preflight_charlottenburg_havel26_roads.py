#!/usr/bin/env python3
"""Check surveyed Charlottenburg road placement inputs without composing a WRP."""

import argparse
from collections import Counter, defaultdict
import csv
from hashlib import sha256
from mmap import ACCESS_READ, mmap
from pathlib import Path
import re
from struct import pack

from append_verified_roads import ROAD_PREFIX, terrain_digest
from native_ground import NativeGround
from package_catalog import BuildError, file_sha256, model_paths, read_json, require_new, write_json
from street_index import FRAME
from verify_city_wrp import IDENTITY, objects, prefix_end


STOCK_ROAD = re.compile(r'(?:^|/)(?:roads?|rail(?:s|way)?|tracks?)(?:/|_)')
STREET_TILE = re.compile(ROAD_PREFIX + r'/berlin_road_(?:carriageway|cycleway|sidewalk)_([0-9]{4})_([0-9]{4})\.p3d')
RAIL_APPROACH_MODELS = ('berlin_road_carriageway_0234_0175', 'berlin_road_carriageway_0235_0175')
SYBEL_APPROACH_MODEL = 'berlin_road_carriageway_0231_0176'


def require(value, message):
    if not value:
        raise BuildError(message)


def intersects(a, b):
    return a[0] < b[2] and a[1] < b[3] and b[0] < a[2] and b[1] < a[3]


def bind_havel(args, ready, bounds):
    current = args.world / 'berlinfull.wrp'
    receipt_path = args.world / 'verified-world.json'
    equivalence_path = args.world / 'terrain-equivalence-proof.json'
    combined_path = args.world / 'combined-candidate-proof.json'
    world, equivalence, combined = map(read_json, (receipt_path, equivalence_path, combined_path))
    signed_path = args.signed / 'offline-diagnostic-package-proof.json'
    package_path = args.signed / 'package/package-proof.json'
    signed, package = map(read_json, (signed_path, package_path))
    havel = world['editableWrpSha256']
    prefix = world['terrainAndMaterialPrefixSha256']
    require(signed['diagnosticOnly'] is True and signed['verifiedSignedArchives'] == len(package['archives_sha256']) == 27
            and signed['verifiedBuildingArchives'] == 26 and signed['bakedWrpSha256'] == package['wrp_sha256']
            and signed['packageProofSha256'] == file_sha256(package_path)
            and signed['verifiedCombinedCandidateProofSha256'] == file_sha256(combined_path)
            and signed['editableWrpSha256'] == combined['combinedEditableWrpSha256'] == havel
            and combined['combinedWorldProofSha256'] == file_sha256(receipt_path), 'Wrong Havel-26 signed diagnostic candidate')
    require(equivalence['terrainAndMaterialsByteIdenticalToHavelSource'] is True
            and world['scopedTerrainEquivalenceSha256'] == file_sha256(equivalence_path)
            and equivalence['editableWrpSha256'] == havel
            and world['sourceWrpSha256'] == equivalence['sourceWrpSha256'] == ready['terrainSha256']
            and file_sha256(args.survey_terrain) == ready['terrainSha256']
            and terrain_digest(args.survey_terrain) == equivalence['terrainAndMaterialPrefixSha256'] == prefix,
            'Road survey and signed Havel ancestry differ in terrain or materials')
    inventory = args.world / 'world-models.txt'
    require(file_sha256(inventory) == world['worldModelsSha256'], 'Havel-26 model inventory changed')
    inventory_paths = set(model_paths(inventory))
    total, road_count, latest_id = 0, 0, 0
    road_names, road_contacts, stock_candidates, other_transport_nearby = set(), [], [], []
    review_guard = (bounds[0]-96, bounds[1]-96, bounds[2]+96, bounds[3]+96)
    with current.open('rb') as file, mmap(file.fileno(), 0, access=ACCESS_READ) as wrp:
        start = prefix_end(wrp)
        with memoryview(wrp) as content:
            require(sha256(content).hexdigest() == havel and sha256(content[:start]).hexdigest() == prefix,
                    'Havel-26 editable bytes or fixed terrain prefix changed')
        for uid, model, transform, raw in objects(wrp, start):
            total += 1
            latest_id = max(latest_id, uid)
            x, _, z = transform[9:]
            east, north = FRAME[0] + x, FRAME[1] + z
            if model.startswith(ROAD_PREFIX + '/'):
                match = STREET_TILE.fullmatch(model)
                require(match and transform[:9] == IDENTITY and [x, z] == [96 * (int(match[2]) + .5), 96 * (int(match[1]) + .5)],
                        f'Existing surveyed road differs from its surveyed grid: {model}')
                road_count += 1
                road_names.add(model)
                if intersects((east-48, north-48, east+48, north+48), bounds):
                    road_contacts.append({'model': model, 'wrpId': uid, 'dayzXYZ': transform[9:], 'recordSha256': sha256(raw).hexdigest()})
            elif model.startswith('dz/structures/roads/') or (not model.startswith('riffy/') and STOCK_ROAD.search(model)):
                stock_candidates.append({'model': model, 'wrpId': uid, 'dayzXYZ': transform[9:], 'recordSha256': sha256(raw).hexdigest()})
            elif model.startswith(('riffy/berlinfull/models/bridge/', 'riffy/berlinfull/models/water/')) and (
                    review_guard[0] <= east <= review_guard[2] and review_guard[1] <= north <= review_guard[3]):
                other_transport_nearby.append({'model': model, 'wrpId': uid, 'dayzXYZ': transform[9:]})
    require(total == world['editableObjectCount'] == combined['wholeWorldPlacementCount']
            and road_names == {model for model in inventory_paths if model.startswith(ROAD_PREFIX + '/')},
            'Independently reopened Havel-26 object or road count differs from the signed candidate')
    return ({'editableWrpSha256': havel, 'surveyTerrainWrpSha256': ready['terrainSha256'],
             'terrainAndMaterialPrefixSha256': prefix, 'worldReceiptSha256': file_sha256(receipt_path),
             'terrainEquivalenceSha256': file_sha256(equivalence_path), 'worldModelsSha256': world['worldModelsSha256'],
             'existingEditableObjects': total, 'highestExistingObjectId': latest_id,
             'signedDiagnosticProofSha256': file_sha256(signed_path), 'signedTerrainPboSha256': package['archives_sha256']['berlinfull.pbo'],
             'signedBakedWrpSha256': signed['bakedWrpSha256'], 'signedWholeWorldPhysicalReadbackSha256': signed['nativePhysicalReadbackLogSha256']},
            {'existingSurveyedRoadPlacements': road_count, 'existingSurveyedRoadModelPaths': len(road_names),
             'surveyedRoadFootprintContactsWithinWindow': road_contacts, 'wholeWorldStockRoadOrRailCandidates': stock_candidates,
             'customBridgeOrWaterAnchorsWithin96mGuard': other_transport_nearby,
             'approvedStockRoadRetirements': []}, inventory_paths)


def touches_boundary(tile, bounds):
    east, north, _ = tile['originUtm']
    points = [(east+x, north+z) for x, z, _ in tile['vertices']]
    seen = set()
    for i, j, k in tile['faces']:
        for one, two in ((i, j), (j, k), (k, i)):
            a, b = points[one], points[two]
            for label, axis, value in (('west', 0, bounds[0]), ('south', 1, bounds[1]),
                                       ('east', 0, bounds[2]), ('north', 1, bounds[3])):
                if abs(a[axis] - value) < 1e-7 and abs(b[axis] - value) < 1e-7 and abs(a[1-axis] - b[1-axis]) > 1e-7:
                    seen.add(label)
    return sorted(seen)


def preflight(args, ledger):
    source = read_json(args.road_source)
    manifest_path = args.compiler_stage / 'src/manifest.json'
    hold_path = args.compiler_stage / 'road-placement-holds.json'
    ready_path = args.compiler_stage / 'ready.json'
    manifest, ready, hold = map(read_json, (manifest_path, ready_path, hold_path))
    require(ready['format'] == 'berlin-charlottenburg-road-compiler-input-1'
            and ready['stagedSourceManifestSha256'] == file_sha256(manifest_path)
            and ready['placementHoldManifestSha256'] == file_sha256(hold_path)
            and ready['inputLedgerSha256'] == file_sha256(args.compiler_stage / 'inputs.sha256')
            and source['terrainSha256'] == manifest['terrainSha256'] == ready['terrainSha256'] == hold['terrainSha256']
            and hold['placementApprovedModelPaths'] == [], 'Changed compiler input or unsupported placement approval')
    source_sha = file_sha256(args.road_source)
    mesh = {row['name']: row for row in source['tiles']}
    assets = {row['name']: row for row in manifest['tiles']}
    require(mesh.keys() == assets.keys() and len(mesh) == len(source['tiles']) == len(manifest['tiles']) == ready['editableModels'] == 366
            and all(row['sourceMeshSha256'] == source_sha for row in assets.values()), 'Roadway input identity or provenance changed')
    bounds = source['boundsUtm']
    havel, overlap, inventory_paths = bind_havel(args, ready, bounds)
    require(not inventory_paths.intersection(row['model'] for row in assets.values()), 'A candidate road is already in the signed world')
    held = set(hold['blockedFromPlacementModelPaths'])
    require(len(held) == 6 and held <= {row['model'] for row in assets.values()}, 'Expected the six exact sidewalk placement holds')
    overlap_models = {row['model'] for row in overlap['surveyedRoadFootprintContactsWithinWindow']}
    measurable, edges, checks = [], defaultdict(list), Counter()
    max_offset, max_anchor_offset = 0., 0.
    with NativeGround(args.world / 'berlinfull.wrp', FRAME) as ground:
        for key, row in sorted(assets.items()):
            tile = mesh[key]
            origin = tile['originUtm']
            anchor = row['dayzXYZ']
            require(pack('<3f', *anchor) == pack('<3f', *tile['dayzXYZ'])
                    and anchor[:1] == [origin[0]-FRAME[0]] and anchor[2] == origin[1]-FRAME[1]
                    and row['triangles'] == len(tile['faces']) and row['vertices'] == len(tile['vertices']),
                    f'Roadway support source changed for {key}')
            east, north, y = origin
            anchor_offset = abs(y - ground.height(east, north))
            offset = max(abs(y+up - ground.height(east+x, north+z) - source['surfaceOffsetM'])
                         for x, z, up in tile['vertices'])
            require(anchor_offset <= 1e-8 and offset <= 1e-8, f'Roadway offset no longer matches Havel-26 terrain: {key}')
            max_offset, max_anchor_offset = max(max_offset, offset), max(max_anchor_offset, anchor_offset)
            edge_sides = touches_boundary(tile, bounds)
            for side in edge_sides:
                edges[side].append(key)
            notes = []
            if key in RAIL_APPROACH_MODELS:
                notes.append('rail_station_lower_carriageway_pavement_and_retaining_wall_grades_pending')
            if key == SYBEL_APPROACH_MODEL:
                notes.append('sybelstrasse_masked_structure_requires_runtime_approach_check')
            if edge_sides:
                notes.append('north_south_east_west_source_window_neighbor_roadway_join_pending')
            modeled_hold = row['model'] in held
            status = 'blocked_sidewalk_source' if modeled_hold else 'terrain_anchor_verified_native_and_world_placement_pending'
            checks[status] += 1
            measurable.append({'id': key, 'model': row['model'], 'dayzXYZ': anchor, 'yaw': 0, 'scale': 1,
                               'mlodSha256': row['sha256'], 'roadwayFaces': row['triangles'],
                               'maxSourceRoadwayHeightDeltaM': offset, 'anchorTerrainDeltaM': anchor_offset,
                               'windowEdgeSides': edge_sides, 'approachChecks': notes, 'placementGate': status})
    with ledger.open('x', newline='', encoding='utf-8') as stream:
        writer = csv.writer(stream, delimiter='\t', lineterminator='\n')
        writer.writerow(['id', 'model', 'x', 'y', 'z', 'yaw', 'scale', 'mlod_sha256', 'placement_gate'])
        for row in measurable:
            writer.writerow([row['id'], row['model'], *row['dayzXYZ'], row['yaw'], row['scale'], row['mlodSha256'], row['placementGate']])
    return {'format': 'berlin-charlottenburg-havel26-road-placement-rehearsal-1', 'scope': 'Read-only Havel-26 road placement rehearsal',
            'base': havel, 'terrainOffsetM': source['surfaceOffsetM'], 'maxAnchorTerrainDeltaM': max_anchor_offset,
            'maxSourceVertexTerrainOffsetDeltaM': max_offset, 'verifiedTerrainAnchors': len(measurable),
            'verifiedSourceVerticesAgainstHavel26': sum(len(tile['vertices']) for tile in mesh.values()),
            'verifiedSourceTriangles': ready['roadwayTriangles'], 'placementGates': dict(checks),
            'sourceMeshSha256': source_sha, 'heldFeatureProofSha256': ready['placementHoldManifestSha256'],
            'compilerInputProofSha256': file_sha256(ready_path), 'modelLedgerSha256': file_sha256(ledger),
            'noAlreadyPlacedModelPaths': True, 'worldOverlapScan': overlap,
            'neighborJoinsByWindowEdge': dict(sorted(edges.items())),
            'railsAndRoadGradeHolds': hold['sourceHolds']['railUnderpass'], 'sybelstrasseHold': hold['sourceHolds']['sybelstrasseStructuralHold'],
            'blockedSidewalkPaths': sorted(held), 'existingSurveyedRoadOverlapPathsPending': sorted(overlap_models),
            'approval': {'approvedNativePlacementCount': 0, 'wrpWritten': False, 'nativeWorldCompiled': False,
                         'appendReceiverNeedsPrefixAlias': 'preservedTerrainAndMaterialPrefixSha256',
                         'appendReceiverNeedsMeasuredRoadCount': 'surveyedRoadModels',
                         'appendRequiresStrictNativeRoadReadbackAndFilteredPlacementApproval': True},
            'rows': measurable}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('survey_terrain', 'world', 'signed', 'road_source', 'compiler_stage', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        require_new(args.output)
        args.output.mkdir()
        report = preflight(args, args.output / 'terrain-candidate-review.tsv')
        write_json(args.output / 'placement-preflight.json', report)
        print(f"Verified terrain anchors for {report['verifiedTerrainAnchors']} surveyed roads. Placement approvals remain pending.")
    except (BuildError, ValueError, KeyError, TypeError, OSError) as error:
        parser.exit(1, f'Charlottenburg Havel-26 placement preflight: {error}\n')


if __name__ == '__main__':
    main()
