#!/usr/bin/env python3
"""Export the checked 49,152 m Berlin frame as streaming Godot terrain tiles."""

import argparse
from collections import defaultdict
import io
import json
from pathlib import Path
import struct
import tempfile

import numpy as np
from osgeo import gdal
from PIL import Image


ORIGIN = (391500, 5820500)
BBOX = (368000, 5796000, 417152, 5845152)
SIZE = 49152
GRID = 4096
CHUNK = 128
SUBDIVISIONS = GRID // CHUNK


def trees(file):
    groups = defaultdict(list)
    with file.open(encoding="ascii") as source:
        for line in source:
            name, e, n, _, _, _, scale, _ = line.split(";")
            x, z = float(e) - 200000, SIZE - float(n)
            if not (0 <= x < SIZE and 0 <= z < SIZE):
                raise ValueError(f"Tree falls outside the map: {line.rstrip()}")
            span = SIZE // SUBDIVISIONS
            i, j = int(x // span), int(z // span)
            groups[i, j].append((round((x - i * span) * 10), round((z - j * span) * 10),
                                 min(round(float(scale) * 100), 255), int("Pinus" in name)))
    return groups


def export(source, orthophoto, out):
    out.mkdir()
    dgm = gdal.Open(str(source / "berlin-height.tif"))
    if (dgm.GetGeoTransform() != (BBOX[0], 12, 0, BBOX[3], 0, -12)
            or (dgm.RasterXSize, dgm.RasterYSize) != (GRID, GRID)
            or dgm.GetSpatialRef().GetAuthorityCode(None) != "25833"):
        raise ValueError("The terrain does not match the BerlinFull survey grid")
    heights = dgm.ReadAsArray()
    if not np.isfinite(heights).all() or np.any(heights == dgm.GetRasterBand(1).GetNoDataValue()):
        raise ValueError("The Berlin height raster is incomplete")
    # Height samples are centred in the source raster. Adjacent render tiles
    # share the same interpolated grid vertices on their borders.
    padded = np.pad(heights, 1, mode="edge")
    vertices = (padded[:-1, :-1] + padded[:-1, 1:] + padded[1:, :-1] + padded[1:, 1:]) / 4
    vertices = np.round(vertices * 100).astype("<u2")
    photo_metadata = json.loads((orthophoto / "photoreal.json").read_text(encoding="utf-8"))
    if tuple(photo_metadata["bbox"]) != BBOX:
        raise ValueError("Orthophoto bounds differ from BerlinFull")
    photo = Image.open(orthophoto / "satellite_lco.png").convert("RGB")
    if photo.size != (8192, 8192):
        raise ValueError("Use the existing checked 8K orthophoto profile")
    plants = trees(source / "objects-trees.txt")
    pixel_size = photo.width // SUBDIVISIONS
    for row in range(SUBDIVISIONS):
        for col in range(SUBDIVISIONS):
            x, y = col * pixel_size, row * pixel_size
            image = photo.crop((x, y, x + pixel_size, y + pixel_size))
            jpg = io.BytesIO()
            image.save(jpg, format="JPEG", quality=86, subsampling=0)
            a, b = col * CHUNK, row * CHUNK
            tile = vertices[b:b + CHUNK + 1, a:a + CHUNK + 1]
            data = plants.get((col, row), [])
            key = f"{col}_{row}"
            with (out / f"{key}.tbin").open("wb") as file:
                file.write(struct.pack("<4sII", b"BTG1", jpg.tell(), len(data)))
                file.write(tile.tobytes())
                file.write(jpg.getvalue())
                file.write(b"".join(struct.pack("<HHBB", *p) for p in data))
    photo.resize((1024, 1024), Image.Resampling.LANCZOS).save(out / "overview.jpg", quality=88)
    world = {
        "format": 1, "origin": ORIGIN, "bbox": BBOX,
        "bounds": [BBOX[0] - ORIGIN[0], ORIGIN[1] - BBOX[3],
                   BBOX[2] - ORIGIN[0], ORIGIN[1] - BBOX[1]],
        "extent": SIZE, "tilesPerSide": SUBDIVISIONS, "tileMetres": CHUNK * 12,
        "cellsPerTile": CHUNK, "cellMetres": 12,
        "trees": sum(map(len, plants.values())),
        "aerialAttribution": photo_metadata["aerialAttribution"],
        "heightAttribution": json.loads((source / "manifest.json").read_text())["elevationAttribution"],
        "osmAttribution": "© OpenStreetMap contributors, ODbL 1.0",
    }
    (out / "manifest.json").write_text(json.dumps(world, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Exported {SUBDIVISIONS ** 2} terrain tiles and {world['trees']:,} trees.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("terrain", "orthophoto", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    arg = parser.parse_args()
    if arg.out.exists():
        parser.error("--out must be a new directory")
    arg.out.parent.mkdir(parents=True, exist_ok=True)
    gdal.UseExceptions()
    with tempfile.TemporaryDirectory(dir=arg.out.parent) as temp:
        stage = Path(temp) / "terrain"
        export(arg.terrain, arg.orthophoto, stage)
        stage.rename(arg.out)
