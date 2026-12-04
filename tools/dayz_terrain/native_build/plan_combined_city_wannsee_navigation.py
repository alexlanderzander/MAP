#!/usr/bin/env python3
"""Select fresh 50 m navigation captures for the signed central city and Wannsee world."""

import argparse
import csv
import math
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory

from shapely import affinity, union_all
from shapely.geometry import LineString, MultiPoint, Polygon, box, shape

from assemble_staged_city_world import compiler_inputs
from build_reviewed_road_cut import APPEND as ROAD_APPEND, FORMAT as ROAD_FORMAT
from package_catalog import BuildError, MANIFEST, MODEL_LIST, TERRAIN, read_json, require_new, write_json
from prepare_district_city_expansion import doorway
from rebind_surveyed_water_navigation import GRID, STEP, covering_tiles, prior_tiles
from screen_city_building_cohort import conservative_box
from stage_combined_city_wannsee import CITY_INDEX, CITY_PLACEMENT, FORMAT, PLACEMENT, WATER_HANDOFF, WATER_PLACEMENT
from stage_reviewed_city_world import require, sha
from verify_city_wrp import IDENTITY, ORIGIN, odol_bounds


CAPTURE_FORMAT = "berlinfull-combined-native-capture-plan-v1"


def direct_tiles(geometry):
    require(not geometry.is_empty and geometry.is_valid and geometry.area > 0, "Invalid navigation survey geometry")
    return {(x, z) for x, z in covering_tiles(geometry.bounds)
            if geometry.intersection(box(x * STEP, z * STEP, (x + 1) * STEP, (z + 1) * STEP)).area > 0}


def halo(tiles):
    return {(ix, iz) for x, z in tiles for ix in range(max(0, x - 1), min(GRID, x + 2))
            for iz in range(max(0, z - 1), min(GRID, z + 2))}


def package_record(directory, stage_record):
    file = directory / "package-proof.json"
    record = read_json(file)
    require(record["diagnosticOnly"] is True and record["releaseApproval"] is False
            and record["compilerStageProofSha256"] == stage_record
            and record["catalog_sha256"] == sha(directory / "catalog" / MANIFEST),
            "The signed native package must match its exact compiler stage and inventory")
    return record, sha(file)


def earlier_scope(args, stage, package):
    old_file = args.old_plan / "proof.json"
    old_table = args.old_plan / "required-nav-tiles.tsv"
    road_stage_file = args.road_stage / "stage-proof.json"
    road_append_file = args.road_stage / ROAD_APPEND
    original, road_stage, road_append, road_probe = map(read_json, (old_file, road_stage_file, road_append_file, args.road_probe))
    prior, prior_sha = package_record(args.old_package, original["compilerStageProofSha256"])
    road, road_sha = package_record(args.road_package, sha(road_stage_file))
    require(original["format"] == CAPTURE_FORMAT and original["nativeCaptureRun"] is False
            and original["requiredNativeTilePlanSha256"] == sha(old_table)
            and original["packageProofSha256"] == prior_sha == road_stage["parentPackageProofSha256"] == road["parentPackageProofSha256"]
            and original["compiledWrpSha256"] == prior["wrp_sha256"] == road_stage["parentNativeWrpSha256"]
            and original["terrainArchiveSha256"] == prior["archives_sha256"][TERRAIN]
            and original["compilerStageProofSha256"] == road_stage["parentCompilerStageProofSha256"]
            and road_stage["format"] == ROAD_FORMAT
            and road_stage["roadCutAppendSha256"] == sha(road_append_file)
            and road_append["preservesAllOriginalPlacementRecordsByReflink"] is True
            and road_append["terrainEditReplayedExactly"] is True
            and road_sha == stage["parentPackageProofSha256"] == package["parentPackageProofSha256"]
            and road["compilerStageProofSha256"] == stage["parentCompilerStageProofSha256"]
            and road["wrp_sha256"] == stage["parentNativeWrpSha256"] == road_probe["compiledWrpSha256"]
            and road_probe["signedPackageProofSha256"] == road_sha
            and road_probe["terrainArchiveSha256"] == road["archives_sha256"][TERRAIN]
            and road_probe["routeTableSha256"] == sha(args.road_table),
            "The old selection and the Heerstraße addition must match the signed combined ancestry")

    original_tiles = prior_tiles(old_table)
    require(len(original_tiles) == original["uniqueTiles"], "Changed previous tile count")
    with args.road_table.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    points = [(float(row["dayzX"]), float(row["dayzZ"])) for row in rows]
    require(len(points) >= 3 and all(math.isfinite(v) for point in points for v in point), "Invalid bound road sampling table")
    road_tiles = direct_tiles(MultiPoint(points).convex_hull.buffer(2.))
    # One edited 12 m vertex can influence all four incident raster cells.
    vertex = road_append["editedHeightVertex"]
    x, z = 12 * vertex["column"], 12 * vertex["rowFromSouth"]
    require(vertex["utm"] == [x + ORIGIN[0], z + ORIGIN[1]], "Road terrain edit uses an unexpected coordinate frame")
    road_tiles.update(covering_tiles((x - 12, z - 12, x + 12, z + 12)))
    return original_tiles, road_tiles, {
        "historicalCapturePlanSha256": sha(old_file), "historicalCaptureCoordinatesSha256": sha(old_table),
        "historicalTerrainArchiveSha256": prior["archives_sha256"][TERRAIN], "historicalWrpSha256": prior["wrp_sha256"],
        "historicalTerrainNativeCellsReused": 0, "roadPackageProofSha256": road_sha,
        "roadAppendProofSha256": sha(road_append_file), "roadProbeInputProofSha256": sha(args.road_probe),
        "roadCapturePointCount": len(points), "roadTableSha256": road_probe["routeTableSha256"],
    }


