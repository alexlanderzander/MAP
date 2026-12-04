#!/usr/bin/env python3
"""Verify physical walking on the exact signed Gate–Bremer Weg corridor."""

import argparse
import math
from pathlib import Path
import re
import signal
import sys

from prepare_brandenburg_gate_probe import (
    HERE, digest, parent_runtime_state, read_json, require, require_new, suspend_geometry, terminate_probe, vector, write_json,
)


MISSION = "tiergartenWalkProbe.berlinfull"
TAG = "[Berlin Tiergarten] "
DONE = b"[Berlin Tiergarten] PROBE_DONE"
WRONG = b"[Berlin Tiergarten] WRONG_WORLD"
YES = ("true", "1")
CASES = ("gate_to_eastern_bremer", "gate_to_western_bremer", "bremer_to_gate_reverse")


def plan_for_runtime(args, package):
    root = args.route.parent
    route = read_json(args.route)
    terrain_file = root / "proof.json"
    collision_file = root / "stock-collision-proof.json"
    terrain, collision, gate = map(read_json, (terrain_file, collision_file, args.gate))
    require(route["format"] == "berlin-gate-tiergarten-native-traversal-plan-1"
            and package["releaseApproval"] is False
            and route["world"] == "berlinfull" and route["nativeGameRun"] is False
            and route["screenedNativeTerrain"] is True and route["routeHalfWidthM"] == .9
            and package["editableWrpSha256"] == route["editableWrpSha256"]
            == terrain["editableWrpSha256"] == collision["worldSha256"]
            and route["routeTerrainAndModelProofSha256"] == collision["routeProofSha256"] == digest(terrain_file)
            and route["stockCollisionProofSha256"] == digest(collision_file)
            and route["gateProbeSourceInputSha256"] == digest(args.gate)
            and package["archives_sha256"]["berlin_city_lod2_389_5819.pbo"] == gate["gateCityArchiveSha256"],
            "The route, proven Gate wall, or collision survey differs from the signed terrain")
    nodes = route["routeNodes"]
    require(100 < len(nodes) <= 512 and route["fullLengthM"] > 800, "The complete surveyed path is required")
    labels = {}
    for index, row in enumerate(nodes):
        require(row["index"] == index and len(row["xyz"]) == 3 and all(map(math.isfinite, row["xyz"])),
                "Unexpected surveyed node order or coordinates")
        for label in row.get("milestones", []):
            require(label not in labels, "A surveyed milestone appears twice")
            labels[label] = index
    for before, after in zip(nodes, nodes[1:]):
        difference = after["stationM"] - before["stationM"]
        require(0 < difference <= 8.0001 and xz(before["xyz"], after["xyz"]) > .10,
                "Invalid surveyed node spacing for the native actor")
    require(tuple(row["id"] for row in route["acceptanceCases"]) == CASES, "Incomplete walking directions")
    legs = [{**row, "first": labels[row["fromMilestone"]], "last": labels[row["toMilestone"]]}
            for row in route["acceptanceCases"]]
    wall = next(row for row in gate["actorCases"] if row["wallControl"])
    return route, legs, wall


def mission_text(route, legs, wall, terrain):
    declarations = [f"    g_BerlinTiergartenNodes.Insert({vector(row['xyz'])});" for row in route["routeNodes"]]
    declarations.extend(f'    g_BerlinTiergartenLegs.Insert(new BerlinTiergartenLeg("{row["id"]}", {row["first"]}, {row["last"]}));'
                        for row in legs)
    declarations.append(f"    BerlinTiergartenStart({vector(wall['from'])}, {vector(wall['to'])});")
    templates = [(HERE / name).read_text(encoding="utf-8")
                 for name in ("BerlinGateTraversalProbe.c", "BerlinTiergartenWalkProbe.c")]
    return "\n".join(templates) + f'''
void BerlinTiergartenInitialize()
{{
{chr(10).join(declarations)}
}}

void main()
{{
    string name = g_Game.GetWorldName();
    name.ToLower();
    World world = g_Game.GetWorld();
    if (!world || name != "berlinfull" || world.GetWorldSize() != 49152)
    {{
        Print("{WRONG.decode()}");
        return;
    }}
    Print("{TAG}HEADER terrain={terrain}");
    g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).CallLater(BerlinTiergartenInitialize, 2500, false);
}}
'''


def xz(first, second):
    return math.hypot(first[0]-second[0], first[2]-second[2])


