#!/usr/bin/env python3
"""Stage a survey-bound AVUS overbridge, Hüttenweg underpass and local WRP height patch."""

import argparse
from collections import defaultdict
from dataclasses import dataclass
from math import ceil, dist, floor, hypot
from pathlib import Path
from struct import pack, unpack

import numpy as np
from shapely import STRtree, make_valid, union_all
from shapely.affinity import affine_transform
from shapely.geometry import LineString, Point, Polygon, box, shape
from shapely.ops import linemerge

from prepare_detailnetz import geometry_parts, sha256
from prepare_potsdamer_survey import add_mesh, solid, triangle_height, write_json
from prepare_street_surfaces import FRAME, OFFSET, NativeGround, json_file, triangulated
from surveyed_road_heights import raster_point, sample_dgm

BRIDGE = "bauwerkeflaechen.DEBE06YYA00037JM"
UPPER_AXES = ((299486, 299487, 299404), (299483, 299494, 299402))
LOWER_AXIS = (54407, 7187, 7188)
UPPER_SOURCES = (33398, 44076, 53374, 59416)
LOWER_SOURCES = (32093, 32599, 33348, 33349, 34236, 59332)
LOWER_SIDES = {"cl_gehweg": (433493, 690361, 710803), "ch_radweg": (14375,)}
ABUTMENT_LINES = (92290, 92443, 92454)
UPPER_ENDS = ((-108., -34., 34., 120.), (-66., -32., 32., 84.))
LOWER_ENDS = (-46., -24., 22., 34.)
DECK_DEPTH = .85
GROUND_GAP = .025
MIN_UNDERPASS_GROUND = 51.55
MIN_FACE_AREA = .00008
MIN_FACE_EDGE = .0009


@dataclass(frozen=True)
class LocalFrame:
    east: float
    north: float
    along_east: float
    along_north: float

    def point(self, x, y):
        dx, dy = x - self.east, y - self.north
        return (dx * self.along_east + dy * self.along_north,
                -dx * self.along_north + dy * self.along_east)

    def world(self, s, t):
        return (self.east + s * self.along_east - t * self.along_north,
                self.north + s * self.along_north + t * self.along_east)

    def local(self, geometry):
        x, y = self.point(0., 0.)
        return affine_transform(geometry, [self.along_east, self.along_north,
                                            -self.along_north, self.along_east, x, y])

    def projected(self, geometry):
        return affine_transform(geometry, [self.along_east, -self.along_north,
                                            self.along_north, self.along_east, self.east, self.north])


def get_features(path):
    doc = json_file(path)
    if (doc["crs"]["properties"]["name"] != "urn:ogc:def:crs:EPSG::25833"
            or doc["numberMatched"] != doc["numberReturned"] or doc["numberReturned"] != len(doc["features"])):
        raise ValueError(f"Incomplete local survey: {path}")
    return {f["id"]: shape(f["geometry"]) for f in doc["features"]}


def joined(source, names):
    return union_all([source[name] for name in names])


def axis(features, ids):
    line = linemerge([features[f"c_strassenabschnitte.{i}"] for i in ids])
    if line.geom_type != "LineString":
        raise ValueError("Mapped lane axis is discontinuous")
    return line


def local_frame(center, line):
    s = line.project(center)
    west, east = sorted((line.interpolate(s - 5).coords[0], line.interpolate(s + 5).coords[0]))
    dx, dy = east[0] - west[0], east[1] - west[1]
    norm = hypot(dx, dy)
    return LocalFrame(center.x, center.y, dx / norm, dy / norm)


def collect_grid(center, dgm, bdom):
    points = [(x + .5, y + .5) for x in range(floor(center.x) - 78, ceil(center.x) + 78)
              for y in range(floor(center.y) - 85, ceil(center.y) + 85)]
    cells = [raster_point(point) for point in points]
    tiles = {item[:2] for item in cells}
    if len(tiles) != 1:
        raise ValueError("Hüttenweg sample window is no longer within its official 1 m tile")
    tile = tiles.pop()
    wanted = {cell for _, _, cell in cells}
    ground, roof = sample_dgm(dgm, tile, wanted), sample_dgm(bdom, tile, wanted)
    return [(e, n, ground[k], roof[k]) for (e, n), (_, _, k) in zip(points, cells, strict=True)]


