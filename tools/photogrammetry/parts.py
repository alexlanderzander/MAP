#!/usr/bin/env python3
"""Collision parts for an aligned landmark: the footprint covered by oriented boxes, each as high as the scan.

  parts.py DENSE.ply LANDMARK.json ALIGN.json OUT.json [--cell 2.0] [--max-parts 64]

The footprint is rasterised on a grid turned to the building's main direction and covered greedily with
maximal rectangles; every rectangle becomes a convex box from below ground up to the 90th percentile of the
aligned scan points inside it (footprint default height where the scan has no points). The boxes are the
engine-neutral collision (glTF COL_n nodes) and the DayZ Geometry/View/Fire components.
"""

import argparse
import json
import math
from pathlib import Path

import numpy as np
from shapely import affinity
from shapely.geometry import Polygon, shape

from align import read_ply


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ply"); ap.add_argument("landmark"); ap.add_argument("align"); ap.add_argument("out")
    ap.add_argument("--cell", type=float, default=2.0); ap.add_argument("--max-parts", type=int, default=96)
    a = ap.parse_args()
    lm = json.loads(Path(a.landmark).read_text())
    al = json.loads(Path(a.align).read_text())
    m = np.array(al["matrix"])
    ox, oy = al["origin_utm"]
    fp = affinity.translate(shape(lm["footprint_utm"]), -ox, -oy)

    pts, _ = read_ply(a.ply)
    q = (np.c_[pts, np.ones(len(pts))] @ m.T)[:, :3]
    q = q[(q[:, 2] > 0.5) & (q[:, 2] < al["height_m"] * 1.6)]

    # main direction from the minimum rotated rectangle
    mrr = np.array(fp.minimum_rotated_rectangle.exterior.coords)
    e = mrr[1] - mrr[0]
    ang = math.atan2(e[1], e[0])
    ca, sa = math.cos(-ang), math.sin(-ang)
    local = affinity.rotate(fp, -ang, origin=(0, 0), use_radians=True)
    qx = ca * q[:, 0] - sa * q[:, 1]
    qy = sa * q[:, 0] + ca * q[:, 1]

    c = a.cell
    x0, y0, x1, y1 = local.bounds
    nx, ny = int(math.ceil((x1 - x0) / c)), int(math.ceil((y1 - y0) / c))
    from shapely.prepared import prep
    pl = prep(local)
    grid = np.zeros((ny, nx), bool)
    for j in range(ny):
        for i in range(nx):
            cellpoly = Polygon([(x0 + i * c, y0 + j * c), (x0 + (i + 1) * c, y0 + j * c),
                                (x0 + (i + 1) * c, y0 + (j + 1) * c), (x0 + i * c, y0 + (j + 1) * c)])
            if pl.intersects(cellpoly) and local.intersection(cellpoly).area > 0.5 * c * c:
                grid[j, i] = True

    # per-cell scan height (90th percentile), used to split boxes where the roof height jumps
    ci = ((qx - x0) / c).astype(int); cj = ((qy - y0) / c).astype(int)
    ok = (ci >= 0) & (ci < nx) & (cj >= 0) & (cj < ny)
    cell_h = np.full((ny, nx), np.nan)
    order = np.lexsort((qx[ok], cj[ok] * nx + ci[ok]))
    keys = (cj[ok] * nx + ci[ok])[order]
    hs = q[ok, 2][order]
    if len(keys):
        bounds_idx = np.r_[0, np.nonzero(np.diff(keys))[0] + 1, len(keys)]
        for s, t in zip(bounds_idx[:-1], bounds_idx[1:]):
            if t - s >= 3:
                k = keys[s]
                cell_h[k // nx, k % nx] = np.percentile(hs[s:t], 90)
    default_h = float(np.nanmedian(cell_h[grid])) if np.any(~np.isnan(cell_h[grid])) else al["height_m"] * 0.6
    cell_h = np.where(np.isnan(cell_h), default_h, cell_h)
    # 3x3 median against scan noise, then 8 m height classes
    pad = np.pad(cell_h, 1, mode="edge")
    smooth = np.median(np.stack([pad[dy:dy + ny, dx:dx + nx] for dy in range(3) for dx in range(3)]), 0)
    cell_h = smooth
    level = np.round(cell_h / 8.0)

    free = grid.copy()
    boxes = []
    min_cells = 8
    while free.any():
        if len(boxes) >= a.max_parts * 0.75 or (boxes and boxes[-1][0] < min_cells):
            level = np.zeros_like(level)          # cover the rest regardless of height class
        best = None
        for j, i in zip(*np.nonzero(free)):
            lv = level[j, i]
            w = 0
            while i + w < nx and free[j, i + w] and level[j, i + w] == lv:  # noqa: E501
                w += 1
            hgt, width = 0, w
            area_best = (0, 0, 0)
            while j + hgt < ny:
                row = free[j + hgt, i:i + width] & (level[j + hgt, i:i + width] == lv)
                run = np.argmin(row) if not row.all() else width
                if run == 0:
                    break
                width = run
                hgt += 1
                if width * hgt > area_best[0]:
                    area_best = (width * hgt, width, hgt)
            if best is None or area_best[0] > best[0]:
                best = (area_best[0], i, j, area_best[1], area_best[2])
        _, i, j, w, hgt = best
        free[j:j + hgt, i:i + w] = False
        top = float(np.percentile(cell_h[j:j + hgt, i:i + w], 90))
        boxes.append((w * hgt, i, j, w, hgt, top))
    boxes.sort(key=lambda b: -b[0])
    if len(boxes) > a.max_parts:
        print(f"warning: {len(boxes)} boxes, keeping the {a.max_parts} largest")
        boxes = boxes[:a.max_parts]

    parts = []
    cb, sb = math.cos(ang), math.sin(ang)
    for _, i, j, w, hgt, top in boxes:
        corners = []
        for u, v in ((i, j), (i + w, j), (i + w, j + hgt), (i, j + hgt)):
            lx, ly = x0 + u * c, y0 + v * c
            corners.append([cb * lx - sb * ly, sb * lx + cb * ly])
        parts.append({"base": corners, "z0": -2.0, "z1": round(max(top, 3.0), 2)})
    covered = sum(b[0] for b in boxes) * c * c
    geoms = getattr(fp, "geoms", [fp])
    rings = [[list(map(float, xy)) for xy in r.coords] for g in geoms for r in [g.exterior, *g.interiors]]
    Path(a.out).write_text(json.dumps({"parts": parts, "footprint_rings": rings, "height_m": al["height_m"], "heading_rad": ang, "covered_m2": covered,
                                       "footprint_m2": fp.area}, indent=1))
    print(f"{len(parts)} collision boxes, {covered:.0f} of {fp.area:.0f} m2, heights "
          f"{min(p['z1'] for p in parts):.1f}-{max(p['z1'] for p in parts):.1f} m")


if __name__ == "__main__":
    main()
