#!/usr/bin/env python3
"""Screen surveyed district sites against roads, water and the exact installed world."""

import argparse
from collections import Counter
from math import isfinite
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from shapely import STRtree, union_all
from shapely.geometry import box, shape

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dayz_assets"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_roads"))
from native_ground import NativeGround
from package_catalog import BuildError, MODEL_LIST, model_paths, require_new, write_json
from prepare_district_city_expansion import FRAME, doorway, read, require, sha
from screen_city_building_cohort import active_catalog, official_water, screen_existing
from stage_wannsee_water_world import WORLD
from street_index import LAYERS, StreetIndex
from verify_city_wrp import canonical


def load_sources(geometry, readiness, world):
    rebound = geometry / "rebound-geometry-proof.json"
    plan_path = geometry / "batch-plan.json"
    plan, proof = read(plan_path), read(rebound)
    require(plan["terrainWrpSha256"] == proof["editableWrpSha256"] == world
            and proof["batchPlanSha256"] == sha(plan_path) and proof["originalSurveyGeometryChanged"] is False,
            "The local geometry does not match the reviewed world")
    tiles = {row["tile"]: row for row in proof["sourceTiles"]}
    require(len(tiles) == len(plan["tiles"]) == len(proof["sourceTiles"]), "Repeated source tile")
    sources, envelopes = {}, {}
    for item in plan["tiles"]:
        tile = item["id"]
        folder = geometry / tile
        checkpoint = folder / "tile-state.json"
        state = read(checkpoint)
        independent = readiness / f"{tile}.json"
        receipt = read(independent)
        require(sha(checkpoint) == tiles[tile]["tileStateSha256"] == receipt["sourceCheckpointSha256"]
                and receipt["sourceFilesSha256"] == state["sha256"]
                and receipt["verifiedModels"] == state["tile"]["counts"]["exportedBuildings"]
                and item["bounds"] == state["tile"]["bounds"], f"Different surveyed or editable source tile {tile}")
        model_file, placement_file = folder / "geometry.json", folder / "placements.json"
        require(sha(model_file) == state["sha256"]["geometry.json"]
                and sha(placement_file) == state["sha256"]["placements.json"], f"Source bytes changed for {tile}")
        models, places = read(model_file)["buildings"], read(placement_file)["buildings"]
        require(len(models) == len(places) == receipt["verifiedModels"], f"Partial source tile: {tile}")
        for model, row in zip(models, places, strict=True):
            key = f"{tile}:{row['id']}"
            local = model.get("collisionLimits") or [[model["collisionBottom"], model["collisionTop"]]]
            require(key not in sources and row["id"] == model["cityGmlId"]
                    and row["className"] == model["className"] and row["model"] == model["nativeModelPath"]
                    and row["dayzXYZ"] == model["dayzXYZ"] and row["footprintUtm"] == model["footprintUtm"],
                    f"Model differs from the official placement row: {key}")
            y = row["dayzXYZ"][1]
            floor, ceiling = y + min(limits[0] for limits in local), y + max(limits[1] for limits in local)
            require(isfinite(floor) and isfinite(ceiling) and floor < ceiling, f"Invalid height envelope: {key}")
            sources[key] = row
            envelopes[key] = (floor, ceiling)
        tiles[tile]["sourceReadbackSha256"] = sha(independent)
    limits = {row["id"]: row["bounds"] for row in plan["tiles"]}
    return sources, envelopes, limits, tiles


def contact_rows(mask, identities, index, minimum):
    contacts = []
    for i in sorted(index.query(mask, predicate="intersects")):
        area = mask.intersection(index.geometries[i]).area
        if area > minimum:
            contacts.append({"source": identities[i], "overlapM2": round(area, 6)})
    return contacts


