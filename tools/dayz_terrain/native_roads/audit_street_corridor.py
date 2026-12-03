#!/usr/bin/env python3
"""Audit source road meshes along a selected official route without launching DayZ."""

import argparse
from collections import defaultdict
from pathlib import Path
import re

from shapely import union_all
from shapely.affinity import translate
from shapely.geometry import LineString, Polygon, box, shape
from shapely.ops import linemerge

from prepare_detailnetz import dump_json, geometry_parts
from prepare_street_batch import label, read_checkpoint, record_hash
from prepare_street_surfaces import clip_polygons, digest, index_provenance, json_file, read_exclusion_sources
from street_index import LAYERS, StreetIndex, block_bounds
from street_seams import compare_profiles


def load_axis(detailnetz, description):
    name, *identifiers = description
    found = {f["id"]: shape(f["geometry"]) for f in detailnetz["features"] if f["id"] in identifiers}
    if not identifiers or len(identifiers) != len(set(identifiers)) or set(found) != set(identifiers):
        raise ValueError(f"{name}: expected unique Detailnetz source sections")
    line = linemerge([found[key] for key in identifiers])
    if line.geom_type != "LineString" or not line.is_simple:
        raise ValueError(f"{name}: Detailnetz sections do not form one continuous axis")
    if line.coords[0][1] > line.coords[-1][1]:
        line = LineString(tuple(reversed(line.coords)))
    return name, identifiers, line


def audit_mlod(directory, checkpoint, expected):
    report_path = directory / "manifest.json"
    report = json_file(report_path)
    hashes = {row["name"]: row for row in report["tiles"]}
    if (report["status"] != "mlod_source_readback_only"
            or report["sourceManifestSha256"] != checkpoint["meshSha256"]
            or report["terrainSha256"] != expected["terrainSha256"]
            or len(hashes) != len(report["tiles"]) or sorted(hashes) != checkpoint["models"]
            or sum(row["triangles"] for row in hashes.values()) != checkpoint["triangles"]):
        raise ValueError(f"{directory}: MLOD readback points to different source geometry")
    for name, row in hashes.items():
        if row["file"] != f"models/{name}.p3d" or digest(directory / row["file"]) != row["sha256"]:
            raise ValueError(f"{directory}: source P3D checksum differs for {name}")
    return {"sha256": digest(report_path), "maxWorldCoordinateErrorM": max(
        (row["maxWorldCoordinateErrorM"] for row in hashes.values()), default=0.)}


def surface_faces(record, wet):
    carriageway = []
    wet_overlap = 0.
    for tile in record["tiles"]:
        east, north, _ = tile["originUtm"]
        boundary = box(east - 48., north - 48., east + 48., north + 48.)
        local_wet = translate(wet.intersection(boundary), -east, -north)
        if tile["kind"] != "carriageway" and local_wet.is_empty:
            continue
        triangles = [Polygon([tile["vertices"][i][:2] for i in face]) for face in tile["faces"]]
        if not local_wet.is_empty:
            wet_overlap += sum(triangle.intersection(local_wet).area for triangle in triangles)
        if tile["kind"] == "carriageway":
            carriageway.append(translate(union_all(triangles), east, north))
    return union_all(carriageway), wet_overlap


def describe_axis(line, scope, carriageway, wet):
    from_exact = line.intersection(scope)
    missing = from_exact.difference(carriageway)
    missing_clearance = missing.difference(carriageway.buffer(.10))
    gaps = [{"lengthM": part.length, "startUtm": part.coords[0], "endUtm": part.coords[-1],
             "midpointChainageM": line.project(part.interpolate(.5, normalized=True))}
            for part in geometry_parts(missing_clearance, "LineString") if part.length >= .10]
    return {"axisLengthM": from_exact.length, "strictMissingM": missing.length,
            "missingBeyond10cmM": missing_clearance.length, "overOfficialWaterM": from_exact.intersection(wet).length,
            "gapsOver10cm": gaps}


