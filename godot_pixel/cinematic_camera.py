"""Choose integer-pixel landscape coverage from the finished blocking.

Movement uses the player's pan/follow grammar. An optional reaction insert
is timed from the start of a shot so it also works in isolated renders.
"""
from __future__ import annotations

import json
from pathlib import Path


def _clamp(value, low, high):
    return max(low, min(high, round(value)))


def _bounds(tracks):
    points = [track[key] for track in tracks for key in ("from", "to")]
    return tuple((min(axis), max(axis)) for axis in zip(*points))


def _turn_reveal(play: dict, lead: str, tracks: list, camera: dict, width: int) -> None:
    """Turn through a real front row. Never substitute a mirrored profile."""
    if len(tracks) != 1:
        return
    pose = tracks[0]
    duration = pose["end_frame"] - pose["start_frame"]
    if (duration < 16 or pose["action"] != "idle" or pose.get("dir") != "side"
            or pose["from"] != pose["to"] or pose.get("scale", 1) != 1):
        return
    char = play.get("cast", {}).get(lead, {}).get("char")
    if not char:
        return
    path = Path(__file__).parent / "library" / "characters" / char / "character.json"
    if not path.is_file():
        return
    meta = json.loads(path.read_text(encoding="utf-8"))
    directions = meta.get("actions", {}).get("idle", {}).get("directions", {})
    front = directions.get("front", {}).get("row")
    if front is None or front == directions.get("side", {}).get("row"):
        return
    # The staging pass stores the destination facing. Hold the prior profile
    # briefly, then cut straight to the front view on the change of pose.
    delay = min(15, duration // 3)
    cut = pose["start_frame"] + delay
    tracks[:] = [
        {**pose, "end_frame": cut, "facing": -pose["facing"]},
        {**pose, "start_frame": cut, "dir": "front"},
    ]
    x, y = pose["from"]
    camera["x"] = _clamp(x - 80 - 17 * pose["facing"], 0, width - 160)
    camera["pan_from"] = [camera["x"], camera["y"]]
    camera["pan_to"] = [_clamp(x - 80, 0, width - 160), camera["y"]]
    height = int(meta.get("body_height_px") or meta.get("height_px") or 0)
    if height >= 48:
        # Avoid a six-frame return cut just before the next wide view.
        remaining = duration - delay
        camera["face_insert"] = {"offset": delay, "frames": remaining if remaining <= 28 else 16,
                                 "center": [x, y - height + 14]}


def _track_pair(shot, actors, subjects, size, ground):
    """Track the steadier performer if both fit throughout a moving exchange."""
    from qc.stage_visibility import _pose

    def travel(name):
        return sum(abs(t["to"][0] - t["from"][0]) for t in actors[name])

    anchor, other = sorted(subjects, key=travel)
    a, b = ({"tracks": actors[name]} for name in (anchor, other))
    offsets = [0]
    for frame in range(shot["start_frame"], shot["end_frame"]):
        ax, ay = _pose(a, frame, shot)[:2]
        bx, by = _pose(b, frame, shot)[:2]
        if ay != ground or by != ground:
            return None
        offsets.append(bx - ax)
    # A crossing reads best in a wide view. Never flip the axis mid-action.
    if min(offsets) < 0 < max(offsets) or max(offsets) - min(offsets) > 108:
        return None
    origin = actors[anchor][0]["from"]
    center = origin[0] + (min(offsets) + max(offsets)) / 2
    x = round(center - 80)
    if not 0 <= x <= size[0] - 160:
        return None
    return {"x": x, "y": _clamp(ground - 79, 0, size[1] - 90), "zoom": 2,
            "follow": anchor, "follow_from": list(origin)}


def direct_shot(shot: dict, play: dict, size: tuple[int, int]) -> None:
    """Preserve authored pans, establishing views, static dialogue and special cameras."""
    camera = shot.get("camera", {}).get("landscape", {})
    seq = shot.get("scene_index", -1)
    idx = shot.get("beat_index", -1)
    scenes = play.get("sequences", [])
    if (play.get("cinematic_camera") is False or not 0 <= seq < len(scenes)
            or shot.get("is_credits") or shot.get("drive_fpv") or shot.get("fpv_overlay")
            or camera.get("zoom") != 1 or set(camera) - {"zoom", "x", "y"}
            or shot.get("coverage") or shot.get("closeup_plate")
            or any(e.get("op") == "card" for e in shot.get("events", []))):
        return
    beats = scenes[seq].get("beats", [])
    if not 0 <= idx < len(beats):
        return
    beat = beats[idx]
    verb, lead = beat.get("do"), beat.get("who")
    actors = {a["id"]: a["tracks"] for a in shot["actors"] if a.get("tracks")}
    if not lead or lead not in actors or beat.get("wide"):
        return
    width, height = size
    tracks = actors[lead]
    (left, right), (top, bottom) = _bounds(tracks)
    subjects = [lead]
    pair_camera = None
    if verb in {"strike", "duel"}:
        opponent = beat.get("at") if verb == "strike" else beat.get("with")
        if opponent not in actors:
            return
        subjects.append(opponent)
        (left, right), (top, bottom) = _bounds(tracks + actors[opponent])
        # Let the opening block establish the geography before the counter.
        if beat.get("result") == "parry":
            return
        if right - left > 116:
            pair_camera = _track_pair(shot, actors, subjects, size, bottom)
            if pair_camera is None:
                return
        reason = "exchange"
    elif verb == "turn" and beat.get("mood") in {"threat", "tense", "alarm"}:
        reason = "reveal"
    elif verb in {"use", "draw_blade"} and right - left < 24:
        reason = "gesture"
    elif verb == "walk" and beat.get("line") and beat.get("mood") in {"urgent", "alarm"}:
        reason = "reaction"
    elif verb == "walk" and beat.get("mood") in {"tense", "threat", "urgent"}:
        # Lead a moving subject into the empty part of the wide frame.
        dx = tracks[-1]["to"][0] - tracks[0]["from"][0]
        end = _clamp(camera["x"] + dx * .55, 0, width - 320)
        if abs(end - camera["x"]) >= 12:
            camera["pan_from"] = [camera["x"], camera["y"]]
            camera["pan_to"] = [end, camera["y"]]
            shot["coverage"] = {"purpose": "approach", "subjects": subjects}
        return
    else:
        return

    # Leave room for moving hands and a strip of ground under the feet.
    # If the action changes lanes, follow the feet instead of cropping heads.
    facing = tracks[-1].get("facing", 1)
    x0, y0 = tracks[0]["from"]
    follow = len(subjects) == 1 and (right - left >= 36 or bottom - top > 8)
    if len(subjects) == 2 and bottom - top > 8:
        return
    center = x0 if follow else (left + right) / 2
    if len(subjects) == 1:
        center += 21 * facing
    x = _clamp(center - 80, 0, width - 160)
    y = _clamp((y0 if follow else bottom) - 79, 0, height - 90)
    if (not follow and not pair_camera and (left < x + 17 or right > x + 143 or top < y + 69)
            or bottom > height - 6 or left < 17 or right > width - 17):
        return
    spec = {"x": x, "y": y, "zoom": 2}
    if follow:
        spec.update(follow=lead, follow_from=[x0, y0])
    elif reason == "reveal":
        # An off-centre reveal creeps toward the face, never across its eyeline.
        dest = _clamp(x - 14 * facing, 0, width - 160)
        if dest != x:
            spec.update(pan_from=[x, y], pan_to=[dest, y])
        if beat.get("mood") == "threat" and not beat.get("line") and not beat.get("facing"):
            _turn_reveal(play, lead, tracks, spec, width)
    shot["camera"]["landscape"] = pair_camera or spec
    shot["shot_type"] = "closeup_focus"
    shot["coverage"] = {"purpose": reason, "subjects": subjects}


def direct_cameras(stage: dict, play: dict) -> None:
    """Preview new framing on a precompiled stage without rebuilding voices."""
    sizes = {}
    for shot in stage["shots"]:
        scene = shot["scene_id"]
        if scene not in sizes:
            path = Path(__file__).parent / "library" / "scenes" / scene / "scene.json"
            if not path.is_file():
                continue
            sizes[scene] = tuple(json.loads(path.read_text(encoding="utf-8")).get("size", [640, 320]))
        direct_shot(shot, play, sizes[scene])
