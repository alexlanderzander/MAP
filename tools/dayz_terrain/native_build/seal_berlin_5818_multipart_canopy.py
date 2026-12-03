#!/usr/bin/env python3
"""Bind the multipart canopy, exact collision replay and all unchanged 5818 MLODs."""

import argparse
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from package_catalog import file_sha256, read_json, require_new, write_json
from repair_berlin_5818_multipart_canopy import CANOPY, NEIGHBOR, TILE
from seal_berlin_5810_canopy_mlods import roof_geometry_readback
from seal_berlin_5818_canopy_mlod import paired, verify_plans
from stage_city_batch import reflink_file
from verify_city_wrp import require


def clearance(args, bound):
    previous, current = read_json(args.prior_review), read_json(args.review)
    require(bound['priorClearanceReviewSha256'] == file_sha256(args.prior_review)
            and previous['sourceGeometrySha256'] == bound['priorSourceGeometrySha256']
            and current['sourceGeometrySha256'] == bound['repairedSourceGeometrySha256']
            and previous['officialCityGmlArchiveSha256'] == current['officialCityGmlArchiveSha256'] == bound['officialArchiveSha256']
            and previous['sourcePreflightSha256'] == current['sourcePreflightSha256']
            and previous['allPlanarPairsExaminedAgainstSourcePrisms'] == current['allPlanarPairsExaminedAgainstSourcePrisms'] == 383,
            'Reviews do not cover the same surveyed inputs and 383 candidate pairs')
    old_pair, new_pair = [paired(review, (CANOPY, NEIGHBOR)) for review in (previous, current)]
    other = [[row for row in review['materialPlanPairsAndDoorBlockers'] if CANOPY not in (row['first'],row['second'])]
             for review in (previous, current)]
    require(other[0] == other[1] and previous['priorOutwardDoorlineCases'] == current['priorOutwardDoorlineCases'],
            'Unrelated overlaps or doors changed')
    require(old_pair['resolvedClass'] == 'material_solid_collision_review'
            and new_pair['resolvedClass'] == 'measured_roof_overlap_above_modeled_walkable_floor_headroom'
            and old_pair['doorCollisionProbes'][NEIGHBOR] == new_pair['doorCollisionProbes'][NEIGHBOR]
            and new_pair['doorCollisionProbes'][NEIGHBOR]['maximumBlockedWidthM'] == 0.
            and new_pair['doorCollisionProbes'][CANOPY] is None,
            'The adjacent building door is no longer clear or the synthetic canopy room survives')
    lower, upper = bound['canopy']['roofCollisionMnhn']
    contact_low = new_pair['lowestPhysicalIntersectionMnhn']
    headroom = new_pair['maskAboveModeledFloorHeadroomMnhn']
    overlap_height = new_pair['maximumLocalSharedCollisionHeightM']
    require(lower <= contact_low <= upper and headroom < contact_low
            and abs(overlap_height - bound['canopy']['modeledVerticalThicknessM']) < .000001,
            'Remaining contact is outside the measured roof or intrudes into modeled headroom')
    return {'reviewedPairs':383, 'unrelatedMaterialPairsExact':len(other[0]), 'before':old_pair['resolvedClass'],
            'after':new_pair['resolvedClass'], 'priorContactBottomMnhn':old_pair['lowestPhysicalIntersectionMnhn'],
            'priorMaximumCollisionStackM':old_pair['maximumLocalSharedCollisionHeightM'],
            'repairedMinimumContactMnhn':contact_low, 'repairedMaximumCollisionStackM':overlap_height,
            'residualCollisionPlanM2':new_pair['actualOverlappingCollisionPlanM2'], 'neighborFloorHeadroomMnhn':headroom,
            'roofContactAboveModeledHeadroomM':contact_low-headroom, 'neighborDoor':new_pair['doorCollisionProbes'][NEIGHBOR]}


