#!/usr/bin/env python3
"""Package a physically verified Havel world, then stage isolated offline loot diagnostics."""

import argparse
from pathlib import Path
import re
import subprocess
from time import sleep

from assemble_staged_city_world import compiler_inputs, verify_compiler
from city_shards import digest
from package_catalog import ROOT, BuildError, read_json, require_new, write_json


WORLD_PROOF = Path("dependency-artifacts/verified-world.json")
EDITABLE = Path("project") / ROOT / "berlinfull.wrp"
NATIVE = Path("output/berlinfull.wrp")
MISSION = Path("mpmissions/berlinSurvival.berlinfull")
PHYSICAL = re.compile(
    r"(\d+) native elevations, (\d+) material cells, (\d+) ordered terrain materials, "
    r"(\d+) object IDs/transforms and (\d+) indexed model paths match the source WRP"
)
ORIGINAL_READY = "berlin-havel-24-signed-city-whole-world-compiler-ready-1"
ADDITIVE_READY = "berlin-havel-additive-signed-city-whole-world-compiler-ready-1"


def require(condition, note):
    if not condition:
        raise BuildError(note)


def distinct_ids(buildings, slots_field):
    models, points = set(), set()
    for building in buildings:
        require(building["id"] not in models, f"Repeated loot building {building['id']}")
        models.add(building["id"])
        slots = building["interior"]["lootSlots"] if slots_field == "source" else building["points"]
        for point in slots:
            require(point["id"] not in points, f"Repeated loot point {point['id']}")
            points.add(point["id"])
    return models, points


