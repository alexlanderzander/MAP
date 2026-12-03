#!/usr/bin/env python3
"""Index Berlin TrueDOP archives and build a bounded, checked terrain texture patch."""

import argparse
from collections import defaultdict
import hashlib
from itertools import combinations
import json
import os
from pathlib import Path
import struct
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory
from xml.etree import ElementTree as ET
from zipfile import ZipFile
import zlib

from truedop_metadata import CELL, CRS, CRS_URN, HEADER_LIMIT, inspect_header


ROOT = Path(__file__).resolve().parents[3]
PRODUCTS = {
    "TrueDOP2026": (2026, "TrueDOP20RGBI 2026", "https://gdi.berlin.de/data/truedop_2026/atom/0.atom"),
    "TrueDOP": (2025, "TrueDOP20RGBI Sommer 2025", "https://gdi.berlin.de/data/truedop_2025_sommer/atom/0.atom"),
}
LICENSE = "https://www.govdata.de/dl-de/zero-2-0"
ATOM = "{http://www.w3.org/2005/Atom}"
SQ_METRE_PIXELS = 5
NATIVE_GRID = 16384
NATIVE_CELL = 3
MAX_SOURCE_PIXELS = 4_000_000
TILE_FORMAT = "berlin-truedop20rgbi-archive-index-1"


def load_json(path):
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def write_json(path, data):
    with path.open("x", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        file.write("\n")


def checked_path(root, record):
    path = (root / record["path"]).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"{path}: source path leaves the archive cache")
    if record.get("size") is not None and path.stat().st_size != record["size"]:
        raise ValueError(f"{path}: source size changed")
    sha = digest(path)
    if record.get("sha256") is not None and sha != record["sha256"]:
        raise ValueError(f"{path}: source SHA-256 changed")
    return path, sha


def source_inventory(source):
    manifest = load_json(source)
    frame = load_json(ROOT / "DataSources" / "berlin_dayz_area.json")["bbox"]
    key = next((name for name in PRODUCTS if name in manifest["sources"]), None)
    if key is None:
        raise ValueError(f"{source}: no Berlin TrueDOP source")
    _, _, url = PRODUCTS[key]
    info = manifest["sources"][key]
    if (manifest["version"] != 1 or manifest["crs"] != CRS or manifest["bounds"] != frame
            or info["url"] != url or info["license"] != LICENSE):
        raise ValueError(f"{source}: expected the official Rust source inventory for {key}")
    root = source.parent.resolve()
    feed, feed_sha = checked_path(root, info["catalog"])
    tree = ET.parse(feed).getroot()
    expected = {item.attrib["href"] for item in tree.iter(ATOM + "link")
                if item.get("rel") == "section" and item.get("href", "").endswith(".zip")}
    if (not expected or expected != {record["url"] for record in info["artifacts"]}
            or len(expected) != len(info["artifacts"])):
        raise ValueError("The source inventory must list all official regional archive links")
    return root, frame, info, feed_sha, PRODUCTS[key]


def archive_members(path, year=None):
    records = []
    seen = set()
    wrapper = f"{path.stem}/"
    with ZipFile(path) as archive:
        for info in archive.infolist():
            name = info.filename.removeprefix(wrapper)
            if name in seen:
                raise ValueError(f"{path}: duplicate sheet {info.filename}")
            seen.add(name)
            if info.is_dir() and info.filename == wrapper:
                continue
            if info.is_dir() or info.file_size < HEADER_LIMIT or info.file_size > 200_000_000:
                raise ValueError(f"{path}: invalid sheet {info.filename}")
            with archive.open(info) as file:
                proof = inspect_header(name, file.read(HEADER_LIMIT), year)
            records.append({**proof, "name": info.filename, "size": info.file_size,
                            "compressedSize": info.compress_size, "crc32": f"{info.CRC:08x}"})
    if not records:
        raise ValueError(f"{path}: archive contains no TrueDOP sheets")
    return sorted(records, key=lambda record: record["name"])


def archive_stamp(path):
    stat = path.stat()
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]


