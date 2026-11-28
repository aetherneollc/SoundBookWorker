#!/usr/bin/env python3
"""M7.18 generalization suite.

Compiles five cinematic episodes from the art, set, lighting, and camera
directors. Camera coordinates come from ``CinematicDirector`` (or
``renderer.director_ir`` when that module exposes a compatible planner).
Story beats name the speakers, actions, and anchors; they do not copy the
30-second anomaly-bay demo shots.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
import subprocess
import sys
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
    "ivo": "dr_su",
    "nora": "dr_su",
    "hao": "chen",
    "aya": "linlan",
    "shen": "director_zhou",
    "linlan": "linlan",
    "chen": "chen",
    "director_zhou": "director_zhou",
    "dr_su": "dr_su",
}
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compile five cinematic suites and render three genre proof stills.")
    parser.add_argument("suites", nargs="*", help="suite ids; default is all five")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_GENERALIZATION_OUT)
    parser.add_argument("--no-render", action="store_true", help="write the compiled JSON without launching Godot")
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
        if not args.no_render:
            needed = [spec["suite_id"] for spec in PROOFS if spec["suite_id"] not in by_id]
            if needed:
                for item in write_compiled_suites(needed, args.out_dir):
                    by_id[item["suite_id"]] = item
            render_proof_stills(by_id, args.out_dir)
    except (OSError, ValueError, RuntimeError, KeyError, json.JSONDecodeError, subprocess.TimeoutExpired) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
