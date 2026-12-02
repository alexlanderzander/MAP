#!/usr/bin/env python3
"""Fit surveyed inland water and its bed into the native BerlinFull frame."""

import argparse
from collections import defaultdict
import csv
import json
import math
from pathlib import Path
import sqlite3

import shapely
from shapely import affinity
from shapely.geometry import LineString, Point, box, mapping, shape

from build_boundaries import ALKIS_LICENSE, CRS, ROOT
from build_coverage import json_file, lines
from build_wannsee_probes import ATTRIBUTION, named_shapes
from build_wannsee_water import BATHYMETRY_SOURCE, MODEL, MODEL_HALF_EXTENT, MODEL_SHA256, digest


MODEL_TEMPLATE = "BerlinSurveyedLake"
# The checked 52 m native surface overlaps its neighbor by four metres.
TILE_SPACING = 48
MIN_NEW_BED_POINTS = 4
MIN_SWIM_DEPTH = 1.5


def source_depth(value):
    return None if value is None or value == "" else float(str(value).replace(",", "."))


def load_surveys(path):
    if path.suffix.casefold() == ".gpkg":
        with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
            columns = db.execute("SELECT table_name, column_name, srs_id FROM gpkg_geometry_columns").fetchall()
            if columns != [("morphologie_gewaesser_pol", "geom", 25833)]:
                raise ValueError(f"{path}: unexpected projection or bathymetry layer")
            return [(f"morphologie_gewaesser_pol.{key}", source_depth(depth), gpkg_geometry(data))
                    for key, depth, data in db.execute("SELECT elemid, tiefe, geom FROM morphologie_gewaesser_pol")]
    collection = json.loads(path.read_text(encoding="utf-8"))
    if collection["type"] != "FeatureCollection" or collection["crs"]["properties"]["name"] != CRS:
        raise ValueError(f"{path}: expected depth-band polygons in EPSG:25833")
    if collection["numberMatched"] != len(collection["features"]):
        raise ValueError(f"{path}: incomplete WFS depth-band response")
    return [(record["id"], source_depth(record["properties"]["tiefe"]), shape(record["geometry"]))
            for record in collection["features"]]


def gpkg_geometry(data):
    if len(data) < 8 or data[:3] != b"GP\0":
        raise ValueError("Invalid GeoPackage polygon header")
    envelope = (data[3] >> 1) & 7
    sizes = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}
    if envelope not in sizes or data[3] & 16:
        raise ValueError("Empty or unsupported GeoPackage geometry")
    return shapely.from_wkb(data[8 + sizes[envelope]:])


class LakeSurvey:
    def __init__(self, layer, surveys):
        self.layer = layer
        self.bands = []
        for key, depth, polygon in surveys:
            if depth is None or not polygon.intersects(layer):
                continue
            if not polygon.is_valid or not math.isfinite(depth) or depth < 0:
                raise ValueError(f"Invalid measured lake band {key}")
            clipped = polygon.intersection(layer)
            if clipped.area:
                self.bands.append((key, depth, clipped))
        if not self.bands:
            raise ValueError("Selected lake has no measured depth within its mapped shoreline")
        self.polygons = [band[2] for band in self.bands]
        self.index = shapely.STRtree(self.polygons)
        self.surveyed = shapely.union_all(self.polygons)
        shapely.prepare(self.layer)
        shapely.prepare(self.surveyed)

    def depth(self, x, z):
        indices = self.index.query(Point(x, z), predicate="covered_by")
        # A shoreline or depth-band boundary can touch more than one polygon.
        return min((self.bands[index][1] for index in indices), default=None)


class Frame:
    def __init__(self, data):
        self.grid = data["terrainGrid"]
        self.step = data["cellMeters"]
        self.west, self.south = data["bbox"][:2]
        self.east, self.north = data["terrainBuilderOrigin"]
        self.size = self.step * self.grid
        if self.step != 12 or TILE_SPACING % self.step:
            raise ValueError("Stock lake placement expects BerlinFull's 12 m terrain grid")

    def world_position(self, col, south_row):
        return self.west + col * self.step, self.south + south_row * self.step

    def data_index(self, col, south_row):
        return self.grid - 1 - south_row, col

    def dayz_position(self, point):
        return [round(point.x - self.west, 3), round(point.y - self.south, 3)]

    def read_heights(self, path, positions):
        wanted = defaultdict(list)
        for row, col in positions:
            wanted[row].append(col)
        heights = {}
        with path.open(encoding="ascii") as source:
            headers = dict(next(source).split() for _ in range(6))
            if [float(headers[key]) for key in ("ncols", "nrows", "xllcorner", "yllcorner", "cellsize")] != [
                self.grid, self.grid, self.east, self.north, self.step
            ]:
                raise ValueError(f"{path}: input height grid does not match BerlinFull")
            for row, line in enumerate(source):
                if row not in wanted:
                    continue
                values = line.split()
                if len(values) != self.grid:
                    raise ValueError(f"{path}: bad ASC row {row}")
                for col in wanted[row]:
                    height = float(values[col])
                    if not math.isfinite(height) or height == float(headers["NODATA_value"]):
                        raise ValueError(f"{path}: missing ASC value {row},{col}")
                    heights[row, col] = height
        if len(heights) != len(positions):
            raise ValueError(f"{path}: missing selected ASC values")
        return heights


