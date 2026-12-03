import hashlib
import json
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
import unittest

from assemble_staged_city_world import verify_compiler
from package_catalog import BuildError


SCRIPT = Path(__file__).with_name("stage_city_world.sh")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def json_file(path, data):
    return write(path, json.dumps(data).encode())


class CompilerCompletion(unittest.TestCase):
    def test_proton_failure_requires_an_explicit_native_marker(self):
        with TemporaryDirectory() as work:
            build = Path(work)
            wrp = write(build / "output" / "berlinfull.wrp", b"OPRW")
            write(build / "output.sha256", f"{sha(wrp)}  {wrp}\n".encode())
            write(build / "binarize-direct.log", b"Proton exit: 247\nWindows compiler exit: 0\n")
            write(build / "binarize-direct.exit", b"247\n")
            marker = build / "binarize-native.test"
            with self.assertRaisesRegex(BuildError, "compiler did not succeed"):
                verify_compiler(build, wrp)
            with self.assertRaisesRegex(BuildError, "completion marker"):
                verify_compiler(build, wrp, confirm_native_exit=True)
            write(marker, b"1\r\n")
            with self.assertRaisesRegex(BuildError, "completion marker"):
                verify_compiler(build, wrp, confirm_native_exit=True)
            write(marker, b"0\r\n")
            self.assertEqual(verify_compiler(build, wrp, confirm_native_exit=True), sha(wrp))


class CityWorldStage(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.base = self.root / "base"
        registries = [
            write(self.base / f"compat/pfx/{name}.reg", b"registry")
            for name in ("system", "user", "userdef")
        ]
        compiler = write(self.base / "Binarize/binarize.exe", b"compiler")
        stock = write(self.base / "project/DZ/stock", b"original stock")
        (self.base / "compat/pfx/dosdevices").mkdir()
        (self.base / "project/riffy/berlinfull").mkdir(parents=True)
        write(self.base / "inputs.sha256", "".join(
            f"{sha(path)}  {path}\n" for path in [*registries, compiler, stock]
        ).encode())
        self.importer = write(
            self.root / "importer", b'#!/bin/sh\ntest "$1" = world-models && cp -- "$2" "$3"\n',
        )
        self.importer.chmod(0o700)
        self.world = self.root / "world"
        self.stage = self.root / "stage"

    def shard(self, name, eastings, legacy=False, bad_prefix=False):
        root = self.root / name
        tiles, archive_hashes, models = [], {}, []
        for easting in eastings:
            tile = f"lod2_{easting}_5818"
            stem = f"berlin_haus_{easting}"
            model = f"{stem}.p3d"
            archive = f"berlin_city_{tile}.pbo"
            prefix = f"riffy/berlinfull/models/city/{tile}"
            files = {"config.bin": b"\x00raPconfig", model: b"ODOLmodel"}
            archive_prefix = prefix + "/wrong" if bad_prefix else prefix
            with_header = b"\0sreV" + bytes(16) + b"prefix\0" + archive_prefix.encode() + b"\0\0"
            table = b"".join(
                member.encode() + b"\0" + struct.pack("<5I", 0, 0, 0, 0, len(payload))
                for member, payload in files.items()
            )
            pbo = write(root / "verified" / archive, with_header + table + bytes(21) + b"".join(files.values()))
            write(root / "verified" / f"{archive}.fixture.bisign", b"synthetic-stage-signature")
            archive_hashes[archive] = sha(pbo)
            compiled = root / "shard/compiled/city" / tile
            model_path = f"{prefix}/{model}"
            models.append(model_path)
            tiles.append({
                "tile": tile,
                "package": {"archive": archive, "prefix": prefix, "source": f"city/{tile}"},
                "configSha256": sha(write(compiled / "config.bin", files["config.bin"])),
                "models": [{
                    "path": model_path, "className": f"Land_{stem}", "cityGmlId": f"house-{easting}",
                    "odolSha256": sha(write(compiled / model, files[model])),
                }],
            })
        index = json_file(root / "shard/city-model-index.json", {"format": "berlin-city-model-index-1", "tiles": tiles})
        index_hash = sha(index)
        proof = {"cityModelIndexSha256": index_hash, "signatureVerifiedWithFixtureKey": True}
        if legacy:
            proof["archiveSha256"] = next(iter(archive_hashes.values()))
        else:
            proof["archivesSha256"] = archive_hashes
        json_file(root / "proof.json", proof)
        write(root / "fixture.bikey", b"synthetic-stage-public-key")
        return root, index_hash, models

    def stage_shards(self, *shards, append_models=()):
        roots, indexes, model_lists = zip(*shards, strict=True)
        models = [model for group in model_lists for model in group] + list(append_models)
        wrp = write(self.world / "berlinfull.wrp", ("\n".join(models) + "\n").encode())
        proof = {"editableWrpSha256": sha(wrp)}
        if len(roots) == 1:
            proof["modelIndexSha256"] = indexes[0]
        else:
            proof["modelIndexSha256s"] = list(indexes)
        json_file(self.world / "verified-world.json", proof)
        return subprocess.run(
            ["bash", SCRIPT, self.base, self.world, roots[0], self.importer, self.stage, *roots[1:]],
            check=False, capture_output=True, text=True,
        )

    def assert_ready(self, result, archives):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.stage / "status.txt").exists())
        self.assertEqual(list((self.stage / "output").iterdir()), [])
        self.assertEqual(len(list((self.stage / "dependency-artifacts").rglob("*.pbo"))), archives)
        subprocess.run(["sha256sum", "--check", "--strict", "--quiet", self.stage / "inputs.sha256"], check=True)

    def test_single_legacy_receipt_preserves_flat_artifacts(self):
        self.assert_ready(self.stage_shards(self.shard("one", [389], legacy=True)), 1)
        self.assertTrue((self.stage / "dependency-artifacts/city-model-index.json").exists())

    def test_one_aggregate_receipt(self):
        self.assert_ready(self.stage_shards(self.shard("aggregate", [389, 390])), 2)

    def test_separate_indexes_have_separate_copies(self):
        first, second = self.shard("one", [389], legacy=True), self.shard("two", [390], legacy=True)
        self.assert_ready(self.stage_shards(first, second), 2)
        for _, sha, _ in (first, second):
            self.assertTrue((self.stage / "dependency-artifacts/by-index" / sha / "proof.json").exists())

    def test_repeated_index_fails_before_creating_build(self):
        shard = self.shard("one", [389])
        result = self.stage_shards(shard, shard)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Invalid model index checksum list", result.stderr)
        self.assertFalse(self.stage.exists())

    def test_mismatched_public_keys_fail_before_creating_build(self):
        first, second = self.shard("one", [389]), self.shard("two", [390])
        (second[0] / "fixture.bikey").write_bytes(b"different-synthetic-stage-key")
        result = self.stage_shards(first, second)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Different public signing key", result.stderr)
        self.assertFalse(self.stage.exists())

    def test_changed_native_mesh_invalidates_stage(self):
        first, second = self.shard("one", [389]), self.shard("two", [390])
        native_file, = (second[0] / "shard/compiled/city/lod2_390_5818").glob("*.p3d")
        native_file.write_bytes(b"ODOLchanged")
        result = self.stage_shards(first, second)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Changed verified file", result.stderr)
        self.assertFalse((self.stage / "status.txt").exists())

    def test_otherwise_verified_archive_with_wrong_prefix_fails(self):
        result = self.stage_shards(self.shard("one", [389, 390], bad_prefix=True))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("PBO prefix or members differ", result.stderr)
        self.assertFalse((self.stage / "status.txt").exists())


if __name__ == "__main__":
    unittest.main()
