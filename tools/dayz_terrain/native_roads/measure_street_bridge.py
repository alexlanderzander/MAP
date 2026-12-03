#!/usr/bin/env python3
"""Compare surveyed, terrain-following carriageways to a native bridge source."""

import argparse
import json
from pathlib import Path

import shapely
from shapely.geometry import Polygon, shape

from prepare_detailnetz import geometry_parts
from prepare_potsdamer_survey import triangle_height
from prepare_street_surfaces import FRAME, NativeGround, digest, json_file
from surveyed_road_heights import raster_point, sample_dgm


def triangle_index(meshes, zone):
    shapes, z = [], []
    for mesh in meshes:
        e, n, h = mesh["originUtm"]
        world = [(e + x, n + y, h + up) for x, y, up in mesh["vertices"]]
        for face in mesh["faces"]:
            points = [world[i] for i in face]
            poly = Polygon([(x, y) for x, y, _ in points])
            if zone.intersects(poly):
                shapes.append(poly)
                z.append([height for _, _, height in points])
    return shapely.STRtree(shapes), z


def intervals(axis, footprint):
    return sorted(
        sorted(axis.project(shapely.Point(*p)) for p in (segment.coords[0], segment.coords[-1]))
        for segment in geometry_parts(axis.intersection(footprint), "LineString")
        if segment.length > 0.00001
    )


def elevation(index, heights, control_point, boundary_point):
    candidates = index.query(control_point, predicate="intersects")
    if not len(candidates):
        return None
    values = [
        triangle_height(index.geometries[i].exterior.coords[:3], heights[i], boundary_point.x, boundary_point.y)
        for i in candidates
    ]
    if max(values) - min(values) > 0.0001:
        raise ValueError(f"Different surface heights at {boundary_point}")
    return values[0]


def report(roads_path, bridge_path, survey_path):
    roads = json_file(roads_path)
    if (roads["format"] != "berlin-terrain-street-meshes-1"
            or digest(bridge_path) not in roads["bridgeSourceSha256"]):
        raise ValueError("The bridge and dry street plans need to use the same masked deck")
    bridge = json_file(bridge_path)
    survey = json_file(survey_path)
    zone = shape({"type": "Polygon", "coordinates": [survey["footprint"]]}).buffer(24)
    roadway = [tile for tile in roads["tiles"] if tile["kind"] == "carriageway"]
    road_index, road_heights = triangle_index(roadway, zone)
    deck_index, deck_heights = triangle_index([bridge["roadway"] | {"originUtm": bridge["originUtm"]}], zone)
    dry_outline = shapely.union_all(road_index.geometries)
    deck_outline = shapely.union_all(deck_index.geometries)

    checks = []
    for axis_id, geometry in sorted(survey["axes"].items()):
        (axis,) = geometry_parts(shape(geometry), "LineString")
        deck = intervals(axis, deck_outline)
        surface = intervals(axis, dry_outline)
        if not deck:
            raise ValueError(f"The bridge does not carry the source axis {axis_id}")
        pairs = (
            (deck[0][0], 1, [row for row in surface if row[1] <= deck[0][0] + 0.00001]),
            (deck[-1][1], -1, [row for row in surface if row[0] >= deck[-1][1] - 0.00001]),
        )
        for at, sign, available in pairs:
            center = axis.interpolate(at)
            bridge_h = elevation(deck_index, deck_heights, axis.interpolate(at + sign * .001), center)
            road_distance = (max(end for _, end in available) if sign > 0
                             else min(start for start, _ in available)) if available else None
            road_h = None
            if road_distance is not None:
                marker = axis.interpolate(road_distance)
                road_h = elevation(road_index, road_heights, axis.interpolate(road_distance - sign * .001), marker)
            checks.append({
                "officialAxis": axis_id,
                "side": "start" if sign > 0 else "end",
                "deckEdgeUtm": [center.x, center.y],
                "deckHeightM": bridge_h,
                "horizontalGapM": abs(at - road_distance) if road_distance is not None else None,
                "nearestDryRoadHeightM": road_h,
                "verticalStepToDeckM": bridge_h - road_h if bridge_h is not None and road_h is not None else None,
            })
    return {
        "format": "berlin-street-to-surveyed-bridge-1", "world": "berlinfull",
        "streetSourceSha256": digest(roads_path), "bridgeSourceSha256": digest(bridge_path),
        "officialSurveySha256": digest(survey_path), "tests": checks, "nativeDriveTested": False,
    }


def raster_checks(seams, survey, terrain_path, dgm_path, bdom_path):
    axes = json_file(survey)["axes"]
    samples = []
    for test in seams["tests"]:
        (axis,) = geometry_parts(shape(axes[test["officialAxis"]]), "LineString")
        center = shapely.Point(test["deckEdgeUtm"])
        station = axis.project(center)
        direction = -1 if test["side"] == "start" else 1
        for metres in range(-1, 6):
            position = station + metres * direction
            if 0 <= position <= axis.length:
                marker = axis.interpolate(position)
                samples.append((test, metres, [marker.x, marker.y]))
    source_cells = [raster_point(point) for _, _, point in samples]
    (tile,) = sorted({(x, z) for x, z, _ in source_cells})
    needed = {cell for _, _, cell in source_cells}
    bare_ground = sample_dgm(dgm_path, tile, needed)
    observed_surface = sample_dgm(bdom_path, tile, needed)
    controls = []
    with NativeGround(terrain_path, FRAME) as native:
        for (test, metres, point), (_, _, cell) in zip(samples, source_cells, strict=True):
            if bare_ground.get(cell) is None or observed_surface.get(cell) is None:
                raise ValueError(f"Missing measured 1 m raster cell at {point}")
            controls.append({
                "officialAxis": test["officialAxis"],
                "side": test["side"],
                "metresOutsideDeck": metres,
                "utm": point,
                "wrpGroundM": native.height(*point),
                "dgm1M": bare_ground[cell],
                "bdomM": observed_surface[cell],
            })
    return {
        "terrainSha256": digest(terrain_path),
        "dgmArchiveSha256": digest(dgm_path),
        "bdomArchiveSha256": digest(bdom_path),
        "utmTileOrigin": tile,
        "georeferencedSamples": controls,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("roads", "bridge", "survey", "out"):
        parser.add_argument(name, type=Path)
    for name in ("terrain", "dgm", "bdom"):
        parser.add_argument("--" + name, type=Path)
    args = parser.parse_args()
    proof = report(args.roads, args.bridge, args.survey)
    raster = [args.terrain, args.dgm, args.bdom]
    if any(raster):
        if not all(raster):
            parser.error("Provide --terrain, --dgm and --bdom together")
        native_sha = json_file(args.roads)["terrainSha256"]
        if digest(args.terrain) != native_sha:
            parser.error("The design and raster comparison must use the same native terrain")
        proof["rasterControls"] = raster_checks(proof, args.survey, *raster)
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(proof, file, indent=2, allow_nan=False)
        file.write("\n")


if __name__ == "__main__":
    main()
