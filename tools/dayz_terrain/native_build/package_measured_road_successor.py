#!/usr/bin/env python3
"""Verify a native Berlin road successor and sign its asset-only terrain delta."""

import argparse
import csv
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory

from append_verified_roads import ROAD_NAME, ROAD_PREFIX
from assemble_staged_city_world import compiler_inputs, confirm_world_build, copy_tree, verify_compiler
from package_catalog import (
    BuildError, MANIFEST, MODEL_LIST, ROOT, TERRAIN, members_file, model_paths, pack, read_json, require_new, write_json,
)
from package_wannsee_water_world import copy_catalog_with_world
from stage_measured_road_successor import CONTRACT, DRAFT, FORMAT, NATIVE, REPLAY, new_road_destination
from stage_reviewed_city_world import require, sha
from stage_wannsee_water_world import WORLD, verify_asset


def catalog_with_roads(parent, catalog, stage, wrp, road_files):
    manifest = copy_catalog_with_world(parent / "catalog", catalog, stage, wrp)
    table = members_file(catalog, TERRAIN)
    with table.open(encoding="utf-8", newline="") as stream:
        old_rows = list(csv.reader(stream, delimiter="\t"))
    existing = {row[0] for row in old_rows}
    extra = {}
    for model, asset in road_files.items():
        relative = Path(model).relative_to(ROOT)
        require(relative.parent.as_posix() == "models/streets"
                and ROAD_NAME.fullmatch(relative.stem) and relative.suffix == ".p3d"
                and relative.as_posix() not in existing,
                f"Invalid or existing terrain road member: {model}")
        extra[relative.as_posix()] = (sha(asset), asset.stat().st_size)
    require(len(existing) == len(old_rows) and len(extra) == len(road_files) > 0,
            "The terrain catalog requires unique newly added road assets")
    new_rows = [(name, *evidence) for name, evidence in extra.items()]
    with table.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerows(sorted([*old_rows, *new_rows], key=lambda row: row[0]))
    terrain = next(package for package in manifest["packages"] if package["archive"] == TERRAIN)
    terrain["files_sha256"] = sha(table)
    (catalog / MANIFEST).unlink()
    write_json(catalog / MANIFEST, manifest)
    return manifest


def validate_package_inputs(stage, parent):
    stage_proof = read_json(stage / "stage-proof.json")
    contract = read_json(stage / CONTRACT)
    native = read_json(stage / NATIVE)
    replay = read_json(stage / REPLAY)
    draft = read_json(stage / DRAFT)
    parent_proof = read_json(parent / "package-proof.json")
    parent_manifest = read_json(parent / "catalog" / MANIFEST)
    inherited = {name: checksum for name, checksum in parent_proof["archives_sha256"].items() if name != TERRAIN}
    pins = compiler_inputs(stage)
    models = contract["compiledRoadModelHashes"]
    require(stage_proof["format"] == FORMAT and stage_proof["worldCompilerStagingRun"] is True
            and stage_proof["diagnosticOnly"] is parent_proof["diagnosticOnly"] is True
            and stage_proof["releaseApproval"] is parent_proof["releaseApproval"] is False
            and contract["format"] == "berlin-measured-road-successor-contract-1"
            and contract["parentCompilerStageProofSha256"] == parent_proof["compilerStageProofSha256"]
            and contract["parentPackageProofSha256"] == sha(parent / "package-proof.json")
            and contract["parentPackageCatalogSha256"] == parent_proof["catalog_sha256"]
            == sha(parent / "catalog" / MANIFEST)
            and contract["parentNativeWrpSha256"] == parent_proof["wrp_sha256"]
            and stage_proof["expectedNonTerrainArchivesSha256"] == inherited
            and stage_proof["expectedArchiveCountWithNewTerrain"] == len(inherited) + 1
            and stage_proof["modelIndexSha256s"] == parent_manifest["city_model_indexes"]
            and stage_proof["reviewContractSha256"] == pins[CONTRACT] == sha(stage / CONTRACT)
            and stage_proof["editableWrpSha256"] == replay["editableWrpSha256"] == draft["editableWrpSha256"]
            == pins[WORLD] == sha(stage / WORLD)
            and stage_proof["worldModelsSha256"] == draft["worldModelsSha256"]
            == pins[Path(MODEL_LIST)] == sha(stage / MODEL_LIST)
            and stage_proof["editableObjectCount"] == draft["editableObjectCount"]
            and stage_proof["customModelPaths"] == parent_proof["native_model_count"] + len(models)
            and contract["roadDraftProofSha256"] == replay["draftProofSha256"] == pins[DRAFT] == sha(stage / DRAFT)
            and contract["nativeRoadProofSha256"] == replay["nativeRoadProofSha256"] == pins[NATIVE] == sha(stage / NATIVE)
            and contract["nativeRoadReplaySha256"] == pins[REPLAY] == sha(stage / REPLAY)
            and replay["nativePlacementReplayByteIdentical"] is True
            and native["status"] == "verified_exact_native_road_models"
            and native["verifiedModelCount"] == len(native["models"]) == len(models) > 0
            and models == replay["compiledRoadModelHashes"] == {row["model"]: row["odolSha256"] for row in native["models"]},
            "The signed parent, native roads, replay and compiler stage do not match")
    parent_model_list = parent / "catalog" / MODEL_LIST
    require(sha(parent_model_list) == parent_manifest["world_models_sha256"],
            "The signed parent's model list has changed")
    old_models = set(model_paths(parent_model_list))
    require(models.keys().isdisjoint(old_models) and set(model_paths(stage / MODEL_LIST)) == old_models | models.keys(),
            "Native terrain must add only the exact verified road model set")
    road_files = {}
    for model, checksum in models.items():
        require(Path(model).parent.as_posix() == ROAD_PREFIX and ROAD_NAME.fullmatch(Path(model).stem),
                f"Unexpected staged model outside the road namespace: {model}")
        relative = Path("project") / model
        require(pins[relative] == checksum, f"Native road not pinned to the compiler input: {model}")
        verify_asset(stage / relative, checksum, b"ODOL")
        road_files[model] = stage / relative
    return stage_proof, parent_proof, inherited, road_files


