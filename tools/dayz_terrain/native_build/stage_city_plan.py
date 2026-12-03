#!/usr/bin/env python3
"""Prepare native compiler inputs from every verified tile of a Berlin geometry plan."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from city_shards import CITY_TILE, digest
from package_catalog import BuildError, read_json, require_new, write_json
from stage_city_batch import stage


def complete_tiles(geometry_plan, mlod_root):
    report_file = mlod_root / "mlod-source-report.json"
    geometry_sha = digest(geometry_plan)
    report_sha = digest(report_file)
    source = read_json(geometry_plan)
    report = read_json(report_file)
    plan = read_json(mlod_root / "mlod-batch-plan.json")
    tiles = [tile["id"] for tile in source["tiles"]]
    if (not tiles or len(set(tiles)) != len(tiles)
            or any(not CITY_TILE.fullmatch(tile.lower()) for tile in tiles)
            or len({tile.lower() for tile in tiles}) != len(tiles)):
        raise BuildError("Invalid or repeated geometry tile IDs")
    complete = report.get("selectedRangeComplete", report.get("sourceBatchComplete"))
    if (plan != report["plan"] or plan["format"] != "berlin-city-mlod-source-batch-1"
            or plan["sourcePlanSha256"] != geometry_sha
            or plan["sourceTerrainWrpSha256"] != source["terrainWrpSha256"]
            or plan["expectedTiles"] != len(tiles) or report["verifiedTiles"] != len(tiles)
            or complete is not True or report["nativeValidationPending"] is not True
            or report["nextTile"] is not None or report["failures"]):
        raise BuildError("MLOD report does not verify the entire geometry plan")
    present = {path.name for path in mlod_root.iterdir() if CITY_TILE.fullmatch(path.name.lower())}
    if present != set(tiles):
        raise BuildError("MLOD tile directories differ from the geometry plan")

    states = {}
    for tile in tiles:
        folder = mlod_root / tile
        receipt = folder / "mlod-tile-state.json"
        if folder.is_symlink() or not folder.is_dir():
            raise BuildError(f"Expected a physical MLOD directory for {tile}")
        receipt_sha = digest(receipt)
        state = read_json(receipt)
        models = state["models"]
        if (state["format"] != "berlin-city-mlod-tile-1" or state["tile"] != tile
                or state["nativeValidationPending"] is not True or type(models) is not int or models < 0):
            raise BuildError(f"Invalid editable model receipt for {tile}")
        if models == 0 and (state["files"] or {child.name for child in folder.iterdir()} != {receipt.name}):
            raise BuildError(f"A verified empty tile contains unexpected files: {tile}")
        states[tile] = {"models": models, "receiptSha256": receipt_sha}

    total = sum(state["models"] for state in states.values())
    if report["verifiedModels"] != total:
        raise BuildError("MLOD model count differs from the tile receipts")
    return tiles, states, total, geometry_sha, report_sha


def stage_plan(geometry_plan, mlod_root, seed, output, max_tiles, *, reflink=False):
    require_new(output)
    if max_tiles < 1:
        raise BuildError("The batch tile limit must be positive")
    tiles, states, total, geometry_sha, report_sha = complete_tiles(geometry_plan, mlod_root)
    groups = []
    with TemporaryDirectory(prefix=".city-compiler-plan-", dir=output.parent) as temp:
        ready = Path(temp) / "ready"
        ready.mkdir()
        for offset in range(0, len(tiles), max_tiles):
            group = tiles[offset:offset + max_tiles]
            expected = sum(states[tile]["models"] for tile in group)
            compiler_input = None
            if expected:
                compiler_input = f"batch-{len(groups) + 1:02d}"
                models, compiled, empty = stage(
                    mlod_root, seed, ready / compiler_input, group, reflink=reflink,
                    published_at=output / compiler_input,
                )
                if models != expected or compiled + empty != len(group):
                    raise BuildError("Compiler batch differs from the verified model report")
            groups.append({"tiles": group, "models": expected, "compilerInput": compiler_input})
        if (digest(geometry_plan) != geometry_sha
                or digest(mlod_root / "mlod-source-report.json") != report_sha
                or any(digest(mlod_root / tile / "mlod-tile-state.json") != row["receiptSha256"]
                       for tile, row in states.items())):
            raise BuildError("A source plan or MLOD receipt changed during staging")
        write_json(ready / "compiler-batches.json", {
            "format": "berlin-city-compiler-batches-1",
            "geometryPlanSha256": geometry_sha, "mlodReportSha256": report_sha,
            "verifiedTiles": len(tiles), "verifiedModels": total,
            "tiles": states, "batches": groups, "nativeCompilationPending": True,
        })
        require_new(output)
        ready.rename(output)
    return len(tiles), total, sum(group["compilerInput"] is not None for group in groups)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("geometry_plan", type=Path)
    parser.add_argument("mlod_root", type=Path)
    parser.add_argument("compiler_seed", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--max-tiles", type=int, default=8)
    parser.add_argument("--reflink", action="store_true", help="Use copy-on-write clones")
    args = parser.parse_args()
    try:
        output = args.output.parent.resolve(strict=True) / args.output.name
        tiles, models, batches = stage_plan(args.geometry_plan, args.mlod_root.resolve(strict=True),
                                           args.compiler_seed.resolve(strict=True), output,
                                           args.max_tiles, reflink=args.reflink)
    except (BuildError, ValueError, KeyError, TypeError, OSError) as error:
        parser.exit(1, f"stage-city-plan: {error}\n")
    print(f"Staged {models} models from {tiles} verified tiles in {batches} compiler batches at {output}")


if __name__ == "__main__":
    main()
