#!/usr/bin/env python3
"""Build and verify manifest-driven, signed native BerlinFull packages."""

import argparse
from contextlib import contextmanager
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import struct
import subprocess
from tempfile import TemporaryDirectory

from build_berlin import BuildError, file_sha256, read_pbo_string, require_new


ROOT = "riffy/berlinfull"
CITY = ROOT + "/models/city"
CITY_TILE = re.compile(r"lod2_[0-9]{3}_[0-9]{4}")
CITY_MODEL_INDEX_FORMAT = "berlin-city-model-index-1"
TERRAIN = "berlinfull.pbo"
MANIFEST = "catalog.json"
MODEL_LIST = "world-models.txt"
HASH = re.compile(r"[a-f0-9]{64}")
PART = re.compile(r"[a-z0-9._-]+")
CHUNK = 1024 * 1024


def canonical(path):
    parts = path.replace("\\", "/").lower().split("/")
    if not all(PART.fullmatch(part) and part not in {".", ".."} for part in parts):
        raise BuildError(f"Invalid asset path: {path!r}")
    return "/".join(parts)


def checked_file(path):
    if not path.is_file() or path.is_symlink() or path.stat().st_size == 0:
        raise BuildError(f"Missing, empty or linked file: {path}")
    return path


def read_json(path):
    return json.loads(checked_file(path).read_text(encoding="utf-8"))


