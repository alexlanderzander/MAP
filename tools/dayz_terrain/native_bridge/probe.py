#!/usr/bin/env python3
"""Generate a read-only DayZDiag bridge probe and verify its recorded measurements."""

import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re


TAG = "[BerlinBridgeProbe]"
TOKEN = re.compile(r"[a-z0-9][a-z0-9_-]*")
MINIMUM_POINTS = {"approach": 2, "deck": 3, "water": 1}
PLAYER_RADIUS = 100
WATER_SAMPLE_DEPTH = 0.25
ROAD_SAMPLE_HEIGHT = 2.0


def load_plan(path):
    plan = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(plan, dict) or type(plan.get("schema")) is not int or plan["schema"] != 1:
        raise ValueError("Bridge probe plan must use schema 1")
    for field in ("world", "bridge"):
        if not isinstance(plan.get(field), str) or not TOKEN.fullmatch(plan[field]):
            raise ValueError(f"Invalid {field} token")

    points = plan.get("points")
    if not isinstance(points, list):
        raise ValueError("Bridge probe points must be a list")
    roles = Counter()
    seen = set()
    for point in points:
        if not isinstance(point, dict):
            raise ValueError("Each bridge probe point must be an object")
        name, kind = point.get("id"), point.get("kind")
        if not isinstance(name, str) or not TOKEN.fullmatch(name) or name in seen:
            raise ValueError(f"Invalid or duplicate point id: {name}")
        if not isinstance(kind, str) or kind not in MINIMUM_POINTS:
            raise ValueError(f"{name}: unknown point kind {kind}")
        for field in ("x", "z", "y", "tolerance"):
            value = point.get(field)
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(f"{name}: {field} must be a finite number")
        if point["x"] < 0 or point["z"] < 0 or point["tolerance"] <= 0:
            raise ValueError(f"{name}: x and z must be nonnegative and tolerance must be positive")
        if kind == "deck":
            clearance = point.get("minClearance", 0.25)
            if type(clearance) not in (int, float) or not math.isfinite(clearance) or clearance < 0:
                raise ValueError(f"{name}: minClearance must be a finite, nonnegative number")
        roles[kind] += 1
        seen.add(name)

    for kind, count in MINIMUM_POINTS.items():
        if roles[kind] < count:
            raise ValueError(f"Expected at least {count} {kind} points")
    return plan


