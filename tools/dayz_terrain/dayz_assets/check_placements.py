#!/usr/bin/env python3
"""Check Riffy placements against official CityGML footprints, terrain and mapped water."""

import argparse
import json
import math
from pathlib import Path
import sys

from osgeo import gdal, ogr

from citygml import buildings, geographic_tiles, ground_polygons, rings


SPAWN_HALF_SIDE = 8.0
BUILDING_CLEARANCE = 1.0
WATER_CLEARANCE = 3.0
COVER_RADIUS = {"Land_Container_1Mo": 4.0, "Land_Wreck_Lada_Green": 3.0,
                "Land_Wreck_S1023_Blue": 3.0}


def polygon(ring_points):
    shape = ogr.Geometry(ogr.wkbPolygon)
    for points in ring_points:
        ring = ogr.Geometry(ogr.wkbLinearRing)
        for x, y, *_ in points:
            ring.AddPoint_2D(x, y)
        ring.CloseRings()
        shape.AddGeometry(ring)
    return shape


def rectangle(x, z, half_side):
    return polygon([[(x - half_side, z - half_side), (x + half_side, z - half_side),
                     (x + half_side, z + half_side), (x - half_side, z + half_side)]])


def point(easting, northing):
    p = ogr.Geometry(ogr.wkbPoint)
    p.AddPoint_2D(easting, northing)
    return p


def reference_footprints(manifest, cache, xz_bounds):
    west, south, east, north = xz_bounds
    # Buildings near tile edges may be assigned to an adjacent archive.
    bounds = (west - 100, south - 100, east + 100, north + 100)
    tile_files = list(geographic_tiles(manifest, cache, bounds))
    if not tile_files:
        raise ValueError("The LoD2 manifest does not cover the arena")
    footprints = []
    for path in tile_files:
        for building in buildings(path):
            for ground in ground_polygons(building):
                points = list(rings(ground))
                if not points:
                    continue
                x, z, _ = zip(*points[0])
                if max(x) < west or min(x) > east or max(z) < south or min(z) > north:
                    continue
                shape = polygon(points)
                footprints.append(shape if shape.IsValid() else shape.MakeValid())
    if not footprints:
        raise ValueError("No official building footprints found around the arena")
    return footprints, [path.stem for path in tile_files]


def mapped_water(path, bounds):
    osm = ogr.Open(str(path))
    layer = osm.GetLayerByName("multipolygons")
    conditions = "natural IN ('water','bay') OR landuse = 'reservoir'"
    if layer.FindFieldIndex("waterway", True) >= 0:
        conditions += " OR waterway = 'riverbank'"
    layer.SetSpatialFilterRect(*bounds)
    layer.SetAttributeFilter(conditions)
    polygons = []
    for feature in layer:
        geometry = feature.GetGeometryRef()
        if geometry:
            polygons.append(geometry.Clone())
    if not polygons:
        raise ValueError("No mapped water found around the arena")
    return polygons


class Terrain:
    def __init__(self, path):
        source = gdal.Open(str(path))
        spatial_reference = source.GetSpatialRef()
        if spatial_reference is None or spatial_reference.GetAuthorityCode(None) != "25833":
            raise ValueError("Expected an EPSG:25833 terrain raster")
        self.inverse = gdal.InvGeoTransform(source.GetGeoTransform())
        self.heights = source.ReadAsArray()
        self.nodata = source.GetRasterBand(1).GetNoDataValue()

    def height(self, east, north):
        column, row = gdal.ApplyGeoTransform(self.inverse, east, north)
        # GDAL's geotransform references the corner, whereas the sample is centered.
        column, row = column - 0.5, row - 0.5
        x, y = math.floor(column), math.floor(row)
        if not (0 <= x < self.heights.shape[1] - 1 and 0 <= y < self.heights.shape[0] - 1):
            raise ValueError("Placement is outside the DEM")
        corners = self.heights[y:y + 2, x:x + 2]
        if any(not math.isfinite(float(value)) or value == self.nodata for value in corners.flat):
            raise ValueError("Placement crosses a DEM gap")
        dx, dy = column - x, row - y
        return float(corners[0, 0] * (1 - dx) * (1 - dy) + corners[0, 1] * dx * (1 - dy)
                     + corners[1, 0] * (1 - dx) * dy + corners[1, 1] * dx * dy)

    def slope(self, east, north):
        step = 1
        east_grade = (self.height(east + step, north) - self.height(east - step, north)) / (step * 2)
        north_grade = (self.height(east, north + step) - self.height(east, north - step)) / (step * 2)
        return math.hypot(east_grade, north_grade)


