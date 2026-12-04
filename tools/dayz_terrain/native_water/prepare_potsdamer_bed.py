#!/usr/bin/env python3
"""Reconstruct the Potsdamer canal test bed within the official water outline."""

import argparse
import json
from pathlib import Path
import struct

import shapely
from pyproj import Transformer
from shapely.geometry import Point, Polygon, box, shape

from audit_monbijou_grid import model_grid, sample_grid
from audit_reach_terrain import checked_surface
from prepare_monbijou_connected_opening import float32_check
from prepare_monbijou_opening import reconstruct_opening
from prepare_surface import ORIGIN, digest, json_file, polygons


PINS = {
    "surface": "131dc83c11b20791edfe5af2d622298f09fdf6adb5e83ecc7b79500262fa49e4",
    "chart": "e89836b7c8a44806fadea542b5bdac78c9fa030882d93880ef57b3d2aec436b2",
    "chart_site": "127fcaebbe280b872707d6f32920450bd9f5acc915d81a402ae85b8f66d701a1",
    "bridge": "14c1ed28fda66b0152e1262ce0f5b397b912502251f44fdc4e7544c147993671",
    "gauge": "5e55c8b120ae59914d8bc91f42417a1a587feb0ae488e6c5fb3d36101fa7a6e1",
    "historical": "5873558d8815da2817f1a3030e44b9a6b27ad64fcc2b40a7c62ca15e52cb639e",
}
WRP_SHA = "acab894b9a6e6bdb2ad1d2dc63e225a0fd4914e2fdefb985f1bbe2464c91e19a"
GRID_SHA = "78182fd9b265c9c6850025a70c00a1f0619ea92dcab4261b4bc0769217342c7b"
FEATURES = {"bridge": "1F3068B575440033", "wtwaxs": "1F3068B575410092", "DEPARE": "1F3068B575420012"}
TOLERANCE = 1e-7
STAGE = 32.03
MEAN_LOW = 31.99
CHART_DEPTH_CLASS_M = 1.4
CORE_WIDTH_M = 12.0
SHORE_DEPTH_M = .01


def chart_features(path, chart_path):
    site = json.loads(path.read_bytes())
    if site["source"] != chart_path.name:
        raise ValueError("The chart extraction names a different IENC cell")
    project = Transformer.from_crs(4326, 25833, always_xy=True).transform
    projected = {}
    for layer, feature_id in FEATURES.items():
        feature, = [row for row in site["objects"]
                    if row["layer"] == layer and row["properties"]["LNAM"] == feature_id]
        props = feature["properties"]
        geometry = shapely.transform(shape(feature["exactWGS84"]), project, interleaved=False)
        if geometry.is_empty or not geometry.is_valid:
            raise ValueError(f"Invalid projected chart feature {feature_id}")
        projected[layer] = (geometry, props)
    return projected


def bed_mesh(water, core, banks):
    edges = shapely.union_all([water.boundary, core.boundary])
    faces = []
    for piece in shapely.get_parts(shapely.polygonize(shapely.get_parts(edges))):
        if water.covers(piece.representative_point()):
            for part in polygons(piece):
                for face in shapely.constrained_delaunay_triangles(part).geoms:
                    outline = list(face.exterior.coords)[:-1]
                    if not face.exterior.is_ccw:
                        outline.reverse()
                    first = outline.index(min(outline))
                    faces.append(tuple(outline[first:] + outline[:first]))
    faces.sort()
    face_polys = [Polygon(face) for face in faces]
    if (shapely.union_all(face_polys).symmetric_difference(water).area > TOLERANCE
            or abs(sum(part.area for part in face_polys) - water.area) > TOLERANCE):
        raise ValueError("The bed mesh has a gap, overlap or changed official banks")
    interior_height = MEAN_LOW - CHART_DEPTH_CLASS_M
    full_depth = STAGE - interior_height
    vertices = sorted({point for face in faces for point in face})
    indices = {point: index for index, point in enumerate(vertices)}
    projected = []
    for point in vertices:
        position = Point(point)
        bank_distance = position.distance(banks)
        core_distance = position.distance(core)
        if bank_distance <= TOLERANCE:
            height = STAGE - SHORE_DEPTH_M
        elif core_distance <= TOLERANCE:
            height = interior_height
        else:
            height = STAGE - (SHORE_DEPTH_M + (full_depth - SHORE_DEPTH_M)
                              * bank_distance / (bank_distance + core_distance))
        projected.append([point[0], height, point[1]])
    return {"verticesEnhn": projected, "triangles": [[indices[point] for point in face] for face in faces]}


