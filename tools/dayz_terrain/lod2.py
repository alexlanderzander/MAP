#!/usr/bin/env python3
"""Export Berlin's official CityGML building surfaces as georeferenced glTF tiles."""

import argparse
from array import array
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
import math
import os
from pathlib import Path
import re
import shutil
import struct
from tempfile import NamedTemporaryFile
from time import sleep
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET
import zipfile

import mapbox_earcut
import numpy as np


ROOT = Path(__file__).resolve().parents[2]
FEED_URL = "https://gdi.berlin.de/data/a_lod2/atom/0.atom"
LICENSE = "https://www.govdata.de/dl-de/zero-2-0"
ATTRIBUTION = "3D-Gebäudemodelle LoD2, Geoportal Berlin, dl-de/zero-2-0"
TILE_URL = re.compile(r"https://gdi\.berlin\.de/data/a_lod2/atom/(LoD2_(\d{3})_(\d{4}))\.zip")
ATOM = "{http://www.w3.org/2005/Atom}"
CORE = "{http://www.opengis.net/citygml/1.0}"
BLDG = "{http://www.opengis.net/citygml/building/1.0}"
GML = "{http://www.opengis.net/gml}"
SURFACES = {
    BLDG + "WallSurface": ("Façades", (0.66, 0.60, 0.50, 1)),
    BLDG + "RoofSurface": ("Roofs", (0.38, 0.16, 0.11, 1)),
    BLDG + "GroundSurface": ("Building bases", (0.26, 0.26, 0.25, 1)),
    BLDG + "ClosureSurface": ("Closure surfaces", (0.66, 0.60, 0.50, 1)),
}


def area_catalog():
    catalog = {}
    for name, file_name in (("Berlin", "berlin_dayz_area.json"),
                            ("Hackescher Markt", "hackescher_markt_area.json")):
        catalog[name] = json.loads((ROOT / "DataSources" / file_name).read_text(encoding="utf-8"))["bbox"]
    return catalog


def fetch(url):
    return urlopen(Request(url, headers={"User-Agent": "BerlinWorld LoD2 export"}), timeout=45)


def load_catalog(path):
    if path:
        return ET.parse(path).getroot()
    with fetch(FEED_URL) as stream:
        return ET.parse(stream).getroot()


