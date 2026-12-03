#!/usr/bin/env python3
"""Extend the modeled Monbijou riverbed up to the charted bridge footprint."""
import argparse
import json
import math
from pathlib import Path

import shapely
from pyproj import Transformer
from shapely.geometry import LineString, Polygon, box, shape

from audit_monbijou_grid import model_grid, sample_grid
from audit_reach_terrain import checked_surface
from continue_monbijou_bed import (CORE_WIDTH, MAX_DEPTH, STEP, SURFACE_SHA,
                                   TOLERANCE, bed_profile, build_strip_mesh)
from native_room_fit import clip_ring
from prepare_monbijou_connected_opening import float32_check
from prepare_monbijou_opening import reconstruct_opening
from prepare_surface import ORIGIN, digest, json_file


OPENING_SHA = "c5d7cc5c06a2a3d83a5dd77d0cb0a2d8ecea4eac864a61f1cfde626102e62c11"
CHART_SITE_SHA = "5b6707ebbed2c3f2dc6d6c4d2fdf10b9dacbd10d62b79f1972b5b402e511ec39"
CHART_CELL_SHA = "a1070d736733342a50492ada71b047a125743610daa9e7255fc9535f2b2e0f69"
HAVEL26_WRP_SHA = "acab894b9a6e6bdb2ad1d2dc63e225a0fd4914e2fdefb985f1bbe2464c91e19a"
HAVEL26_APPROACH_GRID_SHA = "08c86801132c3b26d8e31ddefab2abe5c07aa0231fffa6dbb0cc6ed434c80fb8"


def chart_features(report_path, cell_path):
    report = json.loads(report_path.read_bytes())
    if report["source"] != cell_path.name:
        raise ValueError("The chart extraction names a different IENC cell")
    feature_ids = {"bridge": "1F3068B57985000E", "wtwaxs": "1F3068B579810014",
                   "DEPARE": "1F3068B5798100AA"}
    project = Transformer.from_crs(4326, 25833, always_xy=True).transform
    projected = {}
    for layer, feature_id in feature_ids.items():
        feature, = [row for row in report["objects"]
                    if row["layer"] == layer and row["properties"]["LNAM"] == feature_id]
        if layer == "DEPARE" and (feature["properties"]["DRVAL1"], feature["properties"]["DRVAL2"]) != (0, MAX_DEPTH):
            raise ValueError("Chart depth class differs from the modeled depth range")
        geometry = shapely.transform(shape(feature["exactWGS84"]), project, interleaved=False)
        if geometry.is_empty or not geometry.is_valid:
            raise ValueError(f"Invalid projected chart geometry for {feature_id}")
        projected[layer] = geometry
    return projected


def reconstruct(terrain, geometry, strip, water, seams, banks, cells, stage):
    original, faces, grid, sample = sample_grid(terrain, strip.bounds, world_bytes=100_693_577,
                                                slice_sha=HAVEL26_APPROACH_GRID_SHA,
                                                world_sha=HAVEL26_WRP_SHA)
    chosen = [entry["columnSouthRow"] for entry in cells]
    selected = set(map(tuple, chosen))
    active = [(i, box_) for i, (column, row, box_) in enumerate(grid) if (column, row) in selected]
    native = [(tuple(grid[i][:2]), face, face.height(original))
              for i, _ in active for face in faces[2*i:2*i+2]]
    mask = shapely.union_all([cell for _, cell in active])
    if len(active) != len(chosen) or strip.difference(mask).area > TOLERANCE:
        raise ValueError("The Havel-26 terrain sample does not cover every proposed cell")
    models = model_grid(geometry)
    result = reconstruct_opening(native, models, chosen, mask, strip, water, mask,
                                 boundaries=(banks, seams))
    dry_area = sum(cell["mappedDryToPreserveM2"] for cell in cells)
    if abs(result["restoredMappedDryTerrainM2"] - dry_area) > TOLERANCE:
        raise ValueError("Original dry terrain was lost in the raster reconstruction")

    depth_areas = []
    for face, height in models:
        ring = clip_ring(face.points, [stage - height(*point) - 1.5 for point in face.points])
        if len(ring) >= 3:
            depth_areas.append(Polygon(ring))
    deep = shapely.union_all(depth_areas)
    west, south, east, north = strip.bounds
    ends = [LineString(((x, south), (x, north))) for x in (west, east)]
    if deep.geom_type != "Polygon" or any(deep.intersection(end).length <= TOLERANCE for end in ends):
        raise ValueError("The modeled swimming-depth area does not connect both ends of the approach")
    return {"terrainSample": sample, "connectedModeledDepthAtLeast150CmM2": deep.area,
            "float32PlacementSimulation": float32_check(result["cells"]), **result}


