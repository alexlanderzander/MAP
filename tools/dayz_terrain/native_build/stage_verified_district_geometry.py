#!/usr/bin/env python3
"""Carry completed official building tiles onto an unchanged local Berlin terrain."""

import argparse
import math
from mmap import ACCESS_READ, mmap
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory

from shapely import total_bounds
from shapely.geometry import shape

from package_catalog import read_json, require_new, write_json
from verify_city_wrp import digest, require

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dayz_assets"))
from native_ground import NativeGround


FRAME = (368000., 5796000., 417152., 5845152.)
APRON_M = 144
STANDARD_FILES = {"coverage.json", "geometry.json", "identities.jsonl", "placements.json"}
COMMON_PLAN_FIELDS = ("format", "version", "mode", "terrainBounds", "roadsSha256",
                      "codeSha256", "runtime", "alkisSha256", "alkisIndex")


def compare_ground(before, after, scope):
    a = [math.floor((scope[i] - FRAME[i]) / after.step) for i in range(2)]
    b = [math.ceil((scope[i+2] - FRAME[i]) / after.step) + 1 for i in range(2)]
    require(before.grid == after.grid and before.step == after.step
            and all(0 <= start < end <= after.grid for start, end in zip(a,b,strict=True)),
            "The terrain grids or approved vertex windows differ")
    for row in range(a[1], b[1]):
        base = 24 + row * after.grid * 4
        start, end = base+a[0]*4, base+b[0]*4
        require(before.wrp[start:end] == after.wrp[start:end],
                f"Ground was changed inside the proposed district window at grid row {row}")
    return (b[0]-a[0]) * (b[1]-a[1])


def tile_source(name, source, prior, cache, current, source_plan, prior_sha):
    require(re.fullmatch(r"LoD2_[0-9]{3}_[0-9]{4}", name), f"Invalid Berlin tile name: {name}")
    plan, plan_sha = source_plan
    state_path = source / name / "tile-state.json"
    state = read_json(state_path)
    tile = state["tile"]
    require(plan["format"] == "berlin-city-building-batch" and plan["version"] == 1
            and plan["mode"] == "geometry" and plan["terrainWrpSha256"] == prior_sha
            and tile["tile"] == name and state["sha256"].keys() == STANDARD_FILES,
            f"Missing terrain-pinned official tile state: {name}")
    entries = [row for row in plan["tiles"] if row["id"] == name]
    official_url = f"https://gdi.berlin.de/data/a_lod2/atom/{name}.zip"
    require(len(entries) == 1 and entries[0]["bounds"] == tile["bounds"]
            and entries[0]["url"] == tile["sourceUrl"] == official_url,
            f"Original geometry plan differs from its tile state: {name}")
    source_folder = state_path.parent
    require(all(digest(source_folder / member) == checksum for member, checksum in state["sha256"].items())
            and digest(cache / f"{name}.zip") == tile["sourceSha256"], f"A surveyed input changed: {name}")
    places = read_json(source_folder / "placements.json")
    require(places["world"] == "berlinfull" and places["tile"] == name and places["crs"] == "EPSG:25833"
            and len(places["buildings"]) == tile["counts"]["exportedBuildings"], "Unexpected official placements")
    west, south, east, north = tile["bounds"]
    check = (west-APRON_M, south-APRON_M, east+APRON_M, north+APRON_M)
    footprint = total_bounds([shape(row["footprintUtm"]) for row in places["buildings"]])
    require(check[0] + 10 <= footprint[0] < footprint[2] <= check[2] - 10
            and check[1] + 10 <= footprint[1] < footprint[3] <= check[3] - 10,
            f"An authored footprint or its local checks exceed the source terrain apron: {name}")
    with NativeGround(prior, FRAME) as old:
        vertices = compare_ground(old, current, check)
    return plan, entries[0], source_folder, {
        "tile": name, "tileStateSha256": digest(state_path), "previousPlanSha256": plan_sha,
        "previousFeedSha256": plan["feedSha256"],
        "officialLoD2Sha256": tile["sourceSha256"], "formerTerrainSha256": plan["terrainWrpSha256"],
        "worldWindowUtm": check, "terrainVerticesComparedByteExact": vertices, "sourceBuildingCounts": tile["counts"],
    }


def stage(args):
    require_new(args.output)
    staged = read_json(args.world_proof)
    new_sha = digest(args.world)
    require(staged["releaseApproval"] is False and staged["editableWrpSha256"] == new_sha,
            "Expected the exact reviewed editable Berlin terrain")
    tiles = [(name, Path(source).resolve(), Path(prior).resolve()) for name, source, prior in sorted(args.tile)]
    plan_paths = {source: source / "batch-plan.json" for _, source, _ in tiles}
    plans = {source: (read_json(path), digest(path)) for source, path in plan_paths.items()}
    prior_digests = {prior: digest(prior) for prior in {row[2] for row in tiles}}
    with NativeGround(args.world, FRAME) as current:
        prepared = [tile_source(name, source, prior, args.cache, current, plans[source], prior_digests[prior])
                    for name, source, prior in tiles]
    baseline = prepared[0][0]
    require(len({row[1]["id"] for row in prepared}) == len(prepared)
            and all(all(plan[key] == baseline[key] for key in COMMON_PLAN_FIELDS) for plan, *_ in prepared),
            "Source tile tools, roads, ALKIS records, or coordinate frames differ")
    tiles = [row[1] for row in prepared]
    extent = [min(row["bounds"][i] for row in tiles) if i < 2 else max(row["bounds"][i] for row in tiles)
              for i in range(4)]
    with TemporaryDirectory(prefix="berlin-district-local-ground-", dir=args.output.parent) as temp:
        target = Path(temp) / "geometry"
        target.mkdir()
        for _, entry, source, receipt in prepared:
            dest = target / entry["id"]
            dest.mkdir()
            for name in sorted(STANDARD_FILES | {"tile-state.json"}):
                shutil.copyfile(source / name, dest / name)
            require(digest(dest / "tile-state.json") == receipt["tileStateSha256"]
                    and all(digest(dest / name) == checksum for name, checksum in read_json(dest / "tile-state.json")["sha256"].items()),
                    "The carried tile snapshot changed")
        plan = baseline | {"tiles": tiles, "terrainWrpSha256": new_sha, "requestedBounds": extent, "feedSha256": None}
        write_json(target / "batch-plan.json", plan)
        write_json(target / "rebound-geometry-proof.json", {
            "format": "riffy-berlin-local-ground-rebound-tiles-1", "editableWrpSha256": new_sha,
            "worldProofSha256": digest(args.world_proof), "batchPlanSha256": digest(target / "batch-plan.json"),
            "sourceTiles": [row[3] for row in prepared], "terrainApronM": APRON_M,
            "originalSurveyGeometryChanged": False, "nativeCompilationPending": True, "releaseApproval": False,
        })
        require_new(args.output)
        target.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("world", "world-proof", "cache", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--tile", nargs=3, action="append", required=True, metavar=("NAME", "SOURCE", "FORMER_WRP"))
    try:
        stage(parser.parse_args())
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(2, f"Berlin district geometry rebind: {error}\n")


if __name__ == "__main__":
    main()
