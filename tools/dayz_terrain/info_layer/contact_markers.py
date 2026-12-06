#!/usr/bin/env python3
"""Ground-contact markers for a pilot area: every point object of the information layer (lamp, tree, sign, bench ...)
becomes a flat coloured plate of its real footprint - only where it touches the ground - lying 2 cm on the terrain.
Also flattens the terrain under every building footprint (parks and hills stay as they are).

  contact_markers.py --info info.sqlite --wrp WRP_IN --out OUT_DIR --bbox W S E N [--cell 250] [--sizes sizes.json]

OUT_DIR/berlinfull.wrp                  WRP_IN + flattened building pads + one marker object per cell
OUT_DIR/models/markers/mk_XXXXX_ZZZZZ.p3d editable MLOD per cell (visual LOD + tiny geometry with autocenter=0)
OUT_DIR/markers-report.json             markers per class (data points in the area vs. plates written), pads

Footprint sizes (metres, ground contact only) are in SIZES; --sizes overrides them from a JSON file.
"""

import argparse
import json
import math
import sqlite3
import struct
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import shapely
from shapely import wkb
from shapely.geometry import Point, box
from shapely.strtree import STRtree

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "footprint_fit"))
from fit import CELL, CELLS, read_wrp, write_wrp  # noqa: E402

ORIGIN = (368000.0, 5796000.0)
LIFT = 0.16
MODEL_DIR = "riffy\\berlinfull\\models\\markers"

# layer: (colour RGB 0..1, shape, size). shapes: disc (diameter), square (side), rect (w, l),
# legs (n feet of size w x l, spacing s along the object axis), trunk (diameter from stammumfg)
SIZES = {
    "street_lamp":     ((1.0, 0.85, 0.0), "disc", 0.30),
    "traffic_signals": ((0.95, 0.0, 0.0), "disc", 0.20),
    "traffic_sign":    ((1.0, 0.5, 0.0), "disc", 0.10),
    "bus_stop":        ((0.9, 0.0, 0.8), "disc", 0.10),
    "tram_stop":       ((0.7, 0.0, 0.65), "disc", 0.10),
    "street_tree":     ((0.1, 0.65, 0.2), "trunk", 0.30),
    "park_tree":       ((0.1, 0.5, 0.15), "trunk", 0.30),
    "bench":           ((0.55, 0.32, 0.12), "legs", (2, 0.10, 0.50, 1.50)),
    "waste_basket":    ((0.4, 0.4, 0.4), "disc", 0.15),
    "fire_hydrant":    ((1.0, 0.15, 0.5), "disc", 0.30),
    "bicycle_parking": ((0.0, 0.7, 0.7), "legs", (2, 0.05, 0.05, 0.70)),
    "post_box":        ((1.0, 0.9, 0.0), "square", 0.40),
    "street_cabinet":  ((0.45, 0.45, 0.6), "rect", (0.80, 0.30)),
    "advertising":     ((0.6, 0.0, 1.0), "disc", 1.20),
    "manhole":         ((0.2, 0.2, 0.2), "disc", 0.62),
    "toilets":         ((0.0, 0.45, 1.0), "rect", (3.0, 2.0)),
    "drinking_water":  ((0.0, 0.8, 1.0), "disc", 0.40),
    "fountain":        ((0.0, 0.6, 1.0), "disc", 1.00),
    "flagpole":        ((0.8, 0.8, 1.0), "disc", 0.15),
    "charging_station":((0.0, 0.85, 0.0), "rect", (0.6, 0.3)),
    "surveillance":    ((0.3, 0.3, 0.3), "disc", 0.15),
    "barrier_point":   ((0.5, 0.4, 0.35), "disc", 0.15),
    "subway_entrance": ((0.0, 0.3, 0.8), "rect", (2.5, 6.0)),
    "elevator":        ((0.4, 0.0, 0.8), "square", 2.0),
    "artwork":         ((1.0, 0.0, 0.6), "disc", 1.0),
    "historic":        ((0.6, 0.25, 0.0), "disc", 1.0),
    "information":     ((0.2, 0.6, 1.0), "disc", 0.15),
    "vending_machine": ((0.9, 0.5, 0.5), "rect", (1.0, 0.8)),
    "rail_signal":     ((0.3, 0.3, 0.3), "disc", 0.20),
    "parking_entrance":((0.2, 0.2, 0.8), "rect", (3.0, 6.0)),
    "bridge_pier":     ((0.35, 0.2, 0.55), "square", 1.0),
    "crossing":        ((1.0, 1.0, 1.0), "rect", (0.3, 3.0)),
    "level_crossing":  ((1.0, 1.0, 1.0), "rect", (0.3, 3.0)),
    "clearance":       ((0.5, 0.5, 0.5), "disc", 0.10),
}
ALIGN = {"bench", "bicycle_parking", "street_cabinet", "toilets", "subway_entrance", "vending_machine",
         "charging_station", "parking_entrance", "crossing", "level_crossing"}
