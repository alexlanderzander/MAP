import contextlib
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from zipfile import ZipFile

from alkis_index import RECEIPT, build_index
from city_batch import locked_output
from citygml import CRS
from extract_city import export
from test_alkis_index import BOUNDS, HOUSE, NEIGHBOR, feature, sources


FIRST = "LoD2_389_5818"
SECOND = "LoD2_389_5819"


def structure(identifier, north, valid=True):
    points = "0 0 0" if not valid else (
        f"389500 {north} 30 389510 {north} 30 389510 {north + 10} 30 "
        f"389500 {north + 10} 30 389500 {north} 30"
    )
    return f"""<core:cityObjectMember><bldg:Building gml:id="{identifier}">
    <bldg:boundedBy><bldg:GroundSurface><gml:Polygon><gml:exterior><gml:LinearRing>
    <gml:posList>{points}</gml:posList>
    </gml:LinearRing></gml:exterior></gml:Polygon></bldg:GroundSurface></bldg:boundedBy>
    </bldg:Building></core:cityObjectMember>"""


class TileBatchTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.cache = self.base / "cache"
        self.out = self.base / "out"
        self.cache.mkdir()
        self.write_zip(FIRST, structure("DEBE0001", 5818500))

    def write_zip(self, tile, *structures):
        path = self.cache / (tile + ".zip")
        with ZipFile(path, "w") as archive:
            archive.writestr(tile + ".gml", f"""<core:CityModel xmlns:core="http://www.opengis.net/citygml/1.0"
              xmlns:bldg="http://www.opengis.net/citygml/building/1.0" xmlns:gml="http://www.opengis.net/gml">
              <gml:boundedBy><gml:Envelope srsName="{CRS}"/></gml:boundedBy>
              {''.join(structures)}</core:CityModel>""")
        return path

    def run_batch(self, out=None, resume=False, **kwargs):
        args = SimpleNamespace(**{
            "out": out or self.out, "cache": self.cache, "feed": None, "tile": [SECOND, FIRST], "bounds": None,
            "download": False, "alkis": None, "roads": None, "terrain_wrp": None, "audit_only": True,
            "resume": resume, "max_tiles": None, **kwargs,
        })
        with contextlib.redirect_stdout(StringIO()):
            status = export(args)
        return status, json.loads((args.out / "manifest.json").read_text())

    def test_interrupted_batch_resumes_with_identical_output(self):
        status, initial = self.run_batch()
        self.assertEqual(status, 1)
        self.assertEqual((initial["completedTiles"], initial["nextTile"]), (1, SECOND))
        self.assertFalse(initial["sourceComplete"])
        self.write_zip(SECOND, structure("DEBE0001", 5818500), structure("DEBE0002", 5819500))
        status, resumed = self.run_batch(resume=True)
        self.assertEqual(status, 0)
        self.assertTrue(resumed["sourceComplete"])
        self.assertEqual(resumed["counts"]["uniqueSourceFootprints"], 2)
        self.assertEqual(resumed["counts"]["repeatedOfficialSourceRecords"], 1)
        fresh = self.base / "fresh"
        self.run_batch(out=fresh)
        for path in self.out.rglob("*"):
            if path.is_file():
                self.assertEqual(path.read_bytes(), (fresh / path.relative_to(self.out)).read_bytes())
        self.assertFalse((self.out / FIRST / "geometry.json").exists())

    def test_bounded_run_skips_bad_footprint_and_rejects_changed_plan(self):
        self.write_zip(FIRST, structure("DEBE0001", 5818500), structure("DEBE0002", 5818500, valid=False))
        self.write_zip(SECOND, structure("DEBE0003", 5819500))
        status, partial = self.run_batch(max_tiles=1)
        self.assertEqual(status, 0)
        self.assertEqual(partial["nextTile"], SECOND)
        self.assertEqual(partial["counts"]["sourceIssues"], 1)
        status, complete = self.run_batch(resume=True, max_tiles=1)
        self.assertEqual(status, 0)
        self.assertEqual(complete["completedTiles"], 2)
        self.assertFalse(complete["sourceComplete"])
        with self.assertRaisesRegex(ValueError, "existing batch plan differs"):
            self.run_batch(resume=True, audit_only=False)

    def test_pins_alkis_receipt_and_only_uses_exact_fallback_for_missing_ground(self):
        tile = "LoD2_368_5796"
        valid = structure("valid-ground", 5796100).replace("389500", "368100").replace("389510", "368110")
        self.write_zip(tile, valid, structure("missing-ground", 5796100, valid=False),
                       structure("ambiguous-ground", 5796100, valid=False))
        manifest = sources(self.base / "alkis-source", [[
            feature("retained-valid-a", "valid-ground", HOUSE),
            feature("retained-valid-b", "valid-ground", NEIGHBOR),
            feature("fallback-record", "missing-ground", HOUSE),
            feature("ambiguous-record-a", "ambiguous-ground", HOUSE),
            feature("ambiguous-record-b", "ambiguous-ground", NEIGHBOR),
        ]])
        index_dir = self.base / "alkis-index"
        build_index(manifest, index_dir)
        options = {"tile": [tile], "bounds": BOUNDS, "alkis_index": index_dir}
        status, result = self.run_batch(**options)
        self.assertEqual(status, 0)
        self.assertEqual(result["counts"]["uniqueSourceFootprints"], 2)
        self.assertEqual(result["counts"]["alkisUuidFootprints"], 1)
        self.assertEqual(result["counts"]["sourceIssues"], 1)
        coverage = json.loads((self.out / tile / "coverage.json").read_text())
        self.assertEqual(coverage["issues"], [{"id": "ambiguous-ground", "reason": "conflicting_surveyed_alkis_uuid"}])
        plan = json.loads((self.out / "batch-plan.json").read_text())
        self.assertEqual(result["alkisIndex"], plan["alkisIndex"])
        self.assertEqual(self.run_batch(resume=True, **options), (status, result))
        with (index_dir / RECEIPT).open("a", encoding="utf-8") as receipt:
            receipt.write("\n")
        with self.assertRaisesRegex(ValueError, "existing batch plan differs"):
            self.run_batch(resume=True, **options)
        with self.assertRaisesRegex(ValueError, "cover the requested"):
            self.run_batch(out=self.base / "outside", tile=[tile], alkis_index=index_dir,
                           bounds=(368000, 5796000, 369010, 5797000))
        self.assertFalse((self.base / "outside").exists())

    def test_pinned_atom_catalog_resumes_completed_tiles(self):
        self.write_zip(SECOND, structure("DEBE0002", 5819500))
        feed = self.base / "source.atom"
        urls = [
            f'<link href="https://gdi.berlin.de/data/a_lod2/atom/{tile}.zip"/>'
            for tile in (SECOND, FIRST)
        ]
        feed.write_text('<feed xmlns="http://www.w3.org/2005/Atom">' + "".join(urls) + "</feed>")
        status, first = self.run_batch(tile=[], feed=feed, max_tiles=1)
        self.assertEqual(status, 0)
        self.assertEqual((first["completedTiles"], first["nextTile"]), (1, SECOND))
        status, resumed = self.run_batch(tile=[], feed=feed, resume=True)
        self.assertEqual(status, 0)
        self.assertEqual(resumed["completedTiles"], 2)
        self.assertTrue(resumed["sourceComplete"])

    def test_resume_rejects_changed_source_or_output(self):
        status, _ = self.run_batch(max_tiles=1)
        self.assertEqual(status, 0)
        cache_entry = self.cache / (FIRST + ".zip")
        original_zip = cache_entry.read_bytes()
        self.write_zip(FIRST, structure("DEBE0001", 5818530))
        status, changed = self.run_batch(resume=True)
        self.assertEqual(status, 1)
        self.assertIn("source changed", changed["errors"][0]["reason"])
        cache_entry.write_bytes(original_zip)
        coverage = self.out / FIRST / "coverage.json"
        modified = coverage.read_text() + "\n"
        coverage.write_text(modified)
        status, changed = self.run_batch(resume=True)
        self.assertEqual(status, 1)
        self.assertIn("generated tile artifact changed", changed["errors"][0]["reason"])
        self.assertEqual(coverage.read_text(), modified)

    def test_batch_runs_are_exclusive_and_can_restart_when_unlocked(self):
        self.run_batch(max_tiles=1)
        with locked_output(self.out), self.assertRaisesRegex(ValueError, "batch lock"):
            self.run_batch(resume=True)
        self.write_zip(SECOND, structure("DEBE0002", 5819500))
        status, resumed = self.run_batch(resume=True)
        self.assertEqual(status, 0)
        self.assertTrue(resumed["sourceComplete"])

    def test_exact_case_sensitive_ids_survive_case_insensitive_native_paths(self):
        self.write_zip(FIRST, structure("DEBE000A", 5818500))
        self.write_zip(SECOND, structure("DEBE000a", 5819500))
        self.run_batch(max_tiles=1)
        status, resumed = self.run_batch(resume=True)
        self.assertEqual(status, 0)
        self.assertTrue(resumed["sourceComplete"])
        self.assertEqual(resumed["counts"]["disambiguatedNativeNames"], 1)
        first = json.loads((self.out / FIRST / "identities.jsonl").read_text())
        second = json.loads((self.out / SECOND / "identities.jsonl").read_text())
        self.assertEqual(first[2], "berlin_debe000a")
        self.assertTrue(second[2].startswith(first[2] + "_"))


if __name__ == "__main__":
    unittest.main()
