#!/usr/bin/env python3
"""Fit two-triangle entrance landings for sites held by the final doorway grade check."""

import argparse
from pathlib import Path

from append_screened_city_cohort import FRAME, NativeGround
from package_catalog import BuildError, read_json, require_new, write_json
from stage_reviewed_city_world import require, sha


HOLD = "doorway_threshold_or_approach_requires_grading"
DOOR_EDGE_M = .035
WALK_FOOT_M = 1.65
MAX_DESIGN_GRADE = .20


def landing(survey, ground):
    east, base, north = survey["dayzXYZ"]
    entrance = survey["interior"]["entrance"]
    x, z, y = entrance["localXYZ"]
    inward_x, inward_z = entrance["inwardXY"]
    level = base + y
    half = entrance["widthM"] / 2 - .025
    require(half > .5, f"Insufficient authored doorway width at {survey['id']}")

    def ground_sample(outward, lateral):
        x_world = east + x + inward_z * lateral - inward_x * outward
        z_world = north + z - inward_x * lateral - inward_z * outward
        y_world = ground.height(FRAME[0] + x_world, FRAME[1] + z_world)
        return [x_world, y_world, z_world]

    marked = [ground_sample(distance, 0) for distance in (.1, .4, .7, 1., 1.3, 1.6, 1.9)]
    threshold_delta = marked[0][1] - level
    adjacent = max(abs(a[1] - b[1]) for a, b in zip(marked, marked[1:]))
    require(abs(threshold_delta) > .28 or adjacent > .21, f"Doorway no longer reproduces the recorded hold: {survey['id']}")

    sides = []
    for lateral in (-half, half):
        threshold = ground_sample(DOOR_EDGE_M, lateral)
        foot = ground_sample(WALK_FOOT_M, lateral)
        threshold[1] = level
        sides.append((threshold, foot))
    run = WALK_FOOT_M - DOOR_EDGE_M
    grades = [(threshold[1] - foot[1]) / run for threshold, foot in sides]
    left_drop, right_drop = (foot[1] - level for _, foot in sides)
    samples = []
    for outward_fraction in (.25, .5, .75):
        distance = DOOR_EDGE_M + run * outward_fraction
        for across_fraction in (0., .5, 1.):
            point = ground_sample(distance, (2 * across_fraction - 1) * half)
            # Use two planar faces joined from the left sill to the right foot.
            left_weight = max(0., outward_fraction - across_fraction)
            right_weight = outward_fraction - left_weight
            surface = level + left_weight * left_drop + right_weight * right_drop
            samples.append(surface - point[1])
    require(min(grades) > 0 and max(grades) <= MAX_DESIGN_GRADE and min(samples) >= 0,
            f"No clear rising landing within the existing approach guard: {survey['id']}")
    return {"sillY": level, "firstTerrainDeltaM": threshold_delta, "maxAdjacentTerrainStepM": adjacent,
            "walkingWidthM": 2 * half, "longitudinalGradeBySide": grades, "minSampledMidLandingGroundClearanceM": min(samples),
            "topEdgeDayzXYZ": [pair[0] for pair in sides], "footEdgeDayzXYZ": [pair[1] for pair in sides]}


def plan(args):
    require_new(args.output)
    append = read_json(args.append)
    screen = read_json(args.screen)
    world = read_json(args.combined)
    held = append["heldByWaterOrDoorway"]
    require(append["format"] == "berlin-bulk-screened-city-append-1"
            and append["screenSha256"] == sha(args.screen)
            and world["format"] == "berlin-city-and-ivy-editable-successor-1"
            and world["cityPlacementProofSha256"] == sha(args.append)
            and world["editableWrpSha256"] == sha(args.wrp)
            and world["inheritedTerrainAndCityPlacementBytesIdentical"] is True
            and held and set(held.values()) == {HOLD}, "Expected the exact held doorway sites and inherited ground")
    by_tile = {}
    rows = {}
    with NativeGround(args.wrp, FRAME) as ground:
        for identifier in sorted(held):
            source = screen["buildingResults"][identifier]
            tile = source["tile"]
            if tile not in by_tile:
                file = args.geometry / tile / "placements.json"
                require(sha(file) == screen["tileResults"][tile]["surveyedPlacementsSha256"],
                        f"Changed authoring source: {tile}")
                by_tile[tile] = {row["id"]: row for row in read_json(file)["buildings"]}
            survey = by_tile[tile][identifier]
            require(source["dayzXYZ"] == survey["dayzXYZ"] and identifier in screen["clearByTile"][tile]
                    and not any(source[key] for key in ("worldContacts", "candidateContacts",
                                                       "projectedTrafficContacts", "projectedWaterContacts")),
                    f"Doorway needs independent placement and obstacle screening: {identifier}")
            rows[identifier] = landing(survey, ground) | {"tile": tile, "originalHold": HOLD}
    write_json(args.output, {
        "format": "berlin-held-doorway-landing-design-1", "releaseApproval": False,
        "editableWrpSha256": world["editableWrpSha256"], "solidWorldGeometryChanged": False,
        "editableAppendProofSha256": sha(args.append), "screenProofSha256": sha(args.screen),
        "combinedPlacementProofSha256": sha(args.combined), "terrainProfileChecked": True,
        "transportAndShoreClearanceAndSignedRoadwayNativeWalkPending": True,
        "guardedDistanceFromFacadeM": [DOOR_EDGE_M, WALK_FOOT_M], "designs": rows,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("append", "screen", "combined", "wrp", "geometry", "output"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    try:
        plan(parser.parse_args())
    except (BuildError, KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(2, f"Berlin doorway landings: {error}\n")


if __name__ == "__main__":
    main()
