#!/usr/bin/env python3
"""Read the editable WRP transforms and MLOD surfaces at the completed local crossing."""

import argparse
from math import hypot, isclose
from mmap import ACCESS_READ, mmap
from pathlib import Path
from struct import unpack_from

import numpy as np
from shapely import STRtree, union_all
from shapely.geometry import LineString, Point, Polygon

from compose_fischerhuettenweg_corridor import BLOCK, FRAME, MODEL_ROOT, NativeGround, label
from package_catalog import file_sha256, read_json, require_new, write_json
from prepare_detailnetz import geometry_parts
from prepare_fischerhuettenweg_crossing import (AVUS_PLATE, LOWER_AXIS, LOWER_ENDS, UPPER_AXES, UPPER_ENDS,
                                               axis, get_features, local_frame, paved_trace)
from prepare_potsdamer_survey import triangle_height
from verify_city_wrp import IDENTITY, objects, prefix_end, require


def binary_lods(path, pose, *, include_visual=False):
    with path.open("rb") as file, mmap(file.fileno(), 0, access=ACCESS_READ) as data:
        require(data[:4] == b"MLOD", f"Expected editable MLOD: {path.name}")
        at = 12
        count = unpack_from("<I", data, 8)[0]
        require(0 < count <= 12, f"Unexpected LOD count: {path.name}")
        captured = {}
        for _ in range(count):
            code, _, _, points_n, normals_n, faces_n, _ = unpack_from("<4s6I", data, at)
            require(code == b"P3DM" and max(points_n, normals_n, faces_n) < 40000, f"Unsupported LOD: {path.name}")
            at += 28
            xyz = []
            for i in range(points_n):
                x, y, z = unpack_from("<3f", data, at + 16 * i)
                xyz.append((x + pose[9] + FRAME[0], z + pose[11] + FRAME[1], y + pose[10]))
            at += 16 * points_n + 12 * normals_n
            faces, textures = [], set()
            for _ in range(faces_n):
                n = unpack_from("<I", data, at)[0]
                require(n in (3, 4), f"Unsupported editable face: {path.name}")
                faces.append([xyz[unpack_from("<I", data, at + 4 + 16 * j)[0]] for j in range(n)])
                at += 72
                for field in range(2):
                    end = data.find(b"\0", at, at + 1024)
                    require(end >= at, f"Unterminated face property: {path.name}")
                    if field == 0:
                        textures.add(data[at:end].decode("ascii").lower().replace("/", "\\"))
                    at = end + 1
            require(data[at:at + 4] == b"TAGG", f"Unrecognized editable tag list: {path.name}")
            at += 4
            while True:
                end = data.find(b"\0", at + 1, at + 1024)
                require(end > at, f"Unterminated model tag: {path.name}")
                name = data[at + 1:end]
                size = unpack_from("<I", data, end + 1)[0]
                at = end + 5 + size
                if name == b"#EndOfFile#":
                    break
            resolution = unpack_from("<f", data, at)[0]
            if include_visual and isclose(resolution, 1.0, rel_tol=1e-7):
                captured["visual"] = faces
            elif isclose(resolution, 1e13, rel_tol=1e-7):
                captured["geometry"] = faces
            elif isclose(resolution, 3e15, rel_tol=1e-7):
                require(textures == {"dz\\surfaces\\data\\roadway\\concrete_ext.paa"}, f"Unexpected roadway texture: {path.name}")
                captured["roadway"] = faces
            at += 4
        require(at == len(data) and captured.get("roadway"), f"Unexpected MLOD extent or missing roadway: {path.name}")
        return captured


class Surface:
    def __init__(self, faces):
        self.triangles = []
        self.polygons = []
        for face in faces:
            for tri in (face[:3], face[::2] + [face[3]]) if len(face) == 4 else (face,):
                poly = Polygon([p[:2] for p in tri])
                if poly.area > 1e-9:
                    self.triangles.append(tri)
                    self.polygons.append(poly)
        self.tree = STRtree(self.polygons)

    def height(self, index, at):
        face = self.triangles[index]
        return triangle_height([point[:2] for point in face], [point[2] for point in face], *at)

    def contact(self, at, tolerance=.003):
        p = Point(at)
        candidates = self.tree.query(p.buffer(tolerance), predicate="intersects")
        require(len(candidates) > 0, f"No editable Roadway near {at}")
        index = min(candidates, key=lambda i: self.polygons[i].distance(p))
        return self.height(index, at), self.polygons[index].distance(p)


def stored_poses(world, watched):
    lookup = {}
    with world.open("rb") as file, mmap(file.fileno(), 0, access=ACCESS_READ) as wrp:
        for identifier, model, pose, _ in objects(wrp, prefix_end(wrp)):
            if model in watched:
                require(model not in lookup and pose[:9] == IDENTITY, f"Unexpected crossing transform {model}")
                lookup[model] = identifier, pose
    require(lookup.keys() == watched, "A crossing or adjacent road has no WRP anchor")
    return lookup


