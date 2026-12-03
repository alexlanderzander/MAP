#!/usr/bin/env python3
"""Check the isolated canopy correction and preserve every other editable 5818 model."""

import argparse
import csv
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from package_catalog import file_sha256, read_json, require_new, write_json
from repair_berlin_5818_measured_canopy import CANOPY, NEIGHBOR, SHARED_ROOF, TILE
from seal_berlin_5810_canopy_mlods import roof_geometry_readback
from stage_city_batch import reflink_file
from verify_city_wrp import require


def paired(review, ids):
    pair = [row for row in review['materialPlanPairsAndDoorBlockers']
            if {row['first'], row['second']} == set(ids)]
    require(len(pair) == 1, 'Expected one source collision review for both exact IDs')
    return pair[0]


def review_correction(args, source):
    before, after = read_json(args.prior_review), read_json(args.review)
    require(source['priorBodyHeightOverlapReviewSha256'] == file_sha256(args.prior_review)
            and source['repairedSourceGeometrySha256'] == after['sourceGeometrySha256']
            and before['sourceGeometrySha256'] == source['originalSourceGeometrySha256']
            and before['officialCityGmlArchiveSha256'] == after['officialCityGmlArchiveSha256'] == source['officialArchiveSha256']
            and before['sourcePreflightSha256'] == after['sourcePreflightSha256']
            and before['allPlanarPairsExaminedAgainstSourcePrisms'] == after['allPlanarPairsExaminedAgainstSourcePrisms'] == 383,
            'Both reviews must bind the same official source checkpoint and all 383 candidate pairs')
    old_pair, new_pair = [paired(review, (CANOPY, NEIGHBOR)) for review in (before, after)]
    require(old_pair['resolvedClass'] == 'source_door_obstructed'
            and new_pair['resolvedClass'] == 'measured_roof_overlap_above_modeled_walkable_floor_headroom'
            and old_pair['doorCollisionProbes'][NEIGHBOR] == new_pair['doorCollisionProbes'][NEIGHBOR]
            and new_pair['doorCollisionProbes'][CANOPY] is None,
            'False canopy entrance was not selectively removed or the adjacent real passage changed')
    limits = new_pair['lowestPhysicalIntersectionMnhn'], new_pair['maximumLocalSharedCollisionHeightM']
    require(abs(limits[0] - source['canopyRepair']['minSolidAltitudeMnhn']) < .0001
            and abs(limits[1] - source['canopyRepair']['modeledVerticalThicknessM']) < .0001,
            'Residual contact lies outside the actual roof layer')
    older, newer = [paired(review, SHARED_ROOF) for review in (before, after)]
    require(all(older[field] == newer[field] for field in ('resolvedClass', 'actualOverlappingCollisionPlanM2',
                'maximumLocalSharedCollisionHeightM', 'doorCollisionProbes'))
            and newer['resolvedClass'] == 'material_solid_collision_review',
            'The shared surveyed roof pair must keep the original unresolved collision state')
    return {'pairsReviewed': 383, 'before': old_pair['resolvedClass'], 'after': new_pair['resolvedClass'],
            'preservedRealNeighborDoor': new_pair['doorCollisionProbes'][NEIGHBOR],
            'residualCollisionPlanM2': new_pair['actualOverlappingCollisionPlanM2'],
            'residualCollisionBottomMnhn': limits[0], 'residualCollisionHeightM': limits[1],
            'modeledFloorHeadroomMnhn': new_pair['maskAboveModeledFloorHeadroomMnhn'],
            'preservedSharedRoofCollisionM2': newer['actualOverlappingCollisionPlanM2'],
            'preservedSharedRoofDisposition': newer['resolvedClass']}


def verify_plans(args, source):
    pins = {}
    for name in ('import-plan.json', 'models.tsv'):
        pins[name] = file_sha256(args.plan / name)
        require(file_sha256(args.prior_plan / name) == pins[name], f'Physical placement plan changed: {name}')
    import_plan = read_json(args.plan/'import-plan.json')
    with (args.plan/'models.tsv').open(newline='', encoding='utf-8') as file:
        placements = list(csv.DictReader(file, delimiter='\t'))
    require(import_plan['placements'] == ['models.tsv'] and len(placements) == 713
            and len({row['id'] for row in placements}) == 713 and len(set(import_plan['remove_ids'])) == 252,
            'Expected the original exact 713 placements and 252 proxy retirement IDs')
    old_and_new = []
    for folder in (args.prior_plan, args.plan):
        with (folder/'loot-candidates.tsv').open(newline='', encoding='utf-8') as file:
            old_and_new.append(list(csv.DictReader(file, delimiter='\t')))
    previous, corrected = old_and_new
    own = [entry for entry in previous if entry['building_id'] == CANOPY]
    require(len(own) == 1 and own[0]['id'] in source['canopyRepair']['falseGeneratedLootSlotIdsRemoved']
            and corrected == [entry for entry in previous if entry['building_id'] != CANOPY],
            'Only the removed canopy may lose a provisional model-plan loot representative')
    return {'parentWrpSha256': import_plan['source_wrp_sha256'], 'importPlanSha256': pins['import-plan.json'],
            'modelsTsvSha256': pins['models.tsv'], 'unchangedPlacements': 713, 'unchangedProxyRetirements': 252,
            'provisionalLootBuildingsBefore': len(previous), 'provisionalLootBuildingsAfter': len(corrected),
            'removedSourceLootSlots': len(source['canopyRepair']['falseGeneratedLootSlotIdsRemoved']),
            'removedProvisionalLootCandidate': own[0]['id']}


