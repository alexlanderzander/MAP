#!/usr/bin/env python3
"""Build the Berlin information layer for an area: every known feature as data (type, exact position, size),
before any game asset is placed. All later layers (ground, streets, buildings, trees, props) read from it.

  build_info_layer.py INVENTORY_DIR OSM_JSON OUT_DIR --bbox W S E N

INVENTORY_DIR  staging/whole-city-source-inventory (official Berlin open data, GeoJSON pages, EPSG:25833)
OSM_JSON       Overpass JSON ("out body geom") for the same area
Writes OUT_DIR/info.sqlite (features + conflicts), info.geojson, summary.json.
Coordinates are UTM 33N (EPSG:25833); game coordinates = UTM - (368000, 5796000).
"""

import argparse
import glob
import json
import os
import sqlite3
from collections import Counter, defaultdict

from pyproj import Transformer
from shapely import wkb
from shapely.geometry import LineString, Point, Polygon, box, mapping, shape
from shapely.ops import unary_union
from shapely.strtree import STRtree

ORIGIN = (368000.0, 5796000.0)

# official datasets: folder -> (layer, kind)
OFFICIAL = {
    "water": ("water", "area"),
    "road_carriageways": ("carriageway", "area"),
    "road_sidewalks": ("sidewalk", "area"),
    "road_cycleways": ("cycleway", "area"),
    "road_tram_tracks": ("tram_track_bed", "area"),
    "buildings": ("building_plot", "area"),
    "bridge_areas": ("structure_area", "area"),   # split by structure_layer() into footpaths, tunnels, bridges, ...
    "urban_structure_2024": ("land_use", "area"),
    "roads": ("road_centerline", "line"),
    "road_curbs": ("curb", "line"),
    "bridge_edges": ("structure_edge", "line"),
    "structures": ("road_structure", "line"),
    "street_trees": ("street_tree", "point"),
    "park_trees": ("park_tree", "point"),
    "road_clearances": ("clearance", "point"),
}
HEIGHTS = "building_heights"

# official property names kept per layer (everything else is dropped to keep the layer readable)
KEEP = {
    "building_plot": ("uuid", "gfk", "bezgfk", "aog", "aug", "nam", "ofl", "bezofl", "bezbat", "bezzus"),
    "carriageway": ("bezeichnun", "material", "nutzung"),
    "water": ("gewaessername", "name", "gew_name", "bezeichnung"),
    "land_use": ("grz_name", "egrz_name", "ststrname"),
    "road_centerline": ("strassenname", "strassenklasse", "strassenklasse1", "verkehrsrichtung"),
    "street_tree": ("art_dtsch", "art_bot", "gattung_deutsch", "pflanzjahr", "kronedurch", "stammumfg", "baumhoehe"),
    "park_tree": ("art_dtsch", "art_bot", "gattung_deutsch", "pflanzjahr", "kronedurch", "stammumfg", "baumhoehe"),
    "structure_area": ("bezbwf", "nam"),
    "structure_edge": ("bezbwf", "nam"),
    "road_structure": ("bauwerksart", "bauwerksname"),
    "clearance": ("hoehe",),
    "sidewalk": ("material",),
    "cycleway": ("material",),
}

