#!/usr/bin/env python3
"""Verify and install the four Fischer model additions and seven in-place road replacements."""

import argparse
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory

from assemble_staged_city_world import compiler_inputs, copy_tree
from city_shards import ODOL, check_magic, digest
from package_catalog import ROOT, BuildError, model_paths, read_json, require_new, write_json
from stage_avus_native import INPUT_FORMAT
from stage_avus_world_base import replace_native_asset, seal_compiler_seed
from stage_fischerhuettenweg_native import anchored_records


def verified_sources(world, predecessor, compiler_input):
    wrp = world / "berlinfull.wrp"
    world_receipt = world / "verified-world.json"
    edited = read_json(world_receipt)
    scope_file = world / "terrain-equivalence-proof.json"
    scope = read_json(scope_file)
    placed = world / "placed-readback.json"
    readback = read_json(placed)
    authored_file = compiler_input / "compiler-input-proof.json"
    authored = read_json(authored_file)
    seed = predecessor / "compiler-seed"
    seed_receipt = predecessor / "compiler-seed-proof.json"
    seed_proof = read_json(seed_receipt)
    previous_receipt = predecessor / "proof.json"
    previous = read_json(previous_receipt)
    if (edited["format"] != "berlin-charlottenburg-fischerhuettenweg-editable-world-1"
            or digest(wrp) != edited["editableWrpSha256"]
            or readback["wrpProofSha256"] != digest(world_receipt)
            or scope["newEditableWrpSha256"] != edited["editableWrpSha256"]
            or digest(scope_file) != edited["scopedTerrainEquivalenceSha256"]
            or readback["editableWrpSha256"] != edited["editableWrpSha256"]
            or len(readback["actualMlodRoadwayJoins"]) != 30
            or authored["format"] != INPUT_FORMAT or authored["scope"] != "fischerhuettenweg-overlay-only"
            or authored["editableProofSha256"] != edited["earlierFischerSourceProofSha256"]
            or previous["editableWrpSha256"] != edited["sourceWrpSha256"]
            or previous["scope"] != "charlottenburg-native-carriageway-replacement-base"
            or seed_proof["assetBaseProofSha256"] != digest(previous_receipt)
            or seed_proof["compilerSeedInputsSha256"] != digest(seed / "inputs.sha256")):
        raise BuildError("Rebased Fischer WRP, authored models and corrected Charlottenburg seed must match their proofs")

    additions, replacements = edited["addedPlacements"], edited["roadReplacementPlacements"]
    kept = edited["preservedPriorNativeRoadBindings"]
    old_repairs = {name: row["verifiedOdolSha256"] for name, row in previous["carriagewayBindings"].items()}
    if (len(additions) != 4 or len(replacements) != 7 or len(kept) != 25
            or additions.keys() != authored["bridges"].keys() or set(replacements) != set(authored["roads"])
            or not kept.keys().isdisjoint(additions.keys() | replacements.keys())
            or old_repairs != {name: row["nativeOdolSha256"] for name, row in kept.items() if row["kind"] == "carriageway-hold"}
            or any(name not in scope["inheritedNativeRoadWindows"] for name in kept)):
        raise BuildError("Expected four new Fischer models, seven replacement roads, 21 kept sidewalks and four corrected carriageways")

    inventory = world / "world-models.txt"
    if digest(inventory) != edited["worldModelsSha256"] or not additions.keys() | replacements.keys() <= set(model_paths(inventory)):
        raise BuildError("Fischer assets disagree with the rebased model inventory")
    poses = anchored_records(wrp, additions.keys() | replacements.keys() | kept.keys())
    old_inputs = compiler_inputs(seed)
    old_assets = predecessor / "terrain-assets"
    for model, (identifier, coordinates, raw) in poses.items():
        fresh = model in additions
        replaced = model in replacements
        row = additions[model] if fresh else replacements[model] if replaced else kept[model]
        if identifier != row["wrpId"] or tuple(row["storedDayzXYZ"]) != coordinates:
            raise BuildError(f"Changed placed model in the rebased Fischer WRP: {model}")
        local = Path("project", model)
        packaged = old_assets / Path(model).relative_to(ROOT)
        if fresh:
            parent_row = authored["bridgeAnchors"][model]
            if (parent_row["storedDayzXYZ"] != list(coordinates) or local in old_inputs
                    or (seed / local).exists() or packaged.exists()):
                raise BuildError(f"Expected a new Fischer bridge at its original physical anchor: {model}")
        else:
            record_hash = row["originalWrpRecordSha256"]
            old_sha = old_inputs[local]
            if (sha256(raw).hexdigest() != record_hash or digest(seed / local) != old_sha or digest(packaged) != old_sha):
                raise BuildError(f"Original WRP record or previously verified asset changed: {model}")
            if replaced:
                common = authored["roadAnchorsPreservedByteForByte"][model]
                if common["storedDayzXYZ"] != list(coordinates) or common["wrpId"] != identifier:
                    raise BuildError(f"The seven compiler replacements have a changed anchor: {model}")
            elif row["nativeOdolSha256"] != old_sha:
                raise BuildError(f"The retained repair is not the verified seed and terrain asset: {model}")
    model_sources = {**{model: row["mlodSha256"] for model, row in additions.items()}, **edited["roadAssetHashes"]}
    if model_sources.keys() != additions.keys() | replacements.keys():
        raise BuildError("Unexpected Fischer MLOD set")
    for model, mlod in model_sources.items():
        group = "bridges" if model in additions else "roads"
        local = Path("project", model)
        copied = world / "source-models" / model
        compiler_source = compiler_input / group / local
        check_magic(copied, b"MLOD")
        if digest(copied) != mlod or digest(compiler_source) != mlod:
            raise BuildError(f"Changed sealed Fischer MLOD: {model}")
    proof = {
        "format": "berlin-fischerhuettenweg-rebased-source-and-seed-1",
        "rebasedEditableWrpSha256": edited["editableWrpSha256"], "ancestorEditableWrpSha256": edited["sourceWrpSha256"],
        "worldProofSha256": digest(world_receipt), "independentPlacedMlodReadbackSha256": digest(placed),
        "scopedTerrainEquivalenceSha256": edited["scopedTerrainEquivalenceSha256"],
        "verifiedPreviousAssetBaseSha256": digest(previous_receipt), "verifiedPreviousCompilerSeedSha256": digest(seed_receipt),
        "fischerCompilerInputProofSha256": digest(authored_file),
        "addedModels": {name: {**row, "mlodSha256": model_sources[name]} for name, row in additions.items()},
        "replacementModels": {name: {**row, "mlodSha256": model_sources[name],
                                     "previousOdolSha256": old_inputs[Path("project", name)]}
                              for name, row in replacements.items()},
        "retainedNativeRoadBindings": kept,
    }
    return proof, authored, previous


