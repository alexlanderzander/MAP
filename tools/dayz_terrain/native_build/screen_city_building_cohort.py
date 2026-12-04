#!/usr/bin/env python3
"""Screen signed city tiles in one pass over the editable world."""

import argparse
from collections import Counter, defaultdict
from functools import lru_cache
from hashlib import sha256
import json
from math import isfinite
from mmap import ACCESS_READ, mmap
from pathlib import Path
from struct import pack, unpack
import sys
from tempfile import TemporaryDirectory

from shapely import STRtree, union_all
from shapely import make_valid
from shapely.geometry import Polygon, box, shape

from assemble_staged_city_world import compiler_inputs
from audit_measured_wall_placement import FRAME, stock_box
from native_ground import NativeGround
from package_catalog import BuildError, MODEL_LIST, model_paths, require_new, write_json
from prepare_district_city_expansion import doorway, examine_tile, read, require, sha, signed_tile
from stage_wannsee_water_world import WORLD
from street_index import LAYERS, StreetIndex, pages
from verify_city_wrp import IDENTITY, odol_bounds, objects, prefix_end
from verify_world_model_extents import FORMAT as EXTENTS_FORMAT, bound_asset, pinned_models


CLEARANCE = .005


def active_catalog(stage, package):
    package_file = package / "package-proof.json"
    catalog_dir = package / "catalog"
    manifest = catalog_dir / "catalog.json"
    receipt, catalog = read(package_file), read(manifest)
    require(receipt["releaseApproval"] is stage["releaseApproval"] is False
            and stage["modelIndexSha256s"] == catalog["city_model_indexes"]
            and receipt["catalog_sha256"] == sha(manifest),
            "The staged WRP must keep the selected package's exact city namespace")
    tiles, identifiers, classes, paths = set(), set(), set(), set()
    for digest in catalog["city_model_indexes"]:
        index = catalog_dir / f"city-model-index-{digest}.json"
        require(sha(index) == digest, f"Changed signed city model index: {index}")
        for tile in read(index)["tiles"]:
            require(tile["tile"] not in tiles, f"Repeated active shard {tile['tile']}")
            tiles.add(tile["tile"])
            for model in tile["models"]:
                identifiers.add(model["cityGmlId"])
                classes.add(model["className"].casefold())
                paths.add(model["path"])
    return tiles, (identifiers, classes, paths)


def read_candidates(args, stage, ground, street, water):
    active, reserved = active_catalog(stage, args.package)
    plan_path = args.plan / "compiler-batches.json"
    plan = read(plan_path)
    bounds = box(*street.metadata["boundsUtm"])
    tiles, guards, records, native_sources = {}, [], {}, {}
    for item in plan["batches"]:
        batch = args.shards / item["compilerInput"]
        receipt = read(batch / "proof.json")
        require(item["models"] == receipt["verifiedNativeModelCount"], f"Incomplete native batch: {batch}")
        for name in item["tiles"]:
            if args.tile and name not in args.tile:
                continue
            merge = name.lower() in active
            if merge and not args.review_pair_overlaps:
                tiles[name] = {"requiresShardMerge": True, "compiledModels": plan["tiles"][name]["models"]}
                print(f"{name}: existing shard requires a merge", flush=True)
                continue
            staged, models, authoring, physics, source = signed_tile(batch, name, args.geometry, args.mlod)
            require(plan["tiles"][name]["models"] == source["modelsInSignedTile"], "Compiler plan model count changed")
            selected, holds, _ = examine_tile(staged, bounds, models, authoring, physics, source, reserved, ground)
            traffic_ids, transportation = transport_layers(street, source["boundsUtm"])
            for survey, result in selected:
                ident = survey["id"]
                require(ident not in records, f"Repeated CityGML ID across tiles: {ident}")
                model = models[ident]
                odol = batch / "shard/compiled/city" / name.lower() / Path(model["path"]).name
                low, high, center = odol_bounds(odol)
                # The building is placed with the ODOL center relative to its surveyed origin.
                x, y, z = survey["dayzXYZ"]
                pose = IDENTITY + (x + center[0], y + center[1], z + center[2])
                if args.review_pair_overlaps:
                    pose = IDENTITY + unpack("<3f", pack("<3f", *pose[9:]))
                model_body, bottom, top = conservative_box((low, high, center), pose)
                footprint = shape(survey["footprintUtm"])
                body = model_body.union(footprint).buffer(CLEARANCE)
                entry = doorway(survey)
                floor = y + survey["interior"]["entrance"]["localXYZ"][2]
                height = survey["interior"]["entrance"]["clearHeightM"]
                overlaps = [traffic_ids[index] for index in sorted(transportation.query(footprint, predicate="intersects"))
                            if transportation.geometries[index].intersection(footprint).area > .001]
                water_contacts = []
                if water is not None:
                    water_ids, water_features = water
                    for index in sorted(water_features.query(footprint, predicate="intersects")):
                        if footprint.intersection(water_features.geometries[index]).area > .001:
                            water_contacts.append(water_ids[index])
                records[ident] = result | {"tile": name, "dayzXYZ": survey["dayzXYZ"],
                                           "projectedTrafficContacts": overlaps, "worldContacts": [],
                                           "candidateContacts": [], "projectedWaterContacts": water_contacts}
                guards.extend(((ident, "body", body, bottom, top), (ident, "entrance", entry, floor + .04, floor + height)))
                if args.review_pair_overlaps and center == (0, 0, 0):
                    name_in_tile = authoring[ident]["name"]
                    source_file = args.mlod / name / authoring[ident]["file"]
                    native_sources[ident] = (source_file, odol, pose, footprint, model, physics[name_in_tile])
            tiles[name] = source | {"requiresShardMerge": merge, "sourceCandidates": len(selected), "sourceHolds": dict(holds)}
            print(f"{name}: {len(selected)} native candidates, {sum(holds.values())} source holds", flush=True)
    require(not args.tile or set(args.tile) == tiles.keys(), "Some requested tiles are absent from this compiler plan")
    return plan, tiles, guards, records, native_sources


