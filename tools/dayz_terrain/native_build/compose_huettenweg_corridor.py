#!/usr/bin/env python3
"""Compose the measured A115 extension as an isolated editable 1WZD source world."""

import argparse
from collections import Counter
from hashlib import sha256
import math
from mmap import ACCESS_READ, mmap
from pathlib import Path
from shutil import copyfile
from struct import pack, unpack, unpack_from
import subprocess
import sys
from tempfile import TemporaryDirectory

from shapely import union_all
from shapely.affinity import translate
from shapely.geometry import box

from package_catalog import file_sha256, model_paths, read_json, require_new, write_json
from verify_city_wrp import IDENTITY, OBJECT, canonical, objects, prefix_end, require


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_roads"))
from prepare_street_batch import label, read_checkpoint
from prepare_detailnetz import geometry_parts
from prepare_street_surfaces import FRAME, NativeGround, write_mesh
from stage_street_mask_patch import AREA_EPSILON, bridge_mask, checked_header, footprint
from street_seams import compare_profiles


BLOCK = (19, 12)
PATCH_TERRAIN_FORMAT = "berlin-editable-wrp-local-height-patch-1"
MODEL_ROOT = "riffy/berlinfull/models"
PRIOR_BATCH_FORMAT = "berlin-street-corridor-audit-1"
WRP_HEADER_SIZE = 24
GRID_SIDE = 4096


def terrain_replacements(doc, data):
    require(doc["format"] == PATCH_TERRAIN_FORMAT and doc["world"] == "berlinfull"
            and doc["heightGridStepM"] == 12, "Expected the surveyed 12 m Berlin terrain patch")
    edits = {}
    for row in doc["changedVertices"]:
        x, y = row["column"], row["rowFromSouth"]
        at = WRP_HEADER_SIZE + 4 * (y * GRID_SIDE + x)
        old, new = row["oldMnhn"], row["newMnhn"]
        require(0 <= x < GRID_SIDE and 0 <= y < GRID_SIDE and row["byteOffset"] == at and at not in edits
                and row["utm"] == [FRAME[0] + x * 12, FRAME[1] + y * 12]
                and unpack_from("<f", data, at)[0] == old
                and doc["minimumPermittedCutElevationMnhn"] <= new < old,
                f"Invalid or changed terrain cell {x}/{y}")
        edits[at] = pack("<f", new)
    require(edits and len(edits) == len(doc["changedVertices"]), "Empty or duplicate terrain edits")
    return edits


def unchanged_except(source, result, edits, end):
    at = 0
    for offset, raw in sorted(edits.items()):
        require(source[at:offset] == result[at:offset] and result[offset:offset + 4] == raw,
                f"Unexpected terrain data around byte {offset}")
        at = offset + 4
    require(source[at:end] == result[at:end], "Unexpected bytes after the terrain edits")


def check_ground(base, reference, patched, patch):
    require(file_sha256(reference) == patch["baseWrpSha256"], "Unrecognized raster reference WRP")
    with (base.open("rb") as first, reference.open("rb") as second, patched.open("rb") as third,
          mmap(first.fileno(), 0, access=ACCESS_READ) as a, mmap(second.fileno(), 0, access=ACCESS_READ) as b,
          mmap(third.fileno(), 0, access=ACCESS_READ) as c,
          memoryview(a) as source, memoryview(b) as pinned, memoryview(c) as staged):
        end = prefix_end(a)
        require(end == prefix_end(b) == prefix_end(c) and source[:end] == pinned[:end],
                "Base and raster reference differ in terrain or materials")
        require(len(a) == len(c), "The height-only WRP changed length")
        edits = terrain_replacements(patch, a)
        unchanged_except(source, staged, edits, len(a))
        return edits, {"terrainAndMaterialPrefixBytes": end, "editedTerrainCells": len(edits),
                       "originalTerrainAndMaterialsSha256": sha256(source[:end]).hexdigest(),
                       "patchedTerrainAndMaterialsSha256": sha256(staged[:end]).hexdigest(),
                       "originalWholeHeightGridSha256": sha256(source[:WRP_HEADER_SIZE + 4 * GRID_SIDE**2]).hexdigest(),
                       "heightOnlyWrpSha256": sha256(staged).hexdigest()}


def stage_ground(args):
    base = args.base / "berlinfull.wrp"
    receipt = read_json(args.base / "verified-world.json")
    patch = read_json(args.terrain_patch)
    require(file_sha256(base) == receipt["editableWrpSha256"], "Unrecognized authoritative editable world")
    require_new(args.output)
    with TemporaryDirectory(prefix="berlin-avus-ground-", dir=args.output.parent) as temp:
        candidate = Path(temp, "berlinfull.wrp")
        copyfile(base, candidate)
        with base.open("rb") as file, mmap(file.fileno(), 0, access=ACCESS_READ) as source, candidate.open("r+b") as target:
            for offset, raw in terrain_replacements(patch, source).items():
                target.seek(offset)
                target.write(raw)
        check_ground(base, args.reference, candidate, patch)
        require_new(args.output)
        candidate.rename(args.output)


