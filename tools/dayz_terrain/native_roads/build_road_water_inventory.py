#!/usr/bin/env python3
"""Find sourced Berlin road–water intersections without loading the full road graph."""

import argparse
from collections import Counter
import json
from pathlib import Path

import shapefile
from shapely import STRtree, get_parts, make_valid
from shapely.affinity import translate
from shapely.geometry import LineString, shape

from build_routes import WORLD, read


def water_layer(path):
    with shapefile.Reader(str(path)) as source:
        rows = list(source.iterShapeRecords(fields=["OSM_ID", "NAME", "WATER_TYPE"]))
    geometries = [shape(row.shape.__geo_interface__) for row in rows]
    geometries = [geometry if geometry.is_valid else make_valid(geometry) for geometry in geometries]
    return STRtree(geometries), [{
        "osmId": row.record["OSM_ID"], "name": row.record["NAME"], "type": row.record["WATER_TYPE"],
    } for row in rows]


def district_layer(source, offset):
    features = sorted(source["features"], key=lambda feature: feature["properties"]["id"])
    ids = [feature["properties"]["id"] for feature in features]
    if ids != [f"{number:02d}" for number in range(1, 13)]:
        raise ValueError("The official boundaries must contain exactly Berlin's twelve districts")
    districts = [translate(shape(feature["geometry"]), xoff=offset[0], yoff=offset[1]) for feature in features]
    return STRtree(districts), ids


def official_water_layers(directory, offset):
    results = []
    for kind, name in (("open_water", "e_gew_gewaesser_fl"), ("lock", "d_gew_schleuse"),
                       ("culvert", "db_gew_verrohrt"), ("utility_culvert", "da_gew_verrohrt_bwb")):
        source = read(directory / f"{name}-epsg25833.geojson")
        if source["numberMatched"] != len(source["features"]):
            raise ValueError(f"Incomplete Berlin municipal hydrology layer: {name}")
        geoms, records = [], []
        for feature in source["features"]:
            geometry = translate(shape(feature["geometry"]), xoff=offset[0], yoff=offset[1])
            geoms.append(geometry if geometry.is_valid else make_valid(geometry))
            properties = feature["properties"]
            records.append({
                "officialId": feature["id"], "name": properties.get("gewname") or properties.get("typ"),
                "type": kind, "layerName": name,
            })
        results.append((kind, (STRtree(geoms), records)))
    return results


def point_dayz(point, origin):
    return [round(point.x - origin[0], 3), round(point.y - origin[1], 3)]


def conflicts(line, areas, lines, districts, origin):
    results = []
    district_tree, district_ids = districts
    for (tree, metadata), layer, predicate in ((areas, "area", "intersects"), (lines, "line", "crosses")):
        for index in sorted(tree.query(line, predicate=predicate)):
            part = line.intersection(tree.geometries[index])
            if layer == "area" and part.length <= 0.01:
                continue
            main_part = max(get_parts(part), key=lambda geom: geom.length)
            point = (main_part.interpolate(0.5, normalized=True) if main_part.length > 0
                     else main_part.representative_point())
            results.append(metadata[index] | {
                "layer": layer, "inWaterCenterlineMeters": round(part.length, 2),
                "intersectionDayz": point_dayz(point, origin),
                "districtIds": [district_ids[entry] for entry in sorted(district_tree.query(part, predicate="intersects"))],
            })
    return results


def road_rows(path, kind):
    fields = ["OSM_ID", "NAME", "HWY_CLASS"]
    if kind == "reviewed":
        fields.append("REVIEW")
    with shapefile.Reader(str(path)) as source:
        for record in source.iterShapeRecords(fields=fields):
            yield record.record.as_dict(), record.shape


def build(network, bounds, profile, official_water=None):
    manifest = read(network / "network-manifest.json")
    origin = manifest["terrainBuilderBounds"][:2]
    if manifest["sourceCrs"] != "EPSG:25833" or profile["world"] != WORLD:
        raise ValueError("The road graph and official boundaries must use the exact BerlinFull projection")
    districts = district_layer(bounds, manifest["terrainBuilderOffset"])
    areas = water_layer(network / "water_areas.shp")
    lines = water_layer(network / "water_lines.shp")
    municipal = official_water_layers(official_water, manifest["terrainBuilderOffset"]) if official_water else []

    checked = Counter()
    hit_counts = Counter()
    by_district = {f"{district:02d}": Counter() for district in range(1, 13)}
    by_kind = Counter()
    records = []
    for layer, basename in (("surface", "roads_surface.shp"), ("reviewed", "roads_review.shp")):
        for road, source_shape in road_rows(network / basename, layer):
            checked[layer] += 1
            geometry = shape(source_shape.__geo_interface__)
            hits = conflicts(geometry, areas, lines, districts, origin)
            if not hits:
                continue
            kind = road.get("REVIEW", "") or layer
            hit_counts[layer] += 1
            by_kind[kind] += 1
            for name in {name for hit in hits for name in hit["districtIds"]}:
                by_district[name][kind] += 1
            records.append({
                "osmWayId": road["OSM_ID"], "name": road["NAME"], "roadClass": road["HWY_CLASS"],
                "sourceKind": kind, "sourceLayer": layer, "water": hits,
            })
    if any(checked[layer] != manifest["counts"][key] for layer, key in
           (("surface", "roads_surface"), ("reviewed", "roads_review"))):
        raise ValueError("At least one Berlin road source was incomplete")

    selected_route = []
    for entry in profile["crossings"]:
        line = LineString([(x + origin[0], z + origin[1]) for x, z in entry["centerline"]])
        official = []
        for kind, layer in municipal:
            empty = (STRtree([]), [])
            area, waterline = (layer, empty) if kind in ("open_water", "lock") else (empty, layer)
            official.extend(conflicts(line, area, waterline, districts, origin))
        selected_route.append({
            "osmWayId": entry["osmWayId"], "name": entry["label"], "lengthMeters": entry["lengthMeters"],
            "water": conflicts(line, areas, lines, districts, origin), "officialWater": official,
        })
    return {
        "world": WORLD, "routeId": profile["routeId"], "sourceOsmSha256": profile["sourceOsmSha256"],
        "status": "source_intersections_require_native_support_tests",
        "attribution": manifest["attribution"], "license": manifest["license"],
        "roadsScanned": dict(checked), "roadHitsByLayer": dict(hit_counts), "roadHitsByKind": dict(by_kind),
        "roadHitsByDistrict": {district: dict(counts) for district, counts in by_district.items()},
        "driveRouteCriticalCrossings": selected_route, "intersections": records,
        "criteria": {
            "area": "Road centerline lies within the sourced water polygon for more than 0.01 m",
            "line": "Road centerline crosses the sourced water centerline",
            "districts": "Official ALKIS; source extent also includes locations outside the city",
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--official-water", type=Path)
    for option in ("network", "districts", "crossings", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    result = build(args.network, read(args.districts), read(args.crossings), args.official_water)
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)
        file.write("\n")


if __name__ == "__main__":
    main()
