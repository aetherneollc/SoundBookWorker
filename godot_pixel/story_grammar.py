#!/usr/bin/env python3
"""Story grammar compiler: converts high-level story beats into validated Godot v2 stages."""

from __future__ import annotations

import json
import math
import shutil
from pathlib import Path
from PIL import Image

from combat_choreo import compile_combat_beat
from render_pixel_story import FPS, apply_era_gate, caption_is_developer_note, validate_stage_v2
from spatial_solver import (
    build_vehicle_enter_tracks,
    build_vehicle_exit_tracks,
    clamp_tracks_against_obstacles,
    insert_action_transitions,
    pose_at_frame,
)
from world_state import WorldState, validate_transition

ROOT = Path(__file__).resolve().parent
LIBRARY = ROOT / "library"
THEMES_DIR = ROOT / "themes"

SHOT_TYPES = {
    "establish_wide",
    "establish_grand",
    "iso_vista",
    "dramatic_tableau",
    "standoff_dialogue",
    "closeup_focus",
    "front_approach",
    "over_shoulder_back",
    "actor_fpv",
    "side_scroll_combat",
    "melee_clash",
    "fpv_drive",
    "moto_fpv",
    "moto_chase",
    "closeup_plate",
}
NARRATIVE_ROLES = {
    "establish_space",
    "reveal_threat",
    "tension_probe",
    "action_exchange",
    "reaction_closeup",
    "vehicle_transition",
    "route_progress",
    "aftermath_payoff",
    "credits",
}
ACTION_SHOTS = {"side_scroll_combat", "melee_clash"}
SETUP_SHOTS = {"establish_wide", "establish_grand", "iso_vista", "dramatic_tableau", "standoff_dialogue", "over_shoulder_back", "actor_fpv", "front_approach"}
DRIVE_SHOTS = {"fpv_drive", "moto_fpv", "moto_chase"}
CAPTION_KINDS = {"dialogue", "narration", "demo_note", "debug"}
CHAPTER_END_MARKERS = ("章完", "完结", "chapter end")
_FILLER_ACTIONS = {"idle", "walk"}
_TRACK_ACTION_ALIAS = {
    "vehicle_mount": "sit",
    "headlights_on": "idle",
    "arrive": "idle",
    "door_close": "idle",
}
_STAGE_EVENT_OPS = {
    "prop_give", "prop_take", "prop_place", "prop_state",
    "vehicle_mount", "vehicle_dismount", "scene_state", "effect", "card",
}


def resolve_output_mode(story_spec: dict, mode: str | None = None) -> str:
    chosen = mode if mode is not None else story_spec.get("output_mode", "production")
    if chosen not in {"production", "demo", "debug"}:
        raise ValueError(f"output_mode must be production, demo, or debug, got {chosen!r}")
    return chosen


def strict_chapter_end_enabled(story_spec: dict, mode: str) -> bool:
    if "strict_chapter_end" in story_spec:
        return bool(story_spec["strict_chapter_end"])
    return mode == "production"


def caption_kind_of(value) -> str:
    if value in CAPTION_KINDS:
        return value
    return "narration"


def beat_marks_chapter_end(beat: dict) -> bool:
    if beat.get("chapter_end") is True:
        return True
    card = beat.get("card") if isinstance(beat.get("card"), dict) else {}
    blob = f"{card.get('title', '')}\n{card.get('text', '')}".lower()
    return any(marker in blob for marker in CHAPTER_END_MARKERS)


def load_theme(theme_id: str) -> dict:
    path = THEMES_DIR / theme_id / "theme.json"
    if not path.is_file():
        raise FileNotFoundError(f"Unknown theme: {theme_id}")
    return json.loads(path.read_text(encoding="utf-8"))


def _beat_actions(beat: dict) -> list[str]:
    actions: list[str] = []
    for actor in beat.get("actors") or []:
        if not isinstance(actor, dict):
            continue
        segments = actor.get("segments")
        if isinstance(segments, list) and segments:
            for segment in segments:
                if isinstance(segment, dict):
                    actions.append(str(segment.get("action") or "idle"))
            continue
        if actor.get("vehicle_enter") or actor.get("vehicle_exit"):
            actions.append("vehicle")
            continue
        actions.append(str(actor.get("action") or "idle"))
    if isinstance(beat.get("vehicle_enter"), dict) or isinstance(beat.get("vehicle_exit"), dict):
        actions.append("vehicle")
    return actions


def _beat_has_dialogue(beat: dict) -> bool:
    if str(beat.get("caption") or "").strip() or beat.get("dialogue"):
        return True
    card = beat.get("card") if isinstance(beat.get("card"), dict) else {}
    return bool(str(card.get("text") or "").strip() or str(card.get("title") or "").strip())


def _beat_has_state_change(beat: dict) -> bool:
    if beat.get("closeup_plate") or beat.get("vehicle_enter") or beat.get("vehicle_exit"):
        return True
    if beat.get("scene_state"):
        return True
    for prop in beat.get("props") or []:
        if isinstance(prop, dict) and prop.get("state") not in (None, "", "default"):
            return True
    for actor in beat.get("actors") or []:
        if isinstance(actor, dict) and actor.get("injury") not in (None, "", "healthy"):
            return True
    return False


def _is_filler_beat(beat: dict) -> bool:
    """Idle or walk with no dialogue, event, state change, or intentional hold."""
    if beat.get("intentional_hold") is True or beat.get("is_credits"):
        return False
    actions = _beat_actions(beat)
    if not actions or any(action not in _FILLER_ACTIONS for action in actions):
        return False
    if _beat_has_dialogue(beat) or beat.get("events") or beat.get("attacks") or _beat_has_state_change(beat):
        return False
    return True


