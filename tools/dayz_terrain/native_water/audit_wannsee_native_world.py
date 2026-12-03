#!/usr/bin/env python3
"""Tie the 37 Wannsee water objects to exact native WRP physical readback."""

import argparse
from pathlib import Path
import re
import struct
import subprocess

from audit_water_deployment import PHYSICAL_PATTERN
from compose_wannsee_candidate import STOCK_MODEL, STOCK_SHA256, pose, rows, verify_append
from package_catalog import BuildError, checked_file, file_sha256, read_json, require_new, write_json
from pack_wannsee_water_fixture import ARCHIVE, PREFIX
from verify_city_wrp import odol_bounds, require


def sha(path):
    return file_sha256(checked_file(path))


def ready_water(candidate, base, surface_path, depth_path, native_path, signed):
    world_file = candidate / "wannsee-world-proof.json"
    world = read_json(world_file)
    editable = candidate / "berlinfull.wrp"
    surface = read_json(surface_path)
    depth = read_json(depth_path)
    native = read_json(native_path)
    package = read_json(signed / "proof.json")
    base_sha = sha(base)
    editable_sha = sha(editable)
    world_sha = sha(world_file)
    native_sha = sha(native_path)
    terrain_sha = sha(depth_path)
    surface_sha = sha(surface_path)
    pin = surface["placementCandidate"]
    table = candidate / "candidate-placements.tsv"
    table_sha = sha(table)
    require(world["format"] == "berlin-wannsee-cohort-world-1"
            and world["nativeWorldBuildAndWaterAcceptancePending"] is True
            and world["terrainMaterialsAndExistingObjectsByteIdentical"] is True
            and world["editableWrpSha256"] == editable_sha
            and world["sourceWrpSha256"] == base_sha == depth["editableWrpSha256"]
            == surface["targetEditableWrpSha256"]
            and world["nativeWaterAuditSha256"] == native_sha
            and world["terrainAuditSha256"] == terrain_sha
            and native["sourceSurfaceSha256"] == depth["surfaceManifestSha256"] == surface_sha
            and depth["placementSha256"] == pin["sha256"] == table_sha
            and depth["format"] == "berlin-wannsee-candidate-terrain-audit-1"
            and depth["nativeWaterAcceptancePending"] is True
            and native["format"] == "berlin-water-native-odol-1"
            and native["windowsCompilerExit"] == native["protonExit"] == 0
            and native["nativeWaterAcceptancePending"] is True,
            "Expected the exact Wannsee WRP, terrain, placement table and native-water audit")
    require(package["format"] == "berlin-wannsee-signed-water-fixture-1"
            and package["signatureVerifiedWithFixtureKey"] is True
            and package["diagnosticOnly"] is True and package["releaseApproval"] is False
            and package["nativeWaterAcceptancePending"] is True
            and package["stockAssetsPackaged"] is False
            and package["verifiedNativeWaterModels"] == pin["customCount"] == 13
            and package["verifiedPboMembers"] == 14
            and package["worldCandidateProofSha256"] == world_sha
            and package["candidateEditableWrpSha256"] == editable_sha
            and package["nativeWaterAuditSha256"] == native_sha
            and package["terrainAuditSha256"] == terrain_sha
            and package["archiveSha256"] == sha(signed / ARCHIVE),
            "Signed water assets are not bound to this exact Wannsee world candidate")
    keys, signatures = list(signed.glob("*.bikey")), list(signed.glob(f"{ARCHIVE}.*.bisign"))
    require(len(keys) == len(signatures) == 1
            and signatures[0].name == f"{ARCHIVE}.{keys[0].stem}.bisign"
            and package["publicKeySha256"] == sha(keys[0])
            and package["signatureSha256"] == sha(signatures[0]),
            "Signed water signature or public key differs from the verified asset package")

    source_models = {row["model"] for row in surface["tiles"]}
    custom_models = {row["model"]: row for row in native["models"]}
    require(len(custom_models) == len(native["models"]) == native["verifiedModels"] == 13
            and set(custom_models) == source_models == set(package["assetReferences"])
            and len(package["assetReferences"]) == 13
            and all(name.startswith(PREFIX + "/") for name in custom_models),
            "Source, native readback and signed water model sets differ")
    stock = candidate / "model-root" / STOCK_MODEL
    require(sha(stock) == STOCK_SHA256, "The measured stock pond model changed")
    centers = {STOCK_MODEL: odol_bounds(stock)[2]}
    for model, report in custom_models.items():
        path = candidate / "model-root" / model
        require(sha(path) == report["nativeSha256"]
                and list(odol_bounds(path)[2]) == report["modelCenter"],
                f"The native model or centre used by the world candidate changed: {model}")
        centers[model] = report["modelCenter"]

    placements = rows(table)
    require(len(placements) == 37 and pin["stockCount"] == 24
            and sum(row["model"] == STOCK_MODEL for row in placements) == 24
            and len({row["id"] for row in placements}) == 37,
            "Expected exactly 24 stock and 13 custom Wannsee placements")
    expected = {}
    for row in placements:
        model = row["model"]
        key = (model, pose(row, centers[model]))
        require(key not in expected, f"Duplicate water model and transform: {row['id']}")
        expected[key] = row["id"]
    count, appended = verify_append(base, editable, expected, pin["retainedStockPilotObjectId"])
    require(count == world["preservedObjects"]
            and len(appended) == 37 and appended.keys() == world["newObjects"].keys(),
            "The inherited or appended object inventory differs from the candidate proof")
    verified = {}
    for row in placements:
        key = row["id"]
        record = appended[key]
        earlier = world["newObjects"][key]
        require(record["objectId"] == earlier["objectId"] and record["model"] == earlier["model"]
                and struct.pack("<12f", *record["matrix"]) == struct.pack("<12f", *earlier["matrix"]),
                f"Editable WRP object ID, model or matrix differs from the pinned placement: {key}")
        verified[key] = {**record, "requestedDayzXYZ": [float(row[field]) for field in ("x", "y", "z")],
                         "modelCenter": centers[record["model"]], "scale": float(row["scale"])}
    return editable, verified, {
        "baseEditableWrpSha256": base_sha, "candidateEditableWrpSha256": editable_sha,
        "worldCandidateProofSha256": world_sha, "terrainAuditSha256": terrain_sha,
        "nativeWaterAuditSha256": native_sha, "signedWaterProofSha256": sha(signed / "proof.json"),
        "signedWaterArchiveSha256": package["archiveSha256"], "placementTableSha256": table_sha,
        "preservedObjectCount": count, "retainedStockPilotObjectId": pin["retainedStockPilotObjectId"],
        "stockPlacementsVerified": 24, "customPlacementsVerified": 13,
    }


