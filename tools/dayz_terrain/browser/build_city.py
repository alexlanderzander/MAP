#!/usr/bin/env python3
"""Package the verified Berlin CityGML and terrain as compact browser assets."""

import argparse
from array import array
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
import gzip
import json
import math
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from lxml import etree
import numpy as np
from osgeo import gdal
from PIL import Image


CORE = "{http://www.opengis.net/citygml/1.0}"
BLDG = "{http://www.opengis.net/citygml/building/1.0}"
GML = "{http://www.opengis.net/gml}"
ORIGIN_E, ORIGIN_N = 391500, 5820500
GROUND_STEP = 192
SHARD_SIZE = 4
FAR_CELL = 32


def rings(surface):
    for polygon in surface.iter(GML + "Polygon"):
        text = polygon.findtext(f"{GML}exterior/{GML}LinearRing/{GML}posList", "")
        coordinates = list(map(float, text.split()))
        if len(coordinates) >= 9 and len(coordinates) % 3 == 0:
            yield list(zip(coordinates[::3], coordinates[1::3], coordinates[2::3]))


def oriented_box(ground, roof, wall, east, north):
    """Use the longest footprint edge as the local width axis."""
    points = ground or wall or roof
    best_length_sq = 0
    angle = 0
    for ring in points:
        previous = ring[-1]
        for point in ring:
            dx, dz = point[0] - previous[0], previous[1] - point[1]
            length_sq = dx * dx + dz * dz
            if length_sq > best_length_sq:
                best_length_sq = length_sq
                angle = math.atan2(dz, dx) % math.pi
            previous = point
    if best_length_sq == 0:
        return None

    cosine, sine = math.cos(angle), math.sin(angle)
    low_u = low_v = base = math.inf
    high_u = high_v = roof_height = -math.inf
    for ring in points:
        for easting, northing, height in ring:
            x, z = easting - east, north - northing
            u, v = x * cosine + z * sine, -x * sine + z * cosine
            low_u, high_u = min(low_u, u), max(high_u, u)
            low_v, high_v = min(low_v, v), max(high_v, v)
            base, roof_height = min(base, height), max(roof_height, height)
    for ring in roof or wall:
        roof_height = max(roof_height, max(vertex[2] for vertex in ring))
    width, depth = high_u - low_u, high_v - low_v
    if min(width, depth) < 0.05 or roof_height - base < 0.05:
        return None
    u, v = (low_u + high_u) / 2, (low_v + high_v) / 2
    return (u * cosine - v * sine, u * sine + v * cosine,
            width, depth, base, roof_height - base, angle)


def building_boxes(source):
    """Read one volume per LoD2 Building with bounded XML memory."""
    tile, source_dir = source
    east, north = tile["origin"]
    name = tile["id"]
    models, skipped = [], 0
    if not tile["file"]:
        return (tile, models, skipped)
    archive_path = source_dir / (name + ".zip")
    with ZipFile(archive_path) as archive:
        gml_files = [path for path in archive.namelist() if path.endswith((".xml", ".gml"))]
        if len(gml_files) != 1:
            raise ValueError(f"Expected a single CityGML file in {archive_path}")
        with archive.open(gml_files[0]) as stream:
            for _, member in etree.iterparse(stream, tag=CORE + "cityObjectMember",
                                             no_network=True, resolve_entities=False):
                building = member.find(BLDG + "Building")
                if building is not None:
                    ground = [ring for surface in building.iter(BLDG + "GroundSurface")
                              for ring in rings(surface)]
                    roof = [ring for surface in building.iter(BLDG + "RoofSurface")
                            for ring in rings(surface)]
                    wall = []
                    if not ground or not roof:
                        wall = [ring for surface in building.iter(BLDG + "WallSurface")
                                for ring in rings(surface)]
                    box = oriented_box(ground, roof, wall, east, north)
                    if box is None:
                        skipped += 1
                    else:
                        models.append(box)
                member.clear()
                while member.getprevious() is not None:
                    del member.getparent()[0]
    return tile, models, skipped


