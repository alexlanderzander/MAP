#!/usr/bin/env python3
"""Carry reviewed economy anchors to a signed append-only Berlin world."""

import argparse
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET

from build_screened_city_successor import APPEND, FORMAT
from carry_append_only_mission import publish_overlay, verify_preserved_records
from package_catalog import BuildError, TERRAIN, read_json
from stage_reviewed_city_world import require, sha
from stage_wannsee_water_world import WORLD


def bind(args):
    base_file = args.base / "stage-proof.json"
    stage_file = args.stage / "stage-proof.json"
    old_file = args.parent / "package-proof.json"
    new_file = args.package / "package-proof.json"
    mission_file = args.mission / "proof.json"
    append_file = args.stage / APPEND
    base, stage, old, new, mission, append, impact = map(
        read_json, (base_file, stage_file, old_file, new_file, mission_file, append_file, args.impact))
    require(stage["format"] == FORMAT and stage["worldCompilerStagingRun"] is True
            and stage["releaseApproval"] is old["releaseApproval"] is new["releaseApproval"] is False
            and old["compilerStageProofSha256"] == stage["parentCompilerStageProofSha256"] == sha(base_file)
            and new["compilerStageProofSha256"] == sha(stage_file)
            and new["parentPackageProofSha256"] == append["parentPackageProofSha256"] == sha(old_file)
            and new["screenedAppendSha256"] == stage["screenedAppendSha256"] == sha(append_file)
            and new["addedScreenedBuildings"] == append["exactAppendedBuildingCount"]
            and stage["expectedNonTerrainArchivesSha256"] == {name: checksum for name, checksum in new["archives_sha256"].items()
                                                              if name != TERRAIN}
            and all(new["archives_sha256"].get(name) == checksum for name, checksum in old["archives_sha256"].items()
                    if name != TERRAIN)
            and sha(args.base / WORLD) == base["editableWrpSha256"] == append["parentEditableWrpSha256"]
            and sha(args.stage / WORLD) == stage["editableWrpSha256"] == append["editableWrpSha256"]
            and append["preservedAllOldObjectBytes"] is True and not append["stockObjectRetirementsApproved"]
            and append["oldObjectCount"] == base["editableObjectCount"],
            "The signed compiler descendant must preserve the exact parent world records and archives")
    selected_ids = {row["cityGmlId"] for row in append["appendedBuildings"]}
    require(impact["format"] == "riffy-berlin-koepenick-cohort-inherited-mission-contact-audit-1"
            and impact["releaseApproval"] is False and impact["parentMissionProofSha256"] == sha(mission_file)
            and impact["parentPackageProofSha256"] == sha(old_file)
            and sha(args.impact) == append["screenProofSha256s"]["inheritedMission"]
            and impact["retainedLootGroupsChecked"] == mission["retainedLootGroups"]
            and impact["fixedVehiclePosition"] == mission["fixedVehiclePosition"]
            and selected_ids.isdisjoint(impact["heldCandidateIds"]),
            "The carried mission anchors must pass the screened building overlap checks")
    verify_preserved_records(args.base / WORLD, args.stage / WORLD)
    publish_overlay(args.mission, args.parent, args.package, args.dayzmake, args.output, {
        "appendPlacementProofSha256": sha(append_file), "cityMissionOverlapAuditSha256": sha(args.impact),
        "addedCityObjects": len(selected_ids), "preservedObjectCountExact": base["editableObjectCount"],
        "navigationCaptureMustMatchNewSignedWorld": True, "newBuildingLootVerificationPending": True,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("base", "stage", "parent", "package", "mission", "impact", "dayzmake", "output"):
        parser.add_argument("--" + field, type=lambda value: Path(value).resolve(), required=True)
    args = parser.parse_args()
    try:
        bind(args)
    except (BuildError, KeyError, TypeError, ValueError, OSError, ET.ParseError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Cannot bind the screened Berlin successor mission: {error}\n")


if __name__ == "__main__":
    main()
