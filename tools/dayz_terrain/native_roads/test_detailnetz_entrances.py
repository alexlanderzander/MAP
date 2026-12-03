import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from export_detailnetz_entrances import export


CRS = {"type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::25833"}}


def axis(identifier, points, level=0, kind="STRA"):
    return {"type": "Feature", "id": identifier,
            "properties": {"verkehrsebene": level, "strassenklasse2": kind, "strassenklasse": "G"},
            "geometry": {"type": "LineString", "coordinates": points}}


def source(root, *features):
    page = root / "road-page.json"
    page.write_text(json.dumps({"type": "FeatureCollection", "crs": CRS, "features": features,
                                "numberMatched": len(features), "numberReturned": len(features)}))
    digest = hashlib.sha256(page.read_bytes()).hexdigest()
    manifest = root / "sources-fixture.json"
    manifest.write_text(json.dumps({"version": 1, "crs": "EPSG:25833", "height_datum": "DHHN2016",
        "bounds": [388000, 5818000, 391000, 5821000], "sources": {"roads": {
            "expected_features": len(features), "url": "https://gdi.berlin.de/services/wfs/detailnetz",
            "license": "https://www.govdata.de/dl-de/zero-2-0", "artifacts": [
                {"path": page.name, "size": page.stat().st_size, "sha256": digest, "feature_count": len(features)}
            ]}}}))
    return manifest


class EntranceExportTests(unittest.TestCase):
    def test_selects_surface_axes_at_tile_boundary_without_clipping_them(self):
        long_road = axis("b", [[388800.01, 5818910.123], [389001, 5818960], [389550, 5818980]])
        footpath = axis("a", [[389999, 5818100], [390012, 5818100]], kind="FUWE")
        below_ground = axis("c", long_road["geometry"]["coordinates"], level=-2)
        bridge = axis("d", long_road["geometry"]["coordinates"], kind="BRUE")
        outside = axis("e", [[388100, 5818100], [388300, 5818100]])
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest = source(root, long_road, footpath, below_ground, bridge, outside)
            out = root / "roads.geojson"
            self.assertEqual(export(manifest, ["LoD2_389_5818"], None, 100, out), (2, 5))
            report = json.loads(out.read_text())
            self.assertEqual(report["features"], [footpath, long_road])
            self.assertEqual(report["numberMatched"], 2)
            self.assertEqual(report["roadReference"]["decisions"], {"selected": 2, "separate_level": 1,
                             "unselected_surface_type": 1, "outside_search_window": 1})
            self.assertEqual(report["roadReference"]["sourceManifestSha256"],
                             hashlib.sha256(manifest.read_bytes()).hexdigest())
            with self.assertRaises(FileExistsError):
                export(manifest, ["LoD2_389_5818"], None, 100, out)

    def test_rejects_repeated_sources_and_changed_pages_before_publishing(self):
        road = axis("duplicate", [[389050, 5818050], [389065, 5818070]])
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            capture = source(root, road, road)
            out = root / "roads.geojson"
            with self.assertRaises(sqlite3.IntegrityError):
                export(capture, [], None, 0, out)
            self.assertFalse(out.exists())
            capture = source(root, road)
            page = root / "road-page.json"
            with page.open("a") as file:
                file.write("\n")
            with self.assertRaisesRegex(ValueError, "source checksum"):
                export(capture, [], None, 0, out)
            self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
