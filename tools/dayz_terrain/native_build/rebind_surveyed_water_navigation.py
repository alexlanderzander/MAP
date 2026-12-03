#!/usr/bin/env python3
"""Extend an audited sparse navigation selection to the signed surveyed-water successor."""

import argparse
import csv
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from bind_surveyed_water_mission import changed_cells
from build_surveyed_water_successor import FORMAT, HANDOFF
from package_catalog import TERRAIN, read_json, require_new, write_json
from verify_city_wrp import digest, require


STEP = 50
GRID = 983


def covering_tiles(bounds, padding=0):
    x0, z0, x1, z1 = bounds
    require(all(math.isfinite(value) for value in bounds) and 0 <= x0 < x1 <= 49152 and 0 <= z0 < z1 <= 49152,
            "Water bounds lie outside the native Berlin world")
    return {(x, z) for x in range(max(0, math.floor(x0 / STEP) - padding), min(GRID, math.ceil(x1 / STEP) + padding))
            for z in range(max(0, math.floor(z0 / STEP) - padding), min(GRID, math.ceil(z1 / STEP) + padding))}


def prior_tiles(path):
    with path.open(encoding="utf-8", newline="") as stream:
        rows = csv.DictReader(stream, delimiter="\t")
        require(rows.fieldnames == ["x", "z"], "Invalid combined navigation tile table")
        coords = [(int(row["x"]), int(row["z"])) for row in rows]
    unique = set(coords)
    require(unique and len(coords) == len(unique) and all(0 <= x < GRID and 0 <= z < GRID for x, z in unique),
            "The original sparse plan contains invalid or repeated tiles")
    return unique


def rebind(args):
    require_new(args.output)
    previous_path = args.plan / "proof.json"
    previous_table = args.plan / "required-nav-tiles.tsv"
    stage_path = args.stage / "stage-proof.json"
    package_path = args.package / "package-proof.json"
    handoff_path = args.stage / HANDOFF
    original, stage, package, handoff, bed = (read_json(path) for path in
                                              (previous_path, stage_path, package_path, handoff_path, args.bed_proof))
    require(original["format"] == "berlinfull-combined-native-capture-plan-v1" and stage["format"] == FORMAT
            and original["requiredNativeTilePlanSha256"] == digest(previous_table)
            and original["compiledWrpSha256"] == stage["parentNativeWrpSha256"]
            and original["packageProofSha256"] == stage["parentPackageProofSha256"] == package["parentPackageProofSha256"]
            and original["compilerStageProofSha256"] == stage["parentCompilerStageProofSha256"]
            and package["compilerStageProofSha256"] == digest(stage_path)
            and package["waterHandoffSha256"] == stage["waterHandoffSha256"] == digest(handoff_path)
            and bed["sourceEditsSha256"] == digest(args.edits)
            and bed["baselineEditableWrpSha256"] == handoff["baseWrpSha256"]
            and bed["stagedEditableWrpSha256"] == handoff["bedWrpSha256"],
            "The old navigation selection, local water edit and new signed world describe different candidates")
    surface_hashes = {digest(path) for path in args.surface}
    require(len(surface_hashes) == len(args.surface) == len(handoff["compilerGroups"])
            and surface_hashes == {group["sourceSurfaceSha256"] for group in handoff["compilerGroups"]},
            "Use the exact new water footprint manifests")
    _, cells = changed_cells(args.edits)
    old = prior_tiles(previous_table)
    require(len(old) == original["uniqueTiles"], "The original navigation tile count changed")
    # Include the bank approach, exits and terrain triangles outside the new surface.
    wet_banks = {tile for path in args.surface for tile in covering_tiles(read_json(path)["dayzBounds"], padding=1)}
    bed_tiles = {tile for x, z in cells for tile in covering_tiles((12*x, 12*z, 12*(x+1), 12*(z+1)), padding=1)}
    water_tiles = wet_banks | bed_tiles
    require(old.isdisjoint(water_tiles), "New water or its terrain influence touches a previous doorway or encounter tile")
    capture = old | water_tiles
    with TemporaryDirectory(prefix=".berlin-water-navigation-", dir=args.output.parent) as temp:
        result = Path(temp) / "plan"
        result.mkdir()
        table = result / "required-nav-tiles.tsv"
        with table.open("x", encoding="utf-8") as stream:
            stream.write("x\tz\n")
            for x, z in sorted(capture):
                stream.write(f"{x}\t{z}\n")
        write_json(result / "proof.json", {
            "format": "berlinfull-combined-native-capture-plan-v1",
            "compiledWrpSha256": package["wrp_sha256"], "terrainArchiveSha256": package["archives_sha256"][TERRAIN],
            "compilerStageProofSha256": digest(stage_path), "packageProofSha256": digest(package_path),
            "preservedParentSelectionSha256": digest(previous_path), "previousTiles": len(old),
            "addedWaterAndBankTiles": len(water_tiles), "uniqueTiles": len(capture),
            "requiredNativeTilePlanSha256": digest(table), "nativeCaptureRun": False,
        })
        require_new(args.output)
        result.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("plan", "stage", "package", "bed-proof", "edits", "output"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--surface", type=lambda value: Path(value).resolve(), action="append", required=True)
    rebind(parser.parse_args())


if __name__ == "__main__":
    main()
