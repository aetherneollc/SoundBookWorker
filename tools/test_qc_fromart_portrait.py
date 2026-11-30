from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import cv2
import numpy as np

from tools.qc_fromart_portrait import inspect, matte_edges


def encode(path: Path, frame: np.ndarray) -> None:
    height, width = frame.shape[:2]
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 24, (width, height))
    if not writer.isOpened():
        raise RuntimeError("Cannot create test MP4")
    try:
        for _ in range(24):
            writer.write(frame)
    finally:
        writer.release()


class PortraitQualityTest(TestCase):
    def test_letterbox_and_pillarbox_are_distinct(self):
        portrait = np.full((640, 360, 3), (45, 96, 141), dtype=np.uint8)
        landscape_in_portrait = portrait.copy()
        landscape_in_portrait[:219] = 0
        landscape_in_portrait[-219:] = 0
        self.assertEqual(set(matte_edges(landscape_in_portrait)), {"top", "bottom"})

        pillarbox = portrait.copy()
        pillarbox[:, :36] = 0
        pillarbox[:, -36:] = 0
        self.assertEqual(set(matte_edges(pillarbox)), {"left", "right"})
        self.assertFalse(matte_edges(portrait))

    def test_encoded_portrait_and_same_size_letterbox(self):
        portrait = np.full((320, 180, 3), (45, 96, 141), dtype=np.uint8)
        letterboxed = portrait.copy()
        letterboxed[:76] = 0
        letterboxed[-76:] = 0
        with TemporaryDirectory() as directory:
            normal_path = Path(directory) / "normal.mp4"
            bad_path = Path(directory) / "letterbox.mp4"
            encode(normal_path, portrait)
            encode(bad_path, letterboxed)
            self.assertEqual(inspect(normal_path, 180, 320)["frames"], 24)
            with self.assertRaisesRegex(ValueError, "Persistent top black bar"):
                inspect(bad_path, 180, 320)
            with self.assertRaisesRegex(ValueError, "Expected 360x640"):
                inspect(normal_path, 360, 640)
