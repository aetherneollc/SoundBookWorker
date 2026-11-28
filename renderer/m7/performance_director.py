#!/usr/bin/env python3
"""Semantic acting planner for the M7 cinematic character runtime.

The public :meth:`PerformanceDirector.plan` result is deliberately restricted
to ``configs/schemas/performance_plan.schema.json``.  Runtime-specific prop and
combat timing is available through the companion timeline builders so callers
do not have to smuggle non-schema fields into a performance plan.
"""
from __future__ import annotations

import copy
import json
import math
import re
from pathlib import Path
from typing import Any, Iterable, Mapping

ROOT = Path(__file__).resolve().parents[2]
PERSONAS_DIR = ROOT / "configs" / "animation" / "personas"
SCHEMA_PATH = ROOT / "configs" / "schemas" / "performance_plan.schema.json"
DEFAULT_FPS = 24
PERSONA_IDS = ("linlan", "chen", "director_zhou", "dr_su")
RUNTIME_GAIT_BY_MODE = {
    "walk": "casual",
    "brisk_walk": "brisk",
    "heavy_walk": "heavy",
    "slow_walk": "confident",
    "careful_walk": "feminine",
    "jog": "urgent",
    "sprint": "sprint",
}

MAJOR_INTENTS = frozenset(
    {
        "cautiously_approach_device",
        "inspect_console",
        "handoff_module",
        "insert_module",
        "startled_recoil",
        "stand_from_seat",
        "combat_clash",
        "operate_device",
    }
)
SUPPORTED_INTENTS = MAJOR_INTENTS | {
    "dialogue_listen",
    "dialogue_speak",
    "idle_observe",
}

_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,63}$")


def _identifier(value: Any, fallback: str = "scene_focus") -> str:
    text = re.sub(r"[^a-z0-9_]+", "_", str(value or "").strip().lower())
    text = re.sub(r"_+", "_", text).strip("_")
    if not text or not text[0].isalpha():
        text = f"id_{text}" if text else fallback
    if len(text) < 2:
        text += "_"
    return text[:64]


def _r(value: float) -> float:
    return round(float(value), 4)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def _load_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return payload


def load_persona(
    persona_id: str,
    personas_dir: Path | str = PERSONAS_DIR,
) -> dict[str, Any]:
    """Load one named acting persona and verify its identity contract."""
    safe_id = _identifier(persona_id, "default_civilian")
    path = Path(personas_dir) / f"{safe_id}.json"
    if not path.is_file():
        raise FileNotFoundError(f"Animation persona not found: {path}")
    persona = _load_json(path)
    if persona.get("version") != 1:
        raise ValueError(f"Unsupported persona version in {path}")
    if str(persona.get("persona_id")) != safe_id:
        raise ValueError(
            f"Persona id {persona.get('persona_id')!r} does not match {safe_id!r}"
        )
    for section in ("posture", "locomotion", "idle", "gestures", "gaze"):
        if not isinstance(persona.get(section), dict):
            raise ValueError(f"{path.name} is missing object {section!r}")
    return persona


def load_personas(
    personas_dir: Path | str = PERSONAS_DIR,
    persona_ids: Iterable[str] = PERSONA_IDS,
) -> dict[str, dict[str, Any]]:
    return {
        persona_id: load_persona(persona_id, personas_dir)
        for persona_id in persona_ids
    }


