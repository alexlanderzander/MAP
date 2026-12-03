"""Verify the embedded GMLJP2 and GeoJP2 references of Berlin RGBI source sheets."""

import math
import re
import struct
from xml.etree import ElementTree as ET


CRS = "EPSG:25833"
CRS_URN = "urn:ogc:def:crs:EPSG::25833"
GML = "{http://www.opengis.net/gml}"
GEO_TIFF_UUID = bytes.fromhex("b14bf8bd083d4b43a5ae8cd7d5a6ce03")
SHEET = re.compile(r"dop20rgbi_33_(\d{3})_(\d{4})_2_be_(202[56])\.jp2")
SHEET_METRES = 2000
SHEET_PIXELS = 10000
CELL = 0.2
HEADER_LIMIT = 65536


def expected_bounds(name, year):
    match = SHEET.fullmatch(name)
    if match is None or (year is not None and match[3] != str(year)):
        raise ValueError(f"{name}: unexpected TrueDOP20RGBI sheet name or edition")
    west, south = int(match[1]) * 1000, int(match[2]) * 1000
    return [west, south, west + SHEET_METRES, south + SHEET_METRES]


def boxes(data, start, end, depth=0):
    if depth > 4:
        raise ValueError("Unexpected JP2 box nesting")
    while start + 8 <= end:
        length, kind = struct.unpack_from(">I4s", data, start)
        size = 8
        if length == 1:
            length = struct.unpack_from(">Q", data, start + 8)[0]
            size = 16
        elif not length:
            length = end - start
        if length < size:
            raise ValueError("Invalid JP2 box length")
        payload = start + size
        if kind == b"jp2c":
            # Only the main codestream header is needed for dimensions and precision.
            yield kind, data[payload:min(payload + 128, end)]
            return
        last = start + length
        if last > end:
            raise ValueError("JP2 georeference is outside the bounded header")
        if kind in (b"jp2h", b"asoc"):
            yield from boxes(data, payload, last, depth + 1)
        else:
            yield kind, data[payload:last]
        start = last


def geo_tiff(data):
    """Return the north-up TIFF edge origin, EPSG, scale and optional NoData."""
    data = data[len(GEO_TIFF_UUID):]
    endian = {b"II": "<", b"MM": ">"}.get(data[:2])
    if endian is None:
        raise ValueError("Missing embedded TIFF byte order")
    marker, offset = struct.unpack_from(endian + "HI", data, 2)
    if marker != 42:
        raise ValueError("Expected standard little- or big-endian GeoTIFF metadata")
    count = struct.unpack_from(endian + "H", data, offset)[0]
    tags = {}
    supported = {2: (1, "s"), 3: (2, "H"), 12: (8, "d")}
    for i in range(count):
        cursor = offset + 2 + i * 12
        tag, kind, entries, value = struct.unpack_from(endian + "HHII", data, cursor)
        if tag in (33550, 33922, 34735, 42113):
            size, code = supported[kind]
            length = size * entries
            start = cursor + 8 if length <= 4 else value
            tags[tag] = struct.unpack_from(endian + str(entries) + code, data, start)
    scale = tags[33550]
    tie = tags[33922]
    keys = tags[34735]
    if len(keys) < 4 or len(keys) != 4 + 4 * keys[3]:
        raise ValueError("Incomplete embedded GeoTIFF key directory")
    resolved = {}
    for offset in range(4, len(keys), 4):
        key, location, count, value = keys[offset:offset + 4]
        if location == 0 and count == 1:
            resolved[key] = value
    if (resolved.get(3072) != 25833 or resolved.get(1025) != 1
            or scale[:2] != (CELL, CELL) or tie[:3] != (0, 0, 0) or not all(map(math.isfinite, tie))):
        raise ValueError("GeoJP2 lacks the expected EPSG:25833 pixel-area georeference")
    nodata = int(tags[42113][0].rstrip(b"\0")) if 42113 in tags else None
    if nodata is not None and not 0 <= nodata <= 255:
        raise ValueError("Unsupported GeoJP2 NoData value")
    return [tie[3], CELL, 0, tie[4], 0, -CELL], nodata


