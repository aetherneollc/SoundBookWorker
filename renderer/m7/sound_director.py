#!/usr/bin/env python3
"""Six-bus cinematic sound plans with real CC0 beds and procedural fallbacks.

Buses are ``dialogue``, ``foley``, ``ambience``, ``sfx``, ``music``, and
``room_tone``. Kenney sci-fi clips are used when the file exists. Anything
missing is synthesized through ``renderer.sound_events`` so a plan never
fails closed on a absent WAV.
"""
from __future__ import annotations

import json
import math
import tempfile
import wave
from pathlib import Path
from typing import Any, Iterable, Mapping

from renderer.sound_events import FOLEY_VOLUME, MUSIC_STATES, SAMPLE_RATE, SoundEvent

ROOT = Path(__file__).resolve().parents[2]
KENNEY_AUDIO = ROOT / "assets" / "normalized" / "kenney_scifi_sounds" / "Audio"
BUSES = ("dialogue", "foley", "ambience", "sfx", "music", "room_tone")
SIDECHAIN_FILTER = "sidechaincompress=threshold=0.03:ratio=8:attack=80:release=300:makeup=1"
DUCK_FLOOR = 0.28
DUCK_ATTACK_S = 0.08
DUCK_RELEASE_S = 0.32

SCENE_ALIASES = {
    "observation_bay": "anomaly_bay",
    "bay": "anomaly_bay",
    "medlab": "med_lab",
    "medical": "med_lab",
    "command": "command_deck",
    "bridge": "command_deck",
    "hall": "corridor",
}

# delay_ms is the first reflection. decay is the wet amount, not a RT60.
ROOM_PROFILES: dict[str, dict[str, Any]] = {
    "corridor": {
        "scene_type": "corridor",
        "label": "tight metallic reflection",
        "delay_ms": (28, 46),
        "reverb_decay": 0.22,
        "reverb_mix": 0.18,
        "hf_damping": 0.35,
        "eq_low_shelf_db": 1.5,
        "eq_high_shelf_db": 2.4,
        "ffmpeg": "aecho=0.8:0.88:28|46:0.30|0.16,equalizer=f=4200:t=q:w=1:g=2.4",
    },
    "med_lab": {
        "scene_type": "med_lab",
        "label": "crisp small clinical room",
        "delay_ms": (16, 28),
        "reverb_decay": 0.12,
        "reverb_mix": 0.08,
        "hf_damping": 0.62,
        "eq_low_shelf_db": -2.0,
        "eq_high_shelf_db": 1.4,
        "ffmpeg": "aecho=0.8:0.9:16|28:0.16|0.08,equalizer=f=240:t=q:w=1:g=-2,equalizer=f=3500:t=q:w=1:g=1.4",
    },
    "command_deck": {
        "scene_type": "command_deck",
        "label": "larger hall tail",
        "delay_ms": (55, 92),
        "reverb_decay": 0.42,
        "reverb_mix": 0.28,
        "hf_damping": 0.48,
        "eq_low_shelf_db": 1.0,
        "eq_high_shelf_db": -0.8,
        "ffmpeg": "aecho=0.8:0.86:55|92:0.42|0.24,equalizer=f=180:t=q:w=1:g=1.2",
    },
    "anomaly_bay": {
        "scene_type": "anomaly_bay",
        "label": "deep industrial chamber",
        "delay_ms": (78, 126, 184),
        "reverb_decay": 0.58,
        "reverb_mix": 0.34,
        "hf_damping": 0.7,
        "eq_low_shelf_db": 3.2,
        "eq_high_shelf_db": -1.6,
        "ffmpeg": "aecho=0.78:0.84:78|126|184:0.48|0.32|0.18,equalizer=f=120:t=q:w=1:g=3",
    },
}

