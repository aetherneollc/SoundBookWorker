#!/usr/bin/env python3
"""Keep same-lane actors from walking through each other, and report spacing failures."""

from __future__ import annotations

import math

_LOCO = {"walk", "run", "ride"}
_MELEE_APPROACH_PX = 36


def melee_contact_x(attacker_x: int, target_x: int, facing: int, contact_px: int = 36) -> int:
    return target_x - facing * contact_px


def pose_at_frame(tracks: list, frame: int) -> tuple[float, float, str, int] | None:
    """Interpolate (x, y, action, facing) on a track list. `frame == end_frame` uses the last pose."""
    if not tracks:
        return None
    chosen = None
    for track in tracks:
        if not isinstance(track, dict):
            continue
        if "start_frame" not in track or "end_frame" not in track:
            chosen = track
            break
        start = int(track["start_frame"])
        end = int(track["end_frame"])
        if start <= frame < end:
            chosen = track
            break
    if chosen is None:
        last = tracks[-1]
        if isinstance(last, dict) and "end_frame" in last and int(last["end_frame"]) == int(frame):
            chosen = last
    if not isinstance(chosen, dict):
        return None
    origin = chosen.get("from") or [0, 0]
    dest = chosen.get("to") or origin
    ox = float(origin[0])
    oy = float(origin[1]) if len(origin) > 1 else 0.0
    dx = float(dest[0])
    dy = float(dest[1]) if len(dest) > 1 else oy
    if "start_frame" in chosen and "end_frame" in chosen:
        start = int(chosen["start_frame"])
        end = int(chosen["end_frame"])
        span = end - start
        if span <= 0:
            u = 1.0
        else:
            u = min(1.0, max(0.0, (int(frame) - start) / span))
    else:
        u = 0.0
    try:
        facing = int(chosen.get("facing", 1))
    except (TypeError, ValueError):
        facing = 1
    action = str(chosen.get("action") or "idle")
    return ox + (dx - ox) * u, oy + (dy - oy) * u, action, facing


def clamp_tracks_against_obstacles(
    tracks_by_actor: dict,
    *,
    min_sep_px: int = 46,
    same_lane_dy: int = 14,
) -> dict:
    """Return new track lists. tracks_by_actor maps actor id -> list of track dicts with start_frame, end_frame, action, dir, facing, from:[x,y], to:[x,y].
    Actors on the same lane (|y difference| <= same_lane_dy) are solid. A mover cannot cross another actor or finish closer than min_sep_px along x. Extra travel becomes idle (or aim if the incoming action was aim/aim_rifle) at the stop x for the rest of the original track. Preserve facing, dir, y, and frame coverage (no gaps, no overlaps). Do not reorder actors who start already overlapping; push the walker back to min_sep, never tunnel past.

    A walk/run/ride that is later followed by slash may close to 36px so the strike can land, and still may not cross.
    """
    original = {aid: _copy_tracks(tracks) for aid, tracks in tracks_by_actor.items()}
    rank: dict = {}
    for index, aid in enumerate(original):
        tracks = original[aid]
        x0 = int(tracks[0]["from"][0]) if tracks else 0
        rank[aid] = (x0, index)

    def is_left_of(actor: str, other: str) -> bool:
        return rank[actor] < rank[other]

    clamped: dict = {}
    for aid, tracks in original.items():
        working = _copy_tracks(tracks)
        built: list[dict] = []
        for index, track in enumerate(working):
            action = str(track.get("action") or "")
            if action not in _LOCO:
                built.append(track)
                continue
            x0, y0 = _xy(track.get("from"))
            x1, y1 = _xy(track.get("to"))
            if x0 == x1 and y0 == y1:
                built.append(track)
                continue
            limit = _MELEE_APPROACH_PX if _followed_by_slash(working, index) else int(min_sep_px)
            decision = _plan_block(
                track,
                aid,
                original,
                limit=limit,
                same_lane_dy=int(same_lane_dy),
                is_left_of=is_left_of,
            )
            if decision is None:
                built.append(track)
                continue
            replacement = _realize(track, decision)
            if not replacement:
                built.append(track)
                continue
            built.extend(replacement)
            new_to = replacement[-1]["to"]
            dx = int(new_to[0]) - x1
            dy = int(new_to[1]) - y1
            if dx or dy:
                for later in working[index + 1 :]:
                    _shift_track(later, dx, dy)
        clamped[aid] = built
    return clamped


