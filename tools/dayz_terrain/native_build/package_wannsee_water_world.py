#!/usr/bin/env python3
"""Assemble the checked Wannsee world as a local, signed diagnostic release."""

import argparse
import csv
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory

from assemble_staged_city_world import confirm_world_build, copy_tree, verify_compiler
from pack_wannsee_water_fixture import ARCHIVE, PACKAGE, PATCH, require, sha
from package_catalog import (
    BuildError, MANIFEST, MODEL_LIST, ROOT, TERRAIN, checked_file, command, members_file,
    pack, read_json, require_new, write_json,
)


HUTH_TILE = "lod2_389_5818"
HUTH_ARCHIVE = f"berlin_city_{HUTH_TILE}.pbo"
HUTH_CHANGES = {"berlin_debe01yyk0002lw7.p3d", "config.bin"}


def catalog_members(folder, archive):
    with checked_file(members_file(folder, archive)).open(encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream, delimiter="\t"))
    members = {name: (digest, size) for name, digest, size in rows}
    require(len(members) == len(rows), f"Repeated catalog member for {archive}")
    return members


def city_model_identities(tile):
    return {(model["path"], model["cityGmlId"], model["className"]) for model in tile["models"]}


def checked_haus_huth(fixture, base, proof, public_key):
    receipt = read_json(fixture / "proof.json")
    signature = fixture / f"{HUTH_ARCHIVE}.{public_key.stem.lower()}.bisign"
    require(receipt["format"] == "berlin-havel26-haus-huth-door-tile-1"
            and receipt["archive"] == HUTH_ARCHIVE and receipt["tile"] == HUTH_TILE
            and receipt["diagnosticOnly"] is True and receipt["releaseApproval"] is False
            and receipt["signatureVerifiedWithFixtureKey"] is True
            and receipt["basePackageProofSha256"] == sha(base / "package-proof.json")
            and receipt["baseArchiveSha256"] == proof["archives_sha256"][HUTH_ARCHIVE]
            and receipt["unchangedBakedWrpSha256"] == proof["wrp_sha256"]
            and receipt["modelBoundsAndCentre"][2] == [0, 0, 0]
            and receipt["replacementArchiveSha256"] == sha(fixture / HUTH_ARCHIVE)
            and receipt["publicKeySha256"] == sha(public_key) == sha(fixture / public_key.name.lower())
            and receipt["signatureSha256"] == sha(signature),
            "The Haus Huth fixture must match the exact baseline world, tile and signing key")
    catalog = base / "catalog"
    manifest = read_json(catalog / MANIFEST)
    old_index_sha = receipt["baseCityModelIndexSha256"]
    new_index_sha = receipt["cityModelIndexSha256"]
    require(manifest["city_model_indexes"].count(old_index_sha) == 1
            and new_index_sha not in manifest["city_model_indexes"], "Wrong Haus Huth city index ancestry")
    old_index = catalog / f"city-model-index-{old_index_sha}.json"
    new_index = fixture / "city-model-index.json"
    require(sha(old_index) == old_index_sha and sha(new_index) == new_index_sha,
            "Changed Haus Huth city index")
    source, replacement = [read_json(path)["tiles"] for path in (old_index, new_index)]
    require(len(source) == len(replacement) == 1 and source[0]["tile"] == replacement[0]["tile"] == HUTH_TILE,
            "The Haus Huth replacement must describe only its original city tile")
    require(city_model_identities(source[0]) == city_model_identities(replacement[0]),
            "Haus Huth changed a world model identity")
    old_members = catalog_members(catalog, HUTH_ARCHIVE)
    new_members = catalog_members(fixture, HUTH_ARCHIVE)
    changed = {name for name in old_members.keys() & new_members.keys() if old_members[name] != new_members[name]}
    require(sha(members_file(fixture, HUTH_ARCHIVE)) == receipt["memberInventorySha256"]
            and old_members.keys() == new_members.keys()
            and len(new_members) == receipt["verifiedMemberCount"]
            and changed == receipt["changedMembers"].keys() == HUTH_CHANGES
            and len(new_members) - len(changed) == receipt["retainedMemberCount"]
            and all(receipt["changedMembers"][member] == {
                "before": old_members[member][0], "after": new_members[member][0],
            } for member in changed), "The Haus Huth archive must replace only the door model and its config")
    return receipt


