"""Stage disjoint, checksum-pinned entry-room and roof upgrades in one new city tile source."""

import argparse
import copy
import csv
import hashlib
import json
import math
import mmap
from pathlib import Path
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory


GEOMETRY_VARIANTS = {'interior', 'collisionComponents', 'collisionLimits', 'visualSurfaces', 'roadway'}
SOURCE_FILES = {'coverage.json', 'geometry.json', 'identities.jsonl', 'placements.json'}
MODEL_KEYS = ('name', 'cityGmlId', 'tile', 'dayzXYZ', 'originUtm', 'className', 'nativeModelPath')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def save(path, data):
    with path.open('x') as stream:
        json.dump(data, stream, sort_keys=True, separators=(',', ':'), allow_nan=False, ensure_ascii=False)
        stream.write('\n')


def index(records, key):
    rows = {record[key]: record for record in records}
    require(len(rows) == len(records), f'repeated {key}')
    return rows


def canonical(path):
    return path.replace('\\', '/').lower()


def select_replacements(args, base_sha):
    prior_proof = read(args.prior_proof)
    roof_proof = read(args.roof_proof)
    require(prior_proof['source'] == roof_proof['source'], 'prior and roof proof source frames differ')
    prior_run_state = read(args.prior_run / 'progress.json')
    roof_run_state = read(args.roof_run / 'progress.json')
    require(sha(args.prior_run / 'progress.json') == prior_proof['sealedProgressSha256'], 'prior sweep identity changed')
    require(sha(args.roof_run / 'progress.json') == roof_proof['roofProgressSha256'], 'roof sweep identity changed')
    require(prior_run_state['progress']['finished'] and roof_run_state['finished'], 'approval batch is still changing')
    tile = args.tile
    prior = index(prior_proof['tiles'], 'tile')[tile]
    roof = roof_proof['perTileMlodAudit'][tile]
    require(not roof['invalid'] and not roof['repaired'], 'roof source already reports an exporter issue')
    expected_roof = roof_run_state['evidence'][tile]
    require(prior['sourceGeometrySha256'] == expected_roof['frozenGeometrySha256'] == base_sha,
            'a replacement was approved against other source geometry')
    result = {}
    pins = {}
    for key, folder, approved, edited_sha, receipt_sha in (
        ('prior', args.prior_run, prior['verifiedGroundFloorIDs'], prior['replacementGeometrySha256'], prior['resultSha256']),
        ('roof', args.roof_run, roof['acceptedIds'], roof['sourceGeometrySha256'], expected_roof['resultSha256']),
    ):
        path = folder / tile / 'geometry.json'
        receipt = folder / tile / 'tile-result.json'
        require(sha(path) == edited_sha and sha(receipt) == receipt_sha, f'{key} source or its receipt changed')
        records = index(read(path)['buildings'], 'cityGmlId')
        verdict_rows = index(read(receipt)['buildings'], 'id')
        require(records.keys() == set(approved) and not records.keys() & result.keys(), 'approved IDs overlap or drifted')
        for uid, record in records.items():
            verdict = verdict_rows[uid]
            require(verdict['result'] == 'expanded_full_ground_floor' and verdict['sourceGeometrySha256'] == base_sha,
                    f'approval missing or bound to other geometry: {uid}')
            require(record['interior']['clearFloorAreaM2'] == verdict['roomAreaM2'] and
                    len(record['interior']['lootSlots']) == verdict['lootSlots'], f'candidate differs from its approval: {uid}')
            result[uid] = (key, record)
        pins[key] = {'geometrySha256': edited_sha, 'receiptSha256': receipt_sha, 'acceptedIds': approved}
    return result, pins, prior_proof['source']