def robust_plane(samples, final_error):
    matrix = np.asarray([[1., s, t] for s, t, _ in samples])
    heights = np.asarray([h for _, _, h in samples])
    valid = np.ones(len(heights), dtype=bool)
    for limit in (.35, .22, final_error):
        coefficients = np.linalg.lstsq(matrix[valid], heights[valid], rcond=None)[0]
        valid = np.abs(matrix @ coefficients - heights) <= limit
        if valid.sum() < 60:
            raise ValueError("The local grade no longer has enough reliable measured samples")
    coefficients = np.linalg.lstsq(matrix[valid], heights[valid], rcond=None)[0]
    residuals = np.abs(matrix[valid] @ coefficients - heights[valid])
    return [float(x) for x in coefficients], {"retained": int(valid.sum()), "rejected": int((~valid).sum()),
                                              "p95AbsoluteResidualM": float(np.quantile(residuals, .95))}


def plane(coefficients, s, t):
    z, ds, dt = coefficients
    return z + ds * s + dt * t


def graded(frame, coefficients, ends, ground, point):
    s, t = frame.point(*point)
    a, b, c, d = ends
    if b <= s <= c:
        return plane(coefficients, s, t)
    edge = a if s < b else d
    f = (s - a) / (b - a) if s < b else (d - s) / (d - c)
    f = min(1., max(0., f))
    mix = f * f * (3. - 2. * f)
    grade = plane(coefficients, s, t) + (1. - mix) * (ground.height(*frame.world(edge, t)) + OFFSET
                                                     - plane(coefficients, edge, t))
    # Keep the seam cells at native height. Fade their upper envelope before the
    # carriageways reach the separately reconstructed bridge and underpass.
    edge_distance = abs(s - edge)
    width = b - a if s < b else d - c
    hold = min(13., width * .45)
    fade = min(1., max(0., (edge_distance - hold) / min(6., width * .4)))
    return grade + (1. - fade) * max(0., ground.height(*point) + OFFSET - grade)


def retained(face):
    return Polygon(face).area >= MIN_FACE_AREA and min(dist(a, b) for a, b in zip(face, [*face[1:], face[0]])) >= MIN_FACE_EDGE


def checked_polygon(geometry):
    if geometry.is_valid:
        return geometry
    repaired = union_all(list(geometry_parts(make_valid(geometry), "Polygon")))
    if abs(repaired.area - geometry.area) > MIN_FACE_AREA:
        raise ValueError("Clipping repair would change the surveyed bridge area")
    return repaired


def sections(frame, polygon, endpoints, ground, *, repair=False):
    if polygon.area < MIN_FACE_AREA:
        return
    a, _, _, d = endpoints
    stations = sorted({a, d, *endpoints, *range(ceil(a), floor(d), 2)})
    local = frame.local(polygon)
    if repair:
        local = checked_polygon(local)
    _, bottom, _, top = local.bounds
    for bl, bh in zip(stations[:-1], stations[1:], strict=True):
        strip = frame.projected(local.intersection(box(bl, bottom - 1., bh, top + 1.)))
        if repair:
            strip = checked_polygon(strip)
        if strip.area < MIN_FACE_AREA:
            continue
        for ground_part in ground.floor_parts(strip, (0, 0, 0)):
            for face in triangulated(ground_part):
                if retained(face):
                    yield face


def stable_triangle(points, indices):
    # The MLOD exporter reads the winding in reverse. Choose a short first
    # edge in that order to keep float32 normals stable on thin triangles.
    reversed_face = indices[::-1]
    rotation = min(range(3), key=lambda i: dist(points[reversed_face[i]], points[reversed_face[(i + 1) % 3]]))
    return (reversed_face[rotation:] + reversed_face[:rotation])[::-1]


def native_solid(xy, upper, lower):
    prism = solid(xy, upper, lower)
    prism["faces"] = [stable_triangle(prism["vertices"], face) if len(face) == 3 else face[1:] + face[:1]
                      for face in prism["faces"]]
    return prism


