#!/usr/bin/env python3
"""Stage a native Berlin world after an exact native replay of measured roads."""

import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from append_verified_roads import ROAD_NAME, ROAD_PREFIX
from assemble_staged_city_world import compiler_inputs, copy_tree
from city_shards import read_compiler_receipt
from package_catalog import BuildError, MANIFEST, MODEL_LIST, TERRAIN, model_paths, read_json, require_new, write_json
from stage_reviewed_city_world import RECEIPT, copy_compiler_base, require, sha
from stage_wannsee_water_world import REGISTRIES, WORLD, verify_asset


FORMAT = "berlin-measured-road-world-compiler-input-1"
CONTRACT = Path("receipts/measured-road-successor-contract.json")
REPLAY = Path("receipts/measured-road-native-replay.json")
NATIVE = Path("receipts/measured-road-odol-proof.json")
DRAFT = Path("receipts/measured-road-draft-proof.json")


def new_model_destination(root, relative):
    directory = root
    for component in relative.parent.parts:
        directory /= component
        require(not directory.is_symlink(), f"Linked native model destination: {directory}")
        directory.mkdir(exist_ok=True)
    target = directory / relative.name
    require_new(target)
    return target


def predecessor(base, parent, *, additional_formats=()):
    base_file = base / "stage-proof.json"
    package_file = parent / "package-proof.json"
    previous, package = map(read_json, (base_file, package_file))
    catalog_path = parent / "catalog" / MANIFEST
    catalog = read_json(catalog_path)
    inherited = {name: checksum for name, checksum in package["archives_sha256"].items() if name != TERRAIN}
    pins = compiler_inputs(base)
    require(previous["format"] in (RECEIPT, FORMAT, *additional_formats)
            and previous["worldCompilerStagingRun"] is True
            and previous["releaseApproval"] is package["releaseApproval"] is False
            and previous["diagnosticOnly"] is package["diagnosticOnly"] is True
            and package["compilerStageProofSha256"] == sha(base_file)
            and package["catalog_sha256"] == sha(catalog_path)
            and previous["worldModelsSha256"] == pins[Path(MODEL_LIST)]
            == catalog["world_models_sha256"] == sha(base / MODEL_LIST)
            and previous["editableWrpSha256"] == pins[WORLD] == sha(base / WORLD)
            and previous["customModelPaths"] == package["native_model_count"]
            and previous["expectedNonTerrainArchivesSha256"] == inherited
            and len(package["archives_sha256"]) == previous.get("expectedArchiveCountWithNewTerrain", len(inherited) + 1)
            and sorted(catalog["city_model_indexes"]) == sorted(previous["modelIndexSha256s"]),
            "The exact predecessor compiler stage must match its signed native package")
    assets = parent / "compiled/terrain"
    verify_asset(assets / "berlinfull.wrp", package["wrp_sha256"], b"OPRW")
    verify_asset(assets / "config.bin", previous["worldConfigMemberSha256"], b"\x00raP")
    return previous, package, inherited, pins


def reviewed_roads(draft, replay_path, road_build, road_proof, previous, base_proof_sha):
    draft_path = draft / "proof.json"
    proposed, replay, native = map(read_json, (draft_path, replay_path, road_proof))
    models = {row["model"]: row for row in native["models"]}
    require(proposed["format"] == "berlin-measured-road-source-world-1"
            and proposed["releaseApproval"] is False
            and proposed["baseStageSha256"] == base_proof_sha
            and proposed["baseEditableWrpSha256"] == previous["editableWrpSha256"]
            and proposed["terrainAndMaterialPrefixSha256"] == previous["terrainAndMaterialPrefixSha256"]
            and proposed["preservedObjectCountExact"] == previous["editableObjectCount"]
            and proposed["editableObjectCount"] == previous["editableObjectCount"] + len(models)
            and proposed["editableWrpSha256"] == sha(draft / "berlinfull.wrp")
            and proposed["worldModelsSha256"] == sha(draft / MODEL_LIST)
            and replay["format"] == "berlin-measured-road-native-placement-replay-1"
            and replay["preservedObjectCountExact"] == previous["editableObjectCount"]
            and replay["nativePlacementReplayByteIdentical"] is True and replay["vehicleRuntimeVerified"] is False
            and replay["draftProofSha256"] == sha(draft_path)
            and replay["nativeRoadProofSha256"] == sha(road_proof)
            and replay["editableWrpSha256"] == proposed["editableWrpSha256"]
            and native["format"] == "berlin-street-native-odol-1"
            and native["status"] == "verified_exact_native_road_models" and native["world"] == "berlinfull"
            and native["windowsCompilerExit"] == 0 and native["protonExit"] in (0, 247)
            and native["verifiedModelCount"] == len(native["models"]) == len(models) > 0
            and set(proposed["roadPaths"]) == replay["compiledRoadModelHashes"].keys() == models.keys(),
            "Native road readback, replay and the measured editable append do not agree")
    compiler = read_compiler_receipt(road_build, shared=True, recover_proton_exit=native["protonExit"] == 247)
    manifest_path = road_build / "src/manifest.json"
    require(compiler.input_sha == native["compilerInputsSha256"]
            and compiler.output_sha == native["compilerOutputsSha256"]
            and compiler.tool_sha == native["binarizeSha256"]
            and native.get("nativeCompletion") == compiler.native_completion
            and native["sourceManifestSha256"] == compiler.inputs[manifest_path] == sha(manifest_path),
            "Native road compiler receipts changed")
    files = {}
    for model, row in models.items():
        name = row["name"]
        output = road_build / "output" / f"{name}.p3d"
        require(ROAD_NAME.fullmatch(name) and model == f"{ROAD_PREFIX}/{name}.p3d"
                and row["modelCenter"] == proposed["expectedNativeModelCentreXYZ"] == [0, 0, 0]
                and row["roadwayFaces"] == row["resolution0Faces"] > 0 and row["geometryFaces"] == 0
                and row["odolSha256"] == replay["compiledRoadModelHashes"][model] == compiler.outputs[output],
                f"Native road identity or readback mismatch: {model}")
        verify_asset(output, row["odolSha256"], b"ODOL")
        files[model] = output
    require(set(files.values()) == compiler.outputs.keys()
            == set((road_build / "output").iterdir()), "Unexpected files in the native road output")
    return proposed, replay, files


