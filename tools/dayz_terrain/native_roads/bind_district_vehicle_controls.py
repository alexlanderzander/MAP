#!/usr/bin/env python3
"""Bind surveyed terrain vehicle routes to their exact private DayZ package."""

import argparse
from hashlib import sha256
from math import hypot, isfinite
from mmap import ACCESS_READ, mmap
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_build"))
from package_catalog import BuildError, TERRAIN, command, file_sha256, pbo_members, pbo_prefix, read_json, require_new, write_json


ORIGIN = (368000., 5796000.)
SEGMENTS = (("road_ingress", 0.), ("measured_core_start", 18.),
            ("measured_core_exit", 147.), ("road_egress", 165.))
WRP_ASSET = "berlinfull.wrp"
EXPECTED_DISTRICTS = {"Pankow", "Neukölln"}
FORMAT = "riffy-berlin-district-stock-vehicle-controls-1"
MAX_NOMINAL_GROUND_GRADE = .10


def require(condition, error):
    if not condition:
        raise BuildError(error)


def coord(point, y):
    return [point[0] - ORIGIN[0], y, point[1] - ORIGIN[1]]


def at_station(points, station):
    for (a, pa), (b, pb) in zip(points, points[1:]):
        if a - 1e-8 <= station <= b + 1e-8:
            t = (station - a) / (b - a)
            return [x + (y - x) * t for x, y in zip(pa, pb, strict=True)]
    raise BuildError(f"Uncovered route chainage {station:.6f} m")


def controls_for_case(route, measured):
    points = measured["sourceEvidence"]["exactAxisProfileOfAllNativeTriangleCrossings"]
    require(len(points) >= 30 and len(points) <= 400, f"Incomplete profile for {route['street']}")
    vertices = []
    length = 0.
    for index, (point, height) in enumerate(points):
        require(all(map(isfinite, (*point, height))) and len(point) == 2, "Invalid native route coordinates")
        if index:
            east, north = points[index - 1][0]
            length += hypot(point[0] - east, point[1] - north)
        vertices.append((length, coord(point, height)))
    require(all(a[0] < b[0] for a, b in zip(vertices, vertices[1:]))
            and abs(length - route["roadLengthM"]) < .001 and abs(length - 165.) < .001,
            f"Native height controls and official route lengths differ in {route['street']}")
    for index, station in enumerate((18., 147.)):
        expected = route["proposedVehicleCoreStartEndDayzXYZ"][index]
        measured_point = at_station(vertices, station)
        require(max(abs(a - b) for a, b in zip(expected, measured_point, strict=True)) < .001,
                f"Measured core endpoint differs at station {station:.0f}")
    markers = {station for _, station in SEGMENTS}
    waypoints = [{"stationM": station, "expectedTerrainDayzXYZ": at_station(vertices, station)}
                 for station in sorted(markers | {min(165., distance) for distance, _ in vertices if distance < 165. - 1e-7})]
    return {
        "district": route["district"], "street": route["street"],
        "verifiedOfficialAxes": route["officialAxes"], "verifiedOfficialCarriageways": route["officialCarriageways"],
        "factoryStockVehicle": "Hatchback_02", "completeRouteLengthM": 165.,
        "verifiedVehicleCorridorHalfWidthM": route["independentlyGuardedDryWidthM"] / 2.,
        "support": "native_terrain",
        "stationControls": [{"role": role, "stationM": station, "expectedTerrainDayzXYZ": at_station(vertices, station)}
                            for role, station in SEGMENTS],
        "forwardWaypoints": waypoints,
        "reverseWaypoints": [{"stationM": 165. - row["stationM"], "expectedTerrainDayzXYZ": row["expectedTerrainDayzXYZ"]}
                             for row in reversed(waypoints)],
        "requiredRuntimeMeasurements": ["heading-aware progression through all stations",
                                        "sustained stock vehicle wheel support",
                                        "actual chassis and measured wheel trajectory inside the guarded corridor",
                                        "physical ingress, traversal and egress"],
    }


