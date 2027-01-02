"""Data contract and validation for anime_studio projects, bibles, and shot plans."""
from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SHOT_SIZES = ("EWS", "WS", "FS", "MS", "MCU", "CU", "ECU", "INSERT")
CADENCES = ("ones", "twos")
TRANSITIONS = ("cut", "dissolve", "match")
FORMATS = ("episode", "film")
ORIENTATIONS = ("landscape", "portrait")
RUNNERS = ("local", "actions", "colab")

PREBUILT_TTS_VOICES = (
    "Zephyr", "Puck", "Charon", "Kore", "Fenrir", "Leda", "Orus", "Aoede",
    "Callirrhoe", "Autonoe", "Enceladus", "Iapetus", "Umbriel", "Algieba",
    "Despina", "Erinome", "Algenib", "Rasalgethi", "Laomedeia", "Achernar",
    "Alnilam", "Schedar", "Gacrux", "Pulcherrima", "Achird", "Zubenelgenubi",
    "Vindemiatrix", "Sadachbia", "Sadaltager", "Sulafat",
)


def slugify(text: str, fallback: str = "anime-film") -> str:
    raw = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").lower()).strip("-")
    return raw[:40] or fallback


@dataclass
class BudgetConfig:
    base_model: str = "veo-lite-lp"
    fallback_model: str = "veo-lite"
    hero_model: str = "omni-1.2-flash"
    max_credits: int = 1500
    takes: int = 2
    hero_ratio: float = 0.15
    max_hero_shot_credits: int = 300

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "BudgetConfig":
        raw = raw or {}
        return cls(
            base_model=str(raw.get("base_model") or "veo-lite-lp").strip(),
            fallback_model=str(raw.get("fallback_model") or "veo-lite").strip(),
            hero_model=str(raw.get("hero_model") or "omni-1.2-flash").strip(),
            max_credits=max(0, int(raw.get("max_credits", 1500))),
            takes=max(1, min(4, int(raw.get("takes", 2)))),
            hero_ratio=max(0.0, min(1.0, float(raw.get("hero_ratio", 0.15)))),
            max_hero_shot_credits=max(1, int(raw.get("max_hero_shot_credits", 300))),
        )


@dataclass
class CharacterSpec:
    id: str
    name: str
    appearance: str
    personality: str = ""
    voice_hint: str = ""
    canonical_prompt: str = ""
    voice: str = "Kore"
    voice_style: str = ""
    sheet_media_id: str | None = None
    sheet_server_path: str | None = None
    sheet_local_path: str | None = None
    portrait_media_id: str | None = None
    portrait_server_path: str | None = None
    portrait_local_path: str | None = None
    entity_id: str | None = None
    entity_name: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "CharacterSpec":
        known = set(cls.__dataclass_fields__)
        data = {k: v for k, v in raw.items() if k in known}
        data.setdefault("id", slugify(str(raw.get("name") or "char"), "char"))
        data.setdefault("name", data["id"])
        data.setdefault("appearance", "")
        return cls(**data)


@dataclass
class LocationSpec:
    id: str
    name: str
    description: str
    time_of_day: str = "dusk"
    key_art_prompt: str = ""
    media_id: str | None = None
    server_path: str | None = None
    local_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "LocationSpec":
        known = set(cls.__dataclass_fields__)
        data = {k: v for k, v in raw.items() if k in known}
        data.setdefault("id", slugify(str(raw.get("name") or "loc"), "loc"))
        data.setdefault("name", data["id"])
        data.setdefault("description", "")
        return cls(**data)


