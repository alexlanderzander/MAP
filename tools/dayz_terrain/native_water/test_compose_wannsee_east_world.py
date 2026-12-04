import hashlib
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from shapely.geometry import box

from compose_wannsee_east_world import ORIGIN, audit_records, recheck_terrain
from verify_city_wrp import IDENTITY, OBJECT


STOCK_MODEL = "dz/water/ponds/lake_50x50.p3d"
EAST_MODEL = "riffy/berlinfull/models/water/wannsee_east_bank/berlin_water_wannsee_east_bank_0147_0081.p3d"
PILOT_MATRIX = (*IDENTITY, 7775.9189453125, 29.40999984741211, 14196.0009765625)


def editable_fixture(path, records):
    with path.open("wb") as stream:
        stream.write(struct.pack("<4s4If", b"1WZD", 1024, 1024, 4096, 4096, 48))
        stream.seek(24 + 4 * 4096**2 + 2 * 1024**2)
        stream.write(struct.pack("<III", 2, 0, 4) + b"soil" + bytes(4))
        for ident, model, matrix in records:
            name = model.encode("utf-8")
            stream.write(OBJECT.pack(*matrix, ident, len(name), 0))
            stream.write(name)
        stream.write(bytes(56))


class WannseeWorldTests(unittest.TestCase):
    def test_exact_record_float32_readback_and_object_id(self):
        with TemporaryDirectory() as temporary:
            world = Path(temporary) / "fixture.wrp"
            editable_fixture(world, [(19, STOCK_MODEL, PILOT_MATRIX), (24, EAST_MODEL, PILOT_MATRIX)])
            self.assertEqual(audit_records(world, {19: (STOCK_MODEL, PILOT_MATRIX)}, 2), 24)
            with self.assertRaisesRegex(ValueError, "already contains"):
                audit_records(world, {19: (STOCK_MODEL, PILOT_MATRIX)}, 2, absent={EAST_MODEL})

    def test_rejects_moved_duplicate_or_missing_old_water_records(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "fixture.wrp"
            variants = ([(19, STOCK_MODEL, (*PILOT_MATRIX[:-1], 14197))],
                        [(19, STOCK_MODEL, PILOT_MATRIX)] * 2,
                        [(18, STOCK_MODEL, PILOT_MATRIX)])
            for records in variants:
                with self.subTest(records=records), self.assertRaises(ValueError):
                    editable_fixture(path, records)
                    audit_records(path, {19: (STOCK_MODEL, PILOT_MATRIX)}, len(records))

    def test_local_height_word_readback_rejects_changed_or_unbound_terrain(self):
        footprint = box(ORIGIN[0]+1, ORIGIN[1]+1, ORIGIN[0]+11, ORIGIN[1]+11)
        evidence = {"col0SouthRow0": [0, 0], "col1SouthRow1Inclusive": [1, 1], "bytes": 16,
                    "sha256": hashlib.sha256(struct.pack("<4f", 0, 1, 1, 2)).hexdigest()}
        exact = SimpleNamespace(grid=4096, _vertex=lambda x, z: x+z)
        changed = SimpleNamespace(grid=4096, _vertex=lambda x, z: x+z+(0.5 if x == z == 1 else 0))
        recheck_terrain(exact, evidence, footprint)
        with self.assertRaisesRegex(ValueError, "heights changed"):
            recheck_terrain(changed, evidence, footprint)
        with self.assertRaisesRegex(ValueError, "does not cover"):
            recheck_terrain(exact, evidence, footprint.buffer(2))


if __name__ == "__main__":
    unittest.main()
