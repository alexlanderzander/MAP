#!/usr/bin/env python3
"""Blend a verified TrueDOP crop into a new BerlinFull Terrain Builder texture package."""

import argparse
from pathlib import Path
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory

from truedop_tiles import (
    CELL, LICENSE, MAX_SOURCE_PIXELS, NATIVE_CELL, NATIVE_GRID, PRODUCTS, ROOT,
    SQ_METRE_PIXELS, digest, intersection, load_json, worldfile, write_json, write_png,
)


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


def patch_history(profile, patch):
    if "trueDopPatches" in profile:
        earlier = profile["trueDopPatches"]
    elif "trueDopPatch" in profile:
        earlier = [profile["trueDopPatch"]]
    else:
        earlier = []
    return [*earlier, patch]


def prepare_atlas(base, profile_path, ortho, output, expected_bounds):
    import numpy as np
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
    crop, offset, source = source_receipt(ortho)
    if (crop["world"], crop["crs"]) != (profile["world"], profile["crs"]):
        raise ValueError("The verified crop uses a different world or projection")
    window = crop_window(frame, spacing, crop, offset, expected_bounds)
    x0, y0, x1, y1 = window
    width, height = x1 - x0, y1 - y0
    context = 8
    if min(x0, y0, grid - x1, grid - y1) < context or min(width, height) < 3:
        raise ValueError("The crop and visual context must fit within the atlas")

    satellite = base / "satellite_lco.png"
    mask = base / "mask_lca.png"
    checksums = profile["fileSha256"]
    for path in (satellite, mask):
        require_rgb8(path, grid, grid)
        if digest(path) != checksums[path.name]:
            raise ValueError(f"{path}: checksum differs from the original profile")
    photo = source_pixels(ortho, crop, spacing, width, height)
    transition = min(24 // spacing, (min(width, height) - 1) // 2)
    row, col = np.ogrid[:height, :width]
    distance = np.minimum(np.minimum(row, height - 1 - row), np.minimum(col, width - 1 - col))
    t = np.minimum(distance, transition)
    denominator = transition**3
    weight = (t**2 * (3 * transition - 2 * t))[:, :, None]
    with TemporaryDirectory(prefix=".truedop-merge-", dir=output.parent) as temp:
        scratch = Path(temp)
        target = scratch / "output"
        target.mkdir()
        roi = scratch / "context.png"
        full_width, full_height = width + 2 * context, height + 2 * context
        subprocess.run(["vips", "crop", f"{satellite}[access=sequential]", f"{roi}[strip]",
                        str(x0 - context), str(y0 - context), str(full_width), str(full_height)], check=True)
        original = read_rgb(roi, full_width, full_height)
        top, bottom, left, right = context, context + height, context, context + width
        original_roi = original[top:bottom, left:right]
        merged = ((photo * weight + original_roi * (denominator - weight) + denominator // 2) // denominator).astype(np.uint8)
        merged_roi = scratch / "merged.png"
        write_png(merged_roi, merged)
        staged_satellite = target / satellite.name
        subprocess.run(["vips", "insert", f"{satellite}[access=sequential]", str(merged_roi),
                        f"{staged_satellite}[compression=4,strip]", str(x0), str(y0)], check=True)
        require_rgb8(staged_satellite, grid, grid)
        staged_mask = target / mask.name
        shutil.copyfile(mask, staged_mask)
        worldfile(target / "satellite_lco.pgw", frame, spacing)
        projection = CRS.from_user_input(profile["crs"]).to_wkt(version="WKT1_GDAL")
        (target / "satellite_lco.prj").write_text(projection + "\n", encoding="utf-8")
        outside = {"north": original[top - 1, left:right], "south": original[bottom, left:right],
                   "west": original[top:bottom, left - 1], "east": original[top:bottom, right]}
        panels = []
        for pixels in (original_roi, photo, merged):
            panel = original.copy()
            panel[top:bottom, left:right] = pixels
            panels.append(panel.repeat(3, axis=0).repeat(3, axis=1))
        write_png(target / "comparison-base-hard-blended.png", np.concatenate(panels, axis=1))
        patch = {
            **source, "parentFileSha256": checksums, "boundsUtm": crop["boundsUtm"],
            "pixelWindowColRow": window, "transitionMetres": transition * spacing,
            "transitionRule": "cubic smoothstep RGB8 inside the crop with zero at the outermost ring",
            "updatedPixelsInWindow": int(np.count_nonzero(np.any(merged != original_roi, axis=2))),
            "edgeMeanRgbDifference": {"parent": crossing_energy(original_roi, outside),
                                      "hard": crossing_energy(photo, outside),
                                      "blended": crossing_energy(merged, outside)},
        }
        history = patch_history(profile, patch)
        profile.pop("trueDopPatch", None)
        write_json(target / "photoreal.json", {
            **profile, "fileSha256": {satellite.name: digest(staged_satellite), mask.name: digest(staged_mask)},
            "trueDopPatches": history,
        })
        if output.exists() or output.is_symlink():
            raise FileExistsError(output)
        target.rename(output)
    print(f"Staged {grid}² with a {width}×{height} orthophoto patch at col {x0}, row {y0}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "profile", "ortho", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--bounds", nargs=4, type=int, metavar=("WEST", "SOUTH", "EAST", "NORTH"),
                        help="Require these exact bounds from the verified crop receipt")
    args = parser.parse_args()
    prepare_atlas(args.base, args.profile, args.ortho, args.out, args.bounds)


if __name__ == "__main__":
    main()