def audit(args):
    header = json_file(args.batch / "batch.json")
    if header["batchSha256"] != record_hash({key: value for key, value in header.items() if key != "batchSha256"}):
        raise ValueError("The batch provenance checksum failed")
    expected = header["inputs"]
    if expected["waterSourceSha256"] != digest(args.water) or expected["bridgeSourceSha256"] != [
            digest(path) for path in args.original_bridge]:
        raise ValueError("The tested road masks differ from the batch inputs")
    wet_source, _ = read_exclusion_sources(args.water, args.original_bridge)
    _, added_bridge = read_exclusion_sources(args.water, args.additional_bridge) if args.additional_bridge else ([], [])
    detailnetz = json_file(args.detailnetz)
    if (detailnetz["crs"]["properties"]["name"] != "urn:ogc:def:crs:EPSG::25833"
            or detailnetz["numberMatched"] != detailnetz["numberReturned"]
            or detailnetz["numberReturned"] != len(detailnetz["features"])):
        raise ValueError("The specified Detailnetz capture is incomplete")
    axes = {name: (ids, line) for name, ids, line in (load_axis(detailnetz, value) for value in args.axis)}
    if len(axes) != len(args.axis):
        raise ValueError("Every Detailnetz route needs a unique label")
    blocks, ties = {tuple(row) for row in args.block}, {tuple(row) for row in args.connection}
    if blocks & ties:
        raise ValueError("A block must be either newly built or a previously verified connection")
    verified = set()
    checkpoints, reports, seams, names = {}, {}, [], set()
    totals = defaultdict(float)
    with StreetIndex(args.index) as index:
        if any(expected[key] != value for key, value in index_provenance(index).items()):
            raise ValueError("Street source index differs from the checked road batch")
        for block in sorted(blocks | ties):
            name, bounds = label(block), block_bounds(*block)
            checkpoint = read_checkpoint(args.batch, block, header["batchSha256"], verified)
            if checkpoint is None:
                raise ValueError(f"{name}: no verified source mesh")
            checkpoints[block] = checkpoint
            if names.intersection(checkpoint["models"]):
                raise ValueError(f"{name}: duplicate model names in the supplied blocks")
            names.update(checkpoint["models"])
            scope = box(*bounds)
            if block in blocks and any(part.intersection(scope).area > 0. for part in added_bridge):
                raise ValueError(f"{name}: a new bridge mask changes this block")
            wet = clip_polygons(wet_source, scope)
            mesh = json_file(args.batch / name / "mesh.json")
            if mesh["boundsUtm"] != list(bounds) or any(mesh[key] != value for key, value in expected.items()):
                raise ValueError(f"{name}: the mesh has a different frame or input identity")
            carriageway, output_overlap = surface_faces(mesh, wet)
            if output_overlap > .000001:
                raise ValueError(f"{name}: road geometry intersects the water mask by {output_overlap:.9f}m²")
            report = {"boundsUtm": list(bounds), "existingTie": block in ties, "models": len(checkpoint["models"]),
                      "triangles": checkpoint["triangles"], "meshSha256": checkpoint["meshSha256"],
                      "checkpointSha256": checkpoint["checkpointSha256"], "officialWaterAreaM2": wet.area,
                      "nativeRoadWaterOverlapM2": output_overlap, "axes": {}}
            if not wet.is_empty:
                surveyed = [geometry.intersection(wet) for _, source in LAYERS
                            for _, geometry in index.features(source, bounds)]
                report["surveyedStreetWaterOverlapM2"] = union_all(surveyed).area
            if block in blocks:
                report["mlod"] = audit_mlod(args.mlod / name, checkpoint, expected)
            for direction, (_, line) in axes.items():
                measurement = describe_axis(line, scope, carriageway, wet)
                report["axes"][direction] = measurement
                if block in blocks:
                    totals[direction] += measurement["axisLengthM"]
            reports[name] = report
            for prior, side, opposite in (((block[0] - 1, block[1]), "south", "north"),
                                          ((block[0], block[1] - 1), "west", "east")):
                if prior not in checkpoints:
                    continue
                measured = compare_profiles(checkpoint["boundaryProfiles"][side],
                                            checkpoints[prior]["boundaryProfiles"][opposite])
                if not all(report["passed"] for report in measured.values()):
                    raise ValueError(f"{label(prior)} to {name}: seam verification failed")
                seams.append({"blocks": [label(prior), name], "coverage": measured})
    return {"format": "berlin-street-corridor-audit-1", "batch": header,
            "detailnetzSha256": digest(args.detailnetz), "detailnetzAxisIds": {name: ids for name, (ids, _) in axes.items()},
            "externalBridgeMaskSha256": [digest(path) for path in args.additional_bridge],
            "newAxisLengthM": dict(totals), "blocks": reports, "seams": seams,
            "nativeBinarized": False, "runtimeDriveTested": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("batch", "mlod", "index", "detailnetz", "water", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("original-bridge", "additional-bridge"):
        parser.add_argument("--" + name, type=Path, action="append", default=[])
    parser.add_argument("--block", nargs=2, type=int, action="append", required=True, metavar=("ROW", "COLUMN"))
    parser.add_argument("--connection", nargs=2, type=int, action="append", default=[], metavar=("ROW", "COLUMN"))
    parser.add_argument("--axis", nargs="+", action="append", required=True, metavar="NAME_OR_FEATURE_ID")
    args = parser.parse_args()
    result = audit(args)
    with args.out.open("x", encoding="utf-8") as file:
        file.write(dump_json(result) + "\n")


if __name__ == "__main__":
    main()