def seal(args):
    geometry_path = args.geometry/'geometry.json'
    proof_path = args.geometry/'canopy-geometry-proof.json'
    source = read_json(proof_path)
    require(source['repairedSourceGeometrySha256'] == file_sha256(geometry_path)
            and source['canopyMetadataCorrectedPlacementFileSha256'] == file_sha256(args.geometry/'placements.json'),
            'Source canopy proof does not bind exact geometry and corrected placement metadata')
    review = review_correction(args, source)
    placement = verify_plans(args, source)
    geometry = next(row for row in read_json(geometry_path)['buildings'] if row['cityGmlId'] == CANOPY)
    original_manifest = args.prior/'manifest.json'
    old_manifest, patch_manifest = read_json(original_manifest), read_json(args.repaired/'manifest.json')
    state = read_json(args.prior/'mlod-tile-state.json')
    require(state['format'] == 'berlin-city-mlod-tile-1' and state['tile'] == TILE
            and state['files']['manifest.json'] == file_sha256(original_manifest)
            and state['originalPlacementFileSha256'] == source['originalPlacementFileSha256']
            and state['models'] == len(old_manifest['buildings']) == 713
            and len(patch_manifest['buildings']) == 1
            and patch_manifest['sourceGeometrySha256'] == source['repairedSourceGeometrySha256'],
            'Expected complete exact baseline and one isolated export bound to the repaired source')
    patch = patch_manifest['buildings'][0]
    index, original = next((index, row) for index, row in enumerate(old_manifest['buildings']) if row['cityGmlId'] == CANOPY)
    preserved = ('name', 'cityGmlId', 'className', 'tile', 'nativeModelPath', 'originUtm', 'dayzXYZ', 'file')
    require(all(original[key] == patch[key] for key in preserved)
            and all(patch[key] == geometry[key] for key in preserved if key != 'file')
            and original['interior']['entrance'] == source['canopyRepair']['falseGeneratedDoorRemoved']
            and patch['interior'] == geometry['interior'] == {'status': 'surveyed_overhead_structure', 'lootSlots': []}
            and patch['collisionComponents'] == len(geometry['roofCollisionSlabs']) == 4,
            'Canopy export changed a placement identity or kept an invented door or floor')
    replacement = args.repaired/patch['file']
    readback = roof_geometry_readback(replacement, geometry['roofCollisionSlabs'])
    require(file_sha256(replacement) == patch['sha256'] != original['sha256'], 'Replacement MLOD digest did not change')
    require_new(args.out)
    with TemporaryDirectory(prefix='.5818-canopy.', dir=args.out.parent) as temp:
        target = Path(temp, 'sealed')
        copytree(args.prior, target, copy_function=reflink_file)
        hashes = dict(state['files'])
        destination = target/patch['file']
        destination.unlink()
        copyfile(replacement, destination)
        hashes[patch['file']] = patch['sha256']
        old_manifest['buildings'][index] = patch
        old_manifest['sourceGeometrySha256'] = source['repairedSourceGeometrySha256']
        (target/'manifest.json').unlink()
        write_json(target/'manifest.json', old_manifest)
        hashes['manifest.json'] = file_sha256(target/'manifest.json')
        files = {path.relative_to(target).as_posix() for path in (target/'models').iterdir()}
        require(len(files) == 713 and files == {row['file'] for row in old_manifest['buildings']}
                and files == {path for path in hashes if path.startswith('models/')}
                and all(file_sha256(target/path) == digest for path, digest in hashes.items()),
                'A sealed model or unchanged lineage file is missing or changed')
        require({name for name in state['files'] if state['files'][name] != hashes[name]} == {patch['file'], 'manifest.json'},
                'Exactly one P3D may change')
        (target/'mlod-tile-state.json').unlink()
        write_json(target/'mlod-tile-state.json', {**state, 'files': hashes,
            'scope': 'one_measured_canopy_before_remaining_northern_collision_repairs',
            'effectivePlacementFileSha256': source['canopyMetadataCorrectedPlacementFileSha256'],
            'sourceCanopyGeometryProofSha256': file_sha256(proof_path),
            'roofAndDoorClearanceReviewSha256': file_sha256(args.review)})
        write_json(target/'canopy-native-source-seal.json', {
            'format': 'berlin-5818-roof-only-mlod-source-proof-1', 'tile': TILE,
            'priorMlodManifestSha256': file_sha256(original_manifest), 'sealedMlodManifestSha256': hashes['manifest.json'],
            'sealedMlodTileStateSha256': file_sha256(target/'mlod-tile-state.json'),
            'sourceGeometryProofSha256': file_sha256(proof_path), 'sourceClearanceReviewSha256': file_sha256(args.review),
            'effectivePlacementFileSha256': source['canopyMetadataCorrectedPlacementFileSha256'],
            'unchangedMlods': 712, 'models': 713, 'replacedMlod': {'officialId': CANOPY, 'modelPath': patch['nativeModelPath'],
                'priorSha256': original['sha256'], 'sealedSha256': patch['sha256'], **readback},
            'placement': placement, 'clearance': review, 'nativeValidationPending': True,
            'otherNorthernOverlapHoldsStillApply': True})
        require_new(args.out)
        target.rename(args.out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('geometry', 'prior', 'repaired', 'prior-review', 'review', 'prior-plan', 'plan', 'out'):
        parser.add_argument('--'+key, type=Path, required=True)
    seal(parser.parse_args())


if __name__ == '__main__':
    main()
