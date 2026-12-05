#!/usr/bin/env python3
"""Place a landmark model in an editable Berlin WRP at a UTM position.

Removes buildings whose origin lies within --clear metres, flattens terrain grid points within --flatten
metres to the lowest ground there, and places the model (origin at its base) with identity rotation.

Usage: add_landmark.py WRP_IN WRP_OUT MODEL_PATH EASTING NORTHING [--clear 30] [--flatten 20] [--sink 0.3]
"""

import argparse
import math
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).parent))
from fit import CELL, CELLS, ORIGIN, ground, is_tree, read_wrp, write_wrp  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("wrp_in"); ap.add_argument("wrp_out"); ap.add_argument("model")
    ap.add_argument("easting", type=float); ap.add_argument("northing", type=float)
    ap.add_argument("--clear", type=float, default=30); ap.add_argument("--flatten", type=float, default=20)
    ap.add_argument("--sink", type=float, default=0.3)
    a = ap.parse_args()
    prefix, heights, head, objects, tail = read_wrp(Path(a.wrp_in))
    x, z = a.easting - ORIGIN[0], a.northing - ORIGIN[1]
    kept, removed = [], []
    for v, m in objects:
        if not is_tree(m.lower()) and math.hypot(v[9] - x, v[11] - z) < a.clear:
            removed.append(m)
            continue
        kept.append((v, m))
    samples = [ground(heights, x + a.flatten * math.cos(t), z + a.flatten * math.sin(t)) for t in [i * math.pi / 8 for i in range(16)]]
    floor = min(samples + [ground(heights, x, z)])
    r = int(a.flatten // CELL) + 1
    flattened = 0
    for iz in range(int(z // CELL) - r, int(z // CELL) + r + 2):
        for ix in range(int(x // CELL) - r, int(x // CELL) + r + 2):
            if 0 <= ix < CELLS and 0 <= iz < CELLS and math.hypot(ix * CELL - x, iz * CELL - z) <= a.flatten:
                heights[iz, ix] = floor
                flattened += 1
    next_id = max(v[12] for v, _ in objects) + 1
    pose = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, x, floor - a.sink, z)
    kept.append((pose + (next_id, 0, 0), a.model))
    write_wrp(Path(a.wrp_out), prefix, heights, head, kept, tail)
    print(f"placed {a.model} at game {x:.1f} {floor - a.sink:.2f} {z:.1f}; removed {removed}; flattened {flattened} grid points")


if __name__ == "__main__":
    main()
