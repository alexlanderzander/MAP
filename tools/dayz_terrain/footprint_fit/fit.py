#!/usr/bin/env python3
"""Replace the generic stand-in houses with the best-fitting stock DayZ buildings per official ALKIS footprint.

Also lowers each new building onto the lowest ground under its footprint and flattens the
terrain grid points inside the footprint (no floating houses), and removes trees inside footprints.

Usage:
  fit.py WRP FOOTPRINTS.sqlite CATALOG.json LOD2_TILES.txt OUT_DIR [--bbox W S E N]   (UTM 33N metres)
Writes OUT_DIR/berlinfull.wrp, placements.csv, stats.json. Never modifies the input WRP.
"""

import argparse
import csv
import hashlib
import json
import math
import mmap
import random
import sqlite3
import struct
from collections import Counter
from pathlib import Path

import numpy as np
from shapely import wkb
from shapely.geometry import Polygon, Point
from shapely.prepared import prep
from shapely.strtree import STRtree

CELLS, CELL = 4096, 12.0
ORIGIN = (368000.0, 5796000.0)
OBJECT = struct.Struct("<12fIII")
STAND_INS = {
    "dz\\structures\\residential\\houses\\house_1w03.p3d",
    "dz\\structures\\residential\\houseblocks\\houseblock_2f1.p3d",
    "dz\\structures\\residential\\houseblocks\\houseblock_3f1.p3d",
    "dz\\structures\\industrial\\houses\\workshop3.p3d",
}
EXCLUDE = ("\\farms\\", "medical_tent", "\\misc\\", "\\camps\\", "ghost", "church", "hopper", "polytunnel", "garden")
MITTE = (392000.0 - ORIGIN[0], 5820800.0 - ORIGIN[1])
MIN_AREA, MIN_WIDTH, TOL = 35.0, 4.0, 1.03


def is_tree(model):
    return "\\plants\\tree\\" in model or "\\plants\\bush\\" in model


def read_wrp(path):
    with path.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        heights = np.frombuffer(data, "<f4", CELLS * CELLS, 24).reshape(CELLS, CELLS).copy()
        cursor = 24 + 4 * CELLS * CELLS + 2 * 1024 * 1024
        amount, _ = struct.unpack_from("<II", data, cursor)
        cursor += 8
        for _ in range(amount - 1):
            cursor += struct.unpack_from("<I", data, cursor)[0] + 8
        head = bytes(data[24 + 4 * CELLS * CELLS:cursor])  # materials index + table, kept verbatim
        prefix = bytes(data[:24])
        objects = []
        while True:
            length = struct.unpack_from("<I", data, cursor + 52)[0]
            if length == 0:
                tail = bytes(data[cursor:])
                break
            values = OBJECT.unpack_from(data, cursor)
            model = data[cursor + OBJECT.size:cursor + OBJECT.size + length].decode("utf-8")
            objects.append((values, model))
            cursor += OBJECT.size + length
    return prefix, heights, head, objects, tail


def write_wrp(path, prefix, heights, head, objects, tail):
    with path.open("wb") as f:
        f.write(prefix)
        f.write(heights.astype("<f4").tobytes())
        f.write(head)
        for values, model in objects:
            raw = model.encode("utf-8")
            f.write(OBJECT.pack(*values[:12], values[12], len(raw), values[14]))
            f.write(raw)
        f.write(tail)


def ground(heights, x, z):
    fx, fz = min(max(x / CELL, 0), CELLS - 1.001), min(max(z / CELL, 0), CELLS - 1.001)
    ix, iz = int(fx), int(fz)
    tx, tz = fx - ix, fz - iz
    h = heights
    return float((h[iz, ix] * (1 - tx) + h[iz, ix + 1] * tx) * (1 - tz) + (h[iz + 1, ix] * (1 - tx) + h[iz + 1, ix + 1] * tx) * tz)


