import unittest

from continue_monbijou_bed import bed_profile, interpolate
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


if __name__ == "__main__":
    unittest.main()
