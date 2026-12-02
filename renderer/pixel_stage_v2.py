"""Compile a library-driven Godot Pixel v2 stage from a CF manifest."""

from __future__ import annotations

import json
import math
import os
import shutil
import sys
from pathlib import Path

try:
    from timeline_common import build_voice_locked_timeline, frame
except ModuleNotFoundError:
    from renderer.timeline_common import build_voice_locked_timeline, frame


FPS = 24
MASTER = 320
ASPECT_SIZES = {"landscape": (1280, 720), "portrait": (1080, 1920)}
REQUIRED_ACTIONS = ("idle", "walk", "reach", "use", "react", "sit")
OPTIONAL_ACTIONS = ("talk", "phone", "drink", "wave", "sad", "run")
LANE_DEFAULTS = {"far": 204, "mid": 222, "near": 240}
DEFAULT_WALK_X = [16, 304]
SPACING = 18
JUMP_PX = 24
MAX_SPEED = 1.20
TRUNCATE_SPEED = 1.15
STRIDE_TOLERANCE = 0.25

# Tests may assign callables here before compile_stage_v2 runs.
persona_char_id = None
build_character = None


def finite(value, field):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
        raise ValueError(f"{field} must be a finite number")
    return value


def local_file(value, root):
    path = Path(value)
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise ValueError(f"missing or out-of-workspace media: {path.name}")
    return str(resolved)


def caption_cues(captions, total_frames):
    end = 0
    normalized = []
    for cue in sorted(captions, key=lambda item: (item["from"], item["to"])):
        start = max(end, cue["from"])
        next_end = min(total_frames, cue["to"])
        if start < next_end and cue["text"].strip():
            normalized.append({"start_frame": start, "end_frame": next_end, "text": cue["text"]})
            end = next_end
    return normalized