def drape_delta(area, original, patched):
    maximum = 0.
    for part in original.floor_parts(area, (0, 0, 0)):
        for polygon in geometry_parts(part, "Polygon"):
            for x, y in polygon.exterior.coords[:-1]:
                maximum = max(maximum, abs(original.height(x, y) - patched.height(x, y)))
    return maximum


def changed_road_sources(before, after, mask, terrain_scope, original_wrp, rebuilt_wrp):
    old = {tile["name"]: tile for tile in before["tiles"]}
    rebuilt = {tile["name"]: tile for tile in after["tiles"]}
    require(len(old) == len(before["tiles"]) and len(rebuilt) == len(after["tiles"]) and not (rebuilt.keys() - old.keys()),
            "The junction patch introduced unexpected road model names")
    replacements, retired, proof = [], set(), []
    with NativeGround(original_wrp, FRAME) as original, NativeGround(rebuilt_wrp, FRAME) as patched:
        for name, previous in sorted(old.items()):
            newer = rebuilt.get(name)
            e, n, _ = previous["originUtm"]
            mask_local = translate(mask, -e, -n)
            prior = footprint(previous)
            retained = prior.difference(mask_local)
            removed = prior.intersection(mask_local).area
            native_scope = translate(retained, e, n).intersection(terrain_scope)
            delta = drape_delta(native_scope, original, patched) if native_scope.area else 0.
            allowance = AREA_EPSILON + max(0., previous["sourceAreaM2"] - previous["meshedAreaM2"])
            if newer is None:
                require(removed > AREA_EPSILON and retained.area <= allowance, f"Unexplained road retirement {name}")
                retired.add(name)
                residual = retained.area
            else:
                require(newer["kind"] == previous["kind"] and newer["originUtm"][:2] == [e, n],
                        f"Changed native tile origin {name}")
                available = footprint(newer)
                residual = available.symmetric_difference(retained).area
                allowance += max(0., newer["sourceAreaM2"] - newer["meshedAreaM2"])
                require(residual <= allowance and available.intersection(mask_local).area <= AREA_EPSILON,
                        f"Unexpected ordinary road area at {name}: {residual:.8g} m²")
                if removed > AREA_EPSILON or delta > .00001:
                    # Preserve the previously checked tile transform and express the
                    # new drape relative to that same placement height.
                    dy = newer["originUtm"][2] - previous["originUtm"][2]
                    replacements.append({**newer, "originUtm": previous["originUtm"], "dayzXYZ": previous["dayzXYZ"],
                                         "vertices": [[x, y, z + dy] for x, y, z in newer["vertices"]]})
            if removed > AREA_EPSILON or delta > .00001:
                proof.append({"model": name, "excludedAreaM2": removed, "residualAreaM2": residual,
                              "maxDrapeChangeM": delta, "retired": name in retired})
    require(proof, "No regular roads were corrected at the measured crossing")
    return replacements, retired, proof


def supplied_road_models(directory, checkpoint_sha, collection, skip):
    path = directory / "manifest.json"
    receipt = read_json(path)
    require(receipt["status"] == "mlod_source_readback_only" and receipt["world"] == "berlinfull"
            and receipt["sourceManifestSha256"] == checkpoint_sha,
            f"Road MLOD receipt does not match the reviewed source mesh: {path}")
    for item in receipt["tiles"]:
        name, model = item["name"], item["model"]
        require(model == f"{MODEL_ROOT}/streets/{name}.p3d" and item["file"] == f"models/{name}.p3d",
                f"Invalid source road model {model}")
        if name not in skip:
            collection.append((model, item["dayzXYZ"], directory / item["file"], item["sha256"]))


def bridge_assets(container, bridge_proof, assets):
    require(bridge_proof["boundNativeBlock"] == list(BLOCK), "The crossing proof is for another block")
    output = []
    for surface, mesh in (("upper-mlod", "upper-bridge-geometry.json"), ("lower-mlod", "lower-underpass-geometry.json")):
        directory = container / surface
        manifest_path = directory / "manifest.json"
        asset = read_json(manifest_path)
        model = canonical(asset["runtimeAssetPath"])
        geometry = container / mesh
        known = [row for row in bridge_proof["independentModelAudit"]["models"]
                 if canonical(row["mlodManifest"]["runtimeAssetPath"]) == model]
        require(len(known) == 1 and model == f"{MODEL_ROOT}/bridge/{asset['name']}.p3d"
                and asset["model"] == f"models/{asset['name']}.p3d"
                and asset["exactSourceMeshVerified"] and file_sha256(manifest_path) == known[0]["manifestSha256"]
                and file_sha256(geometry) == known[0]["sourceGeometrySha256"], f"Changed bridge sources: {model}")
        assets.append((model, asset["dayzXYZ"], directory / asset["model"], known[0]["p3dSha256"]))
        output.append(geometry)
    return output