def assemble(args):
    stage, parent, target = args.stage, args.parent, args.output
    require_new(target)
    require(not any(target.is_relative_to(path) for path in (stage, parent)),
            "Write the signed road package outside its immutable inputs")
    proof, parent_proof, inherited, files = validate_package_inputs(stage, parent)
    editable, wrp = stage / WORLD, stage / "output" / "berlinfull.wrp"
    recovery = None
    if args.confirm_native_finish is None:
        native_sha = verify_compiler(stage, wrp)
    else:
        recovery = confirm_world_build(stage, args.confirm_native_finish, wrp, editable, args.importer)
        native_sha = recovery["wrp_sha256_by_attempt"][0]
    physical = subprocess.check_output(
        [args.importer, "check-bake", editable, wrp, "--physical"], text=True,
    ).strip()
    require(physical.endswith(
        f", {proof['editableObjectCount']} object IDs/transforms and "
        f"{proof['nativeReferencesIncludingStock']} indexed model paths match the source WRP"
    ), "Native World readback is missing exact objects or model references")
    require(recovery is None or recovery["confirmed_alternate_physical_readback"] == physical,
            "Independent native world compilers disagree on the road placements")

    release = parent / "release" / "@BerlinFull"
    reuse = {name: release / "addons" / name for name in inherited}
    require(sha(args.public_key) == sha(release / "keys" / args.public_key.name.lower()),
            "Use the signed parent package's key for the successor")
    with TemporaryDirectory(prefix="measured-road-release-", dir=target.parent) as temp:
        output = Path(temp) / "build"
        terrain = output / "compiled" / "terrain"
        terrain.parent.mkdir(parents=True)
        copy_tree(parent / "compiled" / "terrain", terrain)
        verify_asset(terrain / "config.bin", proof["worldConfigMemberSha256"], b"\x00raP")
        verify_asset(terrain / wrp.name, parent_proof["wrp_sha256"], b"OPRW")
        (terrain / wrp.name).unlink()
        copy_tree(wrp, terrain / wrp.name)
        verify_asset(terrain / wrp.name, native_sha, b"OPRW")
        for model, asset in files.items():
            dest = new_road_destination(terrain, Path(model).relative_to(ROOT))
            copy_tree(asset, dest)
        catalog = output / "catalog"
        manifest = catalog_with_roads(parent, catalog, stage, wrp, files)
        require(manifest["city_model_indexes"] == proof["modelIndexSha256s"],
                "The road catalog must retain all parent city indexes")
        report = pack(catalog, terrain.parent, args.private_key, args.public_key,
                      release / "mod.cpp", output / "release" / "@BerlinFull", args.dayzmake, reuse=reuse)
        actual = dict(report["archives_sha256"])
        actual.pop(TERRAIN)
        require(actual == inherited and report["wrp_sha256"] == native_sha
                and report["native_model_count"] == proof["customModelPaths"],
                "The road successor must preserve every signed non-terrain archive")
        write_json(output / "package-proof.json", {
            **report, "diagnosticOnly": True, "releaseApproval": False,
            "compilerStageProofSha256": sha(stage / "stage-proof.json"),
            "parentPackageProofSha256": sha(parent / "package-proof.json"),
            "nativeRoadProofSha256": sha(stage / NATIVE), "nativeRoadReplaySha256": sha(stage / REPLAY),
            "compiledRoadModelHashes": {model: sha(asset) for model, asset in files.items()},
            "physicalCheckOutput": physical, "heldCityGmlIds": proof["heldCityGmlIds"],
            "nativeWaterGameplayAcceptancePending": True, "hausHuthDoorGameplayAcceptancePending": True,
            "cityAreaGameplayAcceptancePending": True, "vehicleRoadGameplayAcceptancePending": True,
            **{name: parent_proof[name] for name in (
                "changedSatelliteMembers", "satelliteOverlayProofSha256", "nativeRenderingAcceptancePending",
            ) if name in parent_proof},
            **({"native_compiler_recovery": recovery} if recovery else {}),
        })
        require_new(target)
        output.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("stage", "parent", "output"):
        parser.add_argument(name, type=Path)
    for name in ("importer", "dayzmake", "private-key", "public-key"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--confirm-native-finish", type=Path, metavar="SECOND_BUILD")
    args = parser.parse_args()
    try:
        for field in ("stage", "parent", "importer", "dayzmake", "private_key", "public_key", "confirm_native_finish"):
            value = getattr(args, field)
            if value is not None:
                setattr(args, field, value.resolve(strict=True))
        args.output = args.output.parent.resolve(strict=True) / args.output.name
        assemble(args)
    except (BuildError, KeyError, TypeError, ValueError, OSError, sqlite3.Error, subprocess.SubprocessError) as error:
        parser.exit(1, f"Cannot package measured road successor: {error}\n")
    print(args.output / "package-proof.json")


if __name__ == "__main__":
    main()
