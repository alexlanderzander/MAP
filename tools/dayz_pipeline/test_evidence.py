"""Regression cases for attributing a building versus one subdivision of its footprint."""

import json
from pathlib import Path
import tempfile
import unittest

from shapely.geometry import box, mapping

import evidence


class FootprintMatch(unittest.TestCase):
    building = dict(id="example", origin_utm=[0, 0, 0], footprint=[[0, 0], [10, 0], [10, 10], [0, 10]],
                    crs="EPSG:25833", tags={"building:material": "stone"})

    @staticmethod
    def candidate(i, bounds):
        return dict(id=f"way/{i}", version=1, geometry=mapping(box(*bounds)), tags={"building:material": "brick",
                    "building:levels": "4"}, entrances=[{"utm": [3, 0]}, {"utm": [5, 5]}])

    def test_confirmed_and_ambiguous_outlines(self):
        first = self.candidate(1, [0, 0, 10, 10])
        similar = self.candidate(2, [0, 0, 9.5, 10])
        self.assertEqual(evidence.match(self.building, [first, similar])[0], "ambiguous")
        snapshot = {"schema": 1, "building_id": "example", "crs": "EPSG:25833", "sources": [],
                    "attribution": "test", "license": "test", "candidates": [first]}
        with tempfile.TemporaryDirectory() as out:
            path = Path(out) / "snapshot.json"
            path.write_text(json.dumps(snapshot))
            result, report = evidence.enrich(self.building, path)
        self.assertEqual(report["status"], "matched")
        self.assertEqual(result["tags"], {"building:material": "stone", "building:levels": "4"})
        self.assertEqual(report["entrances"], [{"utm": [3, 0]}])

    def test_larger_parent_and_no_overlap(self):
        self.assertEqual(evidence.match(self.building, [self.candidate(1, [-20, -20, 20, 20])])[0], "insufficient_overlap")
        self.assertEqual(evidence.match(self.building, [self.candidate(1, [12, 0, 20, 10])])[0], "no_overlap")

    def test_pilot_reports_parent_without_applying_its_tags(self):
        building = evidence.load_building()
        result, report = evidence.enrich(building)
        best = report["ranked"][0]
        self.assertEqual((report["status"], best["id"]), ("insufficient_overlap", "way/23816446"))
        self.assertAlmostEqual(best["iou"], .264, places=3)
        self.assertGreater(best["target_coverage"], .99)
        self.assertEqual(result["tags"], building["tags"])
