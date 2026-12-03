#!/usr/bin/env python3
"""Verify five replacement canopy MLODs and preserve the ordinary roof repair branch."""

import argparse
import csv
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from package_catalog import file_sha256, read_json, require_new, write_json
from repair_berlin_5818_perimeter_canopies import CANOPIES, DEFERRED, TILE
from seal_berlin_5810_canopy_mlods import roof_geometry_readback
from stage_city_batch import reflink_file
from verify_city_wrp import require


HOLDS = {'material_solid_collision_review','source_door_obstructed'}


def keys(row):
    return row['first'],row['second']


def compare_clearance(args, bound):
    before, after = [read_json(path) for path in (args.prior_review,args.review)]
    require(bound['priorCollisionReviewSha256']==file_sha256(args.prior_review)
            and before['sourceGeometrySha256']==bound['sourceGeometrySha256']
            and after['sourceGeometrySha256']==bound['repairedGeometrySha256']
            and before['sourcePreflightSha256']==after['sourcePreflightSha256']
            and before['officialCityGmlArchiveSha256']==after['officialCityGmlArchiveSha256']==bound['officialArchiveSha256']
            and before['allPlanarPairsExaminedAgainstSourcePrisms']==after['allPlanarPairsExaminedAgainstSourcePrisms']==383,
            'Clearance evidence does not cover the same CityGML and all 383 candidate pairs')
    old,new = [{keys(row):row for row in review['materialPlanPairsAndDoorBlockers']} for review in (before,after)]
    require(old.keys()==new.keys() and before['priorOutwardDoorlineCases']==after['priorOutwardDoorlineCases'],
            'The affected source pairs or previously examined doorline cases changed across the replay')
    repairs, held = [], []
    for key, earlier in old.items():
        later = new[key]
        scoped = set(key)&CANOPIES.keys()
        if not scoped:
            require(earlier==later, 'An unrelated material pair changed')
            if later['resolvedClass'] in HOLDS:
                held.append(later)
            continue
        require(len(scoped)==1 and earlier['resolvedClass'] in HOLDS, 'Expected one known target canopy in a reported conflict')
        canopy = next(iter(scoped))
        neighbor = next(name for name in key if name!=canopy)
        earlier_door, later_door = [row['doorCollisionProbes'][neighbor] for row in (earlier,later)]
        if earlier_door is not None:
            require(later_door is not None and earlier_door['doorUtm']==later_door['doorUtm']
                    and earlier_door['doorWidthM']==later_door['doorWidthM']
                    and later_door['maximumBlockedWidthM']<=earlier_door['maximumBlockedWidthM'],
                    'A real adjacent door disappeared or was obstructed')
        area = later['actualOverlappingCollisionPlanM2']
        lowest = later['lowestPhysicalIntersectionMnhn']
        prior_headroom = earlier['maskAboveModeledFloorHeadroomMnhn']
        headroom = later['maskAboveModeledFloorHeadroomMnhn']
        # The accepted rows need either near-zero overlap or the existing source roof-only classification.
        require(later['doorCollisionProbes'][canopy] is None
                and ((later['resolvedClass']=='seam_or_disjoint_prisms' and area<.0001)
                     or (later['resolvedClass']=='measured_roof_overlap_above_modeled_walkable_floor_headroom'
                         and lowest is not None and lowest>max(prior_headroom,headroom)
                         and later['maximumLocalSharedCollisionHeightM']<=bound['modeledThicknessM']+.000001)),
                f'An actual obstruction remains at {key}')
        repairs.append({'canopyId':canopy,'neighborId':neighbor,'priorOverlapPlanM2':earlier['actualOverlappingCollisionPlanM2'],
            'priorLowestCollisionMnhn':earlier['lowestPhysicalIntersectionMnhn'],'currentOverlapPlanM2':area,
            'currentLowestCollisionMnhn':lowest,'currentMaximumContactThicknessM':later['maximumLocalSharedCollisionHeightM'],
            'modeledFloorHeadroomMnhn':headroom,'priorModeledFloorHeadroomMnhn':prior_headroom,
            'aboveHeadroomM':None if lowest is None else lowest-max(prior_headroom,headroom),
            'currentDisposition':later['resolvedClass'],'adjacentDoor':later_door})
    require(len(repairs)==6 and {row['canopyId'] for row in repairs}==CANOPIES.keys()
            and len(held)==1 and DEFERRED in keys(held[0]), 'Expected six resolved conflicts and one unchanged interface hold')
    return {'pairsReviewed':383,'unrelatedReportedPairsPreserved':len(old)-len(repairs),'resolvedSelectedConflicts':repairs,
            'unchangedDeferredConflict':held[0]}


