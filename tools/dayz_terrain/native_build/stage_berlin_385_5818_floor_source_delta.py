#!/usr/bin/env python3
"""Stage the sealed 385_5818 source-only MLOD delta by independent Btrfs reflink."""

from collections import Counter, defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

TILE = 'LoD2_385_5818'
INDEX_SHA = 'ce2b810b5099d06b781953d00bc87f8ba0ce231051f52c96108632ce4a578f2e'
VARIANTS = {'interior', 'collisionComponents', 'collisionLimits', 'visualSurfaces', 'roadway'}
MODEL_KEYS = ('name', 'cityGmlId', 'tile', 'dayzXYZ', 'originUtm', 'className', 'nativeModelPath')


def require(flag, message):
    if not flag:
        raise ValueError(message)


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def read(path, digest=None):
    raw = path.read_bytes()
    require(digest is None or hashlib.sha256(raw).hexdigest() == digest, f'Changed source {path}')
    return json.loads(raw)


def write(path, data):
    with path.open('x') as stream:
        json.dump(data, stream, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
        stream.write('\n')
    return sha(path)


def index(rows, field='cityGmlId'):
    map_by_id = {row[field]: row for row in rows}
    require(len(map_by_id) == len(rows), f'Duplicate {field}')
    return map_by_id


def normalized(path):
    return path.replace('\\', '/').lower()


def points(geometry):
    if isinstance(geometry[0], (float, int)):
        yield geometry
    else:
        for component in geometry:
            yield from points(component)


def compare_ground(before, after, frame, placements):
    vertices = [xy for row in placements for xy in points(row['footprintUtm']['coordinates'])]
    x, y = zip(*vertices, strict=True)
    with before.open('rb') as a, after.open('rb') as b:
        h = a.read(24)
        require(h == b.read(24), 'The terrain headers differ')
        sig, land_x, land_y, wide, high, land_size = struct.unpack('<4s4If', h)
        require(sig in (b'8WVR', b'0WZD', b'1WZD') and wide == high == 4096
                and land_x == land_y and land_size * land_x / wide == 12,
                'Unexpected city world grid')
        start_x = math.floor((min(x) - frame[0]) / 12) - 2
        end_x = math.ceil((max(x) - frame[0]) / 12) + 2
        start_y = math.floor((min(y) - frame[1]) / 12) - 2
        end_y = math.ceil((max(y) - frame[1]) / 12) + 2
        require(0 <= start_x < end_x < wide and 0 <= start_y < end_y < high, 'Tile outside city height grid')
        for row in range(start_y, end_y + 1):
            offset = 24 + 4 * (row * wide + start_x)
            count = 4 * (end_x - start_x + 1)
            first, second = os.pread(a.fileno(), count, offset), os.pread(b.fileno(), count, offset)
            require(len(first) == count and first == second, f'Changed native triangle heights at row {row}')
    return {'footprintsChecked': len(placements), 'stepM': 12, 'indicesInclusiveXZ': [start_x, start_y, end_x, end_y],
            'exactFloat32Vertices': (end_x - start_x + 1) * (end_y - start_y + 1),
            'fullWrpDigestsRecomputedForThisRead': False}


def stage(project, root):
    helpers = project / 'MAP/tools/dayz_terrain/dayz_assets/full_floor_audit'
    sys.path.insert(0, str(helpers))
    from stage_cohort_mlods import interiors_match

    test = project / 'test-prep'
    staging = project / 'staging'
    source_base = staging / 'whole-city-geometry-alkis-v2'
    checkpoint_path = source_base / TILE / 'tile-state.json'
    source = checkpoint_path.parent
    base = staging / 'whole-city-mlod-alkis-v2-visual-corner' / TILE
    base_ledger = read(base / 'mlod-tile-state.json')
    frozen = read(checkpoint_path, base_ledger['sourceCheckpointSha256'])
    require(base_ledger['inputFiles'] == frozen['sha256'] and base_ledger['tile'] == TILE
            and base_ledger['sourceArchiveSha256'] == frozen['tile']['sourceSha256'],
            'Base editable models are bound to different geometry')
    base_geo = read(source / 'geometry.json', frozen['sha256']['geometry.json'])
    base_places = read(source / 'placements.json', frozen['sha256']['placements.json'])
    coverage = read(source / 'coverage.json', frozen['sha256']['coverage.json'])
    manifest = read(base / 'manifest.json', base_ledger['files']['manifest.json'])
    require(manifest['sourceGeometrySha256'] == frozen['sha256']['geometry.json'], 'Base manifest uses other geometry')
    old = index(manifest['buildings'])
    geo = index(base_geo['buildings'])
    places = index(base_places['buildings'], 'id')
    require(old.keys() == geo.keys() == places.keys() and len(old) == base_ledger['models'] == 784,
            'Base class, model or anchor roster is incomplete')

    indexed_path = test / 'berlin-floor-coverage-ledger.JzZYIg/editable-model-export-index.json'
    approvals = {uid: row for uid, row in read(indexed_path, INDEX_SHA)['buildings'].items() if row['tile'] == TILE}
    require(approvals.keys() <= old.keys() and Counter(row['cohort'] for row in approvals.values())
            == {'primary-172-358': 56, 'roof-172-358-initial': 91}, 'Unexpected tile approval set')
    alternate = {}
    evidence = {}
    for location in sorted({row['manifest'] for row in approvals.values()}):
        path = Path(location)
        accepted = {uid: row for uid, row in approvals.items() if row['manifest'] == location}
        first = next(iter(accepted.values()))
        require(all(row['manifestSha256'] == first['manifestSha256'] and
                    row['sourceGeometrySha256'] == first['sourceGeometrySha256'] for row in accepted.values()),
                'A source manifest has inconsistent index bindings')
        listing = read(path, first['manifestSha256'])
        require({key: value for key, value in listing.items() if key not in ('buildings', 'sourceGeometrySha256')}
                == {key: value for key, value in manifest.items() if key not in ('buildings', 'sourceGeometrySha256')}
                and listing['sourceGeometrySha256'] == first['sourceGeometrySha256'], 'Editable manifest uses a different map frame')
        replacement_source = (test / 'berlin-classified-entry-room-sweep.7yRZlT/entry-room-sweep' / TILE / 'geometry.json'
                              if first['cohort'] == 'primary-172-358' else path.parent.parent / 'geometry.json')
        replacements = read(replacement_source, first['sourceGeometrySha256'])
        replacement_geo = index(replacements['buildings'])
        replacement_models = index(listing['buildings'])
        require(accepted.keys() == replacement_models.keys() and accepted.keys() <= replacement_geo.keys(),
                'Actual editable replacement membership differs from verified export index')
        for uid, row in accepted.items():
            previous, candidate = geo[uid], replacement_geo[uid]
            model = replacement_models[uid]
            marker = lambda value: [mesh for mesh in value['visualSurfaces'] if mesh.get('kind') not in (None, 'interior_wall')]
            require(previous.keys() == candidate.keys() and
                    all(candidate[key] == previous[key] for key in previous.keys() - VARIANTS)
                    and marker(candidate) == marker(previous)
                    and previous['interior']['mode'] == 'entry_room' and candidate['interior']['mode'] == 'ground_floor'
                    and candidate['interior']['entrance'] == previous['interior']['entrance'],
                    f'Measured exterior, door or anchor changed for {uid}')
            require(model['file'] == row['file'] == old[uid]['file'] and model['sha256'] == row['p3dSha256'] != old[uid]['sha256']
                    and model['dayzXYZ'] == row['dayzXYZ'] and model['nativeModelPath'] == row['nativeModelPath']
                    and interiors_match(model['interior'], candidate['interior']),
                    f'Exported building identity or floor evidence differs for {uid}')
            alternate[uid] = candidate, model, path.parent
        evidence[first['cohort']] = {'models': len(accepted), 'manifestSha256': first['manifestSha256'],
                                     'sourceGeometrySha256': first['sourceGeometrySha256']}

    world = test / 'berlin-havel26-nine-floors-combined.eamwtV/combined-world'
    world_proof = read(world / 'verified-world.json')
    world_names = world / 'world-models.txt'
    require(sha(world_names) == world_proof['worldModelsSha256'] and not any(
        TILE.lower() in shard['tiles'] for shard in world_proof['signedTileIndexes']), 'Tile already in the signed set or world roster changed')
    paths = {normalized(row['nativeModelPath']) for row in old.values()}
    require(len(paths) == len(old) and not paths & {normalized(p) for p in world_names.read_text().splitlines()},
            'City model path already placed in Havel-26')
    terrain_plan = read(source_base / 'batch-plan.json')
    ground = compare_ground(staging / 'potsdamer-native-composition/berlinfull.wrp', world / 'berlinfull.wrp',
                            terrain_plan['terrainBounds'], places.values())

    geometry = root / 'geometry' / TILE
    geometry.mkdir(parents=True)
    model_out = root / 'mlods' / TILE
    (model_out / 'models').mkdir(parents=True)
    cohort_paths = defaultdict(list)
    selected = []
    neutral = []
    additions = 0
    for uid, previous in geo.items():
        anchor = places[uid]
        before = old[uid]
        candidate, model, directory = alternate.get(uid, (previous, before, base))
        require(all(previous[key] == candidate[key] == before[key] == model[key] for key in MODEL_KEYS)
                and anchor['dayzXYZ'] == model['dayzXYZ'] and anchor['className'] == model['className']
                and anchor['name'] == model['name'] and anchor['model'] == model['nativeModelPath']
                and anchor['footprintUtm'] == previous['footprintUtm']
                and anchor['footprintBasis'] == previous['footprintBasis']
                and before['sha256'] == base_ledger['files'][before['file']]
                and model['file'] == f"models/{model['name']}.p3d", f'Base/overlay anchor or file changed for {uid}')
        reference = directory / model['file']
        require(reference.is_file() and not reference.is_symlink(), f'Missing editable model for {uid}')
        cohort_paths[directory].append(reference)
        selected.append(model)
        if uid not in alternate:
            neutral.append(uid)
            continue
        additions += len(candidate['interior']['lootSlots']) - len(previous['interior']['lootSlots'])
        geo[uid] = candidate
        places[uid] = {**anchor, 'interior': candidate['interior']}

    def clone_files(sources, destination):
        subprocess.run(['cp', '--reflink=always', '--target-directory', destination, '--', *sources], check=True)

    for refs in cohort_paths.values():
        clone_files(refs, model_out / 'models')
    file_hashes = {model['file']: model['sha256'] for model in selected}
    for path in ('cfgVehicles-city.hpp', 'template-names.csv', 'terrain-builder-pilot.txt'):
        require(sha(base / path) == base_ledger['files'][path], f'Changed metadata source {path}')
        clone_files([base / path], model_out)
        file_hashes[path] = base_ledger['files'][path]
    require(len(file_hashes) - 3 == len(old) == sum(len(refs) for refs in cohort_paths.values())
            and len(list((model_out / 'models').iterdir())) == len(old), 'Editable file roster changed in reflink staging')
    byte_samples = {}
    for directory, refs in cohort_paths.items():
        for ref in (refs[0], refs[-1]):
            local = model_out / 'models' / ref.name
            require(not local.samefile(ref) and sha(local) == sha(ref) == file_hashes[f'models/{ref.name}'],
                    f'Failed sampled reflink byte comparison: {ref.name}')
            byte_samples[str(ref)] = file_hashes[f'models/{ref.name}']

    local_inputs = {'geometry.json': write(geometry / 'geometry.json', {**base_geo, 'buildings': list(geo.values())}),
                    'placements.json': write(geometry / 'placements.json', {**base_places, 'buildings': list(places.values())})}
    counts = coverage['counts']
    counts['fullGroundFloorCandidates'] += len(alternate)
    counts['localizedEntryRoomCandidates'] -= len(alternate)
    counts['lootSlots'] += additions
    local_inputs['coverage.json'] = write(geometry / 'coverage.json', coverage)
    clone_files([source / 'identities.jsonl'], geometry)
    local_inputs['identities.jsonl'] = sha(geometry / 'identities.jsonl')
    require(local_inputs['identities.jsonl'] == frozen['sha256']['identities.jsonl'], 'City identity manifest changed')
    tile_state = write(geometry / 'tile-state.json', {**frozen, 'sha256': local_inputs, 'tile': {**frozen['tile'], 'counts': counts}})
    file_hashes['manifest.json'] = write(model_out / 'manifest.json', {**manifest, 'buildings': selected,
                                                       'sourceGeometrySha256': local_inputs['geometry.json']})
    local_ledger = write(model_out / 'mlod-tile-state.json', {**base_ledger, 'files': file_hashes, 'inputFiles': local_inputs,
                                                               'sourceCheckpointSha256': tile_state})
    result = {'format': 'berlin-385-5818-editable-floor-source-delta-1', 'tile': TILE,
              'baseCheckpointSha256': base_ledger['sourceCheckpointSha256'],
              'baseManifestSha256': base_ledger['files']['manifest.json'], 'approvedExportIndexSha256': INDEX_SHA,
              'existingModels': len(old), 'replacementModels': len(alternate), 'unchangedBytePinnedModels': len(neutral),
              'exactAnchorsUnchanged': len(old), 'replacementSources': evidence, 'sourceIssuesHeld': base_ledger['sourceIssues'],
              'newSourceLootSlots': additions, 'stagedGeometryInputsSha256': local_inputs, 'outManifestSha256': file_hashes['manifest.json'],
              'outMlodTileStateSha256': local_ledger, 'p3dReflinkByteSamples': byte_samples,
              'havel26WorldProofSha256': sha(world / 'verified-world.json'),
              'havel26WorldModelRosterSha256': world_proof['worldModelsSha256'], 'pathsAlreadyInHavel26': 0,
              'terrainSourceWrpSha256FromPlan': terrain_plan['terrainWrpSha256'],
              'havel26EditableWrpSha256FromProof': world_proof['editableWrpSha256'],
              'exactLocalTerrainReadback': ground,
              'stockProxySearchPending': True, 'nativeModelAndWorldReadbackPending': True}
    digest = write(root / 'source-delta-proof.json', result)
    print(json.dumps({'receiptSha256': digest, **result}, indent=2, sort_keys=True))


if __name__ == '__main__':
    project, output = (Path(arg).resolve() for arg in sys.argv[1:])
    require(not output.exists(), f'Won’t replace existing output: {output}')
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        payload = Path(tmp) / 'candidate'
        payload.mkdir()
        stage(project, payload)
        payload.rename(output)