def assemble_editable(patched, combined, assets, expected_base_models, expected_objects):
    placed = {}
    with patched.open("rb") as file, mmap(file.fileno(), 0, access=ACCESS_READ) as source:
        end = prefix_end(source)
        count, largest_id = 0, 0
        actual_models = set()
        for identifier, model, _, _ in objects(source, end):
            actual_models.add(model)
            count += 1
            largest_id = max(largest_id, identifier)
        custom = {model for model in actual_models if model.startswith(MODEL_ROOT + "/")}
        require(count == expected_objects and custom == expected_base_models,
                "Base WRP inventory changed")
        existing = set(actual_models)
        with combined.open("xb") as output, memoryview(source) as content:
            output.write(content[:-56])
            for index, (model, coordinates, path, digest) in enumerate(assets, 1):
                require(model not in existing and model == canonical(model) and len(coordinates) == 3
                        and all(map(math.isfinite, coordinates)) and file_sha256(path) == digest,
                        f"Duplicate placement or changed MLOD {model}")
                with path.open("rb") as source_p3d:
                    require(source_p3d.read(4) == b"MLOD", f"Expected an editable source model {model}")
                existing.add(model)
                name = model.replace("/", "\\").encode("ascii")
                identifier = largest_id + index
                output.write(OBJECT.pack(*IDENTITY, *coordinates, identifier, len(name), 0))
                output.write(name)
                placed[model] = {"wrpId": identifier, "dayzXYZ": coordinates, "mlodSha256": digest}
            output.write(content[-56:])
        with combined.open("rb") as file, mmap(file.fileno(), 0, access=ACCESS_READ) as out, memoryview(out) as result:
            with memoryview(source) as content:
                require(result[:len(source) - 56] == content[:-56] and result[-56:] == content[-56:],
                        "An existing object or WRP suffix changed during composition")
            for expected, (identifier, model, pose, _) in zip(placed, objects(out, len(source) - 56), strict=True):
                entry = placed[expected]
                rounded = unpack("<3f", pack("<3f", *entry["dayzXYZ"]))
                require(model == expected and identifier == entry["wrpId"] and pose == (*IDENTITY, *rounded),
                        f"Invalid native object pose {model}")
                entry["storedDayzXYZ"] = rounded
    return placed, custom | placed.keys()


