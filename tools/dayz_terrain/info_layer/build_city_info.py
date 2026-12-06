#!/usr/bin/env python3
"""Information layer for the whole of Berlin, sector by sector: every official feature stored as data
(exact outline/position, size, height, floors, roof, tree species and crown, water depth, land use ...)
before anything is placed in the game. All later layers read from it.

  build_city_info.py INVENTORY_DIR OUT_DIR [--sector 1000] [--workers 10] [--only SX_SZ ...]

Step 1 (split): every dataset is read once and each feature is filed under the 1 km sectors its box touches
                (OUT_DIR/raw.sqlite, reused on later runs).
Step 2 (build): each sector runs the same rules as the pilot (build_info_layer.py): building heights joined
                onto the outlines, land-use categories, structure split by level, conflicts resolved by rule.
Output OUT_DIR/info.sqlite (same tables as the pilot plus a sector column) and a `sectors` table that answers
"what is in this square kilometre": buildings, footprint, heights, floors, trees, lawn/park/forest, water and
its depth, roads.
Discrete things (buildings, trees, points) belong to the sector holding their inner point and stay whole;
continuous areas and lines (water, streets, sidewalks, land use, depth areas) are cut at the sector border.
Sector id SXXX_ZZZ = game km (game = UTM - (368000, 5796000)).
"""

import argparse
import glob
import json
import os
import sqlite3
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed

from shapely import wkb
from shapely.geometry import box, shape
from shapely.strtree import STRtree

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_info_layer as bil  # noqa: E402

ORIGIN = bil.ORIGIN
EXTRA = {   # datasets the pilot did not use yet
    "water_depth_areas": ("water_depth_area", "area"),
    "water_depth_lines": ("water_depth_line", "line"),
    "water_bank_structure": ("water_bank", "line"),
    "building_age": ("building_age_block", "area"),
    "districts": ("district", "area"),
}
DATASETS = {**bil.OFFICIAL, **EXTRA, bil.HEIGHTS: ("heights", "area")}
CONTINUOUS = {"water", "carriageway", "sidewalk", "cycleway", "tram_track_bed", "land_use", "road_centerline", "curb",
              "structure_edge", "road_structure", "water_depth_area", "water_depth_line", "water_bank",
              "building_age_block", "district"} | {layer for _, layer in bil.OSM_LINES}
AGE = ["x_bis_1900", "x1901_1910", "x1911_1920", "x1921_1930", "x1931_1940", "x1941_1950", "x1951_1960",
       "x1961_1970", "x1971_1980", "x1981_1990", "x1991_2000", "x2001_2010", "x2011_2020", "x_ab_2021"]


