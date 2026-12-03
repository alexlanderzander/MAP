#!/usr/bin/env python3
"""Verify official Berlin street corridors and prepare unsmoothed DayZ road fitting inputs."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
from itertools import pairwise
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import TemporaryDirectory

import shapely
from shapely.geometry import LineString, Point, box, shape
from shapely.ops import substring

from surveyed_road_heights import line_samples, raster_point, sample_dgm

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dayz_assets"))
from native_ground import NativeGround


MAP_ROOT = Path(__file__).resolve().parents[3]
CRS = "EPSG:25833"
CRS_URN = "urn:ogc:def:crs:EPSG::25833"
LEVEL_BRIDGE = {"BRUE", "BRIP", "FUBR"}
GROUND_STREET = {"STRA", "AUTO", "AUBA", "STFO", "STKG", "STPA", "ZUFA", "PSTR", "WIW"}
DRIVE_CLASSES = {"A", "B", "L", "S", "K", "G", "E", "P", "N"}
MASK_LAYER = ("surveyed_bridge_outline", "registered_structure", "mapped_water")
STOCK_HALF_WIDTH = 4.0
MAX_NATIVE_GRADE = 0.1
DGM_TILE = re.compile(r"DGM1_(\d{3})_(\d{4})\.zip")


def load_json(path):
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def dump_json(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)


def sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def source_file(root, record):
    path = (root / record["path"]).resolve()
    if (not path.is_relative_to(root) or path.stat().st_size != record["size"]
            or sha256(path) != record["sha256"]):
        raise ValueError(f"{path}: source checksum or path differs from the verified manifest")
    return path


def pages(root, source):
    expected = source["expected_features"]
    total = 0
    for record in source["artifacts"]:
        path = source_file(root, record)
        document = load_json(path)
        features = document["features"]
        if (document["type"] != "FeatureCollection" or document["crs"]["properties"]["name"] != CRS_URN
                or document["numberMatched"] != expected or document["numberReturned"] != len(features)
                or record["feature_count"] != len(features)):
            raise ValueError(f"{path}: incomplete or misprojected official WFS page")
        total += len(features)
        yield from features
    if total != expected:
        raise ValueError(f"Expected {expected} verified WFS features, found {total}")


def check_manifest(path):
    data = load_json(path)
    if data["version"] != 1 or data["crs"] != CRS or data["height_datum"] != "DHHN2016":
        raise ValueError(f"{path}: expected a verified Berlin source inventory in EPSG:25833 / DHHN2016")
    return data


def geometry_parts(geometry, kind):
    if not geometry.is_empty:
        if geometry.geom_type == kind:
            yield geometry
        elif geometry.geom_type.startswith("Multi") or geometry.geom_type == "GeometryCollection":
            for part in geometry.geoms:
                yield from geometry_parts(part, kind)


def layer_for(dataset, properties):
    if dataset == "bridge_areas":
        return {"1800": "surveyed_bridge_outline", "1870": "surveyed_tunnel_outline"}.get(properties.get("bwf"))
    if dataset == "structures":
        if properties.get("bauwerksart") in ("TU", "FTU"):
            return "registered_underground_structure"
        return "registered_structure"
    return "mapped_water"


def db_setup(db):
    db.executescript("""
        PRAGMA temp_store=FILE;
        PRAGMA cache_size=-8192;
        PRAGMA synchronous=OFF;
        CREATE TABLE masks (id INTEGER PRIMARY KEY, source_id TEXT, layer TEXT, geometry BLOB);
        CREATE VIRTUAL TABLE mask_bounds USING rtree(id,min_x,max_x,min_y,max_y);
        CREATE TABLE edges (id TEXT PRIMARY KEY, level INTEGER, surface_axis TEXT);
        CREATE INDEX edge_axes ON edges(level,surface_axis);
        CREATE TABLE reviews (edge TEXT PRIMARY KEY, reason TEXT NOT NULL);
        CREATE TABLE nodes (
            level INTEGER, vp TEXT, e REAL, n REAL, gap REAL, degree INTEGER, PRIMARY KEY(level,vp)
        );
        CREATE TABLE intervals (edge TEXT, ord INTEGER, record TEXT, PRIMARY KEY(edge,ord));
        CREATE TABLE samples (e INTEGER, n INTEGER, cell INTEGER, y REAL, PRIMARY KEY(e,n,cell));
    """)


def load_masks(db, root, sources, scope):
    limits = scope.buffer(STOCK_HALF_WIDTH)
    counts = Counter()
    for dataset in ("bridge_areas", "structures", "water"):
        for feature in pages(root, sources[dataset]):
            layer = layer_for(dataset, feature["properties"])
            if layer is None or feature["geometry"] is None:
                continue
            geometry = shape(feature["geometry"])
            if geometry.is_empty or not geometry.is_valid:
                raise ValueError(f"{feature['id']}: invalid official {dataset} geometry")
            hit = geometry.intersection(limits)
            if hit.is_empty:
                continue
            if layer in ("registered_structure", "registered_underground_structure", "mapped_water"):
                hit = hit.buffer(STOCK_HALF_WIDTH)
            west, south, east, north = hit.bounds
            row = db.execute("INSERT INTO masks (source_id,layer,geometry) VALUES (?,?,?)",
                             (feature["id"], layer, hit.wkb)).lastrowid
            db.execute("INSERT INTO mask_bounds VALUES (?,?,?,?,?)", (row, west, east, south, north))
            counts[layer] += 1
    return counts


def centerline_masks(db, line):
    west, south, east, north = line.bounds
    query = """SELECT source_id, layer, geometry FROM masks JOIN mask_bounds USING(id)
               WHERE min_x <= ? AND max_x >= ? AND min_y <= ? AND max_y >= ?
               ORDER BY layer, source_id"""
    return [(identifier, layer, geometry) for identifier, layer, binary in
            db.execute(query, (east, west, north, south))
            if line.intersects(geometry := shapely.from_wkb(binary))]


def masked_intervals(line, masks):
    measures = {0.0, line.length}
    blockers = [(identifier, layer, mask) for identifier, layer, mask in masks if layer in MASK_LAYER]
    below = [(identifier, layer, mask) for identifier, layer, mask in masks if layer not in MASK_LAYER]
    for _, _, mask in blockers:
        crossing = line.intersection(mask.boundary)
        measures.update(line.project(point) for point in geometry_parts(crossing, "Point"))
        for overlap in geometry_parts(crossing, "LineString"):
            measures.update(line.project(Point(overlap.coords[end])) for end in (0, -1))
    for start, end in pairwise(sorted(measures)):
        if end - start < 1e-5:
            continue
        part = substring(line, start, end)
        midpoint = line.interpolate((start + end) / 2)
        matches = [(identifier, layer) for identifier, layer, mask in blockers if mask.covers(midpoint)]
        reasons = [layer for layer in MASK_LAYER if any(tag == layer for _, tag in matches)]
        overlaps = [(identifier, layer, part.intersection(mask)) for identifier, layer, mask in below]
        shortcuts = [(identifier, layer, overlap) for identifier, layer, overlap in overlaps if overlap.length > 1e-5]
        matches.extend((identifier, layer) for identifier, layer, _ in shortcuts)
        underground = shapely.union_all([overlap for _, _, overlap in shortcuts]).length if shortcuts else 0
        yield part, reasons, [{"id": identifier, "type": layer} for identifier, layer in matches], underground


def declared_status(props):
    level = props["verkehrsebene"]
    rbs = props["strassenklasse2"]
    if level < 0 or rbs == "TUN":
        return "tunnel_native_geometry_pending"
    if level > 0 or rbs in LEVEL_BRIDGE:
        return "raised_native_geometry_pending"
    if rbs not in GROUND_STREET or props["strassenklasse"] not in DRIVE_CLASSES:
        return "needs_path_or_nonstreet_review"
    return None


def topology(db, props, line):
    level = props["verkehrsebene"]
    conn = [props["beginnt_bei_vp"], props["endet_bei_vp"]]
    if not all(isinstance(node, str) and node for node in conn):
        return None
    for node, coordinates in zip(conn, (line.coords[0], line.coords[-1]), strict=True):
        e, n = coordinates
        row = db.execute("SELECT e,n,gap FROM nodes WHERE level=? AND vp=?", (level, node)).fetchone()
        if row is None:
            db.execute("INSERT INTO nodes VALUES (?,?,?,?,0,1)", (level, node, e, n))
        else:
            offset = math.hypot(e - row[0], n - row[1])
            db.execute("UPDATE nodes SET gap=?,degree=degree+1 WHERE level=? AND vp=?",
                       (max(row[2], offset), level, node))
    return conn


def terrain_profile(db, terrain, line, source_line, origin):
    points = line_samples(line, origin)
    native = []
    drift = 0.0
    for e, n in points:
        x, z = e - origin[0], n - origin[1]
        try:
            height = terrain.height(e, n)
        except ValueError:
            return None, None, None
        drift = max(drift, source_line.distance(Point(x + origin[0], z + origin[1])))
        native.append([x, height, z])
    db.executemany("INSERT OR IGNORE INTO samples (e,n,cell) VALUES (?,?,?)", (raster_point(point) for point in points))
    grade = max(abs(a[1] - b[1]) / math.hypot(a[0] - b[0], a[2] - b[2]) for a, b in pairwise(native))
    if drift > 1e-6:
        raise ValueError(f"Source transformation drifted {drift:.10f} m from the official centerline")
    return native, grade, drift


def line_intervals(db, geometry, scope, status):
    for line in geometry_parts(geometry.intersection(scope), "LineString"):
        first = geometry.project(Point(line.coords[0]))
        last = geometry.project(Point(line.coords[-1]))
        if first > last:
            line = line.reverse()
        if status:
            yield line, [status], [], 0
        else:
            yield from masked_intervals(line, centerline_masks(db, line))


def register_edge(db, road, scope, terrain, origin):
    source_id, props = road["id"], road["properties"]
    shape_ = shape(road["geometry"]) if road["geometry"] is not None else LineString()
    if (shape_.is_empty or not shape_.is_valid or shape_.has_z
            or shape_.geom_type not in ("LineString", "MultiLineString")
            or type(props["verkehrsebene"]) is not int):
        db.execute("INSERT INTO edges(id) VALUES (?)", (source_id,))
        db.execute("INSERT INTO reviews VALUES (?,?)", (source_id, "missing_or_invalid_surveyed_axis_or_level"))
        return False
    axis = hashlib.sha256(shapely.normalize(shape_).wkb).hexdigest()
    level = props["verkehrsebene"]
    conn = topology(db, props, shape_) if shape_.geom_type == "LineString" else None
    status = declared_status(props)
    if not status:
        if db.execute("SELECT 1 FROM edges WHERE level=? AND surface_axis=?", (level, axis)).fetchone() is not None:
            status = "duplicate_native_surface_same_level"
        elif shape_.geom_type == "MultiLineString":
            status = "multipart_connectivity_review"
        elif conn is None:
            status = "missing_official_connection_point"
        elif not shape_.is_simple:
            status = "self_intersecting_source_review"
    db.execute("INSERT INTO edges VALUES (?,?,?)", (source_id, level, axis if not status else None))
    intervals = []
    for line in geometry_parts(shape_, "LineString"):
        segments = list(line_intervals(db, line, scope, status))
        segments.sort(key=lambda item: line.project(Point(item[0].coords[0])))
        intervals.extend((piece, reasons, masks, above_m, line) for piece, reasons, masks, above_m in segments)
    for order, (piece, reasons, masks, above_m, original) in enumerate(intervals, 1):
        points = [[e - origin[0], n - origin[1]] for e, n in piece.coords]
        start, end = [original.project(Point(piece.coords[index])) for index in (0, -1)]
        native, grade, drift = None, None, None
        if not reasons and piece.length > 1e-5:
            native, grade, drift = terrain_profile(db, terrain, piece, original, origin)
            if native is None:
                reasons.append("no_native_terrain_height")
            elif grade > MAX_NATIVE_GRADE:
                reasons.append("native_grade_over_10_percent")
        record = {"id": f"{source_id}-{order}", "edge": source_id,
                  "name": props.get("strassenname"), "district": props.get("bezirk"),
                  "level": props["verkehrsebene"], "direction": props["verkehrsrichtung"],
                  "rbs": props["strassenklasse2"], "sourceNodes": conn, "sourceIntervalM": [start, end],
                  "entryNode": conn[0] if conn and start < 1e-5 else None,
                  "exitNode": conn[1] if conn and original.length - end < 1e-5 else None,
                  "lengthM": piece.length, "surveyedDayzXZ": points, "nativeDayzXYZ": native,
                  "maxNativeGrade": grade, "sourceCenterlineDriftM": drift, "structures": masks,
                  "overlapAboveMappedTunnelM": above_m,
                  "reasons": reasons, "status": reasons[0] if reasons else "dry_native_fitter_candidate"}
        db.execute("INSERT INTO intervals VALUES (?,?,?)", (source_id, order, dump_json(record)))
    return bool(intervals)


def hydrate_dgm(db, manifest_path):
    manifest = check_manifest(manifest_path)
    root = manifest_path.parent.resolve()
    records = {}
    for artifact in manifest["sources"]["DGM1"]["artifacts"]:
        digits = DGM_TILE.fullmatch(Path(artifact["path"]).name)
        if digits is None:
            raise ValueError(f"Unexpected DGM1 archive name {artifact['path']}")
        tile = tuple(int(value) * 1000 for value in digits.groups())
        if tile in records:
            raise ValueError(f"Duplicate DGM1 source tile {tile}")
        records[tile] = artifact
    missing, resolved = [], 0
    for tile in db.execute("SELECT DISTINCT e,n FROM samples ORDER BY e,n").fetchall():
        if tile not in records:
            missing.append(tile)
            continue
        cells = [cell for (cell,) in db.execute("SELECT cell FROM samples WHERE e=? AND n=?", tile)]
        values = sample_dgm(source_file(root, records[tile]), tile, cells)
        db.executemany("UPDATE samples SET y=? WHERE e=? AND n=? AND cell=?",
                       ((height, *tile, cell) for cell, height in values.items() if height is not None))
        resolved += 1
    return {"readTiles": resolved, "missingTiles": missing,
            "cells": db.execute("SELECT count(*) FROM samples").fetchone()[0],
            "cellsWithDgm1": db.execute("SELECT count(y) FROM samples").fetchone()[0]}


def join_dgm(db, record, origin):
    native = record["nativeDayzXYZ"]
    if native is None:
        return
    dgm = []
    for x, _, z in native:
        cell = raster_point((x + origin[0], z + origin[1]))
        dgm.append(db.execute("SELECT y FROM samples WHERE e=? AND n=? AND cell=?", cell).fetchone()[0])
    delta = [abs(point[1] - value) for point, value in zip(native, dgm, strict=True) if value is not None]
    record["dgm1GroundY"] = dgm
    record["maxDgm1NativeHeightDeltaM"] = max(delta, default=None)


def scope_districts(path):
    data = load_json(path)
    names = {feature["properties"]["name"] for feature in data["features"]}
    identifiers = {feature["id"] for feature in data["features"]}
    if data["crs"]["properties"]["name"] != CRS_URN or len(names) != 12 or identifiers != {f"{i:02}" for i in range(1, 13)}:
        raise ValueError(f"{path}: expected normalized ALKIS coverage for all twelve districts")
    return names


def fit_plan(record):
    points = record["surveyedDayzXZ"]
    if len(points) == 2:
        # The stock fitter needs three points even when the surveyed line is straight.
        center = [(first + second) / 2 for first, second in zip(*points, strict=True)]
        points = [points[0], center, points[-1]]
    route = {"id": record["id"], "mode": "drive", "label": record["name"], "dayzPoints": points,
             "source": "official_detailnetz_dry_corridor", "criticalCrossings": []}
    return {"world": "berlinfull", "route": route}


def write_intervals(db, out, origin, districts, selected):
    lengths, by_district = Counter(), defaultdict(Counter)
    candidates = []
    drift, grade_scan, separated_tunnel_len = 0.0, 0, 0.0
    with (out / "corridors.jsonl").open("x", encoding="utf-8") as file:
        for (text,) in db.execute("SELECT record FROM intervals ORDER BY edge,ord"):
            record = json.loads(text)
            join_dgm(db, record, origin)
            state = record["status"]
            lengths[state] += record["lengthM"]
            by_district[record["district"] if record["district"] in districts else "unassigned"][state] += record["lengthM"]
            if state == "dry_native_fitter_candidate" and record["lengthM"] >= 24 and (selected is None or record["id"] == selected):
                rank = (100 <= record["lengthM"] <= 320, record["lengthM"], record["id"])
                if not candidates or rank > candidates[0][0]:
                    candidates = [(rank, record)]
            grade_scan += int(record["nativeDayzXYZ"] is not None)
            drift = max(drift, record["sourceCenterlineDriftM"] or 0)
            separated_tunnel_len += record["overlapAboveMappedTunnelM"]
            file.write(dump_json(record) + "\n")
    if selected and not candidates:
        raise ValueError(f"Selected fitting corridor {selected!r} is unavailable")
    if candidates:
        (out / "fit-route.json").write_text(dump_json(fit_plan(candidates[0][1])) + "\n", encoding="utf-8")
    return {"metersByStatus": lengths, "metersByDistrictAndStatus": {key: by_district[key] for key in districts | {"unassigned"}},
            "checkedNativeProfiles": grade_scan, "maxSourceCenterlineDriftM": drift,
            "groundMetersAboveMappedTunnelFootprints": separated_tunnel_len,
            "fitRouteId": candidates[0][1]["id"] if candidates else None}


def plan(connection, args):
    source = check_manifest(args.source)
    source_root = args.source.parent.resolve()
    extent = source["bounds"]
    frame = load_json(MAP_ROOT / "DataSources" / "berlin_dayz_area.json")["bbox"]
    scope = box(*extent)
    if source["origin"] != frame[:2] or not box(*frame).covers(scope):
        raise ValueError("Detailnetz capture is outside the Berlin map frame")
    districts = scope_districts(args.districts)
    db_setup(connection)
    masks = load_masks(connection, source_root, source["sources"], scope)
    roads_in_scope = 0
    with NativeGround(args.terrain_wrp, frame) as terrain:
        for feature in pages(source_root, source["sources"]["roads"]):
            roads_in_scope += int(register_edge(connection, feature, scope, terrain, frame))
            if roads_in_scope % 1024 == 0:
                connection.commit()
    connection.commit()
    if args.dgm is None:
        dgm = None
    else:
        dgm = hydrate_dgm(connection, args.dgm)
    args.out.mkdir()
    proof = write_intervals(connection, args.out, frame, districts, args.fit_id)
    with (args.out / "connections.jsonl").open("x", encoding="utf-8") as file:
        for level, vp, e, n, gap, degree in connection.execute("SELECT * FROM nodes ORDER BY level,vp"):
            file.write(dump_json({"level": level, "node": vp, "anchorUtm": [e, n], "sourceEndpointOffsetM": gap,
                                  "degree": degree}) + "\n")
    with (args.out / "source-reviews.jsonl").open("x", encoding="utf-8") as file:
        for edge, reason in connection.execute("SELECT edge,reason FROM reviews ORDER BY edge"):
            file.write(dump_json({"edge": edge, "reason": reason}) + "\n")
    proof.update({"format": "berlin-detailnetz-native-corridors-1", "world": "berlinfull",
                  "sourceEdges": source["sources"]["roads"]["expected_features"], "edgesInScope": roads_in_scope,
                  "sourceEdgesForReview": connection.execute("SELECT count(*) FROM reviews").fetchone()[0],
                  "extentUtm": extent, "districtBoundariesSha256": sha256(args.districts),
                  "verifiedSourceManifestSha256": sha256(args.source), "terrainWrpSha256": sha256(args.terrain_wrp),
                  "dgmManifestSha256": sha256(args.dgm) if args.dgm else None,
                  "dgmSampleSummary": dgm, "maskFeatures": masks,
                  "sameLevelNodeGapsOver1cm": connection.execute(
                      "SELECT count(*) FROM nodes WHERE gap>0.01").fetchone()[0],
                  "maxSameLevelNodeGapM": connection.execute("SELECT max(gap) FROM nodes").fetchone()[0],
                  "stockHalfWidthM": STOCK_HALF_WIDTH, "stockWidthProvenance": "road_fit_working_envelope_unsurveyed",
                  "status": "source_profile_only_native_road_width_pose_and_junctions_pending"})
    (args.out / "detailnetz-manifest.json").write_text(dump_json(proof) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path, help="Verified capture with roads, water, bridge_areas and structures")
    parser.add_argument("--terrain-wrp", required=True, type=Path)
    parser.add_argument("--districts", required=True, type=Path)
    parser.add_argument("--dgm", type=Path, help="Verified DGM1 capture to sample the overlapping 1 m cells")
    parser.add_argument("--fit-id", help="Export this specific dry corridor for the existing native road fitter")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.out.exists() or args.out.is_symlink():
        parser.error("--out must be a new directory")
    with TemporaryDirectory(prefix="detailnetz-road-plan-") as directory, closing(
            sqlite3.connect(Path(directory) / "roads.sqlite")) as db:
        plan(db, args)


if __name__ == "__main__":
    main()
