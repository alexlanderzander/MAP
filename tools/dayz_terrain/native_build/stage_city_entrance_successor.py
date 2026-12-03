#!/usr/bin/env python3
"""Stage an append-only, signed city tile on a reviewed Berlin compiler input."""

import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from assemble_staged_city_world import compiler_inputs, copy_tree
from package_catalog import (
    BuildError, CITY, CITY_MODEL_INDEX_FORMAT, MODEL_LIST, canonical, command, model_paths, read_json, require_new,
    write_json,
)
from stage_reviewed_city_world import RECEIPT, copy_compiler_base, copy_compiler_tile, require, sha
from stage_wannsee_water_world import REGISTRIES, WORLD, verify_asset


CONTRACT = "city-entrance-successor-contract.json"


def stage(base, diagnostic, subset, dayzmake, target):
    require_new(target)
    require(not any(target.is_relative_to(path) for path in (base, diagnostic, subset)),
            "Stage the next world outside the immutable sources")
    base_file, delta_file, signed_file = (path / name for path, name in (
        (base, "stage-proof.json"), (diagnostic, "proof.json"), (subset, "proof.json"),
    ))
    previous, delta, signed = map(read_json, (base_file, delta_file, signed_file))
    pins = compiler_inputs(base)
    editable = diagnostic / "berlinfull-diagnostic.wrp"
    listing = diagnostic / MODEL_LIST
    index = subset / "shard" / "city-model-index.json"
    model_index = read_json(index)
    tile, = model_index["tiles"]
    package = tile["package"]
    name = tile["tile"]
    archive = subset / "verified" / package["archive"]
    public_key, = subset.glob("*.bikey")
    signature = archive.with_name(f"{archive.name}.{public_key.stem}.bisign")
    models = {row["path"]: row["odolSha256"] for row in tile["models"]}
    inherited_archives = previous["expectedNonTerrainArchivesSha256"]
    require(previous["format"] == RECEIPT and previous["worldCompilerStagingRun"] is True
            and delta["format"] == "riffy-berlin-signed-city-clear-placements-diagnostic-1"
            and signed["format"] == "berlin-signed-city-shards-1"
            and all(proof["releaseApproval"] is False for proof in (previous, delta, signed))
            and delta["sourceCompilerStageProofSha256"] == sha(base_file)
            and delta["oldWorldSha256"] == previous["editableWrpSha256"] == pins[WORLD] == sha(base / WORLD)
            and signed["editableSelectionProofSha256"] == sha(delta_file)
            and delta["diagnosticEditableWrpSha256"] == signed["diagnosticEditableWrpSha256"] == sha(editable)
            and delta["terrainAndMaterialPrefixSha256"] == previous["terrainAndMaterialPrefixSha256"]
            and previous["worldModelsSha256"] == pins[Path(MODEL_LIST)] == sha(base / MODEL_LIST)
            and delta["worldModelListSha256"] == sha(listing)
            and delta["preservedWorldObjectRecordsExact"] == previous["editableObjectCount"]
            and delta["diagnosticObjectCount"] == previous["editableObjectCount"] + len(models)
            and not delta["removedStockProxyRecords"], "The signed addition must append to the exact editable predecessor")
    require(model_index["format"] == CITY_MODEL_INDEX_FORMAT and tile["tile"] == delta["tile"].lower()
            and package == {"archive": f"berlin_city_{name}.pbo", "source": f"city/{name}", "prefix": f"{CITY}/{name}"}
            and all(path == canonical(path) and str(Path(path).parent) == package["prefix"] for path in models)
            and len(models) == len(tile["models"]) == signed["verifiedNativeModelCount"] == delta["addedObjectCount"]
            and set(delta["appendedCityGmlIds"]) == set(signed["selectedCityGmlIds"])
            == {row["cityGmlId"] for row in tile["models"]}
            and delta["heldCityGmlIds"] == signed["heldCityGmlIds"]
            and signed["cityModelIndexSha256"] == sha(index) and signed["cityModelIndexSha256"] not in previous["modelIndexSha256s"]
            and archive.name not in inherited_archives and signed["archivesSha256"] == {archive.name: sha(archive)}
            and signed["signatureVerifiedWithFixtureKey"] is True
            and signed["signatureSha256"] == sha(signature) and signed["publicKeySha256"] == sha(public_key),
            "The appended tile identities or signed archive membership changed")
    command(dayzmake, "verify", public_key, archive, signature)
    inherited_paths = set(model_paths(base / MODEL_LIST))
    require(models.keys().isdisjoint(inherited_paths) and set(model_paths(listing)) == inherited_paths | models.keys(),
            "The next compiler model listing must extend the previous one")

    with TemporaryDirectory(prefix="city-entrance-compiler-", dir=target.parent) as temp:
        output = Path(temp) / "stage"
        copy_compiler_base(base, output, target)
        for path in REGISTRIES:
            pins[path] = sha(output / path)
        (output / WORLD).unlink()
        copy_tree(editable, output / WORLD)
        copy_tree(listing, output / MODEL_LIST)
        pins[WORLD] = delta["diagnosticEditableWrpSha256"]
        pins[Path(MODEL_LIST)] = delta["worldModelListSha256"]
        verify_asset(output / WORLD, pins[WORLD], b"1WZD")
        copy_compiler_tile(subset, output, tile, models, pins)
        contract = Path("receipts") / CONTRACT
        write_json(output / contract, {
            "format": "berlin-city-entrance-successor-contract-1", "parentCompilerStageProofSha256": sha(base_file),
            "parentCompilerLedgerSha256": sha(base / "inputs.sha256"), "parentEditableWrpSha256": delta["oldWorldSha256"],
            "exactEditableDiagnosticProofSha256": sha(delta_file), "exactFilteredSignedCityProofSha256": sha(signed_file),
            "editableWrpSha256": pins[WORLD], "worldModelsSha256": pins[Path(MODEL_LIST)],
            "signedCityIndexSha256": signed["cityModelIndexSha256"], "signedArchiveSha256": sha(archive),
        })
        pins[contract] = sha(output / contract)
        for source, filename in ((delta_file, "city-entrance-placement-proof.json"),
                                 (signed_file, "city-entrance-signing-proof.json")):
            path = Path("receipts") / filename
            copy_tree(source, output / path)
            pins[path] = sha(output / path)
        expected = {**inherited_archives, **signed["archivesSha256"]}
        write_json(output / "stage-proof.json", {
            "format": RECEIPT, "worldCompilerStagingRun": True, "diagnosticOnly": True, "releaseApproval": False,
            "reviewContractSha256": pins[contract], "parentCompilerStageProofSha256": sha(base_file),
            "exactFilteredSignedCityProofSha256": sha(signed_file), "compilerInputCount": len(pins),
            "editableWrpSha256": pins[WORLD], "worldModelsSha256": pins[Path(MODEL_LIST)],
            "terrainAndMaterialPrefixSha256": delta["terrainAndMaterialPrefixSha256"],
            "editableObjectCount": delta["diagnosticObjectCount"], "customModelPaths": len(inherited_paths) + len(models),
            "nativeReferencesIncludingStock": previous["nativeReferencesIncludingStock"] + len(models),
            "expectedNonTerrainArchivesSha256": expected, "expectedArchiveCountWithNewTerrain": len(expected) + 1,
            "worldConfigMemberSha256": previous["worldConfigMemberSha256"],
            "modelIndexSha256s": sorted([*previous["modelIndexSha256s"], signed["cityModelIndexSha256"]]),
            "heldCityGmlIds": sorted(set(previous["heldCityGmlIds"]) | set(delta["heldCityGmlIds"])),
        })
        (output / "inputs.sha256").write_text(
            "".join(f"{digest}  {target / path}\n" for path, digest in sorted(pins.items())), encoding="utf-8",
        )
        require_new(target)
        output.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "diagnostic", "subset", "dayzmake", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        stage(*(path.resolve(strict=True) for path in (args.base, args.diagnostic, args.subset, args.dayzmake)),
              args.output.parent.resolve(strict=True) / args.output.name)
    except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Cannot stage city entrance successor: {error}\n")
    print(args.output / "stage-proof.json")


if __name__ == "__main__":
    main()
