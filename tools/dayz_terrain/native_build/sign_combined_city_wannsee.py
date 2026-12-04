#!/usr/bin/env python3
"""Package the exact compiled city and Wannsee candidate with its unchanged signed parent assets."""

import argparse
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from assemble_staged_city_world import compiler_inputs, confirm_world_build, copy_tree, verify_compiler
from package_catalog import (BuildError, MANIFEST, MODEL_LIST, ROOT, TERRAIN, command, members_file,
                             model_paths, pack, read_json, require_new, write_json)
from package_wannsee_water_world import copy_catalog_with_world, extend_terrain_model_members
from stage_measured_road_successor import new_model_destination
from stage_reviewed_city_world import require, sha
from stage_wannsee_water_world import WORLD, verify_asset


FORMAT = "berlin-combined-city-wannsee-compiler-input-1"
PLAN = Path("receipts/combined-package-plan.json")
PLACEMENT = Path("receipts/combined-placement.json")


def signed_sources(args, stage, plan, parent, pins):
    release = args.parent / "release/@BerlinFull"
    inherited = {name: release / "addons" / name for name in parent["archives_sha256"] if name != TERRAIN}
    require(sha(args.public_key) == sha(release / "keys" / args.public_key.name.lower()),
            "The signer must use the exact predecessor key")
    added, tables = {}, {}
    for package in plan["cityPackages"]:
        name = package["archive"]
        files = plan["cityArchives"][name]
        require(name not in inherited and name not in added, f"Duplicate inherited archive: {name}")
        archive, signature, table = [args.stage / files[key] for key in ("archiveFile", "signatureFile", "membersFile")]
        require(sha(archive) == files["pboSha256"] and sha(signature) == files["signatureSha256"]
                and sha(table) == files["memberInventorySha256"] == package["files_sha256"], f"Changed signed city archive: {name}")
        command(args.dayzmake, "verify", args.public_key, archive, signature)
        added[name] = archive
        tables[name] = table
    expected = {name: parent["archives_sha256"][name] for name in inherited}
    expected.update({name: plan["cityArchives"][name]["pboSha256"] for name in added})
    require(added.keys() == plan["cityArchives"].keys() and expected == stage["expectedNonTerrainArchivesSha256"],
            "Changed combined archive inventory")
    water = {}
    for model, checksum in plan["waterAssets"].items():
        relative = Path("project") / model
        require(model.startswith(f"{ROOT}/models/water/") and pins[relative] == checksum,
                f"Invalid model or changed compiler input: {model}")
        verify_asset(args.stage / relative, checksum, b"ODOL")
        water[model] = args.stage / relative
    return release, inherited | added, tables, expected, water


