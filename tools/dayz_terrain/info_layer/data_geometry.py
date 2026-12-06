#!/usr/bin/env python3
"""Data geometry for a pilot area: every ground surface and line of the information layer becomes real geometry in
the world (flat coloured plates draped on the terrain), underground objects are placed at their depth below ground,
water gets one level per water body. No painted ground image.

  data_geometry.py --info info.sqlite --wrp WRP_IN --dgm-wrp ORIGINAL_WRP --bbox W S E N --out OUT_DIR [--cell 125]

WRP_IN        terrain to build on (objects in it are kept)
ORIGINAL_WRP  terrain with the official DGM1 heights (before any carving), for the water levels
Steps:
 1. building pads: grid points inside a ground-level footprint get the footprint's median height
 2. water: one level per water body name (median of the DGM1 heights inside all its parts), bed carved to the
    measured depth (water_depth_area) or an assumed depth by type; flat water plate at the level
 3. surfaces (carriageway, sidewalk, park ...) and lines (curb, path, rail ...) cut along the 12 m terrain grid,
    triangulated and draped on the terrain, each class a little higher than the one below it
 4. underground (OSM layer -1..-4, tunnel areas, underground parking): plates at LAYER_DEPTH metres per level below
    ground (assumed depth, the data has the level, not the metres)
 5. bridges (level 1 areas): flat deck at the higher bank height
Elevated tracks (U-Bahn/S-Bahn/rail/tram with layer >= 1 or bridge) are drawn at VIADUCT_M per level above the\noriginal ground (assumed height); other level-1 parts (building overhangs, footbridges) are not drawn.
OUT_DIR/berlinfull.wrp, OUT_DIR/models/surfaces/sf_*.p3d, OUT_DIR/geometry-report.json
"""

import argparse
import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import shapely
from shapely import wkb
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "footprint_fit"))
from contact_markers import ground, mlod  # noqa: E402
from fit import CELL, read_wrp, write_wrp  # noqa: E402

ORIGIN = (368000.0, 5796000.0)
MODEL_DIR = "riffy\\berlinfull\\models\\surfaces"
LAYER_DEPTH = 7.0
VIADUCT_M = 6.0                      # assumed height per OSM layer level for elevated tracks (data has no metres)
BANK_M = 8.0
ASSUMED_DEPTH = [("spree", 4.0), ("kanal", 2.5), ("graben", 1.5), ("see", 3.0), ("teich", 1.5)]
DEFAULT_DEPTH = 2.0

# ground surfaces: name, sql, colour, lift above terrain (m)
AREAS = [
    ("park", "layer='land_use' AND props LIKE '%\"category\": \"park\"%'", (0.55, 0.78, 0.45), 0.04),
    ("forest", "layer='land_use' AND props LIKE '%\"category\": \"forest\"%'", (0.30, 0.55, 0.28), 0.04),
    ("sport_area", "layer='sport_area'", (0.45, 0.75, 0.35), 0.05),
    ("footpath_area", "layer='footpath_area'", (0.85, 0.80, 0.66), 0.06),
    ("sidewalk", "layer='sidewalk'", (0.78, 0.78, 0.78), 0.07),
    ("stairs_ramp", "layer='stairs_ramp'", (0.62, 0.55, 0.42), 0.08),
    ("carriageway", "layer='carriageway'", (0.33, 0.33, 0.36), 0.08),
    ("cycleway", "layer='cycleway'", (0.72, 0.30, 0.26), 0.09),
    ("tram_track_bed", "layer='tram_track_bed'", (0.52, 0.42, 0.30), 0.09),
    ("platform", "layer='platform'", (0.88, 0.76, 0.22), 0.10),
    ("fountain_area", "layer='fountain_area'", (0.45, 0.72, 0.92), 0.10),
    ("building_plot", "layer='building_plot'", (0.93, 0.70, 0.55), 0.11),
]
# lines: name, colour, width (m), lift
LINES = [
    ("path", (0.66, 0.47, 0.24), 1.5, 0.12), ("steps", (0.47, 0.31, 0.16), 2.0, 0.12),
    ("curb", (0.15, 0.15, 0.15), 0.3, 0.13), ("wall", (0.24, 0.20, 0.18), 0.5, 0.13),
    ("barrier_line", (0.47, 0.39, 0.35), 0.2, 0.13), ("tram_line", (0.78, 0.08, 0.16), 1.435, 0.13),
    ("rail_line", (0.12, 0.12, 0.12), 1.435, 0.13), ("sbahn_line", (0.0, 0.55, 0.24), 1.435, 0.13),
    ("waterway_line", (0.16, 0.43, 0.86), 1.0, 0.12), ("subway_line", (0.0, 0.30, 0.75), 1.435, 0.13),
]
ELEVATED = {"subway_line", "sbahn_line", "rail_line", "tram_line"}     # drawn at VIADUCT_M per level above ground
UNDER_COLOUR = (0.55, 0.20, 0.75)
UNDER_LINES = [("subway_line", 3.0), ("sbahn_line", 3.0), ("rail_line", 3.0), ("indoor_corridor", 3.0), ("steps", 2.0)]
WATER_COLOUR = (0.22, 0.48, 0.85)
BRIDGE_COLOUR = (0.60, 0.50, 0.72)


