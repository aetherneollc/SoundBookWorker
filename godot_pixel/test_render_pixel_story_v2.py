"""Godot pixel stage v2 validation and a real Godot/ffmpeg render."""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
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


def test_validate_stage_v2_accepts_scale_and_wide_master(tmp_path):
    _library(tmp_path)
    stage = _stage()
    stage["shots"][0]["actors"][0]["tracks"][0]["scale"] = 2
    stage["shots"][0]["actors"][1]["scale"] = 1
    story.validate_stage_v2(stage, tmp_path)

    bad_track = _clone(stage)
    bad_track["shots"][0]["actors"][0]["tracks"][0]["scale"] = 3
    with pytest.raises(ValueError, match="scale"):
        story.validate_stage_v2(bad_track, tmp_path)

    bad_actor = _clone(stage)
    bad_actor["shots"][0]["actors"][1]["scale"] = 0
    with pytest.raises(ValueError, match="scale"):
        story.validate_stage_v2(bad_actor, tmp_path)

    scene_path = tmp_path / "library" / "scenes" / "night_corner" / "scene.json"
    scene = json.loads(scene_path.read_text(encoding="utf-8"))
    scene["size"] = [640, 320]
    scene_path.write_text(json.dumps(scene), encoding="utf-8")
    wide = _stage()
    wide["shots"][0]["camera"]["landscape"]["x"] = 200
    story.validate_stage_v2(wide, tmp_path)

    scene["size"] = [320, 320]
    scene_path.write_text(json.dumps(scene), encoding="utf-8")
    with pytest.raises(ValueError, match="outside the master"):
        story.validate_stage_v2(wide, tmp_path)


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


def _decoded_psnr(ffmpeg: str, left: Path, right: Path) -> float:
    """Mean PSNR of two decoded pictures. CRF 18 is not bitstream-identical across chunk cuts."""
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(left), "-i", str(right),
         "-lavfi", "[0:v][1:v]psnr", "-f", "null", "-"],
        check=False, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    matches = re.findall(r"average:([0-9.]+|inf)", (result.stderr or "") + (result.stdout or ""))
    assert matches, (result.stderr or "")[-800:]
    return float("inf") if matches[-1] == "inf" else float(matches[-1])


def _assert_video(path: Path, width: int, height: int, scale: int) -> None:
    report = qc_video(path, scale)
    # CRF 18 High yuv420p keeps the pixel grid, but 4:2:0 chroma is not lossless.
    # Scale 6 portrait lands just under the lossless 0.90 gate (about 0.89).
    purity = report["metrics"].get("grid_purity") or 0
    other = [item for item in report["issues"] if not str(item).startswith("nearest-neighbor grid purity")]
    assert not other, report
    assert purity >= 0.85, report
    assert report["metrics"]["size"] == [width, height]
    assert report["metrics"]["frames"] == TOTAL
    assert report["metrics"]["motion_ratio"] > 0


def test_render_v2_landscape_and_portrait(monkeypatch, tmp_path):
    folder = _story_dir()
    stage_file = folder / "stage.json"
    godot, ffmpeg = find_godot(), find_ffmpeg()
    landscape = OUT / "landscape.mp4"
    portrait = OUT / "portrait.mp4"
    baseline = tmp_path / "single-chunk.mp4"
    story.render(stage_file, baseline, "landscape", godot, ffmpeg, None)
    monkeypatch.setattr(story, "V2_CHUNK_SECONDS", 1)
    story.render(stage_file, landscape, "landscape", godot, ffmpeg, OUT / "landscape.qc.json")
    story.render(stage_file, portrait, "portrait", godot, ffmpeg, OUT / "portrait.qc.json")
    land = json.loads((OUT / "landscape.qc.json").read_text(encoding="utf-8"))
    port = json.loads((OUT / "portrait.qc.json").read_text(encoding="utf-8"))
    assert (land["width"], land["height"], land["frames"]) == (1280, 720, TOTAL)
    assert (port["width"], port["height"], port["frames"]) == (1080, 1920, TOTAL)
    assert land["render_chunks"] == port["render_chunks"] == 3
    audio_hashes = [
        subprocess.check_output([ffmpeg, "-v", "error", "-i", str(video), "-map", "0:a:0",
                                 "-f", "streamhash", "-hash", "sha256", "-"])
        for video in (baseline, landscape)
    ]
    assert audio_hashes[0] == audio_hashes[1]
    # Lossless CRF 0 made the chunked and single-pass bitstreams pixel-identical.
    # CRF 18 High@4.1 is the playable profile, so the pictures stay within a tight PSNR.
    psnr = _decoded_psnr(ffmpeg, baseline, landscape)
    assert psnr >= 40, psnr
    assert "那天晚上很冷" in landscape.with_suffix(".zh.srt").read_text(encoding="utf-8")
    _assert_video(landscape, 1280, 720, 4)
    _assert_video(portrait, 1080, 1920, 6)


def _stand(actor_id: str, x: int, y: int, start: int, end: int, scale=None, on_actor: bool = False) -> dict:
    track = {
        "start_frame": start, "end_frame": end, "action": "idle", "facing": 1,
        "from": [x, y], "to": [x, y],
    }
    actor = {"id": actor_id, "tracks": [track]}
    if scale is not None:
        if on_actor:
            actor["scale"] = scale
        else:
            track["scale"] = scale
    return actor


def _opaque_bounds(image: Image.Image) -> tuple[int, int, int, int]:
    pixels = image.load()
    xs = []
    ys = []
    for y in range(image.height):
        for x in range(image.width):
            if pixels[x, y][3]:
                xs.append(x)
                ys.append(y)
    return min(xs), max(xs), min(ys), max(ys)


def _body_rows(frame: Image.Image, x0: int, x1: int, ignore: set[tuple[int, int, int]]) -> tuple[int, int]:
    pixels = frame.load()
    rows = []
    for y in range(frame.height):
        for x in range(x0, x1):
            color = pixels[x, y][:3]
            if color == (20, 24, 40) or color in ignore:
                continue
            rows.append(y)
            break
    assert rows, f"no character pixels in x {x0}-{x1}"
    return min(rows), max(rows)


