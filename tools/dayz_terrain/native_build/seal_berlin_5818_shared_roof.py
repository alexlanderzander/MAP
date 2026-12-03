#!/usr/bin/env python3
"""Read both editable models independently and preserve all other 5818 assets."""

import argparse
from collections import Counter
from hashlib import sha256
from math import isclose
from pathlib import Path
from shutil import copyfile, copytree
from struct import unpack_from
from tempfile import TemporaryDirectory

from shapely import union_all
from shapely.geometry import LineString, Polygon

from package_catalog import file_sha256, read_json, require_new, write_json
from repair_berlin_5818_shared_roof import OTHER, OWNER, PARTS, TILE
from review_repaired_berlin_city_overlaps import clip_linear, roof_height, solid_parts
from seal_berlin_5810_canopy_mlods import f32
from seal_berlin_5818_canopy_mlod import paired
from stage_city_batch import reflink_file
from verify_city_wrp import require


COLLISION_LODS = {1e13:'Geometry', 6e15:'View Geometry', 7e15:'Fire Geometry'}


def collision_groups(data, points, faces, cursor):
    require(data[cursor:cursor+4]==b'TAGG', 'Invalid MLOD tag list')
    cursor += 4
    groups = []
    by_face = Counter()
    while True:
        end = data.index(b'\0',cursor+1)
        name = data[cursor+1:end]
        count = unpack_from('<I',data,end+1)[0]
        weights = data[end+5:end+5+count]
        cursor = end+5+count
        if name == b'#EndOfFile#':
            break
        if not name.startswith(b'component'):
            continue
        selected = {i for i in range(len(points)) if weights[i]}
        group_indices = [i for i,face in enumerate(faces) if set(face) <= selected]
        by_face.update(group_indices)
        edges = Counter(tuple(sorted((a,b))) for i in group_indices
                        for a,b in zip(faces[i],faces[i][1:]+faces[i][:1],strict=True))
        require(len(selected) >= 6 and len(group_indices) >= 8 and all(count==2 for count in edges.values()),
                'Reopened editable collision contains an open component')
        groups.append(tuple(sorted(points[i] for i in selected)))
    if groups:
        require(by_face == Counter(range(len(faces))), 'Missing or duplicate collision face ownership')
    return sorted(groups), cursor


def editable_lods(path):
    data = path.read_bytes()
    require(data[:4]==b'MLOD', 'Expected editable MLOD')
    lods, roadway, cursor = {}, None, 12
    for _ in range(unpack_from('<I',data,8)[0]):
        start = cursor
        kind, _, _, npoints, nnormals, nfaces, _ = unpack_from('<4s6I',data,cursor)
        require(kind==b'P3DM', 'Unexpected editable P3D LOD')
        cursor += 28
        points = []
        for i in range(npoints):
            x,z,y = unpack_from('<3f',data,cursor+16*i)
            points.append((x,y,z))
        cursor += npoints*16 + nnormals*12
        faces = []
        for _ in range(nfaces):
            count = unpack_from('<I',data,cursor)[0]
            faces.append([unpack_from('<I',data,cursor+4+16*i)[0] for i in range(count)])
            cursor += 72
            for _ in range(2):
                cursor = data.index(b'\0',cursor)+1
        groups, cursor = collision_groups(data,points,faces,cursor)
        resolution = unpack_from('<f',data,cursor)[0]
        cursor += 4
        for value, name in COLLISION_LODS.items():
            if isclose(value,resolution,rel_tol=1e-7):
                require(name not in lods, 'Duplicate collision LOD')
                lods[name] = groups
        if isclose(3e15,resolution,rel_tol=1e-7):
            require(roadway is None, 'Duplicate roadway LOD')
            roadway = sha256(data[start:cursor]).hexdigest()
    require(cursor==len(data) and set(COLLISION_LODS.values())==lods.keys() and roadway,
            'Both original and replacement models must have all physics LODs and a Roadway')
    return lods, roadway


def expected_prisms(model):
    shells = []
    for outline, levels in zip(model['collisionComponents'],model['collisionLimits'],strict=True):
        shells.append(tuple(sorted((f32(x),f32(y),f32(z)) for x,y in outline for z in levels)))
    for slab in model.get('roofCollisionSlabs',[]):
        top = [tuple(f32(c) for c in point) for point in slab['top']]
        bottom = [(x,y,f32(z-f32(slab['thickness']))) for x,y,z in top]
        shells.append(tuple(sorted(bottom+top)))
    return sorted(shells)


def entry_region_stats(models, mask, wall):
    solids = [part for model in models.values() for part in solid_parts(model)]
    owner = models[OWNER]
    roadway = owner['roadway']
    e,n,_ = owner['originUtm']
    road_shapes, blocked = [], []
    for face in roadway['faces']:
        triangle = [roadway['vertices'][ix] for ix in face]
        regional = Polygon([(e+x,n+y) for x,y,z in triangle]).intersection(mask)
        if regional.area <= .000000001:
            continue
        road_shapes.append(regional)
        sample = roof_height(owner['originUtm'],triangle,1.05)
        for plan, low, high in solids:
            common = regional.intersection(plan)
            if common.area > .000000001:
                match = clip_linear(clip_linear(common,lambda p:sample(p)-low(p)),lambda p:high(p)-sample(p))
                if match.area:
                    blocked.append(match)
    footprint = union_all(road_shapes)
    return {'modeledRoadwayUnderSharedRoofM2':footprint.area, 'obstructedAtBodyHeightM2':union_all(blocked).area,
            'modeledRoadwayTouchesAmbiguousSurveySideM':footprint.intersection(wall.buffer(.00001)).area/.00001}


