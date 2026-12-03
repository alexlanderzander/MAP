import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from verify_surveyed_water_swim import CASES, MISSION, TERRAIN, archive_loads, markers, parse_trace, verify


TERRAIN_HASH = "1" * 64
ROOT = "/tmp/swim/@berlinfull"
ROUTES = [{"reach": reach, "status": "reviewed_geometric_swim_route",
           "bankDayzXYZ": [35010.7399, 32.5657, 15574], "targetDayzXYZ": [35010.7399, 29.4368, 15598]}
          for reach in CASES]
MOUNT = f"22:53:55 ENGINE : FileSystem: Adding relative directory '{Path(ROOT).parent}/mpmissions/{MISSION}' to filesystem under name mission"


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


class SwimEvidenceTest(unittest.TestCase):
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
            artifacts = SimpleNamespace(**{name: root / name for name in
                                        ("package_proof", "probe", "init", "routes", "launch", "result")})

            def write(path, value):
                data = json.dumps(value).encode()
                path.write_bytes(data)
                return hashlib.sha256(data).hexdigest()

            case_archive = "berlin_city_lod2_371_5809.pbo"
            models = {case_archive: "2" * 64}
            package = {"archives_sha256": {TERRAIN: TERRAIN_HASH, **models}, "wrp_sha256": "3" * 64}
            probe = {"mission": MISSION, "compiledWrpSha256": package["wrp_sha256"], "stagedRoutes": 3,
                     "terrainArchiveSha256": TERRAIN_HASH, "modelArchivesSha256": models,
                     "packageProofSha256": write(artifacts.package_proof, package),
                     "initSha256": write(artifacts.init, "mission init fixture"),
                     "routePlanSha256": write(artifacts.routes, {"format": "berlin-surveyed-water-swim-plan-1",
                                                              "cases": ROUTES}),
                     "format": "berlin-surveyed-water-swim-probe-1", "nativeGameRun": False}
            launch = {**probe, "format": "berlin-surveyed-water-swim-runtime-1", "evidenceKind": "native_engine",
                      "swimProbeInputProofSha256": write(artifacts.probe, probe), "world": "berlinfull", "cases": 3,
                      "dayzServerSha256": "4" * 64, "addonRoot": ROOT, "networkIsolated": True,
                      "survivorsArchiveSha256": "5" * 64}
            result = {"format": "berlin-surveyed-water-swim-process-result-1", "outcome": "probe_reported_done",
                      "engineProcessExitCode": 0, "launchSha256": write(artifacts.launch, launch), "logSha256": {}}
            console = root / "engine.log"
            script = root / "script_example.log"
            console_lines = (archive_log("berlinfull") + archive_log(Path(case_archive).stem) +
                             archive_log("riffy_survivors", str(Path(ROOT).parent / "@riffysurvivors")) + [MOUNT])
            for path, lines in ((console, console_lines), (script, trace())):
                data = ("\n".join(lines) + "\n").encode()
                path.write_bytes(data)
                result["logSha256"][path.name] = hashlib.sha256(data).hexdigest()
            write(artifacts.result, result)
            receipt = verify(artifacts)
            self.assertEqual(receipt["actorTraceLogs"], [script.name])
            self.assertEqual(receipt["nativeLoadedArchives"], [case_archive, TERRAIN])
            self.assertEqual(receipt["nativeLoadedCompanionArchives"], {"riffy_survivors.pbo": "5" * 64})
            self.assertTrue(receipt["allThreeRoutesPassed"])
            console.write_text("Different run\n")
            with self.assertRaisesRegex(ValueError, "log hash mismatch"):
                verify(artifacts)


if __name__ == "__main__":
    unittest.main()
