import unittest

from shapely.geometry import Polygon, box

from screen_city_building_cohort import screen_candidate_contacts, select_compatible


class CompatibleCitySitesTest(unittest.TestCase):
    def test_exact_collision_can_clear_an_empty_corner_of_the_native_envelope(self):
        records = {name: {"candidateContacts": [], "interiorMode": "ground_floor"} for name in ("a", "b")}
        masks = {"a": Polygon([(0, 0), (3, 0), (3, 1), (1, 1), (1, 3), (0, 3)]),
                 "b": box(1.1, 1.1, 2.9, 2.9)}
        guards = [(name, "body", box(*mask.bounds), 0, 3) for name, mask in masks.items()]
        screen_candidate_contacts(guards, records)
        self.assertEqual(len(records["a"]["candidateContacts"]), 1)
        for row in records.values():
            row["candidateContacts"].clear()
        screen_candidate_contacts(guards, records, lambda name, broad: masks[name])
        self.assertEqual(select_compatible(records), {"a", "b"})

    def test_true_body_and_doorway_overlap_leaves_one_connected_site_on_hold(self):
        records = {name: {"candidateContacts": [], "interiorMode": mode}
                   for name, mode in (("a", "entry_room"), ("b", "ground_floor"), ("c", "ground_floor"))}
        guards = [("a", "entrance", box(1, 0, 2, 1), 0, 2),
                  ("b", "body", box(1.5, 0, 3, 2), 0, 3),
                  ("c", "body", box(5, 5, 6, 6), 0, 3)]
        screen_candidate_contacts(guards, records, lambda name, broad: broad)
        self.assertEqual(select_compatible(records), {"b", "c"})
        self.assertEqual(records["a"]["candidateContacts"][0]["cityGmlId"], "b")
        self.assertFalse(records["b"]["candidateContacts"])
        self.assertEqual(records["b"]["unselectedCandidateContacts"][0]["cityGmlId"], "a")
