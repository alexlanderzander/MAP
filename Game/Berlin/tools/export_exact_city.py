#!/usr/bin/env python3
"""Export the surveyed CityGML surfaces around Berlin-Mitte to Godot-ready GLB."""

import argparse
from array import array
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


PROJECT = Path(__file__).resolve().parents[1]
MAP = PROJECT.parents[1]
TERRAIN_TOOLS = MAP / "tools" / "dayz_terrain"
sys.path[:0] = [str(TERRAIN_TOOLS), str(TERRAIN_TOOLS / "dayz_assets")]
from citygml import buildings, GML
from lod2 import ATTRIBUTION, LICENSE, SURFACES, glb_write, triangulate


ORIGIN = (391500, 5820500)
TILES = tuple((east, north) for east in range(390, 393) for north in range(5819, 5822))


def export_tile(item):
    (east, north), cache, destination, excluded_ids = item
    name = f"LoD2_{east}_{north}"
    origin = (east * 1000 + 500, north * 1000 + 500)
    geometry = {key: (array("f"), array("I")) for key in SURFACES}
    counts = {"buildings": 0, "triangles": 0, "skipped_polygons": 0}
    omitted = []
    for building in buildings(cache / f"{name}.zip"):
        identifier = building.get(GML + "id")
        if identifier in excluded_ids:
            omitted.append(identifier)
            continue
        has_geometry = False
        for surface in building.iter():
            if surface.tag not in geometry:
                continue
            xyz, triangles = geometry[surface.tag]
            for polygon in surface.iter(GML + "Polygon"):
                mesh = triangulate(polygon)
                if mesh is None:
                    counts["skipped_polygons"] += 1
                    continue
                vertices, indices = mesh
                offset = len(xyz) // 3
                for e, n, height in vertices:
                    xyz.extend((e - origin[0], height, origin[1] - n))
                triangles.extend(offset + index for index in indices)
                counts["triangles"] += len(indices) // 3
                has_geometry = True
        counts["buildings"] += has_geometry
    if not counts["buildings"] or not counts["triangles"]:
        raise ValueError(f"No building geometry in {name}")
    path = destination / (name + ".glb")
    glb_write(path, geometry, origin, counts)
    tile = {"id": name, "file": path.name,
            "center": [origin[0] - ORIGIN[0], ORIGIN[1] - origin[1]],
            "sourceUrl": f"https://gdi.berlin.de/data/a_lod2/atom/{name}.zip",
            **counts, "excludedNativeIds": sorted(omitted), "bytes": path.stat().st_size}
    print(f"{name}: {counts['buildings']:,} buildings, {counts['triangles']:,} triangles", flush=True)
    return tile


def build(cache, native_footprints, out, jobs):
    if out.exists():
        raise ValueError(f"Output directory already exists: {out}")
    footprints = json.loads(native_footprints.read_text(encoding="utf-8"))
    excluded = set(footprints["cityGmlFootprints"])
    if not excluded:
        raise ValueError("The native building exclusion catalog is empty")
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as temp:
        destination = Path(temp) / "exact_city"
        destination.mkdir()
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            tiles = list(pool.map(export_tile, ((tile, cache, destination, excluded) for tile in TILES)))
        found_excluded = {identifier for tile in tiles for identifier in tile["excludedNativeIds"]}
        if found_excluded != excluded:
            raise ValueError(f"Native building IDs outside the exact tile coverage: {sorted(excluded - found_excluded)}")
        manifest = {"format": "berlin-godot-exact-buildings-1", "origin": ORIGIN,
                    "tileSize": 1000, "crs": "EPSG:25833", "verticalDatum": "DHHN2016",
                    "attribution": ATTRIBUTION, "license": LICENSE, "tiles": tiles,
                    "buildings": sum(tile["buildings"] for tile in tiles),
                    "triangles": sum(tile["triangles"] for tile in tiles),
                    "bytes": sum(tile["bytes"] for tile in tiles),
                    "excludedNativeIds": sorted(found_excluded)}
        (destination / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        destination.rename(out)
    print(f"Nine exact tiles staged in {out}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=MAP / "RawData" / "LoD2")
    parser.add_argument("--native-footprints", type=Path, default=PROJECT / "data" / "native_details" / "lod2_footprints.json")
    parser.add_argument("--out", type=Path, default=PROJECT / "assets" / "exact_city")
    parser.add_argument("--jobs", type=int, default=4, choices=range(1, 9))
    args = parser.parse_args()
    try:
        build(args.cache, args.native_footprints, args.out, args.jobs)
    except (OSError, KeyError, ValueError) as error:
        parser.exit(1, f"Could not export Berlin's exact building geometry: {error}\n")


if __name__ == "__main__":
    main()
