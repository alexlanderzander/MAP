#!/usr/bin/env python3
"""Give verified overlapping CityGML component surfaces one local collision owner."""

import argparse
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as etree
from zipfile import ZipFile

from shapely import constrained_delaunay_triangles, union_all
from shapely.geometry import LineString, Polygon
from shapely.geometry.polygon import orient

from package_catalog import file_sha256, read_json, require_new, write_json
from repair_berlin_5810_surveyed_canopies import GML, ROOF_THICKNESS_M, surfaces
from repair_berlin_5818_measured_canopy import ARCHIVE_SHA256, TILE
from repair_berlin_5818_multipart_canopy import localise, polygon
from seal_berlin_5810_canopy_mlods import f32
from verify_city_wrp import require


PARTS = {'DEBE04YY50003DMT': 'DEBE3DHQkRq3l6y4', 'DEBE04YY50003En7': 'DEBE3DZSAUbUCrdT'}
OTHER, OWNER = PARTS
ROOF_NHN = 40.614
WALL_THICKNESS_M = .06


def measured_parts(archive):
    require(file_sha256(archive) == ARCHIVE_SHA256, 'The official 5818 archive changed')
    found = {}
    with ZipFile(archive) as source:
        names = [name for name in source.namelist() if name.endswith('.xml')]
        require(len(names) == 1, 'Expected one source CityGML document')
        with source.open(names[0]) as member:
            chain = []
            for event, elem in etree.iterparse(member, events=('start', 'end')):
                if event == 'start':
                    chain.append(elem)
                    continue
                if elem.tag.endswith('}Building'):
                    identifier = elem.get(GML+'id')
                    if identifier in PARTS:
                        part = next(row for row in elem.iter() if row.tag.endswith('}BuildingPart') and row.get(GML+'id') == PARTS[identifier])
                        require(not any(row.tag.endswith(('}Door', '}Opening', '}Window', '}BuildingInstallation')) for row in part.iter()),
                                'The measured part contains independently mapped openings or installations')
                        found[identifier] = {**surfaces(part), 'partId':PARTS[identifier],
                            'closureSurfaces':[polygon.get(GML+'id') for row in part.iter() if row.tag.endswith('}ClosureSurface')
                                               for polygon in row.iter(GML+'Polygon')],
                            'function':[row.text for row in elem if row.tag.endswith('}function')]}
                    elem.clear()
                if elem.tag.endswith('}cityObjectMember') and len(chain) > 1:
                    chain[-2].remove(elem)
                chain.pop()
                if found.keys() == PARTS.keys():
                    return found
    raise ValueError('Both exact measured parts are required')


def footprint(record):
    require(len(record['rings']) == 1, 'Expected one measured shared polygon ring')
    points = record['rings'][0][:-1]
    result = polygon(points)
    require(len(points) == 4 and result.is_valid and result.equals(result.convex_hull), 'Shared polygon is no longer a convex quadrilateral')
    return result


def measured_mask(parts):
    roofs, grounds = {}, {}
    for key, part in parts.items():
        require(len(part['GroundSurface']) == len(part['RoofSurface']) == 1, 'Shared part has an additional measured level')
        roofs[key], grounds[key] = part['RoofSurface'][0], part['GroundSurface'][0]
    mask = footprint(roofs[OWNER])
    for item in roofs.values():
        require(footprint(item).equals(mask) and {point[2] for point in item['rings'][0]} == {ROOF_NHN},
                'The roofs are no longer exact duplicates')
    for key, elevation in ((OTHER, 37.389), (OWNER, 34.934)):
        require(footprint(grounds[key]).equals(mask) and {point[2] for point in grounds[key]['rings'][0]} == {elevation},
                'Ground plan or measured datum differs from the surveyed common part')
    return mask, roofs


