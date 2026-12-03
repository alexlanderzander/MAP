#!/usr/bin/env python3
"""Verify completed static LoD2 tile builds and stage deterministic PBO shards."""

import argparse
import hashlib
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from package_catalog import BuildError, CITY, CITY_MODEL_INDEX_FORMAT, CITY_TILE, checked_file, read_json, require_new, write_json


NAME = re.compile(r"berlin_[a-z0-9_]+")
SHA = re.compile(r"[0-9a-f]{64}")
SHA_ROW = re.compile(r"([0-9a-f]{64}) [ *](/.+)")
ODOL = b"ODOL\x38\0\0\0"


def digest(path):
    with checked_file(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def resolve(base, path):
    return (base / path).resolve(strict=True)


def observations(path):
    entries = {}
    with checked_file(path).open(encoding="utf-8") as source:
        for line in source:
            row = SHA_ROW.fullmatch(line.rstrip("\n"))
            if not row:
                raise BuildError(f"Malformed sha256sum row in {path}")
            sha, name = row.groups()
            name = Path(name)
            if name in entries or name.resolve(strict=True) != name or digest(name) != sha:
                raise BuildError(f"Changed, linked, or repeated build file: {name}")
            entries[name] = sha
    return entries


def check_magic(path, expected):
    with checked_file(path).open("rb") as stream:
        if stream.read(len(expected)) != expected:
            raise BuildError(f"Unexpected header in {path}; expected {expected!r}")


def export_models(tile, prefix, paths):
    models, exports = {}, []
    for path in paths:
        doc = read_json(path)
        if (doc["format"] != "berlin-city-direct-mlod-1" or doc["world"] != "berlinfull"
                or doc["crs"] != "EPSG:25833" or doc["verticalCrs"] != "DHHN2016"
                or not SHA.fullmatch(doc["sourceGeometrySha256"]) or not doc["buildings"]):
            raise BuildError(f"Unsupported city export: {path}")
        exports.append({
            "manifestSha256": digest(path), "geometrySha256": doc["sourceGeometrySha256"],
            "attribution": doc["attribution"], "license": doc["license"],
        })
        for building in doc["buildings"]:
            name = building["name"]
            if (not NAME.fullmatch(name) or name in models or building["tile"].lower() != tile
                    or building["className"] != "Land_" + name
                    or building["file"] != f"models/{name}.p3d"
                    or building["nativeModelPath"].replace("\\", "/") != f"{prefix}/{name}.p3d"):
                raise BuildError(f"Invalid or duplicate model identity in {path}: {name}")
            if digest(path.parent / building["file"]) != building["sha256"]:
                raise BuildError(f"Changed exported MLOD: {path.parent / building['file']}")
            models[name] = building
    return models, sorted(exports, key=lambda row: row["manifestSha256"])


def config(tile, prefix, models):
    model_directory = prefix.replace("/", "\\")
    units = ", ".join(f'"{models[name]["className"]}"' for name in sorted(models))
    vehicles = "\n".join(
        f'class {models[name]["className"]}: HouseNoDestruct '
        f'{{ model = "\\{model_directory}\\{name}.p3d"; }};'
        for name in sorted(models)
    )
    return (
        f"class CfgPatches {{ class Riffy_Berlin_City_{tile} {{ units[] = {{{units}}}; "
        'weapons[] = {}; requiredVersion = 0.1; requiredAddons[] = {"DZ_Structures"}; }; };\n'
        f"class CfgVehicles {{ class HouseNoDestruct;\n{vehicles}\n}};\n"
    )


@dataclass(frozen=True)
class CompilerReceipt:
    inputs: dict
    outputs: dict
    input_sha: str
    output_sha: str
    tool_sha: str


def read_compiler_receipt(build, shared):
    inputs_receipt = build / "inputs.sha256"
    outputs_receipt = build / "output.sha256"
    if checked_file(build / "binarize-direct.exit").read_bytes() != b"0\n":
        raise BuildError(f"Native compiler failed: {build}")
    if shared:
        log = checked_file(build / "binarize-direct.log").read_text(encoding="utf-8").splitlines()
        status = [line for line in log if line.startswith(("Proton exit:", "Windows compiler exit:"))]
        if status != ["Proton exit: 0", "Windows compiler exit: 0"]:
            raise BuildError(f"Native city batch is missing successful compiler and Proton statuses: {build}")
    inputs = observations(inputs_receipt)
    outputs = observations(outputs_receipt)
    tool = build / "Binarize" / "binarize.exe"
    if tool not in inputs:
        raise BuildError(f"Binarize executable is not pinned: {build}")
    return CompilerReceipt(inputs, outputs, digest(inputs_receipt), digest(outputs_receipt), inputs[tool])


def stage_tile(tile, source, compiled, receipt, export_paths, work, dayzmake):
    prefix = f"{CITY}/{tile}"
    inputs, outputs = receipt.inputs, receipt.outputs
    models, exports = export_models(tile, prefix, export_paths)
    names = {f"{name}.p3d" for name in models}
    if {file.name for file in source.iterdir()} != names:
        raise BuildError(f"{tile} source differs from the static export (including model.cfg or config.cpp)")
    if {file.name for file in compiled.iterdir()} != names or set(outputs) != {compiled / name for name in names}:
        raise BuildError(f"{tile} output differs from the exported model set")

    package = {"archive": f"berlin_city_{tile}.pbo", "prefix": prefix, "source": f"city/{tile}"}
    staged = work / "compiled" / package["source"]
    staged.mkdir(parents=True)
    files = []
    for name in sorted(models):
        building = models[name]
        filename = f"{name}.p3d"
        mlod, odol = source / filename, compiled / filename
        if inputs.get(mlod) != building["sha256"]:
            raise BuildError(f"Exported MLOD was changed or omitted from the native input receipt: {mlod}")
        check_magic(mlod, b"MLOD")
        check_magic(odol, ODOL)
        copy = staged / filename
        shutil.copyfile(odol, copy)
        if digest(copy) != outputs[odol]:
            raise BuildError(f"Compiled model changed during staging: {odol}")
        files.append({
            "className": building["className"], "cityGmlId": building["cityGmlId"],
            "path": f"{prefix}/{filename}", "mlodSha256": inputs[mlod], "odolSha256": outputs[odol],
        })

    cpp = work / f"{tile}-config.cpp"
    cpp.write_text(config(tile, prefix, models), encoding="utf-8")
    config_bin = staged / "config.bin"
    subprocess.run([dayzmake, "rapify", cpp, config_bin], check=True)
    check_magic(config_bin, b"\0raP")
    return {
        "tile": tile, "package": package, "models": files, "exports": exports,
        "inputsManifestSha256": receipt.input_sha, "outputsManifestSha256": receipt.output_sha,
        "binarizeSha256": receipt.tool_sha, "configSourceSha256": digest(cpp), "configSha256": digest(config_bin),
    }


def shared_compiler_receipts(build, tiles):
    source = build / "project" / CITY
    compiled = build / "output"
    names = set(tiles)
    for path in (source, compiled):
        entries = list(path.iterdir())
        if {entry.name for entry in entries} != names or any(entry.is_symlink() or not entry.is_dir() for entry in entries):
            raise BuildError(f"City batch tile directories differ from its declared tiles: {path}")
    receipt = read_compiler_receipt(build, shared=True)
    by_tile = {tile: {} for tile in tiles}
    for path, digest_value in receipt.outputs.items():
        if path.parent.parent != compiled or path.parent.name not in by_tile:
            raise BuildError(f"Compiled model outside the declared city batch: {path}")
        by_tile[path.parent.name][path] = digest_value
    return {
        tile: CompilerReceipt(receipt.inputs, outputs, receipt.input_sha, receipt.output_sha, receipt.tool_sha)
        for tile, outputs in by_tile.items()
    }


def stage_batch(batch, output, dayzmake, max_tiles):
    plan = read_json(batch)
    shared = resolve(batch.parent, plan["build"]) if "build" in plan else None
    ordered = {}
    for row in plan["tiles"]:
        tile = row["tile"]
        if not CITY_TILE.fullmatch(tile) or tile in ordered or not row["exports"]:
            raise BuildError(f"Invalid or duplicate tile in {batch}: {tile}")
        if ("build" in row) == (shared is not None):
            raise BuildError(f"Use one batch compiler directory or one per tile: {tile}")
        ordered[tile] = row
    if not 0 < len(ordered) <= max_tiles:
        raise BuildError(f"Expected 1 to {max_tiles} tiles; found {len(ordered)}")
    require_new(output)
    receipts = shared_compiler_receipts(shared, ordered) if shared is not None else {}

    with tempfile.TemporaryDirectory(prefix=".city-shards-", dir=output.parent) as temp:
        work = Path(temp) / "stage"
        work.mkdir()
        tiles = []
        for tile, row in sorted(ordered.items()):
            if shared is not None:
                build, compiled, receipt = shared, shared / "output" / tile, receipts[tile]
            else:
                build = resolve(batch.parent, row["build"])
                compiled, receipt = build / "output", read_compiler_receipt(build, shared=False)
            source = build / "project" / CITY / tile
            exports = [resolve(batch.parent, path) for path in row["exports"]]
            tiles.append(stage_tile(tile, source, compiled, receipt, exports, work, dayzmake))
        write_json(work / "city-packages.json", {"packages": [tile["package"] for tile in tiles]})
        write_json(work / "city-model-index.json", {"format": CITY_MODEL_INDEX_FORMAT, "tiles": tiles})
        require_new(output)
        work.rename(output)
    return sum(len(tile["models"]) for tile in tiles)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--dayzmake", type=Path, required=True)
    parser.add_argument("--max-tiles", type=int, default=8)
    args = parser.parse_args()
    try:
        count = stage_batch(args.batch.absolute(), args.output.absolute(), args.dayzmake.absolute(), args.max_tiles)
    except (ValueError, KeyError, TypeError, BuildError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"city-shards: {error}\n")
    print(f"Staged {count} verified native city models in {args.output}")


if __name__ == "__main__":
    main()
