#!/usr/bin/env python3
"""Grow ivy on buildings automatically (DayZ's own dz\\plants_bliss\\building\\ivy_* climbing-plant assets).

  place_ivy.py WRP_IN WRP_OUT CATALOG.json IVY_BOUNDS.json [--rate 0.07] [--seed 7] [--max-height 11]

For a share of the stock buildings (--rate) one or two walls get overgrown: the wall comes from the placed
model's real box (catalog extents + pose, not the ALKIS outline), so the plants sit on the facade. Per wall a
random stretch (35-95 % of its length) is covered with columns of leafy panels stacked up to a random height
(capped by the building height), with dry hanging strands mixed in. Orientation follows the hand-placed ivy in
the map: panel x along the wall, panel y into the wall (leaves face out), panel z up; ~0.3 m in front of the
wall. Leafy panels: ivy_a..ivy_x; strands: ivy_dry_*.
"""

import argparse
import json
import math
import random
from pathlib import Path

import numpy as np

from fit import is_tree, read_wrp, write_wrp

IVY_DIR = "dz\\plants_bliss\\building\\"
SKIP_KINDS = ("farm_hopper", "polytunnel", "tent", "shed_open", "garage_row")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("wrp_in"); ap.add_argument("wrp_out"); ap.add_argument("catalog"); ap.add_argument("bounds")
    ap.add_argument("--rate", type=float, default=0.07)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--max-height", type=float, default=11.0)
    ap.add_argument("--per-building", type=int, default=999, help="max ivy objects per building")
    ap.add_argument("--sparse", action="store_true", help="gaps between columns (default: dense, closed cover)")
    a = ap.parse_args()
    rnd = random.Random(a.seed)
    prefix, heights, head, objects, tail = read_wrp(Path(a.wrp_in))
    catalog = {c["model"].lower(): c for c in json.loads(Path(a.catalog).read_text())}
    bounds = {k: v for k, v in json.loads(Path(a.bounds).read_text()).items() if isinstance(v, list)}
    leafy = [k for k in bounds if not k.startswith(("ivy_dry", "ivy_roof", "ivy_special"))]
    dry = [k for k in bounds if k.startswith("ivy_dry")]

    def box(k):
        lo, hi, _ = bounds[k]
        return lo, hi

    next_id = max(v[12] for v, _ in objects) + 1
    new = []
    buildings = 0
    for v, m in objects:
        ml = m.lower()
        c = catalog.get(ml)
        if c is None or is_tree(ml) or any(s in ml for s in SKIP_KINDS) or rnd.random() > a.rate:
            continue
        r = np.array(v[:9]).reshape(3, 3)          # rows: images of model x, y, z axes in world (x, y, z)
        ex, ez = r[0][[0, 2]], r[2][[0, 2]]       # model x / z axes on the ground plane
        hx, hz = (c["high"][0] - c["low"][0]) / 2, (c["high"][2] - c["low"][2]) / 2
        if hx * hz * 4 < 25:
            continue
        cx, cz = v[9], v[11]
        floor = v[10] - c.get("rest_y", 0.0)
        top = min(a.max_height, c["height"] - 0.8)
        if top < 2.5:
            continue
        # the four walls: (centre, along-wall unit vector, outward normal, length)
        walls = [((cx + s * hx * ex[0], cz + s * hx * ex[1]), ez, s * ex, 2 * hz) for s in (1, -1)] + \
                [((cx + s * hz * ez[0], cz + s * hz * ez[1]), ex, s * ez, 2 * hx) for s in (1, -1)]
        walls = [w for w in walls if w[3] >= 3.0]
        if not walls:
            continue
        buildings += 1
        budget = rnd.randint(max(3, a.per_building // 2), a.per_building)
        for (wx, wz), u, n, length in rnd.sample(walls, k=min(len(walls), rnd.choice((1, 1, 2)))):
            u = np.array(u) / np.linalg.norm(u)
            n = np.array(n) / np.linalg.norm(n)
            span = length * rnd.uniform(0.35, 0.95)
            start = rnd.uniform(-length / 2, length / 2 - span)
            height = rnd.uniform(3.0, top)
            t = start
            while t < start + span and budget > 0:
                k = rnd.choice(leafy)
                s = rnd.uniform(0.45, 0.85)
                lo, hi = box(k)
                width = (hi[0] - lo[0]) * s
                z = 0.2
                while z < height and budget > 0:
                    kk = k if z == 0.2 else rnd.choice(leafy)
                    lo, hi = box(kk)
                    s = rnd.uniform(0.45, 0.85)
                    # axes: y into the wall (-n), z up, x = y x z (right-handed like the hand-placed ivy)
                    ay = np.array([-n[0], 0.0, -n[1]])
                    az = np.array([0.0, 1.0, 0.0])
                    ax = np.cross(ay, az)
                    along = t + width / 2 - (lo[0] + hi[0]) / 2 * s
                    off = hi[1] * s + 0.05                      # wall-side face touches the wall
                    px = wx + u[0] * along + n[0] * off
                    pz = wz + u[1] * along + n[1] * off
                    py = floor + z - lo[2] * s
                    mat = tuple((ax * s).tolist() + (ay * s).tolist() + (az * s).tolist())
                    new.append((mat + (px, py, pz, next_id, 0, 0), IVY_DIR + kk + ".p3d"))
                    next_id += 1
                    budget -= 1
                    z += (hi[2] - lo[2]) * s * (1.05 if a.sparse else 0.8)
                if dry and budget > 0 and rnd.random() < 0.35:                 # a hanging dry strand next to the column
                    kd = rnd.choice(dry)
                    lo, hi = box(kd)
                    s = rnd.uniform(0.6, 1.0)
                    ax = np.array([u[0], 0.0, u[1]]); ay = np.array([0.0, 1.0, 0.0]); az = np.cross(ax, ay)
                    along = t + width
                    py = floor + max(0.3, height - (hi[1] - lo[1]) * s) - lo[1] * s
                    px = wx + u[0] * along + n[0] * 0.12
                    pz = wz + u[1] * along + n[1] * 0.12
                    mat = tuple((ax * s).tolist() + (ay * s).tolist() + (az * s).tolist())
                    new.append((mat + (px, py, pz, next_id, 0, 0), IVY_DIR + kd + ".p3d"))
                    next_id += 1
                    budget -= 1
                t += width * (rnd.uniform(1.1, 1.8) if a.sparse else 0.85)
    write_wrp(Path(a.wrp_out), prefix, heights, head, objects + new, tail)
    print(json.dumps({"buildings_with_ivy": buildings, "ivy_objects": len(new), "objects_total": len(objects) + len(new)}))


if __name__ == "__main__":
    main()
