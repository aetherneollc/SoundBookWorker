"""Render a versioned Godot pixel story to MP4, SRT, and a QC report."""

import argparse
import copy
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from time import perf_counter, sleep

from render_night_stop import find_ffmpeg, find_godot

ROOT = Path(__file__).resolve().parent
FPS = 24
ACTORS = {"linlan", "chen"}
SETS = {"duty_station", "service_hall", "equipment_room"}
SHOTS = {"establish", "action", "insert", "reaction"}
ACTIONS = {"idle", "walk", "turn", "reach", "use", "react"}
FOCUS = ACTORS | {"radio", "card_reader", "door_A", "recorder"}
DIMENSIONS = {"landscape": (320, 180), "portrait": (180, 320)}
V2_MASTER = 320
V2_SCALE = {"landscape": 4, "portrait": 6}
# pixel keeps the 320×180 composite and the historical nearest upscale.
# realism / native_720p composite directly at the delivery size.
RENDER_MODES = {"pixel", "realism", "native_720p"}
CANVAS_ANCHORS = (
    "actor_foot",
    "vehicle_contact",
    "road_horizon",
    "mirror_origin",
    "occluder_origin",
    "shadow_center",
    "subtitle_origin",
    "crop_origin",
)
SUBTITLE_MARGIN_V = 15
V2_EFFECTS = {
    "snow", "rain", "petals", "steam", "flicker", "neon_blink", "window_glow",
    "muzzle_flash", "shell_eject", "hit_sparks", "explosion", "slash_arc",
    "speed_lines", "screen_shake", "hit_stop", "hit_flash",
    "parry_sparks", "wall_ricochet", "armor_chips", "dust_haze", "embers", "night_grade",
    "blood_burst", "blood_pool", "dust_puff",
    "impact_burst", "screen_flash", "tracer", "impact_frame", "impact_zoom", "scope",
}
V2_CARDS = {"phone", "sms", "notice", "title"}
V2_OPTIONAL = {
    "talk", "phone", "drink", "wave", "sad", "run", "ride",
    "aim", "shoot", "aim_rifle", "shoot_rifle", "slash", "hit", "die", "crouch",
    "alert_idle", "look_around", "turn_side", "walk_start", "walk_stop", "run_stop",
    "crouch_cover", "gesture_point", "nod", "pickup_low", "door_open", "car_enter",
    "car_exit", "draw_weapon", "reload", "probe_step", "parry", "dodge_back",
    "slash_heavy", "stagger", "kneel_down",
}
V2_ACTIONS = {"idle", "walk", "reach", "use", "react", "sit"} | V2_OPTIONAL
OUTPUT_MODES = {"production", "demo", "debug"}
RENDERER_VERSION = "godot_pixel_v2_pts_cfr_3"
# 24 fps fits 1/24000 exactly (1000 ticks). Movie timescale 1000 cannot.
VIDEO_TIMESCALE = "24000"
SHOT_CACHE_INDEX = "cache_index.json"
NOT_DRAWN_MARK = "PIXEL-V2 NOT DRAWN"       # printed by the player for a frame its window could not draw
NOT_DRAWN_TRIES = 3
DEMO_CAPTION_KINDS = {"demo_note", "debug"}
# Developer / demo telemetry that must never reach a production MP4 or SRT.
TELEMETRY_MARKERS = (
    "原车方向盘",
    "±10°",
    "三窗全透",
    "速度数字在原车屏幕",
    "正后方追尾",
    "由外道",
    "FPS",
    "beat_",
    "debug:",
)


def require(valid, message):
    if not valid:
        raise ValueError(message)


def asset_file(root: Path, relative: str) -> Path:
    require(isinstance(relative, str) and relative and not Path(relative).is_absolute(), "Asset path must be relative")
    path = (root / relative).resolve()
    require(path.is_relative_to(root) and path.is_file(), f"Missing or invalid asset {relative}")
    return path


def validate_stage(stage: dict, root: Path) -> None:
    require(isinstance(stage, dict) and stage.get("renderer") == "godot_pixel" and stage.get("schema_version") == 1, "Expected a godot_pixel v1 stage")
    total = stage.get("total_frames")
    require(stage.get("fps") == FPS and type(total) is int and 0 < total <= 24 * 60 * 60, "Invalid stage duration or frame rate")
    shots = stage.get("shots")
    require(isinstance(shots, list) and shots, "Stage requires shots")
    owner = stage.get("initial_state", {}).get("card_owner", "linlan")
    require(owner in ACTORS, "Unknown card owner")
    unlocked = bool(stage.get("initial_state", {}).get("door_open", False))
    end = 0
    ids = set()
    for shot in shots:
        start, end_frame = shot.get("start_frame"), shot.get("end_frame")
        camera = shot.get("camera", {})
        require(type(start) is int and start == end and type(end_frame) is int and start < end_frame <= total, "Non-contiguous shot ranges")
        require(isinstance(shot.get("id"), str) and shot["id"] and shot["id"] not in ids, "Missing or duplicate shot ID")
        ids.add(shot["id"])
        require(shot.get("set_id") in SETS and shot.get("focus") in FOCUS, f"Unknown set or focus in {shot['id']}")
        require(all(camera.get(aspect) in SHOTS for aspect in DIMENSIONS), f"Invalid camera in {shot['id']}")
        actors = shot.get("actors")
        require(isinstance(actors, list) and 1 <= len(actors) <= 2, "Each shot needs one or two actors")
        actor_ids = set()
        for actor in actors:
            actor_id = actor.get("id")
            require(actor_id in ACTORS and actor_id not in actor_ids, "Unknown or duplicate actor")
            actor_ids.add(actor_id)
            require(actor.get("facing") in (-1, 1) and actor.get("action") in ACTIONS, "Invalid actor facing or action")
            require(all(type(actor.get(axis)) in (int, float) and 24 <= actor[axis] <= 536 for axis in ("x_from", "x_to")), "Actor outside the scene")
        last_event = start - 1
        for event in shot.get("events", []):
            frame, op = event.get("frame"), event.get("op")
            require(type(frame) is int and start <= frame < end_frame and frame >= last_event, "Event outside the shot or out of order")
            last_event = frame
            if op == "prop_transfer":
                require(event.get("prop") == "access_card" and event.get("from") == owner and owner in actor_ids and event.get("to") in actor_ids - {owner}, "Invalid card transfer")
                owner = event["to"]
            elif op == "prop_use":
                require(event.get("prop") == "access_card" and event.get("actor") == owner and owner in actor_ids and event.get("target") == "card_reader", "Invalid card use")
                unlocked = True
            elif op == "set_state":
                require(event.get("target") == "door_A" and event.get("state") in {"open", "closed"} and (unlocked or event["state"] == "closed"), "Door requires a valid card use")
            else:
                require(op in {"radio_call", "recorder_reveal", "alarm"}, f"Unknown event {op}")
        end = end_frame
    require(end == total, "Shots must cover the full episode")
    last_caption = 0
    for cue in stage.get("captions", []):
        start, end = cue.get("start_frame"), cue.get("end_frame")
        require(type(start) is int and type(end) is int and last_caption <= start < end <= total and isinstance(cue.get("text"), str) and bool(cue["text"].strip()), "Missing or overlapping subtitle cue")
        last_caption = end
    for track in stage.get("audio_tracks", []):
        asset_file(root, track.get("file"))
        require(type(track.get("start_ms")) is int and 0 <= track["start_ms"] < total * 1000 / FPS, "Audio cue outside stage")
        if track.get("end_ms") is not None:
            require(type(track["end_ms"]) is int and track["end_ms"] > track["start_ms"], "Invalid audio end_ms")
        level = track.get("volume", 1)
        require(type(level) in (int, float) and 0 <= level <= 2, "Invalid track volume")
        for property_name in ("fade_in", "fade_out"):
            seconds = track.get(property_name, 0)
            require(type(seconds) in (int, float) and 0 <= seconds <= total / FPS, f"Invalid {property_name}")
    if lock := stage.get("asset_lock"):
        path = asset_file(root, lock["path"])
        require(hashlib.sha256(path.read_bytes()).hexdigest() == lock.get("sha256"), "Asset lock checksum mismatch")
        for entry in json.loads(path.read_text(encoding="utf-8")).get("assets", []):
            if "path" in entry and "sha256" in entry:
                locked_asset = asset_file(root, entry["path"])
                require(hashlib.sha256(locked_asset.read_bytes()).hexdigest() == entry["sha256"], f"Asset checksum mismatch for {entry['path']}")


def _is_int(value) -> bool:
    return type(value) is int


def _read_json_object(path: Path) -> dict:
    require(path.is_file(), f"Missing JSON {path.name}")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    require(isinstance(data, dict), f"Invalid JSON object {path.name}")
    return data


def _named_id(value, label: str) -> str:
    require(isinstance(value, str) and value and "/" not in value and "\\" not in value and ".." not in value, f"Invalid {label}")
    return value


def _point(value, label: str) -> list:
    require(isinstance(value, (list, tuple)) and len(value) == 2 and _is_int(value[0]) and _is_int(value[1]), f"{label} must be an [x, y] integer point")
    return [value[0], value[1]]


def _relative_dir(root: Path, relative, label: str) -> Path:
    require(isinstance(relative, str) and relative and not Path(relative).is_absolute(), f"{label} must be a relative path")
    require(".." not in Path(relative).parts, f"{label} must stay inside the stage directory")
    path = (root / relative).resolve()
    require(path.is_dir() and path.is_relative_to(root.resolve()), f"Missing {label}")
    return path


def _library_file(base: Path, relative) -> Path:
    require(isinstance(relative, str) and relative and not Path(relative).is_absolute() and ".." not in Path(relative).parts, f"Invalid library file {relative}")
    path = (base / relative).resolve()
    require(path.is_file() and path.is_relative_to(base.resolve()), f"Missing library file {relative}")
    return path


def _effect_rect(value) -> None:
    require(
        isinstance(value, list) and len(value) == 4 and all(_is_int(number) for number in value) and value[2] > 0 and value[3] > 0,
        "effect rect must be [x, y, w, h]",
    )


_VEHICLE_ID_RE = re.compile(r"(scooter|sedan|car|vehicle|bike|bicycle|motor|moped|truck|van|bus|taxi|train)", re.IGNORECASE)


def _stage_shot_for_actor(shots, actor_id: str) -> str:
    if isinstance(shots, list):
        for idx, shot in enumerate(shots, 1):
            if not isinstance(shot, dict):
                continue
            sid = str(shot.get("id") or f"S{idx:02d}")
            for actor in shot.get("actors") or []:
                if isinstance(actor, dict) and actor.get("id") == actor_id:
                    return sid
    return "S01"


def _stage_shot_for_prop(shots, slot_id: str, prop_id: str) -> tuple[str, str]:
    kind = "vehicle" if _VEHICLE_ID_RE.search(f"{slot_id} {prop_id}") else "prop"
    if isinstance(shots, list):
        for idx, shot in enumerate(shots, 1):
            if not isinstance(shot, dict):
                continue
            sid = str(shot.get("id") or f"S{idx:02d}")
            for ev in shot.get("events") or []:
                if isinstance(ev, dict) and ev.get("prop") == slot_id:
                    if ev.get("op") in ("vehicle_mount", "vehicle_dismount"):
                        return sid, "vehicle"
                    return sid, kind
            for p in shot.get("props") or []:
                if isinstance(p, dict) and p.get("id") == slot_id:
                    if p.get("mount"):
                        return sid, "vehicle"
                    return sid, kind
    return "S01", kind


def _load_character_v2(library: Path, char_id: str, shot_id: str = "S01") -> dict:
    folder = library / "characters" / char_id
    require((folder / "character.json").is_file(), f"Missing character:{char_id} in {shot_id} (character.json not found)")
    data = _read_json_object(folder / "character.json")
    require((folder / "sheet.png").is_file(), f"Missing character:{char_id} in {shot_id} (sheet.png not found)")
    _library_file(folder, "sheet.png")
    actions = data.get("actions")
    require(isinstance(actions, dict) and "idle" in actions, f"character:{char_id} in {shot_id} needs an idle action")
    cell = data.get("cell")
    foot = data.get("foot")
    require(isinstance(cell, list) and len(cell) == 2 and all(_is_int(number) and number > 0 for number in cell), "character cell must be [w, h]")
    require(isinstance(foot, list) and len(foot) == 2 and all(_is_int(number) for number in foot), "character foot must be [x, y]")
    return actions


def _load_prop_states(library: Path, prop_id: str, shot_id: str = "S01", kind: str = "prop") -> set:
    folder = library / "props" / prop_id
    require((folder / "prop.json").is_file(), f"Missing {kind}:{prop_id} in {shot_id} (prop.json not found)")
    data = _read_json_object(folder / "prop.json")
    require((folder / "sheet.png").is_file(), f"Missing {kind}:{prop_id} in {shot_id} (sheet.png not found)")
    _library_file(folder, "sheet.png")
    states = data.get("states")
    require(isinstance(states, dict) and states, f"{kind}:{prop_id} in {shot_id} needs states")
    role = data.get("role", "prop")
    require(role in ("prop", "weapon", "vehicle"), f"{kind}:{prop_id} in {shot_id} has invalid role")
    if role in ("weapon", "vehicle"):
        cell, foot = data.get("cell"), data.get("foot")
        require(isinstance(cell, list) and len(cell) == 2 and all(_is_int(v) and v > 0 for v in cell), f"{role}:{prop_id} needs cell [w,h]")
        require(isinstance(foot, list) and len(foot) == 2 and all(_is_int(v) for v in foot)
                and 0 <= foot[0] < cell[0] and 0 <= foot[1] < cell[1], f"{role}:{prop_id} needs foot inside cell")
        require("default" in states, f"{role}:{prop_id} needs default state")
        if role == "weapon":
            require(data.get("holdable") is True, f"weapon:{prop_id} must be holdable")
        else:
            seat = data.get("seat")
            require(isinstance(seat, dict) and all(_is_int(seat.get(axis)) and 0 <= seat[axis] < cell[i]
                    for i, axis in enumerate(("x", "y"))) and data.get("seat_space") == "cell",
                    f"vehicle:{prop_id} needs seat inside cell")
    for name, spec in states.items():
        require(isinstance(name, str) and isinstance(spec, dict), "invalid prop state")
        require(_is_int(spec.get("row")) and spec["row"] >= 0, "prop state row must be an integer")
        require(_is_int(spec.get("frames")) and spec["frames"] >= 1, "prop state frames must be positive")
        fps = spec.get("fps", 1)
        require(type(fps) in (int, float) and not isinstance(fps, bool) and fps > 0, "prop state fps must be positive")
    return set(states)


