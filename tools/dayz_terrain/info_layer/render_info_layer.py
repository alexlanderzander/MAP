#!/usr/bin/env python3
"""Render an information layer (info.sqlite) to a colour map image with legend, for checking by eye.

  render_info_layer.py INFO_DIR [--ppm 1.0] [--crop W S E N --name crop]

Writes INFO_DIR/map.png (or map-<name>.png). ppm = pixels per metre.
"""

import argparse
import json
import os
import sqlite3

from PIL import Image, ImageDraw, ImageFont
from shapely import wkb
from shapely.geometry import box

# draw order: areas, then lines, then points. colour, outline/width, label
AREAS = [
    ("land_use:park", (196, 228, 170), "Park / green space (land use)"),
    ("land_use:forest", (140, 190, 120), "Forest (land use)"),
    ("land_use:built", (238, 232, 222), "Built-up block (land use)"),
    ("land_use:traffic", (225, 225, 225), "Traffic area (land use)"),
    ("water", (120, 170, 230), "Water"),
    ("footpath_area", (236, 226, 196), "Footpath area (ALKIS)"),
    ("sport_area", (170, 210, 160), "Sports ground"),
    ("carriageway", (95, 95, 100), "Carriageway"),
    ("bridge_area", (150, 130, 170), "Bridge / elevated (level +1)"),
    ("tram_track_bed", (150, 110, 70), "Tram track bed"),
    ("cycleway", (210, 120, 110), "Cycle path"),
    ("sidewalk", (185, 185, 185), "Sidewalk"),
    ("building_plot", None, "Building plot (shade = real height)"),
    ("roof", (200, 170, 210), "Roof / canopy (level +1)"),
    ("stairs_ramp", (230, 200, 90), "Stairs / ramp"),
    ("wall", (120, 60, 40), "Wall"),
    ("bridge_pier", (90, 70, 110), "Bridge pier"),
    ("monument", (150, 150, 160), "Monument / stele"),
    ("fountain_area", (100, 190, 240), "Fountain"),
    ("other_structure", (205, 185, 215), "Other structure"),
]
OUTLINED = [("tunnel_area", (160, 0, 160), "Tunnel / underpass (below ground, outline)")]
LINES = [
    ("path", (255, 255, 255), 1, "Footpath"),
    ("steps", (255, 200, 0), 1, "Steps"),
    ("curb", (40, 40, 40), 1, "Curb"),
    ("waterway_line", (60, 120, 200), 1, "Waterway"),
    ("barrier_line", (120, 60, 40), 1, "Fence / wall"),
    ("platform", (255, 140, 0), 3, "Platform"),
    ("rail_line", (0, 0, 0), 2, "Railway"),
    ("sbahn_line", (0, 140, 60), 3, "S-Bahn"),
    ("tram_line", (220, 30, 30), 2, "Tram"),
    ("subway_line", (30, 60, 200), 3, "U-Bahn (dashed = tunnel)"),
    ("road_structure", (160, 0, 160), 3, "Road tunnel / structure"),
]
POINTS = [
    ("park_tree", (30, 120, 30), 2, "Park tree"),
    ("street_tree", (0, 170, 0), 2, "Street tree"),
    ("street_lamp", (255, 220, 0), 1, "Street lamp"),
    ("traffic_sign", (0, 90, 255), 1, "Traffic sign"),
    ("traffic_signals", (255, 0, 0), 2, "Traffic light"),
    ("crossing", (255, 255, 255), 1, "Crossing"),
    ("bus_stop", (255, 120, 0), 3, "Bus stop"),
    ("tram_stop", (200, 0, 0), 3, "Tram stop"),
    ("subway_entrance", (0, 40, 220), 4, "U-Bahn entrance"),
    ("station", (0, 0, 0), 5, "Station"),
    ("fire_hydrant", (255, 0, 150), 1, "Hydrant"),
    ("bench", (140, 90, 40), 1, "Bench"),
    ("waste_basket", (90, 90, 90), 1, "Waste basket"),
    ("advertising", (255, 0, 255), 2, "Advertising column"),
]
OTHER_POINT = ((60, 60, 60), 1, "Other street furniture")


