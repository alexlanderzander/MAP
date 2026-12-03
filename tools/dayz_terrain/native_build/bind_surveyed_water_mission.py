#!/usr/bin/env python3
"""Verify that a surveyed water addition leaves the signed mission's loot and vehicle placements on dry ground."""

import argparse
import csv
import math
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

from build_surveyed_water_successor import FORMAT, HANDOFF, PLACEMENT
from carry_append_only_mission import publish_overlay
from package_catalog import BuildError, TERRAIN, read_json, require_new, write_json
from stage_reviewed_city_world import require, sha


PROOF_FORMAT = "berlin-surveyed-water-mission-overlap-audit-1"
LOOT = "mapgrouppos.xml"
VEHICLES = "cfgeventspawns.xml"


def changed_cells(edits):
    with edits.open(encoding="utf-8", newline="") as stream:
        table = csv.DictReader(stream, delimiter="\t")
        require({"column", "southRow"} <= set(table.fieldnames or ()), "Expected a water bed edit table")
        rows = list(table)
    vertices = {(int(row["column"]), int(row["southRow"])) for row in rows}
    require(len(rows) == len(vertices), "Expected unique, reviewed bed-height edits")
    return vertices, {(x - dx, z - dz) for x, z in vertices for dx in (0, 1) for dz in (0, 1)}


def reviewed_bed(review, bed, edits):
    vertices, affected_cells = changed_cells(edits)
    require(review["format"] == "berlin-surveyed-water-batch-handoff-1"
            and bed["sourceEditsSha256"] == sha(edits)
            and bed["baselineEditableWrpSha256"] == review["baseWrpSha256"]
            and bed["stagedEditableWrpSha256"] == review["bedWrpSha256"]
            and len(vertices) == review["verifiedBedVertexCount"] == bed["changedFloat32HeightVertices"],
            "The reviewed water bed and exact surveyed height edits must match")
    if vertices:
        require(bed.get("appliedBedHeightUpdatesOnly") is True, "The terrain patch must change only bed heights")
    else:
        require(review["baseWrpSha256"] == review["bedWrpSha256"], "A no-edit bed must preserve the exact editable WRP")
    return vertices, affected_cells


def audit(args):
    from shapely import Point
    from shapely.prepared import prep

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_water"))
    from audit_reach_terrain import ORIGIN, checked_surface

    review, bed = (read_json(path) for path in (args.handoff, args.bed_proof))
    vertices, affected_cells = reviewed_bed(review, bed, args.edits)

    expected = {group["sourceSurfaceSha256"] for group in review["compilerGroups"]}
    require({sha(path) for path in args.surface} == expected and len(args.surface) == len(expected),
            "Use each exact water surface source from the compiled handoff")
    surfaces = [prep(checked_surface(path)[2]) for path in args.surface]
    mission_file = args.mission / "proof.json"
    mission = read_json(mission_file)
    source = args.mission / "mission-overlay"
    for member in (LOOT, VEHICLES):
        require(sha(source / member) == mission["verifiedOverlayFilesSha256"][member],
                f"The original mission changed {member}")
    loot = ET.parse(source / LOOT).getroot()
    poses = []
    for record in loot:
        x, y, z = map(float, record.attrib["pos"].split())
        require(all(map(math.isfinite, (x, y, z))), "Nonfinite inherited loot pose")
        poses.append((record.attrib["name"], x, z))
    require(len(poses) == mission["retainedLootGroups"], "The carried loot records differ from the mission proof")
    spawns = [node for event in ET.parse(source / VEHICLES).findall("event") for node in event.findall("pos")]
    require(len(spawns) == 1 and spawns[0].attrib == mission["fixedVehiclePosition"],
            "The carried mission must retain its reviewed fixed test vehicle")
    vehicle = spawns[0].attrib
    poses.append(("fixed VehicleHatchback02", float(vehicle["x"]), float(vehicle["z"])))
    for name, x, z in poses:
        require(math.isfinite(x) and math.isfinite(z) and (math.floor(x / 12), math.floor(z / 12)) not in affected_cells,
                f"A terrain edit is adjacent to a carried pose for {name} at {x},{z}")
        point = Point(ORIGIN[0] + x, ORIGIN[1] + z)
        require(not any(surface.covers(point) for surface in surfaces), f"New water overlaps {name} at {x},{z}")
    return {
        "format": PROOF_FORMAT, "originalMissionProofSha256": sha(mission_file),
        "surveyedWaterHandoffSha256": sha(args.handoff), "surfaceManifestSha256s": sorted(expected),
        "sourceEditsSha256": sha(args.edits), "requiredBaseEditableWrpSha256": review["baseWrpSha256"],
        "verifiedBedVertices": len(vertices), "terrainCellsWithChangedSupport": len(affected_cells),
        "testedLootGroups": len(loot), "testedFixedVehiclePositions": len(spawns),
        "inheritedLootAndVehicleOutsideNewWaterAndEditedTerrain": True,
    }


