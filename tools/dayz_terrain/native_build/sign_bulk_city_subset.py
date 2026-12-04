#!/usr/bin/env python3
"""Sign a verified editable building append, preserving inherited members when a shard merges."""

import argparse
from collections import defaultdict
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from city_shards import ODOL, check_magic, config
from package_catalog import (BuildError, CITY, CITY_MODEL_INDEX_FORMAT, MODEL_LIST, checked_signing_keys, command,
                             inventory, members_file, model_paths, require_new, verify_archive, write_json)
from prepare_district_city_expansion import read, require, sha
from sign_reviewed_city_subset import members


def index_inputs(args):
    proof_file = args.candidate / "proof.json"
    proof = read(proof_file)
    expected = defaultdict(dict)
    for row in proof["readback"]["appendedBuildings"]:
        path = row["name"]
        name = Path(path).stem
        expected[Path(path).parent.name][name] = row
    require(proof["format"] == "berlin-bulk-screened-city-append-1"
            and proof["readback"]["inheritedTerrainAndObjectsByteIdentical"] is True
            and sum(map(len, expected.values())) == proof["safelyAppended"] > 0
            and sha(args.candidate / "berlinfull.wrp") == proof["editableWrpSha256"]
            and sha(args.candidate / MODEL_LIST) == proof["modelListSha256"], "Use an exact read-back editable append")
    mapping = {tile.lower(): args.shards / batch["compilerInput"] for batch in read(args.plan)["batches"]
               for tile in batch["tiles"]}
    return expected, mapping, proof_file


def inherited_tiles(args, parent, append):
    if args.parent_stage is None:
        return {}, {}
    stage_file = args.parent_stage / "stage-proof.json"
    catalog_dir = args.parent / "catalog"
    catalog_path = catalog_dir / "catalog.json"
    stage, catalog = read(stage_file), read(catalog_path)
    require(parent["compilerStageProofSha256"] == append["parentStageProofSha256"] == sha(stage_file)
            and stage["editableWrpSha256"] == parent["editableWrpSha256"] == append["parentEditableWrpSha256"]
            and sha(catalog_path) == parent["catalog_sha256"] and catalog["city_model_indexes"] == stage["modelIndexSha256s"],
            "Shard merges must use the exact signed editable parent and package catalog")
    tiles = {}
    for digest in catalog["city_model_indexes"]:
        index = catalog_dir / f"city-model-index-{digest}.json"
        require(sha(index) == digest, f"Changed inherited city index: {index}")
        for tile in read(index)["tiles"]:
            name = tile["package"]["archive"]
            require(name not in tiles, f"Repeated inherited archive: {name}")
            tiles[name] = tile
    return tiles, {row["archive"]: row for row in catalog["packages"]}


def checked_inherited_assets(args, parent, tile, package, catalog):
    archive_name, prefix = package["archive"], package["prefix"]
    archive = args.parent / "release/@BerlinFull/addons" / archive_name
    signature = archive.with_name(f"{archive_name}.{args.public_key.stem.lower()}.bisign")
    require(sha(archive) == parent["archives_sha256"][archive_name] and tile["package"] == package,
            f"Changed inherited archive or namespace: {archive_name}")
    command(args.dayzmake, "verify", args.public_key, archive, signature)
    old_models = {Path(row["path"]).stem: row for row in tile["models"]}
    existing_members = members_file(args.parent / "catalog", archive_name)
    require(sha(existing_members) == catalog["files_sha256"]
            and sha(args.parent_stage / "project" / prefix / "config.bin") == tile["configSha256"]
            and sha256(config(tile["tile"], prefix, old_models).encode()).hexdigest() == tile["configSourceSha256"],
            f"Inherited city member inventory or class template changed: {archive_name}")
    with existing_members.open(newline="", encoding="utf-8") as source:
        pins = {name: digest for name, digest, _ in csv.reader(source, delimiter="\t")}
    require(pins == ({f"{name}.p3d": row["odolSha256"] for name, row in old_models.items()}
                     | {"config.bin": tile["configSha256"]}), f"Inherited archive membership changed: {archive_name}")
    return old_models


