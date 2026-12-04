#!/usr/bin/env python3
"""Stage one Berlin world containing the verified city shards and Wannsee east shore."""

import argparse
from mmap import ACCESS_READ, mmap
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from assemble_staged_city_world import copy_tree
from build_reviewed_road_cut import PILOT_CONFIG, STOCK_CONFIG, STOCK_PROOF
from build_surveyed_water_successor import REVIEWED_ROAD_CUT_FORMAT, water_additions
from carry_append_only_mission import verify_preserved_records
from combine_city_and_wannsee_appends import readback
from package_catalog import (
    BuildError, CITY, CITY_MODEL_INDEX_FORMAT, CITY_TILE, HASH, MODEL_LIST, canonical,
    command, members_file, model_paths, read_json, require_new, write_json,
)
from stage_measured_road_successor import new_model_destination, predecessor
from stage_reviewed_city_world import copy_compiler_base, copy_compiler_tile, require, sha
from stage_wannsee_water_world import REGISTRIES, WORLD, verify_asset
from verify_city_wrp import appended_record, objects


FORMAT = "berlin-combined-city-wannsee-compiler-input-1"
PLAN = Path("receipts/combined-package-plan.json")
PLACEMENT = Path("receipts/combined-placement.json")
CITY_PLACEMENT = Path("receipts/combined-city-placement.json")
CITY_SUBSET = Path("receipts/combined-city-subset.json")
CITY_INDEX = Path("receipts/combined-city-model-index.json")
WATER_PLACEMENT = Path("receipts/combined-water-placement.json")
WATER_HANDOFF = Path("receipts/combined-water-handoff.json")


def city_sources(args, previous, inherited):
    placement_file = args.city / "proof.json"
    subset_file = args.subset / "proof.json"
    index_file = args.subset / "shard/city-model-index.json"
    city, signed, index = map(read_json, (placement_file, subset_file, index_file))
    inherited_models = set(model_paths(args.base / MODEL_LIST))
    signed_ancestry = {sha(args.parent / "package-proof.json"), previous["parentPackageProofSha256"]}
    review = city["readback"]
    require(city["format"] == "berlin-bulk-screened-city-append-1"
            and signed["format"] == "berlin-bulk-screened-signed-city-subset-1"
            and index["format"] == CITY_MODEL_INDEX_FORMAT
            and city["releaseApproval"] is signed["releaseApproval"] is False
            and city["nativeTerrainCompiled"] is False and signed["signatureVerifiedWithFixtureKey"] is True
            and city["parentStageProofSha256"] == sha(args.base / "stage-proof.json")
            and city["parentEditableWrpSha256"] == previous["editableWrpSha256"]
            and review["inheritedTerrainAndObjectsByteIdentical"] is True and review["removedObjects"] == []
            and review["preservedObjectsExact"] == previous["editableObjectCount"]
            and city["modelListSha256"] == sha(args.city / MODEL_LIST)
            and signed["editableAppendProofSha256"] == sha(placement_file)
            and signed["parentPackageProofSha256"] in signed_ancestry
            and signed["cityModelIndexSha256"] == sha(index_file)
            and index["tiles"] and signed["outputs"].keys().isdisjoint(inherited),
            "The city append and signed shard index must share the exact predecessor")
    require(signed["publicKeySha256"] == sha(args.public_key)
            == sha(args.parent / "release/@BerlinFull/keys" / args.public_key.name.lower()),
            "The city shards and predecessor must use the exact same fixture key")

    by_model, packages, files = {}, [], {}
    used_classes = {f"land_{Path(name).stem}" for name in inherited_models if name.startswith(CITY + "/")}
    used_classes.update(name.casefold() for name in previous["configuredPrototypeClasses"])
    for tile in index["tiles"]:
        name, package = tile["tile"], tile["package"]
        archive, prefix = f"berlin_city_{name}.pbo", f"{CITY}/{name}"
        require(CITY_TILE.fullmatch(name) and archive not in files and tile["models"]
                and package == {"archive": archive, "prefix": prefix, "source": f"city/{name}"},
                f"Invalid or repeated native city tile: {name}")
        expected = {"config.bin": tile["configSha256"]}
        for model in tile["models"]:
            path, class_name = model["path"], model["className"]
            filename = Path(path).name
            require(canonical(path) == path and path == f"{prefix}/{filename}" and filename.endswith(".p3d")
                    and path not in by_model and class_name.casefold() not in used_classes
                    and class_name == f"Land_{Path(path).stem}", f"Conflicting native city class: {path}")
            expected[filename] = model["odolSha256"]
            by_model[path] = model
            used_classes.add(class_name.casefold())

        original = args.subset / "verified" / archive
        signature = original.with_name(f"{archive}.{args.public_key.stem}.bisign")
        table = members_file(original.parent, archive)
        hashes = signed["outputs"][archive]
        require(sha(original) == hashes["pboSha256"] and sha(signature) == hashes["signatureSha256"]
                and sha(table) == hashes["memberInventorySha256"], f"Changed signed city shard: {archive}")
        seen = {}
        compiled = args.subset / "shard/compiled" / package["source"]
        for line in table.read_text(encoding="utf-8").splitlines():
            file, checksum, size = line.split("\t")
            require(file in expected and file not in seen and HASH.fullmatch(checksum)
                    and (compiled / file).stat().st_size == int(size), f"Invalid member of {archive}: {file}")
            seen[file] = checksum
        require(seen == expected, f"The signed payload differs from the native compiler index: {archive}")
        command(args.dayzmake, "verify", args.public_key, original, signature)
        files[archive] = (original, signature, table)
        packages.append(package | {"files_sha256": hashes["memberInventorySha256"]})

    require(files.keys() == signed["outputs"].keys()
            and city["safelyAppended"] == signed["verifiedNativeModelCount"] == len(by_model) > 0
            and len({model["cityGmlId"] for model in by_model.values()}) == len(by_model)
            and by_model.keys().isdisjoint(inherited_models)
            and set(model_paths(args.city / MODEL_LIST)) == inherited_models | by_model.keys(),
            "The city compiler and signed archive inventories must match the appended buildings")
    return city, signed, index, packages, files, by_model


