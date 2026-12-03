#!/usr/bin/env python3
"""Merge two physics-verified signed building cohorts into the sealed Havelchaussee source world."""

import argparse
import csv
from hashlib import sha256
from mmap import ACCESS_READ, mmap
from pathlib import Path
from shutil import copyfile
from struct import unpack_from
import subprocess
from tempfile import TemporaryDirectory

from assemble_staged_city_world import compiler_inputs
from package_catalog import CITY, ROOT, BuildError, model_paths, read_json, require_new, write_json
from verify_city_wrp import appended_record, digest, objects, prefix_end, require


def signed_group(shard):
    index = shard / "shard/city-model-index.json"
    proof_file = shard / "proof.json"
    doc, proof = read_json(index), read_json(proof_file)
    require(doc["format"] == "berlin-city-model-index-1" and digest(index) == proof["cityModelIndexSha256"]
            and proof["signatureVerifiedWithFixtureKey"] and proof["exactPboMembersVerified"],
            f"Missing signed shard verification for {shard.name}")
    tiles, models = {}, {}
    for tile in doc["tiles"]:
        name = tile["tile"]
        archive = tile["package"]["archive"]
        require(name not in tiles and tile["package"]["prefix"] == f"{CITY}/{name}"
                and archive == f"berlin_city_{name}.pbo", f"Invalid native tile archive: {name}")
        stamp = proof["archivesSha256"][archive]
        require(digest(shard / "verified" / archive) == stamp, f"Changed signed city archive: {archive}")
        tiles[name] = {"archiveSha256": stamp, "models": len(tile["models"])}
        for row in tile["models"]:
            path = row["path"]
            require(path not in models and Path(path).parent.as_posix() == f"{CITY}/{name}"
                    and row["className"] == f"Land_{Path(path).stem}", f"Duplicate or invalid city model: {path}")
            models[path] = row
    require(len(models) == proof["verifiedNativeModelCount"], "Signed and verified model counts disagree")
    group = {"index": {"path": str(index), "sha256": digest(index)},
             "signedShardProof": {"path": str(proof_file), "sha256": digest(proof_file)}, "tiles": tiles}
    return group, models


def read_plan(path, models, count, source_sha):
    plan = read_json(path)
    require(plan["version"] == 1 and plan["source_wrp_sha256"] == source_sha
            and plan["placements"] == ["models.tsv"] and len(set(plan["remove_ids"])) == len(plan["remove_ids"]),
            f"Invalid, changed or foreign placement plan: {path}")
    with path.with_name("models.tsv").open(newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file, delimiter="\t"))
    require(len(rows) == count and {row["model"] for row in rows} == models.keys(), "Plan and signed model paths disagree")
    places = {}
    for row in rows:
        path = row["model"]
        require(models[path]["cityGmlId"] == row["id"] and not row["height"]
                and float(row["scale"]) == 1 and all(float(row[name]) == 0 for name in ("yaw", "pitch", "roll")),
                f"Expected a survey-anchored native transform for {path}")
        places[path] = {"id": row["id"], "dayzXYZ": [float(row[axis]) for axis in ("x", "y", "z")]}
    return plan, places


def existing_cohort(plan, preflight, group, models, placements, removals, model_root, binding=None):
    tile = next(iter(group["tiles"]))
    table = plan.with_name("models.tsv")
    receipt = {"tile": tile, "planSha256": digest(plan), "surveyPreflightSha256": digest(preflight),
               "placementTableSha256": digest(table), "nativeModels": len(models), "removedStockRecords": len(removals)}
    if binding is not None:
        receipt["signedPlanBindingSha256"] = digest(binding)
    return {"group": group, "models": models, "placements": placements, "removals": removals,
            "modelFiles": {name: model_root / name for name in models}, "tables": [(tile, table)], "receipts": [receipt]}


