#!/usr/bin/env python3
"""Bind additional source loot proposals to a verified descendant Berlin world."""

import argparse
from mmap import ACCESS_READ, mmap
from pathlib import Path
import re
from struct import pack
import subprocess
from tempfile import TemporaryDirectory

from city_shards import digest
from package_catalog import CITY, CITY_MODEL_INDEX_FORMAT, BuildError, model_reference, read_json, require_new, write_json
from verify_city_wrp import IDENTITY, objects, odol_bounds, prefix_end


BATCH_NAME = re.compile(r"placements-[0-9]{4}\.json")


def previous_paths(directory, proof, wrp):
    manifest_path = directory / "placement-batches.json"
    manifest = read_json(manifest_path)
    if (manifest["format"] != "berlin-loot-placement-batches-1" or manifest["world"] != "berlinfull"
            or proof["batchManifestSha256"] != digest(manifest_path) or proof["editableWrpSha256"] != digest(wrp)
            or (manifest["buildings"], manifest["floorPoints"]) != (proof["buildingCount"], proof["floorPointCount"])):
        raise BuildError("Prior source loot receipt, batch manifest and editable WRP disagree")
    paths = []
    for row in manifest["batches"]:
        name = row["placements"]
        if not BATCH_NAME.fullmatch(name):
            raise BuildError(f"Invalid previous loot batch path: {name}")
        path = directory / name
        if path in paths or path.is_symlink() or digest(path) != row["sha256"]:
            raise BuildError(f"Repeated or changed prior source loot batch: {path}")
        paths.append(path)
    return paths


def signed_models(world, proof):
    current = read_json(world / "verified-world.json")
    if (current["world"] != "berlinfull" or digest(world / "berlinfull.wrp") != current["editableWrpSha256"]
            or not set(proof["signedModelIndexSha256s"]) <= set(current["modelIndexSha256s"])):
        raise BuildError("Editable world no longer carries the complete prior signed loot cohort")
    hashes, models, tiles, identifiers, classes = set(), {}, set(), set(), set()
    for group in current["signedTileIndexes"]:
        source, signer = group["index"], group["signedShardProof"]
        index_path, signer_path = Path(source["path"]), Path(signer["path"])
        checksum = source["sha256"]
        signature = read_json(signer_path)
        if (checksum in hashes or digest(index_path) != checksum or digest(signer_path) != signer["sha256"]
                or signature["cityModelIndexSha256"] != checksum
                or signature["signatureVerifiedWithFixtureKey"] is not True):
            raise BuildError(f"Changed, repeated or unsigned city index: {index_path}")
        hashes.add(checksum)
        index = read_json(index_path)
        if index["format"] != CITY_MODEL_INDEX_FORMAT or not index["tiles"]:
            raise BuildError(f"Invalid city model index: {index_path}")
        for tile in index["tiles"]:
            name = tile["tile"]
            if name in tiles:
                raise BuildError(f"Repeated signed city tile: {name}")
            tiles.add(name)
            for entry in tile["models"]:
                path = model_reference(entry["path"])
                identifier, class_name = entry["cityGmlId"], entry["className"]
                if (path in models or not path.startswith(f"{CITY}/{name}/") or identifier in identifiers
                        or class_name in classes or class_name != f"Land_{Path(path).stem}"):
                    raise BuildError(f"Repeated or misplaced signed city model: {path}")
                identifiers.add(identifier)
                classes.add(class_name)
                native = index_path.parent / "compiled" / "city" / name / Path(path).name
                models[path] = (identifier, class_name, native, entry["odolSha256"])
    if hashes != set(current["modelIndexSha256s"]):
        raise BuildError("Signed city index membership changed")
    return current, models


def indexed_proposals(paths, signed, *, include_empty=False):
    buildings, slots = {}, set()
    for path in paths:
        rows = read_json(path)
        if rows["world"] != "berlinfull" or not rows["buildings"]:
            raise BuildError(f"Invalid source placement manifest: {path}")
        for building in rows["buildings"]:
            name = building["name"]
            model = model_reference(building["model"])
            points = building["interior"].get("lootSlots", [])
            if not points and not include_empty:
                continue
            if model in buildings or signed[model][:2] != (building["id"], f"Land_{name}"):
                raise BuildError(f"Invalid or repeated source loot building: {name}")
            slot_ids = {row["id"] for row in points}
            if len(slot_ids) != len(points) or slots & slot_ids:
                raise BuildError(f"Repeated source loot point: {name}")
            slots.update(slot_ids)
            buildings[model] = (building["id"], name, building["dayzXYZ"],
                                {row["id"]: row["dayzXYZ"] for row in points})
    return buildings, slots


