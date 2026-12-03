#!/usr/bin/env python3
"""Stage a reviewed city addition on the signed Wannsee and Haus Huth test world."""

import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from assemble_staged_city_world import compiler_inputs, copy_tree
from package_catalog import (
    BuildError, CITY, CITY_MODEL_INDEX_FORMAT, MODEL_LIST, canonical, checked_file, command,
    file_sha256, model_paths, read_json, require_new, write_json,
)
from package_wannsee_water_world import HUTH_ARCHIVE, HUTH_CHANGES, HUTH_TILE
from stage_wannsee_water_world import REGISTRIES, WORLD, verify_asset


CONTRACT = "combined-staging-contract.json"
RECEIPT = "berlin-reviewed-city-world-compiler-input-1"
SCREENED_RECEIPT = "berlin-screened-city-world-compiler-input-1"


def require(condition, message):
    if not condition:
        raise BuildError(message)


def sha(path):
    return file_sha256(checked_file(path))


def copy_compiler_base(base, output, target):
    output.mkdir()
    for folder in ("Binarize", "compat", "project", "dependency-artifacts", "receipts"):
        copy_tree(base / folder, output / folder)
    (output / "output").mkdir()
    for relative, destination in (("project/binarize", "Binarize"),
                                  ("compat/pfx/dosdevices/p:", "project"),
                                  ("compat/pfx/dosdevices/z:", ".")):
        link = output / relative
        require(link.is_symlink(), f"Compiler alias changed: {relative}")
        link.unlink()
        link.symlink_to(target / destination, target_is_directory=True)


def copy_compiler_tile(subset, output, tile, models, pins):
    compiled = subset / "shard" / "compiled" / tile["package"]["source"]
    folder = Path("project") / tile["package"]["prefix"]
    require(not (output / folder.parent).is_symlink(), "Linked city compiler directory")
    (output / folder).mkdir()
    members = {Path(path).name: digest for path, digest in models.items()}
    members["config.bin"] = tile["configSha256"]
    require({path.name for path in compiled.iterdir()} == set(members), "The subset compiler input differs")
    for name, digest in members.items():
        verify_asset(compiled / name, digest, b"\x00raP" if name == "config.bin" else b"ODOL")
        copy_tree(compiled / name, output / folder / name)
        pins[folder / name] = digest


