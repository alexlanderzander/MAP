#!/usr/bin/env python3
"""Prepare verified BC1 satellite overrides for an existing BerlinFull layer tree."""

import argparse
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
import hashlib
from itertools import combinations
from mmap import ACCESS_READ, mmap
from pathlib import Path
import re
import struct
import subprocess
from tempfile import TemporaryDirectory

import numpy as np

from merge_truedop_atlas import require_rgb8
from terrain_paa import BLOCK_PIXELS, MAX_TILE_SIZE, graft_paa, touched_blocks
from truedop_tiles import NATIVE_GRID, ROOT, digest, intersection, load_json, write_json, write_png


SATELLITE = re.compile(r"S_(\d{3})_(\d{3})_lco\.paa")
WRP_MATERIAL = re.compile(rb"riffy[\\/]berlinfull[\\/]data[\\/]layers[\\/]([A-Z0-9_\-.]+\.rvmat)", re.I)


@dataclass
class Tile:
    name: str
    origin: tuple[int, int]
    mask: str
    materials: list[str] = field(default_factory=list)

    @property
    def window(self):
        x, y = self.origin
        return x, y, x + MAX_TILE_SIZE, y + MAX_TILE_SIZE


def block(text, name):
    match = re.search(rf"\bclass\s+{name}\b\s*\{{(.*?)\n\s*\}};", text, re.S)
    if not match:
        raise ValueError(f"RVMAT is missing {name}")
    return match[1]


def stage_texture(text, stage, texgen):
    value = block(text, f"Stage{stage}")
    match = re.search(r'texture\s*=\s*"riffy\\berlinfull\\data\\layers\\([A-Z0-9_.]+)"\s*;', value, re.I)
    if not match or not re.search(rf"\btexGen\s*=\s*{texgen}\s*;", value):
        raise ValueError(f"Unexpected Stage{stage} texture or TexGen")
    return match[1]


def tile_origin(text, index, grid, spacing):
    # Read the complete TexGen class, including the nested uvTransform fields.
    texgen = re.search(rf"\bclass\s+TexGen{index}\b\s*\{{(.*?)\n\}};", text, re.S)
    if not texgen or not re.search(r'uvSource\s*=\s*"worldPos"\s*;', texgen[1]):
        raise ValueError("Expected a world-position terrain UV transform")
    values = {}
    for kind in ("aside", "up", "dir", "pos"):
        match = re.search(rf"\b{kind}\s*\[\s*\]\s*=\s*\{{([^}}]+)}}\s*;", texgen[1])
        if not match:
            raise ValueError(f"UV transform is missing {kind}")
        values[kind] = [float(value) for value in match[1].split(",")]
    scale = values["aside"][0]
    tx, ty, tz = values["pos"]
    if (abs(scale * MAX_TILE_SIZE * spacing - 1) > 1e-6 or values["aside"] != [scale, 0, 0]
            or values["up"] != [0, 0, scale] or values["dir"] != [0, -scale, 0] or tz != 0):
        raise ValueError("Terrain UV transform has unexpected orientation or scale")
    x, y = -tx * MAX_TILE_SIZE, grid - ty * MAX_TILE_SIZE
    if abs(x - round(x)) > 1e-6 or abs(y - round(y)) > 1e-6:
        raise ValueError("Terrain UV origin is not on the satellite pixel grid")
    return round(x), round(y)


