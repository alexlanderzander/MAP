#!/usr/bin/env python3
"""Normalize Berlin's ALKIS boundaries and write native DayZ neighborhood labels."""

import argparse
import hashlib
import json
from pathlib import Path

from shapely.geometry import MultiPolygon, Polygon, box, shape


ROOT = Path(__file__).resolve().parents[3]
CRS = "urn:ogc:def:crs:EPSG::25833"
DISTRICT_SOURCE = "https://gdi.berlin.de/services/wfs/alkis_bezirke"
NEIGHBORHOOD_SOURCE = "https://gdi.berlin.de/services/wfs/alkis_ortsteile"
ALKIS_LICENSE = "https://www.govdata.de/dl-de/zero-2-0"


def load_features(path, minimum):
    collection = json.loads(path.read_text(encoding="utf-8"))
    features = collection["features"]
    if collection["type"] != "FeatureCollection" or collection["crs"]["properties"]["name"] != CRS:
        raise ValueError(f"{path}: expected an ALKIS FeatureCollection in EPSG:25833")
    if len(features) < minimum or collection["numberMatched"] != len(features):
        raise ValueError(f"{path}: incomplete WFS response")
    return features


def feature(record, key, name, **details):
    if not name or not name.strip():
        raise ValueError(f"Missing ALKIS name for {key}")
    geometry = shape(record["geometry"])
    if not isinstance(geometry, (MultiPolygon, Polygon)) or geometry.is_empty or not geometry.is_valid:
        raise ValueError(f"Invalid polygon for ALKIS {key} {name}")
    return {
        "type": "Feature",
        "id": key,
        "properties": {"id": key, "name": name, "alkisId": record["id"], **details},
        "geometry": record["geometry"],
    }


def normalize(district_source, neighborhood_source, frame):
    districts = {}
    official_ids = {}
    extent = box(*frame["bbox"])
    for item in load_features(district_source, 12):
        props = item["properties"]
        zone = f"{int(props['gem']):02d}"
        if zone in districts or props["name"] in official_ids:
            raise ValueError(f"Duplicate ALKIS district {zone}")
        districts[zone] = feature(item, zone, props["namgem"], municipalityKey=props["name"])
        if not extent.covers(shape(districts[zone]["geometry"])):
            raise ValueError(f"District {zone} extends beyond the BerlinFull terrain")
        official_ids[props["name"]] = zone
    if set(districts) != {f"{i:02d}" for i in range(1, 13)}:
        raise ValueError("Berlin district IDs must be exactly 01 to 12")

    neighborhoods = {}
    district_geometries = {key: shape(entry["geometry"]) for key, entry in districts.items()}
    for item in load_features(neighborhood_source, 97):
        props = item["properties"]
        code = props["sch"]
        zone = official_ids[code[:8]]
        if code in neighborhoods:
            raise ValueError(f"Duplicate ALKIS neighborhood {code}")
        entry = feature(item, code, props["nam"], districtId=zone, statisticsKey=code[-4:])
        geometry = shape(entry["geometry"])
        if not extent.covers(geometry) or not district_geometries[zone].buffer(1).covers(geometry):
            raise ValueError(f"Neighborhood {code} extends beyond its assigned district or terrain")
        neighborhoods[code] = entry
    wannsee = neighborhoods.get("110000060607")
    if wannsee is None or wannsee["properties"]["name"] != "Wannsee":
        raise ValueError("Official Wannsee neighborhood 0607 is missing")

    return [districts[key] for key in sorted(districts)], [neighborhoods[key] for key in sorted(neighborhoods)]


def write_collection(path, features, source):
    content = {
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": CRS}},
        "source": source,
        "attribution": "© Geoportal Berlin, dl-de/zero-2-0",
        "license": ALKIS_LICENSE,
        "features": features,
    }
    path.write_text(json.dumps(content, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")


def write_wayfinding(base_labels, neighborhoods, frame, out):
    metadata = json.loads((base_labels / "labels.json").read_text(encoding="utf-8"))
    if any(metadata[key] != frame[key] for key in ("world", "crs", "bbox", "terrainBuilderOrigin")):
        raise ValueError("Existing wayfinding and new neighborhood labels have different terrain bounds")
    old_include = (base_labels / "cfgNames.hpp").read_bytes()
    if hashlib.sha256(old_include).hexdigest() != metadata["cfgNamesSha256"]:
        raise ValueError("Existing wayfinding include has a wrong checksum")

    out.mkdir()
    west, south, _, _ = frame["bbox"]
    classes = [old_include.decode("utf-8-sig").rstrip()]
    for item in neighborhoods:
        info = item["properties"]
        point = shape(item["geometry"]).representative_point()
        key = f"alkisOrtsteil{info['statisticsKey']}"
        position = [round(point.x - west, 2), round(point.y - south, 2)]
        metadata["labels"].append({
            "id": key, "name": info["name"], "type": "Local", "group": "neighborhood",
            "position": position, "districtId": info["districtId"], "alkisKey": info["id"],
        })
        label = info["name"].replace('"', '""')
        classes.append(
            f'class {key}\n{{\n    name = "{label}";\n'
            f"    position[] = {{{position[0]:.2f}, {position[1]:.2f}}};\n"
            '    type = "Local";\n};'
        )
    include = ("\n\n".join(classes) + "\n").encode()
    (out / "cfgNames.hpp").write_bytes(include)
    metadata.update({
        "neighborhoodCount": len(neighborhoods),
        "sourceNeighborhoods": NEIGHBORHOOD_SOURCE,
        "sourceNeighborhoodAttribution": "© Geoportal Berlin, dl-de/zero-2-0",
        "sourceNeighborhoodLicense": ALKIS_LICENSE,
        "cfgNamesSha256": hashlib.sha256(include).hexdigest(),
    })
    (out / "labels.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--districts", type=Path, required=True)
    parser.add_argument("--neighborhoods", type=Path, required=True)
    parser.add_argument("--base-labels", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    frame = json.loads((ROOT / "DataSources/berlin_dayz_area.json").read_text(encoding="utf-8"))
    districts, neighborhoods = normalize(args.districts, args.neighborhoods, frame)
    args.out.mkdir(parents=True, exist_ok=False)
    write_collection(args.out / "berlin-districts-epsg25833.geojson", districts, DISTRICT_SOURCE)
    write_collection(args.out / "berlin-neighborhoods-epsg25833.geojson", neighborhoods, NEIGHBORHOOD_SOURCE)
    if args.base_labels:
        write_wayfinding(args.base_labels, neighborhoods, frame, args.out / "Wayfinding")
    print(f"BerlinFull: {len(districts)} districts and {len(neighborhoods)} ALKIS neighborhoods, including Wannsee 0607")


if __name__ == "__main__":
    main()