def package(args):
    require_new(args.output)
    build = args.stage
    stage_file = build / "stage-proof.json"
    parent_file = args.parent / "package-proof.json"
    stage, parent, plan, append = map(read_json, (stage_file, parent_file, build / PLAN, build / PLACEMENT))
    pins = compiler_inputs(build)
    index = Path(plan["cityModelIndexFile"])
    require(stage["format"] == FORMAT and plan["format"] == "berlin-combined-city-wannsee-package-plan-1"
            and stage["diagnosticOnly"] is parent["diagnosticOnly"] is True
            and stage["releaseApproval"] is parent["releaseApproval"] is False
            and stage["parentCompilerStageProofSha256"] == parent["compilerStageProofSha256"]
            and stage["parentPackageProofSha256"] == sha(parent_file)
            and stage["parentPackageCatalogSha256"] == parent["catalog_sha256"] == sha(args.parent / "catalog" / MANIFEST)
            and stage["parentNativeWrpSha256"] == parent["wrp_sha256"]
            and pins[PLAN] == sha(build / PLAN) == stage["packagePlanSha256"]
            and pins[PLACEMENT] == sha(build / PLACEMENT) == stage["combinedPlacementProofSha256"]
            and pins[index] == sha(build / index) == plan["cityModelIndexSha256"] == stage["cityModelIndexSha256"]
            and pins[WORLD] == sha(build / WORLD) == append["editableWrpSha256"] == stage["editableWrpSha256"]
            and pins[Path(MODEL_LIST)] == sha(build / MODEL_LIST) == append["worldModelsSha256"] == stage["worldModelsSha256"]
            and stage["editableObjectCount"] == append["editableWorldPlacements"]
            and stage["addedCityBuildings"] == append["appendedCityBuildings"]
            and stage["addedWannseeObjects"] == len(append["appendedWannseeObjects"]),
            "Use the exact verified combined city and Wannsee compiler input")
    release, reuse, tables, expected, water = signed_sources(args, stage, plan, parent, pins)
    index_record = read_json(build / index)
    city_models = {model["path"] for tile in index_record["tiles"] for model in tile["models"]}
    inherited_paths = set(model_paths(args.parent / "catalog" / MODEL_LIST))
    require(len(city_models) == stage["addedCityBuildings"] and len(water) == stage["addedWannseeObjects"]
            and inherited_paths.isdisjoint(city_models | water.keys())
            and set(model_paths(build / MODEL_LIST)) == inherited_paths | city_models | water.keys(),
            "Combined archive members differ from their exact placed model paths")

    editable, wrp = build / WORLD, build / "output" / WORLD.name
    recovery = (confirm_world_build(build, args.confirm_native_finish, wrp, editable, args.importer)
                if args.confirm_native_finish else None)
    native_sha = recovery["wrp_sha256_by_attempt"][0] if recovery else verify_compiler(build, wrp)
    physical = subprocess.check_output([args.importer, "check-bake", editable, wrp, "--physical"], text=True).strip()
    require(physical.endswith(f", {stage['editableObjectCount']} object IDs/transforms and "
                              f"{stage['nativeReferencesIncludingStock']} indexed model paths match the source WRP")
            and (recovery is None or recovery["confirmed_alternate_physical_readback"] == physical),
            "The compiled world must match the terrain and all inherited and new transforms")

    with TemporaryDirectory(prefix="berlin-combined-signed-world-", dir=args.output.parent) as temp:
        ready = Path(temp, "package")
        terrain = ready / "compiled/terrain"
        terrain.parent.mkdir(parents=True)
        copy_tree(args.parent / "compiled/terrain", terrain)
        verify_asset(terrain / "config.bin", stage["worldConfigMemberSha256"], b"\x00raP")
        verify_asset(terrain / wrp.name, parent["wrp_sha256"], b"OPRW")
        (terrain / wrp.name).unlink()
        copy_tree(wrp, terrain / wrp.name)
        for model, file in water.items():
            copy_tree(file, new_model_destination(terrain, Path(model).relative_to(ROOT)))
        catalog = ready / "catalog"
        manifest = copy_catalog_with_world(args.parent / "catalog", catalog, build, wrp)
        copy_tree(build / index, catalog / f"city-model-index-{stage['cityModelIndexSha256']}.json")
        for archive, member_list in tables.items():
            copy_tree(member_list, members_file(catalog, archive))
        manifest["packages"].extend(plan["cityPackages"])
        manifest["city_model_indexes"] = sorted([*manifest["city_model_indexes"], stage["cityModelIndexSha256"]])
        require(manifest["city_model_indexes"] == stage["modelIndexSha256s"], "Unexpected signed model indexes")
        extend_terrain_model_members(catalog, manifest, water)
        result = pack(catalog, terrain.parent, args.private_key, args.public_key, release / "mod.cpp",
                      ready / "release/@BerlinFull", args.dayzmake, reuse=reuse)
        require(result["wrp_sha256"] == native_sha and result["native_model_count"] == stage["customModelPaths"]
                and {name: checksum for name, checksum in result["archives_sha256"].items() if name != TERRAIN} == expected,
                "The combined package must contain the reviewed WRP and preserve all sealed assets")
        write_json(ready / "package-proof.json", result | {
            "diagnosticOnly": True, "releaseApproval": False, "compilerStageProofSha256": sha(stage_file),
            "parentPackageProofSha256": stage["parentPackageProofSha256"],
            "combinedPlacementProofSha256": stage["combinedPlacementProofSha256"], "physicalCheckOutput": physical,
            "editableWrpSha256": stage["editableWrpSha256"],
            "waterWorldProofSha256": stage["waterPlacementProofSha256"], "surveyedWaterModelsSha256": plan["waterAssets"],
            "addedCityBuildings": len(city_models), "addedWannseeWaterObjects": len(water),
            "nativeCityAndWaterGameplayAcceptancePending": True,
            **({"native_compiler_recovery": recovery} if recovery else {}),
        })
        require_new(args.output)
        ready.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("stage", "parent", "importer", "dayzmake", "public-key", "private-key", "output", "confirm-native-finish"):
        parser.add_argument("--" + key, type=lambda value: Path(value).resolve(), required=key != "confirm-native-finish")
    try:
        package(parser.parse_args())
    except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f"Berlin combined city and Wannsee package: {error}")


if __name__ == "__main__":
    main()
