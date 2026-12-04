#!/usr/bin/env python3
"""Stage and sign a private Berlin successor with screened city buildings and ivy."""

import argparse
from mmap import ACCESS_READ, mmap
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from assemble_staged_city_world import compiler_inputs, confirm_world_build, copy_tree, verify_compiler
from combine_city_and_ivy_appends import FORMAT as COMBINED_FORMAT
from package_catalog import (BuildError, CITY, CITY_MODEL_INDEX_FORMAT, CITY_TILE, MANIFEST, MODEL_LIST, TERRAIN,
                             command, members_file, model_paths, pack, read_json, require_new, write_json)
from package_wannsee_water_world import copy_catalog_with_world
from stage_reviewed_city_world import copy_compiler_base, copy_compiler_tile, require, sha
from stage_wannsee_water_world import REGISTRIES, WORLD, verify_asset
from verify_city_wrp import objects, prefix_end


FORMAT = "berlin-city-and-ivy-native-compiler-input-1"
OVERLAY = Path("receipts/city-ivy-combined-placement.json")
SIGNED = Path("receipts/city-ivy-selected-shards.json")
RUNTIME = Path("receipts/city-ivy-runtime-config.bin")
CONFIG_LIST = re.compile(r"(requiredAddons\[\]\s*=\s*\{)([^{}]*)(\};)")


def signed_tiles(parent, previous, subset, dayzmake, public):
    index = subset / "shard/city-model-index.json"
    proof, document = map(read_json, (subset / "proof.json", index))
    require(proof["format"] == "berlin-bulk-screened-signed-city-subset-1"
            and proof["signatureVerifiedWithFixtureKey"] is True and proof["releaseApproval"] is False
            and proof["parentPackageProofSha256"] == sha(parent / "package-proof.json")
            and document["format"] == CITY_MODEL_INDEX_FORMAT and sha(index) == proof["cityModelIndexSha256"]
            and proof["publicKeySha256"] == sha(public) == sha(parent / "release/@BerlinFull/keys" / public.name.lower()),
            "The exact selected building addons and parent must use one fixture key")
    models, packages, files = set(), [], {}
    for tile in document["tiles"]:
        name = tile["tile"]
        archive, prefix = f"berlin_city_{name}.pbo", f"{CITY}/{name}"
        package = {"archive": archive, "prefix": prefix, "source": f"city/{name}"}
        require(CITY_TILE.fullmatch(name) and tile["package"] == package and archive not in files
                and archive not in previous["archives_sha256"] and tile["models"],
                f"The new building cohort would replace an existing addon: {archive}")
        local = subset / "verified" / archive
        signature = local.with_name(f"{archive}.{public.stem.lower()}.bisign")
        table = members_file(local.parent, archive)
        row = proof["outputs"][archive]
        require(sha(local) == row["pboSha256"] and sha(signature) == row["signatureSha256"]
                and sha(table) == row["memberInventorySha256"], f"Changed selected building addon: {archive}")
        command(dayzmake, "verify", public, local, signature)
        for model in tile["models"]:
            path = model["path"]
            require(Path(path).parent.as_posix() == prefix and path not in models
                    and model["className"] == f"Land_{Path(path).stem}", f"Unexpected indexed model: {path}")
            models.add(path)
        packages.append(package | {"files_sha256": row["memberInventorySha256"]})
        files[archive] = local
    require(len(models) == proof["verifiedNativeModelCount"] > 0 and files.keys() == proof["outputs"].keys(),
            "The new signed archives must cover exactly the selected buildings")
    return proof, document["tiles"], models, packages, files


