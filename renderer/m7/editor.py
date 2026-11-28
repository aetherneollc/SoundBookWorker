#!/usr/bin/env python3
"""StoryBeat editorial assembly: pacing, J/L cuts, and one grade per scene.

Picture cuts stay on the action. Dialogue audio may pre-lap (J-cut) or carry
across the next picture (L-cut). Every shot in a scene shares the grade built
from ``configs/styles`` and the lighting preset so a cut does not jump color.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from renderer.m7.lighting_director import DEFAULT_PRESET_ID, PRESET_ALIASES, LightingDirector
from renderer.mux import build_color_grade_filter

ROOT = Path(__file__).resolve().parents[2]
STYLES_DIR = ROOT / "configs" / "styles"

PRE_DIALOGUE_FRAMES = 8
POST_DIALOGUE_FRAMES = 10
POST_EVENT_HOLD_FRAMES = 12
INITIATION_GUARD_FRAMES = 8
J_CUT_DIALOGUE_FRAMES = 8
L_CUT_DIALOGUE_FRAMES = 10
REACTION_HOLD_FRAMES = 16
ESTABLISHING_FRAMES = 24

CLOSE_TYPES = frozenset(
    {"close_up", "closeup", "extreme_close_up", "extreme_closeup", "ecu", "insert", "detail"}
)
WIDE_TYPES = frozenset({"wide", "establishing", "full", "master"})
SCENE_PRESET = {
    "corridor": "low_key_suspense",
    "med_lab": "soft_dialogue",
    "command_deck": "cold_industrial",
    "anomaly_bay": "low_key_suspense",
    "urban_office": "warm_interior",
    "ancient_ruins": "daylight_natural",
}

_lighting: LightingDirector | None = None


class StoryBeat:
    """One editorial beat. Dict-shaped so callers can pass JSON objects too."""

    def __init__(self, **fields: Any) -> None:
        self.data = dict(fields)

    def to_dict(self) -> dict[str, Any]:
        return dict(self.data)


def _as_dict(beat: Any) -> dict[str, Any]:
    if isinstance(beat, StoryBeat):
        return beat.to_dict()
    if hasattr(beat, "to_dict") and not isinstance(beat, Mapping):
        return dict(beat.to_dict())
    return dict(beat)


def _shot_type(shot: Mapping[str, Any]) -> str:
    return str(shot.get("shot_type", shot.get("type", ""))).strip().lower()


def _equipment_id(shot: Mapping[str, Any]) -> str:
    return str(shot.get("equipment_id") or shot.get("equipment") or "").strip()


def _same_equipment_cut(previous: Mapping[str, Any], shot: Mapping[str, Any]) -> bool:
    """Repetitive coverage of the same device from the same shot size."""
    left = _equipment_id(previous)
    right = _equipment_id(shot)
    if not left or left != right:
        return False
    return _shot_type(previous) == _shot_type(shot)


def reject_duplicate_shots(shots: Iterable[Mapping[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Drop a later cut that repeats the previous equipment coverage."""
    kept: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for raw in shots:
        shot = dict(raw)
        if kept and _same_equipment_cut(kept[-1], shot):
            shot["reason"] = "repetitive_equipment_cut"
            rejected.append(shot)
            continue
        kept.append(shot)
    return {"kept": kept, "rejected": rejected}


def cut_timing(
    picture_cut_frame: int,
    *,
    j_cut_frames: int = 0,
    l_cut_frames: int = 0,
    fps: int = 24,
) -> dict[str, Any]:
    """Picture stays on ``picture_cut_frame``. J pre-laps audio; L carries it."""
    rate = max(1, int(fps))
    cut = int(picture_cut_frame)
    prelap = max(0, int(j_cut_frames))
    carry = max(0, int(l_cut_frames))
    return {
        "picture_cut_frame": cut,
        "picture_cut_s": cut / rate,
        "j_cut_frames": prelap,
        "l_cut_frames": carry,
        "fps": rate,
        "incoming_audio_start_frame": cut - prelap,
        "outgoing_audio_end_frame": cut + carry,
        "audio_prelap_s": prelap / rate,
        "audio_carry_s": carry / rate,
    }


def j_l_cut_timing(
    picture_cut_frame: int,
    *,
    j_cut_frames: int = 0,
    l_cut_frames: int = 0,
    fps: int = 24,
) -> dict[str, Any]:
    return cut_timing(
        picture_cut_frame,
        j_cut_frames=j_cut_frames,
        l_cut_frames=l_cut_frames,
        fps=fps,
    )


def avoid_mid_initiation(cut_frame: int, action_start: int, initiation_frames: int = INITIATION_GUARD_FRAMES) -> int:
    """Pull a cut that lands inside the wind-up back to the action start."""
    start = int(action_start)
    guard = max(1, int(initiation_frames))
    cut = int(cut_frame)
    if start < cut < start + guard:
        return start
    return cut


