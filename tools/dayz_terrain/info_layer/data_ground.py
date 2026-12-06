#!/usr/bin/env python3
"""Data ground for one layer tile: the 3D terrain with lake and river beds carved in, and every data point of the
information layer painted onto the ground as a coloured marker (like the 2D map, nothing above ground level).

  data_ground.py --info info.sqlite --ground GROUND_DIR --tile 3 4 [--px 4096]

GROUND_DIR is a build_ground_pilot.py output (berlinfull.wrp with DGM1 heights, layers/M_* mask).
Writes into GROUND_DIR:
  berlinfull.wrp                water beds carved (old file kept as berlinfull.before-water.wrp)
  layers/S_xxx_yyy_lco.png      marker map as ground colour (the aerial version stays as S_*.clean.png)
  legend.png                    colour legend with counts
  data-ground-report.json       markers drawn per class, every water body with level, depth and depth source

Water: level = median terrain height inside the water body; depth from water_depth_area where measured, else an
assumed depth by type (marked "assumed"); the bed slopes from the bank over BANK_M metres. The terrain grid has a point
every 12 m, so beds narrower than ~25 m are only partly deepened.
Below ground (tunnels, U-Bahn/S-Bahn in tunnel): hatched violet, not carved (a height grid cannot hold a vault).
"""

import argparse
import json
import math
import sqlite3
import sys
from pathlib import Path

import numpy as np
import shapely
from PIL import Image, ImageDraw, ImageFont
from shapely import wkb
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "footprint_fit"))
from fit import CELL, read_wrp, write_wrp  # noqa: E402

ORIGIN = (368000.0, 5796000.0)
TILE_M, TILE_STEP, TILE_START, TOP = 6144.0, 5760.0, -192.0, 49344.0
BANK_M = 8.0
Image.MAX_IMAGE_PIXELS = None

# ground areas, painted in this order (later over earlier): layer, sql filter, fill, outline
AREAS = [
    ("land_use_built", "layer='land_use' AND props LIKE '%\"category\": \"built\"%'", (238, 232, 222), None),
    ("park", "layer='land_use' AND props LIKE '%\"category\": \"park\"%'", (182, 222, 160), None),
    ("forest", "layer='land_use' AND props LIKE '%\"category\": \"forest\"%'", (120, 170, 110), None),
    ("sport_area", "layer='sport_area'", (150, 210, 120), (90, 150, 70)),
    ("footpath_area", "layer='footpath_area'", (228, 214, 180), None),
    ("building_plot", "layer='building_plot'", (245, 190, 150), (200, 40, 30)),
    ("sidewalk", "layer='sidewalk'", (205, 205, 205), None),
    ("stairs_ramp", "layer='stairs_ramp'", (170, 150, 120), (110, 90, 60)),
    ("carriageway", "layer='carriageway'", (95, 95, 100), None),
    ("cycleway", "layer='cycleway'", (190, 80, 70), None),
    ("tram_track_bed", "layer='tram_track_bed'", (140, 110, 80), None),
    ("platform", "layer='platform'", (230, 200, 60), (150, 120, 20)),
    ("bridge_area", "layer='bridge_area'", (170, 140, 200), (90, 50, 140)),
    ("fountain_area", "layer='fountain_area'", (120, 190, 240), (30, 90, 200)),
]
# lines: layer, colour, width in metres
LINES = [
    ("path", (170, 120, 60), 1.5), ("steps", (120, 80, 40), 2.0), ("curb", (40, 40, 40), 0.5),
    ("wall", (60, 50, 45), 1.0), ("barrier_line", (120, 100, 90), 0.8),
    ("tram_line", (200, 20, 40), 1.5), ("rail_line", (30, 30, 30), 1.5), ("sbahn_line", (0, 140, 60), 1.5),
    ("waterway_line", (40, 110, 220), 1.5),
]
# points: layer, colour, diameter in metres, shape
POINTS = [
    ("park_tree", (30, 120, 40), None, "circle"), ("street_tree", (20, 150, 50), None, "circle"),
    ("street_lamp", (255, 210, 0), 2.5, "circle"), ("traffic_signals", (230, 0, 0), 3.0, "circle"),
    ("traffic_sign", (255, 120, 0), 2.0, "square"), ("crossing", (255, 255, 255), 2.5, "square"),
    ("bus_stop", (220, 0, 200), 4.0, "square"), ("tram_stop", (180, 0, 160), 4.0, "square"),
    ("subway_entrance", (0, 70, 200), 4.0, "square"), ("station", (0, 40, 140), 6.0, "square"),
    ("bench", (130, 80, 30), 2.0, "square"), ("waste_basket", (90, 90, 90), 1.5, "circle"),
    ("fire_hydrant", (255, 40, 120), 1.5, "circle"), ("bicycle_parking", (0, 170, 170), 2.5, "square"),
    ("post_box", (255, 230, 0), 1.5, "square"), ("street_cabinet", (110, 110, 140), 1.5, "square"),
    ("advertising", (160, 0, 255), 2.0, "square"), ("manhole", (50, 50, 50), 1.2, "circle"),
    ("toilets", (0, 120, 255), 3.0, "square"), ("drinking_water", (0, 200, 255), 2.0, "circle"),
    ("fountain", (0, 150, 255), 3.0, "circle"), ("artwork", (255, 0, 160), 3.0, "circle"),
    ("historic", (150, 60, 0), 3.0, "circle"), ("flagpole", (200, 200, 255), 1.5, "circle"),
    ("charging_station", (0, 220, 0), 2.0, "square"), ("elevator", (100, 0, 200), 2.5, "square"),
    ("bridge_pier", (90, 50, 140), 2.0, "square"),
]
UNDERGROUND_AREA = ["tunnel_area"]
UNDERGROUND_LINE = ["subway_line", "indoor_corridor"]
WATER = (70, 140, 230)
ASSUMED_DEPTH = [("spree", 4.0), ("kanal", 2.5), ("graben", 1.5)]
DEFAULT_DEPTH = 2.0


