#!/usr/bin/env python3
"""Audit one authored Spree bed against local triangles in the sealed Havel-25 grid."""
import argparse
from collections import defaultdict
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import struct

import shapely
from shapely.geometry import LineString, Point, Polygon, box

from audit_reach_terrain import checked_surface
from native_room_fit import affine_height, clip_ring
from prepare_surface import ORIGIN, digest, json_file, polygons


OLD_WORLD_SHA = "c8dea2478ca75cafb5ee09fb973069dc294b816cc5f0c968cb2f15118130e86b"
WORLD_BYTES = 100_627_842
GRID_SLICE_SHA = "d4b4a174673455562bccfd65b032177130a532ad0f6b8806e61adc7597e7d54d"
BED_SHA = "dd1cbbeaf15ccace3b5c7e49818423537588d9f7b40dea6dd0cf2b58984f93e5"
TOLERANCE = 1e-7
HEIGHT_TOLERANCE = 0.01
STEP = 12


@dataclass(frozen=True)
class Triangle:
    points: tuple
    polygon: Polygon

    def height(self, heights):
        return affine_height(self.points, [heights[p] for p in self.points])


def triangle(points):
    return Triangle(tuple(points), Polygon(points))


def sample_grid(path, bounds, *, world_bytes=WORLD_BYTES, slice_sha=GRID_SLICE_SHA, world_sha=OLD_WORLD_SHA):
    west, south, east, north = bounds
    col0 = math.floor((west - ORIGIN[0]) / STEP) - 1
    row0 = math.floor((south - ORIGIN[1]) / STEP) - 1
    col1 = math.ceil((east - ORIGIN[0]) / STEP) + 1
    row1 = math.ceil((north - ORIGIN[1]) / STEP) + 1
    width = col1 - col0 + 1
    stamp = hashlib.sha256(struct.pack("<4I", col0, row0, col1, row1))
    heights = {}
    with path.open("rb") as file:
        fd = file.fileno()
        header = os.pread(fd, 24, 0)
        if (os.fstat(fd).st_size != world_bytes
                or struct.unpack("<4s4If", header) != (b"1WZD", 1024, 1024, 4096, 4096, 48.0)):
            raise ValueError("Expected the sealed Berlin editable terrain format and byte length")
        stamp.update(header)
        for row in range(row0, row1 + 1):
            values = os.pread(fd, width * 4, 24 + 4 * (row * 4096 + col0))
            stamp.update(values)
            for column, y in enumerate(struct.unpack(f"<{width}f", values), col0):
                if not math.isfinite(y):
                    raise ValueError("Invalid native elevation in the sampled window")
                heights[(ORIGIN[0] + column * STEP, ORIGIN[1] + row * STEP)] = y
    if stamp.hexdigest() != slice_sha:
        raise ValueError("The sampled height bytes differ from the pinned Berlin terrain window")
    native = []
    cells = []
    for row in range(row0, row1):
        for column in range(col0, col1):
            x, z = ORIGIN[0] + column * STEP, ORIGIN[1] + row * STEP
            p, q, r, s = ((x, z), (x + STEP, z), (x, z + STEP), (x + STEP, z + STEP))
            native.extend((triangle((p, q, r)), triangle((q, s, r))))
            cells.append((column, row, box(*p, *s)))
    sample = {
        "previouslyVerifiedFullWrpSha256": world_sha,
        "sampleSha256": stamp.hexdigest(),
        "inclusiveBoundsColumnsRows": [col0, row0, col1, row1],
        "heightSamples": len(heights),
        "bytesRead": 24 + 4 * len(heights),
    }
    return heights, native, cells, sample


def model_grid(data):
    vertices = [(e, n) for e, _, n in data["verticesEnhn"]]
    heights = {(e, n): y for e, y, n in data["verticesEnhn"]}
    if len(vertices) != len(heights):
        raise ValueError("Repeated modeled bed points")
    models = [(face, face.height(heights)) for face in
              [triangle([vertices[index] for index in row]) for row in data["triangles"]]]
    return models