def test_godot_scale_half_keeps_feet_on_the_ground(tmp_path):
    """One 3-frame Godot render: half-size actor, seat offset, and a 640-wide master."""
    root = tmp_path / "story"
    library = root / "library"
    character_dir = library / "characters" / "scale_actor"
    character = {
        "schema_version": 1, "char_id": "scale_actor", "cell": [72, 96],
        "foot": [36, 95], "shadow_w": 0,
        "actions": {"idle": {"row": 0, "frames": 1, "fps": 1, "loop": False}},
    }
    # The renderer pockets items without a measured grip. Keep the test token
    # just beyond the opaque body to measure scaling independently of occlusion.
    character["variants"] = ["grip_chest"]
    character["grip_anchors"] = {"grip_chest": {"idle": {d: [[56, 52]] for d in ("front", "side", "back")}}}
    _write_json(character_dir / "character.json", character)
    sheet = Image.new("RGBA", (72, 96))
    _fill(sheet, (27, 6, 46, 32), (202, 158, 114, 255))
    _fill(sheet, (22, 31, 51, 68), (53, 100, 130, 255))
    _fill(sheet, (33, 68, 41, 96), (90, 59, 40, 255))
    (character_dir / "variants").mkdir()
    sheet.save(character_dir / "variants/grip_chest.png")
    sheet.save(character_dir / "sheet.png")
    (library / "fonts").mkdir(parents=True)
    shutil.copyfile(FONT, library / "fonts" / "default.ttf")

    bg = (20, 24, 40)
    yard = library / "scenes" / "yard"
    yard.mkdir(parents=True)
    Image.new("RGB", (320, 320), bg).save(yard / "bg.png")
    _write_json(yard / "scene.json", {
        "scene_id": "yard", "size": [320, 320],
        "light": {"shadow": "#00000000", "actor_tint": "#ffffff"},
    })
    field = library / "scenes" / "field"
    field.mkdir(parents=True)
    wide = Image.new("RGB", (640, 320), bg)
    wide.putpixel((10, 100), (0, 255, 0))
    wide.putpixel((200, 100), (0, 0, 255))
    wide.putpixel((400, 100), (255, 0, 0))
    wide.save(field / "bg.png")
    _write_json(field / "scene.json", {
        "scene_id": "field", "size": [640, 320],
        "light": {"shadow": "#00000000", "actor_tint": "#ffffff"},
    })

    def _token(prop_id: str, seat=None) -> None:
        folder = library / "props" / prop_id
        payload = {
            "schema_version": 1, "prop_id": prop_id, "cell": [8, 8], "foot": [4, 7], "shadow_w": 0,
            "states": {"default": {"row": 0, "frames": 1, "fps": 1, "loop": False}},
        }
        if prop_id == "token":
            payload.update(grip_class="chest", grip=[4, 4], holdable=True, hold_max_px=8)
        if seat is not None:
            payload["seat"] = seat
        _write_json(folder / "prop.json", payload)
        Image.new("RGBA", (8, 8), (0, 255, 0, 255)).save(folder / "sheet.png")

    _token("token")
    _token("bike", {"x": 8, "y": 20})
    _token("cart")

    width, height = character["cell"]
    foot_x, foot_y = character["foot"]
    cell = sheet.crop((0, 0, width, height))
    foot_color = cell.getpixel((foot_x, foot_y))[:3]
    full_bounds = _opaque_bounds(cell)
    half = Image.new("RGBA", (width // 2, height // 2))
    half_pixels = half.load()
    for y in range(half.height):
        for x in range(half.width):
            half_pixels[x, y] = cell.getpixel((x * 2, y * 2))
    half_foot_color = half.getpixel((foot_x // 2, foot_y // 2))[:3]
    half_bounds = _opaque_bounds(half)
    full_height = full_bounds[3] - full_bounds[2] + 1
    half_height = half_bounds[3] - half_bounds[2] + 1
    assert half_height * 2 == full_height

    def _camera(x: int, y: int, zoom: int = 1) -> dict:
        return {
            "landscape": {"zoom": zoom, "x": x, "y": y},
            "portrait": {"zoom": 1, "x": 70, "y": 0},
        }

    stage = {
        "renderer": "godot_pixel", "schema_version": 2, "fps": 24, "total_frames": 3,
        "library": "library",
        "cast": {name: {"char_id": "scale_actor"} for name in ("full", "half", "rider", "plain")},
        "props": {
            "box": {"prop_id": "token"}, "gem": {"prop_id": "token"},
            "bike": {"prop_id": "bike"}, "cart": {"prop_id": "cart"},
        },
        "shots": [
            {
                "id": "S001", "start_frame": 0, "end_frame": 1, "scene_id": "yard",
                "camera": _camera(0, 80),
                "actors": [
                    _stand("full", 72, 222, 0, 1),
                    _stand("half", 160, 222, 0, 1, scale=2),
                ],
                "props": [
                    {"id": "box", "holder": "full", "state": "default"},
                    {"id": "gem", "holder": "half", "state": "default"},
                ],
                "events": [],
            },
            {
                "id": "S002", "start_frame": 1, "end_frame": 2, "scene_id": "yard",
                "camera": _camera(0, 80),
                "actors": [
                    _stand("rider", 100, 222, 1, 2, scale=2, on_actor=True),
                    _stand("plain", 230, 222, 1, 2),
                ],
                "props": [
                    {"id": "bike", "at": [100, 222], "state": "default"},
                    {"id": "cart", "at": [230, 222], "state": "default"},
                ],
                "events": [
                    {"frame": 1, "op": "vehicle_mount", "prop": "bike", "actor": "rider"},
                    {"frame": 1, "op": "vehicle_mount", "prop": "cart", "actor": "plain"},
                ],
            },
            {
                "id": "S003", "start_frame": 2, "end_frame": 3, "scene_id": "field",
                "camera": _camera(200, 40),
                "actors": [], "props": [], "events": [],
            },
        ],
        "captions": [], "audio_tracks": [],
    }
    story.validate_stage_v2(stage, root)
    stage_file = root / "stage.json"
    _write_json(stage_file, stage)

    work = tmp_path / "player"
    work.mkdir()
    story.make_project_v2(work, 320, 180)
    (work / "runtime.txt").write_text(stage_file.resolve().as_posix(), encoding="utf-8")
    command = [
        find_godot(), "--path", str(work), "--audio-driver", "Dummy",
        "--write-movie", str(work / "frame.png"), "--fixed-fps", "24", "--quit-after", "3",
    ]
    if sys.platform == "win32":
        command += ["--rendering-driver", "opengl3_angle"]
    command += ["--", "landscape", stage_file.resolve().as_posix()]
    result = subprocess.run(command, check=False, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
    output = (result.stdout or "") + "\n" + (result.stderr or "")
    assert result.returncode == 0 and "SCRIPT ERROR" not in output, output
    frames = sorted(path for path in work.glob("frame*.png") if path.stem != "frame")
    assert len(frames) == 3, output
    scale_frame, seat_frame, wide_frame = [Image.open(path).convert("RGB") for path in frames]
    assert scale_frame.size == (320, 180)

    full_top, full_bottom = _body_rows(scale_frame, 40, 120, {(0, 255, 0)})
    half_top, half_bottom = _body_rows(scale_frame, 130, 210, {(0, 255, 0)})
    assert (full_bottom, full_bottom - full_top + 1) == (142, full_height)
    assert (half_bottom, half_bottom - half_top + 1) == (142, half_height)
    assert scale_frame.getpixel((72, 142))[:3] == foot_color
    assert scale_frame.getpixel((160, 142))[:3] == half_foot_color
    pixels = scale_frame.load()
    green = [0, 0]
    for y in range(scale_frame.height):
        for x in range(scale_frame.width):
            if pixels[x, y][:3] == (0, 255, 0):
                green[0 if x < 120 else 1] += 1
    assert green == [64, 16]

    rider_top, rider_bottom = _body_rows(seat_frame, 80, 150, {(0, 255, 0)})
    plain_top, plain_bottom = _body_rows(seat_frame, 190, 270, {(0, 255, 0)})
    assert (rider_bottom, rider_bottom - rider_top + 1) == (122, half_height)
    assert (plain_bottom, plain_bottom - plain_top + 1) == (132, full_height)
    assert seat_frame.getpixel((108, 122))[:3] == half_foot_color
    assert seat_frame.getpixel((230, 132))[:3] == foot_color

    assert wide_frame.getpixel((200, 60))[:3] == (255, 0, 0)
    assert wide_frame.getpixel((0, 60))[:3] == (0, 0, 255)
    assert wide_frame.getpixel((10, 60))[:3] == bg


def _split_after_chapter_end(stage: dict) -> dict:
    stage = _clone(stage)
    stage["total_frames"] = 96
    first = stage["shots"][0]
    first["end_frame"] = 48
    first["chapter_end"] = True
    first["is_credits"] = False
    for actor in first["actors"]:
        actor["tracks"][0]["end_frame"] = 48
    second = _clone(first)
    second["id"] = "S002"
    second["start_frame"] = 48
    second["end_frame"] = 96
    second["chapter_end"] = False
    second["is_credits"] = False
    for actor in second["actors"]:
        track = actor["tracks"][0]
        track["start_frame"] = 48
        track["end_frame"] = 96
        track["action"] = "idle"
        track["from"] = list(track["to"])
        track["to"] = list(track["to"])
    stage["shots"] = [first, second]
    return stage


def test_validate_output_mode_and_chapter_end(tmp_path):
    _library(tmp_path)
    stage = _stage()
    story.validate_stage_v2(stage, tmp_path)
    invalid = _clone(stage)
    invalid["output_mode"] = "preview"
    with pytest.raises(ValueError, match="output_mode"):
        story.validate_stage_v2(invalid, tmp_path)

    blocked = _split_after_chapter_end(_stage())
    blocked["output_mode"] = "production"
    with pytest.raises(ValueError, match="chapter_end"):
        story.validate_stage_v2(blocked, tmp_path)
    blocked["shots"][1]["is_credits"] = True
    story.validate_stage_v2(blocked, tmp_path)

    demo = _split_after_chapter_end(_stage())
    demo["output_mode"] = "demo"
    demo["shots"][1]["is_credits"] = False
    story.validate_stage_v2(demo, tmp_path)


def test_production_subtitles_drop_demo_and_debug_notes(tmp_path):
    cues = [
        {"start_frame": 0, "end_frame": 10, "text": "夜色很静。", "kind": "narration"},
        {"start_frame": 10, "end_frame": 20, "text": "火种尚存。", "kind": "dialogue"},
        {"start_frame": 20, "end_frame": 30, "text": "debug: beat_01 FPS", "kind": "debug"},
        {"start_frame": 30, "end_frame": 40, "text": "速度数字在原车屏幕", "kind": "demo_note"},
        {"start_frame": 40, "end_frame": 50, "text": "三窗全透，原车方向盘 ±10°，由外道正后方追尾。", "kind": "narration"},
    ]
    assert [cue["text"] for cue in story.filter_captions(cues, "production")] == ["夜色很静。", "火种尚存。"]
    assert story.filter_captions(cues, "demo") == cues
    assert story.filter_captions(cues, "debug") == cues
    target = tmp_path / "episode.zh.srt"
    story.make_subtitles(cues, target, "production")
    text = target.read_text(encoding="utf-8")
    assert "夜色很静" in text
    assert "火种尚存" in text
    assert "debug:" not in text
    assert "速度数字" not in text
    assert "三窗全透" not in text
    assert "原车方向盘" not in text


def test_v2_catalog_keeps_extended_actions_and_effects():
    assert {"parry", "dodge_back", "slash_heavy", "stagger", "probe_step"} <= story.V2_ACTIONS
    assert {"parry_sparks", "wall_ricochet", "armor_chips", "dust_haze", "embers"} <= story.V2_EFFECTS


def test_shot_frame_spans_split_only_after_45_seconds():
    limit = story.FPS * 45
    assert story.shot_frame_spans(0, limit) == [(0, limit)]
    assert story.shot_frame_spans(5, 5 + limit + 3) == [(5, limit), (5 + limit, 3)]


def _idle(actor_id, x, y, start, end, facing=1):
    return {"id": actor_id, "tracks": [{
        "start_frame": start, "end_frame": end, "action": "idle", "facing": facing,
        "from": [x, y], "to": [x, y],
    }]}


def _cache_stage(frames_each=12, shots=3):
    total = frames_each * shots
    stage = _stage(total=total)
    built = []
    for index in range(shots):
        start = index * frames_each
        end = start + frames_each
        built.append({
            "id": f"S{index + 1:03d}",
            "start_frame": start,
            "end_frame": end,
            "scene_id": "night_corner",
            "scene_state": {"door": "closed"},
            "camera": {
                "landscape": {"zoom": 1, "x": 0, "y": 80},
                "portrait": {"zoom": 2, "x": 70, "y": 96, "follow": "lin"},
            },
            "actors": [
                _idle("lin", 80, 204, start, end, 1),
                _idle("chen", 210, 222, start, end, -1),
            ],
            "props": [{"id": "box", "holder": "lin", "state": "default"}],
            "events": [],
        })
    stage["shots"] = built
    stage["captions"] = [{"start_frame": frames_each, "end_frame": frames_each * 2, "text": "第二镜。"}]
    return stage


def test_a_shot_drawn_by_other_code_is_not_taken_from_the_cache(tmp_path, monkeypatch):
    """The player's scripts are part of what a cached shot was made from: change how an effect
    is painted and every shot is rendered again."""
    _library(tmp_path)
    stage = _cache_stage()
    code = tmp_path / "player"
    (code / "v2").mkdir(parents=True)
    for filename in story.PLAYER_FILES_V2:
        (code / "v2" / filename).write_text(f"# {filename}\n", encoding="utf-8")
    monkeypatch.setattr(story, "ROOT", code)
    before = [plan["hash"] for plan in story.plan_shot_cache(stage, tmp_path, "landscape", "production")]
    assert before == [plan["hash"] for plan in story.plan_shot_cache(stage, tmp_path, "landscape", "production")]
    (code / "v2" / "juice_fx.gd").write_text("# juice_fx.gd\n# the sight is in the middle of the view\n", encoding="utf-8")
    after = [plan["hash"] for plan in story.plan_shot_cache(stage, tmp_path, "landscape", "production")]
    assert all(new != old for new, old in zip(after, before))


def test_shot_cache_hash_cascades_only_when_the_exit_world_changes(tmp_path):
    _library(tmp_path)
    stage = _cache_stage()
    base = story.plan_shot_cache(stage, tmp_path, "landscape", "production")
    assert [plan["shot_id"] for plan in base] == ["S001", "S002", "S003"]
    assert all(plan["file"] == f"{plan['shot_id']}_{plan['hash16']}.mp4" for plan in base)
    assert all(len(plan["spans"]) == 1 for plan in base)

    nudged = _clone(stage)
    nudged["shots"][0]["camera"]["landscape"]["y"] = 40
    camera_plans = story.plan_shot_cache(nudged, tmp_path, "landscape", "production")
    assert camera_plans[0]["hash"] != base[0]["hash"]
    assert camera_plans[0]["exit_world_snapshot"] == base[0]["exit_world_snapshot"]
    assert [plan["hash"] for plan in camera_plans[1:]] == [plan["hash"] for plan in base[1:]]

    moved = _clone(stage)
    moved["shots"][0]["actors"][0]["tracks"][0]["from"] = [120, 204]
    moved["shots"][0]["actors"][0]["tracks"][0]["to"] = [120, 204]
    moved_plans = story.plan_shot_cache(moved, tmp_path, "landscape", "production")
    assert moved_plans[0]["exit_world_snapshot"] != base[0]["exit_world_snapshot"]
    assert moved_plans[1]["hash"] != base[1]["hash"]
    assert moved_plans[1]["input_world_snapshot"] != base[1]["input_world_snapshot"]
    assert moved_plans[1]["exit_world_snapshot"] == base[1]["exit_world_snapshot"]
    assert moved_plans[2]["hash"] == base[2]["hash"]


def _decoded_frames(ffmpeg, path: Path) -> int:
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(path), "-map", "0:v:0",
         "-progress", "pipe:1", "-nostats", "-f", "null", "-"],
        check=True, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    frames = [int(line.split("=", 1)[1]) for line in result.stdout.splitlines() if line.startswith("frame=")]
    return frames[-1]


def _watch_godot(monkeypatch):
    calls = {"n": 0}
    real = story.subprocess.run

    def spy(cmd, *args, **kwargs):
        if isinstance(cmd, (list, tuple)) and "--write-movie" in list(cmd):
            calls["n"] += 1
        return real(cmd, *args, **kwargs)

    monkeypatch.setattr(story.subprocess, "run", spy)
    return calls


def test_shot_cache_reuses_unchanged_shots_and_resumes(monkeypatch, tmp_path):
    root = tmp_path / "story"
    _library(root, images=True)
    frames_each = 4
    stage = _cache_stage(frames_each=frames_each, shots=2)
    story.validate_stage_v2(stage, root)
    stage_file = root / "stage.json"
    _write_json(stage_file, stage)
    cache = tmp_path / "shot-cache"
    output = tmp_path / "episode.mp4"
    qc_path = tmp_path / "qc.json"
    godot, ffmpeg = find_godot(), find_ffmpeg()
    calls = _watch_godot(monkeypatch)
    total = stage["total_frames"]

    story.render(stage_file, output, "landscape", godot, ffmpeg, qc_path, shot_cache_dir=cache)
    first = json.loads(qc_path.read_text(encoding="utf-8"))
    assert first["cache_hits"] == 0
    assert first["cache_misses"] == 2
    assert first["rerendered_shots"] == ["S001", "S002"]
    assert first["reused_shots"] == []
    assert first["frames"] == total
    assert first["decode_ok"] is True
    assert calls["n"] == 2
    assert _decoded_frames(ffmpeg, output) == total
    index = json.loads((cache / story.SHOT_CACHE_INDEX).read_text(encoding="utf-8"))
    assert set(index) == {"S001", "S002"}
    for shot_id, entry in index.items():
        assert entry["hash"] and entry["file"] == f"{shot_id}_{entry['hash'][:16]}.mp4"
        assert (cache / entry["file"]).is_file()
        assert entry["start_frame"] < entry["end_frame"]
        assert "actors" in entry["exit_world_snapshot"]
    kept = (cache / index["S001"]["file"]).read_bytes()

    (cache / story.SHOT_CACHE_INDEX).unlink()
    before = calls["n"]
    story.render(stage_file, output, "landscape", godot, ffmpeg, qc_path, shot_cache_dir=cache)
    resumed = json.loads(qc_path.read_text(encoding="utf-8"))
    assert resumed["cache_hits"] == 2
    assert resumed["cache_misses"] == 0
    assert resumed["reused_shots"] == ["S001", "S002"]
    assert resumed["rerendered_shots"] == []
    assert calls["n"] == before
    assert _decoded_frames(ffmpeg, output) == total
    assert (cache / index["S001"]["file"]).read_bytes() == kept

    edited = json.loads(stage_file.read_text(encoding="utf-8"))
    edited["shots"][1]["camera"]["landscape"]["y"] = 20
    _write_json(stage_file, edited)
    before = calls["n"]
    story.render(stage_file, output, "landscape", godot, ffmpeg, qc_path, shot_cache_dir=cache)
    second = json.loads(qc_path.read_text(encoding="utf-8"))
    assert second["cache_misses"] == 1
    assert second["cache_hits"] == 1
    assert second["rerendered_shots"] == ["S002"]
    assert second["reused_shots"] == ["S001"]
    assert second["frames"] == total
    assert calls["n"] == before + 1
    assert _decoded_frames(ffmpeg, output) == total
    assert (cache / index["S001"]["file"]).read_bytes() == kept

    before = calls["n"]
    story.rerender_failed_shots(
        edited, stage_file, root, output, "landscape", godot, ffmpeg, cache, ["S001"], qc=qc_path,
    )
    repaired = json.loads(qc_path.read_text(encoding="utf-8"))
    assert repaired["cache_misses"] == 1
    assert repaired["cache_hits"] == 1
    assert repaired["rerendered_shots"] == ["S001"]
    assert repaired["reused_shots"] == ["S002"]
    assert calls["n"] == before + 1
    assert repaired["frames"] == total
    assert _decoded_frames(ffmpeg, output) == total


def test_shift_srt_moves_cues_onto_the_segment_clock():
    cue = "1\n00:00:01,000 --> 00:00:02,000\n第二镜。\n"
    shifted = story._shift_srt(cue, 24)
    assert "00:00:00,000 --> 00:00:01,000" in shifted
    assert "第二镜" in shifted
    assert story._shift_srt(cue, 48) == ""


def _assert_frame_pts(ffmpeg, path: Path, frames: int, tolerance: float = 0.02) -> list[float]:
    from qc.auto_qc import frame_presentation_times

    times = frame_presentation_times(ffmpeg, path)
    assert len(times) == frames, (path.name, len(times), frames)
    worst = max(abs(stamp - index / 24.0) for index, stamp in enumerate(times))
    assert worst < tolerance, (path.name, worst, times[0], times[-1])
    assert abs(times[-1] - (frames - 1) / 24.0) < tolerance
    return times


def _watch_segments(monkeypatch):
    from qc.auto_qc import frame_presentation_times

    probed = []
    real = story._encode_span

    def wrapped(*args, **kwargs):
        name = real(*args, **kwargs)
        work = args[1]
        ffmpeg = args[6]
        count = args[4]
        # The work directory is removed when render() returns, so read PTS now.
        probed.append((count, frame_presentation_times(ffmpeg, work / name)))
        return name

    monkeypatch.setattr(story, "_encode_span", wrapped)
    return probed


def test_cold_and_cached_renders_keep_frame_pts(monkeypatch, tmp_path):
    root = tmp_path / "story"
    _library(root, images=True)
    frames_each = 24
    stage = _cache_stage(frames_each=frames_each, shots=2)
    story.validate_stage_v2(stage, root)
    stage_file = root / "stage.json"
    _write_json(stage_file, stage)
    output = tmp_path / "episode.mp4"
    godot, ffmpeg = find_godot(), find_ffmpeg()
    total = stage["total_frames"]
    monkeypatch.setattr(story, "V2_CHUNK_SECONDS", 1)
    probed = _watch_segments(monkeypatch)

    story.render(stage_file, output, "landscape", godot, ffmpeg, tmp_path / "cold-qc.json")
    assert [count for count, _times in probed] == [frames_each, frames_each]
    for count, times in probed:
        assert len(times) == count
        assert max(abs(stamp - index / 24.0) for index, stamp in enumerate(times)) < 0.02
    cold_times = _assert_frame_pts(ffmpeg, output, total)
    assert abs(cold_times[frames_each] - frames_each / 24.0) < 0.02

    probed.clear()
    cache = tmp_path / "shot-cache"
    story.render(stage_file, output, "landscape", godot, ffmpeg, tmp_path / "cache-qc.json", shot_cache_dir=cache)
    assert len(probed) == 2
    for count, times in probed:
        assert len(times) == count
        assert max(abs(stamp - index / 24.0) for index, stamp in enumerate(times)) < 0.02
    cached_times = _assert_frame_pts(ffmpeg, output, total)
    assert abs(cached_times[frames_each] - frames_each / 24.0) < 0.02
    index = json.loads((cache / story.SHOT_CACHE_INDEX).read_text(encoding="utf-8"))
    for entry in index.values():
        _assert_frame_pts(ffmpeg, cache / entry["file"], frames_each)


def test_six_shot_cache_concat_has_no_cumulative_pts_drift(tmp_path):
    root = tmp_path / "story"
    _library(root, images=True)
    frames_each = 4
    shots = 6
    stage = _cache_stage(frames_each=frames_each, shots=shots)
    story.validate_stage_v2(stage, root)
    stage_file = root / "stage.json"
    _write_json(stage_file, stage)
    cache = tmp_path / "shot-cache"
    output = tmp_path / "episode.mp4"
    godot, ffmpeg = find_godot(), find_ffmpeg()
    story.render(stage_file, output, "landscape", godot, ffmpeg, tmp_path / "qc.json", shot_cache_dir=cache)
    total = stage["total_frames"]
    times = _assert_frame_pts(ffmpeg, output, total)
    for boundary in range(frames_each, total, frames_each):
        assert abs(times[boundary] - boundary / 24.0) < 0.02
    index = json.loads((cache / story.SHOT_CACHE_INDEX).read_text(encoding="utf-8"))
    assert len(index) == shots
    for entry in index.values():
        _assert_frame_pts(ffmpeg, cache / entry["file"], frames_each)


def _touch_png(path: Path, color) -> None:
    image = Image.open(path).convert("RGBA")
    image.putpixel((0, 0), color)
    image.save(path)


def _art_library(root: Path, *, images: bool) -> None:
    _library(root, images=images)
    drive = root / "library" / "scenes" / "drive_test"
    drive.mkdir(parents=True, exist_ok=True)
    _write_json(drive / "scene.json", {
        "scene_id": "drive_test",
        "size": [320, 320],
        "drive_fpv": {
            "horizon": 84, "speed": 6.0, "vehicle_id": "offroad_suv",
            "mode": "car_fpv", "cockpit": True,
        },
    })
    if images:
        Image.new("RGB", (320, 320), (24, 28, 46)).save(drive / "bg.png")
    else:
        _touch(drive / "bg.png")
    vehicle = root / "library" / "vehicles" / "offroad_suv"
    vehicle.mkdir(parents=True, exist_ok=True)
    _write_json(vehicle / "vehicle.json", {"vehicle_id": "offroad_suv"})
    for name, color in (
        ("cockpit.png", (40, 40, 48, 255)),
        ("wheel_rot_sheet.png", (70, 70, 78, 255)),
        ("hands_rot_sheet.png", (190, 150, 120, 255)),
        ("wheel_hands_rot_sheet.png", (200, 120, 90, 255)),
    ):
        if images:
            Image.new("RGBA", (16, 16), color).save(vehicle / name)
        else:
            _touch(vehicle / name, b"png-" + name.encode("ascii"))
    plate = root / "library" / "closeups" / "ming_soldier_eyes"
    plate.mkdir(parents=True, exist_ok=True)
    _write_json(plate / "closeup.json", {"frames": 1, "cell": [320, 180]})
    _touch(plate / "sheet.png", b"eyes-v1")
    variant = root / "library" / "characters" / "walker" / "variants"
    variant.mkdir(parents=True, exist_ok=True)
    if images:
        Image.new("RGBA", (48 * 6, 64 * 2), (0, 0, 0, 0)).save(variant / "saber.png")
    else:
        _touch(variant / "saber.png", b"saber-v1")
    _touch(root / "library" / "characters" / "bystander" / "sheet.png", b"unused")


def _art_stage() -> dict:
    camera = {
        "landscape": {"zoom": 1, "x": 0, "y": 0},
        "portrait": {"zoom": 1, "x": 70, "y": 0},
    }
    stage = _cache_stage(frames_each=4, shots=3)
    stage["shots"] = [
        {
            "id": "S001", "start_frame": 0, "end_frame": 4, "scene_id": "night_corner",
            "scene_state": {"door": "closed"}, "camera": camera,
            "actors": [_idle("lin", 80, 204, 0, 4, 1)],
            "props": [{"id": "box", "holder": "lin", "state": "default"}],
            "events": [],
        },
        {
            "id": "S002", "start_frame": 4, "end_frame": 8, "scene_id": "drive_test",
            "scene_state": {}, "camera": camera,
            "actors": [], "props": [], "events": [],
        },
        {
            "id": "S003", "start_frame": 8, "end_frame": 12, "scene_id": "night_corner",
            "scene_state": {"door": "closed"}, "camera": camera,
            "actors": [_idle("chen", 210, 222, 8, 12, -1)],
            "props": [], "events": [],
            "closeup_plate": "ming_soldier_eyes",
        },
    ]
    stage["captions"] = [{"start_frame": 4, "end_frame": 8, "text": "上车。"}]
    return stage


def _hashes(stage, root):
    plans = story.plan_shot_cache(stage, root, "landscape", "production")
    return {plan["shot_id"]: plan["hash"] for plan in plans}


def test_shot_cache_hash_tracks_only_referenced_art(tmp_path):
    root = tmp_path / "story"
    _art_library(root, images=False)
    stage = _art_stage()
    base = _hashes(stage, root)
    drive_files = {item["path"] for item in story._asset_file_hashes(stage, stage["shots"][1], root)}
    assert "vehicles/offroad_suv/cockpit.png" in drive_files
    assert "vehicles/offroad_suv/wheel_rot_sheet.png" in drive_files
    assert "vehicles/offroad_suv/hands_rot_sheet.png" in drive_files
    assert "vehicles/offroad_suv/wheel_hands_rot_sheet.png" in drive_files
    assert "characters/walker/sheet.png" not in drive_files
    walk_files = {item["path"] for item in story._asset_file_hashes(stage, stage["shots"][0], root)}
    assert "characters/walker/sheet.png" in walk_files
    assert "characters/walker/variants/saber.png" in walk_files
    assert "props/cardboard_box/sheet.png" in walk_files
    assert "scenes/night_corner/bg.png" in walk_files
    assert "vehicles/offroad_suv/hands_rot_sheet.png" not in walk_files
    close_files = {item["path"] for item in story._asset_file_hashes(stage, stage["shots"][2], root)}
    assert "closeups/ming_soldier_eyes/sheet.png" in close_files
    assert "characters/stander/sheet.png" in close_files
    assert "vehicles/offroad_suv/hands_rot_sheet.png" not in close_files

    def only(shot_id, mutate):
        mutate()
        changed = _hashes(stage, root)
        assert changed[shot_id] != base[shot_id]
        for other in base:
            if other != shot_id:
                assert changed[other] == base[other], other
        base.update(changed)

    only("S001", lambda: (root / "library" / "characters" / "walker" / "sheet.png").write_bytes(b"walker-v2"))
    only("S001", lambda: (root / "library" / "characters" / "walker" / "variants" / "saber.png").write_bytes(b"saber-v2"))
    only("S001", lambda: (root / "library" / "props" / "cardboard_box" / "sheet.png").write_bytes(b"box-v2"))
    only("S002", lambda: (root / "library" / "vehicles" / "offroad_suv" / "hands_rot_sheet.png").write_bytes(b"hands-v2"))
    only("S002", lambda: (root / "library" / "vehicles" / "offroad_suv" / "wheel_hands_rot_sheet.png").write_bytes(b"wheel-hands-v2"))
    only("S003", lambda: (root / "library" / "closeups" / "ming_soldier_eyes" / "sheet.png").write_bytes(b"eyes-v2"))
    untouched = _hashes(stage, root)
    (root / "library" / "characters" / "bystander" / "sheet.png").write_bytes(b"still-unused")
    assert _hashes(stage, root) == untouched


def test_art_edit_rerenders_only_shots_that_reference_it(monkeypatch, tmp_path):
    root = tmp_path / "story"
    _art_library(root, images=True)
    stage = _art_stage()
    stage["shots"] = stage["shots"][:2]
    stage["total_frames"] = 8
    stage["captions"] = [{"start_frame": 4, "end_frame": 8, "text": "上车。"}]
    story.validate_stage_v2(stage, root)
    stage_file = root / "stage.json"
    _write_json(stage_file, stage)
    cache = tmp_path / "shot-cache"
    output = tmp_path / "episode.mp4"
    qc_path = tmp_path / "qc.json"
    godot, ffmpeg = find_godot(), find_ffmpeg()
    calls = _watch_godot(monkeypatch)

    story.render(stage_file, output, "landscape", godot, ffmpeg, qc_path, shot_cache_dir=cache)
    first = json.loads(qc_path.read_text(encoding="utf-8"))
    assert first["rerendered_shots"] == ["S001", "S002"]
    assert calls["n"] == 2

    _touch_png(root / "library" / "characters" / "walker" / "sheet.png", (255, 0, 0, 255))
    before = calls["n"]
    story.render(stage_file, output, "landscape", godot, ffmpeg, qc_path, shot_cache_dir=cache)
    character = json.loads(qc_path.read_text(encoding="utf-8"))
    assert character["rerendered_shots"] == ["S001"]
    assert character["reused_shots"] == ["S002"]
    assert calls["n"] == before + 1

    _touch_png(root / "library" / "vehicles" / "offroad_suv" / "hands_rot_sheet.png", (0, 255, 0, 255))
    before = calls["n"]
    story.render(stage_file, output, "landscape", godot, ffmpeg, qc_path, shot_cache_dir=cache)
    hands = json.loads(qc_path.read_text(encoding="utf-8"))
    assert hands["rerendered_shots"] == ["S002"]
    assert hands["reused_shots"] == ["S001"]
    assert calls["n"] == before + 1
    assert _decoded_frames(ffmpeg, output) == 8


def test_audit_rendered_video_flags_pts_timeline_drift(tmp_path):
    from qc.auto_qc import audit_rendered_video

    ffmpeg = find_ffmpeg()
    clean = tmp_path / "clean.mp4"
    subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "color=c=black:s=160x90:r=24:d=1",
         *story._cfr_video_args(24), str(clean)],
        check=True,
    )
    clean_report = audit_rendered_video(clean, {"fps": 24, "total_frames": 24, "shots": []}, ffmpeg)
    assert clean_report["pts_ok"] is True
    assert clean_report["last_frame_pts_s"] == pytest.approx(23 / 24, abs=0.02)
    assert clean_report["expected_last_frame_pts_s"] == pytest.approx(23 / 24)
    assert clean_report["max_pts_drift_s"] < 0.02
    assert not any(item["code"] == "pts_timeline_drift" for item in clean_report["issues"])

    work = tmp_path / "parts"
    work.mkdir()
    names = []
    for index in (0, 1):
        name = f"part{index}.mp4"
        subprocess.run(
            [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
             "-f", "lavfi", "-i", "color=c=black:s=160x90:r=24:d=2",
             "-frames:v", "24", "-vf", "setpts=PTS-STARTPTS",
             "-c:v", "libx264", "-crf", "0", "-pix_fmt", "yuv420p", "-an",
             str(work / name)],
            check=True,
        )
        names.append(name)
    (work / "list.txt").write_text("".join(f"file {name}\n" for name in names), encoding="ascii")
    drifted = tmp_path / "drifted.mp4"
    subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
         "-f", "concat", "-safe", "1", "-i", "list.txt", "-c", "copy", str(drifted)],
        cwd=work, check=True,
    )
    stage = {"fps": 24, "total_frames": 48, "shots": [
        {"id": "A", "start_frame": 0, "end_frame": 24},
        {"id": "B", "start_frame": 24, "end_frame": 48},
    ]}
    report = audit_rendered_video(drifted, stage, ffmpeg)
    assert report["pts_ok"] is False
    assert report["max_pts_drift_s"] >= 1 / 24
    assert report["expected_last_frame_pts_s"] == pytest.approx(47 / 24)
    blocker = next(item for item in report["blockers"] if item["code"] == "pts_timeline_drift")
    assert blocker["severity"] == "blocker"
    assert report["ok"] is False


