#!/usr/bin/env python3
"""Bind the reviewed Central Economy overlay to the exact signed native test package."""

import argparse
from pathlib import Path
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from package_catalog import BuildError, TERRAIN, checked_file, command, read_json, require_new, write_json
from reconcile_reviewed_city_mission import MAP_GROUPS, UNMODIFIED
from stage_reviewed_city_world import require, sha


FILES = (MAP_GROUPS, *UNMODIFIED)
INIT = Path("init.c")
NAV = "huth-navigation-tiles.tsv"


def bound_packages(original, successor, baseline):
    original_proof = original / "package-proof.json"
    successor_proof = successor / "package-proof.json"
    compiled, textured = map(read_json, (original_proof, successor_proof))
    require(compiled["diagnosticOnly"] is True and textured["diagnosticOnly"] is True
            and compiled["releaseApproval"] is False and textured["releaseApproval"] is False
            and compiled["parentPackageProofSha256"] == baseline["terrainPackageProofSha256"]
            and textured["parentPackageProofSha256"] == sha(original_proof)
            and textured["compilerStageProofSha256"] == compiled["compilerStageProofSha256"]
            and textured["wrp_sha256"] == compiled["wrp_sha256"]
            and {key: value for key, value in textured["archives_sha256"].items() if key != TERRAIN}
            == {key: value for key, value in compiled["archives_sha256"].items() if key != TERRAIN},
            "The texture variant must preserve the approved native world and its add-ons")
    return textured


def verified_terrain_archive(package_path, terrain, dayzmake):
    package = package_path / "release" / "@BerlinFull"
    archive = package / "addons" / TERRAIN
    key, = (package / "keys").glob("*.bikey")
    signature = checked_file(archive.with_name(f"{archive.name}.{key.stem}.bisign"))
    archive_sha = sha(archive)
    require(archive_sha == terrain["archives_sha256"][TERRAIN], "Changed signed terrain archive")
    command(dayzmake, "verify", key, archive, signature)
    return archive_sha


def mission_init_for_terrain(template, old_sha, new_sha):
    old_tag = f"terrain_sha256={old_sha}".encode("ascii")
    new_tag = f"terrain_sha256={new_sha}".encode("ascii")
    init = template.read_bytes()
    require(init.count(old_tag) == 1 and new_tag not in init, "Expected the exact old terrain identifier once")
    return init.replace(old_tag, new_tag)


def bind(original, successor, source, reconciled, dayzmake, target):
    require_new(target)
    require(not any(target.is_relative_to(path) for path in (original, successor, source, reconciled)),
            "Write the new mission overlay outside the verified inputs")
    source_proof, reconciled_proof = source / "proof.json", reconciled / "proof.json"
    baseline, mission = map(read_json, (source_proof, reconciled_proof))
    terrain = bound_packages(original, successor, baseline)
    require(baseline["format"] == "berlin-wannsee-huth-joint-mission-offline-1"
            and mission["format"] == "berlin-reviewed-city-mission-reconciliation-1"
            and baseline["releaseApproval"] is False and mission["releaseApproval"] is False
            and mission["initBindingToNewNativeSignedTerrainPending"] is True
            and mission["parentMissionProofSha256"] == sha(source_proof)
            and mission["reviewedWorldStageProofSha256"] == terrain["compilerStageProofSha256"],
            "The reconciled loot overlay must match the compiler stage used for this native package")
    require(sha(source / NAV) == baseline["capturePlanSha256"], "The navigation capture plan changed")
    archive_sha = verified_terrain_archive(successor, terrain, dayzmake)
    template = source / "mission-overlay" / INIT
    require(sha(template) == baseline["verifiedOverlayFilesSha256"][INIT.as_posix()], "Changed mission init template")
    init = mission_init_for_terrain(template, baseline["terrainArchiveSha256"], archive_sha)
    source_files = reconciled / "mission-overlay"
    with TemporaryDirectory(prefix="berlin-signed-mission-overlay-", dir=target.parent) as temp:
        result = Path(temp) / "mission"
        overlay = result / "mission-overlay"
        overlay.mkdir(parents=True)
        outputs = {}
        for path in FILES:
            data = source_files / path
            require(sha(data) == mission["verifiedOverlayFilesSha256"][path.as_posix()], f"Changed mission file {path}")
            if path in UNMODIFIED:
                require(sha(data) == baseline["verifiedOverlayFilesSha256"][path.as_posix()], f"Changed baseline mission file {path}")
            destination = overlay / path
            destination.parent.mkdir(exist_ok=True, parents=True)
            copyfile(data, destination)
            outputs[path.as_posix()] = sha(destination)
        groups = ET.parse(overlay / MAP_GROUPS).getroot()
        require(groups.tag == "map" and len(groups) == mission["retainedLootGroups"], "Changed retained loot group count")
        (overlay / INIT).write_bytes(init)
        outputs[INIT.as_posix()] = sha(overlay / INIT)
        copyfile(source / NAV, result / NAV)
        write_json(result / "proof.json", {
            "format": "berlin-reviewed-city-signed-mission-overlay-1", "terrainPackageProofSha256": sha(successor / "package-proof.json"),
            "terrainArchiveSha256": archive_sha, "nativeWrpSha256": terrain["wrp_sha256"],
            "missionInitTerrainIdentifier": archive_sha, "sourceMissionProofSha256": sha(source_proof),
            "reconciledMissionProofSha256": sha(reconciled_proof), "verifiedOverlayFilesSha256": outputs,
            "retainedLootGroups": len(groups), "removedStockLootGroups": mission["removedStockLootGroups"],
            "activeEventNames": baseline["activeEvents"], "fixedVehiclePosition": baseline["fixedVehiclePosition"],
            "capturePlanSha256": sha(result / NAV), "nativeGameRun": False, "releaseApproval": False,
        })
        require_new(target)
        result.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("original-package", "satellite-package", "baseline-mission", "reconciled-mission", "dayzmake", "output"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    args = parser.parse_args()
    try:
        bind(args.original_package, args.satellite_package, args.baseline_mission, args.reconciled_mission,
             args.dayzmake, args.output)
    except (BuildError, KeyError, TypeError, ValueError, OSError, ET.ParseError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Cannot bind the native Berlin mission: {error}\n")
    print(args.output / "proof.json")


if __name__ == "__main__":
    main()