ALIGN_LINES = ("road_centerline", "path", "curb", "steps")


# ---------------------------------------------------------------- MLOD writer
def tag(name, data):
    return b"\x01" + name.encode() + b"\x00" + struct.pack("<I", len(data)) + data


def lod(points, faces, resolution, extra_tags=b""):
    """points: [(x, y, z)], faces: [(i0, i1, i2, texture)] in model space (x east, y up, z north)."""
    out = bytearray(struct.pack("<4s6I", b"P3DM", 28, 256, len(points), 1, len(faces), 0))
    for x, y, z in points:
        out += struct.pack("<3fI", x, y, z, 0)
    out += struct.pack("<3f", 0.0, 1.0, 0.0)
    for i0, i1, i2, tex in faces:
        out += struct.pack("<I", 3)
        for i in (i0, i1, i2):
            out += struct.pack("<IIff", i, 0, 0.0, 0.0)
        out += struct.pack("<IIff", 0, 0, 0.0, 0.0)            # unused 4th vertex
        out += struct.pack("<I", 0)
        out += tex.encode() + b"\x00" + b"\x00"                # texture, no material
    out += b"TAGG" + extra_tags + tag("#EndOfFile#", b"") + struct.pack("<f", resolution)
    return bytes(out)


def prop(key, value):
    return tag("#Property#", key.encode().ljust(64, b"\x00") + value.encode().ljust(64, b"\x00"))


def mlod(points, faces):
    geo_pts = [(-0.2, -3.0, -0.2), (0.2, -3.0, -0.2), (0.0, -3.0, 0.2), (0.0, -2.6, 0.0)]
    geo_faces = [(0, 1, 2, ""), (0, 3, 1, ""), (1, 3, 2, ""), (2, 3, 0, "")]
    geo_tags = tag("Component01", bytes([1] * 4) + bytes([1] * 4))     # one byte per point, one per face
    geo_tags += tag("#Mass#", struct.pack("<4f", 1.0, 1.0, 1.0, 1.0))
    geo_tags += prop("autocenter", "0") + prop("class", "house") + prop("map", "hide")
    return (b"MLOD" + struct.pack("<II", 257, 2) + lod(points, faces, 1.0) +
            lod(geo_pts, geo_faces, 1e13, geo_tags))


def texture(rgb):
    r, g, b = rgb
    return f"#(argb,8,8,3)color({r:.2f},{g:.2f},{b:.2f},1,co)"


