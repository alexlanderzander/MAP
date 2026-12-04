#!/usr/bin/env python3
"""Extend the installed ivy palette on the exact surveyed Haus Huth facade."""

import argparse
import csv
from hashlib import sha256
from math import atan2, degrees, hypot
from mmap import ACCESS_READ, mmap
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from shapely import union_all
from shapely.geometry import box

from package_catalog import BuildError, MODEL_LIST, model_paths, read_json, require_new, write_json
from prepare_huth_facade_ivy import FRAME, MODEL_ROOT, facade_panel, ivy_patch, stock_box, verify_append
from street_index import LAYERS, StreetIndex
from verify_city_wrp import digest, objects, odol_bounds, prefix_end, require


# Extend each established growth cluster upward and into its adjacent masonry.
# Dimensions and attachment orientation come from the selected installed model.
DESIGN = (
    (1, "ivy_d", .72, 5.20, 9.95),
    (1, "ivy_c", .85, 7.01, 7.95),
    (1, "ivy_dry_b", .90, 6.48, 11.90),
    (1, "ivy_b", .80, 5.32, 13.42),
    (1, "ivy_dry_f", .80, 4.08, 12.87),
    (2, "ivy_f", .62, 16.85, 9.92),
    (2, "ivy_dry_f", .90, 18.87, 11.60),
    (2, "ivy_c", .72, 17.80, 11.71),
    (2, "ivy_b", .70, 19.87, 6.70),
)


def inherited_scene(args, world):
    stage_file = args.world / "stage-proof.json"
    package_file = args.package / "package-proof.json"
    seed_file = args.ivy_world / "proof.json"
    cluster_file = args.cluster_plan / "proof.json"
    merged_file = args.cluster_world / "proof.json"
    resources_file = args.cluster_world / "haus-huth-ivy-resources.json"
    stage, package, seed, cluster, merged, resources, door, dependencies = map(
        read_json, (stage_file, package_file, seed_file, cluster_file, merged_file, resources_file, args.door_proof,
                    args.dependencies))
    world_hash = digest(world)
    require(stage["releaseApproval"] is package["releaseApproval"] is False
            and stage["editableWrpSha256"] == package["editableWrpSha256"] == world_hash
            and package["compilerStageProofSha256"] == digest(stage_file)
            and seed["photoOpeningProofSha256"] == digest(args.photo)
            and seed["authoredFacadeMlodSha256"] == digest(args.facade)
            and cluster["initialIvyProofSha256"] == digest(seed_file)
            and merged["ivyResourceManifestSha256"] == digest(resources_file)
            and resources["sourceProofSha256"] == digest(cluster_file)
            and stage["resourcesSha256"] == digest(args.dependencies)
            and package["terrainRuntimeConfigSha256"] == dependencies["newRuntimeConfigSha256"]
            and "DZ_Plants_Bliss" in dependencies["newRequiredAddons"],
            "The exact signed Berlin parent and surveyed facade sources must agree")

    original = {row["worldObjectId"]: row for row in seed["newObjects"]}
    later = {row["id"]: row for row in cluster["newObjects"]}
    merged_objects = merged["ivyObjects"]
    require(len(original) == 2 and len(later) == 12 and later.keys() == merged_objects.keys(),
            "The two ivy clusters must have their verified fourteen inherited placements")
    expected = {**original, **{row["worldObjectId"]: row for row in merged_objects.values()}}
    facade_id = seed["huthObjectId"]
    with world.open("rb") as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as wrp:
        wanted = expected.keys() | {facade_id}
        actual = {ident: (model, pose, sha256(raw).hexdigest())
                  for ident, model, pose, raw in objects(wrp, prefix_end(wrp)) if ident in wanted}
    require(actual.keys() == wanted
            and all((actual[ident][0], actual[ident][2]) == (row["model"], row["worldRecordSha256"])
                    for ident, row in expected.items()), "An inherited ivy model or transform has changed")
    facade, pose, _ = actual[facade_id]
    require(Path(facade).name == args.facade.name
            and digest(args.world / "project" / facade) == door["changedMembers"][args.facade.name]["after"]
            and door["signatureVerifiedWithFixtureKey"] is True,
            "The exact signed native facade model must match the measured model")

    grouped = {number: [box(*row["facadeAlongHeightBounds"])]
               for number, row in enumerate(seed["newObjects"], 1)}
    for row in later.values():
        grouped[row["cluster"]].append(box(*row["facadeAlongHeightBounds"]))
    pins = {"parentSignedPackageProofSha256": digest(package_file), "parentEditableWrpSha256": world_hash,
            "photoOpeningProofSha256": digest(args.photo), "parentIvyPlacementsProofSha256": digest(merged_file),
            "doorPackageProofSha256": digest(args.door_proof), "facadeObjectId": facade_id}
    return pose, stage, grouped, pins


