#!/usr/bin/env python3
"""Verify native building geometry and sign the city shards from an offline compiler batch."""

import argparse
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
from tempfile import TemporaryDirectory

from city_shards import stage_batch
from package_catalog import (
    BuildError, checked_signing_keys, command, file_sha256, inventory, read_json,
    require_new, verify_archive, write_json,
)


def read_physics(verifier, manifests, compiled, report):
    with report.open("x", encoding="utf-8") as out:
        for manifest in manifests:
            subprocess.run([verifier, manifest, compiled], stdout=out, check=True)
    observed = {}
    with report.open(encoding="utf-8") as source:
        for line in source:
            row = json.loads(line)
            if (row["status"] != "verified" or row["verification"] != "city_odol_exact_physics_v1"
                    or row["model"] in observed):
                raise BuildError(f"Invalid or repeated native collision readback: {row['model']}")
            observed[row["model"]] = (row["mlodSha256"], row["odolSha256"])
    return observed


def build(args):
    checked_signing_keys(args.private_key, args.public_key)
    target = args.output.parent.resolve(strict=True) / args.output.name
    require_new(target)
    batch = args.batch.resolve(strict=True)
    doc = read_json(batch)
    exports = {tile["tile"]: [batch.parent / name for name in tile["exports"]] for tile in doc["tiles"]}
    tool, public = args.dayzmake, args.public_key
    with TemporaryDirectory(prefix="berlin-city-sign-", dir=target.parent) as temp:
        temporary = Path(temp)
        output = temporary / "staged"
        output.mkdir()
        verified = output / "verified"
        physics = output / "physics"
        verified.mkdir()
        physics.mkdir()
        shard = output / "shard"
        count = stage_batch(batch, shard, tool, args.max_tiles, recover_proton_exit=args.recover_proton_exit)
        manifest = shard / "city-model-index.json"
        tiles = read_json(manifest)["tiles"]
        shutil.copyfile(public, output / public.name.lower())
        archives, reports = {}, {}
        with inventory(temporary / "members.sqlite") as members:
            for tile in tiles:
                name = tile["tile"]
                package = tile["package"]
                compiled = shard / "compiled" / package["source"]
                archive = verified / package["archive"]
                report = physics / f"{name}.jsonl"
                observed = read_physics(args.verifier, exports[name], compiled, report)
                expected = {Path(row["path"]).stem: (row["mlodSha256"], row["odolSha256"]) for row in tile["models"]}
                if observed != expected:
                    raise BuildError(f"Native collision proof differs from the signed inputs: {name}")
                entries = [(f"{model}.p3d", hashes[1]) for model, hashes in expected.items()]
                entries.append(("config.bin", tile["configSha256"]))
                members.executemany(
                    "INSERT INTO files(archive,path,virtual,sha,size) VALUES(?,?,?,?,?)",
                    [(archive.name, file, f"{package['prefix']}/{file}", sha, (compiled / file).stat().st_size)
                     for file, sha in entries],
                )
                prefix = package["prefix"].replace("/", "\\")
                signature = archive.with_name(f"{archive.name}.{public.stem.lower()}.bisign")
                command(tool, "pack", "-e", f"prefix={prefix}", compiled, archive)
                command(tool, "sign", args.private_key, archive, signature)
                command(tool, "verify", public, archive, signature)
                verify_archive(tool, archive, package, members, temporary)
                archives[archive.name] = file_sha256(archive)
                reports[name] = file_sha256(report)
            verified_members, = members.execute("SELECT count(*) FROM files WHERE seen=1").fetchone()
        proof = {"format": "berlin-signed-city-shards-1", "archivesSha256": archives,
                 "cityModelIndexSha256": file_sha256(manifest), "physicsReadbackSha256": reports,
                 "verifiedNativeModelCount": count, "exactPboMembersVerified": verified_members,
                 "signatureVerifiedWithFixtureKey": True}
        recovered = {tile["tile"]: tile["nativeCompletion"] for tile in tiles if "nativeCompletion" in tile}
        if recovered:
            proof["nativeCompletionByTile"] = recovered
        write_json(output / "proof.json", proof)
        require_new(target)
        output.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("output", type=Path)
    for flag in ("dayzmake", "verifier", "private-key", "public-key"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--max-tiles", type=int, default=8)
    parser.add_argument("--recover-proton-exit", action="store_true",
                        help="Validate a complete shared batch whose Windows compiler succeeded but Proton returned 247")
    args = parser.parse_args()
    try:
        build(args)
    except (BuildError, ValueError, KeyError, TypeError, OSError, sqlite3.Error, subprocess.CalledProcessError) as error:
        parser.exit(1, f"sign-city-shards: {error}\n")
    print(args.output / "proof.json")


if __name__ == "__main__":
    main()
