#!/usr/bin/env python3
"""Pixel-only Stage 7 films: every shot is rendered at 320x180 logical and scaled 4x.

    python make_pixel_fix_films.py --job apoc         # the 3-minute wasteland film
    python make_pixel_fix_films.py --job ming         # the 3-minute Ming film
    python make_pixel_fix_films.py --job apoc --beats 6-11   # only those beats, as a clip
    python make_pixel_fix_films.py --job probe        # short walk-through of the five side scenes
    python make_pixel_fix_films.py --job enter_clip   # walk up, open the door, get in, drive, arrive, get out

Output goes to output/stage7/pixel_fix/. Nothing under the earlier stage7 folders is touched.

Shots that need frame-exact choreography (the car door) are compiled as plain beats and then
rewritten in the stage file: the compiler lays out time, assets and audio, the rewrite sets
tracks, prop events and a camera shared by the shots on either side of a hand-off.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from make_stage7_3min_films import _actor, _attach_drives, _beat, _clip_shell, _gun, _melee, _prop, audio_report
from qc.auto_qc import audit_rendered_video
from render_night_stop import find_ffmpeg, find_godot
from render_pixel_story import render
from story_grammar import compile_story

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "stage7" / "pixel_fix"
LIBRARY = ROOT / "library"
RENDER_MODE = "pixel"
FPS = 24
SUV = "wasteland_suv_side"
HERO_CAB = "wasteland_suv"     # library/vehicles pack for the view from the hero's driving seat
HERO = "apoc_survivor"
RAIDER = "apoc_raider"
SOLDIER = "ming_soldier"
BANNERMAN = "qing_bannerman"
GROUND_Y = 298
MING_Y = 296
CAMERA_Y = 140
FILM_FRAMES = 4236  # plus the 84-frame credits the compiler appends: 180 s
HELD = 100000       # an anim_offset past any one-shot action: the track shows its last frame


# ---------------------------------------------------------------- stage rewriting

def _suv_meta() -> dict:
    return json.loads((LIBRARY / "props" / SUV / "prop.json").read_text(encoding="utf-8"))


def _action_meta(char_id: str, action: str) -> dict:
    doc = json.loads((LIBRARY / "characters" / char_id / "character.json").read_text(encoding="utf-8"))
    return doc["actions"][action]


def fixed_camera(x: int, y: int = CAMERA_Y) -> dict:
    return {"landscape": {"zoom": 1, "x": x, "y": y}, "portrait": {"zoom": 1, "x": x + 70, "y": 0}}


def tight_camera(x: int, ground_y: int) -> dict:
    """A 2x two-shot: a 160x90 window whose bottom edge sits just under the actors' feet."""
    y = ground_y - 82
    return {"landscape": {"zoom": 2, "x": x, "y": y}, "portrait": {"zoom": 2, "x": x + 35, "y": 150}}


def pan_camera(x0: int, x1: int, y: int = CAMERA_Y) -> dict:
    camera = fixed_camera(x0, y)
    camera["landscape"]["pan_from"] = [x0, y]
    camera["landscape"]["pan_to"] = [x1, y]
    return camera


class Walk:
    """Builds one actor's tracks for a shot: each step starts where the last one ended."""

    def __init__(self, char_id: str, start_frame: int, x: int, y: int = GROUND_Y, facing: int = -1) -> None:
        self.char_id = char_id
        self.cursor = start_frame
        self.x = x
        self.y = y
        self.facing = facing
        self.tracks: list[dict] = []

    def _add(self, action: str, frames: int, dx: int, **extra) -> "Walk":
        if frames <= 0:
            return self
        end_x = self.x + dx
        self.tracks.append({
            "start_frame": self.cursor,
            "end_frame": self.cursor + frames,
            "action": action,
            "dir": "side",
            "facing": self.facing,
            "from": [self.x, self.y],
            "to": [end_x, self.y],
            **extra,
        })
        self.cursor += frames
        self.x = end_x
        return self

    def hold(self, action: str, frames: int, **extra) -> "Walk":
        return self._add(action, frames, 0, **extra)

    def play(self, action: str, times: int = 1) -> "Walk":
        """A stationary action for exactly as long as its animation runs."""
        spec = _action_meta(self.char_id, action)
        return self.hold(action, round(spec["frames"] * FPS / spec["fps"]) * times)

    def move(self, action: str, frames: int) -> "Walk":
        """Locomotion over `frames` film frames at the speed the sprite sheet was drawn for."""
        spec = _action_meta(self.char_id, action)
        distance = round(spec["stride_px"] * spec["fps"] * frames / FPS)
        return self._add(action, frames, self.facing * distance)

    def once(self, action: str) -> "Walk":
        """A one-shot locomotion action (walk_start, walk_stop) played through exactly once."""
        spec = _action_meta(self.char_id, action)
        return self.move(action, round(spec["frames"] * FPS / spec["fps"]))

    def until(self, end_frame: int, action: str = "idle") -> list[dict]:
        if end_frame > self.cursor:
            self.hold(action, end_frame - self.cursor)
        if self.cursor != end_frame:
            raise ValueError(f"tracks end at {self.cursor}, shot ends at {end_frame}")
        return self.tracks


def plan(char_id: str, x: int, facing: int, *steps, y: int = GROUND_Y):
    """One actor's choreography for a shot, as steps played in order from (x, y).

    ("hold", action, frames)   stand still in an action
    ("play", action[, times])  a stationary action for its natural length
    ("walk", frames) / ("run", frames)   locomotion at the speed the sprites were drawn for
    ("once", action)           walk_start / walk_stop / run_stop, played through once
    ("face", +1 | -1)          turn around
    ("rest", action)           what to do until the shot ends (default idle)
    ("lie",)                   a body: the last frame of die for the whole shot
    """
    def build(start: int, end: int) -> list[dict]:
        walk = Walk(char_id, start, x, y, facing)
        rest = "idle"
        for step in steps:
            kind = step[0]
            if kind == "hold":
                walk.hold(step[1], step[2])
            elif kind == "play":
                walk.play(step[1], step[2] if len(step) > 2 else 1)
            elif kind in ("walk", "run"):
                walk.move(kind, step[1])
            elif kind == "once":
                walk.once(step[1])
            elif kind == "face":
                walk.facing = step[1]
            elif kind == "rest":
                rest = step[1]
            elif kind == "lie":
                walk.hold("die", end - walk.cursor, anim_offset=HELD)
            else:
                raise ValueError(f"unknown step {step!r}")
        return walk.until(end, rest)
    return build


