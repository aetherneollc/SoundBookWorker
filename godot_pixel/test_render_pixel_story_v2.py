"""Godot pixel stage v2 validation and a real Godot/ffmpeg render."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "asset_pipeline"))

import render_pixel_story as story
from qc_pixels import qc_video
from render_night_stop import find_ffmpeg, find_godot

LEGACY = Path(r"D:\wordk\动态漫\_fromart_quality\output\floor-seven-pilot-final\pixel_stage.json")
OUT = ROOT / "output" / "v2_test"
FONT = ROOT / "library" / "fonts" / "default.ttf"

TOTAL = 72


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _touch(path: Path, payload: bytes = b"\x89PNG\r\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


def _library(root: Path, *, images: bool = False) -> None:
    scene = root / "library" / "scenes" / "night_corner"
    _write_json(scene / "scene.json", {
        "scene_id": "night_corner",
        "lanes": {"far": 204, "mid": 222, "near": 240},
        "layers": [{"file": "bg.png", "z": "back"}, {"file": "fg.png", "z": "front"}],
        "occluders": [{"file": "occ_pole.png", "pos": [124, 132], "base_y": 222}],
        "states": {"door": {"default": "closed", "values": {
            "closed": None,
            "open": {"file": "state_door_open.png", "pos": [152, 150]},
        }}},
        "ambient": [
            {"type": "effect", "kind": "flicker", "rect": [96, 126, 120, 12], "period": [40, 160]},
            {"type": "prop", "prop_id": "cat", "x": 46, "lane": "far", "state": "default"},
        ],
        "light": {"shadow": "#00000066", "actor_tint": "#ffffff"},
    })
    _write_json(root / "library" / "characters" / "walker" / "character.json", _character("walker"))
    _write_json(root / "library" / "characters" / "stander" / "character.json", _character("stander"))
    _write_json(root / "library" / "props" / "cardboard_box" / "prop.json", _prop("cardboard_box", [16, 14], [8, 13], 12))
    _write_json(root / "library" / "props" / "cat" / "prop.json", _prop("cat", [16, 12], [8, 11], 10, frames=2, loop=True))
    fonts = root / "library" / "fonts"
    fonts.mkdir(parents=True, exist_ok=True)
    if images:
        _paint_library(root)
        shutil.copyfile(FONT, fonts / "default.ttf")
    else:
        for relative in (
            "scenes/night_corner/bg.png",
            "scenes/night_corner/fg.png",
            "scenes/night_corner/occ_pole.png",
            "scenes/night_corner/state_door_open.png",
            "characters/walker/sheet.png",
            "characters/stander/sheet.png",
            "props/cardboard_box/sheet.png",
            "props/cat/sheet.png",
        ):
            _touch(root / "library" / relative)
        _touch(fonts / "default.ttf", b"ttf")


def _character(char_id: str) -> dict:
    return {
        "schema_version": 1, "char_id": char_id, "cell": [48, 64], "foot": [24, 60], "shadow_w": 18,
        "actions": {
            "idle": {"row": 0, "frames": 2, "fps": 2, "loop": True},
            "walk": {"row": 1, "frames": 6, "fps": 8, "loop": True, "stride_px": 4},
        },
    }


def _prop(prop_id: str, cell: list, foot: list, shadow: int, frames: int = 1, loop: bool = False) -> dict:
    return {
        "schema_version": 1, "prop_id": prop_id, "cell": cell, "foot": foot, "shadow_w": shadow,
        "states": {"default": {"row": 0, "frames": frames, "fps": 2 if loop else 1, "loop": loop}},
    }


def _stage(total: int = 48, tracks=None, events=None) -> dict:
    if tracks is None:
        tracks = [{
            "start_frame": 0, "end_frame": total, "action": "walk", "facing": 1,
            "from": [80, 204], "to": [144, 240],
        }]
    return {
        "renderer": "godot_pixel", "schema_version": 2, "fps": 24, "total_frames": total,
        "library": "library",
        "cast": {"lin": {"char_id": "walker"}, "chen": {"char_id": "stander"}},
        "props": {"box": {"prop_id": "cardboard_box"}},
        "shots": [{
            "id": "S001", "start_frame": 0, "end_frame": total, "scene_id": "night_corner",
            "scene_state": {"door": "closed"},
            "camera": {
                "landscape": {"zoom": 1, "x": 0, "y": 80},
                "portrait": {"zoom": 2, "x": 70, "y": 96, "follow": "lin"},
            },
            "actors": [
                {"id": "lin", "tracks": tracks},
                {"id": "chen", "tracks": [{
                    "start_frame": 0, "end_frame": total, "action": "idle", "facing": -1,
                    "from": [210, 222], "to": [210, 222],
                }]},
            ],
            "props": [{"id": "box", "holder": "lin", "state": "default"}],
            "events": [] if events is None else events,
        }],
        "captions": [],
        "audio_tracks": [],
    }


def _clone(stage: dict) -> dict:
    return json.loads(json.dumps(stage))


def test_validate_stage_v2_accepts_diagonal_three_lane_walk(tmp_path):
    _library(tmp_path)
    stage = _stage(events=[
        {"frame": 4, "op": "effect", "kind": "snow", "frames": 20},
        {"frame": 8, "op": "prop_give", "prop": "box", "to": "chen"},
        {"frame": 12, "op": "scene_state", "target": "door", "state": "open"},
        {"frame": 16, "op": "card", "kind": "phone", "title": "人事部", "text": "请于今日办理离职", "frames": 12},
        {"frame": 20, "op": "prop_place", "prop": "box", "at": [228, 240]},
    ])
    story.validate_stage_v2(stage, tmp_path)


def test_validate_stage_v2_rejects_stride_error(tmp_path):
    _library(tmp_path)
    stage = _stage()
    stage["shots"][0]["actors"][0]["tracks"][0]["to"] = [400, 204]
    with pytest.raises(ValueError, match="25%"):
        story.validate_stage_v2(stage, tmp_path)


def test_validate_stage_v2_allows_two_pixel_walk(tmp_path):
    _library(tmp_path)
    stage = _stage(tracks=[{
        "start_frame": 0, "end_frame": 48, "action": "walk", "facing": 1,
        "from": [80, 204], "to": [82, 204],
    }])
    story.validate_stage_v2(stage, tmp_path)


def test_validate_stage_v2_rejects_three_pixel_walk(tmp_path):
    _library(tmp_path)
    stage = _stage(tracks=[{
        "start_frame": 0, "end_frame": 48, "action": "walk", "facing": 1,
        "from": [80, 204], "to": [83, 204],
    }])
    with pytest.raises(ValueError, match="25%"):
        story.validate_stage_v2(stage, tmp_path)


def test_validate_stage_v2_rejects_broken_shot(tmp_path):
    _library(tmp_path)
    gap = _clone(_stage())
    gap["shots"][0]["actors"][0]["tracks"] = [
        {"start_frame": 0, "end_frame": 20, "action": "idle", "facing": 1, "from": [80, 204], "to": [80, 204]},
        {"start_frame": 30, "end_frame": 48, "action": "idle", "facing": 1, "from": [80, 204], "to": [80, 204]},
    ]
    with pytest.raises(ValueError, match="gaps"):
        story.validate_stage_v2(gap, tmp_path)

    zoom = _clone(_stage())
    zoom["shots"][0]["camera"]["landscape"]["zoom"] = 3
    with pytest.raises(ValueError, match="zoom"):
        story.validate_stage_v2(zoom, tmp_path)

    effect = _clone(_stage(events=[{"frame": 1, "op": "effect", "kind": "fog", "frames": 8}]))
    with pytest.raises(ValueError, match="effect"):
        story.validate_stage_v2(effect, tmp_path)

    card = _clone(_stage(events=[{"frame": 1, "op": "card", "kind": "email", "title": "x", "text": "y", "frames": 4}]))
    with pytest.raises(ValueError, match="card"):
        story.validate_stage_v2(card, tmp_path)


def test_v1_floor_seven_validate_stage_does_not_regress():
    if not LEGACY.is_file():
        pytest.skip("floor seven pixel stage is not on this machine")
    stage = json.loads(LEGACY.read_text(encoding="utf-8-sig"))
    story.validate_stage(stage, LEGACY.parent)
    with pytest.raises(ValueError):
        story.validate_stage_v2(stage, LEGACY.parent)


def _fill(image: Image.Image, box, color) -> None:
    pixels = image.load()
    x0, y0, x1, y1 = box
    for y in range(max(0, y0), min(image.height, y1)):
        for x in range(max(0, x0), min(image.width, x1)):
            pixels[x, y] = color


def _person(shirt, hair, pants, phase: int, walking: bool) -> Image.Image:
    image = Image.new("RGBA", (48, 64), (0, 0, 0, 0))
    skin = (240, 196, 168, 255)
    shoe = (32, 30, 40, 255)
    _fill(image, (16, 8, 32, 22), hair)
    _fill(image, (18, 14, 30, 26), skin)
    _fill(image, (15, 24, 33, 46), shirt)
    _fill(image, (30, 28, 38, 40), shirt)
    _fill(image, (36, 36, 40, 42), skin)
    _fill(image, (26, 18, 28, 20), (26, 28, 44, 255))
    legs = [(16, 46, 23, 61), (25, 46, 32, 61)]
    if walking and phase in (0, 1):
        legs = [(14, 48, 21, 61), (26, 46, 33, 61)]
    elif walking and phase in (3, 4):
        legs = [(16, 46, 23, 61), (27, 48, 34, 61)]
    elif not walking and phase == 1:
        _fill(image, (18, 8, 30, 12), hair)
    for leg in legs:
        _fill(image, leg, pants)
        _fill(image, (leg[0], 60, leg[2], 61), shoe)
    return image


def _sheet(shirt, hair, pants) -> Image.Image:
    sheet = Image.new("RGBA", (48 * 6, 64 * 2), (0, 0, 0, 0))
    for index in range(2):
        sheet.paste(_person(shirt, hair, pants, index, False), (index * 48, 0))
    for index in range(6):
        sheet.paste(_person(shirt, hair, pants, index, True), (index * 48, 64))
    return sheet


def _paint_library(root: Path) -> None:
    scene = root / "library" / "scenes" / "night_corner"
    bg = Image.new("RGB", (320, 320), (18, 22, 42))
    _fill(bg, (0, 132, 320, 200), (42, 52, 84))
    _fill(bg, (0, 200, 320, 216), (62, 70, 92))
    _fill(bg, (0, 216, 320, 236), (90, 100, 120))
    _fill(bg, (0, 236, 320, 320), (42, 49, 68))
    _fill(bg, (36, 148, 76, 176), (255, 220, 122))
    _fill(bg, (96, 126, 216, 138), (90, 150, 140))
    _fill(bg, (210, 112, 274, 124), (40, 180, 190))
    _fill(bg, (152, 150, 188, 202), (36, 28, 40))
    bg.save(scene / "bg.png")
    fg = Image.new("RGBA", (320, 320), (0, 0, 0, 0))
    _fill(fg, (96, 146, 220, 156), (143, 61, 74, 255))
    _fill(fg, (96, 146, 220, 148), (26, 28, 44, 255))
    fg.save(scene / "fg.png")
    pole = Image.new("RGBA", (8, 90), (0, 0, 0, 0))
    _fill(pole, (1, 0, 7, 90), (138, 144, 156, 255))
    _fill(pole, (0, 0, 1, 90), (26, 28, 44, 255))
    _fill(pole, (7, 0, 8, 90), (26, 28, 44, 255))
    pole.save(scene / "occ_pole.png")
    door = Image.new("RGBA", (36, 52), (0, 0, 0, 0))
    _fill(door, (2, 2, 34, 50), (107, 74, 50, 255))
    _fill(door, (6, 8, 16, 28), (255, 214, 140, 255))
    door.save(scene / "state_door_open.png")
    _sheet((138, 147, 168, 255), (24, 26, 36, 255), (36, 48, 86, 255)).save(root / "library" / "characters" / "walker" / "sheet.png")
    _sheet((36, 48, 86, 255), (48, 36, 28, 255), (24, 28, 40, 255)).save(root / "library" / "characters" / "stander" / "sheet.png")
    box = Image.new("RGBA", (16, 14), (0, 0, 0, 0))
    _fill(box, (1, 1, 15, 13), (168, 120, 72, 255))
    _fill(box, (1, 6, 15, 8), (216, 192, 112, 255))
    box.save(root / "library" / "props" / "cardboard_box" / "sheet.png")
    cat = Image.new("RGBA", (32, 12), (0, 0, 0, 0))
    _fill(cat, (2, 4, 14, 12), (208, 136, 72, 255))
    _fill(cat, (18, 4, 30, 12), (208, 136, 72, 255))
    _fill(cat, (20, 2, 24, 6), (208, 136, 72, 255))
    cat.save(root / "library" / "props" / "cat" / "sheet.png")


def _story_dir() -> Path:
    folder = OUT / "story"
    if folder.exists():
        shutil.rmtree(folder)
    _library(folder, images=True)
    stage = _stage(total=TOTAL, tracks=[
        {"start_frame": 0, "end_frame": 48, "action": "walk", "facing": 1, "from": [80, 204], "to": [144, 240]},
        {"start_frame": 48, "end_frame": TOTAL, "action": "idle", "facing": 1, "from": [144, 240], "to": [144, 240]},
    ], events=[
        {"frame": 0, "op": "effect", "kind": "snow", "frames": TOTAL},
        {"frame": 0, "op": "effect", "kind": "neon_blink", "rect": [210, 112, 64, 12], "frames": TOTAL},
        {"frame": 0, "op": "effect", "kind": "window_glow", "rect": [36, 148, 40, 28], "frames": TOTAL},
        {"frame": 0, "op": "effect", "kind": "steam", "rect": [156, 168, 28, 20], "frames": TOTAL},
        {"frame": 12, "op": "effect", "kind": "petals", "rect": [180, 90, 80, 60], "frames": 36},
        {"frame": 24, "op": "effect", "kind": "rain", "rect": [0, 80, 80, 70], "frames": 36},
        {"frame": 30, "op": "prop_give", "prop": "box", "to": "chen"},
        {"frame": 40, "op": "scene_state", "target": "door", "state": "open"},
        {"frame": 48, "op": "card", "kind": "phone", "title": "人事部", "text": "请于今日办理离职", "frames": 24},
        {"frame": 50, "op": "prop_place", "prop": "box", "at": [228, 240]},
    ])
    stage["captions"] = [{"start_frame": 0, "end_frame": 60, "text": "那天晚上很冷。"}]
    story.validate_stage_v2(stage, folder)
    _write_json(folder / "stage.json", stage)
    return folder


def _assert_video(path: Path, width: int, height: int, scale: int) -> None:
    report = qc_video(path, scale)
    assert report["ok"], report
    assert report["metrics"]["size"] == [width, height]
    assert report["metrics"]["frames"] == TOTAL
    assert report["metrics"]["motion_ratio"] > 0


def test_render_v2_landscape_and_portrait():
    folder = _story_dir()
    stage_file = folder / "stage.json"
    godot, ffmpeg = find_godot(), find_ffmpeg()
    landscape = OUT / "landscape.mp4"
    portrait = OUT / "portrait.mp4"
    story.render(stage_file, landscape, "landscape", godot, ffmpeg, OUT / "landscape.qc.json")
    story.render(stage_file, portrait, "portrait", godot, ffmpeg, OUT / "portrait.qc.json")
    land = json.loads((OUT / "landscape.qc.json").read_text(encoding="utf-8"))
    port = json.loads((OUT / "portrait.qc.json").read_text(encoding="utf-8"))
    assert (land["width"], land["height"], land["frames"]) == (1280, 720, TOTAL)
    assert (port["width"], port["height"], port["frames"]) == (1080, 1920, TOTAL)
    assert "那天晚上很冷" in landscape.with_suffix(".zh.srt").read_text(encoding="utf-8")
    _assert_video(landscape, 1280, 720, 4)
    _assert_video(portrait, 1080, 1920, 6)