# OSM point features: (tag, value or None for any) -> layer
OSM_POINTS = [
    (("railway", "subway_entrance"), "subway_entrance"),
    (("railway", "station"), "station"),
    (("railway", "halt"), "station"),
    (("railway", "tram_stop"), "tram_stop"),
    (("railway", "signal"), "rail_signal"),
    (("railway", "level_crossing"), "level_crossing"),
    (("highway", "bus_stop"), "bus_stop"),
    (("highway", "traffic_signals"), "traffic_signals"),
    (("highway", "street_lamp"), "street_lamp"),
    (("highway", "crossing"), "crossing"),
    (("highway", "stop"), "traffic_sign"),
    (("highway", "give_way"), "traffic_sign"),
    (("highway", "elevator"), "elevator"),
    (("traffic_sign", None), "traffic_sign"),
    (("emergency", "fire_hydrant"), "fire_hydrant"),
    (("amenity", "bench"), "bench"),
    (("amenity", "waste_basket"), "waste_basket"),
    (("amenity", "bicycle_parking"), "bicycle_parking"),
    (("amenity", "post_box"), "post_box"),
    (("amenity", "telephone"), "telephone"),
    (("amenity", "vending_machine"), "vending_machine"),
    (("amenity", "drinking_water"), "drinking_water"),
    (("amenity", "fountain"), "fountain"),
    (("amenity", "toilets"), "toilets"),
    (("amenity", "charging_station"), "charging_station"),
    (("amenity", "parking_entrance"), "parking_entrance"),
    (("man_made", "advertising"), "advertising"),
    (("advertising", None), "advertising"),
    (("man_made", "street_cabinet"), "street_cabinet"),
    (("man_made", "flagpole"), "flagpole"),
    (("man_made", "surveillance"), "surveillance"),
    (("man_made", "manhole"), "manhole"),
    (("tourism", "artwork"), "artwork"),
    (("tourism", "information"), "information"),
    (("historic", None), "historic"),
    (("barrier", None), "barrier_point"),
]
# OSM line features
OSM_LINES = [
    (("railway", "subway"), "subway_line"),
    (("railway", "light_rail"), "sbahn_line"),
    (("railway", "rail"), "rail_line"),
    (("railway", "tram"), "tram_line"),
    (("railway", "construction"), "rail_construction"),
    (("railway", "platform"), "platform"),
    (("public_transport", "platform"), "platform"),
    (("highway", "footway"), "path"),
    (("highway", "path"), "path"),
    (("highway", "pedestrian"), "path"),
    (("highway", "steps"), "steps"),
    (("highway", "cycleway"), "path"),
    (("highway", "corridor"), "indoor_corridor"),
    (("barrier", None), "barrier_line"),
    (("waterway", None), "waterway_line"),
]
OSM_KEEP = ("name", "ref", "traffic_sign", "tunnel", "layer", "level", "bridge", "location", "operator", "network",
            "barrier", "historic", "height", "lamp_type", "support", "shelter", "bench", "wheelchair", "covered",
            "indoor", "railway", "highway", "colour", "line", "route_ref", "direction")

# conflict rules: (layer a, layer b, minimum overlap m² for areas or 0 for "point inside area", note)
CONFLICTS = [
    ("building_plot", "carriageway", 2.0, "building plot overlaps a carriageway"),
    ("building_plot", "water", 2.0, "building plot overlaps water"),
    ("building_plot", "tram_track_bed", 2.0, "building plot overlaps a tram track bed"),
    ("street_tree", "building_plot", 0, "street tree stands inside a building plot"),
    ("street_tree", "carriageway", 0, "street tree stands on a carriageway"),
    ("park_tree", "building_plot", 0, "park tree stands inside a building plot"),
    ("park_tree", "water", 0, "park tree stands in water"),
    ("street_lamp", "building_plot", 0, "street lamp inside a building plot"),
    ("traffic_signals", "building_plot", 0, "traffic light inside a building plot"),
    ("traffic_sign", "building_plot", 0, "traffic sign inside a building plot"),
    ("fire_hydrant", "building_plot", 0, "hydrant inside a building plot"),
    ("bench", "carriageway", 0, "bench on a carriageway"),
]


