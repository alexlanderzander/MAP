#!/usr/bin/env python3
"""Write the city information layer (build_city_info.py output) as one GeoPackage for QGIS:
one layer per data type with all attributes as columns, a spatial index per layer, plus a `sectors` layer
(1 km squares with their summary). QGIS draws only what is in view, so all layers of the whole city
can be shown at once - unlike Terrain Builder (32-bit).

  export_gpkg.py INFO_SQLITE OUT_GPKG

Coordinates stay in EPSG:25833 (ETRS89 / UTM 33N) so official aerial photos and maps line up;
game coordinates = UTM - (368000, 5796000), sector id = game km.
Written with plain sqlite3 (GeoPackage 1.3 tables, GPKG geometry blobs, rtree index), no GDAL needed.
"""

import argparse
import json
import os
import sqlite3
import struct
import time

from pyproj import CRS
from shapely import wkb
from shapely.geometry import MultiLineString, MultiPolygon, box

SRS = 25833
KIND_TYPE = {"area": "MULTIPOLYGON", "line": "MULTILINESTRING", "point": "POINT"}
SKIP_PROPS = {"age_counts"}          # nested detail, kept in the source database
FIXED = ("sector", "name", "source", "source_id")


def gpkg_blob(g):
    """GeoPackage geometry blob: 'GP', version 0, flags (little endian, xy envelope), srs id, envelope, WKB."""
    if g.geom_type == "Point":
        return struct.pack("<2sBBi", b"GP", 0, 0x01, SRS) + wkb.dumps(g)
    x0, y0, x1, y1 = g.bounds
    return struct.pack("<2sBBi4d", b"GP", 0, 0x03, SRS, x0, x1, y0, y1) + wkb.dumps(g)


def as_kind(g, kind):
    """Force one geometry type per layer (intersections can return collections)."""
    if kind == "point":
        return g if g.geom_type == "Point" else None
    parts = list(g.geoms) if hasattr(g, "geoms") else [g]
    if kind == "area":
        polys = []
        for p in parts:
            if p.geom_type == "Polygon":
                polys.append(p)
            elif p.geom_type == "MultiPolygon":
                polys += list(p.geoms)
        return MultiPolygon(polys) if polys else None
    lines = []
    for p in parts:
        if p.geom_type == "LineString":
            lines.append(p)
        elif p.geom_type == "MultiLineString":
            lines += list(p.geoms)
    return MultiLineString(lines) if lines else None


def column_types(rows):
    """Attribute name -> REAL if every value is a number, else TEXT."""
    types = {}
    for _, _, _, _, props, _ in rows:
        for k, v in props.items():
            if k in SKIP_PROPS or v is None:
                continue
            num = isinstance(v, (int, float)) and not isinstance(v, bool)
            if k not in types:
                types[k] = "REAL" if num else "TEXT"
            elif types[k] == "REAL" and not num:
                types[k] = "TEXT"
    return types


def safe(name):
    return "".join(c if c.isalnum() or c == "_" else "_" for c in name).lower()


def init(out):
    con = sqlite3.connect(out)
    con.execute("PRAGMA application_id = 1196444487")   # 'GPKG'
    con.execute("PRAGMA user_version = 10300")
    con.execute("PRAGMA journal_mode = OFF"); con.execute("PRAGMA synchronous = OFF")
    con.executescript("""
        CREATE TABLE gpkg_spatial_ref_sys (srs_name TEXT NOT NULL, srs_id INTEGER PRIMARY KEY, organization TEXT NOT NULL,
            organization_coordsys_id INTEGER NOT NULL, definition TEXT NOT NULL, description TEXT);
        CREATE TABLE gpkg_contents (table_name TEXT NOT NULL PRIMARY KEY, data_type TEXT NOT NULL, identifier TEXT UNIQUE,
            description TEXT DEFAULT '', last_change DATETIME NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            min_x DOUBLE, min_y DOUBLE, max_x DOUBLE, max_y DOUBLE, srs_id INTEGER);
        CREATE TABLE gpkg_geometry_columns (table_name TEXT NOT NULL, column_name TEXT NOT NULL, geometry_type_name TEXT NOT NULL,
            srs_id INTEGER NOT NULL, z TINYINT NOT NULL, m TINYINT NOT NULL, PRIMARY KEY (table_name, column_name));
        CREATE TABLE gpkg_extensions (table_name TEXT, column_name TEXT, extension_name TEXT NOT NULL, definition TEXT NOT NULL,
            scope TEXT NOT NULL, UNIQUE (table_name, column_name, extension_name));
    """)
    con.executemany("INSERT INTO gpkg_spatial_ref_sys VALUES (?,?,?,?,?,?)", [
        ("Undefined cartesian SRS", -1, "NONE", -1, "undefined", ""),
        ("Undefined geographic SRS", 0, "NONE", 0, "undefined", ""),
        ("ETRS89 / UTM zone 33N", SRS, "EPSG", SRS, CRS.from_epsg(SRS).to_wkt("WKT1_GDAL"), "Berlin official data")])
    return con


