#!/usr/bin/env python3
"""Prepare one modeled Haus Huth window for the native DayZ exporter."""

import argparse
import json
from math import hypot
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import shapely
from shapely.geometry import Point, Polygon, box

from build_haus_huth_preview import CITY_GML_ID, sha256

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from city_interiors import rectangle, triangulated


# Clear opening of the flat bay above the left Fontaneplatz access, estimated
# from the photograph registered to the LoD2 wall and cornice.
WINDOW_BOUNDS = (1.15, 19.57, 2.11, 21.82)
REVEAL_DEPTH = 0.46
MORTAR_COLOR = [0.53, 0.48, 0.40, 1]
FRAME_COLOR = [0.23, 0.21, 0.15, 1]


def point_on_wall(origin, axis, inward, u, depth, height):
    return (origin[0] + axis[0] * u + inward[0] * depth,
            origin[1] + axis[1] * u + inward[1] * depth, height)


def wall_axes(proof):
    a, b, _, _ = proof["photoStripLocalEastNorthUp"]
    dx, dy = b[0] - a[0], b[1] - a[1]
    wall_width = hypot(dx, dy)
    axis = (dx / wall_width, dy / wall_width)
    inward = (-axis[1], axis[0])
    # The OBJ texture plane sits 5 mm outside the surveyed surface.
    origin = (a[0] + inward[0] * .005, a[1] + inward[1] * .005)
    return origin, axis, inward


def cut_wall(mesh, origin, axis, inward, aperture):
    vertices = list(mesh["vertices"])
    faces, covered = [], []
    for face in mesh["faces"]:
        points = [vertices[index] for index in face]
        delta = [(point[0] - origin[0], point[1] - origin[1], point[2]) for point in points]
        distances = [x * inward[0] + y * inward[1] for x, y, _ in delta]
        if max(map(abs, distances)) > .025:
            faces.append(face)
            continue
        projected = [(x * axis[0] + y * axis[1], h) for x, y, h in delta]
        surface = Polygon(projected)
        hit = surface.intersection(aperture)
        if hit.area < 1e-8:
            faces.append(face)
            continue
        covered.append(hit)
        for triangle in triangulated(surface.difference(aperture)):
            if not surface.exterior.is_ccw:
                triangle = triangle[::-1]
            start = len(vertices)
            vertices.extend(point_on_wall(origin, axis, inward, u, 0., h) for u, h in triangle)
            faces.append((start, start + 1, start + 2))
    area = shapely.union_all(covered).area
    if abs(area - aperture.area) > 0.01 * aperture.area:
        raise ValueError(f"Window is not entirely on the surveyed wall ({area:.5f} m² overlap)")
    return {**mesh, "vertices": vertices, "faces": faces}, area


def detail_mesh(kind, color, quads, origin, axis, inward):
    vertices, faces = [], []
    for quad in quads:
        start = len(vertices)
        vertices.extend(point_on_wall(origin, axis, inward, *point) for point in quad)
        faces.extend(((start, start + 1, start + 2), (start, start + 2, start + 3)))
    return {"kind": kind, "color": color, "vertices": vertices, "faces": faces}


def window_details(origin, axis, inward, bounds):
    left, bottom, right, top = bounds
    back = REVEAL_DEPTH
    outer = [(left, 0., bottom), (right, 0., bottom), (right, 0., top), (left, 0., top)]
    inner = [(u, back, h) for u, _, h in outer]
    reveals = [(outer[i], outer[(i + 1) % 4], inner[(i + 1) % 4], inner[i]) for i in range(4)]
    mortar = detail_mesh("window_reveal", MORTAR_COLOR, reveals, origin, axis, inward)
    frame = []
    trim, front = .075, .14
    for u0, h0, u1, h1 in ((left, bottom, left + trim, top), (right - trim, bottom, right, top),
                           (left + trim, bottom, right - trim, bottom + trim),
                           (left + trim, top - trim, right - trim, top)):
        rim = [(u0, front, h0), (u1, front, h0), (u1, front, h1), (u0, front, h1)]
        recessed = [(u, front + trim, h) for u, _, h in rim]
        frame.append(rim)
        frame.extend((rim[i], recessed[i], recessed[(i + 1) % 4], rim[(i + 1) % 4]) for i in range(4))
    casing = detail_mesh("window_frame", FRAME_COLOR, frame, origin, axis, inward)
    return [mortar, casing]


