#!/usr/bin/env python3
"""Add selected CityGML landmarks to the Berlin DayZ pilot geometry."""

import argparse
import json
import math
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dayz_assets"))
from citygml import BLDG, GML, buildings, rings
from extract_models import convex_components, mesh_surfaces


MAX_SPAN = 68.0
TOLERANCE = 1e-6


def clip_polygon(points, bounds):
    """Clip a polygon to vertical planes, retaining interpolated source heights."""
    for axis, limit, sign in ((0, bounds[0], 1), (0, bounds[2], -1),
                              (1, bounds[1], 1), (1, bounds[3], -1)):
        if not points:
            break
        clipped = []
        last = points[-1]
        previous = (last[axis] - limit) * sign
        for point in points:
            edge = (point[axis] - limit) * sign
            if (edge < 0) != (previous < 0):
                factor = previous / (previous - edge)
                crossing = [a + factor * (b - a) for a, b in zip(last, point)]
                crossing[axis] = limit
                if not clipped or math.dist(clipped[-1], crossing) > TOLERANCE:
                    clipped.append(tuple(crossing))
            if edge >= 0 and (not clipped or math.dist(clipped[-1], point) > TOLERANCE):
                clipped.append(point)
            last, previous = point, edge
        if len(clipped) > 1 and math.dist(clipped[-1], clipped[0]) <= TOLERANCE:
            clipped.pop()
        points = clipped
    return points


def triangle_area(a, b, c):
    x, y, z = (j - i for i, j in zip(a, b))
    p, q, r = (j - i for i, j in zip(a, c))
    return math.hypot(y * r - z * q, z * p - x * r, x * q - y * p) / 2


def local(point, origin):
    return tuple(round(value - offset, 4) for value, offset in zip(point, origin))


def tiles(bounds):
    west, south, east, north = bounds
    cols, rows = math.ceil((east - west) / MAX_SPAN), math.ceil((north - south) / MAX_SPAN)
    dx, dy = (east - west) / cols, (north - south) / rows
    for row in range(rows):
        for col in range(cols):
            yield (west + col * dx, south + row * dy,
                   east if col == cols - 1 else west + (col + 1) * dx,
                   north if row == rows - 1 else south + (row + 1) * dy)


def collision_polygons(building):
    for part in (building, *building.iter(BLDG + "BuildingPart")):
        boundaries = [item for outer in part.findall(BLDG + "boundedBy") for item in outer]
        ground = [polygon for item in boundaries if item.tag == BLDG + "GroundSurface"
                  for polygon in item.iter(GML + "Polygon")]
        if not ground:
            continue
        top = max(z for item in boundaries for polygon in item.iter(GML + "Polygon")
                  for ring in rings(polygon) for _, _, z in ring)
        for polygon in ground:
            bottom = min(z for ring in rings(polygon) for _, _, z in ring) - 0.5
            if top - bottom < 0.5:
                raise ValueError(f"{part.get(GML + 'id')} has a ground component with no height")
            for component in convex_components(polygon, bottom):
                yield component, bottom, top


def face_chunks(surface, bounds, origin):
    # The source triangulator shares vertex indices within a CityGML face. Reuse shared
    # indices/clip vertices along that face so the UV charts still use a common plane.
    verts, faces, index = [], [], {}
    west, south, east, north = bounds
    parents = list(range(len(surface["vertices"])))

    def chart(vertex):
        while vertex != parents[vertex]:
            vertex = parents[vertex]
        return vertex

    for a, b, c in surface["faces"]:
        parents[chart(a)] = parents[chart(b)] = chart(c)
    for face in surface["faces"]:
        source = [surface["vertices"][i] for i in face]
        if all(v[0] == east for v in source) or all(v[1] == north for v in source):
            continue  # A wall on a split plane belongs to the cell on its positive side.
        body = [local(v, origin) for v in clip_polygon(source, (west, south, east, north))]
        owner = chart(face[0])
        for i in range(1, len(body) - 1):
            triangle = (body[0], body[i], body[i + 1])
            if triangle_area(*triangle) <= TOLERANCE:
                continue
            ids = []
            for vertex in triangle:
                key = owner, vertex
                if key not in index:
                    index[key] = len(verts)
                    verts.append(vertex)
                ids.append(index[key])
            faces.append(ids)
    return {"color": surface["color"], "vertices": verts, "faces": faces}