def classify(sources, envelopes, limits, ground, street, water, reserved):
    ids, classes, paths = reserved
    names = Counter(row["className"].casefold() for row in sources.values())
    source_ids = Counter(row["id"] for row in sources.values())
    mask = {key: shape(row["footprintUtm"]) for key, row in sources.items()}
    require(all(polygon.is_valid and polygon.area > 0 for polygon in mask.values()), "Invalid official source footprint")
    footprint_keys = list(mask)
    footprints = STRtree(list(mask.values()))
    covered = union_all([box(*bounds) for bounds in limits.values()]).buffer(-2.01)
    roads = {}
    for tile, bounds in limits.items():
        region = box(*bounds).buffer(4).bounds
        features = [(f"{kind}:{name}", geometry) for kind, layer in LAYERS
                    for name, geometry in street.features(layer, region)]
        roads[tile] = ([name for name, _ in features], STRtree([geometry for _, geometry in features]))
    records, guards = {}, []
    for key, row in sources.items():
        tile = key.split(":", 1)[0]
        body = mask[key]
        interior = row["interior"]
        low, high = envelopes[key]
        issues, approach, approach_delta = [], None, None
        if row["footprintBasis"] != "citygml_ground_surface":
            issues.append("surveyed_ground_surface_not_available")
        if interior.get("mode") in {"ground_floor", "entry_room"} and interior.get("terrainAdapted") and interior.get("lootSlots"):
            approach = doorway(row)
            x, y, z = row["dayzXYZ"]
            e, n, h = interior["entrance"]["localXYZ"]
            ix, iz = interior["entrance"]["inwardXY"]
            approach_delta = ground.height(FRAME[0] + x + e - 1.6 * ix, FRAME[1] + z + n - 1.6 * iz) - (y + h)
            if abs(approach_delta) > .28:
                issues.append("current_terrain_requires_exterior_approach_regrade")
        else:
            issues.append(interior.get("reason") or "missing_supported_interior")
        alias = row["className"].casefold()
        if (row["id"] in ids or alias in classes or canonical(row["model"]) in paths
                or names[alias] != 1 or source_ids[row["id"]] != 1):
            issues.append("model_or_id_collision")
        if not covered.covers(body.union(approach) if approach is not None else body):
            issues.append("requires_adjacent_tile_review")
        body_neighbors = [footprint_keys[i] for i in footprints.query(body, predicate="intersects")
                          if footprint_keys[i] != key and footprints.geometries[i].intersection(body).area > .001]
        entry_neighbors = [footprint_keys[i] for i in footprints.query(approach, predicate="intersects")
                           if footprint_keys[i] != key and footprints.geometries[i].intersection(approach).area > .00005
                           ] if approach is not None else []
        transport = contact_rows(body, *roads[tile], .001)
        entry_transport = contact_rows(approach, *roads[tile], .001) if approach is not None else []
        body_water = contact_rows(body, *water, .001)
        entry_water = contact_rows(approach, *water, .001) if approach is not None else []
        records[key] = {"tile": tile, "cityGmlId": row["id"], "className": row["className"], "dayzXYZ": row["dayzXYZ"],
                        "interiorMode": interior.get("mode"), "sourceIssues": issues, "approachDeltaM": approach_delta,
                        "bodyOfficialTransport": transport, "entryOfficialTransport": entry_transport,
                        "bodyOfficialWater": body_water, "entryOfficialWater": entry_water,
                        "bodyNeighborFootprints": sorted(body_neighbors), "entryNeighborFootprints": sorted(entry_neighbors),
                        "worldContacts": []}
        guards.append((key, "body", body, low, high))
        if approach is not None:
            height = interior["entrance"]["clearHeightM"]
            threshold = row["dayzXYZ"][1] + interior["entrance"]["localXYZ"][2]
            guards.append((key, "entrance", approach, threshold + .04, threshold + height))
    return records, guards


