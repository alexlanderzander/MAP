#!/usr/bin/env python3
"""Read the final editable Hüttenweg junction and measure the modeled road connections."""

import argparse
from math import floor
from mmap import ACCESS_READ, mmap
from pathlib import Path

from shapely import STRtree, union_all
from shapely.geometry import LineString, Point, Polygon, box

from compose_huettenweg_corridor import BLOCK, FRAME, NativeGround, bridge_mask, label
from package_catalog import file_sha256, read_json, write_json
from verify_city_wrp import objects, prefix_end, require

from prepare_huettenweg_crossing import BRIDGE, LOWER_AXIS, LOWER_ENDS, UPPER_AXES, UPPER_ENDS, axis, get_features, local_frame
from prepare_potsdamer_survey import triangle_height
from prepare_street_surfaces import read_exclusion_sources


def triangles(mesh, origin):
    e, n, h = origin
    points = [(e + x, n + y, h + z) for x, y, z in mesh["vertices"]]
    return [[points[i] for i in face] for face in mesh["faces"]]


def flat_faces(data):
    return [Polygon([xyz[:2] for xyz in group]) for group in data]


class RoadSurface:
    def __init__(self, faces):
        self.triangles = faces
        self.shapes = flat_faces(faces)
        self.index = STRtree(self.shapes)

    def height(self, point):
        at = Point(point)
        candidates = self.index.query(at.buffer(.00005), predicate="intersects")
        if len(candidates) == 0:
            return None
        chosen = min(candidates, key=lambda i: self.shapes[i].distance(at))
        face = self.triangles[chosen]
        return triangle_height([v[:2] for v in face], [v[2] for v in face], *point)


def endpoint_seams(routes, ordinary):
    positions = []
    for description, lane, frame, ends, crossing in routes:
        source_axis = frame.local(lane)
        for side, end in zip((-1, 1), (ends[0], ends[-1]), strict=True):
            for offset in (-2., 0., 2.):
                def point(station):
                    hit = source_axis.intersection(LineString([(station, -42.), (station, 42.)]))
                    require(hit.geom_type == "Point", f"No unique {description} footpoint at {station}")
                    return frame.world(station, hit.y + offset)

                contact = point(end)
                road_y, bridge_y = ordinary.height(contact), crossing.height(contact)
                require(road_y is not None and bridge_y is not None
                        and ordinary.height(point(end + .15 * side)) is not None
                        and crossing.height(point(end - .15 * side)) is not None,
                        f"One side of the surveyed roadway join is missing: {description}, {contact}")
                step = abs(road_y - bridge_y)
                require(step < .04, f"The surveyed roadway join has a {step:.4f} m step: {description}, {contact}")
                positions.append({"lane": description, "longitudinalStationM": end, "wheelOffsetM": offset,
                                  "utm": contact, "roadwayStepM": step, "remeshedRoadYnhnM": road_y,
                                  "newLayerYnhnM": bridge_y})
    return positions


def slip_ramp_probes(args, affected, source_axes, ordinary):
    result = []
    near = affected.buffer(8.)
    with NativeGround(args.base, FRAME) as old, NativeGround(args.world / "berlinfull.wrp", FRAME) as new:
        for key in (299701, 299702, 299703, 299704):
            lane = source_axes[f"c_strassenabschnitte.{key}"]
            previous = location = None
            old_peak = new_peak = delta = count = 0
            for meter in range(floor(lane.length)):
                at = lane.interpolate(meter)
                xy = at.coords[0]
                if not near.covers(at) or ordinary.height(xy) is None:
                    previous = None
                    continue
                before, after = old.height(*xy), new.height(*xy)
                delta = max(delta, before - after)
                if previous is not None:
                    grade = abs(after - previous[1]) * 100.
                    if grade > new_peak:
                        new_peak, location = grade, xy
                    old_peak = max(old_peak, abs(before - previous[0]) * 100.)
                previous = before, after
                count += 1
            result.append({"officialAxisId": key, "ordinaryRoadProbes": count,
                           "maximumOriginalTerrainGradePercent": old_peak, "maximumPatchedTerrainGradePercent": new_peak,
                           "largestTerrainCutOnAxisM": delta, "maximumGradeAtUtm": location})
    return result


