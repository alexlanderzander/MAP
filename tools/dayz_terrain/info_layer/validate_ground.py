#!/usr/bin/env python3
"""Check that a built ground tile really carries the data: reads back the files the game uses and compares them
with the information layer.

  validate_ground.py --info info.sqlite --ground GROUND_DIR --tile 3 4 --inventory INVENTORY_DIR [--out report.json]

1. Material mask (layers/M_xxx_yyy_lco.png, the image DayZ paints the ground with):
   for every data class the share of its area that got the right material
   (carriageway/cycleway -> asphalt, sidewalk/building -> pavement, water/tram bed -> gravel, park/forest -> grass).
2. Terrain heights (berlinfull.wrp grid, 10 m): difference to the official DGM1 at the centre of every building
   footprint (the ground the house will stand on) and on a regular grid.
3. Footprint outlines in the colour layer: share of footprints whose edge pixels are red.
Writes a JSON report and a per-sector CSV next to it.
"""

import argparse
import csv
import io
import json
import math
import os
import sqlite3
import sys
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from shapely import wkb

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "footprint_fit"))
from fit import CELL, read_wrp  # noqa: E402

ORIGIN = (368000.0, 5796000.0)
TILE_M, TILE_STEP, TILE_START, TOP = 6144.0, 5760.0, -192.0, 49344.0
Image.MAX_IMAGE_PIXELS = None
MAT = {"grass": (0, 0, 0), "asphalt": (255, 0, 0), "pavement": (0, 255, 0), "gravel": (0, 0, 255)}
EXPECT = [("carriageway", "layer='carriageway'", "asphalt"), ("cycleway", "layer='cycleway'", "asphalt"),
          ("sidewalk", "layer='sidewalk'", "pavement"), ("building", "layer='building_plot'", "pavement"),
          ("water", "layer='water'", "gravel"), ("tram_track_bed", "layer='tram_track_bed'", "gravel"),
          ("park", "layer='land_use' AND props LIKE '%\"category\": \"park\"%'", "grass"),
          ("forest", "layer='land_use' AND props LIKE '%\"category\": \"forest\"%'", "grass")]


def tile_box(col, row):
    x0 = TILE_START + col * TILE_STEP
    z1 = TOP - row * TILE_STEP
    return x0, z1 - TILE_M, x0 + TILE_M, z1