def cut_collision(model, pocket, bottom, top):
    parts, limits = [], []
    for coordinates, (low, high) in zip(model["collisionComponents"], model["collisionLimits"], strict=True):
        polygon = Polygon(coordinates)
        if high <= bottom or low >= top or polygon.intersection(pocket).area < 1e-8:
            parts.append(coordinates)
            limits.append((low, high))
            continue
        if low < bottom:
            parts.append(coordinates)
            limits.append((low, bottom))
        if high > top:
            parts.append(coordinates)
            limits.append((top, high))
        sliced = triangulated(polygon.difference(pocket))
        parts.extend(sliced)
        limits.extend([(max(low, bottom), min(high, top))] * len(sliced))
    return parts, limits


def solid(parts, limits, point):
    x, y, z = point
    return any(low < z < high and Polygon(polygon).covers(Point(x, y))
               for polygon, (low, high) in zip(parts, limits, strict=True))


def prepare(geometry, photo_proof, output):
    proof = json.loads(photo_proof.read_bytes())
    geometry_sha = sha256(geometry)
    if proof["cityGmlId"] != CITY_GML_ID or proof["sourceGeometrySha256"] != geometry_sha:
        raise ValueError("The photo projection and source geometry must match exactly")
    document = json.loads(geometry.read_bytes())
    source = next(model for model in document["buildings"] if model["cityGmlId"] == CITY_GML_ID)
    origin, axis, inward = wall_axes(proof)
    bounds = WINDOW_BOUNDS
    left, bottom, right, top = bounds
    surfaces = list(source["visualSurfaces"])
    wall_index = next(i for i, mesh in enumerate(surfaces) if mesh.get("kind") == "wall")
    surfaces[wall_index], area = cut_wall(surfaces[wall_index], origin, axis, inward, box(*bounds))
    surfaces.extend(window_details(origin, axis, inward, bounds))

    center = point_on_wall(origin, axis, inward, (left + right) / 2, 0., 0.)[:2]
    pocket = rectangle(center, axis, inward, (right - left) / 2, -.06, REVEAL_DEPTH)
    parts, limits = cut_collision(source, pocket, bottom, top)
    test = lambda depth, height: point_on_wall(origin, axis, inward, (left + right) / 2, depth, height)
    middle = (bottom + top) / 2
    opened = test(.25, middle)
    still_solid = [test(.25, bottom - .15), test(.25, top + .15), test(REVEAL_DEPTH + .15, middle)]
    if (not solid(source["collisionComponents"], source["collisionLimits"], opened)
            or solid(parts, limits, opened) or not all(solid(parts, limits, p) for p in still_solid)):
        raise ValueError("Window clearance or the surrounding wall collision differs from the plan")

    model = {**source, "visualSurfaces": surfaces, "collisionComponents": parts, "collisionLimits": limits}
    output = output.parent.resolve(strict=True) / output.name
    if output.exists() or output.is_symlink():
        raise ValueError("Use a new window output directory")
    with TemporaryDirectory(prefix=".haus-huth-window-", dir=output.parent) as temp:
        staged = Path(temp) / "source"
        staged.mkdir()
        native_geometry = staged / "geometry.json"
        native_geometry.write_text(json.dumps({**document, "buildings": [model]}, separators=(",", ":")) + "\n")
        (staged / "window-proof.json").write_text(json.dumps({
            "cityGmlId": CITY_GML_ID, "sourceGeometrySha256": geometry_sha,
            "photoProofSha256": sha256(photo_proof), "outputGeometrySha256": sha256(native_geometry),
            "localOpeningBoundsAlongWallAndHeightM": bounds, "measuredWallOverlapM2": area,
            "dimensionsFromRectifiedImage": True, "recessDepthM": REVEAL_DEPTH,
            "openingProbeLocal": opened, "retainedCollisionProbesLocal": still_solid,
            "collisionComponentsBefore": len(source["collisionComponents"]),
            "collisionComponentsAfter": len(parts), "nativeValidationPending": True,
        }, indent=2) + "\n")
        staged.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("geometry", "photo_proof", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    prepare(args.geometry, args.photo_proof, args.output)
