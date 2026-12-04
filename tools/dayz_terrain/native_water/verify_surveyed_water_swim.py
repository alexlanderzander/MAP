#!/usr/bin/env python3
"""Verify sealed native DayZ evidence for the exact reviewed Berlin swim plan."""

import argparse
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import re
import sys


CASES = ("koepenick_dahme", "koepenick_spree", "koepenick_mueggelspree")
TERRAIN = "berlinfull.pbo"
WORLD = "berlinfull"
MISSION = "compoundSwim.berlinfull"
WORLD_SIZE = 49152
MAX_INIT_BYTES = 64 * 1024
MISSION_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\.berlinfull")
REACH_NAME = re.compile(r"[a-z0-9_]+")
REVIEWED = "reviewed_geometric_swim_route"
HELD = "needs_reviewed_dry_bank_to_swim_route"
NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
VECTOR = rf"[<\[(]?\s*({NUMBER})[, ]+\s*({NUMBER})[, ]+\s*({NUMBER})\s*[>\])]?"
START = re.compile(rf"start={VECTOR}\s+target={VECTOR}")
SWIM = re.compile(rf"native_swim_entered={VECTOR}")
FINISH = re.compile(rf"status=(spawn_failed|incomplete|returned_to_bank)\s+"
                    rf"waded=(0|1|false|true)\s+swam=(0|1|false|true)\s+"
                    rf"swimMetres=({NUMBER})\s+final={VECTOR}")
MARKER = re.compile(r"\bSCRIPT\s*:\s*\[Berlin (Surveyed Swim|Swim Actor)\] (.*)$")
ROUTE_SAMPLE = re.compile(rf"\[Berlin Swim Route\] id=([a-z0-9_]+) position={VECTOR}\s+"
                          rf"swimming=(0|1|false|true)\s+pond=(0|1|false|true)\s+depth=({NUMBER})$")