def dgm_at(inventory, points):
    """Official DGM1 height at UTM points (nearest 1 m cell)."""
    by_sheet = {}
    for i, (e, n) in enumerate(points):
        by_sheet.setdefault((int(e // 2000) * 2, int(n // 2000) * 2), []).append(i)
    out = np.full(len(points), np.nan)
    for (ke, kn), idx in by_sheet.items():
        path = os.path.join(inventory, "DGM1", f"DGM1_{ke}_{kn}.zip")
        if not os.path.exists(path):
            continue
        with zipfile.ZipFile(path) as z:
            name = [n for n in z.namelist() if n.endswith(".xyz")][0]
            xyz = np.loadtxt(io.TextIOWrapper(z.open(name)), dtype=np.float64)
        e0, n0 = ke * 1000, kn * 1000
        grid = np.full((2000, 2000), np.nan)
        ix = np.clip(np.floor(xyz[:, 0] - e0).astype(int), 0, 1999)
        iy = np.clip(np.floor(xyz[:, 1] - n0).astype(int), 0, 1999)
        grid[iy, ix] = xyz[:, 2]
        for i in idx:
            e, n = points[i]
            out[i] = grid[min(int(n - n0), 1999), min(int(e - e0), 1999)]
    return out


def wrp_height(heights, gx, gz):
    """Bilinear height of the world grid at game position."""
    fx, fz = gx / CELL, gz / CELL
    ix, iz = int(fx), int(fz)
    tx, tz = fx - ix, fz - iz
    h = heights
    return ((1 - tx) * (1 - tz) * h[iz, ix] + tx * (1 - tz) * h[iz, ix + 1] +
            (1 - tx) * tz * h[iz + 1, ix] + tx * tz * h[iz + 1, ix + 1])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--info", required=True); ap.add_argument("--ground", required=True)
    ap.add_argument("--tile", nargs=2, type=int, required=True); ap.add_argument("--inventory", required=True)
    ap.add_argument("--out")
    a = ap.parse_args()
    col, row = a.tile
    tag = f"{col:03d}_{row:03d}"
    x0, z0, x1, z1 = tile_box(col, row)
    mask = np.asarray(Image.open(Path(a.ground, "layers", f"M_{tag}_lco.png")).convert("RGB"))
    colour = np.asarray(Image.open(Path(a.ground, "layers", f"S_{tag}_lco.png")).convert("RGB"))
    px = mask.shape[0]
    scale = px / TILE_M
    con = sqlite3.connect(f"file:{a.info}?mode=ro", uri=True)
    inside = (f" AND minx >= {x0 + ORIGIN[0]} AND maxx <= {x1 + ORIGIN[0]}"
              f" AND miny >= {z0 + ORIGIN[1]} AND maxy <= {z1 + ORIGIN[1]}")

    def to_px(coords):
        return [((x - ORIGIN[0] - x0) * scale, (z1 - (y - ORIGIN[1])) * scale) for x, y in coords]

    report = {"tile": tag, "metres_per_pixel": round(TILE_M / px, 3), "mask": {}}
    per_sector = {}
    for name, where, mat in EXPECT:
        want = np.array(MAT[mat])
        hit = tot = 0
        for sector, blob in con.execute(f"SELECT sector, wkb FROM features WHERE {where}{inside}"):
            g = wkb.loads(blob)
            gx0, gy0, gx1, gy1 = g.bounds
            (c0, r1), (c1, r0) = to_px([(gx0, gy0)])[0], to_px([(gx1, gy1)])[0]
            c0, r0, c1, r1 = max(int(c0), 0), max(int(r0), 0), min(int(c1) + 1, px), min(int(r1) + 1, px)
            if c1 <= c0 or r1 <= r0:
                continue
            r = Image.new("L", (c1 - c0, r1 - r0), 0)
            d = ImageDraw.Draw(r)

            def loc(coords):
                return [(u - c0, v - r0) for u, v in to_px(coords)]
            for p in (g.geoms if hasattr(g, "geoms") else [g]):
                if p.geom_type != "Polygon":
                    continue
                d.polygon(loc(p.exterior.coords), fill=255)
                for ring in p.interiors:
                    d.polygon(loc(ring.coords), fill=0)
            sel = np.asarray(r) > 0
            n = int(sel.sum())
            if not n:
                continue
            ok = int((mask[r0:r1, c0:c1][sel] == want).all(axis=1).sum())
            hit += ok; tot += n
            s = per_sector.setdefault(sector, {})
            s[name + "_px"] = s.get(name + "_px", 0) + n
            s[name + "_ok"] = s.get(name + "_ok", 0) + ok
        report["mask"][name] = {"expected": mat, "pixels": tot,
                                "correct_share": round(hit / tot, 4) if tot else None}
        print(f"mask {name:15s} -> {mat:8s} {hit / tot * 100 if tot else 0:6.1f} % of {tot} px", flush=True)

    # outlines: centre pixel of each footprint edge segment must be red
    red = (colour[:, :, 0] > 200) & (colour[:, :, 1] < 80) & (colour[:, :, 2] < 80)
    seen = found = 0
    for (blob,) in con.execute(f"SELECT wkb FROM features WHERE layer='building_plot'{inside}"):
        g = wkb.loads(blob)
        p = max(g.geoms, key=lambda q: q.area) if hasattr(g, "geoms") else g
        if p.geom_type != "Polygon":
            continue
        cs = to_px(p.exterior.coords)
        (ax, ay), (bx, by) = cs[0], cs[1]
        cx, cy = int((ax + bx) / 2), int((ay + by) / 2)
        if 1 <= cx < px - 1 and 1 <= cy < px - 1:
            seen += 1
            found += bool(red[cy - 1:cy + 2, cx - 1:cx + 2].any())
    report["outlines"] = {"footprints_checked": seen, "edge_drawn_share": round(found / seen, 4) if seen else None}
    print(f"outlines: {found} of {seen} footprints visible in the colour layer", flush=True)

    # heights
    _, heights, _, _, _ = read_wrp(Path(a.ground, "berlinfull.wrp"))
    pts, kinds = [], []
    for (blob,) in con.execute(f"SELECT wkb FROM features WHERE layer='building_plot'{inside}"):
        c = wkb.loads(blob).representative_point()
        pts.append((c.x, c.y)); kinds.append("building")
    for gx in np.arange(x0 + 50, x1 - 50, 100.0):
        for gz in np.arange(z0 + 50, z1 - 50, 100.0):
            pts.append((gx + ORIGIN[0], gz + ORIGIN[1])); kinds.append("grid")
    off = dgm_at(a.inventory, pts)
    game = np.array([wrp_height(heights, e - ORIGIN[0], n - ORIGIN[1]) for e, n in pts])
    diff = game - off
    report["heights"] = {}
    for k in ("building", "grid"):
        d = diff[(np.array(kinds) == k) & ~np.isnan(diff)]
        if len(d):
            report["heights"][k] = {"points": int(len(d)), "median_m": round(float(np.median(d)), 2),
                                    "abs_p95_m": round(float(np.percentile(np.abs(d), 95)), 2),
                                    "abs_max_m": round(float(np.abs(d).max()), 2),
                                    "within_1m_share": round(float((np.abs(d) <= 1).mean()), 4)}
            print(f"heights {k}: {report['heights'][k]}", flush=True)

    out = Path(a.out or Path(a.ground, "validation.json"))
    out.write_text(json.dumps(report, indent=1))
    with open(out.with_suffix(".sectors.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        names = [n for n, _, _ in EXPECT]
        w.writerow(["sector"] + [f"{n}_correct_%" for n in names])
        for sid in sorted(per_sector):
            s = per_sector[sid]
            w.writerow([sid] + [round(100 * s[n + "_ok"] / s[n + "_px"], 1) if s.get(n + "_px") else "" for n in names])
    print("report", out)


if __name__ == "__main__":
    main()
