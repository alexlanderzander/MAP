"""Offline video intake tests: synthetic video, never real facade evidence."""
import tempfile
import unittest
from pathlib import Path
import cv2
import numpy as np
from video_reference import select,sha


class VideoIntakeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.video=self.root/"synthetic.avi"
        writer=cv2.VideoWriter(str(self.video),cv2.VideoWriter_fourcc(*"MJPG"),10,(640,480))
        self.assertTrue(writer.isOpened())
        rng=np.random.default_rng(42)
        image=rng.integers(0,256,(480,640,3),dtype=np.uint8)
        for k in range(60):
            if k<20:frame=np.zeros_like(image)+128
            elif k<40:frame=image
            else:frame=np.roll(image,90,axis=1)
            writer.write(frame)
        writer.release()
        self.manifest={"building_id":"SYNTHETIC_TEST_ONLY","source":"locally generated test pattern",
                       "captured_date":"2026-01-01","rights_basis":"original synthetic test data",
                       "reference_use_authorized":True,"video_sha256":sha(self.video)}

    def test_extract_sharp_novel_keyframes_and_keep_unregistered(self):
        result=select(self.video,self.manifest,self.root/"frames",interval=.5)
        self.assertEqual(result["frame_count"],2)
        self.assertGreater(result["skipped"]["blur"],0)
        self.assertGreater(result["skipped"]["duplicate"],0)
        self.assertFalse(result["eligible_for_geometry_reconstruction"])
        self.assertFalse(result["photo_or_video_pixels_allowed_in_game"])
        self.assertFalse(result["camera_poses_verified"])
        self.assertFalse(result["facade_assignment_verified"])
        for f in result["frames"]:
            self.assertEqual(f["sha256"],sha(self.root/"frames"/f["file"]))

    def test_rights_and_hash_are_mandatory(self):
        for modified in (dict(self.manifest,reference_use_authorized=False),
                         dict(self.manifest,video_sha256="0"*64)):
            with self.assertRaises(ValueError):
                select(self.video,modified,self.root/"blocked")
        self.assertFalse((self.root/"blocked").exists())


if __name__=="__main__":unittest.main()
