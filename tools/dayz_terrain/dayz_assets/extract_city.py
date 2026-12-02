#!/usr/bin/env python3
"""Prepare official CityGML building exteriors and ground floors in bounded map tiles."""

import argparse
from collections import Counter
from contextlib import nullcontext
import hashlib
import json
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import BadZipFile

import shapely
from shapely import affinity
from shapely.geometry import Polygon, box, mapping, shape

from city_interiors import generate, triangulated
from citygml import BLDG, GML, buildings, ground_polygons, rings
from extract_models import mesh_surfaces
from lod2 import ATTRIBUTION, FEED_URL, LICENSE, ROOT, TILE_URL, archive_for, load_catalog, select_tiles
from native_ground import NativeGround


TILE_PATTERN = re.compile(r"LoD2_(\d{3})_(\d{4})")
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,41}")
PROJECTION = "EPSG:25833"
VERTICAL_DATUM = "DHHN2016"


def tile_record(name):
    match = TILE_PATTERN.fullmatch(name)
    if not match:
        raise ValueError(f"Invalid Berlin CityGML tile name {name!r}")
    e, n = (int(value) * 1000 for value in match.groups())
    return name, f"{FEED_URL.removesuffix('0.atom')}{name}.zip", (e, n, e + 1000, n + 1000)


def feature_geometry(path):
    if path is None:
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    projection = data.get("crs", {}).get("properties", {}).get("name")
    if data["type"] != "FeatureCollection" or projection not in (PROJECTION, "urn:ogc:def:crs:EPSG::25833"):
        raise ValueError(f"{path}: expected a GeoJSON FeatureCollection tagged EPSG:25833")
    if data.get("numberMatched", len(data["features"])) != len(data["features"]):
        raise ValueError(f"{path}: server returned a partial feature collection")
    return [(feature.get("properties", {}), shape(feature["geometry"]))
            for feature in data["features"] if feature.get("geometry") is not None]


def alkis_outlines(path):
    grouped = {}
    for props, polygon in feature_geometry(path):
        key = props.get("uuid")
        if key and polygon.is_valid and polygon.geom_type in ("Polygon", "MultiPolygon"):
            grouped.setdefault(key.casefold(), []).append(polygon)
    return {key: shapely.union_all(parts) for key, parts in grouped.items()}


def source_footprint(building, fallback):
    parsed = [list(rings(polygon)) for polygon in ground_polygons(building)]
    polygons = [Polygon([point[:2] for point in sides[0]], [[point[:2] for point in ring] for ring in sides[1:]])
                for sides in parsed if sides and len(sides[0]) >= 3]
    invalid = any(not part.is_valid for part in polygons)
    if polygons and not invalid:
        return shapely.union_all(polygons), "citygml_ground_surface"
    if fallback is not None:
        return fallback, "alkis_uuid_polygon"
    return None, "invalid_surveyed_ground_polygon" if invalid else "missing_surveyed_ground_polygon"


def ground_elevations(building, basis):
    if basis == "citygml_ground_surface":
        return [y for polygon in ground_polygons(building) for ring in rings(polygon) for _, _, y in ring]
    # ALKIS supplies a footprint only. The lowest original LoD2 wall vertex supplies the absolute anchor.
    heights = [y for wall in building.iter(BLDG + "WallSurface")
               for polygon in wall.iter(GML + "Polygon") for ring in rings(polygon) for _, _, y in ring]
    return [min(heights)] if heights else []


def local_outline(points):
    return [(round(x, 4), round(z, 4)) for x, z in points]


def model_for(building, tile, footprint, basis, frame, blocked, roads, terrain):
    identifier = building.get(GML + "id", "")
    surveyed = ground_elevations(building, basis)
    if not surveyed:
        return None, "missing_source_wall_or_ground_elevation"
    west, south, east, north = footprint.bounds
    origin = (round((west + east) / 2, 4), round((south + north) / 2, 4), round(min(surveyed), 4))
    os_x, os_z, os_h = origin
    face_mesh = mesh_surfaces(building, origin, preserve_kind=True)
    original_top = max((value[2] for part in face_mesh for value in part["vertices"]), default=0)
    if not face_mesh or original_top <= 0.1:
        return None, "missing_usable_dayz_visual_geometry"
    local = affinity.translate(footprint, xoff=-os_x, yoff=-os_z)
    collisions = triangulated(local)
    if not collisions:
        return None, "no_supported_collision_triangulation"
    dayz = (round(os_x - frame[0], 4), os_h, round(os_z - frame[1], 4))
    name = "berlin_" + identifier.lower().replace("-", "_")
    model = {
        "name": name, "cityGmlId": identifier, "tile": tile, "originUtm": origin, "dayzXYZ": dayz,
        "nativeModelPath": f"riffy\\berlinfull\\models\\city\\{tile.lower()}\\{name}.p3d",
        "className": "Land_" + name,
        "collisionBottom": -0.5, "collisionTop": original_top,
        "collisionComponents": [local_outline(part) for part in collisions], "visualSurfaces": face_mesh,
        "footprintUtm": mapping(footprint), "footprintBasis": basis,
        "footprintAreaMetresSquared": round(footprint.area, 4),
        "groundHeightRangeM": round(max(surveyed) - min(surveyed), 4),
    }
    if basis == "citygml_ground_surface":
        room, reason = generate(model, local, lambda candidate: blocked(affinity.translate(candidate, xoff=os_x, yoff=os_z)),
                                lambda candidate: roads(affinity.translate(candidate, xoff=os_x, yoff=os_z)), terrain)
    else:
        room, reason = None, "alkis_footprint_requires_ground_floor_survey"
    if room is None:
        model["interior"] = {"status": "exterior_only", "reason": reason}
    else:
        model.update(room)
        model["collisionComponents"] = [local_outline(part) for part in model["collisionComponents"]]
        for slot in model["interior"]["lootSlots"]:
            east, north, up = slot["localXYZ"]
            slot["dayzXYZ"] = [round(dayz[0] + east, 4), round(dayz[1] + up, 4), round(dayz[2] + north, 4)]
    return model, None


