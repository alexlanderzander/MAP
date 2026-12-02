#!/usr/bin/env python3
"""Build a playable Spree surface and a modelled bed from the Monbijou pilot."""

import argparse
import json
import math
from pathlib import Path

import mapbox_earcut
import numpy as np
from osgeo import ogr


WEST, NORTH = -23500, -24652
SIZE, CELL = 4096, 12
TB_ORIGIN_X, DAYZ_NORTH = 223500, 24500
# Approaches chosen against the terrain and both building collision layers.
# Each pair runs from a dry promenade to a submerged foot in local metres.
RAMPS = [
    ((-305.4182, 160.8567), (-310.0681, 184.1063)),
    ((-315.8123, 212.8275), (-311.7822, 192.6766)),
]
MIDSTREAM = (-311.1056, 189.2936)


def point(x, z):
    p = ogr.Geometry(ogr.wkbPoint)
    p.AddPoint_2D(x, z)
    return p


def local(tbx, tbn):
    return round(tbx - TB_ORIGIN_X, 4), round(DAYZ_NORTH - tbn, 4)


def render_polygons(shapefile):
    source = ogr.Open(str(shapefile))
    polygons = []
    envelope = ogr.Geometry(ogr.wkbMultiPolygon)
    for feature in source.GetLayer():
        original = feature.GetGeometryRef()
        pieces = list(original) if original.GetGeometryName() == "MULTIPOLYGON" else [original]
        for piece in pieces:
            polygon = ogr.Geometry(ogr.wkbPolygon)
            rings = []
            for source_ring in piece:
                ring = [local(x, y) for x, y, *_ in source_ring.GetPoints()]
                if ring[0] == ring[-1]:
                    ring.pop()
                if len(ring) < 3:
                    raise ValueError("Degenerate river boundary")
                rings.append(ring)
                target = ogr.Geometry(ogr.wkbLinearRing)
                for x, z in ring:
                    target.AddPoint_2D(x, z)
                target.CloseRings()
                polygon.AddGeometry(target)
            if not polygon.IsValid():
                raise ValueError("Invalid river water polygon")
            envelope.AddGeometry(polygon)
            flattened = np.asarray([p for ring in rings for p in ring], dtype=np.float64)
            stops = np.cumsum([len(ring) for ring in rings], dtype=np.uint32)
            triangles = mapbox_earcut.triangulate_float64(flattened, stops)
            if not len(triangles):
                raise ValueError("Could not triangulate the water surface")
            polygons.append({"rings": rings, "triangles": triangles.tolist()})
    return polygons, envelope.UnionCascaded()


def bed_vertices(water, height):
    left, right, top, bottom = water.GetEnvelope()
    boundary = water.Boundary()
    x0, x1 = max(0, math.floor((left - WEST) / CELL)), min(SIZE, math.ceil((right - WEST) / CELL))
    z0, z1 = max(0, math.floor((top - NORTH) / CELL)), min(SIZE, math.ceil((bottom - NORTH) / CELL))
    samples = []
    for j in range(z0, z1 + 1):
        for i in range(x0, x1 + 1):
            p = point(WEST + i * CELL, NORTH + j * CELL)
            if water.Contains(p):
                meters = min(1.0, p.Distance(boundary) / 6.0)
                modeled_depth = 0.3 + 2.8 * (meters * (2 - meters))
                samples.append([i, j, round(height - modeled_depth, 2)])
    if not samples:
        raise ValueError("The reach does not contain any terrain vertices")
    return samples


def export(source):
    meta = json.loads((source / "spree-manifest.json").read_text(encoding="utf-8"))
    if meta["world"] != "berlinfull" or meta["sourceCrs"] != "EPSG:25833":
        raise ValueError("Expected the BerlinFull Spree pilot")
    height = float(meta["stageReference"]["metresNHN"])
    meshes, water = render_polygons(source / "terrain_builder/spree_area.shp")
    ramps = []
    for start, finish in RAMPS:
        if water.Intersects(point(*start)) or not water.Contains(point(*finish)):
            raise ValueError("A ramp must connect mapped dry land with the river")
        ramps.append({"bank": start, "wet": finish})
    if not water.Contains(point(*MIDSTREAM)):
        raise ValueError("The swim check must be within the mapped channel")
    x0, x1, z0, z1 = water.GetEnvelope()
    return {
        "schema": 1, "origin": [391500, 5820500], "crs": "EPSG:25833",
        "width": 49152, "bounds": [x0, z0, x1, z1],
        "surfaceMetres": height, "reachMetres": meta["lengthMetres"],
        "stageReference": meta["stageReference"], "osmAttribution": meta["osmAttribution"],
        "areaOsmIds": meta["areaOsmIds"], "polygons": meshes,
        "bed": bed_vertices(water, height),
        "bedNote": "Modelled game depths. No surveyed riverbed was available.",
        "ramps": ramps, "testPoint": MIDSTREAM,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    ogr.UseExceptions()
    data = export(args.source)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"Spree reach {data['reachMetres']:.2f} m with {len(data['bed'])} modelled bed vertices and two shore ramps.")