def restore_old_cut(ground, native_faces, historical):
    original = ground.copy()
    restored = []
    for node in historical["authoredNodes"]:
        e, n = node["x"] + ORIGIN[0], node["z"] + ORIGIN[1]
        if original[e, n] != node["currentM"]:
            raise ValueError("The old pilot terrain patch differs from its verified Havel-26 float32 values")
        height32 = struct.unpack("<f", struct.pack("<f", node["sourceM"]))[0]
        ground[e, n] = height32
        restored.append({"dayzXZ": [node["x"], node["z"]], "before": original[e, n], "after": height32})
    altered = {point for point in ground if original[point] != ground[point]}
    if len(altered) != 7:
        raise ValueError("The former trial must restore exactly seven source nodes")
    affected = shapely.union_all([face.polygon for face in native_faces if altered.intersection(face.points)])
    return restored, affected


def build(args):
    for name, expected in PINS.items():
        if digest(getattr(args, name)) != expected:
            raise ValueError(f"Unverified {name} input")
    manifest, _, water = checked_surface(args.surface)
    if manifest["stage"]["stageM"] != STAGE:
        raise ValueError("Wet surface does not use the documented Zoo mean level")
    window = box(*[value + offset for value, offset in zip(manifest["dayzBounds"], ORIGIN * 2)])
    ends = water.boundary.intersection(window.boundary)
    banks = water.boundary.difference(window.boundary)
    chart = chart_features(args.chart_site, args.chart)
    bridge_outline, bridge_props = chart["bridge"]
    depth_zone, depth_props = chart["DEPARE"]
    axis, _ = chart["wtwaxs"]
    core = water.intersection(axis.buffer(CORE_WIDTH_M / 2))
    if ((depth_props["DRVAL1"], depth_props["DRVAL2"]) != (0, CHART_DEPTH_CLASS_M)
            or CORE_WIDTH_M >= bridge_props["HORCLR"] or core.geom_type != "Polygon"
            or core.distance(banks) <= 0 or core.difference(depth_zone).area > TOLERANCE):
        raise ValueError("The planned core needs a continuous, supported navigational corridor")
    survey = json.loads(args.bridge.read_bytes())
    bridge_deck = Polygon(survey["footprint"])
    abutments = shapely.union_all([shape(record["geometry"]) for record in survey["abutments"]])
    crossing = axis.intersection(bridge_outline).intersection(water)
    if abutments.intersection(water).length > TOLERANCE or crossing.length <= 0 or core.intersection(bridge_deck).area <= 0:
        raise ValueError("The water surface crosses a mapped abutment or lost the mapped deck crossing")
    mesh = bed_mesh(water, core, banks)

    ground, faces, cells, sample = sample_grid(args.terrain, water.bounds, world_bytes=100_693_577,
                                               slice_sha=GRID_SHA, world_sha=WRP_SHA)
    edits, affected = restore_old_cut(ground, faces, json.loads(args.historical.read_bytes()))
    active = [(i, cell) for i, (_, _, cell) in enumerate(cells) if cell.intersection(water).area > TOLERANCE]
    chosen = [list(cells[i][:2]) for i, _ in active]
    native = [(tuple(cells[i][:2]), face, face.height(ground))
              for i, _ in active for face in faces[2*i:2*i+2]]
    mask = shapely.union_all([cell for _, cell in active])
    reconstruction = reconstruct_opening(native, model_grid(mesh), chosen, mask, water, water, window,
                                           boundaries=(banks, ends))
    return {
        "format": "riffy-berlin-landwehr-potsdamer-modeled-bed-1",
        "scope": "Editable source proposal. The bed profile is modeled. Native terrain edits, bridge traversal and swimming are pending.",
        "pinnedSha256": PINS, "terrainSample": sample, "stageMNHN": STAGE, "modelReferenceLowMNHN": MEAN_LOW,
        "shoreSoilDepthM": SHORE_DEPTH_M, "chartDepthClassM": [0, CHART_DEPTH_CLASS_M],
        "modeledCoreFloorMNHN": round(MEAN_LOW - CHART_DEPTH_CLASS_M, 2),
        "modeledCoreDepthM": round(STAGE - MEAN_LOW + CHART_DEPTH_CLASS_M, 2),
        "coreWidthM": CORE_WIDTH_M, "coreAreaM2": core.area,
        "bridgeUnderpass": {"officialBridgeId": survey["officialBridgeId"],
                            "chartAxisCrossingM": crossing.length, "chartHorizontalClearanceM": bridge_props["HORCLR"],
                            "mappedWetDeckOverlapM2": water.intersection(bridge_deck).area,
                            "coreMinimumAbutmentClearanceM": core.distance(abutments)},
        "oldTrialRestoration": {"heightEdits": edits, "affectedAreaM2": affected.area,
                                "dryAreaRestoredM2": affected.difference(water).area,
                                "affectedDryAreaUnderDeckM2": affected.difference(water).intersection(bridge_deck).area,
                                "abutmentSupportLineToRetestM": abutments.intersection(affected).length},
        "float32PlacementSimulation": float32_check(reconstruction["cells"]),
        **reconstruction, **mesh,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in (*PINS, "terrain", "out"):
        parser.add_argument("--" + name.replace("_", "-"), type=Path, required=True)
    args = parser.parse_args()
    json_file(args.out, build(args))


if __name__ == "__main__":
    main()
