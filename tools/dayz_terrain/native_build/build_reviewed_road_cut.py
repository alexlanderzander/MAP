#!/usr/bin/env python3
"""Build a Berlin road successor with a measured terrain cut and an exact native placement."""

import argparse
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from append_verified_roads import ROAD_NAME, ROAD_PREFIX
from assemble_staged_city_world import compiler_inputs, copy_tree
from build_surveyed_water_successor import FORMAT as WATER_FORMAT
from city_shards import read_compiler_receipt
from package_catalog import BuildError, MANIFEST, MODEL_LIST, TERRAIN, model_paths, read_json, require_new, write_json
from package_measured_road_successor import assemble_verified
from prepare_stock_world_classes import prepare as prepare_stock_classes, stage_surfaces
from stage_measured_road_successor import new_model_destination, predecessor
from stage_reviewed_city_world import copy_compiler_base, require, sha
from stage_wannsee_water_world import REGISTRIES, WORLD, verify_asset


FORMAT = "berlin-reviewed-road-cut-compiler-input-1"
APPEND = Path("receipts/reviewed-road-cut-placement.json")
READBACK = Path("receipts/reviewed-road-cut-editable-readback.json")
NATIVE = Path("receipts/reviewed-road-cut-native-model.json")
STOCK_CLASSES = Path("project/riffy-world-classes")
STOCK_PROOF = STOCK_CLASSES / "proof.json"
STOCK_CONFIG = STOCK_CLASSES / "config.cpp"
PILOT_CONFIG = Path("receipts/pilot-terrain-config.bin")
PILOT_PREFIX = Path("riffy/berlinfull/models/pilot")
PILOT_MODEL = re.compile(r"riffy/berlinfull/models/pilot/(berlin_[a-z0-9_]+)\.p3d")
PILOT_DECLARATION = re.compile(r'^    class (Land_berlin_[a-z0-9_]+): HouseNoDestruct \{\n?'
                               r'(?:        [^\n]*\n)*?        model = "([^"\n]+)";', re.MULTILINE)


def pilot_classes(models):
    paths = [name for name in sorted(models) if Path(name).parent == PILOT_PREFIX]
    require(len(paths) == len(set(paths)) and all(PILOT_MODEL.fullmatch(name) for name in paths),
            "The prototype building paths must be unique and canonical")
    entries = {"Land_" + Path(name).stem: "\\" + name.replace("/", "\\") for name in paths}
    require(entries, "No prototype buildings in the editable terrain")
    declarations = "".join(f'    class {name}: HouseNoDestruct {{\n        scope = 1;\n        model = "{model}";\n    }};\n'
                           for name, model in entries.items())
    return entries, declarations


def pilot_terrain_config(tool, original, target, classes, definitions):
    original_text, update_text, readback = (target.with_suffix(suffix) for suffix in (".old.cpp", ".cpp", ".check.cpp"))
    subprocess.run([tool, "derapify", original, original_text], check=True)
    before = original_text.read_text(encoding="utf-8")
    old_classes = dict(PILOT_DECLARATION.findall(before))
    if not old_classes:
        require("class CfgVehicles {" not in before, "Review the original terrain CfgVehicles before adding pilot classes")
        update_text.write_text(before + "\nclass CfgVehicles {\n    class HouseNoDestruct;\n" + definitions + "};\n",
                               encoding="utf-8")
        subprocess.run([tool, "rapify", update_text, target], check=True)
    else:
        require(old_classes == classes, "Unexpected inherited prototype class or model path")
        copy_tree(original, target)
    subprocess.run([tool, "derapify", target, readback], check=True)
    after = readback.read_text(encoding="utf-8")
    require(dict(PILOT_DECLARATION.findall(after)) == classes
            and before.split("class CfgVehicles {")[0].strip() == after.split("class CfgVehicles {")[0].strip(),
            "Packaged prototype classes do not match the terrain model paths or changed the inherited config")
    for scratch in (original_text, update_text, readback):
        scratch.unlink(missing_ok=True)


