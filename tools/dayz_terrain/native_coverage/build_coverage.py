#!/usr/bin/env python3
"""Verify geographic coverage and write road, footpath and water build inputs."""

import argparse
from collections import Counter, defaultdict
import csv
import gzip
import hashlib
import json
from pathlib import Path

import numpy as np
import osmium
from pyproj import Transformer
import shapefile
import shapely
from shapely import affinity
from shapely.geometry import LineString, box, shape, mapping
from shapely.ops import substring

from build_boundaries import ROOT, CRS


OSM_SOURCE = "https://download.geofabrik.de/europe/germany/berlin/berlin-261201.osm.pbf"
OSM_LICENSE = "https://www.openstreetmap.org/copyright"
OSM_ATTRIBUTION = "© OpenStreetMap contributors, ODbL 1.0"
FOOT_PATHS = {"footway", "path", "pedestrian", "steps", "cycleway", "bridleway", "track"}
UNWALKABLE = {"motorway", "trunk", "motorway_link", "trunk_link", "construction", "proposed", "raceway", "busway", "platform"}
ACCESS_BLOCK = {"no", "private", "customers", "permit", "agricultural", "forestry", "delivery"}
WOODLAND_EDGES = ("Wannsee", "Grunewald", "Müggelheim", "Frohnau", "Buch", "Hakenfelde")