def approach(opening_path, chart_site, chart_cell, manifest_path, terrain_path):
    pins = {"opening": (opening_path, OPENING_SHA), "chartExtraction": (chart_site, CHART_SITE_SHA),
            "chartCell": (chart_cell, CHART_CELL_SHA), "surfaceManifest": (manifest_path, SURFACE_SHA)}
    for path, expected in pins.values():
        if digest(path) != expected:
            raise ValueError(f"Unexpected source bytes: {path}")
    opening = json.loads(opening_path.read_bytes())
    manifest, _, water = checked_surface(manifest_path)
    stage = opening["waterStageMNHN"]
    if manifest["stage"]["stageM"] != stage:
        raise ValueError("The surveyed shoreline and existing opening differ in water stage")
    chart = chart_features(chart_site, chart_cell)
    profile = bed_profile(opening, "neighboring_water_end")
    seam = shapely.union_all(list(profile[2].values()))
    west = seam.bounds[0]
    _, south, limit, north = water.bounds
    axis = chart["wtwaxs"].buffer(CORE_WIDTH / 2)
    bridge = chart["bridge"]
    # Keep whole raster columns and their original mapped dry terrain together.
    # The first column whose wet area meets the bridge belongs to a crossing check.
    east = west + STEP
    while east <= limit and not water.intersection(box(east - STEP, south, east, north)).intersects(bridge):
        east += STEP
    if east > limit or east == west + STEP:
        raise ValueError("No charted crossing follows a nonempty raster-aligned approach")
    east -= STEP
    window = box(west, south, east, north)
    strip = water.intersection(window)
    terminal = strip.intersection(LineString(((east, south), (east, north))))
    core = strip.intersection(axis)
    if (strip.geom_type != "Polygon" or strip.interiors or terminal.geom_type != "LineString"
            or not strip.boundary.intersection(seam).equals(seam) or core.geom_type != "Polygon"
            or core.difference(chart["DEPARE"]).area > TOLERANCE):
        raise ValueError("The approach no longer has the verified connected wet footprint and chart core")
    banks = strip.boundary.difference(seam.union(terminal))
    mesh = build_strip_mesh(strip, banks, core, stage, east, profile)

    cells = []
    _, row_min, _, row_max = strip.bounds
    for column in range(round((west - ORIGIN[0]) / STEP), round((east - ORIGIN[0]) / STEP)):
        for row in range(math.floor((row_min - ORIGIN[1]) / STEP), math.ceil((row_max - ORIGIN[1]) / STEP)):
            x, z = ORIGIN[0] + column * STEP, ORIGIN[1] + row * STEP
            cell = box(x, z, x + STEP, z + STEP)
            area = cell.intersection(strip).area
            if area > TOLERANCE:
                cells.append({"columnSouthRow": [column, row], "bedM2": area,
                              "mappedDryToPreserveM2": cell.difference(water).area})
    if abs(sum(cell["bedM2"] for cell in cells) - strip.area) > TOLERANCE:
        raise ValueError("The raster cell allocation does not reproduce the approach area")
    reconstruction = reconstruct(terrain_path, mesh, strip, water,
                                 seam.union(terminal), banks, cells, stage)
    return {"format": "riffy-berlin-monbijou-east-bridge-approach-1",
            "scope": "Modeled source bed up to the charted bridge approach. Bridge crossing and engine validation pending.",
            "pinnedSha256": {name: sha for name, (_, sha) in pins.items()},
            "sourceAttribution": "Wasserstraßen- und Schifffahrtsverwaltung des Bundes, IENC Spree-Oder-Wasserstraße, 2025-09-01",
            "stageMNHN": stage, "designDepthRangeM": [0, MAX_DEPTH],
            "startDayzX": west - ORIGIN[0], "endDayzX": east - ORIGIN[0], "newBedAreaM2": strip.area,
            "chartedCoreAreaM2": core.area, "clearanceToChartedBridgeM": strip.distance(bridge),
            "newTerminalLengthM": terminal.length, "cellAllocation": cells,
            "terrainReconstruction": reconstruction, **mesh}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("opening", "chart-site", "chart-cell", "manifest", "terrain", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    json_file(args.out, approach(args.opening, args.chart_site, args.chart_cell, args.manifest, args.terrain))


if __name__ == "__main__":
    main()
