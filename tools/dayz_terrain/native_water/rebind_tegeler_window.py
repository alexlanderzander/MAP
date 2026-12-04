#!/usr/bin/env python3
"""Validate the inherited Tegeler See window on a signed Berlin revision."""

import argparse
from hashlib import sha256
from math import isfinite
from mmap import ACCESS_READ, mmap
from pathlib import Path
from struct import pack
import subprocess
import sys
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from shapely import union_all
from shapely.geometry import LineString, Point, shape

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_build"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_roads"))
from assemble_staged_city_world import compiler_inputs
from audit_reach_terrain import NativeGround, TERRAIN_FRAME, audit, checked_surface, terrain_parts
from compose_surveyed_water_batch import native_models, source_group
from package_catalog import BuildError, TERRAIN, read_json, require_new, write_json
from prepare_surface import CRS, GRID, ORIGIN, surveyed_bands
from screen_city_building_cohort import conservative_box, near_window
from stage_wannsee_water_world import WORLD
from stage_reviewed_city_world import require, sha
from verify_city_wrp import objects, prefix_end
from verify_world_model_extents import bound_asset, pinned_models


def sealed_world(stage, package):
    stage_file = stage / "stage-proof.json"
    package_file = package / "package-proof.json"
    compiled = read_json(package_file)
    review = read_json(stage_file)
    wrp = stage / WORLD
    require(review["releaseApproval"] is compiled["releaseApproval"] is False
            and compiled["compilerStageProofSha256"] == sha(stage_file)
            and review["editableWrpSha256"] == sha(wrp)
            and compiled.get("editableWrpSha256", review["editableWrpSha256"]) == review["editableWrpSha256"]
            and compiled["physicalCheckOutput"], "The signed package and editable terrain are not bound")
    return wrp, review, compiled


