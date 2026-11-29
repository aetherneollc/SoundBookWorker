#!/usr/bin/env python3
"""M7.9 director intermediate representation.

Pipeline:

    Script -> StoryBeat -> ScenePlan -> Storyboard -> ShotPlan
           -> PerformancePlan -> LightingPlan -> RenderPlan

Every stage is written under ``<work_dir>/ir/`` and checked against the
Draft 2020-12 schemas in ``configs/schemas/``.  Blocking positions come from
``set_designer`` anchors and walk paths.  Camera positions come from
``cinematic_director``.  A later pass can rebuild one stage, or one shot,
without regenerating the rest of the episode.
"""
from __future__ import annotations

import copy
import json
import math
import re
from pathlib import Path
from typing import Any, Iterable, Mapping

from renderer.cinematic_director import (
    CinematicDirector,
    focal_length_for_shot,
    focal_length_to_vfov,
)
from renderer.m7.art_director import load_style_template
from renderer.m7.lighting_director import LightingDirector
from renderer.m7.performance_director import PerformanceDirector
from renderer.m7.set_designer import (
    CinematicSetDesigner,
    _find_walk_path,
    _obstacles_from_spec,
    _parse_bounds,
)

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = ROOT / "configs" / "schemas"
PROFILE_DIR = ROOT / "configs" / "render_profiles"
# Chest-height socket in front of insert_stand. The core's roof ModuleSlot sits
# at y=3.65, which a standing hand cannot reach (the 2.32 m insertion miss).
# Actor-to-socket distance. Must stay inside 0.55–0.65 m, matching sample_30s.
# 0.55 m is the near end of that band so a standing arm can seat the module.
SOCKET_STANDOFF_M = 0.55
SOCKET_HEIGHT_M = 1.20

PRIME_FOCALS_MM: tuple[int, ...] = (18, 24, 28, 35, 45, 50, 75, 85, 100)
SCHEMA_SHOT_SIZES = (
    "establishing",
    "wide",
    "full",
    "medium",
    "over_the_shoulder",
    "close_up",
    "insert",
)
SOLVER_SHOT_CYCLE = (
    "establishing",
    "wide",
    "tracking",
    "two_shot",
    "medium",
    "over_the_shoulder",
    "close_up",
    "reaction",
    "insert",
)
SOLVER_TO_SCHEMA_SIZE = {
    "establishing": "establishing",
    "wide": "wide",
    "tracking": "full",
    "two_shot": "medium",
    "medium": "medium",
    "over_the_shoulder": "over_the_shoulder",
    "close_up": "close_up",
    "reaction": "close_up",
    "insert": "insert",
    "extreme_close_up": "close_up",
    "full": "full",
}
SIZE_TO_FOCAL = {
    "establishing": 24,
    "wide": 28,
    "full": 35,
    "medium": 45,
    "over_the_shoulder": 50,
    "close_up": 85,
    "insert": 85,
}
# Full-frame 36mm gate, 16:9. Godot's vertical FOV is 2 * atan(sensor_h / (2 * focal)).
SENSOR_WIDTH_MM = 36.0
SENSOR_HEIGHT_MM = 20.25
ALERT_RED = "#EF4237"
NORMAL_CYAN = "#44C8E2"
# Shot 07 holds the cyan bay, then the core and state practicals slam to red.
ALERT_ONSET_DELAY_S = 0.6
GAIT_CYCLE = (
    "walk",
    "brisk_walk",
    "careful_walk",
    "heavy_walk",
    "slow_walk",
    "stand",
)
REPAIR_HANDLERS = {
    "character_ugly": "repair_character_asset",
    "set_empty": "repair_set_density",
    "materials_messy": "repair_materials",
    "lighting_fail": "repair_lighting",
    "framing_fail": "repair_framing",
    "motion_fail": "repair_motion",
    "interaction_fail": "repair_interaction",
    "narrative_fail": "repair_narrative",
}
STAGE_FILES = {
    "story_beats": "01_story_beats.json",
    "scene_plans": "02_scene_plans.json",
    "storyboard": "03_storyboard.json",
    "shot_plans": "04_shot_plans.json",
    "performance_plans": "05_performance_plans.json",
    "lighting_plans": "06_lighting_plans.json",
    "render_plan": "07_render_plan.json",
}
STAGE_SCHEMA = {
    "story_beats": ("story_beat", "list"),
    "scene_plans": ("scene_plan", "list"),
    "storyboard": ("storyboard", "object"),
    "shot_plans": ("shot_plan", "list"),
    "performance_plans": ("performance_plan", "list"),
    "lighting_plans": ("lighting_plan", "list"),
    "render_plan": ("render_plan", "object"),
}
_ANNOTATIONS = {
    "description",
    "title",
    "$comment",
    "$schema",
    "$id",
    "examples",
    "default",
    "deprecated",
    "$defs",
}
_SCHEMA_CACHE: dict[str, dict[str, Any]] = {}


class IRValidationError(ValueError):
    """A stage document failed schema or structural validation."""


class CoordinateProvenanceError(ValueError):
    """A blocking coordinate was not taken from the set or a solver."""


def snap_focal_length(focal_mm: float) -> int:
    """Map any requested focal length onto the prime kit."""
    requested = float(focal_mm)
    return min(PRIME_FOCALS_MM, key=lambda prime: (abs(prime - requested), prime))


def _camera_margin_ok(pos: list[float], bounds: Mapping[str, Any] | None) -> bool:
    if not isinstance(bounds, Mapping):
        return True
    lo = bounds.get("min")
    hi = bounds.get("max")
    if not (isinstance(lo, (list, tuple)) and isinstance(hi, (list, tuple)) and len(lo) >= 3 and len(hi) >= 3):
        return True
    margin = 0.15
    return all(float(lo[index]) + margin <= pos[index] <= float(hi[index]) - margin for index in range(3))


def _dolly_for_prime(
    pos: list[float],
    look: list[float],
    solver_fov: float,
    prime_fov: float,
    bounds: Mapping[str, Any] | None,
) -> list[float]:
    """Slide the camera along its view ray so the prime covers the solver's frame.

    Godot ignores the solver FOV and derives vertical FOV from the 36mm gate.
    A longer prime at the solver's distance crops the subject out of the picture.
    """
    delta = [float(pos[index]) - float(look[index]) for index in range(3)]
    dist = math.sqrt(sum(item * item for item in delta))
    if dist < 1e-4 or solver_fov <= 1.0 or prime_fov <= 1.0:
        return [round(float(item), 3) for item in pos]
    scale = math.tan(math.radians(float(solver_fov) * 0.5)) / math.tan(math.radians(float(prime_fov) * 0.5))
    target = max(0.35, dist * scale)
    unit = [item / dist for item in delta]

    def at(distance: float) -> list[float]:
        return [float(look[index]) + unit[index] * distance for index in range(3)]

    best = [float(item) for item in pos]
    best_error = abs(dist - target)
    for step in range(25):
        distance = dist + (target - dist) * (step / 24.0)
        point = at(distance)
        if not _camera_margin_ok(point, bounds):
            continue
        error = abs(distance - target)
        if error <= best_error + 1e-6:
            best = point
            best_error = error
    return [round(item, 3) for item in best]


def _stamp_physical_lens(
    solved: dict[str, Any],
    focal_mm: int,
    bounds: Mapping[str, Any] | None = None,
) -> None:
    """Write the snapped prime onto every camera Godot actually evaluates.

    The solver stores a canonical focal and a FOV that does not match it.
    Playback uses ``focal_length_mm`` on the 36mm gate, so the camera is
    dollied until that prime sees the same composition, then the prime is stamped.
    """
    focal = int(focal_mm)
    prime_fov = focal_length_to_vfov(focal, SENSOR_WIDTH_MM, 16.0 / 9.0)
    vfov = round(prime_fov, 2)
    solved["focal_length_mm"] = focal
    solved["sensor_width_mm"] = SENSOR_WIDTH_MM
    solved["sensor_height_mm"] = SENSOR_HEIGHT_MM
    for camera in solved.get("cameras") or []:
        if not isinstance(camera, dict):
            continue
        solver_fov = float(camera.get("fov") or vfov)
        solver_fov_to = float(camera.get("fov_to") or solver_fov)
        if isinstance(camera.get("pos"), list) and isinstance(camera.get("look_at"), list):
            camera["pos"] = _dolly_for_prime(camera["pos"], camera["look_at"], solver_fov, prime_fov, bounds)
        if isinstance(camera.get("pos_to"), list) and isinstance(camera.get("look_to"), list):
            camera["pos_to"] = _dolly_for_prime(camera["pos_to"], camera["look_to"], solver_fov_to, prime_fov, bounds)
        camera["focal_length_mm"] = focal
        camera["focal_length_to_mm"] = focal
        camera["sensor_width_mm"] = SENSOR_WIDTH_MM
        camera["sensor_height_mm"] = SENSOR_HEIGHT_MM
        camera["fov"] = vfov
        camera["fov_to"] = vfov
    solved["fov"] = vfov
    camera_obj = solved.get("camera")
    if isinstance(camera_obj, dict):
        camera_obj["focal_length_mm"] = focal
        camera_obj["sensor_width_mm"] = SENSOR_WIDTH_MM
        camera_obj["sensor_height_mm"] = SENSOR_HEIGHT_MM
        for frame in camera_obj.get("keyframes") or []:
            if not isinstance(frame, dict):
                continue
            solver_fov = float(frame.get("fov") or vfov)
            if isinstance(frame.get("pos"), list) and isinstance(frame.get("look_at"), list):
                frame["pos"] = _dolly_for_prime(frame["pos"], frame["look_at"], solver_fov, prime_fov, bounds)
            frame["focal_length_mm"] = focal
            frame["sensor_width_mm"] = SENSOR_WIDTH_MM
            frame["sensor_height_mm"] = SENSOR_HEIGHT_MM
            frame["fov"] = vfov


def _swap_hex(value: Any, source: str, replacement: str) -> Any:
    if isinstance(value, str) and value.lower() == source.lower():
        return replacement
    if isinstance(value, dict):
        return {key: _swap_hex(item, source, replacement) for key, item in value.items()}
    if isinstance(value, list):
        return [_swap_hex(item, source, replacement) for item in value]
    return value


def _aim_playback(shot: dict[str, Any], pos: list[float], look: list[float]) -> None:
    """Point the delivered camera without changing the solver path stored on the shot plan."""
    placed = [round(float(value), 3) for value in pos]
    target = [round(float(value), 3) for value in look]
    for camera in shot.get("cameras") or []:
        if not isinstance(camera, dict):
            continue
        camera["pos"] = placed
        camera["pos_to"] = placed
        camera["look_at"] = target
        camera["look_to"] = target
        camera["mode"] = "static"
    camera_obj = shot.get("camera")
    if isinstance(camera_obj, dict):
        for frame in camera_obj.get("keyframes") or []:
            if isinstance(frame, dict):
                frame["pos"] = placed
                frame["look_at"] = target


_TIGHT_SHOTS = frozenset({"close_up", "closeup", "reaction", "insert", "extreme_close_up"})
_HOLD_ACTIONS = frozenset({"establish", "observe", "react", "hold"})


def _round3_vec(values: Iterable[float]) -> list[float]:
    return [round(float(values[index]), 3) for index in range(3)]


def _project_ndc(
    cam: tuple[float, float, float],
    look: tuple[float, float, float],
    vfov: float,
    point: tuple[float, float, float],
) -> tuple[float, float, float] | None:
    """Match Godot's camera: -Z looks at the target, +X is right, +Y is up."""
    fx, fy, fz = look[0] - cam[0], look[1] - cam[1], look[2] - cam[2]
    length = math.sqrt(fx * fx + fy * fy + fz * fz)
    if length < 1e-6:
        return None
    fx, fy, fz = fx / length, fy / length, fz / length
    rx, rz = -fz, fx
    rlen = math.hypot(rx, rz)
    if rlen < 1e-6:
        rx, ry, rz = 1.0, 0.0, 0.0
    else:
        rx, ry, rz = rx / rlen, 0.0, rz / rlen
    ux = ry * fz - rz * fy
    uy = rz * fx - rx * fz
    uz = rx * fy - ry * fx
    dx, dy, dz = point[0] - cam[0], point[1] - cam[1], point[2] - cam[2]
    depth = dx * fx + dy * fy + dz * fz
    if depth <= 0.05:
        return None
    half_h = depth * math.tan(math.radians(vfov) * 0.5)
    half_w = half_h * (16.0 / 9.0)
    if half_h <= 1e-6 or half_w <= 1e-6:
        return None
    return (
        (dx * rx + dy * ry + dz * rz) / half_w,
        (dx * ux + dy * uy + dz * uz) / half_h,
        depth,
    )


def _actor_xz_at(actor: Mapping[str, Any], frame: int) -> tuple[float, float]:
    start = actor.get("start") or {}
    pos = start.get("pos") or [0.0, 0.0]
    cursor = (float(pos[0]), float(pos[1]))
    for move in actor.get("moves") or []:
        if not isinstance(move, Mapping):
            continue
        origin = int(move.get("from", 0))
        dest = int(move.get("to", origin))
        points = [
            (float(point[0]), float(point[1]))
            for point in move.get("points") or []
            if isinstance(point, (list, tuple)) and len(point) >= 2
        ]
        if frame <= origin or not points:
            if frame <= origin:
                return cursor
            continue
        poly = [cursor, *points]
        if frame >= dest:
            cursor = points[-1]
            continue
        span = max(dest - origin, 1)
        cursor = _polyline_at(poly, (frame - origin) / span)
        return cursor
    return cursor


def _polyline_at(poly: list[tuple[float, float]], unit: float) -> tuple[float, float]:
    if len(poly) < 2:
        return poly[0]
    lengths = [math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(poly, poly[1:])]
    total = sum(lengths)
    if total < 1e-6:
        return poly[-1]
    remain = total * _clamp(unit, 0.0, 1.0)
    for index, ((start, end), length) in enumerate(zip(zip(poly, poly[1:]), lengths)):
        if remain <= length or index == len(lengths) - 1:
            blend = 0.0 if length < 1e-6 else min(1.0, remain / length)
            return (start[0] + (end[0] - start[0]) * blend, start[1] + (end[1] - start[1]) * blend)
        remain -= length
    return poly[-1]


def _shot_xz_samples(actor: Mapping[str, Any], start: int, end: int) -> list[tuple[float, float]]:
    frames = {int(start), max(int(start), int(end) - 1)}
    points: list[tuple[float, float]] = []
    for move in actor.get("moves") or []:
        if not isinstance(move, Mapping):
            continue
        origin = int(move.get("from", 0))
        dest = int(move.get("to", origin))
        if dest <= start or origin >= end:
            continue
        frames.add(max(start, origin))
        frames.add(min(end - 1, max(origin, dest - 1)))
        for raw in move.get("points") or []:
            if isinstance(raw, (list, tuple)) and len(raw) >= 2:
                points.append((float(raw[0]), float(raw[1])))
    points.extend(_actor_xz_at(actor, frame) for frame in sorted(frames))
    unique: list[tuple[float, float]] = []
    for point in points:
        if not any(math.hypot(point[0] - kept[0], point[1] - kept[1]) < 0.02 for kept in unique):
            unique.append(point)
    return unique or [_actor_xz_at(actor, start)]


def _camera_limits(set_doc: Mapping[str, Any]) -> tuple[list[float], list[float]] | None:
    bounds = set_doc.get("camera_bounds") if isinstance(set_doc, Mapping) else None
    if not isinstance(bounds, Mapping):
        return None
    low, high = bounds.get("min"), bounds.get("max")
    if not (isinstance(low, list) and isinstance(high, list) and len(low) >= 3 and len(high) >= 3):
        return None
    return [float(low[index]) for index in range(3)], [float(high[index]) for index in range(3)]


def _inside_camera_bounds(pos: tuple[float, float, float], limits, margin: float = 0.08) -> bool:
    if limits is None:
        return True
    low, high = limits
    return all(low[index] + margin <= pos[index] <= high[index] - margin for index in range(3))


def _hero_blocks(set_doc: Mapping[str, Any]) -> list[tuple[float, float, float, float]]:
    blocks: list[tuple[float, float, float, float]] = []
    for prop in set_doc.get("hero_props") or []:
        if not isinstance(prop, Mapping):
            continue
        pos = prop.get("pos") or [0.0, 0.0, 0.0]
        size = prop.get("size") or [0.4, 0.4, 0.4]
        if len(pos) < 3 or len(size) < 3:
            continue
        radius = 0.5 * math.hypot(float(size[0]), float(size[2])) + 0.15
        blocks.append((float(pos[0]), float(pos[2]), radius, float(size[1])))
    return blocks


