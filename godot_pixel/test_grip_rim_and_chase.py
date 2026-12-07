"""Hands stay on the rim across the five steer gears, and the mirror uses the exterior chase pose."""

import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "asset_pipeline"))
from gen_driver_hands import _downsample_premul, _draw_wrapped_hand_pair_hi, _hand_ramps  # noqa: E402

DRIVE = ROOT / "v2" / "drive_fpv.gd"
ROAD = ROOT / "v2" / "road_art.gd"


def _ramps():
    return _hand_ramps({"warmth": 0.2, "luma": 140.0})


def _suv_wheel():
    scale = 320.0 / 1024.0
    return {
        "cx": 80.0,
        "cy": 142.0,
        "ox": 120.0 * scale,
        "oy": 118.0 * scale,
        "ix": 100.0 * scale,
        "iy": 98.0 * scale,
    }


def _pair(angle: float):
    wheel = _suv_wheel()
    back, front, contacts = _draw_wrapped_hand_pair_hi(
        wheel["cx"], wheel["cy"], wheel["ox"], wheel["oy"], wheel["ix"], wheel["iy"],
        angle, 320, 180, _ramps(), ss=4,
    )
    back_lo = _downsample_premul(back, (320, 180))
    front_lo = _downsample_premul(front, (320, 180))
    hole = (
        ((np.arange(320)[None, :] - wheel["cx"]) / (wheel["ix"] * 0.895)) ** 2
        + ((np.arange(180)[:, None] - wheel["cy"]) / (wheel["iy"] * 0.895)) ** 2
    ) <= 1.0
    back_lo[hole, 3] = 0
    front_lo[hole, 3] = 0
    return back_lo, front_lo, contacts, wheel


def _skin(rgba: np.ndarray) -> np.ndarray:
    rgb = rgba[..., :3].astype(np.int16)
    return (rgba[..., 3] == 255) & (rgb[..., 0] > 90) & (rgb[..., 0] > rgb[..., 1] + 8)


def test_five_gears_keep_thumbs_across_the_rim():
    previous = None
    wheel = _suv_wheel()
    mid_r = 0.5 * (wheel["ox"] + wheel["ix"])
    for angle in (-10.0, -5.0, 0.0, 5.0, 10.0):
        back, front, contacts, _wheel = _pair(angle)
        assert len(contacts) == 2
        combined = back.copy()
        mask = front[..., 3] == 255
        combined[mask] = front[mask]
        opaque = combined[..., 3] == 255
        assert int(opaque[179].sum()) >= 8
        assert int(opaque[179, :80].sum()) >= 4
        assert int(opaque[179, 80:].sum()) >= 4
        skin = _skin(combined)
        yy, xx = np.mgrid[0:180, 0:320]
        radius = np.hypot(xx - wheel["cx"], yy - wheel["cy"])
        for gx, gy in contacts:
            window = skin[max(0, int(gy) - 8): int(gy) + 9, max(0, int(gx) - 8): int(gx) + 9]
            assert int(window.sum()) >= 12, f"grip {gx:.1f},{gy:.1f} at {angle}"
            near = skin & (np.hypot(xx - gx, yy - gy) < 16.0) & (radius < mid_r - 1.0)
            assert int(near.sum()) >= 4, f"thumb does not cross the rim at {angle}"
        if previous is not None:
            union = np.count_nonzero(previous | opaque)
            overlap = np.count_nonzero(previous & opaque)
            assert union > 0 and overlap / union >= 0.55, f"steer step popped at {angle}"
        previous = opaque


def test_mirror_and_exterior_share_the_chase_pose():
    src = DRIVE.read_text(encoding="utf-8")
    assert "static func _chase_pose(" in src
    mirror = src.split("static func _paint_mirror_chase(", 1)[1].split("\nstatic func ", 1)[0]
    exterior = src.split("static func _paint_suv_chase_pair(", 1)[1].split("\nstatic func ", 1)[0]
    moto = src.split("static func _paint_block_moto(", 1)[1].split("\nstatic func ", 1)[0]
    assert "behind_m" in mirror and "chase_x_m" in mirror
    assert "1.35 * focal / behind" in mirror
    assert "behind_m" in exterior and "cam_gap + behind" in exterior
    assert "1.35 * focal_px / moto_d" in exterior
    assert "ground_y - wheel_r * 2" in moto
    paint = src.split("static func paint(", 1)[1]
    assert paint.count("_chase_pose(spec, frame_index)") >= 2
    assert '"chase_active": chase_pose["active"]' in paint
    assert '"behind_m": chase_pose["behind_m"]' in paint
    assert '"chase_x_m": chase_pose["x_m"]' in paint


def test_road_detail_fades_and_chase_scales_with_depth():
    src = ROAD.read_text(encoding="utf-8")
    assert "if t > 0.42" in src
    assert "if t > 0.68" in src
    assert "chase_depth" in src
    assert "chase_lead_depth" in src
    painter = src.split("static func _paint_depth_vehicle(", 1)[1].split("\nstatic func ", 1)[0]
    assert "pow(t, 1.38)" in painter
    assert "yy - wheel * 2" in painter