def stage(base, parent, draft, replay_path, road_build, road_proof, target):
    require_new(target)
    require(not any(target.is_relative_to(path) for path in (base, parent, draft, road_build)),
            "Place the road successor outside its immutable inputs")
    previous, package, inherited, pins = predecessor(base, parent)
    base_sha = sha(base / "stage-proof.json")
    proposed, replay, files = reviewed_roads(draft, replay_path, road_build, road_proof, previous, base_sha)
    inherited_paths = set(model_paths(base / MODEL_LIST))
    require(files.keys().isdisjoint(inherited_paths)
            and set(model_paths(draft / MODEL_LIST)) == inherited_paths | files.keys(),
            "The world model listing must add exactly the approved native road assets")
    with TemporaryDirectory(prefix="measured-road-successor-", dir=target.parent) as temp:
        output = Path(temp) / "stage"
        copy_compiler_base(base, output, target)
        for relative in REGISTRIES:
            pins[relative] = sha(output / relative)
        (output / WORLD).unlink()
        copy_tree(draft / "berlinfull.wrp", output / WORLD)
        copy_tree(draft / MODEL_LIST, output / MODEL_LIST)
        pins[WORLD] = proposed["editableWrpSha256"]
        pins[Path(MODEL_LIST)] = proposed["worldModelsSha256"]
        verify_asset(output / WORLD, pins[WORLD], b"1WZD")
        for model, original in files.items():
            relative = Path("project") / model
            destination = new_model_destination(output, relative)
            copy_tree(original, destination)
            digest = replay["compiledRoadModelHashes"][model]
            verify_asset(destination, digest, b"ODOL")
            pins[relative] = digest
        for source, relative in ((draft / "proof.json", DRAFT), (replay_path, REPLAY), (road_proof, NATIVE)):
            copy_tree(source, output / relative)
            pins[relative] = sha(output / relative)
        write_json(output / CONTRACT, {
            "format": "berlin-measured-road-successor-contract-1",
            "parentCompilerStageProofSha256": base_sha,
            "parentCompilerInputLedgerSha256": sha(base / "inputs.sha256"),
            "parentPackageProofSha256": sha(parent / "package-proof.json"),
            "parentPackageCatalogSha256": package["catalog_sha256"],
            "parentNativeWrpSha256": package["wrp_sha256"],
            "roadDraftProofSha256": pins[DRAFT], "nativeRoadProofSha256": pins[NATIVE],
            "nativeRoadReplaySha256": pins[REPLAY], "compiledRoadModelHashes": replay["compiledRoadModelHashes"],
        })
        pins[CONTRACT] = sha(output / CONTRACT)
        write_json(output / "stage-proof.json", {
            "format": FORMAT, "diagnosticOnly": True, "releaseApproval": False, "worldCompilerStagingRun": True,
            "reviewContractSha256": pins[CONTRACT], "editableWrpSha256": pins[WORLD],
            "worldModelsSha256": pins[Path(MODEL_LIST)], "terrainAndMaterialPrefixSha256": proposed["terrainAndMaterialPrefixSha256"],
            "editableObjectCount": proposed["editableObjectCount"], "customModelPaths": len(inherited_paths) + len(files),
            "nativeReferencesIncludingStock": previous["nativeReferencesIncludingStock"] + len(files),
            "expectedNonTerrainArchivesSha256": inherited, "expectedArchiveCountWithNewTerrain": len(inherited) + 1,
            "worldConfigMemberSha256": previous["worldConfigMemberSha256"],
            "modelIndexSha256s": previous["modelIndexSha256s"], "heldCityGmlIds": previous["heldCityGmlIds"],
            "compilerInputCount": len(pins),
        })
        (output / "inputs.sha256").write_text(
            "".join(f"{digest}  {target / path}\n" for path, digest in sorted(pins.items())), encoding="utf-8",
        )
        require_new(target)
        output.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("base", "parent", "draft", "replay", "road_build", "road_proof", "output"):
        parser.add_argument(argument, type=Path)
    args = parser.parse_args()
    try:
        stage(*(getattr(args, field).resolve(strict=True)
                for field in ("base", "parent", "draft", "replay", "road_build", "road_proof")),
              args.output.parent.resolve(strict=True) / args.output.name)
    except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Cannot stage measured road successor: {error}\n")
    print(args.output / "stage-proof.json")


if __name__ == "__main__":
    main()