def scope(config):
    build, ready, world_dir = (Path(config[key]) for key in ("build", "ready", "world"))
    asset_base, placements = (Path(config[key]) for key in ("assetBase", "placements"))
    source = world_dir / "verified-world.json"
    world, stage = read_json(source), read_json(ready)
    requested_tiles = config.get("expectedTiles", 24)
    requested_groups = config.get("expectedIndexGroups", 9)
    expected_format = ORIGINAL_READY if (requested_tiles, requested_groups) == (24, 9) else ADDITIVE_READY
    require(stage["format"] == expected_format
            and Path(stage["stageDirectory"]) == build and stage["emptyOutputVerified"] and not stage["nativeCompilerRun"]
            and stage["signedTiles"] == requested_tiles
            and len(stage["worldModelIndexSha256s"]) == len(world["signedTileIndexes"]) == requested_groups
            and [group["index"]["sha256"] for group in world["signedTileIndexes"]] == stage["worldModelIndexSha256s"]
            and stage["compilerInputsSha256"] == digest(build / "inputs.sha256")
            and stage["stagedWorldProofSha256"] == digest(source) == digest(build / WORLD_PROOF)
            and stage["editableWrpSha256"] == world["editableWrpSha256"]
            and stage["worldModelIndexSha256s"] == world["modelIndexSha256s"]
            and world["previousAssetBaseProofSha256"] == digest(asset_base / "proof.json")
            and stage["compilerSeedProofSha256"] == digest(asset_base / "compiler-seed-proof.json")
            and stage["compilerSeedInputsSha256"] == digest(asset_base / "compiler-seed/inputs.sha256"),
            "The sealed package inputs do not describe the exact approved Havel world and native asset base")
    if stage["format"] == ADDITIVE_READY:
        predecessor_acceptance = Path(config["previousPackageAcceptance"])
        predecessor_proof = predecessor_acceptance.with_name("package") / "package-proof.json"
        previous = read_json(predecessor_acceptance)
        provenance = stage["authenticatedPreviousPackage"]
        require(stage["expectedAddedTileModelCounts"] == config["expectedAddedTileModelCounts"]
                and stage["authenticatedPreviousEditableWrpSha256"] == world["sourceWrpSha256"]
                and stage["authenticatedPreviousInputsSha256"] == stage["previousCompilerInputsSha256"]
                and previous["readyProofSha256"] == stage["authenticatedPreviousReadyProofSha256"]
                and provenance["packageAcceptanceProofSha256"] == digest(predecessor_acceptance)
                and provenance["packageProofSha256"] == previous["packageProofSha256"] == digest(predecessor_proof),
                "The additional signed tiles do not derive from the approved previous offline package")
    world_indexes = build / "dependency-artifacts/by-index"
    expected_archives = {"berlinfull.pbo": None}
    public = Path(config["publicKey"])
    importer_help = subprocess.run([config["importer"]], capture_output=True, text=True, check=False)
    help_text = importer_help.stdout + importer_help.stderr
    require(any("check-bake" in line and "--physical" in line for line in help_text.splitlines())
            and "loot-probe-plan" in help_text, "The supplied native reader cannot check both physical geometry and loot")
    template = Path(config["runtimeTemplate"])
    deploy = Path(config["riffyDeploy"])
    require((template / "mission.txt").read_text(encoding="utf-8").strip() == MISSION.name
            and (template / "@riffysurvivors/meta.cpp").is_file()
            and (template / MISSION / "init.c").is_file()
            and (Path(config["stockMission"]) / "mapgroupproto.xml").is_file()
            and all((deploy / name).is_file()
                    for name in ("prepare-loot-survey-set.py", "stage-survey-structures.sh", "stage-baked-pond.sh")),
            "The isolated existing DayZ and Riffy diagnostic inputs are incomplete")
    signed_model_count = 0
    for group in world["signedTileIndexes"]:
        here = world_indexes / group["index"]["sha256"]
        require(digest(here / public.name) == digest(public)
                and digest(here / "city-model-index.json") == group["index"]["sha256"]
                and digest(here / "proof.json") == group["signedShardProof"]["sha256"],
                "Staged signing key or exact signed city-index receipt changed")
        for tile, record in group["tiles"].items():
            archive = f"berlin_city_{tile}.pbo"
            require(archive not in expected_archives, f"Repeated authenticated city archive: {archive}")
            expected_archives[archive] = record["archiveSha256"]
            signed_model_count += record["models"]
    require(len(expected_archives) == stage["signedTiles"] + 1, "The sealed city archive inventory changed")

    extension = placements / "source-extension-proof.json"
    batches = placements / "placement-batches.json"
    loot, manifest = read_json(extension), read_json(batches)
    require(loot["format"] == "berlin-descendant-loot-source-batch-proof-1"
            and loot["editableWrpSha256"] == stage["editableWrpSha256"]
            and loot["signedModelIndexSha256s"] == stage["worldModelIndexSha256s"]
            and loot["batchManifestSha256"] == digest(batches)
            and loot["batches"] == manifest["batches"]
            and loot["exactSignedCityModelCount"] == signed_model_count
            and (loot["buildingCount"], loot["floorPointCount"]) == (manifest["buildings"], manifest["floorPoints"]),
            "Loot source batches and counts disagree with the exact editable Havel source")
    expected, all_buildings, all_slots = {}, set(), set()
    for entry in manifest["batches"]:
        name = entry["placements"]
        path = placements / name
        require(re.fullmatch(r"placements-[0-9]{4}\.json", name) and name not in expected
                and digest(path) == entry["sha256"], f"Changed or unsafe loot placement path: {name}")
        rows = read_json(path)
        require(rows["world"] == "berlinfull", f"Wrong loot placement world: {name}")
        buildings, slots = distinct_ids(rows["buildings"], "source")
        require((len(buildings), len(slots)) == (entry["buildings"], entry["floorPoints"])
                and buildings.isdisjoint(all_buildings) and slots.isdisjoint(all_slots),
                f"Duplicate or missing loot source IDs in {name}")
        all_buildings.update(buildings)
        all_slots.update(slots)
        expected[name] = (buildings, slots)
    require(expected and (len(all_buildings), len(all_slots)) == (manifest["buildings"], manifest["floorPoints"]),
            "Loot source totals do not match the reviewed manifest")
    if "expectedLoot" in config:
        counts = {"batches": len(expected), "buildings": len(all_buildings), "floorPoints": len(all_slots)}
        require(counts == config["expectedLoot"], "Loot sources differ from the requested signed diagnostic scope")
    return stage, expected_archives, expected


def unit_busy(unit):
    if not unit:
        return False
    result = subprocess.run(["systemctl", "--user", "show", "-p", "ActiveState", "--value", unit],
                            capture_output=True, text=True, check=True)
    state = result.stdout.strip()
    busy = {"active", "activating", "deactivating", "reloading"}
    require(state in busy | {"inactive", "failed"}, f"Cannot determine native unit state: {unit}")
    return state in busy


def native_status(build):
    if not (build / "binarize-direct.exit").exists():
        return None
    status = (build / "binarize-direct.exit").read_text(encoding="ascii").strip()
    require(status in {"0", "247"}, f"Native compiler did not finish in an accepted state: {build}")
    require((build / "output.sha256").is_file(), f"The finished native compile has no sealed output: {build}")
    marks = list(build.glob("binarize-native.*"))
    require(len(marks) == 1 and marks[0].read_bytes() == b"0\r\n",
            f"No actual Windows compiler exit 0 marker: {build}")
    return int(status)