# Real CC0 filenames. Empty lists fall straight through to procedural synthesis.
ROLE_FILES: dict[str, list[str]] = {
    "door_open": ["doorOpen_000.ogg", "doorOpen_001.ogg", "doorOpen_002.ogg"],
    "door_close": ["doorClose_000.ogg", "doorClose_001.ogg", "doorClose_002.ogg"],
    "place": ["impactMetal_000.ogg", "impactMetal_001.ogg", "impactMetal_002.ogg"],
    "insert": ["impactMetal_003.ogg", "impactMetal_004.ogg", "impactMetal_000.ogg"],
    "energy": ["forceField_000.ogg", "forceField_001.ogg", "forceField_002.ogg"],
    "ambience_corridor": ["spaceEngineLow_000.ogg", "spaceEngineSmall_000.ogg"],
    "ambience_med_lab": ["computerNoise_000.ogg", "computerNoise_001.ogg"],
    "ambience_command_deck": ["spaceEngine_000.ogg", "spaceEngineLarge_000.ogg"],
    "ambience_anomaly_bay": ["spaceEngineLarge_000.ogg", "spaceEngineLow_002.ogg"],
    "room_corridor": ["spaceEngineSmall_001.ogg", "spaceEngineLow_001.ogg"],
    "room_med_lab": ["computerNoise_002.ogg", "computerNoise_003.ogg"],
    "room_command_deck": ["spaceEngine_001.ogg", "spaceEngine_002.ogg"],
    "room_anomaly_bay": ["spaceEngineLarge_001.ogg", "engineCircular_000.ogg"],
    "footstep_heavy": [],
    "footstep_light": [],
    "pickup": [],
    "click": [],
    "beep": [],
    "alarm": [],
}
ROLE_FALLBACK = {
    "door_open": "door_open_hiss",
    "door_close": "door_close_thud",
    "place": "metal_clang",
    "insert": "module_install",
    "pickup": "module_detach",
    "click": "console_beep",
    "beep": "console_beep",
    "alarm": "alarm_klaxon",
    "energy": "console_error",
    "footstep_heavy": "footstep_heavy",
    "footstep_light": "footstep_light",
    "ambience_corridor": "wind_gust",
    "ambience_med_lab": "wind_gust",
    "ambience_command_deck": "wind_gust",
    "ambience_anomaly_bay": "storm_thunder",
    "room_corridor": "wind_gust",
    "room_med_lab": "wind_gust",
    "room_command_deck": "wind_gust",
    "room_anomaly_bay": "storm_thunder",
}
ACTION_ROLE = {
    "pickup": "pickup",
    "pick_up": "pickup",
    "grab": "pickup",
    "handoff": "pickup",
    "transfer_contact": "pickup",
    "place": "place",
    "put": "place",
    "drop": "place",
    "insert": "insert",
    "install": "insert",
    "install_into_socket": "insert",
    "module_install": "insert",
    "module_lock": "insert",
    "lock": "insert",
    "locked": "insert",
    "click": "click",
    "press": "click",
    "press_button": "click",
    "beep": "beep",
    "device_beep": "beep",
    "console_beep": "beep",
    "device_online": "beep",
    "online": "beep",
    "door_open": "door_open",
    "door_close": "door_close",
}
FOLEY_ROLES = frozenset({"pickup", "place", "insert", "click", "beep", "footstep_heavy", "footstep_light"})
PHASE_CONTACT = {
    "transfer_contact": "pickup",
    "insert_socket": "insert",
}


def room_profile(scene_type: str) -> dict[str, Any]:
    """Acoustic description for a set. Unknown rooms get a short dry default."""
    key = SCENE_ALIASES.get(str(scene_type or "").strip().lower(), str(scene_type or "").strip().lower())
    if key in ROOM_PROFILES:
        return dict(ROOM_PROFILES[key])
    return {
        "scene_type": key or "neutral",
        "label": "small treated room",
        "delay_ms": (20, 34),
        "reverb_decay": 0.16,
        "reverb_mix": 0.1,
        "hf_damping": 0.5,
        "eq_low_shelf_db": 0.0,
        "eq_high_shelf_db": 0.6,
        "ffmpeg": "aecho=0.8:0.9:20|34:0.18|0.1",
    }


