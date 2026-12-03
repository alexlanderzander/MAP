#!/usr/bin/env python3
"""Extend sparse Berlin navigation coverage to screened signed buildings and their approaches."""

import argparse
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from build_screened_city_successor import APPEND, FORMAT
from package_catalog import BuildError, TERRAIN, read_json, require_new, write_json
from rebind_surveyed_water_navigation import covering_tiles, prior_tiles
from stage_reviewed_city_world import require, sha
from verify_city_wrp import ORIGIN


def rebind(args):
    require_new(args.output)
    old_file = args.plan / "proof.json"
    old_table = args.plan / "required-nav-tiles.tsv"
    stage_file = args.stage / "stage-proof.json"
    package_file = args.package / "package-proof.json"
    append_file = args.stage / APPEND
    old, stage, package, append, screen = map(read_json, (old_file, stage_file, package_file, append_file, args.rebound))
    require(old["format"] == "berlinfull-combined-native-capture-plan-v1" and old["nativeCaptureRun"] is False
            and old["requiredNativeTilePlanSha256"] == sha(old_table)
            and old["compiledWrpSha256"] == stage["parentNativeWrpSha256"]
            and old["compilerStageProofSha256"] == stage["parentCompilerStageProofSha256"]
            and old["packageProofSha256"] == stage["parentPackageProofSha256"] == package["parentPackageProofSha256"]
            and stage["format"] == FORMAT and stage["releaseApproval"] is package["releaseApproval"] is False
            and package["compilerStageProofSha256"] == sha(stage_file)
            and package["screenedAppendSha256"] == stage["screenedAppendSha256"] == sha(append_file)
            and stage["editableWrpSha256"] == append["editableWrpSha256"]
            and append["preservedAllOldObjectBytes"] is True and not append["stockObjectRetirementsApproved"]
            and append["reboundProofSha256"] == sha(args.rebound)
            and screen["parentNativeWrpSha256"] == old["compiledWrpSha256"]
            and screen["parentPackageProofSha256"] == old["packageProofSha256"],
            "The old navigation selection, placement screen and new signed world describe different candidates")
    placements = {row["cityGmlId"]: row for row in append["appendedBuildings"]}
    reviewed = {row["cityGmlId"]: row for tile in screen["tiles"] for row in tile["placements"]}
    require(placements.keys() == reviewed.keys() == set(screen["clearSiteIdsForOfflineAppendOnly"])
            and len(placements) == package["addedScreenedBuildings"] == append["exactAppendedBuildingCount"],
            "The requested navigation scope must cover the exact signed building append")
    previous = prior_tiles(old_table)
    require(len(previous) == old["uniqueTiles"], "The original navigation tile count changed")
    direct, guarded = set(), set()
    for identifier, placement in placements.items():
        record = reviewed[identifier]
        low, high, offset = record["nativeHeaderBounds"]
        require(offset == [0, 0, 0] and record["model"] == placement["name"]
                and record["nativeWrpCentreF32"] == placement["restoredOriginDayzXYZ"]
                and record["surveyDayzXYZ"] == placement["requestedDayzXYZ"],
                f"The exact building envelope differs from the native placement of {identifier}")
        x, _, z = placement["restoredOriginDayzXYZ"]
        approach_points = [(east - ORIGIN[0], north - ORIGIN[1]) for east, north in record["approachUtmCorners"]]
        require(approach_points and all(math.isfinite(axis) for point in approach_points for axis in point),
                f"Missing or nonfinite entrance approach for {identifier}")
        east, north = zip(*approach_points)
        for bounds in ((x + low[0], z + low[2], x + high[0], z + high[2]),
                       (min(east), min(north), max(east), max(north))):
            direct.update(covering_tiles(bounds))
            guarded.update(covering_tiles(bounds, padding=1))

    require(previous.isdisjoint(guarded), "New building geometry intersects a previously reviewed route or encounter halo")
    all_tiles = previous | guarded
    with TemporaryDirectory(prefix=".berlin-city-nav-plan-", dir=args.output.parent) as temp:
        result = Path(temp, "plan")
        result.mkdir()
        table = result / "required-nav-tiles.tsv"
        table.write_text("x\tz\n" + "".join(f"{x}\t{z}\n" for x, z in sorted(all_tiles)), encoding="utf-8")
        write_json(result / "proof.json", {
            "format": "berlinfull-combined-native-capture-plan-v1", "compiledWrpSha256": package["wrp_sha256"],
            "terrainArchiveSha256": package["archives_sha256"][TERRAIN], "compilerStageProofSha256": sha(stage_file),
            "packageProofSha256": sha(package_file), "preservedParentSelectionSha256": sha(old_file),
            "previousTiles": len(previous), "screenedBuildingCount": len(placements), "buildingAndApproachTiles": len(direct),
            "addedScreenedBuildingTilesWithHalo": len(guarded), "uniqueTiles": len(all_tiles),
            "requiredNativeTilePlanSha256": sha(table), "nativeCaptureRun": False,
        })
        require_new(args.output)
        result.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("plan", "stage", "package", "rebound", "output"):
        parser.add_argument("--" + field, type=lambda value: Path(value).resolve(), required=True)
    try:
        rebind(parser.parse_args())
    except (BuildError, KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(1, f"Cannot extend Berlin city navigation: {error}\n")


if __name__ == "__main__":
    main()
