"""Generate an explicit, traversable ground-floor candidate inside surveyed exterior geometry."""

import math
from struct import pack, unpack

import shapely
from shapely.geometry import Point, Polygon, box
from shapely.geometry.polygon import orient


FLOOR_Y = 0.06
DOOR_WIDTH = 1.35
DOOR_HEIGHT = 2.18
WALL_THICKNESS = 0.24
MIN_ROOM_AREA = 14
FULL_ROOM_AREA = 650
MAX_GRADE = 0.28
ROADWAY_TEXTURE = r"dz\surfaces\data\roadway\concrete_ext.paa"


def polygon_parts(geometry):
    if geometry.is_empty:
        return
    if geometry.geom_type == "Polygon":
        yield geometry
    elif geometry.geom_type in ("MultiPolygon", "GeometryCollection"):
        for part in geometry.geoms:
            yield from polygon_parts(part)


def triangulated(geometry):
    result = []
    for polygon in polygon_parts(geometry):
        for triangle in shapely.constrained_delaunay_triangles(polygon).geoms:
            if triangle.area > 1e-8:
                result.append(tuple(orient(triangle, sign=1.0).exterior.coords)[:-1])
    return result


def surface(color, triangles, height):
    vertices = []
    faces = []
    elevation = height if callable(height) else (lambda _x, _z: height)
    for triangle in triangles:
        points = [(round(x, 4), round(z, 4), round(elevation(x, z), 4)) for x, z in triangle]
        a, b, c = points
        if (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]) <= 1e-8:
            continue
        start = len(vertices)
        vertices.extend(points)
        faces.append((start, start + 1, start + 2))
    return {"color": color, "vertices": vertices, "faces": faces}


def rectangle(center, axis, inward, half_width, near, far):
    cx, cz = center
    ux, uz = axis
    nx, nz = inward
    return Polygon([(cx + ux * along + nx * depth, cz + uz * along + nz * depth)
                    for along, depth in ((-half_width, near), (half_width, near),
                                         (half_width, far), (-half_width, far))])


def near_facade(footprint, approach_blocked, road_distance, *, finer=False):
    outline = footprint.simplify(0.001) if finer else footprint
    ring = list(orient(outline, sign=1.0).exterior.coords)
    margin = DOOR_WIDTH / 2 + 0.24
    candidates = []
    for start, end in zip(ring, ring[1:]):
        dx, dz = end[0] - start[0], end[1] - start[1]
        length = math.hypot(dx, dz)
        if length < (2 * margin if finer else DOOR_WIDTH + 0.65):
            continue
        axis = dx / length, dz / length
        inward = -axis[1], axis[0]
        if finer:
            span = length - 2 * margin
            steps = min(48, max(1, math.ceil(span / 0.65)))
            fractions = ((margin + span * step / steps) / length for step in range(steps + 1))
        else:
            fractions = (0.5, 0.3, 0.7)
        for fraction in fractions:
            clearance = min(fraction, 1 - fraction) * length
            if clearance + (1e-8 if finer else 0) < margin:
                continue
            center = start[0] + fraction * dx, start[1] + fraction * dz
            inside = rectangle(center, axis, inward, DOOR_WIDTH / 2 + 0.02, 0.05, 2.1)
            outside = rectangle(center, axis, inward, DOOR_WIDTH / 2 + 0.02, -1.6, -0.035)
            if not footprint.covers(inside) or footprint.intersection(outside).area > 1e-5 or approach_blocked(outside):
                continue
            score = (road_distance(Point(*center)), -length, abs(0.5 - fraction), center)
            candidates.append((score, center, axis, inward))
    return sorted(candidates)


def entrance_candidates(footprint, approach_blocked, road_distance):
    seen = set()
    for candidate in near_facade(footprint, approach_blocked, road_distance):
        seen.add(candidate[1:])
        yield candidate
    for candidate in near_facade(footprint, approach_blocked, road_distance, finer=True):
        if candidate[1:] not in seen:
            yield candidate