def rect_axes(poly):
    """Minimum rotated rectangle: centre, long length, short width, yaw of the long edge (deg from north to east)."""
    mrr = poly.minimum_rotated_rectangle
    pts = list(mrr.exterior.coords)[:4]
    edges = [(pts[(i + 1) % 4][0] - pts[i][0], pts[(i + 1) % 4][1] - pts[i][1]) for i in range(4)]
    e0, e1 = edges[0], edges[1]
    l0, l1 = math.hypot(*e0), math.hypot(*e1)
    long_e, length, width = (e0, l0, l1) if l0 >= l1 else (e1, l1, l0)
    yaw = math.degrees(math.atan2(long_e[0], long_e[1])) % 180
    c = mrr.centroid
    return c.x, c.y, length, width, yaw


def model_rect(cx, cz, length, width, yaw):
    """Rectangle polygon with the long side along yaw (deg from north towards east)."""
    s, c = math.sin(math.radians(yaw)), math.cos(math.radians(yaw))
    ax, az = s * length / 2, c * length / 2      # along the long axis
    bx, bz = c * width / 2, -s * width / 2       # across
    return Polygon([(cx + ax + bx, cz + az + bz), (cx + ax - bx, cz + az - bz), (cx - ax - bx, cz - az - bz), (cx - ax + bx, cz - az + bz)])


def pose(model, cx, cz, yaw, floor):
    """WRP 3x4 transform so the model's footprint centre sits at (cx, cz) and its bottom at floor."""
    m_yaw = yaw if model["long_axis"] == "z" else yaw - 90.0
    s, c = math.sin(math.radians(m_yaw)), math.cos(math.radians(m_yaw))
    lo, hi = model["low"], model["high"]
    ox, oz = (lo[0] + hi[0]) / 2, (lo[2] + hi[2]) / 2   # footprint centre in model space
    tx = cx - (c * ox + s * oz)
    tz = cz - (-s * ox + c * oz)
    ty = floor + model["rest_y"]   # engine-measured land-contact height of the model origin
    return (c, 0.0, -s, 0.0, 1.0, 0.0, s, 0.0, c, tx, ty, tz)


USES = Counter()


GENERIC = ("\\residential\\houses\\", "\\residential\\houseblocks\\", "\\offices\\office1", "\\offices\\office2")


def pool_for(models, area):
    """Ordinary houses and apartment blocks by default (building function is unknown);
    garages/sheds only for tiny footprints, industrial halls only as a fallback for very large ones."""
    res = [m for m in models if any(g in m["model"] for g in GENERIC)]
    if area < 80:
        return res + [m for m in models if m["kind"] == "industrial" and m["length"] * m["width"] < 200]
    return res


def choose(models, length, width, central, rng):
    fits = [m for m in models if m["length"] <= length * TOL and m["width"] <= width * TOL]
    if not fits:
        return None, 0.0
    def score(m):
        cov = (m["length"] * m["width"]) / (length * width)
        tall = m["height"] >= 14 and "\\houses\\" not in m["model"]
        bonus = 0.15 if (central and tall) or (not central and not tall) else 0.0
        return cov + bonus - 0.0015 * USES[m["model"]]
    best = max(score(m) for m in fits)
    top = [m for m in fits if score(m) >= best - 0.1]
    pick = rng.choice(top)
    USES[pick["model"]] += 1
    return pick, (pick["length"] * pick["width"]) / (length * width)