def native_surfaces(args, receipt, prior):
    keys = list(receipt["addedPlacements"])
    removed = {row["path"] for row in receipt["removedOrdinaryRoadObjects"]}
    old_mesh = read_json(args.avus / "batch" / label(BLOCK) / "mesh.json")
    ordinary = [f"{MODEL_ROOT}/streets/{tile['name']}.p3d" for tile in old_mesh["tiles"]]
    retained = set(ordinary).difference(removed)
    found = stored_poses(args.world / "berlinfull.wrp", retained | set(keys))
    layers, scope = {}, []
    for model, (identifier, pose) in found.items():
        if model in keys:
            original = receipt["addedPlacements"][model]
            require(original["wrpId"] == identifier and tuple(original["storedDayzXYZ"]) == pose[9:], f"Changed bridge WRP record {model}")
            source, expected = args.world, original["mlodSha256"]
        else:
            original = prior["addedPlacements"][model]
            require(original["wrpId"] == identifier and tuple(original["storedDayzXYZ"]) == pose[9:], f"Changed regular-road WRP record {model}")
            expected = receipt["roadAssetHashes"].get(model, original["mlodSha256"])
            source = args.world if model in receipt["roadAssetHashes"] else args.base
        path = source / "source-models" / model
        require(file_sha256(path) == expected, f"Changed editable model {model}")
        raw = binary_lods(path, pose)
        if model in keys:
            layers[Path(model).stem] = {kind: Surface(faces) for kind, faces in raw.items()}
        elif "carriageway" in model:
            scope.extend(raw["roadway"])
    return layers, Surface(scope)


def axis_point(frame, route, station, offset):
    local = route.intersection(LineString([(station, -32.), (station, 32.)]))
    require(local.geom_type == "Point", f"Missing verified route sample at {station} m")
    return frame.world(station, local.y + offset)


def connections(args, layers, ordinary):
    survey = get_features(args.survey / "cm_fahrbahn.json")
    axes = get_features(args.avus / "detailnetz-region.json")
    plate = get_features(args.avus / "alkis-structures.json")[AVUS_PLATE]
    ne, sw = [axis(axes, ids) for ids in UPPER_AXES]
    forest_axis = axis(axes, LOWER_AXIS)
    up, low = local_frame(plate.centroid, ne), local_frame(plate.centroid, forest_axis)
    trail = low.local(paved_trace(low, forest_axis, survey["cm_fahrbahn.33297"]))
    highway = layers["berlin_avus_fischerhuettenweg_bridge"]["roadway"]
    forest = layers["berlin_fischerhuettenweg_forest_path"]["roadway"]
    ties = layers["berlin_fischerhuettenweg_grade_ties"]["roadway"]
    evidence, routes, tie_routes = [], [], []

    def measure(name, point, first, second):
        y1, gap1 = first.contact(point)
        y2, gap2 = second.contact(point)
        diff = abs(y2 - y1)
        require(diff < .04 and gap1 + gap2 < .004, f"A placed MLOD roadway seam is open by {diff:.4f} m: {name}, {point}")
        evidence.append({"connection": name, "utm": point, "verticalStepM": diff, "planarGapUpperBoundM": gap1 + gap2})

    for title, route in (("northeast", ne), ("southwest", sw)):
        local = up.local(route)
        for off in (-1.75, 0., 1.75):
            measure(f"a115-{title}-outer-south", axis_point(up, local, -72., off), ordinary, ties)
            measure(f"a115-{title}-inner-south", axis_point(up, local, UPPER_ENDS[0], off), ties, highway)
            measure(f"a115-{title}-north", axis_point(up, local, UPPER_ENDS[-1], off), highway, ordinary)
            routes.append((f"a115-{title}", highway, [axis_point(up, local, i, off)
                          for i in np.linspace(UPPER_ENDS[0], UPPER_ENDS[-1], 201)]))
            tie_routes.append((f"a115-{title}-south-tie", ties, [axis_point(up, local, s, off)
                               for s in np.linspace(-72., UPPER_ENDS[0], 33)]))
    for off in (-1.35, 0., 1.35):
        west_t = low.point(*axis_point(low, trail, LOWER_ENDS[0], off))[1]
        east_t = low.point(*axis_point(low, trail, LOWER_ENDS[-1], off))[1]
        measure("forest-outer-west", low.world(-52., west_t), ordinary, ties)
        measure("forest-inner-west", low.world(LOWER_ENDS[0], west_t), ties, forest)
        measure("forest-inner-east", low.world(LOWER_ENDS[-1], east_t), forest, ties)
        measure("forest-outer-east", low.world(122., east_t), ties, ordinary)
        routes.append(("forest-under-both-bridges", forest, [axis_point(low, trail, i, off)
                       for i in np.linspace(LOWER_ENDS[0], LOWER_ENDS[-1], 313)]))
        tie_routes.append(("forest-west-tie", ties, [low.world(s, west_t)
                           for s in np.linspace(-52., LOWER_ENDS[0], 17)]))
        tie_routes.append(("forest-east-tie", ties, [low.world(s, east_t)
                           for s in np.linspace(LOWER_ENDS[-1], 122., 21)]))
    traces = [sample_grade(*route) for route in routes]
    require(max(row["maximumLengthwiseGradePercent"] for row in traces) < 8.1,
            "A placed crossing road exceeds its verified grade")
    return evidence, traces, [sample_grade(*route) for route in tie_routes]