def nearby_clearance(geometry, references):
    x0, x1, z0, z1 = geometry.GetEnvelope()
    distance = 80.0
    for shape in references:
        a, b, c, d = shape.GetEnvelope()
        if a <= x1 + distance and b >= x0 - distance and c <= z1 + distance and d >= z0 - distance:
            distance = min(distance, geometry.Distance(shape))
    return distance


def check(profile, economy, manifest, cache, dem, osm):
    origin_e, origin_n = economy["terrainOrigin"]
    if manifest["crs"] != "EPSG:25833" or [origin_e, origin_n] != manifest["dayzOrigin"]:
        raise ValueError("The Riffy economy and LoD2 manifest use different frames")
    anchors = [("spawn", str(index), x, z, SPAWN_HALF_SIDE)
               for index, (x, z) in enumerate(economy["spawnBubbles"], 1)]
    for sector in profile["sectors"]:
        sx, sz = sector["center"]
        anchors.append(("sector", sector["name"], sx, sz, 2.0))
        for name, dx, dz, _ in sector["cover"]:
            anchors.append(("cover", sector["name"] + " / " + name,
                            sx + dx, sz + dz, COVER_RADIUS[name]))
    x_values = [origin_e + record[2] for record in anchors]
    z_values = [origin_n + record[3] for record in anchors]
    bounds = (min(x_values) - 100, min(z_values) - 100, max(x_values) + 100, max(z_values) + 100)
    footprints, archives = reference_footprints(manifest, cache, bounds)
    water = mapped_water(osm, bounds)
    terrain = Terrain(dem)
    rows = []
    for kind, name, x, z, radius in anchors:
        e, n = origin_e + x, origin_n + z
        shape = rectangle(e, n, radius) if kind == "spawn" else point(e, n).Buffer(radius, 12)
        building_gap = nearby_clearance(shape, footprints)
        water_gap = nearby_clearance(shape, water)
        steps = math.ceil(radius)
        grade = max(terrain.slope(e + dx, n + dz)
                    for dx in range(-steps, steps + 1) for dz in range(-steps, steps + 1)
                    if kind == "spawn" or math.hypot(dx, dz) <= radius)
        rows.append({
            "kind": kind, "name": name, "dayzXZ": [x, z],
            "elevationMetres": round(terrain.height(e, n), 3),
            "buildingClearanceMetres": round(building_gap, 3),
            "waterClearanceMetres": round(water_gap, 3),
            "maximumSampledGrade": round(grade, 3),
            "passed": building_gap >= BUILDING_CLEARANCE and water_gap >= WATER_CLEARANCE and grade < 0.4,
        })
    return {
        "test": "official CityGML, terrain raster and mapped water",
        "passed": all(row["passed"] for row in rows),
        "archives": archives, "officialFootprintPolygons": len(footprints),
        "waterPolygons": len(water), "placements": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("profile", "economy", "lod2-manifest", "citygml-cache", "dem", "osm", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    gdal.UseExceptions()
    ogr.UseExceptions()
    report = check(json.loads(args.profile.read_text(encoding="utf-8")),
                   json.loads(args.economy.read_text(encoding="utf-8")),
                   json.loads(args.lod2_manifest.read_text(encoding="utf-8")),
                   args.citygml_cache, args.dem, args.osm)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    failures = [row for row in report["placements"] if not row["passed"]]
    print(f"{len(report['placements']) - len(failures)}/{len(report['placements'])} placements clear")
    for row in failures:
        print(f"{row['kind']} {row['name']} {row['dayzXZ']}: "
              f"buildings {row['buildingClearanceMetres']} m, water {row['waterClearanceMetres']} m, "
              f"grade {row['maximumSampledGrade']:.1%}", file=sys.stderr)
    return bool(failures)


if __name__ == "__main__":
    sys.exit(main())
