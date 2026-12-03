#!/usr/bin/env python3
"""Bind the Charlottenburg rehearsal and signed Havel floors to one diagnostic WRP."""

import argparse
from hashlib import sha256
from mmap import mmap, ACCESS_READ
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from compose_havel_signed_city import inspect_composition, original_signed_tiles, signed_group, verified_havel_source
from package_catalog import BuildError, CITY, command, model_paths, read_json, require_new, write_json
from stage_havel25_floor_replacement import reflink, verify_delta, verify_placement_centres
from verify_city_wrp import IDENTITY, digest, objects, prefix_end, require


NORTH = 'lod2_384_5818'
SOUTH = 'lod2_384_5810'


def verify_rehearsal(args, base, terrain, base_sha):
    report = args.rehearsal / 'proof.json'
    bindings = args.rehearsal / 'placement-readback.json'
    listing = args.rehearsal / 'world-models.txt'
    candidate = args.rehearsal / 'berlinfull-rehearsal.wrp'
    proof, readback = read_json(report), read_json(bindings)
    north_group, north_models = signed_group(args.north)
    require(proof['format'] == 'berlin-5818-editable-placement-rehearsal-1'
            and proof['sourceWorldReceiptSha256'] == base_sha
            and proof['sourceWrpSha256'] == base['editableWrpSha256']
            and proof['terrainAndMaterialPrefixSha256'] == base['terrainAndMaterialPrefixSha256']
            and proof['signedGroup'] == north_group and sorted(north_group['tiles']) == [NORTH]
            and len(north_models) == proof['appendedSignedBuildings'] == 713
            and proof['placementReadbackSha256'] == digest(bindings)
            and proof['worldModelsSha256'] == digest(listing)
            and proof['rehearsalWrpSha256'] == digest(candidate)
            and proof['streetAndInfrastructureIntegrationPending'] is True,
            'Charlottenburg rehearsal or exact source binding changed')
    added = {row['name']: {'id': row['cityGmlId'], 'dayzXYZ': row['requestedDayzXYZ']}
             for row in readback['appendedModelPlacements']}
    retired = {row['id']: row for row in readback['retiredStockRecords']}
    require(added.keys() == north_models.keys() and len(retired) == proof['retiredStockRecords'] == 252,
            'Charlottenburg model or stock-retirement count changed')
    replay = inspect_composition(args.world/'berlinfull.wrp', candidate, terrain, base, retired,
                                 added.copy(), north_models.copy(), args.rehearsal/'signed-model-root')
    require(replay == readback and replay['preservedObjectCountExact'] == proof['preservedOriginalObjectsExact'] == 300116
            and proof['editableObjects'] == replay['preservedObjectCountExact'] + len(added) == 300829,
            'Replayed terrain, placement or stock checks differ from the original rehearsal')
    return proof, report, readback, bindings, listing, candidate, north_group


def verify_floor_package(args, base, workspace):
    floors = args.floor_run
    ready = floors/'floor-native-ready.json'
    newer = floors/'replacement-package'
    replacement = read_json(newer/'replacement-proof.json')
    newer_package = read_json(newer/'package-proof.json')
    archive, artifact, _, old_proof, old_sha, new_sha, _, _, changed = verify_delta(
        argparse.Namespace(ready=ready, signed=floors/'native-signed-floor-tile', base=args.previous_package))
    south_group, _ = signed_group(floors/'native-signed-floor-tile')
    prior, = [group for group in base['signedTileIndexes'] if SOUTH in group['tiles']]
    require(list(prior['tiles']) == list(south_group['tiles']) == [SOUTH]
            and prior['index']['sha256'] == old_sha and south_group['index']['sha256'] == new_sha
            and prior['tiles'][SOUTH]['archiveSha256'] == old_proof['archives_sha256'][archive]
            and base['editableWrpSha256'] == read_json(ready)['editableWrpSha256']
            and replacement['format'] == 'berlin-havel25-floor-replacement-package-1'
            and replacement['basePackageProofSha256'] == digest(args.previous_package/'package-proof.json')
            and replacement['readinessSha256'] == digest(ready)
            and replacement['newSignedTileProofSha256'] == south_group['signedShardProof']['sha256']
            and replacement['replacementArchive'] == archive
            and replacement['replacementArchiveSha256'] == south_group['tiles'][SOUTH]['archiveSha256'] == digest(artifact)
            and replacement['replacedModels'] == changed
            and replacement['resultPackageProofSha256'] == digest(newer/'package-proof.json')
            and replacement['unchangedWrpSha256'] == newer_package['wrp_sha256'] == old_proof['wrp_sha256']
            and newer_package['archives_sha256'] == {**old_proof['archives_sha256'], archive: digest(artifact)}
            and newer_package['native_model_count'] == old_proof['native_model_count'],
            'The Havel-25 signed replacement does not preserve the accepted package and WRP')
    prior_archive = args.previous_package/'release/@BerlinFull/addons'/archive
    require(digest(prior_archive) == old_proof['archives_sha256'][archive], 'Changed accepted 5810 archive')
    centres = verify_placement_centres(args.dayzmake, prior_archive, artifact, changed, workspace/'centres')
    return prior, south_group, centres, artifact, replacement, digest(newer/'replacement-proof.json')


