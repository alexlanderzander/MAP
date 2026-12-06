#!/usr/bin/env python3
"""Read the Berlin information layer per sector (build_city_info.py output).

  sector_info.py INFO_SQLITE 021_023            what is in this square kilometre
  sector_info.py INFO_SQLITE --at 21877 23697   sector + building / land use / water at a game position
  sector_info.py INFO_SQLITE --csv OUT.csv      one row per sector (for a spreadsheet)
"""

import argparse
import csv
import json
import sqlite3

from shapely import wkb
from shapely.geometry import Point

ORIGIN = (368000.0, 5796000.0)


def show_sector(con, sid):
    row = con.execute("SELECT summary, resolved, open_conflicts, game_x0, game_z0, size FROM sectors WHERE sector=?",
                      (sid,)).fetchone()
    if not row:
        print(f"sector {sid}: no data")
        return
    s = json.loads(row[0])
    print(f"sector {sid}  game x {row[3]:.0f}..{row[3] + row[5]:.0f}  z {row[4]:.0f}..{row[4] + row[5]:.0f}  "
          f"district {s.get('district', '')}")
    print(f"  buildings {s.get('n_building_plot', 0)}  footprint {s.get('building_area_m2', 0):,.0f} m²  "
          f"built {s.get('built_share', 0) * 100:.0f} %  height median {s.get('height_median', '-')} m  "
          f"max {s.get('height_max', '-')} m  floors max {s.get('floors_max', '-')}")
    print(f"  trees {s.get('trees', 0)} (street {s.get('n_street_tree', 0)}, park {s.get('n_park_tree', 0)})  "
          f"green (park/forest) {s.get('green_share', 0) * 100:.0f} %")
    print(f"  water {s.get('water_area_m2', 0):,.0f} m²  {s.get('waters', '')}  max depth {s.get('water_depth_max', '-')} m")
    print(f"  carriageway {s.get('carriageway_area_m2', 0):,.0f} m²  sidewalk {s.get('sidewalk_area_m2', 0):,.0f} m²  "
          f"cycleway {s.get('cycleway_area_m2', 0):,.0f} m²")
    print("  all layers:", ", ".join(f"{k[2:]} {v}" for k, v in sorted(s.items()) if k.startswith("n_")))
    print(f"  conflicts resolved {row[1]}  open {row[2]}")


def at(con, gx, gz):
    size = float(con.execute("SELECT value FROM meta WHERE key='sector_size'").fetchone()[0])
    sid = f"{int(gx // size):03d}_{int(gz // size):03d}"
    show_sector(con, sid)
    x, y = gx + ORIGIN[0], gz + ORIGIN[1]
    p = Point(x, y)
    print(f"\nat game ({gx:.1f}, {gz:.1f}) = UTM ({x:.1f}, {y:.1f}):")
    for layer, name, props, g in con.execute(
            "SELECT layer, name, props, wkb FROM features WHERE sector=? AND minx<=? AND maxx>=? AND miny<=? AND maxy>=?",
            (sid, x, x, y, y)):
        if wkb.loads(g).buffer(0.01).contains(p):
            print(f"  {layer:18s} {name or ''}  {props}")


def to_csv(con, path):
    rows = [(sid, json.loads(s)) for sid, s in con.execute("SELECT sector, summary FROM sectors ORDER BY sector")]
    keys = sorted({k for _, s in rows for k in s})
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["sector"] + keys)
        for sid, s in rows:
            w.writerow([sid] + [s.get(k, "") for k in keys])
    print(f"{len(rows)} sectors -> {path}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("db"); ap.add_argument("sector", nargs="?")
    ap.add_argument("--at", nargs=2, type=float, metavar=("GAME_X", "GAME_Z"))
    ap.add_argument("--csv")
    a = ap.parse_args()
    con = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    if a.csv:
        to_csv(con, a.csv)
    elif a.at:
        at(con, *a.at)
    else:
        show_sector(con, a.sector)


if __name__ == "__main__":
    main()
