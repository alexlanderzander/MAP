#!/usr/bin/env python3
"""Data for the QGIS 3D view of a pilot area: the game terrain as a height raster and every point object as its
real ground-contact footprint (same shapes and sizes as contact_markers.py builds into the game).

  pilot_3d_export.py --info info.sqlite --wrp WRP --bbox W S E N --out DIR [--margin 500]

DIR/gelaende.asc (+ .prj)   game terrain heights (12 m grid, water beds carved, building pads flat), EPSG:25833
DIR/kontaktflaechen.geojson one polygon per contact patch: layer, colour (#rrggbb), source point id
"""

import argparse
import json
import math
import sqlite3
import sys
from pathlib import Path

import numpy as np
from shapely import wkb
from shapely.geometry import Point, box
from shapely.strtree import STRtree

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "footprint_fit"))
from contact_markers import ALIGN, ALIGN_LINES, ORIGIN, SIZES, outline  # noqa: E402
from fit import CELL, read_wrp  # noqa: E402

PRJ = ('PROJCS["ETRS89 / UTM zone 33N",GEOGCS["ETRS89",DATUM["European_Terrestrial_Reference_System_1989",'
       'SPHEROID["GRS 1980",6378137,298.257222101]],PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433]],'
       'PROJECTION["Transverse_Mercator"],PARAMETER["latitude_of_origin",0],PARAMETER["central_meridian",15],'
       'PARAMETER["scale_factor",0.9996],PARAMETER["false_easting",500000],PARAMETER["false_northing",0],'
       'UNIT["metre",1]]')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--info", required=True); ap.add_argument("--wrp", required=True)
    ap.add_argument("--bbox", nargs=4, type=float, required=True); ap.add_argument("--out", required=True)
    ap.add_argument("--margin", type=float, default=500.0)
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    W, S, E, N = a.bbox
    m = a.margin

    # terrain raster: grid point (ix, iz) at game x = ix*CELL is the centre of a raster cell
    _, heights, _, _, _ = read_wrp(Path(a.wrp))
    ix0, ix1 = int((W - m - ORIGIN[0]) // CELL), int((E + m - ORIGIN[0]) // CELL) + 1
    iz0, iz1 = int((S - m - ORIGIN[1]) // CELL), int((N + m - ORIGIN[1]) // CELL) + 1
    sub = heights[iz0:iz1 + 1, ix0:ix1 + 1][::-1]                       # north row first
    with open(out / "gelaende.asc", "w") as f:
        f.write(f"ncols {sub.shape[1]}\nnrows {sub.shape[0]}\n")
        f.write(f"xllcorner {ix0 * CELL - CELL / 2 + ORIGIN[0]:.3f}\nyllcorner {iz0 * CELL - CELL / 2 + ORIGIN[1]:.3f}\n")
        f.write(f"cellsize {CELL}\nNODATA_value -9999\n")
        np.savetxt(f, sub, fmt="%.2f")
    (out / "gelaende.prj").write_text(PRJ)

    # contact footprints (UTM)
    con = sqlite3.connect(f"file:{a.info}?mode=ro", uri=True)
    gx0, gz0, gx1, gz1 = W - ORIGIN[0], S - ORIGIN[1], E - ORIGIN[0], N - ORIGIN[1]
    sectors = [f"{sx:03d}_{sz:03d}" for sx in range(int(gx0 // 1000), int(gx1 // 1000) + 1)
               for sz in range(int(gz0 // 1000), int(gz1 // 1000) + 1)]
    sec = "sector IN (" + ",".join(f"'{q}'" for q in sectors) + ")"
    area = box(W, S, E, N)
    lines = [wkb.loads(b) for (b,) in con.execute(
        f"SELECT wkb FROM features WHERE {sec} AND layer IN ({','.join(repr(x) for x in ALIGN_LINES)})")]
    tree = STRtree(lines) if lines else None

    def axis_angle(x, y):
        if tree is None:
            return 0.0
        ln = lines[tree.nearest(Point(x, y))]
        d = ln.project(Point(x, y))
        p0, p1 = ln.interpolate(max(d - 1.0, 0)), ln.interpolate(min(d + 1.0, ln.length))
        return math.atan2(p1.y - p0.y, p1.x - p0.x) - math.pi / 2

    feats, counts = [], {}
    for layer, (rgb, shape, size) in SIZES.items():
        colour = "#%02x%02x%02x" % tuple(int(c * 255) for c in rgb)
        n = 0
        for fid, blob, props in con.execute(f"SELECT rowid, wkb, props FROM features WHERE {sec} AND layer=?", (layer,)):
            pt = wkb.loads(blob)
            if pt.geom_type != "Point" or not area.contains(pt):
                continue
            ang = axis_angle(pt.x, pt.y) if layer in ALIGN else 0.0
            for poly in outline(shape, size, pt.x, pt.y, ang, json.loads(props)):
                ring = [[round(x, 3), round(y, 3)] for x, y in poly] + [[round(poly[0][0], 3), round(poly[0][1], 3)]]
                feats.append({"type": "Feature", "properties": {"layer": layer, "colour": colour, "point_id": fid},
                              "geometry": {"type": "Polygon", "coordinates": [ring]}})
            n += 1
        counts[layer] = n
    (out / "kontaktflaechen.geojson").write_text(json.dumps(
        {"type": "FeatureCollection",
         "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::25833"}},
         "features": feats}))
    print(json.dumps({"raster": list(sub.shape), "patches": len(feats), "points": counts}, indent=1))


if __name__ == "__main__":
    main()
