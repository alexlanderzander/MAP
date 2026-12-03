import unittest

from shapely.geometry import box

from report_city_overlaps import overlap


class OverlapTests(unittest.TestCase):
    def test_detects_positive_shared_area_and_height(self):
        area, height = overlap(box(0, 0, 3, 5), (28, 35), box(2, 4, 4, 8), (31, 42))
        self.assertAlmostEqual(area.area, 1)
        self.assertAlmostEqual(height, 4)

    def test_ignores_touching_facades_courtyards_and_separate_storeys(self):
        first = box(0, 0, 10, 10).difference(box(3, 3, 7, 7))
        for second, interval in [
            (box(10, 4, 12, 6), (28, 35)),
            (box(4, 4, 6, 6), (28, 35)),
            (box(1, 1, 2, 2), (35, 38)),
        ]:
            with self.subTest(interval=interval, geometry=second.wkt):
                self.assertIsNone(overlap(first, (28, 35), second, interval))