class RoadModel:
    def __init__(self, name, origin):
        self.name = name
        self.origin = origin
        self.visual = {"vertices": [], "faces": [], "material": []}
        self.roadway = {"vertices": [], "faces": []}
        self.colliders = []
        self.surface = []
        self.depth = []

    def local(self, vertices):
        return [[round(value - middle, 6) for value, middle in zip(vertex, self.origin, strict=True)]
                for vertex in vertices]

    def add_slab(self, face, grade, thickness, material, *, collision):
        # Generate the prism in site-local coordinates so area checks avoid UTM cancellation.
        points = self.local([(*p, grade(p)) for p in face])
        xy = [point[:2] for point in points]
        upper = lambda *p: triangle_height(xy, [vert[2] for vert in points], *p)
        bottom = lambda *p: upper(*p) - thickness
        add_mesh(self.roadway, points, [stable_triangle(points, [0, 1, 2])])
        body = native_solid(xy, upper, bottom)
        add_mesh(self.visual, body["vertices"], body["faces"], material)
        if collision:
            self.colliders.append(native_solid(xy, lambda *p: upper(*p) - .045, bottom))
        self.surface.append([(*p, xyz[2] + self.origin[2]) for p, xyz in zip(face, points, strict=True)])
        self.depth.append(thickness)

    def add_planar_collision(self, face, grade, thickness):
        points = self.local([(*p, grade(p)) for p in face])
        xy = [point[:2] for point in points]
        top = lambda *p: triangle_height(xy, [vert[2] for vert in points], *p)
        self.colliders.append(native_solid(xy, lambda *p: top(*p) - .045, lambda *p: top(*p) - thickness))

    def add_wall(self, face, upper, lower):
        local = self.local([(*p, 0.) for p in face])
        xy = [point[:2] for point in local]
        heights = lambda projection: [projection(point) - self.origin[2] for point in face]
        roof, base = heights(upper), heights(lower)
        wall = native_solid(xy, lambda *p: triangle_height(xy, roof, *p), lambda *p: triangle_height(xy, base, *p))
        add_mesh(self.visual, wall["vertices"], wall["faces"], "stone")
        self.colliders.append(wall)

    def data(self):
        return {"name": self.name, "originUtm": self.origin, "visual": self.visual,
                "roadway": self.roadway, "colliders": self.colliders}


def build_surface(model, frame, area, ends, ground, grade, thickness, material, *, repair=False):
    _, a, b, _ = ends
    central = area.intersection(frame.projected(box(a, -40., b, 40.)))
    for face in sections(frame, area.difference(central), ends, ground, repair=repair):
        model.add_slab(face, grade, thickness, material, collision=True)
    for face in sections(frame, central, ends, ground, repair=repair):
        model.add_slab(face, grade, thickness, material, collision=False)
    # Exact same plane at the same grade. Collision does not require the
    # smaller triangular cells used by Roadway for the terrain-boundary checks.
    for face in triangulated(central):
        if retained(face):
            model.add_planar_collision(face, grade, thickness)


def barycentric(point, ground):
    e, n = ((p - frame) / ground.step for p, frame in zip(point, FRAME[:2], strict=True))
    # Snap to the known clipping-grid line before selecting the adjacent cell.
    e = round(e) if abs(e - round(e)) < 1e-8 else e
    n = round(n) if abs(n - round(n)) < 1e-8 else n
    x, y = floor(e), floor(n)
    a, b = e - x, n - y
    if a + b <= 1:
        return [((x, y), 1. - a - b), ((x + 1, y), a), ((x, y + 1), b)]
    return [((x + 1, y + 1), a + b - 1.), ((x + 1, y), 1. - b), ((x, y + 1), 1. - a)]