def compose(args):
    base = args.base / "berlinfull.wrp"
    base_proof = read_json(args.base / "verified-world.json")
    inventory = args.base / "world-models.txt"
    require(file_sha256(base) == base_proof["editableWrpSha256"] and file_sha256(inventory) == base_proof["worldModelsSha256"],
            "Unrecognized authoritative editable world")
    patch = read_json(args.terrain_patch)
    bridge_proof = read_json(args.bridge_proof)
    require(file_sha256(args.terrain_patch) == bridge_proof["sparsePatchFileSha256"] and patch == bridge_proof["terrainPatch"],
            "The hashed survey receipt does not match the sparse height patch")
    _, terrain_proof = check_ground(base, args.reference, args.patched_ground, patch)
    require(terrain_proof["originalTerrainAndMaterialsSha256"] == base_proof["preservedTerrainAndMaterialPrefixSha256"],
            "The recovered world provenance refers to a different terrain")
    bridges = []
    bridge_geometry_files = bridge_assets(args.bridge_source, bridge_proof, bridges)
    old, old_sha = checked_header(args.avus / "batch")
    new, new_sha = checked_header(args.remeshed)
    expected = {**old["inputs"], "terrainSha256": terrain_proof["heightOnlyWrpSha256"],
                "bridgeSourceSha256": [*old["inputs"]["bridgeSourceSha256"], *map(file_sha256, bridge_geometry_files)]}
    require(new == {**old, "inputs": expected} and old["inputs"]["terrainSha256"] == patch["baseWrpSha256"],
            "The new regular roads differ from the prior sources or exclude a different crossing")
    avus_proof = read_json(args.avus_proof)
    require(avus_proof["format"] == PRIOR_BATCH_FORMAT and avus_proof["batch"]["batchSha256"] == old_sha,
            "AVUS preflight evidence disagrees with the source batch")
    label_ = label(BLOCK)
    old_block = read_checkpoint(args.avus / "batch", BLOCK, old_sha, set())
    new_block = read_checkpoint(args.remeshed, BLOCK, new_sha, set())
    neighbor = read_checkpoint(args.avus / "batch", (18, 12), old_sha, set())
    require(old_block and new_block and neighbor, "Missing checked AVUS block or boundary neighbor")
    seam = compare_profiles(neighbor["boundaryProfiles"]["north"], new_block["boundaryProfiles"]["south"])
    require(all(row["passed"] for row in seam.values()), "The remeshed road block breaks an existing block seam")
    old_mesh = read_json(args.avus / "batch" / label_ / "mesh.json")
    new_mesh = read_json(args.remeshed / label_ / "mesh.json")
    mask = union_all([bridge_mask(path) for path in bridge_geometry_files])
    terrain_scope = union_all([box(e - 12, n - 12, e + 12, n + 12) for e, n in
                               (row["utm"] for row in patch["changedVertices"])])
    block_scope = box(*new_mesh["boundsUtm"])
    require(block_scope.covers(terrain_scope.union(mask)), "This patch requires more than one native road block")
    replacements, retired, repair = changed_road_sources(old_mesh, new_mesh, mask, terrain_scope, base, args.patched_ground)
    target = args.output.resolve()
    require_new(target)
    with TemporaryDirectory(prefix="berlin-avus-integration-", dir=target.parent) as temp:
        stage = Path(temp) / "editable"
        stage.mkdir()
        rebuilt = stage / "junction-replacement-mesh.json"
        rewritten = stage / "junction-source-mlod"
        write_mesh(rebuilt, {**new_mesh, "tiles": replacements})
        subprocess.run([args.road_exporter, rebuilt, rewritten], check=True)
        assets = []
        for name, row in avus_proof["blocks"].items():
            if row["existingTie"]:
                continue
            directory = args.avus / "mlod" / name
            require(file_sha256(directory / "manifest.json") == row["mlod"]["sha256"], f"Changed AVUS MLOD receipt {name}")
            skip = {item["name"] for item in replacements} | retired if name == label_ else set()
            supplied_road_models(directory, row["meshSha256"], assets, skip)
        supplied_road_models(rewritten, file_sha256(rebuilt), assets, set())
        require(len(assets) == sum(row["models"] for row in avus_proof["blocks"].values() if not row["existingTie"]) - len(retired),
                "Unexpected number of retained AVUS roads")
        assets.extend(bridges)
        combined = stage / "berlinfull.wrp"
        before = set(model_paths(inventory))
        placed, refs = assemble_editable(args.patched_ground, combined, assets, before, base_proof["editableObjectCount"])
        with (stage / "world-models.txt").open("x", encoding="ascii") as file:
            file.writelines(f"{model}\n" for model in sorted(refs))
        for model, _, path, digest in assets:
            out = stage / "source-models" / model
            out.parent.mkdir(parents=True, exist_ok=True)
            copyfile(path, out)
            require(file_sha256(out) == digest, f"MLOD changed while staging: {model}")
        write_json(stage / "verified-world.json", {
            "format": "berlin-avus-huettenweg-editable-world-1", "world": "berlinfull",
            "sourceWrpSha256": base_proof["editableWrpSha256"], "editableWrpSha256": file_sha256(combined),
            "worldModelsSha256": file_sha256(stage / "world-models.txt"), "previousWorldProofSha256": file_sha256(args.base / "verified-world.json"),
            "terrainPatchSha256": file_sha256(args.terrain_patch), "terrain": terrain_proof,
            "preservedObjectCountExact": base_proof["editableObjectCount"], "editableObjectCount": base_proof["editableObjectCount"] + len(placed),
            "surveyedRoadModels": base_proof["surveyedRoadModels"] + len(assets) - len(bridges),
            "surveyedBridgeModels": [*base_proof["surveyedBridgeModels"], *(Path(asset[0]).stem for asset in bridges)],
            "addedPlacements": placed, "addedPlacementKinds": dict(Counter(model.split("/")[3] for model in placed)),
            "modifiedRegularRoadModels": repair, "replacedRoadSourceMeshSha256": file_sha256(rebuilt),
            "neighborSeam": seam, "patchedRoadBlock": label_, "nativeWorldCompilePending": True,
            "enginePlaytestPending": True,
        })
        require_new(target)
        stage.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    ground = commands.add_parser("stage-ground", help="write an isolated copy with only the approved height changes")
    for name in ("base", "reference", "terrain-patch", "output"):
        ground.add_argument("--" + name, type=Path, required=True)
    ground.set_defaults(handler=stage_ground)
    combine = commands.add_parser("compose", help="assemble and verify the source WRP and source road assets")
    for name in ("base", "reference", "patched-ground", "terrain-patch", "bridge-source", "bridge-proof",
                 "avus", "avus-proof", "remeshed", "road-exporter", "output"):
        combine.add_argument("--" + name, type=Path, required=True)
    combine.set_defaults(handler=compose)
    args = parser.parse_args()
    args.handler(args)


if __name__ == "__main__":
    main()
