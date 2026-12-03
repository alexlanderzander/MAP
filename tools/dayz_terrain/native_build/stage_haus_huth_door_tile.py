#!/usr/bin/env python3
"""Build the isolated signed Haus Huth delta against the accepted Havel-26 tile."""

import argparse
import csv
import hashlib
from pathlib import Path
import shutil
import sqlite3
import subprocess
from tempfile import TemporaryDirectory

from city_shards import config
from package_catalog import (
    BuildError, checked_file, checked_signing_keys, command, compiled_files,
    file_sha256, inventory, members_file, read_json, require_new, verify_archive,
    write_json,
)
from verify_city_wrp import odol_bounds, require


TILE = "lod2_389_5818"
HOUSE = "berlin_debe01yyk0002lw7"
UID = "DEBE01YYK0002LW7"
LEAF = HOUSE + ".p3d"
HOUSE_CLASS = "Land_" + HOUSE
PREFIX = "riffy/berlinfull/models/city/" + TILE
MODEL = f"{PREFIX}/{LEAF}"
ARCHIVE = f"berlin_city_{TILE}.pbo"
BASE_INDEX_SHA = "37113385459edba6037a8acd4c7ebda3933b303d18307d936d93f2725647c961"
BASE_WRP_SHA = "a0bc6403a2c36bfb9ba5f0fd227ba511b8e80682fb2e3c56eda721d05aab2981"


def sha(path):
    return file_sha256(checked_file(path))


def archive_members(tile_dir):
    return {name: (sha(file), file.stat().st_size) for name, file in compiled_files(tile_dir)}


def check_members(tool, archive, package, members, temporary):
    with inventory(temporary / f"{archive.parent.name}-members.sqlite") as index:
        index.executemany(
            "INSERT INTO files(archive,path,virtual,sha,size) VALUES(?,?,?,?,?)",
            [(ARCHIVE, name, f"{PREFIX}/{name}", checksum, size)
             for name, (checksum, size) in members.items()],
        )
        verify_archive(tool, archive, package, index, temporary)


def accepted_base(base, public):
    catalog = base / "catalog"
    release = base / "release/@BerlinFull"
    package_proof_file = base / "package-proof.json"
    package_proof = read_json(package_proof_file)
    catalog_file = catalog / "catalog.json"
    packages = read_json(catalog_file)
    matching = [package for package in packages["packages"] if package["archive"] == ARCHIVE]
    require(len(matching) == 1 and package_proof["catalog_sha256"] == sha(catalog_file)
            and package_proof["wrp_sha256"] == BASE_WRP_SHA
            and BASE_INDEX_SHA in packages["city_model_indexes"],
            "Expected the pinned Havel-26 package and tile index")
    package, = matching
    index_path = catalog / f"city-model-index-{BASE_INDEX_SHA}.json"
    index = read_json(index_path)
    require(sha(index_path) == BASE_INDEX_SHA and index["format"] == "berlin-city-model-index-1"
            and len(index["tiles"]) == 1, "Changed signed Havel-26 city index")
    tile, = index["tiles"]
    require(tile["tile"] == TILE and tile["package"] == {
        "archive": ARCHIVE, "prefix": PREFIX, "source": f"city/{TILE}",
    } and all(package[key] == value for key, value in tile["package"].items()),
        "Wrong signed tile or model prefix")
    models = {Path(model["path"]).stem: model for model in tile["models"]}
    house = models[HOUSE]
    require(len(models) == len(tile["models"]) == 539 and house["path"] == MODEL
            and house["className"] == HOUSE_CLASS and house["cityGmlId"] == UID,
            "Changed Havel-26 asset membership or Haus Huth identity")
    archive = release / "addons" / ARCHIVE
    signature = archive.with_name(f"{archive.name}.{public.stem}.bisign")
    require(sha(archive) == package_proof["archives_sha256"][ARCHIVE]
            and sha(public) == sha(release / "keys" / public.name),
            "Base archive or fixture public key differs from the accepted package")
    member_path = members_file(catalog, ARCHIVE)
    require(sha(member_path) == package["files_sha256"], "Changed signed member catalog")
    members = {}
    with member_path.open(encoding="utf-8", newline="") as stream:
        for name, digest, text_size in csv.reader(stream, delimiter="\t"):
            size = int(text_size)
            require(name not in members and size > 0, "Invalid or repeated signed archive member")
            members[name] = (digest, size)
    expected = {f"{name}.p3d": model["odolSha256"] for name, model in models.items()}
    expected["config.bin"] = tile["configSha256"]
    require({name: row[0] for name, row in members.items()} == expected,
            "Signed member catalog disagrees with the verified city index")
    return package_proof_file, archive, checked_file(signature), index, models, members