def structure_layer(props):
    """ALKIS 'Bauwerke' mix very different things: split them so nothing underground is treated as surface.
    Returns (layer, level): level -1 = below ground, 0 = on the ground, 1 = above ground (bridge, roof)."""
    cls, kind = props.get("bezeich") or "", (props.get("bezbwf") or "").lower()
    if cls == "AX_WegPfadSteig":
        return "footpath_area", 0
    if "tunnel" in kind or "durchlass" in kind or "unterführung" in kind:
        return "tunnel_area", -1
    if "pfeiler" in kind:
        return "bridge_pier", 0
    if "brücke" in kind or "hochbahn" in kind or "hochstraße" in kind or "steg" in kind:
        return "bridge_area", 1
    if "denkmal" in kind or "standbild" in kind:
        return "monument", 0
    if "überdachung" in kind or "carport" in kind:
        return "roof", 1
    if "mauer" in kind:
        return "wall", 0
    if "treppe" in kind or "rampe" in kind:
        return "stairs_ramp", 0
    if "brunnen" in kind:
        return "fountain_area", 0
    if any(k in kind for k in ("spielfeld", "bahn", "wiese", "tribüne", "sport")):
        return "sport_area", 0
    return "other_structure", 0


def parse_level(value):
    """First number of an OSM level/layer value ('-2', '0;1', '1.5') or None."""
    if value in (None, ""):
        return None
    for part in str(value).replace(",", ";").split(";"):
        try:
            return float(part.strip())
        except ValueError:
            continue
    return None


def level_of(layer, props):
    """-1 below ground, 0 on the ground, 1 above ground (bridge deck, roof, upper floors over a passage)."""
    if "level" in props and layer in ("tunnel_area", "bridge_area", "roof", "footpath_area", "bridge_pier", "monument",
                                      "wall", "stairs_ramp", "fountain_area", "sport_area", "other_structure"):
        return props["level"]
    if layer == "building_plot":
        if "unter der erdoberfläche" in (props.get("bezofl") or "").lower():
            return -1
        part = (props.get("bezbat") or "").lower()
        if "durchfahrt" in part or "auskragend" in part:
            return 1
        return 0
    if props.get("tunnel") in ("yes", "building_passage", "culvert"):
        return -1
    if props.get("bridge") not in (None, "", "no"):
        return 1
    lv = parse_level(props.get("level"))
    if lv is None:
        lv = parse_level(props.get("layer"))
    if lv is None or lv == 0:
        return 0
    return -1 if lv < 0 else 1


def dedupe_buildings(feats):
    """ALKIS sometimes stores one building part twice (e.g. as 'lower part' and as 'passage over a road'):
    keep one, the more specific description wins."""
    seen, out, dropped = {}, [], 0
    for f in feats:
        if f[0] == "building_plot":
            key = f[4].wkb
            if key in seen:
                other = seen[key]
                if "durchfahrt" in (f[5].get("bezbat") or "").lower():
                    other[5].update({k: v for k, v in f[5].items() if v not in (None, "")})
                dropped += 1
                continue
            seen[key] = f
        out.append(f)
    print(f"duplicate building parts merged {dropped}", flush=True)
    return out


def find_conflicts(feats):
    """Rule pairs from CONFLICTS, checked only between features on the same level."""
    by_layer = defaultdict(list)
    for i, f in enumerate(feats):
        by_layer[f[0]].append(i)
    found = []
    for la, lb, min_area, note in CONFLICTS:
        if not by_layer[la] or not by_layer[lb]:
            continue
        idx_b = by_layer[lb]
        tree = STRtree([feats[i][4] for i in idx_b])
        for i in by_layer[la]:
            if feats[i][5].get("mount") == "wall" or feats[i][5].get("indoor"):
                continue   # resolved in place: belongs to the building
            ga, lva = feats[i][4], feats[i][5].get("level", 0)
            for j in tree.query(ga):
                fb = feats[idx_b[j]]
                if fb[5].get("level", 0) != lva:
                    continue
                if min_area == 0:
                    hit, amount = fb[4].contains(ga), 0.0
                else:
                    amount = ga.intersection(fb[4]).area
                    hit = amount >= min_area
                if hit:
                    found.append((i, idx_b[j], note, round(amount, 2)))
                    break
    return found


