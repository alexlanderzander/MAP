#!/usr/bin/env python3
"""Rebuild the measured Marshall bridge pavement reference from pinned local inputs."""

import argparse
from collections import defaultdict
import csv
import hashlib
from io import BytesIO
from itertools import combinations
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np
import shapely
from shapely.geometry import MultiPoint, shape
from shapely.ops import triangulate, unary_union


DECK_ID = "bauwerkeflaechen.DEBE01YYK0002KjJ"
ROAD_ID = "c_strassenabschnitte.299250"
CARRIAGEWAY_ID = "cm_fahrbahn.53560"
CROP_SHA256 = "cb098f1c5eaa6ab93d61fcbb9a514c815c03abd8544fdc5938904f0ca20e853c"
GEOMETRY_SHA256 = "8b663f3666accd905454bb756c3243b6ed6e271a4b05c967ea877fcd5a95142c"
METADATA_SHA256 = "2503da53adbbd86a80da967b5aca980394ae9364471305bc9d04bcbfe43c03ff"
METADATA_ID = "85a97801-36bb-4627-8790-f5e53b1e38b3"
METADATA_URL = (
    "https://gdi.berlin.de/geonetwork/srv/ger/csw?REQUEST=GetRecordById&SERVICE=CSW"
    f"&VERSION=2.0.2&ID={METADATA_ID}&ELEMENTSETNAME=full"
    "&outputSchema=http%3A%2F%2Fwww.isotc211.org%2F2005%2Fgmd"
)
CELL_M = 0.75
INTERSTRIP_TOLERANCE_M = 0.10
TIME_DISAGREEMENT_M = 0.25
P95_LIMIT_M = 0.15
MAX_TRIANGLE_EDGE_M = 1.75
MAX_TRIANGLE_GRADE = 0.22


def read_pinned(path: Path, expected_digest: str) -> bytes:
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected_digest:
        raise ValueError(f"{path.name} differs from the pinned Marshall pilot input")
    return data


def read_datum(metadata: bytes) -> dict:
    namespaces = {"gmd": "http://www.isotc211.org/2005/gmd", "gco": "http://www.isotc211.org/2005/gco"}
    record = ET.fromstring(metadata)
    record_id = record.findtext(".//gmd:fileIdentifier/gco:CharacterString", namespaces=namespaces)
    description = record.findtext(".//gmd:abstract/gco:CharacterString", namespaces=namespaces) or ""
    if record_id != METADATA_ID or "ETRS89 / UTM Zone 33N" not in description or "DHHN2016" not in description:
        raise ValueError("Berlin's catalogue metadata does not verify the pinned horizontal and vertical CRS")
    return {
        "catalogueRecord": METADATA_ID,
        "catalogueUrl": METADATA_URL,
        "catalogueSha256": METADATA_SHA256,
        "horizontalCrs": "EPSG:25833",
        "verticalDatum": "DHHN2016",
    }


def independent_controls(points, carriageway, axis):
    east, north = points["east"], points["north"]
    returns = points["return_info"]
    last_return = (returns & 15) == (returns >> 4)
    real_return = (points["flags"] & 5) == 0  # LAS synthetic and withheld flags.
    above_ground = points["classification"] == 5
    interior = shapely.contains_xy(carriageway.buffer(-CELL_M), east, north)
    usable = last_return & real_return & above_ground & interior
    east, north, z, strips = east[usable], north[usable], points["height"][usable], points["point_source_id"][usable]

    origin = (axis[0] + axis[-1]) / 2
    chord = axis[-1] - axis[0]
    chord /= np.linalg.norm(chord)
    transverse = np.array([-chord[1], chord[0]])
    displacement = np.column_stack((east, north)) - origin
    along, cross = displacement @ chord, displacement @ transverse
    cells = defaultdict(lambda: defaultdict(list))
    for index, (s, t, strip) in enumerate(zip(np.floor(along / CELL_M), np.floor(cross / CELL_M), strips)):
        cells[int(s), int(t)][int(strip)].append(index)

    controls = []
    for (s, t), measurements in sorted(cells.items()):
        medians = sorted((float(np.median(z[indices])), strip, indices)
                         for strip, indices in measurements.items() if len(indices) >= 3)
        if len(medians) < 2 or medians[1][0] - medians[0][0] > INTERSTRIP_TOLERANCE_M:
            continue
        lowest = medians[0][0]
        agreeing = [sample for sample in medians if sample[0] - lowest <= INTERSTRIP_TOLERANCE_M]
        changing = [sample for sample in medians if sample[0] - lowest >= TIME_DISAGREEMENT_M]
        indices = np.concatenate([sample[2] for sample in agreeing])
        x, y, height = (float(np.median(values[indices])) for values in (east, north, z))
        offset = np.array([x, y]) - origin
        controls.append({
            "longitudinalGridBin": s,
            "transverseGridBin": t,
            "eastEpsg25833": x,
            "northEpsg25833": y,
            "heightDHHN2016M": height,
            "longitudinalMeters": float(offset @ chord),
            "transverseMeters": float(offset @ transverse),
            "independentFlightIds": ";".join(str(sample[1]) for sample in agreeing),
            "disagreeingHighFlightIds": ";".join(str(sample[1]) for sample in changing),
            "supportingMeasuredReturns": len(indices),
        })
    if not controls:
        raise ValueError("no spatial cells contain mutually supported ALS returns")
    return controls, along, cross


