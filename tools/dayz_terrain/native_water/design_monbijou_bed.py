#!/usr/bin/env python3
"""Build a source-only bed approximation on one survey-water mesh in Berlin."""
import argparse
import hashlib
import json
from pathlib import Path

from pyogrio import raw
from pyproj import Transformer
import shapely
from shapely.geometry import Point, Polygon, box

from audit_reach_terrain import checked_surface
from native_room_fit import clip_ring
from prepare_surface import ORIGIN, polygons


CHART_SHA = "a1070d736733342a50492ada71b047a125743610daa9e7255fc9535f2b2e0f69"
SURFACE_SHA = "87361bc91e2dfd1421d6ca1dd981d20ce8a814cc04888227fd20ce6dd017cb4a"
TILE = "berlin_water_spree_monbijou_0253_0240"
ENC_DEPTH = "1F3068B5798100AA"
ENC_AXIS = "1F3068B579810014"
MAX_DEPTH_M = 2.0
DESIGN_CORE_WIDTH_M = 9.0
AREA_TOLERANCE = 1e-7


def read_chart_feature(cell, layer, lnam):
    _, _, geometries, columns = raw.read(
        cell, layer=layer, columns=["LNAM"], where=f"LNAM='{lnam}'",
    )
    if columns[0].tolist() != [lnam] or len(geometries) != 1:
        raise ValueError(f"Expected chart feature {layer} {lnam} exactly once")
    project = Transformer.from_crs(4326, 25833, always_xy=True).transform
    geometry = shapely.transform(shapely.from_wkb(geometries[0]), project, interleaved=False)
    if not geometry.is_valid:
        raise ValueError(f"Chart feature {lnam} has invalid geometry")
    return geometry


def build(manifest_path, cell):
    for path, digest in ((manifest_path, SURFACE_SHA), (cell, CHART_SHA)):
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError(f"Unexpected pinned source: {path}")
    manifest, tiles, full_water = checked_surface(manifest_path)
    entry, footprint = next(pair for pair in tiles if pair[0]["id"] == TILE)
    stage = manifest["stage"]["stageM"]
    west, south, east, north = manifest["dayzBounds"]
    crop = box(west + ORIGIN[0], south + ORIGIN[1], east + ORIGIN[0], north + ORIGIN[1])
    shore = full_water.boundary.difference(crop.boundary)
    if not footprint.intersects(shore):
        raise ValueError("Selected tile no longer meets the mapped banks")
    axis = read_chart_feature(cell, "wtwaxs", ENC_AXIS)
    chart_depth = read_chart_feature(cell, "DEPARE", ENC_DEPTH)
    bridge = read_chart_feature(cell, "bridge", "1F3068B57985000E")
    core = footprint.intersection(axis.buffer(DESIGN_CORE_WIDTH_M / 2))
    if (core.area <= 0 or core.difference(chart_depth).area > AREA_TOLERANCE
            or footprint.intersects(bridge) or core.distance(shore) <= 0):
        raise ValueError("Depth core touches a mapped bank, bridge, or uncharted area")

    regions = (core, footprint.difference(core))
    faces_xy = []
    for region in regions:
        for component in polygons(region):
            for face in shapely.constrained_delaunay_triangles(component).geoms:
                points = list(face.exterior.coords)[:-1]
                if not face.exterior.is_ccw:
                    points.reverse()
                first = points.index(min(points))
                faces_xy.append(tuple(points[first:] + points[:first]))
    vertices_xy = sorted({point for face in faces_xy for point in face})
    points = [Point(point) for point in vertices_xy]
    depths = []
    for vertex in points:
        shore_distance = vertex.distance(shore)
        core_distance = vertex.distance(core)
        depth = 0.0 if shore_distance <= 1e-8 else (
            MAX_DEPTH_M * shore_distance / (shore_distance + core_distance)
        )
        depths.append(depth)

    index = {point: i for i, point in enumerate(vertices_xy)}
    faces_xy.sort()
    triangles = [[index[point] for point in face] for face in faces_xy]
    surface_polygons = [Polygon(face) for face in faces_xy]
    merged = shapely.union_all(surface_polygons)
    changed = merged.symmetric_difference(footprint).area
    boundary_change = merged.boundary.hausdorff_distance(footprint.boundary)
    duplicated = sum(p.area for p in surface_polygons) - merged.area
    shore_vertices = [i for i, point in enumerate(points) if point.distance(shore) <= 1e-8]
    if (max(changed, abs(duplicated)) > AREA_TOLERANCE or boundary_change > 1e-8
            or not shore_vertices or any(depths[i] != 0.0 for i in shore_vertices)
            or max(depths) != MAX_DEPTH_M):
        raise ValueError("Bed changed a bank or fell outside its design-depth envelope")

    deep_polygons = []
    for face, face_ids in zip(faces_xy, triangles):
        ring = clip_ring(face, [depths[i] - 1.5 for i in face_ids])
        if len(ring) >= 3:
            deep_polygons.append(Polygon(ring))
    deep_area = shapely.union_all(deep_polygons).area
    if deep_area + AREA_TOLERANCE < core.area:
        raise ValueError("Modeled deep area does not cover the designed channel core")
    return {
        "format": "riffy-berlin-interpolated-bed-fixture-1",
        "scope": "Source only. Potential bed under a separately proposed terrain cut. "
                 "No measured elevations, WRP edits, engine placement or swimming claim.",
        "coordinates": "EPSG:25833 easting, m NHN elevation, EPSG:25833 northing",
        "sourceTile": TILE,
        "surfaceManifestSha256": SURFACE_SHA,
        "surfaceMeshSha256": entry["meshSha256"],
        "sourceAttribution": "Wasserstraßen- und Schifffahrtsverwaltung des Bundes, "
                             "IENC Spree-Oder-Wasserstraße, 2025-09-01. Georeferenced and used "
                             "as reference for an interpolated DayZ design.",
        "sourceUseTerms": "https://www.gesetze-im-internet.de/geonutzv/BJNR054700013.html",
        "chartCellSha256": CHART_SHA,
        "chartDepthAreaLnam": ENC_DEPTH,
        "chartAxisLnam": ENC_AXIS,
        "stageMNHN": stage,
        "designCoreWidthM": DESIGN_CORE_WIDTH_M,
        "designDepthRangeM": [0.0, MAX_DEPTH_M],
        "designMethod": "Use the official chart axis with a 9 m design width based on the legal "
                        "vessel maximum. Apply 2.0 m at the core as a design value. Interpolate "
                        "linearly in triangles between the core and the independently mapped banks. "
                        "The area chart and legal draft constrain the choice of design depth only.",
        "waterAreaM2": footprint.area,
        "designCoreAreaM2": core.area,
        "modeledAtLeast150CmAreaM2": deep_area,
        "floorplanMismatchAreaM2": changed,
        "boundaryMaxShiftM": boundary_change,
        "unchangedShoreVertices": len(shore_vertices),
        "bridgeDistanceM": footprint.distance(bridge),
        "verticesEnhn": [[e, stage-depths[i], n] for i, (e, n) in enumerate(vertices_xy)],
        "triangles": triangles,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--surface-manifest", type=Path, required=True)
    parser.add_argument("--enc-cell", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    candidate = build(args.surface_manifest, args.enc_cell)
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(candidate, file, indent=2, allow_nan=False)
        file.write("\n")


if __name__ == "__main__":
    main()
