#!/usr/bin/env python3
"""Carry the sealed Fischerhüttenweg geometry into the signed-index Charlottenburg source world."""

import argparse
from hashlib import sha256
from math import ceil, floor
from mmap import ACCESS_READ, mmap
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from shapely import union_all
from shapely.geometry import box

from city_shards import ODOL, SHA_ROW, check_magic, digest
from compose_fischerhuettenweg_corridor import BLOCK, PINE_ID, check_ground, compose_world
from compose_huettenweg_corridor import FRAME, GRID_SIDE, WRP_HEADER_SIZE, NativeGround
from package_catalog import model_paths, read_json, require_new, write_json
from stage_fischerhuettenweg_native import anchored_records
from street_index import block_bounds
from verify_city_wrp import canonical, require


def bound_file(row):
    path = Path(row["path"])
    require(digest(path) == row["sha256"], f"Changed carried-forward evidence: {path.name}")
    return path


def terrain_window(left, right, coordinates):
    west, south, east, north = coordinates
    require(0 <= west <= east < GRID_SIDE and 0 <= south <= north < GRID_SIDE,
            "A terrain-equivalence window leaves BerlinFull")
    digest_fn = sha256()
    for row in range(south, north + 1):
        start, end = [WRP_HEADER_SIZE + 4 * (row * GRID_SIDE + col) for col in (west, east + 1)]
        data = left[start:end]
        require(data == right[start:end], f"Changed scoped terrain window along row {row}")
        digest_fn.update(data)
    return {"gridCoordinates": coordinates, "heightValuesChecked": (east - west + 1) * (north - south + 1),
            "equalHeightWindowSha256": digest_fn.hexdigest()}


def grid_window(bounds):
    west, south, east, north = bounds
    return [floor((west - FRAME[0]) / 12.) - 1, floor((south - FRAME[1]) / 12.) - 1,
            ceil((east - FRAME[0]) / 12.) + 1, ceil((north - FRAME[1]) / 12.) + 1]


def tile_scope(name):
    _, east, north = name.split("_")
    return box(int(east) * 1000., int(north) * 1000., (int(east) + 1) * 1000., (int(north) + 1) * 1000.)


def staged_native_pins(args):
    receipt = read_json(args.seed_proof)
    pins = args.seed / "inputs.sha256"
    require(receipt["format"] == "berlin-relocated-verified-compiler-seed-1"
            and receipt["compilerSeedInputsSha256"] == digest(pins), "Unrecognized predecessor native-asset seed")
    result = {}
    for line in pins.read_text(encoding="utf-8").splitlines():
        fields = SHA_ROW.fullmatch(line)
        require(fields is not None, "Malformed predecessor native-asset pin")
        value, raw = fields.groups()
        path = Path(raw)
        require(path.is_relative_to(args.seed) and path not in result, "Invalid or repeated predecessor native-asset pin")
        result[path] = value
    return result


def signed_context(prior):
    signed = prior["signedTileIndexes"]
    require(len(signed) == 7 and len(prior["modelIndexSha256s"]) == 7, "The Charlottenburg source lost a signed city group")
    index_hashes, tiles, models = [], set(), set()
    for group in signed:
        models_file, _ = bound_file(group["index"]), bound_file(group["signedShardProof"])
        index_hashes.append(group["index"]["sha256"])
        index = read_json(models_file)
        for tile in index["tiles"]:
            name = tile["tile"]
            require(name not in tiles and name in group["tiles"], f"Signed city tile did not retain its indexed scope: {name}")
            tiles.add(name)
            models.update(canonical(row["path"]) for row in tile["models"])
    require(index_hashes == prior["modelIndexSha256s"], "Independent signed index receipts disagree")
    return signed, sorted(tiles), models