def cut_facade(surfaces, center, axis, inward, bottom, head):
    """Clip only the selected real wall triangles in their own vertical plane."""
    cx, cz = center
    ux, uz = axis
    nx, nz = inward
    portal = box(-DOOR_WIDTH / 2, bottom - 0.035, DOOR_WIDTH / 2, head)
    covering_portal = []
    output = []
    for mesh in surfaces:
        if mesh.get("kind") != "wall":
            output.append(mesh)
            continue
        vertices = list(mesh["vertices"])
        faces = []
        for face in mesh["faces"]:
            source = [vertices[index] for index in face]
            projected = [((x - cx) * ux + (z - cz) * uz, h) for x, z, h in source]
            offsets = [(x - cx) * nx + (z - cz) * nz for x, z, _ in source]
            if max(map(abs, offsets)) > 0.14:
                faces.append(face)
                continue
            triangle = Polygon(projected)
            opening = triangle.intersection(portal)
            if opening.area <= 1e-8:
                faces.append(face)
                continue
            covering_portal.append(opening)
            (x0, y0), (x1, y1), (x2, y2) = projected
            u1, v1, u2, v2 = x1 - x0, y1 - y0, x2 - x0, y2 - y0
            determinant = u1 * v2 - v1 * u2
            for part in triangulated(triangle.difference(portal)):
                if determinant < 0:
                    part = tuple(reversed(part))
                start = len(vertices)
                for x, y in part:
                    a = ((x - x0) * v2 - (y - y0) * u2) / determinant
                    b = (u1 * (y - y0) - v1 * (x - x0)) / determinant
                    d = offsets[0] + a * (offsets[1] - offsets[0]) + b * (offsets[2] - offsets[0])
                    vertices.append((round(cx + x * ux + d * nx, 4), round(cz + x * uz + d * nz, 4), round(y, 4)))
                faces.append((start, start + 1, start + 2))
        output.append({**mesh, "vertices": vertices, "faces": faces})
    if shapely.union_all(covering_portal).area < portal.area * 0.985:
        return None
    return output


def roadway_elevation(floor):
    """Interpolate a containing Roadway face in its serialized float32 coordinates."""
    vertices = [unpack("<3f", pack("<3f", *vertex)) for vertex in floor["vertices"]]
    triangles = [[vertices[index] for index in face] for face in floor["faces"]]
    index = shapely.STRtree([Polygon([point[:2] for point in triangle]) for triangle in triangles])

    def elevation(x, z):
        x, z = unpack("<2f", pack("<2f", x, z))
        heights = []
        for face in index.query(Point(x, z), predicate="covered_by"):
            (ax, az, ay), (bx, bz, by), (cx, cz, cy) = triangles[face]
            determinant = (bx - ax) * (cz - az) - (bz - az) * (cx - ax)
            if not determinant:
                continue
            b = ((x - ax) * (cz - az) - (z - az) * (cx - ax)) / determinant
            c = ((bx - ax) * (z - az) - (bz - az) * (x - ax)) / determinant
            heights.append(ay + b * (by - ay) + c * (cy - ay))
        # A conforming shared edge yields the same height from either face.
        if heights and max(heights) - min(heights) <= 1e-6:
            return min(heights)
        return None

    return elevation


def loot_slots(name, room, center, inward, floor):
    safe = room.buffer(-0.45)
    if safe.is_empty:
        return []
    elevation = roadway_elevation(floor)
    cx, cz = center
    nx, nz = inward
    candidates = [safe.representative_point()]
    west, south, east, north = safe.bounds
    for row in range(math.ceil(south / 3), math.floor(north / 3) + 1):
        for column in range(math.ceil(west / 3), math.floor(east / 3) + 1):
            candidates.append(Point(column * 3, row * 3))
    used = []
    result = []
    for point in candidates:
        distance = (point.x - cx) * nx + (point.y - cz) * nz
        if distance < 1.55 or not safe.covers(point) or any(other.distance(point) < 1.45 for other in used):
            continue
        used.append(point)
        x, z = round(point.x, 4), round(point.y, 4)
        height = elevation(x, z)
        if height is None:
            continue
        result.append({"id": f"{name}_floor_{len(used):04d}",
                       "localXYZ": [x, z, round(height + 0.05, 4)],
                       "usage": "floor"})
    return result


def terrain_grade(a, b, c):
    dx1, dz1, dy1 = (b[i] - a[i] for i in range(3))
    dx2, dz2, dy2 = (c[i] - a[i] for i in range(3))
    area = dx1 * dz2 - dx2 * dz1
    if abs(area) < 1e-8:
        return math.inf
    return math.hypot((dy1 * dz2 - dy2 * dz1) / area, (dx1 * dy2 - dx2 * dy1) / area)


def interior_walls(room, footprint, elevation, ceiling_y):
    """Finish the walls of an authored room inside a large exterior building."""
    mesh = {"kind": "interior_wall", "color": [0.46, 0.42, 0.36, 1], "vertices": [], "faces": []}
    exterior = footprint.boundary.buffer(WALL_THICKNESS + 0.015)
    for boundary in (room.exterior, *room.interiors):
        for line in shapely.get_parts(boundary.difference(exterior)):
            if line.geom_type != "LineString":
                continue
            coords = list(line.coords)
            for a, b in zip(coords, coords[1:]):
                start = len(mesh["vertices"])
                mesh["vertices"].extend((*point, y) for point, y in
                                        ((a, elevation(*a)), (b, elevation(*b)), (b, ceiling_y), (a, ceiling_y)))
                mesh["faces"].extend(((start, start + 1, start + 2), (start, start + 2, start + 3)))
    return mesh


