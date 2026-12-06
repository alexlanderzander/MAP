"""Reprojection prototype must refuse ambiguous IDs, wrong tile revisions and bad control points."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import cv2
import numpy as np

from photo_registration import source_street_polyline, _photo_band

ROOT=Path(__file__).parent
SPEC=json.loads((ROOT/"sophienstrasse5_manual_calibration.json").read_text(encoding="utf-8"))
STREET_POLYGON=[
 [391565.897,5820657.231],[391563.801,5820658.184],[391558.549,5820660.573],
 [391561.336,5820665.717],[391561.661,5820666.317],
 [391564.543,5820671.634],[391565.469,5820670.938],[391569.096,5820669.173],
 [391571.147,5820668.175],[391577.944,5820664.868],
 [391575.231,5820658.924],[391572.558,5820657.894],[391568.164,5820656.2]]
HASH="ed927ae9ab86d06815eaa9e95e4a7abf328a876e7e680986192314155e203a08"


def sample_report():
    return {"frontage_candidates":[{"citygml_id":"DEBE01YYK00006AF",
                                   "frontage_candidate":True,"ground_utm":STREET_POLYGON}],
            "geometry_sha256":HASH,"expected_previous_tile_sha256":HASH,
            "address_verified":True}


class PhotoPrototypeTests(unittest.TestCase):
    def test_correct_street_face_not_rear(self):
        line,edges,length=source_street_polyline(sample_report())
        self.assertEqual(edges,[5,6,7,8])
        self.assertGreater(length,12)
        self.assertLess(length,20)
        self.assertEqual(SPEC["building_id"],"DEBE01YYK00006AF")

    def test_new_official_tile_needs_recalibration(self):
        report=sample_report()
        report["geometry_sha256"]="f"*64
        with self.assertRaisesRegex(ValueError,"calibrate"):
            source_street_polyline(report)

    def test_wrong_lo_d2_id_must_not_reuse_photo(self):
        report=sample_report()
        report["frontage_candidates"][0]["citygml_id"]="DEBE01YYK00005P3"
        with self.assertRaisesRegex(ValueError,"different house"):
            source_street_polyline(report)

    def test_manual_corners_are_legal_pixels(self):
        for key in ("upper_quad_tl_tr_br_bl","ground_quad_tl_tr_br_bl"):
            controls=np.asarray(SPEC[key])
            self.assertEqual(controls.shape,(4,2))
            self.assertTrue((controls[:,0]<SPEC["image_dimensions_px"][0]).all())
            self.assertTrue((controls[:,1]<SPEC["image_dimensions_px"][1]).all())
        self.assertFalse(SPEC["auto_photo_registration_passed"])
        self.assertFalse(SPEC["native_game_approved"])

    def test_rectification_writes_pixels(self):
        source=np.full((120,150,3),[80,150,190],dtype=np.uint8)
        controls=[[12,10],[130,8],[133,105],[9,108]]
        with TemporaryDirectory() as tmp:
            out=Path(tmp)/"warp.png"
            matrix=_photo_band(source,controls,(256,256),out)
            result=cv2.imread(str(out))
            self.assertEqual(result.shape,(256,256,3))
            self.assertEqual(len(matrix),3)
            self.assertGreater(np.asarray(result).mean(),1)

    def test_missing_trust_corners_are_blocked(self):
        source=np.zeros((100,100,3),dtype=np.uint8)
        with TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError,"outside"):
                _photo_band(source,[[1,1],[110,1],[110,99],[1,99]],
                            (256,256),Path(tmp)/"invalid.png")


if __name__=="__main__":
    unittest.main()
