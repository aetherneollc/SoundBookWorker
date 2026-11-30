#!/usr/bin/env python3
"""Build and execute the ten M7.16 specialized cinematic motion tests."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
import subprocess
import sys
import time
import wave
from pathlib import Path
from typing import Any, Iterable, Mapping

from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from renderer.cinematic_director import CinematicDirector  # noqa: E402
from renderer.m7.art_director import load_style_template  # noqa: E402
from renderer.m7.lighting_director import LightingDirector  # noqa: E402
from renderer.m7.performance_director import PerformanceDirector  # noqa: E402
from renderer.m7.set_designer import CinematicSetDesigner  # noqa: E402
from tools.m7.golden_frames import (  # noqa: E402
    REGISTRY_PATH,
    SENSOR_MODEL,
    _set_physical_lens,
    assert_godot_version,
    resolve_godot,
    select_character_asset,
)

OUTPUT_ROOT = ROOT / "outputs" / "motion_tests"
_LOCK_MARKERS = (
    "already running",
    "already editing",
    "already open",
    "another godot",
    "another instance",
    "project is locked",
    "could not lock",
    "could not create lock",
    "lock file",
    "editor.lock",
    "being used by another",
    "used by another process",
    "sharing violation",
    "resource busy",
    "process cannot access the file",
)
_LOCK_WAIT_S = 90
_LOCK_RETRIES = 6
_PLANTED_Y_M = 0.03
ANIMATION_LIBRARY = (
    ROOT
    / "media"
    / "assets3d"
    / "cc0"
    / "quaternius_universal_animation_library"
    / "UAL1_Standard.glb"
)
ROOT_MOTION_LIBRARY = ANIMATION_LIBRARY.with_name("UAL1_Standard_RM.glb")
DRAMATIC_LIBRARY = (
    ROOT / "media" / "assets3d" / "animations" / "ps2_dramatic_pack.glb"
)

MOTION_TESTS: dict[str, dict[str, Any]] = {
    "TEST_A": {
        "duration_s": 8,
        "scene_type": "corridor",
        "title": "Natural walk, decelerate stop, step-turn",
        "requirements": ["natural_walk", "decelerate_stop", "step_turn"],
    },
    "TEST_B": {
        "duration_s": 10,
        "scene_type": "med_lab",
        "title": "Two-actor dialogue, listening, gaze, emotional reaction",
        "requirements": [
            "purposeful_speaker_gesture",
            "listener_gaze",
            "listener_nod",
            "micro_reaction",
        ],
    },
    "TEST_C": {
        "duration_s": 10,
        "scene_type": "med_lab",
        "title": "Two-actor eleven-stage prop handoff",
        "requirements": ["eleven_stage_handoff", "mutual_contact_window"],
    },
    "TEST_D": {
        "duration_s": 8,
        "scene_type": "anomaly_bay",
        "title": "Operate anomaly device with causal cyan-to-active change",
        "requirements": ["device_operation", "causal_state_change"],
    },
    "TEST_E": {
        "duration_s": 6,
        "scene_type": "anomaly_bay",
        "title": "Startle, alert stance, recoil backstep",
        "requirements": ["startled_reaction", "alert_stance", "recoil_backstep"],
    },
    "TEST_F": {
        "duration_s": 10,
        "scene_type": "corridor",
        "title": "Motivated tracking camera through corridor",
        "requirements": ["motivated_follow", "continuous_subject_framing"],
    },
    "TEST_G": {
        "duration_s": 10,
        "scene_type": "command_deck",
        "title": "Dynamic physical conflict, block, impact, recoil",
        "requirements": [
            "telegraphed_strike",
            "synchronized_block",
            "impact",
            "spatial_separation",
            "recoil",
        ],
    },
    "TEST_H": {
        "duration_s": 8,
        "scene_type": "anomaly_bay",
        "title": "Cyan-to-red alert transition with light, emissive, sound sync",
        "requirements": ["lighting_transition", "emissive_transition", "sound_sync"],
    },
    "TEST_I": {
        "duration_s": 8,
        "scene_type": "command_deck",
        "title": "Rise from seat and walk to target",
        "requirements": ["stand_from_seat", "weight_transfer", "walk_to_target"],
    },
    "TEST_J": {
        "duration_s": 10,
        "scene_type": "corridor",
        "title": "Character identity continuity across two sets",
        "requirements": ["same_model", "same_costume", "identity_continuity"],
        "sets": ["corridor", "anomaly_bay"],
    },
}
TEST_IDS = tuple(MOTION_TESTS)


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _actor_end_position(config: Mapping[str, Any]) -> list[float]:
    moves = config.get("moves", [])
    if isinstance(moves, list) and moves:
        last = moves[-1]
        points = last.get("points", []) if isinstance(last, Mapping) else []
        if isinstance(points, list) and points:
            point = points[-1]
            if isinstance(point, (list, tuple)) and len(point) >= 2:
                return [float(point[0]), 0.0, float(point[1])]
    start = config.get("start", [0.0, 0.0])
    return [float(start[0]), 0.0, float(start[1])]


def _numeric_list(value: Any, length: int) -> bool:
    return (
        isinstance(value, list)
        and len(value) == length
        and all(
            isinstance(item, (int, float)) and not isinstance(item, bool)
            for item in value
        )
    )


def _shift_vec3(values: list[float], dx: float, dz: float) -> None:
    values[0] = round(float(values[0]) + dx, 3)
    values[2] = round(float(values[2]) + dz, 3)


def _shift_vec2_xz(values: list[float], dx: float, dz: float) -> None:
    values[0] = round(float(values[0]) + dx, 3)
    values[1] = round(float(values[1]) + dz, 3)


_SCENE_XYZ_KEYS = frozenset(
    {"pos", "position", "center", "look_at", "min", "max"}
)


def _shift_scene_xz(node: Any, dx: float, dz: float) -> None:
    """Move a set in XZ. Sizes, directions, and heights stay where they are."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in _SCENE_XYZ_KEYS and _numeric_list(value, 3):
                _shift_vec3(value, dx, dz)
            elif key == "preferred_look_xz" and _numeric_list(value, 2):
                _shift_vec2_xz(value, dx, dz)
            elif key == "points" and isinstance(value, list):
                for point in value:
                    if _numeric_list(point, 2):
                        _shift_vec2_xz(point, dx, dz)
                    elif _numeric_list(point, 3):
                        _shift_vec3(point, dx, dz)
            elif (
                key == "corridor_max_z"
                and isinstance(value, (int, float))
                and not isinstance(value, bool)
            ):
                node[key] = round(float(value) + dz, 3)
            elif (
                key == "x"
                and "wall" in node
                and isinstance(value, (int, float))
                and not isinstance(value, bool)
            ):
                node[key] = round(float(value) + dx, 3)
            else:
                _shift_scene_xz(value, dx, dz)
    elif isinstance(node, list):
        for item in node:
            _shift_scene_xz(item, dx, dz)


def _shift_shot_xz(shot: dict[str, Any], dx: float, dz: float) -> None:
    # Locked cameras reuse the same list for the shot block and its keyframes.
    seen: set[int] = set()

    def shift(value: Any) -> None:
        if _numeric_list(value, 3) and id(value) not in seen:
            seen.add(id(value))
            _shift_vec3(value, dx, dz)

    for camera in shot.get("cameras") or []:
        if not isinstance(camera, dict):
            continue
        for key in ("pos", "pos_to", "look_at", "look_to"):
            shift(camera.get(key))
    plan = shot.get("camera")
    if not isinstance(plan, dict):
        return
    for frame in plan.get("keyframes") or []:
        if not isinstance(frame, dict):
            continue
        for key in ("pos", "look_at"):
            shift(frame.get(key))


def _mark_xz(actor: Mapping[str, Any] | None) -> tuple[float, float] | None:
    if not isinstance(actor, Mapping):
        return None
    start = actor.get("start")
    pos = start.get("pos") if isinstance(start, Mapping) else None
    if isinstance(pos, (list, tuple)) and len(pos) >= 2:
        return float(pos[0]), float(pos[1])
    return None


def _anchor_xz(
    set_doc: Mapping[str, Any] | None, anchor_id: str
) -> tuple[float, float] | None:
    if not isinstance(set_doc, Mapping):
        return None
    anchors = set_doc.get("anchors")
    anchor = anchors.get(anchor_id) if isinstance(anchors, Mapping) else None
    pos = anchor.get("pos") if isinstance(anchor, Mapping) else None
    if isinstance(pos, (list, tuple)) and len(pos) >= 3:
        return float(pos[0]), float(pos[2])
    return None


