import json
import math
from pathlib import Path
from contextlib import closing
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from shapely.geometry import LineString, Point, box, mapping

from prepare_detailnetz import db_setup, fit_plan, masked_intervals, register_edge, topology
from surveyed_road_heights import line_samples, raster_point, sample_dgm
from verify_detailnetz_fit import measure


ORIGIN = (368000, 5796000)


def street(identifier, points, level=0, rbs="STRA", nodes=("A", "B")):
    return {"id": identifier, "geometry": mapping(LineString(points)),
            "properties": {"verkehrsebene": level, "strassenklasse2": rbs, "strassenklasse": "G",
                           "verkehrsrichtung": "B", "beginnt_bei_vp": nodes[0], "endet_bei_vp": nodes[1]}}


class ProofGround:
    def height(self, east, north):
        return 34 + (east - ORIGIN[0]) / 50 + (north - ORIGIN[1]) / 100


class DetailnetzTests(unittest.TestCase):
    def test_partition_preserves_curve_and_keeps_overlying_road_above_tunnel(self):
        source = LineString(((0, 0), (12, 0), (24, 4), (30, 4)))
        masks = [
            ("underground", "surveyed_tunnel_outline", box(0.1, -3, 5, 1)),
            ("deck", "surveyed_bridge_outline", box(8, -3, 19, 3)),
            ("water", "mapped_water", box(13, -3, 21, 3.5)),
        ]
        intervals = list(masked_intervals(source, masks))
        self.assertAlmostEqual(sum(part.length for part, _, _, _ in intervals), source.length, places=7)
        first, reasons, tags, above = intervals[0]
        self.assertEqual(list(first.coords), [(0, 0), (8, 0)])
        self.assertFalse(reasons)
        self.assertEqual(tags[0]["id"], "underground")
        self.assertAlmostEqual(above, 4.9)
        overlap, overlap_tags = next((reasons, tags) for _, reasons, tags, _ in intervals if len(reasons) == 2)
        self.assertEqual(overlap, ["surveyed_bridge_outline", "mapped_water"])
        self.assertEqual({tag["id"] for tag in overlap_tags}, {"deck", "water"})
        for part, _, _, _ in intervals:
            self.assertLess(max(source.distance(Point(point)) for point in part.coords), 1e-8)

    def test_topology_keeps_grade_separations_and_detects_real_endpoint_gap(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db_setup(db)
            for identifier, level, points in (
                ("a", 0, ((0, 0), (12, 1))),
                ("b", 0, ((0.15, 0), (12, 1))),
                ("c", -2, ((1, 0), (12, 1))),
            ):
                topology(db, street(identifier, points, level)["properties"], LineString(points))
            self.assertEqual(db.execute("SELECT level,gap,degree FROM nodes WHERE vp='A' ORDER BY level").fetchall(),
                             [(-2, 0, 1), (0, 0.15, 2)])

    def test_only_first_eligible_same_level_axis_goes_to_fitter(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db_setup(db)
            east, north = ORIGIN
            axis = [(east + 15, north + 15), (east + 41, north + 18)]
            scope = box(east, north, east + 50, north + 50)
            for identifier, points, level, rbs in (("path", axis, 0, "FUWE"), ("a", axis, 0, "STRA"),
                                                  ("dup", axis[::-1], 0, "STRA"), ("under", axis, -2, "STRA")):
                register_edge(db, street(identifier, points, level, rbs), scope, ProofGround(), ORIGIN)
            records = {edge: json.loads(record) for edge, record in db.execute("SELECT edge,record FROM intervals")}
            self.assertEqual(records["a"]["status"], "dry_native_fitter_candidate")
            self.assertEqual(records["dup"]["status"], "duplicate_native_surface_same_level")
            self.assertEqual(records["under"]["status"], "tunnel_native_geometry_pending")
            self.assertIsNone(records["under"]["nativeDayzXYZ"])

    def test_samples_exact_native_grid_and_official_dgm_cells(self):
        east, north = ORIGIN
        line = LineString(((east + 1, north + 2), (east + 14, north + 14), (east + 24, north + 10)))
        points = line_samples(line, ORIGIN)
        self.assertIn(line.coords[1], points)
        self.assertTrue(any(math.isclose(x + y - east - north, 12, abs_tol=1e-8) for x, y in points))
        self.assertTrue(all(line.distance(Point(point)) < 1e-8 for point in points))
        with TemporaryDirectory() as temp:
            archive = Path(temp) / "DGM1_368_5796.zip"
            with ZipFile(archive, "w") as file:
                file.writestr("asset.xyz", f"{east + 0.5} {north + 0.5} 32.25\n{east + 1.5} {north + 0.5} -9999\n")
            _, _, cell = raster_point((east + 0.75, north + 0.9))
            self.assertEqual(sample_dgm(archive, ORIGIN, {cell, cell + 1, cell + 2}), {cell: 32.25, cell + 1: None})

    def test_native_axes_report_both_directions_and_seam_error(self):
        source = {"world": "berlinfull", "route": {"dayzPoints": [[0, 0], [1, 0], [2, 0]], "label": "fixture",
                  "id": "test", "source": "official_detailnetz_dry_corridor"}}
        fit = {"world": "berlinfull", "sourceRouteId": "test", "sourceNodeStart": 0, "sourceNodeEnd": 2,
               "measurements": [{"centerline": [[0, 15, 0.25], [1, 15, 0.25]]},
                                {"centerline": [[1, 15.002, 0.25], [2, 15.002, 0.25]]}]}
        with TemporaryDirectory() as temp:
            route = Path(temp) / "route.json"
            placed = Path(temp) / "fit.json"
            route.write_text(json.dumps(source))
            placed.write_text(json.dumps(fit))
            report = measure(route, placed)
            self.assertAlmostEqual(report["largestFittedToSurveyedSampleOffsetM"], 0.25)
            self.assertAlmostEqual(report["largestSurveyedToFittedSampleOffsetM"], 0.25)
            self.assertAlmostEqual(report["bidirectionalContinuousOffsetUpperBoundM"], 0.3)
            self.assertAlmostEqual(report["maxSeamError3dM"], 0.002)

    def test_fitting_uses_only_original_corners_and_collinear_required_center(self):
        source = {"id": "test", "name": "fixture", "nativeDayzXYZ": [[0, 3, 0], [1, 3, 0], [3, 3, 0]],
                  "surveyedDayzXZ": [[0, 0], [3, 0]]}
        self.assertEqual(fit_plan(source)["route"]["dayzPoints"], [[0, 0], [1.5, 0], [3, 0]])
        source["surveyedDayzXZ"].append([4, 2])
        self.assertEqual(fit_plan(source)["route"]["dayzPoints"], source["surveyedDayzXZ"])


if __name__ == "__main__":
    unittest.main()
