from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from pixelize import load_palette
from qc_pixels import (
    qc_character,
    qc_cinematic_character,
    qc_image,
    qc_prop,
    qc_scene,
    qc_video,
    quarantine_failed_asset,
)

PIPELINE = Path(__file__).resolve().parent
SOURCE = {
    "origin": "authored", "provider": "", "model": "", "prompt": "",
    "seed": 0, "cost_usd": 0, "license": "", "author": "", "source_url": "",
    "input_hash": "", "created_at": "2026-12-02T00:00:00Z",
}
_CHAR_PAL = load_palette("character")
OUTLINE = (*_CHAR_PAL.role("outline")[:3], 255)
FILL = (*_CHAR_PAL.colors[1], 255)


def _write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _opaque_bg(path: Path, color=(19, 17, 31)) -> None:
    Image.new("RGB", (320, 320), color).save(path)


def _scene_json(**overrides) -> dict:
    data = {
        "schema_version": 1,
        "scene_id": "konbini_night",
        "title": "深夜便利店门口",
        "template": "street_storefront",
        "time_of_day": "night",
        "palette": "night",
        "tags": ["街道"],
        "size": [320, 320],
        "layers": [{"file": "bg.png", "z": "back"}],
        "occluders": [],
        "lanes": {"far": 204, "mid": 222, "near": 240},
        "walk_x": [16, 304],
        "camera_default": {"landscape": {"y": 80}, "portrait": {"x": 70}},
        "anchors": {"door": {"x": 160, "lane": "far", "desc": "店门口"}},
        "states": {"door": {"default": "closed", "values": {"closed": None, "open": None}}},
    }
    data.update(overrides)
    return data


def _draw_actor(cell: Image.Image, shift: int = 0) -> None:
    draw = ImageDraw.Draw(cell)
    left = 28 + shift
    draw.rectangle((left, 6, left + 16, 95), fill=OUTLINE)
    draw.rectangle((left + 1, 7, left + 15, 94), fill=FILL)


def _character_sheet(frames_walk: int = 6) -> Image.Image:
    rows = 6
    width = max(frames_walk, 2) * 72
    sheet = Image.new("RGBA", (width, rows * 96), (0, 0, 0, 0))
    layout = [
        ("idle", 0, 2, 0),
        ("walk", 1, frames_walk, 1),
        ("reach", 2, 2, 0),
        ("use", 3, 2, 0),
        ("react", 4, 2, 0),
        ("sit", 5, 1, 0),
    ]
    for _name, row, frames, wiggle in layout:
        for frame in range(frames):
            cell = Image.new("RGBA", (72, 96), (0, 0, 0, 0))
            _draw_actor(cell, shift=wiggle if frame % 2 else 0)
            sheet.paste(cell, (frame * 72, row * 96))
    return sheet


def _character_json() -> dict:
    return {
        "schema_version": 1,
        "char_id": "p_demo",
        "name": "林岚",
        "tags": ["女"],
        "persona": {},
        "cell": [72, 96],
        "foot": [36, 95],
        "height_px": 90,
        "shadow_w": 20,
        "actions": {
            "idle": {"row": 0, "frames": 2, "fps": 2, "loop": True},
            "walk": {"row": 1, "frames": 6, "fps": 8, "loop": True, "stride_px": 4},
            "reach": {"row": 2, "frames": 2, "fps": 6, "loop": False, "hand": [[38, 34], [40, 32]]},
            "use": {"row": 3, "frames": 2, "fps": 6, "loop": False, "hand": [[40, 32], [40, 30]]},
            "react": {"row": 4, "frames": 2, "fps": 6, "loop": False},
            "sit": {"row": 5, "frames": 1, "fps": 1, "loop": False},
        },
    }