def city_scope(args, stage, combined, pins):
    append_file = args.stage / CITY_PLACEMENT
    index_file = args.stage / CITY_INDEX
    placement, screen, index = map(read_json, (append_file, args.screen, index_file))
    require(sha(append_file) == stage["cityPlacementProofSha256"] == combined["cityPlacementProofSha256"] == pins[CITY_PLACEMENT]
            and sha(index_file) == stage["cityModelIndexSha256"] == pins[CITY_INDEX]
            and sha(args.screen) == placement["screenSha256"]
            and placement["parentStageProofSha256"] == stage["parentCompilerStageProofSha256"]
            and screen["editableWorldSha256"] == placement["parentEditableWrpSha256"] == combined["parentEditableWrpSha256"],
            "The screened city geometry must be the actual signed append")
    relocated = {row["cityGmlId"]: row for row in placement["readback"]["appendedBuildings"]}
    require(len(relocated) == len(placement["readback"]["appendedBuildings"]) == placement["safelyAppended"]
            == stage["addedCityBuildings"] == combined["appendedCityBuildings"], "Unexpected signed building population")
    body_tiles, approach_tiles, receipts = set(), set(), {}
    seen = set()
    for tile in index["tiles"]:
        name = tile["tile"].replace("lod2_", "LoD2_", 1)
        file = args.geometry / name / "placements.json"
        receipt = screen["tileResults"][name]
        require(sha(file) == receipt["surveyedPlacementsSha256"], f"Changed official city survey {name}")
        source = read_json(file)
        require(source["tile"] == name and source["crs"] == "EPSG:25833", f"Unexpected survey frame for {name}")
        survey = {row["id"]: row for row in source["buildings"]}
        clear = set(screen["clearByTile"][name])
        for model in tile["models"]:
            ident = model["cityGmlId"]
            record, row, anchor = screen["buildingResults"][ident], survey[ident], relocated[ident]
            path = Path("project") / model["path"]
            require(ident not in seen and ident in clear and not record["worldContacts"] and not record["candidateContacts"]
                    and model["path"] == record["nativeModelPath"] == anchor["name"]
                    and model["odolSha256"] == record["nativeOdolSha256"] == pins[path] == sha(args.stage / path)
                    and row["dayzXYZ"] == record["dayzXYZ"] == anchor["requestedDayzXYZ"]
                    and max(anchor["axisErrorM"]) <= .002, f"Unbound city approach or native model: {ident}")
            seen.add(ident)
            low, high, center = odol_bounds(args.stage / path)
            origin = anchor["restoredOriginDayzXYZ"]
            pose = IDENTITY + tuple(x + c for x, c in zip(origin, center, strict=True))
            physical, _, _ = conservative_box((low, high, center), pose)
            footprint = physical.union(shape(row["footprintUtm"])).buffer(.005)
            body_tiles.update(direct_tiles(affinity.translate(footprint, xoff=-ORIGIN[0], yoff=-ORIGIN[1])))
            approach = doorway(row)
            approach_tiles.update(direct_tiles(affinity.translate(approach, xoff=-ORIGIN[0], yoff=-ORIGIN[1])))
        receipts[name] = receipt["surveyedPlacementsSha256"]
    require(seen == relocated.keys(), "One or more signed city placements lack an exact survey approach")
    return body_tiles, approach_tiles, receipts, screen["parentStageProofSha256"]