def archive_record(root, record, receipts, year=None):
    path = (root / record["path"]).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"{path}: source path leaves the archive cache")
    stamp = archive_stamp(path)
    if record.get("size") is not None and stamp[2] != record["size"]:
        raise ValueError(f"{path}: source size changed")
    identity = {"archive": record["path"], "url": record["url"], "stat": stamp, "year": year,
                "algorithm": [digest(Path(__file__)), digest(Path(inspect_header.__code__.co_filename))]}
    key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    receipt = receipts / f"{key}.json" if receipts else None
    result = None
    if receipt and receipt.is_file():
        envelope = load_json(receipt)
        if envelope["identity"] != identity:
            raise ValueError(f"{receipt}: receipt identity differs")
        result = envelope["archive"]
    if result is None:
        _, sha = checked_path(root, record)
        result = {"path": record["path"], "url": record["url"], "sha256": sha,
                  "size": stamp[2], "members": archive_members(path, year)}
    if archive_stamp(path) != stamp or (record.get("sha256") and result["sha256"] != record["sha256"]):
        raise ValueError(f"{path}: source archive changed")
    if receipt and not receipt.exists():
        with TemporaryDirectory(prefix=".index-", dir=receipts) as scratch:
            temporary = Path(scratch) / "receipt.json"
            write_json(temporary, {"identity": identity, "archive": result})
            try:
                os.link(temporary, receipt)
            except FileExistsError:
                if load_json(receipt) != {"identity": identity, "archive": result}:
                    raise ValueError(f"{receipt}: concurrent index disagrees")
    return {**result, "matchesInventoryDigest": record.get("sha256") is not None}


def export_index(source, selected, out, receipts=None):
    root, frame, inventory, feed_sha, (year, product, feed_url) = source_inventory(source)
    archives, missing, omitted = [], [], []
    names = {Path(record["path"]).name for record in inventory["artifacts"]}
    if not set(selected) <= names:
        raise ValueError("Requested archive is missing from the official source catalog")
    covered = set()
    for record in inventory["artifacts"]:
        name = Path(record["path"]).name
        if selected and name not in selected:
            omitted.append(name)
            continue
        if not (root / record["path"]).is_file():
            missing.append(name)
            continue
        archive = archive_record(root, record, receipts, year)
        for item in archive["members"]:
            tile = tuple(item["boundsUtm"])
            if tile in covered:
                raise ValueError(f"Duplicate official sheet bounds, {tile}")
            covered.add(tile)
        archives.append(archive)
    write_json(out, {"format": TILE_FORMAT, "crs": CRS, "world": "berlinfull", "frameUtm": frame,
                     "license": LICENSE, "product": product, "feedUrl": feed_url,
                     "sourceInventorySha256": digest(source), "feedSha256": feed_sha,
                     "archives": archives, "missingArchives": sorted(missing),
                     "notIndexedArchives": sorted(omitted), "verifiedSheetHeaders": len(covered)})
    print(f"Verified the embedded coordinates of {len(covered)} TrueDOP sheets in {len(archives)} region archives")


def intersection(a, b):
    result = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    return result if result[0] < result[2] and result[1] < result[3] else None


def area(bounds):
    return (bounds[2] - bounds[0]) * (bounds[3] - bounds[1])


def pixel_window(frame, bounds, per_metre):
    west, south, east, north = bounds
    return [(west - frame[0]) * per_metre, (frame[3] - north) * per_metre,
            (east - frame[0]) * per_metre, (frame[3] - south) * per_metre]


def select_windows(index, bounds):
    windows = []
    for archive in index["archives"]:
        for member in archive["members"]:
            overlap = intersection(member["boundsUtm"], bounds)
            if overlap:
                windows.append((archive, member, overlap))
    if any(intersection(left[2], right[2]) for left, right in combinations(windows, 2)):
        raise ValueError("Indexed TrueDOP sheet regions overlap in the request")
    if not windows or sum(area(overlap) for _, _, overlap in windows) != area(bounds):
        raise ValueError("Indexed TrueDOP sheets do not fully cover the request")
    return windows


def verify_district_coverage(path, bounds):
    import shapely
    from shapely.geometry import box, shape

    data = load_json(path)
    identifiers = {feature["id"] for feature in data["features"]}
    if (data["type"] != "FeatureCollection" or data["crs"]["properties"]["name"] != CRS_URN
            or len(data["features"]) != 12 or identifiers != {f"{i:02}" for i in range(1, 13)}):
        raise ValueError("Expected the complete verified ALKIS district polygons")
    places = [(feature["properties"]["name"], shape(feature["geometry"])) for feature in data["features"]]
    request = box(*bounds)
    touched = [(name, polygon) for name, polygon in places if polygon.intersects(request)]
    if not touched or not shapely.union_all([polygon for _, polygon in touched]).covers(request):
        raise ValueError("Image request extends beyond the verified Berlin boundary")
    return sorted(name for name, _ in touched)