# ---------------------------------------------------------------- shapes
def outline(shape, size, cx, cz, angle, props):
    """List of polygons (each a list of (x, z)) for one marker."""
    def rect(w, l, ox=0.0, oz=0.0):
        ca, sa = math.cos(angle), math.sin(angle)
        pts = []
        for dx, dz in ((-w / 2, -l / 2), (w / 2, -l / 2), (w / 2, l / 2), (-w / 2, l / 2)):
            x, z = dx + ox, dz + oz
            pts.append((cx + x * ca - z * sa, cz + x * sa + z * ca))
        return pts

    def disc(d, n=12):
        return [(cx + d / 2 * math.cos(2 * math.pi * i / n), cz + d / 2 * math.sin(2 * math.pi * i / n)) for i in range(n)]

    if shape == "disc":
        return [disc(size)]
    if shape == "trunk":
        try:
            d = float(props.get("stammumfg")) / math.pi / 100.0
        except (TypeError, ValueError):
            d = size
        return [disc(min(max(d, 0.08), 3.0), 16)]
    if shape == "square":
        return [rect(size, size)]
    if shape == "rect":
        return [rect(size[1], size[0])]
    if shape == "legs":
        n, w, l, spacing = size
        return [rect(l, w, 0.0, -spacing / 2 + spacing * i / max(n - 1, 1)) for i in range(n)]
    raise ValueError(shape)


