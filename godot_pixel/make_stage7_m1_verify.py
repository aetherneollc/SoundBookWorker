#!/usr/bin/env python3
"""Compile the Stage 7 M1 verification stories: Ming 26s and Apocalypse 28s.

--compile-only is the default. Pass --render to also write landscape MP4s.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from story_grammar import compile_story

ROOT = Path(__file__).resolve().parent
MING_FRAMES = 624
APOC_FRAMES = 672


def ming_26s_spec() -> dict:
    """4s establish, 6s rain probe, 3s eyes, 7s parry/slash, 6s wounded exit."""
    return {
        "theme_id": "ming",
        "strict_director": True,
        "include_credits": False,
        "cast": {
            "hero": {"char_id": "ming_soldier"},
            "raider": {"char_id": "qing_bannerman"},
        },
        "props": {
            "saber": {"prop_id": "ming_saber"},
            "brazier": {"prop_id": "ming_fire_brazier"},
            "barricade": {"prop_id": "ming_wooden_barricade"},
        },
        "beats": [
            {
                "shot_type": "establish_wide",
                "narrative_role": "establish_space",
                "duration_s": 4.0,
                "scene_id": "ming_river_dock",
                "actors": [{"id": "hero", "char_id": "ming_soldier", "x": 120, "action": "idle", "facing": 1}],
                "props": [{"id": "saber", "prop_id": "ming_saber", "holder": "hero", "state": "default"}],
                "caption": "寒雨锁住渡口，孤城的轮廓压在江面上。",
            },
            {
                "shot_type": "standoff_dialogue",
                "narrative_role": "tension_probe",
                "duration_s": 6.0,
                "scene_id": "ming_street_night",
                "actors": [{"id": "hero", "char_id": "ming_soldier", "x": 150, "action": "probe_step", "facing": 1}],
                "props": [
                    {"id": "saber", "prop_id": "ming_saber", "holder": "hero", "state": "default"},
                    {"id": "brazier", "prop_id": "ming_fire_brazier", "at": [250, 296], "state": "default", "exact_y": True},
                    {"id": "barricade", "prop_id": "ming_wooden_barricade", "at": [320, 296], "state": "default", "exact_y": True},
                ],
                "caption": "雨巷里火盆未灭，木拒马挡住了唯一的退路。",
            },
            {
                "shot_type": "closeup_plate",
                "narrative_role": "reaction_closeup",
                "duration_s": 3.0,
                "scene_id": "ming_street_night",
                "closeup_plate": "ming_soldier_eyes",
                "actors": [],
                "props": [],
                "caption": "火光里，那双眼睛先看见了城头的人影。",
            },
            {
                "shot_type": "side_scroll_combat",
                "narrative_role": "action_exchange",
                "duration_s": 7.0,
                "scene_id": "ming_city_wall_rain",
                "actors": [
                    {
                        "id": "hero",
                        "char_id": "ming_soldier",
                        "x": 220,
                        "y": 298,
                        "facing": 1,
                        "segments": [
                            {"action": "parry", "portion": 0.45},
                            {"action": "slash", "portion": 0.55},
                        ],
                    },
                    {
                        "id": "raider",
                        "char_id": "qing_bannerman",
                        "x": 300,
                        "y": 298,
                        "facing": -1,
                        "segments": [
                            {"action": "slash", "portion": 0.4},
                            {"action": "hit", "portion": 0.6},
                        ],
                    },
                ],
                "props": [{"id": "saber", "prop_id": "ming_saber", "holder": "hero", "state": "default"}],
                "events": [
                    {"offset": 48, "op": "effect", "kind": "parry_sparks", "frames": 6, "actor": "hero"},
                    {"offset": 96, "op": "effect", "kind": "hit_sparks", "frames": 6, "actor": "hero", "step": "hit"},
                    {"offset": 110, "op": "effect", "kind": "slash_arc", "frames": 8, "actor": "hero", "facing": 1},
                ],
                "caption": "刀锋撞上城垛，他格开后再反斩回去。",
            },
            {
                "shot_type": "establish_wide",
                "narrative_role": "aftermath_payoff",
                "duration_s": 6.0,
                "scene_id": "ming_city_wall_rain",
                "chapter_end": True,
                "actors": [{"id": "hero", "char_id": "ming_soldier", "action": "walk", "facing": 1}],
                "props": [{"id": "saber", "prop_id": "ming_saber", "holder": "hero", "state": "default"}],
                "card": {"kind": "title", "title": "城头未破", "text": "第一章完", "frames": 72},
                "caption": "伤还在，人已经离开这段城墙。",
            },
        ],
    }


def apoc_28s_spec() -> dict:
    """5s outpost, 7s alert plus SUV enter, 8s desert drive, 8s exit with the same rifle."""
    return {
        "theme_id": "apocalypse",
        "strict_director": True,
        "include_credits": False,
        "cast": {
            "hero": {"char_id": "apoc_survivor"},
            "raider": {"char_id": "apoc_raider"},
        },
        "props": {
            "rifle": {"prop_id": "assault_rifle"},
            "enemy_rifle": {"prop_id": "assault_rifle"},
            "suv": {"prop_id": "offroad_suv_side"},
        },
        "beats": [
            {
                "shot_type": "establish_wide",
                "narrative_role": "establish_space",
                "duration_s": 5.0,
                "scene_id": "apoc_highway_outpost",
                "actors": [{"id": "hero", "char_id": "apoc_survivor", "x": 70, "y": 298, "action": "idle", "facing": 1}],
                "props": [
                    {"id": "rifle", "prop_id": "assault_rifle", "holder": "hero", "state": "default"},
                    {"id": "suv", "prop_id": "offroad_suv_side", "at": [210, 298], "state": "default", "exact_y": True},
                ],
                "caption": "哨站外停着同一辆越野车，步枪还背在他身上。",
            },
            {
                "shot_type": "side_scroll_combat",
                "narrative_role": "vehicle_transition",
                "duration_s": 7.0,
                "scene_id": "apoc_highway_outpost",
                "vehicle_enter": {
                    "actor_id": "hero",
                    "vehicle_id": "suv",
                    "vehicle_prop_id": "suv",
                    "asset_id": "offroad_suv_side",
                    "actor_x": 40,
                    "door_x": 140,
                    "vehicle_x": 210,
                    "ground_y": 298,
                },
                "actors": [
                    {"id": "hero", "char_id": "apoc_survivor", "x": 40, "y": 298, "facing": 1, "action": "walk"},
                    {
                        "id": "raider",
                        "char_id": "apoc_raider",
                        "x": 420,
                        "y": 268,
                        "facing": -1,
                        "segments": [
                            {"action": "alert_idle", "portion": 0.34},
                            {"action": "crouch_cover", "portion": 0.33},
                            {"action": "shoot_rifle", "portion": 0.33},
                        ],
                    },
                ],
                "props": [
                    {"id": "rifle", "prop_id": "assault_rifle", "holder": "hero", "state": "default"},
                    {"id": "enemy_rifle", "prop_id": "assault_rifle", "holder": "raider", "state": "default"},
                    {"id": "suv", "prop_id": "offroad_suv_side", "at": [210, 298], "state": "default", "exact_y": True},
                ],
                "events": [
                    {"offset": 70, "op": "effect", "kind": "muzzle_flash", "frames": 4, "actor": "raider", "facing": -1},
                ],
                "caption": "掠夺者扑进掩体开枪，子弹打空，他已经拉开车门。",
            },
            {
                "shot_type": "fpv_drive",
                "narrative_role": "route_progress",
                "duration_s": 8.0,
                "transition_reason": "驾驶员已经坐进越野车，镜头切进驾驶室",
                "drive_fpv": {"vehicle_id": "offroad_suv", "mode": "car_fpv", "road_env": "desert_day", "speed": 9.0},
                "actors": [],
                "props": [],
                "caption": "荒漠公路在挡风玻璃后面一路铺开。",
            },
            {
                "shot_type": "side_scroll_combat",
                "narrative_role": "aftermath_payoff",
                "duration_s": 8.0,
                "scene_id": "apoc_ruined_street",
                "chapter_end": True,
                "vehicle_exit": {
                    "actor_id": "hero",
                    "vehicle_id": "suv",
                    "vehicle_prop_id": "suv",
                    "asset_id": "offroad_suv_side",
                    "actor_x": 70,
                    "door_x": 150,
                    "vehicle_x": 200,
                    "ground_y": 296,
                },
                "actors": [{"id": "hero", "char_id": "apoc_survivor", "x": 200, "y": 296, "facing": -1, "action": "idle"}],
                "props": [
                    {"id": "rifle", "prop_id": "assault_rifle", "holder": "hero", "state": "default"},
                    {"id": "suv", "prop_id": "offroad_suv_side", "holder": "hero", "mount": True, "state": "occupied"},
                ],
                "card": {"kind": "title", "title": "车还在", "text": "第一章完", "frames": 72},
                "caption": "他下车时，步枪仍是出发时的那一支。",
            },
        ],
    }


def continuity_stats(stage: dict) -> dict:
    shots = stage["shots"]
    rows = []
    for index, shot in enumerate(shots):
        exit_state = shot.get("exit_world_snapshot") or {}
        actors = exit_state.get("actors") or {}
        carried = {
            actor_id: {
                "x": actor.get("x"),
                "y": actor.get("y"),
                "facing": actor.get("facing"),
                "injury": actor.get("injury"),
                "held_prop": actor.get("held_prop"),
                "vehicle_id": actor.get("vehicle_id"),
                "seat_id": actor.get("seat_id"),
            }
            for actor_id, actor in actors.items()
            if isinstance(actor, dict)
        }
        linked = None
        if index:
            linked = shots[index - 1].get("exit_world_snapshot") == shot.get("input_world_snapshot")
        actions = [
            track.get("action")
            for actor in shot.get("actors") or []
            for track in actor.get("tracks") or []
        ]
        rows.append({
            "id": shot.get("id"),
            "narrative_role": shot.get("narrative_role"),
            "frames": int(shot["end_frame"]) - int(shot["start_frame"]),
            "actions": actions,
            "exit_actors": carried,
            "input_matches_previous_exit": linked,
        })
    return {
        "total_frames": stage.get("total_frames"),
        "shots": len(shots),
        "chapter_end_frame": stage.get("chapter_end_frame"),
        "beats": rows,
    }


def compile_fixture(spec: dict, dest: Path, expected_frames: int) -> dict:
    stage_path = compile_story(spec, dest)
    stage = json.loads(stage_path.read_text(encoding="utf-8"))
    stats = continuity_stats(stage)
    if stage["total_frames"] != expected_frames:
        raise SystemExit(f"{dest.name} compiled {stage['total_frames']} frames, expected {expected_frames}")
    if stats["chapter_end_frame"] != expected_frames:
        raise SystemExit(f"{dest.name} chapter_end_frame {stats['chapter_end_frame']} != {expected_frames}")
    if any(row["input_matches_previous_exit"] is False for row in stats["beats"]):
        raise SystemExit(f"{dest.name} broke world snapshot handoff")
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compile-only", action="store_true", help="Compile stage.json only (default)")
    parser.add_argument("--render", action="store_true", help="Also render landscape MP4s")
    parser.add_argument("--out-dir", type=Path, default=ROOT / "output" / "stage7" / "m1")
    args = parser.parse_args()
    jobs = (
        ("ming_26s", ming_26s_spec(), MING_FRAMES),
        ("apoc_28s", apoc_28s_spec(), APOC_FRAMES),
    )
    summary = {}
    for name, spec, frames in jobs:
        summary[name] = compile_fixture(spec, args.out_dir / name, frames)
    if args.render:
        from render_night_stop import find_ffmpeg, find_godot
        from render_pixel_story import render

        godot, ffmpeg = find_godot(), find_ffmpeg()
        for name, _spec, _frames in jobs:
            stage_path = args.out_dir / name / "stage.json"
            render(stage_path, args.out_dir / f"{name}.mp4", "landscape", godot, ffmpeg, args.out_dir / name / "qc.json")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
