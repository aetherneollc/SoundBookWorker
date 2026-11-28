#!/usr/bin/env python3
"""Story-motivated, CPU-budget VFX plans for the cinematic equipment runtime.

Particle counts are capped for Godot 4 ``gl_compatibility`` under llvmpipe.
``CPUParticles3D`` budgets live in ``godot3d/player/cinematic/vfx_library.gd``;
this module is the authoritative shot plan those nodes consume. A shot with
no story reason receives no particles.
"""
from __future__ import annotations

import copy
from typing import Any, Iterable, Mapping

ACCENT_NORMAL = "#44C8E2"
ACCENT_ALERT = "#EF4237"
EQUIPMENT_STATES = ("normal", "anomaly", "damaged", "alert")
EFFECT_KINDS = (
    "air_dust",
    "low_fog",
    "contact_sparks",
    "smoke_steam",
    "rain_snow",
    "energy_arc",
    "light_flicker",
    "dynamic_screen",
    "mechanical_motion",
)
PARTICLE_KINDS = ("air_dust", "contact_sparks", "smoke_steam", "rain_snow", "energy_arc")
# Keep these aligned with CinematicVfxLibrary caps in vfx_library.gd.
PARTICLE_CAPS = {
    "air_dust": 16,
    "contact_sparks": 12,
    "smoke_steam": 10,
    "rain_snow": 36,
    "energy_arc": 8,
}
DEFAULT_PARTICLE_AMOUNT = {
    "air_dust": 12,
    "contact_sparks": 8,
    "smoke_steam": 8,
    "rain_snow": 28,
    "energy_arc": 6,
}
GLOBAL_PARTICLE_CAP = 64
GODOT_SCRIPT = "res://player/cinematic/vfx_library.gd"
CLOSE_SHOTS = frozenset(
    {
        "close_up",
        "closeup",
        "extreme_close_up",
        "extreme_closeup",
        "ecu",
        "insert",
        "detail",
    }
)
INTERIOR_SCIFI = frozenset(
    {
        "corridor",
        "med_lab",
        "medlab",
        "command_deck",
        "command",
        "anomaly_bay",
        "observation_bay",
        "bay",
    }
)
EXTERIOR_WEATHER_TOKENS = (
    "urban",
    "historical",
    "ruins",
    "street",
    "exterior",
    "courtyard",
    "ancient_ruins",
)
_STATE_TABLE: dict[str, dict[str, Any]] = {
    "normal": {
        "emissive": ACCENT_NORMAL,
        "emissive_energy": 1.0,
        "animation": "equip_idle",
        "light_flicker": {"enabled": False, "rate_hz": 0.0, "depth": 0.0},
        "sfx": [],
        "screen_mode": "nominal",
        "mechanical": "idle",
    },
    "anomaly": {
        "emissive": ACCENT_NORMAL,
        "emissive_energy": 1.35,
        "animation": "equip_anomaly_pulse",
        "light_flicker": {"enabled": True, "rate_hz": 2.0, "depth": 0.18},
        "sfx": ["energy_arc"],
        "screen_mode": "anomaly",
        "mechanical": "unstable",
    },
    "damaged": {
        "emissive": ACCENT_NORMAL,
        "emissive_energy": 0.42,
        "animation": "equip_damaged_fault",
        "light_flicker": {"enabled": True, "rate_hz": 7.5, "depth": 0.65},
        "sfx": ["contact_sparks", "console_error"],
        "screen_mode": "fault",
        "mechanical": "jammed",
    },
    "alert": {
        "emissive": ACCENT_ALERT,
        "emissive_energy": 1.6,
        "animation": "equip_alert",
        "light_flicker": {"enabled": True, "rate_hz": 9.0, "depth": 0.72},
        "sfx": ["alarm_klaxon", "energy_arc"],
        "screen_mode": "red_alert",
        "mechanical": "alert_cycle",
    },
}


def _clamp_int(value: int, low: int, high: int) -> int:
    return max(low, min(high, int(value)))


def _shot_type(shot: Mapping[str, Any]) -> str:
    return str(shot.get("shot_type", shot.get("type", ""))).strip().lower()


def _normalize_token(value: str) -> str:
    return value.strip().lower().replace("-", "_").replace(" ", "_")


