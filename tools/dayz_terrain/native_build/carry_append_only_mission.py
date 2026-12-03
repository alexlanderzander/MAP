#!/usr/bin/env python3
"""Carry a signed mission overlay to a new world whose prior placements are byte-identical."""

import argparse
from mmap import ACCESS_READ, mmap
from pathlib import Path
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from bind_reviewed_city_mission import FILES, INIT, NAV, mission_init_for_terrain, verified_terrain_archive
from package_catalog import BuildError, TERRAIN, read_json, require_new, write_json
from reconcile_reviewed_city_mission import MAP_GROUPS
from stage_reviewed_city_world import require, sha
from stage_wannsee_water_world import WORLD


def textured_descendant(original, overlay):
    original_file = original / "package-proof.json"
    textured_file = overlay / "package-proof.json"
    parent, variant = map(read_json, (original_file, textured_file))
    require(parent["diagnosticOnly"] is True and variant["diagnosticOnly"] is True
            and parent["releaseApproval"] is False and variant["releaseApproval"] is False
            and variant["parentPackageProofSha256"] == sha(original_file)
            and variant["compilerStageProofSha256"] == parent["compilerStageProofSha256"]
            and variant["wrp_sha256"] == parent["wrp_sha256"]
            and set(variant["archives_sha256"]) == set(parent["archives_sha256"])
            and all(variant["archives_sha256"][key] == value for key, value in parent["archives_sha256"].items()
                    if key != TERRAIN), "The satellite package must preserve its native world and signed add-ons")
    return parent, variant


def verify_append(predecessor, successor, prior, next_world):
    before_proof, after_proof = predecessor / "stage-proof.json", successor / "stage-proof.json"
    before, after = map(read_json, (before_proof, after_proof))
    delta_file = successor / "receipts" / "city-entrance-placement-proof.json"
    delta = read_json(delta_file)
    require(prior["compilerStageProofSha256"] == sha(before_proof) == after["parentCompilerStageProofSha256"]
            and next_world["compilerStageProofSha256"] == sha(after_proof)
            and delta["sourceCompilerStageProofSha256"] == sha(before_proof)
            and not delta["removedStockProxyRecords"] and delta["releaseApproval"] is False
            and delta["oldWorldSha256"] == before["editableWrpSha256"] == sha(predecessor / WORLD)
            and delta["diagnosticEditableWrpSha256"] == after["editableWrpSha256"] == sha(successor / WORLD)
            and delta["preservedWorldObjectRecordsExact"] == before["editableObjectCount"]
            and after["editableObjectCount"] == before["editableObjectCount"] + delta["addedObjectCount"],
            "The native package must extend the verified editable parent without retirements")
    verify_preserved_records(predecessor / WORLD, successor / WORLD)
    return delta, sha(delta_file)


def verify_preserved_records(prior_wrp, next_wrp):
    with (prior_wrp.open("rb") as a, next_wrp.open("rb") as b,
          mmap(a.fileno(), 0, access=ACCESS_READ) as source, mmap(b.fileno(), 0, access=ACCESS_READ) as target,
          memoryview(source) as source_view, memoryview(target) as target_view):
        require(len(target) > len(source) and source_view[:-56] == target_view[:len(source) - 56]
                and source[-56:] == target[-56:], "The inherited world object bytes or terminator changed")


def publish_overlay(mission, predecessor_package, successor_package, dayzmake, output, evidence):
    require_new(output)
    previous_proof_path = mission / "proof.json"
    previous = read_json(previous_proof_path)
    old_package_file = predecessor_package / "package-proof.json"
    new_package_file = successor_package / "package-proof.json"
    old_terrain, new_terrain = map(read_json, (old_package_file, new_package_file))
    require(previous["format"] == "berlin-reviewed-city-signed-mission-overlay-1"
            and previous["releaseApproval"] is False
            and previous["terrainPackageProofSha256"] == sha(old_package_file)
            and previous["nativeWrpSha256"] == old_terrain["wrp_sha256"]
            and previous["terrainArchiveSha256"] == old_terrain["archives_sha256"][TERRAIN],
            "The existing mission must match the signed predecessor")
    source = mission / "mission-overlay"
    for path in (*FILES, INIT):
        require(sha(source / path) == previous["verifiedOverlayFilesSha256"][path.as_posix()],
                f"The predecessor mission changed: {path}")
    navigation = mission / NAV
    require(sha(navigation) == previous["capturePlanSha256"], "The navigation capture plan changed")
    archive_sha = verified_terrain_archive(successor_package, new_terrain, dayzmake)
    init = mission_init_for_terrain(source / INIT, previous["terrainArchiveSha256"], archive_sha)

    with TemporaryDirectory(prefix="berlin-append-only-mission-", dir=output.parent) as temp:
        result = Path(temp) / "mission"
        overlay = result / "mission-overlay"
        overlay.mkdir(parents=True)
        files = {}
        for path in FILES:
            destination = overlay / path
            destination.parent.mkdir(exist_ok=True, parents=True)
            copyfile(source / path, destination)
            files[path.as_posix()] = sha(destination)
        groups = ET.parse(overlay / MAP_GROUPS).getroot()
        require(groups.tag == "map" and len(groups) == previous["retainedLootGroups"], "Unexpected retained loot group count")
        copyfile(navigation, result / NAV)
        (overlay / INIT).write_bytes(init)
        files[INIT.as_posix()] = sha(overlay / INIT)
        write_json(result / "proof.json", {
            **previous, **evidence, "terrainPackageProofSha256": sha(new_package_file),
            "terrainArchiveSha256": archive_sha, "nativeWrpSha256": new_terrain["wrp_sha256"],
            "missionInitTerrainIdentifier": archive_sha, "predecessorMissionProofSha256": sha(previous_proof_path),
            "verifiedOverlayFilesSha256": files, "nativeGameRun": False, "releaseApproval": False,
        })
        require_new(output)
        result.rename(output)


def carry(args):
    prior, painted_prior = textured_descendant(args.prior_package, args.prior_satellite_package)
    next_world, painted = textured_descendant(args.package, args.satellite_package)
    require(next_world["parentPackageProofSha256"] == sha(args.prior_package / "package-proof.json")
            and all(next_world["archives_sha256"].get(key) == value for key, value in prior["archives_sha256"].items()
                    if key != TERRAIN)
            and painted_prior["satelliteOverlayProofSha256"] == painted["satelliteOverlayProofSha256"]
            and painted_prior["changedSatelliteMembers"] == painted["changedSatelliteMembers"],
            "The prior signed assets and satellite additions must be preserved")
    delta, delta_sha = verify_append(args.prior_world, args.world, prior, next_world)
    publish_overlay(args.mission, args.prior_satellite_package, args.satellite_package, args.dayzmake, args.output, {
        "appendPlacementProofSha256": delta_sha, "addedCityObjects": delta["addedObjectCount"],
        "preservedObjectCountExact": delta["preservedWorldObjectRecordsExact"],
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("prior-world", "world", "prior-package", "package", "prior-satellite-package", "satellite-package",
                 "mission", "dayzmake", "output"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    args = parser.parse_args()
    try:
        carry(args)
    except (BuildError, KeyError, TypeError, ValueError, OSError, ET.ParseError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Cannot carry the Berlin mission to its appended world: {error}\n")
    print(args.output / "proof.json")


if __name__ == "__main__":
    main()
