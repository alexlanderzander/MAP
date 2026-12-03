#!/usr/bin/env python3
"""Fit an original inward-opening door into a verified Berlin building."""

import argparse
import hashlib
import json
import math
from pathlib import Path

import shapely
from shapely import affinity
from shapely.geometry import Polygon

SOURCE_ID = "DEBE01YYK0002LSg"
HAUS_HUTH_ID = "DEBE01YYK0002LW7"
GEOMETRY_SHA = "f82f44822caa39c07d6e576287f19f7302ee1dfc47ec3d4577fc3c74f459d908"
MLOD_SHA = "f8b8cb113e132c622c775e8f9ca6b428f383e19c71e3a790defab2a3f1a7122a"
DOOR_NAME = "door1"
MAX_DEGREES = 90
THICKNESS = 0.055
MARGIN = 0.042
ANGLE_STEP = 0.5


def elevation(vertices, x, z):
    a, b, c = vertices
    cross = (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])
    if abs(cross) < 1e-10:
        raise ValueError("Degenerate source floor triangle")
    u = ((x - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (z - a[1])) / cross
    v = ((b[0] - a[0]) * (z - a[1]) - (x - a[0]) * (b[1] - a[1])) / cross
    return a[2] + u * (b[2] - a[2]) + v * (c[2] - a[2])


def highest_floor(roadway, envelope, threshold):
    values = [threshold]
    covered = []
    for face in roadway["faces"]:
        corners = [roadway["vertices"][i] for i in face]
        if len(corners) != 3:
            raise ValueError("Expected the verified triangular interior floor")
        intersection = envelope.intersection(Polygon([(x, z) for x, z, _ in corners]))
        if not intersection.is_empty:
            values.extend(elevation(corners, x, z) for x, z in shapely.get_coordinates(intersection))
            covered.append(intersection)
    if not covered:
        raise ValueError("The test door must swing over the existing building floor")
    return max(values), shapely.union_all(covered).area


def plan_for(building, geometry_sha=GEOMETRY_SHA, mlod_sha=MLOD_SHA):
    entry = building["interior"]["entrance"]
    x, z, threshold = entry["localXYZ"]
    nx, nz = entry["inwardXY"]
    if not math.isclose(math.hypot(nx, nz), 1.0, abs_tol=1e-8):
        raise ValueError("The verified entrance lacks a unit inward normal")
    ux, uz = -nz, nx
    width = entry["widthM"] - 2 * MARGIN
    h0 = (x - width / 2 * ux + 0.045 * nx, z - width / 2 * uz + 0.045 * nz)

    def horizontal(length, depth):
        return (h0[0] + ux * length + nx * depth, h0[1] + uz * length + nz * depth)

    corners = [horizontal(later, depth) for later, depth in (
        (0, -THICKNESS / 2), (0, THICKNESS / 2),
        (width, THICKNESS / 2), (width, -THICKNESS / 2),
    )]
    leaf = Polygon(corners)
    swing = [affinity.rotate(leaf, -step * ANGLE_STEP, origin=h0)
             for step in range(round(MAX_DEGREES / ANGLE_STEP) + 1)]
    # Between angular samples every point moves at most this much to its nearest sample.
    padding = math.hypot(width, THICKNESS / 2) * math.radians(ANGLE_STEP / 2)
    # Account for the polygonal approximation of the outward round buffer as well.
    padding /= math.cos(math.pi / 64)
    envelope = shapely.union_all(swing).buffer(padding, quad_segs=16)
    floor, supported = highest_floor(building["roadway"], envelope, threshold)
    bottom = math.ceil((floor + 0.030) * 10_000) / 10_000
    top = math.floor((threshold + entry["clearHeightM"] - 0.035) * 10_000) / 10_000
    if top - bottom < 1.95:
        raise ValueError("The existing terrain leaves insufficient clear door height")

    distances = []
    for i, (polygon, (lower, upper)) in enumerate(
        zip(building["collisionComponents"], building["collisionLimits"], strict=True)
    ):
        if lower < top and upper > bottom:
            obstacle = Polygon(polygon)
            if envelope.intersects(obstacle):
                raise ValueError(f"Door movement intersects original collision component {i + 1}")
            distances.append(envelope.distance(obstacle))
    if not distances:
        raise ValueError("The source entrance lacks nearby wall collision")

    # The widget is a separate point from the door's hinge and sound origin.
    def memory(point, height):
        return [*point, height]

    return {
        "version": 1,
        "id": building["cityGmlId"],
        "name": building["name"],
        "className": building["className"],
        "nativeModelPath": building["nativeModelPath"],
        "dayzXYZ": building["dayzXYZ"],
        "localAxisOrder": "east_north_up_m",
        "baseGeometrySha256": geometry_sha,
        "baseMlodSha256": mlod_sha,
        "selection": DOOR_NAME,
        "bounds": [bottom, top],
        "slabCornersHorizontal": corners,
        "hinge": [memory(h0, bottom), memory(h0, top)],
        "sound": memory(horizontal(width * 0.84, -0.035), bottom + 1.00),
        "widget": memory(horizontal(width * 0.88, -0.065), bottom + 1.04),
        "openRadians": math.radians(MAX_DEGREES),
        "proof": {
            "widthM": width,
            "heightM": top - bottom,
            "thicknessM": THICKNESS,
            "floorMinClearanceM": bottom - floor,
            "lintelMinClearanceM": threshold + entry["clearHeightM"] - top,
            "sweptWallClearanceM": min(distances),
            "sweptFloorCoverageM2": supported,
            "conservativeSweepPaddingM": padding,
            "swingSamplingDegrees": ANGLE_STEP,
            "nativeAnimationTested": False,
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("geometry", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--haus-huth-manifest", type=Path,
                        help="Rust MLOD export manifest for this exact Haus Huth geometry")
    options = parser.parse_args()
    try:
        data = options.geometry.read_bytes()
        geometry_sha = hashlib.sha256(data).hexdigest()
        buildings = json.loads(data)["buildings"]
        if options.haus_huth_manifest is not None:
            row, = [building for building in buildings if building["cityGmlId"] == HAUS_HUTH_ID]
            manifest_data = options.haus_huth_manifest.read_bytes()
            manifest = json.loads(manifest_data)
            if (manifest["format"] != "berlin-city-direct-mlod-1"
                    or manifest["sourceGeometrySha256"] != geometry_sha):
                raise ValueError("Haus Huth MLOD export belongs to a different geometry source")
            model, = [entry for entry in manifest["buildings"] if entry["cityGmlId"] == HAUS_HUTH_ID]
            if any(model[field] != row[field] for field in ("name", "className", "nativeModelPath", "dayzXYZ")):
                raise ValueError("Haus Huth MLOD export has a different identity or placement")
            plan = plan_for(row, geometry_sha, model["sha256"])
            plan["modelManifestSha256"] = hashlib.sha256(manifest_data).hexdigest()
        else:
            if geometry_sha != GEOMETRY_SHA:
                raise ValueError("Use the existing terrain-adapted Potsdamer geometry")
            row, = [building for building in buildings if building["cityGmlId"] == SOURCE_ID]
            plan = plan_for(row)
        with options.output.open("x", encoding="utf-8") as file:
            json.dump(plan, file, indent=2, allow_nan=False)
            file.write("\n")
        print(f"Prepared a {plan['proof']['widthM']:.3f} × {plan['proof']['heightM']:.3f} m original door")
    except (OSError, KeyError, ValueError) as error:
        parser.exit(1, f"Native door fixture: {error}\n")


if __name__ == "__main__":
    main()
