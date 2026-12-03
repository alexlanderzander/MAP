#!/usr/bin/env python3
"""Bind the unresolved lower grade to Havel-25 and prepare an exact source-only hold."""

import argparse
import csv
from math import hypot
from pathlib import Path
from tempfile import TemporaryDirectory

from shapely import union_all
from shapely.geometry import LineString, MultiPoint, Point, Polygon, box, mapping, shape

from audit_charlottenburg_underpass import (FRAME, LANES, corresponding_chain, feature_map, length_at_or_above, lines,
                                           polygon_terrain_extrema, terrain_area_above)
from native_ground import NativeGround
from package_catalog import file_sha256, read_json, require_new, write_json
from prepare_street_surfaces import OFFSET
from review_repaired_berlin_city_overlaps import solid_parts
from verify_city_wrp import require


STRUCTURE = 'b_bauwerke.18505'
PEDESTRIAN_CLEARANCE = 2.18
REFERENCE_VEHICLE_CLEARANCE = 4.60
PORTAL_MARGIN_M = 15.
SECTION_STEP_M = 4.


def measure_deck(source):
    origin = source['originUtm']
    visual = source['visual']
    top = max(p[2] for p in visual['vertices'])
    deck = union_all([Polygon([(origin[0]+visual['vertices'][ix][0],origin[1]+visual['vertices'][ix][1]) for ix in face])
                      for face in visual['faces'] if all(visual['vertices'][ix][2]==top for ix in face)])
    low = origin[2]+min(p[2] for mesh in source['colliders'] for p in mesh['vertices'])
    require(deck.is_valid and deck.geom_type=='Polygon' and abs(deck.area-4104.167844515169)<.000001
            and abs(low-38.795)<.000001 and abs(origin[2]+top-39.795)<.000001,
            'Expected the original exact surveyed 38.795/39.795 m NHN upper structure')
    return deck,low


def verified_sources(args, audit):
    ready = read_json(args.ready)
    acceptance = read_json(args.havel_native_proof)
    model_stage = args.city_geometry
    city_proof = read_json(model_stage/'LoD2_384_5818'/'raised-interface-native-source-seal.json')
    city_models = read_json(model_stage/'geometry.json')['buildings']
    signed_path = args.signed/'proof.json'
    signed = read_json(signed_path)
    index_path = args.signed/'shard'/'city-model-index.json'
    index = read_json(index_path)
    manifest_path = model_stage/'LoD2_384_5818'/'manifest.json'
    manifest = read_json(manifest_path)
    original_mlods = {row['cityGmlId']:(row['nativeModelPath'].replace('\\','/').lower(),row['sha256']) for row in manifest['buildings']}
    native = {row['cityGmlId']:(row['path'].replace('\\','/').lower(),row['mlodSha256'])
              for tile in index['tiles'] for row in tile['models']}
    require(ready['editableWrpSha256']==file_sha256(args.wrp) and acceptance['readyProofSha256']==file_sha256(args.ready)
            and ready['editableTerrainAndMaterialPrefixSha256']==audit['terrainAndMaterialPrefixSha256']
            and acceptance['primaryNative']['protonExit']==acceptance['primaryNative']['windowsCompilerExit']==0,
            'Expected the same terrain prefix and genuine Havel-25 native acceptance')
    require(city_proof['sourceGeometryAfterRaisedInterfacesSha256']==file_sha256(model_stage/'geometry.json')
            and city_proof['sealedManifestSha256']==file_sha256(manifest_path)
            and signed['cityModelIndexSha256']==file_sha256(index_path)
            and signed['verifiedNativeModelCount']==len(city_models)==len(original_mlods)==len(native)==713
            and original_mlods==native and native.keys()=={row['cityGmlId'] for row in city_models},
            'The planned 5818 models do not match exact signed ODOL ancestry')
    archive_name, = signed['archivesSha256']
    require(signed['signatureVerifiedWithFixtureKey'] is True
            and archive_name=='berlin_city_lod2_384_5818.pbo'
            and file_sha256(args.signed/'verified'/archive_name)==signed['archivesSha256'][archive_name],
            'The exact 5818 signed native package changed')
    foundations = {filename.name:file_sha256(filename) for filename in (args.audit,args.havel_native_proof,args.ready,manifest_path,
                                                                      signed_path,index_path)}
    foundations.update({'havel25EditableWrpSha256':ready['editableWrpSha256'],
        'havel25TerrainPrefixSha256':ready['editableTerrainAndMaterialPrefixSha256'],
        'havel25BakedWrpSha256':acceptance['primaryNative']['bakedWrpSha256'],'northCityPboSha256':signed['archivesSha256'][archive_name],
        'northCityPhysicsReadbackSha256':signed['physicsReadbackSha256']})
    return foundations,city_models


def bounds_slice(line,first,last):
    a,b = line.interpolate(first),line.interpolate(last)
    dx,dy = b.x-a.x,b.y-a.y
    dist = hypot(dx,dy)
    ux,uy = -dy/dist,dx/dist
    width = 32.
    return Polygon([(a.x+ux*width,a.y+uy*width),(b.x+ux*width,b.y+uy*width),
                    (b.x-ux*width,b.y-uy*width),(a.x-ux*width,a.y-uy*width)])


