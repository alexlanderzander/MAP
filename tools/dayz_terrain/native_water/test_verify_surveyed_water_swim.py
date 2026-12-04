import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from verify_surveyed_water_swim import (
    CASES, HELD, MISSION, TERRAIN, archive_loads, deep_swim_evidence, markers, parse_trace, retained_window_binding,
    reviewed_routes, verify,
)


TERRAIN_HASH = "1" * 64
ROOT = "/tmp/swim/@berlinfull"
ROUTES = [{"reach": reach, "status": "reviewed_geometric_swim_route",
           "bankDayzXYZ": [35010.7399, 32.5657, 15574], "targetDayzXYZ": [35010.7399, 29.4368, 15598]}
          for reach in CASES]
TEGEL = {"reach": "tegeler_see", "status": "reviewed_geometric_swim_route",
         "bankDayzXYZ": [14127.67441, 33.35427, 31666.96912],
         "targetDayzXYZ": [14145.73866, 28.86975, 31661.07992]}
TEGEL_MISSION = "tegelerSwim.berlinfull"


def mount(mission):
    return (f"22:53:55 ENGINE : FileSystem: Adding relative directory '{Path(ROOT).parent}/mpmissions/{mission}' "
            "to filesystem under name mission")


def trace():
    messages = [f"SCRIPT : [Berlin Surveyed Swim] world=berlinfull terrain_sha256={TERRAIN_HASH} cases=3"]
    for case in CASES:
        messages += [f"SCRIPT : [Berlin Swim Actor] id={case} start=<35010.74, 32.57, 15574> "
                     "target=<35010.74, 29.4368, 15598>",
                     f"SCRIPT : [Berlin Swim Actor] id={case} native_swim_entered=<35010.74, 30, 15592>",
                     f"SCRIPT : [Berlin Swim Actor] id={case} status=returned_to_bank "
                     "waded=1 swam=true swimMetres=3.2 final=<35010.74, 32.57, 15574.1>"]
    return messages + ["SCRIPT : [Berlin Surveyed Swim] result=PROBE_DONE"]


def archive_log(stem, root=ROOT):
    return [f"22:53:14 ENGINE : PBO Load '{root}/addons\\{stem}'",
            "22:53:14 ENGINE : Version: 128305", "22:53:14 ENGINE : Loaded"]


def scoped_trace(routes):
    lines = [f"SCRIPT : [Berlin Surveyed Swim] world=berlinfull terrain_sha256={TERRAIN_HASH} cases={len(routes)}"]
    for route in routes:
        case = route["reach"]
        bank = ",".join(str(value) for value in route["bankDayzXYZ"])
        target = ",".join(str(value) for value in route["targetDayzXYZ"])
        lines += [f"SCRIPT : [Berlin Swim Actor] id={case} start=<{bank}> target=<{target}>",
                  f"SCRIPT : [Berlin Swim Actor] id={case} native_swim_entered=<{target}>",
                  f"SCRIPT : [Berlin Swim Actor] id={case} status=returned_to_bank "
                  f"waded=0 swam=true swimMetres=3.25 final=<{bank}>"]
    return lines + ["SCRIPT : [Berlin Surveyed Swim] result=PROBE_DONE"]


