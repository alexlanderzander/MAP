#!/usr/bin/env python3
"""Fit three owned stock roadway objects to one flat, straight Berlin OSM road."""

import argparse
import json
import math
from pathlib import Path

import shapefile
from shapely.geometry import LineString, shape
from shapely.ops import substring

from build_boundaries import ROOT
from build_coverage import lines, sha256


MODEL_PATH = "dz\\structures\\roads\\parts\\asf3_12.p3d"
MODEL_SHA256 = "4947a4eb71eb4c44937367cd22f3b9727f8cb86617d25a2b94cf4226282a0f94"
MODEL_TEMPLATE = "BerlinMitteAsphalt"
PART_METRES = 12
HALF_WIDTH = 3.5
MODEL_HALF_LENGTH = 6.25
MAX_DEVIATION = 0.3
MAX_SURFACE_VARIATION = 0.2


class TileWindow:
    def __init__(self, path, frame, bounds):
        self.step = frame["cellMeters"]
        self.grid = frame["terrainGrid"]
        self.east, self.north = frame["terrainBuilderOrigin"]
        west, south, *_ = frame["bbox"]
        w, s, e, n = bounds
        west_col = max(int((w - west - 100) / self.step), 0)
        east_col = min(int((e - west + 100) / self.step) + 1, self.grid)
        north_row = max(int(self.grid - (n - south + 100) / self.step), 0)
        south_row = min(int(self.grid - (s - south - 100) / self.step) + 1, self.grid)
        self.col0, self.row0 = west_col, north_row
        self.data = []
        with path.open(encoding="ascii") as stream:
            headers = dict(line.split() for line in (next(stream) for _ in range(6)))
            if [float(headers[key]) for key in ("ncols", "nrows", "xllcorner", "yllcorner", "cellsize")] != [
                self.grid, self.grid, self.east, self.north, self.step
            ]:
                raise ValueError("Unexpected ASC frame")
            for row, item in enumerate(stream):
                if row >= south_row:
                    break
                if row >= north_row:
                    self.data.append([float(value) for value in item.split()[west_col:east_col]])

    def height(self, east, north):
        col = (east - self.east) / self.step - 0.5 - self.col0
        row = self.grid - (north - self.north) / self.step - 0.5 - self.row0
        c, r = math.floor(col), math.floor(row)
        if not (0 <= r < len(self.data) - 1 and 0 <= c < len(self.data[r]) - 1):
            raise ValueError("Road footprint leaves the prepared height window")
        u, v = col - c, row - r
        a, b = self.data[r], self.data[r + 1]
        return (a[c] * (1 - u) + a[c + 1] * u) * (1 - v) + (b[c] * (1 - u) + b[c + 1] * u) * v


def fits(line, heights):
    length = PART_METRES * 3
    for offset in range(0, int(line.length - length) + 1, 6):
        segment = substring(line, offset, offset + length)
        start, end = segment.coords[0], segment.coords[-1]
        straight = LineString([start, end])
        if not length - 0.25 <= straight.length <= length or straight.hausdorff_distance(segment) > MAX_DEVIATION:
            continue
        dx = (end[0] - start[0]) / straight.length
        dz = (end[1] - start[1]) / straight.length
        samples = []
        for i in range(-1, int(length) + 3, 3):
            progress = min(length + MODEL_HALF_LENGTH - PART_METRES / 2, max(i, -0.25))
            for side in (-HALF_WIDTH, 0, HALF_WIDTH):
                samples.append(heights.height(start[0] + dx * progress - dz * side, start[1] + dz * progress + dx * side))
        variation = max(samples) - min(samples)
        if variation <= MAX_SURFACE_VARIATION:
            yield variation, start, (dx, dz), max(samples) + 0.03


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("network", "heightmap", "stock-model", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    frame = json.loads((ROOT / "DataSources/berlin_dayz_area.json").read_text(encoding="utf-8"))
    network = json.loads((args.network / "network-manifest.json").read_text(encoding="utf-8"))
    if network["sourceBounds"] != frame["bbox"] or network["sourceCrs"] != frame["crs"]:
        raise ValueError("Road WRP input and ground do not share the BerlinFull frame")
    installed_model = sha256(args.stock_model)
    if installed_model != MODEL_SHA256:
        raise ValueError("The owned stock P3D differs from the measured 7 m asphalt model")
    heights = TileWindow(args.heightmap, frame, network["mitteSourceBounds"])
    candidates = []
    with shapefile.Reader(str(args.network / "roads_mitte.shp")) as source:
        for rec in source.iterShapeRecords(fields=["OSM_ID", "NAME", "WIDTH_M", "SURFACE"]):
            fields = rec.record.as_dict()
            if fields["WIDTH_M"] < HALF_WIDTH * 2 or fields["SURFACE"] not in ("asphalt", "paved"):
                continue
            for section in lines(shape(rec.shape.__geo_interface__)):
                for fit in fits(section, heights):
                    candidates.append((fit, fields))
    if not candidates:
        raise ValueError("No 36 m asphalt span matches the source centerline and the terrain flatness tolerance")
    (variation, (east, north), (dx, dz), asphalt_y), record = min(candidates, key=lambda row: row[0][:2])
    yaw = math.degrees(math.atan2(dx, dz)) % 360
    args.out.mkdir(parents=True, exist_ok=False)
    (args.out / "template-names.csv").write_text(f"template,work_drive_model\n{MODEL_TEMPLATE},{MODEL_PATH}\n", encoding="ascii")
    with (args.out / "objects-road.txt").open("w", encoding="ascii", newline="") as stream:
        for center in (6, 18, 30):
            stream.write(f'"{MODEL_TEMPLATE}";{east + center * dx:.3f};{north + center * dz:.3f};{yaw:.3f};0;0;1;{asphalt_y:.3f}\n')
    proof = {
        "world": frame["world"], "terrainBuilderOrigin": frame["terrainBuilderOrigin"],
        "status": "three_real_stock_roadway_objects_pending_native_bake",
        "roadModelPath": MODEL_PATH, "roadModelSha256": installed_model,
        "sourceHeightSha256": sha256(args.heightmap), "osmWayId": record["OSM_ID"], "street": record["NAME"],
        "attribution": network["attribution"], "license": network["license"],
        "count": 3, "nominalRoadwaySpanMeters": 36,
        "sourceGroundVariationMeters": round(variation, 4), "roadwayHeight": round(asphalt_y, 3),
        "roadBeginDayz": [round(east - heights.east, 3), round(north - heights.north, 3)],
        "roadEndDayz": [round(east + 36 * dx - heights.east, 3), round(north + 36 * dz - heights.north, 3)],
    }
    (args.out / "manifest.json").write_text(json.dumps(proof, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Mitte: three stock asphalt road parts on OSM way {record['OSM_ID']} ({record['NAME']})")


if __name__ == "__main__":
    main()
