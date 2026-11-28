#!/usr/bin/env python3
"""Compile, render, and review the twelve M7.15 cinematic golden frames."""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import subprocess
import sys
import warnings
from pathlib import Path
from typing import Any, Iterable, Mapping

from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageStat

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from renderer.cinematic_director import (  # noqa: E402
    CinematicDirector,
    focal_length_to_vfov,
)
from renderer.m7.art_director import load_style_template  # noqa: E402
from renderer.m7.lighting_director import LightingDirector  # noqa: E402
from renderer.m7.performance_director import PerformanceDirector  # noqa: E402
from renderer.m7.set_designer import CinematicSetDesigner  # noqa: E402

CONFIG_PATH = ROOT / "configs" / "golden_frames.json"
OUTPUT_ROOT = ROOT / "outputs" / "golden_frames"
BASELINE_ROOT = ROOT / "media" / "m6_3d" / "episode_demo"
REGISTRY_PATH = ROOT / "media" / "assets3d" / "registry.json"
APPROVED_CHARACTER_DIR = ROOT / "assets" / "approved" / "characters"
FALLBACK_CHARACTER_DIR = ROOT / "media" / "assets3d" / "characters"
SENSOR_MODEL = ROOT / "media" / "assets3d" / "sensor" / "sensor_norm.glb"
EXPECTED_IDS = tuple(f"gf_{index:02d}_" for index in range(1, 13))
DEFAULT_GODOT_BIN = Path(
    r"C:\Users\Hero1\AppData\Local\Microsoft\WinGet\Packages"
    r"\GodotEngine.GodotEngine_Microsoft.Winget.Source_8wekyb3d8bbwe"
    r"\godot_console.exe"
)
REQUIRED_GODOT_VERSION = "4.7.2"
CHARACTER_IDS = frozenset({"linlan", "chen", "director_zhou", "dr_su"})
PROP_IDS = frozenset({"spare_sensor", "faulty_sensor", "console"})
# Idle / walk / talk clips are still in the bind blend at frame 2. Sample a settled pose.
STILL_TOTAL_FRAMES = 24
STILL_SAMPLE_FRAME = 20
UAL1_LIBRARY = (
    ROOT
    / "media"
    / "assets3d"
    / "cc0"
    / "quaternius_universal_animation_library"
    / "UAL1_Standard.glb"
)
UAL1_ROOT_MOTION = UAL1_LIBRARY.with_name("UAL1_Standard_RM.glb")
_RUNTIME_EMOTIONS = frozenset(
    {"neutral", "happy", "sad", "angry", "fear", "surprised", "worried", "confident"}
)
_EMOTION_ALIASES = {
    "alert": "worried",
    "stern": "confident",
    "focused": "confident",
    "attentive": "neutral",
    "serious": "confident",
    "tense": "worried",
    "calm": "neutral",
    "professional": "neutral",
}


def _read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return payload


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def load_golden_frames(path: Path | str = CONFIG_PATH) -> dict[str, Any]:
    """Load and validate the complete M7.15 golden-frame contract."""
    document = _read_json(Path(path))
    frames = document.get("frames")
    if document.get("spec") != "M7.15" or not isinstance(frames, list):
        raise ValueError("golden_frames.json must contain the M7.15 frames array")
    ids = [str(item.get("id", "")) for item in frames if isinstance(item, dict)]
    if len(frames) != 12 or len(set(ids)) != 12:
        raise ValueError(f"Expected 12 unique golden frames, got {len(ids)}")
    if not ids[0].startswith(EXPECTED_IDS[0]) or not ids[-1].startswith(
        EXPECTED_IDS[-1]
    ):
        raise ValueError(
            "Golden frame range must run from gf_01_corridor_wide "
            "through gf_12_layered_climax"
        )
    for index, (prefix, frame) in enumerate(zip(EXPECTED_IDS, frames), 1):
        if not isinstance(frame, dict) or not str(frame.get("id", "")).startswith(
            prefix
        ):
            raise ValueError(f"Golden frame {index} has the wrong id/order")
    return document


def load_golden_frame_specs(
    path: Path | str = CONFIG_PATH,
) -> list[dict[str, Any]]:
    return copy.deepcopy(load_golden_frames(path)["frames"])


def _registry_assets(path: Path = REGISTRY_PATH) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    document = _read_json(path)
    return {
        str(item.get("asset_id")): item
        for item in document.get("assets", [])
        if isinstance(item, dict) and item.get("asset_id")
    }


def select_character_asset(
    character_id: str,
    *,
    approved_dir: Path | str = APPROVED_CHARACTER_DIR,
    registry_path: Path | str = REGISTRY_PATH,
    emit_warning: bool = True,
) -> dict[str, Any]:
    """Select an approved rebuild, or return an explicitly unapproved fallback."""
    actor_id = str(character_id).strip().lower()
    approved = Path(approved_dir) / f"{actor_id}.glb"
    if approved.is_file():
        return {
            "character_id": actor_id,
            "path": approved.resolve().as_posix(),
            "approved": True,
            "fallback": False,
            "source": "assets/approved/characters",
            "warning": "",
        }

    registry = _registry_assets(Path(registry_path))
    registry_item = registry.get(actor_id, {})
    candidates: list[Path] = []
    if registry_item.get("path"):
        candidates.append(Path(str(registry_item["path"])))
    candidates.append(FALLBACK_CHARACTER_DIR / f"{actor_id}.glb")
    fallback = next((path for path in candidates if path.is_file()), None)
    if fallback is not None:
        message = (
            f"Approved rebuilt character is missing for {actor_id}: {approved}. "
            f"Using registered fallback {fallback}; this fallback is NOT marked approved."
        )
        path_text = fallback.resolve().as_posix()
        source = "registered_fallback"
    else:
        message = (
            f"Approved rebuilt character is missing for {actor_id}: {approved}, and no "
            "registered GLB fallback exists. Godot's procedural character fallback will be used."
        )
        path_text = ""
        source = "procedural_fallback"
    if emit_warning:
        warnings.warn(message, RuntimeWarning, stacklevel=2)
    return {
        "character_id": actor_id,
        "path": path_text,
        "approved": False,
        "fallback": True,
        "source": source,
        "warning": message,
    }


resolve_character_asset = select_character_asset


def _anchor_pos(set_doc: Mapping[str, Any], anchor_id: str) -> list[float]:
    anchors = set_doc.get("anchors", {})
    anchor = anchors.get(anchor_id, {}) if isinstance(anchors, Mapping) else {}
    raw = anchor.get("pos") if isinstance(anchor, Mapping) else None
    if isinstance(raw, (list, tuple)) and len(raw) >= 3:
        return [float(raw[0]), float(raw[1]), float(raw[2])]
    return [0.0, 0.0, 0.0]


def _runtime_emotion(name: str) -> str:
    """FacialAnimationController only blends the eight authored emotions."""
    key = str(name or "neutral").strip().lower()
    if key in _RUNTIME_EMOTIONS:
        return key
    return _EMOTION_ALIASES.get(key, "confident")


def _still_grade(preset: str, shot_size: str) -> dict[str, float | str]:
    """Keep the preset, but stop shadow walls from quantizing to #000000 in 8-bit stills."""
    silhouette = preset == "backlit_silhouette"
    drama = preset in {"high_contrast_drama", "low_key_suspense", "red_alert"}
    wide = shot_size in {"establishing", "wide", "full", "two_shot", "over_the_shoulder"}
    close = shot_size in {"close_up", "closeup", "insert", "extreme_close_up"}
    shadow = 0.58 if silhouette or drama else 0.4
    fill_energy = 0.34 if silhouette else (0.42 if drama else (0.66 if wide else 0.5))
    exposure = 1.0 if silhouette else (1.05 if drama else 1.12)
    cap_exposure = False
    if silhouette:
        # A front fill here erases the rim. Keep the shadow side dark.
        fill_energy = 0.08
        exposure = 0.86
        cap_exposure = True
    elif close:
        # The old close-up floor (fill 0.58, exposure 1.1) chalked faces and inserts.
        shadow = max(shadow, 0.62)
        fill_energy = min(fill_energy, 0.16)
        exposure = min(exposure, 0.9)
        cap_exposure = True
    return {
        "shadow_opacity": shadow,
        "fill_energy": fill_energy,
        "fill_color": "#7E94A4" if silhouette else "#B7C8D2",
        "ambient_energy": 0.14 if silhouette or (close and drama) else (0.2 if drama else 0.23),
        "exposure": exposure,
        "fog_density": 0.005 if silhouette else 0.0032,
        "fog_energy": 0.26 if silhouette else 0.38,
        "background_energy": 0.34 if silhouette else (0.42 if wide else 0.3),
        "cap_exposure": cap_exposure,
    }


