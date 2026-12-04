#!/usr/bin/env python3
"""Verify the bounded Brandenburg Gate partition and conserved walk corridors."""

import unittest

import numpy as np
from shapely.geometry import Polygon, box

from prepare_brandenburg_gate import (
    CENTRAL_PARTS, MAX_VISUAL_CORNERS, MAX_VISUAL_POINTS, PARTS, PIVOTS,
    authored_collision, require_visual_budget, triangle_partitions,
)


class BrandenburgGateSplit(unittest.TestCase):
    def test_partition_keeps_every_triangle_whole_and_uses_one_center_pivot(self):
        examples = (
            (-15., (8., 8., 7.), 'mitte_sued'),
            (0., (13.47, 13.6, 13.6), 'mitte_nord'),
            (1., (13.48, 13.5, 14.), 'mitte_fries'),
            (1., (16.9, 17.1, 17.2), 'mitte_attika'),
            (1., (20., 21., 21.), 'mitte_quadriga'),
            (21., (8., 8., 7.), 'nord'),
            (-22., (8., 8., 7.), 'sued'),
        )
        triangles = np.array([[(u, 0., h[0]), (u - .1, 1., h[1]), (u + .1, 0., h[2])]
                              for u, h, _ in examples])
        masks = triangle_partitions(triangles)
        self.assertEqual(tuple(masks), PARTS)
        np.testing.assert_array_equal(np.sum(list(masks.values()), axis=0), np.ones(len(examples)))
        self.assertEqual([next(part for part in masks if masks[part][i]) for i in range(len(examples))],
                         [owner for _, _, owner in examples])
        self.assertEqual({PIVOTS[part] for part in CENTRAL_PARTS}, {(0, 0)})

    def test_pedestal_matches_original_extent_and_five_corridors_are_clear(self):
        columns = [-15.25, -9.85, -4.2, 3.25, 8.85, 15.25]
        solids = authored_collision(columns)
        attic = next((ring, span) for label, ring, span in solids['mitte_attika'] if label == 'attic_below_pedestal')
        label, ring, span = solids['mitte_quadriga'][0]
        self.assertEqual(label, 'pedestal')
        self.assertEqual(ring, attic[0])
        self.assertEqual(attic[1][1], span[0])
        self.assertEqual((attic[1][0], span[1]), (16.8, 20.))
        prisms = [(tuple(ring), span) for group in solids.values() for _, ring, span in group]
        self.assertEqual(len(prisms), 146)
        self.assertEqual(len(set(prisms)), len(prisms))
        low_solids = [Polygon(ring) for ring, (lo, hi) in prisms if lo < 2.2 < hi]
        for left, right in zip(columns, columns[1:]):
            center = (left + right) / 2
            lane = box(center - .9, -8., center + .9, 8.)
            self.assertFalse(any(solid.intersects(lane) for solid in low_solids))

    def test_measured_native_rejection_and_corner_budget_fail_before_export(self):
        require_visual_budget('bounded', MAX_VISUAL_POINTS, MAX_VISUAL_CORNERS)
        with self.assertRaisesRegex(ValueError, 'exceeds native input budget'):
            require_visual_budget('original center', 33_429, 28_328 * 3)
        with self.assertRaisesRegex(ValueError, 'exceeds native input budget'):
            require_visual_budget('fan', 10_000, MAX_VISUAL_CORNERS + 1)


if __name__ == '__main__':
    unittest.main()
