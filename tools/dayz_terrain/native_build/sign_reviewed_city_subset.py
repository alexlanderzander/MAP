#!/usr/bin/env python3
"""Re-sign verified native city models selected by an editable-world review."""

import argparse
import csv
import json
import os
from pathlib import Path
from shutil import copyfile
import sqlite3
import subprocess
from tempfile import TemporaryDirectory

from city_shards import NAME, ODOL, check_magic, config, digest
from package_catalog import (
    BuildError, CITY, CITY_MODEL_INDEX_FORMAT, CITY_TILE, canonical, checked_file, checked_signing_keys,
    command, inventory, members_file, model_paths, read_json, require_new, verify_archive, write_json,
)


def require(condition, reason):
    if not condition:
        raise BuildError(reason)


def load_inputs(original, diagnostic):
    source_proof = read_json(original / "proof.json")
    selection = read_json(diagnostic / "proof.json")
    index = original / "shard/city-model-index.json"
    model_index = read_json(index)
    review = diagnostic / "placement-readback.json"
    world = diagnostic / "berlinfull-diagnostic.wrp"
    listing = diagnostic / "world-models.txt"
    require(selection["format"] == "riffy-berlin-signed-city-clear-placements-diagnostic-1"
            and selection["releaseApproval"] is False
            and selection["allSignedShardMembersPreserved"] is True
            and selection["diagnosticEditableWrpSha256"] == digest(world)
            and selection["worldModelListSha256"] == digest(listing)
            and selection["placementReadbackSha256"] == digest(review)
            and selection["signedCityModelIndexSha256"] == source_proof["cityModelIndexSha256"] == digest(index)
            and source_proof["format"] == "berlin-signed-city-shards-1"
            and source_proof["signatureVerifiedWithFixtureKey"] is True
            and model_index["format"] == CITY_MODEL_INDEX_FORMAT,
            "Expected the exact reviewed editable world and verified signed city index")
    tiles = model_index["tiles"]
    names = {tile["tile"] for tile in tiles}
    archives = {tile["package"]["archive"] for tile in tiles}
    total_models = sum(len(tile["models"]) for tile in tiles)
    require(len(names) == len(archives) == len(tiles) and archives == source_proof["archivesSha256"].keys()
            and total_models == source_proof["verifiedNativeModelCount"]
            and total_models + len(tiles) == source_proof["exactPboMembersVerified"],
            "The signed batch inventory and model index disagree")
    matches = [tile for tile in tiles if tile["tile"] == selection["tile"].lower()]
    require(len(matches) == 1, "The reviewed tile is missing from the signed batch")
    tile = matches[0]
    name = tile["tile"]
    prefix = f"{CITY}/{name}"
    package = tile["package"]
    require(CITY_TILE.fullmatch(name) and selection["tile"].lower() == name
            and package == {"archive": f"berlin_city_{name}.pbo", "prefix": prefix, "source": f"city/{name}"},
            "The reviewed tile namespace differs from the signed shard")
    models = {row["cityGmlId"]: row for row in tile["models"]}
    selected, held = (set(selection[field]) for field in ("appendedCityGmlIds", "heldCityGmlIds"))
    require(0 < len(selected) == selection["scopedNativeWorldReferences"] == selection["addedObjectCount"]
            and held and selected.isdisjoint(held) and selected | held == models.keys()
            and len(models) == len(tile["models"]) == selection["fullSignedCityModelCount"],
            "Selected and held buildings must partition the signed source index")
    expected_references = {row["path"] for row in models.values()}
    placed = {models[ident]["path"] for ident in selected}
    readback = read_json(review)["appendedBuildings"]
    require(len(expected_references) == len(models) and len(readback) == len(selected)
            and all(row["cityGmlId"] in selected and row["name"] == models[row["cityGmlId"]]["path"] for row in readback)
            and {row["cityGmlId"] for row in readback} == selected
            and placed == set(model_paths(listing)) & expected_references,
            "Readback and complete WRP references must contain exactly the approved native paths")
    return source_proof, selection, tile, models, selected, held


