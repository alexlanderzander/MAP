#!/usr/bin/env python3
"""Rebind an engine-verified loot catalogue to a signed Berlin map revision."""

import argparse
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from merge_verified_city_ce import (
    BASE_MISSION_EXTRA, IDS, MAP, PROTO, TERRAIN, TYPE_FILES, WORLD,
    append_xml, check_type_vocabulary, inherited_model_proof, load_export, requested_records, signed_world,
    verified_files,
)
from package_catalog import BuildError, read_json, require_new, write_json
from stage_reviewed_city_world import require, sha


FILES = (MAP, PROTO, IDS)
PLAN = "ce-plan.json"


def verify_engine(args, package, plan):
    engine, baseline = args.prior_engine, args.prior_export
    files = ("launch.json", "result.json", "ce-startup-verification.json", "ce-initial-loot-verification.json")
    launch, process, startup, initial = (read_json(engine / name) for name in files)
    launch_hash, process_hash, startup_hash, initial_hash = (sha(engine / name) for name in files)
    console = sha(engine / "engine.log")
    require(launch["networkIsolated"] is True and process["outcome"] == "probe_reported_done"
            and startup["nativeHiveInitFinished"] is True and startup["nativeGroupFailures"] == 0
            and launch["packageProofSha256"] == sha(args.prior_package / "package-proof.json")
            and launch["compiledWrpSha256"] == package["wrp_sha256"]
            and launch["terrainArchiveSha256"] == package["archives_sha256"][TERRAIN]
            and launch["cePlanSha256"] == startup["cePlanSha256"] == sha(baseline / PLAN)
            and process["launchSha256"] == startup["launchSha256"] == initial["launchSha256"] == launch_hash
            and initial["nativeProcessProofSha256"] == process_hash
            and initial["nativeStartupVerificationSha256"] == startup_hash
            and initial["engineConsoleSha256"] == startup["consoleSha256"] == process["logSha256"]["engine.log"] == console
            and plan["selectedGroups"] == launch["expectedLootGroups"]
            == startup["nativeLootGroupsLoaded"] == initial["nativeLootGroups"]
            and initial["nativeInitialLootItems"] > 0, "Previous native CE startup and item-spawn evidence do not bind")
    return launch, initial, initial_hash


def copy_base(args, launch, output, prior_proof):
    mission = args.prior_engine / "runtime/mpmissions" / launch["mission"]
    files = (*TYPE_FILES, *BASE_MISSION_EXTRA)
    inventory = prior_proof["oldCeTypeFilesSha256"]
    require(set(files) == inventory.keys(), "Previous CE mission files differ from the audited set")
    for name in files:
        source = args.prior_export / "base-mission" / name
        dest = output / "base-mission" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        checksum = sha(source)
        require(checksum == inventory[name], f"Changed previous base mission file: {name}")
        if name != "db/events.xml":
            require(checksum == launch["missionFilesSha256"][name] == sha(mission / name),
                    f"Effective prior CE mission differs: {name}")
        shutil.copyfile(source, dest)
        require(sha(dest) == checksum, f"Unverified carry-forward mission file: {name}")
    return inventory


