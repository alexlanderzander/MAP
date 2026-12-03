#!/usr/bin/env python3
"""Select only the road models changed by a measured bridge or approach mask."""

import argparse
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import shapely
from shapely.affinity import translate
from shapely.geometry import Polygon, box

from prepare_street_batch import read_checkpoint, record_hash, write_record
from prepare_street_surfaces import digest, json_file, write_mesh
from street_index import TILE


BLOCK_NAME = re.compile(r"r(\d{4})-c(\d{4})")
AREA_EPSILON = 0.00002


def bridge_mask(path):
    geometry = json_file(path)
    east, north, _ = geometry["originUtm"]
    roadway = geometry["roadway"]
    vertices = [(east + e, north + n) for e, n, _ in roadway["vertices"]]
    mask = shapely.union_all([Polygon([vertices[index] for index in face]) for face in roadway["faces"]])
    if mask.is_empty or not mask.is_valid or mask.geom_type not in ("Polygon", "MultiPolygon"):
        raise ValueError(f"Invalid measured road mask {path}")
    return mask


def footprint(tile):
    points = [(e, n) for e, n, _ in tile["vertices"]]
    return shapely.union_all([Polygon([points[index] for index in face]) for face in tile["faces"]])


def checked_header(folder):
    header = json_file(folder / "batch.json")
    identity = header.pop("batchSha256")
    if header["format"] != "berlin-street-batch-1" or record_hash(header) != identity:
        raise ValueError(f"Invalid block batch receipt at {folder}")
    return header, identity


def compare_block(old, new, mask):
    prior = {tile["name"]: tile for tile in old["tiles"]}
    current = {tile["name"]: tile for tile in new["tiles"]}
    if (len(prior) != len(old["tiles"]) or len(current) != len(new["tiles"])
            or current.keys() - prior.keys()):
        raise ValueError("An exclusion-only patch cannot introduce road names")
    replacements, retirements, measures, retained = [], [], [], []
    for name, previous in sorted(prior.items()):
        next_tile = current.get(name)
        east, north, _ = previous["originUtm"]
        half = TILE / 2
        hits_tile = mask.intersects(box(east - half, north - half, east + half, north + half))
        if previous == next_tile and not hits_tile:
            continue
        before = footprint(previous)
        local_mask = translate(mask, -east, -north)
        excluded_area = before.intersection(local_mask).area
        affected = excluded_area > AREA_EPSILON
        if previous == next_tile:
            if affected:
                raise ValueError(f"Rebuilt road overlaps the bridge mask: {name}")
            continue
        expected = before.difference(local_mask)
        allowance = AREA_EPSILON + max(0., previous["sourceAreaM2"] - previous["meshedAreaM2"])
        if next_tile is None:
            if not affected or expected.area > allowance:
                raise ValueError(f"Removed road leaves an unexplained dry area: {name}")
            retirements.append(name)
            residual = expected.area
        else:
            if (next_tile["originUtm"] != previous["originUtm"]
                    or next_tile["dayzXYZ"] != previous["dayzXYZ"] or next_tile["kind"] != previous["kind"]):
                raise ValueError(f"Road placement changed: {name}")
            after = footprint(next_tile)
            residual = after.symmetric_difference(expected).area
            allowance += max(0., next_tile["sourceAreaM2"] - next_tile["meshedAreaM2"])
            if after.intersection(local_mask).area > AREA_EPSILON or residual > allowance:
                raise ValueError(f"Unexpected roadway change outside the mask for {name}: {residual:.8g} m²")
            if affected:
                replacements.append(next_tile)
        measure = {"model": name, "excludedAreaM2": excluded_area,
                   "residualAreaM2": residual, "areaAllowanceM2": allowance}
        (measures if affected else retained).append(measure)
    return replacements, retirements, measures, retained


def stage(base, remesh, mask_path, output):
    if output.exists() or output.is_symlink():
        raise ValueError(f"Use a new patch output: {output}")
    before, base_id = checked_header(base)
    after, revised_id = checked_header(remesh)
    mask_hash = digest(mask_path)
    old_masks = before["inputs"]["bridgeSourceSha256"]
    revised_inputs = {**before["inputs"], "bridgeSourceSha256": [*old_masks, mask_hash]}
    if mask_hash in old_masks or after != {**before, "inputs": revised_inputs}:
        raise ValueError("The rebuilt batch must differ only by the additional bridge mask")
    mask = bridge_mask(mask_path)
    coverage, blocks, checked_base, checked_remesh = [], [], set(), set()
    with TemporaryDirectory(prefix="berlin-street-mask-", dir=output.parent) as temp:
        scratch = Path(temp) / "patch"
        scratch.mkdir()
        for folder in sorted(remesh.iterdir()):
            match = BLOCK_NAME.fullmatch(folder.name)
            if match is None:
                continue
            block = tuple(map(int, match.groups()))
            old = read_checkpoint(base, block, base_id, checked_base)
            new = read_checkpoint(remesh, block, revised_id, checked_remesh)
            if old is None or new is None:
                raise ValueError(f"Missing verified block for {folder.name}")
            coverage.append(box(*new["boundsUtm"]))
            previous = json_file(base / folder.name / "mesh.json")
            rebuilt = json_file(folder / "mesh.json")
            replacements, retired, measures, retained = compare_block(previous, rebuilt, mask)
            replacement_mesh = None
            if replacements:
                target = scratch / folder.name
                target.mkdir()
                replacement_mesh = target / "mesh.json"
                write_mesh(replacement_mesh, {**rebuilt, "tiles": replacements})
            blocks.append({"block": folder.name, "beforeCheckpointSha256": old["checkpointSha256"],
                           "afterCheckpointSha256": new["checkpointSha256"],
                           "replacementMeshSha256": digest(replacement_mesh) if replacement_mesh else None,
                           "retiredModels": retired, "replacementModels": [tile["name"] for tile in replacements],
                           "changes": measures, "keptPriorMeshOutsideMask": retained})
        if not coverage or mask.difference(shapely.union_all(coverage)).area > AREA_EPSILON:
            raise ValueError("The rebuilt blocks do not cover the whole measured mask")
        write_record(scratch / "patch.json", {
            "format": "berlin-street-mask-patch-1", "previousBatchSha256": base_id,
            "rebuiltBatchSha256": revised_id, "additionalBridgeMaskSha256": mask_hash, "blocks": blocks,
        })
        scratch.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "remesh", "mask", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        stage(args.base, args.remesh, args.mask, args.output)
    except (OSError, KeyError, ValueError, shapely.GEOSException) as error:
        parser.exit(1, f"Street mask patch: {error}\n")


if __name__ == "__main__":
    main()
