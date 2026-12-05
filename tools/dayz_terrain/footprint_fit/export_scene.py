#!/usr/bin/env python3
"""Export terrain heights and building boxes of a WRP area to JSON for a Blender check render.

Usage: export_scene.py WRP CATALOG.json OUT.json W S E N   (UTM metres)
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from fit import CELL, ORIGIN, read_wrp  # noqa: E402


def main():
    wrp, cat, out = sys.argv[1:4]
    W, S, E, N = map(float, sys.argv[4:8])
    x0, z0, x1, z1 = W - ORIGIN[0], S - ORIGIN[1], E - ORIGIN[0], N - ORIGIN[1]
    catalog = {m["model"].lower(): m for m in json.loads(Path(cat).read_text())}
    _, heights, _, objects, _ = read_wrp(Path(wrp))
    i0, i1, j0, j1 = int(x0 // CELL), int(x1 // CELL) + 1, int(z0 // CELL), int(z1 // CELL) + 1
    grid = [[float(heights[j, i]) for i in range(i0, i1 + 1)] for j in range(j0, j1 + 1)]
    boxes, trees = [], []
    for v, model in objects:
        x, y, z = v[9], v[10], v[11]
        if not (x0 <= x < x1 and z0 <= z < z1):
            continue
        m = catalog.get(model.lower())
        if m:
            boxes.append({"x": x - x0, "z": z - z0, "y": y, "rot": v[:9], "low": m["low"], "high": m["high"],
                          "kind": "block" if "houseblock" in m["model"] else "house" if "\\houses\\" in m["model"] else "office" if "office" in m["model"] else "other"})
        elif "\\plants\\tree" in model.lower():
            trees.append([x - x0, y, z - z0])
    Path(out).write_text(json.dumps({"origin_cell": [i0, j0], "cell": CELL, "offset": [i0 * CELL - x0, j0 * CELL - z0],
                                     "grid": grid, "boxes": boxes, "trees": trees, "size": [x1 - x0, z1 - z0]}))
    print(len(boxes), "boxes", len(trees), "trees")


if __name__ == "__main__":
    main()
