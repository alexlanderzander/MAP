import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

import shapely
from shapely.geometry import MultiPolygon, Point, Polygon, box

from prepare_surface import FRAME, GRID, ORIGIN, clipped_tiles, digest, reviewed_fixture_stage, stage_for


def world(x, z):
    return x + ORIGIN[0], z + ORIGIN[1]


def native_float(value):
    return struct.unpack("<f", struct.pack("<f", value))[0]


class PrepareWaterTest(unittest.TestCase):
    def test_island_holes_and_disconnected_shapes_survive_native_seams(self):
        body = Polygon(
            [world(80, 80), world(130, 80), world(130, 113), world(80, 113)],
            [[world(90, 92), world(103, 92), world(103, 104), world(90, 104)]],
        )
        separate = box(*world(140, 80), *world(151, 92))
        official = MultiPolygon([body, separate])
        tiles, seams, difference = clipped_tiles(official, 96)
        self.assertEqual(seams, 4)
        self.assertEqual(difference, 0)
        triangles = []
        for _, _, mesh in tiles.values():
            native = [tuple(native_float(offset + base - absolute) + absolute
                            for offset, base, absolute in zip(point, mesh["origin"], ORIGIN))
                      for point in mesh["points"]]
            triangles.extend(Polygon([native[i] for i in indices]) for indices in mesh["triangles"])
        rendered = shapely.union_all(triangles)
        self.assertFalse(rendered.covers(Point(world(96, 96))))
        self.assertTrue(rendered.covers(Point(world(145, 85))))
        self.assertTrue(rendered.equals(official))

    def test_native_quantization_only_changes_shore_at_subcentimetre_scale(self):
        surface = Polygon([world(91.123, 80.438), world(132.53, 93.176),
                           world(137.11, 120.375), world(80.314, 105.935)])
        tiles, seams, difference = clipped_tiles(surface, 96)
        self.assertGreater(seams, 0)
        self.assertLess(difference, 1)
        for _, points, _ in tiles.values():
            for point in points:
                self.assertTrue(all((axis / GRID).is_integer() for axis in point))

    def test_partial_perimeter_tile_keeps_its_anchor_inside_the_world(self):
        tile = box(*world(FRAME - 10, FRAME - 10), *world(FRAME - 1, FRAME - 1))
        tiles, _, difference = clipped_tiles(tile, 60)
        self.assertEqual(difference, 0)
        _, _, mesh = next(iter(tiles.values()))
        origin = [base - zero for base, zero in zip(mesh["origin"], ORIGIN)]
        self.assertTrue(all(0 < axis < FRAME for axis in origin))

    def test_ambiguous_stage_needs_an_explicit_matching_gauge(self):
        outline = {"overlappingOsmBodyIds": ["6306415"],
                   "intersectingStageCandidatesM": [29.513, 30.791],
                   "status": "no_unambiguous_stage_for_this_open_outline"}
        with TemporaryDirectory() as work:
            path = Path(work) / "gauges.json"
            gauge = {"stageM": 30.791, "station": "reviewed-gauge", "dayzBounds": [1, 2, 3, 4]}
            path.write_text(json.dumps({"verticalDatum": "m NHN", "bodies": {"6306415": gauge}}))
            index = {
                "fixedStageRegistrySha256": digest(path),
                "osmBodies": [{"osmId": "6306415", "candidateStageM": 30.791, "stageReference": "reviewed-gauge",
                               "status": "stage_and_geometry_candidate", "stageBasis": "reviewed_historical_gauge",
                               "vettedFixtureDayzBounds": [1, 2, 3, 4]}],
            }
            with self.assertRaisesRegex(ValueError, "no unambiguous stage"):
                stage_for(index, outline, path, None)
            self.assertEqual(stage_for(index, outline, path, "6306415")["stageM"], 30.791)
            path.write_text(path.read_text() + "\n")
            with self.assertRaisesRegex(ValueError, "differs from"):
                stage_for(index, outline, path, "6306415")

    def test_scoped_fixture_pins_the_water_input_and_reach_identity(self):
        fixture_path = Path(__file__).resolve().parents[3] / "DataSources/potsdamer-landwehrkanal-fixture.json"
        fixture = json.loads(fixture_path.read_text())
        sources = {key: fixture["sourceSha256"][key] for key in ("activationIndex", "hydrology")}
        outline = {"officialId": fixture["officialId"], "overlappingOsmBodyIds": ["16093960"]}
        stage = reviewed_fixture_stage(fixture_path, outline, sources)
        self.assertEqual(stage["stageM"], 32.03)
        self.assertEqual(stage["dayzBounds"], [21110, 22510, 21420, 22660])
        with self.assertRaisesRegex(ValueError, "different activation index or shoreline"):
            reviewed_fixture_stage(fixture_path, outline, {**sources, "hydrology": "0" * 64})
        with self.assertRaisesRegex(ValueError, "does not match"):
            reviewed_fixture_stage(fixture_path, {**outline, "overlappingOsmBodyIds": ["6529251"]}, sources)


if __name__ == "__main__":
    unittest.main()
