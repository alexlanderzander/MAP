#!/usr/bin/env python3
"""Bind physics-verified AVUS models to a descendant editable Berlin world."""

import argparse
from mmap import ACCESS_READ, mmap
from pathlib import Path
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory

from assemble_staged_city_world import copy_tree
from city_shards import ODOL, SHA_ROW, check_magic, digest, read_compiler_receipt
from package_catalog import ROOT, BuildError, model_reference, read_json, require_new, write_json
from stage_avus_native import checked_world
from verify_city_wrp import objects, prefix_end


def seal_compiler_seed(previous, compiler, published, additions, replacements, retirements=None):
    previous = previous.resolve(strict=True)
    origin = previous / "inputs.sha256"
    inputs = {}
    for line in origin.read_text(encoding="utf-8").splitlines():
        match = SHA_ROW.fullmatch(line)
        if match is None:
            raise BuildError(f"Invalid inherited compiler checksum: {origin}")
        checksum, name = match.groups()
        path = Path(name).relative_to(previous)
        if (not path.parts or path.parts[0] not in {"Binarize", "compat", "project"}
                or ".." in path.parts or path in inputs):
            raise BuildError(f"Invalid or repeated compiler pin: {name}")
        inputs[path] = checksum
    new = {Path("project") / model_reference(path): value for path, value in additions.items()}
    patches = {Path("project") / model_reference(path): value for path, value in replacements.items()}
    retired = {Path("project") / model_reference(path): value for path, value in (retirements or {}).items()}
    if (not inputs or inputs.keys() & new.keys() or not patches.keys() <= inputs.keys()
            or patches.keys() & retired.keys()
            or any(inputs.get(path) != value or (compiler / path).exists() or (compiler / path).is_symlink()
                   for path, value in retired.items())):
        raise BuildError("Compiler overlay must distinguish asset additions, pinned replacements and removed inputs")
    for path in retired:
        del inputs[path]
    inputs.update(new)
    inputs.update(patches)
    pins = sorted(inputs.items())
    current = "".join(f"{checksum}  {compiler / path}\n" for path, checksum in pins)
    subprocess.run(["sha256sum", "--strict", "--quiet", "-c", "-"], input=current, text=True, check=True)
    manifest = compiler / "inputs.sha256"
    with manifest.open("x", encoding="utf-8") as file:
        for path, checksum in pins:
            file.write(f"{checksum}  {published / path}\n")
    return {"compilerSeedInputsSha256": digest(manifest), "previousCompilerInputsSha256": digest(origin),
            "compilerSeedInputCount": len(pins)}


def retained_placements(source, candidate, placements):
    expected = {row["wrpId"]: model for model, row in placements.items()}
    if len(expected) != len(placements):
        raise BuildError("Duplicate source placement ID")
    with (source.open("rb") as source_file, candidate.open("rb") as candidate_file,
          mmap(source_file.fileno(), 0, access=ACCESS_READ) as base,
          mmap(candidate_file.fileno(), 0, access=ACCESS_READ) as final,
          memoryview(base) as before, memoryview(final) as after):
        start = prefix_end(base)
        if prefix_end(final) != start or before[:start] != after[:start]:
            raise BuildError("Candidate terrain and material bytes differ from the verified source world")
        def find(data):
            found = {}
            for identifier, model, _, raw in objects(data, start):
                if identifier in expected:
                    if identifier in found or expected[identifier] != model:
                        raise BuildError(f"Changed or repeated source placement {identifier}")
                    found[identifier] = bytes(raw)
                elif model in placements:
                    raise BuildError(f"Unverified reference to native model {model}")
            return found
        original, restaged = find(base), find(final)
    if original.keys() != expected.keys() or original != restaged:
        raise BuildError("Candidate did not keep every source placement byte for byte")


def native_asset_paths(compiler, terrain, path):
    relative = Path(model_reference(path))
    return compiler / "project" / relative, terrain / relative.relative_to(ROOT)


