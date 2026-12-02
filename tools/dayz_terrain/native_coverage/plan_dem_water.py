#!/usr/bin/env python3
"""Inventory flat DEM water stages and optionally author a bounded bed for selected lakes."""

import argparse
from collections import Counter
import csv
import json
import math
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import Point, box, mapping, shape

from build_boundaries import ALKIS_LICENSE, CRS, ROOT
from build_coverage import json_file
from build_hydrology_reaches import ALKIS_OPEN, LOCKS, LOCK_CLEARANCE_M, load_layers
from build_water_inventory import water_bodies
from build_wannsee_water import BATHYMETRY_SOURCE, MODEL, MODEL_HALF_EXTENT, MODEL_SHA256, digest
from build_watershed import Frame, LakeSurvey, load_surveys, select_tiles, write_objects


MAJOR_WATER_AREA = 150_000
MAX_STAGE_SPREAD = 0.25
MAX_TERRAIN_ABOVE_STAGE = 0.6
AUTHORED_SLOPE = 0.07
AUTHORED_MAX_DEPTH = 3.0
AUTHORING_SHORE_BUFFER = 12
WATER_SCALES = (1, 0.5, 0.25, 0.125)
MODEL_CLEARANCE_M = 0.1
GRID_BATCH = 2048


def native_outline(x, z, scale):
    half = MODEL_HALF_EXTENT * scale
    return box(x - half, z - half, x + half, z + half)