def runtime_config(output, parent, package, tiles, tool):
    prior = parent / "compiled/terrain/config.bin"
    verify_asset(prior, package["terrainRuntimeConfigSha256"], b"\x00raP")
    text = output / "receipts/city-ivy-runtime-source.cpp"
    decoded = output / "receipts/city-ivy-runtime-roundtrip.cpp"
    command(tool, "derapify", prior, text)
    original = text.read_text(encoding="utf-8")
    clause, = CONFIG_LIST.finditer(original)
    addons = re.findall(r'"([^"]+)"', clause[2])
    patches = sorted(f"Riffy_Berlin_City_{tile['tile']}" for tile in tiles)
    require({"DZ_Plants", "DZ_Plants_Bliss"} <= set(addons) and len(addons) == len(set(addons))
            and set(patches).isdisjoint(addons), "Unexpected prior city or stock addon dependency")
    additions = ", ".join(f'"{item}"' for item in addons + patches)
    text.write_text(original[:clause.start(2)] + additions + original[clause.end(2):], encoding="utf-8")
    command(tool, "rapify", text, output / RUNTIME)
    command(tool, "derapify", output / RUNTIME, decoded)
    roundtrip = decoded.read_text(encoding="utf-8")
    new, = CONFIG_LIST.finditer(roundtrip)
    require(original[:clause.start(2)] == roundtrip[:new.start(2)] and original[clause.end(2):] == roundtrip[new.end(2):]
            and re.findall(r'"([^"]+)"', new[2]) == addons + patches,
            "The native terrain RAP roundtrip changed something beyond the new required addons")
    return {path.relative_to(output): sha(path) for path in (text, decoded, output / RUNTIME)}, patches


def stage(args):
    require_new(args.output)
    stage_file = args.base / "stage-proof.json"
    package_file = args.parent / "package-proof.json"
    combined_file = args.combined / "proof.json"
    prior, parent, combined, ivy = map(read_json, (stage_file, package_file, combined_file, args.ivy / "proof.json"))
    signed, tiles, models, _, _ = signed_tiles(args.parent, parent, args.subset, args.dayzmake, args.public_key)
    previous_pins = compiler_inputs(args.base)
    pins = previous_pins.copy()
    require(combined["format"] == COMBINED_FORMAT and combined["releaseApproval"] is False
            and combined["inheritedTerrainAndCityPlacementBytesIdentical"] is True
            and combined["parentSignedPackageProofSha256"] == sha(package_file)
            and combined["parentCompilerStageProofSha256"] == parent["compilerStageProofSha256"] == sha(stage_file)
            and combined["parentEditableWrpSha256"] == prior["editableWrpSha256"] == pins[WORLD]
            and combined["cityPlacementProofSha256"] == signed["editableAppendProofSha256"]
            and combined["ivyPlacementProofSha256"] == sha(args.ivy / "proof.json")
            and combined["ivyStockAssetsSha256BySide"] == ivy["stockAssetSha256BySide"]
            and combined["appendedCityBuildings"] == len(models)
            and combined["preservedCityCandidatePlacements"] == prior["editableObjectCount"] + len(models)
            and sha(args.combined / WORLD.name) == combined["editableWrpSha256"]
            and sha(args.combined / MODEL_LIST) == combined["worldModelsSha256"]
            and sha(args.parent / "catalog" / MANIFEST) == parent["catalog_sha256"],
            "The two exact reviewed appends and signed city subset must share the selected parent")
    custom = set(model_paths(args.combined / MODEL_LIST))
    require(custom == set(model_paths(args.base / MODEL_LIST)) | models,
            "The combined successor contains unexpected custom models")
    with TemporaryDirectory(prefix="berlin-city-ivy-native-", dir=args.output.parent) as temp:
        output = Path(temp) / "build"
        copy_compiler_base(args.base, output, args.output)
        if (args.base / "outbound").is_dir():
            copy_tree(args.base / "outbound", output / "outbound")
        for source, target in ((args.combined / WORLD.name, WORLD),
                               (args.combined / MODEL_LIST, Path(MODEL_LIST)), (combined_file, OVERLAY),
                               (args.subset / "proof.json", SIGNED)):
            (output / target).unlink(missing_ok=True)
            copy_tree(source, output / target)
            pins[target] = sha(output / target)
        for tile in tiles:
            copy_compiler_tile(args.subset, output, tile, {row["path"]: row["odolSha256"] for row in tile["models"]}, pins)
        for model, stock in combined["ivyStockAssetsSha256BySide"].items():
            path = Path("project/DZ") / Path(model).relative_to("dz")
            local = args.ivy / "model-root" / model
            verify_asset(local, stock["server"], b"ODOL")
            require(not (output / path).exists(), f"An ivy compiler input would overwrite an inherited model: {model}")
            copy_tree(local, output / path)
            pins[path] = stock["server"]
        config, patches = runtime_config(output, args.parent, parent, tiles, args.dayzmake)
        pins.update(config)
        for path in REGISTRIES:
            pins[path] = sha(output / path)
        require(all(pins[path] == checksum for path, checksum in previous_pins.items()
                    if path not in {WORLD, Path(MODEL_LIST), *REGISTRIES})
                and all((output / path).is_file() for path in pins),
                "A new input changed an inherited compiler asset, or a pinned file is missing")
        with (output / WORLD).open("rb") as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as wrp:
            references = {model for _, model, _, _ in objects(wrp, prefix_end(wrp))}
        available = {path.relative_to("project").as_posix().lower()
                     for path in pins if path.is_relative_to("project") and path.suffix.casefold() == ".p3d"}
        require(references <= available, "The compiler stage is missing native world models")
        (output / "inputs.sha256").write_text(
            "".join(f"{digest}  {args.output / path}\n" for path, digest in sorted(pins.items())), encoding="utf-8")
        write_json(output / "stage-proof.json", {
            "format": FORMAT, "diagnosticOnly": True, "releaseApproval": False, "nativeTerrainCompiled": False,
            "parentCompilerStageProofSha256": sha(stage_file), "parentPackageProofSha256": sha(package_file),
            "combinedPlacementProofSha256": pins[OVERLAY], "selectedCityProofSha256": pins[SIGNED],
            "editableWrpSha256": pins[WORLD], "worldModelsSha256": pins[Path(MODEL_LIST)],
            "editableObjectCount": combined["editableWorldPlacements"], "nativeReferencesIncludingStock": len(references),
            "customModelPaths": len(custom), "compilerInputLedgerSha256": sha(output / "inputs.sha256"),
            "cityModelIndexSha256": signed["cityModelIndexSha256"], "worldConfigMemberSha256": pins[RUNTIME],
            "requiredTerrainCfgPatchesAdded": patches,
            "expectedNonTerrainArchivesSha256": {name: checksum for name, checksum in parent["archives_sha256"].items()
                                                 if name != TERRAIN}
            | {name: row["pboSha256"] for name, row in signed["outputs"].items()},
        })
        require_new(args.output)
        output.rename(args.output)


