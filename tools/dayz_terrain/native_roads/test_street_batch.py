from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from shapely import GeometryCollection

from prepare_street_batch import checked_models, read_checkpoint, save_checkpoint
from street_index import LAYERS, block_bounds
from street_seams import compare_profiles


def trace(road):
    blank = {"expected": [], "mesh": []}
    return {kind: road if kind == "carriageway" else blank for kind, _ in LAYERS}


class StreetBatchTest(unittest.TestCase):
    def test_equal_footprints_allow_different_edge_segmentation(self):
        a = trace({"expected": [[0, 3], [8, 9]], "mesh": [[0, 3, 10, 13], [8, 9, 18, 19]]})
        b = trace({"expected": [[0, 3]], "mesh": [[0, 1, 10, 11], [1, 3, 11, 13]]})
        metric = compare_profiles(a, b)["carriageway"]
        self.assertTrue(metric["passed"])
        self.assertEqual(metric["meshSharedM"], 3)
        self.assertEqual(metric["sourceSingleSidedM"], 1)

    def test_seam_rejects_missing_width_duplicate_edges_and_height_steps(self):
        a = trace({"expected": [[0, 3]], "mesh": [[0, 3, 10, 13]]})
        b = trace({"expected": [[0, 3]], "mesh": [[0, 2, 10.1, 12.1], [1, 2, 11.1, 12.1]]})
        metric = compare_profiles(a, b)["carriageway"]
        self.assertFalse(metric["passed"])
        self.assertEqual(metric["missingSharedM"], 1)
        self.assertEqual(metric["duplicateBoundaryM"], 1)
        self.assertAlmostEqual(metric["maxHeightDifferenceM"], 0.1)

    def test_only_documented_submillimetre_slivers_can_be_missing(self):
        a = trace({"expected": [[0, 3]], "mesh": [[0, 3, 10, 10]]})
        b = trace({"expected": [[0, 3]], "mesh": [[0.0002, 3, 10, 10]], "omitted": [[0, 0.0002]]})
        metric = compare_profiles(a, b)["carriageway"]
        self.assertTrue(metric["passed"])
        self.assertEqual(metric["recordedTinyFragmentM"], 0.0002)
        b["carriageway"]["omitted"] = []
        self.assertFalse(compare_profiles(a, b)["carriageway"]["passed"])
        b["carriageway"].update(mesh=[[0.002, 3, 10, 10]], omitted=[[0, 0.002]])
        self.assertFalse(compare_profiles(a, b)["carriageway"]["passed"])

    def test_checkpoint_reuses_complete_artifact_and_detects_modified_mesh(self):
        with TemporaryDirectory() as temp:
            path = Path(temp)
            result = {"boundsUtm": list(block_bounds(0, 0)), "sourceStatus": "no_dry_surveyed_surface", "tiles": []}
            empty = {kind: (GeometryCollection(), []) for kind, _ in LAYERS}
            (path / ".street-block-partial").mkdir()
            self.assertIsNone(read_checkpoint(path, (0, 0), "fixture", set()))
            record = save_checkpoint(path, (0, 0), "fixture", result, empty, {})
            reused = read_checkpoint(path, (0, 0), "fixture", set())
            self.assertEqual(reused["checkpointSha256"], record["checkpointSha256"])
            with self.assertRaisesRegex(ValueError, "Invalid checkpoint"):
                read_checkpoint(path, (0, 0), "changed-input", set())
            (path / "r0000-c0000" / "mesh.json").write_text("{}\n")
            with self.assertRaisesRegex(ValueError, "Mesh checksum differs"):
                read_checkpoint(path, (0, 0), "fixture", set())

    def test_model_belongs_to_only_one_block(self):
        tile = {"name": "berlin_road_carriageway_0000_0010", "kind": "carriageway",
                "originUtm": [369008, 5796048, 33]}
        self.assertEqual(checked_models({"tiles": [tile]}, (0, 1)), [tile["name"]])
        with self.assertRaisesRegex(ValueError, "does not belong"):
            checked_models({"tiles": [tile]}, (0, 0))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            checked_models({"tiles": [tile, tile]}, (0, 1))


if __name__ == "__main__":
    unittest.main()
