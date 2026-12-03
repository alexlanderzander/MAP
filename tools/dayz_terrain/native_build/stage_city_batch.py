#!/usr/bin/env python3
"""Stage exact static building sources for one native compiler session."""

import argparse
import shutil
import tempfile
from pathlib import Path

from city_shards import CITY, CITY_TILE, check_magic, digest, export_models
from package_catalog import BuildError, read_json, require_new, write_json


def reflink_file(source, destination):
    import fcntl

    # Older Python runtimes do not expose the Linux FICLONE ioctl.
    clone = getattr(fcntl, "FICLONE", 0x40049409)
    with open(source, "rb") as original, open(destination, "xb") as copy:
        fcntl.ioctl(copy.fileno(), clone, original.fileno())
    shutil.copystat(source, destination)
    return destination


def stage(mlod_root, seed, output, tile_names, *, reflink=False, published_at=None):
    require_new(output)
    tiles = sorted(set(tile_names))
    if len(tiles) != len(tile_names) or any(not CITY_TILE.fullmatch(tile.lower()) for tile in tiles):
        raise BuildError("Expected distinct LoD2 tile names")
    if len({tile.lower() for tile in tiles}) != len(tiles):
        raise BuildError("City tile names must be distinct ignoring case")

    model_copy = reflink_file if reflink else shutil.copyfile
    compiler_copy = reflink_file if reflink else shutil.copy2
    with tempfile.TemporaryDirectory(prefix=".city-compiler-", dir=output.parent) as temp:
        work = Path(temp) / "build"
        work.mkdir()
        for folder in ("Binarize", "compat"):
            shutil.copytree(seed / folder, work / folder, symlinks=True, copy_function=compiler_copy)
        (work / "output").mkdir()
        files = {path.relative_to(work): digest(path) for path in (work / "Binarize").rglob("*") if path.is_file()}
        if Path("Binarize/binarize.exe") not in files:
            raise BuildError(f"Missing Binarize compiler in {seed}")
        batch, empty_tiles, model_names = [], [], set()

        for tile in tiles:
            origin = mlod_root / tile
            manifest = origin / "manifest.json"
            state = origin / "mlod-tile-state.json"
            ledger = read_json(state)
            if (ledger["format"] != "berlin-city-mlod-tile-1" or ledger["tile"] != tile
                    or ledger["nativeValidationPending"] is not True):
                raise BuildError(f"No matching verified editable model receipt for {tile}")
            key = tile.lower()
            if ledger["models"] == 0:
                if ledger["files"] or {child.name for child in origin.iterdir()} != {state.name}:
                    raise BuildError(f"A verified empty tile contains unexpected files: {tile}")
                empty_tiles.append({"tile": key, "mlodTileStateSha256": digest(state)})
                continue
            if ledger["files"].get(manifest.name) != digest(manifest):
                raise BuildError(f"City model manifest changed after editable export: {tile}")
            prefix = f"{CITY}/{key}"
            models, _ = export_models(key, prefix, [manifest])
            if len(models) != ledger["models"] or model_names.intersection(models):
                raise BuildError(f"Missing or non-unique model names in {tile}")
            model_names.update(models)
            directory = Path("project") / prefix
            (work / directory).mkdir(parents=True)
            for model in models.values():
                source = origin / model["file"]
                destination = directory / source.name
                if ledger["files"].get(model["file"]) != model["sha256"]:
                    raise BuildError(f"Model is missing from its verified tile receipt: {source}")
                check_magic(source, b"MLOD")
                model_copy(source, work / destination)
                if digest(work / destination) != model["sha256"]:
                    raise BuildError(f"Model changed during staging: {source}")
                files[destination] = model["sha256"]
            batch.append({"tile": key, "exports": [str(manifest)]})

        if not batch:
            raise BuildError("No nonempty city tiles in the compiler batch")
        write_json(work / "batch.json", {"build": ".", "tiles": batch, "emptyTiles": empty_tiles})
        with (work / "inputs.sha256").open("x", encoding="utf-8") as receipt:
            for path, sha in sorted(files.items()):
                receipt.write(f"{sha}  {(published_at or output) / path}\n")
        require_new(output)
        work.rename(output)
    return len(model_names), len(batch), len(empty_tiles)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mlod_root", type=Path)
    parser.add_argument("compiler_seed", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("tiles", nargs="+")
    parser.add_argument("--reflink", action="store_true", help="Require copy-on-write clones instead of copying source data")
    args = parser.parse_args()
    try:
        output = args.output.parent.resolve(strict=True) / args.output.name
        count, compiled, empty = stage(args.mlod_root.resolve(strict=True), args.compiler_seed.resolve(strict=True),
                                       output, args.tiles, reflink=args.reflink)
    except (BuildError, ValueError, KeyError, TypeError, OSError) as error:
        parser.exit(1, f"stage-city-batch: {error}\n")
    print(f"Staged {count} editable models in {compiled} city tiles ({empty} verified empty) at {args.output}")


if __name__ == "__main__":
    main()
