#!/usr/bin/env python3
"""M7.18 generalization suite.

Compiles five cinematic episodes from the art, set, lighting, and camera
directors. Camera coordinates come from ``CinematicDirector`` (or
``renderer.director_ir`` when that module exposes a compatible planner).
Story beats name the speakers, actions, and anchors; they do not copy the
30-second anomaly-bay demo shots.

``--render-videos`` renders selected suites at the STANDARD tier (1280x720, 24 fps)
with the Godot command from ``tools/render_episode3d.py`` and the tier sizes from
``renderer/m7/render_scheduler.py``. Proof stills stay the default path.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from renderer.cinematic_director import CinematicDirector, audit_continuity_180
from renderer.m7.art_director import generate_style_bible, validate_style_bible
from renderer.m7.lighting_director import LightingDirector, audit_lighting_plan
from renderer.m7.set_designer import CinematicSetDesigner, validate_set_layout

FPS = 24
WIDTH = 1280
HEIGHT = 720
RENDER_TIER = "STANDARD"
PRODUCTION_PROFILE = "cinematic"
RENDERER = "godot3d"

SUITE_IDS: tuple[str, ...] = (
    "scifi_new_60s",
    "scifi_remake_3m",
    "urban_60s",
    "historical_60s",
    "full_episode_10m",
)

TARGET_SECONDS: dict[str, float] = {
    "scifi_new_60s": 60.0,
    "scifi_remake_3m": 180.0,
    "urban_60s": 60.0,
    "historical_60s": 60.0,
    "full_episode_10m": 600.0,
}

CAST: dict[str, dict[str, Any]] = {
    "mei": {"name": "梅航", "height_m": 1.70},
    "ren": {"name": "任领航", "height_m": 1.78},
    "ortho": {"name": "奥索", "height_m": 1.82},
    "ivo": {"name": "伊沃", "height_m": 1.66},
    "linlan": {"name": "林岚", "height_m": 1.68},
    "chen": {"name": "陈工", "height_m": 1.76},
    "director_zhou": {"name": "周主任", "height_m": 1.80},
    "dr_su": {"name": "苏医生", "height_m": 1.62},
    "nora": {"name": "诺拉", "height_m": 1.64},
    "hao": {"name": "郝川", "height_m": 1.77},
    "aya": {"name": "阿雅", "height_m": 1.63},
    "shen": {"name": "沈无忌", "height_m": 1.79},
}

_DESIGNER: CinematicSetDesigner | None = None
_LIGHTING: LightingDirector | None = None
_BIBLES: dict[str, dict[str, Any]] = {}


def _designer() -> CinematicSetDesigner:
    global _DESIGNER
    if _DESIGNER is None:
        _DESIGNER = CinematicSetDesigner()
    return _DESIGNER


def _lighting() -> LightingDirector:
    global _LIGHTING
    if _LIGHTING is None:
        _LIGHTING = LightingDirector()
    return _LIGHTING


def _style_bible(template_id: str, brief: str, genre: str) -> dict[str, Any]:
    cached = _BIBLES.get(template_id)
    if cached is None:
        cached = generate_style_bible(brief, genre, template_id, use_llm=False)
        validate_style_bible(cached)
        _BIBLES[template_id] = cached
    return copy.deepcopy(cached)


def _optional_director_ir() -> Any | None:
    try:
        import renderer.director_ir as director_ir
    except ImportError:
        return None
    return director_ir


def _call_director_ir(module: Any, beats: list[dict[str, Any]], layout: Mapping[str, Any], fps: int) -> list[dict[str, Any]] | None:
    for name in ("plan_sequence", "compile_shots", "direct_scene"):
        planner = getattr(module, name, None)
        if not callable(planner):
            continue
        try:
            planned = planner(beats, layout=layout, fps=fps)
        except TypeError:
            try:
                planned = planner(beats, layout=layout)
            except TypeError:
                planned = planner(beats)
        if isinstance(planned, list) and planned and all(isinstance(item, dict) for item in planned):
            return planned
    for cls_name in ("DirectorIR", "EpisodeDirector"):
        cls = getattr(module, cls_name, None)
        if not isinstance(cls, type):
            continue
        try:
            director = cls(fps=fps)
        except TypeError:
            director = cls()
        planner = getattr(director, "plan_sequence", None)
        if not callable(planner):
            continue
        try:
            planned = planner(beats, layout=layout, enable_cutaways=False, reset=True)
        except TypeError:
            planned = planner(beats, layout=layout)
        if isinstance(planned, list) and planned and all(isinstance(item, dict) for item in planned):
            return planned
    return None


def plan_scene_shots(
    beats: list[dict[str, Any]],
    layout: Mapping[str, Any],
    *,
    fps: int = FPS,
) -> tuple[list[dict[str, Any]], str]:
    """Plan one scene, preferring ``director_ir`` when it is importable and compatible."""
    module = _optional_director_ir()
    if module is not None:
        try:
            planned = _call_director_ir(module, beats, layout, fps)
        except Exception:
            planned = None
        if planned:
            return [_normalize_shot(shot, index, beats, fps) for index, shot in enumerate(planned)], "director_ir"
    director = CinematicDirector(fps=fps)
    planned = director.plan_sequence(beats, layout=layout, enable_cutaways=False, reset=True)
    return [_normalize_shot(shot, index, beats, fps) for index, shot in enumerate(planned)], "cinematic_director"


def _normalize_shot(shot: Mapping[str, Any], index: int, beats: list[dict[str, Any]], fps: int) -> dict[str, Any]:
    item = dict(shot)
    frames = item.get("frames")
    if not isinstance(frames, int) or frames <= 0:
        duration = item.get("duration")
        if duration is None and index < len(beats):
            duration = beats[index].get("duration", 3.5)
        item["frames"] = max(1, int(round(float(duration or 3.5) * fps)))
    item.setdefault("id", str(item.get("beat_id") or f"shot_{index}"))
    shot_type = str(item.get("shot_type") or item.get("type") or "medium")
    item["shot_type"] = shot_type
    item["type"] = str(item.get("type") or shot_type)
    return item


def _task_cap() -> float:
    path = ROOT / "configs" / "budget.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return 5.0
    try:
        return float(payload.get("max_usd_per_task", 5.0))
    except (TypeError, ValueError):
        return 5.0


def _anchor_xyz(set_doc: Mapping[str, Any], anchor_id: str) -> list[float]:
    anchors = set_doc.get("anchors") or {}
    anchor = anchors.get(anchor_id) if isinstance(anchors, Mapping) else None
    if not isinstance(anchor, Mapping) or not isinstance(anchor.get("pos"), (list, tuple)):
        known = ", ".join(sorted(anchors)) if isinstance(anchors, Mapping) else ""
        raise KeyError(f"{set_doc.get('set_id')} has no anchor {anchor_id!r} (known: {known})")
    pos = anchor["pos"]
    return [float(pos[0]), float(pos[1]), float(pos[2])]


def _midpoint(a: list[float], b: list[float], height: float = 1.15) -> list[float]:
    return [round((a[0] + b[0]) * 0.5, 3), height, round((a[2] + b[2]) * 0.5, 3)]


def _match_beat(shot: Mapping[str, Any], beats: list[dict[str, Any]]) -> dict[str, Any] | None:
    token = str(shot.get("beat_id") or shot.get("id") or "")
    matches = [beat for beat in beats if token == beat["beat_id"] or token.startswith(f"{beat['beat_id']}_")]
    if not matches:
        return None
    return max(matches, key=lambda beat: len(str(beat["beat_id"])))


def _beat(
    beat_id: str,
    seconds: float,
    speaker: str,
    listener: str,
    text: str,
    anchors: dict[str, str],
    *,
    action: str = "talk",
    emotion: str = "neutral",
    importance: float = 0.58,
    end: dict[str, str] | None = None,
    prop: tuple[str, str] | None = None,
    alert: bool = False,
    preferred_shot: str | None = None,
) -> dict[str, Any]:
    return {
        "beat_id": beat_id,
        "seconds": float(seconds),
        "speaker": speaker,
        "listener": listener,
        "text": text,
        "anchors": dict(anchors),
        "action": action,
        "emotion": emotion,
        "importance": importance,
        "end": dict(end or {}),
        "prop": prop,
        "alert": alert,
        "preferred_shot": preferred_shot,
    }


def _materialize_beat(spec: Mapping[str, Any], set_doc: Mapping[str, Any], scene_number: int) -> dict[str, Any]:
    positions = {actor_id: _anchor_xyz(set_doc, anchor_id) for actor_id, anchor_id in spec["anchors"].items()}
    end_positions = {actor_id: _anchor_xyz(set_doc, anchor_id) for actor_id, anchor_id in spec["end"].items()}
    speaker = str(spec["speaker"])
    listener = str(spec["listener"])
    beat: dict[str, Any] = {
        "beat_id": spec["beat_id"],
        "id": spec["beat_id"],
        "scene_number": scene_number,
        "duration": spec["seconds"],
        "speaker": speaker,
        "listener": listener,
        "emotion": spec["emotion"],
        "action": spec["action"],
        "narrative_importance": spec["importance"],
        "description": spec["text"],
        "actor_positions": positions,
        "actor_heights": {actor_id: float(CAST[actor_id]["height_m"]) for actor_id in positions},
        "lines": [{"speaker": speaker, "actor": speaker, "text": spec["text"]}],
    }
    if spec.get("preferred_shot"):
        beat["preferred_shot"] = spec["preferred_shot"]
    if end_positions:
        beat["actor_end_positions"] = end_positions
    prop = spec.get("prop")
    if prop and speaker in positions and listener in positions:
        prop_id, event = prop
        beat["prop_event"] = {
            "prop_id": prop_id,
            "event": event,
            "position": _midpoint(positions[speaker], positions[listener]),
        }
    if spec.get("alert"):
        beat["alert"] = True
        beat["lighting_preset"] = "red_alert"
    return beat


def _cast_block(actor_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    block: dict[str, dict[str, Any]] = {}
    for actor_id in actor_ids:
        source = CAST[actor_id]
        block[actor_id] = {"name": source["name"], "height_m": float(source["height_m"])}
    return block


def _compile_scene(
    *,
    suite_id: str,
    title: str,
    story: str,
    style_bible: Mapping[str, Any],
    scene_number: int,
    scene_title: str,
    set_type: str,
    set_state: str,
    lighting_profile: str,
    beat_specs: list[dict[str, Any]],
    previous_checkpoint: str | None,
) -> tuple[dict[str, Any], str]:
    spec = _designer().design(set_type, state=set_state)
    layout_report = validate_set_layout(spec)
    if not layout_report.get("valid", False):
        raise RuntimeError(f"{suite_id} scene {scene_number} set {set_type} failed layout: {layout_report.get('issues')}")
    set_doc = spec.to_stage3d_set()
    set_doc["lighting_profile"] = lighting_profile
    beats = [_materialize_beat(item, set_doc, scene_number) for item in beat_specs]
    cast_ids: list[str] = []
    for item in beat_specs:
        for actor_id in list(item["anchors"]) + list(item["end"]):
            if actor_id not in cast_ids:
                cast_ids.append(actor_id)
    shots, planner_name = plan_scene_shots(beats, set_doc, fps=FPS)
    for shot in shots:
        shot["scene_number"] = scene_number
        source = _match_beat(shot, beats)
        if source is None:
            continue
        if source.get("alert"):
            shot["alert"] = True
            shot["lighting_preset"] = "red_alert"
        elif source.get("lighting_preset"):
            shot["lighting_preset"] = source["lighting_preset"]
        if source.get("prop_event"):
            shot["prop_event"] = copy.deepcopy(source["prop_event"])
        shot["action"] = source.get("action", "")
    lighting = _lighting().plan_scene_lighting(set_doc, shots, style_bible)
    lighting_audit = audit_lighting_plan(lighting)
    if not lighting_audit.get("valid", False):
        raise RuntimeError(f"{suite_id} scene {scene_number} lighting failed: {lighting_audit.get('issues')}")
    by_shot = lighting.get("by_shot") or {}
    for shot in shots:
        rig = by_shot.get(str(shot.get("id")))
        if isinstance(rig, dict):
            shot["lighting_rig"] = rig
            shot["lighting_preset_id"] = rig.get("preset_id")
    frames = sum(int(shot["frames"]) for shot in shots)
    duration = frames / FPS
    scene_id = f"{suite_id}-s{scene_number:02d}-{set_doc['set_id']}"
    checkpoint_id = f"{suite_id}:scene:{scene_number:02d}"
    cast = _cast_block(cast_ids)
    manifest = {
        "version": 1,
        "renderer": RENDERER,
        "production_profile": PRODUCTION_PROFILE,
        "style_id": style_bible["style_id"],
        "render_tier": RENDER_TIER,
        "suite_id": suite_id,
        "title": title,
        "scene_title": scene_title,
        "story": story,
        "language": "zh",
        "fps": FPS,
        "width": WIDTH,
        "height": HEIGHT,
        "scene_number": scene_number,
        "scene_id": scene_id,
        "scene_type": set_doc["set_id"],
        "set_id": set_doc["set_id"],
        "lighting_profile": lighting.get("preset_id", lighting_profile),
        "style_bible": style_bible,
        "set": set_doc,
        "cast": cast,
        "beats": beats,
        "shots": shots,
        "lighting": {
            "preset_id": lighting.get("preset_id"),
            "key_direction": lighting.get("key_direction"),
            "scene_rig": lighting.get("scene_rig"),
            "shots": lighting.get("shots"),
        },
        "duration_seconds": duration,
        "checkpoint_id": checkpoint_id,
        "planner": planner_name,
    }
    checkpoint = {
        "checkpoint_id": checkpoint_id,
        "scene_number": scene_number,
        "scene_id": scene_id,
        "set_id": set_doc["set_id"],
        "depends_on": previous_checkpoint,
        "status": "pending",
        "output_key": f"renders/{suite_id}/scene-{scene_number:02d}.mp4",
        "duration_seconds": duration,
        "frames": frames,
    }
    scene = {
        "scene_number": scene_number,
        "scene_id": scene_id,
        "scene_title": scene_title,
        "set_id": set_doc["set_id"],
        "architecture": set_doc["visual_signature"]["silhouette_key"],
        "lighting_profile": manifest["lighting_profile"],
        "duration_seconds": duration,
        "frames": frames,
        "cast": cast,
        "beats": beats,
        "shots": shots,
        "set": set_doc,
        "checkpoint": checkpoint,
        "manifest": manifest,
    }
    return scene, planner_name


def _budget(scenes: list[Mapping[str, Any]], *, cap: float) -> dict[str, Any]:
    rows = []
    frames = 0
    for scene in scenes:
        scene_frames = int(scene["frames"])
        frames += scene_frames
        rows.append({
            "scene_number": scene["scene_number"],
            "checkpoint_id": scene["checkpoint"]["checkpoint_id"],
            "frames": scene_frames,
            "duration_seconds": scene["duration_seconds"],
            "estimated_usd": 0.0,
        })
    return {
        "currency": "USD",
        "estimated_usd": 0.0,
        "paid_api_calls": 0,
        "frames": frames,
        "gpu_seconds": round(frames / FPS * 1.25, 3),
        "max_usd_per_task": cap,
        "within_task_cap": True,
        "halt_on_budget_exceeded": True,
        "checkpoint_granularity": "scene",
        "scenes": rows,
    }


def _continuity(scenes: list[Mapping[str, Any]]) -> dict[str, Any]:
    issues: list[str] = []
    registry: dict[str, tuple[str, float]] = {}
    appearances: dict[str, list[int]] = {}
    axis_valid = True
    for scene in scenes:
        number = int(scene["scene_number"])
        cast = scene["cast"]
        if not cast:
            issues.append(f"scene {number} has no cast")
        for actor_id, spec in cast.items():
            appearances.setdefault(actor_id, []).append(number)
            identity = (str(spec["name"]), float(spec["height_m"]))
            previous = registry.get(actor_id)
            if previous is None:
                registry[actor_id] = identity
            elif previous != identity:
                issues.append(f"{actor_id} changes from {previous} to {identity} in scene {number}")
        axis = audit_continuity_180(list(scene["shots"]))
        if not axis.get("valid", False):
            axis_valid = False
            issues.append(f"scene {number} crosses the 180 line: {axis.get('violations')}")
    continuing = sorted(actor_id for actor_id, numbers in appearances.items() if len(numbers) >= 2)
    if len(scenes) > 1 and not continuing:
        issues.append("no character continues across scenes")
    characters = {
        actor_id: {
            "name": identity[0],
            "height_m": identity[1],
            "scenes": appearances[actor_id],
        }
        for actor_id, identity in registry.items()
    }
    return {
        "valid": not issues,
        "issues": issues,
        "axis_valid": axis_valid,
        "continuing_characters": continuing,
        "characters": characters,
    }


def _lighting_presets(scenes: list[Mapping[str, Any]]) -> list[str]:
    found: list[str] = []
    for scene in scenes:
        profile = str(scene.get("lighting_profile") or "")
        if profile and profile not in found:
            found.append(profile)
        for shot in scene["shots"]:
            preset = str(shot.get("lighting_preset_id") or "")
            if preset and preset not in found:
                found.append(preset)
    return found


def _stable_seed(*parts: object) -> int:
    text = "\n".join(str(part) for part in parts)
    value = int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:8], 16)
    return (value % 2_147_483_646) + 1


def _assign_seeds(suite_id: str, scenes: list[dict[str, Any]]) -> None:
    for scene in scenes:
        scene_seed = _stable_seed(suite_id, "scene", scene["scene_number"])
        scene["seed"] = scene_seed
        scene["checkpoint"]["seed"] = scene_seed
        scene["manifest"]["seed"] = scene_seed
        for index, shot in enumerate(scene["shots"]):
            shot["seed"] = _stable_seed(suite_id, scene["scene_number"], shot.get("id"), index)


def _suite_document(plan: Mapping[str, Any], scenes: list[dict[str, Any]], planner_name: str) -> dict[str, Any]:
    continuity = _continuity(scenes)
    if not continuity["valid"]:
        raise RuntimeError(f"{plan['suite_id']} continuity failed: {continuity['issues']}")
    _assign_seeds(str(plan["suite_id"]), scenes)
    cap = _task_cap()
    budget = _budget(scenes, cap=cap)
    duration = sum(float(scene["duration_seconds"]) for scene in scenes)
    style_bible = scenes[0]["manifest"]["style_bible"]
    checkpoints = [scene["checkpoint"] for scene in scenes]
    return {
        "suite_id": plan["suite_id"],
        "seed": _stable_seed(plan["suite_id"]),
        "title": plan["title"],
        "story": plan["story"],
        "renderer": RENDERER,
        "production_profile": PRODUCTION_PROFILE,
        "style_id": style_bible["style_id"],
        "render_tier": RENDER_TIER,
        "fps": FPS,
        "width": WIDTH,
        "height": HEIGHT,
        "target_seconds": TARGET_SECONDS[plan["suite_id"]],
        "duration_seconds": duration,
        "style_bible": style_bible,
        "set_ids": [scene["set_id"] for scene in scenes],
        "architectures": [scene["architecture"] for scene in scenes],
        "lighting_presets": _lighting_presets(scenes),
        "characters": continuity["characters"],
        "continuity": {
            "valid": continuity["valid"],
            "issues": continuity["issues"],
            "axis_valid": continuity["axis_valid"],
            "continuing_characters": continuity["continuing_characters"],
        },
        "scenes": scenes,
        "checkpoints": checkpoints,
        "budget": budget,
        "planner": planner_name,
        "episode_manifest": {
            "version": 1,
            "renderer": RENDERER,
            "production_profile": PRODUCTION_PROFILE,
            "style_id": style_bible["style_id"],
            "render_tier": RENDER_TIER,
            "title": plan["title"],
            "fps": FPS,
            "duration_seconds": duration,
            "checkpoint_granularity": "scene",
            "scenes": [
                {
                    "scene_number": scene["scene_number"],
                    "scene_id": scene["scene_id"],
                    "set_id": scene["set_id"],
                    "checkpoint_id": scene["checkpoint"]["checkpoint_id"],
                    "duration_seconds": scene["duration_seconds"],
                    "seed": scene["seed"],
                }
                for scene in scenes
            ],
        },
    }


def compile_plan(plan: Mapping[str, Any]) -> dict[str, Any]:
    style_bible = _style_bible(plan["template_id"], plan["brief"], plan["genre"])
    scenes: list[dict[str, Any]] = []
    planner_name = "cinematic_director"
    previous: str | None = None
    for scene_plan in plan["scenes"]:
        scene, used = _compile_scene(
            suite_id=plan["suite_id"],
            title=plan["title"],
            story=plan["story"],
            style_bible=style_bible,
            scene_number=scene_plan["scene_number"],
            scene_title=scene_plan["title"],
            set_type=scene_plan["set_type"],
            set_state=scene_plan.get("state", "normal"),
            lighting_profile=scene_plan["lighting_profile"],
            beat_specs=scene_plan["beats"],
            previous_checkpoint=previous,
        )
        planner_name = used
        previous = scene["checkpoint"]["checkpoint_id"]
        scenes.append(scene)
    return _suite_document(plan, scenes, planner_name)


def scene_plan(
    scene_number: int,
    title: str,
    set_type: str,
    lighting_profile: str,
    beats: list[dict[str, Any]],
    *,
    state: str = "normal",
) -> dict[str, Any]:
    return {
        "scene_number": scene_number,
        "title": title,
        "set_type": set_type,
        "lighting_profile": lighting_profile,
        "state": state,
        "beats": beats,
    }


def _plans() -> dict[str, dict[str, Any]]:
    new_story = (
        "货运环的七号舱门没有写进值班表。梅航和任领航在环廊里发现一枚手动封条，"
        "奥索下令绕开封控舱，改到医疗舱由伊沃核验隔离牌。"
    )
    remake_story = (
        "南侧阵列从凌晨失去回波。林岚在环廊向周主任说明她正在追踪丢包，"
        "苏医生把备用模块交给陈工，指挥台在云墙提前压境时拉响警报，"
        "两人在异常舱把模块归位，链路重新锁定。"
    )
    urban_story = "诺拉要在今夜发出投资合同，郝川拒绝签下把风险全部转走的第三条。"
    historical_story = "阿雅在残殿里顺着石柱阴影找到祭坛封印，沈无忌把她拉开落日的缺口。"
    episode_story = (
        "静默中继持续了六个小时。林岚和陈工从环廊追到医疗舱，苏医生交出诊断晶片，"
        "指挥台定下三人进入方案。回廊断电后他们冲进异常舱，核心警报拉响，封控终于稳住。"
    )
    return {
        "scifi_new_60s": {
            "suite_id": "scifi_new_60s",
            "title": "七号舱门",
            "story": new_story,
            "template_id": "cinematic_scifi",
            "genre": "Science fiction, grounded industrial base",
            "brief": "A new freight-ring quarantine. Three rooms, no containment bay, no reused demo blocking.",
            "scenes": [
                scene_plan(1, "环廊封条", "corridor", "low_key_suspense", [
                    _beat("new_c_talk", 10, "mei", "ren", "七号舱门没有在值班表上，封条却是手动压上的。",
                          {"mei": "workstation_operator", "ren": "dialogue_mark"}),
                    _beat("new_c_walk", 10, "ren", "mei", "任领航沿环廊走向气闸，核对封条编号。",
                          {"mei": "workstation_operator", "ren": "entry_threshold"},
                          action="walk", end={"ren": "dialogue_mark"}),
                ]),
                scene_plan(2, "指挥台改道", "command_deck", "cold_industrial", [
                    _beat("new_k_order", 10, "ortho", "mei", "奥索：封控舱保持关闭，人先去医疗舱。",
                          {"ortho": "command_north", "mei": "hero_activity"}),
                    _beat("new_k_ack", 10, "mei", "ortho", "梅航：我带隔离牌过去，不进封控舱。",
                          {"ortho": "command_north", "mei": "hero_activity"}),
                ]),
                scene_plan(3, "医疗舱核验", "med_lab", "soft_dialogue", [
                    _beat("new_m_check", 10, "ivo", "mei", "伊沃：牌面温度正常，先核对接触记录。",
                          {"ivo": "hero_activity", "mei": "exam_assistant"}),
                    _beat("new_m_handoff", 10, "ivo", "mei", "伊沃把隔离牌交到梅航手里。",
                          {"ivo": "hero_activity", "mei": "exam_assistant"},
                          action="handoff", importance=0.84, prop=("quarantine_tag", "handoff")),
                ]),
            ],
        },
        "scifi_remake_3m": {
            "suite_id": "scifi_remake_3m",
            "title": "南侧回波",
            "story": remake_story,
            "template_id": "cinematic_scifi",
            "genre": "Science fiction, grounded industrial base",
            "brief": "Three-minute four-scene remake of the station outage, planned by the cinematic directors.",
            "scenes": [
                scene_plan(1, "环廊对质", "corridor", "low_key_suspense", [
                    _beat("remake_c_lin", 15, "linlan", "director_zhou", "林岚：丢包从凌晨开始，波形很干净。",
                          {"linlan": "workstation_operator", "director_zhou": "dialogue_mark"}),
                    _beat("remake_c_walk", 15, "director_zhou", "linlan", "周主任沿环廊快步走到林岚面前。",
                          {"linlan": "workstation_operator", "director_zhou": "entry_threshold"},
                          action="walk", emotion="confident", end={"director_zhou": "dialogue_mark"}),
                    _beat("remake_c_zhou", 15, "director_zhou", "linlan", "周主任：南侧阵列到现在没有回波，你为什么一个人守在这里？",
                          {"linlan": "workstation_operator", "director_zhou": "dialogue_mark"},
                          emotion="confident"),
                ]),
                scene_plan(2, "医疗舱备件", "med_lab", "soft_dialogue", [
                    _beat("remake_m_su", 15, "dr_su", "chen", "苏医生：外壳是好的，问题在校准。",
                          {"dr_su": "hero_activity", "chen": "exam_assistant"}),
                    _beat("remake_m_inspect", 15, "dr_su", "chen", "苏医生举起备用模块，核对触点。",
                          {"dr_su": "hero_activity", "chen": "exam_assistant"},
                          action="inspect", importance=0.8, prop=("spare_module", "inspect")),
                    _beat("remake_m_handoff", 15, "dr_su", "chen", "苏医生：备用模块只剩这一块，你带到异常舱。",
                          {"dr_su": "hero_activity", "chen": "exam_assistant"},
                          action="handoff", importance=0.86, prop=("spare_module", "handoff")),
                ]),
                scene_plan(3, "指挥台警报", "command_deck", "cold_industrial", [
                    _beat("remake_k_enter", 15, "chen", "director_zhou", "陈工从门口走到指挥台，报告模块已经在路上。",
                          {"chen": "entry_threshold", "director_zhou": "command_north", "dr_su": "left_operator"},
                          action="walk", end={"chen": "hero_activity"}),
                    _beat("remake_k_alert", 15, "director_zhou", "dr_su", "周主任：云墙比预报更早，全员留在指挥台。",
                          {"director_zhou": "command_north", "dr_su": "left_operator", "chen": "hero_activity"},
                          emotion="urgent", importance=0.9, alert=True),
                    _beat("remake_k_su", 15, "dr_su", "director_zhou", "苏医生：生命维持还稳，通信优先恢复。",
                          {"director_zhou": "command_north", "dr_su": "left_operator", "chen": "hero_activity"}),
                ]),
                scene_plan(4, "异常舱归位", "anomaly_bay", "cold_industrial", [
                    _beat("remake_b_lin", 15, "linlan", "chen", "林岚：模块归位之前，谁也不离开这间舱。",
                          {"linlan": "hero_activity", "chen": "core_west"}),
                    _beat("remake_b_install", 15, "linlan", "chen", "林岚把备用模块按进核心插座。",
                          {"linlan": "hero_activity", "chen": "core_west"},
                          action="install", importance=0.88, prop=("spare_module", "use")),
                    _beat("remake_b_chen", 15, "chen", "linlan", "陈工：自检灯转绿，阵列重新锁定。",
                          {"linlan": "hero_activity", "chen": "core_west"},
                          emotion="confident"),
                ]),
            ],
        },
        "urban_60s": {
            "suite_id": "urban_60s",
            "title": "第三条",
            "story": urban_story,
            "template_id": "stylized_urban",
            "genre": "Contemporary city drama",
            "brief": "One modern office, a contract argument, soft dialogue then warm interior.",
            "scenes": [
                scene_plan(1, "窗边谈判", "urban_office", "soft_dialogue", [
                    _beat("urban_soft_nora", 15, "nora", "hao", "诺拉：投资人今晚就要文本，第三条不能再改。",
                          {"nora": "hero_activity", "hao": "meeting_guest"}),
                    _beat("urban_soft_hao", 15, "hao", "nora", "郝川：第三条把违约金全算到我们头上。",
                          {"nora": "hero_activity", "hao": "meeting_guest"}),
                ]),
                scene_plan(2, "灯下改句", "urban_office", "warm_interior", [
                    _beat("urban_warm_folder", 15, "nora", "hao", "诺拉把文件夹推到郝川面前，只改这一句。",
                          {"nora": "hero_activity", "hao": "meeting_guest"},
                          action="handoff", importance=0.8, prop=("contract_folder", "handoff")),
                    _beat("urban_warm_hao", 15, "hao", "nora", "郝川：这一句可以留，其余我今晚签。",
                          {"nora": "hero_activity", "hao": "meeting_guest"},
                          emotion="confident"),
                ]),
            ],
        },
        "historical_60s": {
            "suite_id": "historical_60s",
            "title": "残殿封印",
            "story": historical_story,
            "template_id": "stylized_historical",
            "genre": "Ancient historical adventure",
            "brief": "A ruined court, daylight then a backlit seal reveal.",
            "scenes": [
                scene_plan(1, "白昼庭院", "ancient_ruins", "daylight_natural", [
                    _beat("hist_day_walk", 15, "shen", "aya", "沈无忌从残门走进庭院，停在石柱影里。",
                          {"aya": "hero_activity", "shen": "entry_threshold"},
                          action="walk", end={"shen": "ruin_observer"}),
                    _beat("hist_day_aya", 15, "aya", "shen", "阿雅：柱影正对祭坛，封印还扣在石面上。",
                          {"aya": "hero_activity", "shen": "ruin_observer"}),
                ]),
                scene_plan(2, "逆光缺口", "ancient_ruins", "backlit_silhouette", [
                    _beat("hist_back_seal", 15, "aya", "shen", "阿雅揭开祭坛上的青铜封泥。",
                          {"aya": "hero_activity", "shen": "ruin_observer"},
                          action="inspect", importance=0.84, prop=("bronze_seal", "reveal")),
                    _beat("hist_back_shen", 15, "shen", "aya", "沈无忌：别站在缺口中央，落日会把人影送出殿外。",
                          {"aya": "hero_activity", "shen": "ruin_observer"}),
                ]),
            ],
        },
        "full_episode_10m": {
            "suite_id": "full_episode_10m",
            "title": "静默中继",
            "story": episode_story,
            "template_id": "cinematic_scifi",
            "genre": "Science fiction, grounded industrial base",
            "brief": "A ten-minute six-scene episode with dialogue, a prop handoff, a run, and an alert climax.",
            "scenes": [
                scene_plan(1, "环廊失联", "corridor", "low_key_suspense", [
                    _beat("ep_c_lin", 25, "linlan", "chen", "林岚：中继静默了六个小时，不是普通丢包。",
                          {"linlan": "workstation_operator", "chen": "dialogue_mark"}),
                    _beat("ep_c_walk", 25, "chen", "linlan", "陈工从环廊门口走到林岚身旁。",
                          {"linlan": "workstation_operator", "chen": "entry_threshold"},
                          action="walk", end={"chen": "dialogue_mark"}),
                    _beat("ep_c_chen", 25, "chen", "linlan", "陈工：医疗舱有一块诊断晶片，先去取。",
                          {"linlan": "workstation_operator", "chen": "dialogue_mark"}),
                    _beat("ep_c_lin2", 25, "linlan", "chen", "林岚：取完直接上指挥台，不要在环廊停留。",
                          {"linlan": "workstation_operator", "chen": "dialogue_mark"}),
                ]),
                scene_plan(2, "晶片交接", "med_lab", "soft_dialogue", [
                    _beat("ep_m_su", 25, "dr_su", "chen", "苏医生：晶片记录了静默开始前的最后一次握手。",
                          {"dr_su": "hero_activity", "chen": "exam_assistant", "linlan": "workstation_operator"}),
                    _beat("ep_m_inspect", 25, "dr_su", "linlan", "苏医生对着灯检查晶片边缘。",
                          {"dr_su": "hero_activity", "chen": "exam_assistant", "linlan": "workstation_operator"},
                          action="inspect", importance=0.8, prop=("diagnostic_wafer", "inspect")),
                    _beat("ep_m_handoff", 25, "dr_su", "linlan", "苏医生把诊断晶片交到林岚掌心。",
                          {"dr_su": "hero_activity", "chen": "exam_assistant", "linlan": "workstation_operator"},
                          action="handoff", importance=0.88, prop=("diagnostic_wafer", "handoff")),
                    _beat("ep_m_lin", 25, "linlan", "dr_su", "林岚：我带到异常舱，陈工留在你这边报到。",
                          {"dr_su": "hero_activity", "chen": "exam_assistant", "linlan": "workstation_operator"}),
                ]),
                scene_plan(3, "三人方案", "command_deck", "cold_industrial", [
                    _beat("ep_k_zhou", 25, "director_zhou", "dr_su", "周主任：进舱只许三个人，其余岗位保持最低功耗。",
                          {"director_zhou": "command_north", "dr_su": "left_operator", "chen": "hero_activity"}),
                    _beat("ep_k_su", 25, "dr_su", "director_zhou", "苏医生：晶片已经离舱，生命维持没有波动。",
                          {"director_zhou": "command_north", "dr_su": "left_operator", "chen": "hero_activity"}),
                    _beat("ep_k_chen", 25, "chen", "director_zhou", "陈工：我走环廊接应林岚，指挥台留人。",
                          {"director_zhou": "command_north", "dr_su": "left_operator", "chen": "hero_activity"}),
                    _beat("ep_k_zhou2", 25, "director_zhou", "chen", "周主任：回波一断，立刻撤回，不要硬撑。",
                          {"director_zhou": "command_north", "dr_su": "left_operator", "chen": "hero_activity"}),
                ]),
                scene_plan(4, "回廊奔行", "corridor", "low_key_suspense", [
                    _beat("ep_r_lin", 25, "linlan", "chen", "林岚：灯跳了一下，环廊供电不稳。",
                          {"linlan": "dialogue_mark", "chen": "workstation_operator"}),
                    _beat("ep_r_run", 25, "linlan", "chen", "林岚沿环廊奔向远端气闸。",
                          {"linlan": "entry_threshold", "chen": "workstation_operator"},
                          action="run", end={"linlan": "hero_activity"}),
                    _beat("ep_r_chen", 25, "chen", "linlan", "陈工：我跟着你的灯，别在拐角停。",
                          {"linlan": "hero_activity", "chen": "workstation_operator"},
                          preferred_shot="establishing"),
                    _beat("ep_r_lin2", 25, "linlan", "chen", "林岚：气闸开了，异常舱就在前面。",
                          {"linlan": "hero_activity", "chen": "workstation_operator"}),
                ]),
                scene_plan(5, "核心安装", "anomaly_bay", "cold_industrial", [
                    _beat("ep_b_walk", 25, "chen", "linlan", "陈工从舱门走到核心西侧。",
                          {"linlan": "hero_activity", "chen": "entry_threshold"},
                          action="walk", end={"chen": "core_west"}),
                    _beat("ep_b_install", 25, "linlan", "chen", "林岚把诊断晶片按进核心读槽。",
                          {"linlan": "hero_activity", "chen": "core_west"},
                          action="install", importance=0.9, prop=("diagnostic_wafer", "use")),
                    _beat("ep_b_chen", 25, "chen", "linlan", "陈工：读槽吃进去了，等握手。",
                          {"linlan": "hero_activity", "chen": "core_west"}),
                    _beat("ep_b_lin", 25, "linlan", "chen", "林岚：握手还没回来，先别松手。",
                          {"linlan": "hero_activity", "chen": "core_west"}),
                ]),
                scene_plan(6, "警报封控", "anomaly_bay", "red_alert", [
                    _beat("ep_a_zhou", 25, "director_zhou", "linlan", "周主任：核心警报拉响，所有人停在标记点。",
                          {"director_zhou": "workstation_operator", "linlan": "hero_activity", "chen": "core_west"},
                          emotion="urgent", importance=0.92, alert=True),
                    _beat("ep_a_lin", 25, "linlan", "director_zhou", "林岚：封控还在我手里，晶片没有弹出。",
                          {"director_zhou": "workstation_operator", "linlan": "hero_activity", "chen": "core_west"},
                          emotion="urgent", importance=0.9, alert=True),
                    _beat("ep_a_chen", 25, "chen", "linlan", "陈工：西侧支架锁死，我帮你顶住。",
                          {"director_zhou": "workstation_operator", "linlan": "hero_activity", "chen": "core_west"},
                          emotion="urgent", importance=0.88, alert=True),
                    _beat("ep_a_hold", 25, "director_zhou", "chen", "周主任：警报降下来了，封控稳住，全员保持位置。",
                          {"director_zhou": "workstation_operator", "linlan": "hero_activity", "chen": "core_west"},
                          emotion="confident", alert=True),
                ], state="alert"),
            ],
        },
    }


_PLANS = _plans()


def compile_suite(suite_id: str) -> dict[str, Any]:
    try:
        plan = _PLANS[suite_id]
    except KeyError as exc:
        known = ", ".join(SUITE_IDS)
        raise KeyError(f"unknown suite {suite_id!r}; expected one of {known}") from exc
    return compile_plan(plan)


def compile_all() -> dict[str, dict[str, Any]]:
    return {suite_id: compile_suite(suite_id) for suite_id in SUITE_IDS}


def resume_render_plan(compiled: Mapping[str, Any], completed: Iterable[int] = ()) -> dict[str, Any]:
    """Return the scene manifests still waiting after a checkpoint resume."""
    done = {int(number) for number in completed}
    pending = [scene for scene in compiled["scenes"] if int(scene["scene_number"]) not in done]
    cap = float(compiled.get("budget", {}).get("max_usd_per_task", _task_cap()))
    return {
        "suite_id": compiled["suite_id"],
        "completed_scenes": sorted(done),
        "pending_scenes": [int(scene["scene_number"]) for scene in pending],
        "manifests": [copy.deepcopy(scene["manifest"]) for scene in pending],
        "resume_from": pending[0]["checkpoint"]["checkpoint_id"] if pending else None,
        "budget": _budget(pending, cap=cap),
    }


DEFAULT_GENERALIZATION_OUT = ROOT / "outputs" / "generalization"
STILL_FRAMES = 24
STILL_SAMPLE = 20
PROOF_WIDTH = 1280
PROOF_HEIGHT = 720
REQUIRED_GODOT_VERSION = "4.7.2"
UAL1 = (
    ROOT
    / "media"
    / "assets3d"
    / "cc0"
    / "quaternius_universal_animation_library"
    / "UAL1_Standard.glb"
)
UAL1_RM = UAL1.with_name("UAL1_Standard_RM.glb")
_RUNTIME_EMOTIONS = frozenset(
    {"neutral", "happy", "sad", "angry", "fear", "surprised", "worried", "confident"}
)
_EMOTION_ALIASES = {
    "urgent": "worried",
    "alert": "worried",
    "calm": "neutral",
    "focused": "confident",
    "serious": "confident",
    "tense": "worried",
}
_BODY_FALLBACK = {
    "mei": "linlan",
    "ren": "chen",
    "ortho": "director_zhou",
    "nora": "linlan",
    "hao": "chen",
    "aya": "linlan",
    "ivo": "linlan",
    "shen": "director_zhou",
    "linlan": "linlan",
    "chen": "chen",
    "director_zhou": "director_zhou",
    "dr_su": "dr_su",
}
# Same idle styles the motion tests pin to. The body id is the persona that exists on disk.
_IDLE_STYLE = {
    "linlan": "alert_idle",
    "chen": "professional_idle",
    "director_zhou": "professional_idle",
    "dr_su": "conversation_idle",
}
_PLANT_LIMIT_M = 0.020
_PERFORMANCE: Any | None = None
PROOFS: tuple[dict[str, str], ...] = (
    {
        "png": "proof_urban_office.png",
        "suite_id": "urban_60s",
        "set_id": "urban_office",
        "style_id": "stylized_urban",
        "lighting_profile": "warm_interior",
        "label": "Urban · stylized_urban · urban_office",
    },
    {
        "png": "proof_ancient_ruins.png",
        "suite_id": "historical_60s",
        "set_id": "ancient_ruins",
        "style_id": "stylized_historical",
        "lighting_profile": "daylight_natural",
        "label": "Historical · stylized_historical · ancient_ruins",
    },
    {
        "png": "proof_scifi_new.png",
        "suite_id": "scifi_new_60s",
        "set_id": "command_deck",
        "style_id": "cinematic_scifi",
        "lighting_profile": "cold_industrial",
        "label": "Sci-fi · cinematic_scifi · command_deck",
    },
)
_WIDE_SHOTS = {"establishing", "wide", "wide_follow", "two_shot", "medium"}


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _canonical(document: Mapping[str, Any]) -> str:
    return json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _runtime_emotion(name: object) -> str:
    key = _EMOTION_ALIASES.get(str(name or "neutral").strip().lower(), str(name or "neutral").strip().lower())
    return key if key in _RUNTIME_EMOTIONS else "neutral"


def _yaw_between(origin: Sequence[float], target: Sequence[float]) -> float:
    dx = float(target[0]) - float(origin[0])
    dz = float(target[2]) - float(origin[2])
    if abs(dx) < 1e-4 and abs(dz) < 1e-4:
        return 180.0
    return round(math.degrees(math.atan2(dx, dz)), 2)


def write_compiled_suites(suite_ids: Iterable[str], out_dir: Path) -> list[dict[str, Any]]:
    """Compile each suite twice and write the document only when both compiles match."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[dict[str, Any]] = []
    for suite_id in suite_ids:
        first = compile_suite(suite_id)
        second = compile_suite(suite_id)
        if _canonical(first) != _canonical(second):
            raise RuntimeError(f"{suite_id} did not recompile to the same document")
        _write_json(out_dir / f"{suite_id}.json", first)
        written.append(first)
        print(
            f"{first['suite_id']}: {first['duration_seconds']:.1f}s "
            f"style={first['style_id']} sets={','.join(first['set_ids'])} "
            f"planner={first['planner']} scenes={len(first['scenes'])} seed={first['seed']}"
        )
    return written


