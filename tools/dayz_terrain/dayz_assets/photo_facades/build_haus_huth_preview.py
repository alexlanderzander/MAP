#!/usr/bin/env python3
"""Project a surveyed photo strip onto the LoD2 rear wall of Haus Huth."""

import argparse
import hashlib
import json
from math import hypot
from pathlib import Path
import subprocess


CITY_GML_ID = "DEBE01YYK0002LW7"
OFFICIAL_PIN = [389703.596220433, 5818826.08106805]
WALL_START_UTM = (389712.188, 5818800.006)
WALL_END_UTM = (389720.131, 5818820.173)
WALL_TOP = 22.942
STRIP_BOTTOM = 15.5
SOURCE_SIZE = (1352, 1711)
PREVIEW_SIZE = (632, 800)
SAMPLE_POINTS = ((19, 127), (607, 147), (609, 337), (14, 322))
TEXTURE_SIZE = (1024, 352)
SOURCE_PHOTO_SHA256 = "2150628c704b99bd871f7f0b2c84e6dc694318333fdb89a9639fefbce4125d2d"
PHOTO_FILE = "andreas-steinhoff-2006.jpg"
TEXTURE_FILE = "haus-huth-fontaneplatz-upper.jpg"
OBJ_FILE = "haus-huth.obj"
MATERIAL_FILE = "haus-huth.mtl"


def sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def make_texture(original, output):
    width, height = TEXTURE_SIZE
    target_points = ((0, 0), (width - 1, 0), (width - 1, height - 1), (0, height - 1))
    source_points = [(x * SOURCE_SIZE[0] / PREVIEW_SIZE[0], y * SOURCE_SIZE[1] / PREVIEW_SIZE[1])
                     for x, y in SAMPLE_POINTS]
    controls = " ".join(f"{x:.6f},{y:.6f},{u},{v}"
                        for (x, y), (u, v) in zip(source_points, target_points))
    subprocess.run([
        "magick", str(original), "-auto-orient", "-virtual-pixel", "edge",
        "-define", f"distort:viewport={width}x{height}+0+0", "-distort", "Perspective", controls,
        "+repage", "-strip", "-quality", "94", str(output),
    ], check=True)
    return source_points


def write_model(building, output):
    east, north, _ = building["originUtm"]
    start = [WALL_START_UTM[0] - east, WALL_START_UTM[1] - north]
    end = [WALL_END_UTM[0] - east, WALL_END_UTM[1] - north]
    width = hypot(end[0] - start[0], end[1] - start[1])
    normal = [(end[1] - start[1]) / width, -(end[0] - start[0]) / width]
    wall = next(surface for surface in building["visualSurfaces"] if surface.get("kind") == "wall")
    corners = [(*start, 0), (*end, 0), (*end, WALL_TOP), (*start, WALL_TOP)]
    for corner in corners:
        if not any(all(abs(a - b) < 0.00001 for a, b in zip(corner, vertex)) for vertex in wall["vertices"]):
            raise ValueError(f"Expected measured LoD2 wall corner {corner}")

    offset = 0.005
    layer = [[x + normal[0] * offset, y + normal[1] * offset, z]
             for x, y, z in [(*start, STRIP_BOTTOM), (*end, STRIP_BOTTOM),
                             (*end, WALL_TOP), (*start, WALL_TOP)]]
    lines = [f"mtllib {MATERIAL_FILE}", f"o {building['name']}", "s off"]
    first = 1
    included = {"wall", "roof", "closure"}
    for surface in building["visualSurfaces"]:
        if surface.get("kind") not in included:
            continue
        lines.extend(f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in surface["vertices"])
        lines += [f"usemtl base-{surface['kind']}"]
        lines.extend("f " + " ".join(str(first + idx) for idx in face) for face in surface["faces"])
        first += len(surface["vertices"])

    lines += ["o haus-huth-fontaneplatz-photo-strip", "usemtl photo-fontaneplatz"]
    lines.extend(f"v {x:.6f} {y:.6f} {z:.6f}" for x, y, z in layer)
    lines.extend(f"vt {u} {v}" for u, v in ((0, 0), (1, 0), (1, 1), (0, 1)))
    lines.append("f " + " ".join(f"{first + i}/{i + 1}" for i in range(4)))
    (output / OBJ_FILE).write_text("\n".join(lines) + "\n", encoding="utf-8")
    (output / MATERIAL_FILE).write_text(
        "newmtl base-wall\nKd 0.66 0.61 0.53\n\n"
        "newmtl base-roof\nKd 0.22 0.16 0.15\n\n"
        "newmtl base-closure\nKd 0.56 0.51 0.45\n\n"
        f"newmtl photo-fontaneplatz\nKd 1.0 1.0 1.0\nmap_Kd {TEXTURE_FILE}\n",
        encoding="utf-8",
    )
    return width, layer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("geometry", type=Path)
    parser.add_argument("source_photo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if sha256(args.source_photo) != SOURCE_PHOTO_SHA256:
        raise ValueError(f"Unexpected source image, expected {PHOTO_FILE}")
    document = json.loads(args.geometry.read_bytes())
    building = next(row for row in document["buildings"] if row["cityGmlId"] == CITY_GML_ID)
    args.output.mkdir()
    width, layer = write_model(building, args.output)
    photo_points = make_texture(args.source_photo, args.output / TEXTURE_FILE)
    proof = {
        "format": "riffy-berlin-photo-facade-preview-1",
        "cityGmlId": CITY_GML_ID, "tile": building["tile"], "anchorUtmEpsg25833": building["originUtm"],
        "anchorDayZ": building["dayzXYZ"], "officialMonumentPinUtm": OFFICIAL_PIN,
        "sourceGeometrySha256": sha256(args.geometry), "wallWidthM": width,
        "wallTopM": WALL_TOP, "photoLowerHeightEstimateM": STRIP_BOTTOM,
        "photoStripLocalEastNorthUp": layer, "photoControlPixels": photo_points,
        "photoSource": {
            "creator": "Andreas Steinhoff", "title": "Berlin-Tiergarten - Haus Huth, Linkstraße.jpg",
            "url": "https://commons.wikimedia.org/wiki/File:Berlin-Tiergarten_-_Haus_Huth,_Linkstra%C3%9Fe.jpg",
            "license": "Attribution-only; derivative work, commercial use and redistribution permitted",
            "modifications": "Perspective-corrected crop of the upper facade",
            "sha256": SOURCE_PHOTO_SHA256,
        },
        "filesSha256": {name: sha256(args.output / name) for name in (TEXTURE_FILE, OBJ_FILE, MATERIAL_FILE)},
        "stage": "editable-photo-projection-preview",
    }
    (args.output / "proof.json").write_text(json.dumps(proof, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
