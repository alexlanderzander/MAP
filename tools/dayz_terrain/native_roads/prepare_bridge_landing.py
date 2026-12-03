#!/usr/bin/env python3
"""Fit the surveyed dry approach at Potsdamer Bridge to the 1 m surface model."""

import argparse
import functools
import json
import math
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon, box, shape

from measure_street_bridge import elevation, intervals, report, triangle_index
from prepare_detailnetz import geometry_parts
from prepare_potsdamer_survey import triangle_height
from prepare_street_surfaces import FRAME, MIN_FACE_AREA, OFFSET, NativeGround, digest, json_file, triangulated
from surveyed_road_heights import line_samples, raster_point, sample_dgm

AXIS = "3446063A2"
INNER_WIDTH = 8.0
OUTER_WIDTH = 11.0
BLEND_START = 13.0
BLEND_END = 16.0
LATTICE = 1
MERGE_GRADE = 0.08


class Approach:
    def __init__(self, center, axis, bridge):
        self.center = np.array(center)
        direction = np.subtract(axis.coords[-1], axis.coords[-2])
        self.along = direction / np.linalg.norm(direction)
        self.across = np.array([-self.along[1], self.along[0]])
        self.zone = self.rectangle(-4, -OUTER_WIDTH, 22, OUTER_WIDTH)
        self.deck, self.heights = triangle_index(
            [bridge["roadway"] | {"originUtm": bridge["originUtm"]}], self.zone.buffer(4)
        )
        self.deck_outline = shapely.union_all(self.deck.geometries)

    @functools.lru_cache(maxsize=4096)
    def ground_clearance(self, across, edge):
        line = LineString([self.position(edge, across), self.position(edge + BLEND_END, across)])
        segments = list(geometry_parts(line.intersection(self.dry), "LineString"))
        controls = []
        for segment in segments:
            samples = line_samples(segment, FRAME[:2])
            stations = [self.offsets(x, y)[0] for x, y in samples]
            floor = [(u, self.ground.height(x, y) + OFFSET) for u, (x, y) in zip(stations, samples)]
            controls.append((min(stations), max(stations), floor))
        return controls

    def position(self, along, across):
        return tuple(self.center + along * self.along + across * self.across)

    def offsets(self, east, north):
        shift = np.subtract([east, north], self.center)
        return float(shift @ self.along), float(shift @ self.across)

    def rectangle(self, low, left, high, right):
        return Polygon([self.position(s, t) for s, t in ((low, left), (high, left), (high, right), (low, right))])

    @functools.lru_cache(maxsize=4096)
    def edge(self, across):
        section = LineString([self.position(-7, across), self.position(5, across)])
        inside = intervals(section, self.deck_outline)
        if not inside:
            return None
        edge = section.interpolate(inside[-1][1])
        within = section.interpolate(inside[-1][1] - 0.0001)
        height = elevation(self.deck, self.heights, within, edge)
        if height is None:
            return None
        return self.offsets(edge.x, edge.y)[0], height

    def raise_surface(self, xy, original, coefficients):
        along, across = self.offsets(*xy)
        if abs(across) >= OUTER_WIDTH:
            return original
        contact = self.edge(round(across, 7))
        if contact is None:
            return original
        edge, measured = contact
        length = max(0., along - edge)
        if along < edge - 0.00001 or length >= BLEND_END:
            return original
        intercept, slope, crossfall = coefficients
        fitted = intercept + slope * along + crossfall * across
        fitted_edge = intercept + slope * edge + crossfall * across
        target = fitted + (measured - fitted_edge) * max(0., 1 - length / 6)
        merging = min(1., (BLEND_END - length) / (BLEND_END - BLEND_START))
        lateral = min(1., (OUTER_WIDTH - abs(across)) / (OUTER_WIDTH - INNER_WIDTH))
        painted = original + merging * max(0., target - original)
        # A nearby higher native terrain triangle needs a gradual rise before
        # merging onto it. Use only support points on this same dry road strip.
        relief = original
        if length > BLEND_START - 5:
            for start, finish, floor in self.ground_clearance(round(across, 7), edge):
                if start - .00001 <= along <= finish + .00001:
                    support = (height - MERGE_GRADE * (u - along) for u, height in floor if u >= along)
                    relief = max(relief, max(support, default=original))
        return float(original + lateral * (max(painted, relief) - original))


