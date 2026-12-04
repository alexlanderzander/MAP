#!/usr/bin/env python3
"""Transfer verified CE groups to a signed descendant without relabeling measurements."""

import argparse
from collections import defaultdict
from functools import cache
from hashlib import sha256
import json
import math
from mmap import ACCESS_READ, mmap
from pathlib import Path
import re
import shutil
from struct import pack, unpack_from
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from package_catalog import MANIFEST, TERRAIN, BuildError, command, read_json, require_new, write_json
from package_wannsee_water_world import catalog_members
from stage_reviewed_city_world import require, sha
from stage_wannsee_water_world import WORLD
from verify_city_wrp import objects, prefix_end


MAP, PROTO, IDS = "mapgrouppos.xml", "mapgroupproto.xml", "ce-building-ids.txt"
TYPE_FILES = (
    "cfgeconomycore.xml", "cfglimitsdefinition.xml", "cfglimitsdefinitionuser.xml", "cfgspawnabletypes.xml",
    "cfgrandompresets.xml", "db/types.xml", "db/economy.xml", "db/globals.xml",
)
BASE_MISSION_EXTRA = (
    "cfgenvironment.xml", "cfgeventgroups.xml", "cfgeventspawns.xml", "cfggameplay.json", "cfgplayerspawnpoints.xml",
    "cfgweather.xml", "db/events.xml", "db/messages.xml",
)


def signed_world(directory, compiler):
    pfile = directory / "package-proof.json"
    package = read_json(pfile)
    sfile = compiler / "stage-proof.json"
    stage = read_json(sfile)
    catalog = directory / "catalog"
    manifest = read_json(catalog / MANIFEST)
    require(package["releaseApproval"] is False
            and package["compilerStageProofSha256"] == sha(sfile)
            and package["catalog_sha256"] == sha(catalog / MANIFEST)
            and package["editableWrpSha256"] == stage["editableWrpSha256"] == sha(compiler / WORLD)
            and package["nativeObjectCount"] == stage["editableObjectCount"]
            and "object IDs/transforms" in package["physicalCheckOutput"]
            and {entry["archive"] for entry in manifest["packages"]} == package["archives_sha256"].keys(),
            "The compiler WRP, signed archive inventory and physical world readback disagree")
    classes = {}
    for digest in manifest["city_model_indexes"]:
        index = catalog / f"city-model-index-{digest}.json"
        require(sha(index) == digest, f"Changed signed city class index: {index}")
        for tile in read_json(index)["tiles"]:
            archive = tile["package"]["archive"]
            for record in tile["models"]:
                alias = record["className"]
                require(alias not in classes, f"Repeated city class: {alias}")
                classes[alias] = record | {"archive": archive}
    return package, classes


def verified_files(directory, proof, package):
    archives = package["archives_sha256"]
    require(proof["version"] == 1 and proof["terrainSha256"] == archives[TERRAIN]
            and proof["verifiedNativeObjectCount"] == package["nativeObjectCount"]
            and sorted(proof["modelPboSha256"]) == sorted(value for name, value in archives.items() if name != TERRAIN)
            and proof["nativeBatches"] and {MAP, PROTO, IDS} <= proof["files"].keys(),
            "The CE source does not match the exact native package")
    for filename, digest in proof["files"].items():
        file = Path(filename)
        require(len(file.parts) == 1 and sha(directory / file) == digest, f"Unbound CE output: {filename}")


