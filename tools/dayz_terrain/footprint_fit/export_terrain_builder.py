#!/usr/bin/env python3
"""Export an editable Berlin WRP (1WZD) to Terrain Builder import files, so the current state can be edited there.

  export_terrain_builder.py WRP OUT_DIR [--tb-origin-x 200000]

Writes into OUT_DIR:
  heightmap.asc                 terrain (4096 x 4096, 12 m cells, Terrain Builder origin x = 200000)
  objects-<layer>.txt           one Terrain Builder object import file per layer:
                                "Template";x;y;yaw;pitch;roll;scale;absoluteHeight
  library-<layer>.tml           Terrain Builder template library (template name -> model path) per layer
  layers.json                   counts per layer and template
Layers: trees, stock_buildings (dz\\structures), city_lod2 (riffy LoD2 shells), landmarks (scans, tower, bridges),
ivy (dz\\plants_bliss\\building, from place_ivy.py), other. Import order in Terrain Builder: libraries first (Library -> Import), then objects per layer
(File -> Import -> Objects, "absolute height"), then the heightmap (File -> Import -> Terrain).
"""

import argparse
import json
import math
import re
import zlib
from collections import Counter, defaultdict
from pathlib import Path

from fit import CELL, CELLS, read_wrp

TEMPLATE = """    <Template>
        <Name>{name}</Name>
        <File>{file}</File>
        <Date>Sat Dec  5 12:00:00 2026</Date>
        <Archive />
        <Fill>{fill}</Fill>
        <Outline>-1</Outline>
        <Scale>1.000000</Scale>
        <Hash>{hash}</Hash>
        <ScaleRandMin>0.000000</ScaleRandMin>
        <ScaleRandMax>0.000000</ScaleRandMax>
        <YawRandMin>0.000000</YawRandMin>
        <YawRandMax>0.000000</YawRandMax>
        <PitchRandMin>0.000000</PitchRandMin>
        <PitchRandMax>0.000000</PitchRandMax>
        <RollRandMin>0.000000</RollRandMin>
        <RollRandMax>0.000000</RollRandMax>
        <TexLLU>0.000000</TexLLU>
        <TexLLV>0.000000</TexLLV>
        <TexURU>1.000000</TexURU>
        <TexURV>1.000000</TexURV>
        <BBRadius>-1.000000</BBRadius>
        <BBHScale>1.000000</BBHScale>
        <AutoCenter>0</AutoCenter>
        <XShift>0.000000</XShift>
        <YShift>0.000000</YShift>
        <ZShift>0.000000</ZShift>
        <Height>0.000000</Height>
        <BoundingMin X="999.000000" Y="999.000000" Z="999.000000" />
        <BoundingMax X="-999.000000" Y="-999.000000" Z="-999.000000" />
        <BoundingCenter X="-999.000000" Y="-999.000000" Z="-999.000000" />
        <Placement />
    </Template>
"""
FILL = {"trees": -16744448, "stock_buildings": -6908266, "city_lod2": -3355444, "landmarks": -65536, "other": -16776961, "ivy": -14513374}


def layer_of(model):
    m = model.lower()
    if m.startswith("dz\\plants_bliss\\building\\"):
        return "ivy"
    if "\\plants\\" in m:
        return "trees"
    if m.startswith("dz\\structures\\"):
        return "stock_buildings"
    if "\\models\\landmarks\\" in m or "\\models\\bridge\\" in m:
        return "landmarks"
    if m.startswith("riffy\\"):
        return "city_lod2"
    return "other"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("wrp"); ap.add_argument("out")
    ap.add_argument("--tb-origin-x", type=float, default=200000.0)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    _, heights, _, objects, _ = read_wrp(Path(a.wrp))

    # templates: unique names from model basenames (Terrain Builder needs unique template names)
    names, used = {}, Counter()
    for _, m in objects:
        if m in names:
            continue
        base = re.sub(r"[^A-Za-z0-9_]", "_", Path(m.replace("\\", "/")).stem)
        used[base] += 1
        names[m] = base if used[base] == 1 else f"{base}_{used[base]}"

    files = {}
    counts = defaultdict(Counter)
    for v, m in objects:
        layer = layer_of(m)
        if layer not in files:
            files[layer] = (out / f"objects-{layer}.txt").open("w", encoding="ascii", newline="\r\n")
        r00, r01, r02, r10, r11, r12, r20, r21, r22, tx, ty, tz = v[:12]
        scale = math.sqrt(r00 * r00 + r10 * r10 + r20 * r20) or 1.0
        yaw = math.degrees(math.atan2(r20, r00)) % 360.0           # WRP: [cos,0,-sin, 0,1,0, sin,0,cos]
        pitch = math.degrees(math.asin(max(-1.0, min(1.0, r21 / scale))))
        roll = math.degrees(math.atan2(-r01, r11)) if abs(r01) > 1e-6 else 0.0
        files[layer].write(f'"{names[m]}";{tx + a.tb_origin_x:.3f};{tz:.3f};{yaw:.3f};{pitch:.3f};{roll:.3f};'
                           f'{scale:.4f};{ty:.3f}\n')
        counts[layer][names[m]] += 1
    for f in files.values():
        f.close()

    for layer in files:
        models = sorted({m for m, n in names.items() if layer_of(m) == layer}, key=lambda m: names[m])
        with (out / f"library-{layer}.tml").open("w", encoding="utf-8") as f:
            f.write(f'<?xml version="1.0" ?>\n<Library name="riffy_{layer}" shape="rectangle" default_fill="{FILL[layer]}" default_outline="-1" tex="0">\n')
            for m in models:
                f.write(TEMPLATE.format(name=names[m], file=m, fill=FILL[layer], hash=zlib.crc32(m.encode()) % 2_000_000_000))
            f.write("</Library>\n")

    with (out / "heightmap.asc").open("w", encoding="ascii", newline="\r\n") as f:
        f.write(f"ncols {CELLS}\nnrows {CELLS}\nxllcorner {a.tb_origin_x:.0f}\nyllcorner 0\ncellsize {CELL:g}\n"
                "NODATA_value -9999\n")
        for iz in range(CELLS - 1, -1, -1):                        # ASC rows run north -> south
            f.write(" ".join(f"{h:.3f}" for h in heights[iz]) + "\n")

    summary = {layer: {"objects": sum(c.values()), "templates": len(c)} for layer, c in counts.items()}
    (out / "layers.json").write_text(json.dumps({"layers": summary, "objects": len(objects)}, indent=1))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
