#!/usr/bin/env python3
"""Prove and stage one source-only carriageway correction at Sybelstraße 15."""

import argparse
from math import ceil, floor
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as etree
from zipfile import ZipFile

from shapely import union_all
from shapely.affinity import translate
from shapely.geometry import MultiPoint, Point, Polygon, box, mapping, shape

from package_catalog import file_sha256, read_json, require_new, write_json
from prepare_street_surfaces import FRAME, OFFSET, tessellate, triangulated
from repair_berlin_5810_surveyed_canopies import GML, surfaces
from review_repaired_berlin_city_overlaps import clip_linear, solid_parts
from surveyed_road_heights import raster_point, sample_dgm
from street_index import TILE as ROAD_TILE_SIZE, StreetIndex
from verify_city_wrp import require
from native_ground import NativeGround


HOUSE = 'DEBE04YY50000LOt'
ROAD = 'cm_fahrbahn.7639'
AXIS = 'c_strassenabschnitte.15132'
TUNNEL = 'c_strassenabschnitte.49273'
TILE = (384000,5818000)


def load_feature(path, identifier):
    found = [row for row in read_json(path)['features'] if row['id']==identifier]
    require(len(found)==1, f'Expected one authoritative feature {identifier}')
    return found[0]


def citygml(archive):
    with ZipFile(archive) as source:
        names = [name for name in source.namelist() if name.endswith('.xml')]
        require(len(names)==1, 'Expected exactly one authoritative CityGML member')
        with source.open(names[0]) as data:
            chain = []
            for ev,element in etree.iterparse(data,events=('start','end')):
                if ev=='start':
                    chain.append(element)
                    continue
                if element.tag.endswith('}Building'):
                    if element.get(GML+'id')==HOUSE:
                        attrs = {node.tag.rsplit('}',1)[-1]:node.text for node in element if node.text and node.text.strip()}
                        tags = {node.tag.rsplit('}',1)[-1] for node in element.iter()}
                        return attrs,tags,surfaces(element)
                    element.clear()
                if element.tag.endswith('}cityObjectMember') and len(chain)>1:
                    chain[-2].remove(element)
                chain.pop()
    raise ValueError(f'{HOUSE} missing in the authoritative archive')


def planar(row):
    return Polygon([p[:2] for p in row['rings'][0]],[[p[:2] for p in ring] for ring in row['rings'][1:]])


def altitude_points(mask, ground):
    points = {p for part in ground.floor_parts(mask,(0,0,0)) for p in part.exterior.coords[:-1]}
    require(points, 'The planned road does not intersect the terrain triangles')
    return [ground.height(*point)+OFFSET for point in sorted(points)]


def sample_terrain(mask, dgm, bdom):
    west,south,east,north = mask.bounds
    xy = [(e+.5,n+.5) for e in range(floor(west),ceil(east)) for n in range(floor(south),ceil(north))
          if mask.covers(Point(e+.5,n+.5))]
    pins = {raster_point(point)[2]:point for point in xy}
    require(len(pins)>=3 and all(raster_point(point)[:2]==TILE for point in xy), 'Independent grid proof has too few same-site samples')
    earth,upper = [sample_dgm(file,TILE,pins.keys()) for file in (dgm,bdom)]
    require(pins.keys()==earth.keys()==upper.keys() and all(value is not None for vals in (earth,upper) for value in vals.values()),
            'A terrain/surface correspondence is missing in the actual road/building overlap')
    return [{'utm':point,'dgm1Mnhn':earth[i],'bdomMnhn':upper[i],'bdomAboveGroundM':upper[i]-earth[i]} for i,point in sorted(pins.items())]


def wall_measurements(walls, road, inset):
    found = []
    for row in walls:
        coords = [item for ring in row['rings'] for item in ring[:-1]]
        side = MultiPoint([p[:2] for p in coords]).convex_hull
        exposed = side.intersection(road)
        if exposed.length<.000001:
            continue
        require(side.geom_type=='LineString' and len(set(tuple(p[:2]) for p in coords))==2, 'The affected source façade is not vertical')
        elevations = sorted({p[2] for p in coords})
        require(elevations==[34.59,37.59], 'Source does not support a solid front extension at the road level')
        found.append({'polygonId':row['polygonId'],'sourceLineUtm':list(side.coords),'elevationIntervalMnhn':elevations,
                      'lengthInsideSourceRoadM':exposed.length,'lengthInsideQuarterMetreInsetM':side.intersection(inset).length})
    require(len(found)==3, 'Expected three distinct measured walls across the affected piece of carriageway')
    return found