def body_sources(models, below, open_approaches):
    corridor = below.union(open_approaches)
    selected = []
    for model in models:
        origin = model['originUtm']
        local = [p for shape_ in model['collisionComponents'] for p in shape_]
        local.extend(p[:2] for slab in model.get('roofCollisionSlabs',[]) for p in slab['top'])
        local.extend(p[:2] for solid in model.get('raisedInterfacePrisms',[]) for p in solid['vertices'])
        if not local:
            continue
        eu,no,high = origin
        neighborhood = box(eu+min(p[0] for p in local),no+min(p[1] for p in local),
                           eu+max(p[0] for p in local),no+max(p[1] for p in local))
        if not neighborhood.intersects(corridor):
            continue
        prisms = solid_parts(model)
        hulls = [outline for outline,_,_ in prisms]+[MultiPoint([(eu+p[0],no+p[1]) for p in mesh['vertices']]).convex_hull
                                                      for mesh in model.get('raisedInterfacePrisms',[])]
        plan = union_all(hulls)
        deck_area, approach_area = [plan.intersection(region).area for region in (below,open_approaches)]
        if max(deck_area,approach_area)>.000001:
            selected.append({'officialId':model['cityGmlId'],'exactAssetPath':model['nativeModelPath'],
                             'collisionProjectionUnderSlabM2':deck_area,'collisionProjectionOnApproachesM2':approach_area})
    return selected


def section_rows(chain,lanes,ground,cap,range_stations,special):
    start,end = range_stations
    exact = {start+i*SECTION_STEP_M for i in range(int((end-start)/SECTION_STEP_M)+1)}|{end}|set(special)
    uv = []
    for s in sorted(exact):
        if not start<=s<=end:
            continue
        location = chain.interpolate(s)
        a,b = chain.interpolate(max(0.,s-.005)),chain.interpolate(min(chain.length,s+.005))
        dx,dy = b.x-a.x,b.y-a.y
        distance = hypot(dx,dy)
        left,right = [Point(location.x+side*dy*32./distance,location.y-side*dx*32./distance) for side in (-1,1)]
        cross = LineString((left,right))
        for lane,shape_ in lanes.items():
            for i,region in enumerate(lines(shape_.intersection(cross))):
                values = [Point(region.coords[0]),region.interpolate(.5,normalized=True),Point(region.coords[-1])]
                values.sort(key=cross.project)
                for name,p in zip(('edge_a','middle','edge_b'),values,strict=True):
                    uv.append({'stationAlongOfficialRouteM':round(s,6),'roadFeatureId':lane,'crossSectionComponent':i+1,
                        'sampleRole':name,'utmE':round(p.x,6),'utmN':round(p.y,6),'underSurveyedCap':cap.covers(p),
                        'existingMapTerrainMnhn':round(ground.height(p.x,p.y),6),'surveyedAbsolutePavementMnhn':None})
    require(all(any(row['roadFeatureId']==key and row['underSurveyedCap'] for row in uv) for key in lanes),
            'The requested acquisition points miss one measured carriageway under the slab')
    return uv


def geojson(path,features):
    write_json(path,{'type':'FeatureCollection','crs':{'type':'name','properties':{'name':'urn:ogc:def:crs:EPSG::25833'}},
        'features':[{'id':key,'type':'Feature','geometry':mapping(geom),'properties':props} for key,geom,props in features]})