def tile(poly, models, length, width, yaw, cx, cz, central, rng):
    """Fill a large footprint with a grid of copies of one model, keeping only copies fully inside."""
    candidates = [m for m in models if m["width"] <= width * TOL and m["length"] >= 10]
    if not candidates:
        return []
    candidates.sort(key=lambda m: (-(m["height"] >= 14) if central else 0, -m["length"] * m["width"]))
    inner = prep(poly.buffer(0.6))
    s, c = math.sin(math.radians(yaw)), math.cos(math.radians(yaw))
    for m in candidates[:6]:
        # alternate between models of similar width so a long row is not one repeated house
        alike = [x for x in candidates if abs(x["width"] - m["width"]) <= 2.5 and x["length"] <= m["length"] * 1.15][:4] or [m]
        rows = max(1, int(width // (m["width"] + 0.4)))
        out = []
        for r in range(rows):
            off_b = (r - (rows - 1) / 2) * (m["width"] + 0.4)
            seq, total = [], 0.0
            while True:
                nxt = rng.choice(alike)
                if total + nxt["length"] > length:
                    break
                seq.append(nxt); total += nxt["length"] + 0.4
            pos_a = -total / 2
            for nxt in seq:
                off_a = pos_a + nxt["length"] / 2
                pos_a += nxt["length"] + 0.4
                px, pz = cx + s * off_a + c * off_b, cz + c * off_a - s * off_b
                if inner.contains(model_rect(px, pz, nxt["length"], nxt["width"], yaw)):
                    out.append((nxt, px, pz)); USES[nxt["model"]] += 1
        if out:
            return out
    return []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("wrp"); ap.add_argument("footprints"); ap.add_argument("catalog"); ap.add_argument("lod2_tiles"); ap.add_argument("out")
    ap.add_argument("--bbox", nargs=4, type=float, metavar=("W", "S", "E", "N"))
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)

    models = [m for m in json.loads(Path(a.catalog).read_text())
              if "rest_y" in m and not any(x in m["model"] for x in EXCLUDE)]
    lod2 = {tuple(map(int, line.split("_"))) for line in Path(a.lod2_tiles).read_text().split() if line}
    bbox = a.bbox or (ORIGIN[0], ORIGIN[1], ORIGIN[0] + CELLS * CELL, ORIGIN[1] + CELLS * CELL)
    gx0, gz0, gx1, gz1 = bbox[0] - ORIGIN[0], bbox[1] - ORIGIN[1], bbox[2] - ORIGIN[0], bbox[3] - ORIGIN[1]

    def in_area(x, z):
        return gx0 <= x < gx1 and gz0 <= z < gz1 and (int((x + ORIGIN[0]) // 1000), int((z + ORIGIN[1]) // 1000)) not in lod2

    prefix, heights, head, objects, tail = read_wrp(Path(a.wrp))
    keep, dropped_standins = [], 0
    kept_buildings = []
    for values, model in objects:
        x, z = values[9], values[11]
        if model.lower() in STAND_INS and in_area(x, z):
            dropped_standins += 1
            continue
        keep.append((values, model))
        if not is_tree(model.lower()) and in_area(x, z):
            kept_buildings.append(Point(x, z))
    building_index = STRtree(kept_buildings) if kept_buildings else None

    con = sqlite3.connect(f"file:{a.footprints}?mode=ro", uri=True)
    rows = con.execute("SELECT f.feature_id, f.wkb FROM footprints f JOIN tile_bounds t ON t.id = f.id "
                       "WHERE f.status='valid' AND t.east >= ? AND t.west <= ? AND t.north >= ? AND t.south <= ?",
                       (gx0, gx1, gz0, gz1))  # the rtree is in game coordinates, the WKB in UTM
    placements, footprint_polys, stats, placed_grid = [], [], Counter(), {}
    for fid, blob in rows:
        geom = wkb.loads(blob)
        polys = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
        for poly in polys:
            poly = Polygon([(x - ORIGIN[0], y - ORIGIN[1]) for x, y, *_ in poly.exterior.coords],
                           [[(x - ORIGIN[0], y - ORIGIN[1]) for x, y, *_ in r.coords] for r in poly.interiors])
            if not poly.is_valid:
                poly = poly.buffer(0)
                if poly.geom_type != "Polygon":
                    stats["skip_invalid"] += 1; continue
            c = poly.representative_point()
            if not in_area(c.x, c.y):
                continue
            stats["footprints"] += 1
            if poly.area < MIN_AREA:
                stats["skip_small"] += 1; continue
            if building_index is not None and len(building_index.query(poly, predicate="contains")):
                stats["skip_existing_building"] += 1; continue
            cx, cz, length, width, yaw = rect_axes(poly)
            if width < MIN_WIDTH:
                stats["skip_thin"] += 1; continue
            central = math.hypot(cx - MITTE[0], cz - MITTE[1]) < 6500
            rng = random.Random(int(hashlib.sha1(fid.encode()).hexdigest()[:12], 16))
            pool = pool_for(models, poly.area)
            single, coverage = choose(pool, length, width, central, rng)
            chosen = []
            if single is not None and (coverage >= 0.55 or length < 30):
                chosen = [(single, cx, cz)]
                stats["single"] += 1
            else:
                chosen = tile(poly, pool, length, width, yaw, cx, cz, central, rng)
                if not chosen and poly.area >= 1500:
                    chosen = tile(poly, [m for m in models if m["kind"] == "industrial"], length, width, yaw, cx, cz, central, rng)
                if chosen:
                    stats["tiled"] += 1
                elif single is not None:
                    chosen = [(single, cx, cz)]; stats["single_low_cover"] += 1
                else:
                    stats["skip_no_fit"] += 1; continue
            for m, px, pz in chosen:
                rect = model_rect(px, pz, m["length"], m["width"], yaw)
                # no two placed buildings may overlap (footprints can overlap or models overhang slightly)
                cells = {(int(x // 40), int(z // 40)) for x, z in list(rect.exterior.coords)[:4] + [(px, pz)]}
                if any(rect.intersection(o).area > 1.5 for cell in cells for o in placed_grid.get(cell, ())):
                    stats["skip_overlap"] += 1
                    continue
                for cell in cells:
                    placed_grid.setdefault(cell, []).append(rect)
                corners = list(rect.exterior.coords)[:4] + [(px, pz)]
                floor = min(ground(heights, x, z) for x, z in corners)
                placements.append((m, px, pz, yaw, floor, rect))
            footprint_polys.append(poly)

    # Point 1: flatten terrain grid points inside each new building (lowest floor wins where buildings share a point).
    target = {}
    for m, px, pz, yaw, floor, rect in placements:
        r = rect.buffer(2.0)
        x0, z0, x1, z1 = r.bounds
        pr = prep(r)
        for iz in range(max(int(z0 // CELL), 0), min(int(z1 // CELL) + 2, CELLS)):
            for ix in range(max(int(x0 // CELL), 0), min(int(x1 // CELL) + 2, CELLS)):
                if pr.contains(Point(ix * CELL, iz * CELL)):
                    target[(iz, ix)] = min(target.get((iz, ix), 1e9), floor - 0.05)
    lowered = 0
    for (iz, ix), h in target.items():
        if heights[iz, ix] > h:
            lowered += 1
        heights[iz, ix] = h
    stats["terrain_points_flattened"] = len(target)

    # Remove trees standing inside new buildings.
    rect_index = STRtree([p[5] for p in placements]) if placements else None
    final, trees_removed = [], 0
    for values, model in keep:
        if rect_index is not None and is_tree(model.lower()) and in_area(values[9], values[11]):
            if len(rect_index.query(Point(values[9], values[11]).buffer(1.0), predicate="intersects")):
                trees_removed += 1
                continue
        final.append((values, model))
    next_id = max(v[12] for v, _ in objects) + 1
    with (out / "placements.csv").open("w", newline="") as f:
        w = csv.writer(f); w.writerow(("model", "x", "z", "yaw", "floor"))
        for m, px, pz, yaw, floor, rect in placements:
            final.append((pose(m, px, pz, yaw, floor) + (next_id, 0, 0), m["model"]))
            w.writerow((m["model"], f"{px:.2f}", f"{pz:.2f}", f"{yaw:.2f}", f"{floor:.2f}"))
            next_id += 1
    write_wrp(out / "berlinfull.wrp", prefix, heights, head, final, tail)
    stats.update(stand_ins_removed=dropped_standins, new_buildings=len(placements), trees_removed=trees_removed,
                 distinct_models=len({p[0]["model"] for p in placements}), objects_before=len(objects), objects_after=len(final))
    (out / "stats.json").write_text(json.dumps(stats, indent=1))
    print(json.dumps(stats, indent=1))


if __name__ == "__main__":
    main()
