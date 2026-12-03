import struct
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from shapely.geometry import box

from audit_reach_terrain import NativeGround, depth_report, terrain_parts


class ReachTerrainAuditTest(unittest.TestCase):
    def assert_water_areas(self, slope, stage, cut_hole, expected):
        domain = box(0.0, 0.0, 12.0, 12.0)
        if cut_hole:
            domain = domain.difference(box(1.0, 1.0, 2.0, 2.0))
        with TemporaryDirectory() as tmp:
            wrp = Path(tmp) / "test.wrp"
            heights = [slope * e for _ in range(4) for e in range(4)]
            wrp.write_bytes(struct.pack("<4s4If16f", b"8WVR", 4, 4, 4, 4, 12.0, *heights))
            with NativeGround(wrp, (0.0, 0.0, 48.0, 48.0)) as ground:
                areas = depth_report(terrain_parts(ground, domain, stage))
        self.assertEqual(list(areas), ["positiveColumnM2", "atLeast5CmM2", "atLeast150CmM2"])
        for area, value in zip(areas.values(), expected):
            self.assertAlmostEqual(area, value, places=9)

    def test_sloped_grid_has_exact_threshold_areas_and_preserves_a_hole(self):
        # ground(x,z) = x/4, so the three depth contours lie at x = 8, 7.8, 2 metres.
        self.assert_water_areas(3.0, 2.0, True, (95.0, 92.6, 23.0))

    def test_flat_terrain_equal_to_surface_has_no_column(self):
        self.assert_water_areas(0.0, 0.0, False, (0.0, 0.0, 0.0))

    def test_flat_terrain_exactly_at_positive_threshold_includes_the_plateau(self):
        self.assert_water_areas(0.0, 1.5, False, (144.0, 144.0, 144.0))


if __name__ == "__main__":
    unittest.main()
