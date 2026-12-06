#!/usr/bin/env python3
"""File OpenStreetMap street furniture and rail lines into the sectors of the city information layer.

  add_osm_city.py BERLIN_OSM_PBF RAW_SQLITE [--sector 1000]

Uses the same tag tables as the pilot (build_info_layer.OSM_POINTS / OSM_LINES / OSM_KEEP): lamps, signs,
traffic lights, benches, hydrants, bins, stops, U-Bahn entrances ..., U-/S-Bahn, rail and tram lines, footpaths,
steps, fences, waterways. Rows go into RAW_SQLITE under folder 'osm' (old 'osm' rows are replaced);
build_city_info.py then resolves them against the official data per sector.
"""

import argparse
import json
import os
import sqlite3
import sys

import osmium
from pyproj import Transformer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_info_layer as bil  # noqa: E402

ORIGIN = bil.ORIGIN
TO_UTM = Transformer.from_crs("EPSG:4326", "EPSG:25833", always_xy=True)


class Handler(osmium.SimpleHandler):
    def __init__(self, con, size):
        super().__init__()
        self.con, self.size, self.rows, self.n = con, size, [], {"point": 0, "line": 0}

    def put(self, fid, layer, kind, coords, tags):
        props = {k: tags[k] for k in bil.OSM_KEEP if k in tags}
        props["_layer"], props["_kind"] = layer, kind
        geom = {"type": "Point", "coordinates": coords[0]} if kind == "point" else {"type": "LineString", "coordinates": coords}
        data = json.dumps({"id": fid, "geometry": geom, "properties": props}, ensure_ascii=False, separators=(",", ":"))
        xs, ys = [c[0] for c in coords], [c[1] for c in coords]
        for sx in range(int((min(xs) - ORIGIN[0]) // self.size), int((max(xs) - ORIGIN[0]) // self.size) + 1):
            for sz in range(int((min(ys) - ORIGIN[1]) // self.size), int((max(ys) - ORIGIN[1]) // self.size) + 1):
                self.rows.append(("osm", sx, sz, fid, data))
        self.n[kind] += 1
        if len(self.rows) > 50000:
            self.flush()

    def flush(self):
        self.con.executemany("INSERT INTO raw VALUES (?,?,?,?,?)", self.rows)
        self.con.commit()
        self.rows = []

    def node(self, n):
        tags = {t.k: t.v for t in n.tags}
        if not tags:
            return
        layer = bil.osm_layer(tags, bil.OSM_POINTS)
        if layer and n.location.valid():
            x, y = TO_UTM.transform(n.location.lon, n.location.lat)
            self.put(f"osm:node/{n.id}", layer, "point", [[round(x, 3), round(y, 3)]], tags)

    def way(self, w):
        tags = {t.k: t.v for t in w.tags}
        layer = bil.osm_layer(tags, bil.OSM_LINES)
        if not layer:
            return
        try:
            pts = [TO_UTM.transform(nd.lon, nd.lat) for nd in w.nodes]
        except osmium.InvalidLocationError:
            return
        if len(pts) >= 2:
            self.put(f"osm:way/{w.id}", layer, "line", [[round(x, 3), round(y, 3)] for x, y in pts], tags)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pbf"); ap.add_argument("raw")
    ap.add_argument("--sector", type=float, default=1000.0)
    a = ap.parse_args()
    con = sqlite3.connect(a.raw)
    con.execute("PRAGMA synchronous=OFF")
    con.execute("DELETE FROM raw WHERE folder='osm'")
    con.commit()
    h = Handler(con, a.sector)
    h.apply_file(a.pbf, locations=True)
    h.flush()
    print(f"osm points {h.n['point']}  lines {h.n['line']}")


if __name__ == "__main__":
    main()
