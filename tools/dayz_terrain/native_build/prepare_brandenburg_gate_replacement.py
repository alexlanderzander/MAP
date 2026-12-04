#!/usr/bin/env python3
"""Verify a scoped Brandenburg Gate replacement and write an offline importer recipe."""

import argparse
import csv
from hashlib import sha256
from itertools import product
import math
from mmap import ACCESS_READ, mmap
from pathlib import Path
import struct
import xml.etree.ElementTree as ET

from package_catalog import MODEL_LIST, canonical, model_paths, require_new, write_json
from prepare_brandenburg_gate import (
    CENTRAL_PARTS, MAX_VISUAL_CORNERS, MAX_VISUAL_POINTS, PARTS,
    read_json, require, require_visual_budget,
)
from verify_city_wrp import IDENTITY, digest, objects, odol_header_bounds, prefix_end


STOCK_ID = 33672217
STOCK_MODEL = 'dz/structures/residential/houses/house_1w03.p3d'
STOCK_CLASS = 'land_house_1w03'
TILE = 'lod2_389_5819'
ARCHIVE = f'berlin_city_{TILE}.pbo'
MODEL_PATH = f'riffy/berlinfull/models/city/{TILE}'
MODEL_NAMES = [f'berlin_brandenburger_tor_{part}' for part in PARTS]
F32_3 = struct.Struct('<3f')


def f32(values):
    return F32_3.unpack(F32_3.pack(*values))


def confirm_digest(path, expected):
    observed = digest(path)
    require(observed == expected, f'Checksum mismatch: {path.name}')
    return observed


def gate_assets(root):
    source_path = root / 'source/source-proof.json'
    manifest_path = root / 'editable/manifest.json'
    readback_path = root / 'verified-readback.json'
    compiler_path = root / 'native-input/gate-native-input-proof.json'
    source, manifest, readback, compiler = map(read_json, (source_path, manifest_path, readback_path, compiler_path))
    require(source['format'] == 'berlin-brandenburg-gate-editable-source-2'
            and readback['format'] == 'berlin-brandenburg-gate-independent-mlod-readback-2'
            and compiler['format'] == 'berlin-brandenburg-scoped-native-compiler-input-2'
            and source['geometrySha256'] == manifest['sourceGeometrySha256'] == compiler['sourceGeometrySha256']
            and readback['sourceProofSha256'] == compiler['sourceProofSha256']
            and readback['manifestSha256'] == compiler['manifestSha256']
            and source['placementYawDeg'] == 0 and source['visualTriangles'] == 33_936
            and readback['passagesVerifiedGeometrically'] == 5
            and compiler['nativeCompilerRun'] is compiler['releaseApproval'] is False,
            'Expected the exact audited seven-way Gate source and stage')
    hashes = {'gateGeometry': confirm_digest(root / 'source/geometry.json', source['geometrySha256']),
              'gateSource': confirm_digest(source_path, compiler['sourceProofSha256']),
              'gateEditableManifest': confirm_digest(manifest_path, compiler['manifestSha256']),
              'gateIndependentMlodReadback': confirm_digest(readback_path, compiler['independentMlodReadbackSha256']),
              'gateCompilerInput': digest(compiler_path)}
    require(all([part['name'] for part in collection] == MODEL_NAMES for collection in (
        source['modelParts'], manifest['buildings'], readback['readbackModels'], compiler['models'])),
        'Changed Gate part inventory or order')
    origin = tuple(source['world']['worldBaseDayzXYZ'])
    guards = {f'passage-{row["passage"]}': row['protectedLocalBox'] for row in source['passages']}
    budget = {'maxPoints': 0, 'maxFaceCorners': 0, 'capPoints': MAX_VISUAL_POINTS, 'capFaceCorners': MAX_VISUAL_CORNERS}
    assets = []
    for suffix, author, row, check, staged in zip(PARTS, source['modelParts'], manifest['buildings'],
                                                   readback['readbackModels'], compiler['models'], strict=True):
        name = row['name']
        path = f'{MODEL_PATH}/{name}.p3d'
        pose = f32(row['dayzXYZ'])
        require(canonical(row['nativeModelPath']) == canonical(staged['nativeModelPath']) == path
                and row['className'] == staged['className'] == 'Land_' + name
                and row['sha256'] == staged['sha256'] == check['sha256']
                and pose == f32(author['dayzXYZ']) == tuple(check['poseF32DayzXYZ'])
                and (suffix not in CENTRAL_PARTS or pose == f32(origin)), f'Changed verified Gate model or pose: {name}')
        mlod = root / 'editable/models' / f'{name}.p3d'
        confirm_digest(mlod, row['sha256'])
        with mlod.open('rb') as handle:
            require(handle.read(4) == b'MLOD', f'Expected verified editable inputs for {name}')
        for lod, sizes in check['visualBudgetByLod'].items():
            require_visual_budget(f'{name} {lod}', sizes['points'], sizes['faceCorners'])
            budget['maxPoints'] = max(budget['maxPoints'], sizes['points'])
            budget['maxFaceCorners'] = max(budget['maxFaceCorners'], sizes['faceCorners'])
        require(all(not any(hits) for section in ('passageFaceAabbHitsByLod', 'passageSolidAabbHitsByLod')
                    for hits in check[section].values()), 'Previously verified Gate corridor is now obstructed')
        guards[name] = check['boundsByLodInGateFrame']['visual']
        guards[f'{name}:solid'] = check['boundsByLodInGateFrame']['solid']
        assets.append({'name': name, 'className': row['className'], 'sourceId': row['cityGmlId'],
                       'model': path, 'dayzXYZ': author['dayzXYZ'], 'editableMlodSha256': row['sha256'],
                       'requiredNativeFile': path, 'requiredNativeMagic': 'ODOL56'})
    return source, hashes, guards, budget, assets