def tile_box(col, row):
    x0 = TILE_START + col * TILE_STEP
    z1 = TOP - row * TILE_STEP
    return x0, z1 - TILE_M, x0 + TILE_M, z1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--info", required=True); ap.add_argument("--ground", required=True)
    ap.add_argument("--tile", nargs=2, type=int, required=True); ap.add_argument("--px", type=int, default=4096)
    a = ap.parse_args()
    g = Path(a.ground)
    col, row = a.tile
    tag = f"{col:03d}_{row:03d}"
    x0, z0, x1, z1 = tile_box(col, row)
    px = a.px
    s = px / TILE_M
    con = sqlite3.connect(f"file:{a.info}?mode=ro", uri=True)
    sectors = [f"{sx:03d}_{sz:03d}" for sx in range(int(x0 // 1000), int(x1 // 1000) + 1)
               for sz in range(int(z0 // 1000), int(z1 // 1000) + 1)]
    where_sec = "sector IN (" + ",".join(f"'{q}'" for q in sectors) + ")"
    tile_poly = box(x0 + ORIGIN[0], z0 + ORIGIN[1], x1 + ORIGIN[0], z1 + ORIGIN[1])

    def rows(where, cols="wkb, props, name"):
        return con.execute(f"SELECT {cols} FROM features WHERE {where_sec} AND {where}")

    def P(x, y):
        return ((x - ORIGIN[0] - x0) * s, (z1 - (y - ORIGIN[1])) * s)

    def ring(coords):
        return [P(x, y) for x, y in coords]

    img = Image.new("RGB", (px, px), (238, 232, 222))
    d = ImageDraw.Draw(img)
    counts = {}

    def polys(geom):
        return [q for q in (geom.geoms if hasattr(geom, "geoms") else [geom]) if q.geom_type == "Polygon"]

    # areas
    for name, where, fill, outline in AREAS:
        n = 0
        for blob, props, _ in rows(where):
            geom = wkb.loads(blob)
            if not geom.intersects(tile_poly):
                continue
            for p in polys(geom):
                d.polygon(ring(p.exterior.coords), fill=fill)
                for r in p.interiors:
                    d.polygon(ring(r.coords), fill=(238, 232, 222))
                if outline:
                    d.line(ring(p.exterior.coords), fill=outline, width=2)
            n += 1
        counts[name] = n

    # water, shaded by depth later; outline kept
    water = []
    for blob, props, name in rows("layer='water'"):
        geom = wkb.loads(blob)
        if geom.intersects(tile_poly):
            water.append((name or "", geom))
            for p in polys(geom):
                d.polygon(ring(p.exterior.coords), fill=WATER, outline=(20, 60, 160))
    counts["water"] = len(water)

    # underground: hatched violet areas, dashed lines
    hatch = Image.new("L", (px, px), 0)
    hd = ImageDraw.Draw(hatch)
    n = 0
    for name in UNDERGROUND_AREA:
        for blob, _, _ in rows(f"layer='{name}'"):
            for p in polys(wkb.loads(blob)):
                hd.polygon(ring(p.exterior.coords), fill=255)
                d.line(ring(p.exterior.coords), fill=(120, 0, 160), width=2)
            n += 1
    yy, xx = np.mgrid[0:px, 0:px]
    stripes = ((xx + yy) % 8) < 3
    arr = np.asarray(img).copy()
    mask = (np.asarray(hatch) > 0) & stripes
    arr[mask] = (150, 60, 190)
    img = Image.fromarray(arr)
    d = ImageDraw.Draw(img)
    counts["tunnel_area"] = n
    for name in UNDERGROUND_LINE:
        n = 0
        for blob, _, _ in rows(f"layer='{name}'"):
            geom = wkb.loads(blob)
            for ln in (geom.geoms if hasattr(geom, "geoms") else [geom]):
                if ln.geom_type != "LineString":
                    continue
                pts = ring(shapely.segmentize(ln, 4.0).coords)
                for i in range(0, len(pts) - 1, 2):                     # dashed
                    d.line([pts[i], pts[i + 1]], fill=(110, 0, 170), width=3)
            n += 1
        counts[name] = n

    # lines
    for name, colour, width_m in LINES:
        n = 0
        w = max(1, round(width_m * s))
        for blob, _, _ in rows(f"layer='{name}'"):
            geom = wkb.loads(blob)
            for ln in (geom.geoms if hasattr(geom, "geoms") else [geom]):
                if ln.geom_type == "LineString":
                    d.line(ring(ln.coords), fill=colour, width=w)
                elif ln.geom_type == "Polygon":
                    d.line(ring(ln.exterior.coords), fill=colour, width=w)
            n += 1
        counts[name] = n

    # points
    for name, colour, dia_m, shape in POINTS:
        n = 0
        for blob, props, _ in rows(f"layer='{name}'"):
            pt = wkb.loads(blob)
            if pt.geom_type != "Point":
                pt = pt.representative_point()
            if not tile_poly.contains(pt):
                continue
            dm = dia_m
            if dm is None:                                              # trees: crown diameter, at least 3 m
                pr = json.loads(props)
                dm = None
                for k in ("krone_m", "kronedurch", "crown_m", "crown"):
                    try:
                        dm = float(pr.get(k)); break
                    except (TypeError, ValueError):
                        continue
                dm = max(3.0, min(dm or 5.0, 20.0)) * 0.6
            r = max(1.5, dm * s / 2)
            cx, cy = P(pt.x, pt.y)
            bb = [cx - r, cy - r, cx + r, cy + r]
            if shape == "circle":
                d.ellipse(bb, fill=colour, outline=(0, 0, 0))
            else:
                d.rectangle(bb, fill=colour, outline=(0, 0, 0))
            n += 1
        counts[name] = n

    # ---------------------------------------------------------------- terrain: carve water beds
    prefix, heights, head, objects, tail = read_wrp(g / "berlinfull.wrp")
    old_wrp = g / "berlinfull.before-water.wrp"
    if not old_wrp.exists():
        (g / "berlinfull.wrp").replace(old_wrp)
        prefix, heights, head, objects, tail = read_wrp(old_wrp)
    depth_areas = []
    for blob, props, _ in rows("layer='water_depth_area'"):
        try:
            dep = float(json.loads(props).get("depth_m"))
        except (TypeError, ValueError):
            continue
        depth_areas.append((wkb.loads(blob), dep))
    water_report = []
    carved_total = 0
    for name, geom in water:
        gx0, gy0, gx1, gy1 = geom.bounds
        ix0, ix1 = int((gx0 - ORIGIN[0]) // CELL), int((gx1 - ORIGIN[0]) // CELL) + 1
        iz0, iz1 = int((gy0 - ORIGIN[1]) // CELL), int((gy1 - ORIGIN[1]) // CELL) + 1
        ix0, iz0 = max(ix0, int(x0 // CELL)), max(iz0, int(z0 // CELL))
        ix1, iz1 = min(ix1, int(x1 // CELL)), min(iz1, int(z1 // CELL))
        if ix1 < ix0 or iz1 < iz0:
            continue
        IX, IZ = np.meshgrid(np.arange(ix0, ix1 + 1), np.arange(iz0, iz1 + 1))
        ex, ny = IX * CELL + ORIGIN[0], IZ * CELL + ORIGIN[1]
        inside = shapely.contains_xy(geom, ex, ny)
        if not inside.any():
            water_report.append({"name": name, "grid_points": 0, "note": "narrower than the 12 m terrain grid"})
            continue
        level = float(np.median(heights[IZ[inside], IX[inside]]))
        dist = shapely.distance(geom.boundary, shapely.points(ex[inside], ny[inside]))
        measured = np.full(dist.shape, np.nan)
        for dg, dep in depth_areas:
            if dg.intersects(geom):
                hit = shapely.contains_xy(dg, ex[inside], ny[inside])
                measured[hit] = np.fmax(measured[hit], dep)
        assumed = next((dv for key, dv in ASSUMED_DEPTH if key in name.lower()), DEFAULT_DEPTH)
        depth = np.where(np.isfinite(measured), measured, assumed)
        bed = level - depth * np.clip(dist / BANK_M, 0.25, 1.0)
        zi, xi = IZ[inside], IX[inside]
        heights[zi, xi] = np.minimum(heights[zi, xi], bed)
        carved_total += int(inside.sum())
        water_report.append({"name": name, "grid_points": int(inside.sum()), "level_m": round(level, 2),
                             "depth_max_m": round(float(depth.max()), 2),
                             "depth_source": "measured" if np.isfinite(measured).all() else
                             ("partly measured" if np.isfinite(measured).any() else "assumed")})
    write_wrp(g / "berlinfull.wrp", prefix, heights, head, objects, tail)

    img.save(g / "layers" / f"S_{tag}_lco.png")

    # legend
    entries = ([(n, f) for n, _, f, _ in AREAS] + [("water", WATER), ("tunnel / U-Bahn (unter der Erde)", (150, 60, 190))] +
               [(n, c) for n, c, _ in LINES] + [(n, c) for n, c, _, _ in POINTS])
    leg = Image.new("RGB", (520, 26 * len(entries) + 20), "white")
    ld = ImageDraw.Draw(leg)
    try:
        font = ImageFont.truetype("arial.ttf", 16)
    except OSError:
        font = ImageFont.load_default()
    for i, (n, c) in enumerate(entries):
        y = 10 + i * 26
        ld.rectangle([10, y, 40, y + 18], fill=c, outline="black")
        key = n.split(" ")[0]
        ld.text((50, y), f"{n}  ({counts.get(key, counts.get('water' if n == 'water' else key, ''))})", fill="black", font=font)
    leg.save(g / "legend.png")

    report = {"tile": tag, "metres_per_pixel": round(TILE_M / px, 3), "markers": counts,
              "water_grid_points_carved": carved_total, "water": water_report}
    (g / "data-ground-report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