def reserved_inventory(args, worlds, models):
    inventory = {key: set() for key in ('tiles', 'ids', 'classes', 'paths')}
    pins = {}
    def add(tile, rows, model_path):
        inventory['tiles'].add(tile.lower())
        for row in rows:
            inventory['ids'].add(row['cityGmlId'])
            inventory['classes'].add(row['className'].lower())
            inventory['paths'].add(canonical(row[model_path]))
    for index_sha in worlds['modelIndexSha256s']:
        path = args.signed_indexes / index_sha / 'city-model-index.json'
        require(sha(path) == index_sha, 'signed WRP model index changed')
        for tile in read(path)['tiles']:
            add(tile['tile'], tile['models'], 'path')
        pins[f'signed:{index_sha[:12]}'] = index_sha
    for directory in args.reserved_mlod_root:
        for tile_folder in sorted(directory.iterdir()):
            path = tile_folder / 'manifest.json'
            if not path.is_file():
                continue
            add(tile_folder.name, read(path)['buildings'], 'nativeModelPath')
            pins[f'staged:{directory.parent.name}:{tile_folder.name}'] = sha(path)
    current = {'tiles': {args.tile.lower()}, 'ids': set(models),
               'classes': {row['className'].lower() for row in models.values()},
               'paths': {canonical(row['nativeModelPath']) for row in models.values()}}
    require(all(len(current[key]) == len(models) for key in ('ids', 'classes', 'paths')), 'candidate identities, classes or paths repeat')
    overlap = {kind: sorted(current[kind] & existing) for kind, existing in inventory.items()}
    require(not any(overlap.values()), f'candidate has signed or staged dependencies in common: {overlap}')
    return {'reservedTiles': sorted(inventory['tiles']), 'checkedIndexes': pins, 'overlap': overlap}


def iter_xy(coordinates):
    if coordinates and isinstance(coordinates[0], (float, int)):
        yield coordinates[:2]
    else:
        for item in coordinates:
            yield from iter_xy(item)


def check_terrain(original, current, bounds, models):
    start_x, start_z, _, _ = bounds
    points = [point for model in models.values() for point in iter_xy(model['footprintUtm']['coordinates'])]
    east, north = zip(*points, strict=True)
    cells = [math.floor((min(east) - start_x) / 12) - 1, math.floor((min(north) - start_z) / 12) - 1,
             math.ceil((max(east) - start_x) / 12) + 1, math.ceil((max(north) - start_z) / 12) + 1]
    with original.open('rb') as old, current.open('rb') as new, \
            mmap.mmap(old.fileno(), 0, access=mmap.ACCESS_READ) as a, mmap.mmap(new.fileno(), 0, access=mmap.ACCESS_READ) as b:
        signature, land_x, land_z, grid, grid_north, step = struct.unpack_from('<4s4If', a)
        require(signature in (b'8WVR', b'0WZD', b'1WZD') and b[4:24] == a[4:24] and
                grid == grid_north and step * land_x / grid == 12 and land_x == land_z, 'editable WRP grids differ')
        west, south, east, north = cells
        require(0 <= west <= east < grid and 0 <= south <= north < grid, 'model footprint escaped native terrain')
        checked = 0
        for row in range(south, north + 1):
            offset = 24 + 4 * (row * grid + west)
            end = 24 + 4 * (row * grid + east + 1)
            require(a[offset:end] == b[offset:end], f'native triangle elevation changed in grid row {row}')
            checked += east - west + 1
    return {'gridStepMetres': 12, 'indicesInclusiveXZ': cells, 'identicalFloat32Vertices': checked}


def verify_reader(binary, geometry, expected):
    result = subprocess.run([binary, 'audit', geometry], check=True, capture_output=True, text=True)
    proof = json.loads(result.stdout)
    require(proof['valid'] == proof['requested'] == expected and not proof['invalid'] and
            proof['sourceGeometrySha256'] == sha(geometry), 'model source reader disagrees with staged geometry')
    return proof


def verify_proxies(args, placement, target, root):
    for source, output in ((placement, root / 'baseline-stock-plan'), (target, root / 'candidate-stock-plan')):
        subprocess.run([args.city_reader, 'model-plan', source, args.editable_wrp, args.stock_models, output], check=True)
    first, second = root / 'baseline-stock-plan', root / 'candidate-stock-plan'
    result = {filename: sha(first / filename) for filename in ('import-plan.json', 'models.tsv')}
    require(all(sha(second / filename) == expected for filename, expected in result.items()), 'proxy selection or placements changed')
    baseline = read(first / 'import-plan.json')
    require(baseline['source_wrp_sha256'] == args.editable_wrp_sha, 'proxy verification used other WRP bytes')
    return {'unchangedFilesSha256': result, 'identicalProxyRemovalIds': len(baseline['remove_ids']),
            'baselineReviewSha256': sha(first / 'review.json'), 'candidateReviewSha256': sha(second / 'review.json')}