def _plant_second_scene_on_feet(stage: dict[str, Any]) -> None:
    """Slide the bay under Linlan so the cut keeps the same feet and pelvis.

    The corridor plant is the body that has to continue. Moving her onto the
    bay hero mark jumps both feet and the pelvis by that mark offset.
    """
    segments = stage.get("set_segments")
    if not isinstance(segments, list):
        return
    bay = next(
        (
            item
            for item in segments
            if isinstance(item, dict) and item.get("scene_type") == "anomaly_bay"
        ),
        None,
    )
    if not isinstance(bay, dict):
        return
    actors = stage.get("actors")
    linlan = actors.get("linlan") if isinstance(actors, Mapping) else None
    continued = _mark_xz(linlan if isinstance(linlan, Mapping) else None)
    hero = _anchor_xz(
        bay.get("set") if isinstance(bay.get("set"), Mapping) else None,
        "hero_activity",
    )
    if continued is None or hero is None:
        return
    dx = continued[0] - hero[0]
    dz = continued[1] - hero[1]
    if abs(dx) < 1e-9 and abs(dz) < 1e-9:
        return
    set_doc = bay.get("set")
    if isinstance(set_doc, dict):
        _shift_scene_xz(set_doc, dx, dz)
    shots = stage.get("shots")
    if not isinstance(shots, list):
        return
    for shot in shots:
        if isinstance(shot, dict) and str(shot.get("id", "")).endswith("_second"):
            _shift_shot_xz(shot, dx, dz)


def _costume_id(actor_id: str) -> str:
    return f"{actor_id}_m7_primary_costume"


def _lock_camera(
    shot: dict[str, Any],
    *,
    pos: list[float],
    look: list[float],
    frames: int,
    pos_to: list[float] | None = None,
    look_to: list[float] | None = None,
    mode: str = "dolly",
) -> None:
    """Replace a planned camera with a 36 mm dolly aimed at an explicit subject."""
    start_pos = [float(value) for value in pos]
    start_look = [float(value) for value in look]
    end_pos = [float(value) for value in (pos if pos_to is None else pos_to)]
    end_look = [float(value) for value in (look if look_to is None else look_to)]
    shot["camera_movement"] = mode
    shot["cameras"] = [
        {
            "from": 0,
            "to": int(frames),
            "mode": mode,
            "pos": start_pos,
            "pos_to": end_pos,
            "look_at": start_look,
            "look_to": end_look,
            "focal_length_mm": 36.0,
            "focal_length_to_mm": 36.0,
            "sensor_width_mm": 36.0,
            "sensor_height_mm": 20.25,
            "dof_enabled": False,
        }
    ]
    shot["camera"] = {
        "mode": mode,
        "focal_length_mm": 36.0,
        "sensor_width_mm": 36.0,
        "sensor_height_mm": 20.25,
        "keyframes": [
            {
                "frame": 0,
                "pos": start_pos,
                "look_at": start_look,
                "focal_length_mm": 36.0,
                "sensor_width_mm": 36.0,
                "sensor_height_mm": 20.25,
            },
            {
                "frame": int(frames),
                "pos": end_pos,
                "look_at": end_look,
                "focal_length_mm": 36.0,
                "sensor_width_mm": 36.0,
                "sensor_height_mm": 20.25,
            },
        ],
    }
    _set_physical_lens(shot, 36.0, 36.0, 20.25)


NATURAL_GAIT_MPS = 1.01


def _walk_budget(duration_s: float, ramp_s: float) -> float:
    """Cruise speed of Godot's ramped path, held at the natural walk stride."""
    if duration_s <= 0.05:
        return 0.0
    ramp = min(0.45, max(0.02, float(ramp_s) / float(duration_s)))
    return NATURAL_GAIT_MPS * float(duration_s) * (1.0 - ramp)


def _trim_xz(points: list[list[float]], budget: float) -> list[list[float]]:
    if budget <= 0.05 or len(points) < 2:
        return points
    kept = [points[0]]
    remain = budget
    for nxt in points[1:]:
        dx = float(nxt[0]) - float(kept[-1][0])
        dz = float(nxt[1]) - float(kept[-1][1])
        seg = math.hypot(dx, dz)
        if seg <= 1e-6:
            continue
        if seg <= remain + 1e-4:
            kept.append([float(nxt[0]), float(nxt[1])])
            remain -= seg
            continue
        scale = remain / seg
        kept.append([
            round(float(kept[-1][0]) + dx * scale, 3),
            round(float(kept[-1][1]) + dz * scale, 3),
        ])
        break
    return kept


def _pace_moves(config: dict[str, Any], fps: int) -> None:
    """Shorten walk polylines so the ramped cruise matches ~1.01 m/s."""
    start = config.get("start", [0.0, 0.0])
    cursor = [float(start[0]), float(start[1])]
    for move in config.get("moves") or []:
        if not isinstance(move, dict):
            continue
        duration = (int(move["to"]) - int(move["from"])) / float(fps)
        ramp_s = float(move.get("ramp_s", 0.40))
        move["ramp_s"] = round(ramp_s, 3)
        move["gait"] = "casual"
        budget = _walk_budget(duration, ramp_s)
        polyline = [cursor] + [
            [float(point[0]), float(point[1])] for point in move.get("points") or []
        ]
        trimmed = _trim_xz(polyline, budget)
        if len(trimmed) < 2:
            continue
        move["points"] = [[round(point[0], 3), round(point[1], 3)] for point in trimmed[1:]]
        cursor = [float(trimmed[-1][0]), float(trimmed[-1][1])]


def _push_toward(pos: list[float], look: list[float], meters: float) -> list[float]:
    delta = [float(look[index]) - float(pos[index]) for index in range(3)]
    length = math.sqrt(sum(value * value for value in delta)) or 1.0
    return [round(float(pos[index]) + delta[index] / length * meters, 3) for index in range(3)]


def _lift_corridor_far_end(set_doc: dict[str, Any]) -> None:
    """Raise the far-corridor practicals so the end of a tracking shot stays readable."""
    fixtures = set_doc.setdefault("practical_fixtures", [])
    for fixture in fixtures:
        if not isinstance(fixture, dict):
            continue
        pos = fixture.get("pos") or fixture.get("position") or [0.0, 0.0, 0.0]
        if len(pos) >= 3 and float(pos[2]) <= -1.5:
            fixture["energy"] = round(max(float(fixture.get("energy", 0.4)), 2.4), 3)
            fixture["range"] = round(max(float(fixture.get("range", 4.0)), 8.0), 3)
    fixtures.append({
        "id": "corridor_far_fill",
        "kind": "bulb",
        "pos": [0.0, 1.7, -3.4],
        "size": [0.18, 0.18, 0.18],
        "dir": [0.0, -0.2, 1.0],
        "role": "normal",
        "color": "#D5E4EA",
        "energy": 2.8,
        "range": 7.5,
        "light_kind": "omni",
    })


def _hex_luma(color: object) -> float:
    text = str(color or "").strip().lstrip("#")
    if len(text) != 6:
        return 255.0
    try:
        red = int(text[0:2], 16)
        green = int(text[2:4], 16)
        blue = int(text[4:6], 16)
    except ValueError:
        return 255.0
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _lift_readability(rig: Any) -> None:
    """Keep low-key shots above the QC black-frame floor without blowing highlights."""
    if not isinstance(rig, dict):
        return
    ambient = rig.get("ambient")
    if isinstance(ambient, dict):
        if _hex_luma(ambient.get("color")) < 32:
            ambient["color"] = "#3A4E64"
        if "energy" in ambient:
            ambient["energy"] = round(max(float(ambient["energy"]), 0.46), 3)
    fill = rig.get("fill")
    if isinstance(fill, dict) and "energy" in fill:
        fill["energy"] = round(max(float(fill["energy"]), 0.42), 3)
    background = rig.get("background")
    if isinstance(background, dict):
        if _hex_luma(background.get("color")) < 48:
            background["color"] = "#31485C"
        if "energy" in background:
            background["energy"] = round(max(float(background.get("energy", 0.0)), 0.62), 3)
    tonemap = rig.get("tonemap")
    if isinstance(tonemap, dict) and "exposure" in tonemap:
        exposure = float(tonemap["exposure"])
        if exposure < 1.0:
            tonemap["exposure"] = round(min(1.60, max(exposure * 1.70, 1.45)), 3)
    grade = rig.get("grade")
    if isinstance(grade, dict) and "vignette" in grade:
        grade["vignette"] = round(min(float(grade["vignette"]), 0.16), 3)
    nested = rig.get("shot_lighting")
    if isinstance(nested, dict):
        _lift_readability(nested)


def _lift_stage_exposure(stage: dict[str, Any]) -> None:
    _lift_readability(stage.get("lighting_rig"))
    shot_lighting = stage.get("shot_lighting")
    if isinstance(shot_lighting, dict):
        for rig in shot_lighting.values():
            _lift_readability(rig)
    for shot in stage.get("shots") or []:
        if isinstance(shot, dict):
            _lift_readability(shot.get("shot_lighting"))


def _fit_shot_window(shot: dict[str, Any], start: int, length: int) -> None:
    """Keep camera cuts and keyframes inside one shot-relative window."""
    shot["from"] = int(start)
    shot["frames"] = int(length)
    for camera in shot.get("cameras") or []:
        if isinstance(camera, dict):
            camera["from"] = 0
            camera["to"] = int(length)
    plan = shot.get("camera")
    if isinstance(plan, dict):
        keyframes = plan.get("keyframes")
        if isinstance(keyframes, list) and keyframes:
            if isinstance(keyframes[0], dict):
                keyframes[0]["frame"] = 0
            if len(keyframes) > 1 and isinstance(keyframes[-1], dict):
                keyframes[-1]["frame"] = int(length)


