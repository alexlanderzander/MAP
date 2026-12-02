#!/usr/bin/env python3
"""Prepare one real, bathymetry-backed vanilla pond tile for the Wannsee WRP."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path

from shapely import affinity, union_all
from shapely.geometry import Point, box, shape

from build_boundaries import ALKIS_LICENSE, CRS, ROOT
from build_wannsee_probes import ATTRIBUTION, named_shapes


MODEL = "dz\\water\\ponds\\lake_50x50.p3d"
MODEL_SHA256 = "83fdabb338ab006016581ce2f05f4facfc12721de73e10e420cace2eb44dc4f4"
MODEL_HALF_EXTENT = 26
MODEL_TEMPLATE = "BerlinWannseeLakePilot"
BATHYMETRY_SOURCE = "https://daten.berlin.de/datensaetze/morphologie-berliner-gewasser-tiefenlinienkarte-gesamtbestand-wfs-c5807b0c"
GAUGE_SOURCE = "https://www.berlin.de/sen/uvk/_assets/umwelt/wasser-und-geologie/oberflaechengewaesser/berlin_hauptwerte_wasserstaende.pdf"
WATER_SURFACE = 29.41


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def survey_bands(path, footprint):
    dataset = json.loads(path.read_text(encoding="utf-8"))
    if dataset["crs"]["properties"]["name"] != CRS:
        raise ValueError("Berlin depth bands must be in EPSG:25833")
    bands = []
    for record in dataset["features"]:
        polygon = shape(record["geometry"])
        if not polygon.intersects(footprint):
            continue
        depth = float(record["properties"]["tiefe"].replace(",", "."))
        if not polygon.is_valid or not math.isfinite(depth) or depth < 0:
            raise ValueError(f"Bad depth band {record['id']}")
        bands.append((depth, record["id"], polygon))
    if not bands or not union_all([polygon for _, _, polygon in bands]).covers(footprint):
        raise ValueError("The water model footprint must have complete measured depth coverage")
    return bands


def bed_samples(lake, depth_source, frame):
    west, south, *_ = frame["bbox"]
    step = frame["cellMeters"]
    grid = frame["terrainGrid"]
    sample = lake.representative_point()
    # Snap to grid edges so the four innermost 6 m sample points surround the probe.
    center_x = round((sample.x - west) / step) * step
    center_z = round((sample.y - south) / step) * step
    x, y = center_x + west, center_z + south
    outline = box(x - MODEL_HALF_EXTENT, y - MODEL_HALF_EXTENT,
                  x + MODEL_HALF_EXTENT, y + MODEL_HALF_EXTENT)
    if not lake.covers(outline):
        raise ValueError("The 52 m native pond model must be completely inside Großer Wannsee")
    bands = survey_bands(depth_source, outline)
    x_cols = range((center_x - MODEL_HALF_EXTENT) // step, (center_x + MODEL_HALF_EXTENT) // step + 1)
    z_rows = range((center_z - MODEL_HALF_EXTENT) // step, (center_z + MODEL_HALF_EXTENT) // step + 1)
    patches = {}
    for z_row in z_rows:
        for col in x_cols:
            px, py = (col + 0.5) * step + west, (z_row + 0.5) * step + south
            point = Point(px, py)
            if not outline.covers(point):
                continue
            depth = min((value for value, _, polygon in bands if polygon.covers(point)), default=0)
            if depth < 1.5:
                raise ValueError("Insufficient surveyed depth for the lake interior pilot")
            patches[grid - 1 - z_row, col] = round(WATER_SURFACE - depth, 3)
    if len(patches) < 16:
        raise ValueError("Expected at least sixteen surveyed samples beneath the model")
    return (center_x, center_z), outline.bounds, patches, sorted({entry for _, entry, _ in bands})


def write_height_csv(source, target, patches, frame):
    grid, step = frame["terrainGrid"], frame["cellMeters"]
    wanted = {row for row, _ in patches}
    east, north = frame["terrainBuilderOrigin"]
    with source.open(encoding="ascii") as asc:
        headers = dict(line.split() for line in (next(asc) for _ in range(6)))
        if [float(headers[key]) for key in ("ncols", "nrows", "xllcorner", "yllcorner", "cellsize")] != [
            grid, grid, east, north, step
        ]:
            raise ValueError("For sparse native water, the ASC must use the exact BerlinFull frame")
        selected = {}
        for index, line in enumerate(asc):
            if index in wanted:
                row = line.split()
                if len(row) != grid:
                    raise ValueError(f"Unexpected ASC row length at row {index}")
                selected[index] = row
        if set(selected) != wanted:
            raise ValueError("Missing selected ASC rows")
    with target.open("w", encoding="ascii", newline="") as stream:
        output = csv.writer(stream, lineterminator="\n")
        output.writerow(("row", "column", "sourceHeight", "targetHeight"))
        for (row, col), measured in sorted(patches.items()):
            actual = float(selected[row][col])
            if not math.isfinite(actual) or actual <= measured:
                raise ValueError(f"Unexpected source ground height at {row},{col}: {actual}")
            output.writerow((row, col, f"{actual:.3f}", f"{measured:.3f}"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for label in ("network", "depth", "heightmap", "stock-model", "out"):
        parser.add_argument("--" + label, type=Path, required=True)
    args = parser.parse_args()
    metadata = json.loads((args.network / "network-manifest.json").read_text(encoding="utf-8"))
    frame = json.loads((ROOT / "DataSources/berlin_dayz_area.json").read_text(encoding="utf-8"))
    if metadata["sourceCrs"] != frame["crs"] or metadata["sourceBounds"] != frame["bbox"]:
        raise ValueError("Lake shape bundle does not match the BerlinFull frame")
    installed_model = digest(args.stock_model)
    if installed_model != MODEL_SHA256:
        raise ValueError("The owned stock P3D differs from the measured, zero-offset lake model")
    lake_pieces = named_shapes(args.network / "water_areas.shp", {"4436463"})
    offset_x, offset_y = metadata["terrainBuilderOffset"]
    lake = affinity.translate(union_all(lake_pieces["4436463"]), xoff=-offset_x, yoff=-offset_y)
    center, footprint, patches, depth_ids = bed_samples(lake, args.depth, frame)
    args.out.mkdir(parents=True, exist_ok=False)
    write_height_csv(args.heightmap, args.out / "height-patches.csv", patches, frame)
    x, z = center
    frame_e, frame_n = frame["terrainBuilderOrigin"]
    (args.out / "template-names.csv").write_text(f"template,work_drive_model\n{MODEL_TEMPLATE},{MODEL}\n", encoding="ascii")
    (args.out / "objects-water.txt").write_text(
        f'"{MODEL_TEMPLATE}";{frame_e + x:.3f};{frame_n + z:.3f};0;0;0;1;{WATER_SURFACE:.3f}\n',
        encoding="ascii",
    )
    manifest = {
        "schemaVersion": 1, "world": frame["world"], "terrainGrid": frame["terrainGrid"],
        "cellMeters": frame["cellMeters"], "terrainBuilderOrigin": frame["terrainBuilderOrigin"],
        "sourceHeightSha256": digest(args.heightmap), "surfaceHeight": WATER_SURFACE,
        "heightPatchCount": len(patches), "waterObjectCount": 1, "stockModelSha256": installed_model,
        "stockModelPath": MODEL, "extentUtm": footprint, "centerDayz": center,
        "waterBody": "Großer Wannsee", "waterOsmId": "4436463", "osmAttribution": ATTRIBUTION,
        "depthSource": BATHYMETRY_SOURCE, "depthSourceSha256": digest(args.depth),
        "depthFeatureIds": depth_ids, "depthAttribution": "© Geoportal Berlin, dl-de/zero-2-0",
        "depthLicense": ALKIS_LICENSE, "stageReference": GAUGE_SOURCE,
        "stageReferenceDescription": "Pfaueninsel 5803500, Untere Havel, MW 2011–2020, m NHN",
        "status": "surveyed_interior_pilot_pending_native_bake_and_test",
    }
    (args.out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Großer Wannsee: one surveyed interior water model at X {x}, Z {z} and {len(patches)} measured depth samples")


if __name__ == "__main__":
    main()
