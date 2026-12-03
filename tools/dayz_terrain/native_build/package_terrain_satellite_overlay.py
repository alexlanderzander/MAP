#!/usr/bin/env python3
"""Sign a local Berlin terrain variant with verified Stage0 texture replacements."""

import argparse
import csv
from mmap import ACCESS_READ, mmap
from pathlib import Path
import re
import sqlite3
import subprocess
from tempfile import TemporaryDirectory

from assemble_staged_city_world import copy_tree
from package_catalog import (
    BuildError, MANIFEST, ROOT, TERRAIN, canonical, checked_file, checked_signing_keys, members_file, pack,
    read_json, require_new, write_json,
)
from package_wannsee_water_world import catalog_members
from stage_reviewed_city_world import require, sha


LAYER_PATH = Path("data/layers")
SATELLITE = re.compile(r"S_[0-9]{3}_[0-9]{3}_lco\.paa")
MATERIAL = re.compile(rb"P_[0-9]{3}-[0-9]{3}_[A-Z0-9_]+\.rvmat", re.I)


def verified_layer_members(native_tiles, proof, wrp, members):
    affected = proof["affected"]
    require(proof["format"] == "berlin-terrain-builder-satellite-local-replacement-1"
            and proof["satellitePaaGrid"] == 1024
            and affected and {path.name for path in native_tiles.iterdir()} == set(affected),
            "Expected the exact verified Stage0 replacement set")
    with checked_file(wrp).open("rb") as file, mmap(file.fileno(), 0, access=ACCESS_READ) as data:
        require(data[:4] == b"OPRW", "Expected a native Berlin terrain")
        used = {match.group(0).decode("ascii").casefold() for match in MATERIAL.finditer(data)}
    changed = {}
    for name, row in affected.items():
        require(SATELLITE.fullmatch(name) is not None, f"Unexpected satellite layer name: {name}")
        path = canonical((LAYER_PATH / name).as_posix())
        source = checked_file(native_tiles / name)
        tile_id = name[2:9].replace("_", "-")
        material_paths = {canonical((LAYER_PATH / value).as_posix()) for value in row["materials"]}
        unchanged = {canonical((LAYER_PATH / value).as_posix()): digest
                     for value, digest in row["unchangedAssetSha256"].items()}
        require(path in members and members[path][0] == row["originalPaaSha256"]
                and sha(source) == row["replacementPaaSha256"] != row["originalPaaSha256"]
                and row["mask"] == "M_" + name[2:]
                and all(Path(value).name.startswith(f"p_{tile_id}_") for value in material_paths)
                and material_paths and {Path(value).name for value in material_paths} <= used
                and set(unchanged) == material_paths | {canonical((LAYER_PATH / row["mask"]).as_posix())}
                and all(members.get(asset, (None,))[0] == digest for asset, digest in unchanged.items())
                and [item["size"] for item in row["mipChecks"]] == [[size, size] for size in (
                    1024, 512, 256, 128, 64, 32, 16, 8, 4,
                )], f"The compiled terrain or PAA verification differs for {name}")
        with source.open("rb") as stream:
            require(stream.read(2) == b"\x01\xff", f"Expected a native DXT1 PAA: {name}")
        changed[path] = source, row["replacementPaaSha256"]
    return changed


def update_terrain_payload(terrain, catalog, manifest, original_members, changed):
    layers = terrain / LAYER_PATH
    require(not any(path.is_symlink() for path in (terrain, terrain / "data", layers)), "Linked native terrain layer directory")
    entries = list(layers.iterdir())
    current = {item.name.casefold(): item for item in entries}
    require(len(current) == len(entries), "Ambiguous native terrain layer filename casing")
    new_members = dict(original_members)
    for member, (source, checksum) in changed.items():
        destination = checked_file(current[Path(member).name])
        require(sha(destination) == original_members[member][0], f"Parent payload changed for {member}")
        destination.unlink()
        copy_tree(source, destination)
        require(sha(destination) == checksum, f"Modified replacement layer {member}")
        new_members[member] = checksum, destination.stat().st_size
    listing = members_file(catalog, TERRAIN)
    listing.unlink()
    with listing.open("x", newline="", encoding="utf-8") as file:
        csv.writer(file, delimiter="\t", lineterminator="\n").writerows(
            (member, checksum, size) for member, (checksum, size) in sorted(new_members.items())
        )
    terrain_package = next(row for row in manifest["packages"] if row["archive"] == TERRAIN)
    terrain_package["files_sha256"] = sha(listing)
    (catalog / MANIFEST).unlink()
    write_json(catalog / MANIFEST, manifest)


