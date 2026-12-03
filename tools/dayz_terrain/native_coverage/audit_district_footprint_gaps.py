#!/usr/bin/env python3
"""Find official building footprints outside the Berlin LoD2 tile coverage."""

import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import re
import sys
from xml.etree import ElementTree

from shapely import unary_union
from shapely.geometry import Point, box, shape

from audit_district_building_coverage import building_batch, read_json
from build_boundaries import ROOT, feature, load_features

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dayz_assets"))
from alkis_index import FootprintIndex
from city_batch import sha256

ATOM_LINK = "{http://www.w3.org/2005/Atom}link"
LOD2_URL = re.compile(r"https://gdi\.berlin\.de/data/a_lod2/atom/(LoD2_(\d{3})_(\d{4}))\.zip")


def grid_bounds(bounds):
    west, south, east, north = bounds
    for x in range(math.floor(west / 1000), math.ceil(east / 1000)):
        for y in range(math.floor(south / 1000), math.ceil(north / 1000)):
            yield (x, y), (x * 1000, y * 1000, (x + 1) * 1000, (y + 1) * 1000)


def districts(source):
    result = {}
    for record in load_features(source, 12):
        properties = record["properties"]
        row = feature(record, properties["name"], properties["namgem"])
        key = row["id"]
        if key in result:
            raise ValueError(f"{source}: duplicate district {key}")
        result[key] = (row["properties"]["name"], shape(row["geometry"]))
    if set(result) != {f"110000{i:02d}" for i in range(1, 13)}:
        raise ValueError("Expected the twelve official Berlin districts")
    return result


def catalog_in_frame(feed, frame):
    terrain = box(*frame["bbox"])
    catalog = {}
    for link in ElementTree.parse(feed).iter(ATOM_LINK):
        url = link.get("href", "")
        match = LOD2_URL.fullmatch(url)
        if match:
            tile, east, north = match.groups()
            x, y = int(east) * 1000, int(north) * 1000
            bounds = [x, y, x + 1000, y + 1000]
            if box(*bounds).intersection(terrain).area > 0:
                catalog[tile] = (url, bounds)
    return catalog


def audited_tiles(manifest, feed, frame):
    cover, audit = building_batch(manifest, frame, "source_audit")
    plan = read_json(manifest.with_name("batch-plan.json"))
    catalog = catalog_in_frame(feed, frame)
    by_id = {row["tile"]: row for row in read_json(manifest)["tiles"]}
    if (
        plan["mode"] != "source_audit"
        or plan["requestedBounds"] != frame["bbox"]
        or plan["feedSha256"] != sha256(feed)
        or catalog != {row["id"]: (row["url"], row["bounds"]) for row in plan["tiles"]}
        or catalog != {key: (row["sourceUrl"], row["bounds"]) for key, row in by_id.items()}
        or audit["expectedTiles"] != audit["completedTiles"]
    ):
        raise ValueError("The audit does not cover every catalog tile in the Berlin terrain")
    return cover, by_id


def gap_footprints(index, gap, frame):
    features = {}
    selections = {}
    cells = 0
    if gap.is_empty:
        return cells, features, selections
    for cell, bounds in grid_bounds(gap.bounds):
        region = gap.intersection(box(*bounds))
        if region.area == 0:
            continue
        cells += 1
        bounds = box(*bounds).intersection(box(*frame["bbox"])).bounds
        for row in index.query(bounds):
            uncovered_area = region.intersection(row.geometry).area
            if uncovered_area <= 0:
                continue
            features[row.feature_id] = row
            # Assign a straddling footprint to the cell with its largest uncovered portion.
            score = (uncovered_area, cell)
            if row.feature_id not in selections or score > selections[row.feature_id]:
                selections[row.feature_id] = score
    return cells, features, selections


def neighbor_identities(audit_folder, audited, occupied_cells, uuids):
    tiles = {
        f"LoD2_{x + dx}_{y + dy}"
        for x, y in occupied_cells
        for dx in (-1, 0, 1)
        for dy in (-1, 0, 1)
    }
    matches = defaultdict(list)
    checked = {}
    for tile in sorted(tiles & audited.keys()):
        folder = audit_folder / tile
        state = read_json(folder / "tile-state.json")
        artifact = folder / "identities.jsonl"
        digest = sha256(artifact)
        if state["tile"] != audited[tile] or state["sha256"]["identities.jsonl"] != digest:
            raise ValueError(f"{tile}: the audited LoD2 identity artifact changed")
        checked[tile] = digest
        with artifact.open(encoding="utf-8") as source:
            for line in source:
                name, _, _ = json.loads(line)
                if name in uuids:
                    matches[name].append(tile)
    return checked, matches


def raster_inventory(path, frame):
    source = read_json(path)
    if source["crs"] != frame["crs"] or source["bounds"] != frame["bbox"]:
        raise ValueError("The raster inventory belongs to a different terrain frame")
    return {
        name: {row["path"]: row["sha256"] for row in source["sources"][name]["artifacts"]}
        for name in ("DGM1", "bDOM")
    }