def verify_combined_placements(wrp, source_path, base, centres, city, listing):
    known = source_path/'city-placement-readback.json'
    require(digest(known) == base['mergedCityPlacementReadbackSha256'], 'Changed source Havel placement readback')
    reviewed = {row['name']: row for row in read_json(known)['appendedModelPlacements'] if row['name'] in centres}
    require(reviewed.keys() == centres.keys() and len(centres) == 9, 'Floor paths are missing their Havel-25 placement proof')
    preserved, observed_city = {}, set()
    count = 0
    with wrp.open('rb') as stream, mmap(stream.fileno(),0,access=ACCESS_READ) as data:
        for uid, name, pose, raw in objects(data, prefix_end(data)):
            count += 1
            if name.startswith(CITY+'/'):
                require(name not in observed_city, f'Repeated native city placement: {name}')
                observed_city.add(name)
            if name not in reviewed:
                continue
            row = reviewed[name]
            anchor = [coord-centre for coord, centre in zip(pose[9:], centres[name], strict=True)]
            require(uid == row['wrpId'] and pose[:9] == IDENTITY and anchor == row['restoredOriginDayzXYZ']
                    and row['cityGmlId'] == city[name]['cityGmlId'], f'Updated floor moved from its original WRP anchor: {name}')
            preserved[name] = {'wrpId': uid, 'dayzXYZ': anchor, 'rawRecordSha256': sha256(raw).hexdigest()}
    listed = {path for path in model_paths(listing) if path.startswith(CITY+'/')}
    require(count == 300829 and preserved.keys() == reviewed.keys() and observed_city == listed == city.keys(),
            'Combined editable WRP contains missing, unbound, or extra native city placements')
    return preserved


def verify_source_holds(args, base, rehearsal, rehearsal_proof):
    street, loot = read_json(args.street_proof), read_json(args.loot/'proof.json')
    batches = args.loot/'placement-batches.json'
    batch_manifest = read_json(batches)
    require(street['format'] == 'berlin-5818-combined-street-source-1'
            and street['terrainSha256'] == base['editableWrpSha256']
            and street['sourceSurfaceOutputSha256'] == digest(args.street_surfaces)
            and street['worldModified'] is False
            and loot['format'] == 'berlin-5818-editable-placement-rehearsal-loot-1'
            and loot['placementProofSha256'] == digest(rehearsal_proof)
            and loot['placementReadbackSha256'] == rehearsal['placementReadbackSha256']
            and loot['rehearsalWrpSha256'] == rehearsal['rehearsalWrpSha256']
            and loot['batchManifestSha256'] == digest(batches)
            and len(batch_manifest['batches']) == loot['batchCount']
            and batch_manifest['buildings'] == loot['buildingCount']
            and batch_manifest['floorPoints'] == loot['floorPointCount']
            and all(Path(row['placements']).name == row['placements']
                    and digest(args.loot/row['placements']) == row['sha256'] for row in batch_manifest['batches']),
            'The retained road holds or loot source batches no longer bind to the exact map geometry')
    return {'streetSourceProofSha256': digest(args.street_proof), 'streetSurfaceSourceSha256': digest(args.street_surfaces),
            'pendingRoadSurfaceModels': street['nativeSurfaceMeshes'],
            'pendingSidewalkHolds': street['sidewalkHoldsIncludingSeparatelyVerifiedDuplicate'],
            'deferredSidewalkRetirements': street['deferredSourceRetirements'],
            'unplacedInfrastructureRecordsByReason': rehearsal['sourceCoverageHoldsByReason'],
            'verifiedRehearsalLootManifestSha256': digest(batches), 'rehearsalLootBuildings': loot['buildingCount'],
            'rehearsalLootFloorPoints': loot['floorPointCount'], 'lootRuntimeMerged': False}


