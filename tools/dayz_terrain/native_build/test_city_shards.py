import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from city_shards import CITY, ODOL, digest, stage_batch
from package_catalog import BuildError, read_json, write_json


class CityShardsTest(unittest.TestCase):
    def setUp(self):
        area = TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        self.batch = self.root / "batch.json"
        self.stage = self.root / "stage"
        self.tool = Path(os.environ.get("BERLIN_TEST_DAYZMAKE", "/nonexistent-dayzmake"))

    def town(self, tile, name):
        build = self.root / tile
        prefix = f"{CITY}/{tile}"
        asset = f"{name}.p3d"
        export = build / "export/manifest.json"
        exported = export.parent / "models" / asset
        editable = build / "project" / prefix / asset
        compiled = build / "output" / asset
        tool = build / "Binarize/binarize.exe"
        for path, data in (
            (exported, b"MLOD fixture"),
            (editable, b"MLOD fixture"),
            (compiled, ODOL + b"fixture"),
            (tool, b"compiler fixture"),
            (build / "binarize-direct.exit", b"0\n"),
        ):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        write_json(export, {
            "format": "berlin-city-direct-mlod-1", "world": "berlinfull", "sourceGeometrySha256": "a" * 64,
            "crs": "EPSG:25833", "verticalCrs": "DHHN2016", "attribution": "fixture",
            "license": "fixture", "buildings": [{
                "name": name, "tile": tile.upper(), "className": "Land_" + name, "cityGmlId": name,
                "file": f"models/{asset}", "nativeModelPath": f"{prefix}/{asset}", "sha256": digest(exported),
            }],
        })
        (build / "inputs.sha256").write_text(f"{digest(editable)}  {editable}\n{digest(tool)}  {tool}\n")
        (build / "output.sha256").write_text(f"{digest(compiled)}  {compiled}\n")
        return {"tile": tile, "build": str(build), "exports": [str(export)]}

    def test_tampered_output_never_becomes_a_receipt(self):
        row = self.town("lod2_389_5818", "berlin_fixture")
        write_json(self.batch, {"tiles": [row]})
        compiled = Path(row["build"]) / "output/berlin_fixture.p3d"
        compiled.write_bytes(ODOL + b"changed")
        with self.assertRaisesRegex(BuildError, "Changed, linked, or repeated build file"):
            stage_batch(self.batch, self.stage, self.tool, 1)
        self.assertFalse(self.stage.exists())

    def test_unpinned_animation_config_never_uses_static_config(self):
        tile = "lod2_389_5818"
        row = self.town(tile, "berlin_fixture")
        write_json(self.batch, {"tiles": [row]})
        model = Path(row["build"]) / "project" / CITY / tile / "model.cfg"
        model.write_text("class CfgModels {};")
        with self.assertRaisesRegex(BuildError, "differs from the static export"):
            stage_batch(self.batch, self.stage, self.tool, 1)
        self.assertFalse(self.stage.exists())

    @unittest.skipUnless(os.environ.get("BERLIN_TEST_DAYZMAKE"), "needs the local dayzmake tool")
    def test_package_plan_and_indexes_are_deterministic(self):
        first = self.town("lod2_389_5818", "berlin_one")
        second = self.town("lod2_390_5818", "berlin_two")
        write_json(self.batch, {"tiles": [second, first]})
        with self.assertRaisesRegex(BuildError, "Expected 1 to 1 tiles"):
            stage_batch(self.batch, self.stage, self.tool, 1)
        self.assertEqual(stage_batch(self.batch, self.stage, self.tool, 2), 2)
        receipt = self.stage / "city-model-index.json"
        tiles = read_json(receipt)["tiles"]
        self.assertEqual([row["tile"] for row in tiles], [first["tile"], second["tile"]])
        self.assertEqual([
            row["package"] for row in tiles
        ], read_json(self.stage / "city-packages.json")["packages"])
        self.batch.unlink()
        write_json(self.batch, {"tiles": [first, second]})
        repeated = self.root / "stage-reordered"
        stage_batch(self.batch, repeated, self.tool, 2)
        self.assertEqual(receipt.read_bytes(), (repeated / receipt.name).read_bytes())


if __name__ == "__main__":
    unittest.main()