def read_world(wrp, world, new_ids, stock):
    count, maximum, extracted, placeholder = 0, 0, {}, None
    with wrp.open('rb') as source, mmap(source.fileno(), 0, access=ACCESS_READ) as data, memoryview(data) as view:
        start = prefix_end(data)
        checksum = sha256(view[:start])
        for identifier, model, pose, raw in objects(data, start):
            checksum.update(raw)
            count += 1
            maximum = max(maximum, identifier)
            if identifier in new_ids:
                require(identifier not in extracted and all(map(math.isfinite, pose)), f'Invalid new WRP record {identifier}')
                extracted[identifier] = model, pose
            if identifier == STOCK_ID:
                require(placeholder is None and model == stock['path'] == STOCK_MODEL and pose == tuple(stock['transform'])
                        and sha256(raw).hexdigest() == stock['sha256'], 'Changed inherited stock record')
                placeholder = {'id': identifier, 'model': model, 'matrix': pose, 'sha256': stock['sha256']}
        checksum.update(view[-56:])
    require(count == world['editableWorldPlacements'] and checksum.hexdigest() == world['editableWrpSha256']
            and extracted.keys() == new_ids and placeholder is not None, 'Combined WRP differs from its sealed plan')
    return extracted, placeholder, count, maximum


def model_extent(path, expected):
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == expected, f'Changed native asset: {path.name}')
    return odol_header_bounds(raw, path)


def gate_relative_envelope(bounds, pose, origin, rotation):
    low, high, center = bounds
    # Cover both the header's center-relative and file-local box conventions.
    reversible = [(lo - max(c, 0.), hi - min(c, 0.)) for lo, hi, c in zip(low, high, center, strict=True)]
    s, c = rotation
    corners = []
    for x, y, z in product(*reversible):
        dx = pose[9] + pose[0] * x + pose[3] * y + pose[6] * z - origin[0]
        height = pose[10] + pose[1] * x + pose[4] * y + pose[7] * z - origin[1]
        dz = pose[11] + pose[2] * x + pose[5] * y + pose[8] * z - origin[2]
        corners.append((c * dx + s * dz, s * dx - c * dz, height))
    limits = list(zip(*corners, strict=True))
    return [min(axis) for axis in limits], [max(axis) for axis in limits]


def separating_gap(first, second):
    al, ah = first
    bl, bh = second
    return max(alo - bhi for alo, bhi in (*zip(al, bh, strict=True), *zip(bl, ah, strict=True)))