def collect_spacing_issues(
    shot: dict,
    *,
    min_gap_px: int = 20,
    melee_lo: int = 24,
    melee_hi: int = 42,
    same_lane_dy: int = 14,
) -> list[dict]:
    """Hard failures for same-lane overlaps, x-order flips, and out-of-reach melee."""
    actors = list(shot.get("actors") or [])
    issues: list[dict] = []
    if len(actors) >= 2:
        issues.extend(_motion_issues(actors, shot, min_gap_px=min_gap_px, same_lane_dy=same_lane_dy))
    issues.extend(_air_slash_issues(actors, shot, melee_lo=melee_lo, melee_hi=melee_hi))
    return issues


def _motion_issues(actors: list, shot: dict, *, min_gap_px: int, same_lane_dy: int) -> list[dict]:
    start = int(shot.get("start_frame") or 0)
    end = int(shot.get("end_frame") or start)
    temporal = any(_has_timing(actor) for actor in actors)
    if temporal and end >= start:
        frames = range(start, end + 1)
    else:
        frames = (start,)
    issues: list[dict] = []
    seen_overlap: set[tuple[str, str]] = set()
    seen_flip: set[tuple[str, str]] = set()
    last_left: dict[tuple[str, str], str] = {}
    # A shot may say that two actors pass each other on purpose (a cut delivered at a run, past
    # the other man): "crossings": [[id, id], ...]. Those pairs may overlap and swap sides.
    meant = {tuple(sorted(str(name) for name in pair)) for pair in shot.get("crossings") or []
             if isinstance(pair, (list, tuple)) and len(pair) == 2}
    for frame in frames:
        living = []
        for actor in actors:
            pose = _actor_pose(actor, frame)
            if pose is None:
                continue
            aid = str(actor.get("id", "?"))
            x, y, action, _facing = pose
            if action == "die" or _felled(actor, frame):
                continue
            living.append((aid, int(round(x)), int(round(y))))
        for i in range(len(living)):
            for j in range(i + 1, len(living)):
                a_id, ax, ay = living[i]
                b_id, bx, by = living[j]
                if abs(ay - by) > same_lane_dy:
                    continue
                pair = tuple(sorted((a_id, b_id)))
                if pair in meant:
                    continue
                sep = abs(ax - bx)
                if sep < min_gap_px and pair not in seen_overlap:
                    seen_overlap.add(pair)
                    issues.append({
                        "code": "same_lane_overlap",
                        "frame": int(frame),
                        "detail": (
                            f"actors {pair[0]} and {pair[1]} same-lane separation {sep}px < {min_gap_px} "
                            f"at frame {frame} while both alive"
                        ),
                    })
                if ax == bx:
                    continue
                left = a_id if ax < bx else b_id
                prev = last_left.get(pair)
                if prev is not None and prev != left and pair not in seen_flip:
                    seen_flip.add(pair)
                    issues.append({
                        "code": "x_order_flip",
                        "frame": int(frame),
                        "detail": f"actors {pair[0]} and {pair[1]} x-order flips at frame {frame}",
                    })
                last_left[pair] = left
    return issues


def _air_slash_issues(actors: list, shot: dict, *, melee_lo: int, melee_hi: int) -> list[dict]:
    events = list(shot.get("events") or [])
    slash_frames = [
        int(ev["frame"])
        for ev in events
        if ev.get("kind") == "slash_arc" and ev.get("frame") is not None
    ]
    # A cut may say how far its blade reaches ("reach", feet to feet, from the attacker's own
    # sprite sheet): a long blade lands from further off than a short one. It is checked against
    # that distance; a cut that does not say is checked against the usual one.
    reach_at = {
        int(ev["frame"]): int(ev["reach"])
        for ev in events
        if ev.get("kind") == "slash_arc" and ev.get("frame") is not None and isinstance(ev.get("reach"), (int, float))
    }
    muzzle_frames = [
        int(ev["frame"])
        for ev in events
        if ev.get("kind") == "muzzle_flash" and ev.get("frame") is not None
    ]
    check_frames: list[int] = list(slash_frames)
    for ev in events:
        if ev.get("kind") != "hit_sparks" or ev.get("frame") is None:
            continue
        frame = int(ev["frame"])
        near_slash = any(0 <= frame - slash <= 6 for slash in slash_frames)
        near_muzzle = any(0 <= frame - muzzle <= 2 for muzzle in muzzle_frames)
        if near_slash and not near_muzzle:
            check_frames.append(frame)
    issues: list[dict] = []
    reported: set[int] = set()
    for frame in check_frames:
        if frame in reported:
            continue
        poses = []
        for actor in actors:
            pose = _actor_pose(actor, frame)
            if pose is None:
                continue
            poses.append((str(actor.get("id", "?")), pose))
        measured = _melee_separation(poses)
        if measured is None:
            continue
        sep, left_id, right_id = measured
        low, high = melee_lo, melee_hi
        if frame in reach_at:
            low, high = reach_at[frame] - 12, reach_at[frame] + 8
        if low <= sep <= high:
            continue
        reported.add(frame)
        issues.append({
            "code": "air_slash",
            "frame": frame,
            "detail": (
                f"隔空砍人 at frame {frame}: |{left_id} - {right_id}|={sep}px "
                f"not in [{low}, {high}]"
            ),
        })
    return issues


