#!/usr/bin/env python3
"""Prepare bounded signed city placement candidates without scanning or changing a WRP."""

import argparse
from collections import Counter
from hashlib import file_digest, sha256
import json
import math
from pathlib import Path
import shutil
import sys

from shapely import STRtree
from shapely.geometry import Polygon, box, shape

from package_catalog import canonical, require_new


ROOT = "berlinfull"
FRAME = (368000., 5796000., 417152., 5845152.)
PHYSICS = "city_odol_exact_physics_v1"
MAX_TILES = 6
MAX_PER_DISTRICT = 8
DOOR_DISTANCE_M = 2.
WALL_CLEARANCE_M = .02


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def read(path):
    return json.loads(path.read_bytes())


def sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def write(path, doc):
    with path.open("x", encoding="utf-8") as file:
        json.dump(doc, file, indent=2, allow_nan=False, sort_keys=True)
        file.write("\n")


def capture_active(package, stage):
    package_file = package / "package-proof.json"
    proof = read(package_file)
    stage_path = stage / "stage-proof.json"
    stage_proof = read(stage_path)
    catalog = package / "catalog"
    require(proof["releaseApproval"] is False and stage_proof["releaseApproval"] is False
            and proof["compilerStageProofSha256"] == sha(stage_path)
            and proof["catalog_sha256"] == sha(catalog / "catalog.json"),
            "The newest signed package and editable compiler stage do not match")
    inventory = read(catalog / "catalog.json")
    require(inventory["city_model_indexes"] == stage_proof["modelIndexSha256s"],
            "The signed package and stage describe different active city tiles")
    reserved_classes, reserved_ids, reserved_paths, tiles = set(), set(), set(), set()
    for digest in inventory["city_model_indexes"]:
        file = catalog / f"city-model-index-{digest}.json"
        require(sha(file) == digest, f"Changed active city index: {file.name}")
        for tile in read(file)["tiles"]:
            require(tile["tile"] not in tiles, "Repeated active tile namespace")
            tiles.add(tile["tile"])
            for asset in tile["models"]:
                reserved_classes.add(asset["className"].casefold())
                reserved_ids.add(asset["cityGmlId"])
                reserved_paths.add(canonical(asset["path"]))
    scope = {
        "editableParentWrpSha256": stage_proof["editableWrpSha256"],
        "nativeParentWrpSha256": proof["wrp_sha256"],
        "parentTerrainAndMaterialPrefixSha256": stage_proof["terrainAndMaterialPrefixSha256"],
        "parentPackageProofSha256": sha(package_file), "parentStageProofSha256": sha(stage_path),
        "activeCityTiles": sorted(tiles), "activeCityModelPathsCount": len(reserved_paths),
    }
    return scope, reserved_classes, reserved_ids, reserved_paths


def signed_tile(batch, name, geometry, mlod):
    key = name.lower()
    archive = f"berlin_city_{key}.pbo"
    batch_proof_path = batch / "proof.json"
    index = batch / "shard/city-model-index.json"
    physics = batch / "physics" / f"{key}.jsonl"
    proof = read(batch_proof_path)
    require(proof["format"] == "berlin-signed-city-shards-1"
            and proof["signatureVerifiedWithFixtureKey"] is True
            and archive in proof["archivesSha256"]
            and proof["cityModelIndexSha256"] == sha(index)
            and proof["physicsReadbackSha256"][key] == sha(physics),
            f"Missing exact native evidence for {name}")
    selected, = (row for row in read(index)["tiles"] if row["tile"] == key)
    require(selected["package"] == {"archive": archive,
            "prefix": f"riffy/berlinfull/models/city/{key}", "source": f"city/{key}"}, "Unexpected model namespace")
    manifest_path = mlod / name / "manifest.json"
    source_state_path = geometry / name / "tile-state.json"
    source_state = read(source_state_path)
    placement = geometry / name / "placements.json"
    require(source_state["sha256"]["placements.json"] == sha(placement)
            and (batch / "verified" / archive).is_file()
            and any(row["manifestSha256"] == sha(manifest_path) for row in selected["exports"]),
            f"Changed signed authoring or placement input: {name}")
    staged = read(placement)
    require(staged["world"] == ROOT and staged["tile"] == name and staged["crs"] == "EPSG:25833",
            "Unexpected surveyed coordinate frame")
    authoring = {row["cityGmlId"]: row for row in read(manifest_path)["buildings"]}
    models = {row["cityGmlId"]: row for row in selected["models"]}
    receipts = {row["model"]: row for row in map(json.loads, physics.read_text().splitlines())}
    require({row["id"] for row in staged["buildings"]} == models.keys() == authoring.keys()
            and len(models) == len(receipts) == len(staged["buildings"]),
            "Signed source documents describe different city members")
    records = {
        "name": name, "tileNativeArchive": archive,
        "signedArchiveSha256": proof["archivesSha256"][archive],
        "signedModelIndexSha256": sha(index), "signedBatchProofSha256": sha(batch_proof_path),
        "nativePhysicsProofSha256": sha(physics), "authoringManifestSha256": sha(manifest_path),
        "surveyedTileStateSha256": sha(source_state_path), "surveyedPlacementsSha256": sha(placement),
        "sourceArchiveSha256": source_state["tile"]["sourceSha256"],
        "sourceArchiveURL": source_state["tile"]["sourceUrl"],
        "boundsUtm": source_state["tile"]["bounds"], "modelsInSignedTile": len(models),
    }
    return staged, models, authoring, receipts, records