def distance_gain(
    distance_m: float,
    *,
    ref_m: float = 1.2,
    rolloff: float = 1.15,
    min_gain: float = 0.05,
) -> float:
    """Inverse-distance gain. Sources inside ``ref_m`` stay at unity."""
    distance = max(0.0, float(distance_m))
    gain = (ref_m / max(ref_m, distance)) ** rolloff
    return round(max(min_gain, min(1.0, gain)), 4)


def _smoothstep(value: float) -> float:
    u = max(0.0, min(1.0, value))
    return u * u * (3.0 - 2.0 * u)


def _duck_weight(time_s: float, start: float, end: float, attack: float, release: float) -> float:
    """1 while dialogue should hold the music down, with ramps on both edges."""
    ramp_in = start - attack
    ramp_out = end + release
    if time_s <= ramp_in or time_s >= ramp_out:
        return 0.0
    if time_s < start:
        return _smoothstep((time_s - ramp_in) / max(attack, 1e-4))
    if time_s <= end:
        return 1.0
    return 1.0 - _smoothstep((time_s - end) / max(release, 1e-4))


def build_music_duck_envelope(
    duration_s: float,
    windows: Iterable[Any],
    *,
    floor: float = DUCK_FLOOR,
    attack_s: float = DUCK_ATTACK_S,
    release_s: float = DUCK_RELEASE_S,
) -> list[dict[str, float]]:
    """Music-bus gain automation. Dialogue onset is already at ``floor``."""
    spans = [_as_window(item) for item in windows]
    spans = [span for span in spans if span is not None and span[1] > span[0]]
    duration = max(0.05, float(duration_s))
    step = 0.02 if duration <= 30.0 else 0.05
    times = {0.0, round(duration, 4)}
    cursor = 0.0
    while cursor < duration:
        times.add(round(cursor, 4))
        cursor += step
    for start, end in spans:
        for mark in (start - attack_s, start, end, end + release_s):
            if 0.0 <= mark <= duration:
                times.add(round(mark, 4))
    envelope: list[dict[str, float]] = []
    for time_s in sorted(times):
        weight = 0.0
        for start, end in spans:
            weight = max(weight, _duck_weight(time_s, start, end, attack_s, release_s))
        gain = 1.0 - (1.0 - floor) * weight
        envelope.append({"time_s": round(time_s, 4), "gain": round(gain, 4)})
    return envelope


def envelope_gain_at(envelope: Iterable[Mapping[str, Any]], time_s: float) -> float:
    points = list(envelope)
    if not points:
        return 1.0
    if time_s <= float(points[0]["time_s"]):
        return float(points[0]["gain"])
    if time_s >= float(points[-1]["time_s"]):
        return float(points[-1]["gain"])
    for prev, nxt in zip(points, points[1:]):
        t0 = float(prev["time_s"])
        t1 = float(nxt["time_s"])
        if t0 <= time_s <= t1:
            span = t1 - t0
            if span <= 1e-9:
                return float(nxt["gain"])
            mix = (time_s - t0) / span
            return float(prev["gain"]) + (float(nxt["gain"]) - float(prev["gain"])) * mix
    return float(points[-1]["gain"])


def _as_window(item: Any) -> tuple[float, float] | None:
    if isinstance(item, (list, tuple)) and len(item) >= 2:
        return float(item[0]), float(item[1])
    if isinstance(item, Mapping):
        if "start_s" in item or "end_s" in item:
            return float(item.get("start_s", 0.0)), float(item.get("end_s", item.get("start_s", 0.0)))
        if "start_ms" in item or "end_ms" in item:
            return float(item.get("start_ms", 0.0)) / 1000.0, float(item.get("end_ms", 0.0)) / 1000.0
        if "from" in item or "to" in item or "from_frame" in item:
            fps = max(1.0, float(item.get("fps", 24)))
            start = item.get("from_frame", item.get("from", 0))
            end = item.get("to_frame", item.get("to", start))
            return float(start) / fps, float(end) / fps
    return None


def _load_json(payload: Any) -> Any:
    if isinstance(payload, (str, Path)):
        path = Path(payload)
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
        return json.loads(str(payload))
    return payload


def _vec3(value: Any) -> tuple[float, float, float] | None:
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        try:
            return float(value[0]), float(value[1]), float(value[2])
        except (TypeError, ValueError):
            return None
    return None


