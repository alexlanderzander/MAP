#!/usr/bin/env python3
"""Prepare machine-readable, terrain-bound Berlin route acceptance inputs."""

import argparse
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path, PureWindowsPath


WORLD = "berlinfull"
WORLD_SIZE = 49152
DISTRICTS = frozenset(f"{number:02d}" for number in range(1, 13))
ASPHALT_P3D = r"dz\structures\roads\parts\asf3_12.p3d"
ASPHALT_SHA = "4947a4eb71eb4c44937367cd22f3b9727f8cb86617d25a2b94cf4226282a0f94"
ASPHALT_NATIVE_Z_OFFSET = 6.25


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def polyline(points):
    coordinates = []
    for pair in points:
        if len(pair) != 2 or not all(type(value) in (float, int) and math.isfinite(value)
                                     and 0 <= value < WORLD_SIZE for value in pair):
            raise ValueError(f"Outside the Berlin world frame: {pair}")
        if not coordinates or pair != coordinates[-1]:
            coordinates.append(pair)
    if len(coordinates) < 2:
        raise ValueError("A native route needs at least two distinct points")
    return coordinates


def route(identifier, label, mode, points, expectation, status, **metadata):
    points = polyline(points)
    return {
        "id": identifier, "label": label, "mode": mode, "dayzPoints": points,
        "lengthMeters": round(sum(math.dist(a, b) for a, b in zip(points, points[1:])), 2),
        "expectation": expectation, "status": status, "criticalCrossings": [],
    } | metadata


def road_poses(pilot, objects, templates):
    with templates.open(encoding="utf-8-sig", newline="") as file:
        models = {row["template"]: PureWindowsPath(row["work_drive_model"]) for row in csv.DictReader(file)}
    expected = PureWindowsPath(pilot["roadModelPath"])
    if expected.is_absolute() or tuple(item.casefold() for item in expected.parts[:4]) != (
        "dz", "structures", "roads", "parts",
    ):
        raise ValueError(f"Expected a relative stock road model path: {expected}")
    origin_east, origin_north = pilot["terrainBuilderOrigin"]
    start, end = polyline([pilot["roadBeginDayz"], pilot["roadEndDayz"]])
    length = math.dist(start, end)
    dx, dz = (end[0] - start[0]) / length, (end[1] - start[1]) / length
    expected_yaw = math.degrees(math.atan2(dx, dz)) % 360
    placements = []
    with objects.open(encoding="utf-8-sig", newline="") as file:
        for row in csv.reader(file, delimiter=";"):
            if len(row) != 8 or models.get(row[0]) != expected:
                raise ValueError(f"Unexpected road pose or model template: {row}")
            easting, northing, yaw, pitch, roll, scale, height = map(float, row[1:])
            if not all(map(math.isfinite, (easting, northing, yaw, pitch, roll, scale, height))) or scale != 1:
                raise ValueError(f"Invalid native asphalt pose: {row}")
            x, z = round(easting - origin_east, 3), round(northing - origin_north, 3)
            rel_x, rel_z = x - start[0], z - start[1]
            lateral, longitudinal = rel_x * dz - rel_z * dx, rel_x * dx + rel_z * dz
            expected_center = (len(placements) + 0.5) * length / pilot["count"]
            if (abs(lateral) > 0.01 or abs(longitudinal - expected_center) > 0.01
                    or abs((yaw - expected_yaw + 180) % 360 - 180) > 0.1
                    or not math.isclose(height, pilot["roadwayHeight"], abs_tol=0.005)):
                raise ValueError(f"Road pose falls outside the measured pilot fit: {row}")
            placements.append({"name": str(expected), "pos": [x, height, z],
                               "ypr": [yaw, pitch, roll], "scale": scale})
    if len(placements) != pilot["count"]:
        raise ValueError("Measured stock parts and serialized road poses do not agree")
    return placements