def _melee_separation(poses: list) -> tuple[int, str, str] | None:
    if len(poses) < 2:
        return None
    slashers = [item for item in poses if item[1][2] == "slash"]
    attacker = slashers[0] if slashers else poses[0]
    others = [item for item in poses if item[0] != attacker[0]]
    if not others:
        return None
    ax = attacker[1][0]
    facing = attacker[1][3]
    faced = [item for item in others if (item[1][0] - ax) * facing >= 0]
    group = faced or others
    other = min(group, key=lambda item: abs(item[1][0] - ax))
    sep = abs(int(round(other[1][0])) - int(round(ax)))
    return sep, str(attacker[0]), str(other[0])


def _felled(actor: dict, frame: int) -> bool:
    """A body lying where it was cut down: its track carries `gore`, whatever pose it names."""
    return any(isinstance(track, dict) and track.get("gore")
               and int(track.get("start_frame", 0)) <= frame < int(track.get("end_frame", 0))
               for track in actor.get("tracks") or [])


def pairs_who_swap_sides(actors: list, shot: dict) -> list[list[str]]:
    """Which two people changed sides while the shot was on.

    The picture checker reads a change of sides as a mistake, so the shot has to say that the
    change is the story. This asks the same question the checker asks, on the same tracks, with
    the same rules: two people in the same lane who were one on the left and are on the other
    side of each other have passed each other.
    """
    start = int(shot.get("start_frame") or 0)
    end = int(shot.get("end_frame") or start)
    temporal = any(_has_timing(actor) for actor in actors)
    frames = range(start, end + 1) if temporal and end >= start else (start,)
    same_lane_dy = 14
    last_left: dict[tuple[str, str], str] = {}
    swapped: list[list[str]] = []
    for frame in frames:
        living = []
        for actor in actors:
            pose = _actor_pose(actor, frame)
            if pose is None:
                continue
            aid = str(actor.get("id", "?"))
            x, y, action, _facing = pose
            if action == "die" or _felled(actor, frame):
                continue
            living.append((aid, int(round(x)), int(round(y))))
        for i in range(len(living)):
            for j in range(i + 1, len(living)):
                a_id, ax, ay = living[i]
                b_id, bx, by = living[j]
                if abs(ay - by) > same_lane_dy:
                    continue
                pair = tuple(sorted((a_id, b_id)))
                if ax == bx:
                    continue
                left = a_id if ax < bx else b_id
                prev = last_left.get(pair)
                if prev is not None and prev != left and pair not in swapped:
                    swapped.append(list(pair))
                last_left[pair] = left
    return swapped


def _actor_pose(actor: dict, frame: int):
    tracks = actor.get("tracks") or []
    if not tracks:
        return None
    return pose_at_frame(tracks, frame)


def _has_timing(actor: dict) -> bool:
    tracks = actor.get("tracks") or []
    return bool(tracks) and isinstance(tracks[0], dict) and "start_frame" in tracks[0]


def _copy_tracks(tracks) -> list[dict]:
    copied = []
    for track in tracks or []:
        if not isinstance(track, dict):
            continue
        item = dict(track)
        if item.get("from") is not None:
            x, y = _xy(item.get("from"))
            item["from"] = [x, y]
        if item.get("to") is not None:
            x, y = _xy(item.get("to"))
            item["to"] = [x, y]
        copied.append(item)
    return copied


def _xy(point) -> tuple[int, int]:
    if not isinstance(point, (list, tuple)) or not point:
        return 0, 0
    y = int(point[1]) if len(point) > 1 else 0
    return int(point[0]), y


def _shift_track(track: dict, dx: int, dy: int) -> None:
    fx, fy = _xy(track.get("from"))
    tx, ty = _xy(track.get("to"))
    track["from"] = [fx + dx, fy + dy]
    track["to"] = [tx + dx, ty + dy]


def _followed_by_slash(tracks: list[dict], index: int) -> bool:
    return any(str(track.get("action") or "") == "slash" for track in tracks[index + 1 :])


def _rest_action(action: str) -> str:
    if action in ("aim", "aim_rifle"):
        return "aim"
    return "idle"


def _retarget(template: dict, start: int, end: int, action: str, x0: int, y0: int, x1: int, y1: int) -> dict:
    out = dict(template)
    out["start_frame"] = int(start)
    out["end_frame"] = int(end)
    out["action"] = action
    out["from"] = [int(x0), int(y0)]
    out["to"] = [int(x1), int(y1)]
    return out


