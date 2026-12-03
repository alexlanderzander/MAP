#!/usr/bin/env python3
"""Preserve the measured pitched roof and two raised gables of the last held canopy."""

import argparse
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

from shapely import union_all
from shapely.geometry import LineString, Polygon

from package_catalog import file_sha256, read_json, require_new, write_json
from repair_berlin_5810_surveyed_canopies import ROOF_THICKNESS_M
from repair_berlin_5818_measured_canopy import ARCHIVE_SHA256, TILE
from repair_berlin_5818_multipart_canopy import localise, polygon, side_mesh
from repair_berlin_5818_perimeter_canopies import DEFERRED as CANOPY, measured_shells, plan_of
from review_repaired_berlin_city_overlaps import real_conflict, solid_parts
from seal_berlin_5818_canopy_mlod import paired
from verify_city_wrp import require


NEIGHBOR = 'DEBE04YY500008nb'
GABLES = {'UUID_6196533e-f681-417f-aa39-ac523da5913b', 'UUID_b38b7402-7642-4d7d-9693-ed708bcf4951'}


def attribution(model, neighbor, previous_pair):
    collateral = solid_parts(neighbor)
    fallback = [model['collisionBottom'],model['collisionTop']]
    planes, limits = model['collisionComponents'],model['collisionLimits']
    groups = {name:[(shape, interval) for shape,interval in zip(planes,limits,strict=True) if (interval==fallback)==broad]
              for name,broad in (('groundFilledFallback',True),('otherExistingPrisms',False))}
    require([len(groups[name]) for name in groups]==[10,4] and not model.get('roofCollisionSlabs')
            and neighbor['interior']['status']=='exterior_only' and neighbor['interior'].get('entrance') is None,
            'Unexpected collision component count or adjacent entry state')
    fields = ('actualOverlappingCollisionPlanM2','maximumLocalSharedCollisionHeightM','lowestPhysicalIntersectionMnhn')
    results = {}
    for key, components in groups.items():
        scoped = {**model,'collisionComponents':[shape for shape,_ in components],'collisionLimits':[span for _,span in components]}
        overlap = real_conflict(collateral,solid_parts(scoped))
        results[key] = {'componentCount':len(components), **{field:overlap[field] for field in fields}}
    require(all(results['groundFilledFallback'][field]==previous_pair[field] for field in fields)
            and results['otherExistingPrisms']['actualOverlappingCollisionPlanM2']==0.,
            'The existing conflict cannot be independently attributed only to ground-filled fallback')
    return results, union_all([outline for outline,_,_ in collateral])