def shared_side_sources(parts, mask):
    walls = defaultdict(list)
    for key, part in parts.items():
        for record in part['WallSurface']:
            rings = record['rings']
            require(len(rings) == 1, 'A surveyed side has holes')
            edge = tuple(sorted({tuple(p[:2]) for p in rings[0]}))
            require(len(edge) == 2 and LineString(edge).difference(mask.boundary.buffer(.0001)).length < .000001,
                    'A surveyed side lies beyond the exact shared boundary')
            levels = sorted({point[2] for point in rings[0]})
            require(levels[-1] == ROOF_NHN, 'A surveyed side extends beyond the common measured roof')
            for point in edge:
                edge_z = [p[2] for p in rings[0] if tuple(p[:2]) == point]
                require(min(edge_z) == levels[0] and max(edge_z) == levels[-1], 'A shared side is not a flat-ended rectangle')
            walls[edge].append({'buildingId':key, 'polygonId':record['polygonId'], 'intervalMnhn':[levels[0],levels[-1]]})
    combined = sorted(walls.items(), key=lambda pair: min(row['intervalMnhn'][0] for row in pair[1]))
    require(len(combined) == 4 and sorted(len(records) for _,records in combined) == [1,1,1,2],
            'Expected three distinct measured sides and one dual-assessed side')
    require([min(row['intervalMnhn'][0] for row in records) for _,records in combined] == [34.934,34.934,34.934,37.389],
            'These measured sides no longer agree with local published height intervals')
    return combined


def triangular_parts(shape):
    if shape.is_empty:
        return []
    if shape.geom_type == 'Polygon':
        return [orient(row, sign=1.) for row in constrained_delaunay_triangles(shape).geoms if row.area > .000000001]
    if hasattr(shape, 'geoms'):
        return [row for part in shape.geoms for row in triangular_parts(part)]
    return []


def verified_outlines(shape):
    outlines, dropped = [], 0.
    for triangle in triangular_parts(shape):
        corners = [[f32(a),f32(b)] for a,b in triangle.exterior.coords[:-1]]
        native = Polygon(corners)
        if native.area <= .000000001:
            dropped += triangle.area
            continue
        outlines.append(corners)
    reconstructed = union_all([Polygon(points) for points in outlines])
    error = shape.symmetric_difference(reconstructed).area
    require(dropped < .000001 and error < .0001,
            'Preservation of measured collision was lost when projecting into native Float32')
    return outlines, dropped, error


def cut_placeholder(model, mask):
    x,y,z = model['originUtm']
    local = Polygon([(s-x,t-y) for s,t in mask.exterior.coords])
    fallback = [model['collisionBottom'],model['collisionTop']]
    original_components, original_limits = model['collisionComponents'], model['collisionLimits']
    pieces, limits, clipped, unchanged = [], [], [], 0
    for index,(points,interval) in enumerate(zip(original_components, original_limits, strict=True)):
        source = Polygon(points)
        intersection = source.intersection(local)
        if interval != fallback or intersection.area <= .000000001:
            pieces.append(points)
            limits.append(interval)
            unchanged += 1
            continue
        remainder = source.difference(local)
        parts, dropped, error = verified_outlines(remainder)
        require(union_all([Polygon(pts) for pts in parts]).intersection(local).area < .0001,
                'Native rounding reintroduced the removed fallback solid')
        pieces.extend(parts)
        limits.extend(interval for _ in parts)
        clipped.append({'componentIndex':index, 'removedPlanM2':intersection.area, 'reusedPlanM2':remainder.area,
                        'preservedIntervalMnhn':[z+value for value in interval], 'replacementTriangles':len(parts),
                        'nativePlanSymmetricDifferenceM2':error, 'discardedSubmicrometreSliversM2':dropped})
    require(len(clipped) == (3 if model['cityGmlId']==OTHER else 6), 'The audited fallback component set changed')
    model['collisionComponents'], model['collisionLimits'] = pieces, limits
    return {'clippedFallbackComponents':clipped, 'preservedUnrelatedOrIntentionalComponents':unchanged}


def transfer_common_roof(model, record):
    origin = model['originUtm']
    corners = set(localise(record['rings'][0][:-1], origin))
    surfaces_ = [mesh for mesh in model['visualSurfaces'] if mesh.get('kind')=='roof']
    require(len(surfaces_) == 1, 'Expected one complete measured roof mesh per building')
    mesh = surfaces_[0]
    target = [i for i,face in enumerate(mesh['faces']) if {tuple(mesh['vertices'][ix]) for ix in face} <= corners]
    require(len(target)==2, 'The exact shared roof must comprise two original triangles')
    source_triangles = [[mesh['vertices'][ix] for ix in mesh['faces'][index]] for index in target]
    require(polygon(localise(record['rings'][0][:-1], origin)).symmetric_difference(union_all([polygon(t) for t in source_triangles])).area < .000001,
            'The shared roof triangles do not cover the exact surveyed polygon')
    if model['cityGmlId'] == OWNER:
        require(not model.get('roofCollisionSlabs'), 'Unreviewed prior roof collision on the selected owner')
        model['roofCollisionSlabs'] = [{'top':triangle,'thickness':ROOF_THICKNESS_M} for triangle in source_triangles]
    else:
        mesh['faces'] = [face for index,face in enumerate(mesh['faces']) if index not in target]
    return {'polygonId':record['polygonId'], 'sourceTriangleIndices':target, 'roofOwner':model['cityGmlId']==OWNER}