def doorway(row):
    x, _, z = row["dayzXYZ"]
    door = row["interior"]["entrance"]
    e, n, _ = door["localXYZ"]
    ix, iz = door["inwardXY"]
    require(abs(math.hypot(ix, iz)-1.) <= 1e-6 and door["widthM"] >= 1.30 and door["clearHeightM"] >= 2.10,
            f"Malformed approved entrance unit vector or dimensions at {row['id']}")
    half = door["widthM"]/2 + WALL_CLEARANCE_M
    corners = [(FRAME[0]+x+e+iz*lateral-ix*depth, FRAME[1]+z+n-ix*lateral-iz*depth)
               for lateral, depth in ((-half,.035),(half,.035),(half,DOOR_DISTANCE_M),(-half,DOOR_DISTANCE_M))]
    return Polygon(corners)


def examine_tile(staged, district, buildings, source, native_receipts, status, reserved, ground):
    ids, classes, paths = reserved
    lots = [shape(row["footprintUtm"]) for row in staged["buildings"]]
    neighbors = STRtree(lots)
    reasons, modes = Counter(), Counter()
    chosen = []
    boundary = box(*status["boundsUtm"]).buffer(-2.01)
    for i, row in enumerate(staged["buildings"]):
        body = lots[i]
        if not body.is_valid or not district.covers(body):
            continue
        interior = row["interior"]
        mode = interior.get("mode")
        modes[mode or "exterior_only"] += 1
        reason = None
        if row["footprintBasis"] != "citygml_ground_surface":
            reason = "surveyed_ground_surface_not_available"
        elif mode not in {"ground_floor", "entry_room"} or not interior.get("terrainAdapted") or not interior.get("lootSlots"):
            reason = interior.get("reason", "missing_supported_interior")
        model = buildings[row["id"]]
        if model["className"].casefold() in classes or row["id"] in ids or model["path"] in paths:
            reason = "identity_already_loaded"
        if reason:
            reasons[reason] += 1
            continue
        approach = doorway(row)
        if not boundary.covers(body.union(approach)):
            reasons["requires_adjacent_tile_review"] += 1
            continue
        if any(other != i and lots[other].intersection(body).area > .001
               for other in neighbors.query(body, predicate="intersects")):
            reasons["neighbor_source_footprint_overlap"] += 1
            continue
        if any(lots[other].intersection(approach).area > .00005
               for other in neighbors.query(approach, predicate="intersects")):
            reasons["source_outward_approach_overlap"] += 1
            continue
        px, py, pz = row["dayzXYZ"]
        door = interior["entrance"]
        e, n, h = door["localXYZ"]
        ix, iz = door["inwardXY"]
        outside = (FRAME[0]+px+e-1.6*ix, FRAME[1]+pz+n-1.6*iz)
        delta = ground.height(*outside) - (py+h)
        if abs(delta) > .28:
            reasons["current_terrain_requires_exterior_approach_regrade"] += 1
            continue
        authored = source[row["id"]]
        native = native_receipts[row["name"]]
        require(row["className"] == model["className"] == authored["className"]
                and canonical(row["model"]) == model["path"] == canonical(authored["nativeModelPath"])
                and row["dayzXYZ"] == authored["dayzXYZ"] and model["mlodSha256"] == authored["sha256"]
                and native["status"] == "verified" and native["verification"] == PHYSICS
                and native["mlodSha256"] == model["mlodSha256"] and native["odolSha256"] == model["odolSha256"]
                and any(lod["resolution"] == "Roadway" and lod["faces"] > 0 for lod in native["physicsLods"]),
                f"Signed model, survey and MLOD identity differ for {row['id']}")
        chosen.append((row, {
            "cityGmlId": row["id"], "name": row["name"], "nativeModelPath": model["path"],
            "className": model["className"], "polygonAreaM2": body.area,
            "outsideApproachDeltaM": delta, "interiorMode": mode, "lootSlots": len(interior["lootSlots"]),
            "modeledClearFloorAreaM2": interior["clearFloorAreaM2"], "nativeOdolSha256": model["odolSha256"],
            "officialFootprintSha256": sha256(json.dumps(row["footprintUtm"], sort_keys=True).encode()).hexdigest(),
            "footprintBasis": row["footprintBasis"],
        }))
    return chosen, reasons, modes


