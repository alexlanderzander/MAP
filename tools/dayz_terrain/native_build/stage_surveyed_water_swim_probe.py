#!/usr/bin/env python3
"""Prepare an isolated native swim mission for the exact signed surveyed-water world."""

import argparse
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from bind_reviewed_city_mission import verified_terrain_archive
from package_catalog import TERRAIN, require_new, write_json
from verify_city_wrp import digest, require

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_water"))
from verify_surveyed_water_swim import MAX_INIT_BYTES, read_document, retained_window_binding, reviewed_routes


def vector(values):
    return "Vector(" + ", ".join(f"{value:.4f}" for value in values) + ")"


def combined_binding(path, package, world_hash, world):
    expected = package.get("combinedPlacementProofSha256")
    if expected is None:
        require(path is None, "A water-only package does not have a combined placement proof")
        return {}
    require(path is not None, "The combined city and Wannsee package requires its exact placement proof")
    combined, checksum = read_document(path)
    require(combined["format"] == "berlin-combined-city-wannsee-editable-world-1"
            and checksum == expected and combined["waterPlacementProofSha256"] == world_hash
            and combined["inheritedTerrainAndCityPlacementBytesIdentical"] is True
            and combined["editableWrpSha256"] == package["editableWrpSha256"]
            and combined["appendedWannseeObjects"].keys() == world["modelAssetsSha256"].keys(),
            "The staged swim uses exactly the reviewed water geometry on the combined signed world")
    return {"combinedPlacementProofSha256": checksum, "editableCombinedWrpSha256": combined["editableWrpSha256"]}


def stage(args):
    require_new(args.output)
    package_file = args.package / "package-proof.json"
    package, package_hash = read_document(package_file)
    world, world_hash = read_document(args.world_proof)
    plan, plan_hash = read_document(args.plan)
    routes = reviewed_routes(plan, args.output.name)
    if "retainedReviewedWaterModels" in plan:
        require("nativeReviewedWaterModels" not in plan, "A swim plan cannot mix water proof modes")
        combined = retained_window_binding(package, package_hash, plan, world, world_hash)
    elif "nativeReviewedWaterModels" in plan:
        require(plan["waterWorldProofSha256"] == world_hash
                and plan["editableWrpSha256"] == world["editableWrpSha256"] == package["editableWrpSha256"]
                and world["releaseApproval"] is False and package["releaseApproval"] is False
                and plan["nativeReviewedWaterModels"] == sorted(package["surveyedWaterModelsSha256"]),
                "The extended water routes must match the exact signed successor and surveyed pond meshes")
        combined = {"extendedSwimTargets": True, "editableSwimWorldSha256": world["editableWrpSha256"]}
    else:
        require(plan["waterWorldProofSha256"] == world_hash == package["waterWorldProofSha256"]
                and plan["editableWrpSha256"] == world["editableWrpSha256"]
                and package["surveyedWaterModelsSha256"] == world["modelAssetsSha256"],
                "The routes must match the exact compiled and signed water world")
        combined = combined_binding(getattr(args, "combined_world_proof", None), package, world_hash, world)
    terrain_sha = verified_terrain_archive(args.package, package, args.dayzmake)
    source = args.probe.read_text(encoding="utf-8")
    require(source.count("class BerlinSwimProbe") == 1 and "void main(" not in source,
            "Expected the standalone Riffy swim probe class")

    branches = []
    for row in routes:
        label = row["reach"]
        bank, deep = (vector(row[field]) for field in ("bankDayzXYZ", "targetDayzXYZ"))
        extended = ", true" if combined.get("extendedSwimTargets") or combined.get("reviewedTargetSwim") else ""
        branches.append(f'        case {len(branches)}: BerlinSurveyedSwimActive.Begin("{label}", {bank}, {deep}{extended}); break;')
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
    init_bytes = text.encode("utf-8")
    require(len(init_bytes) <= MAX_INIT_BYTES, "The staged swim mission exceeds the verifier's input limit")
    with TemporaryDirectory(prefix=".berlin-surveyed-swim-", dir=args.output.parent) as temp:
        mission = Path(temp) / args.output.name
        mission.mkdir()
        init = mission / "init.c"
        init.write_bytes(init_bytes)
        write_json(mission / "swim-probe-input-proof.json", {
            "format": "berlin-surveyed-water-swim-probe-1", "mission": args.output.name,
            "terrainArchiveSha256": terrain_sha, "compiledWrpSha256": package["wrp_sha256"],
            "modelArchivesSha256": {name: checksum for name, checksum in package["archives_sha256"].items()
                                    if name != TERRAIN},
            "routePlanSha256": plan_hash, "packageProofSha256": package_hash,
            "initSha256": digest(init), "stagedRoutes": len(routes),
            "reviewedRouteIds": [row["reach"] for row in routes], "nativeGameRun": False,
            **combined,
        })
        require_new(args.output)
        mission.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("package", "world-proof", "plan", "probe", "dayzmake", "output"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--combined-world-proof", type=lambda value: Path(value).resolve())
    stage(parser.parse_args())


if __name__ == "__main__":
    main()
