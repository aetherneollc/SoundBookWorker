"""Stage 7 M2-1 checks: plate scenes, lantern shading, occlusion, wet reflections."""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "asset_pipeline") not in sys.path:
    sys.path.insert(0, str(ROOT / "asset_pipeline"))

from qc_pixels import qc_scene  # noqa: E402
from render_night_stop import find_godot  # noqa: E402
from render_pixel_story import make_project_v2  # noqa: E402

LIBRARY = ROOT / "library" / "scenes"
VERIFY = ROOT / "output" / "stage7" / "m2" / "lighting_occlusion_verify.png"

CORE = (
    "ming_city_wall_rain",
    "ming_street_night",
    "ming_river_dock",
    "apoc_highway_outpost",
    "apoc_ruined_street",
)
MING = {"ming_city_wall_rain", "ming_street_night", "ming_river_dock"}
ISO_MAP = {
    "ming_city_wall_rain": "iso_ming_walled_city",
    "ming_street_night": "iso_ming_walled_city",
    "ming_river_dock": "iso_ming_walled_city",
    "apoc_highway_outpost": "iso_wasteland_stronghold",
    "apoc_ruined_street": "iso_wasteland_stronghold",
}
SCENE_SIZE = [640, 320]
# ming_soldier front cell. The chest block is fully opaque on idle frame 0.
CELL = (64, 96)
FOOT = (32, 92)
CHEST = (24, 36, 40, 52)
CAM_Y = 130
VIEW = (320, 180)


def _load(scene_id: str) -> tuple[dict, Path]:
    folder = LIBRARY / scene_id
    return json.loads((folder / "scene.json").read_text(encoding="utf-8")), folder


def _iso_size(map_id: str) -> tuple[int, int]:
    data = json.loads((LIBRARY / map_id / "scene.json").read_text(encoding="utf-8"))
    w, h = data["size"]
    return int(w), int(h)


def test_core_scenes_are_lit_plates_and_pass_qc():
    """Each core scene is one painted plate with its own 48-colour palette.

    Parallax layers and foreground occluders are optional. When a scene declares them,
    the files must exist and an occluder must stand in front of the walking lanes.
    """
    for scene_id in CORE:
        data, folder = _load(scene_id)
        assert data["scene_id"] == scene_id
        assert data["era"] in {"ming_1644", "post_apoc"}
        assert data["world"] in {"ming", "apocalypse"}
        assert data["size"] == SCENE_SIZE
        assert (folder / "bg.png").is_file()
        with Image.open(folder / "bg.png") as plate:
            assert list(plate.size) == SCENE_SIZE
        assert data["palette"] == f"plate_{scene_id}"
        assert (ROOT / "palettes" / f"{data['palette']}.json").is_file()
        lanes = data["lanes"]
        assert data["ground_y"] < lanes["far"] < lanes["mid"] < lanes["near"] < SCENE_SIZE[1]

        layers = data.get("parallax_layers", [])
        factors = [item["factor"] for item in layers]
        assert factors == sorted(factors)
        for item in layers:
            assert (folder / item["file"]).is_file()

        for occ in data["occluders"]:
            assert (folder / occ["file"]).is_file()
            assert isinstance(occ["base_y"], int)
            assert occ["base_y"] > data["lanes"]["near"]
            pos = occ["pos"]
            assert pos[1] + occ["size"][1] == occ["base_y"]

        shelters = data["shelter_rects"]
        assert shelters and all(len(rect) == 4 and rect[2] > 0 and rect[3] > 0 for rect in shelters)
        lights = data["point_lights"]
        assert lights
        for light in lights:
            assert isinstance(light["x"], int) and isinstance(light["y"], int)
            assert light["radius"] > 0
            assert str(light["color"]).startswith("#")

        assert data["wet_ground"] is (scene_id in MING)
        kinds = {item.get("kind") for item in data["ambient"]}
        if scene_id in MING:
            assert "rain" in kinds
            assert data["era"] == "ming_1644" and data["world"] == "ming"
        else:
            assert {"dust_haze", "embers"} <= kinds
            assert data["era"] == "post_apoc" and data["world"] == "apocalypse"

        anchor = data["iso_anchor"]
        assert anchor["map"] == ISO_MAP[scene_id]
        map_w, map_h = _iso_size(anchor["map"])
        ax, ay = anchor["iso_xy"]
        assert 0 <= ax < map_w and 0 <= ay < map_h
        assert data["landmarks"]
        for mark in data["landmarks"]:
            assert mark["iso_map"] == ISO_MAP[scene_id]
            mx, my = mark["iso_xy"]
            assert 0 <= mx < map_w and 0 <= my < map_h
            assert isinstance(mark["x"], int) and isinstance(mark["y"], int)

        report = qc_scene(folder)
        assert report["ok"], report["issues"]