def json_file(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def lines(geometry):
    if geometry.geom_type == "LineString" and not geometry.is_empty:
        yield geometry
    elif geometry.geom_type in ("MultiLineString", "GeometryCollection"):
        for part in geometry.geoms:
            yield from lines(part)


def accessible(tags):
    foot = tags.get("foot")
    return foot not in ACCESS_BLOCK and (
        foot in ("yes", "designated", "permissive", "official") or tags.get("access") not in ACCESS_BLOCK
    )


def grade_separated(tags):
    keys = ("bridge", "tunnel", "ford", "covered")
    return any(tags.get(key) not in (None, "", "no", "0") for key in keys) or tags.get("layer", "0") not in ("0", "+0", "-0")


class Coverage:
    def __init__(self, feature_path, frame, network):
        source = json.loads(feature_path.read_text(encoding="utf-8"))
        if source["crs"]["properties"]["name"] != CRS:
            raise ValueError("Normalized neighborhoods must be EPSG:25833")
        self.frame = frame
        self.west, self.south, _, _ = frame["bbox"]
        self.bounds = box(*frame["bbox"])
        self.shift_x = self.west - frame["terrainBuilderOrigin"][0]
        self.shift_y = self.south - frame["terrainBuilderOrigin"][1]
        self.features = source["features"]
        self.polygons = [shape(item["geometry"]) for item in self.features]
        shapely.prepare(self.polygons)
        self.tree = shapely.STRtree(self.polygons)
        self.rows = [Counter() for polygon in self.polygons]
        self.woods = defaultdict(list)
        self.water = defaultdict(list)
        self.routes = {}
        self.route_graph = {}
        self.wannsee = next(i for i, item in enumerate(self.features) if item["id"] == "110000060607")
        self.wannsee_routes = []
        self.wannsee_lakes = {}
        self.network = network

    def pieces(self, geometry):
        for index in self.tree.query(geometry, predicate="intersects"):
            polygon = self.polygons[index]
            yield int(index), geometry if polygon.covers(geometry) else polygon.intersection(geometry)

    def game_points(self, positions):
        return [[round(x - self.west, 3), round(y - self.south, 3)] for x, y in positions]

    def from_builder(self, geometry):
        return affinity.translate(geometry, xoff=self.shift_x, yoff=self.shift_y)

    def add_native_sources(self):
        for table in ("roads_surface", "roads_review", "water_areas", "water_lines"):
            with shapefile.Reader(str(self.network / f"{table}.shp")) as reader:
                for record in reader.iterShapeRecords():
                    geometry = self.from_builder(shape(record.shape.__geo_interface__))
                    fields = record.record.as_dict()
                    if table == "water_areas" and not geometry.is_valid:
                        geometry = shapely.make_valid(geometry)
                    for index, part in self.pieces(geometry):
                        if table == "water_areas" and part.area:
                            self.water[index].append(part)
                        elif part.length and table != "water_areas":
                            self.rows[index][table + "Meters"] += part.length
                            if table == "roads_review":
                                self.rows[index]["review_" + fields["REVIEW"]] += 1
                    if table == "water_areas" and fields["OSM_ID"] in ("4436463", "4423275"):
                        self.wannsee_lakes[fields["OSM_ID"]] = fields, geometry
        self.wet_areas = {index: shapely.union_all(parts) for index, parts in self.water.items()}
        shapely.prepare(list(self.wet_areas.values()))

    def add_game_placements(self, path, key):
        with path.open(encoding="ascii", newline="") as stream:
            rows = csv.reader(stream, delimiter=";")
            points = np.array([(float(row[1]) + self.shift_x, float(row[2]) + self.shift_y) for row in rows])
        first, second = self.tree.query(shapely.points(points), predicate="covered_by")
        seen = set()
        for item, index in zip(first, second):
            if item not in seen:
                self.rows[index][key] += 1
                seen.add(item)

    def add_path(self, way, road, coordinates, walkable):
        geometry = LineString(coordinates)
        route_parts = []
        for index, clipped in self.pieces(geometry):
            if clipped.length:
                self.rows[index]["pathMeters"] += clipped.length
            if not walkable or clipped.length < 20:
                continue
            self.rows[index]["walkablePathMeters"] += clipped.length
            water = self.wet_areas.get(index)
            for part in lines(clipped.difference(water) if water is not None and water.intersects(clipped) else clipped):
                length = part.length
                if length < 20:
                    continue
                if length > self.routes.get(index, (0, None))[0] or index == self.wannsee:
                    route = substring(part, 0, min(length, 500))
                    entry = {
                        "osmWayId": str(way.id), "name": way.tags.get("name", ""), "kind": road,
                        "geometry": mapping(route), "dayzPoints": self.game_points(route.coords),
                        "lengthMeters": round(route.length, 2), "status": "source_candidate",
                    }
                    if length > self.routes.get(index, (0, None))[0]:
                        self.routes[index] = length, entry
                    if index == self.wannsee:
                        self.wannsee_routes.append((route, entry))
                    route_parts.append(index)
        if route_parts:
            self.route_graph[way.id] = (way.nodes[0].ref, way.nodes[-1].ref)

    def add_woodland(self, polygon):
        if not polygon.is_valid:
            polygon = shapely.make_valid(polygon)
        for index, part in self.pieces(polygon):
            if part.area:
                self.woods[index].append(part)

    def report(self):
        neighborhoods = []
        for index, item in enumerate(self.features):
            woodland = shapely.union_all(self.woods[index])
            water = self.wet_areas.get(index)
            values = self.rows[index]
            stats = {
                "surfaceRoadKm": round(values["roads_surfaceMeters"] / 1000, 3),
                "reviewRoadKm": round(values["roads_reviewMeters"] / 1000, 3),
                "bridgeCandidates": values["review_bridge"],
                "pathKm": round(values["pathMeters"] / 1000, 3),
                "walkablePathHintKm": round(values["walkablePathMeters"] / 1000, 3),
                "woodlandKm2": round(woodland.area / 1e6, 4),
                "waterKm2": round(water.area / 1e6, 4) if water is not None else 0,
                "waterlineKm": round(values["water_linesMeters"] / 1000, 3),
                "stockBuildings": values["stockBuildings"],
                "stockTrees": values["stockTrees"],
            }
            if stats["surfaceRoadKm"] <= 0 or index not in self.routes:
                raise ValueError(f"{item['properties']['name']}: no road or dry footpath source reaches this neighborhood")
            neighborhoods.append({**item["properties"], **stats, "route": self.routes[index][1]})
        return neighborhoods

    def wannsee_pilot(self):
        if set(self.wannsee_lakes) != {"4436463", "4423275"} or not self.wannsee_routes:
            raise ValueError("Großer and Kleiner Wannsee and the woodland paths are required")
        woodland = shapely.union_all(self.woods[self.wannsee])
        _, upper = self.wannsee_lakes["4436463"]
        shapely.prepare(woodland)
        scores = []
        for route, entry in self.wannsee_routes:
            distance = route.distance(upper)
            if distance <= 300 and woodland.intersects(route):
                cover = route.intersection(woodland).length
                if cover >= 20:
                    scores.append((cover - distance, cover, distance, route, entry))
        if not scores:
            raise ValueError("No dry Wannsee shoreline/woodland candidate available")
        _, cover, distance, route, entry = max(scores, key=lambda row: row[0])

        water_areas = []
        for osm_id, (fields, polygon) in sorted(self.wannsee_lakes.items()):
            point = polygon.representative_point()
            water_areas.append({
                "osmId": osm_id, "name": fields["NAME"], "areaKm2": round(polygon.area / 1e6, 4),
                "interiorDayzPoint": self.game_points([(point.x, point.y)])[0],
                "nativeWaterPlacement": "requires_build_and_water_depth_test",
            })
        return {
            "neighborhood": "Wannsee", "districtId": "06", "alkisKey": "110000060607",
            "route": {
                **entry, "woodlandMeters": round(cover, 2),
                "distanceToGrosserWannseeMeters": round(distance, 2),
                "closestSourceWaterBody": "Großer Wannsee",
            },
            "waterAreas": water_areas,
        }


class ReadOpenStreetMap(osmium.SimpleHandler):
    def __init__(self, coverage, paths, woods):
        super().__init__()
        self.coverage = coverage
        self.paths = paths
        self.woods = woods
        self.project = Transformer.from_crs("EPSG:4326", "EPSG:25833", always_xy=True).transform
        self.wkb = osmium.geom.WKBFactory()
        self.counts = Counter()
        self.links = {}

    def way(self, way):
        road = way.tags.get("highway")
        if road is None or road in UNWALKABLE or len(way.nodes) < 2:
            return
        walkable = accessible(way.tags) and not grade_separated(way.tags)
        if walkable:
            first = way.nodes[0].ref
            for node in way.nodes:
                self.join(first, node.ref)
        if road not in FOOT_PATHS:
            return
        if not all(node.location.valid() for node in way.nodes):
            self.counts["missingFootpathNodeLocations"] += 1
            return
        lons, lats = zip(*[(node.lon, node.lat) for node in way.nodes])
        coordinates = list(zip(*self.project(lons, lats)))
        geometry = LineString(coordinates)
        if not geometry.is_valid or not self.coverage.bounds.intersects(geometry):
            return
        self.counts[road] += 1
        path = {
            "type": "Feature", "geometry": mapping(geometry),
            "properties": {
                "osmId": str(way.id), "kind": road, "name": way.tags.get("name", ""),
                "surface": way.tags.get("surface", ""), "walkableHint": walkable,
                "structureReview": grade_separated(way.tags),
            },
        }
        self.paths.write(json.dumps(path, ensure_ascii=False, separators=(",", ":")) + "\n")
        self.coverage.add_path(way, road, coordinates, walkable)

    def area(self, area):
        if area.tags.get("natural") != "wood" and area.tags.get("landuse") != "forest":
            return
        try:
            polygon = shapely.transform(
                shapely.from_wkb(bytes.fromhex(self.wkb.create_multipolygon(area))), self.project, interleaved=False,
            )
        except (ValueError, RuntimeError, shapely.GEOSException):
            self.counts["invalidWoodlandSource"] += 1
            return
        if self.coverage.bounds.intersects(polygon):
            self.counts["woodlandFeatures"] += 1
            feature = {
                "type": "Feature", "geometry": mapping(polygon),
                "properties": {"osmId": str(area.orig_id()), "osmType": "way" if area.from_way() else "relation"},
            }
            self.woods.write(json.dumps(feature, separators=(",", ":")) + "\n")
            self.coverage.add_woodland(polygon)

    def root(self, node):
        parent = self.links.setdefault(node, node)
        while parent != node:
            self.links[node] = self.links[parent]
            node, parent = parent, self.links[parent]
        return node

    def join(self, start, end):
        a = self.root(start)
        b = self.root(end)
        if a != b:
            self.links[max(a, b)] = min(a, b)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("districts", "neighborhoods", "network", "osm", "pilot", "out"):
        parser.add_argument("--" + arg, required=True, type=Path)
    args = parser.parse_args()
    frame = json.loads((ROOT / "DataSources/berlin_dayz_area.json").read_text(encoding="utf-8"))
    reference = json.loads((args.network / "network-manifest.json").read_text(encoding="utf-8"))
    if reference["sourceBounds"] != frame["bbox"] or reference["sourceCrs"] != frame["crs"]:
        raise ValueError("The road/water source frame must match BerlinFull")

    area = Coverage(args.neighborhoods, frame, args.network)
    print("Indexing existing Berlin road and water imports", flush=True)
    area.add_native_sources()
    area.add_game_placements(args.pilot / "objects-buildings.txt", "stockBuildings")
    area.add_game_placements(args.pilot / "objects-trees.txt", "stockTrees")

    args.out.mkdir(parents=True, exist_ok=False)
    print("Reading the pinned OpenStreetMap snapshot for footpaths and woodland", flush=True)
    with gzip.open(args.out / "footpaths-epsg25833.geojsonl.gz", "wt", compresslevel=3, encoding="utf-8") as paths, gzip.open(
        args.out / "woodland-epsg25833.geojsonl.gz", "wt", compresslevel=3, encoding="utf-8"
    ) as woods:
        reader = ReadOpenStreetMap(area, paths, woods)
        reader.apply_file(args.osm, locations=True, idx="flex_mem")

    neighborhoods = area.report()
    for row in neighborhoods:
        start, _ = area.route_graph[int(row["route"]["osmWayId"])]
        row["route"]["osmWalkingComponent"] = str(reader.root(start))
    wan = area.wannsee_pilot()
    if any(not next(row for row in neighborhoods if row["name"] == name)["woodlandKm2"] > 0 for name in WOODLAND_EDGES):
        raise ValueError("Known wooded Berlin edges are missing woodland coverage")

    districts = json.loads(args.districts.read_text(encoding="utf-8"))["features"]
    district_rows = []
    for record in districts:
        key = record["id"]
        members = [row for row in neighborhoods if row["districtId"] == key]
        if not members:
            raise ValueError(f"District {key} has no neighborhoods")
        district_rows.append({
            "id": key, "name": record["properties"]["name"], "neighborhoodCount": len(members),
            "woodlandKm2": round(sum(row["woodlandKm2"] for row in members), 3),
            "surfaceRoadKm": round(sum(row["surfaceRoadKm"] for row in members), 3),
            "walkablePathHintKm": round(sum(row["walkablePathHintKm"] for row in members), 3),
            "walkingComponentsOfCandidates": sorted({row["route"]["osmWalkingComponent"] for row in members}),
        })

    manifest = {
        "format": "berlinfull-native-coverage-1", "world": frame["world"], "crs": frame["crs"], "bbox": frame["bbox"],
        "terrainBuilderOrigin": frame["terrainBuilderOrigin"], "osmSource": OSM_SOURCE,
        "osmAttribution": OSM_ATTRIBUTION, "osmLicense": OSM_LICENSE, "osmSha256": sha256(args.osm),
        "districtBoundarySha256": sha256(args.districts), "neighborhoodBoundarySha256": sha256(args.neighborhoods),
        "networkSourceCounts": reference["counts"], "nativeRoadsAndWaterStatus": "source_candidates_only",
        "sourcePathClasses": dict(reader.counts), "districts": district_rows, "neighborhoods": neighborhoods, "wannsee": wan,
        "woodedEdgeNeighborhoods": WOODLAND_EDGES,
    }
    json_file(args.out / "coverage.json", manifest)
    print(f"BerlinFull: roads and candidate walking routes in {len(neighborhoods)} neighborhoods of {len(districts)} districts")
    print(f"Wannsee: {wan['route']['lengthMeters']:.0f} m woodland route candidate and two georeferenced lakes")


if __name__ == "__main__":
    main()
