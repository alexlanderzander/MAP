#!/usr/bin/env python3
"""Stage and sign a surveyed water world while retaining the complete signed Berlin parent."""

import argparse
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from assemble_staged_city_world import compiler_inputs, confirm_world_build, copy_tree, verify_compiler
from package_catalog import (
    BuildError, MANIFEST, MODEL_LIST, ROOT, TERRAIN, model_paths, pack, read_json, require_new, write_json,
)
from package_wannsee_water_world import copy_catalog_with_world, extend_terrain_model_members
from stage_measured_road_successor import new_model_destination, predecessor
from stage_reviewed_city_world import SCREENED_RECEIPT, copy_compiler_base, require, sha
from stage_wannsee_water_world import REGISTRIES, WORLD, verify_asset

FORMAT = "berlin-surveyed-water-world-compiler-input-1"
REVIEWED_ROAD_CUT_FORMAT = "berlin-reviewed-road-cut-compiler-input-1"
HANDOFF = Path("receipts/surveyed-water-handoff.json")
PLACEMENT = Path("receipts/surveyed-water-world-proof.json")
MODEL = re.compile(r"riffy/berlinfull/models/water/([a-z0-9_]+)/berlin_water_\1_[0-9]{4}_[0-9]{4}\.p3d")


def water_additions(base, previous, pins, candidate, handoff):
    proposed = read_json(candidate / PLACEMENT.name)
    review = read_json(handoff)
    models = proposed["modelAssetsSha256"]
    resources = {}
    grouped = set()
    for group in review["compilerGroups"]:
        require(group["models"].keys().isdisjoint(grouped), "Water groups must contain unique compiled models")
        grouped.update(group["models"])
        for path, checksum in group["resources"].items():
            require(path.startswith("dz/") and path == path.lower() and ".." not in Path(path).parts,
                    f"Invalid stock water dependency: {path}")
            require(resources.setdefault(path, checksum) == checksum, f"Water groups disagree on {path}")
    inherited = set(model_paths(base / MODEL_LIST))
    require(review["format"] == "berlin-surveyed-water-batch-handoff-1"
            and proposed["format"] == "berlin-surveyed-water-batch-world-1"
            and proposed["handoffSha256"] == sha(handoff)
            and review["baseWrpSha256"] == previous["editableWrpSha256"]
            and review["baseStageProofSha256"] == sha(base / "stage-proof.json")
            and review["bedWrpSha256"] == proposed["sourceWrpSha256"]
            and proposed["preservedObjects"] == review["existingObjectCount"] == previous["editableObjectCount"]
            and proposed["terrainMaterialsAndExistingObjectsByteIdentical"] is True
            and len(proposed["nativeWaterAuditSha256"]) == len(review["compilerGroups"])
            and proposed["newObjects"].keys() == models.keys() == grouped
            and models.keys().isdisjoint(inherited)
            and set(model_paths(candidate / MODEL_LIST)) == inherited | models.keys()
            and all(MODEL.fullmatch(name) for name in models),
            "The native water append does not match the reviewed bed, models, and signed predecessor")
    verify_asset(candidate / WORLD.name, proposed["editableWrpSha256"], b"1WZD")
    for path, checksum in resources.items():
        relative = Path("project/DZ") / path.removeprefix("dz/")
        require(pins[relative] == checksum, f"The predecessor does not seal this verified water dependency: {path}")
        verify_asset(base / relative, checksum)
    return proposed


