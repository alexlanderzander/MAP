#!/usr/bin/env python3
"""Bind a small diagnostic loot source to the signed Havel-26 world and model identities."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from package_catalog import BuildError, read_json, require_new, write_json
from verify_city_wrp import canonical, digest, require


NORTH = 'lod2_384_5818'
SOUTH = 'lod2_384_5810'
REHEARSAL_BATCH = 'placements-0008.json'
SELECTED_BATCH = 'placements-0001.json'


def native_models(world, tile, stage, package):
    group, = (g for g in world['signedTileIndexes'] if tile in g['tiles'])
    key = group['index']['sha256']
    path = stage/'dependency-artifacts/by-index'/key/'city-model-index.json'
    require(digest(path) == key and package['archives_sha256'][f'berlin_city_{tile}.pbo'] == group['tiles'][tile]['archiveSha256'],
            f'Wrong signed dependency for {tile}')
    models, = (row['models'] for row in read_json(path)['tiles'] if row['tile'] == tile)
    indexed = {row['cityGmlId']: row for row in models}
    require(len(indexed) == len(models) == group['tiles'][tile]['models'], f'Repeated signed model identity in {tile}')
    return indexed, key


def scope(args):
    world_file = args.world/'verified-world.json'
    candidate_file = args.world/'combined-candidate-proof.json'
    world, candidate = read_json(world_file), read_json(candidate_file)
    package_file = args.release/'package/package-proof.json'
    package, signed = read_json(package_file), read_json(args.release/'offline-diagnostic-package-proof.json')
    require(signed['format'] == 'berlin-havel26-nine-floors-offline-diagnostic-package-1'
            and signed['diagnosticOnly'] and not signed['releaseApproval'] and not signed['nativeGameRun']
            and signed['packageProofSha256'] == digest(package_file)
            and signed['verifiedCombinedCandidateProofSha256'] == digest(candidate_file)
            and signed['verifiedSignedArchives'] == len(package['archives_sha256']) == 27
            and signed['editableWrpSha256'] == world['editableWrpSha256'] == candidate['combinedEditableWrpSha256']
            and signed['bakedWrpSha256'] == package['wrp_sha256']
            and candidate['combinedWorldProofSha256'] == digest(world_file)
            and digest(args.stage/'dependency-artifacts/verified-world.json') == digest(world_file),
            'The signed diagnostic package does not match the combined editable Havel-26 stage')
    return world, candidate, package


def create(args):
    require_new(args.output)
    world, candidate, package = scope(args)
    north_models, north_index = native_models(world, NORTH, args.stage, package)
    south_models, south_index = native_models(world, SOUTH, args.stage, package)
    readback = args.world/'placement-readback.json'
    require(digest(readback) == world['mergedCityPlacementReadbackSha256'], 'Changed combined placement readback')
    north_places = {row['cityGmlId']: row for row in read_json(readback)['appendedModelPlacements']}
    manifest_path = args.rehearsal_loot/'placement-batches.json'
    manifest = read_json(manifest_path)
    source = args.rehearsal_loot/REHEARSAL_BATCH
    batch, = [row for row in manifest['batches'] if row['placements'] == REHEARSAL_BATCH]
    require(digest(manifest_path) == candidate['remainingStreetAndLootSource']['verifiedRehearsalLootManifestSha256']
            and digest(source) == batch['sha256'], 'The chosen Charlottenburg source batch differs from the verified world')
    north = read_json(source)['buildings']
    for row in north:
        uid = row['id']
        name = canonical(row['model'])
        place = north_places[uid]
        require(name == north_models[uid]['path'] == place['name']
                and row['dayzXYZ'] == place['requestedDayzXYZ']
                and north_models[uid]['className'] == 'Land_'+row['name'],
                f'Charlottenburg loot source differs from its signed model or placed origin: {uid}')
    ready = read_json(args.floor_ready)
    floors = read_json(args.floor_mlod_manifest)['buildings']
    require(digest(args.floor_mlod_manifest) == ready['auditedDeltaMlodManifestSha256']
            and set(ready['replacementModels']) == {row['cityGmlId'] for row in floors},
            'The surveyed floor loot manifest does not match the nine verified revisions')
    south = []
    for floor in floors:
        uid, name = floor['cityGmlId'], canonical(floor['nativeModelPath'])
        place = candidate['updatedFloorsWithPreservedRecords'][name]
        old = ready['replacementModels'][uid]
        require(name == south_models[uid]['path'] and floor['sha256'] == south_models[uid]['mlodSha256']
                and floor['className'] == south_models[uid]['className'] == 'Land_'+floor['name']
                and floor['interior']['mode'] == 'ground_floor'
                and place['wrpId'] == old['wrpId'] and place['dayzXYZ'] == old['actualAnchorDayzXYZ']
                and all(abs(a-b) <= .002 for a,b in zip(floor['dayzXYZ'], place['dayzXYZ'], strict=True))
                and len(floor['interior']['lootSlots']) == old['newLootSlots'],
                f'Revised floor source does not match its signed model, anchor or surveyed loot slots: {uid}')
        south.append({'id': uid, 'model': floor['nativeModelPath'], 'name': floor['name'], 'dayzXYZ': floor['dayzXYZ'],
                      'interior': {'lootSlots': [{key: slot[key] for key in ('id','dayzXYZ')}
                                                 for slot in floor['interior']['lootSlots']]}})
    buildings = north+south
    positions = [slot for row in buildings for slot in row['interior']['lootSlots']]
    require(len(north) == batch['buildings'] == 172 and len(south) == 9 and len(buildings) == len({row['id'] for row in buildings})
            and len(positions) == len({row['id'] for row in positions}) == batch['floorPoints']+1375 == 5432,
            'Focused diagnostic source contains changed counts or duplicate building/slot IDs')
    with TemporaryDirectory(prefix='.havel26-offline-loot-',dir=args.output.parent) as temp:
        target = Path(temp)/'source'
        target.mkdir()
        selected = target/SELECTED_BATCH
        write_json(selected, {'world':'berlinfull', 'buildings':buildings})
        batch_manifest = target/'placement-batches.json'
        write_json(batch_manifest, {'format':'berlin-loot-placement-batches-1', 'world':'berlinfull',
                                    'sources': [{'path':str(path), 'sha256':digest(path)}
                                                for path in (source,args.floor_mlod_manifest)],
                                    'buildings':len(buildings), 'floorPoints':len(positions),
                                    'batches':[{'placements':SELECTED_BATCH,'sha256':digest(selected),
                                                'buildings':len(buildings),'floorPoints':len(positions)}]})
        write_json(target/'focused-source-proof.json', {
            'format':'berlin-havel26-signed-offline-survival-source-1', 'scope':'Isolated geometry/loot diagnostic source fixture',
            'diagnosticOnly':True, 'releaseApproval':False, 'nativeGameRun':False,
            'combinedCandidateProofSha256':digest(args.world/'combined-candidate-proof.json'),
            'editableWrpSha256':world['editableWrpSha256'], 'bakedWrpSha256':package['wrp_sha256'],
            'terrainPboSha256':package['archives_sha256']['berlinfull.pbo'],
            'packageProofSha256':digest(args.release/'package/package-proof.json'),
            'northSignedModelIndexSha256':north_index, 'southSignedModelIndexSha256':south_index,
            'northSourceSha256':digest(source), 'southSourceSha256':digest(args.floor_mlod_manifest),
            'northBuildings':len(north),'northFloorPoints':batch['floorPoints'], 'southBuildings':len(south),'southFloorPoints':1375,
            'mergedBatchManifestSha256':digest(batch_manifest), 'mergedPlacementBatchSha256':digest(selected),
        })
        require_new(args.output)
        target.rename(args.output)
    print(args.output/'focused-source-proof.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('world','release','stage','rehearsal-loot','floor-ready','floor-mlod-manifest','output'):
        parser.add_argument('--'+field, type=lambda path: Path(path).resolve(), required=True)
    try:
        create(parser.parse_args())
    except (BuildError, KeyError, OSError, TypeError, ValueError, StopIteration) as error:
        parser.exit(1, f'Havel-26 offline survival source: {error}\n')


if __name__ == '__main__':
    main()
