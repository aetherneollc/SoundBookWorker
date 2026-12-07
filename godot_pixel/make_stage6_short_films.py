"""Generate, render, and mechanically verify both 60-75s short films (Landscape ONLY)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from qc.auto_qc import audit_stage_bundle
from render_night_stop import find_ffmpeg, find_godot
from render_pixel_story import render
from story_grammar import compile_story

ROOT = Path(__file__).resolve().parent


def _ming_brazier_entry() -> dict | None:
    folder = ROOT / "library" / "props" / "ming_fire_brazier"
    if not folder.is_dir():
        return None
    return {"id": "brazier", "prop_id": "ming_fire_brazier", "at": [322, 298], "state": "default"}


def ming_story_spec() -> dict:
    spec = {
        "theme_id": "ming",
        "cast": {
            "hero": {"char_id": "ming_soldier"},
            "raider": {"char_id": "qing_bannerman"},
        },
        "props": {
            "saber": {"prop_id": "ming_saber"},
            "enemy_gun": {"prop_id": "matchlock_gun"},
        },
        "beats": [
            {
                "shot_type": "establish_wide",
                "duration_s": 5.5,
                "scene_id": "ming_river_dock",
                "actors": [{"id": "hero", "char_id": "ming_soldier", "x": 120, "action": "idle", "facing": 1}],
                "props": [{"id": "saber", "prop_id": "ming_saber", "holder": "hero", "state": "default"}],
                "card": {"kind": "title", "title": "南明旧事 · 孤城夜战", "text": "崇祯十七年冬 · 寒江夜雨", "frames": 66},
                "caption": "夜雨锁江渡，烽烟已逼近城门。",
            },
            {
                "shot_type": "iso_vista",
                "duration_s": 4.5,
                "scene_id": "iso_ming_walled_city",
                "pan_from": [40, 20],
                "pan_to": [280, 140],
                "actors": [],
                "props": [],
                "sfx": [{"file": "artillery_boom.wav", "offset": 14, "volume": 0.74}],
                "caption": "俯瞰孤城四隅，护城河外战火连绵，城头炮声回响。",
            },
            {
                "shot_type": "standoff_dialogue",
                "duration_s": 5.5,
                "scene_id": "ming_street_night",
                "actors": [
                    {"id": "hero", "char_id": "ming_soldier", "x": 140, "action": "walk", "facing": 1},
                    {"id": "raider", "char_id": "qing_bannerman", "x": 360, "action": "aim_rifle", "facing": -1},
                ],
                "props": [
                    {"id": "saber", "prop_id": "ming_saber", "holder": "hero", "state": "default"},
                    {"id": "enemy_gun", "prop_id": "matchlock_gun", "holder": "raider", "state": "default"},
                ],
                "caption": "雨巷灯影摇曳，镶黄旗清军甲兵持鸟铳拦路。",
            },
            {
                "shot_type": "closeup_focus",
                "duration_s": 2.5,
                "scene_id": "ming_city_wall_rain",
                "actors": [
                    {"id": "hero", "char_id": "ming_soldier", "x": 180, "action": "aim", "facing": 1},
                ],
                "props": [{"id": "saber", "prop_id": "ming_saber", "holder": "hero", "state": "default"}],
                "caption": "“城在人在，大明寸土不让！”",
            },
            {
                "shot_type": "side_scroll_combat",
                "duration_s": 3.5,
                "scene_id": "ming_city_wall_rain",
                "actors": [
                    {"id": "hero", "char_id": "ming_soldier", "x": 220, "facing": 1, "action": "aim"},
                    {"id": "raider", "char_id": "qing_bannerman", "x": 340, "facing": -1, "action": "aim_rifle"},
                ],
                "props": [
                    {"id": "saber", "prop_id": "ming_saber", "holder": "hero", "state": "default"},
                    {"id": "enemy_gun", "prop_id": "matchlock_gun", "holder": "raider", "state": "default"},
                ],
                "attacks": [
                    {"frame_offset": 3, "kind": "gun", "attacker": "raider", "target": "hero", "weapon": "enemy_gun", "shots": 1, "kill": False, "sfx": "gunshot_heavy.wav"},
                    {"frame_offset": 28, "kind": "melee", "attacker": "hero", "target": "raider", "weapon": "saber", "kill": False, "sfx": "sword_slash.wav"},
                ],
                "caption": "清军鸟铳迎面先响，明军披甲顶着硝烟挥雁翎刀突进！",
            },
            {
                "shot_type": "melee_clash",
                "duration_s": 3.5,
                "scene_id": "ming_city_wall_rain",
                "actors": [
                    {"id": "hero", "char_id": "ming_soldier", "x": 286, "facing": 1, "action": "aim"},
                    {"id": "raider", "char_id": "qing_bannerman", "x": 336, "facing": -1, "action": "aim_rifle"},
                ],
                "props": [
                    {"id": "saber", "prop_id": "ming_saber", "holder": "hero", "state": "default"},
                    {"id": "enemy_gun", "prop_id": "matchlock_gun", "holder": "raider", "state": "default"},
                ],
                "attacks": [
                    {"frame_offset": 4, "kind": "gun", "attacker": "raider", "target": "hero", "weapon": "enemy_gun", "shots": 1, "kill": False, "sfx": "gunshot_heavy.wav"},
                    {"frame_offset": 24, "kind": "melee", "attacker": "hero", "target": "raider", "weapon": "saber", "kill": True, "sfx": "sword_slash.wav"},
                ],
                "caption": "寒光一闪斩破敌阵！清军前锋应声倒地！",
            },
            {
                "shot_type": "standoff_dialogue",
                "duration_s": 6.5,
                "scene_id": "ming_city_wall_rain",
                "actors": [{"id": "hero", "char_id": "ming_soldier", "x": 240, "action": "idle", "facing": 1}],
                "props": [
                    {"id": "saber", "prop_id": "ming_saber", "holder": "hero", "state": "default"},
                ],
                "caption": "雨势渐歇，残旗仍在城楼之上猎猎作响。",
            },
            {
                "shot_type": "establish_wide",
                "duration_s": 7.5,
                "scene_id": "ming_river_dock",
                "actors": [{"id": "hero", "char_id": "ming_soldier", "x": 140, "action": "walk", "facing": 1}],
                "props": [{"id": "saber", "prop_id": "ming_saber", "holder": "hero", "state": "default"}],
                "caption": "江面上战船的灯火还未熄灭。",
            },
            {
                "shot_type": "standoff_dialogue",
                "duration_s": 7.5,
                "scene_id": "ming_street_night",
                "actors": [{"id": "hero", "char_id": "ming_soldier", "x": 220, "action": "idle", "facing": 1}],
                "props": [{"id": "saber", "prop_id": "ming_saber", "holder": "hero", "state": "default"}],
                "caption": "明朝旧部收拾残甲，准备迎战黎明前的下一波攻势。",
            },
            {
                "shot_type": "establish_wide",
                "duration_s": 8.0,
                "scene_id": "ming_city_wall_rain",
                "actors": [{"id": "hero", "char_id": "ming_soldier", "x": 240, "action": "idle", "facing": 1}],
                "props": [{"id": "saber", "prop_id": "ming_saber", "holder": "hero", "state": "default"}],
                "card": {"kind": "title", "title": "孤城未破", "text": "南明旧事 · 第一章完", "frames": 84},
                "caption": "山河虽残，火种尚存。",
                "chapter_end": True,
            },
        ],
    }
    brazier = _ming_brazier_entry()
    if brazier:
        spec["props"]["brazier"] = {"prop_id": "ming_fire_brazier"}
        for beat in spec["beats"]:
            if beat.get("scene_id") == "ming_city_wall_rain" and beat.get("shot_type") in ("melee_clash", "standoff_dialogue"):
                beat.setdefault("props", []).append(dict(brazier))
    return spec


def apocalypse_story_spec() -> dict:
    return {
        "theme_id": "apocalypse",
        "cast": {
            "hero": {"char_id": "apoc_survivor"},
            "raider": {"char_id": "apoc_raider"},
            "biker": {"char_id": "moto_rider"},
        },
        "props": {
            "rifle": {"prop_id": "assault_rifle"},
            "enemy_rifle": {"prop_id": "assault_rifle"},
            "barrel": {"prop_id": "explosive_barrel"},
            "parked_moto": {"prop_id": "sport_moto"},
        },
        "beats": [
            {
                "shot_type": "establish_wide",
                "duration_s": 5.5,
                "scene_id": "apoc_highway_outpost",
                "actors": [{"id": "hero", "char_id": "apoc_survivor", "x": 110, "action": "idle", "facing": 1}],
                "props": [
                    {"id": "rifle", "prop_id": "assault_rifle", "holder": "hero", "state": "default"},
                    {"id": "parked_moto", "prop_id": "sport_moto", "at": [188, 298], "state": "default"},
                ],
                "card": {"kind": "title", "title": "末日生存 · 废墟突围", "text": "旧纪元第 412 天 · 废土高架", "frames": 66},
                "caption": "沙尘掠过荒原公路，幸存者抵达废弃加油站哨卡。",
            },
            {
                "shot_type": "iso_vista",
                "duration_s": 4.5,
                "scene_id": "iso_wasteland_stronghold",
                "pan_from": [40, 0],
                "pan_to": [280, 140],
                "actors": [],
                "props": [],
                "sfx": [{"file": "artillery_boom.wav", "offset": 16, "volume": 0.76}],
                "caption": "高空俯瞰废土据点：装甲车队正沿荒漠公路逼近外围防线！",
            },
            {
                "shot_type": "standoff_dialogue",
                "duration_s": 5.0,
                "scene_id": "apoc_ruined_street",
                "actors": [
                    {"id": "hero", "char_id": "apoc_survivor", "x": 130, "action": "walk", "facing": 1},
                    {"id": "raider", "char_id": "apoc_raider", "x": 366, "action": "aim_rifle", "facing": -1},
                ],
                "props": [
                    {"id": "rifle", "prop_id": "assault_rifle", "holder": "hero", "state": "default"},
                    {"id": "enemy_rifle", "prop_id": "assault_rifle", "holder": "raider", "state": "default"},
                    {"id": "barrel", "prop_id": "explosive_barrel", "at": [344, 296], "state": "default"},
                ],
                "caption": "废墟街角传来拉栓声，持枪掠夺者封死了出口。",
            },
            {
                "shot_type": "side_scroll_combat",
                "duration_s": 4.0,
                "scene_id": "apoc_ruined_street",
                "actors": [
                    {"id": "hero", "char_id": "apoc_survivor", "x": 216, "facing": 1, "action": "aim_rifle"},
                    {"id": "raider", "char_id": "apoc_raider", "x": 366, "facing": -1, "action": "aim_rifle"},
                ],
                "props": [
                    {"id": "rifle", "prop_id": "assault_rifle", "holder": "hero", "state": "default"},
                    {"id": "enemy_rifle", "prop_id": "assault_rifle", "holder": "raider", "state": "default"},
                    {"id": "barrel", "prop_id": "explosive_barrel", "at": [344, 296], "state": "default"},
                ],
                "attacks": [
                    {"frame_offset": 3, "kind": "gun", "attacker": "raider", "target": "hero", "weapon": "enemy_rifle", "has_fire_state": True, "shots": 2, "interval": 6, "kill": False, "sfx": "gunshot_heavy.wav"},
                    {"frame_offset": 24, "kind": "gun", "attacker": "hero", "target": "raider", "weapon": "rifle", "has_fire_state": True, "shots": 3, "interval": 6, "kill": True, "barrel": "barrel", "sfx": "rifle_burst.wav"},
                ],
                "caption": "见面开火！精准点射引爆路障油桶！",
            },
            {
                "shot_type": "standoff_dialogue",
                "duration_s": 4.0,
                "scene_id": "apoc_highway_outpost",
                "actors": [
                    {"id": "biker", "char_id": "moto_rider", "x": 60, "action": "ride", "facing": 1},
                ],
                "props": [],
                "sfx": [{"file": "engine_roar.wav", "offset": 6, "volume": 0.8}],
                "caption": "接应机车轰鸣疾驰而来，全速冲向公路出口。",
            },
            {
                "shot_type": "fpv_drive",
                "duration_s": 7.5,
                "drive_fpv": {"vehicle_id": "offroad_suv", "mode": "car_fpv", "road_env": "desert_day", "speed": 9.5},
                "sfx": [
                    {"file": "suv_v8_loop.wav", "offset": 0, "volume": 0.62, "loop": True},
                    {"file": "blinker_tick.wav", "offset": 48, "volume": 0.65, "end_offset": 72, "loop": True},
                    {"file": "tire_screech.wav", "offset": 72, "volume": 0.65},
                ],
                "caption": "密闭越野车驾驶室内全速突围！靠右打灯超越荒漠慢车！",
            },
            {
                "shot_type": "closeup_focus",
                "duration_s": 2.5,
                "scene_id": "urban_konbini_night",
                "actors": [
                    {"id": "biker", "char_id": "moto_rider", "x": 60, "action": "ride", "facing": 1},
                ],
                "props": [],
                "events": [{"offset": 0, "op": "effect", "kind": "speed_lines", "frames": 48, "facing": 1}],
                "sfx": [{"file": "moto_sport_loop.wav", "offset": 0, "volume": 0.56, "loop": True}],
                "caption": "冲过夜雨街角便利店，引擎声撕破寂静！",
            },
            {
                "shot_type": "moto_fpv",
                "duration_s": 4.5,
                "drive_fpv": {"vehicle_id": "sport_moto", "mode": "moto_fpv", "road_env": "desert_day", "speed": 11.0},
                "sfx": [{"file": "moto_sport_loop.wav", "offset": 0, "volume": 0.60, "loop": True}],
                "caption": "引擎嘶吼，废土公路在视野中急速铺开！",
            },
            {
                "shot_type": "moto_chase",
                "duration_s": 7.5,
                "drive_fpv": {"vehicle_id": "sport_moto", "mode": "moto_chase", "road_env": "desert_day", "speed": 11.5},
                "sfx": [{"file": "moto_sport_loop.wav", "offset": 0, "volume": 0.64, "loop": True}],
                "caption": "重机车正后方追击切弯，直扑安全区高架出口！",
            },
            {
                "shot_type": "establish_wide",
                "duration_s": 8.0,
                "scene_id": "apoc_highway_outpost",
                "actors": [{"id": "hero", "char_id": "apoc_survivor", "x": 220, "action": "idle", "facing": 1}],
                "props": [{"id": "rifle", "prop_id": "assault_rifle", "holder": "hero", "state": "default"}],
                "card": {"kind": "title", "title": "突围成功", "text": "末日生存 · 第一章完", "frames": 84},
                "caption": "只要引擎还在运转，故事就不会结束。",
                "chapter_end": True,
            },
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, default=ROOT / "output")
    parser.add_argument("--mode", choices=("production", "demo", "debug"), default="production")
    args = parser.parse_args()
    out_dir = args.out_dir
    godot, ffmpeg = find_godot(), find_ffmpeg()
    jobs = [
        ("ming_short", ming_story_spec(), out_dir / "stage6_ming_short.mp4"),
        ("apoc_short", apocalypse_story_spec(), out_dir / "stage6_apocalypse_short.mp4"),
    ]
    results = {}
    for name, spec, out_mp4 in jobs:
        stage_dir = out_dir / f"stage6-{name}"
        sp = compile_story(spec, stage_dir, mode=args.mode)
        qc_path = stage_dir / "qc.json"
        render(sp, out_mp4, "landscape", godot, ffmpeg, qc_path, output_mode=args.mode)
        report = audit_stage_bundle(stage_dir, out_mp4.with_suffix(".keyframes.jpg"), qc_path, threshold=7.5, run_vision=False)
        results[name] = report
        assert not report["asset_issues"] and report["decode_ok"], f"Asset/combat check failed for {name}: {report}"
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