def write_json(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(value, out, sort_keys=True, indent=2)
        out.write("\n")


def validated_packages(data):
    packages = data["packages"]
    names = set()
    for package in packages:
        archive = package["archive"]
        prefix = package["prefix"]
        source = package["source"]
        if (archive != canonical(archive) or "/" in archive or not archive.endswith(".pbo")
                or archive in names or prefix != canonical(prefix) or source != canonical(source)):
            raise BuildError(f"Invalid or duplicate package description: {package}")
        if (archive == TERRAIN and prefix != ROOT
                or archive != TERRAIN and not prefix.startswith(ROOT + "/models/")):
            raise BuildError(f"Invalid native namespace for {archive}: {prefix}")
        names.add(archive)
    if TERRAIN not in names:
        raise BuildError("The package plan must include berlinfull.pbo")
    return sorted(packages, key=lambda package: package["archive"])


def compiled_tree(root, source):
    folder = root
    for part in source.split("/"):
        folder = folder / part
        if folder.is_symlink() or not folder.is_dir():
            raise BuildError(f"Missing or linked build tree: {folder}")
    return folder


def compiled_files(source):
    for folder, directories, files in os.walk(source):
        directories.sort()
        for directory in directories:
            if (Path(folder) / directory).is_symlink():
                raise BuildError(f"Linked directory in build tree: {directory}")
        for name in sorted(files):
            file = checked_file(Path(folder) / name)
            path = package_member(file.relative_to(source).as_posix())
            yield path, file


def package_member(path):
    member = canonical(path)
    if member.endswith((".bikey", ".biprivatekey", ".bisign", ".pbo")) or member in {"mod.cpp", "config.cpp"}:
        raise BuildError(f"Unexpected packaging input: {path}")
    return member


def magic(path):
    if path.endswith(".p3d"):
        return b"ODOL"
    if path == "berlinfull.wrp":
        return b"OPRW"
    if path == "config.bin":
        return b"\x00raP"
    return b""


def verify_magic(stream, path, size):
    expected = magic(path)
    if size < len(expected) or stream.read(len(expected)) != expected:
        raise BuildError(f"{path} lacks the native {expected!r} header")


def model_paths(path):
    if path.is_symlink() or not path.is_file():
        raise BuildError(f"Missing or linked model list: {path}")
    with path.open(encoding="utf-8") as source:
        for line in source:
            yield model_reference(line.strip())


def model_reference(path):
    model = canonical(path)
    if not model.startswith(ROOT + "/models/") or not model.endswith(".p3d"):
        raise BuildError(f"Invalid Berlin model reference: {model}")
    return model


@contextmanager
def inventory(database):
    index = sqlite3.connect(database)
    try:
        index.execute("PRAGMA cache_size = -8192")
        index.execute("PRAGMA journal_mode = OFF")
        index.executescript("""
            CREATE TABLE files (
                archive TEXT NOT NULL, path TEXT NOT NULL, virtual TEXT NOT NULL UNIQUE,
                sha TEXT NOT NULL, size INTEGER NOT NULL, seen INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (archive, path)
            ) WITHOUT ROWID;
            CREATE TABLE required_models (path TEXT PRIMARY KEY) WITHOUT ROWID;
            CREATE TABLE city_classes (name TEXT PRIMARY KEY) WITHOUT ROWID;
        """)
        yield index
    finally:
        index.close()


def members_file(directory, archive):
    return directory / (archive + ".files.tsv")


def verify_city_shards(directory, inventory, packages, receipts):
    remaining = {
        package["prefix"]: package for package in packages
        if package["prefix"].startswith(CITY + "/")
    }
    for sha in receipts:
        if not HASH.fullmatch(sha):
            raise BuildError(f"Invalid city model index checksum: {sha}")
        file = checked_file(directory / f"city-model-index-{sha}.json")
        if file_sha256(file) != sha:
            raise BuildError(f"Changed city model index: {file}")
        doc = read_json(file)
        if doc["format"] != CITY_MODEL_INDEX_FORMAT or not doc["tiles"]:
            raise BuildError(f"Invalid city model index: {file}")
        for tile in doc["tiles"]:
            name = tile["tile"]
            if not CITY_TILE.fullmatch(name):
                raise BuildError(f"Invalid city tile: {name}")
            prefix = f"{CITY}/{name}"
            package = remaining.pop(prefix, None)
            expected_package = {"archive": f"berlin_city_{name}.pbo", "prefix": prefix, "source": f"city/{name}"}
            if (not package or tile["package"] != expected_package
                    or any(package[key] != value for key, value in expected_package.items())):
                raise BuildError(f"Wrong or repeated city shard for {name}")
            expected = {"config.bin": tile["configSha256"]}
            for model in tile["models"]:
                path = model_reference(model["path"])
                folder, _, filename = path.rpartition("/")
                class_name = model["className"]
                if folder != prefix or filename in expected or class_name != f"Land_{filename[:-4]}":
                    raise BuildError(f"Wrong or repeated model in city index: {path}")
                if not inventory.execute("INSERT OR IGNORE INTO city_classes VALUES (?)", (class_name,)).rowcount:
                    raise BuildError(f"Repeated CfgVehicles class across city shards: {class_name}")
                expected[filename] = model["odolSha256"]
            actual = dict(inventory.execute("SELECT path, sha FROM files WHERE archive=?", (package["archive"],)))
            if len(expected) < 2 or actual != expected:
                raise BuildError(f"City shard differs from its verified compiler output: {name}")
    if remaining:
        raise BuildError(f"No native compiler receipt for city shard: {min(remaining)}")


def read_catalog(directory, index):
    data = read_json(directory / MANIFEST)
    if data["version"] != 1:
        raise BuildError("Unsupported native catalog version")
    packages = validated_packages(data)
    model_list = directory / MODEL_LIST
    index.executemany("INSERT INTO required_models VALUES (?)", ((path,) for path in model_paths(model_list)))
    if file_sha256(model_list) != data["world_models_sha256"]:
        raise BuildError("Changed model reference list")
    index.executemany(
        "INSERT INTO required_models VALUES (?)",
        ((model_reference(path),) for path in data.get("supplemental_models", [])),
    )
    for package in packages:
        archive = package["archive"]
        prefix = package["prefix"]
        path = checked_file(members_file(directory, archive))
        if file_sha256(path) != package["files_sha256"]:
            raise BuildError(f"Changed catalog membership for {archive}")
        with path.open(encoding="utf-8", newline="") as stream:
            for name, digest, text_size in csv.reader(stream, delimiter="\t"):
                size = int(text_size)
                if name != package_member(name) or not HASH.fullmatch(digest) or size <= 0:
                    raise BuildError(f"Invalid member specification {archive}: {name}")
                index.execute("INSERT INTO files (archive, path, virtual, sha, size) VALUES (?, ?, ?, ?, ?)",
                              (archive, name, prefix + "/" + name, digest, size))
        if not index.execute("SELECT 1 FROM files WHERE archive=? AND path='config.bin'", (archive,)).fetchone():
            raise BuildError(f"No native config.bin listed for {archive}")
    verify_city_shards(directory, index, packages, data.get("city_model_indexes", []))

    required = ("berlinfull.wrp", "data/layers/%.paa", "data/layers/%.rvmat")
    for pattern in required:
        if not index.execute("SELECT 1 FROM files WHERE archive=? AND path LIKE ?", (TERRAIN, pattern)).fetchone():
            raise BuildError(f"No terrain member for {pattern}")
    wrong_wrp = index.execute("SELECT virtual FROM files WHERE path LIKE '%.wrp' AND (archive!=? OR path!=?) LIMIT 1",
                              (TERRAIN, "berlinfull.wrp")).fetchone()
    if wrong_wrp:
        raise BuildError(f"Unexpected second world: {wrong_wrp[0]}")

    missing = index.execute("""
        SELECT path FROM required_models WHERE path NOT IN (SELECT virtual FROM files) LIMIT 1
    """).fetchone()
    if missing:
        raise BuildError(f"Required model missing from compiled build: {missing[0]}")
    unused = index.execute("""
        SELECT virtual FROM files WHERE path LIKE '%.p3d'
        AND virtual NOT IN (SELECT path FROM required_models) LIMIT 1
    """).fetchone()
    if unused:
        raise BuildError(f"Packaged model missing from the world or supplemental list: {unused[0]}")
    index.commit()
    return packages


def create_manifest(plan, root, output, world_models, city_model_indexes=()):
    require_new(output)
    input_plan = read_json(plan)
    packages = validated_packages(input_plan)
    supplemental = sorted(model_reference(path) for path in input_plan.get("supplemental_models", []))
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="berlin-catalog-", dir=output.parent) as temp:
        parent = Path(temp)
        catalog = parent / "catalog"
        catalog.mkdir()
        model_list = catalog / MODEL_LIST
        with model_list.open("x", encoding="utf-8", newline="\n") as out:
            for path in model_paths(world_models):
                out.write(path + "\n")
        for package in packages:
            target = members_file(catalog, package["archive"])
            folder = compiled_tree(root, package["source"])
            with target.open("x", encoding="utf-8", newline="") as out:
                writer = csv.writer(out, delimiter="\t", lineterminator="\n")
                for path, file in compiled_files(folder):
                    size = file.stat().st_size
                    with file.open("rb") as stream:
                        verify_magic(stream, path, size)
                    writer.writerow((path, file_sha256(file), size))
            package["files_sha256"] = file_sha256(target)
        manifest = {"version": 1, "packages": packages, "world_models_sha256": file_sha256(model_list),
                    "supplemental_models": supplemental}
        if city_model_indexes:
            checksums = []
            for receipt in city_model_indexes:
                sha = file_sha256(checked_file(receipt))
                if sha in checksums:
                    raise BuildError(f"Repeated city model index: {receipt}")
                shutil.copyfile(receipt, catalog / f"city-model-index-{sha}.json")
                checksums.append(sha)
            manifest["city_model_indexes"] = sorted(checksums)
        write_json(catalog / MANIFEST, manifest)
        with inventory(parent / "inventory.sqlite") as index:
            read_catalog(catalog, index)
        require_new(output)
        catalog.rename(output)