def copy_catalog_with_world(base, catalog, stage, wrp, *, config=None):
    copy_tree(base, catalog)
    manifest_path = catalog / MANIFEST
    manifest = read_json(manifest_path)
    terrain = next(package for package in manifest["packages"] if package["archive"] == TERRAIN)
    require(terrain["prefix"] == ROOT and terrain["source"] == "terrain",
            "The original catalog does not identify the expected Berlin world")
    model_list = catalog / MODEL_LIST
    require(sha(model_list) == manifest["world_models_sha256"], "Original model reference list changed")
    model_list.unlink()
    copy_tree(stage / MODEL_LIST, model_list)
    manifest["world_models_sha256"] = sha(model_list)
    table = members_file(catalog, TERRAIN)
    require(sha(table) == terrain["files_sha256"], "Original terrain member catalog changed")
    inputs = {"berlinfull.wrp": wrp}
    if config is not None:
        inputs["config.bin"] = config
    with checked_file(table).open(encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream, delimiter="\t"))
    require({row[0] for row in rows if row[0] in inputs} == inputs.keys(),
            "The original catalog must include every changed terrain member")
    with table.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        for row in rows:
            asset = inputs.get(row[0])
            writer.writerow((row[0], sha(asset), asset.stat().st_size) if asset else row)
    terrain["files_sha256"] = sha(table)
    return manifest


def extend_terrain_model_members(catalog, manifest, models):
    table = members_file(catalog, TERRAIN)
    with checked_file(table).open(encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream, delimiter="\t"))
    existing = {row[0] for row in rows}
    additions = {Path(name).relative_to(ROOT).as_posix(): asset for name, asset in models.items()}
    require(len(existing) == len(rows) and len(additions) == len(models) > 0
            and additions.keys().isdisjoint(existing), "Terrain catalog requires unique, newly added models")
    rows.extend((name, sha(asset), asset.stat().st_size) for name, asset in additions.items())
    with table.open("w", encoding="utf-8", newline="") as stream:
        csv.writer(stream, delimiter="\t", lineterminator="\n").writerows(sorted(rows, key=lambda row: row[0]))
    terrain = next(package for package in manifest["packages"] if package["archive"] == TERRAIN)
    terrain["files_sha256"] = sha(table)
    (catalog / MANIFEST).unlink()
    write_json(catalog / MANIFEST, manifest)