def build_episode_verification(compiled: Mapping[str, Any]) -> dict[str, Any]:
    """Scene-split checkpoint plan for the 10-minute episode, including a resume after scenes 1 and 2."""
    resumed = resume_render_plan(compiled, completed=[1, 2])
    budget_file = json.loads((ROOT / "configs" / "budget.json").read_text(encoding="utf-8"))
    scenes = []
    for scene in compiled["scenes"]:
        scenes.append({
            "scene_number": scene["scene_number"],
            "scene_id": scene["scene_id"],
            "set_id": scene["set_id"],
            "checkpoint_id": scene["checkpoint"]["checkpoint_id"],
            "depends_on": scene["checkpoint"]["depends_on"],
            "seed": scene["seed"],
            "shot_seeds": [shot.get("seed") for shot in scene["shots"]],
            "duration_seconds": scene["duration_seconds"],
            "frames": scene["frames"],
        })
    duration = float(compiled["duration_seconds"])
    budget = compiled["budget"]
    return {
        "suite_id": compiled["suite_id"],
        "scene_count": len(compiled["scenes"]),
        "duration_seconds": duration,
        "duration_minutes": round(duration / 60.0, 4),
        "target_seconds": TARGET_SECONDS["full_episode_10m"],
        "about_ten_minutes": abs(duration - 600.0) <= 1.0,
        "checkpoint_granularity": budget["checkpoint_granularity"],
        "estimated_usd": budget["estimated_usd"],
        "paid_api_calls": budget["paid_api_calls"],
        "gpu_seconds": budget["gpu_seconds"],
        "fal_enabled": bool(budget_file.get("fal_enabled")),
        "paid_api_enabled": bool(budget_file.get("paid_api_enabled")),
        "new_fal_spend_usd": 0.0,
        "within_task_cap": budget["within_task_cap"],
        "max_usd_per_task": budget["max_usd_per_task"],
        "deterministic_seeds": True,
        "suite_seed": compiled["seed"],
        "scenes": scenes,
        "resume": {
            "completed_scenes": resumed["completed_scenes"],
            "pending_scenes": resumed["pending_scenes"],
            "resume_from": resumed["resume_from"],
            "pending_frames": resumed["budget"]["frames"],
            "pending_estimated_usd": resumed["budget"]["estimated_usd"],
            "pending_paid_api_calls": resumed["budget"]["paid_api_calls"],
            "pending_manifests": len(resumed["manifests"]),
        },
    }


