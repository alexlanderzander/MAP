import contextlib
import hashlib
import io
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

import build_berlin as berlin


def write(path, content=b"test fixture"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def png_header(grid, *, depth=8, color=2):
    ihdr = b"IHDR" + struct.pack(">IIBBBBB", grid, grid, depth, color, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n\x00\x00\x00\r" + ihdr + struct.pack(">I", zlib.crc32(ihdr))


def pbo_bytes(*, prefix=berlin.PREFIX, wrp=b"OPRW fake world", private_key=False, extra=None):
    files = {
        b"config.bin": b"\x00raP fixture",
        b"berlinfull.wrp": wrp,
        b"data\\layers\\s_1_1_lco.paa": b"layer texture",
        b"data\\layers\\p_1_1.rvmat": b"layer material",
    }
    if private_key:
        files[b"wrong.biprivatekey"] = b"private fixture"
    files.update(extra or {})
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
        self.terrain_manifest = {**berlin.BERLIN_FRAME, "textureGrid": 8192, "terrainGrid": 4096, "cellMeters": 12}
        write(self.source / "manifest.json", json.dumps(self.terrain_manifest).encode())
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

    def expanded_pilot(self):
        pilot = self.root / "Expanded Pilot"
        models = [f"berlin_model_{index:02}.p3d" for index in range(15)]
        texture = "berlin_roof_clay_co.paa"
        for name in berlin.PILOT_IMPORT_FILES:
            write(pilot / name)
        for name in models:
            write(pilot / "models" / name, b"MLOD fixture")
        write(pilot / "models" / texture, b"\x01\xffDXT1 fixture")
        templates = ["template,work_drive_model"]
        templates.extend(f"{name[:-4]},P:\\riffy\\berlinfull\\models\\pilot\\{name}" for name in models)
        write(pilot / "template-names.csv", "\n".join(templates).encode())
        metadata = {"pilotModels": models, "pilotTextures": [texture]}
        write(pilot / "manifest.json", json.dumps(metadata).encode())
        return pilot, models, texture

    def test_base_stage_keeps_raw_imports_out_of_addon(self):
        berlin.stage(self.source, self.drive, None)
        self.assertEqual((self.imports / "heightmap.asc").read_bytes(), b"test fixture")
        self.assertFalse((self.addon / "heightmap.asc").exists())
        self.assertEqual((self.imports / "manifest.json").read_bytes(), (self.source / "manifest.json").read_bytes())
        with self.assertRaisesRegex(berlin.BuildError, "existiert bereits"):
            berlin.stage(self.source, self.drive, None)

    def test_optional_location_labels_replace_only_the_staged_include(self):
        labels = self.root / "Wayfinding"
        contents = b'class district00 { name = "Mitte"; position[] = {20000, 25000}; type = "City"; };'
        write(labels / "cfgNames.hpp", contents)
        metadata = {**berlin.BERLIN_FRAME, "cfgNamesSha256": hashlib.sha256(contents).hexdigest()}
        write(labels / "labels.json", json.dumps({**metadata, "world": "wrong"}).encode())
        with self.assertRaisesRegex(berlin.BuildError, "Berlin-Kartenrahmen"):
            berlin.stage(self.source, self.drive, None, labels=labels)
        self.assertFalse(self.addon.exists())
        self.assertFalse(self.imports.exists())
        write(labels / "labels.json", json.dumps(metadata).encode())
        berlin.stage(self.source, self.drive, None, labels=labels)
        self.assertEqual((self.addon / "cfgNames.hpp").read_bytes(), contents)
        self.assertEqual((self.source / "addon/berlinfull/cfgNames.hpp").read_bytes(), b"test fixture")
        self.assertEqual(json.loads((self.imports / "wayfinding/labels.json").read_text()), metadata)

    def bridge_package(self, directory, name, textures):
        bridge = self.root / directory
        model = f"{name}.p3d"
        assets = {model: b"MLOD bridge fixture", **textures}
        for filename, payload in assets.items():
            write(bridge / "models" / filename, payload)
        metadata = {**berlin.BERLIN_FRAME, "name": name, "model": f"models/{model}",
                    "originUtm": [391014, 5820300, 36.43], "textures": list(textures),
                    "fileSha256": {file: hashlib.sha256(data).hexdigest() for file, data in assets.items()}}
        write(bridge / "manifest.json", json.dumps(metadata).encode())
        write(bridge / "template-names.csv",
              f"template,work_drive_model\n{name},P:\\riffy\\berlinfull\\models\\bridge\\{model}\n".encode())
        placement = f'"{name}";223014;24300;0;0;0;1;36.430\n'.encode()
        write(bridge / "terrain-builder-bridge.txt", placement)
        return bridge, assets, placement

    def test_bridge_stage_and_pbo_match_the_declared_source(self):
        name = "berlin_monbijou_sued"
        model = f"{name}.p3d"
        texture = "berlin_bridge_stone_co.paa"
        bridge, assets, placement = self.bridge_package("Bridge", name, {texture: b"\x01\xffDXT1 bridge texture"})
        write(bridge / "terrain-builder-bridge.txt", placement.replace(b"36.430", b"0"))
        with self.assertRaisesRegex(berlin.BuildError, "absolute Position"):
            berlin.stage(self.source, self.drive, None, bridge=bridge)
        self.assertFalse(self.addon.exists())
        write(bridge / "terrain-builder-bridge.txt", placement)
        write(bridge / "models" / model, b"MLOD mismatched bridge")
        with self.assertRaisesRegex(berlin.BuildError, "Prüfsumme"):
            berlin.stage(self.source, self.drive, None, bridge=bridge)
        write(bridge / "models" / model, assets[model])
        berlin.stage(self.source, self.drive, None, bridge=bridge)
        self.assertEqual((self.imports / "bridge/terrain-builder-bridge.txt").read_bytes(), placement)
        self.assertEqual((self.addon / "models/bridge" / texture).read_bytes(), assets[texture])
        pbo = self.root / "berlinfull.pbo"
        extra = {f"models\\bridge\\{model}".encode(): b"compiled bridge fixture"}
        write(pbo, pbo_bytes(extra=extra))
        with self.assertRaisesRegex(berlin.BuildError, "Brückenmodell oder Textur fehlt"):
            berlin.check_pbo(pbo, False, bridge_files=assets)
        extra[f"models\\bridge\\{texture}".encode()] = assets[texture]
        write(pbo, pbo_bytes(extra=extra))
        berlin.check_pbo(pbo, False, bridge_files=assets)

    def test_multiple_bridges_share_matching_textures_and_verify_all_assets(self):
        texture = "berlin_bridge_stone_co.paa"
        north_texture = "berlin_bridge_north_co.paa"
        shared = {texture: b"\x01\xffsame stone"}
        south, south_assets, south_placement = self.bridge_package("BridgeSouth", "berlin_monbijou_sued", shared)
        north, north_assets, north_placement = self.bridge_package(
            "BridgeNorth", "berlin_monbijou_nord", {**shared, north_texture: b"\x01\xffnorth texture"})
        args = ["build_berlin.py", "stage", "--terrain", str(self.source), "--work-drive", str(self.drive),
                "--bridge", str(south), "--bridge", str(north)]
        with patch.object(sys, "argv", args):
            berlin.main()
        for folder, placement in (("berlin_monbijou_sued", south_placement), ("berlin_monbijou_nord", north_placement)):
            self.assertEqual((self.imports / "bridge" / folder / "terrain-builder-bridge.txt").read_bytes(), placement)
        assets = {**south_assets, **north_assets}
        model_directory = self.addon / "models" / "bridge"
        self.assertEqual({path.name: path.read_bytes() for path in model_directory.iterdir()}, assets)
        self.assertEqual(berlin.staged_bridge_files(self.imports / "bridge", model_directory), sorted(assets))

        write(self.private)
        write(self.public)
        pbo = self.root / "berlinfull.pbo"
        members = {f"models\\bridge\\{name}".encode(): payload for name, payload in assets.items()}
        incomplete = {name: payload for name, payload in members.items() if not name.endswith(north_texture.encode())}
        write(pbo, pbo_bytes(extra=incomplete))
        with patch.object(berlin.subprocess, "run", side_effect=self.simulate_native_tools) as tools:
            with self.assertRaisesRegex(berlin.BuildError, north_texture):
                berlin.build(self.drive, self.tools, self.private, self.public, self.dest, pbo)
            repeated = {**members, f"MODELS/Bridge/{texture}".encode(): b"duplicate path"}
            write(pbo, pbo_bytes(extra=repeated))
            with self.assertRaisesRegex(berlin.BuildError, "ungültiger Verzeichniseintrag"):
                berlin.build(self.drive, self.tools, self.private, self.public, self.dest, pbo)
            self.assertEqual(tools.call_count, 0)
            self.assertFalse(self.dest.exists())
            write(pbo, pbo_bytes(extra=members))
            berlin.build(self.drive, self.tools, self.private, self.public, self.dest, pbo)
            self.assertEqual(tools.call_count, 2)

    def test_multiple_bridges_reject_duplicate_models_and_conflicting_textures(self):
        texture = "berlin_bridge_stone_co.paa"
        south, _, _ = self.bridge_package("BridgeSouth", "berlin_monbijou_sued", {texture: b"\x01\xfffirst stone"})
        north, _, _ = self.bridge_package("BridgeNorth", "berlin_monbijou_nord", {texture: b"\x01\xffother stone"})
        for second, error in ((south, "Brückenmodell mehrfach"), (north, "denselben Dateinamen")):
            with self.subTest(second=second), self.assertRaisesRegex(berlin.BuildError, error):
                berlin.stage(self.source, self.drive, None, bridge=[south, second])
            self.assertFalse(self.addon.exists())
            self.assertFalse(self.imports.exists())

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

    def test_pilot_textures_are_staged_and_required_in_the_pbo(self):
        pilot = self.root / "Pilot"
        model_names = [f"pilot_{number:02d}" for number in range(12)]
        texture_names = ["berlin_roof_clay_co.paa", "berlin_wall_plaster_co.paa"]
        for name in berlin.PILOT_IMPORT_FILES:
            write(pilot / name)
        for name in model_names:
            write(pilot / "models" / f"{name}.p3d")
        for name in texture_names:
            write(pilot / "models" / name, b"\x01\xffDXT1 fixture")
        write(pilot / "manifest.json", json.dumps({"pilotTextures": texture_names}).encode())
        berlin.stage(self.source, self.drive, pilot)
        self.assertEqual(sorted(path.name for path in (self.addon / "models/pilot").glob("*_co.paa")), texture_names)
        pbo_contents = {f"models\\pilot\\{name}.p3d".encode(): b"model fixture" for name in model_names}
        pbo = self.root / "pilot.pbo"
        write(pbo, pbo_bytes(extra=pbo_contents))
        with self.assertRaisesRegex(berlin.BuildError, "Pilottextur fehlt"):
            berlin.check_pbo(pbo, True, texture_names)
        pbo_contents.update({f"models\\pilot\\{name}".encode(): b"texture fixture" for name in texture_names})
        write(pbo, pbo_bytes(extra=pbo_contents))
        berlin.check_pbo(pbo, True, texture_names)

    def test_expanded_pilot_stages_and_signs_only_the_declared_models(self):
        pilot, models, texture = self.expanded_pilot()
        berlin.stage(self.source, self.drive, pilot)
        self.assertEqual(sorted(path.name for path in (self.addon / "models/pilot").glob("*.p3d")), models)
        write(self.private)
        write(self.public)
        gui_output = self.root / "GUI output" / "berlinfull.pbo"
        members = {f"models\\pilot\\{name}".encode(): b"compiled fixture" for name in models}
        members[f"models\\pilot\\{texture}".encode()] = b"texture fixture"
        replacement = dict(members)
        del replacement[f"models\\pilot\\{models[0]}".encode()]
        replacement[b"models\\pilot\\berlin_other.p3d"] = b"unlisted fixture"
        write(gui_output, pbo_bytes(extra=replacement))
        with patch.object(berlin.subprocess, "run", side_effect=self.simulate_native_tools) as tools:
            with self.assertRaisesRegex(berlin.BuildError, "entsprechen nicht pilotModels"):
                berlin.build(self.drive, self.tools, self.private, self.public, self.dest, gui_output)
            self.assertEqual(tools.call_count, 0)
            self.assertFalse(self.dest.exists())
            write(gui_output, pbo_bytes(extra=members))
            berlin.build(self.drive, self.tools, self.private, self.public, self.dest, gui_output)
            self.assertEqual(tools.call_count, 2)
        self.assertTrue((self.dest / "addons/berlinfull.pbo").is_file())

    def test_expanded_pilot_rejects_bad_manifests_and_template_mapping(self):
        pilot, models, _ = self.expanded_pilot()
        templates = (pilot / "template-names.csv").read_bytes()
        for listed, template_csv, error in (
            (None, templates, "12 Pilot-Modelle"),
            ([*models[:-1], "../berlin_outside.p3d"], templates, "eindeutige P3D"),
            ([*models, models[0]], templates, "eindeutige P3D"),
            (models[:-1], templates, "entsprechen nicht pilotModels"),
            (models, templates.replace(b"\\pilot\\", b"\\wrong\\", 1), "Ungültige Modellzuordnung"),
            (models, b"\n".join(templates.splitlines()[:-1]), "Modellzuordnungen fehlen"),
        ):
            with self.subTest(expected_error=error, model_count=listed and len(listed)):
                metadata = {"pilotModels": listed} if listed is not None else {}
                write(pilot / "manifest.json", json.dumps(metadata).encode())
                write(pilot / "template-names.csv", template_csv)
                with self.assertRaisesRegex(berlin.BuildError, error):
                    berlin.stage(self.source, self.drive, pilot)
                self.assertFalse(self.addon.exists())
                self.assertFalse(self.imports.exists())

    def test_failed_stage_leaves_no_partial_addon(self):
        with self.assertRaises(berlin.BuildError):
            berlin.stage(self.source, self.drive, self.root / "missing pilot")
        self.assertFalse(self.addon.exists())
        self.assertFalse(self.imports.exists())

    def test_stage_photoreal_pair_preserves_map_geometry_and_records_license(self):
        for grid in (8192, 16384):
            with self.subTest(grid=grid):
                drive = self.root / str(grid)
                drive.mkdir()
                textures = self.root / f"Textures {grid}"
                checksums = {}
                for name in berlin.TEXTURE_FILES:
                    texture = png_header(grid) + name.encode()
                    write(textures / name, texture)
                    checksums[name] = hashlib.sha256(texture).hexdigest()
                metadata = {**berlin.BERLIN_FRAME, "textureGrid": grid, "attribution": "Orthophoto credits",
                            "fileSha256": checksums}
                write(textures / "photoreal.json", json.dumps(metadata).encode())
                berlin.stage(self.source, drive, None, textures)
                imports = drive / "riffy/berlinfull_import"
                staged = json.loads((imports / "manifest.json").read_text())
                self.assertEqual(staged, {**self.terrain_manifest, "textureGrid": grid, "orthophoto": metadata})
                for name in berlin.TEXTURE_FILES:
                    self.assertEqual((imports / name).read_bytes(), (textures / name).read_bytes())
                    self.assertEqual((self.source / name).read_bytes(), b"test fixture")
                self.assertEqual((imports / "heightmap.asc").read_bytes(), (self.source / "heightmap.asc").read_bytes())

    def test_rejects_mismatched_texture_frame_and_unsupported_png_headers(self):
        textures = self.root / "Textures"
        metadata = {**berlin.BERLIN_FRAME, "textureGrid": 16384}
        write(textures / "satellite_lco.png", png_header(16384))
        for patch, mask, failure in (
            ({"world": "other"}, png_header(16384), "world"),
            ({"bbox": [0, 0, 1, 1]}, png_header(16384), "bbox"),
            ({"terrainBuilderOrigin": [0, 0]}, png_header(16384), "terrainBuilderOrigin"),
            ({"terrainGrid": 8192, "cellMeters": 6}, png_header(16384), "terrainGrid"),
            ({"textureGrid": 4096}, png_header(4096), "8192 oder 16384"),
            ({"fileSha256": {}}, png_header(16384), "SHA-256"),
            ({}, png_header(8192), "RGB8-PNG"),
            ({}, png_header(16384, color=6), "RGB8-PNG"),
            ({}, png_header(16384, depth=16), "RGB8-PNG"),
            ({}, b"damaged", "PNG-Dateikopf"),
        ):
            with self.subTest(patch=patch, mask=mask), self.assertRaisesRegex(berlin.BuildError, failure):
                write(textures / "photoreal.json", json.dumps({**metadata, **patch}).encode())
                write(textures / "mask_lca.png", mask)
                berlin.stage(self.source, self.drive, None, textures)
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
