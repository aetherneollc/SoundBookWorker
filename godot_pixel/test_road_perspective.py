import json
import math
import re
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from render_pixel_story import _load_scene_v2, validate_stage_v2

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'asset_pipeline'))
from qc_pixels import qc_cutout_clean, qc_symmetry  # noqa: E402

VEHICLES = ROOT / 'library' / 'vehicles'
GLASS_WINDOWS = ('windshield', 'left_window', 'right_window')
TRAFFIC_SPRITES = ('sedan_rear', 'suv_rear', 'van_rear', 'sedan_front')


def test_road_contract_rejects_outside_horizon(tmp_path):
    folder = tmp_path / 'scenes' / 'road'
    folder.mkdir(parents=True)
    (folder / 'bg.png').write_bytes(b'placeholder')
    scene = {'size': [320, 320], 'road_perspective': {
        'horizon': 310, 'vanishing_x': 160, 'half_near': 122, 'speed': 3, 'bend': 18}}
    (folder / 'scene.json').write_text(json.dumps(scene))
    with pytest.raises(ValueError, match='horizon outside scene'):
        _load_scene_v2(tmp_path, 'road')
    scene['road_perspective']['horizon'] = 120
    (folder / 'scene.json').write_text(json.dumps(scene))
    assert _load_scene_v2(tmp_path, 'road')[0]['road_perspective']['horizon'] == 120


def test_cockpit_forbids_external_kart():
    from make_road_sample import build_road
    path = build_road()
    stage = json.loads(path.read_text(encoding='utf-8'))
    validate_stage_v2(stage, path.parent)
    stage['shots'][0]['props'] = [{'id': 'kart', 'at': [160, 248]}]
    with pytest.raises(ValueError, match='cockpit shot cannot draw external'):
        validate_stage_v2(stage, path.parent)


def _glass_clear_ratio(alpha: np.ndarray, poly) -> float:
    """Share of a 1px-eroded glass polygon whose cockpit alpha is fully clear."""
    mask = np.zeros((180, 320), np.uint8)
    points = np.round(np.asarray(poly, np.float64)).astype(np.int32)
    cv2.fillPoly(mask, [points], 1)
    eroded = cv2.erode(mask, np.ones((3, 3), np.uint8), iterations=1)
    selected = eroded > 0
    assert int(selected.sum()) > 0, 'glass polygon eroded away'
    return float((alpha[selected] == 0).mean())


def test_glass_polygons_are_transparent():
    for vid in ('jdm_coupe', 'offroad_suv'):
        vdir = VEHICLES / vid
        meta = json.loads((vdir / 'vehicle.json').read_text(encoding='utf-8'))
        glass = meta['glass_polys_px']
        with Image.open(vdir / 'cockpit.png') as im:
            assert im.size == (320, 180)
            arr = np.asarray(im.convert('RGBA'))
        for window in GLASS_WINDOWS:
            assert window in glass
            ratio = _glass_clear_ratio(arr[..., 3], glass[window])
            assert ratio >= 0.95, f'{vid} {window} clear ratio {ratio:.3f}'


def test_original_steering_native_dials_and_no_fake_hood():
    packs = [path for path in VEHICLES.iterdir() if path.is_dir() and (path / 'vehicle.json').is_file()]
    assert {path.name for path in packs} >= {'jdm_coupe', 'offroad_suv', 'sport_moto', 'cruiser_moto'}
    for vdir in VEHICLES.iterdir():
        if vdir.is_dir():
            assert (vdir / 'wheel_sheet.png').exists() is False
    for vdir in packs:
        meta = json.loads((vdir / 'vehicle.json').read_text(encoding='utf-8'))
        assert 'hood_color' not in meta
        if vdir.name in ('jdm_coupe', 'offroad_suv'):
            assert (vdir / 'wheel_rot_sheet.png').is_file()
            assert (vdir / 'dial_mask.png').is_file()
            assert 'vp' in meta
            assert 'camera_height_m' in meta
            assert 'dials' in meta and len(meta['dials']) >= 2
            assert (vdir / 'hands_rot_sheet.png').is_file()
            assert meta.get('hands_sheet') == 'hands_rot_sheet.png'
        elif vdir.name == 'sport_moto':
            assert 'tft_screen_rect' in meta
            assert 'tft_digits_rect_px' in meta
        elif vdir.name == 'cruiser_moto':
            assert (vdir / 'dial_mask.png').is_file()
            dials = meta.get('dials') or []
            assert len(dials) == 2
            assert all(int(dial['cy']) < 90 for dial in dials)