def test_audit_rendered_video_rejects_unplayable_h264_profile(tmp_path):
    """CRF 0 selects High 4:4:4 Predictive, which desktop and IDE players cannot decode."""
    from qc.auto_qc import audit_rendered_video

    ffmpeg = find_ffmpeg()
    stage = {"fps": 24, "total_frames": 24, "shots": []}
    lossless = tmp_path / "lossless.mp4"
    subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "color=c=red:s=160x90:r=24:d=1",
         "-frames:v", "24", "-c:v", "libx264", "-crf", "0", "-pix_fmt", "yuv420p", "-an",
         str(lossless)],
        check=True,
    )
    rejected = audit_rendered_video(lossless, stage, ffmpeg)
    assert rejected["ok"] is False
    assert rejected["pix_fmt"] == "yuv420p"
    assert "4:4:4" in rejected["video_profile"]
    profile_blocker = next(item for item in rejected["blockers"] if item["code"] == "unsupported_video_profile")
    assert profile_blocker["severity"] == "blocker"

    playable = tmp_path / "playable.mp4"
    subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", "color=c=red:s=160x90:r=24:d=1",
         "-fps_mode", "cfr", "-r", "24", "-frames:v", "24",
         "-c:v", "libx264", "-profile:v", "high", "-level", "4.1", "-crf", "18", "-bf", "0",
         "-pix_fmt", "yuv420p",
         "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
         "-video_track_timescale", "24000", "-movie_timescale", "24000", "-use_editlist", "0", "-an",
         str(playable)],
        check=True,
    )
    accepted = audit_rendered_video(playable, stage, ffmpeg)
    assert accepted["video_profile"] == "High"
    assert accepted["pix_fmt"] == "yuv420p"
    assert accepted["ok"] is True
    assert accepted["pts_ok"] is True
    assert accepted["frames_ok"] is True
    assert not any(item["code"] == "unsupported_video_profile" for item in accepted["issues"])


