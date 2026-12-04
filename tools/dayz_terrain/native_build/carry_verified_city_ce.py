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
REVIEWED_MISSION_OVERLAYS = {
    "cfgenvironment.xml", "cfgeventspawns.xml", "db/economy.xml", "db/events.xml", "db/globals.xml",
}


def verify_engine(args, package, plan):
    engine, baseline = args.prior_engine, args.prior_export
    files = ("launch.json", "result.json", "ce-startup-verification.json", "ce-initial-loot-verification.json")
    launch, process, startup, initial = (read_json(engine / name) for name in files)
    launch_hash, process_hash, startup_hash, initial_hash = (sha(engine / name) for name in files)
    console = sha(engine / "engine.log")
    if initial.get("format") == "berlin-306097-native-initial-city-loot-1":
        require(initial["carryProofSha256"] == sha(baseline / "proof.json")
                and initial["cePlanSha256"] == launch["cePlanSha256"]
                and initial["compiledWrpSha256"] == launch["compiledWrpSha256"]
                and initial["terrainArchiveSha256"] == launch["terrainArchiveSha256"]
                and initial["nativeHiveInitFinished"] is True and initial["nativeGroupFailures"] == 0,
                "The initial-loot verification differs from the carried CE launch")
        initial_process = initial["processResultSha256"]
        initial_startup = initial["startupVerificationSha256"]
        initial_console = initial["consoleSha256"]
        initial_groups = initial["nativeLootGroupsLoaded"]
    else:
        initial_process = initial["nativeProcessProofSha256"]
        initial_startup = initial["nativeStartupVerificationSha256"]
        initial_console = initial["engineConsoleSha256"]
        initial_groups = initial["nativeLootGroups"]
    require(launch["networkIsolated"] is True and process["outcome"] == "probe_reported_done"
            and startup["nativeHiveInitFinished"] is True and startup["nativeGroupFailures"] == 0
            and launch["packageProofSha256"] == sha(args.prior_package / "package-proof.json")
            and launch["compiledWrpSha256"] == package["wrp_sha256"]
            and launch["terrainArchiveSha256"] == package["archives_sha256"][TERRAIN]
            and launch["cePlanSha256"] == startup["cePlanSha256"] == sha(baseline / PLAN)
            and process["launchSha256"] == startup["launchSha256"] == initial["launchSha256"] == launch_hash
            and initial_process == process_hash and initial_startup == startup_hash
            and initial_console == startup["consoleSha256"] == process["logSha256"]["engine.log"] == console
            and plan["selectedGroups"] == launch["expectedLootGroups"]
            == startup["nativeLootGroupsLoaded"] == initial_groups
            and initial["nativeInitialLootItems"] > 0, "Previous native CE startup and item-spawn evidence do not bind")
    return launch, initial, initial_hash


def verify_reviewed_engine(args, package, plan):
    from prepare_bulk_followup_runtime import reviewed_ce_baseline

    reviewed = args.prior_reviewed_encounter
    baseline = reviewed_ce_baseline(args.prior_package, reviewed)
    engine = reviewed / "reviewed-encounter-engine"
    review = engine / "encounter-review.json"
    launch = read_json(engine / "launch.json")
    require(Path(baseline["ceExport"]) == args.prior_export
            and baseline["inheritedCeGroupCount"] == plan["selectedGroups"]
            and baseline["cePlanSha256"] == sha(args.prior_export / PLAN)
            and baseline["compiledWrpSha256"] == package["wrp_sha256"]
            and baseline["baseTerrainArchiveSha256"] == package["archives_sha256"][TERRAIN],
            "Reviewed encounter evidence does not cover this inherited CE export")
    return engine, launch, read_json(review), baseline["nativeRuntimeProofsSha256"][review.name]


