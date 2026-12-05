#!/usr/bin/env python3
"""Write landmarks/<name>.json (ALKIS footprint nearest to a WGS84 point) for the landmark pipeline.

  make_landmarks.py FOOTPRINTS.sqlite POINTS.json OUT_DIR      POINTS.json: {"name": [lon, lat], ...}
"""
import sqlite3, json
from shapely import wkb
from shapely.geometry import Point
from pyproj import Transformer
t = Transformer.from_crs(4326, 25833, always_xy=True)
import sys
L = json.load(open(sys.argv[2]))
db = sqlite3.connect(sys.argv[1])
O = (368000.0, 5796000.0)
for n, (lo, la) in L.items():
    e, nn = t.transform(lo, la); gx, gz = e - O[0], nn - O[1]
    rows = db.execute("select f.feature_id, f.wkb from tile_bounds b join footprints f on f.id=b.id where b.west<? and b.east>? and b.south<? and b.north>? and f.wkb is not null", (gx+60, gx-60, gz+60, gz-60)).fetchall()
    best = None
    for fid, w in rows:
        g = wkb.loads(w); d = g.distance(Point(e, nn))
        if best is None or (d, -g.area) < (best[0], -best[2].area): best = (d, fid, g)
    d, fid, g = best
    print(n, fid, f"dist {d:.1f} area {g.area:.0f}", g.geom_type)
    json.dump({"name": n, "feature_id": fid, "utm": [e, nn], "footprint_utm": g.__geo_interface__}, open(f"{sys.argv[3]}/{n}.json", "w"))
