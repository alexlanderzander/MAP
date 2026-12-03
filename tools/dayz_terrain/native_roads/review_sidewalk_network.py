#!/usr/bin/env python3
"""Resolve feature-only sidewalk holds using the mapped adjoining pedestrian network."""

import argparse
import json
from math import ceil, floor, hypot
from pathlib import Path
from tempfile import TemporaryDirectory

import shapely
from shapely.geometry import Point, Polygon, box, mapping, shape

from city_interiors import MAX_GRADE
from package_catalog import file_sha256, read_json, require_new, write_json
from measure_berlin_5818_sybelstrasse import body_collision
from prepare_street_surfaces import NativeGround, OFFSET, load_exclusions
from review_repaired_berlin_city_overlaps import roof_height
from review_city_sidewalk_trim import AREA_TOLERANCE, CLEARANCE_RADII, components, native_mesh
from street_index import FRAME, StreetIndex


FRAMES = (14., 28., 56., 96.)
GEOS_MARGIN_M = .001
CORE_DIFF_LIMIT_M2 = .0002


def require(ok, label):
    if not ok:
        raise ValueError(label)


def grade_exclusions(terrain, bounds):
    a,b,c,d = bounds
    step = terrain.step
    x0,y0 = FRAME[:2]
    result = []
    for i in range(floor((a-x0)/step),ceil((c-x0)/step)):
        for j in range(floor((b-y0)/step),ceil((d-y0)/step)):
            x,y = x0+step*i,y0+step*j
            p,q,r,s = (x,y),(x+step,y),(x,y+step),(x+step,y+step)
            h,k,l,m = [terrain.height(*pt) for pt in (p,q,r,s)]
            if hypot(k-h,l-h)/step > MAX_GRADE:
                result.append(Polygon((p,q,r)))
            if hypot(m-l,m-k)/step > MAX_GRADE:
                result.append(Polygon((q,s,r)))
    return shapely.union_all(result)


def source_slab(path):
    model = read_json(path)
    e,n,z = model['originUtm']
    mesh = model['visual']
    top = max(p[2] for p in mesh['vertices'])
    require(abs(z+top-39.795)<.000001,'Underpass upper slab datum changed')
    vertices = [(e+x,n+y,h) for x,y,h in mesh['vertices']]
    region = shapely.union_all([Polygon([vertices[ix][:2] for ix in face]) for face in mesh['faces']
                                if all(vertices[ix][2]==top for ix in face)])
    require(abs(region.area-4104.167844515169)<.000001,'Expected the exact separately held underpass slab')
    return region


def door_samples(models, window):
    for model in models:
        portal = model.get('interior',{}).get('entrance')
        if portal is None:
            continue
        e,n,z = [a+b for a,b in zip(model['originUtm'],portal['localXYZ'],strict=True)]
        if not window.covers(Point(e,n)):
            continue
        u,v = portal['inwardXY']
        length = hypot(u,v)
        yield model['cityGmlId'], [e,n,z], [Point(e-u*s/length,n-v*s/length) for s in (.70,1.05,1.5,2.)]


def radius_checks(before,after,removal,doors):
    stats, fail = [], []
    for r in CLEARANCE_RADII:
        old = before.buffer(-r)
        new = after.buffer(-r)
        footprint = removal.buffer(r+GEOS_MARGIN_M)
        relevant = [core for core in components(old) if core.intersection(footprint).area>AREA_TOLERANCE]
        kept = components(new)
        full_retained, erased, broken, mismatches = 0,0,0,0.
        for core in relevant:
            outside = core.difference(footprint)
            if outside.area<=AREA_TOLERANCE:
                erased += 1
                continue
            mismatches += outside.difference(new.buffer(GEOS_MARGIN_M)).area
            after_parts = sum(component.intersection(outside).area>AREA_TOLERANCE for component in kept)
            if after_parts==1:
                full_retained += 1
            else:
                broken += 1
        lost = []
        door_count = 0
        for key,pos,points in doors:
            mapped = [p for p in points if old.covers(p)]
            if mapped:
                door_count += 1
                if any(not new.covers(p) for p in mapped):
                    lost.append(key)
        stats.append({'clearanceRadiusM':r,'affectedPriorNetworkParts':len(relevant),'outsidePartsMaintainingConnectivity':full_retained,
                      'erasedAlreadyObstructedCoreParts':erased,'missingOrDividedOutsideParts':broken,
                      'unexpectedLostOutsideCoreM2':mismatches,'doorApproachesWithSurveyedWitnesses':door_count,'lostDoorApproaches':lost})
        if broken or mismatches>CORE_DIFF_LIMIT_M2 or lost:
            fail.append({'clearanceRadiusM':r,'missingOrDividedOutsideParts':broken,
                         'unexpectedLostOutsideCoreM2':mismatches,'lostDoorApproaches':lost})
    return stats,fail