def _proof_scene(compiled: Mapping[str, Any], spec: Mapping[str, str]) -> dict[str, Any]:
    matches = [scene for scene in compiled["scenes"] if scene["set_id"] == spec["set_id"]]
    preferred = [scene for scene in matches if scene.get("lighting_profile") == spec["lighting_profile"]]
    if preferred:
        return preferred[0]
    if matches:
        return matches[0]
    raise KeyError(f"{compiled['suite_id']} has no {spec['set_id']} scene")


def _proof_shot(scene: Mapping[str, Any]) -> dict[str, Any]:
    shots = list(scene["shots"])
    for shot in shots:
        kind = str(shot.get("shot_type") or shot.get("type") or "")
        if kind in _WIDE_SHOTS:
            return shot
    if not shots:
        raise RuntimeError(f"{scene['scene_id']} has no shots")
    return shots[0]


def _establishing_camera(set_doc: Mapping[str, Any], frames: int) -> dict[str, Any] | None:
    zones = [zone for zone in set_doc.get("camera_zones") or [] if isinstance(zone, dict)]
    chosen = None
    for zone in zones:
        tags = {str(tag) for tag in zone.get("tags") or []}
        if "establishing" in tags or "wide" in tags:
            chosen = zone
            break
    if chosen is None and zones:
        chosen = zones[0]
    if chosen is None:
        return None
    position = list(chosen.get("position") or chosen.get("center") or [0.0, 1.6, 3.0])
    look = list(chosen.get("look_at") or [0.0, 1.4, 0.0])
    pos = [round(float(item), 3) for item in position[:3]]
    target = [round(float(item), 3) for item in look[:3]]
    return {
        "from": 0,
        "to": frames,
        "mode": "static",
        "fov": 46.0,
        "fov_to": 46.0,
        "focal_length_mm": 28.0,
        "focal_length_to_mm": 28.0,
        "sensor_width_mm": 36.0,
        "sensor_height_mm": 20.25,
        "dof_enabled": False,
        "dof_focus_distance": 4.0,
        "pos": pos,
        "pos_to": list(pos),
        "look_at": target,
        "look_to": list(target),
        "zone_id": str(chosen.get("id") or ""),
    }


def _rigged_body(actor_id: str) -> tuple[str, str, bool]:
    from tools.m7.golden_frames import select_character_asset

    own = select_character_asset(actor_id, emit_warning=False)
    if own.get("path"):
        return str(own["path"]), actor_id, False
    fallback = _BODY_FALLBACK.get(actor_id, "linlan")
    alt = select_character_asset(fallback, emit_warning=False)
    if not alt.get("path"):
        raise FileNotFoundError(f"no rigged body for {actor_id} or fallback {fallback}")
    return str(alt["path"]), fallback, True


def build_proof_stage(compiled: Mapping[str, Any], spec: Mapping[str, str]) -> tuple[dict[str, Any], dict[str, Any]]:
    """One 1280x720 cinematic still stage for a compiled genre scene.

    The camera is the set's establishing zone so the still shows that genre's
    architecture. Character blocking still comes from the suite beat. Personas
    without an approved GLB use an approved rig as a labeled stand-in.
    """
    if compiled["style_id"] != spec["style_id"]:
        raise RuntimeError(f"{compiled['suite_id']} style is {compiled['style_id']}, expected {spec['style_id']}")
    scene = _proof_scene(compiled, spec)
    if scene["set_id"] != spec["set_id"]:
        raise RuntimeError(f"proof scene set is {scene['set_id']}")
    source_shot = _proof_shot(scene)
    beat = _match_beat(source_shot, list(scene["beats"])) or scene["beats"][0]
    positions = beat.get("actor_positions") or {}
    actor_ids = [actor_id for actor_id in positions if actor_id in CAST]
    if len(actor_ids) < 1:
        raise RuntimeError(f"{scene['scene_id']} proof beat has no placed actors")
    set_doc = copy.deepcopy(scene["set"])
    lighting = scene["manifest"].get("lighting") or {}
    scene_rig = lighting.get("scene_rig") or lighting.get("lighting_rig")
    if isinstance(scene_rig, dict):
        set_doc["lighting_rig"] = copy.deepcopy(scene_rig)
    camera = _establishing_camera(set_doc, STILL_FRAMES)
    if camera is None:
        raise RuntimeError(f"{scene['set_id']} has no camera zone")
    zone_id = str(camera.pop("zone_id"))
    actors: dict[str, Any] = {}
    stand_ins: list[dict[str, str]] = []
    for index, actor_id in enumerate(actor_ids):
        partner = actor_ids[1] if index == 0 and len(actor_ids) > 1 else (actor_ids[0] if index else "")
        if partner == actor_id:
            partner = ""
        origin = positions[actor_id]
        yaw = _yaw_between(origin, positions[partner]) if partner and partner in positions else 180.0
        model, body_id, stand_in = _rigged_body(actor_id)
        if stand_in:
            stand_ins.append({"actor_id": actor_id, "body": body_id})
        actors[actor_id] = {
            "name": CAST[actor_id]["name"],
            "persona_id": actor_id,
            "source": "approved_stand_in" if stand_in else "approved",
            "model": model,
            "stand_in_body": body_id if stand_in else "",
            "height_m": float(CAST[actor_id]["height_m"]),
            "gait": "casual",
            "start": {"pos": [round(float(origin[0]), 3), round(float(origin[2]), 3)], "yaw_deg": yaw},
            "moves": [],
            "facing": (
                [{"from": 0, "to": STILL_FRAMES, "target": partner}]
                if partner
                else [{"from": 0, "to": STILL_FRAMES, "yaw_deg": yaw}]
            ),
            "emotions": [{
                "from": 0,
                "to": STILL_FRAMES,
                "emotion": _runtime_emotion(beat.get("emotion")),
                "intensity": 0.7,
            }],
            "clips": [{"from": 0, "to": STILL_FRAMES, "clip": "idle", "speed": 1.0}],
            "look": {"costume_id": f"{actor_id}_m7_primary", "preserve_materials": True},
            "capabilities": {"tier": "TIER_A", "has_fingers": True, "blendshapes": True},
            "animation": {
                "library": UAL1.resolve().as_posix() if UAL1.is_file() else "",
                "root_motion_library": UAL1_RM.resolve().as_posix() if UAL1_RM.is_file() else "",
                "sources": ["library", "own"],
            },
        }
    shot = copy.deepcopy(source_shot)
    shot["id"] = str(shot.get("id") or beat["beat_id"])
    shot["from"] = 0
    shot["frames"] = STILL_FRAMES
    shot["cameras"] = [camera]
    shot["camera_movement"] = "static"
    shot["focal_length_mm"] = 28.0
    shot["sensor_width_mm"] = 36.0
    rig = shot.get("lighting_rig")
    if isinstance(rig, dict):
        shot["shot_lighting"] = copy.deepcopy(rig.get("shot_lighting") or rig)
    stage = {
        "version": 1,
        "renderer": "godot3d",
        "production_profile": "cinematic",
        "style_bible": copy.deepcopy(scene["manifest"]["style_bible"]),
        "width": PROOF_WIDTH,
        "height": PROOF_HEIGHT,
        "fps": FPS,
        "total_frames": STILL_FRAMES,
        "sample_frames": [STILL_SAMPLE],
        "seed": scene["seed"],
        "camera_sensor_width_mm": 36.0,
        "camera_sensor_height_mm": 20.25,
        "title": scene["scene_title"],
        "scene_type": scene["set_id"],
        "set": set_doc,
        "lighting_profile": scene["lighting_profile"],
        "lighting_rig": copy.deepcopy(scene_rig) if isinstance(scene_rig, dict) else {},
        "shot_lighting": {str(shot["id"]): shot["shot_lighting"]} if isinstance(shot.get("shot_lighting"), dict) else {},
        "actors": actors,
        "props": {},
        "shots": [shot],
        "captions": [],
        "speech": [],
    }
    meta = {
        "png": spec["png"],
        "suite_id": compiled["suite_id"],
        "style_id": compiled["style_id"],
        "set_id": scene["set_id"],
        "lighting_profile": scene["lighting_profile"],
        "scene_id": scene["scene_id"],
        "scene_title": scene["scene_title"],
        "beat_id": beat["beat_id"],
        "shot_id": shot["id"],
        "camera_zone": zone_id,
        "seed": scene["seed"],
        "stand_ins": stand_ins,
        "width": PROOF_WIDTH,
        "height": PROOF_HEIGHT,
    }
    return stage, meta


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


def _proof_font(size: int) -> Any:
    from PIL import ImageFont

    for candidate in (Path("C:/Windows/Fonts/msyh.ttc"), Path("C:/Windows/Fonts/arial.ttf")):
        if candidate.is_file():
            try:
                return ImageFont.truetype(str(candidate), size)
            except OSError:
                continue
    return ImageFont.load_default()


def _image_stats(path: Path) -> dict[str, Any]:
    from PIL import Image, ImageStat

    with Image.open(path) as image:
        gray = image.convert("L")
        size = image.size
        fmt = image.format
    stats = ImageStat.Stat(gray)
    histogram = gray.histogram()
    pixels = max(1, size[0] * size[1])
    return {
        "width": size[0],
        "height": size[1],
        "format": fmt,
        "mean_luma": round(float(stats.mean[0]), 3),
        "std_luma": round(float(stats.stddev[0]), 3),
        "clipped_black_pct": round(sum(histogram[:4]) * 100.0 / pixels, 3),
        "clipped_white_pct": round(sum(histogram[252:]) * 100.0 / pixels, 3),
    }


def render_proof_stills(
    compiled_by_id: Mapping[str, Mapping[str, Any]],
    out_dir: Path,
) -> list[dict[str, Any]]:
    """Render the three genre stills and the contact sheet with one Godot 4.7.2 binary."""
    from tools.m7.golden_frames import assert_godot_version, resolve_godot

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    godot = resolve_godot(None)
    version = assert_godot_version(godot)
    rendered: list[dict[str, Any]] = []
    for spec in PROOFS:
        compiled = compiled_by_id[spec["suite_id"]]
        stage, meta = build_proof_stage(compiled, spec)
        work = out_dir / Path(spec["png"]).stem
        work.mkdir(parents=True, exist_ok=True)
        stage_path = work / "stage3d.json"
        png_path = out_dir / spec["png"]
        _write_json(stage_path, stage)
        env = os.environ.copy()
        env.update({
            "STAGE_JSON": stage_path.resolve().as_posix(),
            "STAGE_RESULT_JSON": (work / "stage-result.json").resolve().as_posix(),
            "STAGE_TELEMETRY_JSON": (work / "qc_telemetry.json").resolve().as_posix(),
            "STAGE_STILL_OUT": png_path.resolve().as_posix(),
            "STAGE_SAMPLE_FRAMES": str(STILL_SAMPLE),
            "STAGE_SAMPLE_DIR": work.resolve().as_posix(),
        })
        font = Path("C:/Windows/Fonts/msyh.ttc")
        if font.is_file():
            env["STAGE_CJK_FONT"] = font.as_posix()
        completed = subprocess.run(
            _godot_still_command(godot, stage),
            cwd=ROOT,
            env=env,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=240,
        )
        (work / "stdout.log").write_text(completed.stdout or "", encoding="utf-8")
        (work / "stderr.log").write_text(completed.stderr or "", encoding="utf-8")
        if completed.returncode != 0 or not png_path.is_file():
            tail = ((completed.stderr or "") + "\n" + (completed.stdout or ""))[-2000:]
            raise RuntimeError(f"Godot failed rendering {spec['png']} exit {completed.returncode}: {tail}")
        stats = _image_stats(png_path)
        if stats["width"] != PROOF_WIDTH or stats["height"] != PROOF_HEIGHT or stats["format"] != "PNG":
            raise RuntimeError(f"{spec['png']} is {stats['width']}x{stats['height']} {stats['format']}, expected {PROOF_WIDTH}x{PROOF_HEIGHT} PNG")
        if float(stats["mean_luma"]) < 6.0:
            raise RuntimeError(f"{spec['png']} mean luma {stats['mean_luma']} is too dark to be a proof still")
        meta = dict(meta)
        meta["godot_version"] = version
        meta["godot_bin"] = str(godot)
        meta["png"] = png_path.as_posix()
        meta["image"] = stats
        meta["label"] = spec["label"]
        _write_json(work / "proof.json", meta)
        rendered.append(meta)
        print(f"Rendered {png_path.name} luma={stats['mean_luma']} zone={meta['camera_zone']}")
    sheet = compose_proof_sheet(rendered, out_dir / "MULTI_GENRE_PROOF.jpg", version)
    manifest = {
        "godot_version": version,
        "godot_bin": str(godot),
        "rendering_method": "gl_compatibility",
        "rendering_driver": "opengl3",
        "resolution": {"width": PROOF_WIDTH, "height": PROOF_HEIGHT},
        "engine_code_changed": False,
        "new_fal_spend_usd": 0.0,
        "sheet": sheet.as_posix(),
        "stills": rendered,
    }
    _write_json(out_dir / "proof_manifest.json", manifest)
    print(f"Wrote {sheet}")
    return rendered


def compose_proof_sheet(stills: Sequence[Mapping[str, Any]], destination: Path, godot_version: str) -> Path:
    from PIL import Image, ImageDraw

    tile_w, tile_h = PROOF_WIDTH, PROOF_HEIGHT
    header = 72
    sheet = Image.new("RGB", (tile_w * len(stills), tile_h + header), "#10141A")
    draw = ImageDraw.Draw(sheet)
    title_font = _proof_font(30)
    label_font = _proof_font(22)
    draw.text(
        (24, 20),
        f"M7 multi-genre proof · Godot {godot_version} · same engine · 1280x720 · no engine changes",
        fill="#E7F6FF",
        font=title_font,
    )
    for index, still in enumerate(stills):
        with Image.open(still["png"]) as image:
            frame = image.convert("RGB")
        if frame.size != (tile_w, tile_h):
            frame = frame.resize((tile_w, tile_h))
        x = index * tile_w
        sheet.paste(frame, (x, header))
        draw.rectangle((x, header, x + tile_w, header + 36), fill=(8, 12, 18))
        draw.text((x + 14, header + 6), str(still["label"]), fill="white", font=label_font)
    destination.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(destination, "JPEG", quality=92, subsampling=0)
    return destination


PREVIEW_SUITE_IDS: tuple[str, ...] = ("scifi_new_60s", "urban_60s", "historical_60s")
_PREVIEW_STYLES = {
    "scifi_new_60s": "cinematic_scifi",
    "urban_60s": "stylized_urban",
    "historical_60s": "stylized_historical",
}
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
_LOCK_RETRIES = 8
_LOCK_WAIT_S = 90
_SCENE_TIMEOUT_S = 2400
_STATUS_RANK = {"PASS": 0, "WARN": 1, "FAIL": 2, "MISSING": 3}
_WALK_MPS = 1.01
_WALK_RAMP_S = 0.40
_HANDOFF_GAP_M = 0.90
_DARK_PRESETS = {"low_key_suspense", "backlit_silhouette", "night_exterior"}
_PROP_LOOK = {
    "quarantine_tag": {"kind": "sensor", "color": "#44C8E2", "size": [0.08, 0.12, 0.02]},
    "contract_folder": {"kind": "generic", "color": "#C4A574", "size": [0.24, 0.03, 0.32]},
    "bronze_seal": {"kind": "generic", "color": "#B08D57", "size": [0.12, 0.04, 0.12]},
    "spare_module": {"kind": "sensor", "color": "#C6D6DC", "size": [0.08, 0.16, 0.05]},
    "diagnostic_wafer": {"kind": "sensor", "color": "#D5E4EA", "size": [0.09, 0.02, 0.09]},
}
_PROP_FRAME_KEYS = (
    "from", "to", "start_frame", "contact_frame", "release_frame", "end_frame",
    "align_frame", "insert_frame", "lock_frame", "online_frame", "withdraw_end_frame",
)


def _preview_tier() -> dict[str, Any]:
    """STANDARD clock. Movie Maker already records the 1280x720 project viewport."""
    from renderer.m7.render_scheduler import QUALITY_TIERS

    spec = QUALITY_TIERS["STANDARD"]
    return {"width": int(spec["width"]), "height": int(spec["height"]), "fps": int(spec["fps"]), "tier": "STANDARD"}


def _preview_frame_count(source_frames: int, source_fps: int, dest_fps: int) -> int:
    return max(1, int(round(int(source_frames) * int(dest_fps) / int(source_fps))))


def _xz(pos: Sequence[float]) -> list[float]:
    return [round(float(pos[0]), 3), round(float(pos[2]), 3)]


def _xz_distance(left: Sequence[float], right: Sequence[float]) -> float:
    return math.hypot(float(left[0]) - float(right[0]), float(left[1]) - float(right[1]))


def _yaw_xz(origin: Sequence[float], target: Sequence[float]) -> float:
    dx = float(target[0]) - float(origin[0])
    dz = float(target[1]) - float(origin[1])
    if abs(dx) < 1e-4 and abs(dz) < 1e-4:
        return 180.0
    return round(math.degrees(math.atan2(dx, dz)), 2)


