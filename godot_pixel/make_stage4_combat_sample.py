"""Build and render the 15-second instant-on-sight causal Metal Slug combat sample (Stage 4)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from combat_choreo import compile_combat_beat
from qc.verify_combat_mechanics import verify_combat_stage
from render_night_stop import find_ffmpeg, find_godot
from render_pixel_story import FPS, render

ROOT = Path(__file__).resolve().parent
LIBRARY = ROOT / "library"
TARGET = ROOT / "output" / "stage4-combat-sample"
OUT_MP4 = ROOT / "output" / "stage4_combat_juice.mp4"


def _copy_library_subset(dst_lib: Path, scenes: list[str], chars: list[str], props: list[str], sfx: list[str]) -> None:
    if dst_lib.exists():
        shutil.rmtree(dst_lib)
    (dst_lib / "fonts").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(LIBRARY / "fonts" / "default.ttf", dst_lib / "fonts" / "default.ttf")
    for s in scenes:
        shutil.copytree(LIBRARY / "scenes" / s, dst_lib / "scenes" / s)
    for c in chars:
        shutil.copytree(LIBRARY / "characters" / c, dst_lib / "characters" / c)
    for p in props:
        shutil.copytree(LIBRARY / "props" / p, dst_lib / "props" / p)
    (dst_lib / "sfx").mkdir(parents=True, exist_ok=True)
    for w in sfx:
        shutil.copyfile(LIBRARY / "sfx" / w, dst_lib / "sfx" / w)


def build_stage() -> Path:
    TARGET.mkdir(parents=True, exist_ok=True)
    lib_dir = TARGET / "pixel_library"
    _copy_library_subset(
        lib_dir,
        scenes=["apoc_ruined_street"],
        chars=["apoc_survivor", "apoc_raider"],
        props=["assault_rifle", "explosive_barrel", "explosion_pack"],
        sfx=["rifle_burst.wav", "gunshot_heavy.wav", "hit_impact.wav", "explosion_big.wav", "wind_ambience.wav"],
    )

    # Shot 2 (frames 36..216): open fire IMMEDIATELY at frame_offset=3 on sight!
    beat2 = {
        "actors": [
            {"id": "hero", "char_id": "apoc_survivor", "x": 216, "y": 296, "facing": 1, "action": "aim"},
            {"id": "raider", "char_id": "apoc_raider", "x": 364, "y": 296, "facing": -1, "action": "aim"},
        ],
        "props": [
            {"id": "rifle", "holder": "hero", "state": "default"},
            {"id": "enemy_rifle", "holder": "raider", "state": "default"},
            {"id": "barrel", "at": [340, 296], "state": "default"},
        ],
        "attacks": [
            {"frame_offset": 3, "attacker": "raider", "target": "hero", "weapon": "enemy_rifle", "has_fire_state": True, "shots": 2, "interval": 6, "kill": False, "sfx": "gunshot_heavy.wav"},
            {"frame_offset": 24, "attacker": "hero", "target": "raider", "weapon": "rifle", "has_fire_state": True, "shots": 3, "interval": 6, "kill": True, "barrel": "barrel", "sfx": "rifle_burst.wav"},
        ],
    }
    actors2, props2, events2, sfx2 = compile_combat_beat(beat2, 36, 216, {})

    audio_tracks = [{"file": "pixel_library/sfx/wind_ambience.wav", "start_ms": 0, "volume": 0.40, "loop": True}]
    for s in sfx2:
        audio_tracks.append({
            "file": f"pixel_library/sfx/{s['file']}",
            "start_ms": round((36 + int(s["offset"])) * 1000 / FPS),
            "volume": s["volume"],
        })

    # run stride_px=6, fps=14 -> 84 px/sec; 36 frames (1.5s) = 126px (90 -> 216)
    stage = {
        "renderer": "godot_pixel",
        "schema_version": 2,
        "fps": FPS,
        "total_frames": 336,
        "library": "pixel_library",
        "cast": {
            "hero": {"char_id": "apoc_survivor"},
            "raider": {"char_id": "apoc_raider"},
        },
        "props": {
            "rifle": {"prop_id": "assault_rifle"},
            "enemy_rifle": {"prop_id": "assault_rifle"},
            "barrel": {"prop_id": "explosive_barrel"},
        },
        "shots": [
            {
                "id": "shot_01_run_in",
                "start_frame": 0,
                "end_frame": 36,
                "scene_id": "apoc_ruined_street",
                "scene_state": {},
                "camera": {
                    "landscape": {"zoom": 1, "x": 0, "y": 140, "follow": "hero", "follow_from": [140, 296]},
                    "portrait": {"zoom": 1, "x": 40, "y": 0, "follow": "hero"},
                },
                "actors": [
                    {
                        "id": "hero",
                        "tracks": [
                            {"start_frame": 0, "end_frame": 36, "action": "run", "dir": "side", "facing": 1, "from": [90, 296], "to": [216, 296]},
                        ],
                    },
                    {
                        "id": "raider",
                        "tracks": [
                            {"start_frame": 0, "end_frame": 36, "action": "aim", "dir": "side", "facing": -1, "from": [364, 296], "to": [364, 296]},
                        ],
                    },
                ],
                "props": [
                    {"id": "rifle", "holder": "hero", "state": "default"},
                    {"id": "enemy_rifle", "holder": "raider", "state": "default"},
                    {"id": "barrel", "at": [340, 296], "state": "default"},
                ],
                "events": [
                    {"frame": 2, "op": "effect", "kind": "speed_lines", "frames": 30, "facing": 1},
                ],
            },
            {
                "id": "shot_02_firefight",
                "start_frame": 36,
                "end_frame": 216,
                "scene_id": "apoc_ruined_street",
                "scene_state": {},
                "camera": {
                    "landscape": {"zoom": 1, "x": 130, "y": 140},
                    "portrait": {"zoom": 1, "x": 200, "y": 0},
                },
                "actors": actors2,
                "props": props2,
                "events": events2,
            },
            {
                "id": "shot_03_aftermath",
                "start_frame": 216,
                "end_frame": 336,
                "scene_id": "apoc_ruined_street",
                "scene_state": {},
                "camera": {
                    "landscape": {"zoom": 1, "x": 130, "y": 140},
                    "portrait": {"zoom": 1, "x": 200, "y": 0},
                },
                "actors": [
                    {
                        "id": "hero",
                        "tracks": [
                            {"start_frame": 216, "end_frame": 288, "action": "walk", "dir": "side", "facing": 1, "from": [207, 296], "to": [327, 296]},
                            {"start_frame": 288, "end_frame": 336, "action": "idle", "dir": "side", "facing": 1, "from": [327, 296], "to": [327, 296]},
                        ],
                    },
                    {
                        "id": "raider",
                        "tracks": [
                            {"start_frame": 216, "end_frame": 336, "action": "die", "dir": "side", "facing": -1, "from": [383, 296], "to": [383, 296]},
                        ],
                    },
                ],
                "props": [
                    {"id": "rifle", "holder": "hero", "state": "default"},
                    {"id": "barrel", "at": [340, 296], "state": "wrecked"},
                ],
                "events": [
                    {"frame": 266, "op": "card", "kind": "title", "title": "废墟清除", "text": "弹壳落地，巷道清空", "frames": 60},
                ],
            },
        ],
        "captions": [
            {"start_frame": 6, "end_frame": 35, "text": "前方废墟遭遇持枪掠夺者！"},
            {"start_frame": 38, "end_frame": 160, "text": "见面交火！击穿油桶反杀！"},
            {"start_frame": 224, "end_frame": 316, "text": "威胁肃清，继续推进。"},
        ],
        "audio_tracks": audio_tracks,
    }

    stage_path = TARGET / "stage.json"
    stage_path.write_text(json.dumps(stage, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    check = verify_combat_stage(stage, TARGET)
    assert check["ok"], f"Combat mechanical check failed: {check['issues']}"
    return stage_path


if __name__ == "__main__":
    sp = build_stage()
    render(sp, OUT_MP4, "landscape", find_godot(), find_ffmpeg(), TARGET / "qc.json")
    print(f"Rendered {OUT_MP4}")
