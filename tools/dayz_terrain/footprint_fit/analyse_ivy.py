#!/usr/bin/env python3
"""Learn how the existing ivy objects sit against buildings (offset from the wall, yaw vs wall normal, spacing).

  analyse_ivy.py WRP FOOTPRINTS.sqlite
"""

import math
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from shapely import wkb
from shapely.geometry import Point

from fit import ORIGIN, read_wrp

wrp, db = sys.argv[1], sys.argv[2]
_, heights, _, objects, _ = read_wrp(Path(wrp))
ivy = [(v, m) for v, m in objects if "\\plants_bliss\\building\\" in m.lower()]
print("ivy objects", len(ivy), Counter(Path(m.replace("\\", "/")).stem for _, m in ivy).most_common())
con = sqlite3.connect(db)
rng = np.random.default_rng(0)
sample = [ivy[i] for i in rng.choice(len(ivy), min(800, len(ivy)), replace=False)]
offs, rel, scales, tilt = [], [], [], []
per_model = defaultdict(list)
for v, m in sample:
    x, z = v[9], v[11]
    rows = con.execute("select f.wkb from tile_bounds b join footprints f on f.id=b.id where b.west<? and b.east>? "
                       "and b.south<? and b.north>? and f.wkb is not null", (x + 15, x - 15, z + 15, z - 15)).fetchall()
    p = Point(x + ORIGIN[0], z + ORIGIN[1])
    best = None
    for (w,) in rows:
        g = wkb.loads(w)
        for poly in getattr(g, "geoms", [g]):
            for ring in [poly.exterior, *poly.interiors]:
                c = np.array(ring.coords)
                for a, b in zip(c[:-1], c[1:]):
                    d = b - a
                    L = np.hypot(*d)
                    if L < 0.5:
                        continue
                    t = np.clip(((p.x - a[0]) * d[0] + (p.y - a[1]) * d[1]) / L ** 2, 0, 1)
                    q = a + t * d
                    dist = math.hypot(p.x - q[0], p.y - q[1])
                    if best is None or dist < best[0]:
                        inside = poly.contains(p)
                        best = (dist, math.degrees(math.atan2(d[0], d[1])), inside)
    if best is None:
        continue
    dist, edge_heading, inside = best
    yaw = math.degrees(math.atan2(v[6], v[0])) % 360
    sc = math.sqrt(v[0] ** 2 + v[3] ** 2 + v[6] ** 2)
    offs.append(dist * (-1 if inside else 1))
    rel.append(round(((yaw - edge_heading) % 180) / 15) * 15)
    scales.append(sc)
    gx, gz = int(x // 12), int(z // 12)
    per_model[Path(m.replace("\\", "/")).stem].append(v[10] - heights[gz, gx])
print("signed distance to nearest wall (m, + outside):", np.percentile(offs, [5, 25, 50, 75, 95]).round(2))
print("yaw minus wall heading, mod 180 (15 deg bins):", Counter(rel).most_common(6))
print("scale:", np.percentile(scales, [5, 50, 95]).round(2))
for k, hs in per_model.items():
    print(f"height above terrain {k}:", np.percentile(hs, [5, 50, 95]).round(2), len(hs))
# spacing between ivy objects on the same building
xy = np.array([[v[9], v[11]] for v, _ in ivy])
sxy = np.array([[v[9], v[11]] for v, _ in sample])
nn = [np.partition(np.hypot(*(xy - q).T), 1)[1] for q in sxy]
print("nearest ivy neighbour (m):", np.percentile(nn, [5, 25, 50, 75, 95]).round(2))
