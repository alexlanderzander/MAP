#!/usr/bin/env python3
"""Preserve separate measured roof levels and raised interfaces of the large 5818 canopy."""

import argparse
from collections import defaultdict
from math import hypot
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as etree
from zipfile import ZipFile

from shapely import union_all
from shapely.geometry import LineString, MultiPoint, Polygon

from package_catalog import file_sha256, read_json, require_new, write_json
from repair_berlin_5810_surveyed_canopies import GML, ROOF_CODE, ROOF_THICKNESS_M, surfaces
from repair_berlin_5818_measured_canopy import ARCHIVE_SHA256, TILE
from verify_city_wrp import require


CANOPY = 'DEBE04YY50002bcD'
NEIGHBOR = 'DEBE04YY50000PXE'
PARTS = {'DEBE3DYfr4ox1Kgx': (1, 3), 'DEBE3DEP2h5ZOSld': (2, 10), 'DEBE3DNCo7typ7r3': (3, 5)}
GROUND_MNHN = 33.82
RAISED_INTERFACES = {'UUID_e59b57db-66f7-4da0-a3d7-df29d7285063', 'UUID_bb3fef64-bcfb-4956-a408-0a051c96b224',
                     'UUID_a6f06859-2e22-4e03-96cf-4bc968ac4319', 'UUID_be581477-e808-41f9-9c11-f806a4f5d913'}


def measured_parts(archive):
    require(file_sha256(archive) == ARCHIVE_SHA256, 'The official 5818 archive changed')
    with ZipFile(archive) as source:
        names = [name for name in source.namelist() if name.endswith('.xml')]
        require(len(names) == 1, 'Expected one source CityGML document')
        with source.open(names[0]) as member:
            chain = []
            for event, elem in etree.iterparse(member, events=('start', 'end')):
                if event == 'start':
                    chain.append(elem)
                    continue
                label = elem.tag.rsplit('}', 1)[-1]
                if label == 'Building':
                    if elem.get(GML+'id') == CANOPY:
                        kinds = {child.tag.rsplit('}', 1)[-1] for child in elem.iter()}
                        functions = [child.text for child in elem if child.tag.endswith('}function')]
                        require(functions == [ROOF_CODE] and kinds.isdisjoint({'Door', 'Opening', 'BuildingInstallation',
                            'IntBuildingInstallation', 'OuterCeilingSurface', 'OuterFloorSurface'}),
                            'The large canopy now includes independent supports, an opening or a different function')
                        raw_parts = [child for child in elem.iter() if child.tag.endswith('}BuildingPart')]
                        parts = {child.get(GML+'id'): surfaces(child) for child in raw_parts}
                        require(len(raw_parts) == len(parts) == 3 and parts.keys() == PARTS.keys(), 'Unexpected canopy parts')
                        require(all(isinstance(record['polygonId'], str) for group in parts.values()
                                    for rows in group.values() for record in rows), 'Part surface has no exact survey identity')
                        require(surfaces(elem) == {key:[row for part in parts.values() for row in part[key]]
                                for key in ('GroundSurface', 'RoofSurface', 'WallSurface')},
                                'Parent contains measurements outside the three evaluated parts')
                        return parts
                    elem.clear()
                if label == 'cityObjectMember' and len(chain) > 1:
                    chain[-2].remove(elem)
                chain.pop()
    raise ValueError(f'No official building {CANOPY}')


def localise(points, origin):
    return [tuple(round(value-centre, 4) for value, centre in zip(point, origin, strict=True)) for point in points]


def polygon(points):
    return Polygon([point[:2] for point in points])


def side_mesh(points, color):
    require(len(points) in (3, 4), 'Raised interface is not a measured triangle or quadrilateral')
    a, b = max(((a,b) for a in points for b in points), key=lambda pair: hypot(pair[1][0]-pair[0][0], pair[1][1]-pair[0][1]))
    dx, dy = b[0]-a[0], b[1]-a[1]
    length = hypot(dx, dy)
    require(length > .1, 'Raised interface has no surveyed horizontal extent')
    along_and_height = [((dx*(x-a[0])+dy*(y-a[1]))/length, z) for x,y,z in points]
    shape = Polygon(along_and_height)
    require(shape.is_valid and shape.area > .1 and shape.convex_hull.symmetric_difference(shape).area < .000001,
            'Expected a convex measured elevated interface')
    # The outer ring order is the surveyed face orientation, including the nearly vertical gable.
    return {'color': color, 'kind': 'wall', 'vertices': points,
            'faces': [[0, index, index+1] for index in range(1, len(points)-1)]}


