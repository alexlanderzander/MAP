#!/usr/bin/env python3
"""Prepare Monbijou Spree shore references and a DayZ diagnostic probe."""

import argparse
import csv
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from osgeo import gdal, ogr

TOOLS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(TOOLS / "dayz_assets"), str(TOOLS / "native_roads")]
from build_network import fields, geometry_parts, rectangle, write_feature
from check_placements import Terrain, point


AXIS_ID = "159534658"
AREA_IDS = ("6306415", "7388656")
BOUNDS = (223085, 24190, 223360, 24400)
WATER_LEVEL = 30.791
GAUGE_URL = "https://www.pegelonline.wsv.de/webservices/rest-api/v2/stations/09e15cf6-f155-4b76-b92f-6c260839121c.json?includeTimeseries=true&includeCharacteristicValues=true"
CHART_URL = "https://www.elwis.de/DE/dynamisch/IENC/Download?file=WW96_2025-09-01_1_129"


def line(points):
    shape = ogr.Geometry(ogr.wkbLineString)
    for x, z in points:
        shape.AddPoint_2D(x, z)
    return shape


def read_shapes(path, ids):
    source = ogr.Open(str(path))
    layer = source.GetLayer()
    layer.SetAttributeFilter("OSM_ID IN (" + ", ".join(f"'{value}'" for value in ids) + ")")
    shapes = [feature.GetGeometryRef().Clone() for feature in layer]
    if len(shapes) != len(ids):
        raise ValueError(f"{path}: expected the Monbijou OSM geometry IDs {ids}")
    return shapes


def section(axis, water, distance):
    center = axis.Value(distance).GetPoint_2D()
    a = axis.Value(max(0, distance - 8)).GetPoint_2D()
    b = axis.Value(min(axis.Length(), distance + 8)).GetPoint_2D()
    length = math.dist(a, b)
    dx, dz = (b[0] - a[0]) / length, (b[1] - a[1]) / length

    def across(offset):
        return center[0] - dz * offset, center[1] + dx * offset

    transect = line([across(-100), across(100)])
    spans = geometry_parts(water.Intersection(transect), ogr.wkbLineString)
    wet = next((span for span in spans if span.Distance(point(*center)) < 0.01), None)
    if wet is None:
        raise ValueError(f"Spree axis is outside the mapped water at {distance:.1f} m")
    banks = sorted((-dz * (x - center[0]) + dx * (z - center[1])
                    for x, z in (wet.GetPoint_2D(0), wet.GetPoint_2D(wet.GetPointCount() - 1))))
    return center, across, banks, math.degrees(math.atan2(dx, dz)) % 360


def write_probe(path, checkpoints):
    entries = [
        f'    BerlinWaterProbe_Point("{row["name"]}", "{row["expected"]}", {row["dayz_x"]:.3f}, {row["dayz_z"]:.3f});'
        for row in checkpoints
    ]
    path.write_text(
        '''// Optional DayZDiag probe. Include from a disposable BerlinFull mission init.c.
void BerlinWaterProbe_Point(string name, string expected, float x, float z)
{
    bool pond = g_Game.SurfaceIsPond(x, z);
    bool sea = g_Game.SurfaceIsSea(x, z);
    float terrainY = g_Game.SurfaceY(x, z);
    float depth = g_Game.GetWaterDepth(Vector(x, terrainY + 0.05, z));
    string status = "FAIL";
    if (expected == "shore")
        status = "REVIEW";
    if ((expected == "pond" && pond && !sea) || (expected == "dry" && !pond && !sea))
        status = "PASS";
    Print(string.Format("[BerlinWater] %1 expected=%2 %3 pond=%4 sea=%5 terrainY=%6 depthAtGroundPlus5cm=%7", name, expected, status, pond, sea, terrainY, depth));
}

void BerlinWaterProbe_Run()
{
    string worldName = g_Game.GetWorldName();
    worldName.ToLower();
    if (worldName != "berlinfull")
    {
        Print("[BerlinWater] Wrong world. Expected berlinfull.");
        return;
    }
''' + "\n".join(entries) + "\n}\n",
        encoding="ascii",
    )


