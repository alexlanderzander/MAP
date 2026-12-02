#!/usr/bin/env python3
"""Extract georeferenced LoD2 buildings and convex ground-based collision components."""

import argparse
import copy
import json
import math
from pathlib import Path
import re
import sys

from citygml import GML, buildings, geographic_tiles, ground_polygons, rings

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lod2 import ATTRIBUTION, LICENSE, SURFACES, cross_2d, triangulate


MIN_AREA = 35
COLLINEAR_TOLERANCE = 0.06


def simplify_ring(ring):
    remaining = list(ring)
    for middle in reversed(range(len(remaining))):
        if len(remaining) <= 3:
            break
        previous, current, following = remaining[middle - 1], remaining[middle], remaining[(middle + 1) % len(remaining)]
        length = math.dist(previous[:2], following[:2])
        if length == 0:
            continue
        along = sum((current[i] - previous[i]) * (following[i] - previous[i]) for i in (0, 1))
        if 0 <= along <= length * length and abs(cross_2d(previous, current, following)) <= COLLINEAR_TOLERANCE * length:
            remaining.pop(middle)
    return remaining


def planar_polygon(polygon, base):
    flat = copy.deepcopy(polygon)
    for parent in flat:
        position_list = parent.find(".//" + GML + "posList")
        if position_list is None:
            continue
        values = list(map(float, position_list.text.split()))
        ring = list(zip(values[::3], values[1::3]))
        # Source GroundSurface heights may vary. Project the ring to its convex components in XY.
        xy = simplify_ring(ring[:-1] if ring[0] == ring[-1] else ring)
        position_list.text = " ".join(f"{e} {n} {base}" for e, n in xy + xy[:1])
    return flat


def ccw(points):
    origin = points[0]
    area = sum(cross_2d(origin, a, b) for a, b in zip(points[1:], points[2:]))
    return points if area > 0 else list(reversed(points))


def convex_components(polygon, base):
    flat = planar_polygon(polygon, base)
    sections = list(rings(flat))
    if not sections:
        return []
    outer = ccw(sections[0])
    if len(sections) == 1 and all(cross_2d(outer[i - 1], p, outer[(i + 1) % len(outer)]) > 0
                                  for i, p in enumerate(outer)):
        return [outer]
    triangles = triangulate(flat)
    if triangles is None:
        return []
    vertices, indices = triangles
    return [ccw([vertices[i] for i in indices[start:start + 3]])
            for start in range(0, len(indices), 3)]


def mesh_surfaces(building, origin, preserve_kind=False):
    visual = {}
    for part in building.iter():
        if part.tag not in SURFACES:
            continue
        name, color = SURFACES[part.tag]
        kind = part.tag.rsplit("}", 1)[-1].removesuffix("Surface").lower()
        key = (name, kind) if preserve_kind else name
        mesh = visual.setdefault(key, {"color": color, "vertices": [], "faces": []})
        if preserve_kind:
            mesh["kind"] = kind
        for polygon in part.iter(GML + "Polygon"):
            result = triangulate(polygon)
            if result is None:
                continue
            vertices, indices = result
            start = len(mesh["vertices"])
            mesh["vertices"].extend(tuple(round(coord - pivot, 4) for coord, pivot in zip(p, origin))
                                    for p in vertices)
            mesh["faces"].extend(tuple(start + i for i in indices[k:k + 3]) for k in range(0, len(indices), 3))
    return [surface for surface in visual.values() if surface["faces"]]


def make_model(building, source, sector, bounds, terrain_origin):
    identifier = building.get(GML + "id")
    if not identifier or not re.fullmatch(r"[a-zA-Z0-9_]+", identifier):
        return None
    west, south, east, north, base = bounds
    origin = ((west + east) / 2, (south + north) / 2, base)
    surfaces = mesh_surfaces(building, origin)
    top = max((z for surface in surfaces for _, _, z in surface["vertices"]), default=0)
    if top < 3 or top > 45:
        return None
    components = [component for ground in ground_polygons(building)
                  for component in convex_components(ground, base)]
    area = sum(sum(cross_2d(part[0], a, b) / 2 for a, b in zip(part[1:], part[2:])) for part in components)
    if area < MIN_AREA or len(components) > 24:
        return None
    return {
        "name": "berlin_" + identifier.lower(),
        "cityGmlId": identifier, "tile": source.stem, "sector": sector,
        "originUtm": [round(value, 3) for value in origin],
        "dayzXYZ": [round(origin[0] - terrain_origin[0], 3), round(base, 3),
                    round(origin[1] - terrain_origin[1], 3)],
        "footprintAreaMetresSquared": round(area, 2),
        "visualSurfaces": surfaces,
        # Geometry extends 0.5 m below the surveyed foundation to avoid a thin ground seam.
        "collisionBottom": -0.5, "collisionTop": round(top, 4),
        "collisionComponents": [[(round(e - origin[0], 4), round(n - origin[1], 4)) for e, n, _ in part]
                                for part in components],
    }


def extract(profile, manifest, cache, per_sector):
    origin = manifest["dayzOrigin"]
    sectors = [(sector["name"], (origin[0] + sector["center"][0], origin[1] + sector["center"][1]))
               for sector in profile["sectors"]]
    xs, ys = zip(*(position for _, position in sectors))
    bounds = (min(xs) - 200, min(ys) - 200, max(xs) + 200, max(ys) + 200)
    candidates = {name: [] for name, _ in sectors}
    for tile in geographic_tiles(manifest, cache, bounds):
        for building in buildings(tile):
            footprints = [points[0] for ground in ground_polygons(building) if (points := list(rings(ground)))]
            if not footprints:
                continue
            east, north, elev = zip(*(coord for ring in footprints for coord in ring))
            west, south, right, top = min(east), min(north), max(east), max(north)
            if (right - west) * (top - south) < MIN_AREA:
                continue
            center = ((west + right) / 2, (south + top) / 2)
            distance, name = min((math.dist(center, xy), name) for name, xy in sectors)
            if distance <= 200:
                candidates[name].append((distance, tile, building, (west, south, right, top, min(elev))))

    results = []
    seen = set()
    for name, _ in sectors:
        count = 0
        for _, tile, building, bounding in sorted(candidates[name], key=lambda record: record[0]):
            model = make_model(building, tile, name, bounding, origin)
            if model is not None and model["name"] not in seen:
                results.append(model)
                seen.add(model["name"])
                count += 1
                if count == per_sector:
                    break
        if count != per_sector:
            raise ValueError(f"{name}: found only {count} suitable LoD2 building models")
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("profile", "lod2-manifest", "citygml-cache", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--per-sector", type=int, default=4)
    args = parser.parse_args()
    if args.per_sector < 1:
        parser.error("--per-sector must be positive")
    profile = json.loads(args.profile.read_text(encoding="utf-8"))
    manifest = json.loads(args.lod2_manifest.read_text(encoding="utf-8"))
    models = extract(profile, manifest, args.citygml_cache, args.per_sector)
    west, south, east, north = manifest["places"]["Hackescher Markt"]
    report = {"crs": "EPSG:25833", "axes": "X east, Y north, Z up",
              "originUtm": [(west + east) / 2, (south + north) / 2, 0],
              "attribution": ATTRIBUTION, "license": LICENSE, "buildings": models}
    args.out.write_text(json.dumps(report, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Extracted {len(models)} building sources and "
          f"{sum(len(model['collisionComponents']) for model in models)} convex collision components")


if __name__ == "__main__":
    main()