def _plan_block(track, aid, original, *, limit: int, same_lane_dy: int, is_left_of) -> dict | None:
    start = int(track["start_frame"])
    end = int(track["end_frame"])
    span = end - start
    if span <= 0:
        return None
    x0, y0 = _xy(track.get("from"))
    x1, y1 = _xy(track.get("to"))

    def pos_at(frame: int) -> tuple[float, float]:
        u = (frame - start) / span
        return x0 + (x1 - x0) * u, y0 + (y1 - y0) * u

    def obstacles(frame: int, my: float) -> list[tuple[str, float, float]]:
        found = []
        for oid, tracks in original.items():
            if oid == aid:
                continue
            pose = pose_at_frame(tracks, frame)
            if pose is None:
                continue
            ox, oy = pose[0], pose[1]
            if abs(oy - my) > same_lane_dy:
                continue
            found.append((oid, ox, oy))
        return found

    def closing(oid: str, mx: float) -> bool:
        if is_left_of(aid, oid):
            return mx > x0 + 1e-6
        return mx < x0 - 1e-6

    def too_close(oid: str, mx: float, ox: float) -> bool:
        if is_left_of(aid, oid):
            return (ox - mx) < limit - 1e-6
        return (mx - ox) < limit - 1e-6

    mx0, my0 = pos_at(start)
    start_hits = []
    for oid, ox, oy in obstacles(start, my0):
        if too_close(oid, mx0, ox) and closing(oid, float(x1)):
            start_hits.append((oid, ox))
    if start_hits:
        # Already inside the body: step back to the near side instead of walking through.
        left_caps = [int(math.floor(ox - limit + 1e-6)) for oid, ox in start_hits if is_left_of(aid, oid)]
        right_caps = [int(math.ceil(ox + limit - 1e-6)) for oid, ox in start_hits if not is_left_of(aid, oid)]
        if x1 >= x0 and left_caps:
            safe = min(left_caps)
        elif x1 < x0 and right_caps:
            safe = max(right_caps)
        elif left_caps:
            safe = min(left_caps)
        else:
            safe = max(right_caps) if right_caps else x0
        return {"kind": "push", "x": safe, "y": y0}

    hit_frame = None
    for frame in range(start + 1, end + 1):
        mx, my = pos_at(frame)
        if any(closing(oid, mx) and too_close(oid, mx, ox) for oid, ox, _oy in obstacles(frame, my)):
            hit_frame = frame
            break
    if hit_frame is None:
        return None
    f_ok = hit_frame - 1
    mx, my = pos_at(f_ok)
    if x1 >= x0:
        sx = math.floor(mx + 1e-6)
    else:
        sx = math.ceil(mx - 1e-6)
    for oid, ox, _oy in obstacles(f_ok, my):
        if not closing(oid, mx if f_ok > start else float(x1)):
            continue
        if is_left_of(aid, oid):
            sx = min(sx, math.floor(ox - limit + 1e-6))
        else:
            sx = max(sx, math.ceil(ox + limit - 1e-6))
    return {"kind": "stop", "frame": f_ok, "x": int(sx), "y": int(round(my))}


def _realize(track: dict, decision: dict) -> list[dict]:
    if decision["kind"] == "push":
        return _realize_push(track, int(decision["x"]), int(decision["y"]))
    return _realize_stop(track, int(decision["frame"]), int(decision["x"]), int(decision["y"]))


def _realize_stop(track: dict, f_ok: int, sx: int, sy: int) -> list[dict]:
    start = int(track["start_frame"])
    end = int(track["end_frame"])
    x0, y0 = _xy(track.get("from"))
    action = str(track.get("action") or "walk")
    if f_ok <= start or (sx == x0 and sy == y0):
        return [_retarget(track, start, end, _rest_action(action), x0, y0, x0, y0)]
    parts = [_retarget(track, start, f_ok, action, x0, y0, sx, sy)]
    if f_ok < end:
        parts.append(_retarget(track, f_ok, end, _rest_action(action), sx, sy, sx, sy))
    return parts


