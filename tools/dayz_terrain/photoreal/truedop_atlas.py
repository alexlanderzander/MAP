#!/usr/bin/env python3
"""Verify TrueDOP coverage and build a separate, aligned preview atlas."""

import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from truedop_tiles import (
    CELL, CRS, CRS_URN, LICENSE, TILE_FORMAT, area, digest, intersection,
    load_json, worldfile, write_json,
)


def district_coverage(index, districts, patches):
    from shapely import union_all
    from shapely.geometry import box, shape

    data = load_json(districts)
    if (data["type"] != "FeatureCollection" or data["crs"]["properties"]["name"] != CRS_URN
            or sorted(f["id"] for f in data["features"]) != [f"{i:02}" for i in range(1, 13)]):
        raise ValueError("Expected the twelve official Berlin district polygons")
    sheets = union_all([box(*m["boundsUtm"]) for a in index["archives"] for m in a["members"]])
    applied = union_all([box(*p["boundsUtm"]) for p in patches])
    metrics = {}
    for f in data["features"]:
        polygon = shape(f["geometry"])
        header_area = polygon.intersection(sheets).area
        applied_area = polygon.intersection(applied).area
        metrics[f["properties"]["name"]] = {
            "districtM2": round(polygon.area), "indexedSheetM2": round(header_area),
            "unindexedM2": round(polygon.area - header_area),
            "verifiedAppliedM2": round(applied_area),
            "remainingBaseImageryM2": round(polygon.area - applied_area),
        }
    return metrics