def ground(heights, x, z):
    fx, fz = min(max(x / CELL, 0), CELLS - 1.001), min(max(z / CELL, 0), CELLS - 1.001)
    ix, iz = int(fx), int(fz)
    tx, tz = fx - ix, fz - iz
    h = heights
    # the engine splits each grid square into two triangles; take the higher of both possible diagonals so a
    # plate never sinks below the ground
    a, b, c, d = h[iz, ix], h[iz, ix + 1], h[iz + 1, ix], h[iz + 1, ix + 1]
    d1 = a + tx * (b - a) + tz * (d - b) if tx >= tz else a + tz * (c - a) + tx * (d - c)
    d2 = a + tx * (b - a) + tz * (c - a) if tx + tz <= 1 else d + (1 - tx) * (c - d) + (1 - tz) * (b - d)
    return max(d1, d2)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--info", required=True); ap.add_argument("--wrp", required=True); ap.add_argument("--out", required=True)
    ap.add_argument("--bbox", nargs=4, type=float, required=True); ap.add_argument("--cell", type=float, default=250.0)
    ap.add_argument("--sizes"); ap.add_argument("--no-pads", action="store_true")
    a = ap.parse_args()
    sizes = dict(SIZES)
    if a.sizes:
        for k, v in json.loads(Path(a.sizes).read_text()).items():
            sizes[k] = (tuple(v[0]), v[1], tuple(v[2]) if isinstance(v[2], list) else v[2])
    out = Path(a.out); (out / "models" / "markers").mkdir(parents=True, exist_ok=True)
    W, S, E, N = a.bbox
    area = box(W, S, E, N)
    gx0, gz0, gx1, gz1 = W - ORIGIN[0], S - ORIGIN[1], E - ORIGIN[0], N - ORIGIN[1]
    con = sqlite3.connect(f"file:{a.info}?mode=ro", uri=True)
    sectors = [f"{sx:03d}_{sz:03d}" for sx in range(int(gx0 // 1000), int(gx1 // 1000) + 1)
               for sz in range(int(gz0 // 1000), int(gz1 // 1000) + 1)]
    sec = "sector IN (" + ",".join(f"'{q}'" for q in sectors) + ")"
    prefix, heights, head, objects, tail = read_wrp(Path(a.wrp))
    report = {"bbox_utm": a.bbox, "cell_m": a.cell, "markers": {}, "pads": {}}

    # 1. flatten building pads: every grid point inside a footprint gets the footprint's ground level
    pads = 0
    level_of = {}
    for blob, props in ([] if a.no_pads else con.execute(f"SELECT wkb, props FROM features WHERE {sec} AND layer='building_plot'")):
        if json.loads(props).get("level", 0) != 0:
            continue
        g = wkb.loads(blob)
        if not g.intersects(area):
            continue
        bx0, by0, bx1, by1 = g.bounds
        IX, IZ = np.meshgrid(np.arange(int((bx0 - ORIGIN[0]) // CELL), int((bx1 - ORIGIN[0]) // CELL) + 2),
                             np.arange(int((by0 - ORIGIN[1]) // CELL), int((by1 - ORIGIN[1]) // CELL) + 2))
        inside = shapely.contains_xy(g, IX * CELL + ORIGIN[0], IZ * CELL + ORIGIN[1])
        if not inside.any():
            continue
        for ix, iz in zip(IX[inside], IZ[inside]):
            level_of.setdefault((iz, ix), []).append(float(heights[iz, ix]))
    for (iz, ix), hs in level_of.items():
        heights[iz, ix] = float(np.median(hs))
        pads += 1
    report["pads"]["grid_points_flattened"] = pads

    # 2. alignment lines for benches etc.
    lines = [wkb.loads(b) for (b,) in con.execute(
        f"SELECT wkb FROM features WHERE {sec} AND layer IN ({','.join(repr(x) for x in ALIGN_LINES)})")]
    tree = STRtree(lines) if lines else None

    def axis_angle(x, y):
        if tree is None:
            return 0.0
        ln = lines[tree.nearest(Point(x, y))]
        d = ln.project(Point(x, y))
        p0, p1 = ln.interpolate(max(d - 1.0, 0)), ln.interpolate(min(d + 1.0, ln.length))
        return math.atan2(p1.y - p0.y, p1.x - p0.x) - math.pi / 2     # object long axis along the line

    # 3. markers per cell
    cells = defaultdict(lambda: ([], []))
    for layer, (rgb, shape, size) in sizes.items():
        found = written = 0
        tex = texture(rgb)
        for blob, props in con.execute(f"SELECT wkb, props FROM features WHERE {sec} AND layer=?", (layer,)):
            pt = wkb.loads(blob)
            if pt.geom_type != "Point":
                continue
            if not area.contains(pt):
                continue
            found += 1
            gx, gz = pt.x - ORIGIN[0], pt.y - ORIGIN[1]
            ang = axis_angle(pt.x, pt.y) if layer in ALIGN else 0.0
            key = (int(gx // a.cell), int(gz // a.cell))
            cx, cz = (key[0] + 0.5) * a.cell, (key[1] + 0.5) * a.cell
            pts, faces = cells[key]
            for poly in outline(shape, size, gx, gz, ang, json.loads(props)):
                base = len(pts)
                for x, z in poly:
                    pts.append((x - cx, ground(heights, x, z) + LIFT, z - cz))
                pts.append((sum(p[0] for p in poly) / len(poly) - cx,
                            ground(heights, gx, gz) + LIFT, sum(p[1] for p in poly) / len(poly) - cz))
                c = len(pts) - 1
                k = len(poly)
                for i in range(k):
                    i0, i1 = base + i, base + (i + 1) % k
                    faces.append((c, i0, i1, tex)); faces.append((c, i1, i0, tex))   # both sides visible
            written += 1
        report["markers"][layer] = {"data_points": found, "plates": written}

    # 4. write models and place one object per cell (identity rotation, origin at the cell centre, heights absolute)
    next_id = max((v[12] for v, _ in objects), default=0) + 1
    models = 0
    for (kx, kz), (pts, faces) in sorted(cells.items()):
        if not faces:
            continue
        if len(pts) > 60000:
            raise SystemExit(f"cell {kx},{kz}: {len(pts)} points, use a smaller --cell")
        name = f"mk_{kx:05d}_{kz:05d}"
        (out / "models" / "markers" / f"{name}.p3d").write_bytes(mlod(pts, faces))
        cx, cz = (kx + 0.5) * a.cell, (kz + 0.5) * a.cell
        objects.append(((1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, cx, 0.0, cz, next_id, 0, 0),
                        f"{MODEL_DIR}\\{name}.p3d"))
        next_id += 1
        models += 1
    report["models"] = models
    write_wrp(out / "berlinfull.wrp", prefix, heights, head, objects, tail)
    (out / "markers-report.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