def seal(args):
    require_new(args.output)
    base, terrain, base_sha, _, asset_proof, seed_pins = verified_havel_source(args.world, args.asset_base)
    rehearsal, rehearsal_proof, _, readback, listing, wrp, north = verify_rehearsal(args, base, terrain, base_sha)
    holds = verify_source_holds(args, base, rehearsal, rehearsal_proof)
    with TemporaryDirectory(prefix='.havel26-floor-candidate-', dir=args.output.parent) as temp:
        workspace = Path(temp)
        earlier, south, centres, south_archive, replacement, replacement_sha = verify_floor_package(args, base, workspace)
        signed = [south if group == earlier else group for group in base['signedTileIndexes']] + [north]
        pins = [group['index']['sha256'] for group in signed]
        combined = {'signedTileIndexes': signed, 'modelIndexSha256s': pins}
        city, tiles = original_signed_tiles(combined)
        require(len(tiles) == 26 and len(city) == 11147 and len(set(pins)) == len(pins)
                and all(len({row[key] for row in city.values()}) == len(city) for key in ('className','cityGmlId')),
                'Combined Havel model indexes have repeated paths, IDs, classes or tile assignments')
        preserved = verify_combined_placements(wrp, args.world, base, centres, city, listing)
        key, = sorted((args.previous_package/'release/@BerlinFull/keys').glob('*.bikey'))
        north_archive = args.north/'verified'/f'berlin_city_{NORTH}.pbo'
        for archive in (north_archive, south_archive):
            signature = archive.with_name(f'{archive.name}.{key.stem}.bisign')
            command(args.dayzmake,'verify',key,archive,signature)

        output = workspace/'combined'
        output.mkdir()
        for saved, name in ((wrp,'berlinfull.wrp'), (listing,'world-models.txt'), (readback,'placement-readback.json')):
            reflink(saved, output/name)
            require(digest(saved) == digest(output/name), f'Changed isolated candidate: {name}')
        terrain_proof = {**terrain, 'format': 'berlin-havel26-floor-combined-unchanged-terrain-1',
                         'sourceWrpSha256': base['editableWrpSha256'], 'editableWrpSha256': rehearsal['rehearsalWrpSha256'],
                         'inheritedHavelTerrainProofSha256': base['scopedTerrainEquivalenceSha256'],
                         'terrainAndMaterialsByteIdenticalToHavelSource': True}
        write_json(output/'terrain-equivalence-proof.json', terrain_proof)
        write_json(output/'verified-world.json', {
            **combined, 'format': 'berlin-havel26-floor-combined-diagnostic-world-1', 'scope': 'Isolated editable WRP and signed building dependencies',
            'world': base['world'], 'diagnosticOnly': True, 'releaseApproval': False,
            'editableWrpSha256': rehearsal['rehearsalWrpSha256'], 'sourceWrpSha256': base['editableWrpSha256'],
            'editableObjectCount': rehearsal['editableObjects'], 'worldModelsSha256': rehearsal['worldModelsSha256'],
            'mergedCityPlacementReadbackSha256': rehearsal['placementReadbackSha256'],
            'previousWorldProofSha256': base_sha, 'terrainAndMaterialPrefixSha256': rehearsal['terrainAndMaterialPrefixSha256'],
            'previousAssetBaseProofSha256': asset_proof, 'previousAssetSeedInputsSha256': seed_pins,
            'scopedTerrainEquivalenceSha256': digest(output/'terrain-equivalence-proof.json'),
            'nativeWorldCompilePending': True, 'streetAndInfrastructureIntegrationPending': True, 'enginePlaytestPending': True,
        })
        write_json(output/'combined-candidate-proof.json', {
            'format': 'berlin-havel26-floor-combined-candidate-1', 'newNativeCompilerRun': False,
            'nativeGameRun': False, 'releaseApproval': False, 'signedCityTiles': len(tiles), 'signedCityModels': len(city),
            'retainedPriorSignedTileCount': len(tiles)-2, 'wholeWorldPlacementCount': rehearsal['editableObjects'],
            'preservedOriginalObjectRecords': rehearsal['preservedOriginalObjectsExact'],
            'newCharlottenburgPlacements': rehearsal['appendedSignedBuildings'], 'retiredReviewedStockRecords': rehearsal['retiredStockRecords'],
            'updatedFloorsWithPreservedRecords': preserved, 'unchangedHavelHeightValues': rehearsal['preservedHavelHeightValues'],
            'unchangedEarlierHeightValues': rehearsal['preservedEarlierHeightValues'],
            'signedCharlottenburgTileSha256': north['tiles'][NORTH]['archiveSha256'],
            'signedFloorTileSha256': replacement['replacementArchiveSha256'], 'checkedNewSignaturesWithAcceptedKey': 2,
            'combinedWorldProofSha256': digest(output/'verified-world.json'), 'combinedEditableWrpSha256': rehearsal['rehearsalWrpSha256'],
            'verifiedCharlottenburgRehearsalSha256': digest(rehearsal_proof), 'verifiedFloorReplacementSha256': replacement_sha,
            'remainingStreetAndLootSource': holds,
        })
        require_new(args.output)
        output.rename(args.output)
    print(args.output/'combined-candidate-proof.json')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('world','asset-base','rehearsal','north','floor-run','previous-package','street-proof',
                'street-surfaces','loot','dayzmake','output'):
        parser.add_argument('--'+arg, type=lambda path: Path(path).resolve(), required=True)
    try:
        seal(parser.parse_args())
    except (BuildError, KeyError, OSError, TypeError, ValueError, StopIteration, subprocess.SubprocessError) as error:
        parser.exit(1, f'Seal the Havel-26 nine-floor candidate: {error}\n')


if __name__ == '__main__':
    main()