def _clear_of_bodies(
    pos: tuple[float, float, float],
    bodies: list[tuple[tuple[float, float], float]],
) -> bool:
    for (x_pos, z_pos), height in bodies:
        if math.hypot(pos[0] - x_pos, pos[2] - z_pos) < 0.52 and 0.0 <= pos[1] <= height + 0.2:
            return False
    return True


def _clear_of_props(pos: tuple[float, float, float], blocks: list[tuple[float, float, float, float]]) -> bool:
    return all(math.hypot(pos[0] - block[0], pos[2] - block[1]) >= block[2] for block in blocks)


def _segment_hits_column(
    origin: tuple[float, float],
    target: tuple[float, float],
    center: tuple[float, float],
    radius: float,
) -> bool:
    """True when a hero prop stands between the camera and the subject."""
    abx, abz = target[0] - origin[0], target[1] - origin[1]
    length2 = abx * abx + abz * abz
    if length2 < 1e-6:
        return math.hypot(origin[0] - center[0], origin[1] - center[1]) < radius
    along = ((center[0] - origin[0]) * abx + (center[1] - origin[1]) * abz) / length2
    if along < 0.08 or along > 0.92:
        return False
    closest_x = origin[0] + abx * along
    closest_z = origin[1] + abz * along
    return math.hypot(closest_x - center[0], closest_z - center[1]) < radius


def _obstacle_boxes(set_doc: Mapping[str, Any]) -> list[tuple[list[float], list[float]]]:
    boxes: list[tuple[list[float], list[float]]] = []
    for item in set_doc.get("obstacles") or []:
        if not isinstance(item, Mapping):
            continue
        low, high = item.get("min"), item.get("max")
        if isinstance(low, list) and isinstance(high, list) and len(low) >= 3 and len(high) >= 3:
            boxes.append(([float(value) for value in low[:3]], [float(value) for value in high[:3]]))
    return boxes


def _segment_hits_box(
    origin: tuple[float, float, float],
    target: tuple[float, float, float],
    low: list[float],
    high: list[float],
    end_trim: float = 0.35,
) -> bool:
    """Match ``bay.gd`` ``_segment_intersects_aabb`` with the prop end trim."""
    delta = [target[index] - origin[index] for index in range(3)]
    length = math.sqrt(sum(value * value for value in delta))
    if length <= 0.001:
        return all(low[index] <= origin[index] <= high[index] for index in range(3))
    limit = max(0.0, min(1.0, (length - end_trim) / length))
    if limit <= 0.01:
        return False
    t_min, t_max = 0.0, limit
    for index in range(3):
        direction = delta[index]
        if abs(direction) < 1e-6:
            if origin[index] < low[index] or origin[index] > high[index]:
                return False
            continue
        t1 = (low[index] - origin[index]) / direction
        t2 = (high[index] - origin[index]) / direction
        if t1 > t2:
            t1, t2 = t2, t1
        t_min = max(t_min, t1)
        t_max = min(t_max, t2)
        if t_min > t_max:
            return False
    return t_max >= 0.0 and t_min <= limit


def _chest_visible(
    cam: tuple[float, float, float],
    samples: list[tuple[float, float]],
    height: float,
    boxes: list[tuple[list[float], list[float]]],
) -> bool:
    chest_y = height * 0.78
    for x_pos, z_pos in samples:
        target = (x_pos, chest_y, z_pos)
        for low, high in boxes:
            if _segment_hits_box(cam, target, low, high):
                return False
    return True


def _sightline_clear(
    cam: tuple[float, float, float],
    targets: list[tuple[float, float]],
    blocks: list[tuple[float, float, float, float]],
) -> bool:
    for target in targets:
        for center_x, center_z, radius, height in blocks:
            # A desk does not hide a subject from a camera looking over its top.
            if height < 1.35 and cam[1] > height + 0.25:
                continue
            if math.hypot(target[0] - center_x, target[1] - center_z) < radius + 0.05:
                continue
            if _segment_hits_column((cam[0], cam[2]), target, (center_x, center_z), radius * 0.8):
                return False
    return True


def _subject_in_frame(
    cam: tuple[float, float, float],
    look: tuple[float, float, float],
    vfov: float,
    samples: list[tuple[float, float]],
    height: float,
    *,
    tight: bool,
) -> bool:
    for x_pos, z_pos in samples:
        for fraction in (0.70, 0.86):
            projected = _project_ndc(cam, look, vfov, (x_pos, height * fraction, z_pos))
            if projected is None or abs(projected[0]) > 0.72 or abs(projected[1]) > 0.72:
                return False
        crown = _project_ndc(cam, look, vfov, (x_pos, height * 1.02, z_pos))
        if crown is None or crown[1] > 0.86 or abs(crown[0]) > 0.88:
            return False
        if not tight:
            hips = _project_ndc(cam, look, vfov, (x_pos, height * 0.48, z_pos))
            if hips is None or abs(hips[0]) > 0.88 or abs(hips[1]) > 0.88:
                return False
    return True


def _bystander_head_safe(
    cam: tuple[float, float, float],
    look: tuple[float, float, float],
    vfov: float,
    samples: list[tuple[float, float]],
    height: float,
) -> bool:
    for x_pos, z_pos in samples:
        crown = _project_ndc(cam, look, vfov, (x_pos, height * 1.02, z_pos))
        # 1.02 is Godot's off-screen test. Stay past 1.22 so a small
        # projection error cannot turn an edge head into a crop.
        if crown is None or abs(crown[0]) >= 1.22:
            continue
        if crown[1] > 0.86 or crown[1] < -1.02:
            return False
    return True


def _write_camera_move(
    shot: dict[str, Any],
    pos: tuple[float, float, float],
    look: tuple[float, float, float],
    pos_to: tuple[float, float, float],
    look_to: tuple[float, float, float],
) -> None:
    placed, target = _round3_vec(pos), _round3_vec(look)
    placed_to, target_to = _round3_vec(pos_to), _round3_vec(look_to)
    frames = max(1, int(shot.get("frames") or 1))
    cameras = [item for item in (shot.get("cameras") or []) if isinstance(item, dict)]
    base = dict(cameras[0]) if cameras else {}
    base.update({
        "from": 0,
        "to": frames,
        "mode": "dolly",
        "pos": placed,
        "pos_to": placed_to,
        "look_at": target,
        "look_to": target_to,
    })
    shot["cameras"] = [base]
    shot["camera_movement"] = "dolly"
    camera_obj = shot.get("camera")
    if isinstance(camera_obj, dict):
        keyframes = [item for item in (camera_obj.get("keyframes") or []) if isinstance(item, dict)]
        if len(keyframes) >= 2:
            keyframes[0]["pos"] = placed
            keyframes[0]["look_at"] = target
            keyframes[-1]["pos"] = placed_to
            keyframes[-1]["look_at"] = target_to
        elif len(keyframes) == 1:
            keyframes[0]["pos"] = placed
            keyframes[0]["look_at"] = target


def _prop_row_at(timeline: list[Any], frame: int) -> dict[str, Any] | None:
    best: dict[str, Any] | None = None
    for item in timeline:
        if not isinstance(item, dict):
            continue
        start = int(item.get("from", 0))
        end = int(item.get("to", start + 1))
        if start <= frame < end and (best is None or start >= int(best.get("from", 0))):
            best = item
    return best


def _hand_world_points(actors: Mapping[str, Any], actor_id: str, frame: int) -> list[tuple[float, float, float]]:
    actor = actors.get(actor_id)
    if not isinstance(actor, Mapping):
        return []
    x_pos, z_pos = _actor_xz_at(actor, frame)
    height = float(actor.get("height_m") or 1.7)
    return [(x_pos, height * 0.58, z_pos), (x_pos, height * 0.76, z_pos)]


def _prop_world_samples(
    spec: Mapping[str, Any],
    actors: Mapping[str, Any],
    start: int,
    end: int,
) -> list[tuple[float, float, float]]:
    """Where QC will measure this prop: the surface, then the hand that carries it."""
    timeline = spec.get("timeline") or []
    points: list[tuple[float, float, float]] = []
    frames = list(range(int(start), int(end), 8)) + [max(int(start), int(end) - 1)]
    for frame in frames:
        row = _prop_row_at(timeline, frame)
        if row is None:
            continue
        action = str(row.get("action") or "")
        pos = row.get("pos")
        if action in {"surface", "pickup"} and isinstance(pos, list) and len(pos) >= 3:
            points.append((float(pos[0]), float(pos[1]) + 0.04, float(pos[2])))
        if action == "pickup":
            points.extend(_hand_world_points(actors, str(row.get("actor") or ""), frame))
        elif action == "held":
            points.extend(_hand_world_points(actors, str(row.get("actor") or ""), frame))
        elif action == "handoff":
            points.extend(_hand_world_points(actors, str(row.get("from_actor") or ""), frame))
            points.extend(_hand_world_points(actors, str(row.get("to_actor") or ""), frame))
        elif action in {"install_into_socket", "install_module"}:
            points.extend(_hand_world_points(actors, str(row.get("actor") or ""), frame))
            socket = row.get("socket_pos")
            if isinstance(socket, list) and len(socket) >= 3:
                points.append((float(socket[0]), float(socket[1]), float(socket[2])))
    unique: list[tuple[float, float, float]] = []
    for point in points:
        if not any(math.dist(point, kept) < 0.04 for kept in unique):
            unique.append(point)
    return unique


def _world_points_in_frame(
    cam: tuple[float, float, float],
    look: tuple[float, float, float],
    vfov: float,
    points: list[tuple[float, float, float]],
) -> bool:
    if not points:
        return False
    for point in points:
        projected = _project_ndc(cam, look, vfov, point)
        if projected is None or abs(projected[0]) > 0.82 or abs(projected[1]) > 0.82:
            return False
    return True


def _fit_playback_cameras(
    shots: list[dict[str, Any]],
    actors: Mapping[str, Any],
    set_doc: Mapping[str, Any],
    props: Mapping[str, Any] | None = None,
) -> None:
    """Keep every measured subject inside the prime, with the head below the crop line.

    The solver's FOV is wider than the stamped prime, and a static insert aimed at
    a prop left the actor's chest outside NDC 0.95. Each shot is re-aimed on the
    prime that Godot actually uses, then given a short dolly so a dramatic hold
    is not an unmarked freeze.
    """
    if not isinstance(actors, Mapping) or not actors:
        return
    limits = _camera_limits(set_doc)
    blocks = _hero_blocks(set_doc)
    boxes = _obstacle_boxes(set_doc)
    for shot in shots:
        if not isinstance(shot, dict):
            continue
        kind = str(shot.get("shot_type") or shot.get("type") or "").lower()
        tight = kind in _TIGHT_SHOTS
        start = int(shot.get("from") or 0)
        end = start + max(1, int(shot.get("frames") or 1))
        primary = str(shot.get("primary_subject") or "")
        secondary = str(shot.get("secondary_subject") or "")
        prop_spec = (props or {}).get(primary) if primary and primary not in actors else None
        world_points = _prop_world_samples(prop_spec, actors, start, end) if isinstance(prop_spec, Mapping) else []
        subject_ids = [actor_id for actor_id in (primary, secondary) if actor_id in actors]
        if world_points:
            subject_ids = []
        elif not subject_ids:
            subject_ids = [str(actor_id) for actor_id in actors if isinstance(actors[actor_id], Mapping)]
        bystanders = [str(actor_id) for actor_id in actors if str(actor_id) not in subject_ids and isinstance(actors[actor_id], Mapping)]
        samples = {
            actor_id: _shot_xz_samples(actors[actor_id], start, end)
            for actor_id in subject_ids
            if isinstance(actors.get(actor_id), Mapping)
        }
        if not samples and not world_points:
            continue
        heights = {
            actor_id: float((actors[actor_id] or {}).get("height_m") or 1.7)
            for actor_id in list(samples) + bystanders
            if isinstance(actors.get(actor_id), Mapping)
        }
        bystander_samples = {
            actor_id: _shot_xz_samples(actors[actor_id], start, end)
            for actor_id in bystanders
        }
        bodies = [
            (point, heights[actor_id])
            for actor_id, points in {**samples, **bystander_samples}.items()
            for point in points
        ]
        if world_points:
            look = (
                sum(point[0] for point in world_points) / len(world_points),
                sum(point[1] for point in world_points) / len(world_points),
                sum(point[2] for point in world_points) / len(world_points),
            )
        else:
            face_ys = [heights[actor_id] * 0.84 for actor_id in samples]
            xs = [point[0] for points in samples.values() for point in points]
            zs = [point[1] for points in samples.values() for point in points]
            look = (sum(xs) / len(xs), sum(face_ys) / len(face_ys), sum(zs) / len(zs))
        cameras = [item for item in (shot.get("cameras") or []) if isinstance(item, dict)]
        focal = 35
        if cameras and cameras[0].get("focal_length_mm"):
            focal = int(cameras[0]["focal_length_mm"])
        elif shot.get("focal_length_mm"):
            focal = int(shot["focal_length_mm"])
        vfov = focal_length_to_vfov(focal, SENSOR_WIDTH_MM, 16.0 / 9.0)
        tan_half = math.tan(math.radians(vfov) * 0.5)
        dist_v = 1.2
        if world_points:
            for point in world_points:
                dist_v = max(dist_v, abs(point[1] - look[1]) / (0.55 * tan_half))
        for actor_id in samples:
            height = heights[actor_id]
            dist_v = max(dist_v, (height * 0.24) / (0.70 * tan_half))
            if not tight:
                dist_v = max(dist_v, (height * 0.36) / (0.82 * tan_half))
        half_span = 0.28
        for points in samples.values():
            for point in points:
                half_span = max(half_span, math.hypot(point[0] - look[0], point[1] - look[2]) + 0.24)
        for point in world_points:
            half_span = max(half_span, math.hypot(point[0] - look[0], point[2] - look[2]) + 0.12)
        dist_h = half_span / (0.55 * tan_half * (16.0 / 9.0))
        base_dist = max(dist_v, dist_h, 1.15)
        if subject_ids:
            base_angle = _preferred_camera_angle(subject_ids, actors, shot, look, limits, base_dist)
        else:
            base_angle = _path_side_angle(world_points, look, limits, base_dist)
        placed = _search_camera(
            look, base_angle, base_dist, vfov, samples, heights, bystander_samples, bodies, blocks, limits, tight,
            world_points=world_points, boxes=boxes,
        )
        if placed is None and world_points:
            placed = _search_camera(
                look, base_angle, base_dist, vfov, samples, heights, {}, bodies, blocks, limits, tight,
                world_points=world_points, boxes=boxes,
            )
        if placed is None:
            placed = _fallback_camera(cameras, look, limits)
        if placed is None:
            continue
        pos, aim, pos_to, aim_to = placed
        _write_camera_move(shot, pos, aim, pos_to, aim_to)


def _preferred_camera_angle(
    subject_ids: list[str],
    actors: Mapping[str, Any],
    shot: Mapping[str, Any],
    look: tuple[float, float, float],
    limits,
    distance: float,
) -> float:
    start = int(shot.get("from") or 0)
    end = start + max(1, int(shot.get("frames") or 1))
    if len(subject_ids) >= 2:
        first = _actor_xz_at(actors[subject_ids[0]], end - 1)
        second = _actor_xz_at(actors[subject_ids[1]], end - 1)
        axis = (second[0] - first[0], second[1] - first[1])
        length = math.hypot(axis[0], axis[1]) or 1.0
        perps = ((-axis[1] / length, axis[0] / length), (axis[1] / length, -axis[0] / length))

        def room(direction: tuple[float, float]) -> float:
            pos = (look[0] + direction[0] * distance, look[1] + 0.2, look[2] + direction[1] * distance)
            if limits is None:
                return 1.0
            low, high = limits
            return min(pos[index] - low[index] for index in range(3)) + min(high[index] - pos[index] for index in range(3))

        direction = max(perps, key=room)
        return math.atan2(direction[0], direction[1])
    yaw = math.radians(_yaw_at_frame(actors[subject_ids[0]], start))
    return yaw


def _path_side_angle(
    points: list[tuple[float, float, float]],
    look: tuple[float, float, float],
    limits,
    distance: float,
) -> float:
    if len(points) >= 2:
        axis = (points[-1][0] - points[0][0], points[-1][2] - points[0][2])
    else:
        axis = (1.0, 0.0)
    length = math.hypot(axis[0], axis[1]) or 1.0
    perps = ((-axis[1] / length, axis[0] / length), (axis[1] / length, -axis[0] / length))

    def room(direction: tuple[float, float]) -> float:
        pos = (look[0] + direction[0] * min(distance, 3.5), look[1] + 0.3, look[2] + direction[1] * min(distance, 3.5))
        if limits is None:
            return 1.0
        low, high = limits
        return min(min(pos[index] - low[index], high[index] - pos[index]) for index in range(3))

    direction = max(perps, key=room)
    return math.atan2(direction[0], direction[1])