def copy_base(args, engine, launch, output, prior_proof):
    mission = engine / "runtime/mpmissions" / launch["mission"]
    files = (*TYPE_FILES, *BASE_MISSION_EXTRA)
    inventory = prior_proof["oldCeTypeFilesSha256"]
    require(set(files) == inventory.keys(), "Previous CE mission files differ from the audited set")
    for name in files:
        source = args.prior_export / "base-mission" / name
        dest = output / "base-mission" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        checksum = sha(source)
        require(checksum == inventory[name], f"Changed previous base mission file: {name}")
        if args.prior_reviewed_encounter or name != "db/events.xml":
            effective = launch["missionFilesSha256"][name]
            require(effective == sha(mission / name)
                    and (checksum == effective or (args.prior_reviewed_encounter and name in REVIEWED_MISSION_OVERLAYS)),
                    f"Effective prior CE mission differs outside its checked overlays: {name}")
        shutil.copyfile(source, dest)
        require(sha(dest) == checksum, f"Unverified carry-forward mission file: {name}")
    return inventory


def measured_additions(export, input_path, evidence_root, next_package, latest, classes):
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
        require(trial.is_relative_to(evidence_root) and trial not in indexes and layout.is_relative_to(evidence_root),
                f"The measured plan or trial lies outside the selected evidence directory: {trial}")
        evidence, process, launch = (trial / name for name in ("floor-results-proof.json", "result.json", "launch.json"))
        raw, native, started = map(read_json, (evidence, process, launch))
        require(raw["format"] == "berlin-survey-loot-native-floor-evidence-1"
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
    addition = args.append_measured_floor
    require(not (args.new_floor_run and addition), "Choose one measured-floor input")
    if args.new_floor_run:
        root = args.new_floor_run
        input_path = root / "survey/runtime-input.json"
        if not input_path.is_file():
            input_path = root / "survey/input.json"
        addition = (root / "ce-two-districts-only", input_path, root / "survey")
    previous, old_classes = signed_world(args.prior_package, args.prior_build)
    same_package = args.prior_package == args.next_package and args.prior_build == args.next_build
    latest, new_classes = (previous, old_classes) if same_package else signed_world(args.next_package, args.next_build)
    require((same_package and addition is not None) or previous["editableWrpSha256"] != latest["editableWrpSha256"],
            "The same signed revision requires a separately measured floor export")
    prior = args.prior_export
    plan, proof = (read_json(prior / name) for name in (PLAN, "proof.json"))
    proof_keys = {"berlin-descendant-native-ce-evidence-merge-1": "mergedCePlanSha256",
                  "berlin-carried-native-city-ce-evidence-1": "carriedCePlanSha256"}
    require(proof["format"] in proof_keys
            and proof["nextPackageProofSha256"] == sha(args.prior_package / "package-proof.json")
            and proof[proof_keys[proof["format"]]] == sha(prior / PLAN)
            and proof["worldCeRecordsSha256"] == sha(prior / "world-ce-records.jsonl")
            and proof["finalEditableWrpSha256"] == previous["editableWrpSha256"]
            and proof["finalCompiledWrpSha256"] == previous["wrp_sha256"], "Previous merged loot evidence changed")
    verified_files(prior, plan, previous)
    reviewed_evidence = {}
    if args.prior_reviewed_encounter:
        engine, launch, initial, initial_hash = verify_reviewed_engine(args, previous, plan)
        reviewed_evidence = {
            "previousNativeCeEvidenceKind": "reviewed_encounter",
            "previousNativeCeMeasuredTerrainArchiveSha256": launch["terrainArchiveSha256"],
            "previousReviewedEncounterMissionOverlaySha256": {
                name: launch["missionFilesSha256"][name] for name in sorted(REVIEWED_MISSION_OVERLAYS)
                if launch["missionFilesSha256"][name] != proof["oldCeTypeFilesSha256"][name]
            },
        }
    else:
        engine = args.prior_engine
        launch, initial, initial_hash = verify_engine(args, previous, plan)
    stock, surveyed, old_proto, old_ids = load_export(prior, plan, old_classes)
    groups = stock + list(surveyed.values())
    added = {}
    if addition:
        export, new_plan, added, new_proto, new_ids, floor_proof = measured_additions(
            *addition, args.next_package, latest, new_classes)
        new_aliases = {name.casefold() for name in added}
        old_aliases = {name.casefold() for name in old_proto}
        # Game config classes and model paths are case-insensitive. CityGML IDs are preserved verbatim.
        require(added and len(new_aliases) == len(added) and new_aliases.isdisjoint(old_aliases)
                and set(new_ids).isdisjoint(old_ids),
                "The additional floor measurements overlap an inherited class or building ID")
    new_records, new_terrain = requested_records(args.next_build / WORLD, groups + list(added.values()), new_classes)
    if not same_package:
        old_records, old_terrain = requested_records(args.prior_build / WORLD, groups, old_classes)
        require(old_terrain == new_terrain and all(new_records[group] == row for group, row in old_records.items()),
                "Inherited CE groups require the same terrain bytes, object IDs, model paths and transforms")

    with TemporaryDirectory(prefix="berlin-ce-carry-", dir=args.output.parent) as temp:
        ready = Path(temp, "ready")
        model_proof = ready / "native-class-checks"
        model_proof.mkdir(parents=True)
        models, changed = inherited_model_proof(args, previous, latest, old_classes, new_classes, surveyed, model_proof)
        base_files = copy_base(args, engine, launch, ready, proof)
        if added:
            append_xml(prior / MAP, export / MAP, ready / MAP, "map")
            append_xml(prior / PROTO, export / PROTO, ready / PROTO, "prototype")
            (ready / IDS).write_bytes((prior / IDS).read_bytes() + (export / IDS).read_bytes())
            actual_ids = (ready / IDS).read_text(encoding="utf-8").splitlines()
            require(actual_ids == old_ids + new_ids, "Changed inherited or new CE building ID")
            floor_proof["newDistrictTypeVocabulary"] = check_type_vocabulary(ready / "base-mission", new_proto, added)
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
        carried_plan = plan | {
            "format": "berlin-carried-native-city-ce-1", "releaseApproval": False,
            "terrainSha256": archives[TERRAIN], "verifiedNativeObjectCount": latest["nativeObjectCount"],
            "modelPboSha256": [digest for name, digest in archives.items() if name != TERRAIN],
            "selectedGroups": len(new_records), "selectedSurveyedGroups": len(surveyed) + len(added),
            "selectedSurveyedSlots": plan["selectedSurveyedSlots"] + added_slots,
            "nativeBatches": native_batches, "files": {name: sha(ready / name) for name in FILES},
        }
        load_export(ready, carried_plan, new_classes)
        write_json(ready / PLAN, carried_plan)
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
            "nativeCeStartupOnThisExportVerified": False, **reviewed_evidence, **(floor_proof if added else {}),
        })
        require_new(args.output)
        ready.rename(args.output)
    print(f"Carried {len(stock):,} stock groups and {len(surveyed):,} surveyed building groups. Added {len(added):,} measured groups.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("prior-package", "prior-build", "prior-export", "next-package", "next-build",
                 "dayzmake", "output"):
        parser.add_argument("--" + name, type=lambda path: Path(path).resolve(), required=True)
    prior = parser.add_mutually_exclusive_group(required=True)
    prior.add_argument("--prior-engine", type=lambda path: Path(path).resolve())
    prior.add_argument("--prior-reviewed-encounter", type=lambda path: Path(path).resolve(),
                       help="Reviewed encounter parent containing amended CE and its sealed native runtime")
    parser.add_argument("--new-floor-run", type=lambda path: Path(path).resolve())
    parser.add_argument("--append-measured-floor", type=lambda path: Path(path).resolve(), nargs=3,
                        metavar=("CE_EXPORT", "SURVEY_INPUT", "EVIDENCE_DIRECTORY"))
    try:
        carry(parser.parse_args())
    except (BuildError, KeyError, TypeError, OSError, ValueError, ET.ParseError) as error:
        parser.exit(2, f"Berlin CE carry-forward: {error}\n")


if __name__ == "__main__":
    main()
