"""Synthetic regression fixtures for the rendered performance diagnostics."""
from pathlib import Path
import sys

import pytest

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qc.performance_audit import audit, motion, scale_ratio


def texture():
    pixels = np.random.default_rng(2026).integers(0, 256, (216, 480), dtype=np.uint8)
    return cv2.GaussianBlur(pixels, (3, 3), .8)


def test_camera_motion_does_not_count_as_sprite_motion():
    frame = texture()
    pan = np.roll(frame, 4, axis=1)
    raw, residual = motion(frame, pan)
    assert raw > .1
    assert residual < .005
    pan[80:130, 90:150] = 0
    assert motion(frame, pan)[1] > .02
    assert scale_ratio(frame, pan) == pytest.approx(1., abs=.01)


def test_zoom_and_indeterminate_views():
    frame = texture()
    zoom = cv2.getRotationMatrix2D((240, 108), 0, 1.3)
    assert scale_ratio(frame, cv2.warpAffine(frame, zoom, (480, 216))) == pytest.approx(1.3, abs=.02)
    blank = np.zeros_like(frame)
    assert scale_ratio(blank, blank) is None
    assert motion(blank, frame)[1] is None


def test_static_credits_cuts_and_mismatched_timing(tmp_path):
    video = tmp_path / "example.avi"
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"MJPG"), 12, (480, 216))
    if not writer.isOpened():
        pytest.skip("OpenCV build lacks MJPG encoder")
    try:
        for value in [40] * 36 + [120] * 12 + [220] * 36:
            writer.write(np.full((216, 480, 3), value, np.uint8))
    finally:
        writer.release()
    stage = {"fps": 12, "shots": [
        {"id": "hold", "start_frame": 0, "end_frame": 36},
        {"id": "cut", "start_frame": 36, "end_frame": 48},
        {"id": "titles", "start_frame": 48, "end_frame": 84, "is_credits": True},
    ]}
    result = audit(video, stage)
    assert result["summary"]["still_2s"] == ["hold"]
    assert result["summary"]["shots"] == 2
    assert result["summary"]["matched_transitions"] == 0
    assert result["shots"][1]["sample_pairs"] == 5
    with pytest.raises(ValueError, match="FPS"):
        audit(video, dict(stage, fps=24))
    stage["shots"][-1]["end_frame"] += 1
    with pytest.raises(ValueError, match="ends before"):
        audit(video, stage)