def plan_token(plan):
    encoded = json.dumps(plan, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


def generate_script(plan):
    token = plan_token(plan)
    deck = [point for point in plan["points"] if point["kind"] == "deck"]
    center_x = sum(point["x"] for point in deck) / len(deck)
    center_z = sum(point["z"] for point in deck) / len(deck)
    calls = "\n".join(
        f'    BerlinBridgeProbe_Point("{point["id"]}", {point["x"]:.6f}, {point["z"]:.6f}, {point["y"]:.6f});'
        for point in plan["points"]
    )
    return f"""// Optional offline DayZDiag probe for {plan["bridge"]}. Paste before main() in a mission copy.
// Call BerlinBridgeProbe_Start() in main(). This does not move the player or modify the world.
void BerlinBridgeProbe_Point(string name, float x, float z, float expectedY)
{{
    float traceY = expectedY + {ROAD_SAMPLE_HEIGHT};
    float terrainY = g_Game.SurfaceY(x, z);
    float legacyRoadY = g_Game.SurfaceRoadY(x, z);
    float roadY = g_Game.SurfaceRoadY3D(x, traceY, z, RoadSurfaceDetection.UNDER);

    SurfaceDetectionParameters parameters = new SurfaceDetectionParameters;
    parameters.type = SurfaceDetectionType.Roadway;
    parameters.position = Vector(x, traceY, z);
    parameters.includeWater = false;
    parameters.syncMode = UseObjectsMode.Wait;
    parameters.rsd = RoadSurfaceDetection.UNDER;
    SurfaceDetectionResult surface = new SurfaceDetectionResult;
    bool found = g_Game.GetSurface(parameters, surface);
    bool objectHit = found && surface.object != null;
    string model = "-";
    if (objectHit)
    {{
        model = surface.object.GetShapeName();
        if (model == "")
            model = "-";
    }}

    bool pond = g_Game.SurfaceIsPond(x, z);
    bool sea = g_Game.SurfaceIsSea(x, z);
    float depth = g_Game.GetWaterDepth(Vector(x, expectedY - {WATER_SAMPLE_DEPTH}, z));
    string measured = string.Format("%1 %2 %3 %4 %5 %6 %7 %8 %9",
        terrainY, legacyRoadY, roadY, found ? 1 : 0, surface.height, objectHit ? 1 : 0,
        pond ? 1 : 0, sea ? 1 : 0, depth);
    Print("{TAG} POINT {token} " + name + " " + measured + " " + model);
}}

void BerlinBridgeProbe_WhenNearby()
{{
    string world = g_Game.GetWorldName();
    world.ToLower();
    if (world != "{plan["world"]}")
    {{
        g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).Remove(BerlinBridgeProbe_WhenNearby);
        Print("{TAG} ERROR {token} wrong-world " + world);
        return;
    }}
    Object player = g_Game.GetPlayer();
    if (!player)
        return;

    vector position = player.GetPosition();
    float dx = position[0] - {center_x:.6f};
    float dz = position[2] - {center_z:.6f};
    if (dx * dx + dz * dz > {PLAYER_RADIUS * PLAYER_RADIUS}.0)
        return;

    g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).Remove(BerlinBridgeProbe_WhenNearby);
    Print("{TAG} BEGIN {token} " + world);
{calls}
    Print("{TAG} END {token} {len(plan["points"])}");
}}

void BerlinBridgeProbe_Start()
{{
    if (!g_Game.IsMultiplayer())
        g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).CallLater(BerlinBridgeProbe_WhenNearby, 1000, true);
}}
"""


def parse_measurement(fields, line):
    if len(fields) < 10 or any(fields[i] not in {"0", "1"} for i in (3, 5, 6, 7)):
        raise ValueError(f"Line {line}: malformed measurement")
    values = tuple(map(float, fields[:9]))
    if not all(map(math.isfinite, values)):
        raise ValueError(f"Line {line}: non-finite measurement")
    terrain, legacy, road, found, surface, object_hit, pond, sea, depth = values
    return {
        "terrainY": terrain, "legacyRoadY": legacy, "roadY": road, "surfaceFound": bool(found),
        "surfaceY": surface, "objectHit": bool(object_hit), "pond": bool(pond), "sea": bool(sea),
        "waterDepth": depth, "shapeName": " ".join(fields[9:]),
    }


def read_run(log, plan):
    token = plan_token(plan)
    world = plan["world"]
    expected = {point["id"] for point in plan["points"]}
    measurements = {}
    start = end = None
    for line, entry in enumerate(log.splitlines(), 1):
        if TAG not in entry:
            continue
        fields = entry.partition(TAG)[2].strip().split()
        if len(fields) < 2 or fields[1] != token:
            continue
        action, _, *details = fields
        if action == "ERROR":
            raise ValueError(f"Line {line}: engine probe error {' '.join(details)}")
        if action == "BEGIN":
            if details != [world]:
                raise ValueError(f"Line {line}: probe did not start in {world}")
            start, end = line, None
            measurements = {}
            continue
        if start is None or end is not None:
            raise ValueError(f"Line {line}: {action} appears outside a started probe run")
        if action == "POINT":
            if not details or details[0] not in expected or details[0] in measurements:
                raise ValueError(f"Line {line}: missing, unknown or duplicate point id")
            measurements[details[0]] = parse_measurement(details[1:], line)
        elif action == "END":
            if details != [str(len(expected))] or measurements.keys() != expected:
                raise ValueError(f"Line {line}: measurement count or point identities differ from the plan")
            end = line
        else:
            raise ValueError(f"Line {line}: unknown probe action {action}")
    if end is None:
        raise ValueError(f"No complete latest probe run for plan {token} on {world}")
    return measurements, start, end


def check_point(point, measured, bridge):
    expected_y = point["y"]
    tolerance = point["tolerance"]
    failures = []
    if point["kind"] == "approach":
        if measured["pond"] or measured["sea"]:
            failures.append("approach is wet")
        if abs(measured["terrainY"] - expected_y) > tolerance:
            failures.append("terrain height differs from the planned approach")
    elif point["kind"] == "deck":
        model = measured["shapeName"].replace("\\", "/").rpartition("/")[2].casefold().removesuffix(".p3d")
        if not measured["surfaceFound"] or not measured["objectHit"] or model != bridge:
            failures.append("Roadway trace did not identify the planned bridge model")
        if abs(measured["surfaceY"] - expected_y) > tolerance or abs(measured["roadY"] - expected_y) > tolerance:
            failures.append("Roadway heights differ from the planned deck")
        if measured["surfaceY"] - measured["terrainY"] < point.get("minClearance", 0.25):
            failures.append("deck clearance above terrain is below the plan")
    else:
        if not measured["pond"] or measured["sea"]:
            failures.append("expected inland water physics")
        if measured["waterDepth"] <= 0 or abs(measured["waterDepth"] - WATER_SAMPLE_DEPTH) > tolerance:
            failures.append("water depth at the sample is inconsistent with the planned water level")
    return failures


def evaluate(log, plan):
    measured, first_line, last_line = read_run(log, plan)
    points = [
        {"id": point["id"], "kind": point["kind"], "measured": measured[point["id"]],
         "failures": check_point(point, measured[point["id"]], plan["bridge"])}
        for point in plan["points"]
    ]
    return {
        "bridge": plan["bridge"],
        "world": plan["world"],
        "plan": plan_token(plan),
        "logLines": [first_line, last_line],
        "bridgeMeasurements": "fail" if any(p["failures"] for p in points if p["kind"] != "water") else "pass",
        "waterMeasurements": "fail" if any(p["failures"] for p in points if p["kind"] == "water") else "pass",
        "manualTraversal": "requires_in_game_observation",
        "points": points,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    generate = commands.add_parser("generate", help="Generate the opt-in Enforce Script")
    generate.add_argument("--plan", type=Path, required=True)
    generate.add_argument("--out", type=Path, required=True)
    verify = commands.add_parser("verify", help="Check real client .RPT or script-log measurements")
    verify.add_argument("--plan", type=Path, required=True)
    verify.add_argument("--rpt", type=Path, required=True)
    verify.add_argument("--require-water", action="store_true", help="Return failure for inland-water discrepancies")
    args = parser.parse_args()
    try:
        plan = load_plan(args.plan)
        if args.action == "generate":
            args.out.write_text(generate_script(plan), encoding="utf-8")
            print(f"Wrote {args.out} for bridge probe plan {plan_token(plan)}.")
            return 0
        data = args.rpt.read_bytes()
        encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        report = evaluate(data.decode(encoding, errors="replace"), plan)
    except (OSError, ValueError, OverflowError) as error:
        parser.exit(2, f"Bridge probe: {error}\n")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return int(report["bridgeMeasurements"] != "pass" or
               (args.require_water and report["waterMeasurements"] != "pass"))


if __name__ == "__main__":
    raise SystemExit(main())