def layer_grid(layers, grid, spacing):
    tiles = {}
    for material in sorted(layers.glob("*.rvmat")):
        text = material.read_text(encoding="ascii")
        name, mask = stage_texture(text, 0, 3), stage_texture(text, 1, 4)
        match = SATELLITE.fullmatch(name)
        origin = tile_origin(text, 3, grid, spacing)
        if not match or mask != "M_" + name[2:] or tile_origin(text, 4, grid, spacing) != origin:
            raise ValueError(f"Satellite and mask grid disagree in {material}")
        col, row = map(int, match.groups())
        if not re.fullmatch(rf"P_{col:03}-{row:03}_[A-Z0-9_]+\.rvmat", material.name, re.I):
            raise ValueError(f"Unexpected RVMAT tile name: {material}")
        tile = tiles.setdefault((col, row), Tile(name, origin, mask))
        if (tile.name, tile.origin, tile.mask) != (name, origin, mask):
            raise ValueError(f"Conflicting UV transforms for {name}")
        tile.materials.append(material.name)
    if not {(0, 0), (1, 0), (0, 1)} <= tiles.keys():
        raise ValueError("Terrain layer grid is incomplete")
    ox, oy = tiles[0, 0].origin
    sx = tiles[1, 0].origin[0] - ox
    sy = tiles[0, 1].origin[1] - oy
    col_count = max(col for col, _ in tiles) + 1
    row_count = max(row for _, row in tiles) + 1
    if not (MAX_TILE_SIZE // 2 <= sx <= MAX_TILE_SIZE and MAX_TILE_SIZE // 2 <= sy <= MAX_TILE_SIZE
            and ox <= 0 and oy <= 0 and len(tiles) == col_count * row_count
            and ox + (col_count - 1) * sx + MAX_TILE_SIZE >= grid
            and oy + (row_count - 1) * sy + MAX_TILE_SIZE >= grid):
        raise ValueError("Terrain layer tiles do not cover the atlas with a bounded regular overlap")
    for (col, row), tile in tiles.items():
        if tile.origin != (ox + col * sx, oy + row * sy) or not intersection(tile.window, (0, 0, grid, grid)):
            raise ValueError(f"Terrain tile has an unexpected origin: {tile.name}")
    return list(tiles.values()), (ox, oy), (sx, sy)


def atlas_inputs(base, manifest, atlas):
    parent_file = load_json(manifest)
    parent = parent_file.get("orthophoto", parent_file)
    successor = load_json(atlas / "photoreal.json")
    definition = load_json(ROOT / "DataSources" / "berlin_dayz_area.json")
    grid = parent["textureGrid"]
    frame = definition["bbox"]
    if (type(grid) is not int or grid not in (8192, NATIVE_GRID) or successor["textureGrid"] != grid
            or any(profile.get(key) != definition[key] for profile in (parent, successor)
                   for key in ("world", "crs", "bbox", "terrainBuilderOrigin"))):
        raise ValueError("Both atlases must use the official BerlinFull frame and the same 8K or 16K grid")
    spacing = (frame[2] - frame[0]) // grid
    if any(profile["metresPerPixel"] != spacing for profile in (parent, successor)):
        raise ValueError("Atlas profile has inconsistent pixel sizing")
    parent_hashes = parent["fileSha256"]
    if successor["fileSha256"]["mask_lca.png"] != parent_hashes["mask_lca.png"]:
        raise ValueError("Atlas update modifies the material mask")
    for directory, profile in ((base, parent), (atlas, successor)):
        for name in ("satellite_lco.png", "mask_lca.png"):
            path = directory / name
            require_rgb8(path, grid, grid)
            if digest(path) != profile["fileSha256"][name]:
                raise ValueError(f"Atlas input checksum differs: {path}")
    history = parent.get("trueDopPatches", [parent["trueDopPatch"]] if "trueDopPatch" in parent else [])
    patches = successor["trueDopPatches"]
    if patches[:len(history)] != history or len(patches) == len(history):
        raise ValueError("Updated atlas is not a TrueDOP successor of the supplied base")
    patches = patches[len(history):]
    windows = []
    for patch in patches:
        x0, y0, x1, y1 = patch["pixelWindowColRow"]
        bounds = [frame[0] + x0 * spacing, frame[3] - y1 * spacing,
                  frame[0] + x1 * spacing, frame[3] - y0 * spacing]
        if (any(type(edge) is not int for edge in (x0, y0, x1, y1)) or not (0 <= x0 < x1 <= grid)
                or not (0 <= y0 < y1 <= grid) or patch["boundsUtm"] != bounds
                or patch["parentFileSha256"] != parent_hashes):
            raise ValueError("TrueDOP update disagrees with the atlas frame or parent hashes")
        windows.append((x0, y0, x1, y1))
    if any(intersection(left, right) for left, right in combinations(windows, 2)):
        raise ValueError("Atlas has overlapping changes in the same TrueDOP batch")
    return successor, grid, spacing, windows


@contextmanager
def rgb_stream(path):
    with subprocess.Popen(["vips", "rawsave", f"{path}[access=sequential]", "/dev/stdout"],
                          stdout=subprocess.PIPE) as process:
        try:
            yield process.stdout
            if process.wait():
                raise ValueError(f"libvips failed reading {path}")
        except BaseException:
            process.kill()
            raise


