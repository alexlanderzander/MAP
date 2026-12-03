#!/usr/bin/env python3
"""Measure a bounded, unplaced Wannsee extension on the exact signed-pilot terrain."""

import argparse
import json
import math
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory

import shapely
from shapely.geometry import LineString, Point, Polygon, box, mapping, shape
from shapely.ops import nearest_points

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "dayz_assets"))
from native_ground import NativeGround
from native_room_fit import clip_ring
from prepare_surface import (
    CRS, GRID, ORIGIN, clipped_tiles, digest, json_file, polygons, surveyed_bands
)


FRAME = (*ORIGIN, ORIGIN[0] + 49152, ORIGIN[1] + 49152)
OFFICIAL_ID = "e_gew_gewaesser_fl.050"
STAGE = 29.410
PILOT_XZ = (7776., 14196.)
STOCK_SIDE = 52.
MIN_STOCK_SIDE = 6.5
CORRIDOR_WIDTH = 96.
MIN_COLUMN_M = 0.05
DEEP_REFERENCE_M = 1.50
SURFACE_TILE = 96
INWARD_BUFFER_M = 2 * GRID
EQUALITY_AREA = 1e-7
HAVEL_25_SHA = "c8dea2478ca75cafb5ee09fb973069dc294b816cc5f0c968cb2f15118130e86b"
AUTHORITY_WATER_SHA = "6499e71ba7800d02b697df0f0be1ea02ec35228646e42856731e7121a9e590a4"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def read(path):
    return json.loads(path.read_bytes())


def f32(value):
    return struct.unpack("<f", struct.pack("<f", value))[0]


def authority_geometry(path):
    document = read(path)
    require(document["crs"]["properties"]["name"] == CRS
            and document["totalFeatures"] == len(document["features"]),
            "The complete projected municipal water snapshot is required")
    entries = [item for item in document["features"] if item.get("id") == OFFICIAL_ID]
    require(len(entries) == 1, "The official Großer Wannsee outline must appear exactly once")
    outline = shape(entries[0]["geometry"])
    require(outline.is_valid and not outline.has_z and outline.geom_type in ("Polygon", "MultiPolygon"),
            "Expected an exact two-dimensional, valid Wannsee outline")
    return outline


def terrain_masks(path, domain):
    west, south, east, north = domain.bounds
    # The envelope terminates on exact native cell boundaries, so floor_parts
    # yields uncut triangles. Clip each triangle at each constant elevation.
    envelope = box(
        ORIGIN[0] + math.floor((west - ORIGIN[0]) / 12) * 12,
        ORIGIN[1] + math.floor((south - ORIGIN[1]) / 12) * 12,
        ORIGIN[0] + math.ceil((east - ORIGIN[0]) / 12) * 12,
        ORIGIN[1] + math.ceil((north - ORIGIN[1]) / 12) * 12,
    )
    thresholds = (MIN_COLUMN_M, DEEP_REFERENCE_M)
    included = {depth: [] for depth in thresholds}
    with NativeGround(path, FRAME) as ground:
        for triangle in ground.floor_parts(envelope, (0, 0, 0)):
            if not triangle.intersects(domain):
                continue
            vertices = list(triangle.exterior.coords)[:-1]
            require(len(vertices) == 3, "The terrain envelope must not split a native triangle")
            heights = [ground.height(e, n) for e, n in vertices]
            for depth in thresholds:
                clipped = clip_ring(vertices, [STAGE - depth - h for h in heights])
                if len(clipped) >= 3:
                    polygon = Polygon(clipped)
                    if polygon.area:
                        included[depth].append(polygon)
    return {depth: shapely.union_all(parts).intersection(domain) for depth, parts in included.items()}


def split_stock(domain, pilot, minimum_side=MIN_STOCK_SIDE):
    west, south, east, north = domain.bounds
    base_e, base_n, _, _ = pilot.bounds
    parts = []

    def candidate(left, bottom, size):
        region = box(left, bottom, left + size, bottom + size)
        if not domain.intersects(region) or region.intersection(pilot).area:
            return
        if domain.covers(region):
            parts.append((size, region))
        elif size > minimum_side and region.intersection(domain).area:
            step = size / 2
            for y in (bottom, bottom + step):
                for x in (left, left + step):
                    candidate(x, y, step)

    for row in range(math.floor((south - base_n) / STOCK_SIDE), math.ceil((north - base_n) / STOCK_SIDE)):
        for col in range(math.floor((west - base_e) / STOCK_SIDE), math.ceil((east - base_e) / STOCK_SIDE)):
            candidate(base_e + col * STOCK_SIDE, base_n + row * STOCK_SIDE, STOCK_SIDE)
    return parts


