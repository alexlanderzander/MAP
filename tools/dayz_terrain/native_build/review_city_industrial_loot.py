#!/usr/bin/env python3
"""Review a sealed Berlin CE startup and add exact GIS-backed Industrial floor groups."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

from shapely import STRtree, total_bounds
from shapely.geometry import box, shape

from package_catalog import BuildError, read_json, require_new, write_json
from stage_reviewed_city_world import require, sha


OVERTIME = re.compile(r'^\s*\d+:\d\d:\d\d \[CE\]\[LootRespawner\] \(PRIDummy\) :: Item \[(\d+)\] causing search overtime: "(\w+)"$')
ADD = re.compile(r"^\s*\d+:\d\d:\d\d\s+Adding (\w+) at \[")
SUMMARY = re.compile(r"Initially \(re\)spawned:(\d+), Nominal:(\d+), Total in Map: (\d+) at (\d+) \(sec\)")
REPORT_OVERTIME = re.compile(r"tests:\d+, repeats:\d+ fails:\d+, overtime:(\d+)")
MISSION_FILES = ("mapgrouppos.xml", "mapgroupproto.xml", "db/types.xml", "cfglimitsdefinition.xml",
                 "cfglimitsdefinitionuser.xml", "cfgeconomycore.xml")
INDUSTRIAL_FUNCTIONS = {2111, 2120, 2140, 2141, 2142, 2143, 2150, 2412}
GENERAL_INDUSTRIAL_FUNCTIONS = {2100, 2200}
ALKIS_CATALOG = "https://www.berlin.de/sen/sbw/_assets/service/rechtsvorschriften/bereich-geoportal/liegenschaftskataster/alkis-ok_berlin.pdf#page=97"
CE_GUIDE = "https://community.bistudio.com/wiki/DayZ%3ACentral_Economy_setup_for_custom_terrains"


def tags(node, field):
    return tuple(child.attrib["name"] for child in node.findall(field))


def analyze_startup(args):
    package_path = args.package / "package-proof.json"
    package = read_json(package_path)
    launch_path = args.engine / "launch.json"
    result_path = args.engine / "result.json"
    console_path = args.engine / "engine.log"
    verified_path = args.engine / "ce-startup-verification.json"
    launch, result, verified = map(read_json, (launch_path, result_path, verified_path))
    plan_path = args.export / "ce-plan.json"
    plan = read_json(plan_path)
    require(result["outcome"] == "probe_reported_done" and launch["networkIsolated"] is True
            and verified["nativeHiveInitFinished"] is True and verified["nativeGroupFailures"] == 0
            and launch["packageProofSha256"] == sha(package_path) and launch["compiledWrpSha256"] == package["wrp_sha256"]
            and launch["terrainArchiveSha256"] == package["archives_sha256"]["berlinfull.pbo"] == plan["terrainSha256"]
            and result["launchSha256"] == verified["launchSha256"] == sha(launch_path)
            and result["logSha256"]["engine.log"] == verified["consoleSha256"] == sha(console_path)
            and verified["cePlanSha256"] == launch["cePlanSha256"] == sha(plan_path),
            "The native CE console, export and signed package do not describe the same startup")
    mission = args.engine / "runtime/mpmissions" / launch["mission"]
    for member in MISSION_FILES:
        require(sha(mission / member) == launch["missionFilesSha256"][member], f"Changed native CE mission input: {member}")
    for member in ("mapgrouppos.xml", "mapgroupproto.xml", "ce-building-ids.txt"):
        require(sha(args.export / member) == plan["files"][member], f"Changed verified export: {member}")
    require(all(plan["files"][member] == launch["missionFilesSha256"][member]
                for member in ("mapgrouppos.xml", "mapgroupproto.xml")), "Export differs from the native loaded XML")

    rows = console_path.read_text(encoding="utf-8", errors="replace").splitlines()
    timeouts, add_markers = Counter(), Counter()
    for line in rows:
        if match := OVERTIME.match(line):
            timeouts[(line, match[2])] += 1
        if match := ADD.match(line):
            add_markers[match[1]] += 1
    require(timeouts and set(timeouts.values()) == {2}, "Expected exactly two matching console copies of every overtime")
    timeout_types = Counter(name for _, name in timeouts)
    reported = [int(match[1]) for line in rows if (match := REPORT_OVERTIME.search(line))]
    summary = [tuple(map(int, match.groups())) for line in rows if (match := SUMMARY.search(line))]
    require(len(summary) == 2 and summary[0] == summary[1] and reported == [sum(timeout_types.values())] * 2,
            "The overtime warning stream does not reconcile to the native startup summary")

    types = {row.attrib["name"]: row for row in ET.parse(mission / "db/types.xml").getroot().findall("type")}
    evidence = {}
    for name in sorted(timeout_types, key=lambda key: (-timeout_types[key], key)):
        row = types[name]
        require(add_markers[name] % 2 == 0, f"Unpaired console add markers: {name}")
        evidence[name] = {"overtimeRecords": timeout_types[name], "observedAddNotices": add_markers[name] // 2,
                          "nominal": int(row.findtext("nominal")), "minimum": int(row.findtext("min")),
                          "categories": tags(row, "category"), "usages": tags(row, "usage"),
                          "values": tags(row, "value"), "tags": tags(row, "tag")}
    return package, launch, plan, mission, evidence, summary[0], verified


def source_buildings(args, package, plan, groups):
    tile_index = read_json(args.model_index)
    digest = sha(args.model_index)
    catalog_path = args.package / "catalog/catalog.json"
    catalog = read_json(catalog_path)
    require(package["catalog_sha256"] == sha(catalog_path)
            and digest in plan["modelIndexSha256"] and digest in catalog["city_model_indexes"], "Unsealed CE city model index")
    registered = {row["cityGmlId"]: row for tile in tile_index["tiles"] for row in tile["models"]}
    ids = (args.export / "ce-building-ids.txt").read_text(encoding="utf-8").splitlines()
    source = {row["id"]: row for row in read_json(args.proposals)["buildings"]}
    source_batches = read_json(args.proposals.with_name("placement-batches.json"))
    require(len(ids) == len(set(ids)) == plan["selectedSurveyedGroups"] and set(ids) <= source.keys() <= registered.keys()
            and any(row["sha256"] == sha(args.proposals) for row in source_batches["sources"]),
            "The official city survey does not match the mounted loot-group IDs")
    selected = {}
    for ident in ids:
        contract, row = registered[ident], source[ident]
        name = row["className"]
        require(name == contract["className"] and name in groups
                and contract["path"] == row["model"].lower().replace("\\", "/"), f"Changed signed model for {ident}")
        selected[ident] = row
    return selected


def alkis_functions(args, ids):
    receipt_path = args.alkis_index / "footprint-index.json"
    receipt = read_json(receipt_path)
    db_file = args.alkis_index / receipt["file"]
    require(receipt["input"]["crs"] == "EPSG:25833" and not db_file.is_symlink()
            and db_file.stat().st_size == receipt["bytes"] and receipt["file"] == "footprints.sqlite",
            "The finalized ALKIS index is unavailable")
    query = ("SELECT f.uuid,f.feature_id,p.path,p.sha256 FROM footprints f JOIN pages p ON p.ordinal=f.source_page "
             "WHERE f.status='valid' AND f.uuid IN (%s)" % ",".join("?" for _ in ids))
    with sqlite3.connect(db_file.resolve().as_uri() + "?mode=ro&immutable=1", uri=True) as db:
        db.execute("PRAGMA cache_size=-8192")
        source, = db.execute("SELECT value FROM metadata WHERE name='source'").fetchone()
        complete, = db.execute("SELECT value FROM metadata WHERE name='complete'").fetchone()
        require(json.loads(source) == receipt["input"] and json.loads(complete) == receipt["counts"], "Changed ALKIS index metadata")
        matches = db.execute(query, sorted(ids)).fetchall()
    by_page = defaultdict(dict)
    for ident, feature_id, path, digest in matches:
        by_page[(path, digest)][feature_id] = ident
    objects, pages = defaultdict(list), {}
    for (path, digest), wanted in sorted(by_page.items()):
        file = args.gis / path
        data = read_json(file)
        require(file.is_relative_to(args.gis) and sha(file) == digest, f"Changed official ALKIS page {path}")
        found = set()
        for feature in data["features"]:
            key = feature["id"]
            if key not in wanted:
                continue
            ident = wanted[key]
            require(feature["properties"]["uuid"] == ident and key not in found, f"Invalid official ALKIS UUID {ident}")
            found.add(key)
            objects[ident].append(feature)
        require(found == wanted.keys(), f"The official ALKIS page omits indexed records: {path}")
        pages[path] = digest
    return objects, pages, sha(receipt_path)


def industrial_blocks(args, bounds):
    source = read_json(args.urban_manifest)["sources"]["urban_structure_2024"]
    polygons, properties = [], []
    for page in source["artifacts"]:
        path = args.gis / page["path"]
        require(sha(path) == page["sha256"], f"Changed official 2024 urban-structure page {path.name}")
        for entry in read_json(path)["features"]:
            props = entry["properties"]
            if props["nutz_bauvor"] != "40" or entry["geometry"] is None:
                continue
            region = shape(entry["geometry"])
            if not region.is_valid or region.is_empty or not region.intersects(bounds):
                continue
            polygons.append(region)
            properties.append({"featureId": entry["id"], "district": props["bezirk"],
                               "landUseCode": props["nutz_bauvor"], "landUseLabel": props["nutzung_bauvor"]})
    return STRtree(polygons), properties


def candidate_sources(args, buildings, groups, positions):
    records, pages, index = alkis_functions(args, buildings.keys())
    shapes = {key: shape(row["footprintUtm"]) for key, row in buildings.items()}
    require(all(item.is_valid and item.area > 0 for item in shapes.values()), "Current city source has invalid footprints")
    search, block_props = industrial_blocks(args, box(*total_bounds(list(shapes.values()))))
    selected, held = {}, {}
    classified = Counter()
    for ident, row in buildings.items():
        matches = records.get(ident, [])
        if len(matches) != 1:
            classified["missing_or_ambiguous_exact_ALKIS_UUID"] += 1
            continue
        building = matches[0]
        attrs = building["properties"]
        code = attrs.get("gfk")
        classified[str(code)] += 1
        if code not in INDUSTRIAL_FUNCTIONS | GENERAL_INDUSTRIAL_FUNCTIONS:
            continue
        footprint = shapes[ident]
        reference = shape(building["geometry"])
        require(reference.is_valid and reference.area > 0, f"Malformed surveyed ALKIS footprint: {ident}")
        overlap = footprint.intersection(reference).area / footprint.union(reference).area
        blocks = sorted([(footprint.intersection(search.geometries[i]).area / footprint.area, int(i))
                         for i in search.query(footprint, predicate="intersects")], reverse=True)
        block = block_props[blocks[0][1]] | {"footprintCoverageFraction": blocks[0][0]} if blocks else None
        item = {"cityGmlId": ident, "className": row["className"], "sourceFeatureId": building["id"],
                "officialBuildingFunction": code, "officialBuildingFunctionLabel": attrs["bezgfk"],
                "footprintOverlapIoU": overlap, "officialUrbanContext": block}
        if overlap < .80 or code in GENERAL_INDUSTRIAL_FUNCTIONS and (not block or block["footprintCoverageFraction"] < .80):
            held[ident] = item | {"reason": "insufficient footprint agreement or general function lacks industrial block context"}
            continue
        name = row["className"]
        container, = groups[name].findall("container")
        position, = positions[name]
        x, y, z = (float(axis) for axis in position.attrib["pos"].split())
        raw_slots = [[float(v) for v in node.attrib["pos"].split()] for node in container.findall("point")]
        requested = [[pz-z, py-y, x-px] for px, py, pz in (slot["dayzXYZ"] for slot in row["interior"]["lootSlots"])]
        confirmed = set()
        for point in raw_slots:
            matches = [i for i, slot in enumerate(requested)
                       if max(abs(a - b) for a, b in zip(point, slot, strict=True)) <= .003]
            require(len(matches) == 1 and matches[0] not in confirmed, f"Unbound current native floor slot for {ident}")
            confirmed.add(matches[0])
        require(tags(groups[name], "usage") == ("Town",) and tags(container, "tag") == ("floor",)
                and len(confirmed) == len(raw_slots) > 0, f"Current native floor slots changed for {ident}")
        selected[ident] = item | {"dayzNativeGroupOrigin": [x, y, z], "nativeFloorSlots": len(raw_slots),
                                   "originalSurveyFloorSlots": len(requested),
                                   "groupLootCap": int(groups[name].attrib["lootmax"]),
                                   "containerLootCap": int(container.attrib["lootmax"])}
    return selected, held, classified, pages, index


def active_capacity(root, groups, positions):
    defaults = {row.attrib["name"]: int(row.attrib["lootmax"]) for row in root.findall("defaults/default") if "lootmax" in row.attrib}
    usage_groups = Counter()
    industrial = {}
    for name, instances in positions.items():
        node = groups[name]
        usage_groups.update({flag: len(instances) for flag in tags(node, "usage")})
        if "Industrial" in tags(node, "usage"):
            containers = [{"categories": tags(c, "category"), "tags": tags(c, "tag"), "locationsPerGroup": len(c.findall("point")),
                           "containerLootCap": int(c.attrib.get("lootmax", defaults["container"]))}
                          for c in node.findall("container")]
            industrial[name] = {"instances": len(instances), "usages": tags(node, "usage"),
                                "groupLootCap": int(node.attrib.get("lootmax", defaults["group"])), "containers": containers}
    return usage_groups, industrial


def prototype_matches(item, industrial, selected, groups):
    requested_tags = set(item["tags"])
    categories = set(item["categories"])
    existing_groups, existing_placements = 0, 0
    for row in industrial.values():
        eligible = [container for container in row["containers"] if container["locationsPerGroup"] > 0
                    and categories.intersection(container["categories"])
                    and (not requested_tags or requested_tags.intersection(container["tags"]))]
        if eligible and set(item["usages"]).intersection(row["usages"]):
            existing_groups += row["instances"]
            existing_placements += row["instances"] * sum(c["locationsPerGroup"] for c in eligible)
    possible_additions = []
    if "Industrial" in item["usages"] and (not requested_tags or "floor" in requested_tags):
        for row in selected.values():
            container, = groups[row["className"]].findall("container")
            if categories.intersection(tags(container, "category")):
                possible_additions.append(row["nativeFloorSlots"])
    return {"currentIndustrialGroupInstancesMatchingStaticFilters": existing_groups,
            "currentGroupPointOptionsMatchingStaticFilters": existing_placements,
            "addedIndustrialFloorGroupInstancesMatchingStaticFilters": len(possible_additions),
            "addedIndustrialFloorPointOptionsMatchingStaticFilters": sum(possible_additions),
            "separateAreaValueCheckRequired": bool(item["values"])}


def candidate_xml(source, selected):
    content = source.read_bytes()
    for row in selected.values():
        name = row["className"]
        prefix = f'<group name="{name}" lootmax="2"><usage name="Town"/>'.encode()
        require(content.count(prefix) == 1, f"Expected one unchanged native city group declaration: {name}")
        content = content.replace(prefix, prefix + b'<usage name="Industrial"/>')
    original = ET.parse(source).getroot()
    changed = ET.fromstring(content)
    additions = {row["className"] for row in selected.values()}
    for group in changed.findall("group"):
        if group.attrib["name"] not in additions:
            continue
        tags_added = [tag for tag in group.findall("usage") if tag.attrib["name"] == "Industrial"]
        require(len(tags_added) == 1, f"Unexpected Industrial flags for {group.attrib['name']}")
        group.remove(tags_added[0])
    require(ET.tostring(original) == ET.tostring(changed), "Candidate XML changed more than the chosen usage flags")
    return content


def review(args):
    require_new(args.output)
    package, launch, plan, mission, evidence, summary, start = analyze_startup(args)
    source = mission / "mapgroupproto.xml"
    root = ET.parse(source).getroot()
    groups = {node.attrib["name"]: node for node in root.findall("group")}
    positions = defaultdict(list)
    for node in ET.parse(mission / "mapgrouppos.xml").getroot().findall("group"):
        positions[node.attrib["name"]].append(node)
    require(sum(map(len, positions.values())) == plan["selectedGroups"] == start["nativeLootGroupsLoaded"], "Native group scope changed")
    buildings = source_buildings(args, package, plan, groups)
    selected, held, classifications, pages, alkis_sha = candidate_sources(args, buildings, groups, positions)
    usages, industrial = active_capacity(root, groups, positions)
    tag_overtimes = Counter()
    for row in evidence.values():
        tag_overtimes["+".join(row["tags"]) or "untagged"] += row["overtimeRecords"]
        row["prototypeFilterEvidence"] = prototype_matches(row, industrial, selected, groups)
    with TemporaryDirectory(prefix="berlin-industrial-loot-", dir=args.output.parent) as temp:
        output = Path(temp, "review")
        output.mkdir()
        xml = output / "mapgroupproto.xml"
        xml.write_bytes(candidate_xml(source, selected))
        write_json(output / "proof.json", {
            "format": "berlin-signed-city-CE-industrial-source-review-1", "nativeCandidateTested": False,
            "releaseApproval": False, "engineLogSha256": start["consoleSha256"], "engineLaunchSha256": start["launchSha256"],
            "signedPackageProofSha256": launch["packageProofSha256"], "cePlanSha256": launch["cePlanSha256"],
            "sourceTypeXmlSha256": launch["missionFilesSha256"]["db/types.xml"],
            "sourceLimitsXmlSha256": {name: launch["missionFilesSha256"][name] for name in
                                      ("cfglimitsdefinition.xml", "cfglimitsdefinitionuser.xml")},
            "sourcePositionsSha256": launch["missionFilesSha256"]["mapgrouppos.xml"],
            "sourcePrototypeSha256": launch["missionFilesSha256"]["mapgroupproto.xml"],
            "candidatePrototypeSha256": sha(xml), "officialBuildingSourcePagesSha256": pages,
            "alkisLookupReceiptSha256": alkis_sha, "urbanStructureManifestSha256": sha(args.urban_manifest),
            "sourceOfficialCatalog": ALKIS_CATALOG, "bohemiaCentralEconomyGuide": CE_GUIDE,
            "nativeStartup": {"groups": start["nativeLootGroupsLoaded"], "initialItems": summary[0], "nominal": summary[1],
                              "itemsInMap": summary[2], "seconds": summary[3], "overtimeRecords": sum(tag_overtimes.values()),
                              "itemTypeCount": len(evidence), "usageCounts": usages, "activeIndustrialGroups": industrial,
                              "overtimeByTagSignature": tag_overtimes, "itemEvidence": evidence},
            "currentOfficialBuildingFunctions": classifications, "siteRequirementsHeld": held,
            "industrialUsageAdditions": selected, "addedGroupCount": len(selected),
            "addedOperationalFloorCapacityUpperBound": sum(min(row["nativeFloorSlots"], row["groupLootCap"], row["containerLootCap"])
                                                            for row in selected.values()),
            "addedEligibleExistingFloorPositions": sum(row["nativeFloorSlots"] for row in selected.values()),
            "addedShelves": 0, "typesOrNominalEdits": 0, "placementEdits": 0,
        })
        require_new(args.output)
        output.rename(args.output)
    print(f"Reviewed {len(evidence)} item types and {len(buildings)} exact city groups. "
          f"Prepared Industrial usage for {len(selected)} existing surveyed interiors.")


def stage_export(args):
    require_new(args.output)
    source = args.export / "ce-plan.json"
    evidence_path = args.review / "proof.json"
    revised = args.review / "mapgroupproto.xml"
    source_proto = args.export / revised.name
    plan, evidence = map(read_json, (source, evidence_path))
    changes = evidence["industrialUsageAdditions"]
    require(evidence["format"] == "berlin-signed-city-CE-industrial-source-review-1"
            and evidence["nativeCandidateTested"] is evidence["releaseApproval"] is False
            and evidence["cePlanSha256"] == sha(source)
            and evidence["sourcePrototypeSha256"] == sha(source_proto) == plan["files"][revised.name]
            and evidence["candidatePrototypeSha256"] == sha(revised)
            and revised.read_bytes() == candidate_xml(source_proto, changes)
            and len(changes) == evidence["addedGroupCount"] > 0, "The candidate XML differs from its verified declarations")
    with TemporaryDirectory(prefix="berlin-industrial-ce-stage-", dir=args.output.parent) as temp:
        out = Path(temp, "export")
        out.mkdir()
        for name in ("mapgrouppos.xml", "ce-building-ids.txt"):
            path = args.export / name
            require(sha(path) == plan["files"][name], f"Changed native CE export member: {name}")
            shutil.copyfile(path, out / name)
        shutil.copyfile(revised, out / revised.name)
        write_json(out / "ce-plan.json", plan | {"files": plan["files"] | {revised.name: sha(out / revised.name)},
                   "baselineCePlanSha256": evidence["cePlanSha256"], "industrialUsageReviewSha256": sha(evidence_path)})
        out.rename(args.output)
    print(f"Staged the verified {len(changes)}-building candidate for the existing isolated CE runner.")


def main(argv):
    cli = argparse.ArgumentParser(description=__doc__)
    if argv[:1] == ["stage-export"]:
        fields = ("review", "export", "output")
        action, argv = stage_export, argv[1:]
    else:
        fields = ("engine", "export", "package", "model-index", "proposals", "alkis-index", "gis", "urban-manifest", "output")
        action = review
    for name in fields:
        cli.add_argument("--" + name, required=True, type=lambda s: Path(s).resolve())
    try:
        action(cli.parse_args(argv))
    except (BuildError, KeyError, TypeError, ValueError, OSError, sqlite3.Error) as error:
        sys.exit(f"Berlin native CE industrial loot: {error}")


if __name__ == "__main__":
    main(sys.argv[1:])
