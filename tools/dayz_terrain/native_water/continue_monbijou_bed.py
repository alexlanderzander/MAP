#!/usr/bin/env python3
"""Continue the authored Monbijou bed across one matched official-source tile edge."""
import argparse
from bisect import bisect_left
from collections import Counter
import json
import math
from pathlib import Path

import shapely
from shapely.geometry import LineString, Point, Polygon, box, shape

from audit_reach_terrain import checked_surface
from prepare_surface import ORIGIN, digest, json_file, polygons


OPENING_SHA = "1c9dc164a77dec87d489f2d1ad2e035d07701eb91991461e948366e67809aca4"
CHART_SHA = "54eefa40657ec06ada5132bbd8431d55e5493f7c95d1707fb2b6c77b8d49a468"
SURFACE_SHA = "87361bc91e2dfd1421d6ca1dd981d20ce8a814cc04888227fd20ce6dd017cb4a"
BASE_TILE = "berlin_water_spree_monbijou_0253_0240"
PARTNER_TILE = "berlin_water_spree_monbijou_0253_0241"
STEP = 12.0
MAX_DEPTH = 2.0
CORE_WIDTH = 9.0
TOLERANCE = 1e-7


def bed_profile(opening, role):
    heights = {}
    segments = {}
    for step in opening["reconstructionSeams"]["explicitHeightSteps"]:
        if step["role"] != role:
            continue
        coords = tuple(tuple(a + b for a, b in zip(point, ORIGIN)) for point in step["endsDayzXZ"])
        for point, y in zip(coords, step["bedHeightMNHN"]):
            if point in heights and abs(heights[point] - y) > 1e-8:
                raise ValueError(f"Inconsistent tracked seam elevation at {point}")
            heights.setdefault(point, y)
        segments[tuple(sorted(coords))] = LineString(coords)
    points = sorted(heights)
    if (len(points) < 2 or len({p[0] for p in points}) != 1
            or set(segments) != set(zip(points, points[1:]))):
        raise ValueError(f"Expected a single, complete vertical seam: {role}")
    return heights, points, segments


def interpolate(heights, points, northing):
    index = bisect_left(points, (points[0][0], northing))
    if index == 0:
        return heights[points[0]]
    if index == len(points):
        return heights[points[-1]]
    a, b = points[index - 1:index + 1]
    weight = (northing - a[1]) / (b[1] - a[1])
    return heights[a] + weight * (heights[b] - heights[a])


def matching_partners(tiles, line):
    return [{"id": entry["id"], "sharedBoundaryM": part.boundary.intersection(line).length}
            for entry, part in tiles if part.boundary.intersection(line).length > TOLERANCE]


def build_strip_mesh(strip, banks, core, stage, x1, profile):
    """Preserve the inherited 3D seam while grading into a modeled chart corridor."""
    bed_heights, known_points, known_segments = profile
    (x0, south), (_, north) = known_points[0], known_points[-1]
    # Keep the new core linework away from the inherited seam, whose exact
    # edge partition has to survive noding without new vertices.
    middle = (x0 + x1) / 2
    control = core.intersection(box(min(middle, x1), south - 24, max(middle, x1), north + 24))
    skeleton = shapely.union_all([strip.boundary, control.boundary, *known_segments.values()])
    pieces = shapely.get_parts(shapely.polygonize(shapely.get_parts(skeleton)))
    rings = []
    for piece in pieces:
        if not strip.covers(piece.representative_point()):
            continue
        for part in polygons(piece):
            for face in shapely.constrained_delaunay_triangles(part).geoms:
                points = list(face.exterior.coords)[:-1]
                if not face.exterior.is_ccw:
                    points.reverse()
                first = points.index(min(points))
                rings.append(tuple(points[first:] + points[:first]))
    rings.sort()
    points = sorted({point for face in rings for point in face})
    index = {point: i for i, point in enumerate(points)}
    triangles = [[index[point] for point in face] for face in rings]
    merged = shapely.union_all([Polygon(face) for face in rings])
    face_area = sum(Polygon(face).area for face in rings)
    if merged.symmetric_difference(strip).area > TOLERANCE or abs(face_area - strip.area) > TOLERANCE:
        raise ValueError("Triangulated strip has a gap, overlap or changed boundary")
    edges = Counter(tuple(sorted((face[i], face[(i + 1) % 3]))) for face in rings for i in range(3))
    seam = {edge for edge, count in edges.items() if count == 1 and edge[0][0] == edge[1][0] == x0}
    if seam != set(known_segments) or max(edges.values()) > 2:
        raise ValueError("Source continuation changed the shared seam segments")

    # The inherited section uses the existing model profile. The blend tapers
    # into the chart-constrained design towards the far end of this strip.
    heights = {}
    for p in points:
        if p in bed_heights:
            heights[p] = bed_heights[p]
            continue
        e, n = p
        at = Point(p)
        distance = at.distance(banks)
        if distance <= 1e-8:
            heights[p] = stage
            continue
        axis_distance = at.distance(core)
        design_depth = MAX_DEPTH * distance / (distance + axis_distance)
        section = strip.intersection(LineString(((e, south - 24), (e, north + 24))))
        _, lower, _, upper = section.bounds
        if not lower < upper or abs(section.length - (upper - lower)) > TOLERANCE:
            raise ValueError("No continuous cross-section for interpolating the authored bed")
        fraction = min(1.0, max(0.0, (n - lower) / (upper - lower)))
        old_north = south + fraction * (north - south)
        old_depth = stage - interpolate(bed_heights, known_points, old_north)
        portion = (e - x0) / (x1 - x0)
        heights[p] = stage - ((1.0 - portion) * old_depth + portion * design_depth)
    if (min(heights.values()) < stage - MAX_DEPTH - 1e-8 or max(heights.values()) > stage + 1e-8
            or any(abs(y - stage) > 1e-8 for p, y in heights.items() if Point(p).distance(banks) <= 1e-8)):
        raise ValueError("Proposed bed went beyond the design depth or changed the bank heights")
    height_error = max(abs(heights[p] - y) for p, y in bed_heights.items())
    if height_error != 0.0:
        raise ValueError("Shared old seam heights changed")
    return {
        "seamSegmentsPreserved": len(seam),
        "seamMaxHeightErrorM": height_error,
        "verticesEnhn": [[e, heights[(e, n)], n] for e, n in points],
        "triangles": triangles,
    }