def _realize_push(track: dict, safe_x: int, y: int) -> list[dict]:
    start = int(track["start_frame"])
    end = int(track["end_frame"])
    span = end - start
    x0, y0 = _xy(track.get("from"))
    x1, y1 = _xy(track.get("to"))
    action = str(track.get("action") or "walk")
    need = abs(int(safe_x) - x0)
    if span <= 0 or need <= 0:
        return [_retarget(track, start, end, _rest_action(action), x0, y0, x0, y0)]
    speed = math.hypot(x1 - x0, y1 - y0) / span
    if speed <= 1e-9:
        return [_retarget(track, start, end, _rest_action(action), x0, y0, x0, y0)]
    best_frames = None
    best_err = None
    for cand in range(1, span + 1):
        expected = speed * cand
        err = abs(need - expected)
        if expected > 0 and err <= expected * 0.25 and (best_err is None or err < best_err):
            best_frames = cand
            best_err = err
    if best_frames is None:
        travel = min(need, max(1, int(math.floor(speed * span + 1e-6))))
        frames = max(1, min(span, int(round(travel / speed)) if speed else span))
        nx = (x0 - travel) if x0 > safe_x else (x0 + travel)
        if x0 > safe_x:
            nx = max(int(safe_x), nx)
        else:
            nx = min(int(safe_x), nx)
    else:
        frames = best_frames
        nx = int(safe_x)
    if nx == x0:
        return [_retarget(track, start, end, _rest_action(action), x0, y0, x0, y0)]
    move_end = min(end, start + frames)
    if move_end <= start:
        return [_retarget(track, start, end, _rest_action(action), x0, y0, x0, y0)]
    parts = [_retarget(track, start, move_end, action, x0, y0, nx, y)]
    if move_end < end:
        parts.append(_retarget(track, move_end, end, _rest_action(action), nx, y, nx, y))
    return parts


_TRANSITION_LOCO = {"walk", "run"}


def insert_action_transitions(tracks: list[dict], available_actions: set[str] | None = None) -> list[dict]:
    """Insert start, stop, and turn beats so locomotion does not snap to idle or a reversed facing.

    Actions are used only when they are in ``available_actions``. ``None`` allows the
    canonical beat names. A missing beat falls back to another available action, or
    the original tracks stay when nothing suitable exists.
    """
    copied = _copy_tracks(tracks)
    if len(copied) < 2:
        return copied
    allowed = None if available_actions is None else set(available_actions)
    output = [copied[0]]
    for nxt in copied[1:]:
        prev = output[-1]
        names = _transition_names(prev, nxt, allowed)
        spliced = _splice_transitions(prev, nxt, names)
        output[-1] = spliced[0]
        output.extend(spliced[1:])
    return output


def _action_anim_frames(char_meta: dict | None, action: str, default_frames: int = 15) -> int:
    """Return how many 24fps timeline frames an action needs to play its full sprite sheet once."""
    actions = (char_meta or {}).get("actions") if isinstance(char_meta, dict) else None
    spec = actions.get(action) if isinstance(actions, dict) else None
    if isinstance(spec, dict):
        n = int(spec.get("frames", 0) or 0)
        fps = float(spec.get("fps", 0) or 0)
        if n > 0 and fps > 0:
            return max(6, int(round(n * 24.0 / fps)))
    return default_frames


def _point_xy(value) -> tuple[int, int]:
    if isinstance(value, dict):
        return int(value["x"]), int(value["y"])
    return int(value[0]), int(value[1])


def resolve_vehicle_points(vehicle_x, ground_y, door_x, anchors=None) -> tuple[int, int, list | None]:
    """Feet wait at the door stand. The handle is a separate point and is not the stand.

    Without packed anchors, ``door_x`` stays the scripted feet target and the seat x
    keeps the historical 24 px clamp. With anchors, both are projected from cell space
    through the vehicle foot so a stale scripted door_x cannot pull the hand to the ground.
    """
    vehicle_x = int(vehicle_x)
    ground_y = int(ground_y)
    door_x = int(door_x)
    if not isinstance(anchors, dict) or not anchors.get("foot") or not anchors.get("stand_point") or not anchors.get("seat"):
        seat_x = door_x + max(-24, min(24, vehicle_x - door_x))
        return door_x, seat_x, None
    foot = _point_xy(anchors["foot"])
    stand = _point_xy(anchors["stand_point"])
    seat = _point_xy(anchors["seat"])
    stand_x = vehicle_x - foot[0] + stand[0]
    seat_x = vehicle_x - foot[0] + seat[0]
    handle_at = None
    if anchors.get("door_handle"):
        handle = _point_xy(anchors["door_handle"])
        handle_at = [vehicle_x - foot[0] + handle[0], ground_y - foot[1] + handle[1]]
    return stand_x, seat_x, handle_at


