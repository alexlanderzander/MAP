#!/usr/bin/env python3
"""Index geographically and vertically supported Berlin water build candidates."""

import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import shape

from build_boundaries import CRS, ROOT
from build_coverage import json_file
from build_hydrology_reaches import ALKIS_OPEN, OPEN_SURFACE
from build_water_inventory import water_bodies
from build_wannsee_water import digest
from build_watershed import Frame
from plan_dem_water import historical_stage_records, official_shorelines


def interpolation_vertices(layer, frame):
    if layer.area < (2 * frame.step) ** 2:
        return 0
    west, south, east, north = layer.bounds
    dx, dz = frame.west, frame.south
    columns = np.arange(max(1, math.ceil((west - dx) / frame.step) + 1),
                        min(frame.grid - 1, math.floor((east - dx) / frame.step))) * frame.step + dx
    rows = np.arange(max(1, math.ceil((south - dz) / frame.step) + 1),
                     min(frame.grid - 1, math.floor((north - dz) / frame.step))) * frame.step + dz
    shapely.prepare(layer)
    count = 0
    for near in np.array_split(rows, max(1, math.ceil(len(rows) / 20))):
        x, z = np.meshgrid(columns, near)
        points = shapely.contains_xy(layer, x, z)
        half = frame.step
        footprints = shapely.box(x[points] - half, z[points] - half, x[points] + half, z[points] + half)
        count += int(np.count_nonzero(shapely.covers(layer, footprints)))
    return count


def basin_assignments(dem, registered, reaches, vetted):
    inherited = {key: (row["suggestedCommonStageM"], row["commonStageBasis"], row["reachId"])
                 for row in reaches["levelCompatibleReaches"] for key in row["waterBodyIds"]}
    fixed = {body["osmId"]: (level["surfaceHeight"], "registered_historical_gauge", name)
             for name, level in registered["basins"].items() for body in level["waterBodies"]}
    fixed.update({key: (value["stageM"], "reviewed_historical_gauge", value["station"]) for key, value in vetted.items()})
    return {key: fixed.get(key) or inherited.get(key) or (row.get("estimatedStageM"), "source_dem_candidate", None)
            for key, row in dem.items()}


def open_source_shapes(path):
    document = json.loads(path.read_text(encoding="utf-8"))
    if document["crs"]["properties"]["name"] != CRS:
        raise ValueError("Expected the approved projected Berlin hydrology export")
    return [(feature["properties"], shape(feature["geometry"])) for feature in document["features"]
            if feature["properties"]["sourceLayer"] in (OPEN_SURFACE, *ALKIS_OPEN)]