def tile_outline(x, z):
    return box(x - MODEL_HALF_EXTENT, z - MODEL_HALF_EXTENT,
               x + MODEL_HALF_EXTENT, z + MODEL_HALF_EXTENT)


def lake_candidates(lake, frame, stage):
    west, south, east, north = lake.layer.bounds
    columns = range(math.ceil((west - frame.west + MODEL_HALF_EXTENT) / frame.step),
                    math.floor((east - frame.west - MODEL_HALF_EXTENT) / frame.step) + 1)
    north_rows = range(math.ceil((south - frame.south + MODEL_HALF_EXTENT) / frame.step),
                       math.floor((north - frame.south - MODEL_HALF_EXTENT) / frame.step) + 1)
    cells = {}
    candidates = {}
    radius = MODEL_HALF_EXTENT // frame.step
    for row in north_rows:
        for column in columns:
            x, z = frame.world_position(column, row)
            outline = tile_outline(x, z)
            if not lake.layer.covers(outline) or not lake.surveyed.covers(outline):
                continue
            patch_keys = set()
            for v_row in range(row - radius, row + radius + 1):
                for v_col in range(column - radius, column + radius + 1):
                    key = frame.data_index(v_col, v_row)
                    if key not in cells:
                        depth = lake.depth(*frame.world_position(v_col, v_row))
                        cells[key] = round(stage - depth, 3) if depth is not None and depth > 0 else None
                    if cells[key] is not None:
                        patch_keys.add(key)
            if patch_keys:
                candidates[column, row] = patch_keys
    if not candidates:
        raise ValueError("No complete native 52 m model fits inside measured lake boundaries")
    return candidates, {key: value for key, value in cells.items() if value is not None}


def select_tiles(candidates, allowed_bed, frame, spacing=TILE_SPACING, min_new=MIN_NEW_BED_POINTS):
    stride = spacing // frame.step
    # Evaluate a finite set of grid phases to reduce missed shore patches.
    by_phase = defaultdict(list)
    for center, cells in candidates.items():
        if cells & allowed_bed:
            by_phase[center[0] % stride, center[1] % stride].append(center)
    if not by_phase:
        raise ValueError("No candidate model has a measured bed edit in the actual heightmap")
    _, seeds = max(by_phase.items(), key=lambda entry: (len(entry[1]), tuple(-v for v in entry[0])))
    active = set(seeds)
    covered = set().union(*(candidates[center] for center in active))
    # Shift edge pieces by one or more sample steps to fill usable missed coverage.
    remaining = sorted(candidates.keys() - active, key=lambda center: (
        -len((candidates[center] & allowed_bed) - covered), center,
    ))
    for center in remaining:
        cells = candidates[center] & allowed_bed
        if len(cells - covered) >= min_new and cells & covered:
            active.add(center)
            covered.update(cells)
    return sorted(active), covered & allowed_bed