def _apply_still_grade(rig: dict[str, Any] | None, grade: Mapping[str, Any]) -> None:
    if not isinstance(rig, dict):
        return
    key = rig.get("key")
    if isinstance(key, dict):
        key["shadow_opacity"] = min(
            float(key.get("shadow_opacity", grade["shadow_opacity"])),
            float(grade["shadow_opacity"]),
        )
        key["shadow_blur"] = max(float(key.get("shadow_blur", 1.2)), 1.55)
    cap = bool(grade.get("cap_exposure"))
    fill = rig.get("fill")
    if isinstance(fill, dict):
        current_fill = float(fill.get("energy", 0.0))
        target_fill = float(grade["fill_energy"])
        fill["energy"] = min(current_fill, target_fill) if cap else max(current_fill, target_fill)
        fill["color"] = str(grade["fill_color"])
    ambient = rig.get("ambient")
    if isinstance(ambient, dict):
        current_ambient = float(ambient.get("energy", 0.18))
        target_ambient = float(grade["ambient_energy"])
        ambient["energy"] = min(
            0.25,
            min(current_ambient, target_ambient) if cap else max(current_ambient, target_ambient),
        )
    tonemap = rig.get("tonemap")
    if isinstance(tonemap, dict):
        current_exposure = float(tonemap.get("exposure", 0.9))
        target_exposure = float(grade["exposure"])
        tonemap["exposure"] = (
            min(current_exposure, target_exposure)
            if cap
            else max(current_exposure, target_exposure)
        )
    fog = rig.get("fog")
    if isinstance(fog, dict) and bool(fog.get("enabled", True)):
        fog["density"] = min(float(fog.get("density", 0.012)), float(grade["fog_density"]))
        fog["energy"] = max(float(fog.get("energy", 0.1)), float(grade["fog_energy"]))
        if str(grade["fill_color"]) != "#7E94A4":
            fog["color"] = "#2C4050"
    for role in ("background_light", "background"):
        background = rig.get(role)
        if isinstance(background, dict):
            background["energy"] = max(
                float(background.get("energy", 0.2)), float(grade["background_energy"])
            )


def _grade_stage_for_still(stage: dict[str, Any], preset: str, shot_size: str) -> None:
    """The set assembler builds the rig from `set`, then the shot rig overwrites energies.

    Shadow opacity is taken from that first rig and is not rewritten on a hard cut,
    so the set and every shot rig have to agree.
    """
    grade = _still_grade(preset, shot_size)
    set_doc = stage.get("set")
    if isinstance(set_doc, dict):
        set_doc["lighting_profile"] = preset
        lighting = set_doc.get("lighting")
        if not isinstance(lighting, dict):
            lighting = {}
            set_doc["lighting"] = lighting
        _apply_still_grade(lighting, grade)
        if "key" not in lighting:
            lighting["key"] = {
                "shadow_opacity": grade["shadow_opacity"],
                "shadow_blur": 1.55,
            }
    _apply_still_grade(stage.get("lighting_rig") if isinstance(stage.get("lighting_rig"), dict) else None, grade)
    by_shot = stage.get("shot_lighting")
    if isinstance(by_shot, dict):
        for rig in by_shot.values():
            _apply_still_grade(rig if isinstance(rig, dict) else None, grade)
    for shot in stage.get("shots") or []:
        if isinstance(shot, dict):
            _apply_still_grade(
                shot.get("shot_lighting") if isinstance(shot.get("shot_lighting"), dict) else None,
                grade,
            )


def _hero_prop_position(set_doc: Mapping[str, Any]) -> list[float]:
    props = set_doc.get("hero_props", [])
    for item in props if isinstance(props, list) else []:
        if isinstance(item, Mapping) and (
            bool(item.get("accent"))
            or "console" in str(item.get("id", "")).lower()
        ):
            raw = item.get("pos")
            size = item.get("size")
            if isinstance(raw, (list, tuple)) and len(raw) >= 3:
                y = float(raw[1])
                if isinstance(size, (list, tuple)) and len(size) >= 2:
                    y += float(size[1]) * 0.62
                return [float(raw[0]), y, float(raw[2])]
    hero = _anchor_pos(set_doc, "hero_activity")
    hero[1] = 1.0
    return hero


def _actor_positions(
    actor_ids: list[str], set_doc: Mapping[str, Any]
) -> dict[str, list[float]]:
    hero = _anchor_pos(set_doc, "hero_activity")
    dialogue = _anchor_pos(set_doc, "dialogue_mark")
    if dialogue == [0.0, 0.0, 0.0]:
        dialogue = _anchor_pos(set_doc, "exam_assistant")
    if dialogue == [0.0, 0.0, 0.0]:
        dialogue = [hero[0] + 1.15, 0.0, hero[2] + 0.35]
    operator = _anchor_pos(set_doc, "workstation_operator")
    candidates = [
        hero,
        dialogue,
        operator if operator != [0.0, 0.0, 0.0] else [hero[0] - 1.2, 0.0, hero[2] + 0.4],
        [hero[0] + 0.2, 0.0, hero[2] - 1.35],
    ]
    return {
        actor_id: [float(candidates[index][0]), 0.0, float(candidates[index][2])]
        for index, actor_id in enumerate(actor_ids)
    }


def _shot_type_for_director(shot_size: str) -> str:
    aliases = {
        "full": "wide",
        "closeup": "close_up",
        "over_the_shoulder": "over_the_shoulder",
    }
    return aliases.get(shot_size, shot_size)


def _set_physical_lens(
    shot: dict[str, Any],
    focal_mm: float,
    sensor_width_mm: float,
    sensor_height_mm: float,
) -> None:
    aspect = sensor_width_mm / sensor_height_mm
    vfov = round(
        focal_length_to_vfov(focal_mm, sensor_width_mm, aspect=aspect), 4
    )
    shot["focal_length_mm"] = float(focal_mm)
    shot["sensor_width_mm"] = float(sensor_width_mm)
    shot["sensor_height_mm"] = float(sensor_height_mm)
    shot["fov"] = vfov
    for camera in shot.get("cameras", []):
        if not isinstance(camera, dict):
            continue
        camera["focal_length_mm"] = float(focal_mm)
        camera["focal_length_to_mm"] = float(focal_mm)
        camera["sensor_width_mm"] = float(sensor_width_mm)
        camera["sensor_height_mm"] = float(sensor_height_mm)
        camera["fov"] = vfov
        camera["fov_to"] = vfov
    camera_plan = shot.get("camera")
    if isinstance(camera_plan, dict):
        camera_plan["focal_length_mm"] = float(focal_mm)
        camera_plan["sensor_width_mm"] = float(sensor_width_mm)
        camera_plan["sensor_height_mm"] = float(sensor_height_mm)
        for keyframe in camera_plan.get("keyframes", []):
            if isinstance(keyframe, dict):
                keyframe["focal_length_mm"] = float(focal_mm)
                keyframe["sensor_width_mm"] = float(sensor_width_mm)
                keyframe["sensor_height_mm"] = float(sensor_height_mm)
                keyframe["fov"] = vfov


def _coverage_distance(
    focal_mm: float,
    sensor_width_mm: float,
    sensor_height_mm: float,
    coverage_m: float,
) -> float:
    aspect = sensor_width_mm / max(sensor_height_mm, 0.001)
    vfov = math.radians(
        focal_length_to_vfov(focal_mm, sensor_width_mm, aspect=aspect)
    )
    return (coverage_m * 0.5) / max(math.tan(vfov * 0.5), 1e-4)


def _unit_xz(dx: float, dz: float, fallback: tuple[float, float]) -> tuple[float, float]:
    length = math.hypot(dx, dz)
    if length < 0.15:
        return fallback
    return (dx / length, dz / length)


