#!/usr/bin/env python3
"""Assemble the 28-cell Monbijou bed and its exact original terrain collar."""
import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
import struct

import shapely
from shapely.geometry import LineString, box, shape

from audit_monbijou_grid import BED_SHA, model_grid, sample_grid
from audit_reach_terrain import checked_surface
from continue_monbijou_bed import OPENING_SHA, SURFACE_SHA
from continue_monbijou_west import CONSTRAINTS_SHA
from prepare_monbijou_opening import reconstruct_opening
from prepare_surface import ORIGIN, digest, json_file


EAST_SHA = "7cb2e6467c9b42ccb8ed5a6832fa61e23b11a0add0eb7c809392ed290b262a53"
WEST_SHA = "1e90079930e36943e1d087c9d18435c9f227ac81dc256fb7161ef216103aacb5"
TOLERANCE = 1e-7


def inputs(args):
    objects = {}
    for key, sha in (("base_bed", BED_SHA), ("base_opening", OPENING_SHA),
                     ("east", EAST_SHA), ("west", WEST_SHA), ("west_constraints", CONSTRAINTS_SHA)):
        path = getattr(args, key)
        if digest(path) != sha:
            raise ValueError(f"Unexpected pinned source: {path}")
        objects[key] = json.loads(path.read_bytes())
    if digest(args.manifest) != SURFACE_SHA:
        raise ValueError("Unexpected official shoreline manifest")
    return objects


def joins(output, expected):
    measured = defaultdict(lambda: defaultdict(list))
    for cell in output["cells"]:
        for piece in cell["triangles"]:
            if piece["role"] != "authored_interpolated_bed":
                continue
            points = piece["topVertices"]
            for a, b in zip(points, points[1:] + points[:1]):
                if a[0] == b[0] and a[0] in expected:
                    ends = tuple(sorted((tuple(a), tuple(b)), key=lambda v: v[1]))
                    edge = tuple(v[1] for v in ends)
                    measured[a[0]][edge].append(tuple(v[2] for v in ends))
    report = []
    for x, length in sorted(expected.items()):
        segments = measured[x]
        if (not segments or abs(sum(b - a for a, b in segments) - length) > TOLERANCE
                or any(len(side) != 2 for side in segments.values())):
            raise ValueError(f"Bed surfaces did not share the complete source joint at x={x}")
        error = max(abs(a - b) for sides in segments.values() for a, b in zip(*sides))
        if error > TOLERANCE:
            raise ValueError(f"Bed height changed across the source joint at x={x}")
        report.append({"dayzX": x, "lengthM": length, "pairedEdges": len(segments), "maxHeightMismatchM": error})
    return report


def float32_check(cells):
    def f32(value):
        return struct.unpack("<f", struct.pack("<f", value))[0]

    def signed_area(points):
        (ax, az, _), (bx, bz, _), (cx, cz, _) = points
        return ((bx - ax) * (cz - az) - (bz - az) * (cx - ax)) / 2

    owners = defaultdict(set)
    min_local, min_absolute = math.inf, math.inf
    max_error = 0.0
    for cell in cells:
        column, row = cell["gridColumnSouthRow"]
        ox, oz, oy = column * 12 + 6, row * 12 + 6, 30.75
        for triangle in cell["triangles"]:
            original = triangle["topVertices"]
            local = [(f32(x - ox), f32(z - oz), f32(y - oy)) for x, z, y in original]
            placed = [(f32(x + ox), f32(z + oz), f32(y + oy)) for x, z, y in local]
            min_local = min(min_local, signed_area(local))
            min_absolute = min(min_absolute, signed_area(placed))
            for point, quantized in zip(original, placed):
                x, z, y = point
                owners[(x, z, round(y, 6))].add(quantized)
                max_error = max(max_error, math.dist(point, quantized))
    if min_local <= 0 or min_absolute <= 0 or any(len(values) != 1 for values in owners.values()):
        raise ValueError("A triangle or shared vertex broke during Float32 placement simulation")
    return {
        "minimumLocalTriangleAreaM2": min_local,
        "minimumPlacedTriangleAreaM2": min_absolute,
        "maximumPointShiftM": max_error,
        "splitSharedPointCount": 0,
    }


def terminal_steps(reconstruction):
    output = defaultdict(lambda: {"lengthM": 0.0, "offsets": []})
    for step in reconstruction["explicitHeightSteps"]:
        if step["role"] == "mapped_bank":
            continue
        a, b = [p[0] for p in step["endsDayzXZ"]]
        if a != b:
            raise ValueError("Unexpected diagonal terminal in the approved fixture")
        item = output[a]
        item["lengthM"] += step["lengthM"]
        item["offsets"].extend(original - bed for original, bed in
                               zip(step["originalHeightMNHN"], step["bedHeightMNHN"]))
    return [{"dayzX": e, "lengthM": part["lengthM"], "minTerrainAboveBedM": min(part["offsets"]),
             "maxTerrainAboveBedM": max(part["offsets"]), "status": "held_for_continuous_bed"}
            for e, part in sorted(output.items())]