def prepare(args):
    require_new(args.output)
    gate, _, _ = verified_sources(args.world, args.predecessor, args.compiler_input)
    with TemporaryDirectory(prefix="fischerhuettenweg-source-", dir=args.output.parent) as temp:
        evidence = Path(temp, args.output.name)
        write_json(evidence, gate)
        require_new(args.output)
        evidence.rename(args.output)
    print("Verified the rebased WRP, four model additions, seven replacements and 25 carried native road assets.")


def verified_native(native, gate, authored):
    native_file = native / "proof.json"
    evidence = read_json(native_file)
    bridges, roads = evidence["bridges"], evidence["roads"]
    if (evidence["format"] != "berlin-avus-native-asset-overlay-1"
            or evidence["compilerInputProofSha256"] != gate["fischerCompilerInputProofSha256"]
            or evidence["editableWrpSha256"] != authored["editableWrpSha256"]
            or bridges.keys() != gate["addedModels"].keys() or roads.keys() != gate["replacementModels"].keys()):
        raise BuildError("Native outputs do not match the independently verified Fischer inputs")
    for name, row in bridges.items():
        lods = {lod["resolution"]: lod["faces"] for lod in row["physicsLods"]}
        if (row["status"] != "verified" or row["verification"] != "bridge_odol_exact_physics_v1"
                or row["model"] != Path(name).stem or row["modelCenter"] != [0, 0, 0]
                or not all(lods.get(lod, 0) > 0 for lod in ("Geometry", "Roadway", "View Geometry", "Fire Geometry"))):
            raise BuildError(f"Missing native bridge physics proof: {name}")
    for name, row in roads.items():
        expected = gate["replacementModels"][name]
        if (row["model"] != name or row["modelCenter"] != [0, 0, 0] or row["geometryFaces"] != 0
                or not (row["resolution0Faces"] == row["roadwayFaces"] > 0)
                or row["dayzXYZ"] != expected["storedDayzXYZ"]):
            raise BuildError(f"Missing native road geometry or anchor proof: {name}")
    authored_models = {**gate["addedModels"], **gate["replacementModels"]}
    for name, row in {**bridges, **roads}.items():
        path = native / "assets" / name
        check_magic(path, ODOL)
        if digest(path) != row["odolSha256"] or row["mlodSha256"] != authored_models[name]["mlodSha256"]:
            raise BuildError(f"Compiled ODOL no longer matches the exact authored source: {name}")
    return bridges, roads


