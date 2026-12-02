#!/usr/bin/env python3
"""Verify lake tile footprints and report approximate native terrain-boundary depths."""

import argparse
from collections import Counter
import csv
import json
import math
from pathlib import Path

import shapely
from shapely.geometry import LineString, Point, shape

from build_boundaries import ROOT
from build_coverage import json_file, lines
from build_wannsee_water import MODEL, MODEL_HALF_EXTENT, digest
from build_watershed import Frame, LakeSurvey, load_surveys, tile_outline


PROBE_OFFSETS = {
    "center": (0, 0), "north": (0, MODEL_HALF_EXTENT - 0.5), "east": (MODEL_HALF_EXTENT - 0.5, 0),
    "south": (0, 0.5 - MODEL_HALF_EXTENT), "west": (0.5 - MODEL_HALF_EXTENT, 0),
}


class TerrainSamples:
    def __init__(self, path, frame, selected, patched):
        indices = set()
        self.frame = frame
        self.patched = patched
        for x, z in selected:
            indices.update(self.vertices(x, z))
        self.original = frame.read_heights(path, indices)
        if any(self.original[key] != source for key, (source, _) in patched.items() if key in self.original):
            raise ValueError("Measured boundary heights do not match unmodified ASC values")

    def vertices(self, x, z):
        step = self.frame.step
        c, r = math.floor(x / step), math.floor(z / step)
        if not (0 <= c < self.frame.grid - 1 and 0 <= r < self.frame.grid - 1):
            raise ValueError("Water probe cannot be interpolated at the terrain bounds")
        for dr, dc in ((0, 0), (0, 1), (1, 0), (1, 1)):
            yield self.frame.data_index(c + dc, r + dr)

    def at(self, x, z):
        vertices = [self.patched[key][1] if key in self.patched else self.original[key] for key in self.vertices(x, z)]
        u, v = (x / self.frame.step) % 1, (z / self.frame.step) % 1
        a, b, c, d = vertices
        predicted = (a * (1 - u) + b * u) * (1 - v) + (c * (1 - u) + d * u) * v
        return predicted, min(vertices), max(vertices)


def lake_footprints(package):
    collection = json.loads((package / "water-geometry-epsg25833.geojson").read_text(encoding="utf-8"))
    water, gaps = {}, {}
    for feature in collection["features"]:
        data = feature["properties"]
        geometries = water if data["kind"] == "native_model_footprint" else gaps
        geometries[data["osmId"]] = shape(feature["geometry"])
    return water, gaps


def tile_samples(package, frame, covered):
    objects = json.loads((package / "water-runtime-overlays.json").read_text(encoding="utf-8"))["Objects"]
    samples = []
    for item in objects:
        x, y, z = item["pos"]
        outline = tile_outline(x + frame.west, z + frame.south)
        match = [key for key, geometry in covered.items() if geometry.covers(outline)]
        if len(match) != 1 or item["name"] != MODEL or item["scale"] != 1 or item["ypr"] != [0, 0, 0]:
            raise ValueError(f"{item}: tile leaves verified model footprint or differs from measured model")
        samples.append((match[0], (x, y, z), {key: (x + dx, z + dz) for key, (dx, dz) in PROBE_OFFSETS.items()}))
    return samples


def shore_samples(package):
    plan = json.loads((package / "WaterWalkAndSwimPlan.json").read_text(encoding="utf-8"))
    paths = []
    for route in plan["shoreRoutes"]:
        if route["status"] != "needs_native_walk_and_swim":
            continue
        cut = LineString([route["dryPoint"], route["mappedShore"], route["firstWetProbe"]])
        samples = []
        for distance in sorted(set(range(0, math.ceil(cut.length), 2)) | {cut.length}):
            point = cut.interpolate(distance)
            samples.append((point.x, point.y))
        paths.append((route, samples))
    return paths


def load_patches(package):
    patched = {}
    with (package / "height-patches.csv").open(newline="", encoding="ascii") as stream:
        for row in csv.DictReader(stream):
            key = int(row["row"]), int(row["column"])
            source, target = float(row["sourceHeight"]), float(row["targetHeight"])
            if key in patched or not target < source:
                raise ValueError(f"Duplicated or raised water terrain vertex {key}")
            patched[key] = source, target
    return patched