def tex(rgb, alpha=1.0):
    r, g, b = rgb
    return f"#(argb,8,8,3)color({r:.2f},{g:.2f},{b:.2f},{alpha:.2f},{'ca' if alpha < 1 else 'co'})"


def props_of(p):
    try:
        return json.loads(p) if p else {}
    except ValueError:
        return {}


def osm_layer(d):
    try:
        return int(float(d.get("layer")))
    except (TypeError, ValueError):
        return None


def polys(g):
    if g.is_empty:
        return []
    if g.geom_type == "Polygon":
        return [g]
    if hasattr(g, "geoms"):
        out = []
        for q in g.geoms:
            out += polys(q)
        return out
    return []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--info", required=True); ap.add_argument("--wrp", required=True)
    ap.add_argument("--dgm-wrp", required=True)
    ap.add_argument("--bbox", nargs=4, type=float, required=True); ap.add_argument("--out", required=True)
    ap.add_argument("--cell", type=float, default=125.0)
    a = ap.parse_args()
    out = Path(a.out); (out / "models" / "surfaces").mkdir(parents=True, exist_ok=True)
    W, S, E, N = a.bbox
    area = box(W, S, E, N)
    gx0, gz0, gx1, gz1 = W - ORIGIN[0], S - ORIGIN[1], E - ORIGIN[0], N - ORIGIN[1]
    con = sqlite3.connect(f"file:{a.info}?mode=ro", uri=True)
    sectors = [f"{sx:03d}_{sz:03d}" for sx in range(int(gx0 // 1000) - 1, int(gx1 // 1000) + 2)
               for sz in range(int(gz0 // 1000) - 1, int(gz1 // 1000) + 2)]
    sec = "sector IN (" + ",".join(f"'{q}'" for q in sectors) + ")"
    prefix, heights, head, objects, tail = read_wrp(Path(a.wrp))
    _, dgm, _, _, _ = read_wrp(Path(a.dgm_wrp))
    report = {"bbox_utm": a.bbox, "assumed_depth_per_level_m": LAYER_DEPTH, "surfaces": {}, "lines": {},
              "underground": {}, "elevated": {}, "water": [], "skipped_above_ground": {}}

    def rows(where):
        for blob, p, name in con.execute(f"SELECT wkb, props, name FROM features WHERE {sec} AND {where}"):
            g = wkb.loads(blob)
            if g.intersects(area):
                yield g, props_of(p), name or ""

    def grid_points(g):
        bx0, by0, bx1, by1 = g.bounds
        IX, IZ = np.meshgrid(np.arange(int((bx0 - ORIGIN[0]) // CELL), int((bx1 - ORIGIN[0]) // CELL) + 2),
                             np.arange(int((by0 - ORIGIN[1]) // CELL), int((by1 - ORIGIN[1]) // CELL) + 2))
        inside = shapely.contains_xy(g, IX * CELL + ORIGIN[0], IZ * CELL + ORIGIN[1])
        return IX[inside], IZ[inside]

    # 1. building pads
    level_of = defaultdict(list)
    for g, d, _ in rows("layer='building_plot'"):
        if d.get("level", 0) != 0:
            continue
        for ix, iz in zip(*grid_points(g)):
            level_of[(iz, ix)].append(float(heights[iz, ix]))
    for (iz, ix), hs in level_of.items():
        heights[iz, ix] = float(np.median(hs))
    report["pads_grid_points"] = len(level_of)

    # 2. water: one level per name
    depth_areas = []
    for g, d, _ in rows("layer='water_depth_area'"):
        try:
            depth_areas.append((g, float(d.get("depth_m"))))
        except (TypeError, ValueError):
            pass
    bodies = defaultdict(list)
    for g, d, name in rows("layer='water'"):
        bodies[name or f"unnamed_{len(bodies)}"].append(g)
    water_plates = []
    for name, parts in bodies.items():
        parts = polys(shapely.unary_union(parts).buffer(0.01))
        hs = []
        for g in parts:
            ix, iz = grid_points(g)
            hs += list(dgm[iz, ix])
        if not hs:
            report["water"].append({"name": name, "note": "narrower than the 12 m grid, plate only"})
        level = float(np.median(hs)) if hs else float(np.median([ground(dgm, c[0] - ORIGIN[0], c[1] - ORIGIN[1])
                                                                  for c in parts[0].exterior.coords]))
        assumed = next((v for k, v in ASSUMED_DEPTH if k in name.lower()), DEFAULT_DEPTH)
        n_meas = 0
        for g in parts:
            ix, iz = grid_points(g)
            if len(ix):
                ex, ny = ix * CELL + ORIGIN[0], iz * CELL + ORIGIN[1]
                dist = shapely.distance(g.boundary, shapely.points(ex, ny))
                meas = np.full(len(ix), np.nan)
                for dg, dep in depth_areas:
                    if dg.intersects(g):
                        hit = shapely.contains_xy(dg, ex, ny)
                        meas[hit] = np.fmax(meas[hit], dep)
                n_meas += int(np.isfinite(meas).sum())
                depth = np.where(np.isfinite(meas), meas, assumed)
                heights[iz, ix] = np.minimum(dgm[iz, ix], level - depth * np.clip(dist / BANK_M, 0.25, 1.0))
            water_plates.append((g.intersection(area.buffer(50)), level))
        report["water"].append({"name": name, "parts": len(parts), "level_m": round(level, 2),
                                "assumed_depth_m": assumed, "measured_grid_points": n_meas})

    # geometry collection per model cell
    cells = defaultdict(lambda: ([], []))

    def add_poly(p, colour_tex, z_of, both=True):
        """triangulate p (UTM polygon), split along the terrain grid; z_of(gx, gz) gives the height."""
        p = p.intersection(area)
        for q in polys(p):
            bx0, by0, bx1, by1 = q.bounds
            xs = np.arange(np.floor((bx0 - ORIGIN[0]) / CELL) * CELL, bx1 - ORIGIN[0] + CELL, CELL) + ORIGIN[0]
            ys = np.arange(np.floor((by0 - ORIGIN[1]) / CELL) * CELL, by1 - ORIGIN[1] + CELL, CELL) + ORIGIN[1]
            for x in xs:
                for y in ys:
                    piece = q.intersection(box(x, y, x + CELL, y + CELL))
                    for pp in polys(piece):
                        tris = shapely.constrained_delaunay_triangles(pp)
                        for t in tris.geoms:
                            c = list(t.exterior.coords)[:3]
                            cxg = sum(v[0] for v in c) / 3 - ORIGIN[0]
                            czg = sum(v[1] for v in c) / 3 - ORIGIN[1]
                            key = (int(cxg // a.cell), int(czg // a.cell))
                            ox, oz = (key[0] + 0.5) * a.cell, (key[1] + 0.5) * a.cell
                            pts, faces = cells[key]
                            b = len(pts)
                            for vx, vy in c:
                                gx, gz = vx - ORIGIN[0], vy - ORIGIN[1]
                                pts.append((gx - ox, z_of(gx, gz), gz - oz))
                            faces.append((b, b + 1, b + 2, colour_tex))
                            if both:
                                faces.append((b, b + 2, b + 1, colour_tex))

    def draped(lift):
        return lambda gx, gz: ground(heights, gx, gz) + lift

    # 3. surfaces
    for name, where, colour, lift in AREAS:
        n = skipped = 0
        t = tex(colour)
        for g, d, _ in rows(where):
            lvl = d.get("level", 0)
            if lvl not in (0, None):
                if lvl == -1 and name in ("building_plot", "platform"):
                    add_poly(g, tex(UNDER_COLOUR), draped(-LAYER_DEPTH / 2 if name == "building_plot" else -LAYER_DEPTH))
                    report["underground"][name] = report["underground"].get(name, 0) + 1
                else:
                    skipped += 1
                continue
            add_poly(g, t, draped(lift)); n += 1
        report["surfaces"][name] = n
        if skipped:
            report["skipped_above_ground"][name] = skipped

    # water plates (flat, half transparent) and bridges (flat deck at the higher end)
    for g, level in water_plates:
        add_poly(g, tex(WATER_COLOUR, 0.65), lambda gx, gz, L=level: L)
    nb = 0
    for g, d, _ in rows("layer='bridge_area'"):
        deck = max(ground(heights, x - ORIGIN[0], y - ORIGIN[1]) for x, y in
                   (c for q in polys(g) for c in q.exterior.coords)) + 0.12
        add_poly(g, tex(BRIDGE_COLOUR), lambda gx, gz, D=deck: D); nb += 1
    report["surfaces"]["bridge_area"] = nb

    # 4. lines on the ground and underground
    under_names = {n for n, _ in UNDER_LINES}
    for name, colour, width, lift in LINES:
        n = up = 0
        t = tex(colour)
        for g, d, _ in rows(f"layer='{name}'"):
            L = osm_layer(d)
            if (L is not None and L < 0) or d.get("tunnel") == "yes":
                continue                                     # drawn underground below
            if (L is not None and L > 0) or d.get("bridge") == "yes" or d.get("level", 0) == 1:
                if name in ELEVATED:
                    lv = L if (L is not None and L > 0) else 1
                    add_poly(g.buffer(width / 2 + 0.5, cap_style="flat"), t, lambda gx, gz, H=lv * VIADUCT_M: ground(dgm, gx, gz) + H)
                    report["elevated"][name] = report["elevated"].get(name, 0) + 1
                else:
                    up += 1
                continue
            add_poly(g.buffer(width / 2, cap_style="flat"), t, draped(lift)); n += 1
        report["lines"][name] = n
        if up:
            report["skipped_above_ground"][name] = up
    t_under = tex(UNDER_COLOUR)
    for name, width in UNDER_LINES:
        n = 0
        for g, d, _ in rows(f"layer='{name}'"):
            L = osm_layer(d)
            if L is None and d.get("tunnel") == "yes":
                L = -1
            if L is None and d.get("level", 0) == -1:
                L = -1
            if L is None or L >= 0:
                continue
            add_poly(g.buffer(width / 2, cap_style="flat"), t_under, draped(L * LAYER_DEPTH)); n += 1
        report["underground"][name] = n
    n = 0
    for g, d, _ in rows("layer='tunnel_area'"):
        add_poly(g, tex(UNDER_COLOUR, 0.8), draped(-LAYER_DEPTH)); n += 1
    report["underground"]["tunnel_area"] = n

    # 5. models
    next_id = max((v[12] for v, _ in objects), default=0) + 1
    models = tris = 0
    for (kx, kz), (pts, faces) in sorted(cells.items()):
        if not faces:
            continue
        if len(pts) > 60000:
            raise SystemExit(f"cell {kx},{kz}: {len(pts)} points, use a smaller --cell")
        name = f"sf_{kx:05d}_{kz:05d}"
        (out / "models" / "surfaces" / f"{name}.p3d").write_bytes(mlod(pts, faces))
        objects.append(((1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, (kx + 0.5) * a.cell, 0.0, (kz + 0.5) * a.cell,
                         next_id, 0, 0), f"{MODEL_DIR}\\{name}.p3d"))
        next_id += 1; models += 1; tris += len(faces)
    report["models"] = models
    report["faces"] = tris
    write_wrp(out / "berlinfull.wrp", prefix, heights, head, objects, tail)
    (out / "geometry-report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