def exact_scope_counts(stock_rows, pilot, custom_union, official_shore):
    stock = shapely.union_all([part for _, part in stock_rows])
    require(abs(sum(part.area for _, part in stock_rows) - stock.area) < EQUALITY_AREA
            and stock.intersection(pilot).area < EQUALITY_AREA,
            "The stock plan overlaps itself or the original pilot")
    require(custom_union.intersection(stock.union(pilot)).area < EQUALITY_AREA,
            "The custom surface overlaps a stock footprint")
    combined = shapely.union_all([pilot, stock, custom_union])
    require(combined.difference(official_shore).area < EQUALITY_AREA,
            "The plan spills past the exact municipal shoreline")
    return stock, combined


def connected_under_existing_bed(region, body, pilot_center, bank):
    projected = region.intersection(body)
    supported = list(polygons(projected))
    connected = [part for part in supported if part.covers(pilot_center)]
    require(len(connected) == 1, "The existing signed pilot center must be in one supported component")
    main, = connected
    return {
        "componentCount": len(supported),
        "pilotConnectedAreaM2IncludingPilot": main.area,
        "pilotConnectedMinimumDistanceToOfficialBankM": main.distance(bank),
    }


def mesh_source(tiles):
    return {"format": "riffy-wannsee-adjacent-custom-surface-preview-v1", "stageMNHN": STAGE,
            "tiles": [{"row": row, "column": col, **mesh} for (row, col), (_, _, mesh) in tiles.items()]}


def feature(name, geometry, **properties):
    return {"type": "Feature", "properties": {"role": name, **properties}, "geometry": mapping(geometry)}


def stock_inventory(rows, center, native):
    parts = []
    stats = {}
    worst_edge_error = 0.
    for size, square in rows:
        center_e, center_n = square.centroid.coords[0]
        scale = size / STOCK_SIDE
        world = [center_e - ORIGIN[0], STAGE, center_n - ORIGIN[1]]
        stored = [f32(x + offset * scale) for x, offset in zip(world, center, strict=True)]
        restored = [x - offset * scale for x, offset in zip(stored, center, strict=True)]
        error = max(abs(x - y) for x, y in zip(world, restored, strict=True))
        worst_edge_error = max(worst_edge_error, error)
        row = stats.setdefault(str(size), {"count": 0, "geometricAreaM2": 0., "unchangedBedAreaM2": 0.,
                                           "fullySupportedOnUnchangedBed": 0})
        native_area = square.intersection(native).area
        row["count"] += 1
        row["geometricAreaM2"] += square.area
        row["unchangedBedAreaM2"] += native_area
        row["fullySupportedOnUnchangedBed"] += int(abs(native_area - square.area) < EQUALITY_AREA)
        parts.append(feature("stock_surface_candidate", square, widthM=size, scale=scale,
                             plannedDayzOriginXyz=world, roundedStorageAxisErrorM=error))
    require(worst_edge_error < 0.002, "Stock model origin drift exceeds the tested Float32 scale")
    return parts, stats, worst_edge_error