def door_sections(source):
    native_path = "\\" + MODEL.replace("/", "\\")
    prefix = f'class {HOUSE_CLASS} : HouseNoDestruct {{\n        model = "{native_path}";'
    source = source.replace("\r\n", "\n")
    require(source.count(prefix) == 1, "Door config lacks the exact original native class and model")
    remaining = source.split(prefix, 1)[1].lstrip()
    blocks = []
    for name in ("Doors", "DamageSystem"):
        head = f"class {name} {{"
        require(remaining.startswith(head), f"Missing verified {name} in the source config")
        depth = 1
        for offset in range(len(head), len(remaining)):
            depth += (remaining[offset] == "{") - (remaining[offset] == "}")
            if not depth:
                break
        require(depth == 0 and remaining[offset + 1:offset + 2] == ";",
                f"Invalid generated {name} block")
        blocks.append(remaining[:offset + 2])
        remaining = remaining[offset + 2:].lstrip()
    require(remaining.strip() == "};\n};", "Unexpected declarations in the source house class")
    return "\n        ".join(blocks)


def replacement_inputs(native_model, native_proof_path, source):
    native = read_json(native_proof_path)
    source_proof_path = source / "door-source-proof.json"
    source_proof = read_json(source_proof_path)
    addon = source / "addon"
    vehicle_config = addon / "config.cpp"
    native_path = MODEL.replace("/", "\\")
    require(native_model.name == LEAF and native["version"] == 56
            and native["native_asset"] == source_proof["native_asset"] == native_path
            and native["skeleton"] == "BerlinHausHuthDoorSkeleton"
            and native["animation"].lower() == native["source"] == "door1"
            and native["engine_animation_tested"] is False and source_proof["source_only"] is True
            and native["baseline_roadway_faces_retained"] == 12
            and source_proof["roadway_unchanged"] is True
            and source_proof["original_geometry_unchanged"] is True
            and source_proof["world_anchor"] == [21705.095, 34.624, 22820.355]
            and native["angles_radians"] == [0.0, 1.5707963705062866]
            and native["visual_door_faces_by_resolution"] == {"1": 6, "3": 6}
            and native["native_model_sha256"] == sha(native_model)
            and native["door_source_proof_sha256"] == sha(source_proof_path)
            and native["base_model_manifest_sha256"] == source_proof["model_manifest_sha256"]
            and source_proof["vehicle_config_sha256"] == sha(vehicle_config)
            and source_proof["model_config_sha256"] == sha(addon / TILE / "model.cfg")
            and source_proof["source_mlod_sha256"] == sha(addon / TILE / LEAF),
            "Wrong native Haus Huth proof, model or verified configuration")
    return native, source_proof_path, source_proof, door_sections(vehicle_config.read_text(encoding="utf-8"))


