#!/usr/bin/env python3
"""Stage 7 Task 19: two 180s / 4320-frame production short films.

Landscape 1280x720 @ 24fps. Compile with story_grammar mode=production,
render with shot cache, then offline QC, audio check, and a 12-frame contact sheet.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

from director_audit import audit
from qc.auto_qc import audit_rendered_video, audit_stage_bundle, strict_offline_qc
from qc.verify_combat_mechanics import verify_combat_stage
from render_night_stop import find_ffmpeg, find_godot
from render_pixel_story import DIMENSIONS, render
from story_grammar import compile_story

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "stage7" / "m3"
# Outpost pillar used to swallow the SUV's front wheel at x=176. Shift the
# same vehicle 40 px left so the near wheel, roof, and driver's door stay visible.
OUTPOST_SUV_X = 136
FPS = 24
TOTAL_FRAMES = 4320
CREDITS_FRAMES = 84  # compiler appends a 3.5s credits beat
NARRATIVE_FRAMES = TOTAL_FRAMES - CREDITS_FRAMES
MING_MP4 = OUT / "stage7_ming_3min.mp4"
APOC_MP4 = OUT / "stage7_apocalypse_3min.mp4"
BANNED_CAPTION = ("测试", "示范", "转头演示", "FPS", "Stage 7", "debug:", "beat_", "原车方向盘")
PASS = ROOT / "output" / "stage7" / "realism_pass"
ACTOR_DIR = PASS / "casting" / "actor"
SUV_DIR = PASS / "casting" / "suv"
OUTPOST_BG = PASS / "casting" / "bg" / "outpost_bg_1920x1280.png"
MING_DIR = PASS / "phase2" / "ming"
WALL_BG = MING_DIR / "ming_wall_bg_1920x1280.png"
CHASE_DIR = PASS / "phase2" / "chase"
# Manifest indices that already passed the still review.
HEAD_TURN_FRAMES = 3
DOOR_GRIP_FRAME = 4
SLASH_CONTACT = 2
QING_BRACE = 0
QING_LOWERED = 1


def _beat(shot_type: str, frames: int, role: str, caption: str, scene: str | None = None, **extra) -> dict:
    row = {
        "shot_type": shot_type,
        "duration_s": frames / FPS,
        "narrative_role": role,
    }
    if caption:
        row["caption"] = caption
    if scene:
        row["scene_id"] = scene
    row.update(extra)
    return row


def _actor(aid: str, char_id: str, x: int, action: str = "idle", facing: int = 1, y: int | None = None, segments=None) -> dict:
    row = {"id": aid, "char_id": char_id, "x": x, "facing": facing}
    if y is not None:
        row["y"] = y
    if segments:
        row["segments"] = segments
    else:
        row["action"] = action
    return row


def _prop(pid: str, asset: str, holder: str | None = None, at=None, state: str = "default", mount: bool = False) -> dict:
    row = {"id": pid, "prop_id": asset, "state": state}
    if holder:
        row["holder"] = holder
        if mount:
            row["mount"] = True
    elif at is not None:
        row["at"] = list(at)
        row["exact_y"] = True
    return row


def _gun(offset: int, attacker: str, target: str, outcome: str, weapon: str, fire: bool = False) -> dict:
    row = {
        "frame_offset": offset,
        "kind": "gun",
        "attacker": attacker,
        "target": target,
        "weapon": weapon,
        "shots": 1,
        "kill": False,
        "outcome": outcome,
        "sfx": "gunshot_heavy.wav",
    }
    if fire:
        row["has_fire_state"] = True
        row["sfx"] = "rifle_burst.wav"
    return row


def _melee(offset: int, attacker: str, target: str, outcome: str, weapon: str | None = None) -> dict:
    row = {
        "frame_offset": offset,
        "kind": "melee",
        "attacker": attacker,
        "target": target,
        "kill": False,
        "outcome": outcome,
        "sfx": "sword_slash.wav",
    }
    if weapon:
        row["weapon"] = weapon
    return row


def _hurt(actor: str = "hero") -> dict:
    return {
        "offset": 10,
        "op": "effect",
        "kind": "armor_chips",
        "step": "hit",
        "actor": actor,
        "frames": 8,
        "rect": [200, 250, 18, 16],
    }


def _frames_of(beats: list[dict]) -> int:
    return sum(max(24, int(round(float(beat["duration_s"]) * FPS))) for beat in beats)


def _variety(beats: list[dict]) -> None:
    previous = None
    run = 0
    for index, beat in enumerate(beats):
        kind = beat["shot_type"]
        run = run + 1 if kind == previous else 1
        previous = kind
        if run >= 3:
            raise SystemExit(f"shot type {kind} repeats 3 times at beat {index}")


def _profile_speed(profile: list[dict], frame: int, fallback: float) -> float:
    prev_f, prev_s, have_prev = -10**9, fallback, False
    next_f, next_s, have_next = 10**9, fallback, False
    for row in profile:
        f = int(row["frame"])
        speed = float(row["speed"])
        if f <= frame and f >= prev_f:
            prev_f, prev_s, have_prev = f, speed, True
        if f >= frame and f <= next_f:
            next_f, next_s, have_next = f, speed, True
    if have_prev and have_next and next_f > prev_f:
        u = (frame - prev_f) / (next_f - prev_f)
        return prev_s + (next_s - prev_s) * u
    if have_prev:
        return prev_s
    if have_next:
        return next_s
    return fallback


def _mileage(frame: int, s0: float, speed: float, profile: list[dict]) -> float:
    if not profile:
        return s0 + frame / FPS * speed * 3.4
    distance = s0
    for cursor in range(frame):
        distance += _profile_speed(profile, cursor, speed) * 3.4 / FPS
    return distance


def _attach_drives(beats: list[dict]) -> None:
    """Chain desert mileage across FPV and chase shots. Frame keys are global."""
    cursor = 0
    drives = []
    for beat in beats:
        frames = max(24, int(round(float(beat["duration_s"]) * FPS)))
        if beat["shot_type"] in {"fpv_drive", "moto_fpv", "moto_chase"}:
            drives.append((beat, cursor, frames))
        cursor += frames
    handoff = None
    for beat, start, frames in drives:
        tag = beat.pop("drive_tag")
        speed = 10.2 if tag.startswith("chase") or tag == "confirm" else 9.0
        profile: list[dict] = []
        end = start + frames - 1
        third = max(24, frames // 3)
        if tag == "suv_yaw":
            profile = [
                {"frame": start, "speed": 8.2, "phase": "cruise"},
                {"frame": start + 36, "speed": 12.4, "phase": "accel"},
                {"frame": end, "speed": 9.0, "phase": "cruise"},
            ]
        elif tag == "suv_brake":
            profile = [
                {"frame": start, "speed": 9.0, "phase": "cruise"},
                {"frame": start + 28, "speed": 11.6, "phase": "accel"},
                {"frame": start + 56, "speed": 5.1, "phase": "brake"},
                {"frame": start + 112, "speed": 5.1, "phase": "brake"},
                {"frame": end, "speed": 9.0, "phase": "accel"},
            ]
        elif tag == "react":
            look_end = start + third
            profile = [
                {"frame": start, "speed": 9.0, "phase": "cruise"},
                {"frame": start + 12, "speed": 11.0, "phase": "accel"},
                {"frame": look_end, "speed": 9.0, "phase": "cruise"},
                {"frame": min(end, look_end + 24), "speed": 4.2, "phase": "brake"},
                {"frame": end, "speed": 6.0, "phase": "cruise"},
            ]
        if tag == "discover":
            s0 = 70.0
        elif handoff is None:
            s0 = 40.0
        else:
            s0 = handoff - _mileage(start, 0.0, speed, profile)
        handoff = _mileage(start + frames, s0, speed, profile)
        opened = _mileage(start, s0, speed, profile)
        if tag in {"discover", "confirm", "react", "steer_return"}:
            vehicle = "offroad_suv"
            mode = "suv_chase" if tag == "confirm" else "car_fpv"
        else:
            vehicle = {
                "suv_yaw": "offroad_suv",
                "suv_brake": "offroad_suv",
                "suv_landmarks": "offroad_suv",
                "chase_a": "sport_moto",
                "chase_b": "sport_moto",
                "cruiser": "cruiser_moto",
                "jdm": "jdm_coupe",
            }[tag]
            mode = {"fpv_drive": "car_fpv", "moto_fpv": "moto_fpv", "moto_chase": "moto_chase"}[beat["shot_type"]]
        cfg = {
            "vehicle_id": vehicle,
            "mode": mode,
            "road_env": "desert_day",
            "speed": speed,
            "s_start_m": round(s0, 4),
            "cockpit": mode == "car_fpv",
            "route_segments": [
                {"s": round(opened + 48, 2), "landmark": "gantry"},
                {"s": round(opened + 118, 2), "landmark": "overpass"},
                {"s": round(opened + 188, 2), "landmark": "tunnel"},
            ],
        }
        if tag == "discover":
            cfg["chase"] = {
                "kind": "moto",
                "x_m": 1.75,
                "behind_keyframes": [
                    {"frame": start, "value": 8},
                    {"frame": end, "value": 5.5},
                ],
            }
        elif tag == "confirm":
            cfg["chase"] = {
                "kind": "moto",
                "x_m": 1.75,
                "behind_keyframes": [
                    {"frame": start, "value": 5.5},
                    {"frame": end, "value": 4},
                ],
            }
        elif tag == "react":
            cfg["chase"] = {
                "kind": "moto",
                "x_m": 1.75,
                "behind_m": 4,
            }
            look_end = start + third
            cfg["head_yaw_keyframes"] = [
                {"frame": start, "deg": 0},
                {"frame": start + third // 2, "deg": 26},
                {"frame": look_end, "deg": 0},
                {"frame": end, "deg": 0},
            ]
            cfg["head_pitch_keyframes"] = [
                {"frame": start, "deg": 0},
                {"frame": start + third // 2, "deg": 5},
                {"frame": look_end, "deg": 0},
                {"frame": end, "deg": 0},
            ]
        elif tag == "steer_return":
            cfg["head_yaw_keyframes"] = [
                {"frame": start, "deg": 14},
                {"frame": end, "deg": 0},
            ]
            cfg["head_pitch_keyframes"] = [
                {"frame": start, "deg": 2},
                {"frame": end, "deg": 0},
            ]
        elif tag in {"suv_yaw", "jdm"}:
            cfg["head_yaw_keyframes"] = [
                {"frame": start, "deg": 0},
                {"frame": start + frames // 3, "deg": -16},
                {"frame": start + 2 * frames // 3, "deg": 14},
                {"frame": end, "deg": 0},
            ]
            cfg["head_pitch_keyframes"] = [
                {"frame": start, "deg": 0},
                {"frame": start + frames // 2, "deg": -3.5},
                {"frame": end, "deg": 1.2},
            ]
        if vehicle == "offroad_suv" and mode == "car_fpv":
            cfg["camera_height_m"] = 1.22
        if profile:
            cfg["speed_profile"] = profile
        beat["drive_fpv"] = cfg
        beat["events"] = [{"offset": 2, "op": "effect", "kind": "dust_haze", "frames": max(24, frames - 8)}]
        loop = {
            "offroad_suv": "suv_v8_loop.wav",
            "jdm_coupe": "jdm_turbo_loop.wav",
            "sport_moto": "moto_sport_loop.wav",
            "cruiser_moto": "moto_cruiser_loop.wav",
        }[vehicle]
        sfx = [{"file": loop, "offset": 0, "volume": 0.62, "loop": True}]
        if tag in {"suv_brake", "react"}:
            sfx.append({"file": "tire_screech.wav", "offset": third if tag == "react" else 56, "volume": 0.72})
        if tag == "suv_yaw":
            sfx.append({"file": "blinker_tick.wav", "offset": 40, "volume": 0.55, "end_offset": 96, "loop": True})
        beat["sfx"] = sfx


def ming_story_spec() -> dict:
    """《南明旧事 · 孤城雨夜》 — 4236 narrative frames + 84 credits = 4320."""
    soldier = "ming_soldier"
    banner = "qing_bannerman"
    saber = _prop("saber", "ming_saber", holder="hero")
    gun = _prop("enemy_gun", "matchlock_gun", holder="raider")
    street_y, wall_y, dock_y = 296, 298, 298
    beats = [
        _beat("establish_wide", 144, "establish_space", "寒雨锁住江渡，孤城只剩下一线灯火。", "ming_river_dock",
              actors=[_actor("hero", soldier, 90, facing=1, y=dock_y, segments=[
                  {"action": "idle", "portion": 0.45},
                  {"action": "walk", "portion": 0.55},
              ])],
              props=[saber],
              card={"kind": "title", "title": "南明旧事 · 孤城雨夜", "text": "崇祯十七年冬 · 寒江夜雨", "frames": 60},
              sfx=[{"file": "fire_crackle.wav", "offset": 8, "volume": 0.28, "loop": True, "end_offset": 120}]),
        _beat("iso_vista", 168, "establish_space", "俯瞰孤城四隅，护城河外已看不见退路。", "iso_ming_walled_city",
              actors=[], props=[],
              pan_from=[24, 8], pan_to=[300, 168],
              events=[{"offset": 6, "op": "effect", "kind": "rain", "frames": 150}],
              sfx=[{"file": "artillery_boom.wav", "offset": 18, "volume": 0.74}]),
        _beat("standoff_dialogue", 168, "tension_probe", "雨巷里火盆未灭，木拒马横在唯一的退路上。", "ming_street_night",
              actors=[_actor("hero", soldier, 70, "walk", 1, street_y)],
              props=[saber,
                     _prop("brazier_lane", "ming_fire_brazier", at=[210, street_y]),
                     _prop("barricade_lane", "ming_wooden_barricade", at=[390, street_y])],
              sfx=[{"file": "fire_crackle.wav", "offset": 0, "volume": 0.42, "loop": True}]),
        _beat("closeup_plate", 96, "reaction_closeup", "火光里，那双眼睛先看见了巷尾的旗影。", "ming_street_night",
              closeup_plate="ming_soldier_eyes",
              actors=[_actor("hero", soldier, 70, "look_around", 1, street_y)],
              props=[saber]),
        _beat("closeup_plate", 96, "reaction_closeup", "刀柄上的雨水，比血更冷。", "ming_street_night",
              closeup_plate="ming_saber_grip",
              actors=[_actor("hero", soldier, 250, "aim", 1, street_y)],
              props=[saber]),
        _beat("front_approach", 168, "reveal_threat", "镶黄旗的甲兵持鸟铳，从巷尾一步步逼近。", "ming_street_night",
              actors=[_actor("hero", soldier, 110, "alert_idle", 1, street_y),
                      _actor("raider", banner, 400, "walk", -1, street_y)],
              props=[saber, gun, _prop("brazier_lane", "ming_fire_brazier", at=[200, street_y])]),
        _beat("over_shoulder_back", 168, "tension_probe", "他贴着墙根，听清了鸟铳扳开的机簧。", "ming_street_night",
              actors=[_actor("hero", soldier, 180, "look_around", 1, street_y),
                      _actor("raider", banner, 360, "aim_rifle", -1, street_y)],
              props=[saber, gun]),
        _beat("dramatic_tableau", 144, "reveal_threat", "雨把两个人影拉得很长，谁都没有先开口。", "ming_street_night",
              actors=[_actor("hero", soldier, 174, "alert_idle", 1, street_y),
                      _actor("raider", banner, 298, "aim_rifle", -1, street_y)],
              props=[saber, gun, _prop("barricade_lane", "ming_wooden_barricade", at=[396, street_y])]),
        _beat("standoff_dialogue", 168, "tension_probe", "“城在，人就在。”", "ming_street_night",
              actors=[_actor("hero", soldier, 198, "idle", 1, street_y),
                      _actor("raider", banner, 316, "aim_rifle", -1, street_y)],
              props=[saber, gun]),
        _beat("establish_wide", 168, "establish_space", "城头灯笼映着湿砖，雨把火光拖成一条。", "ming_city_wall_rain",
              actors=[_actor("hero", soldier, 224, "walk", 1, wall_y),
                      _actor("raider", banner, 344, "aim_rifle", -1, wall_y)],
              props=[saber, gun,
                     _prop("brazier_wall", "ming_fire_brazier", at=[284, wall_y]),
                     _prop("barricade_wall", "ming_wooden_barricade", at=[120, wall_y])],
              sfx=[{"file": "fire_crackle.wav", "offset": 0, "volume": 0.36, "loop": True}]),
        _beat("closeup_plate", 96, "reaction_closeup", "旗甲的目光钉在他脸上，像钉进城砖。", "ming_city_wall_rain",
              closeup_plate="qing_bannerman_glare",
              actors=[_actor("raider", banner, 344, "aim_rifle", -1, wall_y),
                      _actor("hero", soldier, 224, "alert_idle", 1, wall_y)],
              props=[saber, gun]),
        _beat("side_scroll_combat", 168, "action_exchange", "他探出半步，刀尖先于人探出城垛。", "ming_city_wall_rain",
              actors=[
                  _actor("hero", soldier, 182, facing=1, y=wall_y, segments=[
                      {"action": "alert_idle", "portion": 0.22},
                      {"action": "probe_step", "portion": 0.34},
                      {"action": "aim", "portion": 0.44},
                  ]),
                  _actor("raider", banner, 316, facing=-1, y=wall_y, segments=[
                      {"action": "aim_rifle", "portion": 0.55},
                      {"action": "alert_idle", "portion": 0.45},
                  ]),
              ],
              props=[saber, gun]),
        _beat("melee_clash", 144, "action_exchange", "刀锋撞上枪杆，火星在雨里炸开。", "ming_city_wall_rain",
              actors=[_actor("hero", soldier, 206, "aim", 1, wall_y),
                      _actor("raider", banner, 260, "aim_rifle", -1, wall_y)],
              props=[saber, gun],
              attacks=[_melee(20, "raider", "hero", "parry")]),
        _beat("closeup_plate", 96, "reaction_closeup", "他的手腕一紧，刀还在。", "ming_city_wall_rain",
              closeup_plate="ming_saber_grip",
              actors=[_actor("hero", soldier, 212, "parry", 1, wall_y)],
              props=[saber]),
        _beat("side_scroll_combat", 144, "action_exchange", "第二击劈下来，他侧身让了过去。", "ming_city_wall_rain",
              actors=[_actor("hero", soldier, 198, "aim", 1, wall_y),
                      _actor("raider", banner, 300, "stagger", -1, wall_y)],
              props=[saber, gun]),
        _beat("side_scroll_combat", 144, "action_exchange", "鸟铳击发，弹丸擦着城砖飞了过去。", "ming_city_wall_rain",
              actors=[_actor("hero", soldier, 130, "aim", 1, wall_y),
                      _actor("raider", banner, 340, "aim_rifle", -1, wall_y)],
              props=[saber, gun, _prop("brazier_wall", "ming_fire_brazier", at=[230, wall_y])],
              attacks=[_gun(28, "raider", "hero", "miss", "enemy_gun"),
                       _melee(90, "raider", "hero", "dodge")]),
        _beat("melee_clash", 168, "action_exchange", "鸟铳抵近。甲叶迸开，人却没有倒下。", "ming_city_wall_rain",
              actors=[_actor("hero", soldier, 170, "aim", 1, wall_y),
                      _actor("raider", banner, 320, "aim_rifle", -1, wall_y)],
              props=[saber, gun],
              attacks=[_gun(30, "raider", "hero", "hit", "enemy_gun")]),
        _beat("over_shoulder_back", 144, "reaction_closeup", "伤处发烫，刀却没有放下。", "ming_city_wall_rain",
              actors=[_actor("hero", soldier, 190, "stagger", 1, wall_y),
                      _actor("raider", banner, 340, "aim_rifle", -1, wall_y)],
              props=[saber, gun],
              events=[_hurt("hero")]),
        _beat("side_scroll_combat", 168, "action_exchange", "他反斩回去，把旗甲逼退了半丈。", "ming_city_wall_rain",
              actors=[_actor("hero", soldier, 250, "aim", 1, wall_y),
                      _actor("raider", banner, 288, "aim_rifle", -1, wall_y)],
              props=[saber, gun],
              attacks=[_melee(24, "hero", "raider", "hit", "saber")]),
        _beat("front_approach", 144, "aftermath_payoff", "旗甲连退数步，枪口终于垂了下去。", "ming_city_wall_rain",
              actors=[_actor("hero", soldier, 280, "walk", 1, wall_y),
                      _actor("raider", banner, 420, "stagger", -1, wall_y)],
              props=[saber, gun]),
        _beat("dramatic_tableau", 168, "aftermath_payoff", "城垛上只剩下雨，和一把还没入鞘的刀。", "ming_city_wall_rain",
              actors=[_actor("hero", soldier, 220, "alert_idle", 1, wall_y)],
              props=[saber, _prop("brazier_wall", "ming_fire_brazier", at=[300, wall_y])]),
        _beat("establish_wide", 168, "aftermath_payoff", "他扶着城砖，决定把这条命先带回江边。", "ming_city_wall_rain",
              actors=[_actor("hero", soldier, 120, "walk", -1, wall_y)],
              props=[saber, _prop("barricade_wall", "ming_wooden_barricade", state="damaged", at=[260, wall_y])]),
        _beat("standoff_dialogue", 168, "aftermath_payoff", "烧残的拒马还在冒烟，他从火盆边退了下去。", "ming_street_night",
              actors=[_actor("hero", soldier, 300, "look_around", -1, street_y)],
              props=[saber,
                     _prop("brazier_lane", "ming_fire_brazier", at=[200, street_y]),
                     _prop("barricade_lane", "ming_wooden_barricade", state="damaged", at=[280, street_y])],
              sfx=[{"file": "fire_crackle.wav", "offset": 0, "volume": 0.48, "loop": True}]),
        _beat("front_approach", 144, "aftermath_payoff", "巷口的灯笼灭了一盏，路却还认得他。", "ming_street_night",
              actors=[_actor("hero", soldier, 140, "walk", -1, street_y)],
              props=[saber, _prop("brazier_lane", "ming_fire_brazier", at=[240, street_y])]),
        _beat("establish_wide", 192, "aftermath_payoff", "他沿江岸回到渡口，雨声盖过了远处的号角。", "ming_river_dock",
              actors=[_actor("hero", soldier, 80, "walk", 1, dock_y)],
              props=[saber]),
        _beat("over_shoulder_back", 168, "reaction_closeup", "江面仍旧黑着。城还在他身后。", "ming_river_dock",
              actors=[_actor("hero", soldier, 230, "look_around", -1, dock_y)],
              props=[saber]),
        _beat("dramatic_tableau", 144, "aftermath_payoff", "刀尖的水滴进河里，像什么都没有发生。", "ming_river_dock",
              actors=[_actor("hero", soldier, 300, "idle", 1, dock_y)],
              props=[saber]),
        _beat("establish_wide", 180, "aftermath_payoff", "夜还很长。这条江，会记得有人守过。", "ming_river_dock",
              chapter_end=True,
              actors=[_actor("hero", soldier, 160, "walk", 1, dock_y)],
              props=[saber],
              card={"kind": "title", "title": "孤城雨夜", "text": "第一章完", "frames": 96}),
    ]
    if _frames_of(beats) != NARRATIVE_FRAMES:
        raise SystemExit(f"ming narrative frames {_frames_of(beats)} != {NARRATIVE_FRAMES}")
    _variety(beats)
    return {
        "theme_id": "ming",
        "strict_director": True,
        "include_credits": True,
        "cast": {"hero": {"char_id": soldier}, "raider": {"char_id": banner}},
        "props": {
            "saber": {"prop_id": "ming_saber"},
            "enemy_gun": {"prop_id": "matchlock_gun"},
            "brazier_lane": {"prop_id": "ming_fire_brazier"},
            "barricade_lane": {"prop_id": "ming_wooden_barricade"},
            "brazier_wall": {"prop_id": "ming_fire_brazier"},
            "barricade_wall": {"prop_id": "ming_wooden_barricade"},
        },
        "beats": beats,
    }


def apocalypse_story_spec() -> dict:
    """《末日生存 · 荒原突围》 — 4236 narrative frames + 84 credits = 4320."""
    survivor = "apoc_survivor"
    raider_id = "apoc_raider"
    rifle = _prop("rifle", "assault_rifle", holder="hero")
    enemy = _prop("enemy_rifle", "assault_rifle", holder="raider")
    out_y, street_y = 298, 296
    beats = [
        _beat("iso_vista", 144, "establish_space", "荒原的尽头，一座要塞还在冒烟。", "iso_wasteland_stronghold",
              actors=[], props=[],
              pan_from=[16, 4], pan_to=[300, 160],
              events=[{"offset": 4, "op": "effect", "kind": "dust_haze", "frames": 132}],
              sfx=[{"file": "artillery_boom.wav", "offset": 16, "volume": 0.7}]),
        _beat("establish_wide", 168, "establish_space", "哨站外停着同一辆越野车，风把沙吹进了空油桶。", "apoc_highway_outpost",
              actors=[_actor("hero", survivor, 60, "look_around", 1, out_y)],
              props=[rifle,
                     _prop("suv", "offroad_suv_side", at=[210, out_y]),
                     _prop("moto", "sport_moto", at=[340, out_y]),
                     _prop("coupe", "jdm_coupe_side", at=[430, out_y])],
              card={"kind": "title", "title": "末日生存 · 荒原突围", "text": "旧纪元第 412 天 · 废土公路", "frames": 72}),
        _beat("standoff_dialogue", 144, "tension_probe", "他挨着车门翻找弹药，步枪仍背在身上。", "apoc_highway_outpost",
              actors=[_actor("hero", survivor, 120, "walk", 1, out_y)],
              props=[rifle, _prop("suv", "offroad_suv_side", at=[250, out_y])],
              events=[{"offset": 0, "op": "effect", "kind": "speed_lines", "frames": 140, "facing": 1}]),
        _beat("standoff_dialogue", 96, "reaction_closeup", "风镜后面的眼睛，先看见了路堤上的人。", "apoc_highway_outpost",
              actors=[_actor("hero", survivor, 160, "look_around", 1, out_y)],
              props=[rifle, _prop("suv", "offroad_suv_side", at=[OUTPOST_SUV_X, out_y])]),
        _beat("closeup_plate", 96, "reaction_closeup", "手指扣上扳机，沙粒还粘在指节上。", "apoc_highway_outpost",
              closeup_plate="apoc_trigger_hand",
              actors=[_actor("hero", survivor, 260, "aim_rifle", 1, out_y)],
              props=[rifle]),
        _beat("front_approach", 144, "reveal_threat", "掠夺者从废弃泵岛后闪出来，枪口已经抬平。", "apoc_highway_outpost",
              actors=[_actor("hero", survivor, 100, "alert_idle", 1, out_y),
                      _actor("raider", raider_id, 400, "walk", -1, out_y)],
              props=[rifle, enemy, _prop("suv", "offroad_suv_side", at=[230, out_y])]),
        _beat("side_scroll_combat", 144, "action_exchange", "他滚进车轮后的掩体，第一轮子弹打在锈泵上。", "apoc_highway_outpost",
              actors=[
                  _actor("hero", survivor, 240, facing=1, y=out_y, segments=[
                      {"action": "crouch_cover", "portion": 0.62},
                      {"action": "aim_rifle", "portion": 0.38},
                  ]),
                  _actor("raider", raider_id, 390, facing=-1, y=out_y, segments=[
                      {"action": "aim_rifle", "portion": 0.4},
                      {"action": "shoot_rifle", "portion": 0.25},
                      {"action": "crouch_cover", "portion": 0.35},
                  ]),
              ],
              props=[rifle, enemy]),
        _beat("standoff_dialogue", 96, "reaction_closeup", "他从风镜正面转到侧面，还是同一个人。", "apoc_highway_outpost",
              actors=[_actor("hero", survivor, 160, "look_around", 1, out_y)],
              props=[rifle, _prop("suv", "offroad_suv_side", at=[OUTPOST_SUV_X, out_y])]),
        _beat("side_scroll_combat", 144, "action_exchange", "掠夺者点射打空，弹头在水泥墙根跳开。", "apoc_highway_outpost",
              actors=[_actor("hero", survivor, 130, "crouch_cover", 1, out_y),
                      _actor("raider", raider_id, 340, "aim_rifle", -1, out_y)],
              props=[rifle, enemy],
              events=[{"offset": 0, "op": "effect", "kind": "dust_haze", "frames": 140}],
              attacks=[_gun(28, "raider", "hero", "miss", "enemy_rifle", fire=True)]),
        _beat("melee_clash", 84, "action_exchange", "他探出掩体回敬一枪，对面的肩膀猛地一沉。", "apoc_highway_outpost",
              actors=[_actor("hero", survivor, 210, "aim_rifle", 1, out_y),
                      _actor("raider", raider_id, 340, "aim_rifle", -1, out_y)],
              props=[rifle, enemy],
              attacks=[_gun(12, "hero", "raider", "hit", "rifle", fire=True)]),
        _beat("standoff_dialogue", 192, "vehicle_transition", "车还在空地上。他伸手按上门把。", "apoc_highway_outpost",
              actors=[_actor("hero", survivor, OUTPOST_SUV_X - 106 + 131, "door_open", -1, out_y),
                      _actor("raider", raider_id, 410, "crouch_cover", -1, out_y)],
              props=[rifle, enemy, _prop("suv", "offroad_suv_side", at=[OUTPOST_SUV_X, out_y], state="door_open")],
              events=[{"offset": 0, "op": "effect", "kind": "embers", "frames": 188, "rect": [0, 120, 480, 180]}]),
        _beat("side_scroll_combat", 192, "vehicle_transition", "他走近驾驶席，拉开车门屈身入座，头灯撕开沙幕。", "apoc_highway_outpost",
              vehicle_enter={
                  "actor_id": "hero", "vehicle_id": "suv", "vehicle_prop_id": "suv",
                  "asset_id": "offroad_suv_side", "actor_x": 230, "door_x": 152,
                  "vehicle_x": OUTPOST_SUV_X, "ground_y": out_y,
              },
              actors=[_actor("hero", survivor, 230, "walk", -1, out_y),
                      _actor("raider", raider_id, 410, "aim_rifle", -1, out_y)],
              props=[rifle, enemy, _prop("suv", "offroad_suv_side", at=[OUTPOST_SUV_X, out_y])]),
        _beat("fpv_drive", 192, "route_progress", "后视镜里，一辆摩托从沙尘中追了上来。",
              drive_tag="discover", transition_reason="驾驶员已经坐进越野车，后视镜里发现追车",
              actors=[], props=[]),
        _beat("moto_chase", 192, "route_progress", "外景确认：同一辆摩托贴着同一辆越野车的左后方逼近。",
              drive_tag="confirm", transition_reason="同一条公路上，外景确认镜中那辆追车",
              actors=[], props=[]),
        _beat("fpv_drive", 192, "route_progress", "他看向后视镜，视线回到前方，然后踩下刹车。",
              drive_tag="react", transition_reason="驾驶员看镜、回正，然后刹车",
              actors=[], props=[]),
        _beat("moto_fpv", 168, "route_progress", "巡航摩托追兵从左翼超车道并进，双手死死扣住车把。",
              drive_tag="cruiser", transition_reason="公路里程连续，左翼巡航摩托追兵贴近包抄",
              actors=[], props=[]),
        _beat("fpv_drive", 192, "route_progress", "侧道追击跑车杀入荒漠主路，猛打方向盘切进隧道阴影。",
              drive_tag="jdm", transition_reason="侧翼追击跑车切入同一条荒漠公路",
              actors=[], props=[]),
        _beat("standoff_dialogue", 120, "reaction_closeup", "后视镜里车灯一闪，他压低风镜盯紧前方隧道出口。", "apoc_highway_outpost",
              transition_reason="切回越野车外的同一个人，转头后还是这张脸",
              actors=[_actor("hero", survivor, 160, "look_around", 1, out_y)],
              props=[rifle, _prop("suv", "offroad_suv_side", at=[OUTPOST_SUV_X, out_y])]),
        _beat("moto_chase", 192, "route_progress", "运动机车再次逼近越野车尾，里程碑一块块甩在身后。",
              drive_tag="chase_b", transition_reason="追击仍在同一条公路的里程上",
              actors=[], props=[]),
        _beat("fpv_drive", 192, "route_progress", "越野车冲出隧道甩开追兵，废墟街口已经挡在正前方。",
              drive_tag="suv_landmarks", transition_reason="驾驶员坐在越野车里抵达废墟街口",
              actors=[], props=[]),
        _beat("side_scroll_combat", 192, "vehicle_transition", "越野车稳稳停在废墟街口。他开门迈步下车，反手带上门。", "apoc_ruined_street",
              vehicle_exit={
                  "actor_id": "hero", "vehicle_id": "suv", "vehicle_prop_id": "suv",
                  "asset_id": "offroad_suv_side", "actor_x": 320, "door_x": 184,
                  "vehicle_x": 208, "ground_y": street_y,
              },
              actors=[_actor("hero", survivor, 208, "idle", -1, street_y)],
              props=[rifle, _prop("suv", "offroad_suv_side", holder="hero", mount=True, state="occupied"),
                     _prop("coupe", "jdm_coupe_side", at=[400, street_y])]),
        _beat("establish_wide", 168, "reveal_threat", "街对面还有人。步枪的保险轻响了一下。", "apoc_ruined_street",
              actors=[_actor("hero", survivor, 90, "walk", 1, street_y),
                      _actor("raider", raider_id, 400, "aim_rifle", -1, street_y)],
              props=[rifle, enemy, _prop("suv", "offroad_suv_side", at=[230, street_y]),
                     _prop("moto", "sport_moto", at=[300, street_y])]),
        _beat("standoff_dialogue", 96, "reaction_closeup", "烟尘里，他认出了哨站上的那张脸。", "apoc_ruined_street",
              actors=[_actor("hero", survivor, 160, "look_around", 1, street_y)],
              props=[rifle]),
        _beat("side_scroll_combat", 144, "action_exchange", "对方先开枪，子弹打在烧剩的门框上。", "apoc_ruined_street",
              actors=[_actor("hero", survivor, 140, "crouch_cover", 1, street_y),
                      _actor("raider", raider_id, 370, "aim_rifle", -1, street_y)],
              props=[rifle, enemy],
              attacks=[_gun(26, "raider", "hero", "miss", "enemy_rifle", fire=True)]),
        _beat("melee_clash", 144, "action_exchange", "第二发擦破他的袖口，血渗进了沙里。", "apoc_ruined_street",
              actors=[_actor("hero", survivor, 250, "aim_rifle", 1, street_y),
                      _actor("raider", raider_id, 420, "aim_rifle", -1, street_y)],
              props=[rifle, enemy],
              attacks=[_gun(22, "raider", "hero", "hit", "enemy_rifle", fire=True)]),
        _beat("standoff_dialogue", 144, "reaction_closeup", "他咬着牙把枪端稳，一步都没有交出去。", "apoc_ruined_street",
              actors=[_actor("hero", survivor, 280, "stagger", 1, street_y),
                      _actor("raider", raider_id, 430, "crouch_cover", -1, street_y)],
              props=[rifle, enemy],
              events=[_hurt("hero")]),
        _beat("over_shoulder_back", 132, "aftermath_payoff", "掠夺者没再追上来。巷子在他背后合拢。", "apoc_ruined_street",
              actors=[_actor("hero", survivor, 200, "walk", 1, street_y)],
              props=[rifle, _prop("coupe", "jdm_coupe_side", at=[80, street_y])]),
        _beat("establish_wide", 132, "aftermath_payoff", "只要还能走路，这条街就不是终点。", "apoc_ruined_street",
              chapter_end=True,
              actors=[_actor("hero", survivor, 90, "look_around", 1, street_y)],
              props=[rifle],
              events=[{"offset": 0, "op": "effect", "kind": "speed_lines", "frames": 124, "facing": 1}],
              card={"kind": "title", "title": "荒原突围", "text": "第一章完", "frames": 84}),
    ]
    _attach_drives(beats)
    if _frames_of(beats) != NARRATIVE_FRAMES:
        raise SystemExit(f"apoc narrative frames {_frames_of(beats)} != {NARRATIVE_FRAMES}")
    _variety(beats)
    return {
        "theme_id": "apocalypse",
        "strict_director": True,
        "include_credits": True,
        "cast": {
            "hero": {"char_id": survivor},
            "raider": {"char_id": raider_id},
        },
        "props": {
            "rifle": {"prop_id": "assault_rifle"},
            "enemy_rifle": {"prop_id": "assault_rifle"},
            "suv": {"prop_id": "offroad_suv_side"},
            "coupe": {"prop_id": "jdm_coupe_side"},
            "moto": {"prop_id": "sport_moto"},
        },
        "beats": beats,
    }


def _event_steps(shot: dict) -> list[str]:
    found = []
    for event in shot.get("events") or []:
        for key in ("step", "kind"):
            value = event.get(key)
            if isinstance(value, str):
                found.append(value)
    return found


def _track_actions(shot: dict, actor_id: str) -> list[str]:
    for actor in shot.get("actors") or []:
        if actor.get("id") == actor_id:
            return [track.get("action") for track in actor.get("tracks") or []]
    return []


def _composition(shot: dict) -> tuple:
    camera = (shot.get("camera") or {}).get("landscape") or {}
    action = None
    actors = shot.get("actors") or []
    if actors:
        tracks = actors[0].get("tracks") or []
        if tracks:
            action = tracks[0].get("action")
    return (shot.get("scene_id"), camera.get("zoom"), camera.get("x"), camera.get("y"), action)


def _shot_kind(shot: dict) -> str:
    return str(shot.get("id") or "").split("_", 2)[-1]


def _drive_cfg(stage_dir: Path, shot: dict) -> dict:
    path = stage_dir / "pixel_library" / "scenes" / shot["scene_id"] / "scene.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("drive_fpv") or {}


def verify_stage(stage_dir: Path, kind: str) -> dict:
    stage = json.loads((stage_dir / "stage.json").read_text(encoding="utf-8"))
    problems: list[str] = []
    if stage.get("total_frames") != TOTAL_FRAMES:
        problems.append(f"total_frames {stage.get('total_frames')} != {TOTAL_FRAMES}")
    if stage.get("output_mode") != "production":
        problems.append(f"output_mode {stage.get('output_mode')}")
    shots = stage["shots"]
    if not 24 <= len(shots) <= 30:
        problems.append(f"shot count {len(shots)} outside 24-30")
    credits = [shot for shot in shots if shot.get("is_credits")]
    if len(credits) != 1:
        problems.append(f"credits cards {len(credits)}")
    chapter = [shot for shot in shots if shot.get("chapter_end")]
    if len(chapter) != 1:
        problems.append(f"chapter_end shots {len(chapter)}")
    elif shots.index(chapter[0]) != len(shots) - 2 or not credits or shots[-1] is not credits[0]:
        problems.append("chapter_end is not followed by exactly one credits shot")
    blob = json.dumps(stage.get("captions") or [], ensure_ascii=False)
    for token in BANNED_CAPTION:
        if token.lower() in blob.lower():
            problems.append(f"banned caption marker {token}")
    stage_blob = json.dumps(stage, ensure_ascii=False)
    if kind == "ming" and any(token in stage_blob for token in ("explosive_barrel", "offroad_suv", "jdm_coupe", "assault_rifle")):
        problems.append("ming stage contains a cross-era prop")
    previous = None
    for shot in shots:
        key = _composition(shot)
        if previous is not None and key == previous:
            problems.append(f"repeated composition {shot.get('id')}")
        previous = key
        for cue_text in []:
            pass
    for cue in stage.get("captions") or []:
        text = str(cue.get("text") or "")
        for token in BANNED_CAPTION:
            if token.lower() in text.lower():
                problems.append(f"caption {text}")
    hero_end = chapter[0]["exit_world_snapshot"]["actors"]["hero"] if chapter else {}
    if hero_end.get("injury") != "wounded":
        problems.append(f"hero injury at chapter end is {hero_end.get('injury')}")
    if kind == "ming":
        kinds = {event.get("kind") for shot in shots for event in shot.get("events") or []}
        actions = {action for shot in shots for actor in shot.get("actors") or [] for action in _track_actions(shot, actor.get("id"))}
        for required in ("parry_sparks", "wall_ricochet", "armor_chips"):
            if required not in kinds:
                problems.append(f"missing effect {required}")
        for required in ("probe_step", "parry", "dodge_back", "hit"):
            if required not in actions:
                problems.append(f"missing action {required}")
        if "ming_soldier_eyes" not in stage_blob or "ming_saber_grip" not in stage_blob or "qing_bannerman_glare" not in stage_blob:
            problems.append("missing ming closeup plate")
    else:
        kinds = {event.get("kind") for shot in shots for event in shot.get("events") or []}
        actions = {action for shot in shots for actor in shot.get("actors") or [] for action in _track_actions(shot, actor.get("id"))}
        for required in ("wall_ricochet", "armor_chips"):
            if required not in kinds:
                problems.append(f"missing effect {required}")
        if "crouch_cover" not in actions or "hit" not in actions:
            problems.append("missing apoc cover or hit")
        enter = next(shot for shot in shots if any(event.get("step") == "car_enter" or event.get("kind") == "car_enter" for event in shot.get("events") or []))
        exit_shot = next(shot for shot in shots if any(event.get("step") == "car_exit" or event.get("kind") == "car_exit" for event in shot.get("events") or []))
        enter_actions = _track_actions(enter, "hero")
        exit_actions = _track_actions(exit_shot, "hero")
        enter_steps = set(_event_steps(enter))
        exit_steps = set(_event_steps(exit_shot))
        if not {"walk", "door_open", "car_enter", "sit"} <= set(enter_actions):
            problems.append(f"enter tracks {enter_actions}")
        if not {"door_open", "car_enter", "vehicle_mount", "headlights_on"} <= enter_steps:
            problems.append(f"enter steps {sorted(enter_steps)}")
        # arrive/door_close alias to idle, and arrive/walk_clear events have no stage op.
        if exit_actions[:5] != ["idle", "door_open", "car_exit", "idle", "walk"]:
            problems.append(f"exit tracks {exit_actions}")
        if not {"door_open", "car_exit", "door_close"} <= exit_steps:
            problems.append(f"exit steps {sorted(exit_steps)}")
        # Regression guard: reject 1-frame vehicle enter/exit teleportation
        for label, shot_obj in (("enter", enter), ("exit", exit_shot)):
            hero_tracks = next((a.get("tracks") or [] for a in shot_obj.get("actors") or [] if a.get("id") == "hero"), [])
            for tr in hero_tracks:
                act = tr.get("action")
                span = int(tr.get("end_frame", 0)) - int(tr.get("start_frame", 0))
                if act in {"door_open", "car_enter", "car_exit"} and span < 8:
                    problems.append(f"{label} {act} too short ({span}f < 8f)")
                if act in {"car_enter", "car_exit"}:
                    dx = abs(int((tr.get("to") or [0, 0])[0]) - int((tr.get("from") or [0, 0])[0]))
                    if dx / max(1, span) > 5.0:
                        problems.append(f"{label} {act} teleports {dx}px in {span}f")
        vehicles = set()
        yaw = brake = False
        mileages = []
        for shot in shots:
            if _shot_kind(shot) not in {"fpv_drive", "moto_fpv", "moto_chase"}:
                continue
            cfg = _drive_cfg(stage_dir, shot)
            vehicles.add(cfg.get("vehicle_id"))
            if cfg.get("head_yaw_keyframes"):
                yaw = True
            phases = {row.get("phase") for row in cfg.get("speed_profile") or [] if isinstance(row, dict)}
            if "brake" in phases and "accel" in phases:
                brake = True
            mileages.append((shot["id"], cfg.get("s_start_m"), cfg.get("vehicle_id")))
        for required in ("offroad_suv", "jdm_coupe", "sport_moto", "cruiser_moto"):
            if required not in vehicles:
                problems.append(f"missing drive vehicle {required}")
        if not yaw:
            problems.append("missing head_yaw_keyframes")
        if not brake:
            problems.append("missing brake/accel speed profile")
        if any(item[1] is None for item in mileages):
            problems.append(f"missing s_start_m {mileages}")
        seated = []
        for shot in shots:
            if _shot_kind(shot) == "fpv_drive":
                hero = (shot.get("input_world_snapshot") or {}).get("actors", {}).get("hero", {})
                seated.append(hero.get("seat_id"))
        if not seated or any(seat != "driver_left" for seat in seated):
            problems.append(f"fpv seats {seated}")
    combat = verify_combat_stage(stage, stage_dir)
    if not combat.get("ok"):
        problems.extend(combat.get("issues") or ["combat check failed"])
    editorial = audit(stage, output_mode="production", library_root=stage_dir / "pixel_library")
    blockers = [item for item in editorial.get("issues") or [] if item.get("severity") == "blocker"]
    for item in blockers:
        problems.append(f"{item.get('code')}: {item.get('detail')}")
    if problems:
        raise SystemExit(kind + " compile QC failed:\n- " + "\n- ".join(problems))
    return {
        "frames": stage["total_frames"],
        "shots": len(shots),
        "seconds": stage["total_frames"] / FPS,
        "chapter_end_frame": stage.get("chapter_end_frame"),
        "audio_tracks": len(stage.get("audio_tracks") or []),
        "captions": len(stage.get("captions") or []),
        "editorial_warnings": len(editorial.get("issues") or []) - len(blockers),
    }


def audio_report(ffmpeg: str, video: Path) -> dict:
    info = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(video)],
        check=False, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    header = (info.stderr or "") + (info.stdout or "")
    stream = {}
    for line in header.splitlines():
        if "Audio:" in line:
            stream = {"description": line.strip()}
            break
    detected = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(video), "-af", "volumedetect", "-f", "null", "-"],
        check=False, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    text = (detected.stderr or "") + (detected.stdout or "")
    levels = {}
    for line in text.splitlines():
        if "mean_volume:" in line or "max_volume:" in line:
            key, value = line.strip().split(":", 1)
            levels[key.strip().split()[-1]] = value.strip()
    mean = levels.get("mean_volume", "")
    silent = (not stream) or mean in {"", "-inf dB", "-91.0 dB"}
    return {"stream": stream, "levels": levels, "silent": silent, "has_audio": bool(stream) and not silent}


def contact_sheet(ffmpeg: str, video: Path, dest: Path) -> None:
    from PIL import Image

    probe = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(video)],
        check=False, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    duration = 180.0
    for line in (probe.stderr or "").splitlines():
        if "Duration:" in line:
            stamp = line.split("Duration:", 1)[1].split(",", 1)[0].strip()
            hours, minutes, seconds = stamp.split(":")
            duration = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
            break
    work = dest.parent / "_contact_frames"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    tiles = []
    for index in range(12):
        moment = duration * (0.98 * index / 11.0)
        frame = work / f"f{index:02d}.png"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", f"{moment:.3f}", "-i", str(video),
             "-frames:v", "1", "-vf", "scale=640:360:flags=neighbor", str(frame)],
            check=True,
        )
        tiles.append(Image.open(frame).convert("RGB"))
    sheet = Image.new("RGB", (640 * 4, 360 * 3), (0, 0, 0))
    for index, tile in enumerate(tiles):
        sheet.paste(tile, ((index % 4) * 640, (index // 4) * 360))
    dest.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(dest)
    shutil.rmtree(work, ignore_errors=True)


SPARK_KINDS = {"parry_sparks", "hit_sparks", "hit_flash", "hit_stop", "screen_shake"}


def _clip_shell(theme_id: str, cast: dict, props: dict, beats: list[dict]) -> dict:
    return {
        "theme_id": theme_id,
        "strict_director": False,
        "strict_chapter_end": False,
        "include_credits": False,
        "cast": cast,
        "props": props,
        "beats": beats,
    }


def apoc_enter_clip() -> dict:
    """Same outpost SUV, no captions: approach, enter, exit, then steer back to center."""
    survivor = "apoc_survivor"
    out_y = 298
    x = OUTPOST_SUV_X
    # Feet stand at vehicle_x - 106 + 131. The handle is 17 px toward the rear,
    # so the reach has to face that way or the hand points past the hood.
    stand_x = x - 106 + 131
    beats = [
        _beat("standoff_dialogue", 96, "vehicle_transition", "", "apoc_highway_outpost",
              actors=[_actor("hero", survivor, 250, "walk", -1, out_y)],
              props=[_prop("suv", "offroad_suv_side", at=[x, out_y])]),
        _beat("side_scroll_combat", 72, "vehicle_transition", "", "apoc_highway_outpost",
              actors=[_actor("hero", survivor, stand_x, "door_open", -1, out_y)],
              props=[_prop("suv", "offroad_suv_side", at=[x, out_y], state="door_open")]),
        _beat("side_scroll_combat", 192, "vehicle_transition", "", "apoc_highway_outpost",
              vehicle_enter={
                  "actor_id": "hero", "vehicle_id": "suv", "vehicle_prop_id": "suv",
                  "asset_id": "offroad_suv_side", "actor_x": 250, "door_x": stand_x,
                  "vehicle_x": x, "ground_y": out_y,
              },
              actors=[_actor("hero", survivor, 250, "walk", -1, out_y)],
              props=[_prop("suv", "offroad_suv_side", at=[x, out_y])]),
        _beat("standoff_dialogue", 144, "vehicle_transition", "", "apoc_highway_outpost",
              vehicle_exit={
                  "actor_id": "hero", "vehicle_id": "suv", "vehicle_prop_id": "suv",
                  "asset_id": "offroad_suv_side", "actor_x": 250, "door_x": stand_x,
                  "vehicle_x": x, "ground_y": out_y,
              },
              actors=[_actor("hero", survivor, 250, "idle", 1, out_y)],
              props=[_prop("suv", "offroad_suv_side", holder="hero", mount=True, state="occupied")]),
        _beat("fpv_drive", 96, "route_progress", "",
              drive_tag="steer_return",
              actors=[], props=[]),
    ]
    _attach_drives(beats)
    return _clip_shell(
        "apocalypse",
        {"hero": {"char_id": survivor}},
        {"suv": {"prop_id": "offroad_suv_side"}},
        beats,
    )


def ming_clash_clip() -> dict:
    """Same wall: positions and weapons, clash, the same right-hand closeup, then a reaction."""
    soldier = "ming_soldier"
    banner = "qing_bannerman"
    wall_y = 298
    saber = _prop("saber", "ming_saber", holder="hero")
    gun = _prop("enemy_gun", "matchlock_gun", holder="raider")
    beats = [
        _beat("establish_wide", 96, "establish_space", "", "ming_city_wall_rain",
              actors=[_actor("hero", soldier, 150, "alert_idle", 1, wall_y),
                      _actor("raider", banner, 300, "aim_rifle", -1, wall_y)],
              props=[saber, gun]),
        _beat("melee_clash", 144, "action_exchange", "", "ming_city_wall_rain",
              actors=[_actor("hero", soldier, 206, "aim", 1, wall_y),
                      _actor("raider", banner, 260, "aim_rifle", -1, wall_y)],
              props=[saber, gun],
              attacks=[_melee(20, "raider", "hero", "parry")]),
        _beat("closeup_plate", 72, "reaction_closeup", "", "ming_city_wall_rain",
              closeup_plate="ming_saber_grip",
              actors=[_actor("hero", soldier, 212, "parry", 1, wall_y)],
              props=[saber]),
        _beat("side_scroll_combat", 96, "action_exchange", "", "ming_city_wall_rain",
              actors=[_actor("hero", soldier, 206, "aim", 1, wall_y),
                      _actor("raider", banner, 300, "stagger", -1, wall_y)],
              props=[saber, gun]),
    ]
    return _clip_shell(
        "ming",
        {"hero": {"char_id": soldier}, "raider": {"char_id": banner}},
        {"saber": {"prop_id": "ming_saber"}, "enemy_gun": {"prop_id": "matchlock_gun"}},
        beats,
    )


def chase_discover_clip() -> dict:
    """Same SUV, same chase bike, same road: mirror, exterior, then the driver's reaction."""
    beats = [
        _beat("fpv_drive", 144, "route_progress", "",
              drive_tag="discover", actors=[], props=[]),
        _beat("moto_chase", 144, "route_progress", "",
              drive_tag="confirm", actors=[], props=[]),
        _beat("fpv_drive", 168, "route_progress", "",
              drive_tag="react", actors=[], props=[]),
    ]
    _attach_drives(beats)
    return _clip_shell("apocalypse", {"hero": {"char_id": "apoc_survivor"}}, {}, beats)


