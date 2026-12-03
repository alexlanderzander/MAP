#!/usr/bin/env python3
"""Verify an isolated Berlin route-test RPT against its observed runtime loadout."""

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sys


PLAN_FORMAT = "riffy-berlin-signed-city-native-route-probe-1"
RECEIPT_FORMAT = "riffy-berlin-signed-nav-route-launch-1"
REPORT_FORMAT = "riffy-berlin-signed-nav-route-runtime-review-1"
TAG = "[Berlin Signed Nav]"
WORLD = "berlinfull"
WORLD_SIZE = 49152
NAVMESH_VERSION = 9
MAX_INPUT_BYTES = 16 * 1024 * 1024
SURVIVORS_MOD = "@riffysurvivors"
SURVIVORS_ARCHIVE = "riffy_survivors.pbo"
ROUTES = ("ingress", "egress", "inside-floor")
SHA = re.compile(r"[0-9a-f]{64}")
IDENT = r"[A-Za-z0-9_-]+"
NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
VECTOR = rf"<\s*{NUMBER}\s*,\s*{NUMBER}\s*,\s*{NUMBER}\s*>"
TIMESTAMP = r"\s*\d{1,2}:\d{2}:\d{2}(?:\.\d+)?\s+"
SCRIPT_LINE = re.compile(TIMESTAMP + r"SCRIPT\s+:\s+\[Berlin Signed Nav\] (?P<entry>.+)")
ENGINE_LOAD = re.compile(TIMESTAMP + r"ENGINE\s+:\s+PBO Load '([^']+)'\s*")
HEADER = re.compile(rf"batch=({IDENT}) cases=(\d+) base_terrain_pbo=([a-f0-9]{{64}}) wrp=([a-f0-9]{{64}})")
RESULT = re.compile(rf"id=({IDENT}) route=({'|'.join(ROUTES)}) result=([A-Z_]+)(?: (.+))?")
PASS = re.compile(rf"points=(\d+) from=({VECTOR}) to=({VECTOR})")
REQUEST = re.compile(rf"from=({VECTOR}) to=({VECTOR})")
INCOMPLETE = re.compile(rf"reached=(0|1|false|true) portal=(0|1|false|true) endpoint=({VECTOR})", re.I)
NAV_FAILURE = re.compile(
    r"unable to load navmesh|failed to (?:open|load) (?:the )?navmesh|"
    r"can't load navmesh|no entry .*CfgWorlds[/\\].*navmeshName", re.I,
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def file_bytes(path):
    require(path.is_file() and path.stat().st_size <= MAX_INPUT_BYTES, f"Missing or oversized input: {path.name}")
    return path.read_bytes()


def digest(blob):
    return sha256(blob).hexdigest()


def decode_json(blob):
    def unique(pairs):
        record = {}
        for key, value in pairs:
            require(key not in record, f"Duplicate JSON key: {key}")
            record[key] = value
        return record
    result = json.loads(blob, object_pairs_hook=unique)
    require(isinstance(result, dict), "Expected a JSON object")
    return result


def checked_hash(value, name):
    require(isinstance(value, str) and SHA.fullmatch(value), f"Invalid {name} SHA-256")
    return value


def vector(value):
    require(isinstance(value, (tuple, list)) and len(value) == 3
            and all(type(n) in (float, int) and math.isfinite(n) for n in value), "Invalid finite XYZ vector")
    return tuple(value)


def logged_vector(value):
    return vector([float(n) for n in value[1:-1].split(",")])


def xz_distance(a, b):
    return math.hypot(a[0] - b[0], a[2] - b[2])


def within(a, b, horizontal, vertical):
    return xz_distance(a, b) <= horizontal and abs(a[1] - b[1]) <= vertical


def planned_route(case, route):
    outside, inside, floor = (vector(case[name]) for name in
                              ("exteriorApproachDayzXYZ", "nearFloorDayzXYZ", "referenceFloorDayzXYZ"))
    if route == "ingress":
        return outside, inside, False
    if route == "egress":
        return inside, outside, False
    return inside, floor, within(inside, floor, .55, .35)


def load_plan(plan, batch):
    require(plan["format"] == PLAN_FORMAT and plan["engineRun"] is False
            and plan["navigationCaptureRun"] is False and plan["releaseApproval"] is False,
            "Expected a prepared signed navigation route plan")
    require(re.fullmatch(r"navroute(?:\d{2,}|all)", batch), "Invalid route batch name")
    groups = {row["group"]: row for row in plan["captureGroups"]}
    cases = {row["id"]: row for row in plan["cases"]}
    indices = [ident for group in groups.values() for ident in group["ids"]]
    require(len(groups) == len(plan["captureGroups"]) == plan["rangeCount"]
            and len(cases) == len(plan["cases"]) == plan["testedRouteGeometryCount"]
            and set(indices) == cases.keys() and len(indices) == len(cases)
            and all(re.fullmatch(IDENT, ident) for ident in indices)
            and all(re.fullmatch(r"navroute\d{2,}", name) and group["ids"] for name, group in groups.items()),
            "Missing, duplicated or unknown navigation batch assignments")
    require(plan["limits"]["snapHorizontalM"] == .5 and plan["limits"]["snapVerticalM"] == .35
            and plan["limits"]["targetHorizontalM"] == .5 and plan["limits"]["targetVerticalM"] == .35
            and plan["limits"]["portalVerticalM"] == .35 and plan["limits"]["requiredWaypointCount"] == 2,
            "Navigation result tolerances differ from the bound probe")
    if batch == "navrouteall":
        combined = plan.get("combinedProbe", {})
        require(combined.get("group") == batch and combined.get("groupOrder") == list(groups),
                "Missing combined probe or changed original route group order")
        checked_hash(combined["sourcePlanSha256"], "combined source plan")
        group = {"group": batch, "initSha256": checked_hash(combined["initSha256"], "combined mission"),
                 "ids": indices, "groups": list(groups.values())}
    else:
        require(batch in groups, "Unknown navigation batch")
        group = groups[batch]
    return group, [cases[ident] for ident in group["ids"]]


def normalized_path(value):
    require(isinstance(value, str), "Invalid engine path")
    value = value.replace("\\", "/").rstrip("/").casefold()
    require(value and not {"", ".", ".."} & set(value.lstrip("/").split("/")), "Ambiguous engine path")
    return value


def bind_launch(plan, group, receipt, plan_blob, mission, rpt, mesh_info, fixture, console):
    kind = "synthetic_fixture" if fixture else "engine_rpt_and_console" if console is not None else "engine_rpt"
    require(receipt["format"] == RECEIPT_FORMAT and receipt["evidenceKind"] == kind,
            "A launch receipt must state the requested evidence kind")
    require(receipt["routePlanSha256"] == digest(plan_blob)
            and receipt["batch"] == group["group"]
            and receipt["missionTemplate"] == group["group"] + ".berlinfull"
            and receipt["missionInitSha256"] == group["initSha256"] == digest(mission)
            and receipt["navmeshInfoSha256"] == digest(mesh_info)
            and receipt["rptSha256"] == digest(rpt),
            "Launch receipt, planned batch, mission, mesh inspection or RPT digest differs")
    require((console is None and "engineConsoleSha256" not in receipt)
            or (console is not None and receipt.get("engineConsoleSha256") == digest(console)),
            "Console transcript differs from the launch receipt")
    require(receipt["world"] == WORLD and receipt["worldSizeM"] == WORLD_SIZE
            and receipt["baseTerrainPboSha256"] == plan["terrainPboSha256"]
            and receipt["loadedWrpSha256"] == plan["compiledWrpSha256"]
            and plan["signedArchiveDigests"]["berlinfull.pbo"] == plan["terrainPboSha256"],
            "Launch world, base terrain or compiled WRP differs from the signed plan")
    expected_models = {key: value for key, value in plan["signedArchiveDigests"].items() if key != "berlinfull.pbo"}
    require(expected_models and receipt["loadedModelArchivesSha256"] == expected_models, "Observed model archive inventory differs")
    for name, value in expected_models.items():
        require(re.fullmatch(r"[a-z0-9_-]+\.pbo", name), "Invalid signed archive name")
        checked_hash(value, name)
    for field in ("baseTerrainPboSha256", "loadedTerrainPboSha256", "loadedWrpSha256", "loadedNavmeshSha256", "dayzServerSha256"):
        checked_hash(receipt[field], field)
    require(plan["nativeMeshAlreadyInTerrainInventory"]
            or receipt["loadedTerrainPboSha256"] != receipt["baseTerrainPboSha256"],
            "The original terrain without a native navmesh cannot be the mesh-bearing launch archive")
    require(isinstance(receipt["dayzVersion"], str) and re.fullmatch(r"\d+(?:\.\d+){2,4}", receipt["dayzVersion"]),
            "Expected the DayZ executable version in the RPT banner")
    addon = normalized_path(receipt["addonRoot"])
    require(re.fullmatch(r"(?:[a-z]:)?/.+/@[a-z0-9_-]+", addon), "Expected the isolated addon root observed by the engine")
    archives = dict.fromkeys((*expected_models, "berlinfull.pbo"), addon + "/addons")
    addons = [addon]
    if "survivorsArchiveSha256" in receipt:
        checked_hash(receipt["survivorsArchiveSha256"], "survivorsArchiveSha256")
        require(addon.rsplit("/", 1)[-1] == "@berlinfull" and SURVIVORS_ARCHIVE not in archives,
                "The Riffy Survivors companion needs its own sibling of the Berlin addon")
        companion = addon.rsplit("/", 1)[0] + "/" + SURVIVORS_MOD
        addons.append(companion)
        archives[SURVIVORS_ARCHIVE] = companion + "/addons"
    return addons, archives


def check_mesh(plan, group, cases, metadata):
    width = plan["grid"]["tileWidthM"]
    length = plan["grid"]["tileLengthM"]
    columns = plan["grid"]["columns"]
    rows = plan["grid"]["rows"]
    require((width, length, columns, rows) == (50, 50, 983, 983)
            and (metadata["tileWidth"], metadata["tileHeight"], metadata["tilesX"], metadata["tilesZ"])
            == (width, length, columns, rows), "The inspected mesh is not the expected native Berlin grid")
    tiles = metadata["tiles"]
    require(type(metadata["version"]) is int and metadata["version"] == NAVMESH_VERSION
            and type(metadata["tileCount"]) is int and metadata["tileCount"] == len(tiles) and len(tiles) > 0,
            "Missing mesh version or tile metadata")
    full, usable = set(), set()
    for tile in tiles:
        x, z, polys = tile["x"], tile["z"], tile["polys"]
        require(type(x) is int and type(z) is int and 0 <= x < columns and 0 <= z < rows
                and (x, z) not in full and type(polys) is int and polys >= 0, "Invalid or duplicated mesh tile")
        full.add((x, z))
        if polys:
            usable.add((x, z))
    portals, coverage = set(), set()
    by_id = {case["id"]: case for case in cases}
    for section in group.get("groups", [group]):
        endpoints = set()
        for ident in section["ids"]:
            case = by_id[ident]
            sampled = {(math.floor(x / width), math.floor(z / length))
                       for route in ROUTES for x, _, z in planned_route(case, route)[:2]}
            x, _, z = vector(case["doorThresholdDayzXYZ"])
            sampled.add((math.floor(x / width), math.floor(z / length)))
            require(sampled == {tuple(position) for position in case["pointTilesXZ"]}, "Planned endpoint tiles disagree")
            endpoints.update(sampled)
        rectangle = {tuple(position) for position in section["coordinates"]}
        x0, z0, x1, z1 = section["inclusiveRangeX0Z0X1Z1"]
        require(0 <= x0 <= x1 < columns and 0 <= z0 <= z1 < rows
                and ((x1 - x0 + 1) * (z1 - z0 + 1)) <= plan["limits"]["maxTilesPerCapture"]
                and len(rectangle) == len(section["coordinates"]) == section["captureTiles"]
                and rectangle == {(x, z) for x in range(x0, x1 + 1) for z in range(z0, z1 + 1)}
                and all((x+i, z+j) in rectangle for x, z in endpoints for i in (-1, 0, 1) for j in (-1, 0, 1)),
                "Planned capture rectangle or route endpoint guard tiles differ")
        portals.update(endpoints)
        coverage.update(rectangle)
    require(portals <= usable, f"Native mesh is missing passable route endpoint tiles: {sorted(portals - usable)}")
    return {"version": metadata["version"], "inspectedTileCount": len(full), "requiredRouteTiles": sorted(portals),
            "plannedTilesWithoutWalkablePolygons": sorted(coverage - usable)}, usable


def read_result(entry, case, usable_tiles):
    result = RESULT.fullmatch(entry)
    require(result is not None, "Unrecognized signed route record")
    ident, route, status, data = result.groups()
    start, target, same_floor = planned_route(case, route)
    row = {"id": ident, "route": route, "result": status}
    if status == "SAME_SOURCE_FLOOR":
        require(route == "inside-floor" and same_floor and data is None, "Incorrect skipped interior floor route")
        return row
    require(not same_floor, "A shared floor point must be recorded as SAME_SOURCE_FLOOR")
    if status == "PASS":
        payload = PASS.fullmatch(data or "")
        require(payload is not None and 2 <= int(payload[1]) <= 100_000, "Malformed PASS or insufficient waypoint count")
        observed_start, observed_target = logged_vector(payload[2]), logged_vector(payload[3])
        require(within(observed_start, start, .5, .35) and within(observed_target, target, .5, .35),
                "PASS snapped an endpoint outside the intended horizontal or vertical tolerance")
        require(math.dist(observed_start, observed_target) >= .01
                and all((math.floor(x / 50), math.floor(z / 50)) in usable_tiles
                        for x, _, z in (observed_start, observed_target)),
                "PASS has coincident endpoints or snapped outside the inspected mesh")
        row.update(waypoints=int(payload[1]), sampledStart=observed_start, sampledTarget=observed_target)
    elif status in {"NO_MATCHING_POLYGON", "NO_COMPLETE_PATH"}:
        payload = REQUEST.fullmatch(data or "")
        require(payload is not None and within(logged_vector(payload[1]), start, .5, .35)
                and within(logged_vector(payload[2]), target, .5, .35), "Failure endpoints belong to a different case")
    elif status == "INCOMPLETE":
        payload = INCOMPLETE.fullmatch(data or "")
        require(payload is not None and one_false(payload[1], payload[2]), "INCOMPLETE requires a failed passage or endpoint")
        row.update(endpoint=logged_vector(payload[3]),
                   reached=not one_false(payload[1]), portal=not one_false(payload[2]))
    else:
        raise ValueError(f"Unknown signed route outcome: {status}")
    return row


def one_false(*args):
    return any(value.casefold() in {"0", "false"} for value in args)


def probe_entries(lines):
    for line in lines:
        if TAG in line:
            script = SCRIPT_LINE.fullmatch(line)
            require(script is not None, "Malformed probe line")
            yield script["entry"]


def check_rpt(plan, group, cases, receipt, rpt, addons, archives, usable_tiles, console):
    log = rpt.decode("utf-8-sig", errors="replace")
    require(not NAV_FAILURE.search(log), "RPT shows native navmesh startup failure")
    lines = log.splitlines()
    versions = re.findall(r"^Version (\d+(?:\.\d+){2,4})\s*$", log, re.M)
    require(versions == [receipt["dayzVersion"]], "Missing, duplicated or wrong DayZ executable version in RPT")
    commands = [line for line in lines if line.startswith("== ") and re.search(r"\s-mod=", line, re.I)]
    require(len(commands) == 1 and "dayzserver" in commands[0].casefold()
            and "-startnavmeshdataserver" not in commands[0].casefold()
            and "-servermod=" not in commands[0].casefold(), "RPT is not from one isolated DayZ route-test launch")
    mods = re.findall(r'\s-mod=(?:"([^"]+)"|([^\s"]+))(?=\s|$)', commands[0], re.I)
    require(len(mods) == 1, "Missing or repeated isolated addon argument in the route-test launch")
    loaded_mods = [normalized_path(part) for part in (mods[0][0] or mods[0][1]).split(";")]
    require(len(loaded_mods) == len(addons) and
            all(actual in (addon, addon.rsplit("/", 1)[-1]) for actual, addon in zip(loaded_mods, addons)),
            "RPT launch does not use exactly the intended signed addons in order")
    addon_dirs = set(archives.values())
    loaded = set()
    probe_started = False
    for line in lines:
        if TAG in line:
            probe_started = True
        pbo = ENGINE_LOAD.fullmatch(line)
        if pbo:
            path = normalized_path(pbo[1])
            parent, _, name = path.rpartition("/")
            archive = name if name.endswith(".pbo") else name + ".pbo"
            if (parent in addon_dirs or archive in archives or archive == SURVIVORS_ARCHIVE
                    or (len(addons) > 1 and re.search(r"(?:^|/)@[^/]+/addons(?:/|$)", parent))):
                require(not probe_started and parent == archives.get(archive) and archive not in loaded,
                        "Unexpected, duplicated or wrong-root signed PBO load in the RPT")
                loaded.add(archive)
    require(loaded == archives.keys(), "Incomplete signed archive evidence in the RPT")

    if console is None:
        entries = list(probe_entries(lines))
    else:
        transcript = console.decode("utf-8-sig", errors="replace")
        require(not NAV_FAILURE.search(transcript), "Console shows native navmesh startup failure")
        entries = list(probe_entries(transcript.splitlines()))
        complete_rpt = log.endswith(("\n", "\r"))
        prefix = list(probe_entries(lines if complete_rpt else lines[:-1]))
        require(prefix and prefix == entries[:len(prefix)], "RPT probe records disagree with the engine console")
        if not complete_rpt and TAG in lines[-1]:
            tail = lines[-1].split(TAG, 1)[1].lstrip()
            require(len(prefix) < len(entries) and entries[len(prefix)].startswith(tail),
                    "The buffered RPT tail disagrees with the engine console")

    expected = [(case, route) for case in cases for route in ROUTES]
    outcome = []
    started = done = False
    for entry in entries:
        require(not done, "Probe records after PROBE_DONE")
        header = HEADER.fullmatch(entry)
        if header:
            require(not started
                    and header.groups() == (group["group"], str(len(cases)), plan["terrainPboSha256"], plan["compiledWrpSha256"]),
                    "Probe header has wrong batch, case count, terrain, WRP or incomplete addon load")
            started = True
            continue
        require(started, "Probe output before the authenticated startup header")
        if entry == "result=PROBE_DONE":
            require(len(outcome) == len(expected), "Probe ended with missing results")
            done = True
            continue
        require(len(outcome) < len(expected), "Probe emitted more results than planned")
        case, direction = expected[len(outcome)]
        row = read_result(entry, case, usable_tiles)
        require((row["id"], row["route"]) == (case["id"], direction),
                "Unexpected, duplicated or missing case/direction in RPT order")
        outcome.append(row)
    require(started and done and loaded == archives.keys() and len(outcome) == len(expected),
            "Incomplete navigation run or addon evidence")
    return outcome


def review(plan_blob, batch, mission, receipt_blob, rpt, mesh_blob, fixture=False, console=None):
    plan = decode_json(plan_blob)
    receipt = decode_json(receipt_blob)
    group, cases = load_plan(plan, batch)
    addons, archives = bind_launch(plan, group, receipt, plan_blob, mission, rpt, mesh_blob, fixture, console)
    mesh, usable = check_mesh(plan, group, cases, decode_json(mesh_blob))
    results = check_rpt(plan, group, cases, receipt, rpt, addons, archives, usable, console)
    failures = [r for r in results if r["result"] not in {"PASS", "SAME_SOURCE_FLOOR"}]
    return {
        "format": REPORT_FORMAT,
        "evidenceKind": receipt["evidenceKind"],
        "engineGameplayObserved": not fixture,
        "allPlannedRoutesPassed": not failures,
        "engineNavigationBatchAccepted": not fixture and not failures,
        "scope": "one isolated mission batch on the attributed signed terrain and mesh",
        "batch": batch,
        "routePlanSha256": receipt["routePlanSha256"],
        "launchReceiptSha256": digest(receipt_blob),
        "missionInitSha256": receipt["missionInitSha256"],
        "rptSha256": receipt["rptSha256"],
        **({"engineConsoleSha256": receipt["engineConsoleSha256"]} if console is not None else {}),
        "loadedTerrainPboSha256": receipt["loadedTerrainPboSha256"],
        "loadedWrpSha256": receipt["loadedWrpSha256"],
        "loadedNavmeshSha256": receipt["loadedNavmeshSha256"],
        "navmeshInfoSha256": receipt["navmeshInfoSha256"],
        "loadedModelArchivesSha256": receipt["loadedModelArchivesSha256"],
        **({"survivorsArchiveSha256": receipt["survivorsArchiveSha256"]}
           if "survivorsArchiveSha256" in receipt else {}),
        "dayzServerSha256": receipt["dayzServerSha256"],
        "dayzVersion": receipt["dayzVersion"],
        "confirmedArchiveLoadCount": len(archives),
        "plannedRouteGroupCount": len(group.get("groups", [group])),
        "casesReported": len(cases),
        "truePathPasses": sum(row["result"] == "PASS" for row in results),
        "sameSourceFloorSkips": sum(row["result"] == "SAME_SOURCE_FLOOR" for row in results),
        "failedRoutes": len(failures),
        "mesh": mesh,
        "routes": results,
        "releaseApproval": False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("plan", "mission", "launch-receipt", "rpt", "mesh-info", "output"):
        parser.add_argument("--" + field, type=Path, required=True)
    parser.add_argument("--batch", required=True)
    parser.add_argument("--engine-console", type=Path, help="Use a sealed engine console to finish a buffered RPT")
    parser.add_argument("--synthetic-fixture", action="store_true", help="Exercise result parsing without accepting engine evidence")
    opts = parser.parse_args(argv)
    try:
        result = review(file_bytes(opts.plan), opts.batch, file_bytes(opts.mission),
                        file_bytes(opts.launch_receipt), file_bytes(opts.rpt),
                        file_bytes(opts.mesh_info), opts.synthetic_fixture,
                        file_bytes(opts.engine_console) if opts.engine_console else None)
        with opts.output.open("x", encoding="utf-8") as file:
            json.dump(result, file, indent=2, allow_nan=False, sort_keys=True)
            file.write("\n")
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Berlin signed navigation RPT rejected: {error}", file=sys.stderr)
        return 2
    return 0 if result["allPlannedRoutesPassed"] else 1


if __name__ == "__main__":
    sys.exit(main())
