#!/usr/bin/env python3
"""Verify the exact packaged Wannsee stock-pond deployment without running DayZ."""

import argparse
from hashlib import sha256
import json
from mmap import ACCESS_READ, mmap
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

from shapely.geometry import box, shape

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / path)
               for path in ("dayz_assets", "native_build")]
from native_ground import NativeGround
from package_catalog import pbo_members, pbo_prefix
from verify_city_wrp import IDENTITY, digest, objects, odol_bounds, prefix_end, require


FRAME = (368000., 5796000., 417152., 5845152.)
POSITION = (7776., 29.410, 14196.)
BED = 22.910
FOOTPRINT = 26.
DEPTH_ID = "morphologie_gewaesser_pol.40618"
POND = "dz/water/ponds/lake_50x50.p3d"
STOCK_POND_SHA256 = "83fdabb338ab006016581ce2f05f4facfc12721de73e10e420cace2eb44dc4f4"
REQUIRED_ADDONS = re.compile(r"\brequiredAddons\s*\[\s*\]\s*=\s*\{([^}]*)\}", re.I)
PHYSICAL_PATTERN = (
    r"(\d+) native elevations, (\d+) material cells, (\d+) ordered terrain materials, "
    r"(\d+) object IDs/transforms and (\d+) indexed model paths match the source WRP"
)


def run(tool, *args):
    return subprocess.run((tool, *args), check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True).stdout


def read_archive(path, temporary, native_sha):
    with path.open("rb") as stream:
        require(pbo_prefix(stream) == "riffy/berlinfull", "Unexpected terrain PBO prefix")
        entries = list(pbo_members(stream))
        offset = stream.tell()
        archive_size = path.stat().st_size
        require(offset + sum(size for _, _, size in entries) <= archive_size, "Truncated PBO")
        checks = {}
        for original_name, method, size in entries:
            name = original_name.lower().replace("\\", "/")
            if name in ("config.bin", "berlinfull.wrp"):
                require(name not in checks and method == 0, f"Unexpected PBO encoding for {name}")
                stream.seek(offset)
                if name == "berlinfull.wrp":
                    remaining = size
                    digest_bytes = sha256()
                    while remaining:
                        data = stream.read(min(1024 * 1024, remaining))
                        require(bool(data), "Truncated packaged WRP")
                        digest_bytes.update(data)
                        remaining -= len(data)
                    observed = digest_bytes.hexdigest()
                    require(observed == native_sha, "Signed PBO contains a different compiled WRP")
                    checks[name] = {"sha256": observed, "bytes": size}
                else:
                    require(size < 1024 * 1024, "Unexpected terrain config size")
                    data = stream.read(size)
                    require(len(data) == size and data[:4] == b"\0raP", "Invalid terrain config payload")
                    (temporary / name).write_bytes(data)
                    checks[name] = {"sha256": sha256(data).hexdigest(), "bytes": size}
            offset += size
    require(len(checks) == 2, "Terrain PBO did not contain both signed world and config")
    return checks


def pose_binary(values):
    return struct.pack("<" + "f" * len(values), *values)


def read_placements(path, model_center):
    stock_count = 0
    expected_translation = tuple(origin + center for origin, center in zip(POSITION, model_center, strict=True))
    matches = []
    water_counts = {}
    count = 0
    with path.open("rb") as file, mmap(file.fileno(), 0, access=ACCESS_READ) as wrp:
        for identifier, model, transform, _ in objects(wrp, prefix_end(wrp)):
            count += 1
            if (model.startswith("dz/water/") or
                    model.startswith("riffy/berlinfull/models/water/")):
                water_counts[model] = water_counts.get(model, 0) + 1
            if model == POND:
                stock_count += 1
            if (model == POND and pose_binary(transform[9:]) == pose_binary(expected_translation)):
                require(transform[:9] == IDENTITY, "Wannsee probe is rotated or scaled")
                matches.append({
                    "objectId": identifier, "storedDayzXyz": transform[9:], "requestedDayzXyz": POSITION,
                    "restoredDayzOriginXyz": [v - c for v, c in zip(transform[9:], model_center, strict=True)],
                    "matrix": transform[:9], "path": model,
                })
    return {"objectCount": count, "nativeWaterNamespaceCounts": water_counts,
            "stockLakeObjectCount": stock_count, "wannseeExactStockPlacements": matches}