def water_scope(args, stage, package, combined, pins):
    placement_file = args.stage / WATER_PLACEMENT
    handoff_file = args.stage / WATER_HANDOFF
    proposal, handoff, surface, swim = map(read_json, (placement_file, handoff_file, args.surface, args.swim))
    surface_sha = sha(args.surface)
    group, = handoff["compilerGroups"]
    require(sha(placement_file) == stage["waterPlacementProofSha256"] == package["waterWorldProofSha256"]
            == combined["waterPlacementProofSha256"] == pins[WATER_PLACEMENT] == swim["waterWorldProofSha256"]
            and sha(handoff_file) == stage["waterHandoffSha256"] == proposal["handoffSha256"] == pins[WATER_HANDOFF]
            and group["sourceSurfaceSha256"] == surface_sha
            and handoff["verifiedBedVertexCount"] == 0 and surface["terrainBedWritten"] is False
            and surface["originUtm"] == list(ORIGIN) and surface["world"] == handoff["world"] == "berlinfull"
            and swim["editableWrpSha256"] == proposal["editableWrpSha256"]
            and package["surveyedWaterModelsSha256"] == proposal["modelAssetsSha256"]
            and proposal["modelAssetsSha256"].keys() == combined["appendedWannseeObjects"].keys(),
            "The Wannsee coverage must use the exact signed water placement and official source surface")
    native_water, seen, meshes = set(), set(), {}
    for tile in surface["tiles"]:
        mesh_file = args.surface.parent / tile["meshPath"]
        mesh = read_json(mesh_file)
        name = tile["model"]
        x, y, z = tile["dayzXYZ"]
        expected_pose = struct.unpack("<12f", struct.pack("<12f", *IDENTITY, x, y, z))
        require(name not in seen and name in proposal["modelAssetsSha256"]
                and mesh["origin"] == [x + ORIGIN[0], z + ORIGIN[1]] and mesh["stageM"] == y
                and tuple(proposal["newObjects"][name]["matrix"]) == expected_pose
                and tile["meshSha256"] == sha(mesh_file), f"Changed Wannsee source mesh: {name}")
        faces = [Polygon([(mesh["points"][i][0] + x, mesh["points"][i][1] + z) for i in triangle])
                 for triangle in mesh["triangles"]]
        native_water.update(direct_tiles(union_all(faces)))
        meshes[name] = tile["meshSha256"]
        seen.add(name)
    require(seen == proposal["modelAssetsSha256"].keys() and len(seen) == stage["addedWannseeObjects"],
            "Not every signed Wannsee placement is covered")
    transects = set()
    for entry in swim["cases"]:
        x, _, z = entry["bankDayzXYZ"]
        tx, _, tz = entry["targetDayzXYZ"]
        transects.update(direct_tiles(LineString(((x, z), (tx, tz))).buffer(2.)))
    return native_water, transects, meshes


