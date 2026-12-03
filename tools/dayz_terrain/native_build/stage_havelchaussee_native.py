#!/usr/bin/env python3
"""Stage and bind the independently verified Havelchaussee asset overlay."""

import argparse
from hashlib import sha256
from pathlib import Path
from struct import pack
import subprocess
from tempfile import TemporaryDirectory

from assemble_staged_city_world import compiler_inputs, copy_tree
from city_shards import digest
from package_catalog import BuildError, model_paths, model_reference, read_json, require_new, write_json
from stage_avus_native import INPUT_FORMAT, relocate_pins, stage_bridges, verified_overlay
from stage_avus_world_base import (
    add_native_asset, checked_asset_destinations, native_asset_paths, replace_native_asset,
    retire_native_asset, seal_compiler_seed,
)
from stage_fischerhuettenweg_native import anchored_records
from stage_road_group import stage as stage_roads


WORLD_FORMAT = "berlin-charlottenburg-havelchaussee-editable-world-1"
BLOCK = "r0016-c0010"
SCOPE = "havelchaussee-overlay-only"


def xyz(values):
    return pack("<3f", *values)


def verified_world(world, previous_world, predecessor):
    proof_file = world / "verified-world.json"
    placed = world / "placed-readback.json"
    inventory = world / "world-models.txt"
    proof, readback = read_json(proof_file), read_json(placed)
    previous_receipt = predecessor / "proof.json"
    previous = read_json(previous_receipt)
    inherited = read_json(predecessor / "compiler-seed-proof.json")
    compiler, terrain = predecessor / "compiler-seed", predecessor / "terrain-assets"
    if (proof["format"] != WORLD_FORMAT or proof["world"] != "berlinfull"
            or proof["editableWrpSha256"] != digest(world / "berlinfull.wrp")
            or proof["sourceWrpSha256"] != digest(previous_world / "berlinfull.wrp")
            or previous["editableWrpSha256"] != proof["sourceWrpSha256"]
            or previous["scope"] != "charlottenburg-with-native-fischerhuettenweg"
            or inherited["assetBaseProofSha256"] != digest(previous_receipt)
            or inherited["compilerSeedInputsSha256"] != digest(compiler / "inputs.sha256")
            or readback["wrpProofSha256"] != digest(proof_file)
            or readback["editableWrpSha256"] != proof["editableWrpSha256"]
            or proof["worldModelsSha256"] != digest(inventory)):
        raise BuildError("Havelchaussee WRP or its verified Fischer predecessor changed")

    additions = proof["havelchausseeAddedPlacements"]
    replacements = proof["havelchausseeRoadReplacementPlacements"]
    retired_rows = proof["havelchausseeRetiredOrdinaryRoadObjects"]
    retired = {row["path"]: row for row in retired_rows}
    present = additions.keys() | replacements.keys()
    model_set = set(model_paths(inventory))
    if (len(additions) != 4 or len(replacements) != 5 or len(retired_rows) != 2 or len(retired) != 2
            or len(present) != 9 or not present <= model_set or retired.keys() & model_set
            or any(model_reference(name) != name for name in present | retired.keys())):
        raise BuildError("Expected four Havelchaussee additions, five retained aliases and two removed aliases")

    old_records = anchored_records(previous_world / "berlinfull.wrp", replacements.keys() | retired.keys())
    new_records = anchored_records(world / "berlinfull.wrp", present)
    pins = compiler_inputs(compiler)
    for model, (identifier, pose, raw) in new_records.items():
        fresh = model in additions
        row = additions[model] if fresh else replacements[model]
        record_checksum = row["rawRecordSha256"] if fresh else row["originalWrpRecordSha256"]
        if (identifier != row["wrpId"] or xyz(pose) != xyz(row["storedDayzXYZ"])
                or sha256(raw).hexdigest() != record_checksum):
            raise BuildError(f"Havelchaussee placement changed: {model}")
        if model in replacements and old_records[model][2] != raw:
            raise BuildError(f"Ordinary road placement was not preserved: {model}")
        if model in additions and any(path.exists() or path.is_symlink()
                                      for path in native_asset_paths(compiler, terrain, model)):
            raise BuildError(f"New Havelchaussee source would replace an existing asset: {model}")
        if digest(world / "source-models" / model) != row["mlodSha256"]:
            raise BuildError(f"Changed Havelchaussee MLOD: {model}")
    for model, row in (replacements | retired).items():
        local = Path("project", model)
        checksum = row["previousOdolSha256"]
        identifier, pose, raw = old_records[model]
        if (pins.get(local) != checksum or identifier != row["wrpId"] or xyz(pose) != xyz(row["storedDayzXYZ"])
                or sha256(raw).hexdigest() != row["originalWrpRecordSha256"]):
            raise BuildError(f"Havelchaussee input differs from verified Fischer ODOL: {model}")
        checked_asset_destinations(compiler, terrain, model, checksum)
    return proof, previous, old_records


