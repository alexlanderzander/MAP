#!/usr/bin/env python3
"""Bind measured Roadway source to a reviewed world and stage an append-only WRP."""

import argparse
from collections import Counter
from itertools import product
from math import isfinite
from mmap import ACCESS_READ, mmap
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from shapely import union_all
from shapely.geometry import MultiPoint, Polygon

from append_verified_roads import ROAD_NAME, ROAD_PREFIX, WRP_END_BYTES, terrain_digest, verify_append
from assemble_staged_city_world import compiler_inputs
from package_catalog import BuildError, checked_file, model_paths, read_json, require_new, write_json
from stage_reviewed_city_world import RECEIPT, require, sha
from stage_wannsee_water_world import WORLD
from verify_city_wrp import OBJECT, ORIGIN, objects, prefix_end
from verify_world_model_extents import FORMAT as EXTENT_FORMAT, bound_asset, pinned_models


# city_import's unrotated matrix stores -0.0 on the up vector's north component.
ROAD_MATRIX = (1.0, 0.0, 0.0, 0.0, 1.0, -0.0, 0.0, 0.0, 1.0)


def reviewed_source(review, surveyed_world_sha):
    mesh_path = review / "mesh.json"
    proof_path = review / "replayed-model-proof.json"
    manifest_path = review / "mlod" / "manifest.json"
    mesh, proof, manifest = map(read_json, (mesh_path, proof_path, manifest_path))
    require(mesh["world"] == manifest["world"] == "berlinfull"
            and mesh["horizontalCrs"] == "EPSG:25833" and mesh["terrainSha256"] == manifest["terrainSha256"] == surveyed_world_sha
            and proof["meshSha256"] == manifest["sourceManifestSha256"] == sha(mesh_path)
            and proof["classifiedAlsRestorationSha256"] == mesh["classifiedAlsRestorationSha256"]
            == sha(review / "classified-als-restoration.json")
            and proof["sourceScreenSha256"] == mesh["fullWidthScreenSha256"] == sha(review / "full-width-screen.json")
            and proof["placementTsvSha256"] == sha(review / "mlod" / "placements.tsv")
            and manifest["status"] == "mlod_source_readback_only"
            and proof["currentWrpModified"] is False and proof["vehicleRuntimeVerified"] is False,
            "The exact source placement, terrain and pavement checks must agree")
    tiles = {row["name"]: row for row in mesh["tiles"]}
    require(len(tiles) == len(mesh["tiles"]) == len(manifest["tiles"]) > 0, "Invalid source road inventory")
    rows, faces = [], []
    for row in sorted(manifest["tiles"], key=lambda row: row["name"]):
        name, model = row["name"], row["model"]
        tile = tiles.pop(name)
        require(ROAD_NAME.fullmatch(name) and model == f"{ROAD_PREFIX}/{name}.p3d"
                and row["file"] == f"models/{name}.p3d" and tile["dayzXYZ"] == row["dayzXYZ"]
                and row["sha256"] == proof["testedModelsAndHashes"][model] == sha(review / "mlod" / row["file"])
                and row["triangles"] == len(tile["faces"]) > 0,
                f"The reviewed model or surveyed position changed: {name}")
        with (review / "mlod" / row["file"]).open("rb") as stream:
            require(stream.read(4) == b"MLOD", f"Expected an editable road source: {name}")
        east, north, elevation = tile["originUtm"]
        x, y, z = row["dayzXYZ"]
        require(max(abs(east - ORIGIN[0] - x), abs(north - ORIGIN[1] - z), abs(elevation - y)) <= 0.002,
                f"The placed source no longer matches the survey coordinate frame: {name}")
        for face in tile["faces"]:
            points = [tile["vertices"][index] for index in face]
            require(len(face) == 3 and all(isfinite(axis) for point in points for axis in point), "Invalid source triangle")
            faces.append(Polygon([(east + dx, north + dy) for dx, dy, _ in points]))
        rows.append(row)
    footprint = union_all(faces)
    require(len(faces) == proof["roadwayTriangles"] and set(proof["testedModelsAndHashes"]) == {row["model"] for row in rows}
            and abs(footprint.area - proof["officialClipM2"]) < 0.005 and footprint.is_valid,
            "The guarded footprint must match the measured Roadway triangles")
    return rows, footprint