def texture_pixels(path):
    with path.open("rb") as file:
        header = file.read(29)
    if (header[:16] != b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" or len(header) != 29
            or struct.unpack(">II", header[16:24]) != (MAX_TILE_SIZE, MAX_TILE_SIZE)
            or header[24] != 8 or header[25] not in (2, 6)):
        raise ValueError(f"Expected a 1024² RGB8 or RGBA8 tile: {path}")
    with rgb_stream(path) as stream:
        rgb = stream.read()
    channels = {2: 3, 6: 4}[header[25]]
    return np.frombuffer(rgb, dtype=np.uint8).reshape(MAX_TILE_SIZE, MAX_TILE_SIZE, channels)


def prepared_tiles(base, atlas, layers, grid, tiles, windows):
    starts, ends, intervals = defaultdict(list), defaultdict(list), defaultdict(list)
    for tile in tiles:
        _, y0, _, y1 = tile.window
        starts[max(y0, 0)].append(tile)
        ends[min(y1, grid)].append(tile)
    for x0, y0, x1, y1 in sorted(windows):
        for row in range(y0, y1):
            intervals[row].append((x0 * 3, x1 * 3))
    active = {}
    with rgb_stream(base / "satellite_lco.png") as before, rgb_stream(atlas / "satellite_lco.png") as after:
        for y in range(grid):
            old, new = before.read(grid * 3), after.read(grid * 3)
            if len(old) != grid * 3 or len(new) != grid * 3:
                raise ValueError(f"Incomplete satellite image row {y}")
            previous = 0
            for start, end in intervals.get(y, ()):
                if old[previous:start] != new[previous:start]:
                    raise ValueError(f"Atlas colours differ outside the verified TrueDOP windows at row {y}")
                previous = end
            if old[previous:] != new[previous:]:
                raise ValueError(f"Atlas colours differ outside the verified TrueDOP windows at row {y}")
            for tile in starts.get(y, ()):
                png = layers / Path(tile.name).with_suffix(".png")
                require_rgb8(png, MAX_TILE_SIZE, MAX_TILE_SIZE)
                original = texture_pixels(png)
                active[tile.name] = tile, original, original.copy()
            for tile, original, revised in active.values():
                x0, y0, x1, _ = tile.window
                left, right = max(0, x0), min(grid, x1)
                window = np.s_[y - y0, left - x0:right - x0]
                if original[window].tobytes() != old[left * 3:right * 3]:
                    raise ValueError(f"Terrain Builder PNG does not match the base atlas for {tile.name}")
                revised[window] = np.frombuffer(new[left * 3:right * 3], dtype=np.uint8).reshape(right - left, 3)
            for tile in ends.get(y + 1, ()):
                yield active.pop(tile.name)
        if before.read(1) or after.read(1):
            raise ValueError("Unexpected trailing atlas pixels")


def build_layer(tile, original, revised, layers, target, scratch, windows, dayzmake):
    changed = np.any(original != revised, axis=2)
    if not changed.any():
        return None
    stem = Path(tile.name).stem
    png, donor = scratch / f"{stem}.png", scratch / tile.name
    write_png(png, revised)
    native = layers / tile.name
    subprocess.run([dayzmake, "img2paa", "-t", "dxt1", png, donor], check=True)
    original_paa = native.read_bytes()
    original_sha = hashlib.sha256(original_paa).hexdigest()
    overlay, mips = graft_paa(original_paa, donor.read_bytes(), changed)
    png_sha = digest(png)
    png.unlink()
    donor.unlink()
    if not any(mip["blocksChanged"] for mip in mips):
        return None
    output = target / tile.name
    output.write_bytes(overlay)
    old_png, new_png = scratch / "old.png", scratch / "new.png"
    for paa, image in ((native, old_png), (output, new_png)):
        subprocess.run([dayzmake, "paa2img", paa, image], check=True)
    previous, current = texture_pixels(old_png), texture_pixels(new_png)
    blocks = touched_blocks(np.nonzero(changed), (MAX_TILE_SIZE, MAX_TILE_SIZE), 0)
    footprint = blocks.repeat(BLOCK_PIXELS, axis=0).repeat(BLOCK_PIXELS, axis=1)
    if digest(native) != original_sha:
        raise ValueError(f"Original terrain texture changed during preparation: {tile.name}")
    if not np.array_equal(previous[~footprint], current[~footprint]):
        raise ValueError(f"Decoded texture outside the selected BC1 blocks differs: {tile.name}")
    old_png.unlink()
    new_png.unlink()
    ox, oy = tile.origin
    patches = []
    for window in windows:
        overlap = intersection(window, tile.window)
        if overlap:
            x0, y0, x1, y1 = overlap
            count = int(changed[y0 - oy:y1 - oy, x0 - ox:x1 - ox].sum())
            patches.append({"atlasWindowColRow": overlap, "tileWindowColRow": [x0 - ox, y0 - oy, x1 - ox, y1 - oy],
                            "changedSourceRgbPixels": count})
    return {
        "originColRow": tile.origin, "mask": tile.mask, "materials": tile.materials, "patches": patches,
        "originalPaaSha256": original_sha, "replacementPaaSha256": digest(output),
        "originalPngSha256": digest(layers / png.name), "generatedPngSha256": png_sha, "mipChecks": mips,
        "unchangedAssetSha256": {name: digest(layers / name) for name in [tile.mask, *tile.materials]},
        "unchangedSourceTilePixels": int(changed.size - changed.sum()),
        "decodedBasePixelsChanged": int(np.count_nonzero(np.any(previous[:, :, :3] != current[:, :, :3], axis=2))),
        "decodedBasePixelsOutsideTouchedBlocks": int((~footprint).sum()),
    }