def surface_area(surfaces):
    return sum(triangle_area(*(surface["vertices"][i] for i in face))
               for surface in surfaces for face in surface["faces"])


def footprint_area(outline):
    x, y = outline[0][:2]
    return abs(sum((a[0] - x) * (b[1] - y) - (b[0] - x) * (a[1] - y)
                   for a, b in zip(outline[1:], outline[2:]))) / 2


def convex_outline(points):
    """Keep strictly convex, counter-clockwise outlines after coordinate rounding."""
    ordered = sorted(set(points))

    def chain(vertices):
        hull = []
        for x, y in vertices:
            while len(hull) >= 2:
                ax, ay = hull[-2]
                bx, by = hull[-1]
                if (bx - ax) * (y - ay) - (by - ay) * (x - ax) > 1e-7:
                    break
                hull.pop()
            hull.append((x, y))
        return hull

    return chain(ordered)[:-1] + chain(reversed(ordered))[:-1]


def landmark_pieces(spec, building, atlas, terrain_origin):
    surfaces = mesh_surfaces(building, (0, 0, 0))
    components = list(collision_polygons(building))
    if not surfaces or not components:
        raise ValueError(f"{spec['label']} is missing visuals or footprint geometry")
    xs, ys, zs = zip(*(point for surface in surfaces for point in surface["vertices"]))
    # Expand only the outer edges so a wall on the endpoint is assigned to the last cell.
    w, s, e, n = min(xs) - 0.001, min(ys) - 0.001, max(xs) + 0.001, max(ys) + 0.001
    main_bounds = (w, s, e, n)
    if any(abs(a - b) > 0.05 for a, b in zip(main_bounds, spec["bounds"])):
        raise ValueError(f"Recorded footprint has moved: {spec['label']} {main_bounds}")
    photo_bounds = atlas["bounds"]
    if not (photo_bounds[0] <= w < e <= photo_bounds[2] and photo_bounds[1] <= s < n <= photo_bounds[3]):
        raise ValueError(f"Roof photography does not cover {spec['label']}")
    bottom = min(zs)
    result = []
    for bounds in tiles(main_bounds):
        left, low, right, high = bounds
        pivot = (round((left + right) / 2, 3), round((low + high) / 2, 3), round(bottom, 3))
        visual = [mesh for surface in surfaces if (mesh := face_chunks(surface, bounds, pivot))["faces"]]
        hulls, limits = [], []
        for outline, z0, z1 in components:
            clipped = clip_polygon(outline, bounds)
            hull = convex_outline(local(vertex, pivot)[:2] for vertex in clipped)
            if len(hull) < 3 or footprint_area(hull) < 1e-4:
                continue
            hulls.append(hull)
            limits.append([round(z0 - pivot[2], 4), round(z1 - pivot[2], 4)])
        if not visual and not hulls:
            continue
        if not visual or not hulls:
            raise ValueError(f"{spec['label']} has a visual-only or collision-only cell at {bounds}")
        name = f"berlin_{spec['slug']}_{len(result) + 1:02}"
        result.append({
            "name": name, "cityGmlId": spec["cityGmlId"], "tile": spec["tile"],
            "sector": "Mitte", "landmark": spec["label"], "wallMaterial": spec["wallMaterial"],
            "originUtm": list(pivot), "dayzXYZ": [round(pivot[0] - terrain_origin[0], 3),
                                                  pivot[2], round(pivot[1] - terrain_origin[1], 3)],
            "footprintAreaMetresSquared": round(sum(map(footprint_area, hulls)), 2),
            "visualSurfaces": visual, "collisionComponents": hulls, "collisionLimits": limits,
            "collisionBottom": min(z0 for z0, _ in limits), "collisionTop": max(z1 for _, z1 in limits),
            "roofAtlas": atlas,
        })
    exterior = surface_area(surfaces)
    fitted = sum(surface_area(piece["visualSurfaces"]) for piece in result)
    ground = sum(footprint_area(outline) for outline, _, _ in components)
    split_ground = sum(footprint_area(hull) for piece in result for hull in piece["collisionComponents"])
    if not (math.isclose(exterior, fitted, rel_tol=0.00005, abs_tol=0.05)
            and math.isclose(ground, split_ground, rel_tol=0.00005, abs_tol=0.05)):
        raise ValueError(f"{spec['label']}: splitting changed surface areas ({exterior}, {fitted}; {ground}, {split_ground})")
    return result