def seal(args):
    geometry_path, placement_path = args.geometry/'geometry.json', args.geometry/'placements.json'
    evidence = args.geometry/'multipart-canopy-proof.json'
    bound = read_json(evidence)
    require(bound['repairedSourceGeometrySha256'] == file_sha256(geometry_path)
            and bound['effectivePlacementFileSha256'] == file_sha256(placement_path), 'Source geometry proof broke')
    overlap = clearance(args, bound)
    placement = verify_plans(args, CANOPY, bound['canopy']['removedSourceLootSlotIds'])
    canopy = next(row for row in read_json(geometry_path)['buildings'] if row['cityGmlId'] == CANOPY)
    before, changes = [read_json(folder/'manifest.json') for folder in (args.prior, args.repaired)]
    state = read_json(args.prior/'mlod-tile-state.json')
    require(state['format'] == 'berlin-city-mlod-tile-1' and state['tile'] == TILE
            and state['models'] == len(before['buildings']) == 713 and len(changes['buildings']) == 1
            and state['effectivePlacementFileSha256'] == bound['priorPlacementFileSha256']
            and state['sourceCanopyGeometryProofSha256'] == bound['priorGeometryProofSha256']
            and state['roofAndDoorClearanceReviewSha256'] == bound['priorClearanceReviewSha256']
            and state['files']['manifest.json'] == file_sha256(args.prior/'manifest.json')
            and before['sourceGeometrySha256'] == bound['priorSourceGeometrySha256']
            and changes['sourceGeometrySha256'] == bound['repairedSourceGeometrySha256'],
            'Editable inputs do not bind the exact CIZ derivative and the one new canopy')
    patch = changes['buildings'][0]
    index, original = next((i,row) for i,row in enumerate(before['buildings']) if row['cityGmlId'] == CANOPY)
    exact = ('cityGmlId','className','tile','name','nativeModelPath','originUtm','dayzXYZ')
    require(all(original[key] == patch[key] == canopy[key] for key in exact)
            and patch['file'] == original['file']
            and patch['interior'] == canopy['interior'] == {'status':'surveyed_overhead_structure', 'lootSlots':[]}
            and patch['collisionComponents'] == len(canopy['roofCollisionSlabs']) == 17,
            'Multipart canopy export changed identity or retained the invented floor')
    leaf = args.repaired/patch['file']
    check = roof_geometry_readback(leaf, canopy['roofCollisionSlabs'], visuals=canopy['visualSurfaces'])
    require(check['verifiedVisualTriangles'] == 24 and file_sha256(leaf) == patch['sha256'] != original['sha256'],
            'Expected the new 17 measured roof and seven raised interface visual faces')
    require_new(args.out)
    with TemporaryDirectory(prefix='.5818-multipart-roof.',dir=args.out.parent) as temp:
        target = Path(temp, 'sealed')
        copytree(args.prior, target, copy_function=reflink_file)
        models = dict(state['files'])
        destination = target/patch['file']
        destination.unlink()
        copyfile(leaf,destination)
        models[patch['file']] = patch['sha256']
        before['sourceGeometrySha256'] = bound['repairedSourceGeometrySha256']
        before['buildings'][index] = patch
        (target/'manifest.json').unlink()
        write_json(target/'manifest.json', before)
        models['manifest.json'] = file_sha256(target/'manifest.json')
        actual = {name.relative_to(target).as_posix() for name in (target/'models').iterdir()}
        require(len(actual) == 713 and actual == {row['file'] for row in before['buildings']}
                and actual == {name for name in models if name.startswith('models/')}
                and {name for name, old in state['files'].items() if old != models[name]} == {patch['file'], 'manifest.json'}
                and all(file_sha256(target/name) == digest for name,digest in models.items()),
                'At least one unrelated MLOD or previously accepted CIZ asset changed')
        (target/'mlod-tile-state.json').unlink()
        write_json(target/'mlod-tile-state.json', {**state, 'files':models,
            'scope':'two_measured_5818_canopies_before_remaining_northern_collision_repairs',
            'effectivePlacementFileSha256':bound['effectivePlacementFileSha256'],
            'multipartCanopyGeometryProofSha256':file_sha256(evidence),
            'multipartClearanceReviewSha256':file_sha256(args.review)})
        write_json(target/'multipart-canopy-native-source-seal.json', {
            'format':'berlin-5818-multipart-measured-canopy-mlod-1', 'tile':TILE,
            'priorMlodManifestSha256':state['files']['manifest.json'], 'sealedMlodManifestSha256':models['manifest.json'],
            'sealedMlodTileStateSha256':file_sha256(target/'mlod-tile-state.json'),
            'sourceGeometryProofSha256':file_sha256(evidence), 'sourceClearanceReviewSha256':file_sha256(args.review),
            'effectivePlacementFileSha256':bound['effectivePlacementFileSha256'], 'unchangedMlods':712, 'models':713,
            'repairedMlod':{'officialId':CANOPY, 'modelPath':patch['nativeModelPath'],
                          'priorSha256':original['sha256'], 'sealedSha256':patch['sha256'], **check},
            'placement':placement, 'clearance':overlap, 'nativeValidationPending':True,
            'elevatedRoofInterfaceCollisionUnverified':True, 'otherNorthernOverlapHoldsStillApply':True})
        require_new(args.out)
        target.rename(args.out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('geometry','prior','repaired','prior-review','review','prior-plan','plan','out'):
        parser.add_argument('--'+key,type=Path,required=True)
    seal(parser.parse_args())


if __name__ == '__main__':
    main()