def stage(args):
    base, parent, candidate, road, target = args.base, args.parent, args.candidate, args.road, args.output
    require_new(target)
    require(not any(target.is_relative_to(path) for path in (base, parent, candidate, road)),
            "Write the road compiler stage outside the source trees")
    previous, package, inherited, pins = predecessor(base, parent, additional_formats=(WATER_FORMAT, FORMAT))
    append_file = candidate / "append-contract.json"
    verified_file = candidate / "whole-file-readback.json"
    native_file = road / "native-roadway-readback.json"
    append, verified, native = map(read_json, (append_file, verified_file, native_file))
    model, = native["models"]
    height = append["editedHeightVertex"]
    require(append["format"] == "riffy-berlin-heerstrasse-tegel-append-contract-1"
            and verified["format"] == "berlin-heerstrasse-tegeler-editable-whole-file-readback-1"
            and verified["appendContractSha256"] == sha(append_file)
            and verified["allUnrelatedWorldBytesMatch"] is True
            and verified["releaseApproval"] is append["releaseApproval"] is False
            and append["originalWorldModified"] is False and append["terrainEditReplayedExactly"] is True
            and append["preservesAllOriginalPlacementRecordsByReflink"] is True
            and append["signedTegelPredecessorPackageProofSha256"] == sha(parent / "package-proof.json")
            and append["signedTegelPredecessorNativeWrpSha256"] == package["wrp_sha256"]
            and verified["parentEditableWrpSha256"] == append["editablePredecessorWrpSha256FromPinnedProof"]
            == previous["editableWrpSha256"]
            and verified["editableObjectCount"] == append["exactExpectedObjectsAfterAppend"]
            == append["exactOriginalObjects"] + 1 == previous["editableObjectCount"] + 1
            and append["worldMutationRanges"] == [[height["byteOffset"], 4],
                [append["previousTerminatorByteOffset"], append["appendedRecordByteCount"] + 56]],
            "The reviewed road must append one object and change only one measured terrain vertex")
    require(native["format"] == "berlin-street-native-odol-1"
            and native["status"] == "verified_exact_native_road_models" and native["world"] == "berlinfull"
            and native["windowsCompilerExit"] == 0 and native["protonExit"] in (0, 247)
            and native["verifiedModelCount"] == 1 and model["model"] == append["model"]
            and ROAD_NAME.fullmatch(model["name"]) and model["model"] == f"{ROAD_PREFIX}/{model['name']}.p3d"
            and model["dayzXYZ"] == append["placement"] and model["modelCenter"] == [0, 0, 0]
            and model["roadwayFaces"] == model["resolution0Faces"] > 0 and model["geometryFaces"] == 0
            and append["nativeRoadReadbackSha256"] == sha(native_file)
            and append["nativeRoadwayOdolSha256"] == model["odolSha256"],
            "The exact native road and its measured placement do not agree")
    model_build = road / "compile-input"
    compiler = read_compiler_receipt(model_build, shared=True, recover_proton_exit=native["protonExit"] == 247)
    manifest_path = model_build / "src/manifest.json"
    odol = model_build / "output" / f"{model['name']}.p3d"
    require(compiler.input_sha == native["compilerInputsSha256"] and compiler.output_sha == native["compilerOutputsSha256"]
            and compiler.tool_sha == native["binarizeSha256"] and native.get("nativeCompletion") == compiler.native_completion
            and native["sourceManifestSha256"] == compiler.inputs[manifest_path] == sha(manifest_path)
            and compiler.outputs == {odol: model["odolSha256"]}, "The road compiler input or output receipts changed")
    original_models = set(model_paths(base / MODEL_LIST))
    classes, compiler_declarations = pilot_classes(original_models)
    require(model["model"] not in original_models
            and set(model_paths(candidate / MODEL_LIST)) == original_models | {model["model"]}
            and verified["worldModelsSha256"] == sha(candidate / MODEL_LIST)
            and verified["customModelCount"] == len(original_models) + 1,
            "The road successor must retain the original models and add exactly the verified road model")
    verify_asset(candidate / WORLD.name, verified["editableWrpSha256"], b"1WZD")
    verify_asset(odol, model["odolSha256"], b"ODOL")

    with TemporaryDirectory(prefix="reviewed-road-cut-stage-", dir=target.parent) as temp:
        output = Path(temp, "build")
        copy_compiler_base(base, output, target)
        for path in REGISTRIES:
            pins[path] = sha(output / path)
        (output / WORLD).unlink()
        relative = Path("project") / model["model"]
        new_model_destination(output, relative)
        for source, path in ((candidate / WORLD.name, WORLD), (candidate / MODEL_LIST, Path(MODEL_LIST)),
                             (odol, relative), (append_file, APPEND), (verified_file, READBACK), (native_file, NATIVE)):
            copy_tree(source, output / path)
            pins[path] = sha(output / path)
        if (output / STOCK_CLASSES).is_dir():
            shutil.rmtree(output / STOCK_CLASSES)
        prepare_stock_classes(output / WORLD, args.server, args.dayzmake, output / STOCK_CLASSES,
                              extra_classes=compiler_declarations)
        for path in (STOCK_PROOF, STOCK_CONFIG):
            pins[path] = sha(output / path)
        for relative_surface in stage_surfaces(args.server, args.dayzmake, output / "project"):
            path = Path("project") / relative_surface
            pins[path] = sha(output / path)
        original_config = parent / "compiled/terrain/config.bin"
        verify_asset(original_config, previous["worldConfigMemberSha256"], b"\x00raP")
        pilot_terrain_config(args.dayzmake, original_config, output / PILOT_CONFIG, classes, compiler_declarations)
        pins[PILOT_CONFIG] = sha(output / PILOT_CONFIG)
        write_json(output / "stage-proof.json", {
            "format": FORMAT, "diagnosticOnly": True, "releaseApproval": False, "worldCompilerStagingRun": True,
            "parentCompilerStageProofSha256": sha(base / "stage-proof.json"),
            "parentPackageProofSha256": sha(parent / "package-proof.json"),
            "parentNativeWrpSha256": package["wrp_sha256"], "parentPackageCatalogSha256": package["catalog_sha256"],
            "roadCutAppendSha256": pins[APPEND], "roadCutReadbackSha256": pins[READBACK], "nativeRoadProofSha256": pins[NATIVE],
            "editableWrpSha256": pins[WORLD], "worldModelsSha256": pins[Path(MODEL_LIST)],
            "compiledRoadModelHashes": {model["model"]: pins[relative]},
            "editableObjectCount": verified["editableObjectCount"], "customModelPaths": verified["customModelCount"],
            "nativeReferencesIncludingStock": previous["nativeReferencesIncludingStock"] + 1,
            "expectedNonTerrainArchivesSha256": inherited, "expectedArchiveCountWithNewTerrain": len(inherited) + 1,
            "inheritedWorldConfigMemberSha256": previous["worldConfigMemberSha256"],
            "worldConfigMemberSha256": pins[PILOT_CONFIG], "configuredPrototypeClasses": classes,
            "stockWorldClassProofSha256": pins[STOCK_PROOF],
            "modelIndexSha256s": previous["modelIndexSha256s"], "heldCityGmlIds": previous["heldCityGmlIds"],
            "compilerInputCount": len(pins),
        })
        (output / "inputs.sha256").write_text(
            "".join(f"{checksum}  {target / path}\n" for path, checksum in sorted(pins.items())), encoding="utf-8")
        require_new(target)
        output.rename(target)


