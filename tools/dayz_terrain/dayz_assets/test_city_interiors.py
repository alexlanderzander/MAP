import math
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

import shapely
from shapely.geometry import LineString, Point, Polygon, box

from city_interiors import DOOR_HEIGHT, DOOR_WIDTH, FLOOR_Y, generate, loot_slots, rectangle, roadway_elevation
from native_ground import NativeGround
from native_room_fit import affine_height


def model_for(footprint):
    vertices = []
    faces = []
    for boundary in (footprint.exterior, *footprint.interiors):
        ring = list(boundary.coords)
        for start, end in zip(ring, ring[1:]):
            at = len(vertices)
            vertices.extend((*p, h) for p, h in ((start, 0), (end, 0), (end, 5), (start, 5)))
            faces.extend(((at, at + 1, at + 2), (at, at + 2, at + 3)))
    return {"name": "berlin_surveyed_01", "collisionTop": 5, "groundHeightRangeM": 0.1,
            "visualSurfaces": [{"kind": "wall", "color": [0.8, 0.8, 0.8, 1], "vertices": vertices, "faces": faces}]}


class InteriorTest(unittest.TestCase):
    def test_authored_entrance_wall_and_roadway_follow_real_outline(self):
        footprint = box(0, 0, 12, 8).difference(box(7, 3, 10, 5))
        road = LineString([(-5, -2), (15, -2)])
        result, reason = generate(model_for(footprint), footprint, lambda _: False, road.distance)
        self.assertIsNone(reason)
        room = result["interior"]
        door = room["entrance"]
        self.assertEqual(door["widthM"], DOOR_WIDTH)
        self.assertEqual(door["clearHeightM"], DOOR_HEIGHT)
        cx, cz, _ = door["localXYZ"]
        self.assertEqual(cz, 0)
        nx, nz = door["inwardXY"]
        doorway = rectangle((cx, cz), (nz, -nx), (nx, nz), DOOR_WIDTH / 2 - 0.02, -0.07, 0.35)
        at_head_height = [Polygon(part) for part, (lower, upper) in
                          zip(result["collisionComponents"], result["collisionLimits"], strict=True)
                          if lower < 1.65 < upper]
        walls = shapely.union_all(at_head_height)
        self.assertLess(walls.intersection(doorway).area, 1e-8)
        self.assertTrue(walls.covers(Point(0.1, 2)))
        floor = result["roadway"]
        floor_union = shapely.union_all([Polygon([floor["vertices"][index][:2] for index in face]) for face in floor["faces"]])
        self.assertLess(floor_union.symmetric_difference(footprint).area, 1e-8)
        self.assertEqual({vertex[2] for vertex in floor["vertices"]}, {FLOOR_Y})
        self.assertTrue(room["lootSlots"])
        self.assertTrue(all(footprint.contains(Point(*slot["localXYZ"][:2])) and
                            math.isclose(slot["localXYZ"][2], FLOOR_Y + 0.05) and
                            len(slot["id"]) <= 64 for slot in room["lootSlots"]))

    def test_split_grade_and_blocked_approach_stay_exterior_only(self):
        footprint = box(0, 0, 10, 10)
        model = model_for(footprint)
        self.assertEqual(generate(model, footprint, lambda _: True, lambda _: 0),
                         (None, "no_clear_approach_with_matching_source_facade"))
        model["groundHeightRangeM"] = 1.2
        self.assertEqual(generate(model, footprint, lambda _: False, lambda _: 0),
                         (None, "split_level_surveyed_foundation"))

    def test_selects_an_open_part_of_a_surrounded_facade(self):
        footprint = box(0, 0, 20, 10)
        clear_access = box(1.0, -2.0, 3.8, 0.0)
        result, reason = generate(model_for(footprint), footprint,
                                  lambda candidate: not clear_access.covers(candidate),
                                  lambda point: abs(point.y))
        self.assertIsNone(reason)
        center = result["interior"]["entrance"]["localXYZ"]
        self.assertTrue(clear_access.covers(Point(*center[:2])))
        self.assertTrue(result["interior"]["lootSlots"])

    def test_native_slope_adapts_floor_and_portal_without_raising_the_facade(self):
        footprint = box(0, 0, 13, 9)
        model = model_for(footprint)
        model["originUtm"] = (8, 8, 35)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "fixture.wrp"
            heights = [35.8 + 0.6 * column + 0.2 * row for row in range(4) for column in range(4)]
            path.write_bytes(struct.pack("<4s4If16f", b"1WZD", 1, 1, 4, 4, 48, *heights))
            with NativeGround(path, [0, 0, 48, 48]) as terrain:
                result, reason = generate(model, footprint, lambda _: False, lambda point: abs(point.y), terrain)
                self.assertIsNone(reason)
                self.assertTrue(result["interior"]["terrainAdapted"])
                self.assertGreater(result["interior"]["entrance"]["localXYZ"][2], 0.8)
                for x, z, y in result["roadway"]["vertices"]:
                    self.assertAlmostEqual(y, terrain.height(8 + x, 8 + z) - 35 + FLOOR_Y, places=4)
                self.assertEqual({y for _, _, y in result["visualSurfaces"][0]["vertices"]} & {0, 5}, {0, 5})
                for slot in result["interior"]["lootSlots"]:
                    x, z, y = slot["localXYZ"]
                    self.assertAlmostEqual(y, terrain.height(8 + x, 8 + z) - 35 + FLOOR_Y + 0.05, places=4)

    def test_loot_uses_the_exported_floor_over_a_clamped_terrain_slope(self):
        cases = ((box(0, 0, 13, 9), 35.8, "ground_floor", "0002", (3, 3)),
                 (box(0, 0, 50, 20), 37.55, "entry_room", "0003", (27, 3)))
        with TemporaryDirectory() as folder:
            path = Path(folder) / "fixture.wrp"
            heights = [35.0 + 0.9 * column for _ in range(8) for column in range(8)]
            path.write_bytes(struct.pack("<4s4If64f", b"1WZD", 1, 1, 8, 8, 96, *heights))
            with NativeGround(path, [0, 0, 96, 96]) as terrain:
                for footprint, base, mode, suffix, position in cases:
                    with self.subTest(mode=mode):
                        model = model_for(footprint)
                        model["originUtm"] = (8, 8, base)
                        result, reason = generate(model, footprint, lambda _: False, lambda point: abs(point.y), terrain)
                        self.assertIsNone(reason)
                        self.assertEqual(result["interior"]["mode"], mode)
                        slot = next(s for s in result["interior"]["lootSlots"] if s["id"].endswith(suffix))
                        self.assertEqual(tuple(slot["localXYZ"][:2]), position)
                        x, z = position
                        floor = result["roadway"]
                        faces = [[floor["vertices"][i] for i in indices] for indices in floor["faces"]]
                        hits = [face for face in faces if Polygon([p[:2] for p in face]).covers(Point(x, z))]
                        self.assertTrue(hits)
                        for face in hits:
                            plane = affine_height([p[:2] for p in face], [p[2] for p in face])
                            self.assertAlmostEqual(slot["localXYZ"][2], plane(x, z) + 0.05, delta=0.00006)
                        old_y = max(FLOOR_Y, terrain.height(8 + x, 8 + z) - base + FLOOR_Y) + 0.05
                        self.assertGreater(slot["localXYZ"][2] - old_y, 0.02)

    def test_roadway_sampling_accepts_shared_edges_but_not_gaps_or_conflicting_surfaces(self):
        floor = {"vertices": [(0, 0, 0.10), (6, 0, 0.34), (0, 6, 0.16), (6, 6, 0.60)],
                 "faces": [(0, 1, 2), (1, 3, 2)]}
        elevation = roadway_elevation(floor)
        self.assertAlmostEqual(elevation(3, 3), 0.25)
        self.assertIsNone(elevation(6.001, 3))
        raised = [(x, z, y + 3) for x, z, y in floor["vertices"][:3]]
        overlap = {"vertices": floor["vertices"] + raised, "faces": floor["faces"] + [(4, 5, 6)]}
        self.assertIsNone(roadway_elevation(overlap)(2, 2))

    def test_unsupported_slot_does_not_shift_remaining_ids_or_positions(self):
        floor = {"vertices": [(0, 0, FLOOR_Y), (8, 0, FLOOR_Y), (0, 8, FLOOR_Y), (8, 8, FLOOR_Y)],
                 "faces": [(0, 1, 2), (1, 3, 2)]}
        slots = loot_slots("building", box(0, 0, 12, 8), (6, 0), (0, 1), floor)
        self.assertEqual([(slot["id"], slot["localXYZ"][:2]) for slot in slots], [
            ("building_floor_0001", [6., 4.]), ("building_floor_0002", [3., 3.]),
            ("building_floor_0004", [3., 6.]), ("building_floor_0005", [6., 6.]),
        ])

    def test_large_true_footprint_can_have_a_local_entrance_room(self):
        footprint = box(0, 0, 50, 20)
        model = model_for(footprint)
        model["collisionTop"] = 42
        result, reason = generate(model, footprint, lambda _: False, lambda point: abs(point.y))
        self.assertIsNone(reason)
        self.assertEqual(result["interior"]["mode"], "entry_room")
        self.assertLess(result["interior"]["clearFloorAreaM2"], 100)
        geo = result["roadway"]
        floor = shapely.union_all([Polygon([geo["vertices"][i][:2] for i in t]) for t in geo["faces"]])
        self.assertTrue(footprint.covers(floor))
        self.assertTrue(any(mesh.get("kind") == "interior_wall" for mesh in result["visualSurfaces"]))


if __name__ == "__main__":
    unittest.main()
