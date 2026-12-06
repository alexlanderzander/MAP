"""Extract nearby surveyed ground rings for the door approach and window placement."""
import argparse
import hashlib
import json
import math
from pathlib import Path

from shapely.geometry import Point, Polygon

from source import DEFAULT_SOURCE, load_building
from citygml import BLDG, GML, buildings, ground_polygons, rings


def roof_planes(feature, origin):
    """Project surveyed roof facets to XY and retain a local plane for height sampling."""
    result = []
    e, n, h = origin
    for roof in feature.iter(BLDG + "RoofSurface"):
        for face in roof.iter(GML + "Polygon"):
            loops = [[(x-e, y-n, z-h) for x, y, z in loop] for loop in rings(face)]
            if not loops:
                continue
            outer = loops[0]
            # A valid plane needs three non-collinear plan-view points.
            x0, y0, z0 = outer[0]
            for p1, p2 in zip(outer[1:], outer[2:]):
                x1, y1, z1 = (p1[0]-x0, p1[1]-y0, p1[2]-z0)
                x2, y2, z2 = (p2[0]-x0, p2[1]-y0, p2[2]-z0)
                det = x1*y2-x2*y1
                if abs(det) > 1e-4:
                    z_x, z_y = (z1*y2-z2*y1)/det, (x1*z2-x2*z1)/det
                    result.append((Polygon(outer, loops[1:]), x0, y0, z0, z_x, z_y))
                    break
    return result


def sample_edges(footprint, neighbors, roofs):
    """Test 11 outward probes per edge; all heights are relative to the model foundation."""
    ground = [(n["id"], Polygon(n["rings"][0], n["rings"][1:])) for n in neighbors]
    result = []
    for index, (a, b) in enumerate(zip(footprint, footprint[1:] + footprint[:1])):
        dx, dy = b[0]-a[0], b[1]-a[1]
        length = math.hypot(dx, dy)
        # Footprint is counter-clockwise. Probe 5 cm outside to avoid ambiguity at shared edges.
        ex, ey = 0.05*dy/length, -0.05*dx/length
        touching, heights = set(), []
        occupied = 0
        for j in range(11):
            t = (j+0.5)/11
            probe = Point(a[0] + t*dx + ex, a[1] + t*dy + ey)
            adjacent = {name for name, polygon in ground if polygon.covers(probe)}
            if adjacent:
                touching.update(adjacent)
                occupied += 1
                surfaces = [z0 + zx*(probe.x-x0) + zy*(probe.y-y0) for name in adjacent
                            for poly, x0, y0, z0, zx, zy in roofs[name] if poly.covers(probe)]
                if surfaces:
                    heights.append(max(surfaces))
        result.append({"edge_index": index, "outward_grid_bearing_deg": round(math.degrees(math.atan2(ex,ey)) % 360,1),
                       "samples": 11, "adjacent_samples": occupied, "neighbor_ids": sorted(touching),
                       "roof_height_samples": len(heights),
                       "adjacent_roof_sample_range_m": [round(min(heights),2), round(max(heights),2)] if heights else None})
    return result


def extract_context(building, archive):
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != building["source"]["archive_sha256"]:
        raise ValueError("Neighbour context must come from the same surveyed tile")
    e, n, _ = building["origin_utm"]
    target = Polygon(building["footprint"])
    extent = target.buffer(3)
    tile_e, tile_n = [int(part) * 1000 for part in building["source"]["tile"].split("_")[1:]]
    local_bounds = extent.bounds
    if (local_bounds[0]+e < tile_e or local_bounds[1]+n < tile_n or
        local_bounds[2]+e > tile_e+1000 or local_bounds[3]+n > tile_n+1000):
        raise ValueError("Neighbour context crosses a tile boundary; include the adjacent official tile first")
    neighbors = []
    roofs = {}
    for feature in buildings(archive):
        feature_id = feature.get(GML + "id")
        if feature_id == building["id"]:
            continue
        for ground in ground_polygons(feature):
            polygons = [[[round(x-e, 4), round(y-n, 4)] for x, y, _ in loop] for loop in rings(ground)]
            if polygons and extent.intersects(Polygon(polygons[0], polygons[1:])):
                neighbors.append({"id": feature_id, "rings": polygons})
                if feature_id not in roofs:
                    roofs[feature_id] = roof_planes(feature, building["origin_utm"])
    return {"building_id": building["id"], "origin_utm": building["origin_utm"],
            "source_sha256": digest, "radius_m": 3, "neighbors": neighbors,
            "facade_edge_survey": sample_edges(building["footprint"], neighbors, roofs)}


def read_context(building, path):
    context = json.loads(path.read_text(encoding="utf-8"))
    if (context["building_id"] != building["id"] or context["origin_utm"] != building["origin_utm"]
            or context["source_sha256"] != building["source"]["archive_sha256"]):
        raise ValueError("Neighbour context does not belong to this surveyed building")
    return context


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--archive", type=Path, required=True)
    args = parser.parse_args()
    building = load_building(args.source, include_roof=False)
    result = extract_context(building, args.archive)
    output = args.source.with_name(building["id"] + "-neighbors.json")
    output.write_text(json.dumps(result, indent=2) + "\n")
    print(f"{len(result['neighbors'])} nearby surveyed ground polygons")
