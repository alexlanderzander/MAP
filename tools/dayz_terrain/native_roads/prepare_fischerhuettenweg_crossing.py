#!/usr/bin/env python3
"""Build survey-bound A115, railway and forest-path geometry at Fischerhüttenweg."""

import argparse
from bisect import bisect_right
from math import ceil, floor
from pathlib import Path
from statistics import median

import numpy as np
from shapely import union_all
from shapely.geometry import LineString, Point, box

from prepare_detailnetz import geometry_parts, sha256
from prepare_huettenweg_crossing import (LocalFrame, RoadModel, axis, build_surface, collect_grid,
                                         crossing_clearance, get_features, joined, local_frame,
                                         plane, profiles, retained, robust_plane, sections, terrain_cut)
from prepare_potsdamer_survey import write_json
from prepare_street_surfaces import FRAME, OFFSET, NativeGround, triangulated


AVUS_PLATE = "bauwerkeflaechen.DEBE06YYA00037H2"
RAIL_PLATE = "bauwerkeflaechen.DEBE06YYA00037F9"
UPPER_AXES = ((299485, 299486), (299482, 299483))
LOWER_AXIS = (47882, 83101)
UPPER_ROADS = (32092, 33146, 33147, 33399, 57457, 59439, 59440, 59460)
UPPER_WALLS = (92084, 92239, 92424, 92432, 92449)
RAIL_WALLS = (92071, 92727)
LOWER_ENDS = (-44., -18., 76., 112.)
UPPER_ENDS = (-56., -19., 18., 44.)
PLANE_PORTALS = (-42., -36., -30., -22., 22., 30., 34., 62., 68., 76., 87., 96.)
UPPER_DEPTH = .73
RAIL_DEPTH = .75
MODEL_CLEARANCE = 4.


def bound(frame, geometry, ends, side):
    begin, _, _, end = ends
    return geometry.intersection(frame.projected(box(begin, side[0], end, side[1])))


def paved_trace(frame, official_axis, pavement):
    reference, area = frame.local(official_axis), frame.local(pavement)
    first, _, _, last = LOWER_ENDS
    points = []
    stations = [first - .001, *np.linspace(first, last, int(2 * (last - first)) + 1), last + .001]
    for s in stations:
        across = LineString([(s, -10.), (s, 10.)])
        origin = reference.intersection(across)
        strips = list(geometry_parts(area.intersection(across), "LineString"))
        if origin.geom_type != "Point" or not strips:
            raise ValueError(f"Surveyed forest pavement ends before its intended seam at {s} m")
        measured = min(strips, key=lambda section: section.distance(origin))
        if measured.length < 3.2:
            raise ValueError(f"Surveyed forest pavement narrows to {measured.length:.3f} m at station {s}")
        points.append(frame.world(s, measured.interpolate(.5, normalized=True).y))
    return LineString(points)


def path_profile(frame, lane, footprint, samples):
    path = frame.local(lane)
    controls = []
    interior = footprint.buffer(-.30)
    for s in PLANE_PORTALS:
        on_axis = path.intersection(LineString([(s, -10.), (s, 10.)]))
        if on_axis.geom_type != "Point" or on_axis.is_empty:
            raise ValueError(f"No mapped forest-path section at {s} m")
        measured = []
        for e, n, h, top in samples:
            if h is None or top is None or not 49.5 < h < 53.0 or abs(top - h) > .32:
                continue
            x, y = frame.point(e, n)
            if abs(x - s) < 2.25 and abs(y - on_axis.y) < 2.0 and interior.contains(Point(e, n)):
                measured.append(h)
        if len(measured) < 3:
            raise ValueError(f"Insufficient unobstructed Fischerhüttenweg elevation cells at {s} m")
        controls.append({"stationM": s, "heightMnhn": float(median(measured)), "measuredCells": len(measured),
                         "heightRangeMnhn": [min(measured), max(measured)]})

    levels = [row["heightMnhn"] for row in controls]

    def elevation(s, _):
        i = max(0, min(len(PLANE_PORTALS) - 2, bisect_right(PLANE_PORTALS, s) - 1))
        x1, x2 = PLANE_PORTALS[i:i + 2]
        y1, y2 = levels[i:i + 2]
        return y1 + (y2 - y1) * (s - x1) / (x2 - x1)

    return controls, elevation