def snap_out(point, poly, gap=0.5):
    """Nearest position just outside a polygon."""
    from shapely.ops import nearest_points
    edge = nearest_points(poly.boundary, point)[0]
    dx, dy = edge.x - point.x, edge.y - point.y
    d = (dx * dx + dy * dy) ** 0.5
    if d < 1e-6:
        c = poly.centroid
        dx, dy = point.x - c.x, point.y - c.y
        d = (dx * dx + dy * dy) ** 0.5 or 1.0
    return Point(edge.x + dx / d * gap, edge.y + dy / d * gap)


def resolve(feats, found):
    """Apply one rule per conflict type; the original position or shape is kept in the props.
    Returns rows (feature, other, rule, detail) for the resolutions table."""
    rows = []
    ground_buildings = [f[4] for f in feats if f[0] == "building_plot" and f[5].get("level", 0) == 0]
    btree = STRtree(ground_buildings)

    def block_around(poly):
        """The building plus every ground-level building touching it, so a moved point cannot land in a neighbour."""
        near = [ground_buildings[k] for k in btree.query(poly.buffer(1.0))]
        return unary_union([poly] + near)

    for i, j, note, amount in found:
        fa, fb = feats[i], feats[j]
        la, lb, ga, gb = fa[0], fb[0], fa[4], fb[4]
        if fa[1] == "area":
            # official building outline wins over the older street survey / water outline: trim the other area
            fb[5].setdefault("trimmed_by", []).append(fa[3])
            fb[4] = gb.difference(ga)
            rows.append((i, j, f"trim_{lb}", f"{lb} trimmed by the building outline ({amount} m²)"))
            continue
        depth = gb.exterior.distance(ga) if gb.geom_type == "Polygon" else gb.boundary.distance(ga)
        if lb == "building_plot":
            if fa[5].get("support") == "wall_mounted" or (la == "street_lamp" and depth < 0.3):
                fa[5]["mount"] = "wall"
                rows.append((i, j, "wall_mounted", f"lamp on the facade ({depth:.2f} m inside the outline)"))
            elif la == "fire_hydrant" and depth >= 1.5:
                fa[5]["indoor"] = True
                rows.append((i, j, "indoor", f"indoor hydrant ({depth:.1f} m inside the building)"))
            else:
                fa[5].setdefault("orig_xy", [round(ga.x, 2), round(ga.y, 2)])
                block = block_around(gb)
                if block.geom_type != "Polygon":
                    block = max(block.geoms, key=lambda p: p.distance(ga) == 0)
                new = snap_out(ga, block)
                if ga.distance(new) > 3.0:
                    # deep inside a building complex (station hall, courtyard under a roof): it belongs indoors
                    fa[5]["indoor"] = True
                    rows.append((i, j, "indoor", f"inside a building complex, {ga.distance(new):.0f} m from the outside"))
                    continue
                fa[4] = new
                rows.append((i, j, "snap_out", f"moved {ga.distance(new):.1f} m out of the building block"))
        elif la == "street_tree" and lb == "carriageway":
            pit = ga.buffer(1.0)
            fb[4] = gb.difference(pit)
            fa[5]["tree_pit"] = True
            rows.append((i, j, "tree_pit", f"1 m tree pit cut out of the carriageway ({depth:.1f} m inside)"))
        elif lb == "water":
            fa[5]["orig_xy"] = [round(ga.x, 2), round(ga.y, 2)]
            fa[4] = snap_out(ga, gb, gap=0.3)
            fa[5]["bank_tree"] = True
            rows.append((i, j, "bank_snap", f"bank tree moved {depth + 0.3:.1f} m onto the bank"))
        elif lb == "carriageway":
            # street furniture where the 2014 street survey still says carriageway: the current OSM wins,
            # a pedestrian pad is reserved; flagged for a check against the 2026 aerial photo
            pad = ga.buffer(1.5)
            fb[4] = gb.difference(pad)
            fa[5]["check_aerial"] = True
            rows.append((i, j, "pedestrian_pad", f"1.5 m pedestrian pad cut out of the carriageway ({depth:.1f} m inside); check aerial"))
        else:
            rows.append((i, j, "unresolved", note))
    return rows