def read_pgx(path, width, height):
    import numpy as np

    with path.open("rb") as file:
        header = file.readline(100).split()
        if header[:4] != [b"PG", b"ML", b"+", b"8"] or header[4:] != [str(width).encode(), str(height).encode()]:
            raise ValueError(f"{path}: decoded component has changed dimensions or precision")
        payload = file.read(width * height + 1)
    if len(payload) != width * height:
        raise ValueError(f"{path}: incomplete decoded image component")
    return np.frombuffer(payload, dtype=np.uint8).reshape((height, width))


def decode_window(archive, member, window, scratch, decoder):
    import numpy as np

    source = scratch / "sheet.jp2"
    info = archive.getinfo(member["name"])
    if (info.file_size != member["size"] or f"{info.CRC:08x}" != member["crc32"]
            or info.compress_size != member["compressedSize"]):
        raise ValueError(f"{info.filename}: member changed since the verified index")
    sha = hashlib.sha256()
    with archive.open(info) as input_file, source.open("xb") as target:
        while chunk := input_file.read(1024 * 1024):
            sha.update(chunk)
            target.write(chunk)
    with source.open("rb") as file:
        reread = inspect_header(Path(info.filename).name, file.read(HEADER_LIMIT))
    if any(member[key] != value for key, value in reread.items()):
        raise ValueError(f"{info.filename}: embedded georeference has changed")
    subprocess.run([decoder, "-i", str(source), "-o", str(scratch / "crop.pgx"),
                    "-d", ",".join(map(str, window)), "-threads", "1", "-quiet"], check=True)
    width, height = window[2] - window[0], window[3] - window[1]
    rgbi = np.stack([read_pgx(scratch / f"crop_{index}.pgx", width, height) for index in range(4)], axis=2)
    nodata = member["sourceNoData"]
    blank = np.all(rgbi == (nodata if nodata is not None else 0), axis=2)
    obvious_sentinel = (rgbi[:, :, 0] >= 239) & (rgbi[:, :, 1] <= 25) & (rgbi[:, :, 2] >= 235)
    if blank.any() or obvious_sentinel.any() or np.std(rgbi[:, :, 1]) < 1:
        raise ValueError(f"{info.filename}: crop contains blank/NoData or an imagery sentinel")
    return rgbi[:, :, :3], sha.hexdigest()


def write_png(path, rgb):
    height, width, _ = rgb.shape
    compressed = zlib.compress(b"".join(b"\0" + row.tobytes() for row in rgb), level=4)
    with path.open("xb") as file:
        file.write(b"\x89PNG\r\n\x1a\n")
        for key, payload in ((b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)),
                             (b"IDAT", compressed), (b"IEND", b"")):
            file.write(struct.pack(">I", len(payload)))
            file.write(key + payload)
            file.write(struct.pack(">I", zlib.crc32(key + payload)))


def worldfile(path, bounds, spacing):
    values = (spacing, 0, 0, -spacing, bounds[0] + spacing / 2, bounds[3] - spacing / 2)
    path.write_text("".join(f"{value:.5f}\n" for value in values), encoding="ascii")


