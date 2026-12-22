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


def _wide_move(shot, actors, size, subjects, purpose, delta, wide_y=None):
    """Find the interval in which a wide pan keeps the original ensemble intact.

    Bounding both endpoints bounds every intermediate frame of a linear pan.
    Entrances may begin offscreen, but the end mark must be readable.
    """
    cam = shot["camera"]["landscape"]
    width, height = size
    lo, hi = 0, width - 320
    for name, tracks in actors.items():
        (left, right), _ = _bounds(tracks)
        if purpose == "entrance" and name in subjects:
            left = right = tracks[-1]["to"][0]
        if name in subjects or (left >= cam["x"] and right <= cam["x"] + 320):
            pad = 44 if purpose == "entrance" and name in subjects else 24
            lo, hi = max(lo, right - 320 + pad), min(hi, left - pad)
        # Don't let a pan expose half a bystander at a frame edge.
        elif right < cam["x"]:
            lo = max(lo, right + 28)
        elif left > cam["x"] + 320:
            hi = min(hi, left - 348)
    # Keep room for a placed object, especially at the edge of an entrance.
    for prop in shot.get("props", []):
        at = prop.get("at")
        if at and cam["x"] - 12 <= at[0] <= cam["x"] + 332:
            lo, hi = max(lo, at[0] - 280), min(hi, at[0] - 40)
    if lo > hi:
        return
    if abs(delta) < 10:
        return
    y = _clamp(cam["y"] if wide_y is None else wide_y, 0, height - 180)
    start = _clamp(cam["x"] - delta / 2, lo, hi)
    end = _clamp(start + delta, lo, hi)
    if abs(end - start) < 10:
        start = _clamp(end - delta, lo, hi)
    if abs(end - start) < 10:
        return
    cam.update(x=start, y=y, pan_from=[start, y], pan_to=[end, y])
    shot["coverage"] = {"purpose": purpose, "subjects": subjects}


def _dialogue(shot, actors, size, lead, lines, wide, wide_y):
    """Reframe toward the reply without losing either voice in a merged shot."""
    speakers = list(dict.fromkeys(line["speaker_id"] for line in lines if line.get("speaker_id")))
    if not speakers:
        speakers = [lead] + [name for name, tracks in actors.items()
                             if name != lead and any(t["action"] == "talk" for t in tracks)]
    if not all(name in actors for name in speakers):
        return
    duration = shot["end_frame"] - shot["start_frame"]
    if duration < 48:
        return
    first, last = (actors[name][0]["from"][0] for name in (speakers[0], speakers[-1]))
    direction = (last - first) or (last - shot["camera"]["landscape"]["x"] - 160)
    sign = 1 if direction >= 0 else -1
    (left, right), (top, bottom) = _bounds([t for name in speakers for t in actors[name]])
    # A close two-shot needs two distinct silhouettes and room for gestures.
    if not wide and len(speakers) == 2 and 44 <= right - left <= 102 and bottom - top <= 4:
        lo, hi = max(0, right - 136), min(left - 24, size[0] - 160)
        if lo <= hi and 79 <= bottom <= size[1] - 10:
            mid = (left + right) / 2 - 80
            start = _clamp(mid - 11 * sign, lo, hi)
            end = _clamp(mid + 11 * sign, lo, hi)
            y = bottom - 79
            spec = {"zoom": 2, "x": start, "y": y}
            if abs(end - start) >= 8:
                spec.update(pan_from=[start, y], pan_to=[end, y])
            shot["camera"]["landscape"] = spec
            shot["shot_type"] = "closeup_focus"
            shot["coverage"] = {"purpose": "dialogue_pair", "subjects": speakers}
            return
    _wide_move(shot, actors, size, speakers, "dialogue", sign * min(36, duration // 4), wide_y)


def direct_shot(shot: dict, play: dict, size: tuple[int, int], *, lines: list | None = None) -> None:
    """Respect authored pans, titles, wide framing and special cameras."""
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
    verb, lead = beat.get("act") or beat.get("do"), beat.get("who")
    actors = {a["id"]: a["tracks"] for a in shot["actors"] if a.get("tracks")}
    duration = shot["end_frame"] - shot["start_frame"]
    wide_y = scenes[seq].get("wide_y")
    if verb == "say" and lead in actors:
        # A third reply at the same scale needs a settled frame, not a
        # third reversal of the same pan.
        if beat.get("wide") and idx >= 2 and all(
            b.get("do") == "say" and b.get("wide") for b in beats[idx - 2:idx]
        ):
            return
        indices = (line.get("beat_index") for line in lines or [])
        wide = beat.get("wide") or any(beats[i].get("wide") for i in indices
                                       if isinstance(i, int) and 0 <= i < len(beats))
        _dialogue(shot, actors, size, lead, lines or [], wide, wide_y)
        return
    if verb == "hold" and actors and duration >= 72:
        # For an aftermath, settle on the survivor or the last active mark.
        visible = [name for name, ts in actors.items()
                   if camera["x"] + 16 <= ts[-1]["to"][0] <= camera["x"] + 304]
        if visible:
            subject = lead if lead in visible else visible[-1]
            toward = actors[subject][-1]["to"][0] - camera["x"] - 160
            if not lead:
                marks = [p["at"][0] for p in shot.get("props", []) if p.get("at")]
                if len(marks) == 1:
                    toward = marks[0] - camera["x"] - 160
            if abs(toward) >= 24:
                _wide_move(shot, actors, size, visible, "aftermath", _clamp(toward, -30, 30), wide_y)
        return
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
                if duration >= 72:
                    motion = sum(actors[n][-1]["to"][0] - actors[n][0]["from"][0] for n in subjects)
                    _wide_move(shot, actors, size, subjects, "exchange_wide", _clamp(motion / 3, -64, 64), wide_y)
                return
        reason = "exchange"
    elif verb == "turn" and beat.get("mood") in {"threat", "tense", "alarm"}:
        reason = "reveal"
    elif verb in {"use", "draw_blade", "pickup", "take", "work"} and right - left < 24:
        reason = "gesture"
    elif verb == "walk" and beat.get("line") and beat.get("mood") in {"urgent", "alarm"}:
        reason = "reaction"
    elif verb in {"walk", "enter", "use", "work", "pickup"}:
        dx = tracks[-1]["to"][0] - tracks[0]["from"][0]
        purpose = "entrance" if verb == "enter" else "approach"
        limit = min(76, duration * .8)
        _wide_move(shot, actors, size, subjects, purpose, _clamp(dx * .55, -limit, limit), wide_y)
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