def sign(args):
    require_new(args.output)
    expected, mapping, append_proof = index_inputs(args)
    checked_signing_keys(args.private_key, args.public_key)
    parent = read(args.parent / "package-proof.json")
    parent_key = args.parent / "release/@BerlinFull/keys" / args.public_key.name.lower()
    require(sha(parent_key) == sha(args.public_key), "Use the exact signed map predecessor key")
    inherited, parent_catalog = inherited_tiles(args, parent, read(append_proof))
    replacements = {}
    with TemporaryDirectory(prefix="berlin-signed-city-append-", dir=args.output.parent) as temp:
        work = Path(temp)
        ready = work / "ready"
        archives, compiled, physics = ready / "verified", ready / "shard/compiled", ready / "physics"
        for folder in (archives, compiled, physics):
            folder.mkdir(parents=True)
        tiles, outputs = [], {}
        canonical_paths = set(model_paths(args.candidate / MODEL_LIST))
        for tile, names in sorted(expected.items()):
            source_batch = mapping[tile]
            source_proof = read(source_batch / "proof.json")
            index = source_batch / "shard/city-model-index.json"
            require(source_proof["signatureVerifiedWithFixtureKey"] is True and sha(index) == source_proof["cityModelIndexSha256"],
                    f"Changed native source receipt for {tile}")
            original, = (row for row in read(index)["tiles"] if row["tile"] == tile)
            package = original["package"]
            prefix, archive_name = package["prefix"], package["archive"]
            require(prefix == f"{CITY}/{tile}", f"Unexpected archive namespace: {archive_name}")
            models = {Path(row["path"]).stem: row for row in original["models"] if Path(row["path"]).stem in names}
            require(models.keys() == names.keys(), f"Missing verified native models for {tile}")
            old_models = {}
            exports = list(original["exports"])
            if archive_name in parent["archives_sha256"]:
                require(archive_name in inherited, f"Inherited package {archive_name} needs its signed compiler stage")
                existing = inherited[archive_name]
                old_models = checked_inherited_assets(args, parent, existing, package, parent_catalog[archive_name])
                exports = existing["exports"] + [entry for entry in exports if entry not in existing["exports"]]
                replacements[archive_name] = {"oldArchiveSha256": parent["archives_sha256"][archive_name],
                                              "preservedModelMembers": len(old_models), "addedModelMembers": len(models)}
            require(old_models.keys().isdisjoint(models), f"Repeated inherited city model in {archive_name}")
            packaged_models = dict(sorted((old_models | models).items())) if old_models else models
            require(len({row["className"].casefold() for row in packaged_models.values()})
                    == len({row["cityGmlId"] for row in packaged_models.values()}) == len(packaged_models),
                    f"Repeated inherited city class or source identity in {archive_name}")
            folder = compiled / package["source"]
            folder.mkdir(parents=True)
            pins = {}
            for name, model in packaged_models.items():
                path = model["path"]
                src = (args.parent_stage / "project" if name in old_models else args.candidate / "native-models") / path
                require(path in canonical_paths and path == f"{prefix}/{name}.p3d"
                        and (name in old_models or names[name]["cityGmlId"] == model["cityGmlId"])
                        and sha(src) == model["odolSha256"], f"Changed appended native model: {path}")
                dest = folder / f"{name}.p3d"
                shutil.copyfile(src, dest)
                check_magic(dest, ODOL)
                pins[dest.name] = model["odolSha256"]
            config_source = ready / "shard" / f"{tile}-config.cpp"
            config_source.write_text(config(tile, prefix, packaged_models), encoding="utf-8")
            cfg = folder / "config.bin"
            command(args.dayzmake, "rapify", config_source, cfg)
            check_magic(cfg, b"\x00raP")
            pins[cfg.name] = sha(cfg)
            for member in folder.iterdir():
                os.utime(member, (0, 0))
            archive = archives / archive_name
            signature = archive.with_name(f"{archive_name}.{args.public_key.stem.lower()}.bisign")
            command(args.dayzmake, "pack", "-e", "prefix=" + prefix.replace("/", "\\"), folder, archive)
            command(args.dayzmake, "sign", args.private_key, archive, signature)
            command(args.dayzmake, "verify", args.public_key, archive, signature)
            with inventory(work / f"{tile}.sqlite") as db:
                member_rows = members(db, archive, package, folder, pins)
                verify_archive(args.dayzmake, archive, package, db, work)
            member_table = members_file(archives, archive_name)
            with member_table.open("x", newline="") as out:
                csv.writer(out, delimiter="\t", lineterminator="\n").writerows(member_rows)
            source_physics = source_batch / "physics" / f"{tile}.jsonl"
            require(sha(source_physics) == source_proof["physicsReadbackSha256"][tile], f"Changed native physics for {tile}")
            checked = {}
            with source_physics.open(encoding="utf-8") as report:
                for line in report:
                    record = json.loads(line)
                    name = record["model"]
                    if name in models:
                        require(name not in checked and record["status"] == "verified"
                                and record["odolSha256"] == models[name]["odolSha256"], f"Native physics identity changed: {name}")
                        checked[name] = line
            require(checked.keys() == models.keys(), f"Native physics readback missing for {tile}")
            report = physics / f"{tile}.jsonl"
            report.write_text("".join(checked.values()), encoding="utf-8")
            tiles.append({**original, "models": list(packaged_models.values()), "exports": exports, "configSha256": pins[cfg.name],
                          "configSourceSha256": sha(config_source)})
            outputs[archive_name] = {"pboSha256": sha(archive), "signatureSha256": sha(signature),
                                     "memberInventorySha256": sha(member_table), "scopedNativePhysicsSha256": sha(report)}
        index = ready / "shard/city-model-index.json"
        write_json(index, {"format": CITY_MODEL_INDEX_FORMAT, "tiles": tiles})
        new_count = sum(map(len, expected.values()))
        proof = {
            "format": "berlin-bulk-screened-signed-city-subset-1", "editableAppendProofSha256": sha(append_proof),
            "parentPackageProofSha256": sha(args.parent / "package-proof.json"), "cityModelIndexSha256": sha(index),
            "publicKeySha256": sha(args.public_key), "verifiedNativeModelCount": new_count,
            "outputs": outputs, "signatureVerifiedWithFixtureKey": True, "releaseApproval": False,
        }
        if replacements:
            proof["format"] = "berlin-bulk-screened-signed-city-merge-1"
            proof["replacedParentArchives"] = replacements
        write_json(ready / "proof.json", proof)
        require_new(args.output)
        ready.rename(args.output)
    print(f"Signed {len(tiles)} city PBOs containing {new_count} additional placed models")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("candidate", "parent", "plan", "shards", "dayzmake", "public-key", "private-key", "output"):
        parser.add_argument("--" + key, type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--parent-stage", type=lambda value: Path(value).resolve(), help="Permit verified merges into this exact signed compiler world")
    try:
        sign(parser.parse_args())
    except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f"Berlin native building subset: {error}")


if __name__ == "__main__":
    main()