def bind(args):
    target = args.output.resolve()
    require_new(target)
    gate, authored, predecessor = verified_sources(args.world, args.predecessor, args.compiler_input)
    if read_json(args.source_proof) != gate:
        raise BuildError("Changed Fischer source or predecessor after staging")
    bridges, roads = verified_native(args.native, gate, authored)
    predecessor_seed = args.predecessor / "compiler-seed"
    with TemporaryDirectory(prefix="fischerhuettenweg-world-base-", dir=target.parent) as temp:
        directory = Path(temp, "base")
        directory.mkdir()
        compiler = directory / "compiler-seed"
        compiler.mkdir()
        terrain = directory / "terrain-assets"
        for folder in ("Binarize", "compat", "project"):
            copy_tree(predecessor_seed / folder, compiler / folder)
        copy_tree(args.predecessor / "terrain-assets", terrain)
        added = {name: row["odolSha256"] for name, row in bridges.items()}
        patched = {name: row["odolSha256"] for name, row in roads.items()}
        for name, new_sha in added.items():
            path = Path(name)
            for dest in (compiler / "project" / path, terrain / path.relative_to(ROOT)):
                require_new(dest)
                if dest.parent.resolve() != dest.parent:
                    raise BuildError(f"Linked native bridge destination: {dest}")
                dest.parent.mkdir(parents=True, exist_ok=True)
                copyfile(args.native / "assets" / path, dest)
                if digest(dest) != new_sha:
                    raise BuildError(f"Compiled bridge changed during staging: {name}")
        for name, new_sha in patched.items():
            replace_native_asset(compiler, terrain, name, args.native / "assets" / name,
                                 gate["replacementModels"][name]["previousOdolSha256"], new_sha)
        pins = seal_compiler_seed(predecessor_seed, compiler, target / "compiler-seed", added, patched)
        proof = directory / "proof.json"
        write_json(proof, {**predecessor, **pins, "scope": "charlottenburg-with-native-fischerhuettenweg",
                           "editableWrpSha256": gate["rebasedEditableWrpSha256"],
                           "fischerRebasedSourceAndSeedProofSha256": digest(args.source_proof),
                           "fischerVerifiedNativeAssetsProofSha256": digest(args.native / "proof.json"),
                           "addedFischerModels": added, "replacedFischerRoadModels": patched,
                           "scopedTerrainEquivalenceSha256": gate["scopedTerrainEquivalenceSha256"]})
        write_json(directory / "compiler-seed-proof.json",
                   {**pins, "format": "berlin-relocated-verified-compiler-seed-1", "assetBaseProofSha256": digest(proof)})
        require_new(target)
        directory.rename(target)
    print("Sealed four bridge additions and seven road replacements for a separate native world build.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action, handler in (("prepare", prepare), ("bind", bind)):
        command = commands.add_parser(action)
        for field in ("world", "predecessor", "compiler-input", "output"):
            command.add_argument("--" + field, type=lambda value: Path(value).resolve(), required=True)
        if action == "bind":
            for field in ("native", "source-proof"):
                command.add_argument("--" + field, type=lambda value: Path(value).resolve(), required=True)
        command.set_defaults(handler=handler)
    args = parser.parse_args()
    try:
        args.handler(args)
    except (BuildError, KeyError, OSError, TypeError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Fischerhüttenweg world base: {error}\n")


if __name__ == "__main__":
    main()