def clean_props(layer, props):
    keep = KEEP.get(layer)
    if keep is None:
        return {}
    return {k: props.get(k) for k in keep if props.get(k) not in (None, "")}


def load_official(inv, folder, area):
    """Yield (source_id, geometry, props) of every feature in a dataset folder whose bbox meets the area."""
    w, s, e, n = area.bounds
    for path in sorted(glob.glob(os.path.join(inv, folder, "*", "*.json"))):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        for feat in data.get("features", ()):
            b = feat.get("bbox")
            if b and (b[2] < w or b[0] > e or b[3] < s or b[1] > n):
                continue
            if not feat.get("geometry"):
                continue
            g = shape(feat["geometry"])
            if not g.is_valid:
                g = g.buffer(0)
            if g.is_empty or not g.intersects(area):
                continue
            yield str(feat.get("id")), g, feat.get("properties") or {}


def osm_layer(tags, table):
    for (k, v), layer in table:
        if k in tags and (v is None or tags[k] == v):
            return layer
    return None


def load_osm(path, area):
    to_utm = Transformer.from_crs("EPSG:4326", "EPSG:25833", always_xy=True)
    with open(path, encoding="utf-8") as f:
        elements = json.load(f)["elements"]
    for el in elements:
        tags = el.get("tags") or {}
        props = {k: tags[k] for k in OSM_KEEP if k in tags}
        sid = f"osm:{el['type']}/{el['id']}"
        if el["type"] == "node":
            layer = osm_layer(tags, OSM_POINTS)
            if layer:
                x, y = to_utm.transform(el["lon"], el["lat"])
                p = Point(x, y)
                if area.contains(p):
                    yield layer, "point", sid, p, props
        elif el["type"] == "way" and el.get("geometry"):
            layer = osm_layer(tags, OSM_LINES)
            if not layer:
                continue
            pts = [to_utm.transform(c["lon"], c["lat"]) for c in el["geometry"]]
            if len(pts) < 2:
                continue
            g = LineString(pts).intersection(area)
            if not g.is_empty:
                yield layer, "line", sid, g, props


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("inventory"); ap.add_argument("osm"); ap.add_argument("out")
    ap.add_argument("--bbox", nargs=4, type=float, required=True, metavar=("W", "S", "E", "N"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    area = box(*a.bbox)

    feats = []  # (layer, kind, source, source_id, geom, props)
    for folder, (layer, kind) in OFFICIAL.items():
        n0 = len(feats)
        for sid, g, props in load_official(a.inventory, folder, area):
            lay, extra = layer, {}
            if folder == "bridge_areas":
                lay, level = structure_layer(props)
                extra = {"level": level, "type": props.get("bezbwf") or props.get("bezart"), "nam": props.get("nam") or None}
            p = clean_props(lay, props)
            p.update({k: v for k, v in extra.items() if v not in (None, "")})
            feats.append((lay, kind, "berlin:" + folder, sid, g.intersection(area), p))
        print(f"{layer:18s} {len(feats) - n0:7d}  ({folder})", flush=True)

    # real building heights: join the height polygon with the largest overlap onto each plot
    heights = list(load_official(a.inventory, HEIGHTS, area))
    if heights:
        tree = STRtree([g for _, g, _ in heights])
        joined = 0
        for i, (layer, kind, src, sid, g, props) in enumerate(feats):
            if layer != "building_plot":
                continue
            best, best_a = None, 0.0
            for j in tree.query(g):
                ov = g.intersection(heights[j][1]).area
                if ov > best_a:
                    best, best_a = heights[j][2], ov
            if best and best_a >= 0.5 * g.area:
                props.update(height_m=best.get("hoehe"), floors=best.get("geschosse"), roof=best.get("dachart"))
                joined += 1
        print(f"building heights joined onto {joined} plots", flush=True)

    # land-use blocks get a simple category for later layers
    for layer, kind, src, sid, g, props in feats:
        if layer == "land_use":
            t = (props.get("egrz_name") or "").lower()
            props["category"] = ("forest" if "forest" in t or "wood" in t else
                                 "park" if "park" in t or "green" in t or "cemetery" in t or "allotment" in t else
                                 "water" if "water" in t else
                                 "traffic" if "traffic" in t or "road" in t or "railway" in t else "built")

    n0 = len(feats)
    for layer, kind, sid, g, props in load_osm(a.osm, area):
        feats.append((layer, kind, "osm", sid, g, props))
    print(f"osm features       {len(feats) - n0:7d}", flush=True)

    feats = [list(f) for f in feats]
    for f in feats:
        f[5]["level"] = level_of(f[0], f[5])
    feats = dedupe_buildings(feats)

    found = find_conflicts(feats)
    print(f"conflicts on the same level {len(found):4d}", flush=True)
    resolutions = []
    for _ in range(4):          # a feature can touch several others: repeat until nothing changes
        if not found:
            break
        resolutions += resolve(feats, found)
        found = find_conflicts(feats)
    print(f"resolved by rule            {len(resolutions):4d}", flush=True)
    conflicts = found
    print(f"open conflicts after rules  {len(conflicts):4d}", flush=True)

    # write sqlite + geojson
    db_path = os.path.join(a.out, "info.sqlite")
    if os.path.exists(db_path):
        os.remove(db_path)
    con = sqlite3.connect(db_path)
    con.executescript("""
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE features (id INTEGER PRIMARY KEY, layer TEXT, kind TEXT, source TEXT, source_id TEXT,
            name TEXT, props TEXT, minx REAL, miny REAL, maxx REAL, maxy REAL, area_m2 REAL, length_m REAL, wkb BLOB);
        CREATE INDEX features_layer ON features(layer);
        CREATE TABLE conflicts (id INTEGER PRIMARY KEY, feature_a INTEGER, feature_b INTEGER, note TEXT, overlap_m2 REAL);
        CREATE TABLE resolutions (id INTEGER PRIMARY KEY, feature INTEGER, other INTEGER, rule TEXT, detail TEXT);
    """)
    con.executemany("INSERT INTO resolutions (feature, other, rule, detail) VALUES (?,?,?,?)", resolutions)
    con.executemany("INSERT INTO meta VALUES (?, ?)", [("crs", "EPSG:25833"), ("game_origin", json.dumps(ORIGIN)),
                                                      ("bbox", json.dumps(a.bbox))])
    geo = []
    for i, (layer, kind, src, sid, g, props) in enumerate(feats):
        name = props.get("name") or props.get("strassenname") or props.get("nam") or props.get("art_dtsch")
        b = g.bounds
        con.execute("INSERT INTO features VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (i, layer, kind, src, sid, name, json.dumps(props, ensure_ascii=False), *b,
                     round(g.area, 2), round(g.length, 2), wkb.dumps(g)))
        geo.append({"type": "Feature", "id": i, "geometry": mapping(g),
                    "properties": {"layer": layer, "source": src, "source_id": sid, **props}})
    con.executemany("INSERT INTO conflicts (feature_a, feature_b, note, overlap_m2) VALUES (?,?,?,?)", conflicts)
    con.commit()
    con.close()
    with open(os.path.join(a.out, "info.geojson"), "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": "EPSG:25833"}},
                   "features": geo}, f, ensure_ascii=False)

    summary = {"bbox": a.bbox, "features": len(feats),
               "layers": dict(sorted(Counter(f[0] for f in feats).items())),
               "resolved": dict(Counter(r[2] for r in resolutions)),
               "open_conflicts": dict(Counter(c[2] for c in conflicts)),
               "levels": dict(Counter(str(f[5].get("level", 0)) for f in feats))}
    with open(os.path.join(a.out, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1, ensure_ascii=False)
    print(json.dumps(summary, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