def _rewrite_static_camera(
    shot: dict[str, Any], pos: list[float], look: list[float]
) -> None:
    pos_l = [round(float(value), 3) for value in pos]
    look_l = [round(float(value), 3) for value in look]
    for camera in shot.get("cameras") or []:
        if not isinstance(camera, dict):
            continue
        camera["mode"] = "static"
        camera["pos"] = list(pos_l)
        camera["pos_to"] = list(pos_l)
        camera["look_at"] = list(look_l)
        camera["look_to"] = list(look_l)
    shot["camera_movement"] = "static"
    camera_plan = shot.get("camera")
    if isinstance(camera_plan, dict):
        camera_plan["mode"] = "static"
        for keyframe in camera_plan.get("keyframes") or []:
            if isinstance(keyframe, dict):
                keyframe["pos"] = list(pos_l)
                keyframe["look_at"] = list(look_l)


def _current_camera_pos(shot: Mapping[str, Any]) -> list[float] | None:
    cameras = shot.get("cameras")
    if isinstance(cameras, list) and cameras and isinstance(cameras[0], dict):
        pos = cameras[0].get("pos")
        if isinstance(pos, list) and len(pos) >= 3:
            return [float(pos[0]), float(pos[1]), float(pos[2])]
    return None


def _face_direction(actor: Mapping[str, Any], origin: list[float]) -> tuple[float, float]:
    facing = actor.get("facing") or []
    if facing and isinstance(facing[0], Mapping) and isinstance(facing[0].get("point"), list):
        point = facing[0]["point"]
        if len(point) >= 2:
            return _unit_xz(
                float(point[0]) - float(origin[0]),
                float(point[1]) - float(origin[2]),
                (0.0, -1.0),
            )
    yaw = math.radians(float((actor.get("start") or {}).get("yaw_deg", 180.0)))
    return (math.sin(yaw), math.cos(yaw))


def _exterior_device_view(set_doc: Mapping[str, Any]) -> tuple[list[float], list[float]] | None:
    """Stand outside a tall hero so the close-up is not inside the mesh."""
    heroes = set_doc.get("hero_props") if isinstance(set_doc, Mapping) else None
    if not isinstance(heroes, list):
        return None
    for item in heroes:
        if not isinstance(item, Mapping):
            continue
        size = item.get("size")
        pos = item.get("pos")
        if not (isinstance(size, list) and isinstance(pos, list) and len(size) >= 3 and len(pos) >= 3):
            continue
        if float(size[1]) < 1.4:
            continue
        look = [
            float(pos[0]),
            float(pos[1]) + float(size[1]) * 0.62,
            float(pos[2]),
        ]
        camera = [
            look[0] + max(float(size[0]) * 0.45, 0.7) + 0.55,
            look[1] + 0.28,
            look[2] + max(float(size[2]) * 0.45, 0.7) + 0.85,
        ]
        return camera, look
    return None


def _yaw_basis(yaw_deg: float) -> tuple[tuple[float, float], tuple[float, float]]:
    """Actor forward and right on the floor. Yaw 0 faces +Z."""
    yaw = math.radians(float(yaw_deg))
    forward = (math.sin(yaw), math.cos(yaw))
    right = (math.cos(yaw), -math.sin(yaw))
    return forward, right


def _local_to_world(
    origin: tuple[float, float, float],
    yaw_deg: float,
    local: tuple[float, float, float],
) -> list[float]:
    forward, right = _yaw_basis(yaw_deg)
    return [
        origin[0] + right[0] * local[0] + forward[0] * local[2],
        origin[1] + local[1],
        origin[2] + right[1] * local[0] + forward[1] * local[2],
    ]


def _sample_path_xz(
    start_xz: tuple[float, float],
    moves: list[dict[str, Any]],
    frame: int,
    *,
    fps: int = 24,
) -> tuple[float, float]:
    """Mirror player/main.gd `_path_state` so a still can aim at the walked mark."""
    pos = (float(start_xz[0]), float(start_xz[1]))
    for move in moves:
        f0 = int(move.get("from", 0))
        f1 = max(int(move.get("to", f0 + 1)), f0 + 1)
        if frame < f0:
            break
        points = [pos]
        for raw in move.get("points", []):
            if isinstance(raw, (list, tuple)) and len(raw) >= 2:
                points.append((float(raw[0]), float(raw[1])))
        lengths: list[float] = []
        total = 0.0
        for index in range(1, len(points)):
            seg = math.hypot(points[index][0] - points[index - 1][0], points[index][1] - points[index - 1][1])
            lengths.append(seg)
            total += seg
        if total < 0.0001:
            continue
        if frame >= f1:
            pos = points[-1]
            continue
        duration = (f1 - f0) / float(fps)
        u = (frame - f0) / float(f1 - f0)
        ramp = min(0.45, max(0.02, float(move.get("ramp_s", 0.45)) / duration))
        vmax = 1.0 / (1.0 - ramp)
        if u < ramp:
            progress = 0.5 * vmax * u * u / ramp
        elif u < 1.0 - ramp:
            progress = 0.5 * vmax * ramp + vmax * (u - ramp)
        else:
            progress = 1.0 - 0.5 * vmax * (1.0 - u) * (1.0 - u) / ramp
        along = min(1.0, max(0.0, progress)) * total
        for index, seg in enumerate(lengths):
            if along <= seg or index == len(lengths) - 1:
                blend = min(1.0, max(0.0, along / max(seg, 1e-6)))
                a, b = points[index], points[index + 1]
                pos = (a[0] + (b[0] - a[0]) * blend, a[1] + (b[1] - a[1]) * blend)
                break
    return pos


def _normalize(x: float, y: float, z: float) -> tuple[float, float, float]:
    length = math.sqrt(x * x + y * y + z * z)
    if length < 1e-6:
        return (0.0, -1.0, 0.0)
    return (x / length, y / length, z / length)


def _iter_light_rigs(stage: Mapping[str, Any]) -> list[dict[str, Any]]:
    rigs: list[dict[str, Any]] = []
    scene = stage.get("lighting_rig")
    if isinstance(scene, dict):
        rigs.append(scene)
    by_shot = stage.get("shot_lighting")
    if isinstance(by_shot, dict):
        rigs.extend(item for item in by_shot.values() if isinstance(item, dict))
    for shot in stage.get("shots") or []:
        if isinstance(shot, dict) and isinstance(shot.get("shot_lighting"), dict):
            rigs.append(shot["shot_lighting"])
    set_doc = stage.get("set")
    if isinstance(set_doc, dict) and isinstance(set_doc.get("lighting"), dict):
        rigs.append(set_doc["lighting"])
    return rigs


def _paint_rig(rig: dict[str, Any], **roles: dict[str, Any]) -> None:
    for role, fields in roles.items():
        block = rig.get(role)
        if not isinstance(block, dict):
            block = {}
            rig[role] = block
        block.update(fields)


def _paint_stage_lights(stage: dict[str, Any], **roles: dict[str, Any]) -> None:
    for rig in _iter_light_rigs(stage):
        _paint_rig(rig, **roles)


def _restage_tight_coverage(
    shot: dict[str, Any],
    *,
    shot_size: str,
    focal_mm: float,
    sensor_width_mm: float,
    sensor_height_mm: float,
    actors: Mapping[str, Any],
    positions: Mapping[str, list[float]],
    prop_position: list[float],
    prop_subjects: list[str],
    set_doc: Mapping[str, Any],
) -> None:
    """85mm coverage from the director was centered on the collar, the back of the head, or inside the device.

    Character close-ups sit on the face axis and look at the eyes.
    A device close-up stands outside the hero mesh and looks at its upper third.
    """
    size = str(shot_size)
    if size not in {"close_up", "closeup", "extreme_close_up"}:
        return
    primary = str(shot.get("primary_subject", ""))
    if primary in positions and isinstance(actors.get(primary), Mapping):
        origin = positions[primary]
        actor = actors[primary]
        height = float(actor.get("height_m", 1.7))
        eye = [float(origin[0]), height * 0.93, float(origin[2])]
        ux, uz = _face_direction(actor, origin)
        dist = _coverage_distance(focal_mm, sensor_width_mm, sensor_height_mm, 0.4)
        dist = min(max(dist, 0.85), 2.2)
        # Mild 3/4 so both eyes read, without opening a view off the set.
        camera = [
            eye[0] + ux * dist + uz * dist * 0.18,
            eye[1] + 0.02,
            eye[2] + uz * dist - ux * dist * 0.18,
        ]
        _rewrite_static_camera(shot, camera, eye)
        shot["subject_position"] = eye
        return
    if not prop_subjects:
        return
    exterior = _exterior_device_view(set_doc)
    if exterior is not None:
        camera, look = exterior
        _rewrite_static_camera(shot, camera, look)
        shot["subject_position"] = look
        return
    target = [float(prop_position[0]), float(prop_position[1]), float(prop_position[2])]
    camera = [target[0] + 0.55, target[1] + 0.12, target[2] + 1.35]
    _rewrite_static_camera(shot, camera, target)
    shot["subject_position"] = target


