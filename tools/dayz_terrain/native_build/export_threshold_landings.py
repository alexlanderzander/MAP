#!/usr/bin/env python3
"""Export original sloped doorway landings through the verified DayZ mesh writer."""

import argparse
from math import isfinite
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from shapely.geometry import Polygon

from package_catalog import BuildError, read_json, require_new, write_json
from prepare_district_city_expansion import doorway
from stage_reviewed_city_world import require, sha
from street_index import LAYERS, StreetIndex
from verify_fischerhuettenweg_world import FRAME


SOLID_TOP_BELOW_ROADWAY_M = .004


def area2(points):
    a, b, c = points
    return (b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])


def side_faces(count):
    return [[i, i + count, (i + 1) % count + count, (i + 1) % count] for i in range(count)]


def solid(points, floor):
    support = [[east, north, y - SOLID_TOP_BELOW_ROADWAY_M] for east, north, y in points]
    subsurface = [[east, north, floor] for east, north, _ in points]
    return {"vertices": support + subsurface, "faces": [[0, 1, 2], [5, 4, 3], *side_faces(3)]}


def geometry(identifier, row):
    top_left, top_right = row["topEdgeDayzXYZ"]
    foot_left, foot_right = row["footEdgeDayzXYZ"]
    absolute = [top_left, top_right, foot_right, foot_left]
    require(all(len(point) == 3 and all(map(isfinite, point)) for point in absolute),
            f"Invalid measured landing controls: {identifier}")
    origin = [top_left[0], row["sillY"], top_left[2]]
    points = [[x - origin[0], z - origin[2], y - origin[1]] for x, y, z in absolute]
    if area2(points[:3]) < 0:
        points = [points[index] for index in (0, 3, 2, 1)]
    faces = [[0, 1, 2], [0, 2, 3]]
    decks = [[points[i] for i in face] for face in faces]
    require(all(area2(deck) > 0 for deck in decks), f"Invalid or crossed landing: {identifier}")
    floor = min(point[2] for point in points) - .06
    visual_faces = faces + side_faces(4)
    return {"name": f"berlin_entrance_landing_{identifier.lower()}",
            "originUtm": [FRAME[0] + origin[0], FRAME[1] + origin[2], origin[1]],
            "roadway": {"vertices": points, "faces": faces},
            "visual": {"vertices": points + [[e, n, floor] for e, n, _ in points],
                       "faces": visual_faces, "material": ["stone"] * len(visual_faces)},
            "colliders": [solid(deck, floor) for deck in decks]}


def clearances(args, plan, combined):
    source = read_json(args.source_screen)
    require(source["format"] == "riffy-berlin-surveyed-district-site-screen-1"
            and source["editableWrpSha256"] == combined["parentEditableWrpSha256"]
            and source["releaseApproval"] is False, "The original official entrance screen must match the terrain parent")
    cache = {}
    result = {}
    with StreetIndex(args.streets) as street:
        require(street.receipt_sha256 == source["officialStreetReceiptSha256"], "The official street index changed")
        for identifier, design in sorted(plan["designs"].items()):
            tile = design["tile"]
            if tile not in cache:
                root = args.geometry / tile
                state = read_json(root / "tile-state.json")
                placements = root / "placements.json"
                require(sha(root / "tile-state.json") == source["tiles"][tile]["tileStateSha256"]
                        and state["sha256"]["placements.json"] == sha(placements),
                        f"The original surveyed placement file changed for {tile}")
                cache[tile] = {row["id"]: row for row in read_json(placements)["buildings"]}
            site = source["buildingResults"][f"{tile}:{identifier}"]
            survey = cache[tile][identifier]
            require(survey["dayzXYZ"] == site["dayzXYZ"], f"Different surveyed doorway: {identifier}")
            left, right = design["topEdgeDayzXYZ"]
            foot_left, foot_right = design["footEdgeDayzXYZ"]
            footprint = Polygon([(FRAME[0] + x, FRAME[1] + z) for x, _, z in (left, right, foot_right, foot_left)])
            require(footprint.is_valid and doorway(survey).buffer(1e-6).covers(footprint),
                    f"The entrance landing leaves the screened approach: {identifier}")
            travel = {}
            for kind, layer in LAYERS:
                for name, geometry in street.features(layer, footprint.bounds):
                    area = footprint.intersection(geometry).area
                    if area > 1e-7:
                        travel[f"{kind}:{name}"] = area
            water = site["entryOfficialWater"]
            result[identifier] = {
                "insideOriginalScreenedApproach": True, "officialTrafficFootprintOverlapsM2": travel,
                "officialWaterContactsInLargerApproach": water,
                "clearForNativeLandingModelTest": not (water or travel),
            }
    return result