def select_cohort(candidates, limit):
    remaining = sorted(candidates, key=lambda pair: (abs(pair[1]["outsideApproachDeltaM"]), pair[0]["id"]))
    chosen = []
    for mode, low, high in (("ground_floor", 0, 60), ("ground_floor", 60, 180),
                            ("ground_floor", 180, math.inf), ("entry_room", 0, math.inf)):
        item = next((pair for pair in remaining if pair[1]["interiorMode"] == mode
                     and low <= pair[1]["modeledClearFloorAreaM2"] < high), None)
        if item is not None:
            chosen.append(item)
            remaining.remove(item)
    chosen.extend(remaining[:max(0, limit-len(chosen))])
    return chosen[:limit]


def eastern_targets(args, districts, active_districts):
    audit = read(args.footprint_audit)
    missing = {row["id"]: row for row in read(args.district_census)["districts"] if not row["footprints"]}
    selected = []
    for district_id, row in sorted(missing.items()):
        district = districts[district_id]
        eligible = []
        for tile in audit["tiles"]:
            name = tile["tile"]
            archive = args.lod2_cache / f"{name}.zip"
            if name in active_districts or not archive.is_file():
                continue
            area = district.intersection(box(*tile["bounds"])).area
            estimated_count = tile["counts"].get("uniqueSourceFootprints", 0)
            if area < 750_000 or estimated_count < 150:
                continue
            eligible.append((estimated_count, area, name, tile))
        require(eligible, f"No priority source checkpoint found for {row['name']}")
        count, area, name, info = max(eligible)
        selected.append({
            "districtId": district_id, "districtName": row["name"], "tile": name, "boundsUtm": info["bounds"],
            "auditedTileFootprints": count, "districtAreaInTileM2": area,
            "officialLod2Archive": args.lod2_cache.name + "/" + name + ".zip",
            "officialLod2ArchiveSha256FromFootprintAudit": info["sourceSha256"],
            "requiredNextStage": "tile-scoped official geometry export against the current editable terrain",
            "geometryExportedInThisBatch": False,
        })
    return selected


