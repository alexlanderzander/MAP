#!/usr/bin/env python3
"""Prepare bounded signed Berlin route probes without starting DayZ or reading the full world."""

import argparse
import json
import math
from pathlib import Path
import re
from struct import unpack_from
import sys

from shapely.geometry import LineString, MultiPoint, Point, Polygon, shape

from prepare_signed_floor_navigation_pilot import FRAME, previous_grid
from package_catalog import pbo_members, pbo_prefix, ROOT, CITY
from verify_city_wrp import digest, require
from native_ground import NativeGround

TILE = "lod2_388_5818"
TILE_ARCHIVE = f"berlin_city_{TILE}.pbo"
WORLD_ARCHIVE = "berlinfull.pbo"
LABELS = re.compile(r"[A-Za-z0-9_-]+")
LOCAL_LIMIT = 48
OUTSIDE_DISTANCE = 1.25
LOOT_OFFSET = .05


def read(path):
    return json.loads(path.read_bytes())


def write(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, allow_nan=False, sort_keys=True)
        stream.write("\n")


def pbo_inventory(path, prefix):
    with path.open("rb") as stream:
        require(pbo_prefix(stream) == prefix, f"Unexpected signed PBO prefix {path.name}")
        return {name.replace("\\", "/").lower(): size for name, _, size in pbo_members(stream)}


def checked_package(package, stage, sources, parent_package, parent_stage, road_draft):
    pack_path = package / "package-proof.json"
    pack = read(pack_path)
    review_path = stage / "stage-proof.json"
    review = read(review_path)
    catalog_path = package / "catalog/catalog.json"
    catalog = read(catalog_path)
    require(pack["releaseApproval"] is False and review["releaseApproval"] is False
            and pack["compilerStageProofSha256"] == digest(review_path)
            and pack["catalog_sha256"] == digest(catalog_path)
            and set(pack["archives_sha256"]) == {row["archive"] for row in catalog["packages"]}
            and pack["archives_sha256"][TILE_ARCHIVE] == sources["archivesSha256"][TILE_ARCHIVE],
            "The reviewed package, stage and city signing proof differ")
    models_sha = sources["cityModelIndexSha256"]
    model_index_path = package / "catalog" / f"city-model-index-{models_sha}.json"
    require(digest(model_index_path) == models_sha
            and models_sha in review["modelIndexSha256s"] and models_sha in catalog["city_model_indexes"],
            "The package does not bind the same signed door identities")
    tile, = [row for row in read(model_index_path)["tiles"] if row["tile"] == TILE]
    addons = package / "release/@BerlinFull/addons"
    require({path.name for path in addons.glob("*.pbo")} == pack["archives_sha256"].keys(),
            "Installed signed archive inventory differs from the package receipt")
    terrain_pbo, model_pbo = addons / WORLD_ARCHIVE, addons / TILE_ARCHIVE
    require(digest(model_pbo) == pack["archives_sha256"][TILE_ARCHIVE]
            and pbo_inventory(model_pbo, f"{CITY}/{TILE}").keys()
            == {"config.bin"} | {Path(row["path"]).name for row in tile["models"]},
            "Changed signed city model archive")
    terrain_inventory = pbo_inventory(terrain_pbo, ROOT)
    require({"berlinfull.wrp", "config.bin"} <= terrain_inventory.keys(), "Missing world or config in terrain PBO")
    if road_draft:
        road = read(road_draft)
        require(parent_package and parent_stage, "A road successor needs the exact signed package and stage ancestors")
        parent_signed_path = parent_package / "package-proof.json"
        parent_signed = read(parent_signed_path)
        parent_review_path = parent_stage / "stage-proof.json"
        parent_review = read(parent_review_path)
        road_contract = read(stage / "receipts/measured-road-successor-contract.json")
        require(road["baseEditableWrpSha256"] == parent_review["editableWrpSha256"]
                and road["editableWrpSha256"] == review["editableWrpSha256"]
                and road["preservedObjectCountExact"] == parent_review["editableObjectCount"]
                and road["terrainAndMaterialPrefixSha256"] == parent_review["terrainAndMaterialPrefixSha256"]
                == review["terrainAndMaterialPrefixSha256"]
                and road_contract["parentCompilerStageProofSha256"] == digest(parent_review_path)
                and road_contract["parentPackageProofSha256"] == digest(parent_signed_path)
                and road_contract["roadDraftProofSha256"] == digest(road_draft),
                "The road successor does not preserve the exact signed building world")
    return pack, review, tile, {
        "signedCityArchiveSha256": pack["archives_sha256"][TILE_ARCHIVE],
        "terrainPboSha256": pack["archives_sha256"][WORLD_ARCHIVE],
        "compiledWrpSha256": pack["wrp_sha256"], "editableWrpSha256": review["editableWrpSha256"],
        "packageProofSha256": digest(pack_path), "compilerStageProofSha256": digest(review_path),
        "signedArchiveDigests": pack["archives_sha256"], "signedCityIndexSha256": models_sha,
        "nativeMeshAlreadyInTerrainInventory": any(p.endswith(".nm") for p in terrain_inventory),
        "terrainAndFullArchiveDigestsFromVerifiedPackageReceipt": True,
        "recheckedSmallSignedCityArchive": True, "roadDraftProofSha256": digest(road_draft) if road_draft else None,
    }


