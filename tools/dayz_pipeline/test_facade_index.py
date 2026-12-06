"""Non-hallucination and edge-identity tests for the facade evidence stage."""
import json
import unittest
from pathlib import Path

import facade_index
from source import DEFAULT_SOURCE, load_building


class FacadeEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.house = load_building()
        parent = DEFAULT_SOURCE.parent
        self.neighbors = json.loads((parent / (self.house["id"] + "-neighbors.json")).read_text(encoding="utf-8"))
        self.review = json.loads((parent / (self.house["id"] + "-facade-review.json")).read_text(encoding="utf-8"))

    def test_pilot_exterior_surfaces_and_party_walls(self):
        result = facade_index.generate(self.house, self.neighbors, self.review)
        self.assertEqual(len(result["facades"]), 4)
        self.assertEqual(result["quality_gate"]["exposed_facades"], 2)
        self.assertEqual(result["quality_gate"]["party_walls"], 2)
        self.assertFalse(result["quality_gate"]["ready_for_photo_faithful_export"])
        self.assertTrue(all(x["verified_photo_count"] == 0 for x in result["facades"]))
        self.assertEqual({x["render_policy"] for x in result["facades"]},
                         {"no_exterior_detail", "procedural_preview_only"})

    def test_rejects_mismatched_review(self):
        review = dict(self.review, building_id="WRONG_BUILDING")
        with self.assertRaisesRegex(ValueError, "different building"):
            facade_index.generate(self.house, self.neighbors, review)

    def test_rejects_source_checksum_mismatch(self):
        context = dict(self.neighbors, source_sha256="wrong")
        with self.assertRaisesRegex(ValueError, "different LoD2 archive"):
            facade_index.generate(self.house, context, self.review)

    def test_rejects_duplicate_facade_edges(self):
        duplicate = list(self.neighbors["facade_edge_survey"])
        duplicate[-1] = dict(duplicate[0])
        context = dict(self.neighbors, facade_edge_survey=duplicate)
        with self.assertRaisesRegex(ValueError, "unique survey record"):
            facade_index.generate(self.house, context)

    def test_rejects_unassigned_photo_candidate(self):
        review = dict(self.review, registered_facade_images=[{"source_url": "https://example.test/a.jpg"}])
        with self.assertRaisesRegex(ValueError, "must identify"):
            facade_index.generate(self.house, self.neighbors, review)

    def test_photo_metadata_is_never_automatically_verified(self):
        record = {"edge_index": 0, "source_url": "https://example.test/a.jpg",
                  "license": "CC-BY-4.0", "sha256": "a" * 64, "approved": True}
        review = dict(self.review, registered_facade_images=[record])
        result = facade_index.generate(self.house, self.neighbors, review)
        candidate = result["facades"][0]["photo_candidates"][0]
        self.assertEqual(candidate["status"], "needs_spatial_match_and_review")
        self.assertEqual(result["quality_gate"]["photo_verified_facades"], 0)

    def test_missing_rights_prevents_image_use(self):
        record = {"edge_index": 0, "source_url": "https://example.test/a.jpg", "sha256": "a" * 64}
        review = dict(self.review, registered_facade_images=[record])
        result = facade_index.generate(self.house, self.neighbors, review)
        self.assertEqual(result["facades"][0]["photo_candidates"][0]["status"],
                         "blocked_missing_rights_or_checksum")


if __name__ == "__main__":
    unittest.main()