def sign(args):
    require_new(args.output)
    staged, parent = map(read_json, (args.stage / "stage-proof.json", args.parent / "package-proof.json"))
    signed, _, _, packages, extras = signed_tiles(
        args.parent, parent, args.subset, args.dayzmake, args.public_key)
    inherited = {name: checksum for name, checksum in parent["archives_sha256"].items() if name != TERRAIN}
    expected = inherited | {name: row["pboSha256"] for name, row in signed["outputs"].items()}
    wrp = args.stage / "output" / WORLD.name
    editable = args.stage / WORLD
    classes = args.stage / "binarize-world-class-errors.txt"
    require(staged["format"] == FORMAT and staged["releaseApproval"] is False
            and staged["parentPackageProofSha256"] == sha(args.parent / "package-proof.json")
            and staged["selectedCityProofSha256"] == sha(args.subset / "proof.json") == sha(args.stage / SIGNED)
            and staged["combinedPlacementProofSha256"] == sha(args.stage / OVERLAY)
            and staged["editableWrpSha256"] == sha(editable)
            and staged["worldModelsSha256"] == sha(args.stage / MODEL_LIST)
            and staged["worldConfigMemberSha256"] == sha(args.stage / RUNTIME)
            and staged["compilerInputLedgerSha256"] == sha(args.stage / "inputs.sha256")
            and staged["cityModelIndexSha256"] == signed["cityModelIndexSha256"]
            and classes.is_file() and classes.stat().st_size == 0
            and staged["expectedNonTerrainArchivesSha256"] == expected, "The private compiler inputs changed")
    recovery = (confirm_world_build(args.stage, args.confirm_native_finish, wrp, editable, args.importer)
                if args.confirm_native_finish else None)
    proton_wrapper_exit = (args.stage / "binarize-direct.exit").read_bytes() == b"247\n"
    digest = (recovery["wrp_sha256_by_attempt"][0] if recovery
              else verify_compiler(args.stage, wrp, confirm_native_exit=proton_wrapper_exit))
    physical = subprocess.check_output((args.importer, "check-bake", editable, wrp, "--physical"), text=True).strip()
    require(physical.endswith(f", {staged['editableObjectCount']} object IDs/transforms and "
                              f"{staged['nativeReferencesIncludingStock']} indexed model paths match the source WRP")
            and (recovery is None or recovery["confirmed_alternate_physical_readback"] == physical),
            "The compiled world does not preserve the exact combined terrain and all placements")
    if proton_wrapper_exit and recovery is None:
        recovery = {"proton_exit": 247, "windows_compiler_exit": 0, "verified_physical_readback": physical}
    release = args.parent / "release/@BerlinFull"
    with TemporaryDirectory(prefix="berlin-city-ivy-signed-", dir=args.output.parent) as temp:
        output = Path(temp) / "ready"
        terrain = output / "compiled/terrain"
        terrain.parent.mkdir(parents=True)
        copy_tree(args.parent / "compiled/terrain", terrain)
        for name, path in ((WORLD.name, wrp), ("config.bin", args.stage / RUNTIME)):
            (terrain / name).unlink()
            copy_tree(path, terrain / name)
        verify_asset(terrain / WORLD.name, digest, b"OPRW")
        catalog = output / "catalog"
        manifest = copy_catalog_with_world(args.parent / "catalog", catalog, args.stage, wrp,
                                           config=args.stage / RUNTIME)
        index_sha = staged["cityModelIndexSha256"]
        copy_tree(args.subset / "shard/city-model-index.json", catalog / f"city-model-index-{index_sha}.json")
        for row in packages:
            name = row["archive"]
            copy_tree(members_file(args.subset / "verified", name), members_file(catalog, name))
        manifest["packages"].extend(packages)
        manifest["city_model_indexes"] = sorted([*manifest["city_model_indexes"], index_sha])
        (catalog / MANIFEST).unlink()
        write_json(catalog / MANIFEST, manifest)
        report = pack(catalog, terrain.parent, args.private_key, args.public_key, release / "mod.cpp",
                      output / "release/@BerlinFull", args.dayzmake,
                      reuse={name: release / "addons" / name for name in inherited} | extras)
        require(report["wrp_sha256"] == digest and report["native_model_count"] == staged["customModelPaths"]
                and {name: checksum for name, checksum in report["archives_sha256"].items() if name != TERRAIN}
                == expected, "The private package does not preserve the complete signed archive inventory")
        write_json(output / "package-proof.json", report | {
            "format": "berlin-city-and-ivy-signed-private-1", "releaseApproval": False, "diagnosticOnly": True,
            "compilerStageProofSha256": sha(args.stage / "stage-proof.json"),
            "parentPackageProofSha256": staged["parentPackageProofSha256"],
            "editableWrpSha256": staged["editableWrpSha256"], "nativeObjectCount": staged["editableObjectCount"],
            "combinedPlacementProofSha256": staged["combinedPlacementProofSha256"],
            "terrainRuntimeConfigSha256": staged["worldConfigMemberSha256"],
            "physicalCheckOutput": physical, "stockPayloadsBundled": False, "gameplayVerified": False,
            "nativeCompilerRecovery": recovery,
        })
        require_new(args.output)
        output.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    for mode, keys, action in (
        ("stage", ("base", "parent", "combined", "ivy", "subset", "dayzmake", "public-key", "output"), stage),
        ("sign", ("stage", "parent", "subset", "dayzmake", "public-key", "private-key", "importer", "output"), sign),
    ):
        command_line = subs.add_parser(mode)
        for key in keys:
            command_line.add_argument("--" + key, type=lambda value: Path(value).resolve(), required=True)
        if mode == "sign":
            command_line.add_argument("--confirm-native-finish", type=lambda value: Path(value).resolve())
        command_line.set_defaults(run=action)
    args = parser.parse_args()
    try:
        args.run(args)
    except (BuildError, OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(2, f"Berlin city and ivy build: {error}\n")


if __name__ == "__main__":
    main()