def sample_grade(name, surface, points):
    levels = [surface.contact(point)[0] for point in points]
    grade = max(abs(a - b) / hypot(p[0] - q[0], p[1] - q[1]) for a, b, p, q in
                zip(levels[:-1], levels[1:], points[:-1], points[1:], strict=True))
    return {"route": name, "sampleCount": len(points), "maximumLengthwiseGradePercent": grade * 100.}


def overhead(above, below):
    minimum, covered, hits = float("inf"), 0., 0
    for i, face in enumerate(above.polygons):
        for j in below.tree.query(face, predicate="intersects"):
            for overlap in geometry_parts(face.intersection(below.polygons[j]), "Polygon"):
                covered += overlap.area
                for point in overlap.exterior.coords[:-1]:
                    minimum = min(minimum, above.height(i, point) - below.height(j, point))
                    hits += 1
    require(hits > 100 and minimum > 4., "A placed overhead collision obstructs the forest roadway")
    return {"minimumModelClearanceM": minimum, "testedIntersectionVertices": hits,
            "groundPlanOverlapAcrossAllSolidFacesM2": covered}


def ground_support(world, layers):
    evidence = {}
    with NativeGround(world, FRAME) as terrain:
        for model, values in layers.items():
            roadway, collision = values["roadway"], values["geometry"]
            minimum, hits = float("inf"), 0
            for i, face in enumerate(roadway.polygons):
                for cell in terrain.floor_parts(face, (0, 0, 0)):
                    for part in geometry_parts(cell, "Polygon"):
                        for point in part.exterior.coords[:-1]:
                            minimum = min(minimum, roadway.height(i, point) - terrain.height(*point))
                            hits += 1
            require(hits and minimum > .023, f"The placed roadway penetrates the 12 m terrain: {model}")
            row = {"testVertices": hits, "minimumRiseAboveTerrainM": minimum}
            if model.endswith("_grade_ties"):
                maximum = -float("inf")
                for face in roadway.polygons:
                    point = face.centroid
                    matches = collision.tree.query(point, predicate="intersects")
                    require(len(matches) > 0, "One supported tie has no closed geometry below its roadway")
                    bottom = min(collision.height(i, point.coords[0]) for i in matches)
                    maximum = max(maximum, bottom - terrain.height(*point.coords[0]))
                require(maximum < -.02, "A tie has a floating collision slab")
                row["highestSlabBottomRelativeToTerrainM"] = maximum
            evidence[model] = row
    return evidence


def verify(args):
    receipt = read_json(args.world / "verified-world.json")
    ordinary_receipt = args.base / "verified-world.json"
    prior = read_json(ordinary_receipt)
    world = args.world / "berlinfull.wrp"
    require(receipt["editableWrpSha256"] == file_sha256(world), "Changed Fischerhüttenweg WRP")
    if receipt["format"] == "berlin-charlottenburg-fischerhuettenweg-editable-world-1":
        scope_path = args.world / "terrain-equivalence-proof.json"
        scope = read_json(scope_path)
        require(receipt["scopedTerrainEquivalenceSha256"] == file_sha256(scope_path)
                and scope["newEditableWrpSha256"] == receipt["editableWrpSha256"]
                and receipt["ordinaryRoadPlacementProofSha256"] == file_sha256(ordinary_receipt),
                "The Charlottenburg crossing is not bound to the verified ordinary road placements")
    else:
        require(receipt["format"] == "berlin-avus-fischerhuettenweg-editable-world-1"
                and receipt["previousWorldProofSha256"] == file_sha256(ordinary_receipt), "Unexpected WRP predecessor")
    layers, ordinary = native_surfaces(args, receipt, prior)
    seams, traces, tie_traces = connections(args, layers, ordinary)
    forest = layers["berlin_fischerhuettenweg_forest_path"]["roadway"]
    return {"format": "berlin-fischerhuettenweg-native-placed-readback-1", "editableWrpSha256": receipt["editableWrpSha256"],
            "wrpProofSha256": file_sha256(args.world / "verified-world.json"), "actualMlodRoadwayJoins": seams,
            "maximumRoadwayEndpointStepM": max(row["verticalStepM"] for row in seams),
            "maximumPlanarGapUpperBoundM": max(row["planarGapUpperBoundM"] for row in seams), "physicalRouteProfiles": traces,
            "supportedTieProfiles": tie_traces,
            "upperHighwayForestClearance": overhead(layers["berlin_avus_fischerhuettenweg_bridge"]["geometry"], forest),
            "railwayForestClearance": overhead(layers["berlin_fischerhuettenweg_rail_span"]["geometry"], forest),
            "editableTerrainAndSlabSupport": ground_support(world, layers)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("world", "base", "avus", "survey", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    require_new(args.out)
    proof = verify(args)
    write_json(args.out, proof)
    print(f"Verified {len(proof['actualMlodRoadwayJoins'])} placed MLOD roadway connections")


if __name__ == "__main__":
    main()
