"""Render a versioned Godot pixel story to MP4, SRT, and a QC report."""

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from time import perf_counter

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
V2_EFFECTS = {"snow", "rain", "petals", "steam", "flicker", "neon_blink", "window_glow"}
V2_CARDS = {"phone", "sms", "notice", "title"}
V2_OPTIONAL = {"talk", "phone", "drink", "wave", "sad", "run", "ride"}
V2_ACTIONS = {"idle", "walk", "reach", "use", "react", "sit"} | V2_OPTIONAL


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


def _check_stride(action: str, spec: dict, start: int, end: int, origin: list, dest: list) -> None:
    distance = math.hypot(dest[0] - origin[0], dest[1] - origin[1])
    if distance <= 2:
        return
    require(isinstance(spec, dict), f"{action} action is missing stride data")
    stride = spec.get("stride_px", 4)
    action_fps = spec.get("fps", 8)
    require(type(stride) in (int, float) and not isinstance(stride, bool) and stride > 0, "stride_px must be positive")
    require(type(action_fps) in (int, float) and not isinstance(action_fps, bool) and action_fps > 0, "action fps must be positive")
    expected = float(stride) * float(action_fps) * ((end - start) / FPS)
    require(
        expected > 0 and abs(distance - expected) <= expected * 0.25,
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
        if action in {"walk", "run", "ride"}:
            require(action in actions, f"missing {action} action")
            _check_stride(action, actions[action], start, end, origin, dest)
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
        if "prop_focus" in cam:
            require("follow" not in cam, "camera cannot follow an actor and a prop together")
            require(isinstance(cam["prop_focus"], str) and cam["prop_focus"] in prop_ids, "camera prop_focus must be a prop in the shot")
        if "focus_offset" in cam:
            require("prop_focus" in cam, "camera focus_offset needs a prop focus")
            _point(cam["focus_offset"], "camera focus_offset")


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
        elif op == "card":
            require(event.get("kind") in V2_CARDS, f"unknown card {event.get('kind')}")
            require(isinstance(event.get("title"), str) and isinstance(event.get("text"), str), "card needs title and text")
            require(_is_int(event.get("frames")) and event["frames"] > 0, "card frames must be positive")
        else:
            require(False, f"Unknown event {op}")


def validate_stage_v2(stage: dict, root: Path) -> None:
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
        if "vehicle_interior" in scene:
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
        _check_events(shot.get("events", []), start, end_frame, actor_ids, present, prop_states, scene, scene_dir)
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


def timestamp(frame):
    ms = round(frame * 1000 / FPS)
    return f"{ms // 3_600_000:02}:{ms // 60_000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def make_subtitles(captions, target):
    cues = [
        f"{i}\n{timestamp(cue['start_frame'])} --> {timestamp(cue['end_frame'])}\n{cue['text'].strip()}"
        for i, cue in enumerate(captions, 1)
    ]
    target.write_text("\n\n".join(cues) + ("\n" if cues else ""), encoding="utf-8")


def audio_mix(stage, source_root, *, stream_delays=False):
    duration = stage["total_frames"] / FPS
    inputs = ["-f", "lavfi", "-t", str(duration), "-i", "anullsrc=r=48000:cl=stereo"]
    filters = []
    labels = ["[1:a]"]
    for idx, track in enumerate(stage.get("audio_tracks", []), 2):
        if track.get("loop"):
            inputs += ["-stream_loop", "-1"]
        inputs += ["-i", str(asset_file(source_root, track["file"]))]
        length = duration - track["start_ms"] / 1000
        chain = f"[{idx}:a]aresample=48000,aformat=channel_layouts=stereo,atrim=duration={length:.6f},volume={track.get('volume', 1)}"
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


def make_project_v2(root: Path, width: int, height: int) -> None:
    v2 = ROOT / "v2"
    for filename in ("story_player_v2.gd", "story_player_v2.tscn", "road_art.gd"):
        shutil.copyfile(v2 / filename, root / filename)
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
textures/canvas_textures/default_texture_filter=0
2d/snap/snap_2d_transforms_to_pixel=true
2d/snap/snap_2d_vertices_to_pixel=true
[gui]
theme/default_font_antialiasing=0
theme/default_font_hinting=0
theme/default_font_subpixel_positioning=0
''', encoding="utf-8")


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


def encode_v2_chunks(stage_file, work, aspect, total_frames, godot, ffmpeg, video_filter, burn_captions):
    stage_arg = stage_file.resolve().as_posix()
    command = [godot, "--path", str(work), "--audio-driver", "Dummy", "--write-movie", str(work / "frame.png"),
               "--fixed-fps", str(FPS)]
    if os.name == "nt":
        command += ["--rendering-driver", "opengl3_angle"]
    chunks = []
    for start in range(0, total_frames, FPS * V2_CHUNK_SECONDS):
        count = min(FPS * V2_CHUNK_SECONDS, total_frames - start)
        rendered = subprocess.run(
            [*command, "--quit-after", str(count), "--", aspect, stage_arg, str(start)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace",
        )
        print(rendered.stdout, end="")
        if "SCRIPT ERROR" in rendered.stdout:
            raise RuntimeError(f"Godot reported a script error in frames {start}–{start + count - 1}")
        frames = sorted(work.glob("frame[0-9]*.png"))
        require(len(frames) == count, f"Expected {count} frames starting at {start}, got {len(frames)}")
        filters = video_filter
        if start and burn_captions:
            # Give the subtitle filter the original episode clock across each cut in the render batch.
            filters = f"setpts=PTS+{start}/({FPS}*TB),{filters},setpts=PTS-STARTPTS"
        name = f"segment-{len(chunks):04d}.mp4"
        subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-framerate", str(FPS), "-start_number",
                        frames[0].stem[5:], "-i", str(work / "frame%08d.png"), "-vf", filters,
                        "-frames:v", str(count), "-c:v", "libx264", "-crf", "0", "-pix_fmt", "yuv420p",
                        "-an", name], cwd=work, check=True)
        chunks.append(name)
        for path in frames:
            path.unlink()
    return chunks


def render_v2(stage: dict, stage_file: Path, source_root: Path, output: Path, aspect: str, godot: str, ffmpeg: str, qc: Path | None):
    width, height = DIMENSIONS[aspect]
    scale = V2_SCALE[aspect]
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    started = perf_counter()
    with tempfile.TemporaryDirectory(prefix="pixel-story-v2-") as directory:
        work = Path(directory)
        make_project_v2(work, width, height)
        (work / "runtime.txt").write_text(stage_file.resolve().as_posix(), encoding="utf-8")
        frame_count = stage["total_frames"]
        subtitles = work / "episode.zh.srt"
        make_subtitles(stage.get("captions", []), subtitles)
        filters = f"scale={width * scale}:{height * scale}:flags=neighbor"
        burn_captions = subtitles.stat().st_size > 0
        if burn_captions:
            font = "Microsoft YaHei" if os.name == "nt" else "Noto Sans CJK SC"
            size = 17 if aspect == "landscape" else 11
            filters += f",subtitles=episode.zh.srt:force_style='FontName={font},FontSize={size},Outline=1.3,MarginV=15'"
        inputs, mix = audio_mix(stage, source_root, stream_delays=True)
        movie = work / "output.mp4"
        chunks = encode_v2_chunks(stage_file, work, aspect, frame_count, godot, ffmpeg, filters, burn_captions)
        (work / "segments.txt").write_text("".join(f"file {name}\n" for name in chunks), encoding="ascii")
        (work / "mix.txt").write_text(mix, encoding="ascii")
        subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "1",
                        "-i", "segments.txt", *inputs, "-filter_complex_script", "mix.txt",
                        "-map", "0:v:0", "-map", "[mix]", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
                        "-movflags", "+faststart", str(movie)], cwd=work, check=True)
        contacts = work / "keyframes.jpg"
        sampled_frames = inspect_video(ffmpeg, movie, stage, width * scale, height * scale, contacts)
        shutil.copyfile(movie, output)
        shutil.copyfile(subtitles, output.with_suffix(".zh.srt"))
        shutil.copyfile(contacts, output.with_suffix(".keyframes.jpg"))
        if qc:
            qc = qc.resolve()
            qc.parent.mkdir(parents=True, exist_ok=True)
            report = {"renderer": "godot_pixel", "schema_version": 2, "width": width * scale, "height": height * scale,
                      "fps": FPS, "frames": frame_count, "seconds": frame_count / FPS, "decode_ok": True,
                      "captions": len(stage.get("captions", [])), "render_seconds": round(perf_counter() - started, 2),
                      "zoom_filter": "nearest", "aspect": aspect, "scale": scale, "contact_sheet_frames": sampled_frames,
                      "render_chunks": len(chunks)}
            qc.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def render(stage_file: Path, output: Path, aspect: str, godot: str, ffmpeg: str, qc: Path | None):
    source_root = stage_file.resolve().parent
    stage = json.loads(stage_file.read_text(encoding="utf-8-sig"))
    if stage.get("schema_version") == 2:
        validate_stage_v2(stage, source_root)
        render_v2(stage, stage_file, source_root, output, aspect, godot, ffmpeg, qc)
        return
    validate_stage(stage, source_root)
    width, height = DIMENSIONS[aspect]
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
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
                        "-c:v", "libx264", "-crf", "17", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
                        "-movflags", "+faststart", str(movie)], cwd=work, check=True)
        contacts = work / "keyframes.jpg"
        sampled_frames = inspect_video(ffmpeg, movie, stage, width * 4, height * 4, contacts)
        shutil.copyfile(movie, output)
        shutil.copyfile(subtitles, output.with_suffix(".zh.srt"))
        shutil.copyfile(contacts, output.with_suffix(".keyframes.jpg"))
        if qc:
            qc = qc.resolve()
            qc.parent.mkdir(parents=True, exist_ok=True)
            report = {"renderer": "godot_pixel", "width": width * 4, "height": height * 4, "fps": FPS,
                      "frames": len(frames), "seconds": len(frames) / FPS, "decode_ok": True,
                      "captions": len(stage.get("captions", [])), "render_seconds": round(perf_counter() - started, 2),
                      "zoom_filter": "nearest", "aspect": aspect, "contact_sheet_frames": sampled_frames}
            qc.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--aspect", required=True, choices=tuple(DIMENSIONS))
    parser.add_argument("--godot")
    parser.add_argument("--ffmpeg")
    parser.add_argument("--qc", type=Path)
    args = parser.parse_args()
    render(args.stage, args.output, args.aspect, args.godot or find_godot(), args.ffmpeg or find_ffmpeg(), args.qc)


if __name__ == "__main__":
    main()
