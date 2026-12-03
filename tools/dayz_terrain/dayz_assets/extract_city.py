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
import sqlite3
from tempfile import TemporaryDirectory
from xml.etree import ElementTree
from zipfile import BadZipFile

import shapely
from shapely import affinity
from shapely.geometry import Polygon, box, mapping, shape

from alkis_index import FootprintIndex, RECEIPT as ALKIS_RECEIPT
from city_batch import IdentityIndex, freeze_tile, initialize, locked_output, plan_for, restore_tile, sha256, write_json
from city_interiors import generate, triangulated
from citygml import BLDG, GML, buildings, ground_polygons, rings
from extract_models import mesh_surfaces
from lod2 import ATTRIBUTION, FEED_URL, LICENSE, ROOT, TILE_URL, archive_for, load_catalog, select_tiles
from native_ground import NativeGround


TILE_PATTERN = re.compile(r"LoD2_(\d{3})_(\d{4})")
IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,41}")
PROJECTION = "EPSG:25833"
VERTICAL_DATUM = "DHHN2016"
ALKIS_NEIGHBOR_HALO_M = 16.0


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
        if isinstance(key, str) and key and polygon.is_valid and polygon.geom_type in ("Polygon", "MultiPolygon"):
            grouped.setdefault(key, []).append(polygon)
    return {key: shapely.union_all(parts) for key, parts in grouped.items()}


def source_footprint(building, fallback):
    try:
        parsed = [list(rings(polygon)) for polygon in ground_polygons(building)]
        polygons = [Polygon([point[:2] for point in sides[0]], [[point[:2] for point in ring] for ring in sides[1:]])
                    for sides in parsed if sides and len(sides[0]) >= 3]
        invalid = any(not part.is_valid for part in polygons)
        if polygons and not invalid:
            return shapely.union_all(polygons), "citygml_ground_surface"
    except (ValueError, shapely.GEOSException):
        invalid = True
    try:
        outline = fallback.get(building.get(GML + "id", ""))
    except ValueError:
        return None, "conflicting_surveyed_alkis_uuid"
    if outline is not None:
        return outline, "alkis_uuid_polygon"
    return None, "invalid_surveyed_ground_polygon" if invalid else "missing_surveyed_ground_polygon"


def alkis_plan_input(index, requested):
    west, south, east, north = index.bounds
    w, s, e, n = requested
    if not (west <= w < e <= east and south <= s < n <= north):
        raise ValueError("The ALKIS footprint index must cover the requested EPSG:25833 window")
    receipt = (index.directory / ALKIS_RECEIPT).read_bytes()
    if json.loads(receipt) != index.receipt:
        raise ValueError("The ALKIS index receipt changed while opening the building batch")
    return {
        "receiptSha256": hashlib.sha256(receipt).hexdigest(),
        "databaseSha256": index.receipt["sha256"],
        "sourceManifestSha256": index.receipt["input"]["sourceManifestSha256"],
        "bounds": list(index.bounds),
        "neighborHaloMetres": ALKIS_NEIGHBOR_HALO_M,
    }


def ground_elevations(building, basis):
    if basis == "citygml_ground_surface":
        return [y for polygon in ground_polygons(building) for ring in rings(polygon) for _, _, y in ring]
    # ALKIS supplies a footprint only. The lowest original LoD2 wall vertex supplies the absolute anchor.
    heights = [y for wall in building.iter(BLDG + "WallSurface")
               for polygon in wall.iter(GML + "Polygon") for ring in rings(polygon) for _, _, y in ring]
    return [min(heights)] if heights else []


def local_outline(points):
    return [(round(x, 4), round(z, 4)) for x, z in points]


def model_for(building, name, tile, footprint, basis, frame, blocked, roads, terrain):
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


def road_lookup(path):
    roads = [geometry for _, geometry in feature_geometry(path) if geometry.geom_type in ("LineString", "MultiLineString")]
    tree = shapely.STRtree(roads)
    return (lambda point: point.distance(roads[tree.nearest(point)])) if roads else (lambda _: 0.0)


