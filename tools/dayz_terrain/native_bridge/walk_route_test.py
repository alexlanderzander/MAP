"""Synthetic fixture coverage for the native-client evidence parser."""

import json
from pathlib import Path
import tempfile
import unittest

from walk_route import TAG, evaluate, generate_script, load_route, plan_token


class WalkRouteTest(unittest.TestCase):
    def setUp(self):
        points = [
            ("west_bank", 0, "ground", None),
            ("south_near", 4, "deck", "berlin_monbijou_sued"),
            ("south_far", 8, "deck", "berlin_monbijou_sued"),
            ("island", 12, "ground", None),
            ("north_near", 16, "deck", "berlin_monbijou_nord"),
            ("north_far", 20, "deck", "berlin_monbijou_nord"),
            ("east_bank", 24, "ground", None),
        ]
        self.route = {
            "schema": 1, "world": "berlinfull", "route": "monbijou_roundtrip",
            "checkpoints": [
                {"id": name, "kind": kind, "x": 100 + x, "z": 100, "y": 33,
                 "radius": 0.8, "tolerance": 0.5, **({"model": model} if model else {})}
                for name, x, kind, model in points
            ],
        }
        self.token = plan_token(self.route)
        self.begin = f"18:50:12 SCRIPT : {TAG} BEGIN {self.token} berlinfull"
        self.positions = list(range(25)) + list(range(23, -1, -1))
        self.records = [self.begin, *(self.sample(i * 200, at) for i, at in enumerate(self.positions))]

    def sample(self, time_ms, at, on_foot=True, shape=None):
        planned_model = "-"
        if 3 <= at <= 9:
            planned_model = "berlin_monbijou_sued"
        if 15 <= at <= 21:
            planned_model = "berlin_monbijou_nord"
        has_object = int(planned_model != "-")
        terrain_y = 30 if has_object else 33
        name = shape or (fr"riffy\berlinfull\{planned_model}.p3d" if has_object else "-")
        return (f"18:50:12 SCRIPT : {TAG} SAMPLE {self.token} {time_ms} {100 + at} 33 100 "
                f"{int(on_foot)} {terrain_y} {has_object} 33 {has_object} {name}")

    def report(self, records=None):
        return evaluate("\n".join(self.records if records is None else records), self.route)

    def test_roundtrip_requires_both_ordered_legs(self):
        report = self.report()
        self.assertEqual(report["roundTrip"], "pass")
        checked = [(v["id"], v["direction"]) for v in report["checkpointVisits"]]
        ordered = [point["id"] for point in self.route["checkpoints"]]
        self.assertEqual(checked, [(name, "outbound") for name in ordered]
                         + [(name, "return") for name in ordered[-2::-1]])
        self.assertEqual(self.report(self.records[:26])["roundTrip"], "incomplete")

    def test_model_identity_is_required(self):
        self.records[17] = self.sample(3200, 16, shape=r"other\unrelated_bridge.p3d")
        report = self.report()
        self.assertEqual(report["roundTrip"], "incomplete")
        self.assertEqual(report["nextCheckpoint"], "north_near")

    def test_vehicle_invalidates_track(self):
        self.records[14] = self.sample(2600, 13, on_foot=False)
        self.assertEqual(self.report()["roundTrip"], "incomplete")

    def test_plausible_order_with_impossible_jumps_fails(self):
        points_only = [self.begin, *(self.sample(i * 200, at) for i, at in enumerate(
            range(0, 25, 4)
        ))]
        self.assertEqual(self.report(points_only)["roundTrip"], "incomplete")

    def test_gap_cannot_combine_two_halves(self):
        separated = [self.begin, *(self.sample(i * 200 + (1200 if i >= 13 else 0), at)
                                  for i, at in enumerate(self.positions))]
        report = self.report(separated)
        self.assertEqual(report["roundTrip"], "incomplete")
        self.assertIn("sampling gap", report["lastInterruption"]["reason"])

    def test_a_new_incomplete_window_does_not_reuse_previous_pass(self):
        end = f"18:50:12 SCRIPT : {TAG} END {self.token}"
        self.assertEqual(self.report([*self.records, end, self.begin, self.sample(15000, 0)])["roundTrip"],
                         "incomplete")

    def test_same_object_cannot_represent_two_bridges(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "route.json"
            path.write_text(json.dumps(self.route), encoding="utf-8")
            self.assertEqual(load_route(path), self.route)
            for point in self.route["checkpoints"]:
                if point.get("model"):
                    point["model"] = "berlin_monbijou_sued"
            path.write_text(json.dumps(self.route), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "distinct bridge models"):
                load_route(path)

    def test_enforce_reads_local_player_and_surface_without_moving_player(self):
        code = generate_script(self.route)
        for signature in ("GetCommand_Move()", "GetTime()", "GetShapeName()", "SurfaceDetectionType.Roadway"):
            self.assertIn(signature, code)
        self.assertNotIn("SetPosition(", code)
        self.assertIn("!g_Game.IsMultiplayer()", code)


if __name__ == "__main__":
    unittest.main()
