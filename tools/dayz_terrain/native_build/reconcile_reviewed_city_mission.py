#!/usr/bin/env python3
"""Reconcile exact loot anchors after an approved editable city placement delta."""

import argparse
from hashlib import sha256
from mmap import ACCESS_READ, mmap
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from assemble_staged_city_world import copy_tree
from package_catalog import BuildError, read_json, require_new, write_json
from stage_reviewed_city_world import RECEIPT, require, sha
from stage_wannsee_water_world import WORLD
from verify_city_wrp import objects, prefix_end


MAP_GROUPS = Path("mapgrouppos.xml")
UNMODIFIED = (Path("mapgroupproto.xml"), Path("cfgeventspawns.xml"), Path("db/events.xml"))


def group_key(element):
    require(element.tag == "group", "Expected an exact Central Economy placement group")
    x, _, z = map(float, element.attrib["pos"].split())
    return element.attrib["name"].casefold(), struct.pack("<2f", x, z)


def world_anchors(path, group_keys, watched):
    """Read the exact WRP records needed for the mission; keep duplicate matches."""
    groups, records = {}, {}
    classes = {name for name, _ in group_keys}
    count = 0
    with path.open("rb") as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as data:
        for identifier, model, transform, payload in objects(data, prefix_end(data)):
            count += 1
            name = "land_" + model.rsplit("/", 1)[-1].removesuffix(".p3d")
            if name in classes:
                x, _, z = transform[9:12]
                key = name, struct.pack("<2f", x, z)
                if key in group_keys:
                    groups.setdefault(key, []).append((identifier, sha256(payload).hexdigest()))
            if identifier in watched:
                require(identifier not in records, f"Repeated watched WRP object: {identifier}")
                records[identifier] = (model, sha256(payload).hexdigest())
    return count, groups, records


def reconcile(previous, stage, mission, retained_objects, destination):
    require_new(destination)
    compiler = read_json(stage / "stage-proof.json")
    delta_file = stage / "receipts" / "city-placement-proof.json"
    delta = read_json(delta_file)
    bundle_file = mission / "proof.json"
    bundle = read_json(bundle_file)
    require(compiler["format"] == RECEIPT and compiler["releaseApproval"] is False
            and delta["releaseApproval"] is False and bundle["releaseApproval"] is False
            and compiler["exactEditableDiagnosticProofSha256"] == sha(delta_file)
            and compiler["sourceSignedWannseeHausHuthPackageProofSha256"] == bundle["terrainPackageProofSha256"]
            and delta["oldWorldSha256"] == sha(previous)
            and delta["diagnosticEditableWrpSha256"] == compiler["editableWrpSha256"] == sha(stage / WORLD),
            "The original mission and the reviewed editable world must share the exact signed terrain parent")
    source = mission / "mission-overlay"
    files = (MAP_GROUPS, *UNMODIFIED)
    for path in files:
        require(sha(source / path) == bundle["verifiedOverlayFilesSha256"][path.as_posix()],
                f"Changed parent mission member: {path}")
    original = ET.parse(source / MAP_GROUPS).getroot()
    require(original.tag == "map", "Expected a Central Economy placement table")
    elements = {group_key(element): element for element in original}
    require(len(elements) == len(original) == bundle["lootGroups"], "Repeated or missing parent loot groups")
    removed = {int(identifier): row for identifier, row in delta["removedStockProxyRecords"].items()}
    require(not retained_objects & removed.keys(), "A retained test object was retired by this placement")
    tracked = removed.keys() | retained_objects
    old_count, old_groups, old_records = world_anchors(previous, elements.keys(), tracked)
    new_count, new_groups, new_records = world_anchors(stage / WORLD, elements.keys(), tracked)
    require(new_count == compiler["editableObjectCount"] == old_count + delta["addedObjectCount"] - len(removed)
            and old_records.keys() == tracked and new_records.keys() == retained_objects,
            "Retired or retained WRP records disagree with the reviewed delta")
    for identifier, record in removed.items():
        require(old_records[identifier] == (record["path"], record["recordSha256"]),
                f"Retired object changed: {identifier}")
    require(all(old_records[key] == new_records[key] for key in retained_objects),
            "A retained test object changed native path or transform")
    require(old_groups.keys() == elements.keys() and all(len(rows) == 1 for rows in old_groups.values()),
            "The parent mission must bind every group to one exact object")
    retired, kept = [], []
    for key, element in elements.items():
        identifier, digest = old_groups[key][0]
        if identifier in removed:
            require(key not in new_groups, f"Retired loot anchor is unexpectedly still present: {identifier}")
            retired.append({"priorStockObjectId": identifier, "className": element.attrib["name"],
                            "priorCePosition": element.attrib["pos"]})
        else:
            require(new_groups.get(key) == [(identifier, digest)], f"Unreviewed loot anchor change: {identifier}")
            kept.append(element)

    with TemporaryDirectory(prefix="reviewed-mission-", dir=destination.parent) as temp:
        output = Path(temp) / "ready"
        overlay = output / "mission-overlay"
        overlay.mkdir(parents=True)
        positions = ET.Element(original.tag, original.attrib)
        positions.extend(kept)
        ET.indent(positions, space="    ")
        ET.ElementTree(positions).write(overlay / MAP_GROUPS, encoding="utf-8", xml_declaration=True)
        for path in UNMODIFIED:
            (overlay / path).parent.mkdir(exist_ok=True, parents=True)
            copy_tree(source / path, overlay / path)
        write_json(output / "proof.json", {
            "format": "berlin-reviewed-city-mission-reconciliation-1", "releaseApproval": False,
            "parentMissionProofSha256": sha(bundle_file),
            "reviewedWorldStageProofSha256": sha(stage / "stage-proof.json"),
            "editableWrpSha256": compiler["editableWrpSha256"],
            "removedStockLootGroups": sorted(retired, key=lambda row: row["priorStockObjectId"]),
            "retainedLootGroups": len(kept), "retainedTestObjectIds": sorted(retained_objects),
            "verifiedOverlayFilesSha256": {str(path): sha(overlay / path) for path in files},
            "initBindingToNewNativeSignedTerrainPending": True,
            "nativeGameRun": False, "nativePlacementReadbackPending": True,
        })
        require_new(destination)
        output.rename(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("previous_wrp", "reviewed_stage", "parent_mission", "output"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--retain-object", type=int, action="append", default=[],
                        help="additional WRP object ID whose path and transform must remain identical")
    args = parser.parse_args()
    try:
        reconcile(args.previous_wrp.resolve(strict=True), args.reviewed_stage.resolve(strict=True),
                  args.parent_mission.resolve(strict=True), set(args.retain_object),
                  args.output.parent.resolve(strict=True) / args.output.name)
    except (BuildError, KeyError, TypeError, ValueError, OSError, struct.error, ET.ParseError) as error:
        parser.exit(1, f"Cannot reconcile reviewed Berlin mission: {error}\n")
    print(args.output / "proof.json")


if __name__ == "__main__":
    main()