def _load_scene_v2(library: Path, scene_id: str) -> tuple[dict, Path]:
    folder = library / "scenes" / _named_id(scene_id, "scene_id")
    data = _read_json_object(folder / "scene.json")
    _library_file(folder, "bg.png")
    if "road_perspective" in data:
        road = data["road_perspective"]
        size = data.get("size", [320, 320])
        require(isinstance(road, dict) and isinstance(size, list) and len(size) == 2,
                "road_perspective needs a scene size and object")
        require(_is_int(road.get("horizon")) and 0 <= road["horizon"] < size[1] - 20,
                "road_perspective horizon outside scene")
        require(_is_int(road.get("vanishing_x")) and 0 <= road["vanishing_x"] < size[0],
                "road_perspective vanishing_x outside scene")
        require(_is_int(road.get("half_near")) and 10 <= road["half_near"] <= size[0],
                "road_perspective half_near invalid")
        require(_is_int(road.get("speed", 2)) and 0 <= road.get("speed", 2) <= 20,
                "road_perspective speed invalid")
        require(_is_int(road.get("bend", 0)) and abs(road.get("bend", 0)) <= size[0] // 3,
                "road_perspective bend invalid")
        if "vehicle_interior" in data:
            cockpit = data["vehicle_interior"]
            require(isinstance(cockpit, dict) and _is_int(cockpit.get("yaw_amplitude", 0))
                    and 0 <= cockpit.get("yaw_amplitude", 0) <= size[0] // 3,
                    "vehicle_interior yaw_amplitude invalid")
            require(type(cockpit.get("yaw_rate", 0.04)) in (int, float)
                    and 0 < cockpit.get("yaw_rate", 0.04) <= 0.3,
                    "vehicle_interior yaw_rate invalid")
    if "drive_fpv" in data:
        fpv = data["drive_fpv"]
        size = data.get("size", [320, 320])
        require(isinstance(fpv, dict) and isinstance(size, list) and len(size) == 2,
                "drive_fpv needs a scene size and object")
        require(_is_int(fpv.get("horizon", 84)) and 20 <= fpv.get("horizon", 84) < size[1] - 20,
                "drive_fpv horizon outside scene")
        require(type(fpv.get("speed", 6.0)) in (int, float) and 0.0 < fpv.get("speed", 6.0) <= 30.0,
                "drive_fpv speed invalid")
    for p_layer in data.get("parallax_layers") or []:
        require(isinstance(p_layer, dict), "parallax layer must be an object")
        _library_file(folder, p_layer.get("file"))
        factor = p_layer.get("factor", 1.0)
        require(type(factor) in (int, float) and 0.0 <= float(factor) <= 1.5, "parallax factor invalid")
    for occ in data.get("occluders") or []:
        require(isinstance(occ, dict), "occluder must be an object")
        _library_file(folder, occ.get("file"))
        _point(occ.get("pos"), "occluder pos")
        require(_is_int(occ.get("base_y")), "occluder base_y must be an integer")
    for item in data.get("ambient") or []:
        require(isinstance(item, dict), "ambient entry must be an object")
        if item.get("type") == "effect":
            require(item.get("kind") in V2_EFFECTS, "unknown ambient effect")
            if item.get("rect") is not None:
                _effect_rect(item["rect"])
        elif item.get("type") == "prop":
            prop_id = _named_id(item.get("prop_id"), "ambient prop")
            prop_dir = library / "props" / prop_id
            _library_file(prop_dir, "prop.json")
            _library_file(prop_dir, "sheet.png")
    return data, folder


def _accept_scene_state(scene: dict, target, value) -> None:
    require(isinstance(target, str) and target, "scene state target must be a string")
    require(isinstance(value, str) and value, "scene state value must be a string")
    spec = (scene.get("states") or {}).get(target)
    require(isinstance(spec, dict), f"unknown scene state {target}")
    if value == spec.get("default"):
        return
    values = spec.get("values") or {}
    require(isinstance(values, dict) and value in values, f"unknown scene state {target}={value}")


def _require_state_file(folder: Path, scene: dict, target: str, value: str) -> None:
    spec = (scene.get("states") or {}).get(target) or {}
    layer = (spec.get("values") or {}).get(value, None)
    if layer is None:
        return
    require(isinstance(layer, dict), "state layer must be an object or null")
    _library_file(folder, layer.get("file"))
    if "pos" in layer and layer["pos"] is not None:
        _point(layer["pos"], "state pos")


def _check_stride(action: str, spec: dict, start: int, end: int, origin: list, dest: list, rate: float = 1.0) -> None:
    """`rate` is the track's animation rate: a walk played half again as fast covers half again
    as much ground in the same time."""
    distance = math.hypot(dest[0] - origin[0], dest[1] - origin[1])
    if distance <= 2:
        return
    end = start + (end - start) * rate
    require(isinstance(spec, dict), f"{action} action is missing stride data")
    stride = spec.get("stride_px", 4)
    action_fps = spec.get("fps", 8)
    require(type(stride) in (int, float) and not isinstance(stride, bool) and stride > 0, "stride_px must be positive")
    require(type(action_fps) in (int, float) and not isinstance(action_fps, bool) and action_fps > 0, "action fps must be positive")
    expected = float(stride) * float(action_fps) * ((end - start) / FPS)
    # A sheet drawn with a weapon in hand is traced from its own clip and covers its own ground
    # per frame (variant_stride_px): a track that matches any of the action's strides is in step.
    armed = [float(value) * float(action_fps) * ((end - start) / FPS)
             for value in (spec.get("variant_stride_px") or {}).values()
             if type(value) in (int, float) and not isinstance(value, bool) and value > 0]
    require(
        any(reach > 0 and abs(distance - reach) <= reach * 0.25 for reach in [expected] + armed),
        f"{action} distance {distance:.2f}px differs from stride_px * action_fps * duration_s ({expected:.2f}) by more than 25%",
    )


def _check_scale(value) -> None:
    require(_is_int(value) and value in (1, 2), "scale must be 1 or 2")


def _check_tracks(actor: dict, shot_start: int, shot_end: int, actions: dict) -> None:
    tracks = actor.get("tracks")
    require(isinstance(tracks, list) and tracks, "actor needs tracks")
    cursor = shot_start
    previous = None
    for track in tracks:
        require(isinstance(track, dict), "track must be an object")
        start, end = track.get("start_frame"), track.get("end_frame")
        require(_is_int(start) and _is_int(end) and start == cursor and start < end, "actor tracks must cover the shot without gaps")
        action = track.get("action")
        require(action in V2_ACTIONS, f"unknown action {action}")
        facing = track.get("facing")
        require(type(facing) is int and facing in (-1, 1), "invalid facing")
        origin = _point(track.get("from"), "track from")
        dest = _point(track.get("to"), "track to")
        if previous is not None:
            require(origin == previous, "actor tracks must connect")
        if "dir" in track and track.get("dir") is not None:
            require(track.get("dir") in {"front", "side", "back"}, "invalid track dir")
        if "scale" in track and track.get("scale") is not None:
            _check_scale(track.get("scale"))
        rate = track.get("rate", 1.0)
        # 0 holds one frame of the action for the whole track (a blow held as it lands).
        require(type(rate) in (int, float) and not isinstance(rate, bool) and (rate == 0 or 0.25 <= rate <= 4),
                "track rate must be 0, or 0.25 to 4")
        ghost = track.get("ghost", 0)
        require(_is_int(ghost) and 0 <= ghost <= 4, "track ghost must be 0 to 4")
        if action in {"walk", "run", "ride"}:
            require(action in actions, f"missing {action} action")
            _check_stride(action, actions[action], start, end, origin, dest, float(rate))
        elif action not in actions:
            require(action in V2_OPTIONAL and "idle" in actions, f"missing action {action}")
        previous = dest
        cursor = end
    require(cursor == shot_end, "actor tracks must cover the shot")


def _master_size(scene: dict) -> tuple[int, int]:
    size = scene.get("size")
    if (
        isinstance(size, (list, tuple))
        and len(size) == 2
        and _is_int(size[0])
        and _is_int(size[1])
        and size[0] > 0
        and size[1] > 0
    ):
        return size[0], size[1]
    return V2_MASTER, V2_MASTER