def pbo_prefix(stream):
    block = stream.read(21)
    if len(block) != 21 or block[:5] not in {b"\x00sreV", b"\x00Vers"}:
        raise BuildError("Invalid PBO properties block")
    prefix = None
    while key := read_pbo_string(stream):
        value = read_pbo_string(stream)
        if key.lower() == b"prefix":
            if prefix is not None:
                raise BuildError("Multiple PBO prefix fields")
            prefix = canonical(value.decode("ascii").rstrip("\\/"))
    return prefix


def pbo_members(stream):
    while raw_name := read_pbo_string(stream):
        metadata = stream.read(20)
        if len(metadata) != 20:
            raise BuildError("Truncated PBO member metadata")
        method, _, _, _, size = struct.unpack("<5I", metadata)
        name = raw_name.decode("ascii")
        yield name, method, size
    if len(stream.read(20)) != 20:
        raise BuildError("Truncated PBO file table")


def command(tool, *args):
    result = subprocess.run((tool, *args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if result.returncode:
        raise BuildError(f"DayZ package tool failed ({args[0]}): {result.stdout.strip()}")


def verify_payload(stream, path, size, expected_size, expected_hash):
    expected = magic(path)
    if size != expected_size or size < len(expected):
        raise BuildError(f"Unexpected native size for {path}")
    prefix = stream.read(len(expected))
    if prefix != expected:
        raise BuildError(f"Invalid native header for {path}")
    digest = hashlib.sha256(prefix)
    remaining = size - len(prefix)
    while remaining:
        chunk = stream.read(min(CHUNK, remaining))
        if not chunk:
            raise BuildError(f"Truncated data for {path}")
        digest.update(chunk)
        remaining -= len(chunk)
    if digest.hexdigest() != expected_hash:
        raise BuildError(f"Native member checksum differs: {path}")


def verify_archive(tool, pbo, package, index, temporary):
    with checked_file(pbo).open("rb") as directory, pbo.open("rb") as payload:
        if pbo_prefix(directory) != package["prefix"]:
            raise BuildError(f"Unexpected native namespace for {pbo.name}")
        table_start = directory.tell()
        bytes_stored = sum(size for _, _, size in pbo_members(directory))
        offset = directory.tell()
        if offset + bytes_stored > pbo.stat().st_size:
            raise BuildError(f"Truncated member data for {pbo.name}")
        directory.seek(table_start)
        for raw_name, method, size in pbo_members(directory):
            name = canonical(raw_name)
            row = index.execute("SELECT sha, size, seen FROM files WHERE archive=? AND path=?",
                                (pbo.name, name)).fetchone()
            if not row or row[2]:
                raise BuildError(f"Unexpected or duplicate archive member {pbo.name}: {name}")
            if not method:
                payload.seek(offset)
                verify_payload(payload, name, size, row[1], row[0])
            else:
                scratch = temporary / "decoded-member"
                command(tool, "cat", pbo, raw_name, scratch)
                with scratch.open("rb") as decoded:
                    verify_payload(decoded, name, scratch.stat().st_size, row[1], row[0])
                scratch.unlink()
            index.execute("UPDATE files SET seen=1 WHERE archive=? AND path=?", (pbo.name, name))
            offset += size
    missing = index.execute("SELECT path FROM files WHERE archive=? AND seen=0 LIMIT 1", (pbo.name,)).fetchone()
    if missing:
        raise BuildError(f"Missing archive member {pbo.name}: {missing[0]}")


def verify_release(catalog, release, tool):
    addons = release / "addons"
    keys = release / "keys"
    if addons.is_symlink() or keys.is_symlink():
        raise BuildError("Linked release package directories")
    public_keys = list(keys.iterdir())
    if len(public_keys) != 1:
        raise BuildError("Expected a single lowercase public key in the release")
    public = public_keys[0]
    if public.suffix != ".bikey" or public.name != public.name.lower():
        raise BuildError("Expected a single lowercase public key in the release")
    checked_file(public)
    with TemporaryDirectory(prefix="berlin-native-verify-") as temp:
        temporary = Path(temp)
        with inventory(temporary / "inventory.sqlite") as index:
            packages = read_catalog(catalog, index)
            expected = {package["archive"] for package in packages}
            archives = set(expected)
            expected.update(f"{name}.{public.stem}.bisign" for name in archives)
            if expected != {path.name for path in addons.iterdir()}:
                raise BuildError("Release packages or signatures differ from the build catalog")
            observed = {}
            for package in packages:
                name = package["archive"]
                pbo = addons / name
                verify_archive(tool, pbo, package, index, temporary)
                signature = checked_file(addons / f"{name}.{public.stem}.bisign")
                command(tool, "verify", public, pbo, signature)
                observed[name] = file_sha256(pbo)
            models, = index.execute("SELECT count(*) FROM files WHERE path LIKE '%.p3d'").fetchone()
            wrp, = index.execute("SELECT sha FROM files WHERE archive=? AND path='berlinfull.wrp'", (TERRAIN,)).fetchone()
    return {"catalog_sha256": file_sha256(catalog / MANIFEST), "wrp_sha256": wrp,
            "archives_sha256": observed, "native_model_count": models}


def checked_signing_keys(private, public):
    if private.suffix != ".biprivatekey" or public.suffix != ".bikey" or private.stem != public.stem:
        raise BuildError("Expected the matching DayZ keypair")
    checked_file(private)
    checked_file(public)
    if os.name == "posix" and stat.S_IMODE(private.stat().st_mode) & 0o077:
        raise BuildError("Signing key can be read outside its owner account")


def pack(catalog, root, private, public, mod, output, tool, *, reuse=None):
    if output.name != "@BerlinFull":
        raise BuildError("Expected @BerlinFull output")
    checked_signing_keys(private, public)
    require_new(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="berlin-build-", dir=output.parent) as temp:
        temporary = Path(temp)
        with inventory(temporary / "inventory.sqlite") as index:
            packages = read_catalog(catalog, index)
        existing = {} if reuse is None else reuse
        if not existing.keys() <= {package["archive"] for package in packages} - {TERRAIN}:
            raise BuildError("Only catalogued non-terrain archives can be reused")
        release = temporary / output.name
        (release / "addons").mkdir(parents=True)
        (release / "keys").mkdir()
        shutil.copyfile(checked_file(public), release / "keys" / public.name.lower())
        shutil.copyfile(checked_file(mod), release / "mod.cpp")
        for package in packages:
            archive = release / "addons" / package["archive"]
            signature = archive.with_name(f"{archive.name}.{public.stem.lower()}.bisign")
            if archive.name in existing:
                original = existing[archive.name]
                shutil.copyfile(checked_file(original), archive)
                shutil.copyfile(checked_file(original.with_name(signature.name)), signature)
                continue
            prefix = package["prefix"].replace("/", "\\")
            source = compiled_tree(root, package["source"])
            # Recheck compiled input before packing in case a build folder changed.
            for _ in compiled_files(source):
                pass
            command(tool, "pack", "-e", "prefix=" + prefix, source, archive)
            command(tool, "sign", private, archive, signature)
        proof = verify_release(catalog, release, tool)
        require_new(output)
        release.rename(output)
        return proof


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    manifest = sub.add_parser("manifest", help="catalog compiled inputs before packing")
    manifest.add_argument("plan", type=Path)
    manifest.add_argument("compiled", type=Path)
    manifest.add_argument("output", type=Path)
    manifest.add_argument("--world-models", type=Path, required=True)
    manifest.add_argument("--city-model-index", type=Path, action="append", default=[])
    build = sub.add_parser("pack", help="pack and verify a local signed release")
    verify = sub.add_parser("verify", help="verify an existing signed release")
    for command in (build, verify):
        command.add_argument("catalog", type=Path)
        command.add_argument("--dayzmake", type=Path, required=True)
    build.add_argument("compiled", type=Path)
    build.add_argument("output", type=Path)
    build.add_argument("--private-key", type=Path, required=True)
    build.add_argument("--public-key", type=Path, required=True)
    build.add_argument("--mod", type=Path, required=True)
    verify.add_argument("release", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "manifest":
            create_manifest(args.plan, args.compiled, args.output, args.world_models, args.city_model_index)
            print(args.output / MANIFEST)
        elif args.action == "pack":
            proof = pack(args.catalog, args.compiled, args.private_key, args.public_key,
                         args.mod, args.output, args.dayzmake.absolute())
            print(json.dumps(proof, sort_keys=True))
        else:
            proof = verify_release(args.catalog, args.release, args.dayzmake.absolute())
            print(json.dumps(proof, sort_keys=True))
    except (BuildError, OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        parser.exit(1, f"Berlin native package: {error}\n")


if __name__ == "__main__":
    main()
