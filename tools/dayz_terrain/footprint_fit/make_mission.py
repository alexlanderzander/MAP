#!/usr/bin/env python3
"""Update a Berlin mission's loot groups for a fitted WRP.

- drops loot groups of removed stand-in houses (their buildings no longer exist),
- adds one group per new stock building that has a vanilla loot prototype,
- merges the missing vanilla prototypes into the mission's mapgroupproto.xml.

Usage: make_mission.py OLD_WRP NEW_WRP WORLD_CLASSES.cpp VANILLA_MISSION MISSION_IN MISSION_OUT
"""

import math
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from fit import STAND_INS, read_wrp  # noqa: E402

GROUP = re.compile(r'^\s*<group name="([^"]+)" pos="([^"]+)"[^\n]*/>\s*$', re.M)
PROTO = re.compile(r'(\t*<group name="([^"]+)"[^>]*>.*?</group>\n)', re.S)


def main():
    old_wrp, new_wrp, classes, vanilla, mission_in, mission_out = map(Path, sys.argv[1:7])
    shutil.copytree(mission_in, mission_out)
    model_class = {m.lower().replace("/", "\\").lstrip("\\"): c for c, m in
                   re.findall(r'^    class (\w+)[^{\n]*\{[^}]*?model = "([^"]+)";', classes.read_text(), re.M | re.S)}

    _, _, _, old_objs, _ = read_wrp(old_wrp)
    old_positions = {(round(v[9], 1), round(v[11], 1)) for v, m in old_objs if m.lower() in STAND_INS}
    _, _, _, new_objs, _ = read_wrp(new_wrp)
    kept_standins = {(round(v[9], 1), round(v[11], 1)) for v, m in new_objs if m.lower() in STAND_INS}
    removed = old_positions - kept_standins
    old_max = max(v[12] for v, _ in old_objs)

    vanilla_proto = (vanilla / "mapgroupproto.xml").read_text()
    vproto = {name: block for block, name in PROTO.findall(vanilla_proto)}
    proto_path = mission_out / "mapgroupproto.xml"
    proto = proto_path.read_text()
    have = {name for _, name in PROTO.findall(proto)}

    pos_path = mission_out / "mapgrouppos.xml"
    lines = pos_path.read_text().splitlines(keepends=True)
    kept, dropped = [], 0
    for line in lines:
        m = GROUP.match(line)
        if m:
            x, _, z = map(float, m.group(2).split())
            if (round(x, 1), round(z, 1)) in removed:
                dropped += 1
                continue
        kept.append(line)
    added, used_classes, no_proto = [], set(), set()
    for v, model in new_objs:
        if v[12] <= old_max:
            continue
        cls = model_class.get(model.lower())
        if cls is None or (cls not in have and cls not in vproto):
            no_proto.add(cls or model)
            continue
        yaw = math.degrees(math.atan2(v[6], v[0])) % 360
        added.append(f'    <group name="{cls}" pos="{v[9]:.6f} {v[10]:.6f} {v[11]:.6f}" rpy="-0.000000 0.000000 {yaw:.6f}" a="{90 - yaw:.6f}" />\n')
        used_classes.add(cls)
    close = max(i for i, l in enumerate(kept) if "</map>" in l)
    kept[close:close] = added
    pos_path.write_text("".join(kept))

    merge = [vproto[c] for c in sorted(used_classes) if c not in have]
    end = proto.rindex("</prototype>")
    proto_path.write_text(proto[:end] + "".join(merge) + proto[end:])
    print(f"loot groups: dropped {dropped} stand-in groups, added {len(added)} for new buildings; "
          f"merged {len(merge)} vanilla prototypes; buildings without a vanilla loot prototype: {len(no_proto)} classes")


if __name__ == "__main__":
    main()