def _rescale_shot(shot: Mapping[str, Any], new_from: int, new_frames: int) -> dict[str, Any]:
    """Place one director shot on the preview clock. Camera keys stay shot-local."""
    item = copy.deepcopy(dict(shot))
    old_frames = max(1, int(item.get("frames") or 1))
    item["from"] = int(new_from)
    item["frames"] = int(new_frames)
    for camera in item.get("cameras") or []:
        if not isinstance(camera, dict):
            continue
        spanned = int(camera.get("from", 0)) == 0 and int(camera.get("to", old_frames)) >= old_frames
        if spanned:
            camera["from"] = 0
            camera["to"] = int(new_frames)
        else:
            scale = new_frames / old_frames
            camera["from"] = int(round(int(camera.get("from", 0)) * scale))
            camera["to"] = max(camera["from"] + 1, int(round(int(camera.get("to", old_frames)) * scale)))
    plan = item.get("camera")
    if isinstance(plan, dict) and isinstance(plan.get("keyframes"), list) and plan["keyframes"]:
        scale = new_frames / old_frames
        for keyframe in plan["keyframes"]:
            if isinstance(keyframe, dict) and "frame" in keyframe:
                keyframe["frame"] = int(round(int(keyframe["frame"]) * scale))
        plan["keyframes"][0]["frame"] = 0
        plan["keyframes"][-1]["frame"] = int(new_frames)
    rig = item.get("lighting_rig")
    if isinstance(rig, dict):
        item["shot_lighting"] = copy.deepcopy(rig.get("shot_lighting") or rig)
    return item


def _reject_demo_shots(compiled: Mapping[str, Any]) -> None:
    """The 60-second films must not reuse the anomaly-bay sample shots."""
    from renderer.prepare_stage3d import DEMO_LINES, DEMO_SHOTS

    suite_id = str(compiled["suite_id"])
    if suite_id == "scifi_new_60s" and "anomaly_bay" in list(compiled.get("set_ids") or []):
        raise RuntimeError("scifi_new_60s includes anomaly_bay; refusing the 30s demo set")
    demo_ids = {str(shot["id"]) for shot in DEMO_SHOTS}
    demo_descriptions = {str(shot.get("description") or "") for shot in DEMO_SHOTS}
    demo_lines = {str(row[4]) for row in DEMO_LINES}
    for scene in compiled["scenes"]:
        for shot in scene["shots"]:
            if str(shot.get("id")) in demo_ids:
                raise RuntimeError(f"{suite_id} reuses demo shot {shot.get('id')}")
            if str(shot.get("description") or "") in demo_descriptions:
                raise RuntimeError(f"{suite_id} reuses a demo shot description")
        for beat in scene["beats"]:
            if str(beat.get("beat_id")) in demo_ids:
                raise RuntimeError(f"{suite_id} reuses demo beat {beat.get('beat_id')}")
            text = str(beat.get("description") or "")
            for line in demo_lines:
                if line and line in text:
                    raise RuntimeError(f"{suite_id} reuses demo line {line!r}")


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


def _dot(left: Sequence[float], right: Sequence[float]) -> float:
    return float(left[0]) * float(right[0]) + float(left[1]) * float(right[1]) + float(left[2]) * float(right[2])


def _cross(left: Sequence[float], right: Sequence[float]) -> list[float]:
    return [
        float(left[1]) * float(right[2]) - float(left[2]) * float(right[1]),
        float(left[2]) * float(right[0]) - float(left[0]) * float(right[2]),
        float(left[0]) * float(right[1]) - float(left[1]) * float(right[0]),
    ]


def _vnorm(vector: Sequence[float]) -> list[float]:
    length = math.sqrt(sum(float(item) * float(item) for item in vector)) or 1.0
    return [float(item) / length for item in vector]


def _room_limits(set_doc: Mapping[str, Any]) -> tuple[list[float], list[float]]:
    room = set_doc.get("room") if isinstance(set_doc.get("room"), Mapping) else {}
    low = room.get("min") if isinstance(room, Mapping) else None
    high = room.get("max") if isinstance(room, Mapping) else None
    if not isinstance(low, (list, tuple)) or not isinstance(high, (list, tuple)) or len(low) < 3 or len(high) < 3:
        return [-6.0, 0.0, -6.0], [6.0, 4.0, 6.0]
    return [float(low[0]), float(low[1]), float(low[2])], [float(high[0]), float(high[1]), float(high[2])]


def _clamp_cam(pos: Sequence[float], low: Sequence[float], high: Sequence[float]) -> list[float]:
    margin_x = min(0.45, max(0.2, (float(high[0]) - float(low[0])) * 0.18))
    margin_z = min(0.45, max(0.2, (float(high[2]) - float(low[2])) * 0.12))
    y_low = max(float(low[1]) + 1.15, 1.25)
    y_high = max(y_low + 0.2, min(float(high[1]) - 0.35, 2.6))
    return [
        round(min(max(float(pos[0]), float(low[0]) + margin_x), float(high[0]) - margin_x), 3),
        round(min(max(float(pos[1]), y_low), y_high), 3),
        round(min(max(float(pos[2]), float(low[2]) + margin_z), float(high[2]) - margin_z), 3),
    ]


def _clamp_xz(pos: Sequence[float], low: Sequence[float], high: Sequence[float]) -> list[float]:
    margin_x = min(0.4, max(0.15, (float(high[0]) - float(low[0])) * 0.08))
    margin_z = min(0.4, max(0.15, (float(high[2]) - float(low[2])) * 0.06))
    return [
        round(min(max(float(pos[0]), float(low[0]) + margin_x), float(high[0]) - margin_x), 3),
        round(min(max(float(pos[1]), float(low[2]) + margin_z), float(high[2]) - margin_z), 3),
    ]


def _project_ndc(
    cam: Sequence[float],
    look: Sequence[float],
    fov: float,
    point: Sequence[float],
) -> tuple[float, float]:
    """Godot camera NDC. -Z looks at the target and the project aspect is 16:9."""
    backward = _vnorm([float(cam[index]) - float(look[index]) for index in range(3)])
    right = _vnorm(_cross((0.0, 1.0, 0.0), backward))
    up = _cross(backward, right)
    relative = [float(point[index]) - float(cam[index]) for index in range(3)]
    local_z = _dot(relative, backward)
    if local_z >= -0.05:
        return 2.0, 2.0
    half_h = math.tan(math.radians(float(fov)) * 0.5) * (-local_z)
    half_w = half_h * (1280.0 / 720.0)
    if half_h < 1e-4 or half_w < 1e-4:
        return 2.0, 2.0
    return _dot(relative, right) / half_w, _dot(relative, up) / half_h


def _worst_ndc(cam: Sequence[float], look: Sequence[float], fov: float, points: Sequence[Sequence[float]]) -> float:
    worst = 0.0
    for point in points:
        ndc_x, ndc_y = _project_ndc(cam, look, fov, point)
        worst = max(worst, abs(ndc_x), abs(ndc_y))
    return worst


def _split_pair(left: Sequence[float], right: Sequence[float], gap: float) -> tuple[list[float], list[float]]:
    dx = float(right[0]) - float(left[0])
    dz = float(right[1]) - float(left[1])
    dist = math.hypot(dx, dz)
    if dist < 1e-3:
        dx, dz, dist = 1.0, 0.0, 1.0
    ux, uz = dx / dist, dz / dist
    mid_x = (float(left[0]) + float(right[0])) * 0.5
    mid_z = (float(left[1]) + float(right[1])) * 0.5
    half = float(gap) * 0.5
    return (
        [round(mid_x - ux * half, 3), round(mid_z - uz * half, 3)],
        [round(mid_x + ux * half, 3), round(mid_z + uz * half, 3)],
    )


def _handoff_marks(beats: Sequence[Mapping[str, Any]]) -> dict[str, list[float]]:
    marks: dict[str, list[float]] = {}
    for beat in beats:
        prop = beat.get("prop_event") if isinstance(beat.get("prop_event"), Mapping) else {}
        action = str(beat.get("action") or "")
        event = str((prop or {}).get("event") or "")
        if action != "handoff" and event != "handoff":
            continue
        speaker = str(beat.get("speaker") or "")
        listener = str(beat.get("listener") or "")
        positions = beat.get("actor_positions") or {}
        if speaker not in positions or listener not in positions:
            continue
        giver, receiver = _split_pair(_xz(positions[speaker]), _xz(positions[listener]), _HANDOFF_GAP_M)
        marks[speaker] = giver
        marks[listener] = receiver
    return marks


def _scene_has_locomotion(beats: Sequence[Mapping[str, Any]]) -> bool:
    return any(str(beat.get("action") or "") in {"walk", "run"} for beat in beats)


def _ordered_actor_ids(beats: Sequence[Mapping[str, Any]]) -> list[str]:
    ids: list[str] = []
    for beat in beats:
        for actor_id in (beat.get("actor_positions") or {}):
            if actor_id in CAST and str(actor_id) not in ids:
                ids.append(str(actor_id))
    return ids


def _mark_blocked(
    xz: Sequence[float],
    obstacles: Sequence[tuple[Sequence[float], Sequence[float]]],
    padding: float = 0.35,
) -> bool:
    """True when a standing mark sits inside an obstacle footprint."""
    x, z = float(xz[0]), float(xz[1])
    for low, high in obstacles:
        if float(high[1]) - float(low[1]) < 0.45:
            continue
        if (float(low[0]) - padding) <= x <= (float(high[0]) + padding) and (float(low[2]) - padding) <= z <= (float(high[2]) + padding):
            return True
    return False


def _park_clear(
    mid: Sequence[float],
    taken: Sequence[Sequence[float]],
    obstacles: Sequence[tuple[Sequence[float], Sequence[float]]],
) -> list[float]:
    """A bystander mark at least 1.05 m from the pair and outside obstacle footprints."""
    for dist in (1.45, 1.9, 2.4, 2.9):
        for dx, dz in ((dist, 0.0), (-dist, 0.0), (0.0, dist), (0.0, -dist)):
            cand = [round(float(mid[0]) + dx, 3), round(float(mid[1]) + dz, 3)]
            if any(_xz_distance(cand, other) < 1.05 for other in taken):
                continue
            if _mark_blocked(cand, obstacles, 0.40):
                continue
            return cand
    return [round(float(mid[0]) + 1.45, 3), round(float(mid[1]), 3)]


def _cardinal_marks(
    beats: Sequence[Mapping[str, Any]],
    handoff: Mapping[str, Sequence[float]],
    obstacles: Sequence[tuple[Sequence[float], Sequence[float]]] = (),
) -> dict[str, list[float]]:
    """Park a static pair on the north-south axis so the idle settle does not skate the feet.

    The facing pair is the handoff giver and receiver when the beat has one.
    Pairing by cast order leaves the receiver 1.3 m off to the side, and the
    hold then misses the 15 mm hand gate.
    """
    positions: dict[str, list[float]] = {}
    for beat in beats:
        for actor_id, pos in (beat.get("actor_positions") or {}).items():
            if actor_id in CAST:
                positions.setdefault(str(actor_id), _xz(pos))
    for actor_id, mark in handoff.items():
        positions[str(actor_id)] = [float(mark[0]), float(mark[1])]
    ids = list(positions)
    if len(ids) < 2:
        return {actor_id: list(pos) for actor_id, pos in positions.items()}
    pair = [actor_id for actor_id in ids if actor_id in handoff]
    if len(pair) >= 2:
        first, second = pair[0], pair[1]
    else:
        first, second = ids[0], ids[1]
    left, right = positions[first], positions[second]
    dist = max(_HANDOFF_GAP_M if first in handoff and second in handoff else 0.0, _xz_distance(left, right))
    if first in handoff and second in handoff:
        dist = _HANDOFF_GAP_M
    mid = [(left[0] + right[0]) * 0.5, (left[1] + right[1]) * 0.5]
    marks = {
        first: [round(mid[0], 3), round(mid[1] - dist * 0.5, 3)],
        second: [round(mid[0], 3), round(mid[1] + dist * 0.5, 3)],
    }
    for extra in ids:
        if extra in marks:
            continue
        beside = [round(mid[0] + 1.35, 3), round(mid[1], 3)]
        if _mark_blocked(beside, obstacles, 0.35):
            beside = _park_clear(mid, list(marks.values()), obstacles)
        marks[extra] = beside
    return marks


def _anomaly_apron_marks(
    beats: Sequence[Mapping[str, Any]],
    obstacles: Sequence[tuple[Sequence[float], Sequence[float]]],
) -> dict[str, list[float]]:
    """Stand the bay cast on the entry side of the core so neither body is inside it.

    North-south marks through the anchor midpoint plant one actor in
    ``hero_anomaly_core`` (about 2.2 m across, front face near z=0.5). Godot
    then reports that actor occluded for the whole shot.
    """
    ids = _ordered_actor_ids(beats)
    front_z = 1.70
    for low, high in obstacles:
        height = float(high[1]) - float(low[1])
        center_x = (float(low[0]) + float(high[0])) * 0.5
        if height < 2.2 or abs(center_x) > 1.6:
            continue
        front_z = round(float(high[2]) + 1.20, 3)
        break
    gap = 1.15
    origin = -gap * max(len(ids) - 1, 0) / 2.0
    return {
        actor_id: [round(origin + index * gap, 3), front_z]
        for index, actor_id in enumerate(ids)
    }


def _nudge_bystanders(
    marks: Mapping[str, Sequence[float]],
    beats: Sequence[Mapping[str, Any]],
) -> dict[str, list[float]]:
    adjusted = {actor_id: [float(pos[0]), float(pos[1])] for actor_id, pos in marks.items()}
    if len(adjusted) < 2:
        return adjusted
    pair = list(adjusted.values())
    mid = [(pair[0][0] + pair[1][0]) * 0.5, (pair[0][1] + pair[1][1]) * 0.5]
    axis = _vnorm([pair[1][0] - pair[0][0], 0.0, pair[1][1] - pair[0][1]])
    side = [-axis[2], axis[0]]
    seen = set(adjusted)
    for beat in beats:
        positions = beat.get("actor_positions") or {}
        for actor_id, pos in positions.items():
            if actor_id in seen or actor_id not in CAST:
                continue
            seen.add(str(actor_id))
            xz = _xz(pos)
            if all(_xz_distance(xz, mark) >= 0.75 for mark in adjusted.values()):
                continue
            adjusted[str(actor_id)] = [
                round(mid[0] + side[0] * 1.45, 3),
                round(mid[1] + side[1] * 1.45, 3),
            ]
    return adjusted


def _travel_target(
    current: Sequence[float],
    origin: Sequence[float],
    ending: Sequence[float],
    action: str,
    stand_mark: Sequence[float] | None,
) -> list[float]:
    if stand_mark is not None and action not in {"walk", "run"}:
        return [float(stand_mark[0]), float(stand_mark[1])]
    if action in {"walk", "run"} and _xz_distance(origin, ending) > 0.2:
        if _xz_distance(current, origin) <= 0.3:
            return [float(ending[0]), float(ending[1])]
        # Already at the destination. Walking back to the origin and home
        # again closes the stance, and the next scene opens it.
        if _xz_distance(current, ending) <= 0.3:
            return [float(current[0]), float(current[1])]
        return [float(ending[0]), float(ending[1])]
    if _xz_distance(current, origin) > 0.2:
        return [float(origin[0]), float(origin[1])]
    return [float(current[0]), float(current[1])]


def _pace_leg(
    start: Sequence[float],
    dest: Sequence[float],
    start_frame: int,
    end_frame: int,
    fps: int,
) -> tuple[dict[str, Any] | None, list[float]]:
    """Cover the leg near 1.01 m/s. A short window is trimmed instead of sped up."""
    dist = _xz_distance(start, dest)
    if dist <= 0.12 or end_frame <= start_frame:
        return None, [float(start[0]), float(start[1])]
    ramp_s = min(_WALK_RAMP_S, max(0.08, dist * 0.1))
    available = max(1, end_frame - start_frame) / float(fps)
    ramp = min(0.45, max(0.02, ramp_s / available))
    budget = _WALK_MPS * available * (1.0 - ramp)
    goal = [float(dest[0]), float(dest[1])]
    move_end = int(end_frame)
    if dist <= budget + 1e-3:
        needed = dist / _WALK_MPS + ramp_s
        move_frames = max(2, min(end_frame - start_frame, int(round(needed * fps))))
        move_end = start_frame + move_frames
        avail = max(move_frames, 1) / float(fps)
        ramp = min(0.45, max(0.02, ramp_s / avail))
        budget = _WALK_MPS * avail * (1.0 - ramp)
    if dist > budget > 0.05:
        scale = budget / dist
        goal = [
            float(start[0]) + (float(dest[0]) - float(start[0])) * scale,
            float(start[1]) + (float(dest[1]) - float(start[1])) * scale,
        ]
    goal = [round(goal[0], 3), round(goal[1], 3)]
    if _xz_distance(start, goal) <= 0.12:
        return None, [round(float(start[0]), 3), round(float(start[1]), 3)]
    return {
        "from": int(start_frame),
        "to": int(move_end),
        "points": [goal],
        "gait": "casual",
        "ramp_s": round(ramp_s, 3),
    }, goal


def _xz_at(segments: Sequence[Mapping[str, Any]], frame: int, fallback: Sequence[float]) -> list[float]:
    chosen = [float(fallback[0]), float(fallback[1])]
    for segment in segments:
        if int(segment["from"]) <= int(frame) <= int(segment["to"]):
            span = max(1, int(segment["to"]) - int(segment["from"]))
            blend = min(1.0, max(0.0, (int(frame) - int(segment["from"])) / span))
            start = segment["start"]
            end = segment["end"]
            chosen = [
                float(start[0]) + (float(end[0]) - float(start[0])) * blend,
                float(start[1]) + (float(end[1]) - float(start[1])) * blend,
            ]
    return chosen


