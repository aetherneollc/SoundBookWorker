"""Vision and video QC rubrics plus final film critique using Gemini."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .config import PROMPTS_DIR
from .gemini import GeminiClient

KEYFRAME_QC_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "scores": {
            "type": "object",
            "properties": {
                "identity": {"type": "number"},
                "outfit": {"type": "number"},
                "anatomy": {"type": "number"},
                "composition": {"type": "number"},
                "style": {"type": "number"},
                "cleanliness": {"type": "number"},
                "set_continuity": {"type": "number"},
            },
            "required": ["identity", "outfit", "anatomy", "composition", "style", "cleanliness"],
        },
        "overall": {"type": "number"},
        "accept": {"type": "boolean"},
        "issues": {"type": "array", "items": {"type": "string"}},
        "fix_hint": {"type": "string"},
    },
    "required": ["scores", "overall", "accept", "issues", "fix_hint"],
}

VIDEO_QC_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "scores": {
            "type": "object",
            "properties": {
                "identity_stability": {"type": "number"},
                "no_morphing": {"type": "number"},
                "anatomy": {"type": "number"},
                "temporal_stability": {"type": "number"},
                "style_match": {"type": "number"},
                "intent_match": {"type": "number"},
                "cleanliness": {"type": "number"},
            },
            "required": [
                "identity_stability",
                "no_morphing",
                "anatomy",
                "temporal_stability",
                "style_match",
                "intent_match",
                "cleanliness",
            ],
        },
        "overall": {"type": "number"},
        "accept": {"type": "boolean"},
        "issues": {"type": "array", "items": {"type": "string"}},
        "fix_hint": {"type": "string"},
    },
    "required": ["scores", "overall", "accept", "issues", "fix_hint"],
}

FINAL_CRITIQUE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "overall_score": {"type": "number"},
        "visual_cohesion": {"type": "string"},
        "character_consistency": {"type": "string"},
        "lighting_and_atmosphere": {"type": "string"},
        "top_strengths": {"type": "array", "items": {"type": "string"}},
        "top_weaknesses": {"type": "array", "items": {"type": "string"}},
        "reshoot_shot_ids": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "overall_score",
        "visual_cohesion",
        "character_consistency",
        "lighting_and_atmosphere",
        "top_strengths",
        "top_weaknesses",
        "reshoot_shot_ids",
    ],
}


def compute_keyframe_overall(scores: dict[str, Any]) -> float:
    weights = {
        "identity": 0.25,
        "outfit": 0.15,
        "anatomy": 0.20,
        "composition": 0.15,
        "style": 0.15,
        "cleanliness": 0.10,
    }
    total = 0.0
    for k, w in weights.items():
        try:
            v = max(0.0, min(10.0, float(scores.get(k, 0.0))))
        except (TypeError, ValueError):
            v = 0.0
        total += v * w
    if "set_continuity" in scores and scores.get("set_continuity") is not None:
        try:
            sc_val = max(0.0, min(10.0, float(scores["set_continuity"])))
        except (TypeError, ValueError):
            sc_val = 10.0
        if sc_val < 6.0:
            total = min(total, 5.8)
    return round(total, 2)


def compute_video_overall(scores: dict[str, Any]) -> float:
    keys = (
        "identity_stability",
        "no_morphing",
        "anatomy",
        "temporal_stability",
        "style_match",
        "intent_match",
        "cleanliness",
    )
    vals = []
    for k in keys:
        try:
            vals.append(max(0.0, min(10.0, float(scores.get(k, 0.0)))))
        except (TypeError, ValueError):
            vals.append(0.0)
    mean = sum(vals) / len(vals) if vals else 0.0
    if float(scores.get("cleanliness", 10.0)) < 6.0:
        mean = min(mean, 5.2)
    if float(scores.get("no_morphing", 10.0)) < 5.0:
        mean = min(mean, 5.0)
    return round(mean, 2)


def score_keyframe(
    gemini: GeminiClient,
    *,
    candidate_path: Path,
    ref_images: list[tuple[str, Path]],
    shot_description: str,
) -> dict[str, Any]:
    system = (PROMPTS_DIR / "qc_keyframe.md").read_text(encoding="utf-8")
    images = list(ref_images) + [("Candidate Keyframe", candidate_path)]
    prompt = f"Evaluate the Candidate Keyframe against the references and shot spec:\n{shot_description}"
    res = gemini.score_images(system=system, prompt=prompt, images=images, schema=KEYFRAME_QC_SCHEMA)
    scores = res.get("scores") or {}
    overall = compute_keyframe_overall(scores)
    set_cont_ok = True
    if "set_continuity" in scores and scores.get("set_continuity") is not None:
        try:
            set_cont_ok = float(scores["set_continuity"]) >= 6.0
        except (TypeError, ValueError):
            set_cont_ok = True
    accept = (
        overall >= 7.0
        and float(scores.get("cleanliness", 0.0)) >= 7.0
        and float(scores.get("anatomy", 0.0)) >= 6.0
        and set_cont_ok
    )
    res["overall"] = overall
    res["accept"] = accept
    return res


def score_clip(
    gemini: GeminiClient,
    *,
    clip_path: Path,
    keyframe_path: Path | None,
    motion_prompt: str,
    ffmpeg: str | None = None,
) -> dict[str, Any]:
    system = (PROMPTS_DIR / "qc_video.md").read_text(encoding="utf-8")
    prompt = f"Evaluate the Candidate Video Clip against the start keyframe and motion prompt:\n{motion_prompt}"
    res = gemini.score_video(
        system=system,
        prompt=prompt,
        video_path=clip_path,
        keyframe_path=keyframe_path,
        schema=VIDEO_QC_SCHEMA,
        ffmpeg=ffmpeg,
    )
    scores = res.get("scores") or {}
    overall = compute_video_overall(scores)
    accept = overall >= 6.0 and float(scores.get("cleanliness", 0.0)) >= 6.0
    res["overall"] = overall
    res["accept"] = accept
    return res


def critique_final_film(
    gemini: GeminiClient,
    *,
    contact_sheet_path: Path,
    sample_frames: list[tuple[str, Path]],
    title: str,
    shot_ids: list[str],
) -> dict[str, Any]:
    system = (
        "You are a theatrical anime executive producer conducting a final screening review. "
        "Critique visual cohesion, character consistency, cross-shot set and prop continuity "
        "(props like books, maps, lamps staying consistent across cuts in the same scene), "
        "lighting/atmosphere, and identify any weak shots worth reshooting. Return strictly valid JSON."
    )
    images = [("Contact Sheet", contact_sheet_path)] + sample_frames
    prompt = (
        f"Film title: {title}\n"
        f"Shot IDs in contact sheet order: {', '.join(shot_ids)}\n"
        "Inspect the contact sheet and sample full-resolution frames honestly."
    )
    return gemini.score_images(system=system, prompt=prompt, images=images, schema=FINAL_CRITIQUE_SCHEMA)