def derive_roof(model, parts):
    origin = model['originUtm']
    require(abs(origin[2] - GROUND_MNHN) < .0001, 'Canopy datum moved')
    visuals = model['visualSurfaces']
    roof_visuals = [mesh for mesh in visuals if mesh.get('kind') == 'roof']
    require(len(roof_visuals) == 1 and len(roof_visuals[0]['faces']) == 17, 'Unexpected measured roof mesh')
    roof_visual = roof_visuals[0]
    areas, floors, perimeter, raised, elevations, surveyed = [], [], [], [], [], {}
    roofs = {row['polygonId']: localise(row['rings'][0][:-1], origin)
             for part in parts.values() for row in part['RoofSurface'] if len(row['rings']) == 1}
    require(len(roofs) == 6, 'The complete multipart canopy must have six original simple roofs')
    roof_corners = set(point for points in roofs.values() for point in points)
    wall_color = next(mesh['color'] for mesh in visuals if mesh.get('kind') == 'wall')
    for key, part in parts.items():
        nroof, nwall = PARTS[key]
        require({name:len(rows) for name,rows in part.items()} == {'RoofSurface':nroof, 'WallSurface':nwall, 'GroundSurface':1},
                f'Unexpected surfaces in measured part {key}')
        roof_union = union_all([polygon(roofs[row['polygonId']]) for row in part['RoofSurface']])
        ground = part['GroundSurface'][0]['rings']
        require(len(ground) == 1 and {p[2] for p in ground[0]} == {GROUND_MNHN}, 'The ground closure changes height')
        pad = polygon(localise(ground[0], origin))
        require(roof_union.is_valid and pad.is_valid and roof_union.symmetric_difference(pad).area < .001,
                'Roof and ground closures no longer agree to the survey precision')
        areas.append(roof_union)
        floors.append(pad)
        roof_boundary = roof_union.boundary.buffer(.002)
        ground_boundary = pad.boundary.buffer(.002)
        local_walls = []
        for row in part['WallSurface']:
            require(len(row['rings']) == 1, f'Unexpected wall topology: {row["polygonId"]}')
            points = localise(row['rings'][0][:-1], origin)
            boundary = MultiPoint([p[:2] for p in points]).convex_hull
            require(boundary.area < .001 and boundary.difference(roof_boundary).is_empty
                    and all(p[2] == 0. or p in roof_corners for p in points),
                    f'This wall may represent independent geometry: {row["polygonId"]}')
            info = {'partId': key, 'polygonId': row['polygonId'], 'surveyedRingUtm':row['rings'][0],
                    'minimumMnhn': min(p[2] for p in row['rings'][0]), 'maximumMnhn': max(p[2] for p in row['rings'][0])}
            if info['minimumMnhn'] == GROUND_MNHN:
                floor_points = [p[:2] for p in points if p[2] == 0.]
                require(boundary.difference(ground_boundary).is_empty and len(set(floor_points)) == 2
                        and LineString(floor_points).difference(ground_boundary).is_empty,
                        f'Ground-reaching wall may represent a separate measured structure: {row["polygonId"]}')
                perimeter.append(info)
            else:
                require(row['polygonId'] in RAISED_INTERFACES, 'Unexpected independently elevated surface')
                elevations.append(info)
                raised.append(side_mesh(points, wall_color))
                local_walls.append(info['polygonId'])
        surveyed[key] = {'roofPolygons': part['RoofSurface'], 'raisedWallIds': local_walls,
                         'roofPlanM2': roof_union.area, 'groundClosurePlanM2': pad.area,
                         'roofGroundSymmetricDifferenceM2': roof_union.symmetric_difference(pad).area}
    require(len(perimeter) == 14 and {row['polygonId'] for row in elevations} == RAISED_INTERFACES,
            'The ground closure and four discrete raised walls must classify independently')

    covered = defaultdict(list)
    slabs = []
    for face in roof_visual['faces']:
        triangle = [roof_visual['vertices'][point] for point in face]
        require(len(triangle) == 3, 'Expected exact measured roof triangles')
        corners = set(map(tuple, triangle))
        matches = [pid for pid,vertices in roofs.items() if corners.issubset(vertices)]
        require(len(matches) == 1, 'A roof triangle lacks one exact surveyed polygon owner')
        covered[matches[0]].append(polygon(triangle))
        slabs.append({'top': triangle, 'thickness': ROOF_THICKNESS_M})
    require(covered.keys() == roofs.keys(), 'Not all six measured roof polygons reached the P3D geometry')
    for key, triangles in covered.items():
        combined = union_all(triangles)
        require(polygon(roofs[key]).symmetric_difference(combined).area < .000001
                and abs(sum(shape.area for shape in triangles) - combined.area) < .000001,
                f'Duplicate or missing area on surveyed roof surface {key}')

    interior = model['interior']
    require(len(interior.get('lootSlots', [])) == 5 and len(model.get('roadway', {}).get('faces', [])) == 16
            and interior['entrance']['widthM'] == 1.35, 'The old synthetic room is not the known canopy artifact')
    model.pop('roadway')
    model['interior'] = {'status':'surveyed_overhead_structure', 'lootSlots':[]}
    model['visualSurfaces'] = [roof_visual, *raised]
    model['collisionComponents'] = []
    model['collisionLimits'] = []
    model['roofCollisionSlabs'] = slabs
    model['collisionBottom'] = min(point[2]-ROOF_THICKNESS_M for slab in slabs for point in slab['top'])
    model['collisionTop'] = max(point[2] for slab in slabs for point in slab['top'])
    return {'officialId': CANOPY, 'officialFunction': ROOF_CODE, 'parts': surveyed, 'roofPlanM2': union_all(areas).area,
            'groundClosurePlanM2': union_all(floors).area, 'roofTriangleCount': len(slabs),
            'roofCollisionMnhn': [model['collisionBottom']+origin[2], model['collisionTop']+origin[2]],
            'modeledVerticalThicknessM': ROOF_THICKNESS_M, 'groundClosureWallsExcluded': perimeter,
            'elevatedRoofInterfacesPreservedAsVisual': elevations, 'elevatedRoofInterfaceCollisionUnverified': True,
            'measuredPillarsPresent': False, 'removedGeneratedRoadwayFaces': 16, 'removedGeneratedDoor': interior['entrance'],
            'removedSourceLootSlotIds': [row['id'] for row in interior['lootSlots']]}


