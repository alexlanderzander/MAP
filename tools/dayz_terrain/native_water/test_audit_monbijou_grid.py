import unittest

from shapely.geometry import LineString, box

from audit_monbijou_grid import fit_stats, footprint_changes, seam_stats, triangle


class MonbijouGridAuditTest(unittest.TestCase):
    def test_shared_bank_nodes_do_not_qualify_for_terrain_cut(self):
        domain = box(0, 0, 2, 2)
        native = []
        for x in range(-1, 3):
            for z in range(-1, 3):
                p, q, r, s = ((x, z), (x + 1, z), (x, z + 1), (x + 1, z + 1))
                native.extend((triangle((p, q, r)), triangle((q, s, r))))
        face_a = triangle(((0, 0), (2, 0), (0, 2)))
        face_b = triangle(((2, 0), (2, 2), (0, 2)))
        models = [(face_a, lambda x, z: 1.0), (face_b, lambda x, z: 1.0)]
        original = {point: 2.0 for face in native for point in face.points}
        every_bank_and_center, fully_wet = footprint_changes(original, native, models, domain)
        self.assertEqual(len(every_bank_and_center), 9)
        self.assertEqual(fully_wet, {(1, 1)})

    def test_submerged_model_and_unmodified_seam_have_exact_area_and_length(self):
        face = triangle(((0, 0), (4, 0), (0, 3)))
        original = {point: 3.0 for point in face.points}
        models = [(face, lambda x, z: 1.0)]
        metrics = fit_stats([face], original, models, face.polygon, 3.0)
        self.assertEqual(metrics["terrainAboveDesignByOver1CmM2"], 6.0)
        self.assertEqual(metrics["potentialTerrainColumnAtLeast150CmM2"], 0.0)
        self.assertEqual(metrics["authored150CmAreaClearOfTerrainTo1CmM2"], 0.0)
        seam = seam_stats([face], original, models, LineString(((0, 0), (4, 0))))
        self.assertEqual(seam["oldTerrainHigherByOver1CmM"], 4.0)
        self.assertEqual(seam["minimumOldMinusDesignM"], 2.0)


if __name__ == "__main__":
    unittest.main()
