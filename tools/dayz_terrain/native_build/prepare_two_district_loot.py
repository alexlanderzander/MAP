#!/usr/bin/env python3
"""Bind the Reinickendorf and Lichtenberg floor survey to the exact private map."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack_from
import subprocess
from tempfile import TemporaryDirectory

from shapely.geometry import shape

from extend_city_loot_batches import indexed_proposals, preserved_records
from package_catalog import BuildError, CITY_MODEL_INDEX_FORMAT, model_reference, read_json, require_new, write_json
from prepare_eastern_loot import bind_point, jsonline, scan_source
from stage_reviewed_city_world import require, sha
from verify_city_wrp import odol_bounds


def signed_models(handoff, compiler, world_proof):
    root = Path(handoff["directory"])
    proof_file = root / "proof.json"
    proof = read_json(proof_file)
    index_file = root / handoff["cityModelIndexFile"]
    index = read_json(index_file)
    index_hash = sha(index_file)
    require(proof["signatureVerifiedWithFixtureKey"] is True
            and proof["exactPboMembersVerified"] == sum(row["exactPboMembersVerified"] for row in proof["archives"].values())
            and proof["releaseApproval"] is False
            and sha(proof_file) == handoff["proofSha256"]
            and proof["editableWorldProofSha256"] == sha(world_proof)
            and proof["editableWrpSha256"] == compiler["editableWrpSha256"]
            and index["format"] == CITY_MODEL_INDEX_FORMAT
            and index_hash == handoff["cityModelIndexSha256"] == proof["cityModelIndexSha256"]
            and index_hash in compiler["modelIndexSha256s"]
            and proof["archives"].keys() == handoff["archives"].keys(), "Changed signed two-district catalogue")
    models, tiles = {}, {}
    for tile in index["tiles"]:
        name, archive = tile["tile"], tile["package"]["archive"]
        row = proof["archives"][archive]
        inventory = root / row["memberInventory"]
        with inventory.open(encoding="utf-8", newline="") as stream:
            inventory_rows = list(csv.reader(stream, delimiter="\t"))
        members = {member: digest for member, digest, _ in inventory_rows}
        require(name not in tiles and row == handoff["archives"][archive]
                and len(members) == len(inventory_rows) == row["exactPboMembersVerified"] == len(tile["models"]) + 1
                and members["config.bin"] == row["binaryConfigSha256"]
                and row["prefix"] == tile["package"]["prefix"]
                and sha(inventory) == row["memberInventorySha256"]
                and sha(root / row["archive"]) == row["pboSha256"]
                == compiler["expectedNonTerrainArchivesSha256"][archive]
                and sha(root / row["signature"]) == row["signatureSha256"]
                and len(tile["models"]) == row["nativeModelCount"],
                f"Changed native archive or member inventory: {archive}")
        tiles[name] = archive
        for model in tile["models"]:
            identity, path = model["cityGmlId"], model["path"]
            require(identity not in models and path == model_reference(path)
                    and path == f"{row['prefix']}/{Path(path).name}"
                    and model["className"] == f"Land_{Path(path).stem}"
                    and model["odolSha256"] == members[Path(path).name], f"Unbound PBO model: {path}")
            compiled = index_file.parent / "compiled/city" / name / Path(path).name
            models[identity] = model | {"archive": archive, "compiled": compiled}
    require(len(models) == proof["verifiedNativeModelCount"]
            and set(tiles.values()) == proof["archives"].keys(), "Incomplete signed model cohort")
    return models, tiles, index_hash


def bind_building(row, recorded, actual, model):
    obj, position, record = actual
    path = model_reference(row["model"])
    expected = row["dayzXYZ"]
    native = model["compiled"]
    low, high, centre = odol_bounds(native)
    checksum = sha256(record).hexdigest()
    require(path == model["path"] == recorded["modelPath"] and row["className"] == model["className"]
            and obj == recorded["wrpId"] and checksum == recorded["worldRecordSha256"]
            and list(unpack_from("<12f", record)) == recorded["matrix"]
            and sha(native) == model["odolSha256"]
            and pack("<3f", *[a + b for a, b in zip(expected, centre, strict=True)]) == pack("<3f", *position),
            f"Model, world transform or survey origin changed: {row['id']}")
    return {
        "cityGmlId": row["id"], "worldObjectId": obj, "worldRecordSha256": checksum,
        "worldTransformF32": recorded["matrix"], "nativeModel": path, "nativeClass": row["className"],
        "nativeOdolSha256": model["odolSha256"], "signedArchive": model["archive"], "nativeModelCentre": centre,
        "sourceOriginDayzXYZ": expected,
        "restoredWorldOriginDayzXYZ": [a - b for a, b in zip(position, centre, strict=True)],
        "interiorMode": row["interior"]["mode"],
    }, low, high


def prepare(stage, compiler, geometry, importer, output):
    world = stage / "appended-world/world"
    world_file, wrp = world / "proof.json", world / "berlinfull.wrp"
    screen_file, cohort_file = stage / "exact-screen/proof.json", stage / "source-cohort/proof.json"
    handoff_file, compiler_file = stage / "package-ready-resource-handoff.json", compiler / "stage-proof.json"
    loot_file, survey_file = stage / "source-loot/proof.json", stage / "source-loot/source-loot-slots.tsv"
    leaf, screen, cohort, handoff, inputs, loot = map(read_json, (
        world_file, screen_file, cohort_file, handoff_file, compiler_file, loot_file))
    require(inputs["format"] == "riffy-berlin-305337-two-district-native-compiler-input-1"
            and all(item["releaseApproval"] is False for item in (leaf, screen, handoff, inputs))
            and sha(wrp) == leaf["editableWrpSha256"] == inputs["editableWrpSha256"]
            == loot["worldSha256"] == handoff["editableSuccessor"]["sha256"]
            and sha(world_file) == loot["worldProofSha256"] == inputs["placementProofSha256"]
            == handoff["editableSuccessor"]["proofSha256"]
            and sha(screen_file) == leaf["exactNativeScreenSha256"] == loot["screenSha256"]
            and sha(cohort_file) == leaf["sourceCohortProofSha256"] == screen["sourceCohortProofSha256"]
            and sha(survey_file) == loot["tsvSha256"], "World, compiler and independent surveys differ")
    models, archives, index_hash = signed_models(handoff["newPrivateCityResources"], inputs, world_file)
    surveys = {row["id"]: row for row in screen["appendedSourceSurveys"]}
    new = leaf["newObjects"]
    require(models.keys() == new.keys() == surveys.keys() == set(screen["appendReadyIds"])
            and len(models) == len(screen["appendedSourceSurveys"]) == leaf["reviewedCityBuildingsAppended"]
            == loot["buildings"], "Incomplete or repeated accepted site")
    records = preserved_records(wrp, {model["path"] for model in models.values()})
    with survey_file.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    independent = {row["sourceSlotId"]: row for row in rows}
    require(len(independent) == len(rows) == loot["slotsInsideExactSurveyFootprint"], "Duplicate independent slot")

    require_new(output)
    with TemporaryDirectory(prefix="berlin-district-loot-", dir=output.parent) as temp:
        temp = Path(temp)
        bindings, points = temp / "building-bindings.jsonl", temp / "point-bindings.jsonl"
        sources, checked, measured, tile_results = [], set(), set(), {}
        max_shift = 0.
        official_tiles = {entry["name"]: entry for entry in cohort["tiles"]}
        require({name.lower() for name in official_tiles} == archives.keys(), "Official tile membership changed")
        with bindings.open("x", encoding="utf-8") as building_stream, points.open("x", encoding="utf-8") as point_stream:
            for tile in sorted(official_tiles):
                archive = archives[tile.lower()]
                official, facts = scan_source(tile, geometry, {"tileResults": official_tiles}, 1)
                expected = {identity for identity, model in models.items() if model["archive"] == archive}
                selected, counts = [], Counter()
                for row in sorted(official, key=lambda row: row["id"]):
                    identity = row["id"]
                    if identity not in expected:
                        continue
                    model = models[identity]
                    require(row == surveys[identity], f"Accepted site differs from the original CityGML survey: {identity}")
                    building, low, high = bind_building(row, new[identity], records[model["path"]], model)
                    footprint = shape(row["footprintUtm"])
                    require(footprint.is_valid, f"Invalid surveyed footprint: {identity}")
                    checked.add(identity)
                    jsonline(building_stream, building | {"sourceTile": tile})
                    slots = row["interior"]["lootSlots"]
                    for slot in slots:
                        point, error, _ = bind_point(slot, building, footprint, low, high)
                        name, src = point["pointId"], independent[point["pointId"]]
                        require(name not in measured and src["tile"] == tile and src["cityGmlId"] == identity
                                and int(src["wrpId"]) == building["worldObjectId"]
                                and src["className"] == row["className"] and src["interior"] == row["interior"]["mode"]
                                and src["sourceUsage"] == slot["usage"]
                                and [float(src[axis]) for axis in "xyz"] == slot["dayzXYZ"],
                                f"Independent survey differs at slot {name}")
                        measured.add(name)
                        max_shift = max(max_shift, error)
                        jsonline(point_stream, point)
                    if slots:
                        selected.append(row)
                    counts["floorProposals"] += len(slots)
                tile_results[tile] = facts | {"placedBuildings": len(expected), "buildingsWithFloorProposals": len(selected),
                                               "floorProposals": counts["floorProposals"]}
                source = temp / f"{tile}-proposals.json"
                write_json(source, {"world": "berlinfull", "tile": tile, "crs": "EPSG:25833", "buildings": selected})
                sources.append(source)
        require(checked == models.keys() and measured == independent.keys(), "Missing accepted site or floor proposal")

        staged = temp / "batches"
        subprocess.run([importer, "loot-source-batches", staged, *sources], check=True)
        manifest_file = staged / "placement-batches.json"
        manifest = read_json(manifest_file)
        signed = {model["path"]: (identity, model["className"]) for identity, model in models.items()}
        split = [staged / row["placements"] for row in manifest["batches"]]
        require(indexed_proposals(split, signed) == indexed_proposals(sources, signed)
                and manifest["floorPoints"] == len(measured)
                and manifest["buildings"] == sum(row["buildingsWithFloorProposals"] for row in tile_results.values()),
                "Rust batch export changed a building, slot, or coordinate")
        for entry, source in zip(manifest["sources"], sources, strict=True):
            require(sha(source) == entry["sha256"], "Changed Rust source batch receipt")
            entry["path"] = str(output / source.name)
        for source in [*sources, points, bindings]:
            source.rename(staged / source.name)
        manifest["editableWrpSha256"] = leaf["editableWrpSha256"]
        manifest_file.unlink()
        write_json(manifest_file, manifest)
        write_json(staged / "proof.json", {
            "format": "berlin-two-district-exact-loot-source-1", "world": "berlinfull",
            "editableWrpSha256": leaf["editableWrpSha256"], "worldObjectCount": leaf["editableObjectCount"],
            "placementProofSha256": sha(world_file), "compilerStageProofSha256": sha(compiler_file),
            "signedCityModelIndexSha256": index_hash, "privateCityResourceHandoffSha256": sha(handoff_file),
            "independentLootSurveySha256": sha(survey_file), "buildingCount": manifest["buildings"],
            "placedBuildingsAudited": len(checked), "floorPointCount": len(measured), "officialSourceTiles": tile_results,
            "buildingBindingsSha256": sha(staged / bindings.name), "localPointBindingsSha256": sha(staged / points.name),
            "batchManifestSha256": sha(manifest_file), "maxPointShiftFromSinglePrecisionWorldTransformMetresPerAxis": max_shift,
            "nativeFloorVerificationPending": True, "centralEconomyRuntimeVerificationPending": True, "releaseApproval": False,
        })
        require_new(output)
        staged.rename(output)
    print(f"Bound {len(measured):,} proposed floor points for {manifest['buildings']:,} placed buildings.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("stage", "compiler", "geometry", "importer", "output"):
        parser.add_argument("--" + field, type=lambda path: Path(path).resolve(), required=True)
    try:
        prepare(**vars(parser.parse_args()))
    except (BuildError, KeyError, TypeError, OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(2, f"Two-district loot sources: {error}\n")


if __name__ == "__main__":
    main()
