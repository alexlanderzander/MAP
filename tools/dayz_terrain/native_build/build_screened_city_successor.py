#!/usr/bin/env python3
"""Build a native Berlin successor from screened, signed, append-only city placements."""

import argparse
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory

from assemble_staged_city_world import compiler_inputs, confirm_world_build, copy_tree, verify_compiler
from build_surveyed_water_successor import FORMAT as WATER_FORMAT
from package_catalog import (BuildError, CITY, CITY_MODEL_INDEX_FORMAT, CITY_TILE, MANIFEST, MODEL_LIST,
                             TERRAIN, command, members_file, model_paths, pack, read_json, require_new, write_json)
from package_wannsee_water_world import copy_catalog_with_world
from stage_measured_road_successor import predecessor
from stage_reviewed_city_world import SCREENED_RECEIPT, copy_compiler_base, copy_compiler_tile, require, sha
from stage_wannsee_water_world import REGISTRIES, WORLD, verify_asset


FORMAT = SCREENED_RECEIPT
APPEND = Path("receipts/screened-city-append.json")
SIGNATURES = Path("receipts/screened-city-shards.json")
APPEND_FORMAT = "riffy-berlin-koepenick-screened-city-append-1"
SHARDS_FORMAT = "riffy-berlin-koepenick-five-scoped-signed-city-shards-1"


def shard_inputs(parent, subset, package, inherited, tool, public):
    proof_file = subset / "proof.json"
    index = subset / "shard/city-model-index.json"
    proof, document = read_json(proof_file), read_json(index)
    parent_release = parent / "release/@BerlinFull"
    catalog = read_json(parent / "catalog" / MANIFEST)
    require(proof["format"] == SHARDS_FORMAT and proof["signatureVerifiedWithFixtureKey"] is True
            and proof["releaseApproval"] is False and document["format"] == CITY_MODEL_INDEX_FORMAT
            and proof["parentPackageProofSha256"] == sha(parent / "package-proof.json")
            and proof["preservedParentNonTerrainArchivesSha256"] == inherited
            and sha(index) == proof["cityModelIndexSha256"] not in catalog["city_model_indexes"]
            and sha(public) == proof["publicKeySha256"] == sha(parent_release / "keys" / public.name.lower())
            and catalog["world_models_sha256"] == sha(parent / "catalog" / MODEL_LIST)
            and package["catalog_sha256"] == sha(parent / "catalog" / MANIFEST),
            "The screened city shards must be signed for this exact parent")
    models, packages, reuse = {}, [], {}
    for tile in document["tiles"]:
        name = tile["tile"]
        require(CITY_TILE.fullmatch(name) and tile["models"], f"Invalid screened city tile: {name}")
        archive, prefix = f"berlin_city_{name}.pbo", f"{CITY}/{name}"
        expected = {"archive": archive, "prefix": prefix, "source": f"city/{name}"}
        require(tile["package"] == expected and archive not in inherited and archive not in reuse,
                f"The city shard would replace an existing namespace: {archive}")
        recorded = proof["outputs"][archive]
        pbo = subset / "verified" / archive
        sig = pbo.with_name(f"{archive}.{public.stem.lower()}.bisign")
        table = members_file(pbo.parent, archive)
        require(sha(pbo) == recorded["pboSha256"] and sha(sig) == recorded["signatureSha256"]
                and sha(table) == recorded["memberInventorySha256"], f"Changed signed shard: {archive}")
        command(tool, "verify", public, pbo, sig)
        reuse[archive] = pbo
        packages.append(expected | {"files_sha256": recorded["memberInventorySha256"]})
        for model in tile["models"]:
            path = Path(model["path"])
            require(path.parent.as_posix() == prefix and path.suffix == ".p3d"
                    and path.as_posix() not in models and model["className"] == f"Land_{path.stem}",
                    f"Invalid or repeated screened building model: {path}")
            models[path.as_posix()] = model
    require(models and len(models) == proof["verifiedNativeModelCount"] and reuse.keys() == proof["outputs"].keys(),
            "The verified model and archive inventories must match the screened subset exactly")
    return proof, document["tiles"], models, packages, reuse


