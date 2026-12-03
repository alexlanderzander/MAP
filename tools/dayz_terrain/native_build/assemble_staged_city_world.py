#!/usr/bin/env python3
"""Assemble a compiled Berlin world with its exact, already signed city shards."""

import argparse
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory

from city_shards import observations
from package_catalog import (
    CITY, CITY_MODEL_INDEX_FORMAT, CITY_TILE, HASH, ROOT, TERRAIN, BuildError,
    checked_file, compiled_tree, create_manifest, file_sha256, pack, read_json,
    require_new, write_json,
)


def copy_tree(source, destination):
    subprocess.run(["cp", "-a", "--reflink=auto", "--", source, destination], check=True)


def verify_compiler(build, wrp):
    log = checked_file(build / "binarize-direct.log").read_text(encoding="utf-8").splitlines()
    statuses = [line for line in log if line.startswith(("Proton exit:", "Windows compiler exit:"))]
    if (statuses != ["Proton exit: 0", "Windows compiler exit: 0"]
            or checked_file(build / "binarize-direct.exit").read_bytes() != b"0\n"):
        raise BuildError(f"Native world compiler did not succeed: {build}")
    if set(observations(build / "output.sha256")) != {wrp}:
        raise BuildError("World compiler must supply exactly the staged Berlin WRP")


def city_dependencies(artifacts, world):
    indexes = world.get("modelIndexSha256s", [world.get("modelIndexSha256")])
    if (not indexes or len(set(indexes)) != len(indexes)
            or any(not isinstance(sha, str) or not HASH.fullmatch(sha) for sha in indexes)):
        raise BuildError("Invalid city indexes in the editable world proof")
    packages, receipts, reuse, hashes = [], [], {}, {}
    for sha in sorted(indexes):
        folder = artifacts if len(indexes) == 1 else artifacts / "by-index" / sha
        receipt = folder / "city-model-index.json"
        if file_sha256(checked_file(receipt)) != sha:
            raise BuildError(f"Changed city model index: {receipt}")
        models, proof = read_json(receipt), read_json(folder / "proof.json")
        if (models["format"] != CITY_MODEL_INDEX_FORMAT or not models["tiles"]
                or proof["cityModelIndexSha256"] != sha):
            raise BuildError(f"Invalid city shard receipt: {receipt}")
        archives = proof.get("archivesSha256")
        if archives is None and len(models["tiles"]) == 1:
            archives = {models["tiles"][0]["package"]["archive"]: proof["archiveSha256"]}
        if not isinstance(archives, dict):
            raise BuildError(f"Missing signed archives for city model index: {receipt}")
        expected = set()
        for tile in models["tiles"]:
            name, package = tile["tile"], tile["package"]
            archive = f"berlin_city_{name}.pbo"
            if (not CITY_TILE.fullmatch(name) or archive in reuse
                    or package != {"archive": archive, "prefix": f"{CITY}/{name}", "source": f"city/{name}"}):
                raise BuildError(f"Invalid or repeated staged city tile: {name}")
            original = checked_file(folder / archive)
            digest = file_sha256(original)
            if digest != archives.get(archive):
                raise BuildError(f"Changed signed city archive: {original}")
            expected.add(archive)
            reuse[archive], hashes[archive] = original, digest
            packages.append(package)
        if set(archives) != expected:
            raise BuildError(f"Wrong archive membership for city model index: {receipt}")
        receipts.append(receipt)
    return packages, receipts, reuse, hashes


def assemble(args):
    build = args.build.resolve(strict=True)
    target = args.output.parent.resolve(strict=True) / args.output.name
    require_new(target)
    wrp = build / "output" / "berlinfull.wrp"
    project = build / "project"
    editable = checked_file(project / ROOT / "berlinfull.wrp")
    artifacts = build / "dependency-artifacts"
    world = read_json(artifacts / "verified-world.json")
    if file_sha256(editable) != world["editableWrpSha256"]:
        raise BuildError("Editable WRP changed after staging")
    verify_compiler(build, wrp)
    packages, receipts, reuse, hashes = city_dependencies(artifacts, world)

    with TemporaryDirectory(prefix="berlin-world-", dir=target.parent) as temp:
        output = Path(temp) / "build"
        compiled = output / "compiled"
        (compiled / "city").mkdir(parents=True)
        with (output / "check-bake.log").open("x", encoding="utf-8") as report:
            subprocess.run([args.importer, "check-bake", editable, wrp, "--full"], check=True, stdout=report)
        world_models = output / "world-models.txt"
        subprocess.run([args.importer, "world-models", editable, world_models], check=True)
        if file_sha256(world_models) != file_sha256(checked_file(build / "world-models.txt")):
            raise BuildError("The staged model references differ from the editable WRP")
        source = args.terrain.resolve(strict=True)
        copy_tree(source, compiled / "terrain")
        destination = compiled / "terrain" / "berlinfull.wrp"
        destination.unlink(missing_ok=True)
        copy_tree(wrp, destination)
        for package in packages:
            copy_tree(compiled_tree(project, package["prefix"]), compiled / package["source"])
        plan = output / "packages.json"
        write_json(plan, {"packages": [{"archive": TERRAIN, "prefix": ROOT, "source": "terrain"}, *packages]})
        catalog = output / "catalog"
        create_manifest(plan, compiled, catalog, world_models, receipts)
        proof = pack(catalog, compiled, args.private_key, args.public_key, args.mod,
                     output / "release" / "@BerlinFull", args.dayzmake, reuse=reuse)
        if (proof["wrp_sha256"] != file_sha256(wrp)
                or any(proof["archives_sha256"][name] != digest for name, digest in hashes.items())):
            raise BuildError("Verified release differs from its native WRP or city shards")
        write_json(output / "package-proof.json", proof)
        require_new(target)
        output.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("build", "terrain", "output"):
        parser.add_argument(name, type=Path)
    for flag in ("importer", "dayzmake", "private-key", "public-key", "mod"):
        parser.add_argument("--" + flag, type=Path, required=True)
    args = parser.parse_args()
    try:
        assemble(args)
    except (BuildError, ValueError, KeyError, TypeError, OSError, sqlite3.Error, subprocess.CalledProcessError) as error:
        parser.exit(1, f"assemble-stage: {error}\n")
    print(args.output / "package-proof.json")


if __name__ == "__main__":
    main()
