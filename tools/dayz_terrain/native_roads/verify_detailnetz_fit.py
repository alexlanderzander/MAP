#!/usr/bin/env python3
"""Measure fitted native connector axes against the unsmoothed Detailnetz source."""

import argparse
from itertools import pairwise
import math
from pathlib import Path

import shapely
from shapely.geometry import LineString

from prepare_detailnetz import dump_json, load_json, sha256


SAMPLE_SPACING = 0.10


def maximum_offset(axis, reference):
    dense = shapely.segmentize(axis, SAMPLE_SPACING)
    sample_distances = shapely.distance(shapely.points(dense.coords), reference)
    return float(sample_distances.max())


def measure(route_file, fit_file):
    source = load_json(route_file)
    route = source["route"]
    fit = load_json(fit_file)
    if (source["world"] != fit["world"] or source["world"] != "berlinfull"
            or route["source"] != "official_detailnetz_dry_corridor" or fit["sourceRouteId"] != route["id"]):
        raise ValueError(f"{fit_file}: fitted road does not refer to that official Detailnetz corridor")
    start, end = fit["sourceNodeStart"], fit["sourceNodeEnd"]
    if type(start) is not int or type(end) is not int or not 0 <= start < end < len(route["dayzPoints"]):
        raise ValueError(f"{fit_file}: fitted interval does not match the official corridor")
    official = LineString(route["dayzPoints"][start:end + 1])
    pieces = [part["centerline"] for part in fit["measurements"]]
    if not pieces or not all(len(part) >= 2 and all(len(point) == 3 and all(map(math.isfinite, point)) for point in part)
                             for part in pieces):
        raise ValueError(f"{fit_file}: native piece lost its measured XYZ connector axis")
    native = LineString([(x, z) for piece in pieces for x, _, z in piece])
    seam = max((math.dist(left[-1], right[0]) for left, right in pairwise(pieces)), default=0.0)
    fitted_offset = maximum_offset(native, official)
    source_offset = maximum_offset(official, native)
    return {
        "format": "berlin-detailnetz-fitted-axis-evidence-1", "id": route["id"], "name": route["label"],
        "formatVersion": 1, "world": "berlinfull", "sourceRouteSha256": sha256(route_file),
        "fitSha256": sha256(fit_file),
        "sourceIntervalMeters": official.length, "fittedConnectorAxisMeters": native.length,
        "nativeParts": len(pieces), "maxSeamError3dM": seam,
        "sampleSpacingAtMostM": SAMPLE_SPACING, "largestFittedToSurveyedSampleOffsetM": fitted_offset,
        "largestSurveyedToFittedSampleOffsetM": source_offset,
        # Distance to a set is 1-Lipschitz. Every point lies within half a sample spacing of a sample.
        "bidirectionalContinuousOffsetUpperBoundM": max(fitted_offset, source_offset) + SAMPLE_SPACING / 2,
        "entryOffsetM": math.dist(official.coords[0], native.coords[0]),
        "exitOffsetM": math.dist(official.coords[-1], native.coords[-1]),
        "status": "source_to_fitted_axis_measured_native_gameplay_pending",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--route", required=True, type=Path)
    parser.add_argument("--fit", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    result = measure(args.route, args.fit)
    with args.out.open("x", encoding="utf-8") as file:
        file.write(dump_json(result) + "\n")


if __name__ == "__main__":
    main()
