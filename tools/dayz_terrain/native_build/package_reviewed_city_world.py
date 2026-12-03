#!/usr/bin/env python3
"""Verify and sign the local Berlin world with the reviewed city subset placed."""

import argparse
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory

from assemble_staged_city_world import compiler_inputs, confirm_world_build, copy_tree, verify_compiler
from package_catalog import (
    BuildError, MANIFEST, MODEL_LIST, TERRAIN, members_file, pack, read_json, require_new, write_json,
)
from package_wannsee_water_world import copy_catalog_with_world
from stage_city_entrance_successor import CONTRACT as SUCCESSOR_CONTRACT
from stage_reviewed_city_world import CONTRACT, RECEIPT, require, sha
from stage_wannsee_water_world import WORLD, verify_asset


def reviewed_catalog(parent, catalog, stage, wrp, subset, proof):
    index = subset / "shard" / "city-model-index.json"
    index_hash = sha(index)
    tile, = read_json(index)["tiles"]
    package = tile["package"]
    archive = package["archive"]
    member_file = members_file(subset / "verified", archive)
    manifest = copy_catalog_with_world(parent / "catalog", catalog, stage, wrp)
    require(index_hash == proof["cityModelIndexSha256"] and index_hash not in manifest["city_model_indexes"]
            and all(record["archive"] != archive for record in manifest["packages"])
            and sha(member_file) == proof["memberInventorySha256"],
            "The reviewed subset must add one signed tile with the exact catalog membership")
    copy_tree(member_file, members_file(catalog, archive))
    copy_tree(index, catalog / f"city-model-index-{index_hash}.json")
    manifest["packages"].append({**package, "files_sha256": proof["memberInventorySha256"]})
    manifest["city_model_indexes"] = sorted([*manifest["city_model_indexes"], index_hash])
    (catalog / MANIFEST).unlink()
    write_json(catalog / MANIFEST, manifest)
    return manifest


def verify_parent(stage, staged, parent, parent_proof):
    parents_stage = staged.get("parentCompilerStageProofSha256")
    if parents_stage is None:
        require(staged["reviewContractSha256"] == sha(stage / "receipts" / CONTRACT)
                and staged["sourceSignedWannseeHausHuthPackageProofSha256"] == sha(parent / "package-proof.json"),
                "The signed Wannsee and Haus Huth parent changed")
        return
    path = stage / "receipts" / SUCCESSOR_CONTRACT
    contract = read_json(path)
    require(staged["reviewContractSha256"] == sha(path)
            and contract["format"] == "berlin-city-entrance-successor-contract-1"
            and contract["parentCompilerStageProofSha256"] == parents_stage == parent_proof["compilerStageProofSha256"]
            and all(contract[key] == staged[key] for key in (
                "editableWrpSha256", "worldModelsSha256", "exactFilteredSignedCityProofSha256",
            )), "The signed parent must be built from the exact predecessor compiler input")


