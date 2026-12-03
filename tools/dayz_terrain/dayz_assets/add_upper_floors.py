#!/usr/bin/env python3
"""Fit an opt-in second storey inside a verified surveyed Berlin building tile."""

import argparse
from copy import deepcopy
import json
import math
from pathlib import Path

import shapely
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.polygon import orient

from city_batch import sha256, write_json
from city_interiors import MAX_GRADE, polygon_parts, rectangle, surface, triangulated


HALF_WIDTH = 0.72
LANDING = 1.5
CLEAR_HEIGHT = 2.26
STAIR_RISE = 0.145
SLAB = 0.15
EPSILON_AREA = 0.0001
MAX_COMPONENTS = 160
MAX_SELECTED = 24


class Ineligible(ValueError):
    """A selected surveyed building cannot safely fit this floor layout."""


def translated(center, direction, distance):
    return tuple(value + offset * distance for value, offset in zip(center, direction, strict=True))


def xy_faces(mesh, height):
    return [Polygon([mesh["vertices"][index][:2] for index in face])
            for face in mesh["faces"]
            if all(abs(mesh["vertices"][index][2] - height) < 0.00015 for index in face)]


def roof_headroom(model, room, minimum_height):
    """Test the projected surveyed roof, including every lower overlapping triangle."""
    high = []
    for mesh in model["visualSurfaces"]:
        if mesh.get("kind") != "roof":
            continue
        for face in mesh["faces"]:
            vertices = [mesh["vertices"][index] for index in face]
            cover = Polygon([vertex[:2] for vertex in vertices])
            if cover.area <= EPSILON_AREA:
                continue
            minimum = min(vertex[2] for vertex in vertices)
            maximum = max(vertex[2] for vertex in vertices)
            if minimum < minimum_height < maximum:
                clipped = []
                for a, b in zip(vertices, (*vertices[1:], vertices[0]), strict=True):
                    if a[2] < minimum_height:
                        clipped.append(a[:2])
                    if (a[2] < minimum_height) != (b[2] < minimum_height):
                        fraction = (minimum_height - a[2]) / (b[2] - a[2])
                        clipped.append(tuple(a[i] + fraction * (b[i] - a[i]) for i in range(2)))
                if room.intersection(Polygon(clipped)).area > EPSILON_AREA:
                    return False
            elif maximum <= minimum_height and minimum < minimum_height:
                if room.intersection(cover).area > EPSILON_AREA:
                    return False
                continue
            high.append(cover)
    return bool(high) and room.difference(shapely.union_all(high)).area <= EPSILON_AREA


class GroundPlane:
    def __init__(self, floor, room):
        triangles = [[floor["vertices"][index] for index in face] for face in floor["faces"]]
        self.polygons = [Polygon([point[:2] for point in triangle]) for triangle in triangles]
        self.planes = [self.height_plane(triangle) for triangle in triangles]
        if room.difference(shapely.union_all(self.polygons)).area > EPSILON_AREA:
            raise Ineligible("lower_native_floor_does_not_cover_room")
        self.index = shapely.STRtree(self.polygons)
        self.minimum = min(point[2] for point in floor["vertices"])

    @staticmethod
    def height_plane(triangle):
        (ax, ay, ah), (bx, by, bh), (cx, cy, ch) = triangle
        ox, oy, oh = bx - ax, by - ay, bh - ah
        px, py, ph = cx - ax, cy - ay, ch - ah
        determinant = ox * py - oy * px
        if determinant <= 1e-8:
            raise Ineligible("invalid_lower_native_floor_face")
        gx, gy = (oh * py - ph * oy) / determinant, (ph * ox - oh * px) / determinant
        return gx, gy, ah - gx * ax - gy * ay

    def overlap_vertices(self, area):
        for index in self.index.query(area, predicate="intersects"):
            gx, gy, bias = self.planes[index]
            for overlap in polygon_parts(area.intersection(self.polygons[index])):
                for x, y in overlap.exterior.coords:
                    yield x, y, gx * x + gy * y + bias

    def stair_base(self, start, lateral, direction, run, upper, hole):
        landing = rectangle(start, lateral, direction, HALF_WIDTH, -LANDING, 0)
        heights = [height for _, _, height in self.overlap_vertices(landing)]
        if not heights or max(heights) - min(heights) > 0.1:
            return None
        base = round(max(heights), 4)
        for x, y, height in self.overlap_vertices(hole):
            fraction = ((x - start[0]) * direction[0] + (y - start[1]) * direction[1]) / run
            if height > base + (upper - base) * fraction + 0.004:
                return None
        return base