def measured_roof(model, shell, neighbor_solid):
    origin = model['originUtm']
    require({kind:len(rows) for kind,rows in shell.items()}=={'GroundSurface':1,'RoofSurface':2,'WallSurface':6}
            and origin[2]==40.143, 'Raised gable and exact origin no longer match the isolated survey')
    roof_rows = shell['RoofSurface']
    roofs = {row['polygonId']:plan_of(row,origin) for row in roof_rows}
    ground = shell['GroundSurface'][0]
    require(len(roofs)==2 and len(plan_of(ground,origin))==4
            and {p[2] for p in ground['rings'][0]}=={40.143}
            and all(len(points)==4 and polygon(points).is_valid for points in roofs.values()), 'Invalid measured two-plane roof')
    pads = [polygon(points) for points in roofs.values()]
    require(pads[0].intersection(pads[1]).area<.000000001
            and pads[0].intersection(pads[1]).length>80., 'Roof planes do not adjoin along the measured ridge')
    lower = polygon(plan_of(ground,origin))
    outline = lower.boundary.buffer(.0001)
    roof_vertices = {p for points in roofs.values() for p in points}
    gable_meshes, gable_proof, gable_projections, traces, closure_ids = [],[],[],[],[]
    wall_color = next(row['color'] for row in model['visualSurfaces'] if row.get('kind')=='wall')
    for wall in shell['WallSurface']:
        points = plan_of(wall,origin)
        bases = {p[:2] for p in points if p[2]==0.}
        require(all(p[2]==0. or p in roof_vertices for p in points), 'Wall is independent of the measured roof geometry')
        up = wall['polygonId'] in GABLES
        if up:
            require(not bases and len(points)==3 and min(p[2] for p in points)>5., 'The raised gable reaches into lower space')
            local_projection = polygon(points)
            measured_projection = Polygon([p[:2] for p in wall['rings'][0]])
            buffered = measured_projection.buffer(ROOF_THICKNESS_M)
            distance = measured_projection.distance(neighbor_solid)
            require(0.<local_projection.area<.002 and buffered.intersection(neighbor_solid).area==0. and distance>35.,
                    'Raised surfaces may be responsible for some of the nearby building collision')
            levels = [p[2] for p in wall['rings'][0]]
            gable_meshes.append(side_mesh(points,wall_color))
            gable_projections.append(local_projection)
            gable_proof.append({'polygonId':wall['polygonId'],'surveyedRingUtm':wall['rings'][0],
                'measuredAltitudeIntervalMnhn':[min(levels),max(levels)],'horizontalProjectedM2':local_projection.area,
                'distanceToNeighborCollisionPlanM':distance,'neighborIntersectsAfter60mmPlanBuffer':False})
        else:
            require(len(bases)==2 and bases=={p[:2] for p in points}, 'A ground-reaching wall is more than a perimeter closure')
            trace = LineString(sorted(bases))
            require(trace.difference(outline).length<.000001, 'Ground closure extends beyond the exact measured ground boundary')
            traces.append(trace)
            closure_ids.append(wall['polygonId'])
    roof_plan = union_all(pads)
    require(len(gable_meshes)==2 and len(traces)==4
            and lower.boundary.difference(union_all(traces).buffer(.0001)).length<.000001
            and lower.symmetric_difference(union_all([roof_plan,*gable_projections])).area<.000001
            and abs(lower.difference(roof_plan).area - sum(gable.area for gable in gable_projections))<.000001,
            'Surveyed roof and two raised gables do not close exactly over the same ground ring')
    old_roof = [row for row in model['visualSurfaces'] if row.get('kind')=='roof']
    require(len(old_roof)==1 and len(old_roof[0]['faces'])==4, 'Expected exactly four original roof triangles')
    cover = defaultdict(list)
    slabs = []
    for face in old_roof[0]['faces']:
        points = [old_roof[0]['vertices'][ix] for ix in face]
        choices = [pid for pid,corners in roofs.items() if {tuple(p) for p in points}.issubset(corners)]
        require(len(points)==3 and len(choices)==1, 'A roof triangle lacks one exact surveyed polygon')
        cover[choices[0]].append(polygon(points))
        slabs.append({'top':points,'thickness':ROOF_THICKNESS_M})
    require(cover.keys()==roofs.keys() and all(len(triangles)==2 and
            polygon(roofs[pid]).symmetric_difference(union_all(triangles)).area<.000001 for pid,triangles in cover.items()),
            'Modeled roof triangles do not preserve both measured roof polygons')
    return [old_roof[0],*gable_meshes], slabs, {'roofPolygons':roof_rows,'groundPolygonId':ground['polygonId'],
        'roofAreaM2':roof_plan.area,'roofAndGableGroundDisagreementM2':lower.symmetric_difference(union_all([roof_plan,*gable_projections])).area,
        'groundClosureWallIds':closure_ids,'raisedGables':gable_proof,'gableDedicatedCollisionUnverified':True,
        'minimumRoofCollisionMnhn':origin[2]+min(p[2]-ROOF_THICKNESS_M for slab in slabs for p in slab['top'])}