def pilot_cohort(root, source, source_proof_hash):
    preflight_path = root / "havel-preflight.json"
    proof = read_json(preflight_path)
    plan_path = root / "havel-model-plan/import-plan.json"
    shard, models = signed_group(root / "native-signed-shards")
    plan, placements = read_plan(plan_path, models, 4, source["editableWrpSha256"])
    require(proof["baseHavelWrpSha256"] == source["editableWrpSha256"]
            and proof["baseHavelProofSha256"] == source_proof_hash
            and proof["havelTerrainMaterialPrefixSha256"] == source["terrainAndMaterialPrefixSha256"]
            and proof["modelPlanSha256"] == digest(plan_path)
            and proof["modelPlanFilesSha256"]["models.tsv"] == digest(plan_path.with_name("models.tsv"))
            and proof["nativeShardIndexSha256"] == shard["index"]["sha256"]
            and proof["nativeShardProofSha256"] == shard["signedShardProof"]["sha256"]
            and list(shard["tiles"]) == ["lod2_383_5824"] and proof["localTerrainVerticesChanged"] == 0
            and proof["matchedInheritedLocalTerrainGridVertices"] == 980
            and not proof["otherRetainedAnchorsInDoorApproaches"],
            "The four-building shard differs from its surveyed Havel placement preflight")
    removals = {row["id"]: row for row in proof["plannedProxyRemovals"]}
    require(len(removals) == 3 and set(plan["remove_ids"]) == removals.keys(), "Changed four-building proxy retirement scope")
    return existing_cohort(plan_path, preflight_path, shard, models, placements, removals, root / "havel-compose-model-root")


def havel_cohort(root, source, source_proof_hash, terrain):
    preflight_path = root / "havel-city-preflight.json"
    proof = read_json(preflight_path)
    binding_path = root / "signed-model-plan-binding.json"
    signed_plan = read_json(binding_path)
    plan_path = root / "havel-city-model-plan/import-plan.json"
    shard, models = signed_group(root / "native-signed-shards")
    plan, placements = read_plan(plan_path, models, 102, source["editableWrpSha256"])
    terrain_differences = {(tuple(row["utm"]), row["oldMnhn"], row["newMnhn"]) for row in terrain["nativeTerrainHeightEdits"]}
    checked_differences = {(tuple(row["utm"]), row["oldMnhn"], row["newMnhn"]) for row in proof["nonmatchingGridVerticesInTileWindow"]}
    require(proof["existingWrpSha256"] == signed_plan["sourceWrpSha256"] == source["editableWrpSha256"]
            and proof["existingWorldProofSha256"] == signed_plan["sourceWrpProofSha256"] == source_proof_hash
            and signed_plan["sourceTerrainAndOverlapProofSha256"] == digest(preflight_path)
            and signed_plan["newIndexSha256"] == shard["index"]["sha256"]
            and signed_plan["signedShardProofSha256"] == shard["signedShardProof"]["sha256"]
            and signed_plan["sourcePlanSha256"] == digest(plan_path)
            and signed_plan["sourcePlacementTableSha256"] == digest(plan_path.with_name("models.tsv"))
            and list(shard["tiles"]) == ["lod2_377_5811"]
            and signed_plan["signedArchiveSha256"] == shard["tiles"]["lod2_377_5811"]["archiveSha256"]
            and not proof["candidateWallsIntersectingHeightChange"] and not proof["currentAvusRoadOverlap"]
            and len(terrain_differences) == 28 and checked_differences == terrain_differences
            and proof["exactBuildingAnchorSamples"] == 102 and proof["exactDoorwaySamples"] == 76,
            "The Havel cohort differs from its verified plan, native shard or geometry survey")
    removals = {row["id"]: row for row in proof["proposedStockProxyRetirements"]}
    require(len(removals) == 30 and set(plan["remove_ids"]) == removals.keys()
            and set(signed_plan["plannedRetirementIds"]) == removals.keys(), "Changed Havel proxy retirement scope")
    return existing_cohort(plan_path, preflight_path, shard, models, placements, removals,
                           root / "signed-model-root", binding_path)


def original_signed_tiles(source):
    groups, seen, tiles = source["signedTileIndexes"], {}, set()
    require(groups and [group["index"]["sha256"] for group in groups] == source["modelIndexSha256s"],
            "The Havel predecessor lost a signed city group")
    for group in groups:
        index, proof = (Path(group[name]["path"]) for name in ("index", "signedShardProof"))
        require(digest(index) == group["index"]["sha256"] and digest(proof) == group["signedShardProof"]["sha256"],
                "Changed prior signed city index or proof")
        for tile in read_json(index)["tiles"]:
            name = tile["tile"]
            require(name in group["tiles"] and name not in tiles, f"Invalid inherited city tile scope {name}")
            tiles.add(name)
            for model in tile["models"]:
                path = model["path"]
                require(path not in seen, f"Duplicate inherited city model {path}")
                seen[path] = model
    return seen, tiles