def find_stair(room, entrance, run, floor, upper):
    west, south, east, north = room.bounds
    inward = tuple(entrance["inwardXY"])
    inside = translated(entrance["localXYZ"][:2], inward, 1.0)
    other = -inward[1], inward[0]
    directions = (inward, other, (-other[0], -other[1]), (-inward[0], -inward[1]))
    width, length = east - west, north - south
    if not room.buffer(-0.02).covers(Point(inside)) or max(width, length) > 50 or width * length > 1600:
        raise Ineligible("floor_plan_outside_bounded_layout")
    best = None
    shapely.prepare(room)
    for x in range(math.ceil(west), math.floor(east) + 1):
        for y in range(math.ceil(south), math.floor(north) + 1):
            start = (x, y)
            for order, direction in enumerate(directions):
                lateral = -direction[1], direction[0]
                stair = rectangle(start, lateral, direction, HALF_WIDTH + 0.13, -LANDING, run + LANDING)
                if not room.covers(stair):
                    continue
                hole = rectangle(start, lateral, direction, HALF_WIDTH, 0, run)
                bottom = translated(start, direction, -LANDING * 0.55)
                if math.dist(inside, bottom) <= 0.02:
                    approach = Point(inside).buffer(0.55)
                else:
                    approach = LineString((inside, bottom)).buffer(0.55, cap_style="flat")
                if not room.covers(approach) or approach.intersection(hole).area > EPSILON_AREA:
                    continue
                score = math.dist(inside, bottom), order, start
                if best is None or score < best[:3]:
                    base = floor.stair_base(start, lateral, direction, run, upper, hole)
                    if base is not None:
                        best = (*score, direction, lateral, hole, approach, base)
    if best is None:
        raise Ineligible("no_clear_stair_and_two_landings_from_entrance")
    return best[2:]


def convex_parts(geometry):
    return [list(triangle) for triangle in triangulated(geometry)]


def read_lower_floor(model):
    interior = model["interior"]
    if (model.get("footprintBasis") != "citygml_ground_surface" or interior.get("mode") != "ground_floor"
            or not interior.get("terrainAdapted") or interior.get("upperFloors")):
        raise Ineligible("needs_surveyed_terrain_adjusted_full_ground_floor")
    ground = model["roadway"]
    ceiling_y = round(max(point[2] for point in ground["vertices"]) + 2.58, 4)
    keeper = []
    openings = []
    for outline, (low, high) in zip(model["collisionComponents"], model["collisionLimits"], strict=True):
        if math.isclose(low, ceiling_y, abs_tol=0.00015) and math.isclose(high, ceiling_y + SLAB, abs_tol=0.00015):
            openings.append(Polygon(outline))
        else:
            keeper.append((outline, (low, high)))
    room = shapely.union_all(openings)
    if room.geom_type != "Polygon" or not room.is_valid or room.is_empty:
        raise Ineligible("missing_verified_lower_ceiling")
    visuals = []
    cut_ceiling = 0
    for mesh in model["visualSurfaces"]:
        candidate = xy_faces(mesh, ceiling_y) if not mesh.get("kind") else ()
        if candidate and len(candidate) == len(mesh["faces"]) and shapely.union_all(candidate).symmetric_difference(room).area < EPSILON_AREA:
            cut_ceiling += 1
        else:
            visuals.append(mesh)
    if cut_ceiling != 1:
        raise Ineligible("could_not_identify_exact_interior_ceiling")
    return GroundPlane(ground, room), ceiling_y, room, keeper, visuals


def block_mesh(parts, color, kind):
    result = {"vertices": [], "faces": [], "color": color, "kind": kind}
    for outline, (bottom, top) in parts:
        offset = len(result["vertices"])
        count = len(outline)
        lower = list(range(offset, offset + count))
        upper = [index + count for index in lower]
        result["vertices"].extend((*point, y) for y in (bottom, top) for point in outline)
        for i in range(1, count - 1):
            result["faces"].extend(((lower[0], lower[i + 1], lower[i]), (upper[0], upper[i], upper[i + 1])))
        for i in range(count):
            j = (i + 1) % count
            result["faces"].extend(((lower[i], lower[j], upper[j]), (lower[i], upper[j], upper[i])))
    return result