def verify_world(args, previous, city, signed, water, index):
    combined_proof = read_json(args.combined / "proof.json")
    old_wrp = args.base / WORLD
    city_wrp, combined_wrp = (base / WORLD.name for base in (args.city, args.combined))
    verify_asset(city_wrp, city["editableWrpSha256"], b"1WZD")
    verify_asset(combined_wrp, combined_proof["editableWrpSha256"], b"1WZD")
    verify_preserved_records(old_wrp, city_wrp)

    planned_rows = {row["name"]: row for row in city["readback"]["appendedBuildings"]}
    require(planned_rows.keys() == index.keys()
            and len(planned_rows) == len(city["readback"]["appendedBuildings"]),
            "The city placement proof must provide one transform per indexed building")
    planned = {name: {"id": row["cityGmlId"], "dayzXYZ": row["requestedDayzXYZ"]}
               for name, row in planned_rows.items()}
    new_index = index.copy()
    first = old_wrp.stat().st_size - 56
    with city_wrp.open("rb") as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as data:
        count = 0
        for record in objects(data, first):
            row = planned_rows[record[1]]
            require(appended_record(record, planned, row["wrpId"], new_index, args.city / "native-models") == row,
                    f"The appended city anchor differs from the reviewed build: {record[1]}")
            count += 1
    require(count == city["safelyAppended"] == signed["verifiedNativeModelCount"] and not planned and not new_index,
            "Incomplete actual city placement records")

    preserved, new_water = readback(city_wrp, combined_wrp, water)
    require(combined_proof["format"] == "berlin-combined-city-wannsee-editable-world-1"
            and combined_proof["releaseApproval"] is combined_proof["nativeTerrainCompiled"] is False
            and combined_proof["inheritedTerrainAndCityPlacementBytesIdentical"] is True
            and combined_proof["parentEditableWrpSha256"] == previous["editableWrpSha256"]
            and combined_proof["cityPlacementProofSha256"] == sha(args.city / "proof.json")
            and combined_proof["waterPlacementProofSha256"] == sha(args.water / "surveyed-water-world-proof.json")
            and combined_proof["worldModelsSha256"] == sha(args.combined / MODEL_LIST)
            and combined_proof["appendedCityBuildings"] == city["safelyAppended"]
            and combined_proof["appendedWannseeObjects"] == new_water
            and combined_proof["preservedCityCandidatePlacements"] == preserved == previous["editableObjectCount"] + count
            and combined_proof["editableWorldPlacements"] == preserved + len(new_water)
            and set(model_paths(args.combined / MODEL_LIST)) == set(model_paths(args.city / MODEL_LIST)) | new_water.keys(),
            "Combined WRP and model inventory must preserve the reviewed city and append every water model exactly once")
    return combined_proof


