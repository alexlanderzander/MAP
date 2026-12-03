#!/usr/bin/env python3
"""Compare official districts to the terrain frame and processed building source tiles."""

import argparse
import hashlib
import json
from pathlib import Path

from shapely import unary_union
from shapely.geometry import box, shape

from build_boundaries import ROOT, feature, load_features


def read_json(path):
    return json.loads(path.read_bytes())


def rectangle(bounds):
    west, south, east, north = bounds
    if not (west < east and south < north):
        raise ValueError(f"Invalid coordinate bounds {bounds}")
    return box(west, south, east, north)


def building_batch(path, frame, mode):
    document = read_json(path)
    if (
        document["format"] != "berlin-absolute-city-buildings-1"
        or document["mode"] != mode
        or document["world"] != frame["world"]
        or document["crs"] != frame["crs"]
        or document["dayzOriginUtm"] != frame["bbox"][:2]
    ):
        raise ValueError(f"{path}: unexpected building manifest or coordinate frame")
    tiles = document["tiles"]
    if (
        not tiles
        or document["completedTiles"] != len(tiles)
        or len({tile["tile"] for tile in tiles}) != len(tiles)
        or document["completedTiles"] > document["expectedTiles"]
    ):
        raise ValueError(f"{path}: inconsistent processed tile records")
    requested = rectangle(document["requestedBounds"])
    if not rectangle(frame["bbox"]).covers(requested):
        raise ValueError(f"{path}: requested bounds extend outside the terrain")
    tile_rectangles = [rectangle(tile["bounds"]) for tile in tiles]
    if any(tile.intersection(requested).area <= 0 for tile in tile_rectangles):
        raise ValueError(f"{path}: a processed tile is outside the requested bounds")
    return (
        unary_union(tile_rectangles).intersection(requested),
        {
            "expectedTiles": document["expectedTiles"],
            "completedTiles": document["completedTiles"],
            "sourceComplete": document["sourceComplete"],
            "status": document["status"],
            "terrainWrpSha256": document["terrainWrpSha256"],
            "counts": document["counts"],
        },
    )


def audit(args):
    frame_path = ROOT / "DataSources/berlin_dayz_area.json"
    frame = read_json(frame_path)
    terrain = rectangle(frame["bbox"])
    districts = {}
    for item in load_features(args.districts, 12):
        props = item["properties"]
        district_id = props["name"]
        if district_id in districts:
            raise ValueError(f"Duplicate ALKIS district {district_id}")
        districts[district_id] = feature(item, district_id, props["namgem"])
    if set(districts) != {f"110000{i:02d}" for i in range(1, 13)}:
        raise ValueError("Berlin district IDs must be exactly 11000001 to 11000012")

    report = read_json(args.district_source_coverage)
    if report["schema"] != "riffy-berlin-district-source-coverage-v1" or report["crs"] != frame["crs"]:
        raise ValueError("Expected the Berlin district source-coverage report in EPSG:25833")
    counts = {row["id"]: row for row in report["districts"]}
    if len(report["districts"]) != 12 or counts.keys() != districts.keys():
        raise ValueError("Official districts and district source report do not match")
    assigned_footprints = sum(row["sources"]["buildingFootprints"] for row in counts.values())
    if (
        any(row["sources"]["buildingFootprints"] <= 0 for row in counts.values())
        or assigned_footprints + report["unassignedToDistricts"]["buildingFootprints"]
        != report["sourceTotals"]["buildingFootprints"]
    ):
        raise ValueError("Footprint counts do not reconcile across districts")

    audited_area, lod2_audit = building_batch(args.lod2_audit, frame, "source_audit")
    exported_area, lod2_geometry = building_batch(args.lod2_geometry, frame, "geometry")
    rows = []
    geometries = []
    for district_id, item in sorted(districts.items()):
        name = item["properties"]["name"]
        if name != counts[district_id]["name"]:
            raise ValueError(f"District name mismatch for {district_id}")
        geometry = shape(item["geometry"])
        if not terrain.covers(geometry):
            raise ValueError(f"{name} extends outside the terrain frame")
        geometries.append(geometry)
        rows.append(
            {
                "id": district_id,
                "name": name,
                "alkisBuildingFootprintRecords": counts[district_id]["sources"]["buildingFootprints"],
                "districtAreaM2": round(geometry.area, 2),
                "distanceToTerrainEdgeM": round(geometry.distance(terrain.boundary), 2),
                "areaOutsideAuditedLod2TileBoundsM2": round(geometry.difference(audited_area).area, 2),
                "areaInsideGeometryExportTileBoundsM2": round(geometry.intersection(exported_area).area, 2),
            }
        )
    city = unary_union(geometries)
    return {
        "schema": "riffy-berlin-district-building-source-extent-1",
        "world": frame["world"],
        "crs": frame["crs"],
        "terrainBounds": frame["bbox"],
        "officialDistrictsInsideTerrain": len(rows),
        "cityAreaM2": round(city.area, 2),
        "cityAreaOutsideAuditedLod2TileBoundsM2": round(city.difference(audited_area).area, 2),
        "cityAreaInsideGeometryExportTileBoundsM2": round(city.intersection(exported_area).area, 2),
        "districts": rows,
        "lod2FootprintAudit": lod2_audit,
        "lod2GeometryExport": lod2_geometry,
        "sourceSha256": {
            name: hashlib.sha256(path.read_bytes()).hexdigest()
            for name, path in {
                "terrainFrame": frame_path,
                "officialDistricts": args.districts,
                "districtSourceCoverage": args.district_source_coverage,
                "lod2FootprintAudit": args.lod2_audit,
                "lod2GeometryExport": args.lod2_geometry,
            }.items()
        },
        "scope": (
            "Official district polygons intersected with unions of processed source tile rectangles. "
            "Tile areas do not measure where building records exist. Compiled P3D counts, inspected "
            "enterable buildings and in-game acceptance per district require separate evidence."
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("districts", "district-source-coverage", "lod2-audit", "lod2-geometry", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    report = audit(args)
    with args.out.open("x", encoding="utf-8") as output:
        json.dump(report, output, ensure_ascii=False, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