def clearance(args,bound,old_models,new_models):
    old,new = read_json(args.prior_review),read_json(args.review)
    require(bound['sourceClearanceReviewSha256']==file_sha256(args.prior_review)
            and old['sourceGeometrySha256']==bound['sourceGeometrySha256']
            and new['sourceGeometrySha256']==bound['repairedGeometrySha256']
            and old['officialCityGmlArchiveSha256']==new['officialCityGmlArchiveSha256']==bound['officialArchiveSha256']
            and old['sourcePreflightSha256']==new['sourcePreflightSha256']
            and old['allPlanarPairsExaminedAgainstSourcePrisms']==new['allPlanarPairsExaminedAgainstSourcePrisms']==383,
            'Source geometry collision reports differ in coverage or checksums')
    before,after = [paired(review,PARTS) for review in (old,new)]
    other = [[row for row in review['materialPlanPairsAndDoorBlockers'] if {row['first'],row['second']} != set(PARTS)]
             for review in (old,new)]
    require(other[0]==other[1] and old['priorOutwardDoorlineCases']==new['priorOutwardDoorlineCases']
            and before['resolvedClass']=='material_solid_collision_review' and after['resolvedClass']=='seam_or_disjoint_prisms'
            and 74.79 < before['actualOverlappingCollisionPlanM2'] < 74.80
            and after['actualOverlappingCollisionPlanM2'] < .00001
            and before['doorCollisionProbes']==after['doorCollisionProbes'], 'Shared repair changed unrelated collisions or approaches')
    require(all(row['maximumBlockedWidthM']==0. for row in after['doorCollisionProbes'].values()),
            'Both existing exterior routes must be clear in the replay')
    patch = Polygon([point[:2] for point in bound['surveyedParts'][OWNER]['RoofSurface'][0]['rings'][0]])
    disputed = [wall for wall in bound['surveyedSideOwnership'] if len(wall['sourceWalls'])==2]
    require(len(disputed)==1, 'Expected one side with two measured height sequences')
    line = LineString(disputed[0]['edgeUtm'])
    x,y = [entry_region_stats(models,patch,line) for models in (old_models,new_models)]
    require(x['modeledRoadwayUnderSharedRoofM2']==y['modeledRoadwayUnderSharedRoofM2']
            and 0. < y['obstructedAtBodyHeightM2'] < x['obstructedAtBodyHeightM2'],
            'Evidence must preserve the existing Roadway and keep the ambiguous surveyed wall explicit')
    return {'reviewedPairs':383,'unrelatedMaterialPairsExact':len(other[0]),'priorCollisionPlanM2':before['actualOverlappingCollisionPlanM2'],
            'repairedCollisionPlanM2':after['actualOverlappingCollisionPlanM2'],'priorMaximumSharedColumnM':before['maximumLocalSharedCollisionHeightM'],
            'remainingCollisionDisposition':after['resolvedClass'],'exteriorDoorProbes':after['doorCollisionProbes'],
            'existingEn7RoadwayBodyHeightBefore':x,'existingEn7RoadwayBodyHeightAfter':y,
            'connectingPortalUnverified':True}


