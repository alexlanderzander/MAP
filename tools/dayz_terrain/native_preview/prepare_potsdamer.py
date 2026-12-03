#!/usr/bin/env python3
"""Assemble a bounded Blender review from the exact city and WRP source."""

import argparse
from hashlib import file_digest
import json
import math
from pathlib import Path
import sys

from shapely import make_valid, union_all
from shapely.geometry import box, shape

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dayz_assets"))
from city_interiors import triangulated
from native_ground import NativeGround

FRAME = (368000, 5796000, 417152, 5845152)
ORIGIN = (389256, 5818572)
BOUNDS = (389000, 5818150, 389800, 5819000)


def read(path):
    with path.open(encoding="utf-8") as source:
        return json.load(source)


def local_vertex(east, north, up):
    return east - ORIGIN[0], north - ORIGIN[1], up


def sha(path):
    with path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def terrain_mesh(ground, bounds):
    step = ground.step
    west = FRAME[0] + math.floor((bounds[0] - FRAME[0]) / step) * step
    south = FRAME[1] + math.floor((bounds[1] - FRAME[1]) / step) * step
    cols = math.ceil((bounds[2] - west) / step) + 1
    rows = math.ceil((bounds[3] - south) / step) + 1
    vertices = []
    for row in range(rows):
        north = south + row * step
        for col in range(cols):
            east = west + col * step
            vertices.append(local_vertex(east, north, ground.height(east, north)))
    faces = []
    for row in range(rows - 1):
        for col in range(cols - 1):
            i = row * cols + col
            faces.extend(((i, i + 1, i + cols), (i + 1, i + cols + 1, i + cols)))
    return {"vertices": vertices, "faces": faces}


def water_outline(path, area):
    reaches = []
    for feature in read(path)["features"]:
        name = feature["properties"].get("gewname") or ""
        if "Landwehrkanal" in name:
            reaches.append(make_valid(shape(feature["geometry"])).intersection(area))
    water = union_all(reaches)
    if water.is_empty:
        raise ValueError("The official Landwehrkanal outline is missing from this crop")
    return water


def road_outline(path, area, water):
    roads = []
    for feature in read(path)["features"]:
        properties = feature["properties"]
        if properties.get("verkehrsebene") != 0:
            continue
        center = shape(feature["geometry"]).intersection(area)
        if not center.is_empty:
            half_width = 4.0 if properties.get("strassenklasse") == "G" else 2.4
            roads.append(center.buffer(half_width, cap_style="flat", quad_segs=2))
    return union_all(roads).intersection(area).difference(water)


def terrain_overlay(geometry, ground):
    return [
        [local_vertex(east, north, ground.height(east, north) + 0.045) for east, north in triangle]
        for part in ground.floor_parts(geometry, (0, 0, 0))
        for triangle in triangulated(part)
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--geometry", type=Path, required=True)
    parser.add_argument("--city-model-index", type=Path)
    parser.add_argument("--bridge", type=Path, required=True)
    parser.add_argument("--wrp", type=Path, required=True)
    street_input = parser.add_mutually_exclusive_group(required=True)
    street_input.add_argument("--roads", type=Path)
    street_input.add_argument("--street-mesh", type=Path)
    parser.add_argument("--water", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    area = box(*BOUNDS)
    if args.street_mesh:
        streets = read(args.street_mesh)
        if (streets["format"] != "berlin-terrain-street-meshes-1"
                or streets["terrainSha256"] != sha(args.wrp)
                or streets["waterSourceSha256"] != sha(args.water)
                or sha(args.bridge) not in streets["bridgeSourceSha256"]):
            raise ValueError("The street meshes must match the terrain, bridge and water used for this view")
        area = area.union(box(*streets["boundsUtm"])).envelope
    geometry = [args.geometry] if args.geometry.is_file() else sorted(args.geometry.glob("*/geometry.json"))
    verified_geometry = set()
    if args.city_model_index:
        index = read(args.city_model_index)
        compiled_geometry = {row["geometrySha256"] for tile in index["tiles"] for row in tile["exports"]}
        verified_geometry = {sha(path) for path in geometry}
        if not verified_geometry or not verified_geometry <= compiled_geometry:
            raise ValueError("The preview geometry must match the city's native packaging index")
    buildings = []
    for path in geometry:
        for building in read(path)["buildings"]:
            if area.intersects(shape(building["footprintUtm"])):
                buildings.append(building)
    if not buildings:
        raise ValueError("Missing official building models in the Potsdamer crop")
    water = water_outline(args.water, area)
    with NativeGround(args.wrp, FRAME) as ground:
        preview = {
            "origin": ORIGIN,
            "terrain": terrain_mesh(ground, area.bounds),
            "waterOutline": terrain_overlay(water, ground),
            "buildings": buildings,
            "bridge": read(args.bridge),
        }
        if verified_geometry:
            preview["nativeCityGeometrySha256"] = sorted(verified_geometry)
        if args.street_mesh:
            preview["nativeStreets"] = streets["tiles"]
            preview["nativeStreetsSha256"] = sha(args.street_mesh)
        else:
            preview["roads"] = terrain_overlay(road_outline(args.roads, area, water), ground)
    with args.output.open("x", encoding="utf-8") as dest:
        json.dump(preview, dest, separators=(",", ":"), allow_nan=False)
    print(f"Prepared {len(buildings)} official building models for this view")


if __name__ == "__main__":
    main()
