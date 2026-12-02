#!/usr/bin/env python3
"""Generate verified native BerlinFull map labels from Berlin OSM geometry."""

import argparse
from itertools import combinations
import json
import math
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from osgeo import gdal, ogr
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from build import districts, district_name_records, load_area, open_features, polygon_rings, sha256, write_world_names


OSM_ATTRIBUTION = "© OpenStreetMap contributors, ODbL 1.0"
MITTE = (387700, 5819120, 392700, 5820760)


def landmark_records(layer, city, area):
    source = json.loads((HERE / "catalog.json").read_text(encoding="utf-8"))
    lod2 = json.loads((HERE.parent / "native_landmarks" / "catalog.json").read_text(encoding="utf-8"))
    citygml = {entry["osmMatch"]["url"]: entry for entry in lod2}
    ways = ", ".join(f"'{entry['way']}'" for entry in source if "way" in entry)
    relations = ", ".join(f"'{entry['relation']}'" for entry in source if "relation" in entry)
    layer.SetAttributeFilter(f"osm_way_id IN ({ways}) OR osm_id IN ({relations})")
    by_id = {}
    for feature in layer:
        key = ("way", int(feature["osm_way_id"])) if feature["osm_way_id"] else ("relation", int(feature["osm_id"]))
        if key in by_id:
            raise ValueError(f"Duplicate landmark source {key}")
        by_id[key] = (feature["name"], feature.GetGeometryRef().Clone())
    layer.SetAttributeFilter(None)
    west, south, east, north = area["bbox"]
    labels = []
    for entry in source:
        kind = "way" if "way" in entry else "relation"
        identifier = entry[kind]
        source_name, shape = by_id.get((kind, identifier), (None, None))
        if source_name != entry["name"]:
            raise ValueError(f"Missing or renamed OSM landmark {kind}/{identifier}: {entry['name']}")
        anchor = shape.PointOnSurface()
        e, n = anchor.GetX(), anchor.GetY()
        if not (west < e < east and south < n < north and city.Contains(anchor) and shape.Contains(anchor)):
            raise ValueError(f"Landmark anchor is not on its Berlin footprint: {entry['name']}")
        url = f"https://www.openstreetmap.org/{kind}/{identifier}"
        record = {"id": f"location_{kind}{identifier}", "name": source_name,
                  "type": entry.get("type", "Local"), "group": entry["group"],
                  "position": [round(e - west, 2), round(n - south, 2)], "source": url}
        if url in citygml:
            reference = citygml[url]
            left, bottom, right, top = reference["bounds"]
            if not (left <= e <= right and bottom <= n <= top):
                raise ValueError(f"Landmark anchor differs from its surveyed LoD2 bounds: {source_name}")
            record["cityGmlId"] = reference["cityGmlId"]
        if "sector" in entry:
            record["riffySector"] = entry["sector"]
        labels.append(record)
    return labels


def overlap(bounds, other):
    return bounds[0] < other[2] and other[0] < bounds[2] and bounds[1] < other[3] and other[1] < bounds[3]


