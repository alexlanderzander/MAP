#!/usr/bin/env python3
"""Reproduce the official reference geometry for the Grunewald palace footage."""

import argparse
import csv
import json
import math
from pathlib import Path
import sys
from zipfile import ZipFile

from pyproj import Transformer
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from truedop_tiles import checked_path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dayz_assets"))
from citygml import BLDG, CRS, GML, buildings, ground_polygons, rings


PALACE = "DEBE06YYA00008Hb"
SITE_WGS84 = (13.2614, 52.4673)
LANDMARK_URL = "https://denkmaldatenbank.berlin.de/daobj.php?obj_dok_nr=09075448"
LOD2 = "LoD2/LoD2_381_5814.zip"
DGM1 = "DGM1/DGM1_380_5814.zip"
TERRAIN_TILE_ORIGIN = (380000, 5814000)
TERRAIN_BOUNDS = (381868, 5814417, 381944, 5814468)
CONTROL_POINTS = (
    ("R01", "fit_candidate", "main_roof_ridge_southwest_end", (381889.887, 5814433.465, 53.729)),
    ("R02", "fit_candidate", "main_roof_ridge_northeast_end", (381904.034, 5814444.374, 53.729)),
    ("R03", "holdout_candidate", "main_roof_far_south_corner", (381890.334, 5814429.230, 51.127)),
    ("R04", "fit_candidate", "lower_roof_ridge_southeast_end", (381901.639, 5814432.210, 46.193)),
    ("R05", "fit_candidate", "west_roof_ridge_far_northwest_end", (381885.220, 5814439.911, 53.548)),
    ("R06", "holdout_candidate", "north_roof_ridge_northwest_end", (381899.393, 5814450.492, 53.795)),
    ("R07", "holdout_candidate", "main_roof_far_east_corner", (381908.226, 5814443.049, 51.139)),
)


def source(manifest, kind, expected_path):
    info = json.loads(manifest.read_bytes())["sources"][kind]
    record, = (r for r in info["artifacts"] if r["path"] == expected_path)
    if not record["sha256"]:
        raise ValueError(f"{expected_path}: expected a source manifest with a verified download hash")
    path, sha = checked_path(manifest.parent.resolve(), record)
    with ZipFile(path) as archive:
        member, = archive.infolist()
    return path, {"archive": expected_path, "sha256": sha, "member": member.filename,
                  "memberCrc32": f"{member.CRC:08x}", "sourceUrl": record["url"],
                  "license": info["license"]}


def building_geometry(path, center):
    selected = None
    surroundings = []
    point = Point(center)
    for building in buildings(path):
        footprint = unary_union([
            Polygon(boundaries[0], boundaries[1:])
            for polygon in ground_polygons(building)
            if (boundaries := list(rings(polygon)))
        ])
        identifier = building.attrib[GML + "id"]
        if footprint.is_empty or not footprint.is_valid:
            if identifier == PALACE:
                raise ValueError("Invalid palace footprint in source")
            continue
        distance = footprint.distance(point)
        if distance <= 100:
            surroundings.append({"buildingId": identifier, "boundsUtm": footprint.bounds,
                                 "distanceToSiteM": round(distance, 3), "areaM2": round(footprint.area, 3)})
        if identifier == PALACE:
            selected = building
    matches = [r["buildingId"] for r in surroundings if r["distanceToSiteM"] == 0]
    if selected is None or matches != [PALACE]:
        raise ValueError("Site reference does not uniquely match the expected LoD2 palace")

    parts = []
    for part in selected.findall(BLDG + "consistsOfBuildingPart/" + BLDG + "BuildingPart"):
        surfaces = []
        for kind in ("GroundSurface", "WallSurface", "RoofSurface"):
            for surface in part.iter(BLDG + kind):
                for polygon in surface.iter(GML + "Polygon"):
                    surfaces.append({"kind": kind, "polygonId": polygon.attrib[GML + "id"],
                                     "ringsENH": list(rings(polygon))})
        parts.append({"partId": part.attrib[GML + "id"], "roofTypeCode": part.findtext(BLDG + "roofType"),
                      "surfaces": surfaces})
    if len(parts) != 7:
        raise ValueError("Expected the seven palace BuildingPart shapes")
    return parts, sorted(surroundings, key=lambda row: row["distanceToSiteM"])