def prepare_tile(tile, bounds, url, archive_path, output, frame, selected, fallback, roads, terrain, identities, audit):
    footprints = {}
    if not audit:
        for building in buildings(archive_path):
            identifier = building.get(GML + "id", "")
            if not IDENTIFIER.fullmatch(identifier):
                continue
            if identifier in footprints:
                raise ValueError(f"{tile}: duplicate CityGML ID {identifier} in one archive")
            footprints[identifier] = source_footprint(building, fallback)
    neighbors = [(identifier, polygon) for identifier, (polygon, _) in footprints.items()
                 if polygon is not None and not polygon.is_empty]
    counters = Counter()
    if not audit and isinstance(fallback, FootprintIndex):
        local_identifiers = {identifier for identifier, _ in neighbors}
        for entry in fallback.query(bounds, halo=ALKIS_NEIGHBOR_HALO_M, require_complete=False):
            if entry.uuid not in local_identifiers:
                neighbors.append((entry.uuid, entry.geometry))
                counters["alkisNeighborFootprints"] += 1
    index = shapely.STRtree([polygon for _, polygon in neighbors])
    tile_zone = box(*bounds)
    models = []
    issues = []
    tile_ids, new_names, new_identities = set(), set(), []
    for building in buildings(archive_path):
        identifier = building.get(GML + "id", "")
        counters["sourceBuildings"] += 1
        if not IDENTIFIER.fullmatch(identifier):
            issues.append({"id": identifier, "reason": "invalid_or_overlong_official_id"})
            continue
        if identifier in tile_ids:
            raise ValueError(f"{tile}: duplicate CityGML ID {identifier} in one archive")
        tile_ids.add(identifier)
        if audit:
            polygon, basis = source_footprint(building, fallback)
        else:
            polygon, basis = footprints[identifier]
        if polygon is None or polygon.is_empty:
            issues.append({"id": identifier, "reason": basis})
            continue
        if not polygon.intersects(selected):
            counters["outsideRequestedBounds"] += 1
            continue
        digest = hashlib.sha256(shapely.to_wkb(shapely.normalize(polygon)))
        digest.update(ElementTree.tostring(building, encoding="utf-8"))
        fingerprint = digest.hexdigest()
        previous = identities.fingerprint(identifier)
        if previous is not None:
            if previous != fingerprint:
                issues.append({"id": identifier, "reason": "conflicting_official_geometry_across_tiles"})
            else:
                counters["repeatedOfficialSourceRecords"] += 1
            continue
        native_name = "berlin_" + identifier.lower().replace("-", "_")
        if native_name in new_names or identities.has_model(native_name):
            # Distinct surveyed IDs can vary only by case. DayZ class and asset names cannot.
            suffix = hashlib.blake2s(identifier.encode("ascii"), digest_size=8).hexdigest()
            native_name = f"{native_name[:36]}_{suffix}"
            if native_name in new_names or identities.has_model(native_name):
                raise ValueError(f"{tile}: distinct official IDs share the native name {native_name}")
            counters["disambiguatedNativeNames"] += 1

        def blocked(candidate):
            # Approaches beyond the available neighbor tile receive no exterior access claim.
            return not tile_zone.covers(candidate) or any(neighbors[item][0] != identifier
                   and neighbors[item][1].intersection(candidate).area > 1e-5
                   for item in index.query(candidate, predicate="intersects"))

        if not audit:
            try:
                model, reason = model_for(building, native_name, tile, polygon, basis, frame, blocked, roads, terrain)
            except (ValueError, shapely.GEOSException) as error:
                issues.append({"id": identifier, "reason": "unusable_building_geometry", "detail": str(error)})
                continue
            if model is None:
                issues.append({"id": identifier, "reason": reason})
                continue
            models.append(model)
        counters["uniqueSourceFootprints"] += 1
        if basis == "alkis_uuid_polygon":
            counters["alkisUuidFootprints"] += 1
        new_identities.append((identifier, fingerprint, native_name))
        new_names.add(native_name)
    models.sort(key=lambda model: model["name"])
    interiors = Counter(model["interior"].get("reason", model["interior"]["status"]) for model in models)
    counters["interiorCandidates"] = sum(model["interior"]["status"] != "exterior_only" for model in models)
    counters["fullGroundFloorCandidates"] = sum(model["interior"].get("mode") == "ground_floor" for model in models)
    counters["localizedEntryRoomCandidates"] = sum(model["interior"].get("mode") == "entry_room" for model in models)
    counters["lootSlots"] = sum(len(model["interior"].get("lootSlots", ())) for model in models)
    counters["exportedBuildings"] = len(models)
    counters["sourceIssues"] = len(issues)
    tile_report = {"tile": tile, "bounds": bounds, "sourceUrl": url, "sourceSha256": sha256(archive_path),
                   "counts": dict(counters), "interiorReasons": dict(sorted(interiors.items())),
                   "issues": sorted(issues, key=lambda report: (report["reason"], report["id"]))}
    stage = output / tile
    stage.mkdir()
    write_json(stage / "coverage.json", tile_report)
    if not audit:
        origin = [(bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2, 0]
        write_json(stage / "geometry.json", {"crs": PROJECTION, "verticalCrs": VERTICAL_DATUM, "axes": "x_east_y_north_z_up_metres",
                   "originUtm": origin, "attribution": ATTRIBUTION, "license": LICENSE, "buildings": models})
        native_index = [{"id": model["cityGmlId"], "name": model["name"], "model": model["nativeModelPath"],
                         "className": model["className"],
                         "dayzXYZ": model["dayzXYZ"], "footprintUtm": model["footprintUtm"],
                         "footprintBasis": model["footprintBasis"], "interior": model["interior"]} for model in models]
        write_json(stage / "placements.json", {"world": "berlinfull", "tile": tile, "crs": PROJECTION, "buildings": native_index})
        tile_report["geometry"] = f"{tile}/geometry.json"
        tile_report["placements"] = f"{tile}/placements.json"
    return {key: value for key, value in tile_report.items() if key != "issues"}, new_identities


def process_batch(args, options, frame, selected, fallback, roads, terrain):
    seen_gap = False
    for tile, _, _ in options:
        present = (args.out / tile).exists() or (args.out / tile).is_symlink()
        if seen_gap and present:
            raise ValueError(f"{tile}: completed tiles must form a continuous prefix of the batch")
        seen_gap |= not present
    new_tiles = 0
    records, errors = [], []
    with TemporaryDirectory(prefix=".city-index-", dir=args.out) as temp, IdentityIndex(Path(temp) / "official.sqlite") as index:
        for tile, source, bounds in options:
            destination = args.out / tile
            existing = destination.is_dir()
            if not existing and args.max_tiles is not None and new_tiles >= args.max_tiles:
                break
            try:
                archive = archive_for(tile, source, args.cache, offline=existing or not args.download)
                if existing:
                    record = restore_tile(destination, (tile, source, bounds), archive, index, args.audit_only)
                else:
                    with TemporaryDirectory(prefix=".city-tile-", dir=args.out) as temporary:
                        folder = Path(temporary)
                        record, identities = prepare_tile(
                            tile, bounds, source, archive, folder, frame, selected, fallback, roads, terrain,
                            index, args.audit_only,
                        )
                        freeze_tile(folder / tile, record, identities, args.audit_only)
                        index.add(identities)
                        (folder / tile).rename(destination)
                    new_tiles += 1
                records.append(record)
                verb = "verified" if existing else "processed"
                print(f"{tile}: {verb}; {record['counts'].get('uniqueSourceFootprints', 0)} footprints, "
                      f"{record['counts']['interiorCandidates']} proposed interiors", flush=True)
            except (OSError, ValueError, KeyError, sqlite3.IntegrityError, BadZipFile, ElementTree.ParseError,
                    shapely.GEOSException) as error:
                errors.append({"tile": tile, "reason": str(error)})
                break
    return records, errors


def export(args):
    frame = json.loads((ROOT / "DataSources/berlin_dayz_area.json").read_text(encoding="utf-8"))["bbox"]
    requested = args.bounds or frame
    if not all(map(math.isfinite, requested)) or not (frame[0] <= requested[0] < requested[2] <= frame[2]
            and frame[1] <= requested[1] < requested[3] <= frame[3]):
        raise ValueError("Requested EPSG:25833 window must fit inside the BerlinFull native map")
    if not args.tile and (args.resume or args.max_tiles is not None or args.audit_only) and args.feed is None:
        raise ValueError("Use the pinned local --feed for an offline audit or a resumable catalog batch")
    options = sorted([tile_record(tile) for tile in args.tile] if args.tile else
                     select_tiles(load_catalog(args.feed), requested, False))
    if not options or len({name for name, _, _ in options}) != len(options):
        raise ValueError("Choose at least one official tile and request each one only once")
    for tile, source, _ in options:
        if TILE_URL.fullmatch(source) is None:
            raise ValueError(f"{tile}: source is not an official Berlin CityGML archive")
    if args.max_tiles is not None and args.max_tiles < 1:
        raise ValueError("--max-tiles must be positive")
    if args.audit_only and (args.terrain_wrp or args.roads):
        raise ValueError("A source-only audit uses official footprints and does not accept terrain or roads")
    index_path = getattr(args, "alkis_index", None)
    if args.alkis is not None and index_path is not None:
        raise ValueError("Choose only one of --alkis or --alkis-index")
    with FootprintIndex(index_path) if index_path else nullcontext(None) as index:
        source = alkis_plan_input(index, requested) if index is not None else None
        plan = plan_for(args, requested, options, frame, source)
        initialize(args.out, plan, args.resume)
        with locked_output(args.out):
            fallback = index if index is not None else alkis_outlines(args.alkis)
            return write_batch(args, options, plan, frame, requested, fallback)


def write_batch(args, options, plan, frame, requested, fallback):
    if args.download:
        args.cache.mkdir(parents=True, exist_ok=True)
    roads = road_lookup(args.roads)
    selected = box(*requested)
    with NativeGround(args.terrain_wrp, frame) if args.terrain_wrp else nullcontext(None) as terrain:
        records, errors = process_batch(args, options, frame, selected, fallback, roads, terrain)
    counts = Counter()
    for record in records:
        counts.update(record["counts"])
    next_tile = options[len(records)][0] if len(records) < len(options) else None
    write_json(args.out / "manifest.json", {"format": "berlin-absolute-city-buildings-1", "world": "berlinfull", "mode": plan["mode"],
               "crs": PROJECTION, "verticalCrs": VERTICAL_DATUM, "dayzOriginUtm": frame[:2], "requestedBounds": requested,
               "sourceFeed": FEED_URL, "license": LICENSE, "attribution": ATTRIBUTION,
               "expectedTiles": len(options), "completedTiles": len(records), "nextTile": next_tile,
               "tiles": records, "errors": errors, "counts": dict(counts),
               "sourceComplete": next_tile is None and not errors and counts["sourceIssues"] == 0,
               "terrainWrpSha256": plan["terrainWrpSha256"],
               **({"alkisIndex": plan["alkisIndex"]} if "alkisIndex" in plan else {}),
               "status": "tile_processing_pending" if next_tile else "source_checked_native_validation_pending"})
    return 1 if errors else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True, help="Directory with official LoD2_*.zip archives")
    parser.add_argument("--out", type=Path, required=True, help="New output directory or existing matching batch with --resume")
    parser.add_argument("--tile", action="append", default=[], help="Select a single official tile without querying the catalog")
    parser.add_argument("--bounds", type=float, nargs=4, help="EPSG:25833 west south east north")
    parser.add_argument("--feed", type=Path, help="Cached official ATOM catalog (used without --tile)")
    parser.add_argument("--download", action="store_true", help="Download missing official archives into cache")
    parser.add_argument("--audit-only", action="store_true", help="Check official footprint coverage without constructing meshes")
    parser.add_argument("--resume", action="store_true", help="Verify and reuse completed tiles in the same output directory")
    parser.add_argument("--max-tiles", type=int, help="Process at most this many new tiles during this run")
    alkis = parser.add_mutually_exclusive_group()
    alkis.add_argument("--alkis", type=Path, help="Complete projected official building GeoJSON for exact UUID fallback")
    alkis.add_argument("--alkis-index", type=Path, help="Verified ALKIS footprint index with exact UUIDs and tile halo queries")
    parser.add_argument("--roads", type=Path, help="Projected public road centerlines to prefer nearer entrances")
    parser.add_argument("--terrain-wrp", type=Path, help="Exact editable BerlinFull WRP whose 12 m terrain supports the indoor floor")
    raise SystemExit(export(parser.parse_args()))


if __name__ == "__main__":
    main()