def seal(args):
    proof = args.geometry/'shared-roof-geometry-proof.json'
    source = read_json(proof)
    geometry_path = args.geometry/'geometry.json'
    original_geometry = args.prior_geometry/'geometry.json'
    placements = args.prior_geometry/'placements.json'
    require(source['repairedGeometrySha256']==file_sha256(geometry_path)
            and source['sourceGeometrySha256']==file_sha256(original_geometry)
            and source['sourcePlacementFileSha256']==file_sha256(placements), 'Broken geometry or placement binding')
    old, new = [read_json(path) for path in (original_geometry,geometry_path)]
    old_models, new_models = [{row['cityGmlId']:row for row in doc['buildings'] if row['cityGmlId'] in PARTS} for doc in (old,new)]
    allowed = {'collisionComponents','collisionLimits','roofCollisionSlabs','visualSurfaces'}
    require(len(old['buildings'])==len(new['buildings'])==713
            and all(a==b if a['cityGmlId'] not in PARTS else {k:v for k,v in a.items() if k not in allowed}==
                    {k:v for k,v in b.items() if k not in allowed} for a,b in zip(old['buildings'],new['buildings'],strict=True)),
            'A third model, a placement or stable interior metadata changed')
    overlaps = clearance(args,source,old_models,new_models)
    import_plan, model_table = args.plan/'import-plan.json', args.plan/'models.tsv'
    parent_plan = read_json(import_plan)
    actual_placements = len(model_table.read_text().splitlines())-1
    require(parent_plan['placements']==['models.tsv'] and len(set(parent_plan['remove_ids']))==252 and actual_placements==713,
            'Placement plan is not the previously verified 713-model/252-proxy intake')
    state = read_json(args.prior/'mlod-tile-state.json')
    before, repaired = [read_json(path/'manifest.json') for path in (args.prior,args.repaired)]
    changes = {row['cityGmlId']:row for row in repaired['buildings']}
    require(state['format']=='berlin-city-mlod-tile-1' and state['tile']==TILE
            and state['models']==len(before['buildings'])==713 and len(repaired['buildings'])==2 and changes.keys()==PARTS.keys()
            and state['effectivePlacementFileSha256']==source['sourcePlacementFileSha256']
            and state['multipartClearanceReviewSha256']==source['sourceClearanceReviewSha256']
            and state['files']['manifest.json']==file_sha256(args.prior/'manifest.json')
            and before['sourceGeometrySha256']==source['sourceGeometrySha256']
            and repaired['sourceGeometrySha256']==source['repairedGeometrySha256'], 'The native editable source stage is not exact')
    observations = []
    updates = {}
    for i, prior in enumerate(before['buildings']):
        identifier = prior['cityGmlId']
        if identifier not in changes:
            continue
        changed = changes[identifier]
        path = args.repaired/changed['file']
        exact = ('cityGmlId','className','tile','name','nativeModelPath','originUtm','dayzXYZ','interior','file')
        require(all(prior[key]==changed[key] for key in exact)
                and file_sha256(path)==changed['sha256']!=prior['sha256']
                and not changed['coveredDegenerateCollision'], 'Edited model changed identity or retained collapsed collision')
        physics, roadway = editable_lods(path)
        _, prior_roadway = editable_lods(args.prior/prior['file'])
        expected = expected_prisms(new_models[identifier])
        require(roadway==prior_roadway and all(group==expected for group in physics.values()),
                'Re-read native editable physics or Roadway does not match the reviewed original values')
        before['buildings'][i] = changed
        updates[prior['file']] = changed['sha256']
        observations.append({'officialId':identifier,'oldSha256':prior['sha256'],'newSha256':changed['sha256'],
            'modelPath':changed['nativeModelPath'],'checkedCollisionLods':list(physics),'closedPrisms':len(expected),
            'unchangedRoadwayLodSha256':roadway,'sharedRoofPrisms':len(new_models[identifier].get('roofCollisionSlabs',[]))})
    require(len(updates)==2, 'The edit requires two and only two replacement P3D assets')
    require_new(args.out)
    with TemporaryDirectory(prefix='.5818-ordinary-shared-roof.',dir=args.out.parent) as temp:
        target = Path(temp,'sealed')
        copytree(args.prior,target,copy_function=reflink_file)
        hashes = state['files']|updates
        for name in updates:
            (target/name).unlink()
            copyfile(args.repaired/name,target/name)
        before['sourceGeometrySha256'] = source['repairedGeometrySha256']
        (target/'manifest.json').unlink()
        write_json(target/'manifest.json',before)
        hashes['manifest.json'] = file_sha256(target/'manifest.json')
        require(len([path for path in hashes if path.startswith('models/')])==713
                and all(file_sha256(target/name)==digest for name,digest in hashes.items()), 'An existing 5818 asset changed')
        (target/'mlod-tile-state.json').unlink()
        write_json(target/'mlod-tile-state.json',{**state,'files':hashes,
            'scope':'measured_ordinary_shared_roof_after_two_canopy_repairs',
            'ordinarySharedRoofGeometryProofSha256':file_sha256(proof), 'ordinarySharedRoofReviewSha256':file_sha256(args.review)})
        write_json(target/'shared-roof-native-source-seal.json',{
            'format':'berlin-5818-shared-roof-verified-editable-1','tile':TILE,'models':713,'unchangedMlods':711,
            'changedModels':observations,'sourceGeometryProofSha256':file_sha256(proof),'clearanceReviewSha256':file_sha256(args.review),
            'sealedMlodManifestSha256':hashes['manifest.json'],'sealedMlodTileStateSha256':file_sha256(target/'mlod-tile-state.json'),
            'unchangedPlacementFileSha256':file_sha256(placements),'unchangedImportPlanSha256':file_sha256(import_plan),
            'unchangedModelsTsvSha256':file_sha256(model_table),'unchangedPlacements':actual_placements,'unchangedProxyRetirements':252,
            'unchangedLootCandidatesSha256':file_sha256(args.plan/'loot-candidates.tsv'),
            'sharedCollisionOwner':OWNER,'physicalReview':overlaps,'nativeValidationPending':True,
            'otherNorthernOverlapHoldsStillApply':True})
        require_new(args.out)
        target.rename(args.out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('geometry','prior-geometry','prior','repaired','prior-review','review','plan','out'):
        parser.add_argument('--'+key,type=Path,required=True)
    seal(parser.parse_args())


if __name__ == '__main__':
    main()