def floor_with_stairs(model):
    floor, ceiling, room, collision, visuals = read_lower_floor(model)
    upper = round(ceiling + SLAB, 4)
    if not roof_headroom(model, room, upper + CLEAR_HEIGHT + 0.08):
        raise Ineligible("insufficient_surveyed_roof_headroom")
    # A continuous Roadway matches the traversable envelope above the visual steps.
    run = math.ceil((upper - floor.minimum) / (MAX_GRADE - 0.01) * 10_000) / 10_000
    start, direction, lateral, hole, approach, ground = find_stair(
        room, model["interior"]["entrance"], run, floor, upper,
    )
    rise = upper - ground
    steps = math.ceil(rise / STAIR_RISE)
    upper_floor = room.difference(hole)
    top_landing = rectangle(start, lateral, direction, HALF_WIDTH, run, run + LANDING)
    if upper_floor.geom_type != "Polygon" or not upper_floor.covers(top_landing):
        raise Ineligible("incomplete_upper_landing")
    loot_area = upper_floor.buffer(-0.5).difference(hole.buffer(1.05))
    stair_clearance = hole.buffer(0.55)
    ground_loot = [slot for slot in model["interior"]["lootSlots"]
                   if not stair_clearance.covers(Point(slot["localXYZ"][:2]))
                   and not approach.covers(Point(slot["localXYZ"][:2]))]
    if loot_area.is_empty or not ground_loot:
        raise Ineligible("no_clear_loot_location_on_each_floor")
    landing = translated(start, direction, run + LANDING * 0.75)
    west, south, east, north = loot_area.bounds
    candidates = [region.representative_point() for region in shapely.get_parts(loot_area) if region.area > EPSILON_AREA]
    candidates.extend(Point(x, y) for x in range(math.ceil(west), math.floor(east) + 1, 2)
                      for y in range(math.ceil(south), math.floor(north) + 1, 2))
    top = Point(translated(start, direction, run))
    loot = []
    shapely.prepare(loot_area)
    for point in sorted(candidates, key=lambda point: (point.distance(top), point.x, point.y)):
        if not loot_area.covers(point) or point.distance(top) < 1.55:
            continue
        direct = LineString((landing, (point.x, point.y))).buffer(0.47, cap_style="flat")
        if (upper_floor.covers(direct) and direct.distance(hole) > 0.13
                and all(point.distance(previous) > 1.45 for previous in loot)):
            loot.append(point)
            if len(loot) == 4:
                break
    if not loot:
        raise Ineligible("upper_loot_unreachable_from_landing")

    upper_parts = convex_parts(upper_floor)
    ceiling_parts = convex_parts(room)
    floor_slab = [(outline, (ceiling, upper)) for outline in upper_parts]
    top_slab = [(outline, (upper + CLEAR_HEIGHT, upper + CLEAR_HEIGHT + 0.08)) for outline in ceiling_parts]
    treads = []
    for i in range(steps):
        a = run * i / steps
        b = run * (i + 1) / steps
        top = round(ground + rise * i / steps, 4)
        treads.append((rectangle(start, lateral, direction, HALF_WIDTH, a, b), (floor.minimum - 0.02, top)))
    guards = [(rectangle(translated(start, lateral, side * (HALF_WIDTH + 0.055)),
                         lateral, direction, 0.055, 0, run), (upper, upper + 1.05)) for side in (-1, 1)]
    guards.append((rectangle(start, lateral, direction, HALF_WIDTH + 0.11, -0.11, 0), (upper, upper + 1.05)))
    stair_solids = [(list(orient(polygon, sign=1.0).exterior.coords)[:-1], heights)
                    for polygon, heights in (*treads, *guards)]
    new_collision = [*collision, *floor_slab, *top_slab, *stair_solids]
    if len(new_collision) > MAX_COMPONENTS:
        raise Ineligible("two_floor_collision_component_limit")

    def grade(x, y):
        distance = (x - start[0]) * direction[0] + (y - start[1]) * direction[1]
        return ground + rise * min(max(distance / run, 0), 1)

    roadway = deepcopy(model["roadway"])
    for mesh in (surface(roadway["color"], upper_parts, upper), surface(roadway["color"], triangulated(hole), grade)):
        offset = len(roadway["vertices"])
        roadway["vertices"].extend(mesh["vertices"])
        roadway["faces"].extend(tuple(offset + index for index in face) for face in mesh["faces"])
    visuals.extend((block_mesh(floor_slab + top_slab, [0.42, 0.40, 0.36, 1], "upper_floor_slab"),
                    block_mesh(stair_solids, [0.46, 0.42, 0.36, 1], "upper_floor_stairs")))
    x, y, z = model["dayzXYZ"]
    slots = [{"id": f"{model['name']}_up_{index:04d}", "usage": "upper_floor",
              "localXYZ": [round(point.x, 4), round(point.y, 4), round(upper + 0.05, 4)],
              "dayzXYZ": [round(x + point.x, 4), round(y + upper + 0.05, 4), round(z + point.y, 4)]}
             for index, point in enumerate(loot, 1)]
    evidence = {"heightM": upper, "minimumHeadroomM": CLEAR_HEIGHT,
                "stairStartLocal": [*start, ground], "stairDirection": direction, "stairRunM": run,
                "stairGrade": round(rise / run, 6), "risePerStepM": round(rise / steps, 6),
                "stairWidthM": HALF_WIDTH * 2, "stepCount": steps, "landingLengthM": LANDING,
                "upperLootCandidates": len(slots), "status": "source_checked_native_validation_pending"}
    return {**model, "visualSurfaces": visuals, "roadway": roadway,
            "collisionComponents": [outline for outline, _ in new_collision],
            "collisionLimits": [heights for _, heights in new_collision],
            "interior": {**model["interior"], "lootSlots": ground_loot + slots, "upperFloors": [evidence]}}