def build(network, dgm, out):
    metadata = json.loads((network / "network-manifest.json").read_text(encoding="utf-8"))
    if (metadata["sourceCrs"], metadata["terrainBuilderOffset"], metadata["terrainBuilderBounds"][:2]) != (
        "EPSG:25833", [-168000, -5796000], [200000, 0]
    ):
        raise ValueError("The water reference requires the BerlinFull Terrain Builder frame")
    water = read_shapes(network / "water_areas.shp", AREA_IDS)
    water = water[0].Union(water[1])
    mask = rectangle(BOUNDS)
    original_axis, = read_shapes(network / "water_lines.shp", (AXIS_ID,))
    clipped_axis = original_axis.Intersection(mask)
    parts = geometry_parts(clipped_axis, ogr.wkbLineString)
    axis = max(parts, key=lambda part: part.Length(), default=None)
    if axis is None or axis.Length() < 200:
        raise ValueError("The expected Monbijou Spree corridor is missing")
    length = axis.Length()
    dataset = gdal.Open(str(dgm))
    if dataset.GetGeoTransform()[1:3] != (1.0, 0.0) or dataset.GetGeoTransform()[4:] != (0.0, -1.0):
        raise ValueError("Expected the 1 m DGM pilot")
    terrain = Terrain(dgm)

    def location(east, north):
        return {"tb_e": round(east, 3), "tb_n": round(north, 3),
                "dayz_x": round(east - 200000, 3), "dayz_z": round(north, 3),
                "utm_e": round(east + 168000, 3), "utm_n": round(north + 5796000, 3),
                "dgm_m_nhn": round(terrain.height(east + 168000, north + 5796000), 3)}

    driver = ogr.GetDriverByName("ESRI Shapefile")
    output = driver.CreateDataSource(str(out / "terrain_builder"))
    axis_layer = output.CreateLayer("spree_axis", geom_type=ogr.wkbLineString, options=["ENCODING=UTF-8"])
    fields(axis_layer, [("OSM_ID", ogr.OFTString, 21)])
    write_feature(axis_layer, axis, {"OSM_ID": AXIS_ID}, (0, 0))
    banks_layer = output.CreateLayer("spree_area", geom_type=ogr.wkbPolygon, options=["ENCODING=UTF-8"])
    fields(banks_layer, [("NAME", ogr.OFTString, 16)])
    reach = water.Intersection(mask)
    for part in geometry_parts(reach, ogr.wkbPolygon):
        if part.Intersects(axis):
            write_feature(banks_layer, part, {"NAME": "Monbijou"}, (0, 0))
    transects = output.CreateLayer("spree_sections", geom_type=ogr.wkbLineString, options=["ENCODING=UTF-8"])
    fields(transects, [("CH_M", ogr.OFTReal, 9), ("OSM_WIDTH", ogr.OFTReal, 9)])
    tests = output.CreateLayer("spree_checkpoints", geom_type=ogr.wkbPoint, options=["ENCODING=UTF-8"])
    fields(tests, [("NAME", ogr.OFTString, 25), ("EXPECTED", ogr.OFTString, 7)])

    stations, checkpoints = [], []
    divisions = math.ceil(length / 25) - 1
    for index in range(divisions + 1):
        distance = 10 + (length - 20) * index / divisions
        center, across, (right_bank, left_bank), bearing = section(axis, water, distance)
        name = f"MB{index + 1:02}"
        stations.append({"name": name, "ch_m": round(distance, 3), "bearing_deg_from_north": round(bearing, 2),
                         "osm_width_m": round(left_bank - right_bank, 2), **location(*center)})
        if index not in (1, divisions // 2, divisions - 1):
            continue
        write_feature(transects, line([across(right_bank - 15), across(left_bank + 15)]),
                      {"CH_M": distance, "OSM_WIDTH": left_bank - right_bank}, (0, 0))
        specifications = [("center", "pond", 0),
                          ("right_in", "pond", right_bank + 4), ("left_in", "pond", left_bank - 4),
                          ("right_edge", "shore", right_bank), ("left_edge", "shore", left_bank),
                          ("right_dry", "dry", right_bank - 15), ("left_dry", "dry", left_bank + 15)]
        for suffix, expected, offset in specifications:
            label = f"{name}_{suffix}"
            east, north = across(offset)
            if label == "MB06_center":
                # The chart places the axis here on a bridge pier. Probe adjacent water instead.
                east += 5
            probe = point(east, north)
            if expected != "shore" and water.Contains(probe) != (expected == "pond"):
                raise ValueError(f"Checkpoint disagrees with mapped shore: {name}_{suffix}")
            checkpoints.append({"name": label, "expected": expected, "ch_m": round(distance, 3),
                                **location(east, north)})
            write_feature(tests, probe, {"NAME": label, "EXPECTED": expected}, (0, 0))

    output = None
    for filename, rows in (("stations.csv", stations), ("checkpoints.csv", checkpoints)):
        with (out / filename).open("w", encoding="ascii", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
    write_probe(out / "BerlinWaterProbe.c", checkpoints)
    result = {
        "world": "berlinfull",
        "reach": "Spree am Monbijoupark",
        "terrainBuilderBounds": list(BOUNDS), "terrainBuilderOrigin": [200000, 0],
        "sourceCrs": "EPSG:25833", "terrainBuilderOffset": metadata["terrainBuilderOffset"],
        "axisOsmWay": AXIS_ID, "areaOsmIds": AREA_IDS, "osmAttribution": metadata["attribution"],
        "lengthMetres": round(length, 2), "stations": len(stations), "checkpoints": len(checkpoints),
        "heightDatum": "DHHN2016 / NHN", "dgm": dgm.name, "dgmCellMetres": 1,
        "dgmAttribution": "© GeoBasis-DE/LGB, dl-de/by-2-0; © Geoportal Berlin, dl-de/zero-2-0",
        "stageReference": {"metresNHN": WATER_LEVEL, "pegZeroMetresNHN": 28.001,
                           "meanObservedCentimetres": 279, "meanPeriod": ["2010-11-01", "2020-10-31"],
                           "station": "BERLIN-MÜHLENDAMM UP", "number": "582730", "source": GAUGE_URL},
        "navigationChart": {"source": CHART_URL, "cell": "1W7SO010.000",
                            "depthAreaLnam": "1F3068B5798100AA",
                            "depthRangeMetres": [0, 2], "quality": "maintained depth",
                            "pierLnam": "1F3068B5798500EF", "checkpointOffsetEastMetres": {"MB06_center": 5}},
        "bedSurvey": None, "nativeWaterPlacement": "pending", "nativeWaterDiagnostics": "pending",
    }
    (out / "spree-manifest.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("network", "dgm", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        parser.error("--out must be a new directory")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    gdal.UseExceptions()
    ogr.UseExceptions()
    try:
        with TemporaryDirectory(dir=args.out.parent) as temp:
            stage = Path(temp) / "spree"
            stage.mkdir()
            result = build(args.network, args.dgm, stage)
            stage.rename(args.out)
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"Could not prepare the Monbijou Spree pilot: {error}\n")
    print(f"Spree pilot: {result['lengthMetres']} m, {result['stations']} stations, {result['checkpoints']} checkpoints")


if __name__ == "__main__":
    main()
