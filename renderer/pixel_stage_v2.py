"""Compile a library-driven Godot Pixel v2 stage from a CF manifest."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import sys
from pathlib import Path

try:
    from pixel_foley import compile_foley
    from timeline_common import build_voice_locked_timeline, frame
except ModuleNotFoundError:
    from renderer.pixel_foley import compile_foley
    from renderer.timeline_common import build_voice_locked_timeline, frame


FPS = 24
MASTER = 320
VIEW = {"landscape": (320, 180), "portrait": (180, 320)}
ASPECT_SIZES = {"landscape": (1280, 720), "portrait": (1080, 1920)}
REQUIRED_ACTIONS = ("idle", "walk", "reach", "use", "react", "sit")
OPTIONAL_ACTIONS = (
    "talk", "phone", "drink", "wave", "sad", "run", "ride",
    "aim", "aim_rifle", "shoot", "shoot_rifle", "slash", "hit", "die",
)
ENGINE_LOOPS = {
    "jdm_coupe": "jdm_turbo_loop.wav",
    "offroad_suv": "suv_v8_loop.wav",
    "sport_moto": "moto_sport_loop.wav",
    "cruiser_moto": "moto_cruiser_loop.wav",
}
LOCOMOTION_ACTIONS = ("walk", "run", "ride")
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
            entry = {"start_frame": start, "end_frame": next_end, "text": cue["text"]}
            kind = cue.get("kind") or cue.get("caption_kind")
            if kind:
                entry["kind"] = kind
            normalized.append(entry)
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


_VEHICLE_ID_RE = re.compile(r"(scooter|sedan|car|vehicle|bike|bicycle|motor|moped|truck|van|bus|taxi|train)", re.IGNORECASE)
_VEHICLE_TEXT_RE = re.compile(r"(电驴|电动车|摩托车|自行车|单车|轿车|汽车|卡车|货车|公交|巴士|出租车|载具|车辆)")


def _shot_tag(shot_no: int) -> str:
    return f"镜头 {shot_no} (S{shot_no:02d})"


def _infer_prop_kind(prop_id: str, item: dict | None = None, shots: list | None = None, slot_id: str = "") -> str:
    row = item if isinstance(item, dict) else {}
    if row.get("kind") == "vehicle" or row.get("type") == "vehicle":
        return "vehicle"
    if _VEHICLE_ID_RE.search(str(prop_id or "")) or _VEHICLE_ID_RE.search(str(slot_id or "")):
        return "vehicle"
    blob = " ".join(str(row.get(k) or "") for k in ("name", "title", "description", "kind", "type"))
    if _VEHICLE_TEXT_RE.search(blob):
        return "vehicle"
    for shot in shots or []:
        intent = shot.get("pixel") if isinstance(shot, dict) and isinstance(shot.get("pixel"), dict) else {}
        for ev in intent.get("events") or []:
            if isinstance(ev, dict) and ev.get("op") in ("vehicle_mount", "vehicle_dismount"):
                if ev.get("prop") in {slot_id, prop_id} - {""}:
                    return "vehicle"
    return "prop"


def _first_shot_for_actor(shots: list | None, actor_id: str) -> int:
    for idx, shot in enumerate(shots or [], 1):
        intent = shot.get("pixel") if isinstance(shot, dict) and isinstance(shot.get("pixel"), dict) else {}
        if intent.get("focus") == actor_id:
            return idx
        for actor in intent.get("actors") or []:
            if isinstance(actor, dict) and actor.get("id") == actor_id:
                return idx
        for ev in intent.get("events") or []:
            if isinstance(ev, dict) and (ev.get("actor") == actor_id or ev.get("to") == actor_id or ev.get("from") == actor_id):
                return idx
    return 1


def _first_shot_for_prop(shots: list | None, slot_id: str, prop_id: str, holder: str | None = None, scene_id: str | None = None) -> int:
    targets = {x for x in (slot_id, prop_id) if x}
    for idx, shot in enumerate(shots or [], 1):
        intent = shot.get("pixel") if isinstance(shot, dict) and isinstance(shot.get("pixel"), dict) else {}
        focus = str(intent.get("focus") or "")
        if focus.startswith("prop:") and focus.split(":", 1)[1] in targets:
            return idx
        for ev in intent.get("events") or []:
            if isinstance(ev, dict) and ev.get("prop") in targets:
                return idx
    for idx, shot in enumerate(shots or [], 1):
        intent = shot.get("pixel") if isinstance(shot, dict) and isinstance(shot.get("pixel"), dict) else {}
        if scene_id and intent.get("scene_id") == scene_id:
            return idx
        if holder:
            for actor in intent.get("actors") or []:
                if isinstance(actor, dict) and actor.get("id") == holder:
                    return idx
    return 1


def _resolve_action(action, character, shot_no, actor_id, warnings, *, locomote=False):
    actions = _character_actions(character)
    char_id = character.get("char_id") or actor_id
    if action in actions:
        return action
    if locomote and action == "run" and "walk" in actions:
        _warn(f"镜头 {shot_no}：角色 {actor_id} 缺少可选动作 run，回退 walk", warnings)
        return "walk"
    if locomote and action == "ride":
        raise ValueError(f"{_shot_tag(shot_no)}：角色 {actor_id} (character:{char_id}) 缺少骑乘动作 action=ride")
    if action in OPTIONAL_ACTIONS:
        if "idle" not in actions:
            raise ValueError(f"{_shot_tag(shot_no)}：角色 {actor_id} (character:{char_id}) 缺少必备动作 idle")
        _warn(f"镜头 {shot_no}：角色 {actor_id} 缺少可选动作 {action}，回退 idle", warnings)
        return "idle"
    if action in REQUIRED_ACTIONS:
        raise ValueError(f"{_shot_tag(shot_no)}：角色 {actor_id} (character:{char_id}) 缺少必备动作 {action}")
    raise ValueError(f"{_shot_tag(shot_no)}：角色 {actor_id} (character:{char_id}) 请求了未知动作 action={action!r}")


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


def _direction(origin, dest, requested, action):
    """Side when the step is mostly horizontal, front toward the camera, back when leaving."""
    if requested in ("front", "side", "back"):
        return requested
    dx = dest[0] - origin[0]
    dy = dest[1] - origin[1]
    if abs(dx) <= 1 and abs(dy) <= 1:
        return "side" if action == "ride" else "front"
    if abs(dx) >= abs(dy):
        return "side"
    return "front" if dy > 0 else "back"


def _actor_scale(actor, shot_no):
    if "scale" not in actor or actor.get("scale") is None:
        return 1
    scale = actor.get("scale")
    if isinstance(scale, bool) or not isinstance(scale, int) or scale not in (1, 2):
        raise ValueError(f"镜头 {shot_no}：角色 {actor.get('id')} 的 scale 只能是 1 或 2")
    return scale


def _track(start, end, action, facing, origin, dest, view, scale):
    return {
        "start_frame": start, "end_frame": end, "action": action, "facing": facing,
        "dir": view, "scale": scale,
        "from": [int(origin[0]), int(origin[1])], "to": [int(dest[0]), int(dest[1])],
    }


def _compile_beats(actor, origin, start, end, character, shot_no, scale, scene):
    label = f"shot {shot_no}: actor {actor['id']}"
    beats = actor["beats"]
    if not isinstance(beats, list) or not beats:
        raise ValueError(f"{label} beats must be a non-empty list")
    if actor.get("to") is not None or actor.get("then") is not None:
        raise ValueError(f"{label} must put movement inside beats, not in actor to/then")
    actions = _character_actions(character)
    keys = []
    previous_at = -1
    for index, beat in enumerate(beats, 1):
        cue = f"{label} beat {index}"
        if not isinstance(beat, dict):
            raise ValueError(f"{cue} must be an object")
        at = finite(beat.get("at"), f"{cue} at")
        if not 0 <= at < 1 or at <= previous_at or (index == 1 and at != 0):
            raise ValueError(f"{cue} timing must increase from 0 and remain below 1")
        first = start + round(at * (end - start))
        if first >= end or (keys and first <= keys[-1][0]):
            raise ValueError(f"{cue} timing must leave at least one frame per beat")
        action = beat.get("action")
        if not isinstance(action, str) or action not in actions:
            raise ValueError(f"{cue} character pack is missing action {action!r}")
        keys.append((first, beat))
        previous_at = at

    tracks = []
    facing = actor.get("facing", 1)
    if type(facing) is not int or facing not in (-1, 1):
        raise ValueError(f"{label} facing must be -1 or 1")
    view = actor.get("dir")
    for index, (first, beat) in enumerate(keys):
        cue = f"{label} beat {index + 1}"
        last = keys[index + 1][0] if index + 1 < len(keys) else end
        action = beat["action"]
        facing = beat.get("facing", facing)
        view = beat.get("dir", view)
        if type(facing) is not int or facing not in (-1, 1):
            raise ValueError(f"{cue} facing must be -1 or 1")
        if view is not None and view not in ("front", "side", "back"):
            raise ValueError(f"{cue} dir must be front, side, or back")
        if beat.get("to") is None:
            if action in LOCOMOTION_ACTIONS:
                raise ValueError(f"{cue} action {action} needs a destination")
            track_view = _direction(origin, origin, view, action)
            tracks.append(_track(first, last, action, facing, origin, origin, track_view, scale))
            continue
        if action not in LOCOMOTION_ACTIONS:
            raise ValueError(f"{cue} only walk, run, or ride can have a destination")
        target = resolve_pos(beat["to"], scene, f"{cue} destination")
        travel = _hypot(origin, target)
        speed, _, _ = _action_speed(character, action)
        if travel <= 0 or speed <= 0:
            raise ValueError(f"{cue} needs a positive travel distance and stride speed")
        allotted = last - first
        hint = min(allotted, max(1, round(travel / speed * FPS)))
        count = _fit_walk_frames(travel, speed, hint, allotted)
        if _stride_error(travel, speed, count) > STRIDE_TOLERANCE:
            raise ValueError(f"{cue} cannot reach its destination in {allotted} frames at the authored stride")
        facing = _facing(origin, target, facing)
        track_view = _direction(origin, target, view, action)
        movement_end = first + count
        tracks.append(_track(first, movement_end, action, facing, origin, target, track_view, scale))
        if movement_end < last:
            if "idle" not in actions:
                raise ValueError(f"{cue} character pack is missing action 'idle' for arrival")
            tracks.append(_track(movement_end, last, "idle", facing, target, target, track_view, scale))
        origin = target
    return tracks, origin


def _compile_tracks(actor, origin, dest, start, end, character, warnings, shot_no, scale, scene):
    if "beats" in actor:
        return _compile_beats(actor, origin, start, end, character, shot_no, scale, scene)
    actor_id = actor["id"]
    shot_frames = end - start
    then = actor.get("then") or "idle"
    requested = actor.get("action") or "idle"
    facing_in = actor.get("facing")
    view_in = actor.get("dir")
    char_id = character.get("char_id") or actor_id
    if facing_in is not None and (type(facing_in) is not int or facing_in not in (-1, 1)):
        raise ValueError(f"{_shot_tag(shot_no)}：角色 {actor_id} (character:{char_id}) 的 facing={facing_in!r} 无效（必须是 -1 或 1）")
    if view_in is not None and view_in not in ("front", "side", "back"):
        raise ValueError(f"{_shot_tag(shot_no)} / shot {shot_no}: actor {actor_id} (character:{char_id}) has invalid dir {view_in!r}")
    distance = _hypot(origin, dest)
    if distance < 0.5:
        action = _resolve_action(requested, character, shot_no, actor_id, warnings)
        facing = facing_in if facing_in in (-1, 1) else 1
        view = _direction(origin, origin, view_in, action)
        return [_track(start, end, action, facing, origin, origin, view, scale)], origin
    if requested not in LOCOMOTION_ACTIONS:
        raise ValueError(f"镜头 {shot_no}：角色 {actor_id} 有终点的动作必须是 walk、run 或 ride")
    action = _resolve_action(requested, character, shot_no, actor_id, warnings, locomote=True)
    origin, dest, walk_frames = _locomotion(
        origin, dest, shot_frames, character, action, warnings, shot_no, actor_id,
    )
    facing = _facing(origin, dest, facing_in)
    view = _direction(origin, dest, view_in, action)
    if walk_frames <= 0:
        action = _resolve_action(then, character, shot_no, actor_id, warnings)
        view = _direction(origin, origin, view_in, action)
        return [_track(start, end, action, facing, origin, origin, view, scale)], origin
    if walk_frames >= shot_frames:
        return [_track(start, end, action, facing, origin, dest, view, scale)], dest
    then_action = _resolve_action(then, character, shot_no, actor_id, warnings)
    mid = start + walk_frames
    then_view = view
    return [
        _track(start, mid, action, facing, origin, dest, view, scale),
        _track(mid, end, then_action, facing, dest, dest, then_view, scale),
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


def _master_size(scene):
    size = scene.get("size") if isinstance(scene, dict) else None
    if (
        isinstance(size, (list, tuple))
        and len(size) == 2
        and type(size[0]) is int
        and type(size[1]) is int
        and size[0] > 0
        and size[1] > 0
    ):
        return size[0], size[1]
    return MASTER, MASTER


def _camera_for_aspect(kind, aspect, focus_xy, focus_actor, actor_end, scene, master, focus_height):
    cam_def = scene.get("camera_default") or {}
    fx, fy = focus_xy
    aim_y = fy - 30 if focus_actor else fy
    mw, mh = master
    view_w, view_h = VIEW[aspect]
    if kind == "wide":
        if aspect == "landscape":
            y = _clamp_int((cam_def.get("landscape") or {}).get("y", 80), 0, max(0, mh - view_h))
            cam = {"zoom": 1, "x": 0, "y": y}
        else:
            x_max = max(0, mw - view_w)
            x = int((cam_def.get("portrait") or {}).get("x", 70))
            if not (x + 24 <= fx <= x + 156):
                x = _clamp_int(fx - view_w / 2, 0, x_max)
            x = _clamp_int(x, 0, x_max)
            cam = {"zoom": 1, "x": x, "y": 0}
            if focus_actor and actor_end is not None:
                ex = actor_end[0]
                if not (x + 16 <= ex <= x + 164):
                    cam["follow"] = focus_actor
        return cam
    if kind != "close":
        raise ValueError(f"不支持的相机 {kind}")
    win_w, win_h = view_w // 2, view_h // 2
    x = _clamp_int(fx - win_w / 2, 0, max(0, mw - win_w))
    y = _clamp_int(aim_y - win_h / 2, 0, max(0, mh - win_h))
    if focus_actor and focus_height > 60:
        # Keep the crown in the close-up throughout vertical movement.
        foot_y = min(fy, actor_end[1]) if actor_end else fy
        y = min(y, max(0, foot_y - focus_height - 5))
    cam = {"zoom": 2, "x": x, "y": y}
    if focus_actor and actor_end is not None and _hypot(focus_xy, actor_end) > JUMP_PX:
        cam["follow"] = focus_actor
    return cam


def _directed_camera(spec, aspect, focus, focus_xy, focus_actor, actor_end, master, focus_height):
    framing = spec.get("framing")
    zooms = {"wide": 1, "medium": 2, "close": 4, "insert": 4}
    if not isinstance(framing, str) or framing not in zooms:
        raise ValueError(f"{aspect} camera has invalid framing: {framing!r}")
    motion = spec.get("motion", "auto")
    if motion not in ("auto", "locked", "follow"):
        raise ValueError(f"{aspect} camera has invalid motion: {motion!r}")

    zoom = zooms[framing]
    vw, vh = VIEW[aspect]
    width, height = vw // zoom, vh // zoom
    lead = finite(spec.get("lead", 0), f"{aspect} camera lead")
    lift = finite(spec.get("lift", 0), f"{aspect} camera lift")
    if abs(lead) > 0.25 or abs(lift) > 0.25:
        raise ValueError(f"{aspect} camera lead/lift must be within -0.25 to 0.25")
    offset = [round(-width * lead), round(-height * lift)]
    x, y = focus_xy
    if focus_actor:
        # Frame by eye line, torso, or full stature instead of the ground anchor.
        target = {"wide": 0.50, "medium": 0.60, "close": 0.85, "insert": 0.65}[framing]
        y -= round((focus_height or 54) * target)
    elif focus.startswith("prop:"):
        y -= 5
    mw, mh = master
    result = {
        "zoom": zoom,
        "x": _clamp_int(x - width / 2 + offset[0], 0, max(0, mw - width)),
        "y": _clamp_int(y - height / 2 + offset[1], 0, max(0, mh - height)),
    }
    if motion != "locked":
        if focus.startswith("prop:"):
            result["prop_focus"] = focus.removeprefix("prop:")
            if any(offset):
                result["focus_offset"] = offset
        elif focus_actor and (motion == "follow" or actor_end != focus_xy):
            result["follow"] = focus_actor
            result["follow_from"] = focus_xy
        elif motion == "follow":
            raise ValueError(f"{aspect} camera follow needs an actor or prop focus")
    return result


def _compile_camera(intent, actors_start, actor_ends, props_at, scene, actor_heights):
    camera = intent.get("camera")
    if not isinstance(camera, dict):
        raise ValueError("shot needs landscape and portrait cameras")
    master = _master_size(scene)
    cameras = {}
    for aspect in ASPECT_SIZES:
        selection = camera.get(aspect)
        if not isinstance(selection, (str, dict)):
            raise ValueError(f"shot needs a {aspect} camera")
        spec = selection if isinstance(selection, dict) else {"framing": selection}
        focus = spec.get("focus", intent.get("focus"))
        point, actor = _focus_point(focus, actors_start, actor_ends, props_at, scene)
        endpoint = actor_ends.get(actor)
        height = actor_heights.get(actor, 0)
        if isinstance(selection, str) and selection in ("wide", "close"):
            cameras[aspect] = _camera_for_aspect(selection, aspect, point, actor, endpoint, scene, master, height)
        else:
            cameras[aspect] = _directed_camera(spec, aspect, focus, point, actor, endpoint, master, height)
    return cameras


def _default_scene_state(scene):
    state = {}
    for key, spec in (scene.get("states") or {}).items():
        if isinstance(spec, dict) and "default" in spec:
            state[key] = spec["default"]
    return state


def _visible_props(world, scene_id, present, shot_no=None):
    visible = []
    for prop_id, item in world.items():
        # A prop that names the shots it belongs in is only in those shots. A car left at the
        # side of the street is in every shot of that street otherwise, and a wasteland with
        # a car in every single shot is a wasteland with too many cars.
        entry = {"id": prop_id, "state": item.get("state") or "default"}
        holder = item.get("holder")
        # A prop somebody is holding is in every shot its holder is in. A prop standing on the
        # ground may name the shots it belongs in: a car left at the side of the street is in
        # every one of that street's shots otherwise, and a wasteland with a car in every
        # single shot is a wasteland with too many cars.
        only = item.get("only_shots")
        if only and not holder and shot_no is not None and int(shot_no) not in only:
            continue
        if holder and holder in present:
            entry["holder"] = holder
            if item.get("mounted"):
                entry["mount"] = True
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
            if not item:
                kind = _infer_prop_kind(str(prop or ""), event)
                raise ValueError(f"{_shot_tag(shot_no)}：缺少{'载具' if kind == 'vehicle' else '道具'}资产 {kind}:{prop}（事件 prop_give 引用的资产不在素材目录或 pixel_props 中）")
            holder = item.get("holder")
            if holder is None or holder not in present or dest not in present:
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
            if not item:
                kind = _infer_prop_kind(str(prop or ""), event)
                raise ValueError(f"{_shot_tag(shot_no)}：缺少{'载具' if kind == 'vehicle' else '道具'}资产 {kind}:{prop}（事件 prop_take 引用的资产不在素材目录或 pixel_props 中）")
            if actor not in present or _prop_ground_pos(world, prop, scene_id) is None:
                raise ValueError(f"镜头 {shot_no}：道具 {prop} 不在本场景地面或拾取者不在本镜")
            item["holder"] = actor
            item["at"] = None
            item["scene_id"] = None
            compiled.append({"frame": stamp, "op": op, "prop": prop, "actor": actor})
        elif op == "prop_place":
            prop = event.get("prop")
            item = world.get(prop)
            if not item:
                kind = _infer_prop_kind(str(prop or ""), event)
                raise ValueError(f"{_shot_tag(shot_no)}：缺少{'载具' if kind == 'vehicle' else '道具'}资产 {kind}:{prop}（事件 prop_place 引用的资产不在素材目录或 pixel_props 中）")
            holder = item.get("holder")
            if holder is None or holder not in present:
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
                kind = _infer_prop_kind(str(prop or ""), event)
                raise ValueError(f"{_shot_tag(shot_no)}：未知道具 / 缺少{'载具' if kind == 'vehicle' else '道具'}资产 {kind}:{prop}")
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
        elif op == "vehicle_mount":
            prop = event.get("prop")
            actor = event.get("actor")
            item = world.get(prop)
            if not item:
                raise ValueError(f"{_shot_tag(shot_no)}：缺少载具资产 vehicle:{prop}（事件 vehicle_mount 引用的载具不在素材目录或 pixel_props 中，禁止替换其他车辆）")
            if actor not in present or _prop_ground_pos(world, prop, scene_id) is None:
                raise ValueError(f"镜头 {shot_no}：载具 {prop} 不在本场景地面或骑乘者不在本镜")
            item["holder"] = actor
            item["mounted"] = True
            item["at"] = None
            item["scene_id"] = None
            compiled.append({"frame": stamp, "op": op, "prop": prop, "actor": actor})
        elif op == "vehicle_dismount":
            prop = event.get("prop")
            actor = event.get("actor")
            item = world.get(prop)
            if not item:
                raise ValueError(f"{_shot_tag(shot_no)}：缺少载具资产 vehicle:{prop}（事件 vehicle_dismount 引用的载具不在素材目录或 pixel_props 中，禁止替换其他车辆）")
            holder = item.get("holder")
            if not item.get("mounted") or holder != actor or actor not in present:
                raise ValueError(f"镜头 {shot_no}：角色 {actor} 没有骑着载具 {prop}")
            pos = resolve_pos(event.get("pos"), scene, "vehicle_dismount")
            if pos is None:
                raise ValueError(f"镜头 {shot_no}：vehicle_dismount 缺少 pos")
            item["holder"] = None
            item["mounted"] = False
            item["at"] = pos
            item["scene_id"] = scene_id
            compiled.append({"frame": stamp, "op": op, "prop": prop, "actor": actor, "at": pos})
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


def _load_scene(library, scene_id, cache, shot_no=1):
    if scene_id in cache:
        return cache[scene_id]
    path = Path(library) / "scenes" / str(scene_id or "") / "scene.json"
    if not scene_id or not path.is_file():
        raise ValueError(f"{_shot_tag(shot_no)}：缺少场景包 scene:{scene_id}")
    scene = _read_json(path)
    for amb in scene.get("ambient") or []:
        if isinstance(amb, dict) and amb.get("type") == "prop":
            amb_prop = str(amb.get("prop_id") or "")
            amb_dir = Path(library) / "props" / amb_prop
            if not amb_prop or not (amb_dir / "prop.json").is_file() or not (amb_dir / "sheet.png").is_file():
                kind = _infer_prop_kind(amb_prop, amb)
                raise ValueError(
                    f"{_shot_tag(shot_no)}：场景 {scene_id} 的环境资产缺少{'载具' if kind == 'vehicle' else '道具'}包 {kind}:{amb_prop}"
                )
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


def _assemble_cast(doc, library, dest, warnings, shots=None):
    cast_out = {}
    characters = {}
    generated = {}
    used_char_dirs = {}
    for member in doc.get("pixel_cast") or []:
        if not isinstance(member, dict) or not member.get("id"):
            raise ValueError("pixel_cast 项缺少 id")
        actor_id = member["id"]
        if member.get("persona") is not None and not member.get("char_id"):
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
            characters[actor_id].setdefault("char_id", char_id)
            used_char_dirs[char_id] = out_dir
        elif member.get("char_id"):
            char_id = str(member["char_id"]).strip()
            src = Path(library) / "characters" / char_id
            if not (src / "character.json").is_file() or not (src / "sheet.png").is_file():
                shot_no = _first_shot_for_actor(shots, actor_id)
                raise ValueError(
                    f"{_shot_tag(shot_no)}：缺少角色包 character:{char_id}（演员 {actor_id}，禁止回退生成替代角色）"
                )
            if dest is not None:
                _copy_dir(src, dest / "characters" / char_id)
                characters[actor_id] = _load_character(dest / "characters" / char_id / "character.json")
            else:
                characters[actor_id] = _load_character(src / "character.json")
            characters[actor_id].setdefault("char_id", char_id)
            used_char_dirs[char_id] = src
        else:
            raise ValueError(f"角色 {actor_id} 需要 char_id 或 persona")
        cast_out[actor_id] = {"char_id": char_id}
    return cast_out, characters


def _init_props(doc, library, dest, scenes, shots=None):
    props_out = {}
    world = {}
    prop_defs = {}
    for item in doc.get("pixel_props") or []:
        if not isinstance(item, dict) or not item.get("id") or not item.get("prop_id"):
            raise ValueError("pixel_props 项缺少 id 或 prop_id")
        slot_id = item["id"]
        prop_id = str(item["prop_id"]).strip()
        src = Path(library) / "props" / prop_id
        if not (src / "prop.json").is_file() or not (src / "sheet.png").is_file():
            kind = _infer_prop_kind(prop_id, item, shots, slot_id)
            shot_no = _first_shot_for_prop(shots, slot_id, prop_id, item.get("holder"), item.get("scene_id"))
            if kind == "vehicle":
                raise ValueError(
                    f"{_shot_tag(shot_no)}：缺少载具包 vehicle:{prop_id}（槽位 {slot_id}，禁止回退替换其他车辆）"
                )
            raise ValueError(
                f"{_shot_tag(shot_no)}：缺少道具包 prop:{prop_id}（槽位 {slot_id}，禁止回退替换其他道具）"
            )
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
        # A prop may name the shots it belongs in. A car left at the side of the street is in
        # every shot of that street otherwise, and a wasteland with a car in every single shot
        # is a wasteland with too many cars.
        only = item.get("only_shots")
        if only:
            entry["only_shots"] = {int(number) for number in only}
        if states is not None and entry["state"] not in states:
            shot_no = _first_shot_for_prop(shots, slot_id, prop_id, item.get("holder"), item.get("scene_id"))
            raise ValueError(f"{_shot_tag(shot_no)}：道具 prop:{prop_id}（槽位 {slot_id}）没有状态 {entry['state']}")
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
    first_shot = {}
    for idx, shot in enumerate(shots, 1):
        intent = shot.get("pixel") if isinstance(shot.get("pixel"), dict) else {}
        scene_id = intent.get("scene_id")
        if scene_id and scene_id not in ids:
            ids.append(scene_id)
            first_shot[scene_id] = idx
    return ids, first_shot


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


def _solid_png(path, width, height, rgba=(15, 22, 38, 255)):
    import struct
    import zlib

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + bytes(rgba) * width for _ in range(height))
    blob = b"\x89PNG\r\n\x1a\n"
    blob += chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
    blob += chunk(b"IDAT", zlib.compress(raw, 9))
    blob += chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)


def _drive_spec(drive, library):
    vehicle_id = str(drive.get("vehicle_id") or "").strip()
    mode = str(drive.get("mode") or "car_fpv")
    if mode not in ("car_fpv", "moto_fpv", "moto_chase"):
        raise ValueError(f"drive.mode {mode!r} 无效")
    road_env = str(drive.get("road_env") or "urban_night")
    if road_env not in ("urban_night", "desert_day"):
        raise ValueError(f"drive.road_env {road_env!r} 无效")
    speed = drive.get("speed", 8.5)
    if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not math.isfinite(speed) or not 0 < speed <= 30:
        speed = 8.5
    horizon = 62
    meta_path = Path(library) / "vehicles" / vehicle_id / "vehicle.json"
    if meta_path.is_file():
        raw_h = _read_json(meta_path).get("horizon_y")
        if type(raw_h) is int:
            # Same window drive_fpv.gd uses inside the landscape viewport.
            horizon = max(24, min(raw_h, 140))
    return {
        "horizon": horizon,
        "speed": float(speed),
        "cockpit": mode != "moto_chase",
        "mode": mode,
        "vehicle_id": vehicle_id,
        "road_env": road_env,
        "theme": "desert" if road_env == "desert_day" else "urban",
    }


def _ensure_drive_scene(spec, library, dest, scene_cache, warnings):
    scene_id = f"drive_{spec['vehicle_id']}_{spec['mode']}_{spec['road_env']}"
    scene = {
        "schema_version": 1,
        "scene_id": scene_id,
        "size": [320, 320],
        "layers": [{"file": "bg.png", "z": "back"}],
        "occluders": [],
        "states": {},
        "ambient": [],
        "drive_fpv": dict(spec),
    }
    scene_cache[scene_id] = scene
    vehicle_dir = Path(library) / "vehicles" / spec["vehicle_id"]
    if dest is not None:
        folder = dest / "scenes" / scene_id
        folder.mkdir(parents=True, exist_ok=True)
        if not (folder / "bg.png").is_file():
            _solid_png(folder / "bg.png", 320, 320)
        (folder / "scene.json").write_text(json.dumps(scene, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if vehicle_dir.is_dir():
            _copy_dir(vehicle_dir, dest / "vehicles" / spec["vehicle_id"])
        else:
            _warn(f"缺少载具目录 vehicle:{spec['vehicle_id']}", warnings)
    elif not vehicle_dir.is_dir():
        _warn(f"缺少载具目录 vehicle:{spec['vehicle_id']}", warnings)
    return scene_id


def _copy_library_wav(library, dest, name, warnings, copied):
    src = Path(library) / "sfx" / name
    if not src.is_file():
        _warn(f"缺少音效 {name}", warnings)
        return False
    if dest is None:
        _warn(f"未写出 stage 目录，跳过音效 {name}", warnings)
        return False
    if name not in copied:
        target = dest / "sfx" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, target)
        copied.add(name)
    return True


def _drive_loops(spec, library, dest, start, end, warnings, copied):
    tracks = []
    wav = ENGINE_LOOPS.get(spec["vehicle_id"])
    if not wav:
        _warn(f"载具 {spec['vehicle_id']} 没有对应的引擎循环", warnings)
    elif _copy_library_wav(library, dest, wav, warnings, copied):
        tracks.append({
            "file": f"pixel_library/sfx/{wav}",
            "start_ms": round(start * 1000 / FPS),
            "end_ms": round(end * 1000 / FPS),
            "volume": 0.56,
            "loop": True,
        })
    if spec.get("road_env") == "urban_night" and spec.get("mode") == "car_fpv":
        if _copy_library_wav(library, dest, "wiper_loop.wav", warnings, copied):
            tracks.append({
                "file": "pixel_library/sfx/wiper_loop.wav",
                "start_ms": round(start * 1000 / FPS),
                "end_ms": round(end * 1000 / FPS),
                "volume": 0.34,
                "loop": True,
            })
    return tracks


def _vista_camera(scene):
    mw, mh = _master_size(scene)
    cameras = {}
    for aspect, (view_w, view_h) in VIEW.items():
        cameras[aspect] = {
            "zoom": 1,
            "x": _clamp_int((mw - view_w) / 2, 0, max(0, mw - view_w)),
            "y": _clamp_int((mh - view_h) / 2, 0, max(0, mh - view_h)),
        }
    return cameras


def _clamp_actor_tracks(tracks_by_actor, warnings):
    """Keep walkers from occupying the same lane. No-op until spatial_solver.py lands."""
    solver = Path(__file__).resolve().parent.parent / "godot_pixel" / "spatial_solver.py"
    if not solver.is_file():
        return tracks_by_actor
    root = str(solver.parent)
    if root not in sys.path:
        sys.path.insert(0, root)
    try:
        from spatial_solver import clamp_tracks_against_obstacles
    except ImportError as exc:
        _warn(f"无法导入 spatial_solver.clamp_tracks_against_obstacles：{exc}", warnings)
        return tracks_by_actor
    clamped = clamp_tracks_against_obstacles(tracks_by_actor)
    return clamped if isinstance(clamped, dict) else tracks_by_actor


def _copy_weapon_variant(library, dest, char_id, weapon):
    if dest is None or not weapon or not char_id:
        return
    src = Path(library) / "characters" / str(char_id) / "variants" / f"{weapon}.png"
    if not src.is_file():
        return
    target = dest / "characters" / str(char_id) / "variants" / src.name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, target)


def _compile_combat(beat, start, end, char_cache):
    root = Path(__file__).resolve().parent.parent / "godot_pixel"
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from combat_choreo import compile_combat_beat
    return compile_combat_beat(beat, start, end, char_cache)


def _attack_beat(raw_actors, origins, attacks, characters, props_registry, library, dest, start, end, shot_no):
    beat_actors = []
    by_id = {}
    for actor, origin in zip(raw_actors, origins):
        aid = actor.get("id")
        character = characters[aid]
        facing = actor.get("facing", 1)
        if type(facing) is not int or facing not in (-1, 1):
            facing = 1
        entry = {
            "id": aid,
            "char_id": character.get("char_id") or aid,
            "x": int(origin[0]),
            "y": int(origin[1]),
            "facing": facing,
            "dir": actor.get("dir") if actor.get("dir") in ("front", "side", "back") else "side",
            "action": actor.get("action") or "aim",
        }
        beat_actors.append(entry)
        by_id[aid] = entry
    beat_props = []
    beat_attacks = []
    armed = set()
    for attack in attacks:
        if not isinstance(attack, dict):
            raise ValueError(f"镜头 {shot_no}：攻击格式无效")
        attacker = str(attack.get("attacker") or "")
        target = str(attack.get("target") or "")
        if attacker not in by_id or target not in by_id:
            raise ValueError(f"镜头 {shot_no}：攻击者或目标不在本镜")
        if not beat_attacks:
            ax = by_id[attacker]["x"]
            tx = by_id[target]["x"]
            by_id[attacker]["facing"] = 1 if tx >= ax else -1
            by_id[target]["facing"] = -1 if tx >= ax else 1
        at = attack.get("at", 0)
        if isinstance(at, bool) or not isinstance(at, (int, float)) or not math.isfinite(float(at)):
            at = 0
        payload = {
            "frame_offset": max(0, int(float(at) * (end - start))),
            "attacker": attacker,
            "target": target,
            "kind": attack.get("kind") or "gun",
            "kill": bool(attack.get("kill", False)),
        }
        outcome = str(attack.get("outcome") or "").strip()
        if outcome in {"hit", "parry", "dodge", "miss"}:
            payload["outcome"] = outcome
        shots_n = attack.get("shots")
        if type(shots_n) is int and shots_n >= 1:
            payload["shots"] = shots_n
        weapon = str(attack.get("weapon") or "").strip()
        if weapon:
            prop_dir = Path(library) / "props" / weapon
            if (prop_dir / "prop.json").is_file() and (prop_dir / "sheet.png").is_file():
                if dest is not None:
                    _copy_dir(prop_dir, dest / "props" / weapon)
                for holder in (attacker, target):
                    slot = f"{weapon}_{holder}"
                    if slot in armed:
                        continue
                    beat_props.append({"id": slot, "prop_id": weapon, "holder": holder, "state": "default"})
                    props_registry.setdefault(slot, {"prop_id": weapon})
                    armed.add(slot)
                payload["weapon"] = f"{weapon}_{attacker}"
            for holder in (attacker, target):
                _copy_weapon_variant(library, dest, by_id[holder].get("char_id"), weapon)
        beat_attacks.append(payload)
    char_cache = {entry["char_id"]: characters[entry["id"]] for entry in beat_actors}
    return _compile_combat(
        {"actors": beat_actors, "props": beat_props, "attacks": beat_attacks},
        start, end, char_cache,
    )


_CHAPTER_END_MARKERS = ("章完", "完结", "chapter end")


def _output_mode(doc) -> str:
    mode = str(doc.get("output_mode") or "production")
    if mode not in {"production", "demo", "debug"}:
        raise ValueError(f"output_mode must be production, demo, or debug, got {mode!r}")
    return mode


def _era_theme_id(doc):
    for key in ("theme_id", "era", "era_id"):
        if doc.get(key):
            return str(doc[key])
    pixel = doc.get("pixel")
    if isinstance(pixel, dict):
        for key in ("theme_id", "era", "era_id"):
            if pixel.get(key):
                return str(pixel[key])
    return None


def _shot_marks_chapter_end(compiled, intent, raw) -> bool:
    if intent.get("chapter_end") or raw.get("chapter_end"):
        return True
    blobs = []
    card = intent.get("card") if isinstance(intent.get("card"), dict) else None
    if card:
        blobs.append(f"{card.get('title', '')}\n{card.get('text', '')}")
    for event in compiled.get("events") or []:
        if isinstance(event, dict) and event.get("op") == "card":
            blobs.append(f"{event.get('title', '')}\n{event.get('text', '')}")
    for blob in blobs:
        folded = str(blob).lower()
        if any(marker in folded for marker in _CHAPTER_END_MARKERS):
            return True
    return False


def _annotate_caption_kinds(captions, shots):
    kinds = {}
    for shot in shots or []:
        intent = shot.get("pixel") if isinstance(shot.get("pixel"), dict) else {}
        text = intent.get("caption") or shot.get("caption")
        kind = intent.get("caption_kind") or shot.get("caption_kind")
        if text and kind:
            kinds[str(text).strip()] = str(kind)
    annotated = []
    for cue in captions:
        item = dict(cue)
        if "kind" not in item and item.get("caption_kind"):
            item["kind"] = item["caption_kind"]
        if "kind" not in item:
            kind = kinds.get(str(item.get("text") or "").strip())
            if kind:
                item["kind"] = kind
        annotated.append(item)
    return annotated


def _godot_pixel_root() -> Path:
    return Path(__file__).resolve().parent.parent / "godot_pixel"


def _filter_captions_for_mode(captions, mode):
    root = str(_godot_pixel_root())
    if root not in sys.path:
        sys.path.insert(0, root)
    from render_pixel_story import filter_captions
    return filter_captions(captions, mode)


def _apply_manifest_era_gate(doc, library, mode):
    theme_id = _era_theme_id(doc)
    if not theme_id:
        return
    root = str(_godot_pixel_root())
    if root not in sys.path:
        sys.path.insert(0, root)
    from render_pixel_story import apply_era_gate
    apply_era_gate(doc, theme_id, library, mode)


_NARRATIVE_ROLES = {
    "establish_space", "reveal_threat", "tension_probe", "action_exchange",
    "reaction_closeup", "vehicle_transition", "route_progress", "aftermath_payoff", "credits",
}
_TRACK_ACTION_ALIAS = {
    "vehicle_mount": "sit", "headlights_on": "idle", "arrive": "idle", "door_close": "idle",
}
_STAGE_EVENT_OPS = {
    "prop_give", "prop_take", "prop_place", "prop_state", "vehicle_mount", "vehicle_dismount",
    "scene_state", "effect", "card",
}


def _director_modules():
    root = str(_godot_pixel_root())
    if root not in sys.path:
        sys.path.insert(0, root)
    from spatial_solver import (
        build_vehicle_enter_tracks,
        build_vehicle_exit_tracks,
        insert_action_transitions,
    )
    from world_state import WorldState, validate_transition
    return {
        "enter": build_vehicle_enter_tracks,
        "exit": build_vehicle_exit_tracks,
        "smooth": insert_action_transitions,
        "WorldState": WorldState,
        "validate": validate_transition,
    }


def _legalize_directive_tracks(tracks):
    legal = []
    for track in tracks or []:
        item = dict(track)
        action = str(item.get("action") or "idle")
        if action in _TRACK_ACTION_ALIAS:
            item["action"] = _TRACK_ACTION_ALIAS[action]
        legal.append(item)
    return legal


def _commit_vehicle_directive(world, events, scene_id):
    """Persist 5-step enter/exit onto the prop world after the shot's opening props are frozen.

    The enter tracks emit vehicle_mount, but those events are not replayed through
    _compile_events. Without this commit the car stays grounded, and the matching
    vehicle_dismount on a later shot cannot validate.
    """
    for event in events or []:
        if not isinstance(event, dict):
            continue
        prop = event.get("prop")
        item = world.get(prop) if prop else None
        if not item:
            continue
        op = event.get("op")
        if op == "vehicle_mount":
            item["holder"] = event.get("actor")
            item["mounted"] = True
            item["at"] = None
            item["scene_id"] = None
        elif op == "vehicle_dismount":
            at = event.get("at")
            item["holder"] = None
            item["mounted"] = False
            item["scene_id"] = scene_id
            if isinstance(at, (list, tuple)) and len(at) >= 2:
                item["at"] = [int(at[0]), int(at[1])]
        elif op == "prop_state" and event.get("state"):
            item["state"] = event.get("state")


def _vehicle_directive(actor, intent):
    actor_id = actor.get("id")
    for kind, key in (("enter", "vehicle_enter"), ("exit", "vehicle_exit")):
        raw = intent.get(key) if isinstance(intent, dict) else None
        if isinstance(raw, dict) and raw.get("actor_id", actor_id) == actor_id:
            return kind, raw
        own = actor.get(key)
        if own is True:
            return kind, {}
        if isinstance(own, dict):
            return kind, own
    return None


def _directive_motion(actor, intent, origin, start, end, character):
    found = _vehicle_directive(actor, intent)
    if not found:
        return None
    kind, directive = found
    tools = _director_modules()
    actor_x = int(directive.get("actor_x", origin[0]))
    vehicle_x = int(directive.get("vehicle_x", actor_x + 90))
    door_x = int(directive.get("door_x", vehicle_x - 36))
    ground_y = int(directive.get("ground_y", origin[1]))
    slot = str(directive.get("vehicle_prop_id") or directive.get("prop_id") or directive.get("vehicle_id") or "vehicle")
    bundle = tools[kind](actor_x, ground_y, vehicle_x, door_x, start, end, slot, actor.get("id"), character)
    vehicle_id = str(directive.get("vehicle_id") or slot)
    events = []
    for event in bundle.get("events") or []:
        item = dict(event)
        item["actor"] = actor.get("id")
        item["prop"] = slot
        item["vehicle_id"] = vehicle_id
        if kind == "enter" and item.get("kind") == "car_enter":
            item["seat_id"] = directive.get("seat_id") or "driver_left"
        if item.get("op") in _STAGE_EVENT_OPS and isinstance(item.get("frame"), int) and start <= item["frame"] < end:
            events.append(item)
    root = str(_godot_pixel_root())
    if root not in sys.path:
        sys.path.insert(0, root)
    from story_grammar import _rebalance_loco_tracks
    tracks = _rebalance_loco_tracks(_legalize_directive_tracks(bundle.get("tracks") or []), character)
    return tracks, events


def _closeup_camera(scene):
    master_w, master_h = _master_size(scene)
    cameras = {}
    for aspect, (view_w, view_h) in VIEW.items():
        win_w, win_h = view_w // 2, view_h // 2
        cameras[aspect] = {
            "zoom": 2,
            "x": _clamp_int((master_w - win_w) / 2, 0, max(0, master_w - win_w)),
            "y": _clamp_int((master_h - win_h) / 2, 0, max(0, master_h - win_h)),
        }
    return cameras


def _copy_closeup_plate(plate, library, dest):
    if not plate or dest is None:
        return
    src = Path(library) / "closeups" / str(plate)
    if src.is_dir():
        _copy_dir(src, Path(dest) / "closeups" / str(plate))


def _compiled_world_spec(compiled, intent, mode):
    drive = intent.get("drive") if isinstance(intent.get("drive"), dict) else {}
    shot_type = intent.get("shot_type") or ""
    if not shot_type and drive.get("mode") == "car_fpv":
        shot_type = "fpv_drive"
    elif not shot_type and drive.get("mode") in {"moto_fpv", "moto_chase"}:
        shot_type = drive.get("mode")
    elif not shot_type and str(compiled.get("scene_id") or "").startswith("iso_"):
        shot_type = "iso_vista"
    actors = []
    for actor in compiled.get("actors") or []:
        tracks = actor.get("tracks") or []
        point = (tracks[0].get("from") if tracks else None) or [0, 0]
        facing = tracks[0].get("facing", 1) if tracks else 1
        actors.append({
            "id": actor.get("id"),
            "actor_id": actor.get("id"),
            "location_id": compiled.get("scene_id"),
            "x": int(point[0]),
            "y": int(point[1]) if len(point) > 1 else 0,
            "facing": int(facing) if int(facing) in (-1, 1) else 1,
            "tracks": tracks,
        })
    delta = intent.get("world_state_delta") if isinstance(intent.get("world_state_delta"), dict) else {}
    for raw in delta.get("actors") or []:
        if not isinstance(raw, dict):
            continue
        match = next((item for item in actors if item["id"] == raw.get("id")), None)
        if match is None and raw.get("id"):
            match = {"id": raw.get("id"), "actor_id": raw.get("id"), "location_id": compiled.get("scene_id"), "tracks": []}
            actors.append(match)
        if match is None:
            continue
        for key in ("x", "y", "facing", "injury", "held_prop", "vehicle_id", "seat_id", "char_id"):
            if key in raw:
                match[key] = raw[key]
    return {
        "location_id": compiled.get("scene_id"),
        "shot_type": shot_type,
        "end_frame": compiled.get("end_frame"),
        "output_mode": intent.get("output_mode") or mode,
        "transition_reason": intent.get("transition_reason") or "",
        "actors": actors,
        "vehicles": list(delta.get("vehicles") or []),
        "events": list(compiled.get("events") or []),
        "vehicle_id": drive.get("vehicle_id") or intent.get("vehicle_id"),
    }


def _stamp_director(compiled_shots, raw_shots, mode):
    tools = _director_modules()
    world = tools["WorldState"]()
    strict = False
    for raw, compiled in zip(raw_shots, compiled_shots):
        intent = raw.get("pixel") if isinstance(raw.get("pixel"), dict) else {}
        strict = strict or bool(intent.get("strict_director") or raw.get("strict_director"))
        role = intent.get("narrative_role")
        if role in _NARRATIVE_ROLES:
            compiled["narrative_role"] = role
        if intent.get("closeup_plate"):
            compiled["closeup_plate"] = str(intent["closeup_plate"])
        if intent.get("transition_reason"):
            compiled["transition_reason"] = str(intent["transition_reason"])
        if intent.get("output_mode") in {"production", "demo", "debug"}:
            compiled["output_mode"] = intent["output_mode"]
        if isinstance(intent.get("world_state_delta"), dict):
            compiled["world_state_delta"] = intent["world_state_delta"]
        spec = _compiled_world_spec(compiled, intent, mode)
        events = spec.get("events") or []
        compiled["input_world_snapshot"] = world.to_dict()
        issues = tools["validate"](world, spec, events)
        if issues and strict:
            raise ValueError(f"Continuity violations in {compiled.get('id')}:\n- " + "\n- ".join(issues))
        world = world.advance_shot(spec, events)
        compiled["exit_world_snapshot"] = world.to_dict()


def compile_stage_v2(doc, media_root, library_dir=None, stage_path=None):
    if doc.get("renderer") != "godot_pixel":
        raise ValueError("only Godot Pixel manifests are supported")
    mode = _output_mode(doc)
    aspect = doc.get("orientation")
    if aspect not in ASPECT_SIZES or (doc.get("width"), doc.get("height")) != ASPECT_SIZES[aspect] or doc.get("fps") != FPS:
        raise ValueError("invalid Godot Pixel orientation, size, or frame rate")
    shots = doc.get("shots")
    if not isinstance(shots, list) or not 1 <= len(shots) <= 300:
        raise ValueError("expected 1 to 300 Godot Pixel shots")

    library = Path(library_dir) if library_dir is not None else default_library_dir()
    uses_wasteland_profile = doc.get("asset_profile") == "wasteland_v7"
    if uses_wasteland_profile:
        _apply_manifest_era_gate(doc, library, mode)
    dest = Path(stage_path).parent / "pixel_library" if stage_path is not None else None
    warnings = []
    scene_cache = {}
    used_scenes, first_scene_shot = _used_scene_ids(shots)
    for scene_id in used_scenes:
        scene = _load_scene(library, scene_id, scene_cache, shot_no=first_scene_shot.get(scene_id, 1))
        scene_cache[scene_id] = scene
        if dest is not None:
            src = library / "scenes" / scene_id
            _copy_dir(src, dest / "scenes" / scene_id)
            for amb in scene.get("ambient") or []:
                if isinstance(amb, dict) and amb.get("type") == "prop" and amb.get("prop_id"):
                    amb_prop = str(amb["prop_id"])
                    _copy_dir(library / "props" / amb_prop, dest / "props" / amb_prop)

    cast_out, characters = _assemble_cast(doc, library, dest, warnings, shots=shots)
    if dest is not None:
        fonts = library / "fonts"
        if fonts.is_dir():
            _copy_dir(fonts, dest / "fonts")

    # Ground props may name scenes that also appear only in pixel_props.
    for item in doc.get("pixel_props") or []:
        scene_id = item.get("scene_id") if isinstance(item, dict) else None
        if scene_id:
            _load_scene(library, scene_id, scene_cache)

    props_out, world, prop_defs = _init_props(doc, library, dest, scene_cache, shots=shots)
    spans, total_frames, audio, captions = _timeline(doc, Path(media_root), shots)

    last_scene = None
    last_pos = {}
    scene_states = {scene_id: _default_scene_state(scene) for scene_id, scene in scene_cache.items()}
    compiled_shots = []
    copied_sfx = set()
    extra_audio = []

    for index, shot in enumerate(shots):
        shot_no = index + 1
        intent = shot.get("pixel")
        if not isinstance(intent, dict) or not intent:
            raise ValueError(f"shot {shot_no} is missing pixel direction")
        scene_id = intent.get("scene_id")
        start, end = spans[index]
        drive = intent.get("drive") if isinstance(intent.get("drive"), dict) else None
        if drive and str(drive.get("vehicle_id") or "").strip():
            spec = _drive_spec(drive, library)
            stage_scene = _ensure_drive_scene(spec, library, dest, scene_cache, warnings)
            compiled_shots.append({
                "id": f"S{shot_no:03}",
                "start_frame": start,
                "end_frame": end,
                "scene_id": stage_scene,
                "scene_state": {},
                "camera": {
                    "landscape": {"zoom": 1, "x": 0, "y": 120},
                    "portrait": {"zoom": 1, "x": 70, "y": 0},
                },
                "actors": [],
                "props": [],
                "events": [],
                "drive_fpv": spec,
            })
            extra_audio.extend(_drive_loops(spec, library, dest, start, end, warnings, copied_sfx))
            last_scene = stage_scene
            continue
        scene = scene_cache.get(scene_id) or _load_scene(library, scene_id, scene_cache, shot_no=shot_no)
        raw_actors = intent.get("actors") or []
        attacks = intent.get("attacks") if isinstance(intent.get("attacks"), list) and intent.get("attacks") else None
        plate = str(intent.get("closeup_plate") or "").strip()
        if plate:
            _copy_closeup_plate(plate, library, dest)
        if (not isinstance(raw_actors, list) or not raw_actors) and not attacks and plate:
            present = set()
            start_state = dict(scene_states.setdefault(scene_id, _default_scene_state(scene)))
            events = _compile_events(
                intent.get("events"), start, end, scene, scene_id, present, world,
                scene_states, shot_no, prop_defs,
            )
            compiled_shots.append({
                "id": f"S{shot_no:03}", "start_frame": start, "end_frame": end,
                "scene_id": scene_id, "scene_state": start_state, "camera": _closeup_camera(scene),
                "actors": [], "props": [], "events": events, "closeup_plate": plate,
            })
            last_scene = scene_id
            continue
        if (not isinstance(raw_actors, list) or not raw_actors) and not attacks and str(scene_id or "").startswith("iso_"):
            present = set()
            start_state = dict(scene_states.setdefault(scene_id, _default_scene_state(scene)))
            events = _compile_events(
                intent.get("events"), start, end, scene, scene_id, present, world,
                scene_states, shot_no, prop_defs,
            )
            compiled_shots.append({
                "id": f"S{shot_no:03}", "start_frame": start, "end_frame": end,
                "scene_id": scene_id, "scene_state": start_state, "camera": _vista_camera(scene),
                "actors": [], "props": [], "events": events,
            })
            last_scene = scene_id
            continue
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
            goal = resolve_pos(actor.get("to"), scene, "to") if actor.get("to") else list(origin)
            origins.append(origin)
            dests.append(goal)
        _nudge_group(origins, _walk_x(scene))
        _nudge_group(dests, _walk_x(scene))

        actor_starts = {}
        actor_ends = {}
        compiled_actors = []
        actor_heights = {}
        if attacks:
            actors_out, combat_props, combat_events, sfx_out = _attack_beat(
                raw_actors, origins, attacks, characters, props_out, library, dest, start, end, shot_no,
            )
            for actor, origin in zip(raw_actors, origins):
                character = characters[actor["id"]]
                actor_heights[actor["id"]] = (character.get("height_px") or 0) // _actor_scale(actor, shot_no)
                actor_starts[actor["id"]] = list(origin)
            for actor in actors_out:
                tracks = actor.get("tracks") or []
                final = list(tracks[-1]["to"]) if tracks else list(actor_starts.get(actor["id"], [0, 0]))
                actor_ends[actor["id"]] = final
                last_pos[actor["id"]] = list(final)
                compiled_actors.append({"id": actor["id"], "tracks": tracks})
            present = {actor["id"] for actor in raw_actors}
            shot_props = list(combat_props)
            seen_props = {item.get("id") for item in shot_props}
            for item in _visible_props(world, scene_id, present, shot_no):
                if item.get("id") not in seen_props:
                    shot_props.append(item)
            props_at = {}
            for item in shot_props:
                if "at" in item:
                    props_at[item["id"]] = item["at"]
                elif item.get("holder") in actor_starts:
                    props_at[item["id"]] = actor_starts[item["holder"]]
            camera = _compile_camera(intent, actor_starts, actor_ends, props_at, scene, actor_heights)
            start_state = dict(scene_states.setdefault(scene_id, _default_scene_state(scene)))
            events = list(combat_events)
            events.extend(_compile_events(
                intent.get("events"), start, end, scene, scene_id, present, world,
                scene_states, shot_no, prop_defs,
            ))
            events.sort(key=lambda item: item.get("frame", 0))
            for item in sfx_out:
                name = str(item.get("file") or "")
                if name and _copy_library_wav(library, dest, name, warnings, copied_sfx):
                    extra_audio.append({
                        "file": f"pixel_library/sfx/{name}",
                        "start_ms": round((start + int(item.get("offset", 0))) * 1000 / FPS),
                        "volume": float(item.get("volume", 0.85)),
                    })
            compiled_shots.append({
                "id": f"S{shot_no:03}", "start_frame": start, "end_frame": end,
                "scene_id": scene_id, "scene_state": start_state, "camera": camera,
                "actors": compiled_actors, "props": shot_props, "events": events,
            })
            last_scene = scene_id
            continue

        tracks_by_actor = {}
        finals = {}
        directive_events = []
        for actor, origin, goal in zip(raw_actors, origins, dests):
            character = characters[actor["id"]]
            divisor = _actor_scale(actor, shot_no)
            directed = _directive_motion(actor, intent, origin, start, end, character)
            if directed:
                tracks, extra = directed
                directive_events.extend(extra)
                final = list(tracks[-1]["to"]) if tracks else list(origin)
            else:
                tracks, final = _compile_tracks(
                    actor, origin, goal, start, end, character, warnings, shot_no, divisor, scene,
                )
            actor_heights[actor["id"]] = (character.get("height_px") or 0) // divisor
            tracks_by_actor[actor["id"]] = tracks
            finals[actor["id"]] = final
            actor_starts[actor["id"]] = list(origin)
        tracks_by_actor = _clamp_actor_tracks(tracks_by_actor, warnings)
        if intent.get("narrative_role") or intent.get("smooth_actions"):
            smoother = _director_modules()["smooth"]
            for actor_id, tracks in list(tracks_by_actor.items()):
                actions = _character_actions(characters[actor_id])
                tracks_by_actor[actor_id] = smoother(tracks, set(actions) if isinstance(actions, dict) else set())
        for actor, origin, goal in zip(raw_actors, origins, dests):
            tracks = tracks_by_actor.get(actor["id"]) or []
            final = list(tracks[-1]["to"]) if tracks else list(finals[actor["id"]])
            compiled_actors.append({"id": actor["id"], "tracks": tracks})
            actor_ends[actor["id"]] = list(final)
            last_pos[actor["id"]] = list(final)

        present = {actor["id"] for actor in raw_actors}
        shot_props = _visible_props(world, scene_id, present, shot_no)
        props_at = {}
        for item in shot_props:
            if "at" in item:
                props_at[item["id"]] = item["at"]
            elif item.get("holder") in actor_starts:
                props_at[item["id"]] = actor_starts[item["holder"]]
        camera = _compile_camera(intent, actor_starts, actor_ends, props_at, scene, actor_heights)
        start_state = dict(scene_states.setdefault(scene_id, _default_scene_state(scene)))
        events = _compile_events(
            intent.get("events"), start, end, scene, scene_id, present, world,
            scene_states, shot_no, prop_defs,
        )
        events.extend(directive_events)
        events.sort(key=lambda item: item.get("frame", 0))
        _commit_vehicle_directive(world, directive_events, scene_id)
        compiled_shots.append({
            "id": f"S{shot_no:03}", "start_frame": start, "end_frame": end,
            "scene_id": scene_id, "scene_state": start_state, "camera": camera,
            "actors": compiled_actors, "props": shot_props, "events": events,
        })
        last_scene = scene_id

    foley = compile_foley(shots, spans, total_frames, FPS, media_root)
    if foley is not None:
        audio.append(foley)
    audio.extend(extra_audio)
    chapter_end_frame = None
    for raw, compiled in zip(shots, compiled_shots):
        intent = raw.get("pixel") if isinstance(raw.get("pixel"), dict) else {}
        compiled["is_credits"] = bool(intent.get("is_credits") or raw.get("is_credits"))
        compiled["chapter_end"] = _shot_marks_chapter_end(compiled, intent, raw)
        if compiled["chapter_end"] and chapter_end_frame is None:
            chapter_end_frame = compiled.get("end_frame")
    _stamp_director(compiled_shots, shots, mode)
    captions = _filter_captions_for_mode(_annotate_caption_kinds(captions, shots), mode)
    if not uses_wasteland_profile:
        _apply_manifest_era_gate(doc, library, mode)
    stage = {
        "renderer": "godot_pixel", "schema_version": 2, "fps": FPS,
        "total_frames": total_frames,
        "library": "pixel_library",
        "output_mode": mode,
        "chapter_end_frame": chapter_end_frame,
        "cast": cast_out, "props": props_out,
        "shots": compiled_shots,
        "audio_tracks": audio,
        "captions": captions,
        "warnings": warnings,
    }
    if uses_wasteland_profile:
        stage["asset_profile"] = doc["asset_profile"]
        stage["theme_id"] = _era_theme_id(doc)
    return stage
