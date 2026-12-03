#!/usr/bin/env python3
"""Stage an isolated world compiler input from the verified Wannsee cohort."""

import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from assemble_staged_city_world import compiler_inputs, copy_tree
from build_berlin import require_new
from package_catalog import (
    BuildError, ROOT, canonical, checked_file, file_sha256, model_paths, read_json, write_json,
)


WORLD = Path("project") / ROOT / "berlinfull.wrp"
REFERENCES = Path("world-models.txt")
WATER = ROOT + "/models/water/wannsee_adjacent/"
STOCK = "dz/water/ponds/lake_50x50.p3d"
STOCK_HASH = "83fdabb338ab006016581ce2f05f4facfc12721de73e10e420cace2eb44dc4f4"
REGISTRIES = {Path("compat/pfx") / name for name in ("system.reg", "user.reg", "userdef.reg")}


def verify_asset(path, digest, magic=None):
    with checked_file(path).open("rb") as stream:
        if magic is not None and stream.read(len(magic)) != magic:
            raise BuildError(f"Unexpected asset format: {path}")
    if file_sha256(path) != digest:
        raise BuildError(f"Changed compiler asset: {path}")


def stock_overlay(source, destination, replacements):
    """Keep the original stock tree read-only and copy only new resources."""
    destination.mkdir()
    if source.exists() or source.is_symlink():
        for member in source.iterdir():
            if member.name not in replacements:
                (destination / member.name).symlink_to(member.resolve(strict=True))
    for name, value in replacements.items():
        if isinstance(value, dict):
            stock_overlay(source / name, destination / name, value)
        else:
            copy_tree(value, destination / name)


