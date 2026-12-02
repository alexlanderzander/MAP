#!/usr/bin/env python3
"""Stage BerlinFull sources and package the exported world with official DayZ Tools."""

import argparse
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile


PREFIX = r"riffy\berlinfull"
IMPORT_FILES = (
    "manifest.json", "heightmap.asc", "satellite_lco.png", "mask_lca.png",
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


def validate_addon(addon):
    for name in ADDON_FILES:
        require_file(addon / name)
    if (addon / "$PBOPREFIX$").read_text(encoding="utf-8-sig").strip() != PREFIX:
        raise BuildError(f"Der Addon-Prefix muss {PREFIX} sein: {addon}")


def stage(terrain, drive, pilot):
    if not drive.is_dir():
        raise BuildError(f"Arbeitslaufwerk fehlt: {drive}")
    source_addon = terrain / "addon" / "berlinfull"
    validate_addon(source_addon)
    manifest = json.loads(require_file(terrain / "manifest.json").read_text(encoding="utf-8-sig"))
    if manifest.get("world") != "berlinfull":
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
        copy_files(terrain, staged_imports, IMPORT_FILES)
        if pilot:
            pilot_import = staged_imports / "pilot"
            copy_files(pilot, pilot_import, PILOT_IMPORT_FILES)
            if (pilot / "manifest.json").exists():
                copy_files(pilot, pilot_import, ("manifest.json",))
            models = pilot / "models"
            p3d_files = sorted(p.name for p in models.glob("*.p3d"))
            if len(p3d_files) != 12:
                raise BuildError(f"Es werden 12 Pilot-Modelle erwartet: {models}")
            model_destination = staged_addon / "models" / "pilot"
            copy_files(models, model_destination, p3d_files)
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
    if pilot:
        print(f"Ersatzlisten und Mengenabgleich für den Pilotbereich: {imports / 'pilot'}")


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


def check_pbo(path, pilot):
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
        pilot_count = sum(name.startswith(b"models/pilot/") and name.endswith(b".p3d") and size > 0
                          for name, (_, _, size) in members.items())
        if pilot and pilot_count != 12:
            raise BuildError(f"PBO enthält {pilot_count} von 12 Pilotmodellen")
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
        check_pbo(require_file(pbo), (addon / "models" / "pilot").is_dir())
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
            stage(args.terrain.absolute(), args.work_drive.absolute(), args.pilot and args.pilot.absolute())
        elif args.command == "keygen":
            keygen(args.tools.absolute(), args.out.absolute(), args.name)
        else:
            build(args.work_drive.absolute(), args.tools.absolute(), args.private_key.absolute(),
                  args.public_key.absolute(), args.out.absolute(), args.existing_pbo and args.existing_pbo.absolute())
    except (BuildError, OSError, ValueError) as exc:
        parser.exit(1, f"Fehler: {exc}\n")


if __name__ == "__main__":
    main()