def far_boxes(models):
    """Combine distant buildings into 32 m cells with a representative height."""
    cells = defaultdict(list)
    keep = []
    for box in models:
        x, z, width, depth, base, height, angle = box
        if width > FAR_CELL * 1.5 or depth > FAR_CELL * 1.5 or height > 35:
            keep.append(box)
        else:
            cells[math.floor(x / FAR_CELL), math.floor(z / FAR_CELL)].append(box)
    for boxes in cells.values():
        if len(boxes) == 1:
            keep.append(boxes[0])
            continue
        west, east, north, south = math.inf, -math.inf, math.inf, -math.inf
        heights = []
        base = math.inf
        for x, z, width, depth, bottom, height, angle in boxes:
            cosine, sine = abs(math.cos(angle)), abs(math.sin(angle))
            half_x, half_z = (width * cosine + depth * sine) / 2, (width * sine + depth * cosine) / 2
            west, east = min(west, x - half_x), max(east, x + half_x)
            north, south = min(north, z - half_z), max(south, z + half_z)
            base = min(base, bottom)
            heights.append(bottom + height)
        heights.sort()
        top = heights[(len(heights) * 3) // 4]
        keep.append(((west + east) / 2, (north + south) / 2,
                     east - west, south - north, base, top - base, 0))
    return keep


def box_payload(models):
    records = array("h")
    for x, z, width, depth, base, height, angle in models:
        records.extend((round(x * 10), round(z * 10), max(1, round(width * 10)),
                        max(1, round(depth * 10)), round(base * 10),
                        max(1, round(height * 10)), round(angle / math.pi * 32767)))
    if sys.byteorder != "little":
        records.byteswap()
    return records.tobytes()


def write_shard(path, rows):
    data = bytearray(struct.pack("<4sH", b"BLC1", len(rows)))
    for tile, models in rows:
        east, north = tile["origin"]
        data.extend(struct.pack("<hhI", east - ORIGIN_E, ORIGIN_N - north, len(models)))
        data.extend(box_payload(models))
    packed = gzip.compress(data, compresslevel=6, mtime=0)
    path.write_bytes(packed)
    return len(packed)


def pilot_edges(path):
    """Return the terrain perimeter in the application's original GLB coordinates."""
    with path.open("rb") as file:
        header = file.read(20)
        magic, version, _, size, kind = struct.unpack("<4sIII4s", header)
        if (magic, version, kind) != (b"glTF", 2, b"JSON"):
            raise ValueError("Invalid pilot GLB")
        model = json.loads(file.read(size))
        binary_start = file.tell() + 8
        ground = next(node for node in model["nodes"] if node.get("name") == "Berlin ground")
        mesh = model["meshes"][ground["mesh"]]
        vertices = []
        for primitive in mesh["primitives"]:
            accessor = model["accessors"][primitive["attributes"]["POSITION"]]
            view = model["bufferViews"][accessor["bufferView"]]
            if accessor["componentType"] != 5126 or accessor["type"] != "VEC3" or "byteStride" in view:
                raise ValueError("Pilot GLB ground must have tightly packed float positions")
            file.seek(binary_start + view.get("byteOffset", 0) + accessor.get("byteOffset", 0))
            data = file.read(accessor["count"] * 12)
            vertices.extend((round(x, 6), round(z, 6), y) for x, y, z in struct.iter_unpack("<3f", data)
                            if abs(x) == 500 or abs(z) == 500)
        if not vertices:
            raise ValueError("Pilot GLB ground edges do not match the 1 km tile")
        return vertices


def sample_ground(dataset, output_dir, pilot):
    west, dx, _, north, _, dz = dataset.GetGeoTransform()
    xmin, zmin = west - ORIGIN_E, ORIGIN_N - north
    xmax = xmin + dataset.RasterXSize * dx
    zmax = zmin - dataset.RasterYSize * dz
    perimeter = pilot_edges(pilot) if pilot else []
    axis_x = sorted(set(np.arange(xmin, xmax, GROUND_STEP)) | {xmax, -500, 500}
                    | {x for x, _, _ in perimeter})
    axis_z = sorted(set(np.arange(zmin, zmax, GROUND_STEP)) | {zmax, -500, 500}
                    | {z for _, z, _ in perimeter})
    # GeoTIFF values refer to pixel centers. Clamp the outer half pixel to the edge.
    cols = np.clip((np.asarray(axis_x) - xmin) / dx - 0.5, 0, dataset.RasterXSize - 1)
    rows = np.clip((np.asarray(axis_z) - zmin) / -dz - 0.5, 0, dataset.RasterYSize - 1)
    raster = dataset.ReadAsArray()
    col0, row0 = np.floor(cols).astype(int), np.floor(rows).astype(int)
    col1 = np.minimum(col0 + 1, dataset.RasterXSize - 1)
    row1 = np.minimum(row0 + 1, dataset.RasterYSize - 1)
    t, u = (cols - col0)[None, :], (rows - row0)[:, None]
    top = raster[np.ix_(row0, col0)] * (1 - t) + raster[np.ix_(row0, col1)] * t
    bottom = raster[np.ix_(row1, col0)] * (1 - t) + raster[np.ix_(row1, col1)] * t
    heights = np.asarray(top * (1 - u) + bottom * u, dtype="<f4")
    if not np.all(np.isfinite(heights)) or np.min(heights) < -100:
        raise ValueError("The city texture extent contains invalid elevation data")
    x_index = {x: i for i, x in enumerate(axis_x)}
    z_index = {z: i for i, z in enumerate(axis_z)}
    for x, z, elevation in perimeter:
        heights[z_index[z], x_index[x]] = elevation
    packed = gzip.compress(heights.tobytes(), compresslevel=6, mtime=0)
    (output_dir / "height.f32.gz").write_bytes(packed)
    return {"width": len(axis_x), "height": len(axis_z), "x": axis_x, "z": axis_z,
            "file": "height.f32.gz", "texture": "terrain.webp", "bytes": len(packed),
            "pilotPerimeterSamples": len(set(perimeter)), "bounds": [xmin, zmin, xmax, zmax],
            "elevationRange": [float(np.min(heights)), float(np.max(heights))]}


def build(args, out):
    gdal.UseExceptions()
    source = json.loads(args.manifest.read_text())
    terrain_source = json.loads((args.terrain / "manifest.json").read_text())
    provenance = {
        "buildings": source["attribution"], "buildingLicense": source["license"],
        "elevation": terrain_source["elevationAttribution"],
        "surface": terrain_source["osmAttribution"],
    }
    dataset = gdal.Open(str(args.terrain / "berlin-height.tif"))
    terrain = sample_ground(dataset, out, args.pilot)
    with Image.open(args.terrain / "satellite_lco.png") as image:
        image.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
        image.save(out / terrain["texture"], "WEBP", quality=87)
    terrain["textureBytes"] = (out / terrain["texture"]).stat().st_size

    shards = defaultdict(list)
    tiles = []
    skipped = 0
    inputs = ((tile, args.citygml) for tile in source["tiles"])
    with ProcessPoolExecutor(max_workers=args.jobs) as executor:
        for index, (tile, models, missing) in enumerate(executor.map(building_boxes, inputs), 1):
            if index % 75 == 0:
                print(f"Read {index}/{len(source['tiles'])} tiles", flush=True)
            east, north = tile["origin"]
            x, z = east - ORIGIN_E, ORIGIN_N - north
            key = f"{int(east) // (SHARD_SIZE * 1000)}-{int(north) // (SHARD_SIZE * 1000)}"
            far = far_boxes(models)
            if models:
                shards[key].append((tile, models, far))
                tiles.append({"id": tile["id"], "x": x, "z": z, "shard": key,
                              "near": len(models), "far": len(far)})
            skipped += missing

    files = {}
    for key, rows in sorted(shards.items()):
        files[key] = {}
        for level, field in (("near", 1), ("far", 2)):
            filename = f"{key}-{level}.bin.gz"
            size = write_shard(out / filename, [(row[0], row[field]) for row in rows])
            files[key][level] = {"file": filename, "bytes": size}
    manifest = {
        "format": "berlin-browser-city-1", "origin": [ORIGIN_E, ORIGIN_N], "tileSize": 1000,
        "source": provenance, "sourceUpdated": source["sourceUpdated"], "terrain": terrain,
        "shards": files, "tiles": tiles,
        "stats": {"sourceTiles": len(source["tiles"]), "tiles": len(tiles),
                  "nearInstances": sum(tile["near"] for tile in tiles),
                  "farInstances": sum(tile["far"] for tile in tiles), "skippedBuildings": skipped,
                  "packedBuildingsBytes": sum(item["bytes"] for levels in files.values() for item in levels.values())},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, separators=(",", ":")) + "\n")
    print(json.dumps(manifest["stats"], indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True, help="Berlin LoD2 manifest.json")
    parser.add_argument("--citygml", type=Path, required=True, help="Directory of official CityGML ZIPs")
    parser.add_argument("--terrain", type=Path, required=True, help="Existing DayZ terrain export directory")
    parser.add_argument("--pilot", type=Path, help="Optional pilot GLB for an exact terrain seam")
    parser.add_argument("--out", type=Path, required=True, help="New directory of browser assets")
    parser.add_argument("--jobs", type=int, default=3)
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    if args.out.exists():
        parser.error(f"Output directory already exists: {args.out}")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.out.parent) as temp:
        out = Path(temp) / "city"
        out.mkdir()
        build(args, out)
        out.rename(args.out)


if __name__ == "__main__":
    main()