def export(args):
    require_new(args.output)
    plan = read_json(args.design)
    require(plan["format"] == "berlin-held-doorway-landing-design-1"
            and plan["terrainProfileChecked"] is True and plan["releaseApproval"] is False
            and plan["solidWorldGeometryChanged"] is False and plan["designs"],
            "Expected surveyed entrance landing controls before world integration")
    combined = read_json(args.combined)
    require(plan["combinedPlacementProofSha256"] == sha(args.combined)
            and plan["editableWrpSha256"] == combined["editableWrpSha256"],
            "The landings must use the exact combined terrain and placements")
    clearance = clearances(args, plan, combined)
    with TemporaryDirectory(prefix="berlin-landing-mlod-", dir=args.output.parent) as temp:
        ready = Path(temp) / "ready"
        ready.mkdir()
        rows = {}
        for identifier, design in sorted(plan["designs"].items()):
            require(re.fullmatch(r"[a-zA-Z0-9_]+", identifier), f"Invalid building identity: {identifier}")
            shaped = geometry(identifier, design)
            input_path = ready / f"{shaped['name']}.json"
            write_json(input_path, shaped)
            output = ready / shaped["name"]
            subprocess.run((args.exporter, input_path, output), check=True)
            manifest = output / "manifest.json"
            proof = read_json(manifest)
            model = output / proof["model"]
            require(proof["world"] == "berlinfull" and proof["name"] == shaped["name"]
                    and proof["exactSourceMeshVerified"] is True
                    and proof["lods"].count("Roadway") == 1 and len(proof["collisionComponents"]) >= 2
                    and proof["fileSha256"][model.name] == sha(model),
                    f"Missing exact walk surface or solid readback for {identifier}")
            rows[identifier] = {
                "model": model.relative_to(ready).as_posix(), "modelSha256": proof["fileSha256"][model.name],
                "nativeMeshReadbackSha256": sha(manifest), "geometrySourceSha256": sha(input_path),
                "roadwaySourceFaces": 2, "closedCollisionComponents": 2, "dayzXYZ": proof["dayzXYZ"],
                "scopeClearance": clearance[identifier],
            }
        write_json(ready / "proof.json", {
            "format": "berlin-held-doorway-landing-mlods-1", "releaseApproval": False,
            "editableWrpSha256": plan["editableWrpSha256"], "landingDesignProofSha256": sha(args.design),
            "combinedPlacementProofSha256": sha(args.combined), "exporterSha256": sha(args.exporter),
            "officialSourceScreenSha256": sha(args.source_screen),
            "worldPlacementWritten": False, "nativeRoadwayAndEntranceTraversalPending": True,
            "solidTopBelowRoadwayM": SOLID_TOP_BELOW_ROADWAY_M, "models": rows,
        })
        require_new(args.output)
        ready.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("design", "combined", "source-screen", "geometry", "streets", "exporter", "output"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    try:
        export(parser.parse_args())
    except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(2, f"Berlin doorway landing source models: {error}\n")


if __name__ == "__main__":
    main()
