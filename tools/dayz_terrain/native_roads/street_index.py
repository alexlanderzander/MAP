#!/usr/bin/env python3
"""Index checked Straßenbefahrung polygons once for bounded native road windows."""

import argparse
from contextlib import closing
import hashlib
import json
from math import ceil, isfinite
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

import shapely
from shapely.geometry import shape

from prepare_detailnetz import check_manifest, dump_json, pages, sha256

FRAME = (368_000, 5_796_000, 417_152, 5_845_152)
TILE = 96
BLOCK = 10 * TILE
FORMAT = "berlin-street-index-1"
DETAIL_FORMAT = "berlin-street-detail-index-1"
LAYERS = (
    ("carriageway", "road_carriageways"),
    ("cycleway", "road_cycleways"),
    ("sidewalk", "road_sidewalks"),
)
DETAIL_LAYERS = (
    ("curb", "road_curbs"),
    ("tram", "road_tram_tracks"),
)


def block_bounds(row, column):
    west, south, east, north = FRAME
    left, bottom = west + column * BLOCK, south + row * BLOCK
    if not (west <= left < east and south <= bottom < north):
        raise ValueError(f"Native street block {row}/{column} is outside BerlinFull")
    return left, bottom, min(left + BLOCK, east), min(bottom + BLOCK, north)


def source_receipts(manifests, layers=LAYERS):
    sources = {}
    scope = None
    for path in manifests:
        data = check_manifest(path)
        bounds = tuple(data["bounds"])
        if (len(bounds) != 4 or not all(isfinite(x) for x in bounds) or
                not FRAME[0] <= bounds[0] < bounds[2] <= FRAME[2] or
                not FRAME[1] <= bounds[1] < bounds[3] <= FRAME[3]):
            raise ValueError(f"{path}: street survey bounds are outside BerlinFull")
        if scope is not None and bounds != scope:
            raise ValueError("Every street survey receipt must cover the same window")
        scope = bounds
        digest = sha256(path)
        for _, name in layers:
            if name in data["sources"]:
                if name in sources:
                    raise ValueError(f"Multiple street survey receipts supply {name}")
                sources[name] = (path.resolve().parent, data["sources"][name], digest)
    if len(sources) != len(layers):
        names = ", ".join(name for _, name in layers)
        raise ValueError(f"The index needs exactly one receipt for each layer: {names}")
    return scope, sources


def verify_coverage(db, count):
    # Validate the spatial tree independently of the large geometry payloads.
    # The checked page receipts and committed unique records cover those payloads.
    feature_count = db.execute("SELECT count(*) FROM feature").fetchone()[0]
    spatial_count = db.execute("SELECT count(*) FROM coverage").fetchone()[0]
    if feature_count != count or spatial_count != count or db.execute(
            "SELECT rtreecheck('coverage')").fetchone()[0] != "ok":
        raise ValueError("Street feature database failed its spatial or coverage check")


def build(manifests, output, *, details_only=False):
    layers = DETAIL_LAYERS if details_only else LAYERS
    scope, sources = source_receipts(manifests, layers)
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(prefix=".street-index-", dir=output.parent) as temp:
        staged = Path(temp, "index.sqlite")
        metadata = {"format": DETAIL_FORMAT if details_only else FORMAT, "boundsUtm": scope, "sources": {}}
        with closing(sqlite3.connect(staged)) as db:
            # This database is private until the transaction and integrity check finish.
            db.executescript("""
                PRAGMA page_size=8192;
                PRAGMA cache_size=-12288;
                PRAGMA temp_store=FILE;
                PRAGMA journal_mode=OFF;
                CREATE TABLE metadata (json TEXT NOT NULL);
                CREATE TABLE feature (
                    rowid INTEGER PRIMARY KEY, layer INTEGER NOT NULL,
                    source_id TEXT NOT NULL, wkb BLOB NOT NULL, UNIQUE(layer, source_id)
                );
                CREATE VIRTUAL TABLE coverage USING rtree(rowid, west, east, south, north);
            """)
            for layer, (kind, name) in enumerate(layers):
                source_root, source, receipt = sources[name]
                count = 0
                envelope = [float("inf"), float("inf"), -float("inf"), -float("inf")]
                for feature in pages(source_root, source):
                    key = feature["id"]
                    if not isinstance(key, str) or not key or feature["geometry"] is None:
                        raise ValueError(f"{name}: invalid source ID or missing geometry")
                    geometry = shape(feature["geometry"])
                    if geometry.is_empty:
                        raise ValueError(f"{name}/{key}: empty survey geometry")
                    bounds = geometry.bounds
                    west, south, east, north = bounds
                    if kind == "curb":
                        valid = geometry.geom_type in ("LineString", "MultiLineString") and geometry.length > 0
                    else:
                        valid = (geometry.geom_type in ("Polygon", "MultiPolygon")
                                 and west < east and south < north)
                    if not valid or not all(isfinite(pt) for pt in bounds):
                        raise ValueError(f"{name}/{key}: invalid survey geometry or envelope")
                    try:
                        row = db.execute("INSERT INTO feature(layer,source_id,wkb) VALUES(?,?,?)",
                                         (layer, key, shapely.to_wkb(geometry, output_dimension=2)))
                    except sqlite3.IntegrityError as e:
                        raise ValueError(f"{name}: duplicate source ID {key}") from e
                    db.execute("INSERT INTO coverage VALUES (?,?,?,?,?)",
                               (row.lastrowid, west, east, south, north))
                    envelope = [min(envelope[0], west), min(envelope[1], south),
                                max(envelope[2], east), max(envelope[3], north)]
                    count += 1
                metadata["sources"][name] = {
                    "license": source["license"], "receiptSha256": receipt,
                    "features": count, "pages": len(source["artifacts"]),
                    "featureBoundsUtm": envelope if count else None,
                }
            metadata["featureCount"] = sum(layer["features"] for layer in metadata["sources"].values())
            db.execute("INSERT INTO metadata VALUES(?)", (dump_json(metadata),))
            db.commit()
            verify_coverage(db, metadata["featureCount"])
        # Hard linking publishes only the completed file and cannot replace an existing index.
        output.hardlink_to(staged)
    return metadata


