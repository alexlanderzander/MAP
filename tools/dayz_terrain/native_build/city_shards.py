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
    native_completion: dict | None = None


def read_compiler_receipt(build, shared, *, recover_proton_exit=False):
    inputs_receipt = build / "inputs.sha256"
    outputs_receipt = build / "output.sha256"
    exit_file = checked_file(build / "binarize-direct.exit")
    exit_status = exit_file.read_bytes()
    recovered = shared and recover_proton_exit and exit_status == b"247\n"
    if exit_status != b"0\n" and not recovered:
        raise BuildError(f"Native compiler failed: {build}")
    completion = None
    if shared:
        log_file = checked_file(build / "binarize-direct.log")
        log = log_file.read_text(encoding="utf-8").splitlines()
        status = [line for line in log if line.startswith(("Proton exit:", "Windows compiler exit:"))]
        proton_status = 247 if recovered else 0
        if status != [f"Proton exit: {proton_status}", "Windows compiler exit: 0"]:
            raise BuildError(f"Native city batch is missing successful compiler and Proton statuses: {build}")
        if recovered:
            markers = list(build.glob("binarize-native.*"))
            if len(markers) != 1 or checked_file(markers[0]).read_bytes() != b"0\r\n":
                raise BuildError(f"Missing independent Windows compiler completion marker: {build}")
            completion = {"protonExit": proton_status, "windowsCompilerExit": 0,
                          "compilerLogSha256": digest(log_file), "exitFileSha256": digest(exit_file),
                          "nativeCompletionMarkerSha256": digest(markers[0])}
    inputs = observations(inputs_receipt)
    outputs = observations(outputs_receipt)
    tool = build / "Binarize" / "binarize.exe"
    if tool not in inputs:
        raise BuildError(f"Binarize executable is not pinned: {build}")
    return CompilerReceipt(inputs, outputs, digest(inputs_receipt), digest(outputs_receipt), inputs[tool], completion)


def stage_tile(tile, source, native_files, receipt, export_paths, work, dayzmake):
    prefix = f"{CITY}/{tile}"
    inputs, outputs = receipt.inputs, receipt.outputs
    models, exports = export_models(tile, prefix, export_paths)
    names = {f"{name}.p3d" for name in models}
    if {file.name for file in source.iterdir()} != names:
        raise BuildError(f"{tile} source differs from the static export (including model.cfg or config.cpp)")
    if native_files.keys() != names or set(outputs) != set(native_files.values()):
        raise BuildError(f"{tile} output differs from the exported model set")

    package = {"archive": f"berlin_city_{tile}.pbo", "prefix": prefix, "source": f"city/{tile}"}
    staged = work / "compiled" / package["source"]
    staged.mkdir(parents=True)
    files = []
    for name in sorted(models):
        building = models[name]
        filename = f"{name}.p3d"
        mlod, odol = source / filename, native_files[filename]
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
    entry = {
        "tile": tile, "package": package, "models": files, "exports": exports,
        "inputsManifestSha256": receipt.input_sha, "outputsManifestSha256": receipt.output_sha,
        "binarizeSha256": receipt.tool_sha, "configSourceSha256": digest(cpp), "configSha256": digest(config_bin),
    }
    if receipt.native_completion is not None:
        entry["nativeCompletion"] = receipt.native_completion
    return entry


def compiler_assets(build, inputs):
    assets = {path.relative_to(build): value for path, value in inputs.items()
              if path.is_relative_to(build / "Binarize")}
    present = {path.relative_to(build) for path in (build / "Binarize").rglob("*") if path.is_file()}
    if assets.keys() != present or Path("Binarize/binarize.exe") not in assets:
        raise BuildError(f"Compiler files differ from their exact inputs: {build}")
    return assets


def city_tile_sources(build, tile, inputs):
    source = build / "project" / CITY / tile
    models = {path.name: sha for path, sha in inputs.items() if path.parent == source}
    if not models or models.keys() != {path.name for path in source.iterdir()}:
        raise BuildError(f"Inexact city tile input directory: {source}")
    for path in source.iterdir():
        if not path.name.endswith(".p3d") or not NAME.fullmatch(path.stem):
            raise BuildError(f"Unexpected city tile file: {path}")
        check_magic(path, b"MLOD")
    return models


def previous_city_models(previous, tile, ancestors=frozenset()):
    if previous.is_dir():
        receipt = read_compiler_receipt(previous, shared=True)
        native_files = {path.name: path for path in (previous / "output" / tile).iterdir()}
        return previous, receipt, native_files
    if previous in ancestors or len(ancestors) >= 16:
        raise BuildError(f"Cyclic or excessive city repair lineage: {previous}")
    plan = read_json(previous)
    rows = plan["tiles"]
    if "build" in plan or len(rows) != 1 or rows[0]["tile"] != tile or "repair" not in rows[0]:
        raise BuildError(f"Expected a completed predecessor repair for {tile}: {previous}")
    row = rows[0]
    full = resolve(previous.parent, row["build"])
    before = resolve(previous.parent, row["repair"]["previous"])
    patch = resolve(previous.parent, row["repair"]["compiled"])
    native, receipt, _ = city_repair_receipt(full, before, patch, tile, ancestors | {previous})
    return full, receipt, native


