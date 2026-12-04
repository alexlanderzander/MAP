#!/usr/bin/env python3
"""Bind official loot proposals to the exact bulk city append on the combined Berlin world."""

import argparse
from collections import defaultdict
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from package_catalog import BuildError, CITY_MODEL_INDEX_FORMAT, model_reference, read_json, require_new, write_json
from stage_reviewed_city_world import require, sha


def prepare(args):
    require_new(args.output)
    city_file = args.city / "proof.json"
    subset_file = args.subset / "proof.json"
    index_file = args.subset / "shard/city-model-index.json"
    combined, city, signed, screen, index = map(read_json, (args.combined, city_file, subset_file, args.screen, index_file))
    require(combined["format"] == "berlin-combined-city-wannsee-editable-world-1"
            and combined["cityPlacementProofSha256"] == signed["editableAppendProofSha256"] == sha(city_file)
            and combined["inheritedTerrainAndCityPlacementBytesIdentical"] is True
            and city["format"] == "berlin-bulk-screened-city-append-1" and city["screenSha256"] == sha(args.screen)
            and screen["editableWorldSha256"] == city["parentEditableWrpSha256"] == combined["parentEditableWrpSha256"]
            and city["readback"]["inheritedTerrainAndObjectsByteIdentical"] is True
            and signed["format"] == "berlin-bulk-screened-signed-city-subset-1"
            and signed["signatureVerifiedWithFixtureKey"] is True and signed["cityModelIndexSha256"] == sha(index_file)
            and index["format"] == CITY_MODEL_INDEX_FORMAT,
            "The loot proposals must come from the exact city assets and placement inherited by the combined world")
    native_tiles = defaultdict(dict)
    for tile in index["tiles"]:
        for model in tile["models"]:
            identifier = model["cityGmlId"]
            tile_name = screen["buildingResults"][identifier]["tile"]
            require(tile_name.lower() == tile["tile"] and identifier not in native_tiles[tile_name],
                    f"Wrong tile or duplicate native building {identifier}")
            native_tiles[tile_name][identifier] = model
    rows = city["readback"]["appendedBuildings"]
    placed = {row["cityGmlId"]: row for row in rows}
    native_ids = {name for group in native_tiles.values() for name in group}
    require(len(placed) == len(rows) == sum(map(len, native_tiles.values())) == city["safelyAppended"]
            == signed["verifiedNativeModelCount"] == combined["appendedCityBuildings"] and placed.keys() == native_ids,
            "The loot input must cover every newly placed building exactly once")
    selected, sources, slots = {}, {}, set()
    for tile, models in sorted(native_tiles.items()):
        source = args.geometry / tile / "placements.json"
        checksum = sha(source)
        require(checksum == screen["tileResults"][tile]["surveyedPlacementsSha256"], f"Changed official placement source: {tile}")
        sources[tile] = checksum
        data = read_json(source)
        require(data["world"] == "berlinfull" and data["tile"] == tile, f"Wrong surveyed placement tile: {tile}")
        for building in data["buildings"]:
            identifier = building["id"]
            if identifier not in models:
                continue
            native, position = models[identifier], placed[identifier]
            points = [slot["id"] for slot in building["interior"]["lootSlots"]]
            require(identifier not in selected and position["name"] == native["path"] == model_reference(building["model"])
                    and building["className"] == native["className"] == f"Land_{building['name']}"
                    and building["dayzXYZ"] == position["requestedDayzXYZ"]
                    and points and len(points) == len(set(points)) and slots.isdisjoint(points),
                    f"Inconsistent native placed building or loot slot IDs: {identifier}")
            selected[identifier] = building
            slots.update(points)
    require(selected.keys() == placed.keys(), "Some new world buildings lack a pinned survey source or loot proposals")
    with TemporaryDirectory(prefix="bulk-city-loot-", dir=args.output.parent) as temp:
        proposal = Path(temp, "proposals.json")
        batches = Path(temp, "batches")
        write_json(proposal, {"world": "berlinfull", "buildings": [selected[name] for name in placed]})
        subprocess.run([args.importer, "loot-source-batches", batches, proposal], check=True)
        batch_file = batches / "placement-batches.json"
        manifest = read_json(batch_file)
        require((manifest["buildings"], manifest["floorPoints"]) == (len(selected), len(slots)),
                "Native loot batching changed the number of source buildings or floor slots")
        proposal.rename(batches / proposal.name)
        manifest["sources"][0]["path"] = str(args.output / proposal.name)
        batch_file.unlink()
        write_json(batch_file, manifest)
        write_json(batches / "proof.json", {
            "format": "berlin-bulk-city-loot-source-1", "editableWrpSha256": combined["editableWrpSha256"],
            "combinedPlacementProofSha256": sha(args.combined), "cityPlacementProofSha256": sha(city_file),
            "cityModelIndexSha256": sha(index_file), "surveyedTilePlacementSha256": sources,
            "batchManifestSha256": sha(batch_file), "buildingCount": len(selected), "floorPointCount": len(slots),
            "nativeFloorVerificationPending": True,
        })
        require_new(args.output)
        batches.rename(args.output)
    print(f"Prepared {len(slots)} floor slots in {len(selected)} buildings")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("combined", "city", "subset", "screen", "geometry", "importer", "output"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    try:
        prepare(parser.parse_args())
    except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Berlin bulk city loot input: {error}\n")


if __name__ == "__main__":
    main()
