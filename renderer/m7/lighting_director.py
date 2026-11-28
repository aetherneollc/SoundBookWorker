#!/usr/bin/env python3
"""Scene-continuous six-role lighting plans for the M7 cinematic runtime."""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any, Iterable, Mapping

ROOT = Path(__file__).resolve().parents[2]
LIGHTING_DIR = ROOT / "configs" / "lighting"

AMBIENT_MIN = 0.12
AMBIENT_MAX = 0.25
ALERT_RED = "#EF4237"
NORMAL_CYAN = "#44C8E2"
DEFAULT_PRESET_ID = "cold_industrial"
EXPECTED_PRESET_IDS = frozenset(
    {
        "cold_industrial",
        "low_key_suspense",
        "soft_dialogue",
        "high_contrast_drama",
        "red_alert",
        "night_exterior",
        "daylight_natural",
        "warm_interior",
        "backlit_silhouette",
    }
)
PRESET_ALIASES = {
    "day_bay": "cold_industrial",
    "night_alert": "red_alert",
    "storm_exterior": "night_exterior",
    "dim_corridor": "low_key_suspense",
    "med_lab": "soft_dialogue",
}
CLOSE_FOG_OFF_TYPES = frozenset(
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
ROLE_KEYS = ("key", "fill", "rim", "practicals", "background", "accent")


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def _deep_merge(base: Mapping[str, Any], overrides: Mapping[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(dict(base))
    for key, value in overrides.items():
        if isinstance(value, Mapping) and isinstance(result.get(key), Mapping):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _vec3(value: Any, fallback: Iterable[float]) -> list[float]:
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        return [float(value[0]), float(value[1]), float(value[2])]
    fallback_list = list(fallback)
    return [float(fallback_list[0]), float(fallback_list[1]), float(fallback_list[2])]


def _normalize(value: Any, fallback: Iterable[float]) -> list[float]:
    vector = _vec3(value, fallback)
    length = math.sqrt(sum(component * component for component in vector))
    if length < 1e-8:
        return _normalize(fallback, (0.0, -1.0, 0.0))
    return [round(component / length, 6) for component in vector]


def _shot_type(shot: Mapping[str, Any]) -> str:
    return str(shot.get("shot_type", shot.get("type", ""))).strip().lower()


def _hex_normalized(value: str) -> str:
    text = str(value).strip().upper()
    if len(text) == 9 and text.startswith("#"):
        text = text[:7]
    return text


def _contains_alert_red(value: Any) -> bool:
    if isinstance(value, str):
        return _hex_normalized(value) == ALERT_RED
    if isinstance(value, Mapping):
        return any(_contains_alert_red(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_contains_alert_red(item) for item in value)
    return False


def _replace_alert_red(value: Any, replacement: str) -> Any:
    if isinstance(value, str):
        return replacement if _hex_normalized(value) == ALERT_RED else value
    if isinstance(value, Mapping):
        return {key: _replace_alert_red(item, replacement) for key, item in value.items()}
    if isinstance(value, list):
        return [_replace_alert_red(item, replacement) for item in value]
    if isinstance(value, tuple):
        return tuple(_replace_alert_red(item, replacement) for item in value)
    return value


def load_lighting_presets(
    config_dir: Path | str = LIGHTING_DIR,
) -> dict[str, dict[str, Any]]:
    """Load and normalize every role-structured JSON lighting preset."""
    directory = Path(config_dir)
    presets: dict[str, dict[str, Any]] = {}
    for path in sorted(directory.glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError(f"Lighting preset must be a JSON object: {path}")
        preset_id = str(payload.get("preset_id", path.stem)).strip().lower()
        if preset_id != path.stem.lower():
            raise ValueError(
                f"Lighting preset id {preset_id!r} does not match filename {path.stem!r}"
            )
        ambient = payload.get("ambient")
        if not isinstance(ambient, dict):
            ambient = {}
            payload["ambient"] = ambient
        ambient["energy"] = round(
            _clamp(float(ambient.get("energy", 0.18)), AMBIENT_MIN, AMBIENT_MAX),
            4,
        )
        payload["preset_id"] = preset_id
        for role in ("key", "fill", "rim", "background_light", "accent_light"):
            if not isinstance(payload.get(role), dict):
                raise ValueError(f"{path.name} is missing role object {role!r}")
        for role in ("key", "fill", "rim", "background_light", "accent_light"):
            role_spec = payload[role]
            if "dir" in role_spec:
                role_spec["dir"] = _normalize(
                    role_spec["dir"], (0.0, -1.0, -0.2)
                )
        presets[preset_id] = payload
    if not presets:
        raise FileNotFoundError(f"No lighting presets found in {directory}")
    return presets


class LightingDirector:
    """Loads presets and resolves one runtime-compatible rig per camera shot."""

    def __init__(self, config_dir: Path | str = LIGHTING_DIR) -> None:
        self.config_dir = Path(config_dir)
        self.presets = load_lighting_presets(self.config_dir)

    @property
    def preset_ids(self) -> tuple[str, ...]:
        return tuple(sorted(self.presets))

    def load_presets(self) -> dict[str, dict[str, Any]]:
        return copy.deepcopy(self.presets)

    def get_preset(self, preset_id: str) -> dict[str, Any]:
        resolved = self._resolve_preset_id(preset_id)
        return copy.deepcopy(self.presets[resolved])

    def _resolve_preset_id(self, raw: Any) -> str:
        key = str(raw or DEFAULT_PRESET_ID).strip().lower()
        key = PRESET_ALIASES.get(key, key)
        return key if key in self.presets else DEFAULT_PRESET_ID

    @staticmethod
    def _set_document(scene_spec: Any) -> dict[str, Any]:
        if hasattr(scene_spec, "to_stage3d_set"):
            return scene_spec.to_stage3d_set(resolve_asset_paths=False)
        if isinstance(scene_spec, Mapping):
            return copy.deepcopy(dict(scene_spec))
        raise TypeError("scene_spec must be a mapping or provide to_stage3d_set()")

    @staticmethod
    def _shot_overrides(shot: Mapping[str, Any]) -> dict[str, Any]:
        direct = shot.get("shot_lighting", shot.get("lighting"))
        if isinstance(direct, str):
            return {"preset": direct}
        if isinstance(direct, Mapping):
            return copy.deepcopy(dict(direct))
        return {}

    @staticmethod
    def _is_alarm_beat(shot: Mapping[str, Any], overrides: Mapping[str, Any]) -> bool:
        if any(
            bool(source.get(key, False))
            for source in (shot, overrides)
            for key in ("alert", "alarm", "alert_active", "red_alert")
        ):
            return True
        strings: list[str] = []
        for source in (shot, overrides):
            for key in ("event", "event_type", "action", "description", "beat_id", "id"):
                if source.get(key) is not None:
                    strings.append(str(source[key]).lower())
            tags = source.get("tags", [])
            if isinstance(tags, (list, tuple)):
                strings.extend(str(tag).lower() for tag in tags)
        return any(
            token in text
            for text in strings
            for token in ("alarm", "red_alert", "emergency", "critical_alert")
        )

    @staticmethod
    def _scene_center(scene: Mapping[str, Any]) -> list[float]:
        bounds = scene.get("bounds") or scene.get("room") or {}
        room_min = _vec3(bounds.get("min"), (-6.0, 0.0, -4.5))
        room_max = _vec3(bounds.get("max"), (6.0, 3.4, 4.5))
        return [
            (room_min[0] + room_max[0]) * 0.5,
            1.4,
            (room_min[2] + room_max[2]) * 0.5,
        ]

    def _camera_position(
        self, scene: Mapping[str, Any], shot: Mapping[str, Any], overrides: Mapping[str, Any]
    ) -> list[float]:
        for value in (
            overrides.get("camera"),
            overrides.get("camera_pos"),
            shot.get("camera_position"),
        ):
            if isinstance(value, (list, tuple)) and len(value) >= 3:
                return _vec3(value, (0.0, 1.6, 4.0))
        cameras = shot.get("cameras")
        if isinstance(cameras, list) and cameras and isinstance(cameras[0], Mapping):
            first = cameras[0]
            if isinstance(first.get("pos"), (list, tuple)):
                return _vec3(first["pos"], (0.0, 1.6, 4.0))
        camera = shot.get("camera")
        if isinstance(camera, Mapping):
            keyframes = camera.get("keyframes")
            if isinstance(keyframes, list) and keyframes and isinstance(keyframes[0], Mapping):
                return _vec3(keyframes[0].get("pos"), (0.0, 1.6, 4.0))
            if isinstance(camera.get("pos"), (list, tuple)):
                return _vec3(camera["pos"], (0.0, 1.6, 4.0))
        center = self._scene_center(scene)
        bounds = scene.get("camera_bounds", {})
        if isinstance(bounds, Mapping):
            maximum = _vec3(bounds.get("max"), (center[0], 2.0, center[2] + 4.0))
            return [center[0], min(maximum[1], 1.8), maximum[2] - 0.25]
        return [center[0], 1.7, center[2] + 4.0]

    def _subject_position(
        self,
        scene: Mapping[str, Any],
        shot: Mapping[str, Any],
        overrides: Mapping[str, Any],
    ) -> list[float]:
        for value in (
            overrides.get("subject"),
            overrides.get("subject_pos"),
            shot.get("subject_position"),
            shot.get("primary_subject_position"),
        ):
            if isinstance(value, (list, tuple)) and len(value) >= 3:
                return _vec3(value, self._scene_center(scene))
        subject_id = str(
            shot.get(
                "primary_subject",
                shot.get("subject", shot.get("speaker", "")),
            )
        )
        actor_positions = shot.get("actor_positions")
        if isinstance(actor_positions, Mapping) and subject_id in actor_positions:
            position = _vec3(actor_positions[subject_id], self._scene_center(scene))
            position[1] += float(shot.get("subject_height_m", 1.7)) * 0.82
            return position
        event_subject = shot.get("event_subject", shot.get("prop_event"))
        if isinstance(event_subject, Mapping) and isinstance(
            event_subject.get("position"), (list, tuple)
        ):
            return _vec3(event_subject["position"], self._scene_center(scene))
        cameras = shot.get("cameras")
        if isinstance(cameras, list) and cameras and isinstance(cameras[0], Mapping):
            look = cameras[0].get("look_at")
            if isinstance(look, (list, tuple)):
                return _vec3(look, self._scene_center(scene))
        anchors = scene.get("anchors", {})
        if isinstance(anchors, Mapping):
            hero = anchors.get("hero_activity")
            if isinstance(hero, Mapping) and isinstance(hero.get("pos"), (list, tuple)):
                position = _vec3(hero["pos"], self._scene_center(scene))
                position[1] = max(position[1], 1.4)
                return position
        return self._scene_center(scene)

    @staticmethod
    def _rim_direction(camera: list[float], subject: list[float]) -> list[float]:
        horizontal = [camera[0] - subject[0], -0.2, camera[2] - subject[2]]
        return _normalize(horizontal, (0.27, -0.19, -0.94))

    @staticmethod
    def _accent_target(
        scene: Mapping[str, Any], shot: Mapping[str, Any], overrides: Mapping[str, Any]
    ) -> list[float] | None:
        explicit = overrides.get("accent_target", shot.get("accent_target"))
        if isinstance(explicit, (list, tuple)) and len(explicit) >= 3:
            return _vec3(explicit, (0.0, 1.0, 0.0))
        event_subject = shot.get("event_subject", shot.get("prop_event"))
        if isinstance(event_subject, Mapping) and isinstance(
            event_subject.get("position"), (list, tuple)
        ):
            return _vec3(event_subject["position"], (0.0, 1.0, 0.0))
        for prop in scene.get("hero_props", []):
            if isinstance(prop, Mapping) and bool(prop.get("accent", False)):
                position = _vec3(prop.get("pos"), (0.0, 0.0, 0.0))
                size = _vec3(prop.get("size"), (1.0, 1.0, 1.0))
                position[1] += size[1] * 0.6
                return position
        return None

    @staticmethod
    def _practicals(
        scene: Mapping[str, Any],
        preset: Mapping[str, Any],
        *,
        normal_color: str,
    ) -> list[dict[str, Any]]:
        defaults = preset.get("practical_defaults", [])
        default_list = defaults if isinstance(defaults, list) else []
        result: list[dict[str, Any]] = []
        fixtures = scene.get("practical_fixtures", [])
        if not isinstance(fixtures, list):
            return result
        for index, fixture in enumerate(fixtures[:4]):
            if not isinstance(fixture, Mapping):
                continue
            default = (
                default_list[index % len(default_list)]
                if default_list and isinstance(default_list[index % len(default_list)], Mapping)
                else {}
            )
            role = str(fixture.get("role", "normal")).lower()
            color = fixture.get("color", default.get("color", normal_color))
            if role == "state":
                color = normal_color
            visual_kind = str(fixture.get("kind", "strip")).lower()
            light_kind = str(
                fixture.get(
                    "light_kind",
                    "spot" if visual_kind in {"spot", "spot_can"} else "omni",
                )
            ).lower()
            item: dict[str, Any] = {
                "id": str(fixture.get("id", f"fixture_{index}")),
                "pos": _vec3(fixture.get("pos", fixture.get("position")), (0.0, 3.0, 0.0)),
                "kind": light_kind,
                "color": str(color),
                "energy": float(fixture.get("energy", default.get("energy", 0.5))),
                "range": float(fixture.get("range", 5.5)),
                "role": role,
                "shadow": bool(fixture.get("shadow", False)),
            }
            if light_kind == "spot":
                item["dir"] = _normalize(
                    fixture.get("dir", fixture.get("normal")),
                    (0.0, -1.0, 0.0),
                )
                item["angle"] = float(fixture.get("angle", 52.0))
            result.append(item)
        return result

    @staticmethod
    def _base_role_overrides(overrides: Mapping[str, Any]) -> dict[str, Any]:
        accepted = {
            "ambient",
            "key",
            "fill",
            "rim",
            "practical_defaults",
            "background_light",
            "accent_light",
            "fog",
            "tonemap",
            "grade",
        }
        result: dict[str, Any] = {}
        for key in accepted:
            if key in overrides:
                result[key] = copy.deepcopy(overrides[key])
        if isinstance(overrides.get("background"), Mapping):
            result["background_light"] = copy.deepcopy(overrides["background"])
        if isinstance(overrides.get("accent"), Mapping):
            result["accent_light"] = copy.deepcopy(overrides["accent"])
        return result

    def _build_rig(
        self,
        *,
        scene: Mapping[str, Any],
        shot: Mapping[str, Any],
        overrides: Mapping[str, Any],
        preset_id: str,
        locked_key_direction: list[float],
        normal_color: str,
        alert_active: bool,
    ) -> dict[str, Any]:
        preset = _deep_merge(
            self.presets[preset_id],
            self._base_role_overrides(overrides),
        )
        ambient = copy.deepcopy(preset.get("ambient", {}))
        ambient["energy"] = round(
            _clamp(float(ambient.get("energy", 0.18)), AMBIENT_MIN, AMBIENT_MAX),
            4,
        )
        key = copy.deepcopy(preset["key"])
        key["dir"] = list(locked_key_direction)
        fill = copy.deepcopy(preset["fill"])
        camera = self._camera_position(scene, shot, overrides)
        subject = self._subject_position(scene, shot, overrides)
        rim = copy.deepcopy(preset["rim"])
        rim["dir"] = self._rim_direction(camera, subject)
        rim["aim"] = {
            "camera": list(camera),
            "subject": list(subject),
            "mode": "camera_relative_separation",
        }
        practicals = self._practicals(
            scene,
            preset,
            normal_color=normal_color,
        )
        background = copy.deepcopy(preset["background_light"])
        accent = copy.deepcopy(preset["accent_light"])
        fog = copy.deepcopy(preset.get("fog", {}))
        close_fog_off = _shot_type(shot) in CLOSE_FOG_OFF_TYPES
        if close_fog_off:
            fog["enabled"] = False
            fog["density"] = 0.0
            fog["energy"] = 0.0
        tonemap = copy.deepcopy(preset.get("tonemap", {}))
        grade = copy.deepcopy(preset.get("grade", {}))

        rig: dict[str, Any] = {
            # Runtime selector consumed by apply_shot_rig/update_shot_rig.
            "preset": preset_id,
            "preset_id": preset_id,
            "ambient": ambient,
            "key": key,
            "fill": fill,
            "rim": rim,
            "practicals": practicals,
            # Runtime names plus concise role aliases requested by the planner contract.
            "background_light": copy.deepcopy(background),
            "accent_light": copy.deepcopy(accent),
            "background": background,
            "accent": accent,
            "fog": fog,
            "fog_enabled": bool(fog.get("enabled", False)),
            "tonemap": tonemap,
            "grade": grade,
            "alert": alert_active,
            "alert_active": alert_active,
            "shot_type": _shot_type(shot),
            "camera": camera,
            "subject": subject,
            "key_unlock": False,
        }
        accent_target = self._accent_target(scene, shot, overrides)
        if accent_target is not None:
            rig["accent_target"] = accent_target
        else:
            rig["accent"]["energy"] = 0.0
            rig["accent_light"]["energy"] = 0.0

        # The red-alert swatch is a semantic state, never neutral decoration.
        if not alert_active and preset_id != "red_alert":
            rig = _replace_alert_red(rig, normal_color)
        return rig

    def plan_scene_lighting(
        self,
        scene_spec: Any,
        shots: Iterable[Mapping[str, Any]],
        style_bible: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        scene = self._set_document(scene_spec)
        style = dict(style_bible or {})
        palette = style.get("palette", {})
        if not isinstance(palette, Mapping):
            palette = {}
        normal_color = str(palette.get("accent_normal", NORMAL_CYAN))

        base_raw = scene.get(
            "lighting_profile",
            scene.get("lighting_preset", DEFAULT_PRESET_ID),
        )
        base_preset_id = self._resolve_preset_id(base_raw)
        base_preset = self.presets[base_preset_id]
        scene_lighting = scene.get("lighting", {})
        if not isinstance(scene_lighting, Mapping):
            scene_lighting = {}
        scene_rig_overrides = scene.get("lighting_rig", {})
        if not isinstance(scene_rig_overrides, Mapping):
            scene_rig_overrides = {}
        scene_key = {}
        if isinstance(scene_lighting.get("key"), Mapping):
            scene_key = dict(scene_lighting["key"])
        if isinstance(scene_rig_overrides.get("key"), Mapping):
            scene_key = _deep_merge(scene_key, scene_rig_overrides["key"])
        key_direction = _normalize(
            scene_key.get("dir", base_preset["key"].get("dir")),
            (-0.45, -0.78, 0.42),
        )

        scene_overrides = _deep_merge(
            self._base_role_overrides(scene_lighting),
            self._base_role_overrides(scene_rig_overrides),
        )
        scene_alert = (
            base_preset_id == "red_alert"
            or str(scene.get("current_state", "")).lower() in {"alert", "red_alert", "alarm"}
        )
        scene_rig = self._build_rig(
            scene=scene,
            shot={"shot_type": "scene"},
            overrides=scene_overrides,
            preset_id=base_preset_id,
            locked_key_direction=key_direction,
            normal_color=normal_color,
            alert_active=scene_alert,
        )

        planned_shots: list[dict[str, Any]] = []
        by_shot: dict[str, dict[str, Any]] = {}
        shot_iterable = shots.values() if isinstance(shots, Mapping) else shots
        for index, raw_shot in enumerate(shot_iterable):
            shot = dict(raw_shot)
            overrides = self._shot_overrides(shot)
            explicit_preset = overrides.get(
                "preset",
                overrides.get(
                    "profile",
                    shot.get("lighting_preset", base_preset_id),
                ),
            )
            preset_id = self._resolve_preset_id(explicit_preset)
            alarm = self._is_alarm_beat(shot, overrides)
            if alarm:
                preset_id = "red_alert"
            alert_active = preset_id == "red_alert" or alarm
            rig = self._build_rig(
                scene=scene,
                shot=shot,
                overrides=overrides,
                preset_id=preset_id,
                locked_key_direction=key_direction,
                normal_color=normal_color,
                alert_active=alert_active,
            )
            shot_id = str(shot.get("id", shot.get("beat_id", f"shot_{index}")))
            rig["shot_id"] = shot_id
            rig["shot_lighting"] = copy.deepcopy(rig)
            planned_shots.append(rig)
            by_shot[shot_id] = copy.deepcopy(rig)

        plan = {
            "version": 1,
            "scene_id": str(
                scene.get("set_id", scene.get("scene_type", "scene"))
            ),
            "preset_id": base_preset_id,
            "loaded_presets": list(self.preset_ids),
            "key_direction": key_direction,
            "scene_rig": scene_rig,
            "lighting_rig": copy.deepcopy(scene_rig),
            "shots": planned_shots,
            "by_shot": by_shot,
        }
        return plan

    def audit_lighting_plan(self, plan: Mapping[str, Any]) -> dict[str, Any]:
        issues: list[str] = []
        ambient_violations: list[str] = []
        key_direction_violations: list[str] = []
        fog_violations: list[str] = []
        red_violations: list[str] = []
        role_violations: list[str] = []

        expected_key = _normalize(
            plan.get("key_direction"),
            (-0.45, -0.78, 0.42),
        )
        rigs: list[tuple[str, Mapping[str, Any]]] = []
        scene_rig = plan.get("scene_rig")
        if isinstance(scene_rig, Mapping):
            rigs.append(("scene", scene_rig))
        for index, rig in enumerate(plan.get("shots", [])):
            if isinstance(rig, Mapping):
                rigs.append((str(rig.get("shot_id", f"shot_{index}")), rig))

        for rig_id, rig in rigs:
            ambient = rig.get("ambient", {})
            energy = (
                float(ambient.get("energy", -1.0))
                if isinstance(ambient, Mapping)
                else -1.0
            )
            if not AMBIENT_MIN <= energy <= AMBIENT_MAX:
                ambient_violations.append(rig_id)

            key = rig.get("key", {})
            actual_key = _normalize(
                key.get("dir") if isinstance(key, Mapping) else None,
                expected_key,
            )
            if any(
                abs(actual_key[index] - expected_key[index]) > 1e-5
                for index in range(3)
            ):
                key_direction_violations.append(rig_id)

            missing_roles = [role for role in ROLE_KEYS if role not in rig]
            if missing_roles:
                role_violations.append(f"{rig_id}:{','.join(missing_roles)}")

            if (
                str(rig.get("shot_type", "")).lower() in CLOSE_FOG_OFF_TYPES
                and (
                    bool(rig.get("fog_enabled", True))
                    or bool(
                        rig.get("fog", {}).get("enabled", True)
                        if isinstance(rig.get("fog"), Mapping)
                        else True
                    )
                )
            ):
                fog_violations.append(rig_id)

            alert_allowed = (
                str(rig.get("preset_id", "")).lower() == "red_alert"
                or bool(rig.get("alert_active", False))
            )
            if _contains_alert_red(rig) and not alert_allowed:
                red_violations.append(rig_id)

        loaded = set(str(item) for item in plan.get("loaded_presets", []))
        missing_presets = sorted(EXPECTED_PRESET_IDS - loaded)
        if missing_presets:
            issues.append("missing lighting presets: " + ", ".join(missing_presets))
        if ambient_violations:
            issues.append("ambient energy outside [0.12, 0.25]: " + ", ".join(ambient_violations))
        if key_direction_violations:
            issues.append("scene key direction changed: " + ", ".join(key_direction_violations))
        if fog_violations:
            issues.append("close-up fog left enabled: " + ", ".join(fog_violations))
        if red_violations:
            issues.append("alert red used outside alarm state: " + ", ".join(red_violations))
        if role_violations:
            issues.append("missing six-role fields: " + ", ".join(role_violations))
        return {
            "valid": not issues,
            "issues": issues,
            "presets_loaded": len(loaded),
            "missing_presets": missing_presets,
            "ambient_violations": ambient_violations,
            "key_direction_locked": not key_direction_violations,
            "key_direction_violations": key_direction_violations,
            "close_up_fog_off": not fog_violations,
            "fog_violations": fog_violations,
            "red_discipline": not red_violations,
            "red_violations": red_violations,
            "six_roles_complete": not role_violations,
            "role_violations": role_violations,
        }


def plan_scene_lighting(
    scene_spec: Any,
    shots: Iterable[Mapping[str, Any]],
    style_bible: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return LightingDirector().plan_scene_lighting(scene_spec, shots, style_bible)


def audit_lighting_plan(plan: Mapping[str, Any]) -> dict[str, Any]:
    return LightingDirector().audit_lighting_plan(plan)


load_all_presets = load_lighting_presets
CinematicLightingDirector = LightingDirector