def asphalt_runtime_poses(placements):
    """Translate the measured world poses to this P3D's native spawn arguments."""
    runtime = []
    for item in placements:
        if item["name"] != ASPHALT_P3D or item["scale"] != 1:
            raise ValueError(f"No native origin calibration for {item['name']} at scale {item['scale']}")
        x, y, z = item["pos"]
        runtime.append(dict(item, pos=[x, y, round(z - ASPHALT_NATIVE_Z_OFFSET, 3)],
                            ypr=[math.radians(angle) for angle in item["ypr"]]))
    return runtime


def build(coverage, shore, bridge, pilot, terrain_sha, connector=None, connected_routes=(), placements=None):
    if any(data["world"] != WORLD for data in (coverage, shore, bridge, pilot)):
        raise ValueError("Every route source must refer to berlinfull")
    boroughs = {row["districtId"] for row in coverage["neighborhoods"]}
    identifiers = {row["id"] for row in coverage["neighborhoods"]}
    if boroughs != DISTRICTS or len(identifiers) != 97 or len(coverage["neighborhoods"]) != len(identifiers):
        raise ValueError("Coverage must contain the 97 official localities in all 12 districts")
    neighborhoods = Counter()
    routes = []
    for row in sorted(coverage["neighborhoods"], key=lambda item: item["id"]):
        source = row["route"]
        neighborhoods[row["districtId"]] += 1
        routes.append(route(
            f"walk_{row['id']}", row["name"], "walk", source["dayzPoints"], "dry_ground",
            "osm_source_candidate", districtId=row["districtId"], localityId=row["id"],
            osmWayId=source["osmWayId"], sourceWalkingComponent=source["osmWalkingComponent"],
        ))
    routes.append(route(
        "wannsee_woodland", "Waldweg am Wannsee", "walk", coverage["wannsee"]["route"]["dayzPoints"],
        "dry_ground", "osm_source_candidate", localityId="110000060607", districtId="06",
        osmWayId=coverage["wannsee"]["route"]["osmWayId"],
    ))
    shoreline = {row["id"]: row for row in shore["probes"]}
    for key, label in (("grosser", "Großer Wannsee"), ("kleiner", "Kleiner Wannsee")):
        start = shoreline[f"{key}_road"]
        land = shoreline[f"{key}_shore_dry"]
        if start["expected"] != "dry" or land["expected"] != "dry":
            raise ValueError("A shore approach must stop at its surveyed dry point")
        routes.append(route(
            f"{key}_wannsee_shore_approach", f"{label} Uferzugang", "walk",
            [start["position"], land["position"]], "dry_ground", "source_shore_approach",
            localityId="110000060607", districtId="06",
            waterCheckpoints=[shoreline[f"{key}_shore_edge"], shoreline[f"{key}_shore_wet"]],
        ))
    crossings = []
    for model in ("berlin_monbijou_sued", "berlin_monbijou_nord"):
        indices = [index for index, row in enumerate(bridge["checkpoints"]) if row.get("model") == model]
        if len(indices) != 3:
            raise ValueError(f"Three native deck checkpoints are required for {model}")
        crossings.append({
            "startIndex": indices[0], "endIndex": indices[-1], "reason": "bridge_deck",
            "model": model, "expectation": "native_roadway",
        })
    routes.append(route(
        "monbijou_bridges", "Beide Monbijoubrücken", "walk",
        [[point["x"], point["z"]] for point in bridge["checkpoints"]],
        "native_roadway", "native_deck_models_require_route_test", districtId="01",
        checkpoints=bridge["checkpoints"], criticalCrossings=crossings,
    ))
    roadway = {"model": str(PureWindowsPath(pilot["roadModelPath"])), "modelSha256": pilot["roadModelSha256"],
               "expectedHeight": pilot["roadwayHeight"], "parts": pilot["count"]}
    if placements:
        roadway["objects"] = placements
    routes.append(route(
        "spandauer_asphalt_pilot", pilot["street"], "drive", [pilot["roadBeginDayz"], pilot["roadEndDayz"]],
        "native_roadway", "placement_manifest_requires_native_test", districtId="01",
        roadway=roadway, osmWayId=pilot["osmWayId"],
    ))
    for data in connected_routes:
        if data["world"] != WORLD or data["osmSha256"] != coverage["osmSha256"]:
            raise ValueError("Connected road route source differs from the Berlin coverage snapshot")
        connected = data["route"]
        if connected["mode"] not in ("drive", "walk") or connected["expectation"] != "source_only":
            raise ValueError("A connected OSM route does not establish a native DayZ roadway")
        if polyline(connected["dayzPoints"]) != connected["dayzPoints"]:
            raise ValueError("Connected road route contains duplicate consecutive points")
        for item in connected["criticalCrossings"]:
            if not 0 <= item["startIndex"] < item["endIndex"] < len(connected["dayzPoints"]):
                raise ValueError("Connected road crossing is outside its route")
        routes.append(connected)
    if len({item["id"] for item in routes}) != len(routes):
        raise ValueError("Duplicate route labels")
    connections = {}
    if connector is not None:
        if connector["world"] != WORLD or connector["osmSha256"] != coverage["osmSha256"]:
            raise ValueError("Grade separation inventory differs from the route sources")
        connections = {
            "sourceWalkingComponents": connector["sourceWalkingComponentsOfCandidateNeighborhoods"],
            "requiresConstructionByKind": connector["structureCounts"],
        }
    return {
        "format": "berlin-native-route-manifest-1", "world": WORLD, "worldSize": WORLD_SIZE,
        "terrainSha256": terrain_sha, "osmSha256": coverage["osmSha256"],
        "attribution": coverage["osmAttribution"], "license": coverage["osmLicense"],
        "sourceWalksPerDistrict": dict(sorted(neighborhoods.items())), "connections": connections, "routes": routes,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("coverage", "shore", "bridge", "pilot", "terrain", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--connections", type=Path)
    parser.add_argument("--connected", type=Path, nargs="+", default=[])
    parser.add_argument("--road-poses", type=Path, help="Measured TB road objects text")
    parser.add_argument("--road-templates", type=Path, help="Matching TB template CSV")
    parser.add_argument("--object-spawner-out", type=Path, help="Output native mission terrain-placement layer JSON")
    args = parser.parse_args()
    try:
        pilot = read(args.pilot)
        if ((args.road_poses is None) != (args.road_templates is None)
                or args.object_spawner_out and not args.road_poses):
            raise ValueError("Road ObjectSpawner export requires both measured road poses and their templates")
        if args.object_spawner_out and args.out.resolve() == args.object_spawner_out.resolve():
            raise ValueError("Route and ObjectSpawner outputs need different paths")
        for path in (args.out, args.object_spawner_out):
            if path and (path.exists() or path.is_symlink()):
                raise FileExistsError(f"Existing route output: {path}")
        placements = None
        if args.road_poses:
            if pilot["roadModelSha256"] != ASPHALT_SHA:
                raise ValueError("ObjectSpawner export requires the native-calibrated stock asphalt model")
            placements = asphalt_runtime_poses(road_poses(pilot, args.road_poses, args.road_templates))
        manifest = build(read(args.coverage), read(args.shore), read(args.bridge), pilot,
                         digest(args.terrain), read(args.connections) if args.connections else None,
                         [read(item) for item in args.connected], placements)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8") as file:
            json.dump(manifest, file, ensure_ascii=False, separators=(",", ":"))
            file.write("\n")
        if args.object_spawner_out:
            args.object_spawner_out.parent.mkdir(parents=True, exist_ok=True)
            with args.object_spawner_out.open("x", encoding="utf-8") as file:
                json.dump({"Objects": placements}, file, ensure_ascii=False, indent=2)
                file.write("\n")
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.exit(1, f"Berlin routes failed: {error}\n")
    print(f"Prepared {len(manifest['routes'])} terrain-bound route definitions at {args.out}")


if __name__ == "__main__":
    main()
