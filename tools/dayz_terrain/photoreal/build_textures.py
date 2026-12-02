#!/usr/bin/env python3
"""Build aligned RGB orthophoto and material masks for the native DayZ terrain."""

import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile

import numpy as np
from osgeo import gdal, ogr, osr

from fetch_aerial import ATTRIBUTION, BOUNDS, CRS, LAYER, WMS, tiles

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from build import SURFACES, burn, load_area, open_features, projection, raster
from native_roads.build_network import shifted


MATERIALS = ("grass", "forest", "paved", "waterBed")
COLORS = np.asarray([SURFACES[i][1] for i in (0, 1, 2, 4)], dtype=np.uint8)
PAVED = ("asphalt", "concrete", "concrete:plates", "concrete:lanes", "paved", "paving_stones",
         "sett", "cobblestone", "unhewn_cobblestone", "chipseal")
CHUNK = 256


def georeference(dataset, grid):
    west, south, east, north = BOUNDS
    dataset.SetGeoTransform((west, (east - west) / grid, 0, north, 0, (south - north) / grid))
    dataset.SetProjection(projection())
    for i, color in enumerate((gdal.GCI_RedBand, gdal.GCI_GreenBand, gdal.GCI_BlueBand), 1):
        dataset.GetRasterBand(i).SetColorInterpretation(color)


def rgb_tiff(path, size):
    dataset = gdal.GetDriverByName("GTiff").Create(
        str(path), size, size, 3, gdal.GDT_Byte,
        options=["TILED=YES", "COMPRESS=DEFLATE", "PHOTOMETRIC=RGB", "BIGTIFF=IF_NEEDED"],
    )
    georeference(dataset, size)
    return dataset