def inherited_roads(args, prior, source, target_wrp, signed_models):
    sidewalk_path = bound_file(prior["sidewalkCarryForwardProof"])
    sidewalk = read_json(sidewalk_path)
    repaired_sidewalks = sidewalk["sidewalkRecords"]
    held = read_json(bound_file(prior["roadRepairExactInput"]))["carriagewayHold"]
    require(sidewalk["descendantEditableWrpSha256"] == prior["editableWrpSha256"]
            and len(repaired_sidewalks) == 21 and len(held) == 4 and repaired_sidewalks.keys().isdisjoint(held),
            "The existing 21 sidewalks or four carriageway bindings changed")
    existing = repaired_sidewalks.keys() | held.keys()
    new = source["roadAssetHashes"].keys() | source["addedPlacements"].keys()
    require(existing.isdisjoint(new) and signed_models.isdisjoint(new | existing),
            "Fischer replacements overlap a held street or signed city namespace")
    records = anchored_records(target_wrp, existing)
    pins = staged_native_pins(args)
    verified = {}
    for model, (identifier, coordinates, raw) in records.items():
        row = repaired_sidewalks.get(model) if model in repaired_sidewalks else held[model]
        wanted = row["anchorDayzXYZ"] if model in repaired_sidewalks else row["roadDayzAnchor"]
        require(identifier == row["wrpId"] and tuple(wanted) == coordinates, f"Changed inherited native-road anchor {model}")
        folder = args.seed / "project" / model
        check_magic(folder, ODOL)
        asset_sha = digest(folder)
        require(pins.get(folder) == asset_sha, f"Inherited native asset no longer matches the sealed compiler seed: {model}")
        if model in repaired_sidewalks:
            require(asset_sha == row["newVerifiedOdolSha256"] and sha256(raw).hexdigest() == row["rawRecordSha256"],
                    f"Inherited compiled sidewalk does not match the approved repair: {model}")
        verified[model] = {"kind": "sidewalk-replacement" if model in repaired_sidewalks else "carriageway-hold",
                           "wrpId": identifier, "storedDayzXYZ": coordinates, "nativeOdolSha256": asset_sha,
                           "originalWrpRecordSha256": sha256(raw).hexdigest()}
    return verified


def scoped_terrain(target, combined, authored_crossing, patch, prior, known_roads, tiles):
    influence = union_all([box(e - 12., n - 12., e + 12., n + 12.) for e, n in
                           (entry["utm"] for entry in patch["changedVertices"])])
    with (target.open("rb") as before, combined.open("rb") as after, authored_crossing.open("rb") as expected,
          mmap(before.fileno(), 0, access=ACCESS_READ) as old, mmap(after.fileno(), 0, access=ACCESS_READ) as new,
          mmap(expected.fileno(), 0, access=ACCESS_READ) as fischer):
        inherited_windows = {}
        for key in ("terrainEquivalence", "charlottenburgTerrainCompatibility"):
            verified = read_json(bound_file(prior[key]))
            measured = terrain_window(old, new, verified["cohortTerrainWindowGridCoordinates"])
            require(measured["equalHeightWindowSha256"] == verified["cohortTerrainWindowSha256"]
                    and measured["heightValuesChecked"] == verified["confirmedCohortTerrainCellsExact"]
                    and not influence.intersects(box(*verified["cohortFootprintBoundsUtm"])),
                    "An earlier surveyed building terrain scope changed")
            inherited_windows[key] = {**measured, "originalWitnessSha256": prior[key]["sha256"],
                                      "minimumSeparationToFischerEditM": influence.distance(box(*verified["cohortFootprintBoundsUtm"]))}
        index_windows = {}
        for tile in tiles:
            extent = tile_scope(tile)
            require(not extent.intersects(influence), f"Fischer terrain influences an existing signed tile: {tile}")
            index_windows[tile] = terrain_window(old, new, grid_window(extent.bounds))
        roads = {}
        for model, row in known_roads.items():
            x, _, z = row["storedDayzXYZ"]
            e, n = FRAME[0] + x, FRAME[1] + z
            native_extent = box(e - 48., n - 48., e + 48., n + 48.)
            require(not native_extent.intersects(influence), f"Fischer terrain influences an inherited native road: {model}")
            roads[model] = terrain_window(old, new, grid_window(native_extent.bounds))
        bridge = terrain_window(fischer, new, grid_window(block_bounds(*BLOCK)))
        huettenweg = terrain_window(old, new, grid_window(block_bounds(19, 12)))
    return {"format": "berlin-fischerhuettenweg-descendant-scoped-terrain-equivalence-1",
            "affectedTerrainSupportUtmBounds": list(influence.bounds), "signedCityTerrainWindows": index_windows,
            "inheritedBuildingWitnessWindows": inherited_windows, "inheritedNativeRoadWindows": roads,
            "unchangedHuettenwegTerrainWindow": huettenweg, "fischerTerrainWindowMatchesSealedSource": bridge,
            "meaning": "Exact local height equality only in the independently checked windows and outside the supplied sparse edit support"}