def local_intervals(bounds):
    low, high, centre = bounds
    require(all(isfinite(axis) for axis in (*low, *high, *centre)) and all(a <= b for a, b in zip(low, high, strict=True)),
            "Invalid native header bounds")
    # Enclose both centre conventions observed in native model headers.
    return tuple((a - max(c, 0), b - min(c, 0)) for a, b, c in zip(low, high, centre, strict=True))


def projected_limits(intervals, pose, axis, origin):
    lower = upper = origin + pose[9 + axis]
    for offset, (lo, hi) in enumerate(intervals):
        coefficient = pose[offset * 3 + axis]
        p, q = coefficient * lo, coefficient * hi
        lower += min(p, q)
        upper += max(p, q)
    return lower, upper


def screen_world(data, footprint, base, atlas, pins):
    declared = pinned_models(pins)
    bounds = {}
    atlas_models = atlas["models"]
    for name, row in atlas_models.items():
        relative, digest = declared[name]
        require(row["sha256"] == digest and row["compilerPath"] == relative.as_posix(), f"Inherited model pin changed: {name}")
        bounds[name] = local_intervals(row["bounds"])
    left, bottom, right, top = footprint.bounds
    observed, added_models, overlapping = Counter(), set(), []
    maximum = nearby = 0
    for ident, model, pose, _ in objects(data, prefix_end(data)):
        require(all(isfinite(axis) for axis in pose), f"Invalid world transform at object {ident}")
        maximum = max(maximum, ident)
        observed[model] += 1
        if model not in bounds:
            candidate, error = bound_asset(base, *declared[model])
            require(error is None, f"New model lacks exact native bounds: {model} ({error})")
            bounds[model] = local_intervals(candidate["bounds"])
            added_models.add(model)
        local = bounds[model]
        low, high = projected_limits(local, pose, 0, ORIGIN[0])
        if high < left or low > right:
            continue
        low, high = projected_limits(local, pose, 2, ORIGIN[1])
        if high < bottom or low > top:
            continue
        nearby += 1
        x, _, z = pose[9:]
        projected = MultiPoint([(ORIGIN[0] + x + pose[0] * a + pose[3] * b + pose[6] * c,
                                 ORIGIN[1] + z + pose[2] * a + pose[5] * b + pose[8] * c)
                                for a, b, c in product(*local)]).convex_hull
        if projected.intersects(footprint):
            overlapping.append({"wrpId": ident, "model": model, "intersectionM2": projected.intersection(footprint).area})
    require(not overlapping, f"The Roadway footprint intersects retained native model envelopes: {overlapping[:10]}")
    require(all(observed[name] == row["instances"] for name, row in atlas_models.items()), "Inherited model instances changed")
    return observed, added_models, maximum, nearby


