#!/usr/bin/env python3
"""Layer 0 (ground) for a pilot area: terrain from DGM1, area cleared of old objects, aerial colour from TrueDOP 2026
and ground materials from the information layer. Writes a new world and one rebuilt texture tile; never edits inputs.

  build_ground_pilot.py --wrp WRP --info INFO_DIR --inventory INVENTORY_DIR --layers STAGE_LAYERS_DIR
                        --tile 3 4 --out OUT_DIR [--bbox W S E N] [--px 4096]

OUT_DIR/berlinfull.wrp            world with pilot heights and the pilot area cleared
OUT_DIR/layers/S_xxx_yyy_lco.png  aerial colour of the tile (px x px)
OUT_DIR/layers/M_xxx_yyy_lco.png  material mask of the tile: black=L00 grass, red=L01 asphalt, green=L02 pavement,
                                  blue=L03 gravel (channel order of the existing Terrain15 layer materials)
OUT_DIR/layers/P_xxx-yyy_*.rvmat  every layer material of the tile, rewritten with all four ground materials
OUT_DIR/ground-report.json        what was changed, height check against the old terrain
"""

import argparse
import glob
import io
import json
import math
import os
import re
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from shapely import wkb

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "footprint_fit"))
from fit import CELL, CELLS, read_wrp, write_wrp  # noqa: E402

ORIGIN = (368000.0, 5796000.0)
TILE_M, TILE_STEP, TILE_START = 6144.0, 5760.0, -192.0      # from the uvTransform of the existing layer materials
TOP = 49152.0 + 192.0                                         # z of the top edge of tile row 0
BLEND_M = 96.0
Image.MAX_IMAGE_PIXELS = None

# mask colours (channel order of the existing Terrain15 materials) and the material in each slot
GRASS, ASPHALT, PAVEMENT, GRAVEL = (0, 0, 0), (255, 0, 0), (0, 255, 0), (0, 0, 255)
SLOTS = [("dz\\surfaces\\data\\terrain\\cp_grass", "cp_grass"),
         ("dz\\surfaces_bliss\\data\\terrain\\en_tarmac_old", "en_tarmac_old"),
         ("dz\\surfaces\\data\\terrain\\cp_concrete1", "cp_concrete1"),
         ("dz\\surfaces\\data\\terrain\\cp_gravel", "cp_gravel")]
OLD_TO_NEW = {(0, 0, 0): GRASS, (255, 0, 0): GRASS, (0, 255, 0): PAVEMENT, (0, 0, 255): GRAVEL}  # conifer -> grass


def tile_box(col, row):
    """Game-coordinate box (x0, z0, x1, z1) covered by a layer tile."""
    x0 = TILE_START + col * TILE_STEP
    z1 = TOP - row * TILE_STEP
    return x0, z1 - TILE_M, x0 + TILE_M, z1