def screen_new_objects(args, source, guards, city, screen, water, water_ids, records):
    origin = source['world']['worldBaseDayzXYZ']
    yaw = math.radians(source['sourceModelAxisDegBaked'])
    rotation = math.sin(yaw), math.cos(yaw)
    city_result, water_result = [], []
    city_rows = city['readback']['appendedBuildings']
    for row in city_rows:
        ident = row['cityGmlId']
        model, pose = records[row['wrpId']]
        approved = screen['buildingResults'][ident]
        requested = row['requestedDayzXYZ']
        checksum = approved['nativeOdolSha256']
        require(row['name'] == model == approved['nativeModelPath'] and requested == approved['dayzXYZ']
                and not (approved['worldContacts'] or approved['candidateContacts'] or approved['projectedTrafficContacts']),
                f'Changed or unapproved city placement {ident}')
        limits = model_extent(args.bulk / 'native-models' / model, checksum)
        center = limits[2]
        require(pose[:9] == IDENTITY and pose[9:] == f32([p + c for p, c in zip(requested, center, strict=True)]),
                f'The inherited city model moved in the combined WRP: {ident}')
        envelope = gate_relative_envelope(limits, pose, origin, rotation)
        gap, guard = min((separating_gap(envelope, box), name) for name, box in guards.items())
        city_result.append({'id': row['wrpId'], 'model': model, 'odolSha256': checksum,
                            'separationM': gap, 'closestGuard': guard})
    for path, identifier in sorted(water_ids.items()):
        model, pose = records[identifier]
        checksum = water['modelAssetsSha256'][path]
        require(model == path and pose == tuple(water['newObjects'][path]['matrix']), 'Changed Wannsee placement in combined WRP')
        limits = model_extent(args.combined / 'build/project' / path, checksum)
        envelope = gate_relative_envelope(limits, pose, origin, rotation)
        gap, guard = min((separating_gap(envelope, box), name) for name, box in guards.items())
        water_result.append({'id': identifier, 'model': model, 'odolSha256': checksum,
                             'separationM': gap, 'closestGuard': guard})
    require(all(row['separationM'] > .002 for row in city_result + water_result), 'A newly added native model contacts the Gate guards')
    return city_result, water_result


def mission_groups(path, expected_sha, placeholder, origin):
    checked = confirm_digest(path, expected_sha)
    root = ET.parse(path).getroot()
    require(root.tag == 'map', 'Expected the exact Central Economy mapgrouppos XML')
    stock, nearest, around = 0, math.inf, []
    for row in root:
        require(row.tag == 'group', 'Unexpected CE mapgrouppos element')
        name = row.attrib['name']
        x, y, z = map(float, row.attrib['pos'].split())
        require(all(map(math.isfinite, (x, y, z))), 'Invalid CE group position')
        gap = math.hypot(x - origin[0], z - origin[2])
        nearest = min(gap, nearest)
        if gap <= 50.:
            around.append({'name': name, 'dayzXYZ': [x, y, z]})
        if name.casefold() == STOCK_CLASS and max(abs(a - b) for a, b in zip(
                (x, y, z), placeholder['matrix'][9:], strict=True)) <= .002:
            stock += 1
    require(stock == 0 and around == [], 'An inherited loot group at the Gate needs individual reconciliation')
    return {'sha256': checked, 'groupsChecked': len(root), 'retiredObjectExactMatches': stock,
            'groupsWithin50m': len(around), 'nearestGroupHorizontalDistanceM': nearest, 'ceDeletionCount': 0}


