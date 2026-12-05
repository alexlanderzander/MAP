#!/usr/bin/env python3
"""Before/after top-down check: official footprints (outline) vs. placed building rectangles (filled).

Usage: preview_fit.py OLD_WRP NEW_WRP FOOTPRINTS.sqlite CATALOG.json OUT.png W S E N
"""

import json
import math
import sqlite3
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from shapely import wkb

sys.path.insert(0, str(Path(__file__).parent))
from fit import ORIGIN, read_wrp  # noqa: E402


def rects(wrp, catalog, box):
    _, _, _, objects, _ = read_wrp(Path(wrp))
    out = []
    for v, model in objects:
        m = catalog.get(model.lower())
        if m is None or not (box[0] <= v[9] < box[2] and box[1] <= v[11] < box[3]):
            continue
        # model x axis -> world (m0, m2), model z axis -> world (m6, m8)
        hx, hz = (m["high"][0] - m["low"][0]) / 2, (m["high"][2] - m["low"][2]) / 2
        cx, cz = v[9], v[11]
        pts = [(cx + v[0] * sx * hx + v[6] * sz * hz, cz + v[2] * sx * hx + v[8] * sz * hz)
               for sx, sz in ((1, 1), (1, -1), (-1, -1), (-1, 1))]
        out.append((pts, m))
    return out


def main():
    old, new, fp, cat_path, out = sys.argv[1:6]
    W, S, E, N = map(float, sys.argv[6:10])
    box = (W - ORIGIN[0], S - ORIGIN[1], E - ORIGIN[0], N - ORIGIN[1])
    catalog = {m["model"].lower(): m for m in json.loads(Path(cat_path).read_text())}
    px = 1400
    scale = px / (box[2] - box[0])

    def tr(x, z):
        return ((x - box[0]) * scale, px - (z - box[1]) * scale)

    con = sqlite3.connect(f"file:{fp}?mode=ro", uri=True)
    footprints = []
    for (blob,) in con.execute("SELECT f.wkb FROM footprints f JOIN tile_bounds t ON t.id=f.id WHERE t.east>=? AND t.west<=? AND t.north>=? AND t.south<=?",
                               (box[0], box[2], box[1], box[3])):
        g = wkb.loads(blob)
        for p in (g.geoms if g.geom_type == "MultiPolygon" else [g]):
            footprints.append([tr(x - ORIGIN[0], y - ORIGIN[1]) for x, y, *_ in p.exterior.coords])
    font = ImageFont.truetype("/usr/share/fonts/liberation/LiberationSans-Bold.ttf", 26)
    panels = []
    for title, wrp in (("Vorher: 4 Platzhalter-Modelle", old), ("Nachher: passende DayZ-Gebäude", new)):
        img = Image.new("RGB", (px, px), (236, 233, 226))
        d = ImageDraw.Draw(img)
        for poly in footprints:
            d.polygon(poly, outline=(120, 120, 120), fill=(222, 218, 210))
        for pts, m in rects(wrp, catalog, box):
            colour = (200, 70, 55) if "houseblock" in m["model"] else (225, 135, 45) if "\\houses\\" in m["model"] else (70, 110, 190) if "office" in m["model"] else (120, 120, 120)
            d.polygon([tr(*p) for p in pts], fill=colour, outline=(40, 40, 40))
        d.rectangle([0, 0, px, 44], fill=(255, 255, 255))
        d.text((12, 8), title, fill=(0, 0, 0), font=font)
        panels.append(img)
    sheet = Image.new("RGB", (px * 2 + 20, px), (255, 255, 255))
    sheet.paste(panels[0], (0, 0)); sheet.paste(panels[1], (px + 20, 0))
    sheet.save(out)
    print(out)


if __name__ == "__main__":
    main()
