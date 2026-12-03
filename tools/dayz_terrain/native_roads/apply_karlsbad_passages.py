#!/usr/bin/env python3
"""Apply the measured Am Karlsbad central carriageway openings to an isolated city source."""

import argparse
import hashlib
import json
from math import hypot
from pathlib import Path

from shapely import constrained_delaunay_triangles, get_parts, orient_polygons, union_all
from shapely.affinity import affine_transform, translate
from shapely.geometry import LineString, Point, Polygon, box, shape

AREA_MIN = 0.00001
POINT_EPS = 0.00001
TARGETS = {"DEBE01YYK0002ThR", "DEBE01YYK0003Rvu"}
PROOF = Path(__file__).with_name("proofs") / "potsdamer-am-karlsbad-passages.json"


def canonical_hash(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def outlines(geometry):
    for polygon in get_parts(geometry):
        if polygon.geom_type != "Polygon" or polygon.area < AREA_MIN:
            continue
        for triangle in get_parts(orient_polygons(constrained_delaunay_triangles(polygon))):
            if triangle.area >= AREA_MIN:
                yield [list(point) for point in list(triangle.exterior.coords)[:-1]]


def cut_collision(building, opening, depth):
    start = building["collisionBottom"]
    end = building["collisionTop"]
    components = building["collisionComponents"]
    limits = building.get("collisionLimits") or [[start, end]] * len(components)
    floor, roof = depth
    clipped, remaining, changed = [], [], 0

    def append(parts, vertical):
        for part in outlines(parts):
            clipped.append(part)
            remaining.append(vertical)

    for part, (low, high) in zip(components, limits, strict=True):
        outline = Polygon(part)
        intersection = outline.intersection(opening)
        if high <= floor or low >= roof or intersection.area < AREA_MIN:
            clipped.append(part)
            remaining.append([low, high])
            continue
        changed += 1
        append(outline.difference(opening), [low, high])
        if low < floor:
            append(intersection, [low, floor])
        if high > roof:
            append(intersection, [roof, high])
    building["collisionComponents"] = clipped
    building["collisionLimits"] = remaining
    return changed


def split_plane(face, axis, low, threshold):
    def distance(point):
        return point[axis] - threshold if low else threshold - point[axis]

    inside, outside = [], []
    for start, end in zip(face, face[1:] + face[:1], strict=True):
        a, b = distance(start), distance(end)
        (inside if a >= -POINT_EPS else outside).append(start)
        if (a >= -POINT_EPS) != (b >= -POINT_EPS):
            fraction = a / (a - b)
            hit = tuple(x + fraction * (y - x) for x, y in zip(start, end, strict=True))
            inside.append(hit)
            outside.append(hit)
    return clean_face(inside), clean_face(outside)


def clean_face(face):
    result = []
    for point in face:
        if not result or max(abs(a - b) for a, b in zip(point, result[-1], strict=True)) > POINT_EPS:
            result.append(point)
    if len(result) > 1 and max(abs(a - b) for a, b in zip(result[0], result[-1], strict=True)) <= POINT_EPS:
        result.pop()
    return result


def surface_area(polygon):
    if len(polygon) < 3:
        return 0
    area = [0., 0., 0.]
    for a, b in zip(polygon, polygon[1:] + polygon[:1], strict=True):
        for i in range(3):
            j, k = (i + 1) % 3, (i + 2) % 3
            area[i] += a[j] * b[k] - a[k] * b[j]
    return hypot(*area) / 2


def add_face(vertices, faces, polygon):
    indices = list(range(len(vertices), len(vertices) + len(polygon)))
    vertices.extend(polygon)
    faces.append(indices)


def cut_mesh(surface, into_section, into_model, planes):
    vertices, faces, affected = [], [], 0
    for indices in surface["faces"]:
        original = [surface["vertices"][i] for i in indices]
        inner = [into_section(*point) for point in original]
        pieces = []
        for axis, low, threshold in planes:
            inner, outer = split_plane(inner, axis, low, threshold)
            if surface_area(outer) >= AREA_MIN:
                pieces.append(outer)
            if surface_area(inner) < AREA_MIN:
                break
        if surface_area(inner) < AREA_MIN:
            add_face(vertices, faces, original)
            continue
        affected += 1
        for piece in pieces:
            for i in range(1, len(piece) - 1):
                triangle = [piece[0], piece[i], piece[i + 1]]
                if surface_area(triangle) >= AREA_MIN:
                    add_face(vertices, faces, [into_model(*point) for point in triangle])
    if affected:
        surface.update(vertices=vertices, faces=faces)
    return affected


def add_soffit(building, opening, footprint, left, right, floor, roof, into_model):
    covered = footprint.intersection(opening)
    vertices, faces = [], []
    # Reverse the horizontal triangle winding so the rendered underside faces down.
    for triangle in outlines(covered):
        add_face(vertices, faces, [into_model(s, t, roof) for s, t in reversed(triangle)])
    s_min, _, s_max, _ = opening.bounds
    for t, inward in ((left, 1), (right, -1)):
        edge = LineString([(s_min, t), (s_max, t)])
        for segment in get_parts(footprint.intersection(edge)):
            if segment.geom_type != "LineString" or segment.length < POINT_EPS:
                continue
            first, last = sorted(p[0] for p in (segment.coords[0], segment.coords[-1]))
            a = (first, t, floor)
            b = (last, t, floor)
            c = (last, t, roof)
            d = (first, t, roof)
            quad = [a, d, c, b] if inward == 1 else [a, b, c, d]
            add_face(vertices, faces, [into_model(*point) for point in quad])
    if not faces:
        raise ValueError(f"{building['name']} has no surveyed shell over the approved cut")
    building["visualSurfaces"].append({
        "kind": "karlsbad_passage_reveals",
        "color": [0.63, 0.60, 0.56, 1.0],
        "vertices": vertices,
        "faces": faces,
    })
    return covered.area


def adjust_interior(building, into_section, opening, roof):
    interior = building["interior"]
    slots = interior.get("lootSlots", [])

    def intersecting(p):
        s, t, z = into_section(*p)
        return z < roof and opening.covers(Point(s, t))

    removed = [slot["id"] for slot in slots if intersecting(slot["localXYZ"])]
    if removed:
        interior["lootSlots"] = [slot for slot in slots if slot["id"] not in removed]
    entrance = interior.get("entrance")
    suppressed_entrance = bool(entrance and intersecting(entrance["localXYZ"]))
    if suppressed_entrance:
        del interior["entrance"]
    return removed, suppressed_entrance


def apply(building, row, axis):
    if canonical_hash(building) != row["sourceBuildingSha256"]:
        raise ValueError(f"{building['cityGmlId']} differs from its surveyed source")
    e, n, z = building["originUtm"]
    (ae, an), (be, bn) = axis
    length = hypot(be - ae, bn - an)
    u, v = (be - ae) / length, (bn - an) / length

    def into_section(x, y, z):
        east, north = x + e - ae, y + n - an
        return east * u + north * v, -east * v + north * u, z

    def into_model(s, t, z):
        return s * u - t * v + ae - e, s * v + t * u + an - n, z

    s0, t0, s1, t1 = row["candidateRectangleStationOffsetM"]
    floor, roof = (value - z for value in row["candidateVerticalNhnM"])
    opening = box(s0, t0, s1, t1)
    opening_local = affine_transform(opening, [u, -v, v, u, ae - e, an - n])
    to_section = [u, v, -v, u, -ae * u - an * v, ae * v - an * u]
    footprint = affine_transform(shape(building["footprintUtm"]), to_section)
    cadastral = affine_transform(shape(row["alkis"]["geometry"]), to_section)
    if footprint.intersection(opening).difference(cadastral.buffer(0.30)).area > AREA_MIN:
        raise ValueError(f"{building['name']} proposed opening exceeds the mapped undercroft")
    planes = ((0, True, s0), (0, False, s1), (1, True, t0), (1, False, t1),
              (2, True, floor), (2, False, roof))
    changed_solids = cut_collision(building, opening_local, (floor, roof))
    changed_visuals = sum(cut_mesh(surface, into_section, into_model, planes)
                          for surface in building["visualSurfaces"])
    if not changed_solids or not changed_visuals:
        raise ValueError(f"{building['name']} expected a solid and visual obstruction to adjust")
    roadway = building.get("roadway")
    changed_roadway = 0 if roadway is None else cut_mesh(roadway, into_section, into_model, planes)
    if roadway and not roadway["faces"]:
        raise ValueError(f"{building['name']} opening would remove unrelated indoor roadway")
    covered_area = add_soffit(building, opening, footprint, t0, t1, floor, roof, into_model)
    removed_slots, entrance = adjust_interior(building, into_section, opening, roof)
    return {
        "building": building["cityGmlId"],
        "rectangleUtm": list(affine_transform(opening, [u, -v, v, u, ae, an]).exterior.coords),
        "coveredAreaM2": covered_area,
        "throughWidthM": t1 - t0,
        "verticalNhnM": row["candidateVerticalNhnM"],
        "changedCollisionPrisms": changed_solids,
        "changedVisualFaces": changed_visuals,
        "changedRoadwayFaces": changed_roadway,
        "supersededIndoorLootSlots": removed_slots,
        "supersededIndoorEntrance": entrance,
    }


def check_route(buildings, report):
    opening = Polygon(report["rectangleUtm"]).buffer(-0.001)
    floor, roof = report["verticalNhnM"]
    for building in buildings:
        e, n, z = building["originUtm"]
        components = building["collisionComponents"]
        limits = building.get("collisionLimits") or [[
            building["collisionBottom"], building["collisionTop"]]] * len(components)
        local = translate(opening, -e, -n)
        x0, y0, x1, y1 = local.bounds
        nearby = []
        for component, (low, high) in zip(components, limits, strict=True):
            if z + low >= roof - 0.01 or z + high <= floor + 0.01:
                continue
            x, y = zip(*component, strict=True)
            if max(x) < x0 or min(x) > x1 or max(y) < y0 or min(y) > y1:
                continue
            prism = Polygon(component)
            if prism.area >= AREA_MIN:
                nearby.append(prism)
        if union_all(nearby).intersection(local).area > AREA_MIN:
            raise ValueError(f"{building['name']} still obstructs the {report['building']} route")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("geometry", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("receipt", type=Path)
    args = parser.parse_args()
    if args.geometry.resolve() == args.output.resolve() or args.output == args.receipt:
        parser.error("Candidate and receipt must be separate from the source")
    if args.output.exists() or args.receipt.exists():
        parser.error("Candidate and receipt must both be new files")
    with args.geometry.open(encoding="utf-8") as file:
        geometry = json.load(file)
    with PROOF.open(encoding="utf-8") as file:
        proof = json.load(file)
    controls = {row["id"]: row for row in proof["wings"]}
    candidates = [b for b in geometry["buildings"] if b["cityGmlId"] in TARGETS]
    if (set(controls) != TARGETS or len(controls) != len(proof["wings"])
            or {b["cityGmlId"] for b in candidates} != TARGETS or len(candidates) != len(TARGETS)):
        raise ValueError("The source and proof must contain both surveyed wings once")
    reports = [apply(building, controls[building["cityGmlId"]], proof["axisUtm"])
               for building in candidates]
    for report in reports:
        check_route(geometry["buildings"], report)
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(geometry, file, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        file.write("\n")
    with args.receipt.open("x", encoding="utf-8") as file:
        json.dump({"format": "berlin-karlsbad-passage-source-1", "reports": reports,
                   "measurementsSha256": canonical_hash(proof), "nativeDriveTested": False},
                  file, indent=2, allow_nan=False)
        file.write("\n")


if __name__ == "__main__":
    main()