def prepare(args):
    require_new(args.output)
    require(1 <= len(args.cohort) <= MAX_TILES and 1 <= args.limit <= MAX_PER_DISTRICT,
            "Use a bounded list of district-tile groups")
    requested = [arg.split(":") for arg in args.cohort]
    require(all(len(row) == 3 for row in requested)
            and len({row[0] for row in requested}) == len(requested)
            and len({row[1] for row in requested}) == len(requested), "Use distinct DISTRICT:TILE:SIGNED_BATCH")
    scope, present_classes, present_ids, present_paths = capture_active(args.package, args.stage)
    boundary_file = args.districts
    boundary_document = read(boundary_file)
    districts = {row["properties"]["id"]: shape(row["geometry"]) for row in boundary_document["features"]}
    district_names = {row["properties"]["id"]: row["properties"]["name"] for row in boundary_document["features"]}
    census = read(args.district_census)
    require(len(districts) == 12 and set(districts) == {row["id"] for row in census["districts"]}
            and census["districtBoundariesSha256"] == sha(boundary_file),
            "District census and official boundaries disagree")
    live = {path.name for path in args.live_geometry.glob("LoD2_*") if (path / "tile-state.json").is_file()}
    cached = live | {p.name for p in args.geometry.glob("LoD2_*") if (p / "tile-state.json").is_file()}
    eastern = eastern_targets(args, districts, cached)
    args.output.mkdir()
    cohort, source_rows = [], []
    wrp = args.stage / "project/riffy/berlinfull/berlinfull.wrp"
    stamp = wrp.stat()
    with NativeGround(wrp, FRAME) as ground:
        for district_id, name, batch_name in requested:
            require(name.lower() not in scope["activeCityTiles"], f"{name} already has an active tile PBO")
            staged, models, authoring, receipts, tile = signed_tile(args.signed_root / batch_name, name, args.geometry, args.mlod)
            candidates, reasons, modes = examine_tile(staged, districts[district_id], models, authoring, receipts, tile,
                                                      (present_ids, present_classes, present_paths), ground)
            chosen = select_cohort(candidates, args.limit)
            require(chosen and any(row["interiorMode"] == "ground_floor" for _, row in chosen),
                    f"No regular signed ground-floor candidates survived source screening at {name}")
            placements_out = args.output / "placements" / name
            placements_out.mkdir(parents=True)
            placement_path = placements_out / "placements.json"
            write(placement_path, {**staged, "buildings": [row for row, _ in chosen]})
            selected = []
            for record, annotation in chosen:
                asset = models[record["id"]]
                native_path = asset["path"]
                p3d = args.signed_root / batch_name / "shard/compiled" / f"city/{name.lower()}" / Path(native_path).name
                require(sha(p3d) == asset["odolSha256"] and native_path not in present_paths
                        and record["id"] not in present_ids and asset["className"].casefold() not in present_classes,
                        f"Exact next-city model changed or collides with retained identity: {record['id']}")
                destination = args.output / "candidate-native-models" / native_path
                destination.parent.mkdir(exist_ok=True, parents=True)
                shutil.copyfile(p3d, destination)
                require(sha(destination) == asset["odolSha256"], "Copied candidate model changed")
                present_ids.add(record["id"])
                present_classes.add(asset["className"].casefold())
                present_paths.add(native_path)
                annotation["dayzXYZ"] = record["dayzXYZ"]
                selected.append(annotation)
            cohort.append({**tile, "districtId":district_id,"districtName":district_names[district_id],
                           "selectedModelCount":len(selected),"eligibleAfterSourceScreen":len(candidates),
                           "surveyedCandidateModeCountsWithinDistrict": dict(modes),
                           "sourceScreenHoldsWithinDistrict": dict(reasons),
                           "scopedPlacementPath":str(placement_path.relative_to(args.output)),
                           "scopedPlacementSha256":sha(placement_path),"selected":selected})
    end = wrp.stat()
    require((stamp.st_ino,stamp.st_size,stamp.st_mtime_ns) == (end.st_ino,end.st_size,end.st_mtime_ns),
            "The editable terrain changed while sampling candidate approaches")
    sources = {"districtCensusSha256":sha(args.district_census), "districtExtentSha256":sha(args.extent),
               "officialFootprintAuditSha256":sha(args.footprint_audit), "districtBoundarySha256":sha(args.districts),
               "districtFootprintGapAuditSha256":sha(args.gaps)}
    extent = read(args.extent)
    gap = read(args.gaps)
    require(extent["officialDistrictsInsideTerrain"] == 12
            and gap["officialCatalogTilesAudited"] == read(args.footprint_audit)["completedTiles"],
            "The city footprint inventory files do not describe the same audited catalogue")
    joined = {row["name"]:row for row in gap["districts"]}
    for row in census["districts"]:
        delta = joined[row["name"]]
        source_rows.append({"districtId":row["id"], "name":row["name"], "checkpointFootprints":row["footprints"],
                            "groundFloors":row["interiors"].get("ground_floor",0),"entryRooms":row["interiors"].get("entry_room",0),
                            "unresolvedInteriors":row["unresolvedInteriors"], "exteriorReasons":row["exteriorOnlyReasons"],
                            "missingOfficialLoD2FootprintsBeyondTileAndNeighborCoverage":delta["whollyOutsideFootprints"]})
    write(args.output / "batch-proof.json", {
        "format":"riffy-berlin-bounded-signed-district-expansion-1", **scope, **sources,
        "sealedDistrictCensusTiles":census["scope"]["completedTiles"],"currentLiveCheckpointsCountByDirectory":len(live),
        "districtCoverageSnapshot":source_rows,"nextEasternSourceTiles":eastern,"cohorts":cohort,
        "selectedBuildings":sum(row["selectedModelCount"] for row in cohort),
        "stockRetirementsApproved":[],"placementApproved":False,"worldModified":False,"releaseApproval":False,
        "requiredPlacementProofs":["current-WRP stock anchors and global native bounds",
                                  "official road, sidewalk and water contacts",
                                  "candidate doorway approaches and native collision",
                                  "scoped signing and in-game acceptance"],
    })
    print(f"{sum(row['selectedModelCount'] for row in cohort)} verified source candidates from {len(cohort)} districts")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("package","stage","districts","district-census","geometry","live-geometry","mlod","signed-root",
                "lod2-cache","footprint-audit","extent","gaps","output"):
        parser.add_argument("--"+key, type=Path, required=True)
    parser.add_argument("--cohort", action="append", required=True, metavar="DISTRICT:TILE:SIGNED_BATCH")
    parser.add_argument("--limit", type=int, default=6)
    prepare(parser.parse_args())


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dayz_assets"))
    from native_ground import NativeGround
    try:
        main()
    except (OSError, KeyError, ValueError, TypeError) as error:
        sys.exit(f"Berlin district expansion: {error}")