def stage(args):
    target = args.output.parent.resolve(strict=True) / args.output.name
    require_new(target)
    try:
        checked_signing_keys(args.private_key, args.public_key)
    except (BuildError, OSError):
        raise BuildError("Invalid fixture signing key pair") from None
    native, source_proof_file, source, sections = replacement_inputs(args.model, args.native_proof, args.source)
    base_proof, old_archive, old_signature, index, models, old = accepted_base(args.base, args.public_key)
    tile, = index["tiles"]
    tool = args.dayzmake.absolute()
    command(tool, "verify", args.public_key, old_archive, old_signature)
    original_config = config(TILE, PREFIX, models)
    require(hashlib.sha256(original_config.encode()).hexdigest() == tile["configSourceSha256"],
            "Generated original class inventory differs from the signed config source")
    old_declaration = next(line for line in original_config.splitlines()
                           if line.startswith(f"class {HOUSE_CLASS}: HouseNoDestruct "))
    require(original_config.count(old_declaration) == 1, "The signed Haus Huth class is not unique")
    new_declaration = old_declaration.removesuffix(" };") + "\n        " + sections + "\n    };"
    revised_config = original_config.replace(old_declaration, new_declaration, 1)

    with TemporaryDirectory(prefix=".haus-huth-tile-", dir=target.parent) as temp:
        temporary = Path(temp)
        output = temporary / "diagnostic-tile"
        output.mkdir()
        check_members(tool, old_archive, tile["package"], old, temporary)
        original_cpp = temporary / "original.cpp"
        original_bin = temporary / "original.bin"
        original_cpp.write_bytes(original_config.encode())
        command(tool, "rapify", original_cpp, original_bin)
        require(sha(original_bin) == tile["configSha256"],
                "Recompiled original configuration does not match the signed config.bin")

        compiled = temporary / "compiled"
        command(tool, "unpack", old_archive, compiled)
        # DayZMake writes this marker from the PBO header, outside the member list.
        prefix_marker = compiled / "$PBOPREFIX$"
        if prefix_marker.exists():
            prefix = checked_file(prefix_marker).read_text(encoding="utf-8-sig").strip()
            require(prefix.removeprefix("prefix=").replace("\\", "/").rstrip("/") == PREFIX,
                    "Unpacked namespace marker differs from the verified PBO prefix")
            prefix_marker.unlink()
        require(archive_members(compiled) == old, "Unpacked tile differs from the verified original PBO")
        bounds = odol_bounds(compiled / LEAF)
        require(bounds == odol_bounds(args.model) and list(bounds[2]) == native["center"],
                "Haus Huth native bounds or placement centre changed")
        revised_cpp = output / "config.cpp"
        revised_cpp.write_bytes(revised_config.encode())
        (compiled / "config.bin").unlink()
        command(tool, "rapify", revised_cpp, compiled / "config.bin")
        shutil.copyfile(args.model, compiled / LEAF)
        new = archive_members(compiled)
        changed = {name for name in new if new[name] != old.get(name)}
        require(new.keys() == old.keys() and changed == {"config.bin", LEAF}
                and new[LEAF][0] == native["native_model_sha256"],
                "Expected exactly the Haus Huth ODOL and config.bin member changes")

        archive = output / ARCHIVE
        signature = archive.with_name(f"{ARCHIVE}.{args.public_key.stem}.bisign")
        command(tool, "pack", "-e", "prefix=" + PREFIX.replace("/", "\\"), compiled, archive)
        check_members(tool, archive, tile["package"], new, temporary)
        if subprocess.run([tool, "sign", args.private_key, archive, signature],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
            raise BuildError("Fixture tile signing failed")
        command(tool, "verify", args.public_key, archive, signature)
        shutil.copyfile(args.public_key, output / args.public_key.name)
        member_path = members_file(output, ARCHIVE)
        with member_path.open("x", encoding="utf-8", newline="\n") as stream:
            writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
            writer.writerows((name, checksum, size) for name, (checksum, size) in sorted(new.items()))
        tile["configSourceSha256"] = sha(revised_cpp)
        tile["configSha256"] = new["config.bin"][0]
        models[HOUSE]["mlodSha256"] = source["source_mlod_sha256"]
        models[HOUSE]["odolSha256"] = new[LEAF][0]
        tile["diagnosticDoorDelta"] = {
            "baseCityModelIndexSha256": BASE_INDEX_SHA,
            "nativeDoorProofSha256": sha(args.native_proof),
            "doorSourceProofSha256": sha(source_proof_file),
        }
        index_path = output / "city-model-index.json"
        write_json(index_path, index)
        write_json(output / "proof.json", {
            "format": "berlin-havel26-haus-huth-door-tile-1", "diagnosticOnly": True,
            "nativeGameRun": False, "releaseApproval": False, "tile": TILE,
            "archive": ARCHIVE, "replacementArchiveSha256": sha(archive),
            "baseArchiveSha256": sha(old_archive), "basePackageProofSha256": sha(base_proof),
            "cityModelIndexSha256": sha(index_path),
            "memberInventorySha256": sha(member_path), "signatureSha256": sha(signature),
            "signatureVerifiedWithFixtureKey": True, "publicKeySha256": sha(args.public_key),
            "retainedMemberCount": len(old) - len(changed), "verifiedMemberCount": len(new),
            "changedMembers": {name: {"before": old[name][0], "after": new[name][0]}
                               for name in sorted(changed)},
            "unchangedBakedWrpSha256": BASE_WRP_SHA, "modelBoundsAndCentre": bounds,
            **tile["diagnosticDoorDelta"],
        })
        require_new(target)
        output.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "model", "native_proof", "source", "output"):
        parser.add_argument(name, type=Path)
    for flag in ("dayzmake", "public-key", "private-key"):
        parser.add_argument("--" + flag, type=Path, required=True)
    args = parser.parse_args()
    try:
        stage(args)
    except (BuildError, KeyError, OSError, TypeError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"Stage the isolated Haus Huth tile: {error}\n")
    print(args.output / "proof.json")


if __name__ == "__main__":
    main()
