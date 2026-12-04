#!/usr/bin/env python3
"""Sign only the native building assets introduced by a verified editable append."""

import argparse
from collections import defaultdict
import csv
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


def sign(args):
    require_new(args.output)
    expected, mapping, append_proof = index_inputs(args)
    checked_signing_keys(args.private_key, args.public_key)
    parent = read(args.parent / "package-proof.json")
    parent_key = args.parent / "release/@BerlinFull/keys" / args.public_key.name.lower()
    require(sha(parent_key) == sha(args.public_key), "Use the exact signed map predecessor key")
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
            require(prefix == f"{CITY}/{tile}" and archive_name not in parent["archives_sha256"],
                    f"The new PBO would replace an inherited package: {archive_name}")
            models = {Path(row["path"]).stem: row for row in original["models"] if Path(row["path"]).stem in names}
            require(models.keys() == names.keys(), f"Missing verified native models for {tile}")
            folder = compiled / package["source"]
            folder.mkdir(parents=True)
            pins = {}
            for name, model in models.items():
                path = model["path"]
                src = args.candidate / "native-models" / path
                require(path in canonical_paths and path == f"{prefix}/{name}.p3d"
                        and names[name]["cityGmlId"] == model["cityGmlId"]
                        and sha(src) == model["odolSha256"], f"Changed appended native model: {path}")
                dest = folder / f"{name}.p3d"
                shutil.copyfile(src, dest)
                check_magic(dest, ODOL)
                pins[dest.name] = model["odolSha256"]
            config_source = ready / "shard" / f"{tile}-config.cpp"
            config_source.write_text(config(tile, prefix, models), encoding="utf-8")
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
            tiles.append({**original, "models": list(models.values()), "configSha256": pins[cfg.name],
                          "configSourceSha256": sha(config_source)})
            outputs[archive_name] = {"pboSha256": sha(archive), "signatureSha256": sha(signature),
                                     "memberInventorySha256": sha(member_table), "scopedNativePhysicsSha256": sha(report)}
        index = ready / "shard/city-model-index.json"
        write_json(index, {"format": CITY_MODEL_INDEX_FORMAT, "tiles": tiles})
        write_json(ready / "proof.json", {
            "format": "berlin-bulk-screened-signed-city-subset-1", "editableAppendProofSha256": sha(append_proof),
            "parentPackageProofSha256": sha(args.parent / "package-proof.json"), "cityModelIndexSha256": sha(index),
            "publicKeySha256": sha(args.public_key), "verifiedNativeModelCount": sum(len(tile["models"]) for tile in tiles),
            "outputs": outputs, "signatureVerifiedWithFixtureKey": True, "releaseApproval": False,
        })
        require_new(args.output)
        ready.rename(args.output)
    print(f"Signed {len(tiles)} new city PBOs containing {sum(len(tile['models']) for tile in tiles)} placed models")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("candidate", "parent", "plan", "shards", "dayzmake", "public-key", "private-key", "output"):
        parser.add_argument("--" + key, type=lambda value: Path(value).resolve(), required=True)
    try:
        sign(parser.parse_args())
    except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f"Berlin native building subset: {error}")


if __name__ == "__main__":
    main()