def reserve_gate(config, primary, ready):
    sealed = Path(config["reserveProof"])
    reserve = Path(config["reserveBuild"])
    proof = read_json(sealed)
    require(proof["format"] == "berlin-reflink-native-recovery-input-1"
            and proof["sourceWholeWorldReadyReceiptSha256"] == digest(Path(config["ready"]))
            and proof["activeFrozenInputsSha256"] == ready["compilerInputsSha256"]
            and proof["recoveryInputsSha256"] == digest(reserve / "inputs.sha256")
            and proof["editableWrpSha256"] == ready["editableWrpSha256"]
            and proof["verifiedWorldProofSha256"] == ready["stagedWorldProofSha256"]
            and proof["cityModelIndexSha256s"] == ready["worldModelIndexSha256s"]
            and proof["independentInputFileCount"] == ready["pinnedInputCount"]
            and primary != reserve and compiler_inputs(primary) == compiler_inputs(reserve),
            "The optional reserve does not authenticate the exact same independent Havel compiler inputs")
    return reserve


def physical(config, build, ready, status):
    native_sha = verify_compiler(build, build / NATIVE, confirm_native_exit=(status == 247))
    require(digest(build / EDITABLE) == ready["editableWrpSha256"], "Staged editable WRP changed before physical readback")
    matches = subprocess.check_output(
        [config["importer"], "check-bake", build / EDITABLE, build / NATIVE, "--physical"], text=True,
    ).strip()
    verified = PHYSICAL.fullmatch(matches)
    require(verified is not None and int(verified.group(4)) == ready["editableObjectCount"],
            "Missing physical OPRW equality with the exact approved Havel source")
    return {"build": str(build), "protonExit": status, "windowsCompilerExit": 0,
            "bakedWrpSha256": native_sha, "physicalReadback": matches}


def wait_for_native(config, ready, wait):
    primary = Path(config["build"])

    def observe(build, unit, note):
        announced = False
        while True:
            busy = unit_busy(unit)
            status = None if busy else native_status(build)
            if status is not None:
                return status
            if unit and not busy:
                failed = subprocess.run(["systemctl", "--user", "is-failed", "--quiet", unit], check=False)
                require(failed.returncode in {1, 3, 4}, f"The native job failed before publishing a compiler receipt: {unit}")
            if not wait:
                raise BuildError(note)
            if not announced:
                print(note, flush=True)
                announced = True
            sleep(12)

    main_status = observe(primary, config.get("primaryUnit"),
                          "Waiting for the first native Windows status and sealed WRP output.")
    if main_status == 0:
        return primary, main_status, None, None
    reserve = Path(config["reserveBuild"])
    other_status = observe(reserve, config.get("reserveUnit"),
                           "Waiting for an independently compiled reserve after Proton exit 247.")
    reserve = reserve_gate(config, primary, ready)
    require(not (primary / NATIVE).samefile(reserve / NATIVE), "The two completed native WRPs share one file")
    return primary, main_status, reserve, other_status