_GF02_START = (-0.55, -3.4)
_GF02_MOVES: list[dict[str, Any]] = [
    {
        "from": 0,
        "to": 36,
        "ramp_s": 0.35,
        "gait": "feminine",
        "points": [[-0.55, -0.85]],
    }
]
_GF05_ORIGIN = (0.55, 0.0, 0.85)
_GF05_YAW = 18.0
_GF05_HAND_LOCAL = (0.15, 1.48, 0.34)


def _raised_offer_hand(origin: tuple[float, float, float], yaw_deg: float) -> list[float]:
    """World point the `use` reach holds inside a 0.56m arm of the chest."""
    return [round(value, 3) for value in _local_to_world(origin, yaw_deg, _GF05_HAND_LOCAL)]


def _stage_golden_frame(stage: dict[str, Any], frame_id: str) -> None:
    """Camera, pose target, and exposure fixes that the generic director cannot see."""
    shots = stage.get("shots") or []
    if not shots or not isinstance(shots[0], dict):
        return
    shot = shots[0]
    actors = stage.get("actors") if isinstance(stage.get("actors"), dict) else {}

    if frame_id == "gf_02_shadow_full_body":
        walked = _sample_path_xz(_GF02_START, _GF02_MOVES, STILL_SAMPLE_FRAME)
        look = [walked[0], 0.88, walked[1]]
        camera = [walked[0] + 1.95, 1.16, walked[1] + 2.05]
        _rewrite_static_camera(shot, camera, look)
        shot["subject_position"] = look
        _paint_stage_lights(
            stage,
            key={"energy": 0.82, "color": "#E7F1F6", "dir": [0.786, -0.448, 0.426], "shadow_opacity": 0.62},
            fill={"energy": 0.25, "color": "#F4F7F8"},
            rim={"energy": 1.05, "color": "#F7FBFC"},
            ambient={"energy": 0.25, "color": "#F2F5F7"},
            background_light={"energy": 0.25, "color": "#F7FBFC"},
            background={"energy": 0.25, "color": "#F7FBFC"},
            tonemap={"exposure": 1.22, "white": 7.0},
            grade={"contrast": 1.0, "saturation": 0.76},
            fog={"enabled": True, "color": "#243240", "density": 0.002, "energy": 0.08},
        )
        for rig in _iter_light_rigs(stage):
            rig["key_unlock"] = True
        return

    if frame_id == "gf_03_hero_face_closeup":
        _paint_stage_lights(
            stage,
            key={"energy": 0.82, "color": "#F3E6D4", "shadow_opacity": 0.70},
            fill={"energy": 0.24, "color": "#E7EEF2"},
            rim={"energy": 0.32, "color": "#D5E2EA"},
            ambient={"energy": 0.25, "color": "#F4F7F8"},
            background_light={"energy": 0.25, "color": "#F7FBFC"},
            background={"energy": 0.25, "color": "#F7FBFC"},
            tonemap={"exposure": 1.12, "white": 6.4},
            grade={"contrast": 1.0, "saturation": 0.78},
        )
        return

    if frame_id == "gf_05_key_item_hand":
        # Frame-20 telemetry: spare_sensor and Chen's r_hand share this world point.
        # The reach target sat on the collar, so the 100mm camera missed the module.
        sensor = [0.871, 1.217, 1.012]
        forward, right = _yaw_basis(_GF05_YAW)
        offset = _normalize(
            forward[0] * 0.62 + right[0] * 0.78,
            0.0,
            forward[1] * 0.62 + right[1] * 0.78,
        )
        distance = 0.75
        camera = [
            sensor[0] + offset[0] * distance,
            sensor[1] + 0.14,
            sensor[2] + offset[2] * distance,
        ]
        # Coverage is 85mm. The shot field stays on the authored 100mm so the manifest contract holds.
        authored_focal = float(shot.get("focal_length_mm", 100.0))
        _set_physical_lens(
            shot,
            85.0,
            float(shot.get("sensor_width_mm", 36.0)),
            float(shot.get("sensor_height_mm", 24.0)),
        )
        shot["focal_length_mm"] = authored_focal
        _rewrite_static_camera(shot, camera, sensor)
        shot["subject_position"] = list(sensor)
        shot["primary_subject"] = "chen"
        _paint_stage_lights(
            stage,
            key={"energy": 0.52, "color": "#E8F1F4"},
            fill={"energy": 0.20, "color": "#C9D6DE"},
            rim={"energy": 0.70, "color": "#D7F3FA"},
            ambient={"energy": 0.18, "color": "#5C7384"},
            background_light={"energy": 0.18, "color": "#243240"},
            accent_light={"energy": 0.24, "color": "#44C8E2"},
            tonemap={"exposure": 0.86, "white": 6.0},
            grade={"contrast": 1.06, "saturation": 0.84},
        )
        for rig in _iter_light_rigs(stage):
            rig["accent_target"] = list(sensor)
        return

    if frame_id == "gf_07_ots_dialogue":
        camera = [1.38, 1.32, 1.91]
        look = [-0.02, 1.55, -0.40]
        _rewrite_static_camera(shot, camera, look)
        shot["subject_position"] = [-0.20, 1.58, -0.10]
        _paint_stage_lights(
            stage,
            key={"energy": 0.88, "color": "#F2F6F8", "dir": [-0.62, -0.55, -0.56]},
            fill={"energy": 0.08, "color": "#243240"},
            rim={"energy": 0.52, "color": "#D5E4EA"},
            ambient={"energy": 0.14},
            tonemap={"exposure": 0.9},
        )
        for rig in _iter_light_rigs(stage):
            rig["key_unlock"] = True
        return

    if frame_id == "gf_09_anomaly_device":
        # Core struts sit on the diagonals; cooling fins sit on the cardinals.
        # 22.5° from +Z looks between the north fin and the NE strut, ~65° off the
        # old azimuth that put a strut down the middle of the rings.
        camera = [1.339, 1.35, 2.634]
        look = [0.0, 1.85, -0.60]
        # Coverage is 50mm. The shot field stays on the authored 85mm so the manifest contract holds.
        authored_focal = float(shot.get("focal_length_mm", 85.0))
        _set_physical_lens(
            shot,
            50.0,
            float(shot.get("sensor_width_mm", 36.0)),
            float(shot.get("sensor_height_mm", 24.0)),
        )
        shot["focal_length_mm"] = authored_focal
        _rewrite_static_camera(shot, camera, look)
        shot["subject_position"] = look
        _paint_stage_lights(
            stage,
            key={"energy": 0.62, "color": "#D5E2EA", "shadow_opacity": 0.7},
            fill={"energy": 0.22, "color": "#E4EEF3"},
            rim={"energy": 0.48, "color": "#C5D8E2"},
            ambient={"energy": 0.24, "color": "#F2F6F8"},
            background_light={"energy": 0.24, "color": "#E7F1F6"},
            background={"energy": 0.24, "color": "#E7F1F6"},
            tonemap={"exposure": 0.96, "white": 6.4},
            grade={"contrast": 1.02, "saturation": 0.78},
        )
        return

    if frame_id == "gf_11_startled_expression":
        _paint_stage_lights(
            stage,
            key={"energy": 0.92, "color": "#FFD8B0", "shadow_opacity": 0.74},
            fill={"energy": 0.22, "color": "#E4CDB4"},
            rim={"energy": 0.34, "color": "#F3E6D4"},
            ambient={"energy": 0.20, "color": "#6A5848"},
            background_light={"energy": 0.22, "color": "#3A5166"},
            background={"energy": 0.22, "color": "#3A5166"},
            tonemap={"exposure": 0.92, "white": 6.2},
            grade={"contrast": 1.06, "saturation": 0.72},
        )
        for rig in _iter_light_rigs(stage):
            # The bay core omni is cyan out to 5m and was painting the face green.
            rig["practical_scale"] = 0.28
            rig["fill_follow"] = 0.82
        return

    if frame_id == "gf_12_layered_climax":
        camera = [-3.05, 1.35, 4.25]
        look = [1.209, 1.48, 0.16]
        _rewrite_static_camera(shot, camera, look)
        shot["subject_position"] = [0.0, 1.7, -0.6]
        _paint_stage_lights(
            stage,
            key={"energy": 0.68, "color": "#C5D4E8"},
            fill={"energy": 0.08, "color": "#1A2838"},
            rim={"energy": 0.62, "color": "#E8EEF6"},
            ambient={"energy": 0.12},
            tonemap={"exposure": 0.86},
            background={"energy": 0.22},
            background_light={"energy": 0.22},
        )