def existing_anchors(base, affected, crossing):
    west, south, east, north = affected.bounds
    hits = []
    with base.open("rb") as file, mmap(file.fileno(), 0, access=ACCESS_READ) as wrp:
        for identifier, model, pose, _ in objects(wrp, prefix_end(wrp)):
            x, y = pose[9] + FRAME[0], pose[11] + FRAME[1]
            if west <= x <= east and south <= y <= north:
                at = Point(x, y)
                if affected.covers(at):
                    hits.append({"wrpId": identifier, "path": model, "utm": [x, y], "heightM": pose[10],
                                 "anchorOnCrossingRoad": crossing.covers(at)})
    return hits


def verify(args):
    receipt = args.world / "verified-world.json"
    world = read_json(receipt)
    replacements = args.world / "junction-replacement-mesh.json"
    require(world["format"] == "berlin-avus-huettenweg-editable-world-1" and world["patchedRoadBlock"] == label(BLOCK)
            and world["editableWrpSha256"] == file_sha256(args.world / "berlinfull.wrp")
            and world["sourceWrpSha256"] == file_sha256(args.base)
            and world["replacedRoadSourceMeshSha256"] == file_sha256(replacements), "Changed editable-world inputs")
    patch_path = args.bridge_source / "terrain-height-patch.json"
    require(world["terrainPatchSha256"] == file_sha256(patch_path), "Changed sparse terrain receipt")
    original = read_json(args.avus / "batch" / label(BLOCK) / "mesh.json")
    new = {tile["name"]: tile for tile in read_json(replacements)["tiles"]}
    retired = {row["model"] for row in world["modifiedRegularRoadModels"] if row["retired"]}
    tiles = [new.get(tile["name"], tile) for tile in original["tiles"] if tile["name"] not in retired]
    ordinary = RoadSurface([face for tile in tiles if tile["kind"] == "carriageway"
                            for face in triangles(tile, tile["originUtm"])])
    regular_shape = union_all([face for tile in tiles for face in flat_faces(triangles(tile, tile["originUtm"]))])
    bridge_files = [args.bridge_source / name for name in ("upper-bridge-geometry.json", "lower-underpass-geometry.json")]
    crossing_shape = union_all([bridge_mask(path) for path in bridge_files])
    surfaces = []
    for file in bridge_files:
        geometry = read_json(file)
        surfaces.append(RoadSurface(triangles(geometry["roadway"], geometry["originUtm"])))
    upper, lower = surfaces
    road_overlap = regular_shape.intersection(crossing_shape).area
    wet_source, _ = read_exclusion_sources(args.water, [])
    water_overlap = sum(regular_shape.intersection(shape).area for shape in wet_source if shape.intersects(regular_shape))
    require(road_overlap < .00002 and water_overlap < .000001, "Regular road triangles overlap the crossing or water")
    source_axes = get_features(args.avus / "detailnetz-region.json")
    footprint = get_features(args.avus / "alkis-structures.json")[BRIDGE]
    northeast, southwest = [axis(source_axes, ids) for ids in UPPER_AXES]
    underpass = axis(source_axes, LOWER_AXIS)
    avus_frame, lower_frame = [local_frame(footprint.centroid, route) for route in (northeast, underpass)]
    routes = [("A115 northeast", northeast, avus_frame, UPPER_ENDS[0], upper),
              ("A115 southwest", southwest, avus_frame, UPPER_ENDS[1], upper),
              ("Hüttenweg", underpass, lower_frame, LOWER_ENDS, lower)]
    points = endpoint_seams(routes, ordinary)
    areas = [box(e - 12, n - 12, e + 12, n + 12) for e, n in
             (row["utm"] for row in read_json(patch_path)["changedVertices"])]
    affected = union_all(areas)
    return {"format": "berlin-avus-huettenweg-junction-readback-1", "worldSha256": world["editableWrpSha256"],
            "worldProofSha256": file_sha256(receipt), "ordinaryRoadOverlapWithCrossingM2": road_overlap,
            "ordinaryRoadOverlapWithOfficialWaterM2": water_overlap, "surveyedWheelSeamReadback": points,
            "maximumRoadwayEndpointStepM": max(row["roadwayStepM"] for row in points),
            "slipRampNativeTerrainAudit": slip_ramp_probes(args, affected, source_axes, ordinary),
            "unmodifiedOriginalObjectsWithinPatchInfluence": existing_anchors(args.base, affected, crossing_shape)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("world", "base", "avus", "bridge-source", "water", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    proof = verify(args)
    require(not args.out.exists(), "Use a new proof file")
    write_json(args.out, proof)
    print(f"Verified {len(proof['surveyedWheelSeamReadback'])} actual road connections")


if __name__ == "__main__":
    main()