def bind(args):
    previous_file = args.original / "package-proof.json"
    package_file = args.successor / "package-proof.json"
    world_file = args.world / "stage-proof.json"
    previous, package, world, impact = map(read_json, (previous_file, package_file, world_file, args.audit))
    mission_file = args.mission / "proof.json"
    mission = read_json(mission_file)
    require(world["format"] == FORMAT and previous["diagnosticOnly"] is package["diagnosticOnly"] is True
            and previous["releaseApproval"] is package["releaseApproval"] is False
            and previous["compilerStageProofSha256"] == world["parentCompilerStageProofSha256"]
            and package["compilerStageProofSha256"] == sha(world_file)
            and package["parentPackageProofSha256"] == world["parentPackageProofSha256"] == sha(previous_file)
            and package["waterWorldProofSha256"] == world["waterWorldProofSha256"] == sha(args.world / PLACEMENT)
            and package["waterHandoffSha256"] == world["waterHandoffSha256"] == sha(args.world / HANDOFF)
            and package["archives_sha256"].keys() == previous["archives_sha256"].keys()
            and all(package["archives_sha256"][name] == checksum for name, checksum in previous["archives_sha256"].items()
                    if name != TERRAIN)
            and impact["format"] == PROOF_FORMAT and impact["originalMissionProofSha256"] == sha(mission_file)
            and impact["surveyedWaterHandoffSha256"] == world["waterHandoffSha256"]
            and impact["testedLootGroups"] == mission["retainedLootGroups"]
            and impact["inheritedLootAndVehicleOutsideNewWaterAndEditedTerrain"] is True,
            "The signed water world must match the dry inherited mission and preserve the signed parent assets")
    publish_overlay(args.mission, args.original, args.successor, args.dayzmake, args.output, {
        "waterAppendPlacementProofSha256": package["waterWorldProofSha256"],
        "waterMissionOverlapAuditSha256": sha(args.audit), "addedWaterObjects": len(package["surveyedWaterModelsSha256"]),
        "navigationCaptureMustMatchNewSignedWorld": True,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    inspect = actions.add_parser("audit")
    publish = actions.add_parser("bind")
    for command, options in ((inspect, ("handoff", "bed-proof", "edits", "mission", "output")),
                             (publish, ("audit", "world", "original", "successor", "mission", "dayzmake", "output"))):
        for name in options:
            command.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    inspect.add_argument("--surface", type=lambda value: Path(value).resolve(), action="append", required=True)
    args = parser.parse_args()
    try:
        if args.action == "audit":
            require_new(args.output)
            write_json(args.output, audit(args))
        else:
            bind(args)
    except (BuildError, KeyError, TypeError, ValueError, OSError, ET.ParseError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Cannot bind the native water successor mission: {error}\n")


if __name__ == "__main__":
    main()