def derive(args):
    old_geo, old_placement = args.geometry/'geometry.json',args.geometry/'placements.json'
    prior_proof = args.geometry/'perimeter-canopy-geometry-proof.json'
    prior = read_json(prior_proof)
    review = read_json(args.review)
    require(prior['format']=='berlin-5818-perimeter-only-surveyed-canopies-1' and prior['tile']==TILE
            and prior['repairedGeometrySha256']==file_sha256(old_geo)==review['sourceGeometrySha256']
            and prior['effectivePlacementFileSha256']==file_sha256(old_placement), 'Expected the prior five-canopy derivative')
    geometry, placements = read_json(old_geo),read_json(old_placement)
    models = {row['cityGmlId']:row for row in geometry['buildings'] if row['cityGmlId'] in (CANOPY,NEIGHBOR)}
    placement = next(row for row in placements['buildings'] if row['id']==CANOPY)
    require(len(geometry['buildings'])==len(placements['buildings'])==713 and models.keys()=={CANOPY,NEIGHBOR}, 'Incomplete source tile')
    canopy,neighbor = models[CANOPY],models[NEIGHBOR]
    shell = measured_shells(args.archive)[CANOPY]
    exact = paired(review,(CANOPY,NEIGHBOR))
    measured = [row for row in shell['WallSurface'] if row['polygonId'] in GABLES]
    require(measured==prior['deferredElevatedRoofInterface']['surveyedSurfaces']
            and exact['resolvedClass']=='material_solid_collision_review', 'Expected the last deliberately deferred material conflict')
    causes, footprint = attribution(canopy,neighbor,exact)
    visual,slabs,evidence = measured_roof(canopy,shell,footprint)
    interior = canopy['interior']
    slots = [slot['id'] for slot in interior['lootSlots']]
    require(placement['interior']==interior and len(slots)==3 and len(canopy['roadway']['faces'])==14
            and interior['entrance']['widthM']==1.35 and exact['doorCollisionProbes'][CANOPY]['maximumBlockedWidthM']==0.,
            'The only doorway must remain identifiable as the exact synthesized canopy entrance')
    canopy.pop('roadway')
    canopy['interior'] = {'status':'surveyed_overhead_structure','lootSlots':[]}
    placement['interior'] = canopy['interior']
    canopy['visualSurfaces'] = visual
    canopy['collisionComponents'],canopy['collisionLimits'] = [],[]
    canopy['roofCollisionSlabs'] = slabs
    canopy['collisionBottom'] = min(p[2]-ROOF_THICKNESS_M for slab in slabs for p in slab['top'])
    canopy['collisionTop'] = max(p[2] for slab in slabs for p in slab['top'])
    require_new(args.out)
    with TemporaryDirectory(prefix='.5818-gabled-canopy.',dir=args.out.parent) as temp:
        result = Path(temp,'sealed')
        result.mkdir()
        write_json(result/'geometry.json',geometry)
        write_json(result/'placements.json',placements)
        write_json(result/'gabled-canopy-geometry-proof.json', {
            'format':'berlin-5818-gabled-survey-canopy-1','tile':TILE,'officialId':CANOPY,'neighborId':NEIGHBOR,
            'precedingGeometryProofSha256':file_sha256(prior_proof),'priorGeometrySha256':file_sha256(old_geo),
            'priorPlacementFileSha256':file_sha256(old_placement),'priorClearanceSha256':file_sha256(args.review),
            'repairedGeometrySha256':file_sha256(result/'geometry.json'),'repairedPlacementFileSha256':file_sha256(result/'placements.json'),
            'officialArchiveSha256':ARCHIVE_SHA256,'priorCollisionAttribution':causes,'survey':evidence,
            'removedSourceLootSlotIds':slots,'removedArtificialRoadwayFaces':14,'removedArtificialDoor':interior['entrance'],
            'adjacentExteriorOnly':True,'modeledRoofThicknessM':ROOF_THICKNESS_M,'nativeValidationPending':True})
        require_new(args.out)
        result.rename(args.out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('geometry','archive','review','out'):
        parser.add_argument('--'+key,type=Path,required=True)
    derive(parser.parse_args())


if __name__=='__main__':
    main()