def source_manifests(args, proof, old_records):
    proofs = {"CrossingReadback": args.crossing / "independent-proof.json",
              "TieReadback": args.tie / "independent-anchor-proof.json",
              "HeightPatch": args.crossing / "terrain-height-patch.json",
              "RoadSourceProof": args.roads / "proof.json",
              "RoadMlodManifest": args.roads / "mlod" / "manifest.json"}
    for kind, path in proofs.items():
        if digest(path) != proof[f"havelchaussee{kind}Sha256"]:
            raise BuildError(f"Havelchaussee source differs from the editable proof: {path}")
    road_proof = read_json(proofs["RoadSourceProof"])
    roads = read_json(proofs["RoadMlodManifest"])
    tiles = {row["model"]: row for row in roads["tiles"]}
    replacements = proof["havelchausseeRoadReplacementPlacements"]
    retirements = {row["path"]: row for row in proof["havelchausseeRetiredOrdinaryRoadObjects"]}
    surveyed_roads = {row["model"] for row in road_proof["replacements"]}
    if (road_proof["baselineWrpSha256"] != proof["sourceWrpSha256"] or road_proof["nativeBlock"] != BLOCK
            or road_proof["newModelReadbackManifestSha256"] != digest(proofs["RoadMlodManifest"])
            or road_proof["tiesIndependentReadbackSha256"] != digest(proofs["TieReadback"])
            or not roads["sourceManifestSha256"] == road_proof["meshSha256"] == digest(args.roads / "mesh.json")
            or len(roads["tiles"]) != len(tiles) or tiles.keys() != replacements.keys()
            or len(road_proof["replacements"]) != len(surveyed_roads) or surveyed_roads != replacements.keys()
            or {row["model"] for row in road_proof["retirements"]} != retirements.keys()):
        raise BuildError("Road source does not match the reviewed Havelchaussee survey")
    for row in road_proof["replacements"]:
        model = row["model"]
        tile, placement = tiles[model], replacements[model]
        if (row["id"] != placement["wrpId"] or xyz(row["dayzXYZ"]) != xyz(tile["dayzXYZ"])
                or not tile["sha256"] == placement["mlodSha256"] == row["replacementMlodSha256"]
                or row["odolSha256"] != placement["previousOdolSha256"]
                or row["mlodSha256"] != placement["previousMlodSha256"]):
            raise BuildError(f"Havelchaussee road survey or source changed: {model}")
    for row in road_proof["retirements"]:
        model = row["model"]
        identifier, pose, _ = old_records[model]
        if (row["id"] != identifier or xyz(row["dayzXYZ"]) != xyz(pose)
                or row["odolSha256"] != retirements[model]["previousOdolSha256"]
                or row["mlodSha256"] != retirements[model]["previousMlodSha256"]):
            raise BuildError(f"Unexpected old WRP record for retired asset: {model}")

    crossing, ties = read_json(proofs["CrossingReadback"]), read_json(proofs["TieReadback"])
    groups = {f"{layer}-mlod": args.crossing / f"{layer}-mlod" for layer in ("highway", "lower", "railway")}
    hashes = {f"{layer}-mlod": row["mlodManifestSha256"] for layer, row in crossing["models"].items()}
    groups["ties-mlod"] = args.tie / "mlod"
    hashes["ties-mlod"] = ties["tiesMlodManifestSha256"]
    if groups.keys() != hashes.keys() or any(digest(path / "manifest.json") != hashes[name] for name, path in groups.items()):
        raise BuildError("Bridge source manifests differ from the independently read models")
    return groups