def members(index, archive, package, compiled, checksums):
    rows = [(path, value, checked_file(compiled / path).stat().st_size)
            for path, value in sorted(checksums.items())]
    index.executemany("INSERT INTO files(archive,path,virtual,sha,size) VALUES(?,?,?,?,?)",
                      [(archive.name, path, f"{package['prefix']}/{path}", value, size) for path, value, size in rows])
    return rows


def sign_subset(args):
    original, diagnostic = args.original.resolve(strict=True), args.diagnostic.resolve(strict=True)
    target = args.output.parent.resolve(strict=True) / args.output.name
    require_new(target)
    checked_signing_keys(args.private_key, args.public_key)
    original_proof, selection, tile, models, selected, held = load_inputs(original, diagnostic)
    package, name = tile["package"], tile["tile"]
    compiled = original / "shard/compiled" / package["source"]
    archive = original / "verified" / package["archive"]
    public = args.public_key
    sig_name = f"{archive.name}.{public.stem.lower()}.bisign"
    require(original_proof["archivesSha256"][archive.name] == selection["signedCityArchiveSha256"] == digest(archive)
            and digest(original / public.name.lower()) == digest(public),
            "The source archive bytes or public key changed")
    stem_models = {}
    source_checksums = {"config.bin": tile["configSha256"]}
    for model in models.values():
        file = Path(model["path"]).name
        stem = Path(file).stem
        require(NAME.fullmatch(stem) and file not in source_checksums
                and canonical(model["path"]) == f"{package['prefix']}/{stem}.p3d"
                and model["className"] == "Land_" + stem
                and digest(compiled / file) == model["odolSha256"],
                f"Changed native model or class: {model['path']}")
        check_magic(compiled / file, ODOL)
        stem_models[stem] = model
        source_checksums[file] = model["odolSha256"]
    source_cpp = checked_file(original / "shard" / f"{name}-config.cpp")
    require(source_cpp.read_text(encoding="utf-8") == config(name, package["prefix"], stem_models)
            and digest(source_cpp) == tile["configSourceSha256"]
            and digest(compiled / "config.bin") == tile["configSha256"]
            and {path.name for path in compiled.iterdir()} == set(source_checksums),
            "Subset generation requires the original verified static-building config")
    physics = original / "physics" / f"{name}.jsonl"
    require(digest(physics) == original_proof["physicsReadbackSha256"][name], "Changed native physics report")
    with checked_file(physics).open(encoding="utf-8") as stream:
        rows = [json.loads(line) for line in stream]
    require(len(rows) == len(stem_models) and {row["model"] for row in rows} == stem_models.keys()
            and all(row["status"] == "verified"
                    and row["mlodSha256"] == stem_models[row["model"]]["mlodSha256"]
                    and row["odolSha256"] == stem_models[row["model"]]["odolSha256"] for row in rows),
            "Source native physics report differs from the complete signed index")

    with TemporaryDirectory(prefix="city-subset-", dir=target.parent) as temp:
        scratch = Path(temp)
        result = scratch / "result"
        result.mkdir()
        command(args.dayzmake, "verify", public, archive, checked_file(archive.with_name(sig_name)))
        with inventory(scratch / "source.sqlite") as db:
            members(db, archive, package, compiled, source_checksums)
            verify_archive(args.dayzmake, archive, package, db, scratch)
        shard, verified = result / "shard", result / "verified"
        new_compiled = shard / "compiled" / package["source"]
        report = result / "physics" / f"{name}.jsonl"
        new_compiled.mkdir(parents=True)
        report.parent.mkdir()
        verified.mkdir()
        new_models = {stem: model for stem, model in stem_models.items() if model["cityGmlId"] in selected}
        new_checksums = {}
        for stem, model in sorted(new_models.items()):
            filename = f"{stem}.p3d"
            destination = new_compiled / filename
            copyfile(compiled / filename, destination)
            require(digest(destination) == model["odolSha256"], f"Copied asset changed: {filename}")
            new_checksums[filename] = model["odolSha256"]
        cpp = shard / source_cpp.name
        cpp.write_text(config(name, package["prefix"], new_models), encoding="utf-8")
        bin_config = new_compiled / "config.bin"
        command(args.dayzmake, "rapify", cpp, bin_config)
        check_magic(bin_config, b"\0raP")
        new_checksums[bin_config.name] = digest(bin_config)
        for member in new_compiled.iterdir():
            os.utime(member, (0, 0))
        new_archive = verified / archive.name
        signature = verified / sig_name
        prefix = package["prefix"].replace("/", "\\")
        command(args.dayzmake, "pack", "-e", "prefix=" + prefix, new_compiled, new_archive)
        if subprocess.run([args.dayzmake, "sign", args.private_key, new_archive, signature],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
            raise BuildError("Subset archive fixture signing failed")
        command(args.dayzmake, "verify", public, new_archive, signature)
        with inventory(scratch / "subset.sqlite") as db:
            member_rows = members(db, new_archive, package, new_compiled, new_checksums)
            verify_archive(args.dayzmake, new_archive, package, db, scratch)
        member_file = members_file(verified, new_archive.name)
        with member_file.open("x", encoding="utf-8", newline="") as stream:
            csv.writer(stream, delimiter="\t", lineterminator="\n").writerows(member_rows)
        copyfile(public, result / public.name.lower())
        with report.open("x", encoding="utf-8") as stream:
            for row in rows:
                if row["model"] in new_models:
                    stream.write(json.dumps(row, sort_keys=True) + "\n")
        parent_proof = digest(original / "proof.json")
        selection_sha = digest(diagnostic / "proof.json")
        sub_tile = {
            **tile, "models": [new_models[stem] for stem in sorted(new_models)],
            "configSha256": new_checksums["config.bin"], "configSourceSha256": digest(cpp),
            "nativeSubset": {"sourceSignedProofSha256": parent_proof, "editableSelectionProofSha256": selection_sha},
        }
        index_file = shard / "city-model-index.json"
        write_json(index_file, {"format": CITY_MODEL_INDEX_FORMAT, "tiles": [sub_tile]})
        write_json(shard / "city-packages.json", {"packages": [package]})
        write_json(result / "proof.json", {
            "format": "berlin-signed-city-shards-1", "diagnosticOnly": True, "releaseApproval": False,
            "archivesSha256": {archive.name: digest(new_archive)}, "cityModelIndexSha256": digest(index_file),
            "physicsReadbackSha256": {name: digest(report)}, "verifiedNativeModelCount": len(new_models),
            "exactPboMembersVerified": len(member_rows), "signatureVerifiedWithFixtureKey": True,
            "signatureSha256": digest(signature), "publicKeySha256": digest(public),
            "memberInventorySha256": digest(member_file), "sourceSignedProofSha256": parent_proof,
            "sourceArchiveSha256": selection["signedCityArchiveSha256"], "editableSelectionProofSha256": selection_sha,
            "diagnosticEditableWrpSha256": selection["diagnosticEditableWrpSha256"],
            "selectedCityGmlIds": sorted(selected), "heldCityGmlIds": sorted(held),
        })
        require_new(target)
        result.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("original", "diagnostic", "output"):
        parser.add_argument(name, type=Path)
    for flag in ("dayzmake", "private-key", "public-key"):
        parser.add_argument("--" + flag, type=Path, required=True)
    args = parser.parse_args()
    try:
        sign_subset(args)
    except (BuildError, KeyError, TypeError, ValueError, OSError, sqlite3.Error, subprocess.SubprocessError) as error:
        parser.exit(1, f"Sign reviewed city subset: {error}\n")
    print(args.output / "proof.json")


if __name__ == "__main__":
    main()