def target_shard(combined, world_sha, stage_sha, assets):
    signed_path = combined / 'signed/package-proof.json'
    stage_path = combined / 'build/stage-proof.json'
    package, stage = map(read_json, (signed_path, stage_path))
    require(package['editableWrpSha256'] == world_sha and package['compilerStageProofSha256'] == digest(stage_path)
            and package['combinedPlacementProofSha256'] == stage['combinedPlacementProofSha256'] == stage_sha,
            'Combined signed catalog refers to a different editable world')
    catalog = combined / 'signed/catalog/catalog.json'
    catalog_hash = confirm_digest(catalog, package['catalog_sha256'])
    index_hash = stage['cityModelIndexSha256']
    index = catalog.parent / f'city-model-index-{index_hash}.json'
    confirm_digest(index, index_hash)
    require(index_hash in read_json(catalog)['city_model_indexes'], 'Combined package lacks exact city model index')
    shard, = (row for row in read_json(index)['tiles'] if row['tile'] == TILE)
    require(shard['package']['archive'] == ARCHIVE, 'Different city shard bound to the landmark paths')
    aliases = {row['className'].casefold() for row in shard['models']}
    require(not any(asset['className'].casefold() in aliases for asset in assets), 'Gate classes already exist in target shard')
    existing = {row['path'] for row in shard['models']}
    require(existing.isdisjoint(asset['model'] for asset in assets), 'Gate paths already exist in target shard')
    return {'archive': ARCHIVE, 'existingModelCount': len(existing), 'expectedAfterMerge': len(existing) + len(assets),
            'catalogSha256': catalog_hash, 'modelIndexSha256': index_hash, 'archiveSha256': package['archives_sha256'][ARCHIVE],
            'combinedPackageProofSha256': digest(signed_path), 'mustMergeExistingShard': True}


