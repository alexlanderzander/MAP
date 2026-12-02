#!/usr/bin/env python3
"""Verify and stage the shared Berlin building archives for the Godot project."""

import argparse
import gzip
import json
import math
from pathlib import Path
import shutil
import struct


PROJECT = Path(__file__).resolve().parents[1]
SHARD_HEADER = struct.Struct("<4sH")
TILE_HEADER = struct.Struct("<hhI")
BOX = struct.Struct("<7h")


def stage(source, destination):
    manifest_path = source / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if (manifest["format"], manifest["origin"], manifest["tileSize"]) != (
            "berlin-browser-city-1", [391500, 5820500], 1000):
        raise ValueError("The source does not match the Godot Berlin coordinate frame")
    observed = {"near": {}, "far": {}}
    asset_paths = [manifest_path]
    for shard, levels in manifest["shards"].items():
        for level, entry in levels.items():
            name = Path(entry["file"])
            path = source / name
            if name.name != entry["file"] or path.stat().st_size != entry["bytes"]:
                raise ValueError(f"Invalid source archive {path}")
            payload = gzip.decompress(path.read_bytes())
            signature, tile_count = SHARD_HEADER.unpack_from(payload)
            if signature != b"BLC1" or len(payload) > 2 * 1024 * 1024:
                raise ValueError(f"Unexpected shard format {path}")
            cursor = SHARD_HEADER.size
            for _ in range(tile_count):
                east, south, count = TILE_HEADER.unpack_from(payload, cursor)
                cursor += TILE_HEADER.size
                end = cursor + count * BOX.size
                if end > len(payload) or (east, south) in observed[level]:
                    raise ValueError(f"Invalid terrain tile in {path}")
                if level == "near":
                    for x, z, width, depth, _, height, _ in BOX.iter_unpack(memoryview(payload)[cursor:end]):
                        extent = max(abs(x), abs(z)) / 10 + math.hypot(width, depth) / 20
                        if min(width, depth, height) <= 0 or extent > 1350:
                            raise ValueError(f"Invalid building size or extent in {path}")
                observed[level][east, south] = (count, shard)
                cursor = end
            if cursor != len(payload):
                raise ValueError(f"Unexpected data after last tile in {path}")
            asset_paths.append(path)

    for level in observed:
        expected = {(tile["x"], tile["z"]): (tile[level], tile["shard"]) for tile in manifest["tiles"]}
        if observed[level] != expected or len(expected) != len(manifest["tiles"]):
            raise ValueError(f"Incomplete coverage at detail level {level}")
        print(f"{level}: {len(expected):,} tiles, {sum(count for count, _ in expected.values()):,} instances")

    destination.mkdir(parents=True, exist_ok=True)
    for path in asset_paths:
        shutil.copyfile(path, destination / path.name)
    print(f"Staged {sum(path.stat().st_size for path in asset_paths):,} bytes at {destination}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=PROJECT.parents[1] / "GeneratedBerlin" / "BrowserCity")
    parser.add_argument("--out", type=Path, default=PROJECT / "assets" / "city")
    args = parser.parse_args()
    stage(args.source, args.out)


if __name__ == "__main__":
    main()
