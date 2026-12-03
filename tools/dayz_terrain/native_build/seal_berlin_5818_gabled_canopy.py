#!/usr/bin/env python3
"""Bind the exact pitched-roof MLOD and immutable 5818 model-plan lineage."""

import argparse
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory

from package_catalog import file_sha256, read_json, require_new, write_json
from repair_berlin_5818_gabled_canopy import CANOPY, NEIGHBOR, TILE
from seal_berlin_5810_canopy_mlods import roof_geometry_readback
from seal_berlin_5818_canopy_mlod import paired, verify_plans
from stage_city_batch import reflink_file
from verify_city_wrp import require


def compare_review(args,bound):
    previous,current = [read_json(path) for path in (args.prior_review,args.review)]
    require(bound['priorClearanceSha256']==file_sha256(args.prior_review)
            and previous['sourceGeometrySha256']==bound['priorGeometrySha256']
            and current['sourceGeometrySha256']==bound['repairedGeometrySha256']
            and previous['officialCityGmlArchiveSha256']==current['officialCityGmlArchiveSha256']==bound['officialArchiveSha256']
            and previous['sourcePreflightSha256']==current['sourcePreflightSha256']
            and previous['allPlanarPairsExaminedAgainstSourcePrisms']==current['allPlanarPairsExaminedAgainstSourcePrisms']==383,
            'Expected the same surveyed inputs and 383 full source collision checks')
    key = {CANOPY,NEIGHBOR}
    unrelated = [[row for row in review['materialPlanPairsAndDoorBlockers'] if {row['first'],row['second']}!=key]
                 for review in (previous,current)]
    require(unrelated[0]==unrelated[1] and previous['priorOutwardDoorlineCases']==current['priorOutwardDoorlineCases'],
            'Another building overlap or doorline check has unexpectedly changed')
    before, after = [paired(review,key) for review in (previous,current)]
    min_z = after['lowestPhysicalIntersectionMnhn']
    headroom = max(before['maskAboveModeledFloorHeadroomMnhn'],after['maskAboveModeledFloorHeadroomMnhn'])
    require(before['resolvedClass']=='material_solid_collision_review'
            and after['resolvedClass']=='measured_roof_overlap_above_modeled_walkable_floor_headroom'
            and after['doorCollisionProbes']=={CANOPY:None,NEIGHBOR:None}
            and before['doorCollisionProbes'][NEIGHBOR] is None
            and min_z is not None and min_z>headroom
            and min_z>=bound['survey']['minimumRoofCollisionMnhn']-.000001
            and after['maximumLocalSharedCollisionHeightM']<=bound['modeledRoofThicknessM']+.000001,
            'Some part of the remaining overlap lies below modeled headroom, or entrance ownership changed')
    held = [row for row in current['materialPlanPairsAndDoorBlockers']
            if row['resolvedClass'] in ('material_solid_collision_review','source_door_obstructed')]
    require(not held, 'The full recorded source replay still has a material obstruction')
    return {'pairsReviewed':383,'unrelatedReportedPairsPreserved':len(unrelated[0]),'previousCollisionPlanM2':before['actualOverlappingCollisionPlanM2'],
            'previousCollisionStartMnhn':before['lowestPhysicalIntersectionMnhn'],
            'previousMaximumStackM':before['maximumLocalSharedCollisionHeightM'],
            'repairedContactPlanM2':after['actualOverlappingCollisionPlanM2'],'repairedContactStartMnhn':min_z,
            'repairedMaximumStackM':after['maximumLocalSharedCollisionHeightM'],'maximumPriorAndCurrentModeledHeadroomMnhn':headroom,
            'aboveHeadroomM':min_z-headroom,'currentDisposition':after['resolvedClass'],'materialSourceObstructionsInReplay':len(held)}


