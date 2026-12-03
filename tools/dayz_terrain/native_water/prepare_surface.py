#!/usr/bin/env python3
"""Prepare exact staged native surface meshes from Berlin's official open water."""

import argparse
import csv
import json
import math
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

import shapely
from shapely.geometry import LineString, Point, Polygon, box, shape

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "native_coverage"))
from build_wannsee_water import digest
from build_watershed import gpkg_geometry, source_depth

CRS = "urn:ogc:def:crs:EPSG::25833"
ORIGIN = (368_000, 5_796_000)
FRAME = 49_152
# Global DayZ coordinates stay exactly representable in single precision on this grid.
GRID = 1 / 256
TILE_SIZE = 96
AREA_TOLERANCE = 1e-7


def json_file(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")


def named(rows, key, value):
    matches = [row for row in rows if row[key] == value]
    if len(matches) != 1:
        raise ValueError(f"Expected one {key} {value!r}, found {len(matches)}")
    return matches[0]


def read_open_outline(source, official_id):
    def query(script):
        return subprocess.check_output(
            ("jq", "--stream", "-nc", "--arg", "id", official_id, script, source), text=True
        ).splitlines()

    crs, = query('first(inputs | select(.[0] == ["crs", "properties", "name"]) | .[1])')
    if json.loads(crs) != CRS:
        raise ValueError("Expected official EPSG:25833 hydrology")
    rows = query('fromstream(2 | truncate_stream(inputs | select(.[0][0] == "features"))) '
                 '| select(.properties.officialId == $id)')
    if len(rows) != 1:
        raise ValueError(f"Expected one official shoreline {official_id}, found {len(rows)}")
    return json.loads(rows[0])


def world_bounds(bounds):
    west, south, east, north = bounds
    if not (0 <= west < east <= FRAME and 0 <= south < north <= FRAME):
        raise ValueError("Invalid DayZ scene bounds")
    return box(west + ORIGIN[0], south + ORIGIN[1], east + ORIGIN[0], north + ORIGIN[1])


def stage_for(index, outline, gauges, gauge_body):
    if gauge_body is not None:
        if gauge_body not in outline["overlappingOsmBodyIds"]:
            raise ValueError("Gauge reach does not belong to this official shoreline")
        if index["fixedStageRegistrySha256"] != digest(gauges):
            raise ValueError("Gauge registry differs from the activation index")
        registry = json.loads(gauges.read_text(encoding="utf-8"))
        row = named(index["osmBodies"], "osmId", gauge_body)
        gauge = registry["bodies"][gauge_body]
        if (registry["verticalDatum"] != "m NHN"
                or row["status"] != "stage_and_geometry_candidate"
                or row["stageBasis"] != "reviewed_historical_gauge"
                or row["candidateStageM"] != gauge["stageM"]
                or row["stageReference"] != gauge["station"]
                or row["vettedFixtureDayzBounds"] != gauge.get("dayzBounds")
                or not gauge.get("dayzBounds")):
            raise ValueError("No matching vetted historical stage and geographic scope")
        return {"source": "reviewed_historical_gauge", "osmBodyId": gauge_body, **gauge}
    levels = outline["intersectingStageCandidatesM"]
    if outline["status"] != "has_supported_bed_vertices_and_one_candidate_stage" or len(levels) != 1:
        raise ValueError("Official outline has no unambiguous stage. Select its locally vetted gauge reach.")
    return {"source": "unambiguous_activation_candidate", "stageM": levels[0],
            "status": outline["status"]}


def reviewed_fixture_stage(path, outline, sources):
    fixture = json.loads(path.read_text(encoding="utf-8"))
    if (fixture["format"] != "berlin-water-source-fixture-1" or fixture["world"] != "berlinfull"
            or fixture["verticalDatum"] != "m NHN" or fixture["officialId"] != outline["officialId"]
            or fixture["osmBodyId"] not in outline["overlappingOsmBodyIds"]):
        raise ValueError("Reviewed fixture does not match the official shoreline and OSM reach")
    if any(fixture["sourceSha256"][name] != sha for name, sha in sources.items()):
        raise ValueError("Reviewed fixture uses a different activation index or shoreline")
    return {"source": "reviewed_historical_gauge_fixture", "fixtureSha256": digest(path),
            "osmBodyId": fixture["osmBodyId"], "dayzBounds": fixture["dayzBounds"],
            "stageM": fixture["stageM"], "station": fixture["station"]}


def polygons(geometry):
    if geometry.is_empty:
        return
    if geometry.geom_type == "Polygon":
        yield geometry
    elif hasattr(geometry, "geoms"):
        for component in geometry.geoms:
            yield from polygons(component)


def wet_polygon(geometry):
    return shapely.union_all(list(polygons(geometry)))


def local_triangles(piece, origin):
    rows = []
    for polygon in polygons(piece):
        for tri in shapely.constrained_delaunay_triangles(polygon).geoms:
            points = [tuple(point[:2]) for point in tri.exterior.coords[:-1]]
            if len(points) != 3 or tri.area <= 0:
                raise ValueError("Water triangulation emitted a degenerate face")
            # Counterclockwise in east/north, which is negative Y in source MLOD.
            if not tri.exterior.is_ccw:
                points.reverse()
            first = points.index(min(points))
            rows.append(tuple(points[first:] + points[:first]))
    points = sorted({point for face in rows for point in face})
    indices = {point: index for index, point in enumerate(points)}
    split = shapely.union_all([Polygon(face) for face in rows])
    area = sum(Polygon(face).area for face in rows)
    if (piece.symmetric_difference(split).area > AREA_TOLERANCE
            or abs(area - split.area) > AREA_TOLERANCE):
        raise ValueError("Water triangles do not exactly cover their tile, including dry holes")
    return points, [[indices[point] for point in face] for face in sorted(rows)], [
        [e - origin[0], n - origin[1]] for e, n in points]


def shared_seams(tiles, size):
    count = 0
    for (row, column), (piece, points, _) in tiles.items():
        west, south = ORIGIN[0] + column * size, ORIGIN[1] + row * size
        for neighbor, ends in (
            ((row, column + 1), [(west + size, south), (west + size, south + size)]),
            ((row + 1, column), [(west, south + size), (west + size, south + size)]),
        ):
            if neighbor not in tiles:
                continue
            other, other_points, _ = tiles[neighbor]
            edge = LineString(ends)
            shared = piece.intersection(edge).intersection(other.intersection(edge))
            if shared.length <= 0:
                continue
            before = {point for point in points if shared.covers(Point(point))}
            after = {point for point in other_points if shared.covers(Point(point))}
            if before != after or len(before) < 2:
                raise ValueError(f"Native water seam differs at row {row}, column {column}")
            count += 1
    return count


def clipped_tiles(outline, size):
    snapped = shapely.set_precision(outline, GRID)
    west, south, east, north = snapped.bounds
    tiles = {}
    for row in range(math.floor((south - ORIGIN[1]) / size), math.ceil((north - ORIGIN[1]) / size)):
        for column in range(math.floor((west - ORIGIN[0]) / size), math.ceil((east - ORIGIN[0]) / size)):
            left, bottom = ORIGIN[0] + column * size, ORIGIN[1] + row * size
            right, top = min(left + size, ORIGIN[0] + FRAME), min(bottom + size, ORIGIN[1] + FRAME)
            clipped = shapely.intersection(snapped, box(left, bottom, right, top), grid_size=GRID)
            piece = wet_polygon(clipped)
            if not piece.area:
                continue
            origin = ((left + right) / 2, (bottom + top) / 2)
            points, faces, local = local_triangles(piece, origin)
            tiles[(row, column)] = piece, points, {"origin": list(origin), "points": local, "triangles": faces}
    if not tiles:
        raise ValueError("No water surface remained in the selected reach")
    combined = shapely.union_all([piece for piece, _, _ in tiles.values()])
    difference = outline.symmetric_difference(combined)
    if (difference.difference(outline.boundary.buffer(2 * GRID)).area > AREA_TOLERANCE
            or abs(sum(tile[0].area for tile in tiles.values()) - combined.area) > AREA_TOLERANCE):
        raise ValueError("Water tiles overlap or differ outside the native shoreline tolerance")
    return tiles, shared_seams(tiles, size), difference.area


def surveyed_bands(path, shoreline):
    west, south, east, north = shoreline.bounds
    result = []
    if path.suffix.casefold() != ".gpkg":
        raise ValueError("Expected the indexed official depth-band GeoPackage")
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
        if db.execute("SELECT table_name, column_name, srs_id FROM gpkg_geometry_columns").fetchall() != [
            ("morphologie_gewaesser_pol", "geom", 25833)
        ]:
            raise ValueError("Unexpected official depth-band layer or projection")
        rows = db.execute("""
            SELECT d.elemid, d.tiefe, d.geom
            FROM rtree_morphologie_gewaesser_pol_geom t
            JOIN morphologie_gewaesser_pol d ON t.id = d.fid
            WHERE t.maxx >= ? AND t.maxy >= ? AND t.minx <= ? AND t.miny <= ?
            ORDER BY d.elemid
        """, (west, south, east, north))
        for key, raw_depth, data in rows:
            depth = source_depth(raw_depth)
            if depth is None or depth == 0:
                continue
            polygon = gpkg_geometry(data)
            if not polygon.is_valid or not math.isfinite(depth) or depth < 0:
                raise ValueError(f"Invalid official depth band {key}")
            clipped = polygon.intersection(shoreline)
            if clipped.area:
                result.append((f"morphologie_gewaesser_pol.{key}", depth, clipped))
    return result


def prepare(options):
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,40}", options.name):
        raise ValueError("Native reach name must use lowercase ASCII identifiers")
    size = options.tile_m
    if not (12 <= size <= 192 and size % 12 == 0):
        raise ValueError("Native tile width must be a multiple of the 12 m terrain grid, between 12 and 192 m")
    index = json.loads(options.activation.read_text(encoding="utf-8"))
    if index["world"] != "berlinfull" or index["crs"] != CRS:
        raise ValueError("The activation index does not use BerlinFull's projected frame")
    outline = named(index["officialWetOutlines"], "officialId", options.official_id)
    sources = {"hydrology": digest(options.source), "activationIndex": digest(options.activation)}
    if options.reviewed_fixture:
        stage = reviewed_fixture_stage(options.reviewed_fixture, outline, sources)
    else:
        stage = stage_for(index, outline, options.gauges, options.gauge_body)
    level = stage["stageM"]
    if not math.isfinite(level):
        raise ValueError("Invalid water level")
    bounds = world_bounds(options.bounds)
    if "dayzBounds" in stage and not world_bounds(stage["dayzBounds"]).covers(bounds):
        raise ValueError("The selected reach lies outside the gauge's vetted bounds")
    feature = read_open_outline(options.source, options.official_id)
    if feature["properties"]["sourceLayer"] != outline["sourceLayer"]:
        raise ValueError("Official shoreline layer differs from the activation index")
    geometry = shapely.force_2d(shape(feature["geometry"]))
    if not geometry.is_valid:
        raise ValueError("Invalid authoritative shoreline")
    shore = wet_polygon(geometry.intersection(bounds))
    if shore.is_empty:
        raise ValueError("Official shoreline is absent in the supplied scene")
    tiles, seam_count, difference = clipped_tiles(shore, size)
    bathymetry = surveyed_bands(options.bathymetry, shore)
    measured = shapely.union_all([band[2] for band in bathymetry])
    report = {
        "version": 1, "world": "berlinfull", "crs": "EPSG:25833", "verticalDatum": "m NHN",
        "originUtm": list(ORIGIN), "dayzBounds": options.bounds, "reachName": options.name,
        "authoritativeOutline": outline, "stage": stage, "tileWidthMeters": size,
        "sourceSha256": {**sources, "bathymetry": digest(options.bathymetry)},
        "sourcePolygonCount": len(list(polygons(shore))),
        "sourceDryHoleCount": sum(len(part.interiors) for part in polygons(shore)),
        "stockPondWindowsGate": "not_validated_by_this_export", "nativeStatus": "source_fixture_only",
        "shorelineQuantizationMeters": GRID, "areaDifferenceM2": difference, "verifiedWetSeams": seam_count,
        "sourceWetAreaM2": shore.area, "surveyedBedAreaM2": measured.area,
        "unmeasuredBedAreaM2": shore.area - measured.area, "terrainBedWritten": False,
        "surveyedDepthBands": [{"id": key, "minimumDepthM": depth, "contributingAreaM2": polygon.area}
                               for key, depth, polygon in bathymetry],
        "license": index["shorelineSources"]["officialLicense"], "tiles": [],
    }

    if options.out.exists() or options.out.is_symlink():
        raise ValueError(f"Output already exists: {options.out}")
    options.out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="water-source-", dir=options.out.parent) as temp:
        output = Path(temp) / "reach"
        meshes = output / "meshes"
        meshes.mkdir(parents=True)
        with (output / "placements.tsv").open("x", encoding="ascii", newline="") as out:
            writer = csv.writer(out, delimiter="\t", lineterminator="\n")
            writer.writerow(("id", "model", "x", "y", "z", "yaw", "scale", "height"))
            for (row, column), (piece, _, mesh) in tiles.items():
                name = f"berlin_water_{options.name}_{row:04d}_{column:04d}"
                mesh.update(name=name, stageM=level)
                mesh_path = meshes / (name + ".json")
                json_file(mesh_path, mesh)
                x, z = (value - start for value, start in zip(mesh["origin"], ORIGIN))
                model = f"riffy/berlinfull/models/water/{options.name}/{name}.p3d"
                writer.writerow((name, model, x, level, z, 0, 1, ""))
                report["tiles"].append({
                    "id": name, "model": model, "dayzXYZ": [x, level, z],
                    "meshPath": mesh_path.relative_to(output).as_posix(), "meshSha256": digest(mesh_path),
                    "triangles": len(mesh["triangles"]), "wetAreaM2": piece.area,
                    "surveyedBedAreaM2": piece.intersection(measured).area,
                })
        json_file(output / "surface-manifest.json", report)
        output.rename(options.out)
    print(f"{len(tiles)} water source tiles, {seam_count} wet seams, {shore.area:.2f} m², stage {level:.3f} m NHN")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "activation", "bathymetry", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--official-id", required=True)
    parser.add_argument("--gauges", type=Path)
    method = parser.add_mutually_exclusive_group()
    method.add_argument("--gauge-body")
    method.add_argument("--reviewed-fixture", type=Path, help="use a vetted standalone source fixture")
    parser.add_argument("--name", required=True)
    parser.add_argument("--bounds", type=float, nargs=4, required=True, metavar=("XMIN", "ZMIN", "XMAX", "ZMAX"))
    parser.add_argument("--tile-m", type=int, default=TILE_SIZE)
    args = parser.parse_args()
    if args.gauge_body and not args.gauges:
        parser.error("--gauge-body requires --gauges")
    try:
        prepare(args)
    except (ValueError, KeyError, OSError, sqlite3.Error, subprocess.SubprocessError) as error:
        parser.exit(1, f"Native water source: {error}\n")


if __name__ == "__main__":
    main()