def compare_placements(args, bound):
    pins = {}
    for filename in ('import-plan.json','models.tsv'):
        pins[filename] = file_sha256(args.plan/filename)
        require(file_sha256(args.prior_plan/filename)==pins[filename], f'The exact {filename} was changed')
    original,new = [read_json(path) for path in (args.prior_placements,args.geometry/'placements.json')]
    for a,b in zip(original['buildings'],new['buildings'],strict=True):
        expected = a | {'interior':b['interior']} if a['id'] in CANOPIES else a
        require(expected==b, 'A surveyed placement or unrelated metadata changed')
    require(len(original['buildings'])==len(new['buildings'])==713
            and bound['priorPlacementFileSha256']==file_sha256(args.prior_placements)
            and bound['effectivePlacementFileSha256']==file_sha256(args.geometry/'placements.json'), 'Broken 713-placement binding')
    prior_plan = read_json(args.plan/'import-plan.json')
    require(len(set(prior_plan['remove_ids']))==252, 'Unexpected retired proxy scope')
    candidates = []
    for folder in (args.prior_plan,args.plan):
        with (folder/'loot-candidates.tsv').open(newline='',encoding='utf-8') as file:
            candidates.append(list(csv.DictReader(file,delimiter='\t')))
    before,after = candidates
    changed = [row for row in before if row['building_id'] in CANOPIES]
    require(len(changed)==4 and after==[row for row in before if row['building_id'] not in CANOPIES]
            and all(row['id'] in bound['canopies'][row['building_id']]['removedSourceLootSlotIds'] for row in changed),
            'Only known artificial loot candidates may be retired')
    return {'unchangedPlacements':713,'unchangedProxyRetirements':252,'importPlanSha256':pins['import-plan.json'],
            'modelsTsvSha256':pins['models.tsv'],'priorLootCandidateBuildings':len(before),'currentLootCandidateBuildings':len(after),
            'removedSourceLootSlots':sum(len(row['removedSourceLootSlotIds']) for row in bound['canopies'].values()),
            'removedProvisionalRepresentatives':[row['id'] for row in changed]}


