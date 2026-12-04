#!/usr/bin/env python3
"""Prepare only the installed stock house classes referenced by the Berlin WRP."""

import argparse
from collections import Counter, defaultdict
from mmap import ACCESS_READ, mmap
from pathlib import Path
import re
from shutil import copyfile
import subprocess
from tempfile import TemporaryDirectory

from package_catalog import require_new, write_json
from verify_city_wrp import canonical, digest, objects, prefix_end, require


CLASS = re.compile(r"    class (\w+)(?:: (\w+))? \{\n(.*?)^    };\n", re.MULTILINE | re.DOTALL)
MODEL = re.compile(r'^        model = "([^"\n]+)";$', re.MULTILINE)
STOCK = re.compile(r"dz/structures/([a-z_]+)/[a-z0-9_/]+\.p3d")
BASE_NAMES = ("House", "HouseNoDestruct", "HouseDestructible")


def stock_placements(wrp):
    with wrp.open("rb") as file, mmap(file.fileno(), 0, access=ACCESS_READ) as data:
        return Counter(model for _, model, _, _ in objects(data, prefix_end(data))
                       if model.startswith("dz/structures/"))


def class_rows(dayzmake, server, name, scratch):
    archive = server / "addons" / name
    native = scratch / f"{name}.bin"
    text = scratch / f"{name}.cpp"
    subprocess.run([dayzmake, "cat", archive, "config.bin", native], check=True)
    subprocess.run([dayzmake, "derapify", native, text], check=True)
    data = text.read_text(encoding="utf-8")
    start = data.index("class CfgVehicles {\n")
    end = data.index("\n};\n", start)
    rows = {row[1]: (row[2], row[3], row[0]) for row in CLASS.finditer(data, start, end + 1)}
    require(rows, f"No stock CfgVehicles definitions in {archive}")
    return rows, digest(native)


def prepare(wrp, server, dayzmake, target, *, extra_classes=""):
    require_new(target)
    placements = stock_placements(wrp)
    require(placements, "No stock structures found in the WRP")
    archives = defaultdict(set)
    for model in placements:
        match = STOCK.fullmatch(model)
        require(match, f"Unexpected stock model path {model}")
        archives[f"structures_{match[1]}.pbo"].add(model)

    definitions, used, configs = [], {}, {}
    with TemporaryDirectory(prefix="berlin-stock-classes-") as temporary:
        scratch = Path(temporary)
        bases, configs["dz.pbo"] = class_rows(dayzmake, server, "dz.pbo", scratch)
        require('simulation = "house";' in bases["House"][1]
                and bases["House"][0] == "Static", "Unexpected stock House inheritance or simulation")
        for name in BASE_NAMES:
            definitions.append(bases[name][2])
        for archive, wanted in sorted(archives.items()):
            rows, configs[archive] = class_rows(dayzmake, server, archive, scratch)
            for name, (parent, body, text) in rows.items():
                if not name.lower().startswith("land_"):
                    continue
                model_value = MODEL.search(body)
                if model_value is None:
                    continue
                model = canonical(model_value[1].lstrip("\\"))
                if model not in wanted:
                    continue
                require(model not in used and name.lower() == f"land_{Path(model).stem}"
                        and parent in BASE_NAMES, f"Ambiguous or unsupported stock house definition for {model}")
                definitions.append(text)
                used[model] = {"class": name, "archive": archive, "placements": placements[model]}
    require(used.keys() == placements.keys(), f"Stock house classes missing for {sorted(placements.keys() - used.keys())}")

    target.mkdir()
    config = target / "config.cpp"
    config.write_text("class CfgVehicles {\n    class Static;\n" + "".join(definitions) + extra_classes + "};\n", encoding="utf-8")
    write_json(target / "proof.json", {
        "format": "berlin-stock-world-compiler-classes-1",
        "editableWrpSha256": digest(wrp), "configSha256": digest(config), "binarizedSourceConfigSha256": configs,
        "models": used,
    })


def stage_surfaces(server, dayzmake, project):
    relative = Path("DZ/data/data/penetration")
    result = []
    with TemporaryDirectory(prefix="berlin-stock-surfaces-") as temporary:
        scratch = Path(temporary)
        subprocess.run([dayzmake, "unpack", "--use-prefix", "--only", "data/penetration/*.bisurf",
                        server / "addons/dz.pbo", scratch], check=True)
        sources = sorted((scratch / relative).glob("*.bisurf"))
        require(sources, "No stock penetration surfaces in dz.pbo")
        for source in sources:
            path = relative / source.name
            destination = project / path
            require(destination.resolve().is_relative_to(project.resolve()), f"Linked compiler surface: {path}")
            if destination.exists():
                require(digest(destination) == digest(source), f"Changed stock surface: {path}")
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                copyfile(source, destination)
            result.append(path)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("wrp", "server", "dayzmake", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    parser.add_argument("--project", type=Path, help="Also stage the original penetration surface files")
    args = parser.parse_args()
    prepare(args.wrp, args.server, args.dayzmake, args.output)
    if args.project is not None:
        stage_surfaces(args.server, args.dayzmake, args.project)


if __name__ == "__main__":
    main()