def terrain_window(path, member):
    west, south, east, north = TERRAIN_BOUNDS
    origin_e, origin_n = TERRAIN_TILE_ORIGIN
    side, row_bytes = 2000, 30
    values = []
    with ZipFile(path) as archive:
        if archive.getinfo(member).file_size != side ** 2 * row_bytes:
            raise ValueError("Unexpected DGM1 XYZ grid length")
        with archive.open(member) as original:
            for n in range(south, north):
                start = ((n - origin_n) * side + west - origin_e) * row_bytes
                original.seek(start)
                lines = original.read((east - west) * row_bytes).splitlines()
                if len(lines) != east - west:
                    raise ValueError("Missing DGM1 samples")
                row = []
                for e, line in enumerate(lines, start=west):
                    sample_e, sample_n, h = map(float, line.split())
                    if sample_e != e + .5 or sample_n != n + .5 or not math.isfinite(h):
                        raise ValueError("Shifted or invalid DGM1 sample")
                    row.append(h)
                values.append(row)
    return {"boundsUtm": TERRAIN_BOUNDS, "sampleSpacingM": 1,
            "firstSampleCenterUtm": [west + .5, south + .5],
            "rowsIncrease": "north", "columnsIncrease": "east",
            "minHeightM": min(map(min, values)), "maxHeightM": max(map(max, values)),
            "heightRowsM": values}


def controls(parts):
    for key, role, description, point in CONTROL_POINTS:
        refs = [{"partId": part["partId"], "polygonId": surface["polygonId"]}
                for part in parts for surface in part["surfaces"]
                if surface["kind"] == "RoofSurface" and any(point in ring for ring in surface["ringsENH"])]
        if not refs:
            raise ValueError(f"{key}: the candidate is not a vertex of an official roof polygon")
        yield {"id": key, "role": role, "modeledFeature": description, "coordinatesENH": point,
               "roofVertices": refs, "imageCorrespondences": []}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("lod2-manifest", "dgm1-manifest", "out"):
        parser.add_argument("--" + flag, type=Path, required=True)
    args = parser.parse_args()
    lod2, lod2_ref = source(args.lod2_manifest, "LoD2", LOD2)
    dgm1, dgm1_ref = source(args.dgm1_manifest, "DGM1", DGM1)
    center = Transformer.from_crs(4326, 25833, always_xy=True).transform(*SITE_WGS84)
    parts, context = building_geometry(lod2, center)
    points = list(controls(parts))
    data = {"format": "riffy-jagdschloss-grunewald-reference-1", "horizontalCrs": "EPSG:25833",
            "verticalCrs": "DHHN2016", "sourceCompoundCrs": CRS, "axes": ["east", "north", "NHN"],
            "units": "metres", "palaceBuildingId": PALACE, "landmarkSource": LANDMARK_URL,
            "siteWgs84LonLat": SITE_WGS84, "siteUtm": center, "lod2": lod2_ref, "dgm1": dgm1_ref,
            "parts": parts, "nearbyFootprintBounds": context,
            "controlCandidates": points, "terrain": terrain_window(dgm1, dgm1_ref["member"])}
    args.out.mkdir()
    with (args.out / "reference.json").open("x", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        file.write("\n")
    with (args.out / "control-candidates.csv").open("x", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(["id", "role", "modeledFeature", "eastM", "northM", "nhnM", "imageMatchStatus"])
        for row in points:
            writer.writerow([row["id"], row["role"], row["modeledFeature"], *row["coordinatesENH"], "pending"])


if __name__ == "__main__":
    main()
