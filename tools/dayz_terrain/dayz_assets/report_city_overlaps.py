#!/usr/bin/env python3
"""Locate overlapping candidate building envelopes in the verified Berlin export."""

import argparse
from collections import Counter
import gzip
from io import TextIOWrapper
import json
import math
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from shapely import STRtree, from_wkb
from shapely.geometry import shape

from city_batch import sha256, write_json
from report_city_districts import CRS, checked_placements, district_polygons, read_json


MIN_AREA = 0.0001
MIN_VERTICAL = 0.01


def overlap(first, interval, second, other_interval):
    vertical = min(interval[1], other_interval[1]) - max(interval[0], other_interval[0])
    if vertical <= MIN_VERTICAL:
        return None
    intersection = first.intersection(second)
    if intersection.area <= MIN_AREA:
        return None
    return intersection, vertical


def checked_models(batch, tile):
    name = tile["tile"]
    path = batch / name / "geometry.json"
    if path.is_symlink() or tile["geometry"] != f"{name}/geometry.json":
        raise ValueError(f"{path} does not match the verified geometry path")
    state = read_json(path.parent / "tile-state.json")
    if state["sha256"]["geometry.json"] != sha256(path):
        raise ValueError(f"{path} does not match the verified geometry digest")
    models = {model["cityGmlId"]: model for model in read_json(path)["buildings"]}
    placements = checked_placements(batch, tile)
    if len(models) != len(placements) or models.keys() != {item["id"] for item in placements}:
        raise ValueError(f"{name} has inconsistent geometry and placement records")
    for building in placements:
        model = models[building["id"]]
        if model["name"] != building["name"] or model["dayzXYZ"] != building["dayzXYZ"]:
            raise ValueError(f"{model['name']} has a different anchor in the placement file")
        base = building["dayzXYZ"][1]
        interval = (base + model["collisionBottom"], base + model["collisionTop"])
        if not all(map(math.isfinite, interval)) or interval[1] <= interval[0]:
            raise ValueError(f"{model['name']} has an invalid vertical envelope")
        footprint = shape(building["footprintUtm"])
        if footprint.is_empty or not footprint.is_valid or footprint.area <= MIN_AREA:
            raise ValueError(f"{model['name']} has an invalid footprint")
        yield building["id"], footprint, interval


def scan(batch, manifest, districts, database, stream):
    origin_x, origin_z = manifest["dayzOriginUtm"]
    district_geometries = [polygon for _, (_, polygon) in districts]
    district_index = STRtree(district_geometries)
    by_district = Counter()
    seen = 0
    pairs = 0
    nearly_identical = 0
    with sqlite3.connect(database) as db:
        db.executescript("""
            PRAGMA cache_size = -4096;
            CREATE TABLE footprints (
                key INTEGER PRIMARY KEY, official TEXT UNIQUE, polygon BLOB, low REAL, high REAL
            );
            CREATE VIRTUAL TABLE spatial USING rtree(key, west, east, south, north, low, high);
        """)
        for tile in manifest["tiles"]:
            with db:
                for official, footprint, height in checked_models(batch, tile):
                    west, south, east, north = footprint.bounds
                    search = (west - origin_x, east - origin_x, south - origin_z, north - origin_z, *height)
                    for peer, data, low, high in db.execute("""
                        SELECT f.official,f.polygon,f.low,f.high FROM spatial s JOIN footprints f USING (key)
                        WHERE s.east > ? AND s.west < ? AND s.north > ? AND s.south < ?
                            AND s.high > ? AND s.low < ?
                        ORDER BY s.key
                    """, search):
                        other = from_wkb(data)
                        result = overlap(footprint, height, other, (low, high))
                        if result is None:
                            continue
                        common, vertical = result
                        hits = [districts[index][0] for index in district_index.query(common, predicate="intersects")
                                if common.intersection(district_geometries[index]).area > MIN_AREA]
                        by_district.update(hits or ["outsideBerlin"])
                        ratio = common.area / max(footprint.area, other.area)
                        pairs += 1
                        nearly_identical += int(ratio >= 0.99)
                        stream.write(json.dumps({
                            "buildings": sorted([official, peer]), "districts": sorted(hits),
                            "sharedAreaM2": round(common.area, 6), "sharedHeightM": round(vertical, 6),
                            "largerFootprintFraction": round(ratio, 6),
                        }, separators=(",", ":"), ensure_ascii=True) + "\n")
                    seen += 1
                    db.execute("INSERT INTO footprints VALUES (?,?,?,?,?)", (seen, official, footprint.wkb, *height))
                    db.execute("INSERT INTO spatial VALUES (?,?,?,?,?,?,?)", (seen, *search))
    if seen != manifest["counts"]["exportedBuildings"]:
        raise ValueError("The scan count does not match the verified geometry manifest")
    return {
        "buildings": seen, "overlappingEnvelopePairs": pairs, "nearIdenticalFootprintPairs": nearly_identical,
        "districtPairs": {identifier: by_district[identifier] for identifier, _ in districts},
        "pairsOutsideBerlin": by_district["outsideBerlin"],
    }


def report(batch, boundary_path, output):
    manifest_path = batch / "manifest.json"
    manifest = read_json(manifest_path)
    if (manifest["world"] != "berlinfull" or manifest["crs"] != CRS or manifest["mode"] != "geometry"
            or manifest["completedTiles"] != len(manifest["tiles"])):
        raise ValueError("Expected the verified BerlinFull geometry manifest")
    districts = district_polygons(boundary_path)
    if output.exists() or output.is_symlink():
        raise ValueError("Choose a new overlap report directory")
    with TemporaryDirectory(prefix=".berlin-overlap-", dir=output.parent) as temp:
        work = Path(temp)
        result = work / "report"
        result.mkdir()
        with (result / "pairs.jsonl.gz").open("xb") as file, gzip.GzipFile(
                filename="", fileobj=file, mode="wb", mtime=0) as zipped:
            with TextIOWrapper(zipped, encoding="utf-8") as stream:
                summary = scan(batch, manifest, districts, work / "overlaps.sqlite", stream)
        write_json(result / "summary.json", {
            "format": "berlin-surveyed-envelope-overlaps-1",
            "geometryManifestSha256": sha256(manifest_path), "districtsSha256": sha256(boundary_path),
            "terrainWrpSha256": manifest["terrainWrpSha256"],
            "scannedTiles": manifest["completedTiles"], "plannedTiles": manifest["expectedTiles"],
            "assessment": "source_footprint_and_vertical_envelope", **summary,
        })
        result.rename(output)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("batch", "districts", "out"):
        parser.add_argument("--" + field, type=Path, required=True)
    args = parser.parse_args()
    summary = report(args.batch, args.districts, args.out)
    print(f"{summary['buildings']} building envelopes, {summary['overlappingEnvelopePairs']} overlap pairs")


if __name__ == "__main__":
    main()