def verify_bake(importer, editable, compiled, expected_objects):
    lines = subprocess.check_output(
        [checked_file(importer), "check-bake", editable, checked_file(compiled), "--physical"], text=True,
    ).strip()
    match = re.fullmatch(PHYSICAL_PATTERN, lines)
    require(match is not None, "Missing the independent native terrain, model path and transform proof")
    elevations, material_cells, materials, objects, models = map(int, match.groups())
    require((elevations, material_cells) == (4096 ** 2, 1024 ** 2)
            and materials > 0 and models > 0 and objects == expected_objects,
            "Native physical readback covered an unexpected raster or object count")
    return {"verifiedElevationCells": elevations, "verifiedMaterialCells": material_cells,
            "verifiedOrderedTerrainMaterials": materials, "verifiedObjectIdsAndFullMatrices": objects,
            "verifiedIndexedModelPaths": models, "physicalCheckOutput": lines}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("base", "candidate", "native", "surface-manifest", "terrain-proof",
                 "native-audit", "signed-water", "importer", "out"):
        parser.add_argument("--" + flag, type=Path, required=True)
    args = parser.parse_args()
    try:
        require_new(args.out)
        editable, objects, proof = ready_water(args.candidate, args.base, args.surface_manifest,
                                                args.terrain_proof, args.native_audit, args.signed_water)
        native_sha = sha(args.native)
        counts = verify_bake(args.importer, editable, args.native, proof["preservedObjectCount"] + len(objects))
        require(sha(args.native) == native_sha and sha(editable) == proof["candidateEditableWrpSha256"],
                "A WRP changed during the native physical check")
        write_json(args.out, {
            "format": "berlin-wannsee-native-water-world-audit-1",
            "nativeWrpSha256": native_sha, "physicalVerifierSha256": sha(args.importer),
            **proof, **counts, "verifiedNewObjects": objects,
            "nativeWaterGameplayAcceptancePending": True,
        })
    except (BuildError, KeyError, OSError, TypeError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Wannsee native water world: {error}\n")
    print(args.out)


if __name__ == "__main__":
    main()