def source_roadway_waypoint(directory, row, doorway, inward):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_roads"))
    from augment_berlin_5818_elevated_interfaces import slices

    source = directory / "models" / Path(row["path"]).name
    require(digest(source) == row["mlodSha256"], "Alternate doorway floor model differs from its signed MLOD")
    lods = slices(source.read_bytes())
    floor, = [lod for lod in lods if math.isclose(lod["resolution"], 3e15, rel_tol=1e-7)]
    collisions, = [lod["groups"] for lod in lods if lod["kind"] == "Geometry"]
    payload = floor["raw"]
    count, normals, faces = unpack_from("<3I", payload, 12)
    points = []
    for i in range(count):
        x,y,z = unpack_from("<3f", payload, 28+16*i)
        points.append((x,z,y))
    cursor = 28+16*count+12*normals
    surface = []
    for _ in range(faces):
        require(unpack_from("<I", payload, cursor)[0] == 3, "Expected signed triangular Roadway")
        corners = [points[unpack_from("<I", payload, cursor+4+16*i)[0]] for i in range(3)]
        cursor += 72
        end = payload.index(b"\0", cursor)
        require(payload[cursor:end].lower() == b"dz\\surfaces\\data\\roadway\\concrete_ext.paa", "Unexpected signed floor material")
        cursor = payload.index(b"\0", end+1)+1
        surface.append((corners, Polygon([p[:2] for p in corners])))
    ex, ez, ey = doorway
    ix, iz = inward
    prism = [(MultiPoint([(x,z) for x,z,_ in group]).convex_hull, min(p[2] for p in group), max(p[2] for p in group))
             for group in collisions]
    for distance in (.65,.90,1.20,1.50):
        x,z = ex+ix*distance, ez+iz*distance
        pos = Point(x,z)
        corridor = LineString([(ex,ez),(x,z)]).buffer(.19, cap_style=2)
        possible = []
        for (a,b,c), triangle in surface:
            if not triangle.buffer(.00002).covers(pos):
                continue
            denom = (b[0]-a[0])*(c[1]-a[1])-(c[0]-a[0])*(b[1]-a[1])
            if abs(denom) < 1e-9:
                continue
            dx,dz = x-a[0],z-a[1]
            u = (dx*(c[1]-a[1])-dz*(c[0]-a[0]))/denom
            v = ((b[0]-a[0])*dz-(b[1]-a[1])*dx)/denom
            measured = a[2]+u*(b[2]-a[2])+v*(c[2]-a[2])
            if abs(measured-ey) <= .25:
                possible.append(measured)
        if not possible:
            continue
        height = min(possible,key=lambda h:abs(h-ey))
        if all(not poly.intersects(corridor) for poly,lo,hi in prism
               if lo < max(ey,height)+1.70 and hi > min(ey,height)+.045):
            return (x,height,z), distance
    return None


