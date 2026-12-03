"""Persist reproducible Berlin building tile batches without a city-sized in-memory index."""

from contextlib import closing, contextmanager
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
from platform import python_version
import sqlite3
from tempfile import NamedTemporaryFile

import shapely


BATCH_VERSION = 1
PIPELINE_FILES = (
    "alkis_index.py", "city_batch.py", "citygml.py", "city_interiors.py", "extract_city.py",
    "extract_models.py", "native_ground.py", "../lod2.py",
)


def sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def write_json(path, content):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as target:
        temporary = Path(target.name)
        try:
            json.dump(content, target, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            target.write("\n")
            target.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def plan_for(args, requested, options, frame, alkis_index=None):
    current = Path(__file__).resolve().parent
    plan = {
        "format": "berlin-city-building-batch", "version": BATCH_VERSION,
        "mode": "source_audit" if args.audit_only else "geometry",
        "requestedBounds": list(requested), "terrainBounds": list(frame),
        "feedSha256": sha256(args.feed) if args.feed is not None and not args.tile else None,
        "terrainWrpSha256": sha256(args.terrain_wrp) if args.terrain_wrp else None,
        "alkisSha256": sha256(args.alkis) if args.alkis else None,
        "roadsSha256": sha256(args.roads) if args.roads else None,
        "runtime": {"python": python_version(), "shapely": shapely.__version__, "geos": shapely.geos_version_string,
                    "numpy": version("numpy"), "mapbox-earcut": version("mapbox-earcut")},
        "codeSha256": {name: sha256(current / name) for name in PIPELINE_FILES},
        "tiles": [{"id": name, "url": url, "bounds": list(bounds)} for name, url, bounds in sorted(options)],
    }
    if alkis_index is not None:
        plan["alkisIndex"] = alkis_index
    return plan


def initialize(out, plan, resume):
    path = out / "batch-plan.json"
    if out.exists() or out.is_symlink():
        if not resume or not out.is_dir() or out.is_symlink() or not path.is_file():
            raise ValueError(f"{out}: use a new directory or --resume a planned batch")
        if json.loads(path.read_text(encoding="utf-8")) != plan:
            raise ValueError(f"{out}: existing batch plan differs; use a new output directory")
    else:
        out.mkdir(parents=True)
        write_json(path, plan)


@contextmanager
def locked_output(out):
    with closing(sqlite3.connect(out / ".batch-lock.sqlite", timeout=0)) as lock:
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as error:
            raise ValueError(f"{out}: cannot acquire the city batch lock: {error}") from error
        yield


class IdentityIndex:
    def __init__(self, path):
        self.path = path

    def __enter__(self):
        self.db = sqlite3.connect(self.path)
        self.db.execute("PRAGMA cache_size=-4096")
        self.db.execute("PRAGMA synchronous=OFF")
        self.db.execute("CREATE TABLE official (id TEXT PRIMARY KEY, digest TEXT NOT NULL, model TEXT UNIQUE NOT NULL)")
        return self

    def __exit__(self, *_):
        self.db.close()

    def fingerprint(self, identifier):
        row = self.db.execute("SELECT digest FROM official WHERE id=?", (identifier,)).fetchone()
        return row[0] if row is not None else None

    def has_model(self, name):
        return self.db.execute("SELECT 1 FROM official WHERE model=?", (name,)).fetchone() is not None

    def add(self, rows):
        with self.db:
            self.db.executemany("INSERT INTO official VALUES (?, ?, ?)", rows)


def artifact_names(audit):
    return ("coverage.json", "identities.jsonl") if audit else (
        "coverage.json", "identities.jsonl", "geometry.json", "placements.json",
    )


def freeze_tile(folder, record, identities, audit):
    with (folder / "identities.jsonl").open("w", encoding="utf-8") as target:
        for row in sorted(identities):
            target.write(json.dumps(row, separators=(",", ":")) + "\n")
    write_json(folder / "tile-state.json", {"tile": record,
               "sha256": {name: sha256(folder / name) for name in artifact_names(audit)}})


def restore_tile(folder, requested, archive, identities, audit):
    if not folder.is_dir() or folder.is_symlink():
        raise ValueError(f"{folder}: expected a real completed tile directory")
    state = json.loads((folder / "tile-state.json").read_text(encoding="utf-8"))
    record = state["tile"]
    tile, url, bounds = requested
    if (record["tile"], record["sourceUrl"], tuple(record["bounds"])) != (tile, url, tuple(bounds)):
        raise ValueError(f"{folder}: existing tile belongs to a different plan entry")
    if sha256(archive) != record["sourceSha256"]:
        raise ValueError(f"{archive}: source changed after export; start a new batch")
    for name in artifact_names(audit):
        file = folder / name
        if file.is_symlink() or state["sha256"].get(name) != sha256(file):
            raise ValueError(f"{file}: generated tile artifact changed; start a new batch")
    coverage = json.loads((folder / "coverage.json").read_text(encoding="utf-8"))
    del coverage["issues"]
    if not audit:
        coverage["geometry"] = f"{record['tile']}/geometry.json"
        coverage["placements"] = f"{record['tile']}/placements.json"
    if record != coverage:
        raise ValueError(f"{folder}: the tile state and coverage report differ; start a new batch")
    with (folder / "identities.jsonl").open(encoding="utf-8") as source:
        identities.add(json.loads(line) for line in source)
    return record
