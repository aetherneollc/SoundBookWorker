"""Measure cinematic shot coverage before committing to a long pixel episode."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from spatial_solver import collect_spacing_issues

DEBUG_CAPTION_KINDS = {"demo_note", "debug"}
DEBUG_CAPTION_MARKERS = ("原车方向盘", "±10°", "三窗全透", "FPS", "beat_", "debug:")
EXIT_EVENT_OPS = {
    "vehicle_exit", "car_exit", "vehicle_dismount",
    "exit", "actor_exit", "despawn", "leave", "depart",
}
MOUNT_EVENT_OPS = {
    "vehicle_mount", "vehicle_enter", "car_enter", "mount",
    "vehicle_handoff", "driver_enter", "moto_mount",
}
DRIVE_VIEWS = {"fpv_drive", "moto_chase"}
COMBAT_VIEWS = {"side_scroll_combat"}


def _mode(stage, output_mode):
    if output_mode is not None:
        return output_mode
    staged = stage.get("output_mode") if isinstance(stage, dict) else None
    return staged or "production"


_shot_ordinals: dict[int, int] = {}


def _remember_shots(shots) -> None:
    global _shot_ordinals
    _shot_ordinals = {}
    for index, shot in enumerate(shots or []):
        if isinstance(shot, dict):
            _shot_ordinals[id(shot)] = index


def _as_index(value, fallback: int) -> int:
    if type(value) is int:
        return value
    return fallback


def _indices_for(shot) -> tuple[int, int]:
    ordinal = _shot_ordinals.get(id(shot), 0) if isinstance(shot, dict) else 0
    scene_index = shot.get("scene_index") if isinstance(shot, dict) else None
    beat_index = shot.get("beat_index") if isinstance(shot, dict) else None
    return _as_index(scene_index, ordinal), _as_index(beat_index, ordinal)


def _production_blocker(stage, mode) -> str:
    """Block continuity only when the stage document itself declares production.

    ``audit(..., output_mode="production")`` on a fixture that never stamps
    ``output_mode`` stays a warning. That is the contract locked by
    ``test_actor_vanished_is_a_warning_unless_an_exit_is_marked``. A stage
    that says ``output_mode: production`` is the render contract and blocks.
    """
    declared = stage.get("output_mode") if isinstance(stage, dict) else None
    if mode == "production" and declared == "production":
        return "blocker"
    return "warning"


def _issue(shot, code, severity, detail, **extra):
    scene_index, beat_index = _indices_for(shot if isinstance(shot, dict) else {})
    row = {
        "shot": shot.get("id") if isinstance(shot, dict) else None,
        "shot_id": shot.get("id") if isinstance(shot, dict) else None,
        "start_frame": shot.get("start_frame") if isinstance(shot, dict) else None,
        "end_frame": shot.get("end_frame") if isinstance(shot, dict) else None,
        "code": code,
        "severity": severity,
        "detail": detail,
    }
    row.update(extra)
    if type(row.get("scene_index")) is not int:
        row["scene_index"] = scene_index
    if type(row.get("beat_index")) is not int:
        row["beat_index"] = beat_index
    return row


def _theme_id(stage):
    theme = stage.get("theme_id")
    if isinstance(theme, str) and theme.strip():
        return theme.strip()
    nested = stage.get("theme")
    if isinstance(nested, str) and nested.strip():
        return nested.strip()
    if isinstance(nested, dict):
        token = nested.get("theme_id") or nested.get("id")
        if isinstance(token, str) and token.strip():
            return token.strip()
    return ""


def _era_violations(stage, library_root, mode):
    theme = _theme_id(stage)
    if not theme:
        return []
    try:
        from asset_era_gate import validate_stage_assets
    except ImportError:
        return []
    library = library_root if library_root is not None else Path(".")
    try:
        violations = validate_stage_assets(stage, theme, library, mode=mode)
    except Exception as exc:
        return [f"era gate failed: {exc}"]
    if isinstance(violations, dict):
        if violations.get("ok") is True:
            return []
        violations = violations.get("violations") or violations.get("issues") or []
    if isinstance(violations, str):
        return [violations] if violations.strip() else []
    if isinstance(violations, (list, tuple)):
        return [str(item) for item in violations if str(item).strip()]
    return [str(violations)] if violations else []


def _shot_for_token(shots, token, total):
    for shot in shots:
        if shot.get("id") == token:
            return shot
    if shots:
        return shots[0]
    return {"id": token or "", "start_frame": 0, "end_frame": total}


def _caption_is_debug(cue):
    kind = cue.get("kind", cue.get("caption_kind", ""))
    if kind in DEBUG_CAPTION_KINDS:
        return True
    text = str(cue.get("text") or "")
    return any(marker in text for marker in DEBUG_CAPTION_MARKERS)


def _shot_covering(shots, frame):
    for shot in shots:
        start, end = shot.get("start_frame"), shot.get("end_frame")
        if isinstance(start, int) and isinstance(end, int) and start <= frame < end:
            return shot
    return shots[-1] if shots else {"id": "", "start_frame": frame, "end_frame": frame}


def _view_name(shot):
    for key in ("shot_type", "type", "view", "camera_mode"):
        value = shot.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    camera = shot.get("camera") or {}
    if isinstance(camera, dict):
        for key in ("shot_type", "mode", "view"):
            value = camera.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _event_ops(shot):
    found = set()
    for event in shot.get("events") or []:
        if not isinstance(event, dict):
            continue
        for key in ("op", "kind"):
            value = event.get(key)
            if isinstance(value, str) and value:
                found.add(value)
    return found


def _has_named_event(shot, actor_id, ops):
    for event in shot.get("events") or []:
        if not isinstance(event, dict):
            continue
        op = event.get("op") or event.get("kind")
        if op not in ops:
            continue
        target = event.get("actor") or event.get("target") or event.get("id")
        if target in (None, "", actor_id):
            return True
    return False


def _has_transition(previous, shot):
    for item in (previous, shot):
        reason = item.get("transition_reason")
        if isinstance(reason, str) and reason.strip():
            return True
        if _event_ops(item) & MOUNT_EVENT_OPS:
            return True
    return False


def _actor_point(actor, at):
    tracks = [track for track in (actor.get("tracks") or []) if isinstance(track, dict)]
    if tracks:
        track = tracks[-1] if at == "end" else tracks[0]
        point = track.get("to") if at == "end" else track.get("from")
        if point is None:
            point = track.get("from") if at == "end" else track.get("to")
        if isinstance(point, (list, tuple)) and len(point) >= 2:
            return (int(round(point[0])), int(round(point[1])))
    if "x" in actor and "y" in actor:
        return (int(round(actor["x"])), int(round(actor["y"])))
    return None


def _actors_by_id(shot):
    found = {}
    for actor in shot.get("actors") or []:
        if isinstance(actor, dict) and actor.get("id"):
            found[actor["id"]] = actor
    return found


def _primary_action(shot):
    actors = [actor for actor in (shot.get("actors") or []) if isinstance(actor, dict)]
    if not actors:
        return None
    tracks = [track for track in (actors[0].get("tracks") or []) if isinstance(track, dict)]
    if tracks and tracks[0].get("action"):
        return tracks[0].get("action")
    return actors[0].get("action")


def _composition_key(shot):
    camera = (shot.get("camera") or {}).get("landscape")
    if not isinstance(camera, dict):
        camera = {}
    camera_key = (camera.get("zoom"), camera.get("x"), camera.get("y"))
    return (shot.get("scene_id"), camera_key, _primary_action(shot))


def _same_place(left, right):
    return left is not None and right is not None and left == right


def audit(stage, *, narrative=False, output_mode=None, library_root=None):
    fps = stage["fps"]
    shots = stage["shots"]
    _remember_shots(shots)
    mode = _mode(stage, output_mode)
    grade = _production_blocker(stage, mode)
    issues = []
    last = None
    camera_keys = set()
    setups = set()
    previous_side = None
    previous_subject = None
    directed = 0
    previous_composition = None
    for shot in shots:
        sid = shot["id"]
        duration = (shot["end_frame"] - shot["start_frame"]) / fps
        camera = (shot.get("camera") or {}).get("landscape") or {}
        key = (camera.get("zoom"), camera.get("x"), camera.get("y"))
        camera_keys.add(key)
        if duration > 12:
            issues.append(_issue(
                shot, "long_hold", "warning",
                f"Shot holds for {round(duration, 2)}s",
                seconds=round(duration, 2),
            ))
        if duration < 0.5:
            issues.append(_issue(
                shot, "flash_cut", "warning",
                f"Shot is only {round(duration, 2)}s",
                seconds=round(duration, 2),
            ))
        actors = shot.get("actors") or []
        events = shot.get("events") or []
        props = shot.get("props") or []
        # Legacy codes stay exact. The stricter hold/composition checks only
        # fire when they catch a shot the legacy code does not already name.
        same_camera = key == last
        if same_camera:
            issues.append(_issue(shot, "same_camera_consecutive", grade, "Landscape camera matches the previous shot"))
        empty_beat = duration > 4 and not actors and not props and not events
        if empty_beat:
            issues.append(_issue(shot, "empty_beat", "warning", "Shot longer than 4s has no actors, props, or events"))
        elif (duration > 4 and not actors and not events
                and not shot.get("intentional_hold") and not shot.get("is_credits")):
            issues.append(_issue(
                shot, "empty_hold_too_long", "warning",
                "Shot longer than 4s has props but no actors or events, and is not an intentional hold or credits",
            ))
        composition = _composition_key(shot)
        if previous_composition is not None and composition == previous_composition and not same_camera:
            issues.append(_issue(
                shot, "repeated_shot_composition", grade,
                "Consecutive shots share scene, landscape camera, and primary action",
            ))
        previous_composition = composition
        if len(actors) >= 2:
            pair = []
            for actor in actors[:2]:
                tr = (actor.get("tracks") or [{}])[0]
                ax = (tr.get("from") or [0, 0])[0]
                af = tr.get("facing", 1)
                act = tr.get("action", "idle")
                pair.append((ax, af, act))
            (x0, f0, act0), (x1, f1, act1) = pair[0], pair[1]
            # Check if two standoff/combat actors face the same way (leaving one's back exposed to an aiming opponent)
            if x0 != x1 and f0 == f1 and (act0 in ("aim", "shoot", "slash") or act1 in ("aim", "shoot", "slash")):
                issues.append(_issue(
                    shot, "back_turned_to_threat", "warning",
                    "Combatants face the same way while one is aiming or striking",
                ))
        for item in collect_spacing_issues(shot, melee_lo=24, melee_hi=42):
            extra = {k: v for k, v in item.items() if k not in {"code", "detail"}}
            issues.append(_issue(shot, item["code"], "warning", item.get("detail", ""), **extra))
        # These are editorial annotations, not claims that image quality can be inferred
        # from a stage file. Legacy stages remain valid unless narrative=True.
        direction = shot.get("direction") or {}
        if direction.get("intent") and direction.get("beat") and direction.get("subject"):
            directed += 1
        if narrative:
            for field in ("intent", "beat", "subject"):
                if not direction.get(field):
                    issues.append(_issue(shot, "missing_" + field, "warning", f"Shot is missing direction.{field}"))
            if not shot.get("camera", {}).get("portrait"):
                issues.append(_issue(shot, "missing_portrait_composition", "warning", "Shot is missing a portrait camera"))
            side = direction.get("screen_side")
            subject = direction.get("subject")
            if side not in (None, "left", "center", "right"):
                issues.append(_issue(shot, "invalid_screen_side", "warning", f"Invalid screen_side {side}"))
            if (side in ("left", "right") and previous_side in ("left", "right")
                    and side != previous_side and subject == previous_subject
                    and not direction.get("axis_crossing")):
                issues.append(_issue(shot, "possible_axis_jump", "warning", "Subject crosses the axis without an axis_crossing tag"))
            if side in ("left", "right"):
                previous_side, previous_subject = side, subject
            for cue in direction.get("setup", []):
                setups.add(cue)
            for cue in direction.get("payoff", []):
                if cue not in setups:
                    issues.append(_issue(
                        shot, "payoff_without_setup", "warning",
                        f"Payoff {cue} has no earlier setup",
                        cue=cue,
                    ))
        last = key
    _audit_continuity(shots, issues, mode, stage)
    _audit_captions(stage, shots, issues, mode)
    for message in _era_violations(stage, library_root, mode):
        token = message.split(" ", 1)[0] if message else ""
        host = _shot_for_token(shots, token, stage.get("total_frames"))
        severity = "blocker" if mode == "production" else "warning"
        issues.append(_issue(host, "era_asset_violation", severity, message))
    runtime = stage["total_frames"] / fps
    return {
        "seconds": runtime,
        "shots": len(shots),
        "cuts_per_minute": round(len(shots) * 60 / runtime, 2),
        "unique_landscape_cameras": len(camera_keys),
        "directed_shots": directed,
        "direction_coverage": round(directed / len(shots), 3) if shots else 0,
        "issues": issues,
    }


def _audit_continuity(shots, issues, mode, stage):
    chapter_closed = False
    grade = _production_blocker(stage, mode)
    for index, shot in enumerate(shots):
        if chapter_closed and not shot.get("is_credits") and mode == "production":
            issues.append(_issue(
                shot, "narrative_after_chapter_end", "blocker",
                "Non-credits shot starts after chapter_end",
            ))
        if shot.get("chapter_end"):
            chapter_closed = True
        if index + 2 < len(shots):
            _audit_actor_vanish(shots[index], shots[index + 1], shots[index + 2], issues, grade)
        if index > 0:
            previous = shots[index - 1]
            previous_view = _view_name(previous)
            current_view = _view_name(shot)
            if previous_view in COMBAT_VIEWS and current_view in DRIVE_VIEWS and not _has_transition(previous, shot):
                issues.append(_issue(
                    shot, "unexplained_view_jump", "warning",
                    f"Cut from {previous_view} to {current_view} without a vehicle mount or transition_reason",
                ))


def _audit_actor_vanish(before, middle, after, issues, severity):
    left = _actors_by_id(before)
    gone = _actors_by_id(middle)
    right = _actors_by_id(after)
    # Declared production blocks a disappearance with no exit. A fixture that
    # only passes output_mode="production" still receives a warning.
    for actor_id in left.keys() & right.keys():
        if actor_id in gone:
            continue
        origin = _actor_point(left[actor_id], "end")
        returned = _actor_point(right[actor_id], "start")
        if not _same_place(origin, returned):
            continue
        if _has_named_event(before, actor_id, EXIT_EVENT_OPS) or _has_named_event(middle, actor_id, EXIT_EVENT_OPS):
            continue
        issues.append(_issue(
            middle, "actor_vanished", severity,
            f"Actor {actor_id} is at the same place in the surrounding shots but missing here without an exit",
        ))


def _audit_captions(stage, shots, issues, mode):
    total = stage.get("total_frames")
    if not isinstance(total, int):
        return
    for cue in stage.get("captions") or []:
        if not isinstance(cue, dict):
            continue
        start, end = cue.get("start_frame"), cue.get("end_frame")
        if not isinstance(start, int) or not isinstance(end, int):
            host = _shot_covering(shots, 0)
            issues.append(_issue(
                host, "caption_out_of_bounds", "blocker",
                "Caption is missing an integer frame range",
                start_frame=start, end_frame=end,
            ))
            continue
        if start < 0 or end > total or end <= start:
            host = _shot_covering(shots, max(0, start))
            issues.append(_issue(
                host, "caption_out_of_bounds", "blocker",
                f"Caption range {start}-{end} is outside 0-{total}",
                start_frame=start, end_frame=end,
            ))
        if mode == "production" and _caption_is_debug(cue):
            host = _shot_covering(shots, max(0, start))
            issues.append(_issue(
                host, "debug_caption_in_production", "blocker",
                f"Production caption contains demo or debug telemetry: {cue.get('text', '')}",
                start_frame=start, end_frame=end,
            ))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--narrative", action="store_true", help="Require explicit shot direction annotations")
    parser.add_argument("--mode", default=None, help="production, demo, or debug. Default: stage output_mode, else production.")
    parser.add_argument("--library", type=Path, default=None, help="Library root for the era asset gate")
    args = parser.parse_args()
    report = audit(
        json.loads(args.stage.read_text(encoding="utf-8")),
        narrative=args.narrative,
        output_mode=args.mode,
        library_root=args.library,
    )
    data = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(data, encoding="utf-8")
    else:
        print(data)