def stage(args):
    target = args.output
    require_new(target)
    require(not any(target.is_relative_to(path) for path in (args.base, args.parent, args.city, args.subset, args.water,
                                                            args.combined, args.water_handoff.parent)),
            "Place the combined compiler stage outside the input directories")
    previous, parent, inherited, pins = predecessor(args.base, args.parent, additional_formats=(REVIEWED_ROAD_CUT_FORMAT,))
    stock = read_json(args.base / STOCK_PROOF)
    require(sha(args.base / STOCK_PROOF) == pins[STOCK_PROOF] == previous["stockWorldClassProofSha256"]
            and stock["editableWrpSha256"] == previous["editableWrpSha256"]
            and stock["configSha256"] == pins[STOCK_CONFIG] == sha(args.base / STOCK_CONFIG)
            and previous["worldConfigMemberSha256"] == pins[PILOT_CONFIG] == sha(args.base / PILOT_CONFIG),
            "The reviewed stock class definitions must survive from the signed predecessor")
    city, signed, index, packages, city_files, by_model = city_sources(args, previous, inherited)
    water = water_additions(args.base, previous, pins, args.water, args.water_handoff)
    require(water["sourceWrpSha256"] == previous["editableWrpSha256"],
            "The city and water append must share an unchanged bed")
    combined = verify_world(args, previous, city, signed, water, by_model)
    city_archives = {}
    water_assets = water["modelAssetsSha256"]
    with TemporaryDirectory(prefix="berlin-combined-compiler-", dir=target.parent) as temp:
        output = Path(temp, "stage")
        copy_compiler_base(args.base, output, target)
        for relative in REGISTRIES:
            pins[relative] = sha(output / relative)
        (output / WORLD).unlink()
        for name, checksum in ((WORLD, combined["editableWrpSha256"]),
                               (Path(MODEL_LIST), combined["worldModelsSha256"])):
            copy_tree(args.combined / name.name, output / name)
            pins[name] = checksum
        for tile in index["tiles"]:
            models = {model["path"]: model["odolSha256"] for model in tile["models"]}
            copy_compiler_tile(args.subset, output, tile, models, pins)
        for name, checksum in water_assets.items():
            relative = Path("project") / name
            asset = args.water / "model-root" / name
            verify_asset(asset, checksum, b"ODOL")
            copy_tree(asset, new_model_destination(output, relative))
            pins[relative] = checksum

        outbound = Path("outbound/city")
        (output / outbound).mkdir(parents=True)
        for name, sources in city_files.items():
            city_archives[name] = {}
            for source, file_key, hash_key in zip(sources, ("archiveFile", "signatureFile", "membersFile"),
                                                   ("pboSha256", "signatureSha256", "memberInventorySha256"), strict=True):
                relative = outbound / source.name
                copy_tree(source, output / relative)
                checksum = sha(output / relative)
                require(checksum == signed["outputs"][name][hash_key], f"Changed city package input: {source.name}")
                pins[relative] = checksum
                city_archives[name].update({file_key: relative.as_posix(), hash_key: checksum})

        receipts = {
            PLACEMENT: args.combined / "proof.json", CITY_PLACEMENT: args.city / "proof.json",
            CITY_SUBSET: args.subset / "proof.json", CITY_INDEX: args.subset / "shard/city-model-index.json",
            WATER_PLACEMENT: args.water / "surveyed-water-world-proof.json", WATER_HANDOFF: args.water_handoff,
        }
        for relative, source in receipts.items():
            copy_tree(source, output / relative)
            pins[relative] = sha(output / relative)
        write_json(output / PLAN, {
            "format": "berlin-combined-city-wannsee-package-plan-1", "cityPackages": packages,
            "cityArchives": city_archives, "cityModelIndexFile": CITY_INDEX.as_posix(),
            "cityModelIndexSha256": pins[CITY_INDEX], "waterAssets": water_assets,
        })
        pins[PLAN] = sha(output / PLAN)
        added = len(by_model) + len(water_assets)
        archive_hashes = inherited | {name: proof["pboSha256"] for name, proof in city_archives.items()}
        updated_indexes = sorted([*previous["modelIndexSha256s"], pins[CITY_INDEX]])
        write_json(output / "stage-proof.json", {
            "format": FORMAT, "diagnosticOnly": True, "releaseApproval": False, "worldCompilerStagingRun": True,
            "parentCompilerStageProofSha256": sha(args.base / "stage-proof.json"),
            "parentPackageProofSha256": sha(args.parent / "package-proof.json"),
            "parentNativeWrpSha256": parent["wrp_sha256"], "parentPackageCatalogSha256": parent["catalog_sha256"],
            "combinedPlacementProofSha256": pins[PLACEMENT], "cityPlacementProofSha256": pins[CITY_PLACEMENT],
            "citySubsetProofSha256": pins[CITY_SUBSET], "cityModelIndexSha256": pins[CITY_INDEX],
            "citySubsetParentPackageProofSha256": signed["parentPackageProofSha256"],
            "waterPlacementProofSha256": pins[WATER_PLACEMENT], "waterHandoffSha256": pins[WATER_HANDOFF],
            "packagePlanSha256": pins[PLAN], "addedCityBuildings": len(by_model), "addedWannseeObjects": len(water_assets),
            "editableWrpSha256": pins[WORLD], "worldModelsSha256": pins[Path(MODEL_LIST)],
            "editableObjectCount": combined["editableWorldPlacements"], "customModelPaths": previous["customModelPaths"] + added,
            "nativeReferencesIncludingStock": previous["nativeReferencesIncludingStock"] + added,
            "expectedNonTerrainArchivesSha256": archive_hashes, "expectedArchiveCountWithNewTerrain": len(archive_hashes) + 1,
            "modelIndexSha256s": updated_indexes, "heldCityGmlIds": previous["heldCityGmlIds"],
            "worldConfigMemberSha256": previous["worldConfigMemberSha256"], "stockWorldClassProofSha256": pins[STOCK_PROOF],
            "configuredPrototypeClasses": previous["configuredPrototypeClasses"], "compilerInputCount": len(pins),
        })
        (output / "inputs.sha256").write_text(
            "".join(f"{checksum}  {target / path}\n" for path, checksum in sorted(pins.items())), encoding="utf-8")
        require_new(target)
        output.rename(target)
    print(f"Staged {combined['editableWorldPlacements']:,} placements, with {len(by_model)} new buildings and "
          f"{len(water_assets)} new water models, across {len(archive_hashes) + 1} planned packages")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("base", "parent", "combined", "city", "subset", "water", "water-handoff", "dayzmake", "public-key", "output"):
        parser.add_argument("--" + key, type=lambda value: Path(value).resolve(), required=True)
    try:
        stage(parser.parse_args())
    except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f"Berlin combined city and Wannsee compiler input: {error}")


if __name__ == "__main__":
    main()