def enforce_pacing_rules(
    beats: list[dict],
    *,
    strict_chapter_end: bool = False,
    strict_director: bool = False,
    allow_cold_open: bool = False,
) -> list[str]:
    """Validate and return any pacing rule violations."""
    issues: list[str] = []
    if not beats:
        return ["story has no beats"]

    consec = 1
    prev_type = None
    saw_stillness_before_combat = False
    seen_chapter_end = False

    for idx, beat in enumerate(beats):
        if seen_chapter_end and strict_chapter_end and not beat.get("is_credits"):
            issues.append(
                f"beat {idx}: narrative beat follows chapter_end; only an is_credits beat may follow"
            )
        if beat_marks_chapter_end(beat):
            seen_chapter_end = True
        role = beat.get("narrative_role")
        if role is not None and role not in NARRATIVE_ROLES:
            issues.append(f"beat {idx}: unknown narrative_role {role!r}")
        if strict_director and _is_filler_beat(beat):
            issues.append(
                f"beat {idx}: filler idle/walk beat has no dialogue, event, or state change; set intentional_hold"
            )
        st = beat.get("shot_type")
        if st not in SHOT_TYPES:
            issues.append(f"beat {idx}: unknown shot_type {st!r}")
            continue
        dur = float(beat.get("duration_s", 3.0))
        action_limit = 8.0 if beat.get("narrative_role") else 4.0
        if st in ACTION_SHOTS and not (1.0 <= dur <= action_limit):
            issues.append(f"beat {idx} ({st}): action duration {dur}s must be 1.0–{action_limit:g}s")
        if st in ("establish_wide", "establish_grand", "iso_vista", "standoff_dialogue") and not (3.5 <= dur <= 8.0):
            issues.append(f"beat {idx} ({st}): lyrical/establish duration {dur}s must be 3.5–8.0s")
        if st == "dramatic_tableau" and not (2.0 <= dur <= 8.0):
            issues.append(f"beat {idx} ({st}): still picture duration {dur}s must be 2.0–8.0s")
        if st == prev_type:
            consec += 1
            if consec >= 3:
                issues.append(f"beat {idx}: {st} repeated 3+ times consecutively")
        else:
            consec = 1
            prev_type = st

        if st in SETUP_SHOTS:
            saw_stillness_before_combat = True
        if st in ACTION_SHOTS and not saw_stillness_before_combat and not allow_cold_open:
            issues.append(f"beat {idx}: combat beat requires a preceding establish/standoff stillness beat")

    return issues


def _scene_info(scene_id: str) -> tuple[int, int, int]:
    meta_path = LIBRARY / "scenes" / scene_id / "scene.json"
    if meta_path.is_file():
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        sz = data.get("size", [320, 320])
        lanes = data.get("lanes", {})
        ground_y = int(lanes.get("near", 296))
        return int(sz[0]), int(sz[1]), ground_y
    return 320, 320, 296


