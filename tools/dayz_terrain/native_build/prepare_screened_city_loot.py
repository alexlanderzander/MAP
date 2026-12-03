#!/usr/bin/env python3
"""Select source loot points for the exact buildings in an append-only Berlin world."""

import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from build_screened_city_successor import APPEND_FORMAT, SHARDS_FORMAT
from package_catalog import (BuildError, CITY_MODEL_INDEX_FORMAT, MODEL_LIST, model_reference, read_json,
                             require_new, write_json)
from stage_reviewed_city_world import require, sha


def prepare(args):
    candidate, subset, rebound, original, output = args.candidate, args.subset, args.rebound, args.original, args.output
    require_new(output)
    paths = (candidate / "proof.json", subset / "proof.json", rebound, original / "batch-proof.json")
    append, signed, screen, sources = map(read_json, paths)
    index = subset / "shard/city-model-index.json"
    models = read_json(index)
    require(append["format"] == APPEND_FORMAT and append["offlineEditableAppendVerified"] is True
            and append["preservedAllOldObjectBytes"] is True and append["releaseApproval"] is False
            and not append["stockObjectRetirementsApproved"] and sha(candidate / MODEL_LIST) == append["worldModelsSha256"]
            and sha(candidate / "berlinfull.wrp") == append["editableWrpSha256"]
            and append["signedSubsetProofSha256"] == sha(paths[1]) and signed["format"] == SHARDS_FORMAT
            and signed["signatureVerifiedWithFixtureKey"] is True and signed["cityModelIndexSha256"] == sha(index)
            and models["format"] == CITY_MODEL_INDEX_FORMAT
            and append["reboundProofSha256"] == signed["reboundProofSha256"] == sha(rebound)
            and screen["originalCohortProofSha256"] == sha(paths[3])
            and all(proof["parentPackageProofSha256"] == append["parentPackageProofSha256"] for proof in (signed, screen)),
            "The loot source, screened placement and signed subset must describe the same editable world")
    wanted = {row["cityGmlId"]: row for row in append["appendedBuildings"]}
    native = {model["cityGmlId"]: model for tile in models["tiles"] for model in tile["models"]}
    require(wanted and wanted.keys() == native.keys() == set(screen["clearSiteIdsForOfflineAppendOnly"])
            and len(wanted) == append["exactAppendedBuildingCount"] == signed["verifiedNativeModelCount"],
            "Expected exactly the reviewed placed building IDs")
    filtered, source_hashes = {}, {}
    for group in sources["cohorts"]:
        tile = group["name"]
        relative = Path("placements") / tile / "placements.json"
        require(relative.as_posix() == group["scopedPlacementPath"] and len(relative.parts) == 3
                and tile not in source_hashes, "Invalid or repeated official placement source")
        source = original / relative
        checksum = sha(source)
        require(checksum == group["scopedPlacementSha256"], f"Changed official placement source: {tile}")
        source_hashes[tile] = checksum
        rows = read_json(source)
        require(rows["world"] == "berlinfull", f"Wrong placement world: {tile}")
        for building in rows["buildings"]:
            identifier = building["id"]
            if identifier not in wanted:
                continue
            placement, model = wanted[identifier], native[identifier]
            require(identifier not in filtered and model_reference(building["model"]) == placement["name"] == model["path"]
                    and building["className"] == model["className"] == f"Land_{building['name']}"
                    and building["dayzXYZ"] == placement["requestedDayzXYZ"]
                    and building["interior"]["lootSlots"], f"Loot points do not match the placed building: {identifier}")
            filtered[identifier] = building
    require(filtered.keys() == wanted.keys(), "Some placed buildings have no source loot proposals")
    slots = [slot["id"] for building in filtered.values() for slot in building["interior"]["lootSlots"]]
    require(len(slots) == len(set(slots)), "Repeated loot point ID")
    with TemporaryDirectory(prefix="screened-city-loot-", dir=output.parent) as temp:
        proposal = Path(temp, "proposals.json")
        batches = Path(temp, "batches")
        write_json(proposal, {"world": "berlinfull", "buildings": [filtered[identifier] for identifier in wanted]})
        subprocess.run([args.importer, "loot-source-batches", batches, proposal], check=True)
        manifest_path = batches / "placement-batches.json"
        manifest = read_json(manifest_path)
        require((manifest["buildings"], manifest["floorPoints"]) == (len(filtered), len(slots)),
                "The importer changed the screened building or point count")
        # Keep the generated input next to the exact batches and replace its temporary manifest path.
        proposal.rename(batches / proposal.name)
        manifest["sources"][0]["path"] = str(output / proposal.name)
        manifest_path.unlink()
        write_json(manifest_path, manifest)
        write_json(batches / "screened-city-loot-source-proof.json", {
            "format": "berlin-screened-city-loot-source-1", "world": "berlinfull",
            "editableWrpSha256": append["editableWrpSha256"], "placementProofSha256": sha(paths[0]),
            "signedSubsetProofSha256": sha(paths[1]), "reboundProofSha256": sha(rebound),
            "originalCohortProofSha256": sha(paths[3]), "officialPlacementsSha256": source_hashes,
            "selectedBuildingIds": list(wanted), "buildingCount": len(filtered), "floorPointCount": len(slots),
            "batchManifestSha256": sha(manifest_path), "nativeFloorVerificationPending": True,
        })
        require_new(output)
        batches.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("candidate", "subset", "rebound", "original", "importer", "output"):
        parser.add_argument("--" + field, type=lambda value: Path(value).resolve(), required=True)
    args = parser.parse_args()
    try:
        prepare(args)
    except (BuildError, KeyError, OSError, TypeError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Preparing screened Berlin loot sources: {error}\n")


if __name__ == "__main__":
    main()
