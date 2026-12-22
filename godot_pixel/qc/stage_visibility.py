"""Render-time stage geometry checks.

These run before Godot. In production they are blockers. Demo and debug
keep the same findings as warnings so a rough cut can still be inspected.
"""

from __future__ import annotations

import json
from pathlib import Path

VIEW_W = 320
VIEW_H = 180
VISIBLE_MIN = 0.80
OCCLUSION_MAX = 0.30
SPEAKER_MIN = 0.50
EVENT_PAD = 4
HAND_PAD = 14
_IDLE = {"", "idle", "stand", "none", "listen"}
_REALISM = {"realism", "native_720p"}
_SKIP_VIEWS = {"fpv_drive", "moto_chase", "moto_fpv", "car_fpv", "iso_vista"}
_EXPLAIN_PROP_OPS = {"prop_take", "prop_put", "prop_place", "prop_state"}
_EXPLAIN_LEAVE_OPS = {"enter_seq", "exit_seq", "leave", "prop_leave", "despawn"}
_ISSUE_KEYS = ("shot_id", "scene_index", "beat_index", "code", "detail")


def check_stage_visibility(
    stage: dict,
    library_root: Path | None = None,
    *,
    output_mode: str | None = None,
    qc_report: dict | None = None,
) -> dict:
    """Return ``ok``, ``blockers`` and ``warnings`` for one compiled stage."""
    if not isinstance(stage, dict):
        return {"ok": True, "blockers": [], "warnings": []}
    mode = _mode(stage, output_mode)
    library = Path(library_root) if library_root is not None else None
    cache: dict[Path, dict] = {}
    shots = [shot for shot in (stage.get("shots") or []) if isinstance(shot, dict)]
    captions = [cue for cue in (stage.get("captions") or []) if isinstance(cue, dict)]
    found: list[dict] = []
    _check_pixel_profile(stage, qc_report, shots, found)
    _check_art_family(stage, library, cache, shots, found)
    _check_sprite_crispness(stage, library, cache, qc_report, shots, found)
    _check_prop_uniqueness(stage, library, cache, shots, found)
    _check_foreground_occlusion(stage, library, cache, shots, captions, found)
    _check_caption_claims(stage, library, cache, shots, captions, found)
    blockers: list[dict] = []
    warnings: list[dict] = []
    sink = blockers if mode not in {"demo", "debug"} else warnings
    sink.extend(found)
    return {"ok": not blockers, "blockers": blockers, "warnings": warnings}


def _mode(stage, output_mode) -> str:
    if isinstance(output_mode, str) and output_mode.strip():
        return output_mode.strip()
    staged = stage.get("output_mode") if isinstance(stage, dict) else None
    if isinstance(staged, str) and staged.strip():
        return staged.strip()
    return "production"


def _add(found: list[dict], shot, ordinal: int, code: str, detail: str, claims: dict | None = None) -> None:
    shot_id = str(shot.get("id") or "") if isinstance(shot, dict) else ""
    scene_index = shot.get("scene_index") if isinstance(shot, dict) else None
    beat_index = shot.get("beat_index") if isinstance(shot, dict) else None
    if isinstance(claims, dict):
        claimed = str(claims.get("shot_id") or "").strip()
        if claimed:
            shot_id = claimed
        if type(claims.get("scene_index")) is int:
            scene_index = claims["scene_index"]
        if type(claims.get("beat_index")) is int:
            beat_index = claims["beat_index"]
    item = {
        "shot_id": shot_id,
        "scene_index": scene_index if type(scene_index) is int else int(ordinal),
        "beat_index": beat_index if type(beat_index) is int else int(ordinal),
        "code": code,
        "detail": detail,
    }
    key = tuple(item[name] for name in _ISSUE_KEYS)
    if any(tuple(row[name] for name in _ISSUE_KEYS) == key for row in found):
        return
    found.append(item)