def verify_signed_inputs(base, parent, review, huth, dayzmake):
    contract = read_json(review / CONTRACT)
    diagnostic = review / "diagnostic"
    subset = review / "native-signed-29"
    parent_proof = read_json(parent / "package-proof.json")
    catalog_path = parent / "catalog" / "catalog.json"
    catalog = read_json(catalog_path)
    placement = read_json(diagnostic / "proof.json")
    signed = read_json(subset / "proof.json")
    door = read_json(huth / "proof.json")
    require(contract["format"] == "riffy-berlin-combined-city-diagnostic-input-contract-1"
            and all(proof["releaseApproval"] is False
                    for proof in (contract, parent_proof, placement, signed, door))
            and contract["diagnosticOnly"] is True and parent_proof["diagnosticOnly"] is True
            and contract["sourceVerifiedCompilerLedgerSha256"] == sha(base / "inputs.sha256")
            and contract["sourceSignedWannseeHausHuthPackageProofSha256"]
            == placement["existingSignedTerrainPackageProofSha256"] == sha(parent / "package-proof.json")
            and parent_proof["catalog_sha256"] == sha(catalog_path)
            and contract["exactEditableDiagnosticProofSha256"]
            == signed["editableSelectionProofSha256"] == sha(diagnostic / "proof.json")
            and contract["exactFilteredSignedCityProofSha256"] == sha(subset / "proof.json")
            and contract["huthProofSha256"] == parent_proof["hausHuthDoorTileProofSha256"]
            == sha(huth / "proof.json"),
            "The reviewed world, signed assets and parent compiler ledger must have the same provenance")

    parent_mod = parent / "release" / "@BerlinFull"
    public_key, = (parent_mod / "keys").glob("*.bikey")
    require(sha(public_key) == signed["publicKeySha256"] == door["publicKeySha256"]
            and signed["signatureVerifiedWithFixtureKey"] is True
            and door["signatureVerifiedWithFixtureKey"] is True,
            "The city subset and the verified Haus Huth tile must use the parent test key")
    index_path = subset / "shard" / "city-model-index.json"
    model_index = read_json(index_path)
    tile, = model_index["tiles"]
    prefix = f"{CITY}/{tile['tile']}"
    archive = f"berlin_city_{tile['tile']}.pbo"
    require(model_index["format"] == CITY_MODEL_INDEX_FORMAT and tile["tile"] == placement["tile"].lower()
            and tile["package"] == {"archive": archive, "prefix": prefix, "source": f"city/{tile['tile']}"}
            and signed["format"] == "berlin-signed-city-shards-1"
            and signed["cityModelIndexSha256"] == sha(index_path)
            and tile["configSha256"] == contract["filteredCityConfigSha256"]
            and {row["cityGmlId"] for row in tile["models"]} == set(placement["appendedCityGmlIds"])
            == set(signed["selectedCityGmlIds"])
            and set(placement["heldCityGmlIds"]) == set(signed["heldCityGmlIds"]) == set(contract["heldCityGmlIds"]),
            "The signed city subset must match the reviewed placement and held IDs")
    models = {row["path"]: row["odolSha256"] for row in tile["models"]}
    require(models == contract["filteredCityModelsSha256"]
            and len(models) == len(tile["models"]) == signed["verifiedNativeModelCount"]
            and all(name == canonical(name) and Path(name).parent.as_posix() == prefix for name in models),
            "Unexpected model paths or payloads in the reviewed city subset")
    non_terrain = {name: digest for name, digest in parent_proof["archives_sha256"].items()
                   if name != "berlinfull.pbo"}
    require(archive not in non_terrain and signed["archivesSha256"].keys() == {archive}
            and {**non_terrain, **signed["archivesSha256"]} == contract["expectedNonTerrainArchivesSha256"]
            and len(non_terrain) + 2 == contract["expectedArchiveCountWithNewTerrain"]
            and sorted(catalog["city_model_indexes"] + [signed["cityModelIndexSha256"]])
            == sorted(contract["modelIndexSha256s"]),
            "The compiler stage must retain the exact signed parent archive and model index inventory")
    require(door["archive"] == HUTH_ARCHIVE and door["tile"] == HUTH_TILE
            and door["replacementArchiveSha256"] == non_terrain[HUTH_ARCHIVE] == sha(huth / HUTH_ARCHIVE)
            and door["cityModelIndexSha256"] == contract["huthSignedReleaseAndNextCompilerIndex"],
            "The signed parent must contain the reviewed Haus Huth archive")
    for path, digest in ((subset / "verified" / archive, signed["archivesSha256"][archive]),
                         (parent_mod / "addons" / HUTH_ARCHIVE, non_terrain[HUTH_ARCHIVE])):
        require(sha(path) == digest, f"Signed archive changed: {path.name}")
        signature = path.with_name(f"{path.name}.{public_key.stem}.bisign")
        command(dayzmake, "verify", public_key, path, checked_file(signature))
    return contract, placement, tile, models, door