def analyze(original, trimmed, occupied, pavement, exclusions, terrain, models, mode):
    window = box(*original.bounds).buffer(mode,join_style='mitre')
    reserved = occupied.intersection(window)
    grades = grade_exclusions(terrain,window.bounds)
    denied = shapely.union_all([exclusions.intersection(window),grades])
    original_charge = original.difference(trimmed)
    safe = pavement(window).difference(denied)
    walkable = safe.difference(reserved)
    removal = original_charge.intersection(safe)
    before = walkable.union(removal)
    require(before.difference(walkable).area<=removal.area+AREA_TOLERANCE and walkable.difference(before).area<AREA_TOLERANCE,
            'Sidewalk review must change only the confirmed occupied surface')
    relevant_doors = list(door_samples(models,original_charge.buffer(3.)))
    stats,fail = radius_checks(before,walkable,removal,relevant_doors)
    return {'surroundingNetworkHaloM':mode,'readOnlyGradeLimitRiseOverRun':MAX_GRADE,
            'priorityAndGradeExcludedFromTargetM2':original.area-original.difference(denied).area,
            'scopeDryPedestrianNetworkM2':safe.area,'reconfirmedOccupiedUsableLayerM2':removal.area,
            'doorwaysPhysicallyNearRemovedStrip':[{'officialId':key,'doorwayUtm':coords} for key,coords,_ in relevant_doors],
            'clearancePreservation':stats,'failures':fail}


def retirement_floor(sidewalk,model,signed,terrain):
    proof = read_json(signed/'proof.json')
    index_path = signed/'shard'/'city-model-index.json'
    physics_path = signed/'physics'/'lod2_384_5818.jsonl'
    require(proof['signatureVerifiedWithFixtureKey'] is True and proof['cityModelIndexSha256']==file_sha256(index_path)
            and proof['physicsReadbackSha256']['lod2_384_5818']==file_sha256(physics_path), 'The native building readback changed')
    index = read_json(index_path)
    compiled = [row for tile in index['tiles'] for row in tile['models'] if row['cityGmlId']==model['cityGmlId']]
    require(len(compiled)==1 and compiled[0]['path']==model['nativeModelPath'].replace('\\','/'), 'The signed floor identity changed')
    hashed = signed/'shard'/'compiled'/'city'/'lod2_384_5818'/(model['name']+'.p3d')
    require(file_sha256(hashed)==compiled[0]['odolSha256'], 'The expected native building bytes changed')
    readback = [row for line in physics_path.read_text().splitlines() if (row:=json.loads(line))['model']==model['name']]
    floor = model.get('roadway')
    require(len(readback)==1 and readback[0]['odolSha256']==compiled[0]['odolSha256'] and floor is not None
            and any(row['resolution']=='Roadway' and row['faces']==len(floor['faces']) for row in readback[0]['physicsLods']),
            'Expected the signed building to physically retain its verified Roadway LOD')
    e,n,z = model['originUtm']
    measured, height_delta = [],[]
    for face in floor['faces']:
        corners = [floor['vertices'][ix] for ix in face]
        if len(corners)!=3:
            raise ValueError('The retained indoor floor is not triangulated')
        part = Polygon([(e+x,n+y) for x,y,_ in corners]).intersection(sidewalk)
        if part.area<=AREA_TOLERANCE/100:
            continue
        measured.append(part)
        floor_height = roof_height(model['originUtm'],corners,0.)
        for terrain_piece in terrain.floor_parts(part,(0.,0.,0.)):
            for point in shapely.get_coordinates(terrain_piece):
                height_delta.append(floor_height(point)-terrain.height(*point)-OFFSET)
    covered = shapely.union_all(measured)
    delta = [min(height_delta),max(height_delta)] if height_delta else []
    require(sidewalk.difference(covered).area<AREA_TOLERANCE and delta and all(abs(h-.015)<.00015 for h in delta),
            'The existing indoor Roadway does not support the whole redundant source walkway at the expected native height')
    blocked = body_collision(sidewalk,model,terrain)
    require(blocked<AREA_TOLERANCE, 'The duplicate sidewalk currently crosses collision at the retained floor')
    return {'officialId':model['cityGmlId'],'verifiedBuildingOdolSha256':compiled[0]['odolSha256'],
            'nativeRoadwayFaces':len(floor['faces']),'coveredDuplicateSidewalkM2':covered.area,
            'remainingUncoveredM2':sidewalk.difference(covered).area,'heightAboveUnnecessaryOutdoorRoadwayM':delta,
            'collisionAtBodyProbeM2':blocked,'signedNativePhysicsReceiptSha256':file_sha256(physics_path)}


