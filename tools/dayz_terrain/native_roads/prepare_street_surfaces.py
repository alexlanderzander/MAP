#!/usr/bin/env python3
"""Fit surveyed Berlin surface polygons to the exact native terrain triangles."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import shapely
from shapely.geometry import Polygon, box, shape

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "dayz_assets"))
from city_interiors import triangulated
from native_ground import NativeGround
from prepare_detailnetz import CRS_URN, check_manifest, geometry_parts, pages

FRAME = (368_000, 5_796_000, 417_152, 5_845_152)
TILE = 96
OFFSET = 0.045
MIN_FACE_AREA = 0.00006
STREET_LAYERS = (
    ("carriageway", "road_carriageways"),
    ("cycleway", "road_cycleways"),
    ("sidewalk", "road_sidewalks"),
)


def json_file(path):
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def clip_polygons(geometries, scope):
    selected = []
    for geometry in geometries:
        if not geometry.is_empty and scope.intersects(geometry.envelope):
            cropped = shapely.force_2d(shapely.make_valid(geometry)).intersection(scope)
            selected.extend(geometry_parts(cropped, "Polygon"))
    return shapely.union_all(selected)


def load_exclusions(water_path, bridge_paths, scope):
    water = json_file(water_path)
    if water["crs"]["properties"]["name"] != CRS_URN:
        raise ValueError("The water exclusion layer must use EPSG:25833")
    wet = clip_polygons((shape(row["geometry"]) for row in water["features"]), scope)
    bridge_parts = []
    for path in bridge_paths:
        source = json_file(path)
        east, north, _ = source["originUtm"]
        roadway = source["roadway"]
        vertices = [(east + e, north + n) for e, n, _ in roadway["vertices"]]
        bridge_parts.extend(Polygon([vertices[index] for index in face]) for face in roadway["faces"])
    return wet, clip_polygons(bridge_parts, scope)


def surface_layers(manifest, sources_dir, scope, wet, bridge):
    claimed = shapely.union(wet, bridge)
    for kind, source_name in STREET_LAYERS:
        source = manifest["sources"][source_name]
        ids = set()
        features = []
        horizontal = []
        for feature in pages(sources_dir, source):
            key = feature["id"]
            if not key or key in ids:
                raise ValueError(f"{source_name}: missing or duplicate source ID {key}")
            ids.add(key)
            geom = shape(feature["geometry"])
            if scope.intersects(geom.envelope):
                features.append(key)
                horizontal.append(geom)
        footprint = clip_polygons(horizontal, scope)
        usable = shapely.difference(footprint, claimed)
        claimed = shapely.union(claimed, usable)
        yield kind, usable, {
            "sourceFeaturesInWindow": len(features),
            "sourceIds": sorted(features),
            "sourceLicense": source["license"],
            "surveyedSurfaceAreaM2": footprint.area,
            "waterIntersectionM2": footprint.intersection(wet).area,
            "bridgeIntersectionM2": footprint.intersection(bridge).area,
            "drySurfacePlannedM2": usable.area,
        }


def tile_mesh(footprint, ground, kind, row, column, left, bottom):
    anchor_e, anchor_n = left + TILE / 2, bottom + TILE / 2
    anchor_h = ground.height(anchor_e, anchor_n)
    anchor = [anchor_e, anchor_n, anchor_h]
    triangles = []
    skipped = 0.
    height_errors = []
    for part in ground.floor_parts(footprint, (0, 0, 0)):
        for coordinates in triangulated(part):
            triangle = Polygon(coordinates)
            if triangle.area < MIN_FACE_AREA:
                skipped += triangle.area
                continue
            elevations = [ground.height(e, n) + OFFSET for e, n in coordinates]
            e, n = triangle.centroid.coords[0]
            height_errors.append(abs(sum(elevations) / 3 - ground.height(e, n) - OFFSET))
            triangles.append((triangle, coordinates))
    if not triangles:
        return None, footprint.area
    cover = shapely.union_all([triangle for triangle, _ in triangles])
    total = sum(triangle.area for triangle, _ in triangles)
    area_difference = cover.symmetric_difference(footprint).area
    if (abs(area_difference - skipped) > 0.00001
            or abs(total - cover.area) > 0.00001
            or max(height_errors) > 0.00001):
        raise ValueError(f"{kind} {row}/{column}: surface changed or crossed a native terrain triangle")
    vertex_keys = sorted({point for _, points in triangles for point in points})
    indices = {point: index for index, point in enumerate(vertex_keys)}
    return {
        "name": f"berlin_road_{kind}_{row:04d}_{column:04d}",
        "kind": kind,
        "originUtm": anchor,
        "dayzXYZ": [anchor_e - FRAME[0], anchor_h, anchor_n - FRAME[1]],
        "vertices": [[e - anchor_e, n - anchor_n, ground.height(e, n) + OFFSET - anchor_h]
                     for e, n in vertex_keys],
        "faces": [[indices[point] for point in points] for _, points in triangles],
        "sourceAreaM2": footprint.area,
        "meshedAreaM2": cover.area,
        "maxTerrainOffsetErrorM": max(height_errors),
    }, skipped


def tessellate(geometry, ground, kind):
    if geometry.is_empty:
        return [], 0.
    west, south, east, north = geometry.bounds
    tiles = []
    omitted = 0.
    for row in range(math.floor((south - FRAME[1]) / TILE), math.ceil((north - FRAME[1]) / TILE)):
        bottom = FRAME[1] + TILE * row
        for column in range(math.floor((west - FRAME[0]) / TILE), math.ceil((east - FRAME[0]) / TILE)):
            left = FRAME[0] + TILE * column
            piece = geometry.intersection(box(left, bottom, left + TILE, bottom + TILE))
            if piece.area <= 0.:
                continue
            result, skipped = tile_mesh(piece, ground, kind, row, column, left, bottom)
            omitted += skipped
            if result is not None:
                tiles.append(result)
    return tiles, omitted


def prepare(args):
    manifest = check_manifest(args.survey)
    west, south, east, north = args.bounds or manifest["bounds"]
    sw, ss, se, sn = manifest["bounds"]
    if not (sw <= west < east <= se and ss <= south < north <= sn):
        raise ValueError("Choose a window covered by the verified road survey manifest")
    if (east - west) * (north - south) > 4_000_000:
        raise ValueError("Process one local survey window (up to 4 km²) at a time")
    scope = box(west, south, east, north)
    wet, bridge = load_exclusions(args.water, args.bridge, scope)
    result = {
        "format": "berlin-terrain-street-meshes-1",
        "world": "berlinfull",
        "horizontalCrs": "EPSG:25833",
        "verticalCrs": "DHHN2016",
        "boundsUtm": [west, south, east, north],
        "surfaceOffsetM": OFFSET,
        "sourceSurvey": "Berlin Straßenbefahrung 2014/2015",
        "terrainSha256": digest(args.terrain_wrp),
        "surveyManifestSha256": digest(args.survey),
        "waterSourceSha256": digest(args.water),
        "bridgeSourceSha256": [digest(path) for path in args.bridge],
        "sourceStatus": "native_validation_pending",
        "layers": {},
        "tiles": [],
    }
    with NativeGround(args.terrain_wrp, FRAME) as ground:
        for kind, geometry, details in surface_layers(manifest, args.survey.parent, scope, wet, bridge):
            meshes, omitted = tessellate(geometry, ground, kind)
            coverage = sum(tile["meshedAreaM2"] for tile in meshes)
            if abs(geometry.area - coverage - omitted) > 0.001:
                raise ValueError(f"{kind}: coverage across road tiles is inconsistent")
            details.update(meshedAreaM2=coverage, excludedTinyFragmentsM2=omitted,
                           nativeTileCount=len(meshes))
            result["layers"][kind] = details
            result["tiles"].extend(meshes)
    if not result["tiles"]:
        raise ValueError("No dry terrain-following surface lies in this window")
    if args.out.exists():
        raise FileExistsError(args.out)
    with TemporaryDirectory(prefix=".survey-streets-", dir=args.out.parent) as temp:
        staged = Path(temp) / args.out.name
        with staged.open("x", encoding="utf-8") as file:
            json.dump(result, file, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)
            file.write("\n")
        staged.rename(args.out)
    print(f"{len(result['tiles'])} tiles, {sum(len(row['faces']) for row in result['tiles'])} native surface triangles")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("survey", "water", "terrain-wrp", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--bridge", type=Path, action="append", default=[])
    parser.add_argument("--bounds", type=float, nargs=4)
    args = parser.parse_args()
    try:
        prepare(args)
    except (OSError, KeyError, ValueError, shapely.GEOSException) as error:
        parser.exit(1, f"Survey road surfaces: {error}\n")


if __name__ == "__main__":
    main()