def add_native_asset(compiler, terrain, path, compiled, new_sha):
    check_magic(compiled, ODOL)
    if digest(compiled) != new_sha:
        raise BuildError(f"Changed verified native addition: {path}")
    for target in native_asset_paths(compiler, terrain, path):
        require_new(target)
        if target.parent.resolve() != target.parent:
            raise BuildError(f"Linked native asset destination: {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        copyfile(compiled, target)
        if digest(target) != new_sha:
            raise BuildError(f"Native asset changed during staging: {target}")


def checked_asset_destinations(compiler, terrain, path, old_sha):
    destinations = native_asset_paths(compiler, terrain, path)
    for target in destinations:
        if target.resolve() != target or digest(target) != old_sha:
            raise BuildError(f"Stale or linked base asset: {target}")
    return destinations


def retire_native_asset(compiler, terrain, path, old_sha):
    for target in checked_asset_destinations(compiler, terrain, path, old_sha):
        target.unlink()


def replace_native_asset(compiler, terrain, path, compiled, old_sha, new_sha):
    check_magic(compiled, ODOL)
    if digest(compiled) != new_sha:
        raise BuildError(f"Changed verified native replacement: {path}")
    for target in checked_asset_destinations(compiler, terrain, path, old_sha):
        with TemporaryDirectory(prefix="verified-road-replacement-", dir=target.parent) as temp:
            staged = Path(temp, target.name)
            copyfile(compiled, staged)
            if digest(staged) != new_sha:
                raise BuildError(f"Native asset changed during staging: {target}")
            staged.replace(target)


def stage_sidewalks(args, compiler, terrain):
    root = args.sidewalk.resolve(strict=True)
    source = read_json(root / "source-verified/proof.json")
    source_wrp = args.sidewalk_world
    native_path = root / "native-proof.json"
    native = read_json(native_path)
    build = root / "compile-input"
    compiler_receipt = read_compiler_receipt(build, shared=True)
    manifest = build / "src/manifest.json"
    authored = {row["model"]: row for row in read_json(manifest)["tiles"]}
    models = {row["model"]: row for row in native["models"]}
    if (source["format"] != "berlin-sidewalk-footprint-source-repair-1"
            or native["format"] != "berlin-street-native-odol-1"
            or native["status"] != "verified_exact_native_road_models"
            or source["editableWrpSha256"] != digest(source_wrp)
            or native["sourceManifestSha256"] != digest(manifest)
            or native["compilerInputsSha256"] != compiler_receipt.input_sha
            or native["compilerOutputsSha256"] != compiler_receipt.output_sha
            or authored.keys() != source["roads"].keys() or models.keys() != authored.keys()):
        raise BuildError("Native sidewalks do not match the reviewed building footprint repair")
    retained_placements(source_wrp, args.candidate, source["roads"])
    for path, model in models.items():
        if (model_reference(path) != path or not path.startswith(ROOT + "/models/streets/berlin_road_sidewalk_")
                or authored[path]["sha256"] != model["mlodSha256"]
                or authored[path]["sourceMeshSha256"] != source["meshSha256"]):
            raise BuildError(f"Native sidewalk does not preserve the approved source: {path}")
        relative = Path(path)
        compiled = build / "output" / relative.name
        if compiler_receipt.outputs.get(compiled) != model["odolSha256"]:
            raise BuildError(f"Changed verified native sidewalk: {path}")
        old_sha = digest(compiler / "project" / relative)
        replace_native_asset(compiler, terrain, path, compiled, old_sha, model["odolSha256"])
    return ({"replacedSidewalkModels": len(models), "nativeSidewalkProofSha256": digest(native_path)},
            {path: model["odolSha256"] for path, model in models.items()})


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
            add_native_asset(compiler, terrain, key, args.native / "assets" / key, row["odolSha256"])
        sidewalks, replacements = stage_sidewalks(args, compiler, terrain) if args.sidewalk else ({}, {})
        compiler_pins = seal_compiler_seed(args.compiler, compiler, result / "compiler-seed",
                                           {path: row["odolSha256"] for path, row in assets.items()}, replacements)
        write_json(stage / "proof.json", {
            "format": "berlin-world-avus-native-asset-base-1",
            "editableWrpSha256": digest(args.candidate),
            "avusEditableWrpSha256": avus["editableWrpSha256"],
            "nativeAssetProofSha256": digest(receipt),
            "preservedAvusPlacements": len(placements),
            "nativeRoadModels": len(native["roads"]), "nativeBridgeModels": len(native["bridges"]),
            **sidewalks,
            **compiler_pins,
        })
        require_new(result)
        stage.rename(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("avus", "candidate", "native", "compiler", "terrain", "output"):
        parser.add_argument("--" + field, type=Path, required=True)
    parser.add_argument("--sidewalk", type=Path)
    parser.add_argument("--sidewalk-world", type=Path)
    args = parser.parse_args()
    if (args.sidewalk is None) != (args.sidewalk_world is None):
        parser.error("--sidewalk and --sidewalk-world are required together")
    try:
        stage(args)
    except (BuildError, KeyError, OSError, TypeError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"AVUS native world base: {error}\n")


if __name__ == "__main__":
    main()