def _intent(shot: Mapping[str, Any]) -> str:
    return str(shot.get("intent") or shot.get("role") or "").strip().lower()


def choose_transition(previous: Mapping[str, Any], nxt: Mapping[str, Any]) -> dict[str, int]:
    """J-cut into dialogue. L-cut dialogue over a reaction. Never pre-lap an initiation."""
    prev_intent = _intent(previous)
    next_intent = _intent(nxt)
    if prev_intent == "dialogue" and next_intent in {"reaction", "insert", "cutaway"}:
        return {"j_cut_frames": 0, "l_cut_frames": L_CUT_DIALOGUE_FRAMES}
    if next_intent == "dialogue" and prev_intent != "dialogue":
        if str(nxt.get("action_phase", "")).lower() == "initiate":
            return {"j_cut_frames": 0, "l_cut_frames": 0}
        return {"j_cut_frames": J_CUT_DIALOGUE_FRAMES, "l_cut_frames": 0}
    return {"j_cut_frames": 0, "l_cut_frames": 0}


def apply_pacing_rules(shots: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Pad dialogue, hold after events, and refuse cuts inside action initiation."""
    paced: list[dict[str, Any]] = []
    for raw in shots:
        shot = dict(raw)
        shot["in_frame"] = int(shot.get("in_frame", shot.get("from_frame", 0)))
        shot["out_frame"] = int(shot.get("out_frame", shot.get("to_frame", shot["in_frame"] + 1)))
        line_in = shot.get("line_in", shot.get("dialogue_in"))
        line_out = shot.get("line_out", shot.get("dialogue_out"))
        if line_in is not None and line_out is not None:
            shot["in_frame"] = max(0, min(shot["in_frame"], int(line_in) - PRE_DIALOGUE_FRAMES))
            shot["out_frame"] = max(shot["out_frame"], int(line_out) + POST_DIALOGUE_FRAMES)
        action_start = shot.get("action_start_frame")
        if action_start is not None:
            start = int(action_start)
            guard = int(shot.get("initiation_frames", INITIATION_GUARD_FRAMES))
            window_end = start + max(1, guard)
            if start < shot["in_frame"] < window_end:
                shot["in_frame"] = start
            leaving_early = shot["out_frame"] < window_end and (
                str(shot.get("action_phase", "")).lower() == "initiate" or start <= shot["out_frame"]
            )
            if leaving_early and shot["out_frame"] > start:
                shot["out_frame"] = window_end
        if shot.get("event") or shot.get("post_event"):
            event_frame = int(shot.get("event_frame", shot["out_frame"]))
            shot["out_frame"] = max(shot["out_frame"], event_frame + POST_EVENT_HOLD_FRAMES)
            shot["hold"] = True
        if shot["out_frame"] <= shot["in_frame"]:
            shot["out_frame"] = shot["in_frame"] + 1
        paced.append(shot)
    return paced


def _insert_coverage(shots: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Add an establishing opener and reaction coverage when the beats omit them."""
    inserted: list[dict[str, Any]] = []
    sequence = [dict(shot) for shot in shots]
    if sequence and _shot_type(sequence[0]) in CLOSE_TYPES and not any(
        _shot_type(shot) in WIDE_TYPES or _intent(shot) == "establish" for shot in sequence
    ):
        opener = {
            "shot_id": "establishing_insert",
            "shot_type": "establishing",
            "role": "establishing",
            "intent": "establish",
            "in_frame": 0,
            "out_frame": ESTABLISHING_FRAMES,
            "generated": True,
            "equipment_id": "",
        }
        sequence.insert(0, opener)
        inserted.append(opener)
    covered: list[dict[str, Any]] = []
    for index, shot in enumerate(sequence):
        covered.append(shot)
        listener = str(shot.get("listener") or "").strip()
        if _intent(shot) != "dialogue" or not listener:
            continue
        nxt = sequence[index + 1] if index + 1 < len(sequence) else None
        if nxt is not None and _intent(nxt) in {"reaction", "reply"}:
            continue
        reaction = {
            "shot_id": f"reaction_{shot.get('shot_id', index)}",
            "shot_type": "close_up",
            "role": "reaction",
            "intent": "reaction",
            "subject": listener,
            "in_frame": int(shot.get("out_frame", 0)),
            "out_frame": int(shot.get("out_frame", 0)) + REACTION_HOLD_FRAMES,
            "generated": True,
            "equipment_id": "",
        }
        covered.append(reaction)
        inserted.append(reaction)
    return covered, inserted


def _lighting_director() -> LightingDirector:
    global _lighting
    if _lighting is None:
        _lighting = LightingDirector()
    return _lighting


def _load_style(scene: Mapping[str, Any], style_bible: Mapping[str, Any] | None) -> dict[str, Any]:
    if isinstance(style_bible, Mapping):
        return dict(style_bible)
    style_id = str(scene.get("style_id") or scene.get("style") or "cinematic_scifi")
    path = STYLES_DIR / f"{style_id}.json"
    if path.is_file():
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            return payload
    return {"style_id": style_id}


def _resolve_preset_id(scene: Mapping[str, Any], lighting_preset: str | None) -> str:
    raw = lighting_preset or scene.get("lighting_preset") or scene.get("lighting_profile")
    if not raw:
        scene_type = str(scene.get("scene_type", scene.get("set_id", ""))).strip().lower()
        raw = SCENE_PRESET.get(scene_type, DEFAULT_PRESET_ID)
    key = PRESET_ALIASES.get(str(raw).strip().lower(), str(raw).strip().lower())
    director = _lighting_director()
    if key not in director.presets:
        key = DEFAULT_PRESET_ID
    return key


def resolve_scene_grade(
    scene: Mapping[str, Any] | None = None,
    *,
    style_bible: Mapping[str, Any] | None = None,
    lighting_preset: str | None = None,
) -> dict[str, Any]:
    """One numeric grade for the scene, style file first, preset numbers under it."""
    scene_data = dict(scene or {})
    style = _load_style(scene_data, style_bible)
    preset_id = _resolve_preset_id(scene_data, lighting_preset)
    preset = _lighting_director().get_preset(preset_id)
    grade_block = preset.get("grade") if isinstance(preset.get("grade"), Mapping) else {}
    tonemap = preset.get("tonemap") if isinstance(preset.get("tonemap"), Mapping) else {}
    grade: dict[str, Any] = {
        "contrast": float(grade_block.get("contrast", 1.0)),
        "saturation": float(grade_block.get("saturation", 1.0)),
        "temperature": float(grade_block.get("temperature", 0.0)),
        "vignette": float(grade_block.get("vignette", 0.0)),
        "exposure": float(tonemap.get("exposure", grade_block.get("exposure", 1.0))),
        "preset_id": preset_id,
        "style_id": str(style.get("style_id", scene_data.get("style_id", ""))),
    }
    override = style.get("grade")
    if isinstance(override, Mapping):
        for key in ("contrast", "saturation", "temperature", "vignette", "exposure", "lut", "cube"):
            if key in override:
                grade[key] = override[key]
    scene_grade = scene_data.get("grade")
    if isinstance(scene_grade, Mapping):
        grade.update(dict(scene_grade))
    if scene_data.get("lut"):
        grade["lut"] = scene_data["lut"]
    return grade


def scene_color_grade_filter(
    scene: Mapping[str, Any] | None = None,
    *,
    style_bible: Mapping[str, Any] | None = None,
    lighting_preset: str | None = None,
) -> str:
    """FFmpeg filter shared by every shot in the scene."""
    return build_color_grade_filter(
        resolve_scene_grade(scene, style_bible=style_bible, lighting_preset=lighting_preset)
    )


def _normalize_shot(raw: Mapping[str, Any], index: int) -> dict[str, Any]:
    shot = dict(raw)
    shot.setdefault("shot_id", shot.get("id", f"shot_{index}"))
    shot.setdefault("shot_type", shot.get("type", "medium"))
    shot.setdefault("in_frame", int(shot.get("from_frame", 0)))
    shot.setdefault("out_frame", int(shot.get("to_frame", int(shot["in_frame"]) + 24)))
    shot.setdefault("generated", False)
    if "intent" not in shot and shot.get("role"):
        shot["intent"] = shot["role"]
    return shot


def assemble_edit(
    beats: Iterable[Any],
    *,
    scene: Mapping[str, Any] | None = None,
    fps: int = 24,
    style_bible: Mapping[str, Any] | None = None,
    lighting_preset: str | None = None,
) -> dict[str, Any]:
    """Pace a beat list into a cut timeline with shared color and J/L audio."""
    scene_data = dict(scene or {})
    rate = max(1, int(fps or scene_data.get("fps") or 24))
    normalized = [_normalize_shot(_as_dict(beat), index) for index, beat in enumerate(beats)]
    unique = reject_duplicate_shots(normalized)
    covered, inserted = _insert_coverage(unique["kept"])
    paced = apply_pacing_rules(covered)
    grade = resolve_scene_grade(scene_data, style_bible=style_bible, lighting_preset=lighting_preset)
    grade_filter = build_color_grade_filter(grade)
    for shot in paced:
        shot["grade_filter"] = grade_filter
        shot["grade_preset"] = grade.get("preset_id")
    boundaries: list[dict[str, Any]] = []
    for index in range(len(paced) - 1):
        choice = choose_transition(paced[index], paced[index + 1])
        picture_frames = sum(int(item["out_frame"]) - int(item["in_frame"]) for item in paced[: index + 1])
        timing = cut_timing(picture_frames, fps=rate, **choice)
        timing["from_shot"] = paced[index]["shot_id"]
        timing["to_shot"] = paced[index + 1]["shot_id"]
        boundaries.append(timing)
    return {
        "version": 1,
        "fps": rate,
        "scene_type": str(scene_data.get("scene_type", scene_data.get("set_id", ""))),
        "grade": grade,
        "grade_filter": grade_filter,
        "shots": paced,
        "rejected": unique["rejected"],
        "inserted": inserted,
        "boundaries": boundaries,
        "pacing": {
            "pre_dialogue_frames": PRE_DIALOGUE_FRAMES,
            "post_dialogue_frames": POST_DIALOGUE_FRAMES,
            "post_event_hold_frames": POST_EVENT_HOLD_FRAMES,
            "initiation_guard_frames": INITIATION_GUARD_FRAMES,
        },
    }


def build_assembly_filter(
    clips: Iterable[Mapping[str, Any]],
    boundaries: Iterable[Mapping[str, Any]] | None = None,
    *,
    fps: int = 24,
    grade_filter: str = "",
) -> dict[str, Any]:
    """FFmpeg graph: hard picture cuts, J-cut pre-lap, L-cut audio tails, one grade."""
    rate = max(1, int(fps))
    sequence = [dict(clip) for clip in clips]
    joins = [dict(item) for item in (boundaries or [])]
    timeline: list[dict[str, Any]] = []
    picture_cursor = 0
    video_parts: list[str] = []
    audio_parts: list[str] = []
    video_labels: list[str] = []
    audio_labels: list[str] = []
    for index, clip in enumerate(sequence):
        in_frame = int(clip.get("in_frame", 0))
        out_frame = int(clip.get("out_frame", in_frame + 1))
        picture_frames = max(1, out_frame - in_frame)
        incoming = joins[index - 1] if index > 0 and index - 1 < len(joins) else {}
        outgoing = joins[index] if index < len(joins) else {}
        j_frames = int(incoming.get("j_cut_frames", 0) or 0)
        l_frames = int(outgoing.get("l_cut_frames", 0) or 0)
        audio_in = in_frame - j_frames
        audio_out = out_frame + l_frames
        audio_in_used = max(0, audio_in)
        picture_start = picture_cursor
        audio_start = picture_start - j_frames
        entry = {
            "index": index,
            "file": str(clip.get("file", "")),
            "picture_start_frame": picture_start,
            "picture_end_frame": picture_start + picture_frames,
            "audio_start_frame": audio_start,
            "audio_end_frame": picture_start + picture_frames + l_frames,
            "j_cut_frames": j_frames,
            "l_cut_frames": l_frames,
            "audio_in_clamped": audio_in < 0,
        }
        timeline.append(entry)
        picture_in_s = in_frame / rate
        picture_out_s = out_frame / rate
        audio_in_s = audio_in_used / rate
        audio_out_s = max(audio_in_used + 1, audio_out) / rate
        video_parts.append(
            f"[{index}:v]trim=start={picture_in_s:.6f}:end={picture_out_s:.6f},setpts=PTS-STARTPTS[v{index}]"
        )
        delay_ms = int(round(max(0, audio_start) * 1000 / rate))
        audio_chain = (
            f"[{index}:a]atrim=start={audio_in_s:.6f}:end={audio_out_s:.6f},asetpts=PTS-STARTPTS"
        )
        if delay_ms:
            audio_chain += f",adelay={delay_ms}:all=1"
        audio_chain += f"[a{index}]"
        audio_parts.append(audio_chain)
        video_labels.append(f"[v{index}]")
        audio_labels.append(f"[a{index}]")
        picture_cursor += picture_frames
    if not sequence:
        return {"filter_complex": "", "timeline": [], "video_filters": grade_filter}
    concat = (
        f"{''.join(video_labels)}concat=n={len(sequence)}:v=1:a=0[vcat]"
    )
    if grade_filter:
        video_tail = f"{concat};[vcat]{grade_filter}[vout]"
    else:
        video_tail = concat.replace("[vcat]", "[vout]")
    mix = (
        f"{''.join(audio_labels)}amix=inputs={len(sequence)}:"
        f"duration=longest:dropout_transition=0:normalize=0[aout]"
    )
    filter_complex = ";".join(video_parts + audio_parts + [video_tail, mix])
    return {
        "filter_complex": filter_complex,
        "timeline": timeline,
        "video_filters": grade_filter,
        "fps": rate,
    }