def choose_route(building, native, loot, anchor, ground, mlod_root):
    ident = building["id"]
    planned = building["dayzXYZ"]
    restored = anchor["restoredOriginDayzXYZ"]
    interior = building["interior"]
    door = interior["entrance"]
    source_slots = {slot["id"]: slot["dayzXYZ"] for slot in interior["lootSlots"]}
    require(anchor["requestedDayzXYZ"] == loot["origin"] == planned and anchor["wrpId"] == loot["wrpId"]
            and native["path"] == loot["model"] == anchor["name"]
            and native["className"] == loot["className"] == building["className"]
            and source_slots == {slot["id"]: slot["dayzXYZ"] for slot in loot["points"]}
            and all(abs(x-y) <= .002 for x, y in zip(planned, restored, strict=True))
            and interior["axes"] == "x_east_y_north_z_up_metres",
            f"Different signed building, floor point or native location at {ident}")
    delta = [y-x for x,y in zip(planned, restored, strict=True)]
    east, north, up = door["localXYZ"]
    qx, qz = door["inwardXY"]
    require(abs(math.hypot(qx,qz)-1) < 1e-5 and door["widthM"] >= 1.30 and door["clearHeightM"] >= 2.10,
            f"Unexpected modeled threshold size or direction at {ident}")
    x,y,z = [a+b for a,b in zip(restored, (east,up,north), strict=True)]
    threshold = [x,y,z]
    ox, oz = x-OUTSIDE_DISTANCE*qx, z-OUTSIDE_DISTANCE*qz
    oy = ground.height(ox+FRAME[0], oz+FRAME[1])
    footprint = shape(building["footprintUtm"])
    if footprint.covers(Point(ox+FRAME[0],oz+FRAME[1])) or abs(oy-y) > .30:
        return None, "outside_terrain_to_threshold_or_footprint"
    near, floors, indoor_slots = [], [], []
    for slot, pos in source_slots.items():
        fx, fy, fz = [x+d for x,d in zip(pos, delta, strict=True)]
        fy -= LOOT_OFFSET
        depth = (fx-x)*qx + (fz-z)*qz
        cross = abs((fx-x)*qz - (fz-z)*qx)
        if not footprint.covers(Point(fx+FRAME[0],fz+FRAME[1])) or abs(fy-y) > .35:
            continue
        point = [fx,fy,fz]
        indoor_slots.append((math.hypot(fx-x,fz-z), slot, point))
        if depth <= .45:
            continue
        floors.append((math.hypot(fx-x,fz-z), slot, point))
        edge = door["widthM"]/2 - cross * OUTSIDE_DISTANCE/(OUTSIDE_DISTANCE+depth)
        if depth <= 8 and edge >= .21:
            near.append((math.hypot(depth,cross), slot, point, edge))
    if near:
        distance, slot, inside, edge = min(near)
        basis = "signed_source_loot_point_minus_0.05m"
    else:
        alternate = source_roadway_waypoint(mlod_root, native, door["localXYZ"], door["inwardXY"]) if mlod_root and indoor_slots else None
        if alternate is None:
            return None, "no_near_floor_proposal_in_doorway_projection"
        local, distance = alternate
        inside = [value+origin for value,origin in zip(local, restored, strict=True)]
        require(footprint.covers(Point(inside[0]+FRAME[0],inside[2]+FRAME[1])),
                "Alternate verified Roadway waypoint leaves the source footprint")
        slot = None
        basis = "point_on_exact_signed_roadway_triangle"
        edge = door["widthM"]/2
    _, far_slot, floor = min(floors or indoor_slots, key=lambda value: (abs(value[0]-max(3., distance+2.)), value[1]))
    return {
        "id": ident, "wrpId": anchor["wrpId"], "nativeModelPath": native["path"], "nativeOdolSha256": native["odolSha256"],
        "className": native["className"], "interiorMode": interior["mode"], "nativeOriginDayzXYZ": restored,
        "exteriorApproachDayzXYZ": [ox,oy,oz], "doorThresholdDayzXYZ": threshold, "doorInwardDayzXZ":[qx,qz],
        "doorWidthM": door["widthM"], "doorClearHeightM": door["clearHeightM"], "nearFloorDayzXYZ": inside,
        "referenceFloorDayzXYZ": floor, "nearFloorSlotId": slot, "referenceFloorSlotId": far_slot,
        "plannedDoorEdgeMarginM": edge, "approachVerticalDeltaM": oy-y,
        "exteriorHeightBasis": "editable_terrain_triangle", "nearFloorAnchorBasis": basis,
        "referenceFloorBasis": "signed_source_loot_point_minus_0.05m",
    }, None