def prepare(args):
    require_new(args.output)
    root = args.combined / 'world'
    world_proof, city_proof = root / 'proof.json', args.bulk / 'proof.json'
    world, city, screen, water, retirement = map(read_json, (world_proof, city_proof, args.screen, args.water, args.stock_review))
    inherited = args.stock_review.parent / 'inherited-world-passage-screen.json'
    historical = read_json(inherited)
    water_ids = world['appendedWannseeObjects']
    source, bindings, guards, budget, assets = gate_assets(args.gate)
    require(world['format'] == 'berlin-combined-city-wannsee-editable-world-1'
            and world['inheritedTerrainAndCityPlacementBytesIdentical'] is True
            and city['format'] == 'berlin-bulk-screened-city-append-1'
            and city['readback']['inheritedTerrainAndObjectsByteIdentical'] is True and city['readback']['removedObjects'] == []
            and world['appendedCityBuildings'] == city['safelyAppended'] == len(city['readback']['appendedBuildings']) == 673
            and len(water_ids) == 12 and water_ids.keys() == water['modelAssetsSha256'].keys()
            and water_ids.keys() == water['newObjects'].keys()
            and city['parentEditableWrpSha256'] == world['parentEditableWrpSha256'] == retirement['wrpSha256']
            == historical['wrpSha256'] == source['world']['editableWrpSha256FromSealedReadback'],
            'Expected the audited city plus Wannsee append-only parent and inherited Gate evidence')
    bindings.update({'combinedPlacement': digest(world_proof),
                     'combinedModelList': confirm_digest(root / MODEL_LIST, world['worldModelsSha256']),
                     'cityAppend': confirm_digest(city_proof, world['cityPlacementProofSha256']),
                     'cityScreen': confirm_digest(args.screen, city['screenSha256']),
                     'waterAppend': confirm_digest(args.water, world['waterPlacementProofSha256']),
                     'inheritedGatePassageScreen': confirm_digest(inherited, retirement['sourceCorridorScreenSha256']),
                     'stockRetirementReview': digest(args.stock_review), 'importer': digest(args.importer)})
    require(retirement['proposedStockRecord']['id'] == STOCK_ID and retirement['exactMissionMatchCandidates'] == []
            and retirement['modelRetired'] is False and historical['releaseApproval'] is False,
            'Expected a single unreplaced stock placeholder with no existing exact CE group')
    for i, row in historical['corridors'].items():
        contacts = row['worldContacts']
        require([contact['wrpId'] for contact in contacts] == ([STOCK_ID] if i in {'2', '3', '4'} else [])
                and all(contact['model'] == STOCK_MODEL for contact in contacts), 'Inherited Gate corridor evidence changed')
    old_source = args.stock_review.parent / 'source-proof.json'
    require(read_json(old_source)['passages'] == source['passages'], 'Gate route volumes changed since inherited object scan')
    bindings['originalGateSource'] = confirm_digest(old_source, historical['sourceProofSha256'])
    current_models = set(model_paths(root / MODEL_LIST))
    require(not any(asset['model'] in current_models for asset in assets), 'Gate already loaded into combined WRP')
    new_ids = {row['wrpId'] for row in city['readback']['appendedBuildings']} | set(water_ids.values())
    require(len(new_ids) == 685, 'Overlapping or repeated added WRP IDs')
    records, placeholder, count, maximum = read_world(root / 'berlinfull.wrp', world, new_ids, retirement['proposedStockRecord'])
    city_clear, water_clear = screen_new_objects(args, source, guards, city, screen, water, water_ids, records)
    ce = mission_groups(args.mission, retirement['missionMapGroupPosSha256'], placeholder, source['world']['worldBaseDayzXYZ'])
    shard = target_shard(args.combined, world['editableWrpSha256'], bindings['combinedPlacement'], assets)

    args.output.mkdir()
    placements = args.output / 'placements.tsv'
    with placements.open('x', newline='', encoding='utf-8') as stream:
        writer = csv.writer(stream, delimiter='\t', lineterminator='\n')
        writer.writerow(('id', 'model', 'x', 'y', 'z', 'yaw', 'scale', 'pitch', 'roll', 'height'))
        for asset in assets:
            writer.writerow((asset['sourceId'], asset['model'], *asset['dayzXYZ'], 0, 1, 0, 0, ''))
    plan = args.output / 'import-plan.json'
    write_json(plan, {'version': 1, 'source_wrp_sha256': world['editableWrpSha256'], 'placements': ['placements.tsv'],
                      'remove_ids': [STOCK_ID]})
    clearance_path = args.output / 'checked-appended-native-assets.json'
    write_json(clearance_path, {'city': city_clear, 'wannsee': water_clear})
    proof = {'format': 'berlin-brandenburg-gate-combined-replacement-preflight-1', 'scope': 'dry importer plan',
             'parentEditableWrpSha256': world['editableWrpSha256'], 'verifiedInputSha256': bindings,
             'retirement': placeholder, 'inheritedCorridorContactsBeforeRetirement': [2, 3, 4], 'ce': ce,
             'cityAssetsChecked': len(city_clear), 'wannseeAssetsChecked': len(water_clear),
             'addedAssetClearanceLedgerSha256': digest(clearance_path), 'targetCityShard': shard,
             'closestCityEnvelope': min(city_clear, key=lambda row: row['separationM']),
             'closestWannseeEnvelope': min(water_clear, key=lambda row: row['separationM']),
             'visualBudget': budget, 'assetPlacements': assets, 'expectedPreservedWrpRecords': count - 1,
             'expectedNewRecordIds': list(range(maximum + 1, maximum + 1 + len(assets))),
             'expectedResultRecordCount': count - 1 + len(assets), 'placementTsvSha256': digest(placements),
             'importPlanSha256': digest(plan), 'staticMlodPassagesClear': 5,
             'requiredBeforeCompose': ['Bind exact seven ODOL56 hashes to the single completed compiler batch',
                                       'Verify Geometry, View and Fire for all seven ODOLs against the staged MLODs',
                                       'Map verified ODOL files to requiredNativeFile below the native model root'],
             'composeArgvTemplate': ['IMPORTER', 'compose', 'PARENT_EDITABLE_WRP', 'PLAN_JSON', 'VERIFIED_ODOL_MODEL_ROOT',
                                     'NEW_EDITABLE_WRP'],
             'requiredAfterCompose': ['Verify terrain and materials and every retained WRP record byte-for-byte',
                                      'Verify one removed record and seven native-center-adjusted placement transforms',
                                      'Merge seven models and classes into the existing, single 389_5819 archive',
                                      'Reconcile the successor CE, navigation and five gameplay routes'],
             'nativeOutputsVerified': False, 'terrainFilesWritten': False, 'releaseApproval': False}
    write_json(args.output / 'replacement-preflight.json', proof)
    print(args.output / 'replacement-preflight.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('combined', 'bulk', 'screen', 'water', 'stock-review', 'gate', 'mission', 'importer', 'output'):
        parser.add_argument(f'--{name}', type=lambda raw: Path(raw).resolve(), required=True)
    prepare(parser.parse_args())


if __name__ == '__main__':
    main()
