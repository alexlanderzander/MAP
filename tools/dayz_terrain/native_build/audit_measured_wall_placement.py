#!/usr/bin/env python3
"""Read exact terrain/body evidence for a measured wall before native placement."""

import argparse
from hashlib import sha256
from itertools import product
import json
from math import ceil, floor, fsum, hypot
from pathlib import Path
from struct import pack, unpack
import sys

import shapely
from shapely import affinity
from shapely.geometry import LineString, MultiPoint, Point, Polygon, box, shape
from shapely.ops import unary_union

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / path) for path in ('dayz_assets', 'native_roads')]
from native_ground import NativeGround
from street_index import LAYERS, StreetIndex
from verify_city_wrp import ORIGIN, digest, odol_bounds, objects, prefix_end

FRAME = (368000., 5796000., 417152., 5845152.)
BODY_M = 1.05
FOUNDATION_MARGIN_M = .05
EPSILON = 1e-6
NEAR_STOCK_M = 110.
WALL_NAMES = ('DEBEATKB100008S5', 'DEBEATKB100008SM')


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def f32(value):
    return unpack('<f', pack('<f', value))[0]


def read_json(path):
    return json.loads(path.read_bytes())


def ring_area(ring):
    if len(ring) < 3:
        return 0.
    return abs(fsum(a[0]*b[1]-a[1]*b[0] for a,b in zip(ring, ring[1:]+ring[:1], strict=True)))/2.


def ring_below(values, cutoff):
    """Clip a ring to an affine height threshold in one grid triangle."""
    out = []
    for (x,y,z),(u,v,w) in zip(values, values[1:]+values[:1], strict=True):
        if z <= cutoff:
            out.append((x,y))
        if (z <= cutoff) != (w <= cutoff):
            at = (cutoff-z)/(w-z)
            out.append((x+at*(u-x), y+at*(v-y)))
    return ring_area(out)


def exact_terrain_area(ground, cover, origin, wall_base, wall_top):
    if cover.is_empty or cover.area < EPSILON:
        return {'areaM2': 0., 'terrainTriangles': 0, 'bodyIntersectionAreaM2': 0., 'exposedAreaM2': 0.}
    east,north,_ = origin
    local = affinity.translate(cover, xoff=-east, yoff=-north)
    pieces = []
    for clipped in ground.floor_parts(local, origin):
        for polygon in shapely.get_parts(clipped):
            if polygon.geom_type == 'Polygon' and polygon.area > 1e-9:
                rings = [polygon.exterior, *polygon.interiors]
                heights = [[(e,n,ground.height(e+east,n+north)) for e,n in ring.coords[:-1]] for ring in rings]
                pieces.append((polygon.area, heights))
    areas,heights = zip(*pieces, strict=True)
    require(abs(sum(areas)-cover.area)<=1e-5, 'Native triangle clipping lost measured wall coverage')
    flat = [z for patch in heights for ring in patch for _,_,z in ring]
    sections = []
    for level in (.05,BODY_M):
        sections.append(max(0.,fsum(ring_below(rings[0],wall_top-level)-fsum(
            ring_below(hole,wall_top-level) for hole in rings[1:]) for rings in heights)))
    return {'areaM2':float(cover.area),'terrainTriangles':len(pieces),'nativeTerrainMinMNHN':min(flat),
            'nativeTerrainMaxMNHN':max(flat),'minWallExposureM':wall_top-max(flat),'maxWallExposureM':wall_top-min(flat),
            'maxFoundationGapM': max(0.,wall_base-min(flat)), 'bodyIntersectionAreaM2':sections[1], 'exposedAreaM2':sections[0]}


