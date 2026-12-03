import csv
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import unittest

from package_catalog import (
    BuildError, CITY, CITY_MODEL_INDEX_FORMAT, MANIFEST, ROOT, TERRAIN,
    create_manifest, file_sha256, members_file, pack, verify_release,
)
from package_wannsee_water_world import extend_terrain_model_members


class PackageCatalogTest(unittest.TestCase):
    def setUp(self):
        scope = TemporaryDirectory()
        self.addCleanup(scope.cleanup)
        self.root = Path(scope.name)
        self.inputs = self.root / "compiled"
        self.catalog = self.root / "catalog"
        self.plan = self.root / "plan.json"
        self.plan.write_text(json.dumps({"packages": [
            {"archive": "berlinfull.pbo", "prefix": "riffy/berlinfull", "source": "terrain"},
            {"archive": "berlin_bridge.pbo", "prefix": "riffy/berlinfull/models/bridge", "source": "bridges"},
        ]}), encoding="utf-8")
        self.models = self.root / "models.txt"
        self.models.write_text("riffy/berlinfull/models/bridge/survey.p3d\n", encoding="utf-8")
        self.model = self.inputs / "bridges/survey.p3d"
        for name, content in (
            ("terrain/berlinfull.wrp", b"OPRW test only"),
            ("terrain/config.bin", b"\x00raP test only"),
            ("terrain/data/layers/sample.paa", b"\x01\xff test only"),
            ("terrain/data/layers/sample.rvmat", b"class test {};"),
            ("bridges/config.bin", b"\x00raP test only"),
            ("bridges/survey.p3d", b"ODOL test only"),
        ):
            target = self.inputs / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)

    def test_requires_model_referenced_by_world(self):
        self.model.unlink()
        with self.assertRaisesRegex(BuildError, "Required model missing"):
            create_manifest(self.plan, self.inputs, self.catalog, self.models)
        self.assertFalse(self.catalog.exists())

    def test_extend_terrain_member_table_preserves_old_rows(self):
        create_manifest(self.plan, self.inputs, self.catalog, self.models)
        manifest_path = self.catalog / MANIFEST
        manifest = json.loads(manifest_path.read_bytes())
        table = members_file(self.catalog, TERRAIN)
        original = table.read_text().splitlines()
        model = self.root / "pond.p3d"
        model.write_bytes(b"ODOL fixture only")
        name = "models/water/survey/pond.p3d"
        extend_terrain_model_members(self.catalog, manifest, {f"{ROOT}/{name}": model})
        with table.open() as stream:
            rows = list(csv.reader(stream, delimiter="\t"))
        self.assertIn([name, file_sha256(model), str(model.stat().st_size)], rows)
        self.assertEqual(["\t".join(row) for row in rows if row[0] != name], original)
        self.assertEqual(next(row["files_sha256"] for row in manifest["packages"] if row["archive"] == TERRAIN),
                         file_sha256(table))
        with self.assertRaisesRegex(BuildError, "unique"):
            extend_terrain_model_members(self.catalog, manifest, {f"{ROOT}/{name}": model})

    def test_rejects_case_insensitive_shadow_across_namespaces(self):
        shadow = self.inputs / "terrain/models/Bridge/Survey.P3D"
        shadow.parent.mkdir(parents=True)
        shadow.write_bytes(self.model.read_bytes())
        with self.assertRaisesRegex(sqlite3.IntegrityError, "files.virtual"):
            create_manifest(self.plan, self.inputs, self.catalog, self.models)

    def test_requires_native_model_and_declaration(self):
        self.model.write_bytes(b"MLOD source data")
        with self.assertRaisesRegex(BuildError, "ODOL"):
            create_manifest(self.plan, self.inputs, self.catalog, self.models)
        self.model.write_bytes(b"ODOL test only")
        self.models.write_text("", encoding="utf-8")
        with self.assertRaisesRegex(BuildError, "model missing from the world"):
            create_manifest(self.plan, self.inputs, self.catalog, self.models)

    def test_requires_city_receipt_and_rejects_replaced_compiled_file(self):
        tile = "lod2_389_5818"
        prefix = f"{CITY}/{tile}"
        package = {"archive": f"berlin_city_{tile}.pbo", "prefix": prefix, "source": f"city/{tile}"}
        plan = json.loads(self.plan.read_text())
        plan["packages"].append(package)
        self.plan.write_text(json.dumps(plan))
        with self.models.open("a") as models:
            models.write(f"{prefix}/berlin_fixture.p3d\n")
        source = self.inputs / package["source"]
        source.mkdir(parents=True)
        model = source / "berlin_fixture.p3d"
        config = source / "config.bin"
        model.write_bytes(b"ODOL fixture only")
        config.write_bytes(b"\0raP fixture only")
        receipt = self.root / "receipt.json"
        receipt.write_text(json.dumps({"format": CITY_MODEL_INDEX_FORMAT, "tiles": [{
            "tile": tile, "package": package, "configSha256": file_sha256(config),
            "models": [{"path": f"{prefix}/{model.name}", "odolSha256": file_sha256(model),
                        "className": "Land_berlin_fixture"}],
        }]}))
        with self.assertRaisesRegex(BuildError, "No native compiler receipt"):
            create_manifest(self.plan, self.inputs, self.catalog, self.models)
        create_manifest(self.plan, self.inputs, self.catalog, self.models, [receipt])
        config.write_bytes(b"\0raP replacement")
        with self.assertRaisesRegex(BuildError, "differs from its verified compiler output"):
            create_manifest(self.plan, self.inputs, self.root / "after-replace", self.models, [receipt])

    @unittest.skipUnless(os.environ.get("BERLIN_TEST_DAYZMAKE"), "needs the local dayzmake tool")
    def test_signing_exact_membership_and_content(self):
        tool = Path(os.environ["BERLIN_TEST_DAYZMAKE"])
        private = self.root / "fixture.biprivatekey"
        public = self.root / "fixture.bikey"
        mod = self.root / "mod.cpp"
        mod.write_text('name = "Berlin Test";\n', encoding="utf-8")
        subprocess.run((tool, "keygen", self.root / "fixture"), check=True)
        private.chmod(0o600)
        create_manifest(self.plan, self.inputs, self.catalog, self.models)
        release = self.root / "@BerlinFull"
        verified = pack(self.catalog, self.inputs, private, public, mod, release, tool)
        self.assertEqual(verified, verify_release(self.catalog, release, tool))
        self.assertEqual(verified["native_model_count"], 1)
        pbo = release / "addons/berlin_bridge.pbo"
        signature = release / "addons/berlin_bridge.pbo.fixture.bisign"
        reused = self.root / "reused" / "@BerlinFull"
        proof = pack(self.catalog, self.inputs, private, public, mod, reused, tool, reuse={pbo.name: pbo})
        self.assertEqual(proof["archives_sha256"][pbo.name], file_sha256(pbo))
        self.assertEqual((reused / "addons" / signature.name).read_bytes(), signature.read_bytes())

        def repackage(prefix):
            subprocess.run((tool, "pack", "-f", "-e", f"prefix={prefix}", self.model.parent, pbo), check=True)
            subprocess.run((tool, "sign", "-f", private, pbo, signature), check=True)

        repackage("riffy\\berlinfull\\models\\wrong")
        with self.assertRaisesRegex(BuildError, "Unexpected native namespace"):
            verify_release(self.catalog, release, tool)
        extra = self.model.parent / "extra.p3d"
        extra.write_bytes(self.model.read_bytes())
        correct = "riffy\\berlinfull\\models\\bridge"
        repackage(correct)
        with self.assertRaisesRegex(BuildError, "Unexpected or duplicate archive member"):
            verify_release(self.catalog, release, tool)
        extra.unlink()
        self.model.unlink()
        repackage(correct)
        with self.assertRaisesRegex(BuildError, "Missing archive member"):
            verify_release(self.catalog, release, tool)
        self.model.write_bytes(b"ODOL test fail")
        repackage(correct)
        with self.assertRaisesRegex(BuildError, "checksum differs"):
            verify_release(self.catalog, release, tool)
        self.model.write_bytes(b"ODOL test only")
        repackage(correct)
        signature.write_bytes(signature.read_bytes()[:30])
        with self.assertRaisesRegex(BuildError, "tool failed .*verify"):
            verify_release(self.catalog, release, tool)
        rejected = self.root / "rejected" / "@BerlinFull"
        with self.assertRaisesRegex(BuildError, "tool failed .*verify"):
            pack(self.catalog, self.inputs, private, public, mod, rejected, tool, reuse={pbo.name: pbo})
        self.assertFalse(rejected.exists())


if __name__ == "__main__":
    unittest.main()