def checked_crop(path, frame, spacing, grid, index, districts_sha):
    import numpy as np
    from PIL import Image

    receipt = load_json(path / "truedop-crop.json")
    bounds = receipt["boundsUtm"]
    if (receipt["format"] != "berlin-truedop-checked-crop-1" or receipt["world"] != "berlinfull"
            or receipt["crs"] != CRS or receipt["frameUtm"] != frame
            or receipt["sourceCellM"] != CELL or receipt["license"] != LICENSE
            or receipt["districtsSha256"] != districts_sha or receipt["feedSha256"] != index["feedSha256"]
            or intersection(bounds, frame) != tuple(bounds)):
        raise ValueError(f"{path}: wrong geographic frame, source, or extent")
    x, y = bounds[0] - frame[0], frame[3] - bounds[3]
    width, height = bounds[2] - bounds[0], bounds[3] - bounds[1]
    if any(n % spacing for n in (x, y, width, height)):
        raise ValueError(f"{path}: crop boundaries do not align with the base satellite grid")
    cols, rows = width * 5, height * 5
    if cols * rows > 4_000_000 or receipt["coveredSourcePixels"] != cols * rows:
        raise ValueError(f"{path}: incomplete or oversized source patch")
    known = {(a["path"], m["name"]): (a, m) for a in index["archives"] for m in a["members"]}
    rectangles = []
    for source in receipt["sources"]:
        archive, member = known[source["archive"], source["member"]]
        box = source["boundsUtm"]
        if (archive["sha256"] != source["archiveSha256"] or member["crc32"] != source["memberCrc32"]
                or intersection(member["boundsUtm"], bounds) != tuple(box)
                or any(intersection(box, other) for other in rectangles)):
            raise ValueError(f"{path}: mismatched or overlapping source sheet")
        rectangles.append(box)
    if sum(map(area, rectangles)) != area(bounds):
        raise ValueError(f"{path}: missing source sheet coverage")
    image_path = path / "orthophoto-rgb.png"
    world_path = path / "orthophoto-rgb.pgw"
    for file in (image_path, world_path):
        if digest(file) != receipt["fileSha256"][file.name]:
            raise ValueError(f"{file}: source crop checksum changed")
    if list(map(float, world_path.read_text().split())) != [CELL, 0, 0, -CELL, bounds[0] + CELL / 2, bounds[3] - CELL / 2]:
        raise ValueError(f"{world_path}: incorrect pixel origin")
    with Image.open(image_path) as image:
        if image.mode != "RGB" or image.size != (cols, rows):
            raise ValueError(f"{image_path}: incorrect source dimensions or color mode")
        rgb = np.asarray(image)
        step = spacing * 5
        result = ((rgb.reshape(rows // step, step, cols // step, step, 3)
                   .sum(axis=(1, 3), dtype=np.uint32) + step**2 // 2) // step**2).astype(np.uint8)
    window = x // spacing, y // spacing, (x + width) // spacing, (y + height) // spacing
    if max(window) > grid:
        raise ValueError(f"{path}: patch leaves the atlas")
    return window, result, {"boundsUtm": bounds, "pixelWindow": window,
                            "cropSha256": digest(path / "truedop-crop.json"), "sources": receipt["sources"]}


def seam_metrics(base, window, result):
    import numpy as np

    x0, y0, x1, y1 = window
    w, h = base.size
    neighboring = [
        (x0 > 0, (x0 - 1, y0, x0, y1), result[:, :1]),
        (x1 < w, (x1, y0, x1 + 1, y1), result[:, -1:]),
        (y0 > 0, (x0, y0 - 1, x1, y0), result[:1]),
        (y1 < h, (x0, y1, x1, y1 + 1), result[-1:]),
    ]
    seams = {}
    for edge, (present, box, inside) in zip(("west", "east", "north", "south"), neighboring, strict=True):
        if present:
            difference = np.abs(np.asarray(base.crop(box), dtype=np.int16) - inside)
            seams[edge] = {"rgbMeanAbsDelta": round(float(difference.mean()), 2),
                           "rgbMaxAbsDelta": int(difference.max())}
    return seams


def atlas(base, manifest, index_path, districts, patch_dirs, output):
    import numpy as np
    from PIL import Image

    index = load_json(index_path)
    profile = load_json(manifest)["orthophoto"]
    frame = profile["bbox"]
    grid = profile["textureGrid"]
    spacing = profile["metresPerPixel"]
    if (index["format"] != TILE_FORMAT or index["frameUtm"] != frame or index["crs"] != CRS
            or profile["world"] != "berlinfull" or profile["crs"] != CRS
            or profile["terrainBuilderOrigin"] != [200000, 0]
            or grid != 8192 or spacing != 6 or frame[2] - frame[0] != grid * spacing
            or frame[3] - frame[1] != grid * spacing or len(patch_dirs) > 16):
        raise ValueError("Expected the bounded 8K preview atlas and an index for the same Berlin frame")
    spacing = int(spacing)
    base_sha = digest(base)
    if base_sha != profile["fileSha256"]["satellite_lco.png"]:
        raise ValueError("Base satellite checksum disagrees with the build manifest")
    districts_sha = digest(districts)
    patches = []
    with Image.open(base) as image:
        if image.mode != "RGB" or image.size != (grid, grid):
            raise ValueError("Incorrect base atlas dimensions or color mode")
        prepared = [checked_crop(path, frame, spacing, grid, index, districts_sha) for path in patch_dirs]
        for i, (window, rgb, receipt) in enumerate(prepared):
            if any(intersection(window, prior[0]) for prior in prepared[:i]):
                raise ValueError("Patch windows overlap")
            original = np.asarray(image.crop(window))
            receipt["changedPixels"] = int(np.count_nonzero(np.any(rgb != original, axis=2)))
            receipt["edgesAgainstBase"] = seam_metrics(image, window, rgb)
            patches.append(receipt)
        for window, rgb, _ in prepared:
            image.paste(Image.fromarray(rgb), window)
        with TemporaryDirectory(prefix=".truedop-atlas-", dir=output.parent) as tmp:
            staged = Path(tmp) / "output"
            staged.mkdir()
            target = staged / "satellite_lco.png"
            image.save(target, compress_level=2)
            worldfile(staged / "satellite_lco.pgw", frame, spacing)
            write_json(staged / "preview.json", {
                "format": "berlin-truedop-preview-atlas-1", "world": "berlinfull", "crs": CRS,
                "frameUtm": frame, "textureGrid": grid, "metresPerPixel": spacing,
                "baseManifestSha256": digest(manifest), "baseSha256": base_sha,
                "previewSha256": digest(target), "districtsSha256": districts_sha,
                "indexSha256": digest(index_path), "baseAttribution": profile["aerialAttribution"],
                "trueDopLicense": LICENSE, "patches": patches,
                "missingArchives": index["missingArchives"], "notIndexedArchives": index["notIndexedArchives"],
                "districtCoverage": district_coverage(index, districts, patches),
            })
            if output.exists() or output.is_symlink():
                raise FileExistsError(output)
            os.rename(staged, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("index", "districts", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--base", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--patch", action="append", default=[], type=Path)
    args = parser.parse_args()
    if args.base and args.manifest and args.patch:
        atlas(args.base, args.manifest, args.index, args.districts, args.patch, args.out)
    elif args.base or args.manifest or args.patch:
        parser.error("--base, --manifest, and --patch are required together to build a preview")
    else:
        index = load_json(args.index)
        if index["format"] != TILE_FORMAT or index["crs"] != CRS:
            parser.error("--index must be the verified TrueDOP index in EPSG:25833")
        write_json(args.out, {
            "format": "berlin-truedop-sheet-coverage-1", "crs": CRS,
            "indexSha256": digest(args.index), "districtsSha256": digest(args.districts),
            "verifiedSheetHeaders": index["verifiedSheetHeaders"],
            "missingArchives": index["missingArchives"], "notIndexedArchives": index["notIndexedArchives"],
            "districtCoverage": district_coverage(index, args.districts, []),
        })


if __name__ == "__main__":
    main()