def measured_additions(root, next_package, latest, classes):
    export = root / "ce-two-districts-only"
    input_path = root / "survey/runtime-input.json"
    if not input_path.is_file():
        input_path = root / "survey/input.json"
    plan = read_json(export / PLAN)
    config = read_json(input_path)
    verified_files(export, plan, latest)
    require(plan["inputSha256"] == sha(input_path)
            and len(config["nativeBatches"]) == len(plan["nativeBatches"])
            and plan["stockGeometryMatches"] == 0,
            "The isolated floor survey must bind all batches and contain only new native groups")
    indexes = {}
    for spec, batch in zip(config["nativeBatches"], plan["nativeBatches"], strict=True):
        layout = (input_path.parent / spec["plan"]).resolve(strict=True)
        floor = (input_path.parent / spec["results"]).resolve(strict=True)
        trial = floor.parent.parent.parent
        evidence, process, launch = (trial / name for name in ("floor-results-proof.json", "result.json", "launch.json"))
        raw, native, started = map(read_json, (evidence, process, launch))
        require(trial.is_relative_to(root / "survey") and trial not in indexes
                and raw["format"] == "berlin-survey-loot-native-floor-evidence-1"
                and native["outcome"] == "probe_reported_done" and native["launchSha256"] == sha(launch)
                and raw["nativeProcessProofSha256"] == sha(process)
                and native["logSha256"]["engine.log"] == sha(trial / "engine.log")
                and sha(layout) == started["planSha256"] == raw["planSha256"] == batch["planSha256"]
                and sha(floor) == raw["resultSha256"] == batch["resultsSha256"]
                and started["networkIsolated"] is True and started["compiledWrpSha256"] == latest["wrp_sha256"]
                and started["terrainArchiveSha256"] == latest["archives_sha256"][TERRAIN]
                and (started["modelArchivesSha256"] | {TERRAIN: started["terrainArchiveSha256"]}) == latest["archives_sha256"],
                f"Unbound completed native floor batch: {trial}")
        indexes[trial] = sha(evidence)
    stock, surveyed, prototypes, ids = load_export(export, plan, classes)
    require(not stock, "The additions include an existing stock group")
    return export, plan, surveyed, prototypes, ids, {
        "newDistrictNativeFloorProofsSha256": list(indexes.values()),
        "newDistrictCeExportSha256": sha(export / PLAN),
        "newDistrictPackageProofSha256": sha(next_package / "package-proof.json"),
    }