def triangle_breaks(ground, route):
    begin,end = route.coords
    a = [(x-base)/ground.step for x,base in zip(begin,ORIGIN,strict=True)]
    v = [(x-base)/ground.step - y for x,base,y in zip(end,ORIGIN,a,strict=True)]
    edges={0.,1.}
    for start,delta in zip(a,v,strict=True):
        if abs(delta)>1e-12:
            lo,hi=sorted((start,start+delta))
            edges.update((at-start)/delta for at in range(floor(lo)+1,ceil(hi)))
    sequence=sorted(edges); diagonal=sum(v)
    if abs(diagonal)>1e-12:
        for low,high in zip(sequence,sequence[1:]):
            t=(low+high)/2.
            cell_sum=sum(floor(x+t*d) for x,d in zip(a,v,strict=True))
            diag=(cell_sum+1-sum(a))/diagonal
            if low<diag<high:
                edges.add(diag)
    return edges


def fraction_below(h0,h1,limit):
    if max(h0,h1)<=limit:
        return 1.
    if min(h0,h1)>=limit:
        return 0.
    return (limit-min(h0,h1))/abs(h1-h0)


def measured_transects(ground, wall, street, top):
    corners=list(wall.minimum_rotated_rectangle.exterior.coords)
    a,b=max(zip(corners,corners[1:]),key=lambda row:hypot(row[1][0]-row[0][0], row[1][1]-row[0][1]))
    length=hypot(b[0]-a[0],b[1]-a[1]); u=((b[0]-a[0])/length,(b[1]-a[1])/length)
    centre=wall.centroid.coords[0]; perpendicular=(-u[1],u[0]); routes=[]
    for fraction in (.25,.50,.75):
        point=[value+(fraction-.5)*length*axis for value,axis in zip(centre,u,strict=True)]
        section=LineString(([value-6*axis for value,axis in zip(point,perpendicular,strict=True)],
                            [value+6*axis for value,axis in zip(point,perpendicular,strict=True)]))
        wall_parts=section.intersection(wall)
        require(wall_parts.length>EPSILON, 'A diagnostic transverse route missed the thin wall')
        crossings=triangle_breaks(ground,section)
        for cover in (wall_parts,section.intersection(street)):
            for geometry in shapely.get_parts(cover):
                if geometry.geom_type in ('LineString','Point') and not geometry.is_empty:
                    crossings.update(section.project(Point(x,y),normalized=True) for x,y in geometry.coords)
        breaks=sorted(crossings)
        heights=[ground.height(*section.interpolate(t,normalized=True).coords[0]) for t in breaks]
        wall_body,road_body=0.,0.
        for start,end,h0,h1 in zip(breaks[:-1],breaks[1:],heights[:-1],heights[1:],strict=True):
            middle=section.interpolate((start+end)/2.,normalized=True)
            if wall.covers(middle):
                width=section.length*(end-start)*fraction_below(h0,h1,top-BODY_M)
                wall_body+=width
                if street.covers(middle):
                    road_body+=width
        routes.append({'wallLengthFraction':fraction,'routeEndpointsUtm':list(section.coords),'routeLengthM':section.length,
                       'exactBreakpoints':len(breaks),'terrainMinMNHN':min(heights),'terrainMaxMNHN':max(heights),
                       'wallCrossingWidthM':wall_parts.length,'standingBodyIntersectionWidthM':wall_body,
                       'standingBodyIntersectionInCarriagewayWidthM':road_body})
    return routes


def stock_box(low,high,pose):
    local = list(product(*zip(low,high,strict=True)))
    points=[]
    for e,h,n in local:
        points.append(tuple(pose[9+i]+pose[i]*e+pose[3+i]*h+pose[6+i]*n for i in range(3)))
    return (MultiPoint([(e+ORIGIN[0],n+ORIGIN[1]) for e,_,n in points]).convex_hull,
            min(h for _,h,_ in points),max(h for _,h,_ in points))