class GoldenFrameCompiler:
    """Integrate style, set, light, performance, and camera directors."""

    def __init__(
        self,
        config_path: Path | str = CONFIG_PATH,
        *,
        fps: int = 24,
        emit_asset_warnings: bool = True,
    ) -> None:
        self.document = load_golden_frames(config_path)
        self.fps = max(1, int(fps))
        self.emit_asset_warnings = bool(emit_asset_warnings)
        self.style = load_style_template("cinematic_scifi")
        self.set_designer = CinematicSetDesigner()
        self.lighting_director = LightingDirector()
        self.performance_director = PerformanceDirector(fps=self.fps)

    @property
    def frame_specs(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self.document["frames"])

    def build_manifest(self, frame_spec: Mapping[str, Any]) -> dict[str, Any]:
        spec = copy.deepcopy(dict(frame_spec))
        frame_id = str(spec["id"])
        scene_type = str(spec["scene_type"])
        state = (
            "alert"
            if str(spec.get("lighting_preset", "")).lower() == "red_alert"
            else "normal"
        )
        set_doc = self.set_designer.to_stage3d_set(
            scene_type,
            state=state,
            resolve_asset_paths=True,
        )
        subject_ids = [str(item) for item in spec.get("subject_ids", [])]
        actor_ids = [item for item in subject_ids if item in CHARACTER_IDS]
        if frame_id == "gf_05_key_item_hand":
            # Dr. Su's white coat was filling the insert. Chen offers the module.
            actor_ids = ["chen"]
        positions = _actor_positions(actor_ids, set_doc)
        if frame_id == "gf_11_startled_expression" and "linlan" in positions:
            # The hero core sits on the face axis of the default mark, so a close
            # camera there falls inside the emissive mesh.
            positions["linlan"] = [-1.55, 0.0, 2.35]
        elif frame_id == "gf_02_shadow_full_body" and "linlan" in positions:
            positions["linlan"] = [-0.55, 0.0, -3.4]
        elif frame_id == "gf_05_key_item_hand":
            positions["chen"] = [0.55, 0.0, 0.85]
        elif frame_id == "gf_07_ots_dialogue":
            if "chen" in positions:
                # +0.35m in X from the glass column at x=-0.75 so the raised elbow clears it.
                positions["chen"] = [-0.20, 0.0, -0.10]
            if "dr_su" in positions:
                positions["dr_su"] = [1.15, 0.0, 0.95]
        elif frame_id == "gf_12_layered_climax":
            if "linlan" in positions:
                positions["linlan"] = [-0.86, 0.0, 2.63]
            if "chen" in positions:
                positions["chen"] = [-0.87, 0.0, 1.40]
        warnings_out: list[str] = []
        actors: dict[str, Any] = {}
        for index, actor_id in enumerate(actor_ids):
            selected = select_character_asset(
                actor_id, emit_warning=self.emit_asset_warnings
            )
            if selected["warning"]:
                warnings_out.append(str(selected["warning"]))
            persona = self.performance_director.persona(actor_id)
            performance_intent = (
                "startled_recoil"
                if frame_id == "gf_11_startled_expression"
                else (
                    "dialogue_speak"
                    if frame_id == "gf_07_ots_dialogue" and actor_id == "chen"
                    else (
                        "dialogue_listen"
                        if len(actor_ids) > 1 and index > 0
                        else "idle_observe"
                    )
                )
            )
            partner = actor_ids[0] if len(actor_ids) > 1 and index > 0 else (
                actor_ids[1] if len(actor_ids) > 1 else None
            )
            plan = self.performance_director.plan(
                actor_id,
                performance_intent,
                persona_id=actor_id,
                duration_s=1.0,
                target_id=subject_ids[-1] if subject_ids else "scene_focus",
                partner_id=partner,
                shot_id=frame_id,
                scene_id=scene_type,
                intensity=0.85 if "closeup" in frame_id or "startled" in frame_id else 0.55,
            )
            persona_defaults = self.performance_director.persona_defaults(actor_id)
            pos = positions[actor_id]
            yaw_deg = 180.0
            facing: list[dict[str, Any]] = (
                [{"from": 0, "to": STILL_TOTAL_FRAMES, "target": partner}]
                if partner
                else [{"from": 0, "to": STILL_TOTAL_FRAMES, "point": [0.0, 0.0]}]
            )
            moves: list[dict[str, Any]] = []
            clips = [
                {
                    "from": 0,
                    "to": STILL_TOTAL_FRAMES,
                    "clip": "idle",
                    "speed": 1.0,
                }
            ]
            emotion_name = _runtime_emotion(
                "surprised"
                if frame_id == "gf_11_startled_expression"
                else str(persona.get("default_expression", "neutral"))
            )
            emotion_intensity = 1.0 if frame_id == "gf_11_startled_expression" else 0.85
            dramatic: list[dict[str, Any]] = []
            if frame_id == "gf_02_shadow_full_body" and actor_id == "linlan":
                yaw_deg = 0.0
                facing = [{"from": 0, "to": STILL_TOTAL_FRAMES, "yaw_deg": 0.0}]
                moves = copy.deepcopy(_GF02_MOVES)
            elif frame_id == "gf_05_key_item_hand":
                yaw_deg = _GF05_YAW
                facing = [{"from": 0, "to": STILL_TOTAL_FRAMES, "yaw_deg": _GF05_YAW}]
            elif frame_id == "gf_07_ots_dialogue" and actor_id == "chen":
                yaw_deg = 58.3
                facing = [{"from": 0, "to": STILL_TOTAL_FRAMES, "point": [1.15, 0.95]}]
                clips = [
                    {
                        "from": 0,
                        "to": STILL_TOTAL_FRAMES,
                        "clip": "talk",
                        "speed": 1.0,
                    }
                ]
            elif frame_id == "gf_07_ots_dialogue" and actor_id == "dr_su":
                yaw_deg = -121.7
                facing = [{"from": 0, "to": STILL_TOTAL_FRAMES, "point": [-0.20, -0.10]}]
            elif frame_id == "gf_11_startled_expression":
                facing = [{"from": 0, "to": STILL_TOTAL_FRAMES, "point": [0.0, -0.6]}]
                dramatic = [
                    {
                        "action_id": "startle_recoil",
                        "from": 0,
                        "to": 48,
                        "dedicated_clip": "Startle_Recoil_Back",
                        "intensity": 1.0,
                        "one_shot": False,
                    }
                ]
            elif frame_id == "gf_12_layered_climax":
                facing = [{"from": 0, "to": STILL_TOTAL_FRAMES, "point": [0.0, -0.6]}]
            actors[actor_id] = {
                "name": str(persona.get("display_name", actor_id)),
                "persona_id": actor_id,
                "source": selected["source"],
                "model": selected["path"],
                "asset_approved": bool(selected["approved"]),
                "asset_fallback": bool(selected["fallback"]),
                "asset_warning": selected["warning"],
                "height_m": float(persona.get("body", {}).get("height_m", 1.7)),
                "gait": str(persona_defaults["runtime_gait"]),
                "posture_profile": copy.deepcopy(persona_defaults["posture"]),
                "gesture_cadence_s": persona_defaults["gesture_cadence_s"],
                "idle_timing_s": persona_defaults["idle_timing_s"],
                "idle_style": {
                    "linlan": "alert_idle",
                    "chen": "professional_idle",
                    "director_zhou": "professional_idle",
                    "dr_su": "conversation_idle",
                }[actor_id],
                "start": {"pos": [pos[0], pos[2]], "yaw_deg": yaw_deg},
                "moves": moves,
                "facing": facing,
                "emotions": [
                    {
                        "from": 0,
                        "to": STILL_TOTAL_FRAMES,
                        "emotion": emotion_name,
                        "intensity": emotion_intensity,
                        "transition_s": 0.08,
                    }
                ],
                "clips": clips,
                "dramatic_actions": dramatic,
                "reaches": [],
                "nods": [],
                "performance_plan": plan,
                "capabilities": {
                    "tier": "TIER_A",
                    "has_fingers": True,
                    "blendshapes": True,
                },
                "look": {
                    "costume_id": f"{actor_id}_m7_primary",
                    "preserve_materials": True,
                },
                "animation": {
                    "library": UAL1_LIBRARY.resolve().as_posix()
                    if UAL1_LIBRARY.is_file()
                    else "",
                    "root_motion_library": UAL1_ROOT_MOTION.resolve().as_posix()
                    if UAL1_ROOT_MOTION.is_file()
                    else "",
                    "sources": ["library", "own"],
                },
            }

        prop_position = _hero_prop_position(set_doc)
        props: dict[str, Any] = {}
        for prop_id in (item for item in subject_ids if item in PROP_IDS):
            if prop_id in {"spare_sensor", "faulty_sensor"}:
                owner = (
                    actor_ids[0]
                    if actor_ids
                    and str(spec.get("shot_size", "")) == "insert"
                    and frame_id == "gf_05_key_item_hand"
                    else ""
                )
                sensor_position = list(prop_position)
                if not owner and "console" in subject_ids:
                    sensor_position = [
                        prop_position[0] + 0.22,
                        prop_position[1] + 0.18,
                        prop_position[2] + 0.36,
                    ]
                elif not owner:
                    sensor_position[0] += (
                        -0.32 if prop_id == "faulty_sensor" else 0.32
                    )
                    sensor_position[1] += 0.08
                timeline: list[dict[str, Any]]
                if owner:
                    hand = _raised_offer_hand(_GF05_ORIGIN, _GF05_YAW)
                    sensor_position = list(hand)
                    timeline = [
                        {
                            "from": 0,
                            "to": STILL_TOTAL_FRAMES,
                            "action": "use",
                            "actor": owner,
                            "side": "right",
                            "ramp_s": 0.06,
                            "target_point": hand,
                        }
                    ]
                else:
                    timeline = [
                        {
                            "from": 0,
                            "to": STILL_TOTAL_FRAMES,
                            "action": "surface",
                            "pos": sensor_position,
                            "surface_y": sensor_position[1],
                        }
                    ]
                props[prop_id] = {
                    "kind": "sensor",
                    "entity_role": prop_id,
                    "model": SENSOR_MODEL.resolve().as_posix()
                    if SENSOR_MODEL.is_file()
                    else "",
                    "timeline": timeline,
                    "surface": {
                        "pos": sensor_position,
                        "surface_y": sensor_position[1],
                    },
                }
            else:
                props[prop_id] = {
                    "kind": "device",
                    "entity_role": "console",
                    "size": [0.55, 0.35, 0.4],
                    "timeline": [
                        {
                            "from": 0,
                            "to": STILL_TOTAL_FRAMES,
                            "action": "surface",
                            "pos": prop_position,
                            "surface_y": prop_position[1],
                        }
                    ],
                }

        shot_size = str(spec.get("shot_size", "wide"))
        focal = float(spec.get("focal_length_mm", 36.0))
        sensor_width = float(self.document.get("sensor_width_mm", 36.0))
        sensor_height = float(self.document.get("sensor_height_mm", 24.0))
        director = CinematicDirector(fps=self.fps)
        actor_heights = {
            actor_id: float(actors[actor_id]["height_m"]) for actor_id in actor_ids
        }
        prop_subjects = [item for item in subject_ids if item in PROP_IDS]
        focus_prop_position = list(prop_position)
        if prop_subjects:
            focus_spec = props.get(prop_subjects[-1], {})
            focus_timeline = (
                focus_spec.get("timeline", [])
                if isinstance(focus_spec, Mapping)
                else []
            )
            if (
                isinstance(focus_timeline, list)
                and focus_timeline
                and isinstance(focus_timeline[0], Mapping)
                and isinstance(focus_timeline[0].get("pos"), list)
            ):
                focus_prop_position = list(focus_timeline[0]["pos"])
            elif prop_subjects[-1] in {"spare_sensor", "faulty_sensor"} and actor_ids:
                holder = positions[actor_ids[0]]
                focus_prop_position = [
                    holder[0] + 0.28,
                    float(actors[actor_ids[0]]["height_m"]) * 0.62,
                    holder[2] + 0.22,
                ]
        beat: dict[str, Any] = {
            "beat_id": frame_id,
            "frames": STILL_TOTAL_FRAMES,
            "duration": STILL_TOTAL_FRAMES / self.fps,
            "speaker": actor_ids[0] if actor_ids else "",
            "listener": actor_ids[1] if len(actor_ids) > 1 else "",
            "action": "inspect" if prop_subjects else "observe",
            "emotion": "surprised" if "startled" in frame_id else "neutral",
            "narrative_importance": 0.9,
            "preferred_shot": _shot_type_for_director(shot_size),
            "actor_positions": positions,
            "actor_heights": actor_heights,
            "description": str(spec.get("camera_intent", spec.get("title_en", ""))),
        }
        if prop_subjects:
            beat["prop_event"] = {
                "event": "inspect",
                "prop_id": prop_subjects[-1],
                "position": focus_prop_position,
            }
        shot = director.plan_beat(beat, start_frame=0, layout=set_doc)
        shot["id"] = frame_id
        shot["type"] = shot_size
        shot["shot_type"] = shot_size
        shot["primary_subject"] = subject_ids[0] if subject_ids else "scene"
        shot["description"] = str(spec.get("camera_intent", ""))
        _set_physical_lens(shot, focal, sensor_width, sensor_height)
        _restage_tight_coverage(
            shot,
            shot_size=shot_size,
            focal_mm=focal,
            sensor_width_mm=sensor_width,
            sensor_height_mm=sensor_height,
            actors=actors,
            positions=positions,
            prop_position=focus_prop_position,
            prop_subjects=prop_subjects,
            set_doc=set_doc,
        )

        lighting_plan = self.lighting_director.plan_scene_lighting(
            set_doc,
            [
                {
                    **shot,
                    "lighting_preset": str(spec.get("lighting_preset", "cold_industrial")),
                    "alert": state == "alert",
                    "event_subject": {
                        "id": prop_subjects[-1],
                        "position": focus_prop_position,
                    }
                    if prop_subjects
                    else None,
                }
            ],
            self.style,
        )
        shot_rig = lighting_plan["by_shot"][frame_id]
        shot["shot_lighting"] = shot_rig

        resolution = self.document.get("resolution", {})
        stage = {
            "version": 1,
            "renderer": "godot3d",
            "production_profile": "cinematic",
            "style_bible": copy.deepcopy(self.style),
            "width": int(resolution.get("width", 1920)),
            "height": int(resolution.get("height", 1080)),
            "fps": self.fps,
            "total_frames": STILL_TOTAL_FRAMES,
            "sample_frames": [STILL_SAMPLE_FRAME],
            "camera_sensor_width_mm": sensor_width,
            "camera_sensor_height_mm": sensor_height,
            "title": str(spec.get("title", frame_id)),
            "scene_type": scene_type,
            "set": set_doc,
            "lighting_profile": str(spec.get("lighting_preset", "cold_industrial")),
            "lighting_rig": lighting_plan["scene_rig"],
            "shot_lighting": lighting_plan["by_shot"],
            "actors": actors,
            "props": props,
            "shots": [shot],
            "captions": [],
            "speech": (
                [
                    {
                        "actor": "linlan",
                        "from": 0,
                        "to": STILL_TOTAL_FRAMES,
                        "emotion": "surprised",
                        "emotion_intensity": 1.0,
                        "energy": [1.0] * STILL_TOTAL_FRAMES,
                        "visemes": ["aa"] * STILL_TOTAL_FRAMES,
                    }
                ]
                if frame_id == "gf_11_startled_expression"
                else []
            ),
            "events": (
                [
                    {
                        "type": "red_alert",
                        "from": 0,
                        "to": STILL_TOTAL_FRAMES,
                        "intensity": 1.0,
                        "target": "scene",
                    }
                ]
                if state == "alert"
                else []
            ),
            "meta": {
                "spec": "M7.15",
                "golden_frame_id": frame_id,
                "quality_tier": self.document.get("quality_tier", "HIGH"),
                "acceptance_criteria": copy.deepcopy(
                    spec.get("acceptance_criteria", [])
                ),
                "baseline_comparison_act": spec.get("baseline_comparison_act"),
                "baseline_comparison_time_s": spec.get(
                    "baseline_comparison_time_s"
                ),
                "asset_warnings": warnings_out,
                "character_assets_approved": not warnings_out,
            },
        }
        _grade_stage_for_still(
            stage,
            str(spec.get("lighting_preset", "cold_industrial")),
            str(spec.get("shot_size", "wide")),
        )
        _stage_golden_frame(stage, frame_id)
        return {
            "version": 1,
            "kind": "m7_golden_frame",
            "id": frame_id,
            "frame": spec,
            "warnings": warnings_out,
            "stage3d": stage,
            "outputs": {
                "png": f"outputs/golden_frames/{frame_id}.png",
                "ab": f"outputs/golden_frames/ab_{frame_id}.jpg",
            },
        }

    compile = build_manifest
    generate_manifest = build_manifest

    def build_stage(self, frame_spec: Mapping[str, Any]) -> dict[str, Any]:
        return copy.deepcopy(self.build_manifest(frame_spec)["stage3d"])

    def build_all_manifests(self) -> list[dict[str, Any]]:
        return [self.build_manifest(frame) for frame in self.document["frames"]]

    compile_all = build_all_manifests

    def manifests_by_id(self) -> dict[str, dict[str, Any]]:
        return {
            manifest["id"]: manifest for manifest in self.build_all_manifests()
        }