def _num(value, default: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return int(round(value))


def _safe_id(value) -> str:
    text = str(value or "").strip()
    if not text or text in {".", ".."} or "/" in text or "\\" in text or ".." in text:
        return ""
    return text


def _read_json(path: Path, cache: dict[Path, dict]) -> dict:
    if path in cache:
        return cache[path]
    data: dict = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            loaded = {}
        if isinstance(loaded, dict):
            data = loaded
    cache[path] = data
    return data


def _load_named(library: Path | None, kind: str, name: str, filename: str, cache: dict) -> dict:
    token = _safe_id(name)
    if library is None or not token:
        return {}
    return _read_json(library / kind / token / filename, cache)


def _load_character(library, char_id, cache) -> dict:
    return _load_named(library, "characters", char_id, "character.json", cache)


def _load_prop(library, prop_id, cache) -> dict:
    return _load_named(library, "props", prop_id, "prop.json", cache)


def _load_scene(library, scene_id, cache) -> dict:
    return _load_named(library, "scenes", scene_id, "scene.json", cache)


def _actor_char_id(stage: dict, actor: dict) -> str:
    own = actor.get("char_id")
    if isinstance(own, str) and own.strip():
        return own.strip()
    role = str(actor.get("id") or "")
    cast = stage.get("cast") or {}
    if isinstance(cast, dict) and role in cast:
        entry = cast[role]
        if isinstance(entry, str):
            return entry.strip()
        if isinstance(entry, dict):
            return str(entry.get("char_id") or entry.get("id") or "").strip()
    return ""


def _cast_pairs(stage: dict) -> list[tuple[str, str]]:
    cast = stage.get("cast") or {}
    pairs = []
    if isinstance(cast, dict):
        items = cast.items()
    elif isinstance(cast, list):
        items = []
        for entry in cast:
            if isinstance(entry, dict):
                items.append((entry.get("id") or entry.get("role") or "", entry))
    else:
        return pairs
    for role, entry in items:
        if isinstance(entry, str):
            char_id = entry.strip()
        elif isinstance(entry, dict):
            char_id = str(entry.get("char_id") or entry.get("id") or "").strip()
        else:
            char_id = ""
        if char_id:
            pairs.append((str(role), char_id))
    return pairs


def _shot_span(shot: dict) -> tuple[int, int] | None:
    start, end = shot.get("start_frame"), shot.get("end_frame")
    if type(start) is int and type(end) is int and end > start:
        return start, end
    return None


def _ranges_overlap(start: int, end: int, other_start: int, other_end: int) -> bool:
    return start < other_end and end > other_start


def _samples(start: int, end: int) -> list[int]:
    if end <= start:
        return []
    if end - start <= 24:
        return list(range(start, end))
    step = max(1, (end - start) // 8)
    frames = list(range(start, end, step))
    last = end - 1
    if frames[-1] != last:
        frames.append(last)
    return frames


def _intersect(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x1, y1 = max(ax, bx), max(ay, by)
    x2, y2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    if x2 <= x1 or y2 <= y1:
        return None
    return (x1, y1, x2 - x1, y2 - y1)


def _merged_length(spans: list[tuple[int, int]]) -> int:
    pieces = [(left, right) for left, right in spans if right > left]
    if not pieces:
        return 0
    pieces.sort()
    total = 0
    start, end = pieces[0]
    for left, right in pieces[1:]:
        if left > end:
            total += end - start
            start, end = left, right
        elif right > end:
            end = right
    return total + end - start


def _coverage(body, rects: list[tuple[int, int, int, int]]) -> float:
    x, y, w, h = body
    if w <= 0 or h <= 0 or not rects:
        return 0.0
    covered = 0
    for row in range(h):
        wy = y + row
        spans = []
        for rx, ry, rw, rh in rects:
            if ry <= wy < ry + rh:
                left, right = max(x, rx), min(x + w, rx + rw)
                if right > left:
                    spans.append((left, right))
        covered += _merged_length(spans)
    return covered / float(w * h)


def _visible_fraction(body, view, rects) -> float:
    x, y, w, h = body
    if w <= 0 or h <= 0:
        return 0.0
    vx, vy, vw, vh = view
    visible = 0
    for row in range(h):
        wy = y + row
        if wy < vy or wy >= vy + vh:
            continue
        left, right = max(x, vx), min(x + w, vx + vw)
        if right <= left:
            continue
        blocked = []
        for rx, ry, rw, rh in rects:
            if ry <= wy < ry + rh:
                hit_left, hit_right = max(left, rx), min(right, rx + rw)
                if hit_right > hit_left:
                    blocked.append((hit_left, hit_right))
        visible += (right - left) - _merged_length(blocked)
    return max(0.0, visible) / float(w * h)


def _body_size(meta: dict) -> tuple[int, int]:
    height = None
    for key in ("body_height_px", "height_px"):
        value = meta.get(key)
        if type(value) is int and value > 0:
            height = value
            break
    foot = meta.get("foot") if isinstance(meta.get("foot"), (list, tuple)) else None
    cell = meta.get("cell") if isinstance(meta.get("cell"), (list, tuple)) else None
    if height is None and foot and len(foot) >= 2:
        height = _num(foot[1], 0) or None
    if height is None and cell and len(cell) >= 2:
        height = _num(cell[1], 0) or None
    if not height:
        height = 64
    shadow = meta.get("shadow_w")
    if type(shadow) is int and shadow > 0:
        # The sheet cell is mostly empty padding. The standing figure is the
        # contact shadow widened to a body, so a narrow post can cover it.
        width = max(16, shadow * 2)
    else:
        width = max(16, min(48, int(height * 0.5)))
    return width, height


def _body_box(x: int, y: int, meta: dict) -> tuple[int, int, int, int]:
    width, height = _body_size(meta or {})
    return (int(x) - width // 2, int(y) - height, width, height)


def _prop_box(meta: dict, anchor_x: int, anchor_y: int) -> tuple[int, int, int, int]:
    cell = meta.get("cell") if isinstance(meta.get("cell"), (list, tuple)) and len(meta.get("cell")) >= 2 else (16, 16)
    foot = meta.get("foot") if isinstance(meta.get("foot"), (list, tuple)) and len(meta.get("foot")) >= 2 else (int(cell[0]) // 2, max(0, int(cell[1]) - 1))
    return (int(anchor_x) - int(foot[0]), int(anchor_y) - int(foot[1]), int(cell[0]), int(cell[1]))


def _hand_world(meta: dict, action: str, facing: int, foot_x: int, foot_y: int) -> tuple[int, int]:
    meta = meta or {}
    actions = meta.get("actions") if isinstance(meta.get("actions"), dict) else {}
    spec = actions.get(action) if isinstance(actions.get(action), dict) else {}
    directions = spec.get("directions") if isinstance(spec.get("directions"), dict) else {}
    hand = None
    for name in ("side", "front", "back"):
        view = directions.get(name)
        if isinstance(view, dict) and isinstance(view.get("hand"), list) and view["hand"]:
            pair = view["hand"][0]
            if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                hand = (_num(pair[0]), _num(pair[1]))
                break
    if hand is None and isinstance(spec.get("hand"), list) and spec["hand"]:
        pair = spec["hand"][0]
        if isinstance(pair, (list, tuple)) and len(pair) >= 2:
            hand = (_num(pair[0]), _num(pair[1]))
    if hand is None:
        reach = 8 if facing >= 0 else -8
        height = _body_size(meta)[1]
        return foot_x + reach, foot_y - max(8, int(height * 0.45))
    cell = meta.get("cell") if isinstance(meta.get("cell"), (list, tuple)) and len(meta["cell"]) >= 2 else (48, 64)
    foot = meta.get("foot") if isinstance(meta.get("foot"), (list, tuple)) and len(meta["foot"]) >= 2 else (int(cell[0]) // 2, max(0, int(cell[1]) - 4))
    cell_w = int(cell[0])
    anchor_x = int(foot[0])
    anchor_y = int(foot[1])
    hx, hy = hand
    if facing < 0:
        anchor_x = cell_w - 1 - anchor_x
        hx = cell_w - 1 - hx
    return foot_x - anchor_x + hx, foot_y - anchor_y + hy


def _covers_point(rect, point, pad: int = HAND_PAD) -> bool:
    x, y, w, h = rect
    px, py = point
    return (x - pad) <= px < (x + w + pad) and (y - pad) <= py < (y + h + pad)


def _pose(actor: dict, frame: int, shot: dict) -> tuple[int, int, str, int]:
    tracks = [track for track in (actor.get("tracks") or []) if isinstance(track, dict)]
    chosen = None
    if tracks:
        for track in tracks:
            start, end = track.get("start_frame"), track.get("end_frame")
            if type(start) is int and type(end) is int and start <= frame < end:
                chosen = track
                break
        if chosen is None:
            chosen = tracks[-1] if frame >= _num(shot.get("end_frame"), frame) else tracks[0]
        origin = chosen.get("from") if isinstance(chosen.get("from"), (list, tuple)) else [actor.get("x", 0), actor.get("y", 0)]
        dest = chosen.get("to") if isinstance(chosen.get("to"), (list, tuple)) else origin
        start = chosen.get("start_frame", shot.get("start_frame", frame))
        end = chosen.get("end_frame", shot.get("end_frame", frame + 1))
        if type(start) is int and type(end) is int and end > start:
            t = min(1.0, max(0.0, (frame - start) / float(end - start)))
        else:
            t = 0.0
        x = int(round(float(origin[0]) + (float(dest[0]) - float(origin[0])) * t))
        y = int(round(float(origin[1]) + (float(dest[1]) - float(origin[1])) * t))
        action = str(chosen.get("action") or actor.get("action") or "idle")
        facing = chosen.get("facing", actor.get("facing", 1))
    else:
        x, y = _num(actor.get("x")), _num(actor.get("y"))
        action = str(actor.get("action") or "idle")
        facing = actor.get("facing", 1)
    try:
        face = -1 if int(facing) < 0 else 1
    except (TypeError, ValueError):
        face = 1
    return x, y, action, face


def _master_size(scene: dict) -> tuple[int, int]:
    size = scene.get("size") if isinstance(scene, dict) else None
    if isinstance(size, (list, tuple)) and len(size) >= 2:
        width, height = _num(size[0], 0), _num(size[1], 0)
        if width > 0 and height > 0:
            return width, height
    return 4096, 4096


def _parse_occluders(scene: dict) -> list[dict]:
    rows = []
    for raw in (scene.get("occluders") or []) if isinstance(scene, dict) else []:
        if not isinstance(raw, dict):
            continue
        pos = raw.get("pos") if isinstance(raw.get("pos"), (list, tuple)) else (0, 0)
        size = raw.get("size") if isinstance(raw.get("size"), (list, tuple)) else (0, 0)
        x, y = _num(pos[0] if len(pos) > 0 else 0), _num(pos[1] if len(pos) > 1 else 0)
        w = _num(size[0] if len(size) > 0 else 0)
        h = _num(size[1] if len(size) > 1 else 0)
        base = raw.get("base_y")
        base_y = _num(base, y + h) if not isinstance(base, bool) else y + h
        if w <= 0 or h <= 0:
            continue
        rows.append({"id": str(raw.get("id") or "occluder"), "rect": (x, y, w, h), "base_y": base_y})
    return rows


def _window(shot: dict, frame: int, master: tuple[int, int], poses: dict) -> tuple[int, int, int, int]:
    camera = shot.get("camera") if isinstance(shot.get("camera"), dict) else {}
    cam = camera.get("landscape") if isinstance(camera.get("landscape"), dict) else {}
    zoom = cam.get("zoom", 1)
    if type(zoom) is not int or zoom < 1:
        zoom = 1
    win_w, win_h = max(1, VIEW_W // zoom), max(1, VIEW_H // zoom)
    if cam.get("fit"):
        return (0, 0, master[0], master[1])
    x, y = _num(cam.get("x")), _num(cam.get("y"))
    pan_to = cam.get("pan_to")
    if isinstance(pan_to, (list, tuple)) and len(pan_to) >= 2:
        origin = cam.get("pan_from") if isinstance(cam.get("pan_from"), (list, tuple)) and len(cam.get("pan_from")) >= 2 else (x, y)
        start = shot.get("start_frame") if type(shot.get("start_frame")) is int else frame
        end = shot.get("end_frame") if type(shot.get("end_frame")) is int else start + 1
        span = max(1, end - start - 1)
        t = min(1.0, max(0.0, (frame - start) / float(span)))
        x = int(round(float(origin[0]) + (float(pan_to[0]) - float(origin[0])) * t))
        y = int(round(float(origin[1]) + (float(pan_to[1]) - float(origin[1])) * t))
    follow = cam.get("follow")
    if isinstance(follow, str) and follow in poses and not cam.get("prop_focus"):
        ax, ay = poses[follow][0], poses[follow][1]
        origin = cam.get("follow_from")
        if isinstance(origin, (list, tuple)) and len(origin) >= 2:
            x += ax - _num(origin[0])
            y += ay - _num(origin[1])
        else:
            x = int(round(ax - win_w / 2.0))
    insert = cam.get("face_insert") or {}
    elapsed = frame - shot.get("start_frame", frame) - insert.get("offset", 0)
    if 0 <= elapsed < insert.get("frames", 0):
        win_w, win_h = VIEW_W // 4, VIEW_H // 4
        x, y = insert["center"][0] - win_w // 2, insert["center"][1] - win_h // 2
    mw, mh = master
    x = max(0, min(x, max(0, mw - win_w)))
    y = max(0, min(y, max(0, mh - win_h)))
    return (x, y, win_w, win_h)


def _view_name(shot: dict) -> str:
    for key in ("shot_type", "type", "kind", "view", "camera_mode"):
        value = shot.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _has_closeup_plate(shot: dict) -> bool:
    if "closeup" in _view_name(shot).lower():
        return True
    for key in ("closeup", "closeup_id", "closeup_plate", "closeup_image", "plate"):
        value = shot.get(key)
        if isinstance(value, str) and value.strip():
            return True
        if isinstance(value, dict) and value:
            return True
    camera = shot.get("camera") if isinstance(shot.get("camera"), dict) else {}
    for key in ("closeup", "plate", "closeup_plate"):
        if camera.get(key):
            return True
    return False


def _ordinary_landscape(shot: dict) -> bool:
    if shot.get("is_credits") or shot.get("drive_fpv") or shot.get("fpv_overlay"):
        return False
    name = _view_name(shot).lower()
    if name in _SKIP_VIEWS or "fpv" in name:
        return False
    return True


def _profile_docs(stage: dict, qc_report) -> list[dict]:
    docs = []
    for doc in (stage, qc_report):
        if not isinstance(doc, dict):
            continue
        docs.append(doc)
        profile = doc.get("render_profile")
        if isinstance(profile, dict):
            docs.append(profile)
    return docs


def _is_realism(stage: dict, qc_report) -> bool:
    for doc in _profile_docs(stage, qc_report):
        if str(doc.get("render_mode") or "") in _REALISM or str(doc.get("requested") or "") in _REALISM:
            return True
        if doc.get("hi_bg_path") or doc.get("hi_character_dir") or doc.get("hi_character_map"):
            return True
        style = doc.get("style")
        if isinstance(style, dict) and (
            style.get("hi_bg_path") or style.get("hi_character_dir") or str(style.get("render_mode") or "") in _REALISM
        ):
            return True
    return False


def _check_pixel_profile(stage, qc_report, shots, found) -> None:
    if _is_realism(stage, qc_report):
        return
    host = shots[0] if shots else {}
    if any(doc.get("integer_scale") is False for doc in _profile_docs(stage, qc_report)):
        _add(found, host, 0, "invalid_pixel_render_profile", "Pixel render sets integer_scale to false")
    for doc in _profile_docs(stage, qc_report):
        if "zoom_filter" not in doc:
            continue
        value = doc.get("zoom_filter")
        if value is None:
            continue
        text = value.strip().lower() if isinstance(value, str) else ""
        if text == "nearest" or text == "":
            continue
        _add(found, host, 0, "invalid_pixel_render_profile", f"Pixel render zoom_filter is {value!r}, expected nearest")
        break
    for ordinal, shot in enumerate(shots):
        if not _ordinary_landscape(shot) or _has_closeup_plate(shot):
            continue
        camera = shot.get("camera") if isinstance(shot.get("camera"), dict) else {}
        land = camera.get("landscape") if isinstance(camera.get("landscape"), dict) else {}
        zoom = land.get("zoom", 1)
        if isinstance(zoom, bool) or not isinstance(zoom, (int, float)) or zoom <= 1:
            continue
        _add(
            found, shot, ordinal, "invalid_pixel_render_profile",
            f"Ordinary landscape shot zooms to {zoom} without a closeup plate",
        )


def _stage_prop_ids(stage: dict, shots: list[dict]) -> set[str]:
    found: set[str] = set()
    props_map = stage.get("props")
    if isinstance(props_map, dict):
        for entry in props_map.values():
            if isinstance(entry, dict):
                pid = _safe_id(entry.get("prop_id") or entry.get("asset"))
                if pid:
                    found.add(pid)
            elif isinstance(entry, str):
                pid = _safe_id(entry)
                if pid:
                    found.add(pid)
    for shot in shots:
        for prop in shot.get("props") or []:
            if isinstance(prop, dict):
                pid = _safe_id(prop.get("prop_id") or prop.get("asset"))
                if pid:
                    found.add(pid)
        for ev in shot.get("events") or []:
            if isinstance(ev, dict):
                cv = _safe_id(ev.get("carry_variant"))
                if cv:
                    found.add(cv)
    return found


def _alpha_semi_count(path: Path) -> int:
    if not path.is_file():
        return 0
    try:
        from PIL import Image
        with Image.open(path) as im:
            hist = im.convert("RGBA").getchannel("A").histogram()
            return int(sum(hist[1:255]))
    except OSError:
        return 0


def _check_variant_thigh_integrity(
    char_id: str,
    char_doc: dict,
    base_path: Path,
    variant_path: Path,
    host: dict,
    found: list[dict],
) -> None:
    """Block carry/weapon variant sheets whose lower-body/thigh silhouette was eroded or truncated."""
    if not base_path.is_file() or not variant_path.is_file():
        return
    cell = char_doc.get("cell")
    foot = char_doc.get("foot")
    actions = char_doc.get("actions")
    if (
        not isinstance(cell, list) or len(cell) < 2
        or not isinstance(foot, list) or len(foot) < 2
        or not isinstance(actions, dict)
    ):
        return
    cw, ch = _num(cell[0]), _num(cell[1])
    foot_y = _num(foot[1])
    thigh_top = max(0, foot_y - 34)
    thigh_bot = min(ch, foot_y)
    if cw <= 0 or ch <= 0 or thigh_bot <= thigh_top + 4:
        return
    try:
        import numpy as np
        from PIL import Image
        base_a = np.asarray(Image.open(base_path).convert("RGBA"))[:, :, 3]
        var_a = np.asarray(Image.open(variant_path).convert("RGBA"))[:, :, 3]
    except OSError:
        return
    if base_a.shape != var_a.shape:
        return

    variant_name = variant_path.stem
    carry_map = char_doc.get("carry_actions") if isinstance(char_doc.get("carry_actions"), dict) else {}
    var_map = char_doc.get("variant_actions") if isinstance(char_doc.get("variant_actions"), dict) else {}
    checked_actions = set(carry_map.get(variant_name) or []) | set(var_map.get(variant_name) or [])
    if not checked_actions:
        checked_actions = {"idle", "walk", "run", "talk"}

    for act_name in sorted(checked_actions & {"idle", "walk", "run", "talk"}):
        spec = actions.get(act_name)
        if not isinstance(spec, dict):
            continue
        dirs = spec.get("directions") if isinstance(spec.get("directions"), dict) else {}
        side = dirs.get("side") if isinstance(dirs.get("side"), dict) else dirs.get("front")
        if not isinstance(side, dict) or type(side.get("row")) is not int:
            continue
        row = side["row"]
        frames = max(1, _num(spec.get("frames"), 1))
        y0, y1 = row * ch + thigh_top, row * ch + thigh_bot
        x1 = min(base_a.shape[1], frames * cw)
        if y1 > base_a.shape[0] or x1 <= 0:
            continue
        base_opaque = int((base_a[y0:y1, :x1] == 255).sum())
        var_opaque = int((var_a[y0:y1, :x1] == 255).sum())
        if base_opaque >= 20 and var_opaque < int(base_opaque * 0.72):
            _add(
                found,
                host,
                0,
                "corrupted_variant_silhouette",
                f"Character {char_id!r} variant {variant_name!r} action {act_name!r} loses lower-body/thigh "
                f"opaque pixels ({var_opaque}/{base_opaque})",
            )
            return


def _check_sprite_body_continuity(
    char_id: str,
    char_doc: dict,
    sheet_path: Path,
    label: str,
    host: dict,
    found: list[dict],
) -> None:
    """Block any character/variant sprite frame whose head, torso, or hips/legs are horizontally sheared or split."""
    if not sheet_path.is_file():
        return
    cell = char_doc.get("cell")
    actions = char_doc.get("actions")
    if not isinstance(cell, list) or len(cell) < 2 or not isinstance(actions, dict):
        return
    cw, ch = _num(cell[0]), _num(cell[1])
    if cw <= 0 or ch <= 0:
        return
    try:
        import numpy as np
        from PIL import Image
        arr = np.asarray(Image.open(sheet_path).convert("RGBA"))[:, :, 3] >= 128
    except OSError:
        return

    skip_actions = {"die", "fall", "slash", "slash_heavy", "hit", "stagger"}
    for act_name, spec in sorted(actions.items()):
        if act_name in skip_actions or not isinstance(spec, dict):
            continue
        dirs = spec.get("directions") if isinstance(spec.get("directions"), dict) else {}
        side = dirs.get("side") if isinstance(dirs.get("side"), dict) else dirs.get("front")
        if not isinstance(side, dict) or type(side.get("row")) is not int:
            continue
        row = side["row"]
        frames = max(1, _num(spec.get("frames"), 1))
        if (row + 1) * ch > arr.shape[0]:
            continue
        for f in range(frames):
            if (f + 1) * cw > arr.shape[1]:
                break
            frame_mask = arr[row * ch:(row + 1) * ch, f * cw:(f + 1) * cw]
            ys = np.nonzero(frame_mask.any(1))[0]
            if len(ys) < 16:
                continue
            top, bot = int(ys.min()), int(ys.max())
            span = bot - top + 1
            y0, y1 = top + 6, top + int(span * 0.72)
            for y in range(y0, y1):
                xs0 = np.nonzero(frame_mask[y - 1])[0]
                xs1 = np.nonzero(frame_mask[y])[0]
                if not len(xs0) or not len(xs1):
                    _add(
                        found,
                        host,
                        0,
                        "disconnected_character_body",
                        f"Character {char_id!r} ({label}) action {act_name!r} frame {f} has a horizontal gap at y={y}",
                    )
                    return
                ov = max(0, min(int(xs0.max()), int(xs1.max())) - max(int(xs0.min()), int(xs1.min())) + 1)
                narrow = min(int(xs0.max() - xs0.min() + 1), int(xs1.max() - xs1.min() + 1))
                if ov / max(1, narrow) < 0.60:
                    _add(
                        found,
                        host,
                        0,
                        "disconnected_character_body",
                        f"Character {char_id!r} ({label}) action {act_name!r} frame {f} shears upper/lower body at y={y} "
                        f"(overlap {ov}/{narrow}px)",
                    )
                    return


def _check_sprite_crispness(stage, library, cache, qc_report, shots, found) -> None:
    """Ensure every cast character, active variant, and stage prop uses binary-alpha crisp unbroken pixel art."""
    if library is None or _is_realism(stage, qc_report):
        return
    host = shots[0] if shots else {}
    used_props = _stage_prop_ids(stage, shots)

    seen_chars: set[str] = set()
    for _role, char_id in _cast_pairs(stage):
        token = _safe_id(char_id)
        if not token or token in seen_chars:
            continue
        seen_chars.add(token)
        char_dir = library / "characters" / token
        sheet_path = char_dir / "sheet.png"
        semi = _alpha_semi_count(sheet_path)
        if semi > 0:
            _add(
                found,
                host,
                0,
                "semi_transparent_sprite",
                f"Character {token!r} sheet.png has {semi} blurry/semi-transparent pixels (0 < alpha < 255)",
            )
        char_doc = _load_character(library, token, cache)
        _check_sprite_body_continuity(token, char_doc, sheet_path, "sheet.png", host, found)
        vdir = char_dir / "variants"
        if vdir.is_dir():
            for vpng in sorted(vdir.glob("*.png")):
                vname = vpng.stem
                if vname not in used_props:
                    continue
                vsemi = _alpha_semi_count(vpng)
                if vsemi > 0:
                    _add(
                        found,
                        host,
                        0,
                        "semi_transparent_sprite",
                        f"Character {token!r} variant {vname!r} has {vsemi} blurry/semi-transparent pixels (0 < alpha < 255)",
                    )
                _check_variant_thigh_integrity(token, char_doc, sheet_path, vpng, host, found)
                _check_sprite_body_continuity(token, char_doc, vpng, f"variants/{vpng.name}", host, found)

    for pid in sorted(used_props):
        prop_sheet = library / "props" / pid / "sheet.png"
        psemi = _alpha_semi_count(prop_sheet)
        if psemi > 0:
            _add(
                found,
                host,
                0,
                "semi_transparent_sprite",
                f"Prop {pid!r} sheet.png has {psemi} blurry/semi-transparent pixels (0 < alpha < 255)",
            )


def _check_art_family(stage, library, cache, shots, found) -> None:
    families: dict[str, list[str]] = {}
    for _role, char_id in _cast_pairs(stage):
        family = _load_character(library, char_id, cache).get("art_family")
        if isinstance(family, str) and family.strip():
            families.setdefault(family.strip(), []).append(char_id)
    if len(families) <= 1:
        return
    names = ", ".join(f"{family} ({', '.join(chars)})" for family, chars in families.items())
    host = shots[0] if shots else {}
    _add(found, host, 0, "mixed_art_family", f"Cast mixes art families: {names}")


def _holder(prop: dict):
    value = prop.get("holder")
    if value in (None, "", False):
        return None
    return str(value)


def _point(value):
    if isinstance(value, (list, tuple)) and len(value) >= 2 and not any(isinstance(part, bool) for part in value[:2]):
        if all(isinstance(part, (int, float)) for part in value[:2]):
            return [_num(value[0]), _num(value[1])]
    return None


def _event_frame(event: dict, shot: dict):
    if type(event.get("frame")) is int:
        return event["frame"]
    if type(event.get("offset")) is int:
        start = shot.get("start_frame")
        if type(start) is int:
            return start + event["offset"]
        return event["offset"]
    return None


def _prop_ids(prop: dict) -> set[str]:
    return {text for text in (str(prop.get("id") or ""), str(prop.get("prop_id") or ""), str(prop.get("asset") or "")) if text}


def _prop_state_at(prop: dict, shot: dict, frame: int):
    holder = _holder(prop)
    at = _point(prop.get("at"))
    names = _prop_ids(prop)
    for event in shot.get("events") or []:
        if not isinstance(event, dict):
            continue
        target = str(event.get("prop") or "")
        if target and target not in names:
            continue
        when = _event_frame(event, shot)
        if when is None or when > frame:
            continue
        op = str(event.get("op") or event.get("kind") or "")
        if op == "prop_take":
            holder = str(event.get("actor") or holder or "") or holder
            at = None
        elif op in {"prop_put", "prop_place"}:
            holder = None
            moved = _point(event.get("at"))
            if moved is not None:
                at = moved
        elif op == "prop_give":
            holder = str(event.get("to") or holder or "") or holder
            at = None
        elif op in _EXPLAIN_LEAVE_OPS:
            holder = None
            at = None
    return holder, at


def _is_holdable(prop: dict, stage: dict, library, cache, referenced: set[str]) -> bool:
    slot = str(prop.get("id") or "")
    asset = str(prop.get("prop_id") or prop.get("asset") or "")
    if prop.get("holdable") is True:
        return True
    catalog = stage.get("props")
    if isinstance(catalog, dict) and isinstance(catalog.get(slot), dict) and catalog[slot].get("holdable") is True:
        return True
    if slot in referenced or asset in referenced:
        return True
    if "cargo" in slot.lower() or "cargo" in asset.lower():
        return True
    for candidate in (asset, slot):
        if _load_prop(library, candidate, cache).get("holdable") is True:
            return True
    return False


def _tracked_ids(stage, library, cache, shots) -> set[str]:
    referenced = set()
    for shot in shots:
        for event in shot.get("events") or []:
            if isinstance(event, dict) and str(event.get("op") or event.get("kind") or "") in {"prop_take", "prop_put", "prop_place"}:
                token = str(event.get("prop") or "")
                if token:
                    referenced.add(token)
    found = set()
    for shot in shots:
        for prop in shot.get("props") or []:
            if isinstance(prop, dict) and _is_holdable(prop, stage, library, cache, referenced):
                slot = str(prop.get("id") or "")
                if slot:
                    found.add(slot)
    return found


def _explains(shot: dict, prop_id: str) -> bool:
    for event in shot.get("events") or []:
        if not isinstance(event, dict):
            continue
        op = str(event.get("op") or event.get("kind") or "")
        state = str(event.get("state") or "")
        target = event.get("prop")
        named = str(target or "") == prop_id
        unscoped = target in (None, "")
        if op in _EXPLAIN_PROP_OPS and named:
            return True
        if op in _EXPLAIN_LEAVE_OPS and (named or unscoped):
            return True
        if state in {"enter_seq", "exit_seq", "leave"} and (named or unscoped):
            return True
    return False


def _carried_into_vehicle(previous, shot, slot):
    holder = next((p.get("holder") for p in previous.get("props", [])
                   if isinstance(p, dict) and p.get("id") == slot), None)
    if not holder or any(a.get("id") == holder for a in shot.get("actors", [])):
        return False
    if not all(((shot.get(key) or {}).get("actors") or {}).get(holder, {}).get("held_prop") == slot
               for key in ("input_world_snapshot", "exit_world_snapshot")):
        return False
    doors = {p.get("id") for p in shot.get("props", []) if p.get("state") == "door_open"}
    return any(e.get("op") == "prop_state" and e.get("state") == "enter_seq"
               and e.get("prop") in doors for e in shot.get("events", []))


def _check_prop_uniqueness(stage, library, cache, shots, found) -> None:
    tracked = _tracked_ids(stage, library, cache, shots)
    if not tracked:
        return
    for ordinal, shot in enumerate(shots):
        props = [prop for prop in (shot.get("props") or []) if isinstance(prop, dict) and str(prop.get("id") or "") in tracked]
        span = _shot_span(shot)
        frames = range(span[0], span[1]) if span else (0,)
        flagged = set()
        for frame in frames:
            seen: dict[str, dict] = {}
            for prop in props:
                slot = str(prop.get("id") or "")
                holder, at = _prop_state_at(prop, shot, frame)
                bucket = seen.setdefault(slot, {"held": False, "ground": False, "holder": None})
                if holder and at is not None:
                    bucket["held"] = True
                    bucket["ground"] = True
                    bucket["holder"] = holder
                elif holder:
                    bucket["held"] = True
                    bucket["holder"] = holder
                elif at is not None:
                    bucket["ground"] = True
            for slot, bucket in seen.items():
                if slot in flagged or not (bucket["held"] and bucket["ground"]):
                    continue
                flagged.add(slot)
                who = bucket["holder"] or "an actor"
                _add(
                    found, shot, ordinal, "prop_uniqueness",
                    f"Prop {slot} is on the ground and held by {who} in the same frame",
                )
        if ordinal == 0:
            continue
        previous = shots[ordinal - 1]
        if previous.get("is_credits") or shot.get("is_credits"):
            continue
        left_scene = str(previous.get("scene_id") or "")
        right_scene = str(shot.get("scene_id") or "")
        if left_scene and right_scene and left_scene != right_scene:
            continue
        before = {str(prop.get("id") or "") for prop in (previous.get("props") or []) if isinstance(prop, dict)}
        after = {str(prop.get("id") or "") for prop in (shot.get("props") or []) if isinstance(prop, dict)}
        for slot in sorted(tracked & before - after):
            if _explains(previous, slot) or _explains(shot, slot) or _carried_into_vehicle(previous, shot, slot):
                continue
            _add(
                found, shot, ordinal, "prop_uniqueness",
                f"Prop {slot} disappears between {previous.get('id')} and {shot.get('id')} "
                "without prop_take, prop_put, prop_state, enter_seq, or leave",
            )


def _actor_is_active(actor: dict, shot: dict, captions: list[dict]) -> bool:
    actor_id = str(actor.get("id") or "")
    actions = []
    if actor.get("action"):
        actions.append(str(actor.get("action")))
    for track in actor.get("tracks") or []:
        if isinstance(track, dict) and track.get("action"):
            actions.append(str(track.get("action")))
    if any(action not in _IDLE for action in actions):
        return True
    for event in shot.get("events") or []:
        if not isinstance(event, dict) or not actor_id:
            continue
        if any(str(event.get(key) or "") == actor_id for key in ("actor", "target", "to", "from")):
            return True
    for cue in captions:
        if not _caption_overlaps_shot(cue, shot):
            continue
        claims = cue.get("claims") if isinstance(cue.get("claims"), dict) else {}
        speakers = {str(cue.get("speaker") or ""), str(claims.get("speaker") or "")}
        if actor_id and actor_id in speakers:
            return True
    return False


def _caption_overlaps_shot(cue: dict, shot: dict) -> bool:
    span = _shot_span(shot)
    start, end = cue.get("start_frame"), cue.get("end_frame")
    if span is None or type(start) is not int or type(end) is not int:
        return False
    return _ranges_overlap(start, end, span[0], span[1])


def _front_rects(occluders, foot_y: int) -> list[tuple[int, int, int, int]]:
    return [occ["rect"] for occ in occluders if foot_y <= occ["base_y"]]


def _check_foreground_occlusion(stage, library, cache, shots, captions, found) -> None:
    for ordinal, shot in enumerate(shots):
        if shot.get("is_credits"):
            continue
        scene = _load_scene(library, str(shot.get("scene_id") or ""), cache)
        occluders = _parse_occluders(scene)
        if not occluders:
            continue
        actors = [actor for actor in (shot.get("actors") or []) if isinstance(actor, dict) and actor.get("id")]
        span = _shot_span(shot)
        if not actors or span is None:
            continue
        active = [actor for actor in actors if _actor_is_active(actor, shot, captions)]
        if not active:
            continue
        master = _master_size(scene)
        metas = {str(actor["id"]): _load_character(library, _actor_char_id(stage, actor), cache) for actor in actors}
        worst: dict[str, tuple[float, list[str]]] = {}
        for frame in _samples(*span):
            poses = {str(actor["id"]): _pose(actor, frame, shot) for actor in actors}
            view = _window(shot, frame, master, poses)
            for actor in active:
                aid = str(actor["id"])
                x, y, _action, _facing = poses[aid]
                body = _body_box(x, y, metas.get(aid) or {})
                if _intersect(body, view) is None:
                    continue
                rects = _front_rects(occluders, y)
                ratio = _coverage(body, rects)
                names = [occ["id"] for occ in occluders if y <= occ["base_y"] and _intersect(body, occ["rect"])]
                previous = worst.get(aid)
                if previous is None or ratio > previous[0]:
                    worst[aid] = (ratio, names)
        for actor in active:
            aid = str(actor["id"])
            if aid not in worst or worst[aid][0] <= OCCLUSION_MAX:
                continue
            ratio, names = worst[aid]
            shown = ", ".join(names) or "occluder"
            _add(
                found, shot, ordinal, "actor_occluded_by_foreground",
                f"Actor {aid} is behind foreground {shown} with {ratio:.0%} of the body covered (limit 30%)",
            )


def _shots_for_claim(shots, cue, claims) -> list[tuple[int, dict]]:
    claimed = str(claims.get("shot_id") or "").strip()
    chosen = []
    for ordinal, shot in enumerate(shots):
        if claimed:
            if str(shot.get("id") or "") == claimed:
                chosen.append((ordinal, shot))
            continue
        if _caption_overlaps_shot(cue, shot):
            chosen.append((ordinal, shot))
    return chosen


def _claim_frames(cue, shot) -> list[int]:
    span = _shot_span(shot)
    start, end = cue.get("start_frame"), cue.get("end_frame")
    if span is None or type(start) is not int or type(end) is not int:
        return []
    lo, hi = max(start, span[0]), min(end, span[1])
    return _samples(lo, hi)


def _find_actor(actors, token: str):
    for actor in actors:
        if str(actor.get("id") or "") == token or str(actor.get("char_id") or "") == token:
            return actor
    return None


def _find_prop(props, token: str):
    for prop in props:
        names = _prop_ids(prop)
        if token in names:
            return prop
    return None


def _event_frame_in(event, shot, lo, hi) -> bool:
    when = _event_frame(event, shot)
    if when is None:
        return True
    return lo <= when <= hi


def _track_overlaps(track: dict, shot: dict, lo: int, hi: int) -> bool:
    start = track.get("start_frame", shot.get("start_frame"))
    end = track.get("end_frame", shot.get("end_frame"))
    if type(start) is not int:
        start = shot.get("start_frame") if type(shot.get("start_frame")) is int else lo
    if type(end) is not int:
        end = shot.get("end_frame") if type(shot.get("end_frame")) is int else hi + 1
    return start <= hi and end > lo


_CLAIM_EVENT_ALIASES: dict[str, set[str]] = {
    "strike": {"strike", "slash_arc", "slash", "parry", "hit_sparks", "hit"},
    "duel": {"duel", "slash_arc", "slash", "parry", "hit_sparks", "die"},
    "shoot": {"shoot", "muzzle_flash", "shoot_rifle"},
    "enter": {"enter", "enter_seq", "walk", "run"},
    "arrive": {"arrive", "walk", "run", "vehicle_dismount"},
    "leave": {"leave", "exit_seq", "walk", "run", "vehicle_mount"},
    "pickup": {"pickup", "pickup_low", "prop_take"},
    "kneel": {"kneel", "kneel_down"},
    "use": {"use", "prop_state"},
}


def _event_present(shots, token: str, lo: int, hi: int) -> bool:
    folded = token.strip().casefold()
    if not folded:
        return True
    accepted = _CLAIM_EVENT_ALIASES.get(folded, {folded})
    window_lo, window_hi = lo - EVENT_PAD, hi + EVENT_PAD
    for shot in shots:
        span = _shot_span(shot)
        if span is None or not _ranges_overlap(window_lo, window_hi + 1, span[0], span[1]):
            continue
        if (folded in {"vista", "tableau"} and shot.get("view_kind") == folded
                and shot.get("camera", {}).get("landscape", {}).get("fit") and shot.get("scene_id")):
            return True
        shot_lo, shot_hi = min(window_lo, span[0]), max(window_hi, span[1] - 1)
        for event in shot.get("events") or []:
            if not isinstance(event, dict) or not _event_frame_in(event, shot, shot_lo, shot_hi):
                continue
            op_val = event.get("op")
            st_val = event.get("state")
            compound = f"{op_val}:{st_val}" if isinstance(op_val, str) and isinstance(st_val, str) else None
            values = (op_val, event.get("kind"), event.get("action"), st_val, compound)
            if any(isinstance(value, str) and value.strip().casefold() in accepted for value in values):
                return True
        for actor in shot.get("actors") or []:
            if not isinstance(actor, dict):
                continue
            if isinstance(actor.get("action"), str) and actor["action"].strip().casefold() in accepted:
                return True
            for track in actor.get("tracks") or []:
                if not isinstance(track, dict):
                    continue
                action = track.get("action")
                if isinstance(action, str) and action.strip().casefold() in accepted and _track_overlaps(track, shot, shot_lo, shot_hi):
                    return True
    return False


def _check_caption_claims(stage, library, cache, shots, captions, found) -> None:
    for cue in captions:
        claims = cue.get("claims")
        if not isinstance(claims, dict):
            continue
        start, end = cue.get("start_frame"), cue.get("end_frame")
        if type(start) is not int or type(end) is not int or end <= start:
            continue
        hosts = _shots_for_claim(shots, cue, claims)
        host_shot, host_ordinal = (hosts[0][1], hosts[0][0]) if hosts else ({}, 0)
        speaker = str(claims.get("speaker") or "").strip()
        visible = claims.get("visible") if isinstance(claims.get("visible"), list) else []
        held = claims.get("held") if isinstance(claims.get("held"), dict) else {}
        event = claims.get("event")
        event_name = event.strip() if isinstance(event, str) else ""
        if speaker or visible or held:
            # Every sampled frame in the caption window has to satisfy the claim.
            speaker_ok = True
            visible_ratio: dict[str, float | None] = {str(token): None for token in visible if str(token).strip()}
            held_ok = {
                str(actor): True
                for actor, prop in held.items()
                if str(actor).strip() and str(prop).strip()
            }
            saw_frame = False
            for _ordinal, shot in hosts:
                frames = _claim_frames(cue, shot)
                if not frames:
                    continue
                scene = _load_scene(library, str(shot.get("scene_id") or ""), cache)
                occluders = _parse_occluders(scene)
                master = _master_size(scene)
                actors = [actor for actor in (shot.get("actors") or []) if isinstance(actor, dict)]
                props = [prop for prop in (shot.get("props") or []) if isinstance(prop, dict)]
                metas = {str(actor.get("id") or ""): _load_character(library, _actor_char_id(stage, actor), cache) for actor in actors}
                prop_metas = {}
                for prop in props:
                    asset = str(prop.get("prop_id") or prop.get("id") or "")
                    prop_metas[id(prop)] = _load_prop(library, asset, cache)
                for frame in frames:
                    saw_frame = True
                    poses = {str(actor.get("id") or ""): _pose(actor, frame, shot) for actor in actors if actor.get("id")}
                    view = _window(shot, frame, master, poses)
                    if speaker:
                        actor = _find_actor(actors, speaker)
                        in_frame = False
                        if actor is not None and str(actor.get("id") or "") in poses:
                            x, y, _action, _facing = poses[str(actor.get("id"))]
                            body = _body_box(x, y, metas.get(str(actor.get("id")), {}))
                            in_frame = _visible_fraction(body, view, []) >= SPEAKER_MIN
                        if not in_frame:
                            speaker_ok = False
                    for token in list(visible_ratio):
                        ratio = _token_visible_ratio(token, actors, props, poses, metas, prop_metas, view, occluders, shot, frame)
                        previous = visible_ratio[token]
                        if event_name.casefold() in {"enter", "leave", "arrive"}:
                            visible_ratio[token] = ratio if previous is None else max(previous, ratio)
                        else:
                            visible_ratio[token] = ratio if previous is None else min(previous, ratio)
                    for actor_id, prop_id in held.items():
                        actor_key, prop_key = str(actor_id).strip(), str(prop_id).strip()
                        if not actor_key or not prop_key or not held_ok.get(actor_key, False):
                            continue
                        # A pickup is visible on the ground before contact. Only
                        # the post-contact frames can establish possession.
                        if event_name == "prop_take" and any(
                            e.get("op") == "prop_take" and e.get("actor") == actor_key
                            and e.get("prop") == prop_key and frame < e["frame"] < cue["end_frame"]
                            for e in shot.get("events", []) if type(e.get("frame")) is int
                        ):
                            continue
                        if not _held_ok(actor_key, prop_key, actors, props, poses, metas, prop_metas, shot, frame):
                            held_ok[actor_key] = False
            if speaker and (not saw_frame or not speaker_ok):
                _add(found, host_shot, host_ordinal, "caption_speaker_offscreen", f"Speaker {speaker} is outside the landscape frame during the caption", claims)
            for token, ratio in visible_ratio.items():
                shown = 0.0 if ratio is None else ratio
                if shown + 1e-9 < VISIBLE_MIN:
                    _add(
                        found, host_shot, host_ordinal, "caption_claim_not_visible",
                        f"Claimed visible {token} shows {shown:.0%} of its bounds (need {VISIBLE_MIN:.0%})",
                        claims,
                    )
            for actor_id, prop_id in held.items():
                actor_key, prop_key = str(actor_id).strip(), str(prop_id).strip()
                if actor_key and prop_key and (not saw_frame or not held_ok.get(actor_key, False)):
                    _add(
                        found, host_shot, host_ordinal, "caption_claim_not_held",
                        f"Caption claims {actor_key} holds {prop_key}, but the prop is on the ground and does not cover the hand",
                        claims,
                    )
        if event_name and not _event_present(shots, event_name, start, end - 1):
            _add(
                found, host_shot, host_ordinal, "caption_claim_event_missing",
                f"Caption claims event {event_name}, but no matching shot event or actor action falls within ±{EVENT_PAD} frames",
                claims,
            )


def _token_visible_ratio(token, actors, props, poses, metas, prop_metas, view, occluders, shot, frame) -> float:
    actor = _find_actor(actors, token)
    if actor is not None and str(actor.get("id") or "") in poses:
        x, y, _action, _facing = poses[str(actor.get("id"))]
        body = _body_box(x, y, metas.get(str(actor.get("id")), {}))
        return _visible_fraction(body, view, _front_rects(occluders, y))
    prop = _find_prop(props, token)
    if prop is None:
        return 0.0
    anchor, foot_y = _prop_anchor(prop, actors, poses, metas, prop_metas, shot, frame)
    if anchor is None:
        return 0.0
    box = _prop_box(prop_metas.get(id(prop), {}), anchor[0], anchor[1])
    return _visible_fraction(box, view, _front_rects(occluders, foot_y))


def _prop_anchor(prop, actors, poses, metas, prop_metas, shot, frame):
    holder, at = _prop_state_at(prop, shot, frame)
    if holder and holder in poses:
        x, y, action, facing = poses[holder]
        return _hand_world(metas.get(holder, {}), action, facing, x, y), y
    if at is not None:
        return (at[0], at[1]), at[1]
    return None, 0


def _held_ok(actor_id, prop_id, actors, props, poses, metas, prop_metas, shot, frame) -> bool:
    prop = _find_prop(props, prop_id)
    if prop is None or actor_id not in poses:
        return False
    holder, at = _prop_state_at(prop, shot, frame)
    if holder == actor_id:
        return True
    anchor, _foot = _prop_anchor(prop, actors, poses, metas, prop_metas, shot, frame)
    if anchor is None:
        return False
    x, y, action, facing = poses[actor_id]
    hand = _hand_world(metas.get(actor_id, {}), action, facing, x, y)
    box = _prop_box(prop_metas.get(id(prop), {}), anchor[0], anchor[1])
    return _covers_point(box, hand)