def report(args):
    frame_path = ROOT / "DataSources" / "berlin_dayz_area.json"
    frame = read_json(frame_path)
    zones = districts(args.districts)
    city = unary_union([geometry for _, geometry in zones.values()])
    if not box(*frame["bbox"]).covers(city):
        raise ValueError("Official district territory extends outside the terrain")
    cover, tile_records = audited_tiles(args.lod2_audit, args.lod2_feed, frame)
    gap = city.difference(cover)
    with FootprintIndex(args.alkis_index) as index:
        if index.bounds != tuple(frame["bbox"]):
            raise ValueError("The ALKIS index covers a different terrain frame")
        gap_cells, selected, priority = gap_footprints(index, gap, frame)
        index_sha = index.receipt["sha256"]
    occupied = {cell for _, cell in priority.values()}
    checked, matches = neighbor_identities(args.lod2_audit.parent, tile_records, occupied,
                                          {row.uuid for row in selected.values() if row.uuid})
    rasters = raster_inventory(args.raster_source, frame)
    items = defaultdict(list)
    district_counts = defaultdict(Counter)
    for key, row in sorted(selected.items()):
        west, south, east, north = row.geometry.bounds
        midpoint = Point((west + east) / 2, (south + north) / 2)
        district = next((name for name, (_, geometry) in sorted(zones.items()) if geometry.covers(midpoint)),
                        None)
        wholly_outside = cover.intersection(row.geometry).area == 0
        nearby_matches = sorted(set(matches[row.uuid]))
        district_counts[district]["gapFootprints"] += 1
        district_counts[district]["whollyOutsideFootprints"] += wholly_outside
        district_counts[district]["identityMatchesInNeighborTiles"] += bool(nearby_matches)
        _, cell = priority[key]
        items[cell].append({
            "featureId": key,
            "uuid": row.uuid,
            "sourcePage": row.source_page,
            "districtId": district,
            "bounds": [west, south, east, north],
            "whollyOutsideAuditedTileBounds": wholly_outside,
            "identityMatchesInNeighborTiles": nearby_matches,
        })
    ranked = []
    for (x, y), rows in items.items():
        raster_cell = f"{x - x % 2}_{y - y % 2}"
        candidates = {"DGM1": f"DGM1/DGM1_{raster_cell}.zip", "bDOM": f"bDOM/{raster_cell}.zip"}
        ranked.append({
            "tile": f"LoD2_{x}_{y}",
            "gapFootprints": len(rows),
            "whollyOutsideWithoutNeighborIdentity": sum(
                row["whollyOutsideAuditedTileBounds"] and not row["identityMatchesInNeighborTiles"]
                for row in rows
            ),
            "candidateRasterArtifacts": {
                name: {"sourcePath": path, "sha256": rasters[name][path]}
                for name, path in candidates.items() if path in rasters[name]
            },
            "footprints": rows,
        })
    return {
        "schema": "riffy-berlin-district-footprint-gaps-v1",
        "world": frame["world"],
        "crs": frame["crs"],
        "officialCatalogTilesAudited": len(tile_records),
        "districtAreaOutsideAuditedTileBoundsM2": round(gap.area, 2),
        "gapCellsExamined": gap_cells,
        "occupiedGapCells": len(occupied),
        "gapFootprints": len(selected),
        "districts": [
            {"id": key, "name": label, "gapFootprints": district_counts[key]["gapFootprints"],
             "whollyOutsideFootprints": district_counts[key]["whollyOutsideFootprints"],
             "identityMatchesInNeighborTiles": district_counts[key]["identityMatchesInNeighborTiles"]}
            for key, (label, _) in sorted(zones.items())
        ],
        "unassignedToDistricts": district_counts[None]["gapFootprints"],
        "priorityTiles": sorted(ranked, key=lambda row: (-row["whollyOutsideWithoutNeighborIdentity"], row["tile"])),
        "neighborIdentityArtifactsSha256": checked,
        "sourceSha256": {
            "terrainFrame": sha256(frame_path),
            "officialDistricts": sha256(args.districts),
            "officialLoD2Feed": sha256(args.lod2_feed),
            "lod2FootprintAudit": sha256(args.lod2_audit),
            "alkisFootprintIndex": index_sha,
            "rasterSourceInventory": sha256(args.raster_source),
        },
        "scope": (
            "Positive-area ALKIS footprint intersections with the district gap. District attribution uses "
            "the bounding-box midpoint. Exact UUIDs are checked in adjacent audited tile identity "
            "artifacts. Raster entries identify candidate source files for a height survey."
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("districts", "lod2-audit", "lod2-feed", "alkis-index", "raster-source", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        parser.error(f"{args.out}: report already exists")
    result = report(args)
    with args.out.open("x", encoding="utf-8") as output:
        json.dump(result, output, ensure_ascii=False, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