def stage(base, candidate, proof_file, resources, importer, target):
    require_new(target)
    if target.is_relative_to(base):
        raise BuildError("Compiler stages must be separate from the baseline")
    world = read_json(candidate / "wannsee-world-proof.json")
    native = read_json(proof_file)
    pinned = compiler_inputs(base)
    if (world["format"] != "berlin-wannsee-cohort-world-1"
            or world["sourceWrpSha256"] != pinned[WORLD]
            or world["nativeWaterAuditSha256"] != file_sha256(proof_file)
            or world["terrainMaterialsAndExistingObjectsByteIdentical"] is not True
            or native["format"] != "berlin-water-native-odol-1"
            or native["windowsCompilerExit"] != 0 or native["protonExit"] != 0):
        raise BuildError("Water proofs must agree with the sealed baseline and successful model compiler run")
    source_world = candidate / WORLD.name
    verify_asset(source_world, world["editableWrpSha256"], b"1WZD")
    meshes = {row["model"]: row["nativeSha256"] for row in native["models"]}
    additions = {row["model"] for row in world["newObjects"].values()}
    if (not meshes or len(meshes) != len(native["models"]) or len(meshes) != native["verifiedModels"]
            or additions != set(meshes) | {STOCK}
            or any(canonical(name) != name or not name.startswith(WATER)
                   or "/" in name.removeprefix(WATER) or not name.endswith(".p3d") for name in meshes)):
        raise BuildError("The editable WRP and verified native water cohort differ")
    verify_asset(base / WORLD, pinned[WORLD], b"1WZD")
    verify_asset(base / REFERENCES, pinned[REFERENCES])
    expected_models = set(model_paths(base / REFERENCES)) | set(meshes)
    if set(model_paths(candidate / REFERENCES)) != expected_models:
        raise BuildError("Unexpected change to the full world's model references")
    verify_asset(base / "project/DZ" / STOCK.removeprefix("dz/"), STOCK_HASH, b"ODOL")

    with TemporaryDirectory(prefix="wannsee-world-", dir=target.parent) as temp:
        output = Path(temp) / "build"
        output.mkdir()
        for name in ("Binarize", "compat", "project", "dependency-artifacts"):
            copy_tree(base / name, output / name)
        (output / "output").mkdir()
        (output / "receipts").mkdir()
        project = output / "project"
        for relative, link_target in (
            ("project/binarize", "Binarize"),
            ("compat/pfx/dosdevices/p:", "project"),
            ("compat/pfx/dosdevices/z:", "."),
        ):
            link = output / relative
            if not link.is_symlink():
                raise BuildError(f"Expected an inherited compiler link at {relative}")
            link.unlink()
            link.symlink_to(target / link_target, target_is_directory=True)
        for directory in (project, project / "riffy", project / ROOT, project / ROOT / "models"):
            if not directory.is_dir() or directory.is_symlink():
                raise BuildError(f"Linked world destination: {directory}")
        # Proton updates these at launch. Seal the new isolated prefix's starting state.
        # The launcher checks every inherited and new asset against the final receipt.
        for relative in REGISTRIES:
            pinned[relative] = file_sha256(checked_file(output / relative))
        (output / WORLD).unlink()
        copy_tree(source_world, output / WORLD)
        pinned[WORLD] = world["editableWrpSha256"]

        model_folder = project / WATER
        model_folder.parent.mkdir(exist_ok=True)
        if model_folder.parent.is_symlink():
            raise BuildError("Linked water destination")
        model_folder.mkdir()
        for name, expected in meshes.items():
            path = candidate / "model-root" / name
            verify_asset(path, expected, b"ODOL")
            copy_tree(path, project / name)
            pinned[Path("project") / name] = expected

        stock = project / "DZ"
        if not stock.is_symlink():
            raise BuildError("Expected the baseline's external stock workdrive link")
        replacements = {}
        stock_added = []
        material_paths = {native[key] for key in ("roadwayTexture", "renderTexture", "renderMaterial")}
        if set(native["compilerResourceSha256"]) != material_paths:
            raise BuildError("Native proof does not identify the exact compiler resources")
        for asset, expected in native["compilerResourceSha256"].items():
            if canonical(asset) != asset or not asset.startswith("dz/"):
                raise BuildError(f"Unexpected stock resource: {asset}")
            name = Path(asset.removeprefix("dz/"))
            relative = Path("project/DZ") / name
            if relative in pinned:
                verify_asset(stock / name, expected)
                continue
            node = replacements
            for directory in name.parts[:-1]:
                node = node.setdefault(directory, {})
            path = resources / name
            verify_asset(path, expected)
            node[name.name] = path
            pinned[relative] = expected
            stock_added.append(asset)
        if replacements:
            original = stock.resolve(strict=True)
            stock.unlink()
            stock_overlay(original, stock, replacements)

        references = output / REFERENCES
        subprocess.run([importer, "world-models", output / WORLD, references], check=True)
        all_models = set(model_paths(references))
        if all_models != expected_models:
            raise BuildError("Unexpected change to the full world's model references")
        for name in all_models:
            if Path("project") / name not in pinned:
                raise BuildError(f"Unsealed world model: {name}")
        pinned[REFERENCES] = file_sha256(references)
        for path in (candidate / "wannsee-world-proof.json", proof_file):
            relative = Path("receipts") / path.name
            copy_tree(path, output / relative)
            pinned[relative] = file_sha256(output / relative)
        write_json(output / "stage-proof.json", {
            "format": "berlin-wannsee-world-compiler-input-1",
            "baselineInputsSha256": file_sha256(base / "inputs.sha256"),
            "editableWorldSha256": pinned[WORLD],
            "worldModelReferences": len(all_models),
            "addedWorldObjects": len(world["newObjects"]),
            "nativeWaterModels": meshes,
            "stockResourcesAdded": sorted(stock_added),
            "inheritedAssetHashesCheckedByLauncher": True,
            "nativeWorldBuildAndWaterAcceptancePending": True,
        })
        (output / "inputs.sha256").write_text(
            "".join(f"{digest}  {target / path}\n" for path, digest in sorted(pinned.items())),
            encoding="utf-8",
        )
        require_new(target)
        output.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "candidate", "proof", "resources", "importer", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        stage(*(item.resolve(strict=True) for item in
                (args.base, args.candidate, args.proof, args.resources, args.importer)),
              args.output.parent.resolve(strict=True) / args.output.name)
    except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Cannot stage Wannsee world: {error}\n")


if __name__ == "__main__":
    main()
