"""Unattended physics QC for a compiled pixel stage.

Catches two delivery blockers before any frame is accepted:

* ``wall_clip`` — a foot planted through a walled side of the set.
  A side is walled when ``walk_x`` is inset more than 32 px from the master
  (``walk_x[0] > 32`` on the left, ``walk_x[1] < size[0] - 32`` on the right).
  An x past that wall by more than 4 px is an error. Open streets, where
  ``walk_x`` sits on the master edge, may enter from off-screen.

* ``body_clip`` — two living actors on the same lane standing in each other's
  bodies, or holding a drawn weapon inside an armed standoff.
  Samples are each track's start, midpoint, and end. Dead, downed, mounted,
  and gore bodies are ignored. Pairs more than 14 px apart in y are different
  lanes. Frames where either actor is in a contact action (a slash, a parry,
  a hit) are the fight, not a clip.

Tracks use ``start_frame``/``end_frame`` (the compiled stage), ``start``/``end``,
or a ``duration``/``frames`` run on from the shot start.

CLI: ``python qc_staging_physics.py <stage.json> [--library DIR] [--strict]``
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WEAPONS_PATH = ROOT / "weapons.json"

# A walk band inset further than this from the master edge is a wall, not an entrance.
WALL_INSET = 32
# Feet may sit this far into the wall before it counts as clipping.
WALL_SLOP = 4
# Actors further apart than this in y are on different lanes.
LANE_DY = 14
UNARMED_GAP = 54
ARMED_GAP = 68

# Contact actions. A frame where either actor is playing one is a clash, not a clip.
COMBAT_CONTACT = {
    "slash",
    "parry",
    "hit",
    "die",
    "knockback",
    "clinch",
    "dodge_back",
    "kick",
    "punch",
    "throw",
}
MOUNT_ACTIONS = {"ride", "riding", "mounted"}

_WEAPONS: dict | None = None


def _num(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value, default: int) -> int:
    number = _num(value)
    if number is None:
        return default
    return int(number)


def _public_num(value):
    number = float(value)
    if number.is_integer():
        return int(number)
    return round(number, 3)


def _round1(value):
    number = round(float(value), 1)
    if float(number).is_integer():
        return int(number)
    return number


def _load_weapons() -> dict:
    global _WEAPONS
    if _WEAPONS is not None:
        return _WEAPONS
    if not WEAPONS_PATH.is_file():
        _WEAPONS = {}
        return _WEAPONS
    try:
        data = json.loads(WEAPONS_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        data = {}
    _WEAPONS = data if isinstance(data, dict) else {}
    return _WEAPONS


def _weapon_spec(prop_id: str) -> dict | None:
    if not prop_id:
        return None
    catalog = _load_weapons()
    for entry in catalog.get("match") or []:
        if not isinstance(entry, (list, tuple)) or len(entry) < 2:
            continue
        pattern, name = str(entry[0]), str(entry[1])
        try:
            matched = re.search(pattern, prop_id)
        except re.error:
            matched = pattern in prop_id
        if not matched:
            continue
        raw = (catalog.get("kinds") or {}).get(name) or {}
        spec = dict(raw) if isinstance(raw, dict) else {}
        spec["kind"] = name
        return spec
    return None


def _library_root(stage: dict, library_dir: Path | None) -> Path:
    if library_dir is not None:
        return Path(library_dir)
    raw = stage.get("library") if isinstance(stage, dict) else None
    if isinstance(raw, str) and raw.strip():
        candidate = Path(raw)
        if candidate.is_dir():
            return candidate
    return ROOT / "library"


def _read_json(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _load_scene(library: Path, scene_id: str, cache: dict) -> dict | None:
    if scene_id in cache:
        return cache[scene_id]
    scene = _read_json(library / "scenes" / scene_id / "scene.json")
    cache[scene_id] = scene
    return scene


def _load_prop(library: Path, prop_id: str, cache: dict) -> dict:
    if prop_id in cache:
        return cache[prop_id]
    prop = _read_json(library / "props" / prop_id / "prop.json") or {}
    cache[prop_id] = prop
    return prop


def _walls(scene: dict | None) -> dict:
    """Left/right wall x, or None when that side is an open entrance."""
    empty = {"left": None, "right": None, "template": None}
    if not isinstance(scene, dict):
        return empty
    size = scene.get("size") if isinstance(scene.get("size"), (list, tuple)) else None
    width = _num(size[0]) if size and len(size) >= 1 else None
    walk = scene.get("walk_x") if isinstance(scene.get("walk_x"), (list, tuple)) else None
    left = _num(walk[0]) if walk and len(walk) >= 1 else None
    right = _num(walk[1]) if walk and len(walk) >= 2 else None
    return {
        "left": left if left is not None and left > WALL_INSET else None,
        "right": right if right is not None and width is not None and right < width - WALL_INSET else None,
        "template": scene.get("template"),
    }


def _xy(point) -> tuple[float, float] | None:
    if isinstance(point, (list, tuple)) and point:
        x = _num(point[0])
        if x is None:
            return None
        y = _num(point[1]) if len(point) > 1 else 0.0
        if y is None:
            y = 0.0
        return x, y
    return None


def _track_span(track: dict, cursor: int, shot_end: int) -> tuple[int, int]:
    """Absolute frame span. Compiled stages use start_frame/end_frame.

    ``start``/``end`` and a sequential ``duration`` (or ``frames``) are accepted
    so a hand-built or older track list still lines up.
    """
    if "start_frame" in track or "end_frame" in track:
        start = _as_int(track.get("start_frame"), cursor)
        end = _as_int(track.get("end_frame"), start)
        return start, end
    if "start" in track or "end" in track:
        start = _as_int(track.get("start"), cursor)
        end = _as_int(track.get("end"), start)
        return start, end
    for key in ("duration", "frames", "len"):
        if key in track:
            length = _as_int(track.get(key), 0)
            return cursor, cursor + max(0, length)
    return cursor, shot_end


def _iter_spans(actor: dict, shot: dict) -> list[tuple[dict, int, int]]:
    cursor = _as_int(shot.get("start_frame"), 0)
    shot_end = _as_int(shot.get("end_frame"), cursor)
    spans = []
    for track in actor.get("tracks") or []:
        if not isinstance(track, dict):
            continue
        start, end = _track_span(track, cursor, shot_end)
        if end < start:
            end = start
        spans.append((track, start, end))
        cursor = end
    return spans


def _sample_frames(start: int, end: int) -> list[int]:
    """Track boundaries and the midpoint frame."""
    if end <= start:
        return [start]
    return sorted({start, start + (end - start) // 2, end - 1, end})


def _shot_id(shot: dict) -> str:
    return str(shot.get("id") or shot.get("shot_id") or "")


def _asset_id(prop: dict, stage: dict) -> str:
    if prop.get("prop_id"):
        return str(prop["prop_id"])
    inst = str(prop.get("id") or "")
    catalog = stage.get("props") if isinstance(stage.get("props"), dict) else {}
    meta = catalog.get(inst) if isinstance(catalog, dict) else None
    if isinstance(meta, dict) and meta.get("prop_id"):
        return str(meta["prop_id"])
    return inst


def _resolve_name(name: str, stage: dict) -> str:
    catalog = stage.get("props") if isinstance(stage.get("props"), dict) else {}
    meta = catalog.get(name) if isinstance(catalog, dict) else None
    if isinstance(meta, dict) and meta.get("prop_id"):
        return str(meta["prop_id"])
    return str(name)


def _explicit_holding(track: dict, actor: dict, stage: dict) -> list[str]:
    raw = track.get("holding", actor.get("holding"))
    if raw in (None, "", False):
        return []
    values = raw if isinstance(raw, (list, tuple)) else [raw]
    names = []
    for item in values:
        if item in (None, "", False):
            continue
        names.append(_resolve_name(str(item), stage))
    return names


def _prop_table(shot: dict, stage: dict) -> list[dict]:
    rows = []
    for prop in shot.get("props") or []:
        if not isinstance(prop, dict) or not prop.get("id"):
            continue
        rows.append({
            "id": str(prop.get("id")),
            "holder": None if prop.get("holder") in (None, "") else str(prop.get("holder")),
            "pocket": bool(prop.get("pocket") or prop.get("hidden") or prop.get("hide")),
            "mount": bool(prop.get("mount") or prop.get("mounted") or prop.get("riding")),
            "asset": _asset_id(prop, stage),
            "gore": bool(prop.get("gore")) or str(prop.get("role") or prop.get("kind") or "") == "gore",
        })
    return rows


def _apply_prop_events(rows: list[dict], shot: dict, frame: int) -> None:
    events = [
        event for event in (shot.get("events") or [])
        if isinstance(event, dict) and isinstance(event.get("frame"), int) and event["frame"] <= frame
    ]
    events.sort(key=lambda event: int(event["frame"]))
    by_id = {row["id"]: row for row in rows}
    for event in events:
        op = event.get("op")
        prop_id = event.get("prop")
        row = by_id.get(str(prop_id)) if prop_id is not None else None
        if op == "vehicle_mount":
            actor = event.get("actor")
            if row is not None and actor:
                row["holder"] = str(actor)
                row["mount"] = True
            elif actor:
                rows.append({
                    "id": str(prop_id or actor),
                    "holder": str(actor),
                    "pocket": False,
                    "mount": True,
                    "asset": str(prop_id or ""),
                    "gore": False,
                })
                by_id[str(prop_id or actor)] = rows[-1]
            continue
        if row is None:
            continue
        if op == "vehicle_dismount":
            row["mount"] = False
            row["holder"] = None
        elif op == "prop_give":
            dest = event.get("to")
            row["holder"] = str(dest) if dest else None
            row["pocket"] = False
        elif op == "prop_take":
            actor = event.get("actor")
            row["holder"] = str(actor) if actor else row["holder"]
            row["pocket"] = False
        elif op == "prop_place":
            row["holder"] = None
            row["pocket"] = False


def _held_assets(rows: list[dict], actor_id: str) -> list[str]:
    found = []
    for row in rows:
        if row["holder"] != actor_id or row["pocket"] or row["mount"] or row["gore"]:
            continue
        if row["asset"]:
            found.append(row["asset"])
    return found


def _mounted_ids(rows: list[dict]) -> set[str]:
    return {row["holder"] for row in rows if row["holder"] and row["mount"]}


def _is_drawn_melee(prop_id: str, library: Path, props: dict) -> bool:
    """A weapon out of its sheath: a blade or a natural weapon, not a pocketed phone."""
    spec = _weapon_spec(prop_id)
    if spec is not None:
        if spec.get("natural") or spec.get("type") == "blade":
            return True
        return False
    prop = _load_prop(library, prop_id, props)
    if str(prop.get("role") or "") != "weapon":
        return False
    weapon = prop.get("weapon") if isinstance(prop.get("weapon"), dict) else {}
    if weapon.get("type") == "gun":
        return False
    return True


def _armed_stance(action: str) -> bool:
    return action == "aim" or action.startswith("aim_") or action == "draw_weapon"


def _pose_at(track: dict, start: int, end: int, frame: int) -> tuple[float, float, float]:
    origin = _xy(track.get("from")) or (0.0, 0.0)
    dest = _xy(track.get("to")) or origin
    span = end - start
    if frame >= end or span <= 0:
        u = 1.0
    elif frame <= start:
        u = 0.0
    else:
        u = (frame - start) / float(span)
    x = origin[0] + (dest[0] - origin[0]) * u
    y = origin[1] + (dest[1] - origin[1]) * u
    return x, y, u


def _still(track: dict) -> bool:
    origin = _xy(track.get("from"))
    dest = _xy(track.get("to")) or origin
    if origin is None or dest is None:
        return False
    return origin[0] == dest[0]


def _lookup(spans: list[tuple[dict, int, int]], frame: int) -> tuple[dict, int, int] | None:
    """The track that owns ``frame``. An exclusive end uses the track that finishes there."""
    if not spans:
        return None
    for track, start, end in spans:
        if start <= frame < end:
            return track, start, end
    finished = None
    for item in spans:
        if item[2] <= frame:
            finished = item
    if finished is not None:
        return finished
    return spans[0]


def _skip_body(actor: dict, track: dict, action: str, mounted: bool) -> bool:
    pose = str(track.get("pose") or actor.get("pose") or "")
    if action == "die" or pose == "down":
        return True
    if track.get("gore") or actor.get("gore"):
        return True
    if str(actor.get("role") or actor.get("kind") or "") == "gore":
        return True
    if action in MOUNT_ACTIONS or mounted:
        return True
    if track.get("mounted") or track.get("riding") or actor.get("mounted") or actor.get("riding"):
        return True
    return False


def _consider(found: dict, order: list, error: dict) -> None:
    kind = error["kind"]
    if kind == "wall_clip":
        key = (error["shot_id"], (error["actor_id"],), kind, error["side"])
        worse = _public_num(error["wall_x"]) - _public_num(error["x"])
        if error["side"] == "right":
            worse = _public_num(error["x"]) - _public_num(error["wall_x"])
    else:
        pair = tuple(sorted(str(name) for name in error.get("actors") or []))
        key = (error["shot_id"], pair, kind)
        worse = -float(error.get("dist_px") or 0)
    previous = found.get(key)
    if previous is None:
        found[key] = (worse, error)
        order.append(key)
        return
    if worse > previous[0]:
        found[key] = (worse, error)


def _audit_walls(shot_id: str, actor_id: str, spans, walls: dict, found: dict, order: list) -> None:
    left, right = walls.get("left"), walls.get("right")
    if left is None and right is None:
        return
    for track, _start, _end in spans:
        action = str(track.get("action") or "")
        points = []
        origin = _xy(track.get("from"))
        dest = _xy(track.get("to"))
        if origin is not None:
            points.append(origin[0])
        if dest is not None:
            points.append(dest[0])
        for x in points:
            if left is not None and x < left - WALL_SLOP:
                _consider(found, order, {
                    "kind": "wall_clip",
                    "side": "left",
                    "shot_id": shot_id,
                    "actor_id": actor_id,
                    "x": _public_num(x),
                    "wall_x": _public_num(left),
                    "action": action,
                })
            if right is not None and x > right + WALL_SLOP:
                _consider(found, order, {
                    "kind": "wall_clip",
                    "side": "right",
                    "shot_id": shot_id,
                    "actor_id": actor_id,
                    "x": _public_num(x),
                    "wall_x": _public_num(right),
                    "action": action,
                })


def _audit_bodies(shot: dict, stage: dict, library: Path, prop_cache: dict, found: dict, order: list) -> None:
    shot_id = _shot_id(shot)
    roster = []
    frames: set[int] = set()
    for actor in shot.get("actors") or []:
        if not isinstance(actor, dict):
            continue
        spans = _iter_spans(actor, shot)
        if not spans:
            continue
        roster.append((actor, spans))
        for _track, start, end in spans:
            frames.update(_sample_frames(start, end))
    if len(roster) < 2 or not frames:
        return
    base_rows = _prop_table(shot, stage)
    for frame in sorted(frames):
        rows = [dict(row) for row in base_rows]
        _apply_prop_events(rows, shot, frame)
        mounted = _mounted_ids(rows)
        poses = []
        for actor, spans in roster:
            located = _lookup(spans, frame)
            if located is None:
                continue
            track, start, end = located
            action = str(track.get("action") or actor.get("action") or "idle")
            actor_id = str(actor.get("id") or "")
            if _skip_body(actor, track, action, actor_id in mounted):
                continue
            x, y, _u = _pose_at(track, start, end, frame)
            holding = _explicit_holding(track, actor, stage) + _held_assets(rows, actor_id)
            poses.append({
                "id": actor_id,
                "x": x,
                "y": y,
                "action": action,
                "still": _still(track),
                "armed": _armed_stance(action) or any(
                    _is_drawn_melee(name, library, prop_cache) for name in holding
                ),
            })
        for index, left in enumerate(poses):
            for right in poses[index + 1:]:
                if abs(left["y"] - right["y"]) > LANE_DY:
                    continue
                if left["action"] in COMBAT_CONTACT or right["action"] in COMBAT_CONTACT:
                    continue
                min_dist = ARMED_GAP if left["still"] and right["still"] and (left["armed"] or right["armed"]) else UNARMED_GAP
                dist = abs(left["x"] - right["x"])
                if dist >= min_dist:
                    continue
                _consider(found, order, {
                    "kind": "body_clip",
                    "shot_id": shot_id,
                    "frame": int(frame),
                    "actors": [left["id"], right["id"]],
                    "dist_px": _round1(dist),
                    "min_px": min_dist,
                    "actions": [left["action"], right["action"]],
                })


def audit_stage_physics(stage: dict, library_dir: Path | None = None, *, strict: bool = False) -> dict:
    """Return ``ok`` False when any wall clip or body clip is present.

    ``strict`` also fails when a shot names a scene whose ``scene.json`` cannot be read.
    Wall and body checks still run for every scene that does load.
    """
    if not isinstance(stage, dict):
        return {
            "ok": False,
            "shots_checked": 0,
            "wall_clip_count": 0,
            "body_clip_count": 0,
            "errors": [{"kind": "bad_stage"}],
        }
    library = _library_root(stage, library_dir)
    shots = stage.get("shots") if isinstance(stage.get("shots"), list) else []
    scenes: dict = {}
    props: dict = {}
    found: dict = {}
    order: list = []
    for shot in shots:
        if not isinstance(shot, dict):
            continue
        shot_id = _shot_id(shot)
        scene_id = shot.get("scene_id")
        scene = None
        if isinstance(scene_id, str) and scene_id:
            scene = _load_scene(library, scene_id, scenes)
            if scene is None and strict:
                _consider(found, order, {
                    "kind": "missing_scene",
                    "shot_id": shot_id,
                    "scene_id": scene_id,
                })
        walls = _walls(scene)
        for actor in shot.get("actors") or []:
            if not isinstance(actor, dict):
                continue
            spans = _iter_spans(actor, shot)
            _audit_walls(shot_id, str(actor.get("id") or ""), spans, walls, found, order)
        _audit_bodies(shot, stage, library, props, found, order)
    errors = [found[key][1] for key in order]
    wall_clip_count = sum(1 for item in errors if item.get("kind") == "wall_clip")
    body_clip_count = sum(1 for item in errors if item.get("kind") == "body_clip")
    return {
        "ok": len(errors) == 0,
        "shots_checked": len(shots),
        "wall_clip_count": wall_clip_count,
        "body_clip_count": body_clip_count,
        "errors": errors,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit a stage for wall clipping and body clipping")
    parser.add_argument("stage", type=Path, help="path to stage.json")
    parser.add_argument("--library", type=Path, default=None, help="asset library (scenes/, props/)")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="also fail when a shot's scene.json cannot be read",
    )
    args = parser.parse_args(argv)
    stage = json.loads(args.stage.read_text(encoding="utf-8-sig"))
    report = audit_stage_physics(stage, args.library, strict=args.strict)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