def height_colour(h):
    try:
        h = float(h)
    except (TypeError, ValueError):
        return (230, 180, 150)
    t = max(0.0, min(1.0, h / 40.0))
    return (int(245 - 120 * t), int(215 - 140 * t), int(170 - 110 * t))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("info_dir")
    ap.add_argument("--ppm", type=float, default=1.0)
    ap.add_argument("--crop", nargs=4, type=float)
    ap.add_argument("--name", default="")
    a = ap.parse_args()
    con = sqlite3.connect(os.path.join(a.info_dir, "info.sqlite"))
    bbox = a.crop or json.loads(con.execute("SELECT value FROM meta WHERE key='bbox'").fetchone()[0])
    w, s, e, n = bbox
    view = box(w, s, e, n)
    W, H = int((e - w) * a.ppm), int((n - s) * a.ppm)
    legend_w = 300
    img = Image.new("RGB", (W + legend_w, max(H, 900)), (250, 250, 250))
    d = ImageDraw.Draw(img)

    def px(x, y):
        return ((x - w) * a.ppm, (n - y) * a.ppm)

    def rows(layer):
        for (blob, props) in con.execute(
                "SELECT wkb, props FROM features WHERE layer=? AND maxx>=? AND minx<=? AND maxy>=? AND miny<=?",
                (layer, w, e, s, n)):
            yield wkb.loads(blob), json.loads(props)

    def polys(g):
        return list(g.geoms) if hasattr(g, "geoms") else [g]

    def draw_area(g, fill, outline=None):
        for p in polys(g.intersection(view)):
            if p.geom_type != "Polygon" or p.is_empty:
                continue
            d.polygon([px(x, y) for x, y in p.exterior.coords], fill=fill, outline=outline)
            for r in p.interiors:
                d.polygon([px(x, y) for x, y in r.coords], fill=(238, 232, 222))

    def draw_line(g, colour, width, dashed=False):
        for l in polys(g.intersection(view)):
            if l.geom_type != "LineString" or l.is_empty:
                continue
            pts = [px(x, y) for x, y in l.coords]
            if not dashed:
                d.line(pts, fill=colour, width=width)
                continue
            # dashes along the line
            seg_len, on = 6.0, True
            for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
                length = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
                k = 0.0
                while k < length:
                    k1 = min(length, k + seg_len)
                    if on:
                        d.line([(x0 + (x1 - x0) * k / length, y0 + (y1 - y0) * k / length),
                                (x0 + (x1 - x0) * k1 / length, y0 + (y1 - y0) * k1 / length)], fill=colour, width=width)
                    on = not on
                    k = k1

    for key, colour, label in AREAS:
        layer, _, cat = key.partition(":")
        for g, props in rows(layer):
            if cat and props.get("category") != cat:
                continue
            if layer == "building_plot":
                draw_area(g, height_colour(props.get("height_m")), outline=(110, 80, 60))
            else:
                draw_area(g, colour)
    for layer, colour, label in OUTLINED:
        for g, props in rows(layer):
            for p in polys(g.intersection(view)):
                if p.geom_type == "Polygon" and not p.is_empty:
                    draw_line(p.exterior, colour, 2, dashed=True)
    for layer, colour, width, label in LINES:
        for g, props in rows(layer):
            tunnel = props.get("tunnel") in ("yes", "building_passage") or str(props.get("layer", "0")).startswith("-")
            draw_line(g, colour, max(1, int(width * max(1.0, a.ppm / 1.5))), dashed=tunnel)
    known = {p[0] for p in POINTS}
    others = [r[0] for r in con.execute("SELECT DISTINCT layer FROM features WHERE kind='point'") if r[0] not in known
              and r[0] not in ("clearance",)]
    for layer, colour, r, label in [(o, *OTHER_POINT) for o in others] + POINTS:
        rr = r * max(1.0, a.ppm / 1.5)
        for g, props in rows(layer):
            x, y = px(g.x, g.y)
            if layer == "subway_entrance":
                d.rectangle([x - rr, y - rr, x + rr, y + rr], fill=colour, outline=(255, 255, 255))
            else:
                d.ellipse([x - rr, y - rr, x + rr, y + rr], fill=colour)

    # resolved conflicts: green rings (position after the rule), open conflicts: red rings
    for (blob,) in con.execute("SELECT f.wkb FROM resolutions r JOIN features f ON f.id = r.feature"):
        c = wkb.loads(blob).centroid
        if view.contains(c):
            x, y = px(c.x, c.y)
            d.ellipse([x - 6, y - 6, x + 6, y + 6], outline=(0, 160, 0), width=2)
    for (blob,) in con.execute("SELECT f.wkb FROM conflicts c JOIN features f ON f.id = c.feature_a"):
        g = wkb.loads(blob)
        c = g.centroid
        if view.contains(c):
            x, y = px(c.x, c.y)
            d.ellipse([x - 7, y - 7, x + 7, y + 7], outline=(255, 0, 0), width=2)

    # legend
    font = ImageFont.load_default()
    x0, y = W + 12, 10
    d.text((x0, y), "Riffy Berlin - information layer", fill=(0, 0, 0), font=font); y += 16
    d.text((x0, y), f"{int(e - w)} x {int(n - s)} m, UTM33 {int(w)} {int(s)}", fill=(80, 80, 80), font=font); y += 20
    for key, colour, label in AREAS:
        d.rectangle([x0, y, x0 + 16, y + 10], fill=colour or height_colour(20), outline=(0, 0, 0))
        d.text((x0 + 24, y - 1), label, fill=(0, 0, 0), font=font); y += 15
    for layer, colour, label in OUTLINED:
        d.rectangle([x0, y, x0 + 16, y + 10], outline=colour, width=2)
        d.text((x0 + 24, y - 1), label, fill=(0, 0, 0), font=font); y += 15
    y += 6
    for layer, colour, width, label in LINES:
        d.line([(x0, y + 5), (x0 + 16, y + 5)], fill=colour, width=width)
        d.text((x0 + 24, y - 1), label, fill=(0, 0, 0), font=font); y += 15
    y += 6
    for layer, colour, r, label in POINTS + [("other", *OTHER_POINT)]:
        d.ellipse([x0 + 4, y + 1, x0 + 12, y + 9], fill=colour, outline=(0, 0, 0))
        d.text((x0 + 24, y - 1), label, fill=(0, 0, 0), font=font); y += 15
    y += 6
    d.ellipse([x0 + 1, y - 1, x0 + 15, y + 13], outline=(255, 0, 0), width=2)
    d.text((x0 + 24, y), "Open data conflict", fill=(0, 0, 0), font=font); y += 18
    d.ellipse([x0 + 1, y - 1, x0 + 15, y + 13], outline=(0, 160, 0), width=2)
    d.text((x0 + 24, y), "Conflict resolved by rule", fill=(0, 0, 0), font=font); y += 20
    # scale bar 100 m
    bar = 100 * a.ppm
    d.line([(x0, y + 8), (x0 + bar, y + 8)], fill=(0, 0, 0), width=3)
    d.text((x0, y + 12), "100 m", fill=(0, 0, 0), font=font)

    out = os.path.join(a.info_dir, f"map-{a.name}.png" if a.name else "map.png")
    img.save(out)
    print(out, img.size)


if __name__ == "__main__":
    main()