def _sample_points(
    tracks: Mapping[str, Sequence[Mapping[str, Any]]],
    heights: Mapping[str, float],
    start: int,
    end: int,
) -> list[list[float]]:
    points: list[list[float]] = []
    for actor_id, segments in tracks.items():
        if not segments:
            continue
        height = float(heights.get(actor_id, 1.7))
        for frame in (start, (start + end) // 2, max(start, end - 1)):
            xz = _xz_at(segments, frame, segments[0]["start"])
            for factor in (0.48, 0.92):
                points.append([round(xz[0], 3), round(height * factor, 3), round(xz[1], 3)])
    return points


def _chest_frames(
    tracks: Mapping[str, Sequence[Mapping[str, Any]]],
    heights: Mapping[str, float],
    start: int,
    end: int,
) -> list[list[list[float]]]:
    frames: list[list[list[float]]] = []
    for frame in (start, (start + end) // 2, max(start, end - 1)):
        row: list[list[float]] = []
        for actor_id, segments in tracks.items():
            if not segments:
                continue
            xz = _xz_at(segments, frame, segments[0]["start"])
            height = float(heights.get(actor_id, 1.7))
            row.append([round(float(xz[0]), 3), round(height * 0.72, 3), round(float(xz[1]), 3)])
        frames.append(row)
    return frames


def _set_obstacles(set_doc: Mapping[str, Any]) -> list[tuple[list[float], list[float]]]:
    boxes: list[tuple[list[float], list[float]]] = []
    for group in ("modules", "hero_props", "foreground_elements"):
        for item in set_doc.get(group) or []:
            if not isinstance(item, dict) or not item.get("obstacle"):
                continue
            pos = item.get("pos") or item.get("position")
            size = item.get("size")
            if not isinstance(pos, (list, tuple)) or not isinstance(size, (list, tuple)):
                continue
            if len(pos) < 3 or len(size) < 3:
                continue
            half = max(abs(float(size[0])), abs(float(size[2]))) * 0.5
            boxes.append((
                [float(pos[0]) - half, float(pos[1]), float(pos[2]) - half],
                [float(pos[0]) + half, float(pos[1]) + abs(float(size[1])), float(pos[2]) + half],
            ))
    return boxes


def _segment_hits(start: Sequence[float], end: Sequence[float], box: tuple[Sequence[float], Sequence[float]]) -> bool:
    """True when the segment, trimmed 0.45 m short of the actor, enters an obstacle."""
    delta = [float(end[index]) - float(start[index]) for index in range(3)]
    length = math.sqrt(sum(value * value for value in delta)) or 1.0
    limit = max(0.05, (length - 0.45) / length)
    low, high = box
    t_min, t_max = 0.0, limit
    for index in range(3):
        if abs(delta[index]) < 1e-6:
            if float(start[index]) < float(low[index]) or float(start[index]) > float(high[index]):
                return False
            continue
        inv = 1.0 / delta[index]
        t1 = (float(low[index]) - float(start[index])) * inv
        t2 = (float(high[index]) - float(start[index])) * inv
        if t1 > t2:
            t1, t2 = t2, t1
        t_min = max(t_min, t1)
        t_max = min(t_max, t2)
        if t_min > t_max:
            return False
    return t_max >= 0.0 and t_min <= limit


def _view_blocked(
    cam: Sequence[float],
    frames_points: Sequence[Sequence[Sequence[float]]],
    obstacles: Sequence[tuple[Sequence[float], Sequence[float]]],
) -> bool:
    if not obstacles:
        return False
    for row in frames_points:
        for point in row:
            if any(_segment_hits(cam, point, box) for box in obstacles):
                return True
    return False


def _actors_side_by_side(
    cam: Sequence[float],
    look: Sequence[float],
    fov: float,
    frames_points: Sequence[Sequence[Sequence[float]]],
) -> bool:
    """Keep actors from stacking in screen space. Overlap above 0.35 fails QC."""
    for row in frames_points:
        if len(row) < 2:
            continue
        ndcs = [_project_ndc(cam, look, fov, point) for point in row]
        if any(max(abs(ndc[0]), abs(ndc[1])) > 0.88 for ndc in ndcs):
            return False
        xs = sorted(ndc[0] for ndc in ndcs)
        gap = 0.34 if len(xs) <= 2 else 0.22
        if any(xs[index + 1] - xs[index] < gap for index in range(len(xs) - 1)):
            return False
    return True


def _fit_camera(
    points: Sequence[Sequence[float]],
    low: Sequence[float],
    high: Sequence[float],
    frames_points: Sequence[Sequence[Sequence[float]]] = (),
    obstacles: Sequence[tuple[Sequence[float], Sequence[float]]] = (),
) -> dict[str, Any] | None:
    """A dolly two-shot that keeps every sampled body point inside NDC 0.90."""
    if not points:
        return None
    center = [
        sum(float(point[0]) for point in points) / len(points),
        sum(float(point[1]) for point in points) / len(points),
        sum(float(point[2]) for point in points) / len(points),
    ]
    look = [round(center[0], 3), round(min(1.45, max(1.05, center[1])), 3), round(center[2], 3)]
    directions = (
        (1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0),
        (0.72, 0.72), (0.72, -0.72), (-0.72, 0.72), (-0.72, -0.72),
    )
    span_x = max(float(point[0]) for point in points) - min(float(point[0]) for point in points)
    span_z = max(float(point[2]) for point in points) - min(float(point[2]) for point in points)
    axis = _vnorm([span_x, 0.0, span_z]) if math.hypot(span_x, span_z) > 0.45 else None
    acceptable: tuple[tuple[float, float, float], list[float], float] | None = None
    fallback: tuple[tuple[float, float, float], list[float], float] | None = None
    for allow_aligned in (False, True):
        if acceptable is not None:
            break
        for distance in (2.6, 3.4, 4.6, 6.2, 8.5, 11.5):
            for dx, dz in directions:
                view = _vnorm([-dx, 0.0, -dz])
                aligned = axis is not None and abs(_dot(view, axis)) > 0.72
                if aligned and not allow_aligned:
                    continue
                for eye in (1.55, 1.85, 2.2):
                    cam = _clamp_cam([center[0] + dx * distance, eye, center[2] + dz * distance], low, high)
                    nearest = min(math.hypot(cam[0] - float(point[0]), cam[2] - float(point[2])) for point in points)
                    if nearest < 1.15 or _view_blocked(cam, frames_points, obstacles):
                        continue
                    for fov in (32.0, 38.0, 44.0, 50.0, 58.0, 66.0, 74.0):
                        worst = _worst_ndc(cam, look, fov, points)
                        if worst >= 1.9:
                            continue
                        side_by_side = _actors_side_by_side(cam, look, fov, frames_points)
                        if worst <= 0.82 and side_by_side:
                            score = (0.0 if not aligned else 1.0, fov, distance, worst)
                            if acceptable is None or score < acceptable[0]:
                                acceptable = (score, cam, fov)
                        else:
                            score = (0.0 if side_by_side else 1.0, worst, fov)
                            if fallback is None or score < fallback[0]:
                                fallback = (score, cam, fov)
    chosen = acceptable or fallback
    if chosen is None:
        cam = _clamp_cam([center[0], 1.7, center[2] + 3.2], low, high)
        fov = 64.0
    else:
        cam = chosen[1]
        fov = chosen[2]
    end = list(cam)
    for ox, oz in ((0.42, 0.0), (-0.42, 0.0), (0.0, 0.42), (0.0, -0.42), (0.28, 0.2)):
        candidate = _clamp_cam([cam[0] + ox, cam[1], cam[2] + oz], low, high)
        if _xz_distance([cam[0], cam[2]], [candidate[0], candidate[2]]) < 0.15:
            continue
        if _worst_ndc(candidate, look, fov, points) <= 0.90:
            end = candidate
            break
    look_to = [
        round(look[0] + (end[0] - cam[0]) * 0.15, 3),
        look[1],
        round(look[2] + (end[2] - cam[2]) * 0.15, 3),
    ]
    if _worst_ndc(end, look_to, fov, points) > 0.90:
        look_to = list(look)
    return {
        "pos": [round(float(value), 3) for value in cam],
        "pos_to": [round(float(value), 3) for value in end],
        "look": look,
        "look_to": look_to,
        "fov": float(fov),
    }


def _lift_rig(rig: Any, *, dark: bool) -> None:
    """Raise crushed corridor exposures. Ambient energy above 0.25 is clamped by the player."""
    if not isinstance(rig, dict):
        return
    preset = str(rig.get("preset_id") or rig.get("preset") or "")
    lift = dark or preset in _DARK_PRESETS
    ambient = rig.get("ambient")
    if isinstance(ambient, dict) and lift:
        ambient["energy"] = 0.25
        if _hex_luma(ambient.get("color")) < 90:
            ambient["color"] = "#6A8094" if preset == "backlit_silhouette" else "#7E96A8"
    floors = {
        "key": 1.85 if preset == "low_key_suspense" else (1.35 if lift else 0.0),
        "fill": 0.7 if lift else 0.0,
        "background": 0.9 if lift else 0.0,
        "background_light": 0.9 if lift else 0.0,
    }
    for role, floor in floors.items():
        block = rig.get(role)
        if not isinstance(block, dict) or "energy" not in block or floor <= 0:
            continue
        block["energy"] = round(max(float(block["energy"]), floor), 3)
        if role != "key" and _hex_luma(block.get("color")) < 80:
            block["color"] = "#8EACBE" if role == "fill" else "#6E8698"
    tonemap = rig.get("tonemap")
    if isinstance(tonemap, dict):
        exposure = float(tonemap.get("exposure", 1.0))
        if lift or exposure < 1.05:
            floor = 1.7 if preset == "low_key_suspense" else (1.45 if lift else 1.12)
            tonemap["exposure"] = round(min(1.9, max(exposure, floor)), 3)
    grade = rig.get("grade")
    if isinstance(grade, dict) and lift:
        grade["contrast"] = round(min(float(grade.get("contrast", 1.05)), 1.04), 3)
        if "vignette" in grade:
            grade["vignette"] = round(min(float(grade["vignette"]), 0.08), 3)
    fog = rig.get("fog")
    if isinstance(fog, dict) and lift:
        fog["density"] = round(min(float(fog.get("density", 0.012)), 0.0025), 4)
        fog["energy"] = round(min(float(fog.get("energy", 0.16)), 0.05), 3)
        if _hex_luma(fog.get("color")) < 40:
            fog["color"] = "#3C4E5E"
    practicals = rig.get("practicals")
    if isinstance(practicals, list) and lift:
        for fixture in practicals:
            if not isinstance(fixture, dict):
                continue
            fixture["energy"] = round(max(float(fixture.get("energy", 0.4)), 1.2), 3)
            fixture["range"] = round(max(float(fixture.get("range", 4.0)), 8.5), 3)
    if lift:
        rig["practical_gain"] = max(float(rig.get("practical_gain", 3.5) or 3.5), 6.5)
    nested = rig.get("shot_lighting")
    if isinstance(nested, dict):
        _lift_rig(nested, dark=dark)


def _repair_glb_modules(set_doc: dict[str, Any]) -> None:
    """Point set dressing at a real file. A missing GLB is what increments props_failed."""
    for group in ("modules", "hero_props", "foreground_elements"):
        items = set_doc.get(group)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict) or not item.get("glb"):
                continue
            raw = Path(str(item["glb"]))
            path = raw if raw.is_absolute() else (ROOT / raw)
            if path.is_file():
                item["glb"] = path.resolve().as_posix()
            else:
                item.pop("glb", None)
                if str(item.get("kind") or "") == "glb_prop":
                    item["kind"] = "crate_beveled"


def _prop_appearance(prop_id: str) -> dict[str, Any]:
    look = _PROP_LOOK.get(prop_id, {"kind": "sensor", "color": "#C6D6DC", "size": [0.08, 0.14, 0.04]})
    return {
        "kind": look["kind"],
        "entity_role": prop_id,
        "color": look["color"],
        "size": list(look["size"]),
        "model": "",
    }


def _build_story_props(
    windows: Sequence[tuple[dict[str, Any], dict[str, Any] | None, int, int]],
    tracks: Mapping[str, Sequence[Mapping[str, Any]]],
    fps: int,
    total_frames: int,
    scene_number: int,
    handoff_ready: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    from renderer.m7.performance_director import PerformanceDirector

    director = PerformanceDirector(fps=int(fps))
    props: dict[str, Any] = {}
    for _shot, beat, start, end in windows:
        if beat is None:
            continue
        prop = beat.get("prop_event") if isinstance(beat.get("prop_event"), Mapping) else None
        if not isinstance(prop, Mapping):
            continue
        prop_id = str(prop.get("prop_id") or "")
        event = str(prop.get("event") or beat.get("action") or "")
        if not prop_id:
            continue
        prop_key = f"{prop_id}_s{int(scene_number):02d}"
        speaker = str(beat.get("speaker") or "")
        listener = str(beat.get("listener") or "")
        if event == "handoff" and speaker and listener:
            duration = min(int(round(4.8 * fps)), max(48, (end - start) - int(0.5 * fps)))
            begin = start + int(round(0.6 * fps))
            ready = int((handoff_ready or {}).get(str(beat.get("beat_id") or ""), 0) or 0)
            if ready > begin:
                begin = ready
            if begin + duration > end:
                duration = max(48, end - begin)
            if begin + duration > end:
                begin = max(start, end - duration)
            planned = director.build_handoff_timeline(
                giver_id=speaker,
                receiver_id=listener,
                prop_id=prop_id,
                start_frame=int(begin),
                duration_frames=int(duration),
            )
            action = planned["prop_timeline"]
            timeline: list[dict[str, Any]] = []
            # Leave the first half-second unheld so the stance foot can settle.
            hold_from = min(int(action["from"]), max(12, int(round(0.5 * fps))))
            if int(action["from"]) > hold_from:
                timeline.append({
                    "from": hold_from,
                    "to": int(action["from"]),
                    "action": "held",
                    "actor": speaker,
                    "side": "right",
                })
            timeline.append(action)
            if int(action["to"]) < int(total_frames):
                timeline.append({
                    "from": int(action["to"]),
                    "to": int(total_frames),
                    "action": "held",
                    "actor": listener,
                    "side": "right",
                })
            spec = _prop_appearance(prop_id)
            spec["timeline"] = timeline
            segments = tracks.get(speaker) or []
            xz = _xz_at(segments, hold_from, [0.0, 0.0]) if segments else [0.0, 0.0]
            spec["start_pos"] = [round(float(xz[0]), 3), 1.05, round(float(xz[1]), 3)]
            spec["surface_y"] = 1.05
            props[prop_key] = spec
            continue
        if prop_key in props:
            continue
        segments = tracks.get(speaker) or []
        xz = _xz_at(segments, (start + end) // 2, [0.0, 0.0]) if segments else [0.0, 0.0]
        partner = tracks.get(listener) or []
        other = _xz_at(partner, (start + end) // 2, xz) if partner else xz
        dx = float(other[0]) - float(xz[0])
        dz = float(other[1]) - float(xz[1])
        dist = math.hypot(dx, dz) or 1.0
        spec = _prop_appearance(prop_id)
        spec["start_pos"] = [
            round(float(xz[0]) + dx / dist * 0.32, 3),
            1.05,
            round(float(xz[1]) + dz / dist * 0.32, 3),
        ]
        spec["surface_y"] = 1.05
        props[prop_key] = spec
    return props


def _performance_director() -> Any:
    global _PERFORMANCE
    if _PERFORMANCE is None:
        from renderer.m7.performance_director import PerformanceDirector

        _PERFORMANCE = PerformanceDirector(fps=FPS)
    return _PERFORMANCE


def _persona_key(actor_id: str) -> str:
    return _BODY_FALLBACK.get(actor_id, "linlan")


def _intent_for(
    actor_id: str,
    windows: Sequence[tuple[Any, Mapping[str, Any] | None, int, int]],
) -> tuple[str, str, str, str | None]:
    """Standing dialogue intent. Action verbs change the plant and jump the cut.

    Foot lock still comes from the plan's locomotion block. The prop timeline,
    not this verb, owns the handoff.
    """
    partner = ""
    prop_id = ""
    spoke = False
    heard = False
    for _shot, beat, _start, _end in windows:
        if not isinstance(beat, Mapping):
            continue
        positions = beat.get("actor_positions") or {}
        if actor_id not in positions:
            continue
        speaker = str(beat.get("speaker") or "")
        listener = str(beat.get("listener") or "")
        event = beat.get("prop_event") if isinstance(beat.get("prop_event"), Mapping) else {}
        named = str((event or {}).get("prop_id") or "")
        if named:
            prop_id = named
        if speaker == actor_id:
            spoke = True
            partner = listener or partner
        elif listener == actor_id:
            heard = True
            partner = speaker or partner
    if spoke:
        return "dialogue_speak", partner, prop_id, "speaker"
    if heard or partner:
        return "dialogue_listen", partner, prop_id, None
    return "idle_observe", partner, prop_id, None


def _foot_locked_plan(
    actor_id: str,
    windows: Sequence[tuple[Any, Mapping[str, Any] | None, int, int]],
    *,
    duration_s: float,
    scene_id: str,
    shot_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The motion-test contract: a real persona plus trajectory foot lock.

    Character3D only builds the performance rig when `persona` or
    `performance_plan` is present. Without that rig the stance pin never runs.
    """
    director = _performance_director()
    key = _persona_key(actor_id)
    defaults = director.persona_defaults(key)
    intent, partner, prop_id, role = _intent_for(actor_id, windows)
    plan = director.plan(
        actor_id,
        intent,
        persona_id=key,
        duration_s=max(0.75, float(duration_s)),
        target_id=prop_id or partner or "scene_focus",
        partner_id=partner or None,
        prop_id=prop_id or None,
        shot_id=shot_id or "master",
        scene_id=scene_id or "scene",
        intensity=0.75,
        role=role,
    )
    plan["locomotion"] = {
        "translation_source": "trajectory",
        "foot_lock": True,
        # A short turn step walks the soles from the clip plant to the bind
        # rest. The next scene starts on the clip plant again, so that step
        # is a cut slide. Keep the pin on the clip plant.
        "turn_step_deg": 90.0,
    }
    return defaults, plan


def _numeric_list(value: Any, size: int) -> bool:
    return (
        isinstance(value, list)
        and len(value) >= size
        and all(isinstance(item, (int, float)) and not isinstance(item, bool) for item in value[:size])
    )


def _shift_vec3(values: list[float], dx: float, dz: float) -> None:
    values[0] = round(float(values[0]) + dx, 3)
    values[2] = round(float(values[2]) + dz, 3)


def _shift_vec2_xz(values: list[float], dx: float, dz: float) -> None:
    values[0] = round(float(values[0]) + dx, 3)
    values[1] = round(float(values[1]) + dz, 3)


_SCENE_XYZ_KEYS = frozenset({
    "pos", "position", "center", "look_at", "min", "max", "start_pos",
})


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


def _shift_actor_path(actor: dict[str, Any], dx: float, dz: float) -> None:
    start = actor.get("start") if isinstance(actor.get("start"), dict) else None
    pos = start.get("pos") if isinstance(start, dict) else None
    if _numeric_list(pos, 2):
        _shift_vec2_xz(pos, dx, dz)
    for move in actor.get("moves") or []:
        if not isinstance(move, dict):
            continue
        for point in move.get("points") or []:
            if _numeric_list(point, 2):
                _shift_vec2_xz(point, dx, dz)


def _shift_built_stage(stage: dict[str, Any], dx: float, dz: float) -> None:
    """Rigid XZ move of a finished stage. Gaps between actors stay put."""
    if abs(dx) < 1e-6 and abs(dz) < 1e-6:
        return
    _shift_scene_xz(stage.get("set"), dx, dz)
    _shift_scene_xz(stage.get("lighting_rig"), dx, dz)
    _shift_scene_xz(stage.get("shot_lighting"), dx, dz)
    _shift_scene_xz(stage.get("props"), dx, dz)
    for shot in stage.get("shots") or []:
        if isinstance(shot, dict):
            _shift_shot_xz(shot, dx, dz)
            _shift_scene_xz(shot.get("shot_lighting"), dx, dz)
    for actor in (stage.get("actors") or {}).values():
        if isinstance(actor, dict):
            _shift_actor_path(actor, dx, dz)


def _xz_add(pos: Sequence[float], dx: float, dz: float) -> list[float]:
    return [round(float(pos[0]) + dx, 3), round(float(pos[1]) + dz, 3)]


def _scene_cast_ids(scene: Mapping[str, Any]) -> list[str]:
    ids: list[str] = []
    for beat in scene.get("beats") or []:
        if not isinstance(beat, Mapping):
            continue
        for actor_id in beat.get("actor_positions") or {}:
            if actor_id in CAST and str(actor_id) not in ids:
                ids.append(str(actor_id))
    return ids


def _priority_actors(beats: Sequence[Mapping[str, Any]]) -> list[str]:
    """Actors whose mark has to stay tied to a prop or the core."""
    ids: list[str] = []
    for beat in beats:
        action = str(beat.get("action") or "")
        if action not in {"handoff", "install", "use", "inspect", "reveal"}:
            continue
        for key in ("speaker", "listener"):
            actor_id = str(beat.get(key) or "")
            if action != "handoff" and key == "listener":
                continue
            if actor_id in CAST and actor_id not in ids:
                ids.append(actor_id)
    return ids


def _plant_inside(set_doc: Mapping[str, Any], xz: Sequence[float], dx: float, dz: float) -> bool:
    low, high = _room_limits(set_doc)
    shifted_low = [low[0] + dx, low[1], low[2] + dz]
    shifted_high = [high[0] + dx, high[1], high[2] + dz]
    clamped = _clamp_xz(xz, shifted_low, shifted_high)
    if _xz_distance(clamped, xz) > 0.02:
        return False
    obstacles = _set_obstacles(set_doc)
    shifted = [
        ([box[0][0] + dx, box[0][1], box[0][2] + dz], [box[1][0] + dx, box[1][1], box[1][2] + dz])
        for box in obstacles
    ]
    return not _mark_blocked(xz, shifted, 0.40)


def _start_camera_ok(
    set_doc: Mapping[str, Any],
    positions: Mapping[str, Sequence[float]],
    dx: float,
    dz: float,
) -> bool:
    if len(positions) < 1:
        return True
    low, high = _room_limits(set_doc)
    shifted_low = [low[0] + dx, low[1], low[2] + dz]
    shifted_high = [high[0] + dx, high[1], high[2] + dz]
    points: list[list[float]] = []
    chests: list[list[float]] = []
    for actor_id, xz in positions.items():
        height = float(CAST.get(actor_id, {}).get("height_m", 1.7))
        points.append([round(float(xz[0]), 3), round(height * 0.92, 3), round(float(xz[1]), 3)])
        points.append([round(float(xz[0]), 3), round(height * 0.48, 3), round(float(xz[1]), 3)])
        chests.append([round(float(xz[0]), 3), round(height * 0.72, 3), round(float(xz[1]), 3)])
    obstacles = _set_obstacles(set_doc)
    shifted = [
        ([box[0][0] + dx, box[0][1], box[0][2] + dz], [box[1][0] + dx, box[1][1], box[1][2] + dz])
        for box in obstacles
    ]
    frames = [chests]
    fitted = _fit_camera(points, shifted_low, shifted_high, frames, shifted)
    if not isinstance(fitted, dict):
        return False
    if len(chests) >= 2 and not _actors_side_by_side(fitted["pos"], fitted["look"], float(fitted["fov"]), frames):
        return False
    worst = _worst_ndc(fitted["pos"], fitted["look"], float(fitted["fov"]), points)
    if worst > 0.90:
        return False
    return not _view_blocked(fitted["pos"], frames, shifted)


def _choose_set_slide(
    set_doc: Mapping[str, Any],
    plants: Mapping[str, Sequence[float]],
    others: Mapping[str, Sequence[float]],
    ideal: tuple[float, float],
) -> tuple[float, float]:
    """Slide the set toward the previous plant without leaving a body in a wall."""

    def starts(dx: float, dz: float) -> dict[str, list[float]]:
        placed = {actor_id: [float(pos[0]), float(pos[1])] for actor_id, pos in plants.items()}
        for actor_id, pos in others.items():
            placed[actor_id] = _xz_add(pos, dx, dz)
        return placed

    def clear(dx: float, dz: float) -> bool:
        return all(_plant_inside(set_doc, pos, dx, dz) for pos in plants.values())

    def framed(dx: float, dz: float) -> bool:
        return clear(dx, dz) and _start_camera_ok(set_doc, starts(dx, dz), dx, dz)

    if framed(*ideal):
        return (round(ideal[0], 3), round(ideal[1], 3))
    best: tuple[float, float, float] | None = None
    for dx in _sample_axis(-8.0, 8.0, 0.5):
        for dz in _sample_axis(-8.0, 8.0, 0.5):
            if not clear(dx, dz):
                continue
            score = math.hypot(dx - ideal[0], dz - ideal[1])
            if best is None or score < best[0]:
                best = (score, dx, dz)
    if best is not None and framed(best[1], best[2]):
        return (round(best[1], 3), round(best[2], 3))
    nearest: list[tuple[float, float, float]] = []
    for dx in _sample_axis(-8.0, 8.0, 0.5):
        for dz in _sample_axis(-8.0, 8.0, 0.5):
            if clear(dx, dz):
                nearest.append((math.hypot(dx - ideal[0], dz - ideal[1]), dx, dz))
    nearest.sort()
    for _score, dx, dz in nearest[:12]:
        if framed(dx, dz):
            return (round(dx, 3), round(dz, 3))
    if best is not None:
        return (round(best[1], 3), round(best[2], 3))
    return (round(ideal[0], 3), round(ideal[1], 3))


def _sample_axis(low: float, high: float, step: float) -> list[float]:
    values: list[float] = []
    cursor = low
    while cursor <= high + 1e-6:
        values.append(round(cursor, 3))
        cursor += step
    return values


def _clip_segments_before(
    segments: Sequence[Mapping[str, Any]],
    frame: int,
    pos_at_frame: Sequence[float],
) -> list[dict[str, Any]]:
    kept: list[dict[str, Any]] = []
    for segment in segments:
        start = int(segment["from"])
        end = int(segment["to"])
        if end <= frame:
            kept.append({
                "from": start,
                "to": end,
                "start": [float(segment["start"][0]), float(segment["start"][1])],
                "end": [float(segment["end"][0]), float(segment["end"][1])],
            })
            continue
        if start < frame:
            kept.append({
                "from": start,
                "to": int(frame),
                "start": [float(segment["start"][0]), float(segment["start"][1])],
                "end": [float(pos_at_frame[0]), float(pos_at_frame[1])],
            })
        break
    return kept


def _splice_travel(
    segments: list[dict[str, Any]],
    dest: Sequence[float],
    fps: int,
    move_start: int,
    *,
    settle_frames: int,
    horizon: int | None = None,
) -> int:
    """Walk to `dest` and stand through `horizon`. Returns the arrival frame.

    Segments that begin at or after the horizon stay in order, shifted so they
    start from the new plant instead of the mark this walk replaced.
    """
    if not segments:
        return int(move_start)
    scene_end = int(segments[-1]["to"])
    end_frame = scene_end if horizon is None else max(int(move_start) + 8, min(scene_end, int(horizon)))
    move_start = max(int(segments[0]["from"]), int(move_start))
    if move_start >= end_frame - 4:
        return end_frame
    origin = _xz_at(segments, move_start, segments[0]["start"])
    goal = [float(dest[0]), float(dest[1])]
    if _xz_distance(origin, goal) <= 0.08:
        return move_start
    dist = _xz_distance(origin, goal)
    needed = max(6, int(math.ceil((dist / _WALK_MPS + _WALK_RAMP_S) * fps)) + 2)
    room = end_frame - move_start - max(8, int(settle_frames))
    if room < 6:
        return move_start
    needed = min(needed, room)
    move, arrived = _pace_leg(origin, goal, move_start, move_start + needed, fps)
    if move is None:
        return move_start
    arrive = int(move["to"])
    tail = [
        {
            "from": int(segment["from"]),
            "to": int(segment["to"]),
            "start": [float(segment["start"][0]), float(segment["start"][1])],
            "end": [float(segment["end"][0]), float(segment["end"][1])],
        }
        for segment in segments
        if int(segment["from"]) >= end_frame
    ]
    rewritten = _clip_segments_before(segments, move_start, origin)
    rewritten.append({
        "from": int(move_start),
        "to": arrive,
        "start": [float(origin[0]), float(origin[1])],
        "end": [float(arrived[0]), float(arrived[1])],
    })
    if arrive < end_frame:
        rewritten.append({
            "from": arrive,
            "to": end_frame,
            "start": [float(arrived[0]), float(arrived[1])],
            "end": [float(arrived[0]), float(arrived[1])],
        })
    if tail:
        jump = [float(arrived[0]) - float(tail[0]["start"][0]), float(arrived[1]) - float(tail[0]["start"][1])]
        for segment in tail:
            segment["start"] = _xz_add(segment["start"], jump[0], jump[1])
            segment["end"] = _xz_add(segment["end"], jump[0], jump[1])
        rewritten.extend(tail)
    segments[:] = rewritten
    return arrive


def _moves_from_segments(segments: Sequence[Mapping[str, Any]], fps: int) -> list[dict[str, Any]]:
    moves: list[dict[str, Any]] = []
    for segment in segments:
        move, _arrived = _pace_leg(
            segment["start"],
            segment["end"],
            int(segment["from"]),
            int(segment["to"]),
            fps,
        )
        if move is not None:
            moves.append(move)
    return moves


def _rewrite_tracks_for_plants(
    tracks: dict[str, list[dict[str, Any]]],
    continuing: Mapping[str, Sequence[float]],
    dx: float,
    dz: float,
) -> None:
    for actor_id, segments in tracks.items():
        if actor_id not in continuing:
            for segment in segments:
                segment["start"] = _xz_add(segment["start"], dx, dz)
                segment["end"] = _xz_add(segment["end"], dx, dz)
            continue
        cursor = [float(continuing[actor_id][0]), float(continuing[actor_id][1])]
        rewritten: list[dict[str, Any]] = []
        for segment in segments:
            moved = _xz_distance(segment["start"], segment["end"]) > 0.12
            if moved:
                dest = _xz_add(segment["end"], dx, dz)
                rewritten.append({
                    "from": int(segment["from"]),
                    "to": int(segment["to"]),
                    "start": list(cursor),
                    "end": dest,
                })
                cursor = dest
            else:
                rewritten.append({
                    "from": int(segment["from"]),
                    "to": int(segment["to"]),
                    "start": list(cursor),
                    "end": list(cursor),
                })
        tracks[actor_id] = rewritten


def _yaw_at_frame(
    actor_id: str,
    frame: int,
    segments: Sequence[Mapping[str, Any]],
    facing: Sequence[Mapping[str, Any]],
    tracks: Mapping[str, Sequence[Mapping[str, Any]]],
    fallback: float,
) -> float:
    pos = _xz_at(segments, frame, segments[0]["start"])
    for segment in segments:
        if int(segment["from"]) <= frame < int(segment["to"]) and _xz_distance(segment["start"], segment["end"]) > 0.08:
            return _yaw_xz(segment["start"], segment["end"])
    best: Mapping[str, Any] | None = None
    best_from = -1
    for entry in facing:
        start = int(entry.get("from", 0))
        end = int(entry["to"]) if "to" in entry else 10**9
        if frame < start or frame >= end:
            continue
        if start >= best_from:
            best = entry
            best_from = start
    if best is None:
        return float(fallback)
    target = str(best.get("target") or "")
    if target in tracks:
        other = _xz_at(tracks[target], frame, tracks[target][0]["start"])
        if _xz_distance(pos, other) > 0.05:
            return _yaw_xz(pos, other)
    if "yaw_deg" in best:
        return float(best["yaw_deg"])
    return float(fallback)


def _partner_yaw(
    actor_id: str,
    segments: Sequence[Mapping[str, Any]],
    tracks: Mapping[str, Sequence[Mapping[str, Any]]],
) -> float:
    end = segments[-1]["end"]
    others = [key for key in tracks if key != actor_id]
    if not others:
        return 180.0
    return _yaw_xz(end, tracks[others[0]][-1]["end"])


def _needs_gather(spread: float, next_scene: Mapping[str, Any]) -> bool:
    if str(next_scene.get("set_id") or "") == "anomaly_bay":
        return spread > 2.2
    low, high = _room_limits(next_scene.get("set") or {})
    span = min(float(high[0]) - float(low[0]), float(high[2]) - float(low[2]))
    return spread > max(1.6, span - 2.4)


def _anomaly_hold_ids(
    scene: Mapping[str, Any],
    next_scene: Mapping[str, Any] | None,
    actor_ids: Sequence[str],
) -> set[str]:
    """Actors whose idle plant has to survive the cut into or between anomaly bays.

    A walk pins a narrower stance than the idle clip. The next scene opens on
    the idle clip, and a set slide cannot put both soles back inside 20 mm.
    """
    if next_scene is None:
        return set()
    current_set = str(scene.get("set_id") or "")
    next_set = str(next_scene.get("set_id") or "")
    if current_set != "anomaly_bay" and next_set != "anomaly_bay":
        return set()
    nxt = set(_scene_cast_ids(next_scene))
    return {str(actor_id) for actor_id in actor_ids if str(actor_id) in nxt}


def _pin_track(segments: list[dict[str, Any]], pos: Sequence[float]) -> None:
    if not segments:
        return
    planted = [round(float(pos[0]), 3), round(float(pos[1]), 3)]
    segments[:] = [{
        "from": int(segments[0]["from"]),
        "to": int(segments[-1]["to"]),
        "start": list(planted),
        "end": list(planted),
    }]


def _gather_spot(
    anchor: Sequence[float],
    taken: Sequence[Sequence[float]],
    set_doc: Mapping[str, Any],
    dx: float,
    dz: float,
    index: int,
) -> list[float] | None:
    distances = (1.15, 1.45, 1.8, 2.1)
    directions = ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0), (0.7, 0.7), (-0.7, 0.7))
    # Prefer the apron side used when a third actor stands on the minus-X side.
    ordered = directions[index % len(directions):] + directions[: index % len(directions)]
    for dist in distances:
        for ox, oz in ordered:
            cand = [round(float(anchor[0]) + ox * dist, 3), round(float(anchor[1]) + oz * dist, 3)]
            if any(_xz_distance(cand, other) < 0.95 for other in taken):
                continue
            if _plant_inside(set_doc, cand, dx, dz):
                return cand
    return None


def _lock_cut_continuity(
    tracks: dict[str, list[dict[str, Any]]],
    facing_by: dict[str, list[dict[str, Any]]],
    windows: Sequence[tuple[Any, Mapping[str, Any] | None, int, int]],
    set_doc: Mapping[str, Any],
    previous_plants: Mapping[str, Mapping[str, Any]] | None,
    next_scene: Mapping[str, Any] | None,
    fps: int,
    hold_ids: Sequence[str] | None = None,
    slide_anchor: str | None = None,
) -> tuple[tuple[float, float], dict[str, list[dict[str, Any]]], dict[str, int], dict[str, dict[str, Any]]]:
    """Keep a continuing body on its last plant and slide the next set instead.

    The joined stance check compares planted feet across the cut. Moving the
    actor onto the next mark is the multi-metre slide. The set, the new
    actors, and the cameras move; the continuing root stays.
    """
    plants_in = previous_plants or {}
    held = {str(actor_id) for actor_id in (hold_ids or ()) if str(actor_id) in tracks}
    continuing = {
        actor_id: [float(plants_in[actor_id]["xz"][0]), float(plants_in[actor_id]["xz"][1])]
        for actor_id in tracks
        if actor_id in plants_in and isinstance(plants_in[actor_id].get("xz"), (list, tuple))
    }
    desired = {
        actor_id: [float(segments[0]["start"][0]), float(segments[0]["start"][1])]
        for actor_id, segments in tracks.items()
        if segments
    }
    handoff_marks: dict[str, tuple[list[float], int, int, str]] = {}
    for _shot, beat, start, end in windows:
        if not isinstance(beat, Mapping):
            continue
        action = str(beat.get("action") or "")
        event = beat.get("prop_event") if isinstance(beat.get("prop_event"), Mapping) else {}
        if action != "handoff" and str((event or {}).get("event") or "") != "handoff":
            continue
        beat_id = str(beat.get("beat_id") or "")
        for actor_id in (str(beat.get("speaker") or ""), str(beat.get("listener") or "")):
            if actor_id in tracks:
                handoff_marks[actor_id] = (
                    _xz_at(tracks[actor_id], int(start), tracks[actor_id][0]["start"]),
                    int(start),
                    int(end),
                    beat_id,
                )
    dx, dz = 0.0, 0.0
    if continuing:
        jumps = {
            actor_id: _xz_distance(desired.get(actor_id, pos), pos)
            for actor_id, pos in continuing.items()
        }
        if any(distance > _PLANT_LIMIT_M for distance in jumps.values()):
            beats = [beat for _shot, beat, _start, _end in windows if isinstance(beat, Mapping)]
            preferred = [actor_id for actor_id in _priority_actors(beats) if actor_id in jumps]
            if slide_anchor and slide_anchor in jumps:
                anchor = slide_anchor
            else:
                anchor = max(preferred or list(jumps), key=lambda actor_id: jumps[actor_id])
            planned = desired.get(anchor, continuing[anchor])
            ideal = (continuing[anchor][0] - float(planned[0]), continuing[anchor][1] - float(planned[1]))
            others = {
                actor_id: pos
                for actor_id, pos in desired.items()
                if actor_id not in continuing
            }
            dx, dz = _choose_set_slide(set_doc, continuing, others, ideal)
            _rewrite_tracks_for_plants(tracks, continuing, dx, dz)
        for actor_id, spec in plants_in.items():
            if actor_id not in facing_by or "yaw_deg" not in spec:
                continue
            # Frame 0 uses the yaw the previous plant was built with.
            facing_by[actor_id].append({
                "from": 0,
                "to": 1,
                "yaw_deg": round(float(spec["yaw_deg"]), 2),
            })
    handoff_ready: dict[str, int] = {}
    for actor_id, (mark, beat_start, beat_end, beat_id) in handoff_marks.items():
        target = _xz_add(mark, dx, dz)
        earliest = 8 if int(beat_start) < 8 else int(beat_start)
        arrive = _splice_travel(
            tracks[actor_id],
            target,
            fps,
            earliest,
            settle_frames=12,
            horizon=int(beat_end),
        )
        if beat_id:
            handoff_ready[beat_id] = max(int(handoff_ready.get(beat_id, 0)), int(arrive) + 8)
    if held:
        # Keep the idle plant. Gathering or finishing a walk closes the soles,
        # and the anomaly bay opens them again at the cut.
        anchor_id = slide_anchor if slide_anchor and slide_anchor in tracks else ""
        if not anchor_id:
            anchor_id = "chen" if "chen" in held and "chen" in tracks else next(iter(held))
        for actor_id in held:
            if actor_id in continuing:
                _pin_track(tracks[actor_id], continuing[actor_id])
        anchor_pos = [
            float(tracks[anchor_id][-1]["end"][0]),
            float(tracks[anchor_id][-1]["end"][1]),
        ]
        taken: list[list[float]] = [anchor_pos]
        for actor_id in held:
            if actor_id == anchor_id or actor_id not in continuing:
                continue
            taken.append([
                float(tracks[actor_id][-1]["end"][0]),
                float(tracks[actor_id][-1]["end"][1]),
            ])
        spot_index = 0
        for actor_id in held:
            if actor_id in continuing or actor_id == anchor_id:
                continue
            spot = _gather_spot(anchor_pos, taken, set_doc, dx, dz, spot_index)
            spot_index += 1
            if spot is None:
                continue
            _pin_track(tracks[actor_id], spot)
            taken.append(spot)
    elif next_scene is not None and len(tracks) >= 2:
        nxt_ids = set(_scene_cast_ids(next_scene))
        staying = [actor_id for actor_id in tracks if actor_id in nxt_ids]
        if len(staying) >= 2:
            ends = {
                actor_id: [float(tracks[actor_id][-1]["end"][0]), float(tracks[actor_id][-1]["end"][1])]
                for actor_id in staying
            }
            spread = max(
                _xz_distance(ends[left], ends[right])
                for left in staying
                for right in staying
                if left < right
            )
            if _needs_gather(spread, next_scene):
                nxt_beats = [beat for beat in next_scene.get("beats") or [] if isinstance(beat, Mapping)]
                anchor = next(
                    (actor_id for actor_id in _priority_actors(nxt_beats) if actor_id in ends),
                    max(staying, key=lambda actor_id: _xz_distance(tracks[actor_id][0]["start"], tracks[actor_id][-1]["end"])),
                )
                taken = [ends[anchor]]
                spot_index = 0
                for actor_id in staying:
                    if actor_id == anchor:
                        continue
                    spot = _gather_spot(ends[anchor], taken, set_doc, dx, dz, spot_index)
                    spot_index += 1
                    if spot is None:
                        continue
                    end_frame = int(tracks[actor_id][-1]["to"])
                    dist = _xz_distance(ends[actor_id], spot)
                    needed = max(8, int(math.ceil((dist / _WALK_MPS + _WALK_RAMP_S) * fps)) + 2)
                    move_start = max(8, end_frame - needed - 48)
                    _splice_travel(tracks[actor_id], spot, fps, move_start, settle_frames=48)
                    taken.append(spot)
    moves = {actor_id: _moves_from_segments(segments, fps) for actor_id, segments in tracks.items()}
    plants: dict[str, dict[str, Any]] = {}
    for actor_id, segments in tracks.items():
        if not segments:
            continue
        fallback = _partner_yaw(actor_id, segments, tracks)
        # Feet stay on the plant built at the start yaw, unless a walk
        # replants them along the last step.
        yaw = fallback
        for segment in reversed(segments):
            if _xz_distance(segment["start"], segment["end"]) > 0.12:
                yaw = _yaw_xz(segment["start"], segment["end"])
                break
        plants[actor_id] = {
            "xz": [round(float(segments[-1]["end"][0]), 3), round(float(segments[-1]["end"][1]), 3)],
            "yaw_deg": round(float(yaw), 2),
        }
    return (dx, dz), moves, handoff_ready, plants


def _telemetry_rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    raw = payload.get("frames", []) if isinstance(payload, dict) else payload
    if isinstance(raw, dict):
        raw = list(raw.values())
    return [row for row in raw if isinstance(row, dict)]


def _planted_feet(actor: Mapping[str, Any]) -> dict[str, tuple[float, float]]:
    feet: dict[str, tuple[float, float]] = {}
    for side in ("left", "right"):
        pos = actor.get(f"{side}_foot")
        if not isinstance(pos, (list, tuple)) or len(pos) < 3:
            continue
        try:
            height = float(pos[1])
            xz = (float(pos[0]), float(pos[2]))
        except (TypeError, ValueError):
            continue
        if height <= 0.030 + 1e-6:
            feet[side] = xz
    return feet


def _pelvis_xz(actor: Mapping[str, Any]) -> tuple[float, float] | None:
    pos = actor.get("pelvis")
    if not isinstance(pos, (list, tuple)) or len(pos) < 3:
        return None
    try:
        return (float(pos[0]), float(pos[2]))
    except (TypeError, ValueError):
        return None


def _sample_plants(row: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    actors = row.get("actors") if isinstance(row.get("actors"), Mapping) else {}
    sampled: dict[str, dict[str, Any]] = {}
    for actor_id, spec in actors.items():
        if not isinstance(spec, Mapping):
            continue
        feet = _planted_feet(spec)
        if not feet:
            continue
        sampled[str(actor_id)] = {"feet": feet, "pelvis": _pelvis_xz(spec)}
    return sampled


def _cut_shift(
    previous: Mapping[str, Mapping[str, Any]],
    current: Mapping[str, Mapping[str, Any]],
) -> tuple[float, float] | None:
    """Translation that lands this scene's first plants on the previous ones.

    A single slide has to work for every continuing actor. If the stance
    shapes disagree, sliding the body cannot put both feet inside 20 mm.
    """
    deltas: list[tuple[float, float]] = []
    for actor_id, before in previous.items():
        after = current.get(actor_id)
        if after is None:
            continue
        prev_feet = before.get("feet") if isinstance(before.get("feet"), Mapping) else {}
        next_feet = after.get("feet") if isinstance(after.get("feet"), Mapping) else {}
        matched = False
        for side in ("left", "right"):
            if side not in prev_feet or side not in next_feet:
                continue
            matched = True
            deltas.append((
                prev_feet[side][0] - next_feet[side][0],
                prev_feet[side][1] - next_feet[side][1],
            ))
        if not matched:
            continue
    if not deltas:
        return None
    mean_x = sum(item[0] for item in deltas) / len(deltas)
    mean_z = sum(item[1] for item in deltas) / len(deltas)
    residual = max(math.hypot(item[0] - mean_x, item[1] - mean_z) for item in deltas)
    shift = math.hypot(mean_x, mean_z)
    print(
        f"cut feet/pelvis offset {shift:.4f} m, residual {residual:.4f} m",
        flush=True,
    )
    if shift <= 0.012 or shift > 0.45 or residual > 0.018:
        return None
    return (round(mean_x, 3), round(mean_z, 3))


def _rotate_xz(point: tuple[float, float], origin: Sequence[float], theta: float) -> tuple[float, float]:
    dx = point[0] - float(origin[0])
    dz = point[1] - float(origin[1])
    cosine = math.cos(theta)
    sine = math.sin(theta)
    return (
        float(origin[0]) + cosine * dx - sine * dz,
        float(origin[1]) + sine * dx + cosine * dz,
    )


def _actor_pose_corrections(
    previous: Mapping[str, Mapping[str, Any]],
    current: Mapping[str, Mapping[str, Any]],
    stage: Mapping[str, Any],
) -> dict[str, tuple[float, float, float]]:
    """Yaw plus a small slide so a fresh idle plant lands on the previous feet.

    A walk ends on a different sole angle than the idle clip. Rotating that
    actor, then sliding the root a couple of centimetres, puts both soles
    back inside the 20 mm gate. Actors who already match are left alone.
    """
    actors = stage.get("actors") if isinstance(stage.get("actors"), Mapping) else {}
    corrections: dict[str, tuple[float, float, float]] = {}
    for actor_id, before in previous.items():
        after = current.get(actor_id)
        spec = actors.get(actor_id) if isinstance(actors, Mapping) else None
        if after is None or not isinstance(spec, Mapping):
            continue
        prev_feet = before.get("feet") if isinstance(before.get("feet"), Mapping) else {}
        next_feet = after.get("feet") if isinstance(after.get("feet"), Mapping) else {}
        if "left" not in prev_feet or "right" not in prev_feet:
            continue
        if "left" not in next_feet or "right" not in next_feet:
            continue
        start = spec.get("start") if isinstance(spec.get("start"), Mapping) else {}
        origin = start.get("pos")
        if not _numeric_list(origin, 2):
            continue
        prev_l, prev_r = prev_feet["left"], prev_feet["right"]
        next_l, next_r = next_feet["left"], next_feet["right"]
        prev_angle = math.atan2(prev_r[1] - prev_l[1], prev_r[0] - prev_l[0])
        next_angle = math.atan2(next_r[1] - next_l[1], next_r[0] - next_l[0])
        theta = prev_angle - next_angle
        rotated_l = _rotate_xz(next_l, origin, theta)
        rotated_r = _rotate_xz(next_r, origin, theta)
        prev_mid = ((prev_l[0] + prev_r[0]) * 0.5, (prev_l[1] + prev_r[1]) * 0.5)
        rot_mid = ((rotated_l[0] + rotated_r[0]) * 0.5, (rotated_l[1] + rotated_r[1]) * 0.5)
        slide = (prev_mid[0] - rot_mid[0], prev_mid[1] - rot_mid[1])
        left_err = math.hypot(rotated_l[0] + slide[0] - prev_l[0], rotated_l[1] + slide[1] - prev_l[1])
        right_err = math.hypot(rotated_r[0] + slide[0] - prev_r[0], rotated_r[1] + slide[1] - prev_r[1])
        if max(left_err, right_err) > 0.018:
            continue
        if abs(theta) < math.radians(0.5) and math.hypot(*slide) <= 0.012:
            continue
        # Godot's positive yaw is opposite this XZ angle, so the applied
        # heading is negated. The slide is still the world move after +theta.
        corrections[str(actor_id)] = (slide[0], slide[1], -math.degrees(theta))
    return corrections


def _apply_actor_pose(stage: dict[str, Any], actor_id: str, dx: float, dz: float, dyaw: float) -> None:
    spec = stage["actors"][actor_id]
    _shift_actor_path(spec, dx, dz)
    start = spec.get("start") if isinstance(spec.get("start"), dict) else None
    if isinstance(start, dict) and "yaw_deg" in start:
        start["yaw_deg"] = round(float(start["yaw_deg"]) + dyaw, 2)
    for entry in spec.get("facing") or []:
        if isinstance(entry, dict) and "yaw_deg" in entry:
            entry["yaw_deg"] = round(float(entry["yaw_deg"]) + dyaw, 2)


def assemble_preview_stages(compiled: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Build every scene so a cut can gather feet before the next set is placed."""
    scenes = list(compiled["scenes"])
    stages: list[dict[str, Any]] = []
    plants: dict[str, Any] = {}
    for index, scene in enumerate(scenes):
        nxt = scenes[index + 1] if index + 1 < len(scenes) else None
        stage = build_preview_scene_stage(
            compiled,
            scene,
            previous_plants=plants,
            next_scene=nxt,
        )
        plants = copy.deepcopy((stage.get("meta") or {}).get("plants") or {})
        stages.append(stage)
    return stages


def build_preview_scene_stage(
    compiled: Mapping[str, Any],
    scene: Mapping[str, Any],
    previous_plants: Mapping[str, Mapping[str, Any]] | None = None,
    next_scene: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """One STANDARD stage. Cameras are refit so both actors stay inside the frame."""
    tier = _preview_tier()
    source_fps = int(compiled.get("fps") or FPS)
    expected_style = _PREVIEW_STYLES.get(str(compiled["suite_id"]))
    if expected_style and compiled.get("style_id") != expected_style:
        raise RuntimeError(f"{compiled['suite_id']} style is {compiled.get('style_id')}, expected {expected_style}")
    ordered = sorted(
        (shot for shot in scene["shots"] if isinstance(shot, dict)),
        key=lambda shot: (int(shot.get("from", 0)), str(shot.get("id"))),
    )
    if not ordered:
        raise RuntimeError(f"{scene['scene_id']} has no shots")
    shots: list[dict[str, Any]] = []
    windows: list[tuple[dict[str, Any], dict[str, Any] | None, int, int]] = []
    cursor = 0
    for source in ordered:
        frames = _preview_frame_count(int(source.get("frames") or 1), source_fps, tier["fps"])
        shot = _rescale_shot(source, cursor, frames)
        beat = _match_beat(shot, list(scene["beats"]))
        shots.append(shot)
        windows.append((shot, beat, cursor, cursor + frames))
        cursor += frames
    room_low, room_high = _room_limits(scene.get("set") or {})
    beats = list(scene["beats"])
    handoff = _handoff_marks(beats)
    obstacles = _set_obstacles(scene.get("set") or {})
    if str(scene.get("set_id")) == "anomaly_bay":
        stand_marks = _anomaly_apron_marks(beats, obstacles)
    elif _scene_has_locomotion(beats):
        stand_marks = _nudge_bystanders(handoff, beats)
    else:
        stand_marks = _cardinal_marks(beats, handoff, obstacles)
    for actor_id, mark in list(stand_marks.items()):
        stand_marks[actor_id] = _clamp_xz(mark, room_low, room_high)
    actor_ids: list[str] = []
    for _shot, beat, _start, _end in windows:
        positions = (beat or {}).get("actor_positions") or {}
        for actor_id in positions:
            if actor_id in CAST and actor_id not in actor_ids:
                actor_ids.append(str(actor_id))
    if not actor_ids:
        raise RuntimeError(f"{scene['scene_id']} has no placed actors")
    hold_ids = _anomaly_hold_ids(scene, next_scene, actor_ids)
    slide_anchor = "chen" if str(scene.get("set_id") or "") == "anomaly_bay" and "chen" in actor_ids else None
    tracks: dict[str, list[dict[str, Any]]] = {}
    moves_by: dict[str, list[dict[str, Any]]] = {}
    facing_by: dict[str, list[dict[str, Any]]] = {}
    emotions_by: dict[str, list[dict[str, Any]]] = {}
    heights = {actor_id: float(CAST[actor_id]["height_m"]) for actor_id in actor_ids}
    for actor_id in actor_ids:
        current: list[float] | None = None
        segments: list[dict[str, Any]] = []
        moves: list[dict[str, Any]] = []
        facing: list[dict[str, Any]] = []
        emotions: list[dict[str, Any]] = []
        for _shot, beat, start, end in windows:
            if beat is None:
                continue
            positions = beat.get("actor_positions") or {}
            if actor_id not in positions:
                continue
            origin = _clamp_xz(_xz(positions[actor_id]), room_low, room_high)
            ending = _clamp_xz(
                _xz((beat.get("actor_end_positions") or {}).get(actor_id, positions[actor_id])),
                room_low,
                room_high,
            )
            action = str(beat.get("action") or "")
            stand = stand_marks.get(actor_id)
            partner = str(beat.get("listener") if beat.get("speaker") == actor_id else beat.get("speaker") or "")
            if partner == actor_id or partner not in positions:
                others = [key for key in positions if key != actor_id and key in CAST]
                partner = others[0] if others else ""
            holding = actor_id in hold_ids
            if holding:
                if current is None:
                    current = list(stand) if stand is not None else list(origin)
                target = list(current)
            elif current is None:
                current = list(stand) if stand is not None and action not in {"walk", "run"} else list(origin)
                if action in {"walk", "run"} and _xz_distance(origin, ending) > 0.2 and _xz_distance(current, origin) <= 0.3:
                    target = list(ending)
                elif action in {"walk", "run"}:
                    target = _travel_target(current, origin, ending, action, None)
                else:
                    target = list(current)
            else:
                target = _travel_target(current, origin, ending, action, stand)
            target = _clamp_xz(target, room_low, room_high)
            move, arrived = _pace_leg(current, target, start, end, tier["fps"])
            arrived = _clamp_xz(arrived, room_low, room_high)
            if move is not None:
                moves.append(move)
            segments.append({"from": start, "to": end, "start": list(current), "end": list(arrived)})
            emotions.append({
                "from": start,
                "to": end,
                "emotion": _runtime_emotion(beat.get("emotion")),
                "intensity": 0.7,
            })
            current = list(arrived)
        if current is None or not segments:
            continue
        tracks[actor_id] = segments
        moves_by[actor_id] = moves
        facing_by[actor_id] = facing
        emotions_by[actor_id] = emotions
    if not tracks:
        raise RuntimeError(f"{scene['scene_id']} produced no actors")
    cut_slide, moves_by, handoff_ready, cut_plants = _lock_cut_continuity(
        tracks,
        facing_by,
        windows,
        scene.get("set") or {},
        previous_plants,
        next_scene,
        tier["fps"],
        hold_ids,
        slide_anchor,
    )
    if abs(cut_slide[0]) > 1e-6 or abs(cut_slide[1]) > 1e-6:
        print(
            f"cut {scene.get('scene_id')} slides the set by ({cut_slide[0]:.3f}, {cut_slide[1]:.3f})",
            flush=True,
        )
    actors: dict[str, Any] = {}
    stand_ins: list[dict[str, str]] = []
    for actor_id, segments in tracks.items():
        model, body_id, stand_in = _rigged_body(actor_id)
        if not Path(model).is_file():
            raise FileNotFoundError(f"rig for {actor_id} is missing: {model}")
        if stand_in:
            stand_ins.append({"actor_id": actor_id, "body": body_id})
        others = [key for key in tracks if key != actor_id]
        start_yaw = 180.0
        if previous_plants and actor_id in previous_plants and "yaw_deg" in previous_plants[actor_id]:
            start_yaw = float(previous_plants[actor_id]["yaw_deg"])
        elif others:
            start_yaw = _yaw_xz(segments[0]["start"], tracks[others[0]][0]["start"])
        elif moves_by.get(actor_id):
            start_yaw = _yaw_xz(segments[0]["start"], moves_by[actor_id][0]["points"][0])
        facing_by[actor_id] = [{
            "from": 0,
            "to": cursor,
            "yaw_deg": round(float(start_yaw), 2),
        }]
        plant_yaw = float(start_yaw)
        for segment in reversed(segments):
            if _xz_distance(segment["start"], segment["end"]) > 0.12:
                plant_yaw = _yaw_xz(segment["start"], segment["end"])
                break
        cut_plants[actor_id] = {
            "xz": [round(float(segments[-1]["end"][0]), 3), round(float(segments[-1]["end"][1]), 3)],
            "yaw_deg": round(float(plant_yaw), 2),
        }
        persona_key = _persona_key(actor_id)
        defaults, plan = _foot_locked_plan(
            actor_id,
            windows,
            duration_s=cursor / float(tier["fps"]),
            scene_id=str(scene.get("set_id") or "scene"),
            shot_id=str(shots[0].get("id") or "master"),
        )
        actors[actor_id] = {
            "name": CAST[actor_id]["name"],
            "persona_id": actor_id,
            "persona": persona_key,
            "source": "approved_stand_in" if stand_in else "approved",
            "model": model,
            "stand_in_body": body_id if stand_in else "",
            "height_m": heights[actor_id],
            "gait": str(defaults["runtime_gait"]),
            "posture_profile": copy.deepcopy(defaults["posture"]),
            "gesture_cadence_s": defaults["gesture_cadence_s"],
            "idle_timing_s": defaults["idle_timing_s"],
            "idle_style": _IDLE_STYLE.get(persona_key, "professional_idle"),
            "performance_plan": plan,
            "performance_plans": [plan],
            "persona_defaults": defaults,
            "start": {"pos": [round(float(segments[0]["start"][0]), 3), round(float(segments[0]["start"][1]), 3)], "yaw_deg": start_yaw},
            "moves": moves_by.get(actor_id) or [],
            "facing": facing_by[actor_id],
            "emotions": emotions_by[actor_id],
            # Hold the idle clip on its first pose. Advancing it lifts a sole,
            # the pin releases, and the replant does not match the next scene.
            "clips": [{"from": 0, "to": cursor, "clip": "idle", "speed": 0.0}],
            "look": {"costume_id": f"{actor_id}_m7_primary", "preserve_materials": True},
            "capabilities": {"tier": "TIER_A", "has_fingers": True, "blendshapes": True},
            "animation": {
                "library": UAL1.resolve().as_posix() if UAL1.is_file() else "",
                "root_motion_library": UAL1_RM.resolve().as_posix() if UAL1_RM.is_file() else "",
                "sources": ["library", "own"],
            },
        }
    set_doc = copy.deepcopy(scene["set"])
    _repair_glb_modules(set_doc)
    room_low, room_high = _room_limits(set_doc)
    lighting = (scene.get("manifest") or {}).get("lighting") or {}
    scene_rig = lighting.get("scene_rig") if isinstance(lighting, dict) else None
    if isinstance(scene_rig, dict):
        set_doc["lighting_rig"] = copy.deepcopy(scene_rig)
    profile = str(scene.get("lighting_profile") or "")
    dark = profile in _DARK_PRESETS
    _lift_rig(set_doc.get("lighting_rig"), dark=dark)
    if abs(cut_slide[0]) > 1e-6 or abs(cut_slide[1]) > 1e-6:
        _shift_scene_xz(set_doc, cut_slide[0], cut_slide[1])
        for shot in shots:
            _shift_scene_xz(shot.get("shot_lighting"), cut_slide[0], cut_slide[1])
        room_low, room_high = _room_limits(set_doc)
    holds: list[dict[str, Any]] = []
    for shot, beat, start, end in windows:
        points = _sample_points(tracks, heights, start, end)
        fitted = _fit_camera(
            points,
            room_low,
            room_high,
            _chest_frames(tracks, heights, start, end),
            _set_obstacles(set_doc),
        )
        if fitted is not None:
            focal = round(20.25 / (2.0 * math.tan(math.radians(float(fitted["fov"])) * 0.5)), 3)
            shot["cameras"] = [{
                "from": 0,
                "to": int(shot["frames"]),
                "mode": "dolly",
                "pos": fitted["pos"],
                "pos_to": fitted["pos_to"],
                "look_at": fitted["look"],
                "look_to": fitted["look_to"],
                "fov": fitted["fov"],
                "fov_to": fitted["fov"],
                "focal_length_mm": focal,
                "focal_length_to_mm": focal,
                "sensor_width_mm": 36.0,
                "sensor_height_mm": 20.25,
                "dof_enabled": False,
            }]
            shot["focal_length_mm"] = focal
            shot["sensor_width_mm"] = 36.0
            shot["sensor_height_mm"] = 20.25
            shot["camera_movement"] = "dolly"
        shot.pop("event_subject", None)
        speaker = str((beat or {}).get("speaker") or "")
        listener = str((beat or {}).get("listener") or "")
        primary = speaker if speaker in tracks else next(iter(tracks))
        secondary = listener if listener in tracks and listener != primary else next((key for key in tracks if key != primary), "")
        shot["primary_subject"] = primary
        shot["secondary_subject"] = secondary
        shot["shot_type"] = "two_shot"
        shot["type"] = "two_shot"
        moving = False
        for segments in tracks.values():
            begin = _xz_at(segments, start, segments[0]["start"])
            finish = _xz_at(segments, max(start, end - 1), begin)
            if _xz_distance(begin, finish) > 0.08:
                moving = True
        if not moving:
            holds.append({"from": start, "to": end, "reason": "dialogue hold"})
    captions = []
    for _shot, beat, start, end in windows:
        if beat is None:
            continue
        text = str(beat.get("description") or "")
        if text:
            captions.append({"from": start, "to": end, "text": text})
    shot_lighting = {
        str(shot["id"]): copy.deepcopy(shot["shot_lighting"])
        for shot in shots
        if isinstance(shot.get("shot_lighting"), dict)
    }
    for rig in shot_lighting.values():
        _lift_rig(rig, dark=dark)
    for shot in shots:
        _lift_rig(shot.get("shot_lighting"), dark=dark)
    props = _build_story_props(
        windows,
        tracks,
        tier["fps"],
        cursor,
        int(scene["scene_number"]),
        handoff_ready=handoff_ready,
    )
    return {
        "version": 1,
        "renderer": "godot3d",
        "production_profile": "cinematic",
        "render_tier": tier["tier"],
        "style_id": compiled["style_id"],
        "style_bible": copy.deepcopy(scene["manifest"]["style_bible"]),
        "width": tier["width"],
        "height": tier["height"],
        "fps": tier["fps"],
        "total_frames": cursor,
        "seed": scene["seed"],
        "camera_sensor_width_mm": 36.0,
        "camera_sensor_height_mm": 20.25,
        "title": f"{compiled['title']} · {scene['scene_title']}",
        "scene_type": scene["set_id"],
        "set": set_doc,
        "lighting_profile": scene["lighting_profile"],
        "lighting_rig": copy.deepcopy(set_doc.get("lighting_rig")) if isinstance(set_doc.get("lighting_rig"), dict) else {},
        "shot_lighting": shot_lighting,
        "actors": actors,
        "props": props,
        "shots": shots,
        "captions": captions,
        "speech": [],
        "audio": [],
        "intentional_holds": holds,
        "meta": {
            "suite_id": compiled["suite_id"],
            "scene_id": scene["scene_id"],
            "scene_number": scene["scene_number"],
            "set_id": scene["set_id"],
            "style_id": compiled["style_id"],
            "render_tier": tier["tier"],
            "stand_ins": stand_ins,
            "shot_ids": [str(shot["id"]) for shot in shots],
            "source_fps": source_fps,
            "plants": cut_plants,
            "set_slide": {"dx": cut_slide[0], "dz": cut_slide[1]},
        },
    }


def _clear_stills(directory: Path) -> None:
    if not directory.is_dir():
        return
    for path in directory.iterdir():
        if path.is_file() and path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
            path.unlink()


def _write_room_tone(path: Path) -> None:
    """A short looping noise bed so the mux has a real room-tone track."""
    import random
    import struct
    import wave

    rate = 48000
    count = rate * 2
    rng = random.Random(7)
    hold = 0.0
    payload = bytearray()
    for _ in range(count):
        hold = hold * 0.985 + (rng.random() * 2.0 - 1.0) * 0.015
        value = max(-1.0, min(1.0, hold)) * 0.06
        sample = struct.pack("<h", int(value * 32767))
        payload.extend(sample)
        payload.extend(sample)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(payload)


def _godot_locked(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in _LOCK_MARKERS)


def _ffmpeg_bin() -> str:
    from renderer.mux import ffmpeg_executable

    return ffmpeg_executable()


def _run_ffmpeg(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(command),
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _trim_movie(source: Path, dest: Path, frames: int, fps: int, width: int, height: int) -> None:
    """Trim Godot's extra movie frame and publish the STANDARD frame size.

    Movie Maker records ``project.godot``'s 1280x720 viewport. The scale filter
    keeps that size when the stage asks for 1280x720 and sets the 24 fps clock.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    completed = _run_ffmpeg([
        _ffmpeg_bin(), "-y", "-i", str(source),
        "-frames:v", str(int(frames)),
        "-r", str(int(fps)),
        "-vf", f"scale={int(width)}:{int(height)}:flags=lanczos",
        "-an",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
        str(dest),
    ])
    if completed.returncode != 0 or not dest.is_file():
        tail = (completed.stderr or completed.stdout or "")[-1200:]
        raise RuntimeError(f"could not trim {source.name} to {frames} frames: {tail}")


def _concat_movies(paths: Sequence[Path], dest: Path) -> None:
    if len(paths) == 1:
        dest.write_bytes(paths[0].read_bytes())
        return
    list_path = dest.with_suffix(".concat.txt")
    lines = []
    for path in paths:
        escaped = path.resolve().as_posix().replace("'", r"'\''")
        lines.append(f"file '{escaped}'\n")
    list_path.write_text("".join(lines), encoding="utf-8")
    completed = _run_ffmpeg([
        _ffmpeg_bin(), "-y", "-f", "concat", "-safe", "0", "-i", str(list_path),
        "-c", "copy", str(dest),
    ])
    if completed.returncode != 0 or not dest.is_file():
        completed = _run_ffmpeg([
            _ffmpeg_bin(), "-y", "-f", "concat", "-safe", "0", "-i", str(list_path),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
            "-an", str(dest),
        ])
    if completed.returncode != 0 or not dest.is_file():
        tail = (completed.stderr or completed.stdout or "")[-1200:]
        raise RuntimeError(f"could not concatenate {dest.name}: {tail}")


def _probe_video(path: Path) -> dict[str, Any]:
    completed = _run_ffmpeg([_ffmpeg_bin(), "-hide_banner", "-i", str(path), "-f", "null", "-"])
    text = completed.stderr or ""
    video = re.search(r"Video:.*?(\d{2,4})x(\d{2,4}).*?(\d+(?:\.\d+)?)\s+fps", text)
    duration = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    frames = re.search(r"frame=\s*(\d+)", text)
    audio = re.search(r"Audio:", text)
    seconds = None
    if duration:
        hours, minutes, secs = duration.groups()
        seconds = int(hours) * 3600 + int(minutes) * 60 + float(secs)
    return {
        "path": path.as_posix(),
        "bytes": path.stat().st_size if path.is_file() else 0,
        "width": int(video.group(1)) if video else None,
        "height": int(video.group(2)) if video else None,
        "fps": float(video.group(3)) if video else None,
        "duration_s": None if seconds is None else round(seconds, 3),
        "frames": int(frames.group(1)) if frames else None,
        "has_audio": bool(audio),
        "has_video": video is not None,
    }


def _render_godot_scene(stage: Mapping[str, Any], scene_dir: Path) -> dict[str, Any]:
    """Launch Godot once for this scene. A locked project waits 90s and retries."""
    from tools.render_episode3d import godot_command, resolve_godot, stage_env

    scene_dir.mkdir(parents=True, exist_ok=True)
    stage_path = scene_dir / "stage3d.json"
    _write_json(stage_path, stage)
    godot = resolve_godot()
    movie = scene_dir / "silent.avi"
    command = godot_command(
        godot,
        int(stage["fps"]),
        int(stage["total_frames"]),
        movie,
        int(stage["width"]),
        int(stage["height"]),
    )
    retries_left = _LOCK_RETRIES
    attempt = 0
    while True:
        attempt += 1
        for stale in ("stage-result.json", "qc_telemetry.json", "interaction_audit.json", "silent.avi"):
            try:
                (scene_dir / stale).unlink()
            except FileNotFoundError:
                pass
        env = stage_env(scene_dir, [])
        started_wall = time.time()
        print(
            f"Godot {stage['meta']['scene_id']} attempt {attempt}: "
            f"{stage['width']}x{stage['height']} {stage['fps']}fps {stage['total_frames']} frames",
            flush=True,
        )
        try:
            completed = subprocess.run(
                command,
                cwd=ROOT,
                env=env,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=_SCENE_TIMEOUT_S,
            )
        except subprocess.TimeoutExpired as exc:
            (scene_dir / "stdout.log").write_text(exc.stdout or "", encoding="utf-8")
            (scene_dir / "stderr.log").write_text(exc.stderr or "", encoding="utf-8")
            raise RuntimeError(f"Godot timed out rendering {stage['meta']['scene_id']} after {_SCENE_TIMEOUT_S}s") from exc
        (scene_dir / "stdout.log").write_text(completed.stdout or "", encoding="utf-8")
        (scene_dir / "stderr.log").write_text(completed.stderr or "", encoding="utf-8")
        log = (completed.stderr or "") + "\n" + (completed.stdout or "")
        result_path = scene_dir / "stage-result.json"
        result = None
        if result_path.is_file():
            try:
                result = json.loads(result_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                result = None
        fresh = result_path.is_file() and result_path.stat().st_mtime + 1.0 >= started_wall
        presented = int((result or {}).get("presented_frames") or 0)
        ok = (
            completed.returncode == 0
            and movie.is_file()
            and movie.stat().st_size > 1024
            and isinstance(result, dict)
            and result.get("completed")
            and not result.get("error")
            and fresh
            and presented == int(stage["total_frames"])
        )
        if ok:
            return result
        if _godot_locked(log) and retries_left > 0:
            print(
                f"Godot project locked while rendering {stage['meta']['scene_id']}; "
                f"waiting {_LOCK_WAIT_S}s ({retries_left} retries left)",
                flush=True,
            )
            retries_left -= 1
            time.sleep(_LOCK_WAIT_S)
            continue
        tail = log[-2000:]
        raise RuntimeError(
            f"Godot failed {stage['meta']['scene_id']} exit {completed.returncode} "
            f"presented {presented}/{stage['total_frames']}: {tail}"
        )


def _shift_telemetry(path: Path, offset: int) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    raw = payload.get("frames", []) if isinstance(payload, dict) else payload
    if isinstance(raw, dict):
        raw = list(raw.values())
    shifted: list[dict[str, Any]] = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        item = copy.deepcopy(row)
        item["frame"] = int(item.get("frame", 0)) + int(offset)
        shifted.append(item)
    return shifted


def _offset_rows(rows: Sequence[Any], offset: int) -> list[Any]:
    shifted = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        item = copy.deepcopy(row)
        if "from" in item:
            item["from"] = int(item["from"]) + offset
        if "to" in item:
            item["to"] = int(item["to"]) + offset
        shifted.append(item)
    return shifted


def _offset_prop(spec: Mapping[str, Any], offset: int) -> dict[str, Any]:
    item = copy.deepcopy(dict(spec))
    timeline = []
    for row in item.get("timeline") or []:
        if not isinstance(row, dict):
            continue
        copied = copy.deepcopy(row)
        for key in _PROP_FRAME_KEYS:
            if isinstance(copied.get(key), (int, float)) and not isinstance(copied.get(key), bool):
                copied[key] = int(copied[key]) + int(offset)
        timeline.append(copied)
    if timeline:
        item["timeline"] = timeline
    return item


def _union_room(scenes: Sequence[Mapping[str, Any]]) -> dict[str, list[float]] | None:
    low = [math.inf, math.inf, math.inf]
    high = [-math.inf, -math.inf, -math.inf]
    found = False
    for stage in scenes:
        room = (stage.get("set") or {}).get("room") if isinstance(stage.get("set"), Mapping) else None
        if not isinstance(room, Mapping):
            continue
        lo, hi = room.get("min"), room.get("max")
        if not isinstance(lo, (list, tuple)) or not isinstance(hi, (list, tuple)) or len(lo) < 3 or len(hi) < 3:
            continue
        found = True
        for index in range(3):
            low[index] = min(low[index], float(lo[index]))
            high[index] = max(high[index], float(hi[index]))
    if not found:
        return None
    return {
        "min": [round(value - 0.5, 3) for value in low],
        "max": [round(value + 0.5, 3) for value in high],
    }


def _merge_preview_stage(scenes: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Join per-set stages onto one clock for mux and the delivered QC pass."""
    first = scenes[0]
    shots: list[dict[str, Any]] = []
    captions: list[dict[str, Any]] = []
    holds: list[dict[str, Any]] = []
    segments: list[dict[str, Any]] = []
    actors: dict[str, Any] = {}
    props: dict[str, Any] = {}
    offset = 0
    for stage in scenes:
        frames = int(stage["total_frames"])
        for shot in stage["shots"]:
            item = copy.deepcopy(shot)
            item["from"] = int(item.get("from", 0)) + offset
            shots.append(item)
        captions.extend(_offset_rows(stage.get("captions") or [], offset))
        holds.extend(_offset_rows(stage.get("intentional_holds") or [], offset))
        for prop_id, spec in (stage.get("props") or {}).items():
            shifted = _offset_prop(spec, offset)
            if prop_id not in props:
                props[prop_id] = shifted
            else:
                props[prop_id].setdefault("timeline", []).extend(shifted.get("timeline") or [])
        segments.append({
            "id": stage["meta"]["scene_id"],
            "from": offset,
            "to": offset + frames,
            "scene_type": stage["scene_type"],
            "set": copy.deepcopy(stage["set"]),
        })
        for actor_id, spec in stage["actors"].items():
            if actor_id not in actors:
                actors[actor_id] = copy.deepcopy(spec)
                actors[actor_id]["moves"] = _offset_rows(spec.get("moves") or [], offset)
                actors[actor_id]["facing"] = _offset_rows(spec.get("facing") or [], offset)
                actors[actor_id]["emotions"] = _offset_rows(spec.get("emotions") or [], offset)
                actors[actor_id]["clips"] = _offset_rows(spec.get("clips") or [], offset)
            else:
                actors[actor_id]["moves"].extend(_offset_rows(spec.get("moves") or [], offset))
                actors[actor_id]["facing"].extend(_offset_rows(spec.get("facing") or [], offset))
                actors[actor_id]["emotions"].extend(_offset_rows(spec.get("emotions") or [], offset))
                actors[actor_id]["clips"].extend(_offset_rows(spec.get("clips") or [], offset))
        offset += frames
    merged = copy.deepcopy(dict(first))
    merged.pop("set", None)
    merged["total_frames"] = offset
    merged["shots"] = shots
    merged["captions"] = captions
    merged["intentional_holds"] = holds
    merged["actors"] = actors
    merged["props"] = props
    merged["set_segments"] = segments
    merged["title"] = str(first["meta"]["suite_id"])
    merged["render_tier"] = "STANDARD"
    room = _union_room(scenes)
    if room is not None:
        merged["room_bounds"] = room
    merged["audio"] = []
    merged["meta"] = {
        "suite_id": first["meta"]["suite_id"],
        "style_id": first["meta"]["style_id"],
        "render_tier": "STANDARD",
        "scenes": [stage["meta"]["scene_id"] for stage in scenes],
        "note": "room_bounds is the union of the scene rooms. Per-scene stages keep each room.",
    }
    return merged


def _worst_status(statuses: Iterable[str]) -> str:
    found = list(statuses) or ["MISSING"]
    return max(found, key=lambda status: _STATUS_RANK.get(str(status).upper(), 3))


def _run_qc(stage_path: Path, telemetry_path: Path, stills: Path, out_path: Path, video: Path | None) -> dict[str, Any]:
    from tools.qc_pipeline import run_qc

    stage = json.loads(stage_path.read_text(encoding="utf-8"))
    telemetry = json.loads(telemetry_path.read_text(encoding="utf-8"))
    registry = ROOT / "media" / "assets3d" / "registry.json"
    report = run_qc(
        stage,
        telemetry,
        None if video is None else video,
        stills,
        registry=registry if registry.is_file() else None,
    )
    _write_json(out_path, report)
    print(f"QC {report.get('status')} -> {out_path}", flush=True)
    return report


def _review_frames(stage: Mapping[str, Any]) -> list[int]:
    frames = []
    for shot in stage.get("shots") or []:
        start = int(shot.get("from", 0))
        count = int(shot.get("frames") or 1)
        frames.append(start + max(0, count // 2))
    return sorted(set(frames))


def render_suite_preview(compiled: Mapping[str, Any], out_dir: Path) -> dict[str, Any]:
    """Render one suite to ``<out_dir>/<suite_id>/<suite_id>.mp4`` plus QC."""
    from tools.render_episode3d import extract_review_frames
    from renderer.mux import mux

    _reject_demo_shots(compiled)
    suite_id = str(compiled["suite_id"])
    suite_dir = Path(out_dir) / suite_id
    suite_dir.mkdir(parents=True, exist_ok=True)
    tier = _preview_tier()
    scene_stages = assemble_preview_stages(compiled)
    scene_rows: list[dict[str, Any]] = []
    trimmed: list[Path] = []
    telemetry_rows: list[dict[str, Any]] = []
    offset = 0
    previous_plants_row: dict[str, dict[str, Any]] = {}
    for scene, stage in zip(compiled["scenes"], scene_stages):
        scene_dir = suite_dir / "scenes" / f"{int(scene['scene_number']):02d}_{scene['set_id']}"
        result = _render_godot_scene(stage, scene_dir)
        rows = _telemetry_rows(scene_dir / "qc_telemetry.json")
        if previous_plants_row and rows:
            ordered = sorted(rows, key=lambda row: int(row.get("frame", 0)))
            current = _sample_plants(ordered[0])
            correction = _cut_shift(previous_plants_row, current)
            pose = {} if correction is not None else _actor_pose_corrections(previous_plants_row, current, stage)
            if correction is not None:
                print(
                    f"cut {scene.get('scene_id')} nudges the planted body by "
                    f"({correction[0]:.3f}, {correction[1]:.3f})",
                    flush=True,
                )
                _shift_built_stage(stage, correction[0], correction[1])
                result = _render_godot_scene(stage, scene_dir)
                rows = _telemetry_rows(scene_dir / "qc_telemetry.json")
            elif pose:
                for actor_id, (dx, dz, dyaw) in pose.items():
                    print(
                        f"cut {scene.get('scene_id')} turns {actor_id} by {dyaw:.2f} deg "
                        f"and slides ({dx:.3f}, {dz:.3f})",
                        flush=True,
                    )
                    _apply_actor_pose(stage, actor_id, dx, dz, dyaw)
                result = _render_godot_scene(stage, scene_dir)
                rows = _telemetry_rows(scene_dir / "qc_telemetry.json")
        if rows:
            ordered = sorted(rows, key=lambda row: int(row.get("frame", 0)))
            previous_plants_row = _sample_plants(ordered[-1])
        picture = scene_dir / "picture.mp4"
        _trim_movie(
            scene_dir / "silent.avi",
            picture,
            int(stage["total_frames"]),
            int(stage["fps"]),
            int(stage["width"]),
            int(stage["height"]),
        )
        review = scene_dir / "review"
        _clear_stills(review)
        extract_review_frames(picture, review, _review_frames(stage))
        scene_report = _run_qc(scene_dir / "stage3d.json", scene_dir / "qc_telemetry.json", review, scene_dir / "qc_report.json", None)
        trimmed.append(picture)
        telemetry_rows.extend(_shift_telemetry(scene_dir / "qc_telemetry.json", offset))
        scene_rows.append({
            "scene_number": scene["scene_number"],
            "scene_id": scene["scene_id"],
            "set_id": scene["set_id"],
            "style_id": compiled["style_id"],
            "lighting_profile": scene["lighting_profile"],
            "frames": stage["total_frames"],
            "duration_s": round(stage["total_frames"] / tier["fps"], 3),
            "shot_ids": stage["meta"]["shot_ids"],
            "stand_ins": stage["meta"]["stand_ins"],
            "godot_presented_frames": result.get("presented_frames"),
            "qc_status": scene_report.get("status"),
            "qc_report": (scene_dir / "qc_report.json").as_posix(),
        })
        offset += int(stage["total_frames"])
        print(f"Scene {scene['scene_id']} {stage['total_frames'] / tier['fps']:.1f}s QC {scene_report.get('status')}", flush=True)
    combined = _merge_preview_stage(scene_stages)
    combined_path = suite_dir / "stage3d.json"
    _write_json(combined_path, combined)
    silent = suite_dir / "silent_concat.mp4"
    _concat_movies(trimmed, silent)
    _write_json(suite_dir / "qc_telemetry.json", {
        "version": 1,
        "fps": tier["fps"],
        "total_frames": combined["total_frames"],
        "frames": telemetry_rows,
    })
    video = suite_dir / f"{suite_id}.mp4"
    tone = suite_dir / "room_tone.wav"
    _write_room_tone(tone)
    combined["audio"] = [{
        "file": tone.resolve().as_posix(),
        "kind": "room_tone",
        "bus": "room_tone",
        "volume": 0.35,
        "loop": True,
    }]
    _write_json(combined_path, combined)
    try:
        mux(silent, combined_path, video, cinematic_mix=True, loudnorm=True)
    except (OSError, RuntimeError, ValueError):
        mux(silent, combined_path, video)
    review = suite_dir / "review"
    _clear_stills(review)
    extract_review_frames(video, review, _review_frames(combined))
    delivered = _run_qc(combined_path, suite_dir / "qc_telemetry.json", review, suite_dir / "qc_delivered.json", video)
    probe = _probe_video(video)
    status = _worst_status([delivered.get("status", "MISSING"), *[row["qc_status"] for row in scene_rows]])
    report = {
        "status": status,
        "pipeline": "tools/qc_pipeline.py run_qc",
        "renderer": "tools/render_episode3d.py godot_command + renderer/mux.py",
        "tier_source": "renderer/m7/render_scheduler.py QUALITY_TIERS STANDARD",
        "suite_id": suite_id,
        "style_id": compiled["style_id"],
        "title": compiled["title"],
        "render_tier": "STANDARD",
        "width": probe.get("width"),
        "height": probe.get("height"),
        "fps": probe.get("fps"),
        "duration_s": probe.get("duration_s"),
        "frames": probe.get("frames"),
        "bytes": probe.get("bytes"),
        "has_audio": probe.get("has_audio"),
        "video": video.as_posix(),
        "timeline_seconds": round(combined["total_frames"] / tier["fps"], 3),
        "timeline_frames": combined["total_frames"],
        "compiled_duration_seconds": compiled["duration_seconds"],
        "scenes": scene_rows,
        "delivered": delivered,
        "notes": [
            "Scene QC runs tools/qc_pipeline.py on that scene's stage, telemetry, and stills.",
            "delivered is tools/qc_pipeline.py on the concatenated MP4.",
            "Published at STANDARD 1280x720 24 fps. A room-tone bed is muxed so audio_sync has an audio stream.",
            "Walks are paced near 1.01 m/s with no one-frame position pop. Handoff beats carry the named prop.",
            "Static shots are marked as dialogue holds and the camera still dollies.",
            "Do not read a failed check as PASS.",
        ],
    }
    _write_json(suite_dir / "qc_report.json", report)
    try:
        silent.unlink()
    except OSError:
        pass
    print(
        f"{suite_id}: {probe.get('duration_s')}s {probe.get('width')}x{probe.get('height')} "
        f"@{probe.get('fps')} fps {probe.get('bytes')} bytes QC {status}",
        flush=True,
    )
    return report


def render_preview_videos(compiled_list: Sequence[Mapping[str, Any]], out_dir: Path) -> list[dict[str, Any]]:
    out_dir = Path(out_dir)
    results: list[dict[str, Any]] = []
    errors: list[str] = []
    for compiled in compiled_list:
        suite_id = str(compiled["suite_id"])
        try:
            results.append(render_suite_preview(compiled, out_dir))
        except (OSError, ValueError, RuntimeError, KeyError, json.JSONDecodeError, subprocess.TimeoutExpired, FileNotFoundError) as exc:
            errors.append(f"{suite_id}: {exc}")
            print(f"{suite_id} failed: {exc}", file=sys.stderr, flush=True)
    _write_json(out_dir / "video_render_summary.json", {"results": results, "errors": errors})
    if errors:
        raise RuntimeError("\n".join(errors))
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compile five cinematic suites and render three genre proof stills.")
    parser.add_argument("suites", nargs="*", help="suite ids; default is all five")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_GENERALIZATION_OUT)
    parser.add_argument("--no-render", action="store_true", help="write the compiled JSON without launching Godot")
    parser.add_argument(
        "--render-videos",
        action="store_true",
        help="render STANDARD MP4s at 1280x720 24 fps and skip proof stills",
    )
    args = parser.parse_args(argv)
    selected = list(args.suites) or list(SUITE_IDS)
    unknown = [suite_id for suite_id in selected if suite_id not in _PLANS]
    if unknown:
        print(f"unknown suite: {', '.join(unknown)}", file=sys.stderr)
        return 1
    try:
        written = write_compiled_suites(selected, args.out_dir)
        by_id = {item["suite_id"]: item for item in written}
        if "full_episode_10m" in by_id:
            _write_json(
                args.out_dir / "full_episode_10m_checkpoint.json",
                build_episode_verification(by_id["full_episode_10m"]),
            )
        if args.render_videos and not args.no_render:
            render_preview_videos([by_id[suite_id] for suite_id in selected], args.out_dir)
        elif not args.no_render:
            needed = [spec["suite_id"] for spec in PROOFS if spec["suite_id"] not in by_id]
            if needed:
                for item in write_compiled_suites(needed, args.out_dir):
                    by_id[item["suite_id"]] = item
            render_proof_stills(by_id, args.out_dir)
    except (OSError, ValueError, RuntimeError, KeyError, json.JSONDecodeError, subprocess.TimeoutExpired, FileNotFoundError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
