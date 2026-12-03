from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from shapely.geometry import shape

from alkis_index import DATABASE, FootprintIndex, RECEIPT, WFS_CRS, build_index


BOUNDS = (368000, 5796000, 369000, 5797000)
URL = ("https://gdi.berlin.de/services/wfs/alkis?service=WFS&version=2.0.0&request=GetFeature"
       "&typeNames=alkis:gebaeudeflaechen&srsName=EPSG:25833&outputFormat=application/json"
       "&bbox=368000,5796000,369000,5797000," + WFS_CRS)


def ring(w, s, e, n):
    return [[368000 + x, 5796000 + y] for x, y in ((w, s), (e, s), (e, n), (w, n), (w, s))]


HOUSE = {"type": "MultiPolygon", "coordinates": [
    [ring(20, 20, 40, 40), ring(25, 25, 35, 35)],
    [ring(60, 60, 64, 64)],
]}
NEIGHBOR = {"type": "Polygon", "coordinates": [ring(97, 90, 105, 95)]}


def feature(identifier, uuid, geom):
    return {"id": identifier, "type": "Feature", "properties": {"uuid": uuid}, "geometry": geom}


def sources(directory, groups):
    directory.mkdir()
    pages = directory / "buildings"
    pages.mkdir()
    total = sum(len(group) for group in groups)
    entries = []
    start = 0
    for group in groups:
        page = pages / f"page-{start:07}.json"
        data = {"type": "FeatureCollection", "crs": {"properties": {"name": WFS_CRS}},
                "numberMatched": total, "numberReturned": len(group), "features": group}
        raw = json.dumps(data, separators=(",", ":")).encode()
        page.write_bytes(raw)
        entries.append({"path": f"buildings/{page.name}", "sha256": hashlib.sha256(raw).hexdigest(),
                        "size": len(raw), "feature_count": len(group),
                        "url": URL + f"&count=3000&startIndex={start}"})
        start += len(group)
    source = {"version": 1, "crs": "EPSG:25833", "height_datum": "DHHN2016", "origin": list(BOUNDS[:2]),
              "bounds": list(BOUNDS), "captured_at_epoch": 0, "sources": {"buildings": {
                  "license": "fixture", "published": "2026-12-03T00:00:00", "url": URL,
                  "expected_features": total, "artifacts": entries,
              }}}
    path = directory / "sources-fixture.json"
    path.write_text(json.dumps(source), encoding="utf-8")
    return path


class FootprintIndexTests(unittest.TestCase):
    def test_resumes_exact_uuids_and_queries_polygon_holes_with_a_halo(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            manifest = sources(root / "source", [
                [feature("building-A", "DEBE01YYK00000aA", HOUSE)],
                [feature("building-B", "DEBE01YYK00000aa", NEIGHBOR),
                 feature("building-A2", "DEBE01YYK00000aA", HOUSE)],
            ])
            index_dir = root / "index"
            self.assertIsNone(build_index(manifest, index_dir, max_pages=1))
            self.assertFalse((index_dir / RECEIPT).exists())
            with self.assertRaisesRegex(ValueError, "complete ALKIS"):
                with FootprintIndex(index_dir):
                    pass
            second = manifest.parent / "buildings/page-0000001.json"
            source_bytes = second.read_bytes()
            second.write_bytes(source_bytes.replace(b"building-B", b"building-C"))
            with self.assertRaisesRegex(ValueError, "checksum"):
                build_index(manifest, index_dir)
            with closing(sqlite3.connect(index_dir / DATABASE)) as db:
                self.assertEqual(db.execute("SELECT ordinal FROM pages").fetchall(), [(0,)])
            second.write_bytes(source_bytes)
            receipt = build_index(manifest, index_dir)
            self.assertEqual(receipt["counts"], {"features": 3, "valid": 3, "invalid": 0, "missing": 0})
            self.assertEqual(build_index(manifest, index_dir), receipt)
            with FootprintIndex(index_dir) as index:
                a = index.get("DEBE01YYK00000aA")
                b = index.get("DEBE01YYK00000aa")
                self.assertTrue(a.equals_exact(shape(HOUSE), 0.0))
                self.assertTrue(b.equals_exact(shape(NEIGHBOR), 0.0))
                self.assertIsNone(index.get("DEBE01YYK00000AA"))
                self.assertEqual(len(a.geoms), 2)
                self.assertEqual(len(a.geoms[0].interiors), 1)
                self.assertEqual([row.feature_id for row in index.records("DEBE01YYK00000aA")],
                                 ["building-A", "building-A2"])
                self.assertEqual(list(index.query((368026, 5796026, 368034, 5796034))), [])
                local = (368090, 5796090, 368096, 5796095)
                self.assertEqual(list(index.query(local)), [])
                self.assertEqual([row.feature_id for row in index.query(local, halo=2)], ["building-B"])
                with self.assertRaisesRegex(ValueError, "beyond"):
                    list(index.query(BOUNDS, halo=1))
                self.assertEqual(len(list(index.query(BOUNDS, halo=1, require_complete=False))), 3)

    def test_differing_repeated_uuid_is_an_explicit_conflict(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            manifest = sources(root / "source", [
                [feature("building-A", "duplicate-uuid", HOUSE), feature("building-B", "duplicate-uuid", NEIGHBOR)],
            ])
            index_dir = root / "index"
            build_index(manifest, index_dir)
            with FootprintIndex(index_dir) as index:
                with self.assertRaisesRegex(ValueError, "Conflicting"):
                    index.get("duplicate-uuid")
                self.assertEqual(len(list(index.records("duplicate-uuid"))), 2)

    def test_repeated_feature_rolls_back_whole_page_and_leaves_no_seal(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            manifest = sources(root / "source", [
                [feature("building-A", "uuid-A", HOUSE)],
                [feature("building-B", "uuid-B", NEIGHBOR), feature("building-A", "uuid-C", NEIGHBOR)],
            ])
            index_dir = root / "index"
            with self.assertRaisesRegex(ValueError, "UNIQUE"):
                build_index(manifest, index_dir)
            self.assertFalse((index_dir / RECEIPT).exists())
            with closing(sqlite3.connect(index_dir / DATABASE)) as db:
                self.assertEqual(db.execute("SELECT ordinal FROM pages").fetchall(), [(0,)])
                self.assertEqual(db.execute("SELECT feature_id FROM footprints").fetchall(), [("building-A",)])

    def test_rejects_reordered_sources_and_modified_final_database(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            manifest = sources(root / "source", [
                [feature("building-A", "uuid-A", HOUSE)],
                [feature("building-B", "uuid-B", NEIGHBOR)],
            ])
            original = manifest.read_bytes()
            changed = json.loads(original)
            changed["sources"]["buildings"]["artifacts"].reverse()
            manifest.write_text(json.dumps(changed))
            index_dir = root / "index"
            with self.assertRaisesRegex(ValueError, "inconsistent"):
                build_index(manifest, index_dir)
            self.assertFalse(index_dir.exists())
            manifest.write_bytes(original)
            build_index(manifest, index_dir)
            with (index_dir / DATABASE).open("ab") as file:
                file.write(b"changed")
            with self.assertRaisesRegex(ValueError, "changed"):
                with FootprintIndex(index_dir):
                    pass


if __name__ == "__main__":
    unittest.main()