def surveyed_window(wrp, source, bathymetry):
    source_file, surface_file = source / "water-source-proof.json", source / "surface-manifest.json"
    proof = read_json(source_file)
    selected = proof["selected"]
    surface, models, wet = checked_surface(surface_file)
    controls = read_json(source / "control-areas-epsg25833.geojson")
    outline, = (shape(feature["geometry"]) for feature in controls["features"] if feature["properties"]["kind"] == "raw")
    require(surface["reachName"] == "tegeler_see" and selected["changedHeightVertexCount"] == 0
            and len(models) == 9 and surface["verifiedWetSeams"] == 12
            and wet.symmetric_difference(outline).difference(outline.boundary.buffer(2 * GRID)).area <= 1e-7
            and abs(sum(part.area for _, part in models) - wet.area) <= 1e-7,
            "The Tegeler water surfaces no longer match their surveyed outline and shared seams")
    water_y = proof["float32StageM"]
    points = selected["geometricProfileDayzXYZDepthM"]
    require(len(points) == 20 and all(isfinite(value) for row in points for value in row), "Invalid Tegeler route")
    sites = [Point(ORIGIN[0] + x, ORIGIN[1] + z) for x, _, z, _ in points]
    track = LineString(sites)
    require(abs(track.length - 19.) < 1e-4 and not wet.covers(sites[0])
            and not outline.covers(sites[0]) and wet.covers(sites[-1]), "Invalid dry shore and water route")
    lattice = selected["localEditableGridProof"]
    start_x, start_z = lattice["startColumnSouthRow"]
    last_x, last_z = lattice["endColumnSouthRowInclusive"]
    minimum_depth = proof["thresholdDesignMetres"]
    deep_start = 14
    require(minimum_depth == 1.5, "Unexpected Tegeler depth design threshold")
    bands = surveyed_bands(bathymetry, outline)
    official_deep_bands = [(name, depth, area) for name, depth, area in bands if depth >= minimum_depth]
    official_depth = union_all([area for _, _, area in official_deep_bands])
    require(abs(official_depth.area - selected["surveyedDepthAtLeast150CmAreaM2"]) <= 1e-7,
            "The indexed official depth classes differ from the original Tegeler survey")
    with NativeGround(wrp, TERRAIN_FRAME) as ground:
        vertices = [ground._vertex(x, z) for z in range(start_z, last_z + 1) for x in range(start_x, last_x + 1)]
        raw = pack(f"<{len(vertices)}f", *vertices)
        require(len(raw) == lattice["heightBytes"] and sha256(raw).hexdigest() == lattice["sha256"],
                "The surveyed Tegeler height lattice changed on the new terrain")
        for site, (_, expected_y, _, expected_depth) in zip(sites, points, strict=True):
            height = ground.height(site.x, site.y)
            depth = water_y - height if wet.covers(site) else 0.
            require(abs(height - expected_y) < 1e-4 and abs(depth - expected_depth) < 1e-4,
                    "A Tegeler dry-bank or swim measurement differs from the original terrain")
        # Follow the same surveyed heading beyond the earlier actor's short swim.
        start, end = sites[0], sites[-1]
        curve = LineString((start, Point(start.x + (end.x - start.x) * 35. / track.length,
                                       start.y + (end.y - start.y) * 35. / track.length)))
        developed = sites + [curve.interpolate(length) for length in range(20, 36)]
        depth_area = terrain_parts(ground, wet, water_y)[minimum_depth]
        deep_path = LineString(developed[deep_start:])
        unsurveyed_length = deep_path.difference(official_depth).length
        shallow_native_length = deep_path.difference(depth_area).length
        require(shallow_native_length <= 1e-8 and unsurveyed_length <= 1e-8,
                f"The extended reach leaves deep water: {shallow_native_length:.6f} m native, "
                f"{unsurveyed_length:.6f} m official")
        profile = []
        for site in developed:
            height = ground.height(site.x, site.y)
            profile.append([site.x - ORIGIN[0], height, site.y - ORIGIN[1],
                            water_y - height if wet.covers(site) else 0.])
        water_audit = audit(surface_file, ground)
    return wet, LineString(developed), water_audit, {
        "reach": "tegeler_see", "status": "reviewed_geometric_swim_route",
        "waterSurfaceM": water_y, "bankDayzXYZ": points[0][:3], "targetDayzXYZ": profile[-1][:3],
        "straightLineLengthM": 35., "profileDayzXYZDepthM": profile, "localHeightWords": lattice,
        "deepStartOffsetM": deep_start, "continuousDeepSegmentM": deep_path.length,
        "officialDepthEvidence": {
            "sourceGeoPackageSha256": sha(bathymetry),
            "minimumDepthM": minimum_depth,
            "surveyedDeepWindowAreaM2": official_depth.area,
            "deepRouteBandIds": [name for name, _, area in official_deep_bands
                                 if deep_path.intersection(area).length > 1e-8],
            "uncoveredRouteM": unsurveyed_length,
        },
    }


def local_scene(wrp, stage, scope, atlas, water_paths):
    pins = pinned_models(compiler_inputs(stage))
    decoded, contacts, water = {}, {}, {}
    window, count = scope.bounds, 0
    with wrp.open("rb") as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as data:
        for identity, path, transform, raw in objects(data, prefix_end(data)):
            count += 1
            if path in water_paths:
                require(path not in water, f"Repeated retained Tegeler water model: {path}")
                water[path] = {"objectId": identity, "recordSha256": sha256(raw).hexdigest(),
                               "transform": list(transform), "modelSha256": pins[path][1]}
                continue
            relative, digest = pins[path]
            model = atlas.get(path)
            if path not in decoded:
                if not model or model["sha256"] != digest:
                    model, error = bound_asset(stage, relative, digest)
                    require(error is None, f"Unverified model used in the original Tegeler world: {path} ({error})")
                decoded[path] = tuple(map(tuple, model["bounds"]))
            bounds = decoded[path]
            if near_window(bounds, transform, window):
                footprint, _, _ = conservative_box(bounds, transform)
                if scope.intersects(footprint):
                    require(identity not in contacts, f"Repeated nearby native object {identity}")
                    contacts[identity] = {"model": path, "recordSha256": sha256(raw).hexdigest(),
                                          "modelSha256": digest, "transform": list(transform)}
    require(water.keys() == water_paths, "Missing retained Tegeler water placement")
    return contacts, water, count


