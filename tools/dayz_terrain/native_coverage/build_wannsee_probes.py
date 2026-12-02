#!/usr/bin/env python3
"""Export shore profiles and a DayZ diagnostic for Großer and Kleiner Wannsee."""

import argparse
import json
from pathlib import Path

import shapefile
from shapely import affinity
from shapely.geometry import Point, shape
from shapely.ops import nearest_points

from build_boundaries import ROOT


LAKES = {
    "4436463": ("Großer Wannsee", "26836557", "grosser"),
    "4423275": ("Kleiner Wannsee", "720427392", "kleiner"),
}
ATTRIBUTION = "© OpenStreetMap contributors, ODbL 1.0"


def named_shapes(path, ids, bounds=None):
    results = {}
    with shapefile.Reader(str(path)) as reader:
        for record in reader.iterShapeRecords(fields=["OSM_ID"], bbox=bounds):
            osm_id = record.record["OSM_ID"]
            if osm_id in ids:
                results.setdefault(osm_id, []).append(shape(record.shape.__geo_interface__))
    if set(results) != set(ids):
        raise ValueError(f"{path}: missing OSM source IDs {sorted(set(ids) - results.keys())}")
    return results


def transect(lake, road, area):
    distance = road.distance(lake)
    if not 12 <= distance <= 100:
        return None
    dry, edge = nearest_points(road, lake)
    dx, dz = (edge.x - dry.x) / distance, (edge.y - dry.y) / distance
    outside = Point(edge.x - dx * 8, edge.y - dz * 8)
    inside = Point(edge.x + dx * 18, edge.y + dz * 18)
    if not (area.covers(dry) and lake.covers(inside) and not lake.covers(outside)):
        return None
    return distance, {
        "road": ("dry", dry), "shore_dry": ("dry", outside),
        "shore_edge": ("review", edge), "shore_wet": ("pond", inside),
        "interior": ("pond", lake.representative_point()),
    }


def probe_script(test_points):
    rows = []
    for point in test_points:
        x, z = point["position"]
        rows.append(f'    BerlinWannseePoint("{point["id"]}", "{point["expected"]}", {x:.3f}, {z:.3f});')
    return """// Include in a disposable BerlinFull DayZDiag init.c and call BerlinWannsee_Run().
void BerlinWannseePoint(string name, string expected, float x, float z)
{
    bool pond = g_Game.SurfaceIsPond(x, z);
    bool sea = g_Game.SurfaceIsSea(x, z);
    float terrainY = g_Game.SurfaceY(x, z);
    float depth = g_Game.GetWaterDepth(Vector(x, terrainY + 0.05, z));
    string status = "FAIL";
    if (expected == "review")
        status = "REVIEW";
    else if ((expected == "pond" && pond && !sea && depth > 0) || (expected == "dry" && !pond && !sea))
        status = "PASS";
    PrintToRPT(string.Format("[BerlinWannsee] %1 expected=%2 %3 pond=%4 sea=%5 terrainY=%6 depth=%7", name, expected, status, pond, sea, terrainY, depth));
}

void BerlinWannsee_Run()
{
    string world = g_Game.GetWorldName();
    world.ToLower();
    if (world != "berlinfull" || g_Game.GetWorld().GetWorldSize() != 49152)
    {
        PrintToRPT("[BerlinWannsee] FAIL wrong terrain");
        return;
    }
""" + "\n".join(rows) + "\n}\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("neighborhoods", "network", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    frame = json.loads((ROOT / "DataSources/berlin_dayz_area.json").read_text(encoding="utf-8"))
    network = json.loads((args.network / "network-manifest.json").read_text(encoding="utf-8"))
    if network["sourceBounds"] != frame["bbox"] or network["sourceCrs"] != frame["crs"]:
        raise ValueError("Mismatched road/water and Berlin terrain frame")
    bank_collection = json.loads(args.neighborhoods.read_text(encoding="utf-8"))
    wan = next(item for item in bank_collection["features"] if item["id"] == "110000060607")
    area = affinity.translate(shape(wan["geometry"]), xoff=network["terrainBuilderOffset"][0],
                              yoff=network["terrainBuilderOffset"][1])
    lake_shapes = named_shapes(args.network / "water_areas.shp", LAKES)
    nearby = named_shapes(args.network / "roads_surface.shp", [road for _, road, _ in LAKES.values()], area.bounds)
    points = []
    lakes = []
    origin_e, origin_n = frame["terrainBuilderOrigin"]
    for osm_id, (name, road_id, prefix) in LAKES.items():
        candidates = [candidate for lake in lake_shapes[osm_id] for road in nearby[road_id]
                      if (candidate := transect(lake, road, area))]
        _, profile = min(candidates, key=lambda candidate: candidate[0])
        lakes.append({"name": name, "osmId": osm_id, "roadOsmId": road_id})
        for role, (expected, point) in profile.items():
            points.append({"id": f"{prefix}_{role}", "expected": expected,
                           "position": [round(point.x - origin_e, 3), round(point.y - origin_n, 3)]})

    args.out.mkdir(parents=True, exist_ok=False)
    metadata = {
        "world": "berlinfull", "worldSize": frame["terrainGrid"] * frame["cellMeters"],
        "districtId": "06", "neighborhood": "Wannsee", "alkisKey": wan["id"],
        "status": "source_expectations_require_native_test",
        "osmAttribution": ATTRIBUTION, "lakes": lakes, "probes": points,
    }
    (args.out / "WannseeProbePlan.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (args.out / "BerlinWannseeProbe.c").write_text(probe_script(points), encoding="ascii")
    print(f"BerlinFull Wannsee: {len(points)} dry, shore and wet probe locations for {len(lakes)} lakes")


if __name__ == "__main__":
    main()