def derive(args):
    base_proof = args.geometry/'canopy-geometry-proof.json'
    base_geo, base_places = args.geometry/'geometry.json', args.geometry/'placements.json'
    base = read_json(base_proof)
    before = read_json(args.review)
    require(base['format'] == 'berlin-5818-single-measured-canopy-roof-repair-1' and base['tile'] == TILE
            and base['repairedSourceGeometrySha256'] == file_sha256(base_geo) == before['sourceGeometrySha256']
            and base['canopyMetadataCorrectedPlacementFileSha256'] == file_sha256(base_places),
            'This experiment must branch from the verified single-canopy derivative')
    geometry, placements = read_json(base_geo), read_json(base_places)
    require(len(geometry['buildings']) == len(placements['buildings']) == 713, 'Expected complete exact source tile')
    index = {row['cityGmlId']:i for i,row in enumerate(geometry['buildings'])}[CANOPY]
    pos = {row['id']:i for i,row in enumerate(placements['buildings'])}[CANOPY]
    original = geometry['buildings'][index]
    fixed = dict(original)
    require(placements['buildings'][pos]['interior'] == original['interior'], 'Canopy placement metadata differs from its model')
    evidence = derive_roof(fixed, measured_parts(args.archive))
    keys = ('cityGmlId','name','className','tile','nativeModelPath','originUtm','dayzXYZ','footprintUtm','footprintBasis')
    require(all(original[key] == fixed[key] for key in keys), 'Edited canopy moved or changed signed identity')
    geometry['buildings'][index] = fixed
    placements['buildings'][pos] = {**placements['buildings'][pos], 'interior': fixed['interior']}
    require_new(args.out)
    with TemporaryDirectory(prefix='.5818-multipart-canopy.', dir=args.out.parent) as temp:
        target = Path(temp, 'sealed')
        target.mkdir()
        write_json(target/'geometry.json', geometry)
        write_json(target/'placements.json', placements)
        write_json(target/'multipart-canopy-proof.json', {
            'format': 'berlin-5818-multipart-measured-canopy-source-1', 'tile': TILE,
            'officialArchiveSha256': ARCHIVE_SHA256, 'priorGeometryProofSha256': file_sha256(base_proof),
            'priorSourceGeometrySha256': file_sha256(base_geo), 'priorPlacementFileSha256': file_sha256(base_places),
            'priorClearanceReviewSha256': file_sha256(args.review), 'repairedSourceGeometrySha256': file_sha256(target/'geometry.json'),
            'effectivePlacementFileSha256': file_sha256(target/'placements.json'), 'preservedOtherBuildingRecords': 712,
            'allAnchorsAndFootprintsPreserved': True, 'nativeValidationPending': True, 'canopy': evidence})
        require_new(args.out)
        target.rename(args.out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('geometry', 'archive', 'review', 'out'):
        parser.add_argument('--'+key, type=Path, required=True)
    derive(parser.parse_args())


if __name__ == '__main__':
    main()