def intersect(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def select_tiles(feed, bbox, entire_city):
    tiles = {}
    for entry in feed.iter(ATOM + "link"):
        url = entry.get("href", "")
        match = TILE_URL.fullmatch(url)
        if not match:
            continue
        name, e, n = match.groups()
        e, n = int(e) * 1000, int(n) * 1000
        bounds = [e, n, e + 1000, n + 1000]
        if entire_city or intersect(bounds, bbox):
            tiles[name] = (name, url, bounds)
    if not tiles:
        raise ValueError("No official LoD2 tiles intersect this place")
    return list(tiles.values())


def archive_for(name, url, cache, offline):
    path = cache / (name + ".zip")
    if zipfile.is_zipfile(path):
        return path
    if offline:
        raise FileNotFoundError(path)
    for attempt in range(3):
        try:
            with NamedTemporaryFile(dir=cache, suffix=".part", delete=False) as staged:
                temporary = Path(staged.name)
                try:
                    with fetch(url) as stream:
                        shutil.copyfileobj(stream, staged)
                    staged.close()
                    if not zipfile.is_zipfile(temporary):
                        raise ValueError(f"{name}: provider response is not a ZIP")
                    temporary.replace(path)
                    return path
                finally:
                    temporary.unlink(missing_ok=True)
        except (OSError, ValueError):
            if attempt == 2:
                raise
            sleep(2 ** attempt)


def ring_coords(ring):
    if ring is None:
        return []
    values = ring.findtext(".//" + GML + "posList", "")
    coords = list(map(float, values.split()))
    if len(coords) % 3:
        raise ValueError("Expected a sequence of XYZ coordinates")
    points = []
    for vertex in zip(coords[::3], coords[1::3], coords[2::3]):
        if not points or vertex != points[-1]:
            points.append(vertex)
    if len(points) > 1 and points[0] == points[-1]:
        points.pop()
    return points


def normal_vector(ring):
    # Translate before computing polygon area so UTM northings do not lose precision.
    e, n, h = ring[0]
    points = [(x - e, y - n, z - h) for x, y, z in ring]
    nx = ny = nz = 0.0
    for (a, b, c), (d, e, f) in zip(points, points[1:]):
        nx += b * f - c * e
        ny += c * d - a * f
        nz += a * e - b * d
    return nx, ny, nz


def cross_2d(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def triangulate(polygon):
    outer = ring_coords(polygon.find(GML + "exterior"))
    if len(outer) < 3:
        return None
    holes = [ring for boundary in polygon.findall(GML + "interior")
             if len(ring := ring_coords(boundary)) >= 3]
    normal = normal_vector(outer)
    magnitude = math.hypot(*normal)
    if magnitude < 1e-8:
        return None
    if len(outer) == 3 and not holes:
        return outer, (0, 1, 2)

    axis = max(range(3), key=lambda index: abs(normal[index]))
    u, v = (axis + 1) % 3, (axis + 2) % 3
    points = outer + [vertex for ring in holes for vertex in ring]
    flat = [(vertex[u] - outer[0][u], vertex[v] - outer[0][v]) for vertex in points]
    winding = math.copysign(1, normal[axis])
    if len(points) == 4 and not holes:
        if cross_2d(flat[0], flat[1], flat[2]) * winding > 0 and \
                cross_2d(flat[0], flat[2], flat[3]) * winding > 0:
            return points, (0, 1, 2, 0, 2, 3)

    ends = np.cumsum([len(outer), *(len(ring) for ring in holes)], dtype=np.uint32)
    raw_indices = mapbox_earcut.triangulate_float64(np.asarray(flat, dtype=np.float64), ends).tolist()
    indices = []
    for a, b, c in zip(raw_indices[::3], raw_indices[1::3], raw_indices[2::3]):
        area = cross_2d(flat[a], flat[b], flat[c]) * winding
        if abs(area) > 1e-9:
            indices.extend((a, b, c) if area > 0 else (a, c, b))
    return (points, indices) if indices else None


def read_tile(archive_path, origin):
    geometry = {key: (array("f"), array("I")) for key in SURFACES}
    east, north = origin
    buildings = skipped = 0
    with zipfile.ZipFile(archive_path) as archive:
        members = [name for name in archive.namelist() if Path(name).suffix.lower() in (".gml", ".xml")]
        if len(members) != 1:
            raise ValueError("Expected one CityGML document per official tile")
        with archive.open(members[0]) as stream:
            events = ET.iterparse(stream, events=("start", "end"))
            _, root = next(events)
            for event, member in events:
                if event != "end" or member.tag != CORE + "cityObjectMember":
                    continue
                building = member.find(BLDG + "Building")
                if building is not None:
                    has_triangles = False
                    for surface in building.iter():
                        if surface.tag not in geometry:
                            continue
                        xyz, triangles = geometry[surface.tag]
                        for polygon in surface.iter(GML + "Polygon"):
                            mesh = triangulate(polygon)
                            if mesh is None:
                                skipped += 1
                                continue
                            points, indices = mesh
                            start = len(xyz) // 3
                            for e, n, h in points:
                                xyz.extend((e - east, h, north - n))
                            triangles.extend(start + index for index in indices)
                            has_triangles = True
                    buildings += has_triangles
                root.remove(member)
            envelope = root.find(GML + "boundedBy/" + GML + "Envelope")
            if envelope is None or envelope.get("srsName") != "urn:adv:crs:ETRS89_UTM33*DE_DHHN2016_NH":
                raise ValueError("Unexpected LoD2 coordinate system")
    return geometry, buildings, skipped


def glb_write(path, geometry, origin, counts):
    model = {
        "asset": {"version": "2.0", "generator": "BerlinWorld CityGML LoD2 exporter",
                  "copyright": ATTRIBUTION},
        "scene": 0, "scenes": [{"nodes": [0], "extras": {
            "horizontal_crs": "EPSG:25833", "vertical_crs": "DHHN2016",
            "origin_easting": origin[0], "origin_northing": origin[1], "license": LICENSE,
        }}],
        "nodes": [{"mesh": 0, "name": path.stem}],
        "meshes": [{"primitives": [], "extras": counts}],
        "materials": [], "bufferViews": [], "accessors": [],
    }
    binary = bytearray()

    def attribute(values, shape, dtype, target, limits=None):
        data = np.asarray(values, dtype=dtype).tobytes()
        view = len(model["bufferViews"])
        model["bufferViews"].append({"buffer": 0, "byteOffset": len(binary),
                                     "byteLength": len(data), "target": target})
        binary.extend(data)
        index = len(model["accessors"])
        element_count = len(values) // 3 if shape == "VEC3" else len(values)
        accessor = {"bufferView": view, "componentType": 5126 if dtype == "<f4" else 5125,
                    "count": element_count, "type": shape}
        if limits is not None:
            accessor["min"], accessor["max"] = limits
        model["accessors"].append(accessor)
        return index

    for key, (xyz, triangles) in geometry.items():
        if not triangles:
            continue
        name, color = SURFACES[key]
        material = len(model["materials"])
        model["materials"].append({"name": name, "pbrMetallicRoughness": {
            "baseColorFactor": color, "roughnessFactor": 0.94, "metallicFactor": 0,
        }})
        data = np.asarray(xyz).reshape(-1, 3)
        # CityGML may describe a slightly non-planar face. Let glTF readers
        # derive flat normals from the final triangles.
        model["meshes"][0]["primitives"].append({
            "attributes": {"POSITION": attribute(xyz, "VEC3", "<f4", 34962,
                                                 (data.min(0).tolist(), data.max(0).tolist()))},
            "indices": attribute(triangles, "SCALAR", "<u4", 34963),
            "material": material,
        })
    model["buffers"] = [{"byteLength": len(binary)}]
    header = json.dumps(model, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    header += b" " * (-len(header) % 4)
    with path.open("wb") as file:
        file.write(struct.pack("<4sIII4s", b"glTF", 2, 28 + len(header) + len(binary),
                               len(header), b"JSON"))
        file.write(header)
        file.write(struct.pack("<I4s", len(binary), b"BIN\0"))
        file.write(binary)


def export_tile(tile, cache, out, offline):
    name, url, bounds = tile
    origin = [bounds[0] + 500, bounds[1] + 500]
    geometry, buildings, skipped = read_tile(archive_for(name, url, cache, offline), origin)
    triangles = sum(len(mesh[1]) // 3 for mesh in geometry.values())
    counts = {"buildings": buildings, "triangles": triangles, "degeneratePolygons": skipped}
    file_name = name + ".glb" if triangles else None
    if file_name:
        glb_write(out / file_name, geometry, origin, counts)
    return {"id": name, "file": file_name, "source": url, "bounds": bounds,
            "origin": origin, **counts}


def write_manifest(out, place, places, feed, expected, results, errors):
    west, south = places["Berlin"][:2]
    manifest = {
        "format": "berlin-lod2-glb-v1", "place": place, "crs": "EPSG:25833", "verticalCrs": "DHHN2016",
        "sourceFeed": FEED_URL, "sourceUpdated": feed.findtext(ATOM + "updated"),
        "license": LICENSE, "attribution": ATTRIBUTION, "places": places,
        "dayzOrigin": [west, south], "expectedTiles": expected,
        "tiles": sorted(results, key=lambda tile: tile["id"]), "errors": errors,
    }
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=out, delete=False) as staged:
        staged.write(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    Path(staged.name).replace(out / "manifest.json")
    for metric in ("buildings", "triangles", "degeneratePolygons"):
        print(f"{metric}: {sum(tile[metric] for tile in results):,}")


def build(args):
    places = area_catalog()
    place = next((name for name in places if name.casefold() == args.place.casefold()), None)
    if not place:
        raise ValueError("Choose Berlin or Hackescher Markt")
    feed = load_catalog(args.feed)
    tiles = select_tiles(feed, places[place], place == "Berlin")
    args.cache.mkdir(parents=True, exist_ok=True)
    args.out.mkdir(parents=True, exist_ok=False)
    results = []
    errors = []
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        work = {pool.submit(export_tile, tile, args.cache, args.out, args.offline): tile[0]
                for tile in tiles}
        for done, future in enumerate(as_completed(work), 1):
            try:
                results.append(future.result())
            except (OSError, ValueError, ET.ParseError, zipfile.BadZipFile) as error:
                errors.append({"tile": work[future], "error": str(error)})
            if done % 25 == 0 or done == len(tiles):
                print(f"{done}/{len(tiles)} tiles processed ({len(errors)} errors)", flush=True)
    write_manifest(args.out, place, places, feed, len(tiles), results, errors)
    if errors:
        raise ValueError(f"{len(errors)} tiles failed; see {args.out / 'manifest.json'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--place", default="Hackescher Markt", help="Berlin or Hackescher Markt")
    parser.add_argument("--cache", type=Path, default=ROOT / "RawData/LoD2")
    parser.add_argument("--out", type=Path, required=True, help="New output directory")
    parser.add_argument("--feed", type=Path, help="Optional cached official ATOM index")
    parser.add_argument("--offline", action="store_true", help="Read source ZIPs from the cache")
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1))
    args = parser.parse_args()
    try:
        build(args)
    except (OSError, ValueError, ET.ParseError) as error:
        parser.exit(1, f"LoD2 export failed: {error}\n")


if __name__ == "__main__":
    main()
