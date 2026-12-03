import struct
import unittest

import numpy as np

from terrain_paa import DXT1, block_shape, graft_paa, read_paa


def fixture(first_block, maximum=b"\xff" * 4):
    result = bytearray(DXT1)
    for tag, value in ((b"CGVA", b"\x83\x81\x82\xff"), (b"CXAM", maximum), (b"SFFO", b"\0" * 64)):
        result.extend(b"GGAT" + tag + struct.pack("<I", len(value)) + value)
    offsets = len(result) - 64
    result.extend(b"\0\0")
    block_number = first_block
    for i, size in enumerate((16, 8, 4)):
        rows, cols = block_shape(size, size)
        body = np.arange(block_number, block_number + rows * cols, dtype="<u8").tobytes()
        block_number += rows * cols
        struct.pack_into("<I", result, offsets + i * 4, len(result))
        result.extend(struct.pack("<HH", size, size))
        result.extend(len(body).to_bytes(3, "little"))
        result.extend(body)
    result.extend(b"\0" * 6)
    return bytes(result)


class TerrainPaaTests(unittest.TestCase):
    def test_patch_preserves_blocks_outside_touched_area_at_each_mip(self):
        original, donor = fixture(1), fixture(100)
        changed = np.zeros((16, 16), dtype=bool)
        changed[1, 1] = changed[14, 13] = True
        output, reports = graft_paa(original, donor, changed)
        old, revised = read_paa(original), read_paa(output)
        self.assertEqual(old.tags[b"CGVA"], revised.tags[b"CGVA"])
        self.assertEqual(old.tags[b"CXAM"], revised.tags[b"CXAM"])
        self.assertEqual([report["blocksTouched"] for report in reports], [2, 2, 1])
        self.assertEqual(np.frombuffer(revised.mips[16, 16], dtype="<u8").tolist(), [100, *range(2, 16), 115])
        self.assertEqual(np.frombuffer(revised.mips[8, 8], dtype="<u8").tolist(), [116, 18, 19, 119])
        self.assertEqual(np.frombuffer(revised.mips[4, 4], dtype="<u8").tolist(), [120])

    def test_rejects_mismatched_colour_range_or_mip_offsets(self):
        original = fixture(1)
        with self.assertRaisesRegex(ValueError, "different channel range"):
            graft_paa(original, fixture(100, b"\x70\xff\xff\xff"), np.ones((16, 16), dtype=bool))
        faulty = bytearray(original)
        offset_table = read_paa(original).tags[b"SFFO"][0]
        struct.pack_into("<I", faulty, offset_table, 1)
        with self.assertRaisesRegex(ValueError, "mip offset table disagrees"):
            read_paa(bytes(faulty))


if __name__ == "__main__":
    unittest.main()