def transport_layers(street, scope):
    layers = [source for key, source in LAYERS if key != "sidewalk"]
    features = [(f"{layer}:{fid}", polygon) for layer in layers for fid, polygon in street.features(layer, scope)]
    return [key for key, _ in features], STRtree([polygon for _, polygon in features])


def official_water(manifest):
    data = read(manifest)
    require(data["crs"] == "EPSG:25833" and tuple(data["bounds"]) == FRAME,
            "Water authority must use the exact BerlinFull frame")
    source = data["sources"]["water"]
    rows = [(feature["id"], make_valid(shape(feature["geometry"]))) for feature in pages(manifest.parent, source)]
    require(len(rows) == source["expected_features"] == len({key for key, _ in rows})
            and all(geometry.area > 0 for _, geometry in rows), "Incomplete or invalid official water outlines")
    return [key for key, _ in rows], STRtree([geometry for _, geometry in rows])


@lru_cache(maxsize=16384)
def local_bounds(bounds):
    low, high, center = bounds
    # Overbound both placement-origin conventions used in source/export readbacks.
    return (tuple(lo - max(c, 0) for lo, c in zip(low, center, strict=True)),
            tuple(hi - min(c, 0) for hi, c in zip(high, center, strict=True)))


def conservative_box(bounds, pose):
    return stock_box(*local_bounds(bounds), pose)


def near_window(extent, pose, window):
    low, high = local_bounds(extent)
    x, z = FRAME[0] + pose[9], FRAME[1] + pose[11]
    rx = sum(max(abs(a), abs(b)) * abs(t) for a, b, t in zip(low, high, pose[0:9:3], strict=True))
    rz = sum(max(abs(a), abs(b)) * abs(t) for a, b, t in zip(low, high, pose[2:9:3], strict=True))
    west, south, east, north = window
    return west - rx <= x <= east + rx and south - rz <= z <= north + rz