def direct(camera: int | None = None, pan: tuple[int, int] | None = None, card_at: int | None = None,
           tight: tuple[int, int] | None = None, **actors):
    """Shot editor: a fixed, panning or tight (x, ground_y) camera, and plan() tracks for the actors named."""
    def edit(shot: dict) -> None:
        start, end = shot["start_frame"], shot["end_frame"]
        listed = {actor["id"]: actor for actor in shot["actors"]}
        for actor_id, build in actors.items():
            listed[actor_id]["tracks"] = build(start, end)
        if tight is not None:
            shot["camera"] = tight_camera(*tight)
        elif pan is not None:
            shot["camera"] = pan_camera(*pan)
        elif camera is not None:
            shot["camera"] = fixed_camera(camera)
        if card_at is not None:
            for event in shot["events"]:
                if event.get("op") == "card":
                    event["frame"] = start + card_at
    return edit


def rewrite(stage_path: Path, edits: dict) -> None:
    """Apply {shot index: callable(shot)} to a compiled stage and keep its events in frame order."""
    stage = json.loads(stage_path.read_text(encoding="utf-8"))
    for index, edit in edits.items():
        shot = stage["shots"][index]
        edit(shot)
        shot["events"] = sorted(shot.get("events") or [], key=lambda event: event["frame"])
    stage_path.write_text(json.dumps(stage, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def produce(name: str, spec: dict, edits: dict, godot: str, ffmpeg: str, folder: str) -> dict:
    stage_dir = OUT / folder / name
    video = OUT / folder / f"{name}.mp4"
    stage_dir.mkdir(parents=True, exist_ok=True)
    stage_path = compile_story(spec, stage_dir, mode="production")
    if edits:
        rewrite(stage_path, edits)
    render(
        stage_path, video, "landscape", godot, ffmpeg, stage_dir / "render_qc.json",
        output_mode="production", shot_cache_dir=stage_dir / "shot_cache", render_mode=RENDER_MODE,
    )
    return {"stage": str(stage_path), "video": str(video)}


# ---------------------------------------------------------------- car door choreography

def door_frames() -> int:
    """Film frames the baked enter/exit sequence runs for."""
    seq = _suv_meta()["door_sequence"]
    return round(seq["frames"] * FPS / seq["fps"])


def stand_x(suv_x: int) -> int:
    """Where the driver's feet are when the baked sequence starts or ends."""
    return suv_x + int(_suv_meta()["door_sequence"]["stand_offset"][0])


def door_walk_start(suv_x: int, walk_frames: int) -> int:
    """Where a walk of `walk_frames` plus the stopping step has to begin to end at the door."""
    stop = _action_meta(HERO, "walk_stop")
    walk = _action_meta(HERO, "walk")
    stop_frames = round(stop["frames"] * FPS / stop["fps"])
    travel = round(walk["stride_px"] * walk["fps"] * walk_frames / FPS)
    travel += round(stop["stride_px"] * stop["fps"] * stop_frames / FPS)
    return stand_x(suv_x) + travel


def approach_door(suv_x: int, camera_x: int, walk_frames: int = 72, lead_frames: int = 0,
                  lead_action: str = "alert_idle", lead_facing: int = 1):
    """The live actor walks up to the driver door and stops in the baked sequence's first pose.

    With lead_frames he first holds lead_action facing lead_facing, then turns to the car.
    """
    def edit(shot: dict) -> None:
        start, end = shot["start_frame"], shot["end_frame"]
        steps = Walk(HERO, start, door_walk_start(suv_x, walk_frames), facing=lead_facing)
        steps.hold(lead_action, lead_frames)
        steps.facing = -1
        steps.move("walk", walk_frames).once("walk_stop")
        shot["actors"] = [{"id": "hero", "tracks": steps.until(end)}]
        shot["props"] = [{"id": "suv", "state": "default", "at": [suv_x, GROUND_Y]}]
        shot["camera"] = fixed_camera(camera_x)
    return edit


def enter_and_leave(suv_x: int, camera_x: int, exit_x: int = -150, leave_frames: int | None = None,
                    card_at: int | None = None, lights: bool = False):
    """The baked driver opens the door and climbs in, then the car pulls out.

    lights: only after dark. The lamps come on before it moves and stay on as it leaves.
    leave_frames caps how long the pull-out takes; the rest of the shot is the empty road.
    """
    def edit(shot: dict) -> None:
        start, end = shot["start_frame"], shot["end_frame"]
        seated = start + door_frames()
        lamps_on = seated + 8
        go = lamps_on + 16
        if card_at is not None:
            for event in shot.get("events") or []:
                if event.get("op") == "card":
                    event["frame"] = start + card_at
        shot["actors"] = []
        shot["props"] = [{"id": "suv", "state": "default", "at": [suv_x, GROUND_Y]}]
        shot["events"] = list(shot.get("events") or []) + [
            {"frame": start, "op": "prop_state", "prop": "suv", "state": "enter_seq"},
            {"frame": lamps_on, "op": "prop_state", "prop": "suv",
             "state": "headlights_on" if lights else "occupied"},
            {"frame": go, "op": "prop_state", "prop": "suv",
             "state": "driving_lights" if lights else "driving"},
            {"frame": go, "op": "prop_move", "prop": "suv", "to": [exit_x, GROUND_Y],
             "frames": max(1, min(end - go, leave_frames or end - go)), "ease": "in"},
        ]
        shot["camera"] = fixed_camera(camera_x)
    return edit


def arrive_and_exit(suv_x: int, camera_x: int, from_x: int, roll_frames: int = 60, lights: bool = False):
    """The car rolls in and stops, the baked driver opens the door and steps down.

    lights: only after dark. They go off when the car has stopped.
    """
    def edit(shot: dict) -> None:
        start, end = shot["start_frame"], shot["end_frame"]
        door = end - door_frames()
        if door < start + roll_frames + 6:
            raise ValueError("arrive_and_exit: the shot is too short for the roll-in plus the door sequence")
        shot["actors"] = []
        shot["props"] = [{"id": "suv", "state": "driving_lights" if lights else "driving",
                          "at": [from_x, GROUND_Y]}]
        shot["events"] = list(shot.get("events") or []) + [
            {"frame": start, "op": "prop_move", "prop": "suv", "to": [suv_x, GROUND_Y],
             "frames": roll_frames, "ease": "out"},
            {"frame": start + roll_frames, "op": "prop_state", "prop": "suv",
             "state": "headlights_on" if lights else "occupied"},
            {"frame": start + roll_frames + 10, "op": "prop_state", "prop": "suv", "state": "occupied"},
            {"frame": door, "op": "prop_state", "prop": "suv", "state": "exit_seq"},
        ]
        shot["camera"] = fixed_camera(camera_x)
    return edit


def walk_from_door(suv_x: int, camera_x: int, walk_frames: int = 72):
    """The live actor takes over from the baked sequence's last pose and walks on past the bonnet."""
    def edit(shot: dict) -> None:
        start, end = shot["start_frame"], shot["end_frame"]
        steps = Walk(HERO, start, stand_x(suv_x))
        steps.hold("idle", 10).once("walk_start").move("walk", walk_frames).once("walk_stop")
        shot["actors"] = [{"id": "hero", "tracks": steps.until(end)}]
        shot["props"] = [{"id": "suv", "state": "default", "at": [suv_x, GROUND_Y]}]
        shot["camera"] = fixed_camera(camera_x)
    return edit


# ---------------------------------------------------------------- jobs

def probe_apoc() -> dict:
    """The hero crosses the outpost, then the ruined street. No captions."""
    beats = [
        _beat("establish_wide", 96, "establish_space", "", "apoc_highway_outpost",
              actors=[_actor("hero", HERO, 300, "look_around", 1, GROUND_Y)],
              props=[_prop("suv", SUV, at=[470, GROUND_Y])]),
        _beat("side_scroll_combat", 168, "tension_probe", "", "apoc_highway_outpost",
              actors=[_actor("hero", HERO, 60, "walk", 1, GROUND_Y)],
              props=[_prop("suv", SUV, at=[470, GROUND_Y])]),
        _beat("side_scroll_combat", 144, "route_progress", "", "apoc_ruined_street",
              actors=[_actor("hero", HERO, 520, "run", -1, GROUND_Y)],
              props=[]),
    ]
    return _clip_shell("apocalypse", {"hero": {"char_id": HERO}}, {"suv": {"prop_id": SUV}}, beats)


def probe_ming() -> dict:
    """The soldier walks the street, stands at the gate with the bannerman, then reaches the dock."""
    soldier, banner = "ming_soldier", "qing_bannerman"
    saber = _prop("saber", "ming_saber", holder="hero")
    gun = _prop("enemy_gun", "matchlock_gun", holder="raider")
    beats = [
        _beat("establish_wide", 96, "establish_space", "", "ming_city_wall_rain",
              actors=[_actor("hero", soldier, 250, "alert_idle", 1, 296),
                      _actor("raider", banner, 400, "aim_rifle", -1, 296)],
              props=[saber, gun]),
        _beat("side_scroll_combat", 144, "tension_probe", "", "ming_street_night",
              actors=[_actor("hero", soldier, 80, "walk", 1, 296)], props=[saber]),
        _beat("side_scroll_combat", 120, "route_progress", "", "ming_river_dock",
              actors=[_actor("hero", soldier, 560, "walk", -1, 296)], props=[saber]),
    ]
    return _clip_shell(
        "ming",
        {"hero": {"char_id": soldier}, "raider": {"char_id": banner}},
        {"saber": {"prop_id": "ming_saber"}, "enemy_gun": {"prop_id": "matchlock_gun"}},
        beats,
    )


def enter_clip() -> tuple[dict, dict]:
    """Outpost: walk to the car, get in, pull out. Road. Ruined street: pull in, get out, walk on."""
    out_x, out_cam = 250, 90
    street_x, street_cam = 300, 150
    parked = _prop("suv", SUV, at=[out_x, GROUND_Y])
    beats = [
        _beat("establish_wide", 96, "establish_space", "", "apoc_highway_outpost",
              actors=[_actor("hero", HERO, 420, "idle", -1, GROUND_Y)], props=[parked]),
        _beat("standoff_dialogue", 132, "vehicle_transition", "", "apoc_highway_outpost",
              actors=[], props=[parked]),
        _beat("fpv_drive", 120, "route_progress", "", drive_tag="suv_yaw", actors=[], props=[]),
        _beat("standoff_dialogue", 136, "vehicle_transition", "", "apoc_ruined_street",
              actors=[], props=[_prop("suv", SUV, at=[street_x, GROUND_Y])]),
        _beat("establish_wide", 108, "aftermath_payoff", "", "apoc_ruined_street",
              actors=[_actor("hero", HERO, stand_x(street_x), "idle", -1, GROUND_Y)],
              props=[_prop("suv", SUV, at=[street_x, GROUND_Y])]),
    ]
    _attach_drives(beats)
    spec = _clip_shell("apocalypse", {"hero": {"char_id": HERO}}, {"suv": {"prop_id": SUV}}, beats)
    edits = {
        0: approach_door(out_x, out_cam),
        1: enter_and_leave(out_x, out_cam),
        3: arrive_and_exit(street_x, street_cam, from_x=720),
        4: walk_from_door(street_x, street_cam),
    }
    return spec, edits


# ---------------------------------------------------------------- the wasteland film

def _loop(file: str, start: int, end: int, volume: float) -> dict:
    return {"file": file, "offset": start, "end_offset": end, "volume": volume, "loop": True}


def apoc_film() -> list[tuple[dict, object]]:
    """《末日生存 · 荒原突围》: (beat, shot editor) pairs, 4236 frames before the credits.

    One survivor, one car, one raider on a motorcycle. Outpost at dusk, the road, the old town at night.
    """
    out, town = "apoc_highway_outpost", "apoc_ruined_street"
    y = GROUND_Y
    out_suv, out_cam = 250, 90          # parked in front of the booth; camera that frames the door
    fight_cam = 290                     # car tail on the left, water tower on the right
    tail_x = door_walk_start(out_suv, 40)   # beside the rear wheel, one short walk from the door
    raider_x = 531
    town_suv, town_cam = 300, 150
    town_fight_cam = 300
    town_tail = door_walk_start(town_suv, 40)
    town_raider = 551
    barrel_x = 585

    rifle = _prop("rifle", "assault_rifle", holder="hero")
    enemy = _prop("enemy_rifle", "assault_rifle", holder="raider")

    def suv(x: int) -> dict:
        return _prop("suv", SUV, at=[x, y])

    def hero(x: int, action: str = "idle", facing: int = 1) -> dict:
        return _actor("hero", HERO, x, action, facing, y)

    def raider(x: int, action: str = "idle", facing: int = -1) -> dict:
        return _actor("raider", RAIDER, x, action, facing, y)

    booth_x = stand_x(out_suv) + 9 + 144 + 9   # where the walk from the door to the booth ends
    barrel = _prop("barrel", "explosive_barrel", at=[barrel_x, y])
    kill_shot = _gun(40, "hero", "raider", "hit", "rifle", fire=True)
    kill_shot.update({"kill": True, "barrel": "barrel"})

    pairs: list[tuple[dict, object]] = [
        # ---- the outpost, dusk
        (_beat("iso_vista", 168, "establish_space", "旧纪元第四百一十二天。荒原上，只剩一条公路还通着。",
               "iso_wasteland_stronghold", actors=[], props=[],
               pan_from=[16, 4], pan_to=[300, 160],
               events=[{"offset": 4, "op": "effect", "kind": "dust_haze", "frames": 156}],
               card={"kind": "title", "title": "末日生存 · 荒原突围", "text": "旧纪元第 412 天 · 废土公路", "frames": 84}),
         None),
        (_beat("establish_wide", 156, "vehicle_transition", "油表快见底的时候，他看见了路边的哨站。", out,
               actors=[], props=[suv(out_suv)],
               sfx=[_loop("suv_v8_loop.wav", 0, 62, 0.5)]),
         arrive_and_exit(out_suv, out_cam, from_x=530)),
        (_beat("standoff_dialogue", 144, "tension_probe", "岗亭的灯居然还亮着。他带上车门，朝那点光走过去。", out,
               actors=[hero(stand_x(out_suv), facing=-1)], props=[suv(out_suv)]),
         direct(pan=(out_cam, 230), hero=plan(
             HERO, stand_x(out_suv), -1,
             ("hold", "idle", 10), ("face", 1), ("once", "walk_start"), ("walk", 72), ("once", "walk_stop"),
             ("rest", "look_around")))),
        (_beat("establish_wide", 144, "tension_probe", "岗亭早被人翻空了。他只在油桶底下，摸到半壶汽油。", out,
               actors=[hero(booth_x)], props=[suv(out_suv)]),
         direct(camera=250, hero=plan(
             HERO, booth_x, 1,
             ("hold", "look_around", 30), ("play", "pickup_low"), ("hold", "idle", 20), ("play", "pickup_low"),
             ("rest", "look_around")))),
        (_beat("dramatic_tableau", 144, "tension_probe", "半壶油，够他再跑四十公里。", out,
               actors=[hero(booth_x, facing=-1)], props=[suv(out_suv)]),
         direct(camera=190, hero=plan(
             HERO, booth_x, -1,
             ("once", "walk_start"), ("walk", (booth_x - tail_x - 18) // 2), ("once", "walk_stop"),
             ("hold", "use", 64), ("rest", "idle")))),
        (_beat("closeup_plate", 96, "reaction_closeup", "风里多了一种声音。是引擎，却不是他的。", out,
               closeup_plate="apoc_survivor_eyes",
               actors=[hero(tail_x, "look_around")], props=[],
               sfx=[_loop("moto_sport_loop.wav", 10, 96, 0.3)]),
         None),
        (_beat("front_approach", 144, "reveal_threat", "一个掠夺者从水塔下面走出来，枪口已经抬平了。", out,
               actors=[hero(tail_x), raider(616)], props=[rifle, enemy, suv(out_suv)]),
         direct(camera=fight_cam,
                hero=plan(HERO, tail_x, 1, ("play", "draw_weapon"), ("hold", "alert_idle", 50), ("rest", "crouch_cover")),
                raider=plan(RAIDER, 616, -1, ("walk", 38), ("once", "walk_stop"), ("rest", "aim_rifle")))),
        (_beat("side_scroll_combat", 144, "action_exchange", "子弹一发接一发钉在车尾上。他跪在后轮边，数着对面的枪声。", out,
               actors=[hero(tail_x, "crouch_cover"), raider(raider_x, "aim_rifle")],
               props=[rifle, enemy, suv(out_suv)],
               attacks=[_gun(28, "raider", "hero", "miss", "enemy_rifle", fire=True),
                        _gun(86, "raider", "hero", "miss", "enemy_rifle", fire=True)]),
         direct(camera=fight_cam)),
        (_beat("closeup_plate", 84, "reaction_closeup", "数到第七声，对面停了。他拨开了保险。", out,
               closeup_plate="apoc_trigger_hand",
               actors=[hero(tail_x, "aim_rifle")], props=[rifle]),
         None),
        (_beat("melee_clash", 108, "action_exchange", "他探出身还了一枪。那人肩头一歪，栽进了水塔的铁架后面。", out,
               actors=[hero(tail_x, "aim_rifle"), raider(raider_x, "crouch_cover")],
               props=[rifle, enemy, suv(out_suv)],
               attacks=[_gun(26, "hero", "raider", "hit", "rifle", fire=True)]),
         direct(camera=fight_cam)),
        (_beat("standoff_dialogue", 96, "vehicle_transition", "趁这个空当，他把枪甩上肩，退向驾驶座。", out,
               actors=[hero(tail_x)], props=[suv(out_suv)]),
         approach_door(out_suv, out_cam, walk_frames=40, lead_frames=34)),
        (_beat("establish_wide", 144, "vehicle_transition", "车门刚关上，身后又是一梭子。他没有回头。", out,
               actors=[], props=[suv(out_suv)],
               sfx=[{"file": "rifle_burst.wav", "offset": 68, "volume": 0.55},
                    _loop("suv_v8_loop.wav", 76, 144, 0.55)]),
         enter_and_leave(out_suv, out_cam)),
        # ---- the road
        (_beat("fpv_drive", 168, "route_progress", "公路笔直地扎进荒原。他这才发觉，握着方向盘的手一直在抖。",
               drive_tag="suv_yaw", actors=[], props=[]), None),
        (_beat("fpv_drive", 168, "route_progress", "后视镜里多了一个黑点。那辆摩托追上来了。",
               drive_tag="discover", actors=[], props=[]), None),
        (_beat("moto_chase", 144, "route_progress", "骑手压低身子，把油门拧到了底。",
               drive_tag="chase_a", actors=[], props=[],
               lead=("wasteland_suv_rear", 1.75, [(0, 36.0), (143, 13.0)])), None),
        (_beat("fpv_drive", 168, "route_progress", "他瞥了一眼后视镜，一脚把刹车踩死。",
               drive_tag="react", actors=[], props=[],
               # the bike cannot stop: it comes past on the left and shoots ahead
               lead=("raider_moto_rear", -1.75, [(0, 0.5), (84, 0.5), (86, 2.6), (120, 16.0), (167, 46.0)])), None),
        (_beat("moto_fpv", 120, "route_progress", "摩托收不住，贴着车身窜了出去。",
               drive_tag="cruiser", actors=[], props=[]), None),
        (_beat("moto_chase", 144, "route_progress", "骑手在烟尘里掉过车头，又咬了上来。",
               drive_tag="chase_b", actors=[], props=[],
               lead=("wasteland_suv_rear", 1.75, [(0, 70.0), (143, 34.0)])), None),
        (_beat("fpv_drive", 168, "route_progress", "趁这个工夫，他拐下公路，穿过隧道钻进了旧镇。",
               drive_tag="suv_landmarks", actors=[], props=[]), None),
        # ---- the old town, night
        (_beat("standoff_dialogue", 144, "vehicle_transition", "旧镇只剩下几只烧着的油桶。他把车横在街心，下了车。", town,
               actors=[], props=[suv(town_suv)],
               sfx=[_loop("suv_v8_loop.wav", 0, 62, 0.5)]),
         arrive_and_exit(town_suv, town_cam, from_x=620, lights=True)),
        (_beat("establish_wide", 132, "tension_probe", "引擎声跟进了街口。那个人没有放弃。", town,
               actors=[hero(stand_x(town_suv), facing=-1)], props=[suv(town_suv)],
               sfx=[_loop("moto_sport_loop.wav", 30, 132, 0.32)]),
         direct(pan=(town_cam, 250), hero=plan(
             HERO, stand_x(town_suv), -1,
             ("hold", "idle", 10), ("face", 1), ("once", "walk_start"),
             ("walk", (town_tail - stand_x(town_suv) - 18) // 2), ("once", "walk_stop"),
             ("rest", "look_around")))),
        (_beat("closeup_plate", 84, "reaction_closeup", "他把步枪从肩上摘下来，重新顶上了火。", town,
               closeup_plate="apoc_trigger_hand",
               actors=[hero(town_tail, "aim_rifle")], props=[rifle]),
         None),
        (_beat("front_approach", 144, "reveal_threat", "摩托的大灯灭了。那人拖着一条胳膊走进火光里，枪口却没有抖。", town,
               actors=[hero(town_tail, "alert_idle"), raider(616)], props=[rifle, enemy, suv(town_suv), barrel]),
         direct(camera=town_fight_cam,
                hero=plan(HERO, town_tail, 1, ("rest", "alert_idle")),
                raider=plan(RAIDER, 616, -1, ("hold", "idle", 12), ("walk", 28), ("once", "walk_stop"),
                            ("rest", "aim_rifle")))),
        (_beat("standoff_dialogue", 132, "tension_probe", "“车留下，油留下。你可以走着离开。”", town,
               caption_kind="dialogue",
               actors=[hero(town_tail, "alert_idle"), raider(town_raider, "aim_rifle")],
               props=[rifle, enemy, suv(town_suv), barrel]),
         direct(camera=town_fight_cam,
                hero=plan(HERO, town_tail, 1, ("rest", "alert_idle")),
                raider=plan(RAIDER, town_raider, -1, ("hold", "aim_rifle", 16), ("play", "gesture_point", 2),
                            ("rest", "aim_rifle")))),
        (_beat("side_scroll_combat", 144, "action_exchange", "他的回答，是退到了车尾后面。后窗被打成了一张蛛网。", town,
               actors=[hero(town_tail, "crouch_cover"), raider(town_raider, "aim_rifle")],
               props=[rifle, enemy, suv(town_suv), barrel],
               attacks=[_gun(30, "raider", "hero", "miss", "enemy_rifle", fire=True),
                        _gun(88, "raider", "hero", "miss", "enemy_rifle", fire=True)]),
         direct(camera=town_fight_cam)),
        (_beat("melee_clash", 108, "action_exchange", "他刚探出身，左臂就挨了一枪。", town,
               actors=[hero(town_tail, "aim_rifle"), raider(town_raider, "aim_rifle")],
               props=[rifle, enemy, suv(town_suv), barrel],
               attacks=[_gun(24, "raider", "hero", "hit", "enemy_rifle", fire=True)]),
         direct(camera=town_fight_cam)),
        (_beat("closeup_plate", 84, "reaction_closeup", "血顺着袖口往下淌。他盯住了那人脚边的油桶。", town,
               closeup_plate="apoc_survivor_eyes",
               actors=[hero(town_tail, "aim_rifle")], props=[rifle]),
         None),
        (_beat("side_scroll_combat", 144, "action_exchange", "他只还了一枪。剩下的话，油桶替他说完了。", town,
               actors=[hero(town_tail, "aim_rifle"), raider(town_raider, "aim_rifle")],
               props=[rifle, enemy, suv(town_suv), barrel],
               attacks=[kill_shot]),
         direct(camera=town_fight_cam)),
        (_beat("dramatic_tableau", 156, "aftermath_payoff", "街上又静了下来，只有火还在烧。", town,
               actors=[hero(town_tail, "idle")], props=[rifle, suv(town_suv)]),
         direct(camera=230, hero=plan(
             HERO, town_tail, 1, ("hold", "aim_rifle", 30), ("play", "stagger"), ("rest", "idle")))),
        (_beat("standoff_dialogue", 120, "vehicle_transition", "他捂着胳膊走回车门。油还够，路还长。", town,
               actors=[hero(town_tail)], props=[suv(town_suv)]),
         approach_door(town_suv, town_cam, walk_frames=40, lead_frames=40, lead_action="look_around")),
        (_beat("establish_wide", 192, "aftermath_payoff", "只要车还能跑，这条路就没有尽头。", town,
               chapter_end=True, actors=[], props=[suv(town_suv)],
               sfx=[_loop("suv_v8_loop.wav", 76, 176, 0.55)],
               card={"kind": "title", "title": "荒原突围", "text": "第一章完", "frames": 72}),
         enter_and_leave(town_suv, town_cam, leave_frames=64, card_at=112, lights=True)),
    ]
    return pairs


APOC_CAST = {"hero": {"char_id": HERO}, "raider": {"char_id": RAIDER}}
APOC_PROPS = {
    "rifle": {"prop_id": "assault_rifle"},
    "enemy_rifle": {"prop_id": "assault_rifle"},
    "suv": {"prop_id": SUV},
    "barrel": {"prop_id": "explosive_barrel"},
}


# ---------------------------------------------------------------- the Ming film

def ming_film() -> list[tuple[dict, object]]:
    """《南明旧事 · 孤城雨夜》: (beat, shot editor) pairs, 4236 frames before the credits.

    One soldier left behind to hold a postern gate until the last ferry is clear of the river.
    """
    dock, street, gate = "ming_river_dock", "ming_street_night", "ming_city_wall_rain"
    y = MING_Y
    gate_cam = 150            # the postern sits right of centre, the hitching post near the right edge
    saber = _prop("saber", "ming_saber", holder="hero")
    gun = _prop("enemy_gun", "matchlock_gun", holder="raider")

    def hero(x: int, action: str = "idle", facing: int = 1) -> dict:
        return _actor("hero", SOLDIER, x, action, facing, y)

    def foe(x: int, action: str = "aim_rifle", facing: int = -1) -> dict:
        return _actor("raider", BANNERMAN, x, action, facing, y)

    def me(x: int, facing: int, *steps):
        return plan(SOLDIER, x, facing, *steps, y=y)

    def him(x: int, *steps):
        return plan(BANNERMAN, x, -1, *steps, y=y)

    def clash(frames: int, caption: str, kind: str, hero_x: int, foe_x: int, attack: dict,
              tight_x: int | None = None) -> tuple[dict, object]:
        framing = direct(camera=gate_cam) if tight_x is None else direct(tight=(tight_x, y))
        return (_beat(kind, frames, "action_exchange", caption, gate,
                      actors=[hero(hero_x, "aim"), foe(foe_x)], props=[saber, gun], attacks=[attack]),
                framing)

    pier_x, gate_x, foe_x, body_x = 341, 248, 345, 360
    killing_cut = _melee(22, "hero", "raider", "hit", "saber")
    killing_cut["kill"] = True

    pairs: list[tuple[dict, object]] = [
        # ---- the dock
        (_beat("establish_wide", 168, "establish_space", "最后一条渡船在雾里起了锚。船上是全城的老弱。", dock,
               actors=[hero(470, facing=-1)], props=[saber],
               card={"kind": "title", "title": "南明旧事 · 孤城雨夜", "text": "崇祯十七年冬 · 寒江夜雨", "frames": 72}),
         direct(pan=(190, 110), hero=me(
             470, -1, ("hold", "idle", 36), ("once", "walk_start"), ("walk", 55), ("once", "walk_stop")))),
        (_beat("over_shoulder_back", 168, "establish_space", "他在栈桥上站了很久，直到船灯小得快要看不见。", dock,
               actors=[hero(pier_x, facing=-1)], props=[saber]),
         direct(pan=(110, 60), hero=me(pier_x, -1, ("hold", "idle", 60), ("rest", "look_around")))),
        (_beat("iso_vista", 168, "establish_space", "城里能走的都走了。留下断后的，只有他一个。", "iso_ming_walled_city",
               actors=[], props=[], pan_from=[24, 8], pan_to=[300, 168],
               events=[{"offset": 0, "op": "effect", "kind": "night_grade", "frames": 168},
                       {"offset": 6, "op": "effect", "kind": "rain", "frames": 156}],
               sfx=[{"file": "artillery_boom.wav", "offset": 30, "volume": 0.5}]),
         None),
        (_beat("standoff_dialogue", 156, "tension_probe", "将令只有一句：天亮之前，北角门不能开。", dock,
               actors=[hero(pier_x, facing=-1)], props=[saber]),
         direct(pan=(150, 310), hero=me(
             pier_x, -1, ("hold", "idle", 16), ("face", 1), ("once", "walk_start"), ("walk", 90),
             ("once", "walk_stop")))),
        # ---- the street
        (_beat("establish_wide", 168, "tension_probe", "雨巷里的灯还亮着，铺子里却一个人也没有了。", street,
               actors=[hero(60)], props=[saber]),
         direct(pan=(0, 200), hero=me(
             60, 1, ("once", "walk_start"), ("walk", 140), ("once", "walk_stop"), ("rest", "look_around")))),
        (_beat("dramatic_tableau", 144, "tension_probe", "灶上的粥还温着。走的人，连门都没来得及关。", street,
               actors=[hero(358)], props=[saber]),
         direct(camera=200, hero=me(
             358, 1, ("hold", "look_around", 36), ("once", "walk_start"), ("walk", 20), ("once", "walk_stop"),
             ("rest", "look_around")))),
        (_beat("closeup_plate", 96, "reaction_closeup", "走到巷子尽头，他站住了。北角门那边，有人在撬门闩。", street,
               closeup_plate="ming_soldier_eyes",
               actors=[hero(416, "look_around")], props=[saber]),
         None),
        # ---- the postern gate
        (_beat("establish_wide", 168, "reveal_threat", "门闩已经断在地上。门洞里透进来一线火光。", gate,
               actors=[hero(130)], props=[saber]),
         direct(camera=gate_cam, hero=me(
             130, 1, ("once", "walk_start"), ("walk", 50), ("once", "walk_stop"), ("rest", "alert_idle")))),
        (_beat("closeup_plate", 96, "reaction_closeup", "刀柄上的雨水，比血还冷。", gate,
               closeup_plate="ming_saber_grip",
               actors=[hero(gate_x, "alert_idle")], props=[saber]),
         None),
        (_beat("front_approach", 156, "reveal_threat", "一个镶黄旗的甲兵已经站在门洞前，鸟铳的火绳还亮着。", gate,
               actors=[hero(gate_x, "alert_idle"), foe(foe_x)], props=[saber, gun]),
         direct(camera=gate_cam,
                hero=me(gate_x, 1, ("rest", "alert_idle")),
                raider=him(foe_x, ("hold", "alert_idle", 60), ("rest", "aim_rifle")))),
        (_beat("over_shoulder_back", 144, "tension_probe", "“城里的人都跑光了。你守给谁看？”", gate,
               caption_kind="dialogue",
               actors=[hero(gate_x, "alert_idle"), foe(foe_x)], props=[saber, gun]),
         direct(tight=(216, y),
                hero=me(gate_x, 1, ("rest", "alert_idle")),
                raider=him(foe_x, ("hold", "aim_rifle", 12), ("hold", "talk", 72), ("rest", "aim_rifle")))),
        (_beat("standoff_dialogue", 132, "tension_probe", "“守给这道门看。”", gate,
               caption_kind="dialogue",
               actors=[hero(gate_x, "alert_idle"), foe(foe_x)], props=[saber, gun]),
         direct(camera=gate_cam,
                hero=me(gate_x, 1, ("hold", "alert_idle", 16), ("hold", "talk", 48), ("rest", "aim")),
                raider=him(foe_x, ("rest", "aim_rifle")))),
        clash(132, "鸟铳响了。铅子擦着他的盔缨飞进雨里。", "side_scroll_combat", gate_x, foe_x,
              _gun(30, "raider", "hero", "dodge", "enemy_gun")),
        (_beat("closeup_plate", 96, "reaction_closeup", "火绳枪再装一发，要二十息。他一息也不打算给。", gate,
               closeup_plate="qing_bannerman_glare",
               actors=[hero(240, "aim"), foe(foe_x)], props=[saber, gun]),
         None),
        clash(132, "刀锋撞上枪杆，火星在雨里炸开。", "melee_clash", 240, foe_x,
              _melee(16, "hero", "raider", "parry", "saber"), tight_x=226),
        clash(132, "枪托横砸过来，他用刀背硬架住了。", "side_scroll_combat", 305, 349,
              _melee(30, "raider", "hero", "parry")),
        clash(132, "他反手一刀。旗甲退了半步，刀尖只划开了甲裙。", "melee_clash", 301, foe_x,
              _melee(26, "hero", "raider", "dodge", "saber"), tight_x=246),
        (_beat("over_shoulder_back", 132, "tension_probe", "两个人隔着一丈雨，喘着气，谁都没有再先动。", gate,
               actors=[hero(315, "aim"), foe(353)], props=[saber, gun]),
         direct(camera=gate_cam,
                hero=me(315, 1, ("rest", "alert_idle")),
                raider=him(353, ("rest", "alert_idle")))),
        clash(132, "枪托砸在他的肩甲上，半边身子都麻了。", "side_scroll_combat", 315, 353,
              _melee(34, "raider", "hero", "hit"), tight_x=252),
        (_beat("closeup_plate", 96, "reaction_closeup", "虎口震裂了。刀还在手里。", gate,
               closeup_plate="ming_saber_grip",
               actors=[hero(310, "aim"), foe(347)], props=[saber, gun]),
         None),
        clash(144, "他矮身进步，一刀自下而上撩了出去。", "melee_clash", 310, 347, killing_cut, tight_x=250),
        (_beat("dramatic_tableau", 156, "aftermath_payoff", "旗甲倒在门洞前。雨把火绳浇灭了。", gate,
               actors=[hero(316, "alert_idle"), foe(body_x, "die")], props=[saber]),
         direct(camera=gate_cam,
                hero=me(316, 1, ("hold", "aim", 30), ("hold", "alert_idle", 50), ("rest", "idle")),
                raider=him(body_x, ("lie",)))),
        (_beat("establish_wide", 168, "aftermath_payoff", "他把断了的门闩捡起来，重新横在了门后。", gate,
               actors=[hero(316), foe(body_x, "die")], props=[saber]),
         direct(camera=gate_cam,
                hero=me(316, 1, ("hold", "idle", 14), ("play", "pickup_low"), ("hold", "use", 76), ("rest", "idle")),
                raider=him(body_x, ("lie",)))),
        (_beat("standoff_dialogue", 168, "aftermath_payoff", "他单膝跪在门后，把刀横在膝上。门外的马蹄声近了，又远了。", gate,
               actors=[hero(316, "crouch_cover"), foe(body_x, "die")], props=[saber]),
         direct(camera=gate_cam,
                hero=me(316, 1, ("rest", "crouch_cover")),
                raider=him(body_x, ("lie",)))),
        (_beat("iso_vista", 168, "aftermath_payoff", "五更过后，城外的火把往西去了。他们在找别的门。", "iso_ming_walled_city",
               actors=[], props=[], pan_from=[300, 168], pan_to=[24, 8],
               events=[{"offset": 0, "op": "effect", "kind": "night_grade", "frames": 168},
                       {"offset": 6, "op": "effect", "kind": "rain", "frames": 156}]),
         None),
        # ---- back to the river
        (_beat("establish_wide", 168, "aftermath_payoff", "巷子里的灯，一盏接一盏地灭了。", street,
               actors=[hero(430, facing=-1)], props=[saber]),
         direct(pan=(240, 40), hero=me(
             430, -1, ("once", "walk_start"), ("walk", 140), ("once", "walk_stop")))),
        (_beat("over_shoulder_back", 156, "aftermath_payoff", "他回到渡口的时候，雾已经散了一半。", dock,
               actors=[hero(560, facing=-1)], props=[saber]),
         direct(pan=(310, 170), hero=me(
             560, -1, ("once", "walk_start"), ("walk", 96), ("once", "walk_stop")))),
        (_beat("dramatic_tableau", 168, "aftermath_payoff", "船还没有走远。他站在栈桥上，看着它慢慢转过了江湾。", dock,
               actors=[hero(350, facing=-1)], props=[saber]),
         direct(camera=170, hero=me(350, -1, ("hold", "idle", 70), ("rest", "look_around")))),
        (_beat("establish_wide", 192, "aftermath_payoff", "夜还很长。这条江会记得，有人守过这道门。", dock,
               chapter_end=True, actors=[hero(350, facing=-1)], props=[saber],
               card={"kind": "title", "title": "孤城雨夜", "text": "第一章完", "frames": 84}),
         direct(pan=(170, 60), card_at=96, hero=me(350, -1, ("rest", "idle")))),
    ]
    return pairs


MING_CAST = {"hero": {"char_id": SOLDIER}, "raider": {"char_id": BANNERMAN}}
MING_PROPS = {"saber": {"prop_id": "ming_saber"}, "enemy_gun": {"prop_id": "matchlock_gun"}}


# ---------------------------------------------------------------- film assembly

def _frames(beat: dict) -> int:
    return max(24, int(round(float(beat["duration_s"]) * FPS)))


def assemble(theme_id: str, cast: dict, props: dict, pairs: list, beats: tuple[int, int] | None) -> tuple[dict, dict]:
    """Turn (beat, editor) pairs into a story spec plus {shot index: editor}; `beats` keeps a slice."""
    if beats is None:
        total = sum(_frames(beat) for beat, _ in pairs)
        if total != FILM_FRAMES:
            raise SystemExit(f"{theme_id}: {total} narrative frames, expected {FILM_FRAMES}")
    else:
        pairs = pairs[beats[0]:beats[1] + 1]
    story = [beat for beat, _ in pairs]
    used = {prop["id"] for beat in story for prop in beat.get("props") or []}
    props = {prop_id: entry for prop_id, entry in props.items() if prop_id in used}
    _attach_drives(story)
    cursor = 0
    for beat in story:
        drive = beat.get("drive_fpv")
        if isinstance(drive, dict):
            # A wasteland road has nobody else on it; `lead` is the one car the shot is about.
            drive["traffic"] = False
            if beat["shot_type"] == "moto_fpv":
                drive["cockpit"] = True      # the rider's view needs its handlebars
            if drive.get("mode") == "car_fpv" and drive.get("vehicle_id") == "offroad_suv":
                # The hero's own cab: wheel in front of him, hands at 9 and 3. Road geometry comes
                # from that pack, not from the values tuned for the older cockpit.
                drive["vehicle_id"] = HERO_CAB
                drive.pop("camera_height_m", None)
            lead = beat.pop("lead", None)
            if lead:
                sprite, lane_m, keys = lead
                drive["lead_car"] = {
                    "sprite": sprite,
                    "x_m": lane_m,
                    "ahead_keyframes": [{"frame": cursor + offset, "value": metres} for offset, metres in keys],
                }
        cursor += _frames(beat)
    edits = {index: edit for index, (_, edit) in enumerate(pairs) if edit is not None}
    if beats is None:
        spec = {"theme_id": theme_id, "strict_director": False, "include_credits": True,
                "cast": cast, "props": props, "beats": story}
        if theme_id == "ming":
            spec["bgm_volume"] = 0.5   # rain is the only other bed; the default leaves the film too quiet
    else:
        spec = _clip_shell(theme_id, cast, props, story)
    return spec, edits


def film_report(video: Path, stage_path: Path, ffmpeg: str) -> dict:
    stage = json.loads(stage_path.read_text(encoding="utf-8"))
    picture = audit_rendered_video(video, stage, ffmpeg)
    sound = audio_report(ffmpeg, video)
    report = {
        "video": str(video),
        "expected_frames": picture.get("expected_frames"),
        "decoded_frames": picture.get("decoded_frames"),
        "decoded_duration": picture.get("decoded_duration"),
        "frames_ok": picture.get("frames_ok"),
        "corrupt": picture.get("corrupt"),
        "black_frames": picture.get("black_frames") or [],
        "audio": sound,
    }
    (stage_path.parent / "film_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--job", choices=("apoc", "ming", "probe", "enter_clip"), required=True)
    parser.add_argument("--beats", help="first-last beat index: render only that slice of a film, as a clip")
    parser.add_argument("--tag", help="suffix for the film's file name, so an earlier render is not overwritten")
    parser.add_argument("--godot")
    parser.add_argument("--ffmpeg")
    args = parser.parse_args()
    godot = args.godot or find_godot()
    ffmpeg = args.ffmpeg or find_ffmpeg()
    results = []
    if args.job in ("apoc", "ming"):
        if args.job == "apoc":
            theme_id, cast, props, pairs, title = "apocalypse", APOC_CAST, APOC_PROPS, apoc_film(), "apocalypse_3min"
        else:
            theme_id, cast, props, pairs, title = "ming", MING_CAST, MING_PROPS, ming_film(), "ming_3min"
        if args.beats:
            first, _, last = args.beats.partition("-")
            span = (int(first), int(last or first))
            spec, edits = assemble(theme_id, cast, props, pairs, span)
            results.append(produce(f"{args.job}_{span[0]:02d}_{span[1]:02d}", spec, edits, godot, ffmpeg, "clips"))
        else:
            spec, edits = assemble(theme_id, cast, props, pairs, None)
            made = produce(f"{title}_{args.tag}" if args.tag else title, spec, edits, godot, ffmpeg, "films")
            made["report"] = film_report(Path(made["video"]), Path(made["stage"]), ffmpeg)
            results.append(made)
    elif args.job == "probe":
        results.append(produce("probe_apoc", probe_apoc(), {}, godot, ffmpeg, "probe"))
        results.append(produce("probe_ming", probe_ming(), {}, godot, ffmpeg, "probe"))
    elif args.job == "enter_clip":
        spec, edits = enter_clip()
        results.append(produce("enter_clip", spec, edits, godot, ffmpeg, "clips"))
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
