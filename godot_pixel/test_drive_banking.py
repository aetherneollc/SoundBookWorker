"""Source invariants for motorcycle banking and the photo cockpit HUD."""

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parent
DRIVE = ROOT / "v2" / "drive_fpv.gd"


def _src() -> str:
    return DRIVE.read_text(encoding="utf-8")


def _func(src: str, name: str) -> str:
    body = src.split(f"static func {name}(", 1)[1]
    nxt = body.find("\nstatic func ")
    return body if nxt < 0 else body[:nxt]


def test_moto_lean_sign_and_camera_roll():
    src = _src()
    assert "k * 2800.0" in src
    assert "-k * 2800" not in src
    assert "(-k * 450.0)" not in src
    assert "-lean_deg * 0.35" in src
    assert "-lean_deg * 0.55" in src
    paint = _func(src, "paint")
    assert "lean_deg = clampf(k * 2800.0 + lane_steer * 18.0, -22.0, 22.0)" in paint
    assert 'mode == "moto_chase" or mode == "moto_fpv"' in paint


def test_moto_chase_does_not_return_before_banking():
    paint = _func(_src(), "paint")
    roll = paint.find("_blit_rolled_world(")
    bike = paint.find("_paint_chase_bike(")
    assert roll != -1 and bike != -1
    assert roll < bike
    assert "return" not in paint[roll:bike]
    assert not re.search(
        r'if mode == "moto_chase":\s*_paint_chase_bike\([\s\S]*?\)\s*return',
        paint,
    )


def test_rear_sheet_deadzone_and_frame_count():
    src = _src()
    bike = _func(src, "_paint_chase_bike")
    assert "_frame_from_deg(lean_deg, n_frames, 1.8)" in bike
    assert "3.2" not in bike
    count = _func(src, "_rear_frame_count")
    assert "rear_frames" in count
    assert "return 7" in count
    assert "return 5" in count
    assert "% 7 == 0" in count


def test_hands_sheet_paints_over_the_wheel():
    src = _src()
    assert 'hands_rot_sheet' in src
    hud = _func(src, "_paint_photo_hud")
    wheel = hud.find("_draw_wheel_sheet(")
    hands = hud.find("_draw_hands_sheet(")
    assert 0 <= wheel < hands
    drawer = _func(src, "_draw_hands_sheet")
    assert "hands_frames" in drawer
    assert "hands_pos" in drawer
    assert "wheel_pos" in drawer
    assert "_frame_from_deg(steer_deg, n_h, 2.0)" in drawer


def test_portrait_photo_does_not_return_before_hud():
    src = _src()
    assert re.search(r"if has_photo:\s*return", src) is None
    paint = _func(src, "paint")
    call = paint.find("_paint_portrait_photo(")
    ret = paint.find("return", call)
    assert call != -1 and ret != -1 and call < ret
    assert paint.find("_paint_photo_hud(", call) < ret
    helper = _func(src, "_paint_portrait_photo")
    hud = helper.find("_paint_photo_hud(")
    assert hud != -1
    assert "return" not in helper[:hud]


def test_chase_speed_feel_and_car_suspension():
    src = _src()
    assert "Brake nose-dive" in src
    assert "Acceleration squat" in src
    assert "_smooth_steer_return" in src
    assert "_lagged_cam_x" in src
    assert "-lean_deg * 5.0 / 22.0" in src
    assert "_paint_taillight_trail" in src
    assert "_paint_speed_wind" in src
    assert "speed_mps * 3.6" in src
    assert "road_flow" in src
    paint = _func(src, "paint")
    assert "_paint_traffic(" in paint
    assert "spec)" in paint or ", spec)" in paint
    assert "speed_mps" in paint
    assert "_paint_live_mirrors(" in paint
    bike = _func(src, "_paint_chase_bike")
    assert "_paint_taillight_trail(" in bike
    assert "Grounded rear-tire shadow" in bike
