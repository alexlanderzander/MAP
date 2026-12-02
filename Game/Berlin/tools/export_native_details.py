#!/usr/bin/env python3
"""Copy surveyed bridge and official LoD2 geometry into the standalone Berlin game."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory


GAME_ORIGIN = (391500, 5820500)
FACADES = ("plaster_oat", "plaster_ochre", "plaster_sage", "plaster_stone", "brick_russet")
FALLBACK_ROOFS = ("roof_clay", "roof_slate")


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def copy_bridge(source, output, label, name):
    data = load_json(source / "geometry.json")
    if data["name"] != name:
        raise ValueError(f"Unexpected bridge model: {source}")
    target = output / f"monbijou_{label}.json"
    write_json(target, data)
    plan = load_json(source / "ProbePlan.json")
    if plan["world"] != "berlinfull" or plan["bridge"] != name:
        raise ValueError(f"Invalid bridge test coordinates: {source}")
    for point in plan["points"]:
        point["x"] = round(point["x"] + 368000 - GAME_ORIGIN[0], 4)
        point["z"] = round(GAME_ORIGIN[1] - (point["z"] + 5796000), 4)
    design = load_json(source / "design.json") if (source / "design.json").is_file() else {}
    return {
        "name": name,
        "path": target.name,
        "roadwayFaces": len(data["roadway"]["faces"]),
        "convexComponents": len(data["colliders"]),
        "verificationPoints": plan["points"],
        "design": {key: design[key] for key in ("officialSibId", "officialDimensionsM", "verticalDatum",
                                                "modelUnderside", "primarySources") if key in design},
    }


def copy_bridge_textures(sources, output):
    dest = output / "bridge_textures"
    dest.mkdir()
    copied = {}
    for source in sources:
        for path in sorted(source.glob("berlin_bridge_*_co.png")):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if path.name in copied and copied[path.name] != digest:
                raise ValueError(f"Conflicting bridge texture: {path.name}")
            if path.name not in copied:
                shutil.copyfile(path, dest / path.name)
                copied[path.name] = digest
    return copied


def copy_building_textures(facades, roofs, output):
    dest = output / "building_textures"
    images = {}
    atlases = {}
    if facades or roofs:
        dest.mkdir()
    if facades:
        for material in (*FACADES, *FALLBACK_ROOFS, "masonry"):
            name = f"berlin_{material}_co.png"
            path = facades / name
            data = path.read_bytes()
            if not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError(f"Invalid façade or roof palette PNG: {path}")
            (dest / name).write_bytes(data)
            images[name] = hashlib.sha256(data).hexdigest()
    if roofs:
        meta = load_json(roofs / "atlas_manifest.json")
        if meta["crs"] != "EPSG:25833":
            raise ValueError("Roof photography must use EPSG:25833")
        for atlas in meta["atlases"].values():
            name = atlas["file"]
            if not re.fullmatch(r"berlin_[a-z0-9_]+_photo_co\.png", name) or name in atlases:
                raise ValueError(f"Unexpected roof atlas name: {name}")
            west, south, east, north = atlas["bounds"]
            if not all(map(math.isfinite, (west, south, east, north))) or not (west < east and south < north):
                raise ValueError(f"Invalid roof atlas bounds: {name}")
            data = (roofs / name).read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if digest != atlas["sha256"] or not data.startswith(b"\x89PNG\r\n\x1a\n"):
                raise ValueError(f"Roof photography checksum or format differs: {name}")
            (dest / name).write_bytes(data)
            images[name] = digest
            atlases[name] = atlas
    return images, atlases


def copy_landmarks(source, output, facades=None, roofs=None):
    data = load_json(source)
    if data["crs"] != "EPSG:25833":
        raise ValueError("LoD2 detail must use EPSG:25833")
    images, atlases = copy_building_textures(facades, roofs, output)
    buildings = []
    footprints = {}
    for item in data["buildings"]:
        building = {key: item[key] for key in ("name", "cityGmlId", "originUtm", "visualSurfaces")}
        if facades:
            seed = int.from_bytes(hashlib.sha256(item["name"].encode()).digest()[:4], "big")
            building["wallMaterial"] = item.get("wallMaterial", FACADES[seed % len(FACADES)])
            building["roofMaterial"] = FALLBACK_ROOFS[(seed // len(FACADES)) % len(FALLBACK_ROOFS)]
            height = item["collisionTop"]
            building["floorHeightMetres"] = min(3.55, max(2.8, height / max(1, round(height / 3.4))))
        if roofs and "roofAtlas" in item:
            atlas = item["roofAtlas"]
            if atlas != atlases.get(atlas["file"]):
                raise ValueError(f"Building and roof photography metadata differ: {item['name']}")
            building["roofAtlas"] = {key: atlas[key] for key in ("file", "bounds")}
        buildings.append(building)
        e, n, _ = building["originUtm"]
        footprints.setdefault(building["cityGmlId"], []).extend(
            [[[round(e + x, 4), round(n + y, 4)] for x, y in outline] for outline in item["collisionComponents"]]
        )
    write_json(output / "lod2_landmarks.json", buildings)
    write_json(output / "lod2_footprints.json", {"crs": data["crs"], "cityGmlFootprints": footprints})
    summary = {"parts": len(buildings), "buildings": len(footprints), "attribution": data["attribution"],
               "license": data["license"], "path": "lod2_landmarks.json"}
    if images:
        summary["texturesSha256"] = images
    if atlases:
        summary["roofPhotography"] = {name: {key: atlas[key] for key in ("bounds", "source")}
                                      for name, atlas in atlases.items()}
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--south", type=Path, required=True, help="Approved southern design containing geometry and ProbePlan")
    parser.add_argument("--north", type=Path, required=True, help="Approved northern design containing geometry and ProbePlan")
    parser.add_argument("--bridge-textures", type=Path, nargs="+", default=[], help="Textures from the approved bridge exports")
    parser.add_argument("--landmarks", type=Path, required=True, help="Geometry export from the official Berlin LoD2 tiles")
    parser.add_argument("--facade-textures", type=Path, help="Optional detailed building palette source PNG directory")
    parser.add_argument("--roof-atlases", type=Path, help="Optional Berlin TrueDOP PNGs and atlas_manifest.json")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        parser.error("--out must be a new directory")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.out.parent) as temp:
        out = Path(temp) / "native_details"
        out.mkdir()
        bridges = [copy_bridge(args.south, out, "south", "berlin_monbijou_sued"),
                   copy_bridge(args.north, out, "north", "berlin_monbijou_nord")]
        textures = copy_bridge_textures(args.bridge_textures, out)
        landmarks = copy_landmarks(args.landmarks, out, args.facade_textures, args.roof_atlases)
        write_json(out / "manifest.json", {"schema": 1, "crs": "EPSG:25833", "originEN": GAME_ORIGIN,
                                           "bridges": bridges, "landmarks": landmarks, "texturesSha256": textures,
                                           "attribution": ["© Geoportal Berlin, dl-de/zero-2-0",
                                                           "© GeoBasis-DE/LGB, dl-de/by-2-0, bearbeitet",
                                                           "© OpenStreetMap contributors, ODbL 1.0"]})
        out.rename(args.out)


if __name__ == "__main__":
    main()
