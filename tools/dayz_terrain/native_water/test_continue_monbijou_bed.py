import unittest

from shapely.geometry import LineString, box

from continue_monbijou_bed import bed_profile, build_strip_mesh, interpolate
from prepare_surface import ORIGIN


class MonbijouContinuationTest(unittest.TestCase):
    def test_inherited_shared_profile_preserves_the_original_control_points(self):
        edges = [
            {"role": "east", "endsDayzXZ": [(12, 0), (12, 3)], "bedHeightMNHN": [31.0, 29.0]},
            {"role": "east", "endsDayzXZ": [(12, 8), (12, 3)], "bedHeightMNHN": [31.0, 29.0]},
        ]
        opening = {"reconstructionSeams": {"explicitHeightSteps": edges}}
        heights, points, segments = bed_profile(opening, "east")
        self.assertEqual(len(segments), 2)
        self.assertEqual(interpolate(heights, points, ORIGIN[1] + 3), 29.0)
        self.assertEqual(interpolate(heights, points, ORIGIN[1] + 5.5), 30.0)
        edges[1]["endsDayzXZ"][1] = (12, 4)
        with self.assertRaisesRegex(ValueError, "complete vertical seam"):
            bed_profile(opening, "east")


    def test_westward_strip_reuses_an_eastern_source_profile(self):
        points = [(0.0, 0.0), (0.0, 2.0), (0.0, 4.0)]
        heights = dict(zip(points, (2.0, 0.5, 2.0)))
        edges = {pair: LineString(pair) for pair in zip(points, points[1:])}
        strip = box(-3.0, 0.0, 0.0, 4.0)
        banks = strip.boundary.difference(LineString(((0.0, 0.0), (0.0, 4.0))).union(
            LineString(((-3.0, 0.0), (-3.0, 4.0)))))
        core = box(-3.0, 1.0, -0.5, 3.0)
        mesh = build_strip_mesh(strip, banks, core, 2.0, -3.0, (heights, points, edges))
        self.assertEqual(mesh["seamSegmentsPreserved"], 2)
        self.assertEqual(mesh["seamMaxHeightErrorM"], 0.0)
        self.assertIn([0.0, 0.5, 2.0], mesh["verticesEnhn"])
        self.assertIn([-3.0, 0.0, 1.0], mesh["verticesEnhn"])


if __name__ == "__main__":
    unittest.main()