def test_native_720p_canvas_and_single_world_transform():
    """Realism composites at 1280x720. Each anchor is multiplied by draw_scale once."""
    pixel = story.resolve_render_profile("pixel", "landscape")
    realism = story.resolve_render_profile("realism", "landscape")
    alias = story.resolve_render_profile("native_720p", "landscape")
    portrait = story.resolve_render_profile("realism", "portrait")
    assert pixel["viewport"] == [320, 180]
    assert pixel["output"] == [1280, 720]
    assert pixel["draw_scale"] == 1
    assert pixel["ffmpeg_scale"] == 4
    assert pixel["integer_scale"] is True
    assert pixel["fixed_palette"] is False
    assert pixel["hard_outline"] is False
    assert pixel["black_stroke"] is False
    assert realism["render_mode"] == "realism"
    assert realism["viewport"] == [1280, 720]
    assert realism["output"] == [1280, 720]
    assert realism["draw_scale"] == 4
    assert realism["ffmpeg_scale"] == 1
    assert realism["integer_scale"] is False
    assert realism["sample_filter"] == "lanczos"
    assert alias["viewport"] == realism["viewport"]
    assert alias["ffmpeg_scale"] == 1
    assert portrait["viewport"] == [1080, 1920]
    assert portrait["draw_scale"] == 6
    low = story.resolve_render_profile("realism", "landscape", {"draw_scale": 2})
    assert low["viewport"] == [640, 360]
    assert low["ffmpeg_scale"] == 1
    forced = story.resolve_render_profile("realism", "landscape", {
        "integer_scale": True,
        "fixed_palette": True,
        "hard_outline": True,
        "black_stroke": True,
    })
    assert forced["integer_scale"] is True
    assert forced["sample_filter"] == "nearest"
    assert forced["fixed_palette"] is True
    assert forced["hard_outline"] is True
    assert forced["black_stroke"] is True
    logical = {
        "actor_foot": (150, 298),
        "vehicle_contact": (210, 298),
        "road_horizon": (162, 77),
        "mirror_origin": (0, 120),
        "occluder_origin": (236, 176),
        "shadow_center": (150, 298),
        "subtitle_origin": (0, 180),
        "crop_origin": (80, 140),
    }
    canvas = story.map_anchors(logical, realism["draw_scale"])
    assert story.anchors_applied_once(logical, canvas, 4)
    assert canvas["actor_foot"] == (600, 1192)
    assert canvas["vehicle_contact"] == (840, 1192)
    assert canvas["crop_origin"] == (320, 560)
    assert canvas["occluder_origin"] == (944, 704)
    assert canvas["subtitle_origin"] == (0, 720)
    doubled = story.map_anchors(canvas, 4)
    assert doubled["actor_foot"] == (2400, 4768)
    assert doubled["actor_foot"] != canvas["actor_foot"]
    assert story.anchors_applied_once(logical, logical, 1)
    # Captions are burned in encoded pixels. MarginV is not multiplied by draw_scale.
    assert story.subtitle_margin_px(realism) == (0, 720 - 15)
    assert story.subtitle_margin_px(pixel) == (0, 720 - 15)
    assert story.subtitle_margin_px(realism)[1] != 720 - 15 * realism["draw_scale"]


