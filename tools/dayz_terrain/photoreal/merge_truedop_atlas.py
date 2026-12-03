#!/usr/bin/env python3
"""Blend a verified TrueDOP crop into a new BerlinFull Terrain Builder texture package."""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING
import zlib

from truedop_tiles import (
    CELL, LICENSE, MAX_SOURCE_PIXELS, NATIVE_CELL, NATIVE_GRID, PRODUCTS, ROOT,
    SQ_METRE_PIXELS, digest, intersection, load_json, worldfile, write_json, write_png,
)

if TYPE_CHECKING:
    import numpy as np


CONTEXT = 8


@dataclass(eq=False)
class AtlasPatch:
    window: list[int]
    bounds: list[int]
    source: dict
    transition: int
    photo: np.ndarray
    weight: np.ndarray
    original: np.ndarray
    merged: np.ndarray


def require_rgb8(path, width, height):
    with path.open("rb") as stream:
        header = stream.read(33)
    if (header[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" or len(header) != 33
            or struct.unpack(">IIBBBBB", header[16:29]) != (width, height, 8, 2, 0, 0, 0)):
        raise ValueError(f"{path}: expected a {width}×{height} RGB8 PNG")


def read_rgb(path, width, height):
    import numpy as np

    require_rgb8(path, width, height)
    data = subprocess.check_output(["vips", "rawsave", f"{path}[access=sequential]", "/dev/stdout"])
    return np.frombuffer(data, dtype=np.uint8).reshape(height, width, 3)


def source_receipt(ortho):
    receipt = ortho / "truedop-crop.json"
    if receipt.is_file():
        crop = load_json(receipt)
        if crop["format"] != "berlin-truedop-checked-crop-1":
            raise ValueError(f"{receipt}: expected a verified TrueDOP crop")
        sources = crop["sources"]
        offset = crop["pixelOffsetInSatellite"]
    else:
        receipt = ortho / "proof.json"
        crop = load_json(receipt)
        if crop["format"] != "berlin-truedop-2026-single-member-proof-1":
            raise ValueError(f"{receipt}: expected a verified TrueDOP single-member crop")
        sources = [{"archive": crop["archive"]["path"], "member": crop["member"]["name"],
                    "memberSha256": crop["member"]["sha256"], "memberCrc32": crop["member"]["crc32"],
                    "sourceNoData": crop["member"]["sourceNoData"]}]
        offset = crop["pixelOffsetInSatelliteColRow"]
    products = {Path(source["archive"]).parts[0] for source in sources}
    if len(products) != 1 or not products <= PRODUCTS.keys():
        raise ValueError(f"{receipt}: expected one official TrueDOP product")
    _, product, feed_url = PRODUCTS[products.pop()]
    source = {"product": product, "feedUrl": feed_url, "feedSha256": crop["feedSha256"],
              "license": LICENSE, "cropProofSha256": digest(receipt), "sources": sources}
    return crop, offset, source


def crop_window(frame, spacing, crop, offset, expected_bounds):
    bounds = crop["boundsUtm"]
    if (crop["frameUtm"] != frame or crop["sourceCellM"] != CELL or crop["license"] != LICENSE
            or crop["satelliteGrid"] != NATIVE_GRID or crop["satelliteCellM"] != NATIVE_CELL
            or any(type(edge) is not int for edge in bounds) or intersection(frame, bounds) != tuple(bounds)
            or expected_bounds is not None and bounds != expected_bounds):
        raise ValueError("The verified crop must match BerlinFull and the requested bounds")
    west, south, east, north = bounds
    distances = [west - frame[0], frame[3] - north, east - frame[0], frame[3] - south]
    if any(value % spacing for value in distances) or [value // NATIVE_CELL for value in distances[:2]] != offset:
        raise ValueError("The crop is misaligned with the satellite grid")
    width, height = (east - west) * SQ_METRE_PIXELS, (north - south) * SQ_METRE_PIXELS
    if ((crop["sourceWidth"], crop["sourceHeight"]) != (width, height)
            or crop["coveredSourcePixels"] != width * height or width * height > MAX_SOURCE_PIXELS):
        raise ValueError("The verified source crop is incomplete or exceeds the pixel budget")
    return [value // spacing for value in distances]


def source_pixels(ortho, crop, spacing, width, height):
    west, _, _, north = crop["boundsUtm"]
    for stem, metres in (("orthophoto-rgb", CELL), ("satellite-patch-3m", NATIVE_CELL)):
        for suffix in (".png", ".pgw"):
            path = ortho / (stem + suffix)
            if digest(path) != crop["fileSha256"][path.name]:
                raise ValueError(f"{path}: verification checksum differs")
        world_path = ortho / (stem + ".pgw")
        if list(map(float, world_path.read_text().split())) != [metres, 0, 0, -metres, west + metres / 2, north - metres / 2]:
            raise ValueError(f"{world_path}: incorrect pixel origin")
    if spacing == NATIVE_CELL:
        return read_rgb(ortho / "satellite-patch-3m.png", width, height)
    step = spacing * SQ_METRE_PIXELS
    fine = read_rgb(ortho / "orthophoto-rgb.png", width * step, height * step)
    sums = fine.reshape(height, step, width, step, 3).sum(axis=(1, 3), dtype="uint32")
    return ((sums + step**2 // 2) // step**2).astype("uint8")


def crossing_energy(patch, outside):
    import numpy as np

    edges = {"north": patch[0], "south": patch[-1], "west": patch[:, 0], "east": patch[:, -1]}
    return {side: round(float(np.abs(values.astype(np.int16) - outside[side]).mean()), 3)
            for side, values in edges.items()}


def prepare_patch(ortho, profile, frame, grid, spacing, expected_bounds):
    import numpy as np

    crop, offset, source = source_receipt(ortho)
    if (crop["world"], crop["crs"]) != (profile["world"], profile["crs"]):
        raise ValueError("The verified crop uses a different world or projection")
    window = crop_window(frame, spacing, crop, offset, expected_bounds)
    x0, y0, x1, y1 = window
    width, height = x1 - x0, y1 - y0
    if min(x0, y0, grid - x1, grid - y1) < CONTEXT or min(width, height) < 3:
        raise ValueError("The crop and visual context must fit within the atlas")
    photo = source_pixels(ortho, crop, spacing, width, height)
    transition = min(24 // spacing, (min(width, height) - 1) // 2)
    row, col = np.ogrid[:height, :width]
    distance = np.minimum(np.minimum(row, height - 1 - row), np.minimum(col, width - 1 - col))
    t = np.minimum(distance, transition)
    weight = (t**2 * (3 * transition - 2 * t))[:, :, None]
    original = np.empty((height + 2 * CONTEXT, width + 2 * CONTEXT, 3), dtype=np.uint8)
    return AtlasPatch(window, crop["boundsUtm"], source, transition, photo, weight, original, np.empty_like(photo))


def merged_scanlines(stream, grid, patches):
    import numpy as np

    starts, ends = defaultdict(list), defaultdict(list)
    for patch in patches:
        starts[patch.window[1] - CONTEXT].append(patch)
        ends[patch.window[3] + CONTEXT].append(patch)
    active = []
    for row in range(grid):
        original = stream.read(grid * 3)
        if len(original) != grid * 3:
            raise ValueError(f"Source atlas ended before row {row}")
        for patch in ends.get(row, ()):
            active.remove(patch)
        active.extend(starts.get(row, ()))
        if not active:
            yield original
            continue
        merged = bytearray(original)
        original_pixels = np.frombuffer(original, dtype=np.uint8).reshape(grid, 3)
        for patch in active:
            x0, y0, x1, y1 = patch.window
            local = row - y0
            context_row = patch.original[local + CONTEXT]
            context_row[:] = original_pixels[x0 - CONTEXT:x1 + CONTEXT]
            if 0 <= local < y1 - y0:
                previous = context_row[CONTEXT:-CONTEXT]
                weight = patch.weight[local]
                denominator = patch.transition**3
                values = (patch.photo[local] * weight + previous * (denominator - weight) + denominator // 2) // denominator
                patch.merged[local] = values
                merged[3 * x0:3 * x1] = patch.merged[local].tobytes()
        yield merged
    if stream.read(1):
        raise ValueError("Source atlas contains pixels after the last row")


def png_chunk(stream, kind, payload):
    stream.write(struct.pack(">I", len(payload)))
    stream.write(kind)
    stream.write(payload)
    stream.write(struct.pack(">I", zlib.crc32(payload, zlib.crc32(kind))))


def write_atlas(satellite, target, grid, patches):
    # libvips decodes sequentially. Filter type 0 writes the RGB bytes of each row as supplied.
    with target.open("xb") as stream, subprocess.Popen(
        ["vips", "rawsave", f"{satellite}[access=sequential]", "/dev/stdout"], stdout=subprocess.PIPE
    ) as decoder:
        try:
            stream.write(b"\x89PNG\r\n\x1a\n")
            png_chunk(stream, b"IHDR", struct.pack(">IIBBBBB", grid, grid, 8, 2, 0, 0, 0))
            compressor = zlib.compressobj(level=4)
            for row in merged_scanlines(decoder.stdout, grid, patches):
                block = compressor.compress(b"\0" + row)
                if block:
                    png_chunk(stream, b"IDAT", block)
            if decoder.wait():
                raise ValueError("libvips could not decode the source atlas")
            png_chunk(stream, b"IDAT", compressor.flush())
            png_chunk(stream, b"IEND", b"")
        except BaseException:
            decoder.kill()
            raise


def save_comparison(target, patch, name, spacing, checksums):
    import numpy as np

    c = CONTEXT
    original, photo, merged = patch.original, patch.photo, patch.merged
    parent = original[c:-c, c:-c]
    outside = {"north": original[c - 1, c:-c], "south": original[-c, c:-c],
               "west": original[c:-c, c - 1], "east": original[c:-c, -c]}
    panels = []
    for pixels in (parent, photo, merged):
        panel = original.copy()
        panel[c:-c, c:-c] = pixels
        panels.append(panel.repeat(3, axis=0).repeat(3, axis=1))
    write_png(target / name, np.concatenate(panels, axis=1))
    return {
        **patch.source, "parentFileSha256": checksums, "boundsUtm": patch.bounds,
        "pixelWindowColRow": patch.window, "transitionMetres": patch.transition * spacing,
        "transitionRule": "cubic smoothstep RGB8 inside the crop with zero at the outermost ring",
        "updatedPixelsInWindow": int(np.count_nonzero(np.any(merged != parent, axis=2))),
        "edgeMeanRgbDifference": {"parent": crossing_energy(parent, outside),
                                  "hard": crossing_energy(photo, outside),
                                  "blended": crossing_energy(merged, outside)},
    }


def prepare_atlas(base, profile_path, ortho_paths, output, expected_bounds):
    from pyproj import CRS

    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    profile_file = load_json(profile_path)
    profile = profile_file.get("orthophoto", profile_file)
    area_profile = load_json(ROOT / "DataSources" / "berlin_dayz_area.json")
    frame = area_profile["bbox"]
    grid = profile["textureGrid"]
    if (type(grid) is not int or grid not in (8192, NATIVE_GRID)
            or any(profile.get(key) != area_profile[key] for key in ("world", "crs", "bbox", "terrainBuilderOrigin"))):
        raise ValueError("The source atlas must use the official BerlinFull frame and an 8K or 16K grid")
    spacing = (frame[2] - frame[0]) // grid
    if profile.get("metresPerPixel") != spacing or spacing * grid != frame[3] - frame[1]:
        raise ValueError("Source profile has incorrect pixel spacing")
    patches = [prepare_patch(ortho, profile, frame, grid, spacing, expected_bounds) for ortho in ortho_paths]
    if any(intersection(left.window, right.window) for left, right in combinations(patches, 2)):
        raise ValueError("TrueDOP crops in the same batch must not overlap")
    satellite = base / "satellite_lco.png"
    mask = base / "mask_lca.png"
    checksums = profile["fileSha256"]
    for path in (satellite, mask):
        require_rgb8(path, grid, grid)
        if digest(path) != checksums[path.name]:
            raise ValueError(f"{path}: checksum differs from the original profile")
    with TemporaryDirectory(prefix=".truedop-merge-", dir=output.parent) as temp:
        target = Path(temp) / "output"
        target.mkdir()
        staged_satellite = target / satellite.name
        write_atlas(satellite, staged_satellite, grid, patches)
        require_rgb8(staged_satellite, grid, grid)
        staged_mask = target / mask.name
        shutil.copyfile(mask, staged_mask)
        worldfile(target / "satellite_lco.pgw", frame, spacing)
        projection = CRS.from_user_input(profile["crs"]).to_wkt(version="WKT1_GDAL")
        (target / "satellite_lco.prj").write_text(projection + "\n", encoding="utf-8")
        earlier = profile.pop("trueDopPatch", None)
        history = list(profile.get("trueDopPatches", [earlier] if earlier else []))
        for index, patch in enumerate(patches, 1):
            suffix = "" if len(patches) == 1 else f"-{index:04d}"
            name = f"comparison{suffix}-base-hard-blended.png"
            history.append(save_comparison(target, patch, name, spacing, checksums))
        write_json(target / "photoreal.json", {
            **profile, "fileSha256": {satellite.name: digest(staged_satellite), mask.name: digest(staged_mask)},
            "trueDopPatches": history,
        })
        if output.exists() or output.is_symlink():
            raise FileExistsError(output)
        target.rename(output)
    print(f"Staged {grid}² with {len(patches)} verified orthophoto crops")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "profile", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--ortho", action="append", type=Path, required=True,
                        help="Verified TrueDOP crop directory. Repeat for multiple non-overlapping crops")
    parser.add_argument("--bounds", nargs=4, type=int, metavar=("WEST", "SOUTH", "EAST", "NORTH"),
                        help="Require these exact bounds from the verified crop receipt")
    args = parser.parse_args()
    if args.bounds and len(args.ortho) != 1:
        parser.error("--bounds can be used with a single --ortho directory")
    prepare_atlas(args.base, args.profile, args.ortho, args.out, args.bounds)


if __name__ == "__main__":
    main()
