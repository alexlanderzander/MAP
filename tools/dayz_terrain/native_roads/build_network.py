#!/usr/bin/env python3
"""Export local-frame street centerlines and water references for Berlin DayZ."""

import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

import numpy as np
from osgeo import gdal, ogr

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build import ROOT, load_area, open_features, terrain_height


ROAD_TYPES = {
    "motorway": (1, 10.0), "trunk": (2, 9.0), "primary": (3, 8.0),
    "secondary": (4, 7.0), "tertiary": (5, 6.0), "unclassified": (6, 5.0),
    "residential": (6, 5.0), "living_street": (6, 4.5), "service": (7, 3.5),
    "track": (8, 3.0), "busway": (7, 3.5), "road": (7, 3.5),
}
for road_type in ("motorway", "trunk", "primary", "secondary", "tertiary"):
    ROAD_TYPES[road_type + "_link"] = ROAD_TYPES[road_type][0], 4.0

WATER_FILTER = (
    "natural IN ('water','bay') OR landuse = 'reservoir' "
    "OR COALESCE(other_tags, '') LIKE '%\"waterway\"=>\"riverbank\"%'"
)
WATER_CLASSES = ("river", "stream", "canal", "drain", "ditch", "tidal_channel")
NUMBER = re.compile(r"([0-9]+(?:[.,][0-9]+)?)\s*(?:m)?", re.ASCII)
HSTORE_PAIR = re.compile(r'"((?:[^"\\]|\\.)*)"=>(?:"((?:[^"\\]|\\.)*)"|NULL)')
FIND_ESCAPE = re.compile(r"\\(.)")
WATER_INDEX_CELL = 1000
SAMPLE_STEP = 12.0


def tags(value):
    return {FIND_ESCAPE.sub(r"\1", key): FIND_ESCAPE.sub(r"\1", item)
            for key, item in HSTORE_PAIR.findall(value or "")}


def marked(tag):
    return bool(tag and tag not in ("no", "false", "0"))


def road_width(road_type, properties):
    width = NUMBER.fullmatch(properties.get("width", "").strip())
    if width and 1 <= (meters := float(width.group(1).replace(",", "."))) <= 45:
        return round(meters, 2), "osm_width"
    lanes = properties.get("lanes", "")
    if len(lanes) <= 2 and lanes.isascii() and lanes.isdecimal() and 1 <= int(lanes) <= 12:
        return round(int(lanes) * 3.2, 2), "osm_lanes"
    return ROAD_TYPES[road_type][1], "road_class"


def structure_reason(properties):
    if marked(properties.get("bridge")):
        return "bridge"
    if marked(properties.get("tunnel")):
        return "tunnel"
    if marked(properties.get("covered")):
        return "covered"
    if marked(properties.get("ford")):
        return "ford"
    if properties.get("layer", "0") not in ("0", "+0", "-0"):
        return "other_level"
    return ""


def rectangle(bounds):
    west, south, east, north = bounds
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in ((west, south), (east, south), (east, north), (west, north), (west, south)):
        ring.AddPoint_2D(x, y)
    polygon = ogr.Geometry(ogr.wkbPolygon)
    polygon.AddGeometry(ring)
    return polygon


def geometry_parts(geometry, desired):
    if geometry is None or geometry.IsEmpty():
        return
    if ogr.GT_Flatten(geometry.GetGeometryType()) == desired:
        yield geometry
    elif geometry.GetGeometryName() in ("MULTILINESTRING", "MULTIPOLYGON", "GEOMETRYCOLLECTION"):
        for part in geometry:
            yield from geometry_parts(part, desired)


def clipped(geometry, bounds, mask):
    if geometry is None or geometry.IsEmpty():
        return None
    left, right, bottom, top = geometry.GetEnvelope()
    west, south, east, north = bounds
    if left >= west and right <= east and bottom >= south and top <= north:
        return geometry
    return geometry.Intersection(mask)


