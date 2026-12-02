import copy
import json
import unittest
from pathlib import Path

from shapely import union_all
from shapely.geometry import Polygon

from prepare_potsdamer_survey import AXIS_IDS, BRIDGE_ID, build, triangle_height


class PotsdamerSurveyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(__file__).resolve().parents[3] / "DataSources/potsdamer-bridge-survey.json"
        cls.survey = json.loads(source.read_text())
        cls.model, cls.profile = build(cls.survey)

    def test_native_roadway_retains_the_actual_cadastral_plan(self):
        origin_e, origin_n, _ = self.model["originUtm"]
        roadway = self.model["roadway"]
        points = [(origin_e + x, origin_n + z) for x, z, _ in roadway["vertices"]]
        triangles = [Polygon([points[i] for i in face]) for face in roadway["faces"]]
        expected = Polygon(self.survey["footprint"])
        actual = union_all(triangles)
        self.assertAlmostEqual(expected.area, 1150.860, places=2)
        self.assertLess(actual.symmetric_difference(expected).area, 0.003)
        self.assertLess(actual.hausdorff_distance(expected), 0.00002)

    def test_both_carriageways_and_outer_deck_edges_are_probeable(self):
        self.assertEqual(self.profile["footprintUuid"], BRIDGE_ID)
        self.assertEqual(set(self.profile["carriageways"]), set(AXIS_IDS))
        self.assertEqual(len(self.profile["fullWidthProbes"]), 3)
        for road in self.profile["carriageways"].values():
            self.assertEqual(len(road["dayzProbes"]), 5)
            self.assertTrue(28 < road["spanMetres"] < 29)
            self.assertTrue(all(37.1 < y < 37.4 for _, y, _ in road["dayzProbes"]))
        for sample in self.profile["fullWidthProbes"]:
            self.assertGreater(sample["widthMetres"], 35)

    def test_faceted_height_survives_rail_partition(self):
        self.assertAlmostEqual(triangle_height([(0, 0), (3, 0), (0, 4)], [0, 3, 4], 1, 1), 2)

    def test_missing_second_cadastral_corridor_stops_the_build(self):
        invalid = copy.deepcopy(self.survey)
        invalid["axes"].pop(AXIS_IDS[1])
        with self.assertRaisesRegex(ValueError, "two official"):
            build(invalid)


if __name__ == "__main__":
    unittest.main()