def package(parent, overlay, dayzmake, private_key, public_key, target):
    require_new(target)
    require(not any(target.is_relative_to(path) for path in (parent, overlay)), "Use a new local package directory")
    checked_signing_keys(private_key, public_key)
    receipt = parent / "package-proof.json"
    previous = read_json(receipt)
    proof_file = overlay / "native-overlay-proof.json"
    proof = read_json(proof_file)
    released = parent / "release" / "@BerlinFull"
    original_catalog = parent / "catalog"
    original_terrain = parent / "compiled" / "terrain"
    wrp = original_terrain / "berlinfull.wrp"
    require(previous["diagnosticOnly"] is True and previous["releaseApproval"] is False
            and previous["catalog_sha256"] == sha(original_catalog / MANIFEST)
            and previous["wrp_sha256"] == sha(wrp)
            and sha(public_key) == sha(released / "keys" / public_key.name.lower()),
            "The native map and local fixture key must match the verified package parent")
    manifest = read_json(original_catalog / MANIFEST)
    terrain_package = next(row for row in manifest["packages"] if row["archive"] == TERRAIN)
    require(terrain_package["files_sha256"] == sha(members_file(original_catalog, TERRAIN)), "Changed parent terrain inventory")
    originals = catalog_members(original_catalog, TERRAIN)
    changed = verified_layer_members(overlay / "native-overlay" / ROOT / LAYER_PATH, proof, wrp, originals)
    reuse = {name: released / "addons" / name for name in previous["archives_sha256"] if name != TERRAIN}
    with TemporaryDirectory(prefix="berlin-satellite-package-", dir=target.parent) as temp:
        output = Path(temp) / "build"
        terrain = output / "compiled" / "terrain"
        terrain.parent.mkdir(parents=True)
        catalog = output / "catalog"
        copy_tree(original_terrain, terrain)
        copy_tree(original_catalog, catalog)
        update_terrain_payload(terrain, catalog, manifest, originals, changed)
        report = pack(catalog, terrain.parent, private_key, public_key, released / "mod.cpp",
                      output / "release" / "@BerlinFull", dayzmake, reuse=reuse)
        require(report["wrp_sha256"] == previous["wrp_sha256"]
                and report["native_model_count"] == previous["native_model_count"]
                and report["archives_sha256"][TERRAIN] != previous["archives_sha256"][TERRAIN]
                and {name: digest for name, digest in report["archives_sha256"].items() if name != TERRAIN}
                == {name: digest for name, digest in previous["archives_sha256"].items() if name != TERRAIN},
                "Only the terrain PBO hash may change")
        write_json(output / "package-proof.json", {
            **previous, **report, "parentPackageProofSha256": sha(receipt), "satelliteOverlayProofSha256": sha(proof_file),
            "changedSatelliteMembers": {name: {"before": originals[name][0], "after": checksum}
                                        for name, (_, checksum) in changed.items()},
            "nativeRenderingAcceptancePending": True,
        })
        require_new(target)
        output.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("parent", "overlay", "dayzmake", "private-key", "public-key", "output"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    args = parser.parse_args()
    try:
        package(args.parent, args.overlay, args.dayzmake, args.private_key, args.public_key, args.output)
    except (BuildError, KeyError, TypeError, ValueError, OSError, StopIteration, sqlite3.Error, subprocess.SubprocessError) as error:
        parser.exit(1, f"Cannot package Berlin satellite overlay: {error}\n")
    print(args.output / "package-proof.json")


if __name__ == "__main__":
    main()