def default_library_dir():
    env = os.environ.get("PIXEL_LIBRARY_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parent.parent / "godot_pixel" / "library"


def _warn(message, warnings):
    warnings.append(message)
    print(message, file=sys.stderr)


def _read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _copy_dir(src, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dest, dirs_exist_ok=True)


def _gen_character():
    pid = persona_char_id
    build = build_character
    if callable(pid) and callable(build):
        return pid, build
    pipeline = Path(__file__).resolve().parent.parent / "godot_pixel" / "asset_pipeline"
    if str(pipeline) not in sys.path:
        sys.path.insert(0, str(pipeline))
    from gen_character import persona_char_id as make_id, build_character as make_char
    return make_id, make_char


def _hypot(a, b):
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _lanes(scene):
    lanes = dict(LANE_DEFAULTS)
    lanes.update(scene.get("lanes") or {})
    return lanes


def _walk_x(scene):
    span = scene.get("walk_x") or list(DEFAULT_WALK_X)
    return int(span[0]), int(span[1])


def _clamp_int(value, lo, hi):
    return max(lo, min(hi, int(round(value))))


def resolve_pos(spec, scene, field):
    if spec is None:
        return None
    if not isinstance(spec, dict):
        raise ValueError(f"{field} must be an object")
    lo, hi = _walk_x(scene)
    lanes = _lanes(scene)
    if "anchor" in spec:
        name = spec["anchor"]
        anchors = scene.get("anchors") or {}
        if name not in anchors:
            raise ValueError(f"未知锚点 {name}")
        anchor = anchors[name]
        lane = anchor.get("lane", "mid")
        if lane not in lanes:
            raise ValueError(f"未知车道 {lane}")
        x = _clamp_int(finite(anchor.get("x"), f"{field}.x"), lo, hi)
        return [x, int(lanes[lane])]
    if "lane" not in spec or spec.get("x") is None:
        raise ValueError(f"{field} 需要 anchor 或 x+lane")
    lane = spec["lane"]
    if lane not in lanes:
        raise ValueError(f"未知车道 {lane}")
    x = _clamp_int(finite(spec.get("x"), f"{field}.x"), lo, hi)
    return [x, int(lanes[lane])]


def _nudge_group(points, walk_span):
    lo, hi = walk_span
    active = [p for p in points if p is not None]
    for _ in range(len(active) + 3):
        moved = False
        for i, point in enumerate(active):
            for other in active[:i]:
                if point[1] != other[1] or abs(point[0] - other[0]) >= SPACING:
                    continue
                if point[0] >= other[0]:
                    nxt = min(hi, other[0] + SPACING)
                    if abs(nxt - other[0]) < SPACING:
                        nxt = max(lo, other[0] - SPACING)
                else:
                    nxt = max(lo, other[0] - SPACING)
                    if abs(nxt - other[0]) < SPACING:
                        nxt = min(hi, other[0] + SPACING)
                if nxt != point[0]:
                    point[0] = nxt
                    moved = True
        if not moved:
            break


def _scale_to(origin, dest, max_dist):
    total = _hypot(origin, dest)
    if total <= max_dist or total == 0:
        return [int(dest[0]), int(dest[1])]
    t = max_dist / total
    return [
        int(round(origin[0] + (dest[0] - origin[0]) * t)),
        int(round(origin[1] + (dest[1] - origin[1]) * t)),
    ]


def _stride_error(distance, speed, frames):
    expected = speed * frames / FPS
    if expected <= 0:
        return float("inf")
    return abs(distance - expected) / expected


def _fit_walk_frames(distance, speed, hint, shot_frames):
    hint = min(max(int(hint), 1), shot_frames)
    ranked = []
    for frames in range(1, shot_frames + 1):
        err = _stride_error(distance, speed, frames)
        if err <= STRIDE_TOLERANCE:
            ranked.append((abs(frames - hint), frames))
    if ranked:
        ranked.sort()
        return ranked[0][1]
    return hint


def _character_actions(character):
    return character.get("actions") if isinstance(character.get("actions"), dict) else {}


def _resolve_action(action, character, shot_no, actor_id, warnings, *, locomote=False):
    actions = _character_actions(character)
    if action in actions:
        return action
    if locomote and action == "run" and "walk" in actions:
        _warn(f"镜头 {shot_no}：角色 {actor_id} 缺少可选动作 run，回退 walk", warnings)
        return "walk"
    if action in OPTIONAL_ACTIONS:
        if "idle" not in actions:
            raise ValueError(f"镜头 {shot_no}：角色 {actor_id} 缺少必备动作 idle")
        _warn(f"镜头 {shot_no}：角色 {actor_id} 缺少可选动作 {action}，回退 idle", warnings)
        return "idle"
    if action in REQUIRED_ACTIONS:
        raise ValueError(f"镜头 {shot_no}：角色 {actor_id} 缺少必备动作 {action}")
    if "idle" not in actions:
        raise ValueError(f"镜头 {shot_no}：角色 {actor_id} 缺少必备动作 idle")
    _warn(f"镜头 {shot_no}：角色 {actor_id} 缺少可选动作 {action}，回退 idle", warnings)
    return "idle"


def _action_speed(character, action):
    spec = _character_actions(character).get(action) or {}
    stride = spec.get("stride_px", 4)
    action_fps = spec.get("fps", 8)
    return float(stride) * float(action_fps), float(stride), float(action_fps)


def _locomotion(origin, dest, shot_frames, character, action, warnings, shot_no, actor_id):
    distance = _hypot(origin, dest)
    if distance < 0.5:
        return origin, list(origin), 0
    speed, stride_px, action_fps = _action_speed(character, action)
    if speed <= 0:
        speed = 32.0
    shot_sec = shot_frames / FPS
    max_at_cap = MAX_SPEED * speed * shot_sec
    dest = [int(dest[0]), int(dest[1])]
    if distance > max_at_cap:
        dest = _scale_to(origin, dest, TRUNCATE_SPEED * speed * shot_sec)
        distance = _hypot(origin, dest)
        _warn(f"镜头 {shot_no}：角色 {actor_id} 走不完全程，已截短终点", warnings)
        walk_frames = shot_frames
    elif distance > speed * shot_sec:
        walk_frames = shot_frames
    else:
        hint = max(1, round(distance / speed * FPS))
        walk_frames = _fit_walk_frames(distance, speed, hint, shot_frames)
    if walk_frames >= shot_frames:
        walk_frames = shot_frames
    err = _stride_error(distance, speed, walk_frames)
    if err > STRIDE_TOLERANCE:
        if distance <= 3:
            return origin, list(origin), 0
        dest = _scale_to(origin, dest, speed * walk_frames / FPS)
        distance = _hypot(origin, dest)
        err = _stride_error(distance, speed, walk_frames)
        if err > STRIDE_TOLERANCE:
            walk_frames = _fit_walk_frames(distance, speed, walk_frames, shot_frames)
            err = _stride_error(distance, speed, walk_frames)
        if err > STRIDE_TOLERANCE:
            raise ValueError(
                f"镜头 {shot_no}：角色 {actor_id} 行走距离与步幅误差超过 25%"
            )
    return origin, dest, walk_frames


def _facing(origin, dest, requested):
    if dest[0] > origin[0]:
        return 1
    if dest[0] < origin[0]:
        return -1
    if requested in (-1, 1):
        return requested
    return 1


def _track(start, end, action, facing, origin, dest):
    return {
        "start_frame": start, "end_frame": end, "action": action, "facing": facing,
        "from": [int(origin[0]), int(origin[1])], "to": [int(dest[0]), int(dest[1])],
    }


def _compile_tracks(actor, origin, dest, start, end, character, warnings, shot_no):
    actor_id = actor["id"]
    shot_frames = end - start
    then = actor.get("then") or "idle"
    requested = actor.get("action") or "idle"
    facing_in = actor.get("facing")
    distance = _hypot(origin, dest)
    if distance < 0.5:
        action = _resolve_action(requested, character, shot_no, actor_id, warnings)
        facing = facing_in if facing_in in (-1, 1) else 1
        return [_track(start, end, action, facing, origin, origin)], origin
    if requested not in ("walk", "run"):
        raise ValueError(f"镜头 {shot_no}：角色 {actor_id} 有终点的动作必须是 walk 或 run")
    action = _resolve_action(requested, character, shot_no, actor_id, warnings, locomote=True)
    origin, dest, walk_frames = _locomotion(
        origin, dest, shot_frames, character, action, warnings, shot_no, actor_id,
    )
    facing = _facing(origin, dest, facing_in)
    if walk_frames <= 0:
        action = _resolve_action(then, character, shot_no, actor_id, warnings)
        return [_track(start, end, action, facing, origin, origin)], origin
    if walk_frames >= shot_frames:
        return [_track(start, end, action, facing, origin, dest)], dest
    then_action = _resolve_action(then, character, shot_no, actor_id, warnings)
    mid = start + walk_frames
    return [
        _track(start, mid, action, facing, origin, dest),
        _track(mid, end, then_action, facing, dest, dest),
    ], dest


def _focus_point(focus, actors_start, actor_ends, props_at, scene):
    if not isinstance(focus, str) or not focus:
        raise ValueError("镜头缺少 focus")
    if focus.startswith("anchor:"):
        pos = resolve_pos({"anchor": focus.split(":", 1)[1]}, scene, "focus")
        return [pos[0], pos[1] - 20], None
    if focus.startswith("prop:"):
        prop_id = focus.split(":", 1)[1]
        pos = props_at.get(prop_id)
        if not pos:
            raise ValueError(f"焦点道具 {prop_id} 不在本镜")
        return [int(pos[0]), int(pos[1])], None
    if focus not in actors_start:
        raise ValueError(f"焦点角色 {focus} 不在本镜")
    foot = actors_start[focus]
    return [int(foot[0]), int(foot[1])], focus


def _camera_for_aspect(kind, aspect, focus_xy, focus_actor, actor_end, scene):
    cam_def = scene.get("camera_default") or {}
    fx, fy = focus_xy
    aim_y = fy - 30 if focus_actor else fy
    if kind == "wide":
        if aspect == "landscape":
            y = _clamp_int((cam_def.get("landscape") or {}).get("y", 80), 0, 140)
            cam = {"zoom": 1, "x": 0, "y": y}
        else:
            x = int((cam_def.get("portrait") or {}).get("x", 70))
            if not (x + 24 <= fx <= x + 156):
                x = _clamp_int(fx - 90, 0, 140)
            cam = {"zoom": 1, "x": x, "y": 0}
            if focus_actor and actor_end is not None:
                ex = actor_end[0]
                if not (x + 16 <= ex <= x + 164):
                    cam["follow"] = focus_actor
        return cam
    if kind != "close":
        raise ValueError(f"不支持的相机 {kind}")
    if aspect == "landscape":
        win_w, win_h = 160, 90
    else:
        win_w, win_h = 90, 160
    x = _clamp_int(fx - win_w / 2, 0, MASTER - win_w)
    y = _clamp_int(aim_y - win_h / 2, 0, MASTER - win_h)
    cam = {"zoom": 2, "x": x, "y": y}
    if focus_actor and actor_end is not None and _hypot(focus_xy, actor_end) > JUMP_PX:
        cam["follow"] = focus_actor
    return cam


def _compile_camera(intent, actors_start, actor_ends, props_at, scene):
    camera = intent.get("camera")
    if not isinstance(camera, dict) or any(camera.get(aspect) not in ("wide", "close") for aspect in ASPECT_SIZES):
        raise ValueError("镜头需要横竖两种 wide/close 相机")
    focus_xy, focus_actor = _focus_point(intent.get("focus"), actors_start, actor_ends, props_at, scene)
    actor_end = actor_ends.get(focus_actor) if focus_actor else None
    aim = [focus_xy[0], (actors_start[focus_actor][1] if focus_actor else focus_xy[1])]
    return {
        aspect: _camera_for_aspect(camera[aspect], aspect, aim, focus_actor, actor_end, scene)
        for aspect in ASPECT_SIZES
    }


def _default_scene_state(scene):
    state = {}
    for key, spec in (scene.get("states") or {}).items():
        if isinstance(spec, dict) and "default" in spec:
            state[key] = spec["default"]
    return state


def _visible_props(world, scene_id, present):
    visible = []
    for prop_id, item in world.items():
        entry = {"id": prop_id, "state": item.get("state") or "default"}
        holder = item.get("holder")
        if holder and holder in present:
            entry["holder"] = holder
            visible.append(entry)
        elif holder is None and item.get("scene_id") == scene_id and item.get("at"):
            entry["at"] = [int(item["at"][0]), int(item["at"][1])]
            visible.append(entry)
    return visible


def _prop_ground_pos(world, prop_id, scene_id):
    item = world.get(prop_id) or {}
    if item.get("holder") is None and item.get("scene_id") == scene_id and item.get("at"):
        return item["at"]
    return None


def _event_frame(at, start, end, previous):
    at = finite(at, "event.at")
    if not 0 <= at < 1:
        raise ValueError("event.at must be in [0, 1)")
    shot_frames = end - start
    value = min(end - 1, max(start, start + int(at * shot_frames)))
    if previous is not None:
        value = max(value, previous)
    return value


def _effect_rect(event, scene):
    if event.get("rect"):
        return [int(n) for n in event["rect"]]
    if event.get("anchor"):
        pos = resolve_pos({"anchor": event["anchor"]}, scene, "effect")
        return [pos[0] - 16, pos[1] - 48, 32, 48]
    return None


def _compile_events(raw_events, start, end, scene, scene_id, present, world, scene_states, shot_no, prop_defs):
    compiled = []
    previous = None
    states = scene.get("states") or {}
    for event in raw_events or []:
        if not isinstance(event, dict):
            raise ValueError(f"镜头 {shot_no}：无效事件")
        op = event.get("op")
        stamp = _event_frame(event.get("at"), start, end, previous)
        previous = stamp
        if op == "prop_give":
            prop = event.get("prop")
            dest = event.get("to")
            item = world.get(prop)
            holder = item.get("holder") if item else None
            if not item or holder is None or holder not in present or dest not in present:
                raise ValueError(f"镜头 {shot_no}：道具 {prop} 给出者未持有或接收者不在本镜")
            if event.get("from") and event["from"] != holder:
                raise ValueError(f"镜头 {shot_no}：道具 {prop} 给出者未持有或接收者不在本镜")
            item["holder"] = dest
            item["at"] = None
            item["scene_id"] = None
            compiled.append({"frame": stamp, "op": op, "prop": prop, "to": dest})
        elif op == "prop_take":
            prop = event.get("prop")
            actor = event.get("actor")
            item = world.get(prop)
            if not item or actor not in present or _prop_ground_pos(world, prop, scene_id) is None:
                raise ValueError(f"镜头 {shot_no}：道具 {prop} 不在本场景地面或拾取者不在本镜")
            item["holder"] = actor
            item["at"] = None
            item["scene_id"] = None
            compiled.append({"frame": stamp, "op": op, "prop": prop, "actor": actor})
        elif op == "prop_place":
            prop = event.get("prop")
            item = world.get(prop)
            holder = item.get("holder") if item else None
            if not item or holder is None or holder not in present:
                raise ValueError(f"镜头 {shot_no}：放置者未持有道具 {prop}")
            pos = resolve_pos(event.get("pos"), scene, "prop_place")
            if pos is None:
                raise ValueError(f"镜头 {shot_no}：prop_place 缺少 pos")
            item["holder"] = None
            item["at"] = pos
            item["scene_id"] = scene_id
            compiled.append({"frame": stamp, "op": op, "prop": prop, "at": pos})
        elif op == "prop_state":
            prop = event.get("prop")
            state = event.get("state")
            item = world.get(prop)
            if not item:
                raise ValueError(f"镜头 {shot_no}：未知道具 {prop}")
            allowed = (prop_defs.get(prop) or {}).get("states")
            if allowed is not None and state not in allowed:
                raise ValueError(f"镜头 {shot_no}：道具 {prop} 没有状态 {state}")
            item["state"] = state
            compiled.append({"frame": stamp, "op": op, "prop": prop, "state": state})
        elif op == "scene_state":
            target = event.get("target")
            state = event.get("state")
            spec = states.get(target)
            if not isinstance(spec, dict):
                raise ValueError(f"镜头 {shot_no}：场景没有状态 {target}")
            values = spec.get("values") or {}
            if state != spec.get("default") and state not in values:
                raise ValueError(f"镜头 {shot_no}：场景状态 {target} 没有取值 {state}")
            scene_states[scene_id][target] = state
            compiled.append({"frame": stamp, "op": op, "target": target, "state": state})
        elif op == "card":
            seconds = finite(event.get("seconds", 3), "card.seconds")
            compiled.append({
                "frame": stamp, "op": op, "kind": event.get("kind"),
                "title": event.get("title", ""), "text": event.get("text", ""),
                "frames": max(1, round(seconds * FPS)),
            })
        elif op == "effect":
            seconds = finite(event.get("seconds", 2), "effect.seconds")
            payload = {
                "frame": stamp, "op": op, "kind": event.get("kind"),
                "frames": max(1, round(seconds * FPS)),
            }
            rect = _effect_rect(event, scene)
            if rect:
                payload["rect"] = rect
            compiled.append(payload)
        else:
            raise ValueError(f"镜头 {shot_no}：未知事件 {op}")
    return compiled


def _load_scene(library, scene_id, cache):
    if scene_id in cache:
        return cache[scene_id]
    path = Path(library) / "scenes" / scene_id / "scene.json"
    if not path.is_file():
        raise ValueError(f"缺少场景包 {scene_id}")
    scene = _read_json(path)
    cache[scene_id] = scene
    return scene


def _load_character(path):
    data = _read_json(path)
    if not isinstance(data.get("actions"), dict):
        data["actions"] = {}
    return data


def _prop_states(library, prop_id):
    path = Path(library) / "props" / prop_id / "prop.json"
    if not path.is_file():
        return None
    data = _read_json(path)
    states = data.get("states")
    if isinstance(states, dict):
        return set(states)
    return None


def _assemble_cast(doc, library, dest, warnings):
    cast_out = {}
    characters = {}
    generated = {}
    used_char_dirs = {}
    for member in doc.get("pixel_cast") or []:
        if not isinstance(member, dict) or not member.get("id"):
            raise ValueError("pixel_cast 项缺少 id")
        actor_id = member["id"]
        if member.get("persona") is not None:
            make_id, make_char = _gen_character()
            char_id = make_id(member["persona"])
            out_dir = (dest / "characters" / char_id) if dest else (Path(library) / "characters" / char_id)
            if char_id not in generated:
                if dest is not None:
                    out_dir.mkdir(parents=True, exist_ok=True)
                    data = make_char(member["persona"], out_dir, name=str(member.get("name") or ""))
                elif (out_dir / "character.json").is_file():
                    data = _load_character(out_dir / "character.json")
                else:
                    data = make_char(member["persona"], out_dir, name=str(member.get("name") or ""))
                generated[char_id] = data if isinstance(data, dict) else _load_character(out_dir / "character.json")
            if (out_dir / "character.json").is_file():
                characters[actor_id] = _load_character(out_dir / "character.json")
            else:
                characters[actor_id] = generated[char_id]
            used_char_dirs[char_id] = out_dir
        elif member.get("char_id"):
            char_id = member["char_id"]
            src = Path(library) / "characters" / char_id
            if not (src / "character.json").is_file():
                raise ValueError(f"缺少角色包 {char_id}")
            if dest is not None:
                _copy_dir(src, dest / "characters" / char_id)
                characters[actor_id] = _load_character(dest / "characters" / char_id / "character.json")
            else:
                characters[actor_id] = _load_character(src / "character.json")
            used_char_dirs[char_id] = src
        else:
            raise ValueError(f"角色 {actor_id} 需要 char_id 或 persona")
        cast_out[actor_id] = {"char_id": char_id}
    return cast_out, characters


def _init_props(doc, library, dest, scenes):
    props_out = {}
    world = {}
    prop_defs = {}
    for item in doc.get("pixel_props") or []:
        if not isinstance(item, dict) or not item.get("id") or not item.get("prop_id"):
            raise ValueError("pixel_props 项缺少 id 或 prop_id")
        slot_id = item["id"]
        prop_id = item["prop_id"]
        src = Path(library) / "props" / prop_id
        if not src.is_dir():
            raise ValueError(f"缺少道具包 {prop_id}")
        if dest is not None:
            _copy_dir(src, dest / "props" / prop_id)
        props_out[slot_id] = {"prop_id": prop_id}
        states = _prop_states(library, prop_id)
        prop_defs[slot_id] = {"states": states, "prop_id": prop_id}
        entry = {
            "holder": item.get("holder"),
            "state": item.get("state") or "default",
            "at": None,
            "scene_id": item.get("scene_id"),
        }
        if entry["holder"]:
            entry["scene_id"] = None
        elif item.get("pos") is not None:
            scene_id = item.get("scene_id")
            if not scene_id:
                raise ValueError(f"道具 {slot_id} 地面位置需要 scene_id")
            entry["at"] = resolve_pos(item["pos"], scenes[scene_id], f"prop.{slot_id}")
            entry["scene_id"] = scene_id
            entry["holder"] = None
        world[slot_id] = entry
    return props_out, world, prop_defs


def _used_scene_ids(shots):
    ids = []
    for shot in shots:
        intent = shot.get("pixel") if isinstance(shot.get("pixel"), dict) else {}
        scene_id = intent.get("scene_id")
        if scene_id and scene_id not in ids:
            ids.append(scene_id)
    return ids


def _timeline(doc, media_root, shots):
    tracks = []
    for item in doc.get("audio_tracks", []):
        if not item.get("file"):
            raise ValueError("Godot Pixel audio is missing after download/synthesis")
        tracks.append({**item, "file": local_file(item["file"], media_root)})
    subtitle = doc.get("subtitle")
    if subtitle:
        subtitle = {"file": local_file(subtitle["file"], media_root)}
    _, captions = build_voice_locked_timeline(
        {**doc, "subtitle": subtitle, "skip_intro": True}, shots, tracks, FPS,
        hold_authored_span=True, advance_silent_scenes=True,
    )
    end = 0
    clock = 0.0
    spans = []
    for shot in shots:
        duration = finite(shot.get("duration"), "shot.duration")
        if not 0 < duration <= 300:
            raise ValueError("pixel shot duration must be positive and at most 300 seconds")
        clock += duration
        start, end = end, max(end + 1, frame(clock, FPS))
        spans.append((start, end))
    if end > 60 * 60 * FPS:
        raise ValueError("Godot Pixel episode exceeds the one-hour stage limit")
    for track in tracks:
        track["file"] = Path(track["file"]).relative_to(media_root).as_posix()
        track.setdefault("start_ms", 0)
        for key in ("fade_in", "fade_out"):
            if key in track:
                track[key] = min(end / FPS, track[key])
    audio = [
        {key: track[key] for key in ("file", "start_ms", "volume", "loop", "fade_in", "fade_out") if key in track}
        for track in tracks
    ]
    return spans, end, audio, caption_cues(captions, end)


def compile_stage_v2(doc, media_root, library_dir=None, stage_path=None):
    if doc.get("renderer") != "godot_pixel":
        raise ValueError("only Godot Pixel manifests are supported")
    aspect = doc.get("orientation")
    if aspect not in ASPECT_SIZES or (doc.get("width"), doc.get("height")) != ASPECT_SIZES[aspect] or doc.get("fps") != FPS:
        raise ValueError("invalid Godot Pixel orientation, size, or frame rate")
    shots = doc.get("shots")
    if not isinstance(shots, list) or not 1 <= len(shots) <= 300:
        raise ValueError("expected 1 to 300 Godot Pixel shots")

    library = Path(library_dir) if library_dir is not None else default_library_dir()
    dest = Path(stage_path).parent / "pixel_library" if stage_path is not None else None
    warnings = []
    scene_cache = {}
    used_scenes = _used_scene_ids(shots)
    for scene_id in used_scenes:
        scene_cache[scene_id] = _load_scene(library, scene_id, scene_cache)
        if dest is not None:
            src = library / "scenes" / scene_id
            _copy_dir(src, dest / "scenes" / scene_id)

    cast_out, characters = _assemble_cast(doc, library, dest, warnings)
    if dest is not None:
        fonts = library / "fonts"
        if fonts.is_dir():
            _copy_dir(fonts, dest / "fonts")

    # Ground props may name scenes that also appear only in pixel_props.
    for item in doc.get("pixel_props") or []:
        scene_id = item.get("scene_id") if isinstance(item, dict) else None
        if scene_id:
            _load_scene(library, scene_id, scene_cache)

    props_out, world, prop_defs = _init_props(doc, library, dest, scene_cache)
    spans, total_frames, audio, captions = _timeline(doc, Path(media_root), shots)

    last_scene = None
    last_pos = {}
    scene_states = {scene_id: _default_scene_state(scene) for scene_id, scene in scene_cache.items()}
    compiled_shots = []

    for index, shot in enumerate(shots):
        shot_no = index + 1
        intent = shot.get("pixel")
        if not isinstance(intent, dict) or not intent:
            raise ValueError(f"shot {shot_no} is missing pixel direction")
        scene_id = intent.get("scene_id")
        scene = scene_cache.get(scene_id) or _load_scene(library, scene_id, scene_cache)
        start, end = spans[index]
        raw_actors = intent.get("actors") or []
        if not isinstance(raw_actors, list) or not raw_actors:
            raise ValueError(f"镜头 {shot_no} 需要角色")
        ids = [actor.get("id") for actor in raw_actors]
        if len(set(ids)) != len(ids):
            raise ValueError(f"镜头 {shot_no} 角色重复")
        origins = []
        dests = []
        for actor in raw_actors:
            actor_id = actor.get("id")
            if actor_id not in characters:
                raise ValueError(f"镜头 {shot_no}：未知角色 {actor_id}")
            origin = resolve_pos(actor.get("from"), scene, "from") if actor.get("from") else None
            if origin is None:
                if last_scene == scene_id and actor_id in last_pos:
                    origin = list(last_pos[actor_id])
                else:
                    raise ValueError(f"镜头 {shot_no}：角色 {actor_id} 缺少起始位置")
            elif last_scene == scene_id and actor_id in last_pos and _hypot(last_pos[actor_id], origin) > JUMP_PX:
                _warn(f"镜头 {shot_no}：角色 {actor_id} 位置跳变超过 24 像素", warnings)
            dest = resolve_pos(actor.get("to"), scene, "to") if actor.get("to") else list(origin)
            origins.append(origin)
            dests.append(dest)
        _nudge_group(origins, _walk_x(scene))
        _nudge_group(dests, _walk_x(scene))

        actor_starts = {}
        actor_ends = {}
        compiled_actors = []
        for actor, origin, dest in zip(raw_actors, origins, dests):
            tracks, final = _compile_tracks(
                actor, origin, dest, start, end, characters[actor["id"]], warnings, shot_no,
            )
            compiled_actors.append({"id": actor["id"], "tracks": tracks})
            actor_starts[actor["id"]] = list(origin)
            actor_ends[actor["id"]] = list(final)
            last_pos[actor["id"]] = list(final)

        present = {actor["id"] for actor in raw_actors}
        shot_props = _visible_props(world, scene_id, present)
        props_at = {}
        for item in shot_props:
            if "at" in item:
                props_at[item["id"]] = item["at"]
            elif item.get("holder") in actor_starts:
                props_at[item["id"]] = actor_starts[item["holder"]]
        camera = _compile_camera(intent, actor_starts, actor_ends, props_at, scene)
        start_state = dict(scene_states.setdefault(scene_id, _default_scene_state(scene)))
        events = _compile_events(
            intent.get("events"), start, end, scene, scene_id, present, world,
            scene_states, shot_no, prop_defs,
        )
        compiled_shots.append({
            "id": f"S{shot_no:03}", "start_frame": start, "end_frame": end,
            "scene_id": scene_id, "scene_state": start_state, "camera": camera,
            "actors": compiled_actors, "props": shot_props, "events": events,
        })
        last_scene = scene_id

    stage = {
        "renderer": "godot_pixel", "schema_version": 2, "fps": FPS,
        "total_frames": total_frames,
        "library": "pixel_library",
        "cast": cast_out, "props": props_out,
        "shots": compiled_shots,
        "audio_tracks": audio,
        "captions": captions,
        "warnings": warnings,
    }
    return stage
