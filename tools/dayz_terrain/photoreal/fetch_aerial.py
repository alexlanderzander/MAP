#!/usr/bin/env python3
"""Download exact, reusable Berlin/Brandenburg orthophoto tiles for the DayZ map."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import argparse
import json
from pathlib import Path
import tempfile
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from PIL import Image


WMS = "https://isk.geobasis-bb.de/mapproxy/dop20c/service/wms"
LAYER = "bebb_dop20c"
ATTRIBUTION = "© GeoBasis-DE/LGB, dl-de/by-2-0; © Geoportal Berlin, dl-de/by-2-0 (Daten geändert)"
CRS = "EPSG:25833"
BOUNDS = (368000, 5796000, 417152, 5845152)
BACKGROUND = "0xFF00FF"


@dataclass(frozen=True)
class Tile:
    row: int
    col: int
    pixels: int
    bounds: tuple

    @property
    def filename(self):
        return f"tile-r{self.row:02}-c{self.col:02}.jpg"

    @property
    def url(self):
        return WMS + "?" + urlencode({
            "SERVICE": "WMS", "VERSION": "1.3.0", "REQUEST": "GetMap",
            "LAYERS": LAYER, "STYLES": "", "CRS": CRS,
            "BBOX": ",".join(map(str, self.bounds)), "WIDTH": self.pixels, "HEIGHT": self.pixels,
            "FORMAT": "image/jpeg", "BGCOLOR": BACKGROUND,
        })


def tiles(grid, pixels):
    if grid not in (8192, 16384) or not pixels or grid % pixels or pixels > 8000:
        raise ValueError("Choose 8192 or 16384 pixels with a tile size that divides the grid")
    west, south, east, north = BOUNDS
    span = (east - west) // grid * pixels
    return [Tile(row, col, pixels,
                 (west + col * span, north - (row + 1) * span,
                  west + (col + 1) * span, north - row * span))
            for row in range(grid // pixels) for col in range(grid // pixels)]


def check_image(path, tile):
    with Image.open(path) as image:
        if image.format != "JPEG" or image.size != (tile.pixels, tile.pixels):
            raise ValueError(f"{tile.filename} has unexpected format or dimensions")
        image.load()


def get_tile(directory, tile):
    path = directory / tile.filename
    if path.exists():
        try:
            check_image(path, tile)
            return
        except (OSError, ValueError):
            pass
    for attempt in range(3):
        temporary = None
        try:
            request = Request(tile.url, headers={"User-Agent": "BerlinDayZTerrain/1.0"})
            with urlopen(request, timeout=100) as response:
                if response.headers.get_content_type() != "image/jpeg":
                    raise ValueError(f"Orthophoto response was {response.headers.get_content_type()}")
                with tempfile.NamedTemporaryFile(dir=directory, suffix=".part", delete=False) as file:
                    temporary = Path(file.name)
                    while chunk := response.read(1024 * 1024):
                        file.write(chunk)
            check_image(temporary, tile)
            temporary.replace(path)
            print(f"Downloaded {tile.filename}: {path.stat().st_size:,} bytes", flush=True)
            return
        except (OSError, ValueError) as error:
            if attempt == 2:
                raise RuntimeError(f"Could not download {tile.filename}: {error}") from error
            time.sleep(2 ** attempt)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


def fetch(cache, grid, pixels, workers):
    directory = cache / f"{grid}-{pixels}"
    directory.mkdir(parents=True, exist_ok=True)
    records = tiles(grid, pixels)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(lambda tile: get_tile(directory, tile), records))
    manifest = {
        "attribution": ATTRIBUTION, "service": WMS, "layer": LAYER,
        "crs": CRS, "bounds": BOUNDS, "textureGrid": grid, "tilePixels": pixels,
        "tiles": [{"file": tile.filename, "bounds": tile.bounds, "url": tile.url} for tile in records],
    }
    (directory / "source.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{len(records)} verified orthophoto tiles at {directory}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--grid", type=int, default=16384)
    parser.add_argument("--tile", type=int, default=4096)
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=3)
    args = parser.parse_args()
    try:
        fetch(args.cache, args.grid, args.tile, args.workers)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Could not fetch official Berlin orthophotos: {error}\n")


if __name__ == "__main__":
    main()
