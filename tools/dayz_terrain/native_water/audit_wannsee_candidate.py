#!/usr/bin/env python3
"""Check the Wannsee placement cohort against the exact editable terrain height."""

import argparse
import csv
import json
import math
from pathlib import Path
import re
import struct

import shapely
from shapely.geometry import Polygon, box

from audit_reach_terrain import NativeGround, TERRAIN_FRAME, depth_report, terrain_parts
from prepare_surface import AREA_TOLERANCE, ORIGIN, digest, json_file


STOCK_MODEL = "dz/water/ponds/lake_50x50.p3d"
CUSTOM_ROOT = "riffy/berlinfull/models/water/wannsee_adjacent/"


def custom_footprint(entry, folder, x, z, stage):
    name = entry["id"]
    filename = folder / "meshes" / (name + ".json")
    if (not re.fullmatch(r"berlin_water_wannsee_adjacent_[0-9]+_[0-9]+", name)
            or entry["meshPath"] != f"meshes/{name}.json" or digest(filename) != entry["meshSha256"]):
        raise ValueError(f"Unexpected or modified Wannsee mesh {name}")
    mesh = json.loads(filename.read_bytes())
    if (mesh["name"] != name or mesh["origin"] != [x + ORIGIN[0], z + ORIGIN[1]]
            or mesh["stageM"] != stage or len(mesh["triangles"]) != entry["triangles"]
            or entry["model"] != CUSTOM_ROOT + name + ".p3d"
            or entry["dayzXYZ"] != [x, stage, z]):
        raise ValueError(f"Wannsee mesh and placement differ for {name}")
    e, n = mesh["origin"]
    vertices = [(e + u, n + v) for u, v in mesh["points"]]
    triangles = []
    for face in mesh["triangles"]:
        if (len(face) != 3 or len(set(face)) != 3
                or any(type(i) is not int or not 0 <= i < len(vertices) for i in face)):
            raise ValueError(f"Invalid Wannsee triangle in {name}")
        triangle = Polygon([vertices[i] for i in face])
        if not triangle.is_valid or triangle.area <= 0:
            raise ValueError(f"Degenerate Wannsee triangle in {name}")
        triangles.append(triangle)
    return nonoverlapping(triangles)


def nonoverlapping(parts):
    union = shapely.union_all(parts)
    if union.area <= 0 or abs(sum(part.area for part in parts) - union.area) > AREA_TOLERANCE:
        raise ValueError("Invalid, empty, or overlapping Wannsee surface")
    return union


def candidate(terrain, manifest_path):
    manifest = json.loads(manifest_path.read_bytes())
    stage = manifest["stageMNHN"]
    pin = manifest["placementCandidate"]
    placements = manifest_path.parent / "candidate-placements.tsv"
    terrain_sha = digest(terrain)
    if (manifest["world"] != "berlinfull" or manifest["crs"] != "urn:ogc:def:crs:EPSG::25833"
            or manifest["originUtm"] != list(ORIGIN) or manifest["verticalDatum"] != "DHHN2016"
            or manifest["targetEditableWrpSha256"] != terrain_sha or not math.isfinite(stage)
            or pin["file"] != placements.name or pin["sha256"] != digest(placements)):
        raise ValueError("Wrong terrain or altered Wannsee placement source")

    stock, custom = {}, {}
    expected_custom = {entry["id"]: entry for entry in manifest["tiles"]}
    if len(expected_custom) != len(manifest["tiles"]):
        raise ValueError("Duplicate custom mesh ID in the source")
    with placements.open(newline="", encoding="utf-8") as source:
        for row in csv.DictReader(source, delimiter="\t"):
            name, model = row["id"], row["model"]
            x, y, z, yaw, scale = (float(row[key]) for key in ("x", "y", "z", "yaw", "scale"))
            if name in stock or name in custom or y != stage or yaw != 0:
                raise ValueError(f"Duplicate ID or invalid elevation or rotation: {name}")
            if model == STOCK_MODEL and scale in (0.5, 1.) and name.startswith("wannsee_stock_"):
                # The registered native lake_50x50 Roadway spans 52 m full-size.
                e, n, half = x + ORIGIN[0], z + ORIGIN[1], 26. * scale
                stock[name] = box(e - half, n - half, e + half, n + half)
            elif name in expected_custom and model == expected_custom[name]["model"] and scale == 1:
                custom[name] = custom_footprint(expected_custom[name], manifest_path.parent, x, z, stage)
            else:
                raise ValueError(f"Unknown compiled-model reference or scale: {name}")
    if len(stock) != pin["stockCount"] or set(custom) != set(expected_custom) or len(custom) != pin["customCount"]:
        raise ValueError("Incomplete Wannsee placement cohort")

    groups = {"stock": nonoverlapping(list(stock.values())), "custom": nonoverlapping(list(custom.values()))}
    domain = nonoverlapping(list(groups.values()))
    if (abs(groups["stock"].area - pin["stockAreaM2"]) > AREA_TOLERANCE
            or abs(groups["custom"].area - pin["customAreaM2"]) > AREA_TOLERANCE):
        raise ValueError("Wannsee cohort footprint changed")

    stage_f32 = struct.unpack("<f", struct.pack("<f", stage))[0]
    with NativeGround(terrain, TERRAIN_FRAME) as ground:
        regions = terrain_parts(ground, domain, stage_f32)
    return {
        "format": "berlin-wannsee-candidate-terrain-audit-1",
        "surfaceManifestSha256": digest(manifest_path), "placementSha256": pin["sha256"],
        "editableWrpSha256": terrain_sha, "stageMNHN": stage_f32,
        "plannedAreaM2": domain.area, **depth_report(regions),
        "groups": {name: {"plannedAreaM2": footprint.area, **depth_report(regions, footprint)}
                   for name, footprint in groups.items()},
        "tiles": [{"id": name, "plannedAreaM2": footprint.area, **depth_report(regions, footprint)}
                  for name, footprint in (*stock.items(), *custom.items())],
        "nativeWaterAcceptancePending": True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("terrain", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("proof", type=Path)
    args = parser.parse_args()
    if args.proof.exists() or args.proof.is_symlink():
        parser.exit(1, "Use a new Wannsee terrain proof path.\n")
    try:
        report = candidate(args.terrain, args.manifest)
        json_file(args.proof, report)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"Wannsee terrain audit: {error}\n")


if __name__ == "__main__":
    main()