def prepare(args):
    require_new(args.output)
    proof, _, old_records = verified_world(args.world, args.previous_world, args.predecessor)
    groups = source_manifests(args, proof, old_records)
    seed = args.predecessor / "compiler-seed"
    with TemporaryDirectory(prefix="havelchaussee-native-input-", dir=args.output.parent) as temp:
        stage, block = Path(temp, "build"), Path(temp, BLOCK)
        stage.mkdir()
        copy_tree(args.roads / "mlod", block)
        stage_roads(seed, stage / "roads", [block])
        bridge_sources = {"addedPlacements": proof["havelchausseeAddedPlacements"]}
        bridges = stage_bridges(args.world, bridge_sources, seed, args.crossing, stage / "bridges", exports=groups)
        if bridges.keys() != bridge_sources["addedPlacements"].keys():
            raise BuildError("Havelchaussee bridge compiler stage differs from the editable world")
        pins = {name: relocate_pins(stage / name, args.output / name) for name in ("roads", "bridges")}
        write_json(stage / "compiler-input-proof.json", {
            "format": INPUT_FORMAT, "scope": SCOPE, "editableWrpSha256": proof["editableWrpSha256"],
            "editableProofSha256": digest(args.world / "verified-world.json"),
            "placedReadbackSha256": digest(args.world / "placed-readback.json"),
            "bridges": bridges, "roads": sorted(proof["havelchausseeRoadReplacementPlacements"]),
            "compilerInputsSha256": pins,
        })
        require_new(args.output)
        stage.rename(args.output)
    for group in ("roads", "bridges"):
        subprocess.run(["sha256sum", "--strict", "--quiet", "-c", args.output / group / "inputs.sha256"], check=True)
    print("Sealed native inputs for four Havelchaussee structures and five road replacements.")


def bind(args):
    require_new(args.output)
    world, previous, _ = verified_world(args.world, args.previous_world, args.predecessor)
    authored_file = args.compiler_input / "compiler-input-proof.json"
    authored = read_json(authored_file)
    additions = world["havelchausseeAddedPlacements"]
    replacements = world["havelchausseeRoadReplacementPlacements"]
    if (authored["format"] != INPUT_FORMAT or authored["scope"] != SCOPE
            or authored["editableWrpSha256"] != world["editableWrpSha256"]
            or authored["editableProofSha256"] != digest(args.world / "verified-world.json")
            or authored["placedReadbackSha256"] != digest(args.world / "placed-readback.json")
            or authored["bridges"].keys() != additions.keys() or authored["roads"] != sorted(replacements)):
        raise BuildError("Havelchaussee native compiler inputs do not belong to this world")
    bridges, roads = verified_overlay(args.native, digest(authored_file), world["editableWrpSha256"], additions, replacements)
    added = {name: row["odolSha256"] for name, row in bridges.items()}
    patched = {name: row["odolSha256"] for name, row in roads.items()}
    retired = {row["path"]: row["previousOdolSha256"] for row in world["havelchausseeRetiredOrdinaryRoadObjects"]}
    seed = args.predecessor / "compiler-seed"
    with TemporaryDirectory(prefix="havelchaussee-world-base-", dir=args.output.parent) as temp:
        directory = Path(temp, "base")
        compiler, terrain = directory / "compiler-seed", directory / "terrain-assets"
        compiler.mkdir(parents=True)
        for folder in ("Binarize", "compat", "project"):
            copy_tree(seed / folder, compiler / folder)
        copy_tree(args.predecessor / "terrain-assets", terrain)
        for name, checksum in added.items():
            add_native_asset(compiler, terrain, name, args.native / "assets" / name, checksum)
        for name, checksum in patched.items():
            replace_native_asset(compiler, terrain, name, args.native / "assets" / name,
                                 replacements[name]["previousOdolSha256"], checksum)
        for name, checksum in retired.items():
            retire_native_asset(compiler, terrain, name, checksum)
        pins = seal_compiler_seed(seed, compiler, args.output / "compiler-seed", added, patched, retired)
        base_proof = directory / "proof.json"
        write_json(base_proof, {
            **previous, **pins, "scope": "charlottenburg-with-native-havelchaussee",
            "editableWrpSha256": world["editableWrpSha256"], "havelchausseeWorldProofSha256": authored["editableProofSha256"],
            "havelchausseeVerifiedNativeAssetsProofSha256": digest(args.native / "proof.json"),
            "addedHavelchausseeModels": added, "replacedHavelchausseeRoadModels": patched,
            "retiredHavelchausseeRoadModels": retired,
        })
        write_json(directory / "compiler-seed-proof.json", {
            **pins, "format": "berlin-relocated-verified-compiler-seed-1", "assetBaseProofSha256": digest(base_proof),
        })
        require_new(args.output)
        directory.rename(args.output)
    print("Installed four surveyed structures, replaced five roads and retired two masked assets.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action, handler, fields in (("prepare", prepare, ("crossing", "tie", "roads")),
                                    ("bind", bind, ("compiler-input", "native"))):
        command = commands.add_parser(action)
        for name in ("world", "previous-world", "predecessor", "output", *fields):
            command.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
        command.set_defaults(handler=handler)
    args = parser.parse_args()
    try:
        args.handler(args)
    except (BuildError, KeyError, OSError, TypeError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Havelchaussee native stage: {error}\n")


if __name__ == "__main__":
    main()