def _search_camera(
    look: tuple[float, float, float],
    base_angle: float,
    base_dist: float,
    vfov: float,
    samples: dict[str, list[tuple[float, float]]],
    heights: dict[str, float],
    bystanders: dict[str, list[tuple[float, float]]],
    bodies: list[tuple[tuple[float, float], float]],
    blocks: list[tuple[float, float, float, float]],
    limits,
    tight: bool,
    world_points: list[tuple[float, float, float]] | None = None,
    boxes: list[tuple[list[float], list[float]]] | None = None,
):
    tracked = world_points or []
    sight_targets: list[tuple[float, float]] = [(point[0], point[2]) for point in tracked]
    if not sight_targets:
        for points in samples.values():
            sight_targets.extend(points)
    if not sight_targets:
        sight_targets = [(look[0], look[2])]

    def pose_ok(pos: tuple[float, float, float], aim: tuple[float, float, float]) -> bool:
        if not _inside_camera_bounds(pos, limits):
            return False
        if not _clear_of_bodies(pos, bodies) or not _clear_of_props(pos, blocks):
            return False
        if not _sightline_clear(pos, sight_targets, blocks):
            return False
        if tracked and not _world_points_in_frame(pos, aim, vfov, tracked):
            return False
        for actor_id, points in samples.items():
            if not _subject_in_frame(pos, aim, vfov, points, heights[actor_id], tight=tight):
                return False
            if boxes and not _chest_visible(pos, points, heights[actor_id], boxes):
                return False
        for actor_id, points in bystanders.items():
            if not _bystander_head_safe(pos, aim, vfov, points, heights[actor_id]):
                return False
        return True

    for scale in (1.0, 0.78, 0.58, 0.42, 0.32, 1.2, 1.45):
        distance = base_dist * scale
        for deg in (0, 12, -12, 28, -28, 48, -48, 70, -70, 95, -95, 125, -125, 160, -160, 180):
            angle = base_angle + math.radians(deg)
            offset = (math.sin(angle), math.cos(angle))
            for y_off in (0.2, 0.55, 0.95, 1.35):
                pos = (look[0] + offset[0] * distance, look[1] + y_off, look[2] + offset[1] * distance)
                if not pose_ok(pos, look):
                    continue
                forward = (look[0] - pos[0], look[2] - pos[2])
                flen = math.hypot(forward[0], forward[1]) or 1.0
                right = (forward[1] / flen, -forward[0] / flen)
                for drift in (0.22, 0.16, 0.12):
                    pos_to = (pos[0] + right[0] * drift, pos[1], pos[2] + right[1] * drift)
                    look_to = (look[0] + right[0] * 0.04, look[1], look[2] + right[1] * 0.04)
                    if pose_ok(pos_to, look_to):
                        return pos, look, pos_to, look_to
    return None


def _fallback_camera(cameras: list[dict[str, Any]], look: tuple[float, float, float], limits):
    if not cameras or not isinstance(cameras[0].get("pos"), list) or not isinstance(cameras[0].get("look_at"), list):
        return None
    pos = tuple(float(value) for value in cameras[0]["pos"][:3])
    aim = tuple(float(value) for value in cameras[0]["look_at"][:3])
    if not _inside_camera_bounds(pos, limits, 0.0):
        pos = look
    right = (0.16, 0.0, 0.0)
    pos_to = (pos[0] + right[0], pos[1], pos[2])
    if limits is not None and not _inside_camera_bounds(pos_to, limits, 0.0):
        pos_to = (pos[0], pos[1], pos[2] + 0.16)
    return pos, aim, pos_to, aim


