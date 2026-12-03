#!/usr/bin/env python3
"""Verify and summarize Berlin building candidates against all twelve ALKIS districts."""

import argparse
from collections import Counter
import json
import math
from pathlib import Path

from shapely import STRtree, prepare
from shapely.geometry import shape

from city_batch import sha256, write_json


CRS = "EPSG:25833"
ALKIS_CRS = "urn:ogc:def:crs:EPSG::25833"
DISTRICT_IDS = {f"{index:02d}" for index in range(1, 13)}
# Both failures rule out a ground-floor opening at the minimum planned dimensions.
# Entrances, stairs and disconnected volumes remain candidates for manual work.
UNSUITABLE = {
    "footprint_too_small_for_clear_entrance_and_room",
    "surveyed_facade_too_low_for_a_doorway",
}


def read_json(path):
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def district_polygons(path):
    collection = read_json(path)
    if collection["type"] != "FeatureCollection" or collection["crs"]["properties"]["name"] != ALKIS_CRS:
        raise ValueError(f"{path}: expected normalized ALKIS district boundaries in {CRS}")
    districts = {}
    for item in collection["features"]:
        identifier = item["id"]
        polygon = shape(item["geometry"])
        if (identifier in districts or polygon.is_empty or not polygon.is_valid
                or polygon.geom_type not in ("Polygon", "MultiPolygon")):
            raise ValueError(f"{path}: invalid or duplicate district {identifier}")
        districts[identifier] = (item["properties"]["name"], polygon)
    if districts.keys() != DISTRICT_IDS:
        raise ValueError(f"{path}: expected exactly twelve districts numbered 01 to 12")
    return sorted(districts.items())


def checked_placements(batch, tile):
    folder = batch / tile["tile"]
    path = folder / "placements.json"
    if (folder.is_symlink() or path.is_symlink()
            or tile["placements"] != f"{tile['tile']}/placements.json"):
        raise ValueError(f"{path}: expected the planned local placements file")
    state = read_json(folder / "tile-state.json")
    if state["tile"] != tile or state["sha256"]["placements.json"] != sha256(path):
        raise ValueError(f"{path}: candidate placements do not match the verified tile state")
    placements = read_json(path)
    if (placements["world"] != "berlinfull" or placements["tile"] != tile["tile"]
            or placements["crs"] != CRS or len(placements["buildings"]) != tile["counts"]["exportedBuildings"]):
        raise ValueError(f"{path}: inconsistent building export metadata")
    return placements["buildings"]


def record_candidate(summary, building, footprint, origin):
    summary["footprints"] += 1
    bases = summary["footprintBases"]
    bases[building["footprintBasis"]] += 1
    west, south, east, north = footprint.bounds
    x, _, z = building["dayzXYZ"]
    offset = math.hypot(x + origin[0] - (west + east) / 2, z + origin[1] - (south + north) / 2)
    if not math.isfinite(offset):
        raise ValueError(f"{building['id']}: invalid footprint anchor")
    summary["largestSourceAnchorOffsetM"] = max(summary["largestSourceAnchorOffsetM"], offset)

    interior = building["interior"]
    if interior["status"] == "exterior_only":
        reason = interior["reason"]
        summary["exteriorOnlyReasons"][reason] += 1
        summary["dimensionExclusions" if reason in UNSUITABLE else "unresolvedInteriors"] += 1
        return
    if interior["mode"] not in ("ground_floor", "entry_room") or not interior["lootSlots"]:
        raise ValueError(f"{building['id']}: incomplete proposed interior")
    summary["interiors"][interior["mode"]] += 1
    summary["terrainAdjustedInteriorCandidates"] += int(interior["terrainAdapted"])
    summary["candidateLootPoints"] += len(interior["lootSlots"])


