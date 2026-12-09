"""Synthetic tests for front-house location without relying on live networks."""
from pathlib import Path
import unittest
from urllib.error import HTTPError, URLError
from unittest.mock import call, patch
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


class TileTransportTests(unittest.TestCase):
    def test_timeout_recovers_without_changing_source(self):
        with patch.object(front, "get", side_effect=[URLError(TimeoutError("timed out")), b"PK data"]) as get, \
                patch.object(front.time, "sleep") as sleep:
            self.assertEqual(front.download_official_tile(), b"PK data")
        self.assertEqual(get.call_args_list, [call(front.TILE_URL, 90_000_000)] * 2)
        sleep.assert_called_once_with(2)

    def test_persistent_timeout_is_bounded_and_fails(self):
        with patch.object(front, "get", side_effect=TimeoutError("timed out")) as get, \
                patch.object(front.time, "sleep") as sleep:
            with self.assertRaises(TimeoutError):
                front.download_official_tile()
        self.assertEqual(get.call_count, 3)
        self.assertEqual(sleep.call_args_list, [call(2), call(4)])

    def test_http_503_retries_but_404_does_not(self):
        def error(code):
            return HTTPError(front.TILE_URL, code, "test", {}, None)
        with patch.object(front, "get", side_effect=[error(503), error(404)]) as get, \
                patch.object(front.time, "sleep") as sleep:
            with self.assertRaises(HTTPError) as raised:
                front.download_official_tile()
        self.assertEqual(raised.exception.code, 404)
        self.assertEqual(get.call_count, 2)
        sleep.assert_called_once_with(2)

    def test_invalid_payload_and_non_timeout_url_error_are_not_retried(self):
        for exc in (ValueError("oversize response"), URLError("certificate error")):
            with self.subTest(exc=exc), patch.object(front, "get", side_effect=exc) as get, \
                    patch.object(front.time, "sleep") as sleep:
                with self.assertRaises(type(exc)):
                    front.download_official_tile()
                get.assert_called_once()
                sleep.assert_not_called()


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