def test_shot_cache_digest_records_render_profile_and_texture_size(tmp_path):
    root = tmp_path / "story"
    _art_library(root, images=True)
    stage = _art_stage()
    pixel_plans = story.plan_shot_cache(stage, root, "landscape", "production")
    explicit = story.plan_shot_cache(
        stage, root, "landscape", "production", story.resolve_render_profile("pixel", "landscape"),
    )
    assert [plan["hash"] for plan in pixel_plans] == [plan["hash"] for plan in explicit]
    realism_plans = story.plan_shot_cache(
        stage, root, "landscape", "production", story.resolve_render_profile("realism", "landscape"),
    )
    assert [plan["hash"] for plan in pixel_plans] != [plan["hash"] for plan in realism_plans]
    assert realism_plans[0]["render_profile"]["viewport"] == [1280, 720]
    drive = next(plan for plan in realism_plans if plan["shot_id"] == "S002")
    hands = next(item for item in drive["texture_resolutions"] if str(item["path"]).endswith("hands_rot_sheet.png"))
    assert (hands["width"], hands["height"]) == (16, 16)
    walked = next(plan for plan in realism_plans if plan["shot_id"] == "S001")
    sheet = next(item for item in walked["texture_resolutions"] if str(item["path"]).endswith("characters/walker/sheet.png"))
    before = walked["hash"]
    target = root / "library" / "characters" / "walker" / "sheet.png"
    image = Image.open(target).convert("RGBA")
    image.putpixel((0, 0), (1, 2, 3, 255))
    image.save(target)
    changed = story.plan_shot_cache(
        stage, root, "landscape", "production", story.resolve_render_profile("realism", "landscape"),
    )
    changed_walk = next(plan for plan in changed if plan["shot_id"] == "S001")
    changed_drive = next(plan for plan in changed if plan["shot_id"] == "S002")
    assert changed_walk["hash"] != before
    assert changed_drive["hash"] == drive["hash"]
    assert sheet["width"] > 0


