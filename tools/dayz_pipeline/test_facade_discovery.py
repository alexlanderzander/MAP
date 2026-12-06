"""Check Wikimedia facade discovery cannot silently treat nearby photos as exact."""
import unittest
from facade_discovery import classify, classify_pages, house_numbers, plain


class FacadePhotoDiscoveryTests(unittest.TestCase):
    def test_strip_html_description(self):
        self.assertEqual(plain({"value": "<b>Sophienstraße</b> 5"}), "Sophienstraße 5")

    def test_same_address_is_not_a_wall_match(self):
        status, _, points = classify("File:Berlin-Mitte,Sophienstraße 5.JPG", "")
        self.assertEqual((status, points), ("same_address_unmatched", 20))

    def test_other_address_is_rejected(self):
        status, _, points = classify("File:Facade brick building i Sophienstrasse Berlin-Mitte.jpg",
                                     "Facade brick building No. 8 in Sophienstrasse Berlin Mitte")
        self.assertEqual((status, points), ("other_address", 0))

    def test_photo_sequence_not_a_house_number(self):
        self.assertEqual(house_numbers("Handwerkervereinshaus in der Sophienstraße 2026 5.jpeg"), set())

    def test_multiple_house_numbers(self):
        self.assertEqual(house_numbers("Sophienstrasse No 3 and 5 Berlin Mitte"), {3, 5})

    def test_memorial_stones_are_not_facade_evidence(self):
        status, _, points = classify("File:Stolperstein Sophienstr 5 (Mitte) Alfred Koh.jpg", "")
        self.assertEqual((status, points), ("non_facade_subject", -10))

    def test_other_landmark_is_not_facade_evidence(self):
        status, _, points = classify("File:Handwerkervereinshaus in der Sophienstraße.jpeg", "")
        self.assertEqual((status, points), ("different_building", -5))

    def test_geotagged_interior_is_not_façade_evidence(self):
        status, _, points = classify("File:Anne Frank Centre Library.jpg", "Books on shelves")
        self.assertEqual((status, points), ("no_building_identity", -10))

    def test_source_license_not_game_license(self):
        example = [{"title": "File:Berlin-Mitte,Sophienstraße 5.JPG",
                    "imageinfo": [{"mime": "image/jpeg", "sha1": "a" * 40,
                                   "thumburl": "https://upload.wikimedia.org/example.jpg",
                                   "extmetadata": {
                                       "ImageDescription": {"value": "Street facade at Sophienstraße 5"},
                                       "LicenseShortName": {"value": "CC BY-SA 4.0"},
                                       "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0/"},
                                       "Artist": {"value": "Test"}}}]}]
        rows = classify_pages(example)
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["license"]["image_rights_metadata"])
        self.assertFalse(rows[0]["license"]["approved_for_game"])
        self.assertIsNone(rows[0]["matched_facade_id"])
        self.assertIsNone(rows[0]["reprojection_error_px"])

    def test_unlicensed_files_are_not_safe_for_texturing(self):
        example = [{"title": "File:Test.jpg",
                    "imageinfo": [{"mime": "image/jpeg",
                                   "extmetadata": {"LicenseShortName": {"value": "All rights reserved"}}}]}]
        rows = classify_pages(example)
        self.assertFalse(rows[0]["license"]["image_rights_metadata"])


if __name__ == "__main__":
    unittest.main()
