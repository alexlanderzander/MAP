#!/usr/bin/env python3
"""Attribute exact screened Berlin building placements to the official districts."""

import argparse
from collections import Counter
from pathlib import Path

from shapely import STRtree
from shapely.geometry import Point, shape

from package_catalog import BuildError, read_json, require_new, write_json
from stage_reviewed_city_world import require, sha
from verify_fischerhuettenweg_world import FRAME


def districts(path):
    source = read_json(path)
    require(source["type"] == "FeatureCollection"
            and source["crs"]["properties"]["name"] == "urn:ogc:def:crs:EPSG::25833",
            "Expected official Berlin district boundaries in EPSG:25833")
    districts = {}
    for row in source["features"]:
        properties = row["properties"]
        identifier = properties["name"]
        geometry = shape(row["geometry"])
        require(identifier not in districts and geometry.is_valid and not geometry.is_empty
                and geometry.geom_type in {"Polygon", "MultiPolygon"},
                f"Invalid or duplicate district boundary: {identifier}")
        districts[identifier] = (properties["namgem"], geometry)
    require(set(districts) == {f"110000{i:02d}" for i in range(1, 13)}, "Expected all twelve official district IDs")
    return districts


def report(args):
    require_new(args.output)
    placed = read_json(args.append)
    screen = read_json(args.screen)
    bounds = districts(args.districts)
    identifiers = list(sorted(bounds))
    tree = STRtree([bounds[identifier][1] for identifier in identifiers])
    buildings = placed["readback"]["appendedBuildings"]
    held = placed["heldByWaterOrDoorway"]
    selected = {row["cityGmlId"]: row for row in buildings}
    reviewed = {identifier for rows in screen["clearByTile"].values() for identifier in rows}
    require(placed["format"] == "berlin-bulk-screened-city-append-1"
            and screen["format"] == "berlin-bulk-native-building-placement-screen-1"
            and placed["readback"]["inheritedTerrainAndObjectsByteIdentical"] is True
            and placed["screenSha256"] == sha(args.screen)
            and placed["parentEditableWrpSha256"] == screen["editableWorldSha256"]
            and placed["releaseApproval"] is screen["releaseApproval"] is False
            and placed["safelyAppended"] == len(selected) == len(buildings)
            and selected.keys().isdisjoint(held) and selected.keys() | held.keys() == reviewed,
            "The exact screened candidate list must reconcile with the append and final holds")
    rows = {identifier: {"districtName": name, "appendedBuildings": 0, "sourceFloorProposals": 0,
                         "interiorModes": Counter(), "finalHeldSites": Counter()}
            for identifier, (name, _) in bounds.items()}
    for identifier in sorted(reviewed):
        source = screen["buildingResults"][identifier]
        x, _, z = source["dayzXYZ"]
        point = Point(FRAME[0] + x, FRAME[1] + z)
        matches = tree.query(point, predicate="within")
        require(len(matches) == 1, f"Ambiguous official district for the surveyed anchor: {identifier}")
        district = rows[identifiers[matches[0]]]
        if identifier in held:
            district["finalHeldSites"][held[identifier]] += 1
            continue
        observed = selected[identifier]
        require(observed["requestedDayzXYZ"] == source["dayzXYZ"]
                and observed["name"] == source["nativeModelPath"], f"Model or surveyed anchor changed: {identifier}")
        district["appendedBuildings"] += 1
        district["sourceFloorProposals"] += source["lootSlots"]
        district["interiorModes"][source["interiorMode"]] += 1
    require(sum(row["appendedBuildings"] for row in rows.values()) == len(selected)
            and sum(sum(row["finalHeldSites"].values()) for row in rows.values()) == len(held),
            "District totals must cover the entire selected and held cohort")
    write_json(args.output, {
        "format": "berlin-native-city-append-by-official-district-1", "crs": "EPSG:25833",
        "scope": "The additional cohort only. Authored interior and loot proposals await native runtime verification.",
        "editableAppendProofSha256": sha(args.append), "screenProofSha256": sha(args.screen),
        "districtBoundariesSha256": sha(args.districts), "editableWrpSha256": placed["editableWrpSha256"],
        "appendedBuildings": len(selected), "finalHeldSites": len(held), "releaseApproval": False, "districts": rows,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("append", "screen", "districts", "output"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    try:
        report(parser.parse_args())
    except (BuildError, KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(2, f"Berlin official district placement counts: {error}\n")


if __name__ == "__main__":
    main()