def read_bed(path, bathymetry):
    east, north = FRAME[0] + POSITION[0], FRAME[1] + POSITION[2]
    selected = [item for item in json.loads(bathymetry.read_bytes())["features"] if item["id"] == DEPTH_ID]
    require(len(selected) == 1, "The exact official depth band is missing or ambiguous")
    feature, = selected
    polygon = shape(feature["geometry"])
    footprint = box(east - FOOTPRINT, north - FOOTPRINT, east + FOOTPRINT, north + FOOTPRINT)
    require(polygon.is_valid and polygon.covers(footprint), "The official depth band does not cover the pond")
    depth = float(feature["properties"]["tiefe"])
    require(depth == 6.5 and abs((POSITION[1] - BED) - depth) < 1e-8,
            "The prepared bed must use the official 6.5 m lower depth band")
    with NativeGround(path, FRAME) as ground:
        samples = []
        for dz in range(-24, 25, 12):
            for dx in range(-24, 25, 12):
                height = ground.height(east + dx, north + dz)
                require(pose_binary((height,)) == pose_binary((BED,)), "The exact inherited stock pond bed changed")
                samples.append({"gameXZ": [POSITION[0] + dx, POSITION[2] + dz], "bedMNHN": height})
    return {"depthFeature": DEPTH_ID, "depthSourceSha256": digest(bathymetry),
            "minimumDepthM": depth, "stockFootprintM2": footprint.area, "samples": samples,
            "referenceWaterLevelMNHN": POSITION[1]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("archive", "key", "signature", "dayzmake", "importer", "source", "native", "bathymetry",
                 "stock-model", "out"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--expect", required=True, choices=("one-stock-pilot", "absent"))
    args = parser.parse_args()
    require(digest(args.stock_model) == STOCK_POND_SHA256, "Unexpected reference stock lake model")
    minimum, maximum, center = odol_bounds(args.stock_model)
    require(minimum[::2] == (-FOOTPRINT, -FOOTPRINT) and maximum[::2] == (FOOTPRINT, FOOTPRINT),
            "The pinned stock model does not have the 52 m surveyed footprint")
    native_sha = digest(args.native)
    with tempfile.TemporaryDirectory(prefix="riffy-water-config-") as directory:
        temporary = Path(directory)
        signed_members = read_archive(args.archive, temporary, native_sha)
        run(args.dayzmake, "verify", args.key, args.archive, args.signature)
        target = temporary / "config.cpp"
        run(args.dayzmake, "derapify", temporary / "config.bin", target)
        config = target.read_text()
    dependencies = REQUIRED_ADDONS.findall(config)
    require(len(dependencies) == 1, "Unexpected number of terrain configuration dependency lists")
    dependency_names = re.findall(r'"([^"]+)"', dependencies[0])
    physical = run(args.importer, "check-bake", args.source, args.native, "--physical").strip()
    match = re.fullmatch(PHYSICAL_PATTERN, physical)
    require(match is not None, "Missing exact native WRP terrain and object proof")
    elevations, material_cells, materials, object_count, model_count = map(int, match.groups())
    require((elevations, material_cells) == (4096 ** 2, 1024 ** 2), "Unexpected native WRP raster size")
    placement = read_placements(args.source, center)
    require(placement["objectCount"] == object_count, "Native object count differs from the editable inventory")
    expected = 1 if args.expect == "one-stock-pilot" else 0
    require(len(placement["wannseeExactStockPlacements"]) == expected, "Wannsee static pilot deployment differs")
    bed = read_bed(args.source, args.bathymetry)
    report = {
        "format": "riffy-wannsee-signed-water-deployment-audit-v1",
        "expectedDeployment": args.expect,
        "publicSignatureVerified": True,
        "signatureSha256": digest(args.signature),
        "publicKeySha256": digest(args.key),
        "signedArchiveSha256": digest(args.archive),
        "signedMembers": signed_members,
        "editableWrpSha256": digest(args.source),
        "verifiedComparisonToolSha256": digest(args.importer),
        "verifiedNativeGrid": {"elevations": elevations, "materialCells": material_cells,
                               "orderedMaterials": materials, "indexedModelPaths": model_count},
        "staticModelInventory": placement,
        "requiredAddons": dependency_names,
        "explicitDzWaterDependency": any(name.casefold() == "dz_water" for name in dependency_names),
        "stockPondOdolSha256": STOCK_POND_SHA256,
        "stockPondOdolCenterXyz": center,
        "surveyedBed": bed,
        "scope": "Signed static WRP and native terrain only. No mission-time overlays, client visibility or swimming verified.",
    }
    with args.out.open("x") as output:
        json.dump(report, output, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