# ---------------------------------------------------------------- heights
def load_dgm(inventory, e0, n0, e1, n1):
    """1 m DGM raster covering [e0, e1) x [n0, n1) (row 0 = north)."""
    w, h = int(e1 - e0), int(n1 - n0)
    out = np.full((h, w), np.nan, dtype=np.float32)
    for ke in range(int(e0 // 2000) * 2, int(math.ceil(e1 / 2000)) * 2, 2):
        for kn in range(int(n0 // 2000) * 2, int(math.ceil(n1 / 2000)) * 2, 2):
            path = os.path.join(inventory, "DGM1", f"DGM1_{ke}_{kn}.zip")
            if not os.path.exists(path):
                continue
            with zipfile.ZipFile(path) as z:
                name = [n for n in z.namelist() if n.endswith(".xyz")][0]
                xyz = np.loadtxt(io.TextIOWrapper(z.open(name)), dtype=np.float64)
            xs, ys, hs = xyz[:, 0], xyz[:, 1], xyz[:, 2]
            ix = np.floor(xs - e0).astype(int)
            iy = (h - 1 - np.floor(ys - n0)).astype(int)
            ok = (ix >= 0) & (ix < w) & (iy >= 0) & (iy < h)
            out[iy[ok], ix[ok]] = hs[ok]
            print(f"  DGM1 {ke}_{kn}: {ok.sum()} points", flush=True)
    return out


def apply_heights(heights, dgm, e0, n1, bbox_game, report):
    gx0, gz0, gx1, gz1 = bbox_game
    changed, diffs = 0, []
    for iz in range(int((gz0 - BLEND_M) // CELL), int((gz1 + BLEND_M) // CELL) + 2):
        for ix in range(int((gx0 - BLEND_M) // CELL), int((gx1 + BLEND_M) // CELL) + 2):
            x, z = ix * CELL, iz * CELL
            dx = max(gx0 - x, 0.0, x - gx1)
            dz = max(gz0 - z, 0.0, z - gz1)
            dist = math.hypot(dx, dz)
            if dist >= BLEND_M:
                continue
            e, n = x + ORIGIN[0], z + ORIGIN[1]
            c, r = int(e - e0), int(n1 - n)
            win = dgm[max(r - 3, 0):r + 3, max(c - 3, 0):c + 3]     # mean over the 6 x 6 m around the grid point
            if win.size == 0 or np.isnan(win).all():
                continue
            new = float(np.nanmean(win))
            w = 1.0 - dist / BLEND_M
            old = float(heights[iz, ix])
            if dist == 0:
                diffs.append(new - old)
            heights[iz, ix] = w * new + (1 - w) * old
            changed += 1
    d = np.array(diffs)
    report["heights"] = {"grid_points_changed": changed, "new_minus_old_m": {
        "median": round(float(np.median(d)), 2), "p05": round(float(np.percentile(d, 5)), 2),
        "p95": round(float(np.percentile(d, 95)), 2), "max_abs": round(float(np.abs(d).max()), 2)}}


# ---------------------------------------------------------------- colour
def truedop_sheets(inventory, e0, n0, e1, n1):
    sheets = {}
    for zpath in glob.glob(os.path.join(inventory, "TrueDOP2026", "*.zip")):
        with zipfile.ZipFile(zpath) as z:
            for name in z.namelist():
                m = re.search(r"dop20rgbi_33_(\d+)_(\d+)_2_be_2026\.jp2$", name)
                if m:
                    ke, kn = int(m.group(1)) * 1000, int(m.group(2)) * 1000
                    if ke < e1 and ke + 2000 > e0 and kn < n1 and kn + 2000 > n0:
                        sheets[(ke, kn)] = (zpath, name)
    return sheets


def build_colour(inventory, box_game, px, old_png, report):
    """Aerial colour for a tile from TrueDOP 2026 (decoded at 1/8 resolution = 1.6 m), old texture where missing."""
    x0, z0, x1, z1 = box_game
    e0, n0, e1, n1 = x0 + ORIGIN[0], z0 + ORIGIN[1], x1 + ORIGIN[0], z1 + ORIGIN[1]
    sheets = truedop_sheets(inventory, e0, n0, e1, n1)
    ge0, gn0 = int(e0 // 2000) * 2000, int(n0 // 2000) * 2000
    ge1, gn1 = int(math.ceil(e1 / 2000)) * 2000, int(math.ceil(n1 / 2000)) * 2000
    res = 1.6
    mos_w, mos_h = int((ge1 - ge0) / res), int((gn1 - gn0) / res)
    mosaic = Image.new("RGB", (mos_w, mos_h))
    have = Image.new("L", (mos_w, mos_h), 0)
    tmp = tempfile.mkdtemp(prefix="truedop-")
    for (ke, kn), (zpath, name) in sorted(sheets.items()):
        with zipfile.ZipFile(zpath) as z:
            local = z.extract(name, tmp)
        im = Image.open(local)
        im.reduce = 3                                        # 10000 px / 8 = 1250 px per 2 km sheet
        im.load()
        rgb = im.convert("RGB") if im.mode != "RGBA" else Image.merge("RGB", im.split()[:3])
        rgb = rgb.resize((int(2000 / res), int(2000 / res)), Image.LANCZOS)
        ox, oy = int((ke - ge0) / res), int((gn1 - (kn + 2000)) / res)
        mosaic.paste(rgb, (ox, oy))
        have.paste(255, (ox, oy, ox + rgb.width, oy + rgb.height))
        os.remove(local)
        print(f"  TrueDOP {ke // 1000}_{kn // 1000}", flush=True)
    # crop the tile area and scale to px x px
    cx0, cy0 = (e0 - ge0) / res, (gn1 - n1) / res
    cx1, cy1 = (e1 - ge0) / res, (gn1 - n0) / res
    tile = mosaic.resize((px, px), Image.LANCZOS, box=(cx0, cy0, cx1, cy1))
    cover = have.resize((px, px), Image.NEAREST, box=(cx0, cy0, cx1, cy1))
    old = Image.open(old_png).convert("RGB").resize((px, px), Image.BICUBIC)
    out = Image.composite(tile, old, cover)
    report["colour"] = {"sheets": len(sheets), "metres_per_pixel": round(TILE_M / px, 3),
                        "truedop_cover": round(float(np.asarray(cover).mean() / 255), 4)}
    return out


# ---------------------------------------------------------------- materials
def draw_outlines(colour, info_db, box_game, bbox_game, report):
    """Validation overlay on the aerial colour: building footprints red, water edges blue (2 px = 3 m lines),
    so the footprints can be checked on the ground in the game and in Terrain Builder before anything is placed."""
    x0, z0, x1, z1 = box_game
    scale = colour.width / TILE_M
    gx0, gz0, gx1, gz1 = bbox_game
    out = colour.copy()
    d = ImageDraw.Draw(out)
    con = sqlite3.connect(f"file:{info_db}?mode=ro", uri=True)
    inside = (f" AND maxx >= {gx0 + ORIGIN[0]} AND minx <= {gx1 + ORIGIN[0]}"
              f" AND maxy >= {gz0 + ORIGIN[1]} AND miny <= {gz1 + ORIGIN[1]}")

    def px(coords):
        return [((x - ORIGIN[0] - x0) * scale, (z1 - (y - ORIGIN[1])) * scale) for x, y in coords]

    counts = {}
    for layer, rgb in (("water", (30, 90, 255)), ("building_plot", (255, 30, 30))):
        n = 0
        for (blob,) in con.execute(f"SELECT wkb FROM features WHERE layer='{layer}'{inside}"):
            g = wkb.loads(blob)
            for p in (g.geoms if hasattr(g, "geoms") else [g]):
                if p.geom_type != "Polygon":
                    continue
                for ring in [p.exterior, *p.interiors]:
                    d.line(px(ring.coords), fill=rgb, width=2, joint="curve")
                n += 1
        counts[layer] = n
    area = Image.new("L", out.size, 0)
    ImageDraw.Draw(area).rectangle([((gx0 - x0) * scale, (z1 - gz1) * scale), ((gx1 - x0) * scale, (z1 - gz0) * scale)],
                                   fill=255)
    report["outlines"] = counts
    return Image.composite(out, colour, area)


def build_mask(info_db, box_game, px, old_png, bbox_game, report, base=PAVEMENT):
    x0, z0, x1, z1 = box_game
    scale = px / TILE_M
    old = np.asarray(Image.open(old_png).convert("RGB").resize((px, px), Image.NEAREST))
    out = np.zeros_like(old)
    for src, dst in OLD_TO_NEW.items():
        out[(old == src).all(axis=2)] = dst
    img = Image.fromarray(out)
    d = ImageDraw.Draw(img)

    def to_px(x, z):
        return ((x - x0) * scale, (z1 - z) * scale)

    gx0, gz0, gx1, gz1 = bbox_game
    d.rectangle([to_px(gx0, gz1), to_px(gx1, gz0)], fill=base)       # base inside the area
    con = sqlite3.connect(f"file:{info_db}?mode=ro", uri=True)
    inside = (f" AND maxx >= {gx0 + ORIGIN[0]} AND minx <= {gx1 + ORIGIN[0]}"
              f" AND maxy >= {gz0 + ORIGIN[1]} AND miny <= {gz1 + ORIGIN[1]}")
    outside = img.copy()                                              # restored outside the area at the end
    area = Image.new("L", img.size, 0)
    ImageDraw.Draw(area).rectangle([to_px(gx0, gz1), to_px(gx1, gz0)], fill=255)

    def utm_to_game(coords):
        return [to_px(x - ORIGIN[0], y - ORIGIN[1]) for x, y in coords]

    def paint(where, colour, buffer=0.0, level0=True):
        n = 0
        for (blob, props) in con.execute(f"SELECT wkb, props FROM features WHERE {where}{inside}"):
            if level0 and json.loads(props).get("level", 0) != 0:
                continue
            g = wkb.loads(blob)
            if buffer:
                g = g.buffer(buffer)
            for p in (g.geoms if hasattr(g, "geoms") else [g]):
                if p.geom_type != "Polygon" or p.is_empty:
                    continue
                d.polygon(utm_to_game(p.exterior.coords), fill=colour)
                for r in p.interiors:
                    d.polygon(utm_to_game(r.coords), fill=PAVEMENT)
                n += 1
        return n

    counts = {}
    # order matters: later paints over earlier
    if base == GRASS:
        counts["built"] = paint("layer='land_use' AND props LIKE '%\"category\": \"built\"%'", PAVEMENT, level0=False)
    counts["park"] = paint("layer='land_use' AND props LIKE '%\"category\": \"park\"%'", GRASS, level0=False)
    counts["forest"] = paint("layer='land_use' AND props LIKE '%\"category\": \"forest\"%'", GRASS, level0=False)
    counts["sport"] = paint("layer='sport_area'", GRASS)
    counts["water"] = paint("layer='water'", GRAVEL, level0=False)
    counts["footpath_area"] = paint("layer='footpath_area'", GRAVEL)
    counts["paths_osm"] = paint("layer IN ('path','steps') AND props NOT LIKE '%indoor%'", GRAVEL, buffer=1.25)
    counts["building_plot"] = paint("layer='building_plot'", PAVEMENT)
    counts["sidewalk"] = paint("layer='sidewalk'", PAVEMENT)
    counts["stairs_monument"] = paint("layer IN ('stairs_ramp','monument','fountain_area')", PAVEMENT)
    counts["carriageway"] = paint("layer='carriageway'", ASPHALT)
    counts["cycleway"] = paint("layer='cycleway'", ASPHALT)
    counts["tram_track_bed"] = paint("layer='tram_track_bed'", GRAVEL)
    counts["tree_pits"] = paint("layer='street_tree' AND props LIKE '%tree_pit%'", GRAVEL, buffer=1.0)
    img = Image.composite(img, outside, area)
    arr = np.asarray(img)
    share = {name: round(float((arr == np.array(c)).all(axis=2).mean()), 4)
             for name, c in (("grass", GRASS), ("asphalt", ASPHALT), ("pavement", PAVEMENT), ("gravel", GRAVEL))}
    report["mask"] = {"painted": counts, "tile_share": share, "metres_per_pixel": round(TILE_M / px, 3)}
    return img


def rewrite_rvmats(layers_dir, col, row, out_dir):
    """Every layer material of the tile gets all four ground materials (keeps file names, so the world's
    material references stay valid)."""
    full = None
    names = sorted(glob.glob(os.path.join(layers_dir, f"P_{col:03d}-{row:03d}_*.rvmat")))
    for n in names:
        if os.path.basename(n).endswith("_L00_L01_L02_L03.rvmat"):
            full = Path(n).read_text()
    if full is None:
        raise SystemExit("no four-layer material for this tile")
    old_slots = ["cp_grass", "cp_conifer_common1", "cp_concrete1", "cp_gravel"]
    text = full
    for (path, _), old in zip(SLOTS, old_slots):
        text = text.replace(f"dz\\surfaces\\data\\terrain\\{old}_nopx.paa", f"{path}_nopx.paa")
        text = text.replace(f"dz\\surfaces\\data\\terrain\\{old}_ca.paa", f"{path}_ca.paa")
    for n in names:
        Path(out_dir, os.path.basename(n)).write_text(text)
    return len(names)


# ---------------------------------------------------------------- objects
def clear_objects(objects, bbox_game, report):
    gx0, gz0, gx1, gz1 = bbox_game
    keep, removed = [], {}
    for v, m in objects:
        if gx0 <= v[9] < gx1 and gz0 <= v[11] < gz1:
            ml = m.lower()
            k = ("ivy" if "plants_bliss\\building" in ml else "trees" if "\\plants" in ml else
                 "stock_buildings" if ml.startswith("dz\\structures") else "lod2_city" if "\\models\\city\\" in ml else
                 "other")
            removed[k] = removed.get(k, 0) + 1
            continue
        keep.append((v, m))
    report["objects_removed"] = removed
    return keep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wrp", required=True); ap.add_argument("--info", required=True)
    ap.add_argument("--inventory", required=True); ap.add_argument("--layers", required=True)
    ap.add_argument("--tile", nargs=2, type=int, required=True); ap.add_argument("--out", required=True)
    ap.add_argument("--bbox", nargs=4, type=float, default=(388900, 5818700, 390900, 5820700))
    ap.add_argument("--px", type=int, default=4096)
    ap.add_argument("--base", choices=("pavement", "grass"), default="pavement",
                    help="ground where no data says otherwise (grass: built-up land use becomes pavement)")
    ap.add_argument("--outlines", action="store_true",
                    help="draw footprints/water edges into the colour (validation build; clean colour kept as S_*.clean.png)")
    a = ap.parse_args()
    info_db = a.info if a.info.endswith(".sqlite") else os.path.join(a.info, "info.sqlite")
    out = Path(a.out); (out / "layers").mkdir(parents=True, exist_ok=True)
    col, row = a.tile
    bbox_game = (a.bbox[0] - ORIGIN[0], a.bbox[1] - ORIGIN[1], a.bbox[2] - ORIGIN[0], a.bbox[3] - ORIGIN[1])
    box = tile_box(col, row)
    if not (box[0] <= bbox_game[0] and bbox_game[2] <= box[2] and box[1] <= bbox_game[1] and bbox_game[3] <= box[3]):
        raise SystemExit(f"pilot area {bbox_game} is not inside tile {col},{row} {box}")
    report = {"bbox_utm": a.bbox, "bbox_game": bbox_game, "tile": [col, row], "tile_box_game": box}

    print("world + heights", flush=True)
    prefix, heights, head, objects, tail = read_wrp(Path(a.wrp))
    e0, n0 = a.bbox[0] - BLEND_M - 16, a.bbox[1] - BLEND_M - 16
    e1, n1 = a.bbox[2] + BLEND_M + 16, a.bbox[3] + BLEND_M + 16
    dgm = load_dgm(a.inventory, e0, n0, e1, n1)
    apply_heights(heights, dgm, e0, n1, bbox_game, report)
    objects = clear_objects(objects, bbox_game, report)
    write_wrp(out / "berlinfull.wrp", prefix, heights, head, objects, tail)

    tag = f"{col:03d}_{row:03d}"
    print("colour", flush=True)
    colour = build_colour(a.inventory, box, a.px, os.path.join(a.layers, f"S_{tag}_lco.png"), report)
    if a.outlines:
        colour.save(out / f"S_{tag}_lco.clean.png")
        colour = draw_outlines(colour, info_db, box, bbox_game, report)
    colour.save(out / "layers" / f"S_{tag}_lco.png")
    print("mask", flush=True)
    mask = build_mask(info_db, box, a.px, os.path.join(a.layers, f"M_{tag}_lco.png"),
                      bbox_game, report, base=GRASS if a.base == "grass" else PAVEMENT)
    mask.save(out / "layers" / f"M_{tag}_lco.png")
    report["rvmats_rewritten"] = rewrite_rvmats(a.layers, col, row, out / "layers")
    (out / "ground-report.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