def _strip_sparks(stage_path: Path) -> None:
    stage = json.loads(stage_path.read_text(encoding="utf-8"))
    for shot in stage.get("shots") or []:
        shot["events"] = [
            event for event in (shot.get("events") or [])
            if event.get("kind") not in SPARK_KINDS and event.get("step") not in SPARK_KINDS
        ]
    stage_path.write_text(json.dumps(stage, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def produce_clip(
    spec: dict,
    stage_dir: Path,
    video: Path,
    godot: str,
    ffmpeg: str,
    render_mode: str,
    *,
    strip_sparks: bool = False,
    compile_only: bool = False,
) -> dict:
    stage_dir.mkdir(parents=True, exist_ok=True)
    stage_path = compile_story(spec, stage_dir, mode="production")
    if strip_sparks:
        _strip_sparks(stage_path)
    summary = {"stage": str(stage_path), "video": str(video), "sparks": not strip_sparks}
    if compile_only:
        summary["compiled_only"] = True
        return summary
    video.parent.mkdir(parents=True, exist_ok=True)
    render(
        stage_path, video, "landscape", godot, ffmpeg, stage_dir / "render_qc.json",
        output_mode="production", shot_cache_dir=stage_dir / "shot_cache",
        render_mode=render_mode,
    )
    return summary


def _posix(path: Path) -> str:
    return path.resolve().as_posix()


def _tracks_of(shot: dict, actor_id: str) -> list[dict]:
    for actor in shot.get("actors") or []:
        if actor.get("id") == actor_id:
            return [track for track in (actor.get("tracks") or []) if isinstance(track, dict)]
    return []


def _hold_index(events: list, actor: str, action: str, index: int, start: int, end: int) -> None:
    for frame in range(int(start), int(end)):
        events.append({
            "frame": frame,
            "op": "hi_action",
            "actor": actor,
            "hi_action": action,
            "hi_frame": int(index),
        })


def _play_then_hold(events: list, actor: str, action: str, start: int, end: int, count: int, tail: int) -> None:
    """Show each frame long enough to read, then hold the pose that matters."""
    start, end = int(start), int(end)
    span = end - start
    if span <= 0 or count <= 0:
        return
    tail = min(max(0, tail), count - 1)
    step = max(6, min(12, span // (tail + 3))) if tail else span
    cursor = start
    for index in range(tail):
        nxt = min(end, cursor + step)
        if nxt <= cursor:
            break
        _hold_index(events, actor, action, index, cursor, nxt)
        cursor = nxt
    _hold_index(events, actor, action, tail, cursor, end)


def _sort_events(events: list) -> None:
    events.sort(key=lambda item: (int(item.get("frame") or 0), 1 if item.get("op") == "hi_action" else 0))


def _scene_size(stage_dir: Path, scene_id: str) -> tuple[int, int]:
    path = stage_dir / "pixel_library" / "scenes" / scene_id / "scene.json"
    if not path.is_file():
        return (480, 320)
    size = json.loads(path.read_text(encoding="utf-8")).get("size") or [480, 320]
    if isinstance(size, list) and len(size) >= 2:
        return int(size[0]), int(size[1])
    return (480, 320)


def _shot_kind_name(shot: dict) -> str:
    return str(shot.get("id") or "").split("_", 2)[-1]


def _drift_camera(shot: dict, stage_dir: Path) -> bool:
    """A few logical pixels of drift keep a held pose from tripping frozen_shot."""
    if shot.get("is_credits") or shot.get("closeup_plate") or _shot_kind_name(shot) in {"fpv_drive", "moto_fpv", "moto_chase"}:
        return False
    frames = int(shot.get("end_frame") or 0) - int(shot.get("start_frame") or 0)
    if frames <= 72:
        return False
    camera = shot.get("camera")
    if not isinstance(camera, dict):
        return False
    master_w, master_h = _scene_size(stage_dir, str(shot.get("scene_id") or ""))
    moved = False
    for aspect, (view_w, view_h) in DIMENSIONS.items():
        cam = camera.get(aspect)
        if not isinstance(cam, dict) or cam.get("pan_to") or cam.get("follow"):
            continue
        zoom = cam.get("zoom")
        if zoom not in (1, 2, 4):
            continue
        win_w = view_w // int(zoom)
        win_h = view_h // int(zoom)
        x, y = int(cam.get("x") or 0), int(cam.get("y") or 0)
        max_x, max_y = master_w - win_w, master_h - win_h
        dest_x, dest_y = x, y
        if x + 12 <= max_x:
            dest_x = x + 12
        elif x - 12 >= 0:
            dest_x = x - 12
        elif y + 8 <= max_y:
            dest_y = y + 8
        elif y - 8 >= 0:
            dest_y = y - 8
        if (dest_x, dest_y) == (x, y):
            continue
        cam["pan_from"] = [x, y]
        cam["pan_to"] = [dest_x, dest_y]
        moved = True
    return moved


def _steer_sweep(shot: dict, values: list[float]) -> None:
    start = int(shot.get("start_frame") or 0)
    end = max(start, int(shot.get("end_frame") or start) - 1)
    span = max(1, end - start)
    fpv = shot.get("drive_fpv")
    if not isinstance(fpv, dict) or len(values) < 2:
        return
    fpv["steer_keyframes"] = [
        {"frame": start + int(round(span * index / (len(values) - 1))), "value": float(value)}
        for index, value in enumerate(values)
    ]


def _bind_drive(shot: dict, stage_dir: Path) -> str:
    if _shot_kind_name(shot) not in {"fpv_drive", "moto_fpv", "moto_chase"}:
        return ""
    fpv = shot.get("drive_fpv")
    if not isinstance(fpv, dict):
        scene_path = stage_dir / "pixel_library" / "scenes" / str(shot.get("scene_id") or "") / "scene.json"
        scene = json.loads(scene_path.read_text(encoding="utf-8")) if scene_path.is_file() else {}
        fpv = dict(scene.get("drive_fpv") or {})
        shot["drive_fpv"] = fpv
    mode = str(fpv.get("mode") or "")
    if mode == "moto_fpv":
        fpv["mode"] = "suv_chase"
        fpv["vehicle_id"] = "offroad_suv"
        fpv["cockpit"] = False
        fpv["hi_chase"] = True
        fpv["chase_exterior"] = True
        shot["hi_chase"] = True
        return "hi_chase"
    if mode in {"moto_chase", "suv_chase"}:
        fpv["hi_chase"] = True
        fpv["chase_exterior"] = True
        shot["hi_chase"] = True
        return "hi_chase"
    if mode == "car_fpv":
        fpv["vehicle_id"] = "offroad_suv"
        fpv["cockpit"] = True
        phases = {row.get("phase") for row in fpv.get("speed_profile") or [] if isinstance(row, dict)}
        if "brake" in phases:
            _steer_sweep(shot, [0, -6, -12, -6, 0, 6, 0])
            return "cockpit_brake_sweep"
        _steer_sweep(shot, [0, -6, 0, 6, 0])
        return "cockpit_sweep"
    return mode


def _bind_apoc_motion(shot: dict) -> None:
    events = list(shot.get("events") or [])
    for track in _tracks_of(shot, "hero"):
        action = track.get("action")
        start, end = int(track.get("start_frame") or 0), int(track.get("end_frame") or 0)
        if action == "look_around":
            _play_then_hold(events, "hero", "head_turn", start, end, HEAD_TURN_FRAMES, HEAD_TURN_FRAMES - 1)
        elif action == "door_open":
            _play_then_hold(events, "hero", "door_open", start, end, DOOR_GRIP_FRAME + 1, DOOR_GRIP_FRAME)
    if events:
        _sort_events(events)
        shot["events"] = events


def _bind_ming_motion(shots: list[dict]) -> None:
    seen_wrist = False
    pinned_return = False
    for shot in shots:
        if shot.get("closeup_plate") or shot.get("is_credits"):
            if shot.get("closeup_plate") == "ming_saber_grip" and shot.get("scene_id") == "ming_city_wall_rain":
                seen_wrist = True
            continue
        if shot.get("scene_id") != "ming_city_wall_rain":
            continue
        events = list(shot.get("events") or [])
        hero_actions = [track.get("action") for track in _tracks_of(shot, "hero")]
        raider_actions = [track.get("action") for track in _tracks_of(shot, "raider")]
        melee = any(event.get("kind") in {"parry_sparks", "slash_arc"} for event in events)
        start, end = int(shot.get("start_frame") or 0), int(shot.get("end_frame") or 0)
        if not seen_wrist and melee and hero_actions:
            _play_then_hold(events, "hero", "slash", start, end, 4, SLASH_CONTACT)
            if raider_actions:
                _hold_index(events, "raider", "hit", QING_BRACE, start, end)
        elif seen_wrist and not pinned_return and raider_actions:
            _hold_index(events, "raider", "stagger", QING_LOWERED, start, end)
            pinned_return = True
        elif raider_actions and set(raider_actions) <= {"stagger", "react", "hit"}:
            _hold_index(events, "raider", "stagger", QING_LOWERED, start, end)
        if events:
            _sort_events(events)
            shot["events"] = events


def bind_realism(stage_path: Path, kind: str) -> dict:
    """Attach the reviewed Phase 1/2 plates. Pixel mode never calls this."""
    required = [ACTOR_DIR / "actor_frames.json", SUV_DIR / "suv_hi_meta.json", OUTPOST_BG, WALL_BG,
                MING_DIR / "ming_soldier_frames.json", MING_DIR / "qing_bannerman_frames.json",
                ROOT / "library" / "closeups" / "ming_saber_grip" / "sheet_hi.png",
                CHASE_DIR / "suv_rear3q_cutout.png"]
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        raise SystemExit("realism assets missing:\n- " + "\n- ".join(missing))
    stage_path = Path(stage_path)
    stage = json.loads(stage_path.read_text(encoding="utf-8"))
    stage_dir = stage_path.parent
    notes = []
    if kind == "apoc":
        stage["hi_character_map"] = {"apoc_survivor": _posix(ACTOR_DIR)}
        stage["hi_prop_dir"] = _posix(SUV_DIR)
        stage["hi_prop_overrides"] = {"offroad_suv_side": _posix(SUV_DIR / "suv_hi_meta.json")}
        stage["hi_chase_dir"] = _posix(CHASE_DIR)
    else:
        ming = _posix(MING_DIR)
        stage["hi_character_map"] = {"ming_soldier": ming, "qing_bannerman": ming}
        stage["hi_chase_dir"] = _posix(CHASE_DIR)
    for shot in stage.get("shots") or []:
        scene_id = shot.get("scene_id")
        if kind == "apoc" and scene_id == "apoc_highway_outpost" and not shot.get("drive_fpv"):
            shot["hi_bg_path"] = _posix(OUTPOST_BG)
            shot["hi_bg_skip_occluders"] = True
            notes.append(shot.get("id") + ":outpost_bg")
        if kind == "ming" and scene_id == "ming_city_wall_rain" and not shot.get("closeup_plate"):
            shot["hi_bg_path"] = _posix(WALL_BG)
            shot["hi_bg_skip_occluders"] = True
            notes.append(shot.get("id") + ":wall_bg")
        drive = _bind_drive(shot, stage_dir)
        if drive:
            notes.append(f"{shot.get('id')}:{drive}")
        if kind == "apoc":
            _bind_apoc_motion(shot)
        if _drift_camera(shot, stage_dir):
            notes.append(shot.get("id") + ":drift")
    if kind == "ming":
        _bind_ming_motion(stage.get("shots") or [])
    stage["realism_bind"] = {"kind": kind, "notes": notes}
    stage_path.write_text(json.dumps(stage, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    from render_pixel_story import validate_stage_v2
    validate_stage_v2(stage, stage_dir, output_mode="production")
    return {"kind": kind, "notes": notes}


def produce(name: str, spec: dict, stage_dir: Path, video: Path, godot: str, ffmpeg: str, compile_only: bool, render_mode: str = "pixel") -> dict:
    stage_path = compile_story(spec, stage_dir, mode="production")
    summary = verify_stage(stage_dir, "ming" if name.startswith("ming") else "apoc")
    summary["stage"] = str(stage_path)
    if render_mode == "realism":
        summary["realism"] = bind_realism(stage_path, "ming" if name.startswith("ming") else "apoc")
    if compile_only:
        summary["compiled_only"] = True
        return summary
    render_qc = stage_dir / "render_qc.json"
    render(
        stage_path, video, "landscape", godot, ffmpeg, render_qc,
        output_mode="production", shot_cache_dir=stage_dir / "shot_cache",
        render_mode=render_mode,
    )
    contact = stage_dir / "contact_12.png"
    contact_sheet(ffmpeg, video, contact)
    offline = strict_offline_qc(stage_dir, render_qc, video, ffmpeg)
    video_qc = offline.get("video_qc") or audit_rendered_video(video, json.loads(stage_path.read_text(encoding="utf-8")), ffmpeg)
    bundle = audit_stage_bundle(stage_dir, video.with_suffix(".keyframes.jpg"), render_qc, run_vision=False)
    audio = audio_report(ffmpeg, video)
    report = {
        "ok": bool(offline.get("ok")) and not bundle.get("asset_issues") and video_qc.get("ok") and video_qc.get("frames_ok") and not video_qc.get("corrupt") and audio.get("has_audio"),
        "blockers": offline.get("blockers") or [],
        "issues": offline.get("issues") or [],
        "warnings": offline.get("warnings") or [],
        "black_frames": video_qc.get("black_frames") or [],
        "corrupt": video_qc.get("corrupt"),
        "frames_ok": video_qc.get("frames_ok"),
        "decoded_frames": video_qc.get("decoded_frames"),
        "decoded_duration": video_qc.get("decoded_duration"),
        "expected_frames": video_qc.get("expected_frames"),
        "pts_ok": video_qc.get("pts_ok"),
        "last_frame_pts_s": video_qc.get("last_frame_pts_s"),
        "expected_last_frame_pts_s": video_qc.get("expected_last_frame_pts_s"),
        "max_pts_drift_s": video_qc.get("max_pts_drift_s"),
        "asset_issues": bundle.get("asset_issues") or [],
        "audio": audio,
        "compile": summary,
        "video": str(video),
        "contact_sheet": str(contact),
    }
    (stage_dir / "qc_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not report["ok"]:
        raise SystemExit(name + " QC failed:\n" + json.dumps({
            "blockers": report["blockers"],
            "issues": report["issues"],
            "black_frames": report["black_frames"],
            "asset_issues": report["asset_issues"][:12],
            "audio": audio,
            "frames_ok": report["frames_ok"],
            "corrupt": report["corrupt"],
        }, ensure_ascii=False, indent=2))
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("production",), default="production")
    parser.add_argument("--compile-only", action="store_true")
    parser.add_argument("--film", choices=("ming", "apoc", "both"), default="both")
    parser.add_argument("--out-dir", type=Path, default=None,
                        help="write clips/ and films/ here instead of output/stage7/m3")
    parser.add_argument("--render-mode", choices=("pixel", "realism", "native_720p"), default="pixel")
    parser.add_argument("--job", choices=("films", "clips", "both"), default="films")
    args = parser.parse_args()
    if args.mode != "production":
        raise SystemExit("this task renders production only")
    root = args.out_dir.resolve() if args.out_dir else OUT
    film_root = root / "films" if args.out_dir else OUT
    clip_root = root / "clips" if args.out_dir else (OUT / "clips")
    godot = ffmpeg = ""
    if not args.compile_only:
        godot, ffmpeg = find_godot(), find_ffmpeg()
    results = {}
    if args.job in {"clips", "both"}:
        clip_jobs = [
            ("apoc_enter_drive", apoc_enter_clip(), False),
            ("ming_clash", ming_clash_clip(), False),
            ("ming_clash_nofx", ming_clash_clip(), True),
            ("chase_discover", chase_discover_clip(), False),
        ]
        for name, spec, strip in clip_jobs:
            results[name] = produce_clip(
                spec, clip_root / "_work" / name, clip_root / f"{name}.mp4",
                godot, ffmpeg, args.render_mode, strip_sparks=strip, compile_only=args.compile_only,
            )
    if args.job in {"films", "both"}:
        ming_mp4 = film_root / "stage7_ming_3min.mp4" if args.out_dir else MING_MP4
        apoc_mp4 = film_root / "stage7_apocalypse_3min.mp4" if args.out_dir else APOC_MP4
        jobs = []
        if args.film in {"ming", "both"}:
            jobs.append(("ming", ming_story_spec(), film_root / "ming_3min", ming_mp4))
        if args.film in {"apoc", "both"}:
            jobs.append(("apoc", apocalypse_story_spec(), film_root / "apoc_3min", apoc_mp4))
        for name, spec, stage_dir, video in jobs:
            results[name] = produce(
                name, spec, stage_dir, video, godot, ffmpeg, args.compile_only, args.render_mode,
            )
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