ROUTE_TARGET = re.compile(rf"\[Berlin Swim Route\] id=([a-z0-9_]+) targetReached={VECTOR}$")
PBO_LOAD = re.compile(r"\bENGINE\s*:\s*PBO Load '([^']+)'\s*$", re.IGNORECASE)
PBO_LOADED = re.compile(r"\bENGINE\s*:\s*Loaded\s*$", re.IGNORECASE)
MISSION_MOUNT = re.compile(r"\bENGINE\s*:\s*FileSystem: Adding relative directory '([^']+)' to filesystem under name mission\s*$")
SHA256 = re.compile(r"[a-f0-9]{64}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def bounded_read(path, limit):
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(len(data) <= limit, f"Input exceeds {limit} bytes: {path}")
    return data


def read_document(path):
    def unique_fields(pairs):
        fields = {}
        for key, value in pairs:
            require(key not in fields, f"Duplicate field in sealed JSON: {key}")
            fields[key] = value
        return fields

    data = bounded_read(path, 2 * 1024 * 1024)
    fields = json.loads(data, object_pairs_hook=unique_fields)
    require(isinstance(fields, dict), f"Expected a sealed JSON object: {path}")
    return fields, hashlib.sha256(data).hexdigest()


def valid_sha(value):
    return isinstance(value, str) and SHA256.fullmatch(value) is not None


def reviewed_routes(plan, mission):
    require(isinstance(mission, str) and MISSION_NAME.fullmatch(mission), "Invalid Berlin swim mission name")
    require(plan.get("format") == "berlin-surveyed-water-swim-plan-1" and isinstance(plan.get("cases"), list),
            "Expected a reviewed Berlin swim plan")
    reviewed = []
    seen = set()
    for row in plan["cases"]:
        require(isinstance(row, dict) and isinstance(row.get("reach"), str) and REACH_NAME.fullmatch(row["reach"])
                and row["reach"] not in seen and row.get("status") in (REVIEWED, HELD),
                "Invalid or repeated Berlin swim route")
        seen.add(row["reach"])
        if row["status"] == HELD:
            continue
        for field in ("bankDayzXYZ", "targetDayzXYZ"):
            point = row.get(field)
            require(isinstance(point, (list, tuple)) and len(point) == 3
                    and all(type(value) in (float, int) and abs(value) <= sys.float_info.max for value in point)
                    and all(0 <= point[axis] < WORLD_SIZE for axis in (0, 2)),
                    f"Invalid {field} for the reviewed swim route {row['reach']}")
        require(horizontal_distance(row["bankDayzXYZ"], row["targetDayzXYZ"]) > 0,
                f"Coincident swim endpoints for {row['reach']}")
        reviewed.append(row)
    require(reviewed, "Expected at least one reviewed Berlin swim route")
    if mission.casefold() == MISSION.casefold():
        require(mission == MISSION and len(seen) == len(CASES) and tuple(row["reach"] for row in reviewed) == CASES,
                "The reserved compound swim mission requires exactly the three ordered Köpenick routes")
    return reviewed


def retained_window_binding(package, package_hash, plan, world, world_hash):
    models = world["modelAssetsSha256"]
    objects = world["retainedWaterObjects"]
    route = world["swimRoute"]
    deep_start = route.get("deepStartOffsetM")
    require(world["format"] == "berlin-retained-surveyed-water-window-1"
            and world["world"] == WORLD
            and plan["waterWorldProofSha256"] == world_hash
            and valid_sha(package["editableWrpSha256"])
            and plan["editableWrpSha256"] == world["editableWrpSha256"] == package["editableWrpSha256"]
            and world["compiledWrpSha256"] == package["wrp_sha256"]
            and world["terrainArchiveSha256"] == package["archives_sha256"][TERRAIN]
            and world["parentSignedPackageProofSha256"] == package_hash
            and world["releaseApproval"] is package["releaseApproval"] is False
            and models and models.keys() == objects.keys()
            and all(name.endswith(".p3d") and valid_sha(digest) and objects[name]["modelSha256"] == digest
                    for name, digest in models.items())
            and plan["retainedReviewedWaterModels"] == sorted(models)
            and plan["cases"] == [route]
            and type(deep_start) in (float, int)
            and 0 < deep_start < horizontal_distance(route["bankDayzXYZ"], route["targetDayzXYZ"]) - 3.5,
            "The retained water window must match the exact signed package, editable terrain and swim plan")
    return {"reviewedTargetSwim": True, "editableSwimWorldSha256": world["editableWrpSha256"],
            "retainedWaterWindowProofSha256": world_hash}


def read_bindings(args):
    package, package_hash = read_document(args.package_proof)
    probe, probe_hash = read_document(args.probe)
    routes, route_hash = read_document(args.routes)
    launch, launch_hash = read_document(args.launch)
    result, _ = read_document(args.result)
    init_hash = hashlib.sha256(bounded_read(args.init, MAX_INIT_BYTES)).hexdigest()
    mission = probe.get("mission")
    reviewed = reviewed_routes(routes, mission)
    archives = package["archives_sha256"]
    require(isinstance(archives, dict) and TERRAIN in archives and
            all(re.fullmatch(r"[a-z0-9_]+\.pbo", name) and valid_sha(digest)
                for name, digest in archives.items()), "Invalid package archive inventory")
    require(valid_sha(package["wrp_sha256"]), "Invalid package WRP hash")
    expected = {
        "mission": mission,
        "compiledWrpSha256": package["wrp_sha256"],
        "terrainArchiveSha256": archives[TERRAIN],
        "modelArchivesSha256": {name: digest for name, digest in archives.items() if name != TERRAIN},
        "initSha256": init_hash,
        "routePlanSha256": route_hash,
        "packageProofSha256": package_hash,
        "stagedRoutes": len(reviewed),
    }
    if "nativeReviewedWaterModels" in routes:
        require("retainedReviewedWaterModels" not in routes, "A swim plan cannot mix water proof modes")
        require(valid_sha(routes.get("waterWorldProofSha256")) and valid_sha(routes.get("editableWrpSha256"))
                and routes["editableWrpSha256"] == package["editableWrpSha256"]
                and routes["nativeReviewedWaterModels"] == sorted(package["surveyedWaterModelsSha256"]),
                "The extended swim plan does not match the signed water geometry and exact Berlin edition")
        expected["extendedSwimTargets"] = True
        expected["editableSwimWorldSha256"] = package["editableWrpSha256"]
    elif "retainedReviewedWaterModels" in routes:
        world_path = getattr(args, "retained_world_proof", None)
        require(world_path is not None, "A retained swim plan requires the local water window proof")
        world, world_hash = read_document(world_path)
        expected.update(retained_window_binding(package, package_hash, routes, world, world_hash))
    elif mission != MISSION:
        require(valid_sha(routes.get("editableWrpSha256")) and valid_sha(routes.get("waterWorldProofSha256"))
                and routes["waterWorldProofSha256"] == package.get("waterWorldProofSha256"),
                "The scoped swim plan does not match the signed water world proof")
    if mission != MISSION or "reviewedRouteIds" in probe:
        expected["reviewedRouteIds"] = [row["reach"] for row in reviewed]
    if "combinedPlacementProofSha256" in package:
        require(valid_sha(package["combinedPlacementProofSha256"]) and valid_sha(package["editableWrpSha256"]),
                "Invalid combined city and Wannsee placement proof")
        expected["combinedPlacementProofSha256"] = package["combinedPlacementProofSha256"]
        expected["editableCombinedWrpSha256"] = package["editableWrpSha256"]
    require(probe.get("format") == "berlin-surveyed-water-swim-probe-1" and
            probe.get("nativeGameRun") is False and all(probe.get(k) == v for k, v in expected.items()),
            "Staged probe does not match package, WRP, mission init or route-plan inputs")
    runtime = {**expected, "format": "berlin-surveyed-water-swim-runtime-1",
               "evidenceKind": "native_engine", "swimProbeInputProofSha256": probe_hash,
               "world": WORLD, "cases": len(reviewed)}
    require(all(launch.get(k) == v for k, v in runtime.items()) and
            launch.get("networkIsolated") is True and valid_sha(launch.get("dayzServerSha256")),
            "Native isolated launch does not match the staged probe")
    require(isinstance(launch.get("addonRoot"), str) and launch["addonRoot"].startswith("/") and
            PurePosixPath(launch["addonRoot"]).name.lower() == "@berlinfull",
            "Launch does not name the mounted Berlin addon root")
    require(result.get("format") == "berlin-surveyed-water-swim-process-result-1" and
            result.get("launchSha256") == launch_hash and
            type(result.get("engineProcessExitCode")) is int,
            "Runtime result is not sealed to the exact launch and process exit")
    return launch, result, archives, reviewed


def read_logs(result_path, result):
    sealed = result["logSha256"]
    require(isinstance(sealed, dict) and "engine.log" in sealed and len(sealed) <= 16,
            "Missing or invalid sealed engine log inventory")
    anchor = result_path.resolve().parent
    logs = {}
    for name, digest in sealed.items():
        relative = PurePosixPath(name)
        require(str(relative) == name and not relative.is_absolute() and ".." not in relative.parts,
                "Unsafe path in sealed engine log inventory")
        path = (anchor / relative).resolve()
        require(path.is_relative_to(anchor) and valid_sha(digest), "Invalid sealed engine log path or hash")
        data = bounded_read(path, 16 * 1024 * 1024)
        require(hashlib.sha256(data).hexdigest() == digest, f"Engine log hash mismatch: {name}")
        if name == "engine.log" or path.suffix.lower() == ".rpt" or path.name.startswith("script_"):
            logs[name] = data.decode("utf-8-sig", errors="replace").splitlines()
    return logs


def archive_loads(lines, addon_root, archives):
    prefix = addon_root.rstrip("/").lower() + "/addons/"
    loaded = set()
    pending = None
    for line in lines:
        record = PBO_LOAD.search(line)
        if record:
            require(pending is None, f"Archive lacks native Loaded record before next open: {pending}")
            path = record[1].replace("\\", "/").lower()
            if path.startswith(prefix):
                archive = path[len(prefix):]
                if not archive.endswith(".pbo"):
                    archive += ".pbo"
                require(archive in archives and archive not in loaded,
                        f"Unexpected or duplicate archive opened: {archive}")
                pending = archive
        elif pending and PBO_LOADED.search(line):
            loaded.add(pending)
            pending = None
    require(pending is None, f"Archive lacks native Loaded record: {pending}")
    return sorted(loaded)


def markers(lines):
    return [record.groups() for line in lines if (record := MARKER.search(line))]


def xyz(groups):
    coordinates = tuple(map(float, groups))
    require(all(math.isfinite(value) for value in coordinates), "Non-finite actor coordinate")
    return coordinates


def horizontal_distance(one, two):
    return math.hypot(one[0] - two[0], one[2] - two[2])


def distance_from_route(point, bank, target):
    dx, dz = target[0] - bank[0], target[2] - bank[2]
    length = math.hypot(dx, dz)
    east, north = dx / length, dz / length
    offset_x, offset_z = point[0] - bank[0], point[2] - bank[2]
    along = min(length, max(0, offset_x * east + offset_z * north))
    return math.hypot(offset_x - east * along, offset_z - north * along)


def parse_trace(records, terrain_hash, routes):
    require(routes, "No reviewed Berlin swim routes to verify")
    scene = ("Surveyed Swim", f"world={WORLD} terrain_sha256={terrain_hash} cases={len(routes)}")
    require(records and records[0] == scene, "Missing or conflicting native Berlin scene marker")
    require(records[-1] == ("Surveyed Swim", "result=PROBE_DONE"), "Incomplete native probe log")
    cursor = 1
    cases = []
    for route in routes:
        case_id = route["reach"]
        prefix = f"id={case_id} "

        def actor_message(index):
            if index < len(records) - 1 and records[index][0] == "Swim Actor":
                message = records[index][1]
                if message.startswith(prefix):
                    return message[len(prefix):]
            return ""

        start = START.fullmatch(actor_message(cursor))
        entered = None
        if start:
            bank, target = xyz(start.groups()[:3]), xyz(start.groups()[3:])
            require(horizontal_distance(bank, route["bankDayzXYZ"]) <= 0.1 and
                    math.dist(target, route["targetDayzXYZ"]) <= 0.1,
                    f"Actor spawned outside its reviewed route: {case_id}")
            cursor += 1
            entry = SWIM.fullmatch(actor_message(cursor))
            if entry:
                entered = xyz(entry.groups())
                cursor += 1
        finish = FINISH.fullmatch(actor_message(cursor))
        require(finish is not None, f"Missing, duplicate or out-of-order actor evidence: {case_id}")
        status, waded, swam, metres = finish.groups()[:4]
        native_water = waded in ("1", "true")
        distance = float(metres)
        final = xyz(finish.groups()[4:])
        require(math.isfinite(distance) and distance >= 0 and
                (swam in ("1", "true")) == (entered is not None) and
                (entered is not None or distance == 0), f"Conflicting native swim state: {case_id}")
        require(bool(start) == (status != "spawn_failed") and
                (start or not native_water), f"Conflicting actor spawn state: {case_id}")
        bank_distance = horizontal_distance(final, route["bankDayzXYZ"]) if start else None
        returned = status == "returned_to_bank"
        if returned:
            # The mission checks 1.6 m before printing the rounded vector.
            require(entered is not None and distance >= 3 and bank_distance <= 1.65
                    and distance_from_route(entered, route["bankDayzXYZ"], route["targetDayzXYZ"]) <= 1.65,
                    f"False return-to-bank success: {case_id}")
        cases.append({"reach": case_id, "status": status, "nativeWaterFlagObserved": native_water,
                      "nativeSwimConfirmed": entered is not None, "swimDisplacementMetres": distance,
                      "distanceThresholdReached": distance >= 3, "dryBankReturnConfirmed": returned,
                      "bankReturnDistanceMetres": bank_distance, "firstSwimDayzXYZ": entered,
                      "finalDayzXYZ": final})
        cursor += 1
    require(cursor == len(records) - 1, "Additional scene or actor records after the reviewed cases")
    return cases


def deep_swim_evidence(console, routes, *, verify_seams):
    observed = {}
    targets = {}
    for line in console:
        if sample := ROUTE_SAMPLE.search(line):
            name, *position, swimming, pond, depth = sample.groups()
            observed.setdefault(name, []).append((xyz(position), swimming, pond, float(depth)))
        if target := ROUTE_TARGET.search(line):
            name, *position = target.groups()
            targets.setdefault(name, []).append(xyz(position))
    require(observed.keys() | targets.keys() <= {row["reach"] for row in routes},
            "Unexpected route in sealed swim samples")
    evidence = []
    for route in routes:
        name = route["reach"]
        bank, target = route["bankDayzXYZ"], route["targetDayzXYZ"]
        length = horizontal_distance(bank, target)
        dx, dz = (target[0]-bank[0])/length, (target[2]-bank[2])/length
        start = route.get("deepStartOffsetM")
        require(type(start) in (float, int) and 0 < start < length - 3.5,
                f"Invalid start of the deep swimming section: {name}")
        samples = []
        for point, swimming, pond, depth in observed.get(name, []):
            along = (point[0]-bank[0])*dx + (point[2]-bank[2])*dz
            if along < start:
                continue
            samples.append((along, swimming in ("1", "true")
                            and (not verify_seams or (pond in ("1", "true") and depth >= 1.35))
                            and distance_from_route(point, bank, target) <= 1.65))
        reached = targets.get(name, [])
        target_ok = len(reached) == 1 and horizontal_distance(reached[0], target) <= 1.47
        progress = [value for value, good in samples if good]
        complete = (target_ok and len(progress) == len(samples) and len(progress) > 1
                    and progress[0] <= start + 3.3 and progress[-1] >= length - 3.5
                    and all(-.12 <= b-a <= 3.3 for a,b in zip(progress, progress[1:])))
        record = {"reach": name, "deepTargetReachedWhileSwimming": target_ok,
                  "supportedDeepSwimSamples": len(progress), "recordedDeepSamples": len(samples),
                  "nativeSwimProgressMetres": round(progress[-1]-progress[0], 4) if progress else 0,
                  "allDeepSwimmingSamplesPassed": complete}
        if verify_seams:
            sections = route["modelSectionProgressM"]
            require(set(sections) == set(route["nativeWaterModelsInDeepSection"]) and len(sections) >= 3,
                    "The extended swim route is missing its exact reviewed native model spans")
            entered = sorted(model for model, (a, b) in sections.items()
                             if any(a <= point <= b for point in progress))
            record.update(nativeModelsWithSwimSamples=entered,
                          nativeSwimAcrossModelSeams=complete and len(entered) >= 3)
        evidence.append(record)
    return evidence


def verify(args):
    launch, result, archives, routes = read_bindings(args)
    logs = read_logs(args.result, result)
    console_name = "engine.log"
    console = logs[console_name]
    loaded = archive_loads(console, launch["addonRoot"], archives)
    missing = archives.keys() - set(loaded)
    if missing:
        names = ", ".join(sorted(missing)[:3]) + (", …" if len(missing) > 3 else "")
        raise ValueError(f"Native engine loaded {len(loaded)}/{len(archives)} Berlin archives; missing: {names}")
    runtime_root = PurePosixPath(launch["addonRoot"]).parent
    companion = {}
    survivors_hash = launch.get("survivorsArchiveSha256")
    if survivors_hash is not None:
        companion_archives = archive_loads(console, str(runtime_root / "@riffysurvivors"), {"riffy_survivors.pbo"})
        require(valid_sha(survivors_hash) and companion_archives == ["riffy_survivors.pbo"],
                "Missing native load record for the pinned Riffy Survivors archive")
        companion = {"riffy_survivors.pbo": survivors_hash}
    mission = launch["mission"]
    mission_directory = runtime_root / "mpmissions" / mission
    mounted = [record[1] for line in console if (record := MISSION_MOUNT.search(line))]
    require(mounted == [str(mission_directory)], "Missing, duplicate or wrong native mission mount record")
    traces = {name: trace for name, lines in logs.items() if (trace := markers(lines))}
    require(traces, "No native swim actor records in sealed engine logs")
    trace = traces.get(console_name) or next(iter(traces.values()))
    corroborated_console = traces.get(console_name) == trace and any(
        PurePosixPath(name).name.startswith("script_") and record == trace for name, record in traces.items())
    buffered = []
    for name, record in traces.items():
        if record == trace:
            continue
        require(PurePosixPath(name).suffix.casefold() == ".rpt" and corroborated_console
                and len(record) < len(trace) and record == trace[:len(record)],
                "Conflicting console and RPT probe records")
        buffered.append(name)
    cases = parse_trace(trace, launch["terrainArchiveSha256"], routes)
    require(result.get("outcome") == "probe_reported_done", "Native process ended without acknowledging probe completion")
    passed = all(case["dryBankReturnConfirmed"] for case in cases)
    seam_verified = False
    if launch.get("extendedSwimTargets"):
        evidence = deep_swim_evidence(console, routes, verify_seams=True)
        cases = [case | extra for case, extra in zip(cases, evidence, strict=True)]
        seam_verified = passed and all(row["nativeSwimAcrossModelSeams"] for row in cases)
        passed = seam_verified
    elif launch.get("reviewedTargetSwim"):
        evidence = deep_swim_evidence(console, routes, verify_seams=False)
        cases = [case | extra for case, extra in zip(cases, evidence, strict=True)]
        passed = passed and all(case["allDeepSwimmingSamplesPassed"] for case in cases)
    return {"format": "berlin-surveyed-water-swim-verification-1", "evidenceKind": "native_engine",
            "mission": mission, "world": WORLD, "allReviewedRoutesPassed": passed,
            "allThreeRoutesPassed": mission == MISSION and passed, "cases": cases, "nativeLoadedArchives": loaded,
            "nativeLoadedCompanionArchives": companion,
            "packageProofSha256": launch["packageProofSha256"], "terrainArchiveSha256": launch["terrainArchiveSha256"],
            "compiledWrpSha256": launch["compiledWrpSha256"], "initSha256": launch["initSha256"],
            "routePlanSha256": launch["routePlanSha256"], "swimProbeInputProofSha256": launch["swimProbeInputProofSha256"],
            "sourceRuntimeOutcome": result.get("outcome"), "engineProcessExitCode": result["engineProcessExitCode"],
            "launchSha256": result["launchSha256"], "logSha256": result["logSha256"],
            "actorTraceLogs": sorted(traces), "bufferedActorTraceLogs": sorted(buffered),
            "seamSwimVerified": seam_verified, "citywidePlayabilityVerified": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("package-proof", "probe", "init", "routes", "launch", "result"):
        parser.add_argument("--" + arg, required=True, type=Path)
    parser.add_argument("--retained-world-proof", type=Path)
    parser.add_argument("--output", type=Path, help="Write the verification JSON to a new file")
    args = parser.parse_args()
    try:
        receipt = verify(args)
        rendered = json.dumps(receipt, indent=2, allow_nan=False) + "\n"
        if args.output:
            with args.output.open("x", encoding="utf-8") as output:
                output.write(rendered)
        else:
            print(rendered, end="")
        return 0 if receipt["allReviewedRoutesPassed"] else 1
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"Unverified: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