def source_plan(args):
    controls = read_json(args.controls)
    review = read_json(args.road_evidence)
    require(controls["format"] == "riffy-berlin-pankow-neukoelln-745-official-drive-controls-receipt-1"
            and review["format"] == "riffy-berlin-north-south-745-drive-source-rehearsal-1"
            and controls["roadCandidateEvidence"]["sha256"] == file_sha256(args.road_evidence)
            and controls["exactEditedWorldSha256"] == review["currentEditableWrpSha256"]
            and controls["previousSignedParentPackageProofSha256"] == review["currentParentSignedPackageProofSha256"]
            and review["noEngineLaunch"] is True and review["noWorldChanged"] is True
            and controls["worldObjectsRead"] == review["unionCounts"]["total"] == 306097
            and controls["acceptedNewBuildings"] == review["unionCounts"]["city"] == 745
            and controls["retainedUnionIvyObjects"] == review["unionCounts"]["ivy"] == 15,
            "The exact 745-building road source evidence changed")
    expected = {(row["district"], row["namedOfficialStreet"]): key
                for key, row in review["selectedDistrictCandidateRoutes"].items()}
    require(len(controls["selectedRoutes"]) == len(expected) == 2
            and {route["district"] for route in controls["selectedRoutes"]} == EXPECTED_DISTRICTS,
            "Expected one official corridor per district")
    cases = []
    for case in controls["selectedRoutes"]:
        key = expected[(case["district"], case["street"])]
        measured = review["sourceCandidateScreen"][key]
        report = measured["sourceEvidence"]
        require(not case["roadwayOverlayOnRoute"] and not measured["hold"]
                and not review["nativeModelClearanceScreen"][key]["physicalHolds"]
                and case["officialCentrelineUtm"] == measured["line"]
                and report["officialAxisIDs"] == case["officialAxes"]
                and report["officialCarriagewayIDs"] == case["officialCarriageways"]
                and report["outsideOfficialCarriagewayM2"] <= .00001 and report["wetOverlapM2"] <= .00001
                and case["roadApproachAndExitEachEndM"] == 18.
                and report["maximumWholeTriangleGradient"] <= MAX_NOMINAL_GROUND_GRADE,
                f"Roadway, collision, or route provenance changed for {case['street']}")
        cases.append(controls_for_case(case, measured))
    return controls, review, cases


def check_native_member(archive, expected_pbo, expected_wrp):
    with archive.open("rb") as stream:
        require(pbo_prefix(stream) == "riffy/berlinfull", "Unexpected signed Berlin terrain archive prefix")
        members = list(pbo_members(stream))
        offset = stream.tell()
        found = False
        with mmap(stream.fileno(), 0, access=ACCESS_READ) as data, memoryview(data) as payload:
            require(sha256(payload).hexdigest() == expected_pbo, "Signed terrain archive bytes changed")
            for name, method, size in members:
                require(size >= 0 and offset + size <= len(payload), "Invalid terrain archive member extent")
                if name.casefold().replace("\\", "/") == WRP_ASSET:
                    require(not found and method == 0 and size > 4 and payload[offset:offset + 4] == b"OPRW"
                            and sha256(payload[offset:offset + size]).hexdigest() == expected_wrp,
                            "Signed archive does not contain the exact compiled world")
                    found = True
                offset += size
        require(found, "Signed terrain is missing BerlinFull.wrp")