def _distance(a: tuple[float, float, float] | None, b: tuple[float, float, float] | None) -> float | None:
    if a is None or b is None:
        return None
    return math.sqrt(sum((a[index] - b[index]) ** 2 for index in range(3)))


def _frame_number(frame: Mapping[str, Any], index: int) -> int:
    if "frame" in frame:
        return int(frame["frame"])
    return index


def _camera_position(frame: Mapping[str, Any]) -> tuple[float, float, float] | None:
    camera = frame.get("camera")
    if isinstance(camera, Mapping):
        return _vec3(camera.get("position", camera.get("pos")))
    return _vec3(frame.get("camera_position"))


def _actor_map(frame: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    actors = frame.get("actors")
    if isinstance(actors, Mapping) and actors:
        return {str(key): value for key, value in actors.items() if isinstance(value, Mapping)}
    if any(key in frame for key in ("foot_contact", "left_foot", "right_foot", "walk_phase", "contact")):
        return {"subject": frame}
    return {}


def _explicit_contacts(actor: Mapping[str, Any], *, contact_y: float) -> dict[str, bool] | None:
    contact = actor.get("foot_contact")
    if isinstance(contact, Mapping) and ("left" in contact or "right" in contact):
        return {"left": bool(contact.get("left")), "right": bool(contact.get("right"))}
    left = _vec3(actor.get("left_foot"))
    right = _vec3(actor.get("right_foot"))
    if left is not None and right is not None:
        return {"left": left[1] <= contact_y, "right": right[1] <= contact_y}
    return None


def _numeric_phase(actor: Mapping[str, Any]) -> float | None:
    for key in ("walk_phase", "gait_phase", "loco_phase"):
        if actor.get(key) is None:
            continue
        try:
            return float(actor[key]) % 1.0
        except (TypeError, ValueError):
            return None
    return None


def _named_foot(actor: Mapping[str, Any]) -> str:
    named = str(actor.get("walk_contact") or actor.get("phase") or "").strip().lower()
    if named in {"left", "left_contact", "l"}:
        return "left"
    if named in {"right", "right_contact", "r"}:
        return "right"
    return ""


def _foot_position(actor: Mapping[str, Any], foot: str) -> tuple[float, float, float] | None:
    direct = _vec3(actor.get(f"{foot}_foot"))
    if direct is not None:
        return direct
    return _vec3(actor.get("position", actor.get("world_pos")))


def _foot_kind(actor: Mapping[str, Any]) -> str:
    hint = str(actor.get("footstep") or actor.get("weight") or actor.get("anim_state") or "").lower()
    if hint in {"light", "sneak", "crouch", "footstep_light"}:
        return "footstep_light"
    return "footstep_heavy"


def extract_footstep_events(
    telemetry_json: Any,
    *,
    fps: int | None = None,
    contact_y: float = 0.04,
) -> list[dict[str, Any]]:
    """Left/right foot plants from contact rising edges or walk-phase crossings.

    A foot that is already down on the first sample does not count. When the
    stream only has a single ``contact`` flag, plants alternate left, then right.
    """
    payload = _load_json(telemetry_json)
    if isinstance(payload, Mapping) and isinstance(payload.get("frames"), list):
        frames = payload["frames"]
        rate = int(fps or payload.get("fps") or 24)
    elif isinstance(payload, list):
        frames = payload
        rate = int(fps or 24)
    else:
        frames = []
        rate = int(fps or 24)
    rate = max(1, rate)
    previous_contacts: dict[str, dict[str, bool]] = {}
    previous_phase: dict[str, Any] = {}
    alternate: dict[str, str] = {}
    events: list[dict[str, Any]] = []

    for index, raw in enumerate(frames):
        if not isinstance(raw, Mapping):
            continue
        frame_index = _frame_number(raw, index)
        camera = _camera_position(raw)
        for actor_id in sorted(_actor_map(raw)):
            actor = _actor_map(raw)[actor_id]
            contacts = _explicit_contacts(actor, contact_y=contact_y)
            if contacts is not None:
                prior = previous_contacts.get(actor_id, {"left": False, "right": False})
                # The first sample establishes the floor. Only a later rising edge is a plant.
                if actor_id in previous_contacts:
                    for foot in ("left", "right"):
                        if contacts[foot] and not prior[foot]:
                            events.append(
                                _foot_event(actor_id, foot, frame_index, rate, actor, camera)
                            )
                previous_contacts[actor_id] = contacts
                continue
            named = _named_foot(actor)
            if named:
                prior_named = previous_phase.get(f"{actor_id}:named")
                if prior_named != named:
                    events.append(_foot_event(actor_id, named, frame_index, rate, actor, camera))
                previous_phase[f"{actor_id}:named"] = named
                continue
            phase = _numeric_phase(actor)
            if phase is not None and actor_id in previous_phase:
                before = previous_phase[actor_id]
                foot = _phase_crossing(float(before), phase)
                if foot:
                    events.append(_foot_event(actor_id, foot, frame_index, rate, actor, camera))
            if phase is not None:
                previous_phase[actor_id] = phase
                continue
            generic = actor.get("contact", actor.get("foot_down"))
            if isinstance(generic, bool):
                prior_flag = previous_contacts.get(actor_id, {}).get("generic", False)
                if actor_id in previous_contacts and generic and not prior_flag:
                    foot = alternate.get(actor_id, "left")
                    alternate[actor_id] = "right" if foot == "left" else "left"
                    events.append(_foot_event(actor_id, foot, frame_index, rate, actor, camera))
                previous_contacts[actor_id] = {"generic": generic}
    events.sort(key=lambda item: (item["frame"], item["actor"], 0 if item["foot"] == "left" else 1))
    return events


def _phase_crossing(before: float, after: float) -> str:
    """Forward gait: left plant as phase wraps through 0, right plant through 0.5."""
    if after < before and before > 0.75 and after < 0.25:
        return "left"
    if before < 0.5 <= after:
        return "right"
    return ""


def _foot_event(
    actor_id: str,
    foot: str,
    frame_index: int,
    fps: int,
    actor: Mapping[str, Any],
    camera: tuple[float, float, float] | None,
) -> dict[str, Any]:
    kind = _foot_kind(actor)
    position = _foot_position(actor, foot)
    distance = _distance(camera, position)
    gain = 1.0 if distance is None else distance_gain(distance)
    return {
        "frame": int(frame_index),
        "time_s": round(frame_index / fps, 6),
        "start_ms": int(round(frame_index * 1000 / fps)),
        "actor": actor_id,
        "foot": foot,
        "kind": kind,
        "role": kind,
        "bus": "foley",
        "position": list(position) if position is not None else None,
        "distance_m": None if distance is None else round(distance, 4),
        "distance_gain": gain,
        "volume": round(FOLEY_VOLUME.get(kind, 0.5) * gain, 3),
    }


def extract_interaction_events(interaction_audit: Any, *, fps: int = 24) -> list[dict[str, Any]]:
    """Pickup, place, insert, click, and beep hits aligned to contact frames."""
    payload = _load_json(interaction_audit)
    if not isinstance(payload, Mapping):
        return []
    rate = max(1, int(payload.get("fps") or fps))
    hits: list[dict[str, Any]] = []

    def add(frame: int, action: str, *, prop_id: str = "", position: Any = None) -> None:
        role = ACTION_ROLE.get(str(action).strip().lower())
        if not role:
            return
        pos = _vec3(position)
        hits.append(
            {
                "frame": int(frame),
                "time_s": round(int(frame) / rate, 6),
                "start_ms": int(round(int(frame) * 1000 / rate)),
                "role": role,
                "kind": ROLE_FALLBACK.get(role, role),
                "bus": "foley" if role in FOLEY_ROLES else "sfx",
                "prop_id": prop_id,
                "position": list(pos) if pos is not None else None,
            }
        )

    for cue in payload.get("sound_cues") or []:
        if isinstance(cue, Mapping):
            add(int(cue.get("frame", 0)), str(cue.get("id", cue.get("kind", ""))), prop_id=str(cue.get("prop_id", "")), position=cue.get("pos", cue.get("position")))
    for row in payload.get("device_timeline") or []:
        if isinstance(row, Mapping):
            add(int(row.get("frame", 0)), str(row.get("state", row.get("device_state", ""))), prop_id=str(row.get("prop_id", "")), position=row.get("position"))
    for prop in _prop_rows(payload):
        prop_id = str(prop.get("id", prop.get("prop_id", "")))
        timeline = prop.get("timeline") or prop.get("actions") or []
        if isinstance(timeline, list):
            for item in timeline:
                if not isinstance(item, Mapping):
                    continue
                action = str(item.get("action", item.get("state", "")))
                if "contact_frame" in item:
                    frame = int(item["contact_frame"])
                elif "resolved_contact_frame" in item:
                    frame = int(item["resolved_contact_frame"])
                else:
                    continue
                add(frame, action, prop_id=prop_id, position=item.get("position", item.get("pos")))
    phase_seen: dict[str, str] = {}
    for row in payload.get("frames") or []:
        if not isinstance(row, Mapping):
            continue
        frame = int(row.get("frame", 0))
        props = row.get("props") if isinstance(row.get("props"), Mapping) else {}
        pairs = list(props.items()) if props else [("", row)]
        for prop_id, spec in pairs:
            if not isinstance(spec, Mapping):
                continue
            phase = str(spec.get("interaction_phase", "")).strip().lower()
            role_key = PHASE_CONTACT.get(phase)
            if role_key and phase_seen.get(str(prop_id)) != phase:
                add(frame, role_key, prop_id=str(prop_id), position=spec.get("position"))
            phase_seen[str(prop_id)] = phase
    deduped: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for hit in hits:
        key = (hit["frame"], hit["role"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(hit)
    deduped.sort(key=lambda item: (item["frame"], item["role"], item.get("prop_id", "")))
    return deduped


def _prop_rows(payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    rows: list[Mapping[str, Any]] = []
    props = payload.get("props")
    if isinstance(props, list):
        rows.extend(item for item in props if isinstance(item, Mapping))
    elif isinstance(props, Mapping):
        for key, value in props.items():
            if isinstance(value, Mapping):
                row = dict(value)
                row.setdefault("id", key)
                rows.append(row)
    timeline = payload.get("timeline")
    if isinstance(timeline, list):
        rows.append({"id": str(payload.get("prop_id", "")), "timeline": timeline})
    return rows


def _write_silence(path: Path, seconds: float = 0.06, rate: int = SAMPLE_RATE) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = max(1, int(seconds * rate))
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * count)
    return path


class SoundDirector:
    """Assemble a six-bus plan. Missing library files fall back to synthesis."""

    def __init__(self, output_dir: Path | str | None = None, assets_dir: Path | str | None = None) -> None:
        self.output_dir = Path(output_dir) if output_dir else Path(tempfile.mkdtemp(prefix="m7sfx_"))
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.assets_dir = Path(assets_dir) if assets_dir else KENNEY_AUDIO
        self.events = SoundEvent(self.output_dir)

    def _asset_roots(self) -> list[Path]:
        roots = [self.assets_dir]
        nested = self.assets_dir / "Audio"
        if nested.is_dir():
            roots.append(nested)
        return roots

    def _find_asset(self, name: str) -> Path | None:
        for root in self._asset_roots():
            candidate = root / name
            if candidate.is_file():
                return candidate
        return None

    def resolve_clip(self, role: str, *, frame: int = 0, seed: int = 1) -> dict[str, Any]:
        """Return a real Kenney file when one is on disk, otherwise a procedural WAV."""
        key = str(role).strip().lower()
        names = list(ROLE_FILES.get(key, []))
        if names:
            ordered = names[frame % len(names):] + names[: frame % len(names)]
            for name in ordered:
                found = self._find_asset(name)
                if found is not None:
                    return {
                        "file": str(found),
                        "source": "kenney",
                        "role": key,
                        "kind": ROLE_FALLBACK.get(key, key),
                    }
        fallback = ROLE_FALLBACK.get(key, key if key in FOLEY_VOLUME or key in MUSIC_STATES else "console_beep")
        path = self._synthesize(fallback, seed=seed, frame=frame)
        return {"file": str(path), "source": "procedural", "role": key, "kind": fallback}

    def _synthesize(self, kind: str, *, seed: int, frame: int, duration_s: float | None = None) -> Path:
        try:
            return self.events.synthesize(kind, seed=seed, frame=frame, duration_s=duration_s)
        except Exception:
            safe = "".join(ch if ch.isalnum() or ch in {"_", "-"} else "_" for ch in kind) or "tone"
            return _write_silence(self.output_dir / f"fallback_{safe}_{frame}.wav")

    def design(
        self,
        scene: Mapping[str, Any] | None = None,
        *,
        telemetry: Any = None,
        interaction_audit: Any = None,
        dialogue: Iterable[Any] | None = None,
        music: Any = None,
        duration_s: float | None = None,
        fps: int | None = None,
        seed: int = 1,
    ) -> dict[str, Any]:
        scene_data = dict(scene or {})
        rate = max(1, int(fps or scene_data.get("fps") or 24))
        scene_type = str(scene_data.get("scene_type", scene_data.get("set_id", "corridor")))
        profile = room_profile(scene_type)
        footsteps = extract_footstep_events(telemetry, fps=rate) if telemetry is not None else []
        interactions = extract_interaction_events(interaction_audit, fps=rate) if interaction_audit is not None else []
        windows = _dialogue_windows(dialogue or [], rate)
        span = float(duration_s or scene_data.get("duration_s") or 0.0)
        if span <= 0:
            marks = [window[1] for window in windows]
            marks.extend(event["time_s"] + 0.4 for event in footsteps)
            marks.extend(event["time_s"] + 0.4 for event in interactions)
            span = max(marks) if marks else 2.0
            span = max(1.0, span)
        envelope = build_music_duck_envelope(span, windows)
        buses: dict[str, dict[str, Any]] = {
            name: {"tracks": [], "gain": 1.0} for name in BUSES
        }
        tracks: list[dict[str, Any]] = []

        def place(bus: str, clip: Mapping[str, Any], *, start_ms: int, volume: float, loop: bool, kind: str, **extra: Any) -> None:
            item = {
                "bus": bus,
                "file": str(clip["file"]),
                "source": clip.get("source", "procedural"),
                "start_ms": max(0, int(start_ms)),
                "volume": round(max(0.0, min(4.0, float(volume))), 3),
                "loop": bool(loop),
                "kind": kind,
                "role": clip.get("role", kind),
            }
            item.update(extra)
            if bus in {"foley", "sfx"} and profile.get("ffmpeg"):
                item["fx"] = str(profile["ffmpeg"])
            buses[bus]["tracks"].append(item)
            tracks.append(item)

        for line in dialogue or []:
            if not isinstance(line, Mapping):
                continue
            window = _as_window({**line, "fps": rate})
            if window is None:
                continue
            start_s, end_s = window
            if not line.get("file") and not line.get("src"):
                continue
            place(
                "dialogue",
                {"file": line.get("file") or line.get("src"), "source": "dialogue", "role": "dialogue"},
                start_ms=int(round(start_s * 1000)),
                volume=float(line.get("volume", 1.0)),
                loop=False,
                kind="dialogue",
                duration_s=round(max(0.05, end_s - start_s), 4),
                text=str(line.get("text", "")),
            )

        for event in footsteps:
            clip = self.resolve_clip(event["role"], frame=event["frame"], seed=seed)
            place(
                "foley",
                clip,
                start_ms=event["start_ms"],
                volume=event["volume"],
                loop=False,
                kind=event["kind"],
                foot=event["foot"],
                actor=event["actor"],
                distance_m=event["distance_m"],
                distance_gain=event["distance_gain"],
            )
        for event in interactions:
            clip = self.resolve_clip(event["role"], frame=event["frame"], seed=seed + 17)
            base = FOLEY_VOLUME.get(event["kind"], 0.55)
            place(
                event["bus"],
                clip,
                start_ms=event["start_ms"],
                volume=base,
                loop=False,
                kind=event["kind"],
                prop_id=event.get("prop_id", ""),
            )

        ambience_role = f"ambience_{profile['scene_type']}"
        if ambience_role not in ROLE_FILES:
            ambience_role = "ambience_corridor"
        ambience = self.resolve_clip(ambience_role, frame=0, seed=seed)
        place("ambience", ambience, start_ms=0, volume=0.22, loop=True, kind="ambience")

        room_role = f"room_{profile['scene_type']}"
        if room_role not in ROLE_FILES:
            room_role = "room_corridor"
        room = self.resolve_clip(room_role, frame=1, seed=seed)
        place("room_tone", room, start_ms=0, volume=0.1, loop=True, kind="room_tone")

        music_spec = _music_spec(music, span)
        if music_spec is not None:
            if music_spec.get("file"):
                clip = {"file": music_spec["file"], "source": "music", "role": "music"}
            else:
                path = self._synthesize(music_spec["state"], seed=seed + 30, frame=0, duration_s=span)
                clip = {"file": str(path), "source": "procedural", "role": "music"}
            place(
                "music",
                clip,
                start_ms=0,
                volume=float(music_spec["volume"]),
                loop=True,
                kind=music_spec["state"],
                duck=True,
            )

        buses["dialogue"]["eq"] = "highpass=f=90,equalizer=f=220:t=q:w=1:g=-2.5,equalizer=f=3400:t=q:w=1.1:g=3"
        buses["dialogue"]["compression"] = "acompressor=threshold=0.1:ratio=3:attack=8:release=90:makeup=1.4"
        buses["music"]["duck"] = True
        ducked = bool(windows)
        return {
            "version": 1,
            "scene_type": profile["scene_type"],
            "fps": rate,
            "duration_s": round(span, 4),
            "room": profile,
            "buses": buses,
            "tracks": tracks,
            "footsteps": footsteps,
            "interactions": interactions,
            "ducking": {
                "method": "sidechaincompress" if ducked else "none",
                "floor": DUCK_FLOOR,
                "attack_s": DUCK_ATTACK_S,
                "release_s": DUCK_RELEASE_S,
                "windows": [{"start_s": start, "end_s": end} for start, end in windows],
                "envelope": envelope,
                "ffmpeg_sidechain": SIDECHAIN_FILTER,
                "ffmpeg_volume": _volume_duck_expr(windows),
            },
        }


def _dialogue_windows(dialogue: Iterable[Any], fps: int) -> list[tuple[float, float]]:
    windows: list[tuple[float, float]] = []
    for line in dialogue:
        if isinstance(line, Mapping):
            window = _as_window({**line, "fps": fps})
        else:
            window = _as_window(line)
        if window is not None and window[1] > window[0]:
            windows.append(window)
    return windows


def _music_spec(music: Any, duration_s: float) -> dict[str, Any] | None:
    del duration_s
    if music is False:
        return None
    if music is None:
        return {"state": "tension", "volume": 0.42}
    if isinstance(music, str):
        state = music if music in MUSIC_STATES else "tension"
        return {"state": state, "volume": 0.42}
    if isinstance(music, Mapping):
        state = str(music.get("state", "tension"))
        if state not in MUSIC_STATES:
            state = "tension"
        return {
            "state": state,
            "volume": float(music.get("volume", 0.42)),
            "file": music.get("file"),
        }
    return {"state": "tension", "volume": 0.42}


def _volume_duck_expr(windows: list[tuple[float, float]]) -> str:
    if not windows:
        return "volume=1"
    terms = []
    floor_drop = 1.0 - DUCK_FLOOR
    for start, end in windows:
        attack = DUCK_ATTACK_S
        release = DUCK_RELEASE_S
        ramp_in = start - attack
        term = (
            f"clip((t-{ramp_in:.4f})/{attack:.4f}\\,0\\,1)"
            f"*(1-clip((t-{end:.4f})/{release:.4f}\\,0\\,1))"
        )
        terms.append(term)
    inside = terms[0] if len(terms) == 1 else "max(" + "\\,".join(terms) + ")"
    return f"volume='1-{floor_drop:.4f}*({inside})'"