def seal(args):
    proof = args.geometry/'gabled-canopy-geometry-proof.json'
    old_geo, new_geo = args.prior_geometry/'geometry.json',args.geometry/'geometry.json'
    old_places,new_places = args.prior_geometry/'placements.json',args.geometry/'placements.json'
    evidence = read_json(proof)
    require(evidence['priorGeometrySha256']==file_sha256(old_geo) and evidence['repairedGeometrySha256']==file_sha256(new_geo)
            and evidence['priorPlacementFileSha256']==file_sha256(old_places)
            and evidence['repairedPlacementFileSha256']==file_sha256(new_places), 'Broken source or placement binding')
    clearance = compare_review(args,evidence)
    placed = verify_plans(args,CANOPY,evidence['removedSourceLootSlotIds'])
    for key, baseline,current in (('cityGmlId',old_geo,new_geo),('id',old_places,new_places)):
        previous, revised = (read_json(path)['buildings'] for path in (baseline,current))
        require(len(previous)==len(revised)==713 and [a[key] for a,b in zip(previous,revised,strict=True) if a!=b]==[CANOPY],
                'This repair must preserve all other model geometry and metadata')
        index = next(i for i,row in enumerate(revised) if row[key]==CANOPY)
        if key=='id':
            require(previous[index]|{'interior':revised[index]['interior']}==revised[index], 'Marked placement coordinates were changed')
        else:
            canopy_geometry = revised[index]
        del previous,revised
    old_manifest, patched = [read_json(folder/'manifest.json') for folder in (args.prior,args.repaired)]
    state = read_json(args.prior/'mlod-tile-state.json')
    require(state['format']=='berlin-city-mlod-tile-1' and state['tile']==TILE and state['models']==len(old_manifest['buildings'])==713
            and state['perimeterGeometryProofSha256']==evidence['precedingGeometryProofSha256']
            and state['perimeterClearanceReviewSha256']==evidence['priorClearanceSha256']
            and state['effectivePlacementFileSha256']==evidence['priorPlacementFileSha256']
            and state['files']['manifest.json']==file_sha256(args.prior/'manifest.json')
            and old_manifest['sourceGeometrySha256']==evidence['priorGeometrySha256']
            and len(patched['buildings'])==1 and patched['sourceGeometrySha256']==evidence['repairedGeometrySha256'],
            'The sealed five-canopy portfolio is not the unchanged baseline')
    index, previous = next((i,row) for i,row in enumerate(old_manifest['buildings']) if row['cityGmlId']==CANOPY)
    model = patched['buildings'][0]
    stable = ('name','className','tile','nativeModelPath','originUtm','dayzXYZ','cityGmlId')
    require(all(previous[key]==model[key]==canopy_geometry[key] for key in stable) and previous['file']==model['file']
            and model['interior']==canopy_geometry['interior']=={'status':'surveyed_overhead_structure','lootSlots':[]}
            and model['collisionComponents']==len(canopy_geometry['roofCollisionSlabs'])==4, 'Model identity or roof geometry switched')
    replacement = args.repaired/model['file']
    surface = roof_geometry_readback(replacement,canopy_geometry['roofCollisionSlabs'],visuals=canopy_geometry['visualSurfaces'])
    require(surface['verifiedVisualTriangles']==6 and file_sha256(replacement)==model['sha256']!=previous['sha256'],
            'Exact two visual gables and four roof faces were not preserved')
    require_new(args.out)
    with TemporaryDirectory(prefix='.5818-gabled-roof.',dir=args.out.parent) as temp:
        target = Path(temp,'sealed')
        copytree(args.prior,target,copy_function=reflink_file)
        hashes = state['files']|{model['file']:model['sha256']}
        leaf = target/model['file']
        leaf.unlink()
        copyfile(replacement,leaf)
        old_manifest['sourceGeometrySha256'] = evidence['repairedGeometrySha256']
        old_manifest['buildings'][index] = model
        (target/'manifest.json').unlink()
        write_json(target/'manifest.json',old_manifest)
        hashes['manifest.json'] = file_sha256(target/'manifest.json')
        actual = {name.relative_to(target).as_posix() for name in (target/'models').iterdir()}
        require(len(actual)==713 and actual=={name for name in hashes if name.startswith('models/')}
                and actual=={row['file'] for row in old_manifest['buildings']}
                and all(file_sha256(target/name)==digest for name,digest in hashes.items()), 'The derivative changed an unrelated retained model')
        (target/'mlod-tile-state.json').unlink()
        write_json(target/'mlod-tile-state.json',{**state,'files':hashes,
            'scope':'measured_gabled_canopy_source_before_native_acceptance','effectivePlacementFileSha256':evidence['repairedPlacementFileSha256'],
            'gabledCanopyGeometryProofSha256':file_sha256(proof),'gabledCanopyClearanceReviewSha256':file_sha256(args.review)})
        write_json(target/'gabled-canopy-native-source-seal.json',{
            'format':'berlin-5818-last-recorded-material-conflict-gabled-canopy-1','tile':TILE,'models':713,'unchangedMlods':712,
            'sourceGeometryProofSha256':file_sha256(proof),'sourceClearanceReviewSha256':file_sha256(args.review),
            'sealedMlodManifestSha256':hashes['manifest.json'],'sealedMlodTileStateSha256':file_sha256(target/'mlod-tile-state.json'),
            'physicalReview':clearance,'placement':placed,'nativeValidationPending':True,'gableDedicatedCollisionUnverified':True,
            'changedModel':{'officialId':CANOPY,'modelPath':model['nativeModelPath'],'priorSha256':previous['sha256'],
                            'repairedSha256':model['sha256'],**surface}})
        require_new(args.out)
        target.rename(args.out)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('geometry','prior-geometry','prior','repaired','prior-review','review','prior-plan','plan','out'):
        parser.add_argument('--'+key,type=Path,required=True)
    seal(parser.parse_args())


if __name__=='__main__':
    main()