def shifted(geometry, east_delta, north_delta):
    clone = geometry.Clone()
    clone.FlattenTo2D()
    for part in (clone if clone.GetGeometryName() == "POLYGON" else [clone]):
        for index, (x, y) in enumerate(part.GetPoints()):
            part.SetPoint_2D(index, x + east_delta, y + north_delta)
    return clone


def terrain_sampler(path, area):
    dataset = gdal.Open(str(path))
    west, south, _, north = area["bbox"]
    step = area["cellMeters"]
    if not np.allclose(dataset.GetGeoTransform(), [west, step, 0, north, 0, -step], rtol=0, atol=1e-6):
        raise ValueError("DTM does not match the Berlin map frame")
    heights = dataset.ReadAsArray()
    if heights.shape != (area["terrainGrid"], area["terrainGrid"]) or not np.isfinite(heights).all():
        raise ValueError("Unexpected Berlin terrain grid")
    nodata = dataset.GetRasterBand(1).GetNoDataValue()
    if nodata is not None and np.any(heights == nodata):
        raise ValueError("Berlin terrain contains missing elevations")
    return lambda x, y: terrain_height(heights, area, x - west, y - south)


def elevation_profile(line, elevation):
    length = line.Length()
    segments = max(1, math.ceil(length / SAMPLE_STEP))
    steps = [elevation(*line.Value(length * i / segments).GetPoint_2D()) for i in range(segments + 1)]
    grade = max(abs(a - b) for a, b in zip(steps, steps[1:])) * 100 * segments / length
    return {"DTM_MIN": min(steps), "DTM_MAX": max(steps), "GRADE_PCT": grade}


def cells(geometry):
    west, east, south, north = geometry.GetEnvelope()
    return [(x, y) for x in range(math.floor(west / WATER_INDEX_CELL), math.floor(east / WATER_INDEX_CELL) + 1)
            for y in range(math.floor(south / WATER_INDEX_CELL), math.floor(north / WATER_INDEX_CELL) + 1)]


def crosses_water(line, water, index):
    candidates = {item for cell in cells(line) for item in index.get(cell, ())}
    for candidate in candidates:
        polygon, prepared = water[candidate]
        if prepared.Intersects(line):
            overlap = line.Intersection(polygon)
            if sum(part.Length() for part in geometry_parts(overlap, ogr.wkbLineString)) > 2.0:
                return True
    return False


def fields(layer, schema):
    for name, kind, width in schema:
        field = ogr.FieldDefn(name, kind)
        field.SetWidth(width)
        if kind == ogr.OFTReal:
            field.SetPrecision(2)
        layer.CreateField(field)


def write_feature(layer, geometry, payload, offset):
    feature = ogr.Feature(layer.GetLayerDefn())
    feature.SetGeometry(shifted(geometry, *offset))
    for field, value in payload.items():
        feature.SetField(field, value)
    layer.CreateFeature(feature)


BASE_FIELDS = [("OSM_ID", ogr.OFTString, 21), ("NAME", ogr.OFTString, 100)]
LINE_ELEV_FIELDS = [("DTM_MIN", ogr.OFTReal, 9), ("DTM_MAX", ogr.OFTReal, 9), ("GRADE_PCT", ogr.OFTReal, 12)]
ROAD_FIELDS = [("ID", ogr.OFTInteger, 3), ("ORDER", ogr.OFTInteger, 3), *BASE_FIELDS,
               ("HWY_CLASS", ogr.OFTString, 22), ("SURFACE", ogr.OFTString, 36),
               ("WIDTH_M", ogr.OFTReal, 7), ("WIDTH_SRC", ogr.OFTString, 10),
               ("REVIEW", ogr.OFTString, 24), *LINE_ELEV_FIELDS]


def strict_string(text, width):
    """Shapefile widths count encoded bytes, so keep Unicode at a character boundary."""
    return str(text or "").encode("utf-8")[:width].decode("utf-8", errors="ignore")


def base_payload(feature, osm_id_field):
    return {"OSM_ID": strict_string(feature.GetField(osm_id_field), 21),
            "NAME": strict_string(feature.GetField("name"), 100)}