def screen_existing(wrp, stage, guard_rows, records, native, expected_custom):
    bounds = STRtree([item[2] for item in guard_rows])
    window = tuple(min(g[2].bounds[i] for g in guard_rows) if i < 2 else max(g[2].bounds[i] for g in guard_rows)
                   for i in range(4))
    counts = Counter()
    ids = set()
    with wrp.open("rb") as file, mmap(file.fileno(), 0, access=ACCESS_READ) as data, memoryview(data) as view:
        start = prefix_end(data)
        checksum = sha256(view[:start])
        for ident, model, pose, raw in objects(data, start):
            require(ident not in ids and all(map(isfinite, pose)), f"Invalid installed WRP placement {ident}")
            ids.add(ident)
            counts[model] += 1
            checksum.update(raw)
            extent = native(model)
            if not near_window(extent, pose, window):
                continue
            mask, low, high = conservative_box(extent, pose)
            for index in sorted(bounds.query(mask, predicate="intersects")):
                case, role, _, bottom, top = guard_rows[index]
                if max(low, bottom) <= min(high, top):
                    records[case]["worldContacts"].append({"wrpId": ident, "model": model, "guard": role})
        checksum.update(view[-56:])
    actual_custom = {name for name in counts if name.startswith("riffy/berlinfull/models/")}
    require(len(ids) == stage["editableObjectCount"] and actual_custom == expected_custom
            and len(counts) == stage.get("nativeReferencesIncludingStock", len(counts))
            and checksum.hexdigest() == stage["editableWrpSha256"], "Exact editable WRP placement readback failed")
    return len(ids), len(counts)


def screen_candidate_contacts(guards, records, exact_body=None):
    footprints = STRtree([row[2] for row in guards])
    for i, (ident, role, mask, lower, upper) in enumerate(guards):
        for j in sorted(footprints.query(mask, predicate="intersects")):
            if j <= i:
                continue
            other, other_role, other_mask, other_lower, other_upper = guards[j]
            if (ident == other or (role != "body" and other_role != "body")
                    or max(lower, other_lower) > min(upper, other_upper)
                    or mask.intersection(other_mask).area <= .001):
                continue
            if exact_body is not None:
                exact = exact_body(ident, mask) if role == "body" else mask
                other_exact = exact_body(other, other_mask) if other_role == "body" else other_mask
                if exact.intersection(other_exact).area <= .001:
                    continue
            records[ident]["candidateContacts"].append({"cityGmlId": other, "guard": role, "otherGuard": other_role})
            records[other]["candidateContacts"].append({"cityGmlId": ident, "guard": other_role, "otherGuard": role})


def reviewed_body(source, envelope):
    from verify_fischerhuettenweg_world import binary_lods

    mlod, odol, pose, footprint, model, physics = source
    require(physics["verification"] == "city_odol_exact_physics_v1" and physics["status"] == "verified"
            and sha(mlod) == physics["mlodSha256"] == model["mlodSha256"]
            and sha(odol) == physics["odolSha256"] == model["odolSha256"],
            f"Exact native Physics source changed: {mlod.name}")
    faces = binary_lods(mlod, pose)["geometry"]
    lod, = (row for row in physics["physicsLods"] if row["resolution"] == "Geometry")
    require(len(faces) == lod["faces"], f"Native Geometry face count changed: {mlod.name}")
    projections = [Polygon([point[:2] for point in face]) for face in faces]
    body = union_all([footprint, *(polygon for polygon in projections if polygon.area > 1e-8)])
    require(body.is_valid and envelope.covers(body), f"Exact collision projects outside its native bounds: {mlod.name}")
    return body


def select_compatible(records):
    neighbors = {ident: {contact["cityGmlId"] for contact in row["candidateContacts"]}
                 for ident, row in records.items()}
    selected = set()
    for ident in sorted(records, key=lambda key: (len(neighbors[key]), records[key]["interiorMode"] != "ground_floor", key)):
        if selected.isdisjoint(neighbors[ident]):
            selected.add(ident)
    for ident, row in records.items():
        contacts = row["candidateContacts"]
        row["candidateContacts"] = [contact for contact in contacts if contact["cityGmlId"] in selected]
        row["unselectedCandidateContacts"] = [contact for contact in contacts if contact["cityGmlId"] not in selected]
    return selected


