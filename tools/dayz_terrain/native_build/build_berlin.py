#!/usr/bin/env python3
"""Stage BerlinFull sources and package the exported world with official DayZ Tools."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path, PureWindowsPath
import re
import shutil
import struct
import subprocess
import tempfile
import zlib


PREFIX = r"riffy\berlinfull"
TEXTURE_FILES = ("satellite_lco.png", "mask_lca.png")
BERLIN_FRAME = {
    "world": "berlinfull",
    "bbox": [368000, 5796000, 417152, 5845152],
    "terrainBuilderOrigin": [200000, 0],
}
IMPORT_FILES = (
    "manifest.json", "heightmap.asc", *TEXTURE_FILES,
    "BerlinFull.tml", "objects-buildings.txt", "objects-trees.txt",
)
ADDON_FILES = (
    "$PBOPREFIX$", "config.cpp", "cfgNames.hpp", "mod.cpp",
    "source/layers.cfg", "source/mapLegend.png",
)
PILOT_IMPORT_FILES = (
    "objects-buildings.txt", "objects-trees.txt", "terrain-builder-pilot.txt",
    "template-names.csv", "removed-objects.csv",
)
LEGACY_PILOT_MODEL_COUNT = 12
LAYERS = "data/layers"


class BuildError(Exception):
    pass


def require_file(path):
    if not path.is_file() or path.stat().st_size == 0:
        raise BuildError(f"Datei fehlt oder ist leer: {path}")
    return path


def require_new(path):
    if path.exists() or path.is_symlink():
        raise BuildError(f"Ziel existiert bereits: {path}")


def copy_files(source, dest, files):
    for name in files:
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(require_file(source / name), target)


def file_sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def validate_addon(addon):
    for name in ADDON_FILES:
        require_file(addon / name)
    if (addon / "$PBOPREFIX$").read_text(encoding="utf-8-sig").strip() != PREFIX:
        raise BuildError(f"Der Addon-Prefix muss {PREFIX} sein: {addon}")


def stage_textures(textures, imports, manifest):
    patch = json.loads(require_file(textures / "photoreal.json").read_text(encoding="utf-8-sig"))
    if not isinstance(patch, dict):
        raise BuildError("Luftbild-Metadaten müssen ein JSON-Objekt sein")
    for field, expected in BERLIN_FRAME.items():
        if manifest.get(field) != expected or patch.get(field) != expected:
            raise BuildError(f"Luftbild und Terrain müssen denselben Berlin-Kartenrahmen haben ({field})")
    for field in ("crs", "terrainGrid", "cellMeters"):
        if field in patch and manifest.get(field) != patch[field]:
            raise BuildError(f"Luftbild und Terrain müssen dieselben Geodaten verwenden ({field})")
    grid = patch.get("textureGrid")
    if type(grid) is not int or grid not in (8192, 16384):
        raise BuildError("Luftbild und Maske müssen 8192 oder 16384 Pixel je Seite haben")
    expected_hashes = patch.get("fileSha256")
    if expected_hashes is not None and not isinstance(expected_hashes, dict):
        raise BuildError("Luftbild-Prüfsummen müssen ein JSON-Objekt sein")
    copy_files(textures, imports, TEXTURE_FILES)
    for name in TEXTURE_FILES:
        with (imports / name).open("rb") as stream:
            header = stream.read(33)
            if expected_hashes is not None:
                checksum = hashlib.sha256(header)
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    checksum.update(block)
                if checksum.hexdigest() != expected_hashes.get(name):
                    raise BuildError(f"Falsche SHA-256-Prüfsumme im Luftbildpaket: {name}")
        if len(header) != 33 or not header.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"):
            raise BuildError(f"Ungültiger PNG-Dateikopf: {name}")
        width, height, depth, color, compression, filtering, interlace = struct.unpack(
            ">IIBBBBB", header[16:29]
        )
        crc = struct.unpack(">I", header[29:33])[0]
        if crc != zlib.crc32(header[12:29]) or compression or filtering or interlace not in (0, 1):
            raise BuildError(f"Ungültiger PNG-Dateikopf: {name}")
        if (width, height, depth, color) != (grid, grid, 8, 2):
            raise BuildError(f"Erwartet wird ein RGB8-PNG mit {grid} × {grid} Pixeln: {name}")
    manifest["textureGrid"] = grid
    manifest["orthophoto"] = patch
    (imports / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_model_metadata(manifest):
    if not manifest.exists():
        return {}
    metadata = json.loads(require_file(manifest).read_text(encoding="utf-8-sig"))
    if not isinstance(metadata, dict):
        raise BuildError(f"Die Modell-Metadaten müssen ein JSON-Objekt sein: {manifest}")
    return metadata


def declared_pilot_models(metadata):
    if "pilotModels" not in metadata:
        return None
    names = metadata["pilotModels"]
    if not isinstance(names, list) or not names or any(
        not isinstance(name, str) or not re.fullmatch(r"berlin_[a-z0-9_]+\.p3d", name)
        for name in names
    ) or len(names) != len(set(names)):
        raise BuildError("pilotModels muss eindeutige P3D-Dateinamen der Form berlin_*.p3d enthalten")
    return names


def pilot_model_files(directory):
    if not directory.is_dir():
        return []
    return sorted(path.name for path in directory.iterdir() if path.suffix.lower() == ".p3d")


def validate_pilot_models(expected, present, location):
    expected, present = set(expected), set(present)
    missing = sorted(expected - present)
    unexpected = sorted(present - expected)
    if missing or unexpected:
        raise BuildError(f"{location}: Pilotmodelle entsprechen nicht pilotModels "
                         f"(fehlen: {', '.join(missing) or '–'}, zusätzlich: {', '.join(unexpected) or '–'})")


def validate_pilot_templates(path, models, model_folder="pilot"):
    directory = PureWindowsPath(r"P:\riffy\berlinfull\models") / model_folder
    expected = {PureWindowsPath(name).stem: directory / name for name in models}
    seen = set()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            name, model_path = row.get("template"), row.get("work_drive_model")
            if name in seen or name not in expected or not model_path or PureWindowsPath(model_path) != expected[name]:
                raise BuildError(f"Ungültige Modellzuordnung in {path.name}: {name!r}")
            seen.add(name)
    if seen != expected.keys():
        raise BuildError(f"Modellzuordnungen fehlen in {path.name}: {', '.join(sorted(expected.keys() - seen))}")


def model_texture_files(names, models):
    if not isinstance(names, list) or any(
        not isinstance(name, str) or not re.fullmatch(r"berlin_[a-z0-9_]+_co\.paa", name)
        for name in names
    ) or len(names) != len(set(names)):
        raise BuildError("Modelltexturen müssen eindeutige PAA-Dateinamen der Form berlin_*_co.paa sein")
    for name in names:
        with require_file(models / name).open("rb") as stream:
            if stream.read(2) != b"\x01\xff":
                raise BuildError(f"Erwartet wird eine DXT1-Modelltextur: {models / name}")
    return names


def stage_labels(labels, addon, imports, terrain_manifest):
    metadata = json.loads(require_file(labels / "labels.json").read_text(encoding="utf-8-sig"))
    if not isinstance(metadata, dict) or any(
        metadata.get(field) != terrain_manifest.get(field) or metadata.get(field) != value
        for field, value in BERLIN_FRAME.items()
    ):
        raise BuildError("Kartenbeschriftung und Terrain müssen denselben Berlin-Kartenrahmen haben")
    source = require_file(labels / "cfgNames.hpp")
    if file_sha256(source) != metadata.get("cfgNamesSha256"):
        raise BuildError("Prüfsumme der Kartenbeschriftung weicht ab")
    copy_files(labels, addon, ("cfgNames.hpp",))
    copy_files(labels, imports / "wayfinding", ("labels.json",))


def bridge_model_files(metadata, models):
    name = metadata.get("name")
    model = f"{name}.p3d"
    if (not isinstance(name, str) or not re.fullmatch(r"berlin_[a-z0-9_]+", name)
            or metadata.get("model") != f"models/{model}"):
        raise BuildError("Ungültiger Modellname im Brückenpaket")
    require_file(models / model)
    return [model, *model_texture_files(metadata.get("textures", []), models)]


def stage_bridge(bridge, addon, imports, terrain_manifest, separate=False):
    metadata = load_model_metadata(bridge / "manifest.json")
    if any(metadata.get(field) != terrain_manifest.get(field) or metadata.get(field) != value
           for field, value in BERLIN_FRAME.items()):
        raise BuildError("Brücke und Terrain müssen denselben Berlin-Kartenrahmen haben")
    files = bridge_model_files(metadata, bridge / "models")
    with (bridge / "models" / files[0]).open("rb") as stream:
        if stream.read(4) != b"MLOD":
            raise BuildError("Es wird ein editierbares MLOD-Brückenmodell erwartet")
    hashes = metadata.get("fileSha256")
    if not isinstance(hashes, dict) or any(file_sha256(bridge / "models" / name) != hashes.get(name) for name in files):
        raise BuildError("Prüfsumme für Brückenmodell oder Textur weicht ab")
    validate_pilot_templates(require_file(bridge / "template-names.csv"), files[:1], "bridge")
    point = metadata.get("originUtm")
    if not isinstance(point, list) or len(point) != 3 or not all(
        type(value) in (float, int) and math.isfinite(value) for value in point
    ):
        raise BuildError("Die Brücke muss einen gültigen Ursprung in UTM haben")
    west, south, east, north = BERLIN_FRAME["bbox"]
    if not (west < point[0] < east and south < point[1] < north):
        raise BuildError("Der Brückenursprung liegt außerhalb von BerlinFull")
    with require_file(bridge / "terrain-builder-bridge.txt").open(encoding="ascii", newline="") as stream:
        rows = list(csv.reader(stream, delimiter=";"))
    expected = (point[0] - west + BERLIN_FRAME["terrainBuilderOrigin"][0], point[1] - south,
                0, 0, 0, 1, point[2])
    if (len(rows) != 1 or len(rows[0]) != 8 or rows[0][0] != metadata["name"]
            or not all(math.isclose(float(value), n, abs_tol=0.001) for value, n in zip(rows[0][1:], expected))):
        raise BuildError("Der Brückenimport muss die absolute Position aus dem Manifest verwenden")
    model_destination = addon / "models" / "bridge"
    if (model_destination / files[0]).exists():
        raise BuildError(f"Brückenmodell mehrfach angegeben: {files[0]}")
    for name in files:
        target = model_destination / name
        if target.exists():
            if file_sha256(target) != hashes[name]:
                raise BuildError(f"Unterschiedliche Brückentexturen verwenden denselben Dateinamen: {name}")
        else:
            copy_files(bridge / "models", model_destination, (name,))
    bridge_imports = imports / "bridge"
    if separate:
        bridge_imports /= metadata["name"]
    copy_files(bridge, bridge_imports, ("manifest.json", "template-names.csv", "terrain-builder-bridge.txt"))


def staged_bridge_files(imports, models):
    legacy = imports / "manifest.json"
    manifests = sorted(imports.glob("*/manifest.json"))
    if legacy.is_file():
        manifests.insert(0, legacy)
    assets = {}
    for manifest in manifests:
        metadata = load_model_metadata(manifest)
        files = bridge_model_files(metadata, models)
        if files[0] in assets:
            raise BuildError(f"Brückenmodell mehrfach angegeben: {files[0]}")
        hashes = metadata.get("fileSha256", {})
        if not isinstance(hashes, dict):
            raise BuildError(f"Ungültige Brückenprüfsummen: {manifest}")
        for name in files:
            if name in assets and assets[name] != hashes.get(name):
                raise BuildError(f"Unterschiedliche Brückentexturen verwenden denselben Dateinamen: {name}")
            assets[name] = hashes.get(name)
    unlisted_models = set(pilot_model_files(models)) - assets.keys()
    if unlisted_models:
        raise BuildError(f"Für Brückenmodelle fehlen die Importmanifeste: {', '.join(sorted(unlisted_models))}")
    return sorted(assets)


def stage(terrain, drive, pilot, textures=None, labels=None, bridge=None):
    bridges = (bridge,) if isinstance(bridge, Path) else tuple(bridge or ())
    if not drive.is_dir():
        raise BuildError(f"Arbeitslaufwerk fehlt: {drive}")
    source_addon = terrain / "addon" / "berlinfull"
    validate_addon(source_addon)
    manifest = json.loads(require_file(terrain / "manifest.json").read_text(encoding="utf-8-sig"))
    if not isinstance(manifest, dict) or manifest.get("world") != "berlinfull":
        raise BuildError(f"Unerwarteter Terrain-Name im Manifest: {terrain}")

    parent = drive / "riffy"
    addon = parent / "berlinfull"
    imports = parent / "berlinfull_import"
    require_new(addon)
    require_new(imports)
    parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="berlin-stage-", dir=parent) as tmp:
        staged_addon = Path(tmp) / addon.name
        staged_imports = Path(tmp) / imports.name
        copy_files(source_addon, staged_addon, ADDON_FILES)
        if textures:
            stage_textures(textures, staged_imports, manifest)
            copy_files(terrain, staged_imports, (name for name in IMPORT_FILES
                                                if name not in ("manifest.json", *TEXTURE_FILES)))
        else:
            copy_files(terrain, staged_imports, IMPORT_FILES)
        if labels:
            stage_labels(labels, staged_addon, staged_imports, manifest)
        for package in bridges:
            stage_bridge(package, staged_addon, staged_imports, manifest, separate=len(bridges) > 1)
        if pilot:
            pilot_import = staged_imports / "pilot"
            copy_files(pilot, pilot_import, PILOT_IMPORT_FILES)
            if (pilot / "manifest.json").exists():
                copy_files(pilot, pilot_import, ("manifest.json",))
            pilot_metadata = load_model_metadata(pilot_import / "manifest.json")
            models = pilot / "models"
            p3d_files = pilot_model_files(models)
            expected_models = declared_pilot_models(pilot_metadata)
            if expected_models is None:
                if len(p3d_files) != LEGACY_PILOT_MODEL_COUNT:
                    raise BuildError(f"Es werden {LEGACY_PILOT_MODEL_COUNT} Pilot-Modelle erwartet: {models}")
            else:
                validate_pilot_models(expected_models, p3d_files, models)
                validate_pilot_templates(pilot_import / "template-names.csv", expected_models)
            model_destination = staged_addon / "models" / "pilot"
            copy_files(models, model_destination, p3d_files)
            copy_files(models, model_destination, model_texture_files(pilot_metadata.get("pilotTextures", []), models))
            for model_config in (models / "model.cfg", pilot / "model.cfg"):
                if model_config.is_file():
                    shutil.copyfile(require_file(model_config), model_destination / "model.cfg")
                    break

        require_new(addon)
        require_new(imports)
        staged_addon.rename(addon)
        try:
            staged_imports.rename(imports)
        except OSError:
            addon.rename(staged_addon)
            raise
    print(f"Addon: {addon}\nTerrain-Builder-Import: {imports}")
    if textures:
        print(f"Luftbild und Maske: {manifest['textureGrid']} × {manifest['textureGrid']} Pixel")
    if labels:
        print(f"Kartenbeschriftung: {addon / 'cfgNames.hpp'}")
    if pilot:
        print(f"Ersatzlisten und Mengenabgleich für den Pilotbereich: {imports / 'pilot'}")
    if bridges:
        print(f"Brückenimport: {imports / 'bridge'}")


def find_tool(tools, *parts):
    path = tools.joinpath("Bin", *parts)
    if path.is_file():
        return path
    matches = [p for p in (tools / "Bin").rglob("*.exe") if p.name.lower() == parts[-1].lower()]
    if len(matches) == 1:
        return matches[0]
    raise BuildError(f"Werkzeug im DayZ-Tools-Verzeichnis nicht eindeutig gefunden: {path}")


def run_tool(tool, arguments, cwd=None, capture=False):
    print(f"Starte {tool.name}", flush=True)
    result = subprocess.run([str(tool), *map(str, arguments)], cwd=cwd or tool.parent,
                            stdin=subprocess.DEVNULL, check=False, capture_output=capture)
    output = ""
    if capture:
        output = (result.stdout + result.stderr).decode(errors="replace")
        print(output, end="")
    if result.returncode:
        raise BuildError(f"{tool.name} fehlgeschlagen (Exitcode {result.returncode})")
    return output


def keygen(tools, out, name):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", name):
        raise BuildError("Schlüsselname: 1–63 Kleinbuchstaben, Zahlen, Bindestriche oder Unterstriche")
    require_new(out)
    tool = find_tool(tools, "DsUtils", "DSCreateKey.exe")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="berlin-keys-", dir=out.parent) as tmp:
        dest = Path(tmp) / "keys"
        dest.mkdir()
        run_tool(tool, (name,), cwd=dest)
        require_file(dest / f"{name}.biprivatekey")
        require_file(dest / f"{name}.bikey")
        require_new(out)
        dest.rename(out)
    print(f"Signaturschlüssel: {out}")


def read_pbo_string(stream):
    value = bytearray()
    while True:
        char = stream.read(1)
        if not char or len(value) > 32768:
            raise BuildError("PBO: ungültige Zeichenkette im Dateiverzeichnis")
        if char == b"\x00":
            return bytes(value)
        value.extend(char)


def check_pbo(path, pilot, pilot_textures=(), expected_models=None, bridge_files=()):
    # Only the small metadata and file directory are read into memory.
    with path.open("rb") as stream:
        if stream.read(1) != b"\x00":
            raise BuildError("PBO: Eigenschaftenblock fehlt")
        properties = stream.read(20)
        if len(properties) != 20 or properties[:4] not in (b"sreV", b"Vers"):
            raise BuildError("PBO: ungültiger Eigenschaftenblock")
        prefix = None
        while key := read_pbo_string(stream):
            value = read_pbo_string(stream)
            if key.lower() == b"prefix":
                prefix = value.replace(b"/", b"\\").rstrip(b"\\").lower()
        if prefix != PREFIX.encode("ascii"):
            raise BuildError(f"PBO: erwarteter Prefix {PREFIX}, gelesen {prefix!r}")

        members = {}
        total_bytes = 0
        while raw_name := read_pbo_string(stream):
            name = raw_name.replace(b"\\", b"/").lower()
            metadata = stream.read(20)
            if len(metadata) != 20 or name in members:
                raise BuildError(f"PBO: ungültiger Verzeichniseintrag: {name!r}")
            method, _, _, _, size = struct.unpack("<5I", metadata)
            if name.endswith(b".biprivatekey"):
                raise BuildError("PBO enthält einen privaten Schlüssel")
            members[name] = (total_bytes, method, size)
            total_bytes += size
        if len(stream.read(20)) != 20 or stream.tell() + total_bytes > path.stat().st_size:
            raise BuildError("PBO: Dateidaten enden vorzeitig")

        if not all(name in members and members[name][2] for name in (b"config.bin", b"berlinfull.wrp")):
            raise BuildError("PBO: config.bin oder berlinfull.wrp fehlt")
        if any(not any(name.startswith(b"data/layers/") and name.endswith(extension) and size
                       for name, (_, _, size) in members.items()) for extension in (b".paa", b".rvmat")):
            raise BuildError("PBO: generierte PAA- oder RVMAT-Terrain-Layer fehlen")
        pilot_folder = b"models/pilot/"
        pilot_members = {name[len(pilot_folder):].decode("ascii", errors="backslashreplace"): size
                         for name, (_, _, size) in members.items()
                         if name.startswith(pilot_folder) and name.endswith(b".p3d")}
        if expected_models is not None:
            validate_pilot_models(expected_models, pilot_members, "PBO")
            for name in expected_models:
                if not pilot_members[name]:
                    raise BuildError(f"PBO: Pilotmodell ist leer: {name}")
        elif pilot:
            pilot_count = sum(size > 0 for size in pilot_members.values())
            if pilot_count != LEGACY_PILOT_MODEL_COUNT:
                raise BuildError(f"PBO enthält {pilot_count} von {LEGACY_PILOT_MODEL_COUNT} Pilotmodellen")
        for name in pilot_textures:
            if not members.get(f"models/pilot/{name}".encode("ascii"), (0, 0, 0))[2]:
                raise BuildError(f"PBO: Pilottextur fehlt: {name}")
        for name in bridge_files:
            if not members.get(f"models/bridge/{name}".encode("ascii"), (0, 0, 0))[2]:
                raise BuildError(f"PBO: Brückenmodell oder Textur fehlt: {name}")
        if bridge_files:
            declared_paths = {f"models/bridge/{name}".encode("ascii") for name in bridge_files}
            unlisted_paths = {name for name in members if name.startswith(b"models/bridge/")
                              and name.endswith((b".p3d", b".paa"))} - declared_paths
            if unlisted_paths:
                names = ", ".join(name.decode("ascii", errors="backslashreplace") for name in sorted(unlisted_paths))
                raise BuildError(f"PBO: Nicht deklarierte Brückenmodelle oder Texturen: {names}")
        offset, method, _ = members[b"berlinfull.wrp"]
        if method == 0:
            stream.seek(offset, 1)
            if stream.read(4) != b"OPRW":
                raise BuildError("PBO: berlinfull.wrp hat keinen binarisierten OPRW-Dateikopf")


def build(drive, tools, private_key, public_key, out, existing_pbo=None):
    if out.name != "@BerlinFull":
        raise BuildError("Der Name des Ausgabeordners muss @BerlinFull sein")
    require_new(out)
    addon = drive / "riffy" / "berlinfull"
    validate_addon(addon)
    pilot_models = addon / "models" / "pilot"
    import_dir = drive / "riffy" / "berlinfull_import"
    pilot_metadata = load_model_metadata(import_dir / "pilot" / "manifest.json")
    expected_models = declared_pilot_models(pilot_metadata)
    if expected_models is not None:
        validate_pilot_models(expected_models, pilot_model_files(pilot_models), pilot_models)
        for name in expected_models:
            require_file(pilot_models / name)
    pilot_textures = model_texture_files(pilot_metadata.get("pilotTextures", []), pilot_models)
    bridge_files = staged_bridge_files(import_dir / "bridge", addon / "models" / "bridge")
    if addon.resolve() in out.resolve().parents:
        raise BuildError("Die Ausgabe muss außerhalb des Addon-Quellordners liegen")
    if existing_pbo:
        require_file(existing_pbo)
    else:
        if not (drive / "dz").is_dir():
            raise BuildError(f"Extrahierte DayZ-Spieldaten fehlen: {drive / 'dz'}")
        require_file(addon / "berlinfull.wrp")
        layers = addon / LAYERS
        for glob in ("*.paa", "*.rvmat"):
            if not any(path.is_file() and path.stat().st_size for path in layers.rglob(glob)):
                raise BuildError(f"Terrain-Builder-Layer fehlen ({glob}): {layers}")
    require_file(private_key)
    require_file(public_key)
    if private_key.suffix.lower() != ".biprivatekey" or public_key.suffix.lower() != ".bikey":
        raise BuildError("Die Schlüssel müssen die Endungen .biprivatekey und .bikey tragen")
    if addon.resolve() in private_key.resolve().parents or any(
        path.is_file() and path.suffix.lower() == ".biprivatekey" for path in addon.rglob("*")
    ):
        raise BuildError(f"Privater Signaturschlüssel im Addon-Quellordner: {addon}")

    signer = find_tool(tools, "DsUtils", "DSSignFile.exe")
    verifier = find_tool(tools, "DsUtils", "DSCheckSignatures.exe")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="berlin-mod-", dir=out.parent) as tmp:
        temp = Path(tmp)
        dest = temp / out.name
        pbo_dir = dest / "addons"
        pbo_dir.mkdir(parents=True)
        keys = dest / "keys"
        keys.mkdir()
        pbo = pbo_dir / "berlinfull.pbo"
        if existing_pbo:
            shutil.copyfile(existing_pbo, pbo)
        else:
            packer = find_tool(tools, "AddonBuilder", "AddonBuilder.exe")
            cache = temp / "binarize"
            cache.mkdir()
            includes = temp / "include.txt"
            includes.write_text("*.paa", encoding="ascii")
            run_tool(packer, (addon, pbo_dir, f"-prefix={PREFIX}", f"-project={drive}",
                              f"-temp={cache}", f"-include={includes}"))
        check_pbo(require_file(pbo), pilot_models.is_dir(), pilot_textures, expected_models, bridge_files)
        run_tool(signer, (private_key, pbo))
        signatures = list(pbo_dir.glob("berlinfull.pbo.*.bisign"))
        if len(signatures) != 1:
            raise BuildError("Für berlinfull.pbo wird genau eine BISIGN-Signatur erwartet")
        signature = require_file(signatures[0])
        if signature.name != signature.name.lower():
            raise BuildError("Für einen Linux-DayZ-Server muss der Schlüsselname kleingeschrieben sein")
        shutil.copyfile(public_key, keys / public_key.name.lower())
        verification = run_tool(verifier, (pbo_dir, keys), capture=True)
        if not any(signature.name.lower() in line and line.rstrip(". \t").endswith("is ok")
                   for line in verification.lower().splitlines()):
            raise BuildError("DSCheckSignatures hat die Signatur nicht als gültig bestätigt")
        copy_files(addon, dest, ("mod.cpp",))
        require_new(out)
        dest.rename(out)
    print(f"Signierter DayZ-Mod: {out}")


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    stage_parser = commands.add_parser("stage", help="Terrain-Builder-Import vorbereiten")
    stage_parser.add_argument("--terrain", required=True, type=Path)
    stage_parser.add_argument("--work-drive", required=True, type=Path)
    stage_parser.add_argument("--pilot", type=Path)
    stage_parser.add_argument("--textures", type=Path, help="Luftbildpaket mit PNG-Paar und photoreal.json")
    stage_parser.add_argument("--labels", type=Path, help="Kartenbeschriftung mit cfgNames.hpp und labels.json")
    stage_parser.add_argument("--bridge", type=Path, action="append", default=[],
                              help="Brückenpaket mit Modell und Objektliste, mehrfach verwendbar")
    key_parser = commands.add_parser("keygen", help="Neues lokales Schlüsselpaar anlegen")
    key_parser.add_argument("--tools", required=True, type=Path)
    key_parser.add_argument("--out", required=True, type=Path)
    key_parser.add_argument("--name", default="riffy_berlin")
    build_parser = commands.add_parser("build", help="Exportiertes WRP packen und signieren")
    build_parser.add_argument("--work-drive", required=True, type=Path)
    build_parser.add_argument("--tools", required=True, type=Path)
    build_parser.add_argument("--private-key", required=True, type=Path)
    build_parser.add_argument("--public-key", required=True, type=Path)
    build_parser.add_argument("--out", required=True, type=Path)
    build_parser.add_argument("--existing-pbo", type=Path, help="PBO aus Addon Builder prüfen und signieren")
    return parser, parser.parse_args()


def main():
    parser, args = arguments()
    try:
        if args.command == "stage":
            stage(args.terrain.absolute(), args.work_drive.absolute(), args.pilot and args.pilot.absolute(),
                  args.textures and args.textures.absolute(), args.labels and args.labels.absolute(),
                  [path.absolute() for path in args.bridge])
        elif args.command == "keygen":
            keygen(args.tools.absolute(), args.out.absolute(), args.name)
        else:
            build(args.work_drive.absolute(), args.tools.absolute(), args.private_key.absolute(),
                  args.public_key.absolute(), args.out.absolute(), args.existing_pbo and args.existing_pbo.absolute())
    except (BuildError, OSError, ValueError, csv.Error) as exc:
        parser.exit(1, f"Fehler: {exc}\n")


if __name__ == "__main__":
    main()