def run(args):
    require_new(args.output)
    stage_file = args.stage / "stage-proof.json"
    stage = read(stage_file)
    atlas = read(args.extents)
    package_hash = sha(args.package / "package-proof.json")
    require(atlas["globalModelBoundsComplete"] is True and not atlas["unresolvedModels"]
            and atlas["editableWrpSha256"] == stage["editableWrpSha256"]
            and atlas["compilerStageProofSha256"] == sha(stage_file)
            and atlas["signedPackageProofSha256"] == package_hash, "Extent index needs the current signed world")
    sources, envelopes, limits, tiles = load_sources(args.geometry, args.readbacks, stage["editableWrpSha256"])
    loaded_tiles, reserved = active_catalog(stage, args.package)
    require(loaded_tiles.isdisjoint(tile.lower() for tile in limits), "Requested source tile already contains loaded models")
    wrp = args.stage / WORLD
    water = official_water(args.water_manifest)
    with NativeGround(wrp, FRAME) as ground, StreetIndex(args.streets) as street:
        records, guards = classify(sources, envelopes, limits, ground, street, water, reserved)
        street_hash = street.receipt_sha256
    extents = {name: tuple(map(tuple, row["bounds"])) for name, row in atlas["models"].items()}
    scanned, models = screen_existing(wrp, stage, guards, records, extents.__getitem__,
                                      set(model_paths(args.stage / MODEL_LIST)))
    per_tile = {tile: Counter() for tile in tiles}
    for rec in records.values():
        counts = per_tile[rec["tile"]]
        counts["buildings"] += 1
        counts["sourceHolds"] += bool(rec["sourceIssues"])
        counts["officialWaterContacts"] += bool(rec["bodyOfficialWater"] or rec["entryOfficialWater"])
        counts["officialTrafficContacts"] += bool(rec["bodyOfficialTransport"] or rec["entryOfficialTransport"])
        counts["neighborFootprintContacts"] += bool(rec["bodyNeighborFootprints"] or rec["entryNeighborFootprints"])
        counts["conservativeNativeWorldContacts"] += bool(rec["worldContacts"])
        street_issue = rec["bodyOfficialTransport"] or any(
            not row["source"].startswith("sidewalk:") for row in rec["entryOfficialTransport"])
        rec["eligibleForDetailedNativeReview"] = not any((
            rec["sourceIssues"], street_issue, rec["bodyOfficialWater"], rec["entryOfficialWater"],
            rec["bodyNeighborFootprints"], rec["entryNeighborFootprints"], rec["worldContacts"],
        ))
        counts["candidatesForDetailedNativeReview"] += rec["eligibleForDetailedNativeReview"]
    proof = {
        "format": "riffy-berlin-surveyed-district-site-screen-1", "releaseApproval": False, "placementApproved": False,
        "signedParentPackageProofSha256": package_hash, "editableWrpSha256": stage["editableWrpSha256"],
        "extentAtlasSha256": sha(args.extents), "surveyGeometryProofSha256": sha(args.geometry / "rebound-geometry-proof.json"),
        "officialStreetReceiptSha256": street_hash, "officialWaterManifestSha256": sha(args.water_manifest),
        "worldPlacementsRead": scanned, "worldModelPathsRead": models, "tiles": tiles, "sourceScreenByTile": per_tile,
        "sourceScreenScope": "Official footprints and authored doorway approaches against roads, water, nearby survey footprints and conservative signed-world model bounds",
        "nativeOdoLAndApproachRefinementPending": True, "buildingResults": records,
    }
    with TemporaryDirectory(prefix="berlin-district-site-screen-", dir=args.output.parent) as temp:
        report = Path(temp, "proof.json")
        write_json(report, proof)
        args.output.hardlink_to(report)
    print(f"Screened {len(records):,} source sites against {scanned:,} exact world placements.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("stage", "package", "geometry", "readbacks", "extents", "streets", "water-manifest", "output"):
        parser.add_argument("--" + field, type=lambda path: Path(path).resolve(), required=True)
    try:
        run(parser.parse_args())
    except (BuildError, KeyError, TypeError, OSError, ValueError) as error:
        parser.exit(2, f"Berlin surveyed site screen: {error}\n")


if __name__ == "__main__":
    main()