def probe(args):
    source=read_json(args.source_proof); dgm=read_json(args.terrain_proof); data=read_json(args.geometry); manifest=read_json(args.mlod_manifest)
    ready=read_json(args.world_proof)
    wrp_sha=digest(args.world)
    geometry_sha=digest(args.geometry)
    placement_sha=digest(args.buildings)
    checkpoint=args.buildings.parent/'tile-state.json'
    require(wrp_sha==source['editableWrpSha256']==dgm['editableWorldSha256']==ready['editableWrpSha256'] and
            geometry_sha==source['modelGeometrySha256']==dgm['wallGeometrySha256'] and
            digest(args.mlod_manifest)==source['mlodManifestSha256'] and digest(checkpoint)==source['tileStateSha256'] and
            placement_sha==read_json(checkpoint)['sha256'][args.buildings.name],
            'The wall geometry or actual held 5818 terrain differs from its evidence')
    models={m['cityGmlId']:m for m in data['buildings'] if m['cityGmlId'] in args.id}
    manifest_models={m['cityGmlId']:m for m in manifest['buildings'] if m['cityGmlId'] in args.id}
    require(models.keys()==manifest_models.keys()==set(args.id), 'An explicitly requested wall is missing')
    official_building_shapes=[shape(row['footprintUtm']) for row in read_json(args.buildings)['buildings']]
    buildings=shapely.STRtree(official_building_shapes)
    wall_data={}
    for ident,row in models.items():
        geometry=shape(row['footprintUtm']); east,north,base=row['originUtm']; official=source['records'][ident]
        native=unary_union([Polygon([(east+f32(x),north+f32(z)) for x,z in solid]) for solid in row['collisionComponents']])
        top=base+f32(row['collisionTop'])
        item=manifest_models[ident]; file=args.mlod_manifest.parent/item['file']
        require(digest(file)==item['sha256']==official['mlodSha256'] and row['collisionBottom']==0 and row.get('collisionLimits') is None
                and abs(top-official['topMNHN'])<=1e-6 and base==official['bottomMNHN']
                and native.symmetric_difference(geometry).area<=1e-5, f'Measured solid changed for {ident}')
        area_buildings=fsum(geometry.intersection(official_building_shapes[i]).area for i in buildings.query(geometry,predicate='intersects'))
        require(area_buildings<=EPSILON, f'Unexpected proposed building footprint overlap for {ident}')
        wall_data[ident]={'origin':(east,north,base),'native':native,'top':top,'asset':item,'stock':[], 'unresolved':[], 'nearbyFutureBuildingOverlapM2':area_buildings}
    with NativeGround(args.world,FRAME) as ground, StreetIndex(args.street_db) as streets:
        worlds_read=0
        bounds_cache={}; native_paths={row['asset']['nativeModelPath'].lower().replace('\\','/') for row in wall_data.values()}
        for wrp_id,model,transform,raw in objects(ground.wrp,prefix_end(ground.wrp)):
            worlds_read+=1
            require(model not in native_paths, 'A measured wall path is already present in the editable WRP')
            for wall in wall_data.values():
                e,n,_=wall['origin']; x,_,z=transform[9:]; d=hypot(x+ORIGIN[0]-e,z+ORIGIN[1]-n)
                if d>NEAR_STOCK_M:
                    continue
                if not model.startswith('dz/') or not (args.stock/model).is_file():
                    wall['unresolved'].append({'wrpId':wrp_id,'model':model,'anchorDistanceM':d});continue
                if model not in bounds_cache:
                    bounds_cache[model]=odol_bounds(args.stock/model)[:2]
                quad,low,high=stock_box(*bounds_cache[model],transform)
                native=wall['native']; physical=native.intersection(quad).area
                vertical=max(0.,min(high,wall['top'])-max(low,wall['origin'][2]))
                wall['stock'].append({'wrpId':wrp_id,'model':model,'anchorXYZ':transform[9:],'rawRecordSha256':sha256(raw).hexdigest(),
                                      'minimumHorizontalModelBoundClearanceM':native.distance(quad),'footprintOverlapM2':physical,
                                      'verticalEnvelopeOverlapM':vertical,'physicalBoundsOverlap':physical>EPSILON and vertical>EPSILON})
        require(worlds_read==ready['editableObjectCount'], 'Held world object count changed')
        details={}
        for ident,wall in wall_data.items():
            region=wall['native']; origin=wall['origin']; base=origin[2]; top=wall['top']; extent=region.buffer(12).bounds
            road_sources={}; road_geometry={}
            for category,layer in LAYERS:
                records=[(key,geometry) for key,geometry in streets.features(layer,extent) if geometry.intersects(box(*extent))]
                road_geometry[category]=unary_union([geometry for _,geometry in records])
                road_sources[category]=[{'sourceId':key,'wallOverlapM2':region.intersection(geometry).area}
                                        for key,geometry in records if region.intersection(geometry).area>EPSILON]
            road=exact_terrain_area(ground,region.intersection(road_geometry['carriageway']),origin,base,top)
            sidewalk=exact_terrain_area(ground,region.intersection(road_geometry['sidewalk']),origin,base,top)
            all_area=exact_terrain_area(ground,region,origin,base,top)
            transects=measured_transects(ground,region,road_geometry['carriageway'],top)
            blockers=[]
            if any(row['physicalBoundsOverlap'] for row in wall['stock']) or wall['unresolved']:
                blockers.append('existing_model_bounds_need_local_review')
            if all_area['maxFoundationGapM']>FOUNDATION_MARGIN_M:
                blockers.append('foundation_gap_above_50_mm')
            if road['bodyIntersectionAreaM2']>EPSILON:
                blockers.append('official_carriageway_projects_into_wall_at_held_world_standing_body_height')
            elif road['exposedAreaM2']>EPSILON or sidewalk['exposedAreaM2']>EPSILON:
                blockers.append('official_road_or_sidewalk_crosses_exposed_wall_at_held_terrain')
            details[ident]={'classification':'held' if blockers else 'placement_candidate','reasons':blockers,
                            'nativeModelPath':wall['asset']['nativeModelPath'],'sourceMlodSha256':wall['asset']['sha256'],
                            'wallBaseMNHN':base,'wallTopF32MNHN':top,'officialFutureBuildingOverlapM2':wall['nearbyFutureBuildingOverlapM2'],
                            'wholeFootprintTerrain':all_area,'officialCarriagewayTerrain':road,'officialSidewalkTerrain':sidewalk,
                            'officialRoadFeatures':road_sources,'exactTransverseBodyControls':transects,
                            'nearbyStockBounds':sorted(wall['stock'],key=lambda x:x['minimumHorizontalModelBoundClearanceM']),
                            'nearbyUnverifiedPlacedModels':wall['unresolved']}
        return {'format':'berlin-measured-wall-placement-diagnosis-1','scope':'Held Berlin editable WRP and actual 12 m terrain; projected street polygons and static body probes',
                'heldWrpSha256':wrp_sha,'heldWorldProofSha256':digest(args.world_proof),'heldWorldObjectCount':worlds_read,
                'sourceInfrastructureProofSha256':digest(args.source_proof),'sourceDgmComparisonProofSha256':digest(args.terrain_proof),
                'sourceWallGeometrySha256':geometry_sha,'sourceWallMlodManifestSha256':digest(args.mlod_manifest),
                'sourceHeldBuildingPlacementSha256':placement_sha,'sourceHeldTileCheckpointSha256':digest(checkpoint),
                'stockGeometryBoundsSha256':{k:digest(args.stock/k) for k in sorted(bounds_cache)},
                'streetSpatialIndexReceiptSha256':streets.receipt_sha256,'nativeTerrainGridM':ground.step,
                'standingBodyProbeM':BODY_M,'foundationMaximumGapM':FOUNDATION_MARGIN_M,'nearbyStockAnchorWindowM':NEAR_STOCK_M,
                'measuredTransportLayerElevationAvailable':False,'walls':details,'gameTestRun':False,'worldChanged':False}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('world','world-proof','source-proof','terrain-proof','geometry','mlod-manifest','buildings','stock','street-db','out'):
        parser.add_argument('--'+name,required=True,type=Path)
    parser.add_argument('--id',nargs='+',default=WALL_NAMES)
    args=parser.parse_args()
    result=probe(args)
    with args.out.open('x') as out:
        json.dump(result,out,indent=2,allow_nan=False);out.write('\n')


if __name__=='__main__':
    main()
