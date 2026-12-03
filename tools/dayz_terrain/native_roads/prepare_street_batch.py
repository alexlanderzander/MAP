#!/usr/bin/env python3
"""Build and resume aligned Berlin road mesh blocks with verified seam receipts."""

import argparse
from fcntl import LOCK_EX, LOCK_NB, flock
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import TemporaryDirectory

import shapely
from shapely.geometry import box

from prepare_detailnetz import dump_json
from prepare_street_surfaces import (NativeGround, clip_polygons, digest, index_provenance, json_file,
                                     mesh_window, read_exclusion_sources, write_mesh)
from street_index import BLOCK, FRAME, TILE, StreetIndex, block_bounds
from street_seams import block_profiles, compare_profiles

HERE = Path(__file__).resolve().parent
IMPLEMENTATION = (
    Path(__file__).resolve(), HERE / "prepare_street_surfaces.py", HERE / "street_index.py",
    HERE / "street_seams.py", HERE / "prepare_detailnetz.py",
    HERE.parent / "dayz_assets" / "native_ground.py", HERE.parent / "dayz_assets" / "city_interiors.py",
)
TILES_PER_BLOCK = BLOCK // TILE
ROAD_NAME = re.compile(r"berlin_road_(carriageway|cycleway|sidewalk)_(\d{4})_(\d{4})")


def record_hash(doc):
    return hashlib.sha256(dump_json(doc).encode("utf-8")).hexdigest()


def snapshot(path):
    state = path.stat()
    return state.st_dev, state.st_ino, state.st_size, state.st_mtime_ns, state.st_ctime_ns


def check_inputs(stamps):
    for path, state in stamps.items():
        if snapshot(path) != state:
            raise ValueError(f"Batch input changed during processing: {path}")


