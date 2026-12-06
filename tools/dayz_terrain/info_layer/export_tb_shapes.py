#!/usr/bin/env python3
"""Export an information layer (info.sqlite) as Terrain Builder shape files, one per layer.

  export_tb_shapes.py INFO_DIR OUT_DIR [--tb-origin-x 200000]

Coordinates are written in Terrain Builder space like export_terrain_builder.py: x = UTM - 368000 + tb_origin_x,
y = UTM - 5796000. In Terrain Builder: Layers manager > Shapes > new layer, then File > Import > Shapes (.shp).
Attributes: LAYER, NAME, plus up to a few layer-specific fields (HEIGHT, FLOORS, SPECIES, SIGN, TUNNEL, LEVEL).
"""

import argparse
import json
import os
import sqlite3
from collections import defaultdict

import shapefile
from shapely import wkb

ORIGIN = (368000.0, 5796000.0)
FIELDS = [("LAYER", "C", 24), ("NAME", "C", 160), ("HEIGHT", "N", 8, 2), ("FLOORS", "C", 8), ("SPECIES", "C", 80),
          ("SIGN", "C", 80), ("TUNNEL", "C", 20), ("LEVEL", "N", 3, 0), ("CATEGORY", "C", 20), ("FUNCTION", "C", 80),
          ("RESOLVED", "C", 20), ("DEPTH", "N", 6, 2), ("ROOF", "C", 8), ("LOD2", "C", 20), ("SECTOR", "C", 8)]


def text(value, size):
    """Trimmed text that fits the field in UTF-8 bytes."""
    s = str(value or "").strip()
    while len(s.encode("utf-8")) > size:
        s = s[:-1]
    return s


def vertex_count(g):
    if g.geom_type == "Polygon":
        return len(g.exterior.coords) + sum(len(r.coords) for r in g.interiors)
    if g.geom_type == "LineString":
        return len(g.coords)
    return sum(vertex_count(p) for p in g.geoms) if hasattr(g, "geoms") else 1


def split_big(g, limit, cell=250.0):
    """Terrain Builder's renderer refuses shapes with too many vertices ('Renderer - Too many vertices!'):
    cut such parts along a grid (recursively finer) until every piece is under the limit."""
    from shapely.geometry import box as _box
    parts = list(g.geoms) if hasattr(g, "geoms") else [g]
    out = []
    for p in parts:
        if p.is_empty:
            continue
        if vertex_count(p) <= limit or cell < 10:
            out.append(p)
            continue
        x0, y0, x1, y1 = p.bounds
        x = x0
        while x < x1:
            y = y0
            while y < y1:
                piece = p.intersection(_box(x, y, x + cell, y + cell))
                if not piece.is_empty:
                    out += split_big(piece, limit, cell / 2)
                y += cell
            x += cell
    return [q for q in out if q.geom_type in ("Polygon", "LineString", "Point")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("info_dir"); ap.add_argument("out")
    ap.add_argument("--tb-origin-x", type=float, default=200000.0)
    ap.add_argument("--tile", type=int, nargs=2, metavar=("COL", "ROW"),
                    help="only one layer tile (6144 m box: x0 = -192 + col*5760, z1 = 49344 - row*5760)")
    ap.add_argument("--max-vertices", type=int, default=2000, help="split shapes with more vertices")
    ap.add_argument("--prj", action="store_true", help="also write .prj files (Terrain Builder crashed on them)")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    dx, dy = -ORIGIN[0] + a.tb_origin_x, -ORIGIN[1]
    con = sqlite3.connect(os.path.join(a.info_dir, "info.sqlite"))
    groups = defaultdict(list)
    sql, args = "SELECT layer, kind, name, props, wkb, %s FROM features", ()
    has_sector = any(r[1] == "sector" for r in con.execute("PRAGMA table_info(features)"))
    sql = sql % ("sector" if has_sector else "''")
    if a.tile:
        x0 = -192.0 + a.tile[0] * 5760.0 + ORIGIN[0]
        y1 = 49344.0 - a.tile[1] * 5760.0 + ORIGIN[1]
        sql += " WHERE maxx >= ? AND minx <= ? AND maxy >= ? AND miny <= ?"
        args = (x0, x0 + 6144.0, y1 - 6144.0, y1)
    for layer, kind, name, props, blob, sector in con.execute(sql, args):
        groups[(layer, kind)].append((name, json.loads(props), wkb.loads(blob), sector))
    counts = {}
    for (layer, kind), items in sorted(groups.items()):
        shp_type = {"area": shapefile.POLYGON, "line": shapefile.POLYLINE, "point": shapefile.POINT}[kind]
        w = shapefile.Writer(os.path.join(a.out, f"info_{layer}"), shapeType=shp_type, encoding="utf-8")
        for f in FIELDS:
            w.field(*f)
        n = 0
        for name, p, g, sector in items:
            if vertex_count(g) > a.max_vertices:
                groups_out = [[q] for q in split_big(g, a.max_vertices)]   # one record per piece
            else:
                groups_out = [list(g.geoms) if hasattr(g, "geoms") else [g]]
            resolved = ("wall" if p.get("mount") == "wall" else "indoor" if p.get("indoor") else
                        "moved" if p.get("orig_xy") else "tree_pit" if p.get("tree_pit") else
                        "check_aerial" if p.get("check_aerial") else "")
            rec = [layer, text(name, 160), p.get("height_m") or 0, text(p.get("floors"), 8), text(p.get("art_dtsch"), 80),
                   text(p.get("traffic_sign"), 80), text(p.get("tunnel"), 20), int(p.get("level") or 0),
                   text(p.get("category"), 20), text(p.get("function") or p.get("bezgfk"), 80), resolved,
                   p.get("depth_m") or 0, text(p.get("roof"), 8), text(p.get("lod2_id"), 20), text(sector, 8)]
            for parts in groups_out:
                if kind == "point":
                    w.point(g.x + dx, g.y + dy)
                elif kind == "line":
                    lines = [[(x + dx, y + dy) for x, y in l.coords] for l in parts if l.geom_type == "LineString" and not l.is_empty]
                    if not lines:
                        continue
                    w.line(lines)
                else:
                    rings = []
                    for poly in parts:
                        if poly.geom_type != "Polygon" or poly.is_empty:
                            continue
                        ext = [(x + dx, y + dy) for x, y in poly.exterior.coords]
                        if not shapefile.signed_area(ext) < 0:      # shapefile outer rings are clockwise
                            ext.reverse()
                        rings.append(ext)
                        for r in poly.interiors:
                            hole = [(x + dx, y + dy) for x, y in r.coords]
                            if shapefile.signed_area(hole) < 0:
                                hole.reverse()
                            rings.append(hole)
                    if not rings:
                        continue
                    w.poly(rings)
                w.record(*rec)
                n += 1
        w.close()
        if a.prj:
            with open(os.path.join(a.out, f"info_{layer}.prj"), "w") as f:
                f.write('LOCAL_CS["Riffy Berlin Terrain Builder space (UTM33 - (368000, 5796000), x + 200000)"]')
        counts[layer] = n
    with open(os.path.join(a.out, "layers.json"), "w") as f:
        json.dump(counts, f, indent=1)
    print(json.dumps(counts, indent=1))


if __name__ == "__main__":
    main()