def transition(frame, grade, ends, ground, point):
    s, t = frame.point(*point)
    a, b, c, d = ends
    if b <= s <= c:
        return grade(s, t)
    endpoint = a if s < b else d
    span = b - a if s < b else d - c
    away = abs(s - endpoint)
    f = min(1., away / span)
    blend = f * f * (3. - 2. * f)
    return grade(s, t) + (1. - blend) * (ground.height(*frame.world(endpoint, t)) + OFFSET - grade(endpoint, t))


def seam_ribbons(frame, area, ends, ground):
    # Each endpoint has a piecewise-linear crossfall on the native WRP grid.
    # Extrude its actual breaklines into the transition before triangulating.
    if area.is_empty:
        return
    left, low, right, high = frame.local(area).bounds
    begin, middle_a, middle_b, end = ends
    clips = [(left, middle_a, begin), (middle_b, right, end)]
    central = area.intersection(frame.projected(box(middle_a, low - 1., middle_b, high + 1.)))
    if central.area:
        yield central
    for start, finish, boundary in clips:
        if start >= finish:
            continue
        x, y = frame.world(boundary, 0.)
        x, y = x - FRAME[0], y - FRAME[1]
        dx, dy = -frame.along_north, frame.along_east
        cross = {low - .001, high + .001}
        for value, slope in ((x, dx), (y, dy), (x + y, dx + dy)):
            if abs(slope) < 1e-10:
                continue
            limits = sorted(((value + slope * low) / ground.step, (value + slope * high) / ground.step))
            for grid in range(ceil(limits[0]), floor(limits[1]) + 1):
                t = (grid * ground.step - value) / slope
                if low < t < high:
                    cross.add(t)
        widths = sorted(cross)
        for a, b in zip(widths[:-1], widths[1:], strict=True):
            piece = area.intersection(frame.projected(box(start - .001, a, finish + .001, b)))
            if piece.area:
                yield piece.difference(central)


def walls(lines, deck, paved):
    return lines.buffer(.27, cap_style="flat").intersection(deck).difference(paved.buffer(.085))


def add_wall_solids(model, clip, top, under):
    for face in triangulated(clip):
        if retained(face):
            model.add_wall(face, top, under)


def build_trail(model, frame, area, ground, grade, cladding):
    _, a, b, _ = LOWER_ENDS
    central = area.intersection(frame.projected(box(a, -10., b, 10.)))
    stations = (a, *(s for s in PLANE_PORTALS if a < s < b), b)
    # Each central interval shares one surveyed grade plane, so the closed
    # collision parts can be larger than the road/water checking triangles.
    for start, finish in zip(stations[:-1], stations[1:], strict=True):
        strip = central.intersection(frame.projected(box(start, -10., finish, 10.)))
        build_surface(model, frame, strip, (start, start, finish, finish), ground, grade, .17, cladding, repair=True)
    for piece in seam_ribbons(frame, area.difference(central), LOWER_ENDS, ground):
        for face in sections(frame, piece, LOWER_ENDS, ground, repair=True):
            model.add_slab(face, grade, .17, cladding, collision=True)