def screen(args):
    require_new(args.output)
    stage_file = args.stage / "stage-proof.json"
    stage = read(stage_file)
    wrp = args.stage / WORLD
    pins = compiler_inputs(args.stage)
    listing = args.stage / MODEL_LIST
    require(pins[WORLD] == stage["editableWrpSha256"] and sha(listing) == stage["worldModelsSha256"],
            "Editable WRP input, model list and stage receipts differ")
    pinned = pinned_models(pins)
    atlas = read(args.extents)
    require(atlas["format"] == EXTENTS_FORMAT and atlas["globalModelBoundsComplete"] is True,
            "Use a previously verified native model extent atlas")

    @lru_cache(maxsize=None)
    def native(model):
        require(model in pinned, f"Current world model without a pinned path: {model}")
        cached = atlas["models"].get(model)
        asset, checksum = pinned[model]
        if cached and cached["sha256"] == checksum:
            return tuple(map(tuple, cached["bounds"]))
        result, error = bound_asset(args.stage, asset, checksum)
        require(error is None, f"Missing verified current bounds for {model}: {error}")
        return tuple(map(tuple, result["bounds"]))

    water = official_water(args.water_manifest) if args.water_manifest else None
    with NativeGround(wrp, FRAME) as ground, StreetIndex(args.streets) as street:
        plan, tiles, guards, records, native_sources = read_candidates(args, stage, ground, street, water)
        street_sha = street.receipt_sha256
    require(guards, "No signed candidates from inactive city shards")
    scanned, models = screen_existing(wrp, stage, guards, records, native, set(model_paths(listing)))
    placement_strategy = None
    if args.review_pair_overlaps:
        eligible = {ident: row for ident, row in records.items() if not (row["worldContacts"]
                    or row["projectedTrafficContacts"] or row["projectedWaterContacts"])}
        exact = {}

        def exact_body(ident, broad):
            if ident not in exact and ident in native_sources:
                exact[ident] = reviewed_body(native_sources[ident], broad)
            return exact.get(ident, broad)

        screen_candidate_contacts([guard for guard in guards if guard[0] in eligible], records, exact_body)
        compatible = select_compatible(eligible)
        placement_strategy = {"mode": "refine_verified_native_collision_pairs", "exactBodyReadbacks": len(exact),
                              "eligibleBeforePairScreen": len(eligible), "compatibleCandidates": len(compatible)}
    else:
        screen_candidate_contacts(guards, records)
    clear = defaultdict(list)
    for ident, row in records.items():
        if not (row["worldContacts"] or row["projectedTrafficContacts"] or row["candidateContacts"]
                or row["projectedWaterContacts"]):
            clear[row["tile"]].append(ident)
    proof = {
        "format": "berlin-bulk-native-building-placement-screen-1", "parentStageProofSha256": sha(stage_file),
        "editableWorldSha256": stage["editableWrpSha256"], "nativeExtentAtlasSha256": sha(args.extents),
        "streetIndexReceiptSha256": street_sha, "signedPlanSha256": sha(args.plan / "compiler-batches.json"),
        "officialWaterManifestSha256": sha(args.water_manifest) if args.water_manifest else None,
        "signedSourceModels": plan["verifiedModels"], "worldPlacementsRead": scanned, "worldPathsRead": models,
        "tileResults": tiles, "clearByTile": dict(clear), "buildingResults": records,
        "staticScope": "Measured footprints, authored door approach and conservative native world envelopes",
        "pending": ["detailed terrain checks", "placement and game play"]
        + ([] if water is not None else ["official water contacts"]),
        "placementApproved": False, "releaseApproval": False,
    }
    if placement_strategy is not None:
        proof["placementStrategy"] = placement_strategy
    with TemporaryDirectory(prefix="berlin-centre-screen-", dir=args.output.parent) as temp:
        result = Path(temp) / "proof.json"
        write_json(result, proof)
        args.output.hardlink_to(result)
    print(f"{sum(map(len, clear.values()))} of {len(records)} candidates pass the existing-world and traffic screens")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("stage", "package", "plan", "shards", "geometry", "mlod", "streets", "extents", "output"):
        parser.add_argument("--" + key, type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--water-manifest", type=Path)
    parser.add_argument("--tile", action="append", help="Limit this screen to named source tiles")
    parser.add_argument("--review-pair-overlaps", action="store_true", help="Refine eligible building pairs against verified native collision")
    try:
        screen(parser.parse_args())
    except (BuildError, KeyError, TypeError, ValueError, OSError) as exc:
        sys.exit(f"Berlin native building screening: {exc}")


if __name__ == "__main__":
    main()