def preserved_records(path, watched):
    records = {}
    with path.open("rb") as file, mmap(file.fileno(), 0, access=ACCESS_READ) as wrp:
        for identifier, model, pose, raw in objects(wrp, prefix_end(wrp)):
            if model in watched:
                if model in records or pose[:9] != IDENTITY:
                    raise BuildError(f"Unexpected or repeated source loot anchor: {model}")
                records[model] = identifier, pose[9:], raw
    if records.keys() != watched:
        raise BuildError(f"Editable world is missing source loot models: {path}")
    return records


def extend(args):
    require_new(args.output)
    prior = read_json(args.previous_proof)
    source_paths = previous_paths(args.previous_batches, prior, args.previous_wrp)
    world, signed = signed_models(args.world, prior)
    inherited, inherited_points = indexed_proposals(source_paths, signed)
    if (len(inherited), len(inherited_points)) != (prior["buildingCount"], prior["floorPointCount"]):
        raise BuildError("Prior source loot coverage changed")

    new_sources = []
    for path in args.placements:
        checkpoint = path.parent / "tile-state.json"
        state = read_json(checkpoint)
        if (path.name != "placements.json" or state["tile"]["tile"] != path.parent.name
                or state["sha256"][path.name] != digest(path)):
            raise BuildError(f"New source is not from its sealed geodata checkpoint: {path}")
        new_sources.append({"tile": path.parent.name, "tileStateSha256": digest(checkpoint),
                            "placementsSha256": digest(path)})
    added, added_points = indexed_proposals(args.placements, signed, include_empty=True)
    if inherited.keys() & added.keys() or inherited_points & added_points:
        raise BuildError("Newly proposed loot duplicates a preserved building or point")

    earlier = preserved_records(args.previous_wrp, inherited.keys())
    present = preserved_records(args.world / "berlinfull.wrp", inherited.keys() | added.keys())
    if any(present[model] != record for model, record in earlier.items()):
        raise BuildError("A previously proposed loot anchor changed its raw WRP record")

    readback = read_json(args.readback)
    placements = {row["name"]: row for row in readback["appendedModelPlacements"]}
    if (world["mergedCityPlacementReadbackSha256"] != digest(args.readback)
            or readback["editableWrpSha256"] != world["editableWrpSha256"]):
        raise BuildError("Added city placement readback does not match the descendant WRP")
    for model, (identifier, _, position, _) in added.items():
        placed = placements[model]
        wrp_id, wrp_position, _ = present[model]
        _, _, native, checksum = signed[model]
        if digest(native) != checksum:
            raise BuildError(f"Changed signed model used by the source placement: {model}")
        _, _, centre = odol_bounds(native)
        expected = [axis + offset for axis, offset in zip(position, centre, strict=True)]
        restored = [axis - offset for axis, offset in zip(wrp_position, centre, strict=True)]
        if (placed["cityGmlId"] != identifier or placed["requestedDayzXYZ"] != position
                or placed["wrpId"] != wrp_id or placed["restoredOriginDayzXYZ"] != restored
                or pack("<3f", *expected) != pack("<3f", *wrp_position)):
            raise BuildError(f"Newly proposed loot model has a different audited anchor: {model}")

    with TemporaryDirectory(prefix="berlin-city-loot-", dir=args.output.parent) as temp:
        staged = Path(temp, "batches")
        subprocess.run([args.importer, "loot-source-batches", staged, *source_paths, *args.placements], check=True)
        manifest_path = staged / "placement-batches.json"
        manifest = read_json(manifest_path)
        extended, points = indexed_proposals([staged / row["placements"] for row in manifest["batches"]], signed)
        expected = inherited | {model: row for model, row in added.items() if row[3]}
        if extended != expected or points != inherited_points | added_points:
            raise BuildError("Batched loot sources did not preserve the exact proposal union")
        write_json(staged / "source-extension-proof.json", {
            "format": "berlin-descendant-loot-source-batch-proof-1", "editableWrpSha256": world["editableWrpSha256"],
            "previousEditableWrpSha256": prior["editableWrpSha256"], "priorLootSourceProofSha256": digest(args.previous_proof),
            "signedModelIndexSha256s": world["modelIndexSha256s"], "exactSignedCityModelCount": len(signed),
            "batchManifestSha256": digest(manifest_path), "buildingCount": len(extended), "floorPointCount": len(points),
            "newSourceTiles": new_sources, "addedCityModelsAudited": len(added),
            "addedLootBuildings": len(extended) - len(inherited), "addedFloorPoints": len(added_points),
            "inheritedRawWrpAnchorsVerified": len(earlier),
            "newPlacementReadbackSha256": digest(args.readback), "batches": manifest["batches"],
            "scope": "Exact editable-world source proposals. Native floor and multiplayer verification remain separate.",
        })
        require_new(args.output)
        staged.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("previous-batches", "previous-proof", "previous-wrp", "world", "readback", "importer", "output"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("placements", nargs="+", type=lambda value: Path(value).resolve())
    try:
        extend(parser.parse_args())
    except (BuildError, KeyError, OSError, TypeError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Extending Berlin loot source batches: {error}\n")


if __name__ == "__main__":
    main()
