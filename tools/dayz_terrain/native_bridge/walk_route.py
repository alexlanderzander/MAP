#!/usr/bin/env python3
"""Record and evaluate an on-foot DayZDiag round trip across two Berlin bridges."""

import argparse
from itertools import groupby
import json
import math
from pathlib import Path

from probe import TOKEN, plan_token


TAG = "[BerlinBridgeWalk]"
POLL_MS = 200
MAX_GAP_MS = 800
SPEED_LIMIT = 7.5  # m/s, broad enough for a normal DayZ sprint
STEP_SLACK = 0.35  # m, allows position quantization and frame timing
GROUND_SUPPORT_TOLERANCE = 0.75
CORRIDOR_METRES = 3.0
RECORD_MARGIN_METRES = 15


def load_route(path):
    route = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(route, dict) or type(route.get("schema")) is not int or route["schema"] != 1:
        raise ValueError("Bridge route must use schema 1")
    for field in ("route", "world"):
        if not isinstance(route.get(field), str) or not TOKEN.fullmatch(route[field]):
            raise ValueError(f"Invalid {field} token")

    points = route.get("checkpoints")
    if not isinstance(points, list):
        raise ValueError("checkpoints must be a list")
    names = set()
    for point in points:
        if not isinstance(point, dict):
            raise ValueError("Each checkpoint must be an object")
        name, kind = point.get("id"), point.get("kind")
        if not isinstance(name, str) or not TOKEN.fullmatch(name) or name in names:
            raise ValueError(f"Invalid or duplicate checkpoint ID: {name}")
        names.add(name)
        if kind not in ("ground", "deck"):
            raise ValueError(f"{name}: kind must be ground or deck")
        for field in ("x", "z", "y", "radius", "tolerance"):
            if type(point.get(field)) not in (int, float) or not math.isfinite(point[field]):
                raise ValueError(f"{name}: {field} must be a finite number")
        if min(point["x"], point["z"]) < 0 or min(point["radius"], point["tolerance"]) <= 0:
            raise ValueError(f"{name}: invalid position or nonpositive checkpoint tolerance")
        if kind == "deck" and (not isinstance(point.get("model"), str) or not TOKEN.fullmatch(point["model"])):
            raise ValueError(f"{name}: model must be a P3D basename without extension")

    groups = [(kind, model, len(list(members)))
              for (kind, model), members in groupby(points, lambda p: (p["kind"], p.get("model")))]
    if [kind for kind, _, _ in groups] != ["ground", "deck", "ground", "deck", "ground"]:
        raise ValueError("Order checkpoints as dry approach, first deck, dry transition, second deck, dry approach")
    if groups[1][1] == groups[3][1] or min(groups[1][2], groups[3][2]) < 2:
        raise ValueError("Use two distinct bridge models with at least two checkpoints on each deck")
    for a, b in zip(points, points[1:]):
        if math.hypot(a["x"] - b["x"], a["z"] - b["z"]) <= a["radius"] + b["radius"]:
            raise ValueError(f"Adjacent checkpoint circles overlap: {a['id']} and {b['id']}")
    return route


