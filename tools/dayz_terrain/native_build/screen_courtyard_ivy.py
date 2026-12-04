#!/usr/bin/env python3
"""Screen a courtyard ivy design against the entire inherited Berlin scene."""

import argparse
from functools import lru_cache
from hashlib import sha256
from mmap import ACCESS_READ, mmap
from pathlib import Path

from shapely import STRtree, union_all
from shapely.geometry import LineString, box, mapping, shape

from assemble_staged_city_world import compiler_inputs
from audit_measured_wall_placement import stock_box
from package_catalog import read_json, write_json
from screen_city_building_cohort import conservative_box, near_window, official_water
from stage_reviewed_city_world import require, sha
from stage_wannsee_water_world import WORLD
from street_index import FRAME, LAYERS, StreetIndex
from verify_city_wrp import canonical, objects, odol_bounds, prefix_end


OBJECT_MARGIN_M = .025
OPENING_MARGIN_M = .35


def model_bounds(args, prior, pins):
    models = {canonical(path.relative_to("project").as_posix()): (args.stage / path, digest)
              for path, digest in pins.items() if path.parts[0] == "project" and path.suffix.casefold() == ".p3d"}

    @lru_cache(maxsize=None)
    def lookup(name):
        require(name in models, f"No sealed compiler model for {name}")
        file, digest = models[name]
        cached = prior.get(name)
        if cached and cached["sha256"] == digest:
            return tuple(tuple(value) for value in cached["bounds"])
        require(sha(file) == digest, f"Changed compiler model {name}")
        return odol_bounds(file)

    return lookup, models


def scene(wrp, look_up, tree, selected, scope):
    count = 0
    bounds = scope.bounds
    nearby = []
    contacts = [[] for _ in tree.geometries]
    verified_walls = set()
    with wrp.open("rb") as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as data:
        for identity, model, transform, record in objects(data, prefix_end(data)):
            count += 1
            if identity in selected:
                wall = selected[identity]
                require(model == wall["nativeModelPath"] and sha256(record).hexdigest() == wall["wrpSparseReadback"]["recordSha256"],
                        f"Supporting wall changed: {identity}")
                verified_walls.add(identity)
            extent = look_up(model)
            if not near_window(extent, transform, bounds):
                continue
            mask, bottom, top = conservative_box(extent, transform)
            if not mask.intersects(scope):
                continue
            nearby.append({"objectId": identity, "model": model, "envelopeUtm": mapping(mask),
                           "minimumY": bottom, "maximumY": top})
            for idx in tree.query(mask, predicate="intersects"):
                contacts[idx].append((identity, model, bottom, top))
    require(verified_walls == selected.keys(), "One of the supporting walls is missing")
    return count, nearby, contacts


def entry_masks(anchors, scope):
    masks = []
    for row in anchors["cases"].values():
        threshold = row["thresholdDayzXYZ"]
        inside = row["nearInsideDayzXYZ"]
        points = row["exteriorGroundQueriesDayzXZ"] + [[threshold[0], threshold[2]], [inside[0], inside[2]]]
        route = LineString((FRAME[0] + x, FRAME[1] + z) for x, z in points).buffer(
            row["openingWidthM"] / 2 + OPENING_MARGIN_M)
        if route.intersects(scope):
            masks.append((row["cityGmlId"], route))
    return masks


def candidates(design, wall_by_id, stock, models):
    rows = []
    for site, layout in design["walls"].items():
        wall = wall_by_id[site]
        a = wall["wallEndpointsUtmEpsg25833"][0]
        tangent = wall["wallTangentEastNorth"]
        outward = wall["wallOutwardEastNorth"]
        panel = shape(wall["panelAlongMetresAndDayzY"])
        require(wall["visibleWindowOrDoorHolesRespectedInPanel"], "Unscreened model panel")
        for plant in layout["plants"]:
            model = plant["model"]
            form = Path(model).stem
            server, client = (stock["roles"][role]["models"][form] for role in ("server", "client"))
            require(models[model][1] == plant["serverStockODOLSha256"] == server["sha256"]
                    and plant["clientStockODOLSha256"] == client["sha256"]
                    and server["localBoundsM"] == client["localBoundsM"]
                    and not server["nonEmptyColliderLods"] and not client["nonEmptyColliderLods"]
                    and server["modelCenterXYZ"] == client["modelCenterXYZ"] == [0., 0., 0.],
                    f"Unexpected visual or collision model for {plant['id']}")
            mask, low, high = stock_box(*server["localBoundsM"], plant["nativeTransformF32"])
            along = [(x-a[0])*tangent[0] + (z-a[1])*tangent[1] for x, z in mask.exterior.coords]
            require(mask.equals_exact(shape(plant["worldFootprintUtm"]), .0001)
                    and abs(low - plant["minimumY"]) <= .0001 and abs(high - plant["maximumY"]) <= .0001
                    and panel.covers(box(min(along), low, max(along), high))
                    and min((x-a[0])*outward[0] + (z-a[1])*outward[1] for x, z in mask.exterior.coords) > .003,
                    f"Plant changed or protrudes through its support: {plant['id']}")
            rows.append((plant, wall["signedWrpObjectId"], mask.buffer(OBJECT_MARGIN_M), low, high))
    require(len({plant["id"] for plant, *_ in rows}) == len(rows) > 0, "Invalid plant identities")
    return rows