def stage(base, parent, candidate, handoff, target):
    require_new(target)
    require(not any(target.is_relative_to(path) for path in (base, parent, candidate)),
            "Place the water compiler stage outside its inputs")
    previous, package, inherited, pins = predecessor(
        base, parent, additional_formats=(FORMAT, SCREENED_RECEIPT, REVIEWED_ROAD_CUT_FORMAT))
    proposed = water_additions(base, previous, pins, candidate, handoff)
    models = proposed["modelAssetsSha256"]
    with TemporaryDirectory(prefix="surveyed-water-stage-", dir=target.parent) as temp:
        output = Path(temp) / "stage"
        copy_compiler_base(base, output, target)
        for relative in REGISTRIES:
            pins[relative] = sha(output / relative)
        (output / WORLD).unlink()
        copy_tree(candidate / WORLD.name, output / WORLD)
        copy_tree(candidate / MODEL_LIST, output / MODEL_LIST)
        pins[WORLD] = proposed["editableWrpSha256"]
        pins[Path(MODEL_LIST)] = sha(output / MODEL_LIST)
        for name, checksum in models.items():
            relative = Path("project") / name
            asset = candidate / "model-root" / name
            verify_asset(asset, checksum, b"ODOL")
            copy_tree(asset, new_model_destination(output, relative))
            pins[relative] = checksum
        for source, relative in ((handoff, HANDOFF), (candidate / PLACEMENT.name, PLACEMENT)):
            copy_tree(source, output / relative)
            pins[relative] = sha(output / relative)
        write_json(output / "stage-proof.json", {
            "format": FORMAT, "diagnosticOnly": True, "releaseApproval": False, "worldCompilerStagingRun": True,
            "parentCompilerStageProofSha256": sha(base / "stage-proof.json"),
            "parentPackageProofSha256": sha(parent / "package-proof.json"),
            "parentNativeWrpSha256": package["wrp_sha256"], "parentPackageCatalogSha256": package["catalog_sha256"],
            "waterWorldProofSha256": pins[PLACEMENT], "waterHandoffSha256": pins[HANDOFF],
            "editableWrpSha256": pins[WORLD], "worldModelsSha256": pins[Path(MODEL_LIST)],
            "editableObjectCount": proposed["preservedObjects"] + len(models),
            "customModelPaths": previous["customModelPaths"] + len(models),
            "nativeReferencesIncludingStock": previous["nativeReferencesIncludingStock"] + len(models),
            "expectedNonTerrainArchivesSha256": inherited,
            "expectedArchiveCountWithNewTerrain": len(inherited) + 1,
            "worldConfigMemberSha256": previous["worldConfigMemberSha256"],
            "modelIndexSha256s": previous["modelIndexSha256s"], "heldCityGmlIds": previous["heldCityGmlIds"],
            "compilerInputCount": len(pins),
        })
        (output / "inputs.sha256").write_text(
            "".join(f"{digest}  {target / path}\n" for path, digest in sorted(pins.items())), encoding="utf-8")
        require_new(target)
        output.rename(target)


def signed_inputs(stage, parent):
    review = read_json(stage / "stage-proof.json")
    proposed = read_json(stage / PLACEMENT)
    original = read_json(parent / "package-proof.json")
    manifest = read_json(parent / "catalog" / MANIFEST)
    inherited = {name: checksum for name, checksum in original["archives_sha256"].items() if name != TERRAIN}
    pins = compiler_inputs(stage)
    models = proposed["modelAssetsSha256"]
    require(review["format"] == FORMAT and review["worldCompilerStagingRun"] is True
            and review["diagnosticOnly"] is original["diagnosticOnly"] is True
            and review["releaseApproval"] is original["releaseApproval"] is False
            and review["parentCompilerStageProofSha256"] == original["compilerStageProofSha256"]
            and review["parentPackageProofSha256"] == sha(parent / "package-proof.json")
            and review["parentPackageCatalogSha256"] == original["catalog_sha256"] == sha(parent / "catalog" / MANIFEST)
            and review["parentNativeWrpSha256"] == original["wrp_sha256"]
            and review["expectedNonTerrainArchivesSha256"] == inherited
            and review["modelIndexSha256s"] == manifest["city_model_indexes"]
            and review["editableWrpSha256"] == proposed["editableWrpSha256"] == pins[WORLD] == sha(stage / WORLD)
            and review["worldModelsSha256"] == pins[Path(MODEL_LIST)] == sha(stage / MODEL_LIST)
            and review["waterWorldProofSha256"] == pins[PLACEMENT] == sha(stage / PLACEMENT)
            and review["waterHandoffSha256"] == proposed["handoffSha256"] == pins[HANDOFF] == sha(stage / HANDOFF)
            and review["editableObjectCount"] == proposed["preservedObjects"] + len(models)
            and review["customModelPaths"] == original["native_model_count"] + len(models)
            and proposed["newObjects"].keys() == models.keys()
            and proposed["terrainMaterialsAndExistingObjectsByteIdentical"] is True,
            "The reviewed native water additions and their signed terrain parent must match the staged world")
    old_list = parent / "catalog" / MODEL_LIST
    require(sha(old_list) == manifest["world_models_sha256"], "The parent model inventory has changed")
    old_models = set(model_paths(old_list))
    require(models.keys().isdisjoint(old_models) and set(model_paths(stage / MODEL_LIST)) == old_models | models.keys(),
            "The water successor must add only the exact verified water model set")
    files = {}
    for model, checksum in models.items():
        relative = Path("project") / model
        require(MODEL.fullmatch(model) and pins[relative] == checksum, f"Water model outside its sealed namespace: {model}")
        files[model] = stage / relative
        verify_asset(files[model], checksum, b"ODOL")
    return review, original, inherited, files