def update_catalog(base, catalog, fixture, stage, wrp, config, *, huth=None):
    manifest = copy_catalog_with_world(base, catalog, stage, wrp, config=config)
    require(all(package["archive"] != ARCHIVE for package in manifest["packages"]),
            "The signed water archive already exists in the source catalog")
    water_table = members_file(catalog, ARCHIVE)
    copy_tree(members_file(fixture, ARCHIVE), water_table)
    manifest["packages"].append({**PACKAGE, "files_sha256": sha(water_table)})
    if huth is not None:
        folder, receipt = huth
        city = next(package for package in manifest["packages"] if package["archive"] == HUTH_ARCHIVE)
        city_table = members_file(catalog, HUTH_ARCHIVE)
        city_table.unlink()
        copy_tree(members_file(folder, HUTH_ARCHIVE), city_table)
        city["files_sha256"] = receipt["memberInventorySha256"]
        old = receipt["baseCityModelIndexSha256"]
        new = receipt["cityModelIndexSha256"]
        (catalog / f"city-model-index-{old}.json").unlink()
        copy_tree(folder / "city-model-index.json", catalog / f"city-model-index-{new}.json")
        manifest["city_model_indexes"] = sorted(set(manifest["city_model_indexes"]) - {old} | {new})
    (catalog / MANIFEST).unlink()
    write_json(catalog / MANIFEST, manifest)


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
            and audit["nativeWrpSha256"] == sha(wrp)
            and audit["signedWaterProofSha256"] == sha(fixture / "proof.json")
            and audit["signedWaterArchiveSha256"] == fixture_proof["archiveSha256"] == sha(water)
            and audit["nativeWaterGameplayAcceptancePending"] is True,
            "Expected the exact independently checked native world and signed water tile")
    expected_water_package = {**PACKAGE, "files_sha256": sha(members_file(fixture, ARCHIVE))}
    require(read_json(fixture / "package.json") == expected_water_package
            and fixture_proof["packageDescriptorSha256"] == sha(fixture / "package.json")
            and fixture_proof["signatureVerifiedWithFixtureKey"] is True
            and fixture_proof["verifiedNativeWaterModels"] == audit["customPlacementsVerified"]
            and fixture_proof["publicKeySha256"] == sha(args.public_key)
            and sha(args.public_key) == sha(base_release / "keys" / args.public_key.name.lower())
            and proof["catalog_sha256"] == sha(base / "catalog" / MANIFEST),
            "The water fixture and baseline must use the exact catalog and signing key")
    recovery = None
    if args.confirm_native_finish is None:
        verify_compiler(stage, wrp)
    else:
        recovery = confirm_world_build(
            stage, args.confirm_native_finish.resolve(strict=True), wrp, editable, args.importer,
        )
        require(recovery["wrp_sha256_by_attempt"][0] == audit["nativeWrpSha256"]
                and recovery["confirmed_alternate_physical_readback"] == audit["physicalCheckOutput"],
                "The two completed compilers disagree on the audited world")
    reuse = {name: base_release / "addons" / name for name in archives}
    reuse[ARCHIVE] = water
    archives[ARCHIVE] = fixture_proof["archiveSha256"]
    huth = None
    if args.signed_haus_huth is not None:
        baseline_world = read_json(stage / "dependency-artifacts" / "verified-world.json")
        require(audit["baseEditableWrpSha256"] == baseline_world["editableWrpSha256"],
                "Haus Huth requires the original source world's preserved object records")
        folder = args.signed_haus_huth.resolve(strict=True)
        huth = folder, checked_haus_huth(folder, base, proof, args.public_key)
        reuse[HUTH_ARCHIVE] = folder / HUTH_ARCHIVE
        archives[HUTH_ARCHIVE] = huth[1]["replacementArchiveSha256"]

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
        update_catalog(base / "catalog", catalog, fixture, stage, wrp, config, huth=huth)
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
            **({"native_compiler_recovery": recovery} if recovery else {}),
            **({"hausHuthDoorTileProofSha256": sha(huth[0] / "proof.json"),
                "hausHuthDoorGameplayAcceptancePending": True} if huth else {}),
        })
        require_new(args.output)
        output.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("stage", "baseline", "world_audit", "signed_water", "output"):
        parser.add_argument(name, type=Path)
    for flag in ("dayzmake", "private-key", "public-key"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--confirm-native-finish", type=Path, metavar="SECOND_BUILD",
                        help="independently compiled same-input world after Proton exit 247")
    parser.add_argument("--importer", type=Path, help="physical verifier for --confirm-native-finish")
    parser.add_argument("--signed-haus-huth", type=Path, metavar="FIXTURE",
                        help="include the validated Haus Huth door tile in the local test release")
    args = parser.parse_args()
    if args.confirm_native_finish is not None and args.importer is None:
        parser.error("--confirm-native-finish requires --importer")
    try:
        args.stage = args.stage.resolve(strict=True)
        args.output = args.output.parent.resolve(strict=True) / args.output.name
        assemble(args)
    except (BuildError, KeyError, TypeError, ValueError, OSError, sqlite3.Error, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Cannot assemble local Wannsee world: {error}\n")
    print(args.output / "package-proof.json")


if __name__ == "__main__":
    main()
