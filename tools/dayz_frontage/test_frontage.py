"""Synthetic tests for front-house location without relying on live networks."""
from pathlib import Path
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

import frontage_probe as front


def mock_building(ident, polygon):
    f = ET.Element(front.BLDG + "Building", {front.GML + "id": ident})
    s = ET.SubElement(f, front.BLDG + "GroundSurface")
    poly = ET.SubElement(s, front.GML + "Polygon")
    ext = ET.SubElement(poly, front.GML + "exterior")
    ring = ET.SubElement(ext, front.GML + "LinearRing")
    p = ET.SubElement(ring, front.GML + "posList")
    vertices = polygon + [polygon[0]]
    p.text = " ".join(f"{x} {y} 35.9" for x, y in vertices)
    return f


class LocationTests(unittest.TestCase):
    def test_pinned_street_entrance_and_outline(self):
        way, polygon, entrance, segments, meta = front.osm_context()
        self.assertEqual(way["id"], front.OSM_WAY)
        self.assertLess(polygon.boundary.distance(entrance), 0.02)
        self.assertGreater(segments.length, 5)
        self.assertIn("© OpenStreetMap contributors", meta["attribution"])

    def test_front_near_street_beats_rear_and_unrelated(self):
        _, shape, entrance, street, _ = front.osm_context()
        original = [
            (391564.52, 5820671.82), (391570.08, 5820668.94),
            (391575.24, 5820666.24), (391571.2, 5820658.04),
            (391562.0, 5820662.62),
        ]
        rear = [
            (391554.647, 5820653.375), (391564.524, 5820648.785),
            (391559.711, 5820638.979), (391549.479, 5820643.837),
        ]
        unrelated = [
            (391585,5820673),(391591,5820673),(391591,5820677),(391585,5820677)
        ]
        features = [mock_building("DEBE_FRONT_TEST", original),
                    mock_building(front.PILOT_ID, rear),
                    mock_building("OTHER", unrelated)]
        with patch.object(front, "buildings", lambda _: iter(features)):
            ranked = front.candidates(Path("/dev/null"), shape, entrance, street, front.PILOT_ID)
        self.assertIn("DEBE_FRONT_TEST", [r["citygml_id"] for r in ranked])
        self.assertFalse(any(r["rear_pilot"] and r["frontage_candidate"] for r in ranked))
        self.assertFalse(any(r["citygml_id"] == "OTHER" and r["frontage_candidate"] for r in ranked))

    def test_photo_tags_do_not_overrule_geometry(self):
        self.assertEqual(front.PILOT_ID, "DEBE01YYK00005P3")
        self.assertEqual(front.OSM_NODE, 1552075065)
        self.assertNotEqual(front.OSM_WAY, "way/225034819")

    def test_preview_source_urls_are_not_input_for_wall_identity(self):
        for title in front.PHOTO_TITLES:
            self.assertTrue(title.startswith("File:"))
        self.assertNotIn("image", front.candidates.__code__.co_varnames)


if __name__ == "__main__":
    unittest.main()
