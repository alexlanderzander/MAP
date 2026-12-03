#!/usr/bin/env python3
"""Extend the Havelchaussee world using approved placement batches and exact signed ODOL groups."""

import argparse
from pathlib import Path
import re
import subprocess

from compose_havel_signed_city import merge_cohorts, read_plan, signed_group, verified_havel_source
from package_catalog import BuildError, CITY, read_json
from verify_city_wrp import digest, require


SHA256 = re.compile(r"[0-9a-f]{64}")


def bound_path(directory, record):
    path = (directory / record["path"]).resolve(strict=True)
    require(digest(path) == record["sha256"], f"Changed approved placement evidence: {path}")
    return path


def reviewed_tile(tile, parent, directory):
    name = tile["tile"]
    path = bound_path(directory, tile["review"])
    doc = read_json(path)
    src, _, src_proof_sha, *_ = parent
    require(doc["format"] == "berlin-additive-city-tile-placement-review-1"
            and doc["tile"] == name and doc["parentWrpSha256"] == src["editableWrpSha256"]
            and doc["parentWorldProofSha256"] == src_proof_sha
            and doc["parentTerrainAndMaterialPrefixSha256"] == src["terrainAndMaterialPrefixSha256"]
            and doc["placementApproved"] is True
            and doc["unresolvedTerrainChecks"] == [] and doc["unresolvedDoorwayChecks"] == []
            and doc["unresolvedExistingObjectConflicts"] == [],
            f"Missing an accepted terrain, doorway and object review for {name} in the exact current world")
    evidence = doc["placementEvidence"]
    require(set(evidence) == {"terrain", "doorways", "existingObjects"},
            f"Missing measured placement evidence for {name}")
    for row in evidence.values():
        bound_path(path.parent, row)
    return path, doc


def verified_group(batch_file, parent):
    manifest = read_json(batch_file)
    src, _, src_proof_sha, *_ = parent
    directory = batch_file.parent
    require(manifest["format"] == "berlin-additive-city-signed-batch-1"
            and manifest["parentWrpSha256"] == src["editableWrpSha256"]
            and manifest["parentWorldProofSha256"] == src_proof_sha
            and manifest["tiles"], "The city batch was reviewed against another editable WRP")
    reviews = [reviewed_tile(tile, parent, directory) for tile in manifest["tiles"]]
    archive_receipt = manifest["signedGroup"]
    shard = (directory / archive_receipt["root"]).resolve(strict=True)
    group, models = signed_group(shard)
    require(archive_receipt["indexSha256"] == group["index"]["sha256"]
            and archive_receipt["signingProofSha256"] == group["signedShardProof"]["sha256"]
            and len(reviews) == len(group["tiles"])
            and {review["tile"] for _, review in reviews} == group["tiles"].keys(),
            "The reviewed placement tiles differ from the actual signed index")
    placements, removals, files, tables, receipts = {}, {}, {}, [], []
    for review_path, review in reviews:
        name = review["tile"]
        report_directory = review_path.parent
        tile_models = {key: model for key, model in models.items() if Path(key).parent.as_posix() == f"{CITY}/{name}"}
        require(review["nativeIndexSha256"] == group["index"]["sha256"]
                and review["signedArchiveSha256"] == group["tiles"][name]["archiveSha256"]
                and review["modelCount"] == len(tile_models),
                f"The exact signed model set for {name} changed after placement was reviewed")
        plan_path = bound_path(report_directory, review["importPlan"])
        table = bound_path(report_directory, review["placementTable"])
        require(table == plan_path.with_name("models.tsv"), f"The bound TSV is not the import plan's source: {name}")
        plan, place = read_plan(plan_path, tile_models, len(tile_models), src["editableWrpSha256"])
        retired = {}
        for row in review["retiredStockRecords"]:
            identifier = row["id"]
            require(identifier not in retired and identifier not in removals and row["model"].startswith("dz/")
                    and SHA256.fullmatch(row["recordSha256"]),
                    f"Missing or shared exact retired stock record {identifier} in {name}")
            retired[identifier] = row
        require(set(plan["remove_ids"]) == retired.keys(), f"Unverified stock removal in {name}")
        placements.update(place)
        removals.update(retired)
        tables.append((name, table))
        for model in tile_models:
            files[model] = shard / "shard/compiled/city" / name / Path(model).name
        receipts.append({
            "tile": name, "planSha256": digest(plan_path), "surveyPreflightSha256": digest(review_path),
            "signedBatchReceiptSha256": digest(batch_file), "placementTableSha256": digest(table),
            "nativeModels": len(tile_models), "removedStockRecords": len(retired),
            "reviewedMeasurementsSha256": {label: row["sha256"] for label, row in review["placementEvidence"].items()},
        })
    return {"group": group, "models": models, "placements": placements, "removals": removals,
            "modelFiles": files, "tables": tables, "receipts": receipts}


def compose(args):
    parent = verified_havel_source(args.world, args.asset_base)
    cohorts = [verified_group(batch_file, parent) for batch_file in args.batch]
    merge_cohorts(args, parent, cohorts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("world", "asset-base", "importer", "output"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--batch", action="append", type=lambda value: Path(value).resolve(strict=True), required=True)
    try:
        compose(parser.parse_args())
    except (BuildError, KeyError, OSError, TypeError, ValueError, StopIteration, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Additive signed city merge: {error}\n")


if __name__ == "__main__":
    main()
