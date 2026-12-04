#!/usr/bin/env python3
"""Join independently checked, append-only city and Wannsee placements on one WRP."""

import argparse
from mmap import ACCESS_READ, mmap
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from package_catalog import BuildError, MODEL_LIST, model_paths, read_json, require_new, write_json
from stage_reviewed_city_world import require, sha
from verify_city_wrp import objects, prefix_end


def readback(city, combined, proof):
    with (city.open("rb") as first, combined.open("rb") as second,
          mmap(first.fileno(), 0, access=ACCESS_READ) as old, mmap(second.fileno(), 0, access=ACCESS_READ) as new,
          memoryview(old) as old_bytes, memoryview(new) as new_bytes):
        split = len(old) - 56
        require(prefix_end(old) == prefix_end(new) and old_bytes[:split] == new_bytes[:split]
                and old[-56:] == new[-56:], "The combined WRP altered inherited terrain or placements")
        previous = {identifier for identifier, _, _, _ in objects(old, prefix_end(old))}
        by_name = proof["newObjects"]
        added = {}
        for number, (identifier, model, transform, _) in enumerate(objects(new, split), max(previous) + 1):
            require(model in by_name and model not in added and identifier == number
                    and list(transform) == by_name[model]["matrix"], f"Changed signed pond placement: {model}")
            added[model] = identifier
        require(added.keys() == by_name.keys(), "Combined WRP must contain every reviewed pond")
        return len(previous), added


def combine(args):
    require_new(args.output)
    city_file, water_file = args.city / "proof.json", args.water / "surveyed-water-world-proof.json"
    city, water = read_json(city_file), read_json(water_file)
    city_wrp, water_wrp = (path / "berlinfull.wrp" for path in (args.city, args.water))
    require(city["format"] == "berlin-bulk-screened-city-append-1"
            and water["format"] == "berlin-surveyed-water-batch-world-1"
            and city["parentEditableWrpSha256"] == water["sourceWrpSha256"]
            and city["editableWrpSha256"] == sha(city_wrp) and water["editableWrpSha256"] == sha(water_wrp)
            and city["readback"]["inheritedTerrainAndObjectsByteIdentical"] is True
            and water["terrainMaterialsAndExistingObjectsByteIdentical"] is True
            and city["readback"]["preservedObjectsExact"] == water["preservedObjects"],
            "Both verified appends must preserve the identical inherited WRP")
    water_plan = read_json(args.water / "import-plan.json")
    require(water_plan == {"version": 1, "source_wrp_sha256": water["sourceWrpSha256"],
                           "placements": ["placements.tsv"], "remove_ids": []}, "Unexpected water append plan")
    city_paths = set(model_paths(args.city / MODEL_LIST))
    require(water["newObjects"].keys().isdisjoint(city_paths), "Repeated water model paths in the city candidate")
    with TemporaryDirectory(prefix="berlin-combined-city-wannsee-", dir=args.output.parent) as temp:
        ready = Path(temp, "world")
        ready.mkdir()
        shutil.copyfile(args.water / "placements.tsv", ready / "placements.tsv")
        water_plan["source_wrp_sha256"] = city["editableWrpSha256"]
        plan = ready / "import-plan.json"
        write_json(plan, water_plan)
        wrp = ready / "berlinfull.wrp"
        subprocess.run([args.importer, "compose", city_wrp, plan, args.water / "model-root", wrp], check=True)
        inherited, water_ids = readback(city_wrp, wrp, water)
        require(inherited == water["preservedObjects"] + city["safelyAppended"], "Unexpected inherited object count")
        listing = ready / MODEL_LIST
        subprocess.run([args.importer, "world-models", wrp, listing], check=True)
        require(set(model_paths(listing)) == city_paths | water_ids.keys(), "Unexpected combined model paths")
        write_json(ready / "proof.json", {
            "format": "berlin-combined-city-wannsee-editable-world-1", "parentEditableWrpSha256": water["sourceWrpSha256"],
            "cityPlacementProofSha256": sha(city_file), "waterPlacementProofSha256": sha(water_file),
            "preservedCityCandidatePlacements": inherited, "appendedCityBuildings": city["safelyAppended"],
            "appendedWannseeObjects": water_ids, "editableWorldPlacements": inherited + len(water_ids),
            "editableWrpSha256": sha(wrp), "worldModelsSha256": sha(listing),
            "inheritedTerrainAndCityPlacementBytesIdentical": True, "nativeTerrainCompiled": False, "releaseApproval": False,
        })
        require_new(args.output)
        ready.rename(args.output)
    print(f"Preserved {inherited} existing and new city placements and appended {len(water_ids)} verified ponds")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("city", "water", "importer", "output"):
        parser.add_argument("--" + key, type=lambda value: Path(value).resolve(), required=True)
    try:
        combine(parser.parse_args())
    except (BuildError, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f"Berlin combined city and Wannsee placements: {error}")


if __name__ == "__main__":
    main()