def append_inputs(base, parent, candidate, subset, previous, proof, models):
    contract = read_json(candidate / "proof.json")
    old_world = set(model_paths(base / MODEL_LIST))
    rows = contract["appendedBuildings"]
    require(contract["format"] == APPEND_FORMAT and contract["releaseApproval"] is False
            and contract["offlineEditableAppendVerified"] is True and contract["preservedAllOldObjectBytes"] is True
            and not contract["stockObjectRetirementsApproved"] and contract["nativeBuildRun"] is False
            and contract["parentStageProofSha256"] == sha(base / "stage-proof.json")
            and contract["parentPackageProofSha256"] == sha(parent / "package-proof.json")
            and contract["parentEditableWrpSha256"] == previous["editableWrpSha256"]
            and contract["signedSubsetProofSha256"] == sha(subset / "proof.json")
            and contract["reboundProofSha256"] == proof["reboundProofSha256"]
            and contract["oldObjectCount"] == previous["editableObjectCount"]
            and len(rows) == contract["exactAppendedBuildingCount"] == len(models)
            and len({row["wrpId"] for row in rows}) == len(models)
            and {row["name"] for row in rows} == models.keys()
            and all(row["cityGmlId"] == models[row["name"]]["cityGmlId"] for row in rows)
            and contract["worldObjectCount"] == previous["editableObjectCount"] + len(models)
            and contract["nativeReferencesIncludingStock"] == previous["nativeReferencesIncludingStock"] + len(models)
            and contract["customModelCount"] == previous["customModelPaths"] + len(models)
            and models.keys().isdisjoint(old_world) and set(model_paths(candidate / MODEL_LIST)) == old_world | models.keys()
            and sha(candidate / MODEL_LIST) == contract["worldModelsSha256"],
            "The screened buildings must be an exact append on the selected world and use the exact signed models")
    verify_asset(candidate / WORLD.name, contract["editableWrpSha256"], b"1WZD")
    return contract


def stage(args):
    base, parent, candidate, subset, target = args.base, args.parent, args.candidate, args.subset, args.output
    require_new(target)
    require(not any(target.is_relative_to(path) for path in (base, parent, candidate, subset)),
            "Put the compiler stage outside the source trees")
    previous, package, inherited, pins = predecessor(base, parent, additional_formats=(WATER_FORMAT, FORMAT))
    proof, tiles, models, _, _ = shard_inputs(parent, subset, package, inherited, args.dayzmake, args.public_key)
    contract = append_inputs(base, parent, candidate, subset, previous, proof, models)
    with TemporaryDirectory(prefix="screened-city-stage-", dir=target.parent) as temp:
        output = Path(temp) / "build"
        copy_compiler_base(base, output, target)
        for path in REGISTRIES:
            pins[path] = sha(output / path)
        (output / WORLD).unlink()
        copy_tree(candidate / WORLD.name, output / WORLD)
        copy_tree(candidate / MODEL_LIST, output / MODEL_LIST)
        pins[WORLD] = contract["editableWrpSha256"]
        pins[Path(MODEL_LIST)] = contract["worldModelsSha256"]
        for tile in tiles:
            copy_compiler_tile(subset, output, tile, {row["path"]: row["odolSha256"] for row in tile["models"]}, pins)
        for source, relative in ((candidate / "proof.json", APPEND), (subset / "proof.json", SIGNATURES)):
            copy_tree(source, output / relative)
            pins[relative] = sha(output / relative)
        write_json(output / "stage-proof.json", {
            "format": FORMAT, "diagnosticOnly": True, "releaseApproval": False, "worldCompilerStagingRun": True,
            "parentCompilerStageProofSha256": sha(base / "stage-proof.json"),
            "parentPackageProofSha256": sha(parent / "package-proof.json"),
            "parentNativeWrpSha256": package["wrp_sha256"], "parentPackageCatalogSha256": package["catalog_sha256"],
            "screenedAppendSha256": pins[APPEND], "screenedShardsSha256": pins[SIGNATURES],
            "editableWrpSha256": pins[WORLD], "worldModelsSha256": pins[Path(MODEL_LIST)],
            "editableObjectCount": contract["worldObjectCount"], "nativeReferencesIncludingStock": contract["nativeReferencesIncludingStock"],
            "customModelPaths": contract["customModelCount"], "addedScreenedBuildings": len(models),
            "expectedNonTerrainArchivesSha256": inherited | {name: item["pboSha256"] for name, item in proof["outputs"].items()},
            "expectedArchiveCountWithNewTerrain": len(inherited) + len(tiles) + 1,
            "worldConfigMemberSha256": previous["worldConfigMemberSha256"],
            "modelIndexSha256s": sorted([*previous["modelIndexSha256s"], proof["cityModelIndexSha256"]]),
            "heldCityGmlIds": previous["heldCityGmlIds"], "compilerInputCount": len(pins),
        })
        (output / "inputs.sha256").write_text(
            "".join(f"{digest}  {target / path}\n" for path, digest in sorted(pins.items())), encoding="utf-8")
        require_new(target)
        output.rename(target)