def build_vehicle_enter_tracks(
    actor_x,
    ground_y,
    vehicle_x,
    door_x,
    start_f,
    end_f,
    vehicle_prop_id,
    actor_id,
    char_meta,
    anchors=None,
) -> dict:
    """Five frame-locked multi-frame beats: walk, door_open, car_enter, vehicle_mount, headlights_on.

    Allocates full sprite-atlas playback durations for touching the door handle, opening the door,
    stepping/ducking across the sill into the driver seat, closing the door, and switching on lights
    (eliminating 1-frame / 70px teleportation).
    """
    actor_x = int(actor_x)
    ground_y = int(ground_y)
    vehicle_x = int(vehicle_x)
    start_f = int(start_f)
    end_f = int(end_f)
    door_x, seat_x, handle_at = resolve_vehicle_points(vehicle_x, ground_y, door_x, anchors)
    facing = 1 if door_x >= actor_x else -1
    span = max(5, end_f - start_f)

    door_pref = _action_anim_frames(char_meta, "door_open", 15)
    enter_pref = max(16, _action_anim_frames(char_meta, "car_enter", 16))
    mount_pref = 12
    lights_pref = 12
    non_walk_pref = door_pref + enter_pref + mount_pref + lights_pref
    walk_dist = abs(door_x - actor_x)
    walk_ideal = _loco_frames(walk_dist, char_meta, max(8, span - min(non_walk_pref, max(4, span // 2))), "walk")

    if span >= walk_ideal + non_walk_pref:
        extra = span - (walk_ideal + non_walk_pref)
        lengths = [walk_ideal, door_pref, enter_pref + extra // 3, mount_pref + extra // 3, lights_pref + (extra - 2 * (extra // 3))]
    else:
        # Proportional allocation guaranteeing multi-frame beats whenever span >= 25.
        weights = [max(4, walk_ideal), door_pref, enter_pref, mount_pref, lights_pref]
        lengths = _split_fixed(span, weights)
        if span >= 25:
            min_non_walk = 4
            for i in range(1, 5):
                if lengths[i] < min_non_walk:
                    need = min_non_walk - lengths[i]
                    donor = max(range(5), key=lambda k: lengths[k])
                    take = min(need, max(0, lengths[donor] - min_non_walk))
                    lengths[i] += take
                    lengths[donor] -= take

    # door_x is the feet stand; seat_x is the driver hip. Both were resolved above.
    steps = (
        ("walk", [actor_x, ground_y], [door_x, ground_y]),
        ("door_open", [door_x, ground_y], [door_x, ground_y]),
        ("car_enter", [door_x, ground_y], [seat_x, ground_y]),
        ("vehicle_mount", [seat_x, ground_y], [seat_x, ground_y]),
        ("headlights_on", [seat_x, ground_y], [seat_x, ground_y]),
    )
    tracks = _timed_steps(steps, lengths, start_f, facing, "side")
    frames = {track["action"]: int(track["start_frame"]) for track in tracks}
    door_event = _prop_event(frames["door_open"], "door_open", vehicle_prop_id, "door_open", actor_id)
    if handle_at is not None:
        door_event["handle_at"] = handle_at
    events = [
        door_event,
        {
            "frame": frames["car_enter"],
            "step": "car_enter",
            "kind": "car_enter",
            "op": "vehicle_mount",
            "prop": vehicle_prop_id,
            "actor": actor_id,
            "at": [vehicle_x, ground_y],
            "door_at": [door_x, ground_y],
        },
        _prop_event(frames["vehicle_mount"], "vehicle_mount", vehicle_prop_id, "occupied", actor_id),
        _prop_event(frames["vehicle_mount"], "door_close", vehicle_prop_id, "occupied", actor_id),
        _prop_event(frames["headlights_on"], "headlights_on", vehicle_prop_id, "headlights_on", actor_id),
    ]
    return _vehicle_bundle(actor_id, vehicle_prop_id, tracks, events)


def build_vehicle_exit_tracks(
    actor_x,
    ground_y,
    vehicle_x,
    door_x,
    start_f,
    end_f,
    vehicle_prop_id,
    actor_id,
    char_meta,
    anchors=None,
) -> dict:
    """Reverse mount with full multi-frame animations: arrive, door_open, car_exit, door_close, walk_clear.

    Keeps the parked vehicle fixed at ``vehicle_x`` on dismount while the actor steps smoothly
    out of the driver doorway onto ``door_x`` in front of the vehicle body before walking clear.
    """
    actor_x = int(actor_x)
    ground_y = int(ground_y)
    vehicle_x = int(vehicle_x)
    start_f = int(start_f)
    end_f = int(end_f)
    door_x, seat_x, handle_at = resolve_vehicle_points(vehicle_x, ground_y, door_x, anchors)
    if actor_x == door_x:
        direction = 1 if door_x >= vehicle_x else -1
        clear_x = door_x + direction * 48
    else:
        clear_x = actor_x
    facing = 1 if clear_x >= door_x else -1
    span = max(5, end_f - start_f)

    arrive_pref = 10
    door_pref = _action_anim_frames(char_meta, "door_open", 14)
    exit_pref = max(16, _action_anim_frames(char_meta, "car_exit", 16))
    close_pref = 12
    non_walk_pref = arrive_pref + door_pref + exit_pref + close_pref
    walk_dist = abs(clear_x - door_x)
    walk_ideal = _loco_frames(walk_dist, char_meta, max(8, span - min(non_walk_pref, max(4, span // 2))), "walk")

    if span >= walk_ideal + non_walk_pref:
        extra = span - (walk_ideal + non_walk_pref)
        lengths = [arrive_pref + extra // 4, door_pref + extra // 4, exit_pref + extra // 4, close_pref, walk_ideal + (extra - 3 * (extra // 4))]
    else:
        weights = [arrive_pref, door_pref, exit_pref, close_pref, max(4, walk_ideal)]
        lengths = _split_fixed(span, weights)
        if span >= 25:
            min_non_walk = 4
            for i in range(4):
                if lengths[i] < min_non_walk:
                    need = min_non_walk - lengths[i]
                    donor = max(range(5), key=lambda k: lengths[k])
                    take = min(need, max(0, lengths[donor] - min_non_walk))
                    lengths[i] += take
                    lengths[donor] -= take

    steps = (
        ("arrive", [seat_x, ground_y], [seat_x, ground_y]),
        ("door_open", [seat_x, ground_y], [seat_x, ground_y]),
        ("car_exit", [seat_x, ground_y], [door_x, ground_y]),
        ("door_close", [door_x, ground_y], [door_x, ground_y]),
        ("walk", [door_x, ground_y], [clear_x, ground_y]),
    )
    tracks = _timed_steps(steps, lengths, start_f, facing, "side")
    by_action = {track["action"]: int(track["start_frame"]) for track in tracks}
    exit_door = _prop_event(by_action["door_open"], "door_open", vehicle_prop_id, "door_open", actor_id)
    if handle_at is not None:
        exit_door["handle_at"] = handle_at
    events = [
        {"frame": by_action["arrive"], "step": "arrive", "kind": "arrive", "actor": actor_id},
        exit_door,
        {
            "frame": by_action["car_exit"],
            "step": "car_exit",
            "kind": "car_exit",
            "op": "vehicle_dismount",
            "prop": vehicle_prop_id,
            "actor": actor_id,
            "at": [vehicle_x, ground_y],
            "dismount_at": [door_x, ground_y],
        },
        _prop_event(by_action["door_close"], "door_close", vehicle_prop_id, "default", actor_id),
        {
            "frame": by_action["walk"],
            "step": "walk_clear",
            "kind": "walk_clear",
            "actor": actor_id,
            "at": [clear_x, ground_y],
        },
    ]
    return _vehicle_bundle(actor_id, vehicle_prop_id, tracks, events)


def _allowed_action(available: set[str] | None, name: str) -> bool:
    return available is None or name in available


def _transition_names(prev: dict, nxt: dict, available: set[str] | None) -> list[str]:
    if "start_frame" not in prev or "end_frame" not in prev or "start_frame" not in nxt:
        return []
    if int(prev["end_frame"]) != int(nxt["start_frame"]):
        return []
    prev_act = str(prev.get("action") or "idle")
    next_act = str(nxt.get("action") or "idle")
    try:
        prev_facing = int(prev.get("facing", 1)) or 1
        next_facing = int(nxt.get("facing", 1)) or 1
    except (TypeError, ValueError):
        prev_facing, next_facing = 1, 1
    names: list[str] = []
    if prev_act in _TRANSITION_LOCO and next_act not in _LOCO:
        stop = _stop_action(prev_act, next_act, available)
        if stop:
            names.append(stop)
    if prev_facing * next_facing < 0 and _allowed_action(available, "turn_side"):
        names.append("turn_side")
    if prev_act not in _LOCO and next_act in _TRANSITION_LOCO:
        start = _start_action(next_act, available)
        if start:
            names.append(start)
    return names


def _stop_action(moving: str, next_act: str, available: set[str] | None) -> str | None:
    preferred = "run_stop" if moving == "run" else "walk_stop"
    if _allowed_action(available, preferred) and preferred != next_act:
        return preferred
    if moving == "run" and _allowed_action(available, "walk_stop") and next_act != "walk_stop":
        return "walk_stop"
    if _allowed_action(available, "idle") and next_act != "idle":
        return "idle"
    return None


def _start_action(next_act: str, available: set[str] | None) -> str | None:
    if _allowed_action(available, "walk_start"):
        return "walk_start"
    if next_act != "walk" and _allowed_action(available, "walk"):
        return "walk"
    return None


def _splice_transitions(prev: dict, nxt: dict, names: list[str]) -> list[dict]:
    prev = _clone_track(prev)
    nxt = _clone_track(nxt)
    if not names:
        return [prev, nxt]
    spare_prev = int(prev["end_frame"]) - int(prev["start_frame"]) - 1
    spare_next = int(nxt["end_frame"]) - int(nxt["start_frame"]) - 1
    count = len(names)
    per = 4 if spare_prev + spare_next >= count * 4 else (2 if spare_prev + spare_next >= count * 2 else 1)
    need = per * count
    if spare_prev + spare_next < need:
        return [prev, nxt]
    prev_static = str(prev.get("action") or "") not in _LOCO
    next_static = str(nxt.get("action") or "") not in _LOCO
    take_prev = 0
    take_next = 0
    remain = need
    if prev_static:
        take_prev = min(spare_prev, remain)
        remain -= take_prev
    if next_static and remain:
        take_next = min(spare_next, remain)
        remain -= take_next
    if remain and not prev_static:
        extra = min(spare_prev - take_prev, remain)
        take_prev += extra
        remain -= extra
    if remain and not next_static:
        extra = min(spare_next - take_next, remain)
        take_next += extra
        remain -= extra
    if remain:
        return [prev, nxt]
    new_prev_end = int(prev["end_frame"]) - take_prev
    new_next_start = int(nxt["start_frame"]) + take_next
    junction = list(prev["to"])
    prev["end_frame"] = new_prev_end
    nxt["start_frame"] = new_next_start
    try:
        next_facing = int(nxt.get("facing", 1)) or 1
        prev_facing = int(prev.get("facing", 1)) or 1
    except (TypeError, ValueError):
        next_facing, prev_facing = 1, 1
    cursor = new_prev_end
    beats = []
    for index, name in enumerate(names):
        end = new_next_start if index == count - 1 else cursor + per
        facing = next_facing if name in {"turn_side", "walk_start", "walk"} else prev_facing
        beat = _clone_track(prev)
        beat["start_frame"] = cursor
        beat["end_frame"] = end
        beat["action"] = name
        beat["from"] = list(junction)
        beat["to"] = list(junction)
        beat["facing"] = facing
        beats.append(beat)
        cursor = end
    return [prev, *beats, nxt]


def _clone_track(track: dict) -> dict:
    item = dict(track)
    if isinstance(item.get("from"), (list, tuple)):
        point = item["from"]
        item["from"] = [int(point[0]), int(point[1]) if len(point) > 1 else 0]
    if isinstance(item.get("to"), (list, tuple)):
        point = item["to"]
        item["to"] = [int(point[0]), int(point[1]) if len(point) > 1 else 0]
    return item


def _split_fixed(span: int, minimums: list[int]) -> list[int]:
    span = max(int(span), len(minimums))
    raw = [max(1, int(part)) for part in minimums]
    while sum(raw) > span:
        for index in range(len(raw) - 1, -1, -1):
            if raw[index] > 1 and sum(raw) > span:
                raw[index] -= 1
    while sum(raw) < span:
        raw[-1] += 1
    return raw


def _loco_frames(distance: int, char_meta, limit: int, action: str) -> int:
    limit = max(1, int(limit))
    meta = char_meta if isinstance(char_meta, dict) else {}
    actions = meta.get("actions") if isinstance(meta.get("actions"), dict) else {}
    spec = actions.get(action) if isinstance(actions.get(action), dict) else {}
    stride = float(spec.get("stride_px", 5) or 5)
    fps = float(spec.get("fps", 8) or 8)
    px_per_frame = (stride * fps) / 24.0
    if distance <= 2 or px_per_frame <= 0:
        return min(limit, max(1, int(round(limit * 0.4))))
    best = None
    best_err = None
    for cand in range(1, limit + 1):
        expected = px_per_frame * cand
        err = abs(distance - expected)
        if expected > 0 and err <= expected * 0.25 and (best_err is None or err < best_err):
            best = cand
            best_err = err
    if best is None:
        best = max(1, min(limit, int(round(distance / px_per_frame))))
    return int(best)


def _timed_steps(steps, lengths, start_f: int, facing: int, direction: str) -> list[dict]:
    cursor = int(start_f)
    tracks = []
    for (action, origin, dest), length in zip(steps, lengths):
        end = cursor + int(length)
        tracks.append({
            "start_frame": cursor,
            "end_frame": end,
            "action": action,
            "dir": direction,
            "facing": int(facing),
            "from": [int(origin[0]), int(origin[1])],
            "to": [int(dest[0]), int(dest[1])],
        })
        cursor = end
    return tracks


def _prop_event(frame: int, step: str, prop_id: str, state: str, actor_id: str) -> dict:
    return {
        "frame": int(frame),
        "step": step,
        "kind": step,
        "op": "prop_state",
        "prop": prop_id,
        "state": state,
        "actor": actor_id,
    }


def _vehicle_bundle(actor_id: str, vehicle_prop_id: str, tracks: list[dict], events: list[dict]) -> dict:
    return {
        "actor_id": actor_id,
        "vehicle_prop_id": vehicle_prop_id,
        "tracks": tracks,
        "events": events,
    }