def points_for(case):
    return [case[key] for key in ("exteriorApproachDayzXYZ", "doorThresholdDayzXYZ",
                                 "nearFloorDayzXYZ", "referenceFloorDayzXYZ")]


def batched_ranges(cases, grid):
    def coords(rect):
        x0,z0,x1,z1 = rect
        return {(x,z) for z in range(z0,z1+1) for x in range(x0,x1+1)}
    def box(points):
        x,z = zip(*points)
        return min(x),min(z),max(x),max(z)
    groups = []
    for case in cases:
        endpoints = {(math.floor(x/50), math.floor(z/50)) for x,_,z in points_for(case)}
        x0,z0,x1,z1 = box(endpoints)
        required = (x0-1,z0-1,x1+1,z1+1)
        require(0 <= x0-1 <= x1+1 < grid["columns"] and 0 <= z0-1 <= z1+1 < grid["rows"], "Route leaves Berlin tiles")
        case["pointTilesXZ"] = sorted(endpoints)
        groups.append((coords(required), [case["id"]]))
    while True:
        best = None
        for i,(area, _) in enumerate(groups):
            for j in range(i+1,len(groups)):
                other = groups[j][0]
                union = area|other
                candidate = coords(box(union))
                if area & other and len(candidate) <= LOCAL_LIMIT and len(candidate) <= len(union)*1.25:
                    metric = (len(candidate)-len(union), -len(area&other), i, j)
                    if best is None or metric < best[0]:
                        best = metric, candidate
        if best is None:
            return groups
        (_,_,i,j), candidate = best
        groups[i] = candidate, groups[i][1] + groups[j][1]
        groups.pop(j)


def representative(cases):
    ordered = []
    def add(case, reason):
        if case["id"] not in {row["id"] for row in ordered}:
            ordered.append({"id": case["id"], "reason": reason})
    for mode in ("ground_floor", "entry_room"):
        matching = [case for case in cases if case["interiorMode"] == mode]
        if matching:
            add(min(matching, key=lambda row: abs(row["approachVerticalDeltaM"])), mode)
    if cases:
        add(max(cases, key=lambda row: abs(row["approachVerticalDeltaM"])), "largest_exterior_height_change")
        add(min(cases, key=lambda row: row["plannedDoorEdgeMarginM"]), "tightest_projected_door_contact")
        add(max(cases, key=lambda row: math.dist(row["nearFloorDayzXYZ"], row["referenceFloorDayzXYZ"])),
            "longest_selected_indoors_separation")
    boundary = next((row for row in cases if len(row["pointTilesXZ"]) > 1), None)
    if boundary:
        add(boundary, "route_endpoints_cross_native_tile_edge")
    return ordered


def vec(values):
    return "Vector(" + ", ".join(f"{n:.8f}" for n in values) + ")"


