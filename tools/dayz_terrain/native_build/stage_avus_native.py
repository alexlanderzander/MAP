#!/usr/bin/env python3
"""Stage and verify the exact road and bridge assets placed by the AVUS source world."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
from struct import pack
import subprocess
from tempfile import TemporaryDirectory

from assemble_staged_city_world import copy_tree
from city_shards import ODOL, SHA_ROW, check_magic, digest, read_compiler_receipt
from package_catalog import BuildError, model_paths, model_reference, read_json, require_new, write_json
from stage_road_group import stage as stage_roads


PREFIX = "riffy/berlinfull/models"
SOURCE_FORMAT = "berlin-avus-huettenweg-editable-world-1"
INPUT_FORMAT = "berlin-avus-native-compiler-input-1"


def checked_world(root):
    receipt = root / "verified-world.json"
    proof = read_json(receipt)
    catalog = root / "world-models.txt"
    if (proof["format"] != SOURCE_FORMAT or proof["world"] != "berlinfull"
            or digest(root / "berlinfull.wrp") != proof["editableWrpSha256"]
            or digest(catalog) != proof["worldModelsSha256"]):
        raise BuildError("AVUS world differs from the verified editable source")
    assets = proof["addedPlacements"]
    if not assets or not assets.keys() <= set(model_paths(catalog)):
        raise BuildError("AVUS source proof has missing placements")
    return proof


def staged_source(world, placed, path, source_sha, coordinates):
    row = placed[path]
    source = world / "source-models" / path
    if row["mlodSha256"] != source_sha or digest(source) != source_sha or row["dayzXYZ"] != coordinates:
        raise BuildError(f"Model source differs from the sealed placement: {path}")
    check_magic(source, b"MLOD")
    return source


def source_blocks(world, proof, avus, avus_proof, stage):
    base = read_json(avus_proof)
    replacement_path = world / "junction-source-mlod/manifest.json"
    replacement = read_json(replacement_path)
    if replacement["sourceManifestSha256"] != proof["replacedRoadSourceMeshSha256"]:
        raise BuildError("Road corrections do not match the final AVUS mesh")
    changed = {row["name"]: row for row in replacement["tiles"]}
    used, paths, blocks = set(), set(), []
    for block, audit in sorted(base["blocks"].items()):
        if audit["existingTie"]:
            continue
        manifest_path = avus / "mlod" / block / "manifest.json"
        manifest = read_json(manifest_path)
        if digest(manifest_path) != audit["mlod"]["sha256"]:
            raise BuildError(f"The original road manifest changed: {block}")
        folder = stage / block
        (folder / "models").mkdir(parents=True)
        tiles = []
        for original in manifest["tiles"]:
            name, path = original["name"], original["model"]
            if path not in proof["addedPlacements"]:
                continue  # World composition may explicitly retire a road.
            row = original
            if block == proof["patchedRoadBlock"] and name in changed:
                row = changed[name]
                used.add(name)
            if (path in paths or row["model"] != path
                    or path != f"{PREFIX}/streets/{name}.p3d"
                    or row["file"] != f"models/{name}.p3d"):
                raise BuildError(f"Invalid or duplicate AVUS road source: {name}")
            source = staged_source(world, proof["addedPlacements"], path, row["sha256"], row["dayzXYZ"])
            shutil.copyfile(source, folder / row["file"])
            tiles.append(row)
            paths.add(path)
        provenance = [digest(manifest_path)]
        if block == proof["patchedRoadBlock"]:
            provenance.append(digest(replacement_path))
        normalized = {**manifest, "tiles": tiles, "terrainSha256": proof["terrain"]["heightOnlyWrpSha256"],
                      "sourceManifestSha256": sha256("\n".join(provenance).encode()).hexdigest()}
        write_json(folder / "manifest.json", normalized)
        blocks.append(folder)
    if set(changed) != used:
        raise BuildError("An approved junction correction is missing from the road compiler inputs")
    return blocks, paths


def stage_bridges(world, proof, seed, authored, output, *, exports=None):
    output.mkdir()
    for name in ("Binarize", "compat"):
        copy_tree(seed / name, output / name)
    project = output / "project" / PREFIX / "bridge"
    project.mkdir(parents=True)
    (output / "output").mkdir()
    paths = {}
    folders = exports if exports is not None else {group: authored / group for group in ("upper-mlod", "lower-mlod")}
    for group, folder in folders.items():
        manifest_path = folder / "manifest.json"
        manifest = read_json(manifest_path)
        path, name = model_reference(manifest["runtimeAssetPath"]), manifest["name"]
        filename = f"{name}.p3d"
        if (path in paths or path != f"{PREFIX}/bridge/{filename}" or not manifest["exactSourceMeshVerified"]
                or manifest["world"] != "berlinfull" or manifest["model"] != f"models/{filename}"):
            raise BuildError(f"Invalid AVUS bridge manifest: {manifest_path}")
        source = staged_source(world, proof["addedPlacements"], path,
                               manifest["fileSha256"][filename], manifest["dayzXYZ"])
        scope = output / "src" / group
        (scope / "models").mkdir(parents=True)
        shutil.copyfile(source, project / filename)
        shutil.copyfile(source, scope / "models" / filename)
        shutil.copyfile(manifest_path, scope / "manifest.json")
        paths[path] = str((scope / "manifest.json").relative_to(output))
    pins = list((output / "Binarize").rglob("*")) + list(project.glob("*.p3d")) + list((output / "src").rglob("*"))
    with (output / "inputs.sha256").open("x", encoding="utf-8") as file:
        for item in sorted(path for path in pins if path.is_file()):
            file.write(f"{digest(item)}  {item}\n")
    return paths


def relocate_pins(source, target):
    receipt = source / "inputs.sha256"
    pins = []
    for row in receipt.read_text(encoding="utf-8").splitlines():
        match = SHA_ROW.fullmatch(row)
        if match is None:
            raise BuildError(f"Invalid local compiler input receipt: {receipt}")
        checksum, path = match.groups()
        pins.append(f"{checksum}  {target / Path(path).relative_to(source)}\n")
    receipt.write_text("".join(pins), encoding="utf-8")
    return digest(receipt)


def prepare(args):
    output = args.output.resolve()
    require_new(output)
    proof = checked_world(args.world)
    with TemporaryDirectory(prefix="berlin-avus-source-", dir=output.parent) as temp:
        stage = Path(temp) / "build"
        stage.mkdir()
        blocks, roads = source_blocks(args.world, proof, args.avus, args.avus_proof, Path(temp) / "sources")
        stage_roads(args.seed, stage / "roads", blocks)
        bridges = stage_bridges(args.world, proof, args.seed, args.bridges, stage / "bridges")
        if roads & bridges.keys() or roads | bridges.keys() != proof["addedPlacements"].keys():
            raise BuildError("Compiler asset set differs from the AVUS source world")
        pins = {name: relocate_pins(stage / name, output / name) for name in ("roads", "bridges")}
        write_json(stage / "compiler-input-proof.json", {
            "format": INPUT_FORMAT, "editableWrpSha256": proof["editableWrpSha256"],
            "editableProofSha256": digest(args.world / "verified-world.json"),
            "roads": sorted(roads), "bridges": bridges, "compilerInputsSha256": pins,
        })
        require_new(output)
        stage.rename(output)


def verify(args):
    build = args.build.resolve(strict=True)
    proof = read_json(build / "compiler-input-proof.json")
    require_new(args.output)
    if proof["format"] != INPUT_FORMAT:
        raise BuildError("Unknown AVUS compiler input proof")
    groups = {name: read_compiler_receipt(build / name, shared=True) for name in ("roads", "bridges")}
    if {name: item.input_sha for name, item in groups.items()} != proof["compilerInputsSha256"]:
        raise BuildError("Changed AVUS compiler inputs")
    road_proof = json.loads(subprocess.check_output([args.road_verifier, build / "roads/src", build / "roads"]))
    roads = {row["model"]: row for row in road_proof["models"]}
    if sorted(roads) != proof["roads"] or road_proof["verifiedModelCount"] != len(roads):
        raise BuildError("Roadway verification produced a different model set")
    bridges = {}
    for path, manifest in proof["bridges"].items():
        bridges[path] = json.loads(subprocess.check_output([
            args.bridge_verifier, "--bridge", build / "bridges" / manifest, build / "bridges/output",
        ]))
    with TemporaryDirectory(prefix="berlin-avus-native-", dir=args.output.parent) as temp:
        stage = Path(temp) / "verified"
        for group, models in (("roads", roads), ("bridges", bridges)):
            receipt = groups[group]
            wanted = {build / group / "output" / Path(path).name for path in models}
            if set(receipt.outputs) != wanted:
                raise BuildError(f"Unexpected native output files: {group}")
            for path, model in models.items():
                source = build / group / "output" / Path(path).name
                if (receipt.inputs.get(build / group / "project" / path) != model["mlodSha256"]
                        or receipt.outputs[source] != model["odolSha256"]):
                    raise BuildError(f"Native asset differs from physics verification: {path}")
                check_magic(source, ODOL)
                target = stage / "assets" / path
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
                if digest(target) != model["odolSha256"]:
                    raise BuildError(f"Native asset changed during copy: {path}")
        write_json(stage / "proof.json", {
            "format": "berlin-avus-native-asset-overlay-1", "editableWrpSha256": proof["editableWrpSha256"],
            "compilerInputProofSha256": digest(build / "compiler-input-proof.json"),
            "roadwayFaces": sum(row["roadwayFaces"] for row in roads.values()),
            "roads": roads, "bridges": bridges,
        })
        require_new(args.output)
        stage.rename(args.output)


def verified_overlay(native, input_sha, world_sha, additions, replacements):
    proof = read_json(native / "proof.json")
    bridges, roads = proof["bridges"], proof["roads"]
    if (proof["format"] != "berlin-avus-native-asset-overlay-1"
            or proof["compilerInputProofSha256"] != input_sha or proof["editableWrpSha256"] != world_sha
            or bridges.keys() != additions.keys() or roads.keys() != replacements.keys()):
        raise BuildError("Verified native assets differ from the sealed compiler stage")
    for name, row in bridges.items():
        lods = {lod["resolution"]: lod["faces"] for lod in row["physicsLods"]}
        if (row["status"] != "verified" or row["verification"] != "bridge_odol_exact_physics_v1"
                or row["model"] != Path(name).stem or row["modelCenter"] != [0, 0, 0]
                or not all(lods.get(lod, 0) > 0 for lod in ("Geometry", "Roadway", "View Geometry", "Fire Geometry"))):
            raise BuildError(f"Missing native bridge physics proof: {name}")
    for name, row in roads.items():
        if (row["model"] != name or row["modelCenter"] != [0, 0, 0] or row["geometryFaces"] != 0
                or not (row["resolution0Faces"] == row["roadwayFaces"] > 0)
                or pack("<3f", *row["dayzXYZ"]) != pack("<3f", *replacements[name]["storedDayzXYZ"])):
            raise BuildError(f"Missing native road geometry or anchor proof: {name}")
    models = {**additions, **replacements}
    for name, row in {**bridges, **roads}.items():
        path = native / "assets" / name
        check_magic(path, ODOL)
        if digest(path) != row["odolSha256"] or row["mlodSha256"] != models[name]["mlodSha256"]:
            raise BuildError(f"Compiled ODOL no longer matches the exact authored source: {name}")
    return bridges, roads


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    source = commands.add_parser("prepare")
    for field in ("world", "avus", "avus-proof", "bridges", "seed", "output"):
        source.add_argument("--" + field, type=Path, required=True)
    source.set_defaults(handler=prepare)
    native = commands.add_parser("verify")
    for field in ("build", "road-verifier", "bridge-verifier", "output"):
        native.add_argument("--" + field, type=Path, required=True)
    native.set_defaults(handler=verify)
    args = parser.parse_args()
    try:
        args.handler(args)
    except (BuildError, KeyError, OSError, TypeError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"AVUS native stage: {error}\n")


if __name__ == "__main__":
    main()