def verify_donor(args, compiled, group):
    engine, proof_path = args.donor_engine, args.donor_engine / "swim-verification.json"
    proof = read_json(proof_path)
    native = native_models(group, args.native_odol)
    require(proof["world"] == "berlinfull" and proof["compiledWrpSha256"] == compiled["wrp_sha256"]
            and proof["packageProofSha256"] == sha(args.donor_package / "package-proof.json")
            and proof["terrainArchiveSha256"] == compiled["archives_sha256"][TERRAIN]
            and proof["allReviewedRoutesPassed"] is True and native.keys() == compiled["surveyedWaterModelsSha256"].keys()
            and all(row[2] == compiled["surveyedWaterModelsSha256"][name] for name, row in native.items()),
            "The Tegeler models do not match the previously verified swim package")
    require(sha(engine / "launch.json") == proof["launchSha256"]
            and sha(engine / "engine.log") == proof["logSha256"]["engine.log"],
            "Native Tegeler swim launch or console differs from the verified report")
    case, = proof["cases"]
    require(case["reach"] == "tegeler_see" and case["nativeSwimConfirmed"] is True
            and case["dryBankReturnConfirmed"] is True, "Previous Tegeler passage did not return to dry bank")
    return proof_path, {name: row[2] for name, row in native.items()}


def verify_current_members(args, compiled, expected):
    pbo = args.package / "release/@BerlinFull/addons" / TERRAIN
    require(sha(pbo) == compiled["archives_sha256"][TERRAIN], "The current signed terrain archive changed")
    for path, digest in expected.items():
        member = path.removeprefix("riffy/berlinfull/").replace("/", "\\")
        data = subprocess.check_output([args.dayzmake, "cat", pbo, member])
        require(data.startswith(b"ODOL") and sha256(data).hexdigest() == digest,
                f"The current signed terrain does not contain the tested native mesh: {path}")


def ce_separation(args, wet, terrain_hash):
    proof_path = args.encounter_engine / "encounter-review.json"
    evidence = read_json(proof_path)
    launch = read_json(args.encounter_engine / "launch.json")
    require(evidence["nativeHiveInitFinished"] is True and evidence["nativeGroupFailures"] == 0
            and evidence["launchSha256"] == sha(args.encounter_engine / "launch.json")
            and launch["compiledWrpSha256"] == terrain_hash, "The reviewed CE mission belongs to different world geometry")
    entries = {"loot": [], "fixedEventSpawns": [], "encounterTerritories": []}
    files = ("mapgrouppos.xml", "cfgeventspawns.xml", *[
        name for name in launch["missionFilesSha256"] if name.startswith("env/") and name.endswith(".xml")
    ])
    for name in files:
        path = args.mission / name
        require(launch["missionFilesSha256"][name] == sha(path), f"Changed reviewed CE placement file: {name}")
        root = ET.parse(path).getroot()
        if name == "mapgrouppos.xml":
            entries["loot"].extend((x, z, 0.) for x, _, z in (row["pos"].split() for row in (item.attrib for item in root)))
        elif name == "cfgeventspawns.xml":
            entries["fixedEventSpawns"].extend((row.get("x"), row.get("z"), 0.) for row in root.findall(".//pos"))
        else:
            entries["encounterTerritories"].extend((row.get("x"), row.get("z"), float(row.get("r")))
                                                   for row in root.findall(".//zone"))
    require(len(entries["loot"]) == evidence["nativeLootGroupsLoaded"] and entries["encounterTerritories"],
            "Incomplete loot or creature territory inventory")
    result = {}
    for role, sites in entries.items():
        distances = [wet.distance(Point(ORIGIN[0] + float(x), ORIGIN[1] + float(z))) - radius for x, z, radius in sites]
        result[role] = {"records": len(sites), "overlaps": sum(d <= 0. for d in distances),
                        "minimumClearanceM": min(distances, default=None)}
    require(not any(row["overlaps"] for row in result.values()), "Reviewed CE sites overlap the new Tegeler surface")
    return {"encounterRuntimeProofSha256": sha(proof_path), "files": {name: launch["missionFilesSha256"][name] for name in files},
            "spatialReview": result}


