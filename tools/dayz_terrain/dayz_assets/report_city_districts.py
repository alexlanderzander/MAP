#!/usr/bin/env python3
"""Verify and summarize Berlin building candidates against all twelve ALKIS districts."""

import argparse
from collections import Counter
from hashlib import sha256 as sha_bytes
import json
import math
from pathlib import Path
import re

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
TILE_NAME = re.compile(r"LoD2_[0-9]{3}_[0-9]{4}")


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


def checked_placements(batch, tile, state_sha=None):
    folder = batch / tile["tile"]
    path = folder / "placements.json"
    state_path = folder / "tile-state.json"
    if (folder.is_symlink() or path.is_symlink() or state_path.is_symlink()
            or tile["placements"] != f"{tile['tile']}/placements.json"):
        raise ValueError(f"{path}: expected the planned local placements file")
    state_bytes = state_path.read_bytes()
    state = json.loads(state_bytes)
    if state_sha is not None and sha_bytes(state_bytes).hexdigest() != state_sha:
        raise ValueError(f"{state_path}: a sealed checkpoint changed during the report")
    contents = path.read_bytes()
    if state["tile"] != tile or state["sha256"]["placements.json"] != sha_bytes(contents).hexdigest():
        raise ValueError(f"{path}: candidate placements do not match the verified tile state")
    placements = json.loads(contents)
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


def sealed_manifest(batch, plan, limit=None):
    states, tiles, counts = {}, [], Counter()
    for planned in plan["tiles"][:limit]:
        name = planned["id"]
        if not TILE_NAME.fullmatch(name) or name in states:
            raise ValueError(f"{batch}: invalid or repeated tile {name}")
        path = batch / name / "tile-state.json"
        if path.is_symlink() or path.parent.is_symlink():
            raise ValueError(f"{path}: expected a local checkpoint")
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            break
        tile = json.loads(raw)["tile"]
        if (tile["tile"], tile["sourceUrl"], tile["bounds"]) != (name, planned["url"], planned["bounds"]):
            raise ValueError(f"{path}: checkpoint does not match the planned tile")
        states[name] = sha_bytes(raw).hexdigest()
        tiles.append(tile)
        counts.update(tile["counts"])
    if not tiles:
        raise ValueError(f"{batch}: the first geometry checkpoint is still pending")
    if limit is not None and len(tiles) != limit:
        raise ValueError(f"{batch}: requested geometry checkpoint {limit} is not sealed")
    manifest = {
        "world": "berlinfull", "mode": "geometry", "crs": CRS,
        "requestedBounds": plan["requestedBounds"], "dayzOriginUtm": plan["terrainBounds"][:2],
        "terrainWrpSha256": plan["terrainWrpSha256"], "completedTiles": len(tiles),
        "expectedTiles": len(plan["tiles"]), "tiles": tiles, "counts": counts, "errors": [],
    }
    return manifest, states