def write_document(path, value):
    data = json.dumps(value).encode()
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def sealed_fixture(root, *, mission=MISSION, routes=ROUTES, lines=None, mount_mission=None,
                   extra_mount=None, probe_ids=None, result_outcome="probe_reported_done",
                   survivors_hash="5" * 64):
    artifacts = SimpleNamespace(**{name: root / name for name in
                                   ("package_proof", "probe", "init", "routes", "launch", "result")})
    case_archive = "berlin_city_lod2_371_5809.pbo"
    models = {case_archive: "2" * 64}
    package = {"archives_sha256": {TERRAIN: TERRAIN_HASH, **models}, "wrp_sha256": "3" * 64,
               "waterWorldProofSha256": "8" * 64}
    route_plan = {"format": "berlin-surveyed-water-swim-plan-1", "cases": routes,
                  "editableWrpSha256": "9" * 64, "waterWorldProofSha256": "8" * 64}
    ids = [row["reach"] for row in routes if row["status"] != HELD]
    probe = {"mission": mission, "compiledWrpSha256": package["wrp_sha256"], "stagedRoutes": len(ids),
             "terrainArchiveSha256": TERRAIN_HASH, "modelArchivesSha256": models,
             "packageProofSha256": write_document(artifacts.package_proof, package),
             "initSha256": write_document(artifacts.init, "mission init fixture"),
             "routePlanSha256": write_document(artifacts.routes, route_plan),
             "format": "berlin-surveyed-water-swim-probe-1", "nativeGameRun": False}
    if mission != MISSION:
        probe["reviewedRouteIds"] = ids if probe_ids is None else probe_ids
    launch = {**probe, "format": "berlin-surveyed-water-swim-runtime-1", "evidenceKind": "native_engine",
              "swimProbeInputProofSha256": write_document(artifacts.probe, probe), "world": "berlinfull",
              "cases": len(ids), "dayzServerSha256": "4" * 64, "addonRoot": ROOT, "networkIsolated": True,
              "survivorsArchiveSha256": survivors_hash}
    result = {"format": "berlin-surveyed-water-swim-process-result-1", "outcome": result_outcome,
              "engineProcessExitCode": 0, "launchSha256": write_document(artifacts.launch, launch), "logSha256": {}}
    console_lines = archive_log("berlinfull") + archive_log(Path(case_archive).stem)
    if survivors_hash is not None:
        console_lines += archive_log("riffy_survivors", str(Path(ROOT).parent / "@riffysurvivors"))
    console_lines.append(mount(mount_mission or mission))
    if extra_mount:
        console_lines.append(mount(extra_mount))
    for name, records in (("engine.log", console_lines), ("script_example.log", trace() if lines is None else lines)):
        data = ("\n".join(records) + "\n").encode()
        (root / name).write_bytes(data)
        result["logSha256"][name] = hashlib.sha256(data).hexdigest()
    write_document(artifacts.result, result)
    return artifacts