def export_crop(source, index_path, districts, bounds, out, decoder):
    import numpy as np

    root, frame, _, feed_sha, _ = source_inventory(source)
    index = load_json(index_path)
    if (index["format"] != TILE_FORMAT or index["frameUtm"] != frame or index["crs"] != CRS
            or index["sourceInventorySha256"] != digest(source) or index["feedSha256"] != feed_sha):
        raise ValueError("Index and verified source inventory describe different imagery")
    if intersection(frame, bounds) != tuple(bounds):
        raise ValueError("Image crop leaves the BerlinFull terrain envelope")
    if (any((edge - zero) % NATIVE_CELL for edge, zero in zip(bounds, [frame[0], frame[1]] * 2, strict=True))
            or area(bounds) * SQ_METRE_PIXELS ** 2 > MAX_SOURCE_PIXELS):
        raise ValueError("Image crop must align with the 3 m terrain grid and fit the bounded pixel budget")
    names = verify_district_coverage(districts, bounds)
    windows = select_windows(index, bounds)
    grouped = defaultdict(list)
    for archive, member, overlap in windows:
        grouped[archive["path"]].append((archive, member, overlap))
    width, height = (bounds[2] - bounds[0]) * SQ_METRE_PIXELS, (bounds[3] - bounds[1]) * SQ_METRE_PIXELS
    rgb = np.empty((height, width, 3), dtype=np.uint8)
    occupied = np.zeros((height, width), dtype=np.bool_)
    evidence = []
    for group in grouped.values():
        record = group[0][0]
        path, archive_sha = checked_path(root, record)
        with ZipFile(path) as archive:
            for _, member, overlap in group:
                x0, y0, x1, y1 = pixel_window(bounds, overlap, SQ_METRE_PIXELS)
                if occupied[y0:y1, x0:x1].any():
                    raise ValueError("Source tile regions overlap in the mosaic")
                source_window = pixel_window(member["boundsUtm"], overlap, SQ_METRE_PIXELS)
                with TemporaryDirectory(prefix="berlin-truedop-") as work:
                    values, member_sha = decode_window(archive, member, source_window, Path(work), decoder)
                rgb[y0:y1, x0:x1] = values
                occupied[y0:y1, x0:x1] = True
                evidence.append({"archive": record["path"], "archiveSha256": archive_sha, "member": member["name"],
                                 "memberSha256": member_sha, "memberCrc32": member["crc32"], "boundsUtm": overlap,
                                 "sourcePixelWindow": source_window, "outputPixelWindow": [x0, y0, x1, y1],
                                 "geoTransform": member["geoTransform"], "sourceNoData": member["sourceNoData"]})
    if not occupied.all():
        raise ValueError("Missing pixels in the projected image mosaic")
    step = SQ_METRE_PIXELS * NATIVE_CELL
    sums = rgb.reshape((height // step, step, width // step, step, 3)).sum(axis=(1, 3), dtype=np.uint32)
    patch = ((sums + step * step // 2) // (step * step)).astype(np.uint8)
    with TemporaryDirectory(prefix=".truedop-crop-", dir=out.parent) as staged:
        scratch = Path(staged) / "output"
        scratch.mkdir()
        for name, image, metres in (("orthophoto-rgb", rgb, CELL), ("satellite-patch-3m", patch, NATIVE_CELL)):
            write_png(scratch / f"{name}.png", image)
            worldfile(scratch / f"{name}.pgw", bounds, metres)
        # X increases east and image rows increase south in the existing 16K satellite source.
        pixel_offset = [(bounds[0] - frame[0]) // NATIVE_CELL, (frame[3] - bounds[3]) // NATIVE_CELL]
        write_json(scratch / "truedop-crop.json", {
            "format": "berlin-truedop-checked-crop-1", "world": "berlinfull", "crs": CRS, "boundsUtm": bounds,
            "boundsDayzXZ": [value - frame[i % 2] for i, value in enumerate(bounds)],
            "frameUtm": frame, "sourceCellM": CELL, "sourceWidth": width, "sourceHeight": height,
            "coveredSourcePixels": int(occupied.sum()), "rgbPolicy": "bands_0_1_2_in_provider_rgbi_order",
            "coveragePolicy": "verified_sheet_regions_and_Berlin_ALKIS_extent_with_blank_and_sentinel_checks",
            "satelliteGrid": NATIVE_GRID, "satelliteCellM": NATIVE_CELL, "pixelOffsetInSatellite": pixel_offset,
            "satellitePatchWidth": int(patch.shape[1]), "satellitePatchHeight": int(patch.shape[0]),
            "resampling": "aligned_area_average_of_15x15_source_pixels", "districts": names,
            "districtsSha256": digest(districts), "indexSha256": digest(index_path),
            "sourceInventorySha256": index["sourceInventorySha256"], "feedSha256": feed_sha,
            "license": LICENSE, "sources": evidence,
            "fileSha256": {file.name: digest(file) for file in sorted(scratch.iterdir())},
        })
        if out.exists() or out.is_symlink():
            raise FileExistsError(out)
        os.rename(scratch, out)
    print(f"Verified {width}×{height} RGB source pixels and wrote the aligned {patch.shape[1]}×{patch.shape[0]} satellite patch")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    index = commands.add_parser("index")
    index.add_argument("--source", required=True, type=Path)
    index.add_argument("--archive", action="append", default=[], help="Limit this snapshot to named official archives")
    index.add_argument("--receipts", type=Path, help="Reuse receipts for unchanged local archive files")
    index.add_argument("--out", required=True, type=Path)
    crop = commands.add_parser("crop")
    crop.add_argument("--source", required=True, type=Path)
    crop.add_argument("--index", required=True, type=Path)
    crop.add_argument("--districts", required=True, type=Path)
    crop.add_argument("--bounds", required=True, nargs=4, type=int, metavar=("WEST", "SOUTH", "EAST", "NORTH"))
    crop.add_argument("--decoder", default="opj_decompress")
    crop.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.out.exists() or args.out.is_symlink():
        parser.error("--out must be a new path")
    if args.command == "index":
        if args.receipts:
            args.receipts.mkdir(parents=True, exist_ok=True)
        export_index(args.source, args.archive, args.out, args.receipts)
    else:
        export_crop(args.source, args.index, args.districts, args.bounds, args.out, args.decoder)


if __name__ == "__main__":
    main()
