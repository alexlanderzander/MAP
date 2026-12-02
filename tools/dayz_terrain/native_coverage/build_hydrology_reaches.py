#!/usr/bin/env python3
"""Inventory open Berlin waters and group level-compatible mapped wet contacts."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

import shapely
from pyproj import Transformer
from shapely.geometry import Point, box, mapping, shape

from build_boundaries import ALKIS_LICENSE, CRS
from build_coverage import json_file
from build_water_inventory import water_bodies
from build_wannsee_water import digest


OPEN_SURFACE = "e_gew_gewaesser_fl"
LOCKS = "d_gew_schleuse"
ALKIS_OPEN = ("alkis-AX_Fliessgewaesser", "alkis-AX_StehendesGewaesser", "alkis-AX_Hafenbecken",
              "alkis-untergeordnete-gewaesser")
LAYERS = {
    OPEN_SURFACE: "official_water_surface", "gew_nur_li": "open_centerline_requires_surface_geometry",
    LOCKS: "lock_no_inferred_continuity", "db_gew_verrohrt": "culvert_excluded_from_open_swimming",
    "da_gew_verrohrt_bwb": "sewer_excluded_from_open_swimming", "gew_becken": "artificial_basin_requires_review",
    "gew_regenbecken": "stormwater_basin_requires_review", "c_gew_schilfschutz": "reed_bank_constraint",
    ALKIS_OPEN[0]: "official_flowing_water_outline", ALKIS_OPEN[1]: "official_standing_water_outline",
    ALKIS_OPEN[2]: "official_harbor_basin_outline", ALKIS_OPEN[3]: "official_minor_water_outline",
}
LOCK_CLEARANCE_M = 12
MAX_CONNECTED_STAGE_SPREAD_M = 0.1


def load_layers(directory, extent):
    records = {}
    checksums = {}
    for key in LAYERS:
        path = directory / f"{key}-epsg25833.geojson"
        document = json.loads(path.read_text(encoding="utf-8"))
        if document["crs"]["properties"]["name"] not in (CRS, "urn:ogc:def:crs:EPSG::25833"):
            raise ValueError(f"{path}: expected data projected in EPSG:25833")
        features = document["features"]
        if document["numberMatched"] != len(features):
            raise ValueError(f"{path}: incomplete WFS extract")
        entries = []
        for feature in features:
            geom = shape(feature["geometry"])
            if not geom.is_valid:
                geom = shapely.make_valid(geom)
            geom = geom.intersection(extent)
            if not geom.is_empty:
                props = feature["properties"]
                entries.append((feature["id"], props.get("gewname") or props.get("nam", ""),
                                props.get("gewrneu") or props.get("gfn"), geom))
        records[key] = entries
        checksums[key] = digest(path)
    return records, checksums


class Reaches:
    def __init__(self, bodies, stages):
        self.bodies = bodies
        self.stages = stages
        self.parts = {key: key for key in bodies}
        self.members = {key: [key] for key in bodies}

    def root(self, key):
        while self.parts[key] != key:
            key = self.parts[key]
        return key

    def join(self, start, end):
        a = self.root(start)
        b = self.root(end)
        if a == b:
            return True
        all_members = self.members[a] + self.members[b]
        heights = [self.stages[key] for key in all_members]
        if max(heights) - min(heights) > MAX_CONNECTED_STAGE_SPREAD_M + 1e-8:
            return False
        self.parts[b] = a
        self.members[a] = all_members
        del self.members[b]
        return True

    def report(self, entries, gauge_candidates):
        output = []
        for serial, members in enumerate(sorted((sorted(group) for group in self.members.values() if len(group) > 1)), 1):
            values = [self.stages[key] for key in members]
            registered = {entries[key]["registeredStageM"] for key in members if entries[key]["registeredStageM"] is not None}
            level = (next(iter(registered)) if len(registered) == 1 else sorted(values)[len(values) // 2])
            matches = [station for station in gauge_candidates if len(station["coveringWaterBodyIds"]) == 1
                       and station["coveringWaterBodyIds"][0] in members and station["status"] == "point_has_unambiguous_water_body"
                       and all(abs(station["stageM"] - value) <= MAX_CONNECTED_STAGE_SPREAD_M + 1e-8 for value in values)]
            gauge_levels = {station["stageM"] for station in matches}
            basis = "shared_registered_gauge" if len(registered) == 1 else "compatible_dem_stages_requires_review"
            if not registered and len(gauge_levels) == 1:
                level, basis = next(iter(gauge_levels)), "historic_gauge_on_same_unambiguous_lock_free_reach"
            output.append({
                "reachId": f"water-reach-{serial:03d}", "waterBodyIds": members,
                "names": sorted({entries[key]["name"] for key in members if entries[key]["name"]}),
                "districtIds": sorted({district for key in members for district in entries[key]["districtIds"]}),
                "suggestedCommonStageM": level, "memberStageRangeM": [min(values), max(values)],
                "commonStageBasis": basis, "compatibleHistoricGaugeIds": [station["id"] for station in matches],
                "status": "mapped_water_continuity_requires_native_travel_test",
            })
        return output


def wet_contacts(bodies, stages, locked):
    keys, polygons = zip(*[(key, layer) for key, layer in bodies.items()])
    index = shapely.STRtree(polygons)
    reaches = Reaches(bodies, stages)
    entries = []
    for left, polygon in enumerate(polygons):
        for right in index.query(polygon, predicate="intersects"):
            if right <= left:
                continue
            start, end = keys[left], keys[right]
            other = polygons[right]
            intersection = polygon.intersection(other)
            if intersection.area < 24 and polygon.boundary.intersection(other.boundary).length < 8:
                continue
            if locked.intersects(polygon) or locked.intersects(other):
                status = "near_lock_reach_needs_partition"
            elif start not in stages or end not in stages:
                status = "unknown_or_nonflat_water_stage"
            elif reaches.join(start, end):
                status = "connected_stage_candidate"
            else:
                status = "incompatible_stages_keep_separate"
            point = intersection.representative_point()
            entries.append({"waterBodyIds": [start, end], "overlapM2": round(intersection.area, 2),
                            "junctionEpsg25833": [round(point.x, 3), round(point.y, 3)], "status": status})
    return reaches, entries


def official_layer_report(records, districts, index, polygons):
    geom_features = []
    district_counts = defaultdict(Counter)
    class_counts = Counter()
    for layer_name, entries in records.items():
        classification = LAYERS[layer_name]
        class_counts[classification] += len(entries)
        for ident, name, reference, geom in entries:
            districts_here = [key for key, area in districts if geom.intersects(area)]
            for key in districts_here:
                district_counts[key][classification] += 1
            props = {"sourceLayer": layer_name, "officialId": ident, "officialWaterId": reference, "name": name,
                     "class": classification, "districtIds": districts_here}
            if layer_name in (OPEN_SURFACE, *ALKIS_OPEN) and geom.area:
                osm_hits = [geom.intersection(polygons[item]) for item in index.query(geom, predicate="intersects")]
                overlapping = shapely.union_all(osm_hits).area
                props.update(mappedAreaM2=round(geom.area, 2), osmOverlapPercent=round(100 * overlapping / geom.area, 2))
            geom_features.append({"type": "Feature", "properties": props, "geometry": mapping(geom)})
    return geom_features, class_counts, {key: district_counts[key] for key, _ in districts}


def station_matches(path, bodies, locks, stages):
    if path is None:
        return []
    gauge_data = json.loads(path.read_text(encoding="utf-8"))
    keys, polygons = zip(*bodies.items())
    index = shapely.STRtree(polygons)
    project = Transformer.from_crs(4326, 25833, always_xy=True)
    candidates = []
    for station in gauge_data["stations"]:
        position = Point(*project.transform(station["lon"], station["lat"]))
        covers = sorted(keys[item] for item in index.query(position, predicate="covered_by"))
        status = ("gauge_in_lock_clearance_no_automatic_stage" if locks.intersects(position) else
                  "point_has_unambiguous_water_body" if len(covers) == 1 else "shore_bank_or_ambiguous_needs_manual_segment")
        level = station["stage_m_nhn"]
        candidates.append({
            "id": station["id"], "name": station["name"], "water": station["water"], "stageM": level,
            "positionEpsg25833": [round(position.x, 3), round(position.y, 3)],
            "from": station["from"], "to": station["to"], "gaugeZero": station["gauge_zero"],
            "source": gauge_data["source"], "reference": gauge_data["reference"], "status": status,
            "coveringWaterBodyIds": covers, "localDemOrRegisteredStageM": {key: stages.get(key) for key in covers},
        })
    return candidates


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("network", "dem", "districts", "official", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--gauges", type=Path, help="Historic WSV stage observations with coordinates and uncertainty")
    args = parser.parse_args()
    metadata = json.loads((args.network / "network-manifest.json").read_text(encoding="utf-8"))
    extent = box(*metadata["sourceBounds"])
    dem = json.loads(args.dem.read_text(encoding="utf-8"))
    entries = {row["osmId"]: row for row in dem["waterBodies"]}
    bodies = {key: geom for key, _, _, geom in water_bodies(args.network, metadata)}
    if bodies.keys() != entries.keys():
        raise ValueError("Stage inventory and source must describe the same complete water network")
    district_data = json.loads(args.districts.read_text(encoding="utf-8"))
    if district_data["crs"]["properties"]["name"] != CRS:
        raise ValueError("Use the normalized EPSG:25833 ALKIS districts")
    districts = [(row["id"], shape(row["geometry"])) for row in district_data["features"]]
    records, hashes = load_layers(args.official, extent)
    locks = shapely.union_all([geom.buffer(LOCK_CLEARANCE_M) for _, _, _, geom in records[LOCKS]])
    shapely.prepare(locks)
    stages = {key: row["registeredStageM"] if row["registeredStageM"] is not None else row["estimatedStageM"]
              for key, row in entries.items() if row["registeredStageM"] is not None or row.get("estimatedStageM") is not None}
    reaches, contacts = wet_contacts(bodies, stages, locks)
    gauge_candidates = station_matches(args.gauges, bodies, locks, stages)
    groups = reaches.report(entries, gauge_candidates)
    polygons = list(bodies.values())
    features, classes, district_classes = official_layer_report(records, districts, shapely.STRtree(polygons), polygons)
    args.out.mkdir(parents=True, exist_ok=False)
    json_file(args.out / "berlin-water-reaches.json", {
        "world": dem["world"], "status": "source_geography_only_no_native_water_claim", "crs": CRS,
        "sourceHeightSha256": dem["sourceHeightSha256"], "officialLayerSha256": hashes,
        "lockedBufferM": LOCK_CLEARANCE_M, "maxCommonStageSpreadM": MAX_CONNECTED_STAGE_SPREAD_M,
        "officialFeatureClasses": classes, "officialDistrictClasses": district_classes,
        "contactStatusCounts": dict(Counter(row["status"] for row in contacts)),
        "stageContacts": contacts, "levelCompatibleReaches": groups,
        "historicGaugeMatches": gauge_candidates, "historicGaugeSourceSha256": digest(args.gauges) if args.gauges else None,
        "bodiesNeedingLockPartition": [key for key, geometry in bodies.items() if locks.intersects(geometry)],
    })
    json_file(args.out / "berlin-official-hydrology-epsg25833.geojson", {
        "type": "FeatureCollection", "crs": {"type": "name", "properties": {"name": CRS}},
        "officialAttribution": "© Geoportal Berlin", "officialLicense": ALKIS_LICENSE,
        "osmAttribution": metadata["attribution"], "features": features,
    })
    print(f"{len(features)} official hydrology features, {len(contacts)} mapped wet contacts, {len(groups)} compatible stage reaches")


if __name__ == "__main__":
    main()