def _tokens(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, str):
        text = value.strip()
        if text:
            found.add(_normalize_token(text))
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            found |= _tokens(item)
    elif isinstance(value, Mapping):
        for key in ("type", "event", "id", "kind", "name"):
            item = value.get(key)
            if isinstance(item, str) and item.strip():
                found.add(_normalize_token(item))
        for key in ("motivate", "vfx", "tags", "events"):
            if key in value and not (key == "vfx" and isinstance(value.get(key), Mapping)):
                found |= _tokens(value.get(key))
        vfx = value.get("vfx")
        if isinstance(vfx, Mapping):
            for key in vfx:
                found.add(_normalize_token(str(key)))
    return {item for item in found if item}


def _requested_amount(shot: Mapping[str, Any], kind: str) -> int | None:
    vfx = shot.get("vfx")
    if isinstance(vfx, Mapping):
        spec = vfx.get(kind)
        if isinstance(spec, Mapping) and spec.get("amount") is not None:
            return int(spec["amount"])
    return None


class EquipmentStateMachine:
    """One equipment family. A transition emits animation, emission, light, and SFX together."""

    def __init__(self, state: str = "normal") -> None:
        self.state = _canonical_state(state)
        self.history: list[dict[str, Any]] = []

    def cue_for(self, state: str, *, frame: int = 0, reason: str = "", previous: str | None = None) -> dict[str, Any]:
        canonical = _canonical_state(state)
        table = copy.deepcopy(_STATE_TABLE[canonical])
        table.update(
            {
                "state": canonical,
                "previous": self.state if previous is None else previous,
                "frame": int(frame),
                "reason": str(reason or ""),
                "emissive_hex": table["emissive"],
            }
        )
        return table

    def transition(self, state: str, *, frame: int = 0, reason: str = "") -> dict[str, Any]:
        """Move to ``state`` and return the full synchronous cue bundle."""
        previous = self.state
        cue = self.cue_for(state, frame=frame, reason=reason, previous=previous)
        self.state = cue["state"]
        self.history.append(copy.deepcopy(cue))
        return cue

    def cue(self) -> dict[str, Any]:
        return self.cue_for(self.state, previous=self.state)


def _canonical_state(state: str) -> str:
    key = str(state or "normal").strip().lower()
    if key not in _STATE_TABLE:
        allowed = ", ".join(EQUIPMENT_STATES)
        raise ValueError(f"unknown equipment state {state!r}; expected one of {allowed}")
    return key


def _collect_motivations(
    shot: Mapping[str, Any],
    scene: Mapping[str, Any],
    story_beats: Iterable[Any] | None,
    equipment_state: str,
) -> set[str]:
    found = _tokens(shot)
    found |= _tokens(scene.get("motivate"))
    found |= _tokens(scene.get("events"))
    for beat in story_beats or []:
        data = beat.to_dict() if hasattr(beat, "to_dict") else beat
        found |= _tokens(data)
    if equipment_state == "anomaly":
        found.update({"anomaly", "energy_arc"})
    elif equipment_state == "damaged":
        found.update({"damaged", "malfunction", "contact_sparks", "fault", "light_flicker"})
    elif equipment_state == "alert":
        found.update({"alert", "energy_arc", "fault", "light_flicker", "red_alert"})
    return found


def _has_any(motivations: set[str], names: Iterable[str]) -> bool:
    return any(name in motivations for name in names)


def _weather_allowed(scene: Mapping[str, Any], motivations: set[str]) -> bool:
    if not _has_any(motivations, ("rain", "snow", "rain_snow", "weather")):
        return False
    scene_type = str(scene.get("scene_type", scene.get("set_id", ""))).strip().lower()
    if scene_type in INTERIOR_SCIFI and not bool(scene.get("exterior")):
        return False
    blob = " ".join(
        str(scene.get(key, ""))
        for key in ("scene_type", "set_id", "genre", "era", "location")
    ).lower()
    exterior = bool(scene.get("exterior")) or any(token in blob for token in EXTERIOR_WEATHER_TOKENS)
    return exterior


