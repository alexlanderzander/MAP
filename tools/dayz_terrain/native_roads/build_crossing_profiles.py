#!/usr/bin/env python3
"""Survey tagged crossings and their approaches on the Berlin driving route."""

import argparse
from bisect import bisect_left, bisect_right
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path

import osmium
import shapefile

from build_routes import WORLD, WORLD_SIZE, digest, read, route as native_route


TAG_KEYS = ("bridge", "tunnel", "ford", "covered", "layer", "lanes", "width", "oneway", "maxheight")


class CrossingTags(osmium.SimpleHandler):
    def __init__(self, ids):
        super().__init__()
        self.ids = ids
        self.by_id = {}

    def way(self, way):
        way_id = str(way.id)
        if way_id in self.ids:
            self.by_id[way_id] = {key: way.tags[key] for key in TAG_KEYS if key in way.tags}


def stations(points):
    chainage = [0.0]
    for left, right in zip(points, points[1:]):
        difference = math.dist(left, right)
        if difference == 0:
            raise ValueError("Crossing route contains duplicate consecutive points")
        chainage.append(chainage[-1] + difference)
    return chainage


def coordinates(points, chainage, station):
    index = min(bisect_right(chainage, station) - 1, len(points) - 2)
    portion = (station - chainage[index]) / (chainage[index + 1] - chainage[index])
    return tuple(left + (right - left) * portion for left, right in zip(points[index], points[index + 1]))


def samples(points, chainage, start, end):
    start, end = chainage[start], chainage[end]
    stations_to_sample = {start + offset for offset in (-25, -15, -5)}
    stations_to_sample.update(end + offset for offset in (5, 15, 25))
    span_count = max(2, math.ceil((end - start) / 4))
    stations_to_sample.update(start + (end - start) * index / span_count for index in range(1, span_count))
    low, high = bisect_left(chainage, start - 25), bisect_right(chainage, end + 25)
    stations_to_sample.update(chainage[low:high])
    return [
        (station, "approach" if station < start else "departure" if station > end else "structure",
         coordinates(points, chainage, station))
        for station in sorted(stations_to_sample) if 0 <= station <= chainage[-1]
    ]


def terrain_heights(path, points):
    required = defaultdict(set)
    point_cells = {}
    with path.open("rb") as stream:
        hashed = hashlib.sha256()
        header = {}
        for _ in range(6):
            line = next(stream)
            hashed.update(line)
            key, value = line.split()
            header[key.lower()] = float(value)
        count = int(header[b"ncols"])
        step = header[b"cellsize"]
        if header[b"nrows"] != count or count * step != WORLD_SIZE:
            raise ValueError("Height grid does not match the Berlin terrain size")
        for point in points:
            x, z = point
            column, row = x / step - 0.5, count - z / step - 0.5
            i, j = math.floor(column), math.floor(row)
            if not (0 <= i < count - 1 and 0 <= j < count - 1):
                raise ValueError(f"Crossing outside the height grid: {point}")
            required[j].update((i, i + 1))
            required[j + 1].update((i, i + 1))
            point_cells[point] = (i, j, column - i, row - j)
        heights = {}
        for index, line in enumerate(stream):
            hashed.update(line)
            if index not in required:
                continue
            cells = line.split()
            heights[index] = {}
            for column in required[index]:
                value = float(cells[column])
                if not math.isfinite(value) or value == header[b"nodata_value"]:
                    raise ValueError(f"No valid ground height at ASC cell {column},{index}")
                heights[index][column] = value
        if len(heights) != len(required):
            raise ValueError("Height grid ended before all profiled crossing approaches")

    result = {}
    for point, (i, j, x, z) in point_cells.items():
        a, b = heights[j][i], heights[j][i + 1]
        c, d = heights[j + 1][i], heights[j + 1][i + 1]
        result[point] = (a * (1 - x) + b * x) * (1 - z) + (c * (1 - x) + d * x) * z
    return result, hashed.hexdigest()


def build(connected, osm, reviewed_roads, heightmap):
    if connected["world"] != WORLD or digest(osm) != connected["osmSha256"]:
        raise ValueError("Connected road and crossing survey use different OSM snapshots")
    route = connected["route"]
    if route["mode"] != "drive":
        raise ValueError("Crossing profiles require the driving route")
    points = route["dayzPoints"]
    chainage = stations(points)
    crossings = route["criticalCrossings"]
    ids = {crossing["osmWayId"] for crossing in crossings}
    tags = CrossingTags(ids)
    tags.apply_file(osm)
    with shapefile.Reader(str(reviewed_roads)) as source:
        fields = ["OSM_ID", "WIDTH_M", "WIDTH_SRC", "REVIEW"]
        metadata = {record["OSM_ID"]: record.as_dict() for record in source.iterRecords(fields=fields)
                    if record["OSM_ID"] in ids}
    if not ids <= tags.by_id.keys() or not ids <= metadata.keys():
        raise ValueError("A grade-separated crossing is missing from the source snapshot or reviewed network")

    surveys = [samples(points, chainage, crossing["startIndex"], crossing["endIndex"]) for crossing in crossings]
    ground, height_sha = terrain_heights(heightmap, {point for survey in surveys for _, _, point in survey})
    profiles = []
    for crossing, survey in zip(crossings, surveys):
        key = crossing["osmWayId"]
        start, end = crossing["startIndex"], crossing["endIndex"]
        case = {
            "bridge": "native_drive_deck_and_approaches",
            "building_passage": "check_building_opening_at_road_level",
        }.get(tags.by_id[key].get("tunnel", crossing["reason"]), "check_grade_separation")
        profiles.append(crossing | {
            "sourceTags": tags.by_id[key],
            "sourceWidthMeters": metadata[key]["WIDTH_M"],
            "sourceWidthMethod": metadata[key]["WIDTH_SRC"],
            "startStationMeters": round(chainage[start], 3),
            "lengthMeters": round(chainage[end] - chainage[start], 3),
            "centerline": points[start:end + 1],
            "approachAndGround": [
                {"stationMeters": round(station, 3), "role": role,
                 "dayzPoint": [round(value, 3) for value in point],
                 "sourceGroundYMeters": round(ground[point], 3)}
                for station, role, point in survey
            ],
            "nativeTest": case,
        })
    return {
        "world": WORLD, "routeId": route["id"], "sourceOsmSha256": connected["osmSha256"],
        "sourceHeightSha256": height_sha, "status": "source_grade_separations_require_native_test",
        "attribution": "© OpenStreetMap contributors, ODbL 1.0", "crossings": profiles,
    }


def native_probe(profile):
    routes = []
    for crossing in profile["crossings"]:
        samples = crossing["approachAndGround"]
        structure = [sample["dayzPoint"] for sample in samples if sample["role"] == "structure"]
        envelope = [sample["dayzPoint"] for sample in samples]
        for segment, points in (("span", structure), ("approaches", envelope)):
            routes.append(native_route(
                f"crossing_{crossing['osmWayId']}_{segment}", crossing["label"], "drive", points,
                "source_only", "native_test_required", osmWayId=crossing["osmWayId"],
                sourceStructure=crossing["sourceTags"],
            ))
    return {"world": WORLD, "routes": routes}


def write(path, content):
    with path.open("x", encoding="utf-8") as file:
        json.dump(content, file, ensure_ascii=False, indent=2)
        file.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe-out", type=Path)
    for option in ("route", "osm", "reviewed-roads", "heightmap", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    result = build(read(args.route), args.osm, args.reviewed_roads, args.heightmap)
    write(args.out, result)
    if args.probe_out:
        write(args.probe_out, native_probe(result))


if __name__ == "__main__":
    main()
