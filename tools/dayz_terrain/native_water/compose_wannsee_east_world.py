#!/usr/bin/env python3
"""Append the verified Wannsee east shore to an independently signed Berlin world."""

import argparse
import csv
import hashlib
import math
from mmap import ACCESS_READ, mmap
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

import shapely
from shapely.geometry import LineString, Point, box, shape

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_build"))

from audit_reach_terrain import NativeGround, TERRAIN_FRAME, audit, checked_surface, terrain_parts
from audit_wannsee_candidate import STOCK_MODEL, custom_footprint, nonoverlapping
from build_surveyed_water_successor import FORMAT as WATER_FORMAT, REVIEWED_ROAD_CUT_FORMAT, SCREENED_RECEIPT
from compose_surveyed_water_batch import WORLD, compose, load, source_group
from compose_wannsee_candidate import transform_key
from package_catalog import BuildError
from prepare_surface import CRS, ORIGIN, digest, json_file
from stage_measured_road_successor import predecessor
from verify_city_wrp import IDENTITY, objects, prefix_end, require


REACH = "wannsee_east_bank"
ARCHIVE = "berlin_water_wannsee_adjacent.pbo"
OFFICIAL_ID = "e_gew_gewaesser_fl.050"
PILOT_ID = 33842928
HANDOFF = "surveyed-water-handoff.json"
SOURCE_REVIEW = "wannsee-east-append-input-proof.json"


def inherited_water(prior, pilot_proof):
    manifest_path = prior / "surface-source/surface-manifest.json"
    manifest = load(manifest_path)
    stock_audit = load(prior / "native-world-audit.json")
    terrain_audit_path = prior / "terrain-depth-audit.json"
    terrain_audit = load(terrain_audit_path)
    fixture_path = prior / "signed-water-fixture/proof.json"
    fixture = load(fixture_path)
    placement = prior / "surface-source/candidate-placements.tsv"
    pilot = load(pilot_proof)["sharedPhysicalPilot"]["exactSamePlacement"]
    require(manifest["world"] == "berlinfull" and manifest["originUtm"] == list(ORIGIN)
            and fixture["signatureVerifiedWithFixtureKey"] is True
            and fixture["archiveSha256"] == stock_audit["signedWaterArchiveSha256"]
            and digest(fixture_path) == stock_audit["signedWaterProofSha256"]
            and digest(terrain_audit_path) == stock_audit["terrainAuditSha256"]
            and digest(manifest_path) == terrain_audit["surfaceManifestSha256"]
            and digest(placement) == manifest["placementCandidate"]["sha256"] == stock_audit["placementTableSha256"]
            and pilot["objectId"] == stock_audit["retainedStockPilotObjectId"] == PILOT_ID
            and pilot["path"] == STOCK_MODEL and manifest["stageMNHN"] == pilot["requestedDayzXyz"][1],
            "The inherited Wannsee source differs from its pinned signed and physical receipts")
    px, _, pz = pilot["requestedDayzXyz"]
    e, n = ORIGIN[0]+px, ORIGIN[1]+pz
    footprints = [box(e-26,n-26,e+26,n+26)]
    placements = stock_audit["verifiedNewObjects"]
    pinned = {PILOT_ID: (STOCK_MODEL, (*pilot["matrix"], *pilot["storedDayzXyz"]))}
    tiles = {item["id"]: item for item in manifest["tiles"]}
    with placement.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            record = placements[row["id"]]
            model = row["model"]
            requested = [float(row[key]) for key in ("x", "y", "z")]
            scale = float(row["scale"])
            require(record["objectId"] not in pinned and record["model"] == model
                    and record["requestedDayzXYZ"] == requested and record["scale"] == scale
                    and requested[1] == manifest["stageMNHN"] and float(row["yaw"]) == 0,
                    f"Inherited Wannsee source placement changed: {row['id']}")
            pinned[record["objectId"]] = model, record["matrix"]
            if model == STOCK_MODEL:
                x, z, half = ORIGIN[0]+requested[0], ORIGIN[1]+requested[2], 26*scale
                footprints.append(box(x-half,z-half,x+half,z+half))
            else:
                footprints.append(custom_footprint(tiles[row["id"]], manifest_path.parent, requested[0], requested[2], requested[1]))
    require(len(pinned) == 1 + len(placements) == 38, "Expected the exact prior 37 water objects and retained stock pilot")
    return nonoverlapping(footprints), pinned, fixture["archiveSha256"]