def shoreline_report(body, geometry, gap, frame):
    outline = shapely.union_all([geometry, gap])
    missing = outline.boundary.difference(geometry.buffer(frame.step))
    representative = sorted(lines(missing), key=lambda path: path.length, reverse=True)[:12]
    return {
        "osmId": body, "mappedShorelineMeters": round(outline.boundary.length, 2),
        "mappedShorelineMoreThanOneTerrainCellFromWaterModelMeters": round(missing.length, 2),
        "uncoveredAreaM2": round(gap.area, 2),
        "largestUncoveredShorelineSegments": [
            {"lengthMeters": round(path.length, 2), "controlPointDayz": frame.dayz_position(path.interpolate(0.5, normalized=True))}
            for path in representative
        ],
    }


def depth_reading(x, z, y, survey, terrain, water):
    point = Point(x + terrain.frame.west, z + terrain.frame.south)
    estimated, low, high = terrain.at(x, z)
    model = water.covers(point)
    return {
        "position": [round(x, 3), round(z, 3)], "inWaterModelFootprint": model,
        "depthSurveyLowerMeters": survey.depth(point.x, point.y),
        "approxGroundMeters": round(estimated, 3),
        "approxWaterDepthMeters": round(max(0, y - estimated), 3) if model else 0,
        "waterDepthFromTerrainVertexRangeMeters": [round(max(0, y - high), 3), round(max(0, y - low), 3)]
        if model else [0, 0],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("package", "heightmap", "depth", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    frame = Frame(json.loads((ROOT / "DataSources/berlin_dayz_area.json").read_text(encoding="utf-8")))
    manifest = json.loads((args.package / "manifest.json").read_text(encoding="utf-8"))
    if digest(args.heightmap) != manifest["sourceHeightSha256"] or digest(args.depth) != manifest["depthSourceSha256"]:
        raise ValueError("Bed or survey data does not match the exact native overlay plan")
    wet, gaps = lake_footprints(args.package)
    depth_bands = load_surveys(args.depth)
    surveys = {key: LakeSurvey(shapely.union_all([wet[key], gaps[key]]), depth_bands) for key in wet}
    for key, geometry in wet.items():
        if geometry.difference(surveys[key].surveyed).area > 1e-6:
            raise ValueError("A stock native tile extends beyond a measured depth outline")
    tiles = tile_samples(args.package, frame, wet)
    shores = shore_samples(args.package)
    selected = [point for _, _, data in tiles for point in data.values()]
    selected.extend(point for _, profile in shores for point in profile)
    patched = load_patches(args.package)
    if len(tiles) != manifest["waterObjectCount"] or len(patched) != manifest["heightPatchCount"]:
        raise ValueError("Tile or bed count does not match its provenance manifest")
    terrain = TerrainSamples(args.heightmap, frame, selected, patched)
    records = []
    depth_summary = Counter()
    for key, origin, readings in tiles:
        _, y, _ = origin
        data = {field: depth_reading(x, z, y, surveys[key], terrain, wet[key]) for field, (x, z) in readings.items()}
        depth_summary[(key, "centersAtLeast1p5m")] += data["center"]["approxWaterDepthMeters"] >= 1.5
        depth_summary[(key, "centers")] += 1
        for field in ("east", "west", "north", "south"):
            depth_summary[(key, "positiveEdges")] += data[field]["approxWaterDepthMeters"] > 0
        records.append({"osmId": key, "objectPosition": origin, "depthProbes": data})
    route_profiles = []
    for route, samples in shores:
        key = route["osmId"]
        profile = [depth_reading(x, z, route["poolStage"], surveys[key], terrain, wet[key]) for x, z in samples]
        profile_has_shallows = any(0.1 <= probe["approxWaterDepthMeters"] < 1.5 for probe in profile)
        route_profiles.append({**route, "approximateShoreProfile": profile, "shallowsAtSampleSpacing": profile_has_shallows})

    with args.out.open("x", encoding="utf-8") as output:
        json.dump({
            "world": manifest["world"], "heightSourceSha256": manifest["sourceHeightSha256"],
            "status": "source_interpolation_only_requires_native_swim_test",
            "tiles": records, "shoreRoutes": route_profiles,
            "shoreGeometry": [shoreline_report(key, geometry, gaps[key], frame) for key, geometry in wet.items()],
            "depthSummary": {key: {metric: depth_summary[key, metric] for metric in ("centers", "centersAtLeast1p5m", "positiveEdges")} for key in wet},
        }, output, ensure_ascii=False, indent=2)
        output.write("\n")
    print(f"Verified {len(tiles)} native stock footprints and {len(selected)} model-edge and shore terrain samples")


if __name__ == "__main__":
    main()