def stage_loot(config, package, output, ready, expected):
    deploy, template = (Path(config[key]) for key in ("riffyDeploy", "runtimeTemplate"))
    build = Path(config["build"])
    stages = output / "loot-diagnostics"
    subprocess.run(
        ["python3", "-B", deploy / "prepare-loot-survey-set.py", "--world", config["world"], "--package", package,
         "--indexes", build / "dependency-artifacts/by-index", "--placements", config["placements"],
         "--stock-mission", config["stockMission"], "--output", stages], check=True,
    )
    subprocess.run([config["importer"], "loot-probe-plan", stages / "input.json", stages / "plans"], check=True)
    archive_receipt = read_json(package / "package-proof.json")
    archives = archive_receipt["archives_sha256"]
    models = {name: checksum for name, checksum in archives.items() if name != "berlinfull.pbo"}
    plans = {path.name: path for path in (stages / "plans").glob("*.json")}
    require(plans.keys() == expected.keys(), "Native loot planner changed the batch inventory")
    evidence = {}
    for name in sorted(plans):
        path = plans[name]
        plan = read_json(path)
        buildings, points = distinct_ids(plan["buildings"], "native")
        require((buildings, points) == expected[name]
                and plan["terrainSha256"] == archives["berlinfull.pbo"]
                and plan["bakedWrpSha256"] == archive_receipt["wrp_sha256"]
                and plan["sourceWrpSha256"] == ready["editableWrpSha256"]
                and plan["modelPbos"] == models,
                f"Native loot plan does not match the approved source IDs, WRP and signed PBOs: {name}")
        runtime = stages / f"runtime-{path.stem}"
        subprocess.run(["bash", deploy / "stage-survey-structures.sh", template, package / "release/@BerlinFull",
                        template / "@riffysurvivors", runtime, config["dayzmake"], config["importer"],
                        "--batch", path], check=True)
        subprocess.run(["sha256sum", "--strict", "--quiet", "--check", "signed-content.sha256"], cwd=runtime, check=True)
        require(digest(runtime / MISSION / "berlin-survey-loot-plan.json") == digest(path)
                and not (runtime / "profiles/berlin-survey-loot-results.json").exists()
                and not any((runtime / MISSION).glob("storage_*")),
                f"The isolated loot runtime already contains generated data or a changed plan: {name}")
        evidence[path.stem] = {"buildings": len(buildings), "points": len(points), "planSha256": digest(path),
                               "stagedSignedContentSha256": digest(runtime / "signed-content.sha256")}
    write_json(stages / "offline-stage-proof.json", {
        "format": f"berlin-havel-{ready['signedTiles']}-loot-diagnostics-offline-stage-1",
        "editableWrpSha256": ready["editableWrpSha256"],
        "bakedWrpSha256": archive_receipt["wrp_sha256"], "terrainPboSha256": archives["berlinfull.pbo"],
        "packageProofSha256": digest(package / "package-proof.json"),
        "sourceExtensionProofSha256": digest(Path(config["placements"]) / "source-extension-proof.json"),
        "buildings": sum(row["buildings"] for row in evidence.values()),
        "floorPoints": sum(row["points"] for row in evidence.values()),
        "riffyDiagnosticScriptSha256": {name: digest(deploy / name) for name in
                                        ("prepare-loot-survey-set.py", "stage-survey-structures.sh",
                                         "stage-baked-pond.sh", "BerlinSurveyLootBatch.c")},
        "batches": evidence, "nativeGameServerRun": False,
    })
    print(stages / "offline-stage-proof.json")


def run(config, wait):
    ready, archives, expected = scope(config)
    if not config.get("output"):
        raise BuildError("Set a new output directory for the offline acceptance run")
    output = Path(config["output"])
    require_new(output)
    primary, status, reserve, reserve_status = wait_for_native(config, ready, wait)
    first = physical(config, primary, ready, status)
    second = physical(config, reserve, ready, reserve_status) if reserve else None
    if second is not None:
        require(second["physicalReadback"] == first["physicalReadback"], "The two native world attempts disagree physically")
    output.mkdir()
    build = reserve if reserve_status == 0 else primary
    chosen = second if reserve_status == 0 else first
    package = output / "package"
    package_cmd = [
        "python3", "-B", Path(__file__).with_name("assemble_staged_city_world.py"), build,
        Path(config["assetBase"]) / "terrain-assets", package, "--importer", config["importer"],
        "--dayzmake", config["dayzmake"], "--public-key", config["publicKey"],
        "--private-key", config["privateKey"], "--mod", config["mod"],
    ]
    if reserve_status == 247:
        package_cmd.extend(("--confirm-native-finish", reserve))
    subprocess.run(package_cmd, check=True)
    accepted = read_json(package / "package-proof.json")
    actual_archives = accepted["archives_sha256"]
    require(actual_archives.keys() == archives.keys()
            and all(actual_archives[name] == sha for name, sha in archives.items() if sha is not None)
            and accepted["wrp_sha256"] == chosen["bakedWrpSha256"],
            "The resulting signed install does not match the physically verified Havel WRP and city archive set")
    write_json(output / "package-acceptance-proof.json", {
        "format": f"berlin-havel-{ready['signedTiles']}-offline-package-acceptance-1",
        "readyProofSha256": digest(Path(config["ready"])),
        "primaryNative": first, "independentReserveNative": second,
        "packageProofSha256": digest(package / "package-proof.json"),
        "signedArchiveCount": len(archives), "nativeCompilerLaunchedByThisTool": False,
        "gameServerRun": False,
    })
    stage_loot(config, package, output, ready, expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--check-inputs", action="store_true", help="Verify existing sources without waiting or creating output")
    parser.add_argument("--wait", action="store_true", help="Wait for authenticated compiler receipts without launching anything")
    args = parser.parse_args()
    try:
        config = read_json(args.config)
        if args.check_inputs:
            ready, archives, batches = scope(config)
            print(f"Verified the {ready['signedTiles']}-tile Havel inputs, {len(archives)} expected PBOs "
                  f"and {len(batches)} reviewed loot batches without compiling or staging a game.")
        else:
            run(config, args.wait)
    except (BuildError, ValueError, OSError, TypeError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Havel offline acceptance: {error}\n")


if __name__ == "__main__":
    main()