def changed_city_models(full, previous, tile, ancestors=frozenset()):
    full_inputs = observations(full / "inputs.sha256")
    prior_full, previous_receipt, native_files = previous_city_models(previous, tile, ancestors)
    if compiler_assets(full, full_inputs) != compiler_assets(prior_full, previous_receipt.inputs):
        raise BuildError("Compiler resources changed between city model builds")
    full_models = city_tile_sources(full, tile, full_inputs)
    previous_models = city_tile_sources(prior_full, tile, previous_receipt.inputs)
    if full_models.keys() != previous_models.keys():
        raise BuildError("The city model repair must preserve the exact tile model identity set")
    if native_files.keys() != full_models.keys() or not set(native_files.values()) <= previous_receipt.outputs.keys():
        raise BuildError("Previous native city tile output is incomplete")
    changed = {name: sha for name, sha in full_models.items() if sha != previous_models[name]}
    if not 0 < len(changed) < len(full_models):
        raise BuildError("A partial city repair requires changed and unchanged source models")
    return full_inputs, previous_receipt, native_files, changed


def city_repair_receipt(full, previous, patch, tile, ancestors=frozenset()):
    full_inputs, original, native_files, changed = changed_city_models(full, previous, tile, ancestors)
    repair = shared_compiler_receipts(patch, {tile})[tile]
    if (compiler_assets(full, full_inputs) != compiler_assets(patch, repair.inputs)
            or city_tile_sources(patch, tile, repair.inputs) != changed):
        raise BuildError("The native repair inputs differ from the actual source changes")
    repaired_files = {path.name: path for path in (patch / "output" / tile).iterdir()}
    if repaired_files.keys() != changed.keys() or set(repaired_files.values()) != repair.outputs.keys():
        raise BuildError("The native repair output does not match the changed model set")
    native_files.update(repaired_files)
    combined_outputs = {path: repair.outputs[path] if name in changed else original.outputs[path]
                        for name, path in native_files.items()}
    lineage = {
        "baselineInputsSha256": original.input_sha, "baselineOutputsSha256": original.output_sha,
        "repairInputsSha256": repair.input_sha, "repairOutputsSha256": repair.output_sha,
        "reusedModels": len(native_files) - len(changed), "recompiledModels": sorted(changed),
    }
    if previous.is_file():
        lineage["baselineRepairBatchSha256"] = digest(previous)
    return native_files, CompilerReceipt(full_inputs, combined_outputs, digest(full / "inputs.sha256"),
                                         repair.output_sha, repair.tool_sha), lineage


def shared_compiler_receipts(build, tiles, *, recover_proton_exit=False):
    source = build / "project" / CITY
    compiled = build / "output"
    names = set(tiles)
    for path in (source, compiled):
        entries = list(path.iterdir())
        if {entry.name for entry in entries} != names or any(entry.is_symlink() or not entry.is_dir() for entry in entries):
            raise BuildError(f"City batch tile directories differ from its declared tiles: {path}")
    receipt = read_compiler_receipt(build, shared=True, recover_proton_exit=recover_proton_exit)
    by_tile = {tile: {} for tile in tiles}
    for path, digest_value in receipt.outputs.items():
        if path.parent.parent != compiled or path.parent.name not in by_tile:
            raise BuildError(f"Compiled model outside the declared city batch: {path}")
        by_tile[path.parent.name][path] = digest_value
    return {
        tile: CompilerReceipt(receipt.inputs, outputs, receipt.input_sha, receipt.output_sha, receipt.tool_sha,
                              receipt.native_completion)
        for tile, outputs in by_tile.items()
    }


def stage_batch(batch, output, dayzmake, max_tiles, *, recover_proton_exit=False):
    plan = read_json(batch)
    shared = resolve(batch.parent, plan["build"]) if "build" in plan else None
    ordered = {}
    for row in plan["tiles"]:
        tile = row["tile"]
        if not CITY_TILE.fullmatch(tile) or tile in ordered or not row["exports"]:
            raise BuildError(f"Invalid or duplicate tile in {batch}: {tile}")
        if (("build" in row) == (shared is not None)
                or ("repair" in row and (shared is not None or not isinstance(row["repair"], dict)))):
            raise BuildError(f"Use one batch compiler directory or one per tile: {tile}")
        ordered[tile] = row
    if not 0 < len(ordered) <= max_tiles:
        raise BuildError(f"Expected 1 to {max_tiles} tiles; found {len(ordered)}")
    require_new(output)
    if recover_proton_exit and shared is None:
        raise BuildError("Proton recovery requires a single shared city batch compiler directory")
    receipts = shared_compiler_receipts(shared, ordered, recover_proton_exit=recover_proton_exit) if shared is not None else {}

    with tempfile.TemporaryDirectory(prefix=".city-shards-", dir=output.parent) as temp:
        work = Path(temp) / "stage"
        work.mkdir()
        tiles = []
        for tile, row in sorted(ordered.items()):
            lineage = None
            if shared is not None:
                build, compiled, receipt = shared, shared / "output" / tile, receipts[tile]
            elif "repair" in row:
                build = resolve(batch.parent, row["build"])
                previous = resolve(batch.parent, row["repair"]["previous"])
                patch = resolve(batch.parent, row["repair"]["compiled"])
                native_files, receipt, lineage = city_repair_receipt(build, previous, patch, tile)
            else:
                build = resolve(batch.parent, row["build"])
                compiled, receipt = build / "output", read_compiler_receipt(build, shared=False)
            if lineage is None:
                native_files = {path.name: path for path in compiled.iterdir()}
            source = build / "project" / CITY / tile
            exports = [resolve(batch.parent, path) for path in row["exports"]]
            entry = stage_tile(tile, source, native_files, receipt, exports, work, dayzmake)
            if lineage is not None:
                entry["nativeRepair"] = lineage
            tiles.append(entry)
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