def sign(args):
    build, parent, subset, target = args.stage, args.parent, args.subset, args.output
    require_new(target)
    require(not any(target.is_relative_to(path) for path in (build, parent, subset)),
            "Put the signed successor outside the source trees")
    staged, original = read_json(build / "stage-proof.json"), read_json(parent / "package-proof.json")
    inherited = {name: digest for name, digest in original["archives_sha256"].items() if name != TERRAIN}
    proof, _, models, packages, extra = shard_inputs(parent, subset, original, inherited, args.dayzmake, args.public_key)
    append = read_json(build / APPEND)
    pins = compiler_inputs(build)
    expected = inherited | {name: item["pboSha256"] for name, item in proof["outputs"].items()}
    require(staged["format"] == FORMAT and staged["worldCompilerStagingRun"] is True
            and staged["releaseApproval"] is original["releaseApproval"] is False
            and staged["diagnosticOnly"] is original["diagnosticOnly"] is True
            and staged["parentCompilerStageProofSha256"] == original["compilerStageProofSha256"]
            and staged["parentPackageProofSha256"] == sha(parent / "package-proof.json")
            and staged["parentPackageCatalogSha256"] == original["catalog_sha256"]
            and staged["parentNativeWrpSha256"] == original["wrp_sha256"]
            and staged["editableWrpSha256"] == append["editableWrpSha256"] == pins[WORLD] == sha(build / WORLD)
            and staged["worldModelsSha256"] == append["worldModelsSha256"] == pins[Path(MODEL_LIST)] == sha(build / MODEL_LIST)
            and staged["screenedAppendSha256"] == pins[APPEND] == sha(build / APPEND)
            and staged["screenedShardsSha256"] == pins[SIGNATURES] == sha(build / SIGNATURES) == sha(subset / "proof.json")
            and staged["expectedNonTerrainArchivesSha256"] == expected
            and staged["expectedArchiveCountWithNewTerrain"] == len(expected) + 1
            and staged["addedScreenedBuildings"] == len(models)
            and staged["editableObjectCount"] == append["worldObjectCount"]
            and staged["nativeReferencesIncludingStock"] == append["nativeReferencesIncludingStock"]
            and staged["customModelPaths"] == append["customModelCount"] == original["native_model_count"] + len(models),
            "The native world and archive inventory must match the exact sealed compiler stage")
    wrp = build / "output" / WORLD.name
    confirmation = args.confirm_native_finish
    recovery = confirm_world_build(build, confirmation, wrp, build / WORLD, args.importer) if confirmation else None
    digest = recovery["wrp_sha256_by_attempt"][0] if recovery else verify_compiler(build, wrp)
    physical = subprocess.check_output([args.importer, "check-bake", build / WORLD, wrp, "--physical"], text=True).strip()
    require(physical.endswith(f", {staged['editableObjectCount']} object IDs/transforms and "
                              f"{staged['nativeReferencesIncludingStock']} indexed model paths match the source WRP")
            and (recovery is None or recovery["confirmed_alternate_physical_readback"] == physical),
            "The compiled world must match the edit, including all retained and added model transforms")
    release = parent / "release/@BerlinFull"
    reuse = {name: release / "addons" / name for name in inherited} | extra
    with TemporaryDirectory(prefix="screened-city-release-", dir=target.parent) as temp:
        output = Path(temp) / "build"
        terrain = output / "compiled/terrain"
        terrain.parent.mkdir(parents=True)
        copy_tree(parent / "compiled/terrain", terrain)
        verify_asset(terrain / "config.bin", staged["worldConfigMemberSha256"], b"\x00raP")
        verify_asset(terrain / wrp.name, original["wrp_sha256"], b"OPRW")
        (terrain / wrp.name).unlink()
        copy_tree(wrp, terrain / wrp.name)
        verify_asset(terrain / wrp.name, digest, b"OPRW")
        catalog = output / "catalog"
        manifest = copy_catalog_with_world(parent / "catalog", catalog, build, wrp)
        index_sha = proof["cityModelIndexSha256"]
        copy_tree(subset / "shard/city-model-index.json", catalog / f"city-model-index-{index_sha}.json")
        for package in packages:
            name = package["archive"]
            copy_tree(members_file(subset / "verified", name), members_file(catalog, name))
        manifest["packages"].extend(packages)
        manifest["city_model_indexes"] = sorted([*manifest["city_model_indexes"], index_sha])
        require(manifest["city_model_indexes"] == staged["modelIndexSha256s"], "Changed catalog index inventory")
        (catalog / MANIFEST).unlink()
        write_json(catalog / MANIFEST, manifest)
        report = pack(catalog, terrain.parent, args.private_key, args.public_key, release / "mod.cpp",
                      output / "release/@BerlinFull", args.dayzmake, reuse=reuse)
        require(report["wrp_sha256"] == digest and report["native_model_count"] == staged["customModelPaths"]
                and {name: value for name, value in report["archives_sha256"].items() if name != TERRAIN} == expected,
                "The signed world must preserve every parent archive and include every screened native model")
        write_json(output / "package-proof.json", report | {
            "diagnosticOnly": True, "releaseApproval": False, "compilerStageProofSha256": sha(build / "stage-proof.json"),
            "parentPackageProofSha256": staged["parentPackageProofSha256"], "screenedAppendSha256": staged["screenedAppendSha256"],
            "screenedShardsSha256": staged["screenedShardsSha256"], "addedScreenedBuildings": len(models),
            "physicalCheckOutput": physical, "heldCityGmlIds": staged["heldCityGmlIds"],
            "newBuildingGameplayAcceptancePending": True,
            **({"native_compiler_recovery": recovery} if recovery else {}),
            **{name: value for name, value in original.items() if name.endswith("AcceptancePending")},
        })
        require_new(target)
        output.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    for label, inputs, action in (("stage", ("base", "parent", "candidate", "subset"), stage),
                                  ("sign", ("stage", "parent", "subset"), sign)):
        mode = modes.add_parser(label)
        for name in inputs:
            mode.add_argument(name, type=lambda value: Path(value).resolve(strict=True))
        mode.add_argument("output", type=Path)
        for name in ("dayzmake", "public-key"):
            mode.add_argument("--" + name, type=lambda value: Path(value).resolve(strict=True), required=True)
        if label == "sign":
            for name in ("importer", "private-key", "confirm-native-finish"):
                mode.add_argument("--" + name, type=lambda value: Path(value).resolve(strict=True),
                                  required=name != "confirm-native-finish")
        mode.set_defaults(action=action)
    args = parser.parse_args()
    try:
        args.output = args.output.parent.resolve(strict=True) / args.output.name
        args.action(args)
    except (BuildError, KeyError, TypeError, ValueError, OSError, sqlite3.Error, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Cannot {args.mode} screened Berlin world: {error}\n")
    print(args.output)


if __name__ == "__main__":
    main()