def terrain_cut(surfaces, ground, *, minimum_elevation=MIN_UNDERPASS_GROUND, maximum_cut=6.):
    constraints = {}
    for model in surfaces:
        for face in model.surface:
            for e, n, top in face:
                point = e, n
                constraints[point] = min(constraints.get(point, float("inf")), top - GROUND_GAP)
    constraints = [(point, [(key, w) for key, w in barycentric(point, ground) if w > 1e-8], cut)
                   for point, cut in sorted(constraints.items())]
    original = {key: ground._vertex(*key) for _, weights, _ in constraints for key, _ in weights}
    floor_by_key = {key: min(value, minimum_elevation + .00010) for key, value in original.items()}
    current = original.copy()
    affected = defaultdict(list)
    for _, weights, ceiling in constraints:
        violation = sum(current[key] * weight for key, weight in weights) - ceiling
        while violation > 1e-8:
            available = [(key, weight) for key, weight in weights if current[key] > floor_by_key[key] + 1e-10]
            if not available:
                raise ValueError("The 12 m terrain grid needs a lower cut than the measured road supports")
            divisor = sum(weight * weight for _, weight in available)
            for key, weight in available:
                current[key] = max(floor_by_key[key], current[key] - violation * weight / divisor)
            violation = sum(current[key] * weight for key, weight in weights) - ceiling
        for key, _ in weights:
            affected[key].append((weights, ceiling))
    # Restore a vertex as far as the other exact triangle constraints allow.
    for key in sorted(current):
        if current[key] >= original[key]:
            continue
        limit = min((z - sum(w * current[k] for k, w in row)) / dict(row)[key] for row, z in affected[key])
        current[key] = min(original[key], current[key] + max(0., limit))
    altered = {key: unpack("<f", pack("<f", value - .00005))[0] for key, value in current.items()
               if original[key] - value > .00001}
    if not altered or max(original[key] - value for key, value in altered.items()) > maximum_cut:
        raise ValueError("The grade-separated crossing needs an unexpectedly deep terrain change")
    worst = max(sum(altered.get(key, original[key]) * weight for key, weight in weights) - ceiling
                for _, weights, ceiling in constraints)
    if worst > .00002:
        raise ValueError(f"The native cut still penetrates a roadway face by {worst:.6f} m")
    return altered, {"format": "berlin-editable-wrp-local-height-patch-1", "world": "berlinfull",
                     "heightGridStepM": ground.step, "constraintPositions": len(constraints),
                     "minTerrainClearanceM": GROUND_GAP - worst,
                     "minimumPermittedCutElevationMnhn": minimum_elevation,
                     "changedVertices": [{"column": col, "rowFromSouth": row,
                                          "utm": [FRAME[0] + col * ground.step, FRAME[1] + row * ground.step],
                                          "oldMnhn": original[col, row], "newMnhn": value,
                                          "byteOffset": 24 + 4 * (row * ground.grid + col)}
                                         for (col, row), value in sorted(altered.items())]}


def mesh_height(model):
    triangles = [Polygon([row[:2] for row in face]) for face in model.surface]
    tree = STRtree(triangles)

    def height(point):
        p = Point(point)
        hits = tree.query(p.buffer(.00001), predicate="intersects")
        if len(hits) == 0:
            raise ValueError(f"{model.name}: uncovered path position {point}")
        i = min(hits, key=lambda x: triangles[x].distance(p))
        return triangle_height([row[:2] for row in model.surface[i]], [row[2] for row in model.surface[i]], *point)

    return height


def profiles(frame, route, ends, offsets, model, original, ground):
    profile = frame.local(route)
    a, _, _, d = ends
    height = mesh_height(model)
    report = []
    for offset in offsets:
        points = []
        for s in np.linspace(a, d, 1 + ceil((d - a) * 2.)):
            p = profile.intersection(LineString([(s, -40.), (s, 40.)]))
            if p.geom_type != "Point" or p.is_empty:
                raise ValueError(f"The street axis is ambiguous at {s:.2f} m")
            points.append(frame.world(s, p.y + offset))
        y = [height(p) for p in points]
        slopes = [abs(h2 - h1) / hypot(p2[0] - p1[0], p2[1] - p1[1]) for p1, p2, h1, h2 in
                  zip(points[:-1], points[1:], y[:-1], y[1:], strict=True)]
        endpoints = ((points[0], y[0]), (points[-1], y[-1]))
        seams = [abs(z - original.height(*p) - OFFSET) for p, z in endpoints]
        ground_seams = [abs(z - ground.height(*p) - OFFSET) for p, z in endpoints]
        peak = int(np.argmax(slopes))
        report.append({"offsetM": offset, "samples": len(y), "maxGradePercent": slopes[peak] * 100.,
                       "maximumGradeStationM": frame.point(*points[peak])[0], "seamStepM": seams,
                       "remeshedGroundStepM": ground_seams})
    return report


