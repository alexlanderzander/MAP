#!/usr/bin/env python3
"""Copy recognisable Berlin landmark objects (Codriver CC BY 4.0 models) from a reference world into a pilot world.

  add_landmarks.py --ref REF.wrp --wrp IN.wrp --out OUT.wrp [--match fernsehturm,brandenburger_tor]

Position and rotation are kept; the height is shifted by the terrain difference between both worlds at that point,
so the model keeps the same relation to the ground it was fitted to.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "footprint_fit"))
from contact_markers import ground  # noqa: E402
from fit import read_wrp, write_wrp  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", required=True); ap.add_argument("--wrp", required=True); ap.add_argument("--out", required=True)
    ap.add_argument("--match", default="fernsehturm,brandenburger_tor")
    ap.add_argument("--clear", action="append", default=[],
                    help="x0,z0,x1,z1 game coords: remove placed props (vanilla dz paths and kit models) inside a landmark footprint")
    a = ap.parse_args()
    keys = a.match.lower().split(",")
    _, ref_h, _, ref_obj, _ = read_wrp(Path(a.ref))
    prefix, heights, head, objects, tail = read_wrp(Path(a.wrp))
    boxes = [tuple(map(float, c.split(","))) for c in a.clear]
    inside = lambda v: any(b[0] <= v[9] <= b[2] and b[1] <= v[11] <= b[3] for b in boxes)
    before = len(objects)
    objects = [(v, m) for v, m in objects if not ((m.lower().startswith("dz\\") or "\\models\\kit\\" in m.lower()) and inside(v))]
    print("props removed from landmark footprints:", before - len(objects))
    have = {m.lower() for _, m in objects}
    next_id = max((v[12] for v, _ in objects), default=0) + 1
    for v, m in ref_obj:
        if not any(k in m.lower() for k in keys) or m.lower() in have:
            continue
        x, y, z = v[9], v[10], v[11]
        dy = ground(heights, x, z) - ground(ref_h, x, z)
        objects.append((tuple(v[:10]) + (y + dy, z, next_id) + tuple(v[13:]), m))
        print(f"{m}  x={x:.1f} z={z:.1f} y={y:.2f}->{y + dy:.2f}")
        next_id += 1
    write_wrp(Path(a.out), prefix, heights, head, objects, tail)


if __name__ == "__main__":
    main()