def _light_distance(actor_x: int, actor_y: int, light: dict) -> float:
    cx = actor_x
    cy = actor_y - (FOOT[1] - CELL[1] // 2)
    hx = light["x"] - cx
    hy = light["y"] - cy
    return math.hypot(hx, hy * math.sqrt(0.35))


def _actor_x(frame: int, start: int, end: int) -> int:
    span = 2
    t = frame / span
    return int(round(start + (end - start) * t))


def _camera_x(actor_x: int, master_w: int = SCENE_SIZE[0]) -> int:
    return max(0, min(actor_x - VIEW[0] // 2, master_w - VIEW[0]))


def _chest_box(actor_x: int, actor_y: int) -> tuple[int, int, int, int]:
    foot_sx = actor_x - _camera_x(actor_x)
    foot_sy = actor_y - CAM_Y
    x0, y0, x1, y1 = CHEST
    return (
        foot_sx + (x0 - FOOT[0]),
        foot_sy + (y0 - FOOT[1]),
        foot_sx + (x1 - FOOT[0]),
        foot_sy + (y1 - FOOT[1]),
    )


def _median_rgb(image: Image.Image, box: tuple[int, int, int, int]) -> np.ndarray:
    x0, y0, x1, y1 = box
    pix = np.asarray(image.convert("RGB"), dtype=np.int16)[y0:y1, x0:x1]
    return np.median(pix.reshape(-1, 3), axis=0)


def _luma_warmth(rgb: np.ndarray) -> tuple[float, float]:
    luma = float(0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2])
    return luma, float(rgb[0] - rgb[2])


def _patch_mean(image: Image.Image, box: tuple[int, int, int, int]) -> np.ndarray:
    x0, y0, x1, y1 = box
    return np.asarray(image.convert("RGB"), dtype=np.float32)[y0:y1, x0:x1].mean(axis=(0, 1))


def _write_stage(path: Path, start_x: int, end_x: int, actor_y: int) -> None:
    library = Path(os.path.relpath((ROOT / "library"), path.parent)).as_posix()
    stage = {
        "renderer": "godot_pixel",
        "schema_version": 2,
        "fps": 24,
        "total_frames": 3,
        "library": library,
        "cast": {"lin": {"char_id": "ming_soldier"}},
        "props": {},
        "shots": [{
            "id": "S001",
            "start_frame": 0,
            "end_frame": 3,
            "scene_id": "ming_city_wall_rain",
            "closeup_plate": "missing_stage7_plate",
            "camera": {
                "landscape": {"zoom": 1, "x": 0, "y": CAM_Y, "follow": "lin"},
                "portrait": {"zoom": 1, "x": 0, "y": 0, "follow": "lin"},
            },
            "actors": [{
                "id": "lin",
                "tracks": [{
                    "start_frame": 0,
                    "end_frame": 3,
                    # Idle holds one sprite for all three frames, so the chest colours differ
                    # only by lighting. Walk now changes sprite every frame.
                    "action": "idle",
                    "facing": 1,
                    "dir": "front",
                    "from": [start_x, actor_y],
                    "to": [end_x, actor_y],
                }],
            }],
            "props": [],
            "events": [],
        }],
        "captions": [],
    }
    path.write_text(json.dumps(stage, ensure_ascii=False, indent=2), encoding="utf-8")


def test_lantern_walk_shading_occlusion_and_wet_reflection(tmp_path):
    data, folder = _load("ming_city_wall_rain")
    lantern = next(light for light in data["point_lights"] if light["id"] == "gate_lantern")
    occ = data["occluders"][0]
    actor_y = int(data["lanes"]["mid"])
    end_x = int(occ["pos"][0] + occ["size"][0] // 2)
    start_x = int(2 * lantern["x"] - end_x)
    assert data["walk_x"][0] <= start_x < end_x <= data["walk_x"][1]
    assert occ["base_y"] > actor_y

    positions = [_actor_x(frame, start_x, end_x) for frame in range(3)]
    assert positions[1] == lantern["x"]
    assert _light_distance(positions[0], actor_y, lantern) > lantern["radius"]
    assert _light_distance(positions[1], actor_y, lantern) < lantern["radius"]
    for light in data["point_lights"]:
        assert _light_distance(positions[0], actor_y, light) >= light["radius"]

    chest_world_x0 = end_x + (CHEST[0] - FOOT[0])
    chest_world_x1 = end_x + (CHEST[2] - FOOT[0])
    chest_world_y0 = actor_y + (CHEST[1] - FOOT[1])
    chest_world_y1 = actor_y + (CHEST[3] - FOOT[1])
    px, py = occ["pos"]
    pw, ph = occ["size"]
    assert px <= chest_world_x0 and chest_world_x1 <= px + pw
    assert py <= chest_world_y0 and chest_world_y1 <= py + ph
    pillar = Image.open(folder / occ["file"]).convert("RGBA")
    sample_x = (chest_world_x0 + chest_world_x1) // 2 - px
    sample_y = (chest_world_y0 + chest_world_y1) // 2 - py
    pillar_rgb = np.array(pillar.getpixel((sample_x, sample_y))[:3], dtype=np.float32)
    assert pillar.getpixel((sample_x, sample_y))[3] == 255

    stage_dir = ROOT / "output" / "stage7" / "m2" / "_lantern_run"
    stage_dir.mkdir(parents=True, exist_ok=True)
    stage_file = stage_dir / "stage.json"
    _write_stage(stage_file, start_x, end_x, actor_y)
    work = tmp_path / "player"
    work.mkdir()
    make_project_v2(work, *VIEW)
    (work / "runtime.txt").write_text(stage_file.resolve().as_posix(), encoding="utf-8")
    command = [
        find_godot(), "--path", str(work), "--audio-driver", "Dummy",
        "--write-movie", str(work / "frame.png"), "--fixed-fps", "24", "--quit-after", "3",
    ]
    if sys.platform == "win32":
        command += ["--rendering-driver", "opengl3_angle"]
    command += ["--", "landscape", stage_file.resolve().as_posix()]
    result = subprocess.run(
        command, check=False, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240,
    )
    output = (result.stdout or "") + "\n" + (result.stderr or "")
    frames = sorted(path for path in work.glob("frame*.png") if path.stem != "frame")
    if frames:
        images = [Image.open(path).convert("RGB") for path in frames]
        gap = 4
        strip = Image.new("RGB", (VIEW[0] * len(images) + gap * (len(images) - 1), VIEW[1] + 14), (12, 14, 18))
        draw = ImageDraw.Draw(strip)
        labels = ("away", "lantern", "pillar")
        for index, image in enumerate(images):
            x = index * (VIEW[0] + gap)
            strip.paste(image, (x, 14))
            draw.text((x + 4, 1), labels[index] if index < len(labels) else str(index), fill=(250, 224, 164))
        VERIFY.parent.mkdir(parents=True, exist_ok=True)
        strip.save(VERIFY)

    assert result.returncode == 0 and "SCRIPT ERROR" not in output, output[-4000:]
    assert len(frames) == 3, output[-2000:]
    images = [Image.open(path).convert("RGB") for path in frames]
    assert all(image.size == VIEW for image in images)

    stats = []
    for frame, actor_x in enumerate(positions):
        rgb = _median_rgb(images[frame], _chest_box(actor_x, actor_y))
        stats.append((*_luma_warmth(rgb), rgb))
    (luma0, warm0, rgb0), (luma1, warm1, _rgb1), (_luma2, _warm2, rgb2) = stats
    assert luma1 > luma0 + 8, stats
    assert warm1 > warm0 + 6, stats
    assert float(np.abs(rgb2 - pillar_rgb).mean()) < 8, (rgb2, pillar_rgb)
    assert float(np.abs(rgb0 - pillar_rgb).mean()) > 15, (rgb0, pillar_rgb)

    foot_sx = positions[1] - _camera_x(positions[1])
    foot_sy = actor_y - CAM_Y
    under = _patch_mean(images[1], (foot_sx - 8, foot_sy + 4, foot_sx + 8, foot_sy + 12))
    # The same ground patch one frame earlier, when the actor stood 150 px away. The plate
    # ground is textured, so a neighbouring patch says nothing about the reflection.
    bare_sx = positions[1] - _camera_x(positions[0])
    bare = _patch_mean(images[0], (bare_sx - 8, foot_sy + 4, bare_sx + 8, foot_sy + 12))
    assert float(np.abs(under - bare).mean()) > 4, (under, bare)