def crossing_clearance(upper, lower, *, minimum_required=4.50, deck_depth=DECK_DEPTH):
    low_faces = [Polygon([row[:2] for row in face]) for face in lower.surface]
    spatial = STRtree(low_faces)
    minimum, area, count = float("inf"), 0., 0
    at = None
    for xyz, depth in zip(upper.surface, upper.depth, strict=True):
        xy = [row[:2] for row in xyz]
        shape3 = Polygon(xy)
        for i in spatial.query(shape3, predicate="intersects"):
            low = lower.surface[i]
            underside = shape3.intersection(low_faces[i])
            for part in geometry_parts(underside, "Polygon"):
                area += part.area
                for e, n in part.exterior.coords[:-1]:
                    a = triangle_height(xy, [row[2] for row in xyz], e, n) - depth
                    b = triangle_height([row[:2] for row in low], [row[2] for row in low], e, n)
                    count += 1
                    if a - b < minimum:
                        minimum, at = a - b, [e, n]
    if count < 50 or minimum < minimum_required:
        raise ValueError(f"Crossing clearance fell to {minimum:.3f} m at {at}")
    return {"overlappingGroundPlanM2": area, "intersectionVerticesVerified": count,
            "minimumModelClearanceM": minimum, "minimumAtUtm": at, "assumedStructuralDepthM": deck_depth,
            "maximumDepthAtModelDesignClearanceM": minimum + deck_depth - minimum_required,
            "measuredRealSoffitAvailable": False}


