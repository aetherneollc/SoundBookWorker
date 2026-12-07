"""Automatic vehicle QC: enclosed roof, separate hands, two cruiser gauges, 7-frame rear lean."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from qc_pixels import (  # noqa: E402
    qc_car_roof_enclosed,
    qc_driver_hands,
    qc_moto_cockpit_open_sky,
    qc_rear_single_helmet,
    qc_symmetry,
)
import gen_vehicles as gv  # noqa: E402

VEHICLES = ROOT / "library" / "vehicles"


def test_roof_qc_rejects_open_windshield_and_accepts_a_closed_band():
    open_roof = np.zeros((180, 320, 4), np.uint8)
    open_roof[4:, :, 3] = 255
    report = qc_car_roof_enclosed(Image.fromarray(open_roof, "RGBA"))
    assert report["ok"] is False
    closed = np.zeros((180, 320, 4), np.uint8)
    closed[:8, :] = (18, 18, 22, 255)
    closed[8:, 40:280, 3] = 0
    closed[8:, :40, 3] = 255
    closed[8:, 280:, 3] = 255
    report = qc_car_roof_enclosed(Image.fromarray(closed, "RGBA"))
    assert report["ok"] is True
    assert report["metrics"]["top4_opaque"] == 1.0


def test_moto_open_sky_qc_rejects_bad_horizon_and_corner_blobs():
    clean = np.zeros((180, 320, 4), np.uint8)
    clean[92:, :] = (32, 34, 40, 255)
    ok_rep = qc_moto_cockpit_open_sky(Image.fromarray(clean, "RGBA"), 68)
    assert ok_rep["ok"] is True
    assert ok_rep["metrics"]["top_sky_clear"] == 1.0

    # Rejects low horizon_y=18 (e.g. giant dials filling top of frame)
    low_hy = qc_moto_cockpit_open_sky(Image.fromarray(clean, "RGBA"), 18)
    assert low_hy["ok"] is False

    # Rejects unkeyed road blob in top-right corner
    corner_blob = clean.copy()
    corner_blob[4:38, 255:318] = (96, 98, 92, 255)
    bad_corner = qc_moto_cockpit_open_sky(Image.fromarray(corner_blob, "RGBA"), 68)
    assert bad_corner["ok"] is False

    # Rejects occluded upper sky (< 65% clear)
    blocked = np.zeros((180, 320, 4), np.uint8)
    blocked[20:, :] = (50, 50, 54, 255)
    bad_sky = qc_moto_cockpit_open_sky(Image.fromarray(blocked, "RGBA"), 68)
    assert bad_sky["ok"] is False


def test_rear_single_helmet_qc_rejects_twin_heads_and_accepts_centered_single_head():
    # Clean symmetric single-head rider silhouette
    good = np.zeros((84, 88, 4), np.uint8)
    # Single round helmet centered at x=44, y=14..26
    yy, xx = np.mgrid[0:84, 0:88]
    helmet = ((xx - 44) ** 2 + (yy - 20) ** 2) <= 36
    body = (yy >= 26) & (yy <= 62) & (np.abs(xx - 44) <= 14)
    tire = (yy >= 56) & (yy <= 82) & (np.abs(xx - 44) <= 6)
    good[helmet | body | tire] = (40, 44, 52, 255)
    rep_good = qc_rear_single_helmet(Image.fromarray(good, "RGBA"))
    assert rep_good["ok"] is True, rep_good
    assert rep_good["metrics"]["helmet_components"] == 1
    assert rep_good["metrics"]["valley_depth"] == 0

    # Disconnected two-headed mutant
    twin_sep = np.zeros((84, 88, 4), np.uint8)
    head_l = ((xx - 37) ** 2 + (yy - 20) ** 2) <= 25
    head_r = ((xx - 51) ** 2 + (yy - 20) ** 2) <= 25
    twin_sep[head_l | head_r | body | tire] = (40, 44, 52, 255)
    rep_sep = qc_rear_single_helmet(Image.fromarray(twin_sep, "RGBA"))
    assert rep_sep["ok"] is False

    # Touching two-headed mutant (merged neck, twin-dome dip like mirror-blended off-center helmet)
    twin_touch = np.zeros((84, 88, 4), np.uint8)
    dome_l = ((xx - 39) ** 2 + (yy - 20) ** 2) <= 36
    dome_r = ((xx - 49) ** 2 + (yy - 20) ** 2) <= 36
    twin_touch[dome_l | dome_r | body | tire] = (40, 44, 52, 255)
    rep_touch = qc_rear_single_helmet(Image.fromarray(twin_touch, "RGBA"))
    assert rep_touch["ok"] is False

    # Off-center single helmet (> 3px off tire center)
    off_center = np.zeros((84, 88, 4), np.uint8)
    head_off = ((xx - 50) ** 2 + (yy - 20) ** 2) <= 36
    off_center[head_off | body | tire] = (40, 44, 52, 255)
    rep_off = qc_rear_single_helmet(Image.fromarray(off_center, "RGBA"))
    assert rep_off["ok"] is False


def test_rear_contract_is_seven_frames_at_twenty_two_degrees():
    assert gv.REAR_ANGLES == (-22.0, -15.0, -7.5, 0.0, 7.5, 15.0, 22.0)
    assert gv.WHEEL_ANGLES == (-10.0, -5.0, 0.0, 5.0, 10.0)
    assert gv.REAR_CELL == (88, 84)


def test_built_cars_have_enclosed_roofs_and_separate_hands():
    for vid in ("jdm_coupe", "offroad_suv"):
        meta = json.loads((VEHICLES / vid / "vehicle.json").read_text(encoding="utf-8"))
        assert meta["schema_version"] == 3
        assert meta["wheel_angles"] == [-10.0, -5.0, 0.0, 5.0, 10.0]
        assert meta["hands_sheet"] == "hands_rot_sheet.png"
        assert meta["hands_style"] == "bare_car"
        assert meta["hands_pos"] == meta["wheel_pos"]
        assert meta["hands_frames"] == 5
        assert meta["hands_angles"] == [-10.0, -5.0, 0.0, 5.0, 10.0]
        assert "hood_color" not in meta
        roof = qc_car_roof_enclosed(VEHICLES / vid / "cockpit.png")
        assert roof["ok"], roof
        with Image.open(VEHICLES / vid / "hands_rot_sheet.png") as sheet:
            cell_w, cell_h = meta["hands_cell"]
            assert sheet.size == (cell_w * 5, cell_h)
            mid = sheet.crop((2 * cell_w, 0, 3 * cell_w, cell_h))
        plate = Image.new("RGBA", (320, 180), (0, 0, 0, 0))
        plate.paste(mid, (meta["hands_pos"][0] - cell_w // 2, meta["hands_pos"][1] - cell_h // 2), mid)
        opaque = np.asarray(plate)[..., 3] == 255
        assert int(opaque[179].sum()) >= 4


def test_cruiser_dials_are_two_and_above_the_bars():
    meta = json.loads((VEHICLES / "cruiser_moto" / "vehicle.json").read_text(encoding="utf-8"))
    assert len(meta["dials"]) == 2
    kinds = [dial["kind"] for dial in meta["dials"]]
    assert kinds == ["rpm", "speed"]
    handlebar = meta["handlebar_y_raw"]
    for dial in meta["dials"]:
        assert dial["center_raw"][1] < handlebar + 8
        assert int(dial["cy"]) < 90


def test_built_motos_have_clean_open_sky_and_valid_horizon():
    for vid in ("sport_moto", "cruiser_moto"):
        meta = json.loads((VEHICLES / vid / "vehicle.json").read_text(encoding="utf-8"))
        assert 40 <= int(meta["horizon_y"]) <= 85, f"{vid} horizon_y={meta['horizon_y']}"
        sky = qc_moto_cockpit_open_sky(VEHICLES / vid / "cockpit.png", meta["horizon_y"])
        assert sky["ok"], f"{vid} open_sky failed: {sky}"
        assert sky["metrics"]["top_sky_clear"] >= 0.65


def test_rear_sheets_are_seven_upright_single_helmet_frames():
    for vid in ("sport_moto", "cruiser_moto"):
        meta = json.loads((VEHICLES / vid / "vehicle.json").read_text(encoding="utf-8"))
        assert meta["rear_frames"] == 7
        assert meta["rear_angles"] == [-22.0, -15.0, -7.5, 0.0, 7.5, 15.0, 22.0]
        with Image.open(VEHICLES / vid / "rear_sheet.png") as sheet:
            assert sheet.size[0] == 7 * gv.REAR_CELL[0]
            assert sheet.size[1] == gv.REAR_CELL[1]
            cell_w = sheet.size[0] // 7
            center = sheet.crop((3 * cell_w, 0, 4 * cell_w, sheet.size[1]))
        helmet_qc = qc_rear_single_helmet(center)
        assert helmet_qc["ok"], f"{vid} rear single-helmet QC failed: {helmet_qc}"
        assert helmet_qc["metrics"]["helmet_components"] == 1
        assert helmet_qc["metrics"]["valley_depth"] <= 1
        assert helmet_qc["metrics"]["centroid_dx"] <= 3.0
        assert qc_symmetry(center) >= 0.85
        assert abs(helmet_qc["metrics"]["tilt_deg"]) < 2.0


def test_stylize_pixel_cockpit_keeps_alpha_and_collapses_noise():
    rng = np.random.default_rng(3)
    noise = rng.integers(70, 170, (48, 64), np.uint8)
    rgb = np.stack(
        [noise, np.clip(noise.astype(np.int16) - 10, 0, 255), np.clip(noise.astype(np.int16) - 20, 0, 255)],
        axis=-1,
    ).astype(np.uint8)
    rgb[:, :32] = (30, 32, 38)
    alpha = np.full((48, 64), 255, np.uint8)
    alpha[:3, :] = 0
    src = Image.fromarray(np.dstack([rgb, alpha]), "RGBA")
    out = np.asarray(gv._stylize_pixel_cockpit(src))
    assert np.array_equal(out[..., 3], alpha)
    luma = 0.299 * out[..., 0] + 0.587 * out[..., 1] + 0.114 * out[..., 2]
    assert len(np.unique(luma[3:].astype(np.uint8))) < len(np.unique(noise))


def test_mirror_rects_and_bare_hands_and_qc_gates():
    from qc_pixels import qc_cutout_clean, qc_driver_hands

    for vid, keys in {
        "jdm_coupe": ("rearview_mirror_rect", "left_mirror_rect"),
        "offroad_suv": ("rearview_mirror_rect", "left_mirror_rect", "right_mirror_rect"),
        "sport_moto": ("left_mirror_rect", "right_mirror_rect"),
        "cruiser_moto": ("left_mirror_rect", "right_mirror_rect"),
    }.items():
        meta = json.loads((VEHICLES / vid / "vehicle.json").read_text(encoding="utf-8"))
        with Image.open(VEHICLES / vid / "cockpit.png") as cockpit:
            assert cockpit.size == (320, 180)
            rgba = np.asarray(cockpit.convert("RGBA"))
            opaque = rgba[rgba[..., 3] >= 128][:, :3]
            opaque_colors = np.unique(opaque, axis=0)
        assert len(opaque_colors) <= 64, f"{vid} still has photographic color noise ({len(opaque_colors)})"
        for key in keys:
            x, y, w, h = (int(v) for v in meta[key])
            assert w >= 3 and h >= 3, f"{vid} {key}"
            assert 0 <= x and 0 <= y and x + w <= 320 and y + h <= 180
        rear = VEHICLES / vid / "rear.png"
        cut = qc_cutout_clean(rear)
        assert cut["ok"], f"{vid} rear cutout {cut}"
    for vid in ("jdm_coupe", "offroad_suv"):
        meta = json.loads((VEHICLES / vid / "vehicle.json").read_text(encoding="utf-8"))
        cw, ch = meta["hands_cell"]
        with Image.open(VEHICLES / vid / "hands_rot_sheet.png") as sheet:
            mid = np.asarray(sheet.crop((2 * cw, 0, 3 * cw, ch)).convert("RGBA"))
        rgb = mid[mid[..., 3] == 255][:, :3].astype(np.int16)
        skin = (rgb[:, 0] > 90) & (rgb[:, 0] > rgb[:, 1] + 8) & (rgb[:, 0] > rgb[:, 2] + 15)
        assert int(skin.sum()) >= 40, f"{vid} bare skin pixels {int(skin.sum())}"
        grips = []
        # Grip neighborhoods are checked by the generator; here the neutral cell must
        # reach the bottom edge (forearms) and stay binary.
        assert set(np.unique(mid[..., 3]).tolist()) <= {0, 255}
        assert int((mid[-1, :, 3] == 255).sum()) >= 4
        plate = Image.new("RGBA", (320, 180), (0, 0, 0, 0))
        cell = Image.fromarray(mid, "RGBA")
        plate.paste(cell, (meta["hands_pos"][0] - cw // 2, meta["hands_pos"][1] - ch // 2), cell)
        # The wheel opening stays clear when the published grip points are used.
        center = (float(meta["wheel_pos"][0]), float(meta["wheel_pos"][1]))
        # Approximate rim grips from the stored wheel center if the builder did not persist them.
        grips = [(center[0] - 28.0, center[1] - 6.0), (center[0] + 28.0, center[1] - 6.0)]
        report = qc_driver_hands(plate, grips, center, (18.0, 16.0))
        assert report["metrics"]["hole_px"] == 0


def test_offroad_suv_hi_hands_stay_above_the_lowres_cell():
    """The realism strip is the pre-downsample plate. The 320 sheet stays beside it."""
    meta = json.loads((VEHICLES / "offroad_suv" / "vehicle.json").read_text(encoding="utf-8"))
    low_cell = meta["wheel_hands_cell"]
    with Image.open(VEHICLES / "offroad_suv" / "wheel_hands_rot_sheet.png") as low:
        assert low.size == (low_cell[0] * 5, low_cell[1])
        assert low_cell[0] <= 320
    hi_path = VEHICLES / "offroad_suv" / "wheel_hands_rot_sheet_hi.png"
    assert hi_path.is_file()
    frames = int(meta.get("wheel_hands_frames", 5))
    with Image.open(hi_path) as hi:
        assert hi.width % frames == 0
        frame_w = hi.width // frames
        assert frame_w > 320
        assert hi.height > low_cell[1]
        assert hi.size != low.size
