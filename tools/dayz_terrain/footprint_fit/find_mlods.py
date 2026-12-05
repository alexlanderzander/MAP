#!/usr/bin/env python3
"""Find the exact MLOD source of every city model in a signed package, by the mlodSha256 in its catalog.

Usage: find_mlods.py CATALOG_DIR OUT.json ROOT [ROOT...]
"""

import glob
import hashlib
import json
import os
import sys
from pathlib import Path


def main():
    catalog, out, roots = sys.argv[1], Path(sys.argv[2]), sys.argv[3:]
    want = {}
    for f in sorted(glob.glob(os.path.join(catalog, "city-model-index-*.json"))):
        tiles = json.load(open(f))["tiles"]
        for tile in (tiles.values() if isinstance(tiles, dict) else tiles):
            for m in tile["models"]:
                want[m["mlodSha256"]] = m["path"]
    names = {Path(p).name for p in want.values()}
    found, scanned = {}, 0
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for fn in filenames:
                if fn not in names:
                    continue
                path = os.path.join(dirpath, fn)
                try:
                    with open(path, "rb") as fh:
                        if fh.read(4) != b"MLOD":
                            continue
                        fh.seek(0)
                        digest = hashlib.file_digest(fh, "sha256").hexdigest()
                except OSError:
                    continue
                scanned += 1
                if digest in want and want[digest] not in found:
                    found[want[digest]] = path
        print(f"{root}: {len(found)}/{len(want)} found after {scanned} MLODs", flush=True)
        if len(found) == len(want):
            break
    out.write_text(json.dumps({"wanted": len(want), "found": len(found), "sources": found,
                               "missing": sorted(set(want.values()) - set(found))}, indent=1))
    print(f"found {len(found)} of {len(want)}")


if __name__ == "__main__":
    main()