def run(args):
    baseline = read_json(args.audit)
    sources,city_models = verified_sources(args,baseline)
    deck,under = measure_deck(read_json(args.deck))
    paths = (args.deck,args.road,args.segments,args.structures,args.lane_clearances)
    require(all(baseline['sourcePins'].get(str(path.resolve()))==file_sha256(path) for path in paths),
            'The measured footprint or source route differs from the accepted survey audit')
    official_roads = feature_map(args.road)
    lanes = {key:shape(official_roads[key]['geometry']) for key in LANES}
    chain = corresponding_chain(feature_map(args.segments))
    tunnel, = [entry for entry in feature_map(args.structures).values() if entry['id']==STRUCTURE]
    require(not shape(tunnel['geometry']).has_z,'Recheck the blocker: official structure now has absolute height coordinates')
    clipped, = lines(chain.intersection(deck))
    north,south = sorted(chain.project(Point(terminal)) for terminal in (clipped.coords[0],clipped.coords[-1]))
    c_start,c_end = north-PORTAL_MARGIN_M,south+PORTAL_MARGIN_M
    window = bounds_slice(chain,c_start,c_end)
    blocked = {key:poly.intersection(deck) for key,poly in lanes.items()}
    below = union_all(list(blocked.values()))
    full_road = union_all([poly.intersection(window) for poly in lanes.values()])
    approaches = full_road.difference(below)
    require(window.covers(below) and abs(below.area-sum(poly.area for poly in blocked.values()))<.000001,
            'The two lane footprints are not correctly bounded by the acquisition window')
    lane_marks = [row for row in feature_map(args.lane_clearances).values() if row['properties']['elem_nr']=='39530028_39530027.01'
                  and row['properties']['hoehe']==REFERENCE_VEHICLE_CLEARANCE]
    same_structure = [row for row in lane_marks if row['properties']['lrp']=='1' and deck.covers(shape(row['geometry']))]
    require(len(lane_marks)==6 and not same_structure and all(not shape(row['geometry']).has_z for row in lane_marks),
            'Recheck the blocker: a bridge clearance point now matches an absolute geometry')
    with NativeGround(args.wrp,FRAME) as terrain:
        metrics = {}
        for target in (PEDESTRIAN_CLEARANCE,REFERENCE_VEHICLE_CLEARANCE):
            level = under-OFFSET-target
            metrics[str(target)] = {'referenceClearanceM':target,
                'targetIsCaseStudyThreshold':True,'nativeRoadwayOffsetM':OFFSET,'candidateCenterlineBlockedLengthM':length_at_or_above(terrain,clipped,level),
                'carriagewayAreaBelowClearanceM2':{key:terrain_area_above(terrain,poly,level) for key,poly in blocked.items()}}
        marks = [north,south,*[chain.project(shape(row['geometry'])) for row in lane_marks]]
        samples = section_rows(chain,lanes,terrain,deck,(c_start,c_end),marks)
        extremes = polygon_terrain_extrema(terrain,below)
    require(metrics[str(PEDESTRIAN_CLEARANCE)]['candidateCenterlineBlockedLengthM']>0.
            and abs(metrics[str(REFERENCE_VEHICLE_CLEARANCE)]['candidateCenterlineBlockedLengthM']-clipped.length)<.000001,
            'Do not hold unconditionally: exact headroom feasibility has changed')
    building_checks = body_sources(city_models,below,approaches)
    require_new(args.out)
    with TemporaryDirectory(prefix='.5818-underpass-capture.',dir=args.out.parent) as temp:
        result = Path(temp,'sealed')
        result.mkdir()
        geojson(result/'lower-road-coverage-hold.geojson',[(key,poly,{'roadFeatureId':key,'tunnelStructureId':STRUCTURE,
                    'reason':'absolute_lower_grade_unconfirmed_and_current_terrain_blocks_route',
                    'preferredScope':'exclude_ground_draped_roadway_and_navigation_until_measured_lower_grade'}) for key,poly in blocked.items()])
        geojson(result/'survey-coverage.geojson',[
            ('official-carriageways-plus-portal-approaches',full_road,{'crs':'EPSG:25833','requestedHeightDatum':'DHHN2016',
               'coverageMarginAlongRouteM':PORTAL_MARGIN_M,'priority':'Both lanes, road edges, approach tie-ins, lower deck clearance and retaining faces'}),
            ('capture-context-envelope',window,{'crs':'EPSG:25833','requestedHeightDatum':'DHHN2016',
                                               'priority':'Survey context for portals and retaining faces'})])
        with (result/'survey-sections.csv').open('x',encoding='utf-8',newline='') as file:
            writer=csv.DictWriter(file,fieldnames=list(samples[0]),lineterminator='\n')
            writer.writeheader()
            writer.writerows(samples)
        write_json(result/'havel25-underpass-hold-and-survey.json',{
            'format':'berlin-5818-havel25-charlottenburg-lower-grade-intake-1','scope':'source_only_no_world_change',
            'sourceProofs':sources,'officialTunnelId':STRUCTURE,'officialObjectRegistryNumber':tunnel['properties']['bauwerksnummer'],
            'surveyedSlabUndersideMnhn':under,'nativeTerrainUnderLaneProjectionMnhn':extremes,
            'surveyedRouteLengthBelowSlabM':clipped.length,'roadAtTerrainOffsetClearanceChecks':metrics,
            'openApproachCoverageM2':approaches.area,'laneHoldAreasM2':{key:poly.area for key,poly in blocked.items()},
            'routeSurveyStationRangeM':[c_start,c_end],'capPortalStationsM':[north,south],
            'transverseSurveyRowCount':len(samples),'absolutePavementMeasurementsProvided':0,
            'surveySamplesCsvSha256':file_sha256(result/'survey-sections.csv'),'coverageSha256':file_sha256(result/'survey-coverage.geojson'),
            'sourceOnlyRoadHoldMaskSha256':file_sha256(result/'lower-road-coverage-hold.geojson'),
            'signedCityModelsScreenedForProjectedCollision':len(city_models),'signedCityModelProjectedContacts':building_checks,
            'portalRetainingWallsAwaitingLowerGrade':baseline['remainingWallChecks'],
            'officialClearancePointCount':len(lane_marks),'matchedAbsoluteClearancePointCount':len(same_structure),
            'sourceHoldOnly':True,'lowerRoadMeshGenerated':False,'worldModified':False,'nativeCompilerRun':False})
        require_new(args.out)
        result.rename(args.out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('audit','ready','havel-native-proof','wrp','city-geometry','signed','deck','road','segments','structures','lane-clearances','out'):
        parser.add_argument('--'+name,type=Path,required=True)
    run(parser.parse_args())


if __name__=='__main__':
    main()
