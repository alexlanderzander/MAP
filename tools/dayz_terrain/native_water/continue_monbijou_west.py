#!/usr/bin/env python3
"""Build a modeled west bed strip on the verified Geoportal Berlin shoreline."""
import argparse
import json
import math
from pathlib import Path

import shapely
from shapely.geometry import LineString, box, shape

from audit_reach_terrain import checked_surface
from continue_monbijou_bed import (BASE_TILE, CORE_WIDTH, OPENING_SHA, SURFACE_SHA, TOLERANCE,
                                   bed_profile, build_strip_mesh, matching_partners)
from prepare_surface import GRID, ORIGIN, digest, json_file


CONSTRAINTS_SHA = "686284335c1435c047ef32ce9dcd2f0220f85df1133ad9177856d8d37cd0a82f"
HYDROLOGY_SHA = "b7c67257698ebf66a1224b825b4045dbcbe2156929cb718237aa4d54a48dffcc"
STEP = 12.0


def west_source(opening_path, chart_path, manifest_path):
    for path, sha in ((opening_path, OPENING_SHA), (chart_path, CONSTRAINTS_SHA),
                      (manifest_path, SURFACE_SHA)):
        if digest(path) != sha:
            raise ValueError(f"Unexpected pinned source: {path}")
    opening = json.loads(opening_path.read_bytes())
    source = json.loads(chart_path.read_bytes())
    manifest, tiles, official = checked_surface(manifest_path)
    stage = opening["waterStageMNHN"]
    if (source["verifiedHydrologySha256"] != HYDROLOGY_SHA
            or manifest["sourceSha256"]["hydrology"] != HYDROLOGY_SHA
            or manifest["stage"]["stageM"] != stage):
        raise ValueError("The adjacent bank is based on a different official source or water stage")
    raw_strip = shape(source["rawWaterPolygon"])
    strip = shape(source["sourceWaterPolygon"])
    if (strip.geom_type != "Polygon" or len(strip.interiors)
            or not shapely.set_precision(raw_strip, GRID).equals(strip)
            or strip.intersection(official).area > TOLERANCE):
        raise ValueError("Official continuation lost its footprint or overlaps the existing pilot")
    profile = bed_profile(opening, "mapped_window_end")
    seam = shapely.union_all(list(profile[2].values()))
    x0, south, _, north = seam.bounds
    partners = matching_partners(tiles, seam)
    if (partners != [{"id": BASE_TILE, "sharedBoundaryM": seam.length}]
            or not strip.intersection(official).equals(seam)
            or not strip.boundary.intersection(seam).equals(seam)):
        raise ValueError("The official adjacent bank does not reproduce the full 1:1 window seam")
    west, low, east, high = source["westernClipBoundsEpsg25833"]
    if east != x0 or west != ORIGIN[0] + math.floor((x0 - ORIGIN[0]) / STEP) * STEP:
        raise ValueError("The strip does not end at the next west-aligned heightfield line")
    terminal = strip.intersection(LineString(((west, low), (west, high))))
    banks = strip.boundary.difference(seam.union(terminal))
    if banks.length <= 0 or terminal.length <= 0:
        raise ValueError("The western official strip has no continuous banks or terminal")

    constraints = source["chartConstraints"]
    depth_area = shape(constraints["depthArea"]["geometry"])
    axis = shape(constraints["axis"]["geometry"])
    bridge = shape(constraints["nearestBridge"]["geometry"])
    core = strip.intersection(axis.buffer(CORE_WIDTH / 2))
    if core.area <= 0 or core.difference(depth_area).area > TOLERANCE or strip.intersects(bridge):
        raise ValueError("Chart evidence does not support the proposed strip's channel core")
    mesh = build_strip_mesh(strip, banks, core, stage, west, profile)

    column = math.floor((west - ORIGIN[0]) / STEP)
    active = []
    for row in range(math.floor((strip.bounds[1] - ORIGIN[1]) / STEP),
                     math.ceil((strip.bounds[3] - ORIGIN[1]) / STEP)):
        e, n = ORIGIN[0] + column * STEP, ORIGIN[1] + row * STEP
        cell = box(e, n, e + STEP, n + STEP)
        contribution = cell.intersection(strip).area
        if contribution > TOLERANCE:
            active.append(((column, row), cell, contribution))
    prior = {tuple(cell["gridColumnSouthRow"]) for cell in opening["cells"]}
    reused = [indices for indices, _, _ in active if indices in prior]
    additional = [(indices, cell, area) for indices, cell, area in active if indices not in prior]
    known_water = official.union(strip)
    return {
        "format": "riffy-berlin-monbijou-west-continuation-1",
        "scope": "One modeled strip of river bed using a newly clipped official contour. "
                 "The farther west end remains held. No terrain cuts or engine installation.",
        "sourceOpeningSha256": OPENING_SHA, "sourceConstraintsSha256": CONSTRAINTS_SHA,
        "sourceSurfaceManifestSha256": SURFACE_SHA, "officialHydrologySha256": HYDROLOGY_SHA,
        "officialWaterFeature": source["officialWaterFeature"],
        "chartSourceAttribution": source["chartAttribution"],
        "officialAttribution": source["officialAttribution"],
        "donorTile": BASE_TILE, "shorelineGridM": GRID, "stageMNHN": stage,
        "widthAlongDayzXMeter": x0 - west, "stripAreaM2": strip.area,
        "chartCoreAreaM2": core.area, "distanceToChartedBridgeM": strip.distance(bridge),
        "oldSeamAtDayzX": x0 - ORIGIN[0], "oldSeamMatchedLengthM": seam.length,
        "nextWestSeamAtDayzX": west - ORIGIN[0], "nextWestSeamLengthM": terminal.length,
        "oldSeamSouthernNorthernDayzZ": [south - ORIGIN[1], north - ORIGIN[1]],
        "reusableCandidateRasterCells": reused,
        "newCandidateRasterCells": [{"columnSouthRow": indices, "stripWaterAreaM2": area,
                                     "preserveMappedDryM2": cell.difference(known_water).area}
                                    for indices, cell, area in additional],
        **mesh,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("opening", "constraints", "manifest", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    json_file(args.out, west_source(args.opening, args.constraints, args.manifest))


if __name__ == "__main__":
    main()