def ivy_assets(screen, target):
    receipt = read_json(screen / "proof.json")
    require(receipt["format"] == "riffy-installed-ivy-forms-offline-screen-1"
            and receipt["roles"].keys() == {"server", "client"}, "Invalid stock ivy model screen")
    paths = {}
    assets = {}
    target = target / MODEL_ROOT
    target.mkdir(parents=True)
    for name in sorted({row[1] for row in DESIGN}):
        path = f"{MODEL_ROOT}/{name}.p3d"
        paths[path] = {}
        side = {}
        for role, review in receipt["roles"].items():
            record = review["models"][name]
            local = screen / role / f"{name}.p3d"
            require(digest(local) == record["sha256"] and not record["nonEmptyColliderLods"]
                    and all(not lod["vertices"] and not lod["faces"] for lod in record["independentColliderCounts"])
                    and all(review["auxiliaries"][resource]["status"] == "hashed_exact"
                            for resource in record["observedStockDependencies"]),
                    f"Model or collision and material proof differs for {role} {name}")
            side[role] = odol_bounds(local)
            paths[path][role] = record["sha256"]
            if role == "server":
                shutil.copyfile(local, target / local.name)
        require(side["server"] == side["client"] and side["server"][2] == (0, 0, 0),
                f"The stock client/server placements would have different bounds: {name}")
        assets[name] = side["server"]
    return assets, paths


def dry_patch(name, scale, along, lower, origin, tangent, outward, building_y, native):
    low, high, _ = native
    # These strands are already upright in model space. A small exterior offset
    # avoids co-planarity with the measured masonry.
    offset = .10 + high[2] * scale
    x = origin[0] + tangent[0] * along + outward[0] * offset - FRAME[0]
    z = origin[1] + tangent[1] * along + outward[1] * offset - FRAME[1]
    y = building_y + lower - low[1] * scale
    matrix = tuple(value * scale for value in (tangent[0], 0, tangent[1], 0, 1, 0, -outward[0], 0, -outward[1]))
    return {"model": f"{MODEL_ROOT}/{name}.p3d", "anchorDayzXYZ": [x, y, z], "pitch": 0, "scale": scale,
            "yaw": degrees(atan2(-tangent[1], tangent[0])), "nativeBasisAndAnchor": matrix + (x, y, z),
            "facadeAlongHeightBounds": [along + low[0] * scale, lower, along + high[0] * scale,
                                         lower + (high[1] - low[1]) * scale]}


def layout(panel, origin, tangent, outward, building_y, occupied, assets, streets):
    rows = []
    baseline = union_all(occupied[1] + occupied[2]).area
    for number, (cluster, name, scale, center, lower) in enumerate(DESIGN, 1):
        native = assets[name]
        low, high, _ = native
        along = center - (low[0] + high[0]) * scale / 2
        if name.startswith("ivy_dry_"):
            row = dry_patch(name, scale, along, lower, origin, tangent, outward, building_y, native)
        else:
            row = ivy_patch(name, scale, along, lower, panel, origin, tangent, outward, building_y, native)
        rect = box(*row["facadeAlongHeightBounds"])
        overlap = rect.intersection(union_all(occupied[1] + occupied[2])).area / rect.area
        require(panel.covers(rect) and overlap <= .32 and min(rect.distance(old) for old in occupied[cluster]) <= .55,
                f"Ivy {number} {name} has no clear connected masonry (fractional overlap {overlap:.3f})")
        footprint, _, _ = stock_box(low, high, row["nativeBasisAndAnchor"])
        require(not any(footprint.intersects(shape) for kind, layer in LAYERS if kind != "sidewalk" or lower <= 2.2
                        for _, shape in streets.features(layer, footprint.bounds)),
                f"Ivy {number} {name} touches a protected traffic footprint")
        row.update(id=f"haus_huth_variety_{number:02d}", cluster=cluster, existingPanelOverlapFraction=overlap)
        rows.append(row)
        occupied[cluster].append(rect)
    return rows, baseline, union_all(occupied[1] + occupied[2]).area