def _check_camera(camera, actor_ids: set, prop_ids, master: tuple[int, int]) -> None:
    require(isinstance(camera, dict), "shot needs a camera")
    master_w, master_h = master
    for aspect, (view_w, view_h) in DIMENSIONS.items():
        cam = camera.get(aspect)
        require(isinstance(cam, dict), f"missing {aspect} camera")
        zoom = cam.get("zoom")
        require(type(zoom) is int and zoom in (1, 2, 4), "camera zoom must be 1, 2, or 4")
        win_w = view_w // zoom
        win_h = view_h // zoom
        x, y = cam.get("x"), cam.get("y")
        require(
            _is_int(x) and _is_int(y) and 0 <= x <= master_w - win_w and 0 <= y <= master_h - win_h,
            f"{aspect} camera window is outside the master",
        )
        if "follow" in cam:
            require(isinstance(cam.get("follow"), str) and cam["follow"] in actor_ids, "camera follow must be an actor in the shot")
        if "follow_from" in cam:
            require("follow" in cam, "camera follow_from needs a follow actor")
            _point(cam["follow_from"], "camera follow_from")
        if "pan_to" in cam and cam.get("pan_to") is not None and not cam.get("fit"):
            pt = _point(cam["pan_to"], "camera pan_to")
            require(0 <= pt[0] <= master_w - win_w and 0 <= pt[1] <= master_h - win_h, f"{aspect} pan_to window is outside the master")
        if "pan_from" in cam and cam.get("pan_from") is not None and not cam.get("fit"):
            pf = _point(cam["pan_from"], "camera pan_from")
            require(0 <= pf[0] <= master_w - win_w and 0 <= pf[1] <= master_h - win_h, f"{aspect} pan_from window is outside the master")
        if "prop_focus" in cam:
            require("follow" not in cam, "camera cannot follow an actor and a prop together")
            require(isinstance(cam["prop_focus"], str) and cam["prop_focus"] in prop_ids, "camera prop_focus must be a prop in the shot")
        if "focus_offset" in cam:
            require("prop_focus" in cam, "camera focus_offset needs a prop focus")
            _point(cam["focus_offset"], "camera focus_offset")
        if cam.get("fit"):
            # A fitted frame: the picture is scaled to fill the frame, and the window on the
            # scene it shows is given by its centre, not by its top left corner.
            require(zoom == 1, "a fitted camera cannot be zoomed")
            require(_is_int(x) and _is_int(y) and x == 0 and y == 0,
                    "a fitted camera window is the whole scene")
            centre = _point(cam.get("fit_pan", [master_w // 2, master_h // 2]), "camera fit_pan")
            require(0 <= centre[0] <= master_w and 0 <= centre[1] <= master_h,
                    f"{aspect} fit_pan is outside the scene")
            for key in ("pan_from", "pan_to"):
                if key in cam and cam.get(key) is not None:
                    pt = _point(cam[key], f"camera {key}")
                    require(0 <= pt[0] <= master_w and 0 <= pt[1] <= master_h,
                            f"{aspect} {key} is outside the scene")
            for key in ("fit_zoom", "fit_zoom_to"):
                if key in cam:
                    value = cam[key]
                    require(isinstance(value, (int, float)) and value >= 1.0,
                            f"{aspect} {key} must be 1.0 or more")


def _check_events(events, start: int, end: int, actor_ids: set, present: dict, prop_states: dict, scene: dict, scene_dir: Path) -> None:
    require(isinstance(events, list), "events must be a list")
    last_event = start - 1
    for event in events:
        require(isinstance(event, dict), "event must be an object")
        frame, op = event.get("frame"), event.get("op")
        require(_is_int(frame) and start <= frame < end and frame >= last_event, "Event outside the shot or out of order")
        last_event = frame
        if op == "prop_give":
            prop, dest = event.get("prop"), event.get("to")
            require(prop in present and present[prop]["holder"] in actor_ids and dest in actor_ids, "invalid prop_give")
            present[prop]["holder"] = dest
            present[prop]["at"] = None
        elif op == "prop_take":
            prop, actor = event.get("prop"), event.get("actor")
            require(prop in present and present[prop]["holder"] is None and present[prop]["at"] is not None and actor in actor_ids, "invalid prop_take")
            present[prop]["holder"] = actor
            present[prop]["at"] = None
        elif op == "prop_place":
            prop = event.get("prop")
            require(prop in present and present[prop]["holder"] in actor_ids, "invalid prop_place")
            present[prop]["at"] = _point(event.get("at"), "prop_place at")
            present[prop]["holder"] = None
        elif op == "prop_state":
            prop, state = event.get("prop"), event.get("state")
            require(prop in present and isinstance(state, str) and state in prop_states[prop], "invalid prop_state")
            present[prop]["state"] = state
        elif op == "prop_move":
            # A ground prop glides from where it stands to `to` over `frames` frames.
            prop = event.get("prop")
            require(prop in present and present[prop]["holder"] is None and present[prop]["at"] is not None, "invalid prop_move")
            require(_is_int(event.get("frames")) and event["frames"] > 0, "prop_move frames must be positive")
            require(event.get("ease", "linear") in ("linear", "in", "out", "inout"), "prop_move ease must be linear, in, out, or inout")
            present[prop]["at"] = _point(event.get("to"), "prop_move to")
        elif op == "vehicle_mount":
            prop, actor = event.get("prop"), event.get("actor")
            require(prop in present and present[prop]["holder"] is None and present[prop]["at"] is not None and actor in actor_ids, "invalid vehicle_mount")
            present[prop]["holder"] = actor
            present[prop]["at"] = None
            present[prop]["mounted"] = True
        elif op == "vehicle_dismount":
            prop, actor = event.get("prop"), event.get("actor")
            require(prop in present and present[prop].get("mounted") and present[prop]["holder"] == actor and actor in actor_ids, "invalid vehicle_dismount")
            present[prop]["at"] = _point(event.get("at"), "vehicle_dismount at")
            present[prop]["holder"] = None
            present[prop]["mounted"] = False
        elif op == "scene_state":
            target, state = event.get("target"), event.get("state")
            _accept_scene_state(scene, target, state)
            _require_state_file(scene_dir, scene, target, state)
        elif op == "effect":
            require(event.get("kind") in V2_EFFECTS, f"unknown effect {event.get('kind')}")
            require(_is_int(event.get("frames")) and event["frames"] > 0, "effect frames must be positive")
            if event.get("rect") is not None:
                _effect_rect(event["rect"])
            if event.get("facing") is not None:
                require(event["facing"] in (-1, 1), "effect facing must be -1 or 1")
            if event.get("actor") is not None:
                require(isinstance(event["actor"], str) and event["actor"] in actor_ids, "effect actor must be in shot")
            if event.get("target_pt") is not None:
                _point(event["target_pt"], "effect target_pt")
        elif op == "card":
            require(event.get("kind") in V2_CARDS, f"unknown card {event.get('kind')}")
            require(isinstance(event.get("title"), str) and isinstance(event.get("text"), str), "card needs title and text")
            require(_is_int(event.get("frames")) and event["frames"] > 0, "card frames must be positive")
        elif op == "hi_action":
            actor = event.get("actor", event.get("target"))
            require(isinstance(actor, str) and actor in actor_ids, "hi_action actor must be in the shot")
            name = event.get("hi_action", event.get("action"))
            require(isinstance(name, str) and bool(name.strip()), "hi_action needs an action name")
            if event.get("hi_frame") is not None:
                require(_is_int(event.get("hi_frame")) and event["hi_frame"] >= 0, "hi_frame must be >= 0")
        else:
            require(False, f"Unknown event {op}")


def validate_stage_v2(stage: dict, root: Path, output_mode: str | None = None) -> None:
    require(isinstance(stage, dict) and stage.get("renderer") == "godot_pixel" and stage.get("schema_version") == 2, "Expected a godot_pixel v2 stage")
    total = stage.get("total_frames")
    require(stage.get("fps") == FPS and _is_int(total) and 0 < total <= 24 * 60 * 60, "Invalid stage duration or frame rate")
    library = _relative_dir(root, stage.get("library"), "library")
    for folder_name in ("scenes", "characters", "props", "fonts"):
        require((library / folder_name).is_dir(), f"library is missing {folder_name}")
    require((library / "fonts" / "default.ttf").is_file(), "library is missing fonts/default.ttf")
    shots = stage.get("shots")
    require(isinstance(shots, list) and shots, "Stage requires shots")
    cast = stage.get("cast")
    require(isinstance(cast, dict), "cast must be an object")
    characters = {}
    for actor_id, member in cast.items():
        _named_id(actor_id, "cast id")
        require(isinstance(member, dict), "cast entry must be an object")
        char_id = _named_id(member.get("char_id"), "char_id")
        characters[actor_id] = _load_character_v2(library, char_id, _stage_shot_for_actor(shots, actor_id))
    stage_props = stage.get("props", {})
    require(isinstance(stage_props, dict), "props must be an object")
    prop_states = {}
    for prop_id, member in stage_props.items():
        _named_id(prop_id, "prop id")
        require(isinstance(member, dict), "prop entry must be an object")
        asset_id = _named_id(member.get("prop_id"), "prop_id")
        shot_id, kind = _stage_shot_for_prop(shots, prop_id, asset_id)
        prop_states[prop_id] = _load_prop_states(library, asset_id, shot_id, kind)
    scene_cache = {}
    end = 0
    ids = set()
    for shot in shots:
        require(isinstance(shot, dict), "shot must be an object")
        start, end_frame = shot.get("start_frame"), shot.get("end_frame")
        require(_is_int(start) and start == end and _is_int(end_frame) and start < end_frame <= total, "Non-contiguous shot ranges")
        require(isinstance(shot.get("id"), str) and shot["id"] and shot["id"] not in ids, "Missing or duplicate shot ID")
        ids.add(shot["id"])
        scene_id = shot.get("scene_id")
        if scene_id not in scene_cache:
            scene_cache[scene_id] = _load_scene_v2(library, scene_id)
        scene, scene_dir = scene_cache[scene_id]
        raw_state = shot.get("scene_state", {})
        require(isinstance(raw_state, dict), "scene_state must be an object")
        for target, value in raw_state.items():
            _accept_scene_state(scene, target, value)
            _require_state_file(scene_dir, scene, target, value)
        actors = shot.get("actors")
        require(isinstance(actors, list), "actors must be a list")
        actor_ids = set()
        for actor in actors:
            require(isinstance(actor, dict), "actor must be an object")
            actor_id = actor.get("id")
            require(isinstance(actor_id, str) and actor_id in characters and actor_id not in actor_ids, "Unknown or duplicate actor")
            actor_ids.add(actor_id)
            if "scale" in actor and actor.get("scale") is not None:
                _check_scale(actor.get("scale"))
            _check_tracks(actor, start, end_frame, characters[actor_id])
        present = {}
        raw_props = shot.get("props", [])
        require(isinstance(raw_props, list), "shot props must be a list")
        if "vehicle_interior" in scene or (isinstance(scene.get("drive_fpv"), dict) and scene["drive_fpv"].get("cockpit", True)):
            require(not actors and not raw_props, "cockpit shot cannot draw external actors or props")
        for item in raw_props:
            require(isinstance(item, dict), "shot prop must be an object")
            prop_id = item.get("id")
            require(isinstance(prop_id, str) and prop_id in prop_states and prop_id not in present, "unknown or duplicate shot prop")
            has_holder = "holder" in item and item.get("holder") is not None
            has_at = "at" in item and item.get("at") is not None
            require(has_holder != has_at, "shot prop needs holder or at")
            if has_holder:
                require(item["holder"] in actor_ids, "prop holder is not in the shot")
                holder, at = item["holder"], None
            else:
                holder, at = None, _point(item["at"], "prop at")
            state = item.get("state", "default")
            require(isinstance(state, str) and state in prop_states[prop_id], "unknown prop state")
            present[prop_id] = {"holder": holder, "at": at, "state": state, "mounted": bool(item.get("mount", False))}
        _check_camera(shot.get("camera"), actor_ids, present, _master_size(scene))
        if shot.get("fpv_overlay"):
            _load_prop_states(library, _named_id(shot.get("fpv_overlay"), "fpv_overlay"), shot["id"], "prop")
        _check_events(shot.get("events", []), start, end_frame, actor_ids, present, prop_states, scene, scene_dir)
        end = end_frame
    require(end == total, "Shots must cover the full episode")
    if "output_mode" in stage:
        require(stage.get("output_mode") in OUTPUT_MODES, "output_mode must be production, demo, or debug")
    effective_mode = output_mode if output_mode is not None else stage.get("output_mode", "production")
    require(effective_mode in OUTPUT_MODES, "output_mode must be production, demo, or debug")
    if effective_mode == "production":
        _require_chapter_end_tail(shots)
    last_caption = 0
    for cue in stage.get("captions", []):
        start, end = cue.get("start_frame"), cue.get("end_frame")
        require(type(start) is int and type(end) is int and last_caption <= start < end <= total and isinstance(cue.get("text"), str) and bool(cue["text"].strip()), "Missing or overlapping subtitle cue")
        last_caption = end
    for track in stage.get("audio_tracks", []):
        asset_file(root, track.get("file"))
        require(type(track.get("start_ms")) is int and 0 <= track["start_ms"] < total * 1000 / FPS, "Audio cue outside stage")
        if track.get("end_ms") is not None:
            require(type(track["end_ms"]) is int and track["end_ms"] > track["start_ms"], "Invalid audio end_ms")
        level = track.get("volume", 1)
        require(type(level) in (int, float) and 0 <= level <= 2, "Invalid track volume")
        for property_name in ("fade_in", "fade_out"):
            seconds = track.get(property_name, 0)
            require(type(seconds) in (int, float) and 0 <= seconds <= total / FPS, f"Invalid {property_name}")
    if lock := stage.get("asset_lock"):
        path = asset_file(root, lock["path"])
        require(hashlib.sha256(path.read_bytes()).hexdigest() == lock.get("sha256"), "Asset lock checksum mismatch")
        for entry in json.loads(path.read_text(encoding="utf-8")).get("assets", []):
            if "path" in entry and "sha256" in entry:
                locked_asset = asset_file(root, entry["path"])
                require(hashlib.sha256(locked_asset.read_bytes()).hexdigest() == entry["sha256"], f"Asset checksum mismatch for {entry['path']}")


def caption_kind(cue) -> str:
    kind = cue.get("kind", cue.get("caption_kind", "narration"))
    if kind in {"dialogue", "narration", "demo_note", "debug"}:
        return kind
    return "narration"


def caption_is_developer_note(cue) -> bool:
    """True when a cue is a demo/debug note or obvious pipeline telemetry."""
    if caption_kind(cue) in DEMO_CAPTION_KINDS:
        return True
    text = str(cue.get("text") or "")
    folded = text.lower()
    return any(marker.lower() in folded for marker in TELEMETRY_MARKERS)


def filter_captions(captions, output_mode="production"):
    """Drop developer captions in production. Demo and debug keep them."""
    rows = list(captions or [])
    if output_mode != "production":
        return rows
    return [cue for cue in rows if not caption_is_developer_note(cue)]


def _era_violation_messages(violations) -> list[str]:
    if not violations:
        return []
    if isinstance(violations, dict):
        items = violations.get("violations")
        if items is None:
            items = violations.get("issues")
        if items is None:
            if violations.get("ok") is True:
                return []
            return [json.dumps(violations, ensure_ascii=False)]
        violations = items
    if isinstance(violations, str):
        return [violations] if violations.strip() else []
    if isinstance(violations, (list, tuple)):
        return [str(item) for item in violations if str(item).strip()]
    return [str(violations)]


def apply_era_gate(story_spec, theme_id, library, mode) -> None:
    """Call asset_era_gate when that module exists. Production violations abort."""
    if not theme_id:
        return
    try:
        from asset_era_gate import validate_stage_assets
    except ImportError:
        return
    violations = validate_stage_assets(story_spec, theme_id, library, mode=mode)
    messages = _era_violation_messages(violations)
    if mode == "production" and messages:
        raise ValueError("Era asset violations:\n- " + "\n- ".join(messages))


def _require_chapter_end_tail(shots) -> None:
    """In production, only a credits shot may start at or after chapter_end."""
    for shot in shots:
        if not shot.get("chapter_end"):
            continue
        cutoff = shot.get("end_frame")
        if not _is_int(cutoff):
            continue
        for later in shots:
            if later.get("is_credits"):
                continue
            start = later.get("start_frame")
            if _is_int(start) and start >= cutoff:
                require(
                    False,
                    f"shot {later.get('id')} starts at or after chapter_end ({cutoff})",
                )


def timestamp(frame):
    ms = round(frame * 1000 / FPS)
    return f"{ms // 3_600_000:02}:{ms // 60_000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def subtitle_text(cue) -> str:
    """A cue as it is shown. A spoken line carries its speaker's name and a warmer colour, so it
    reads apart from the narration around it."""
    text = cue["text"].strip()
    if caption_kind(cue) != "dialogue":
        return text
    speaker = str(cue.get("speaker") or "").strip()
    return f'<font color="#ffe08a">{speaker}：{text}</font>' if speaker else f'<font color="#ffe08a">{text}</font>'


def make_subtitles(captions, target, output_mode="production"):
    visible = filter_captions(captions, output_mode)
    cues = [
        f"{i}\n{timestamp(cue['start_frame'])} --> {timestamp(cue['end_frame'])}\n{subtitle_text(cue)}"
        for i, cue in enumerate(visible, 1)
    ]
    target.write_text("\n\n".join(cues) + ("\n" if cues else ""), encoding="utf-8")


def audio_mix(stage, source_root, *, stream_delays=False):
    from action_audio import mix_cues

    duration = stage["total_frames"] / FPS
    inputs = ["-f", "lavfi", "-t", str(duration), "-i", "anullsrc=r=48000:cl=stereo"]
    filters = []
    labels = ["[1:a]"]
    for idx, (track, processing) in enumerate(mix_cues(stage.get("audio_tracks", [])), 2):
        if track.get("loop"):
            inputs += ["-stream_loop", "-1"]
        inputs += ["-i", str(asset_file(source_root, track["file"]))]
        length = duration - track["start_ms"] / 1000
        if track.get("end_ms") is not None:
            length = min(length, max(0.05, (int(track["end_ms"]) - int(track["start_ms"])) / 1000.0))
        chain = f"[{idx}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=duration={length:.6f},volume={track.get('volume', 1)}"
        chain += processing
        if fade := track.get("fade_in"):
            chain += f",afade=t=in:d={float(fade):.6f}"
        if fade := track.get("fade_out"):
            chain += f",afade=t=out:st={max(0, length - fade):.6f}:d={float(fade):.6f}"
        delay_ms = track["start_ms"]
        if stream_delays and delay_ms > 0:
            # Concat streams leading silence without allocating a full delay buffer per voice.
            filters.extend([
                f"{chain}[clip{idx}]",
                f"aevalsrc=0|0:s=48000,atrim=end_sample={delay_ms * 48}[lead{idx}]",
                f"[lead{idx}][clip{idx}]concat=n=2:v=0:a=1[a{idx}]",
            ])
        else:
            filters.append(f"{chain},adelay={delay_ms}:all=1[a{idx}]")
        labels.append(f"[a{idx}]")
    filters.append("".join(labels) + f"amix=inputs={len(labels)}:duration=first:normalize=0,alimiter=limit=0.92:level=false:latency=true[mix]")
    return inputs, ";".join(filters)


_CHASE_PLATES = (
    "highway_forward_1280x720.png",
    "highway_rear_mirror_640x240.png",
    "moto_front_mirror_cutout.png",
    "moto_rear3q_cutout.png",
    "suv_rear3q_cutout.png",
)


def _clean_dir_map(raw) -> dict:
    if not isinstance(raw, dict):
        return {}
    mapped = {}
    for key, value in raw.items():
        if isinstance(key, str) and isinstance(value, str) and key.strip() and value.strip():
            mapped[key.strip()] = value.strip()
    return mapped


def resolve_render_profile(render_mode: str | None, aspect: str, style: dict | None = None) -> dict:
    """Separate logical coordinates from the pixels that are actually drawn.

    ``pixel`` is the regression path: Godot still composites at DIMENSIONS and
    FFmpeg nearest-scales once by V2_SCALE. ``realism`` and ``native_720p``
    composite at logical × draw_scale and do not scale a second time.
    """
    requested = render_mode or "pixel"
    native = requested in {"realism", "native_720p"}
    if requested not in RENDER_MODES:
        raise ValueError("render_mode must be pixel, realism, or native_720p")
    if aspect not in DIMENSIONS:
        raise ValueError(f"unknown aspect {aspect}")
    logical_w, logical_h = DIMENSIONS[aspect]
    overrides = dict(style or {})
    output_scale = V2_SCALE[aspect]
    draw_scale = int(overrides.get("draw_scale", output_scale if native else 1))
    if not native:
        draw_scale = 1
    if draw_scale < 1:
        raise ValueError("draw_scale must be >= 1")
    # Integer nearest sampling is what turns a low-res cell into visible blocks.
    # Palette, hard outline, and black stroke stay off unless a probe asks for them,
    # so the pixel regression is not posterized a second time on top of baked art.
    integer_scale = bool(overrides.get("integer_scale", not native))
    fixed_palette = bool(overrides.get("fixed_palette", False))
    hard_outline = bool(overrides.get("hard_outline", False))
    black_stroke = bool(overrides.get("black_stroke", False))
    if native:
        viewport = (logical_w * draw_scale, logical_h * draw_scale)
        ffmpeg_scale = 1
    else:
        viewport = (logical_w, logical_h)
        ffmpeg_scale = output_scale
    output = (viewport[0] * ffmpeg_scale, viewport[1] * ffmpeg_scale)
    return {
        "render_mode": "realism" if native else "pixel",
        "requested": requested,
        "aspect": aspect,
        "logical": [logical_w, logical_h],
        "draw_scale": draw_scale,
        "viewport": [viewport[0], viewport[1]],
        "ffmpeg_scale": ffmpeg_scale,
        "output": [output[0], output[1]],
        "integer_scale": integer_scale,
        "fixed_palette": fixed_palette,
        "hard_outline": hard_outline,
        "black_stroke": black_stroke,
        "sample_filter": "nearest" if integer_scale else "lanczos",
        "anchor_log": bool(overrides.get("anchor_log", False)),
        "anchor_frame": int(overrides.get("anchor_frame", 0)),
        "hi_character_dir": _native_hi_character_dir(overrides) if native else "",
        "hand_hi_name": "wheel_hands_rot_sheet_hi.png",
        "hi_bg_path": str(overrides.get("hi_bg_path") or "") if native else "",
        "hi_bg_skip_occluders": bool(overrides.get("hi_bg_skip_occluders", False)) if native else False,
        "hi_prop_dir": str(overrides.get("hi_prop_dir") or "") if native else "",
        "hi_prop_overrides": _hi_prop_override_map(overrides.get("hi_prop_overrides")) if native else {},
        "hi_character_map": _clean_dir_map(overrides.get("hi_character_map")) if native else {},
    }


def _native_hi_character_dir(overrides: dict) -> str:
    default = str(ROOT / "output" / "stage7" / "realism_pass" / "characters")
    if "hi_character_dir" in overrides and str(overrides.get("hi_character_dir") or "").strip():
        return str(overrides["hi_character_dir"]).strip()
    return default if overrides.get("historical_art", True) else ""


def _hi_prop_override_map(raw) -> dict:
    if not isinstance(raw, dict):
        return {}
    mapped = {}
    for key, value in raw.items():
        if isinstance(key, str) and isinstance(value, str) and key.strip() and value.strip():
            mapped[key.strip()] = value.strip()
    return mapped


def merge_realism_style(stage: dict | None, style: dict | None, render_mode: str) -> dict:
    """Copy stage hi-res fields into the profile style when the CLI did not set them.

    Shot-level ``hi_bg_path`` stays on the shot. The player resolves
    shot, then stage, then this profile (CLI ``--hi-bg``).
    """
    merged = dict(style or {})
    if render_mode not in {"realism", "native_720p"}:
        return merged
    stage = stage or {}
    if stage.get("asset_profile") in {"wasteland_v7", "ming_adult_cast"}:
        merged["historical_art"] = False
    if not str(merged.get("hi_bg_path") or "").strip():
        raw = stage.get("hi_bg_path")
        if isinstance(raw, str) and raw.strip():
            merged["hi_bg_path"] = raw.strip()
    if "hi_bg_skip_occluders" not in merged and "hi_bg_skip_occluders" in stage:
        merged["hi_bg_skip_occluders"] = bool(stage.get("hi_bg_skip_occluders"))
    if not str(merged.get("hi_prop_dir") or "").strip():
        raw = stage.get("hi_prop_dir")
        if isinstance(raw, str) and raw.strip():
            merged["hi_prop_dir"] = raw.strip()
    if "hi_prop_overrides" not in merged and isinstance(stage.get("hi_prop_overrides"), dict):
        merged["hi_prop_overrides"] = dict(stage["hi_prop_overrides"])
    if not str(merged.get("hi_character_dir") or "").strip():
        raw = stage.get("hi_character_dir")
        if isinstance(raw, str) and raw.strip():
            merged["hi_character_dir"] = raw.strip()
    if "hi_character_map" not in merged:
        mapped = _clean_dir_map(stage.get("hi_character_map"))
        if mapped:
            merged["hi_character_map"] = mapped
    return merged


def hi_sequence_index(local: int, fps: float, loop: bool, count: int) -> int:
    """Match the player: tick = int(local * fps / 24), then loop or clamp."""
    total = max(1, int(count))
    tick = int(float(local) * float(fps) / 24.0)
    if loop:
        return tick % total
    return min(max(0, tick), total - 1)


def hi_door_nudge(action_name: str, flip_side: bool, *, manifest: bool) -> int:
    """Seven logical pixels were a hand patch for uncut plates. Manifest frames stay put."""
    if manifest:
        return 0
    if action_name == "door_open" and flip_side:
        return 7
    return 0


def hi_bg_target_size(master_w: int, master_h: int, draw_scale: int) -> tuple[int, int]:
    scale = int(draw_scale)
    return (int(master_w) * scale, int(master_h) * scale)


def effective_hi_background(stage: dict | None, shot: dict | None, profile: dict | None) -> tuple[str, bool]:
    """shot hi_bg_path, then stage, then render_profile (CLI --hi-bg)."""
    stage = stage or {}
    shot = shot or {}
    profile = profile or {}
    path = str(profile.get("hi_bg_path") or "").strip()
    skip = bool(profile.get("hi_bg_skip_occluders", False))
    stage_path = stage.get("hi_bg_path")
    if isinstance(stage_path, str) and stage_path.strip():
        path = stage_path.strip()
    if "hi_bg_skip_occluders" in stage:
        skip = bool(stage.get("hi_bg_skip_occluders"))
    shot_path = shot.get("hi_bg_path")
    if isinstance(shot_path, str) and shot_path.strip():
        path = shot_path.strip()
    if "hi_bg_skip_occluders" in shot:
        skip = bool(shot.get("hi_bg_skip_occluders"))
    return path, skip


def effective_hi_props(stage: dict | None, profile: dict | None) -> tuple[str, dict]:
    stage = stage or {}
    profile = profile or {}
    prop_dir = str(profile.get("hi_prop_dir") or "").strip()
    overrides = _hi_prop_override_map(profile.get("hi_prop_overrides"))
    raw_dir = stage.get("hi_prop_dir")
    if isinstance(raw_dir, str) and raw_dir.strip():
        prop_dir = raw_dir.strip()
    if isinstance(stage.get("hi_prop_overrides"), dict):
        overrides.update(_hi_prop_override_map(stage.get("hi_prop_overrides")))
    return prop_dir, overrides


def resolve_hi_file(source_root: Path, raw: str) -> Path | None:
    text = str(raw or "").strip()
    if not text:
        return None
    path = Path(text)
    options = [path] if path.is_absolute() else [Path(source_root) / path, path]
    for option in options:
        if option.is_file():
            return option
    return options[0]


def resolve_hi_dir(source_root: Path, raw: str) -> Path | None:
    text = str(raw or "").strip()
    if not text:
        return None
    path = Path(text)
    options = [path] if path.is_absolute() else [Path(source_root) / path, path]
    for option in options:
        if option.is_dir():
            return option
    return options[0]


def describe_hi_background(stage, shot, profile, source_root, master_size, draw_scale) -> dict:
    """Realism plate spec. A missing PNG does not hide the low-res occluders."""
    raw, skip = effective_hi_background(stage, shot, profile)
    resolved = resolve_hi_file(Path(source_root), raw) if raw else None
    exists = bool(resolved is not None and resolved.is_file())
    canvas = hi_bg_target_size(int(master_size[0]), int(master_size[1]), int(draw_scale))
    size = _png_size(resolved) if exists else None
    active = bool((profile or {}).get("render_mode") == "realism" and exists)
    return {
        "active": active,
        "path": resolved.as_posix() if resolved is not None else "",
        "skip_occluders": bool(active and skip),
        "draw_occluders": not (active and skip),
        "canvas": [canvas[0], canvas[1]],
        "source_size": [size[0], size[1]] if size else [0, 0],
        "needs_scale": bool(size and (size[0], size[1]) != canvas),
        "filter": "lanczos",
    }


def fit_hi_background(source: Path, canvas: tuple[int, int]):
    """Lanczos-fit a native background onto the draw canvas. Matching sizes stay 1:1."""
    from PIL import Image as PILImage

    image = PILImage.open(source).convert("RGBA")
    dest = (max(1, int(canvas[0])), max(1, int(canvas[1])))
    if image.size == dest:
        return image
    return image.resize(dest, PILImage.Resampling.LANCZOS)


def find_hi_prop_meta(prop_id: str, prop_dir: str, overrides: dict, source_root: Path) -> Path | None:
    raw = ""
    if isinstance(overrides, dict):
        raw = str(overrides.get(prop_id) or "").strip()
    if raw:
        named = resolve_hi_file(source_root, raw)
        if named is not None and named.is_file():
            return named
    folder = resolve_hi_dir(source_root, prop_dir) if prop_dir else None
    if folder is None:
        return None
    direct = folder / f"{prop_id}_hi_meta.json"
    if direct.is_file():
        return direct
    if not folder.is_dir():
        return None
    for path in sorted(folder.glob("*_hi_meta.json")):
        data = _read_json_dict(path)
        if str(data.get("prop_id") or "") == prop_id:
            return path
    return None


def _path_beside(base_file: Path, relative: str, source_root: Path) -> Path:
    text = str(relative or "").strip()
    path = Path(text)
    if path.is_absolute():
        return path
    beside = base_file.parent / path
    if beside.is_file():
        return beside
    rooted = Path(source_root) / path
    if rooted.is_file():
        return rooted
    return beside


def resolve_hi_prop_state(prop_id: str, state: str, prop_dir: str, overrides: dict, source_root: Path) -> dict | None:
    meta_path = find_hi_prop_meta(prop_id, prop_dir, overrides, Path(source_root))
    if meta_path is None:
        return None
    meta = _read_json_dict(meta_path)
    states = meta.get("states") if isinstance(meta.get("states"), dict) else {}
    file_name = states.get(state)
    used = state
    if not isinstance(file_name, str) or not file_name.strip():
        file_name = states.get("default")
        used = "default"
    if not isinstance(file_name, str) or not file_name.strip():
        return None
    image = _path_beside(meta_path, file_name.strip(), Path(source_root))
    foot = meta.get("foot") if isinstance(meta.get("foot"), (list, tuple)) else [0, 0]
    foot_xy = [int(foot[0]), int(foot[1])] if len(foot) >= 2 else [0, 0]
    return {
        "prop_id": str(meta.get("prop_id") or prop_id),
        "state": used,
        "meta": meta_path.as_posix(),
        "file": image.as_posix(),
        "foot": foot_xy,
        "exists": image.is_file(),
    }


def place_hi_prop(world_xy, foot, image_size, draw_scale: int, flip: bool = False) -> dict:
    """Pin a native prop to the logical contact: canvas = world * draw_scale - foot."""
    width = int(image_size[0])
    anchor_x = int(foot[0])
    anchor_y = int(foot[1])
    if flip:
        anchor_x = width - 1 - anchor_x
    scale = int(draw_scale)
    return {
        "x": int(world_xy[0]) * scale - anchor_x,
        "y": int(world_xy[1]) * scale - anchor_y,
        "foot": [anchor_x, anchor_y],
        "canvas_ready": True,
        "shadow": "logical",
    }


def hi_event_action(events, frame: int, actor_id: str) -> dict | None:
    """Latest hi_action streak. hi_frame applies only on the event's own frame."""
    chosen = ""
    start = 0
    explicit = None
    found = False
    for event in events or []:
        if not isinstance(event, dict):
            continue
        ev_frame = event.get("frame")
        if not isinstance(ev_frame, int):
            continue
        if ev_frame > int(frame):
            break
        who = event.get("actor") or event.get("target") or ""
        if who and actor_id and str(who) != str(actor_id):
            continue
        name = ""
        if isinstance(event.get("hi_action"), str) and event["hi_action"].strip():
            name = event["hi_action"].strip()
        elif event.get("op") == "hi_action":
            raw = event.get("action") or event.get("hi_action") or ""
            name = str(raw).strip()
        if not name:
            continue
        if name != chosen:
            chosen = name
            start = ev_frame
        found = True
        if ev_frame == int(frame) and isinstance(event.get("hi_frame"), int) and event["hi_frame"] >= 0:
            explicit = int(event["hi_frame"])
    if not found:
        return None
    return {"name": chosen, "start": start, "local": max(0, int(frame) - start), "index": explicit}


def _frame_entry(entry) -> tuple[str, list | None]:
    if isinstance(entry, str):
        return entry.strip(), None
    if isinstance(entry, dict):
        foot = entry.get("foot")
        parsed = None
        if isinstance(foot, (list, tuple)) and len(foot) >= 2:
            parsed = [int(foot[0]), int(foot[1])]
        return str(entry.get("file") or "").strip(), parsed
    return "", None


def select_actor_frame(
    manifest: dict,
    *,
    action: str,
    direction: str,
    local: int,
    events=None,
    frame: int = 0,
    actor_id: str = "",
    pose_name: str = "",
) -> dict | None:
    """Pick one manifest frame. Actions win over single-direction stills."""
    actions = manifest.get("actions") if isinstance(manifest.get("actions"), dict) else {}
    dirs = manifest.get("dirs") if isinstance(manifest.get("dirs"), dict) else {}
    event = hi_event_action(events, frame, actor_id)
    action_name = ""
    use_local = int(local)
    explicit = None
    if event and event["name"] in actions:
        action_name = event["name"]
        use_local = int(event["local"])
        explicit = event["index"]
    elif action in actions:
        action_name = str(action)
    elif action in {"look_around", "head_turn"} and "head_turn" in actions:
        action_name = "head_turn"
    elif pose_name and pose_name in actions:
        action_name = str(pose_name)
    if action_name:
        spec = actions.get(action_name)
        frames = spec.get("frames") if isinstance(spec, dict) else None
        if not isinstance(frames, list) or not frames:
            return None
        fps = float(spec.get("fps", 1) or 1) if isinstance(spec, dict) else 1.0
        loop = bool(spec.get("loop", False)) if isinstance(spec, dict) else False
        if explicit is None:
            index = hi_sequence_index(use_local, fps, loop, len(frames))
        else:
            index = min(max(0, int(explicit)), len(frames) - 1)
        file_name, foot = _frame_entry(frames[index])
        if not file_name:
            return None
        return {
            "source": "action",
            "action": action_name,
            "index": index,
            "file": file_name,
            "foot": foot,
            "fps": fps,
            "loop": loop,
        }
    dir_key = ""
    if pose_name and pose_name in dirs:
        dir_key = str(pose_name)
    elif direction in dirs:
        dir_key = str(direction)
    elif "side" in dirs:
        dir_key = "side"
    if not dir_key:
        return None
    file_name, foot = _frame_entry(dirs[dir_key])
    if not file_name:
        return None
    return {
        "source": "dir",
        "action": dir_key,
        "index": 0,
        "file": file_name,
        "foot": foot,
        "fps": 1,
        "loop": False,
    }


def place_manifest_sprite(
    *,
    world_xy,
    foot,
    image_size,
    draw_scale: int,
    flip: bool,
    body_h: int,
    target_height_px: int | None = None,
) -> dict:
    """1:1 when the frame is already target or canvas height. Otherwise one Lanczos fit.

    The returned foot is the anchor after scale and flip. Door-open does not add 7px.
    """
    src_w = int(image_size[0])
    src_h = int(image_size[1])
    anchor_x = int(foot[0])
    anchor_y = int(foot[1])
    canvas_h = max(1, int(body_h)) * int(draw_scale)
    target = int(target_height_px or 0)
    dest_h = target if target > 0 else canvas_h
    normalized = src_h == dest_h or src_h == canvas_h
    out_w = src_w
    out_h = src_h
    if not normalized and src_h > 0 and dest_h > 0:
        out_h = dest_h
        out_w = max(1, int(float(src_w) * float(dest_h) / float(src_h)))
        anchor_x = int(float(anchor_x) * float(dest_h) / float(src_h))
        anchor_y = int(float(anchor_y) * float(dest_h) / float(src_h))
    if flip:
        anchor_x = out_w - 1 - anchor_x
    scale = int(draw_scale)
    return {
        "x": int(world_xy[0]) * scale - anchor_x,
        "y": int(world_xy[1]) * scale - anchor_y,
        "w": out_w,
        "h": out_h,
        "foot": [anchor_x, anchor_y],
        "scaled": not normalized,
        "nudge": 0,
        "filter": "lanczos" if not normalized else "none",
    }


def place_hi_actor_frame(
    manifest: dict,
    manifest_path: Path,
    *,
    action: str,
    direction: str,
    local: int,
    world_xy,
    draw_scale: int,
    flip: bool,
    body_h: int,
    events=None,
    frame: int = 0,
    actor_id: str = "",
    pose_name: str = "",
) -> dict | None:
    chosen = select_actor_frame(
        manifest,
        action=action,
        direction=direction,
        local=local,
        events=events,
        frame=frame,
        actor_id=actor_id,
        pose_name=pose_name,
    )
    if not chosen:
        return None
    image = _path_beside(Path(manifest_path), chosen["file"], Path(manifest_path).parent)
    size = _png_size(image) if image.is_file() else None
    if not size:
        return None
    foot = chosen["foot"] if chosen["foot"] is not None else [size[0] // 2, size[1] - 1]
    target = manifest.get("target_height_px")
    placed = place_manifest_sprite(
        world_xy=world_xy,
        foot=foot,
        image_size=size,
        draw_scale=draw_scale,
        flip=flip,
        body_h=body_h,
        target_height_px=int(target) if isinstance(target, (int, float)) and not isinstance(target, bool) else None,
    )
    placed["file"] = image.as_posix()
    placed["index"] = chosen["index"]
    placed["action"] = chosen["action"]
    placed["source"] = chosen["source"]
    placed["nudge"] = hi_door_nudge(chosen["action"], flip, manifest=True)
    return placed


def _manifest_relative_files(manifest: dict) -> list[str]:
    files = []
    actions = manifest.get("actions") if isinstance(manifest.get("actions"), dict) else {}
    for spec in actions.values():
        if not isinstance(spec, dict):
            continue
        for entry in spec.get("frames") or []:
            file_name, _foot = _frame_entry(entry)
            if file_name:
                files.append(file_name)
    dirs = manifest.get("dirs") if isinstance(manifest.get("dirs"), dict) else {}
    for entry in dirs.values():
        file_name, _foot = _frame_entry(entry)
        if file_name:
            files.append(file_name)
    return files


def _file_signature(path: Path) -> dict:
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    try:
        stat = resolved.stat()
    except OSError:
        return {"path": resolved.as_posix(), "missing": True}
    if not resolved.is_file():
        return {"path": resolved.as_posix(), "missing": True}
    return {"path": resolved.as_posix(), "mtime_ns": int(stat.st_mtime_ns), "size": int(stat.st_size)}


def find_actor_frames(char_id: str, hi_dir: Path) -> Path | None:
    if not hi_dir.is_dir():
        return None
    named = hi_dir / f"{char_id}_frames.json"
    if named.is_file():
        return named
    generic = hi_dir / "actor_frames.json"
    if not generic.is_file():
        return None
    data = _read_json_dict(generic)
    owner = str(data.get("char_id") or "")
    if owner in {"", char_id}:
        return generic
    return None


def _shot_character_ids(stage: dict, shot: dict) -> list[str]:
    cast = stage.get("cast") if isinstance(stage.get("cast"), dict) else {}
    found = []
    seen = set()
    for actor in shot.get("actors") or []:
        if not isinstance(actor, dict):
            continue
        member = cast.get(actor.get("id")) if isinstance(cast.get(actor.get("id")), dict) else {}
        char_id = actor.get("char_id") or member.get("char_id")
        if isinstance(char_id, str) and char_id and char_id not in seen:
            seen.add(char_id)
            found.append(char_id)
    return found


def _shot_prop_asset_ids(stage: dict, shot: dict, source_root: Path) -> list[str]:
    library_rel = stage.get("library") if isinstance(stage.get("library"), str) and stage.get("library") else "library"
    library = Path(source_root) / library_rel
    stage_props = stage.get("props") if isinstance(stage.get("props"), dict) else {}
    slots = set()
    for item in shot.get("props") or []:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            slots.add(item["id"])
    for event in shot.get("events") or []:
        if isinstance(event, dict) and isinstance(event.get("prop"), str):
            slots.add(event["prop"])
    found = []
    seen = set()

    def add(asset_id: str) -> None:
        if asset_id and asset_id not in seen:
            seen.add(asset_id)
            found.append(asset_id)

    for slot in sorted(slots):
        member = stage_props.get(slot)
        if isinstance(member, dict) and isinstance(member.get("prop_id"), str):
            add(member["prop_id"])
    scene_id = shot.get("scene_id")
    scene = {}
    if isinstance(scene_id, str) and scene_id:
        scene = _read_json_dict(library / "scenes" / scene_id / "scene.json")
    for item in scene.get("ambient") or []:
        if isinstance(item, dict) and item.get("type") == "prop" and isinstance(item.get("prop_id"), str):
            add(item["prop_id"])
    overlay = shot.get("fpv_overlay") or scene.get("actor_fpv")
    if isinstance(overlay, str) and overlay.strip():
        add(overlay.strip())
    return found


def effective_hi_character_map(stage: dict | None, profile: dict | None) -> dict:
    """Per-character hi-res folders. A profile map wins; otherwise the stage map."""
    profile = profile or {}
    stage = stage or {}
    profile_map = _clean_dir_map(profile.get("hi_character_map"))
    if profile_map:
        return profile_map
    return _clean_dir_map(stage.get("hi_character_map"))


def hi_character_dir_for(char_id: str, stage: dict | None, profile: dict | None, source_root: Path) -> Path | None:
    """Mapped folder for this character, else the single hi_character_dir fallback."""
    mapping = effective_hi_character_map(stage, profile)
    raw = mapping.get(char_id, "")
    if not raw:
        raw = str((profile or {}).get("hi_character_dir") or "").strip()
    if not raw:
        raw = str((stage or {}).get("hi_character_dir") or "").strip()
    if not raw:
        return None
    return resolve_hi_dir(Path(source_root), raw)


def _stage_library(stage: dict, source_root: Path) -> Path:
    raw = stage.get("library") if isinstance(stage.get("library"), str) and stage.get("library") else "library"
    path = Path(raw)
    if path.is_absolute():
        return path
    return (Path(source_root) / path).resolve()


def merged_drive_fpv(stage: dict, shot: dict, source_root: Path) -> dict:
    """Scene drive_fpv with the shot override applied. Empty when this shot is not a drive plate."""
    scene_id = shot.get("scene_id")
    scene: dict = {}
    if isinstance(scene_id, str) and scene_id:
        scene = _read_json_dict(_stage_library(stage, source_root) / "scenes" / scene_id / "scene.json")
    fpv: dict = {}
    if isinstance(scene.get("drive_fpv"), dict):
        fpv.update(scene["drive_fpv"])
    if isinstance(shot.get("drive_fpv"), dict):
        fpv.update(shot["drive_fpv"])
    return fpv


def shot_is_hi_chase(shot: dict, fpv: dict | None = None) -> bool:
    """Exterior chase plate: moto_chase, hi_chase, chase_exterior, or suv_chase."""
    fpv = fpv or {}
    if str(shot.get("kind") or "") == "moto_chase":
        return True
    if bool(shot.get("hi_chase", False)):
        return True
    if bool(fpv.get("chase_exterior", False)) or bool(fpv.get("hi_chase", False)):
        return True
    return str(fpv.get("mode") or "") in {"moto_chase", "suv_chase"}


def shot_uses_hi_cockpit(shot: dict, fpv: dict | None = None) -> bool:
    """First-person cabin. An exterior chase shot does not also composite the cockpit."""
    fpv = fpv or {}
    if shot_is_hi_chase(shot, fpv) or not fpv:
        return False
    mode = str(fpv.get("mode") or "car_fpv")
    return mode == "car_fpv" and bool(fpv.get("cockpit", True))


def realism_chase_dir(stage: dict | None, shot: dict | None, source_root: Path) -> Path:
    """Shot hi_chase_dir, then stage, then the Phase 2 chase folder beside this project."""
    for source in (shot or {}, stage or {}):
        raw = source.get("hi_chase_dir") if isinstance(source, dict) else None
        if isinstance(raw, str) and raw.strip():
            found = resolve_hi_dir(Path(source_root), raw.strip())
            if found is not None and found.is_dir():
                return found
            path = Path(raw.strip())
            return path if path.is_absolute() else Path(source_root) / raw.strip()
    return ROOT / "output" / "stage7" / "realism_pass" / "phase2" / "chase"


def realism_drive_signature_paths(stage: dict, shot: dict, source_root: Path) -> list[Path]:
    """Cockpit plates and phase2/chase textures this realism shot can sample."""
    fpv = merged_drive_fpv(stage, shot, source_root)
    chase = shot_is_hi_chase(shot, fpv)
    cockpit = shot_uses_hi_cockpit(shot, fpv)
    if not chase and not cockpit:
        return []
    paths: list[Path] = []
    chase_dir = realism_chase_dir(stage, shot, source_root)
    for name in _CHASE_PLATES:
        paths.append(chase_dir / name)
    for source in (fpv, shot, stage):
        raw = source.get("hi_road_bg") if isinstance(source, dict) else None
        if isinstance(raw, str) and raw.strip():
            resolved = resolve_hi_file(Path(source_root), raw.strip())
            paths.append(resolved if resolved is not None else Path(raw.strip()))
            break
    if cockpit:
        vehicle_id = str(fpv.get("vehicle_id") or "").strip()
        if vehicle_id:
            vehicle = _stage_library(stage, source_root) / "vehicles" / vehicle_id
            paths.append(vehicle / "cockpit_hi.png")
            paths.append(vehicle / "wheel_hands_rot_sheet_hi.png")
        paths.append(ROOT / "output" / "stage7" / "realism_pass" / "phase2" / "cockpit" / "cockpit_hi_meta.json")
    return paths


def hi_pipeline_manifest(stage: dict, shot: dict, source_root: Path, profile: dict | None) -> dict:
    """Paths plus mtime/size signatures for every hi-res file this realism shot can draw."""
    profile = profile or {}
    source_root = Path(source_root)
    raw_bg, skip = effective_hi_background(stage, shot, profile)
    bg_file = resolve_hi_file(source_root, raw_bg) if raw_bg else None
    prop_dir, overrides = effective_hi_props(stage, profile)
    signatures = []
    seen = set()

    def add_sig(path: Path | None) -> None:
        if path is None:
            return
        sig = _file_signature(path)
        if sig["path"] in seen:
            return
        seen.add(sig["path"])
        signatures.append(sig)

    if raw_bg:
        add_sig(bg_file)
    for prop_id in _shot_prop_asset_ids(stage, shot, source_root):
        meta_path = find_hi_prop_meta(prop_id, prop_dir, overrides, source_root)
        if meta_path is None:
            continue
        add_sig(meta_path)
        meta = _read_json_dict(meta_path)
        states = meta.get("states") if isinstance(meta.get("states"), dict) else {}
        for file_name in states.values():
            if isinstance(file_name, str) and file_name.strip():
                add_sig(_path_beside(meta_path, file_name.strip(), source_root))
    char_map = effective_hi_character_map(stage, profile)
    default_dir = hi_character_dir_for("", stage, profile, source_root)
    for char_id in _shot_character_ids(stage, shot):
        hi_dir = hi_character_dir_for(char_id, stage, profile, source_root)
        if hi_dir is None or not hi_dir.is_dir():
            continue
        manifest_path = find_actor_frames(char_id, hi_dir)
        if manifest_path is not None:
            add_sig(manifest_path)
            manifest = _read_json_dict(manifest_path)
            for file_name in _manifest_relative_files(manifest):
                add_sig(_path_beside(manifest_path, file_name, source_root))
            continue
        for plate in sorted(hi_dir.glob(f"{char_id}_*.png")):
            if plate.is_file():
                add_sig(plate)
    for extra in realism_drive_signature_paths(stage, shot, source_root):
        add_sig(extra)
    signatures.sort(key=lambda item: item["path"])
    return {
        "background": {"path": raw_bg, "skip_occluders": bool(skip)},
        "prop_dir": prop_dir,
        "prop_overrides": overrides,
        "character_dir": default_dir.as_posix() if default_dir is not None else "",
        "character_map": char_map,
        "signatures": signatures,
    }


def seat_rise_px(foot_y: int, seat_y: int, render_mode: str) -> int:
    """Pixel mode still treats seat.y as pixels above the ground.

    Realism uses the cell-space seat: height above the tyre contact is foot.y - seat.y.
    """
    if render_mode == "realism":
        rise = int(foot_y) - int(seat_y)
        return rise if rise > 0 else int(seat_y)
    return int(seat_y)


def canvas_body_px(height_px: int, draw_scale: int) -> int:
    """One scale from logical body height onto the canvas. Do not apply px_per_m again."""
    return int(height_px) * int(draw_scale)


def realism_closeup_choice(library: Path, closeup_id: str) -> dict:
    folder = Path(library) / "closeups" / closeup_id
    hi = folder / "sheet_hi.png"
    low = folder / "sheet.png"
    if hi.is_file():
        size = _png_size(hi) or (0, 0)
        return {"uses_hi": True, "path": hi.as_posix(), "size": [size[0], size[1]]}
    size = _png_size(low) if low.is_file() else None
    return {"uses_hi": False, "path": low.as_posix(), "size": list(size or (0, 0))}


def realism_body_choice(char_id: str, direction: str, hi_dir: Path) -> dict:
    """Prefer a directional plate, then a single full-body hi image. Both must beat 64×96."""
    hi_dir = Path(hi_dir)
    named = hi_dir / f"{char_id}_{direction}.png"
    body = hi_dir / f"{char_id}_body_hi.png"
    path = named if named.is_file() else body if body.is_file() else None
    if path is None:
        return {"uses_hi": False, "path": named.as_posix(), "size": [0, 0]}
    size = _png_size(path) or (0, 0)
    uses_hi = size[0] > 64 and size[1] > 96
    return {"uses_hi": uses_hi, "path": path.as_posix(), "size": [size[0], size[1]]}


def realism_hand_choice(vehicle_dir: Path, frame_count: int = 5) -> dict:
    """A five-frame strip can be wider than 320 and still be the downsampled hand.

    Only a per-frame width above 320 counts as the image from before ``_downsample_premul``.
    """
    vehicle_dir = Path(vehicle_dir)
    hi = vehicle_dir / "wheel_hands_rot_sheet_hi.png"
    low = vehicle_dir / "wheel_hands_rot_sheet.png"
    low_size = _png_size(low) if low.is_file() else None
    low_frame = [low_size[0] // frame_count, low_size[1]] if low_size else [0, 0]
    if not hi.is_file():
        return {
            "uses_hi": False,
            "path": low.as_posix() if low.is_file() else "",
            "size": list(low_size or (0, 0)),
            "frame": low_frame,
            "missing": hi.as_posix(),
        }
    size = _png_size(hi) or (0, 0)
    frame_w = size[0] // max(1, frame_count)
    uses_hi = frame_w > 320
    return {
        "uses_hi": uses_hi,
        "path": hi.as_posix(),
        "size": [size[0], size[1]],
        "frame": [frame_w, size[1]],
        "missing": "" if uses_hi else hi.as_posix(),
    }


def world_to_canvas(point, draw_scale: int) -> tuple[int, int]:
    """One multiply from a logical pixel to the draw surface. Callers must not scale again."""
    scale = int(draw_scale)
    if scale < 1:
        raise ValueError("draw_scale must be >= 1")
    return (int(point[0]) * scale, int(point[1]) * scale)


def map_anchors(points: dict, draw_scale: int) -> dict:
    missing = [name for name in CANVAS_ANCHORS if name not in points]
    if missing:
        raise ValueError("missing anchors: " + ", ".join(missing))
    return {name: world_to_canvas(points[name], draw_scale) for name in CANVAS_ANCHORS}


def anchors_applied_once(logical: dict, canvas: dict, draw_scale: int) -> bool:
    once = map_anchors(logical, draw_scale)
    if canvas != once:
        return False
    if int(draw_scale) == 1:
        return True
    twice = map_anchors(once, draw_scale)
    return all(twice[name] != once[name] for name in CANVAS_ANCHORS)


def subtitle_margin_px(profile: dict) -> tuple[int, int]:
    """Burned captions live in encoded pixels. MarginV is not multiplied by draw_scale."""
    return (0, int(profile["output"][1]) - SUBTITLE_MARGIN_V)


def _profile_for_digest(profile: dict) -> dict:
    keys = (
        "render_mode", "draw_scale", "logical", "viewport", "ffmpeg_scale", "output",
        "integer_scale", "fixed_palette", "hard_outline", "black_stroke", "sample_filter",
    )
    digested = {key: profile[key] for key in keys}
    # Pixel hashes stay on the historical key set. Realism also fingerprints hi-res inputs.
    if profile.get("render_mode") == "realism":
        digested.update({
            "hi_character_dir": str(profile.get("hi_character_dir") or ""),
            "hi_bg_path": str(profile.get("hi_bg_path") or ""),
            "hi_bg_skip_occluders": bool(profile.get("hi_bg_skip_occluders", False)),
            "hi_prop_dir": str(profile.get("hi_prop_dir") or ""),
            "hi_prop_overrides": _hi_prop_override_map(profile.get("hi_prop_overrides")),
        })
        char_map = _clean_dir_map(profile.get("hi_character_map"))
        if char_map:
            digested["hi_character_map"] = char_map
    return digested


def _png_size(path: Path) -> tuple[int, int] | None:
    try:
        with path.open("rb") as handle:
            header = handle.read(24)
    except OSError:
        return None
    if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
        return None
    width = int.from_bytes(header[16:20], "big")
    height = int.from_bytes(header[20:24], "big")
    if width <= 0 or height <= 0:
        return None
    return width, height


def _subtitle_font_name(captions: list | None = None, language: str = "") -> str:
    lang = (language or "").strip().lower()
    text = " ".join(str(item.get("text") or "") for item in (captions or []) if isinstance(item, dict))
    has_hangul = lang.startswith("ko") or any("\uac00" <= ch <= "\ud7a3" for ch in text)
    has_kana = lang.startswith("ja") or any("\u3040" <= ch <= "\u30ff" for ch in text)
    if os.name == "nt":
        if has_hangul:
            return "Malgun Gothic"
        if has_kana:
            return "Yu Gothic UI"
        return "Microsoft YaHei"
    if has_hangul:
        return "Noto Sans CJK KR"
    if has_kana:
        return "Noto Sans CJK JP"
    return "Noto Sans CJK SC"


def _video_filters(
    profile: dict,
    burn_captions: bool,
    aspect: str,
    *,
    captions: list | None = None,
    language: str = "",
) -> str:
    parts = []
    if int(profile["ffmpeg_scale"]) != 1:
        flags = "neighbor" if profile["integer_scale"] else "lanczos"
        out_w, out_h = profile["output"]
        parts.append(f"scale={out_w}:{out_h}:flags={flags}")
    if burn_captions:
        font = _subtitle_font_name(captions, language)
        size = 17 if aspect == "landscape" else 11
        parts.append(
            f"subtitles=episode.zh.srt:force_style='FontName={font},FontSize={size},Outline=1.3,MarginV={SUBTITLE_MARGIN_V}'"
        )
    return ",".join(parts)


def make_project(root, width, height):
    for filename in ("story_player.gd", "story_player.tscn", "story_art.gd"):
        shutil.copyfile(ROOT / filename, root / filename)
    (root / "project.godot").write_text(f'''config_version=5
[application]
config/name="Pixel Story"
run/main_scene="res://story_player.tscn"
[debug]
file_logging/enable_file_logging=false
[display]
window/size/viewport_width={width}
window/size/viewport_height={height}
window/vsync/vsync_mode=0
window/stretch/mode="viewport"
[rendering]
renderer/rendering_method="gl_compatibility"
textures/canvas_textures/default_texture_filter=0
''', encoding="utf-8")


# The player: the scripts a v2 project is made of.
PLAYER_FILES_V2 = ("story_player_v2.gd", "story_player_v2.tscn", "road_art.gd", "juice_fx.gd", "drive_fpv.gd", "iso_battlefield.gd", "environment_fx.gd", "combat_pose.gd", "clinic_insert.gd", "radio_insert.gd", "route_insert.gd", "settlement.gd")
_PLAYER_CODE: dict[tuple, str] = {}


def player_code_digest() -> str:
    """One hash of the player's own code. A shot drawn by other code is another shot: without
    this in its cache digest, a change to how an effect is painted left every cached shot that
    uses it as it was, and a re-render into the same folder showed the old picture."""
    files = [ROOT / "v2" / filename for filename in PLAYER_FILES_V2]
    stamp = tuple((path.name, path.stat().st_mtime_ns, path.stat().st_size) for path in files if path.is_file())
    if stamp not in _PLAYER_CODE:
        digest = hashlib.sha256()
        for path in files:
            if path.is_file():
                digest.update(path.name.encode("utf-8"))
                digest.update(path.read_bytes())
        _PLAYER_CODE.clear()
        _PLAYER_CODE[stamp] = digest.hexdigest()
    return _PLAYER_CODE[stamp]


def make_project_v2(root: Path, width: int, height: int, profile: dict | None = None) -> None:
    v2 = ROOT / "v2"
    for filename in PLAYER_FILES_V2:
        src = v2 / filename
        if src.is_file():
            shutil.copyfile(src, root / filename)
    use_nearest = True if not profile else bool(profile.get("integer_scale", True)) or int(profile.get("draw_scale", 1)) == 1
    texture_filter = 0 if use_nearest else 1
    snap = "true" if use_nearest else "false"
    (root / "project.godot").write_text(f'''config_version=5
[application]
config/name="Pixel Story V2"
run/main_scene="res://story_player_v2.tscn"
[debug]
file_logging/enable_file_logging=false
[display]
window/size/viewport_width={width}
window/size/viewport_height={height}
window/vsync/vsync_mode=0
window/stretch/mode="viewport"
window/dpi/allow_hidpi=false
[rendering]
renderer/rendering_method="gl_compatibility"
textures/canvas_textures/default_texture_filter={texture_filter}
2d/snap/snap_2d_transforms_to_pixel={snap}
2d/snap/snap_2d_vertices_to_pixel={snap}
[gui]
theme/default_font_antialiasing=0
theme/default_font_hinting=0
theme/default_font_subpixel_positioning=0
''', encoding="utf-8")
    if profile:
        (root / "render_profile.json").write_text(
            json.dumps(profile, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )


def inspect_video(ffmpeg, video, stage, width, height, contact_sheet):
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-xerror", "-i", str(video), "-map", "0:v:0", "-map", "0:a:0",
         "-progress", "pipe:1", "-nostats", "-f", "null", "-"],
        check=True, capture_output=True, text=True,
    )
    streams = result.stderr.split("Stream mapping:", 1)[0]
    require("Video: h264" in streams and "Audio: aac" in streams, "Expected H.264 video and AAC audio")
    require(f"{width}x{height}" in streams, "Encoded resolution is wrong")
    # Concat demuxing can report a rounded average rate for short segments.
    # Verify the actual decoded frame count below instead of trusting that label.
    encoded_frames = int([line.split("=", 1)[1] for line in result.stdout.splitlines() if line.startswith("frame=")][-1])
    require(encoded_frames == stage["total_frames"], f"Encoded video has {encoded_frames} frames")
    anchors = {
        (shot["start_frame"] + shot["end_frame"]) // 2 for shot in stage["shots"]
    }
    anchors.update(event["frame"] for shot in stage["shots"] for event in shot.get("events", [])
                   if event["op"] in {"prop_transfer", "prop_use", "set_state"})
    indices = sorted(anchors)
    if len(indices) > 20:
        indices = [indices[round(i * (len(indices) - 1) / 19)] for i in range(20)]
    selection = "+".join(f"eq(n\\,{frame})" for frame in indices)
    rows = (len(indices) + 3) // 4
    subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(video),
                    "-vf", f"select={selection},scale=240:-2:flags=neighbor,tile=4x{rows}:padding=4:margin=4:color=0x151b27",
                    "-frames:v", "1", str(contact_sheet)], check=True)
    return indices


V2_CHUNK_SECONDS = 45


def shot_frame_spans(start: int, end: int, chunk_frames: int | None = None) -> list[tuple[int, int]]:
    """Frame windows for one shot. Split only when the shot itself runs past 45s."""
    limit = FPS * V2_CHUNK_SECONDS if chunk_frames is None else int(chunk_frames)
    require(limit > 0, "chunk size must be positive")
    spans = []
    cursor = int(start)
    stop = int(end)
    while cursor < stop:
        count = min(limit, stop - cursor)
        spans.append((cursor, count))
        cursor += count
    return spans


_SRT_CLOCK = re.compile(r"(\d+):(\d+):(\d+),(\d+)")


def _srt_clock_ms(token: str) -> int | None:
    match = _SRT_CLOCK.search(token)
    if not match:
        return None
    hours, minutes, seconds, millis = (int(match.group(index)) for index in range(1, 5))
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + millis


def _format_srt_clock(millis: int) -> str:
    millis = max(0, int(millis))
    hours, remain = divmod(millis, 3_600_000)
    minutes, remain = divmod(remain, 60_000)
    seconds, remain = divmod(remain, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02},{remain:03}"


def _shift_srt(text: str, start_frame: int) -> str:
    """Move absolute episode cues onto a segment that starts at frame 0."""
    offset = round(int(start_frame) * 1000 / FPS)
    blocks = []
    for raw in re.split(r"\n\s*\n", text.strip()):
        lines = raw.splitlines()
        if len(lines) < 2 or "-->" not in lines[1]:
            continue
        start_token, end_token = (part.strip() for part in lines[1].split("-->", 1))
        start_ms = _srt_clock_ms(start_token)
        end_ms = _srt_clock_ms(end_token)
        if start_ms is None or end_ms is None:
            continue
        start_ms -= offset
        end_ms -= offset
        if end_ms <= 0:
            continue
        body = "\n".join(lines[2:]).strip()
        blocks.append((max(0, start_ms), end_ms, body))
    cues = []
    for index, (start_ms, end_ms, body) in enumerate(blocks, 1):
        cues.append(f"{index}\n{_format_srt_clock(start_ms)} --> {_format_srt_clock(end_ms)}\n{body}")
    return ("\n\n".join(cues) + "\n") if cues else ""


def _segment_video_filter(work: Path, video_filter: str, start: int, burn_captions: bool) -> str:
    """Keep burned captions on the episode clock without rewriting frame PTS.

    setpts=PTS-STARTPTS leaves the last sample duration at 0. The concat demuxer
    then starts the next file one frame early, and that gap stacks at every cut.
    """
    if not start or not burn_captions or "subtitles=episode.zh.srt" not in video_filter:
        return video_filter
    source = work / "episode.zh.srt"
    if not source.is_file():
        return video_filter
    shifted = _shift_srt(source.read_text(encoding="utf-8"), start)
    if not shifted.strip():
        marker = ",subtitles="
        index = video_filter.find(marker)
        return video_filter[:index] if index >= 0 else video_filter
    local_name = f"span_{int(start)}.srt"
    (work / local_name).write_text(shifted, encoding="utf-8")
    return video_filter.replace("episode.zh.srt", local_name, 1)


def _cfr_video_args(frame_count: int) -> list[str]:
    """Constant 24 fps, exact 1/24000 timestamps, High@L4.1 yuv420p.

    CRF 0 is lossless, but x264 then selects High 4:4:4 Predictive, which
    Windows Media Foundation and Chromium/Electron cannot decode.
    AQ, psy, and deblock are off so CRF 18 keeps the nearest-neighbor pixel grid.
    """
    return [
        "-fps_mode", "cfr",
        "-r", str(FPS),
        "-frames:v", str(frame_count),
        "-c:v", "libx264",
        "-profile:v", "high",
        "-level", "4.1",
        "-crf", "18",
        "-bf", "0",
        "-pix_fmt", "yuv420p",
        "-colorspace", "bt709",
        "-color_primaries", "bt709",
        "-color_trc", "bt709",
        "-color_range", "tv",
        # libx264 writes primaries/transfer into the VUI only through x264-params.
        # Without this, ffmpeg -i reports bt709/unknown/unknown instead of bt709.
        "-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709:aq-mode=0:psy=0:no-deblock=1",
        "-video_track_timescale", VIDEO_TIMESCALE,
        "-movie_timescale", VIDEO_TIMESCALE,
        "-use_editlist", "0",
        "-an",
    ]


def _map_project(work, stage, aspect, profile):
    """Only settlement spans need a 640x360 world pass, including on cached runs."""
    if aspect!="landscape" or profile["render_mode"]!="pixel":
        return
    ranges=[]
    for q in stage["shots"]:
        if "settlement_start" not in q:
            continue
        a,b=q["start_frame"],q["end_frame"]
        if ranges and ranges[-1][1]==a:
            ranges[-1][1]=b
        else:
            ranges.append([a,b])
    if not ranges:
        return
    sub=work/"settlement_pass"
    sub.mkdir(exist_ok=True)
    high=resolve_render_profile("native_720p",aspect,{"integer_scale":True,"draw_scale":2})
    make_project_v2(sub,*high["viewport"],high)
    for name in ("runtime.txt","episode.zh.srt","isolated_held_log"):
        if (work/name).is_file():
            shutil.copyfile(work/name,sub/name)
    (sub/"ranges.json").write_text(json.dumps(ranges),encoding="utf8")


def _map_spans(start,count,ranges):
    end=start+count
    cuts=sorted({start,end}|{v for pair in ranges for v in pair if start<v<end})
    return [(a,b-a,any(x<=a<y for x,y in ranges)) for a,b in zip(cuts,cuts[1:])]


def _encode_span(stage_file, work, aspect, start, count, godot, ffmpeg, video_filter, burn_captions, output_mode, segment_name):
    sub=work/"settlement_pass"
    marker=sub/"ranges.json"
    ranges=json.loads(marker.read_text(encoding="utf8")) if marker.is_file() else []
    spans=_map_spans(start,count,ranges)
    parts=[]
    for i,(a,n,high) in enumerate(spans):
        folder=sub if high else work
        name=segment_name if len(spans)==1 else f"map-{i}-{segment_name}"
        _encode_project_span(stage_file,folder,aspect,a,n,godot,ffmpeg,video_filter,burn_captions,output_mode,name)
        if high:
            (folder/name).replace(work/name)
        parts.append(name)
    if len(parts)>1:
        _concat_segments(ffmpeg,work,parts,segment_name)
    return segment_name


def _encode_project_span(stage_file, work, aspect, start, count, godot, ffmpeg, video_filter, burn_captions, output_mode, segment_name):
    stage_arg = stage_file.resolve().as_posix()
    command = [godot, "--path", str(work), "--audio-driver", "Dummy", "--write-movie", str(work / "frame.png"),
               "--fixed-fps", str(FPS)]
    if os.name == "nt":
        command += ["--rendering-driver", "opengl3_angle"]
    for attempt in range(1, NOT_DRAWN_TRIES + 1):
        rendered = subprocess.run(
            [*command, "--quit-after", str(count), "--", aspect, stage_arg, str(start), output_mode],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace",
        )
        print(rendered.stdout, end="")
        if "SCRIPT ERROR" in rendered.stdout:
            raise RuntimeError(f"Godot reported a script error in frames {start}–{start + count - 1}")
        if NOT_DRAWN_MARK not in rendered.stdout:
            break
        # The window could not draw for some frames (it was minimised): the pictures saved for
        # them repeat an earlier one. Throw the span away and render it again.
        require(attempt < NOT_DRAWN_TRIES,
                f"Godot's window could not draw frames {start}–{start + count - 1} in {NOT_DRAWN_TRIES} tries; "
                "keep the render window open (not minimised) while a film renders")
        for path in work.glob("frame[0-9]*.png"):
            path.unlink()
        sleep(1.0)
    frames = sorted(work.glob("frame[0-9]*.png"))
    require(len(frames) == count, f"Expected {count} frames starting at {start}, got {len(frames)}")
    filters = _segment_video_filter(work, video_filter, start, burn_captions)
    encode_command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-framerate", str(FPS), "-start_number",
                      frames[0].stem[5:], "-i", str(work / "frame%08d.png")]
    if filters:
        encode_command += ["-vf", filters]
    encode_command += [*_cfr_video_args(count), segment_name]
    subprocess.run(encode_command, cwd=work, check=True)
    for path in frames:
        path.unlink()
    return segment_name


def _concat_segments(ffmpeg, work: Path, names: list[str], dest_name: str) -> None:
    listing = work / f"{dest_name}.txt"
    listing.write_text("".join(f"file {name}\n" for name in names), encoding="ascii")
    subprocess.run([
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-f", "concat", "-safe", "1", "-i", listing.name,
        "-c", "copy",
        "-movie_timescale", VIDEO_TIMESCALE,
        "-use_editlist", "0",
        dest_name,
    ], cwd=work, check=True)


def encode_v2_chunks(stage_file, work, aspect, total_frames, godot, ffmpeg, video_filter, burn_captions, output_mode="production"):
    chunks = []
    for start in range(0, total_frames, FPS * V2_CHUNK_SECONDS):
        count = min(FPS * V2_CHUNK_SECONDS, total_frames - start)
        name = f"segment-{len(chunks):04d}.mp4"
        _encode_span(stage_file, work, aspect, start, count, godot, ffmpeg, video_filter, burn_captions, output_mode, name)
        chunks.append(name)
    return chunks


def _canonical_json(data) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _safe_shot_token(shot_id) -> str:
    token = re.sub(r"[^A-Za-z0-9._-]+", "_", str(shot_id or "")).strip("._")
    return token or "shot"


def _atomic_copy(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    temporary = dest.with_name(dest.name + ".partial")
    shutil.copyfile(src, temporary)
    os.replace(temporary, dest)


def _load_shot_cache_index(cache_dir: Path) -> dict:
    path = cache_dir / SHOT_CACHE_INDEX
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_shot_cache_index(cache_dir: Path, index: dict) -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / SHOT_CACHE_INDEX
    temporary = path.with_name(path.name + ".partial")
    temporary.write_text(json.dumps(index, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _initial_world(stage: dict):
    from world_state import WorldState

    for key in ("world_state", "initial_world", "world"):
        raw = stage.get(key)
        if isinstance(raw, dict) and any(name in raw for name in ("actors", "vehicles", "props", "env", "frame")):
            return WorldState.from_dict(raw)
    return WorldState()


def _world_shot_spec(stage: dict, shot: dict) -> dict:
    spec = copy.deepcopy(shot)
    if not spec.get("location_id") and isinstance(spec.get("scene_id"), str):
        spec["location_id"] = spec["scene_id"]
    cast = stage.get("cast") if isinstance(stage.get("cast"), dict) else {}
    actors = []
    for actor in spec.get("actors") or []:
        if not isinstance(actor, dict):
            continue
        row = copy.deepcopy(actor)
        member = cast.get(row.get("id"))
        if isinstance(member, dict) and member.get("char_id") and not row.get("char_id"):
            row["char_id"] = member["char_id"]
        actors.append(row)
    spec["actors"] = actors
    stage_props = stage.get("props") if isinstance(stage.get("props"), dict) else {}
    props = []
    for item in spec.get("props") or []:
        if not isinstance(item, dict):
            continue
        row = copy.deepcopy(item)
        member = stage_props.get(row.get("id"))
        if isinstance(member, dict) and member.get("prop_id") and not row.get("prop_id"):
            row["prop_id"] = member["prop_id"]
        if row.get("holder") and not row.get("owner_actor"):
            row["owner_actor"] = row["holder"]
        props.append(row)
    spec["props"] = props
    return spec


def _local_shot_captions(stage: dict, shot: dict, output_mode: str) -> list:
    start, end = shot.get("start_frame"), shot.get("end_frame")
    if not isinstance(start, int) or not isinstance(end, int):
        return []
    rows = []
    for cue in filter_captions(stage.get("captions") or [], output_mode):
        if not isinstance(cue, dict):
            continue
        cue_start, cue_end = cue.get("start_frame"), cue.get("end_frame")
        if isinstance(cue_start, int) and isinstance(cue_end, int) and cue_start < end and cue_end > start:
            rows.append(cue)
    return rows


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _read_json_dict(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _queue_asset_folder(folders: list[Path], seen: set[str], folder: Path) -> None:
    key = folder.as_posix()
    if key in seen:
        return
    seen.add(key)
    folders.append(folder)


def _closeup_asset_id(shot: dict) -> str:
    plate = shot.get("closeup_plate")
    if isinstance(plate, str) and plate.strip():
        return plate.strip()
    if isinstance(plate, dict):
        for key in ("id", "closeup_id", "plate"):
            value = plate.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _asset_file_hashes(stage: dict, shot: dict, source_root: Path) -> list[dict]:
    """Hash every art file this shot actually draws.

    Character folders include sheet.png and variants/*.png. A drive shot also
    hashes that vehicle's cockpit, wheel, and hands sheets (including
    wheel_hands_rot_sheet.png when present) plus shared traffic sprites.
    """
    library_rel = stage.get("library") if isinstance(stage.get("library"), str) and stage.get("library") else "library"
    library = (source_root / library_rel).resolve()
    folders: list[Path] = []
    seen_folders: set[str] = set()
    scene_id = shot.get("scene_id")
    scene_meta: dict = {}
    if isinstance(scene_id, str) and scene_id:
        scene_dir = library / "scenes" / scene_id
        _queue_asset_folder(folders, seen_folders, scene_dir)
        scene_meta = _read_json_dict(scene_dir / "scene.json")
    if "settlement_start" in shot:
        _queue_asset_folder(folders, seen_folders, library / "vehicles" / "iso_units")
        _queue_asset_folder(folders, seen_folders, library / "characters" / "apoc_survivor_v3")
    cast = stage.get("cast") if isinstance(stage.get("cast"), dict) else {}
    stage_props = stage.get("props") if isinstance(stage.get("props"), dict) else {}
    seen_chars = set()
    for actor in shot.get("actors") or []:
        if not isinstance(actor, dict):
            continue
        member = cast.get(actor.get("id")) if isinstance(cast.get(actor.get("id")), dict) else {}
        char_id = actor.get("char_id") or member.get("char_id")
        if isinstance(char_id, str) and char_id and char_id not in seen_chars:
            seen_chars.add(char_id)
            _queue_asset_folder(folders, seen_folders, library / "characters" / char_id)
    prop_slots = set()
    for item in shot.get("props") or []:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            prop_slots.add(item["id"])
    for event in shot.get("events") or []:
        if not isinstance(event, dict):
            continue
        if isinstance(event.get("prop"), str):
            prop_slots.add(event["prop"])
        if event.get("kind") == "explosion" or event.get("op") == "explosion":
            _queue_asset_folder(folders, seen_folders, library / "props" / "explosion_pack")
    for slot in sorted(prop_slots):
        member = stage_props.get(slot)
        asset_id = member.get("prop_id") if isinstance(member, dict) else None
        if isinstance(asset_id, str) and asset_id:
            _queue_asset_folder(folders, seen_folders, library / "props" / asset_id)
    for item in scene_meta.get("ambient") or []:
        if isinstance(item, dict) and item.get("type") == "prop" and isinstance(item.get("prop_id"), str):
            _queue_asset_folder(folders, seen_folders, library / "props" / item["prop_id"])
    overlay = shot.get("fpv_overlay") or scene_meta.get("actor_fpv")
    if isinstance(overlay, str) and overlay.strip():
        _queue_asset_folder(folders, seen_folders, library / "props" / overlay.strip())
    closeup_id = _closeup_asset_id(shot)
    if closeup_id:
        _queue_asset_folder(folders, seen_folders, library / "closeups" / closeup_id)
    # The player loads a vehicle only when the scene itself is a drive plate.
    # A shot may override vehicle_id; hands art then belongs to that vehicle only.
    if isinstance(scene_meta.get("drive_fpv"), dict):
        fpv = dict(scene_meta["drive_fpv"])
        if isinstance(shot.get("drive_fpv"), dict):
            fpv.update(shot["drive_fpv"])
        vehicle_id = fpv.get("vehicle_id")
        if isinstance(vehicle_id, str) and vehicle_id.strip():
            _queue_asset_folder(folders, seen_folders, library / "vehicles" / vehicle_id.strip())
        _queue_asset_folder(folders, seen_folders, library / "vehicles" / "traffic")
        if isinstance(fpv.get("lead_car"), dict):
            _queue_asset_folder(folders, seen_folders, library / "vehicles" / "chase")
    if isinstance(scene_meta.get("iso_battlefield"), dict):
        _queue_asset_folder(folders, seen_folders, library / "vehicles" / "iso_units")
    files = []
    seen = set()
    for folder in folders:
        if not folder.is_dir():
            continue
        for path in sorted(item for item in folder.rglob("*") if item.is_file()):
            resolved = path.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            files.append(resolved)
    font = library / "fonts" / "default.ttf"
    if font.is_file():
        resolved = font.resolve()
        if resolved not in seen:
            files.append(resolved)
    hashes = []
    for path in files:
        try:
            relative = path.resolve().relative_to(library).as_posix()
        except ValueError:
            relative = path.name
        size = _png_size(path)
        hashes.append({
            "path": relative,
            "sha256": _hash_file(path),
            "width": size[0] if size else 0,
            "height": size[1] if size else 0,
        })
    hashes.sort(key=lambda item: item["path"])
    return hashes


def _texture_resolutions(asset_hashes: list) -> list[dict]:
    rows = []
    for item in asset_hashes:
        if not isinstance(item, dict):
            continue
        rows.append({
            "path": item.get("path"),
            "width": int(item.get("width") or 0),
            "height": int(item.get("height") or 0),
        })
    return rows


def shot_cache_digest(shot: dict, input_snapshot: dict, asset_hashes: list, aspect: str, output_mode: str, captions: list, render_profile: dict | None = None, stage: dict | None = None, source_root: Path | None = None) -> str:
    """Deterministic sha256 of everything that can change this shot's pixels."""
    profile = render_profile or resolve_render_profile("pixel", aspect)
    payload = {
        "normalized_shot_json": shot,
        "input_world_snapshot": input_snapshot,
        "asset_file_hashes": asset_hashes,
        "texture_resolutions": _texture_resolutions(asset_hashes),
        "render_profile": _profile_for_digest(profile),
        "renderer_version": RENDERER_VERSION,
        "player_code": player_code_digest(),
        "aspect": aspect,
        "output_mode": output_mode,
        "local_shot_captions": captions,
    }
    if profile.get("render_mode") == "realism" and stage is not None and source_root is not None:
        payload["hi_pipeline"] = hi_pipeline_manifest(stage, shot, Path(source_root), profile)
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def plan_shot_cache(stage: dict, source_root: Path, aspect: str, output_mode: str, render_profile: dict | None = None) -> list[dict]:
    """Hash each shot from its input world. A changed exit snapshot retargets every shot downstream."""
    source_root = Path(source_root)
    profile = render_profile or resolve_render_profile("pixel", aspect)
    state = _initial_world(stage)
    plans = []
    for shot in stage.get("shots") or []:
        if not isinstance(shot, dict):
            continue
        spec = _world_shot_spec(stage, shot)
        entering = state.to_dict()
        state = state.advance_shot(spec, list(spec.get("events") or []))
        exiting = state.to_dict()
        captions = _local_shot_captions(stage, shot, output_mode)
        assets = _asset_file_hashes(stage, shot, source_root)
        textures = _texture_resolutions(assets)
        digest = shot_cache_digest(
            shot, entering, assets, aspect, output_mode, captions, profile,
            stage=stage, source_root=source_root,
        )
        shot_id = str(shot.get("id") or "")
        start = int(shot.get("start_frame") or 0)
        end = int(shot.get("end_frame") or start)
        plans.append({
            "shot_id": shot_id,
            "hash": digest,
            "hash16": digest[:16],
            "file": f"{_safe_shot_token(shot_id)}_{digest[:16]}.mp4",
            "start_frame": start,
            "end_frame": end,
            "input_world_snapshot": entering,
            "exit_world_snapshot": exiting,
            "spans": shot_frame_spans(start, end),
            "render_profile": _profile_for_digest(profile),
            "texture_resolutions": textures,
        })
    return plans


def _encode_planned_shot(plan: dict, stage_file, work, aspect, godot, ffmpeg, video_filter, burn_captions, output_mode, segment_name: str) -> None:
    spans = list(plan.get("spans") or [])
    require(bool(spans), f"Shot {plan.get('shot_id')} has no frames")
    if len(spans) == 1:
        start, count = spans[0]
        _encode_span(stage_file, work, aspect, start, count, godot, ffmpeg, video_filter, burn_captions, output_mode, segment_name)
        return
    parts = []
    for part_index, (start, count) in enumerate(spans):
        name = f"part-{_safe_shot_token(plan.get('shot_id'))}-{part_index:02d}.mp4"
        _encode_span(stage_file, work, aspect, start, count, godot, ffmpeg, video_filter, burn_captions, output_mode, name)
        parts.append(name)
    _concat_segments(ffmpeg, work, parts, segment_name)


def _cached_shot_ready(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _invalidate_cached_shots(cache_dir: Path, shot_ids) -> None:
    cache_dir = Path(cache_dir)
    if not cache_dir.is_dir():
        return
    failed = {str(shot_id) for shot_id in shot_ids or [] if str(shot_id)}
    if not failed:
        return
    index = _load_shot_cache_index(cache_dir)
    for shot_id in failed:
        entry = index.pop(shot_id, None)
        if isinstance(entry, dict) and entry.get("file"):
            target = cache_dir / str(entry["file"])
            if target.is_file():
                target.unlink()
        for path in cache_dir.glob(f"{_safe_shot_token(shot_id)}_*.mp4"):
            if path.is_file():
                path.unlink()
    _write_shot_cache_index(cache_dir, index)


def _encode_with_shot_cache(stage, stage_file, source_root, work, aspect, godot, ffmpeg, video_filter, burn_captions, output_mode, shot_cache_dir: Path, render_profile: dict | None = None):
    shot_cache_dir = Path(shot_cache_dir)
    shot_cache_dir.mkdir(parents=True, exist_ok=True)
    plans = plan_shot_cache(stage, source_root, aspect, output_mode, render_profile)
    index = _load_shot_cache_index(shot_cache_dir)
    chunks = []
    reused = []
    rerendered = []
    for ordinal, plan in enumerate(plans):
        segment_name = f"segment-{ordinal:04d}.mp4"
        cached = shot_cache_dir / plan["file"]
        if _cached_shot_ready(cached):
            shutil.copyfile(cached, work / segment_name)
            reused.append(plan["shot_id"])
        else:
            _encode_planned_shot(
                plan, stage_file, work, aspect, godot, ffmpeg, video_filter, burn_captions, output_mode, segment_name,
            )
            _atomic_copy(work / segment_name, cached)
            rerendered.append(plan["shot_id"])
        index[plan["shot_id"]] = {
            "hash": plan["hash"],
            "start_frame": plan["start_frame"],
            "end_frame": plan["end_frame"],
            "exit_world_snapshot": plan["exit_world_snapshot"],
            "file": plan["file"],
            "render_mode": (plan.get("render_profile") or {}).get("render_mode", "pixel"),
            "render_profile": plan.get("render_profile") or {},
            "texture_resolutions": plan.get("texture_resolutions") or [],
        }
        _write_shot_cache_index(shot_cache_dir, index)
        chunks.append(segment_name)
    current = {plan["shot_id"] for plan in plans}
    for stale in [key for key in list(index) if key not in current]:
        index.pop(stale, None)
    _write_shot_cache_index(shot_cache_dir, index)
    return chunks, reused, rerendered


def _held_prop_log_paths(*folders: Path | None) -> list[Path]:
    """held_props.jsonl written beside the delivery file or in the Godot work folder."""
    found: list[Path] = []
    seen: set[str] = set()
    for folder in folders:
        if not folder:
            continue
        folder = Path(folder)
        if folder.suffix:
            folder = folder.parent
        path = folder / "held_props.jsonl"
        if not path.is_file():
            continue
        key = str(path.resolve())
        if key in seen:
            continue
        seen.add(key)
        found.append(path)
    return found


def _load_qc_held_props():
    """Import the held-prop checker. Missing module is optional; a present module must import."""
    import importlib
    here = Path(__file__).resolve().parent
    present = (here / "qc_held_props.py").is_file() or (here / "qc" / "qc_held_props.py").is_file()
    if not present:
        try:
            return importlib.import_module("qc_held_props")
        except ImportError:
            return None
    if (here / "qc_held_props.py").is_file():
        return importlib.import_module("qc_held_props")
    return importlib.import_module("qc.qc_held_props")


def _format_held_prop_qc_failure(path: Path, result: dict) -> str:
    lines = [f"held-prop QC failed ({path.name}): floating props block delivery"]
    errors = result.get("errors") or result.get("messages") or []
    if isinstance(errors, str):
        errors = [errors]
    for item in errors:
        lines.append(str(item))
    frames = result.get("frames") or result.get("floating") or result.get("floating_frames") or []
    if isinstance(frames, dict):
        frames = [frames]
    for item in frames:
        if isinstance(item, dict):
            frame = item.get("frame", item.get("frame_index", "?"))
            prop = item.get("prop") or item.get("prop_id") or item.get("id") or "prop"
            shot = item.get("shot") or item.get("shot_id") or ""
            where = f" in shot {shot}" if shot else ""
            lines.append(f"floating prop {prop} at frame {frame}{where}")
        else:
            lines.append(f"floating prop frame {item}")
    detail = result.get("detail") or result.get("message")
    if detail and str(detail) not in lines:
        lines.append(str(detail))
    return "\n".join(lines)


def _enforce_held_prop_qc(*folders: Path | None) -> None:
    """Fail the render when a held-prop log reports a prop floating off the hand.

    No log means there is nothing to gate. A missing qc_held_props.py is skipped. When that
    module is present, ok False blocks delivery.
    """
    logs = _held_prop_log_paths(*folders)
    if not logs:
        return
    module = _load_qc_held_props()
    if module is None:
        return
    checker = getattr(module, "check_held_props", None)
    if checker is None:
        raise RuntimeError("qc_held_props.py is present but check_held_props() is missing")
    for path in logs:
        result = checker(str(path))
        if isinstance(result, dict) and result.get("ok") is False:
            raise RuntimeError(_format_held_prop_qc_failure(path, result))


def _load_qc_staging_physics():
    """Import the wall/body clip checker. A missing module is optional; a present one must import."""
    import importlib
    here = Path(__file__).resolve().parent
    present = (here / "qc_staging_physics.py").is_file() or (here / "qc" / "qc_staging_physics.py").is_file()
    if not present:
        try:
            return importlib.import_module("qc_staging_physics")
        except ImportError:
            return None
    if (here / "qc_staging_physics.py").is_file():
        return importlib.import_module("qc_staging_physics")
    return importlib.import_module("qc.qc_staging_physics")


def _format_physics_qc_failure(result: dict) -> str:
    lines = ["staging physics QC failed: wall clipping or body clipping blocks delivery"]
    lines.append(
        f"wall_clip={result.get('wall_clip_count', 0)} body_clip={result.get('body_clip_count', 0)}"
    )
    errors = result.get("errors") or []
    if isinstance(errors, dict):
        errors = [errors]
    for item in errors[:12]:
        if not isinstance(item, dict):
            lines.append(str(item))
            continue
        kind = item.get("kind")
        shot = item.get("shot_id") or ""
        if kind == "wall_clip":
            lines.append(
                f"wall_clip {item.get('side')} shot {shot} actor {item.get('actor_id')} "
                f"x={item.get('x')} wall_x={item.get('wall_x')} action={item.get('action')}"
            )
        elif kind == "body_clip":
            actors = ",".join(str(name) for name in (item.get("actors") or []))
            lines.append(
                f"body_clip shot {shot} frame {item.get('frame')} actors {actors} "
                f"dist={item.get('dist_px')} min={item.get('min_px')} actions={item.get('actions')}"
            )
        else:
            lines.append(str(item))
    extra = len(errors) - 12
    if extra > 0:
        lines.append(f"... {extra} more")
    return "\n".join(lines)


def _audit_staging_physics(stage: dict, library_dir: Path) -> dict:
    """Run the physics gate. A missing checker is recorded as skipped and does not block."""
    module = _load_qc_staging_physics()
    if module is None:
        return {
            "ok": True,
            "skipped": True,
            "shots_checked": 0,
            "wall_clip_count": 0,
            "body_clip_count": 0,
            "errors": [],
        }
    auditor = getattr(module, "audit_stage_physics", None)
    if auditor is None:
        raise RuntimeError("qc_staging_physics.py is present but audit_stage_physics() is missing")
    result = auditor(stage, library_dir, strict=True)
    if not isinstance(result, dict):
        raise RuntimeError("audit_stage_physics() did not return a report")
    return result


def _reject_staging_physics(result: dict, qc: Path | None) -> None:
    """Stop before any frame is drawn when the stage clips a wall or a body."""
    if not isinstance(result, dict) or result.get("ok") is not False:
        return
    if qc:
        qc = Path(qc).resolve()
        qc.parent.mkdir(parents=True, exist_ok=True)
        payload = {"renderer": "godot_pixel", "ok": False, "decode_ok": False, "physics_qc": result}
        qc.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    raise RuntimeError(_format_physics_qc_failure(result))


def render_v2(stage: dict, stage_file: Path, source_root: Path, output: Path, aspect: str, godot: str, ffmpeg: str, qc: Path | None, output_mode: str | None = None, shot_cache_dir: Path | None = None, render_profile: dict | None = None):
    mode = output_mode or stage.get("output_mode") or "production"
    require(mode in OUTPUT_MODES, "output_mode must be production, demo, or debug")
    profile = render_profile or resolve_render_profile("pixel", aspect)
    width, height = profile["output"]
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    physics_qc = _audit_staging_physics(stage, _stage_library(stage, source_root))
    _reject_staging_physics(physics_qc, qc)
    started = perf_counter()
    with tempfile.TemporaryDirectory(prefix="pixel-story-v2-") as directory:
        work = Path(directory)
        view_w, view_h = profile["viewport"]
        make_project_v2(work, view_w, view_h, profile)
        (work / "isolated_held_log").touch()
        (work / "runtime.txt").write_text(stage_file.resolve().as_posix(), encoding="utf-8")
        frame_count = stage["total_frames"]
        subtitles = work / "episode.zh.srt"
        visible_captions = filter_captions(stage.get("captions", []), mode)
        make_subtitles(visible_captions, subtitles, mode)
        burn_captions = subtitles.stat().st_size > 0
        filters = _video_filters(
            profile,
            burn_captions,
            aspect,
            captions=visible_captions,
            language=str(stage.get("language") or ""),
        )
        _map_project(work, stage, aspect, profile)
        inputs, mix = audio_mix(stage, source_root, stream_delays=True)
        movie = work / "output.mp4"
        reused: list[str] = []
        rerendered: list[str] = []
        if shot_cache_dir is None:
            chunks = encode_v2_chunks(stage_file, work, aspect, frame_count, godot, ffmpeg, filters, burn_captions, mode)
        else:
            chunks, reused, rerendered = _encode_with_shot_cache(
                stage, stage_file, source_root, work, aspect, godot, ffmpeg, filters, burn_captions, mode, shot_cache_dir,
                render_profile=profile,
            )
        (work / "segments.txt").write_text("".join(f"file {name}\n" for name in chunks), encoding="ascii")
        (work / "mix.txt").write_text(mix, encoding="ascii")
        # Keep the audio edit list. use_editlist 0 stretches the first video frame by the
        # AAC priming delay (1024 samples at 48 kHz, about 21 ms) and the picture clock drifts.
        subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "1",
                        "-i", "segments.txt", *inputs, "-filter_complex_script", "mix.txt",
                        "-map", "0:v:0", "-map", "[mix]", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
                        "-movie_timescale", VIDEO_TIMESCALE,
                        "-muxdelay", "0", "-muxpreload", "0",
                        "-movflags", "+faststart", str(movie)], cwd=work, check=True)
        contacts = work / "keyframes.jpg"
        sampled_frames = inspect_video(ffmpeg, movie, stage, width, height, contacts)
        shutil.copyfile(movie, output)
        shutil.copyfile(subtitles, output.with_suffix(".zh.srt"))
        shutil.copyfile(contacts, output.with_suffix(".keyframes.jpg"))
        report = {"renderer": "godot_pixel", "schema_version": 2, "width": width, "height": height,
                  "fps": FPS, "frames": frame_count, "seconds": frame_count / FPS, "decode_ok": True,
                  "captions": len(visible_captions), "render_seconds": round(perf_counter() - started, 2),
                  "zoom_filter": "nearest" if profile["render_mode"] == "pixel" and profile["integer_scale"] else profile["sample_filter"],
                  "aspect": aspect, "scale": profile["ffmpeg_scale"], "contact_sheet_frames": sampled_frames,
                  "render_chunks": len(chunks), "output_mode": mode,
                  "render_mode": profile["render_mode"], "draw_scale": profile["draw_scale"],
                  "logical": profile["logical"], "viewport": profile["viewport"],
                  "integer_scale": profile["integer_scale"], "fixed_palette": profile["fixed_palette"],
                  "hard_outline": profile["hard_outline"], "black_stroke": profile["black_stroke"],
                  "sample_filter": profile["sample_filter"],
                  "cache_hits": len(reused), "cache_misses": len(rerendered),
                  "rerendered_shots": rerendered, "reused_shots": reused,
                  "ok": True, "physics_qc": physics_qc}
        _enforce_held_prop_qc(work,work/"settlement_pass")
        job_log = work / "held_props.jsonl"
        if job_log.is_file():
            shutil.copyfile(job_log, output.with_suffix(".held_props.jsonl"))
        if qc:
            qc = Path(qc).resolve()
            qc.parent.mkdir(parents=True, exist_ok=True)
            qc.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return report


def rerender_failed_shots(
    stage: dict,
    stage_file: Path,
    source_root: Path,
    output: Path,
    aspect: str,
    godot: str,
    ffmpeg: str,
    shot_cache_dir: Path,
    failed_shot_ids,
    qc: Path | None = None,
    output_mode: str | None = None,
) -> dict:
    """Drop cached MP4s for failed shots and render again.

    Shots whose hash is unchanged stay on disk and are reused with no Godot call.
    A failed shot that also changes the exit world snapshot changes the input
    snapshot of every downstream shot, so those shots hash-miss and re-render too.
    """
    _invalidate_cached_shots(Path(shot_cache_dir), failed_shot_ids)
    return render_v2(
        stage, stage_file, source_root, output, aspect, godot, ffmpeg, qc,
        output_mode=output_mode, shot_cache_dir=Path(shot_cache_dir),
    )


def render(stage_file: Path, output: Path, aspect: str, godot: str, ffmpeg: str, qc: Path | None, output_mode: str | None = None, shot_cache_dir: Path | None = None, render_mode: str = "pixel", style: dict | None = None):
    source_root = stage_file.resolve().parent
    stage = json.loads(stage_file.read_text(encoding="utf-8-sig"))
    if stage.get("schema_version") == 2:
        mode = output_mode or stage.get("output_mode") or "production"
        require(mode in OUTPUT_MODES, "output_mode must be production, demo, or debug")
        validate_stage_v2(stage, source_root, output_mode=mode)
        if stage.get("asset_profile") in {"wasteland_v7", "ming_adult_cast"}:
            apply_era_gate(stage, stage.get("theme_id") or "apocalypse", _stage_library(stage, source_root), mode)
        profile = resolve_render_profile(render_mode, aspect, merge_realism_style(stage, style, render_mode))
        gated = mode == "production" and aspect == "landscape" and render_mode == "pixel" and "performance_gate" in stage
        if gated and not stage["performance_gate"]["ok"]:
            raise RuntimeError(f"Unresolved framing issues: {stage['performance_gate']['blockers'][:4]}")
        render_v2(
            stage, stage_file, source_root, output, aspect, godot, ffmpeg, qc,
            output_mode=mode, shot_cache_dir=shot_cache_dir, render_profile=profile,
        )
        if gated:
            from performance_gate import audit_and_retry
            def retry(failed):
                if shot_cache_dir is not None:
                    _invalidate_cached_shots(Path(shot_cache_dir), failed)
                render_v2(stage, stage_file, source_root, output, aspect, godot, ffmpeg, qc,
                          output_mode=mode, shot_cache_dir=shot_cache_dir, render_profile=profile)
            audit_and_retry(stage, output, shot_cache_dir, retry)
        return
    validate_stage(stage, source_root)
    width, height = DIMENSIONS[aspect]
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    physics_qc = _audit_staging_physics(stage, _stage_library(stage, source_root))
    _reject_staging_physics(physics_qc, qc)
    started = perf_counter()
    with tempfile.TemporaryDirectory(prefix="pixel-story-") as directory:
        work = Path(directory)
        make_project(work, width, height)
        (work / "stage.json").write_text(json.dumps(stage, ensure_ascii=False), encoding="utf-8")
        command = [godot, "--path", str(work), "--audio-driver", "Dummy", "--write-movie", str(work / "frame.png"),
                   "--fixed-fps", str(FPS), "--quit-after", str(stage["total_frames"])]
        if os.name == "nt":
            command += ["--rendering-driver", "opengl3_angle"]
        command += ["--", aspect]
        rendered = subprocess.run(command, check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
        print(rendered.stdout, end="")
        if "SCRIPT ERROR" in rendered.stdout:
            raise RuntimeError("Godot reported a script error")
        frames = sorted(work.glob("frame[0-9]*.png"))
        require(len(frames) == stage["total_frames"], f"Expected {stage['total_frames']} frames, got {len(frames)}")
        subtitles = work / "episode.zh.srt"
        make_subtitles(stage.get("captions", []), subtitles)
        filters = f"scale={width * 4}:{height * 4}:flags=neighbor"
        if subtitles.stat().st_size:
            font = "Microsoft YaHei" if os.name == "nt" else "Noto Sans CJK SC"
            size = 17 if aspect == "landscape" else 11
            filters += f",subtitles=episode.zh.srt:force_style='FontName={font},FontSize={size},Outline=1.3,MarginV=15'"
        inputs, mix = audio_mix(stage, source_root)
        movie = work / "output.mp4"
        subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-framerate", str(FPS), "-start_number",
                        frames[0].stem[5:], "-i", str(work / "frame%08d.png"), *inputs, "-filter_complex", mix,
                        "-map", "0:v:0", "-map", "[mix]", "-vf", filters, "-frames:v", str(len(frames)),
                        "-c:v", "libx264", "-profile:v", "high", "-level", "4.1", "-crf", "17",
                        "-pix_fmt", "yuv420p",
                        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
                        "-x264-params", "colorprim=bt709:transfer=bt709:colormatrix=bt709:aq-mode=0:psy=0:no-deblock=1",
                        "-c:a", "aac", "-b:a", "128k",
                        "-movflags", "+faststart", str(movie)], cwd=work, check=True)
        contacts = work / "keyframes.jpg"
        sampled_frames = inspect_video(ffmpeg, movie, stage, width * 4, height * 4, contacts)
        shutil.copyfile(movie, output)
        shutil.copyfile(subtitles, output.with_suffix(".zh.srt"))
        shutil.copyfile(contacts, output.with_suffix(".keyframes.jpg"))
        _enforce_held_prop_qc(output, work, source_root)
        if qc:
            qc = qc.resolve()
            qc.parent.mkdir(parents=True, exist_ok=True)
            report = {"renderer": "godot_pixel", "width": width * 4, "height": height * 4, "fps": FPS,
                      "frames": len(frames), "seconds": len(frames) / FPS, "decode_ok": True,
                      "captions": len(stage.get("captions", [])), "render_seconds": round(perf_counter() - started, 2),
                      "zoom_filter": "nearest", "aspect": aspect, "contact_sheet_frames": sampled_frames,
                      "ok": True, "physics_qc": physics_qc}
            qc.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--aspect", required=True, choices=tuple(DIMENSIONS))
    parser.add_argument("--godot")
    parser.add_argument("--ffmpeg")
    parser.add_argument("--qc", type=Path)
    parser.add_argument("--mode", choices=tuple(sorted(OUTPUT_MODES)), default=None,
                        help="production, demo, or debug. Default: stage.json output_mode, else production.")
    parser.add_argument("--shot-cache", type=Path, default=None,
                        help="Directory of per-shot MP4s keyed by content hash. Unchanged shots are reused.")
    parser.add_argument("--shot-evidence", type=Path, default=None,
                        help="After a successful MP4, write per-shot JPEG frames and expectations.json here.")
    parser.add_argument("--render-mode", choices=tuple(sorted(RENDER_MODES)), default="pixel",
                        help="pixel keeps 320x180 plus nearest upscale. realism and native_720p composite at delivery size.")
    parser.add_argument("--draw-scale", type=int, default=None,
                        help="Realism only. Landscape default 4 (1280x720). Lower values are internal comparisons, not the pixel path.")
    parser.add_argument("--integer-scale", dest="integer_scale", action="store_true", default=None)
    parser.add_argument("--no-integer-scale", dest="integer_scale", action="store_false")
    parser.add_argument("--fixed-palette", dest="fixed_palette", action="store_true", default=None)
    parser.add_argument("--no-fixed-palette", dest="fixed_palette", action="store_false")
    parser.add_argument("--hard-outline", dest="hard_outline", action="store_true", default=None)
    parser.add_argument("--no-hard-outline", dest="hard_outline", action="store_false")
    parser.add_argument("--black-stroke", dest="black_stroke", action="store_true", default=None)
    parser.add_argument("--no-black-stroke", dest="black_stroke", action="store_false")
    parser.add_argument("--anchor-log", action="store_true", help="Print world-to-canvas anchors from the player.")
    parser.add_argument("--hi-bg", dest="hi_bg", default=None,
                        help="Realism native background PNG. Written into render_profile.json. A shot or stage hi_bg_path overrides it.")
    args = parser.parse_args()
    style = {}
    if args.draw_scale is not None:
        style["draw_scale"] = args.draw_scale
    for name in ("integer_scale", "fixed_palette", "hard_outline", "black_stroke"):
        value = getattr(args, name)
        if value is not None:
            style[name] = value
    if args.anchor_log:
        style["anchor_log"] = True
    if args.hi_bg:
        style["hi_bg_path"] = str(args.hi_bg)
    render(
        args.stage, args.output, args.aspect, args.godot or find_godot(), args.ffmpeg or find_ffmpeg(), args.qc,
        output_mode=args.mode, shot_cache_dir=args.shot_cache, render_mode=args.render_mode, style=style,
    )
    if args.shot_evidence is not None:
        stage_doc = json.loads(args.stage.read_text(encoding="utf-8-sig"))
        from qc.shot_evidence import export_shot_evidence
        export_shot_evidence(
            stage_doc,
            args.output,
            args.shot_evidence,
            ffmpeg=args.ffmpeg,
            job_id=os.environ.get("JOB_ID", "") or str(stage_doc.get("job_id") or ""),
        )


if __name__ == "__main__":
    main()