def generate_script(route):
    key = plan_token(route)
    points = route["checkpoints"]
    west = min(p["x"] for p in points) - RECORD_MARGIN_METRES
    east = max(p["x"] for p in points) + RECORD_MARGIN_METRES
    south = min(p["z"] for p in points) - RECORD_MARGIN_METRES
    north = max(p["z"] for p in points) + RECORD_MARGIN_METRES
    return f"""// Optional offline DayZDiag recorder. Put above main() and call BerlinBridgeWalk_Start() inside main().
PlayerBase g_BerlinBridgeWalkPlayer;

void BerlinBridgeWalk_CloseWindow()
{{
    if (g_BerlinBridgeWalkPlayer)
        Print("{TAG} END {key}");
    g_BerlinBridgeWalkPlayer = null;
}}

void BerlinBridgeWalk_Tick()
{{
    string world = g_Game.GetWorldName();
    world.ToLower();
    if (world != "{route["world"]}")
    {{
        g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).Remove(BerlinBridgeWalk_Tick);
        Print("{TAG} ERROR {key} wrong-world " + world);
        return;
    }}

    PlayerBase player = PlayerBase.Cast(g_Game.GetPlayer());
    if (!player || !player.IsAlive())
    {{
        BerlinBridgeWalk_CloseWindow();
        return;
    }}
    vector p = player.GetPosition();
    if (p[0] < {west:.6f} || p[0] > {east:.6f} || p[2] < {south:.6f} || p[2] > {north:.6f})
    {{
        BerlinBridgeWalk_CloseWindow();
        return;
    }}
    if (g_BerlinBridgeWalkPlayer != player)
    {{
        BerlinBridgeWalk_CloseWindow();
        g_BerlinBridgeWalkPlayer = player;
        Print("{TAG} BEGIN {key} " + world);
    }}

    bool onFoot = player.GetCommand_Move() != null && !player.IsInTransport();
    float terrainY = g_Game.SurfaceY(p[0], p[2]);
    bool wet = g_Game.SurfaceIsPond(p[0], p[2]) || g_Game.SurfaceIsSea(p[0], p[2]);
    SurfaceDetectionParameters parameters = new SurfaceDetectionParameters;
    parameters.type = SurfaceDetectionType.Roadway;
    parameters.position = p + "0 0.75 0";
    parameters.includeWater = false;
    parameters.syncMode = UseObjectsMode.Wait;
    parameters.rsd = RoadSurfaceDetection.UNDER;
    parameters.ignore = player;
    SurfaceDetectionResult surface = new SurfaceDetectionResult;
    bool objectHit = g_Game.GetSurface(parameters, surface) && surface.object != null;
    string shape = "-";
    if (objectHit)
    {{
        shape = surface.object.GetShapeName();
        if (shape == "")
            shape = "-";
    }}
    string values = string.Format("%1 %2 %3 %4 %5 %6 %7 %8 %9",
        g_Game.GetTime(), p[0], p[1], p[2], onFoot ? 1 : 0, terrainY,
        objectHit ? 1 : 0, surface.height, wet ? 1 : 0);
    Print("{TAG} SAMPLE {key} " + values + " " + shape);
}}

void BerlinBridgeWalk_Start()
{{
    if (!g_Game.IsMultiplayer())
        g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).CallLater(BerlinBridgeWalk_Tick, {POLL_MS}, true);
}}
"""


def read_samples(log, route):
    token = plan_token(route)
    samples = []
    start = end = None
    for line, entry in enumerate(log.splitlines(), 1):
        if TAG not in entry:
            continue
        fields = entry.partition(TAG)[2].strip().split()
        if len(fields) < 2 or fields[1] != token:
            continue
        action, _, *details = fields
        if action == "ERROR":
            raise ValueError(f"Line {line}: recorder error {' '.join(details)}")
        if action == "BEGIN":
            if details != [route["world"]]:
                raise ValueError(f"Line {line}: route recorder did not start in {route['world']}")
            samples = []
            start, end = line, None
            continue
        if start is None or end is not None:
            raise ValueError(f"Line {line}: {action} appears outside a started observation")
        if action == "END":
            if details:
                raise ValueError(f"Line {line}: malformed route end")
            end = line
            continue
        if action != "SAMPLE" or len(details) < 10 or any(details[i] not in ("0", "1") for i in (4, 6, 8)):
            raise ValueError(f"Line {line}: malformed route sample")
        time_ms = int(details[0])
        x, y, z, terrain_y, surface_y = (float(details[i]) for i in (1, 2, 3, 5, 7))
        if time_ms < 0 or not all(map(math.isfinite, (x, y, z, terrain_y, surface_y))):
            raise ValueError(f"Line {line}: invalid route sample")
        shape = " ".join(details[9:]).replace("\\", "/").rpartition("/")[2].casefold().removesuffix(".p3d")
        samples.append({
            "line": line, "timeMs": time_ms, "x": x, "y": y, "z": z, "onFoot": details[4] == "1",
            "terrainY": terrain_y, "objectHit": details[6] == "1", "surfaceY": surface_y,
            "wet": details[8] == "1", "model": shape,
        })
    if not samples:
        raise ValueError(f"No route samples in the latest observation for plan {token}")
    return samples


def distance_to_segment(point, start, end):
    dx, dz = end["x"] - start["x"], end["z"] - start["z"]
    t = ((point["x"] - start["x"]) * dx + (point["z"] - start["z"]) * dz) / (dx * dx + dz * dz)
    t = max(0, min(1, t))
    return math.hypot(point["x"] - start["x"] - t * dx, point["z"] - start["z"] - t * dz)


def deck_support(sample, model, tolerance):
    return (sample["objectHit"] and sample["model"] == model
            and abs(sample["y"] - sample["surfaceY"]) <= tolerance)


