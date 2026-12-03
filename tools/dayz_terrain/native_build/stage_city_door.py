#!/usr/bin/env python3
"""Prepare one proven city door source in an isolated native compiler project."""

import argparse
from pathlib import Path, PurePosixPath
import shutil
from tempfile import TemporaryDirectory

from city_shards import CITY, CITY_TILE, check_magic, digest
from package_catalog import BuildError, canonical, checked_file, read_json, require_new, write_json
from stage_city_batch import reflink_file


ROADWAY = Path("DZ/surfaces/data/roadway/concrete_ext.paa")


def baseline_model(manifest_file, asset, proof):
    manifest_hash = digest(checked_file(manifest_file))
    manifest = read_json(manifest_file)
    if (manifest_hash != proof["model_manifest_sha256"]
            or manifest["sourceGeometrySha256"] != proof["base_geometry_sha256"]):
        raise BuildError("Baseline manifest differs from the verified door source")
    matches = [model for model in manifest["buildings"]
               if canonical(model["nativeModelPath"]) == asset.as_posix()]
    if len(matches) != 1 or matches[0]["file"] != f"models/{asset.name}":
        raise BuildError("Baseline manifest must list the exact city model once")
    model = manifest_file.parent / matches[0]["file"]
    if (matches[0]["sha256"] != proof["base_mlod_sha256"]
            or digest(checked_file(model)) != proof["base_mlod_sha256"]):
        raise BuildError("Baseline MLOD differs from the verified door source")
    check_magic(model, b"MLOD")
    return model, manifest_hash


def stage(source, seed, output, *, reflink=False, baseline=None):
    require_new(output)
    proof_file = source / "door-source-proof.json"
    proof = read_json(proof_file)
    asset = PurePosixPath(canonical(proof["native_asset"]))
    tile = asset.parent.name
    name = asset.name
    if (proof["source_only"] is not True or proof["root_prefix"] != CITY
            or asset.parent.parent.as_posix() != CITY or not CITY_TILE.fullmatch(tile)
            or asset.suffix != ".p3d" or not name.startswith("berlin_")):
        raise BuildError("Invalid city door model path or source receipt")

    paths = {
        Path("project") / asset: (source / "addon" / tile / name, proof["source_mlod_sha256"]),
        Path("project") / asset.parent / "model.cfg": (
            source / "addon" / tile / "model.cfg", proof["model_config_sha256"],
        ),
        Path("project") / CITY / "config.cpp": (
            source / "addon" / "config.cpp", proof["vehicle_config_sha256"],
        ),
    }
    for path, (original, checksum) in paths.items():
        if digest(checked_file(original)) != checksum:
            raise BuildError(f"Door source checksum mismatch for {path.name}")
    check_magic(paths[Path("project") / asset][0], b"MLOD")
    if baseline is not None:
        base_model, manifest_hash = baseline_model(baseline, asset, proof)
        paths[Path("project") / asset] = (base_model, proof["base_mlod_sha256"])
        paths[Path("base-mlod-manifest.json")] = (baseline, manifest_hash)
        del paths[Path("project") / asset.parent / "model.cfg"]
    compiler = checked_file(seed / "Binarize/binarize.exe")
    checked_file(seed / "compat/pfx/system.reg")
    texture = checked_file(seed / "project" / ROADWAY)
    copy = reflink_file if reflink else shutil.copy2

    with TemporaryDirectory(prefix=".city-door-compiler-", dir=output.parent) as temp:
        ready = Path(temp) / "build"
        ready.mkdir()
        for folder in ("Binarize", "compat"):
            shutil.copytree(seed / folder, ready / folder, symlinks=True, copy_function=copy)
        (ready / "output").mkdir()
        paths[Path("project") / ROADWAY] = (texture, digest(texture))
        paths[Path("door-source-proof.json")] = (proof_file, digest(proof_file))
        pinned = {}
        for path, (original, checksum) in paths.items():
            destination = ready / path
            destination.parent.mkdir(exist_ok=True, parents=True)
            copy(original, destination)
            if digest(destination) != checksum:
                raise BuildError(f"Input changed during staging: {path.name}")
            pinned[path] = checksum
        (ready / "project/binarize").symlink_to("../Binarize", target_is_directory=True)
        for file in sorted((ready / "Binarize").rglob("*")):
            if file.is_file():
                pinned[file.relative_to(ready)] = digest(checked_file(file))
        if pinned[Path("Binarize/binarize.exe")] != digest(compiler):
            raise BuildError("Compiler changed during staging")
        with (ready / "inputs.sha256").open("x", encoding="utf-8") as receipt:
            for path, checksum in sorted(pinned.items()):
                receipt.write(f"{checksum}  {output / path}\n")
        write_json(ready / "city-door-compiler-input.json", {
            "format": "berlin-city-door-compiler-input-1", "nativeAsset": asset.as_posix(),
            "tile": tile, "file": name, "inputFiles": len(pinned),
            "variant": "baseline" if baseline is not None else "door", "nativeCompilationPending": True,
        })
        require_new(output)
        ready.rename(output)
    return tile, name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("door_source", type=Path)
    parser.add_argument("compiler_seed", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--baseline", type=Path, help="Use the original MLOD manifest and omit the door animation")
    parser.add_argument("--reflink", action="store_true", help="Use copy-on-write clones")
    args = parser.parse_args()
    try:
        output = args.output.parent.resolve(strict=True) / args.output.name
        tile, name = stage(args.door_source.resolve(strict=True), args.compiler_seed.resolve(strict=True),
                           output, reflink=args.reflink, baseline=args.baseline)
    except (BuildError, ValueError, KeyError, TypeError, OSError) as error:
        parser.exit(1, f"stage-city-door: {error}\n")
    print(f"Staged {tile}/{name} in {output}")


if __name__ == "__main__":
    main()