def checkpoint_set_sha(states):
    return sha_bytes(json.dumps(states, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def read_prefix(path, plan_sha, boundary_sha, manifest, states, results):
    report = read_json(path)
    scope = report['scope']
    count = scope['completedTiles']
    if (report['format'] != 'berlin-building-district-candidates-1'
            or report['geometryPlanSha256'] != plan_sha or report['districtBoundariesSha256'] != boundary_sha
            or report['terrainWrpSha256'] != manifest['terrainWrpSha256']
            or scope['requestedBounds'] != manifest['requestedBounds']
            or scope['expectedTiles'] != manifest['expectedTiles'] or not 0 < count < manifest['completedTiles']):
        raise ValueError(f'{path}: expected an earlier verified district prefix of this plan')
    prefix = manifest['tiles'][:count]
    if report['geometryCheckpointSetSha256'] != checkpoint_set_sha({tile['tile']: states[tile['tile']] for tile in prefix}):
        raise ValueError(f'{path}: the covered geometry checkpoints changed')
    previous = report['districts']
    if ([(r['id'], r['name']) for r in results] != [(r['id'], r['name']) for r in previous]
            or sum(r['footprints'] for r in previous) + report['footprintsOutsideBerlin']
            != sum(tile['counts']['exportedBuildings'] for tile in prefix)):
        raise ValueError(f'{path}: district IDs or total footprint counts disagree with the sealed prefix')
    for current, earlier in zip(results, previous, strict=True):
        for key, initial in current.items():
            if key in ('id', 'name'):
                continue
            value = earlier[key]
            current[key] = Counter(value) if isinstance(initial, Counter) else (value if value is not None else initial)
    return count, report['footprintsCrossingDistrictBoundaries'], report['footprintsOutsideBerlin']


def district_report(batch, boundaries, *, sealed_prefix=False, through_sealed_tiles=None,
                    after_report=None, include_exterior_ledger=False):
    manifest_path = batch / "manifest.json"
    plan_bytes = (batch / "batch-plan.json").read_bytes()
    plan = json.loads(plan_bytes)
    if (plan["format"] != "berlin-city-building-batch" or plan["version"] != 1
            or plan["mode"] != "geometry"):
        raise ValueError(f"{batch}: expected a Berlin geometry batch plan")
    if (through_sealed_tiles is not None or after_report is not None) and not sealed_prefix:
        raise ValueError('A limited or incremental report requires sealed geometry checkpoints')
    if include_exterior_ledger and after_report is not None:
        raise ValueError('An exterior ledger needs a fresh read of every included tile')
    if through_sealed_tiles is not None and not 0 < through_sealed_tiles <= len(plan['tiles']):
        raise ValueError('The geometry checkpoint limit is outside the plan')
    manifest, states = sealed_manifest(batch, plan, through_sealed_tiles) if sealed_prefix else (read_json(manifest_path), {})
    if (manifest["world"] != "berlinfull" or manifest["mode"] != "geometry" or manifest["crs"] != CRS
            or manifest["requestedBounds"] != plan["requestedBounds"]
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
    exterior_ledger = []
    plan_sha, boundary_sha = sha_bytes(plan_bytes).hexdigest(), sha256(boundaries)
    start = 0
    if after_report is not None:
        start, cross_district, outside_district = read_prefix(after_report, plan_sha, boundary_sha, manifest, states, results)
    for tile, planned in zip(manifest["tiles"][start:], plan["tiles"][start:]):
        if (tile["tile"], tile["sourceUrl"], tile["bounds"]) != (planned["id"], planned["url"], planned["bounds"]):
            raise ValueError(f"{tile['tile']}: unexpected tile for geometry batch")
        for building in checked_placements(batch, tile, states.get(tile["tile"])):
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
            if overlaps:
                cross_district += int(len(overlaps) > 1)
                _, index = max(overlaps, key=lambda match: (match[0], -match[1]))
                record_candidate(results[index], building, footprint, origin)
                district_id = results[index]["id"]
            else:
                outside_district += 1
                district_id = None
            interior = building["interior"]
            if include_exterior_ledger and interior["status"] == "exterior_only":
                exterior_ledger.append({
                    "tile": tile["tile"], "cityGmlId": building["id"], "model": building["model"],
                    "districtId": district_id, "footprintBasis": building["footprintBasis"],
                    "footprintAreaM2": round(footprint.area, 4), "dayzXYZ": building["dayzXYZ"],
                    "reason": interior["reason"],
                })
    eligible = full = entry = 0
    for row in results:
        proposed = sum(row["interiors"].values())
        denominator = row["footprints"] - row["dimensionExclusions"]
        ground_floor = row["interiors"].get("ground_floor", 0)
        row["eligibleFootprints"] = denominator
        row["interiorCandidateFraction"] = round(proposed / denominator, 6) if denominator else None
        row["wholeGroundFloorCandidateFraction"] = round(ground_floor / denominator, 6) if denominator else None
        row["wholeGroundFloorsShortOf90Percent"] = max(0, (9 * denominator + 9) // 10 - ground_floor)
        row["largestSourceAnchorOffsetM"] = round(row["largestSourceAnchorOffsetM"], 6) if row["footprints"] else None
        eligible += denominator
        full += ground_floor
        entry += row["interiors"].get("entry_room", 0)
    if sum(row["footprints"] for row in results) + outside_district != manifest["counts"]["exportedBuildings"]:
        raise ValueError(f"{batch}: counted placements do not agree with the manifest total")
    return {
        "format": "berlin-building-district-candidates-1",
        "districtBoundariesSha256": boundary_sha,
        "geometryManifestSha256": None if sealed_prefix else sha256(manifest_path),
        "geometryPlanSha256": plan_sha,
        "geometryCheckpointSetSha256": checkpoint_set_sha(states) if states else None,
        "terrainWrpSha256": plan["terrainWrpSha256"],
        "scope": {"requestedBounds": manifest["requestedBounds"], "catalogSha256": plan["feedSha256"],
                  "expectedTiles": manifest["expectedTiles"], "completedTiles": manifest["completedTiles"],
                  "wholeCityCatalogProcessed": bool(plan["feedSha256"] and not manifest["errors"]
                      and plan["requestedBounds"] == plan["terrainBounds"]
                      and manifest["completedTiles"] == manifest["expectedTiles"])},
        "sourceIssuesWithoutDistrictAssignment": manifest["counts"]["sourceIssues"],
        "footprintsOutsideBerlin": outside_district,
        "footprintsCrossingDistrictBoundaries": cross_district,
        "interiorTotals": {"eligibleFootprints": eligible, "wholeGroundFloorCandidates": full,
                           "localizedEntryRoomCandidates": entry,
                           "wholeGroundFloorCandidateFraction": round(full / eligible, 6) if eligible else None,
                           "wholeGroundFloorsShortOf90Percent": max(0, (9 * eligible + 9) // 10 - full)},
        "districts": results,
        **({"exteriorLedger": exterior_ledger} if include_exterior_ledger else {}),
        "nativeValidationPending": ["interior_access", "loot", "remaining_placeholders", "native_model_overlaps",
                                    "final_placement_offsets", "Windows_visuals"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True, type=Path)
    parser.add_argument("--districts", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--sealed-prefix", action="store_true", help="read completed tile receipts while the batch is running")
    parser.add_argument('--through-sealed-tiles', type=int, help='Use an exact completed geometry checkpoint')
    parser.add_argument('--after-report', type=Path, help='Reuse the counts from a verified earlier sealed district report')
    parser.add_argument("--include-exterior-ledger", action="store_true",
                        help="include each exterior-only building ID, district, footprint and reason")
    args = parser.parse_args()
    if args.out.exists() or args.out.is_symlink():
        parser.error("--out must be a new file")
    write_json(args.out, district_report(args.batch, args.districts, sealed_prefix=args.sealed_prefix,
                                        through_sealed_tiles=args.through_sealed_tiles, after_report=args.after_report,
                                        include_exterior_ledger=args.include_exterior_ledger))


if __name__ == "__main__":
    main()