def dry_terrain_support(sample, tolerance):
    return not sample["wet"] and abs(sample["y"] - sample["terrainY"]) <= tolerance


def support_error(sample, segments, models):
    if not sample["onFoot"]:
        return "player was outside the normal on-foot movement command"
    if all(distance_to_segment(sample, start, end) > max(CORRIDOR_METRES, start["radius"], end["radius"])
           for start, end in segments):
        return "player left the planned route"
    if (dry_terrain_support(sample, GROUND_SUPPORT_TOLERANCE)
            or any(deck_support(sample, model, GROUND_SUPPORT_TOLERANCE) for model in models)):
        return None
    return "player position lacked nearby dry terrain or an expected roadway support"


def interval_error(previous, sample):
    elapsed = sample["timeMs"] - previous["timeMs"]
    if not 0 < elapsed <= MAX_GAP_MS:
        return "sampling gap or non-monotonic game time"
    limit = SPEED_LIMIT * elapsed / 1000 + STEP_SLACK
    if math.dist((previous["x"], previous["y"], previous["z"]), (sample["x"], sample["y"], sample["z"])) > limit:
        return "movement step exceeded the on-foot speed envelope"
    return None


def visits(sample, checkpoint):
    if (math.hypot(sample["x"] - checkpoint["x"], sample["z"] - checkpoint["z"]) > checkpoint["radius"]
            or abs(sample["y"] - checkpoint["y"]) > checkpoint["tolerance"]):
        return False
    if checkpoint["kind"] == "ground":
        return dry_terrain_support(sample, checkpoint["tolerance"])
    return (deck_support(sample, checkpoint["model"], checkpoint["tolerance"])
            and abs(sample["surfaceY"] - checkpoint["y"]) <= checkpoint["tolerance"])


def evaluate(log, route):
    waypoints = route["checkpoints"]
    segments = tuple(zip(waypoints, waypoints[1:]))
    models = {point["model"] for point in waypoints if point["kind"] == "deck"}
    checkpoints = [(point, "outbound") for point in waypoints]
    checkpoints.extend((point, "return") for point in waypoints[-2::-1])
    samples = read_samples(log, route)

    run = []
    best = []
    previous = None
    latest_interruption = None
    for sample in samples:
        invalid_support = support_error(sample, segments, models)
        reason = invalid_support
        if reason is None and previous is not None and run:
            reason = interval_error(previous, sample)
        if reason:
            if run:
                latest_interruption = {"line": sample["line"], "reason": reason}
            run = []
        previous = sample
        if invalid_support:
            continue
        checkpoint, direction = checkpoints[len(run)]
        if visits(sample, checkpoint):
            run.append({"id": checkpoint["id"], "direction": direction,
                        "timeMs": sample["timeMs"], "line": sample["line"]})
            if len(run) > len(best):
                best = run.copy()
            if len(run) == len(checkpoints):
                break

    complete = len(best) == len(checkpoints)
    expected_next = None if complete else checkpoints[len(best)][0]["id"]
    return {
        "route": route["route"], "world": route["world"], "plan": plan_token(route),
        "roundTrip": "pass" if complete else "incomplete",
        "expectedCheckpointVisits": len(checkpoints), "checkpointVisits": best,
        "nextCheckpoint": expected_next, "lastInterruption": None if complete else latest_interruption,
        "samples": len(samples),
        "evidence": "client-position, normal movement command and roadway support; operator observation remains separate",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    generate = commands.add_parser("generate", help="Generate the opt-in Enforce recorder")
    generate.add_argument("--route", type=Path, required=True)
    generate.add_argument("--out", type=Path, required=True)
    verify = commands.add_parser("verify", help="Evaluate a real local client log")
    verify.add_argument("--route", type=Path, required=True)
    verify.add_argument("--rpt", type=Path, required=True)
    args = parser.parse_args()
    try:
        route = load_route(args.route)
        if args.action == "generate":
            args.out.write_text(generate_script(route), encoding="utf-8")
            print(f"Wrote {args.out} for bridge route {plan_token(route)}.")
            return 0
        data = args.rpt.read_bytes()
        encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        report = evaluate(data.decode(encoding, errors="replace"), route)
    except (OSError, ValueError, OverflowError) as error:
        parser.exit(2, f"Bridge route: {error}\n")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return int(report["roundTrip"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