def review(args):
    prior_path = args.prior/'proof.json'
    prior = read_json(prior_path)
    old_geo = read_json(args.prior/'verified-trims-epsg25833.geojson')
    preflight = read_json(args.preflight)
    model_proof = read_json(args.geometry/'LoD2_384_5818'/'raised-interface-native-source-seal.json')
    approved_ready = read_json(args.ready)
    model_path = args.geometry/'geometry.json'
    require(prior['format']=='berlin-city-sidewalk-cohort-review-1' and prior['remainingSidewalkCount']==76
            and prior['placementPreflightSha256']==file_sha256(args.preflight)
            and prior['verifiedTrimGeojsonSha256']==file_sha256(args.prior/'verified-trims-epsg25833.geojson')
            and prior['placementsSha256']==preflight['placementManifestSha256']==file_sha256(args.placements)
            and prior['currentEditableWrpSha256']==approved_ready['editableWrpSha256']==file_sha256(args.terrain)
            and model_proof['sourceGeometryAfterRaisedInterfacesSha256']==file_sha256(model_path)
            and file_sha256(args.water)=='b7c67257698ebf66a1224b825b4045dbcbe2156929cb718237aa4d54a48dffcc',
            'The street, terrain, water or exact 5818 building lineage changed')
    footprints = {row['id']:shape(row['footprintUtm']) for row in read_json(args.placements)['buildings']}
    models = read_json(model_path)['buildings']
    require(len(footprints)==len(models)==713 and all(shape(row['footprintUtm']).equals(footprints[row['cityGmlId']]) for row in models),
            'Footprints differ from the repaired building model anchors')
    wanted = {row['roadFeature']:row for row in prior['features'] if row['state']=='hold_for_clearance_or_mesh'}
    other_holds = {row['roadFeature'] for row in prior['features'] if row['state']=='hold_for_level_or_structure'}
    require(len(wanted)==66 and len(other_holds)==10,'Expected the clearance-only 66-case cohort')
    already = {f['properties']['roadFeature']:shape(f['geometry']) for f in old_geo['features']}
    footprints_all = shapely.union_all(list(footprints.values()))
    use_bounds = box(*footprints_all.bounds).buffer(80.)
    water,_ = load_exclusions(args.water,[],use_bounds)
    reserved = water.union(source_slab(args.slab))
    results,accepted,retirements = {},[],[]
    with StreetIndex(args.streets) as street, NativeGround(args.terrain,FRAME) as terrain:
        require(street.receipt_sha256==prior['streetIndexReceiptSha256'] and street.metadata==preflight['officialStreetIndexMetadata'],
                'Street index and authoritative street inputs changed')
        source = dict(street.features('road_sidewalks',use_bounds.bounds))
        require(set(wanted)<=source.keys(), 'Some held sidewalks have no exact authoritative source geometry')
        for key in sorted(wanted):
            item = wanted[key]
            original = source[key]
            hit = shapely.union_all([footprints[name] for name in item['buildings']])
            trimmed = original.difference(hit)
            require(abs(original.intersection(hit).area-item['stripOverlapM2'])<=AREA_TOLERANCE
                    and abs(original.area-item['beforeAreaM2'])<=AREA_TOLERANCE,'The original per-feature occupied overlap changed')
            if not trimmed.is_valid:
                results[key] = {**item,'networkDecision':'requires_valid_residual_survey_polygon'}
                continue
            details = None
            tested_halos = []
            for reach in FRAMES:
                tested_halos.append(reach)
                bounds = box(*original.bounds).buffer(reach,join_style='mitre').bounds
                priority = shapely.union_all([poly.intersection(box(*bounds)) for layer in ('road_carriageways','road_cycleways')
                                              for _,poly in street.features(layer,bounds)])
                # Build a dry at-grade route using only the actual mapped sidewalks. Other level-held features are withheld.
                def pavement(window):
                    rows = [already.get(name,geom).intersection(window) for name,geom in street.features('road_sidewalks',window.bounds)
                            if name not in other_holds]
                    return shapely.union_all(rows).difference(priority)
                details = analyze(original,trimmed,footprints_all,pavement,reserved,terrain,models,reach)
                if not details['failures']:
                    break
            require(details is not None, 'No route query completed')
            details['testedNearbyNetworkHalosM'] = tested_halos
            if details['failures']:
                results[key] = {**item,'networkDecision':'requires_surveyed_reconnection','network':details}
                continue
            if trimmed.is_empty:
                require(original.difference(hit).area<AREA_TOLERANCE and len(item['buildings'])==1,
                        'A wholly covered source feature requires one verified replacement floor')
                model = next(row for row in models if row['cityGmlId']==item['buildings'][0])
                try:
                    native_floor = retirement_floor(original,model,args.signed,terrain)
                except ValueError as error:
                    results[key] = {**item,'networkDecision':'requires_replacement_floor_evidence','network':details,
                                    'floorFailure':str(error)}
                    continue
                result = {**item,'networkDecision':'verified_source_retirement_on_existing_indoor_roadway',
                          'network':details,'confirmedExistingIndoorRoadway':native_floor}
                results[key] = result
                retirements.append({'type':'Feature','geometry':mapping(original),
                    'properties':{'roadFeature':key,'reviewedBuildingIds':item['buildings'],
                                  'operation':'omit_exact_duplicate_sidewalk_feature'}})
                continue
            try:
                mesh = native_mesh(trimmed,hit,terrain)
            except (ValueError,shapely.GEOSException) as error:
                results[key] = {**item,'networkDecision':'requires_native_mesh_repair','network':details,'meshFailure':str(error)}
                continue
            had_core = any(entry['affectedPriorNetworkParts'] for entry in details['clearancePreservation'])
            label = 'confirmed_mapped_pedestrian_clearance' if had_core else 'verified_trim_without_preexisting_grade_eligible_core'
            results[key] = {**item,'state':'verified_offline_trim','networkDecision':label,
                            'retainedAreaM2':trimmed.area,'network':details,'nativeMesh':mesh}
            accepted.append({'type':'Feature','geometry':mapping(trimmed),'properties':{'roadFeature':key,'reviewedBuildingIds':item['buildings']}})
    require_new(args.out)
    with TemporaryDirectory(prefix='.5818-sidewalk-network.',dir=args.out.parent) as temp:
        output = Path(temp,'sealed')
        output.mkdir()
        crs = old_geo['crs']
        geometry = {'type':'FeatureCollection','crs':crs,'features':accepted}
        write_json(output/'network-only-trims-epsg25833.geojson',geometry)
        write_json(output/'source-retirements-epsg25833.geojson',{**geometry,'features':retirements})
        merged = {**geometry,'features':[*old_geo['features'],*accepted]}
        write_json(output/'verified-trims-epsg25833.geojson',merged)
        merged_rows = [results.get(row['roadFeature'],row) for row in prior['features']]
        write_json(output/'proof.json',{**prior,'verifiedFeatureCount':len(merged['features']),
            'verifiedTrimGeojsonSha256':file_sha256(output/'verified-trims-epsg25833.geojson'),
            'remainingSidewalkCount':len(merged_rows)-len(merged['features']),'features':merged_rows,
            'sourcePerFeatureReviewSha256':file_sha256(prior_path),'nativePedestrianWaterSourceSha256':file_sha256(args.water),
            'networkOnlyGeoJsonSha256':file_sha256(output/'network-only-trims-epsg25833.geojson'),
            'newlyVerifiedNetworkFeatureCount':len(accepted),'unchangedStructureAndGradeHolds':len(other_holds),
            'separatelyVerifiedRetirementFeatureIds':[row['properties']['roadFeature'] for row in retirements],
            'verifiedRetirementGeojsonSha256':file_sha256(output/'source-retirements-epsg25833.geojson')})
        write_json(output/'sidewalk-network-results.json', {'format':'berlin-5818-sidewalk-clearance-with-mapped-neighbors-1',
            'sourcePerFeatureReviewSha256':file_sha256(prior_path),'sourceTerrainSha256':file_sha256(args.terrain),
            'sourceStreetIndexReceiptSha256':prior['streetIndexReceiptSha256'],'examinedClearanceHolds':len(wanted),
            'verifiedNewNetworkTrims':len(accepted),'verifiedSeparateSourceRetirements':len(retirements),
            'retainedClearanceHolds':len(wanted)-len(accepted)-len(retirements),
            'preservedTerrainAndOriginalActorClearanceRadiiM':list(CLEARANCE_RADII),
            'authorizedNewSurfaceAreaOutsideOriginalM2':0.,'results':list(results.values())})
        require_new(args.out)
        output.rename(args.out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('prior','preflight','placements','ready','terrain','water','slab','streets','geometry','signed','out'):
        parser.add_argument('--'+option,type=Path,required=True)
    review(parser.parse_args())


if __name__=='__main__':
    main()
