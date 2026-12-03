#!/usr/bin/env python3
"""Measure water-column coverage above an unchanged, verified Berlin terrain."""
import argparse
import json
import math
from pathlib import Path
import struct
import sys

import shapely
from shapely.geometry import Polygon, box

from prepare_surface import AREA_TOLERANCE, FRAME, ORIGIN, digest, json_file, polygons

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dayz_assets"))
from native_ground import NativeGround
from native_room_fit import clip_ring


TERRAIN_FRAME = (*ORIGIN, ORIGIN[0] + FRAME, ORIGIN[1] + FRAME)
DEPTH_THRESHOLDS = (0.0, 0.05, 1.5)
DEPTH_LABELS = ("positiveColumnM2", "atLeast5CmM2", "atLeast150CmM2")


def checked_surface(manifest_path):
    manifest = json.loads(manifest_path.read_bytes())
    if (manifest["version"] != 1 or manifest["world"] != "berlinfull"
            or manifest["crs"] != "EPSG:25833" or manifest["verticalDatum"] != "m NHN"
            or manifest["originUtm"] != list(ORIGIN)
            or manifest["nativeStatus"] != "source_fixture_only"
            or manifest["terrainBedWritten"]):
        raise ValueError(f"{manifest_path}: expected unmodified surveyed water surface source")

    stage = manifest["stage"]["stageM"]
    if not math.isfinite(stage):
        raise ValueError(f"{manifest_path}: missing finite water height")
    tiles = []
    identifiers = set()
    for entry in manifest["tiles"]:
        name = entry["id"]
        path = manifest_path.parent / "meshes" / (name + ".json")
        if (name in identifiers or not name.replace("_", "").isalnum()
                or path.relative_to(manifest_path.parent).as_posix() != entry["meshPath"]
                or digest(path) != entry["meshSha256"]):
            raise ValueError(f"{manifest_path}: duplicate, unexpected, or modified mesh {name}")
        identifiers.add(name)
        mesh = json.loads(path.read_bytes())
        e, n = mesh["origin"]
        if (mesh["name"] != name or mesh["stageM"] != stage
                or entry["dayzXYZ"] != [e - ORIGIN[0], stage, n - ORIGIN[1]]
                or len(mesh["triangles"]) != entry["triangles"]):
            raise ValueError(f"{path}: different placement, surface height, or triangle count")

        vertices = [(e + x, n + z) for x, z in mesh["points"]]
        triangles = []
        for face in mesh["triangles"]:
            if (len(face) != 3 or len(set(face)) != 3
                    or any(type(index) is not int or not 0 <= index < len(vertices) for index in face)):
                raise ValueError(f"{path}: invalid triangle indices")
            triangle = Polygon([vertices[index] for index in face])
            if not triangle.is_valid or triangle.area <= 0:
                raise ValueError(f"{path}: invalid triangle footprint")
            triangles.append(triangle)
        footprint = shapely.union_all(triangles)
        if (abs(footprint.area - entry["wetAreaM2"]) > AREA_TOLERANCE
                or abs(sum(triangle.area for triangle in triangles) - footprint.area) > AREA_TOLERANCE):
            raise ValueError(f"{path}: triangle footprint changed or overlaps itself")
        tiles.append((entry, footprint))

    surface = shapely.union_all([footprint for _, footprint in tiles])
    if (surface.area <= 0
            or abs(sum(footprint.area for _, footprint in tiles) - surface.area) > AREA_TOLERANCE
            or abs(surface.area - manifest["sourceWetAreaM2"]) > manifest["areaDifferenceM2"] + AREA_TOLERANCE):
        raise ValueError(f"{manifest_path}: area changed or tiles overlap")
    return manifest, tiles, surface


def terrain_parts(ground, domain, stage):
    west, south, east, north = domain.bounds
    e, n = ground.frame[:2]
    step = ground.step
    envelope = box(
        e + math.floor((west - e) / step) * step,
        n + math.floor((south - n) / step) * step,
        e + math.ceil((east - e) / step) * step,
        n + math.ceil((north - n) / step) * step,
    )
    covered = []
    included = {depth: [] for depth in DEPTH_THRESHOLDS}
    for native_tri in ground.floor_parts(envelope, (0, 0, 0)):
        in_surface = native_tri.intersection(domain)
        if in_surface.area <= 0:
            continue
        covered.append(in_surface)
        vertices = list(native_tri.exterior.coords)[:-1]
        if len(vertices) != 3:
            raise ValueError("The audit envelope split a native terrain triangle")
        columns = [stage - ground.height(e, n) for e, n in vertices]
        for depth in DEPTH_THRESHOLDS:
            # At exactly zero there is no water column, including on flat ground.
            if (depth == 0 and max(columns) <= 0) or max(columns) < depth:
                continue
            if min(columns) >= depth:
                included[depth].append(in_surface)
            else:
                ring = clip_ring(vertices, [height - depth for height in columns])
                if len(ring) >= 3:
                    part = Polygon(ring).intersection(in_surface)
                    if part.area > 0:
                        included[depth].append(part)
    if domain.difference(shapely.union_all(covered)).area > AREA_TOLERANCE:
        raise ValueError("Native terrain does not cover the water mesh")
    return {depth: shapely.union_all(parts) for depth, parts in included.items()}


def depth_report(regions, domain=None):
    areas = [part.area if domain is None else part.intersection(domain).area for part in regions.values()]
    return dict(zip(DEPTH_LABELS, areas))


def audit(manifest_path, ground):
    manifest, tiles, domain = checked_surface(manifest_path)
    # Water elevation uses the same Float32 transform field as native WRP Y.
    stage = struct.unpack("<f", struct.pack("<f", manifest["stage"]["stageM"]))[0]
    regions = terrain_parts(ground, domain, stage)
    areas = depth_report(regions)
    return {
        "reach": manifest["reachName"],
        "officialId": manifest["authoritativeOutline"]["officialId"],
        "surfaceManifestSha256": digest(manifest_path),
        "surveyedBedAreaM2": manifest["surveyedBedAreaM2"],
        "plannedWaterAreaM2": domain.area,
        "plannedSurfaceComponents": sum(1 for _ in polygons(domain)),
        "plannedSurfaceHoles": sum(len(part.interiors) for part in polygons(domain)),
        "sourceStageM": manifest["stage"]["stageM"],
        "float32StageM": stage,
        **areas,
        "terrainOccludedM2": domain.area - areas["positiveColumnM2"],
        "largest150CmComponentM2": max((p.area for p in polygons(regions[1.5])), default=0.0),
        "tiles": [{"id": entry["id"], "meshSha256": entry["meshSha256"],
                   "plannedAreaM2": polygon.area, **depth_report(regions, polygon)}
                  for entry, polygon in tiles],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--terrain", type=Path, required=True)
    parser.add_argument("--terrain-sha256", required=True)
    parser.add_argument("--manifest", type=Path, action="append", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    terrain_sha = digest(args.terrain)
    if terrain_sha != args.terrain_sha256:
        parser.error("Expected the pinned editable WRP terrain bytes")
    with NativeGround(args.terrain, TERRAIN_FRAME) as ground:
        reaches = [audit(path, ground) for path in args.manifest]
    json_file(args.out, {
        "format": "berlin-native-water-column-audit-1",
        "editableTerrainSha256": terrain_sha,
        "existingTerrainOnly": True,
        "scope": "Theoretical water-column area on unchanged native terrain. "
                 "No seabed measurement, placement, gameplay, or Windows validation.",
        "reaches": reaches,
    })


if __name__ == "__main__":
    main()