def num(v):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- step 1
def split(inv, raw_path, size):
    if os.path.exists(raw_path):
        return
    tmp = raw_path + ".part"
    if os.path.exists(tmp):
        os.remove(tmp)
    con = sqlite3.connect(tmp)
    con.execute("PRAGMA journal_mode=OFF"); con.execute("PRAGMA synchronous=OFF")
    con.execute("CREATE TABLE raw (folder TEXT, sx INT, sz INT, fid TEXT, data TEXT)")
    for folder in DATASETS:
        t0, n = time.time(), 0
        for path in sorted(glob.glob(os.path.join(inv, folder, "*", "*.json"))):
            with open(path, encoding="utf-8") as f:
                feats = json.load(f).get("features", ())
            rows = []
            for k, feat in enumerate(feats):
                if not feat.get("geometry"):
                    continue
                b = feat.get("bbox") or shape(feat["geometry"]).bounds
                fid = str(feat.get("id") if feat.get("id") is not None else f"{os.path.basename(path)}:{k}")
                data = json.dumps(feat, ensure_ascii=False, separators=(",", ":"))
                for sx in range(int((b[0] - ORIGIN[0]) // size), int((b[2] - ORIGIN[0]) // size) + 1):
                    for sz in range(int((b[1] - ORIGIN[1]) // size), int((b[3] - ORIGIN[1]) // size) + 1):
                        rows.append((folder, sx, sz, fid, data))
                n += 1
            con.executemany("INSERT INTO raw VALUES (?,?,?,?,?)", rows)
        con.commit()
        print(f"split {folder:22s} {n:8d} features  {time.time() - t0:6.0f} s", flush=True)
    con.execute("CREATE INDEX raw_sector ON raw(sx, sz)")
    con.commit(); con.close()
    os.replace(tmp, raw_path)


# ---------------------------------------------------------------- step 2
def load_sector(raw_path, sx, sz, size, margin=60.0):
    """Features of the sector and a margin around it (neighbours matter for the conflict rules)."""
    con = sqlite3.connect(f"file:{raw_path}?mode=ro", uri=True)
    rows = con.execute("SELECT DISTINCT folder, fid, data FROM raw WHERE sx BETWEEN ? AND ? AND sz BETWEEN ? AND ?",
                       (sx - 1, sx + 1, sz - 1, sz + 1)).fetchall()
    con.close()
    x0, z0 = ORIGIN[0] + sx * size, ORIGIN[1] + sz * size
    wide = box(x0 - margin, z0 - margin, x0 + size + margin, z0 + size + margin)
    out, seen = {}, set()
    for folder, fid, data in rows:
        if (folder, fid) in seen:
            continue
        seen.add((folder, fid))
        feat = json.loads(data)
        g = shape(feat["geometry"])
        if not g.is_valid:
            g = g.buffer(0)
        if g.is_empty or not g.intersects(wide):
            continue
        out.setdefault(folder, []).append((fid, g, feat.get("properties") or {}))
    return out, box(x0, z0, x0 + size, z0 + size), wide


def build_sector(raw_path, sx, sz, size):
    data, cell, wide = load_sector(raw_path, sx, sz, size)
    feats = []
    for folder, (layer, kind) in DATASETS.items():
        if folder == bil.HEIGHTS:
            continue
        for sid, g, props in data.get(folder, ()):
            lay, extra = layer, {}
            if folder == "bridge_areas":
                lay, level = bil.structure_layer(props)
                extra = {"level": level, "type": props.get("bezbwf") or props.get("bezart"), "nam": props.get("nam") or None}
            if folder in EXTRA:
                p = {}
                if lay in ("water_depth_area", "water_depth_line"):
                    p["depth_m"] = num(props.get("tiefe"))
                elif lay == "water_bank":
                    p = {k: props.get(k) for k in ("gewaess", "ufer", "umfeld", "fwz") if props.get(k) not in (None, "None", "")}
                elif lay == "building_age_block":
                    counts = {k: int(num(props.get(k)) or 0) for k in AGE if props.get(k) not in (None, "None", "")}
                    if counts:
                        p["age_main"] = max(counts, key=counts.get).replace("x_", "").replace("x", "")
                        p["age_counts"] = counts
                elif lay == "district":
                    p["name"] = props.get("namgem")
            else:
                p = bil.clean_props(lay, props)
            p.update({k: v for k, v in extra.items() if v not in (None, "")})
            if lay == "water" and props.get("gewname"):
                p["name"] = props.get("gewname")
                p["water_type"] = props.get("gewart")
            feats.append([lay, kind, "berlin:" + folder, sid, g, p])

    # OpenStreetMap street furniture and lines (add_osm_city.py); lines are cut at the sector border later
    for sid, g, props in data.get("osm", ()):
        p = dict(props)
        lay, kind = p.pop("_layer"), p.pop("_kind")
        feats.append([lay, kind, "osm", sid, g, p])

    heights = data.get(bil.HEIGHTS, [])
    if heights:
        tree = STRtree([g for _, g, _ in heights])
        for f in feats:
            if f[0] != "building_plot":
                continue
            best, best_a = None, 0.0
            for j in tree.query(f[4]):
                ov = f[4].intersection(heights[j][1]).area
                if ov > best_a:
                    best, best_a = heights[j][2], ov
            if best and best_a >= 0.5 * f[4].area:
                f[5].update(height_m=num(best.get("hoehe")), floors=best.get("geschosse"), roof=best.get("dachart"),
                            function=best.get("funktion_txt"), street=best.get("strasse"), number=best.get("hnr"),
                            lod2_id=best.get("gml_id"))

    for f in feats:
        if f[0] == "land_use":
            t = (f[5].get("egrz_name") or "").lower()
            f[5]["category"] = ("forest" if "forest" in t or "wood" in t else
                                "park" if "park" in t or "green" in t or "cemetery" in t or "allotment" in t else
                                "water" if "water" in t else
                                "traffic" if "traffic" in t or "road" in t or "railway" in t else "built")
        f[5]["level"] = bil.level_of(f[0], f[5])
    feats = bil.dedupe_buildings(feats)

    found = bil.find_conflicts(feats)
    resolutions = []
    for _ in range(4):
        if not found:
            break
        resolutions += bil.resolve(feats, found)
        found = bil.find_conflicts(feats)

    # keep what belongs to this sector
    out, open_conf = [], Counter(c[2] for c in found)
    for layer, kind, src, sid, g, props in feats:
        if g.is_empty:
            continue
        if layer in CONTINUOUS:
            g = g.intersection(cell)
            if g.is_empty or (g.area == 0 and g.length == 0):
                continue
        elif not cell.contains(g.representative_point()):
            continue
        out.append((layer, kind, src, sid, g, props))
    return sx, sz, out, dict(Counter(r[2] for r in resolutions)), dict(open_conf)


def sector_summary(feats, size):
    s = Counter()
    heights, depths, floors = [], [], []
    names = set()
    for layer, kind, src, sid, g, p in feats:
        s["n_" + layer] += 1
        if layer == "building_plot" and p.get("level", 0) == 0:
            s["building_area_m2"] += g.area
            if p.get("height_m"):
                heights.append(p["height_m"])
            if num(p.get("floors")):
                floors.append(num(p.get("floors")))
        elif layer == "land_use":
            s[f"{p.get('category')}_area_m2"] += g.area
        elif layer == "water":
            s["water_area_m2"] += g.area
            if p.get("name"):
                names.add(p["name"])
        elif layer in ("carriageway", "sidewalk", "cycleway"):
            s[f"{layer}_area_m2"] += g.area
        elif layer in ("water_depth_area", "water_depth_line") and p.get("depth_m") is not None:
            depths.append(p["depth_m"])
        elif layer == "district" and p.get("name"):
            s["district:" + p["name"]] += 1
    res = {k: (round(v, 1) if isinstance(v, float) else v) for k, v in s.items() if not k.startswith("district:")}
    res["district"] = ", ".join(sorted(k.split(":", 1)[1] for k in s if k.startswith("district:")))
    res["trees"] = s["n_street_tree"] + s["n_park_tree"]
    res["green_share"] = round((s["park_area_m2"] + s["forest_area_m2"]) / (size * size), 3)
    res["built_share"] = round(s["building_area_m2"] / (size * size), 3)
    if heights:
        heights.sort()
        res.update(height_max=round(heights[-1], 1), height_median=round(heights[len(heights) // 2], 1))
    if floors:
        res["floors_max"] = max(floors)
    if depths:
        res["water_depth_max"] = max(depths)
    if names:
        res["waters"] = ", ".join(sorted(names))
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("inventory"); ap.add_argument("out")
    ap.add_argument("--sector", type=float, default=1000.0)
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--only", nargs="*", help="sector ids like 021_023 (test run)")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    raw_path = os.path.join(a.out, "raw.sqlite")
    split(a.inventory, raw_path, a.sector)

    con = sqlite3.connect(f"file:{raw_path}?mode=ro", uri=True)
    sectors = con.execute("SELECT DISTINCT sx, sz FROM raw WHERE folder IN ('buildings','water','urban_structure_2024',"
                          "'roads','street_trees','park_trees') ORDER BY sx, sz").fetchall()
    con.close()
    if a.only:
        want = {tuple(int(v) for v in s.split("_")) for s in a.only}
        sectors = [s for s in sectors if s in want]
    print(f"sectors with data: {len(sectors)}", flush=True)

    db_path = os.path.join(a.out, "info.sqlite")
    if os.path.exists(db_path):
        os.remove(db_path)
    db = sqlite3.connect(db_path)
    db.executescript("""
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE features (id INTEGER PRIMARY KEY, sector TEXT, layer TEXT, kind TEXT, source TEXT, source_id TEXT,
            name TEXT, props TEXT, minx REAL, miny REAL, maxx REAL, maxy REAL, area_m2 REAL, length_m REAL, wkb BLOB);
        CREATE TABLE sectors (sector TEXT PRIMARY KEY, sx INT, sz INT, game_x0 REAL, game_z0 REAL, size REAL,
            summary TEXT, resolved TEXT, open_conflicts TEXT);
        CREATE TABLE conflicts (id INTEGER PRIMARY KEY, feature_a INTEGER, feature_b INTEGER, note TEXT, overlap_m2 REAL);
        CREATE TABLE resolutions (id INTEGER PRIMARY KEY, feature INTEGER, other INTEGER, rule TEXT, detail TEXT);
    """)
    db.executemany("INSERT INTO meta VALUES (?, ?)", [("crs", "EPSG:25833"), ("game_origin", json.dumps(ORIGIN)),
                                                     ("sector_size", str(a.sector)),
                                                     ("sector_id", "SXXX_ZZZ = floor(game x / size), floor(game z / size)")])
    totals, fid, t0 = Counter(), 0, time.time()
    with ProcessPoolExecutor(a.workers) as pool:
        jobs = [pool.submit(build_sector, raw_path, sx, sz, a.sector) for sx, sz in sectors]
        for k, job in enumerate(as_completed(jobs), 1):
            sx, sz, feats, resolved, open_conf = job.result()
            sid = f"{sx:03d}_{sz:03d}"
            rows = []
            for layer, kind, src, srcid, g, props in feats:
                name = props.get("name") or props.get("strassenname") or props.get("nam") or props.get("art_dtsch")
                rows.append((fid, sid, layer, kind, src, srcid, name, json.dumps(props, ensure_ascii=False), *g.bounds,
                             round(g.area, 2), round(g.length, 2), wkb.dumps(g)))
                fid += 1
                totals[layer] += 1
            db.executemany("INSERT INTO features VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            db.execute("INSERT INTO sectors VALUES (?,?,?,?,?,?,?,?,?)",
                       (sid, sx, sz, sx * a.sector, sz * a.sector, a.sector,
                        json.dumps(sector_summary(feats, a.sector), ensure_ascii=False),
                        json.dumps(resolved), json.dumps(open_conf)))
            db.commit()
            if k % 25 == 0 or k == len(jobs):
                el = time.time() - t0
                print(f"{k}/{len(jobs)} sectors  {fid} features  {el / 60:.1f} min  (~{el / k * (len(jobs) - k) / 60:.0f} min left)",
                      flush=True)
    db.executescript("""
        CREATE INDEX features_sector ON features(sector);
        CREATE INDEX features_layer ON features(layer);
        CREATE INDEX features_box ON features(minx, miny);
    """)
    db.commit(); db.close()
    summary = {"sectors": len(sectors), "features": fid, "layers": dict(sorted(totals.items()))}
    with open(os.path.join(a.out, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1, ensure_ascii=False)
    print(json.dumps(summary, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