def load_export(directory, proof, classes):
    root = ET.parse(directory / MAP).getroot()
    prototypes = ET.parse(directory / PROTO).getroot()
    identifiers = (directory / IDS).read_text(encoding="utf-8").splitlines()
    names = {node.attrib["name"]: node for node in prototypes.findall("group")}
    require(root.tag == "map" and prototypes.tag == "prototype"
            and len(names) == len(prototypes.findall("group"))
            and len(root) == proof["selectedGroups"]
            and len(identifiers) == len(set(identifiers)) == proof["selectedSurveyedGroups"], "Inconsistent CE file or ID counts")
    stock, surveyed = [], {}
    for group in root:
        alias = group.attrib["name"]
        require(group.tag == "group" and alias in names, f"No exact prototype for CE group: {alias}")
        if alias in classes:
            require(alias not in surveyed, f"Repeated surveyed group: {alias}")
            surveyed[alias] = group
        else:
            stock.append(group)
    require({classes[alias]["cityGmlId"] for alias in surveyed} == set(identifiers)
            and len(surveyed) == len(identifiers)
            and len(stock) == proof["stockGeometryMatches"]
            and sum(len(names[name].findall("container/point")) for name in surveyed) == proof["selectedSurveyedSlots"],
            "The audited CE groups or accepted source slots differ from the receipts")
    return stock, surveyed, names, identifiers


def position(group):
    return pack("<3f", *map(float, group.attrib["pos"].split()))


def match_rotation(group, matrix):
    def close(left, right):
        return abs((left - right + 180.) % 360. - 180.) <= .01
    r, u, f = matrix[:3], matrix[3:6], matrix[6:9]
    yaw = math.degrees(math.atan2(f[0], f[2]))
    if "rpy" in group.attrib:
        roll, pitch, expected_yaw = map(float, group.attrib["rpy"].split())
        if not (close(expected_yaw, yaw)
                and close(pitch, math.degrees(math.asin(max(-1., min(1., f[1] / math.hypot(*f))))))
                and close(roll, -math.degrees(math.atan2(r[1] / math.hypot(*r), u[1] / math.hypot(*u))))):
            return False
    return close(float(group.attrib["a"]), 90. - yaw)


def requested_records(path, groups, classes):
    wanted = defaultdict(list)
    for group in groups:
        class_name = group.attrib["name"]
        index = classes[class_name]["path"] if class_name in classes else class_name.lower()
        wanted[index, position(group)].append(group)
    found = {}
    with path.open("rb") as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as wrp, memoryview(wrp) as view:
        prefix = prefix_end(wrp)
        terrain_sha = sha256(view[:prefix]).hexdigest()
        for ident, model, _, raw in objects(wrp, prefix):
            keys = (model, "land_" + model.rsplit("/", 1)[-1].removesuffix(".p3d").lower())
            for group in (group for key in keys for group in wanted.get((key, raw[36:48]), ())):
                if match_rotation(group, unpack_from("<9f", raw)):
                    require(group not in found, f"Ambiguous exact native placement for CE group {model} {ident}")
                    found[group] = ident, model, sha256(raw).hexdigest()
    require(len(found) == len(groups), f"{len(groups) - len(found)} CE groups lack a unique exact WRP placement in {path}")
    return found, terrain_sha


def class_body(text, alias):
    candidates = list(re.finditer(rf"\bclass\s+{re.escape(alias)}\b[^;{{}}]*\{{", text))
    require(len(candidates) == 1, f"Missing or ambiguous native property declaration: {alias}")
    tokens = re.compile(r'"(?:[^"\n]|"")*"|[{}]')
    first, = candidates
    depth = 1
    for token in tokens.finditer(text, first.end()):
        depth += {"{": 1, "}": -1}.get(token.group(), 0)
        if not depth:
            return text[first.start():token.end()]
    raise BuildError(f"Unclosed native class: {alias}")


