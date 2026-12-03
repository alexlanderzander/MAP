import copy
import math
import unittest

import shapely
from shapely.geometry import Point, Polygon, box

from add_upper_floors import (
    CLEAR_HEIGHT,
    GroundPlane,
    HALF_WIDTH,
    Ineligible,
    floor_with_stairs,
    rectangle,
    translated,
)
from city_interiors import MAX_GRADE, ROADWAY_TEXTURE, surface, terrain_grade, triangulated


def surveyed_shell(width=20, depth=16, slope=0):
    room = box(-width / 2, -depth / 2, width / 2, depth / 2)
    wall = triangulated(room.buffer(0.24, join_style=2).difference(room))
    triangles = triangulated(room)
    base = 0.06
    floor = surface([0.3, 0.3, 0.3, 1], triangles, lambda _x, y: base + (y + depth / 2) * slope)
    ceiling_y = round(base + depth * slope + 2.58, 4)
    ceiling = surface([0.4, 0.4, 0.4, 1], triangles, ceiling_y)
    roof = {**surface([0.5, 0.5, 0.5, 1], triangles, 6), "kind": "roof"}
    return {
        "name": "berlin_fixture", "dayzXYZ": [21300, 34, 22500], "originUtm": [389300, 5818500, 34],
        "footprintBasis": "citygml_ground_surface", "visualSurfaces": [roof, floor, ceiling],
        "collisionBottom": -0.5, "collisionTop": 6,
        "collisionComponents": wall + triangles,
        "collisionLimits": [(-0.5, 6)] * len(wall) + [(ceiling_y, ceiling_y + 0.15)] * len(triangles),
        "roadway": {**floor, "surface": ROADWAY_TEXTURE},
        "interior": {"mode": "ground_floor", "terrainAdapted": True,
            "entrance": {"localXYZ": [0, -depth / 2 - 0.24, base], "inwardXY": [0, 1]},
            "lootSlots": [{"id": f"ground_{i}", "localXYZ": [x, 0, 0.11]}
                          for i, x in enumerate((-width / 4, width / 4))]},
    }


class UpperFloorTests(unittest.TestCase):
    def test_continuous_ramp_and_reachable_second_storey_keep_the_surveyed_shell(self):
        source = surveyed_shell()
        original = copy.deepcopy(source)
        floor = floor_with_stairs(source)
        self.assertEqual(source, original)
        self.assertEqual(floor, floor_with_stairs(source))
        self.assertEqual(floor["originUtm"], original["originUtm"])
        self.assertEqual(floor["visualSurfaces"][:2], original["visualSurfaces"][:2])
        evidence, = floor["interior"]["upperFloors"]
        self.assertGreaterEqual(evidence["minimumHeadroomM"], 2.2)
        self.assertLessEqual(evidence["risePerStepM"], 0.145)
        self.assertLess(evidence["stairGrade"], MAX_GRADE)
        self.assertIn(evidence["upperLootCandidates"], range(1, 5))

        x, y, base = evidence["stairStartLocal"]
        direction = evidence["stairDirection"]
        run = evidence["stairRunM"]
        lateral = -direction[1], direction[0]
        stair = rectangle((x, y), lateral, direction, HALF_WIDTH, 0, run)
        upper = evidence["heightM"]
        supported = [Polygon(part) for part, heights in zip(floor["collisionComponents"], floor["collisionLimits"], strict=True)
                     if heights == (upper - 0.15, upper)]
        room = shapely.union_all(supported)
        self.assertAlmostEqual(room.intersection(stair).area, 0, places=5)
        self.assertAlmostEqual(room.area + stair.area, 320, places=5)
        roadway = floor["roadway"]
        slopes = []
        for face in roadway["faces"]:
            points = [roadway["vertices"][index] for index in face]
            self.assertTrue(Polygon([point[:2] for point in points]).exterior.is_ccw)
            if max(value[2] for value in points) > min(value[2] for value in points):
                slopes.append(terrain_grade(*points))
                self.assertEqual({value[2] for value in points}, {base, upper})
        self.assertEqual(len(slopes), 2)
        self.assertTrue(all(0 < grade <= MAX_GRADE for grade in slopes))
        top = translated((x, y), direction, run)
        self.assertTrue(room.covers(Point(*top)))
        slot = next(slot for slot in floor["interior"]["lootSlots"] if slot.get("usage") == "upper_floor")
        self.assertTrue(room.covers(Point(*slot["localXYZ"][:2])))
        self.assertAlmostEqual(slot["localXYZ"][2], upper + 0.05, places=4)
        self.assertTrue(any(math.isclose(bottom, upper + CLEAR_HEIGHT) for bottom, top in floor["collisionLimits"]))

    def test_rejects_an_overlapping_low_roof_triangle_even_with_a_high_roof_above(self):
        source = surveyed_shell()
        low = surface([0.5, 0.5, 0.5, 1], [((-6, -6), (-2, -6), (-3, -3))], 4)
        source["visualSurfaces"].append({"kind": "roof", **low})
        with self.assertRaisesRegex(Ineligible, "insufficient_surveyed_roof_headroom"):
            floor_with_stairs(source)

    def test_rejects_too_little_stair_space_and_unusable_terrain(self):
        with self.assertRaisesRegex(Ineligible, "no_clear_stair"):
            floor_with_stairs(surveyed_shell(8, 8))
        source = surveyed_shell()
        source["interior"]["terrainAdapted"] = False
        with self.assertRaisesRegex(Ineligible, "needs_surveyed_terrain_adjusted"):
            floor_with_stairs(source)

    def test_accepts_a_short_landing_on_a_verified_slope(self):
        source = surveyed_shell(slope=0.012)
        floor = floor_with_stairs(source)
        evidence, = floor["interior"]["upperFloors"]
        self.assertGreater(evidence["stairStartLocal"][2], 0.06)
        self.assertGreater(evidence["heightM"], 2.79)

    def test_rejects_ground_which_breaks_through_an_otherwise_clear_ramp(self):
        room = box(-4, -5, 4, 12)
        triangles = [*triangulated(box(-4, -5, 4, 0)), *triangulated(box(-4, 0, 4, 12))]
        floor = surface([0.3, 0.3, 0.3, 1], triangles, lambda _x, y: 0.06 + max(0, y) * 0.275)
        ground = GroundPlane(floor, room)
        run = 10.1
        hole = rectangle((0, 0), (1, 0), (0, 1), HALF_WIDTH, 0, run)
        self.assertIsNone(ground.stair_base((0, 0), (1, 0), (0, 1), run, 2.79, hole))


if __name__ == "__main__":
    unittest.main()
