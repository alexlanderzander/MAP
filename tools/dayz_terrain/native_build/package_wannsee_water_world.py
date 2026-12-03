#!/usr/bin/env python3
"""Assemble the checked Wannsee world as a local, signed diagnostic release."""

import argparse
import csv
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory

from assemble_staged_city_world import copy_tree, verify_compiler
from pack_wannsee_water_fixture import ARCHIVE, PACKAGE, PATCH, require, sha
from package_catalog import (
    BuildError, MANIFEST, MODEL_LIST, ROOT, TERRAIN, checked_file, command, members_file,
    pack, read_json, require_new, write_json,
)


def update_catalog(base, catalog, fixture, stage, wrp, config):
    copy_tree(base, catalog)
    manifest_path = catalog / MANIFEST
    manifest = read_json(manifest_path)
    terrain = next(package for package in manifest["packages"] if package["archive"] == TERRAIN)
    require(terrain["prefix"] == ROOT and terrain["source"] == "terrain",
            "The original catalog does not identify the expected Berlin world")
    require(all(package["archive"] != ARCHIVE for package in manifest["packages"]),
            "The signed water archive already exists in the source catalog")
    model_list = catalog / MODEL_LIST
    require(sha(model_list) == manifest["world_models_sha256"], "Original model reference list changed")
    model_list.unlink()
    copy_tree(stage / MODEL_LIST, model_list)
    manifest["world_models_sha256"] = sha(model_list)
    table = members_file(catalog, TERRAIN)
    require(sha(table) == terrain["files_sha256"], "Original terrain member catalog changed")
    inputs = {"berlinfull.wrp": wrp, "config.bin": config}
    with checked_file(table).open(encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream, delimiter="\t"))
    require({row[0] for row in rows if row[0] in inputs} == inputs.keys(),
            "The original catalog must include the exact world and world config")
    with table.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        for row in rows:
            asset = inputs.get(row[0])
            writer.writerow((row[0], sha(asset), asset.stat().st_size) if asset else row)
    water_table = members_file(catalog, ARCHIVE)
    copy_tree(members_file(fixture, ARCHIVE), water_table)
    terrain["files_sha256"] = sha(table)
    manifest["packages"].append({**PACKAGE, "files_sha256": sha(water_table)})
    manifest_path.unlink()
    write_json(manifest_path, manifest)


def update_config(tool, config, temporary):
    source = temporary / "original.cpp"
    command(tool, "derapify", checked_file(config), source)
    original = source.read_text(encoding="utf-8")
    old = 'requiredAddons[] = {"DZ_Data", "DZ_Water"};'
    require("class Riffy_BerlinFull" in original and original.count(old) == 1,
            "The terrain addon's original dependency list changed")
    revised = original.replace(old, 'requiredAddons[] = {"DZ_Data", "DZ_Water", "' + PATCH + '"};')
    draft = temporary / "config.cpp"
    draft.write_text(revised, encoding="utf-8")
    config.unlink()
    command(tool, "rapify", draft, config)
    readback = temporary / "readback.cpp"
    command(tool, "derapify", config, readback)
    require(readback.read_text(encoding="utf-8") == revised,
            "The revised terrain config did not round-trip with the single dependency addition")


def assemble(args):
    require_new(args.output)
    stage, fixture, base = args.stage, args.signed_water, args.baseline
    wrp = stage / "output" / "berlinfull.wrp"
    editable = stage / "project" / ROOT / wrp.name
    audit = read_json(args.world_audit)
    fixture_proof = read_json(fixture / "proof.json")
    proof = read_json(base / "package-proof.json")
    archives = dict(proof["archives_sha256"])
    archives.pop(TERRAIN)
    base_release = base / "release" / "@BerlinFull"
    water = fixture / ARCHIVE
    require(audit["format"] == "berlin-wannsee-native-water-world-audit-1"
            and audit["candidateEditableWrpSha256"] == sha(editable)
            and audit["nativeWrpSha256"] == verify_compiler(stage, wrp)
            and audit["signedWaterProofSha256"] == sha(fixture / "proof.json")
            and audit["signedWaterArchiveSha256"] == fixture_proof["archiveSha256"] == sha(water)
            and audit["nativeWaterGameplayAcceptancePending"] is True,
            "Expected the exact independently checked native world and signed water tile")
    require(read_json(fixture / "package.json") == PACKAGE
            and fixture_proof["packageDescriptorSha256"] == sha(fixture / "package.json")
            and fixture_proof["signatureVerifiedWithFixtureKey"] is True
            and fixture_proof["verifiedNativeWaterModels"] == audit["customPlacementsVerified"]
            and fixture_proof["publicKeySha256"] == sha(args.public_key)
            and sha(args.public_key) == sha(base_release / "keys" / args.public_key.name.lower())
            and proof["catalog_sha256"] == sha(base / "catalog" / MANIFEST),
            "The water fixture and baseline must use the exact catalog and signing key")
    reuse = {name: base_release / "addons" / name for name in archives}
    reuse[ARCHIVE] = water
    archives[ARCHIVE] = fixture_proof["archiveSha256"]

    with TemporaryDirectory(prefix="wannsee-release-", dir=args.output.parent) as temp:
        output = Path(temp) / "build"
        terrain = output / "compiled" / "terrain"
        terrain.parent.mkdir(parents=True)
        copy_tree(base / "compiled" / "terrain", terrain)
        destination = terrain / wrp.name
        require(sha(destination) == proof["wrp_sha256"], "The baseline's native WRP changed")
        destination.unlink()
        copy_tree(wrp, destination)
        config = terrain / "config.bin"
        update_config(args.dayzmake, config, Path(temp))
        catalog = output / "catalog"
        update_catalog(base / "catalog", catalog, fixture, stage, wrp, config)
        result = pack(catalog, terrain.parent, args.private_key, args.public_key,
                      base_release / "mod.cpp", output / "release" / "@BerlinFull", args.dayzmake, reuse=reuse)
        expected = {**archives, TERRAIN: result["archives_sha256"][TERRAIN]}
        require(result["wrp_sha256"] == audit["nativeWrpSha256"]
                and result["native_model_count"] == proof["native_model_count"] + audit["customPlacementsVerified"]
                and result["archives_sha256"] == expected,
                "The local release did not preserve the inherited archives or the verified native water")
        write_json(output / "package-proof.json", {
            **result, "diagnosticOnly": True, "releaseApproval": False,
            "nativeWaterGameplayAcceptancePending": True,
            "nativeWorldAuditSha256": sha(args.world_audit),
        })
        require_new(args.output)
        output.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("stage", "baseline", "world_audit", "signed_water", "output"):
        parser.add_argument(name, type=Path)
    for flag in ("dayzmake", "private-key", "public-key"):
        parser.add_argument("--" + flag, type=Path, required=True)
    args = parser.parse_args()
    try:
        args.output = args.output.parent.resolve(strict=True) / args.output.name
        assemble(args)
    except (BuildError, KeyError, TypeError, ValueError, OSError, sqlite3.Error, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Cannot assemble local Wannsee world: {error}\n")
    print(args.output / "package-proof.json")


if __name__ == "__main__":
    main()