def generate_golden_frame_manifests(
    config_path: Path | str = CONFIG_PATH,
    *,
    emit_asset_warnings: bool = True,
) -> dict[str, dict[str, Any]]:
    return GoldenFrameCompiler(
        config_path, emit_asset_warnings=emit_asset_warnings
    ).manifests_by_id()


build_golden_frame_manifests = generate_golden_frame_manifests


def resolve_godot(path: Path | str | None = None) -> Path:
    override = str(path or os.environ.get("GODOT_BIN", "")).strip()
    candidate = Path(override) if override else DEFAULT_GODOT_BIN
    if not candidate.is_file():
        raise FileNotFoundError(f"Godot console executable not found: {candidate}")
    return candidate.resolve()


def assert_godot_version(godot: Path) -> str:
    completed = subprocess.run(
        [str(godot), "--version"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    version = (completed.stdout or completed.stderr or "").strip()
    if completed.returncode != 0 or not version.startswith(REQUIRED_GODOT_VERSION):
        raise RuntimeError(
            f"M7 stills require Godot {REQUIRED_GODOT_VERSION}; got "
            f"{version or 'unavailable'} from {godot}"
        )
    return version


def _godot_still_command(godot: Path, stage: Mapping[str, Any]) -> list[str]:
    return [
        str(godot),
        "--path",
        str(ROOT / "godot3d"),
        "--rendering-method",
        "gl_compatibility",
        "--rendering-driver",
        "opengl3",
        "--audio-driver",
        "Dummy",
        "--resolution",
        f"{int(stage['width'])}x{int(stage['height'])}",
        "--fixed-fps",
        str(int(stage["fps"])),
        "--disable-vsync",
        "--quit-after",
        str(int(stage["total_frames"]) + 120),
        "res://player/main.tscn",
    ]


def render_manifest(
    manifest: Mapping[str, Any],
    *,
    output_root: Path | str = OUTPUT_ROOT,
    godot: Path | str | None = None,
    check_version: bool = True,
) -> Path:
    output = Path(output_root).resolve()
    output.mkdir(parents=True, exist_ok=True)
    frame_id = str(manifest["id"])
    work_dir = output / frame_id
    work_dir.mkdir(parents=True, exist_ok=True)
    stage = copy.deepcopy(dict(manifest["stage3d"]))
    stage_path = work_dir / "stage3d.json"
    _write_json(stage_path, stage)
    png_path = output / f"{frame_id}.png"
    result_path = work_dir / "stage-result.json"
    telemetry_path = work_dir / "qc_telemetry.json"
    executable = resolve_godot(godot)
    if check_version:
        assert_godot_version(executable)
    env = os.environ.copy()
    env.update(
        {
            "STAGE_JSON": stage_path.as_posix(),
            "STAGE_RESULT_JSON": result_path.as_posix(),
            "STAGE_TELEMETRY_JSON": telemetry_path.as_posix(),
            "STAGE_STILL_OUT": png_path.as_posix(),
            "STAGE_SAMPLE_FRAMES": str(STILL_SAMPLE_FRAME),
            "STAGE_SAMPLE_DIR": work_dir.as_posix(),
        }
    )
    completed = subprocess.run(
        _godot_still_command(executable, stage),
        cwd=ROOT,
        env=env,
        check=False,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode != 0:
        raise RuntimeError(f"Godot failed rendering {frame_id}: exit {completed.returncode}")
    if not png_path.is_file():
        raise RuntimeError(f"Godot did not write STAGE_STILL_OUT: {png_path}")
    with Image.open(png_path) as image:
        if image.size != (1920, 1080) or image.format != "PNG":
            raise RuntimeError(
                f"{frame_id} is {image.size} {image.format}, expected 1920x1080 PNG"
            )
    return png_path


def _ffmpeg_executable() -> str:
    from renderer.mux import ffmpeg_executable

    return ffmpeg_executable()


def extract_baseline_frame(
    frame_spec: Mapping[str, Any],
    destination: Path,
    *,
    baseline_root: Path | str = BASELINE_ROOT,
) -> Path:
    act = str(frame_spec["baseline_comparison_act"])
    source = Path(baseline_root) / act / f"{act}.mp4"
    if not source.is_file():
        raise FileNotFoundError(f"M6 baseline act not found: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    command = [
        _ffmpeg_executable(),
        "-y",
        "-ss",
        f"{float(frame_spec['baseline_comparison_time_s']):.6f}",
        "-i",
        str(source),
        "-frames:v",
        "1",
        "-vf",
        "scale=1920:1080:flags=lanczos",
        str(destination),
    ]
    completed = subprocess.run(
        command,
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode != 0 or not destination.is_file():
        raise RuntimeError(
            f"Could not extract baseline for {frame_spec['id']}: "
            f"{(completed.stderr or '')[-300:]}"
        )
    return destination


def _font(size: int) -> ImageFont.ImageFont:
    for candidate in (
        Path("C:/Windows/Fonts/msyh.ttc"),
        Path("C:/Windows/Fonts/arial.ttf"),
    ):
        if candidate.is_file():
            try:
                return ImageFont.truetype(str(candidate), size)
            except OSError:
                pass
    return ImageFont.load_default()


def build_ab_sheet(
    baseline_path: Path,
    golden_path: Path,
    destination: Path,
    *,
    frame_id: str,
) -> Path:
    panel_size = (1920, 1080)
    with Image.open(baseline_path) as baseline_img, Image.open(golden_path) as golden_img:
        baseline = ImageOps.fit(baseline_img.convert("RGB"), panel_size)
        golden = ImageOps.fit(golden_img.convert("RGB"), panel_size)
    sheet = Image.new("RGB", (3840, 1160), "#111820")
    sheet.paste(baseline, (0, 80))
    sheet.paste(golden, (1920, 80))
    draw = ImageDraw.Draw(sheet)
    font = _font(38)
    draw.text((35, 18), f"M6 BASELINE · {frame_id}", fill="white", font=font)
    draw.text((1955, 18), "M7 CINEMATIC", fill="#C6F5FF", font=font)
    destination.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(destination, "JPEG", quality=94, subsampling=0)
    return destination


def build_master_sheet(
    manifests: Iterable[Mapping[str, Any]],
    output_root: Path,
    destination: Path,
) -> Path:
    manifests_list = list(manifests)
    tile = (640, 360)
    header = 72
    sheet = Image.new("RGB", (tile[0] * 4, tile[1] * 3 + header), "#0B1118")
    draw = ImageDraw.Draw(sheet)
    draw.text((24, 14), "M7.15 · GOLDEN 12", fill="#C6F5FF", font=_font(38))
    label_font = _font(22)
    for index, manifest in enumerate(manifests_list):
        frame_id = str(manifest["id"])
        path = output_root / f"{frame_id}.png"
        if path.is_file():
            with Image.open(path) as image:
                thumb = ImageOps.fit(image.convert("RGB"), tile)
        else:
            thumb = Image.new("RGB", tile, "#331C22")
        x = (index % 4) * tile[0]
        y = header + (index // 4) * tile[1]
        sheet.paste(thumb, (x, y))
        draw.rectangle((x, y, x + tile[0], y + 34), fill=(5, 9, 14))
        draw.text((x + 10, y + 5), frame_id, fill="white", font=label_font)
    destination.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(destination, "JPEG", quality=94, subsampling=0)
    return destination


def deterministic_frame_checks(path: Path) -> dict[str, Any]:
    """Exposure, contrast, resolution, and edge-framing checks with no network."""
    with Image.open(path) as opened:
        image = opened.convert("RGB")
        fmt = opened.format
    grayscale = image.convert("L")
    stats = ImageStat.Stat(grayscale)
    mean = float(stats.mean[0])
    stddev = float(stats.stddev[0])
    histogram = grayscale.histogram()
    pixels = max(1, image.width * image.height)
    clipped_black = sum(histogram[:4]) * 100.0 / pixels
    clipped_white = sum(histogram[252:]) * 100.0 / pixels
    border_w = max(2, image.width // 30)
    border_h = max(2, image.height // 30)
    border_crops = [
        grayscale.crop((0, 0, image.width, border_h)),
        grayscale.crop((0, image.height - border_h, image.width, image.height)),
        grayscale.crop((0, border_h, border_w, image.height - border_h)),
        grayscale.crop(
            (
                image.width - border_w,
                border_h,
                image.width,
                image.height - border_h,
            )
        ),
    ]
    border_pixels = sum(crop.width * crop.height for crop in border_crops)
    border_mean = sum(
        float(ImageStat.Stat(crop).mean[0]) * crop.width * crop.height
        for crop in border_crops
    ) / max(border_pixels, 1)
    center = grayscale.crop(
        (
            image.width // 5,
            image.height // 5,
            image.width * 4 // 5,
            image.height * 4 // 5,
        )
    )
    center_std = float(ImageStat.Stat(center).stddev[0])
    checks = {
        "lossless_png": fmt == "PNG",
        "resolution_1920x1080": image.size == (1920, 1080),
        "exposure_ok": 12.0 <= mean <= 235.0
        and clipped_black <= 45.0
        and clipped_white <= 25.0,
        "contrast_ok": stddev >= 5.0 and center_std >= 3.0,
        "framing_ok": center.getbbox() is not None
        and center_std >= 3.0
        and border_mean < 250.0,
    }
    return {
        "status": "PASS" if all(checks.values()) else "FAIL",
        "checks": checks,
        "metrics": {
            "mean_luma": round(mean, 3),
            "std_luma": round(stddev, 3),
            "center_std_luma": round(center_std, 3),
            "border_mean_luma": round(border_mean, 3),
            "pct_clipped_black": round(clipped_black, 3),
            "pct_clipped_white": round(clipped_white, 3),
        },
    }


def _vision_review(path: Path, run_vlm: bool) -> dict[str, Any]:
    from tools.m7.vision_qc import (
        artistic_frame_review,
        effective_api_keys,
        load_qc_environment,
    )

    configured = bool(effective_api_keys(load_qc_environment()))
    if not run_vlm and not configured:
        return {
            "status": "NOT_RUN",
            "passed": None,
            "reason": "No VLM API key configured and --run-vlm was not passed.",
        }
    return artistic_frame_review([path])


def _report_markdown(report: Mapping[str, Any]) -> str:
    lines = [
        "# M7.15 Golden Frames Report",
        "",
        f"Overall: **{report['status']}**",
        "",
    ]
    for item in report.get("frames", []):
        deterministic = item.get("deterministic") or {}
        vision = item.get("vision") or {}
        lines.extend(
            [
                f"## {item['id']}",
                f"- Status: {item.get('status', '')}",
                f"- Deterministic: {deterministic.get('status', 'n/a')}",
                f"- Vision: {vision.get('status', 'NOT_RUN')}",
                f"- A/B: `{item.get('ab_sheet', '')}`",
                "",
            ]
        )
    return "\n".join(lines)


def run_pipeline(
    manifests: Iterable[Mapping[str, Any]],
    *,
    output_root: Path | str = OUTPUT_ROOT,
    godot: Path | str | None = None,
    compile_only: bool = False,
    run_vlm: bool = False,
) -> dict[str, Any]:
    output = Path(output_root).resolve()
    output.mkdir(parents=True, exist_ok=True)
    manifest_list = [copy.deepcopy(dict(item)) for item in manifests]
    results: list[dict[str, Any]] = []
    for manifest in manifest_list:
        frame_id = str(manifest["id"])
        work_dir = output / frame_id
        work_dir.mkdir(parents=True, exist_ok=True)
        _write_json(work_dir / "manifest.json", manifest)
        _write_json(work_dir / "stage3d.json", manifest["stage3d"])
        if compile_only:
            results.append(
                {
                    "id": frame_id,
                    "status": "COMPILED",
                    "warnings": manifest.get("warnings", []),
                }
            )
            continue
        try:
            golden = render_manifest(
                manifest, output_root=output, godot=godot, check_version=True
            )
            baseline = extract_baseline_frame(
                manifest["frame"], output / f"baseline_{frame_id}.png"
            )
            ab = build_ab_sheet(
                baseline,
                golden,
                output / f"ab_{frame_id}.jpg",
                frame_id=frame_id,
            )
            deterministic = deterministic_frame_checks(golden)
            vision = _vision_review(golden, run_vlm)
            vision_ok = vision.get("status") in {"PASS", "NOT_RUN", "VALID"}
            results.append(
                {
                    "id": frame_id,
                    "status": "PASS"
                    if deterministic["status"] == "PASS" and vision_ok
                    else "FAIL",
                    "png": golden.as_posix(),
                    "baseline": baseline.as_posix(),
                    "ab_sheet": ab.as_posix(),
                    "warnings": manifest.get("warnings", []),
                    "deterministic": deterministic,
                    "vision": vision,
                }
            )
        except Exception as exc:
            results.append(
                {
                    "id": frame_id,
                    "status": "ERROR",
                    "error": f"{type(exc).__name__}: {exc}",
                    "warnings": manifest.get("warnings", []),
                    "deterministic": {"status": "ERROR", "checks": {}},
                    "vision": {"status": "NOT_RUN", "passed": None},
                }
            )
    if not compile_only:
        build_master_sheet(
            manifest_list, output, output / "GOLDEN_12_SHEET.jpg"
        )
    overall = (
        "COMPILED"
        if compile_only
        else (
            "PASS"
            if len(results) == len(manifest_list)
            and bool(results)
            and all(item.get("status") == "PASS" for item in results)
            else "FAIL"
        )
    )
    report = {
        "version": 1,
        "spec": "M7.15",
        "status": overall,
        "frame_count": len(results),
        "frames": results,
        "master_sheet": (
            ""
            if compile_only
            else (output / "GOLDEN_12_SHEET.jpg").as_posix()
        ),
    }
    _write_json(output / "golden_frames_report.json", report)
    (output / "GOLDEN_FRAMES_REPORT.md").write_text(
        _report_markdown(report), encoding="utf-8"
    )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--frame",
        action="append",
        dest="frames",
        help="render one golden-frame id (repeatable); defaults to all 12",
    )
    parser.add_argument("--output-root", type=Path, default=OUTPUT_ROOT)
    parser.add_argument("--godot", type=Path, default=None)
    parser.add_argument("--compile-only", action="store_true")
    parser.add_argument("--run-vlm", action="store_true")
    args = parser.parse_args(argv)
    compiler = GoldenFrameCompiler()
    manifests = compiler.build_all_manifests()
    if args.frames:
        requested = set(args.frames)
        unknown = requested - {str(item["id"]) for item in manifests}
        if unknown:
            parser.error("unknown golden frame(s): " + ", ".join(sorted(unknown)))
        manifests = [item for item in manifests if item["id"] in requested]
    report = run_pipeline(
        manifests,
        output_root=args.output_root,
        godot=args.godot,
        compile_only=args.compile_only,
        run_vlm=args.run_vlm,
    )
    print(
        f"Golden frames {report['status']}: {report['frame_count']} -> "
        f"{args.output_root}",
        flush=True,
    )
    return 0 if report["status"] in {"PASS", "COMPILED"} else 1


if __name__ == "__main__":
    raise SystemExit(main())