def prepare(args):
    require_new(args.output)
    current, stage, package = sealed_world(args.stage, args.package)
    donor, donor_stage, donor_package = sealed_world(args.donor_build, args.donor_package)
    atlas = read_json(args.atlas)
    require(atlas["globalModelBoundsComplete"] is True and not atlas["unresolvedModels"]
            and atlas["editableWrpSha256"] == stage["editableWrpSha256"]
            and atlas["signedPackageProofSha256"] == sha(args.package / "package-proof.json"),
            "Use the native model bounds read back from the exact latest signed parent")
    wet, track, water_audit, route = surveyed_window(current, args.source, args.bathymetry)
    group = source_group(args.group, {water_audit["surfaceManifestSha256"]: water_audit})
    donor_proof, known_models = verify_donor(args, donor_package, group)
    require(known_models.keys() <= atlas["models"].keys(), "The parent is missing one or more tested Tegeler water models")
    verify_current_members(args, package, known_models)
    scope = wet.union(track).buffer(5.)
    before, previous_water, old_count = local_scene(donor, args.donor_build, scope, atlas["models"], known_models.keys())
    after, retained_water, current_count = local_scene(current, args.stage, scope, atlas["models"], known_models.keys())
    require(old_count == donor_stage["editableObjectCount"] and current_count == stage["editableObjectCount"]
            and before == after, f"Different native objects now touch the Tegeler water or shore corridor: "
            f"{sorted(set(before).symmetric_difference(after) | {i for i in before.keys() & after.keys() if before[i] != after[i]})}")
    require(previous_water == retained_water and {name: row["modelSha256"] for name, row in retained_water.items()} == known_models,
            "The original Tegeler water object IDs, poses, serialized records, or ODOL assets changed")
    mission = ce_separation(args, wet, package["wrp_sha256"])
    with TemporaryDirectory(prefix="berlin-tegeler-window-", dir=args.output.parent) as temp:
        ready = Path(temp, "ready")
        ready.mkdir()
        write_json(ready / "inherited-local-scene.json", after)
        write_json(ready / "proof.json", {
            "format": "berlin-retained-surveyed-water-window-1", "world": "berlinfull", "crs": CRS, "releaseApproval": False,
            "editableWrpSha256": stage["editableWrpSha256"], "compiledWrpSha256": package["wrp_sha256"],
            "terrainArchiveSha256": package["archives_sha256"][TERRAIN],
            "parentSignedPackageProofSha256": sha(args.package / "package-proof.json"),
            "donorNativeSwimProofSha256": sha(donor_proof),
            "sourceWaterProofSha256": sha(args.source / "water-source-proof.json"),
            "inheritedLocalSceneSha256": sha(ready / "inherited-local-scene.json"),
            "unchangedLocalObjectCount": len(after), "modelAssetsSha256": known_models,
            "retainedWaterObjects": retained_water, "waterModelCount": len(known_models), "changedTerrainVertices": 0,
            "wetAreaM2": wet.area,
            "shoreAndWaterEnvelopePaddingM": 5., "swimRoute": route, "currentCeSpatialReview": mission,
            "nativeWaterTestOnThisParentPending": True,
        })
        write_json(ready / "swim-plan.json", {
            "format": "berlin-surveyed-water-swim-plan-1", "editableWrpSha256": stage["editableWrpSha256"],
            "waterWorldProofSha256": sha(ready / "proof.json"), "retainedReviewedWaterModels": sorted(known_models),
            "cases": [route], "isolatedEngineTestsPending": True,
        })
        require_new(args.output)
        ready.rename(args.output)
    print(f"Verified the 9 retained Tegeler water models and {len(after)} unchanged native shore objects on {current_count:,} placements.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("stage", "package", "atlas", "source", "bathymetry", "group", "native-odol", "donor-build", "donor-package",
                 "donor-engine", "mission", "encounter-engine", "dayzmake", "output"):
        parser.add_argument("--" + name, type=lambda path: Path(path).resolve(), required=True)
    try:
        prepare(parser.parse_args())
    except (BuildError, KeyError, TypeError, OSError, ValueError, ET.ParseError) as error:
        parser.exit(2, f"Tegeler See rebind: {error}\n")


if __name__ == "__main__":
    main()
