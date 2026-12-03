#!/usr/bin/env python3
"""Prepare the measured Wannseebrücke deck and isolated terrain connectors."""

import argparse
from bisect import bisect_right
from math import ceil, dist, floor
from pathlib import Path

import numpy as np
import shapely
from shapely import union_all
from shapely.affinity import affine_transform
from shapely.geometry import LineString, Point, Polygon, box, shape
from shapely.ops import linemerge

from prepare_detailnetz import geometry_parts, sha256
from prepare_potsdamer_survey import add_mesh, solid, triangle_height, write_json
from prepare_street_surfaces import FRAME, OFFSET, NativeGround, clip_polygons, json_file, triangulated
from surveyed_road_heights import raster_point, sample_dgm

NAME = "berlin_wannsee_survey"
DECK = "bauwerkeflaechen.DEBE06YYD00002mJ"
ABUTMENTS = ("bauwerkelinien.92474", "bauwerkelinien.92813")
ROAD_AXIS = ("c_strassenabschnitte.8466", "c_strassenabschnitte.8467")
APPROACH_WEST = (-60., -50.)
APPROACH_EAST = (38., 48.)
NAVIGATION_WIDTH = 13.
NAVIGATION_SOFFIT = (35.21, 35.43, 35.34)
NAVIGATION_REFERENCE_WATER = 29.42
MIN_FACE_M2 = .00008


def selected(path, ids):
    found = {f["id"]: shape(f["geometry"]) for f in json_file(path)["features"] if f["id"] in ids}
    if set(found) != set(ids):
        raise ValueError(f"{path}: survey reference changed")
    return [found[key] for key in ids]


def capture_elevations(survey, terrain, dgm1, bdom):
    deck, = selected(survey / "bauwerkeflaechen.json", (DECK,))
    left, bottom, right, top = deck.bounds
    points = [(e + .5, n + .5) for e in range(floor(left) - 26, ceil(right) + 26)
              for n in range(floor(bottom) - 10, ceil(top) + 10)]
    cells = [raster_point(point) for point in points]
    tiles = {(e, n) for e, n, _ in cells}
    if len(tiles) != 1:
        raise ValueError("Wannseebrücke samples must be in a single Berlin elevation tile")
    tile = tiles.pop()
    wanted = {cell for _, _, cell in cells}
    ground_source = sample_dgm(dgm1, tile, wanted)
    surface_source = sample_dgm(bdom, tile, wanted)
    with NativeGround(terrain, FRAME) as ground:
        rows = [[e, n, ground_source[cell], surface_source[cell], ground.height(e, n), deck.covers(Point(e, n))]
                for (e, n), (_, _, cell) in zip(points, cells, strict=True)]
    return {"dgmSha256": sha256(dgm1), "bdomSha256": sha256(bdom), "wrpSha256": sha256(terrain),
            "columns": ["east", "north", "dgm1", "bdom", "wrp", "insideAlkisDeck"], "samples": rows}


def fit_carriageway(cells, planar, carriageway):
    samples = []
    driving = carriageway.buffer(-.55)
    for e, n, _, dom, _, _ in cells["samples"]:
        if dom is None or not 35.5 < dom < 37.2:
            continue
        s, t = planar(e, n)
        if abs(s) <= 51 and abs(t) <= 7.5 and driving.covers(Point(s, t)):
            samples.append((s, t, dom))
    if len(samples) < 500:
        raise ValueError("The carriageway survey lacks enough valid deck and approach samples")
    data = np.asarray(samples)
    matrix = np.column_stack((np.ones(len(data)), data[:, :2]))
    retained = np.ones(len(data), dtype=bool)
    for maximum_error in (.15, .12, .10):
        results = np.linalg.lstsq(matrix[retained], data[retained, 2], rcond=None)[0]
        retained = np.abs(matrix @ results - data[:, 2]) <= maximum_error
    if (retained.sum() < 500 or min(data[retained, 0]) > -40 or max(data[retained, 0]) < 40):
        raise ValueError("The carriageway survey no longer supports both bridge approaches")
    intercept, rise, crossfall = np.linalg.lstsq(matrix[retained], data[retained, 2], rcond=None)[0]
    errors = np.abs(matrix[retained] @ [intercept, rise, crossfall] - data[retained, 2])
    return [float(x) for x in (intercept, rise, crossfall)], {
        "samplesUsed": int(retained.sum()), "samplesRejected": int((~retained).sum()),
        "p95AbsoluteResidualM": float(np.quantile(errors, .95)),
        "maximumAbsoluteResidualM": float(max(errors)),
    }