def assemble(args):
    stage, parent, subset = args.stage, args.parent, args.signed_city_subset
    require_new(args.output)
    staged = read_json(stage / "stage-proof.json")
    parent_proof = read_json(parent / "package-proof.json")
    signed = read_json(subset / "proof.json")
    inherited = dict(parent_proof["archives_sha256"])
    inherited.pop(TERRAIN)
    expected = {**inherited, **signed["archivesSha256"]}
    editable = stage / WORLD
    wrp = stage / "output" / "berlinfull.wrp"
    pinned = compiler_inputs(stage)
    require(staged["format"] == RECEIPT and staged["worldCompilerStagingRun"] is True
            and staged["releaseApproval"] is False and staged["diagnosticOnly"] is True
            and parent_proof["releaseApproval"] is False
            and staged["exactFilteredSignedCityProofSha256"] == sha(subset / "proof.json")
            and parent_proof["catalog_sha256"] == sha(parent / "catalog" / MANIFEST)
            and staged["editableWrpSha256"] == pinned[WORLD] == sha(editable)
            and staged["worldModelsSha256"] == pinned[Path(MODEL_LIST)] == sha(stage / MODEL_LIST)
            and staged["expectedNonTerrainArchivesSha256"] == expected
            and staged["expectedArchiveCountWithNewTerrain"] == len(expected) + 1,
            "The staged WRP, signed city subset and package parent must agree")
    verify_parent(stage, staged, parent, parent_proof)

    physical = subprocess.check_output(
        [args.importer, "check-bake", editable, wrp, "--physical"], text=True,
    ).strip()
    require(physical.endswith(
        f", {staged['editableObjectCount']} object IDs/transforms and "
        f"{staged['nativeReferencesIncludingStock']} indexed model paths match the source WRP"
    ), "The native world readback does not contain all reviewed placements and model paths")
    recovery = None
    if args.confirm_native_finish is None:
        native_sha = verify_compiler(stage, wrp)
    else:
        recovery = confirm_world_build(stage, args.confirm_native_finish, wrp, editable, args.importer)
        require(recovery["confirmed_alternate_physical_readback"] == physical,
                "The two completed compilers disagree on the reviewed world")
        native_sha = recovery["wrp_sha256_by_attempt"][0]

    release = parent / "release" / "@BerlinFull"
    reuse = {name: release / "addons" / name for name in inherited}
    for name in signed["archivesSha256"]:
        reuse[name] = subset / "verified" / name
    require(sha(args.public_key) == signed["publicKeySha256"]
            == sha(release / "keys" / args.public_key.name.lower()),
            "The city subset must use the parent test signing key")
    with TemporaryDirectory(prefix="reviewed-city-release-", dir=args.output.parent) as temp:
        output = Path(temp) / "build"
        terrain = output / "compiled" / "terrain"
        terrain.parent.mkdir(parents=True)
        copy_tree(parent / "compiled" / "terrain", terrain)
        verify_asset(terrain / "config.bin", staged["worldConfigMemberSha256"], b"\x00raP")
        verify_asset(terrain / wrp.name, parent_proof["wrp_sha256"], b"OPRW")
        (terrain / wrp.name).unlink()
        copy_tree(wrp, terrain / wrp.name)
        catalog = output / "catalog"
        manifest = reviewed_catalog(parent, catalog, stage, wrp, subset, signed)
        require(manifest["city_model_indexes"] == sorted(staged["modelIndexSha256s"]),
                "The new catalog must contain exactly the reviewed city indexes")
        report = pack(catalog, terrain.parent, args.private_key, args.public_key,
                      release / "mod.cpp", output / "release" / "@BerlinFull", args.dayzmake, reuse=reuse)
        actual = dict(report["archives_sha256"])
        actual.pop(TERRAIN)
        require(actual == expected and report["wrp_sha256"] == native_sha
                and report["native_model_count"] == staged["customModelPaths"],
                "The signed package must preserve each parent archive and the complete reviewed model set")
        write_json(output / "package-proof.json", {
            **report, "diagnosticOnly": True, "releaseApproval": False,
            "compilerStageProofSha256": sha(stage / "stage-proof.json"),
            "parentPackageProofSha256": sha(parent / "package-proof.json"),
            "signedCitySubsetProofSha256": sha(subset / "proof.json"),
            "physicalCheckOutput": physical, "heldCityGmlIds": staged["heldCityGmlIds"],
            "nativeWaterGameplayAcceptancePending": True,
            "hausHuthDoorGameplayAcceptancePending": True, "cityAreaGameplayAcceptancePending": True,
            **({"native_compiler_recovery": recovery} if recovery else {}),
        })
        require_new(args.output)
        output.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("stage", "parent", "signed_city_subset", "output"):
        parser.add_argument(name, type=Path)
    for name in ("importer", "dayzmake", "private-key", "public-key"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--confirm-native-finish", type=Path, metavar="SECOND_BUILD")
    args = parser.parse_args()
    try:
        for field in ("stage", "parent", "signed_city_subset", "importer", "dayzmake", "private_key", "public_key",
                      "confirm_native_finish"):
            path = getattr(args, field)
            if path is not None:
                setattr(args, field, path.resolve(strict=True))
        args.output = args.output.parent.resolve(strict=True) / args.output.name
        assemble(args)
    except (BuildError, KeyError, TypeError, ValueError, OSError, sqlite3.Error, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Cannot package reviewed Berlin world: {error}\n")
    print(args.output / "package-proof.json")


if __name__ == "__main__":
    main()