def expect_tuple(root, path, expected, value_type):
    text = root.findtext(path, namespaces={"gml": GML[1:-1]})
    if text is None or tuple(map(value_type, text.split())) != tuple(expected):
        raise ValueError(f"GMLJP2 disagrees at {path}")


def gml_xml(xml, expected):
    if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
        raise ValueError("Unexpected type declaration in JP2 metadata")
    root = ET.fromstring(xml.rstrip(b"\0"))
    ns = {"gml": GML[1:-1]}
    envelope = root.find("gml:boundedBy/gml:Envelope", ns)
    grid = root.find(".//gml:RectifiedGrid", ns)
    if envelope is None or envelope.get("srsName") != CRS_URN or grid is None or grid.get("dimension") != "2":
        raise ValueError("Expected an EPSG:25833 rectified GMLJP2 grid")
    west, south, east, north = expected
    expect_tuple(envelope, "gml:lowerCorner", (west, south), float)
    expect_tuple(envelope, "gml:upperCorner", (east, north), float)
    expect_tuple(grid, "gml:limits/gml:GridEnvelope/gml:low", (0, 0), int)
    expect_tuple(grid, "gml:limits/gml:GridEnvelope/gml:high", (SHEET_PIXELS - 1,) * 2, int)
    point = grid.find("gml:origin/gml:Point", ns)
    offsets = grid.findall("gml:offsetVector", ns)
    if (point is None or point.get("srsName") != CRS_URN or len(offsets) != 2
            or any(item.get("srsName") != CRS_URN for item in offsets)
            or [tuple(map(float, item.text.split())) for item in offsets] != [(CELL, 0), (0, -CELL)]):
        raise ValueError("Unexpected coordinate axes in GMLJP2")
    expect_tuple(point, "gml:pos", (west + CELL / 2, north - CELL / 2), float)


def inspect_header(name, head, year=None):
    expected = expected_bounds(name, year)
    if not head.startswith(b"\x00\x00\x00\x0cjP  \x0d\x0a\x87\x0a"):
        raise ValueError(f"{name}: invalid JPEG2000 signature")
    try:
        items = list(boxes(head, 0, len(head)))
        info, = [payload for kind, payload in items if kind == b"ihdr"]
        xml, = [payload for kind, payload in items if kind == b"xml " and b"RectifiedGrid" in payload]
        tiff, = [payload for kind, payload in items if kind == b"uuid" and payload.startswith(GEO_TIFF_UUID)]
        codestream, = [payload for kind, payload in items if kind == b"jp2c"]
        if struct.unpack_from(">IIHB", info) != (SHEET_PIXELS, SHEET_PIXELS, 4, 7):
            raise ValueError("Expected 10000×10000 unsigned 8-bit RGBI")
        if not codestream.startswith(b"\xff\x4f\xff\x51"):
            raise ValueError("Missing JPEG2000 SIZ header")
        csiz = struct.unpack_from(">H", codestream, 40)[0]
        dimensions = struct.unpack_from(">4I", codestream, 8)
        if (csiz != 4 or dimensions != (SHEET_PIXELS, SHEET_PIXELS, 0, 0)
                or codestream[42:54] != b"\x07\x01\x01" * 4):
            raise ValueError("Codestream dimensions or sample spacing differ")
        gml_xml(xml, expected)
        affine, nodata = geo_tiff(tiff)
        if affine != [expected[0], CELL, 0, expected[3], 0, -CELL]:
            raise ValueError("GeoJP2 affine differs from the verified GMLJP2 bounds")
    except (ValueError, KeyError, struct.error, ET.ParseError, AttributeError) as error:
        raise ValueError(f"{name}: {error}") from error
    return {"boundsUtm": expected, "geoTransform": affine, "sourceNoData": nodata}