def held_out_stations(controls, all_along, all_cross):
    along, cross, heights = (np.array([row[key] for row in controls]) for key in (
        "longitudinalMeters", "transverseMeters", "heightDHHN2016M",
    ))
    s, t = along / 25, cross / 10
    design = np.column_stack((np.ones(len(s)), s, t, s ** 2, t ** 2, s * t))
    stations = np.floor(along).astype(int)
    result = {}
    for label, side, all_paved in (("negative", cross < 0, all_cross < 0), ("positive", cross >= 0, all_cross >= 0)):
        observed = set(stations[side])
        eligible = set(np.floor(all_along[all_paved]).astype(int))
        station_coverage = len(observed & eligible) / len(eligible)
        folds = []
        for remainder in range(4):
            held_out = side & (stations % 4 == remainder)
            training = side & ~held_out
            if training.sum() < 20 or held_out.sum() < 5:
                continue
            weights, _, rank, _ = np.linalg.lstsq(design[training], heights[training], rcond=None)
            if rank != design.shape[1]:
                continue
            deviations = np.abs(design[held_out] @ weights - heights[held_out])
            folds.append({"samples": len(deviations), "p95M": float(np.quantile(deviations, 0.95))})
        side_controls = [row for row, is_side in zip(controls, side) if is_side]
        result[label] = {
            "controls": len(side_controls),
            "flightTimeDisagreementCells": sum(bool(row["disagreeingHighFlightIds"]) for row in side_controls),
            "eligibleStationCount": len(eligible),
            "observedStationCount": len(observed & eligible),
            "stationCoverage": station_coverage,
            "holdout": folds,
            "passesControlFit": len(folds) == 4 and station_coverage >= 0.9
            and all(fold["p95M"] <= P95_LIMIT_M for fold in folds),
        }
    return result


def measured_triangles(controls, carriageway):
    heights = {(row["eastEpsg25833"], row["northEpsg25833"]): row["heightDHHN2016M"] for row in controls}
    if len(heights) != len(controls):
        raise ValueError("repeat-observed controls contain duplicate horizontal coordinates")

    kept = []
    features = []
    for triangle in triangulate(MultiPoint(list(heights))):
        if triangle.area <= 1e-5 or not carriageway.covers(triangle):
            continue
        xy = list(triangle.exterior.coords)[:-1]
        edges = [(float(np.hypot(a[0] - b[0], a[1] - b[1])), abs(heights[a] - heights[b]))
                 for a, b in combinations(xy, 2)]
        if any(length > MAX_TRIANGLE_EDGE_M or height > MAX_TRIANGLE_GRADE * length for length, height in edges):
            continue
        kept.append(triangle)
        vertices = [[x, y, heights[x, y]] for x, y in xy]
        features.append({
            "type": "Feature",
            "properties": {"role": "measured_upper_surface_only"},
            "geometry": {"type": "Polygon", "coordinates": [vertices + [vertices[0]]]},
        })
    footprint = unary_union(kept)
    outside = footprint.difference(carriageway).area
    if not features or outside > 1e-8:
        raise ValueError("exported triangles are empty or extend outside the official carriageway")
    return features, {
        "triangleCount": len(features),
        "candidateFootprintM2": footprint.area,
        "officialCarriagewayOnDeckM2": carriageway.area,
        "candidateCoverageFraction": footprint.area / carriageway.area,
        "outsideOfficialAreaM2": outside,
    }


def verify(points_path, geometry_path, metadata_path, output):
    datum = read_datum(read_pinned(metadata_path, METADATA_SHA256))
    geometry = json.loads(read_pinned(geometry_path, GEOMETRY_SHA256))["features"]
    carriageway = next(shape(f["geometry"]) for f in geometry
                       if f["properties"]["role"] == "exact_deck_carriageway_intersection")
    axis = next(np.asarray(f["geometry"]["coordinates"]) for f in geometry
                if f["properties"]["role"] == "road_network_axis")
    with np.load(BytesIO(read_pinned(points_path, CROP_SHA256)), allow_pickle=False) as points:
        controls, along, cross = independent_controls(points, carriageway, axis)
    checks = held_out_stations(controls, along, cross)
    features, mesh = measured_triangles(controls, carriageway)
    report = {
        "sourceFeatures": [DECK_ID, ROAD_ID, CARRIAGEWAY_ID],
        "datum": datum,
        "croppedLasSha256": CROP_SHA256,
        "officialGeometrySha256": GEOMETRY_SHA256,
        "repeatedControlCount": len(controls),
        "carriagewaySides": checks,
        "mesh": mesh,
        "collisionLodReady": False,
        "nativeRouteApproved": False,
    }
    output.mkdir()
    with (output / "pavement-controls.tsv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(controls[0]), delimiter="\t")
        writer.writeheader()
        writer.writerows(controls)
    geojson = {
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::25833"}},
        "verticalDatum": datum["verticalDatum"],
        "features": features,
    }
    (output / "pavement-reference.geojson").write_text(json.dumps(geojson, separators=(",", ":")) + "\n")
    (output / "verification.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"{len(controls)} measured controls, {mesh['triangleCount']} upper-surface triangles. No native collision approval.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--points", type=Path, required=True, help="pinned point-subset.npz")
    parser.add_argument("--geometry", type=Path, required=True, help="pinned bridge-horizontal-candidate.geojson")
    parser.add_argument("--metadata", type=Path, required=True, help="pinned las-archive-feed-metadata.xml")
    parser.add_argument("--out", type=Path, required=True, help="new output directory")
    args = parser.parse_args()
    verify(args.points, args.geometry, args.metadata, args.out)