def add_measured_sides(model, sides, mask):
    x,y,z = model['originUtm']
    local = Polygon([(a-x,b-y) for a,b in mask.exterior.coords])
    occupied = Polygon()
    reports = []
    for edge, sources in sides:
        minimum = min(item['intervalMnhn'][0] for item in sources)
        trace = LineString([(a-x,b-y) for a,b in edge])
        inner = trace.buffer(WALL_THICKNESS_M,cap_style='flat').intersection(local)
        strip = inner.difference(occupied)
        parts, dropped, error = verified_outlines(strip)
        require(strip.area > .2, 'Cannot preserve the measured side inside the shared footprint')
        model['collisionComponents'].extend(parts)
        model['collisionLimits'].extend([round(minimum-z, 6),round(ROOF_NHN-z, 6)] for _ in parts)
        occupied = occupied.union(inner)
        reports.append({'edgeUtm':[list(point) for point in edge], 'sourceWalls':sources,'minimumMnhn':minimum,
                        'maximumMnhn':ROOF_NHN, 'collisionPlanM2':strip.area, 'triangleCount':len(parts),
                        'nativePlanSymmetricDifferenceM2':error, 'discardedSubmicrometreSliversM2':dropped})
    return reports


def derive(args):
    base_geometry, placements = args.geometry/'geometry.json', args.geometry/'placements.json'
    prior_proof = args.geometry/'multipart-canopy-proof.json'
    prior = read_json(prior_proof)
    base_review = read_json(args.review)
    require(prior['format']=='berlin-5818-multipart-measured-canopy-source-1' and prior['tile']==TILE
            and prior['repairedSourceGeometrySha256']==file_sha256(base_geometry)==base_review['sourceGeometrySha256']
            and prior['effectivePlacementFileSha256']==file_sha256(placements), 'Expected the sealed BCD geometry and placement branch')
    parts = measured_parts(args.archive)
    mask, roof = measured_mask(parts)
    sides = shared_side_sources(parts, mask)
    data = read_json(base_geometry)
    targets = {row['cityGmlId']:row for row in data['buildings'] if row['cityGmlId'] in PARTS}
    require(len(data['buildings'])==713 and targets.keys()==PARTS.keys(), 'Expected exactly two targets in the complete tile')
    results = {}
    for key, model in targets.items():
        results[key] = {**cut_placeholder(model, mask), **transfer_common_roof(model, roof[key])}
    walls = add_measured_sides(targets[OWNER], sides, mask)
    require_new(args.out)
    with TemporaryDirectory(prefix='.5818-shared-roof.',dir=args.out.parent) as temp:
        target = Path(temp, 'sealed')
        target.mkdir()
        write_json(target/'geometry.json', data)
        write_json(target/'shared-roof-geometry-proof.json', {
            'format':'berlin-5818-shared-roof-single-collision-owner-1', 'tile':TILE,
            'sourceGeometryProofSha256':file_sha256(prior_proof), 'sourceGeometrySha256':file_sha256(base_geometry),
            'sourceClearanceReviewSha256':file_sha256(args.review),'repairedGeometrySha256':file_sha256(target/'geometry.json'),
            'sourcePlacementFileSha256':file_sha256(placements),'officialArchiveSha256':ARCHIVE_SHA256,
            'sharedPlanM2':mask.area,'sharedRoofMnhn':ROOF_NHN,'preservedOtherBuildingRecords':711,
            'surveyedParts':parts,'sharedCollisionOwner':OWNER,'roofModeledThicknessM':ROOF_THICKNESS_M,
            'wallModeledInwardThicknessM':WALL_THICKNESS_M, 'surveyedSideOwnership':walls,
            'models':results,'knownInteriorJoinUnverified':True,'nativeValidationPending':True})
        require_new(args.out)
        target.rename(args.out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('geometry','archive','review','out'):
        parser.add_argument('--'+key,type=Path,required=True)
    derive(parser.parse_args())


if __name__ == '__main__':
    main()
