#!/usr/bin/env python3
"""Real 3D models on the data points of a pilot area (vanilla DayZ models, see asset_map.py).

  place_assets.py --info info.sqlite --wrp WRP_IN --bounds asset-bounds.json --bbox W S E N --out OUT.wrp

asset-bounds.json: model -> [minx, miny, minz, maxx, maxy, maxz] in model space, measured in the game
(ClippingInfo, origin = model origin). The model is lifted by -miny so its lowest point sits on the terrain.
Trees: scaled to the cadastre height (baumhoehe), 0.4..1.8 of the model height. Writes OUT.wrp and OUT.json (report).
"""

import argparse
import json
import math
import sqlite3
import sys
from collections import Counter
from pathlib import Path

from shapely import wkb
from shapely.geometry import Point, box
from shapely.ops import nearest_points, unary_union
from shapely.strtree import STRtree

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "footprint_fit"))
from asset_map import KIT, LAMP_MAIN, LAMP_SIDE, MAIN_CLASSES, POINT_MODELS, sign_model, tree_model  # noqa: E402
from contact_markers import ground  # noqa: E402
from fit import read_wrp, write_wrp  # noqa: E402

ORIGIN = (368000.0, 5796000.0)
DRIVEN = ("carriageway", "cycleway", "tram_track_bed")
MARGIN = {"traffic_signals": 0.5, "street_lamp": 0.6}     # default clearance from driven surfaces
# yaw_to_road turns the model front (+z) towards the road centre. Right-hand traffic: a plate standing at the curb is
# read by drivers approaching with the curb on their right, so it faces 90 deg left of the road direction.
FACE_TRAFFIC = -math.pi / 2
YAW_FIX = {"bus_stop": FACE_TRAFFIC, "tram_stop": FACE_TRAFFIC, "traffic_sign": FACE_TRAFFIC,
           "waste_basket": math.pi}          # throw-in opening towards the sidewalk, post on the road side
SKIP_SUPPORT = {"street_lamp": {"ground", "wall_mounted", "ceiling", "pedestal"},   # floor/wall lights are no masts
                "bench": {"wall_mounted"}}