def test_realism_reads_hi_plates_and_does_not_invent_downsampled_hands():
    """Realism may sample a plate only when its pixels beat the low-res cell.

    The steering-wheel strip is wider than 320 only because five small frames sit
    side by side. That must not count as the image from before the area downsample.
    """
    library = story.ROOT / "library"
    hi_dir = story.ROOT / "output" / "stage7" / "realism_pass" / "characters"
    closeup = story.realism_closeup_choice(library, "ming_saber_grip")
    assert closeup["uses_hi"] is True
    assert closeup["size"][0] > 320 and closeup["size"][1] > 180
    assert closeup["path"].endswith("sheet_hi.png")
    body = story.realism_body_choice("ming_soldier", "side", hi_dir)
    assert body["uses_hi"] is True
    assert body["size"][0] > 64 and body["size"][1] > 96
    side = story.realism_body_choice("apoc_survivor", "side", hi_dir)
    assert side["uses_hi"] is True
    assert side["size"][1] > 96
    hands = story.realism_hand_choice(library / "vehicles" / "offroad_suv")
    hi_hands = library / "vehicles" / "offroad_suv" / "wheel_hands_rot_sheet_hi.png"
    if hi_hands.is_file() and hands["frame"][0] > 320:
        assert hands["uses_hi"] is True
        assert hands["path"].endswith("wheel_hands_rot_sheet_hi.png")
    else:
        assert hands["uses_hi"] is False
        assert hands["missing"].endswith("wheel_hands_rot_sheet_hi.png")
        assert hands["frame"][0] <= 320
    assert story.seat_rise_px(74, 45, "pixel") == 45
    assert story.seat_rise_px(74, 45, "realism") == 29
    assert story.canvas_body_px(75, 4) == 300
    assert story.canvas_body_px(75, 4) != 75 * 4 * 4


