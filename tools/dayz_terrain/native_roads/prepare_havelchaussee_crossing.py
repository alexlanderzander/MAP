#!/usr/bin/env python3
"""Build survey-bound A115, rail and Kronprinzessinnenweg models near Havelchaussee."""

import argparse
from bisect import bisect_right
from math import ceil
from pathlib import Path
from statistics import median

from shapely.geometry import LineString, Point, box
from shapely.prepared import prep

from prepare_detailnetz import geometry_parts, sha256
from prepare_fischerhuettenweg_crossing import add_wall_solids, bound, seam_ribbons, transition, walls
from prepare_huettenweg_crossing import (
    LocalFrame, RoadModel, axis, build_surface, collect_grid, crossing_clearance, get_features,
    joined, local_frame, plane, profiles, robust_plane, sections, terrain_cut,
)
from prepare_potsdamer_survey import write_json
from prepare_street_surfaces import FRAME, NativeGround


AVUS = 'bauwerkeflaechen.DEBE06YYA00037I5'
RAIL = 'bauwerkeflaechen.DEBE06YYA00037Ke'
HIGHWAY = (
    ((299481, 299482), (33448, 59460), (0., 20.), (-45., -18., 18., 46.)),
    ((299484, 299485), (33400, 59440), (-20., 0.), (-71., -18., 18., 64.)),
)
LOWER_AXIS = (49711,)
LOWER_ROADS = (32036, 59521)
AVUS_WALLS = (92050, 92301, 92305, 92363, 92430, 92776)
RAIL_WALLS = (92043, 92049, 92088, 92089, 92155, 92182, 92228, 92262, 92444, 92610)
LOWER_ENDS = (-33., -21., 59.45, 74.55)
LOWER_CONTROLS = (-31., -27., -23., -19., 19., 23., 28., 33., 36., 62., 66., 69., 72.)
AVUS_DEPTH = .73
RAIL_DEPTH = .75
MINIMUM_MODEL_CLEARANCE = 2.60


def plane_samples(frame, area, samples, least, most):
    interior = prep(area)
    return [(*frame.point(e, n), top) for e, n, _, top in samples
            if top is not None and least < top < most and interior.contains(Point(e, n))]


def surveyed_road_midline(frame, route, area):
    start, _, _, end = LOWER_ENDS
    geometry = frame.local(area)
    center = frame.local(route)
    count = ceil((end - start) * 2.)
    stations = [start - .001, *(start + (end - start) * i / count for i in range(count + 1)), end + .001]
    result = []
    for station in stations:
        cross = LineString([(station, -10.), (station, 10.)])
        official = center.intersection(cross)
        candidates = list(geometry_parts(geometry.intersection(cross), 'LineString'))
        if official.geom_type != 'Point' or official.is_empty or not candidates:
            raise ValueError(f'Surveyed lower approach breaks at station {station:.3f} m')
        section = min(candidates, key=lambda lane: lane.distance(official))
        if section.length < 4.20 or section.distance(official) > .10:
            raise ValueError(f'Surveyed lower route is too narrow or off axis at station {station:.3f} m')
        midpoint = section.interpolate(.5, normalized=True)
        result.append(frame.world(station, midpoint.y))
    return LineString(result)


def measured_lower_profile(frame, route, corridor, upper_plan, samples):
    local_route = frame.local(route)
    interior = prep(corridor.buffer(-.30).difference(upper_plan.buffer(.20)))
    controls = []
    for station in LOWER_CONTROLS:
        cross = local_route.intersection(LineString([(station, -12.), (station, 12.)]))
        if cross.geom_type != 'Point' or cross.is_empty:
            raise ValueError(f'Ambiguous lower road axis at station {station} m')
        measured = []
        for e, n, height, surface in samples:
            if height is None or surface is None or not 41.65 < height < 44.5 or abs(height - surface) > .27:
                continue
            along, side = frame.point(e, n)
            if abs(along - station) < 1.65 and abs(side - cross.y) < 1.65 and interior.contains(Point(e, n)):
                measured.append(height)
        if len(measured) < 3:
            raise ValueError(f'Insufficient exposed Kronprinzessinnenweg portal samples at station {station} m')
        controls.append({'stationM': station, 'heightMnhn': median(measured), 'measuredCells': len(measured),
                         'heightRangeMnhn': [min(measured), max(measured)]})

    def elevation(station, _):
        index = max(0, min(len(controls) - 2, bisect_right(LOWER_CONTROLS, station) - 1))
        a, b = controls[index:index+2]
        fraction = (station - a['stationM']) / (b['stationM'] - a['stationM'])
        return a['heightMnhn'] + fraction * (b['heightMnhn'] - a['heightMnhn'])

    return controls, elevation