def audit_records(wrp, planned, expected_count, *, absent=()):
    matched = set()
    count, highest = 0, 0
    with wrp.open("rb") as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as data:
        for ident, model, matrix, _ in objects(data, prefix_end(data)):
            count += 1
            highest = max(highest, ident)
            require(model not in absent, f"The predecessor already contains a new east shore model: {model}")
            if ident in planned:
                expected_model, expected_matrix = planned[ident]
                require(ident not in matched and model == expected_model
                        and transform_key(matrix) == transform_key(expected_matrix),
                        f"Inherited Wannsee object moved or changed: {ident}")
                matched.add(ident)
    require(count == expected_count and matched == planned.keys() and highest > 0,
            "Berlin WRP count or pinned Wannsee records differ")
    return highest


def recheck_terrain(ground, evidence, footprint):
    c0,r0 = evidence["col0SouthRow0"]
    c1,r1 = evidence["col1SouthRow1Inclusive"]
    expected_area = box(ORIGIN[0]+12*c0, ORIGIN[1]+12*r0, ORIGIN[0]+12*c1, ORIGIN[1]+12*r1)
    require(0 <= c0 < c1 < ground.grid and 0 <= r0 < r1 < ground.grid and expected_area.covers(footprint)
            and 4*(c1-c0+1)*(r1-r0+1) == evidence["bytes"], "Wannsee terrain pin does not cover the water corridor")
    values = [ground._vertex(col,row) for row in range(r0,r1+1) for col in range(c0,c1+1)]
    words = struct.pack(f"<{len(values)}f", *values)
    require(hashlib.sha256(words).hexdigest() == evidence["sha256"], "The Wannsee terrain heights changed on this predecessor")


def to_utm(point):
    x, _, z = point
    return Point(ORIGIN[0]+x, ORIGIN[1]+z)


def audit_connection(wrp, source, route_path, official_path, inherited):
    manifest_path = source / "surface-manifest.json"
    window_path = source / "through-water-source-proof.json"
    window = load(window_path)
    route = load(route_path)
    case = route["proposedCase"]
    manifest, models, added = checked_surface(manifest_path)
    require(route["format"] == "berlin-wannsee-east-shore-rebind-input-1"
            and route["nativeActorProbePerformed"] is False
            and route["throughWaterSourceProofSha256"] == digest(window_path)
            and route["surfaceManifestSha256"] == digest(manifest_path)
            and window["authoritativeOutline"] == OFFICIAL_ID
            and window["terrainHeightEdits"] == 0 and manifest["reachName"] == case["reach"] == REACH
            and manifest["stage"]["stageM"] == window["stageMNHN"] == 29.41
            and len(models) == window["newTiles"] == 12 and manifest["verifiedWetSeams"] == window["internalWetSeams"] == 15
            and digest(official_path) == window["officialInventoryPageSha256"],
            "The scoped Wannsee source, survey, and route input differ")
    authority = load(official_path)
    require(authority["crs"]["properties"]["name"] == CRS, "Unexpected Wannsee shoreline projection")
    shore = shape(next(row["geometry"] for row in authority["features"] if row["id"] == OFFICIAL_ID))
    added = shapely.set_precision(added,0)
    combined = nonoverlapping([inherited, added])
    require(added.intersection(inherited).area <= 1e-8 and added.difference(shore).area <= 1e-8,
            "New water overlaps retained water or spills past the official shore")
    stage = struct.unpack("<f", struct.pack("<f", manifest["stage"]["stageM"]))[0]
    seam = inherited.boundary.intersection(added.boundary)
    bank, target = to_utm(case["bankDayzXYZ"]), to_utm(case["targetDayzXYZ"])
    west, pilot, east = [to_utm(window[key]) for key in ("dryWestBankDayzXYZ", "pilotCenterDayzXYZ", "dryEastBankDayzXYZ")]
    swim = LineString([bank,target])
    require(not combined.covers(bank) and not combined.covers(west) and not combined.covers(east)
            and case["status"] == "reviewed_geometric_swim_route" and case["waterSurfaceM"] == stage,
            "The reviewed shore endpoints or model stage changed")
    with NativeGround(wrp, TERRAIN_FRAME) as ground:
        recheck_terrain(ground,route["localUnchangedTerrainHeightWords"],combined.union(swim))
        regions = terrain_parts(ground,combined,stage)
        component = [part for part in shapely.get_parts(regions[1.5]) if part.covers(pilot)]
        require(len(component) == 1 and seam.difference(component[0]).length <= 1e-8,
                "The entire old-to-new seam must be in the same deep-water area as the pilot")
        legs = [LineString([west,pilot]).intersection(component[0]), LineString([pilot,east]).intersection(component[0])]
        final = LineString([swim.interpolate(swim.length-6),target])
        require(all(leg.geom_type == "LineString" and leg.covers(pilot) for leg in legs)
                and math.isclose(sum(leg.length for leg in legs),window["totalContinuousDeepCrossingM"],abs_tol=1e-4)
                and math.isclose(seam.length,window["exactExistingCustomEastSeamLengthM"],abs_tol=1e-7)
                and final.difference(component[0]).length <= 1e-8 and ground.height(bank.x,bank.y) > stage,
                "The continuous deep crossing or the dry east-bank probe differs")
        for x,y,z,depth in case["profileDayzXYZDepthM"]:
            p = to_utm((x,y,z))
            actual = ground.height(p.x,p.y)
            column = max(0,stage-actual) if combined.covers(p) else 0
            require(abs(actual-y) < 1e-4 and abs(column-depth) < 1e-4, "An exact east shore profile point changed")
        water_column = audit(manifest_path,ground)
    return case, water_column, {"sameDeepComponent": True, "exactInheritedWetSeamMetres": seam.length,
             "deepThroughCrossingMetres": sum(leg.length for leg in legs), "continuousDeepProbeMetres": final.length,
             "unchangedLocalTerrainWords": route["localUnchangedTerrainHeightWords"]}