def stage(base, parent, review, huth, importer, dayzmake, target):
    require_new(target)
    require(not any(target.is_relative_to(path) for path in (base, parent, review, huth)),
            "Stage the new world outside the immutable sources")
    contract, placement, tile, models, door = verify_signed_inputs(base, parent, review, huth, dayzmake)
    parent_inputs = compiler_inputs(base)
    diagnostic = review / "diagnostic"
    editable = diagnostic / "berlinfull-diagnostic.wrp"
    expected = contract["editableWrpSha256"]
    verify_asset(editable, expected, b"1WZD")
    verify_asset(base / WORLD, placement["oldWorldSha256"], b"1WZD")
    require(expected == placement["diagnosticEditableWrpSha256"]
            and placement["oldWorldSha256"] == parent_inputs[WORLD]
            and placement["diagnosticObjectCount"] == contract["editableObjectCount"]
            and placement["terrainAndMaterialPrefixSha256"] == contract["terrainAndMaterialPrefixSha256"],
            "The reviewed placement must extend the exact editable Wannsee world")
    old_references = base / MODEL_LIST
    verify_asset(old_references, parent_inputs[Path(MODEL_LIST)])
    wanted = set(model_paths(old_references)) | models.keys()
    require(len(wanted) == contract["customModelPaths"]
            and set(model_paths(old_references)).isdisjoint(models), "City subset paths overlap the base world")
    for name, digest in contract["preservedWaterCompilerResourceSha256"].items():
        require(canonical(name) == name and name.startswith("dz/"), "Unexpected stock water material")
        path = Path("project/DZ") / name.removeprefix("dz/")
        require(parent_inputs.get(path) == digest, f"Water compiler material changed: {name}")
        verify_asset(base / path, digest)

    with TemporaryDirectory(prefix="reviewed-city-world-", dir=target.parent) as temp:
        output = Path(temp) / "stage"
        copy_compiler_base(base, output, target)
        pins = dict(parent_inputs)
        for path in REGISTRIES:
            pins[path] = sha(output / path)
        checked_file(output / WORLD).unlink()
        copy_tree(editable, output / WORLD)
        pins[WORLD] = expected

        huth_prefix = Path("project") / CITY / HUTH_TILE
        huth_changes = {str(huth_prefix / filename): pair for filename, pair in door["changedMembers"].items()}
        require(door["changedMembers"].keys() == HUTH_CHANGES
                and huth_changes == contract["patchedHuthCompilerResourceSha256"],
                "Only the confirmed Haus Huth door model and config can replace inherited compiler members")
        require(not (output / huth_prefix).is_symlink(), "Linked Haus Huth compiler directory")
        for name, pair in huth_changes.items():
            path = Path(name)
            require(pins[path] == pair["before"], f"Wrong inherited Haus Huth member: {path.name}")
            verify_asset(output / path, pair["before"])
            (output / path).unlink()
            command(dayzmake, "cat", huth / HUTH_ARCHIVE, path.name, output / path)
            verify_asset(output / path, pair["after"], b"\x00raP" if path.suffix == ".bin" else b"ODOL")
            pins[path] = pair["after"]

        copy_compiler_tile(review / "native-signed-29", output, tile, models, pins)

        references = output / MODEL_LIST
        subprocess.run([importer, "world-models", output / WORLD, references], check=True)
        require(sha(references) == contract["worldModelsSha256"] and set(model_paths(references)) == wanted,
                "The regenerated model references do not match the reviewed WRP")
        require(all(Path("project") / model in pins for model in wanted), "A model reference is unpinned")
        pins[Path(MODEL_LIST)] = sha(references)
        for source, name in ((review / CONTRACT, CONTRACT), (diagnostic / "proof.json", "city-placement-proof.json"),
                             (review / "native-signed-29" / "proof.json", "signed-city-subset-proof.json"),
                             (huth / "proof.json", "signed-haus-huth-proof.json")):
            path = Path("receipts") / name
            copy_tree(source, output / path)
            pins[path] = sha(output / path)
        write_json(output / "stage-proof.json", {
            **contract, "format": RECEIPT, "worldCompilerStagingRun": True,
            "reviewContractSha256": sha(review / CONTRACT), "compilerInputCount": len(pins),
        })
        (output / "inputs.sha256").write_text(
            "".join(f"{digest}  {target / path}\n" for path, digest in sorted(pins.items())), encoding="utf-8",
        )
        require_new(target)
        output.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "parent", "review", "huth", "importer", "dayzmake", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        stage(*(item.resolve(strict=True) for item in
                (args.base, args.parent, args.review, args.huth, args.importer, args.dayzmake)),
              args.output.parent.resolve(strict=True) / args.output.name)
    except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Cannot stage reviewed Berlin world: {error}\n")
    print(args.output / "stage-proof.json")


if __name__ == "__main__":
    main()