def export_build(out, args, data_dir):
    area = load_area()
    bounds = area["bbox"]
    west, south, east, north = bounds
    offset = area["terrainBuilderOrigin"][0] - west, area["terrainBuilderOrigin"][1] - south
    mask = rectangle(bounds)
    pilot_bounds = json.loads((ROOT / "DataSources/hackescher_markt_area.json").read_text())["bbox"]
    pilot_mask = rectangle(pilot_bounds)
    osm = open_features(args.osm, data_dir)
    elevation = terrain_sampler(args.dtm, area)
    driver = ogr.GetDriverByName("ESRI Shapefile")
    output = driver.CreateDataSource(str(out))

    def layer(name, geometry_type, schema):
        result = output.CreateLayer(name, geom_type=geometry_type, options=["ENCODING=UTF-8"])
        fields(result, schema)
        return result

    surface = layer("roads_surface", ogr.wkbLineString, ROAD_FIELDS)
    review = layer("roads_review", ogr.wkbLineString, ROAD_FIELDS)
    pilot = layer("roads_mitte", ogr.wkbLineString, ROAD_FIELDS)
    areas = layer("water_areas", ogr.wkbPolygon, [*BASE_FIELDS, ("WATER_TYPE", ogr.OFTString, 32),
                                                  ("DTM_IN", ogr.OFTReal, 9)])
    waterways = layer("water_lines", ogr.wkbLineString, [*BASE_FIELDS, ("WATER_TYPE", ogr.OFTString, 32),
                                                         ("REVIEW", ogr.OFTString, 24), *LINE_ELEV_FIELDS])
    counters = Counter()
    by_type = Counter()
    review_reasons = Counter()
    width_sources = Counter()
    surface_km = review_km = 0.0
    polygon_source = osm.GetLayerByName("multipolygons")
    polygon_source.SetSpatialFilterRect(*bounds)
    polygon_source.SetAttributeFilter(WATER_FILTER)
    water, water_index = [], defaultdict(list)
    for feature in polygon_source:
        source = feature.GetGeometryRef()
        if source is None or source.IsEmpty():
            continue
        geometry = source if source.IsValid() else source.MakeValid()
        properties = tags(feature.GetField("other_tags"))
        category = properties.get("water") or feature.GetField("natural") or feature.GetField("landuse") or "riverbank"
        osm_id_field = "osm_id" if feature.GetField("osm_id") else "osm_way_id"
        for patch in geometry_parts(clipped(geometry, bounds, mask), ogr.wkbPolygon):
            if patch.GetArea() < 1:
                continue
            polygon = patch.Clone()
            point = polygon.PointOnSurface()
            payload = {**base_payload(feature, osm_id_field), "WATER_TYPE": strict_string(category, 32),
                       "DTM_IN": elevation(*point.GetPoint_2D())}
            write_feature(areas, polygon, payload, offset)
            position = len(water)
            water.append((polygon, polygon.CreatePreparedGeometry()))
            for cell in cells(polygon):
                water_index[cell].append(position)
            counters["water_areas"] += 1
    print(f"Read {counters['water_areas']} water polygons", flush=True)

    lines = osm.GetLayerByName("lines")
    lines.SetSpatialFilterRect(*bounds)
    lines.SetAttributeFilter("waterway IN (" + ",".join(f"'{name}'" for name in WATER_CLASSES) + ")")
    for feature in lines:
        properties = tags(feature.GetField("other_tags"))
        context = structure_reason(properties)
        for segment in geometry_parts(clipped(feature.GetGeometryRef(), bounds, mask), ogr.wkbLineString):
            if segment.Length() < 0.5:
                continue
            payload = {**base_payload(feature, "osm_id"), "WATER_TYPE": feature.GetField("waterway"),
                       "REVIEW": context, **elevation_profile(segment, elevation)}
            write_feature(waterways, segment, payload, offset)
            counters["water_lines"] += 1

    lines.SetAttributeFilter("highway IN (" + ",".join(f"'{name}'" for name in ROAD_TYPES) + ")")
    for index, feature in enumerate(lines, 1):
        road_type = feature.GetField("highway")
        properties = tags(feature.GetField("other_tags"))
        reason = structure_reason(properties)
        width, width_source = road_width(road_type, properties)
        for segment in geometry_parts(clipped(feature.GetGeometryRef(), bounds, mask), ogr.wkbLineString):
            length = segment.Length()
            if length < 0.5:
                continue
            flagged = reason or ("water_crossing" if crosses_water(segment, water, water_index) else "")
            rank = ROAD_TYPES[road_type][0]
            payload = {"ID": rank, "ORDER": 9 - rank, **base_payload(feature, "osm_id"),
                       "HWY_CLASS": road_type, "SURFACE": strict_string(properties.get("surface"), 36),
                       "WIDTH_M": width, "WIDTH_SRC": width_source, "REVIEW": flagged,
                       **elevation_profile(segment, elevation)}
            writer = review if flagged else surface
            write_feature(writer, segment, payload, offset)
            counters[writer.GetName()] += 1
            width_sources[width_source] += 1
            if flagged:
                review_reasons[flagged] += 1
                review_km += length / 1000
            else:
                surface_km += length / 1000
                by_type[road_type] += 1
                if segment.Intersects(pilot_mask):
                    for part in geometry_parts(clipped(segment, pilot_bounds, pilot_mask), ogr.wkbLineString):
                        if part.Length() < 0.5:
                            continue
                        write_feature(pilot, part, {**payload, **elevation_profile(part, elevation)}, offset)
                        counters["roads_mitte"] += 1
        if index % 25000 == 0:
            print(f"Processed {index} road ways", flush=True)

    for data in (surface, review, pilot, areas, waterways):
        data.SyncToDisk()
    output = None
    if not all(counters[name] for name in ("roads_surface", "roads_review", "roads_mitte", "water_areas", "water_lines")):
        raise ValueError("A Berlin network layer is empty")
    manifest = {
        "format": "berlin-dayz-terrain-builder-network-1",
        "source": args.osm.name, "sourceUrl": "https://download.geofabrik.de/europe/germany/berlin.html",
        "attribution": "© OpenStreetMap contributors, ODbL 1.0",
        "license": "https://www.openstreetmap.org/copyright",
        "sourceCrs": area["crs"], "sourceBounds": bounds, "terrainBuilderOffset": offset,
        "terrainBuilderBounds": [west + offset[0], south + offset[1], east + offset[0], north + offset[1]],
        "mitteSourceBounds": pilot_bounds, "counts": dict(counters),
        "surfaceRoadLengthKm": round(surface_km, 2), "reviewRoadLengthKm": round(review_km, 2),
        "surfaceRoadsByOsmClass": dict(by_type), "reviewReasons": dict(review_reasons),
        "widthSources": dict(width_sources), "roadIds": {name: data[0] for name, data in ROAD_TYPES.items()},
        "dtmSamplingStepMeters": SAMPLE_STEP, "dtm": args.dtm.name,
        "dayzRoadModelBake": "pending_terrain_builder", "dayzWaterModelBake": "pending_terrain_builder",
    }
    (out / "network-manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(manifest, indent=2, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--osm", type=Path, required=True, help="Berlin EPSG:25833 OSM GeoPackage or PBF")
    parser.add_argument("--dtm", type=Path, required=True, help="berlin-height.tif from the Berlin terrain export")
    parser.add_argument("--out", type=Path, required=True, help="New output directory")
    args = parser.parse_args()
    if args.out.exists():
        parser.error(f"Output directory already exists: {args.out}")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    gdal.UseExceptions()
    ogr.UseExceptions()
    with TemporaryDirectory(dir=args.out.parent) as temp:
        work = Path(temp)
        out = work / "network"
        export_build(out, args, work)
        out.rename(args.out)


if __name__ == "__main__":
    main()