class StreetIndex:
    def __init__(self, path, *, details_only=False):
        self.path = path
        self.layers = DETAIL_LAYERS if details_only else LAYERS
        self.format = DETAIL_FORMAT if details_only else FORMAT

    def __enter__(self):
        self.db = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            self.db.execute("PRAGMA cache_size=-8192")
            (encoded,) = self.db.execute("SELECT json FROM metadata").fetchone()
            self.metadata = json.loads(encoded)
            if (self.metadata["format"] != self.format
                    or set(self.metadata["sources"]) != {name for _, name in self.layers}):
                raise ValueError(f"{self.path}: unsupported street index")
        except (KeyError, OSError, TypeError, ValueError, sqlite3.Error):
            self.db.close()
            raise
        return self

    def __exit__(self, *_):
        self.db.close()

    def features(self, source, bounds):
        layer = next(i for i, (_, name) in enumerate(self.layers) if name == source)
        west, south, east, north = bounds
        # SQLite RTree envelope coordinates are outward-rounded float32. Decode only
        # spatial candidates, then recheck the original double-precision geometry bounds.
        rows = self.db.execute("""
            SELECT f.source_id, f.wkb FROM coverage AS c CROSS JOIN feature AS f
            WHERE c.west <= ? AND c.east >= ? AND c.south <= ? AND c.north >= ?
              AND f.rowid = c.rowid AND f.layer = ? ORDER BY f.rowid
        """, (east, west, north, south, layer))
        for key, wkb in rows:
            geometry = shapely.from_wkb(wkb)
            left, bottom, right, top = geometry.bounds
            if left <= east and right >= west and bottom <= north and top >= south:
                yield key, geometry

    def build_plan(self):
        if self.format != FORMAT:
            raise ValueError("A native road physics plan requires the carriageway, cycleway and sidewalk index")
        if tuple(self.metadata["boundsUtm"]) != FRAME:
            raise ValueError("A full native street plan requires receipts covering all of BerlinFull")
        rows = ceil((FRAME[3] - FRAME[1]) / BLOCK)
        columns = ceil((FRAME[2] - FRAME[0]) / BLOCK)
        windows = []
        for row in range(rows):
            for column in range(columns):
                west, south, east, north = bounds = block_bounds(row, column)
                candidate = self.db.execute("""
                    SELECT 1 FROM coverage
                    WHERE west < ? AND east > ? AND south < ? AND north > ? LIMIT 1
                """, (east, west, north, south)).fetchone()
                if candidate:
                    windows.append({"row": row, "column": column, "boundsUtm": bounds})
        return {
            "format": "berlin-street-native-block-plan-1", "nativeTileM": TILE,
            "blockSizeM": BLOCK, "boundsUtm": FRAME, "blocks": windows,
            "emptyBlockCount": rows * columns - len(windows),
            "streetIndexReceiptSha256": self.receipt_sha256,
        }

    @property
    def receipt_sha256(self):
        return hashlib.sha256(dump_json(self.metadata).encode()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("build", help="verify the receipts and write a new index")
    make.add_argument("--survey", action="append", type=Path, required=True)
    make.add_argument("--details-only", action="store_true", help="Index surveyed curb lines and tram bodies")
    make.add_argument("out", type=Path)
    plan = commands.add_parser("plan", help="list potentially nonempty native mesh blocks")
    plan.add_argument("index", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "build":
            result = build(args.survey, args.out, details_only=args.details_only)
        else:
            with StreetIndex(args.index) as index:
                result = index.build_plan()
        print(json.dumps(result, indent=2, allow_nan=False))
    except (OSError, KeyError, ValueError, sqlite3.Error, shapely.GEOSException) as error:
        parser.exit(1, f"Street index: {error}\n")


if __name__ == "__main__":
    main()