def generate(model, footprint, approach_blocked, road_distance, terrain=None):
    top = model["collisionTop"]
    if footprint.geom_type != "Polygon":
        return None, "disconnected_exterior_requires_individual_building_parts"
    if footprint.area < MIN_ROOM_AREA + 4:
        return None, "footprint_too_small_for_clear_entrance_and_room"
    if top < 2.85:
        return None, "surveyed_facade_too_low_for_a_doorway"
    available = footprint.buffer(-WALL_THICKNESS, join_style=2)
    if available.area < MIN_ROOM_AREA:
        return None, "insufficient_contiguous_indoor_space"
    if terrain is None and model["groundHeightRangeM"] > 0.65:
        return None, "split_level_surveyed_foundation"
    localized = footprint.area > FULL_ROOM_AREA or available.geom_type != "Polygon"
    origin = model.get("originUtm", (0, 0, 0))

    def elevation(x, z):
        if terrain is None:
            return FLOOR_Y
        return max(FLOOR_Y, terrain.height(origin[0] + x, origin[1] + z) - origin[2] + FLOOR_Y)

    failure = "no_clear_approach_with_matching_source_facade"
    for (_, center, axis, inward) in entrance_candidates(footprint, approach_blocked, road_distance):
        cx, cz = center
        nx, nz = inward
        approach = Point(cx + nx * 0.6, cz + nz * 0.6)
        if localized:
            alcove = available.intersection(rectangle(center, axis, inward, 4.5, 0, 7.5))
            room = next((part for part in polygon_parts(alcove) if part.covers(approach)), None)
        else:
            room = available
        if room is None or room.area < MIN_ROOM_AREA:
            failure = "insufficient_contiguous_indoor_space_at_entrance"
            continue

        threshold = elevation(cx, cz)
        width_heights = [elevation(cx + axis[0] * side, cz + axis[1] * side) for side in (-DOOR_WIDTH / 2, 0, DOOR_WIDTH / 2)]
        head = max(width_heights) + DOOR_HEIGHT
        if terrain is not None:
            outside_y = terrain.height(origin[0] + cx - nx * 0.6, origin[1] + cz - nz * 0.6) - origin[2]
            if abs(threshold - outside_y) > 0.28:
                failure = "native_entrance_requires_steps"
                continue
        visual = cut_facade(model["visualSurfaces"], center, axis, inward, min(width_heights), head)
        if visual is None:
            continue
        portal = rectangle(center, axis, inward, DOOR_WIDTH / 2, -0.26, WALL_THICKNESS + 0.65)
        floor_zone = footprint if not localized else room.union(footprint.intersection(portal))
        parts = (floor_zone,) if terrain is None else terrain.floor_parts(floor_zone, origin)
        floor_triangles = [triangle for part in parts for triangle in triangulated(part)]
        if not floor_triangles:
            failure = "no_supported_floor_triangulation"
            continue
        if terrain is not None and any(terrain_grade(*((x, z, elevation(x, z)) for x, z in triangle)) > MAX_GRADE
                                       for triangle in floor_triangles):
            failure = "native_ground_grade_requires_steps"
            continue
        floor = surface([0.33, 0.32, 0.30, 1], floor_triangles, elevation)
        if not floor["faces"]:
            failure = "no_supported_floor_triangulation"
            continue
        ceiling_y = max(vertex[2] for vertex in floor["vertices"]) + 2.58
        if ceiling_y + 0.15 > top:
            failure = "insufficient_ground_to_roof_clearance"
            continue
        walls = footprint.difference(room).difference(portal)
        wall_triangles = triangulated(walls)
        slots = loot_slots(model["name"], room, center, inward, floor)
        if not slots or not wall_triangles:
            continue
        ceiling = triangulated(room)
        # The opening is cut from entrance height to its lintel. Collision above the doorway is retained.
        lintel = triangulated(footprint.difference(room).intersection(portal))
        slab = floor_triangles if terrain is None else []
        components = [*wall_triangles, *lintel, *slab, *ceiling]
        limits = ([(-0.5, top)] * len(wall_triangles)
                  + [(head, top)] * len(lintel)
                  + [(-0.5, FLOOR_Y)] * len(slab)
                  + [(ceiling_y, ceiling_y + 0.15)] * len(ceiling))
        if len(components) > 160:
            failure = "ground_floor_collision_complexity"
            continue
        visual.extend((floor, surface([0.42, 0.40, 0.36, 1], ceiling, ceiling_y)))
        if localized:
            partition = interior_walls(room, footprint, elevation, ceiling_y)
            if partition["faces"]:
                visual.append(partition)
        return {
            "visualSurfaces": visual,
            "collisionComponents": components,
            "collisionLimits": limits,
            "roadway": {"surface": ROADWAY_TEXTURE, **floor},
            "interior": {
                "status": "source_checked_native_validation_pending", "axes": "x_east_y_north_z_up_metres",
                "mode": "entry_room" if localized else "ground_floor",
                "terrainAdapted": terrain is not None,
                "entrance": {"localXYZ": [*center, round(threshold, 4)], "inwardXY": list(inward),
                             "widthM": DOOR_WIDTH, "clearHeightM": DOOR_HEIGHT},
                "clearFloorAreaM2": round(room.area, 3), "lootSlots": slots,
            },
        }, None
    return None, failure
