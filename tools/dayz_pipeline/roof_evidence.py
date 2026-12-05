"""Resolve roof imagery for one surveyed building, reusing matching evidence when available."""

import argparse
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

from source import DEFAULT_SOURCE, load_building, read_roof

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dayz_terrain/native_landmarks"))
from fetch_roofs import CRS, LAYER, SERVICE, SOURCE, SOURCE_PIXEL_METRES, fetch_atlas


def request_for(building):
    east, north, _ = building["origin_utm"]
    roof_points = [p for face in building["roof_surfaces"] for p in face]
    xs = [east + x for x, _, _ in roof_points]
    ys = [north + y for _, y, _ in roof_points]
    spacing = SOURCE_PIXEL_METRES
    cx = round((min(xs) + max(xs)) / (2*spacing)) * spacing
    cy = round((min(ys) + max(ys)) / (2*spacing)) * spacing
    radius = max(cx - min(xs), max(xs) - cx, cy - min(ys), max(ys) - cy)
    minimum_pixels = math.ceil(2 * (radius + 1.0) / spacing)
    size = max(16, 1 << (minimum_pixels - 1).bit_length())
    if size > 1024:
        raise ValueError("Roof exceeds a single 1024-pixel atlas; split the building first")
    half = size * spacing / 2
    bounds = [round(v, 3) for v in (cx-half, cy-half, cx+half, cy+half)]
    query = urlencode({"SERVICE": "WMS", "VERSION": SOURCE["wmsVersion"], "REQUEST": "GetMap",
                       "LAYERS": LAYER, "STYLES": "", "CRS": CRS,
                       "BBOX": ",".join(str(v) for v in bounds), "WIDTH": size, "HEIGHT": size,
                       "FORMAT": "image/png", "TRANSPARENT": "TRUE"})
    return {"building_id": building["id"], "geometry_archive_sha256": building["source"]["archive_sha256"],
            "crs": CRS, "axis": "north-up", "bounds": bounds, "size": size,
            "pixel_metres": spacing, "source": {**SOURCE, "request": SERVICE + "?" + query}}


def prepare(path, out, refresh=False):
    building = load_building(path, include_roof=False)
    record = request_for(building)
    out.mkdir(parents=True, exist_ok=True)
    manifest = out / f"{building['id']}-roof.json"
    if manifest.exists() and not refresh:
        current = read_roof(building, manifest)["roof_evidence"]
        if all(current[k] == v for k, v in record.items()):
            print(f"Verified roof evidence for {building['id']}: {current['sha256']}")
            return
    # Publish the bitmap before switching the manifest so readers always see a complete pair.
    with TemporaryDirectory(dir=out) as tmp:
        staged = Path(tmp)
        image = staged / "roof.png"
        record = fetch_atlas(record, image)
        record["file"] = f"{building['id']}-roof-{record['sha256'][:16]}.png"
        image.replace(out / record["file"])
        index = staged / manifest.name
        index.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        index.replace(manifest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--out", type=Path, help="Defaults to the snapshot's directory")
    parser.add_argument("--refresh", action="store_true", help="Re-fetch and hash the official pixels")
    args = parser.parse_args()
    prepare(args.source, args.out or args.source.parent, args.refresh)