def inherited_model_proof(args, previous, latest, old_class, new_class, old_survey, output):
    receipts = {}
    for alias in old_survey:
        original, successor = old_class[alias], new_class[alias]
        require(original == successor, f"The signed native model or class identity changed: {alias}")
        path, digest, archive = original["path"], original["odolSha256"], original["archive"]
        for directory, compiler, package in (
            (args.prior_package, args.prior_build, previous), (args.next_package, args.next_build, latest),
        ):
            require(sha(compiler / "project" / path) == digest
                    and catalog_members_cached(directory, archive)[Path(path).name][0] == digest,
                    f"Accepted native slots no longer use the exact signed ODOL bytes: {path}")
        receipts[alias] = {"cityGmlId": original["cityGmlId"], "nativeModel": path, "archive": archive, "odolSha256": digest}
    changed = {row["archive"] for row in receipts.values()
               if previous["archives_sha256"][row["archive"]] != latest["archives_sha256"][row["archive"]]}
    for archive in sorted(changed):
        texts = []
        for direction, directory, package in (
            ("prior", args.prior_package, previous), ("current", args.next_package, latest),
        ):
            pbo = directory / "release/@BerlinFull/addons" / archive
            require(sha(pbo) == package["archives_sha256"][archive], f"Changed signed class archive: {pbo}")
            raw, cpp = (output / f"{direction}-{archive}.{extension}" for extension in ("bin", "cpp"))
            command(args.dayzmake, "cat", pbo, "config.bin", raw)
            require(sha(raw) == catalog_members_cached(directory, archive)["config.bin"][0], "Changed signed native class config")
            command(args.dayzmake, "derapify", raw, cpp)
            texts.append(cpp.read_text(encoding="utf-8"))
        for alias, row in receipts.items():
            if row["archive"] == archive:
                was, now = (class_body(text, alias) for text in texts)
                require(was == now, f"A retained compiled class changed in its enlarged shard: {alias}")
                row["unchangedNativeClassDeclarationSha256"] = sha256(now.encode()).hexdigest()
    return receipts, sorted(changed)


@cache
def catalog_members_cached(directory, archive):
    catalog = directory / "catalog"
    manifest = read_json(catalog / MANIFEST)
    row, = (entry for entry in manifest["packages"] if entry["archive"] == archive)
    require(sha(catalog / (archive + ".files.tsv")) == row["files_sha256"], f"Changed signed member table: {archive}")
    return catalog_members(catalog, archive)


def copy_type_base(prior_survey, checked, target, eastern_proto, newer_surveys):
    original = Path(read_json(prior_survey / "input.json")["stockMission"])
    launch_file = checked / "launch.json"
    launch = read_json(launch_file)
    startup = read_json(checked / "ce-startup-verification.json")
    require(startup["launchSha256"] == sha(launch_file)
            and startup["nativeHiveInitFinished"] is True and startup["nativeGroupFailures"] == 0,
            "The previous native CE startup has no completed type-binding review")
    old_mission = checked / "runtime/mpmissions" / launch["mission"]
    target.mkdir()
    inventory = {}
    for filename in (*TYPE_FILES, *BASE_MISSION_EXTRA):
        source = original / filename
        checksum = sha(source)
        if filename in TYPE_FILES:
            require(checksum == launch["missionFilesSha256"][filename] == sha(old_mission / filename),
                    f"The effective previous type environment changed: {filename}")
        destination = target / filename
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        require(sha(destination) == checksum, f"Base CE copy changed: {filename}")
        inventory[filename] = checksum
    return inventory, check_type_vocabulary(target, eastern_proto, newer_surveys), sha(checked / "ce-startup-verification.json")


def check_type_vocabulary(mission, prototypes, surveyed):
    vocab = defaultdict(set)
    for name in ("cfglimitsdefinition.xml", "cfglimitsdefinitionuser.xml"):
        root = ET.parse(mission / name).getroot()
        for section in root:
            for row in section:
                if "name" in row.attrib:
                    vocab[row.tag].add(row.attrib["name"])
    used = {family: {node.attrib["name"] for key in surveyed for node in prototypes[key].iter(family)}
            for family in ("category", "tag", "usage", "value")}
    require(all(names <= vocab[family] for family, names in used.items()), "An added CE group uses an undefined base type category")
    types = ET.parse(mission / "db/types.xml").getroot()
    require(types.tag == "types" and len({row.attrib["name"] for row in types.findall("type")}) == len(types.findall("type")) > 0,
            "The native type database is missing or duplicate")
    return {family: sorted(names) for family, names in used.items()}


def append_xml(before, additions, out, tag):
    original, new = before.read_bytes(), additions.read_bytes()
    end = f"</{tag}>".encode()
    start = f"<{tag}>".encode()
    require(original.count(end) == new.count(end) == new.count(start) == 1, f"Unexpected {tag} XML boundary")
    header, trailer = original.split(end, 1)
    new_body = new.split(start, 1)[1].split(end, 1)[0].strip(b"\r\n")
    out.write_bytes(header + new_body + b"\n" + end + trailer)
    require(out.read_bytes() == header + new_body + b"\n" + end + trailer, "Loss of inherited XML bytes")