def build(survey, detailnetz, structures, wrp, dgm, bdom):
    geometry = get_features(structures)
    deck, rail = geometry[AVUS_PLATE], geometry[RAIL_PLATE]
    if (not deck.is_valid or not rail.is_valid or abs(deck.area - 322.482301) > .005
            or abs(rail.area - 225.900459) > .005):
        raise ValueError("The official Fischerhüttenweg structures changed footprint")
    source_axes = get_features(detailnetz)
    upper_routes = [axis(source_axes, identifiers) for identifiers in UPPER_AXES]
    forest_axis = axis(source_axes, LOWER_AXIS)
    center, rc = deck.centroid, rail.centroid
    up, low = local_frame(center, upper_routes[0]), local_frame(center, forest_axis)
    rail_frame = LocalFrame(rc.x, rc.y, up.along_east, up.along_north)
    samples = collect_grid(center, dgm, bdom)
    road = get_features(survey / "cm_fahrbahn.json")
    pavements = get_features(survey / "cl_gehweg.json")
    linework = get_features(survey / "bauwerkelinien.json")
    upper_paved = joined(road, [f"cm_fahrbahn.{i}" for i in UPPER_ROADS])
    forest_paved = bound(low, road["cm_fahrbahn.33297"], LOWER_ENDS, (-8., 8.))
    abutments = walls(joined(linework, [f"bauwerkelinien.{i}" for i in UPPER_WALLS]), deck, forest_paved)
    rail_abutments = walls(joined(linework, [f"bauwerkelinien.{i}" for i in RAIL_WALLS]), rail, forest_paved)
    walking = bound(low, joined(pavements, ("cl_gehweg.432414", "cl_gehweg.689952")), LOWER_ENDS, (-8., 8.))
    walking = walking.difference(forest_paved).difference(abutments.union(rail_abutments).buffer(.085))
    if min(abutments.area, rail_abutments.area) < 1. or (forest_paved.union(walking)).intersection(abutments.union(rail_abutments)).area > 1e-8:
        raise ValueError("Surveyed abutments do not preserve a continuous paved trail and footway")
    paved_center = paved_trace(low, forest_axis, road["cm_fahrbahn.33297"])
    portal_data, path_grade = path_profile(low, paved_center, forest_paved.union(walking), samples)

    # Keep a separate model origin for each level so placement remains readable.
    upper = RoadModel("berlin_avus_fischerhuettenweg_bridge", [center.x, center.y, 55.])
    path = RoadModel("berlin_fischerhuettenweg_forest_path", [center.x, center.y, 50.])
    railway = RoadModel("berlin_fischerhuettenweg_rail_span", [rc.x, rc.y, 55.])
    highway_fit = []
    with NativeGround(wrp, FRAME) as ground:
        for side, identifiers in zip(((-20., 0.), (0., 20.)), UPPER_AXES, strict=True):
            half = up.projected(box(-25., side[0], 25., side[1]))
            slab = deck.intersection(half)
            pavement = bound(up, upper_paved, UPPER_ENDS, side)
            measured = bound(up, upper_paved, (-26., -19., 18., 26.), side).buffer(-.65)
            fit_data = [(*up.point(e, n), top) for e, n, _, top in samples if top is not None
                        and 54.95 < top < 56.15 and measured.contains(Point(e, n)) and abs(up.point(e, n)[1]) >= 3.]
            coeff, quality = robust_plane(fit_data, .15)
            highway_fit.append({"axisIds": identifiers, "gradePlaneMnhn": coeff, "fit": quality, "deckM2": slab.area})

            def highway_grade(p):
                return transition(up, lambda s, t: plane(coeff, s, t), UPPER_ENDS, ground, p)

            def underside(p):
                return path_grade(*low.point(*p)) - .48

            exposed = slab.intersection(pavement)
            central_crossing = slab.difference(exposed)
            for area, thick, material in ((exposed, UPPER_DEPTH, "deck"), (central_crossing, UPPER_DEPTH, "stone"),
                                          (pavement.difference(deck), .34, "deck")):
                for piece in seam_ribbons(up, area, UPPER_ENDS, ground):
                    build_surface(upper, up, piece, UPPER_ENDS, ground, highway_grade, thick, material, repair=True)
            add_wall_solids(upper, abutments.intersection(half),
                            lambda p: highway_grade(p) - UPPER_DEPTH + .06, underside)

        rail_filters = rail.buffer(-.95)
        rail_fit = [(*rail_frame.point(e, n), top) for e, n, _, top in samples
                    if top is not None and 54.98 < top < 55.55 and rail_filters.contains(Point(e, n))]
        rail_coeff, rail_quality = robust_plane(rail_fit, .18)

        def railway_grade(p):
            return plane(rail_coeff, *rail_frame.point(*p))

        build_surface(railway, rail_frame, rail, (-22., -19., 19., 22.), ground, railway_grade,
                      RAIL_DEPTH, "stone", repair=True)
        add_wall_solids(railway, rail_abutments, lambda p: railway_grade(p) - RAIL_DEPTH + .06, underside)

        def trail_grade(p):
            return transition(low, path_grade, LOWER_ENDS, ground, p)

        for cladding, area in (("deck", forest_paved), ("stone", walking)):
            build_trail(path, low, area, ground, trail_grade, cladding)
        patch, terrain = terrain_cut((upper, path, railway), ground, minimum_elevation=49.27, maximum_cut=6.1)
        terrain["baseWrpSha256"] = sha256(wrp)

        class CutGround(NativeGround):
            def _vertex(self, column, row):
                cut = patch.get((column, row))
                return super()._vertex(column, row) if cut is None else cut

        with CutGround(wrp, FRAME) as adjusted:
            for record, route in zip(highway_fit, upper_routes, strict=True):
                record["profiles"] = profiles(up, route, UPPER_ENDS, (-1.75, 0., 1.75), upper, ground, adjusted)
            forest_probes = profiles(low, paved_center, LOWER_ENDS, (-1.35, 0., 1.35), path, ground, adjusted)
            checks = [row for e in highway_fit for row in e["profiles"]] + forest_probes
            if max(row["maxGradePercent"] for row in checks) > 8.:
                raise ValueError(f"Source profiles exceed 8% longitudinal grade: {checks}")
            if max(max(row["seamStepM"]) for row in checks) > .007:
                raise ValueError(f"Source profiles leave a roadway endpoint step: {checks}")

    proof = {"format": "berlin-fischerhuettenweg-survey-candidate-1", "world": "berlinfull", "nativeBlock": [17, 11],
             "alkisFootprints": {AVUS_PLATE: deck.area, RAIL_PLATE: rail.area}, "highway": highway_fit,
             "forestPath": {"axisIds": LOWER_AXIS, "outdoorElevationControls": portal_data, "paths": forest_probes,
                            "gapTreatment": "Linear interpolation between unobstructed official portal elevations",
                            "profileAxis": "Measured pavement-section midpoints nearest the official trail axis"},
             "railway": {"gradePlaneMnhn": rail_coeff, "fit": rail_quality, "trackGeometryModelled": False},
             "highwayClearance": crossing_clearance(upper, path, minimum_required=MODEL_CLEARANCE, deck_depth=UPPER_DEPTH),
             "railwayClearance": crossing_clearance(railway, path, minimum_required=MODEL_CLEARANCE, deck_depth=RAIL_DEPTH),
             "abutmentSourceIds": {"highway": UPPER_WALLS, "railway": RAIL_WALLS},
             "terrainPatch": terrain, "sourceRastersSha256": {"dgm1": sha256(dgm), "bdom": sha256(bdom)},
             "sourceGeometryOnly": True, "nativeDriveTested": False}
    return dict(highway=upper.data(), lower=path.data(), railway=railway.data()), proof


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("survey", "detailnetz", "structures", "terrain", "dgm1", "bdom", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        parser.error("The candidate output directory must be new")
    models, proof = build(args.survey, args.detailnetz, args.structures, args.terrain, args.dgm1, args.bdom)
    args.out.mkdir()
    for purpose, model in models.items():
        write_json(args.out / f"{purpose}-geometry.json", model)
    write_json(args.out / "terrain-height-patch.json", proof["terrainPatch"])
    write_json(args.out / "survey-proof.json", proof)
    print("Fischerhüttenweg", len(proof["terrainPatch"]["changedVertices"]), "WRP vertex adjustments")


if __name__ == "__main__":
    main()
