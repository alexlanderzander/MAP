import contextlib
import io
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import build_berlin as berlin


def write(path, content=b"test fixture"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def pbo_bytes(*, prefix=berlin.PREFIX, wrp=b"OPRW fake world", private_key=False):
    files = {
        b"config.bin": b"\x00raP fixture",
        b"berlinfull.wrp": wrp,
        b"data\\layers\\s_1_1_lco.paa": b"layer texture",
        b"data\\layers\\p_1_1.rvmat": b"layer material",
    }
    if private_key:
        files[b"wrong.biprivatekey"] = b"private fixture"
    properties = b"\x00sreV" + bytes(16) + b"prefix\x00" + prefix.encode() + b"\x00\x00"
    members = b"".join(name + b"\x00" + struct.pack("<5I", 0, 0, 0, 0, len(data))
                       for name, data in files.items())
    return properties + members + bytes(21) + b"".join(files.values())


class BerlinBuildTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.drive = self.root / "Work Drive"
        self.drive.mkdir()
        self.source = self.root / "TerrainBuilder"
        self.addon = self.drive / "riffy" / "berlinfull"
        self.imports = self.drive / "riffy" / "berlinfull_import"
        self.tools = self.root / "DayZ Tools"
        self.dest = self.root / "Release" / "@BerlinFull"
        self.keys = self.root / "Local keys"
        self.private = self.keys / "riffy_berlin.biprivatekey"
        self.public = self.keys / "riffy_berlin.bikey"
        for name in berlin.IMPORT_FILES:
            write(self.source / name)
        write(self.source / "manifest.json", b'{"world": "berlinfull"}')
        for name in berlin.ADDON_FILES:
            write(self.source / "addon" / "berlinfull" / name)
        write(self.source / "addon" / "berlinfull" / "$PBOPREFIX$", berlin.PREFIX.encode())
        write(self.tools / "Bin" / "AddonBuilder" / "AddonBuilder.exe")
        for name in ("DSCreateKey", "DSSignFile", "DSCheckSignatures"):
            write(self.tools / "Bin" / "DsUtils" / f"{name}.exe")
        self.stdout = contextlib.redirect_stdout(io.StringIO())
        self.stdout.__enter__()
        self.addCleanup(self.stdout.__exit__, None, None, None)

    def terrain_builder(self):
        berlin.stage(self.source, self.drive, None)
        (self.drive / "dz").mkdir()
        write(self.addon / "berlinfull.wrp", b"8WVR fixture")
        write(self.addon / "data/layers/s_1_1_lco.paa")
        write(self.addon / "data/layers/p_1_1.rvmat")
        write(self.private, b"pre-existing private fixture")
        write(self.public, b"pre-existing public fixture")

    def simulate_native_tools(self, argv, **kwargs):
        tool = Path(argv[0]).name
        stdout = b""
        if tool == "AddonBuilder.exe":
            self.assertEqual(Path(argv[1]), self.addon)
            self.assertIn(f"-prefix={berlin.PREFIX}", argv)
            self.assertIn(f"-project={self.drive}", argv)
            self.assertNotIn("-packonly", argv)
            write(Path(argv[2]) / "berlinfull.pbo", pbo_bytes())
        elif tool == "DSCreateKey.exe":
            write(kwargs["cwd"] / f"{argv[1]}.bikey")
            write(kwargs["cwd"] / f"{argv[1]}.biprivatekey")
        elif tool == "DSSignFile.exe":
            self.assertEqual(Path(argv[1]), self.private)
            write(Path(argv[2] + ".riffy_berlin.bisign"))
        else:
            self.assertEqual(tool, "DSCheckSignatures.exe")
            self.assertTrue(kwargs["capture_output"])
            self.assertEqual((Path(argv[2]) / self.public.name).read_bytes(), self.public.read_bytes())
            stdout = b"Signature berlinfull.pbo.riffy_berlin.bisign is OK\n"
        return subprocess.CompletedProcess(argv, 0, stdout, b"")

    def test_base_stage_keeps_raw_imports_out_of_addon(self):
        berlin.stage(self.source, self.drive, None)
        self.assertEqual((self.imports / "heightmap.asc").read_bytes(), b"test fixture")
        self.assertFalse((self.addon / "heightmap.asc").exists())
        with self.assertRaisesRegex(berlin.BuildError, "existiert bereits"):
            berlin.stage(self.source, self.drive, None)

    def test_stage_optional_pilot_uses_separate_replacement_files(self):
        pilot = self.root / "Pilot"
        for name in berlin.PILOT_IMPORT_FILES:
            write(pilot / name, b"pilot fixture")
        for number in range(12):
            write(pilot / "models" / f"pilot_{number:02d}.p3d")
        write(pilot / "model.cfg", b"optional config")
        berlin.stage(self.source, self.drive, pilot)
        self.assertEqual((self.imports / "pilot/objects-trees.txt").read_bytes(), b"pilot fixture")
        self.assertEqual((self.imports / "objects-trees.txt").read_bytes(), b"test fixture")
        self.assertEqual((self.addon / "models/pilot/model.cfg").read_bytes(), b"optional config")
        self.assertEqual(len(list((self.addon / "models/pilot").glob("*.p3d"))), 12)

    def test_failed_stage_leaves_no_partial_addon(self):
        with self.assertRaises(berlin.BuildError):
            berlin.stage(self.source, self.drive, self.root / "missing pilot")
        self.assertFalse(self.addon.exists())
        self.assertFalse(self.imports.exists())

    def test_pbo_validation_rejects_bad_prefix_wrp_keys_and_truncation(self):
        pbo = self.root / "test.pbo"
        for bad_pbo in (pbo_bytes(prefix="invalid"), pbo_bytes(wrp=b"8WVR"),
                        pbo_bytes(private_key=True), pbo_bytes()[:-2]):
            with self.subTest(pbo=bad_pbo), self.assertRaises(berlin.BuildError):
                write(pbo, bad_pbo)
                berlin.check_pbo(pbo, False)
        write(pbo, pbo_bytes())
        berlin.check_pbo(pbo, False)
        with self.assertRaisesRegex(berlin.BuildError, "Pilotmodellen"):
            berlin.check_pbo(pbo, True)

    def test_pack_sign_verify_and_keep_private_key_local(self):
        self.terrain_builder()
        with patch.object(berlin.subprocess, "run", side_effect=self.simulate_native_tools) as tools:
            berlin.build(self.drive, self.tools, self.private, self.public, self.dest)
            self.assertEqual(tools.call_count, 3)
            with self.assertRaisesRegex(berlin.BuildError, "existiert bereits"):
                berlin.build(self.drive, self.tools, self.private, self.public, self.dest)
        self.assertEqual(sorted(p.name for p in (self.dest / "addons").iterdir()),
                         ["berlinfull.pbo", "berlinfull.pbo.riffy_berlin.bisign"])
        self.assertEqual(list((self.dest / "keys").iterdir()), [self.dest / "keys" / self.public.name])
        self.assertEqual(self.private.read_bytes(), b"pre-existing private fixture")

    def test_bad_signature_publishes_nothing(self):
        self.terrain_builder()

        def fail_verifier(argv, **kwargs):
            result = self.simulate_native_tools(argv, **kwargs)
            if Path(argv[0]).name == "DSCheckSignatures.exe":
                result.stdout = b"Signature berlinfull.pbo.riffy_berlin.bisign is wrong\n"
            return result

        with patch.object(berlin.subprocess, "run", side_effect=fail_verifier):
            with self.assertRaisesRegex(berlin.BuildError, "nicht als gültig"):
                berlin.build(self.drive, self.tools, self.private, self.public, self.dest)
        self.assertFalse(self.dest.exists())

    def test_existing_pbo_is_copied_and_passes_through_the_same_signing_checks(self):
        berlin.stage(self.source, self.drive, None)
        write(self.private)
        write(self.public)
        gui_output = self.root / "GUI output" / "berlinfull.pbo"
        write(gui_output, pbo_bytes())
        with patch.object(berlin.subprocess, "run", side_effect=self.simulate_native_tools) as tools:
            berlin.build(self.drive, self.tools, self.private, self.public, self.dest, gui_output)
            self.assertEqual(tools.call_count, 2)
        self.assertEqual((self.dest / "addons/berlinfull.pbo").read_bytes(), gui_output.read_bytes())
        self.assertEqual(list(gui_output.parent.iterdir()), [gui_output])

    def test_generate_new_keypair_once(self):
        with patch.object(berlin.subprocess, "run", side_effect=self.simulate_native_tools) as tools:
            berlin.keygen(self.tools, self.keys, "riffy_berlin")
            with self.assertRaisesRegex(berlin.BuildError, "existiert bereits"):
                berlin.keygen(self.tools, self.keys, "riffy_berlin")
            self.assertEqual(tools.call_count, 1)
        self.assertTrue(self.private.is_file())
        self.assertTrue(self.public.is_file())


if __name__ == "__main__":
    unittest.main()