def fragments(geometry, stations):
    for low, high in zip(stations[:-1], stations[1:], strict=True):
        strip = geometry.intersection(box(low, -30, high, 30))
        for face in triangulated(strip):
            if Polygon(face).area >= MIN_FACE_M2:
                yield face


def build(survey, terrain, water_path, cells):
    deck_world, = selected(survey / "bauwerkeflaechen.json", (DECK,))
    abutments = selected(survey / "bauwerkelinien.json", ABUTMENTS)
    route_world = linemerge(shapely.union_all(selected(survey / "c_strassenabschnitte.json", ROAD_AXIS)))
    e, n = deck_world.centroid.coords[0]
    start, end = [np.asarray(edge.centroid.coords[0]) for edge in abutments]
    east, north = (end - start) / np.linalg.norm(end - start)
    to_plan = [east, north, -north, east, -e * east - n * north, e * north - n * east]
    to_world = [east, -north, north, east, e, n]

    def planar(x, y):
        return (x - e) * east + (y - n) * north, -(x - e) * north + (y - n) * east

    def world(s, t):
        return s * east - t * north + e, s * north + t * east + n

    deck = affine_transform(deck_world, to_plan)
    if not deck.is_valid or abs(deck.area - 1643.72) > .02:
        raise ValueError("Wannseebrücke footprint no longer matches the measured plate")
    route = affine_transform(route_world, to_plan)
    u = sorted((affine_transform(edge, to_plan).centroid.x for edge in abutments))
    bounds = affine_transform(box(APPROACH_WEST[0] - 3, -23, APPROACH_EAST[1] + 3, 23), to_world)
    water_raw = json_file(water_path)
    if water_raw["crs"]["properties"]["name"] != "urn:ogc:def:crs:EPSG::25833":
        raise ValueError("Expected the approved EPSG:25833 water mask")
    wet = affine_transform(clip_polygons((shape(row["geometry"]) for row in water_raw["features"]), bounds), to_plan)
    road_types = {}
    claimed = Polygon()
    for layer, material in (("cm_fahrbahn", "deck"), ("ch_radweg", "deck"), ("cl_gehweg", "stone")):
        candidates = [shape(row["geometry"]) for row in json_file(survey / (layer + ".json"))["features"]]
        surface = affine_transform(clip_polygons(candidates, bounds), to_plan).difference(claimed)
        road_types[layer] = material, surface
        claimed = shapely.union(claimed, surface)
    if sha256(terrain) != cells["wrpSha256"]:
        raise ValueError("The measured approach refers to a different WRP")
    coefficients, fit_report = fit_carriageway(cells, planar, road_types["cm_fahrbahn"][1])
    y0, rise, crossfall = coefficients

    def road_height(s, t):
        return y0 + rise * s + crossfall * t

    with NativeGround(terrain, FRAME) as ground:
        def terrain_surface(s, t):
            return ground.height(*world(s, t)) + OFFSET

        def approach(s, t):
            if s < APPROACH_WEST[1]:
                anchor = APPROACH_WEST[0]
                fraction = (s - APPROACH_WEST[0]) / (APPROACH_WEST[1] - APPROACH_WEST[0])
            elif s > APPROACH_EAST[0]:
                anchor = APPROACH_EAST[1]
                fraction = (APPROACH_EAST[1] - s) / (APPROACH_EAST[1] - APPROACH_EAST[0])
            else:
                return max(terrain_surface(s, t), road_height(s, t))
            fraction = min(1., max(0., fraction))
            blend = fraction * fraction * (3 - 2 * fraction)
            seam_lift = terrain_surface(anchor, t) - road_height(anchor, t)
            # Anchor the blend to the undisturbed ends. Per-point interpolation
            # from the depressed terrain would inherit the false canal grade.
            return max(terrain_surface(s, t), road_height(s, t) + (1 - blend) * seam_lift)

        visual = {"vertices": [], "faces": [], "material": []}
        roadway = {"vertices": [], "faces": []}
        colliders = []
        deck_faces = []
        approach_faces = []

        def local(points):
            return [[round(x * east - z * north, 6), round(x * north + z * east, 6), round(y - y0, 6)]
                    for x, z, y in points]

        def add_solid(face, top, bottom, material, *, collider_clearance=None, visual_body=True):
            if visual_body:
                body = solid(face, top, bottom)
                add_mesh(visual, local(body["vertices"]), body["faces"], material)
            if collider_clearance is not None:
                collider = solid(face, lambda s, t: top(s, t) - collider_clearance, bottom)
                colliders.append({"vertices": local(collider["vertices"]), "faces": collider["faces"]})

        def add_road(face, grade, material, floor, store, *, supports):
            points = [(s, t, grade(s, t)) for s, t in face]
            add_mesh(roadway, local(points), [[0, 1, 2]])
            add_solid(face, grade, floor, material, collider_clearance=.045 if supports else None)
            store.append(Polygon(face))

        stations = sorted({-30., 30., *u, *range(-24, 25, 4)})
        used = Polygon()
        for material, surface in [*road_types.values(), ("stone", deck)]:
            section = deck.intersection(surface).difference(used)
            for face in fragments(section, stations):
                add_road(face, road_height, material, lambda s, t: road_height(s, t) - .30,
                         deck_faces, supports=False)
            used = shapely.union(used, section)
        # All deck faces have the same surveyed plane. A full slab provides the
        # same collision surface without duplicating every visual partition.
        for face in triangulated(deck):
            add_solid(face, road_height, lambda s, t: road_height(s, t) - .30, "stone",
                      collider_clearance=.045, visual_body=False)
        corridor = box(APPROACH_WEST[0], -20, APPROACH_EAST[1], 20).difference(deck).difference(wet)
        for material, surface in road_types.values():
            dry = surface.intersection(corridor)
            # Keep each approach triangle within the underlying WRP plane at the seam.
            world_dry = affine_transform(dry, to_world)
            for ground_part in ground.floor_parts(world_dry, (0, 0, 0)):
                part = affine_transform(ground_part, to_plan)
                for face in fragments(part, [*APPROACH_WEST, u[0], u[1], *APPROACH_EAST]):
                    add_road(face, approach, material, lambda s, t: terrain_surface(s, t) - .13,
                             approach_faces, supports=True)

        # Open side bays and six beams at the photographed bank row. Exact sections
        # and pier positions need structural drawings. The opening remains clear.
        girder_offsets = [-12., -7.2, -2.4, 2.4, 7.2, 12.]
        wet_intervals = []
        for offset in girder_offsets:
            transverse = wet.intersection(LineString([(-26, offset), (26, offset)]))
            if transverse.is_empty:
                raise ValueError("The surveyed water no longer crosses the bridge under each girder")
            wet_intervals.append(transverse.bounds[::2])
        water_west = min(interval[0] for interval in wet_intervals)
        water_east = max(interval[1] for interval in wet_intervals)
        pier_west, pier_east = water_west - 1.15, water_east + 1.15
        cruise = wet.intersection(LineString([(-26., 0.), (26., 0.)]))
        water_middle = cruise.centroid.x
        navigation_stations = [water_middle + d for d in (-NAVIGATION_WIDTH / 2., 0., NAVIGATION_WIDTH / 2.)]
        nav = box(navigation_stations[0], -15, navigation_stations[-1], 15)
        depths = [(u[0], 35.38), (pier_west, 34.92), *zip(navigation_stations, NAVIGATION_SOFFIT),
                  (pier_east, 34.82), (u[1], 35.36)]
        breaks = [row[0] for row in depths]

        def soffit(s, _):
            if s <= breaks[0]:
                return depths[0][1]
            if s >= breaks[-1]:
                return depths[-1][1]
            index = bisect_right(breaks, s) - 1
            x1, z1 = depths[index]
            x2, z2 = depths[index + 1]
            return z1 + (z2 - z1) * (s - x1) / (x2 - x1)

        for offset in girder_offsets:
            girder = deck.intersection(box(-30, offset - .44, 30, offset + .44))
            for face in fragments(girder, [-30., *breaks, 30.]):
                add_solid(face, lambda s, t: road_height(s, t) - .29, soffit, "stone", collider_clearance=0.)
            for station in (pier_west, pier_east):
                pillar = box(station - .43, offset - .49, station + .43, offset + .49)
                if pillar.intersection(wet).area or pillar.intersection(nav).area:
                    raise ValueError("An inferred pier would be in the measured channel")
                for face in triangulated(pillar):
                    add_solid(face, soffit, lambda s, t: terrain_surface(s, t) - .20, "stone", collider_clearance=0.)

        # Transparent metal rail with an edge collider above the walking surface.
        for side in (-1, 1):
            guard = deck.intersection(box(-30, 14.45 if side > 0 else -15., 30, 15. if side > 0 else -14.45))
            for face in fragments(guard, [-30., -20., -10., 0., 10., 20., 30.]):
                add_solid(face, lambda s, t: road_height(s, t) + 1.1,
                          lambda s, t: road_height(s, t) + .04, "rail", collider_clearance=0., visual_body=False)
            for lower, upper in ((.13, .17), (1.04, 1.10)):
                beam = deck.intersection(box(-30, side * 14.51 - .035, 30, side * 14.51 + .035))
                for face in fragments(beam, [-30., -20., -10., 0., 10., 20., 30.]):
                    add_solid(face, lambda s, t: road_height(s, t) + upper,
                              lambda s, t: road_height(s, t) + lower, "rail")
            for s in np.arange(-27.5, 27.6, .28):
                picket = box(s - .024, side * 14.51 - .024, s + .024, side * 14.51 + .024)
                if deck.covers(picket):
                    for face in triangulated(picket):
                        add_solid(face, lambda s, t: road_height(s, t) + 1.04,
                                  lambda s, t: road_height(s, t) + .14, "rail")

        plate = union_all(deck_faces)
        ramps = union_all(approach_faces)
        if deck.symmetric_difference(plate).area > .005 or ramps.intersection(wet).area > .00001:
            raise ValueError("Compiled source faces departed from the footprint or reached into water")
        facets = [*deck_faces, *approach_faces]
        spatial = shapely.STRtree(facets)

        def surface_height(s, t):
            hits = spatial.query(Point(s, t).buffer(.000001), predicate="intersects")
            if not len(hits):
                raise ValueError(f"Bridge source mesh misses the expected wheel path at station {s:.3f}")
            nearest = min(hits, key=lambda i: facets[i].distance(Point(s, t)))
            heights = [roadway["vertices"][j][2] + y0 for j in roadway["faces"][nearest]]
            return triangle_height(facets[nearest].exterior.coords[:3], heights, s, t)

        centreline = []
        for s in np.linspace(APPROACH_WEST[0], APPROACH_EAST[1], 217):
            at = route.intersection(LineString([(s, -30), (s, 30)]))
            if at.geom_type != "Point" or at.is_empty:
                raise ValueError(f"Königstraße has no unique centre at station {s:.3f}")
            centreline.append((s, at.y))
        checks = []
        for offset in (-3.5, 0., 3.5):
            lane_points = [(s, t + offset) for s, t in centreline]
            lane = LineString(lane_points)
            missing = lane.difference(union_all([plate, ramps])).length
            if missing > .01:
                raise ValueError(f"An approach loses {missing:.3f}m of surveyed carriageway at offset {offset}")
            heights = [surface_height(s, t) for s, t in lane_points]
            grade = max(abs((z2 - z1) / dist(a, b)) for a, b, z1, z2 in
                        zip(lane_points[:-1], lane_points[1:], heights[:-1], heights[1:], strict=True))
            seams = [abs(height - terrain_surface(*point)) for height, point in
                     [(heights[0], lane_points[0]), (heights[-1], lane_points[-1])]]
            if max(seams) > .005 or grade > .08:
                raise ValueError(f"Bridge mesh at offset {offset} reaches grade {grade * 100:.2f}%, "
                                 f"with end steps {seams}")
            checks.append({"offsetM": offset, "profileLengthM": lane.length, "maxSourceGradePercent": grade * 100,
                           "terrainApproachEndStepsM": seams})
        route_span = sum(part.length for part in geometry_parts(route.intersection(deck), "LineString"))
    return {"name": NAME, "originUtm": [e, n, y0], "visual": visual, "roadway": roadway, "colliders": colliders}, {
        "format": "berlin-wannsee-bridge-survey-candidate-1", "world": "berlinfull", "model": NAME,
        "originUtm": [e, n, y0], "deckFootprintId": DECK, "abutmentIds": ABUTMENTS,
        "streetAxisIds": ROAD_AXIS, "alkisFootprintAreaM2": deck.area, "officialRoadAxisAcrossDeckM": route_span,
        "bdomPlaneNhn": coefficients, "bdomFit": fit_report, "terrainSha256": cells["wrpSha256"],
        "bdomSha256": cells["bdomSha256"], "dgm1Sha256": cells["dgmSha256"], "waterMaskSha256": sha256(water_path),
        "approachAreaDryM2": ramps.area, "approachWaterOverlapM2": ramps.intersection(wet).area,
        "bridgeRoadwayFaces": len(deck_faces), "approachRoadwayFaces": len(approach_faces),
        "approachProof": checks, "pierRowsStationM": [pier_west, pier_east], "assumedGirderOffsetsM": girder_offsets,
        "navigationSoffitNhnM": NAVIGATION_SOFFIT, "navigationStationsM": navigation_stations,
        "navigationWidthM": NAVIGATION_WIDTH, "navigationReferenceWaterNhnM": NAVIGATION_REFERENCE_WATER,
        "approximatedParts": ["six girder offsets and cross-sections", "pier sections and bank offsets",
                              "railing section and spacing", "outer soffit and the exact joint between the two structures",
                              "support shells below dry approach ribbons"],
        "nativeBinarized": False, "runtimeDriveTested": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("survey", "terrain", "water", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--dgm1", type=Path, help="Read the exact local DGM1 archive instead of the captured cells")
    parser.add_argument("--bdom", type=Path, help="Read the exact local bDOM archive instead of the captured cells")
    args = parser.parse_args()
    if args.out.exists():
        parser.error("The bridge candidate output directory must be new")
    if bool(args.dgm1) != bool(args.bdom):
        parser.error("Pass both elevation archives together")
    cells = (capture_elevations(args.survey, args.terrain, args.dgm1, args.bdom) if args.bdom
             else json_file(args.survey / "elevation-cells.json"))
    model, evidence = build(args.survey, args.terrain, args.water, cells)
    args.out.mkdir()
    write_json(args.out / "bridge-geometry.json", model)
    write_json(args.out / "survey-proof.json", evidence)
    print(NAME, len(model["roadway"]["faces"]), "roadway triangles")


if __name__ == "__main__":
    main()
