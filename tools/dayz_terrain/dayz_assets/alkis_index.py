#!/usr/bin/env python3
"""Verify and index Berlin ALKIS building WFS pages for bounded footprint queries."""

import argparse
from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import re
import sqlite3
from urllib.parse import parse_qs, urlsplit

import shapely
from shapely.geometry import box, shape

from city_batch import locked_output, sha256, write_json


VERSION = 1
CRS = "EPSG:25833"
WFS_CRS = "urn:ogc:def:crs:EPSG::25833"
ORIGIN = (368000, 5796000)
FRAME = (*ORIGIN, ORIGIN[0] + 49152, ORIGIN[1] + 49152)
WFS_PATH = "/services/wfs/alkis"
WFS_LAYER = "alkis:gebaeudeflaechen"
PAGE_CAP = 3000
MAX_PAGE_BYTES = 32 * 1024 * 1024
SHA = re.compile(r"[0-9a-f]{64}")
IDENTITY = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
DATABASE = "footprints.sqlite"
RECEIPT = "footprint-index.json"
SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE metadata (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE pages (
    ordinal INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    sha256 TEXT NOT NULL,
    features INTEGER NOT NULL,
    valid INTEGER NOT NULL,
    invalid INTEGER NOT NULL,
    missing INTEGER NOT NULL
);
CREATE TABLE footprints (
    id INTEGER PRIMARY KEY,
    feature_id TEXT NOT NULL UNIQUE,
    uuid TEXT COLLATE BINARY,
    source_page INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('valid', 'invalid', 'missing')),
    wkb BLOB,
    FOREIGN KEY(source_page) REFERENCES pages(ordinal)
);
CREATE INDEX footprints_uuid ON footprints(uuid, feature_id);
CREATE VIRTUAL TABLE tile_bounds USING rtree(id, west, east, south, north);
"""


def _read_json(path):
    with path.open("rb") as stream:
        return json.load(stream)


def _bounds(values):
    if not isinstance(values, (tuple, list)) or len(values) != 4 or any(
        type(value) not in (int, float) or not math.isfinite(value) for value in values
    ):
        raise ValueError("Expected finite west, south, east and north coordinates")
    west, south, east, north = values
    if west >= east or south >= north:
        raise ValueError("Building query bounds are empty or reversed")
    return tuple(values)


def _contains(outer, inner):
    return outer[0] <= inner[0] and outer[1] <= inner[1] and outer[2] >= inner[2] and outer[3] >= inner[3]


def _asset(root, relative):
    if not isinstance(relative, str):
        raise ValueError("Expected a relative WFS page path")
    filename = PurePosixPath(relative)
    if (filename.is_absolute() or filename.as_posix() != relative or ".." in filename.parts
            or "\\" in relative or not filename.parts or filename.parts[0] != "buildings"):
        raise ValueError(f"Unsafe ALKIS page path {relative!r}")
    path = root.joinpath(*filename.parts)
    if not path.resolve().is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError(f"Missing or nonlocal ALKIS source page {path}")
    return path


def _url(value):
    url = urlsplit(value)
    if (url.scheme, url.netloc, url.path, url.fragment) != ("https", "gdi.berlin.de", WFS_PATH, ""):
        raise ValueError("Expected the official Berlin ALKIS WFS endpoint")
    return parse_qs(url.query, strict_parsing=True)


@dataclass(frozen=True)
class SourcePage:
    ordinal: int
    relative: str
    path: Path
    checksum: str
    size: int
    features: int
    total: int

    def receipt(self):
        return self.ordinal, self.relative, self.checksum, self.features


def _source(manifest):
    manifest = manifest.resolve()
    with manifest.open("rb") as stream:
        raw = stream.read(MAX_PAGE_BYTES + 1)
    if len(raw) > MAX_PAGE_BYTES:
        raise ValueError(f"{manifest}: source manifest exceeds the supported size")
    source = json.loads(raw)
    if (source.get("version") != 1 or source.get("crs") != CRS or source.get("height_datum") != "DHHN2016"
            or tuple(source.get("origin", ())) != ORIGIN):
        raise ValueError(f"{manifest}: expected a Berlin Rust geodata manifest")
    bounds = _bounds(source.get("bounds"))
    if not _contains(FRAME, bounds):
        raise ValueError("ALKIS manifest bounds lie outside the BerlinFull terrain")
    layer = source.get("sources", {}).get("buildings")
    if not isinstance(layer, dict):
        raise ValueError("The manifest has no downloaded ALKIS building layer")
    total = layer.get("expected_features")
    assets = layer.get("artifacts")
    if type(total) is not int or total < 0 or not isinstance(assets, list) or not assets:
        raise ValueError("The ALKIS source lacks its verified page and feature counts")
    query = _url(layer["url"])
    expected = {"service": ["WFS"], "version": ["2.0.0"], "request": ["GetFeature"],
                "typeNames": [WFS_LAYER], "srsName": [CRS], "outputFormat": ["application/json"]}
    bbox = query.get("bbox", ())
    limits = bbox[0].split(",") if len(bbox) == 1 else []
    if (len(limits) != 5 or limits[-1] != WFS_CRS
            or _bounds([float(value) for value in limits[:4]]) != bounds
            or any(query.get(key) != value for key, value in expected.items())):
        raise ValueError("The official building WFS query does not match the manifest extent")
    pages = []
    seen = set()
    offset = 0
    for ordinal, artifact in enumerate(assets):
        path = _asset(manifest.parent, artifact["path"])
        count, size, checksum = artifact.get("feature_count"), artifact.get("size"), artifact.get("sha256")
        query_page = _url(artifact["url"])
        if (type(count) is not int or not 0 <= count <= PAGE_CAP or (count == 0 and total != 0)
                or type(size) is not int or not 0 < size <= MAX_PAGE_BYTES or path.stat().st_size != size
                or not isinstance(checksum, str) or not SHA.fullmatch(checksum)
                or query_page.pop("startIndex", None) != [str(offset)]
                or query_page.pop("count", None) != [str(PAGE_CAP)] or query_page != query
                or path in seen):
            raise ValueError(f"{path}: inconsistent or repeated ALKIS source page")
        seen.add(path)
        pages.append(SourcePage(ordinal, artifact["path"], path, checksum, size, count, total))
        offset += count
    if offset != total or (total == 0 and len(pages) != 1):
        raise ValueError("ALKIS pages do not cover the expected feature count")
    plan = {
        "format": "riffy-berlin-alkis-footprints", "version": VERSION, "crs": CRS,
        "bounds": list(bounds), "origin": list(ORIGIN), "expectedFeatures": total, "expectedPages": len(pages),
        "sourceManifestSha256": hashlib.sha256(raw).hexdigest(),
        "indexAlgorithmSha256": sha256(Path(__file__).resolve()),
        "source": {"url": layer["url"], "license": layer["license"], "published": layer["published"],
                   "capturedAtEpoch": source["captured_at_epoch"]},
    }
    return plan, pages


def _features(page):
    with page.path.open("rb") as stream:
        raw = stream.read(page.size + 1)
    if len(raw) != page.size or hashlib.sha256(raw).hexdigest() != page.checksum:
        raise ValueError(f"{page.path}: ALKIS page checksum or size changed")
    data = json.loads(raw)
    features = data.get("features")
    if (data.get("type") != "FeatureCollection" or data.get("crs", {}).get("properties", {}).get("name") != WFS_CRS
            or data.get("numberMatched") != page.total or data.get("numberReturned") != page.features
            or not isinstance(features, list) or len(features) != page.features):
        raise ValueError(f"{page.path}: incomplete official EPSG:25833 feature collection")
    return features


def _footprint(geometry):
    if geometry is None:
        return None
    if not isinstance(geometry, dict) or geometry.get("type") not in {"Polygon", "MultiPolygon"}:
        raise ValueError("Expected a polygon or multipolygon footprint")
    polygons = geometry.get("coordinates")
    if geometry["type"] == "Polygon":
        polygons = [polygons]
    if not isinstance(polygons, list) or not polygons:
        raise ValueError("Missing footprint polygons")
    for polygon in polygons:
        if not isinstance(polygon, list) or not polygon:
            raise ValueError("Missing footprint exterior")
        for ring in polygon:
            if not isinstance(ring, list) or len(ring) < 4 or ring[0] != ring[-1]:
                raise ValueError("Unclosed or incomplete footprint ring")
            for point in ring:
                if (not isinstance(point, list) or len(point) != 2 or any(
                        type(axis) not in (int, float) or not math.isfinite(axis) for axis in point)
                        or not (300000 <= point[0] <= 500000 and 5700000 <= point[1] <= 5900000)):
                    raise ValueError("Footprint coordinate is outside the projected Berlin area")
    return shape(geometry)


def _record(feature):
    if feature["type"] != "Feature" or not isinstance(feature.get("id"), str) or not IDENTITY.fullmatch(feature["id"]):
        raise ValueError("Missing or invalid ALKIS feature ID")
    uuid = feature["properties"].get("uuid")
    if uuid is not None and (not isinstance(uuid, str) or not IDENTITY.fullmatch(uuid)):
        raise ValueError(f"{feature['id']}: invalid ALKIS UUID")
    footprint = _footprint(feature["geometry"])
    if footprint is None or footprint.is_empty:
        return feature["id"], uuid, "missing", None, None
    status = "valid" if footprint.is_valid else "invalid"
    payload = shapely.to_wkb(footprint, output_dimension=2, byte_order=1)
    return feature["id"], uuid, status, payload, footprint.bounds


def _setting(db, name):
    row = db.execute("SELECT value FROM metadata WHERE name=?", (name,)).fetchone()
    return json.loads(row[0]) if row else None


def _configure(db):
    db.execute("PRAGMA cache_size=-8192")
    db.execute("PRAGMA temp_store=FILE")
    db.execute("PRAGMA foreign_keys=ON")


def _initialize(db, plan):
    schema = db.execute("PRAGMA user_version").fetchone()[0]
    if schema == 0:
        db.executescript(SCHEMA)
        db.execute("INSERT INTO metadata VALUES ('source', ?)", (json.dumps(plan, sort_keys=True),))
        db.execute(f"PRAGMA user_version={VERSION}")
        db.commit()
    elif schema != VERSION or _setting(db, "source") != plan:
        raise ValueError("The existing ALKIS index has different source inputs or code")


def _add_page(db, page):
    counts = dict.fromkeys(("valid", "invalid", "missing"), 0)
    features = _features(page)
    try:
        with db:
            db.execute("INSERT INTO pages VALUES (?, ?, ?, ?, 0, 0, 0)", page.receipt())
            for feature in features:
                feature_id, uuid, status, wkb, bounds = _record(feature)
                row = db.execute(
                    "INSERT INTO footprints(feature_id, uuid, source_page, status, wkb) VALUES (?, ?, ?, ?, ?)",
                    (feature_id, uuid, page.ordinal, status, wkb),
                )
                if bounds is not None and status == "valid":
                    west, south, east, north = bounds
                    db.execute("INSERT INTO tile_bounds VALUES (?, ?, ?, ?, ?)",
                               (row.lastrowid, west - ORIGIN[0], east - ORIGIN[0], south - ORIGIN[1], north - ORIGIN[1]))
                counts[status] += 1
            db.execute("UPDATE pages SET valid=?, invalid=?, missing=? WHERE ordinal=?",
                       (counts["valid"], counts["invalid"], counts["missing"], page.ordinal))
    except (ValueError, KeyError, TypeError, shapely.GEOSException, sqlite3.IntegrityError) as error:
        raise ValueError(f"{page.path}: rejected ALKIS page: {error}") from error


def _completed(db, pages):
    receipts = db.execute("SELECT ordinal, path, sha256, features FROM pages ORDER BY ordinal").fetchall()
    if len(receipts) > len(pages) or any(row != page.receipt() for row, page in zip(receipts, pages)):
        raise ValueError("SQLite has noncontiguous or inconsistent verified ALKIS pages")
    return len(receipts)


def _finish(db, plan):
    count, valid, invalid, missing = db.execute(
        "SELECT sum(features), sum(valid), sum(invalid), sum(missing) FROM pages"
    ).fetchone()
    if (count != plan["expectedFeatures"] or count != valid + invalid + missing
            or db.execute("SELECT count(*) FROM footprints").fetchone()[0] != count
            or db.execute("SELECT count(*) FROM tile_bounds").fetchone()[0] != valid
            or db.execute("PRAGMA quick_check").fetchall() != [("ok",)]
            or db.execute("PRAGMA foreign_key_check").fetchone() is not None):
        raise ValueError("The ALKIS index failed completeness or SQLite integrity checks")
    counts = {"features": count, "valid": valid, "invalid": invalid, "missing": missing}
    complete = _setting(db, "complete")
    if complete is None:
        with db:
            db.execute("INSERT INTO metadata VALUES ('complete', ?)", (json.dumps(counts, sort_keys=True),))
    elif complete != counts:
        raise ValueError("Completed ALKIS index counts differ from the stored receipt")
    return counts


def build_index(manifest, directory, max_pages=None):
    """Commit verified pages. Return a receipt only once the entire index is complete."""
    manifest, directory = Path(manifest), Path(directory)
    if max_pages is not None and (type(max_pages) is not int or max_pages < 0):
        raise ValueError("The optional page budget must be a nonnegative integer")
    plan, pages = _source(manifest)
    directory.mkdir(parents=True, exist_ok=True)
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Use an ordinary directory for the ALKIS index")
    path = directory / DATABASE
    receipt = directory / RECEIPT
    if any(file.is_symlink() for file in (path, receipt, directory / ".batch-lock.sqlite")):
        raise ValueError("An ALKIS index artifact must not be a symbolic link")
    with locked_output(directory):
        if receipt.exists():
            with FootprintIndex(directory) as index:
                if index.receipt["input"] != plan:
                    raise ValueError("The completed ALKIS index comes from another manifest or code")
                return index.receipt
        with closing(sqlite3.connect(path)) as db:
            _configure(db)
            db.execute("PRAGMA journal_mode=DELETE")
            db.execute("PRAGMA synchronous=FULL")
            _initialize(db, plan)
            start = _completed(db, pages)
            stop = min(start + max_pages, len(pages)) if max_pages is not None else len(pages)
            for page in pages[start:stop]:
                _add_page(db, page)
            if stop < len(pages):
                return None
            counts = _finish(db, plan)
        result = {"input": plan, "counts": counts, "file": DATABASE,
                  "sha256": sha256(path), "bytes": path.stat().st_size}
        write_json(receipt, result)
        return result


@dataclass(frozen=True)
class Footprint:
    feature_id: str
    uuid: str | None
    source_page: str
    status: str
    geometry: object


def _views(rows):
    for identifier, uuid, page, status, wkb in rows:
        yield Footprint(identifier, uuid, page, status, shapely.from_wkb(wkb) if wkb is not None else None)


class FootprintIndex:
    """Open and verify a finalized footprint index once for a whole extraction batch."""

    def __init__(self, directory):
        self.directory = Path(directory)
        self.db = None

    def __enter__(self):
        receipt = self.directory / RECEIPT
        path = self.directory / DATABASE
        if (self.directory.is_symlink() or receipt.is_symlink() or path.is_symlink()
                or not receipt.is_file() or not path.is_file()):
            raise ValueError(f"{self.directory}: expected a complete ALKIS index")
        self.receipt = _read_json(receipt)
        planned = self.receipt["input"]
        if (planned["format"] != "riffy-berlin-alkis-footprints" or planned["version"] != VERSION
                or planned["crs"] != CRS or tuple(planned["origin"]) != ORIGIN
                or self.receipt["file"] != DATABASE or self.receipt["bytes"] != path.stat().st_size
                or self.receipt["sha256"] != sha256(path)):
            raise ValueError(f"{path}: ALKIS index file changed or is incompatible")
        self.bounds = _bounds(planned["bounds"])
        db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        try:
            _configure(db)
            if (db.execute("PRAGMA user_version").fetchone()[0] != VERSION or _setting(db, "source") != planned
                    or _setting(db, "complete") != self.receipt["counts"]
                    or self.receipt["counts"]["features"] != planned["expectedFeatures"]):
                raise ValueError(f"{path}: ALKIS file and sealed receipt disagree")
        except BaseException:
            db.close()
            raise
        self.db = db
        return self

    def __exit__(self, *_):
        self.db.close()
        self.db = None

    def records(self, uuid):
        if not isinstance(uuid, str) or not IDENTITY.fullmatch(uuid):
            return iter(())
        return _views(self.db.execute(
            """SELECT f.feature_id, f.uuid, p.path, f.status, f.wkb
               FROM footprints f JOIN pages p ON p.ordinal=f.source_page
               WHERE f.uuid=? ORDER BY f.feature_id""", (uuid,)
        ))

    def get(self, uuid):
        """Return the exact usable footprint; disagreeing records are an explicit conflict."""
        selected = None
        unusable = False
        for row in self.records(uuid):
            if row.status != "valid":
                unusable = True
            elif selected is None:
                selected = row.geometry
            elif not selected.equals(row.geometry):
                raise ValueError(f"Conflicting surveyed footprints for ALKIS UUID {uuid!r}")
        return None if unusable else selected

    def query(self, bounds, halo=0.0, *, require_complete=True):
        """Yield usable footprints intersecting the extent and its optional projected halo."""
        west, south, east, north = _bounds(bounds)
        if type(halo) not in (int, float) or not math.isfinite(halo) or halo < 0:
            raise ValueError("Footprint query halo must be a nonnegative finite distance")
        expanded = (west - halo, south - halo, east + halo, north + halo)
        if require_complete and not _contains(self.bounds, expanded):
            raise ValueError("Footprint query extends beyond the verified ALKIS coverage")
        west = max(expanded[0], self.bounds[0])
        south = max(expanded[1], self.bounds[1])
        east = min(expanded[2], self.bounds[2])
        north = min(expanded[3], self.bounds[3])
        if west >= east or south >= north:
            return
        region = box(west, south, east, north)
        shapely.prepare(region)
        candidates = self.db.execute(
            """SELECT f.feature_id, f.uuid, p.path, f.status, f.wkb
               FROM tile_bounds b CROSS JOIN footprints f ON f.id=b.id
               JOIN pages p ON p.ordinal=f.source_page
               WHERE b.east>=? AND b.west<=? AND b.north>=? AND b.south<=?
               ORDER BY f.feature_id""",
            (west - ORIGIN[0], east - ORIGIN[0], south - ORIGIN[1], north - ORIGIN[1]),
        )
        for footprint in _views(candidates):
            if region.intersects(footprint.geometry):
                yield footprint


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="Build or resume verified ALKIS pages")
    build.add_argument("manifest", type=Path)
    build.add_argument("out", type=Path)
    build.add_argument("--max-pages", type=int)
    verify = commands.add_parser("verify", help="Verify a sealed index and report its coverage")
    verify.add_argument("out", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "build":
            result = build_index(args.manifest, args.out, args.max_pages)
            if result is None:
                print("Verified pages checkpointed. Resume with the same manifest and output directory.")
                return
        else:
            with FootprintIndex(args.out) as index:
                result = index.receipt
        print(json.dumps(result, ensure_ascii=False))
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()
