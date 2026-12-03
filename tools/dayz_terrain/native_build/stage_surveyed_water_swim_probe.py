#!/usr/bin/env python3
"""Prepare an isolated native swim mission for the exact signed surveyed-water world."""

import argparse
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from bind_reviewed_city_mission import verified_terrain_archive
from package_catalog import TERRAIN, read_json, require_new, write_json
from verify_city_wrp import digest, require


def vector(values):
    require(len(values) == 3 and all(math.isfinite(value) for value in values)
            and all(0 <= values[index] < 49152 for index in (0, 2)), "Invalid water probe position")
    return "Vector(" + ", ".join(f"{value:.4f}" for value in values) + ")"


def stage(args):
    require_new(args.output)
    require(args.output.name.endswith(".berlinfull"), "Use a fresh mission directory ending in .berlinfull")
    package_file = args.package / "package-proof.json"
    package, world, plan = (read_json(path) for path in (package_file, args.world_proof, args.plan))
    require(plan["format"] == "berlin-surveyed-water-swim-plan-1"
            and plan["waterWorldProofSha256"] == digest(args.world_proof) == package["waterWorldProofSha256"]
            and plan["editableWrpSha256"] == world["editableWrpSha256"]
            and package["surveyedWaterModelsSha256"] == world["modelAssetsSha256"],
            "The routes must match the exact compiled and signed water world")
    terrain_sha = verified_terrain_archive(args.package, package, args.dayzmake)
    source = args.probe.read_text(encoding="utf-8")
    require(source.count("class BerlinSwimProbe") == 1 and "void main(" not in source,
            "Expected the standalone Riffy swim probe class")

    branches = []
    for row in plan["cases"]:
        if row["status"] != "reviewed_geometric_swim_route":
            continue
        label = row["reach"]
        require(re.fullmatch(r"[a-z0-9_]+", label), "Invalid swim route label")
        bank, deep = (vector(row[field]) for field in ("bankDayzXYZ", "targetDayzXYZ"))
        branches.append(f'        case {len(branches)}: BerlinSurveyedSwimActive.Begin("{label}", {bank}, {deep}); break;')
    require(branches, "The signed world does not have a reviewed swim route")
    text = source + f'''
ref BerlinSwimProbe BerlinSurveyedSwimActive;
int BerlinSurveyedSwimIndex;

void BerlinSurveyedSwimNext()
{{
    if (BerlinSurveyedSwimActive && !BerlinSurveyedSwimActive.m_Finished)
        return;
    if (BerlinSurveyedSwimIndex == {len(branches)})
    {{
        g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).Remove(BerlinSurveyedSwimNext);
        Print("[Berlin Surveyed Swim] result=PROBE_DONE");
        return;
    }}
    BerlinSurveyedSwimActive = new BerlinSwimProbe();
    switch (BerlinSurveyedSwimIndex)
    {{
{chr(10).join(branches)}
    }}
    BerlinSurveyedSwimIndex++;
}}

void main()
{{
    string name = g_Game.GetWorldName();
    name.ToLower();
    World world = g_Game.GetWorld();
    if (!world || name != "berlinfull" || world.GetWorldSize() != 49152)
    {{
        Print("[Berlin Surveyed Swim] result=WRONG_WORLD");
        return;
    }}
    Print("[Berlin Surveyed Swim] world=berlinfull terrain_sha256={terrain_sha} cases={len(branches)}");
    g_Game.GetCallQueue(CALL_CATEGORY_GAMEPLAY).CallLater(BerlinSurveyedSwimNext, 500, true);
}}

Mission CreateCustomMission(string path)
{{
    return new MissionServer();
}}
'''
    with TemporaryDirectory(prefix=".berlin-surveyed-swim-", dir=args.output.parent) as temp:
        mission = Path(temp) / args.output.name
        mission.mkdir()
        init = mission / "init.c"
        init.write_text(text, encoding="utf-8")
        write_json(mission / "swim-probe-input-proof.json", {
            "format": "berlin-surveyed-water-swim-probe-1", "mission": args.output.name,
            "terrainArchiveSha256": terrain_sha, "compiledWrpSha256": package["wrp_sha256"],
            "modelArchivesSha256": {name: checksum for name, checksum in package["archives_sha256"].items()
                                    if name != TERRAIN},
            "routePlanSha256": digest(args.plan), "packageProofSha256": digest(package_file),
            "initSha256": digest(init), "stagedRoutes": len(branches), "nativeGameRun": False,
        })
        require_new(args.output)
        mission.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("package", "world-proof", "plan", "probe", "dayzmake", "output"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    stage(parser.parse_args())


if __name__ == "__main__":
    main()