@dataclass
class Bible:
    story_id: str
    look: str
    palette: str
    lighting_notes: str = ""
    characters: list[CharacterSpec] = field(default_factory=list)
    locations: list[LocationSpec] = field(default_factory=list)
    look_master_media_id: str | None = None
    look_master_server_path: str | None = None
    look_master_local_path: str | None = None
    flow_project_id: str | None = None
    flow_project_name: str | None = None

    def character_by_id_or_name(self, key: str) -> CharacterSpec | None:
        k = (key or "").strip().lower()
        for ch in self.characters:
            if ch.id.lower() == k or ch.name.lower() == k:
                return ch
        return None

    def location_by_id_or_name(self, key: str) -> LocationSpec | None:
        k = (key or "").strip().lower()
        for loc in self.locations:
            if loc.id.lower() == k or loc.name.lower() == k:
                return loc
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "story_id": self.story_id,
            "look": self.look,
            "palette": self.palette,
            "lighting_notes": self.lighting_notes,
            "characters": [c.to_dict() for c in self.characters],
            "locations": [l.to_dict() for l in self.locations],
            "look_master_media_id": self.look_master_media_id,
            "look_master_server_path": self.look_master_server_path,
            "look_master_local_path": self.look_master_local_path,
            "flow_project_id": self.flow_project_id,
            "flow_project_name": self.flow_project_name,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Bible":
        return cls(
            story_id=str(raw.get("story_id") or "story"),
            look=str(raw.get("look") or ""),
            palette=str(raw.get("palette") or ""),
            lighting_notes=str(raw.get("lighting_notes") or ""),
            characters=[CharacterSpec.from_dict(c) for c in (raw.get("characters") or []) if isinstance(c, dict)],
            locations=[LocationSpec.from_dict(l) for l in (raw.get("locations") or []) if isinstance(l, dict)],
            look_master_media_id=raw.get("look_master_media_id"),
            look_master_server_path=raw.get("look_master_server_path"),
            look_master_local_path=raw.get("look_master_local_path"),
            flow_project_id=raw.get("flow_project_id"),
            flow_project_name=raw.get("flow_project_name"),
        )


@dataclass
class DialogueLine:
    speaker: str
    text: str
    style: str = ""
    audio_path: str | None = None
    duration_s: float = 0.0
    voice_engine: str = ""
    vo: bool = False
    start_offset_s: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "DialogueLine":
        off_raw = raw.get("start_offset_s")
        start_offset = float(off_raw) if off_raw is not None else None
        return cls(
            speaker=str(raw.get("speaker") or "").strip(),
            text=str(raw.get("text") or "").strip(),
            style=str(raw.get("style") or raw.get("emotion") or "").strip(),
            audio_path=raw.get("audio_path"),
            duration_s=float(raw.get("duration_s") or 0.0),
            voice_engine=str(raw.get("voice_engine") or ""),
            vo=bool(raw.get("vo", False)),
            start_offset_s=start_offset,
        )