def main(args):
    package, stage, prior, wall, design, stock = [read_json(path) for path in
        (args.package, args.stage / "stage-proof.json", args.prior_extents, args.walls, args.design, args.stock)]
    wrp = args.stage / WORLD
    pins = compiler_inputs(args.stage)
    require(package["editableWrpSha256"] == stage["editableWrpSha256"] == wall["editableWrpSha256"]
            == design["parentEditableWrpSha256"] == pins[WORLD] == sha(wrp), "Editable Berlin changed")
    require(package["compilerStageProofSha256"] == sha(args.stage / "stage-proof.json")
            and stage["compilerInputLedgerSha256"] == sha(args.stage / "inputs.sha256")
            and prior["signedPackageProofSha256"] == package["parentPackageProofSha256"]
            and prior["globalModelBoundsComplete"] and not prior["unresolvedModels"]
            and wall["signedPackageProofSha256"] == sha(args.package)
            and wall["authoredApproachLedgerSha256"] == sha(args.anchors)
            and design["sourceWallProofSha256"] == sha(args.walls)
            and design["stockModelProofSha256"] == sha(args.stock)
            and all(proof["releaseApproval"] is False for proof in (package, stage, prior, wall, design)),
            "The geometry, survey, vegetation or model catalog is outside the private package lineage")
    lookup, models = model_bounds(args, prior["models"], pins)
    walls = wall["selectedWalls"]
    rows = candidates(design, walls, stock, models)
    tree = STRtree([mask for _, _, mask, _, _ in rows])
    scope = union_all(tree.geometries)
    court = shape(wall["clusterConnection"]["unofficialDesignConnectionUtm"])
    scene_scope = box(*scope.union(court.buffer(12.)).bounds)
    count, nearby, inherited = scene(wrp, lookup, tree,
                                     {row["signedWrpObjectId"]: row for row in walls.values()}, scene_scope)
    require(count == stage["editableObjectCount"] == package["nativeObjectCount"], "Unexpected scene record count")
    entrances = entry_masks(read_json(args.anchors), scope)
    water_ids, waters = official_water(args.water)
    with StreetIndex(args.streets) as street:
        require(street.metadata["sources"] == wall["streetIndexSourceReceipts"], "Protected street survey changed")
        traffic = [(kind, identity, feature) for kind, layer in LAYERS
                   for identity, feature in street.features(layer, scope.bounds)]
    accepted, held = [], {}
    for (plant, supporting_id, mask, low, high), contacts in zip(rows, inherited, strict=True):
        conflicts = [{"objectId": identity, "model": model} for identity, model, bottom, top in contacts
                     if identity != supporting_id and bottom <= high + OBJECT_MARGIN_M and top >= low - OBJECT_MARGIN_M]
        protected = [f"entry:{identity}" for identity, route in entrances if mask.intersects(route)]
        protected += [f"{kind}:{identity}" for kind, identity, feature in traffic if mask.intersects(feature)]
        protected += [f"water:{water_ids[i]}" for i in waters.query(mask, predicate="intersects")]
        if conflicts or protected:
            held[plant["id"]] = {"inheritedObjectContacts": conflicts, "protectedFeatures": protected}
        else:
            accepted.append(plant)
    write_json(args.output, {"format": "berlin-courtyard-ivy-scene-screen-1", "outputIsScreenOnly": True,
               "editableWrpSha256": sha(wrp), "packageProofSha256": sha(args.package), "designSha256": sha(args.design),
               "sourceWallProofSha256": sha(args.walls), "priorExtentsSha256": sha(args.prior_extents),
               "approachLedgerSha256": sha(args.anchors), "waterManifestSha256": sha(args.water),
               "inheritedRecordsExamined": count, "sceneWindowUtm": list(scene_scope.bounds),
               "nearbyInheritedEnvelopeChecks": len(nearby), "inheritedSceneEnvelopes": nearby,
               "objectClearanceM": OBJECT_MARGIN_M, "accepted": accepted, "held": held,
               "realWindowLocationsVerified": False, "nativeGameRun": False, "releaseApproval": False})
    print(f"{len(accepted)} model-safe courtyard placements; {len(held)} held")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("package", "stage", "prior-extents", "walls", "design", "stock", "anchors", "water", "streets", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    main(parser.parse_args())
