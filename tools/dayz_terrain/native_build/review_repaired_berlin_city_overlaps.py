#!/usr/bin/env python3
"""Resolve planar overlaps against the actual exported closed collision prisms."""

import argparse
import json
from math import hypot
from pathlib import Path
from zipfile import ZipFile

from xml.etree import ElementTree as etree
from shapely import STRtree, union_all
from shapely.geometry import LineString, Point, Polygon

from package_catalog import file_sha256, read_json, require_new, write_json
from prepare_potsdamer_survey import triangle_height
from verify_city_wrp import require


GML = '{http://www.opengis.net/gml}'
MODEL_TAGS = {'Building', 'BuildingPart'}
FOCUS_HEIGHT = 1.05


def official_identity(archive, watched):
    final = {}
    with ZipFile(archive) as source:
        names = [name for name in source.namelist() if name.endswith('.xml')]
        require(len(names) == 1, 'Expected one official CityGML file')
        with source.open(names[0]) as data:
            chain = []
            for event, element in etree.iterparse(data, events=('start', 'end')):
                if event == 'start':
                    chain.append(element)
                    continue
                label = element.tag.rsplit('}', 1)[-1]
                if label in MODEL_TAGS:
                    current = element.get(GML + 'id')
                    if current in watched:
                        parent_rows = [{'type': parent.tag.rsplit('}', 1)[-1], 'id': parent.get(GML + 'id')}
                                       for parent in chain[:-1] if parent.tag.rsplit('}', 1)[-1] in MODEL_TAGS]
                        official = {'class', 'function', 'measuredHeight', 'roofType', 'storeysAboveGround'}
                        measured = [(child.tag.rsplit('}', 1)[-1], child.text) for child in element
                                    if child.tag.rsplit('}', 1)[-1] in official]
                        attributes = {child.get('name'): child[0].text for child in element if child.get('name') and len(child)}
                        final[current] = {'type': label, 'parentBuildings': parent_rows,
                                          'officialFields': measured, 'namedAttributes': attributes}
                    element.clear()
                if label == 'cityObjectMember' and len(chain) > 1:
                    chain[-2].remove(element)
                chain.pop()
    return final


def flat_height(height):
    return lambda _: height


def roof_height(origin, vertices, offset):
    e, n, z = origin
    xy = [point[:2] for point in vertices]
    levels = [point[2] for point in vertices]
    return lambda point: z + offset + triangle_height(xy, levels, point[0]-e, point[1]-n)


def solid_parts(building):
    e, n, z = building['originUtm']
    rows = building['collisionComponents']
    limits = building.get('collisionLimits') or [(building['collisionBottom'], building['collisionTop'])] * len(rows)
    vertical = [(Polygon([(e+x,n+y) for x,y in plan]), flat_height(z+low), flat_height(z+high))
                for plan, (low, high) in zip(rows, limits, strict=True) if Polygon(plan).area > .00000005]
    for slab in building.get('roofCollisionSlabs', []):
        xy = Polygon([(e+x,n+y) for x,y,_ in slab['top']])
        vertical.append((xy, roof_height(building['originUtm'], slab['top'], -slab['thickness']),
                         roof_height(building['originUtm'], slab['top'], 0.)))
    return vertical


def clip_linear(polygon, side):
    if polygon.is_empty or polygon.area < .000000001:
        return Polygon()
    require(polygon.geom_type == 'Polygon' and not polygon.interiors, 'Expected one convex collision-plan intersection')
    corners = list(polygon.exterior.coords[:-1])
    result = []
    previous, first = corners[-1], side(corners[-1])
    for point in corners:
        second = side(point)
        if (first < 0.) != (second < 0.):
            at = first / (first-second)
            result.append(tuple(a + at*(b-a) for a,b in zip(previous, point, strict=True)))
        if second >= 0.:
            result.append(point)
        previous, first = point, second
    return Polygon(result) if len(result) >= 3 else Polygon()


def vertical_overlap(polygon, first_low, first_high, second_low, second_high):
    # Split by whichever floor and ceiling limit each intersection. Within
    # each convex region the shared height is affine, so extrema are vertices.
    regions = []
    for low, other_low in ((first_low, second_low), (second_low, first_low)):
        base = clip_linear(polygon, lambda p: low(p)-other_low(p))
        for high, other_high in ((first_high, second_high), (second_high, first_high)):
            clip = clip_linear(base, lambda p: other_high(p)-high(p))
            overlap = clip_linear(clip, lambda p: high(p)-low(p)-.00005)
            if overlap.area > .00000001:
                vertices = overlap.exterior.coords[:-1]
                regions.append((overlap, min(low(p) for p in vertices), max(high(p)-low(p) for p in vertices)))
    return regions


def real_conflict(first, second):
    polygons, maximum, lowest, checks, samples = [], 0., float('inf'), 0, []
    tree = STRtree([x[0] for x in second])
    for plan, low, high in first:
        for hit in tree.query(plan, predicate='intersects'):
            other, a, b = second[hit]
            projected = plan.intersection(other)
            regions = vertical_overlap(projected, low, high, a, b)
            if not regions:
                continue
            area = union_all([shape_ for shape_, _, _ in regions])
            bottom = min(z for _,z,_ in regions)
            height = max(z for _,_,z in regions)
            maximum = max(maximum, height)
            lowest = min(lowest, bottom)
            polygons.append(area)
            row = {'areaM2': area.area, 'lowestIntersectionMnhn': bottom, 'maximumOverlapHeightM': height,
                   'representativeUtm': list(area.representative_point().coords[0])}
            samples = sorted([*samples, row], key=lambda x: -x['areaM2'])[:3]
            checks += 1
    return {'actualOverlappingCollisionPlanM2': union_all(polygons).area, 'maximumLocalSharedCollisionHeightM': maximum,
            'lowestPhysicalIntersectionMnhn': lowest if polygons else None,
            'intersectingPrismPairs': checks, 'largestIntersections': samples}