def component_counts(geo):
    polygons = list(geo.geoms) if geo.geom_type=='MultiPolygon' else [geo]
    require(all(p.geom_type=='Polygon' for p in polygons), 'Road result requires regular polygonal coverage')
    return len(polygons),sum(len(p.interiors) for p in polygons)


def mesh_projection(row):
    points = row['vertices']
    return union_all([Polygon([points[i][:2] for i in face]) for face in row['faces']])


def verify_local_mesh(original, clipped, exact_mask, ground):
    before, after = [tessellate(geom,ground,'carriageway')[0] for geom in (original,clipped)]
    earlier,later = ({row['name']:row for row in mesh} for mesh in (before,after))
    require(earlier.keys()==later.keys(), 'The narrow trim cannot add or retire whole roadway models')
    proof, altered = [],[]
    for key,old in earlier.items():
        new = later[key]
        origin = old['originUtm']
        require(origin==new['originUtm'] and old['dayzXYZ']==new['dayzXYZ'], 'Roadway anchor changed')
        a,b = [mesh_projection(record) for record in (old,new)]
        mask = translate(exact_mask,-origin[0],-origin[1])
        unexpected = b.symmetric_difference(a.difference(mask)).area
        remaining = b.intersection(mask).area
        require(unexpected<.0002 and remaining<.000001 and new['maxTerrainOffsetErrorM']<.00001,
                'The roadway remesh is not confined to the measured narrow mask')
        if old!=new:
            altered.append(new)
        proof.append({'modelName':key,'originUtm':origin,'originalTriangles':len(old['faces']),'candidateTriangles':len(new['faces']),
                      'coverageOutsideMaskDifferenceM2':unexpected,'coverageInsideMaskM2':remaining,
                      'maxNativeTerrainOffsetErrorM':new['maxTerrainOffsetErrorM'],'changed':old!=new})
    require(altered, 'The removal must reach the independently derived road mesh')
    return proof,altered


def whole_cell_road_index(db,mask,road):
    e,n,_,_ = mask.bounds
    west = FRAME[0]+floor((e-FRAME[0])/ROAD_TILE_SIZE)*ROAD_TILE_SIZE
    south = FRAME[1]+floor((n-FRAME[1])/ROAD_TILE_SIZE)*ROAD_TILE_SIZE
    window = box(west,south,west+ROAD_TILE_SIZE,south+ROAD_TILE_SIZE)
    require(window.covers(mask), 'Expected only one affected native road cell')
    with StreetIndex(db) as index:
        features = dict(index.features('road_carriageways',window.bounds))
        source_receipt = index.metadata['sources']['road_carriageways']['receiptSha256']
    require(ROAD in features and features[ROAD].equals(road), 'Raw and indexed exact road source shapes disagree')
    hits = {key:geom.intersection(mask).area for key,geom in features.items() if geom.intersection(mask).area>.000001}
    require(hits.keys()=={ROAD} and abs(hits[ROAD]-mask.area)<.000001, 'Another road feature also occupies the confirmed building mask')
    before = union_all([g.intersection(window) for g in features.values()])
    after = union_all([(g.difference(mask) if key==ROAD else g).intersection(window) for key,g in features.items()])
    error = before.difference(mask).symmetric_difference(after).area
    require(error<.000001 and after.intersection(mask).area<.000001 and abs(before.area-after.area-mask.area)<.000001,
            'Complete cell clipping changed unrelated carriageway coverage')
    return {'nativeCellBoundsUtm':window.bounds,'allCarriagewayFeatures':sorted(features),'roadSourceReceiptSha256':source_receipt,
            'featureIdsIntersectingMask':sorted(hits),'wholeCellOutsideMaskDifferenceM2':error,
            'wholeCellRemainingInMaskM2':after.intersection(mask).area}


def body_collision(mask,model,terrain):
    solids = solid_parts(model)
    obstructed = []
    for native in terrain.floor_parts(mask,(0,0,0)):
        for corners in triangulated(native):
            plan = Polygon(corners)
            for collision,low,high in solids:
                match = plan.intersection(collision)
                if match.area<=.000000001:
                    continue
                def body(point):
                    return terrain.height(*point)+OFFSET+1.05
                inside = clip_linear(clip_linear(match,lambda p:body(p)-low(p)),lambda p:high(p)-body(p))
                if inside.area:
                    obstructed.append(inside)
    return union_all(obstructed).area