def prepare(args):
    require(not args.output.exists() and not args.output.is_symlink(), "Use a fresh Wannsee handoff directory")
    stage, pack, _, _ = predecessor(args.stage,args.package,additional_formats=(WATER_FORMAT,SCREENED_RECEIPT,REVIEWED_ROAD_CUT_FORMAT))
    wrp = args.stage / WORLD
    footprint, pinned, archive = inherited_water(args.prior_wannsee,args.pilot_proof)
    require(pack["archives_sha256"][ARCHIVE] == archive, "The signed predecessor changed the certified Wannsee side archive")
    case, water_column, seam = audit_connection(wrp,args.source,args.route_proof,args.official,footprint)
    surface_sha = water_column["surfaceManifestSha256"]
    group = source_group(args.group,{surface_sha:water_column})
    require(group["folder"] == REACH and len(group["models"]) == 12, "Expected the single twelve-model Wannsee compiler group")
    highest = audit_records(wrp,pinned,stage["editableObjectCount"],absent=group["models"])
    require(highest+12 < 2**32, "The predecessor has no free WRP object IDs for the water group")
    base_hash = stage["editableWrpSha256"]
    with TemporaryDirectory(prefix="wannsee-east-handoff-",dir=args.output.parent) as temp:
        handoff = Path(temp) / "handoff"
        handoff.mkdir()
        json_file(handoff / HANDOFF, {"format":"berlin-surveyed-water-batch-handoff-1", "world":"berlinfull","crs":CRS,
             "bedWrp":str(wrp),"bedWrpSha256":base_hash,"baseWrpSha256":base_hash,
             "baseStageProofSha256": digest(args.stage / "stage-proof.json"), "existingObjectCount":stage["editableObjectCount"],
             "highestObjectId":highest,"verifiedBedVertexCount":0,"waterColumnAudit":[water_column],
             "compilerGroups":[group],"nativePlacementRequiresVerifiedOdol":True})
        paths = {name:str(getattr(args,name)) for name in ("prior_wannsee","pilot_proof","source","route_proof","official")}
        json_file(handoff / SOURCE_REVIEW,{"format":"berlin-wannsee-east-append-input-1",
             "waterHandoffSha256":digest(handoff / HANDOFF),"parentPackageProofSha256":digest(args.package / "package-proof.json"),
             "inheritedWaterRecordsVerified":len(pinned),"inheritedWannseeArchiveSha256":archive,
             "routeInputPaths":paths,"eastShoreProbe":case,"readback":seam})
        handoff.rename(args.output)
    print(f"Prepared 12 Wannsee placements after {stage['editableObjectCount']} inherited objects and 38 verified water records.")


