#!/usr/bin/env python3
"""List measured depths and missing independent water-stage references across Berlin."""

import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path

import shapefile
import shapely
from shapely import affinity
from shapely.geometry import box, shape

from build_boundaries import ALKIS_LICENSE, CRS, ROOT
from build_wannsee_water import BATHYMETRY_SOURCE, digest
from build_watershed import load_surveys


def water_bodies(network, metadata):
    entries = defaultdict(list)
    names = {}
    dx, dz = metadata["terrainBuilderOffset"]
    extent = box(*metadata["sourceBounds"])
    with shapefile.Reader(str(network / "water_areas.shp")) as reader:
        for item in reader.iterShapeRecords(fields=["OSM_ID", "NAME", "WATER_TYPE"]):
            props = item.record.as_dict()
            geometry = affinity.translate(shape(item.shape.__geo_interface__), xoff=-dx, yoff=-dz)
            if not geometry.is_valid:
                geometry = shapely.make_valid(geometry)
            geometry = geometry.intersection(extent)
            if geometry.area:
                osm_id = props["OSM_ID"]
                entries[osm_id].append(geometry)
                names[osm_id] = (props["NAME"], props["WATER_TYPE"])
    return [(osm_id, *names[osm_id], shapely.union_all(parts)) for osm_id, parts in sorted(entries.items())]


def build(args):
    metadata = json.loads((args.network / "network-manifest.json").read_text(encoding="utf-8"))
    frame = json.loads((ROOT / "DataSources/berlin_dayz_area.json").read_text(encoding="utf-8"))
    if metadata["sourceCrs"] != frame["crs"] or metadata["sourceBounds"] != frame["bbox"]:
        raise ValueError("OSM water polygons do not match the BerlinFull terrain")
    district_source = json.loads(args.districts.read_text(encoding="utf-8"))
    if district_source["crs"]["properties"]["name"] != CRS:
        raise ValueError("Normalized districts must be EPSG:25833")
    districts = [(item["id"], shape(item["geometry"])) for item in district_source["features"]]
    registry = json.loads(args.registry.read_text(encoding="utf-8"))
    stage_map = {
        body["osmId"]: (name, basin["surfaceHeight"])
        for name, basin in registry["basins"].items() for body in basin["waterBodies"]
    }

    surveys = load_surveys(args.depth)
    invalid = {ref for ref, depth, geometry in surveys if not geometry.is_valid or (
        depth is not None and (not math.isfinite(depth) or depth < 0)
    )}
    unmeasured = [ref for ref, depth, _ in surveys if depth is None]
    valid = [item for item in surveys if item[0] not in invalid and item[1] is not None]
    indexed = shapely.STRtree([geometry for _, _, geometry in valid])
    district_counts = defaultdict(Counter)
    status_counts = Counter()
    result = []
    for osm_id, name, kind, lake in water_bodies(args.network, metadata):
        bands = []
        positive = []
        for index in indexed.query(lake, predicate="intersects"):
            _, depth, geometry = valid[index]
            part = lake.intersection(geometry)
            if part.area:
                bands.append(part)
                if depth > 0:
                    positive.append(part)
        coverage = shapely.union_all(bands).area
        positive_coverage = shapely.union_all(positive).area
        district_ids = [key for key, geometry in districts if lake.intersection(geometry).area > 0]
        stage = stage_map.get(osm_id)
        status = "survey_and_stage_configured" if positive_coverage and stage else (
            "depth_only_requires_local_stage" if positive_coverage else "no_positive_depth_band_in_supplied_survey"
        )
        status_counts[status] += 1
        for district in district_ids:
            district_counts[district][status] += 1
        result.append({
            "osmId": osm_id, "name": name, "kind": kind, "districtIds": district_ids,
            "bounds": [round(n, 3) for n in lake.bounds], "mappedAreaM2": round(lake.area, 2),
            "surveyedAreaM2": round(coverage, 2), "positiveDepthAreaM2": round(positive_coverage, 2),
            "positiveDepthCoveragePercent": round(100 * positive_coverage / lake.area, 3),
            "sourceDepthBandCount": len(bands), "status": status, "basin": stage[0] if stage else None,
            "registeredStageM": stage[1] if stage else None,
        })
    return {
        "world": frame["world"], "crs": frame["crs"], "bbox": frame["bbox"],
        "framework": "mapped bodies in the pinned Berlin OSM extract, not the entirety of outside Brandenburg",
        "osmSource": metadata["sourceUrl"], "osmAttribution": metadata["attribution"],
        "depthSource": BATHYMETRY_SOURCE, "depthLicense": ALKIS_LICENSE, "depthSourceSha256": digest(args.depth),
        "sourceDepthBandCount": len(surveys), "invalidDepthBandsSkipped": sorted(invalid),
        "bandsWithoutMeasuredDepth": unmeasured, "statusCounts": dict(status_counts),
        "districtMembershipCounts": {key: district_counts[key] for key, _ in districts},
        "waterBodies": result,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("network", "depth", "districts", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--registry", type=Path, default=ROOT / "DataSources/berlin_water_stages.json")
    args = parser.parse_args()
    report = build(args)
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
        file.write("\n")
    print(f"{len(report['waterBodies'])} mapped water bodies indexed against {report['sourceDepthBandCount']} official depth bands")
    print(report["statusCounts"])


if __name__ == "__main__":
    main()