def add_lower_surface(model, frame, area, ground, grade):
    first, a, b, last = LOWER_ENDS
    low, high = frame.local(area).bounds[1::2]
    central = area.intersection(frame.projected(box(a, low - 1., b, high + 1.)))
    stations = (a, *(station for station in LOWER_CONTROLS if a < station < b), b)
    for start, finish in zip(stations[:-1], stations[1:], strict=True):
        strip = central.intersection(frame.projected(box(start, low - 1., finish, high + 1.)))
        build_surface(model, frame, strip, (start, start, finish, finish), ground, grade, .23, 'deck', repair=True)
    # The source mesh explicitly follows breaklines across both native road seams.
    for piece in seam_ribbons(frame, area.difference(central), LOWER_ENDS, ground):
        for face in sections(frame, piece, (first, a, b, last), ground, repair=True):
            model.add_slab(face, grade, .23, 'deck', collision=True)


def build(survey, wrp, dgm, bdom):
    structures = get_features(survey / 'bauwerkeflaechen.json')
    deck, rail = structures[AVUS], structures[RAIL]
    if not deck.is_valid or not rail.is_valid or abs(deck.area - 227.903241) > .005 or abs(rail.area - 184.4) > .10:
        raise ValueError('The official Havelchaussee structures changed footprint')
    source_axes = get_features(survey / 'detailnetz.json')
    routes = [axis(source_axes, identifiers) for identifiers, _, _, _ in HIGHWAY]
    lower_route = source_axes[f'c_strassenabschnitte.{LOWER_AXIS[0]}']
    center, rc = deck.centroid, rail.centroid
    high, low = local_frame(center, routes[0]), local_frame(center, lower_route)
    rail_frame = LocalFrame(rc.x, rc.y, high.along_east, high.along_north)
    samples = collect_grid(center, dgm, bdom)
    roads = get_features(survey / 'cm_fahrbahn.json')
    linework = get_features(survey / 'bauwerkelinien.json')
    lower_paved = bound(low, joined(roads, [f'cm_fahrbahn.{i}' for i in LOWER_ROADS]), LOWER_ENDS, (-8., 8.))
    if lower_paved.geom_type != 'Polygon' or lower_paved.intersection(lower_route).length < 106.9:
        raise ValueError('Vermessene Kronprinzessinnenweg surface is discontinuous')
    avus_abutments = walls(joined(linework, [f'bauwerkelinien.{i}' for i in AVUS_WALLS]), deck, lower_paved)
    rail_abutments = walls(joined(linework, [f'bauwerkelinien.{i}' for i in RAIL_WALLS]), rail, lower_paved)
    if min(avus_abutments.area, rail_abutments.area) < 1.:
        raise ValueError('Surveyed abutments do not bound both portals')
    uncut_lower = joined(roads, [f'cm_fahrbahn.{i}' for i in LOWER_ROADS])
    lower_midline = surveyed_road_midline(low, lower_route, uncut_lower)
    lower_controls, lower_elevation = measured_lower_profile(low, lower_midline, lower_paved, deck.union(rail), samples)
    upper = RoadModel('berlin_avus_havelchaussee_bridge', [center.x, center.y, 46.])
    path = RoadModel('berlin_kronprinzessinnenweg_underpass', [center.x, center.y, 42.])
    railway = RoadModel('berlin_havelchaussee_rail_span', [rc.x, rc.y, 46.])
    highway_fit = []
    with NativeGround(wrp, FRAME) as ground:
        for route, (identifiers, road_ids, limits, ends) in zip(routes, HIGHWAY, strict=True):
            half = high.projected(box(-23., limits[0], 23., limits[1]))
            slab = deck.intersection(half)
            tarmac = joined(roads, [f'cm_fahrbahn.{i}' for i in road_ids])
            paved = bound(high, tarmac, ends, limits)
            measured = bound(high, tarmac, (-28., -18., 18., 28.), limits).buffer(-.90)
            coefficients, quality = robust_plane(plane_samples(high, measured, samples, 46.12, 46.78), .145)

            def highway_grade(point):
                return transition(high, lambda s, t: plane(coefficients, s, t), ends, ground, point)

            asphalt = slab.intersection(paved)
            for area, thickness, material in ((asphalt, AVUS_DEPTH, 'deck'), (slab.difference(asphalt), AVUS_DEPTH, 'stone'),
                                               (paved.difference(deck), .34, 'deck')):
                for piece in seam_ribbons(high, area, ends, ground):
                    build_surface(upper, high, piece, ends, ground, highway_grade, thickness, material, repair=True)
            add_wall_solids(upper, avus_abutments.intersection(half),
                            lambda point: highway_grade(point) - AVUS_DEPTH + .06,
                            lambda point: lower_elevation(*low.point(*point)) - .50)
            highway_fit.append({'axisIds': identifiers, 'roadSourceIds': road_ids, 'roadwayDeckAreaM2': asphalt.area,
                                'gradePlaneMnhn': coefficients, 'fit': quality, 'endpointStationsM': ends})

        rail_coeff, rail_quality = robust_plane(plane_samples(rail_frame, rail.buffer(-.60), samples, 45.94, 46.56), .21)

        def rail_grade(point):
            return plane(rail_coeff, *rail_frame.point(*point))

        build_surface(railway, rail_frame, rail, (-20., -18., 18., 20.), ground, rail_grade, RAIL_DEPTH, 'stone', repair=True)
        add_wall_solids(railway, rail_abutments, lambda point: rail_grade(point) - RAIL_DEPTH + .06,
                        lambda point: lower_elevation(*low.point(*point)) - .50)
        add_lower_surface(path, low, lower_paved, ground, lambda point: transition(low, lower_elevation, LOWER_ENDS, ground, point))
        cut, patch = terrain_cut((upper, path, railway), ground, minimum_elevation=41.52, maximum_cut=5.5)
        patch['baseWrpSha256'] = sha256(wrp)

        class CutGround(NativeGround):
            def _vertex(self, column, row):
                elevation = cut.get((column, row))
                return super()._vertex(column, row) if elevation is None else elevation

        with CutGround(wrp, FRAME) as adjusted:
            for record, route, (_, _, _, ends) in zip(highway_fit, routes, HIGHWAY, strict=True):
                record['profiles'] = profiles(high, route, ends, (-2.0, 0., 2.0), upper, ground, adjusted)
            lower_grade = profiles(low, lower_midline, LOWER_ENDS, (-1.35, 0., 1.35), path, ground, adjusted)
            if max(row['maxGradePercent'] for record in highway_fit for row in record['profiles']) > 8.:
                raise ValueError(f'An A115 model lane exceeds 8% longitudinal grade: {highway_fit}')
            if max(row['maxGradePercent'] for row in lower_grade) > 15.:
                raise ValueError(f'Kronprinzessinnenweg model exceeds 15% grade: {lower_grade}')
            if max(max(row['seamStepM']) for record in highway_fit for row in record['profiles']) > .008 or \
                    max(max(row['seamStepM']) for row in lower_grade) > .008:
                raise ValueError('A source model does not meet the existing road elevation at a seam')

    report = {
        'format': 'berlin-havelchaussee-crossing-source-1', 'world': 'berlinfull', 'nativeBlock': [16, 10],
        'alkisFootprints': {AVUS: deck.area, RAIL: rail.area}, 'highway': highway_fit,
        'lowerRoad': {'name': 'Kronprinzessinnenweg', 'trafficLevel': -2, 'axisIds': LOWER_AXIS,
                      'roadSourceIds': LOWER_ROADS, 'controls': lower_controls, 'profiles': lower_grade,
                      'profileAxis': 'Measured pavement-section midpoints nearest the official axis',
                      'portalHeightMethod': 'Interpolated between unobstructed paved DGM1 cells confirmed by bDOM'},
        'railway': {'gradePlaneMnhn': rail_coeff, 'fit': rail_quality, 'trackGeometryModelled': False},
        'highwayClearance': crossing_clearance(upper, path, minimum_required=MINIMUM_MODEL_CLEARANCE, deck_depth=AVUS_DEPTH),
        'railwayClearance': crossing_clearance(railway, path, minimum_required=MINIMUM_MODEL_CLEARANCE, deck_depth=RAIL_DEPTH),
        'abutments': {'highwaySourceIds': AVUS_WALLS, 'railwaySourceIds': RAIL_WALLS,
                      'modeledThicknessM': .54, 'highwayFootprintM2': avus_abutments.area,
                      'railwayFootprintM2': rail_abutments.area,
                      'lowerPavedOverlapM2': avus_abutments.union(rail_abutments).intersection(lower_paved).area},
        'terrainPatch': patch, 'sourceRastersSha256': {'dgm1': sha256(dgm), 'bdom': sha256(bdom)},
        'sourceVectorsSha256': {name: sha256(survey / (name + '.json')) for name in
                                ('bauwerkeflaechen', 'bauwerkelinien', 'cm_fahrbahn', 'detailnetz')},
        'nativeBinarized': False, 'nativeDriveTested': False,
    }
    return {'highway': upper.data(), 'lower': path.data(), 'railway': railway.data()}, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('survey', 'terrain', 'dgm1', 'bdom', 'out'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        parser.error('Choose an unused output directory')
    models, proof = build(args.survey, args.terrain, args.dgm1, args.bdom)
    args.out.mkdir()
    for role, geometry in models.items():
        write_json(args.out / f'{role}-geometry.json', geometry)
    write_json(args.out / 'terrain-height-patch.json', proof['terrainPatch'])
    write_json(args.out / 'survey-proof.json', proof)


if __name__ == '__main__':
    main()