class PerformanceDirector:
    """Translate high-level acting verbs into deterministic performance plans."""

    def __init__(
        self,
        *,
        fps: int = DEFAULT_FPS,
        personas_dir: Path | str = PERSONAS_DIR,
    ) -> None:
        self.fps = max(1, int(fps))
        self.personas_dir = Path(personas_dir)
        self._personas: dict[str, dict[str, Any]] = {}

    @property
    def supported_intents(self) -> tuple[str, ...]:
        return tuple(sorted(SUPPORTED_INTENTS))

    def persona(self, persona_id: str) -> dict[str, Any]:
        key = _identifier(persona_id, "default_civilian")
        if key not in self._personas:
            self._personas[key] = load_persona(key, self.personas_dir)
        return copy.deepcopy(self._personas[key])

    load_persona = persona
    get_persona = persona

    def persona_defaults(self, persona_id: str) -> dict[str, Any]:
        """Return the runtime defaults that must remain character-specific."""
        persona = self.persona(persona_id)
        locomotion = persona["locomotion"]
        posture = persona["posture"]
        gestures = persona["gestures"]
        idle = persona["idle"]
        gaze = persona["gaze"]
        gesture_speed = max(float(gestures.get("speed", 0.7)), 0.05)
        shift_hz = max(float(idle.get("weight_shift_hz", 0.1)), 0.01)
        locomotion_mode = str(locomotion["mode"])
        return {
            "persona_id": str(persona["persona_id"]),
            "stride_speed_m_s": float(locomotion["speed_m_s"]),
            "stride_length_m": float(locomotion.get("stride_length_m", 1.2)),
            "locomotion_mode": locomotion_mode,
            "runtime_gait": RUNTIME_GAIT_BY_MODE.get(locomotion_mode, "casual"),
            "posture": copy.deepcopy(posture),
            "posture_signature": "|".join(
                str(posture.get(key, ""))
                for key in ("spine", "shoulders", "weight", "rest_hands")
            ),
            "gesture_style": str(gestures.get("style", "")),
            "gesture_amplitude": float(gestures.get("amplitude", 0.3)),
            "gesture_cadence_s": _r(
                1.0 / gesture_speed + float(gestures.get("rest_return_s", 0.3))
            ),
            "idle_id": str(idle.get("idle_id", "idle")),
            "idle_timing_s": _r(1.0 / shift_hz),
            "gaze_hold_s": float(gaze.get("hold_s", 1.6)),
        }

    def assert_distinct_lead_personas(
        self, persona_ids: Iterable[str] = PERSONA_IDS
    ) -> bool:
        """Raise if two named leads collapse to the same four acting defaults."""
        seen: dict[tuple[Any, ...], str] = {}
        for persona_id in persona_ids:
            defaults = self.persona_defaults(persona_id)
            signature = (
                defaults["stride_speed_m_s"],
                defaults["posture_signature"],
                defaults["gesture_cadence_s"],
                defaults["idle_timing_s"],
            )
            if signature in seen:
                raise ValueError(
                    f"{persona_id} and {seen[signature]} share identical acting defaults"
                )
            seen[signature] = persona_id
        return True

    def anticipation_frames(self, intent: str) -> int:
        key = _identifier(intent)
        if key == "combat_clash":
            return 10
        if key in {"startled_recoil", "stand_from_seat", "handoff_module"}:
            return 8
        if key in MAJOR_INTENTS:
            return 7
        return 6

    def velocity_profile(
        self,
        persona_id: str,
        *,
        duration_s: float,
        distance_m: float | None = None,
        samples: int = 9,
    ) -> list[dict[str, float]]:
        """Sample a smoothstep ease-in/ease-out locomotion velocity envelope."""
        defaults = self.persona_defaults(persona_id)
        natural = float(defaults["stride_speed_m_s"])
        duration = max(float(duration_s), 1.0 / self.fps)
        count = max(3, int(samples))
        if distance_m is not None:
            # Smoothstep's mean derivative is one, so distance / duration is the
            # desired mean speed.  Cap it to keep gait retiming believable.
            natural = _clamp(float(distance_m) / duration, natural * 0.55, natural * 1.35)
        result: list[dict[str, float]] = []
        for index in range(count):
            u = index / (count - 1)
            # Symmetric acceleration/deceleration with a short cruise plateau.
            if u < 0.25:
                local = u / 0.25
                factor = local * local * (3.0 - 2.0 * local)
            elif u > 0.75:
                local = (1.0 - u) / 0.25
                factor = local * local * (3.0 - 2.0 * local)
            else:
                factor = 1.0
            result.append(
                {
                    "time_s": _r(u * duration),
                    "speed_m_s": _r(natural * factor),
                }
            )
        return result

    def plan(
        self,
        actor_id: str,
        intent: str,
        *,
        persona_id: str | None = None,
        duration_s: float = 3.0,
        start_s: float = 0.0,
        target_id: str | None = None,
        partner_id: str | None = None,
        prop_id: str | None = None,
        shot_id: str | None = None,
        scene_id: str | None = None,
        intensity: float = 0.7,
        role: str | None = None,
    ) -> dict[str, Any]:
        """Compile one schema-valid acting block.

        Timing is shot-local.  Major actions receive 6--10 anticipation frames,
        then eye/head/shoulder/arm/torso overlap and a follow-through window.
        """
        actor = _identifier(actor_id, "actor")
        persona_key = _identifier(persona_id or actor_id, "default_civilian")
        persona = self.persona(persona_key)
        key = _identifier(intent, "idle_observe")
        if key not in SUPPORTED_INTENTS:
            raise ValueError(
                f"Unsupported performance intent {intent!r}; expected one of "
                f"{', '.join(sorted(SUPPORTED_INTENTS))}"
            )
        duration = _clamp(float(duration_s), 0.75, 90.0 - max(float(start_s), 0.0))
        offset = _clamp(float(start_s), 0.0, 89.0)
        strength = _clamp(float(intensity), 0.0, 1.0)
        target = _identifier(
            prop_id or target_id or partner_id or "scene_focus", "scene_focus"
        )
        partner = _identifier(partner_id, "scene_partner") if partner_id else None
        prop = _identifier(prop_id, "key_module") if prop_id else None
        anticipation_f = self.anticipation_frames(key)
        anticipation = anticipation_f / self.fps
        follow = min(max(6 / self.fps, duration * 0.18), duration * 0.30)
        action_start = offset + anticipation
        action_end = offset + duration - follow
        if action_end <= action_start:
            action_end = action_start + max(1 / self.fps, duration * 0.25)
            follow = max(1 / self.fps, offset + duration - action_end)

        locomotion_mode = self._locomotion_mode(key, persona)
        intents = self._intent_sequence(
            key,
            offset=offset,
            duration=duration,
            anticipation=anticipation,
            follow=follow,
            target=target,
            intensity=strength,
        )
        gaze = self._gaze_sequence(
            key,
            offset=offset,
            duration=duration,
            action_start=action_start,
            target=target,
            partner=partner,
            prop=prop,
        )
        gestures = self._gestures(
            key,
            persona,
            offset=offset,
            duration=duration,
            action_start=action_start,
            action_end=action_end,
            intensity=strength,
            role=role,
        )
        expressions = self._expressions(
            key,
            persona,
            offset=offset,
            duration=duration,
            action_start=action_start,
            action_end=action_end,
            intensity=strength,
        )
        interactions = self._interaction_phases(
            key,
            offset=offset,
            duration=duration,
            partner=partner,
            prop=prop,
        )

        plan: dict[str, Any] = {
            "$schema": "configs/schemas/performance_plan.schema.json",
            "version": 1,
            "actor_id": actor,
            "persona_id": persona_key,
            "intent_sequence": intents,
            "locomotion_mode": locomotion_mode,
            "gaze_targets": gaze,
            "gestures": gestures,
            "expression_keys": expressions,
            "interaction_phases": interactions,
        }
        if shot_id:
            plan["shot_id"] = _identifier(shot_id, "shot")
        if scene_id:
            plan["scene_id"] = _identifier(scene_id, "scene")
        self.validate_plan(plan)
        return plan

    build_performance_plan = plan
    compile_intent = plan
    plan_intent = plan
    direct = plan

    def _locomotion_mode(
        self, intent: str, persona: Mapping[str, Any]
    ) -> str:
        if intent == "cautiously_approach_device":
            return "careful_walk"
        if intent == "startled_recoil":
            return "slow_walk"
        if intent == "stand_from_seat":
            return str(persona["locomotion"].get("mode", "walk"))
        if intent == "combat_clash":
            return "brisk_walk"
        if intent in {"dialogue_listen", "dialogue_speak", "idle_observe"}:
            return "stand"
        return "stand"

    def _intent_sequence(
        self,
        intent: str,
        *,
        offset: float,
        duration: float,
        anticipation: float,
        follow: float,
        target: str,
        intensity: float,
    ) -> list[dict[str, Any]]:
        core_start = offset + anticipation
        core_duration = max(duration - anticipation - follow, 1 / self.fps)
        entries: list[tuple[str, str, float, float, float]] = [
            (
                "anticipation",
                "anticipate",
                offset,
                anticipation,
                max(0.25, intensity * 0.65),
            )
        ]
        if intent in {"cautiously_approach_device", "stand_from_seat"}:
            ease = max(core_duration * 0.22, 2 / self.fps)
            cruise = max(core_duration - ease * 2.0, 1 / self.fps)
            entries.extend(
                [
                    ("ease_in", "ease_in", core_start, ease, intensity),
                    (
                        "primary_action",
                        intent,
                        core_start + ease,
                        cruise,
                        intensity,
                    ),
                    (
                        "ease_out",
                        "ease_out",
                        core_start + ease + cruise,
                        ease,
                        intensity * 0.8,
                    ),
                ]
            )
        else:
            entries.append(
                ("primary_action", intent, core_start, core_duration, intensity)
            )
        entries.append(
            (
                "follow_through",
                "follow_through",
                offset + duration - follow,
                follow,
                max(0.2, intensity * 0.55),
            )
        )
        return [
            {
                "intent_id": _identifier(item_id),
                "verb": _identifier(verb),
                "target_id": target,
                "start_s": _r(start),
                "duration_s": _r(max(span, 1 / self.fps)),
                "intensity": _r(_clamp(weight, 0.0, 1.0)),
            }
            for item_id, verb, start, span, weight in entries
        ]

    def _gaze_sequence(
        self,
        intent: str,
        *,
        offset: float,
        duration: float,
        action_start: float,
        target: str,
        partner: str | None,
        prop: str | None,
    ) -> list[dict[str, Any]]:
        if intent in {"dialogue_listen", "dialogue_speak", "combat_clash"}:
            gaze_target = partner or target
            kind = "actor"
        elif prop or intent in {
            "inspect_console",
            "handoff_module",
            "insert_module",
            "operate_device",
        }:
            gaze_target = prop or target
            kind = "prop"
        else:
            gaze_target = target
            kind = "zone"
        eye_lead = max(action_start - offset, 1 / self.fps)
        entries = [
            {
                "target_id": gaze_target,
                "kind": kind,
                "start_s": _r(offset),
                "duration_s": _r(eye_lead),
            },
            {
                "target_id": gaze_target,
                "kind": kind,
                "start_s": _r(action_start),
                "duration_s": _r(max(offset + duration - action_start, 1 / self.fps)),
            },
        ]
        if intent == "dialogue_listen":
            # A purposeful evidence glance prevents a static listener loop.
            glance_start = offset + duration * 0.58
            entries.append(
                {
                    "target_id": target if kind != "actor" else "scene_evidence",
                    "kind": "prop" if kind == "actor" else kind,
                    "start_s": _r(glance_start),
                    "duration_s": _r(max(duration * 0.12, 2 / self.fps)),
                }
            )
        return entries

    def _gestures(
        self,
        intent: str,
        persona: Mapping[str, Any],
        *,
        offset: float,
        duration: float,
        action_start: float,
        action_end: float,
        intensity: float,
        role: str | None,
    ) -> list[dict[str, Any]]:
        gesture_spec = persona["gestures"]
        base_amp = _clamp(
            float(gesture_spec.get("amplitude", 0.3)) * (0.6 + intensity * 0.6),
            0.0,
            1.0,
        )
        frame = 1 / self.fps
        chain = [
            ("head_lead", "head", action_start + frame, 4 * frame, base_amp * 0.55),
            (
                "shoulders_overlap",
                "body",
                action_start + 2 * frame,
                7 * frame,
                base_amp * 0.50,
            ),
            (
                "arms_overlap",
                "both",
                action_start + 3 * frame,
                max(8 * frame, (action_end - action_start) * 0.55),
                base_amp,
            ),
            (
                "torso_follow",
                "body",
                action_start + 4 * frame,
                max(9 * frame, (action_end - action_start) * 0.62),
                base_amp * 0.60,
            ),
        ]
        if intent == "dialogue_listen":
            chain = [
                (
                    "listener_nod",
                    "head",
                    offset + duration * 0.32,
                    max(5 * frame, duration * 0.12),
                    base_amp * 0.72,
                ),
                (
                    "listener_micro_reaction",
                    "body",
                    offset + duration * 0.61,
                    max(6 * frame, duration * 0.14),
                    base_amp * 0.50,
                ),
            ]
        elif intent == "dialogue_speak" or role == "speaker":
            preferred = gesture_spec.get("preferred", [])
            chosen = preferred[0] if isinstance(preferred, list) and preferred else {}
            chain = [
                (
                    _identifier(chosen.get("gesture_id", "purposeful_explain")),
                    str(chosen.get("hand", "right")),
                    action_start + 2 * frame,
                    max(8 * frame, duration * 0.22),
                    _clamp(float(chosen.get("amplitude", base_amp)), 0.0, 1.0),
                ),
                (
                    "phrase_return",
                    "body",
                    offset + duration * 0.68,
                    max(6 * frame, duration * 0.14),
                    base_amp * 0.45,
                ),
            ]
        elif intent == "startled_recoil":
            chain = [
                ("eye_head_snap", "head", action_start, 4 * frame, min(1.0, base_amp * 1.3)),
                ("shoulder_shock", "body", action_start + frame, 7 * frame, min(1.0, base_amp * 1.25)),
                ("guard_arms", "both", action_start + 2 * frame, 10 * frame, min(1.0, base_amp * 1.2)),
                ("recoil_torso", "body", action_start + 3 * frame, 12 * frame, min(1.0, base_amp * 1.15)),
            ]
        elif intent == "combat_clash":
            chain = [
                ("telegraph_load", "body", action_start, 8 * frame, base_amp),
                ("guard_or_strike", "both", action_start + 8 * frame, 8 * frame, min(1.0, base_amp * 1.25)),
                ("impact_recoil", "body", action_start + 16 * frame, 10 * frame, min(1.0, base_amp * 1.15)),
            ]
        follow_start = min(action_end, offset + duration - 4 * frame)
        chain.append(
            (
                "overlap_settle",
                "body",
                follow_start,
                max(offset + duration - follow_start, 2 * frame),
                base_amp * 0.38,
            )
        )
        result: list[dict[str, Any]] = []
        valid_hands = {"left", "right", "both", "head", "body"}
        for gesture_id, hand, start, span, amplitude in chain:
            safe_start = _clamp(start, offset, offset + duration - frame)
            safe_span = min(max(span, frame), offset + duration - safe_start)
            result.append(
                {
                    "gesture_id": _identifier(gesture_id),
                    "hand": hand if hand in valid_hands else "body",
                    "start_s": _r(safe_start),
                    "duration_s": _r(max(safe_span, frame)),
                    "amplitude": _r(_clamp(amplitude, 0.0, 1.0)),
                }
            )
        return result

    def _expressions(
        self,
        intent: str,
        persona: Mapping[str, Any],
        *,
        offset: float,
        duration: float,
        action_start: float,
        action_end: float,
        intensity: float,
    ) -> list[dict[str, Any]]:
        default = _identifier(persona.get("default_expression", "neutral"))
        action_expression = {
            "cautiously_approach_device": "wary_focus",
            "inspect_console": "analytical_focus",
            "handoff_module": "shared_attention",
            "insert_module": "precision_focus",
            "startled_recoil": "startled",
            "dialogue_listen": "attentive_reaction",
            "dialogue_speak": "engaged",
            "stand_from_seat": "resolved",
            "combat_clash": "combat_focus",
            "operate_device": "concentrated",
            "idle_observe": default,
        }[intent]
        return [
            {"key": default, "start_s": _r(offset), "weight": _r(max(0.2, intensity * 0.45))},
            {"key": action_expression, "start_s": _r(action_start), "weight": _r(intensity)},
            {
                "key": "settled_reaction",
                "start_s": _r(action_end),
                "weight": _r(max(0.2, intensity * 0.55)),
            },
        ]

    def _interaction_phases(
        self,
        intent: str,
        *,
        offset: float,
        duration: float,
        partner: str | None,
        prop: str | None,
    ) -> list[dict[str, Any]]:
        if intent == "handoff_module":
            return self._schema_interaction_11(
                "handoff", offset, duration, partner=partner, prop=prop
            )
        if intent == "insert_module":
            return self._schema_interaction_11(
                "insert", offset, duration, partner=partner, prop=prop
            )
        if intent == "combat_clash":
            labels = [
                ("measure_distance", "approach", 0.12),
                ("telegraph_strike", "act", 0.20),
                ("dodge_or_block", "act", 0.16),
                ("impact_contact", "hold", 0.10),
                ("spatial_separation", "withdraw", 0.18),
                ("recoil_reaction", "withdraw", 0.24),
            ]
            return self._weighted_phases(
                labels, offset, duration, partner=partner, prop=None
            )
        if intent == "dialogue_listen":
            labels = [
                ("orient_to_speaker", "listen", 0.24),
                ("track_meaning", "listen", 0.42),
                ("micro_react", "act", 0.20),
                ("response_ready", "hold", 0.14),
            ]
        elif intent == "dialogue_speak":
            labels = [
                ("address_listener", "address", 0.25),
                ("purposeful_phrase", "act", 0.50),
                ("read_listener", "listen", 0.25),
            ]
        elif intent == "cautiously_approach_device":
            labels = [
                ("assess_route", "approach", 0.22),
                ("controlled_approach", "approach", 0.54),
                ("inspect_distance", "hold", 0.24),
            ]
        else:
            labels = [
                ("orient", "approach", 0.22),
                ("perform", "act", 0.58),
                ("follow_through", "withdraw", 0.20),
            ]
        return self._weighted_phases(
            labels, offset, duration, partner=partner, prop=prop
        )

    def _schema_interaction_11(
        self,
        kind: str,
        offset: float,
        duration: float,
        *,
        partner: str | None,
        prop: str | None,
    ) -> list[dict[str, Any]]:
        if kind == "insert":
            labels = [
                ("orient_to_socket", "approach", 0.08),
                ("eyes_find_socket", "address", 0.07),
                ("stabilize_stance", "hold", 0.09),
                ("present_module", "act", 0.10),
                ("reach_preinsert", "act", 0.10),
                ("align_socket", "act", 0.11),
                ("insert_socket", "act", 0.12),
                ("lock_contact", "hold", 0.09),
                ("release_module", "withdraw", 0.08),
                ("confirm_device_online", "listen", 0.08),
                ("withdraw_follow_through", "withdraw", 0.08),
            ]
        else:
            labels = [
                ("orient_to_partner", "approach", 0.08),
                ("establish_shared_gaze", "address", 0.07),
                ("stabilize_stance", "hold", 0.09),
                ("giver_present", "act", 0.10),
                ("receiver_reach", "act", 0.10),
                ("pre_contact_align", "act", 0.11),
                ("mutual_contact", "hold", 0.12),
                ("ownership_transfer", "act", 0.09),
                ("giver_release", "withdraw", 0.08),
                ("receiver_secure", "hold", 0.08),
                ("settle_follow_through", "withdraw", 0.08),
            ]
        return self._weighted_phases(
            labels, offset, duration, partner=partner, prop=prop
        )

    def _weighted_phases(
        self,
        labels: list[tuple[str, str, float]],
        offset: float,
        duration: float,
        *,
        partner: str | None,
        prop: str | None,
    ) -> list[dict[str, Any]]:
        total = sum(weight for _, _, weight in labels)
        cursor = offset
        result: list[dict[str, Any]] = []
        for index, (phase_id, phase, weight) in enumerate(labels):
            span = (
                offset + duration - cursor
                if index == len(labels) - 1
                else duration * weight / total
            )
            row: dict[str, Any] = {
                "phase_id": _identifier(phase_id),
                "phase": phase,
                "start_s": _r(cursor),
                "duration_s": _r(max(span, 1 / self.fps)),
            }
            if partner:
                row["partner_id"] = partner
            if prop:
                row["prop_id"] = prop
            result.append(row)
            cursor += span
        return result

    def build_handoff_timeline(
        self,
        *,
        giver_id: str,
        receiver_id: str,
        prop_id: str,
        start_frame: int = 0,
        duration_frames: int | None = None,
        giver_side: str = "right",
        receiver_side: str = "right",
    ) -> dict[str, Any]:
        """Build the 11-stage handoff plus PropInteractionSystem timing fields."""
        start = max(0, int(start_frame))
        duration = max(33, int(duration_frames or round(self.fps * 2.8)))
        stages = self._frame_stages(
            [
                "orient_to_partner",
                "establish_shared_gaze",
                "stabilize_stance",
                "giver_present",
                "receiver_reach",
                "pre_contact_align",
                "mutual_contact",
                "ownership_transfer",
                "giver_release",
                "receiver_secure",
                "settle_follow_through",
            ],
            start,
            duration,
        )
        contact = stages[6]["from"]
        # prop_system.gd requires receiver overlap before release; keep at least
        # five complete frames of mutual contact.
        release = max(contact + 5, stages[8]["from"])
        end = start + duration - 1
        prop_timeline = {
            "from": start,
            "to": end + 1,
            "action": "handoff",
            "from_actor": _identifier(giver_id),
            "to_actor": _identifier(receiver_id),
            "giver_side": giver_side,
            "receiver_side": receiver_side,
            "start_frame": start,
            "contact_frame": contact,
            "release_frame": release,
            "end_frame": end,
        }
        return {
            "kind": "dual_actor_handoff",
            "prop_id": _identifier(prop_id),
            "stages": stages,
            "mutual_contact_window": [contact, release],
            "prop_timeline": prop_timeline,
        }

    def build_install_timeline(
        self,
        *,
        actor_id: str,
        prop_id: str,
        start_frame: int = 0,
        duration_frames: int | None = None,
        side: str = "right",
        socket_target: str = "ModuleSlot",
    ) -> dict[str, Any]:
        """Build the matching 11-stage socket insertion causal chain."""
        start = max(0, int(start_frame))
        duration = max(44, int(duration_frames or round(self.fps * 3.2)))
        names = [
            "orient_to_socket",
            "eyes_find_socket",
            "stabilize_stance",
            "present_module",
            "reach_preinsert",
            "align_socket",
            "insert_socket",
            "lock_contact",
            "release_module",
            "confirm_device_online",
            "withdraw_follow_through",
        ]
        stages = self._frame_stages(names, start, duration)
        align = stages[5]["from"]
        insert = stages[6]["from"]
        lock = stages[7]["from"]
        online = max(lock + 4, stages[9]["from"])
        end = start + duration - 1
        prop_timeline = {
            "from": start,
            "to": end + 1,
            "action": "install_into_socket",
            "actor": _identifier(actor_id),
            "side": side,
            "socket_target": socket_target,
            "start_frame": start,
            "align_frame": align,
            "insert_frame": insert,
            "lock_frame": lock,
            "online_frame": online,
            "withdraw_end_frame": end,
        }
        return {
            "kind": "socket_install",
            "prop_id": _identifier(prop_id),
            "stages": stages,
            "lock_frame": lock,
            "online_frame": online,
            "prop_timeline": prop_timeline,
        }

    build_prop_handoff_timeline = build_handoff_timeline
    build_socket_install_timeline = build_install_timeline

    def build_combat_timeline(
        self,
        *,
        attacker_id: str,
        defender_id: str,
        start_frame: int = 0,
        duration_frames: int | None = None,
        minimum_separation_m: float = 0.85,
    ) -> dict[str, Any]:
        """Synchronize one telegraphed exchange; no looping attack clips."""
        start = max(0, int(start_frame))
        duration = max(36, int(duration_frames or round(self.fps * 3.0)))
        impact = start + int(round(duration * 0.52))
        end = start + duration - 1
        telegraph_end = impact - max(5, int(round(self.fps * 0.25)))
        return {
            "kind": "single_exchange",
            "loop": False,
            "attacker_id": _identifier(attacker_id),
            "defender_id": _identifier(defender_id),
            "minimum_separation_m": float(minimum_separation_m),
            "impact_frame": impact,
            "attacker": [
                {"phase": "telegraphed_strike", "from": start, "to": telegraph_end},
                {"phase": "strike", "from": telegraph_end, "to": impact + 1},
                {"phase": "recoil", "from": impact + 1, "to": end + 1},
            ],
            "defender": [
                {"phase": "read_telegraph", "from": start, "to": telegraph_end},
                {"phase": "dodge_or_block", "from": telegraph_end, "to": impact + 1},
                {"phase": "impact_reaction", "from": impact + 1, "to": end + 1},
            ],
            "spatial_separation": {
                "from": impact + 1,
                "to": end + 1,
                "minimum_m": float(minimum_separation_m),
            },
        }

    build_combat_choreography = build_combat_timeline

    @staticmethod
    def _frame_stages(
        names: list[str], start: int, duration: int
    ) -> list[dict[str, Any]]:
        weights = (0.08, 0.07, 0.09, 0.10, 0.10, 0.11, 0.12, 0.09, 0.08, 0.08, 0.08)
        edges = [start]
        cumulative = 0.0
        for weight in weights[:-1]:
            cumulative += weight
            edges.append(start + int(round(duration * cumulative)))
        edges.append(start + duration)
        # Rounding on very short clips must never produce zero-frame stages.
        for index in range(1, len(edges)):
            edges[index] = max(edges[index], edges[index - 1] + 1)
        edges[-1] = max(edges[-1], edges[-2] + 1)
        return [
            {
                "index": index + 1,
                "stage": _identifier(name),
                "from": edges[index],
                "to": edges[index + 1],
            }
            for index, name in enumerate(names)
        ]

    def validate_plan(self, plan: Mapping[str, Any]) -> bool:
        """Validate with jsonschema when installed, otherwise enforce essentials."""
        if not isinstance(plan, Mapping):
            raise ValueError("performance_plan must be an object")
        required = {
            "version",
            "actor_id",
            "persona_id",
            "intent_sequence",
            "locomotion_mode",
            "gaze_targets",
            "gestures",
            "expression_keys",
            "interaction_phases",
        }
        missing = sorted(required - set(plan))
        if missing:
            raise ValueError("performance_plan missing: " + ", ".join(missing))
        if int(plan.get("version", 0)) != 1:
            raise ValueError("performance_plan.version must equal 1")
        for key in ("actor_id", "persona_id"):
            if not _ID_RE.fullmatch(str(plan.get(key, ""))):
                raise ValueError(f"performance_plan.{key} is not a schema id")
        for key in (
            "intent_sequence",
            "gaze_targets",
            "expression_keys",
            "interaction_phases",
        ):
            if not isinstance(plan.get(key), list) or not plan[key]:
                raise ValueError(f"performance_plan.{key} must be non-empty")
        try:
            import jsonschema
        except ImportError:
            return True
        schema = _load_json(SCHEMA_PATH)
        jsonschema.Draft202012Validator(schema).validate(dict(plan))
        return True


def plan_performance(
    actor_id: str,
    intent: str,
    **kwargs: Any,
) -> dict[str, Any]:
    fps = int(kwargs.pop("fps", DEFAULT_FPS))
    personas_dir = kwargs.pop("personas_dir", PERSONAS_DIR)
    return PerformanceDirector(fps=fps, personas_dir=personas_dir).plan(
        actor_id, intent, **kwargs
    )


build_performance_plan = plan_performance


__all__ = [
    "DEFAULT_FPS",
    "PERSONA_IDS",
    "PERSONAS_DIR",
    "SUPPORTED_INTENTS",
    "PerformanceDirector",
    "build_performance_plan",
    "load_persona",
    "load_personas",
    "plan_performance",
]