def footprint_changes(original, native, models, footprint):
    support = defaultdict(list)
    for face in native:
        for point in face.points:
            support[point].append(face)
    eligible = set()
    proposals = {}
    for point, incident in support.items():
        p = Point(point)
        if not footprint.covers(p):
            continue
        model_heights = [height(*point) for face, height in models if face.polygon.covers(p)]
        if not model_heights or max(model_heights) - min(model_heights) > HEIGHT_TOLERANCE:
            raise ValueError(f"Missing height or discontinuous model at {point}")
        if all(footprint.covers(face.polygon) for face in incident):
            eligible.add(point)
        target = min(min(model_heights), original[point])
        if target >= original[point]:
            continue
        reduced = struct.unpack("<f", struct.pack("<f", target))[0]
        if reduced >= original[point]:
            continue
        proposals[point] = reduced
    return proposals, eligible


def cut_stats(native, changed, full_water, crop, footprint):
    area = shapely.union_all([face.polygon for face in native if any(p in changed for p in face.points)])
    out_of_tile = area.difference(footprint)
    return {
        "loweredGridNodes": len(changed),
        "affectedOutsideFootprintM2": out_of_tile.area,
        "affectedMappedDryM2": out_of_tile.intersection(crop.difference(full_water)).area,
        "affectedAdjacentMappedWaterM2": out_of_tile.intersection(full_water).area,
        "affectedBeyondMappedWindowM2": out_of_tile.difference(crop).area,
    }


def clip_area(polygon, difference):
    ring = list(polygon.exterior.coords)[:-1]
    clipped = clip_ring(ring, [difference(*point) for point in ring])
    return Polygon(clipped) if len(clipped) >= 3 else Polygon()


def fit_stats(native, heights, models, footprint, stage):
    above, below, deep, retained, covered = 0., 0., 0., 0., 0.
    for face in native:
        terrain_y = face.height(heights)
        for model, bed_y in models:
            patch = face.polygon.intersection(model.polygon)
            if patch.area <= TOLERANCE:
                continue
            if patch.geom_type != "Polygon" or len(patch.interiors):
                raise ValueError("Expected an intersection of two convex triangle faces")
            covered += patch.area
            above += clip_area(patch, lambda e, n: terrain_y(e, n) - bed_y(e, n) - HEIGHT_TOLERANCE).area
            below += clip_area(patch, lambda e, n: bed_y(e, n) - terrain_y(e, n) - HEIGHT_TOLERANCE).area
            deep += clip_area(patch, lambda e, n: stage - 1.5 - terrain_y(e, n)).area
            deep_model = clip_area(patch, lambda e, n: stage - 1.5 - bed_y(e, n))
            if deep_model.area > TOLERANCE:
                retained += clip_area(deep_model, lambda e, n: bed_y(e, n) + HEIGHT_TOLERANCE - terrain_y(e, n)).area
    if abs(covered - footprint.area) > TOLERANCE:
        raise ValueError("Native triangle intersection failed to cover the authored model")
    return {
        "terrainAboveDesignByOver1CmM2": above,
        "terrainBelowDesignByOver1CmM2": below,
        "terrainWithin1CmOfDesignM2": covered - above - below,
        "potentialTerrainColumnAtLeast150CmM2": deep,
        "authored150CmAreaClearOfTerrainTo1CmM2": retained,
    }


def line_components(geometry):
    if geometry.geom_type == "LineString" and geometry.length > 0:
        yield geometry
    elif hasattr(geometry, "geoms"):
        for member in geometry.geoms:
            yield from line_components(member)


def seam_stats(native, original, models, boundary):
    sampled, high_parts, low_parts = [], [], []
    minimum, maximum = math.inf, -math.inf
    for face in native:
        terrain_y = face.height(original)
        for model, bed_y in models:
            seam = face.polygon.intersection(model.polygon.intersection(boundary))
            for line in line_components(seam):
                sampled.append(line)
                coordinates = list(line.coords)
                for a, b in zip(coordinates, coordinates[1:]):
                    before, after = [terrain_y(*p) - bed_y(*p) for p in (a, b)]
                    minimum = min(minimum, before, after)
                    maximum = max(maximum, before, after)
                    for sign, pieces in ((1, high_parts), (-1, low_parts)):
                        f, t = sign * before - HEIGHT_TOLERANCE, sign * after - HEIGHT_TOLERANCE
                        if max(f, t) <= 0:
                            continue
                        x, y = a, b
                        if min(f, t) < 0:
                            weight = f / (f - t)
                            split = tuple(u + (v-u)*weight for u, v in zip(a, b))
                            if f < 0:
                                x = split
                            else:
                                y = split
                        pieces.append(LineString((x, y)))
    sampled_length = shapely.union_all(sampled).length
    if abs(sampled_length - boundary.length) > 1e-6:
        raise ValueError("Boundary measurement did not cover the complete seam")
    return {
        "boundaryLengthM": boundary.length,
        "sampledBoundaryLengthM": sampled_length,
        "oldTerrainHigherByOver1CmM": shapely.union_all(high_parts).length,
        "oldTerrainLowerByOver1CmM": shapely.union_all(low_parts).length,
        "minimumOldMinusDesignM": minimum if math.isfinite(minimum) else None,
        "maximumOldMinusDesignM": maximum if math.isfinite(maximum) else None,
    }


