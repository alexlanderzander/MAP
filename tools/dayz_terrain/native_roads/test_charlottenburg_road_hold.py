import unittest

from shapely.geometry import box
from shapely.ops import unary_union

from prepare_street_surfaces import surface_layers


class CharlottenburgRoadHoldTest(unittest.TestCase):
    def test_only_the_named_road_is_removed_and_its_original_priority_is_reserved(self):
        lower_road = box(0, 0, 10, 4)
        hold = box(3, 0, 6, 4)
        other_road = box(5, 1, 8, 2)
        sidewalk = box(2, 0, 8, 5)
        cycleway = box(2, 0, 8, 4.5)
        bridge = box(3, 0, 4, 1)
        water = box(0, 0, 1, 1)
        scope = box(0, 0, 10, 5)
        survey = {
            "road_carriageways": [("held", lower_road), ("unrelated", other_road)],
            "road_cycleways": [("crossing", cycleway)],
            "road_sidewalks": [("crossing", sidewalk)],
        }
        sources = {key: {"license": "fixture"} for key in survey}
        baseline = {kind: shape for kind, shape, _ in surface_layers(
            sources, survey.__getitem__, scope, water, bridge)}
        candidate = {kind: shape for kind, shape, _ in surface_layers(
            sources, survey.__getitem__, scope, water, bridge, carriageway_holds={"held": hold})}
        expected = unary_union([lower_road.difference(hold), other_road]).difference(water.union(bridge))
        self.assertTrue(candidate["carriageway"].equals(expected))
        self.assertGreater(candidate["carriageway"].intersection(hold).area, 0.)
        self.assertEqual(candidate["carriageway"].intersection(bridge).area, 0.)
        for kind in ("cycleway", "sidewalk"):
            self.assertTrue(candidate[kind].equals(baseline[kind]))
            self.assertEqual(candidate[kind].intersection(hold).area, 0.)


if __name__ == "__main__":
    unittest.main()