def stage(base, surveyed, extents_path, review, importer, target):
    require_new(target)
    original, predecessor = base / WORLD, surveyed / WORLD
    base_file, survey_file = base / "stage-proof.json", surveyed / "stage-proof.json"
    recorded, survey, atlas = map(read_json, (base_file, survey_file, extents_path))
    require(recorded["format"] == survey["format"] == RECEIPT
            and recorded["parentCompilerStageProofSha256"] == sha(survey_file) == atlas["compilerStageProofSha256"]
            and recorded["editableWrpSha256"] == sha(original)
            and survey["editableWrpSha256"] == atlas["editableWrpSha256"] == sha(predecessor)
            and atlas["compilerInputLedgerSha256"] == sha(surveyed / "inputs.sha256"), "Staged and surveyed worlds do not match")
    require(atlas["format"] == EXTENT_FORMAT and atlas["globalModelBoundsComplete"] is True and not atlas["unresolvedModels"]
            and atlas["counts"]["worldObjects"] == survey["editableObjectCount"]
            and recorded["terrainAndMaterialPrefixSha256"] == survey["terrainAndMaterialPrefixSha256"]
            == terrain_digest(original) == terrain_digest(predecessor), "The complete bounds and terrain evidence must be retained")
    roads, footprint = reviewed_source(review, survey["editableWrpSha256"])
    with TemporaryDirectory(prefix="measured-road-append-", dir=target.parent) as temp:
        result = Path(temp) / "road-world"
        result.mkdir()
        output = result / "berlinfull.wrp"
        with (original.open("rb") as base_file_in, predecessor.open("rb") as old_file,
              mmap(base_file_in.fileno(), 0, access=ACCESS_READ) as data, mmap(old_file.fileno(), 0, access=ACCESS_READ) as earlier,
              memoryview(data) as current, memoryview(earlier) as previous):
            inherited_end = len(earlier) - WRP_END_BYTES
            require(current[:inherited_end] == previous[:inherited_end] and data[-WRP_END_BYTES:] == earlier[-WRP_END_BYTES:],
                    "Existing object bytes changed after the road survey")
            instances, added_models, last_id, nearby = screen_world(data, footprint, base, atlas, compiler_inputs(base))
            road_paths = {row["model"] for row in roads}
            require(sum(instances.values()) == recorded["editableObjectCount"] and road_paths.isdisjoint(instances),
                    "The road paths must be unique additions to the full retained world")
            with output.open("xb") as stream:
                stream.write(current[:-WRP_END_BYTES])
                for offset, row in enumerate(roads, 1):
                    path = row["model"].replace("/", "\\").encode("ascii")
                    stream.write(OBJECT.pack(*ROAD_MATRIX, *row["dayzXYZ"], last_id + offset, len(path), 0))
                    stream.write(path)
                stream.write(current[-WRP_END_BYTES:])
        verify_append(original, output, [(row, None) for row in roads], recorded["editableObjectCount"])
        references = result / "world-models.txt"
        subprocess.run([importer, "world-models", output, references], check=True)
        require(set(model_paths(references)) == set(model_paths(base / "world-models.txt")) | road_paths,
                "Unexpected editable world model inventory")
        write_json(result / "proof.json", {
            "format": "berlin-measured-road-source-world-1", "nativePlaybackVerified": False, "releaseApproval": False,
            "expectedNativeModelCentreXYZ": [0, 0, 0], "baseStageSha256": sha(base_file),
            "baseEditableWrpSha256": recorded["editableWrpSha256"], "editableWrpSha256": sha(output),
            "terrainAndMaterialPrefixSha256": recorded["terrainAndMaterialPrefixSha256"],
            "worldModelsSha256": sha(references), "roadSourceManifestSha256": sha(review / "mlod" / "manifest.json"),
            "roadReadbackSha256": sha(review / "replayed-model-proof.json"), "parentExtentIndexSha256": sha(extents_path),
            "preservedObjectCountExact": recorded["editableObjectCount"], "editableObjectCount": sum(instances.values()) + len(roads),
            "screenedWorldInstances": sum(instances.values()), "newlyBoundModelPaths": len(added_models),
            "comparedNearbyNativeEnvelopes": nearby, "roadPaths": sorted(road_paths), "roadwayFootprintM2": footprint.area,
        })
        require_new(target)
        result.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "surveyed", "extents", "review", "importer", "output"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    args = parser.parse_args()
    try:
        stage(args.base, args.surveyed, args.extents, args.review, args.importer, args.output)
    except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Cannot stage the measured Roadway: {error}\n")
    print(args.output / "proof.json")


if __name__ == "__main__":
    main()
