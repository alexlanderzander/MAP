#!/usr/bin/env python3
"""Seal additive Havel compiler inputs against an authenticated prior world snapshot."""

import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from package_catalog import CITY_TILE, BuildError, read_json, require_new, write_json
from verify_city_wrp import digest, require
from verify_havel_signed_city_stage import MODELS, WORLD_PROOF, WRP, verify


READY_FORMATS = {
    "berlin-havel-24-signed-city-whole-world-compiler-ready-1",
    "berlin-havel-additive-signed-city-whole-world-compiler-ready-1",
}


def expected_tile(text):
    name, separator, count = text.partition("=")
    if not separator or not CITY_TILE.fullmatch(name) or not count.isdecimal() or int(count) == 0:
        raise argparse.ArgumentTypeError("Use lod2_EEE_NNNN=MODEL_COUNT for each approved addition")
    return name, int(count)


def check_parent_package(args, prior, ready):
    acceptance = read_json(args.previous_package_acceptance)
    package = args.previous_package_acceptance.with_name("package") / "package-proof.json"
    proof = read_json(package)
    require(acceptance["readyProofSha256"] == digest(args.previous_ready)
            and acceptance["packageProofSha256"] == digest(package)
            and Path(acceptance["primaryNative"]["build"]) == args.previous,
            "The prior accepted package is not tied to the exact predecessor inputs")
    attempts = [item for item in (acceptance["primaryNative"], acceptance["independentReserveNative"]) if item is not None]
    require(any(item["bakedWrpSha256"] == proof["wrp_sha256"] for item in attempts)
            and all(item["windowsCompilerExit"] == 0 for item in attempts)
            and len({item["physicalReadback"] for item in attempts}) == 1
            and acceptance["signedArchiveCount"] == ready["signedTiles"] + 1,
            "The prior package lacks authenticated native completion and physical equivalence")
    signed_archives = {f"berlin_city_{tile}.pbo": evidence["archiveSha256"]
                       for group in prior["signedTileIndexes"] for tile, evidence in group["tiles"].items()}
    actual = proof["archives_sha256"]
    require(actual.keys() == signed_archives.keys() | {"berlinfull.pbo"}
            and all(actual[name] == value for name, value in signed_archives.items()),
            "The prior package did not carry the existing city shards exactly")
    return {"packageAcceptanceProofSha256": digest(args.previous_package_acceptance),
            "packageProofSha256": digest(package)}


def preflight(args):
    ready = read_json(args.previous_ready)
    prior = read_json(args.previous / WORLD_PROOF)
    next_proof = args.source / "verified-world.json"
    world = read_json(next_proof)
    require(ready["format"] in READY_FORMATS
            and Path(ready["stageDirectory"]) == args.previous
            and ready["compilerInputsSha256"] == digest(args.previous / "inputs.sha256")
            and ready["stagedWorldProofSha256"] == digest(args.previous / WORLD_PROOF)
            and ready["editableWrpSha256"] == prior["editableWrpSha256"] == digest(args.previous / WRP)
            and ready["worldModelIndexSha256s"] == prior["modelIndexSha256s"]
            and ready["emptyOutputVerified"] and not ready["nativeCompilerRun"],
            "Use the authenticated prior ready receipt to compare inherited compiler input pins")
    require(world["format"] == "berlin-havel-additive-signed-city-world-1"
            and world["previousWorldProofSha256"] == ready["stagedWorldProofSha256"]
            and world["sourceWrpSha256"] == ready["editableWrpSha256"]
            and world["terrainAndMaterialPrefixSha256"] == ready["editableTerrainAndMaterialPrefixSha256"]
            and world["previousAssetSeedInputsSha256"] == ready["compilerSeedInputsSha256"]
            and digest(args.asset_base / "compiler-seed/inputs.sha256") == ready["compilerSeedInputsSha256"]
            and digest(args.asset_base / "compiler-seed-proof.json") == ready["compilerSeedProofSha256"],
            "The additive city sources must retain the predecessor's exact terrain and native asset seed")
    terrain_file = args.source / "terrain-equivalence-proof.json"
    terrain = read_json(terrain_file)
    require(world["scopedTerrainEquivalenceSha256"] == digest(terrain_file)
            and terrain["terrainAndMaterialsByteIdenticalToHavelSource"]
            and terrain["sourceWrpSha256"] == ready["editableWrpSha256"]
            and terrain["editableWrpSha256"] == world["editableWrpSha256"]
            and terrain["terrainAndMaterialPrefixSha256"] == ready["editableTerrainAndMaterialPrefixSha256"],
            "The additive city world does not have a fresh, exact unchanged-terrain receipt")

    before, after = prior["signedTileIndexes"], world["signedTileIndexes"]
    require(after[:len(before)] == before and after[len(before):], "The prior signed groups changed")
    added = {tile: row["models"] for group in after[len(before):] for tile, row in group["tiles"].items()}
    expected = dict(args.expected_tile)
    require(len(expected) == len(args.expected_tile) and added == expected
            and sum(len(group["tiles"]) for group in after) == ready["signedTiles"] + len(expected),
            "The selected additive tiles do not match the requested signed model counts")
    results = {
        "authenticatedPreviousReadyProofSha256": digest(args.previous_ready),
        "authenticatedPreviousEditableWrpSha256": ready["editableWrpSha256"],
        "authenticatedPreviousInputsSha256": ready["compilerInputsSha256"],
        "expectedAddedTileModelCounts": expected,
    }
    if args.previous_package_acceptance is not None:
        results["authenticatedPreviousPackage"] = check_parent_package(args, prior, ready)
    return results, [Path(group["index"]["path"]).parents[1] for group in after]


def stage_and_verify(args):
    require_new(args.output)
    expected_receipt, shard_roots = preflight(args)
    if args.prepare:
        require_new(args.stage)
        helper = Path(__file__).with_name("stage_city_world.sh")
        subprocess.run(["bash", helper, args.asset_base / "compiler-seed", args.source, shard_roots[0], args.importer,
                        args.stage, *shard_roots[1:]], check=True)
    with TemporaryDirectory(prefix="additive-havel-ready-", dir=args.output.parent) as temp:
        raw = Path(temp, "ready.json")
        verify(argparse.Namespace(**{**vars(args), "output": raw}))
        compared = read_json(raw)
        require(len(compared["newVerifiedModels"]) == sum(expected_receipt["expectedAddedTileModelCounts"].values())
                and len(compared["newVerifiedConfigs"]) == len(expected_receipt["expectedAddedTileModelCounts"])
                and set(compared["changedPredecessorInputs"]) == {path.as_posix() for path in (WRP, MODELS, WORLD_PROOF)},
                "The stage did not preserve all prior unrelated compiler inputs")
        output = Path(temp, "sealed-ready.json")
        write_json(output, {**compared, **expected_receipt})
        require_new(args.output)
        output.rename(args.output)
    print(f"Sealed verified Havel compiler inputs only: {args.output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("previous", "previous-ready", "stage", "source", "asset-base", "importer", "output"):
        parser.add_argument("--" + field, type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument("--previous-package-acceptance", type=lambda value: Path(value).resolve())
    parser.add_argument("--expected-tile", action="append", type=expected_tile, required=True)
    parser.add_argument("--prepare", action="store_true", help="Create a new compiler input snapshot before verifying it")
    try:
        stage_and_verify(parser.parse_args())
    except (BuildError, KeyError, OSError, TypeError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Additive Havel compiler inputs: {error}\n")


if __name__ == "__main__":
    main()