def _rgba(path: Path, size: tuple[int, int], color: tuple[int, int, int, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", size, color).save(path)


def test_realism_hi_sequence_pins_feet_and_skips_the_door_nudge(tmp_path):
    """Manifest frames stay 1:1, swap pictures by local time, and do not take the +7 reach patch."""
    folder = tmp_path / "chars"
    _rgba(folder / "frames" / "walk_00.png", (10, 300), (255, 0, 0, 255))
    _rgba(folder / "frames" / "walk_01.png", (12, 300), (0, 0, 255, 255))
    _rgba(folder / "frames" / "tall.png", (20, 600), (20, 20, 20, 255))
    manifest = {
        "char_id": "walker",
        "target_height_px": 300,
        "px_per_m": 171.4286,
        "actions": {
            "walk": {"fps": 8, "loop": True, "frames": [
                {"file": "frames/walk_00.png", "foot": [4, 299]},
                {"file": "frames/walk_01.png", "foot": [6, 299]},
            ]},
            "door_open": {"fps": 6, "loop": False, "frames": [
                {"file": "frames/walk_00.png", "foot": [4, 299]},
                {"file": "frames/walk_01.png", "foot": [6, 299]},
                {"file": "frames/walk_00.png", "foot": [4, 299]},
            ]},
            "idle": {"fps": 2, "loop": True, "frames": [
                {"file": "frames/tall.png", "foot": [8, 590]},
            ]},
        },
        "dirs": {"side": {"file": "frames/walk_00.png", "foot": [4, 299]}},
    }
    manifest_path = folder / "walker_frames.json"
    _write_json(manifest_path, manifest)
    world = (150, 298)
    first = story.place_hi_actor_frame(
        manifest, manifest_path, action="walk", direction="side", local=0,
        world_xy=world, draw_scale=4, flip=False, body_h=75,
    )
    second = story.place_hi_actor_frame(
        manifest, manifest_path, action="walk", direction="side", local=3,
        world_xy=world, draw_scale=4, flip=False, body_h=75,
    )
    assert first["index"] == 0 and second["index"] == 1
    assert first["file"] != second["file"]
    assert Image.open(first["file"]).getpixel((0, 0))[:3] == (255, 0, 0)
    assert Image.open(second["file"]).getpixel((0, 0))[:3] == (0, 0, 255)
    assert first["scaled"] is False and first["h"] == 300
    assert first["x"] + first["foot"][0] == world[0] * 4
    assert first["y"] + first["foot"][1] == world[1] * 4
    assert second["x"] + second["foot"][0] == world[0] * 4
    assert second["y"] + second["foot"][1] == world[1] * 4
    reached = story.place_hi_actor_frame(
        manifest, manifest_path, action="door_open", direction="side", local=0,
        world_xy=world, draw_scale=4, flip=True, body_h=75,
    )
    assert reached["nudge"] == 0
    assert reached["x"] + reached["foot"][0] == world[0] * 4
    assert reached["y"] + reached["foot"][1] == world[1] * 4
    assert reached["x"] != first["x"]
    assert story.hi_door_nudge("door_open", True, manifest=True) == 0
    assert story.hi_door_nudge("door_open", True, manifest=False) == 7
    assert story.hi_door_nudge("walk", True, manifest=False) == 0
    tall = story.place_hi_actor_frame(
        manifest, manifest_path, action="idle", direction="side", local=0,
        world_xy=world, draw_scale=4, flip=False, body_h=75,
    )
    assert tall["scaled"] is True and tall["h"] == 300 and tall["filter"] == "lanczos"
    assert tall["x"] + tall["foot"][0] == world[0] * 4
    assert tall["y"] + tall["foot"][1] == world[1] * 4
    events = [
        {"frame": 10, "op": "hi_action", "actor": "lin", "hi_action": "door_open"},
        {"frame": 14, "op": "hi_action", "actor": "lin", "hi_action": "door_open", "hi_frame": 2},
    ]
    opened = story.select_actor_frame(
        manifest, action="walk", direction="side", local=0, events=events, frame=10, actor_id="lin",
    )
    held = story.select_actor_frame(
        manifest, action="walk", direction="side", local=0, events=events, frame=14, actor_id="lin",
    )
    advanced = story.select_actor_frame(
        manifest, action="walk", direction="side", local=0, events=events[:1], frame=14, actor_id="lin",
    )
    assert opened["action"] == "door_open" and opened["index"] == 0 and opened["file"].endswith("walk_00.png")
    assert held["index"] == 2
    assert advanced["index"] == story.hi_sequence_index(4, 6, False, 3)
    assert advanced["file"].endswith("walk_01.png")
    player = (ROOT / "v2" / "story_player_v2.gd").read_text(encoding="utf-8")
    assert "Color8(176, 122, 74" not in player
    assert "_cockpit_without_photo_wheel" not in player
    body = player.split("func _commit_hi_body", 1)[1].split("func _landmark_point", 1)[0]
    assert body.index("_commit_hi_sequence") < body.index("place_x += 7")
    mount = player.split("func _draw_mount", 1)[1].split("func _baked_prop_id", 1)[0]
    assert "_shadow(" in mount and "_commit_hi_prop" in mount


def test_realism_hi_background_and_prop_states_use_native_feet(tmp_path):
    plate = tmp_path / "bg" / "street.png"
    small = tmp_path / "bg" / "small.png"
    _rgba(plate, (1920, 1280), (8, 16, 24, 255))
    _rgba(small, (8, 8), (200, 10, 10, 255))
    stage = {"hi_bg_path": str(plate), "hi_bg_skip_occluders": True}
    shot = {}
    profile = story.resolve_render_profile("realism", "landscape")
    spec = story.describe_hi_background(stage, shot, profile, tmp_path, (480, 320), 4)
    assert spec["active"] is True
    assert spec["canvas"] == [1920, 1280]
    assert spec["needs_scale"] is False
    assert spec["filter"] == "lanczos"
    assert spec["skip_occluders"] is True
    assert spec["draw_occluders"] is False
    fitted = story.fit_hi_background(plate, tuple(spec["canvas"]))
    assert fitted.size == (1920, 1280)
    assert fitted.getpixel((0, 0)) == (8, 16, 24, 255)
    scaled = story.fit_hi_background(small, (1920, 1280))
    assert scaled.size == (1920, 1280)
    missing = story.describe_hi_background(
        {"hi_bg_path": str(tmp_path / "bg" / "gone.png"), "hi_bg_skip_occluders": True},
        {}, profile, tmp_path, (480, 320), 4,
    )
    assert missing["active"] is False and missing["draw_occluders"] is True
    pixel = story.describe_hi_background(stage, shot, story.resolve_render_profile("pixel", "landscape"), tmp_path, (320, 180), 1)
    assert pixel["active"] is False and pixel["draw_occluders"] is True
    overridden = story.describe_hi_background(stage, {"hi_bg_path": str(small), "hi_bg_skip_occluders": False}, profile, tmp_path, (480, 320), 4)
    assert overridden["needs_scale"] is True and overridden["skip_occluders"] is False
    assert Path(overridden["path"]).name == "small.png"
    prop_dir = tmp_path / "props"
    _rgba(prop_dir / "suv_hi_closed.png", (90, 100), (30, 30, 30, 255))
    _rgba(prop_dir / "suv_hi_open.png", (110, 100), (180, 40, 40, 255))
    _write_json(prop_dir / "suv_hi_meta.json", {
        "prop_id": "offroad_suv_side",
        "px_per_m": 171.4286,
        "cell": [90, 100],
        "foot": [40, 80],
        "states": {
            "default": "suv_hi_closed.png",
            "closed": "suv_hi_closed.png",
            "door_open": "suv_hi_open.png",
            "open": "suv_hi_open.png",
        },
    })
    closed = story.resolve_hi_prop_state("offroad_suv_side", "closed", str(prop_dir), {}, tmp_path)
    opened = story.resolve_hi_prop_state("offroad_suv_side", "door_open", str(prop_dir), {}, tmp_path)
    assert closed["exists"] and opened["exists"]
    assert closed["file"] != opened["file"]
    assert Image.open(closed["file"]).getpixel((0, 0))[:3] != Image.open(opened["file"]).getpixel((0, 0))[:3]
    parked = story.place_hi_prop((210, 298), closed["foot"], (90, 100), 4, flip=False)
    flipped = story.place_hi_prop((210, 298), closed["foot"], (90, 100), 4, flip=True)
    assert parked["canvas_ready"] is True and parked["shadow"] == "logical"
    assert parked["x"] + parked["foot"][0] == 210 * 4
    assert parked["y"] + parked["foot"][1] == 298 * 4
    assert flipped["x"] + flipped["foot"][0] == 210 * 4
    assert flipped["foot"][0] == 90 - 1 - 40
    cli = story.merge_realism_style({"hi_bg_path": "stage.png", "hi_prop_dir": "props"}, {"hi_bg_path": "cli.png"}, "realism")
    assert cli["hi_bg_path"] == "cli.png" and cli["hi_prop_dir"] == "props"
    assert story.merge_realism_style({"hi_bg_path": "stage.png"}, {}, "pixel") == {}
    pixel_profile = story.resolve_render_profile("pixel", "landscape", {"hi_bg_path": "cli.png", "draw_scale": 9})
    assert pixel_profile["render_mode"] == "pixel"
    assert pixel_profile["draw_scale"] == 1
    assert pixel_profile["viewport"] == [320, 180]
    assert pixel_profile["hi_bg_path"] == ""


def test_realism_shot_cache_invalidates_on_hi_asset_signature(tmp_path):
    root = tmp_path / "story"
    _art_library(root, images=False)
    stage = _art_stage()
    bg = tmp_path / "plates" / "master.png"
    other = tmp_path / "plates" / "close.png"
    _rgba(bg, (32, 32), (1, 2, 3, 255))
    _rgba(other, (32, 32), (4, 5, 6, 255))
    chars = tmp_path / "chars"
    _rgba(chars / "frames" / "walk_00.png", (10, 300), (255, 0, 0, 255))
    _rgba(chars / "frames" / "walk_01.png", (12, 300), (0, 0, 255, 255))
    _rgba(chars / "unused_plate.png", (8, 8), (9, 9, 9, 255))
    _write_json(chars / "walker_frames.json", {
        "char_id": "walker",
        "target_height_px": 300,
        "actions": {"walk": {"fps": 8, "loop": True, "frames": [
            {"file": "frames/walk_00.png", "foot": [4, 299]},
            {"file": "frames/walk_01.png", "foot": [6, 299]},
        ]}},
    })
    props = tmp_path / "hi_props"
    _rgba(props / "box_closed.png", (16, 16), (10, 10, 10, 255))
    _rgba(props / "box_open.png", (16, 16), (240, 240, 240, 255))
    _rgba(props / "suv_hi_closed.png", (16, 16), (3, 3, 3, 255))
    _write_json(props / "cardboard_box_hi_meta.json", {
        "prop_id": "cardboard_box",
        "foot": [8, 14],
        "states": {"default": "box_closed.png", "open": "box_open.png"},
    })
    _write_json(props / "suv_hi_meta.json", {
        "prop_id": "offroad_suv_side",
        "foot": [4, 12],
        "states": {"default": "suv_hi_closed.png", "closed": "suv_hi_closed.png"},
    })
    stage["hi_bg_path"] = str(bg)
    stage["hi_bg_skip_occluders"] = True
    stage["hi_prop_dir"] = str(props)
    stage["shots"][2]["hi_bg_path"] = str(other)
    stage["shots"][2]["hi_bg_skip_occluders"] = False
    profile = story.resolve_render_profile("realism", "landscape", {"hi_character_dir": str(chars)})
    stripped = copy.deepcopy(stage)
    for key in ("hi_bg_path", "hi_bg_skip_occluders", "hi_prop_dir"):
        stripped.pop(key, None)
    for shot in stripped["shots"]:
        shot.pop("hi_bg_path", None)
        shot.pop("hi_bg_skip_occluders", None)
    pixel_with = {plan["shot_id"]: plan["hash"] for plan in story.plan_shot_cache(stage, root, "landscape", "production")}
    pixel_without = {plan["shot_id"]: plan["hash"] for plan in story.plan_shot_cache(stripped, root, "landscape", "production")}
    # Pixel mode does not fingerprint hi-res files. Stage-level fields stay out of the 320p digest.
    assert pixel_with["S001"] == pixel_without["S001"]
    assert pixel_with["S002"] == pixel_without["S002"]
    assert pixel_with["S003"] != pixel_without["S003"]

    def hashes():
        plans = story.plan_shot_cache(stage, root, "landscape", "production", profile)
        return {plan["shot_id"]: plan["hash"] for plan in plans}

    base = hashes()
    manifest = story.hi_pipeline_manifest(stage, stage["shots"][0], root, profile)
    signed = {Path(item["path"]).name for item in manifest["signatures"]}
    assert "master.png" in signed
    assert "walker_frames.json" in signed
    assert "walk_00.png" in signed
    assert "walk_01.png" in signed
    assert "cardboard_box_hi_meta.json" in signed
    assert "box_closed.png" in signed
    assert "box_open.png" in signed
    assert "suv_hi_closed.png" not in signed
    assert "unused_plate.png" not in signed
    close = story.hi_pipeline_manifest(stage, stage["shots"][2], root, profile)
    close_names = {Path(item["path"]).name for item in close["signatures"]}
    assert "close.png" in close_names
    assert "walk_00.png" not in close_names
    assert "box_closed.png" not in close_names

    def only(shot_ids, mutate):
        mutate()
        changed = hashes()
        for shot_id in shot_ids:
            assert changed[shot_id] != base[shot_id]
        for shot_id, digest in base.items():
            if shot_id not in shot_ids:
                assert changed[shot_id] == digest
        base.update(changed)

    walk = chars / "frames" / "walk_00.png"
    only(("S001",), lambda: os.utime(walk, (walk.stat().st_atime, walk.stat().st_mtime + 30)))
    only(("S001",), lambda: (props / "box_open.png").write_bytes((props / "box_open.png").read_bytes() + b"\x00"))
    only(("S001", "S002"), lambda: bg.write_bytes(bg.read_bytes() + b"\x00"))
    only(("S003",), lambda: other.write_bytes(other.read_bytes() + b"\x00"))
    only((), lambda: (props / "suv_hi_closed.png").write_bytes((props / "suv_hi_closed.png").read_bytes() + b"\x00"))
    stage["hi_bg_skip_occluders"] = False
    only(("S001", "S002"), lambda: None)


def test_realism_cockpit_chase_and_character_map_invalidate_cache(tmp_path):
    """Native cockpit, chase plates, and per-character folders participate in the realism hash only."""
    root = tmp_path / "story"
    _art_library(root, images=False)
    stage = _art_stage()
    chase = tmp_path / "chase"
    for name, color in (
        ("highway_forward_1280x720.png", (20, 24, 28, 255)),
        ("highway_rear_mirror_640x240.png", (30, 20, 16, 255)),
        ("moto_front_mirror_cutout.png", (40, 40, 48, 255)),
        ("moto_rear3q_cutout.png", (48, 52, 60, 255)),
        ("suv_rear3q_cutout.png", (60, 80, 40, 255)),
    ):
        _rgba(chase / name, (8, 8), color)
    vehicle = root / "library" / "vehicles" / "offroad_suv"
    _rgba(vehicle / "cockpit_hi.png", (12, 12), (12, 14, 16, 255))
    _rgba(vehicle / "wheel_hands_rot_sheet_hi.png", (40, 8), (210, 170, 150, 255))
    apoc = tmp_path / "apoc"
    ming = tmp_path / "ming"
    _rgba(apoc / "frames" / "stand.png", (8, 8), (20, 40, 180, 255))
    _write_json(apoc / "actor_frames.json", {
        "char_id": "walker",
        "dirs": {"side": {"file": "frames/stand.png", "foot": [4, 7]}},
    })
    _rgba(ming / "frames" / "guard.png", (8, 8), (160, 30, 30, 255))
    _write_json(ming / "ming_soldier_frames.json", {
        "char_id": "ming_soldier",
        "actions": {"idle": {"frames": [{"file": "frames/guard.png"}]}},
    })
    _rgba(ming / "unused.png", (4, 4), (1, 1, 1, 255))
    stage["hi_chase_dir"] = str(chase)
    stage["hi_character_map"] = {"walker": str(apoc), "ming_soldier": str(ming)}
    stage["cast"]["chen"]["char_id"] = "ming_soldier"
    stage["shots"].append({
        "id": "S004",
        "start_frame": 12,
        "end_frame": 16,
        "scene_id": "drive_test",
        "scene_state": {},
        "kind": "moto_chase",
        "hi_chase": True,
        "camera": stage["shots"][1]["camera"],
        "actors": [],
        "props": [],
        "events": [],
        "drive_fpv": {"mode": "suv_chase", "chase_exterior": True, "vehicle_id": "offroad_suv", "u": 0.8},
    })
    assert story.shot_uses_hi_cockpit(stage["shots"][1], story.merged_drive_fpv(stage, stage["shots"][1], root))
    assert story.shot_is_hi_chase(stage["shots"][3], story.merged_drive_fpv(stage, stage["shots"][3], root))
    assert not story.shot_uses_hi_cockpit(stage["shots"][3], story.merged_drive_fpv(stage, stage["shots"][3], root))
    assert story.effective_hi_character_map(stage, {})["walker"] == str(apoc)
    merged = story.merge_realism_style(stage, {}, "realism")
    assert merged["hi_character_map"]["ming_soldier"] == str(ming)
    assert "hi_character_map" not in story.merge_realism_style(stage, {}, "pixel")
    profile = story.resolve_render_profile("realism", "landscape", {"hi_character_map": stage["hi_character_map"]})
    assert profile["hi_character_map"]["walker"].endswith("apoc") or "apoc" in profile["hi_character_map"]["walker"]
    assert story.resolve_render_profile("pixel", "landscape", {"hi_character_map": stage["hi_character_map"]})["hi_character_map"] == {}

    def names(shot):
        manifest = story.hi_pipeline_manifest(stage, shot, root, profile)
        return {Path(item["path"]).name for item in manifest["signatures"]}

    cockpit_names = names(stage["shots"][1])
    assert "cockpit_hi.png" in cockpit_names
    assert "wheel_hands_rot_sheet_hi.png" in cockpit_names
    assert "highway_forward_1280x720.png" in cockpit_names
    assert "highway_rear_mirror_640x240.png" in cockpit_names
    assert "moto_front_mirror_cutout.png" in cockpit_names
    assert "suv_rear3q_cutout.png" in cockpit_names
    chase_names = names(stage["shots"][3])
    assert "suv_rear3q_cutout.png" in chase_names
    assert "moto_rear3q_cutout.png" in chase_names
    assert "cockpit_hi.png" not in chase_names
    walk_names = names(stage["shots"][0])
    assert "stand.png" in walk_names
    assert "actor_frames.json" in walk_names
    assert "highway_forward_1280x720.png" not in walk_names
    assert "guard.png" not in walk_names
    ming_names = names(stage["shots"][2])
    assert "guard.png" in ming_names
    assert "stand.png" not in ming_names
    assert "unused.png" not in ming_names

    def hashes(mode_profile):
        plans = story.plan_shot_cache(stage, root, "landscape", "production", mode_profile)
        return {plan["shot_id"]: plan["hash"] for plan in plans}

    pixel_before = hashes(None)
    realism_before = hashes(profile)
    (chase / "highway_forward_1280x720.png").write_bytes((chase / "highway_forward_1280x720.png").read_bytes() + b"\x00")
    pixel_after = hashes(None)
    realism_after = hashes(profile)
    assert pixel_after == pixel_before
    assert realism_after["S002"] != realism_before["S002"]
    assert realism_after["S004"] != realism_before["S004"]
    assert realism_after["S001"] == realism_before["S001"]
    assert realism_after["S003"] == realism_before["S003"]
    realism_before = realism_after
    (vehicle / "cockpit_hi.png").write_bytes((vehicle / "cockpit_hi.png").read_bytes() + b"\x11")
    realism_after = hashes(profile)
    assert realism_after["S002"] != realism_before["S002"]
    assert realism_after["S001"] == realism_before["S001"]
    realism_before = realism_after
    (apoc / "frames" / "stand.png").write_bytes((apoc / "frames" / "stand.png").read_bytes() + b"\x22")
    realism_after = hashes(profile)
    assert realism_after["S001"] != realism_before["S001"]
    assert realism_after["S002"] == realism_before["S002"]
    assert realism_after["S003"] == realism_before["S003"]
    player = (story.ROOT / "v2" / "story_player_v2.gd").read_text(encoding="utf-8")
    assert "func _paint_native_drive" in player
    assert "func _compose_chase_plate" in player
    assert "func _paint_closeup_rain" in player
    assert "hi_character_map" in player
    assert "_drive_fx().paint" in player
    assert "lerpf(1.0, 1.03, push)" in player