def carry(args):
    target, authored = args.descendant / "berlinfull.wrp", args.source / "berlinfull.wrp"
    target_receipt = args.descendant / "verified-world.json"
    prior = read_json(target_receipt)
    source = read_json(args.source / "verified-world.json")
    patch, earlier, proof = read_json(args.terrain_patch), read_json(args.huettenweg_patch), read_json(args.crossing_proof)
    require(prior["editableObjectCount"] == 299435 and prior["editableWrpSha256"] == digest(target)
            and source["format"] == "berlin-avus-fischerhuettenweg-editable-world-1" and source["editableWrpSha256"] == digest(authored)
            and source["terrainPatchSha256"] == digest(args.terrain_patch) == proof["sparsePatchFileSha256"]
            and prior["terrainPatchSha256"] == digest(args.huettenweg_patch), "Use the pinned Charlottenburg and Fischer source worlds")
    cuts, terrain = check_ground(target, args.huettenweg_reference, args.patched_ground, patch)
    require(len(cuts) == 36 and len(earlier["changedVertices"]) == 37
            and all(row["byteOffset"] not in cuts for row in earlier["changedVertices"]), "The two AVUS terrain patches overlap")
    with NativeGround(args.patched_ground, FRAME) as ground:
        require(all(ground._vertex(row["column"], row["rowFromSouth"]) == row["newMnhn"]
                    for row in earlier["changedVertices"]), "The 37 original Hüttenweg heights changed")
    signed, tiles, signed_models = signed_context(prior)
    carry_roads = inherited_roads(args, prior, source, target, signed_models)
    inventory = args.descendant / "world-models.txt"
    require(digest(inventory) == prior["worldModelsSha256"], "Changed predecessor world model inventory")
    references = set(model_paths(inventory))
    additions = [(model, row["dayzXYZ"], args.source / "source-models" / model, row["mlodSha256"])
                 for model, row in sorted(source["addedPlacements"].items(), key=lambda item: item[1]["wrpId"])]
    replacements = {model: entry["storedDayzXYZ"] for model, entry in source["roadReplacementPlacements"].items()}
    require(len(additions) == 4 and len(replacements) == 7 and not source["removedOrdinaryRoadObjects"],
            "Unexpected Fischer model delta")
    predecessor_roads = anchored_records(args.huettenweg_reference, replacements.keys())
    target_roads = anchored_records(target, replacements.keys())
    require(predecessor_roads == target_roads, "An inherited Fischer street has a different WRP record")
    pine = next(row for row in proof["existingPlacementGroundEffects"] if row["id"] == PINE_ID)
    require(source["editedObjectRecords"][0]["terrainDeltaM"] == pine["terrainDeltaM"], "The single approved pine adjustment changed")
    with NativeGround(target, FRAME) as native, NativeGround(args.patched_ground, FRAME) as edited:
        require(edited.height(*pine["utm"]) - native.height(*pine["utm"]) == pine["terrainDeltaM"], "Changed pine grounding")
    output = args.output.resolve()
    require_new(output)
    with TemporaryDirectory(prefix="berlin-fischerhuettenweg-descendant-", dir=output.parent) as temp:
        directory = Path(temp, "world")
        directory.mkdir()
        combined = directory / "berlinfull.wrp"
        placed, rewrites, removals, repaired = compose_world(args.patched_ground, combined, prior, references, additions, replacements, set(), pine)
        require([row["wrpId"] for row in placed.values()] == list(range(33855541, 33855545)),
                "New Fischerhüttenweg IDs do not match the audited free range")
        require(not removals and len(rewrites) == 1, "The descendant unexpectedly removed or changed another record")
        for model, row in repaired.items():
            row["originalWrpRecordSha256"] = sha256(target_roads[model][2]).hexdigest()
        subset = anchored_records(combined, set(carry_roads))
        require(all(sha256(raw).hexdigest() == carry_roads[model]["originalWrpRecordSha256"]
                    for model, (_, _, raw) in subset.items()), "An inherited sidewalk or carriageway record changed")
        equivalence = scoped_terrain(target, combined, authored, patch, prior, carry_roads, tiles)
        object_id_receipt = [{"model": model, "earlierFischerWrpId": source["addedPlacements"][model]["wrpId"],
                              "descendantWrpId": row["wrpId"]} for model, row in placed.items()]
        for model, expected_sha in {**source["roadAssetHashes"], **{name: row["mlodSha256"] for name, row in placed.items()}}.items():
            copied = directory / "source-models" / model
            copied.parent.mkdir(parents=True, exist_ok=True)
            original = args.source / "source-models" / model
            check_magic(original, b"MLOD")
            copyfile(original, copied)
            require(digest(copied) == expected_sha, f"A sealed source MLOD changed: {model}")
        with (directory / "world-models.txt").open("x", encoding="ascii") as file:
            file.writelines(f"{name}\n" for name in sorted(references | placed.keys()))
        actual_prefix = terrain["patchedTerrainAndMaterialsSha256"]
        equivalence.update({"predecessorWrpSha256": prior["editableWrpSha256"], "newEditableWrpSha256": digest(combined),
                            "predecessorTerrainAndMaterialPrefixSha256": terrain["originalTerrainAndMaterialsSha256"],
                            "newTerrainAndMaterialPrefixSha256": actual_prefix, "appliedEditedHeightOffsets": patch["changedVertices"],
                            "preservedHuettenwegHeightCount": 37})
        terrain_proof = directory / "terrain-equivalence-proof.json"
        write_json(terrain_proof, equivalence)
        write_json(directory / "verified-world.json", {
            "format": "berlin-charlottenburg-fischerhuettenweg-editable-world-1", "world": "berlinfull",
            "sourceWrpSha256": prior["editableWrpSha256"], "editableWrpSha256": equivalence["newEditableWrpSha256"],
            "previousWorldProofSha256": digest(target_receipt), "earlierFischerSourceProofSha256": digest(args.source / "verified-world.json"),
            "ordinaryRoadPlacementProofSha256": digest(args.huettenweg_reference.with_name("verified-world.json")),
            "worldModelsSha256": digest(directory / "world-models.txt"), "terrainAndMaterialPrefixSha256": actual_prefix,
            "scopedTerrainEquivalenceSha256": digest(terrain_proof), "terrainPatchSha256": digest(args.terrain_patch),
            "editableObjectCount": prior["editableObjectCount"] + len(placed), "preservedObjectCountExact": prior["editableObjectCount"] - 1,
            "editedObjectRecords": rewrites, "addedPlacements": placed, "rebasedFischerIds": object_id_receipt,
            "roadReplacementPlacements": repaired, "roadAssetHashes": source["roadAssetHashes"], "removedOrdinaryRoadObjects": [],
            "signedTileIndexes": signed, "modelIndexSha256s": prior["modelIndexSha256s"],
            "preservedPriorNativeRoadBindings": carry_roads,
            "nativeWorldCompilePending": True, "enginePlaytestPending": True,
        })
        directory.rename(output)
    print("Carried four rebased Fischer placements into the isolated Charlottenburg source world.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("descendant", "source", "huettenweg-reference", "patched-ground", "terrain-patch", "huettenweg-patch",
                 "crossing-proof", "seed", "seed-proof", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    carry(parser.parse_args())


if __name__ == "__main__":
    main()
