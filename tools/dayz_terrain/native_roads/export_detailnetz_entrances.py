#!/usr/bin/env python3
"""Export an auditable subset of official surface axes for building entrance selection."""

import argparse
from collections import Counter
from contextlib import closing
import math
import os
from pathlib import Path
import re
import sqlite3
from tempfile import NamedTemporaryFile, TemporaryDirectory

import shapely
from shapely.geometry import box, shape

from prepare_detailnetz import CRS_URN, GROUND_STREET, DRIVE_CLASSES, check_manifest, dump_json, pages, sha256


SURFACE_TYPES = GROUND_STREET | {"FUWE", "VWEG", "WWEG", "ZG", "PARK", "PLAT", "PLFO", "PAPL"}
SURFACE_CLASSES = DRIVE_CLASSES | {"F", "R", "X", "Z", "Q", "W"}
LOD_TILE = re.compile(r"LoD2_(\d{3})_(\d{4})")


def selection(capture_bounds, tiles, bounds, margin):
    source = box(*capture_bounds)
    if not math.isfinite(margin) or margin < 0:
        raise ValueError("The search margin must be a nonnegative metre value")
    if tiles:
        polygons = []
        for tile in tiles:
            match = LOD_TILE.fullmatch(tile)
            if match is None:
                raise ValueError(f"{tile}: expected an official 1 km LoD2 tile ID")
            east, north = (int(value) * 1000 for value in match.groups())
            polygons.append(box(east, north, east + 1000, north + 1000))
        area = shapely.union_all(polygons)
    else:
        west, south, east, north = bounds or capture_bounds
        if not (all(map(math.isfinite, (west, south, east, north))) and west < east and south < north):
            raise ValueError("Invalid Detailnetz selection bounds")
        area = box(west, south, east, north)
    if not source.covers(area):
        raise ValueError("Requested area exceeds the verified WFS capture")
    return area.buffer(margin, join_style=2).intersection(source)


def classify(feature, window):
    props = feature["properties"]
    if type(props["verkehrsebene"]) is not int:
        return "missing_level"
    if props["verkehrsebene"] != 0:
        return "separate_level"
    if props["strassenklasse2"] not in SURFACE_TYPES or props["strassenklasse"] not in SURFACE_CLASSES:
        return "unselected_surface_type"
    geometry = feature["geometry"]
    if geometry is None or geometry["type"] not in ("LineString", "MultiLineString"):
        return "missing_centerline"
    surveyed = shape(geometry)
    if surveyed.is_empty or not surveyed.is_valid or surveyed.has_z or surveyed.length <= 1e-5:
        return "invalid_centerline"
    return "selected" if window.intersects(surveyed) else "outside_search_window"


def write_collection(db, metadata, out):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=out.parent, delete=False) as file:
        scratch = Path(file.name)
        try:
            file.write(dump_json(metadata)[:-1] + ',"features":[')
            first = True
            for (record,) in db.execute("SELECT body FROM roads WHERE body IS NOT NULL ORDER BY id"):
                if not first:
                    file.write(",")
                file.write(record)
                first = False
            file.write("]}\n")
            file.close()
            # Publish only a complete collection, and preserve an existing user file.
            os.link(scratch, out)
        finally:
            scratch.unlink(missing_ok=True)


def export(source, tiles, bounds, margin, out):
    capture = check_manifest(source)
    road_source = capture["sources"]["roads"]
    area = selection(capture["bounds"], tiles, bounds, margin)
    shapely.prepare(area)
    counts = Counter()
    with TemporaryDirectory(prefix="detailnetz-entrances-") as directory, closing(
            sqlite3.connect(Path(directory) / "entrances.sqlite")) as db:
        db.executescript("PRAGMA cache_size=-4096; PRAGMA synchronous=OFF;"
                         "CREATE TABLE roads (id TEXT PRIMARY KEY, body TEXT);")
        for feature in pages(source.parent.resolve(), road_source):
            state = classify(feature, area)
            counts[state] += 1
            db.execute("INSERT INTO roads VALUES (?,?)",
                       (feature["id"], dump_json(feature) if state == "selected" else None))
        count = counts["selected"]
        metadata = {
            "type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": CRS_URN}},
            "numberMatched": count, "numberReturned": count,
            "roadReference": {"version": 1, "sourceManifestSha256": sha256(source),
                "sourceUrl": road_source["url"], "license": road_source["license"],
                "sourcePageSha256": [page["sha256"] for page in road_source["artifacts"]],
                "tiles": sorted(tiles), "captureBoundsUtm": capture["bounds"],
                "searchBoundsUtm": area.bounds, "requestedMarginM": margin, "decisions": counts,
                "geometry": "original_unsimplified_wfs_features", "purpose": "entrance_orientation_reference"},
        }
        write_collection(db, metadata, out)
    return count, road_source["expected_features"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="Verified Rust City Import source manifest")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--tile", action="append", default=[], help="Official LoD2 tile, repeat for a shared batch")
    scope.add_argument("--bounds", type=float, nargs=4, help="EPSG:25833 bounds; defaults to the WFS capture")
    parser.add_argument("--margin-m", type=float, default=100, help="Entrance search margin around the selected area")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists() or args.out.is_symlink():
        parser.error("--out must be a new GeoJSON file")
    selected, verified = export(args.source, args.tile, args.bounds, args.margin_m, args.out)
    print(f"{selected} unmodified surface axes selected from {verified} verified Detailnetz features")


if __name__ == "__main__":
    main()