def stage(args, root):
    base, mlod = args.geometry_root / args.tile, args.base_mlod_root / args.tile
    checkpoint = read(base / 'tile-state.json')
    ledger = read(mlod / 'mlod-tile-state.json')
    manifest_path = mlod / 'manifest.json'
    require(checkpoint['tile']['tile'] == ledger['tile'] == args.tile and set(checkpoint['sha256']) == SOURCE_FILES and
            checkpoint['sha256'] == ledger['inputFiles'] and ledger['sourceCheckpointSha256'] == sha(base / 'tile-state.json'),
            'baseline editable exports are pinned to other raw inputs')
    require(all(sha(base / filename) == digest for filename, digest in checkpoint['sha256'].items()), 'frozen model source changed')
    archive_sha = sha(args.archive_root / f'{args.tile}.zip')
    require(archive_sha == checkpoint['tile']['sourceSha256'] == ledger['sourceArchiveSha256'], 'official archive digest changed')
    require(sha(manifest_path) == ledger['files']['manifest.json'] and
            sha(mlod / 'cfgVehicles-city.hpp') == ledger['files']['cfgVehicles-city.hpp'], 'baseline MLOD manifest or classes changed')
    base_geo, base_places, baseline = read(base / 'geometry.json'), read(base / 'placements.json'), read(manifest_path)
    base_sha = checkpoint['sha256']['geometry.json']
    require(baseline['sourceGeometrySha256'] == base_sha, 'baseline manifest references other geometry')
    models = index(base_geo['buildings'], 'cityGmlId')
    placements = index(base_places['buildings'], 'id')
    old_mlods = index(baseline['buildings'], 'cityGmlId')
    require(models.keys() == placements.keys() == old_mlods.keys() and len(models) == ledger['models'], 'baseline input membership changed')
    replacements, pins, sources = select_replacements(args, base_sha)
    require(replacements.keys() <= models.keys(), 'candidate model missing from tile')
    batch_plan_path = args.geometry_root / 'batch-plan.json'
    terrain = read(batch_plan_path)
    require(sha(batch_plan_path) == sources['sourcePlanSha256'] and sha(args.original_wrp) == terrain['terrainWrpSha256'],
            'model reader used other terrain or source plan')
    world_proof = read(args.editable_world_proof)
    args.editable_wrp_sha = sha(args.editable_wrp)
    require(args.editable_wrp_sha == world_proof['editableWrpSha256'], 'editable reference WRP changed')
    spatial = check_terrain(args.original_wrp, args.editable_wrp, terrain['terrainBounds'], models)
    inventory = reserved_inventory(args, world_proof, models)
    reuse, updates = [], []
    for uid, original in models.items():
        row = placements[uid]
        native = old_mlods[uid]
        require(all(native[key] == original[key] for key in MODEL_KEYS) and
                all(row[key] == original[key] for key in ('name', 'className', 'dayzXYZ', 'footprintUtm', 'footprintBasis', 'interior')) and
                row['model'] == original['nativeModelPath'], f'baseline anchors or identities drifted: {uid}')
        old_file = mlod / native['file']
        require(not old_file.is_symlink() and sha(old_file) == native['sha256'] == ledger['files'][native['file']],
                f'baseline MLOD bytes changed: {uid}')
        if uid not in replacements:
            reuse.append((uid, native['file'], native['sha256']))
            continue
        label, candidate = replacements[uid]
        marker = lambda value: [mesh for mesh in value['visualSurfaces'] if mesh.get('kind') not in (None, 'interior_wall')]
        require(candidate.keys() == original.keys() and all(candidate[key] == original[key] for key in original.keys() - GEOMETRY_VARIANTS) and
                marker(candidate) == marker(original) and candidate['interior']['entrance'] == original['interior']['entrance'] and
                original['interior']['mode'] == 'entry_room' and candidate['interior']['mode'] == 'ground_floor',
                f'overlay would change a measured exterior, placement or door: {uid}')
        old_loot = len(original['interior']['lootSlots'])
        new_loot = len(candidate['interior']['lootSlots'])
        updates.append({'cityGmlId': uid, 'approval': label, 'nativeModelPath': candidate['nativeModelPath'],
                        'className': candidate['className'], 'dayzXYZ': candidate['dayzXYZ'], 'baseMlodFile': native['file'],
                        'baseMlodSha256': native['sha256'], 'oldLootSlots': old_loot, 'newLootSlots': new_loot,
                        'floorAreaM2': candidate['interior']['clearFloorAreaM2']})
    target = root / 'geometry' / args.tile
    target.mkdir(parents=True)
    merged_models = {uid: replacements[uid][1] if uid in replacements else row for uid, row in models.items()}
    merged_places = copy.deepcopy(base_places)
    for row in merged_places['buildings']:
        if row['id'] in replacements:
            row['interior'] = replacements[row['id']][1]['interior']
    coverage = read(base / 'coverage.json')
    counts = coverage['counts']
    counts['fullGroundFloorCandidates'] += len(updates)
    counts['localizedEntryRoomCandidates'] -= len(updates)
    counts['lootSlots'] += sum(row['newLootSlots'] - row['oldLootSlots'] for row in updates)
    save(target / 'geometry.json', {**base_geo, 'buildings': list(merged_models.values())})
    save(target / 'placements.json', merged_places)
    save(target / 'coverage.json', coverage)
    shutil.copyfile(base / 'identities.jsonl', target / 'identities.jsonl')
    require(sha(target / 'identities.jsonl') == checkpoint['sha256']['identities.jsonl'], 'identity bytes changed during staging')
    derived = {name: sha(target / name) for name in sorted(SOURCE_FILES)}
    checkpoint['tile']['counts'] = counts
    save(target / 'tile-state.json', {**checkpoint, 'sha256': derived})
    overlay = root / 'replacement-only-geometry.json'
    save(overlay, {**base_geo, 'buildings': [row for uid,row in merged_models.items() if uid in replacements]})
    with (root / 'unchanged-mlods.tsv').open('x') as stream:
        writer = csv.writer(stream, delimiter='\t', lineterminator='\n')
        writer.writerow(['cityGmlId', 'relativeBaseFile', 'sha256'])
        writer.writerows(reuse)
    reloaded = index(read(target / 'geometry.json')['buildings'], 'cityGmlId')
    require(reloaded == merged_models and list(reloaded) == list(models) and
            all(reloaded[uid] == models[uid] for uid, *_ in reuse), 'unchanged source model records were mutated')
    require(read(target / 'placements.json') == merged_places and
            all({key: row[key] for key in row if key != 'interior'} ==
                {key: placements[row['id']][key] for key in row if key != 'interior'} for row in merged_places['buildings']),
            'placement records changed outside interiors')
    reader = verify_reader(args.mlod_reader, target / 'geometry.json', len(models))
    overlay_proof = verify_reader(args.mlod_reader, overlay, len(replacements))
    proxies = verify_proxies(args, base / 'placements.json', target / 'placements.json', root)
    result = {'format': 'berlin-audited-combined-floor-source-1', 'tile': args.tile, 'baselineSource': sources,
              'baselineGeometrySha256': base_sha, 'officialArchiveSha256': archive_sha,
              'baselineMlodLedgerSha256': sha(mlod / 'mlod-tile-state.json'), 'baselineMlodManifestSha256': sha(manifest_path),
              'roofAndPriorApprovals': pins, 'oldTerrainWrpSha256': terrain['terrainWrpSha256'],
              'editableWrpSha256': args.editable_wrp_sha, 'editableWorldProofSha256': sha(args.editable_world_proof),
              'baselineClassesSha256': ledger['files']['cfgVehicles-city.hpp'], 'nativeGroundCompatibility': spatial,
              'worldAndQueueCompatibility': inventory, 'stockProxyCompatibility': proxies,
              'baselineModels': len(models), 'unchangedModels': len(reuse), 'approvedReplacementModels': len(updates),
              'positiveReplacements': updates, 'derivedInputsSha256': derived,
              'derivedTileStateSha256': sha(target / 'tile-state.json'), 'unchangedMlodLedgerSha256': sha(root / 'unchanged-mlods.tsv'),
              'replacementOnlyGeometrySha256': sha(overlay), 'combinedReaderCheck': reader, 'replacementReaderCheck': overlay_proof,
              'readerHashes': {'mlod': sha(args.mlod_reader), 'city': sha(args.city_reader)},
              'stageScriptSha256': sha(Path(__file__)),
              'status': f'Source and placement-readback verified; {len(updates)} editable exports and native compilation pending.'}
    save(root / 'proof.json', result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tile')
    for name in ('geometry-root', 'archive-root', 'base-mlod-root', 'prior-proof', 'prior-run', 'roof-proof', 'roof-run',
                 'signed-indexes', 'original-wrp', 'editable-wrp', 'editable-world-proof', 'mlod-reader', 'city-reader',
                 'stock-models', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--reserved-mlod-root', action='append', type=Path, default=[])
    args = parser.parse_args()
    require(not args.output.exists(), 'destination already exists')
    with TemporaryDirectory(prefix='.unsealed-cohort-', dir=args.output.parent) as temp:
        root = Path(temp) / args.output.name
        root.mkdir()
        proof = stage(args, root)
        root.rename(args.output)
    print(json.dumps({key: proof[key] for key in ('tile', 'baselineModels', 'approvedReplacementModels', 'unchangedModels',
                                                    'derivedInputsSha256', 'stockProxyCompatibility', 'nativeGroundCompatibility')}, indent=2))


if __name__ == '__main__':
    main()