def emit_probes(lakes, source_plan, frame):
    probes = []
    routes = []
    for item in lakes:
        key, lake, selected, stage = item["key"], item["survey"], item["models"], item["stage"]
        prefix = item["role"] + "_"
        observed_source = {probe["id"].removeprefix(prefix): probe for probe in source_plan or []
                           if probe["id"].startswith(prefix)}
        by_center = set(selected)
        footprints = [tile_outline(*frame.world_position(*center)) for center in selected]
        paved = shapely.union_all(footprints)

        def append(role, point, expected):
            depth = lake.depth(point.x, point.y) if paved.covers(point) else None
            probes.append({
                "id": prefix + role, "osmId": key, "position": frame.dayz_position(point),
                "class": expected, "sourceDepthLowerMeters": depth,
            })

        center = max(selected, key=lambda center: (
            lake.depth(*frame.world_position(*center)) or 0, tuple(-v for v in center),
        ))
        append("deep", Point(*frame.world_position(*center)), "swim")
        stride = TILE_SPACING // frame.step
        seam = next(((a, (a[0] + stride, a[1])) for a in selected
                     if (a[0] + stride, a[1]) in by_center
                     and min(lake.depth(*frame.world_position(*a)) or 0,
                             lake.depth(*frame.world_position(a[0] + stride, a[1])) or 0) >= MIN_SWIM_DEPTH), None)
        if seam:
            a, b = [frame.world_position(*point) for point in seam]
            midpoint = (a[0] + b[0]) / 2
            append("seam_before", Point(midpoint - 3, a[1]), "swim")
            append("seam_center", Point(midpoint, a[1]), "swim")
            append("seam_after", Point(midpoint + 3, a[1]), "swim")

        if {"shore_dry", "shore_edge", "shore_wet"}.issubset(observed_source):
            def projected(name):
                x, z = observed_source[name]["position"]
                return Point(x + frame.west, z + frame.south)
            dry, edge, wet = map(projected, ("shore_dry", "shore_edge", "shore_wet"))
            append("shore_outside", dry, "dry")
            if paved.covers(dry):
                raise ValueError("A native water model overlaps a documented dry shoreline control")
            # Continue the known measured cross-shore transect into the lake, rather than picking
            # a green-looking point on an unrelated shoreline.
            dist = edge.distance(wet)
            endpoint = Point(edge.x + (wet.x - edge.x) * 70 / dist, edge.y + (wet.y - edge.y) * 70 / dist)
            profile = LineString([dry, edge, endpoint])
            covered = sorted(lines(profile.intersection(paved)), key=lambda segment: profile.project(Point(segment.coords[0])))
            supported = [(segment, segment.interpolate(min(segment.length, 2))) for segment in covered if segment.length >= 5]
            if supported:
                segment, point = supported[0]
                start = Point(segment.coords[0])
                depth = lake.depth(point.x, point.y)
                append("shore_first_wet", point, "wade" if (depth or 0) < MIN_SWIM_DEPTH else "swim")
                routes.append({
                    "osmId": key, "status": "needs_native_walk_and_swim",
                    "dryPoint": frame.dayz_position(dry), "mappedShore": frame.dayz_position(edge),
                    "firstWetProbe": frame.dayz_position(point),
                    "gapFromMappedShoreMeters": round(edge.distance(start), 3),
                    "sourceBathymetryDepthMeters": depth, "poolStage": stage,
                })
            else:
                routes.append({"osmId": key, "status": "requires_shore_geometry", "dryPoint": frame.dayz_position(dry),
                               "reason": "No full stock pond fits on the previously measured transect"})
        item["geometry"] = paved
    return probes, routes


def write_objects(out, lakes, frame):
    (out / "template-names.csv").write_text(f"template,work_drive_model\n{MODEL_TEMPLATE},{MODEL}\n", encoding="ascii")
    objects = []
    with (out / "objects-water.txt").open("w", encoding="ascii", newline="") as stream:
        for lake in lakes:
            for entry in lake["models"]:
                column, row, *scales = entry
                scale = scales[0] if scales else 1
                x, z = column * frame.step, row * frame.step
                y = lake["stage"]
                stream.write(f'"{MODEL_TEMPLATE}";{frame.east + x:.3f};{frame.north + z:.3f};0;0;0;{scale:g};{y:.3f}\n')
                objects.append({"name": MODEL, "pos": [x, y, z], "ypr": [0, 0, 0], "scale": scale})
    # This file uses the documented JSON shape but dz/water needs the verified script loader.
    json_file(out / "water-runtime-overlays.json", {"Objects": objects})


