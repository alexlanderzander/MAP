import csv
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from shapely.geometry import box

from build_wannsee_water import digest
from build_watershed import Frame
from plan_dem_water import GRID_BATCH, grid_batches, interior_anchors, native_outline, write_package


FRAME_DATA = {
    "terrainGrid": 60,
    "cellMeters": 12,
    "terrainBuilderOrigin": [200000, 0],
    "bbox": [0, 0, 720, 720],
    "world": "fixture_water",
}


class WaterPlanningTest(unittest.TestCase):
    def test_interior_mask_keeps_partly_exposed_offsets(self):
        frame = Frame(FRAME_DATA)
        grid = range(5, 16), range(5, 16)
        # A quarter-scale tile covers all offsets at its center only.
        excluded = interior_anchors(grid, [(10, 10, 0.25)], frame, 0.125).reshape(11, 11)
        self.assertEqual(int(excluded.sum()), 1)
        self.assertTrue(excluded[5, 5])
        self.assertFalse(excluded[5, 6])
        self.assertEqual(sum(len(columns) for columns, _ in grid_batches(grid, excluded.ravel())), 120)
        self.assertTrue(all(len(columns) <= GRID_BATCH for columns, _ in grid_batches((range(60), range(60)))))

    def test_stock_water_export_preserves_original_fixture(self):
        frame = Frame(FRAME_DATA)
        layer = box(24, 36, 636, 513).difference(box(180, 108, 280, 211)).difference(box(24, 72, 50, 133))
        surveys = [("surveyed", 1.8, box(70, 75, 258, 420)), ("zero", 0, box(480, 90, 570, 360))]
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            source = folder / "fixture.asc"
            with source.open("w", encoding="ascii") as stream:
                stream.write("ncols 60\nnrows 60\nxllcorner 200000\nyllcorner 0\ncellsize 12\nNODATA_value -9999\n")
                for row in range(frame.grid):
                    z = (frame.grid - 1 - row) * frame.step
                    elevations = ["36.2" if 335 < column * frame.step < 365 and 183 < z < 258 else "35.08"
                                  for column in range(frame.grid)]
                    stream.write(" ".join(elevations) + "\n")
            args = SimpleNamespace(out=folder, heightmap=source, min_scale=0.125, model_budget=6000)
            write_package(args, FRAME_DATA, frame, ("1", "Fixture", "lake", layer), {"estimatedStageM": 35},
                          "fixture", "fixture", surveys, "fixture", {})
            package = folder / "1"
            # Match the export produced before the interior pruning optimization.
            baseline_hashes = {
                "height-patches.csv": "c748ad35efbeb106a45689216f757b99ecc35024f1d282e992268ddcd818281d",
                "bed-provenance.csv": "db1df8ac2a318757e3c63d64ba652a68216ff59c73fc1681514458971faee6ce",
                "water-runtime-overlays.json": "27348753c9d4c54fa6a01964e1071200dfc135ca7607344b506e3d3cd7bb68c0",
                "objects-water.txt": "85e50a432fef3344378f9926b5b385d5b737c5cda2a8757e5269ab2a0a698d24",
            }
            for name, expected in baseline_hashes.items():
                self.assertEqual(digest(package / name), expected, name)
            models = json.loads((package / "water-runtime-overlays.json").read_text(encoding="utf-8"))["Objects"]
            self.assertEqual(len(models), 202)
            for model in models:
                x, y, z = model["pos"]
                self.assertEqual(y, 35)
                self.assertTrue(layer.covers(native_outline(x, z, model["scale"])))
            with (package / "height-patches.csv").open(encoding="ascii") as stream:
                for row in csv.DictReader(stream):
                    x = int(row["column"]) * frame.step
                    z = (frame.grid - 1 - int(row["row"])) * frame.step
                    self.assertTrue(layer.covers(box(x - 12, z - 12, x + 12, z + 12)))
                    self.assertLess(float(row["targetHeight"]), float(row["sourceHeight"]))


if __name__ == "__main__":
    unittest.main()