def sign(args):
    build, parent = args.stage, args.parent
    stage_file = build / "stage-proof.json"
    parent_file = parent / "package-proof.json"
    catalog_file = parent / "catalog" / MANIFEST
    proof, old, catalog, append, verified, native = map(read_json, (
        stage_file, parent_file, catalog_file, build / APPEND, build / READBACK, build / NATIVE))
    pins = compiler_inputs(build)
    stock = read_json(build / STOCK_PROOF)
    classes, _ = pilot_classes(model_paths(build / MODEL_LIST))
    require(pins[STOCK_PROOF] == sha(build / STOCK_PROOF) == proof["stockWorldClassProofSha256"]
            and stock["editableWrpSha256"] == proof["editableWrpSha256"]
            and stock["configSha256"] == pins[STOCK_CONFIG] == sha(build / STOCK_CONFIG)
            and proof["configuredPrototypeClasses"] == classes
            and pins[PILOT_CONFIG] == proof["worldConfigMemberSha256"] == sha(build / PILOT_CONFIG)
            and (build / "binarize-world-class-errors.txt").read_bytes() == b"",
            "The complete build must resolve the pinned original stock classes")
    model, = native["models"]
    asset = Path("project") / model["model"]
    inherited = {name: checksum for name, checksum in old["archives_sha256"].items() if name != TERRAIN}
    require(proof["format"] == FORMAT and proof["worldCompilerStagingRun"] is True
            and proof["releaseApproval"] is old["releaseApproval"] is False
            and proof["diagnosticOnly"] is old["diagnosticOnly"] is True
            and proof["parentCompilerStageProofSha256"] == old["compilerStageProofSha256"]
            and proof["parentPackageProofSha256"] == append["signedTegelPredecessorPackageProofSha256"] == sha(parent_file)
            and proof["parentPackageCatalogSha256"] == old["catalog_sha256"] == sha(catalog_file)
            and proof["parentNativeWrpSha256"] == old["wrp_sha256"]
            and proof["roadCutAppendSha256"] == pins[APPEND] == verified["appendContractSha256"] == sha(build / APPEND)
            and proof["roadCutReadbackSha256"] == pins[READBACK] == sha(build / READBACK)
            and proof["nativeRoadProofSha256"] == pins[NATIVE] == append["nativeRoadReadbackSha256"] == sha(build / NATIVE)
            and proof["editableWrpSha256"] == verified["editableWrpSha256"] == pins[WORLD] == sha(build / WORLD)
            and proof["worldModelsSha256"] == verified["worldModelsSha256"] == pins[Path(MODEL_LIST)] == sha(build / MODEL_LIST)
            and proof["editableObjectCount"] == verified["editableObjectCount"] == append["exactExpectedObjectsAfterAppend"]
            and proof["customModelPaths"] == verified["customModelCount"] == old["native_model_count"] + 1
            and proof["expectedNonTerrainArchivesSha256"] == inherited
            and proof["modelIndexSha256s"] == catalog["city_model_indexes"]
            and {append["model"]: append["nativeRoadwayOdolSha256"]} == proof["compiledRoadModelHashes"]
            == {model["model"]: model["odolSha256"]}
            and append["terrainEditReplayedExactly"] is True and verified["allUnrelatedWorldBytesMatch"] is True
            and pins[asset] == model["odolSha256"], "The sealed compiler stage no longer matches the measured road and parent")
    verify_asset(build / asset, pins[asset], b"ODOL")

    def placement_receipt(output, native_sha):
        path = output / "heerstrasse-placement-proof.json"
        write_json(path, {
            "format": "riffy-berlin-heerstrasse-signed-route-placement-1",
            "nativeRoadReadbackSha256": proof["nativeRoadProofSha256"], "nativeWrpSha256": native_sha,
            "model": model["model"], "placement": append["placement"], "nativeRoadwayOdolSha256": model["odolSha256"],
            "baseSignedWaterPackageProofSha256": append["baseSignedWaterPackageProofSha256"],
            "terrainEditProposalSha256": append["terrainEditProposalSha256"],
            "terrainEditReplayedExactly": True, "nativeHeightAndObjectPlacementReadbackVerified": True,
        })
        return {"heerstrasseRouteBindingSha256": sha(path), "nativeRoadProofSha256": proof["nativeRoadProofSha256"],
                "roadCutReadbackSha256": proof["roadCutReadbackSha256"], "roadCutAppendSha256": proof["roadCutAppendSha256"],
                "retainedSurveyedWaterModelsSha256": old.get("surveyedWaterModelsSha256", {})}

    assemble_verified(args, (proof, old, inherited, {model["model"]: build / asset}), placement_receipt,
                      config=build / PILOT_CONFIG)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="action")
    prepare = modes.add_parser("stage")
    package = modes.add_parser("sign")
    for mode, fields, optional in ((prepare, ("base", "parent", "candidate", "road", "server", "dayzmake", "output"), ()),
                                   (package, ("stage", "parent", "output", "importer", "dayzmake", "public-key", "private-key"),
                                    ("confirm-native-finish",))):
        for name in (*fields, *optional):
            mode.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=name in fields)
    try:
        args = parser.parse_args()
        if args.action is None:
            parser.error("Choose stage or sign")
        (stage if args.action == "stage" else sign)(args)
    except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Cannot {args.action} the measured Berlin road cut: {error}\n")


if __name__ == "__main__":
    main()