def build(args):
    metadata = json.loads((args.network / "network-manifest.json").read_text(encoding="utf-8"))
    frame_data = json.loads((ROOT / "DataSources/berlin_dayz_area.json").read_text(encoding="utf-8"))
    frame = Frame(frame_data)
    registry = json.loads(args.registry.read_text(encoding="utf-8"))
    if metadata["sourceCrs"] != frame_data["crs"] or metadata["sourceBounds"] != frame_data["bbox"]:
        raise ValueError("Lake shape bundle does not match the BerlinFull frame")
    if registry["schemaVersion"] != 1 or registry["crs"] != frame_data["crs"] or registry["verticalDatum"] != "m NHN":
        raise ValueError("Water-stage registry does not match BerlinFull's frame or datum")
    installed_model = digest(args.stock_model)
    if installed_model != MODEL_SHA256:
        raise ValueError("Stock model differs from measured pond dimensions")
    county = registry["basins"][args.basin]
    stage = county["surfaceHeight"]
    if not math.isfinite(stage) or not county["stageSource"] or not county["stageBasis"]:
        raise ValueError("Select an explicitly sourced stage for the entire water layer")
    lake_keys = {body["osmId"] for body in county["waterBodies"]}
    if not lake_keys or len(lake_keys) != len(county["waterBodies"]):
        raise ValueError("Duplicate or missing water body ID in stage registry")
    lake_paths = named_shapes(args.network / "water_areas.shp", lake_keys)
    dx, dz = metadata["terrainBuilderOffset"]
    surveys = load_surveys(args.depth)

    records = []
    all_targets = {}
    for body in county["waterBodies"]:
        osm_id = body["osmId"]
        mapped = affinity.translate(shapely.union_all(lake_paths[osm_id]), xoff=-dx, yoff=-dz)
        lake = LakeSurvey(mapped, surveys)
        candidates, targets = lake_candidates(lake, frame, stage)
        if targets.keys() & all_targets.keys():
            raise ValueError("Surveyed targets of two registered water bodies overlap")
        all_targets.update(targets)
        records.append({"key": osm_id, "body": body, "role": body.get("probePrefix", osm_id),
                        "survey": lake, "candidates": candidates, "stage": stage})
    source_heights = frame.read_heights(args.heightmap, all_targets)
    allowed = {key for key, height in all_targets.items() if height < source_heights[key]}
    selected_bed = set()
    for record in records:
        record["models"], patches = select_tiles(record["candidates"], allowed, frame)
        selected_bed.update(patches)

    source_plan = json.loads(args.shore_probes.read_text(encoding="utf-8"))["probes"] if args.shore_probes else None
    probes, routes = emit_probes(records, source_plan, frame)
    area_report = []
    features = []
    for record in records:
        lake, covered = record["survey"], record["geometry"]
        excess = covered.difference(lake.layer).area
        if excess > 1e-6 or covered.difference(lake.surveyed).area > 1e-6:
            raise ValueError(f"Stock native pieces spill outside {record['body']['name']}")
        report = {
            **record["body"], "models": len(record["models"]),
            "mappedAreaM2": round(lake.layer.area, 2), "surveyAreaM2": round(lake.surveyed.area, 2),
            "fittedModelAreaM2": round(covered.area, 2), "drySpillM2": 0,
            "coveredPercent": round(covered.area / lake.layer.area * 100, 2),
            "depthFigureIds": [key for key, _, _ in lake.bands],
        }
        area_report.append(report)
        for kind, geometry in (("native_model_footprint", covered), ("requires_shore_or_channel_mesh", lake.layer.difference(covered))):
            features.append({
                "type": "Feature", "properties": {"osmId": record["key"], "name": record["body"]["name"], "kind": kind},
                "geometry": mapping(geometry),
            })

    args.out.mkdir(parents=True, exist_ok=False)
    write_objects(args.out, records, frame)
    with (args.out / "height-patches.csv").open("w", encoding="ascii", newline="") as stream:
        output = csv.writer(stream, lineterminator="\n")
        output.writerow(("row", "column", "sourceHeight", "targetHeight"))
        for row, col in sorted(selected_bed):
            output.writerow((row, col, f"{source_heights[row, col]:.3f}", f"{all_targets[row, col]:.3f}"))

    json_file(args.out / "manifest.json", {
        "schemaVersion": 1, "world": frame_data["world"], "terrainGrid": frame.grid, "cellMeters": frame.step,
        "terrainBuilderOrigin": frame_data["terrainBuilderOrigin"], "sourceHeightSha256": digest(args.heightmap),
        "surfaceHeight": stage, "heightPatchCount": len(selected_bed),
        "waterObjectCount": sum(row["models"] for row in area_report),
        "stockModelSha256": installed_model, "stockModelPath": MODEL, "stockModelHalfWidthMeters": MODEL_HALF_EXTENT,
        "depthSource": BATHYMETRY_SOURCE, "depthSourceSha256": digest(args.depth),
        "depthAttribution": "© Geoportal Berlin, dl-de/zero-2-0", "depthLicense": ALKIS_LICENSE,
        "osmAttribution": ATTRIBUTION, "basin": county,
        "waterBodies": area_report, "status": "surveyed_tile_candidates_not_native_swim_acceptance",
        "runtimeLoading": "Use the verified mission water overlay loader; do not treat cfggameplay as supporting dz/water",
    })
    json_file(args.out / "water-geometry-epsg25833.geojson", {
        "type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": CRS}},
        "features": features, "osmAttribution": ATTRIBUTION,
    })
    json_file(args.out / "WaterWalkAndSwimPlan.json", {
        "world": frame_data["world"], "worldSize": frame.size, "basin": args.basin, "probes": probes,
        "shoreRoutes": routes, "status": "release_requires_native_walk_swim_and_crossing_tests",
    })
    print(f"{county['name']}: {sum(row['models'] for row in area_report)} native stock model candidates and {len(selected_bed)} surveyed bed edits")
    for row in area_report:
        print(f"{row['name']}: {row['models']} tiles, {row['coveredPercent']}% source water area, zero spill")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("network", "depth", "heightmap", "stock-model", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--basin", default="wannsee")
    parser.add_argument("--registry", type=Path, default=ROOT / "DataSources/berlin_water_stages.json")
    parser.add_argument("--shore-probes", type=Path)
    build(parser.parse_args())


if __name__ == "__main__":
    main()