def official_status(props, geometry, body_ids, bodies, masks, by_key, frame):
    supported = interpolation_vertices(geometry, frame)
    overlaps = {}
    for item in bodies.query(geometry, predicate="intersects"):
        overlap = geometry.intersection(masks[item])
        if overlap.area > 0.000001:
            overlaps[body_ids[item]] = overlap
    ids = sorted(overlaps)
    with_stage = [key for key in ids if by_key[key]["status"] == "stage_and_geometry_candidate"]
    levels = sorted({by_key[key]["candidateStageM"] for key in with_stage})
    eligible_area = shapely.union_all([overlaps[key] for key in with_stage]).area
    if not supported:
        status = "no_12m_vertex_with_full_wet_cell_support"
    elif not ids:
        status = "open_official_only_requires_level_and_link_review"
    elif len(levels) != 1:
        status = "no_unambiguous_stage_for_this_open_outline"
    elif eligible_area < geometry.area * 0.95:
        status = "source_stage_covers_only_part_of_this_outline"
    else:
        status = "has_supported_bed_vertices_and_one_candidate_stage"
    return {
        "officialId": props["officialId"], "name": props["name"], "sourceLayer": props["sourceLayer"],
        "districtIds": props["districtIds"], "mappedAreaM2": props["mappedAreaM2"],
        "overlappingOsmBodyIds": ids, "intersectingStageCandidatesM": levels,
        "areaWithUnambiguousStageCandidateM2": round(eligible_area, 2),
        "safeGroundVertices": supported, "status": status,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for label in ("network", "dem", "districts", "official", "reach-report", "normalized-hydrology", "out"):
        parser.add_argument("--" + label, type=Path, required=True)
    args = parser.parse_args()
    frame_data = json.loads((ROOT / "DataSources/berlin_dayz_area.json").read_text(encoding="utf-8"))
    frame = Frame(frame_data)
    metadata = json.loads((args.network / "network-manifest.json").read_text(encoding="utf-8"))
    dem_file = json.loads(args.dem.read_text(encoding="utf-8"))
    dem = {row["osmId"]: row for row in dem_file["waterBodies"]}
    reaches = json.loads(args.reach_report.read_text(encoding="utf-8"))
    if reaches["sourceHeightSha256"] != dem_file["sourceHeightSha256"] or metadata["sourceBounds"] != frame_data["bbox"]:
        raise ValueError("Activation index sources must share the same BerlinFull terrain")
    gauges_path = ROOT / "DataSources/berlin_water_reach_gauges.json"
    vetted = historical_stage_records(gauges_path)
    stage_registry = ROOT / "DataSources/berlin_water_stages.json"
    registered = json.loads(stage_registry.read_text(encoding="utf-8"))
    assignments = basin_assignments(dem, registered, reaches, vetted)
    lock_partitions = set(reaches["bodiesNeedingLockPartition"])
    clip, provenance = official_shorelines(args, frame_data)
    rows = []
    masks = []
    for key, name, kind, geometry in water_bodies(args.network, metadata):
        wet = clip(geometry)
        masks.append(wet)
        level, basis, reference = assignments[key]
        stage_on_native_shape = dem[key].get("estimatedStageM")
        supported = interpolation_vertices(wet, frame)
        if not supported:
            status = "no_12m_vertex_with_full_wet_cell_support"
        elif key in lock_partitions and key not in vetted:
            status = "lock_reach_requires_segment_assignment"
        elif level is None:
            status = "supported_polygon_requires_local_water_stage"
        elif key in vetted and stage_on_native_shape is not None and abs(level - stage_on_native_shape) > 0.30:
            status = "historic_stage_outside_local_dem_tolerance"
        else:
            status = "stage_and_geometry_candidate"
        rows.append({
            "osmId": key, "name": name, "kind": kind, "districtIds": dem[key]["districtIds"], "status": status,
            "osmAreaM2": dem[key]["mappedAreaM2"], "maskedWetAreaM2": round(wet.area, 2),
            "safeGroundVertices": supported, "candidateStageM": level, "stageBasis": basis, "stageReference": reference,
            "sourceDemStageM": stage_on_native_shape, "positiveDepthCoveragePercent": dem[key]["surveyedPositiveDepthPercent"],
            "vettedFixtureDayzBounds": vetted.get(key, {}).get("dayzBounds"),
        })
    index = shapely.STRtree(masks)
    by_key = {row["osmId"]: row for row in rows}
    body_ids = list(by_key)
    for at, row in enumerate(rows):
        if row["status"] != "stage_and_geometry_candidate":
            continue
        intersects_candidate = [body_ids[other] for other in index.query(masks[at], predicate="intersects") if other != at
                                and by_key[body_ids[other]]["status"] in ("stage_and_geometry_candidate", "shared_bed_requires_partition")
                                and masks[at].intersection(masks[other]).area > 0.000001]
        if intersects_candidate:
            row.update(status="shared_bed_requires_partition", overlappingUnpartitionedIds=sorted(intersects_candidate))

    official = [official_status(properties, geometry, body_ids, index, masks, by_key, frame)
                for properties, geometry in open_source_shapes(args.normalized_hydrology)]
    district_counts = defaultdict(Counter)
    for row in rows:
        for district in row["districtIds"]:
            district_counts[district][row["status"]] += 1
    rows.sort(key=lambda row: (-row["maskedWetAreaM2"], row["osmId"]))
    args.out.mkdir(parents=True, exist_ok=False)
    json_file(args.out / "water-activation-index.json", {
        "world": frame_data["world"], "crs": CRS, "heightSourceSha256": dem_file["sourceHeightSha256"],
        "shorelineSources": provenance, "sourceReachReportSha256": digest(args.reach_report),
        "nativeStatus": "data_preparation_candidates_require_runtime_collision_and_travel_tests",
        "interpolationSupportHalfWidthMeters": frame.step, "fixedStageRegistrySha256": digest(gauges_path),
        "officialOutlineCounts": dict(Counter(row["status"] for row in official)),
        "bodyStatusCounts": dict(Counter(row["status"] for row in rows)),
        "districtBodyStatusCounts": dict(sorted(district_counts.items())),
        "firstBatchBodyIds": [row["osmId"] for row in rows if row["status"] == "stage_and_geometry_candidate"],
        "osmBodies": rows, "officialWetOutlines": official,
    })
    print(f"Indexed raster support for {len(rows)} OSM bodies and {len(official)} authoritative open outlines")


if __name__ == "__main__":
    main()