class MotionTestCompiler:
    """Create deterministic stage3d documents for TEST_A through TEST_J."""

    def __init__(self, *, fps: int = 24, emit_asset_warnings: bool = False) -> None:
        self.fps = max(1, int(fps))
        self.emit_asset_warnings = bool(emit_asset_warnings)
        self.style = load_style_template("cinematic_scifi")
        self.set_designer = CinematicSetDesigner()
        self.lighting_director = LightingDirector()
        self.performance_director = PerformanceDirector(fps=self.fps)

    def build_spec(self, test_id: str) -> dict[str, Any]:
        key = str(test_id).strip().upper()
        if key not in MOTION_TESTS:
            raise ValueError(f"Unknown motion test {test_id!r}; expected TEST_A..TEST_J")
        definition = copy.deepcopy(MOTION_TESTS[key])
        duration_s = int(definition["duration_s"])
        total_frames = duration_s * self.fps
        scene_type = str(definition["scene_type"])
        set_doc = self.set_designer.to_stage3d_set(
            scene_type,
            state="normal",
            resolve_asset_paths=True,
        )

        actor_configs, props, events, speech, contracts = self._test_content(
            key, total_frames
        )
        for config in actor_configs.values():
            _pace_moves(config, self.fps)
        if key == "TEST_F":
            _lift_corridor_far_end(set_doc)
        actors = {
            actor_id: self._build_actor(
                actor_id,
                config,
                duration_s=float(duration_s),
                test_id=key,
            )
            for actor_id, config in actor_configs.items()
        }
        actor_positions = {
            actor_id: [float(config["start"][0]), 0.0, float(config["start"][1])]
            for actor_id, config in actor_configs.items()
        }
        actor_end_positions = {
            actor_id: _actor_end_position(config)
            for actor_id, config in actor_configs.items()
        }
        actor_heights = {
            actor_id: float(actor["height_m"]) for actor_id, actor in actors.items()
        }

        shots = self._build_shots(
            key,
            total_frames,
            set_doc,
            actor_positions,
            actor_end_positions,
            actor_heights,
            actor_configs,
        )
        lighting_inputs: list[dict[str, Any]] = []
        for index, shot in enumerate(shots):
            row = copy.deepcopy(shot)
            if key == "TEST_H" and index == 1:
                row["lighting_preset"] = "red_alert"
                row["alert"] = True
            else:
                row["lighting_preset"] = str(
                    set_doc.get("lighting_profile", "cold_industrial")
                )
            lighting_inputs.append(row)
        lighting_plan = self.lighting_director.plan_scene_lighting(
            set_doc, lighting_inputs, self.style
        )
        for shot in shots:
            shot["shot_lighting"] = lighting_plan["by_shot"][shot["id"]]

        continuity: dict[str, Any] = {}
        if key == "TEST_J":
            linlan = actors["linlan"]
            identity_material = (
                f"{linlan.get('model', '')}|{linlan['look']['costume_id']}|"
                f"{linlan.get('height_m')}"
            )
            continuity = {
                "segments": [
                    {"set": "corridor", "from": 0, "to": total_frames // 2},
                    {
                        "set": "anomaly_bay",
                        "from": total_frames // 2,
                        "to": total_frames,
                    },
                ],
                "actor_id": "linlan",
                "model": linlan.get("model", ""),
                "costume_id": linlan["look"]["costume_id"],
                "identity_hash": hashlib.sha256(
                    identity_material.encode("utf-8")
                ).hexdigest(),
                "locked_fields": ["model", "costume_id", "height_m"],
            }

        stage = {
            "version": 1,
            "renderer": "godot3d",
            "production_profile": "cinematic",
            "style_bible": copy.deepcopy(self.style),
            "width": 1280,
            "height": 720,
            "fps": self.fps,
            "total_frames": total_frames,
            "camera_sensor_width_mm": 36.0,
            "camera_sensor_height_mm": 20.25,
            "title": f"{key} · {definition['title']}",
            "scene_type": scene_type,
            "set": set_doc,
            "lighting_profile": str(
                set_doc.get("lighting_profile", "cold_industrial")
            ),
            "lighting_rig": lighting_plan["scene_rig"],
            "shot_lighting": lighting_plan["by_shot"],
            "actors": actors,
            "props": props,
            "shots": shots,
            "speech": speech,
            "captions": [],
            "events": events,
            "intentional_holds": (
                [{"from": 36, "to": 156, "reason": "device observation"}]
                if key == "TEST_D"
                else (
                    [{"from": 18, "to": 108, "reason": "alert observation hold"}]
                    if key == "TEST_H"
                    else []
                )
            ),
            "motion_test": {
                "spec": "M7.16",
                "test_id": key,
                "duration_s": duration_s,
                "requirements": definition["requirements"],
                "interaction_contracts": contracts,
                "continuity": continuity,
                "static_idle_loops_forbidden": key in {"TEST_B", "TEST_C", "TEST_G"},
                "sound_cues": (
                    [
                        {
                            "id": "red_alert_tone",
                            "frame": total_frames // 2,
                            "synced_event": "red_alert",
                        }
                    ]
                    if key == "TEST_H"
                    else []
                ),
            },
            "meta": {
                "spec": "M7.16",
                "test_id": key,
                "review_frames": self.sample_frames(total_frames),
                "identity_continuity": continuity,
            },
        }
        if key == "TEST_J":
            stage["set_segments"] = [
                {
                    "id": f"test_j_{segment['set']}",
                    "from": int(segment["from"]),
                    "to": int(segment["to"]),
                    "scene_type": str(segment["set"]),
                    "set": self.set_designer.to_stage3d_set(
                        str(segment["set"]),
                        state="normal",
                        resolve_asset_paths=True,
                    ),
                }
                for segment in continuity["segments"]
            ]
            _plant_second_scene_on_feet(stage)
        _lift_stage_exposure(stage)
        return {
            "version": 1,
            "spec": "M7.16",
            "id": key,
            "duration_s": duration_s,
            "title": definition["title"],
            "requirements": definition["requirements"],
            "outputs": {
                "mp4": f"{key}.mp4",
                "contact_strip": "contact_strip.png",
                "qc_report": "qc_report.json",
                "interaction_audit": "interaction_audit.json",
                "cpu_render_fps": "cpu_render_fps.json",
                "summary_markdown": "SUMMARY.md",
            },
            "stage3d": stage,
        }

    compile = build_spec
    generate_spec = build_spec
    get_test_spec = build_spec

    def build_stage(self, test_id: str) -> dict[str, Any]:
        return copy.deepcopy(self.build_spec(test_id)["stage3d"])

    def build_all_specs(self) -> dict[str, dict[str, Any]]:
        return {test_id: self.build_spec(test_id) for test_id in TEST_IDS}

    generate_all = build_all_specs

    @staticmethod
    def sample_frames(total_frames: int) -> list[int]:
        return sorted(
            {
                0,
                max(0, total_frames // 4),
                max(0, total_frames // 2),
                max(0, total_frames * 3 // 4),
                max(0, total_frames - 1),
            }
        )

    def _build_actor(
        self,
        actor_id: str,
        config: Mapping[str, Any],
        *,
        duration_s: float,
        test_id: str,
    ) -> dict[str, Any]:
        persona = self.performance_director.persona(actor_id)
        selected = select_character_asset(
            actor_id, emit_warning=self.emit_asset_warnings
        )
        persona_defaults = self.performance_director.persona_defaults(actor_id)
        intent = str(config.get("intent", "idle_observe"))
        partner = str(config.get("partner", "")) or None
        prop_id = str(config.get("prop_id", "")) or None
        plan = self.performance_director.plan(
            actor_id,
            intent,
            persona_id=actor_id,
            duration_s=duration_s,
            target_id=str(config.get("target_id", "scene_focus")),
            partner_id=partner,
            prop_id=prop_id,
            shot_id=f"{test_id.lower()}_master",
            scene_id=str(MOTION_TESTS[test_id]["scene_type"]),
            intensity=float(config.get("intensity", 0.75)),
            role=str(config.get("role", "")) or None,
        )
        start = config.get("start", [0.0, 0.0])
        plan["locomotion"] = {
            "translation_source": "trajectory",
            "foot_lock": True,
        }
        actor = {
            "name": str(persona.get("display_name", actor_id)),
            "persona_id": actor_id,
            "persona": actor_id,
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
            "animation": {
                "library": ANIMATION_LIBRARY.resolve().as_posix()
                if ANIMATION_LIBRARY.is_file()
                else "",
                "root_motion_library": ROOT_MOTION_LIBRARY.resolve().as_posix()
                if ROOT_MOTION_LIBRARY.is_file()
                else "",
                "extra_libraries": [
                    DRAMATIC_LIBRARY.resolve().as_posix()
                ]
                if DRAMATIC_LIBRARY.is_file()
                else [],
                "sources": ["library", "own"],
            },
            "look": {
                "costume_id": _costume_id(actor_id),
                "preserve_materials": True,
            },
            "start": {
                "pos": [float(start[0]), float(start[1])],
                "yaw_deg": float(config.get("yaw_deg", 0.0)),
            },
            "moves": copy.deepcopy(config.get("moves", [])),
            "facing": copy.deepcopy(
                config.get(
                    "facing",
                    ([{"from": 0, "target": partner}] if partner else []),
                )
            ),
            "emotions": copy.deepcopy(
                config.get(
                    "emotions",
                    [
                        {
                            "from": 0,
                            "to": int(duration_s * self.fps),
                            "emotion": str(
                                persona.get("default_expression", "neutral")
                            ),
                            "intensity": 0.7,
                        }
                    ],
                )
            ),
            "clips": copy.deepcopy(config.get("clips", [])),
            "reaches": copy.deepcopy(config.get("reaches", [])),
            "nods": copy.deepcopy(config.get("nods", [])),
            "dramatic_actions": copy.deepcopy(
                config.get("dramatic_actions", [])
            ),
            "performance_plan": plan,
            "performance_plans": [plan]
            + copy.deepcopy(config.get("additional_plans", [])),
            "persona_defaults": persona_defaults,
            "capabilities": {
                "tier": "TIER_A",
                "has_fingers": True,
                "blendshapes": True,
            },
        }
        if actor["moves"]:
            distance = 0.0
            previous = [float(start[0]), float(start[1])]
            for move in actor["moves"]:
                for point in move.get("points", []):
                    distance += math.hypot(
                        float(point[0]) - previous[0],
                        float(point[1]) - previous[1],
                    )
                    previous = [float(point[0]), float(point[1])]
            actor["locomotion_velocity_profile"] = (
                self.performance_director.velocity_profile(
                    actor_id,
                    duration_s=max(duration_s * 0.75, 1.0),
                    distance_m=distance,
                )
            )
        return actor

    def _test_content(
        self, test_id: str, total: int
    ) -> tuple[
        dict[str, dict[str, Any]],
        dict[str, Any],
        list[dict[str, Any]],
        list[dict[str, Any]],
        dict[str, Any],
    ]:
        actors: dict[str, dict[str, Any]] = {}
        props: dict[str, Any] = {}
        events: list[dict[str, Any]] = []
        speech: list[dict[str, Any]] = []
        contracts: dict[str, Any] = {}
        if test_id == "TEST_A":
            actors["linlan"] = {
                "start": [0.0, 6.2],
                "yaw_deg": 180.0,
                "intent": "cautiously_approach_device",
                "target_id": "stop_mark",
                "moves": [
                    {
                        "from": 8,
                        "to": total - 42,
                        "points": [[0.0, 2.0], [0.0, -1.2]],
                        "gait": "brisk",
                        "ramp_s": 0.65,
                    }
                ],
                "facing": [
                    {"from": 0, "point": [0.0, -1.2]},
                    {"from": total - 38, "yaw_deg": 90.0},
                ],
                "clips": [],
            }
            contracts["locomotion"] = {
                "ease_in": True,
                "decelerate_frames": [total - 58, total - 42],
                "step_turn_frames": [total - 38, total - 22],
                "no_foot_slide_m": 0.020,
            }
        elif test_id == "TEST_B":
            listen = self.performance_director.plan(
                "dr_su",
                "dialogue_listen",
                persona_id="dr_su",
                duration_s=10,
                partner_id="chen",
                shot_id="test_b_master",
                scene_id="med_lab",
            )
            speak = self.performance_director.plan(
                "dr_su",
                "dialogue_speak",
                persona_id="dr_su",
                duration_s=4,
                partner_id="chen",
                shot_id="test_b_master",
                scene_id="med_lab",
                role="speaker",
            )
            actors["chen"] = {
                "start": [0.05, -0.55],
                "yaw_deg": 90.0,
                "intent": "dialogue_speak",
                "partner": "dr_su",
                "role": "speaker",
                "facing": [{"from": 0, "target": "dr_su"}],
            }
            actors["dr_su"] = {
                "start": [2.65, -0.75],
                "yaw_deg": -90.0,
                "intent": "dialogue_listen",
                "partner": "chen",
                "facing": [{"from": 0, "target": "chen"}],
                "nods": [
                    {"from": 58, "to": 72, "rate": 1.4},
                    {"from": 154, "to": 168, "rate": 1.2},
                ],
                "emotions": [
                    {
                        "from": 0,
                        "to": 120,
                        "emotion": "attentive",
                        "intensity": 0.65,
                    },
                    {
                        "from": 120,
                        "to": total,
                        "emotion": "concerned",
                        "intensity": 0.82,
                    },
                ],
                "additional_plans": [speak],
            }
            speech = [
                {
                    "from": 24,
                    "to": 116,
                    "actor": "chen",
                    "emotion": "focused",
                    "listener_emotion": "attentive",
                },
                {
                    "from": 134,
                    "to": 218,
                    "actor": "dr_su",
                    "emotion": "concerned",
                    "listener_emotion": "considering",
                },
            ]
            contracts["dialogue"] = {
                "speaker_static_idle_forbidden": True,
                "listener_static_idle_forbidden": True,
                "listener_micro_reactions": True,
            }
        elif test_id == "TEST_C":
            handoff = self.performance_director.build_handoff_timeline(
                giver_id="chen",
                receiver_id="dr_su",
                prop_id="spare_sensor",
                start_frame=62,
                duration_frames=112,
            )
            # 0.90 m apart, inside the 0.85–0.95 m band, facing each other.
            actors["chen"] = {
                "start": [0.4, 1.0],
                "yaw_deg": 90.0,
                "intent": "handoff_module",
                "partner": "dr_su",
                "prop_id": "spare_sensor",
            }
            actors["dr_su"] = {
                "start": [0.4 + 0.90, 1.0],
                "yaw_deg": -90.0,
                "intent": "handoff_module",
                "partner": "chen",
                "prop_id": "spare_sensor",
            }
            action = handoff["prop_timeline"]
            props["spare_sensor"] = {
                "kind": "sensor",
                "entity_role": "spare_sensor",
                "model": SENSOR_MODEL.resolve().as_posix()
                if SENSOR_MODEL.is_file()
                else "",
                "timeline": [
                    {
                        "from": 0,
                        "to": action["from"],
                        "action": "held",
                        "actor": "chen",
                        "side": "right",
                    },
                    action,
                    {
                        "from": action["to"],
                        "to": total,
                        "action": "held",
                        "actor": "dr_su",
                        "side": "right",
                    },
                ],
            }
            contracts["handoff"] = handoff
        elif test_id == "TEST_D":
            actors["linlan"] = {
                # Authored workstation_operator mark, facing the containment console.
                "start": [3.18, 3.05],
                "yaw_deg": 145.0,
                "intent": "operate_device",
                "target_id": "containment_console",
                "facing": [{"from": 0, "point": [3.8, 1.55]}],
                "dramatic_actions": [
                    {
                        "from": 42,
                        "to": 142,
                        "action_id": "operate_console",
                        "base_clip": "Mocap_Operate_Console",
                        "one_shot": True,
                        "intensity": 0.8,
                        "target": "containment_console",
                    }
                ],
            }
            events = [
                {
                    "type": "device_operating",
                    "from": 54,
                    "to": 122,
                    "intensity": 0.75,
                    "target": "containment_console",
                },
                {
                    "type": "array_restore",
                    "from": 122,
                    "to": total,
                    "intensity": 1.0,
                    "target": "containment_console",
                },
            ]
            contracts["causal_state"] = {
                "before": "cyan_nominal",
                "contact_frame": 92,
                "after_frame": 122,
                "after": "device_active",
                "pre_contact_prop_movement_forbidden": True,
            }
        elif test_id == "TEST_E":
            actors["linlan"] = {
                "start": [0.0, 1.0],
                "yaw_deg": 180.0,
                "intent": "startled_recoil",
                "target_id": "anomaly_core",
                "moves": [
                    {
                        "from": 42,
                        "to": 72,
                        "points": [[0.0, 1.85]],
                        "gait": "feminine",
                        "ramp_s": 0.25,
                    }
                ],
                "emotions": [
                    {
                        "from": 0,
                        "to": 36,
                        "emotion": "focused",
                        "intensity": 0.65,
                    },
                    {
                        "from": 36,
                        "to": 92,
                        "emotion": "surprised",
                        "intensity": 1.0,
                    },
                    {
                        "from": 92,
                        "to": total,
                        "emotion": "alert",
                        "intensity": 0.85,
                    },
                ],
                "dramatic_actions": [
                    {
                        "from": 34,
                        "to": 94,
                        "action_id": "startle_recoil",
                        "base_clip": "idle",
                        "one_shot": True,
                        "intensity": 0.95,
                        "target": "anomaly_core",
                    }
                ],
            }
            events = [
                {
                    "type": "sensor_error",
                    "from": 34,
                    "to": total,
                    "intensity": 0.85,
                    "target": "anomaly_core",
                }
            ]
            contracts["reaction"] = {
                "startle_frame": 36,
                "recoil_backstep": [42, 72],
                "alert_stance_from": 92,
            }
        elif test_id == "TEST_F":
            actors["linlan"] = {
                "start": [0.0, 6.4],
                "yaw_deg": 180.0,
                "intent": "cautiously_approach_device",
                "target_id": "far_airlock",
                "moves": [
                    {
                        "from": 8,
                        "to": total - 18,
                        "points": [[0.0, 0.0], [0.0, -4.8]],
                        "gait": "brisk",
                        "ramp_s": 0.55,
                    }
                ],
            }
            contracts["camera"] = {
                "mode": "follow",
                "motivation": "track_moving_protagonist",
                "subject": "linlan",
            }
        elif test_id == "TEST_G":
            combat = self.performance_director.build_combat_timeline(
                attacker_id="chen",
                defender_id="linlan",
                start_frame=58,
                duration_frames=116,
                minimum_separation_m=0.9,
            )
            actors["chen"] = {
                "start": [-0.6, 2.4],
                "yaw_deg": 90.0,
                "intent": "combat_clash",
                "partner": "linlan",
                "dramatic_actions": [
                    {
                        "from": 58,
                        "to": 175,
                        "action_id": "telegraphed_strike",
                        "base_clip": "Accuse_Point_Hard",
                        "one_shot": True,
                        "intensity": 0.85,
                        "target": "linlan",
                    }
                ],
            }
            actors["linlan"] = {
                "start": [0.6, 2.4],
                "yaw_deg": -90.0,
                "intent": "combat_clash",
                "partner": "chen",
                "moves": [
                    {
                        "from": combat["impact_frame"] + 1,
                        "to": combat["impact_frame"] + 30,
                        "points": [[1.55, 2.6]],
                        "gait": "feminine",
                        "ramp_s": 0.2,
                    }
                ],
                "dramatic_actions": [
                    {
                        "from": 72,
                        "to": 186,
                        "action_id": "combat_block_recoil",
                        "base_clip": "Interrupt_Hand_Stop",
                        "one_shot": True,
                        "intensity": 0.9,
                        "target": "chen",
                    }
                ],
            }
            contracts["combat"] = combat
        elif test_id == "TEST_H":
            actors["director_zhou"] = {
                "start": [0.0, 1.55],
                "yaw_deg": 180.0,
                "intent": "idle_observe",
                "target_id": "hero_anomaly_core",
                "emotions": [
                    {
                        "from": 0,
                        "to": total // 2,
                        "emotion": "stern",
                        "intensity": 0.55,
                    },
                    {
                        "from": total // 2,
                        "to": total,
                        "emotion": "alert",
                        "intensity": 0.85,
                    },
                ],
            }
            events = [
                {
                    "type": "red_alert",
                    "from": total // 2,
                    "to": total,
                    "intensity": 1.0,
                    "target": "scene",
                }
            ]
            contracts["alert_transition"] = {
                "frame": total // 2,
                "before": "#44C8E2",
                "after": "#EF4237",
                "sync": ["lights", "emissive", "red_alert_tone"],
            }
        elif test_id == "TEST_I":
            actors["director_zhou"] = {
                "start": [-3.45, -2.05],
                "yaw_deg": 0.0,
                "intent": "stand_from_seat",
                "target_id": "command_table",
                "clips": [
                    {"from": 0, "to": 72, "clip": "sit_idle"},
                ],
                "moves": [
                    {
                        "from": 72,
                        "to": total - 18,
                        "points": [[-2.2, 1.55], [0.0, 1.55]],
                        "gait": "confident",
                        "ramp_s": 0.5,
                    }
                ],
                "dramatic_actions": [
                    {
                        "from": 26,
                        "to": 74,
                        "action_id": "stand_from_seat",
                        "base_clip": "idle",
                        "one_shot": True,
                        "intensity": 0.7,
                        "target": "command_table",
                    }
                ],
            }
            contracts["rise"] = {
                "anticipation_frames": [26, 34],
                "weight_transfer_frames": [34, 72],
                "walk_from": 72,
            }
        else:  # TEST_J
            actors["linlan"] = {
                "start": [0.0, 1.0],
                "yaw_deg": 180.0,
                "intent": "idle_observe",
                "target_id": "scene_focus",
            }
            contracts["continuity"] = {
                "sets": ["corridor", "anomaly_bay"],
                "cut_frame": total // 2,
                "preserve": ["model", "costume_id", "height_m", "persona_id"],
            }
        return actors, props, events, speech, contracts

    def _build_shots(
        self,
        test_id: str,
        total: int,
        set_doc: Mapping[str, Any],
        actor_positions: Mapping[str, list[float]],
        actor_end_positions: Mapping[str, list[float]],
        actor_heights: Mapping[str, float],
        actor_configs: Mapping[str, Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        ids = list(actor_positions)
        preferred = {
            "TEST_A": "tracking",
            "TEST_B": "two_shot",
            "TEST_C": "two_shot",
            "TEST_D": "medium",
            "TEST_E": "medium",
            "TEST_F": "tracking",
            "TEST_G": "wide",
            "TEST_H": "wide",
            "TEST_I": "tracking",
            "TEST_J": "wide",
        }[test_id]
        beat = {
            "beat_id": test_id.lower(),
            "frames": total,
            "duration": total / self.fps,
            "speaker": ids[0] if ids else "",
            "listener": ids[1] if len(ids) > 1 else "",
            "action": (
                "walk"
                if test_id in {"TEST_A", "TEST_F", "TEST_I"}
                else ("handoff" if test_id == "TEST_C" else "act")
            ),
            "emotion": "surprised" if test_id == "TEST_E" else "focused",
            "narrative_importance": 0.85,
            "preferred_shot": preferred,
            "actor_positions": actor_positions,
            "actor_end_positions": actor_end_positions,
            "actor_heights": actor_heights,
            "description": MOTION_TESTS[test_id]["title"],
        }
        if test_id == "TEST_C":
            giver_pos = actor_positions.get("chen", [0.0, 0.0, 0.0])
            receiver_pos = actor_positions.get("dr_su", [0.0, 0.0, 0.0])
            beat["prop_event"] = {
                "event": "handoff",
                "prop_id": "spare_sensor",
                "position": [
                    (float(giver_pos[0]) + float(receiver_pos[0])) * 0.5,
                    1.12,
                    (float(giver_pos[2]) + float(receiver_pos[2])) * 0.5,
                ],
            }
        director = CinematicDirector(fps=self.fps)
        shot = director.plan_beat(beat, start_frame=0, layout=set_doc)
        shot["id"] = f"{test_id.lower()}_master"
        _set_physical_lens(shot, 36.0, 36.0, 20.25)
        if test_id == "TEST_F":
            shot["camera_movement"] = "follow"
            shot["cameras"] = [
                {
                    "from": 0,
                    "to": total,
                    "mode": "follow",
                    "actor": "linlan",
                    "offset": [0.35, 1.65, 1.15],
                    "offset_to": [-0.2, 1.6, 1.05],
                    "look_offset": [0.0, 1.2, -0.55],
                    "look_offset_to": [0.0, 1.22, -0.7],
                    "smooth": 0.2,
                    "focal_length_mm": 36.0,
                    "focal_length_to_mm": 36.0,
                    "sensor_width_mm": 36.0,
                    "sensor_height_mm": 20.25,
                    "dof_enabled": False,
                }
            ]
        if test_id == "TEST_I":
            # The diagonal dolly looks along the chord while the path bends, so
            # Zhou walks out of the 36 mm frame. Follow the actor instead.
            shot["camera_movement"] = "follow"
            shot["cameras"] = [
                {
                    "from": 0,
                    "to": total,
                    "mode": "follow",
                    "actor": "director_zhou",
                    "offset": [2.6, 1.7, -1.8],
                    "offset_to": [2.2, 1.65, -1.4],
                    "look_offset": [0.0, 1.2, 0.35],
                    "look_offset_to": [0.0, 1.25, 0.45],
                    "smooth": 0.18,
                    "focal_length_mm": 36.0,
                    "focal_length_to_mm": 36.0,
                    "sensor_width_mm": 36.0,
                    "sensor_height_mm": 20.25,
                    "dof_enabled": False,
                }
            ]
        if test_id == "TEST_D":
            # 36 mm view that keeps the operator, console, and anomaly core in frame.
            # A 0.12 m push keeps the device-observation hold from reading as a dead frame.
            start = [4.6, 1.85, 4.7]
            look = [2.4, 1.35, 1.2]
            _lock_camera(
                shot,
                pos=start,
                look=look,
                pos_to=_push_toward(start, look, 0.12),
                frames=total,
            )
        if test_id == "TEST_H":
            # Wide so the cyan-to-red change is a lighting cut. A 0.12 m push-in
            # keeps the observation from registering as a frozen frame.
            # Zhou stands at z=1.55; the core emissive is at z=-0.6. Both sit inside 36 mm.
            start = [2.6, 1.9, 4.15]
            look = [0.0, 1.45, 0.45]
            _lock_camera(
                shot,
                pos=start,
                look=look,
                pos_to=_push_toward(start, look, 0.12),
                frames=total,
            )
        if test_id in {"TEST_H", "TEST_J"}:
            split = total // 2
            first = copy.deepcopy(shot)
            second = copy.deepcopy(shot)
            first["id"] = f"{test_id.lower()}_first"
            second["id"] = f"{test_id.lower()}_second"
            _fit_shot_window(first, 0, split)
            _fit_shot_window(second, split, total - split)
            if test_id == "TEST_J":
                first["description"] = "Linlan in corridor"
                second["description"] = "Linlan in anomaly bay, identity locked"
                # The corridor wide looks through the bay core. Re-aim at the hero mark.
                _lock_camera(
                    second,
                    pos=[1.35, 1.7, 3.45],
                    look=[0.0, 1.22, 1.25],
                    frames=total - split,
                )
            return [first, second]
        return [shot]


def generate_motion_test_specs(
    *, fps: int = 24, emit_asset_warnings: bool = False
) -> dict[str, dict[str, Any]]:
    return MotionTestCompiler(
        fps=fps, emit_asset_warnings=emit_asset_warnings
    ).build_all_specs()


build_motion_test_specs = generate_motion_test_specs


def _godot_movie_command(
    godot: Path, stage: Mapping[str, Any], movie: Path
) -> list[str]:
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
        "--write-movie",
        str(movie),
        "res://player/main.tscn",
    ]


def _ffmpeg() -> str:
    from renderer.mux import ffmpeg_executable

    return ffmpeg_executable()


def _write_test_audio(
    path: Path,
    duration_s: float,
    *,
    alert_at_s: float | None = None,
) -> None:
    rate = 48000
    count = int(round(duration_s * rate))
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        chunk = bytearray()
        for index in range(count):
            value = 0
            if alert_at_s is not None:
                t = index / rate
                age = t - alert_at_s
                if 0.0 <= age <= 0.55:
                    envelope = min(1.0, age / 0.025) * math.exp(-age * 2.8)
                    value = int(
                        math.sin(age * math.tau * 880.0) * envelope * 9000
                    )
            chunk.extend(int(value).to_bytes(2, "little", signed=True))
            chunk.extend(int(value).to_bytes(2, "little", signed=True))
            if len(chunk) >= 65536:
                handle.writeframesraw(chunk)
                chunk.clear()
        if chunk:
            handle.writeframesraw(chunk)


def _encode_mp4(movie: Path, audio: Path, output: Path) -> None:
    completed = subprocess.run(
        [
            _ffmpeg(),
            "-y",
            "-i",
            str(movie),
            "-i",
            str(audio),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "16",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-shortest",
            str(output),
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode != 0 or not output.is_file():
        raise RuntimeError(f"ffmpeg MP4 encode failed: {(completed.stderr or '')[-500:]}")


def _encode_segmented_mp4(
    movies: list[Path], audio: Path, output: Path
) -> None:
    if len(movies) < 2:
        _encode_mp4(movies[0], audio, output)
        return
    command = [_ffmpeg(), "-y"]
    for movie in movies:
        command.extend(["-i", str(movie)])
    command.extend(["-i", str(audio)])
    video_inputs = "".join(f"[{index}:v:0]" for index in range(len(movies)))
    command.extend(
        [
            "-filter_complex",
            f"{video_inputs}concat=n={len(movies)}:v=1:a=0[v]",
            "-map",
            "[v]",
            "-map",
            f"{len(movies)}:a:0",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "16",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-shortest",
            str(output),
        ]
    )
    completed = subprocess.run(
        command,
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode != 0 or not output.is_file():
        raise RuntimeError(
            f"ffmpeg segmented MP4 encode failed: {(completed.stderr or '')[-500:]}"
        )


def _godot_locked(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in _LOCK_MARKERS)


def _telemetry_rows(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = payload.get("frames", [])
    if isinstance(raw, dict):
        rows: list[dict[str, Any]] = []
        for key, value in raw.items():
            if isinstance(value, dict):
                row = dict(value)
                row.setdefault("frame", int(key))
                rows.append(row)
        raw = rows
    if not isinstance(raw, list):
        return []
    indexed: dict[int, dict[str, Any]] = {}
    for row in raw:
        if isinstance(row, dict):
            indexed[int(row.get("frame", 0))] = row
    return [indexed[key] for key in sorted(indexed)]


def _worst_stance_slide(telemetry: Mapping[str, Any]) -> str:
    history: dict[tuple[str, str], tuple[int, float, float]] = {}
    worst = -1.0
    detail = "no planted-foot sample"
    for row in _telemetry_rows(telemetry):
        frame = int(row.get("frame", 0))
        actors = row.get("actors")
        if not isinstance(actors, dict):
            continue
        for actor_id, actor in actors.items():
            if not isinstance(actor, dict):
                continue
            for side in ("left", "right"):
                foot = actor.get(f"{side}_foot")
                key = (str(actor_id), side)
                if not isinstance(foot, (list, tuple)) or len(foot) < 3:
                    history.pop(key, None)
                    continue
                height = float(foot[1])
                if height > _PLANTED_Y_M + 1e-6:
                    history.pop(key, None)
                    continue
                point = (float(foot[0]), float(foot[2]))
                previous = history.get(key)
                history[key] = (frame, point[0], point[1])
                if previous is None:
                    continue
                delta_frames = frame - previous[0]
                if delta_frames <= 0:
                    continue
                distance = math.hypot(
                    point[0] - previous[1], point[1] - previous[2]
                ) / delta_frames
                if distance > worst:
                    worst = distance
                    detail = (
                        f"stance slide {distance * 1000:.1f} mm/frame "
                        f"(frame {frame}, {side}, {actor_id})"
                    )
    return detail


def _worst_checked_contact(test_dir: Path) -> str:
    """Max gap QC actually scores, not the distance before a handoff starts."""
    stage_path = test_dir / "stage3d.json"
    telemetry_path = test_dir / "qc_telemetry.json"
    if not stage_path.is_file() or not telemetry_path.is_file():
        return ""
    from tools.qc_pipeline import (  # noqa: WPS433
        _float_or_none,
        _frame_owners,
        _interaction_label,
        _small_prop_ids,
        _truthy,
    )

    stage = json.loads(stage_path.read_text(encoding="utf-8"))
    telemetry = json.loads(telemetry_path.read_text(encoding="utf-8"))
    if not isinstance(stage, dict) or not isinstance(telemetry, dict):
        return ""
    rows = _telemetry_rows(telemetry)
    small_props = _small_prop_ids(stage, rows)
    prior_owners: dict[str, tuple[str, ...]] = {}
    worst = -1.0
    detail = ""
    for row in rows:
        frame = int(row.get("frame", 0))
        props = row.get("props")
        if not isinstance(props, dict):
            continue
        for prop_id, record in props.items():
            if prop_id not in small_props or not isinstance(record, dict):
                continue
            owner = _frame_owners(record)
            owner_tuple = tuple(owner)
            previous_owner = prior_owners.get(str(prop_id))
            owner_changed = (
                previous_owner is not None
                and owner_tuple != previous_owner
                and bool(owner_tuple)
            )
            prior_owners[str(prop_id)] = owner_tuple
            phase = _interaction_label(record)
            samples: list[tuple[str, float]] = []
            hand_gap = _float_or_none(
                record.get(
                    "hand_gap_m",
                    record.get("hand_to_prop_m", record.get("contact_error_m")),
                )
            )
            if owner and hand_gap is not None and hand_gap >= 0.0:
                samples.append(("owner hand", hand_gap))
            at_contact = (
                owner_changed
                or phase in {"mutual_contact", "lock_contact"}
                or _truthy(record.get("contact_verified"))
                or _truthy(record.get("contact_done"))
            )
            if at_contact:
                for label, key in (
                    ("giver hand", "giver_hand_to_prop_m"),
                    ("receiver hand", "receiver_hand_to_prop_m"),
                ):
                    value = _float_or_none(record.get(key))
                    if value is not None and value >= 0.0:
                        samples.append((label, value))
            socket = _float_or_none(
                record.get("socket_insert_error_m", record.get("socket_error_m"))
            )
            if socket is not None and socket >= 0.0 and _truthy(record.get("inserted", record.get("socket_locked", False))):
                samples.append(("socket", socket))
            for label, gap in samples:
                if gap > worst:
                    worst = gap
                    detail = f"contact {gap * 1000:.1f} mm ({label}, frame {frame}, {prop_id})"
    return detail


def _measurement_text(test_dir: Path) -> str:
    stance = "no planted-foot sample"
    telemetry_path = test_dir / "qc_telemetry.json"
    if telemetry_path.is_file():
        telemetry = json.loads(telemetry_path.read_text(encoding="utf-8"))
        if isinstance(telemetry, dict):
            stance = _worst_stance_slide(telemetry)
    contact = _worst_checked_contact(test_dir)
    if contact and stance != "no planted-foot sample":
        return f"{stance}; {contact}"
    return contact or stance


def _existing_qc_rows(path: Path) -> dict[str, tuple[str, str]]:
    rows: dict[str, tuple[str, str]] = {}
    if not path.is_file():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) < 3 or cells[0] not in MOTION_TESTS:
            continue
        rows[cells[0]] = (cells[1], cells[2])
    return rows


def _write_motion_qc(output_root: Path, test_ids: Iterable[str]) -> Path:
    root = Path(output_root)
    path = root / "MOTION_QC.md"
    rows = _existing_qc_rows(path)
    for test_id in test_ids:
        test_dir = root / test_id
        report_path = test_dir / "qc_report.json"
        status = "MISSING"
        if report_path.is_file():
            report = json.loads(report_path.read_text(encoding="utf-8"))
            if isinstance(report, dict):
                status = str(report.get("status") or "MISSING")
        measurement = (
            _measurement_text(test_dir) if test_dir.is_dir() else "not rendered"
        )
        rows[str(test_id)] = (status, measurement)
    lines = [
        "# Motion QC",
        "",
        "Cinematic stance slide stays at 20 mm per planted frame. "
        "Hand and socket contact stay at 15 mm.",
        "Status is the QC report for that test. FAIL rows were not edited.",
        "",
        "| Test | Status | Worst stance slide or contact |",
        "| --- | --- | --- |",
    ]
    for test_id in TEST_IDS:
        status, measurement = rows.get(test_id, ("MISSING", "not rendered"))
        lines.append(f"| {test_id} | {status} | {measurement} |")
    lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def _merge_motion_summary(path: Path, summary: dict[str, Any]) -> dict[str, Any]:
    """Keep rows from tests this run did not render."""
    existing: dict[str, dict[str, Any]] = {}
    if path.is_file():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            payload = {}
        if isinstance(payload, dict):
            for row in payload.get("tests") or []:
                if isinstance(row, dict) and str(row.get("id")) in MOTION_TESTS:
                    existing[str(row["id"])] = row
    for row in summary.get("tests") or []:
        if isinstance(row, dict) and str(row.get("id")) in MOTION_TESTS:
            existing[str(row["id"])] = row
    ordered = [existing[test_id] for test_id in TEST_IDS if test_id in existing]
    summary["tests"] = ordered
    if summary.get("status") != "COMPILED":
        summary["status"] = (
            "PASS"
            if ordered and all(row.get("status") == "PASS" for row in ordered)
            else "FAIL"
        )
    return summary


def _render_stage_movie(
    stage: Mapping[str, Any],
    *,
    stage_path: Path,
    out_dir: Path,
    movie: Path,
    executable: Path,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], float]:
    _write_json(stage_path, stage)
    result_path = out_dir / "stage-result.json"
    telemetry_path = out_dir / "qc_telemetry.json"
    env = os.environ.copy()
    env.update(
        {
            "STAGE_JSON": stage_path.as_posix(),
            "STAGE_RESULT_JSON": result_path.as_posix(),
            "STAGE_TELEMETRY_JSON": telemetry_path.as_posix(),
            "STAGE_SAMPLE_FRAMES": "",
            "STAGE_SAMPLE_DIR": (out_dir / "review").as_posix(),
        }
    )
    retries_left = _LOCK_RETRIES
    while True:
        started = time.perf_counter()
        log_path = out_dir / "godot_movie.log"
        with log_path.open("w", encoding="utf-8", errors="replace") as log:
            completed = subprocess.run(
                _godot_movie_command(executable, stage, movie),
                cwd=ROOT,
                env=env,
                check=False,
                stdout=log,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        wall = time.perf_counter() - started
        movie_bytes = movie.stat().st_size if movie.is_file() else 0
        log_text = ""
        if log_path.is_file():
            log_text = log_path.read_text(encoding="utf-8", errors="replace")
        if completed.returncode == 0 and movie_bytes >= 1024:
            break
        if _godot_locked(log_text) and retries_left > 0:
            print(
                f"Godot is locked; waiting {_LOCK_WAIT_S}s "
                f"({retries_left} retries left)",
                flush=True,
            )
            time.sleep(_LOCK_WAIT_S)
            retries_left -= 1
            continue
        raise RuntimeError(
            f"Godot failed {stage.get('title', stage_path.stem)}: "
            f"exit {completed.returncode}, movie {movie_bytes} bytes. {log_text[-800:]}"
        )
    result = (
        json.loads(result_path.read_text(encoding="utf-8"))
        if result_path.is_file()
        else {}
    )
    if not result.get("completed"):
        raise RuntimeError(f"Godot did not complete {stage_path}")
    telemetry = (
        json.loads(telemetry_path.read_text(encoding="utf-8"))
        if telemetry_path.is_file()
        else {"version": 1, "frames": []}
    )
    audit_path = out_dir / "interaction_audit.json"
    audit = (
        json.loads(audit_path.read_text(encoding="utf-8"))
        if audit_path.is_file()
        else {
            "version": 1,
            "causal_chain_valid": False,
            "error": "Godot did not emit interaction_audit.json",
        }
    )
    return result, telemetry, audit, wall


def _extract_contact_strip(
    video: Path,
    frames: Iterable[int],
    fps: int,
    review_dir: Path,
    destination: Path,
) -> Path:
    review_dir.mkdir(parents=True, exist_ok=True)
    frame_list = [int(frame) for frame in frames]
    paths: list[Path] = []
    rendered_frames: list[int] = []
    for frame in frame_list:
        path = review_dir / f"frame_{int(frame):06d}.png"
        completed = subprocess.run(
            [
                _ffmpeg(),
                "-y",
                "-ss",
                f"{int(frame) / fps:.6f}",
                "-i",
                str(video),
                "-frames:v",
                "1",
                str(path),
            ],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if completed.returncode == 0 and path.is_file():
            paths.append(path)
            rendered_frames.append(frame)
    if not paths:
        raise RuntimeError("Could not extract any contact-strip frames")
    tile = (384, 216)
    strip = Image.new("RGB", (tile[0] * len(paths), tile[1] + 34), "#0B1118")
    draw = ImageDraw.Draw(strip)
    font = ImageFont.load_default()
    for index, path in enumerate(paths):
        with Image.open(path) as opened:
            image = ImageOps.fit(opened.convert("RGB"), tile)
        strip.paste(image, (index * tile[0], 34))
        draw.text(
            (index * tile[0] + 8, 10),
            f"f{rendered_frames[index]}",
            fill="white",
            font=font,
        )
    strip.save(destination, "PNG")
    return destination


def _summary_markdown(
    spec: Mapping[str, Any],
    report: Mapping[str, Any],
    metrics: Mapping[str, Any],
) -> str:
    return "\n".join(
        [
            f"# {spec['id']} · {spec['title']}",
            "",
            f"- Duration: {spec['duration_s']} s",
            f"- QC: **{report.get('status', 'MISSING')}**",
            f"- CPU render FPS: {metrics.get('render_fps', 0):.3f}",
            f"- MP4: `{spec['id']}.mp4`",
            "- Contact strip: `contact_strip.png`",
            "- Interaction audit: `interaction_audit.json`",
            "",
            "Requirements:",
            *[f"- {item}" for item in spec.get("requirements", [])],
            "",
        ]
    )


def _continuity_segment_stage(
    stage: Mapping[str, Any],
    segment: Mapping[str, Any],
    segment_index: int,
) -> dict[str, Any]:
    result = copy.deepcopy(dict(stage))
    result.pop("set_segments", None)
    global_start = int(segment["from"])
    global_end = int(segment["to"])
    frames = global_end - global_start
    result["total_frames"] = frames
    result["scene_type"] = str(segment["scene_type"])
    result["set"] = copy.deepcopy(segment["set"])
    result["lighting_profile"] = str(
        result["set"].get("lighting_profile", "cold_industrial")
    )
    original_shots = [
        shot for shot in stage.get("shots", []) if isinstance(shot, Mapping)
    ]
    shot = copy.deepcopy(
        original_shots[min(segment_index, len(original_shots) - 1)]
    )
    shot["from"] = 0
    shot["frames"] = frames
    for camera in shot.get("cameras", []):
        if isinstance(camera, dict):
            camera["from"] = 0
            camera["to"] = frames
    camera_plan = shot.get("camera")
    if isinstance(camera_plan, dict):
        keyframes = camera_plan.get("keyframes")
        if isinstance(keyframes, list) and keyframes:
            keyframes[0]["frame"] = 0
            keyframes[-1]["frame"] = frames
    lighting = LightingDirector().plan_scene_lighting(
        result["set"],
        [shot],
        result.get("style_bible", {}),
    )
    shot["shot_lighting"] = lighting["by_shot"][shot["id"]]
    result["shots"] = [shot]
    result["lighting_rig"] = lighting["scene_rig"]
    result["shot_lighting"] = lighting["by_shot"]
    _lift_stage_exposure(result)
    adjusted_events: list[dict[str, Any]] = []
    for event in result.get("events", []):
        if not isinstance(event, Mapping):
            continue
        event_start = int(event.get("from", 0))
        event_end = int(event.get("to", event_start + 1))
        if event_end <= global_start or event_start >= global_end:
            continue
        item = copy.deepcopy(dict(event))
        item["from"] = max(0, event_start - global_start)
        item["to"] = min(frames, event_end - global_start)
        adjusted_events.append(item)
    result["events"] = adjusted_events
    result["title"] = (
        f"{stage.get('title', 'TEST_J')} · {segment.get('scene_type')}"
    )
    result["meta"]["continuity_segment"] = {
        "index": segment_index,
        "global_from": global_start,
        "global_to": global_end,
        "scene_type": segment["scene_type"],
    }
    return result


def _render_continuity_segments(
    stage: Mapping[str, Any],
    *,
    out_dir: Path,
    executable: Path,
) -> tuple[
    list[Path],
    dict[str, Any],
    dict[str, Any],
    dict[str, Any],
    float,
]:
    movies: list[Path] = []
    combined_frames: list[dict[str, Any]] = []
    audits: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    wall_total = 0.0
    for index, segment in enumerate(stage.get("set_segments", [])):
        if not isinstance(segment, Mapping):
            continue
        segment_dir = out_dir / "segments" / f"{index + 1:02d}_{segment['scene_type']}"
        segment_dir.mkdir(parents=True, exist_ok=True)
        segment_stage = _continuity_segment_stage(stage, segment, index)
        movie = segment_dir / "silent.avi"
        result, telemetry, audit, wall = _render_stage_movie(
            segment_stage,
            stage_path=segment_dir / "stage3d.json",
            out_dir=segment_dir,
            movie=movie,
            executable=executable,
        )
        movies.append(movie)
        results.append(result)
        audits.append(audit)
        wall_total += wall
        offset = int(segment["from"])
        raw_frames = telemetry.get("frames", [])
        if isinstance(raw_frames, dict):
            raw_frames = list(raw_frames.values())
        for row in raw_frames if isinstance(raw_frames, list) else []:
            if isinstance(row, dict):
                shifted = copy.deepcopy(row)
                shifted["frame"] = int(shifted.get("frame", 0)) + offset
                combined_frames.append(shifted)
    if len(movies) != len(stage.get("set_segments", [])):
        raise RuntimeError("TEST_J did not render every continuity segment")
    combined_frames.sort(key=lambda row: int(row.get("frame", 0)))
    total_frames = int(stage["total_frames"])
    elapsed = sum(float(item.get("elapsed_sec") or 0.0) for item in results)
    result = {
        "completed": all(bool(item.get("completed")) for item in results),
        "presented_frames": sum(
            int(item.get("presented_frames") or 0) for item in results
        ),
        "total_frames": total_frames,
        "elapsed_sec": elapsed,
        "render_fps": total_frames / max(elapsed, 1e-6),
        "continuity_segments": results,
    }
    telemetry = {
        "version": 1,
        "fps": int(stage["fps"]),
        "total_frames": total_frames,
        "frames": combined_frames,
    }
    audit = {
        "version": 1,
        "causal_chain_valid": all(
            bool(item.get("causal_chain_valid", True)) for item in audits
        ),
        "segments": audits,
        "invariant_violations": [
            violation
            for item in audits
            for violation in item.get("invariant_violations", [])
        ],
        "chain_errors": [
            error for item in audits for error in item.get("chain_errors", [])
        ],
    }
    return movies, result, telemetry, audit, wall_total


def execute_test(
    spec: Mapping[str, Any],
    *,
    output_root: Path | str = OUTPUT_ROOT,
    godot: Path | str | None = None,
) -> dict[str, Any]:
    test_id = str(spec["id"])
    out_dir = Path(output_root).resolve() / test_id
    out_dir.mkdir(parents=True, exist_ok=True)
    stage = copy.deepcopy(dict(spec["stage3d"]))
    stage_path = out_dir / "stage3d.json"
    _write_json(stage_path, stage)
    executable = resolve_godot(godot)
    assert_godot_version(executable)
    result_path = out_dir / "stage-result.json"
    telemetry_path = out_dir / "qc_telemetry.json"
    audit_path = out_dir / "interaction_audit.json"
    if test_id == "TEST_J" and stage.get("set_segments"):
        movies, result, telemetry, audit, wall = _render_continuity_segments(
            stage,
            out_dir=out_dir,
            executable=executable,
        )
        _write_json(result_path, result)
        _write_json(telemetry_path, telemetry)
        _write_json(audit_path, audit)
    else:
        movie = out_dir / "silent.avi"
        result, telemetry, audit, wall = _render_stage_movie(
            stage,
            stage_path=stage_path,
            out_dir=out_dir,
            movie=movie,
            executable=executable,
        )
        movies = [movie]
        _write_json(audit_path, audit)
    audio = out_dir / "motion_test_audio.wav"
    alert_at = float(spec["duration_s"]) / 2.0 if test_id == "TEST_H" else None
    _write_test_audio(audio, float(spec["duration_s"]), alert_at_s=alert_at)
    mp4 = out_dir / f"{test_id}.mp4"
    _encode_segmented_mp4(movies, audio, mp4)
    for temporary in [*movies, audio]:
        try:
            temporary.unlink()
        except OSError:
            pass

    sample_frames = MotionTestCompiler.sample_frames(int(stage["total_frames"]))
    strip = _extract_contact_strip(
        mp4,
        sample_frames,
        int(stage["fps"]),
        out_dir / "review",
        out_dir / "contact_strip.png",
    )
    from tools.qc_pipeline import run_qc

    report = run_qc(
        stage,
        telemetry,
        video_path=mp4,
        review_dir=out_dir / "review",
        registry=REGISTRY_PATH,
        cinematic_thresholds=True,
    )
    _write_json(out_dir / "qc_report.json", report)
    elapsed = float(result.get("elapsed_sec") or wall)
    render_fps = float(
        result.get("render_fps")
        or int(stage["total_frames"]) / max(elapsed, 1e-6)
    )
    metrics = {
        "version": 1,
        "test_id": test_id,
        "renderer": "Godot 4.7.2 gl_compatibility",
        "metric": "CPU wall-clock timeline throughput",
        "presented_frames": int(result.get("presented_frames") or stage["total_frames"]),
        "elapsed_s": elapsed,
        "wall_s": wall,
        "render_fps": render_fps,
    }
    _write_json(out_dir / "cpu_render_fps.json", metrics)
    summary_text = _summary_markdown(spec, report, metrics)
    (out_dir / "SUMMARY.md").write_text(summary_text, encoding="utf-8")
    (out_dir / "summary.md").write_text(summary_text, encoding="utf-8")
    return {
        "id": test_id,
        "status": report["status"],
        "mp4": mp4.as_posix(),
        "contact_strip": strip.as_posix(),
        "qc_report": (out_dir / "qc_report.json").as_posix(),
        "interaction_audit": audit_path.as_posix(),
        "metrics": metrics,
    }


def compile_specs(
    specs: Iterable[Mapping[str, Any]],
    output_root: Path | str = OUTPUT_ROOT,
) -> list[dict[str, Any]]:
    output = Path(output_root).resolve()
    rows: list[dict[str, Any]] = []
    for spec in specs:
        out_dir = output / str(spec["id"])
        out_dir.mkdir(parents=True, exist_ok=True)
        _write_json(out_dir / "motion_test_spec.json", spec)
        _write_json(out_dir / "stage3d.json", spec["stage3d"])
        rows.append(
            {
                "id": spec["id"],
                "status": "COMPILED",
                "stage": (out_dir / "stage3d.json").as_posix(),
            }
        )
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--test", choices=TEST_IDS)
    choice.add_argument("--all", action="store_true")
    parser.add_argument("--output-root", type=Path, default=OUTPUT_ROOT)
    parser.add_argument("--godot", type=Path, default=None)
    parser.add_argument("--compile-only", action="store_true")
    args = parser.parse_args(argv)
    compiler = MotionTestCompiler()
    ids = list(TEST_IDS) if args.all else [str(args.test)]
    specs = [compiler.build_spec(test_id) for test_id in ids]
    if args.compile_only:
        rows = compile_specs(specs, args.output_root)
    else:
        rows = []
        for spec in specs:
            print(f"Rendering {spec['id']}...", flush=True)
            rows.append(
                execute_test(
                    spec,
                    output_root=args.output_root,
                    godot=args.godot,
                )
            )
    summary = {
        "version": 1,
        "spec": "M7.16",
        "status": (
            "COMPILED"
            if args.compile_only
            else (
                "PASS"
                if all(row.get("status") == "PASS" for row in rows)
                else "FAIL"
            )
        ),
        "tests": rows,
    }
    summary_path = Path(args.output_root) / "motion_tests_summary.json"
    if not args.compile_only:
        summary = _merge_motion_summary(summary_path, summary)
    _write_json(summary_path, summary)
    if not args.compile_only:
        qc_path = _write_motion_qc(Path(args.output_root), ids)
        print(f"Wrote {qc_path}", flush=True)
    print(
        f"Motion tests {summary['status']}: {len(rows)} -> {args.output_root}",
        flush=True,
    )
    return 0 if summary["status"] in {"PASS", "COMPILED"} else 1


if __name__ == "__main__":
    raise SystemExit(main())