def district_report(batch, boundaries):
    manifest_path = batch / "manifest.json"
    manifest = read_json(manifest_path)
    plan = read_json(batch / "batch-plan.json")
    if (manifest["world"] != "berlinfull" or manifest["mode"] != "geometry" or manifest["crs"] != CRS
            or plan["mode"] != "geometry" or manifest["requestedBounds"] != plan["requestedBounds"]
            or manifest["completedTiles"] != len(manifest["tiles"]) or manifest["expectedTiles"] != len(plan["tiles"])):
        raise ValueError(f"{batch}: expected a matching Berlin geometry manifest and batch plan")
    origin = manifest["dayzOriginUtm"]
    if origin != plan["terrainBounds"][:2] or manifest["terrainWrpSha256"] != plan["terrainWrpSha256"]:
        raise ValueError(f"{batch}: geometry and terrain frame differ")
    districts = district_polygons(boundaries)
    polygons = [polygon for _, (_, polygon) in districts]
    for polygon in polygons:
        prepare(polygon)
    district_index = STRtree(polygons)
    results = [{"id": identifier, "name": name, "footprints": 0, "footprintBases": Counter(),
                "interiors": Counter(), "exteriorOnlyReasons": Counter(), "dimensionExclusions": 0,
                "unresolvedInteriors": 0, "largestSourceAnchorOffsetM": 0.0, "candidateLootPoints": 0,
                "terrainAdjustedInteriorCandidates": 0}
               for identifier, (name, _) in districts]
    cross_district = outside_district = 0
    for tile, planned in zip(manifest["tiles"], plan["tiles"]):
        if (tile["tile"], tile["sourceUrl"], tile["bounds"]) != (planned["id"], planned["url"], planned["bounds"]):
            raise ValueError(f"{tile['tile']}: unexpected tile for geometry batch")
        for building in checked_placements(batch, tile):
            footprint = shape(building["footprintUtm"])
            if footprint.is_empty or not footprint.is_valid or footprint.geom_type not in ("Polygon", "MultiPolygon"):
                raise ValueError(f"{building['id']}: invalid candidate footprint")
            overlaps = []
            for index in district_index.query(footprint):
                district = polygons[index]
                if district.covers(footprint):
                    overlaps.append((footprint.area, int(index)))
                elif district.intersects(footprint):
                    area = footprint.intersection(district).area
                    if area > 0:
                        overlaps.append((area, int(index)))
            if not overlaps:
                outside_district += 1
                continue
            cross_district += int(len(overlaps) > 1)
            _, index = max(overlaps, key=lambda match: (match[0], -match[1]))
            record_candidate(results[index], building, footprint, origin)
    for row in results:
        proposed = sum(row["interiors"].values())
        denominator = row["footprints"] - row["dimensionExclusions"]
        row["interiorCandidateFraction"] = round(proposed / denominator, 6) if denominator else None
        row["largestSourceAnchorOffsetM"] = round(row["largestSourceAnchorOffsetM"], 6) if row["footprints"] else None
    if sum(row["footprints"] for row in results) + outside_district != manifest["counts"]["exportedBuildings"]:
        raise ValueError(f"{batch}: counted placements do not agree with the manifest total")
    return {
        "format": "berlin-building-district-candidates-1",
        "districtBoundariesSha256": sha256(boundaries),
        "geometryManifestSha256": sha256(manifest_path),
        "terrainWrpSha256": plan["terrainWrpSha256"],
        "scope": {"requestedBounds": manifest["requestedBounds"], "catalogSha256": plan["feedSha256"],
                  "expectedTiles": manifest["expectedTiles"], "completedTiles": manifest["completedTiles"],
                  "wholeCityCatalogProcessed": bool(plan["feedSha256"] and not manifest["errors"]
                      and plan["requestedBounds"] == plan["terrainBounds"]
                      and manifest["completedTiles"] == manifest["expectedTiles"])},
        "sourceIssuesWithoutDistrictAssignment": manifest["counts"]["sourceIssues"],
        "footprintsOutsideBerlin": outside_district,
        "footprintsCrossingDistrictBoundaries": cross_district,
        "districts": results,
        "nativeValidationPending": ["interior_access", "loot", "remaining_placeholders", "native_model_overlaps",
                                    "final_placement_offsets", "Windows_visuals"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True, type=Path)
    parser.add_argument("--districts", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.out.exists() or args.out.is_symlink():
        parser.error("--out must be a new file")
    write_json(args.out, district_report(args.batch, args.districts))


if __name__ == "__main__":
    main()