@dataclass
class Shot:
    id: str
    scene: int
    order: int
    duration_s: float = 4.5
    size: str = "WS"
    angle: str = "eye_level"
    lens_mm: int = 35
    camera_move: str = "static"
    characters: list[str] = field(default_factory=list)
    location: str = ""
    time_of_day: str = "dusk"
    lighting: str = ""
    emotion: str = ""
    dialogue: list[DialogueLine] = field(default_factory=list)
    keep_native_audio: bool = True
    native_dialogue: bool = False
    hero: bool = False
    cadence: str = "twos"
    transition_in: str = "cut"
    trim_head_s: float = 0.0
    keyframe_prompt: str = ""
    end_keyframe_prompt: str | None = None
    motion_prompt: str = ""
    music_cue: str = ""
    setup_group: str = ""
    props: list[str] = field(default_factory=list)

    def normalize(self) -> "Shot":
        self.size = self.size.upper() if self.size and self.size.upper() in SHOT_SIZES else "WS"
        self.cadence = self.cadence if self.cadence in CADENCES else ("ones" if "static" not in self.camera_move.lower() else "twos")
        self.transition_in = self.transition_in if self.transition_in in TRANSITIONS else "cut"
        self.duration_s = max(1.5, min(15.0, float(self.duration_s or 4.5)))
        self.trim_head_s = max(0.0, min(2.0, float(self.trim_head_s or 0.0)))
        self.lens_mm = max(16, min(200, int(self.lens_mm or 35)))
        # Keep max 2 characters per frame per film-language rule.
        self.characters = [str(c).strip() for c in self.characters if str(c).strip()][:2]
        seen_props: set[str] = set()
        norm_props: list[str] = []
        for p in self.props:
            ps = str(p).strip()
            pk = ps.lower()
            if ps and pk not in seen_props:
                seen_props.add(pk)
                norm_props.append(ps)
        self.props = norm_props[:8]
        return self

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["dialogue"] = [dl.to_dict() for dl in self.dialogue]
        return d

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Shot":
        dl_raw = raw.get("dialogue") or []
        dialogue = [DialogueLine.from_dict(x) for x in dl_raw if isinstance(x, dict) and str(x.get("text") or "").strip()]
        shot = cls(
            id=str(raw.get("id") or f"s{int(raw.get('scene') or 1):02d}_{int(raw.get('order') or 1):02d}"),
            scene=max(1, int(raw.get("scene") or 1)),
            order=max(1, int(raw.get("order") or 1)),
            duration_s=float(raw.get("duration_s") or raw.get("duration") or 4.5),
            size=str(raw.get("size") or "WS"),
            angle=str(raw.get("angle") or "eye_level"),
            lens_mm=int(raw.get("lens_mm") or 35),
            camera_move=str(raw.get("camera_move") or "static"),
            characters=[str(c) for c in (raw.get("characters") or [])],
            location=str(raw.get("location") or ""),
            time_of_day=str(raw.get("time_of_day") or "dusk"),
            lighting=str(raw.get("lighting") or ""),
            emotion=str(raw.get("emotion") or ""),
            dialogue=dialogue,
            keep_native_audio=bool(raw.get("keep_native_audio", True)),
            native_dialogue=bool(raw.get("native_dialogue", False)),
            hero=bool(raw.get("hero", False)),
            cadence=str(raw.get("cadence") or "twos"),
            transition_in=str(raw.get("transition_in") or "cut"),
            trim_head_s=float(raw.get("trim_head_s") or 0.0),
            keyframe_prompt=str(raw.get("keyframe_prompt") or ""),
            end_keyframe_prompt=(str(raw["end_keyframe_prompt"]).strip() or None) if raw.get("end_keyframe_prompt") else None,
            motion_prompt=str(raw.get("motion_prompt") or ""),
            music_cue=str(raw.get("music_cue") or ""),
            setup_group=str(raw.get("setup_group") or ""),
            props=[str(p).strip() for p in (raw.get("props") or []) if str(p).strip()][:8],
        )
        return shot.normalize()


@dataclass
class ShotPlan:
    title: str
    language: str
    shots: list[Shot] = field(default_factory=list)
    scene_music_cues: dict[str, str] = field(default_factory=dict)
    setup_props: dict[str, list[str]] = field(default_factory=dict)

    def props_for_shot(self, shot: Shot) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        sources: list[str] = []
        if shot.setup_group and shot.setup_group in self.setup_props:
            sources.extend(self.setup_props.get(shot.setup_group) or [])
        sources.extend(shot.props or [])
        for p in sources:
            ps = str(p).strip()
            pk = ps.lower()
            if ps and pk not in seen:
                seen.add(pk)
                out.append(ps)
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "language": self.language,
            "scene_music_cues": self.scene_music_cues,
            "setup_props": {
                str(k): [str(p).strip() for p in (v or []) if str(p).strip()][:8]
                for k, v in (self.setup_props or {}).items()
                if str(k).strip()
            },
            "shots": [s.to_dict() for s in self.shots],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "ShotPlan":
        raw_sp = raw.get("setup_props") or {}
        setup_props: dict[str, list[str]] = {}
        if isinstance(raw_sp, dict):
            for k, v in raw_sp.items():
                gk = str(k).strip()
                if gk and isinstance(v, list):
                    setup_props[gk] = [str(p).strip() for p in v if str(p).strip()][:8]
        return cls(
            title=str(raw.get("title") or ""),
            language=str(raw.get("language") or "zh"),
            scene_music_cues={str(k): str(v) for k, v in (raw.get("scene_music_cues") or {}).items()},
            setup_props=setup_props,
            shots=[Shot.from_dict(s) for s in (raw.get("shots") or []) if isinstance(s, dict)],
        )


