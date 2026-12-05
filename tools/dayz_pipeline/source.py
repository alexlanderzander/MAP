"""Extract a single Berlin LoD2 building and register its surveyed geometry on berlinfull."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import sys
from tempfile import NamedTemporaryFile

HERE = Path(__file__).resolve().parent
AREA = HERE.parents[1] / "DataSources/berlin_dayz_area.json"
DEFAULT_SOURCE = HERE / "fixtures/DEBE01YYK00005P3.json"
sys.path.insert(0, str(HERE.parent / "dayz_terrain/dayz_assets"))
from citygml import BLDG, CORE, GML, buildings, rings

SURFACES = {"GroundSurface": "ground", "WallSurface": "wall", "RoofSurface": "roof"}
TILE_NAME = re.compile(r"LoD2_[0-9]{3}_[0-9]{4}")


def extract(archive, building_id):
    """Keep absolute source coordinates. Read to EOF to validate the archive CRS."""
    tile = archive.stem
    if not TILE_NAME.fullmatch(tile):
        raise ValueError("Use the official tile filename LoD2_EEE_NNNN.zip")
    matches = [feature for feature in buildings(archive) if feature.get(GML + "id") == building_id]
    if len(matches) != 1:
        raise ValueError(f"{archive}: expected one {building_id}, found {len(matches)}")
    building = matches[0]
    surfaces = {name: [] for name in SURFACES.values()}
    for tag, kind in SURFACES.items():
        for surface in building.iter(BLDG + tag):
            for polygon in surface.iter(GML + "Polygon"):
                boundaries = list(rings(polygon))
                if len(boundaries) != 1:
                    raise ValueError(f"{building_id}: polygons with holes need a different mesher")
                surfaces[kind].append(boundaries[0])
    tags = {}
    for key, element in (("function", "function"), ("roof_type", "roofType"),
                         ("storeys", "storeysAboveGround")):
        value = building.findtext(BLDG + element)
        if value is not None:
            tags[key] = value
    with archive.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    return {
        "schema": 1, "id": building_id, "crs": "EPSG:25833", "vertical_crs": "DHHN2016",
        "source": {"tile": tile, "url": f"https://gdi.berlin.de/data/a_lod2/atom/{tile}.zip",
                   "archive_sha256": checksum, "created": building.findtext(CORE + "creationDate"),
                   "attribution": "3D-Gebäudemodelle LoD2, Geoportal Berlin, dl-de/zero-2-0",
                   "license": "https://www.govdata.de/dl-de/zero-2-0"},
        "tags": tags, "surfaces_utm": surfaces,
    }


def normalize(record, area):
    if (record["schema"] != 1 or record["crs"] != area["crs"] or
            record["crs"] != "EPSG:25833" or record["vertical_crs"] != "DHHN2016"):
        raise ValueError("Berlin pilot requires EPSG:25833 and DHHN2016 metres")
    surfaces = record["surfaces_utm"]
    if len(surfaces["ground"]) != 1 or not surfaces["wall"] or not surfaces["roof"]:
        raise ValueError("Pilot requires one ground polygon, walls and a roof")
    ground = surfaces["ground"][0]
    points = [point for kind in SURFACES.values() for ring in surfaces[kind] for point in ring]
    if any(len(point) != 3 or not all(map(math.isfinite, point)) for point in points):
        raise ValueError("Invalid 3D source vertex")
    if any(len(ring) < 3 for polygons in surfaces.values() for ring in polygons):
        raise ValueError("Degenerate source face")
    west, south, east, north = area["bbox"]
    if any(not (west <= x <= east and south <= y <= north) for x, y, _ in points):
        raise ValueError("Source geometry falls outside berlinfull")
    xs, ys, zs = zip(*ground)
    if max(zs) - min(zs) > 0.005:
        raise ValueError("This pilot needs a level source foundation")
    origin = [(min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, min(zs)]
    origin = [round(value, 6) for value in origin]
    local = {kind: [[[round(value - pivot, 6) for value, pivot in zip(point, origin)]
                     for point in ring] for ring in surfaces[kind]] for kind in SURFACES.values()}
    footprint = [xyz[:2] for xyz in local["ground"][0]]
    turns = []
    for i, p in enumerate(footprint):
        q, r = footprint[(i+1) % len(footprint)], footprint[(i+2) % len(footprint)]
        turns.append((q[0]-p[0])*(r[1]-q[1]) - (q[1]-p[1])*(r[0]-q[0]))
    if all(value < -1e-8 for value in turns):
        footprint.reverse()
    elif not all(value > 1e-8 for value in turns):
        raise ValueError("Pilot supports a strictly convex ground ring")
    dayz = [round(origin[0] - west, 6), origin[2], round(origin[1] - south, 6)]
    tb_e, tb_n = area["terrainBuilderOrigin"]
    terrain_builder = [round(tb_e + dayz[0], 6), round(tb_n + dayz[2], 6), dayz[1]]
    # Test the complete model + placement transform at the precision of the game model.
    def float32(x):
        return struct.unpack("<f", struct.pack("<f", x))[0]
    anchor = [west + float32(dayz[0]), south + float32(dayz[2]), float32(dayz[1])]
    max_error = max(math.dist(p, [a + float32(c) for a, c in zip(anchor, vertex)])
                    for kind in SURFACES.values()
                    for raw, localized in zip(surfaces[kind], local[kind])
                    for p, vertex in zip(raw, localized))
    if max_error > 0.01:
        raise ValueError(f"Placement round-trip error exceeds one centimetre: {max_error:.5f} m")
    return {"id": record["id"], "source": record["source"], "tags": record["tags"],
            "crs": record["crs"], "vertical_crs": record["vertical_crs"], "world": area["world"],
            "origin_utm": origin, "dayz_xyz": dayz, "terrain_builder": terrain_builder,
            "roundtrip_error_m": max_error, "footprint": footprint,
            "height_m": round(max(v[2] for r in local["roof"] for v in r), 6),
            "roof_surfaces": local["roof"], "wall_surfaces": local["wall"]}


def load_building(path=None, *, roof_dir=None, include_roof=True):
    path = Path(path) if path is not None else DEFAULT_SOURCE
    result = normalize(json.loads(path.read_text(encoding="utf-8")),
                       json.loads(AREA.read_text(encoding="utf-8")))
    if not re.fullmatch(r"[a-zA-Z0-9_]+", result["id"]):
        raise ValueError("Invalid CityGML building identifier")
    evidence = Path(roof_dir or path.parent) / f"{result['id']}-roof.json"
    if include_roof and evidence.exists():
        result.update(read_roof(result, evidence))
    return result


def read_roof(building, manifest):
    meta = json.loads(manifest.read_text(encoding="utf-8"))
    if (meta["building_id"] != building["id"] or meta["crs"] != building["crs"]
            or meta["axis"] != "north-up" or meta["geometry_archive_sha256"] != building["source"]["archive_sha256"]):
        raise ValueError("Roof evidence does not match the selected source")
    filename = meta["file"]
    if Path(filename).name != filename or not filename.endswith(".png"):
        raise ValueError("Expected a sibling roof PNG")
    image = (manifest.parent / filename).resolve()
    if hashlib.sha256(image.read_bytes()).hexdigest() != meta["sha256"]:
        raise ValueError("Roof evidence checksum mismatch")
    west, south, east, north = meta["bounds"]
    e, n, _ = building["origin_utm"]
    if not all(west <= e+x <= east and south <= n+y <= north
               for face in building["roof_surfaces"] for x, y, _ in face):
        raise ValueError("Roof image does not cover the selected building")
    repo = AREA.parents[1]
    display_path = image.relative_to(repo) if image.is_relative_to(repo) else image
    return {"roof_image": str(display_path), "roof_image_bounds": meta["bounds"], "roof_evidence": meta}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--building-id", required=True)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    feature = extract(args.archive, args.building_id)
    normalize(feature, json.loads(AREA.read_text(encoding="utf-8")))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=args.out.parent, suffix=".part", encoding="utf-8", delete=False) as stream:
        staged = Path(stream.name)
        try:
            json.dump(feature, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
            stream.close()
            staged.replace(args.out)
        finally:
            staged.unlink(missing_ok=True)
