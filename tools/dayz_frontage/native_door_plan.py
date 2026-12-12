"""Build a collision-checked DayZ door plan for a surveyed street-front house.

Reuses the existing Rust MLOD door exporter, instead of treating a closed
preview mesh as a usable game door. Do not claim engine acceptance here.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from shapely.affinity import rotate
from shapely.geometry import Polygon
from shapely.ops import unary_union

from dayz_arch_model import ID, ORIGIN, SURVEY_HASH, GeoFacade, load_manifest

WIDTH = 1.266     # verified dimension required by existing Rust MLOD door exporter
THICKNESS = .055
BOTTOM, TOP = .13, 2.21
OPEN_ANGLE = 90
STEP = .5
GAP = .013
MAX_UNSUPPORTED_SWEEP_M2 = .001  # numerical/mesh seam allowance, not a partial-floor exemption


def hash_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ground_roadway_coverage(road, floor_z, sweep):
    """Only horizontal triangles at the actual entry-floor elevation support the door."""
    if not math.isfinite(floor_z):
        raise ValueError("Invalid ground-floor elevation")
    # Validate connectivity before filtering by elevation. Python's negative
    # indices otherwise alias real vertices, and nonfinite heights can silently
    # hide broken triangles from the ground-floor support calculation.
    points = road["vertices"]
    if any(len(p) != 3 or any(type(c) not in (int, float) or not math.isfinite(c)
                              for c in p) for p in points):
        raise ValueError("Roadway vertex must have three finite coordinates")
    triangles = []
    for face in road["faces"]:
        if (len(face) != 3 or any(type(i) is not int or not 0 <= i < len(points)
                                  for i in face) or len(set(face)) != 3):
            raise ValueError("Roadway face must reference three distinct valid vertices")
        vertices = [points[i] for i in face]
        if all(abs(p[2] - floor_z) <= .001 for p in vertices):
            triangle = Polygon([p[:2] for p in vertices])
            if not triangle.is_valid or triangle.area <= 1e-9 or not triangle.exterior.is_ccw:
                raise ValueError("Ground Roadway triangle is degenerate or not upward-wound")
            triangles.append(triangle)
    return float(sweep.intersection(unary_union(triangles)).area)


def require_sweep_support(sweep, supported):
    area = float(sweep.area)
    if not math.isfinite(area) or area <= 0 or not math.isfinite(supported) or supported < 0 or supported > area + 1e-8:
        raise ValueError("Invalid Roadway sweep area")
    uncovered = max(0., area - supported)
    if uncovered > MAX_UNSUPPORTED_SWEEP_M2:
        raise ValueError(f"Opening door has unsupported swept floor: {uncovered:.6f}m2 of {area:.6f}m2")
    return uncovered


def conservative_door_sweep(leaf, origin, angle, step, padding):
    """Cover the continuous rotation, including the unsampled angular intervals."""
    if not all(math.isfinite(v) and v > 0 for v in (angle, step, padding)) or angle > 180:
        raise ValueError("Invalid door sweep parameters")
    intervals = math.ceil(angle / step)
    actual_step = angle / intervals
    radius = max(math.dist(origin, p) for p in leaf.exterior.coords)
    # Every intermediate point is within this chord distance of its nearest
    # sampled pose. Account for the inscribed polygon of the GEOS round buffer.
    unsampled = 2 * radius * math.sin(math.radians(actual_step) / 4)
    quad_segs = 12
    margin = padding * math.cos(math.pi / (4 * quad_segs)) - unsampled
    if margin <= 0:
        raise ValueError("Door sweep padding does not cover unsampled rotation")
    positions = [rotate(leaf, -i * actual_step, origin=origin) for i in range(intervals + 1)]
    return unary_union(positions).buffer(padding, quad_segs=quad_segs), unsampled, margin


def test_continuous_door_sweep():
    leaf = Polygon([(0, -THICKNESS/2), (0, THICKNESS/2),
                    (WIDTH, THICKNESS/2), (WIDTH, -THICKNESS/2)])
    for angle, step, padding in ((OPEN_ANGLE, STEP, GAP), (89., 2., .03)):
        sweep, unsampled, margin = conservative_door_sweep(leaf, (0, 0), angle, step, padding)
        if not (0 < unsampled < padding and margin > 0):
            raise AssertionError("Invalid continuous rotation bound")
        for i in range(1001):
            if not sweep.covers(rotate(leaf, -angle*i/1000, origin=(0, 0))):
                raise AssertionError(f"Door pose escaped conservative sweep: {i}")
    try:
        conservative_door_sweep(leaf, (0, 0), 90., 10., GAP)
    except ValueError:
        pass
    else:
        raise AssertionError("Unsafe coarse angular sampling was accepted")
    print("Continuous door sweep regression: 2002 poses and unsafe padding checked")


def test_ground_roadway_coverage():
    sweep = Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])
    vertices = [[x, y, z] for z in (.04, 3.2) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1))]
    vertices += [[0, 0, .04], [1, 0, .04], [1, 1, .2]]
    ground = [[0, 1, 2], [0, 2, 3]]
    upper = [[4, 5, 6], [4, 6, 7]]
    for faces, expected in ((ground, 1.), (upper, 0.), (ground[:1]+upper, .5), ([[8, 9, 10]], 0.)):
        actual = ground_roadway_coverage({"vertices": vertices, "faces": faces}, .04, sweep)
        if not math.isclose(actual, expected, abs_tol=1e-9):
            raise AssertionError(f"Door floor coverage {actual} != {expected}")
    # A large unsupported region used to pass the fixed 0.60 m2 threshold.
    for supported, expected in ((1., True), (.9995, True), (.75, False), (float("nan"), False), (1.01, False)):
        try:
            require_sweep_support(sweep, supported)
            accepted = True
        except ValueError:
            accepted = False
        if accepted != expected:
            raise AssertionError(f"Sweep support acceptance {supported}: {accepted} != {expected}")
    # A polygon union alone also accepts completely inverted triangles.
    # In east/north/up source coordinates, positive XY winding is upward.
    for faces in (([2, 1, 0], [3, 2, 0]), ([0, 1, 1],), ([0, 1, 2, 3],)):
        try:
            ground_roadway_coverage({"vertices": vertices, "faces": faces}, .04, sweep)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Invalid ground Roadway faces accepted: {faces}")
    # A negative index previously aliased vertex zero and fabricated valid
    # floor support. Invalid connectivity above the entry floor must also fail.
    for face in ([-len(vertices), 1, 2], [0, 1, len(vertices)],
                 [False, 1, 2], [0., 1, 2], [4, 5, 6, 7], [4, 5, 5]):
        try:
            ground_roadway_coverage({"vertices": vertices, "faces": [face]}, .04, sweep)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Invalid Roadway connectivity accepted: {face}")
    for invalid in ([0, 0, float("nan")], [0, float("inf"), .04], [0, 0], [0, 0, ".04"]):
        try:
            ground_roadway_coverage({"vertices": vertices + [invalid], "faces": ground}, .04, sweep)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Invalid Roadway vertex accepted: {invalid}")
    print("Ground Roadway coverage regression: 22 cases passed")


def collision_sweep_clearance(entry, sweep):
    """Measure 3D separation of the conservative swept prism from static prisms."""
    distances = []
    overlaps_door_height = False
    for polygon, limits in zip(entry["collisionComponents"], entry["collisionLimits"], strict=True):
        if (len(limits) != 2 or any(type(z) not in (int, float) or not math.isfinite(z)
                                    for z in limits) or limits[0] >= limits[1]):
            raise ValueError("Invalid source collision height interval")
        if (len(polygon) < 3 or any(len(p) != 2 or any(type(c) not in (int, float)
                or not math.isfinite(c) for c in p) for p in polygon)):
            raise ValueError("Invalid source collision footprint coordinates")
        part = Polygon(polygon)
        if not part.is_valid or not math.isfinite(part.area) or part.area <= 0:
            raise ValueError("Invalid source geometry obstacle")
        lo, hi = limits
        overlaps_door_height |= lo < TOP and hi > BOTTOM
        # The extruded footprints are Cartesian products of XY polygons and
        # vertical intervals. Their 3D distance is the hypotenuse of the two
        # independent gaps, including panels above and thresholds below the leaf.
        vertical_gap = max(0., lo - TOP, BOTTOM - hi)
        distances.append(math.hypot(sweep.distance(part), vertical_gap))
    if not overlaps_door_height:
        raise ValueError("Building has no Geometry LOD wall obstacles")
    min_distance = min(distances)
    if not math.isfinite(min_distance) or min_distance <= .009:
        raise ValueError(f"Door swing hits or approaches a static collision component: {min_distance:.4f}m")
    return min_distance


def test_collision_sweep_clearance():
    sweep = Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])
    clear = [[2, 0], [3, 0], [3, 1], [2, 1]]
    hit = [[.5, .5], [1.5, .5], [1.5, 1.5], [.5, 1.5]]
    def check(polygon, limits):
        return collision_sweep_clearance({
            "collisionComponents": [clear, polygon],
            "collisionLimits": [[0, 3], limits],
        }, sweep)
    diagonal = [[1.008, 0], [2, 0], [2, 1], [1.008, 1]]
    for polygon, limits, expected in (
        (hit, [3, 4], 3 - TOP),
        (hit, [TOP + .015, 3], .015),
        (hit, [-1, BOTTOM - .015], .015),
        (diagonal, [TOP + .008, 3], math.hypot(.008, .008)),
    ):
        if not math.isclose(check(polygon, limits), expected):
            raise AssertionError(f"Incorrect 3D door clearance: {polygon}, {limits}")
    for polygon, limits in (
        (hit, [TOP, 3]), (hit, [TOP + .005, 3]),
        (hit, [-1, BOTTOM]), (hit, [-1, BOTTOM - .005]),
        (hit, [0, 3]), (hit, [float("nan"), 3]),
        (hit, [0, float("inf")]), (hit, [3, 0]), (hit, [3, 3]),
        (hit, [False, 3]), (hit, [0]),
        ([[0, 0], [1, 1], [2, 2]], [3, 4]),
        ([[0, 0], [float("nan"), 1], [2, 0]], [3, 4]),
        ([[0, 0, 0], [1, 1, 0], [2, 0, 0]], [3, 4]),
        ([[0, 0], [1, 1], [0, 1], [1, 0]], [3, 4]),
    ):
        try:
            check(polygon, limits)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Invalid or obstructing wall accepted: {polygon}, {limits}")
    print("Door collision sweep regression: 19 cases passed")


def generate(pilot: Path, model: Path, config: Path) -> dict:
    report = json.loads((pilot / "result.json").read_text(encoding="utf-8"))
    native_file = model / "dayz-native-source.json"
    native = json.loads(native_file.read_text(encoding="utf-8"))
    entry, = native["buildings"]
    model_manifest_file = model / "native/manifest.json"
    exported = json.loads(model_manifest_file.read_text(encoding="utf-8"))
    native_manifest_entry, = exported["buildings"]
    expected_name = "berlin_debe01yyk00006af_exterior"
    if (report.get("selected_lo_d2_ids") != [ID]
            or report.get("geometry_sha256") != SURVEY_HASH
            or not report.get("address_verified")
            or entry["cityGmlId"] != ID
            or entry["name"] != expected_name
            or exported["sourceGeometrySha256"] != hash_file(native_file)
            or native_manifest_entry["cityGmlId"] != ID
            or native_manifest_entry["sha256"] != hash_file(model / "native" / native_manifest_entry["file"])):
        raise ValueError("Measured house, source P3D and native export manifest disagree")
    lods = native_manifest_entry["lods"]
    if not all(name in lods for name in ("Resolution 1", "Geometry", "Roadway", "View Geometry", "Fire Geometry")):
        raise ValueError("Missing essential native building LOD before door insertion")

    arch = load_manifest(config)
    door, = [op for op in arch["opening_features"] if op["kind"] == "door"]
    if (door["u1"] - door["u0"] < WIDTH + .12 or door["z0"] >= BOTTOM or
            door["z1"] < TOP + .15):
        raise ValueError("Surveyed front opening cannot accept the verified moving door")
    row, = [p for p in report["frontage_candidates"] if p["frontage_candidate"]]
    points = np.asarray(row["ground_utm"], dtype=float)
    front = points[5:10]
    f = GeoFacade(front)
    pivot_u = (door["u0"] + door["u1"] - WIDTH) / 2
    j = f.segment(pivot_u)
    axis = f.axes[j]
    outward = f.outward[j]
    pivot = f.point(pivot_u, -.16, BOTTOM)[:2]
    # DayZ converts east/north/up to east/up/north, which flips handedness.
    # Bohemia's moving convex slab requires this ordering (inward first).
    corners = [pivot+outward*THICKNESS/2,
               pivot-outward*THICKNESS/2,
               pivot+axis*WIDTH-outward*THICKNESS/2,
               pivot+axis*WIDTH+outward*THICKNESS/2]
    leaf = Polygon(corners)
    if not leaf.is_valid or leaf.area < .03:
        raise ValueError("Door panel has invalid planar geometry")

    hinge_origin = tuple(map(float, pivot))
    padded_sweep, unsampled, sweep_margin = conservative_door_sweep(
        leaf, hinge_origin, OPEN_ANGLE, STEP, GAP)
    min_distance = collision_sweep_clearance(entry, padded_sweep)

    road = entry["roadway"]
    if road["surface"].lower() != r"dz\surfaces\data\roadway\concrete_ext.paa":
        raise ValueError("Roadway uses an unapproved texture")
    floor_z = entry["interior"]["groundFloor"]["floor_top_m"]
    supported = ground_roadway_coverage(road, floor_z, padded_sweep)
    uncovered = require_sweep_support(padded_sweep, supported)

    # The game native exporter uses local east, north, up. The door hinge is
    # vertical and its sound and action points are separate memory selections.
    center_point = lambda u, d, z: [float(t) for t in f.point(u, d, z)]
    hinge_low = [float(pivot[0]), float(pivot[1]), BOTTOM]
    hinge_high = [float(pivot[0]), float(pivot[1]), TOP]
    result = {
        "version": 1,
        "id": ID,
        "name": entry["name"],
        "className": entry["className"],
        "nativeModelPath": entry["nativeModelPath"],
        "dayzXYZ": entry["dayzXYZ"],
        "tile": entry["tile"].lower(),
        "localAxisOrder": "east_north_up_m",
        "baseGeometrySha256": hash_file(native_file),
        "baseMlodSha256": native_manifest_entry["sha256"],
        "modelManifestSha256": hash_file(model_manifest_file),
        "selection": "door1",
        "bounds": [BOTTOM, TOP],
        "slabCornersHorizontal": [list(map(float, xy)) for xy in corners],
        "hinge": [hinge_low, hinge_high],
        "sound": center_point(pivot_u+WIDTH*.83, -.155, 1.18),
        "widget": center_point(pivot_u+WIDTH*.89, -.185, 1.2),
        "openRadians": math.pi / 2,
        "movingDoorTextures": [],
        "proof": {
            "widthM": WIDTH,
            "heightM": TOP-BOTTOM,
            "thicknessM": THICKNESS,
            "sweptWallClearanceM": round(min_distance, 6),
            "sweptFloorCoverageM2": round(supported, 5),
            "sweptFloorAreaM2": round(float(padded_sweep.area), 6),
            "sweptFloorUnsupportedM2": round(uncovered, 6),
            "conservativeSweepPaddingM": GAP,
            "swingSamplingDegrees": OPEN_ANGLE / math.ceil(OPEN_ANGLE / STEP),
            "maximumUnsampledDisplacementM": round(unsampled, 6),
            "continuousSweepPaddingMarginM": round(sweep_margin, 6),
            "nativeAnimationTested": False
        }
    }
    (model/"door-plan.json").write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    print(json.dumps({"door_source_ready": True, "sweep_clearance_m": result["proof"]["sweptWallClearanceM"],
                      "supported_floor_m2": result["proof"]["sweptFloorCoverageM2"],
                      "sweep_area_m2": result["proof"]["sweptFloorAreaM2"],
                      "unsupported_floor_m2": result["proof"]["sweptFloorUnsupportedM2"]}))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--asset-dir", type=Path, required=True)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, default=Path(__file__).with_name("sophienstrasse5_architecture.json"))
    args = parser.parse_args()
    test_ground_roadway_coverage()
    test_continuous_door_sweep()
    test_collision_sweep_clearance()
    generate(args.asset_dir, args.model_dir, args.manifest)


if __name__ == "__main__":
    main()