def validate_manifest(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize an input project/manifest JSON dictionary."""
    if not isinstance(raw, dict):
        raise ValueError("Manifest root must be a JSON object")
    if int(raw.get("version") or 1) != 1:
        raise ValueError("Manifest version must be 1")
    renderer = str(raw.get("renderer") or "gflow_anime")
    if renderer != "gflow_anime":
        raise ValueError(f"Expected renderer='gflow_anime', got {renderer!r}")
    scenes = raw.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        raise ValueError("Manifest must contain a non-empty 'scenes' list")

    anime = dict(raw.get("anime") or {})
    fmt = str(anime.get("format") or "episode").lower()
    if fmt not in FORMATS:
        raise ValueError(f"Invalid anime.format: {fmt!r}")
    orientation = str(anime.get("orientation") or "").lower()
    if not orientation:
        w0 = int(raw.get("width") or 1920)
        h0 = int(raw.get("height") or 1080)
        orientation = "portrait" if h0 > w0 else "landscape"
    if orientation not in ORIENTATIONS:
        raise ValueError(f"Invalid anime.orientation: {orientation!r}")
    runner = str(anime.get("runner") or "local").lower()
    if runner not in RUNNERS:
        raise ValueError(f"Invalid anime.runner: {runner!r}")

    if orientation == "portrait":
        width, height, aspect = 1080, 1920, "9:16"
    else:
        width, height, aspect = 1920, 1080, "16:9"

    title = str(raw.get("title") or raw.get("episode_title") or "Untitled Anime").strip()
    story_id = str(anime.get("story_id") or slugify(title, "anime-story")).strip()
    anime["story_id"] = story_id
    anime["format"] = fmt
    anime["orientation"] = orientation
    anime["runner"] = runner
    anime["aspect"] = aspect
    anime.setdefault("bible_key", f"anime/{story_id}/bible.json")
    anime.setdefault("look", "")
    budget = BudgetConfig.from_dict(anime.get("budget"))
    anime["budget"] = asdict(budget)
    audio = dict(anime.get("audio") or {})
    audio.setdefault("tts", "local_indextts")
    audio.setdefault("music", "lyria")
    anime["audio"] = audio
    anime["preset"] = str(anime.get("preset") or "custom").strip() or "custom"
    pp = anime.get("product_placement")
    anime["product_placement"] = pp if isinstance(pp, dict) else None
    characters = anime.get("characters") or []
    if not isinstance(characters, list):
        raise ValueError("anime.characters must be a list")
    anime["characters"] = characters

    return {
        "version": 1,
        "renderer": "gflow_anime",
        "language": str(raw.get("language") or "zh"),
        "title": title,
        "episode_number": max(1, int(raw.get("episode_number") or 1)),
        "episode_title": str(raw.get("episode_title") or title).strip(),
        "width": width,
        "height": height,
        "fps": 24,
        "aspect": aspect,
        "anime": anime,
        "scenes": scenes,
    }


def load_manifest(path: Path | str) -> dict[str, Any]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return validate_manifest(raw)


def apply_dialogue_timing_and_splits(
    shots: list[Shot],
    *,
    lead_s: float = 0.25,
    tail_s: float = 0.50,
    max_duration_s: float = 8.0,
) -> list[Shot]:
    """Set each dialogue shot's duration from measured voice audio and split if over ``max_duration_s``."""
    out: list[Shot] = []
    for shot in shots:
        if not shot.dialogue:
            out.append(shot)
            continue
        # Ensure all lines have positive duration if audio was synthesized.
        measured = [dl for dl in shot.dialogue if dl.duration_s > 0]
        if not measured:
            out.append(shot)
            continue
        total_voice = sum(dl.duration_s for dl in shot.dialogue) + 0.18 * max(0, len(shot.dialogue) - 1)
        needed = total_voice + lead_s + tail_s
        limit = 10.0 if (shot.hero and shot.end_keyframe_prompt) else (15.0 if shot.hero else max_duration_s)
        if needed <= limit or len(shot.dialogue) == 1:
            shot.duration_s = round(max(shot.duration_s, min(limit, needed)), 2)
            out.append(shot)
            continue
        # Split shot across dialogue groups (reverse angle) so each clip fits model duration limits.
        groups: list[list[DialogueLine]] = []
        current: list[DialogueLine] = []
        cur_sum = 0.0
        for dl in shot.dialogue:
            add = dl.duration_s + (0.18 if current else 0.0)
            if current and (cur_sum + add + lead_s + tail_s > limit):
                groups.append(current)
                current = [dl]
                cur_sum = dl.duration_s
            else:
                current.append(dl)
                cur_sum += add
        if current:
            groups.append(current)
        for idx, grp in enumerate(groups):
            grp_voice = sum(d.duration_s for d in grp) + 0.18 * max(0, len(grp) - 1)
            part_dur = round(max(3.0, min(limit, grp_voice + lead_s + tail_s)), 2)
            angle = shot.angle if idx % 2 == 0 else "reverse_over_shoulder"
            part = Shot(
                id=shot.id if idx == 0 else f"{shot.id}_b{idx + 1}",
                scene=shot.scene,
                order=shot.order,
                duration_s=part_dur,
                size=shot.size if idx == 0 else ("MCU" if shot.size in ("WS", "FS", "MS") else "CU"),
                angle=angle,
                lens_mm=shot.lens_mm,
                camera_move=shot.camera_move if idx == 0 else "static",
                characters=list(shot.characters),
                location=shot.location,
                time_of_day=shot.time_of_day,
                lighting=shot.lighting,
                emotion=shot.emotion,
                dialogue=grp,
                keep_native_audio=shot.keep_native_audio,
                hero=shot.hero if idx == 0 else False,
                cadence=shot.cadence if idx == 0 else "twos",
                transition_in=shot.transition_in if idx == 0 else "cut",
                trim_head_s=shot.trim_head_s,
                keyframe_prompt=(
                    shot.keyframe_prompt
                    if idx == 0
                    else f"Reverse angle of the same moment: {shot.keyframe_prompt}"
                ),
                end_keyframe_prompt=shot.end_keyframe_prompt if idx == 0 else None,
                motion_prompt=shot.motion_prompt,
                music_cue=shot.music_cue,
                setup_group=shot.setup_group or shot.id,
                props=list(shot.props),
            ).normalize()
            out.append(part)
    # Re-number order cleanly inside each scene.
    counters: dict[int, int] = {}
    for s in out:
        counters[s.scene] = counters.get(s.scene, 0) + 1
        s.order = counters[s.scene]
    return out


def enforce_hero_ratio(shots: list[Shot], hero_ratio: float) -> list[Shot]:
    """Ensure hero shots do not exceed ceil(len(shots) * hero_ratio) (minimum 1 if any requested and ratio > 0)."""
    heroes = [s for s in shots if s.hero]
    if not heroes:
        return shots
    if hero_ratio <= 0:
        for s in heroes:
            s.hero = False
        return shots
    cap = max(1, math.floor(len(shots) * hero_ratio + 0.5))
    if len(heroes) > cap:
        # Keep those with end_keyframe_prompt first, then later emotional peaks.
        ranked = sorted(
            heroes,
            key=lambda s: (1 if s.end_keyframe_prompt else 0, s.scene, s.order),
            reverse=True,
        )
        keep = {s.id for s in ranked[:cap]}
        for s in heroes:
            if s.id not in keep:
                s.hero = False
    return shots
