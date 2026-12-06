#!/usr/bin/env python3
"""Remove every placeholder object from an editable Berlin WRP, map-wide.

  clear_placeholders.py IN_WRP OUT_WRP

Data comes first: buildings and trees are placed later from the official registers (building outlines + LoD2,
street/park tree registers). Everything the old generator put down is removed:
  stock DayZ houses/industry (dz\\structures*), LoD2 shells (models\\city), pilot buildings (models\\pilot),
  ivy (dz\\plants_bliss\\building), trees and bushes (dz\\plants), stand-in ponds (dz\\water\\ponds).
Kept, because they were built from official data at their real position:
  carriageway meshes (models\\streets), water surfaces (models\\water), bridges (models\\bridge),
  landmarks (models\\landmarks, e.g. the Fernsehturm).
"""

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "footprint_fit"))
from fit import read_wrp, write_wrp  # noqa: E402

KEEP = ()  # user 05.12.2026: remove ALL objects (houses, trees, streets, river, bridges, landmarks); data first


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("wrp"); ap.add_argument("out")
    a = ap.parse_args()
    prefix, heights, head, objects, tail = read_wrp(Path(a.wrp))
    keep, removed, kept = [], Counter(), Counter()
    for v, m in objects:
        ml = m.lower()
        hit = next((k for k in KEEP if ml.startswith(k)), None)
        if hit:
            keep.append((v, m))
            kept[hit.split("\\")[3]] += 1
        else:
            removed["\\".join(ml.split("\\")[:3 if ml.startswith("dz") else 4])] += 1
    write_wrp(Path(a.out), prefix, heights, head, keep, tail)
    report = {"kept": dict(kept), "removed": dict(removed.most_common()), "objects_before": len(objects),
              "objects_after": len(keep)}
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