def audit(args):
    pair_proof = read_json(args.preflight)
    source = read_json(args.geometry/'LoD2_384_5818'/'raised-interface-native-source-seal.json')
    model_path = args.geometry/'geometry.json'
    require(source['sourceGeometryAfterRaisedInterfacesSha256']==file_sha256(model_path)
            and pair_proof['officialSourceArchiveSha256']==file_sha256(args.citygml)
            and pair_proof['baseWrpSha256']==file_sha256(args.wrp),'The exact repaired model, survey archive and frozen native terrain are required')
    baseline = [row for row in pair_proof['officialFutureRoadOverlap'] if row['id']==HOUSE and row['roadFeature']==ROAD]
    require(len(baseline)==1 and baseline[0]['roadPlanReadiness']=='carriageway_core_review','The known obstruction review is missing')
    props,tags,shell = citygml(args.citygml)
    require(props['function']=='31001_1010' and tags.isdisjoint({'Opening','Door','OuterCeilingSurface','OuterFloorSurface'}),
            'The building archive now identifies an entrance or overhang')
    cadastral = load_feature(args.alkis,'gebaeudeflaechen.'+HOUSE)
    roadrow,axisrow,tunrow = (load_feature(path,key) for path,key in ((args.road,ROAD),(args.axis,AXIS),(args.tunnel,TUNNEL)))
    ap, rp, ax, tu = cadastral['properties'],roadrow['properties'],axisrow['properties'],tunrow['properties']
    require(ap['uuid']==HOUSE and ap['namlag']=='Sybelstraße 15' and rp['elem_nr']==ax['element_nr']
            and ax['verkehrsebene']==0 and ax['strassenklasse2']=='STRA' and tu['strassenklasse2']=='TUN'
            and ax['endet_bei_vp']==tu['beginnt_bei_vp'], 'Expected the distinct road/tunnel junction and exact survey IDs')
    ground = union_all([planar(row) for row in shell['GroundSurface']])
    cadastral_ground, road, axis, tunnel = [shape(row['geometry']) for row in (cadastral,roadrow,axisrow,tunrow)]
    model = next(row for row in read_json(model_path)['buildings'] if row['cityGmlId']==HOUSE)
    require(shape(model['footprintUtm']).symmetric_difference(ground).area<.001
            and ground.symmetric_difference(cadastral_ground).area<.001
            and {p[2] for row in shell['GroundSurface'] for ring in row['rings'] for p in ring}=={34.59},
            'Authoritative footprints or ground datum disagree outside the permitted survey precision')
    overlap, core = road.intersection(ground),road.buffer(-.25).intersection(ground)
    mask = overlap.intersection(cadastral_ground)
    require(abs(overlap.area-baseline[0]['intersectionAreaM2'])<.00001
            and abs(core.area-baseline[0]['intersectionWithQuarterMetreCarriagewayInsetM2'])<.00001
            and abs(mask.area-overlap.area)<.00001, 'The reviewed encroachment does not exactly match independent footprints')
    walls = wall_measurements(shell['WallSurface'],road,road.buffer(-.25))
    tiles = sample_terrain(mask,args.dgm,args.bdom)
    for cell in tiles:
        point = Point(*cell['utm'])
        roof_hits = [row for row in shell['RoofSurface'] if planar(row).covers(point)]
        require(len(roof_hits)==1 and {p[2] for p in roof_hits[0]['rings'][0]}=={37.59}, 'The lower extension roof bound differs in the matched cells')
        cell['loD2LowExtensionRoofMnhn'] = 37.59
        cell['loD2RoofPolygonId'] = roof_hits[0]['polygonId']
    # The independent surface raster confirms above-ground returns. It samples a higher
    # surface than the 37.59 m LoD2 extension roof and is not the wall or clearance datum.
    require(min(row['bdomAboveGroundM'] for row in tiles)>2., 'A matched current 1m surface cell does not confirm an above-ground object')
    road_index = whole_cell_road_index(args.street_index,mask,road)
    corrected = road.difference(mask)
    require(corrected.is_valid and corrected.difference(road).area<.000001 and corrected.intersection(mask).area<.000001
            and component_counts(road)==component_counts(corrected) and mask.distance(axis)>4. and mask.distance(tunnel)>4.
            and axis.intersection(corrected).equals(axis.intersection(road))
            and tunnel.intersection(corrected).equals(tunnel.intersection(road)), 'Mask would alter road continuity or the measured portal connection')
    with NativeGround(args.wrp,FRAME) as terrain:
        altitudes = altitude_points(mask,terrain)
        mesh_proof,meshes = verify_local_mesh(road,corrected,mask,terrain)
        body_area = body_collision(mask,model,terrain)
    zmin,zmax = min(altitudes),max(altitudes)
    entrance = model['interior']['entrance']
    doorway = [a+b for a,b in zip(model['originUtm'],entrance['localXYZ'],strict=True)]
    require(mask.distance(Point(*doorway[:2]))>2., 'The source mask intersects the current modeled entrance area')
    require(zmax+2.18<37.59 and zmin+1.05>34.59 and 0.<=body_area<=mask.area+.000001,
            'Road or actor height does not fall within the source façade interval')
    require_new(args.out)
    with TemporaryDirectory(prefix='.5818-sybelstrasse.',dir=args.out.parent) as temp:
        final = Path(temp,'sealed')
        final.mkdir()
        for name,kind,geom in (('occupied-carriageway-mask.geojson','confirmed_building_footprint_subtraction',mask),
                               ('reviewed-carriageway.geojson','derived_carriageway_after_confirmed_obstruction_removed',corrected)):
            write_json(final/name,{'type':'FeatureCollection','crs':{'type':'name','properties':{'name':'urn:ogc:def:crs:EPSG::25833'}},
                                   'features':[{'id':ROAD,'type':'Feature','geometry':mapping(geom),
                                                'properties':{'buildingId':HOUSE,'roadFeatureId':ROAD,'sourceDisposition':kind}}]})
        write_json(final/'feature-only-road-mesh-review.json',{'format':'berlin-5818-single-feature-roadway-preview-1','tiles':meshes})
        write_json(final/'sybelstrasse-physical-review.json',{
            'format':'berlin-sybelstrasse-15-ground-level-carriageway-conflict-1','sourceFilesSha256':{key:file_sha256(getattr(args,key))
                for key in ('preflight','citygml','alkis','road','axis','tunnel','dgm','bdom','wrp')},
            'repairedBuildingGeometrySha256':file_sha256(model_path),'buildingId':HOUSE,'buildingAddress':ap['namlag'],
            'buildingType':ap['bezgfk'],'cityGmlAttributes':props,'cityGmlGroundPolygonIds':[row['polygonId'] for row in shell['GroundSurface']],
            'carriagewayFeature':ROAD,'carriagewayOriginalProperties':rp,'roadAxisFeature':AXIS,'roadAxisOriginalProperties':ax,
            'pedestrianTunnelFeature':TUNNEL,'pedestrianTunnelOriginalProperties':tu,'buildingLoD2AlkisGroundDifferenceM2':ground.symmetric_difference(cadastral_ground).area,
            'roadAndBuildingOverlapM2':overlap.area,'roadQuarterMetreInsetOverlapM2':core.area,'exactConfirmedTrimM2':mask.area,
            'groundMeetingWalls':walls,'groundSurfaceAltitudeMnhn':34.59,'nativeFutureRoadOffsetM':OFFSET,'proposedNativeRoadAltitudeMnhn':[zmin,zmax],
            'bodyProbeAboveProposedRoadM':1.05,'bodyHeightCollisionCoverageM2':body_area,'coincidentOfficialRasterCellCentres':tiles,
            'distanceMaskToOfficialCarriagewayAxisM':mask.distance(axis),'distanceMaskToSeparatePedestrianTunnelAxisM':mask.distance(tunnel),
            'componentsAndHolesBefore':component_counts(road),'componentsAndHolesAfter':component_counts(corrected),
            'officialAxisAndTunnelConnectionCoverageUnchanged':True,'clippedCarriagewayCandidateSha256':file_sha256(final/'reviewed-carriageway.geojson'),
            'roadExclusionMaskSha256':file_sha256(final/'occupied-carriageway-mask.geojson'),
            'featureOnlyMeshProofSha256':file_sha256(final/'feature-only-road-mesh-review.json'),'changedLocalFeatureMesh':mesh_proof,
            'wholeCellIndependentRoadIndexCoverage':road_index,'modeledHouseDoorUtm':doorway,
            'distanceMaskToModeledHouseDoorM':mask.distance(Point(*doorway[:2])),
            'sourceMaskOnlyPendingCitywideRoadComposition':True,'underpassGeometrySeparateAndUnchanged':True,
            'worldModified':False,'nativeValidationPending':True})
        require_new(args.out)
        final.rename(args.out)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('geometry','preflight','citygml','alkis','road','axis','tunnel','dgm','bdom','wrp','street-index','out'):
        parser.add_argument('--'+key,type=Path,required=True)
    audit(parser.parse_args())


if __name__=='__main__':
    main()