def stage_cells(layer, frame):
    spacing, buffer, minimum = (48, 36, 20) if layer.area >= MAJOR_WATER_AREA else (12, 18, 12)
    parameters = {"sampleSpacingM": spacing, "shoreBufferM": buffer, "minSampleCount": minimum}
    inner = layer.buffer(-buffer)
    if inner.is_empty:
        return [], parameters
    stride = spacing // frame.step
    west, south, east, north = inner.bounds
    columns = np.arange(max(0, math.ceil((west - frame.west) / spacing)),
                        min(frame.grid // stride, math.floor((east - frame.west) / spacing) + 1)) * stride
    rows = np.arange(max(0, math.ceil((south - frame.south) / spacing)),
                     min(frame.grid // stride, math.floor((north - frame.south) / spacing) + 1)) * stride
    x, z = np.meshgrid(columns, rows)
    sampled = shapely.contains_xy(inner, x * frame.step + frame.west, z * frame.step + frame.south)
    return [frame.data_index(int(col), int(row)) for col, row in zip(x[sampled], z[sampled])], parameters


def estimate_stage(layer, source, heights, frame):
    cells, params = source
    if len(cells) < params["minSampleCount"]:
        return {**params, "status": "insufficient_flat_interior_samples", "sampleCount": len(cells)}
    samples = [heights[key] for key in cells]
    low, middle, high = map(float, np.quantile(samples, [0.1, 0.5, 0.9]))
    xx, zz, east, north = layer.bounds
    regional = {}
    for (row, column), sample in zip(cells, samples):
        x, z = frame.world_position(column, frame.grid - 1 - row)
        key = (x > (xx + east) / 2, z > (zz + north) / 2)
        regional.setdefault(key, []).append(sample)
    medians = [float(np.median(region)) for region in regional.values() if len(region) >= 5]
    regional_spread = max(medians) - min(medians) if len(medians) >= 2 else None
    flat = (high - low <= MAX_STAGE_SPREAD and regional_spread is not None
            and regional_spread <= MAX_STAGE_SPREAD)
    return {
        **params, "status": "flat_dem_stage_candidate" if flat else "stage_spread_or_spatial_coverage_failed",
        "sampleCount": len(cells), "sampleP10M": round(low, 3), "sampleP50M": round(middle, 3),
        "sampleP90M": round(high, 3), "qualifiedQuadrants": len(medians),
        "quadrantMedianSpreadM": round(regional_spread, 3) if regional_spread is not None else None,
        "estimatedStageM": round(middle, 3) if flat else None,
    }


def measured_lake(layer, surveys):
    valid = [item for item in surveys if item[1] is not None and math.isfinite(item[1]) and item[1] >= 0
             and item[2].is_valid and item[2].intersects(layer) and item[2].intersection(layer).area]
    return LakeSurvey(layer, valid) if valid else None


def survey_grid(layer, frame):
    west, south, east, north = layer.bounds
    columns = range(max(0, math.ceil((west - frame.west) / frame.step)),
                    min(frame.grid, math.floor((east - frame.west) / frame.step) + 1))
    rows = range(max(0, math.ceil((south - frame.south) / frame.step)),
                 min(frame.grid, math.floor((north - frame.south) / frame.step) + 1))
    return columns, rows


def grid_batches(grid, excluded=None):
    columns, rows = grid
    for offset in range(0, len(columns) * len(rows), GRID_BATCH):
        indices = np.arange(offset, min(offset + GRID_BATCH, len(columns) * len(rows)))
        if excluded is not None:
            indices = indices[~excluded[indices]]
        yield indices % len(columns) + columns.start, indices // len(columns) + rows.start


def sample_bed(fits_lake, shore, survey, frame, grid):
    targets = {}
    samples = set()
    for columns, rows in grid_batches(grid):
        x, z = frame.world_position(columns, rows)
        inside = shapely.contains_xy(fits_lake, x, z)
        x, z, columns, rows = x[inside], z[inside], columns[inside], rows[inside]
        keys = [frame.data_index(column, row) for column, row in zip(columns.tolist(), rows.tolist())]
        samples.update(keys)
        # A vertex can lower the ground only if all four neighboring cells lie in water.
        edits = shapely.covers(fits_lake, shapely.box(x - frame.step, z - frame.step, x + frame.step, z + frame.step))
        for i in np.flatnonzero(edits):
            surveyed = survey.depth(x[i], z[i]) if survey else None
            if surveyed is not None:
                if surveyed > 0:
                    targets[keys[i]] = (surveyed, "measured_depth_band")
            else:
                distance = Point(x[i], z[i]).distance(shore)
                depth = min(AUTHORED_MAX_DEPTH, AUTHORED_SLOPE * max(0, distance - AUTHORING_SHORE_BUFFER))
                if depth > 0:
                    targets[keys[i]] = (depth, "authored_shore_profile")
    return targets, samples


def interior_anchors(grid, models, frame, scale):
    """Exclude anchors whose largest possible outline fits inside a single earlier tile."""
    if not models:
        return None
    columns, rows = grid
    interior = np.zeros((len(rows), len(columns)), dtype=bool)
    fine_radius = MODEL_HALF_EXTENT * scale / frame.step + (0.25 if scale == 0.125 else 0)
    for column, row, coarse_scale in models:
        margin = MODEL_HALF_EXTENT * coarse_scale / frame.step - fine_radius
        left, right = max(columns.start, math.ceil(column - margin)), min(columns.stop, math.floor(column + margin) + 1)
        start, end = max(rows.start, math.ceil(row - margin)), min(rows.stop, math.floor(row + margin) + 1)
        if left < right and start < end:
            interior[start - rows.start:end - rows.start, left - columns.start:right - columns.start] = True
    return interior.ravel()


def exposed_tiles(fits_lake, frame, grid, scale, models, covered, usable, allowed):
    options = {}
    rejected = 0
    half = MODEL_HALF_EXTENT * scale
    radius = int(half // frame.step)
    shifts = np.zeros((1, 2), dtype=int)
    if scale == 0.125:
        offsets = (-0.25, 0, 0.25)
        shifts = np.array([(dx, dz) for dx in offsets for dz in offsets])
    excluded = interior_anchors(grid, models, frame, scale)
    used = {(column, row) for column, row, _ in models}
    for columns, rows in grid_batches(grid, excluded):
        template = np.column_stack((columns, rows))[:, None, :] + shifts
        centers = template.reshape(-1, 2)
        x, z = frame.world_position(*centers.T)
        outlines = shapely.box(x - half, z - half, x + half, z + half)
        fits = shapely.covers(fits_lake, outlines)
        if models:
            fits[fits] = ~shapely.covers(covered, outlines[fits])
        for anchor in np.flatnonzero(fits.reshape(len(columns), len(shifts)).any(axis=1)):
            column, row = int(columns[anchor]), int(rows[anchor])
            footprint = {frame.data_index(v_col, v_row) for v_row in range(row - radius, row + radius + 1)
                         for v_col in range(column - radius, column + radius + 1)}
            candidate_indices = np.flatnonzero(fits[anchor * len(shifts):(anchor + 1) * len(shifts)])
            if not footprint <= usable or not footprint & allowed:
                rejected += len(candidate_indices)
                continue
            best = None
            for index in candidate_indices + anchor * len(shifts):
                center = tuple(centers[index].tolist())
                if center in used:
                    continue
                extra_area = outlines[index].difference(covered).area if models else outlines[index].area
                if extra_area >= (2 * half) ** 2 * 0.08 and (best is None or extra_area > best[0]):
                    best = (extra_area, center)
            if best is not None:
                options[best[1]] = footprint
    return options, rejected


def adaptive_tiles(fits_lake, source_heights, allowed, stage, frame, grid, minimum_scale):
    selected = []
    patches = set()
    selected_footprints = {}
    outlines = []
    counts = {}
    rejected = 0
    usable = {key for key, height in source_heights.items() if height <= stage + MAX_TERRAIN_ABOVE_STAGE}
    for scale in (level for level in WATER_SCALES if level >= minimum_scale):
        covered = shapely.union_all(outlines)
        shapely.prepare(covered)
        options, bad_bed = exposed_tiles(fits_lake, frame, grid, scale, selected, covered, usable, allowed)
        rejected += bad_bed
        centers, edits = select_tiles(options, allowed, frame, spacing=max(frame.step, int(48 * scale)),
                                      min_new=math.ceil(4 * scale)) if options else ([], set())
        patches.update(edits)
        selected.extend((*center, scale) for center in centers)
        selected_footprints.update({(*center, scale): options[center] for center in centers})
        outlines.extend(native_outline(*frame.world_position(*center), scale) for center in centers)
        counts[str(float(scale))] = len(centers)
    return selected, patches, shapely.union_all(outlines), counts, selected_footprints, rejected


def write_package(args, frame_data, frame, body, stage_data, model_sha, asc_sha, surveys, depth_sha, shoreline):
    osm_id, name, _, layer = body
    name = stage_data.get("historicGaugeEvidence", {}).get("name", name)
    stage = stage_data.get("sharedStageM", stage_data["estimatedStageM"])
    survey = measured_lake(layer, surveys)
    grid = survey_grid(layer, frame)
    fits_lake = layer.buffer(-MODEL_CLEARANCE_M)
    shapely.prepare(fits_lake)
    target_depths, samples = sample_bed(fits_lake, layer.boundary, survey, frame, grid)
    if not samples:
        raise ValueError(f"{osm_id}: no supported native water square fits the shoreline")
    source_heights = frame.read_heights(args.heightmap, samples)
    targets = {key: (round(stage - depth, 3), source) for key, (depth, source) in target_depths.items()}
    allowed = {key for key, (floor, _) in targets.items() if floor < source_heights[key]}
    selected, patches, wet, counts, footprints, rejected = adaptive_tiles(
        fits_lake, source_heights, allowed, stage, frame, grid, args.min_scale,
    )
    if not selected:
        raise ValueError(f"{osm_id}: no water model has supported changes without cutting raised existing terrain")
    if len(selected) > args.model_budget:
        raise ValueError(f"{osm_id}: {len(selected)} surface pieces exceed this area's budget of {args.model_budget}")
    if wet.difference(layer).area > 0.000001:
        raise ValueError(f"{osm_id}: model footprint spills onto mapped dry land")
    out = args.out / osm_id
    out.mkdir(exist_ok=False)
    write_objects(out, [{"models": selected, "stage": stage}], frame)
    bed_counts = Counter()
    with (out / "height-patches.csv").open("w", encoding="ascii", newline="") as bed, (
        out / "bed-provenance.csv"
    ).open("w", encoding="ascii", newline="") as credits:
        bed_writer = csv.writer(bed, lineterminator="\n")
        source_writer = csv.writer(credits, lineterminator="\n")
        bed_writer.writerow(("row", "column", "sourceHeight", "targetHeight"))
        source_writer.writerow(("row", "column", "depthBasis"))
        for row, column in sorted(patches):
            old = source_heights[row, column]
            new, source = targets[row, column]
            bed_writer.writerow((row, column, f"{old:.3f}", f"{new:.3f}"))
            source_writer.writerow((row, column, source))
            bed_counts[source] += 1

    def worst_depth(model):
        return min(stage - (targets[key][0] if key in patches else source_heights[key]) for key in footprints[model])

    deepest = max(selected, key=lambda model: (worst_depth(model), model))[:2]
    probe_x, probe_z = frame.dayz_position(Point(*frame.world_position(*deepest)))
    details = {
        "osmId": osm_id, "name": name, "models": len(selected), "drySpillM2": 0,
        "mappedAreaM2": round(layer.area, 2), "fittedModelAreaM2": round(wet.area, 2),
        "surveyAreaM2": round(survey.surveyed.area, 2) if survey else 0,
        "coveredPercent": round(100 * wet.area / layer.area, 2),
        "uncoveredShoreM2": round(layer.difference(wet).area, 2),
        "tileScaleCounts": counts,
        "exposedFootprintsWithoutSafeBedEdits": rejected,
        "deepProbeDayzXZ": [probe_x, probe_z],
    }
    json_file(out / "manifest.json", {
        "schemaVersion": 1, "world": frame_data["world"], "terrainGrid": frame.grid, "cellMeters": frame.step,
        "terrainBuilderOrigin": frame_data["terrainBuilderOrigin"], "sourceHeightSha256": asc_sha,
        "surfaceHeight": stage, "heightPatchCount": len(patches), "waterObjectCount": len(selected),
        "stockModelSha256": model_sha, "stockModelPath": MODEL, "stockModelHalfWidthMeters": MODEL_HALF_EXTENT,
        "stageBasis": stage_data.get("sharedStageBasis", "inferred_from_flat_source_dem_interior"),
        "stageEvidence": stage_data, "modelBudget": args.model_budget,
        "bedSourceCounts": dict(bed_counts), "authoredShoreGrade": AUTHORED_SLOPE,
        "groundInterpolationSupportHalfWidthMeters": frame.step, "authoredShoreStartMeters": AUTHORING_SHORE_BUFFER,
        "modelShoreClearanceM": MODEL_CLEARANCE_M,
        "authoredMaxDepthMeters": AUTHORED_MAX_DEPTH, "depthSourceSha256": depth_sha,
        "depthSource": BATHYMETRY_SOURCE if depth_sha else None, "depthLicense": ALKIS_LICENSE if depth_sha else None,
        "shorelineSources": shoreline, "waterBodies": [details],
        "status": "planned_surface_requires_native_walk_swim_and_crossing_tests",
    })
    json_file(out / "water-geometry-epsg25833.geojson", {
        "type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": CRS}},
        "features": [{"type": "Feature", "properties": {"kind": kind, "osmId": osm_id}, "geometry": mapping(geometry)}
                     for kind, geometry in (("native_model_footprint", wet), ("uncovered_water", layer.difference(wet)))],
    })
    return details


def official_shorelines(args, frame_data):
    layers, hashes = load_layers(args.official, box(*frame_data["bbox"]))
    districts = json.loads(args.districts.read_text(encoding="utf-8"))
    if districts["crs"]["properties"]["name"] != CRS:
        raise ValueError("Use EPSG:25833 district limits for the authoritative shoreline")
    city = shapely.union_all([shape(record["geometry"]) for record in districts["features"]])
    polygons = [geometry for layer in ALKIS_OPEN for _, _, _, geometry in layers[layer]]
    index = shapely.STRtree(polygons)
    locks = shapely.union_all([geometry.buffer(LOCK_CLEARANCE_M) for _, _, _, geometry in layers[LOCKS]])

    def clip(geometry):
        inside = geometry.intersection(city)
        wet = shapely.union_all([inside.intersection(polygons[key]) for key in index.query(inside, predicate="intersects")])
        return shapely.union_all([wet, geometry.difference(city)]).difference(locks)

    return clip, {"nativeMask": "ALKIS_intersection_inside_Berlin_OSM_outline_outside_Berlin_exclude_locks",
                  "osmSource": "BerlinFull NativeNetwork", "officialLicense": ALKIS_LICENSE,
                  "officialLayersSha256": {name: hashes[name] for name in (*ALKIS_OPEN, LOCKS)},
                  "districtSourceSha256": digest(args.districts), "lockClearanceMeters": LOCK_CLEARANCE_M}


def historical_stage_records(path):
    if path is None:
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if data["schemaVersion"] != 1 or data["verticalDatum"] != "m NHN":
        raise ValueError("Please use the documented historic water stage schema and m NHN datum")
    for key, station in data["bodies"].items():
        if not math.isfinite(station["stageM"]) or not all(station[field] for field in ("source", "period", "station", "basis")):
            raise ValueError(f"{key}: incomplete historic gauge evidence")
    return data["bodies"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("network", "heightmap", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--inventory", type=Path, required=True, help="Measured city-water inventory matched to this network")
    parser.add_argument("--depth", type=Path, help="The exact surveyed depth file quoted by that inventory")
    parser.add_argument("--stock-model", type=Path, help="Owned official model used for opt-in export")
    parser.add_argument("--water-id", action="append", default=[], help="Eligible OSM water body ID to author. Repeat for more lakes.")
    parser.add_argument("--official", type=Path, help="Official detailed hydrology source directory for shoreline masking")
    parser.add_argument("--districts", type=Path, help="Normalized EPSG:25833 Berlin districts delimiting official shoreline coverage")
    parser.add_argument("--reaches", type=Path, help="Use common stage candidates from the matching lock-aware inventory")
    parser.add_argument("--fixed-stages", type=Path, help="Use reviewed historical gauge assignments and optional exact reach bounds")
    parser.add_argument("--model-budget", type=int, default=6000, help="Refuse an area with more than this many native objects")
    parser.add_argument("--min-scale", type=float, choices=WATER_SCALES, default=0.125,
                        help="Smallest supported stock water scale to include")
    args = parser.parse_args()
    if args.water_id and args.stock_model is None:
        parser.error("--water-id requires --stock-model")
    if len(args.water_id) != len(set(args.water_id)):
        parser.error("--water-id must be unique")
    if bool(args.official) != bool(args.districts):
        parser.error("--official and --districts must be used together")
    if args.model_budget <= 0:
        parser.error("--model-budget must be positive")
    if args.reaches and args.fixed_stages:
        parser.error("Select one source for stage overrides per run")
    frame_data = json.loads((ROOT / "DataSources/berlin_dayz_area.json").read_text(encoding="utf-8"))
    frame = Frame(frame_data)
    metadata = json.loads((args.network / "network-manifest.json").read_text(encoding="utf-8"))
    inventory = json.loads(args.inventory.read_text(encoding="utf-8"))
    if metadata["sourceCrs"] != frame_data["crs"] or metadata["sourceBounds"] != frame_data["bbox"] or (
        inventory["crs"], inventory["bbox"], inventory["osmSource"]
    ) != (frame_data["crs"], frame_data["bbox"], metadata["sourceUrl"]):
        raise ValueError("Source geometries do not match the BerlinFull terrain or water inventory")
    body_provenance = {item["osmId"]: item for item in inventory["waterBodies"]}
    bodies = {body[0]: body for body in water_bodies(args.network, metadata)}
    flat_samples = {key: stage_cells(body[3], frame) for key, body in bodies.items()}
    heights = frame.read_heights(args.heightmap, {cell for samples, _ in flat_samples.values() for cell in samples})
    stages = {key: estimate_stage(body[3], flat_samples[key], heights, frame) for key, body in bodies.items()}
    historic = historical_stage_records(args.fixed_stages)
    depth_sha = digest(args.depth) if args.depth else None
    if depth_sha and depth_sha != inventory["depthSourceSha256"]:
        raise ValueError("Use the same bathymetry layer as in the measured water inventory")
    for key in args.water_id:
        if key not in stages or stages[key]["status"] != "flat_dem_stage_candidate":
            raise ValueError(f"{key}: no defensible inferred stage for this water body")
        provenance = body_provenance[key]
        if provenance["registeredStageM"] is not None:
            raise ValueError(f"{key}: retain the existing sourced gauge-based stage")
        if provenance["surveyedAreaM2"] > 0 and not args.depth:
            raise ValueError(f"{key}: supply --depth to retain existing survey evidence")
        if key in historic:
            assignment = historic[key]
            if not args.official:
                raise ValueError(f"{key}: use official shore and lock masks with vetted stages")
            if abs(assignment["stageM"] - stages[key]["estimatedStageM"]) > 0.30:
                raise ValueError(f"{key}: fixed stage conflicts with source terrain median by more than 30 cm")
            stages[key].update(sharedStageM=assignment["stageM"], sharedStageBasis="reviewed_historic_local_gauge",
                               historicGaugeEvidence=assignment)
    model_sha = digest(args.stock_model) if args.stock_model else None
    if model_sha and model_sha != MODEL_SHA256:
        raise ValueError("Stock model does not match the measured 52 m native footprint")
    if args.official:
        clip, shoreline = official_shorelines(args, frame_data)
        planned = {key: (*bodies[key][:3], clip(bodies[key][3])) for key in args.water_id}
    else:
        shoreline = {"nativeMask": "OSM_surface_only", "osmSource": metadata["sourceUrl"]}
        planned = {key: bodies[key] for key in args.water_id}
    for key in planned.keys() & historic.keys():
        limits = historic[key].get("dayzBounds")
        if limits:
            x1, z1, x2, z2 = limits
            if not (0 <= x1 < x2 <= frame.size and 0 <= z1 < z2 <= frame.size):
                raise ValueError(f"{key}: invalid bounded DayZ reach")
            reach = box(frame.west + x1, frame.south + z1, frame.west + x2, frame.south + z2)
            planned[key] = (*planned[key][:3], planned[key][3].intersection(reach))
    planned_geometries = [row[3] for row in planned.values()]
    if any(geometry.is_empty for geometry in planned_geometries):
        raise ValueError("An official wet-land mask removed every tile candidate for a selected water body")
    if any(lake.intersection(other).area > 0.000001 for at, lake in enumerate(planned_geometries)
           for other in planned_geometries[at + 1:]):
        raise ValueError("Selected water bodies share submerged ground and require source partition before native build")
    asc_sha = digest(args.heightmap)
    if args.reaches:
        reach_source = json.loads(args.reaches.read_text(encoding="utf-8"))
        if reach_source["sourceHeightSha256"] != asc_sha or reach_source["world"] != frame_data["world"]:
            raise ValueError("Hydrological reaches belong to a different source heightmap or map")
        for reach in reach_source["levelCompatibleReaches"]:
            for key in set(reach["waterBodyIds"]) & set(args.water_id):
                stage = reach["suggestedCommonStageM"]
                if not math.isfinite(stage) or abs(stage - stages[key]["estimatedStageM"]) > reach_source["maxCommonStageSpreadM"] + 1e-8:
                    raise ValueError(f"{key}: common reach stage conflicts with local DEM evidence")
                stages[key].update(sharedStageM=stage, sharedStageBasis=reach["commonStageBasis"],
                                   sharedStageReachId=reach["reachId"])
    surveys = load_surveys(args.depth) if args.depth and args.water_id else []
    args.out.mkdir(parents=True, exist_ok=False)
    packages = {key: write_package(args, frame_data, frame, planned[key], stages[key], model_sha, asc_sha, surveys, depth_sha, shoreline)
                for key in args.water_id}
    rows = []
    for key, (_, name, kind, layer) in sorted(bodies.items(), key=lambda item: (-item[1][3].area, item[0])):
        row = body_provenance[key]
        rows.append({**stages[key], "osmId": key, "name": name, "kind": kind,
                     "mappedAreaM2": round(layer.area, 2), "districtIds": row["districtIds"],
                     "registeredStageM": row["registeredStageM"],
                     "surveyedPositiveDepthPercent": row["positiveDepthCoveragePercent"],
                     "authoredPackage": packages.get(key)})
    json_file(args.out / "dem-water-candidates.json", {
        "world": frame_data["world"], "status": "authored_planning_only_requires_native_tests",
        "sourceHeightSha256": asc_sha, "osmAttribution": metadata["attribution"],
        "verticalDatum": "m NHN", "majorWaterAreaM2": MAJOR_WATER_AREA, "maxStageSpreadMeters": MAX_STAGE_SPREAD,
        "stageStatusCounts": dict(Counter(row["status"] for row in rows)),
        "waterBodies": rows,
    })
    print(f"{len(rows)} mapped water bodies classified; {len(packages)} explicit authored packages written")


if __name__ == "__main__":
    main()