def write_layer(con, table, kind, rows, extra_cols=None, description=""):
    types = extra_cols or column_types(rows)
    cols = {safe(k): (k, t) for k, t in types.items() if safe(k) not in FIXED + ("fid", "geom")}
    gtype = KIND_TYPE[kind]
    con.execute(f'CREATE TABLE "{table}" (fid INTEGER PRIMARY KEY AUTOINCREMENT, geom {gtype}, sector TEXT, name TEXT, '
                f'source TEXT, source_id TEXT' + "".join(f', "{c}" {t}' for c, (_, t) in cols.items()) + ")")
    con.execute(f'CREATE VIRTUAL TABLE "rtree_{table}_geom" USING rtree(id, minx, maxx, miny, maxy)')
    ins = (f'INSERT INTO "{table}" (fid, geom, sector, name, source, source_id' + "".join(f', "{c}"' for c in cols) +
           ") VALUES (" + ",".join("?" * (6 + len(cols))) + ")")
    data, idx, ext = [], [], [float("inf"), float("inf"), float("-inf"), float("-inf")]
    n = 0
    for sector, name, source, source_id, props, g in rows:
        g = as_kind(g, kind)
        if g is None or g.is_empty:
            continue
        n += 1
        vals = []
        for c, (k, t) in cols.items():
            v = props.get(k)
            if isinstance(v, (dict, list)):
                v = json.dumps(v, ensure_ascii=False)
            elif t == "TEXT" and v is not None:
                v = str(v)
            vals.append(v)
        data.append((n, gpkg_blob(g), sector, name, source, source_id, *vals))
        x0, y0, x1, y1 = g.bounds
        idx.append((n, x0, x1, y0, y1))
        ext = [min(ext[0], x0), min(ext[1], y0), max(ext[2], x1), max(ext[3], y1)]
        if len(data) >= 20000:
            con.executemany(ins, data); con.executemany(f'INSERT INTO "rtree_{table}_geom" VALUES (?,?,?,?,?)', idx)
            data, idx = [], []
    if data:
        con.executemany(ins, data); con.executemany(f'INSERT INTO "rtree_{table}_geom" VALUES (?,?,?,?,?)', idx)
    con.execute("INSERT INTO gpkg_contents (table_name, data_type, identifier, description, min_x, min_y, max_x, max_y, srs_id)"
                " VALUES (?,?,?,?,?,?,?,?,?)", (table, "features", table, description, *ext, SRS))
    con.execute("INSERT INTO gpkg_geometry_columns VALUES (?,?,?,?,0,0)", (table, "geom", gtype, SRS))
    con.execute("INSERT INTO gpkg_extensions VALUES (?,?,?,?,?)",
                (table, "geom", "gpkg_rtree_index", "http://www.geopackage.org/spec120/#extension_rtree", "write-only"))
    con.commit()
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("info"); ap.add_argument("out")
    a = ap.parse_args()
    if os.path.exists(a.out):
        os.remove(a.out)
    src = sqlite3.connect(f"file:{a.info}?mode=ro", uri=True)
    con = init(a.out)
    layers = src.execute("SELECT layer, kind, COUNT(*) FROM features GROUP BY layer, kind ORDER BY layer").fetchall()
    t0, total = time.time(), 0
    for layer, kind, count in layers:
        rows = [(s, nm, so, sid, json.loads(p), wkb.loads(b)) for s, nm, so, sid, p, b in src.execute(
            "SELECT sector, name, source, source_id, props, wkb FROM features WHERE layer=? AND kind=?", (layer, kind))]
        n = write_layer(con, layer, kind, rows)
        total += n
        print(f"{layer:22s} {n:8d}  ({time.time() - t0:5.0f} s)", flush=True)

    # sectors: 1 km squares with their summary
    origin = json.loads(src.execute("SELECT value FROM meta WHERE key='game_origin'").fetchone()[0])
    srows, keys = [], {}
    for sid, x0, z0, size, summ in src.execute("SELECT sector, game_x0, game_z0, size, summary FROM sectors"):
        s = json.loads(summ)
        for k, v in s.items():
            keys[k] = "REAL" if isinstance(v, (int, float)) and keys.get(k, "REAL") == "REAL" else "TEXT"
        g = box(origin[0] + x0, origin[1] + z0, origin[0] + x0 + size, origin[1] + z0 + size)
        s.update(game_x0=x0, game_z0=z0)
        srows.append((sid, sid, "summary", sid, s, g))
    keys.update(game_x0="REAL", game_z0="REAL")
    n = write_layer(con, "sectors", "area", srows, extra_cols=keys, description="1 km sectors with summary")
    print(f"{'sectors':22s} {n:8d}", flush=True)
    con.close()
    print(f"done: {total} features in {len(layers)} layers + {n} sectors -> {a.out}")


if __name__ == "__main__":
    main()
