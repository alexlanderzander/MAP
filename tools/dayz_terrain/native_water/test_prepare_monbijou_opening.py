import unittest

from shapely.geometry import Polygon

from audit_monbijou_grid import triangle
from prepare_monbijou_opening import prism_volume, subdivide


class MonbijouOpeningTest(unittest.TestCase):
    def test_sloped_triangular_prism_is_closed_and_has_expected_volume(self):
        points = ((0.0, 0.0, 2.0), (4.0, 0.0, 3.0), (0.0, 3.0, 4.0))
        self.assertAlmostEqual(prism_volume(points, 1.0), 12.0)
        with self.assertRaisesRegex(ValueError, "incorrect winding"):
            prism_volume(tuple(reversed(points)), 1.0)
        with self.assertRaisesRegex(ValueError, "no solid thickness"):
            prism_volume(points, 2.0)

    def test_subdivision_keeps_the_original_collar_and_the_complete_bed(self):
        old = triangle(((0, 0), (8, 0), (0, 8)))
        bed = triangle(((1, 1), (3, 1), (1, 3)))
        old_y = lambda e, n: 8.0 + e / 4.0 + n / 8.0
        bed_y = lambda e, n: 5.0
        facets = subdivide([((0, 0), old, old_y)], [(bed, bed_y)], old.polygon)
        areas = {"restored_original": 0.0, "authored_interpolated_bed": 0.0}
        for _, role, xy, heights in facets:
            expected = old_y if role == "restored_original" else bed_y
            self.assertEqual(heights, tuple(expected(e, n) for e, n in xy))
            areas[role] += Polygon(xy).area
        self.assertEqual(areas, {"restored_original": 30.0, "authored_interpolated_bed": 2.0})


if __name__ == "__main__":
    unittest.main()
