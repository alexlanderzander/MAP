import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from shapely.geometry import box, mapping
from street_index import BLOCK, FRAME, LAYERS, StreetIndex, block_bounds, build
from prepare_detailnetz import CRS_URN, sha256


class StreetIndexTest(unittest.TestCase):
    def make_source(self, root, duplicate=False):
        source = {}
        polygon = box(368_959.75, 5_796_030.15, 368_960.25, 5_796_030.17)
        near = box(368_960.30, 5_796_030.150, 368_960.35, 5_796_030.160)
        for _, name in LAYERS:
            path = root / f"{name}.json"
            features = [
                {"id": "crossing", "geometry": mapping(polygon)},
                {"id": "crossing" if duplicate else "outside", "geometry": mapping(near)},
            ]
            path.write_text(json.dumps({
                "type": "FeatureCollection", "crs": {"properties": {"name": CRS_URN}},
                "numberMatched": 2, "numberReturned": 2, "features": features,
            }))
            source[name] = {"expected_features": 2, "license": "fixture", "artifacts": [
                {"path": path.name, "sha256": sha256(path), "size": path.stat().st_size, "feature_count": 2}
            ]}
        receipt = root / "manifest.json"
        receipt.write_text(json.dumps({"version": 1, "crs": "EPSG:25833", "height_datum": "DHHN2016",
                                       "bounds": FRAME, "sources": source}))
        return receipt, polygon

    def test_exact_precision_and_crossing(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            receipt, polygon = self.make_source(root)
            index_file = root / "street.sqlite"
            self.assertEqual(build([receipt], index_file)["featureCount"], 6)
            with StreetIndex(index_file) as index:
                for _, name in LAYERS:
                    west = list(index.features(name, (368_959.90, 5_796_030.1, 368_960.0, 5_796_031)))
                    east = list(index.features(name, (368_960.0, 5_796_030.1, 368_960.29, 5_796_031)))
                    self.assertEqual(west, [("crossing", polygon)])
                    self.assertEqual(east, west)
                    self.assertEqual(list(index.features(name, (368_959.90, 5_796_030.17,
                                                                 368_960.29, 5_796_030.18))), west)
                    self.assertEqual(list(index.features(name, (368_959.90, 5_796_030.171,
                                                                 368_960.29, 5_796_030.18))), [])
                plan = index.build_plan()
                self.assertEqual([(b["row"], b["column"]) for b in plan["blocks"]], [(0, 0), (0, 1)])
                self.assertEqual(plan["emptyBlockCount"], 2702)
                self.assertEqual(block_bounds(0, 0)[2], block_bounds(0, 1)[0])
                self.assertEqual(block_bounds(51, 51), (FRAME[0] + 51 * BLOCK, FRAME[1] + 51 * BLOCK,
                                                         FRAME[2], FRAME[3]))

    def test_duplicate_source_id_never_publishes_index(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            receipt, _ = self.make_source(root, duplicate=True)
            output = root / "street.sqlite"
            with self.assertRaisesRegex(ValueError, "duplicate source ID crossing"):
                build([receipt], output)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
