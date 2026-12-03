#!/usr/bin/env python3
"""Compare a Berlin ALS raster with surveyed pavement elevations at identical cell centres."""

import argparse
import csv
from hashlib import file_digest
import json
from math import ceil, isfinite
from mmap import ACCESS_READ, mmap
from pathlib import Path
from statistics import median
from struct import unpack_from


BANDS = ("ground_min_m", "surface_max_m", "height_above_same_cell_ground_m")


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def summary(deltas):
    if not deltas:
        return {"populatedControls": 0}
    absolute = sorted(map(abs, deltas))
    return {"populatedControls": len(deltas), "medianSignedDifferenceM": round(median(deltas), 4),
            "p95AbsoluteDifferenceM": round(absolute[ceil(0.95 * len(absolute)) - 1], 4),
            "within0p20M": sum(value <= 0.20 for value in absolute),
            "within0p50M": sum(value <= 0.50 for value in absolute)}


def compare(tile, controls):
    proof_file = tile / "proof.json"
    proof = json.loads(proof_file.read_text(encoding="utf-8"))
    raster = tile / "heights.f32le"
    grid = proof["grid"]
    west, south, width, height = (grid[key] for key in ("west_m", "south_m", "width", "height"))
    cells = width * height
    raster_sha = digest(raster)
    if (proof["format"] != "riffy-berlin-als-tile-1" or proof["cell_size_m"] != 1
            or proof["row_order"] != "north_to_south" or tuple(proof["bands"]) != BANDS
            or proof["reference"]["horizontal_crs"] != "EPSG:25833"
            or proof["reference"]["vertical_crs"] != "EPSG:7837"
            or width < 1 or height < 1 or raster.stat().st_size != cells * len(BANDS) * 4
            or raster_sha != proof["output_sha256"][raster.name]):
        raise ValueError("The ALS raster must match its verified Berlin grid and checksums")
    seen = set()
    outside = 0
    pairs = {band: {"pavement": [], "fittedDeck": [], "groundReference": []} for band in BANDS[:2]}
    with (controls.open(encoding="utf-8", newline="") as source, raster.open("rb") as stream,
          mmap(stream.fileno(), 0, access=ACCESS_READ) as heights):
        for control in csv.DictReader(source, delimiter="\t"):
            east, north, pavement, ground, fitted = (float(control[key]) for key in ("east", "north", "bdom", "dgm1", "fitted"))
            col, row = east - west - 0.5, south + height - north - 0.5
            if not (col.is_integer() and row.is_integer() and all(map(isfinite, (pavement, ground, fitted)))):
                raise ValueError(f"Invalid 1 m pavement control at {east}, {north}")
            if (east, north) in seen:
                raise ValueError(f"Repeated pavement control at {east}, {north}")
            seen.add((east, north))
            if not (0 <= col < width and 0 <= row < height):
                outside += 1
                continue
            cell = int(row) * width + int(col)
            for band, (name, references) in enumerate(pairs.items()):
                value, = unpack_from("<f", heights, 4 * (band * cells + cell))
                if value == proof["nodata"]:
                    continue
                if not isfinite(value):
                    raise ValueError(f"Invalid ALS elevation at {east}, {north}")
                for reference, measured in zip(references.values(), (pavement, fitted, ground), strict=True):
                    reference.append(value - measured)
    if not seen or outside == len(seen):
        raise ValueError("Expected pavement samples inside the verified ALS raster")
    return {
        "format": "berlin-als-pavement-control-comparison-1", "scope": "surveyed elevations at identical 1 m cell centres",
        "alsTileProofSha256": digest(proof_file), "alsRasterSha256": raster_sha, "pavementControlsSha256": digest(controls),
        "reference": proof["reference"], "originalLasSha256": proof["source"]["sha256"],
        "originalLasClassCounts": proof["input_classes"],
        "controls": len(seen), "controlsOutsideTile": outside, "collisionApproval": False,
        "measurement": {band: {reference: summary(deltas) for reference, deltas in refs.items()}
                        for band, refs in pairs.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("tile", "controls", "output"):
        parser.add_argument(field, type=Path)
    args = parser.parse_args()
    report = compare(args.tile, args.controls)
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(report, file, indent=2, sort_keys=True)
        file.write("\n")


if __name__ == "__main__":
    main()