def read_json(path):
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def selected_tile(tile, selection, out):
    if (not isinstance(selection, list) or not 1 <= len(selection) <= MAX_SELECTED
            or not all(isinstance(item, str) and item for item in selection) or len(set(selection)) != len(selection)):
        raise ValueError(f"Expected one to {MAX_SELECTED} unique surveyed building IDs")
    state = read_json(tile / "tile-state.json")
    hashes = {name: sha256(tile / name) for name in ("geometry.json", "placements.json")}
    if any(state["sha256"].get(name) != value for name, value in hashes.items()):
        raise ValueError(f"{tile}: geometry or placements changed since the verified tile export")
    geometry = read_json(tile / "geometry.json")
    placements = read_json(tile / "placements.json")
    by_id = {model["cityGmlId"]: model for model in geometry["buildings"]}
    destinations = {record["id"]: record for record in placements["buildings"]}
    if (len(by_id) != len(geometry["buildings"]) or len(destinations) != len(placements["buildings"])
            or by_id.keys() != destinations.keys() or not set(selection) <= by_id.keys()):
        raise ValueError(f"{tile}: geometry, placements and selected official IDs must match")
    report = {}
    for identifier in sorted(selection):
        model = by_id[identifier]
        destination = destinations[identifier]
        if destination["model"] != model["nativeModelPath"] or destination["dayzXYZ"] != model["dayzXYZ"]:
            raise ValueError(f"{identifier}: geometry and placement identity differ")
        try:
            updated = floor_with_stairs(model)
        except Ineligible as error:
            report[identifier] = {"status": "ineligible", "reason": str(error)}
            continue
        by_id[identifier] = updated
        destination["interior"] = updated["interior"]
        report[identifier] = updated["interior"]["upperFloors"][0]
    geometry["buildings"] = list(by_id.values())
    out.mkdir()
    write_json(out / "geometry.json", geometry)
    write_json(out / "placements.json", placements)
    write_json(out / "upper-floor-review.json", {
        "format": "berlin-upper-floor-candidates-1", "sourceHashes": hashes,
        "generatorSha256": sha256(Path(__file__)), "selected": report,
        "outputHashes": {name: sha256(out / name) for name in hashes},
    })
    return sum(entry["status"] != "ineligible" for entry in report.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tile", required=True, type=Path)
    parser.add_argument("--selection", required=True, type=Path, help="JSON array of official building IDs")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    accepted = selected_tile(args.tile, read_json(args.selection), args.out)
    print(f"{accepted} source-checked upper floors awaiting native validation")
    if not accepted:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