def merge(args):
    require_new(args.output)
    previous, old_classes = signed_world(args.prior_package, args.prior_build)
    latest, new_classes = signed_world(args.next_package, args.next_build)
    prior = args.prior_survey / "export"
    eastern = args.eastern_run / "ce-eastern-only"
    old_receipt, new_receipt = (path / "ce-plan.json" for path in (prior, eastern))
    base, east = map(read_json, (old_receipt, new_receipt))
    old_raw = args.prior_survey / "run/floor-results-proof.json"
    old_floor = read_json(old_raw)
    old_process_file = old_raw.parent / "result.json"
    old_process = read_json(old_process_file)
    new_audit_path = args.eastern_run / "native-eastern-loot-verification.json"
    audit = read_json(new_audit_path)
    batch, = base["nativeBatches"]
    gate_input = args.prior_survey / "input.json"
    gate_batch, = read_json(gate_input)["nativeBatches"]
    require(sha(old_receipt) == args.prior_export_sha256 and sha(gate_input) == base["inputSha256"]
            and batch["planSha256"] == old_floor["planSha256"] == sha(args.prior_survey / gate_batch["plan"])
            and batch["resultsSha256"] == old_floor["resultSha256"] == sha(args.prior_survey / gate_batch["results"])
            and old_floor["nativeProcessProofSha256"] == sha(old_process_file)
            and old_process["outcome"] == "probe_reported_done"
            and old_process["logSha256"]["engine.log"] == sha(old_raw.parent / "engine.log")
            and sha(new_receipt) == audit["easternOnlyCeExportSha256"]
            and audit["packageProofSha256"] == sha(args.next_package / "package-proof.json")
            and audit["compiledWrpSha256"] == latest["wrp_sha256"]
            and audit["nativeVerifiedBuildingsWithLoot"] == east["selectedSurveyedGroups"]
            and audit["nativeVerifiedPoints"] == east["selectedSurveyedSlots"], "Unbound prior or Eastern native floor evidence")
    verified_files(prior, base, previous)
    verified_files(eastern, east, latest)
    stock, old_survey, old_proto, old_ids = load_export(prior, base, old_classes)
    east_stock, new_survey, new_proto, new_ids = load_export(eastern, east, new_classes)
    require(not east_stock and set(new_survey).isdisjoint(old_proto) and set(old_ids).isdisjoint(new_ids),
            "The Eastern-only export overlaps existing stock buildings or native groups")

    before_groups = stock + list(old_survey.values())
    added_groups = list(new_survey.values())
    previous_wrp, current_wrp = (build / WORLD for build in (args.prior_build, args.next_build))
    was, old_ground = requested_records(previous_wrp, before_groups, old_classes)
    current, new_ground = requested_records(current_wrp, before_groups + added_groups, new_classes)
    require(old_ground == new_ground and all(current[group] == record for group, record in was.items()),
            "An old CE group changed terrain, object ID, model path or exact native transform")

    with TemporaryDirectory(prefix="berlin-ce-merge-", dir=args.output.parent) as temp:
        ready = Path(temp, "ready")
        ready.mkdir()
        class_checks = ready / "native-class-checks"
        class_checks.mkdir()
        models, changed = inherited_model_proof(args, previous, latest, old_classes, new_classes, old_survey, class_checks)
        types, used, type_startup = copy_type_base(args.prior_survey, args.prior_ce_engine, ready / "base-mission", new_proto, new_survey)
        append_xml(prior / MAP, eastern / MAP, ready / MAP, "map")
        append_xml(prior / PROTO, eastern / PROTO, ready / PROTO, "prototype")
        (ready / IDS).write_bytes((prior / IDS).read_bytes() + (eastern / IDS).read_bytes())
        require(len(ET.parse(ready / MAP).getroot()) == len(current)
                and len(ET.parse(ready / PROTO).getroot().findall("group")) == len(old_proto) + len(new_proto)
                and (ready / IDS).read_text(encoding="utf-8").splitlines() == old_ids + new_ids,
                "The merged CE XML changed the selected group/point inventory")
        with (ready / "world-ce-records.jsonl").open("x", encoding="utf-8") as file:
            for group, (ident, path, digest) in current.items():
                alias = group.attrib["name"]
                row = {"className": alias, "wrpObjectId": ident, "model": path, "wrpRecordSha256": digest,
                       "pos": group.attrib["pos"], "source": "inherited" if group in was else "eastern_native"}
                if alias in models:
                    row.update(models[alias])
                file.write(json.dumps(row, sort_keys=True) + "\n")
        archived = latest["archives_sha256"]
        write_json(ready / "ce-plan.json", {
            "version": 1, "format": "berlin-descendant-merged-verified-city-ce-1", "releaseApproval": False,
            "terrainSha256": archived[TERRAIN], "verifiedNativeObjectCount": latest["nativeObjectCount"],
            "selectedGroups": len(current), "stockGeometryMatches": len(stock),
            "selectedSurveyedGroups": len(old_survey) + len(new_survey),
            "selectedSurveyedSlots": base["selectedSurveyedSlots"] + east["selectedSurveyedSlots"],
            "modelPboSha256": [digest for name, digest in archived.items() if name != TERRAIN],
            "nativeBatches": [{"sourceTerrainSha256": base["terrainSha256"], **row} for row in base["nativeBatches"]]
            + [{"sourceTerrainSha256": east["terrainSha256"], **row} for row in east["nativeBatches"]],
            "files": {name: sha(ready / name) for name in (MAP, PROTO, IDS)},
        })
        write_json(ready / "proof.json", {
            "format": "berlin-descendant-native-ce-evidence-merge-1", "releaseApproval": False,
            "finalCompiledWrpSha256": latest["wrp_sha256"], "finalEditableWrpSha256": latest["editableWrpSha256"],
            "previousPackageProofSha256": sha(args.prior_package / "package-proof.json"),
            "nextPackageProofSha256": sha(args.next_package / "package-proof.json"),
            "previousCePlanSha256": sha(old_receipt), "newEasternCePlanSha256": sha(new_receipt),
            "previousNativeFloorProofSha256": sha(old_raw), "newEasternNativeFloorProofSha256": sha(new_audit_path),
            "previousTerrainAndMaterialBytesIdenticalSha256": old_ground,
            "inheritedStockGroupsExact": len(stock), "inheritedSurveyedGroupsExact": len(old_survey),
            "inheritedSurveyedModelPayloadsExact": len(models), "inheritedAcceptedClassesInChangedArchivesVerified": changed,
            "newEasternSurveyedGroups": len(new_survey), "inheritedCeGroupXmlPreserved": True,
            "oldCeTypeFilesSha256": types, "newEasternCeUsesKnownTypeVocabulary": used,
            "oldCeTypeEnvironmentNativeStartupProofSha256": type_startup,
            "mergedCePlanSha256": sha(ready / "ce-plan.json"), "worldCeRecordsSha256": sha(ready / "world-ce-records.jsonl"),
            "nativeCeStartupOnThisExportVerified": False, "nativeItemSpawningOrPickupVerified": False,
        })
        require_new(args.output)
        ready.rename(args.output)
    print(f"Preserved {len(stock):,} stock and {len(old_survey):,} surveyed groups. Added {len(new_survey):,} Eastern groups.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for item in ("prior-package", "prior-build", "prior-survey", "prior-ce-engine", "next-package", "next-build",
                 "eastern-run", "dayzmake", "output"):
        parser.add_argument("--" + item, type=lambda path: Path(path).resolve(), required=True)
    parser.add_argument("--prior-export-sha256", required=True)
    try:
        merge(parser.parse_args())
    except (BuildError, KeyError, TypeError, OSError, ValueError, ET.ParseError) as error:
        parser.exit(2, f"Verified Berlin CE merge: {error}\n")


if __name__ == "__main__":
    main()
