#!/usr/bin/env python3
"""Add the stock DayZ house classes that a new Berlin WRP references to an existing world-compiler config.

Keeps every class already in the config (bridges, roads, earlier stock houses) and appends the
CfgVehicles definitions of newly referenced dz\\structures and dz\\structures_bliss models.

Usage: add_stock_classes.py WRP SERVER_DIR DAYZMAKE CONFIG_IN CONFIG_OUT
"""

import re
import sys
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_build"))
from prepare_stock_world_classes import MODEL, class_rows  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
from fit import read_wrp  # noqa: E402

STOCK = re.compile(r"dz/(structures(?:_bliss)?)/([a-z_]+)/[a-z0-9_/]+\.p3d")


def canonical(path):
    return path.lower().replace("\\", "/").lstrip("/")


def main():
    wrp, server, dayzmake, config_in, config_out = sys.argv[1:6]
    server = Path(server)
    existing = Path(config_in).read_text(encoding="utf-8")
    have = {canonical(m) for m in re.findall(r'model = "([^"\n]+)";', existing)}
    _, _, _, objects, _ = read_wrp(Path(wrp))
    wanted = defaultdict(set)
    for _, model in objects:
        m = STOCK.fullmatch(canonical(model))
        if m and canonical(model) not in have:
            suffix = "_bliss" if m[1].endswith("_bliss") else ""
            wanted[f"structures_{m[2]}{suffix}.pbo"].add(canonical(model))
    added, missing = [], set().union(*wanted.values()) if wanted else set()
    defined = set(re.findall(r"^    class (\w+)", existing, re.MULTILINE))
    with TemporaryDirectory(prefix="berlin-add-classes-") as tmp:
        all_rows = {}
        for archive in sorted({a for a in wanted} | {a.replace("_bliss", "") for a in wanted}):
            if (server / "addons" / archive).exists():
                rows, _ = class_rows(dayzmake, server, archive, Path(tmp))
                all_rows.update(rows)

        def add(name):
            """Add a class and, first, any Land_ parent it inherits from that is not defined yet."""
            if name in defined or name not in all_rows:
                return name in defined
            parent, _, text = all_rows[name]
            if parent and parent not in defined and parent.lower().startswith("land_") and not add(parent):
                return False
            added.append(text)
            defined.add(name)
            return True

        for name, (parent, body, text) in all_rows.items():
            mv = MODEL.search(body)
            if not name.lower().startswith("land_") or mv is None:
                continue
            model = canonical(mv[1])
            if model in missing and add(name):
                missing.discard(model)
    out = existing.rstrip()
    assert out.endswith("};"), "unexpected config ending"
    out = out[:-2] + "".join(added) + "};\n"
    Path(config_out).write_text(out, encoding="utf-8")
    print(f"added {sum(1 for a in added if a.lstrip().startswith('class Land_'))} classes; still missing: {sorted(missing)}")


if __name__ == "__main__":
    main()