def mission(out, name, template, cases, scope):
    require(len(cases) <= LOCAL_LIMIT and LABELS.fullmatch(name), "Too many cases for one isolated route probe")
    out.mkdir()
    text = [template, "\nvoid BerlinSignedPathProbe_Run()\n{\n",
            "    World world = g_Game.GetWorld();\n",
            '    if (!world)\n    {\n        Print("[Berlin Signed Nav] result=NO_WORLD");\n        return;\n    }\n',
            "    AIWorld ai = world.GetAIWorld();\n",
            '    if (!ai)\n    {\n        Print("[Berlin Signed Nav] result=NO_AI_WORLD");\n        return;\n    }\n',
            "    PGFilter filter = BerlinSignedPathProbe_Filter();\n"]
    for case in cases:
        ident = case["id"]
        require(LABELS.fullmatch(ident), "Invalid survey identifier")
        ox, oz = case["doorInwardDayzXZ"]
        points = [vec(case["exteriorApproachDayzXYZ"]), vec(case["doorThresholdDayzXYZ"]), vec((ox, 0, oz)),
                  f'{case["doorWidthM"]:.6f}', vec(case["nearFloorDayzXYZ"]), vec(case["referenceFloorDayzXYZ"])]
        text.append(f'    BerlinSignedPathProbe_Case(ai, filter, "{ident}", {", ".join(points)});\n')
    text.append('    Print("[Berlin Signed Nav] result=PROBE_DONE");\n}\n')
    header = (f'[Berlin Signed Nav] batch={name} cases={len(cases)} '
              f'base_terrain_pbo={scope["terrainPboSha256"]} wrp={scope["compiledWrpSha256"]}')
    text.extend([
        "\nvoid main()\n{\n    string worldName = g_Game.GetWorldName();\n    worldName.ToLower();\n",
        "    World world = g_Game.GetWorld();\n",
        '    if (!world || worldName != "berlinfull" || world.GetWorldSize() != 49152)\n',
        '    {\n        Print("[Berlin Signed Nav] result=WRONG_WORLD");\n        return;\n    }\n',
        f'    Print("{header}");\n',
        "    g_Game.GetCallQueue(CALL_CATEGORY_SYSTEM).CallLater(BerlinSignedPathProbe_Run, 8000, false);\n}\n",
        "\nMission CreateCustomMission(string path)\n{\n    return new MissionServer();\n}\n",
    ])
    with (out / "init.c").open("x", encoding="utf-8") as stream:
        stream.write("".join(text))
    require((out / "init.c").read_text().count("BerlinSignedPathProbe_Case(ai,") == len(cases)
            and all(name.encode() in (out / "init.c").read_bytes() for name in (scope["terrainPboSha256"],scope["compiledWrpSha256"])),
            "Generated mission does not bind exactly the chosen route cases")