TREE_SINK = 0.9                           # model metres of root flare pushed below ground (times scale)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--info", required=True); ap.add_argument("--wrp", required=True)
    ap.add_argument("--bounds", required=True); ap.add_argument("--bbox", nargs=4, type=float, required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    bounds = json.loads(Path(a.bounds).read_text(encoding="utf-8-sig"))
    W, S, E, N = a.bbox
    area = box(W, S, E, N)
    gx0, gz0, gx1, gz1 = W - ORIGIN[0], S - ORIGIN[1], E - ORIGIN[0], N - ORIGIN[1]
    sectors = [f"{sx:03d}_{sz:03d}" for sx in range(int(gx0 // 1000), int(gx1 // 1000) + 1)
               for sz in range(int(gz0 // 1000), int(gz1 // 1000) + 1)]
    sec = "sector IN (" + ",".join(f"'{q}'" for q in sectors) + ")"
    con = sqlite3.connect(f"file:{a.info}?mode=ro", uri=True)
    prefix, heights, head, objects, tail = read_wrp(Path(a.wrp))

    def lines_of(layers):
        ls = [wkb.loads(b) for (b,) in con.execute(
            f"SELECT wkb FROM features WHERE {sec} AND layer IN ({','.join(repr(x) for x in layers)})")]
        return ls, (STRtree(ls) if ls else None)
    roads, road_tree = lines_of(("road_centerline",))
    road_class = [json.loads(p or "{}").get("strassenklasse1") for (p,) in con.execute(
        f"SELECT props FROM features WHERE {sec} AND layer='road_centerline'")]

    def lamp_model(x, y):
        """whip mast along main roads (street class I-III within 18 m), gas lantern elsewhere"""
        if road_tree is None:
            return LAMP_SIDE
        i = road_tree.nearest(Point(x, y))
        return LAMP_MAIN if road_class[i] in MAIN_CLASSES and roads[i].distance(Point(x, y)) < 18 else LAMP_SIDE
    paths, path_tree = lines_of(("path", "curb", "road_centerline"))
    curbs, curb_tree = lines_of(("curb",))
    lanes, lane_tree = lines_of(DRIVEN)        # carriageway / cycleway / track bed polygons

    def on_lane(pt, margin):
        return lane_tree is not None and any(lanes[i].distance(pt) < margin for i in lane_tree.query(pt.buffer(margin)))

    def off_lane(x, y, margin):
        """move a point off carriageways, cycleways and track beds onto the nearest free ground (sidewalk side)"""
        pt = Point(x, y)
        for _ in range(4):
            if not on_lane(pt, margin):
                return pt.x, pt.y, True
            near = [lanes[i] for i in lane_tree.query(pt.buffer(30))]
            u = unary_union([g.buffer(margin) for g in near])
            q = nearest_points(u.boundary, pt)[0]
            dx, dy = q.x - pt.x, q.y - pt.y
            d = math.hypot(dx, dy) or 1.0
            pt = Point(q.x + dx / d * 0.05, q.y + dy / d * 0.05)
        return pt.x, pt.y, False

    def to_curb(x, y):
        """traffic signal nodes sit on the road centre line: put the pole on the nearest curb, sidewalk side"""
        if curb_tree is None:
            return x, y
        ln = curbs[curb_tree.nearest(Point(x, y))]
        q = ln.interpolate(ln.project(Point(x, y)))
        return q.x, q.y

    def yaw_to_road(x, y):
        """object front (+z) towards the nearest road centre line"""
        if road_tree is None:
            return 0.0
        ln = roads[road_tree.nearest(Point(x, y))]
        q = ln.interpolate(ln.project(Point(x, y)))
        return math.atan2(q.x - x, q.y - y)

    def yaw_along(x, y):
        """object long axis (x) along the nearest path / curb"""
        if path_tree is None:
            return 0.0
        ln = paths[path_tree.nearest(Point(x, y))]
        d = ln.project(Point(x, y))
        p0, p1 = ln.interpolate(max(d - 1, 0)), ln.interpolate(min(d + 1, ln.length))
        return math.atan2(p1.x - p0.x, p1.y - p0.y) - math.pi / 2

    moved, stuck, skipped, used = Counter(), Counter(), Counter(), Counter()
    next_id = max((v[12] for v, _ in objects), default=0) + 1
    placed, missing = Counter(), Counter()

    def put(model, x, y, yaw, scale=1.0, sink=0.0):
        nonlocal next_id
        bb = bounds.get(model)
        if bb is None and model.startswith(KIT):
            bb = [0.0] * 6                                   # kit models: origin at the foot
        if bb is None:
            missing[model] += 1
            return
        gx, gz = x - ORIGIN[0], y - ORIGIN[1]
        gy = ground(heights, gx, gz) - bb[1] * scale - sink * scale
        c, s = math.cos(yaw) * scale, math.sin(yaw) * scale
        objects.append(((c, 0.0, -s, 0.0, scale, 0.0, s, 0.0, c, gx, gy, gz, next_id, 0, 0), model))
        next_id += 1

    def points(layer):
        for blob, p in con.execute(f"SELECT wkb, props FROM features WHERE {sec} AND layer=?", (layer,)):
            pt = wkb.loads(blob)
            if pt.geom_type == "Point" and area.contains(pt):
                yield pt, json.loads(p) if p else {}

    def spot(layer, x, y):
        if layer == "traffic_signals":
            x, y = to_curb(x, y)
        nx, ny, ok = off_lane(x, y, MARGIN.get(layer, 0.9))
        if (nx, ny) != (x, y) or layer == "traffic_signals":
            moved[layer] += 1
        if not ok:
            stuck[layer] += 1
        return nx, ny

    for layer, (model, orient) in POINT_MODELS.items():
        for pt, props in points(layer):
            if props.get("support") in SKIP_SUPPORT.get(layer, ()):
                skipped[layer] += 1
                continue
            x, y = spot(layer, pt.x, pt.y)
            yaw = yaw_to_road(x, y) if orient == "road" else yaw_along(x, y) if orient == "line" else 0.0
            mdl = lamp_model(x, y) if model == "lamp" else model
            put(mdl, x, y, yaw + YAW_FIX.get(layer, 0.0)); placed[layer] += 1; used[mdl] += 1
    for pt, props in points("traffic_sign"):
        mdl = sign_model(props)
        if mdl is None:
            skipped["traffic_sign_unknown_code"] += 1
            continue
        x, y = spot("traffic_sign", pt.x, pt.y)
        put(mdl, x, y, yaw_to_road(x, y) + YAW_FIX["traffic_sign"]); placed["traffic_sign"] += 1; used[mdl] += 1
    tree_scale = []
    for layer in ("street_tree", "park_tree"):
        for pt, props in points(layer):
            model = tree_model(props)
            bb = bounds.get(model)
            scale = 1.0
            try:
                h = float(props.get("baumhoehe"))
                if bb and h > 0:
                    scale = min(max(h / (bb[4] - bb[1]), 0.4), 1.8)
            except (TypeError, ValueError):
                pass
            tree_scale.append(scale)
            yaw = (hash((round(pt.x, 1), round(pt.y, 1))) % 360) * math.pi / 180     # varied but repeatable
            put(model, pt.x, pt.y, yaw, scale, TREE_SINK); placed[layer] += 1

    write_wrp(Path(a.out), prefix, heights, head, objects, tail)
    rep = {"placed": dict(placed), "moved_off_road": dict(moved), "still_on_road": dict(stuck), "skipped": dict(skipped), "models": {k.split("\\")[-1]: v for k, v in used.items()}, "total": sum(placed.values()), "missing_bounds": dict(missing),
           "tree_scale_min_mean_max": [round(min(tree_scale), 2), round(sum(tree_scale) / len(tree_scale), 2),
                                       round(max(tree_scale), 2)] if tree_scale else None}
    Path(a.out).with_suffix(".json").write_text(json.dumps(rep, indent=1))
    print(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