def continue_bed(opening_path, chart_path, manifest_path):
    for path, sha in ((opening_path, OPENING_SHA), (chart_path, CHART_SHA), (manifest_path, SURFACE_SHA)):
        if digest(path) != sha:
            raise ValueError(f"Unexpected pinned source: {path}")
    opening = json.loads(opening_path.read_bytes())
    chart = json.loads(chart_path.read_bytes())
    stage = opening["waterStageMNHN"]
    manifest, tiles, official = checked_surface(manifest_path)
    if manifest["stage"]["stageM"] != stage:
        raise ValueError("Surface and existing bed use a different water stage")
    bed_heights, east_points, east_segments = bed_profile(opening, "neighboring_water_end")
    _, _, west_segments = bed_profile(opening, "mapped_window_end")
    eastern = shapely.union_all(list(east_segments.values()))
    western = shapely.union_all(list(west_segments.values()))
    east_partners = matching_partners(tiles, eastern)
    west_partners = matching_partners(tiles, western)
    if ([row["id"] for row in east_partners] != [BASE_TILE, PARTNER_TILE]
            or any(abs(row["sharedBoundaryM"] - eastern.length) > TOLERANCE for row in east_partners)
            or [row["id"] for row in west_partners] != [BASE_TILE]):
        raise ValueError("Official tiles no longer share the tracked Monbijou boundary")

    entry, partner = next(pair for pair in tiles if pair[0]["id"] == PARTNER_TILE)
    x0, south, _, north = eastern.bounds
    x1 = x0 + STEP
    window = box(x0, south - 24, x1, north + 24)
    strip = partner.intersection(window)
    if strip.geom_type != "Polygon" or len(strip.interiors) or not strip.boundary.intersection(eastern).equals(eastern):
        raise ValueError("Expected one contiguous, hole-free strip on the complete East edge")
    native_columns = range(math.floor((x0 - ORIGIN[0]) / STEP), math.ceil((x1 - ORIGIN[0]) / STEP))
    rows = range(math.floor((strip.bounds[1] - ORIGIN[1]) / STEP),
                 math.ceil((strip.bounds[3] - ORIGIN[1]) / STEP))
    grid = []
    for row in rows:
        for column in native_columns:
            x, z = ORIGIN[0] + column * STEP, ORIGIN[1] + row * STEP
            cell = box(x, z, x + STEP, z + STEP)
            if cell.intersection(strip).area > TOLERANCE:
                grid.append((column, row))

    boundaries = shape(chart["constraints"]["depthArea"]["geometry"])
    axes = shape(chart["constraints"]["axis"]["geometry"])
    bridge = shape(chart["constraints"]["nearestBridge"]["geometry"])
    core = strip.intersection(axes.buffer(CORE_WIDTH / 2))
    if (core.area <= 0 or core.difference(boundaries).area > TOLERANCE or strip.intersects(bridge)):
        raise ValueError("Chart evidence does not support the proposed strip's channel core")
    banks = official.boundary.intersection(window)
    if banks.length <= 0.0:
        raise ValueError("No matching official water banks for the strip")
    mesh = build_strip_mesh(strip, banks, core, stage, x1, (bed_heights, east_points, east_segments))
    terminal = strip.intersection(LineString(((x1, south - 24), (x1, north + 24))))
    return {
        "format": "riffy-berlin-monbijou-east-continuation-1",
        "scope": "One modeled strip of river bed. The new east end and the initial west end "
                 "remain held for a further continuation. No terrain cuts or engine installation.",
        "sourceOpeningSha256": OPENING_SHA, "sourceChartSubsetSha256": CHART_SHA,
        "sourceSurfaceManifestSha256": SURFACE_SHA, "neighborMeshSha256": entry["meshSha256"],
        "chartSourceAttribution": chart["attribution"],
        "donorTile": BASE_TILE, "neighborTile": PARTNER_TILE,
        "stageMNHN": stage, "widthAlongDayzXMeter": STEP,
        "stripAreaM2": strip.area, "chartCoreAreaM2": core.area, "distanceToChartedBridgeM": strip.distance(bridge),
        "oldSeamAtDayzX": x0 - ORIGIN[0], "oldSeamMatchedLengthM": eastern.length,
        "oldSeamSegmentsPreserved": mesh["seamSegmentsPreserved"], "oldSeamMaxHeightErrorM": mesh["seamMaxHeightErrorM"],
        "nextEastSeamAtDayzX": x1 - ORIGIN[0], "nextEastSeamLengthM": terminal.length,
        "eastPartnerInventory": east_partners, "westPartnerInventory": west_partners,
        "westUnmatchedLengthM": western.length,
        "westMinimumNextAlignedStripWidthM": western.bounds[0] - (
            ORIGIN[0] + math.floor((western.bounds[0] - ORIGIN[0]) / STEP) * STEP),
        "candidateRasterCells": grid,
        "verticesEnhn": mesh["verticesEnhn"], "triangles": mesh["triangles"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("opening", "chart", "manifest", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    json_file(args.out, continue_bed(args.opening, args.chart, args.manifest))


if __name__ == "__main__":
    main()
