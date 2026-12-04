#!/usr/bin/env python3
"""Bind every Eastern loot proposal to its source, signed ODOL and editable WRP."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from struct import pack, unpack_from
import subprocess
from tempfile import TemporaryDirectory

from shapely.geometry import Point, shape

from extend_city_loot_batches import indexed_proposals, preserved_records
from package_catalog import BuildError, CITY_MODEL_INDEX_FORMAT, model_reference, read_json, require_new, write_json
from stage_reviewed_city_world import require, sha
from verify_city_wrp import odol_bounds


ORIGIN = (368000., 5796000.)
TILES = {"LoD2_402_5806", "LoD2_405_5816"}
SOURCES = ("worldContacts", "candidateContacts", "projectedTrafficContacts", "projectedWaterContacts")


def jsonline(stream, entry):
    stream.write(json.dumps(entry, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")


def review_selection(world, compiler, east_bulk):
    wfile, stage_file = world / "proof.json", compiler / "stage-proof.json"
    resource_file = world / "east-city/resources.json"
    cfile = compiler / "receipts/eastern-world-resources.json"
    screen_file, bulk_file = east_bulk / "screen.json", east_bulk / "world/proof.json"
    subset_file = east_bulk / "shard/proof.json"
    latest, stage, resource, compiler_resource, screen, bulk, subset = map(
        read_json, (wfile, stage_file, resource_file, cfile, screen_file, bulk_file, subset_file)
    )
    index = world / resource["cityModelIndex"]
    model_index = read_json(index)
    require(latest["format"] == "berlin-eastern-city-tiergarten-editable-successor-1"
            and stage["format"] == "riffy-berlin-eastern-world-compiler-input-1"
            and screen["format"] == "berlin-bulk-native-building-placement-screen-1"
            and bulk["format"] == "berlin-bulk-screened-city-append-1"
            and subset["format"] == "berlin-bulk-screened-signed-city-subset-1"
            and all(row["releaseApproval"] is False for row in (latest, stage, compiler_resource, bulk, subset))
            and subset["signatureVerifiedWithFixtureKey"] is True
            and model_index["format"] == CITY_MODEL_INDEX_FORMAT
            and sha(wfile) == stage["placementProofSha256"] and sha(cfile) == stage["resourcesSha256"]
            and sha(world / "berlinfull.wrp") == stage["editableWrpSha256"] == latest["editableWrpSha256"]
            and sha(resource_file) == latest["cityResourceManifestSha256"]
            and sha(bulk_file) == subset["editableAppendProofSha256"] == resource["sourceEastAppendProofSha256"]
            and sha(screen_file) == bulk["screenSha256"] and sha(subset_file) == resource["sourcePrivateSubsetSha256"]
            and sha(index) == subset["cityModelIndexSha256"] == resource["cityModelIndexSha256"]
            == compiler_resource["eastCityModelIndexSha256"]
            and resource["cityModelIndexSha256"] in stage["modelIndexSha256s"],
            "The exact WRP, original screened sites and native signed Eastern model catalogue must agree")
    for name, archive in resource["archives"].items():
        signed = subset["outputs"][name]
        compiler_row = compiler_resource["eastArchives"][name]
        require(archive["pboSha256"] == signed["pboSha256"] == compiler_row["pboSha256"]
                == stage["expectedNonTerrainArchivesSha256"][name]
                and archive["memberInventorySha256"] == signed["memberInventorySha256"]
                == compiler_row["memberInventorySha256"] == sha(world / archive["memberInventory"]),
                f"Broken signed member inventory chain: {name}")
    native_tiles = {tile["tile"]: tile for tile in model_index["tiles"]}
    selected = {row["cityGmlId"]: row for tile in native_tiles.values() for row in tile["models"]}
    old_world = {row["cityGmlId"]: row for row in bulk["readback"]["appendedBuildings"]}
    require(set(native_tiles) == {tile.lower() for tile in TILES}
            and len(selected) == sum(len(tile["models"]) for tile in model_index["tiles"]) == bulk["safelyAppended"]
            == subset["verifiedNativeModelCount"] == latest["appendedEasternCityObjects"] == len(latest["cityObjects"])
            and selected.keys() == old_world.keys()
            and {row["path"] for row in selected.values()} == latest["cityObjects"].keys()
            and {row["path"]: row["odolSha256"] for row in selected.values()} == resource["nativeModelsSha256"]
            and {identifier for ids in screen["clearByTile"].values() for identifier in ids}
            == selected.keys() | bulk["heldByWaterOrDoorway"].keys()
            and selected.keys().isdisjoint(bulk["heldByWaterOrDoorway"]),
            "The placed buildings differ from the final Eastern screening")
    signed_model_rows = {row["path"]: (row["cityGmlId"], row["className"]) for row in selected.values()}
    return latest, screen, bulk, selected, old_world, native_tiles, signed_model_rows, resource


def unplaced_reason(row, screen, bulk):
    identity = row["id"]
    if not row["interior"].get("lootSlots"):
        return "source_exterior_or_no_interior", [row["interior"].get("reason") or row["interior"]["status"]]
    if identity in bulk["heldByWaterOrDoorway"]:
        return "doorway_or_water_check_held", [bulk["heldByWaterOrDoorway"][identity]]
    if identity not in screen["buildingResults"]:
        return "not_in_source_screen_candidate_set", []
    reasons = [key for key in SOURCES if screen["buildingResults"][identity][key]]
    require(reasons, f"Unplaced candidate {identity} has no recorded screening reason")
    return "native_screen_contacts", reasons


def scan_source(tile, geometry, screen, model_count):
    directory = geometry / tile
    placement = directory / "placements.json"
    state_file = directory / "tile-state.json"
    state = read_json(state_file)
    tile_review = screen["tileResults"][tile]
    require(sha(placement) == state["sha256"]["placements.json"] == tile_review["surveyedPlacementsSha256"]
            and sha(state_file) == tile_review["surveyedTileStateSha256"]
            and tile == state["tile"]["tile"] == tile_review["name"]
            and state["tile"]["sourceSha256"] == tile_review["sourceArchiveSha256"]
            and state["tile"]["sourceUrl"] == tile_review["sourceArchiveURL"],
            f"Official survey source changed: {tile}")
    source = read_json(placement)
    require(source["world"] == "berlinfull" and source["tile"] == tile and source["crs"] == "EPSG:25833"
            and len(source["buildings"]) == len({row["id"] for row in source["buildings"]})
            == state["tile"]["counts"]["exportedBuildings"] == tile_review["modelsInSignedTile"]
            and 0 < model_count <= len(source["buildings"]), f"The authoritative tile does not match the placement review: {tile}")
    return source["buildings"], {
        "officialCityGmlArchiveUrl": state["tile"]["sourceUrl"], "officialCityGmlArchiveSha256": state["tile"]["sourceSha256"],
        "surveyedTileStateSha256": sha(state_file), "exactPlacementSha256": sha(placement),
        "officialCrs": source["crs"], "sourceBuildingCount": len(source["buildings"]),
        "priorSourceScreenReasons": tile_review["sourceHolds"],
    }


def bind_building(row, signed, source, screened, placement, actual, world):
    identity, alias = row["id"], row["className"]
    path = model_reference(row["model"])
    obj, wrp_position, record = actual
    interior = row["interior"]
    native = world / "model-root" / path
    odol_sha = sha(native)
    low, high, centre = odol_bounds(native)
    requested = row["dayzXYZ"]
    restore = [value - offset for value, offset in zip(wrp_position, centre, strict=True)]
    footprint_sha = sha256(json.dumps(row["footprintUtm"], sort_keys=True).encode()).hexdigest()
    require(path == signed["path"] == source["name"] == screened["nativeModelPath"]
            and identity == signed["cityGmlId"] == source["cityGmlId"] == placement["cityGmlId"]
            and alias == signed["className"] == screened["className"] == f"Land_{row['name']}"
            and requested == source["requestedDayzXYZ"] == screened["dayzXYZ"]
            and source["wrpId"] == placement["gateCandidateObjectId"]
            and obj == placement["worldObjectId"] and sha256(record).hexdigest() == placement["worldRecordSha256"]
            and odol_sha == signed["odolSha256"] == screened["nativeOdolSha256"]
            and screened["officialFootprintSha256"] == footprint_sha
            and pack("<3f", *[value + offset for value, offset in zip(requested, centre, strict=True)]) == pack("<3f", *wrp_position)
            and restore == source["restoredOriginDayzXYZ"]
            and screened["lootSlots"] == len(interior.get("lootSlots", []))
            and not any(screened[reason] for reason in SOURCES),
            f"Unbound published model, native building record or official footprint: {identity}")
    return {
        "cityGmlId": identity, "nativeClass": alias, "nativeModel": path, "nativeOdolSha256": odol_sha,
        "worldObjectId": obj, "worldRecordSha256": placement["worldRecordSha256"],
        "worldTransformF32": list(unpack_from("<12f", record)), "nativeModelCentre": list(centre),
        "sourceOriginDayzXYZ": requested, "restoredWorldOriginDayzXYZ": restore,
        "officialFootprintSha256": footprint_sha, "interiorMode": interior.get("mode"),
        "pointCount": len(interior.get("lootSlots", [])),
    }, low, high


def bind_point(point, building, footprint, low, high):
    require(point["usage"] == "floor", f"Unsupported authored loot point: {point['id']}")
    east, north, up = point["localXYZ"]
    local = [east, up, north]
    nominal = point["dayzXYZ"]
    polygon_point = Point(ORIGIN[0] + nominal[0], ORIGIN[1] + nominal[2])
    rebuilt = [origin + delta for origin, delta in zip(building["sourceOriginDayzXYZ"], local, strict=True)]
    from_wrp = [origin + delta for origin, delta in zip(building["restoredWorldOriginDayzXYZ"], local, strict=True)]
    model_local = [axis + centre for axis, centre in zip(local, building["nativeModelCentre"], strict=True)]
    error = max(abs(a - b) for a, b in zip(nominal, from_wrp, strict=True))
    require(max(abs(a - b) for a, b in zip(nominal, rebuilt, strict=True)) <= 1e-8
            and error <= .002 and footprint.covers(polygon_point)
            and all(minimum - .001 <= value <= maximum + .001 for value, minimum, maximum in zip(model_local, low, high, strict=True)),
            f"The point does not match the actual native model and source footprint: {point['id']}")
    return {"pointId": point["id"], "worldObjectId": building["worldObjectId"], "localEastNorthUpMetres": point["localXYZ"],
            "officialSourceDayzXYZ": nominal, "exactWrpTransformDayzXYZ": from_wrp}, error, polygon_point.distance(footprint.boundary)


def prepare(world, compiler, eastern, geometry, importer, output):
    require_new(output)
    latest, screen, bulk, selected, previous, native_tiles, signed, resource = review_selection(world, compiler, eastern)
    records = preserved_records(world / "berlinfull.wrp", signed.keys())
    with TemporaryDirectory(prefix="eastern-loot-", dir=output.parent) as temp:
        work = Path(temp)
        binding_file, point_file, excluded_file = [work / name for name in (
            "building-bindings.jsonl", "point-bindings.jsonl", "unplaced-city-source-records.jsonl",
        )]
        sources = []
        encountered, points, tile_reports, no_proposals = set(), set(), {}, {}
        max_axis_error, min_footprint_clearance = 0., float("inf")
        with (binding_file.open("x", encoding="utf-8") as buildings, point_file.open("x", encoding="utf-8") as bindings,
              excluded_file.open("x", encoding="utf-8") as excluded):
            for tile in sorted(TILES):
                native_tile = native_tiles[tile.lower()]
                archive = native_tile["package"]["archive"]
                members = {member: digest for member, digest, _ in (line.split("\t") for line in
                           (world / resource["archives"][archive]["memberInventory"]).read_text(encoding="utf-8").splitlines())}
                official, report = scan_source(tile, geometry, screen, len(native_tile["models"]))
                proposed, reasons, secondary = [], Counter(), Counter()
                placed_count, point_count = 0, 0
                for row in official:
                    identity = row["id"]
                    if identity not in selected:
                        reason, details = unplaced_reason(row, screen, bulk)
                        reasons[reason] += 1
                        secondary.update(details)
                        jsonline(excluded, {"tile": tile, "cityGmlId": identity, "reason": reason, "reviewDetails": details})
                        continue
                    native = selected[identity]
                    path = native["path"]
                    screened = screen["buildingResults"][identity]
                    require(identity not in encountered and screened["tile"] == tile
                            and native["odolSha256"] == members[Path(path).name], f"Wrong signed Eastern archive for {identity}")
                    placed_count += 1
                    encountered.add(identity)
                    model, low, high = bind_building(row, native, previous[identity], screened,
                                                     latest["cityObjects"][path], records[path], world)
                    slots = row["interior"].get("lootSlots", [])
                    jsonline(buildings, model | {"sourceTile": tile, "signedModelPackage": archive})
                    if not slots:
                        no_proposals[identity] = row["interior"].get("reason") or row["interior"]["status"]
                        continue
                    footprint = shape(row["footprintUtm"])
                    require(footprint.is_valid, f"An invalid surveyed footprint cannot support proposed loot: {identity}")
                    for point in slots:
                        result, error, distance = bind_point(point, model, footprint, low, high)
                        require(point["id"] not in points, f"Repeated Eastern loot point: {point['id']}")
                        points.add(point["id"])
                        point_count += 1
                        max_axis_error = max(max_axis_error, error)
                        min_footprint_clearance = min(min_footprint_clearance, distance)
                        jsonline(bindings, result)
                    proposed.append(row)
                require(sum(reasons.values()) + placed_count == len(official) and placed_count == len(native_tile["models"]),
                        f"Published and excluded survey accounting differs: {tile}")
                tile_reports[tile] = report | {
                    "placedBuildings": placed_count, "buildingsWithFloorProposals": len(proposed), "floorProposals": point_count,
                    "unplacedBuildingsByStage": reasons, "unplacedSourceOrContactReasonsMayOverlap": secondary,
                    "signedModelPackage": archive, "signedPackageSha256": resource["archives"][archive]["pboSha256"],
                }
                target = work / f"{tile}-proposals.json"
                write_json(target, {"world": "berlinfull", "tile": tile, "crs": "EPSG:25833", "buildings": proposed})
                sources.append(target)
        require(encountered == selected.keys() and points, "Missing placed Eastern survey or loot proposals")
        staged = work / "batches"
        subprocess.run([importer, "loot-source-batches", staged, *sources], check=True)
        manifest_path = staged / "placement-batches.json"
        manifest = read_json(manifest_path)
        batched, batched_points = indexed_proposals([staged / row["placements"] for row in manifest["batches"]], signed)
        originals, original_points = indexed_proposals(sources, signed)
        require(batched == originals and batched_points == original_points == points
                and manifest["buildings"] == len(selected) - len(no_proposals) and manifest["floorPoints"] == len(points),
                "The Rust batches changed a source model, point or world coordinate")
        for path in [*sources, binding_file, point_file, excluded_file]:
            path.rename(staged / path.name)
        for entry, source in zip(manifest["sources"], sources, strict=True):
            require(sha(staged / source.name) == entry["sha256"], "A generated exact source proposal changed")
            entry["path"] = str(output / source.name)
        manifest["editableWrpSha256"] = latest["editableWrpSha256"]
        manifest_path.unlink()
        write_json(manifest_path, manifest)
        write_json(staged / "proof.json", {
            "format": "berlin-eastern-placed-buildings-loot-source-1", "world": "berlinfull",
            "editableWrpSha256": latest["editableWrpSha256"], "worldObjectCount": latest["editableObjectCount"],
            "placementProofSha256": sha(world / "proof.json"), "futureCompilerStageProofSha256": sha(compiler / "stage-proof.json"),
            "signedCityModelIndexSha256": resource["cityModelIndexSha256"], "signedEastCompilerResourcesSha256": sha(world / "east-city/resources.json"),
            "signedSubsetProofSha256": resource["sourcePrivateSubsetSha256"], "originalNativeScreenSha256": bulk["screenSha256"],
            "placedBuildingsAudited": len(encountered), "buildingCount": len(batched), "floorPointCount": len(points),
            "placedBuildingsWithoutFloorProposals": no_proposals, "officialSourceTiles": tile_reports,
            "maxPointShiftFromSinglePrecisionWorldTransformMetresPerAxis": max_axis_error,
            "minimumPointDistanceInsideOfficialFootprintMetres": min_footprint_clearance,
            "buildingBindingsSha256": sha(staged / binding_file.name), "localPointBindingsSha256": sha(staged / point_file.name),
            "unplacedSourceRecordsSha256": sha(staged / excluded_file.name), "batchManifestSha256": sha(manifest_path),
            "nativeFloorVerificationPending": True, "centralEconomyRuntimeVerificationPending": True, "releaseApproval": False,
        })
        require_new(output)
        staged.rename(output)
    print(f"Bound {len(points):,} proposed floor points for {len(batched):,} of {len(encountered):,} placed Eastern buildings.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("world", "compiler", "eastern", "geometry", "importer", "output"):
        parser.add_argument("--" + field, type=lambda path: Path(path).resolve(), required=True)
    try:
        prepare(**vars(parser.parse_args()))
    except (BuildError, KeyError, TypeError, OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(2, f"Eastern loot sources: {error}\n")


if __name__ == "__main__":
    main()