def fit_surface(approach, polygon, bdom_path, measured_height):
    a, b, c, d = approach.zone.bounds
    controls = []
    for northing in range(math.floor(b), math.ceil(d)):
        for easting in range(math.floor(a), math.ceil(c)):
            east, north = easting + 0.5, northing + 0.5
            u, v = approach.offsets(east, north)
            if 0.5 < u < 15 and abs(v) <= INNER_WIDTH and polygon.covers(Point(east, north)):
                controls.append((u, v, raster_point((east, north))))
    if len(controls) < 40:
        raise ValueError("Too few measured dry carriageway pixels to fit the bridge approach")
    (tile,) = sorted({cell[:2] for _, _, cell in controls})
    heights = sample_dgm(bdom_path, tile, {cell[2] for _, _, cell in controls})
    candidates = [(u, v, heights[cell[2]]) for u, v, cell in controls
                  if heights.get(cell[2]) is not None and abs(heights[cell[2]] - measured_height) < .75]
    samples = np.array(candidates)
    if len(samples) < 30:
        raise ValueError("Too few surface pixels close to the surveyed deck elevation")
    matrix = np.column_stack((np.ones(len(samples)), samples[:, :2]))
    coefficients, _, _, _ = np.linalg.lstsq(matrix, samples[:, 2], rcond=None)
    residuals = np.abs(matrix @ coefficients - samples[:, 2])
    inliers = residuals <= min(.22, max(.09, 3 * np.median(residuals)))
    coefficients, _, rank, _ = np.linalg.lstsq(matrix[inliers], samples[inliers, 2], rcond=None)
    if (rank != 3 or inliers.sum() < 30 or np.ptp(samples[inliers, 0]) < 8
            or np.ptp(samples[inliers, 1]) < 8 or abs(coefficients[1]) > .08 or abs(coefficients[2]) > .08):
        raise ValueError("The bridge approach plane lacks reliable longitudinal and lateral support")
    return coefficients, {
        "dryRasterPixels": len(controls),
        "filteredInliers": int(inliers.sum()),
        "p95InlierErrorM": float(np.quantile(np.abs(matrix[inliers] @ coefficients - samples[inliers, 2]), .95)),
        "interceptM": float(coefficients[0]),
        "longitudinalGrade": float(coefficients[1]),
        "crossfall": float(coefficients[2]),
    }


def refine(tile, approach, grid, coefficients):
    e, n, h = tile["originUtm"]
    points = [(e + x, n + y, h + z) for x, y, z in tile["vertices"]]
    coordinates = []
    original_faces = []
    for face in tile["faces"]:
        corners = [points[index] for index in face]
        xy = [point[:2] for point in corners]
        polygon = Polygon(xy)
        original_faces.append(polygon)
        cells = grid.query(polygon, predicate="intersects")
        if not len(cells):
            coordinates.append(corners)
            continue
        heights = [point[2] for point in corners]
        parts = [polygon.difference(approach.zone)]
        parts.extend(polygon.intersection(grid.geometries[index]) for index in sorted(cells))
        for part in parts:
            for triangle in triangulated(part):
                if Polygon(triangle).area < MIN_FACE_AREA:
                    continue
                updated = []
                for east, north in triangle:
                    base = triangle_height(xy, heights, east, north)
                    raised = approach.raise_surface((east, north), base, coefficients)
                    updated.append((east, north, raised))
                coordinates.append(updated)
    keys = sorted({(x - e, y - n, z - h) for face in coordinates for x, y, z in face})
    index = {key: i for i, key in enumerate(keys)}
    faces = [[index[(x - e, y - n, z - h)] for x, y, z in triangle] for triangle in coordinates]
    projected = [Polygon([point[:2] for point in face]) for face in coordinates]
    area = sum(face.area for face in projected)
    original_union = shapely.union_all(original_faces)
    corrected_union = shapely.union_all(projected)
    if (original_union.symmetric_difference(corrected_union).area > .002
            or abs(area - corrected_union.area) > .00001):
        raise ValueError(f"{tile['name']}: correction changed the surveyed surface area by more than 0.002 m²")
    return tile | {"vertices": keys, "faces": faces, "meshedAreaM2": area,
                   "maxTerrainOffsetErrorM": None, "elevationSource": "surveyed_bridge_landing"}


def prepare(args):
    before = report(args.roads, args.bridge, args.survey)
    (test,) = [row for row in before["tests"] if row["officialAxis"] == AXIS and row["side"] == "end"]
    before_step = test["verticalStepToDeckM"]
    if before_step is None or before_step <= .10:
        raise ValueError("No substantial A2 south landing drop was measured in this source")
    roads = json_file(args.roads)
    if digest(args.terrain) != roads["terrainSha256"]:
        raise ValueError("The bridge fit must use the editable WRP that the streets follow")
    (axis,) = geometry_parts(shape(json_file(args.survey)["axes"][AXIS]), "LineString")
    approach = Approach(test["deckEdgeUtm"], axis, json_file(args.bridge))
    road, _ = triangle_index([tile for tile in roads["tiles"] if tile["kind"] == "carriageway"], approach.zone)
    coefficients, fit = fit_surface(approach, shapely.union_all(road.geometries), args.bdom, test["deckHeightM"])
    grid = shapely.STRtree([
        approach.rectangle(s, t, s + LATTICE, min(OUTER_WIDTH, t + LATTICE))
        for s in range(-4, 22, LATTICE) for t in range(-11, 11, LATTICE)
    ])
    pavement, _ = triangle_index(roads["tiles"], approach.zone)
    approach.dry = shapely.union_all(pavement.geometries)
    patched = []
    with NativeGround(args.terrain, FRAME) as ground:
        approach.ground = ground
        for i, tile in enumerate(roads["tiles"]):
            e, n, _ = tile["originUtm"]
            if approach.zone.intersects(box(e - 48, n - 48, e + 48, n + 48)):
                roads["tiles"][i] = refine(tile, approach, grid, coefficients)
                patched.append(tile["name"])
    roads["bridgeLanding"] = {
        "axis": AXIS, "side": "end", "baseMeshSha256": digest(args.roads),
        "bdomSha256": digest(args.bdom), "beforeStepM": before_step, "fit": fit, "tiles": patched,
        "blendStartM": BLEND_START, "blendEndM": BLEND_END, "clearanceGrade": MERGE_GRADE,
    }
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(roads, file, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)
        file.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("roads", "bridge", "survey", "bdom", "terrain", "out"):
        parser.add_argument(name, type=Path)
    prepare(parser.parse_args())


if __name__ == "__main__":
    main()