def _camera_for_shot(
    shot_type: str,
    scene_w: int,
    scene_h: int,
    focus_x: int,
    focus_actor: str | None,
    focus_y: int = 296,
    beat: dict | None = None,
) -> dict:
    # Landscape 320x180 (primary output); portrait key retained only for schema_version 2 validator
    zoom = 2 if shot_type in ("closeup_focus", "closeup_plate") else 1
    l_win_w, l_win_h = 320 // zoom, 180 // zoom
    p_win_w, p_win_h = 180 // zoom, 320 // zoom

    lx = max(0, min(scene_w - l_win_w, focus_x - l_win_w // 2))
    ly = max(0, min(scene_h - l_win_h, (scene_h - 180) if zoom == 1 else (focus_y - 68)))

    px = max(0, min(scene_w - p_win_w, focus_x - p_win_w // 2))
    py = max(0, min(scene_h - p_win_h, 0 if zoom == 1 else 120))

    land = {"zoom": zoom, "x": lx, "y": ly}
    port = {"zoom": zoom, "x": px, "y": py}
    b = beat or {}
    if shot_type in ("iso_vista", "dramatic_tableau") and zoom == 1:
        # A frame taken off the scene: the picture is scaled to fill the frame, and the window
        # it shows is the whole map (a city in one frame) or one part of it (a still picture
        # of one place). A window on a 640x360 map could only ever show half the city, so
        # the map is scaled down until all of it fits.
        land["fit"] = True
        land["zoom"] = 1
        land["x"] = 0
        land["y"] = 0
        centre = b.get("fit_pan", [scene_w // 2, scene_h // 2])
        land["fit_pan"] = [int(centre[0]), int(centre[1])]
        land["pan_from"] = land["fit_pan"]
        land["pan_to"] = land["fit_pan"]
        land["fit_zoom"] = float(b.get("fit_zoom", 1.0))
        land["fit_zoom_to"] = float(b.get("fit_zoom_to", 1.18))
    elif b.get("pan_to") is not None and zoom == 1:
        pf = b.get("pan_from", [lx, ly])
        land["x"] = max(0, min(scene_w - l_win_w, int(pf[0])))
        land["y"] = max(0, min(scene_h - l_win_h, int(pf[1])))
        land["pan_from"] = [land["x"], land["y"]]
        land["pan_to"] = [max(0, min(scene_w - l_win_w, int(b["pan_to"][0]))), max(0, min(scene_h - l_win_h, int(b["pan_to"][1])))]
    elif shot_type == "establish_grand" and scene_w > 320 and zoom == 1:
        y1 = max(0, scene_h - l_win_h)
        land["x"] = 0
        land["y"] = ly
        land["pan_from"] = [0, ly]
        land["pan_to"] = [scene_w - l_win_w, y1]
    elif focus_actor and shot_type in ("side_scroll_combat", "closeup_focus"):
        land["follow"] = focus_actor
        port["follow"] = focus_actor
    return {"landscape": land, "portrait": port}


def _build_actor_tracks(
    x0: int,
    y: int,
    direction: int,
    action: str,
    start_f: int,
    end_f: int,
    dir_name: str,
    char_meta: dict,
    scene_w: int,
    y_to: int | None = None,
    scale: int | None = None,
) -> tuple[list[dict], int]:
    """Build stride-compliant track(s); splits into idle + move if full-beat distance exceeds scene width."""
    y1 = int(y_to) if y_to is not None else int(y)
    if action not in ("walk", "run", "ride"):
        tr = {
            "start_frame": start_f, "end_frame": end_f, "action": action,
            "dir": dir_name, "facing": direction, "from": [x0, y], "to": [x0, y],
        }
        if scale in (1, 2):
            tr["scale"] = scale
        return [tr], x0
    spec = char_meta["actions"].get(action, {})
    stride = float(spec.get("stride_px", 5))
    fps = float(spec.get("fps", 8))
    frames = end_f - start_f
    px_per_frame = (stride * fps) / FPS
    dist = round(px_per_frame * frames)
    dy = y1 - y
    dx = max(0, round(math.sqrt(max(0.0, float(dist * dist - dy * dy))))) if abs(dy) <= dist else dist
    max_span = scene_w - 56
    if dist <= max_span:
        start_x = int(x0)
        x1 = start_x + direction * dx
        if x1 > scene_w - 28:
            start_x = max(28, scene_w - 28 - dx)
            x1 = start_x + dx
        elif x1 < 28:
            start_x = min(scene_w - 28, 28 + dx)
            x1 = start_x - dx
        tr = {
            "start_frame": start_f, "end_frame": end_f, "action": action,
            "dir": dir_name, "facing": direction, "from": [start_x, y], "to": [x1, y1],
        }
        if scale in (1, 2):
            tr["scale"] = scale
        return [tr], (start_x + x1) // 2

    # Split into brief idle pause + full-width move so stride check passes cleanly
    move_frames = max(12, int(max_span / max(0.1, px_per_frame)))
    move_dist = round(px_per_frame * move_frames)
    dx_m = max(0, round(math.sqrt(max(0.0, float(move_dist * move_dist - dy * dy))))) if abs(dy) <= move_dist else move_dist
    idle_end = end_f - move_frames
    start_x = 28 if direction > 0 else scene_w - 28
    x1 = start_x + direction * dx_m
    tracks = []
    if idle_end > start_f:
        t0 = {
            "start_frame": start_f, "end_frame": idle_end, "action": "idle",
            "dir": dir_name, "facing": direction, "from": [start_x, y], "to": [start_x, y],
        }
        if scale in (1, 2):
            t0["scale"] = scale
        tracks.append(t0)
    t1 = {
        "start_frame": idle_end, "end_frame": end_f, "action": action,
        "dir": dir_name, "facing": direction, "from": [start_x, y], "to": [x1, y1],
    }
    if scale in (1, 2):
        t1["scale"] = scale
    tracks.append(t1)
    return tracks, (start_x + x1) // 2


def _loco_rate(char_meta: dict, action: str) -> float:
    actions = char_meta.get("actions") if isinstance(char_meta.get("actions"), dict) else {}
    spec = actions.get(action) if isinstance(actions.get(action), dict) else {}
    stride = float(spec.get("stride_px", 5) or 5)
    fps = float(spec.get("fps", 8) or 8)
    return (stride * fps) / FPS if stride > 0 and fps > 0 else 0.0


def _rebalance_loco_tracks(tracks: list[dict], char_meta: dict) -> list[dict]:
    """Keep the solver's steps, but don't leave a walk holding leftover frames."""
    balanced = [dict(track) for track in tracks]
    index = 0
    while index < len(balanced):
        track = balanced[index]
        action = str(track.get("action") or "")
        if action not in {"walk", "run", "ride"}:
            index += 1
            continue
        frames = int(track["end_frame"]) - int(track["start_frame"])
        origin, dest = track.get("from") or [0, 0], track.get("to") or [0, 0]
        distance = math.hypot(int(dest[0]) - int(origin[0]), int(dest[1]) - int(origin[1]))
        rate = _loco_rate(char_meta, action)
        if distance <= 2 or rate <= 0 or frames <= 1:
            index += 1
            continue
        legal = [
            cand for cand in range(1, frames + 1)
            if abs(distance - rate * cand) <= rate * cand * 0.25
        ]
        if not legal or frames in legal:
            index += 1
            continue
        target = min(legal, key=lambda cand: (abs(cand - distance / rate), cand))
        spare = frames - target
        if spare <= 0:
            index += 1
            continue
        if index > 0 and str(balanced[index - 1].get("action") or "") not in {"walk", "run", "ride"}:
            balanced[index - 1]["end_frame"] = int(balanced[index - 1]["end_frame"]) + spare
            track["start_frame"] = int(track["start_frame"]) + spare
        elif index + 1 < len(balanced) and str(balanced[index + 1].get("action") or "") not in {"walk", "run", "ride"}:
            track["end_frame"] = int(track["end_frame"]) - spare
            balanced[index + 1]["start_frame"] = int(balanced[index + 1]["start_frame"]) - spare
        else:
            track["end_frame"] = int(track["end_frame"]) - spare
            held = dict(track)
            held["start_frame"] = track["end_frame"]
            held["end_frame"] = held["start_frame"] + spare
            held["action"] = "idle"
            held["from"] = [int(dest[0]), int(dest[1])]
            held["to"] = [int(dest[0]), int(dest[1])]
            balanced.insert(index + 1, held)
        index += 1
    return balanced


def _legalize_tracks(tracks: list[dict]) -> list[dict]:
    legal = []
    for track in tracks:
        item = dict(track)
        action = str(item.get("action") or "idle")
        if action not in _STAGE_SAFE_ACTIONS:
            item["action"] = _TRACK_ACTION_ALIAS.get(action, "idle")
        legal.append(item)
    return legal


_STAGE_SAFE_ACTIONS = {
    "idle", "walk", "reach", "use", "react", "sit",
    "talk", "phone", "drink", "wave", "sad", "run", "ride",
    "aim", "shoot", "aim_rifle", "shoot_rifle", "slash", "hit", "die", "crouch",
    "alert_idle", "look_around", "turn_side", "walk_start", "walk_stop", "run_stop",
    "crouch_cover", "gesture_point", "nod", "pickup_low", "door_open", "car_enter",
    "car_exit", "draw_weapon", "reload", "probe_step", "parry", "dodge_back",
    "slash_heavy", "stagger",
}


def _segment_tracks(
    segments: list,
    x0: int,
    y0: int,
    facing: int,
    start_f: int,
    end_f: int,
    dir_name: str,
    scale: int | None,
) -> list[dict]:
    usable = [segment for segment in segments if isinstance(segment, dict)]
    if not usable:
        return []
    span = max(len(usable), end_f - start_f)
    weights = [max(0.001, float(segment.get("portion", 1) or 1)) for segment in usable]
    total = sum(weights)
    frames = [max(1, int(round(span * weight / total))) for weight in weights]
    while sum(frames) > span:
        index = max(range(len(frames)), key=lambda item: frames[item])
        if frames[index] == 1:
            break
        frames[index] -= 1
    while sum(frames) < span:
        frames[-1] += 1
    cursor = start_f
    tracks = []
    for segment, length in zip(usable, frames):
        action = str(segment.get("action") or "idle")
        seg_facing = int(segment.get("facing", facing))
        end = cursor + length
        track = {
            "start_frame": cursor,
            "end_frame": end,
            "action": action,
            "dir": segment.get("dir", dir_name),
            "facing": -1 if seg_facing < 0 else 1,
            "from": [int(x0), int(y0)],
            "to": [int(x0), int(y0)],
        }
        if scale in (1, 2):
            track["scale"] = scale
        tracks.append(track)
        cursor = end
    if tracks:
        tracks[-1]["end_frame"] = end_f
    return tracks


def _vehicle_directive(beat: dict, actor: dict) -> tuple[str, dict] | None:
    actor_id = actor.get("id")
    for kind, key in (("enter", "vehicle_enter"), ("exit", "vehicle_exit")):
        raw = beat.get(key)
        if isinstance(raw, dict) and raw.get("actor_id", actor_id) == actor_id:
            return kind, raw
        own = actor.get(key)
        if own is True:
            return kind, {}
        if isinstance(own, dict):
            return kind, own
    return None


def _load_vehicle_pack(prop_id: str) -> dict | None:
    """Side-vehicle prop pack. Anchors are cell-space; the solver projects them."""
    if not prop_id:
        return None
    path = LIBRARY / "props" / prop_id / "prop.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not (data.get("foot") and data.get("stand_point") and data.get("seat")):
        return None
    return data


def _vehicle_bundle_for(
    kind: str,
    directive: dict,
    actor: dict,
    start_f: int,
    end_f: int,
    ground_y: int,
    char_meta: dict,
) -> dict:
    actor_x = int(directive.get("actor_x", actor.get("x", 48)))
    vehicle_x = int(directive.get("vehicle_x", actor_x + 90))
    door_x = int(directive.get("door_x", vehicle_x - 36))
    y = int(directive.get("ground_y", actor.get("y", ground_y)))
    slot = str(directive.get("vehicle_prop_id") or directive.get("prop_id") or directive.get("vehicle_id") or "vehicle")
    asset_id = str(directive.get("asset_id") or directive.get("prop_asset") or "")
    pack = _load_vehicle_pack(asset_id)
    builder = build_vehicle_enter_tracks if kind == "enter" else build_vehicle_exit_tracks
    bundle = builder(actor_x, y, vehicle_x, door_x, start_f, end_f, slot, actor["id"], char_meta, pack)
    vehicle_id = str(directive.get("vehicle_id") or slot)
    raw_tracks = bundle.get("tracks") or []
    legal_tracks = _legalize_tracks(raw_tracks)
    balanced_tracks = _rebalance_loco_tracks(legal_tracks, char_meta)
    # Re-sync vehicle event frames if _rebalance_loco_tracks shifted any step start_frame.
    orig_starts: dict[int, int] = {
        int(orig["start_frame"]): int(bal["start_frame"])
        for orig, bal in zip(raw_tracks, balanced_tracks)
        if orig.get("start_frame") is not None and bal.get("start_frame") is not None
    }
    events = []
    for event in bundle.get("events") or []:
        item = dict(event)
        if isinstance(item.get("frame"), int) and item["frame"] in orig_starts:
            item["frame"] = orig_starts[item["frame"]]
        item["actor"] = actor["id"]
        item["prop"] = slot
        item["vehicle_id"] = vehicle_id
        if kind == "enter" and item.get("kind") == "car_enter":
            item["seat_id"] = directive.get("seat_id") or "driver_left"
        events.append(item)
    return {
        "tracks": balanced_tracks,
        "events": events,
        "slot": slot,
        "vehicle_id": vehicle_id,
        "x": vehicle_x,
        "y": y,
    }


def _smooth_tracks(tracks: list[dict], char_meta: dict, enabled: bool) -> list[dict]:
    if not enabled or len(tracks) < 2:
        return tracks
    actions = char_meta.get("actions") if isinstance(char_meta.get("actions"), dict) else {}
    return insert_action_transitions(tracks, set(actions))


def _pairs_who_swap_sides(actors_out: list[dict], start_f: int, end_f: int) -> list[list[str]]:
    """Which two people changed sides while the shot was on.

    The picture checker reads a change of sides as a mistake, so a shot in which two people pass
    each other has to say so. The order is read the way the checker reads it: at every moment of
    the shot, whoever is further left.
    """
    pairs: list[list[str]] = []
    roles = [actor for actor in actors_out if actor.get("tracks")]
    for index, first in enumerate(roles):
        for second in roles[index + 1:]:
            left = None
            swapped = False
            for frame in range(start_f, end_f + 1, 4):
                one = pose_at_frame(first["tracks"], frame)
                two = pose_at_frame(second["tracks"], frame)
                if one is None or two is None or one[0] == two[0]:
                    continue
                moment = first["id"] if one[0] < two[0] else second["id"]
                if left is None:
                    left = moment
                elif moment != left:
                    swapped = True
                    break
            if swapped:
                pairs.append([first["id"], second["id"]])
    return pairs


def _stage_events(events: list[dict], start_f: int, end_f: int) -> list[dict]:
    legal = []
    for event in events:
        if not isinstance(event, dict):
            continue
        if event.get("op") not in _STAGE_EVENT_OPS:
            continue
        frame = event.get("frame")
        if not isinstance(frame, int) or frame < start_f or frame >= end_f:
            continue
        legal.append(event)
    legal.sort(key=lambda item: item["frame"])
    return legal


def _actor_pose(tracks: list[dict], at: str) -> tuple[int, int, int]:
    if not tracks:
        return 0, 0, 1
    track = tracks[-1] if at == "end" else tracks[0]
    point = track.get("to") if at == "end" else track.get("from")
    if not isinstance(point, (list, tuple)) or len(point) < 2:
        point = track.get("from") or [0, 0]
    facing = track.get("facing", 1)
    try:
        face = -1 if int(facing) < 0 else 1
    except (TypeError, ValueError):
        face = 1
    return int(point[0]), int(point[1]), face


def _world_spec(
    beat: dict,
    shot: dict,
    scene_id: str,
    mode: str,
    char_ids: dict[str, str],
    events: list[dict],
) -> dict:
    holders = {}
    for prop in shot.get("props") or []:
        if isinstance(prop, dict) and prop.get("holder") and prop.get("id"):
            holders.setdefault(prop["holder"], prop["id"])
    actors = []
    for actor in shot.get("actors") or []:
        if not isinstance(actor, dict) or not actor.get("id"):
            continue
        tracks = actor.get("tracks") or []
        x, y, facing = _actor_pose(tracks, "start")
        raw = {
            "id": actor["id"],
            "actor_id": actor["id"],
            "char_id": char_ids.get(actor["id"], ""),
            "location_id": scene_id,
            "x": x,
            "y": y,
            "facing": facing,
            "tracks": tracks,
        }
        injury = (actor.get("metadata") or {}).get("injury") or beat.get("injury")
        authored = next((item for item in beat.get("actors") or [] if isinstance(item, dict) and item.get("id") == actor["id"]), {})
        if authored.get("injury"):
            injury = authored["injury"]
        if injury:
            raw["injury"] = injury
        if actor["id"] in holders:
            raw["held_prop"] = holders[actor["id"]]
        elif "held_prop" in authored:
            raw["held_prop"] = authored.get("held_prop")
        actors.append(raw)
    vehicles = []
    for raw_vehicle in beat.get("vehicles") or []:
        if isinstance(raw_vehicle, dict):
            vehicles.append(dict(raw_vehicle))
    for key in ("vehicle_enter", "vehicle_exit"):
        directive = beat.get(key)
        if not isinstance(directive, dict):
            continue
        slot = str(directive.get("vehicle_prop_id") or directive.get("prop_id") or directive.get("vehicle_id") or "")
        if not slot:
            continue
        vehicles.append({
            "vehicle_id": str(directive.get("vehicle_id") or slot),
            "prop_id": str(directive.get("asset_id") or directive.get("prop_asset") or slot),
            "location_id": scene_id,
            "x": int(directive.get("vehicle_x", 0)),
            "y": int(directive.get("ground_y", 0)),
            "facing": int(directive.get("facing", 1)),
        })
    props = []
    for prop in shot.get("props") or []:
        if not isinstance(prop, dict) or not prop.get("id"):
            continue
        props.append({
            "instance_id": prop["id"],
            "prop_id": prop.get("prop_id") or prop["id"],
            "location_id": scene_id,
            "state": prop.get("state", "default"),
            "owner_actor": prop.get("holder"),
            "at": prop.get("at"),
        })
    return {
        "location_id": scene_id,
        "shot_type": beat.get("shot_type") or "",
        "end_frame": shot.get("end_frame"),
        "output_mode": mode,
        "transition_reason": beat.get("transition_reason") or "",
        "actors": actors,
        "vehicles": vehicles,
        "props": props,
        "events": events,
        "driver_id": beat.get("driver_id"),
        "vehicle_id": beat.get("vehicle_id"),
    }


def compile_story(story_spec: dict, target_dir: Path, mode: str | None = None) -> Path:
    theme = load_theme(story_spec["theme_id"])
    mode = resolve_output_mode(story_spec, mode)
    beats = list(story_spec["beats"])
    strict_director = bool(story_spec.get("strict_director"))
    pacing_issues = enforce_pacing_rules(
        beats,
        strict_chapter_end=strict_chapter_end_enabled(story_spec, mode),
        strict_director=strict_director,
        allow_cold_open=bool(story_spec.get("allow_cold_open")),
    )
    if pacing_issues:
        raise ValueError("Pacing rule violations:\n- " + "\n- ".join(pacing_issues))
    apply_era_gate(story_spec, story_spec.get("theme_id"), LIBRARY, mode)

    # Append automatic 3-second closing credits beat if not suppressed
    if story_spec.get("include_credits", True):
        credits_scene = theme["scenes"][0]
        beats = list(beats) + [{
            "shot_type": "establish_wide",
            "duration_s": 3.5,
            "scene_id": credits_scene,
            "actors": [],
            "props": [],
            "is_credits": True,
            "narrative_role": "credits",
            "caption_kind": "narration",
            "card": {
                "kind": "title",
                "title": "片尾署名 · Credits",
                "text": "角色图素: Universal LPC (OGA-BY 3.0 / CC-BY-SA 3.0)\n像素字体: Fusion Pixel Font by TakWolf (OFL-1.1)",
                "frames": 76,
            },
            "caption": "感谢观看 · 开源素材署名见片尾与 credits.txt。",
        }]

    target_dir.mkdir(parents=True, exist_ok=True)
    lib_dir = target_dir / "pixel_library"
    if lib_dir.exists():
        shutil.rmtree(lib_dir)
    (lib_dir / "fonts").mkdir(parents=True, exist_ok=True)
    for sub in ("scenes", "characters", "props"):
        (lib_dir / sub).mkdir(parents=True, exist_ok=True)
    shutil.copyfile(LIBRARY / "fonts" / "default.ttf", lib_dir / "fonts" / "default.ttf")

    used_scenes: set[str] = set()
    used_chars: set[str] = set()
    used_props: set[str] = set()
    used_closeups: set[str] = set()
    used_sfx: set[str] = set()
    synth_fpv_scenes: dict[str, dict] = {}

    char_cache: dict[str, dict] = {}
    for cid in theme["characters"]:
        cjson = json.loads((LIBRARY / "characters" / cid / "character.json").read_text(encoding="utf-8"))
        char_cache[cid] = cjson

    shots: list[dict] = []
    captions: list[dict] = []
    audio_tracks: list[dict] = []
    chapter_end_frame = None
    caption_policy = story_spec.get("demo_caption_policy", "drop")

    world = WorldState()
    cursor = 0
    for idx, beat in enumerate(beats):
        dur_frames = max(24, int(round(float(beat["duration_s"]) * FPS)))
        start_f = cursor
        end_f = cursor + dur_frames
        cursor = end_f

        st = beat["shot_type"]
        scene_id = beat.get("scene_id", theme["scenes"][0])
        if st in DRIVE_SHOTS:
            default_mode = "car_fpv" if st == "fpv_drive" else st
            default_vid = "jdm_coupe" if st == "fpv_drive" else "sport_moto"
            fpv_cfg = {
                "horizon": 62,
                "speed": 8.5,
                "cockpit": st != "moto_chase",
                "mode": default_mode,
                "vehicle_id": default_vid,
                "road_env": "urban_night",
                "theme": theme["theme_id"],
            }
            if isinstance(beat.get("drive_fpv"), dict):
                fpv_cfg.update(beat["drive_fpv"])
            scene_id = beat.get("scene_id") or f"drive_fpv_{idx:02d}_{fpv_cfg['vehicle_id']}"
            synth_fpv_scenes[scene_id] = fpv_cfg
            used_scenes.add(scene_id)
            scene_w, scene_h, ground_y = 320, 320, 296
        else:
            used_scenes.add(scene_id)
            scene_w, scene_h, ground_y = _scene_info(scene_id)

        actors_out: list[dict] = []
        props_out: list[dict] = []
        events_out: list[dict] = []
        vehicle_events: list[dict] = []
        vehicle_locked: set[str] = set()
        char_ids = {
            actor["id"]: actor["char_id"]
            for actor in beat.get("actors") or []
            if isinstance(actor, dict) and actor.get("id") and actor.get("char_id")
        }

        if st in DRIVE_SHOTS:
            cam = {"landscape": {"zoom": 1, "x": 0, "y": 120}, "portrait": {"zoom": 1, "x": 70, "y": 0}}
        elif beat.get("attacks"):
            beat_copy = dict(beat)
            fixed_actors = []
            for a in beat.get("actors", []):
                used_chars.add(a["char_id"])
                aa = dict(a)
                aa["y"] = int(a.get("y", ground_y))
                fixed_actors.append(aa)
            beat_copy["actors"] = fixed_actors
            fixed_props = []
            for p in beat.get("props", []):
                used_props.add(p["prop_id"])
                pp = dict(p)
                if not pp.get("holder") and pp.get("at"):
                    pp["at"] = [int(pp["at"][0]), int(ground_y)]
                fixed_props.append(pp)
            beat_copy["props"] = fixed_props
            actors_out, props_out, events_out, expanded_sfx = compile_combat_beat(beat_copy, start_f, end_f, char_cache)
            focus_x = int(fixed_actors[0].get("x", scene_w // 2)) if fixed_actors else scene_w // 2
            focus_actor = fixed_actors[0].get("id") if fixed_actors else None
            cam = _camera_for_shot(st, scene_w, scene_h, focus_x, focus_actor, ground_y, beat)
            for sfx_item in expanded_sfx:
                wav = sfx_item["file"]
                used_sfx.add(wav)
                audio_tracks.append({
                    "file": f"pixel_library/sfx/{wav}",
                    "start_ms": round((start_f + int(sfx_item.get("offset", 0))) * 1000 / FPS),
                    "volume": float(sfx_item.get("volume", 0.85)),
                })
        else:
            actor_specs = beat.get("actors", [])
            focus_x = scene_w // 2
            focus_actor = None
            for a_idx, a in enumerate(actor_specs):
                aid = a["id"]
                cid = a["char_id"]
                used_chars.add(cid)
                char_ids[aid] = cid
                prev_actor = world.actors.get(aid)
                same_place = prev_actor is not None and prev_actor.location_id == scene_id
                if a.get("x") is None and same_place:
                    x0 = int(prev_actor.x)
                    y0 = int(prev_actor.y)
                    facing = int(prev_actor.facing if a.get("facing") is None else a.get("facing"))
                else:
                    x0 = int(a.get("x", 110 + a_idx * 120))
                    y0 = int(a.get("y", ground_y))
                    facing = int(a.get("facing", 1 if a_idx == 0 else -1))
                y_to = int(a["y_to"]) if a.get("y_to") is not None else None
                scale_v = int(a["scale"]) if a.get("scale") in (1, 2) else None
                directive = _vehicle_directive(beat, a)
                if directive:
                    kind, payload = directive
                    bundle = _vehicle_bundle_for(kind, payload, a, start_f, end_f, ground_y, char_cache[cid])
                    tracks_list = bundle["tracks"]
                    vehicle_events.extend(bundle["events"])
                    vehicle_locked.add(aid)
                    mid_x = bundle["x"]
                elif isinstance(a.get("segments"), list) and a["segments"]:
                    tracks_list = _segment_tracks(
                        a["segments"], x0, y0, facing, start_f, end_f, a.get("dir", "side"), scale_v,
                    )
                    mid_x = x0
                else:
                    act = a.get("action", "idle")
                    tracks_list, mid_x = _build_actor_tracks(
                        x0, y0, facing, act, start_f, end_f, a.get("dir", "side"), char_cache[cid], scene_w,
                        y_to=y_to, scale=scale_v,
                    )
                actor_entry: dict = {"id": aid, "tracks": tracks_list}
                if scale_v is not None:
                    actor_entry["scale"] = scale_v
                actors_out.append(actor_entry)
                if a_idx == 0:
                    focus_x = mid_x
                    focus_actor = aid

            for p in beat.get("props", []):
                used_props.add(p["prop_id"])
                entry = {"id": p["id"], "state": p.get("state", "default")}
                if p.get("holder"):
                    entry["holder"] = p["holder"]
                    if p.get("mount"):
                        entry["mount"] = True
                else:
                    at_pt = p.get("at", [focus_x + 40, ground_y])
                    use_y = int(at_pt[1]) if len(at_pt) >= 2 and (p.get("exact_y") or st == "dramatic_tableau") else int(ground_y)
                    entry["at"] = [int(at_pt[0]), use_y]
                props_out.append(entry)

            cam = _camera_for_shot(st, scene_w, scene_h, focus_x, focus_actor, ground_y, beat)

        for ev in ([] if beat.get("attacks") else beat.get("events", [])):
            ev_copy = dict(ev)
            ev_copy["frame"] = start_f + int(ev.get("offset", 0))
            ev_copy.pop("offset", None)
            if ev_copy["frame"] < end_f:
                events_out.append(ev_copy)

        if any(e.get("op") == "effect" and e.get("kind") == "explosion" for e in events_out):
            used_props.add("explosion_pack")

        if card := beat.get("card"):
            c_len = min(dur_frames - 4, int(card.get("frames", 48)))
            if c_len > 0:
                # A card may ask to wait before it appears: the opening card gives the
                # picture a moment before it covers it.
                c_at = max(0, int(card.get("at", 2)))
                events_out.append({
                    "frame": start_f + c_at,
                    "op": "card",
                    "kind": card.get("kind", "title"),
                    "title": card.get("title", ""),
                    "text": card.get("text", ""),
                    "frames": c_len,
                })

        events_out.extend(_stage_events(vehicle_events, start_f, end_f))
        events_out.sort(key=lambda e: e["frame"])
        if actors_out:
            clamped = clamp_tracks_against_obstacles({
                actor["id"]: actor.get("tracks") or []
                for actor in actors_out
            })
            for actor in actors_out:
                actor["tracks"] = clamped[actor["id"]]
        smooth_actions = (bool(beat.get("narrative_role")) or strict_director) and not beat.get("attacks")
        if smooth_actions:
            for actor in actors_out:
                if actor["id"] in vehicle_locked:
                    continue
                cid = char_ids.get(actor["id"])
                if cid and cid in char_cache:
                    actor["tracks"] = _smooth_tracks(actor["tracks"], char_cache[cid], True)
        is_chapter_end = beat_marks_chapter_end(beat)
        shot_doc: dict = {
            "id": f"beat_{idx:02d}_{st}",
            "start_frame": start_f,
            "end_frame": end_f,
            "scene_id": scene_id,
            "scene_state": {},
            "camera": cam,
            "actors": actors_out,
            "props": props_out,
            "events": events_out,
            "is_credits": bool(beat.get("is_credits")),
            "chapter_end": is_chapter_end,
        }
        if beat.get("narrative_role") in NARRATIVE_ROLES:
            shot_doc["narrative_role"] = beat["narrative_role"]
        crossings = [list(pair) for pair in (beat.get("crossings") or [])]
        for pair in _pairs_who_swap_sides(actors_out, start_f, end_f):
            if tuple(sorted(pair)) not in {tuple(sorted(c)) for c in crossings}:
                crossings.append(pair)
        if crossings:
            # The pair who pass each other on purpose: they may swap sides, and the checker
            # has to know that the swap is the story and not a mistake.
            shot_doc["crossings"] = crossings
        plate = beat.get("closeup_plate")
        if plate:
            shot_doc["closeup_plate"] = str(plate)
            used_closeups.add(str(plate))
        if beat.get("transition_reason"):
            shot_doc["transition_reason"] = str(beat["transition_reason"])
        if beat.get("intentional_hold") is True:
            shot_doc["intentional_hold"] = True
        world_events = list(events_out) + [event for event in vehicle_events if event.get("op") not in _STAGE_EVENT_OPS]
        spec = _world_spec(beat, shot_doc, scene_id, mode, char_ids, world_events)
        shot_doc["input_world_snapshot"] = world.to_dict()
        continuity = validate_transition(world, spec, world_events)
        if continuity and strict_director:
            raise ValueError(
                f"Continuity violations in {shot_doc['id']}:\n- " + "\n- ".join(continuity)
            )
        world = world.advance_shot(spec, world_events)
        shot_doc["exit_world_snapshot"] = world.to_dict()
        if is_chapter_end and chapter_end_frame is None:
            chapter_end_frame = end_f
        if st == "actor_fpv":
            overlay_id = beat.get("fpv_overlay", "fpv_hands_rifle")
            used_props.add(overlay_id)
            shot_doc["fpv_overlay"] = overlay_id
        shots.append(shot_doc)

        if cap := beat.get("caption"):
            kind = caption_kind_of(beat.get("caption_kind"))
            cue = {"text": cap, "kind": kind}
            if mode == "production" and caption_is_developer_note(cue):
                if caption_policy == "raise":
                    raise ValueError(f"production caption rejected ({kind}): {cap}")
            else:
                c0 = start_f + 4
                c1 = min(end_f - 2, c0 + max(18, dur_frames - 8))
                if c1 > c0:
                    captions.append({"start_frame": c0, "end_frame": c1, "text": cap, "kind": kind})

        for sfx in beat.get("sfx", []):
            wav = sfx["file"]
            used_sfx.add(wav)
            trk: dict = {
                "file": f"pixel_library/sfx/{wav}",
                "start_ms": round((start_f + int(sfx.get("offset", 0))) * 1000 / FPS),
                "volume": float(sfx.get("volume", 0.85)),
            }
            if sfx.get("loop"):
                trk["loop"] = True
                end_off = int(sfx.get("end_offset", dur_frames))
                trk["end_ms"] = round(min(end_f, start_f + end_off) * 1000 / FPS)
            elif sfx.get("end_offset") is not None:
                trk["end_ms"] = round(min(end_f, start_f + int(sfx["end_offset"])) * 1000 / FPS)
            audio_tracks.append(trk)

        # Auto-attach realistic vehicle engine & wiper Foley for drive_fpv beats when not manually overridden
        if st in DRIVE_SHOTS and not any("engine" in s.get("file", "") or "_loop" in s.get("file", "") for s in beat.get("sfx", [])):
            fpv_cfg = beat.get("drive_fpv", {})
            vid = str(fpv_cfg.get("vehicle_id", "jdm_coupe"))
            eng_map = {
                "jdm_coupe": "jdm_turbo_loop.wav",
                "offroad_suv": "suv_v8_loop.wav",
                "sport_moto": "moto_sport_loop.wav",
                "cruiser_moto": "moto_cruiser_loop.wav",
            }
            eng_wav = eng_map.get(vid, "engine_roar.wav")
            used_sfx.add(eng_wav)
            audio_tracks.append({
                "file": f"pixel_library/sfx/{eng_wav}",
                "start_ms": round(start_f * 1000 / FPS),
                "end_ms": round(end_f * 1000 / FPS),
                "volume": 0.56,
                "loop": True,
            })
            if fpv_cfg.get("road_env", "urban_night") == "urban_night" and fpv_cfg.get("mode", "car_fpv") == "car_fpv":
                used_sfx.add("wiper_loop.wav")
                audio_tracks.append({
                    "file": "pixel_library/sfx/wiper_loop.wav",
                    "start_ms": round(start_f * 1000 / FPS),
                    "end_ms": round(end_f * 1000 / FPS),
                    "volume": 0.34,
                    "loop": True,
                })

    if amb := theme["sfx"].get("ambience"):
        used_sfx.add(amb)
        audio_tracks.insert(0, {
            "file": f"pixel_library/sfx/{amb}",
            "start_ms": 0,
            "volume": 0.28,
            "loop": True,
        })

    if bgm := (story_spec.get("bgm") or theme["sfx"].get("bgm")):
        used_sfx.add(bgm)
        audio_tracks.insert(0, {
            "file": f"pixel_library/sfx/{bgm}",
            "start_ms": 0,
            "volume": float(story_spec.get("bgm_volume", 0.26)),
            "loop": True,
        })

    # Populate pixel_library
    for sid in used_scenes:
        src_s = LIBRARY / "scenes" / sid
        dst_s = lib_dir / "scenes" / sid
        if src_s.is_dir():
            shutil.copytree(src_s, dst_s)
        else:
            # Synthesize drive_fpv scene descriptor
            dst_s.mkdir(parents=True, exist_ok=True)
            Image.new("RGBA", (320, 320), (15, 22, 38, 255)).save(dst_s / "bg.png")
            fpv_desc = synth_fpv_scenes.get(sid, {"horizon": 62, "speed": 8.5, "cockpit": True, "theme": theme["theme_id"]})
            (dst_s / "scene.json").write_text(json.dumps({
                "schema_version": 1,
                "scene_id": sid,
                "size": [320, 320],
                "layers": [{"file": "bg.png", "z": "back"}],
                "occluders": [],
                "states": {},
                "ambient": [],
                "drive_fpv": fpv_desc,
            }, indent=2) + "\n", encoding="utf-8")

    if (LIBRARY / "vehicles").is_dir():
        shutil.copytree(LIBRARY / "vehicles", lib_dir / "vehicles")

    for member in story_spec.get("cast", {}).values():
        if isinstance(member, dict) and member.get("char_id"):
            used_chars.add(member["char_id"])
    for cid in used_chars:
        shutil.copytree(LIBRARY / "characters" / cid, lib_dir / "characters" / cid)
    for pid in used_props:
        shutil.copytree(LIBRARY / "props" / pid, lib_dir / "props" / pid)
    for plate_id in used_closeups:
        src_plate = LIBRARY / "closeups" / plate_id
        if src_plate.is_dir():
            shutil.copytree(src_plate, lib_dir / "closeups" / plate_id)
    (lib_dir / "sfx").mkdir(parents=True, exist_ok=True)
    for wav in used_sfx:
        shutil.copyfile(LIBRARY / "sfx" / wav, lib_dir / "sfx" / wav)

    stage = {
        "renderer": "godot_pixel",
        "schema_version": 2,
        "fps": FPS,
        "total_frames": cursor,
        "library": "pixel_library",
        "output_mode": mode,
        "chapter_end_frame": chapter_end_frame,
        "cast": story_spec["cast"],
        "props": story_spec.get("props", {}),
        "shots": shots,
        "captions": captions,
        "audio_tracks": audio_tracks,
    }
    validate_stage_v2(stage, target_dir)

    stage_path = target_dir / "stage.json"
    stage_path.write_text(json.dumps(stage, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (target_dir / "credits.txt").write_text("\n".join(theme.get("credits", [])) + "\n", encoding="utf-8")
    return stage_path