def plan(args):
    require_new(args.output)
    stage_file = args.stage / "stage-proof.json"
    stage, combined = map(read_json, (stage_file, args.stage / PLACEMENT))
    package, package_sha = package_record(args.package, sha(stage_file))
    pins = compiler_inputs(args.stage)
    require(stage["format"] == FORMAT and stage["releaseApproval"] is False
            and sha(args.stage / PLACEMENT) == stage["combinedPlacementProofSha256"] == package["combinedPlacementProofSha256"]
            == pins[PLACEMENT] and combined["inheritedTerrainAndCityPlacementBytesIdentical"] is True
            and package["editableWrpSha256"] == stage["editableWrpSha256"] == combined["editableWrpSha256"]
            and package["addedCityBuildings"] == stage["addedCityBuildings"]
            and package["addedWannseeWaterObjects"] == stage["addedWannseeObjects"]
            and sha(args.stage / MODEL_LIST) == stage["worldModelsSha256"] == pins[Path(MODEL_LIST)],
            "Use the exact signed combined world and its sealed append inputs")
    old, road, inherited = earlier_scope(args, stage, package)
    body, approaches, surveys, screened_stage = city_scope(args, stage, combined, pins)
    water, swim, mesh_pins = water_scope(args, stage, package, combined, pins)
    city = halo(body | approaches)
    wet = halo(water | swim)
    road_halo = halo(road)
    selected = old | city | wet | road_halo

    with TemporaryDirectory(prefix=".berlin-combined-nav-", dir=args.output.parent) as temp:
        output = Path(temp, "plan")
        output.mkdir()
        table = output / "required-nav-tiles.tsv"
        table.write_text("x\tz\n" + "".join(f"{x}\t{z}\n" for x, z in sorted(selected)), encoding="utf-8")
        reasons = output / "capture-tile-scopes.tsv"
        groups = {"historical_recheck": old, "roadway_or_halo": road_halo, "building_or_approach_halo": city,
                  "wannsee_or_bank_halo": wet, "doorway_direct": approaches}
        reasons.write_text("x\tz\tscopes\n" + "".join(f"{x}\t{z}\t" + ",".join(
            name for name, tiles in groups.items() if (x, z) in tiles) + "\n" for x, z in sorted(selected)), encoding="utf-8")
        write_json(output / "proof.json", {
            "format": CAPTURE_FORMAT, "compiledWrpSha256": package["wrp_sha256"],
            "terrainArchiveSha256": package["archives_sha256"][TERRAIN], "compilerStageProofSha256": sha(stage_file),
            "packageProofSha256": package_sha, "combinedPlacementProofSha256": stage["combinedPlacementProofSha256"],
            "cityPlacementScreenSha256": sha(args.screen), "citySurveyPlacementsSha256ByTile": surveys,
            "cityPlacementScreenCompilerStageProofSha256": screened_stage,
            "wannseeSurfaceSha256": sha(args.surface), "wannseeMeshSha256ByModel": mesh_pins,
            "sourceSwimTransectSha256": sha(args.swim), "previousTiles": len(old), "historicTilesFreshCapture": len(old),
            "screenedBuildingCount": stage["addedCityBuildings"], "buildingFootprintTiles": len(body),
            "doorwayApproachTiles": len(approaches), "buildingAndApproachTiles": len(body | approaches),
            "screenedBuildingTilesWithHalo": len(city), "wannseeWaterTiles": len(water), "wannseeTransectTiles": len(swim),
            "waterAndBankTilesWithHalo": len(wet), "roadwayTiles": len(road), "roadwayTilesWithHalo": len(road_halo),
            "historicalCoordinatesOverlappingNewScopes": len(old & (city | wet | road_halo)),
            "uniqueTiles": len(selected), "requiredNativeTilePlanSha256": sha(table), "captureTileScopesSha256": sha(reasons),
            "navCellSizeM": STEP, "localInfluenceHaloTiles": 1, "nativeCaptureRun": False, **inherited,
        })
        require_new(args.output)
        output.rename(args.output)
    print(f"Selected {len(selected):,} fresh navigation tiles for the signed combined world")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("stage", "package", "road-stage", "road-package", "road-probe", "road-table", "old-plan", "old-package",
                  "screen", "geometry", "surface", "swim", "output"):
        parser.add_argument("--" + field, type=lambda s: Path(s).resolve(), required=True)
    try:
        plan(parser.parse_args())
    except (BuildError, KeyError, TypeError, ValueError, OSError) as error:
        sys.exit(f"Cannot select Berlin city and Wannsee navigation: {error}")
