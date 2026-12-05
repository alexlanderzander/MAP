#!/usr/bin/env python3
"""Catalog stock DayZ buildings with their footprint size, read from ODOL headers inside the game PBOs.

Usage: catalog.py DAYZMAKE ADDONS_DIR OUT.json
"""

import json
import math
import struct
import subprocess
import sys
from pathlib import Path

# (pbo, folders inside the pbo that hold whole, enterable buildings, kind)
SOURCES = [
    ("structures_residential", ("houses\\", "houseblocks\\", "firedep\\city_", "medical\\", "schools\\", "police\\", "misc\\", "tenements\\", "offices\\", "stores\\"), "residential"),
    ("structures_residential_bliss", ("houses\\", "houseblocks\\", "misc\\", "stores\\", "offices\\"), "residential"),
    ("structures_industrial", ("houses\\", "sheds\\", "farms\\", "garages\\", "factories\\", "workshops\\"), "industrial"),
    ("structures_industrial_bliss", ("houses\\", "sheds\\", "farms\\", "garages\\", "factories\\", "workshops\\"), "industrial"),
    ("structures_specific", ("schools\\", "churches\\", "office\\", "stores\\", "hospital", "camps\\"), "specific"),
    ("structures_specific_bliss", ("schools\\", "churches\\", "office\\", "stores\\"), "specific"),
]
SKIP = ("proxy", "_int", "int.p3d", "ruin", "wreck", "roof", "wall", "sign", "door", "window", "part", "_lod", "damage", "debris", "light", "fence", "stairs")


def odol_bounds(header):
    magic, version, lods = struct.unpack_from("<4sII", header)
    if magic != b"ODOL" or version != 56 or not 1 <= lods <= 64:
        return None
    low, high, center = [struct.unpack_from("<3f", header, 108 + lods * 4 + d) for d in (-24, -12, 0)]
    if not all(map(math.isfinite, (*low, *high, *center))):
        return None
    return low, high, center


def main():
    dayzmake, addons, out = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    catalog = []
    for pbo, folders, kind in SOURCES:
        path = addons / f"{pbo}.pbo"
        if not path.exists():
            continue
        info = json.loads(subprocess.run([dayzmake, "inspect", "--json", str(path)], capture_output=True, check=True).stdout)
        prefix = info["prefix"].lower().rstrip("\\")
        for entry in info["entries"]:
            name = entry["name"]
            low_name = name.lower()
            if not low_name.endswith(".p3d") or not low_name.startswith(folders) or any(s in low_name for s in SKIP):
                continue
            header = subprocess.run([dayzmake, "cat", str(path), name], capture_output=True).stdout[:4096]
            bounds = odol_bounds(header) if len(header) >= 512 else None
            if bounds is None:
                continue
            low, high, center = bounds
            size_x, size_y, size_z = (high[i] - low[i] for i in range(3))
            if min(size_x, size_z) < 4 or size_y < 3:
                continue
            catalog.append({
                "model": f"{prefix}\\{low_name}",
                "kind": kind,
                "length": round(max(size_x, size_z), 2),
                "width": round(min(size_x, size_z), 2),
                "height": round(size_y, 2),
                "long_axis": "x" if size_x >= size_z else "z",
                "low": [round(v, 3) for v in low], "high": [round(v, 3) for v in high],
                "center": [round(v, 3) for v in center],
            })
    catalog.sort(key=lambda m: (m["kind"], m["length"] * m["width"]))
    out.write_text(json.dumps(catalog, indent=1))
    print(f"{len(catalog)} buildings -> {out}")


if __name__ == "__main__":
    main()
