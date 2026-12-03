#!/usr/bin/env python3
"""Build a source-only bed and original-terrain restoration for one Spree opening."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

import shapely
from shapely.geometry import LineString, Polygon, box

from audit_monbijou_grid import BED_SHA, model_grid, sample_grid
from audit_reach_terrain import checked_surface
from prepare_surface import ORIGIN, digest, json_file


GRID_PROOF_SHA = "4d350dc9760fe5de5644ee1f9f2cd8d2543c66ed82b5d85ee1cf91c0a137134d"
TOLERANCE = 1e-7
PRISM_FACES = ((0, 1, 2), (5, 4, 3), (1, 0, 3, 4), (2, 1, 4, 5), (0, 2, 5, 3))


def prism_volume(vertices, base):
    directions = Counter()
    count = len(vertices)
    points = tuple(vertices) + tuple((e, n, base) for e, n, _ in vertices)
    if count != 3 or any(point[2] <= base for point in vertices):
        raise ValueError("A collision prism has no solid thickness")
    signed = 0.0
    ox, on, oh = points[0]
    for face in PRISM_FACES:
        directions.update(zip(face, face[1:] + face[:1]))
        local = [(points[i][0] - ox, points[i][1] - on, points[i][2] - oh) for i in face]
        a = local[0]
        for b, c in zip(local[1:], local[2:]):
            signed += (a[0] * (b[1] * c[2] - b[2] * c[1])
                       + a[1] * (b[2] * c[0] - b[0] * c[2])
                       + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6
    area = Polygon([(e, n) for e, n, _ in vertices]).area
    volume = area * sum(point[2] - base for point in vertices) / 3
    if (any(count != 1 or directions[b, a] != 1 for (a, b), count in directions.items())
            or volume <= 0 or abs(signed - volume) > TOLERANCE):
        raise ValueError("A collision prism has open faces, incorrect winding or invalid volume")
    return volume


def one_parent(index, point):
    candidates = index.query(point, predicate="within").tolist()
    if len(candidates) != 1:
        raise ValueError("A subdivided face has ambiguous planar support")
    return candidates[0]


def subdivide(native, modeled, mask):
    native_index = shapely.STRtree([face.polygon for _, face, _ in native])
    model_index = shapely.STRtree([face.polygon for face, _ in modeled])
    linework = shapely.union_all([face.boundary for face in native_index.geometries]
                                 + [face.boundary for face in model_index.geometries])
    planar = shapely.get_parts(shapely.polygonize(shapely.get_parts(linework)))
    facets = []
    for area in planar:
        representative = area.representative_point()
        if not mask.covers(representative):
            continue
        native_parent = one_parent(native_index, representative)
        cell, old_face, old_height = native[native_parent]
        candidate = model_index.query(representative, predicate="within").tolist()
        if len(candidate) > 1:
            raise ValueError("More than one authored bed facet owns an area")
        role = "restored_original"
        support, elevation = old_face, old_height
        if candidate:
            support, elevation = modeled[candidate[0]]
            role = "authored_interpolated_bed"
        if (area.difference(old_face.polygon).area > TOLERANCE
                or area.difference(support.polygon).area > TOLERANCE):
            raise ValueError("An output polygon crossed its source height plane")
        for tri in shapely.constrained_delaunay_triangles(area).geoms:
            points = list(tri.exterior.coords)[:-1]
            if not tri.exterior.is_ccw:
                points.reverse()
            first = points.index(min(points))
            xy = tuple(points[first:] + points[:first])
            heights = tuple(elevation(e, n) for e, n in xy)
            facets.append((cell, role, xy, heights))
    return sorted(facets)


def audit_edges(facets, mask, footprint, mapped_banks, window_edge, native):
    planar_edges = defaultdict(list)
    for cell, role, xy, heights in facets:
        for i, a in enumerate(xy):
            j = (i + 1) % 3
            b = xy[j]
            ends = tuple(sorted((a, b)))
            values = dict(zip((a, b), (heights[i], heights[j])))
            planar_edges[ends].append((role, values))
    old_index = shapely.STRtree([face.polygon for _, face, _ in native])
    outer_edges = []
    restored_edges, steps = [], []
    continuous_error = 0.0
    for (a, b), faces in planar_edges.items():
        edge = LineString((a, b))
        if len(faces) == 1:
            outer_edges.append(edge)
            role, values = faces[0]
            covering = old_index.query(edge.interpolate(0.5, normalized=True), predicate="covered_by")
            old = native[covering[0]][2] if len(covering) else None
            if old is None:
                raise ValueError("An exterior edge lacks the original terrain height")
            if role == "restored_original":
                restored_edges.append(edge)
                continuous_error = max(continuous_error, *(abs(values[p] - old(*p)) for p in (a, b)))
                continue
            other = {p: old(*p) for p in (a, b)}
        elif len(faces) == 2:
            (role, values), (other_role, other) = faces
            if role == other_role:
                continuous_error = max(continuous_error, *(abs(values[p] - other[p]) for p in (a, b)))
                continue
            if role == "restored_original":
                values, other = other, values
        else:
            raise ValueError("A planar mesh edge has more than two incident triangles")
        # Every height break must lie on the audited boundary of the authored tile.
        probes = [edge.interpolate(fraction, normalized=True) for fraction in (0.0, 0.5, 1.0)]
        if max(point.distance(footprint.boundary) for point in probes) > 1e-8:
            raise ValueError("A height step escaped the authored boundary")
        if min(other[p] - values[p] for p in (a, b)) <= 0.0:
            raise ValueError("The opening profile crossed the original terrain on a height step")
        role = ("mapped_bank" if max(point.distance(mapped_banks) for point in probes) <= 1e-8
                else "mapped_window_end" if max(point.distance(window_edge) for point in probes) <= 1e-8
                else "neighboring_water_end")
        steps.append({
            "role": role,
            "endsDayzXZ": [[e - ORIGIN[0], n - ORIGIN[1]] for e, n in (a, b)],
            "bedHeightMNHN": [values[p] for p in (a, b)],
            "originalHeightMNHN": [other[p] for p in (a, b)],
            "lengthM": edge.length,
        })
    exterior = shapely.union_all(outer_edges)
    if (abs(exterior.length - mask.boundary.length) > TOLERANCE
            or exterior.hausdorff_distance(mask.boundary) > TOLERANCE
            or continuous_error > TOLERANCE):
        raise ValueError("The opening boundary or a retained-terrain seam changed")
    return {
        "outerMaskBoundaryM": exterior.length,
        "outerOriginalTerrainContinuousM": shapely.union_all(restored_edges).length,
        "maxErrorOnContinuousSeamsM": continuous_error,
        "explicitHeightSteps": steps,
    }


def reconstruct_opening(native, models, chosen, mask, footprint, full_water, crop, boundaries=None):
    """Match the authored triangles to the exact original terrain outside the water."""
    facets = subdivide(native, models, mask)
    by_role = defaultdict(list)
    base = min(y for _, _, _, heights in facets for y in heights) - 0.25
    by_cell = defaultdict(list)
    for cell, role, xy, heights in facets:
        poly = Polygon(xy)
        by_role[role].append(poly)
        positions = [(e - ORIGIN[0], n - ORIGIN[1], y) for (e, n), y in zip(xy, heights)]
        volume = prism_volume(positions, base)
        by_cell[cell].append({"role": role, "topVertices": positions, "colliderVolumeM3": volume})
    restored = shapely.union_all(by_role["restored_original"])
    carved = shapely.union_all(by_role["authored_interpolated_bed"])
    if (restored.symmetric_difference(mask.difference(footprint)).area > TOLERANCE
            or carved.symmetric_difference(footprint).area > TOLERANCE
            or restored.intersection(carved).area > TOLERANCE
            or abs(sum(f.area for pieces in by_role.values() for f in pieces) - mask.area) > TOLERANCE):
        raise ValueError("Opening faces overlap, leave gaps or shift the water outline")

    if boundaries is None:
        banks = footprint.boundary.intersection(full_water.boundary).difference(crop.boundary)
        cut_window = footprint.boundary.intersection(crop.boundary)
    else:
        banks, cut_window = boundaries
    seams = audit_edges(facets, mask, footprint, banks, cut_window, native)
    lengths = defaultdict(float)
    for step in seams["explicitHeightSteps"]:
        lengths[step["role"]] += step["lengthM"]
    expected_lengths = {
        "mapped_bank": banks.length,
        "mapped_window_end": cut_window.length,
        "neighboring_water_end": footprint.boundary.length - banks.length - cut_window.length,
    }
    if any(abs(lengths[role] - target) > TOLERANCE for role, target in expected_lengths.items()):
        raise ValueError("The reconstructed bank or wet seam differs from the original classification")
    return {
        "bedAreaM2": carved.area,
        "restoredOriginalTerrainM2": restored.area,
        "restoredMappedDryTerrainM2": restored.intersection(crop.difference(full_water)).area,
        "restoredBeyondWindowM2": restored.difference(crop).area,
        "overlapAreaM2": restored.intersection(carved).area,
        "holeMaskAreaM2": mask.area,
        "topTriangleCounts": {role: len(parts) for role, parts in by_role.items()},
        "supportingPrisms": {
            "baseElevationMNHN": base,
            "vertexOrder": "Indices 0–2 are the listed top vertices. Indices 3–5 have the same x/z and the common base elevation.",
            "outwardFaces": PRISM_FACES,
            "count": len(facets),
            "maxPer12mCell": max(len(part) for part in by_cell.values()),
        },
        "reconstructionSeams": {**seams, "stepsLengthByRoleM": lengths},
        "cells": [{"gridColumnSouthRow": indices, "triangles": by_cell[tuple(indices)]} for indices in chosen],
    }


def build(terrain, bed, manifest, grid_proof):
    if digest(bed) != BED_SHA or digest(grid_proof) != GRID_PROOF_SHA:
        raise ValueError("Expected the pinned bed and prior 22-cell preflight")
    source = json.loads(bed.read_bytes())
    proof = json.loads(grid_proof.read_bytes())
    if digest(manifest) != source["surfaceManifestSha256"]:
        raise ValueError("Wrong official shoreline fixture")
    surface, tiles, full_water = checked_surface(manifest)
    entry, footprint = next(pair for pair in tiles if pair[0]["id"] == source["sourceTile"])
    if entry["meshSha256"] != source["surfaceMeshSha256"]:
        raise ValueError("Surface fixture and authored bed disagree")
    old_heights, original, cells, sample = sample_grid(terrain, footprint.bounds)
    if sample != proof["existingTerrainSample"]:
        raise ValueError("The opening uses a different Havel terrain height sample")
    active = [(i, cell_box) for i, (_, _, cell_box) in enumerate(cells)
              if cell_box.intersection(footprint).area > TOLERANCE]
    chosen = [list(cells[i][:2]) for i, _ in active]
    if chosen != proof["terrainHoleCandidate"]["gridColumnsRows"]:
        raise ValueError("The shape does not match the reviewed 22-hole-cell scope")
    native = [(tuple(cells[i][:2]), face, face.height(old_heights))
              for i, _ in active for face in original[2*i:2*i+2]]
    mask = shapely.union_all([tile for _, tile in active])
    crop = box(*[value + datum for value, datum in zip(surface["dayzBounds"], ORIGIN * 2)])
    return {
        "format": "riffy-berlin-monbijou-cell-opening-source-1",
        "scope": "Source geometry and candidate hole indices only. Both wet ends held "
                 "for a continuous bed. No CfgWorlds, WRP, ODOL, gameplay or Windows change.",
        "northEastAndHeight": "Each vertex holds absolute DayZ x, DayZ z, metres NHN",
        "bedSha256": BED_SHA,
        "pinnedRasterAuditSha256": GRID_PROOF_SHA,
        "terrainSample": sample,
        "waterStageMNHN": source["stageMNHN"],
        **reconstruct_opening(native, model_grid(source), chosen, mask, footprint, full_water, crop),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("terrain", "bed", "manifest", "raster-proof", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    json_file(args.out, build(args.terrain, args.bed, args.manifest, args.raster_proof))


if __name__ == "__main__":
    main()
