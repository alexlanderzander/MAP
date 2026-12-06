#!/usr/bin/env python3
"""Bring the Terrain Builder project images up to date with a built ground tile (build_ground_pilot.py output).

  update_tb_ground.py GROUND_DIR TB_IMPORT_DIR --tile 3 4

Pastes the tile's new satellite colour and mask into the project-wide Terrain Builder images
(satellite_lco.png, mask_lca.png, mask_lca-import.bmp; 8192 px = 6 m/px over the 49152 m box, row 0 = north).
Mask colours are translated to the Terrain Builder legend (source\\layers.cfg):
  game tile mask black/red/green/blue = grass / asphalt / pavement / gravel
  -> cp_grass (172,211,115) / en_tarmac_old (40,40,40) / cp_concrete1 (255,0,255) / cp_gravel (127,127,127)
The originals are kept once as *.before-ground.
"""

import argparse
import os
import shutil

import numpy as np
from PIL import Image

Image.MAX_IMAGE_PIXELS = None
BOX = 49152.0
TILE0_X, TILE0_Z, STEP, SIZE = -192.0, 49344.0, 5760.0, 6144.0
TB = {(0, 0, 0): (172, 211, 115), (255, 0, 0): (40, 40, 40), (0, 255, 0): (255, 0, 255), (0, 0, 255): (127, 127, 127)}


def keep_original(path):
    bak = path + ".before-ground"
    if not os.path.exists(bak):
        shutil.copy2(path, bak)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ground"); ap.add_argument("tb")
    ap.add_argument("--tile", type=int, nargs=2, default=(3, 4))
    a = ap.parse_args()
    col, row = a.tile
    x0 = TILE0_X + col * STEP
    z1 = TILE0_Z - row * STEP
    sat_path = os.path.join(a.tb, "satellite_lco.png")
    sat = Image.open(sat_path).convert("RGB")
    n = sat.width
    mpp = BOX / n
    px0, py0 = round(x0 / mpp), round((BOX - z1) / mpp)
    side = round(SIZE / mpp)
    # parts of the tile outside the box (negative start) are cut off
    cx0, cy0 = max(0, -px0), max(0, -py0)
    tag = f"{col:03d}_{row:03d}"
    s = Image.open(os.path.join(a.ground, "layers", f"S_{tag}_lco.png")).convert("RGB").resize((side, side), Image.LANCZOS)
    m = np.asarray(Image.open(os.path.join(a.ground, "layers", f"M_{tag}_lco.png")).convert("RGB"))
    out = np.zeros_like(m)
    for src, dst in TB.items():
        out[np.all(m == src, axis=2)] = dst
    mt = Image.fromarray(out).resize((side, side), Image.NEAREST)
    box = (cx0, cy0, side, side)
    keep_original(sat_path)
    sat.paste(s.crop(box), (px0 + cx0, py0 + cy0))
    sat.save(sat_path)
    for name in ("mask_lca.png", "mask_lca-import.bmp"):
        p = os.path.join(a.tb, name)
        if not os.path.exists(p):
            continue
        keep_original(p)
        mk = Image.open(p).convert("RGB")
        mk.paste(mt.crop(box), (px0 + cx0, py0 + cy0))
        mk.save(p)
    print(f"tile {tag}: pixels {px0 + cx0}..{px0 + side} x {py0 + cy0}..{py0 + side} at {mpp:.1f} m/px")


if __name__ == "__main__":
    main()