def checksum(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def mosaic(cache, path, grid):
    manifest = json.loads((cache / "source.json").read_text(encoding="utf-8"))
    if (manifest["textureGrid"] != grid or manifest["crs"] != CRS or manifest["layer"] != LAYER
            or manifest["service"] != WMS or tuple(manifest["bounds"]) != BOUNDS):
        raise ValueError(f"Orthophoto cache does not match the Berlin frame: {cache}")
    tile_width = manifest["tilePixels"]
    records = tiles(grid, tile_width)
    if manifest["tiles"] != [
        {"file": tile.filename, "bounds": list(tile.bounds), "url": tile.url} for tile in records
    ]:
        raise ValueError("Orthophoto source does not cover the expected rows and columns")
    target = rgb_tiff(path, grid)
    for entry, tile in zip(manifest["tiles"], records):
        source_file = cache / tile.filename
        source = gdal.Open(str(source_file))
        if (source.GetDriver().ShortName != "JPEG" or source.RasterCount != 3
                or (source.RasterXSize, source.RasterYSize) != (tile_width, tile_width)):
            raise ValueError(f"Unexpected orthophoto tile: {source_file}")
        channels = source.ReadAsArray()
        red, green, blue = channels
        sentinel = (red >= 239) & (green <= 25) & (blue >= 235)
        if sentinel.mean() > 0.0001 or np.std(green) < 1:
            raise ValueError(f"Orthophoto tile has missing coverage: {source_file}")
        for i, pixels in enumerate(channels, 1):
            target.GetRasterBand(i).WriteArray(pixels, tile.col * tile_width, tile.row * tile_width)
        entry["sha256"] = checksum(source_file)
    target.FlushCache()
    return manifest


def paint_roads(target, path, area):
    manifest = json.loads((path.parent / "network-manifest.json").read_text(encoding="utf-8"))
    if (tuple(manifest["sourceBounds"]) != BOUNDS or manifest["sourceCrs"] != CRS
            or manifest["terrainBuilderOffset"] != [area["terrainBuilderOrigin"][0] - BOUNDS[0],
                                                    area["terrainBuilderOrigin"][1] - BOUNDS[1]]):
        raise ValueError("Road shapes do not match the Berlin Terrain Builder frame")
    roads = ogr.Open(str(path))
    layer = roads.GetLayer(0)
    if layer.GetFeatureCount() != manifest["counts"]["roads_surface"]:
        raise ValueError("Expected the complete surface roads layer")
    ref = osr.SpatialReference()
    ref.ImportFromEPSG(25833)
    regions = ogr.GetDriverByName("Memory").CreateDataSource("")
    shapes = regions.CreateLayer("paving", srs=ref, geom_type=ogr.wkbPolygon)
    definition = shapes.GetLayerDefn()
    to_world = tuple(-value for value in manifest["terrainBuilderOffset"])
    count = 0
    for road in layer:
        surface = road["SURFACE"]
        if (surface and surface not in PAVED) or (not surface and road["HWY_CLASS"] == "track"):
            continue
        width = road["WIDTH_M"]
        if not width or width <= 0:
            raise ValueError(f"Invalid surface width for OSM road {road['OSM_ID']}")
        polygon = shifted(road.GetGeometryRef(), *to_world).Buffer(width / 2, 4)
        feature = ogr.Feature(definition)
        feature.SetGeometry(polygon)
        shapes.CreateFeature(feature)
        count += 1
    if not count:
        raise ValueError("No paved road surfaces could be derived")
    gdal.RasterizeLayer(target, [1], shapes, burn_values=[2])
    return count


def material_mask(path, grid, osm_path, roads, data_dir, area):
    features = open_features(osm_path, data_dir)
    polygons = features.GetLayerByName("multipolygons")
    target = raster(grid, BOUNDS)
    # Urban districts set the base. Parks, green space, woodland and water can override it.
    burn(target, polygons, "landuse IN ('residential','industrial','retail','commercial','railway') "
         "OR amenity = 'parking' OR man_made = 'pier'", 2)
    burn(target, polygons, "landuse IN ('grass','meadow','recreation_ground','village_green','cemetery',"
         "'allotments','greenfield') OR leisure IN ('park','garden','pitch','nature_reserve') "
         "OR natural IN ('grassland','heath','scrub')", 0)
    burn(target, polygons, "natural = 'wood' OR landuse = 'forest'", 1)
    burn(target, polygons, "building IS NOT NULL AND building <> 'no'", 2)
    count_roads = paint_roads(target, roads, area)
    burn(target, polygons, "natural IN ('water','bay') OR landuse = 'reservoir' "
         """OR COALESCE(other_tags, '') LIKE '%"waterway"=>"riverbank"%'""", 3)
    rgb = rgb_tiff(path, grid)
    counts = np.zeros(len(MATERIALS), dtype=np.int64)
    for y in range(0, grid, CHUNK):
        index = target.ReadAsArray(0, y, grid, min(CHUNK, grid - y))
        counts += np.bincount(index.ravel(), minlength=len(MATERIALS))
        for band in range(3):
            rgb.GetRasterBand(band + 1).WriteArray(COLORS[index, band], 0, y)
    rgb.FlushCache()
    if not np.all(counts > 0) or counts.sum() != grid * grid:
        raise ValueError("Berlin material mask does not contain all four expected ground classes")
    return dict(zip(MATERIALS, map(int, counts))), count_roads


def write_png(path, source, grid, method):
    dataset = gdal.Open(str(source))
    selected = dataset
    if dataset.RasterXSize != grid:
        selected = gdal.Translate("", dataset, format="MEM", width=grid, height=grid, resampleAlg=method)
    gdal.Translate(str(path), selected, format="PNG", creationOptions=["ZLEVEL=4"])
    verify = gdal.Open(str(path))
    if (verify.RasterXSize, verify.RasterYSize, verify.RasterCount) != (grid, grid, 3):
        raise ValueError(f"Unexpected color mode or size for {path}")


def build(cache, osm, roads, out, work, area, grid, fallback):
    aerial_path = work / "berlin-aerial.tif"
    mask_path = work / "berlin-mask.tif"
    print("Mosaicking the official aerial imagery", flush=True)
    source = mosaic(cache, aerial_path, grid)
    print("Drawing the four surface materials from Berlin vector data", flush=True)
    counts, roads_used = material_mask(mask_path, grid, osm, roads, work, area)
    profiles = (grid, 8192) if grid == 16384 and fallback else (grid,)
    for size in profiles:
        label = f"{size // 1024}K"
        directory = out / label
        directory.mkdir()
        print(f"Writing {label} RGB satellite and material masks", flush=True)
        aerial_png = directory / "satellite_lco.png"
        mask_png = directory / "mask_lca.png"
        write_png(aerial_png, aerial_path, size, "average")
        write_png(mask_png, mask_path, size, "nearest")
        meta = {
            "world": area["world"], "crs": area["crs"], "bbox": area["bbox"],
            "terrainBuilderOrigin": area["terrainBuilderOrigin"], "textureGrid": size,
            "metresPerPixel": area["boxSize"] / size, "sourceTextureGrid": grid,
            "terrainGrid": area["terrainGrid"], "cellMeters": area["cellMeters"],
            "satelliteSource": source, "aerialAttribution": ATTRIBUTION,
            "groundMaskMaterials": dict(zip(MATERIALS, COLORS.tolist())),
            "sourceMaskPixelCounts": counts, "roadSurfacesUsed": roads_used,
            "maskAttribution": "© OpenStreetMap contributors, ODbL 1.0 (bearbeitet)",
            "fileSha256": {file.name: checksum(file) for file in (aerial_png, mask_png)},
        }
        (directory / "photoreal.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n",
                                                 encoding="utf-8")
    print("Writing a georeferenced full-map view", flush=True)
    gdal.Translate(str(out / "berlin-luftbild-uebersicht.png"), str(aerial_path), format="PNG", width=2400,
                   height=2400, resampleAlg="average", creationOptions=["ZLEVEL=6"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("tiles", "osm", "roads", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--grid", type=int, choices=(8192, 16384), default=16384)
    parser.add_argument("--fallback", action="store_true", help="Also write an aligned 8192-pixel texture pair")
    args = parser.parse_args()
    if args.out.exists():
        parser.error("--out must be a new directory")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    gdal.UseExceptions()
    ogr.UseExceptions()
    try:
        area = load_area()
        if tuple(area["bbox"]) != BOUNDS or area["crs"] != CRS:
            raise ValueError("The Berlin terrain and orthophotos use different coordinate frames")
        with tempfile.TemporaryDirectory(dir=args.out.parent) as temp:
            work = Path(temp)
            delivery = work / "textures"
            delivery.mkdir()
            build(args.tiles, args.osm, args.roads, delivery, work, area, args.grid, args.fallback)
            delivery.rename(args.out)
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        parser.exit(1, f"Could not build Berlin textures: {error}\n")


if __name__ == "__main__":
    main()
