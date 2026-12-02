#!/usr/bin/env python3
"""Download georeferenced orthophoto atlases for the Berlin DayZ landmarks."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import sleep
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from PIL import Image


SERVICE = "https://gdi.berlin.de/services/wms/truedop_2025_sommer"
LAYER = "truedop_2025_sommer_rgb"
CRS = "EPSG:25833"
SOURCE_PIXEL_METRES = 0.2
PADDING_METRES = 3
SOURCE = {
    "title": "Digitale farbige TrueOrthophotos Sommer 2025 (TrueDOP20RGBI)",
    "metadata": "https://daten.berlin.de/datensaetze/digitale-farbige-trueorthophotos-sommer-2025-truedop20rgbi-687d0f2e",
    "service": SERVICE,
    "layer": LAYER,
    "wmsVersion": "1.3.0",
    "license": "https://www.govdata.de/dl-de/zero-2-0",
    "attribution": "Geoportal Berlin, dl-de/zero-2-0",
    "sourcePixelMetres": SOURCE_PIXEL_METRES,
}


def atlas_requests(catalog):
    entries = catalog["landmarks"] if isinstance(catalog, dict) else catalog
    requests = {}
    for entry in entries:
        slug = entry["slug"]
        if not re.fullmatch(r"[a-z][a-z0-9_]*", slug) or slug in requests:
            raise ValueError(f"Invalid or duplicate landmark slug: {slug}")
        west, south, east, north = entry["bounds"]
        if not all(map(math.isfinite, (west, south, east, north))) or west >= east or south >= north:
            raise ValueError(f"Invalid EPSG:25833 bounds for {slug}")
        bbox = tuple(round(value, 3) for value in (
            west - PADDING_METRES, south - PADDING_METRES,
            east + PADDING_METRES, north + PADDING_METRES,
        ))
        width, height = bbox[2] - bbox[0], bbox[3] - bbox[1]
        size = 512 if max(width, height) <= 512 * SOURCE_PIXEL_METRES else 1024
        query = urlencode({
            "SERVICE": "WMS", "VERSION": SOURCE["wmsVersion"], "REQUEST": "GetMap",
            "LAYERS": LAYER, "STYLES": "", "CRS": CRS,
            "BBOX": ",".join(f"{coordinate:.3f}" for coordinate in bbox),
            "WIDTH": size, "HEIGHT": size, "FORMAT": "image/png", "TRANSPARENT": "TRUE",
        })
        requests[slug] = {
            "file": f"berlin_{slug}_photo_co.png", "bounds": bbox, "size": size,
            "metresPerPixel": [round(width / size, 6), round(height / size, 6)],
            "source": {**SOURCE, "request": f"{SERVICE}?{query}"},
        }
    if not requests:
        raise ValueError("The landmark catalog is empty")
    return requests


def fetch_atlas(record, output):
    size = record["size"]
    request = Request(record["source"]["request"], headers={"User-Agent": "BerlinDayZTerrain/1.0"})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=60) as response:
                if response.headers.get_content_type() != "image/png":
                    raise ValueError(f"Expected a PNG, received {response.headers.get_content_type()}")
                with Image.open(BytesIO(response.read())) as image:
                    if image.format != "PNG" or image.size != (size, size):
                        raise ValueError("Provider returned unexpected PNG dimensions")
                    raster = image.convert("RGBA")
            if raster.getchannel("A").getextrema() != (255, 255):
                raise ValueError("The requested atlas has areas without aerial imagery")
            rgb = raster.convert("RGB")
            if all(low == high for low, high in rgb.getextrema()):
                raise ValueError("Provider returned a uniform image")
            rgb.save(output, format="PNG")
            digest = hashlib.sha256(output.read_bytes()).hexdigest()
            print(f"{output.name}: {size} × {size}, {output.stat().st_size:,} bytes", flush=True)
            return {**record, "sha256": digest}
        except (OSError, ValueError) as error:
            if attempt == 2:
                raise RuntimeError(f"Could not fetch {output.name}: {error}") from error
            sleep(2 ** attempt)


def build(catalog, out, workers):
    if out.exists():
        raise ValueError(f"Output directory already exists: {out}")
    requests = atlas_requests(json.loads(catalog.read_text(encoding="utf-8")))
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as temp:
        staging = Path(temp) / "atlases"
        staging.mkdir()
        with ThreadPoolExecutor(max_workers=workers) as pool:
            tasks = {slug: pool.submit(fetch_atlas, entry, staging / entry["file"])
                     for slug, entry in requests.items()}
            atlases = {slug: task.result() for slug, task in tasks.items()}
        manifest = {"crs": CRS, "paddingMetres": PADDING_METRES, "source": SOURCE, "atlases": atlases}
        (staging / "atlas_manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        staging.rename(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=Path(__file__).with_name("catalog.json"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=3)
    args = parser.parse_args()
    try:
        build(args.catalog, args.out, args.workers)
    except (OSError, KeyError, TypeError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Could not build Berlin roof atlases: {error}\n")


if __name__ == "__main__":
    main()