def audit(terrain, bed, manifest):
    if digest(bed) != BED_SHA:
        raise ValueError("Expected the tracked Monbijou source bed")
    data = json.loads(bed.read_bytes())
    surface, tiles, full_water = checked_surface(manifest)
    if digest(manifest) != data["surfaceManifestSha256"]:
        raise ValueError("Source water fixture belongs to different terrain evidence")
    row, footprint = next(pair for pair in tiles if pair[0]["id"] == data["sourceTile"])
    if row["meshSha256"] != data["surfaceMeshSha256"]:
        raise ValueError("Could not match the authored mesh to its shore")
    models = model_grid(data)
    if not shapely.union_all([item[0].polygon for item in models]).equals(footprint):
        raise ValueError("Authored mesh changed the shore")
    crop = box(*[value + origin for value, origin in zip(surface["dayzBounds"], ORIGIN * 2)])
    original, native, cells, sample = sample_grid(terrain, footprint.bounds)
    proposals, eligible = footprint_changes(original, native, models, footprint)
    fixed = {point: value for point, value in proposals.items() if point in eligible}
    stage = data["stageMNHN"]
    floor = struct.unpack("<f", struct.pack("<f", stage - 2.0))[0]
    max_safe = {point: floor for point in eligible if floor < original[point]}
    cuts = {}
    for key, changed in (("current", {}), ("naiveNativeSamples", proposals), ("bankSafeNativeSamples", fixed),
                         ("maxTwoMeterBankSafeCut", max_safe)):
        cuts[key] = {**cut_stats(native, changed, full_water, crop, footprint),
                     **fit_stats(native, original | changed, models, footprint, stage)}
    active_cells = [(x, z, b) for x, z, b in cells if b.intersection(footprint).area > TOLERANCE]
    mask = shapely.union_all([b for _, _, b in active_cells])
    if not mask.covers(footprint):
        raise ValueError("Terrain hole candidate does not cover the authored bed")
    shore = footprint.boundary.intersection(full_water.boundary).difference(crop.boundary)
    window = footprint.boundary.intersection(crop.boundary)
    adjoining = footprint.boundary.difference(shore.union(window))
    return {
        "format": "riffy-berlin-monbijou-grid-feasibility-1", "sourceBedSha256": BED_SHA,
        "existingTerrainSample": sample, "areaM2": footprint.area, "stageMNHN": stage,
        "fullWrpRehashedThisRun": False,
        "windowsOrEngineTest": False, "terrainWritten": False, "cutComparisons": cuts,
        "exactMeshAgainstUnmodifiedBoundary": {
            name: seam_stats(native, original, models, region) for name, region in
            (("mappedBank", shore), ("continuationInsideMappedWater", adjoining), ("surveyWindowEdge", window))
        },
        "terrainHoleCandidate": {
            "gridColumnsRows": [[x,z] for x, z, _ in active_cells],
            "nCells": len(active_cells),
            "nCompleteWetCells": sum(footprint.covers(b) for _, _, b in active_cells),
            "requiresOriginalTerrainReproductionM2": mask.difference(footprint).area,
            "mappedDryToReproduceM2": mask.intersection(crop.difference(full_water)).area,
            "adjacentMappedWaterToReproduceM2": mask.intersection(full_water).difference(footprint).area,
            "unclassifiedOutsideWindowToReproduceM2": mask.difference(crop).area,
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("terrain", "bed", "manifest", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    json_file(args.out, audit(args.terrain, args.bed, args.manifest))


if __name__ == "__main__":
    main()