def extract(base, catalog, atlas, cache, terrain_origin):
    source_ids = {(spec["tile"], spec["cityGmlId"]) for spec in catalog}
    found = {}
    for tile in sorted({tile for tile, _ in source_ids}):
        if not re.fullmatch(r"LoD2_[0-9]{3}_[0-9]{4}", tile):
            raise ValueError(f"Invalid source tile name: {tile}")
        for building in buildings(cache / (tile + ".zip")):
            key = tile, building.get(GML + "id")
            if key in source_ids:
                if key in found:
                    raise ValueError(f"Duplicate CityGML building: {key}")
                found[key] = building
    if found.keys() != source_ids or len(source_ids) != len(catalog):
        raise ValueError("The catalogue does not resolve to distinct official CityGML buildings")
    output = list(base["buildings"])
    summaries = []
    for spec in catalog:
        if not re.fullmatch(r"[a-z0-9_]+", spec["slug"]):
            raise ValueError(f"Invalid landmark slug: {spec['slug']}")
        key = spec["tile"], spec["cityGmlId"]
        pieces = landmark_pieces(spec, found[key], atlas["atlases"][spec["slug"]], terrain_origin)
        output.extend(pieces)
        summaries.append({**spec, "models": [piece["name"] for piece in pieces]})
        print(f"{spec['label']}: {len(pieces)} native models, "
              f"{sum(len(p['collisionComponents']) for p in pieces)} convex components", flush=True)
    names = {model["name"] for model in output}
    if len(names) != len(output) or source_ids.intersection((p["tile"], p["cityGmlId"]) for p in base["buildings"]):
        raise ValueError("Landmark and previous pilot models overlap by source identity")
    return {**base, "landmarks": summaries, "roofImagery": {k: v for k, v in atlas.items() if k != "atlases"},
            "buildings": output}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-geometry", type=Path, required=True)
    parser.add_argument("--catalog", type=Path, default=Path(__file__).with_name("catalog.json"))
    parser.add_argument("--atlas-manifest", type=Path, required=True)
    parser.add_argument("--citygml-cache", type=Path, required=True)
    parser.add_argument("--terrain", type=Path, required=True, help="Berlin terrain manifest.json")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        base, catalog, atlas, terrain = (json.loads(path.read_text(encoding="utf-8"))
                                         for path in (args.base_geometry, args.catalog, args.atlas_manifest, args.terrain))
        if base["crs"] != terrain["crs"] or base["crs"] != "EPSG:25833" or terrain["world"] != "berlinfull":
            raise ValueError("Expected the BerlinFull EPSG:25833 frame")
        result = extract(base, catalog, atlas, args.citygml_cache, terrain["bbox"][:2])
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False) + "\n", encoding="utf-8")
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        parser.exit(1, f"Could not prepare Berlin landmarks: {error}\n")


if __name__ == "__main__":
    main()
