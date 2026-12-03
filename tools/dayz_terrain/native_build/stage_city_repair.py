#!/usr/bin/env python3
"""Stage only changed MLODs while retaining the two actual native compiler receipts."""

import argparse
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from city_shards import CITY, CITY_TILE, changed_city_models, compiler_assets, digest
from package_catalog import BuildError, read_json, require_new, write_json
from stage_city_batch import reflink_file


def stage(full, previous, tile, output):
    require_new(output)
    if not CITY_TILE.fullmatch(tile):
        raise BuildError(f"Invalid city tile: {tile}")
    batch = full / "batch.json"
    plan = read_json(batch)
    if plan.get("build") != "." or [item["tile"] for item in plan["tiles"]] != [tile]:
        raise BuildError("Expected a complete staged build of exactly the city tile being repaired")
    exports = [(full / path).resolve(strict=True) for path in plan["tiles"][0]["exports"]]
    full_inputs, prior, native_files, changed = changed_city_models(full, previous, tile)
    source = Path("project") / CITY / tile
    assets = compiler_assets(full, full_inputs)
    with TemporaryDirectory(prefix="berlin-city-repair-", dir=output.parent) as temp:
        work = Path(temp) / "build"
        (work / source).mkdir(parents=True)
        (work / "output").mkdir()
        for directory in ("Binarize", "compat"):
            shutil.copytree(full / directory, work / directory, symlinks=True, copy_function=reflink_file)
        dosdevices = work / "compat/pfx/dosdevices"
        for device, target in {"p:": output / "project", "z:": output}.items():
            alias = dosdevices / device
            if not alias.is_symlink():
                raise BuildError(f"Expected a prepared Proton drive alias: {alias}")
            alias.unlink()
            alias.symlink_to(target)
        pins = dict(assets)
        for name, sha in changed.items():
            path = source / name
            reflink_file(full / path, work / path)
            pins[path] = sha
        if any(digest(work / path) != sha for path, sha in pins.items()):
            raise BuildError("A staged native repair file failed its input hash check")
        receipt = work / "inputs.sha256"
        with receipt.open("x", encoding="utf-8") as pins_file:
            for path, sha in sorted(pins.items()):
                pins_file.write(f"{sha}  {output / path}\n")
        write_json(work / "batch.json", {"tiles": [{"tile": tile, "build": str(full),
                   "exports": [str(path) for path in exports],
                   "repair": {"previous": str(previous), "compiled": "."}}]})
        preflight = {
            "format": "berlin-city-model-repair-compiler-input-1", "tile": tile,
            "reusedModels": len(native_files) - len(changed), "recompiledModels": changed,
            "fullInputsSha256": digest(full / "inputs.sha256"), "previousInputsSha256": prior.input_sha,
            "previousOutputsSha256": prior.output_sha, "repairInputsSha256": digest(receipt),
        }
        if previous.is_file():
            preflight["previousRepairBatchSha256"] = digest(previous)
        write_json(work / "repair-preflight.json", preflight)
        require_new(output)
        work.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("full", "output"):
        parser.add_argument("--" + argument, type=Path, required=True)
    parser.add_argument("--previous", type=Path, required=True,
                        help="Completed full compiler directory or completed single-tile repair batch.json")
    parser.add_argument("--tile", required=True)
    args = parser.parse_args()
    try:
        output = args.output.parent.resolve(strict=True) / args.output.name
        stage(args.full.resolve(strict=True), args.previous.resolve(strict=True), args.tile, output)
    except (BuildError, ValueError, KeyError, TypeError, OSError) as error:
        parser.exit(1, f"stage-city-repair: {error}\n")
    print(output / "repair-preflight.json")


if __name__ == "__main__":
    main()
