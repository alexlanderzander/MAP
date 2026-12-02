"""Parser fixtures for bridge diagnostics. These records are synthetic."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from probe import evaluate, generate_script, load_plan, plan_token


class ProbeTest(unittest.TestCase):
    def setUp(self):
        points = [
            ("bank_a", "approach", 100, 100, 33),
            ("deck_a", "deck", 101, 100, 34),
            ("deck_b", "deck", 102, 100, 34),
            ("deck_c", "deck", 103, 100, 34),
            ("bank_b", "approach", 104, 100, 33),
            ("water", "water", 102, 100, 30.79),
        ]
        self.plan = {
            "schema": 1, "world": "berlinfull", "bridge": "berlin_monbijou_sued",
            "points": [
                {"id": name, "kind": kind, "x": x, "z": z, "y": y, "tolerance": 0.12}
                for name, kind, x, z, y in points
            ],
        }
        self.token = plan_token(self.plan)
        prefix = f"18:50:12 SCRIPT       : [BerlinBridgeProbe]"
        self.begin = f"{prefix} BEGIN {self.token} berlinfull"
        self.end = f"{prefix} END {self.token} 6"
        self.point = f"{prefix} POINT {self.token}"
        good_deck = r"28 28 34 1 34 1 1 0 -3 riffy\berlinfull\berlin_monbijou_sued.p3d"
        self.records = [
            self.begin,
            f"{self.point} bank_a 33 33 33 1 33 0 0 0 -3 -",
            *(f"{self.point} deck_{symbol} {good_deck}" for symbol in "abc"),
            f"{self.point} bank_b 33 33 33 1 33 0 0 0 -3 -",
            f"{self.point} water 28 28 28 1 28 0 1 0 .25 -",
            self.end,
        ]

    def evaluate(self, records):
        return evaluate("\n".join(records), self.plan)

    def test_classifier_reports_measurements_and_separate_manual_walk(self):
        report = self.evaluate(self.records)
        self.assertEqual(report["bridgeMeasurements"], "pass")
        self.assertEqual(report["waterMeasurements"], "pass")
        self.assertEqual(report["manualTraversal"], "requires_in_game_observation")
        self.assertEqual(report["logLines"], [1, 8])

    def test_terrain_fallback_at_matching_height_does_not_count_as_bridge(self):
        records = self.records.copy()
        records[2] = f"{self.point} deck_a 34 34 34 1 34 0 0 0 -3 -"
        self.assertEqual(self.evaluate(records)["bridgeMeasurements"], "fail")

    def test_wrong_roadway_object_does_not_count_as_bridge(self):
        records = self.records.copy()
        records[3] = records[3].replace("berlin_monbijou_sued.p3d", "other_bridge.p3d")
        self.assertEqual(self.evaluate(records)["bridgeMeasurements"], "fail")

    def test_water_missing_is_reported_separately(self):
        records = self.records.copy()
        records[6] = f"{self.point} water 28 28 28 1 28 0 0 0 -6 -"
        report = self.evaluate(records)
        self.assertEqual(report["bridgeMeasurements"], "pass")
        self.assertEqual(report["waterMeasurements"], "fail")

        with tempfile.TemporaryDirectory() as work:
            plan = Path(work) / "probe_plan.json"
            log = Path(work) / "synthetic_script.log"
            plan.write_text(json.dumps(self.plan), encoding="utf-8")
            log.write_text("\n".join(records), encoding="utf-16")
            args = [sys.executable, str(Path(__file__).with_name("probe.py")), "verify",
                    "--plan", str(plan), "--rpt", str(log)]
            optional = subprocess.run(args, capture_output=True, text=True, check=True)
            required = subprocess.run([*args, "--require-water"], capture_output=True, text=True)
            self.assertEqual(required.returncode, 1, required.stderr)
            self.assertEqual(json.loads(optional.stdout), json.loads(required.stdout))

    def test_incomplete_latest_run_does_not_reuse_previous_result(self):
        with self.assertRaisesRegex(ValueError, "No complete latest probe run"):
            self.evaluate([*self.records, self.begin, self.records[1]])

    def test_duplicate_point_cannot_replace_expected_sample(self):
        with self.assertRaisesRegex(ValueError, "missing, unknown or duplicate"):
            self.evaluate([*self.records[:3], self.records[2], *self.records[4:]])

    def test_script_contains_plan_and_documented_dayz_calls(self):
        code = generate_script(self.plan)
        self.assertIn(self.token, code)
        self.assertIn("SurfaceDetectionType.Roadway", code)
        self.assertIn("SurfaceRoadY3D", code)
        self.assertIn("GetShapeName()", code)
        self.assertNotIn("SetPosition(", code)
        for point in self.plan["points"]:
            self.assertIn(f'BerlinBridgeProbe_Point("{point["id"]}"', code)

    def test_plan_rejects_missing_water_point(self):
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / "probe_plan.json"
            self.plan["points"].pop()
            source.write_text(json.dumps(self.plan), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "at least 1 water"):
                load_plan(source)


if __name__ == "__main__":
    unittest.main()