def carry(args):
    require_new(args.output)
    previous, old_classes = signed_world(args.prior_package, args.prior_build)
    latest, new_classes = signed_world(args.next_package, args.next_build)
    require(previous["editableWrpSha256"] != latest["editableWrpSha256"],
            "The successor WRP must be a different signed revision")
    prior = args.prior_export
    plan, proof = (read_json(prior / name) for name in (PLAN, "proof.json"))
    require(proof["format"] == "berlin-descendant-native-ce-evidence-merge-1"
            and proof["nextPackageProofSha256"] == sha(args.prior_package / "package-proof.json")
            and proof["mergedCePlanSha256"] == sha(prior / PLAN)
            and proof["worldCeRecordsSha256"] == sha(prior / "world-ce-records.jsonl")
            and proof["finalEditableWrpSha256"] == previous["editableWrpSha256"]
            and proof["finalCompiledWrpSha256"] == previous["wrp_sha256"], "Previous merged loot evidence changed")
    verified_files(prior, plan, previous)
    launch, initial, initial_hash = verify_engine(args, previous, plan)
    stock, surveyed, old_proto, old_ids = load_export(prior, plan, old_classes)
    groups = stock + list(surveyed.values())
    old_records, old_terrain = requested_records(args.prior_build / WORLD, groups, old_classes)
    new_records, new_terrain = requested_records(args.next_build / WORLD, groups, new_classes)
    require(old_terrain == new_terrain and old_records == new_records,
            "Inherited CE groups require the same terrain bytes, object IDs, model paths and transforms")
    added = {}
    if args.new_floor_run is not None:
        export, new_plan, added, new_proto, new_ids, floor_proof = measured_additions(
            args.new_floor_run, args.next_package, latest, new_classes)
        require(added.keys().isdisjoint(old_proto) and set(new_ids).isdisjoint(old_ids),
                "The additional floor measurements overlap an inherited class or building ID")
        added_records, _ = requested_records(args.next_build / WORLD, list(added.values()), new_classes)

    with TemporaryDirectory(prefix="berlin-ce-carry-", dir=args.output.parent) as temp:
        ready = Path(temp, "ready")
        model_proof = ready / "native-class-checks"
        model_proof.mkdir(parents=True)
        models, changed = inherited_model_proof(args, previous, latest, old_classes, new_classes, surveyed, model_proof)
        base_files = copy_base(args, launch, ready, proof)
        if added:
            append_xml(prior / MAP, export / MAP, ready / MAP, "map")
            append_xml(prior / PROTO, export / PROTO, ready / PROTO, "prototype")
            (ready / IDS).write_bytes((prior / IDS).read_bytes() + (export / IDS).read_bytes())
            actual_ids = (ready / IDS).read_text(encoding="utf-8").splitlines()
            require(actual_ids == old_ids + new_ids, "Changed inherited or new CE building ID")
            floor_proof["newDistrictTypeVocabulary"] = check_type_vocabulary(ready / "base-mission", new_proto, added)
            new_records |= added_records
        else:
            for name in FILES:
                shutil.copyfile(prior / name, ready / name)
                require(sha(ready / name) == plan["files"][name], f"Changed carried loot file: {name}")
        require(len(ET.parse(ready / MAP).getroot()) == len(groups) + len(added), "Lost an inherited or new CE group")
        with (ready / "world-ce-records.jsonl").open("x", encoding="utf-8") as file:
            for group, (identity, model, checksum) in new_records.items():
                alias = group.attrib["name"]
                row = {"className": alias, "pos": group.attrib["pos"], "source": "native_floor" if alias in added else "inherited",
                       "wrpObjectId": identity,
                       "model": model, "wrpRecordSha256": checksum}
                if alias in models:
                    row.update(models[alias])
                file.write(json.dumps(row, sort_keys=True) + "\n")
        archives = latest["archives_sha256"]
        added_slots = new_plan["selectedSurveyedSlots"] if added else 0
        native_batches = list(plan["nativeBatches"])
        if added:
            native_batches.extend({"sourceTerrainSha256": archives[TERRAIN], **item} for item in new_plan["nativeBatches"])
        write_json(ready / PLAN, plan | {
            "format": "berlin-carried-native-city-ce-1", "releaseApproval": False,
            "terrainSha256": archives[TERRAIN], "verifiedNativeObjectCount": latest["nativeObjectCount"],
            "modelPboSha256": [digest for name, digest in archives.items() if name != TERRAIN],
            "selectedGroups": len(new_records), "selectedSurveyedGroups": len(surveyed) + len(added),
            "selectedSurveyedSlots": plan["selectedSurveyedSlots"] + added_slots,
            "nativeBatches": native_batches, "files": {name: sha(ready / name) for name in FILES},
        })
        write_json(ready / "proof.json", {
            "format": "berlin-carried-native-city-ce-evidence-1", "releaseApproval": False,
            "finalCompiledWrpSha256": latest["wrp_sha256"], "finalEditableWrpSha256": latest["editableWrpSha256"],
            "previousPackageProofSha256": sha(args.prior_package / "package-proof.json"),
            "nextPackageProofSha256": sha(args.next_package / "package-proof.json"),
            "previousNativeInitialLootProofSha256": initial_hash, "previousNativeInitialLootItems": initial["nativeInitialLootItems"],
            "previousCePlanSha256": sha(prior / PLAN), "carriedCePlanSha256": sha(ready / PLAN),
            "worldCeRecordsSha256": sha(ready / "world-ce-records.jsonl"),
            "unchangedTerrainAndMaterialsSha256": new_terrain, "oldCeTypeFilesSha256": base_files,
            "inheritedStockGroupsExact": len(stock), "inheritedSurveyedGroupsExact": len(surveyed),
            "inheritedSurveyedModelPayloadsExact": len(models), "inheritedLootSlotsExact": plan["selectedSurveyedSlots"],
            "inheritedAcceptedClassesInChangedArchivesVerified": changed,
            "newDistrictLootIncluded": bool(added), "newDistrictLootGroups": len(added), "newDistrictLootSlots": added_slots,
            "nativeCeStartupOnThisExportVerified": False, **(floor_proof if added else {}),
        })
        require_new(args.output)
        ready.rename(args.output)
    print(f"Carried {len(stock):,} stock groups and {len(surveyed):,} surveyed building groups. Added {len(added):,} measured groups.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("prior-package", "prior-build", "prior-export", "prior-engine", "next-package", "next-build",
                 "dayzmake", "output"):
        parser.add_argument("--" + name, type=lambda path: Path(path).resolve(), required=True)
    parser.add_argument("--new-floor-run", type=lambda path: Path(path).resolve())
    try:
        carry(parser.parse_args())
    except (BuildError, KeyError, TypeError, OSError, ValueError, ET.ParseError) as error:
        parser.exit(2, f"Berlin CE carry-forward: {error}\n")


if __name__ == "__main__":
    main()