def _smoothstep(t: float) -> float:
    x = min(1.0, max(0.0, t))
    return x * x * (3.0 - 2.0 * x)


def _lerpf(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _parsed_lane_x(gd: str):
    """Evaluate ``_lane_state`` from the constants and branch windows in drive_fpv.gd."""
    outer = float(re.search(r'const LANE_OUTER_M :=\s*([0-9.]+)', gd).group(1))
    inner = float(re.search(r'const LANE_INNER_M :=\s*([0-9.]+)', gd).group(1))
    assert outer == 5.25 and inner == 1.75
    assert re.search(r'var lane_x := LANE_OUTER_M', gd)
    assert re.search(r'"veh_x_m":\s*lane_x', gd)
    assert 'fposmod(float(frame_index), 180.0)' in gd
    to_inner = re.search(
        r'if cyc >= ([0-9.]+) and cyc < ([0-9.]+):\s*'
        r'u = \(cyc - ([0-9.]+)\) / ([0-9.]+)\s*'
        r'lane_x = lerpf\(LANE_OUTER_M, LANE_INNER_M, _smoothstep\(u\)\)',
        gd,
    )
    hold = re.search(
        r'elif cyc >= ([0-9.]+) and cyc < ([0-9.]+):\s*lane_x = LANE_INNER_M',
        gd,
    )
    to_outer = re.search(
        r'elif cyc >= ([0-9.]+) and cyc < ([0-9.]+):\s*'
        r'u = \(cyc - ([0-9.]+)\) / ([0-9.]+)\s*'
        r'lane_x = lerpf\(LANE_INNER_M, LANE_OUTER_M, _smoothstep\(u\)\)',
        gd,
    )
    assert to_inner and hold and to_outer
    in_a, in_b, in_origin, in_dur = (float(part) for part in to_inner.groups())
    hold_a, hold_b = (float(part) for part in hold.groups())
    out_a, out_b, out_origin, out_dur = (float(part) for part in to_outer.groups())

    def veh_x_m(frame_index: int) -> float:
        cyc = math.fmod(float(frame_index), 180.0)
        if cyc < 0.0:
            cyc += 180.0
        if in_a <= cyc < in_b:
            u = (cyc - in_origin) / in_dur
            return _lerpf(outer, inner, _smoothstep(u))
        if hold_a <= cyc < hold_b:
            return inner
        if out_a <= cyc < out_b:
            u = (cyc - out_origin) / out_dur
            return _lerpf(inner, outer, _smoothstep(u))
        return outer

    return veh_x_m


def test_drive_fpv_pinhole_lane_stays_off_centerline():
    gd = (ROOT / 'v2' / 'drive_fpv.gd').read_text(encoding='utf-8')
    assert '_draw_moto_tft' not in gd
    assert '5.25' in gd and '1.75' in gd
    veh_x_m = _parsed_lane_x(gd)
    samples = [veh_x_m(frame) for frame in range(0, 181)]
    assert min(samples) >= 1.75
    assert all(abs(sample - 0.0) > 1.2 for sample in samples)
    assert all(1.75 <= sample <= 5.25 for sample in samples)
    assert any(abs(sample - 1.75) < 1e-9 for sample in samples)


def _pca_tilt_deg(opaque: np.ndarray) -> float:
    """Degrees between the silhouette principal axis and vertical."""
    ys, xs = np.nonzero(opaque)
    assert len(xs) >= 3
    centered = np.stack([xs.astype(np.float64) - xs.mean(), ys.astype(np.float64) - ys.mean()])
    vals, vecs = np.linalg.eigh(np.cov(centered))
    vx, vy = vecs[:, int(np.argmax(vals))]
    if vy > 0:
        vx, vy = -vx, -vy
    return float(math.degrees(math.atan2(float(vx), float(-vy))))


def _assert_upright(image, label: str) -> None:
    if not isinstance(image, Image.Image):
        image = Image.open(image).convert('RGBA')
    arr = np.asarray(image.convert('RGBA'))
    symmetry = qc_symmetry(image)
    tilt = _pca_tilt_deg(arr[..., 3] > 0)
    assert symmetry >= 0.85, f'{label} symmetry {symmetry:.3f}'
    assert abs(tilt) < 2.0, f'{label} tilt {tilt:.3f} deg'


def test_motorcycle_rear_is_upright_and_symmetric():
    for vid in ('sport_moto', 'cruiser_moto'):
        vdir = VEHICLES / vid
        rear_path = vdir / 'rear.png'
        _assert_upright(rear_path, f'{vid} rear')
        cutout = qc_cutout_clean(rear_path)
        assert cutout['ok'], f'{vid} rear: {cutout}'
        meta = json.loads((vdir / 'vehicle.json').read_text(encoding='utf-8'))
        frames = int(meta.get('rear_frames', 7))
        assert frames == 7
        assert meta.get('rear_angles') == [-22.0, -15.0, -7.5, 0.0, 7.5, 15.0, 22.0]
        with Image.open(vdir / 'rear_sheet.png') as sheet:
            assert sheet.width % frames == 0
            cell_w = sheet.width // frames
            center_i = frames // 2
            center = sheet.crop((center_i * cell_w, 0, (center_i + 1) * cell_w, sheet.height))
            _assert_upright(center, f'{vid} rear center frame')

    traffic = VEHICLES / 'traffic'
    sprites = [traffic / f'{name}.png' for name in TRAFFIC_SPRITES]
    assert len(list(traffic.glob('*.png'))) == 4
    for sprite in sprites:
        assert sprite.is_file()
        cutout = qc_cutout_clean(sprite)
        assert cutout['ok'], f'{sprite.name}: {cutout}'
        symmetry = qc_symmetry(sprite)
        assert symmetry >= 0.75, f'{sprite.name} symmetry {symmetry:.3f}'


def test_head_parallax_mirrors_and_shared_mileage_are_wired():
    gd = (ROOT / 'v2' / 'drive_fpv.gd').read_text(encoding='utf-8')
    for token in (
        'HEAD_YAW_LIMIT := 28.0',
        'HEAD_PITCH_LIMIT := 6.0',
        'head_yaw_deg',
        'head_pitch_deg',
        'head_yaw_keyframes',
        'head_turn_demo',
        'PARALLAX_FAR',
        'PARALLAX_ROAD',
        'PARALLAX_CABIN',
        'PARALLAX_COLUMN',
        'rearview_mirror_rect',
        'left_mirror_rect',
        'k_back := -k',
        'hill_slope',
        'MILE_GANTRY_M := 120.0',
        'MILE_OVERPASS_M := 260.0',
        'MILE_TUNNEL_M := 420.0',
        's_start_m',
        'speed_profile',
        'route_segments',
        'off_ramp',
    ):
        assert token in gd, token
    for vid in ('jdm_coupe', 'offroad_suv'):
        meta = json.loads((VEHICLES / vid / 'vehicle.json').read_text(encoding='utf-8'))
        assert meta.get('hands_style') == 'bare_car'
        for key in ('rearview_mirror_rect', 'left_mirror_rect'):
            rect = meta[key]
            assert len(rect) == 4 and rect[2] >= 3 and rect[3] >= 3