def player_headroom(building):
    floor = building.get('roadway')
    base = building['originUtm'][2]
    return base + max((p[2] for p in (floor or {}).get('vertices', [])), default=0.) + 2.18


def door_probe(owner, neighbor):
    door = owner['interior'].get('entrance')
    if not door:
        return None
    ox,oy,oz = owner['originUtm']
    e,n,z = door['localXYZ']
    vector = door['inwardXY']; norm = hypot(*vector)
    i,j = vector[0]/norm, vector[1]/norm
    x,y = ox+e, oy+n
    threshold = oz+z
    width = door['widthM']
    path = LineString([(x-i*.75,y-j*.75), (x+i*.75,y+j*.75)])
    height = threshold + FOCUS_HEIGHT
    volume = union_all([clip_linear(clip_linear(shape_, lambda p: height-low(p)), lambda p: high(p)-height)
                        for shape_, low, high in neighbor])
    crosses = []
    for station in (-.35, 0., .35):
        a, b = x+i*station,y+j*station
        stripe = LineString([(a+j*width/2,b-i*width/2),(a-j*width/2,b+i*width/2)])
        crosses.append({'stationRelativeToThresholdM': station, 'blockedWidthM': volume.intersection(stripe).length})
    return {'doorUtm': [x,y], 'doorWidthM': width, 'probeBodyHeightAboveThresholdM': FOCUS_HEIGHT,
            'maximumBlockedWidthM': max(row['blockedWidthM'] for row in crosses),
            'blockedCentrelineM': volume.intersection(path).length, 'crossings': crosses}


def inspect(args):
    data = read_json(args.preflight)
    geometry_path = args.geometry / 'geometry.json'
    want = data['surveyFootprintPairsOverlap']
    selected = {row[key] for row in want for key in ('first','second')}
    selected.update(row[key] for row in data['outwardTwoMetreDoorlineNeighborOverlaps'] for key in ('buildingId','neighbor'))
    require(file_sha256(args.archive) == data['officialSourceArchiveSha256'], 'The re-opened official CityGML archive changed')
    structures = {row['cityGmlId']: row for row in read_json(geometry_path)['buildings'] if row['cityGmlId'] in selected}
    require(structures.keys() == selected, 'An audited source pair is missing')
    parts = {key: solid_parts(row) for key,row in structures.items()}
    official = official_identity(args.archive, selected)
    reports = []
    for pair in want:
        a,b = pair['first'], pair['second']
        r = real_conflict(parts[a], parts[b])
        d = {a: door_probe(structures[a], parts[b]), b: door_probe(structures[b], parts[a])}
        bound = max((x['maximumBlockedWidthM'] / x['doorWidthM'] for x in d.values() if x), default=0.)
        minimum_headroom = max(player_headroom(structures[a]), player_headroom(structures[b]))
        source_roof = bool(structures[a].get('roofCollisionSlabs') or structures[b].get('roofCollisionSlabs'))
        if bound > .9:
            status = 'source_door_obstructed'
        elif r['actualOverlappingCollisionPlanM2'] <= .20:
            status = 'seam_or_disjoint_prisms'
        elif source_roof and r['lowestPhysicalIntersectionMnhn'] > minimum_headroom:
            status = 'measured_roof_overlap_above_modeled_walkable_floor_headroom'
        else:
            status = 'material_solid_collision_review'
        if pair['observedClass'] == 'survey_part_or_duplicate_check' or bound > .9:
            reports.append({**pair, **r, 'doorCollisionProbes': d, 'maskAboveModeledFloorHeadroomMnhn': minimum_headroom, 'resolvedClass': status})
    approaches = []
    for row in data['outwardTwoMetreDoorlineNeighborOverlaps']:
        key, other = row['buildingId'], row['neighbor']
        approaches.append({**row, 'actualDoorBodyProbe': door_probe(structures[key], parts[other])})
    used = {row[key] for row in reports for key in ('first','second')}
    return {'format': 'berlin-repaired-city-prism-overlap-source-review-1', 'tile': data['tile'],
            'sourcePreflightSha256': file_sha256(args.preflight), 'officialCityGmlArchiveSha256': data['officialSourceArchiveSha256'],
            'sourceGeometrySha256': file_sha256(geometry_path), 'allPlanarPairsExaminedAgainstSourcePrisms':len(want),
            'materialPlanPairsAndDoorBlockers': reports, 'priorOutwardDoorlineCases': approaches,
            'officialCityGmlRelationships': {key: value for key,value in official.items() if key in used},
            'interpretation': 'Closed MLOD-source prisms and door height tests. Distinct from engine acceptance.'}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('geometry','archive','preflight','out'):
        parser.add_argument('--'+key,type=Path,required=True)
    args=parser.parse_args()
    require_new(args.out)
    write_json(args.out, inspect(args))


if __name__ == '__main__':
    main()