def prepare_native_layers(base, manifest, atlas, layers, wrp, dayzmake, out):
    if out.exists() or out.is_symlink():
        raise FileExistsError(out)
    profile, grid, spacing, windows = atlas_inputs(base, manifest, atlas)
    tiles, origin, stride = layer_grid(layers, grid, spacing)
    selected = [tile for tile in tiles if any(intersection(tile.window, window) for window in windows)]
    with wrp.open("rb") as file, mmap(file.fileno(), 0, access=ACCESS_READ) as data:
        if data[:4] not in (b"1WZD", b"OPRW"):
            raise ValueError("Expected a BerlinFull editable or native WRP")
        materials = {match[1].decode("ascii").casefold() for match in WRP_MATERIAL.finditer(data)}
    if not selected or any(not {item.casefold() for item in tile.materials} <= materials for tile in selected):
        raise ValueError("Terrain WRP does not reference the expected layer materials")
    with TemporaryDirectory(prefix=".native-satellite-", dir=out.parent) as temp:
        scratch = Path(temp)
        staged = scratch / "output"
        target = staged / "native-overlay/riffy/berlinfull/data/layers"
        target.mkdir(parents=True)
        affected = {}
        for tile, original, revised in prepared_tiles(base, atlas, layers, grid, selected, windows):
            report = build_layer(tile, original, revised, layers, target, scratch, windows, dayzmake)
            if report:
                affected[tile.name] = report
        if not affected:
            raise ValueError("Verified atlas changes produced no native satellite blocks")
        write_json(staged / "native-overlay-proof.json", {
            "format": "berlin-terrain-builder-satellite-local-replacement-1", "crs": profile["crs"], "frameUtm": profile["bbox"],
            "atlasGrid": grid, "atlasMetresPerPixel": spacing, "satellitePaaGrid": MAX_TILE_SIZE,
            "tileGridOriginColRow": origin, "tileStrideColRowPixels": stride, "layerCount": len(tiles),
            "layerMaterialCount": sum(len(tile.materials) for tile in tiles), "wrpMaterialCount": len(materials),
            "nativeLayersPath": str(layers.resolve()), "currentCandidateTerrain": str(wrp.resolve()),
            "atlasStageFileSha256": profile["fileSha256"], "atlasStageProofSha256": digest(atlas / "photoreal.json"),
            "affected": affected,
        })
        if out.exists() or out.is_symlink():
            raise FileExistsError(out)
        staged.rename(out)
    print(f"Prepared {len(affected)} verified native satellite layers in {out}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("base", "manifest", "atlas", "layers", "wrp", "dayzmake", "out"):
        parser.add_argument(f"--{arg}", type=Path, required=True)
    args = parser.parse_args()
    try:
        prepare_native_layers(args.base, args.manifest, args.atlas, args.layers, args.wrp, args.dayzmake.resolve(), args.out)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Cannot prepare Berlin satellite layers: {error}\n")


if __name__ == "__main__":
    main()