def compose_world(args):
    require(not args.output.exists() and not args.output.is_symlink(), "Use a fresh Wannsee editable world directory")
    handoff = load(args.handoff / HANDOFF)
    source_review = load(args.handoff / SOURCE_REVIEW)
    require(source_review["format"] == "berlin-wannsee-east-append-input-1"
            and source_review["waterHandoffSha256"] == digest(args.handoff / HANDOFF)
            and handoff["verifiedBedVertexCount"] == 0, "The reviewed twelve-pond handoff changed")
    inputs = {key:Path(path) for key,path in source_review["routeInputPaths"].items()}
    with TemporaryDirectory(prefix="wannsee-east-world-",dir=args.output.parent) as temp:
        composed = Path(temp) / "world"
        compose(args.handoff,[args.native_proof],args.importer,composed)
        geometry = composed / "berlinfull.wrp"
        footprint, pinned, archive = inherited_water(inputs["prior_wannsee"],inputs["pilot_proof"])
        require(len(pinned) == source_review["inheritedWaterRecordsVerified"] and archive == source_review["inheritedWannseeArchiveSha256"],
                "The original water cohort changed after preparation")
        world_path = composed / "surveyed-water-world-proof.json"
        world = load(world_path)
        group, = handoff["compilerGroups"]
        models = group["models"]
        require(world["newObjects"].keys() == models.keys(), "The composed world contains a different water model set")
        for offset, (model, expected) in enumerate(models.items(), 1):
            record = world["newObjects"][model]
            require(record["objectId"] not in pinned
                    and record["objectId"] == handoff["highestObjectId"] + offset
                    and transform_key(record["matrix"]) == transform_key((*IDENTITY, *expected["dayzXYZ"])),
                    f"New pond changed its reviewed ID, origin, rotation or scale: {model}")
            pinned[record["objectId"]] = model, record["matrix"]
        require(len(pinned) == 50 and world["terrainMaterialsAndExistingObjectsByteIdentical"] is True,
                "The appended world does not preserve all old data and exactly add the twelve new surfaces")
        audit_records(geometry,pinned,handoff["existingObjectCount"]+12)
        case, _, seam = audit_connection(geometry,inputs["source"],inputs["route_proof"],inputs["official"],footprint)
        require(case == source_review["eastShoreProbe"] and seam == source_review["readback"],
                "The final editable world changed the reviewed shore approach or deep water connection")
        json_file(composed / "wannsee-east-world-readback.json", {"format":"berlin-wannsee-east-world-readback-1",
             "inputProofSha256":digest(args.handoff / SOURCE_REVIEW),"waterWorldProofSha256":digest(world_path),
             "retainedWannseeRecords":38,"verifiedNewWaterRecords":12,"readback":seam,"nativeGameplayTested":False})
        json_file(composed / "wannsee-east-swim-plan.json", {"format":"berlin-surveyed-water-swim-plan-1",
             "editableWrpSha256":world["editableWrpSha256"],"waterWorldProofSha256":digest(world_path),
             "sampleSpacingM":1,"isolatedEngineTestsPending":True,"cases":[case]})
        require(not args.output.exists() and not args.output.is_symlink(), "The chosen world output already exists")
        composed.rename(args.output)
    print("The whole-world append and independent 50-Wannsee-record readback passed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action",required=True)
    for key, fields in (("prepare",("stage","package","prior-wannsee","pilot-proof","source","route-proof","official","group","output")),
                        ("compose",("handoff","native-proof","importer","output"))):
        action = actions.add_parser(key)
        for field in fields:
            action.add_argument("--"+field,required=True,type=lambda value:Path(value).resolve())
    args = parser.parse_args()
    try:
        (prepare if args.action == "prepare" else compose_world)(args)
    except (BuildError, OSError, ValueError, TypeError, KeyError, StopIteration, struct.error,
            subprocess.SubprocessError) as error:
        parser.exit(2,f"Wannsee east shore: {error}\n")


if __name__ == "__main__":
    main()