def _dramatic_holds(shots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Shots whose drama is a held look, not a stall in the timeline."""
    holds: list[dict[str, Any]] = []
    for shot in shots:
        action = str((shot.get("director_beat") or {}).get("action") or "")
        if action not in _HOLD_ACTIONS:
            continue
        start = int(shot.get("from") or 0)
        frames = int(shot.get("frames") or 0)
        if frames <= 0:
            continue
        holds.append({
            "from": start,
            "to": start + frames,
            "reason": "%s %s" % (shot.get("id") or "shot", action),
        })
    return holds


def _cyan_hold_rig(rig: Mapping[str, Any]) -> dict[str, Any]:
    """Keep shot 07 on the cyan industrial rig until the alert event fires.

    A ``red_alert`` preset calls ``set_shot_alert`` on frame 0, which paints the
    whole shot red and hides the cyan-to-red change. The lighting plan still
    records ``red_alert``. Only the runtime rig holds cyan.
    """
    held = _swap_hex(copy.deepcopy(dict(rig)), ALERT_RED, NORMAL_CYAN)
    held["preset"] = "cold_industrial"
    held["preset_id"] = "cold_industrial"
    held["alert"] = False
    held["alert_active"] = False
    nested = held.get("shot_lighting")
    if isinstance(nested, dict):
        nested["preset"] = "cold_industrial"
        nested["preset_id"] = "cold_industrial"
        nested["alert"] = False
        nested["alert_active"] = False
    return held


def _shot_id_at(prepared: list[dict[str, Any]], frame: int) -> str:
    for shot in prepared:
        start = int(shot["start_frame"])
        if start <= int(frame) < start + int(shot["frames"]):
            return str(shot["spec"]["shot_id"])
    return ""


def _module_surface_pos(set_doc: Mapping[str, Any]) -> list[float] | None:
    """Table point the key module rests on. A ``console_module`` anchor wins."""
    anchors = set_doc.get("anchors") or {}
    named = anchors.get("console_module") if isinstance(anchors, Mapping) else None
    if isinstance(named, Mapping):
        pos = named.get("pos")
        if isinstance(pos, list) and len(pos) >= 3 and float(pos[1]) > 0.2:
            return [round(float(pos[index]), 3) for index in range(3)]
    console = next(
        (item for item in set_doc.get("hero_props") or [] if item.get("id") == "containment_console"),
        None,
    )
    if not isinstance(console, Mapping):
        return None
    pos = list(console.get("pos") or [])
    size = list(console.get("size") or [])
    if len(pos) < 3 or len(size) < 2:
        return None
    return [
        round(float(pos[0]), 3),
        round(float(pos[1]) + float(size[1]), 3),
        round(float(pos[2]), 3),
    ]


def _console_pickup_window(
    prepared: list[dict[str, Any]],
    hold_from: int,
    handoff_at: int,
) -> tuple[int, int]:
    """Frames the giver spends at the console before carrying the module away.

    The window starts on the insert, after the walk up has finished, and ends
    when the walk back to the handoff mark begins. An empty window keeps the
    older immediate hold.
    """
    leave: int | None = None
    insert_start: int | None = None
    for shot in prepared:
        if str(shot["spec"].get("shot_id")) == "shot_04":
            insert_start = int(shot["start_frame"])
        for move in shot["blocking"]["moves"]:
            if move.get("path_id") != "chen_from_console":
                continue
            fps = int(shot["frames"]) / max(float(shot["duration"]), 0.001)
            leave = int(shot["start_frame"]) + int(round(float(move["start_s"]) * fps))
    start = insert_start if insert_start is not None else int(hold_from)
    end = leave if leave is not None else start
    if end <= start or end > int(handoff_at):
        return int(hold_from), int(hold_from)
    return start, end


def _key_module_prop(
    prepared: list[dict[str, Any]],
    interactions: Mapping[str, Any],
    set_doc: Mapping[str, Any],
) -> dict[str, Any]:
    """Flatten handoff and install windows into the prop timeline Godot evaluates.

    Nested ``kind`` wrappers never match ``handoff`` / ``install_into_socket``,
    so the module stayed on the floor. The giver holds it from the earlier
    inspect, then the 11-stage windows run in order.
    """
    ordered: list[dict[str, Any]] = []
    for shot in prepared:
        shot_id = shot["spec"]["shot_id"]
        payload = interactions.get(shot_id)
        if not isinstance(payload, Mapping):
            continue
        raw = payload.get("prop_timeline")
        if not isinstance(raw, Mapping):
            continue
        row = dict(raw)
        row["shot_id"] = shot_id
        ordered.append(row)
    timeline: list[dict[str, Any]] = []
    if ordered and ordered[0].get("action") == "handoff":
        giver = str(ordered[0].get("from_actor") or "")
        handoff_at = int(ordered[0].get("from") or 0)
        hold_from: int | None = None
        for shot in prepared:
            if int(shot["start_frame"]) >= handoff_at:
                break
            for spec in shot["spec"].get("performances") or []:
                if str(spec.get("actor_id") or "") == giver and spec.get("prop_id"):
                    hold_from = int(shot["start_frame"])
                    break
            if hold_from is not None:
                break
        if hold_from is not None and hold_from < handoff_at:
            surface = _module_surface_pos(set_doc)
            pickup_from, pickup_to = _console_pickup_window(prepared, hold_from, handoff_at)
            if surface is not None:
                timeline.append({
                    "action": "surface",
                    "from": 0,
                    "to": pickup_from,
                    "pos": surface,
                })
            side = str(ordered[0].get("giver_side") or "right")
            if pickup_to > pickup_from:
                pickup = {
                    "action": "pickup",
                    "actor": giver,
                    "side": side,
                    "from": pickup_from,
                    "to": pickup_to,
                }
                if surface is not None:
                    pickup["pos"] = surface
                owner_shot = _shot_id_at(prepared, pickup_from)
                if owner_shot:
                    pickup["shot_id"] = owner_shot
                timeline.append(pickup)
            timeline.append({
                "action": "held",
                "actor": giver,
                "side": side,
                "from": pickup_to,
                "to": handoff_at,
            })
    timeline.extend(ordered)
    return {
        "key_module": {
            "kind": "module",
            "entity_role": "key_module",
            "color": NORMAL_CYAN,
            "size": [0.14, 0.05, 0.09],
            "timeline": timeline,
        }
    }


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_schema(name: str) -> dict[str, Any]:
    if name not in _SCHEMA_CACHE:
        path = SCHEMA_DIR / f"{name}.schema.json"
        _SCHEMA_CACHE[name] = _read_json(path)
    return _SCHEMA_CACHE[name]


def _resolve_ref(root: Mapping[str, Any], ref: str) -> dict[str, Any]:
    if not str(ref).startswith("#/"):
        raise KeyError(ref)
    node: Any = root
    for part in str(ref)[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        node = node[part]
    if not isinstance(node, dict):
        raise KeyError(ref)
    return node


def _equal(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return float(left) == float(right)
    return left == right


def _type_ok(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(float(value))
        )
    if expected == "null":
        return value is None
    return True


def _freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return ("dict", tuple(sorted((str(key), _freeze(item)) for key, item in value.items())))
    if isinstance(value, list):
        return ("list", tuple(_freeze(item) for item in value))
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, float):
        return ("float", value)
    return ("val", value)


def _pointer(path: str, key: Any) -> str:
    text = str(key)
    return f"{path}.{text}" if path else text


def _structural_errors(
    instance: Any,
    schema: Any,
    root: Mapping[str, Any],
    path: str,
    errors: list[str],
) -> None:
    if schema is False:
        errors.append(f"{path or '<root>'} is not allowed")
        return
    if schema is True or not isinstance(schema, dict):
        return
    if "$ref" in schema:
        _structural_errors(instance, _resolve_ref(root, schema["$ref"]), root, path, errors)
        siblings = {key: value for key, value in schema.items() if key != "$ref" and key not in _ANNOTATIONS}
        if siblings:
            _structural_errors(instance, siblings, root, path, errors)
        return

    expected = schema.get("type")
    if expected is not None and not _type_ok(instance, str(expected)):
        errors.append(f"{path or '<root>'} expected {expected}")
        return
    if "const" in schema and not _equal(instance, schema["const"]):
        errors.append(f"{path or '<root>'} must equal {schema['const']!r}")
    if "enum" in schema and not any(_equal(instance, choice) for choice in schema["enum"]):
        errors.append(f"{path or '<root>'} is not an allowed value")
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        number = float(instance)
        if "minimum" in schema and number < float(schema["minimum"]):
            errors.append(f"{path or '<root>'} is below {schema['minimum']}")
        if "maximum" in schema and number > float(schema["maximum"]):
            errors.append(f"{path or '<root>'} is above {schema['maximum']}")
        if "exclusiveMinimum" in schema and number <= float(schema["exclusiveMinimum"]):
            errors.append(f"{path or '<root>'} must be greater than {schema['exclusiveMinimum']}")
        if "exclusiveMaximum" in schema and number >= float(schema["exclusiveMaximum"]):
            errors.append(f"{path or '<root>'} must be less than {schema['exclusiveMaximum']}")
    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < int(schema["minLength"]):
            errors.append(f"{path or '<root>'} is too short")
        if "maxLength" in schema and len(instance) > int(schema["maxLength"]):
            errors.append(f"{path or '<root>'} is too long")
        if "pattern" in schema and re.fullmatch(str(schema["pattern"]), instance) is None:
            errors.append(f"{path or '<root>'} does not match {schema['pattern']}")
    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < int(schema["minItems"]):
            errors.append(f"{path or '<root>'} needs at least {schema['minItems']} items")
        if "maxItems" in schema and len(instance) > int(schema["maxItems"]):
            errors.append(f"{path or '<root>'} has too many items")
        if schema.get("uniqueItems") is True:
            frozen = [_freeze(item) for item in instance]
            if len(set(frozen)) != len(frozen):
                errors.append(f"{path or '<root>'} has duplicate items")
        prefix = schema.get("prefixItems") or []
        if isinstance(prefix, list):
            for index, item_schema in enumerate(prefix):
                if index < len(instance):
                    _structural_errors(instance[index], item_schema, root, _pointer(path, index), errors)
        if "prefixItems" in schema:
            rest = instance[len(prefix):] if isinstance(prefix, list) else instance
            item_schema = schema.get("items", True)
        else:
            rest = instance
            item_schema = schema.get("items", True)
        if item_schema is False and rest:
            errors.append(f"{path or '<root>'} has extra items")
        elif isinstance(item_schema, dict):
            start = len(prefix) if "prefixItems" in schema and isinstance(prefix, list) else 0
            for offset, item in enumerate(rest):
                _structural_errors(item, item_schema, root, _pointer(path, start + offset), errors)
    if isinstance(instance, dict):
        properties = schema.get("properties")
        if isinstance(properties, dict):
            for key, value in instance.items():
                if key in properties:
                    _structural_errors(value, properties[key], root, _pointer(path, key), errors)
                else:
                    additional = schema.get("additionalProperties", True)
                    if additional is False:
                        errors.append(f"{_pointer(path, key)} is not allowed")
                    elif isinstance(additional, dict):
                        _structural_errors(value, additional, root, _pointer(path, key), errors)
        required = schema.get("required")
        if isinstance(required, list):
            for key in required:
                if key not in instance:
                    errors.append(f"{path or '<root>'} is missing {key}")
    if "allOf" in schema:
        for index, sub in enumerate(schema["allOf"]):
            _structural_errors(instance, sub, root, path, errors)
    if "anyOf" in schema:
        matches = 0
        for sub in schema["anyOf"]:
            nested: list[str] = []
            _structural_errors(instance, sub, root, path, nested)
            if not nested:
                matches += 1
        if matches < 1:
            errors.append(f"{path or '<root>'} matched no anyOf alternative")
    if "oneOf" in schema:
        matches = 0
        for sub in schema["oneOf"]:
            nested = []
            _structural_errors(instance, sub, root, path, nested)
            if not nested:
                matches += 1
        if matches != 1:
            errors.append(f"{path or '<root>'} matched {matches} oneOf alternatives")
    if "not" in schema:
        nested = []
        _structural_errors(instance, schema["not"], root, path, nested)
        if not nested:
            errors.append(f"{path or '<root>'} should not match the forbidden schema")
    if "if" in schema:
        nested = []
        _structural_errors(instance, schema["if"], root, path, nested)
        branch = "then" if not nested else "else"
        if branch in schema:
            _structural_errors(instance, schema[branch], root, path, errors)


def schema_errors(schema_name: str, instance: Any) -> list[str]:
    """Return structural errors plus jsonschema errors when that package is installed."""
    schema = load_schema(schema_name)
    errors: list[str] = []
    _structural_errors(instance, schema, schema, "", errors)
    try:
        import jsonschema
    except ImportError:
        return errors
    validator = jsonschema.Draft202012Validator(schema)
    for error in sorted(validator.iter_errors(instance), key=lambda item: list(item.absolute_path)):
        location = ".".join(str(part) for part in error.absolute_path) or "<root>"
        message = f"jsonschema {location}: {error.message}"
        if message not in errors:
            errors.append(message)
    return errors


def validate_instance(schema_name: str, instance: Any) -> None:
    errors = schema_errors(schema_name, instance)
    if errors:
        preview = "\n".join(f"- {error}" for error in errors[:12])
        raise IRValidationError(f"{schema_name} failed validation:\n{preview}")


def validate_stage(stage: str, payload: Any) -> list[str]:
    schema_name, kind = STAGE_SCHEMA[stage]
    errors: list[str] = []
    if kind == "list":
        if not isinstance(payload, list) or not payload:
            return [f"{stage} must be a non-empty list of {schema_name} documents"]
        for index, item in enumerate(payload):
            for error in schema_errors(schema_name, item):
                errors.append(f"[{index}] {error}")
        return errors
    if not isinstance(payload, dict):
        return [f"{stage} must be a {schema_name} object"]
    return schema_errors(schema_name, payload)


def _profile(script: Mapping[str, Any]) -> tuple[int, int, int]:
    profile = str(script.get("production_profile") or "cinematic")
    tier = str(script.get("render_tier") or "STANDARD")
    document = _read_json(PROFILE_DIR / f"{profile}.json")
    quality = document["quality_tiers"][tier]
    return int(quality["width"]), int(quality["height"]), int(quality["fps"])


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def _round3(value: float) -> float:
    return round(float(value), 3)


def _vec3(raw: Iterable[float]) -> list[float]:
    values = [float(item) for item in raw]
    if len(values) == 2:
        return [_round3(values[0]), 0.0, _round3(values[1])]
    return [_round3(values[0]), _round3(values[1]), _round3(values[2])]


def _dist(left: Iterable[float], right: Iterable[float]) -> float:
    a, b = _vec3(left), _vec3(right)
    return math.sqrt(sum((a[index] - b[index]) ** 2 for index in range(3)))


def _same(left: Iterable[float], right: Iterable[float], eps: float = 0.02) -> bool:
    return _dist(left, right) <= eps


def _dedupe(points: list[list[float]]) -> list[list[float]]:
    result: list[list[float]] = []
    for point in points:
        if not result or not _same(result[-1], point, 0.001):
            result.append(point)
    return result


def _wrap_yaw(degrees: float) -> float:
    value = (float(degrees) + 180.0) % 360.0 - 180.0
    if value <= -179.999:
        value = 180.0
    return round(value, 2)


def schema_yaw_from_set(set_yaw: float) -> float:
    """Convert set/solver yaw (0 faces +Z) into the scene-plan yaw (0 faces -Z)."""
    return _wrap_yaw(180.0 - float(set_yaw))


def schema_yaw_toward(origin: Iterable[float], target: Iterable[float]) -> float:
    start, end = _vec3(origin), _vec3(target)
    cinematic = math.degrees(math.atan2(end[0] - start[0], end[2] - start[2]))
    return schema_yaw_from_set(cinematic)


def facing_from_set_yaw(set_yaw: float) -> list[float]:
    radians = math.radians(float(set_yaw))
    return [round(math.sin(radians), 4), round(math.cos(radians), 4)]


def _pitch_angle(start: Iterable[float], look: Iterable[float]) -> str:
    origin, target = _vec3(start), _vec3(look)
    horizontal = math.hypot(origin[0] - target[0], origin[2] - target[2])
    pitch = math.degrees(math.atan2(origin[1] - target[1], max(horizontal, 1e-6)))
    if pitch >= 18.0:
        return "high"
    if pitch <= -10.0:
        return "low"
    return "eye_level"


def _simplify(points: list[list[float]], epsilon: float = 0.18) -> list[list[float]]:
    if len(points) < 3:
        return points

    def deviation(point: list[float], start: list[float], end: list[float]) -> float:
        dx, dz = end[0] - start[0], end[2] - start[2]
        length = math.hypot(dx, dz)
        if length < 1e-8:
            return math.hypot(point[0] - start[0], point[2] - start[2])
        scale = ((point[0] - start[0]) * dx + (point[2] - start[2]) * dz) / (length * length)
        scale = max(0.0, min(1.0, scale))
        return math.hypot(point[0] - (start[0] + scale * dx), point[2] - (start[2] + scale * dz))

    keep = {0, len(points) - 1}

    def visit(start: int, end: int) -> None:
        if end <= start + 1:
            return
        index = start
        best = 0.0
        for cursor in range(start + 1, end):
            distance = deviation(points[cursor], points[start], points[end])
            if distance > best:
                best = distance
                index = cursor
        if best > epsilon:
            keep.add(index)
            visit(start, index)
            visit(index, end)

    visit(0, len(points) - 1)
    return [points[index] for index in sorted(keep)]


def _prop_focus(prop: Mapping[str, Any]) -> list[float]:
    position = _vec3(prop.get("pos") or prop.get("position") or (0.0, 0.0, 0.0))
    size = prop.get("size") or (0.0, 0.0, 0.0)
    if isinstance(size, (list, tuple)) and len(size) >= 2:
        position[1] = _round3(position[1] + float(size[1]) * 0.55)
    return position


def _anchor_pos(set_doc: Mapping[str, Any], anchor_id: str) -> list[float]:
    anchor = set_doc["anchors"][anchor_id]
    return _vec3(anchor["pos"])


def _floor_y(set_doc: Mapping[str, Any]) -> float:
    room_min, _room_max = _parse_bounds(set_doc)
    return _round3(room_min[1])


def solve_walk_path(
    set_doc: Mapping[str, Any],
    start_id: str,
    goal_id: str,
) -> list[list[float]]:
    """Return a polyline whose points are the two anchors plus the set pathfinder."""
    start = _anchor_pos(set_doc, start_id)
    goal = _anchor_pos(set_doc, goal_id)
    floor = _floor_y(set_doc)
    room_min, room_max = _parse_bounds(set_doc)
    raw = _find_walk_path(
        (start[0], start[2]),
        (goal[0], goal[2]),
        room_min,
        room_max,
        _obstacles_from_spec(set_doc),
        clearance=0.45,
        cell=0.25,
    )
    points = [start]
    if raw:
        for x_pos, z_pos in raw:
            points.append([_round3(x_pos), floor, _round3(z_pos)])
    points.append(goal)
    return _dedupe(points)


def _stand_off(points: list[list[float]], goal: list[float]) -> list[float]:
    best: list[float] | None = None
    best_score = 1e9
    for point in points:
        distance = _dist(point, goal)
        if 0.45 <= distance <= 1.15:
            score = abs(distance - 0.7)
            if score < best_score:
                best = point
                best_score = score
    if best is not None:
        return best
    ranked = sorted(
        (( _dist(point, goal), point) for point in points if _dist(point, goal) > 0.15),
        key=lambda item: item[0],
    )
    return ranked[0][1] if ranked else points[-1]


def _trim_path(points: list[list[float]], end_point: list[float]) -> list[list[float]]:
    trimmed: list[list[float]] = []
    for point in points:
        trimmed.append(point)
        if _same(point, end_point, 0.001):
            break
    if not _same(trimmed[-1], end_point, 0.001):
        trimmed.append(end_point)
    return _dedupe(trimmed)


class _PathBook:
    def __init__(self) -> None:
        self.paths: list[dict[str, Any]] = []
        self.by_id: dict[str, dict[str, Any]] = {}
        self.full_points: dict[str, list[list[float]]] = {}

    def add(self, path_id: str, from_id: str, to_id: str, width_m: float, points: list[list[float]], full: list[list[float]] | None = None) -> None:
        document = {
            "path_id": path_id,
            "from_id": from_id,
            "to_id": to_id,
            "width_m": round(float(width_m), 3),
            "points": points,
        }
        self.paths.append(document)
        self.by_id[path_id] = document
        self.full_points[path_id] = full or points


def _merge_script_anchors(set_doc: dict[str, Any], script: Mapping[str, Any]) -> None:
    """Overlay script anchors onto the set so marks can stand on authored points."""
    extra = script.get("anchors") or {}
    if not isinstance(extra, Mapping):
        return
    anchors = set_doc.setdefault("anchors", {})
    for anchor_id, spec in extra.items():
        if not isinstance(spec, Mapping):
            continue
        pos = spec.get("pos") or spec.get("position") or (0.0, 0.0, 0.0)
        anchors[str(anchor_id)] = {
            "id": str(anchor_id),
            "pos": _vec3(pos),
            "role": str(spec.get("role") or "activity"),
            "facing_yaw_deg": round(float(spec.get("facing_yaw_deg", 0.0)), 2),
            "zone": str(spec.get("zone") or "activity"),
        }


def _heading_deg(ax: float, az: float, bx: float, bz: float) -> float:
    """Godot yaw: atan2(dx, dz), matching ``_desired_yaw`` while a path is moving."""
    return round(math.degrees(math.atan2(bx - ax, bz - az)), 2)


def _mount_chest_socket(set_doc: dict[str, Any]) -> dict[str, list[float]] | None:
    """Replace the unreachable roof slot with a chest-height ModuleSlot.

    ``prop_system.gd`` takes ``socket_pos`` from the first ``ModuleSlot``. On the
    anomaly core that node is ``(0, size.y, 0)`` = ``(0, 3.65, -0.6)``. A thin
    plate whose slot is ``SOCKET_STANDOFF_M`` in front of ``insert_stand``, at
    ``SOCKET_HEIGHT_M``, is the coordinate both the hand and the timeline use.
    """
    anchors = set_doc.get("anchors") or {}
    stand = anchors.get("insert_stand") if isinstance(anchors, Mapping) else None
    if not isinstance(stand, Mapping):
        return None
    pos = _vec3(stand["pos"])
    facing_yaw = float(stand.get("facing_yaw_deg", 180.0))
    radians = math.radians(facing_yaw)
    forward = (math.sin(radians), math.cos(radians))
    socket = [
        _round3(pos[0] + forward[0] * SOCKET_STANDOFF_M),
        SOCKET_HEIGHT_M,
        _round3(pos[2] + forward[1] * SOCKET_STANDOFF_M),
    ]
    normal = [_round3(-forward[0]), 0.0, _round3(-forward[1])]
    for prop in set_doc.get("hero_props") or []:
        if isinstance(prop, dict) and prop.get("module_slot"):
            prop["module_slot"] = False
    plate = {
        "id": "core_module_socket",
        "kind": "crate_beveled",
        "pos": [socket[0], 0.0, socket[2]],
        "size": [0.22, SOCKET_HEIGHT_M, 0.16],
        "yaw_deg": round(facing_yaw, 2),
        "material": "painted_metal",
        "obstacle": False,
        "mount": "floor",
        "module_slot": True,
    }
    heroes = set_doc.setdefault("hero_props", [])
    heroes.insert(0, plate)
    return {"socket_pos": socket, "socket_normal": normal}


def _seed_walk_headings(actor: dict[str, Any]) -> None:
    """Keep the body on the path heading after the move, so the stop does not yaw-snap."""
    moves = actor.get("moves") or []
    if not moves:
        return
    start = actor["start"]["pos"]
    cursor = [float(start[0]), float(start[1])]
    facings = list(actor.get("facing") or [])
    first = moves[0]["points"][0]
    if int(moves[0]["from"]) < 96 and first:
        actor["start"]["yaw_deg"] = _heading_deg(cursor[0], cursor[1], float(first[0]), float(first[1]))
    for move in moves:
        points = move.get("points") or []
        if not points:
            continue
        if len(points) >= 2:
            origin, dest = points[-2], points[-1]
        else:
            origin, dest = cursor, points[-1]
        facings.append({
            "from": int(move["to"]),
            "yaw_deg": _heading_deg(float(origin[0]), float(origin[1]), float(dest[0]), float(dest[1])),
        })
        cursor = [float(points[-1][0]), float(points[-1][1])]
    actor["facing"] = facings


def _collect_paths(set_doc: Mapping[str, Any], requested: Iterable[Mapping[str, Any]]) -> _PathBook:
    book = _PathBook()
    floor = _floor_y(set_doc)
    for raw in set_doc.get("walk_paths") or []:
        if not isinstance(raw, Mapping):
            continue
        points = []
        for point in raw.get("points") or []:
            if isinstance(point, (list, tuple)) and len(point) >= 3:
                points.append(_vec3(point))
            elif isinstance(point, (list, tuple)) and len(point) == 2:
                points.append([_round3(point[0]), floor, _round3(point[1])])
        if len(points) < 2:
            continue
        width = float(raw.get("width_m") or raw.get("clearance_m") or 0.9)
        book.add(
            str(raw.get("path_id") or raw.get("id")),
            str(raw.get("from_id") or raw.get("from")),
            str(raw.get("to_id") or raw.get("to")),
            width,
            _dedupe(points),
        )
    for raw in requested:
        path_id = str(raw["path_id"])
        if path_id in book.by_id:
            continue
        explicit = raw.get("points")
        if isinstance(explicit, list) and len(explicit) >= 2:
            points = []
            for point in explicit:
                if isinstance(point, (list, tuple)) and len(point) >= 3:
                    points.append(_vec3(point))
                elif isinstance(point, (list, tuple)) and len(point) == 2:
                    points.append([_round3(point[0]), floor, _round3(point[1])])
            if len(points) >= 2:
                book.add(
                    path_id,
                    str(raw.get("from_id") or ""),
                    str(raw.get("to_id") or ""),
                    float(raw.get("width_m") or 0.9),
                    _dedupe(points),
                )
                continue
        full = solve_walk_path(set_doc, str(raw["from_id"]), str(raw["to_id"]))
        if raw.get("stand_off"):
            goal = _anchor_pos(set_doc, str(raw["to_id"]))
            stand = _stand_off(full, goal)
            stored = _simplify(_trim_path(full, stand))
            if not any(_same(point, stand, 0.001) for point in stored):
                stored.append(stand)
            stored = _dedupe(stored)
        else:
            stored = _simplify(full)
        if len(stored) < 2:
            stored = [full[0], full[-1]]
        book.add(path_id, str(raw["from_id"]), str(raw["to_id"]), float(raw.get("width_m") or 0.9), stored, full)
    return book


def _scale_class(scene_id: str, length: float, width: float, height: float) -> str:
    if scene_id in {"anomaly_bay", "observation_bay"} or height >= 5.0:
        return "bay"
    if length >= 12.0 and width <= 5.0:
        return "corridor"
    if max(length, width) >= 16.0:
        return "hall"
    if max(length, width) <= 4.0:
        return "intimate"
    return "room"


def _scene_plan(script: Mapping[str, Any], set_doc: Mapping[str, Any], paths: _PathBook) -> dict[str, Any]:
    room_min, room_max = _parse_bounds(set_doc)
    length = round(abs(room_max[2] - room_min[2]), 3)
    width = round(abs(room_max[0] - room_min[0]), 3)
    height = round(abs(room_max[1] - room_min[1]), 3)
    signature = set_doc.get("visual_signature") or {}
    layers = list(signature.get("foreground_midground_background") or ["foreground", "midground", "background"])
    while len(layers) < 3:
        layers.append(layers[-1] if layers else "set")
    rhythm = [part.strip() for part in str(signature.get("value_rhythm") or "").split("/") if part.strip()]
    while len(rhythm) < 3:
        rhythm.append(str(signature.get("silhouette") or "The set remains readable in depth."))
    anchors = set_doc.get("anchors") or {}
    radii: dict[str, float] = {}
    for path in paths.paths:
        for anchor_id in (path["from_id"], path["to_id"]):
            radii[anchor_id] = max(radii.get(anchor_id, 0.0), float(path["width_m"]))
    fallback_radius = min(radii.values()) if radii else 0.8
    zones = []
    for anchor_id, anchor in anchors.items():
        zones.append({
            "zone_id": anchor_id,
            "purpose": f"{anchor.get('role', 'activity')} mark for {anchor_id.replace('_', ' ')}.",
            "center": _vec3(anchor["pos"]),
            "radius_m": round(_clamp(radii.get(anchor_id, fallback_radius), 0.4, 8.0), 3),
        })
    hero_props = []
    for prop in set_doc.get("hero_props") or []:
        prop_id = "anomaly_core" if str(prop.get("kind")) == "anomaly_core" or "anomaly_core" in str(prop.get("id")) else str(prop.get("id"))
        interaction = "operate" if prop.get("module_slot") or "console" in str(prop.get("id")) else "look"
        hero_props.append({
            "prop_id": prop_id,
            "name": prop_id.replace("_", " "),
            "position": _vec3(prop["pos"]),
            "narrative_role": f"Hero {prop.get('kind', 'prop')} placed by the set designer.",
            "interaction": interaction,
        })
    camera_zones = []
    for zone in set_doc.get("camera_zones") or []:
        sizes = [tag for tag in zone.get("tags") or [] if tag in SCHEMA_SHOT_SIZES]
        if not sizes:
            sizes = ["wide"]
        focals = []
        for size in sizes:
            focal = SIZE_TO_FOCAL[size]
            if focal not in focals:
                focals.append(focal)
        camera_zones.append({
            "zone_id": str(zone["id"]),
            "shot_sizes": sizes,
            "focal_lengths_mm": focals,
            "position": _vec3(zone["position"]),
            "look_at": _vec3(zone["look_at"]),
            "notes": f"Set camera zone {zone['id']}.",
        })
    states = signature.get("states") if isinstance(signature.get("states"), dict) else {}
    normal = states.get("normal") if isinstance(states.get("normal"), dict) else {}
    fallback_color = str(normal.get("accent") or "#44C8E2")
    practicals = []
    for fixture in set_doc.get("practical_fixtures") or []:
        color = str(fixture.get("color") or fallback_color)
        practicals.append({
            "light_id": str(fixture["id"]),
            "kind": "practical",
            "position": _vec3(fixture["pos"]),
            "color": color,
            "energy": round(_clamp(float(fixture.get("energy", 0.4)), 0.0, 8.0), 3),
            "motivates": f"{fixture['id'].replace('_', ' ')} is a practical built into the set.",
        })
    door = dict(set_doc.get("door") or {})
    wall = str(door.get("wall") or "back")
    door_x = float(door.get("x", door.get("pos", 0.0)))
    if wall == "front":
        portal = [door_x, room_min[1], room_min[2]]
    elif wall == "left":
        portal = [room_min[0], room_min[1], door_x]
    elif wall == "right":
        portal = [room_max[0], room_min[1], door_x]
    else:
        portal = [door_x, room_min[1], room_max[2]]
    entry = anchors.get("entry_threshold") or {}
    portal_yaw = schema_yaw_from_set(float(entry.get("facing_yaw_deg", 180.0)))
    preset = str(set_doc.get("lighting_profile") or "cold_industrial")
    if preset not in SIZE_TO_FOCAL and preset not in {
        "backlit_silhouette",
        "warm_interior",
        "daylight_natural",
        "high_contrast_drama",
        "night_exterior",
        "red_alert",
        "low_key_suspense",
        "soft_dialogue",
        "cold_industrial",
    }:
        preset = "cold_industrial"
    return {
        "version": 1,
        "scene_id": str(script["scene_id"]),
        "scene_type": str(script.get("scene_type") or script["scene_id"]),
        "purpose": str(script.get("scene_purpose") or "The scene holds the episode's action."),
        "architecture_scale": {
            "class": _scale_class(str(script["scene_id"]), length, width, height),
            "length_m": length,
            "width_m": width,
            "height_m": height,
        },
        "entry_exit": [{
            "portal_id": str(door.get("id") or "main_entry"),
            "kind": "both",
            "position": _vec3(portal),
            "yaw_deg": portal_yaw,
            "connects_to": "station airlock",
        }],
        "activity_zones": zones,
        "hero_props": hero_props,
        "walk_paths": paths.paths,
        "camera_zones": camera_zones,
        "practical_lights": practicals,
        "depth_layers": {
            "foreground": {"description": rhythm[0], "elements": [str(layers[0])]},
            "midground": {"description": rhythm[1], "elements": [str(layers[1])]},
            "background": {"description": rhythm[2], "elements": [str(layers[2])]},
        },
        "visual_signature": str(signature.get("silhouette") or "A recognizable cinematic set."),
        "lighting_preset": preset,
    }


def _resolve_mark(
    spec: Mapping[str, Any],
    set_doc: Mapping[str, Any],
    paths: _PathBook,
) -> tuple[list[float], float, list[float]]:
    if spec.get("stand_off_path"):
        path = paths.by_id[str(spec["stand_off_path"])]
        goal_id = str(spec.get("toward_anchor_id") or path["to_id"])
        goal = _anchor_pos(set_doc, goal_id)
        full = paths.full_points.get(path["path_id"], path["points"])
        position = _stand_off(full, goal)
        yaw = schema_yaw_toward(position, goal)
        direction = _vec3(goal)
        flat = [round(direction[0] - position[0], 4), round(direction[2] - position[2], 4)]
        length = math.hypot(flat[0], flat[1]) or 1.0
        facing = [round(flat[0] / length, 4), round(flat[1] / length, 4)]
        return position, yaw, facing
    anchor_id = str(spec["anchor_id"])
    anchor = set_doc["anchors"][anchor_id]
    position = _vec3(anchor["pos"])
    set_yaw = float(anchor.get("facing_yaw_deg", 0.0))
    return position, schema_yaw_from_set(set_yaw), facing_from_set_yaw(set_yaw)


def _camera_from_solved(solved: Mapping[str, Any]) -> dict[str, Any]:
    camera = (solved.get("cameras") or [{}])[0]
    if "pos" not in camera:
        raise CoordinateProvenanceError("cinematic director returned a camera without a solved position")
    start = _vec3(camera["pos"])
    end = _vec3(camera.get("pos_to") or camera["pos"])
    look_start = _vec3(camera["look_at"])
    look_end = _vec3(camera.get("look_to") or camera["look_at"])
    travel = _dist(start, end)
    look_travel = _dist(look_start, look_end)
    movement = str(solved.get("camera_movement") or "static")
    if travel < 0.02 and look_travel < 0.02:
        mode, easing = "static", "hold"
    elif movement == "tracking":
        mode, easing = "track", "ease_in_out"
    elif movement == "pan":
        mode, easing = "pan", "ease_out"
    else:
        mode, easing = "dolly", "ease_in_out"
    return {
        "mode": mode,
        "start": start,
        "end": end,
        "look_at_start": look_start,
        "look_at_end": look_end,
        "easing": easing,
        "angle": _pitch_angle(start, look_start),
    }


def _embed_performance(plan: Mapping[str, Any]) -> dict[str, Any]:
    embedded = copy.deepcopy(dict(plan))
    embedded.pop("version", None)
    embedded.pop("$schema", None)
    return embedded


def _performance(
    director: PerformanceDirector,
    *,
    shot_id: str,
    scene_id: str,
    spec: Mapping[str, Any],
    duration: float,
    start_s: float = 0.0,
) -> dict[str, Any]:
    plan = director.plan(
        str(spec["actor_id"]),
        str(spec["intent"]),
        persona_id=str(spec.get("persona_id") or spec["actor_id"]),
        duration_s=max(0.75, float(duration) - float(start_s)),
        start_s=float(start_s),
        target_id=spec.get("target_id"),
        partner_id=spec.get("partner_id"),
        prop_id=spec.get("prop_id"),
        shot_id=shot_id,
        scene_id=scene_id,
        intensity=float(spec.get("intensity", 0.7)),
    )
    gait = spec.get("gait") or "director"
    if gait == "persona":
        plan["locomotion_mode"] = str(director.persona(str(spec["actor_id"]))["locomotion"]["mode"])
    elif gait in GAIT_CYCLE or gait in {"jog", "sprint", "crouch", "sit", "none"}:
        plan["locomotion_mode"] = str(gait)
    return plan


def _beat_document(shot: Mapping[str, Any]) -> dict[str, Any]:
    spec = shot["spec"]
    return {
        "version": 1,
        "beat_id": spec["beat_id"],
        "scene_id": shot["scene_id"],
        "order": int(spec["order"]),
        "character_goal": spec["character_goal"],
        "event_change": spec["event_change"],
        "emotional_shift": spec["emotional_shift"],
        "conflict": spec["conflict"],
        "audience_must_know": list(spec["audience_must_know"]),
        "visual_must_show": list(spec["visual_must_show"]),
        "key_props": list(spec.get("key_props") or []),
        "expected_shot_effect": {
            "shot_size": spec["shot_size"],
            "effect": spec["expected_effect"],
        },
        "dialogue_lines": [],
    }


def _schema_blocking(blocking: Mapping[str, Any]) -> dict[str, Any]:
    """Drop runtime-only move keys the shot-plan schema does not list."""
    cleaned = copy.deepcopy(dict(blocking))
    for move in cleaned.get("moves") or []:
        if isinstance(move, dict):
            move.pop("ramp_s", None)
    return cleaned


def _shot_plan_document(shot: Mapping[str, Any], performances: list[dict[str, Any]]) -> dict[str, Any]:
    spec = shot["spec"]
    camera = shot["camera"]
    transition_in = "fade_from_black" if spec["order"] == 0 else "cut"
    transition_out = "fade_to_black" if spec.get("last") else "cut"
    transition_duration = 0 if transition_in == "cut" and transition_out == "cut" else 0.4
    return {
        "version": 1,
        "shot_id": spec["shot_id"],
        "scene_id": shot["scene_id"],
        "beat_id": spec["beat_id"],
        "panel_id": spec["panel_id"],
        "episode_id": shot["episode_id"],
        "duration": float(spec["duration"]),
        "narrative_purpose": spec["narrative_purpose"],
        "emotional_intent": spec["emotional_intent"],
        "subject_ids": list(spec.get("subjects") or []),
        "visual_focus": spec["focus"],
        "shot_size": spec["shot_size"],
        "camera_angle": camera["angle"],
        "focal_length_mm": int(shot["focal_length_mm"]),
        "sensor_width_mm": 36,
        "sensor_height_mm": 20.25,
        "camera_path": {
            "mode": camera["mode"],
            "start": camera["start"],
            "end": camera["end"],
            "look_at_start": camera["look_at_start"],
            "look_at_end": camera["look_at_end"],
            "easing": camera["easing"],
        },
        "focus_target": spec["focus_target"],
        "blocking_plan": _schema_blocking(shot["blocking"]),
        "performance_plan": [_embed_performance(plan) for plan in performances],
        "lighting_profile": {
            "preset_id": spec["lighting_preset"],
            "inherit_scene_key": True,
            "energy_scale": float(shot.get("energy_scale", 1.0)),
        },
        "continuity_constraints": list(spec.get("continuity") or []),
        "sound_plan": {
            "ambience": spec["ambience"],
            "foley": list(spec.get("foley") or []),
            "dialogue_line_ids": [],
            "music": spec["music"],
            "sync": "picture_locked",
        },
        "transition": {
            "in": transition_in,
            "out": transition_out,
            "duration_s": transition_duration,
        },
        "quality_requirements": {
            "tier": shot["render_tier"],
            "must_pass": ["readable action", "motivated camera"],
            "notes": spec["quality_notes"],
        },
    }


def _energy_scale(rig: Mapping[str, Any], base: Mapping[str, Any], role: str) -> float:
    base_energy = float((base.get(role) or {}).get("energy") or 0.0)
    rig_energy = float((rig.get(role) or {}).get("energy") or 0.0)
    if base_energy <= 1e-6:
        return 1.0
    return round(_clamp(rig_energy / base_energy, 0.0, 4.0), 4)


def _lighting_plan(
    scene_id: str,
    set_doc: Mapping[str, Any],
    prepared: list[dict[str, Any]],
    style: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    director = LightingDirector()
    inputs = []
    for shot in prepared:
        inputs.append({
            "id": shot["spec"]["shot_id"],
            "shot_type": shot["spec"]["solver_shot"],
            "type": shot["spec"]["solver_shot"],
            "lighting_preset": shot["spec"]["lighting_preset"],
            "alert": bool(shot["spec"].get("alert")),
            "cameras": [{
                "pos": shot["camera"]["start"],
                "look_at": shot["camera"]["look_at_start"],
            }],
            "primary_subject": (shot["spec"].get("subjects") or [""])[0],
            "actor_positions": shot["director_beat"].get("actor_positions") or {},
        })
    runtime = director.plan_scene_lighting(set_doc, inputs, style)
    base_preset = str(set_doc.get("lighting_profile") or runtime.get("preset_id") or "cold_industrial")
    base = director.get_preset(base_preset)
    key = [ _clamp(float(item), -1.0, 1.0) for item in runtime["key_direction"][:3] ]
    rigs = []
    for shot in prepared:
        shot_id = shot["spec"]["shot_id"]
        rig = runtime["by_shot"][shot_id]
        preset_id = str(shot["spec"]["lighting_preset"])
        rigs.append({
            "shot_id": shot_id,
            "preset_id": preset_id,
            "use_locked_key": True,
            "key_energy_scale": _energy_scale(rig, base, "key"),
            "fill_energy_scale": _energy_scale(rig, base, "fill"),
            "rim_energy_scale": _energy_scale(rig, base, "rim"),
            "practical_ids": [
                str(item.get("id"))
                for item in rig.get("practicals") or []
                if re.fullmatch(r"[a-z][a-z0-9_]*", str(item.get("id") or ""))
            ],
            "notes": f"{preset_id.replace('_', ' ')} rig keeps the locked scene key.",
        })
        shot["energy_scale"] = rigs[-1]["key_energy_scale"]
    plan = {
        "version": 1,
        "scene_id": scene_id,
        "key_direction_locked": {"locked": True, "dir": [round(item, 6) for item in key]},
        "preset_id": base_preset,
        "per_shot_rigs": rigs,
    }
    return plan, runtime


def _render_plan(script: Mapping[str, Any], prepared: list[dict[str, Any]], fps: int) -> dict[str, Any]:
    shots = []
    for shot in prepared:
        spec = shot["spec"]
        shots.append({
            "shot_id": spec["shot_id"],
            "scene_id": shot["scene_id"],
            "beat_id": spec["beat_id"],
            "panel_id": spec["panel_id"],
            "order": int(spec["order"]),
            "duration": float(spec["duration"]),
            "seed": int(script.get("seed", 1)) + int(spec["order"]),
        })
    return {
        "version": 1,
        "episode_id": str(script["episode_id"]),
        "style_id": str(script["style_id"]),
        "production_profile": str(script.get("production_profile") or "cinematic"),
        "render_tier": str(script.get("render_tier") or "STANDARD"),
        "seed": int(script.get("seed", 1)),
        "fixed_fps": int(fps),
        "shots": shots,
        "continuity_checkpoints": list(script.get("continuity_checkpoints") or []),
    }


def _storyboard(script: Mapping[str, Any], beats: list[dict[str, Any]], prepared: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "version": 1,
        "episode_id": str(script["episode_id"]),
        "style_id": str(script["style_id"]),
        "beats_summary": [
            {
                "beat_id": beat["beat_id"],
                "scene_id": beat["scene_id"],
                "order": beat["order"],
                "summary": beat["event_change"]["summary"],
            }
            for beat in beats
        ],
        "panels": [
            {
                "panel_id": shot["spec"]["panel_id"],
                "order": int(shot["spec"]["order"]),
                "beat_id": shot["spec"]["beat_id"],
                "scene_id": shot["scene_id"],
                "shot_size": shot["spec"]["shot_size"],
                "description": shot["spec"]["description"],
                "duration": float(shot["spec"]["duration"]),
                "camera_angle": shot["camera"]["angle"],
                "focal_length_mm": int(shot["focal_length_mm"]),
                "subject_ids": list(shot["spec"].get("subjects") or []),
                "dialogue_line_ids": [],
                "visual_focus": shot["spec"]["visual_focus_prose"],
            }
            for shot in prepared
        ],
    }


def _stage3d(
    script: Mapping[str, Any],
    set_doc: Mapping[str, Any],
    prepared: list[dict[str, Any]],
    performances: list[dict[str, Any]],
    lighting_runtime: Mapping[str, Any],
    style: Mapping[str, Any],
    fps: int,
    width: int,
    height: int,
    paths: _PathBook,
) -> dict[str, Any]:
    from tools.m7.golden_frames import select_character_asset

    total_frames = sum(int(shot["frames"]) for shot in prepared)
    actors: dict[str, Any] = {}
    for shot in prepared:
        for spec in shot["spec"].get("performances") or []:
            actor_id = str(spec["actor_id"])
            if actor_id in actors:
                continue
            director = PerformanceDirector(fps=fps)
            persona = director.persona(actor_id)
            defaults = director.persona_defaults(actor_id)
            selected = select_character_asset(actor_id, emit_warning=False)
            mark = next(item for item in shot["blocking"]["marks"] if item["actor_id"] == actor_id and item["at"] in {"start", "hold"})
            library = ROOT / "media" / "assets3d" / "cc0" / "quaternius_universal_animation_library" / "UAL1_Standard.glb"
            root_motion = library.with_name("UAL1_Standard_RM.glb")
            actors[actor_id] = {
                "name": str(persona.get("display_name") or actor_id),
                "persona_id": actor_id,
                "model": selected.get("path") or "",
                "asset_approved": bool(selected.get("approved")),
                "asset_source": selected.get("source"),
                "height_m": float(persona.get("body", {}).get("height_m", 1.7)),
                "gait": str(defaults.get("runtime_gait") or "casual"),
                "posture_profile": copy.deepcopy(defaults.get("posture") or {}),
                "idle_style": {
                    "linlan": "alert_idle",
                    "chen": "professional_idle",
                    "director_zhou": "professional_idle",
                    "dr_su": "conversation_idle",
                }.get(actor_id, "professional_idle"),
                "start": {"pos": [mark["position"][0], mark["position"][2]], "yaw_deg": mark["yaw_deg"]},
                "moves": [],
                "clips": [{"from": 0, "to": total_frames, "clip": "idle", "speed": 1.0}],
                "persona": actor_id,
                "performance_plans": [],
                "look": {"costume_id": f"{actor_id}_m7_primary", "preserve_materials": True},
                "animation": {
                    "library": library.resolve().as_posix() if library.is_file() else "",
                    "root_motion_library": root_motion.resolve().as_posix() if root_motion.is_file() else "",
                    "sources": ["library", "own"],
                },
                "capabilities": {"tier": "TIER_A", "blendshapes": True, "has_fingers": True},
            }
    for shot in prepared:
        start_frame = int(shot["start_frame"])
        for move in shot["blocking"]["moves"]:
            actor = actors[move["actor_id"]]
            path = paths.by_id[move["path_id"]]
            actor["moves"].append({
                "from": start_frame + int(round(float(move["start_s"]) * fps)),
                "to": start_frame + int(round((float(move["start_s"]) + float(move["duration_s"])) * fps)),
                "points": [[point[0], point[2]] for point in path["points"][1:]],
                # Casual uses the walk clip whose stride is ~1.01 m/s. The path
                # length was authored so the ramped cruise matches that stride.
                "gait": "casual",
                "ramp_s": round(float(move.get("ramp_s", 0.40)), 3),
            })
        for plan in shot["performances"]:
            actors[plan["actor_id"]]["performance_plans"].append(plan)
    for actor in actors.values():
        actor["persona"] = str(actor.get("persona_id") or actor.get("persona") or "")
        _seed_walk_headings(actor)
        if actor["performance_plans"]:
            actor["performance_plan"] = actor["performance_plans"][0]
    socket_mount = _mount_chest_socket(set_doc) if isinstance(set_doc, dict) else None
    if socket_mount is not None:
        stand = (set_doc.get("anchors") or {}).get("insert_stand") or {}
        socket_yaw = round(float(stand.get("facing_yaw_deg", 180.0)), 2)
        for shot in prepared:
            intents = {item.get("intent") for item in shot["spec"].get("performances") or []}
            if "insert_module" not in intents:
                continue
            for spec in shot["spec"].get("performances") or []:
                if spec.get("intent") != "insert_module":
                    continue
                actors[str(spec["actor_id"])].setdefault("facing", []).append({
                    "from": int(shot["start_frame"]),
                    "yaw_deg": socket_yaw,
                })
    signature = set_doc.get("visual_signature") or {}
    states = signature.get("states") if isinstance(signature.get("states"), dict) else {}
    alert = states.get("alert") if isinstance(states.get("alert"), dict) else {}
    alert_color = str(alert.get("accent") or alert.get("emissive") or "#EF4237")
    core = next((prop for prop in set_doc.get("hero_props") or [] if "anomaly" in str(prop.get("id"))), None)
    core_pos = _prop_focus(core) if isinstance(core, Mapping) else None
    events: list[dict[str, Any]] = []
    vfx_events: list[dict[str, Any]] = []
    interactions: dict[str, Any] = {}
    alert_shots = [shot for shot in prepared if shot["spec"].get("alert")]
    alert_onset: int | None = None
    if alert_shots:
        first = alert_shots[0]
        last = alert_shots[-1]
        alarm_at = int(first["start_frame"])
        delay = min(int(round(ALERT_ONSET_DELAY_S * fps)), max(8, int(first["frames"]) // 3))
        alert_onset = alarm_at + delay
        visual_end = int(last["start_frame"]) + int(last["frames"])
        events.append({
            "type": "red_alert",
            "from": alert_onset,
            "to": visual_end,
            "intensity": 1.0,
            "target": "anomaly_core",
        })
        events.append({
            "type": "emissive",
            "from": alert_onset,
            "to": visual_end,
            "target": "anomaly_core",
            "color": alert_color,
        })
        spark = {
            "type": "sparks",
            "from": alert_onset,
            "to": min(visual_end, alert_onset + max(8, fps // 2)),
            "target": "anomaly_core",
        }
        if core_pos is not None:
            spark["position"] = core_pos
        events.append(spark)
        # alarm_sfx stays on the first frame of the alert shot. The picture waits
        # until alert_onset so the wide can show cyan, then the slam.
        events.append({"type": "alarm_sfx", "from": alarm_at, "id": "alarm_tone", "target": "anomaly_core"})
        spark_plan = {
            "from": alert_onset,
            "to": visual_end,
            "shot_id": first["spec"]["shot_id"],
            "equipment_state": "alert",
            "effects": {
                "contact_sparks": {
                    "kind": "contact_sparks",
                    "enabled": True,
                    "motivated": True,
                    "amount": 8,
                    "one_shot": True,
                },
                "light_flicker": {
                    "kind": "light_flicker",
                    "enabled": True,
                    "motivated": True,
                    "amount": 0,
                    "rate_hz": 9.0,
                    "depth": 0.72,
                    "color": alert_color,
                },
                "energy_arc": {"kind": "energy_arc", "enabled": False, "motivated": False, "amount": 0},
                "mechanical_motion": {"kind": "mechanical_motion", "enabled": False, "motivated": False, "amount": 0},
                "dynamic_screen": {"kind": "dynamic_screen", "enabled": False, "motivated": False, "amount": 0},
                "air_dust": {"kind": "air_dust", "enabled": False, "motivated": False, "amount": 0},
                "low_fog": {"kind": "low_fog", "enabled": False, "motivated": False, "amount": 0},
                "smoke_steam": {"kind": "smoke_steam", "enabled": False, "motivated": False, "amount": 0},
                "rain_snow": {"kind": "rain_snow", "enabled": False, "motivated": False, "amount": 0},
            },
        }
        if core_pos is not None:
            spark_plan["position"] = core_pos
        vfx_events.append(spark_plan)
    performance_director = PerformanceDirector(fps=fps)
    for shot in prepared:
        intents = {item["intent"] for item in shot["spec"].get("performances") or []}
        start = int(shot["start_frame"])
        frames = int(shot["frames"])
        if "handoff_module" in intents:
            giver = next(item["actor_id"] for item in shot["spec"]["performances"] if item["intent"] == "handoff_module")
            partner = next(item.get("partner_id") for item in shot["spec"]["performances"] if item["actor_id"] == giver)
            prop_id = next((item.get("prop_id") or "key_module") for item in shot["spec"]["performances"] if item["actor_id"] == giver)
            handoff = performance_director.build_handoff_timeline(
                giver_id=giver,
                receiver_id=str(partner),
                prop_id=str(prop_id),
                start_frame=start,
                duration_frames=frames,
            )
            handoff["prop_timeline"]["mutual_contact_window"] = list(handoff["mutual_contact_window"])
            interactions[shot["spec"]["shot_id"]] = handoff
        if "insert_module" in intents:
            actor_id = next(item["actor_id"] for item in shot["spec"]["performances"] if item["intent"] == "insert_module")
            prop_id = next((item.get("prop_id") or "key_module") for item in shot["spec"]["performances"] if item["actor_id"] == actor_id)
            # Let the 90° turn onto the socket finish before the hands reach.
            lead = 24 if frames > 68 else 0
            install = performance_director.build_install_timeline(
                actor_id=actor_id,
                prop_id=str(prop_id),
                start_frame=start + lead,
                duration_frames=max(44, frames - lead),
            )
            if socket_mount is not None:
                install["prop_timeline"]["socket_pos"] = list(socket_mount["socket_pos"])
                install["prop_timeline"]["socket_normal"] = list(socket_mount["socket_normal"])
                install["socket_pos"] = list(socket_mount["socket_pos"])
                install["socket_normal"] = list(socket_mount["socket_normal"])
            interactions[shot["spec"]["shot_id"]] = install
    shots = []
    for shot in prepared:
        solved = copy.deepcopy(shot["solved"])
        solved["id"] = shot["spec"]["shot_id"]
        solved["from"] = int(shot["start_frame"])
        solved["frames"] = int(shot["frames"])
        solved["beat_id"] = shot["spec"]["beat_id"]
        solved["director_beat"] = shot["director_beat"]
        solved["compile_meta"] = {
            "solver_shot": shot["spec"]["solver_shot"],
            "requested_focal_mm": shot["spec"].get("requested_focal_mm"),
            "performance_specs": copy.deepcopy(shot["spec"].get("performances") or []),
            "alert": bool(shot["spec"].get("alert")),
        }
        rig = copy.deepcopy(lighting_runtime["by_shot"][shot["spec"]["shot_id"]])
        if alert_onset is not None and shot["spec"]["shot_id"] == alert_shots[0]["spec"]["shot_id"]:
            rig = _cyan_hold_rig(rig)
            solved["compile_meta"]["alert_onset_frame"] = alert_onset
            solved["compile_meta"]["cyan_hold"] = True
        solved["shot_lighting"] = rig
        if shot["spec"]["shot_id"] in interactions:
            solved["interaction"] = interactions[shot["spec"]["shot_id"]]
        # The insert solver names the prop. QC then treats the module, sitting
        # on the console, as the subject and calls the desk an occlusion.
        # The script's actors are the people the shot has to frame.
        script_subjects = [str(item) for item in (shot["spec"].get("subjects") or []) if item]
        if script_subjects:
            solved["primary_subject"] = script_subjects[0]
            if len(script_subjects) > 1:
                solved["secondary_subject"] = script_subjects[1]
        shots.append(solved)
    props = _key_module_prop(prepared, interactions, set_doc)
    _fit_playback_cameras(shots, actors, set_doc, props)
    return {
        "version": 1,
        "renderer": "godot3d",
        "mode": "generic",
        "production_profile": str(script.get("production_profile") or "cinematic"),
        "style_bible": copy.deepcopy(style),
        "width": width,
        "height": height,
        "fps": fps,
        "total_frames": total_frames,
        "camera_sensor_width_mm": SENSOR_WIDTH_MM,
        "camera_sensor_height_mm": SENSOR_HEIGHT_MM,
        "title": str(script.get("title") or script["episode_id"]),
        "scene_type": str(script.get("scene_type") or script["scene_id"]),
        "scene_id": str(script["scene_id"]),
        "set": set_doc,
        "lighting_profile": str(set_doc.get("lighting_profile") or "cold_industrial"),
        "lighting_rig": copy.deepcopy(lighting_runtime["scene_rig"]),
        "shot_lighting": {shot["id"]: copy.deepcopy(shot["shot_lighting"]) for shot in shots},
        "actors": actors,
        "props": props,
        "shots": shots,
        "events": events,
        "vfx_events": vfx_events,
        "interactions": interactions,
        "speech": [],
        "captions": [],
        "performances": performances,
        "intentional_holds": _dramatic_holds(shots),
        "meta": {
            "spec": "M7.17",
            "ir": "M7.9",
            "episode_id": str(script["episode_id"]),
            "dialogue": "silent",
        },
    }


def _prepare_shots(
    script: Mapping[str, Any],
    set_doc: Mapping[str, Any],
    paths: _PathBook,
    fps: int,
) -> list[dict[str, Any]]:
    prepared: list[dict[str, Any]] = []
    cursor = 0
    shots = list(script["shots"])
    for index, spec in enumerate(shots):
        duration = float(spec["duration"])
        frames = int(round(duration * fps))
        marks = []
        positions: dict[str, list[float]] = {}
        ends: dict[str, list[float]] = {}
        facings: dict[str, list[float]] = {}
        for raw_mark in spec.get("marks") or []:
            position, yaw, facing = _resolve_mark(raw_mark, set_doc, paths)
            at = str(raw_mark["at"])
            actor_id = str(raw_mark["actor_id"])
            marks.append({
                "actor_id": actor_id,
                "at": at,
                "position": position,
                "yaw_deg": yaw,
            })
            facings[actor_id] = facing
            if at in {"start", "hold"}:
                positions[actor_id] = position
            if at == "end":
                ends[actor_id] = position
        for actor_id, position in ends.items():
            positions.setdefault(actor_id, position)
        moves = []
        for raw_move in spec.get("moves") or []:
            start_s = max(0.0, float(raw_move["start_s"]))
            span = float(raw_move["duration_s"])
            if start_s + span > duration:
                span = max(0.05, duration - start_s - 0.01)
            move = {
                "actor_id": str(raw_move["actor_id"]),
                "path_id": str(raw_move["path_id"]),
                "start_s": round(start_s, 3),
                "duration_s": round(span, 3),
            }
            if raw_move.get("ramp_s") is not None:
                move["ramp_s"] = round(float(raw_move["ramp_s"]), 3)
            moves.append(move)
        prop_event = None
        focus_id = spec.get("prop_focus_id")
        if focus_id:
            prop = next(item for item in set_doc.get("hero_props") or [] if item.get("id") == focus_id)
            prop_event = {
                "event": str(spec.get("prop_event") or "inspect"),
                "prop_id": str(spec.get("prop_event_id") or spec["focus_target"]["target_id"]),
                "position": _prop_focus(prop),
            }
        speaker = str(spec.get("speaker") or "")
        listener = str(spec.get("listener") or "")
        director_beat = {
            "beat_id": spec["beat_id"],
            "duration": duration,
            "frames": frames,
            "speaker": speaker,
            "listener": listener,
            "emotion": str(spec.get("emotion") or "neutral"),
            "action": str(spec.get("action") or "observe"),
            "narrative_importance": float(spec.get("importance", 0.5)),
            "preferred_shot": str(spec["solver_shot"]),
            "description": spec["description"],
            "actor_positions": positions,
            "actor_end_positions": ends,
            "actor_facings": facings,
            "actor_heights": {
                actor_id: float(PerformanceDirector(fps=fps).persona(actor_id)["body"]["height_m"])
                for actor_id in positions
            },
            "lines": [],
        }
        if prop_event is not None:
            director_beat["prop_event"] = prop_event
        note = spec.get("blocking_notes") or "Blocking uses set anchors and authored walk paths."
        prepared.append({
            "spec": spec,
            "scene_id": str(script["scene_id"]),
            "episode_id": str(script["episode_id"]),
            "render_tier": str(script.get("render_tier") or "STANDARD"),
            "order_index": index,
            "last": index == len(shots) - 1,
            "duration": duration,
            "frames": frames,
            "start_frame": cursor,
            "focal_length_mm": snap_focal_length(float(spec["requested_focal_mm"])),
            "blocking": {"marks": marks, "moves": moves, "notes": note},
            "director_beat": director_beat,
            "performances": [],
        })
        prepared[-1]["spec"] = dict(spec)
        prepared[-1]["spec"]["last"] = prepared[-1]["last"]
        cursor += frames
    director = CinematicDirector(fps=fps)
    for shot in prepared:
        solved = director.plan_beat(shot["director_beat"], start_frame=int(shot["start_frame"]), layout=set_doc)
        shot["camera"] = _camera_from_solved(solved)
        playback = copy.deepcopy(solved)
        _stamp_physical_lens(playback, int(shot["focal_length_mm"]), set_doc.get("camera_bounds"))
        shot["solved"] = playback
    return prepared


def _authorized_points(set_doc: Mapping[str, Any], scene_plan: Mapping[str, Any]) -> list[list[float]]:
    points: list[list[float]] = []
    for anchor in (set_doc.get("anchors") or {}).values():
        points.append(_vec3(anchor["pos"]))
    for path in scene_plan.get("walk_paths") or []:
        points.extend(_vec3(point) for point in path.get("points") or [])
    for prop in set_doc.get("hero_props") or []:
        points.append(_vec3(prop["pos"]))
        points.append(_prop_focus(prop))
    for zone in set_doc.get("camera_zones") or []:
        points.append(_vec3(zone["position"]))
        points.append(_vec3(zone["look_at"]))
    for fixture in set_doc.get("practical_fixtures") or []:
        points.append(_vec3(fixture["pos"]))
    for portal in scene_plan.get("entry_exit") or []:
        points.append(_vec3(portal["position"]))
    return points


def _position_allowed(position: Iterable[float], allowed: list[list[float]]) -> bool:
    return any(_same(position, point) for point in allowed)


_DECLARED_INTERACTIONS = frozenset(
    {"pickup", "handoff", "install_into_socket", "install_module", "use"}
)
_ACTION_FRAME_KEYS = (
    "from",
    "to",
    "start_frame",
    "end_frame",
    "contact_frame",
    "release_frame",
    "transfer_frame",
    "align_frame",
    "insert_frame",
    "lock_frame",
    "online_frame",
    "withdraw_end_frame",
)


def _action_name(item: Mapping[str, Any]) -> str:
    return str(item.get("action") or item.get("state") or "").strip().lower()


def _action_window(item: Mapping[str, Any]) -> tuple[int, int]:
    start = int(item.get("from", item.get("start_frame", 0)))
    if "to" in item:
        end = int(item["to"])
    elif "withdraw_end_frame" in item:
        end = int(item["withdraw_end_frame"]) + 1
    elif "end_frame" in item:
        end = int(item["end_frame"]) + 1
    elif "release_frame" in item:
        end = int(item["release_frame"]) + 1
    else:
        end = start + 1
    return start, max(end, start)


def _shift_action(item: Mapping[str, Any], delta: int) -> dict[str, Any]:
    shifted = copy.deepcopy(dict(item))
    for key in _ACTION_FRAME_KEYS:
        value = shifted.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            shifted[key] = value + delta
    window = shifted.get("mutual_contact_window")
    if isinstance(window, list) and len(window) >= 2:
        shifted["mutual_contact_window"] = [int(window[0]) + delta, int(window[1]) + delta]
    stages = shifted.get("stages")
    if isinstance(stages, list):
        for stage in stages:
            if not isinstance(stage, dict):
                continue
            for key in ("from", "to"):
                if isinstance(stage.get(key), int) and not isinstance(stage.get(key), bool):
                    stage[key] = int(stage[key]) + delta
    nested = shifted.get("prop_timeline")
    if isinstance(nested, dict):
        shifted["prop_timeline"] = _shift_action(nested, delta)
    return shifted


def _belongs_on_shot(item: Mapping[str, Any], shot_id: str, start: int, end: int) -> bool:
    action_start, action_end = _action_window(item)
    if action_end <= start or action_start >= end:
        return False
    if _action_name(item) not in _DECLARED_INTERACTIONS:
        return True
    owner = str(item.get("shot_id") or "")
    if owner:
        return owner == shot_id
    return True


def _held_prelude(action: Mapping[str, Any], until: int) -> dict[str, Any]:
    name = _action_name(action)
    if name == "handoff":
        actor = str(action.get("from_actor") or action.get("giver") or "")
        side = str(action.get("giver_side") or action.get("side") or "right")
    else:
        actor = str(action.get("actor") or action.get("owner") or action.get("from_actor") or "")
        side = str(action.get("side") or "right")
    return {
        "action": "held",
        "actor": actor,
        "side": side,
        "from": 0,
        "to": until,
    }


def _slice_prop_timeline(
    timeline: list[Any],
    shot_id: str,
    start: int,
    end: int,
) -> list[dict[str, Any]]:
    """Keep actions this shot actually plays, on the shot's local clock.

    A copied episode timeline still names the handoff and the insert on every
    slice. QC then treats a shot that never reaches that frame as a declared
    interaction with no contact. Shots that do contain the action keep it,
    shifted so the local render includes the transfer or the lock.
    """
    kept: list[dict[str, Any]] = []
    for item in timeline:
        if not isinstance(item, dict) or not _belongs_on_shot(item, shot_id, start, end):
            continue
        action = _action_name(item)
        if action in _DECLARED_INTERACTIONS:
            kept.append(_shift_action(item, -start))
            continue
        action_start, action_end = _action_window(item)
        local = copy.deepcopy(item)
        local["from"] = max(action_start, start) - start
        local["to"] = min(action_end, end) - start
        if int(local["to"]) > int(local["from"]):
            kept.append(local)
    if kept:
        first_from = int(kept[0].get("from", 0))
        if first_from > 0 and _action_name(kept[0]) in _DECLARED_INTERACTIONS:
            prelude = _held_prelude(kept[0], first_from)
            if prelude["actor"]:
                kept.insert(0, prelude)
    return kept


def _xz_at_frame(actor: Mapping[str, Any], frame: int) -> list[float]:
    start = actor.get("start") or {}
    pos = start.get("pos") or [0.0, 0.0]
    point = [float(pos[0]), float(pos[1])]
    for move in actor.get("moves") or []:
        if not isinstance(move, dict) or int(move.get("to", 0)) > frame:
            continue
        points = move.get("points") or []
        if points:
            point = [float(points[-1][0]), float(points[-1][1])]
    return point


def _yaw_at_frame(actor: Mapping[str, Any], frame: int) -> float:
    start = actor.get("start") or {}
    yaw = float(start.get("yaw_deg", 0.0))
    for entry in actor.get("facing") or []:
        if isinstance(entry, dict) and int(entry.get("from", 0)) <= frame and "yaw_deg" in entry:
            yaw = float(entry["yaw_deg"])
    return yaw


def _isolate_shot_clock(stage: dict[str, Any], shot_id: str, start: int, end: int) -> None:
    """Rebase one shot onto frame 0 and drop interactions it does not contain."""
    frames = max(1, end - start)
    props = stage.get("props")
    if isinstance(props, dict):
        for spec in props.values():
            if not isinstance(spec, dict):
                continue
            timeline = spec.get("timeline", spec.get("actions"))
            if isinstance(timeline, list):
                spec["timeline"] = _slice_prop_timeline(timeline, shot_id, start, end)
    interactions = stage.get("interactions")
    if isinstance(interactions, dict):
        current = interactions.get(shot_id)
        stage["interactions"] = (
            {shot_id: _shift_action(current, -start)} if isinstance(current, dict) else {}
        )
    for shot in stage.get("shots") or []:
        if not isinstance(shot, dict):
            continue
        interaction = shot.get("interaction")
        if isinstance(interaction, dict) and str(shot.get("id")) == shot_id:
            shot["interaction"] = _shift_action(interaction, -start)
        elif "interaction" in shot and str(shot.get("id")) == shot_id:
            shot.pop("interaction", None)
    actors = stage.get("actors")
    if not isinstance(actors, dict):
        return
    for actor in actors.values():
        if not isinstance(actor, dict):
            continue
        origin = actor.get("start")
        if isinstance(origin, dict):
            point = _xz_at_frame(actor, start)
            actor["start"] = {
                "pos": [round(point[0], 3), round(point[1], 3)],
                "yaw_deg": round(_yaw_at_frame(actor, start), 2),
            }
        moves = []
        for move in actor.get("moves") or []:
            if not isinstance(move, dict):
                continue
            move_from = int(move.get("from", 0))
            move_to = int(move.get("to", 0))
            if move_to <= start or move_from >= end:
                continue
            local = copy.deepcopy(move)
            local["from"] = max(move_from, start) - start
            local["to"] = min(move_to, end) - start
            if int(local["to"]) > int(local["from"]):
                moves.append(local)
        actor["moves"] = moves
        facing = []
        for entry in actor.get("facing") or []:
            if not isinstance(entry, dict):
                continue
            face_from = int(entry.get("from", 0))
            if start < face_from < end:
                local_face = copy.deepcopy(entry)
                local_face["from"] = face_from - start
                facing.append(local_face)
        if "facing" in actor:
            actor["facing"] = facing
        plans = [plan for plan in actor.get("performance_plans") or [] if isinstance(plan, dict)]
        match = next((plan for plan in plans if plan.get("shot_id") == shot_id), None)
        if match is not None:
            actor["performance_plan"] = copy.deepcopy(match)
            actor["performance_plans"] = [actor["performance_plan"]]
        clips = []
        for clip in actor.get("clips") or []:
            if not isinstance(clip, dict):
                continue
            local_clip = copy.deepcopy(clip)
            local_clip["from"] = 0
            local_clip["to"] = frames
            clips.append(local_clip)
        if clips:
            actor["clips"] = clips


class EpisodeIR:
    """One compiled episode and the single-shot repair operations on it."""

    def __init__(self, work_dir: Path | str) -> None:
        self.work_dir = Path(work_dir)
        self.script: dict[str, Any] = {}
        self.story_beats: list[dict[str, Any]] = []
        self.scene_plans: list[dict[str, Any]] = []
        self.storyboard: dict[str, Any] = {}
        self.shot_plans: list[dict[str, Any]] = []
        self.performance_plans: list[dict[str, Any]] = []
        self.lighting_plans: list[dict[str, Any]] = []
        self.render_plan: dict[str, Any] = {}
        self.stage3d_by_scene: dict[str, dict[str, Any]] = {}

    @property
    def fps(self) -> int:
        return int(self.render_plan.get("fixed_fps") or 24)

    def clone(self) -> "EpisodeIR":
        other = EpisodeIR(self.work_dir)
        other.script = copy.deepcopy(self.script)
        other.story_beats = copy.deepcopy(self.story_beats)
        other.scene_plans = copy.deepcopy(self.scene_plans)
        other.storyboard = copy.deepcopy(self.storyboard)
        other.shot_plans = copy.deepcopy(self.shot_plans)
        other.performance_plans = copy.deepcopy(self.performance_plans)
        other.lighting_plans = copy.deepcopy(self.lighting_plans)
        other.render_plan = copy.deepcopy(self.render_plan)
        other.stage3d_by_scene = copy.deepcopy(self.stage3d_by_scene)
        return other

    def shot_ids(self) -> list[str]:
        return [str(shot["shot_id"]) for shot in self.render_plan.get("shots") or self.shot_plans]

    def shot_plan(self, shot_id: str) -> dict[str, Any]:
        return next(shot for shot in self.shot_plans if shot["shot_id"] == shot_id)

    def beat(self, beat_id: str) -> dict[str, Any]:
        return next(beat for beat in self.story_beats if beat["beat_id"] == beat_id)

    def panel(self, panel_id: str) -> dict[str, Any]:
        return next(panel for panel in self.storyboard["panels"] if panel["panel_id"] == panel_id)

    def primary_scene_id(self) -> str:
        if self.stage3d_by_scene:
            return next(iter(self.stage3d_by_scene))
        return str(self.scene_plans[0]["scene_id"])

    def primary_stage(self) -> dict[str, Any]:
        return self.stage3d_by_scene[self.primary_scene_id()]

    def ordered_stage_shots(self) -> list[dict[str, Any]]:
        return sorted(self.primary_stage().get("shots") or [], key=lambda shot: int(shot.get("from") or 0))

    def stage_shot(self, shot_id: str) -> dict[str, Any]:
        return next(shot for shot in self.primary_stage()["shots"] if shot.get("id") == shot_id)

    def lighting_rig(self, shot_id: str) -> dict[str, Any]:
        for plan in self.lighting_plans:
            for rig in plan.get("per_shot_rigs") or []:
                if rig.get("shot_id") == shot_id:
                    return rig
        raise KeyError(shot_id)

    def frame_range(self, shot_id: str) -> tuple[int, int]:
        shot = self.stage_shot(shot_id)
        start = int(shot["from"])
        return start, start + int(shot["frames"])

    def shot_at_frame(self, frame: int) -> str:
        for shot in self.ordered_stage_shots():
            start = int(shot["from"])
            if start <= int(frame) < start + int(shot["frames"]):
                return str(shot["id"])
        return str(self.ordered_stage_shots()[-1]["id"])

    def single_shot_stage(self, shot_id: str) -> dict[str, Any]:
        stage = copy.deepcopy(self.primary_stage())
        shot = next(item for item in stage["shots"] if item["id"] == shot_id)
        start = int(shot["from"])
        frames = int(shot["frames"])
        _isolate_shot_clock(stage, shot_id, start, start + frames)
        shot["from"] = 0
        stage["shots"] = [shot]
        stage["total_frames"] = frames
        stage["events"] = []
        return stage

    def validate(self) -> list[str]:
        errors: list[str] = []
        for stage, payload in (
            ("story_beats", self.story_beats),
            ("scene_plans", self.scene_plans),
            ("storyboard", self.storyboard),
            ("shot_plans", self.shot_plans),
            ("performance_plans", self.performance_plans),
            ("lighting_plans", self.lighting_plans),
            ("render_plan", self.render_plan),
        ):
            for error in validate_stage(stage, payload):
                errors.append(f"{stage}: {error}")
        return errors

    def raise_if_invalid(self) -> None:
        errors = self.validate()
        if errors:
            raise IRValidationError("\n".join(errors[:20]))

    def coordinate_problems(self) -> list[str]:
        problems: list[str] = []
        if not self.scene_plans or not self.stage3d_by_scene:
            return ["episode has no scene to audit"]
        allowed = _authorized_points(self.primary_stage().get("set") or {}, self.scene_plans[0])
        for shot in self.shot_plans:
            for mark in shot["blocking_plan"]["marks"]:
                if not _position_allowed(mark["position"], allowed):
                    problems.append(f"{shot['shot_id']} mark {mark['actor_id']} is not an anchor or walk-path point")
            for move in shot["blocking_plan"]["moves"]:
                known = {path["path_id"] for path in self.scene_plans[0]["walk_paths"]}
                if move["path_id"] not in known:
                    problems.append(f"{shot['shot_id']} move uses unknown path {move['path_id']}")
        for stage_shot in self.ordered_stage_shots():
            beat = stage_shot.get("director_beat") or {}
            for actor_id, position in (beat.get("actor_positions") or {}).items():
                if not _position_allowed(position, allowed):
                    problems.append(f"{stage_shot['id']} actor {actor_id} position is not authorized")
            for actor_id, position in (beat.get("actor_end_positions") or {}).items():
                if not _position_allowed(position, allowed):
                    problems.append(f"{stage_shot['id']} actor {actor_id} end position is not authorized")
            prop_event = beat.get("prop_event") or {}
            if isinstance(prop_event, dict) and prop_event.get("position") is not None:
                if not _position_allowed(prop_event["position"], allowed):
                    problems.append(f"{stage_shot['id']} prop focus is not on a set prop")
        return problems

    def replay_cameras(self) -> dict[str, dict[str, Any]]:
        """Re-run the cinematic solver from the stored beats, in shot order."""
        director = CinematicDirector(fps=self.fps)
        layout = self.primary_stage().get("set") or {}
        solved: dict[str, dict[str, Any]] = {}
        for stage_shot in self.ordered_stage_shots():
            result = director.plan_beat(
                copy.deepcopy(stage_shot["director_beat"]),
                start_frame=0,
                layout=layout,
            )
            solved[str(stage_shot["id"])] = result
        return solved

    def resolve_shot(self, shot_id: str) -> dict[str, Any]:
        director = CinematicDirector(fps=self.fps)
        layout = self.primary_stage().get("set") or {}
        result: dict[str, Any] | None = None
        for stage_shot in self.ordered_stage_shots():
            result = director.plan_beat(
                copy.deepcopy(stage_shot["director_beat"]),
                start_frame=0,
                layout=layout,
            )
            if stage_shot["id"] == shot_id:
                return result
        raise KeyError(shot_id)

    def apply_solved_camera(self, shot_id: str, solved: Mapping[str, Any]) -> None:
        camera = _camera_from_solved(solved)
        plan = self.shot_plan(shot_id)
        plan["camera_path"] = {
            "mode": camera["mode"],
            "start": camera["start"],
            "end": camera["end"],
            "look_at_start": camera["look_at_start"],
            "look_at_end": camera["look_at_end"],
            "easing": camera["easing"],
        }
        plan["camera_angle"] = camera["angle"]
        panel = self.panel(plan["panel_id"])
        panel["camera_angle"] = camera["angle"]
        stage_shot = self.stage_shot(shot_id)
        fresh = copy.deepcopy(dict(solved))
        fresh["id"] = shot_id
        fresh["from"] = stage_shot.get("from", 0)
        fresh["frames"] = stage_shot.get("frames")
        fresh["beat_id"] = stage_shot.get("beat_id")
        fresh["director_beat"] = stage_shot.get("director_beat")
        fresh["compile_meta"] = stage_shot.get("compile_meta")
        fresh["shot_lighting"] = stage_shot.get("shot_lighting")
        fresh["interaction"] = stage_shot.get("interaction")
        fresh["set_dressing"] = stage_shot.get("set_dressing")
        fresh["material_overrides"] = stage_shot.get("material_overrides")
        fresh["character_recipe"] = stage_shot.get("character_recipe")
        _stamp_physical_lens(
            fresh,
            int(plan["focal_length_mm"]),
            (self.primary_stage().get("set") or {}).get("camera_bounds"),
        )
        index = self.primary_stage()["shots"].index(stage_shot)
        self.primary_stage()["shots"][index] = fresh
        _fit_playback_cameras(
            [self.primary_stage()["shots"][index]],
            self.primary_stage().get("actors") or {},
            self.primary_stage().get("set") or {},
            self.primary_stage().get("props") or {},
        )

    def _replace_performance(self, shot_id: str, actor_id: str, plan: dict[str, Any]) -> None:
        replaced = False
        for index, existing in enumerate(self.performance_plans):
            if existing.get("shot_id") == shot_id and existing.get("actor_id") == actor_id:
                stored = copy.deepcopy(plan)
                stored["version"] = 1
                self.performance_plans[index] = stored
                replaced = True
                break
        if not replaced:
            stored = copy.deepcopy(plan)
            stored["version"] = 1
            self.performance_plans.append(stored)
        shot = self.shot_plan(shot_id)
        embedded = [_embed_performance(plan) if item.get("actor_id") == actor_id else item for item in shot["performance_plan"]]
        if not any(item.get("actor_id") == actor_id for item in shot["performance_plan"]):
            embedded.append(_embed_performance(plan))
        shot["performance_plan"] = embedded

    def replan_performance(
        self,
        shot_id: str,
        *,
        attempt: int = 1,
        shift_timing: bool = False,
        cycle_gait: bool = False,
    ) -> None:
        shot = self.shot_plan(shot_id)
        stage_shot = self.stage_shot(shot_id)
        specs = list((stage_shot.get("compile_meta") or {}).get("performance_specs") or [])
        if not specs:
            specs = []
            for plan in shot["performance_plan"]:
                primary = next((item for item in plan["intent_sequence"] if item.get("intent_id") == "primary_action"), plan["intent_sequence"][0])
                partner = next((item.get("partner_id") for item in plan["interaction_phases"] if item.get("partner_id")), None)
                prop = next((item.get("prop_id") for item in plan["interaction_phases"] if item.get("prop_id")), None)
                specs.append({
                    "actor_id": plan["actor_id"],
                    "intent": primary.get("verb"),
                    "partner_id": partner,
                    "prop_id": prop,
                    "target_id": primary.get("target_id"),
                    "intensity": primary.get("intensity", 0.7),
                    "gait": "director",
                })
        director = PerformanceDirector(fps=self.fps)
        duration = float(shot["duration"])
        shift = min(0.05 * attempt, duration * 0.2) if shift_timing else 0.0
        for spec in specs:
            intensity = _clamp(float(spec.get("intensity", 0.7)) + (0.05 * attempt if shift_timing else 0.0), 0.2, 1.0)
            updated = dict(spec)
            updated["intensity"] = intensity
            plan = _performance(
                director,
                shot_id=shot_id,
                scene_id=shot["scene_id"],
                spec=updated,
                duration=duration,
                start_s=shift,
            )
            if cycle_gait:
                current = str(plan["locomotion_mode"])
                options = [gait for gait in GAIT_CYCLE if gait != current]
                plan["locomotion_mode"] = options[(attempt - 1) % len(options)]
            validate_instance("performance_plan", {**plan, "version": 1})
            self._replace_performance(shot_id, str(spec["actor_id"]), plan)

    def _touch_notes(self, shot_id: str, text: str) -> None:
        shot = self.shot_plan(shot_id)
        notes = str(shot["quality_requirements"]["notes"])
        merged = f"{notes} {text}".strip()
        shot["quality_requirements"]["notes"] = merged[:2000]

    def repair_character_asset(self, shot_id: str, attempt: int = 1) -> str:
        from tools.m7.golden_frames import select_character_asset

        shot = self.shot_plan(shot_id)
        assets = {
            actor_id: select_character_asset(actor_id, emit_warning=False)
            for actor_id in shot.get("subject_ids") or []
        }
        style = load_style_template(self.storyboard["style_id"])
        self.stage_shot(shot_id)["character_recipe"] = {
            "attempt": int(attempt),
            "assets": assets,
            "skin": style["material_rules"]["skin"],
            "fabric": style["material_rules"]["fabric"],
            "adjusted": True,
        }
        self._touch_notes(shot_id, f"Character asset recipe reselected on attempt {attempt}.")
        return "repair_character_asset"

    def repair_set_density(self, shot_id: str, attempt: int = 1) -> str:
        set_doc = self.primary_stage().get("set") or {}
        module_ids = [
            str(item.get("id"))
            for item in set_doc.get("modules") or []
            if re.fullmatch(r"[a-z][a-z0-9_]*", str(item.get("id") or ""))
        ]
        density = round(min(1.0, 0.4 + 0.15 * attempt), 2)
        count = min(len(module_ids), 3 + int(attempt))
        self.stage_shot(shot_id)["set_dressing"] = {
            "density": density,
            "module_ids": module_ids[:count],
            "resolved_by": "set_designer",
        }
        self.shot_plan(shot_id)["blocking_plan"]["notes"] = (
            f"Set dressing density {density} re-solved from existing modules on attempt {attempt}."
        )
        return "repair_set_density"

    def repair_materials(self, shot_id: str, attempt: int = 1) -> str:
        style = load_style_template(self.storyboard["style_id"])
        normalized = {}
        for name, spec in style["material_rules"].items():
            normalized[name] = {
                "color": spec["color"],
                "roughness": round(_clamp(float(spec["roughness"]), 0.0, 1.0), 4),
                "metallic": round(_clamp(float(spec.get("metallic", 0.0)), 0.0, 1.0), 4),
            }
        self.stage_shot(shot_id)["material_overrides"] = normalized
        self._touch_notes(shot_id, f"Materials normalized from the style bible on attempt {attempt}.")
        return "repair_materials"

    def repair_lighting(self, shot_id: str, attempt: int = 1) -> str:
        rig = self.lighting_rig(shot_id)
        rig["use_locked_key"] = True
        rig.pop("key_dir_override", None)
        rig["key_energy_scale"] = round(_clamp(float(rig["key_energy_scale"]) + 0.1 * attempt, 0.0, 4.0), 4)
        rig["fill_energy_scale"] = round(_clamp(float(rig["fill_energy_scale"]) * 0.85, 0.0, 4.0), 4)
        rig["rim_energy_scale"] = round(_clamp(float(rig["rim_energy_scale"]) + 0.25 * attempt, 0.0, 4.0), 4)
        rig["notes"] = f"Contrast and rim raised on attempt {attempt} while the locked scene key stays."
        self.shot_plan(shot_id)["lighting_profile"]["energy_scale"] = rig["key_energy_scale"]
        runtime = self.stage_shot(shot_id).get("shot_lighting")
        if isinstance(runtime, dict) and isinstance(runtime.get("rim"), dict):
            runtime["rim"]["energy"] = round(float(runtime["rim"].get("energy", 0.4)) * (1.0 + 0.15 * attempt), 4)
        validate_instance("lighting_plan", self.lighting_plans[0])
        return "repair_lighting"

    def repair_framing(self, shot_id: str, attempt: int = 1) -> str:
        beat = self.stage_shot(shot_id)["director_beat"]
        current = str(beat.get("preferred_shot") or "medium")
        index = SOLVER_SHOT_CYCLE.index(current) if current in SOLVER_SHOT_CYCLE else 0
        new_shot = SOLVER_SHOT_CYCLE[(index + max(int(attempt), 1)) % len(SOLVER_SHOT_CYCLE)]
        if new_shot == current:
            new_shot = SOLVER_SHOT_CYCLE[(index + 1) % len(SOLVER_SHOT_CYCLE)]
        beat["preferred_shot"] = new_shot
        solved = self.resolve_shot(shot_id)
        self.apply_solved_camera(shot_id, solved)
        focal = snap_focal_length(focal_length_for_shot(new_shot))
        plan = self.shot_plan(shot_id)
        plan["focal_length_mm"] = focal
        plan["shot_size"] = SOLVER_TO_SCHEMA_SIZE.get(new_shot, plan["shot_size"])
        plan["quality_requirements"]["notes"] = f"Framing replanned as {new_shot} at {focal}mm on attempt {attempt}."
        panel = self.panel(plan["panel_id"])
        panel["focal_length_mm"] = focal
        panel["shot_size"] = plan["shot_size"]
        panel["camera_angle"] = plan["camera_angle"]
        validate_instance("shot_plan", plan)
        validate_instance("storyboard", self.storyboard)
        return "repair_framing"

    def repair_motion(self, shot_id: str, attempt: int = 1) -> str:
        self.replan_performance(shot_id, attempt=attempt, shift_timing=True, cycle_gait=True)
        self._touch_notes(shot_id, f"Performance timing and gait replanned on attempt {attempt}.")
        validate_instance("shot_plan", self.shot_plan(shot_id))
        return "repair_motion"

    def repair_interaction(self, shot_id: str, attempt: int = 1) -> str:
        self.replan_performance(shot_id, attempt=attempt, shift_timing=False, cycle_gait=False)
        shot = self.shot_plan(shot_id)
        duration = float(shot["duration"])
        for plan in self.performance_plans:
            if plan.get("shot_id") != shot_id:
                continue
            for phase in plan["interaction_phases"]:
                if phase.get("phase_id") in {"mutual_contact", "lock_contact", "insert_socket", "ownership_transfer"}:
                    room = max(duration - float(phase["start_s"]), 1.0 / self.fps)
                    phase["duration_s"] = round(min(float(phase["duration_s"]) + 0.05 * attempt, room), 4)
            self._replace_performance(shot_id, plan["actor_id"], plan)
        stage_shot = self.stage_shot(shot_id)
        specs = (stage_shot.get("compile_meta") or {}).get("performance_specs") or []
        director = PerformanceDirector(fps=self.fps)
        start, end = self.frame_range(shot_id)
        frames = max(1, end - start)
        handoff = next((item for item in specs if item.get("intent") == "handoff_module" and item.get("partner_id")), None)
        insert = next((item for item in specs if item.get("intent") == "insert_module"), None)
        if handoff is not None:
            timeline = director.build_handoff_timeline(
                giver_id=str(handoff["actor_id"]),
                receiver_id=str(handoff["partner_id"]),
                prop_id=str(handoff.get("prop_id") or "key_module"),
                start_frame=start,
                duration_frames=frames,
            )
            window = timeline["mutual_contact_window"]
            window[1] = min(int(window[1]) + int(attempt), end - 1)
            timeline["prop_timeline"]["release_frame"] = window[1]
            stage_shot["interaction"] = timeline
            self.primary_stage().setdefault("interactions", {})[shot_id] = timeline
        elif insert is not None:
            timeline = director.build_install_timeline(
                actor_id=str(insert["actor_id"]),
                prop_id=str(insert.get("prop_id") or "key_module"),
                start_frame=start,
                duration_frames=frames,
            )
            timeline["lock_frame"] = min(int(timeline["lock_frame"]) + int(attempt), end - 1)
            stage_shot["interaction"] = timeline
            self.primary_stage().setdefault("interactions", {})[shot_id] = timeline
        self._touch_notes(shot_id, f"Contact window re-solved on attempt {attempt}.")
        validate_instance("shot_plan", shot)
        return "repair_interaction"

    def repair_narrative(self, shot_id: str, attempt: int = 1) -> str:
        plan = self.shot_plan(shot_id)
        beat = self.beat(plan["beat_id"])
        sentence = f"Attempt {attempt} shows the change in a clearer picture."
        visuals = list(beat["visual_must_show"])
        visuals.append(sentence)
        beat["visual_must_show"] = visuals
        panel = self.panel(plan["panel_id"])
        panel["description"] = f"{panel['description']} {sentence}".strip()[:2000]
        plan["narrative_purpose"] = f"{plan['narrative_purpose']} {sentence}".strip()[:2000]
        for card in self.storyboard["beats_summary"]:
            if card["beat_id"] == beat["beat_id"]:
                card["summary"] = beat["event_change"]["summary"]
        validate_instance("story_beat", beat)
        validate_instance("storyboard", self.storyboard)
        return "repair_narrative"

    def repair(self, tag: str, shot_id: str, attempt: int = 1) -> str:
        method = REPAIR_HANDLERS[tag]
        return str(getattr(self, method)(shot_id, attempt))

    def retry_stage(self, stage: str, shot_id: str | None = None) -> None:
        """Rebuild one stage, or one shot inside it, and leave every other stage alone."""
        if stage not in STAGE_SCHEMA:
            raise KeyError(stage)
        if stage == "shot_plans" and shot_id:
            solved = self.resolve_shot(shot_id)
            self.apply_solved_camera(shot_id, solved)
        elif stage == "performance_plans" and shot_id:
            self.replan_performance(shot_id)
        elif stage == "lighting_plans" and shot_id:
            rig = self.lighting_rig(shot_id)
            rig["notes"] = "Lighting rig refreshed for this shot only."
        elif stage == "story_beats" and shot_id:
            plan = self.shot_plan(shot_id)
            beat = self.beat(plan["beat_id"])
            beat["event_change"] = dict(beat["event_change"])
        elif stage == "storyboard" and shot_id:
            plan = self.shot_plan(shot_id)
            panel = self.panel(plan["panel_id"])
            panel["camera_angle"] = plan["camera_angle"]
            panel["focal_length_mm"] = plan["focal_length_mm"]
        elif stage == "scene_plans":
            return
        elif stage == "render_plan" and shot_id:
            plan = self.shot_plan(shot_id)
            for shot in self.render_plan["shots"]:
                if shot["shot_id"] == shot_id:
                    shot["duration"] = plan["duration"]
        self.raise_if_invalid()

    def save(self) -> None:
        ir_dir = self.work_dir / "ir"
        ir_dir.mkdir(parents=True, exist_ok=True)
        for stage, filename in STAGE_FILES.items():
            payload = getattr(self, stage)
            _write_json(ir_dir / filename, payload)
        for scene_id, stage in self.stage3d_by_scene.items():
            _write_json(ir_dir / "scenes" / scene_id / "stage3d.json", stage)
        if len(self.stage3d_by_scene) == 1:
            _write_json(self.work_dir / "stage3d.json", next(iter(self.stage3d_by_scene.values())))


def load_episode(work_dir: Path | str) -> EpisodeIR:
    root = Path(work_dir)
    ir_dir = root / "ir"
    episode = EpisodeIR(root)
    episode.story_beats = _read_json(ir_dir / STAGE_FILES["story_beats"])
    episode.scene_plans = _read_json(ir_dir / STAGE_FILES["scene_plans"])
    episode.storyboard = _read_json(ir_dir / STAGE_FILES["storyboard"])
    episode.shot_plans = _read_json(ir_dir / STAGE_FILES["shot_plans"])
    episode.performance_plans = _read_json(ir_dir / STAGE_FILES["performance_plans"])
    episode.lighting_plans = _read_json(ir_dir / STAGE_FILES["lighting_plans"])
    episode.render_plan = _read_json(ir_dir / STAGE_FILES["render_plan"])
    scenes = ir_dir / "scenes"
    if scenes.is_dir():
        for child in sorted(scenes.iterdir()):
            path = child / "stage3d.json"
            if path.is_file():
                episode.stage3d_by_scene[child.name] = _read_json(path)
    episode.raise_if_invalid()
    return episode


def compile_script(script: Mapping[str, Any], work_dir: Path | str) -> EpisodeIR:
    """Compile a shot script into validated IR documents and per-scene stage3d."""
    width, height, fps = _profile(script)
    designer = CinematicSetDesigner()
    set_spec = designer.design(str(script.get("scene_type") or script["scene_id"]), state="normal")
    set_doc = set_spec.to_stage3d_set(resolve_asset_paths=False)
    set_resolved = set_spec.to_stage3d_set(resolve_asset_paths=True)
    _merge_script_anchors(set_doc, script)
    _merge_script_anchors(set_resolved, script)
    paths = _collect_paths(set_doc, script.get("paths") or [])
    scene_plan = _scene_plan(script, set_doc, paths)
    validate_instance("scene_plan", scene_plan)
    prepared = _prepare_shots(script, set_doc, paths, fps)
    performances: list[dict[str, Any]] = []
    director = PerformanceDirector(fps=fps)
    for shot in prepared:
        shot["performances"] = []
        for spec in shot["spec"].get("performances") or []:
            plan = _performance(
                director,
                shot_id=shot["spec"]["shot_id"],
                scene_id=str(script["scene_id"]),
                spec=spec,
                duration=float(shot["spec"]["duration"]),
            )
            stored = copy.deepcopy(plan)
            stored["version"] = 1
            validate_instance("performance_plan", stored)
            performances.append(stored)
            shot["performances"].append(plan)
    style = load_style_template(str(script["style_id"]))
    lighting_plan, lighting_runtime = _lighting_plan(str(script["scene_id"]), set_doc, prepared, style)
    beats = [_beat_document(shot) for shot in prepared]
    for shot in prepared:
        shot["spec"]["last"] = shot["last"]
    shot_plans = [_shot_plan_document(shot, shot["performances"]) for shot in prepared]
    storyboard = _storyboard(script, beats, prepared)
    render_plan = _render_plan(script, prepared, fps)
    for document, schema_name in (
        *[(beat, "story_beat") for beat in beats],
        (storyboard, "storyboard"),
        *[(plan, "shot_plan") for plan in shot_plans],
        (lighting_plan, "lighting_plan"),
        (render_plan, "render_plan"),
    ):
        validate_instance(schema_name, document)
    stage = _stage3d(script, set_resolved, prepared, performances, lighting_runtime, style, fps, width, height, paths)
    episode = EpisodeIR(work_dir)
    episode.script = copy.deepcopy(dict(script))
    episode.story_beats = beats
    episode.scene_plans = [scene_plan]
    episode.storyboard = storyboard
    episode.shot_plans = shot_plans
    episode.performance_plans = performances
    episode.lighting_plans = [lighting_plan]
    episode.render_plan = render_plan
    episode.stage3d_by_scene = {str(script["scene_id"]): stage}
    episode.raise_if_invalid()
    problems = episode.coordinate_problems()
    if problems:
        raise CoordinateProvenanceError("\n".join(problems))
    episode.save()
    return episode


__all__ = [
    "REPAIR_HANDLERS",
    "STAGE_FILES",
    "CoordinateProvenanceError",
    "EpisodeIR",
    "IRValidationError",
    "compile_script",
    "load_episode",
    "schema_errors",
    "snap_focal_length",
    "validate_stage",
]
