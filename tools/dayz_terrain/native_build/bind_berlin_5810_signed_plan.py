#!/usr/bin/env python3
"""Bind the repaired southern Berlin tile to its reviewed Havel WRP placements."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from compose_havel_signed_city import read_plan, signed_group
from package_catalog import BuildError, read_json, require_new, write_json
from verify_city_wrp import canonical, digest, require


SOURCE_TILE = "LoD2_384_5810"
NATIVE_TILE = "lod2_384_5810"


def reference(path):
    return {"path": str(path), "sha256": digest(path)}


def check_doorways(path, preflight, seal):
    clearance = read_json(path)
    require(clearance["tile"] == SOURCE_TILE and clearance["sourcePreflightSha256"] == digest(preflight)
            and seal["sourceClearanceReviewSha256"] == digest(path), "The collision repair and approach review differ")
    pairs = clearance["materialPlanPairsAndDoorBlockers"]
    seam = "seam_or_disjoint_prisms"
    roof = "measured_roof_overlap_above_modeled_walkable_floor_headroom"
    require(all(row["resolvedClass"] in (seam, roof) for row in pairs), "Unresolved collision in the city tile")
    repairs = {row["officialId"] for row in seal["repairedMlods"]}
    separated = set()
    for row in pairs:
        require(all(not probe or probe["maximumBlockedWidthM"] == probe["blockedCentrelineM"] == 0
                    for probe in row["doorCollisionProbes"].values()), "A measured doorway is still obstructed")
        if row["resolvedClass"] == roof:
            require(row["lowestPhysicalIntersectionMnhn"] > row["maskAboveModeledFloorHeadroomMnhn"],
                    "A roof now touches the modeled body clearance")
            separated.update({row["first"], row["second"]} & repairs)
    require(separated == repairs, "Both repaired canopies need a resolved height check")
    before = {(row["buildingId"], row["neighbor"]) for row in read_json(preflight)["outwardTwoMetreDoorlineNeighborOverlaps"]}
    after = clearance["priorOutwardDoorlineCases"]
    require(before == {(row["buildingId"], row["neighbor"]) for row in after}
            and all(row["actualDoorBodyProbe"]["maximumBlockedWidthM"] == row["actualDoorBodyProbe"]["blockedCentrelineM"] == 0
                    for row in after), "A prior outward door check is missing or still blocked")


def prepare(args):
    require_new(args.output)
    measured = args.measured
    preflight_path = measured / f"{SOURCE_TILE}-preflight.json"
    seal_path = measured / "5810-roof-native-source" / SOURCE_TILE / "canopy-native-source-seal.json"
    clearance_path = measured / "5810-canopy-repaired-solid-overlap-review.json"
    plan_path = measured / f"{SOURCE_TILE}-plan/import-plan.json"
    tsv = plan_path.with_name("models.tsv")
    parent_path = args.world / "verified-world.json"
    parent, preflight, seal = (read_json(path) for path in (parent_path, preflight_path, seal_path))
    require(digest(args.world / "berlinfull.wrp") == parent["editableWrpSha256"] == preflight["baseWrpSha256"]
            and digest(parent_path) == preflight["baseWorldProofSha256"] and preflight["tile"] == SOURCE_TILE
            and digest(plan_path) == preflight["plannedProxyAndModelSheetSha256"]
            and digest(tsv) == preflight["plannedModelsTsvSha256"]
            and seal["unchangedPlacementFileSha256"] == preflight["placementManifestSha256"],
            "The Havel ancestor, exact plan or measured tile placement changed")
    require(all(preflight[field] in ([], 0) for field in (
        "heightGridDifferencesInWindow", "buildingFootprintsIntersectingHeightChanges", "maximumBuildingAnchorTerrainDeltaM",
        "maximumDoorwayTerrainDeltaM", "remainingAnchorOverlaps", "activeRoadOrCityObjectsWithin125mOfCandidateBounds",
        "priorSignedIdentityOrClassConflicts", "sourceCoverageHolds")), "The tile has unresolved terrain or object conflicts")
    check_doorways(clearance_path, preflight_path, seal)

    sidewalk_path = args.sidewalk_review / "proof.json"
    sidewalks = read_json(sidewalk_path)
    trim = args.sidewalk_review / "reviewed-sidewalks-epsg25833.geojson"
    require(sidewalks["format"] == "berlin-city-sidewalk-trim-review-1"
            and sidewalks["preflightSha256"] == digest(preflight_path) and sidewalks["editableWrpSha256"] == preflight["baseWrpSha256"]
            and sidewalks["placementsSha256"] == preflight["placementManifestSha256"]
            and sidewalks["reviewedTrimGeojsonSha256"] == digest(trim)
            and {(row["id"], row["roadFeature"]) for row in sidewalks["checks"]}
            == {(row["id"], row["roadFeature"]) for row in preflight["officialFutureRoadOverlap"]},
            "A future surveyed sidewalk conflict remains unresolved")

    group, models = signed_group(args.signed)
    count = preflight["buildingCount"]
    plan, _ = read_plan(plan_path, models, count, parent["editableWrpSha256"])
    tile = read_json(Path(group["index"]["path"]))["tiles"][0]
    changed = {canonical(row["modelPath"]): row["repairedMlodSha256"] for row in seal["repairedMlods"]}
    require(list(group["tiles"]) == [NATIVE_TILE] and count == seal["models"] == len(models)
            and all(models[name]["mlodSha256"] == sha for name, sha in changed.items())
            and set(tile["nativeRepair"]["recompiledModels"]) == {Path(name).name for name in changed}
            and tile["nativeRepair"]["reusedModels"] == seal["reusedExactOriginalMlods"]
            and seal["newMlodManifestSha256"] in {row["manifestSha256"] for row in tile["exports"]},
            "The signed native archive does not contain the two measured repairs and their unchanged cohort")
    removed = [{"id": row["id"], "model": row["model"], "recordSha256": row["rawRecordSha256"]}
               for row in preflight["proposedExactStockRetirements"]]
    require(len(removed) == len(plan["remove_ids"]) and {row["id"] for row in removed} == set(plan["remove_ids"]),
            "The plan retires a stock object outside the measured review")

    binding = {"tile": NATIVE_TILE, "parentWrpSha256": parent["editableWrpSha256"],
               "parentWorldProofSha256": digest(parent_path)}
    with TemporaryDirectory(prefix="berlin-5810-binding-", dir=args.output.parent) as temp:
        work = Path(temp) / "binding"
        work.mkdir()
        neighbors = "neighbors-and-future-sidewalks.json"
        write_json(work / neighbors, {"objectPreflight": reference(preflight_path), "trimReview": reference(sidewalk_path),
                                    "trimmedFutureSidewalks": reference(trim), "nativeStreetMeshesPlacedByThisPlan": False})
        write_json(work / "tile-review.json", {
            "format": "berlin-additive-city-tile-placement-review-1", **binding,
            "parentTerrainAndMaterialPrefixSha256": parent["terrainAndMaterialPrefixSha256"],
            "nativeIndexSha256": group["index"]["sha256"], "signedArchiveSha256": group["tiles"][NATIVE_TILE]["archiveSha256"],
            "modelCount": count, "importPlan": reference(plan_path), "placementTable": reference(tsv),
            "retiredStockRecords": removed, "placementEvidence": {"terrain": reference(preflight_path),
                "doorways": reference(clearance_path), "existingObjects": {"path": neighbors, "sha256": digest(work / neighbors)}},
            "placementApproved": True, "unresolvedTerrainChecks": [], "unresolvedDoorwayChecks": [],
            "unresolvedExistingObjectConflicts": [], "enginePlaytestPending": True,
        })
        write_json(work / "signed-cohort.json", {
            "format": "berlin-additive-city-signed-batch-1", **binding,
            "signedGroup": {"root": str(args.signed), "indexSha256": group["index"]["sha256"],
                            "signingProofSha256": group["signedShardProof"]["sha256"]},
            "tiles": [{"tile": NATIVE_TILE, "review": {"path": "tile-review.json", "sha256": digest(work / "tile-review.json")}}],
        })
        require_new(args.output)
        work.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("measured", "signed", "world", "sidewalk-review", "output"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    try:
        prepare(parser.parse_args())
    except (BuildError, KeyError, OSError, TypeError, ValueError, StopIteration) as error:
        parser.exit(1, f"Bind the signed southern building tile: {error}\n")


if __name__ == "__main__":
    main()
