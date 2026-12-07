#!/usr/bin/env python3
"""Pixel-only Stage 7 films: every shot is rendered at 320x180 logical and scaled 4x.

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

from make_stage7_3min_films import _actor, _attach_drives, _beat, _clip_shell, _prop
from render_night_stop import find_ffmpeg, find_godot
from render_pixel_story import render
from story_grammar import compile_story

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "stage7" / "pixel_fix"
LIBRARY = ROOT / "library"
RENDER_MODE = "pixel"
FPS = 24
SUV = "wasteland_suv_side"
HERO = "apoc_survivor"
GROUND_Y = 298


# ---------------------------------------------------------------- stage rewriting

def _suv_meta() -> dict:
    return json.loads((LIBRARY / "props" / SUV / "prop.json").read_text(encoding="utf-8"))


def _action_meta(char_id: str, action: str) -> dict:
    doc = json.loads((LIBRARY / "characters" / char_id / "character.json").read_text(encoding="utf-8"))
    return doc["actions"][action]


def fixed_camera(x: int, y: int = 140) -> dict:
    return {"landscape": {"zoom": 1, "x": x, "y": y}, "portrait": {"zoom": 1, "x": x + 70, "y": 0}}


class Walk:
    """Builds one actor's tracks for a shot: each step starts where the last one ended."""

    def __init__(self, char_id: str, start_frame: int, x: int, y: int = GROUND_Y, facing: int = -1) -> None:
        self.char_id = char_id
        self.cursor = start_frame
        self.x = x
        self.y = y
        self.facing = facing
        self.tracks: list[dict] = []

    def _add(self, action: str, frames: int, dx: int) -> "Walk":
        end_x = self.x + dx
        self.tracks.append({
            "start_frame": self.cursor,
            "end_frame": self.cursor + frames,
            "action": action,
            "dir": "side",
            "facing": self.facing,
            "from": [self.x, self.y],
            "to": [end_x, self.y],
        })
        self.cursor += frames
        self.x = end_x
        return self

    def hold(self, action: str, frames: int) -> "Walk":
        return self._add(action, frames, 0)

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


def approach_door(suv_x: int, camera_x: int, walk_frames: int = 72):
    """The live actor walks up to the driver door and stops in the baked sequence's first pose."""
    def edit(shot: dict) -> None:
        start, end = shot["start_frame"], shot["end_frame"]
        stop = _action_meta(HERO, "walk_stop")
        walk = _action_meta(HERO, "walk")
        stop_frames = round(stop["frames"] * FPS / stop["fps"])
        travel = round(walk["stride_px"] * walk["fps"] * walk_frames / FPS)
        travel += round(stop["stride_px"] * stop["fps"] * stop_frames / FPS)
        steps = Walk(HERO, start, stand_x(suv_x) + travel)
        steps.move("walk", walk_frames).once("walk_stop")
        shot["actors"] = [{"id": "hero", "tracks": steps.until(end)}]
        shot["camera"] = fixed_camera(camera_x)
    return edit


def enter_and_leave(suv_x: int, camera_x: int, exit_x: int = -150):
    """The baked driver opens the door and climbs in, the lights come on, the car pulls out."""
    def edit(shot: dict) -> None:
        start, end = shot["start_frame"], shot["end_frame"]
        seated = start + door_frames()
        lights = seated + 8
        go = lights + 16
        shot["actors"] = []
        shot["props"] = [{"id": "suv", "state": "default", "at": [suv_x, GROUND_Y]}]
        shot["events"] = list(shot.get("events") or []) + [
            {"frame": start, "op": "prop_state", "prop": "suv", "state": "enter_seq"},
            {"frame": lights, "op": "prop_state", "prop": "suv", "state": "headlights_on"},
            {"frame": go, "op": "prop_state", "prop": "suv", "state": "driving"},
            {"frame": go, "op": "prop_move", "prop": "suv", "to": [exit_x, GROUND_Y],
             "frames": max(1, end - go), "ease": "in"},
        ]
        shot["camera"] = fixed_camera(camera_x)
    return edit


def arrive_and_exit(suv_x: int, camera_x: int, from_x: int, roll_frames: int = 60):
    """The car rolls in and stops, the baked driver opens the door and steps down."""
    def edit(shot: dict) -> None:
        start, end = shot["start_frame"], shot["end_frame"]
        door = end - door_frames()
        if door < start + roll_frames + 6:
            raise ValueError("arrive_and_exit: the shot is too short for the roll-in plus the door sequence")
        shot["actors"] = []
        shot["props"] = [{"id": "suv", "state": "driving", "at": [from_x, GROUND_Y]}]
        shot["events"] = list(shot.get("events") or []) + [
            {"frame": start, "op": "prop_move", "prop": "suv", "to": [suv_x, GROUND_Y],
             "frames": roll_frames, "ease": "out"},
            {"frame": start + roll_frames, "op": "prop_state", "prop": "suv", "state": "occupied"},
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--job", choices=("probe", "enter_clip"), required=True)
    parser.add_argument("--godot")
    parser.add_argument("--ffmpeg")
    args = parser.parse_args()
    godot = args.godot or find_godot()
    ffmpeg = args.ffmpeg or find_ffmpeg()
    results = []
    if args.job == "probe":
        results.append(produce("probe_apoc", probe_apoc(), {}, godot, ffmpeg, "probe"))
        results.append(produce("probe_ming", probe_ming(), {}, godot, ffmpeg, "probe"))
    elif args.job == "enter_clip":
        spec, edits = enter_clip()
        results.append(produce("enter_clip", spec, edits, godot, ffmpeg, "clips"))
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
