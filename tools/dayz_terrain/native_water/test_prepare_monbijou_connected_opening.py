import unittest

from prepare_monbijou_connected_opening import joins, float32_check


class ConnectedOpeningTest(unittest.TestCase):
    def test_cells_share_complete_joint_and_reject_a_height_mismatch(self):
        west = {"role": "authored_interpolated_bed",
                "topVertices": [[0, 0, 2.0], [-4, 3, 2.0], [0, 3, 1.0]]}
        east = {"role": "authored_interpolated_bed",
                "topVertices": [[0, 0, 2.0], [0, 3, 1.0], [4, 0, 2.0]]}
        cells = {"cells": [{"triangles": [west]}, {"triangles": [east]}]}
        result, = joins(cells, {0: 3.0})
        self.assertEqual(result["pairedEdges"], 1)
        self.assertEqual(result["maxHeightMismatchM"], 0.0)
        east["topVertices"][1][2] = 1.125
        with self.assertRaisesRegex(ValueError, "height changed"):
            joins(cells, {0: 3.0})

    def test_float32_projection_preserves_a_small_real_cell_partition(self):
        one = {"topVertices": [(0, 0, 28.7), (0.125, 0, 29.0), (0, 0.125, 30)]}
        checks = float32_check([{"gridColumnSouthRow": [0, 0], "triangles": [one]}])
        self.assertGreater(checks["minimumPlacedTriangleAreaM2"], 0.0)
        self.assertEqual(checks["splitSharedPointCount"], 0)


if __name__ == "__main__":
    unittest.main()