def inspect_composition(before, after, scope, source, removals, added, models, root):
    with (before.open("rb") as l, after.open("rb") as r,
          mmap(l.fileno(), 0, access=ACCESS_READ) as original, mmap(r.fileno(), 0, access=ACCESS_READ) as combined,
          memoryview(original) as a, memoryview(combined) as b):
        prefix = prefix_end(original)
        require(prefix == prefix_end(combined) and a[:prefix] == b[:prefix]
                and sha256(b[:prefix]).hexdigest() == source["terrainAndMaterialPrefixSha256"],
                "The merged city plan changed Havel's terrain or materials")
        heights = scope["nativeTerrainHeightEdits"]
        require(len(heights) == 28 and all(unpack_from("<f", combined, row["byteOffset"])[0] == row["newMnhn"]
                                           for row in heights), "Havel's 28 measured height edits changed")
        remaining = objects(combined, prefix)
        deleted = {}
        protected = {**source["havelchausseeAddedPlacements"], **source["havelchausseeRoadReplacementPlacements"]}
        verified_protected = {}
        maximum = preserved = 0
        for identifier, model, _, raw in objects(original, prefix):
            maximum = max(maximum, identifier)
            if identifier in removals:
                row = removals[identifier]
                record_hash = sha256(raw).hexdigest()
                require(model.startswith("dz/") and row["model"] == model and row.get("recordSha256", record_hash) == record_hash
                        and identifier not in deleted and model not in protected, f"Wrong stock proxy record: {identifier}")
                deleted[identifier] = {**row, "recordSha256": record_hash}
            else:
                require(next(remaining)[3] == raw, f"An existing Havel object changed: {identifier}")
                preserved += 1
                if model in protected:
                    evidence = protected[model]
                    record_hash = sha256(raw).hexdigest()
                    expected_hash = evidence.get("rawRecordSha256") or evidence["originalWrpRecordSha256"]
                    require(identifier == evidence["wrpId"] and record_hash == expected_hash,
                            f"Changed carried Havel structure or roadway: {model}")
                    verified_protected[model] = {"wrpId": identifier, "rawRecordSha256": record_hash}
        require(deleted.keys() == removals.keys() and preserved == source["editableObjectCount"] - len(deleted)
                and protected.keys() == verified_protected.keys(), "Invalid stock retirement or Havel model preserve count")
        appended = [appended_record(next(remaining), added, maximum + offset + 1, models, root)
                    for offset in range(len(added))]
        try:
            next(remaining)
        except StopIteration as e:
            require(e.value == original[-56:], "The native editable WRP terminator changed")
        else:
            raise BuildError("Unexpected additional object records")
    return {"appendedModelPlacements": appended, "retiredStockRecords": list(deleted.values()),
            "preservedObjectCountExact": preserved, "preservedHavelNativeRecords": verified_protected,
            "preservedHavelHeightValues": len(heights), "preservedEarlierHeightValues": scope["preservedEarlierTerrainValues"]}


def verified_havel_source(folder, asset_base):
    wrp, world_proof = folder / "berlinfull.wrp", folder / "verified-world.json"
    sha, src = digest(world_proof), read_json(world_proof)
    scope_file = folder / "terrain-equivalence-proof.json"
    scope = read_json(scope_file)
    asset_proof = asset_base / "proof.json"
    asset_seed = asset_base / "compiler-seed"
    seed_proof = asset_base / "compiler-seed-proof.json"
    native, seed = read_json(asset_proof), read_json(seed_proof)
    inventory = folder / "world-models.txt"
    require(digest(wrp) == src["editableWrpSha256"] and digest(scope_file) == src["scopedTerrainEquivalenceSha256"]
            and scope["editableWrpSha256"] == src["editableWrpSha256"] and digest(inventory) == src["worldModelsSha256"]
            and native["scope"] == "charlottenburg-with-native-havelchaussee"
            and seed["assetBaseProofSha256"] == digest(asset_proof)
            and seed["compilerSeedInputsSha256"] == digest(asset_seed / "inputs.sha256"),
            "Unexpected Havel predecessor, terrain proof or native asset base")
    if src["format"] == "berlin-charlottenburg-havelchaussee-editable-world-1":
        require(src["editableObjectCount"] == 299441 and native["editableWrpSha256"] == src["editableWrpSha256"]
                and native["havelchausseeWorldProofSha256"] == sha, "Changed original Havel native-world binding")
    else:
        require(src["format"] in {"berlin-havel-two-signed-city-editable-world-1", "berlin-havel-additive-signed-city-world-1"}
                and src["previousAssetBaseProofSha256"] == digest(asset_proof)
                and src["previousAssetSeedInputsSha256"] == seed["compilerSeedInputsSha256"]
                and scope["terrainAndMaterialsByteIdenticalToHavelSource"],
                "The signed city descendant lost its Havel native-world or terrain ancestry")
    pins = compiler_inputs(asset_seed)
    crossing_models = {**native["addedHavelchausseeModels"], **native["replacedHavelchausseeRoadModels"]}
    require(len(crossing_models) == 9
            and all(pins[Path("project", name)] == value
                    == digest(asset_seed / "project" / name)
                    == digest(asset_base / "terrain-assets" / Path(name).relative_to(ROOT))
                    for name, value in crossing_models.items()),
            "The previous nine native Havel assets differ from their compiler pins")
    return src, scope, sha, crossing_models, digest(asset_proof), seed["compilerSeedInputsSha256"]


