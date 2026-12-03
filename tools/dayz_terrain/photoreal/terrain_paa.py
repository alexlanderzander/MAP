"""Read DXT1 PAA mips and replace only the BC1 blocks touched by changed source pixels."""

import ctypes
from dataclasses import dataclass
from functools import cache
import struct

import numpy as np


DXT1 = b"\x01\xff"
MAX_TILE_SIZE = 1024
BLOCK_PIXELS = 4
BLOCK_BYTES = 8
OFFSET_TAG = b"SFFO"


@dataclass(frozen=True)
class Paa:
    header: bytes
    tags: dict[bytes, tuple[int, bytes]]
    mips: dict[tuple[int, int], bytes]


@cache
def lzo_decoder():
    decode = ctypes.CDLL("liblzo2.so.2").lzo1x_decompress_safe
    decode.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p,
                       ctypes.POINTER(ctypes.c_size_t), ctypes.c_void_p]
    decode.restype = ctypes.c_int
    return decode


def block_shape(width, height):
    return (height + BLOCK_PIXELS - 1) // BLOCK_PIXELS, (width + BLOCK_PIXELS - 1) // BLOCK_PIXELS


def read_paa(data):
    if not data.startswith(DXT1):
        raise ValueError("Expected a DXT1 PAA")
    offset = 2
    tags = {}
    while data[offset:offset + 4] == b"GGAT":
        if offset + 12 > len(data):
            raise ValueError("Truncated PAA tag")
        tag = data[offset + 4:offset + 8]
        size = struct.unpack_from("<I", data, offset + 8)[0]
        start = offset + 12
        if tag in tags or start + size > len(data):
            raise ValueError("Duplicate or truncated PAA metadata")
        tags[tag] = start, data[start:start + size]
        offset = start + size
    if data[offset:offset + 2] != b"\0\0":
        raise ValueError("Expected a DXT1 PAA without a palette")
    offset += 2
    header = data[:offset]
    mips = {}
    offsets = []
    while data[offset:offset + 2] != b"\0\0":
        if offset + 7 > len(data) or len(mips) >= 16:
            raise ValueError("Truncated or oversized PAA mip chain")
        flags, height = struct.unpack_from("<HH", data, offset)
        width = flags & 0x7fff
        size = int.from_bytes(data[offset + 4:offset + 7], "little")
        start = offset + 7
        body = data[start:start + size]
        if (not 0 < min(width, height) <= max(width, height) <= MAX_TILE_SIZE
                or not size or len(body) != size or (width, height) in mips):
            raise ValueError("Missing, duplicate or invalid PAA mip")
        rows, cols = block_shape(width, height)
        expected = rows * cols * BLOCK_BYTES
        if flags & 0x8000:
            buffer = ctypes.create_string_buffer(expected)
            length = ctypes.c_size_t(expected)
            if lzo_decoder()(body, len(body), buffer, ctypes.byref(length), None) or length.value != expected:
                raise ValueError("PAA LZO output disagrees with the mip dimensions")
            body = buffer.raw
        if len(body) != expected:
            raise ValueError("PAA BC1 block count disagrees with the mip dimensions")
        offsets.append(offset)
        mips[width, height] = body
        offset = start + size
    if not mips or any(data[offset:]):
        raise ValueError("Missing PAA mips or invalid terminator")
    if OFFSET_TAG in tags:
        table = tags[OFFSET_TAG][1]
        if len(table) != 64 or struct.unpack("<16I", table) != tuple(offsets + [0] * (16 - len(offsets))):
            raise ValueError("PAA mip offset table disagrees with the stored mip chain")
    return Paa(header, tags, mips)


def touched_blocks(changed, dimensions, level):
    width, height = dimensions
    rows, cols = block_shape(width, height)
    mask = np.zeros((rows, cols), dtype=bool)
    y, x = changed
    span = BLOCK_PIXELS * 2**level
    mask[y // span, x // span] = True
    return mask


def graft_paa(original, donor, changed):
    original = read_paa(original)
    donor = read_paa(donor)
    width, height = next(iter(original.mips))
    if changed.shape != (height, width) or width != height or width & (width - 1) or width < 4:
        raise ValueError("Changed pixels must match the square power-of-two PAA base level")
    dimensions = [(width >> i, height >> i) for i in range(width.bit_length() - 2)]
    if list(original.mips) != dimensions or not set(original.mips) <= donor.mips.keys():
        raise ValueError("Original or donor lacks the expected terrain mip levels through 4×4")
    if OFFSET_TAG not in original.tags or original.tags.get(b"CXAM", (None, b""))[1] != b"\xff" * 4:
        raise ValueError("Original terrain PAA must retain an offset table and full channel range")
    if donor.tags.get(b"CXAM", (None, b"\xff" * 4))[1] != b"\xff" * 4:
        raise ValueError("Donor terrain PAA is encoded with a different channel range")

    output = bytearray(original.header)
    new_yx = np.nonzero(changed)
    level_reports = []
    for level, size in enumerate(dimensions):
        w, h = size
        touched = touched_blocks(new_yx, size, level)
        old_blocks = np.frombuffer(original.mips[size], dtype="<u8").reshape(touched.shape)
        donor_blocks = np.frombuffer(donor.mips[size], dtype="<u8").reshape(touched.shape)
        merged = old_blocks.copy()
        merged[touched] = donor_blocks[touched]
        body = merged.tobytes()
        struct.pack_into("<I", output, original.tags[OFFSET_TAG][0] + level * 4, len(output))
        output.extend(struct.pack("<HH", w, h))
        output.extend(len(body).to_bytes(3, "little"))
        output.extend(body)
        level_reports.append({"size": [w, h], "blocksChanged": int(np.count_nonzero(merged != old_blocks)),
                              "blocksTouched": int(touched.sum()), "blocksUnedited": int((~touched).sum())})
    output.extend(b"\0" * 6)
    overlay = bytes(output)
    verified = read_paa(overlay)
    for level, size in enumerate(dimensions):
        touched = touched_blocks(new_yx, size, level).ravel()
        previous = np.frombuffer(original.mips[size], dtype="<u8")
        current = np.frombuffer(verified.mips[size], dtype="<u8")
        incoming = np.frombuffer(donor.mips[size], dtype="<u8")
        if not np.array_equal(previous[~touched], current[~touched]) or not np.array_equal(incoming[touched], current[touched]):
            raise ValueError(f"PAA level {size} differs from the verified block selection")
    return overlay, level_reports