def stage(args):
    selection = read(args.placement / "proof.json")
    readback_path = args.placement / "placement-readback.json"
    sources = read(args.signed_city / "proof.json")
    loot = read(args.loot_plan)
    _, _, tile, scope = checked_package(args.package, args.stage, sources, args.parent_package,
                                       args.parent_stage, args.road_draft)
    if args.loot_proof:
        loot_proof = read(args.loot_proof)
        require(loot_proof["surveyPlanSha256"] == digest(args.loot_plan)
                and loot_proof["terrainPackageProofSha256"] == scope["packageProofSha256"],
                "The floor runtime proof refers to another plan or package")
    else:
        staged = read(args.loot_stage_input)
        require(staged["version"] == 1
                and Path(staged["sourceWrp"]).resolve() == (args.stage / "project/riffy/berlinfull/berlinfull.wrp").resolve()
                and Path(staged["terrainPbo"]).resolve() == (args.package / "release/@BerlinFull/addons/berlinfull.pbo").resolve()
                and args.loot_plan.resolve() in {(args.loot_stage_input.parent / row["plan"]).resolve()
                                                 for row in staged["nativeBatches"]}
                and {Path(row["path"]).name: row["sha256"] for row in staged["modelPbos"]} == loot["modelPbos"],
                "The floor stage input does not describe this exact signed world")
    selection_sha = digest(args.placement / "proof.json")
    require(selection["placementReadbackSha256"] == digest(readback_path)
            and selection["sourcePlacementManifestSha256"] == digest(args.official_placements)
            and sources["editableSelectionProofSha256"] == selection_sha
            and sources["diagnosticEditableWrpSha256"] == selection["diagnosticEditableWrpSha256"]
            and loot["sourceWrpSha256"] == scope["editableWrpSha256"]
            and loot["bakedWrpSha256"] == scope["compiledWrpSha256"]
            and loot["terrainSha256"] == scope["terrainPboSha256"]
            and scope["signedCityIndexSha256"] in loot["modelIndexSha256"]
            and loot["modelPbos"][TILE_ARCHIVE] == scope["signedCityArchiveSha256"],
            "Changed approved city placements, signing evidence or source floor plan")
    if args.road_draft:
        require(selection["diagnosticEditableWrpSha256"] == read(args.road_draft)["baseEditableWrpSha256"],
                "The reviewed door positions do not belong to the retained road-parent world")
    else:
        require(selection["diagnosticEditableWrpSha256"] == scope["editableWrpSha256"],
                "The reviewed door positions do not belong to this signed world")
    chosen = set(sources["selectedCityGmlIds"])
    survey = {row["id"]: row for row in read(args.official_placements)["buildings"] if row["id"] in chosen}
    native = {row["cityGmlId"]: row for row in tile["models"]}
    anchors = {row["cityGmlId"]: row for row in read(readback_path)["appendedBuildings"]}
    floor = {row["id"]: row for row in loot["buildings"]}
    require(len(chosen) == sources["verifiedNativeModelCount"] == len(survey)
            and chosen == native.keys() == anchors.keys() == floor.keys()
            and len({row["wrpId"] for row in anchors.values()}) == len(chosen), "The signed route cohorts differ")
    grid = previous_grid(args.nav_reference)
    cases, deferred = [], []
    wrp = args.stage / "project/riffy/berlinfull/berlinfull.wrp"
    stat = wrp.stat()
    with NativeGround(wrp, FRAME) as ground:
        for ident in sorted(chosen):
            route, reason = choose_route(survey[ident], native[ident], floor[ident], anchors[ident], ground, args.checked_mlod_root)
            if route:
                cases.append(route)
            else:
                deferred.append({"id": ident, "wrpId": anchors[ident]["wrpId"], "reason": reason})
    after = wrp.stat()
    require((stat.st_ino, stat.st_size, stat.st_mtime_ns) == (after.st_ino, after.st_size, after.st_mtime_ns)
            and bool(cases), "Editable source changed while reading a bounded terrain sample")
    groups = batched_ranges(cases, grid)
    sample = representative(cases)
    template = (Path(__file__).parent / "navigation/BerlinSignedPathProbe.c").read_text(encoding="utf-8")
    args.output.mkdir()
    capture_out = args.output / "capture"
    capture_out.mkdir()
    mission_root = args.output / "mpmissions"
    mission_root.mkdir()
    by_id = {row["id"]: row for row in cases}
    tables = []
    def tiles_table(name, tiles):
        path = capture_out / f"{name}.tsv"
        with path.open("x", encoding="ascii") as file:
            file.write("x\tz\n")
            file.writelines(f"{x}\t{z}\n" for x,z in sorted(tiles))
        return digest(path)
    for tiles, ids in sorted(groups, key=lambda item: min(item[0])):
        name = f"navroute{len(tables)+1:02}"
        x,z = zip(*tiles)
        bounds = [min(x),min(z),max(x),max(z)]
        require(len(tiles) == (bounds[2]-bounds[0]+1)*(bounds[3]-bounds[1]+1)
                and all(set(map(tuple, by_id[ident]["pointTilesXZ"])) <= tiles for ident in ids)
                and len(ids) <= LOCAL_LIMIT, "Capture rectangle omits a route endpoint or exceeds its case limit")
        rows = [by_id[ident] for ident in sorted(ids)]
        mission_path = mission_root / f"{name}.berlinfull"
        mission(mission_path, name, template, rows, scope)
        tables.append({"group":name,"captureTiles":len(tiles),"inclusiveRangeX0Z0X1Z1":bounds,"tilesTsvSha256":tiles_table(name,tiles),
                       "representativeCases":[r for r in sample if r["id"] in ids],"ids":sorted(ids),
                       "initSha256": digest(mission_path / "init.c"), "coordinates":sorted(tiles)})
    require({ident for group in tables for ident in group["ids"]} == by_id.keys()
            and sum(len(group["ids"]) for group in tables) == len(cases), "Missing or duplicate runtime route case")
    ranges = {tuple(p) for group in tables for p in group["coordinates"]}
    adjacent = lambda a,b: any((x+1,z) in b or (x-1,z) in b or (x,z+1) in b or (x,z-1) in b or (x,z) in b for x,z in a)
    links = [[a["group"],b["group"]] for i,a in enumerate(tables) for b in tables[i+1:]
             if adjacent(set(a["coordinates"]),set(b["coordinates"]))]
    huth = read(args.huth_control)
    require(huth["nativeInputs"]["model_archives_sha256"]["berlin_city_lod2_389_5818.pbo"]
            == scope["signedArchiveDigests"]["berlin_city_lod2_389_5818.pbo"], "The carried Huth input changed")
    hx0,hz0,hx1,hz1 = huth["zeroBasedInclusiveRange"]
    huth_tiles = {(x,z) for x in range(hx0,hx1+1) for z in range(hz0,hz1+1)}
    require(len(huth_tiles) == 9, "The retained Haus Huth control must retain its nine-tile capture")
    huth_tile_sha = tiles_table("huth-control", huth_tiles)
    write(args.output / "route-plan.json", {
        "format":"riffy-berlin-signed-city-native-route-probe-1", **scope, "cityTile": TILE,
        "signedPlacementProofSha256": selection_sha, "sourceFloorPlanSha256":digest(args.loot_plan),
        "sourceFloorStagingEvidenceSha256":digest(args.loot_proof or args.loot_stage_input),
        "signedCitySigningProofSha256":digest(args.signed_city / "proof.json"),
        "testedRouteGeometryCount":len(cases), "signedEntranceCount":len(chosen), "deferred":deferred,
        "grid":grid, "rangeCount":len(tables), "uniqueCaptureTiles":len(ranges), "captureRangeNeighborLinks":links,
        "captureGroups":tables,"pilotCases":sample,"cases":cases,
        "huthControl":{"proofSha256":digest(args.huth_control),"wrpId":huth["signedHuthWrpObjectId"],
                       "range":huth["zeroBasedInclusiveRange"],"tilesTsvSha256":huth_tile_sha,"separateManualOpenDoorControl":True,
                       "approachDayzXYZ":huth["sourceDoorwayNavApproachDayzXYZ"],
                       "thresholdDayzXYZ":huth["sourceDoorwayThresholdDayzXYZ"],
                       "floorsDayzXYZ":huth["sourceFloorDayzXYZ"]},
        "limits":{"maxTilesPerCapture":LOCAL_LIMIT,"snapHorizontalM":.5,"snapVerticalM":.35,"targetHorizontalM":.5,
                  "targetVerticalM":.35,"portalVerticalM":.35,"requiredWaypointCount":2},
        "unverified":["native geometry capture", "DayZ navigation compilation and routing", "native foot height and door traversal"],
        "engineRun":False,"navigationCaptureRun":False,"releaseApproval":False,
    })
    print(f"{len(cases)} exact route cases, {len(deferred)} held, {len(tables)} bounded capture rectangles, {len(ranges)} distinct tiles")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("package","stage","placement","signed-city","official-placements","loot-plan",
                 "huth-control","nav-reference","output"):
        parser.add_argument("--"+name, type=Path, required=True)
    loot_inputs = parser.add_mutually_exclusive_group(required=True)
    loot_inputs.add_argument("--loot-proof", type=Path)
    loot_inputs.add_argument("--loot-stage-input", type=Path)
    for name in ("parent-package","parent-stage","road-draft","checked-mlod-root"):
        parser.add_argument("--"+name,type=Path)
    stage(parser.parse_args())


if __name__ == "__main__":
    main()
