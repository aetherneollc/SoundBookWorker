"""Build and render the multi-vehicle & multi-angle OutRun-style FPV sample (Landscape ONLY, Stage 5)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from PIL import Image

from render_night_stop import find_ffmpeg, find_godot
from render_pixel_story import FPS, render

ROOT = Path(__file__).resolve().parent
LIBRARY = ROOT / "library"
TARGET = ROOT / "output" / "stage5-drive-sample"

# 33.5s = 804 frames @ 24fps. Each car shot is one 180-frame lane cycle
# (outer +5.25m -> inner +1.75m -> outer), so the pass lines up with audio.
# 0..180:    jdm_coupe car_fpv urban_night — photo wheel ±10°, twin red dials, 3 clear windows, wipers
# 180..360:  offroad_suv car_fpv desert_day — photo wheel ±10°, native dials, 3 clear windows, van pass
# 360..504:  sport_moto moto_chase urban_night — symmetric rear bike grounded in the right lane
# 504..624:  sport_moto moto_fpv urban_night — speed digits in the original screen slot
# 624..744:  cruiser_moto moto_fpv desert_day — twin chrome gauges above the bars, plain tank cap
# 744..804:  moto_rider exterior pass on urban_konbini_night
JDM_END = 180
SUV_END = 360
CHASE_END = 504
SPORT_END = 624
CRUISER_END = 744
TOTAL = 804


def _ms(frame: int) -> int:
    return round(frame * 1000 / FPS)


def _make_fpv_scene(scenes_dir: Path, sid: str, vehicle_id: str, mode: str, road_env: str, speed: float, cockpit: bool) -> None:
    meta = json.loads((LIBRARY / "vehicles" / vehicle_id / "vehicle.json").read_text(encoding="utf-8"))
    # drive_fpv.gd draws the horizon at vy+horizon_y, then clamps it to 24..140
    # inside the 180px window. Cruiser photos can measure a vanishing point above that.
    horizon = max(24, min(int(meta["horizon_y"]), 140))
    sdir = scenes_dir / sid
    sdir.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (320, 320), (15, 22, 38, 255)).save(sdir / "bg.png")
    (sdir / "scene.json").write_text(json.dumps({
        "schema_version": 1,
        "scene_id": sid,
        "size": [320, 320],
        "layers": [{"file": "bg.png", "z": "back"}],
        "occluders": [],
        "states": {},
        "ambient": [],
        "drive_fpv": {
            "horizon": horizon,
            "speed": speed,
            "cockpit": cockpit,
            "mode": mode,
            "vehicle_id": vehicle_id,
            "road_env": road_env,
            "theme": "desert" if road_env == "desert_day" else "urban",
        },
    }, indent=2) + "\n", encoding="utf-8")


def build_stage() -> Path:
    TARGET.mkdir(parents=True, exist_ok=True)
    lib_dir = TARGET / "pixel_library"
    if lib_dir.exists():
        shutil.rmtree(lib_dir)
    (lib_dir / "fonts").mkdir(parents=True, exist_ok=True)
    (lib_dir / "props").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(LIBRARY / "fonts" / "default.ttf", lib_dir / "fonts" / "default.ttf")
    shutil.copytree(LIBRARY / "scenes" / "urban_konbini_night", lib_dir / "scenes" / "urban_konbini_night")
    shutil.copytree(LIBRARY / "characters" / "moto_rider", lib_dir / "characters" / "moto_rider")
    if (LIBRARY / "vehicles").is_dir():
        shutil.copytree(LIBRARY / "vehicles", lib_dir / "vehicles")
    (lib_dir / "sfx").mkdir(parents=True, exist_ok=True)
    for wav in (
        "bgm_cyber_night.wav", "jdm_turbo_loop.wav", "suv_v8_loop.wav", "moto_sport_loop.wav",
        "moto_cruiser_loop.wav", "wiper_loop.wav", "blinker_tick.wav",
        "tire_screech.wav", "rain_loop.wav",
    ):
        shutil.copyfile(LIBRARY / "sfx" / wav, lib_dir / "sfx" / wav)

    scenes_dir = lib_dir / "scenes"
    _make_fpv_scene(scenes_dir, "drive_jdm_night", "jdm_coupe", "car_fpv", "urban_night", 8.5, True)
    _make_fpv_scene(scenes_dir, "drive_suv_desert", "offroad_suv", "car_fpv", "desert_day", 9.0, True)
    _make_fpv_scene(scenes_dir, "drive_moto_chase", "sport_moto", "moto_chase", "urban_night", 10.5, False)
    _make_fpv_scene(scenes_dir, "drive_moto_fpv", "sport_moto", "moto_fpv", "urban_night", 11.5, True)
    _make_fpv_scene(scenes_dir, "drive_cruiser_fpv", "cruiser_moto", "moto_fpv", "desert_day", 10.0, True)

    cam = {"landscape": {"zoom": 1, "x": 0, "y": 120}, "portrait": {"zoom": 1, "x": 70, "y": 0}}
    stage = {
        "renderer": "godot_pixel",
        "schema_version": 2,
        "fps": FPS,
        "total_frames": TOTAL,
        "library": "pixel_library",
        "cast": {"driver": {"char_id": "moto_rider"}},
        "props": {},
        "shots": [
            {
                "id": "jdm_fpv_overtake",
                "start_frame": 0,
                "end_frame": JDM_END,
                "scene_id": "drive_jdm_night",
                "scene_state": {},
                "camera": cam,
                "actors": [],
                "props": [],
                "events": [
                    {"frame": 12, "op": "card", "kind": "title", "title": "夜雨狂飙 · JDM 跑车", "text": "原车方向盘 ±10° · 双圆红表 · 三窗全透 · 雨刮", "frames": 48},
                ],
            },
            {
                "id": "suv_fpv_desert",
                "start_frame": JDM_END,
                "end_frame": SUV_END,
                "scene_id": "drive_suv_desert",
                "scene_state": {},
                "camera": cam,
                "actors": [],
                "props": [],
                "events": [
                    {"frame": JDM_END + 8, "op": "card", "kind": "title", "title": "荒漠突围 · 越野 SUV", "text": "原车方向盘 ±10° · 原车表针 · 三窗全透", "frames": 48},
                ],
            },
            {
                "id": "moto_chase_night",
                "start_frame": SUV_END,
                "end_frame": CHASE_END,
                "scene_id": "drive_moto_chase",
                "scene_state": {},
                "camera": cam,
                "actors": [],
                "props": [],
                "events": [],
            },
            {
                "id": "moto_fpv_lean",
                "start_frame": CHASE_END,
                "end_frame": SPORT_END,
                "scene_id": "drive_moto_fpv",
                "scene_state": {},
                "camera": cam,
                "actors": [],
                "props": [],
                "events": [],
            },
            {
                "id": "cruiser_fpv_desert",
                "start_frame": SPORT_END,
                "end_frame": CRUISER_END,
                "scene_id": "drive_cruiser_fpv",
                "scene_state": {},
                "camera": cam,
                "actors": [],
                "props": [],
                "events": [],
            },
            {
                "id": "cut_exterior_pass",
                "start_frame": CRUISER_END,
                "end_frame": TOTAL,
                "scene_id": "urban_konbini_night",
                "scene_state": {},
                "camera": {"landscape": {"zoom": 1, "x": 80, "y": 140, "follow": "driver"}, "portrait": {"zoom": 1, "x": 70, "y": 0}},
                "actors": [
                    {
                        "id": "driver",
                        "tracks": [
                            {"start_frame": CRUISER_END, "end_frame": TOTAL, "action": "ride", "dir": "side", "facing": 1, "from": [60, 298], "to": [420, 298]},
                        ],
                    }
                ],
                "props": [],
                "events": [
                    {"frame": CRUISER_END, "op": "effect", "kind": "speed_lines", "frames": 60, "facing": 1},
                ],
            },
        ],
        "captions": [
            {"start_frame": 64, "end_frame": 168, "text": "靠右外道打灯切进内道，原车方向盘与双圆红表随转向联动。"},
            {"start_frame": 244, "end_frame": 348, "text": "荒漠右车道打灯超越慢行厢车，原车方向盘与表针同步转动。"},
            {"start_frame": SUV_END + 12, "end_frame": CHASE_END - 12, "text": "正后方追尾：对称重机压在右车道，由外道 +5.25 米切进内道 +1.75 米。"},
            {"start_frame": CHASE_END + 12, "end_frame": SPORT_END - 12, "text": "仿赛第一人称：速度数字直接跳在原车屏幕的数字槽里。"},
            {"start_frame": SPORT_END + 12, "end_frame": CRUISER_END - 12, "text": "巡航重机第一人称：车把上方两块原车镀铬机械表的指针随车速摆动。"},
            {"start_frame": CRUISER_END + 8, "end_frame": TOTAL - 6, "text": "便利店夜路外景：机车贴地掠过湿沥青。"},
        ],
        "audio_tracks": [
            {"file": "pixel_library/sfx/bgm_cyber_night.wav", "start_ms": 0, "volume": 0.28, "loop": True},
            {"file": "pixel_library/sfx/rain_loop.wav", "start_ms": 0, "end_ms": _ms(JDM_END), "volume": 0.30, "loop": True},
            {"file": "pixel_library/sfx/jdm_turbo_loop.wav", "start_ms": 0, "end_ms": _ms(JDM_END), "volume": 0.62, "loop": True},
            {"file": "pixel_library/sfx/wiper_loop.wav", "start_ms": 0, "end_ms": _ms(JDM_END), "volume": 0.34, "loop": True},
            {"file": "pixel_library/sfx/blinker_tick.wav", "start_ms": _ms(32), "end_ms": _ms(68), "volume": 0.65, "loop": True},
            {"file": "pixel_library/sfx/tire_screech.wav", "start_ms": _ms(48), "volume": 0.55},
            {"file": "pixel_library/sfx/suv_v8_loop.wav", "start_ms": _ms(JDM_END), "end_ms": _ms(SUV_END), "volume": 0.62, "loop": True},
            {"file": "pixel_library/sfx/blinker_tick.wav", "start_ms": _ms(JDM_END + 32), "end_ms": _ms(JDM_END + 68), "volume": 0.65, "loop": True},
            {"file": "pixel_library/sfx/tire_screech.wav", "start_ms": _ms(JDM_END + 48), "volume": 0.55},
            {"file": "pixel_library/sfx/rain_loop.wav", "start_ms": _ms(SUV_END), "end_ms": _ms(SPORT_END), "volume": 0.30, "loop": True},
            {"file": "pixel_library/sfx/moto_sport_loop.wav", "start_ms": _ms(SUV_END), "end_ms": _ms(SPORT_END), "volume": 0.62, "loop": True},
            {"file": "pixel_library/sfx/tire_screech.wav", "start_ms": _ms(SUV_END + 48), "volume": 0.55},
            {"file": "pixel_library/sfx/moto_cruiser_loop.wav", "start_ms": _ms(SPORT_END), "end_ms": _ms(CRUISER_END), "volume": 0.65, "loop": True},
            {"file": "pixel_library/sfx/moto_sport_loop.wav", "start_ms": _ms(CRUISER_END), "end_ms": _ms(TOTAL), "volume": 0.62, "loop": True},
            {"file": "pixel_library/sfx/tire_screech.wav", "start_ms": _ms(CRUISER_END), "volume": 0.55},
            {"file": "pixel_library/sfx/rain_loop.wav", "start_ms": _ms(CRUISER_END), "end_ms": _ms(TOTAL), "volume": 0.28, "loop": True},
        ],
    }

    stage_path = TARGET / "stage.json"
    stage_path.write_text(json.dumps(stage, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return stage_path


if __name__ == "__main__":
    sp = build_stage()
    godot, ffmpeg = find_godot(), find_ffmpeg()
    render(sp, ROOT / "output" / "stage5_drive_fpv_landscape.mp4", "landscape", godot, ffmpeg, TARGET / "qc_landscape.json")
    print("Rendered Stage 5 landscape multi-vehicle sample!")