def sign(args):
    stage, parent, target = args.stage, args.parent, args.output
    require_new(target)
    require(not any(target.is_relative_to(path) for path in (stage, parent)),
            "Place the signed water successor outside its inputs")
    review, original, inherited, files = signed_inputs(stage, parent)
    editable, wrp = stage / WORLD, stage / "output" / WORLD.name
    recovery = None
    if args.confirm_native_finish is None:
        native_sha = verify_compiler(stage, wrp)
    else:
        recovery = confirm_world_build(stage, args.confirm_native_finish, wrp, editable, args.importer)
        native_sha = recovery["wrp_sha256_by_attempt"][0]
    physical = subprocess.check_output([args.importer, "check-bake", editable, wrp, "--physical"], text=True).strip()
    require(physical.endswith(
        f", {review['editableObjectCount']} object IDs/transforms and "
        f"{review['nativeReferencesIncludingStock']} indexed model paths match the source WRP"
    ), "Native world must match the terrain grid and all existing and added object transforms")
    require(recovery is None or recovery["confirmed_alternate_physical_readback"] == physical,
            "Independent native world compilers disagree on the surveyed water world")

    release = parent / "release" / "@BerlinFull"
    require(sha(args.public_key) == sha(release / "keys" / args.public_key.name.lower()),
            "Use the signed parent package's key for the successor")
    reuse = {name: release / "addons" / name for name in inherited}
    with TemporaryDirectory(prefix="surveyed-water-release-", dir=target.parent) as temp:
        output = Path(temp) / "build"
        terrain = output / "compiled" / "terrain"
        terrain.parent.mkdir(parents=True)
        copy_tree(parent / "compiled" / "terrain", terrain)
        verify_asset(terrain / "config.bin", review["worldConfigMemberSha256"], b"\x00raP")
        verify_asset(terrain / wrp.name, original["wrp_sha256"], b"OPRW")
        (terrain / wrp.name).unlink()
        copy_tree(wrp, terrain / wrp.name)
        verify_asset(terrain / wrp.name, native_sha, b"OPRW")
        for model, asset in files.items():
            copy_tree(asset, new_model_destination(terrain, Path(model).relative_to(ROOT)))
        catalog = output / "catalog"
        manifest = copy_catalog_with_world(parent / "catalog", catalog, stage, wrp)
        extend_terrain_model_members(catalog, manifest, files)
        report = pack(catalog, terrain.parent, args.private_key, args.public_key, release / "mod.cpp",
                      output / "release" / "@BerlinFull", args.dayzmake, reuse=reuse)
        require(report["native_model_count"] == review["customModelPaths"] and report["wrp_sha256"] == native_sha
                and {name: checksum for name, checksum in report["archives_sha256"].items() if name != TERRAIN}
                == inherited, "The signed water world must preserve every non-terrain archive")
        retained = ("changedSatelliteMembers", "satelliteOverlayProofSha256", "nativeRenderingAcceptancePending",
                    "nativeRoadProofSha256", "nativeRoadReplaySha256", "compiledRoadModelHashes")
        write_json(output / "package-proof.json", {
            **report, "diagnosticOnly": True, "releaseApproval": False,
            "compilerStageProofSha256": sha(stage / "stage-proof.json"),
            "parentPackageProofSha256": sha(parent / "package-proof.json"),
            "waterWorldProofSha256": review["waterWorldProofSha256"], "waterHandoffSha256": review["waterHandoffSha256"],
            "physicalCheckOutput": physical, "heldCityGmlIds": review["heldCityGmlIds"],
            "surveyedWaterModelsSha256": {name: sha(path) for name, path in files.items()},
            "nativeWaterGameplayAcceptancePending": True, "hausHuthDoorGameplayAcceptancePending": True,
            "cityAreaGameplayAcceptancePending": True, "vehicleRoadGameplayAcceptancePending": True,
            **{name: original[name] for name in retained if name in original},
            **({"native_compiler_recovery": recovery} if recovery else {}),
        })
        require_new(target)
        output.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    prepare = actions.add_parser("stage")
    for name in ("base", "parent", "candidate", "handoff", "output"):
        prepare.add_argument(name, type=Path)
    finish = actions.add_parser("sign")
    for name in ("stage", "parent", "output"):
        finish.add_argument(name, type=Path)
    for name in ("importer", "dayzmake", "private-key", "public-key"):
        finish.add_argument("--" + name, type=Path, required=True)
    finish.add_argument("--confirm-native-finish", type=Path)
    args = parser.parse_args()
    try:
        args.output = args.output.parent.resolve(strict=True) / args.output.name
        if args.action == "stage":
            stage(*(getattr(args, field).resolve(strict=True) for field in ("base", "parent", "candidate", "handoff")),
                  args.output)
        else:
            for name in ("stage", "parent", "importer", "dayzmake", "private_key", "public_key", "confirm_native_finish"):
                value = getattr(args, name)
                if value is not None:
                    setattr(args, name, value.resolve(strict=True))
            sign(args)
    except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Cannot build surveyed Berlin water successor: {error}\n")


if __name__ == "__main__":
    main()
