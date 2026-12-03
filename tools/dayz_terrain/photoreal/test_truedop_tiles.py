import struct
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from truedop_metadata import GEO_TIFF_UUID, inspect_header
from truedop_tiles import archive_members, archive_record, digest, pixel_window, select_windows


NAME = "dop20rgbi_33_380_5828_2_be_2025.jp2"


def box(kind, data):
    return struct.pack(">I4s", len(data) + 8, kind) + data


def tiff(shift):
    tags = [
        (33550, 12, 3, struct.pack("<3d", 0.2, 0.2, 0)),
        (33922, 12, 6, struct.pack("<6d", 0., 0., 0., 380000. + shift, 5830000., 0.)),
        (34735, 3, 12, struct.pack("<12H", 1, 1, 0, 2, 1025, 0, 1, 1, 3072, 0, 1, 25833)),
    ]
    offset = 8 + 2 + len(tags) * 12 + 4
    directory = bytearray(b"II\x2a\x00\x08\x00\x00\x00" + struct.pack("<H", len(tags)))
    content = bytearray()
    for tag, kind, count, value in tags:
        directory.extend(struct.pack("<HHII", tag, kind, count, offset + len(content)))
        content.extend(value)
    return GEO_TIFF_UUID + directory + b"\0" * 4 + content


def jp2_header(shift=0):
    ns = "urn:ogc:def:crs:EPSG::25833"
    gml = f"""
    <gml:FeatureCollection xmlns:gml="http://www.opengis.net/gml">
        <gml:boundedBy><gml:Envelope srsName="{ns}">
        <gml:lowerCorner>380000 5828000</gml:lowerCorner><gml:upperCorner>382000 5830000</gml:upperCorner>
        </gml:Envelope></gml:boundedBy>
        <gml:RectifiedGrid dimension="2">
        <gml:limits><gml:GridEnvelope><gml:low>0 0</gml:low><gml:high>9999 9999</gml:high></gml:GridEnvelope></gml:limits>
        <gml:origin><gml:Point srsName="{ns}"><gml:pos>380000.1 5829999.9</gml:pos></gml:Point></gml:origin>
        <gml:offsetVector srsName="{ns}">0.2 0</gml:offsetVector>
        <gml:offsetVector srsName="{ns}">0 -0.2</gml:offsetVector>
        </gml:RectifiedGrid>
    </gml:FeatureCollection>""".strip().encode()
    ihdr = struct.pack(">IIHBBBB", 10000, 10000, 4, 7, 7, 1, 0)
    siz = (b"\xff\x4f\xff\x51" + struct.pack(">HH8IH", 50, 0, 10000, 10000, 0, 0, 10000, 10000, 0, 0, 4)
           + b"\x07\x01\x01" * 4)
    return (box(b"jP  ", b"\x0d\x0a\x87\x0a") + box(b"jp2h", box(b"ihdr", ihdr))
            + box(b"asoc", box(b"xml ", gml)) + box(b"uuid", tiff(shift)) + box(b"jp2c", siz))


class TrueDopTests(unittest.TestCase):
    def test_archive_preserves_an_official_wrapper_path(self):
        with TemporaryDirectory() as work:
            path = Path(work) / "Südost.zip"
            name = "dop20rgbi_33_380_5828_2_be_2026.jp2"
            with ZipFile(path, "w") as archive:
                archive.writestr("Südost/", b"")
                archive.writestr(f"Südost/{name}", jp2_header().ljust(65536, b"\0"))
            members = archive_members(path, 2026)
            self.assertEqual([member["name"] for member in members], [f"Südost/{name}"])
            self.assertEqual(members[0]["boundsUtm"], [380000, 5828000, 382000, 5830000])
            with ZipFile(path, "a") as archive:
                archive.writestr(name, jp2_header().ljust(65536, b"\0"))
            with self.assertRaisesRegex(ValueError, "duplicate sheet"):
                archive_members(path, 2026)

    def test_exact_affine_and_pixel_center_agreement(self):
        record = inspect_header(NAME, jp2_header())
        self.assertEqual(record["boundsUtm"], [380000, 5828000, 382000, 5830000])
        self.assertEqual(record["geoTransform"], [380000, 0.2, 0, 5830000, 0, -0.2])
        with self.assertRaisesRegex(ValueError, "GeoJP2 affine differs"):
            inspect_header(NAME, jp2_header(shift=0.1))
        with self.assertRaisesRegex(ValueError, "GMLJP2 disagrees"):
            inspect_header(NAME, jp2_header().replace(b"380000.1 5829999.9", b"380000.2 5829999.9"))

    def test_single_seam_window_and_half_open_pixel_coordinates(self):
        west = {"boundsUtm": [378000, 5828000, 380000, 5830000]}
        east = {"boundsUtm": [380000, 5828000, 382000, 5830000]}
        frame = [379904, 5828016, 380096, 5828208]
        index = {"archives": [{"members": [west, east]}]}
        regions = [part for _, _, part in select_windows(index, frame)]
        self.assertEqual([pixel_window(frame, part, 5) for part in regions],
                         [[0, 0, 480, 960], [480, 0, 960, 960]])
        self.assertEqual(pixel_window(west["boundsUtm"], regions[0], 5), [9520, 8960, 10000, 9920])
        with self.assertRaisesRegex(ValueError, "do not fully cover"):
            select_windows({"archives": [{"members": [west]}]}, frame)
        with self.assertRaisesRegex(ValueError, "regions overlap"):
            select_windows({"archives": [{"members": [west, west]}]}, frame)

    def test_receipt_reuses_verified_file_and_does_not_reuse_replacement(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            receipts = root / "receipts"
            receipts.mkdir()
            local = root / "fixture.zip"
            with ZipFile(local, "w") as archive:
                archive.writestr(NAME, jp2_header().ljust(65536, b"\0"))
            item = {"path": local.name, "url": "https://example.test/fixture.zip",
                    "size": local.stat().st_size, "sha256": digest(local)}
            checked = archive_record(root, item, receipts)
            with patch("truedop_tiles.archive_members", side_effect=AssertionError("Unnecessary reindex")):
                self.assertEqual(archive_record(root, item, receipts), checked)
            with local.open("r+b") as output:
                output.seek(200)
                previous = output.read(1)
                output.seek(200)
                output.write(bytes([previous[0] ^ 1]))
            with self.assertRaisesRegex(ValueError, "SHA-256 changed"):
                archive_record(root, item, receipts)


if __name__ == "__main__":
    unittest.main()