def eastern_rows(folder, pins, stock_hashes, streets, huth):
    proof_file = folder / "proof.json"
    proof = read_json(proof_file)
    require(proof["format"] == "riffy-berlin-305337-east-stock-ivy-facade-plan-1"
            and proof["parentEditableWrpSha256"] == pins["parentEditableWrpSha256"]
            and proof["exactSignedPrivatePackageSha256"] == pins["parentSignedPackageProofSha256"]
            and proof["worldWritten"] is proof["releaseApproval"] is False
            and Path(proof["streetIndex"]["path"]).resolve() == streets
            and proof["placementsSha256"] == digest(folder / "placements.tsv"),
            "The reviewed eastern facade must be on the exact same world and street data")
    rows = []
    for row in proof["placements"]:
        hashes = stock_hashes[row["model"]]
        require(hashes["server"] == row["serverStockODOLSha256"] and hashes["client"] == row["clientStockODOLSha256"],
                f"The eastern facade contains a different stock asset: {row['id']}")
        rows.append(row | {"nativeBasisAndAnchor": row["nativeTransformF32"]})
    separation = min(hypot(a["anchorDayzXYZ"][0] - b["anchorDayzXYZ"][0],
                           a["anchorDayzXYZ"][2] - b["anchorDayzXYZ"][2]) for a in huth for b in rows)
    require(len(rows) == proof["stockPlacementCount"] and separation > 20,
            "The eastern placements must be complete and clear of the Haus Huth overlay")
    return rows, {"easternFacadePlacementProofSha256": digest(proof_file),
                  "easternFacadeObjectId": proof["building"]["wrpObjectId"],
                  "easternPlacements": len(rows), "sceneSeparationM": separation}


def build(args):
    require_new(args.output)
    world = args.world / "project/riffy/berlinfull/berlinfull.wrp"
    pose, stage, occupied, pins = inherited_scene(args, world)
    panel, origin, tangent, outward = facade_panel(read_json(args.photo), args.facade, pose)
    with TemporaryDirectory(prefix="huth-variety-", dir=args.output.parent) as tmp:
        result = Path(tmp) / "ready"
        result.mkdir()
        model_root = result / "model-root"
        assets, stock_hashes = ivy_assets(args.screen, model_root)
        with StreetIndex(args.streets) as street:
            rows, previous_area, new_area = layout(panel, origin, tangent, outward, pose[10], occupied, assets, street)
            street_sources = street.metadata["sources"]
        huth_count = len(rows)
        east = {}
        if args.eastern_facade:
            more, east = eastern_rows(args.eastern_facade, pins, stock_hashes, args.streets, rows)
            rows.extend(more)
        table = result / "placements.tsv"
        with table.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
            writer.writerow(("id", "model", "x", "y", "z", "yaw", "scale", "pitch", "roll", "height"))
            writer.writerows((row["id"], row["model"], *row["anchorDayzXYZ"], row["yaw"], row["scale"],
                              row["pitch"], 0, "") for row in rows)
        plan = result / "import-plan.json"
        write_json(plan, {"version": 1, "source_wrp_sha256": pins["parentEditableWrpSha256"],
                          "placements": [table.name], "remove_ids": []})
        successor = result / "berlinfull.wrp"
        subprocess.run((args.importer, "compose", world, plan, model_root, successor), check=True)
        require(verify_append(world, successor, rows) == stage["editableObjectCount"],
                "The inherited native object count has changed")
        listing = result / MODEL_LIST
        subprocess.run((args.importer, "world-models", successor, listing), check=True)
        require(set(model_paths(listing)) == set(model_paths(args.world / MODEL_LIST)),
                "The installed ivy changed the custom model list")
        write_json(result / "proof.json", {
            "format": "berlin-diverse-facade-ivy-editable-1", **pins, **east, "releaseApproval": False,
            "stockAssetsScreenSha256": digest(args.screen / "proof.json"), "stockAssetSha256BySide": stock_hashes,
            "carrierCfgPatch": "DZ_Plants_Bliss", "streetSourceReceipts": street_sources,
            "previousHuthPlacements": 14, "newHuthPlacements": huth_count, "newPlacements": len(rows),
            "previousPanelEnvelopeM2": previous_area, "newPanelEnvelopeM2": new_area,
            "editableWrpSha256": digest(successor), "editableObjectCount": stage["editableObjectCount"] + len(rows),
            "terrainAndInheritedObjectBytesIdentical": True, "placementsSha256": digest(table),
            "worldModelsSha256": digest(listing), "nativeVisualCheckPending": True, "objects": rows,
        })
        require_new(args.output)
        result.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("world", "package", "dependencies", "ivy-world", "cluster-plan", "cluster-world", "photo", "facade", "door-proof",
                 "screen", "streets", "importer", "output"):
        parser.add_argument("--" + name, type=lambda path: Path(path).resolve(), required=True)
    parser.add_argument("--eastern-facade", type=lambda path: Path(path).resolve())
    try:
        build(parser.parse_args())
    except (BuildError, OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(2, f"Haus Huth ivy extension: {error}\n")


if __name__ == "__main__":
    main()
