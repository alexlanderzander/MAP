#!/usr/bin/env python3
"""Put scanned landmarks into an editable Berlin WRP in place of whatever stands on their footprint.

  place_landmarks.py WRP_IN WRP_OUT RUN_DIR [RUN_DIR ...] [--buffer 1.0] [--min-score 0.35]

RUN_DIR is a landmark_pipeline.py run (align.json, pipeline.json, ../../landmarks/<name>.json is not needed:
the footprint is read from parts.json). For each run with fit score >= --min-score:
  * every non-tree object whose origin lies inside the footprint (+ buffer) is removed (LoD2 shell, stand-in);
  * terrain grid points inside the footprint (+ 2 m) are flattened to the lowest ground there;
  * the model riffy\\berlinfull\\models\\landmarks\\<name>\\<name>.p3d is placed at the footprint centroid
    (model frame is already north-aligned, origin on the ground, autocenter=0).
"""

import argparse
import json
import math
import sys
from pathlib import Path

from shapely.geometry import Point, Polygon
from shapely.prepared import prep

sys.path.insert(0, str(Path(__file__).parent))
from fit import CELL, CELLS, ORIGIN, ground, is_tree, read_wrp, write_wrp  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("wrp_in"); ap.add_argument("wrp_out"); ap.add_argument("runs", nargs="+")
    ap.add_argument("--buffer", type=float, default=1.0); ap.add_argument("--min-score", type=float, default=0.35)
    a = ap.parse_args()
    prefix, heights, head, objects, tail = read_wrp(Path(a.wrp_in))
    next_id = max(v[12] for v, _ in objects) + 1
    report = []
    for run in map(Path, a.runs):
        name = run.name
        al = json.loads((run / "align.json").read_text())
        if al["score"] < a.min_score:
            report.append({"name": name, "skipped": f"score {al['score']}"})
            continue
        parts = json.loads((run / "parts.json").read_text())
        ox, oy = al["origin_utm"]
        gx, gz = ox - ORIGIN[0], oy - ORIGIN[1]
        rings = parts["footprint_rings"]
        # outer rings only (holes = courtyards); the rings are local to the footprint centroid
        polys = [Polygon([(x + gx, y + gz) for x, y in r]) for r in rings]
        outer = max(polys, key=lambda p: p.area)
        area = outer.buffer(a.buffer)
        pa = prep(area)
        kept, removed = [], []
        for v, m in objects:
            if not is_tree(m.lower()) and pa.contains(Point(v[9], v[11])):
                removed.append(m)
                continue
            kept.append((v, m))
        objects = kept
        flat = outer.buffer(2.0)
        x0, z0, x1, z1 = flat.bounds
        samples = [ground(heights, x, z) for x, z in flat.exterior.coords]
        floor = min(samples)
        pf = prep(flat)
        n = 0
        for iz in range(int(z0 // CELL), int(z1 // CELL) + 2):
            for ix in range(int(x0 // CELL), int(x1 // CELL) + 2):
                if 0 <= ix < CELLS and 0 <= iz < CELLS and pf.contains(Point(ix * CELL, iz * CELL)):
                    heights[iz, ix] = floor
                    n += 1
        model = f"riffy\\berlinfull\\models\\landmarks\\{name}\\{name}.p3d"
        objects.append(((1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, gx, floor, gz), model))
        objects[-1] = (objects[-1][0] + (next_id, 0, 0), model)
        next_id += 1
        report.append({"name": name, "game_xz": [round(gx, 1), round(gz, 1)], "ground": round(floor, 2),
                       "removed": removed, "flattened": n})
    write_wrp(Path(a.wrp_out), prefix, heights, head, objects, tail)
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
