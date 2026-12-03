#!/usr/bin/env python3
"""Bind physics-verified AVUS models to a descendant editable Berlin world."""

import argparse
from mmap import ACCESS_READ, mmap
from pathlib import Path
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory

from assemble_staged_city_world import copy_tree
from city_shards import ODOL, check_magic, digest
from package_catalog import ROOT, BuildError, model_reference, read_json, require_new, write_json
from stage_avus_native import checked_world
from verify_city_wrp import objects, prefix_end


def retained_placements(source, candidate, placements):
    expected = {row["wrpId"]: model for model, row in placements.items()}
    if len(expected) != len(placements):
        raise BuildError("Duplicate AVUS source placement ID")
    with (source.open("rb") as source_file, candidate.open("rb") as candidate_file,
          mmap(source_file.fileno(), 0, access=ACCESS_READ) as base,
          mmap(candidate_file.fileno(), 0, access=ACCESS_READ) as final,
          memoryview(base) as before, memoryview(final) as after):
        start = prefix_end(base)
        if prefix_end(final) != start or before[:start] != after[:start]:
            raise BuildError("Candidate terrain and material bytes differ from the verified AVUS world")
        def find(data):
            found = {}
            for identifier, model, _, raw in objects(data, start):
                if identifier in expected:
                    if identifier in found or expected[identifier] != model:
                        raise BuildError(f"Changed or repeated AVUS placement {identifier}")
                    found[identifier] = bytes(raw)
                elif model in placements:
                    raise BuildError(f"Unverified reference to native AVUS model {model}")
            return found
        original, restaged = find(base), find(final)
    if original.keys() != expected.keys() or original != restaged:
        raise BuildError("Candidate did not keep every AVUS source placement byte for byte")


def stage(args):
    result = args.output.resolve()
    require_new(result)
    avus = checked_world(args.avus)
    placements = avus["addedPlacements"]
    receipt = args.native / "proof.json"
    native = read_json(receipt)
    if (native["format"] != "berlin-avus-native-asset-overlay-1"
            or native["editableWrpSha256"] != avus["editableWrpSha256"]
            or native["roads"].keys() & native["bridges"].keys()):
        raise BuildError("Native asset proof does not match the editable AVUS world")
    assets = {**native["roads"], **native["bridges"]}
    if assets.keys() != placements.keys():
        raise BuildError("Native and editable AVUS model sets differ")
    retained_placements(args.avus / "berlinfull.wrp", args.candidate, placements)

    with TemporaryDirectory(prefix="berlin-world-avus-base-", dir=result.parent) as temp:
        stage = Path(temp) / "base"
        stage.mkdir()
        compiler = stage / "compiler-seed"
        compiler.mkdir()
        for folder in ("Binarize", "compat", "project"):
            copy_tree(args.compiler / folder, compiler / folder)
        terrain = stage / "terrain-assets"
        copy_tree(args.terrain, terrain)
        for key, row in sorted(assets.items()):
            if model_reference(key) != key or placements[key]["mlodSha256"] != row["mlodSha256"]:
                raise BuildError(f"Authored AVUS model differs: {key}")
            path = Path(key)
            source = args.native / "assets" / path
            check_magic(source, ODOL)
            if digest(source) != row["odolSha256"]:
                raise BuildError(f"Verified native AVUS model differs: {key}")
            for target in (compiler / "project" / path, terrain / path.relative_to(ROOT)):
                require_new(target)
                if target.parent.resolve() != target.parent:
                    raise BuildError(f"Linked native asset destination: {target.parent}")
                target.parent.mkdir(parents=True, exist_ok=True)
                copyfile(source, target)
                if digest(target) != row["odolSha256"]:
                    raise BuildError(f"Native asset changed during staging: {target}")
        write_json(stage / "proof.json", {
            "format": "berlin-world-avus-native-asset-base-1",
            "editableWrpSha256": digest(args.candidate),
            "avusEditableWrpSha256": avus["editableWrpSha256"],
            "nativeAssetProofSha256": digest(receipt),
            "preservedAvusPlacements": len(placements),
            "nativeRoadModels": len(native["roads"]), "nativeBridgeModels": len(native["bridges"]),
        })
        require_new(result)
        stage.rename(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("avus", "candidate", "native", "compiler", "terrain", "output"):
        parser.add_argument("--" + field, type=Path, required=True)
    args = parser.parse_args()
    try:
        stage(args)
    except (BuildError, KeyError, OSError, TypeError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"AVUS native world base: {error}\n")


if __name__ == "__main__":
    main()
