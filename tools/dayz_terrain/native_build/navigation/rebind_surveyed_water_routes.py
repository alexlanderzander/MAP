#!/usr/bin/env python3
"""Rebind exact doorway probes after a disjoint surveyed-water update."""

import argparse
import csv
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from package_catalog import TERRAIN, read_json, require_new, write_json
from verify_city_wrp import digest, require


def tiles(path):
    with path.open(encoding="utf-8", newline="") as stream:
        rows = csv.DictReader(stream, delimiter="\t")
        require(rows.fieldnames == ["x", "z"], "Invalid native capture scope")
        return {(int(row["x"]), int(row["z"])) for row in rows}


def rebind(args):
    require_new(args.output)
    route_path = args.routes / "route-plan.json"
    original_path = args.original_capture / "proof.json"
    extended_path = args.water_capture / "proof.json"
    package_path = args.package / "package-proof.json"
    stage_path = args.stage / "stage-proof.json"
    route, original, extended, package, stage = map(
        read_json, (route_path, original_path, extended_path, package_path, stage_path))
    require(route["format"] == "riffy-berlin-signed-city-native-route-probe-1"
            and route["navigationCaptureRun"] is False and route["engineRun"] is False
            and original["doorRoutePlanSha256"] == digest(route_path)
            and original["packageProofSha256"] == route["packageProofSha256"]
            == stage["parentPackageProofSha256"] == package["parentPackageProofSha256"]
            and original["compiledWrpSha256"] == route["compiledWrpSha256"] == stage["parentNativeWrpSha256"]
            and original["terrainArchiveSha256"] == route["terrainPboSha256"]
            and extended["preservedParentSelectionSha256"] == digest(original_path)
            and extended["compiledWrpSha256"] == package["wrp_sha256"]
            and extended["terrainArchiveSha256"] == package["archives_sha256"][TERRAIN]
            and extended["packageProofSha256"] == digest(package_path)
            and extended["compilerStageProofSha256"] == package["compilerStageProofSha256"] == digest(stage_path)
            and set(route["signedArchiveDigests"]) == set(package["archives_sha256"])
            and all(package["archives_sha256"][name] == checksum for name, checksum in route["signedArchiveDigests"].items()
                    if name != TERRAIN),
            "The inherited route geometries and current signed water package do not have the same proven ancestry")
    prior_table = args.original_capture / "required-nav-tiles.tsv"
    current_table = args.water_capture / "required-nav-tiles.tsv"
    require(digest(prior_table) == original["requiredNativeTilePlanSha256"]
            and digest(current_table) == extended["requiredNativeTilePlanSha256"]
            and tiles(prior_table) < tiles(current_table), "The inherited navigation scope differs from the verified plan")
    prior_scope = tiles(prior_table)
    archive = args.package / "release/@BerlinFull/addons" / f"berlin_city_{route['cityTile']}.pbo"
    require(digest(archive) == route["signedCityArchiveSha256"], "The exact native doors archive has changed")
    updated = dict(route)
    updated.update(terrainPboSha256=extended["terrainArchiveSha256"], compiledWrpSha256=package["wrp_sha256"],
                   packageProofSha256=digest(package_path), compilerStageProofSha256=digest(stage_path),
                   editableWrpSha256=stage["editableWrpSha256"], signedArchiveDigests=package["archives_sha256"],
                   inheritedDoorRoutePlanSha256=digest(route_path), waterCapturePlanSha256=digest(extended_path))
    with TemporaryDirectory(prefix=".berlin-water-route-probes-", dir=args.output.parent) as temp:
        destination = Path(temp) / "routes"
        capture = destination / "capture"
        capture.mkdir(parents=True)
        groups = []
        for area in route["captureGroups"]:
            group = area["group"]
            require(re.fullmatch(r"navroute[0-9]{2}", group), "Unexpected route probe group")
            source_table = args.routes / "capture" / f"{group}.tsv"
            require(digest(source_table) == area["tilesTsvSha256"]
                    and tiles(source_table) == {tuple(point) for point in area["coordinates"]} <= prior_scope,
                    f"Route group {group} differs from its unchanged native tiles")
            shutil.copyfile(source_table, capture / source_table.name)
            mission = Path("mpmissions") / f"{group}.berlinfull" / "init.c"
            before = args.routes / mission
            require(digest(before) == area["initSha256"], f"The probe script changed for {group}")
            document = before.read_text(encoding="utf-8")
            for label, old, new in (("base_terrain_pbo", route["terrainPboSha256"], updated["terrainPboSha256"]),
                                    ("wrp", route["compiledWrpSha256"], updated["compiledWrpSha256"])):
                require(document.count(f"{label}={old}") == 1, f"Missing exact base-world identifier in {group}")
                document = document.replace(f"{label}={old}", f"{label}={new}")
            target = destination / mission
            target.parent.mkdir(parents=True)
            target.write_text(document, encoding="utf-8")
            groups.append(area | {"initSha256": digest(target)})
        require(len(groups) == route["rangeCount"] and len({row["group"] for row in groups}) == len(groups),
                "The route groups were incomplete")
        write_json(destination / "route-plan.json", updated | {"captureGroups": groups})
        require_new(args.output)
        destination.rename(args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("routes", "original-capture", "water-capture", "package", "stage", "output"):
        parser.add_argument("--" + name, type=lambda value: Path(value).resolve(), required=True)
    rebind(parser.parse_args())


if __name__ == "__main__":
    main()