class SwimEvidenceTest(unittest.TestCase):
    def test_retained_water_proof_binds_the_package_model_and_route(self):
        editable, baked, terrain, package_hash, world_hash = ("a" * 64, "b" * 64, "c" * 64, "d" * 64, "e" * 64)
        name, odol = "riffy/water/tegeler_see.p3d", "f" * 64
        route = TEGEL | {"deepStartOffsetM": 14}
        package = {"releaseApproval": False, "editableWrpSha256": editable, "wrp_sha256": baked,
                   "archives_sha256": {TERRAIN: terrain}}
        world = {"format": "berlin-retained-surveyed-water-window-1", "world": "berlinfull", "releaseApproval": False,
                 "editableWrpSha256": editable, "compiledWrpSha256": baked, "terrainArchiveSha256": terrain,
                 "parentSignedPackageProofSha256": package_hash, "modelAssetsSha256": {name: odol},
                 "retainedWaterObjects": {name: {"modelSha256": odol}}, "swimRoute": route}
        plan = {"editableWrpSha256": editable, "waterWorldProofSha256": world_hash,
                "retainedReviewedWaterModels": [name], "cases": [route]}
        self.assertEqual(retained_window_binding(package, package_hash, plan, world, world_hash), {
            "reviewedTargetSwim": True, "editableSwimWorldSha256": editable, "retainedWaterWindowProofSha256": world_hash})
        for change in ({"retainedReviewedWaterModels": ["other.p3d"]}, {"cases": ROUTES},
                       {"waterWorldProofSha256": terrain}, {"editableWrpSha256": baked}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                retained_window_binding(package, package_hash, plan | change, world, world_hash)

    def test_retained_lake_requires_continuous_native_swim_to_the_target(self):
        route = {"reach": "tegeler_see", "bankDayzXYZ": [0, 0, 0], "targetDayzXYZ": [35, 0, 0],
                 "deepStartOffsetM": 14}
        samples = [f"[Berlin Swim Route] id=tegeler_see position=<{x}, 0, 0> swimming=1 pond=0 depth=0"
                   for x in range(14, 35, 2)]
        target = "[Berlin Swim Route] id=tegeler_see targetReached=<34, 0, 0>"
        good = deep_swim_evidence([*samples, target], [route], verify_seams=False)[0]
        self.assertTrue(good["allDeepSwimmingSamplesPassed"])
        self.assertEqual(good["nativeSwimProgressMetres"], 20)
        for incomplete in (samples, [*samples[:3], *samples[4:], target],
                           [samples[0].replace("swimming=1", "swimming=0"), *samples[1:], target]):
            with self.subTest(incomplete=incomplete):
                result = deep_swim_evidence(incomplete, [route], verify_seams=False)[0]
                self.assertFalse(result["allDeepSwimmingSamplesPassed"])

    def test_native_swim_distance_water_and_dry_return(self):
        cases = parse_trace(markers(trace()), TERRAIN_HASH, ROUTES)
        self.assertEqual([case["reach"] for case in cases], list(CASES))
        for case in cases:
            self.assertTrue(case["nativeWaterFlagObserved"])
            self.assertTrue(case["nativeSwimConfirmed"])
            self.assertTrue(case["distanceThresholdReached"])
            self.assertTrue(case["dryBankReturnConfirmed"])
            self.assertEqual(case["swimDisplacementMetres"], 3.2)

    def test_complete_engine_probe_can_report_an_incomplete_swim(self):
        lines = trace()
        lines[2:4] = [f"SCRIPT : [Berlin Swim Actor] id={CASES[0]} status=incomplete "
                      "waded=1 swam=0 swimMetres=0 final=<35010.74, 31.52, 15575.2>"]
        first = parse_trace(markers(lines), TERRAIN_HASH, ROUTES)[0]
        self.assertTrue(first["nativeWaterFlagObserved"])
        self.assertFalse(first["nativeSwimConfirmed"])
        self.assertFalse(first["distanceThresholdReached"])
        self.assertFalse(first["dryBankReturnConfirmed"])

    def test_spawn_failure_is_a_complete_failed_case(self):
        lines = trace()
        lines[1:4] = [f"SCRIPT : [Berlin Swim Actor] id={CASES[0]} status=spawn_failed "
                      "waded=0 swam=0 swimMetres=0 final=<0, 0, 0>"]
        cases = parse_trace(markers(lines), TERRAIN_HASH, ROUTES)
        self.assertIsNone(cases[0]["bankReturnDistanceMetres"])
        self.assertFalse(cases[0]["dryBankReturnConfirmed"])

    def test_rejects_truncated_duplicate_unbound_and_false_success_traces(self):
        source = trace()
        malformed = [source[:-1], source[:2] + source[3:], source[:4] + source[1:4] + source[4:],
                     source[:-1] + [source[0], source[-1]], source[1:],
                     [source[0].replace(TERRAIN_HASH, "0" * 64), *source[1:]],
                     [*source[:3], source[3].replace("15574.1", "15600"), *source[4:]],
                     [*source[:3], source[3].replace("3.2", "2.9"), *source[4:]],
                     [source[0], source[1].replace("15598", "15600"), *source[2:]]]
        for lines in malformed:
            with self.subTest(lines=lines), self.assertRaises(ValueError):
                parse_trace(markers(lines), TERRAIN_HASH, ROUTES)

    def test_archive_loader_requires_corresponding_success(self):
        self.assertEqual(archive_loads(archive_log("berlinfull"), ROOT, {TERRAIN}), [TERRAIN])
        for lines in (archive_log("unknown"), archive_log("berlinfull")[:-1], archive_log("berlinfull") * 2):
            with self.subTest(lines=lines), self.assertRaises(ValueError):
                archive_loads(lines, ROOT, {TERRAIN})

    def test_full_verification_binds_log_and_package(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            artifacts = sealed_fixture(root)
            receipt = verify(artifacts)
            self.assertEqual(receipt["actorTraceLogs"], ["script_example.log"])
            self.assertEqual(receipt["nativeLoadedArchives"], ["berlin_city_lod2_371_5809.pbo", TERRAIN])
            self.assertEqual(receipt["nativeLoadedCompanionArchives"], {"riffy_survivors.pbo": "5" * 64})
            self.assertTrue(receipt["allThreeRoutesPassed"])
            self.assertTrue(receipt["allReviewedRoutesPassed"])
            (root / "engine.log").write_text("Different run\n")
            with self.assertRaisesRegex(ValueError, "log hash mismatch"):
                verify(artifacts)

    def test_existing_stock_only_launch_without_companion_can_be_verified(self):
        with TemporaryDirectory() as directory:
            artifacts = sealed_fixture(Path(directory), survivors_hash=None)
            self.assertEqual(verify(artifacts)["nativeLoadedCompanionArchives"], {})

    def test_scoped_one_and_multiple_routes_use_generic_pass_result(self):
        for approved in ([TEGEL], [TEGEL, ROUTES[0]]):
            with self.subTest(count=len(approved)), TemporaryDirectory() as directory:
                plan = [approved[0], {"reach": "unreviewed_site", "status": HELD}, *approved[1:]]
                artifacts = sealed_fixture(Path(directory), mission=TEGEL_MISSION, routes=plan,
                                           lines=scoped_trace(approved))
                receipt = verify(artifacts)
                self.assertEqual(receipt["mission"], TEGEL_MISSION)
                self.assertEqual([case["reach"] for case in receipt["cases"]], [row["reach"] for row in approved])
                self.assertTrue(receipt["allReviewedRoutesPassed"])
                self.assertFalse(receipt["allThreeRoutesPassed"])

    def test_buffered_rpt_requires_matching_complete_console_and_script_trace(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            trace_lines = scoped_trace([TEGEL])
            artifacts = sealed_fixture(root, mission=TEGEL_MISSION, routes=[TEGEL], lines=trace_lines)
            result = json.loads(artifacts.result.read_bytes())
            console, report = root / "engine.log", root / "engine.RPT"
            console.write_text(console.read_text() + "\n".join(trace_lines) + "\n")
            report.write_text("\n".join(trace_lines[:2]) + "\n")
            for path in (console, report):
                result["logSha256"][path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
            write_document(artifacts.result, result)
            receipt = verify(artifacts)
            self.assertTrue(receipt["allReviewedRoutesPassed"])
            self.assertEqual(receipt["bufferedActorTraceLogs"], ["engine.RPT"])
            script_digest = result["logSha256"].pop("script_example.log")
            write_document(artifacts.result, result)
            with self.assertRaisesRegex(ValueError, "Conflicting console and RPT"):
                verify(artifacts)
            result["logSha256"]["script_example.log"] = script_digest
            report.write_text(report.read_text().replace("id=tegeler_see", "id=another_site"))
            result["logSha256"][report.name] = hashlib.sha256(report.read_bytes()).hexdigest()
            write_document(artifacts.result, result)
            with self.assertRaisesRegex(ValueError, "Conflicting console and RPT"):
                verify(artifacts)

    def test_scoped_plan_rejects_empty_duplicate_invalid_and_legacy_mismatches(self):
        cases = (([], TEGEL_MISSION), ([{"reach": "hold", "status": HELD}], TEGEL_MISSION),
                 ([TEGEL, TEGEL], TEGEL_MISSION), ([{**TEGEL, "reach": "broken label"}], TEGEL_MISSION),
                 ([{**TEGEL, "targetDayzXYZ": [49152, 33, 100]}], TEGEL_MISSION),
                 ([{**TEGEL, "targetDayzXYZ": TEGEL["bankDayzXYZ"]}], TEGEL_MISSION),
                 ([TEGEL], "../tegelerSwim.berlinfull"), (ROUTES[:-1], MISSION),
                 (list(reversed(ROUTES)), MISSION), ([TEGEL], MISSION.capitalize()))
        for rows, mission in cases:
            with self.subTest(rows=rows, mission=mission), self.assertRaises(ValueError):
                reviewed_routes({"format": "berlin-surveyed-water-swim-plan-1", "cases": rows}, mission)

    def test_scoped_probe_rejects_wrong_scope_mount_and_spurious_completion(self):
        trace_lines = scoped_trace([TEGEL])
        mutations = ({"probe_ids": ["wrong_reach"]}, {"mount_mission": MISSION}, {"extra_mount": MISSION},
                     {"lines": [trace_lines[0], trace_lines[-1]]}, {"lines": trace_lines[:-1]},
                     {"lines": [line.replace("cases=1", "cases=3") for line in trace_lines]},
                     {"lines": [line.replace("id=tegeler_see", "id=other") for line in trace_lines]},
                     {"lines": [line.replace("native_swim_entered=<14145", "native_swim_entered=<24145")
                                for line in trace_lines]},
                     {"result_outcome": "deadline"})
        for changes in mutations:
            with self.subTest(changes=changes), TemporaryDirectory() as directory:
                options = {"mission": TEGEL_MISSION, "routes": [TEGEL], "lines": trace_lines, **changes}
                with self.assertRaises(ValueError):
                    verify(sealed_fixture(Path(directory), **options))

    def test_scoped_native_swim_without_dry_return_is_nonpassing(self):
        lines = [line.replace("status=returned_to_bank", "status=incomplete") for line in scoped_trace([TEGEL])]
        with TemporaryDirectory() as directory:
            receipt = verify(sealed_fixture(Path(directory), mission=TEGEL_MISSION, routes=[TEGEL], lines=lines))
            self.assertTrue(receipt["cases"][0]["nativeSwimConfirmed"])
            self.assertFalse(receipt["allReviewedRoutesPassed"])

if __name__ == "__main__":
    unittest.main()
