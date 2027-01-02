"""Gemini-backed director: visual bible, shot breakdown, and prompt rewrites."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .config import PROMPTS_DIR
from .gemini import GeminiClient
from .schema import (
    PREBUILT_TTS_VOICES,
    Bible,
    CharacterSpec,
    DialogueLine,
    LocationSpec,
    Shot,
    ShotPlan,
    enforce_hero_ratio,
    slugify,
)

BIBLE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "look": {"type": "string"},
        "palette": {"type": "string"},
        "lighting_notes": {"type": "string"},
        "characters": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "name": {"type": "string"},
                    "canonical_prompt": {"type": "string"},
                    "voice": {"type": "string"},
                    "voice_style": {"type": "string"},
                },
                "required": ["id", "name", "canonical_prompt", "voice", "voice_style"],
            },
        },
        "locations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "time_of_day": {"type": "string"},
                    "key_art_prompt": {"type": "string"},
                },
                "required": ["id", "name", "description", "time_of_day", "key_art_prompt"],
            },
        },
    },
    "required": ["look", "palette", "lighting_notes", "characters", "locations"],
}

BREAKDOWN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "scene_music_cues": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "scene": {"type": "integer"},
                    "cue": {"type": "string"},
                },
                "required": ["scene", "cue"],
            },
        },
        "setup_props": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "setup_group": {"type": "string"},
                    "props": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["setup_group", "props"],
            },
        },
        "shots": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "scene": {"type": "integer"},
                    "order": {"type": "integer"},
                    "duration_s": {"type": "number"},
                    "size": {"type": "string", "enum": ["EWS", "WS", "FS", "MS", "MCU", "CU", "ECU", "INSERT"]},
                    "angle": {"type": "string"},
                    "lens_mm": {"type": "integer"},
                    "camera_move": {"type": "string"},
                    "characters": {"type": "array", "items": {"type": "string"}},
                    "location": {"type": "string"},
                    "time_of_day": {"type": "string"},
                    "lighting": {"type": "string"},
                    "emotion": {"type": "string"},
                    "dialogue": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "speaker": {"type": "string"},
                                "text": {"type": "string"},
                                "style": {"type": "string"},
                                "vo": {"type": "boolean"},
                            },
                            "required": ["speaker", "text", "style"],
                        },
                    },
                    "keep_native_audio": {"type": "boolean"},
                    "native_dialogue": {"type": "boolean"},
                    "hero": {"type": "boolean"},
                    "cadence": {"type": "string", "enum": ["ones", "twos"]},
                    "transition_in": {"type": "string", "enum": ["cut", "dissolve", "match"]},
                    "trim_head_s": {"type": "number"},
                    "keyframe_prompt": {"type": "string"},
                    "end_keyframe_prompt": {"type": "string"},
                    "motion_prompt": {"type": "string"},
                    "music_cue": {"type": "string"},
                    "setup_group": {"type": "string"},
                    "props": {"type": "array", "items": {"type": "string"}},
                },
                "required": [
                    "id", "scene", "order", "duration_s", "size", "angle", "lens_mm",
                    "camera_move", "characters", "location", "time_of_day", "lighting",
                    "emotion", "dialogue", "keep_native_audio", "hero", "cadence",
                    "transition_in", "keyframe_prompt", "motion_prompt", "music_cue",
                ],
            },
        },
    },
    "required": ["scene_music_cues", "shots"],
}

REWRITE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "keyframe_prompt": {"type": "string"},
        "motion_prompt": {"type": "string"},
    },
    "required": ["keyframe_prompt", "motion_prompt"],
}


def load_look_prompt() -> str:
    return (PROMPTS_DIR / "look.md").read_text(encoding="utf-8").strip()


def load_motion_suffix() -> str:
    return (PROMPTS_DIR / "motion.md").read_text(encoding="utf-8").strip()


def _stable_slug(text: str, prefix: str) -> str:
    raw = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").lower()).strip("-")
    if raw:
        return slugify(text, prefix)
    digest = hashlib.sha1((text or "").strip().encode("utf-8")).hexdigest()[:8]
    return f"{prefix}_{digest}"


def merge_manifest_into_bible(manifest: dict[str, Any], bible: Bible) -> tuple[Bible, bool]:
    """Append newly introduced episode characters and locations into an existing shared Bible without mutating existing ones."""
    changed = False
    anime = manifest.get("anime") or {}
    used_voices = {c.voice for c in bible.characters if c.voice}
    for idx, raw_ch in enumerate(anime.get("characters") or []):
        if not isinstance(raw_ch, dict):
            continue
        name = str(raw_ch.get("name") or "").strip()
        raw_id = str(raw_ch.get("id") or "").strip()
        cid = raw_id or _stable_slug(name or f"char_{len(bible.characters) + 1}", "char")
        if bible.character_by_id_or_name(cid) is not None or (name and bible.character_by_id_or_name(name) is not None):
            continue
        voice_pool = [v for v in PREBUILT_TTS_VOICES if v not in used_voices] or list(PREBUILT_TTS_VOICES)
        voice = voice_pool[(len(bible.characters) + idx) % len(voice_pool)]
        used_voices.add(voice)
        appearance = str(raw_ch.get("appearance") or "").strip()
        voice_hint = str(raw_ch.get("voice_hint") or "").strip()
        bible.characters.append(
            CharacterSpec(
                id=cid,
                name=name or cid,
                appearance=appearance,
                personality=str(raw_ch.get("personality") or "").strip(),
                voice_hint=voice_hint,
                canonical_prompt=appearance or f"Original theatrical anime adult character {name or cid}",
                voice=voice,
                voice_style=voice_hint or "natural expressive theatrical anime voice",
            )
        )
        changed = True

    for raw_scene in manifest.get("scenes") or []:
        if not isinstance(raw_scene, dict):
            continue
        loc_name = str(raw_scene.get("location") or "").strip()
        if not loc_name:
            continue
        lid = _stable_slug(loc_name, "loc")
        if bible.location_by_id_or_name(loc_name) is not None or bible.location_by_id_or_name(lid) is not None:
            continue
        tod = str(raw_scene.get("time_of_day") or "dusk").strip() or "dusk"
        beat = str(raw_scene.get("beat") or "").strip()[:160]
        desc = f"{loc_name} ({tod})" + (f" — {beat}" if beat else "")
        bible.locations.append(
            LocationSpec(
                id=lid,
                name=loc_name,
                description=desc,
                time_of_day=tod,
                key_art_prompt=f"Detailed theatrical anime environment: {loc_name}, {tod}, atmospheric depth and lighting, no people, no text, no logos.",
            )
        )
        changed = True
    return bible, changed


def write_bible(gemini: GeminiClient, manifest: dict[str, Any]) -> Bible:
    anime = manifest["anime"]
    system = (PROMPTS_DIR / "director_bible.md").read_text(encoding="utf-8")
    user_payload = {
        "title": manifest["title"],
        "language": manifest["language"],
        "format": anime["format"],
        "orientation": anime["orientation"],
        "preset": anime.get("preset") or "custom",
        "requested_look": anime.get("look") or load_look_prompt(),
        "characters": anime.get("characters") or [],
        "scenes": [
            {
                "scene_number": s.get("scene_number"),
                "title": s.get("title"),
                "location": s.get("location"),
                "time_of_day": s.get("time_of_day"),
                "beat": s.get("beat"),
            }
            for s in manifest["scenes"]
        ],
    }
    if anime.get("product_placement"):
        user_payload["product_placement"] = anime["product_placement"]
    raw = gemini.generate_json(
        system=system,
        user_parts=[{"type": "text", "text": json.dumps(user_payload, ensure_ascii=False, indent=2)}],
        schema=BIBLE_SCHEMA,
    )
    input_chars = {
        str(c.get("id") or slugify(str(c.get("name") or ""))): c
        for c in (anime.get("characters") or [])
        if isinstance(c, dict)
    }
    chars: list[CharacterSpec] = []
    for item in raw.get("characters") or []:
        cid = str(item.get("id") or slugify(str(item.get("name") or "char"), "char"))
        src = input_chars.get(cid) or {}
        voice = str(item.get("voice") or "Kore")
        if voice not in PREBUILT_TTS_VOICES:
            voice = "Kore"
        chars.append(
            CharacterSpec(
                id=cid,
                name=str(item.get("name") or src.get("name") or cid),
                appearance=str(src.get("appearance") or item.get("canonical_prompt") or ""),
                personality=str(src.get("personality") or ""),
                voice_hint=str(src.get("voice_hint") or ""),
                canonical_prompt=str(item.get("canonical_prompt") or src.get("appearance") or ""),
                voice=voice,
                voice_style=str(item.get("voice_style") or src.get("voice_hint") or "warm natural theatrical anime voice"),
            )
        )
    # Guarantee every manifest character is preserved even if LLM omitted one.
    present = {c.id for c in chars}
    for cid, src in input_chars.items():
        if cid not in present:
            chars.append(
                CharacterSpec(
                    id=cid,
                    name=str(src.get("name") or cid),
                    appearance=str(src.get("appearance") or ""),
                    personality=str(src.get("personality") or ""),
                    voice_hint=str(src.get("voice_hint") or ""),
                    canonical_prompt=str(src.get("appearance") or ""),
                    voice="Aoede" if len(chars) % 2 == 0 else "Orus",
                    voice_style=str(src.get("voice_hint") or "natural expressive voice"),
                )
            )

    locs: list[LocationSpec] = []
    for item in raw.get("locations") or []:
        lid = str(item.get("id") or slugify(str(item.get("name") or "loc"), "loc"))
        locs.append(
            LocationSpec(
                id=lid,
                name=str(item.get("name") or lid),
                description=str(item.get("description") or ""),
                time_of_day=str(item.get("time_of_day") or "dusk"),
                key_art_prompt=str(item.get("key_art_prompt") or item.get("description") or ""),
            )
        )
    return Bible(
        story_id=anime["story_id"],
        look=str(raw.get("look") or load_look_prompt()),
        palette=str(raw.get("palette") or ""),
        lighting_notes=str(raw.get("lighting_notes") or ""),
        characters=chars,
        locations=locs,
        flow_project_name=f"anime-{slugify(anime['story_id'], 'project')}",
    )


def break_down(
    gemini: GeminiClient,
    manifest: dict[str, Any],
    bible: Bible,
    *,
    cache_dir: Path | None = None,
) -> ShotPlan:
    anime = manifest["anime"]
    hero_ratio = float((anime.get("budget") or {}).get("hero_ratio", 0.15))
    system = (PROMPTS_DIR / "director_breakdown.md").read_text(encoding="utf-8")
    bible_compact = {
        "look": bible.look[:400],
        "palette": bible.palette[:300],
        "characters": [
            {"id": c.id, "name": c.name, "appearance": c.appearance[:260]}
            for c in bible.characters
        ],
        "locations": [
            {"id": l.id, "name": l.name, "time_of_day": l.time_of_day, "description": l.description[:220]}
            for l in bible.locations
        ],
    }

    if cache_dir is not None:
        cache_dir.mkdir(parents=True, exist_ok=True)
    shots: list[Shot] = []
    cues: dict[str, str] = {}
    setup_props: dict[str, list[str]] = {}
    prior_summary: list[str] = []

    def _merge_props(group: str, items: list[str]) -> None:
        gk = (group or "").strip()
        if not gk or not items:
            return
        bucket = setup_props.setdefault(gk, [])
        seen = {p.lower() for p in bucket}
        for raw_p in items:
            ps = str(raw_p).strip()
            pk = ps.lower()
            if ps and pk not in seen and len(bucket) < 8:
                seen.add(pk)
                bucket.append(ps)

    # Break down one scene at a time so reasoning models never truncate long films.
    for scene in manifest["scenes"]:
        scene_no = int(scene.get("scene_number") or (len(prior_summary) + 1))
        cache_file = (cache_dir / f"scene_{scene_no:02d}.json") if cache_dir else None
        if cache_file and cache_file.is_file():
            raw = json.loads(cache_file.read_text(encoding="utf-8"))
            backend_label = "cached"
        else:
            payload = {
                "title": manifest["title"],
                "language": manifest["language"],
                "format": anime["format"],
                "orientation": anime["orientation"],
                "preset": anime.get("preset") or "custom",
                "hero_ratio": hero_ratio,
                "instruction": (
                    f"Break down ONLY scene {scene_no}. Keep shot IDs prefixed with s{scene_no:02d}_. "
                    f"Return between {max(3, len(scene.get('shots') or []))} and {max(3, len(scene.get('shots') or [])) + 2} shots. "
                    "Each prompt field is at most 45 words. No nested double quotes."
                ),
                "prior_scenes_summary": prior_summary[-3:],
                "bible": bible_compact,
                "scenes": [scene],
            }
            if anime.get("product_placement"):
                payload["product_placement"] = anime["product_placement"]
            raw = gemini.generate_json(
                system=system,
                user_parts=[{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
                schema=BREAKDOWN_SCHEMA,
            )
            backend_label = gemini.last_backend
            if cache_file:
                cache_file.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        scene_shots: list[Shot] = []
        for idx, item in enumerate(raw.get("shots") or []):
            item = dict(item)
            item["scene"] = scene_no
            if not item.get("id"):
                item["id"] = f"s{scene_no:02d}_{idx + 1:02d}"
            elif not str(item["id"]).startswith(f"s{scene_no:02d}_"):
                item["id"] = f"s{scene_no:02d}_{idx + 1:02d}"
            scene_shots.append(Shot.from_dict(item))
        for sp_entry in (raw.get("setup_props") or []):
            if isinstance(sp_entry, dict):
                _merge_props(str(sp_entry.get("setup_group") or ""), list(sp_entry.get("props") or []))
        for sh in scene_shots:
            if sh.setup_group and sh.props:
                _merge_props(sh.setup_group, sh.props)
        shots.extend(scene_shots)
        for entry in (raw.get("scene_music_cues") or []):
            if isinstance(entry, dict) and entry.get("cue"):
                cues[str(entry.get("scene") or scene_no)] = str(entry["cue"])
        prior_summary.append(
            f"Scene {scene_no} ({scene.get('title', '')}): {len(scene_shots)} shots, ending on {scene_shots[-1].size if scene_shots else 'WS'} at {scene.get('location', '')}"
        )
        print(f"[plan] scene {scene_no}: {len(scene_shots)} shots ({backend_label})", flush=True)

    # Backfill consistent setup_props onto every shot sharing the same setup_group.
    for sh in shots:
        if sh.setup_group and sh.setup_group in setup_props:
            merged: list[str] = []
            seen: set[str] = set()
            for p in list(setup_props[sh.setup_group]) + list(sh.props):
                ps = str(p).strip()
                pk = ps.lower()
                if ps and pk not in seen:
                    seen.add(pk)
                    merged.append(ps)
            sh.props = merged[:8]

    enforce_hero_ratio(shots, hero_ratio)
    return ShotPlan(
        title=manifest["title"],
        language=manifest["language"],
        shots=shots,
        scene_music_cues=cues,
        setup_props=setup_props,
    )


def rewrite_prompt(gemini: GeminiClient, shot: Shot, reason: str, *, mode: str = "keyframe") -> tuple[str, str]:
    system = (
        "You are an animation prompt supervisor fixing a rejected anime shot prompt. "
        "Keep the exact character identities, story intent, and visual style; remove any risky phrasing, "
        "text/logo triggers, or overly complex camera/limb choreography. "
        "Never mention living artist names. Return strictly valid JSON."
    )
    props_line = (
        f"Locked set props (keep present and unchanged): {', '.join(shot.props)}\n"
        if shot.props
        else ""
    )
    user = (
        f"Mode: {mode}\n"
        f"Rejection reason: {reason}\n"
        f"{props_line}"
        f"Original keyframe_prompt: {shot.keyframe_prompt}\n"
        f"Original motion_prompt: {shot.motion_prompt}\n"
        "Rewrite cleanly and concisely in English."
    )
    raw = gemini.generate_json(
        system=system,
        user_parts=[{"type": "text", "text": user}],
        schema=REWRITE_SCHEMA,
    )
    kf = str(raw.get("keyframe_prompt") or shot.keyframe_prompt).strip()
    mp = str(raw.get("motion_prompt") or shot.motion_prompt).strip()
    return kf, mp