def signed_world(args, controls, review):
    proof_file = args.package / "package-proof.json"
    require(proof_file.is_file(),
            f"Await signed 306097-object successor: {proof_file}")
    stage = read_json(args.compiler_stage / "stage-proof.json")
    signed = read_json(proof_file)
    require(signed["format"] == "berlin-city-and-ivy-signed-private-1"
            and signed["releaseApproval"] is stage["releaseApproval"] is False
            and signed["diagnosticOnly"] is True and signed["stockPayloadsBundled"] is False
            and signed["compilerStageProofSha256"] == file_sha256(args.compiler_stage / "stage-proof.json")
            and signed["editableWrpSha256"] == stage["editableWrpSha256"] == controls["exactEditedWorldSha256"]
            and signed["combinedPlacementProofSha256"] == stage["combinedPlacementProofSha256"] == review["exactCombinedCityIvyProofSha256"]
            and signed["parentPackageProofSha256"] == stage["parentPackageProofSha256"] == controls["previousSignedParentPackageProofSha256"]
            and signed["nativeObjectCount"] == stage["editableObjectCount"] == 306097
            and signed["terrainRuntimeConfigSha256"] == stage["worldConfigMemberSha256"]
            and signed["physicalCheckOutput"].endswith(
                f", 306097 object IDs/transforms and {stage['nativeReferencesIncludingStock']} indexed model paths match the source WRP"),
            "The package does not match the reviewed private successor's physical compilation")
    archives = signed["archives_sha256"]
    require({key: value for key, value in archives.items() if key != TERRAIN} == stage["expectedNonTerrainArchivesSha256"]
            and all(re.fullmatch(r"[a-f0-9]{64}", digest) for digest in (*archives.values(), signed["wrp_sha256"])),
            "Exact signed model archive lineage differs")
    addon = args.package / "release/@BerlinFull"
    directory = addon / "addons"
    public = addon / "keys/berlintilefixture.bikey"
    archive = directory / TERRAIN
    require({path.name for path in directory.glob("*.pbo")} == archives.keys(),
            "Private successor archive registration differs from the signed receipt")
    check_native_member(archive, archives[TERRAIN], signed["wrp_sha256"])
    command(args.dayzmake, "verify", public, archive, directory / f"{TERRAIN}.berlintilefixture.bisign")
    return {
        "packageProofSha256": file_sha256(proof_file), "compilerStageProofSha256": signed["compilerStageProofSha256"],
        "editableWrpSha256": signed["editableWrpSha256"], "compiledWrpSha256": signed["wrp_sha256"],
        "terrainArchiveSha256": archives[TERRAIN], "terrainPublicKeySha256": file_sha256(public),
        "expectedModelArchivesSha256": {key: value for key, value in archives.items() if key != TERRAIN},
        "worldObjectCount": signed["nativeObjectCount"], "terrainArchiveSignatureVerified": True,
    }


def stage(args):
    controls, review, cases = source_plan(args)
    result = {
        "format": FORMAT, "world": "berlinfull", "worldSizeM": 49152,
        "expectedEditableWrpSha256": controls["exactEditedWorldSha256"],
        "roadControlsSha256": file_sha256(args.controls), "roadEvidenceSha256": file_sha256(args.road_evidence),
        "cases": cases, "nativeGameRun": False, "nativeDrivePassed": False,
        "requiresWaypointAwareObserver": True,
    }
    if args.check_source:
        print(f"Verified {len(cases)} source routes for exact editable WRP {result['expectedEditableWrpSha256']}.")
        return
    require_new(args.output)
    result["verifiedSignedRuntime"] = signed_world(args, controls, review)
    with TemporaryDirectory(prefix="berlin-district-vehicle-controls-", dir=args.output.parent) as temp:
        path = Path(temp, "ready")
        path.mkdir()
        write_json(path / "drive-controls.json", result)
        require_new(args.output)
        path.rename(args.output)
    print(args.output / "drive-controls.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("controls", "road-evidence", "compiler-stage", "package", "dayzmake", "output"):
        parser.add_argument("--" + name, type=lambda path: Path(path).resolve(),
                            required=name in ("controls", "road-evidence"))
    parser.add_argument("--check-source", action="store_true")
    args = parser.parse_args()
    if not args.check_source and not all((args.compiler_stage, args.package, args.dayzmake, args.output)):
        parser.error("Binding requires --compiler-stage, --package, --dayzmake and --output")
    try:
        stage(args)
    except (BuildError, KeyError, TypeError, OSError, ValueError) as error:
        parser.exit(2, f"Berlin district vehicle controls: {error}\n")


if __name__ == "__main__":
    main()