def build(survey, sections_file, structure_file, wrp, dgm, bdom):
    axes = get_features(sections_file)
    upper_routes = [axis(axes, ids) for ids in UPPER_AXES]
    lower_route = axis(axes, LOWER_AXIS)
    deck = get_features(structure_file)[BRIDGE]
    if not deck.is_valid or abs(deck.area - 530.848503) > .005:
        raise ValueError("Hüttenweg deck footprint differs from the official survey")
    center = deck.centroid
    up, low = local_frame(center, upper_routes[0]), local_frame(center, lower_route)
    road = get_features(survey / "cm_fahrbahn.json")
    upper_tarmac = joined(road, (f"cm_fahrbahn.{i}" for i in UPPER_SOURCES))
    lower_tarmac = joined(road, (f"cm_fahrbahn.{i}" for i in LOWER_SOURCES))
    lower_other = union_all([joined(get_features(survey / (name + ".json")), (f"{name}.{i}" for i in ids))
                             for name, ids in LOWER_SIDES.items()])
    surveyed = collect_grid(center, dgm, bdom)
    controls = []
    elevated = RoadModel("berlin_avus_huettenweg_bridge", [center.x, center.y, 58.])
    below = RoadModel("berlin_avus_huettenweg_below", [center.x, center.y, 52.])

    with NativeGround(wrp, FRAME) as ground:
        def restrict(frame, polygon, ends, side):
            a, _, _, d = ends
            return polygon.intersection(frame.projected(box(a, side[0], d, side[1])))

        for number, (ends, ids) in enumerate(zip(UPPER_ENDS, UPPER_AXES, strict=True)):
            limits = (-22., 0.) if number == 0 else (0., 22.)
            halves = deck.intersection(up.projected(box(-25., limits[0], 25., limits[1])))
            footprint = restrict(up, upper_tarmac.union(halves), ends, limits)
            dry = halves.union(restrict(up, upper_tarmac, (-34., -32., 32., 34.), limits)).buffer(-1.3)
            sample = [(*up.point(e, n), dom) for e, n, _, dom in surveyed if dom is not None and 57.65 < dom < 58.30
                      and dry.contains(Point(e, n)) and abs(up.point(e, n)[1]) > 1.8]
            coefficients, quality = robust_plane(sample, .14)
            grade = lambda p: graded(up, coefficients, ends, ground, p)

            for area, thickness, material in ((halves, DECK_DEPTH, "deck"), (footprint.difference(deck), .34, "deck")):
                build_surface(elevated, up, area, ends, ground, grade, thickness, material)
            controls.append({"axisIds": ids, "gradePlaneMnhn": coefficients, "fit": quality, "endpointStationsM": ends,
                             "deckAreaM2": halves.area})

        lower_lanes = restrict(low, lower_tarmac, LOWER_ENDS, (-10.0, 10.0))
        wall_source = get_features(survey / "bauwerkelinien.json")
        wall_lines = joined(wall_source, (f"bauwerkelinien.{i}" for i in ABUTMENT_LINES))
        footprint = wall_lines.buffer(.32, cap_style="flat").intersection(deck).difference(lower_lanes.buffer(.08))
        walking = lower_other.difference(lower_lanes)
        lower_walking = restrict(low, walking.difference(footprint.buffer(.08)), LOWER_ENDS, (-10.5, 10.5))
        dry = lower_lanes.buffer(-.85)
        lower_samples = [(*low.point(e, n), dgm) for e, n, dgm, _ in surveyed if dgm is not None and 51.85 < dgm < 52.67
                         and dry.contains(Point(e, n)) and abs(low.point(e, n)[1]) < 3.35]
        coefficients, quality = robust_plane(lower_samples, .13)
        grade = lambda p: graded(low, coefficients, LOWER_ENDS, ground, p)
        for area, material in ((lower_lanes, "deck"), (lower_walking, "stone")):
            build_surface(below, low, area, LOWER_ENDS, ground, grade, .18, material)

        lower_access = lower_lanes.union(lower_walking)
        if footprint.area < 1. or footprint.intersection(lower_access).area > 1e-8:
            raise ValueError("Mapped structural walls no longer bound an open road and footway")
        for half, record in zip(((-25., 0.), (0., 25.)), controls, strict=True):
            area = footprint.intersection(up.projected(box(-25., half[0], 25., half[1])))
            for face in triangulated(area):
                if retained(face):
                    elevated.add_wall(face, lambda p: plane(record["gradePlaneMnhn"], *up.point(*p)) - DECK_DEPTH + .07,
                                      lambda p: plane(coefficients, *low.point(*p)) - .50)

        patch, patch_proof = terrain_cut((elevated, below), ground)
        patch_proof["baseWrpSha256"] = sha256(wrp)

        class CutGround(NativeGround):
            def _vertex(self, column, row):
                replacement = patch.get((column, row))
                return super()._vertex(column, row) if replacement is None else replacement

        with CutGround(wrp, FRAME) as patched:
            for record, route, ends in zip(controls, upper_routes, UPPER_ENDS, strict=True):
                record["profiles"] = profiles(up, route, ends, (-2.0, 0., 2.0), elevated, ground, patched)
            controls.append({"axisIds": LOWER_AXIS, "gradePlaneMnhn": coefficients, "fit": quality,
                             "endpointStationsM": LOWER_ENDS,
                             "lowerCarriagewayAreaM2": lower_lanes.area, "lowerWalkingAreaM2": lower_walking.area,
                             "profiles": profiles(low, lower_route, LOWER_ENDS, (-2.0, 0., 2.0), below, ground, patched)})
            if max(row["maxGradePercent"] for record in controls for row in record["profiles"]) > 8.:
                raise ValueError(f"A proposed wheel path still exceeds 8% longitudinal grade: {controls}")
            if max(max(row["seamStepM"]) for record in controls for row in record["profiles"]) > .006:
                raise ValueError(f"A proposed wheel path has more than 6mm at an endpoint: {controls}")
            if max(max(row["remeshedGroundStepM"]) for record in controls for row in record["profiles"]) > .04:
                raise ValueError(f"The terrain cut alters the neighboring grounded road height by over 4cm: {controls}")

    report = {"format": "berlin-huettenweg-survey-candidate-1", "world": "berlinfull", "deckFootprintId": BRIDGE,
              "deckAreaM2": deck.area, "gradeEvidence": controls, "clearance": crossing_clearance(elevated, below),
              "abutments": {"surveyLineIds": ABUTMENT_LINES, "assumedThicknessM": .32,
                            "footprintM2": footprint.area, "lowerRoadOrFootwayOverlapM2": footprint.intersection(lower_access).area},
              "sourceRastersSha256": {"dgm1": sha256(dgm), "bdom": sha256(bdom)},
              "terrainPatch": patch_proof, "authoringLevelCounts": [len(elevated.surface), len(below.surface)],
              "collisionComponentCounts": [len(elevated.colliders), len(below.colliders)],
              "sourceGeometryOnly": True, "nativeDriveTested": False}
    return elevated.data(), below.data(), report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("survey", "detailnetz", "structures", "terrain", "dgm1", "bdom", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        parser.error("The candidate output directory must be new")
    upper, lower, proof = build(args.survey, args.detailnetz, args.structures, args.terrain, args.dgm1, args.bdom)
    args.out.mkdir()
    write_json(args.out / "upper-bridge-geometry.json", upper)
    write_json(args.out / "lower-underpass-geometry.json", lower)
    write_json(args.out / "terrain-height-patch.json", proof["terrainPatch"])
    write_json(args.out / "survey-proof.json", proof)
    print(upper["name"], lower["name"], len(proof["terrainPatch"]["changedVertices"]), "WRP vertex adjustments")


if __name__ == "__main__":
    main()