def _make_scene(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    palette = load_palette("night")
    _opaque_bg(folder / "bg.png", palette.colors[0])
    _write_json(folder / "scene.json", _scene_json())
    _write_json(folder / "source.json", SOURCE)


def _make_character(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    _character_sheet().save(folder / "sheet.png")
    _write_json(folder / "character.json", _character_json())
    _write_json(folder / "source.json", SOURCE)


def _make_prop(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    cell = Image.new("RGBA", (20, 16), (0, 0, 0, 0))
    draw = ImageDraw.Draw(cell)
    draw.rectangle((2, 2, 17, 14), fill=OUTLINE)
    draw.rectangle((3, 3, 16, 13), fill=FILL)
    cell.save(folder / "sheet.png")
    _write_json(folder / "prop.json", {
        "schema_version": 1, "prop_id": "cardboard_box", "title": "纸箱", "tags": ["办公"],
        "cell": [20, 16], "foot": [10, 15], "holdable": True, "shadow_w": 16,
        "states": {"default": {"row": 0, "frames": 1, "fps": 1, "loop": False}},
    })
    _write_json(folder / "source.json", SOURCE)


def test_qc_image_binary_alpha_and_palette(tmp_path):
    palette = load_palette("night")
    good = tmp_path / "good.png"
    Image.new("RGBA", (8, 8), (*palette.colors[3], 255)).save(good)
    report = qc_image(good, "night")
    assert report["ok"]
    assert report["metrics"]["semi_transparent"] == 0
    assert report["metrics"]["off_palette"] == 0

    fuzzy = tmp_path / "fuzzy.png"
    Image.new("RGBA", (8, 8), (12, 34, 56, 120)).save(fuzzy)
    bad = qc_image(fuzzy, palette)
    assert not bad["ok"]
    assert bad["metrics"]["semi_transparent"] == 64


def test_qc_scene_accepts_valid_pack(tmp_path):
    folder = tmp_path / "konbini_night"
    _make_scene(folder)
    report = qc_scene(folder)
    assert report["ok"], report["issues"]
    assert report["metrics"]["size"] == [320, 320]


def test_qc_scene_rejects_missing_source_and_bad_size(tmp_path):
    folder = tmp_path / "broken"
    _make_scene(folder)
    (folder / "source.json").unlink()
    Image.new("RGB", (16, 16), (0, 0, 0)).save(folder / "bg.png")
    report = qc_scene(folder)
    assert not report["ok"]
    text = " ".join(report["issues"])
    assert "source.json" in text
    assert "bg.png" in text


def test_qc_character_measures_height_and_zero_foot_drift(tmp_path):
    folder = tmp_path / "hero"
    _make_character(folder)
    report = qc_character(folder)
    assert report["ok"], report["issues"]
    assert report["metrics"]["foot_drift_px"] == 0
    assert 88 <= report["metrics"]["measured_height_px"] <= 92


def test_qc_character_flags_foot_drift(tmp_path):
    folder = tmp_path / "drift"
    _make_character(folder)
    sheet = Image.open(folder / "sheet.png").convert("RGBA")
    pixels = np.array(sheet)
    pixels[95, 0:72, 3] = 0
    Image.fromarray(pixels).save(folder / "sheet.png")
    report = qc_character(folder)
    assert not report["ok"]
    assert report["metrics"]["foot_drift_px"] >= 1


def test_qc_prop_grid(tmp_path):
    folder = tmp_path / "box"
    _make_prop(folder)
    report = qc_prop(folder)
    assert report["ok"], report["issues"]
    assert report["metrics"]["cell"] == [20, 16]


def _write_avi(path: Path, frames: list[np.ndarray], fps: int = 24) -> None:
    import cv2
    height, width = frames[0].shape[:2]
    writer = None
    for codec in ("FFV1", "png ", "RGBA", "DIB ", "MJPG", "XVID", "mp4v"):
        fourcc = 0 if codec == "DIB " else cv2.VideoWriter_fourcc(*codec)
        writer = cv2.VideoWriter(str(path), fourcc, fps, (width, height))
        if writer.isOpened():
            break
        writer.release()
        writer = None
    if writer is None:
        pytest.skip("no VideoWriter codec available")
    for frame in frames:
        writer.write(frame)
    writer.release()


def test_qc_video_ignores_subtitle_band(tmp_path):
    scale = 4
    width, height = 32, 32
    top = np.zeros((height, width, 3), dtype=np.uint8)
    for by in range(0, height, scale):
        for bx in range(0, width, scale):
            top[by:by + scale, bx:bx + scale] = (40 + bx * 3, 80, 120)
    noisy = top.copy()
    cutoff = int(height * 0.72)
    rng = np.random.default_rng(1)
    noisy[cutoff:] = rng.integers(0, 256, (height - cutoff, width, 3), dtype=np.uint8)
    frame_b = noisy.copy()
    frame_b[4:8, 4:8] = (200, 10, 10)
    video = tmp_path / "burn.avi"
    _write_avi(video, [noisy, frame_b, noisy])
    report = qc_video(video, scale)
    assert report["ok"], report["issues"]
    assert report["metrics"]["grid_purity"] >= 0.90
    assert report["metrics"]["frames"] >= 2

    broken = rng.integers(0, 256, (height, width, 3), dtype=np.uint8)
    fail = tmp_path / "fail.avi"
    _write_avi(fail, [broken, broken])
    bad = qc_video(fail, scale)
    assert not bad["ok"]


def test_qc_cli_image(tmp_path):
    palette = load_palette("night")
    image = tmp_path / "still.png"
    Image.new("RGB", (4, 4), palette.colors[0]).save(image)
    completed = subprocess.run(
        [sys.executable, str(PIPELINE / "qc_pixels.py"), "image", str(image), "--palette", "night"],
        check=False, capture_output=True, text=True, encoding="utf-8",
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    assert payload["ok"] is True


def _paint_proportioned(cell: np.ndarray, *, head_h: int = 12, body_h: int = 76, foot_y: int = 92) -> tuple[int, int]:
    """Blocky adult with a real neck, or a chibi when head_h is large. Returns a torso anchor."""
    top = foot_y - body_h + 1
    cx = 32

    def rect(y0: int, y1: int, half: int) -> None:
        for y in range(y0, y1 + 1):
            for x in range(cx - half, cx + half + 1):
                edge = y in (y0, y1) or x in (cx - half, cx + half)
                cell[y, x] = OUTLINE if edge else FILL

    rect(top, top + head_h - 1, 6)
    neck0 = top + head_h
    rect(neck0, neck0 + 2, 2)
    rect(neck0 + 3, foot_y, 8)
    return cx + 4, min(foot_y - 8, neck0 + 12)


def _write_cinematic_pack(folder: Path, *, head_h: int = 12, body_h: int = 76) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    actions = [
        ("idle", 2, True, None),
        ("walk", 4, True, 5),
        ("reach", 2, False, None),
        ("use", 2, False, None),
        ("react", 2, False, None),
        ("sit", 2, True, None),
    ]
    max_frames = max(item[1] for item in actions)
    sheet = np.zeros((len(actions) * 3 * 96, max_frames * 64, 4), dtype=np.uint8)
    anchor = (36, 60)
    doc_actions = {}
    for index, (name, frames, loop, stride) in enumerate(actions):
        directions = {}
        for view_index, view in enumerate(("front", "side", "back")):
            row = index * 3 + view_index
            for frame in range(frames):
                cell = np.zeros((96, 64, 4), dtype=np.uint8)
                anchor = _paint_proportioned(cell, head_h=head_h, body_h=body_h)
                sheet[row * 96:(row + 1) * 96, frame * 64:(frame + 1) * 64] = cell
            directions[view] = {
                "row": row,
                "hand": [list(anchor) for _ in range(frames)],
                "offhand": [[anchor[0] - 8, anchor[1]] for _ in range(frames)],
            }
        entry = {"frames": frames, "fps": 6, "loop": loop, "directions": directions, "grounded_frames": list(range(frames))}
        if stride is not None:
            entry["stride_px"] = stride
        doc_actions[name] = entry
    Image.fromarray(sheet, "RGBA").save(folder / "sheet.png")
    _write_json(folder / "character.json", {
        "schema_version": 1,
        "char_id": "cine_demo",
        "name": "测试",
        "persona": {"age": "adult", "gender": "m", "build": "lean"},
        "cell": [64, 96],
        "foot": [32, 92],
        "height_px": body_h,
        "body_height_px": body_h,
        "head_height_px": head_h,
        "head_body_ratio": round(body_h / head_h, 3),
        "era": "ming_1644",
        "world": "ming",
        "style_tier": "production_v2",
        "actions": doc_actions,
    })
    _write_json(folder / "palette.json", {
        "name": "cine_demo",
        "colors": ["#%02x%02x%02x" % OUTLINE[:3], "#%02x%02x%02x" % FILL[:3]],
        "roles": {"outline": "#%02x%02x%02x" % OUTLINE[:3], "shadow": "#00000066", "actor_tint": "#ffffff"},
    })
    _write_json(folder / "source.json", SOURCE)


def test_qc_character_accepts_cinematic_64x96(tmp_path):
    folder = tmp_path / "cine"
    _write_cinematic_pack(folder)
    report = qc_character(folder)
    assert report["ok"], report["issues"]
    assert report["metrics"]["cell"] == [64, 96]
    assert report["metrics"]["foot"] == [32, 92]
    assert report["metrics"]["foot_drift_px"] == 0
    assert 64 <= report["metrics"]["measured_height_px"] <= 84


def test_qc_cinematic_character_measures_adult_proportion(tmp_path):
    folder = tmp_path / "cine"
    _write_cinematic_pack(folder)
    report = qc_cinematic_character(folder)
    assert report["ok"], report["issues"]
    assert report["metrics"]["cell"] == [64, 96]
    assert report["metrics"]["foot"] == [32, 92]
    assert report["metrics"]["head_height_px"] == 12
    assert report["metrics"]["body_height_px"] == 76
    assert 6.0 <= report["metrics"]["head_body_ratio"] <= 6.8
    assert report["metrics"]["semi_transparent"] == 0
    assert report["metrics"]["foot_drift_px"] == 0
    assert report["metrics"]["flicker_score"] == 0.0
    assert report["metrics"]["era"] == "ming_1644"


def test_qc_cinematic_character_rejects_chibi_alpha_and_drift(tmp_path):
    chibi = tmp_path / "chibi"
    _write_cinematic_pack(chibi, head_h=22, body_h=70)
    short = qc_cinematic_character(chibi)
    assert not short["ok"]
    assert any("ratio" in issue for issue in short["issues"])

    fuzzy = tmp_path / "fuzzy"
    _write_cinematic_pack(fuzzy)
    sheet = np.array(Image.open(fuzzy / "sheet.png").convert("RGBA"))
    sheet[40, 32, 3] = 128
    Image.fromarray(sheet, "RGBA").save(fuzzy / "sheet.png")
    alpha = qc_cinematic_character(fuzzy)
    assert not alpha["ok"]
    assert alpha["metrics"]["semi_transparent"] > 0

    drifted = tmp_path / "drifted"
    _write_cinematic_pack(drifted)
    sheet = np.array(Image.open(drifted / "sheet.png").convert("RGBA"))
    # walk.front is action index 1, direction 0 → row 3. Lift the sole by 3px.
    sheet[3 * 96 + 90:3 * 96 + 93, 0:64, 3] = 0
    Image.fromarray(sheet, "RGBA").save(drifted / "sheet.png")
    report = qc_cinematic_character(drifted)
    assert not report["ok"]
    assert report["metrics"]["foot_drift_px"] > 1


def test_quarantine_failed_asset_keeps_library_and_manifest(tmp_path):
    library = tmp_path / "library" / "characters" / "hero"
    library.mkdir(parents=True)
    _write_json(library / "character.json", {"char_id": "hero"})
    (library / "sheet.png").write_bytes(b"png-bytes")
    root = tmp_path / "quarantine"
    first = quarantine_failed_asset(library, {"ok": False, "issues": ["foot drift"], "metrics": {"foot_drift_px": 4}}, root)
    assert first.is_dir()
    assert (library / "character.json").is_file()
    manifest = json.loads((first / "failure_manifest.json").read_text(encoding="utf-8"))
    assert manifest["issues"] == ["foot drift"]
    assert manifest["ok"] is False
    assert json.loads((first / "character.json").read_text(encoding="utf-8"))["char_id"] == "hero"

    _write_json(library / "character.json", {"char_id": "hero", "changed": True})
    second = quarantine_failed_asset(library, {"ok": False, "issues": ["later"], "metrics": {}}, root)
    assert second != first
    assert json.loads((first / "character.json").read_text(encoding="utf-8")) == {"char_id": "hero"}
    assert json.loads((library / "character.json").read_text(encoding="utf-8"))["changed"] is True
    assert (second / "failure_manifest.json").is_file()
