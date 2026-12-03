#!/usr/bin/env python3
"""Merge the verified Fischerhüttenweg crossings into a new editable AVUS world."""

import argparse
from mmap import ACCESS_READ, mmap
from pathlib import Path
from shutil import copyfile
from struct import pack, unpack, unpack_from
import subprocess
from tempfile import TemporaryDirectory

from shapely import union_all
from shapely.geometry import box

from compose_huettenweg_corridor import (FRAME, MODEL_ROOT, NativeGround, bridge_mask, changed_road_sources,
                                        check_ground, checked_header, compare_profiles, label, read_checkpoint, write_mesh)
from package_catalog import file_sha256, model_paths, read_json, require_new, write_json
from prepare_fischerhuettenweg_ties import BLOCK, BRIDGE_FILES
from street_index import block_bounds
from verify_city_wrp import IDENTITY, OBJECT, canonical, objects, prefix_end, require


PINE_ID = 33739551
PINE_MODEL = "dz/plants/tree/t_pinussylvestris_2f.p3d"


def reference_heights(base, raw, block):
    left, bottom, right, top = block_bounds(*block)
    with NativeGround(base, FRAME) as ordinary, NativeGround(raw, FRAME) as survey:
        x1 = int((left - FRAME[0]) // ordinary.step) - 1
        x2 = int((right - FRAME[0]) // ordinary.step) + 1
        y1 = int((bottom - FRAME[1]) // ordinary.step) - 1
        y2 = int((top - FRAME[1]) // ordinary.step) + 1
        count = 0
        for col in range(x1, x2 + 1):
            for row in range(y1, y2 + 1):
                require(ordinary._vertex(col, row) == survey._vertex(col, row),
                        "The original AVUS road source uses a different local height grid")
                count += 1
    return count


def bridge_assets(args, receipt, tie):
    assets = []
    known = {row["sourceGeometrySha256"]: row for row in receipt["independentModelAudit"]["models"]}
    paths = [args.bridge_source / f"{name}-geometry.json" for name in BRIDGE_FILES]
    expected = [file_sha256(path) for path in paths]
    require(len(known) == len(expected) and known.keys() == set(expected), "Source crossing tessellations differ from MLOD proof")
    for layer, key in zip(BRIDGE_FILES, expected, strict=True):
        directory = args.bridge_source / f"{layer}-mlod"
        manifest = directory / "manifest.json"
        require(file_sha256(manifest) == known[key]["manifestSha256"], f"Changed source MLOD receipt {layer}")
        assets.append(source_bridge(directory, read_json(manifest), known[key]["p3dSha256"]))
    tie_geometry = args.tie_source / "ties-geometry.json"
    require(tie["format"] == "berlin-fischerhuettenweg-road-ties-1" and tie["crossingGeometrySha256"] == expected
            and tie["tiesGeometrySha256"] == file_sha256(tie_geometry), "Grade connections differ from the crossing geometry")
    manifest = read_json(args.tie_mlod / "manifest.json")
    model = read_json(tie_geometry)
    require(manifest["originUtm"] == model["originUtm"] and manifest["name"] == model["name"]
            and len(manifest["collisionComponents"]) == len(model["colliders"]), "Tie MLOD origin or collision count changed")
    assets.append(source_bridge(args.tie_mlod, manifest, manifest["fileSha256"][f"{model['name']}.p3d"]))
    return assets, [*paths, tie_geometry]


def source_bridge(folder, manifest, digest):
    model = canonical(manifest["runtimeAssetPath"])
    require(manifest["world"] == "berlinfull" and manifest["exactSourceMeshVerified"]
            and manifest["model"] == f"models/{manifest['name']}.p3d" and model == f"{MODEL_ROOT}/bridge/{manifest['name']}.p3d",
            f"Invalid editable bridge source {model}")
    return model, manifest["dayzXYZ"], folder / manifest["model"], digest


def place(record, identifier):
    model, coordinates, _, _ = record
    path = model.replace("/", "\\").encode("ascii")
    return OBJECT.pack(*IDENTITY, *coordinates, identifier, len(path), 0) + path


def pine_edit(pose, raw, tree):
    e, n = pose[9] + FRAME[0], pose[11] + FRAME[1]
    require(tree["path"] == PINE_MODEL and tree["utm"] == [e, n] and tree["heightM"] == pose[10],
            "The surveyed stock pine transform differs from its original record")
    new_y = pack("<f", pose[10] + tree["terrainDeltaM"])
    return raw[:40] + new_y + raw[44:]


def compose_world(patched, combined, base_proof, old_inventory, additions, replacement, retired, tree):
    rewritten, removed, existing_repairs, placed = [], [], {}, {}
    maximum, amount = 0, 0
    with patched.open("rb") as file, mmap(file.fileno(), 0, access=ACCESS_READ) as source, memoryview(source) as content:
        start = prefix_end(source)
        with combined.open("xb") as output:
            output.write(content[:start])
            for identifier, model, pose, raw in objects(source, start):
                amount += 1
                maximum = max(maximum, identifier)
                if model in retired:
                    removed.append({"wrpId": identifier, "path": model, "dayzXYZ": pose[9:]})
                    continue
                if model in replacement:
                    require(model not in existing_repairs and pose[9:] == unpack("<3f", pack("<3f", *replacement[model])),
                            f"Changed regular-road anchor {model}")
                    existing_repairs[model] = {"wrpId": identifier, "storedDayzXYZ": pose[9:]}
                if identifier == PINE_ID:
                    require(model == PINE_MODEL and not rewritten, "The requested pine ID is ambiguous")
                    changed = pine_edit(pose, raw, tree)
                    rewritten.append({"wrpId": identifier, "path": model, "oldDayzY": pose[10],
                                      "newDayzY": unpack_from("<f", changed, 40)[0], "terrainDeltaM": tree["terrainDeltaM"]})
                    raw = changed
                output.write(raw)
            require(amount == base_proof["editableObjectCount"] and rewritten
                    and {entry["path"] for entry in removed} == retired and existing_repairs.keys() == replacement.keys(),
                    "Existing scoped objects differ from the verified current AVUS world")
            for i, record in enumerate(additions, 1):
                model, coordinates, asset, digest = record
                require(model not in old_inventory and model not in placed and file_sha256(asset) == digest,
                        f"Duplicate placement or changed source asset {model}")
                output.write(place(record, maximum + i))
                placed[model] = {"wrpId": maximum + i, "dayzXYZ": coordinates, "mlodSha256": digest}
            output.write(content[-56:])

        with combined.open("rb") as file, mmap(file.fileno(), 0, access=ACCESS_READ) as candidate, memoryview(candidate) as view:
            require(prefix_end(candidate) == start and content[:start] == view[:start] and content[-56:] == view[-56:],
                    "WRP terrain prefix or terminator changed during placement composition")
            remaining = objects(candidate, start)
            for identifier, model, pose, raw in objects(source, start):
                if model not in retired:
                    expected = pine_edit(pose, raw, tree) if identifier == PINE_ID else raw
                    require(next(remaining)[3] == expected, f"Unexpected edit of existing WRP object {identifier}")
            for record, (model, expected) in zip(remaining, placed.items(), strict=True):
                identifier, actual, pose, _ = record
                coordinates = unpack("<3f", pack("<3f", *expected["dayzXYZ"]))
                require(identifier == expected["wrpId"] and actual == model and pose == (*IDENTITY, *coordinates),
                        f"New crossing transform changed {model}")
                expected["storedDayzXYZ"] = coordinates
    return placed, rewritten, removed, existing_repairs


def compose(args):
    base = args.base / "berlinfull.wrp"
    prior = read_json(args.base / "verified-world.json")
    inventory = args.base / "world-models.txt"
    require(prior["format"] == "berlin-avus-huettenweg-editable-world-1" and prior["editableWrpSha256"] == file_sha256(base)
            and prior["worldModelsSha256"] == file_sha256(inventory), "Use the pinned editable Hüttenweg baseline")
    crossing, tie, patch = (read_json(path) for path in (args.crossing_proof, args.tie_source / "ties-proof.json", args.terrain_patch))
    require(crossing["sparsePatchFileSha256"] == file_sha256(args.terrain_patch) and crossing["terrainPatch"] == patch,
            "The sparse terrain patch differs from the verified Fischerhüttenweg crossing")
    cuts, terrain = check_ground(base, base, args.patched_ground, patch)
    older_grid = read_json(args.huettenweg_patch)
    previous_offsets = {entry["byteOffset"] for entry in older_grid["changedVertices"]}
    require(prior["terrainPatchSha256"] == file_sha256(args.huettenweg_patch) and previous_offsets.isdisjoint(cuts),
            "A new terrain sample would overwrite the existing Hüttenweg installation")
    old, old_sha = checked_header(args.avus / "batch")
    newer, new_sha = checked_header(args.remeshed)
    require(old["inputs"]["terrainSha256"] == file_sha256(args.survey_terrain), "Changed original AVUS road terrain proof")
    grid_count = reference_heights(base, args.survey_terrain, BLOCK)
    additions, masks = bridge_assets(args, crossing, tie)
    expected = {**old["inputs"], "terrainSha256": terrain["heightOnlyWrpSha256"],
                "bridgeSourceSha256": [*old["inputs"]["bridgeSourceSha256"], *map(file_sha256, masks)]}
    require(newer == {**old, "inputs": expected} and tie["terrainSha256"] == terrain["heightOnlyWrpSha256"],
            "The ordinary road remesh does not match the reviewed terrain or crossing masks")
    key = label(BLOCK)
    before = read_checkpoint(args.avus / "batch", BLOCK, old_sha, set())
    after = read_checkpoint(args.remeshed, BLOCK, new_sha, set())
    require(before is not None and after is not None and before["meshSha256"] == tie["priorMeshSha256"],
            "Missing proof of the prior or remeshed ordinary-road block")
    seams = []
    for other, ours, theirs in (((17, 10), "west", "east"), ((18, 11), "north", "south")):
        neighbor = read_checkpoint(args.avus / "batch", other, old_sha, set())
        require(neighbor is not None, f"Missing verified neighbor {other}")
        comparison = compare_profiles(after["boundaryProfiles"][ours], neighbor["boundaryProfiles"][theirs])
        require(all(row["passed"] for row in comparison.values()), f"Road seam changed at {other}")
        seams.append({"otherBlock": label(other), "coverage": comparison})
    original_mesh = read_json(args.avus / "batch" / key / "mesh.json")
    new_mesh = read_json(args.remeshed / key / "mesh.json")
    exclusion = union_all([bridge_mask(path) for path in masks])
    influence = union_all([box(e - 12, n - 12, e + 12, n + 12) for e, n in (row["utm"] for row in patch["changedVertices"])])
    require(box(*block_bounds(*BLOCK)).covers(influence.union(exclusion)), "The crossing must stay in its reviewed AVUS block")
    rebuilt, retired_names, ordinary = changed_road_sources(original_mesh, new_mesh, exclusion, influence, base, args.patched_ground)
    tree = next(row for row in crossing["existingPlacementGroundEffects"] if row["id"] == PINE_ID)
    with NativeGround(base, FRAME) as original, NativeGround(args.patched_ground, FRAME) as changed:
        require(tree["terrainDeltaM"] == changed.height(*tree["utm"]) - original.height(*tree["utm"]), "Stock tree terrain tracking changed")
        require(all(changed._vertex(entry["column"], entry["rowFromSouth"]) == entry["newMnhn"]
                    for entry in older_grid["changedVertices"]), "The previous Hüttenweg height patch changed")
    target = args.output.resolve()
    require_new(target)
    with TemporaryDirectory(prefix="berlin-fischerhuettenweg-integration-", dir=target.parent) as temp:
        output = Path(temp, "editable")
        output.mkdir()
        replacement_mesh = output / "junction-replacement-mesh.json"
        replacement_mlod = output / "junction-source-mlod"
        write_mesh(replacement_mesh, {**new_mesh, "tiles": rebuilt})
        subprocess.run([args.road_exporter, replacement_mesh, replacement_mlod], check=True)
        catalog = read_json(replacement_mlod / "manifest.json")
        require(catalog["sourceManifestSha256"] == file_sha256(replacement_mesh) and catalog["status"] == "mlod_source_readback_only"
                and len(catalog["tiles"]) == len(rebuilt), "The retessellated regular-road sources were not read back")
        updated = {row["model"]: row["dayzXYZ"] for row in catalog["tiles"]}
        retired = {f"{MODEL_ROOT}/streets/{name}.p3d" for name in retired_names}
        old_models = set(model_paths(inventory))
        require(updated.keys() | retired <= old_models and all(model in prior["addedPlacements"] for model in updated.keys() | retired),
                "A replacement road did not belong to the inherited AVUS deployment")
        combined = output / "berlinfull.wrp"
        placed, rewrites, removals, repaired = compose_world(args.patched_ground, combined, prior, old_models, additions, updated, retired, tree)
        refs = old_models.difference(retired) | placed.keys()
        with (output / "world-models.txt").open("x", encoding="ascii") as file:
            file.writelines(f"{name}\n" for name in sorted(refs))
        changes = [(row["model"], row["dayzXYZ"], replacement_mlod / row["file"], row["sha256"]) for row in catalog["tiles"]]
        for model, _, path, digest in [*additions, *changes]:
            copied = output / "source-models" / model
            copied.parent.mkdir(parents=True, exist_ok=True)
            copyfile(path, copied)
            require(file_sha256(copied) == digest, f"Staged MLOD checksum changed {model}")
        write_json(output / "verified-world.json", {
            "format": "berlin-avus-fischerhuettenweg-editable-world-1", "world": "berlinfull",
            "sourceWrpSha256": prior["editableWrpSha256"], "editableWrpSha256": file_sha256(combined),
            "previousWorldProofSha256": file_sha256(args.base / "verified-world.json"),
            "worldModelsSha256": file_sha256(output / "world-models.txt"), "terrain": terrain,
            "terrainPatchSha256": file_sha256(args.terrain_patch), "preservedHuettenwegTerrainCells": len(previous_offsets),
            "matchingPriorRoadHeightGridSamples": grid_count, "patchedRoadBlock": key, "neighborSeams": seams,
            "editableObjectCount": prior["editableObjectCount"] + len(placed) - len(removals),
            "preservedObjectCountExact": prior["editableObjectCount"] - len(rewrites) - len(removals),
            "editedObjectRecords": rewrites, "removedOrdinaryRoadObjects": removals, "addedPlacements": placed,
            "modifiedRegularRoadModels": ordinary, "replacedRoadSourceMeshSha256": file_sha256(replacement_mesh),
            "roadReplacementPlacements": repaired, "roadAssetHashes": {model: digest for model, _, _, digest in changes},
            "surveyedRoadModels": prior["surveyedRoadModels"] - len(removals),
            "surveyedBridgeModels": [*prior["surveyedBridgeModels"], *(Path(asset[0]).stem for asset in additions)],
            "tieGeometrySha256": file_sha256(masks[-1]), "nativeWorldCompilePending": True, "enginePlaytestPending": True,
        })
        output.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "survey-terrain", "patched-ground", "terrain-patch", "huettenweg-patch", "bridge-source",
                 "crossing-proof", "tie-source", "tie-mlod", "avus", "remeshed", "road-exporter", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    compose(parser.parse_args())


if __name__ == "__main__":
    main()