def seal(args):
    evidence = args.geometry/'perimeter-canopy-geometry-proof.json'
    prior_geometry = args.prior_geometry/'geometry.json'
    new_geometry = args.geometry/'geometry.json'
    bound = read_json(evidence)
    require(bound['sourceGeometrySha256']==file_sha256(prior_geometry)
            and bound['repairedGeometrySha256']==file_sha256(new_geometry), 'Geometry binding broke')
    clearance = compare_clearance(args,bound)
    placement = compare_placements(args,bound)
    old_rows, new_rows = (read_json(path)['buildings'] for path in (prior_geometry,new_geometry))
    require(len(old_rows)==len(new_rows)==713 and {old['cityGmlId'] for old,new in zip(old_rows,new_rows,strict=True) if old!=new}==CANOPIES.keys(),
            'Exactly five source models may change')
    geometry = {row['cityGmlId']:row for row in new_rows if row['cityGmlId'] in CANOPIES}
    del old_rows,new_rows
    original, patches = [read_json(folder/'manifest.json') for folder in (args.prior,args.repaired)]
    state = read_json(args.prior/'mlod-tile-state.json')
    fixes = {row['cityGmlId']:row for row in patches['buildings']}
    require(state['format']=='berlin-city-mlod-tile-1' and state['tile']==TILE and state['models']==len(original['buildings'])==713
            and len(patches['buildings'])==5 and fixes.keys()==CANOPIES.keys()
            and state['ordinarySharedRoofGeometryProofSha256']==bound['sourceGeometryPredecessorProofSha256']
            and state['ordinarySharedRoofReviewSha256']==bound['priorCollisionReviewSha256']
            and state['files']['manifest.json']==file_sha256(args.prior/'manifest.json')
            and state['effectivePlacementFileSha256']==bound['priorPlacementFileSha256']
            and original['sourceGeometrySha256']==bound['sourceGeometrySha256']
            and patches['sourceGeometrySha256']==bound['repairedGeometrySha256'], 'The native editable source stage is not exact')
    observations, updates = [],{}
    for i,previous in enumerate(original['buildings']):
        key = previous['cityGmlId']
        if key not in fixes:
            continue
        result = fixes[key]
        row = geometry[key]
        same = ('name','className','tile','nativeModelPath','originUtm','dayzXYZ','cityGmlId')
        require(all(previous[field]==result[field]==row[field] for field in same) and previous['file']==result['file']
                and result['interior']==row['interior']=={'status':'surveyed_overhead_structure','lootSlots':[]}
                and result['collisionComponents']==len(row['roofCollisionSlabs'])==CANOPIES[key][2], 'A model identity or roof triangle changed')
        mlod = args.repaired/result['file']
        evidence_ = roof_geometry_readback(mlod,row['roofCollisionSlabs'],visuals=row['visualSurfaces'])
        require(file_sha256(mlod)==result['sha256']!=previous['sha256'], 'The exact replacement MLOD is missing')
        updates[previous['file']] = result['sha256']
        original['buildings'][i] = result
        observations.append({'officialId':key,'modelPath':result['nativeModelPath'],'oldSha256':previous['sha256'],
                             'newSha256':result['sha256'],**evidence_})
    require(len(updates)==5, 'Exactly five changed MLOD assets required')
    require_new(args.out)
    with TemporaryDirectory(prefix='.5818-five-roofs.',dir=args.out.parent) as temp:
        target = Path(temp,'sealed')
        copytree(args.prior,target,copy_function=reflink_file)
        hashes = state['files']|updates
        for name in updates:
            (target/name).unlink()
            copyfile(args.repaired/name,target/name)
        original['sourceGeometrySha256'] = bound['repairedGeometrySha256']
        (target/'manifest.json').unlink()
        write_json(target/'manifest.json',original)
        hashes['manifest.json'] = file_sha256(target/'manifest.json')
        actual = {name.relative_to(target).as_posix() for name in (target/'models').iterdir()}
        require(len(actual)==713 and actual=={name for name in hashes if name.startswith('models/')}
                and actual=={row['file'] for row in original['buildings']}
                and all(file_sha256(target/name)==digest for name,digest in hashes.items()), 'Some original source models changed')
        (target/'mlod-tile-state.json').unlink()
        write_json(target/'mlod-tile-state.json',{**state,'files':hashes,
            'scope':'five_perimeter_canopy_fixes_after_measured_shared_roof',
            'effectivePlacementFileSha256':bound['effectivePlacementFileSha256'],
            'perimeterGeometryProofSha256':file_sha256(evidence),'perimeterClearanceReviewSha256':file_sha256(args.review)})
        write_json(target/'perimeter-canopies-native-source-seal.json',{
            'format':'berlin-5818-five-perimeter-roofs-editable-proof-1','tile':TILE,'models':713,'unchangedMlods':708,
            'changedModels':observations,'sourceGeometryProofSha256':file_sha256(evidence),'sourceClearanceReviewSha256':file_sha256(args.review),
            'sealedMlodManifestSha256':hashes['manifest.json'],'sealedMlodTileStateSha256':file_sha256(target/'mlod-tile-state.json'),
            'effectivePlacementFileSha256':bound['effectivePlacementFileSha256'],'placement':placement,'clearance':clearance,
            'nativeValidationPending':True,'otherNorthernOverlapHoldsStillApply':True})
        require_new(args.out)
        target.rename(args.out)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('geometry','prior-geometry','prior-placements','prior','repaired','prior-review','review','prior-plan','plan','out'):
        parser.add_argument('--'+key,type=Path,required=True)
    seal(parser.parse_args())


if __name__=='__main__':
    main()