def build(args):
    source = inputs(args)
    bed, opening, east, west, constraints = map(source.get,
        ("base_bed", "base_opening", "east", "west", "west_constraints"))
    manifest, tiles, full_water = checked_surface(args.manifest)
    stage = bed["stageMNHN"]
    if {stage, opening["waterStageMNHN"], east["stageMNHN"], west["stageMNHN"]} != {manifest["stage"]["stageM"]}:
        raise ValueError("The three authored patches do not share one water elevation")
    base_entry, base_footprint = next(pair for pair in tiles if pair[0]["id"] == bed["sourceTile"])
    east_entry, east_footprint = next(pair for pair in tiles if pair[0]["id"] == east["neighborTile"])
    if base_entry["meshSha256"] != bed["surfaceMeshSha256"] or east_entry["meshSha256"] != east["neighborMeshSha256"]:
        raise ValueError("The pinned source water references changed")
    east_min = east["oldSeamAtDayzX"] + ORIGIN[0]
    east_max = east["nextEastSeamAtDayzX"] + ORIGIN[0]
    east_polygon = east_footprint.intersection(box(east_min, east_footprint.bounds[1],
                                                  east_max, east_footprint.bounds[3]))
    west_polygon = shape(constraints["sourceWaterPolygon"])
    footprint = shapely.union_all([base_footprint, east_polygon, west_polygon])
    models = [item for section in (bed, east, west) for item in model_grid(section)]
    scene = shapely.union_all([face.polygon for face, _ in models])
    if not scene.equals(footprint) or abs(sum(face.polygon.area for face, _ in models) - footprint.area) > TOLERANCE:
        raise ValueError("The merged beds have a gap, overlap or changed official banks")
    if footprint.geom_type != "Polygon" or len(footprint.interiors):
        raise ValueError("The three Monbijou bed sources did not create a connected corridor")

    # The prior 8×8 sample already includes the four corners of all 28 proposed cells.
    original, native_faces, cells, sample = sample_grid(args.terrain, base_footprint.bounds)
    if sample != opening["terrainSample"]:
        raise ValueError("Different Havel raster sample")
    selected = {tuple(part["gridColumnSouthRow"]) for part in opening["cells"]}
    selected.update(map(tuple, east["candidateRasterCells"]))
    selected.update(tuple(part["columnSouthRow"]) for part in west["newCandidateRasterCells"])
    active = [(i, box_) for i, (_, _, box_) in enumerate(cells)
              if box_.intersection(footprint).area > TOLERANCE]
    chosen = [list(cells[i][:2]) for i, _ in active]
    if set(map(tuple, chosen)) != selected or len(chosen) != 28:
        raise ValueError("The Monbijou joint exceeded the verified set of 28 cells")
    native = [(tuple(cells[i][:2]), face, face.height(original))
              for i, _ in active for face in native_faces[2*i:2*i+2]]
    mask = shapely.union_all([cell for _, cell in active])
    old_crop = box(*[value + origin for value, origin in zip(manifest["dayzBounds"], ORIGIN * 2)])
    crop = old_crop.union(box(*constraints["westernClipBoundsEpsg25833"]))
    if mask.difference(crop).area > TOLERANCE:
        raise ValueError("Cannot attribute all preserved bank area to existing official coverage")
    # Keep the original measured bank segments from each source. Intersecting
    # their rounded union with a freshly clipped outline can lose collinear lines
    # in double precision even when the profiles coincide to a nanometre.
    base_banks = base_footprint.boundary.intersection(full_water.boundary).difference(old_crop.boundary)
    east_box = box(east_min, east_polygon.bounds[1] - 1, east_max, east_polygon.bounds[3] + 1)
    east_banks = full_water.boundary.intersection(east_box)
    x0, south, x1, north = constraints["westernClipBoundsEpsg25833"]
    west_end = west_polygon.intersection(LineString(((x0, south), (x0, north))))
    old_west_join = west_polygon.intersection(LineString(((x1, south), (x1, north))))
    west_banks = west_polygon.boundary.difference(west_end.union(old_west_join))
    banks = shapely.union_all([base_banks, east_banks, west_banks])
    result = reconstruct_opening(native, models, chosen, mask, footprint, full_water.union(west_polygon), crop,
                                 boundaries=(banks, west_end))
    internal = joins(result, {west["oldSeamAtDayzX"]: west["oldSeamMatchedLengthM"],
                              east["oldSeamAtDayzX"]: east["oldSeamMatchedLengthM"]})
    matching = float32_check(result["cells"])
    terminal = terminal_steps(result["reconstructionSeams"])
    if [part["dayzX"] for part in terminal] != [west["nextWestSeamAtDayzX"], east["nextEastSeamAtDayzX"]]:
        raise ValueError("A former wet seam remained inside the combined corridor")
    return {
        "format": "riffy-berlin-monbijou-connected-opening-source-1",
        "scope": "Source geometry and candidate hole indices only. Both outer wet ends held "
                 "for a continuous bed. No native WRP edits, Binarize, gameplay or Windows verification.",
        "northEastAndHeight": "Each vertex holds absolute DayZ x, DayZ z, metres NHN",
        "pinnedSources": {"baseBedSha256": BED_SHA, "baseOpeningSha256": OPENING_SHA,
                          "eastBedSha256": EAST_SHA, "westBedSha256": WEST_SHA,
                          "westConstraintsSha256": CONSTRAINTS_SHA, "shorelineManifestSha256": SURFACE_SHA},
        "terrainSample": sample, "waterStageMNHN": stage,
        "internalFormerSeams": internal, "remainingOuterWetSeams": terminal,
        "float32PlacementSimulation": matching,
        **result,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("terrain", "base-bed", "base-opening", "east", "west", "west-constraints", "manifest", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    json_file(args.out, build(args))


if __name__ == "__main__":
    main()