def merge_cohorts(args, parent, cohorts, *, standard_havel_pair=False):
    src, scope, sha, crossing_models, asset_proof_sha, seed_pins_sha = parent
    folder, target = args.world, args.output
    wrp = folder / "berlinfull.wrp"
    scope_file = folder / "terrain-equivalence-proof.json"
    before_model_paths = set(model_paths(folder / "world-models.txt"))
    signed_before, tiles = original_signed_tiles(src)
    new_models = {key: value for cohort in cohorts for key, value in cohort["models"].items()}
    remove = {key: value for cohort in cohorts for key, value in cohort["removals"].items()}
    require(cohorts and len(new_models) == sum(len(cohort["models"]) for cohort in cohorts)
            and len(remove) == sum(len(cohort["removals"]) for cohort in cohorts),
            "The new signed batches contain overlapping paths or removal IDs")
    new_tiles = {name for cohort in cohorts for name in cohort["group"]["tiles"]}
    all_models = {**signed_before, **new_models}
    require(new_tiles.isdisjoint(tiles) and len(new_tiles) == sum(len(cohort["group"]["tiles"]) for cohort in cohorts)
            and new_models.keys().isdisjoint(before_model_paths) and signed_before.keys() <= before_model_paths
            and all(len({row[field] for row in all_models.values()}) == len(all_models) for field in ("cityGmlId", "className")),
            "The signed cohorts conflict with existing IDs, classes, paths, or stock retirements")
    if standard_havel_pair:
        require(len(src["signedTileIndexes"]) == 7 and len(tiles) == 22 and len(signed_before) == 9221
                and len(new_models) == 106 and len(remove) == 33, "The two pilot cohorts lost verified city coverage")

    require_new(target)
    with TemporaryDirectory(prefix="berlin-havel-signed-city-", dir=target.parent) as temp:
        stage = Path(temp, "world")
        stage.mkdir()
        model_root, added, index_groups, cohort_receipts = stage / "signed-model-root", {}, [], []
        tables = []
        for cohort in cohorts:
            index_groups.append(cohort["group"])
            for row_name, path in cohort["tables"]:
                table = stage / f"{row_name}-models.tsv"
                copyfile(path, table)
                tables.append(table.name)
            cohort_receipts.extend(cohort["receipts"])
            added.update(cohort["placements"])
            for model, row in cohort["models"].items():
                installed = model_root / model
                installed.parent.mkdir(parents=True, exist_ok=True)
                copyfile(cohort["modelFiles"][model], installed)
                require(digest(installed) == row["odolSha256"], f"Copied signed model changed: {model}")
        plan = stage / "merged-import-plan.json"
        write_json(plan, {"version": 1, "source_wrp_sha256": src["editableWrpSha256"],
                          "placements": tables, "remove_ids": sorted(remove)})
        candidate = stage / "berlinfull.wrp"
        subprocess.run([args.importer, "compose", wrp, plan, model_root, candidate], check=True)
        refs = stage / "world-models.txt"
        subprocess.run([args.importer, "world-models", candidate, refs], check=True)
        require(set(model_paths(refs)) == before_model_paths | new_models.keys(), "Inherited editable model paths changed")
        evidence = inspect_composition(wrp, candidate, scope, src, remove, added, dict(new_models), model_root)
        require(len(evidence["appendedModelPlacements"]) == len(new_models)
                and evidence["preservedObjectCountExact"] == src["editableObjectCount"] - len(remove),
                "Unexpected merged Havel placement count")
        native_world_sha = digest(candidate)
        placement_proof = stage / "city-placement-readback.json"
        write_json(placement_proof, {"format": "berlin-havel-two-signed-city-placement-readback-1",
                                     "editableWrpSha256": native_world_sha, **evidence})
        copyfile(scope_file, stage / "inherited-havel-terrain-equivalence-proof.json")
        terrain_proof = stage / "terrain-equivalence-proof.json"
        terrain_format = ("berlin-havel-two-signed-city-unchanged-terrain-1" if standard_havel_pair
                          else "berlin-havel-additive-signed-city-unchanged-terrain-1")
        write_json(terrain_proof, {
            "format": terrain_format, "editableWrpSha256": native_world_sha, "sourceWrpSha256": src["editableWrpSha256"],
            "inheritedHavelTerrainProofSha256": digest(scope_file),
            "terrainAndMaterialPrefixSha256": scope["terrainAndMaterialPrefixSha256"],
            "terrainAndMaterialsByteIdenticalToHavelSource": True,
            "nativeTerrainHeightEdits": scope["nativeTerrainHeightEdits"],
            "preservedEarlierTerrainValues": scope["preservedEarlierTerrainValues"],
            "preservedSignedCityTerrainWindows": scope.get("preservedSignedCityTerrainWindows", scope.get("signedCityTerrainWindows")),
            "preservedInheritedNativeRoadTerrainWindows": scope.get("preservedInheritedNativeRoadTerrainWindows", scope.get("inheritedNativeRoadTerrainWindows")),
            "newCohortTerrainPreflightSha256": {row["tile"]: row["surveyPreflightSha256"] for row in cohort_receipts},
        })
        groups = [*src["signedTileIndexes"], *index_groups]
        maximum_error = max(max(row["axisErrorM"]) for row in evidence["appendedModelPlacements"])
        write_json(stage / "verified-world.json", {
            **src, "format": ("berlin-havel-two-signed-city-editable-world-1" if standard_havel_pair
                             else "berlin-havel-additive-signed-city-world-1"), "sourceWrpSha256": src["editableWrpSha256"],
            "editableWrpSha256": native_world_sha,
            "previousWorldProofSha256": sha, "previousAssetBaseProofSha256": asset_proof_sha,
            "previousAssetSeedInputsSha256": seed_pins_sha,
            "editableObjectCount": evidence["preservedObjectCountExact"] + len(new_models),
            "preservedObjectCountExact": evidence["preservedObjectCountExact"],
            "signedTileIndexes": groups, "modelIndexSha256s": [group["index"]["sha256"] for group in groups],
            "worldModelsSha256": digest(refs), "mergedCityPlanSha256": digest(plan),
            "mergedCityPlacementReadbackSha256": digest(placement_proof),
            "preservedHavelTerrainAndMaterialPrefixSha256": scope["terrainAndMaterialPrefixSha256"],
            "inheritedHavelTerrainEquivalenceProofSha256": digest(scope_file),
            "scopedTerrainEquivalenceSha256": digest(terrain_proof), "scopeTerrainProofVersion": terrain_format,
            "previousHavelNativeModelPins": crossing_models, "newCityCohorts": cohort_receipts,
            "placedCityMaximumAxisErrorM": maximum_error, "nativeWorldCompilePending": True, "enginePlaytestPending": True,
        })
        require_new(target)
        stage.rename(target)
    print(f"Combined {len(new_tiles)} signed tiles and retained all verified Havel terrain and unrelated placements.")


def compose(args):
    parent = verified_havel_source(args.world, args.asset_base)
    src, scope, sha, *_ = parent
    require(src["format"] == "berlin-charlottenburg-havelchaussee-editable-world-1",
            "The first two Havel cohorts must be applied to their original source")
    cohorts = (havel_cohort(args.cohort, src, sha, scope), pilot_cohort(args.pilot, src, sha))
    merge_cohorts(args, parent, cohorts, standard_havel_pair=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("world", "asset-base", "pilot", "cohort", "importer", "output"):
        parser.add_argument("--" + field, type=lambda value: Path(value).resolve(), required=True)
    try:
        compose(parser.parse_args())
    except (BuildError, KeyError, OSError, TypeError, ValueError, StopIteration, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Havel signed city merge: {error}\n")


if __name__ == "__main__":
    main()
