import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from city_shards import CITY, ODOL, city_repair_receipt, digest, stage_batch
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

    def shared_town(self):
        build = self.root / "shared"
        tool = build / "Binarize/binarize.exe"
        tool.parent.mkdir(parents=True)
        tool.write_bytes(b"compiler fixture")
        inputs = [tool]
        outputs, tiles = [], []
        for tile, name in (("lod2_389_5818", "berlin_first"), ("lod2_390_5818", "berlin_second")):
            row = self.town(tile, name)
            individual = Path(row.pop("build"))
            asset = f"{name}.p3d"
            source = build / "project" / CITY / tile / asset
            native = build / "output" / tile / asset
            source.parent.mkdir(parents=True)
            native.parent.mkdir(parents=True)
            source.write_bytes((individual / "project" / CITY / tile / asset).read_bytes())
            native.write_bytes((individual / "output" / asset).read_bytes())
            inputs.append(source)
            outputs.append(native)
            tiles.append(row)
        for label, paths in (("inputs", inputs), ("output", outputs)):
            (build / f"{label}.sha256").write_text("".join(f"{digest(path)}  {path}\n" for path in paths))
        (build / "binarize-direct.exit").write_bytes(b"0\n")
        (build / "binarize-direct.log").write_text("Proton exit: 0\nWindows compiler exit: 0\n")
        write_json(self.batch, {"build": str(build), "tiles": tiles})
        return build

    @unittest.skipUnless(os.environ.get("BERLIN_TEST_DAYZMAKE"), "needs the local dayzmake tool")
    def test_multi_tile_shared_build_preserves_canonical_paths(self):
        build = self.shared_town()
        self.assertEqual(stage_batch(self.batch, self.stage, self.tool, 2), 2)
        tiles = read_json(self.stage / "city-model-index.json")["tiles"]
        self.assertEqual({row["outputsManifestSha256"] for row in tiles}, {digest(build / "output.sha256")})
        self.assertEqual([row["models"][0]["path"] for row in tiles], [
            f"{CITY}/lod2_389_5818/berlin_first.p3d", f"{CITY}/lod2_390_5818/berlin_second.p3d",
        ])

    def test_shared_build_rejects_nonzero_windows_status_and_extra_model(self):
        build = self.shared_town()
        log = build / "binarize-direct.log"
        good = log.read_text()
        log.write_text(good.replace("compiler exit: 0", "compiler exit: 247"))
        with self.assertRaisesRegex(BuildError, "missing successful compiler"):
            stage_batch(self.batch, self.stage, self.tool, 2)
        log.write_text(good)
        extra = build / "output/lod2_389_5818/berlin_unlisted.p3d"
        extra.write_bytes(ODOL + b"unlisted")
        with self.assertRaisesRegex(BuildError, "output differs from the exported model set"):
            stage_batch(self.batch, self.stage, self.tool, 2)
        self.assertFalse(self.stage.exists())

    @unittest.skipUnless(os.environ.get("BERLIN_TEST_DAYZMAKE"), "needs the local dayzmake tool")
    def test_proton_exit_recovery_requires_native_completion_and_exact_outputs(self):
        build = self.shared_town()
        log = build / "binarize-direct.log"
        (build / "binarize-direct.exit").write_bytes(b"247\n")
        log.write_text("Proton exit: 247\nWindows compiler exit: 0\n")
        with self.assertRaisesRegex(BuildError, "Native compiler failed"):
            stage_batch(self.batch, self.stage, self.tool, 2)
        with self.assertRaisesRegex(BuildError, "completion marker"):
            stage_batch(self.batch, self.stage, self.tool, 2, recover_proton_exit=True)
        marker = build / "binarize-native.test"
        marker.write_bytes(b"0\r\n")
        asset = build / "output/lod2_389_5818/berlin_first.p3d"
        original = asset.read_bytes()
        asset.write_bytes(original + b"damaged")
        with self.assertRaisesRegex(BuildError, "Changed, linked, or repeated build file"):
            stage_batch(self.batch, self.stage, self.tool, 2, recover_proton_exit=True)
        asset.write_bytes(original)
        self.assertEqual(stage_batch(self.batch, self.stage, self.tool, 2, recover_proton_exit=True), 2)
        tiles = read_json(self.stage / "city-model-index.json")["tiles"]
        for tile in tiles:
            proof = tile["nativeCompletion"]
            self.assertEqual((proof["protonExit"], proof["windowsCompilerExit"]), (247, 0))
            self.assertEqual(proof["nativeCompletionMarkerSha256"], digest(marker))

    def test_partial_city_repair_uses_the_two_real_receipt_sets(self):
        tile = "lod2_389_5818"
        unchanged = "berlin_untouched.p3d"
        repaired = "berlin_repaired.p3d"
        previous, full, repair = (self.root / name for name in ("previous", "full", "repair"))
        for root, pictures in (
            (previous, {unchanged: b"same", repaired: b"old"}),
            (full, {unchanged: b"same", repaired: b"new"}),
            (repair, {repaired: b"new"}),
        ):
            source = root / "project" / CITY / tile
            native = root / "output" / tile
            compiler = root / "Binarize/binarize.exe"
            for directory in (source, native, compiler.parent):
                directory.mkdir(parents=True)
            compiler.write_bytes(b"compiler fixture")
            for name, contents in pictures.items():
                (source / name).write_bytes(b"MLOD" + contents)
                (native / name).write_bytes(ODOL + contents)
            for label, files in (("inputs", [compiler, *source.iterdir()]), ("output", native.iterdir())):
                (root / f"{label}.sha256").write_text("".join(f"{digest(path)}  {path}\n" for path in files))
            (root / "binarize-direct.exit").write_bytes(b"0\n")
            (root / "binarize-direct.log").write_text("Proton exit: 0\nWindows compiler exit: 0\n")

        native_files, receipt, lineage = city_repair_receipt(full, previous, repair, tile)
        self.assertEqual(native_files[unchanged], previous / "output" / tile / unchanged)
        self.assertEqual(native_files[repaired], repair / "output" / tile / repaired)
        self.assertEqual(receipt.outputs, {path: digest(path) for path in native_files.values()})
        self.assertEqual(lineage["recompiledModels"], [repaired])
        self.assertEqual(lineage["reusedModels"], 1)

        changed_input = repair / "project" / CITY / tile / repaired
        changed_input.write_bytes(b"MLOD different repair")
        repair_tool = repair / "Binarize/binarize.exe"
        (repair / "inputs.sha256").write_text("".join(f"{digest(path)}  {path}\n" for path in (repair_tool, changed_input)))
        with self.assertRaisesRegex(BuildError, "differ from the actual source changes"):
            city_repair_receipt(full, previous, repair, tile)


if __name__ == "__main__":
    unittest.main()
