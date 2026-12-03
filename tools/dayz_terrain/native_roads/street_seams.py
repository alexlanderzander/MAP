"""Measure road meshes at shared boundaries against their masked source footprints."""

from itertools import combinations

from shapely import LineString, union_all

from prepare_detailnetz import geometry_parts
from street_index import LAYERS

XY_EPS = 0.000001
HEIGHT_EPS = 0.000001
MAX_DOCUMENTED_SLIVER_M = 0.001
EDGE_AXIS = {"west": 0, "south": 1, "east": 0, "north": 1}
EDGE_ORDER = ("west", "south", "east", "north")


def trace(geometry, direction, fixed, minimum, maximum):
    endpoints = [(fixed, minimum), (fixed, maximum)]
    line = LineString(endpoints if direction == 0 else [point[::-1] for point in endpoints])
    return sorted([min(c[1 - direction] for c in part.coords), max(c[1 - direction] for c in part.coords)]
                  for part in geometry_parts(geometry.intersection(line), "LineString"))


def mesh_trace(points, faces, direction, fixed):
    on_edge = {i: (point[1 - direction], point[2]) for i, point in enumerate(points)
               if abs(point[direction] - fixed) <= XY_EPS}
    if len(on_edge) < 2:
        return
    for face in faces:
        for (start, za), (end, zb) in combinations(sorted(on_edge[i] for i in face if i in on_edge), 2):
            if end - start > XY_EPS:
                yield [start, end, za, zb]


def block_profiles(result, boundary_sources):
    bounds = result["boundsUtm"]
    profiles = {}
    for side, fixed in zip(EDGE_ORDER, bounds, strict=True):
        direction = EDGE_AXIS[side]
        first, last = bounds[1 - direction], bounds[3 - direction]
        side_profiles = {}
        for kind, _ in LAYERS:
            footprint, omitted = boundary_sources[kind]
            side_profiles[kind] = {
                "expected": trace(footprint, direction, fixed, first, last),
                "omitted": sorted(interval for face in omitted
                                  for interval in trace(face, direction, fixed, first, last)),
                "mesh": [],
            }
        profiles[side] = side_profiles
    for tile in result["tiles"]:
        e, n, h = tile["originUtm"]
        points = [(e + x, n + y, h + z) for x, y, z in tile["vertices"]]
        for side, fixed in zip(EDGE_ORDER, bounds, strict=True):
            direction = EDGE_AXIS[side]
            profiles[side][tile["kind"]]["mesh"].extend(mesh_trace(points, tile["faces"], direction, fixed))
    for group in profiles.values():
        for value in group.values():
            value["mesh"].sort()
    return profiles


def lengths(spans):
    return union_all([LineString(((span[0], 0), (span[1], 0))) for span in spans])


def height_at(segment, position):
    a, b, low, high = segment
    return low + (high - low) * ((position - a) / (b - a))


def compare_heights(first, second):
    i = j = 0
    maximum = 0.0
    while i < len(first) and j < len(second):
        a, b = first[i], second[j]
        begin, end = max(a[0], b[0]), min(a[1], b[1])
        if end > begin:
            maximum = max(maximum, abs(height_at(a, begin) - height_at(b, begin)),
                          abs(height_at(a, end) - height_at(b, end)))
        i += a[1] <= b[1]
        j += b[1] <= a[1]
    return maximum


def compare_profiles(first, second):
    results = {}
    for kind, _ in LAYERS:
        a, b = first[kind], second[kind]
        expected_a, expected_b = lengths(a["expected"]), lengths(b["expected"])
        mesh_a, mesh_b = lengths(a["mesh"]), lengths(b["mesh"])
        expected = expected_a.intersection(expected_b)
        shared = mesh_a.intersection(mesh_b)
        missing = expected.difference(shared).length
        unexplained = union_all([
            expected.difference(mesh_a).difference(lengths(a.get("omitted", ()))),
            expected.difference(mesh_b).difference(lengths(b.get("omitted", ()))),
        ]).length
        unexpected = mesh_a.difference(expected_a).length + mesh_b.difference(expected_b).length
        duplicate = max(0.0, sum(s[1] - s[0] for s in a["mesh"]) - mesh_a.length)
        duplicate += max(0.0, sum(s[1] - s[0] for s in b["mesh"]) - mesh_b.length)
        height = compare_heights(a["mesh"], b["mesh"])
        recorded = max(0.0, missing - unexplained)
        results[kind] = {"expectedSharedM": expected.length, "meshSharedM": shared.length,
                         "missingSharedM": missing, "additionalBoundaryM": unexpected,
                         "duplicateBoundaryM": duplicate,
                         "recordedTinyFragmentM": recorded, "unexplainedMissingM": unexplained,
                         "sourceSingleSidedM": expected_a.symmetric_difference(expected_b).length,
                         "maxHeightDifferenceM": height,
                         "passed": (max(unexplained, unexpected, duplicate) <= XY_EPS
                                    and recorded <= MAX_DOCUMENTED_SLIVER_M and height <= HEIGHT_EPS)}
    return results
