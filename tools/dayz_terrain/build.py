#!/usr/bin/env python3
"""Export the full Berlin map frame as source files for DayZ Terrain Builder."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from shutil import copytree
import tempfile
from xml.etree import ElementTree as ET

import numpy as np
from osgeo import gdal, ogr, osr
from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[2]
AREA_PATH = ROOT / "DataSources/berlin_dayz_area.json"
HACKESCHER_PATH = ROOT / "DataSources/hackescher_markt_area.json"
ADDON_PATH = ROOT / "DayZ/berlinfull"
SOURCE_ATTRIBUTION = (
    "Elevation: © GeoBasis-DE/LGB, dl-de/by-2-0 (modified); "
    "© Geoportal Berlin, dl-de/zero-2-0"
)
OSM_ATTRIBUTION = "© OpenStreetMap contributors, ODbL 1.0"
SURFACES = [
    ("cp_grass", (172, 211, 115), (125, 139, 99)),
    ("cp_conifer_common1", (0, 255, 255), (68, 96, 71)),
    ("cp_concrete1", (255, 0, 255), (171, 162, 146)),
    ("cp_concrete1", (255, 0, 255), (212, 202, 182)),
    ("cp_gravel", (127, 127, 127), (79, 125, 146)),
]
TREES = ("t_BetulaPendula_2f", "t_PinusSylvestris_2f")
BUILDINGS = ("House_1W03", "HouseBlock_2F1", "HouseBlock_3F1", "Workshop3")


def load_area():
    area = json.loads(AREA_PATH.read_text(encoding="utf-8"))
    west, south, east, north = area["bbox"]
    size = area["terrainGrid"] * area["cellMeters"]
    if (east - west, north - south) != (size, size):
        raise ValueError("Berlin bounds and terrain sampler disagree")
    area["boxSize"] = size
    return area


def raster(width, bounds):
    west, south, east, north = bounds
    dataset = gdal.GetDriverByName("MEM").Create("", width, width, 1, gdal.GDT_Byte)
    dataset.SetGeoTransform((west, (east - west) / width, 0, north, 0, (south - north) / width))
    dataset.SetProjection(projection())
    return dataset


def projection():
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(25833)
    return srs.ExportToWkt()


def load_height(paths, out, area):
    dem = gdal.BuildVRT("", [str(path) for path in paths])
    count = area["terrainGrid"]
    step = area["cellMeters"]
    options = dict(
        format="GTiff", dstSRS=area["crs"], outputBounds=area["bbox"], width=count,
        height=count, dstNodata=-9999, resampleAlg="bilinear",
        outputType=gdal.GDT_Float32, creationOptions=["COMPRESS=DEFLATE", "PREDICTOR=3", "TILED=YES"],
    )
    heightmap = gdal.Warp(str(out / "berlin-height.tif"), dem, **options)
    heights = heightmap.ReadAsArray()
    if not np.isfinite(heights).all() or np.any(heights == -9999):
        raise ValueError("Height data does not fully cover the Berlin map frame")

    x, z = area["terrainBuilderOrigin"]
    with (out / "heightmap.asc").open("w", encoding="ascii", newline="\n") as file:
        file.write(f"ncols {count}\nnrows {count}\nxllcorner {x}\nyllcorner {z}\n"
                   f"cellsize {step}\nNODATA_value -9999\n")
        np.savetxt(file, heights, fmt="%.3f")
    return heights


def open_features(osm, directory):
    if osm.suffix.lower() == ".gpkg":
        source = gdal.OpenEx(str(osm), gdal.OF_VECTOR)
    else:
        target = directory / "berlin.gpkg"
        translated = gdal.VectorTranslate(
            str(target), str(osm), format="GPKG", dstSRS="EPSG:25833",
            layers=["lines", "multipolygons", "points"],
        )
        translated = None
        source = gdal.OpenEx(str(target), gdal.OF_VECTOR)
    reference = osr.SpatialReference()
    reference.ImportFromEPSG(25833)
    for name in ("lines", "multipolygons", "points"):
        layer = source.GetLayerByName(name)
        if layer is None or not layer.GetSpatialRef().IsSame(reference):
            raise ValueError(f"{name} must be present in EPSG:25833")
    return source


def districts(polygons, area):
    expected_names = set(area["districts"])
    result = {}
    city = None
    west, south, east, north = area["bbox"]
    polygons.SetAttributeFilter("boundary = 'administrative' AND admin_level IN ('4', '9')")
    for record in polygons:
        geometry = record.GetGeometryRef()
        if record["osm_id"] == area["cityBoundaryOsmId"]:
            city = geometry.Clone()
        if record["name"] in expected_names:
            result[record["name"]] = geometry.Clone()
    polygons.SetAttributeFilter(None)
    if city is None or result.keys() != expected_names:
        raise ValueError("Source must contain Berlin's city boundary and all 12 districts")
    for name, geometry in {"Berlin": city, **result}.items():
        left, right, bottom, top = geometry.GetEnvelope()
        if not (west < left < right < east and south < bottom < top < north):
            raise ValueError(f"District outside map frame: {name}")
    return city, result


def burn(target, layer, filter_expression, value, all_touched=False):
    layer.SetAttributeFilter(filter_expression)
    settings = ["ALL_TOUCHED=TRUE"] if all_touched else []
    gdal.RasterizeLayer(target, [1], layer, burn_values=[value], options=settings)
    layer.SetAttributeFilter(None)


def surface_maps(source, out, area):
    target = raster(area["textureGrid"], area["bbox"])
    polygons = source.GetLayerByName("multipolygons")
    lines = source.GetLayerByName("lines")
    burn(target, polygons, "natural = 'wood' OR landuse = 'forest'", 1)
    burn(target, polygons, "landuse IN ('industrial','retail','commercial','railway') "
         "OR amenity = 'parking' OR (building IS NOT NULL AND building <> 'no')", 2)
    road_filter = (
        "highway IN ('motorway','trunk','primary','secondary','tertiary','unclassified',"
        "'residential','living_street','service','pedestrian','motorway_link','trunk_link',"
        "'primary_link','secondary_link','tertiary_link') "
        """AND COALESCE(other_tags, '') NOT LIKE '%"tunnel"=>"yes"%'"""
    )
    burn(target, lines, road_filter, 3, all_touched=True)
    burn(target, polygons, "natural IN ('water','bay') OR landuse = 'reservoir' "
         """OR COALESCE(other_tags, '') LIKE '%"waterway"=>"riverbank"%'""", 4)
    classes = target.ReadAsArray()
    if set(np.unique(classes)) != set(range(len(SURFACES))):
        raise ValueError("One or more Berlin surface classes are missing")

    mask = np.array([entry[1] for entry in SURFACES], dtype=np.uint8)[classes]
    Image.fromarray(mask).save(out / "mask_lca.png")
    satellite = np.array([entry[2] for entry in SURFACES], dtype=np.uint8)[classes]
    Image.fromarray(satellite).save(out / "satellite_lco.png")
    return classes, dict(zip(("grass", "forest", "urban", "road", "water"),
                             map(int, np.bincount(classes.ravel()))))


def terrain_height(heights, area, x, z):
    step = area["cellMeters"]
    col = min(max(x / step - 0.5, 0), heights.shape[1] - 1)
    row = min(max(heights.shape[0] - z / step - 0.5, 0), heights.shape[0] - 1)
    x0, z0 = int(col), int(row)
    x1, z1 = min(x0 + 1, heights.shape[1] - 1), min(z0 + 1, heights.shape[0] - 1)
    u, v = col - x0, row - z0
    return float((1 - v) * ((1 - u) * heights[z0, x0] + u * heights[z0, x1])
                 + v * ((1 - u) * heights[z1, x0] + u * heights[z1, x1]))


def footprint_axes(geometry):
    if geometry.GetGeometryName() == "MULTIPOLYGON":
        geometry = max((geometry.GetGeometryRef(i) for i in range(geometry.GetGeometryCount())),
                       key=lambda part: part.GetArea())
    if geometry.GetGeometryName() != "POLYGON" or not geometry.GetGeometryCount():
        return None
    points = geometry.GetGeometryRef(0).GetPoints()
    if len(points) < 4:
        return None
    edges = [(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:])]
    dx, dz = max(edges, key=lambda edge: edge[0] ** 2 + edge[1] ** 2)
    length = math.hypot(dx, dz)
    if length <= 0:
        return None
    u, v = dx / length, dz / length
    along = [u * x + v * z for x, z in points]
    across = [-v * x + u * z for x, z in points]
    return (math.degrees(math.atan2(dx, dz)) % 180, max(along) - min(along),
            max(across) - min(across), geometry.PointOnSurface())


def building_candidates(polygons, area, surface):
    west, south, east, north = area["bbox"]
    inner_west, inner_south, inner_east, inner_north = json.loads(
        HACKESCHER_PATH.read_text(encoding="utf-8")
    )["bbox"]
    center_x = (inner_west + inner_east) / 2 - west
    center_z = (inner_south + inner_north) / 2 - south
    polygons.SetSpatialFilterRect(west, south, east, north)
    polygons.SetAttributeFilter(
        "building IS NOT NULL AND building NOT IN "
        "('no','roof','garage','garages','shed','greenhouse','carport','hut','ruins','construction')"
    )
    chosen = {}
    for feature in polygons:
        geometry = feature.GetGeometryRef()
        footprint_area = geometry.GetArea()
        if footprint_area < 95:
            continue
        axes = footprint_axes(geometry)
        if axes is None:
            continue
        yaw, length, width, point = axes
        if min(length, width) < 7 or point.IsEmpty():
            continue
        x, z = point.GetX() - west, point.GetY() - south
        if not (12 < x < east - west - 12 and 12 < z < north - south - 12):
            continue
        if surface(x, z) in (3, 4):
            continue
        if feature["building"] in ("warehouse", "industrial", "manufacture"):
            template = "Workshop3"
        elif min(length, width) >= 13 and footprint_area >= 320:
            template = "HouseBlock_3F1" if footprint_area >= 480 else "HouseBlock_2F1"
        else:
            template = "House_1W03"
        central = math.hypot(x - center_x, z - center_z) < 3500
        spacing = 26 if central else 54
        key = central, int(x // spacing), int(z // spacing)
        osm_id = feature["osm_id"] or feature["osm_way_id"] or str(feature.GetFID())
        priority = (min(footprint_area, 650), osm_id)
        if key not in chosen or priority > chosen[key][0]:
            chosen[key] = (priority, (template, x, z, yaw, min(length, 28), min(width, 22)))
    polygons.SetSpatialFilter(None)
    polygons.SetAttributeFilter(None)
    return [chosen[key][1] for key in sorted(chosen)]


def placements(source, out, area, classes, heights):
    size = area["boxSize"]
    factor = area["textureGrid"] / size
    builder_east, builder_north = area["terrainBuilderOrigin"]

    def surface(x, z):
        return classes[min(int((size - z) * factor), classes.shape[0] - 1), int(x * factor)]

    buildings = building_candidates(source.GetLayerByName("multipolygons"), area, surface)
    if not buildings:
        raise ValueError("No suitable Berlin building footprints")
    with (out / "placements.csv").open("w", encoding="utf-8", newline="") as rows, \
            (out / "objects-buildings.txt").open("w", encoding="ascii") as objects:
        writer = csv.writer(rows)
        writer.writerow(("template", "x", "z", "height", "yaw", "length", "width"))
        for template, x, z, yaw, length, width in buildings:
            height = terrain_height(heights, area, x, z)
            writer.writerow((template, *(f"{value:.3f}" for value in (x, z, height, yaw, length, width))))
            objects.write(f'"{template}";{builder_east + x:.3f};{builder_north + z:.3f};'
                          f'{yaw:.3f};0;0;1;{height:.3f}\n')

    rng = np.random.default_rng(42)
    step = 38
    tree_count = 0
    with (out / "objects-trees.txt").open("w", encoding="ascii") as file:
        for x0 in range(step, size - step, step):
            for z0 in range(step, size - step, step):
                if surface(x0, z0) != 1:
                    continue
                x, z = x0 + int(rng.integers(-14, 15)), z0 + int(rng.integers(-14, 15))
                if surface(x, z) != 1:
                    continue
                tree = TREES[int(rng.integers(0, len(TREES)))]
                height = terrain_height(heights, area, x, z)
                yaw, scale = rng.uniform(0, 360), rng.uniform(0.82, 1.18)
                file.write(f'"{tree}";{builder_east + x:.3f};{builder_north + z:.3f};'
                           f'{yaw:.3f};0;0;{scale:.3f};{height:.3f}\n')
                tree_count += 1
    return len(buildings), tree_count


def template_library(samples, out):
    templates = set(BUILDINGS + TREES)
    library = ET.Element(
        "Library",
        name="BerlinFull",
        shape="rectangle",
        default_fill="-6908266",
        default_outline="-1",
        tex="0",
    )
    template_dir = samples / "Test_Terrain/source/TemplateLibs"
    for name in ("residential", "industrial", "plantsnew"):
        for template in ET.parse(template_dir / f"{name}.tml").getroot():
            if template.findtext("Name") in templates:
                library.append(template)
    if {template.findtext("Name") for template in library} != templates:
        raise ValueError("The official sample libraries are missing a Berlin model template")
    ET.indent(library, space="    ")
    ET.ElementTree(library).write(out / "BerlinFull.tml", encoding="utf-8", xml_declaration=True)


def district_name_records(district_geometries, area):
    west, south, _, _ = area["bbox"]
    records = []
    for index, (name, geometry) in enumerate(sorted(district_geometries.items())):
        point = geometry.PointOnSurface()
        # CfgWorlds Names uses DayZ X/Z, measured from the UTM origin of the map.
        records.append({"id": f"district{index:02d}", "name": name, "type": "City", "group": "district",
                        "position": [round(point.GetX() - west, 2), round(point.GetY() - south, 2)]})
    return records


def write_world_names(path, records):
    classes = []
    for entry in records:
        x, z = entry["position"]
        name = json.dumps(entry["name"], ensure_ascii=False)
        classes.append(
            f'class {entry["id"]}\n{{\n    name = {name};\n'
            f'    position[] = {{{x:.2f}, {z:.2f}}};\n    type = "{entry["type"]}";\n}};\n'
        )
    path.write_text("\n".join(classes), encoding="utf-8")


def polygon_rings(geometry):
    if geometry.GetGeometryName() == "POLYGON":
        for i in range(geometry.GetGeometryCount()):
            yield geometry.GetGeometryRef(i).GetPoints()
    else:
        for i in range(geometry.GetGeometryCount()):
            yield from polygon_rings(geometry.GetGeometryRef(i))


def overview(out, classes, heights, city, district_geometries, area):
    margin, map_size = 24, 1200
    canvas = Image.new("RGB", (map_size + margin * 2, map_size + 158), (23, 31, 31))
    pixels = np.array([entry[2] for entry in SURFACES], dtype=np.uint8)[classes[::4, ::4]]
    base = Image.fromarray(pixels).resize((map_size, map_size), Image.Resampling.BOX)
    elevation = np.asarray(Image.fromarray(heights).resize((map_size, map_size), Image.Resampling.BILINEAR))
    slope_north, slope_east = np.gradient(elevation)
    relief = np.clip(1 + (slope_north - slope_east) / 80, 0.84, 1.13)
    rgb = np.clip(np.asarray(base) * relief[:, :, None], 0, 255).astype(np.uint8)
    canvas.paste(Image.fromarray(rgb), (margin, 86))

    draw = ImageDraw.Draw(canvas)
    bold = ImageFont.truetype("DejaVuSans-Bold.ttf", 33)
    label = ImageFont.truetype("DejaVuSans-Bold.ttf", 14)
    fine = ImageFont.truetype("DejaVuSans.ttf", 14)
    draw.text((margin, 14), "Berlin · DayZ Terrain", font=bold, fill="#ffffff")
    draw.text((margin, 57), "49,152 km × 49,152 km · Stadtgrenze und 12 Bezirke · Höhenraster 12 m",
              font=fine, fill="#c6d1c9")
    west, _, _, north = area["bbox"]

    def screen(e, n):
        return margin + (e - west) * map_size / area["boxSize"], 86 + (north - n) * map_size / area["boxSize"]

    for geometry in district_geometries.values():
        for ring in polygon_rings(geometry):
            draw.line([screen(x, y) for x, y in ring], fill="#e1dcab", width=1)
    for ring in polygon_rings(city):
        draw.line([screen(x, y) for x, y in ring], fill="#fff3c2", width=3)
    for name, geometry in sorted(district_geometries.items()):
        point = geometry.PointOnSurface()
        draw.text(screen(point.GetX(), point.GetY()), name, font=label, anchor="mm",
                  fill="white", stroke_width=2, stroke_fill="#243435")

    draw.text((map_size + 2, 118), "N", font=label, anchor="mm", fill="#ffffff")
    draw.polygon(((map_size + 2, 131), (map_size - 4, 150), (map_size + 8, 150)), fill="#ffffff")
    scale = map_size * 5000 / area["boxSize"]
    draw.line((49, 1258, 49 + scale, 1258), width=3, fill="#ffffff")
    draw.text((49, 1238), "5 km", font=fine, fill="#ffffff", stroke_width=1, stroke_fill="#243435")
    draw.text((margin, 1298), SOURCE_ATTRIBUTION, font=fine, fill="#c6d1c9")
    draw.text((margin, 1322), OSM_ATTRIBUTION, font=fine, fill="#c6d1c9")
    canvas.save(out / "berlin-overview.png")


def assets(out, samples):
    addon = out / "addon/berlinfull"
    copytree(ADDON_PATH, addon, dirs_exist_ok=True)
    legend = Image.new("RGB", (256, 256))
    colors = list(dict.fromkeys(entry[1] for entry in SURFACES))
    for index, color in enumerate(colors):
        x, y = index % 2 * 128, index // 2 * 128
        legend.paste(color, (x, y, x + 128, y + 128))
    legend.save(addon / "source/mapLegend.png")
    template_library(samples, out)
    return addon


def sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def build(args, out, temp):
    area = load_area()
    print("Checking Berlin city boundary and districts", flush=True)
    source = open_features(args.osm, temp)
    city, boroughs = districts(source.GetLayerByName("multipolygons"), area)
    print("Writing terrain sampler and Berlin surface maps", flush=True)
    heights = load_height(args.dem, out, area)
    classes, surface_counts = surface_maps(source, out, area)
    print("Placing native DayZ building and forest templates", flush=True)
    building_count, tree_count = placements(source, out, area, classes, heights)
    addon = assets(out, args.samples)
    write_world_names(addon / "cfgNames.hpp", district_name_records(boroughs, area))
    overview(out, classes, heights, city, boroughs, area)
    left, right, bottom, top = city.GetEnvelope()
    manifest = {
        **area,
        "cityEnvelope": [left, bottom, right, top],
        "heightRangeMeters": [float(np.min(heights)), float(np.max(heights))],
        "surfacePixels": surface_counts,
        "buildingProxies": building_count,
        "forestProxies": tree_count,
        "elevationAttribution": SOURCE_ATTRIBUTION,
        "elevationSource": "https://isk.geobasis-bb.de/ows/dgm_wcs",
        "osmAttribution": OSM_ATTRIBUTION,
        "osmSource": args.osm_url,
        "inputs": {path.name: sha256(path) for path in [args.osm, *args.dem]},
        "terrainStatus": "Terrain Builder source export",
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{building_count:,} building proxies, {tree_count:,} forest proxies; all 12 districts", flush=True)


def main():
    gdal.UseExceptions()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--osm", type=Path, required=True, help="Berlin PBF or a projected OGR GeoPackage")
    parser.add_argument("--osm-url", default="https://download.geofabrik.de/europe/germany/berlin.html")
    parser.add_argument("--dem", type=Path, nargs="+", required=True, help="LGB DGM GeoTIFF file(s)")
    parser.add_argument("--samples", type=Path, required=True, help="BohemiaInteractive/DayZ-Samples checkout")
    parser.add_argument("--out", type=Path, required=True, help="New terrain source directory")
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.out.exists():
        parser.error(f"Output directory already exists: {args.out}")
    try:
        with tempfile.TemporaryDirectory(dir=args.out.parent) as temp:
            work = Path(temp)
            source = work / "source"
            source.mkdir()
            build(args, source, work)
            source.rename(args.out)
    except (OSError, RuntimeError, ValueError, ET.ParseError) as error:
        parser.exit(1, f"Berlin terrain export failed: {error}\n")


if __name__ == "__main__":
    main()
