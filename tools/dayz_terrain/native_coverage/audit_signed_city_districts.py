#!/usr/bin/env python3
"""Count placed native Berlin building models within each official district."""

import argparse
from collections import Counter, defaultdict
from mmap import ACCESS_READ, mmap
from pathlib import Path
import sys

from shapely import STRtree
from shapely.geometry import Point, box, shape

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "native_build"))
from package_catalog import CITY, read_json, require_new, write_json
from verify_city_wrp import digest, objects, prefix_end, require


def district_sources(path, coverage, frame):
    borders, report = read_json(path), read_json(coverage)
    require(borders["crs"]["properties"]["name"].endswith("::25833")
            and report["crs"] == frame["crs"] == "EPSG:25833"
            and report["schema"] == "riffy-berlin-district-source-coverage-v1",
            "The measured Berlin boundaries and building census must use EPSG:25833")
    census = {row["id"][-2:]: row for row in report["districts"]}
    district_rows = {row["id"]: row for row in borders["features"]}
    require(census.keys() == district_rows.keys() == {f"{i:02}" for i in range(1, 13)},
            "The report must cover exactly the twelve official Berlin districts")
    districts = []
    for district, row in sorted(district_rows.items()):
        count = census[district]
        geometry = shape(row["geometry"])
        require(count["name"] == row["properties"]["name"] and geometry.is_valid and not geometry.is_empty
                and box(*frame["bbox"]).covers(geometry), f"Invalid surveyed district: {district}")
        districts.append((district, count["name"], count["sources"]["buildingFootprints"], geometry))
    return districts


def signed_registry(package, stage, wrp):
    package_path, stage_path = package / "package-proof.json", stage / "stage-proof.json"
    package_proof, stage_proof = map(read_json, (package_path, stage_path))
    catalog_path = package / "catalog/catalog.json"
    catalog = read_json(catalog_path)
    require(package_proof["releaseApproval"] is False
            and package_proof["compilerStageProofSha256"] == digest(stage_path)
            and package_proof["catalog_sha256"] == digest(catalog_path)
            and stage_proof["editableWrpSha256"] == package_proof["editableWrpSha256"] == digest(wrp)
            and package_proof["nativeObjectCount"] == stage_proof["editableObjectCount"],
            "The reviewed compiler input does not match the signed package")
    archive_paths = {row["archive"]: row["prefix"] for row in catalog["packages"]}
    require(archive_paths.keys() == package_proof["archives_sha256"].keys()
            and len(archive_paths) == len(catalog["packages"])
            and package_proof.get("physicalCheckOutput") and stage_proof["worldModelsSha256"] == catalog["world_models_sha256"],
            "The signed package lacks its compiled physical comparison or exact archive list")
    registry = {}
    seen_archives = set()
    for index_hash in catalog["city_model_indexes"]:
        index_path = catalog_path.parent / f"city-model-index-{index_hash}.json"
        require(digest(index_path) == index_hash, f"Changed signed city model index: {index_hash}")
        for tile in read_json(index_path)["tiles"]:
            archive = tile["package"]["archive"]
            require(archive not in seen_archives and archive_paths[archive] == tile["package"]["prefix"],
                    f"Repeated or misregistered city archive: {archive}")
            seen_archives.add(archive)
            for model in tile["models"]:
                path = model["path"].replace("\\", "/").casefold()
                require(path.startswith(archive_paths[archive] + "/") and path not in registry,
                        f"Unexpected or repeated native building model: {path}")
                registry[path] = model["cityGmlId"], tile["tile"], archive
    require(seen_archives == {name for name, prefix in archive_paths.items() if prefix.startswith(CITY + "/")},
            "The signed registry misses one or more city archives")
    return package_proof, registry


def report(args):
    require_new(args.output)
    frame = read_json(ROOT / "DataSources/berlin_dayz_area.json")
    districts = district_sources(args.districts, args.census, frame)
    lookup = STRtree([row[3] for row in districts])
    wrp = args.stage / "project/riffy/berlinfull/berlinfull.wrp"
    package, registry = signed_registry(args.package, args.stage, wrp)
    origin_e, origin_n = frame["bbox"][:2]
    placements = defaultdict(list)
    scanned = 0
    with wrp.open("rb") as stream, mmap(stream.fileno(), 0, access=ACCESS_READ) as data:
        for world_id, model, transform, _ in objects(data, prefix_end(data)):
            scanned += 1
            if model not in registry:
                continue
            east, _, north = transform[9:]
            matches = lookup.query(Point(origin_e + east, origin_n + north), predicate="covered_by")
            district = districts[matches[0]][0] if len(matches) == 1 else "boundary" if len(matches) else "outside"
            city_id, tile, archive = registry[model]
            placements[district].append({"id": city_id, "tile": tile, "archive": archive, "model": model,
                                         "worldId": world_id, "dayzXZ": [east, north]})
    selected = [row for rows in placements.values() for row in rows]
    require(scanned == package["nativeObjectCount"] and len({row["worldId"] for row in selected}) == len(selected),
            "Native object count or building instance IDs changed")
    rows = []
    for key, name, footprint_count, _ in districts:
        approved = placements.get(key, [])
        rows.append({"id": key, "name": name, "officialFootprintRecords": footprint_count,
                     "compiledCityBuildingPlacements": len(approved),
                     "distinctCityGmlIdsInSignedPlacements": len({row["id"] for row in approved}),
                     "placementsByTile": dict(sorted(Counter(row["tile"] for row in approved).items()))})
    write_json(args.output, {"format": "riffy-berlin-signed-native-placements-by-district-1",
                             "stageAndPackageEditableWrpSha256": package["editableWrpSha256"],
                             "compiledWrpSha256": package["wrp_sha256"], "scanObjectCount": scanned,
                             "districtsSha256": digest(args.districts), "censusSha256": digest(args.census),
                             "packageProofSha256": digest(args.package / "package-proof.json"),
                             "compiledCityModelRegistryCount": len(registry),
                             "countedNativeBuildingPlacementsWithinBerlin": sum(row["compiledCityBuildingPlacements"] for row in rows),
                             "unassignedPlacements": {key: placements.get(key, []) for key in ("boundary", "outside")},
                             "registeredButUnplacedCityModels": len(registry.keys()-{row["model"] for row in selected}),
                             "districts": rows, "nativeEntranceAndLootCoverageMeasuredHere": False, "releaseApproval": False})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("package", "stage", "districts", "census", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    try:
        report(parser.parse_args())
    except (OSError, KeyError, TypeError, ValueError) as error:
        parser.exit(2, f"Verified district building inventory: {error}\n")


if __name__ == "__main__":
    main()