def _particle_spec(
    kind: str,
    *,
    enabled: bool,
    motivated: bool,
    amount: int,
    reason: str,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    cap = PARTICLE_CAPS[kind]
    clamped = _clamp_int(amount, 0, cap) if enabled else 0
    spec = {
        "kind": kind,
        "enabled": bool(enabled and clamped > 0 and motivated),
        "amount": clamped if enabled and motivated else 0,
        "cap": cap,
        "motivated": bool(motivated and enabled and clamped > 0),
        "reason": reason,
        "particles": "CPUParticles3D",
    }
    if extra:
        spec.update(dict(extra))
    if not spec["enabled"]:
        spec["amount"] = 0
        spec["motivated"] = False
    return spec


class VfxDirector:
    """Build per-shot VFX plans. Unmotivated shots stay optically quiet."""

    def plan_shot(
        self,
        shot: Mapping[str, Any],
        *,
        scene: Mapping[str, Any] | None = None,
        story_beats: Iterable[Any] | None = None,
        equipment_state: str | None = None,
    ) -> dict[str, Any]:
        scene_data = dict(scene or {})
        shot_data = dict(shot)
        state_name = equipment_state or shot_data.get("equipment_state") or scene_data.get("equipment_state") or "normal"
        state_name = _canonical_state(str(state_name))
        machine = EquipmentStateMachine("normal")
        if state_name == "normal":
            cue = machine.cue_for("normal", previous="normal")
        else:
            cue = machine.transition(
                state_name,
                frame=int(shot_data.get("frame", 0) or 0),
                reason=str(shot_data.get("state_reason", "")),
            )
        motivations = _collect_motivations(shot_data, scene_data, story_beats, state_name)
        shot_kind = _shot_type(shot_data)
        close = shot_kind in CLOSE_SHOTS
        warnings: list[str] = []
        effects: dict[str, Any] = {}

        beam = bool(shot_data.get("key_beam") or shot_data.get("in_key_beam")) or _has_any(
            motivations, ("key_beam", "dust_in_beam")
        )
        dust_requested = _has_any(motivations, ("air_dust", "dust", "dust_in_beam"))
        dust_on = dust_requested and beam and not close
        if dust_requested and not beam:
            warnings.append("air_dust ignored: motes are allowed only inside a key light beam")
        if dust_requested and close:
            warnings.append("air_dust ignored on close coverage")
        dust_amount = _requested_amount(shot_data, "air_dust") or DEFAULT_PARTICLE_AMOUNT["air_dust"]
        if dust_on and dust_amount > PARTICLE_CAPS["air_dust"]:
            warnings.append("air_dust amount clamped to the llvmpipe cap")
        effects["air_dust"] = _particle_spec(
            "air_dust",
            enabled=dust_on,
            motivated=dust_on,
            amount=dust_amount,
            reason="sparse motes inside the key beam" if dust_on else "no key-beam dust motivation",
            extra={
                "in_key_beam_only": True,
                "key_beam": beam,
                "lifetime_s": 2.6,
                "emission": "box",
                "extents_m": [0.12, 0.9, 0.12],
            },
        )

        fog_on = (not close) and (
            _has_any(motivations, ("low_fog", "fog", "atmosphere_fog"))
            or bool(shot_data.get("fog") or scene_data.get("atmosphere_fog"))
        )
        effects["low_fog"] = {
            "kind": "low_fog",
            "enabled": fog_on,
            "motivated": fog_on,
            "amount": 10 if fog_on else 0,
            "cap": 14,
            "density": 0.012 if fog_on else 0.0,
            "particles": "CPUParticles3D",
            "fog_mode": "exponential",
            "reason": "ground and distance haze" if fog_on else "no atmospheric-depth motivation",
        }

        sparks_on = _has_any(
            motivations,
            ("contact_sparks", "module_install", "module_lock", "malfunction", "spark", "damaged"),
        )
        spark_amount = _requested_amount(shot_data, "contact_sparks") or DEFAULT_PARTICLE_AMOUNT["contact_sparks"]
        if sparks_on and spark_amount > PARTICLE_CAPS["contact_sparks"]:
            warnings.append("contact_sparks amount clamped")
        effects["contact_sparks"] = _particle_spec(
            "contact_sparks",
            enabled=sparks_on,
            motivated=sparks_on,
            amount=spark_amount,
            reason="module insertion or fault contact" if sparks_on else "no contact motivation",
            extra={"one_shot": True, "lifetime_s": 0.22, "duration_s": 0.28},
        )

        smoke_on = _has_any(motivations, ("smoke_steam", "smoke", "steam", "vent", "industrial_vent"))
        smoke_amount = _requested_amount(shot_data, "smoke_steam") or DEFAULT_PARTICLE_AMOUNT["smoke_steam"]
        effects["smoke_steam"] = _particle_spec(
            "smoke_steam",
            enabled=smoke_on,
            motivated=smoke_on,
            amount=smoke_amount,
            reason="restrained vent puff" if smoke_on else "no vent motivation",
            extra={"lifetime_s": 1.3},
        )

        weather_on = _weather_allowed(scene_data, motivations)
        if _has_any(motivations, ("rain", "snow", "rain_snow", "weather")) and not weather_on:
            warnings.append("rain_snow refused: exterior urban/historical weather only")
        snow = _has_any(motivations, ("snow",))
        rain_amount = _requested_amount(shot_data, "rain_snow") or (22 if snow else DEFAULT_PARTICLE_AMOUNT["rain_snow"])
        effects["rain_snow"] = _particle_spec(
            "rain_snow",
            enabled=weather_on,
            motivated=weather_on,
            amount=rain_amount,
            reason="exterior weather template" if weather_on else "no exterior weather motivation",
            extra={"weather": "snow" if snow else "rain", "lifetime_s": 1.4 if snow else 1.1},
        )

        arc_on = _has_any(motivations, ("energy_arc", "anomaly", "alert", "core_discharge", "anomaly_core"))
        arc_amount = _requested_amount(shot_data, "energy_arc") or DEFAULT_PARTICLE_AMOUNT["energy_arc"]
        effects["energy_arc"] = _particle_spec(
            "energy_arc",
            enabled=arc_on,
            motivated=arc_on,
            amount=arc_amount,
            reason="anomaly core discharge" if arc_on else "no anomaly motivation",
            extra={
                "lifetime_s": 0.35,
                "emissive": ACCENT_ALERT if state_name == "alert" else ACCENT_NORMAL,
            },
        )

        flicker_on = bool(cue["light_flicker"]["enabled"]) or _has_any(
            motivations, ("light_flicker", "fault", "power_flicker", "alert", "damaged")
        )
        effects["light_flicker"] = {
            "kind": "light_flicker",
            "enabled": flicker_on,
            "motivated": flicker_on,
            "amount": 0,
            "rate_hz": cue["light_flicker"]["rate_hz"] if flicker_on else 0.0,
            "depth": cue["light_flicker"]["depth"] if flicker_on else 0.0,
            "color": cue["emissive"],
            "reason": "fixture flicker for fault or alert" if flicker_on else "fixtures hold steady",
        }

        screen_on = state_name != "normal" or bool(shot_data.get("has_console")) or _has_any(
            motivations, ("dynamic_screen", "screen", "console", "telemetry")
        )
        effects["dynamic_screen"] = {
            "kind": "dynamic_screen",
            "enabled": screen_on,
            "motivated": screen_on,
            "amount": 0,
            "mode": cue["screen_mode"],
            "shader": "procedural_telemetry",
            "canvas_texture": True,
            "emissive": cue["emissive"],
            "reason": "console telemetry follows equipment state" if screen_on else "no console in coverage",
        }

        mech_on = (not close) and (
            state_name in {"anomaly", "damaged", "alert"}
            or bool(scene_data.get("mechanical"))
            or _has_any(motivations, ("mechanical_motion", "door", "fan", "ring"))
        )
        effects["mechanical_motion"] = {
            "kind": "mechanical_motion",
            "enabled": mech_on,
            "motivated": mech_on,
            "amount": 0,
            "motion": cue["mechanical"],
            "parts": ["door", "ring", "fan"],
            "reason": "subtle alive machinery" if mech_on else "no mechanical motivation",
        }

        _enforce_global_cap(effects, warnings)
        particle_amount = sum(int(effects[kind]["amount"]) for kind in PARTICLE_KINDS)
        plan = {
            "version": 1,
            "shot_id": str(shot_data.get("id", shot_data.get("shot_id", "shot"))),
            "shot_type": shot_kind,
            "equipment_state": state_name,
            "cue": cue,
            "effects": effects,
            "particle_amount": particle_amount,
            "warnings": warnings,
            "motivations": sorted(motivations),
            "runtime": {
                "renderer": "gl_compatibility",
                "particles": "CPUParticles3D",
                "script": GODOT_SCRIPT,
                "global_particle_cap": GLOBAL_PARTICLE_CAP,
            },
        }
        audit = validate_vfx_plan(plan)
        plan["spam"] = bool(audit["spam"])
        plan["valid"] = bool(audit["valid"])
        return plan

    def plan_scene(
        self,
        scene: Mapping[str, Any],
        shots: Iterable[Mapping[str, Any]],
        *,
        story_beats: Iterable[Any] | None = None,
    ) -> dict[str, Any]:
        plans = [self.plan_shot(shot, scene=scene, story_beats=story_beats) for shot in shots]
        return {
            "version": 1,
            "scene_type": str(scene.get("scene_type", scene.get("set_id", ""))),
            "shots": plans,
            "spam": any(bool(item.get("spam")) for item in plans),
            "particle_amount": sum(int(item["particle_amount"]) for item in plans),
        }


def _enforce_global_cap(effects: dict[str, Any], warnings: list[str]) -> None:
    total = sum(int(effects[kind]["amount"]) for kind in PARTICLE_KINDS)
    if total <= GLOBAL_PARTICLE_CAP:
        return
    scale = GLOBAL_PARTICLE_CAP / float(total)
    for kind in PARTICLE_KINDS:
        spec = effects[kind]
        if spec["amount"] <= 0:
            continue
        spec["amount"] = max(1, int(spec["amount"] * scale))
    # Trim leftovers from the largest contributor so the sum cannot exceed the cap.
    while sum(int(effects[kind]["amount"]) for kind in PARTICLE_KINDS) > GLOBAL_PARTICLE_CAP:
        kind = max(PARTICLE_KINDS, key=lambda name: int(effects[name]["amount"]))
        if effects[kind]["amount"] <= 1:
            effects[kind]["amount"] = 0
            effects[kind]["enabled"] = False
            effects[kind]["motivated"] = False
        else:
            effects[kind]["amount"] -= 1
    warnings.append("global particle cap applied")


def validate_vfx_plan(plan: Mapping[str, Any]) -> dict[str, Any]:
    """Reject unmotivated or over-budget particles. Quiet plans are valid."""
    issues: list[str] = []
    effects = plan.get("effects", {})
    if not isinstance(effects, Mapping):
        return {"valid": False, "spam": True, "issues": ["missing effects"], "particle_amount": 0}
    total = 0
    for kind in PARTICLE_KINDS:
        spec = effects.get(kind, {})
        if not isinstance(spec, Mapping):
            issues.append(f"{kind} missing")
            continue
        amount = int(spec.get("amount") or 0)
        enabled = bool(spec.get("enabled"))
        total += amount if enabled else 0
        cap = PARTICLE_CAPS[kind]
        if enabled and not bool(spec.get("motivated")):
            issues.append(f"unmotivated particle spam: {kind}")
        if enabled and amount <= 0:
            issues.append(f"{kind} enabled with an empty budget")
        if amount > cap:
            issues.append(f"{kind} amount {amount} exceeds cap {cap}")
        if kind == "air_dust" and enabled and not bool(spec.get("key_beam")):
            issues.append("air_dust emitted outside a key light beam")
        if kind == "rain_snow" and enabled and spec.get("reason") == "no exterior weather motivation":
            issues.append("rain_snow enabled without an exterior motivation")
    if total > GLOBAL_PARTICLE_CAP:
        issues.append(f"particle total {total} exceeds {GLOBAL_PARTICLE_CAP}")
    low_fog = effects.get("low_fog", {})
    if isinstance(low_fog, Mapping) and float(low_fog.get("density") or 0.0) > 0.02:
        issues.append("low_fog density is a wash, not a haze")
    spam = any("spam" in issue or "exceeds" in issue or "outside a key" in issue for issue in issues)
    return {
        "valid": not issues,
        "spam": spam,
        "issues": issues,
        "particle_amount": total,
    }


def plan_shot_vfx(
    shot: Mapping[str, Any],
    *,
    scene: Mapping[str, Any] | None = None,
    story_beats: Iterable[Any] | None = None,
    equipment_state: str | None = None,
) -> dict[str, Any]:
    return VfxDirector().plan_shot(
        shot,
        scene=scene,
        story_beats=story_beats,
        equipment_state=equipment_state,
    )
