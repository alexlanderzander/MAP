import json
import os
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import unittest

from package_catalog import BuildError, create_manifest, pack, verify_release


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


if __name__ == "__main__":
    unittest.main()