def review(console, route, legs, terrain, swim):
    require(console.count(f"{TAG}HEADER terrain={terrain}\n") == 1 and console.count(DONE.decode()) == 1,
            "Missing exact native Tiergarten scene or completion")
    ground = re.findall(r"\[Berlin Tiergarten\] GROUND index=(\d+) support=(\w+) ray=(\w+)$", console, re.M)
    require([int(index) for index, *_ in ground] == list(range(len(route["routeNodes"]))),
            "Incomplete native ground diagnostics or unexpected node order")
    floors = [int(i) for i, support, ray in ground if support not in YES or ray not in YES]
    control = re.findall(r"\[Berlin Tiergarten\] WALL geometry=(\w+) fire=(\w+)$", console, re.M)
    wall_rx = r"\[Berlin Gate Probe\] ACTOR id=tiergarten_wall result=BLOCKED_AS_EXPECTED progress=([^ ]+) onFoot=(\d+) samples=(\d+) midpoint=0 "
    wall = re.findall(wall_rx, console)
    wall_passed = (len(control) == len(wall) == 1 and all(flag in YES for flag in control[0])
                   and .23 <= float(wall[0][0]) <= 1.15 and int(wall[0][1]) > 6 and 24 <= int(wall[0][2]) <= 155)
    visits = {row["id"]: [] for row in legs}
    for name, index, *position, tick in re.findall(
            rf"\[Berlin Tiergarten\] NODE case=(\w+) index=(\d+) position={swim.VECTOR} tick=(\d+)$", console, re.M):
        require(name in visits, "Unexpected native walking case")
        visits[name].append((int(index), swim.xyz(position), int(tick)))
    endings = re.findall(r"\[Berlin Tiergarten\] RESULT case=(\w+) outcome=(\w+) ticks=(\d+) onFoot=(\d+) "
                         r"maxStep=([^ ]+) maxDrift=([^ ]+) next=(\d+)$", console, re.M)
    require([row[0] for row in endings] == [leg["id"] for leg in legs], "Incomplete or out-of-order native walking cases")
    results = []
    for leg, (name, state, ticks, on_foot, step, drift, next_index) in zip(legs, endings, strict=True):
        first, last = leg["first"], leg["last"]
        direction = 1 if first < last else -1
        expected = list(range(first, last+direction, direction))
        observed = visits[name]
        indices = [row[0] for row in observed]
        require(indices == expected[:len(indices)], "The actor skipped or reordered surveyed nodes")
        errors = [xz(position, route["routeNodes"][index]["xyz"]) for index, position, _ in observed]
        native_ticks = [row[2] for row in observed]
        passed = (state == "WALKED" and indices == expected and errors and max(errors) <= .49
                  and 0 <= float(step) <= .85 and 0 <= float(drift) <= .82 and int(next_index) == last
                  and 0 < int(ticks) <= 10000 and int(on_foot) / int(ticks) >= .8
                  and native_ticks[0] == 0 and native_ticks[-1] == int(ticks)
                  and all(a < b for a,b in zip(native_ticks,native_ticks[1:])))
        results.append({"case": name, "outcome": state, "lastNode": indices[-1] if indices else None,
                        "nodesVisited": len(observed), "nodesRequired": len(expected), "maximumNodeErrorM": max(errors, default=None),
                        "engineMovementTicks": int(on_foot), "engineTicks": int(ticks), "nativeWalked": bool(passed)})
    return {"unsupportedNodeIndices": floors, "knownWallBlockedActor": wall_passed, "routes": results,
            "nativePass": not floors and wall_passed and all(row["nativeWalked"] for row in results)}


def run(args):
    sys.path.insert(0, str(args.runtime_tools))
    import run_reviewed_encounter_probe as evidence
    import run_surveyed_water_swim_probe as engine
    sys.path.insert(0, str(HERE.parent.parent / "native_water"))
    import verify_surveyed_water_swim as swim

    package_path = args.package / "package-proof.json"
    package = read_json(package_path)
    route, legs, wall = plan_for_runtime(args, package)
    archive = dict(package["archives_sha256"])
    terrain = archive.pop("berlinfull.pbo")
    args.addon = args.package / "release/@BerlinFull"
    args.public_key = args.addon / "keys/berlintilefixture.bikey"
    args.mission = args.output.parent / MISSION
    require_new(args.mission)
    args.mission.mkdir()
    init = args.mission / "init.c"
    init.write_text(mission_text(route, legs, wall, terrain), encoding="utf-8")
    args.survivors = None
    pins = {"terrain_archive_sha256": terrain, "wrp_sha256": package["wrp_sha256"], "model_archives_sha256": archive}
    with engine.native_test_slot():
        for unit in ("dayz-lan.service", "riffy-berlin-survival.service"):
            parent_runtime_state(unit)
        with suspend_geometry(args.geometry_unit):
            runtime, binary, _, mods = engine.snapshot_runtime(args, pins, init, digest(init))
            config = runtime / "tiergarten-walk.cfg"
            engine.write_config(config, "Berlin Isolated Tiergarten Walk", MISSION)
            launch = args.output / "launch.json"
            write_json(launch, {"format": "berlin-tiergarten-native-walk-launch-1", "mission": MISSION,
                                "packageProofSha256": digest(package_path), "routeSha256": digest(args.route),
                                "signedPackage": pins, "initSha256": digest(init), "dayzServerSha256": binary,
                                "configurationSha256": digest(config), "networkIsolated": True})
            state = engine.monitor(args.output, engine.isolated_command(runtime, config.name, mods), args.timeout,
                                   done=DONE, wrong=WRONG, result_format="berlin-tiergarten-walk-process-1")
    if state != "probe_reported_done":
        return 2
    result = read_json(args.output / "result.json")
    require(result["launchSha256"] == digest(launch), "The native walk logs differ from the sealed launch")
    console = evidence.read_sealed_log(args.output, "engine.log", result)
    mounted = [m[1] for line in console.splitlines() if (m := swim.MISSION_MOUNT.search(line))]
    require(mounted == [f"{engine.ROOT}/mpmissions/{MISSION}"]
            and set(swim.archive_loads(console.splitlines(), f"{engine.ROOT}/@berlinfull", package["archives_sha256"]))
            == package["archives_sha256"].keys(), "Native engine did not mount the exact signed Tiergarten runtime")
    report = review(console, route, legs, terrain, swim)
    write_json(args.output / "walk-verification.json",
               {"format": "berlin-tiergarten-native-walk-proof-1", **report, "fullRouteLengthM": route["fullLengthM"],
                "launchSha256": result["launchSha256"], "engineLogSha256": result["logSha256"]["engine.log"],
                "humanClientTraversalVerified": False, "releaseApproval": False})
    return 0 if report["nativePass"] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("runtime-tools", "server", "dayzmake", "package", "route", "gate", "output"):
        parser.add_argument("--"+name, type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--timeout", type=int, default=1900)
    parser.add_argument("--geometry-unit")
    signal.signal(signal.SIGTERM, terminate_probe)
    raise SystemExit(run(parser.parse_args()))


if __name__ == "__main__":
    main()
