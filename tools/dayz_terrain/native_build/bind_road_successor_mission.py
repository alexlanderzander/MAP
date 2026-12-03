#!/usr/bin/env python3
"""Carry the existing mission to a signed native world with append-only road assets."""

import argparse
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET

from carry_append_only_mission import publish_overlay, verify_preserved_records
from package_catalog import BuildError, TERRAIN, read_json
from stage_measured_road_successor import CONTRACT, DRAFT, FORMAT, REPLAY
from stage_reviewed_city_world import require, sha
from stage_wannsee_water_world import WORLD


def bind(args):
    prior_stage_file = args.prior_world / "stage-proof.json"
    stage_file = args.world / "stage-proof.json"
    parent_file = args.prior_package / "package-proof.json"
    package_file = args.package / "package-proof.json"
    contract_file = args.world / CONTRACT
    draft_file, replay_file = args.world / DRAFT, args.world / REPLAY
    prior_stage, stage, parent, package, contract, draft, replay = map(
        read_json, (prior_stage_file, stage_file, parent_file, package_file, contract_file, draft_file, replay_file)
    )
    count = len(package["compiledRoadModelHashes"])
    require(stage["format"] == FORMAT and parent["diagnosticOnly"] is package["diagnosticOnly"] is True
            and parent["releaseApproval"] is package["releaseApproval"] is False
            and parent["compilerStageProofSha256"] == contract["parentCompilerStageProofSha256"] == sha(prior_stage_file)
            and package["compilerStageProofSha256"] == sha(stage_file)
            and package["parentPackageProofSha256"] == contract["parentPackageProofSha256"] == sha(parent_file)
            and contract["parentNativeWrpSha256"] == parent["wrp_sha256"]
            and stage["reviewContractSha256"] == sha(contract_file)
            and package["nativeRoadReplaySha256"] == contract["nativeRoadReplaySha256"] == sha(replay_file)
            and contract["roadDraftProofSha256"] == replay["draftProofSha256"] == sha(draft_file)
            and replay["nativePlacementReplayByteIdentical"] is True
            and package["compiledRoadModelHashes"] == replay["compiledRoadModelHashes"]
            and package["archives_sha256"].keys() == parent["archives_sha256"].keys()
            and all(package["archives_sha256"][key] == value for key, value in parent["archives_sha256"].items()
                    if key != TERRAIN)
            and all(package.get(key) == parent.get(key) for key in ("changedSatelliteMembers", "satelliteOverlayProofSha256")),
            "The road package must preserve the exact signed parent and its satellite tiles")
    require(count > 0 and draft["baseEditableWrpSha256"] == prior_stage["editableWrpSha256"] == sha(args.prior_world / WORLD)
            and draft["editableWrpSha256"] == replay["editableWrpSha256"] == stage["editableWrpSha256"]
            == sha(args.world / WORLD)
            and draft["preservedObjectCountExact"] == replay["preservedObjectCountExact"] == prior_stage["editableObjectCount"]
            and draft["editableObjectCount"] == stage["editableObjectCount"] == prior_stage["editableObjectCount"] + count,
            "The road successor must retain every inherited placement")
    verify_preserved_records(args.prior_world / WORLD, args.world / WORLD)
    publish_overlay(args.mission, args.prior_package, args.package, args.dayzmake, args.output, {
        "roadAppendPlacementProofSha256": sha(draft_file), "addedRoadObjects": count,
        "preservedObjectCountExact": draft["preservedObjectCountExact"],
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("prior-world", "world", "prior-package", "package", "mission", "dayzmake", "output"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    args = parser.parse_args()
    try:
        bind(args)
    except (BuildError, KeyError, TypeError, ValueError, OSError, ET.ParseError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Cannot bind the native road successor mission: {error}\n")
    print(args.output / "proof.json")


if __name__ == "__main__":
    main()