def write_json(path, content):
    with path.open("w", encoding="utf-8") as target:
        json.dump(content, target, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        target.write("\n")


def road_lookup(path):
    roads = [geometry for _, geometry in feature_geometry(path) if geometry.geom_type in ("LineString", "MultiLineString")]
    tree = shapely.STRtree(roads)
    return (lambda point: point.distance(roads[tree.nearest(point)])) if roads else (lambda _: 0.0)


def prepare_tile(tile, bounds, url, archive_path, output, frame, selected, fallback, roads, terrain, seen, names):
    footprints = {}
    for building in buildings(archive_path):
        identifier = building.get(GML + "id", "")
        if not IDENTIFIER.fullmatch(identifier):
            continue
        if identifier in footprints:
            raise ValueError(f"{tile}: duplicate CityGML ID {identifier} in one archive")
        outline, basis = source_footprint(building, fallback.get(identifier.casefold()))
        footprints[identifier] = (outline, basis)
    neighbors = [(identifier, polygon) for identifier, (polygon, _) in footprints.items()
                 if polygon is not None and not polygon.is_empty]
    index = shapely.STRtree([polygon for _, polygon in neighbors])
    tile_zone = box(*bounds)
    counters = Counter()
    models = []
    issues = []
    new_seen, new_names = {}, set()
    for building in buildings(archive_path):
        identifier = building.get(GML + "id", "")
        counters["sourceBuildings"] += 1
        if not IDENTIFIER.fullmatch(identifier):
            issues.append({"id": identifier, "reason": "invalid_or_overlong_official_id"})
            continue
        polygon, basis = footprints[identifier]
        if polygon is None or polygon.is_empty:
            issues.append({"id": identifier, "reason": basis})
            continue
        if not polygon.intersects(selected):
            counters["outsideRequestedBounds"] += 1
            continue
        digest = hashlib.sha256(shapely.to_wkb(shapely.normalize(polygon)))
        digest.update(ElementTree.tostring(building, encoding="utf-8"))
        fingerprint = digest.digest()
        if identifier in seen:
            if seen[identifier] != fingerprint:
                issues.append({"id": identifier, "reason": "conflicting_official_geometry_across_tiles"})
            else:
                counters["repeatedOfficialSourceRecords"] += 1
            continue
        native_name = "berlin_" + identifier.lower().replace("-", "_")
        if native_name in names or native_name in new_names:
            issues.append({"id": identifier, "reason": "native_name_conflicts_with_another_official_id"})
            continue

        def blocked(candidate):
            # Approaches beyond the available neighbor tile receive no exterior access claim.
            return not tile_zone.covers(candidate) or any(neighbors[item][0] != identifier
                   and neighbors[item][1].intersection(candidate).area > 1e-5
                   for item in index.query(candidate, predicate="intersects"))

        model, reason = model_for(building, tile, polygon, basis, frame, blocked, roads, terrain)
        if model is None:
            issues.append({"id": identifier, "reason": reason})
            continue
        new_seen[identifier] = fingerprint
        new_names.add(native_name)
        models.append(model)
    models.sort(key=lambda model: model["name"])
    interiors = Counter(model["interior"].get("reason", model["interior"]["status"]) for model in models)
    counters["interiorCandidates"] = sum(model["interior"]["status"] != "exterior_only" for model in models)
    counters["fullGroundFloorCandidates"] = sum(model["interior"].get("mode") == "ground_floor" for model in models)
    counters["localizedEntryRoomCandidates"] = sum(model["interior"].get("mode") == "entry_room" for model in models)
    counters["lootSlots"] = sum(len(model["interior"].get("lootSlots", ())) for model in models)
    counters["exportedBuildings"] = len(models)
    counters["sourceIssues"] = len(issues)
    with archive_path.open("rb") as archive:
        source_hash = hashlib.file_digest(archive, "sha256").hexdigest()
    tile_report = {"tile": tile, "bounds": bounds, "sourceUrl": url, "sourceSha256": source_hash,
                   "counts": dict(counters), "interiorReasons": dict(sorted(interiors.items())),
                   "issues": sorted(issues, key=lambda report: (report["reason"], report["id"]))}
    stage = output / tile
    stage.mkdir()
    origin = [(bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2, 0]
    write_json(stage / "geometry.json", {"crs": PROJECTION, "verticalCrs": VERTICAL_DATUM, "axes": "x_east_y_north_z_up_metres",
               "originUtm": origin, "attribution": ATTRIBUTION, "license": LICENSE, "buildings": models})
    native_index = [{"id": model["cityGmlId"], "name": model["name"], "model": model["nativeModelPath"],
                     "className": model["className"],
                     "dayzXYZ": model["dayzXYZ"], "footprintUtm": model["footprintUtm"],
                     "footprintBasis": model["footprintBasis"], "interior": model["interior"]} for model in models]
    write_json(stage / "placements.json", {"world": "berlinfull", "tile": tile, "crs": PROJECTION, "buildings": native_index})
    write_json(stage / "coverage.json", tile_report)
    tile_report["geometry"] = f"{tile}/geometry.json"
    tile_report["placements"] = f"{tile}/placements.json"
    return {key: value for key, value in tile_report.items() if key != "issues"}, new_seen, new_names


def export(args):
    frame = json.loads((ROOT / "DataSources/berlin_dayz_area.json").read_text(encoding="utf-8"))["bbox"]
    requested = args.bounds or frame
    if not all(map(math.isfinite, requested)) or not (frame[0] <= requested[0] < requested[2] <= frame[2]
            and frame[1] <= requested[1] < requested[3] <= frame[3]):
        raise ValueError("Requested EPSG:25833 window must fit inside the BerlinFull native map")
    options = [tile_record(tile) for tile in args.tile] if args.tile else select_tiles(load_catalog(args.feed), requested, False)
    if len({name for name, _, _ in options}) != len(options):
        raise ValueError("Each official tile may be requested only once")
    if args.download:
        args.cache.mkdir(parents=True, exist_ok=True)
    fallback = alkis_outlines(args.alkis)
    roads = road_lookup(args.roads)
    selected = box(*requested)
    seen, names, errors, records = {}, set(), [], []
    with NativeGround(args.terrain_wrp, frame) if args.terrain_wrp else nullcontext(None) as terrain:
        args.out.mkdir(parents=True, exist_ok=False)
        for tile, source, bounds in sorted(options):
            if TILE_URL.fullmatch(source) is None:
                raise ValueError(f"{tile}: source is not an official Berlin CityGML archive")
            try:
                archive = archive_for(tile, source, args.cache, offline=not args.download)
                # Flush each tile separately; no city-wide meshes remain resident.
                with TemporaryDirectory(dir=args.out) as temp:
                    record, new_seen, new_names = prepare_tile(
                        tile, bounds, source, archive, Path(temp), frame, selected, fallback, roads, terrain, seen, names,
                    )
                    (Path(temp) / tile).rename(args.out / tile)
                seen.update(new_seen)
                names.update(new_names)
                records.append(record)
                print(f"{tile}: {record['counts']['exportedBuildings']} buildings, "
                      f"{record['counts']['interiorCandidates']} proposed interiors", flush=True)
            except (OSError, ValueError, BadZipFile, ElementTree.ParseError, shapely.GEOSException) as error:
                errors.append({"tile": tile, "reason": str(error)})
        terrain_sha = hashlib.sha256(terrain.wrp).hexdigest() if terrain is not None else None
    counts = Counter()
    for record in records:
        counts.update(record["counts"])
    write_json(args.out / "manifest.json", {"format": "berlin-absolute-city-buildings-1", "world": "berlinfull",
               "crs": PROJECTION, "verticalCrs": VERTICAL_DATUM, "dayzOriginUtm": frame[:2], "requestedBounds": requested,
               "sourceFeed": FEED_URL, "license": LICENSE, "attribution": ATTRIBUTION,
               "expectedTiles": len(options), "completedTiles": len(records), "tiles": records, "errors": errors,
               "counts": dict(counts), "sourceComplete": not errors and counts["sourceIssues"] == 0,
               "terrainWrpSha256": terrain_sha,
               "status": "source_checked_native_validation_pending"})
    return 1 if errors else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True, help="Directory with official LoD2_*.zip archives")
    parser.add_argument("--out", type=Path, required=True, help="New output directory")
    parser.add_argument("--tile", action="append", default=[], help="Select a single official tile without querying the catalog")
    parser.add_argument("--bounds", type=float, nargs=4, help="EPSG:25833 west south east north")
    parser.add_argument("--feed", type=Path, help="Cached official ATOM catalog (used without --tile)")
    parser.add_argument("--download", action="store_true", help="Download missing official archives into cache")
    parser.add_argument("--alkis", type=Path, help="Complete projected official building GeoJSON for exact UUID fallback")
    parser.add_argument("--roads", type=Path, help="Projected public road centerlines to prefer nearer entrances")
    parser.add_argument("--terrain-wrp", type=Path, help="Exact editable BerlinFull WRP whose 12 m terrain supports the indoor floor")
    raise SystemExit(export(parser.parse_args()))


if __name__ == "__main__":
    main()