def prepare(args):
    input_pins = {name: digest(getattr(args, name)) for name in ("official", "bathymetry", "terrain", "pilot_proof", "stages")}
    require(input_pins["terrain"] == HAVEL_25_SHA and input_pins["official"] == AUTHORITY_WATER_SHA,
            "The exact Havel-25 terrain and Berlin-wide official shoreline snapshot are required")
    proof = read(args.pilot_proof)
    shared = proof["sharedPhysicalPilot"]
    plan = read(args.stages)["basins"]["wannsee"]
    require(proof["signedPackages"]["havel25"]["editableWrpSha256"] == HAVEL_25_SHA
            and shared["exactSamePlacement"]["requestedDayzXyz"] == [PILOT_XZ[0], STAGE, PILOT_XZ[1]]
            and shared["bed"]["stockFootprintM2"] == STOCK_SIDE ** 2 and plan["surfaceHeight"] == STAGE,
            "The approved stock-pilot location, level or size has changed")

    shoreline = authority_geometry(args.official)
    e, n = [position + origin for position, origin in zip(PILOT_XZ, ORIGIN, strict=True)]
    center = Point(e, n)
    pilot = box(e - STOCK_SIDE / 2, n - STOCK_SIDE / 2, e + STOCK_SIDE / 2, n + STOCK_SIDE / 2)
    require(shoreline.covers(pilot), "The existing signed pilot must be inside the exact outline")
    _, bank = nearest_points(center, shoreline.boundary)
    axis = LineString((center, bank))
    corridor = axis.buffer(CORRIDOR_WIDTH / 2, cap_style="square")
    official_wet = shoreline.intersection(corridor)
    bank_in_scope = shoreline.boundary.intersection(corridor)
    bands = surveyed_bands(args.bathymetry, official_wet)
    measured = shapely.union_all([geometry for _, _, geometry in bands])
    require(bands and measured.covers(pilot), "The nearby positive bathymetry must include the pilot")

    # Round inward at the outer survey boundary only. Exact stock edges are
    # subsequently subtracted, so the mesh keeps the matching internal seams.
    domain = shapely.set_precision(measured.buffer(-INWARD_BUFFER_M), GRID)
    require(domain.covers(pilot) and domain.difference(measured).area < EQUALITY_AREA,
            "Quantized candidate geometry left the exact certified water extent")
    stock_rows = split_stock(domain, pilot)
    stock_seed = shapely.union_all([geometry for _, geometry in stock_rows] + [pilot])
    residue = domain.difference(stock_seed)
    require(residue.area > EQUALITY_AREA, "The test window has no stock-to-custom boundary case")
    tiles, seam_count, clipped_area_error = clipped_tiles(residue, SURFACE_TILE)
    custom_union = shapely.union_all([tile[0] for tile in tiles.values()])
    stock, combined = exact_scope_counts(stock_rows, pilot, custom_union, shoreline)
    require(domain.symmetric_difference(combined).area < EQUALITY_AREA,
            "The combined plan must exactly close the inward-rounded nominated domain")

    coarse_rows = split_stock(domain, pilot, minimum_side=26.)
    coarse_residue = domain.difference(shapely.union_all([part for _, part in coarse_rows] + [pilot]))
    coarse_tiles, coarse_seams, _ = clipped_tiles(coarse_residue, SURFACE_TILE)
    coarse_custom = shapely.union_all([tile[0] for tile in coarse_tiles.values()])
    coarse_stock, coarse_combined = exact_scope_counts(coarse_rows, pilot, coarse_custom, shoreline)
    require(coarse_combined.symmetric_difference(combined).area < EQUALITY_AREA,
            "The coarser stock alternative must cover precisely the same certified domain")

    native = terrain_masks(args.terrain, official_wet)
    stock_polygons, distribution, stock_error = stock_inventory(stock_rows, shared["stockOdolCenterXyz"], native[MIN_COLUMN_M])
    ext = combined.difference(pilot)
    report = {
        "format": "riffy-wannsee-adjacent-static-surface-candidate-v1",
        "scope": "Offline geometry and surveyed depth only. No terrain edit, WRP placement, native compilation or swimming test.",
        "sourceSha256": input_pins,
        "officialOutline": OFFICIAL_ID,
        "crs": "EPSG:25833",
        "levelMNHN": STAGE,
        "levelStation": plan["station"],
        "levelPeriod": plan["period"],
        "referenceWindowWidthM": CORRIDOR_WIDTH,
        "windowBoundsUtm": corridor.bounds,
        "distancePilotCenterToOfficialBankM": axis.length,
        "minimumCandidateDistanceToOfficialBankM": combined.distance(bank_in_scope),
        "nearestOfficialBankUtm": bank.coords[0],
        "officialBankLengthInWindowM": bank_in_scope.length,
        "existingPilotAreaM2": pilot.area,
        "officialWaterInWindowM2": official_wet.area,
        "surveyedWaterInWindowM2": measured.area,
        "surveyedPositiveDepthBands": [
            {"id": key, "minimumDepthM": depth, "contributingAreaM2": band.area} for key, depth, band in bands
        ],
        "bandOverlapM2": max(0., sum(band.area for _, _, band in bands) - measured.area),
        "officialWaterWithoutPositiveDepthSurveyM2": official_wet.difference(measured).area,
        "inwardQuantizationMarginM": INWARD_BUFFER_M,
        "candidateOmittedFromSurveyByInwardQuantizationM2": measured.difference(domain).area,
        "comparisonOfAdditionalSurfaceM2": {
            "stock": stock.area, "customToFillStockResidue": custom_union.area,
            "hybrid": ext.area, "stockShareOfHybridPercent": 100 * stock.area / ext.area,
        },
        "stockScales": distribution,
        "maxStockOriginAxisErrorAfterFloat32M": stock_error,
        "coarserStockAlternative": {
            "minimumStockWidthM": 26.,
            "stockCount": len(coarse_rows),
            "stockAreaM2": coarse_stock.area,
            "customAreaM2": coarse_custom.area,
            "customMeshes": len(coarse_tiles),
            "customTriangles": sum(len(mesh["triangles"]) for _, _, mesh in coarse_tiles.values()),
            "customNeighborSeamsChecked": coarse_seams,
            "totalGeometricDifferenceM2": combined.symmetric_difference(coarse_combined).area,
        },
        "officialBankCoverageByNominalSurfaceWithinDistanceM": {
            str(distance): {
                "stockOnlyNearBankLengthM": bank_in_scope.intersection(stock.buffer(distance)).length,
                "hybridNearBankLengthM": bank_in_scope.intersection(ext.buffer(distance)).length,
            } for distance in (0.25, 1., 3., 6.5, 12.)
        },
        "pilotConnectedWaterColumn": {
            str(depth): connected_under_existing_bed(native[depth], combined, center, bank_in_scope)
            for depth in (MIN_COLUMN_M, DEEP_REFERENCE_M)
        },
        "unchangedTerrainColumnThresholdM": MIN_COLUMN_M,
        "unchangedTerrainDeepReferenceM": DEEP_REFERENCE_M,
        "unchangedTerrainSupportM2": {label: {
            "minimumColumn": region.intersection(native[MIN_COLUMN_M]).area,
            "deepReference": region.intersection(native[DEEP_REFERENCE_M]).area,
        } for label, region in (
            ("pilot", pilot), ("stockExtension", stock), ("customExtension", custom_union), ("hybridExtension", ext)
        )},
        "seams": {
            "stockToExistingPilotNominalBoundaryM": stock.boundary.intersection(pilot.boundary).length,
            "customToStockNominalBoundaryM": custom_union.boundary.intersection(stock.boundary).length,
            "customNeighborSeamsChecked": seam_count,
            "customMeshes": len(tiles),
            "customTriangles": sum(len(mesh["triangles"]) for _, _, mesh in tiles.values()),
            "customTriangulationAreaDifferenceM2": clipped_area_error,
            "spillOutsideOfficialShoreM2": combined.difference(shoreline).area,
        },
        "windowsPilotGate": "pending",
    }
    dataset = [
        feature("existing_signed_pilot", pilot), feature("official_wet", official_wet),
        feature("official_shoreline", bank_in_scope), feature("surveyed_positive_depth", measured),
        feature("no_positive_depth_survey", official_wet.difference(measured)), feature("scope_axis", axis),
        *stock_polygons,
        feature("custom_surface_residue", custom_union),
        feature("coarser_stock_alternative", coarse_stock),
        feature("coarser_custom_alternative", coarse_custom),
        feature("unchanged_bed_minimum_column", ext.intersection(native[MIN_COLUMN_M])),
        feature("unchanged_bed_deep_reference", ext.intersection(native[DEEP_REFERENCE_M])),
    ]
    require(not args.out.exists() and not args.out.is_symlink(), "Choose a new candidate output directory")
    with TemporaryDirectory(prefix="wannsee-extension-", dir=args.out.parent) as temp:
        output = Path(temp) / "candidate"
        output.mkdir()
        json_file(output / "geometry-epsg25833.geojson", {
            "type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": CRS}},
            "features": dataset,
        })
        json_file(output / "custom-surface-source.json", mesh_source(tiles))
        json_file(output / "coarser-custom-surface-source.json", mesh_source(coarse_tiles))
        report["geometrySha256"] = digest(output / "geometry-epsg25833.geojson")
        report["customSourceSha256"] = digest(output / "custom-surface-source.json")
        report["coarserCustomSourceSha256"] = digest(output / "coarser-custom-surface-source.json")
        json_file(output / "candidate-proof.json", report)
        output.rename(args.out)
    print(json.dumps({key: report[key] for key in ("comparisonOfAdditionalSurfaceM2", "unchangedTerrainSupportM2", "seams")}, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("official", "bathymetry", "terrain", "pilot-proof", "stages", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    prepare(parser.parse_args())


if __name__ == "__main__":
    main()