def flush(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_record(path, value):
    path.write_text(dump_json(value) + "\n", encoding="utf-8")
    flush(path)


def persist_record(path, value):
    with TemporaryDirectory(prefix=".street-record-", dir=path.parent) as temp:
        staged = Path(temp, path.name)
        write_record(staged, value)
        staged.replace(path)
        flush(path.parent)


def label(block):
    return f"r{block[0]:04d}-c{block[1]:04d}"


def checked_models(result, block):
    names = set()
    for tile in result["tiles"]:
        name = tile["name"]
        match = ROAD_NAME.fullmatch(name)
        if match is None or name in names:
            raise ValueError(f"Invalid or duplicate native road model {name}")
        kind, row, col = match.groups()
        row, col = int(row), int(col)
        expected = [FRAME[0] + (col + 0.5) * TILE, FRAME[1] + (row + 0.5) * TILE]
        if (kind != tile["kind"] or (row // TILES_PER_BLOCK, col // TILES_PER_BLOCK) != block
                or tile["originUtm"][:2] != expected):
            raise ValueError(f"{name} does not belong to block {label(block)}")
        names.add(name)
    return sorted(names)


def read_checkpoint(directory, block, identity, checked):
    path = directory / label(block)
    if not path.exists():
        return None
    stored = json_file(path / "checkpoint.json")
    signature = stored.pop("checkpointSha256")
    if (stored["format"] != "berlin-street-block-checkpoint-1" or stored["batchSha256"] != identity
            or tuple(stored["block"]) != block or tuple(stored["boundsUtm"]) != block_bounds(*block)
            or record_hash(stored) != signature):
        raise ValueError(f"Invalid checkpoint for {label(block)}")
    if block not in checked and digest(path / "mesh.json") != stored["meshSha256"]:
        raise ValueError(f"Mesh checksum differs for completed block {label(block)}")
    checked.add(block)
    return {**stored, "checkpointSha256": signature}


def save_checkpoint(directory, block, identity, result, boundary_sources, stamps):
    names = checked_models(result, block)
    with TemporaryDirectory(prefix=".street-block-", dir=directory) as temp:
        staged = Path(temp, label(block))
        staged.mkdir()
        mesh = staged / "mesh.json"
        write_mesh(mesh, result)
        flush(mesh)
        record = {
            "format": "berlin-street-block-checkpoint-1", "batchSha256": identity, "block": block,
            "boundsUtm": result["boundsUtm"], "meshSha256": digest(mesh),
            "sourceStatus": result["sourceStatus"], "models": names,
            "triangles": sum(len(tile["faces"]) for tile in result["tiles"]),
            "boundaryProfiles": block_profiles(result, boundary_sources),
        }
        record["checkpointSha256"] = record_hash(record)
        write_record(staged / "checkpoint.json", record)
        flush(staged)
        check_inputs(stamps)
        staged.rename(directory / label(block))
        flush(directory)
    return record


def measure_neighbor_seams(directory, block, checkpoint, identity, checked, compared):
    row, col = block
    skipped = 0
    failed = []
    for other, side, opposite in (
        ((row, col - 1), "west", "east"), ((row, col + 1), "east", "west"),
        ((row - 1, col), "south", "north"), ((row + 1, col), "north", "south"),
    ):
        pair = tuple(sorted((block, other)))
        if min(other) < 0 or pair in compared:
            continue
        neighbor = read_checkpoint(directory, other, identity, checked)
        if neighbor is None:
            continue
        ordered = [checkpoint, neighbor] if pair[0] == block else [neighbor, checkpoint]
        target = directory / "seams" / f"{label(pair[0])}--{label(pair[1])}.json"
        hashes = [record["checkpointSha256"] for record in ordered]
        metrics = compare_profiles(checkpoint["boundaryProfiles"][side],
                                   neighbor["boundaryProfiles"][opposite])
        passed = all(value["passed"] for value in metrics.values())
        report = {"format": "berlin-street-seam-1", "batchSha256": identity, "blocks": list(pair),
                  "checkpointSha256": hashes, "axis": "north" if row != other[0] else "east",
                  "coverage": metrics, "passed": passed}
        if not target.exists() or dump_json(json_file(target)) != dump_json(report):
            persist_record(target, report)
        else:
            skipped += 1
        if not passed:
            failed.append(target.name)
        compared.add(pair)
    return failed, skipped


def prepare_batch(args):
    if args.limit is not None and args.limit < 1:
        raise ValueError("The block limit must be positive")
    inputs = [args.index, args.plan, args.terrain_wrp, args.water, *args.bridge, *IMPLEMENTATION]
    stamps = {path: snapshot(path) for path in inputs}
    hashes = {path: digest(path) for path in inputs}
    check_inputs(stamps)
    directory = args.out
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".lock").open("a+b") as lock, StreetIndex(args.index) as index:
        flock(lock, LOCK_EX | LOCK_NB)
        plan = json_file(args.plan)
        if dump_json(plan) != dump_json(index.build_plan()):
            raise ValueError("The supplied street plan does not match the reviewed index")
        provenance = {**index_provenance(index), "terrainSha256": hashes[args.terrain_wrp],
                      "waterSourceSha256": hashes[args.water],
                      "bridgeSourceSha256": [hashes[path] for path in args.bridge]}
        header = {"format": "berlin-street-batch-1", "indexFileSha256": hashes[args.index],
                  "planSha256": hashes[args.plan], "inputs": provenance,
                  "implementationSha256": {path.name: hashes[path] for path in IMPLEMENTATION},
                  "python": list(sys.version_info[:2]), "geos": shapely.geos_version_string,
                  "shapely": shapely.__version__}
        identity = record_hash(header)
        header["batchSha256"] = identity
        description = directory / "batch.json"
        if description.exists():
            if json_file(description) != header:
                raise ValueError("The checkpoint belongs to a different index, terrain, mask or implementation")
        else:
            persist_record(description, header)
        (directory / "seams").mkdir(exist_ok=True)
        windows = [(row["row"], row["column"]) for row in plan["blocks"]]
        if args.window:
            r0, c0, r1, c1 = args.window
            windows = [(r, c) for r, c in windows if r0 <= r <= r1 and c0 <= c <= c1]
        if not windows:
            raise ValueError("The selection contains no candidates in the verified block plan")
        wet_source, bridges = read_exclusion_sources(args.water, args.bridge)
        checked, compared = set(), set()
        built = reused = skipped_seams = 0
        failed_seams = []
        with NativeGround(args.terrain_wrp, FRAME) as ground:
            for block in windows:
                checkpoint = read_checkpoint(directory, block, identity, checked)
                if checkpoint is None:
                    if args.limit is not None and built >= args.limit:
                        break
                    bounds = block_bounds(*block)
                    scope = box(*bounds)
                    wet, bridge = clip_polygons(wet_source, scope), clip_polygons(bridges, scope)
                    detail = {**provenance, "nativeBlock": {"row": block[0], "column": block[1]}}
                    result, boundary_sources = mesh_window(
                        bounds, scope, index.metadata["sources"], lambda kind: index.features(kind, bounds),
                        wet, bridge, ground, detail, allow_empty=True, capture_boundaries=True,
                    )
                    checkpoint = save_checkpoint(directory, block, identity, result, boundary_sources, stamps)
                    del result, boundary_sources
                    checked.add(block)
                    built += 1
                    print(f"{label(block)} committed {len(checkpoint['models'])} surveyed road meshes", flush=True)
                else:
                    reused += 1
                failures, skipped = measure_neighbor_seams(directory, block, checkpoint, identity, checked, compared)
                failed_seams.extend(failures)
                skipped_seams += skipped
        check_inputs(stamps)
        return {"format": "berlin-street-batch-run-1", "batchSha256": identity,
                "requestedBlocks": len(windows), "completedThisRun": built, "reusedBlocks": reused,
                "pendingSelectedBlocks": len(windows) - reused - built, "measuredSeams": len(compared),
                "unchangedSeamReceipts": skipped_seams, "failedSeams": sorted(failed_seams)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("index", "plan", "water", "terrain-wrp", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--bridge", action="append", type=Path, default=[])
    parser.add_argument("--window", nargs=4, type=int, metavar=("FIRST_ROW", "FIRST_COL", "LAST_ROW", "LAST_COL"))
    parser.add_argument("--limit", type=int, help="maximum number of new blocks in this invocation")
    args = parser.parse_args()
    try:
        report = prepare_batch(args)
        print(dump_json(report))
        if report["failedSeams"]:
            parser.exit(1, "Street batch contains a measured seam mismatch\n")
    except (OSError, KeyError, ValueError, sqlite3.Error, shapely.GEOSException) as error:
        parser.exit(1, f"Street batch: {error}\n")


if __name__ == "__main__":
    main()