def preview(path, satellite, view, map_bounds, records, heading, city=None):
    width = 1280
    west, south, east, north = view
    origin_e, origin_n, map_east, map_north = map_bounds
    height = round(width * (north - south) / (east - west))
    x_scale = satellite.width / (map_east - origin_e)
    y_scale = satellite.height / (map_north - origin_n)
    crop = ((west - origin_e) * x_scale, (map_north - north) * y_scale,
            (east - origin_e) * x_scale, (map_north - south) * y_scale)
    background = satellite.crop(crop).resize((width, height), Image.Resampling.BOX).convert("RGB")
    background = Image.blend(background, Image.new("RGB", background.size, "#1c2625"), 0.43)
    pad = 18
    top = 72
    canvas = Image.new("RGB", (width + 2 * pad, height + top + 44), "#1c2625")
    canvas.paste(background, (pad, top))
    draw = ImageDraw.Draw(canvas)
    title = ImageFont.truetype("DejaVuSans-Bold.ttf", 28)
    district = ImageFont.truetype("DejaVuSans-Bold.ttf", 15)
    local = ImageFont.truetype("DejaVuSans.ttf", 15)
    draw.text((pad, 9), heading, font=title, fill="#ffffff")
    draw.text((pad, 47), "Kartendaten-Vorschau · Norden oben", font=local, fill="#d2dfd8")

    def screen(e, n):
        return pad + (e - west) * width / (east - west), top + (north - n) * height / (north - south)

    if city is not None:
        for ring in polygon_rings(city):
            draw.line([screen(e, n) for e, n, *_ in ring], fill="#e1dcab", width=2)
    occupied = []
    for record in records:
        x, z = record["position"]
        px, py = screen(origin_e + x, origin_n + z)
        name = record["name"]
        major = record["type"] == "City"
        font = district if major else local
        shade = "#ffffff" if major else "#ffe5a7"
        draw.ellipse((px - 2, py - 2, px + 2, py + 2), fill=shade)
        for dy in (7, -21, 24, -39, 43, -58):
            label = (px, py + dy)
            box = draw.textbbox(label, name, font=font, anchor="mt", stroke_width=3)
            if pad <= box[0] and box[2] <= pad + width and top <= box[1] and box[3] <= top + height:
                if not any(overlap(box, previous) for previous in occupied):
                    draw.text(label, name, font=font, anchor="mt", fill=shade, stroke_width=2, stroke_fill="#172623")
                    occupied.append(box)
                    break
        else:
            raise ValueError(f"Preview cannot fit label: {name}")
    draw.text((pad, top + height + 12), OSM_ATTRIBUTION, font=local, fill="#d2dfd8")
    canvas.save(path)


def build(osm, terrain, out, temp):
    area = load_area()
    existing = json.loads((terrain / "manifest.json").read_text(encoding="utf-8"))
    if any(existing.get(field) != area[field] for field in ("world", "bbox", "terrainBuilderOrigin", "crs")):
        raise ValueError("Wayfinding requires the BerlinFull terrain frame")
    source = open_features(osm, temp)
    polygons = source.GetLayerByName("multipolygons")
    city, boroughs = districts(polygons, area)
    broad = district_name_records(boroughs, area)
    landmarks = landmark_records(polygons, city, area)
    records = broad + landmarks
    spacing = min(math.dist(first["position"], second["position"]) for first, second in combinations(landmarks, 2))
    if spacing < 200:
        raise ValueError(f"Orientation labels are too close together ({spacing:.1f} m)")
    write_world_names(out / "cfgNames.base.hpp", broad)
    include = out / "cfgNames.hpp"
    write_world_names(include, records)
    report = {key: area[key] for key in ("world", "bbox", "terrainBuilderOrigin", "crs")}
    report.update({"districtCount": len(broad), "landmarkCount": len(landmarks),
                   "minimumLandmarkSpacingMetres": round(spacing, 1),
                   "sourceOsm": osm.name, "sourceOsmAttribution": OSM_ATTRIBUTION,
                   "cfgNamesSha256": sha256(include), "labels": records})
    (out / "labels.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with Image.open(terrain / "satellite_lco.png") as satellite:
        preview(out / "Berlin-Kartenbeschriftung.png", satellite, area["bbox"], area["bbox"],
                [record for record in records if record["group"] != "mitte"], "Berlin · 12 Bezirke", city)
        preview(out / "Mitte-Kartenbeschriftung.png", satellite, MITTE, area["bbox"],
                [record for record in landmarks if record["group"] == "mitte"], "Berlin-Mitte · Orientierung")
    return len(broad), len(landmarks)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("osm", "terrain", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        parser.error("--out must be a new directory")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    gdal.UseExceptions()
    ogr.UseExceptions()
    try:
        with TemporaryDirectory(dir=args.out.parent) as temp:
            root = Path(temp)
            destination = root / "labels"
            destination.mkdir()
            districts_count, landmarks_count = build(args.osm, args.terrain, destination, root)
            destination.rename(args.out)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Could not prepare Berlin map labels: {error}\n")
    print(f"BerlinFull labels: {districts_count} districts and {landmarks_count} orientation landmarks.")


if __name__ == "__main__":
    main()
