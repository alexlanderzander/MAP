"""Corroborate optional OSM building attributes against the surveyed LoD2 footprint."""

import argparse
import hashlib
import json
from pathlib import Path
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

from pyproj import Transformer
from shapely.geometry import LineString, Point, Polygon, mapping, shape
from shapely.ops import polygonize, unary_union

from source import load_building


FIXTURES = Path(__file__).resolve().parent / "fixtures"
API = "https://api.openstreetmap.org/api/0.6"
WGS = Transformer.from_crs(25833, 4326, always_xy=True)
UTM = Transformer.from_crs(4326, 25833, always_xy=True)
MIN_IOU = 0.75
MIN_MARGIN = 0.15
TAG_KEYS = {"building", "building:part", "building:levels", "building:use", "building:material",
            "building:colour", "roof:shape", "start_date", "facade:material", "facade:colour"}


def surveyed(building):
    east, north = building["origin_utm"][:2]
    return Polygon([(east + x, north + y) for x, y in building["footprint"]])


def refresh(building):
    """Fetch a small OSM API map and complete nearby building multipolygons when needed."""
    target = surveyed(building)
    bounds = WGS.transform_bounds(*target.buffer(25).bounds)
    bbox = ",".join(f"{value:.7f}" for value in bounds)
    sources = []
    nodes, ways, relations = {}, {}, {}

    def fetch(url):
        request = Request(url, headers={"User-Agent": "Berlin-DayZ-pilot/1.0 (https://github.com/alexlanderzander/MAP)"})
        with urlopen(request, timeout=40) as response:
            body = response.read()
        sources.append({"url": url, "sha256": hashlib.sha256(body).hexdigest()})
        for element in ET.fromstring(body):
            index = {"node": nodes, "way": ways, "relation": relations}.get(element.tag)
            if index is not None:
                index[element.get("id")] = element

    def tags(element):
        return {tag.get("k"): tag.get("v") for tag in element.findall("tag")}

    def xy(node):
        x, y = UTM.transform(float(node.get("lon")), float(node.get("lat")))
        return round(x, 3), round(y, 3)

    def coords(way_id):
        return [xy(nodes[n.get("ref")]) for n in ways[way_id].findall("nd")]

    def save(element, geometry, members):
        if not geometry.is_valid or geometry.is_empty or not geometry.intersects(target.buffer(3)):
            return
        member_nodes = {nd.get("ref") for way in members for nd in ways[way].findall("nd")}
        entrances = [{"id": n, "utm": xy(nodes[n]), "type": tags(nodes[n])["entrance"]}
                     for n in sorted(member_nodes) if tags(nodes[n]).get("entrance") not in (None, "no")]
        candidates.append({"id": f"{element.tag}/{element.get('id')}", "version": int(element.get("version")),
                           "timestamp": element.get("timestamp"), "geometry": mapping(geometry),
                           "tags": {k: v for k, v in tags(element).items() if k in TAG_KEYS}, "entrances": entrances})

    fetch(f"{API}/map?bbox={bbox}")
    candidates = []
    for relation in list(relations.values()):
        attributes = tags(relation)
        if attributes.get("type") != "multipolygon" or not (attributes.get("building") or attributes.get("building:part")):
            continue
        members = {m.get("ref"): m.get("role", "") for m in relation.findall("member") if m.get("type") == "way"}
        if any(i not in ways for i in members):
            fetch(f"{API}/relation/{relation.get('id')}/full")
            latest = relations[relation.get("id")]
            if latest.get("version") != relation.get("version"):
                raise ValueError("OSM relation changed during snapshot acquisition, retry the lookup")
        outer = [LineString(coords(i)) for i, role in members.items() if role in ("", "outer")]
        inner = [LineString(coords(i)) for i, role in members.items() if role == "inner"]
        geometry = unary_union(list(polygonize(outer))).difference(unary_union(list(polygonize(inner))))
        save(relation, geometry, members)
    for way_id, way in sorted(ways.items()):
        attributes = tags(way)
        if not (attributes.get("building") or attributes.get("building:part")):
            continue
        ring = coords(way_id)
        if len(ring) >= 4 and ring[0] == ring[-1]:
            save(way, Polygon(ring), [way_id])
    return {"schema": 1, "building_id": building["id"], "crs": "EPSG:25833", "sources": sources,
            "attribution": "© OpenStreetMap contributors", "license": "https://www.openstreetmap.org/copyright",
            "candidates": sorted(candidates, key=lambda c: c["id"])}


def match(building, candidates):
    target = surveyed(building)
    ranked = []
    for candidate in candidates:
        footprint = shape(candidate["geometry"])
        overlap = target.intersection(footprint).area
        if overlap <= 0:
            continue
        iou = overlap / target.union(footprint).area
        ranked.append({"id": candidate["id"], "version": candidate["version"], "iou": iou,
                       "target_coverage": overlap / target.area, "osm_coverage": overlap / footprint.area,
                       "url": f"https://www.openstreetmap.org/{candidate['id']}/history/{candidate['version']}"})
    ranked.sort(key=lambda item: (-item["iou"], item["id"]))
    if not ranked:
        return "no_overlap", ranked
    if ranked[0]["iou"] < MIN_IOU:
        return "insufficient_overlap", ranked
    if len(ranked) > 1 and ranked[0]["iou"] - ranked[1]["iou"] < MIN_MARGIN:
        return "ambiguous", ranked
    return "matched", ranked


def enrich(building, snapshot_path=None):
    """Only a unique close footprint match may contribute attributes or entrance points."""
    path = snapshot_path or FIXTURES / f"{building['id']}-osm.json"
    if not Path(path).is_file() and snapshot_path is None:
        snapshot = refresh(building)
    else:
        snapshot = json.loads(Path(path).read_text(encoding="utf-8"))
    if (snapshot["schema"], snapshot["building_id"], snapshot["crs"]) != (1, building["id"], building["crs"]):
        raise ValueError("OSM evidence snapshot differs from target ID or CRS")
    status, ranked = match(building, snapshot["candidates"])
    report = {key: snapshot[key] for key in ("building_id", "attribution", "license", "sources")}
    report.update(status=status, ranked=ranked, min_iou=MIN_IOU, min_margin=MIN_MARGIN,
                  added_tags={}, entrances=[])
    result = dict(building, tags=dict(building["tags"]))
    if status == "matched":
        best = next(c for c in snapshot["candidates"] if c["id"] == ranked[0]["id"])
        for key, value in sorted(best["tags"].items()):
            key = {"facade:material": "building:material", "facade:colour": "building:colour"}.get(key, key)
            if key not in result["tags"]:
                result["tags"][key] = value
                report["added_tags"][key] = value
        boundary = surveyed(building).boundary
        report["entrances"] = [node for node in best["entrances"] if boundary.distance(Point(node["utm"])) <= 1.0]
    return result, report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--building", type=Path, help="LoD2 source record, defaults to the pilot building")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    snapshot = refresh(load_building(args.building))
    args.out.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
