#!/usr/bin/env python3
"""Layered cinematic set specifications for the M7 Godot set assembler.

The dictionaries produced here intentionally mirror
``godot3d/player/cinematic/set_assembler.gd``.  Procedural geometry uses only
module kinds understood by that script; optional Kenney GLBs are supplementary
dressing and always have a procedural fallback around them.
"""
from __future__ import annotations

import copy
import heapq
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping

from renderer.scene_layout import (
    DEFAULT_ACTOR_RADIUS_M,
    ObstacleAABB,
    _oriented_corners_2d,
    _polys_overlap_2d,
)

ROOT = Path(__file__).resolve().parents[2]
ASSET_ROOTS: tuple[Path, ...] = (
    ROOT / "assets" / "normalized" / "kenney_space_station_kit",
    ROOT / "assets" / "normalized" / "kenney_factory_kit",
    ROOT / "media" / "assets3d" / "cc0" / "kenney_space_kit",
)

CORE_SCIFI_SETS: tuple[str, ...] = (
    "corridor",
    "med_lab",
    "command_deck",
    "anomaly_bay",
)
SUPPORTED_SET_TYPES: tuple[str, ...] = CORE_SCIFI_SETS + (
    "observation_bay",
    "urban_office",
    "ancient_ruins",
)
SET_ALIASES = {"observation_bay": "anomaly_bay"}

NORMAL_CYAN = "#44C8E2"
ALERT_RED = "#EF4237"
COOL_DARK = "#141D29"
COOL_STEEL = "#344554"
MID_STEEL = "#79858F"
CLINICAL_LIGHT = "#C6D6DC"

ASSEMBLER_OBSTACLE_KINDS = frozenset(
    {
        "console_desk",
        "medical_bed",
        "holo_table",
        "anomaly_core",
        "pillar_beveled",
        "crate_beveled",
        "generic_box",
        "glb_prop",
    }
)
CEILING_KINDS = frozenset({"ceiling_baffle", "light_trough"})


def _r3(values: Iterable[float], digits: int = 3) -> list[float]:
    return [round(float(value), digits) for value in values]


def _module(
    module_id: str,
    kind: str,
    pos: Iterable[float],
    size: Iterable[float],
    *,
    yaw_deg: float = 0.0,
    material: str = "painted_metal",
    obstacle: bool = False,
    mount: str = "floor",
    **extra: Any,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "id": module_id,
        "kind": kind,
        "pos": _r3(pos),
        "size": _r3(size),
        "yaw_deg": round(float(yaw_deg), 2),
        "material": material,
        "obstacle": bool(obstacle),
        "mount": mount,
    }
    result.update(extra)
    return result


def _fixture(
    fixture_id: str,
    pos: Iterable[float],
    size: Iterable[float],
    *,
    kind: str = "strip",
    direction: Iterable[float] = (0.0, -1.0, 0.0),
    role: str = "normal",
    color: str | None = None,
    energy: float = 0.5,
    range_m: float = 5.5,
    light_kind: str = "omni",
    angle: float = 52.0,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "id": fixture_id,
        "kind": kind,
        "pos": _r3(pos),
        "size": _r3(size),
        "dir": _r3(direction, 4),
        "role": role,
        "energy": round(float(energy), 3),
        "range": round(float(range_m), 3),
        "light_kind": light_kind,
        "angle": round(float(angle), 2),
        "shadow": False,
        "mount": "ceiling" if float(list(pos)[1]) > 2.5 else "wall",
    }
    if color:
        result["color"] = color
    return result


def _anchor(
    anchor_id: str,
    pos: Iterable[float],
    *,
    role: str,
    facing_yaw_deg: float,
    zone: str,
) -> dict[str, Any]:
    return {
        "id": anchor_id,
        "pos": _r3(pos),
        "role": role,
        "facing_yaw_deg": round(float(facing_yaw_deg), 2),
        "zone": zone,
    }


def _camera_zone(
    zone_id: str,
    position: Iterable[float],
    look_at: Iterable[float],
    tags: Iterable[str],
    *,
    radius: tuple[float, float, float] = (0.35, 0.25, 0.35),
) -> dict[str, Any]:
    pos = tuple(float(value) for value in position)
    return {
        "id": zone_id,
        "position": _r3(pos),
        "center": _r3(pos),
        "min": _r3((pos[0] - radius[0], pos[1] - radius[1], pos[2] - radius[2])),
        "max": _r3((pos[0] + radius[0], pos[1] + radius[1], pos[2] + radius[2])),
        "look_at": _r3(look_at),
        "preferred_look_xz": _r3((float(list(look_at)[0]), float(list(look_at)[2]))),
        "tags": list(tags),
    }


@dataclass
class CinematicSetSpec(Mapping[str, Any]):
    """Immutable-by-convention wrapper around a stage3d ``set`` dictionary."""

    scene_type: str
    _document: dict[str, Any]

    def to_stage3d_set(self, resolve_asset_paths: bool = False) -> dict[str, Any]:
        """Return a detached JSON-ready set block.

        Paths stay repository-relative by default because ``set_assembler.gd``
        resolves them against both ``godot3d/`` and its parent.  Absolute paths
        remain available for offline authoring tools.
        """
        result = copy.deepcopy(self._document)
        if resolve_asset_paths:
            for group in ("modules", "hero_props", "foreground_elements"):
                for item in result.get(group, []):
                    path = item.get("glb")
                    if path and not Path(str(path)).is_absolute():
                        item["glb"] = (ROOT / str(path)).resolve().as_posix()
        return result

    def __getitem__(self, key: str) -> Any:
        return self._document[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._document)

    def __len__(self) -> int:
        return len(self._document)

    def __getattr__(self, name: str) -> Any:
        if not name.startswith("_") and name in self._document:
            return self._document[name]
        raise AttributeError(name)


class CinematicSetDesigner:
    """Creates deterministic, assembler-ready architectural set documents."""

    def __init__(self, asset_roots: Iterable[Path | str] | None = None) -> None:
        self.asset_roots = tuple(Path(path) for path in (asset_roots or ASSET_ROOTS))
        self._asset_index = self._discover_assets()

    @staticmethod
    def supported_set_types() -> tuple[str, ...]:
        return SUPPORTED_SET_TYPES

    def _discover_assets(self) -> dict[str, str]:
        """Index known licensed Kenney GLBs without requiring any asset pack."""
        index: dict[str, str] = {}
        for root in self.asset_roots:
            if not root.is_dir():
                continue
            for path in sorted(root.rglob("*.glb")):
                key = path.name.lower()
                try:
                    stored = path.resolve().relative_to(ROOT.resolve()).as_posix()
                except ValueError:
                    stored = path.resolve().as_posix()
                index.setdefault(key, stored)
        return index

    @property
    def discovered_assets(self) -> dict[str, str]:
        return dict(self._asset_index)

    def _asset_module(
        self,
        module_id: str,
        candidates: Iterable[str],
        pos: Iterable[float],
        size: Iterable[float],
        *,
        yaw_deg: float = 0.0,
        obstacle: bool = False,
        mount: str = "integrated",
        material: str = "painted_metal",
    ) -> dict[str, Any] | None:
        for candidate in candidates:
            path = self._asset_index.get(candidate.lower())
            if path:
                return _module(
                    module_id,
                    "glb_prop",
                    pos,
                    size,
                    yaw_deg=yaw_deg,
                    material=material,
                    obstacle=obstacle,
                    mount=mount,
                    glb=path,
                    fit="box",
                    source_license="CC0-1.0 (Kenney)",
                )
        return None

    def design(self, scene_type: str, *, state: str = "normal") -> CinematicSetSpec:
        requested = str(scene_type).strip().lower()
        canonical = SET_ALIASES.get(requested, requested)
        if canonical not in CORE_SCIFI_SETS + ("urban_office", "ancient_ruins"):
            raise ValueError(
                f"Unsupported cinematic set {scene_type!r}; expected one of {SUPPORTED_SET_TYPES}"
            )
        builder = getattr(self, f"_build_{canonical}")
        document = builder(requested_scene_type=requested, state=state.strip().lower())
        return CinematicSetSpec(requested, document)

    build = design
    create_set = design
    design_set = design

    def to_stage3d_set(
        self,
        scene_type: str,
        *,
        state: str = "normal",
        resolve_asset_paths: bool = False,
    ) -> dict[str, Any]:
        return self.design(scene_type, state=state).to_stage3d_set(resolve_asset_paths)

    def _finish(
        self,
        *,
        requested_scene_type: str,
        canonical_type: str,
        bounds: tuple[tuple[float, float, float], tuple[float, float, float]],
        architecture: dict[str, Any],
        modules: list[dict[str, Any]],
        hero_props: list[dict[str, Any]],
        practicals: list[dict[str, Any]],
        foreground: list[dict[str, Any]],
        anchors: dict[str, dict[str, Any]],
        walk_paths: list[dict[str, Any]],
        camera_zones: list[dict[str, Any]],
        visual_signature: dict[str, Any],
        backdrop: dict[str, Any],
        lighting_profile: str,
        door: dict[str, Any],
        state: str = "normal",
    ) -> dict[str, Any]:
        room_min, room_max = bounds
        camera_bounds = {
            "min": _r3((room_min[0] + 0.4, 0.3, room_min[2] + 0.4)),
            "max": _r3((room_max[0] - 0.4, room_max[1] - 0.35, room_max[2] - 0.4)),
            "corridor_max_z": round(room_max[2] + float(door.get("corridor_depth", 0.0)) - 0.35, 3),
        }
        obstacles: list[dict[str, Any]] = []
        for group in (modules, hero_props, foreground):
            for item in group:
                if not bool(item.get("obstacle", False)) or item.get("instances"):
                    continue
                obstacle = _obstacle_from_item(item)
                if obstacle is not None:
                    obstacles.append(obstacle.to_dict())

        used_assets = sorted(
            {
                str(item["glb"])
                for group in (modules, hero_props, foreground)
                for item in group
                if item.get("glb")
            }
        )
        signature = copy.deepcopy(visual_signature)
        signature["canonical_set"] = canonical_type
        signature["licensed_glb_dressing"] = used_assets
        signature["asset_roots_checked"] = [
            path.resolve().as_posix() for path in self.asset_roots
        ]

        room = {"min": _r3(room_min), "max": _r3(room_max)}
        regions = [
            {
                key: copy.deepcopy(value)
                for key, value in zone.items()
                if key != "position"
            }
            for zone in camera_zones
        ]
        document: dict[str, Any] = {
            "scene_type": requested_scene_type,
            "set_id": canonical_type,
            "kind": architecture.get("kind", canonical_type),
            "current_state": state,
            "modules": modules,
            "hero_props": hero_props,
            "practical_fixtures": practicals,
            "foreground_elements": foreground,
            "architecture": architecture,
            "bounds": room,
            "room": copy.deepcopy(room),
            "camera_bounds": camera_bounds,
            "anchors": anchors,
            "standing_anchors": copy.deepcopy(anchors),
            "obstacles": obstacles,
            "walk_paths": walk_paths,
            "camera_zones": camera_zones,
            "camera_regions": regions,
            "visual_signature": signature,
            "backdrop": backdrop,
            "door": door,
            "doors": [copy.deepcopy(door)],
            "lighting_profile": lighting_profile,
            "lighting": {
                "fog": copy.deepcopy(signature.get("atmosphere", {}).get("fog", {})),
            },
        }
        states = signature.get("states")
        if isinstance(states, dict):
            document["state_definitions"] = copy.deepcopy(states)
        return document

    # ------------------------------------------------------------------ sets

    def _build_corridor(
        self, *, requested_scene_type: str, state: str
    ) -> dict[str, Any]:
        room_min, room_max = (-1.9, 0.0, -8.0), (1.9, 3.6, 8.0)
        ribs = [
            {"pos": [0.0, 0.0, z], "yaw_deg": 0.0}
            for z in (-6.6, -4.4, -2.2, 0.0, 2.2, 4.4, 6.6)
        ]
        modules = [
            _module(
                "heavy_rib_repeat",
                "structural_rib",
                (0.0, 0.0, 0.0),
                (3.8, 3.6, 0.42),
                obstacle=False,
                mount="shell",
                instances=ribs,
            ),
            _module(
                "deck_grate_run",
                "deck_grate",
                (0.0, 0.0, 0.0),
                (1.75, 0.05, 15.2),
                material="bare_metal",
                mount="floor",
            ),
            _module(
                "far_airlock",
                "recessed_door",
                (0.0, 0.0, -7.82),
                (1.65, 2.55, 0.38),
                obstacle=False,
                mount="wall",
            ),
            _module(
                "left_alcoves",
                "wall_panel_inset",
                (-1.86, 0.45, 0.0),
                (1.35, 1.75, 0.08),
                yaw_deg=90.0,
                obstacle=False,
                mount="wall",
                instances=[
                    {"pos": [-1.86, 0.45, z], "yaw_deg": 90.0}
                    for z in (-5.4, -1.0, 3.4)
                ],
            ),
            _module(
                "right_alcoves",
                "wall_panel_inset",
                (1.86, 0.5, 0.0),
                (1.15, 1.6, 0.08),
                yaw_deg=-90.0,
                obstacle=False,
                mount="wall",
                instances=[
                    {"pos": [1.86, 0.5, z], "yaw_deg": -90.0}
                    for z in (-3.3, 1.2, 5.1)
                ],
            ),
        ]
        for index, z in enumerate((-5.5, -1.8, 1.9, 5.6)):
            modules.append(
                _module(
                    f"cyan_trough_{index}",
                    "light_trough",
                    (0.0, 3.6, z),
                    (2.35, 0.28, 0.48),
                    obstacle=False,
                    mount="ceiling",
                    practical=False,
                )
            )
        asset = self._asset_module(
            "licensed_wall_terminal",
            ("computer-screen.glb", "desk_computerscreen.glb"),
            (-1.66, 0.92, 2.7),
            (0.38, 0.95, 0.55),
            yaw_deg=90.0,
            mount="wall",
        )
        if asset:
            modules.append(asset)

        hero_props = [
            _module(
                "security_console",
                "console_desk",
                (-1.48, 0.0, 1.8),
                (1.25, 1.05, 0.62),
                yaw_deg=90.0,
                obstacle=True,
                side_screen=False,
            )
        ]
        foreground = [
            _module(
                "foreground_conduit_pillar",
                "pillar_beveled",
                (1.55, 0.0, 5.15),
                (0.46, 3.35, 0.52),
                obstacle=True,
                accent=True,
            ),
            _module(
                "foreground_conduit_bundle",
                "conduit_bundle",
                (1.42, 2.85, 4.9),
                (2.0, 0.35, 0.35),
                yaw_deg=90.0,
                obstacle=False,
                mount="wall",
            ),
        ]
        practicals = [
            _fixture(
                f"corridor_pool_{index}",
                (0.0, 3.25, z),
                (1.8, 0.06, 0.18),
                role="normal",
                color=CLINICAL_LIGHT,
                energy=0.42,
                range_m=4.2,
                light_kind="spot",
                angle=48.0,
            )
            for index, z in enumerate((-5.5, -1.8, 1.9, 5.6))
        ]
        anchors = {
            "entry_threshold": _anchor(
                "entry_threshold", (0.0, 0.0, 6.7), role="entry", facing_yaw_deg=180.0, zone="entry"
            ),
            "hero_activity": _anchor(
                "hero_activity", (0.0, 0.0, -5.6), role="hero", facing_yaw_deg=0.0, zone="airlock"
            ),
            "workstation_operator": _anchor(
                "workstation_operator", (-0.68, 0.0, 1.8), role="operator", facing_yaw_deg=-90.0, zone="alcove"
            ),
            "dialogue_mark": _anchor(
                "dialogue_mark", (0.55, 0.0, -0.4), role="speaker", facing_yaw_deg=180.0, zone="transit"
            ),
        }
        return self._finish(
            requested_scene_type=requested_scene_type,
            canonical_type="corridor",
            bounds=(room_min, room_max),
            architecture={
                "kind": "ribbed_depth_corridor",
                "auto_dress": False,
                "dominant_axis": "z",
                "shell_profile": "heavy_beveled_ribs",
                "floor_profile": "central_grate",
            },
            modules=modules,
            hero_props=hero_props,
            practicals=practicals,
            foreground=foreground,
            anchors=anchors,
            walk_paths=[
                {
                    "id": "entry_to_airlock",
                    "from": "entry_threshold",
                    "to": "hero_activity",
                    "points": [[0.0, 6.7], [0.0, 1.0], [0.0, -5.6]],
                    "clearance_m": 0.9,
                }
            ],
            camera_zones=[
                _camera_zone("corridor_long_lens", (0.0, 1.75, 6.15), (0.0, 1.45, -5.6), ("establishing", "tracking")),
                _camera_zone("corridor_mid_angle", (0.82, 1.5, 2.7), (0.0, 1.45, -2.6), ("medium", "two_shot")),
                _camera_zone("corridor_reverse", (-0.78, 1.55, -3.3), (0.0, 1.4, 0.4), ("reaction", "close_up")),
            ],
            visual_signature={
                "silhouette": "compressed tunnel with seven massive ribs and a hard airlock closure",
                "silhouette_key": "ribbed_long_axis",
                "scale_m": [3.8, 3.6, 16.0],
                "palette": [COOL_DARK, COOL_STEEL, NORMAL_CYAN],
                "value_rhythm": "dark rib / cyan ceiling pool / dark bay repeated into haze",
                "foreground_midground_background": ["conduit pillar", "actor transit lane", "airlock closure"],
                "atmosphere": {
                    "description": "thin cool haze",
                    "fog": {"enabled": True, "color": COOL_DARK, "density": 0.012, "energy": 0.16},
                },
            },
            backdrop={},
            lighting_profile="low_key_suspense",
            door={"id": "entry_airlock", "wall": "back", "x": 0.0, "width": 1.65, "height": 2.55, "corridor_depth": 2.4},
            state=state,
        )

    def _build_med_lab(
        self, *, requested_scene_type: str, state: str
    ) -> dict[str, Any]:
        room_min, room_max = (-5.5, 0.0, -4.5), (5.5, 3.8, 4.5)
        modules = [
            _module("clinical_ceiling_field", "ceiling_baffle", (0.0, 3.8, -0.4), (7.6, 0.28, 4.8), material="matte_plastic", mount="ceiling"),
            _module("cabinet_left", "crate_beveled", (-5.0, 0.0, 0.7), (0.72, 2.15, 1.35), material="matte_plastic", obstacle=True),
            _module("cabinet_right", "crate_beveled", (5.0, 0.0, 0.8), (0.72, 2.15, 1.35), material="matte_plastic", obstacle=True),
            _module("bed_boom_post", "pillar_beveled", (2.25, 0.0, -1.7), (0.2, 2.85, 0.2), material="bare_metal", obstacle=False),
            _module("bed_boom_arm", "conduit_bundle", (1.7, 2.78, -1.7), (1.2, 0.22, 0.22), material="bare_metal", obstacle=False, mount="suspended"),
            _module("bed_boom_head", "light_trough", (1.35, 2.55, -0.75), (1.05, 0.16, 0.36), material="bare_metal", obstacle=False, mount="suspended", practical=False),
        ]
        boom_asset = self._asset_module(
            "licensed_articulated_boom",
            ("robot-arm-a.glb", "robot-arm-b.glb"),
            (2.15, 2.15, -1.55),
            (0.8, 1.05, 0.75),
            yaw_deg=145.0,
            mount="suspended",
        )
        if boom_asset:
            modules.append(boom_asset)
        hero_props = [
            _module("diagnostic_bed", "medical_bed", (1.35, 0.0, -0.75), (0.98, 0.92, 2.15), material="painted_metal", obstacle=True, accent=True),
            _module("telemetry_console", "console_desk", (-3.55, 0.0, -2.65), (1.85, 1.05, 0.86), material="matte_plastic", obstacle=True),
        ]
        foreground = [
            _module(
                "glass_partition",
                "generic_box",
                (-0.75, 0.0, -1.35),
                (0.08, 2.85, 3.1),
                material="glass",
                obstacle=False,
                mount="floor",
            ),
            _module(
                "partition_frame",
                "pillar_beveled",
                (-0.75, 0.0, 0.25),
                (0.16, 3.05, 0.18),
                material="bare_metal",
                obstacle=False,
            ),
        ]
        practicals = [
            _fixture("clinical_softbox_a", (-2.25, 3.45, -0.8), (2.8, 0.06, 0.42), color=CLINICAL_LIGHT, energy=0.46, range_m=5.8),
            _fixture("clinical_softbox_b", (2.35, 3.45, 1.4), (2.8, 0.06, 0.42), color=CLINICAL_LIGHT, energy=0.46, range_m=5.8),
            _fixture("bio_task_light", (1.35, 2.4, -0.75), (0.75, 0.08, 0.28), kind="spot_can", color=CLINICAL_LIGHT, energy=0.38, range_m=3.7, light_kind="spot", angle=38.0),
        ]
        anchors = {
            "entry_threshold": _anchor("entry_threshold", (0.0, 0.0, 3.55), role="entry", facing_yaw_deg=180.0, zone="entry"),
            "hero_activity": _anchor("hero_activity", (2.65, 0.0, -0.75), role="doctor", facing_yaw_deg=-90.0, zone="exam"),
            "exam_assistant": _anchor("exam_assistant", (0.05, 0.0, -0.55), role="assistant", facing_yaw_deg=90.0, zone="exam"),
            "workstation_operator": _anchor("workstation_operator", (-3.55, 0.0, -1.55), role="operator", facing_yaw_deg=180.0, zone="telemetry"),
        }
        return self._finish(
            requested_scene_type=requested_scene_type,
            canonical_type="med_lab",
            bounds=(room_min, room_max),
            architecture={
                "kind": "clinical_partitioned_volume",
                "auto_dress": False,
                "dominant_axis": "diagonal_exam",
                "surface_palette": [CLINICAL_LIGHT, MID_STEEL],
                "shell_profile": "clean_broad_planes",
            },
            modules=modules,
            hero_props=hero_props,
            practicals=practicals,
            foreground=foreground,
            anchors=anchors,
            walk_paths=[
                {
                    "id": "entry_to_exam",
                    "from": "entry_threshold",
                    "to": "hero_activity",
                    "points": [[0.0, 3.55], [2.8, 2.1], [2.65, -0.75]],
                    "clearance_m": 0.85,
                }
            ],
            camera_zones=[
                _camera_zone("lab_clean_wide", (0.0, 1.9, 3.2), (2.65, 1.45, -0.75), ("establishing", "wide")),
                _camera_zone("lab_partition_frame", (-1.55, 1.55, 2.1), (2.65, 1.45, -0.75), ("medium", "two_shot")),
                _camera_zone("lab_console_reverse", (-1.2, 1.5, -0.7), (-3.55, 1.4, -1.55), ("over_the_shoulder", "insert")),
            ],
            visual_signature={
                "silhouette": "bright asymmetric clinical volume split by a full-height glass plane",
                "silhouette_key": "glass_split_clinical",
                "scale_m": [11.0, 3.8, 9.0],
                "palette": [CLINICAL_LIGHT, MID_STEEL, NORMAL_CYAN],
                "value_rhythm": "broad light wall / translucent divider / cool steel instrument island",
                "foreground_midground_background": ["glass divider", "diagnostic bed", "clean cabinet wall"],
                "atmosphere": {"description": "filtered sterile air", "fog": {"enabled": False, "color": "#B4D0DC", "density": 0.0, "energy": 0.0}},
            },
            backdrop={},
            lighting_profile="soft_dialogue",
            door={"id": "lab_airlock", "wall": "back", "x": 0.0, "width": 1.7, "height": 2.5, "corridor_depth": 2.2},
            state=state,
        )

    def _build_command_deck(
        self, *, requested_scene_type: str, state: str
    ) -> dict[str, Any]:
        room_min, room_max = (-7.0, 0.0, -6.0), (7.0, 5.0, 6.0)
        modules = [
            _module("forward_viewport", "viewport_window", (0.0, 1.0, -5.84), (9.6, 2.9, 0.4), obstacle=False, mount="wall"),
            _module("upper_command_tier", "generic_box", (0.0, 0.0, -4.25), (11.2, 0.2, 3.15), material="matte_plastic", obstacle=False),
            _module("tier_grate_left", "deck_grate", (-3.5, 0.2, -3.8), (3.4, 0.05, 3.2), material="bare_metal", mount="platform"),
            _module("tier_grate_right", "deck_grate", (3.5, 0.2, -3.8), (3.4, 0.05, 3.2), material="bare_metal", mount="platform"),
        ]
        for ident, x, z in (
            ("column_fg_l", -5.7, 3.65),
            ("column_fg_r", 5.7, 3.65),
            ("column_bg_l", -5.9, -4.55),
            ("column_bg_r", 5.9, -4.55),
        ):
            modules.append(
                _module(ident, "pillar_beveled", (x, 0.0, z), (0.62, 4.8, 0.72), material="painted_metal", obstacle=True, accent=ident == "column_fg_l")
            )
        for ident, x, yaw in (("left_operator_console", -4.0, 18.0), ("right_operator_console", 4.0, -18.0)):
            modules.append(
                _module(ident, "console_desk", (x, 0.2, -3.2), (2.0, 1.05, 0.9), yaw_deg=yaw, obstacle=True, mount="platform")
            )
        for ident, x in (("licensed_helm_display", -4.0), ("licensed_tactical_display", 4.0)):
            asset = self._asset_module(
                ident,
                ("computer-wide.glb", "display-wall-wide.glb", "desk_computerscreen.glb"),
                (x, 1.35, -3.55),
                (1.35, 0.65, 0.28),
                mount="integrated",
            )
            if asset:
                modules.append(asset)
        hero_props = [
            _module("holo_tactical_table", "holo_table", (0.0, 0.0, -0.25), (2.2, 1.02, 2.2), material="painted_metal", obstacle=True, accent=True)
        ]
        foreground = [
            _module("foreground_header", "structural_rib", (0.0, 0.0, 3.8), (12.2, 4.7, 0.52), material="painted_metal", obstacle=False, mount="shell")
        ]
        practicals = [
            _fixture("deck_key_trough", (0.0, 4.55, 0.3), (4.2, 0.08, 0.4), color=CLINICAL_LIGHT, energy=0.5, range_m=7.5),
            _fixture("left_console_practical", (-4.0, 1.55, -3.0), (0.55, 0.22, 0.05), kind="panel", direction=(0.0, 0.25, 1.0), role="state", energy=0.32, range_m=3.4),
            _fixture("right_console_practical", (4.0, 1.55, -3.0), (0.55, 0.22, 0.05), kind="panel", direction=(0.0, 0.25, 1.0), role="state", energy=0.32, range_m=3.4),
        ]
        anchors = {
            "entry_threshold": _anchor("entry_threshold", (0.0, 0.0, 5.05), role="entry", facing_yaw_deg=180.0, zone="entry"),
            "hero_activity": _anchor("hero_activity", (0.0, 0.0, 1.55), role="commander", facing_yaw_deg=180.0, zone="command_table"),
            "command_north": _anchor("command_north", (0.0, 0.0, -1.85), role="officer", facing_yaw_deg=0.0, zone="command_table"),
            "left_operator": _anchor("left_operator", (-3.45, 0.0, -2.05), role="operator", facing_yaw_deg=198.0, zone="operator_tier"),
            "right_operator": _anchor("right_operator", (3.45, 0.0, -2.05), role="operator", facing_yaw_deg=162.0, zone="operator_tier"),
        }
        return self._finish(
            requested_scene_type=requested_scene_type,
            canonical_type="command_deck",
            bounds=(room_min, room_max),
            architecture={
                "kind": "grand_multi_tier_bridge",
                "auto_dress": False,
                "front_window": True,
                "dominant_axis": "viewport",
                "levels": [0.0, 0.2, 1.0],
                "shell_profile": "tall_columns_and_wide_header",
            },
            modules=modules,
            hero_props=hero_props,
            practicals=practicals,
            foreground=foreground,
            anchors=anchors,
            walk_paths=[
                {
                    "id": "entry_to_command",
                    "from": "entry_threshold",
                    "to": "hero_activity",
                    "points": [[0.0, 5.05], [0.0, 3.0], [0.0, 1.55]],
                    "clearance_m": 1.1,
                }
            ],
            camera_zones=[
                _camera_zone("deck_grand_wide", (0.0, 2.35, 4.75), (0.0, 1.45, -0.25), ("establishing", "wide"), radius=(0.55, 0.3, 0.45)),
                _camera_zone("deck_table_left", (-4.25, 1.6, 2.0), (0.0, 1.45, 1.55), ("two_shot", "medium")),
                _camera_zone("deck_viewport_reverse", (0.0, 1.7, -4.8), (0.0, 1.45, 1.55), ("close_up", "reaction")),
            ],
            visual_signature={
                "silhouette": "five-metre bridge volume with a panoramic aperture, tiered deck, and four tall columns",
                "silhouette_key": "tiered_viewport_bridge",
                "scale_m": [14.0, 5.0, 12.0],
                "palette": [COOL_DARK, "#3E5160", MID_STEEL],
                "value_rhythm": "dark foreground columns / steel-blue command island / bright star horizon",
                "foreground_midground_background": ["column portal", "holo command table", "viewport horizon"],
                "atmosphere": {"description": "clear conditioned command air", "fog": {"enabled": True, "color": COOL_DARK, "density": 0.006, "energy": 0.12}},
            },
            backdrop={
                "mode": "procedural",
                "sky_top": "#050A10",
                "horizon_color": "#263B4C",
                "star_density": 0.009,
                "horizon": 0.57,
                "planet": False,
                "distance": 18.0,
            },
            lighting_profile="cold_industrial",
            door={"id": "bridge_entry", "wall": "back", "x": 0.0, "width": 1.9, "height": 2.7, "corridor_depth": 2.8},
            state=state,
        )

    def _build_anomaly_bay(
        self, *, requested_scene_type: str, state: str
    ) -> dict[str, Any]:
        room_min, room_max = (-6.5, 0.0, -5.5), (6.5, 6.0, 5.5)
        modules = [
            _module("upper_gantry_frame", "structural_rib", (0.0, 0.0, -0.6), (9.2, 5.25, 0.55), material="painted_metal", obstacle=False, mount="shell"),
            _module("gantry_crossbeam", "structural_rib", (0.0, 0.0, -3.8), (10.8, 4.65, 0.42), material="painted_metal", obstacle=False, mount="shell"),
        ]
        for index, (x, z, yaw) in enumerate(((-1.25, -0.6, 0.0), (1.25, -0.6, 0.0), (0.0, -1.85, 90.0), (0.0, 0.65, 90.0))):
            modules.append(
                _module(
                    f"core_cooling_fin_{index}",
                    "pillar_beveled",
                    (x, 0.35, z),
                    (0.18, 2.75, 0.58),
                    yaw_deg=yaw,
                    material="bare_metal",
                    obstacle=False,
                    mount="integrated",
                )
            )
        for index, (x, z, yaw, length) in enumerate(
            (
                (-3.3, -0.45, 0.0, 4.4),
                (3.3, -0.45, 0.0, 4.4),
                (-1.7, 2.0, 35.0, 4.0),
                (1.9, 2.2, -35.0, 4.2),
            )
        ):
            modules.append(
                _module(
                    f"deck_power_conduit_{index}",
                    "conduit_bundle",
                    (x, 0.18, z),
                    (length, 0.34, 0.34),
                    yaw_deg=yaw,
                    material="bare_metal",
                    obstacle=False,
                    mount="deck",
                )
            )
        machine_asset = self._asset_module(
            "licensed_core_machine",
            ("machine-window.glb", "machine-fortified.glb", "machine_generatorlarge.glb"),
            (-4.9, 0.0, -3.65),
            (1.25, 2.0, 1.2),
            yaw_deg=25.0,
            obstacle=True,
            mount="floor",
        )
        if machine_asset:
            modules.append(machine_asset)
        hero_props = [
            _module(
                "hero_anomaly_core",
                "anomaly_core",
                (0.0, 0.0, -0.6),
                (2.2, 3.65, 2.2),
                material="painted_metal",
                obstacle=True,
                accent=True,
                module_slot=True,
            ),
            _module(
                "containment_console",
                "console_desk",
                (3.8, 0.0, 1.55),
                (1.9, 1.05, 0.9),
                yaw_deg=-35.0,
                material="painted_metal",
                obstacle=True,
            ),
        ]
        foreground = [
            _module(
                "foreground_cable_pillar",
                "pillar_beveled",
                (-5.45, 0.0, 3.55),
                (0.62, 5.25, 0.72),
                material="painted_metal",
                obstacle=True,
                accent=True,
            ),
            _module(
                "foreground_cable_bundle",
                "conduit_bundle",
                (-4.55, 4.35, 3.5),
                (2.2, 0.4, 0.4),
                material="bare_metal",
                obstacle=False,
                mount="wall",
            ),
            # Left-edge foreground for the layered bay still. Not an obstacle, so walk paths stay clear.
            _module(
                "foreground_left_frame_pillar",
                "pillar_beveled",
                (-1.57, 0.0, 3.80),
                (0.26, 3.35, 0.32),
                material="painted_metal",
                obstacle=False,
            ),
        ]
        practicals = [
            _fixture("core_state_light", (0.0, 2.05, -0.6), (0.22, 0.22, 0.22), kind="beacon", role="state", energy=0.6, range_m=5.4),
            _fixture("gantry_light_left", (-3.3, 5.2, -0.7), (1.8, 0.06, 0.2), role="normal", color=CLINICAL_LIGHT, energy=0.36, range_m=5.5),
            _fixture("gantry_light_right", (3.3, 5.2, -0.7), (1.8, 0.06, 0.2), role="normal", color=CLINICAL_LIGHT, energy=0.36, range_m=5.5),
        ]
        anchors = {
            "entry_threshold": _anchor("entry_threshold", (0.0, 0.0, 4.65), role="entry", facing_yaw_deg=180.0, zone="entry"),
            "hero_activity": _anchor("hero_activity", (0.0, 0.0, 1.25), role="scientist", facing_yaw_deg=180.0, zone="containment"),
            "core_west": _anchor("core_west", (-1.75, 0.0, -0.6), role="observer", facing_yaw_deg=90.0, zone="containment"),
            "workstation_operator": _anchor("workstation_operator", (3.18, 0.0, 3.05), role="operator", facing_yaw_deg=145.0, zone="console"),
        }
        alert_active = state in {"alert", "red_alert", "alarm"}
        states = {
            "normal": {
                "accent": NORMAL_CYAN,
                "emissive": NORMAL_CYAN,
                "lighting_preset": "cold_industrial",
                "screen_state": "normal",
            },
            "alert": {
                "accent": ALERT_RED,
                "emissive": ALERT_RED,
                "lighting_preset": "red_alert",
                "screen_state": "alert",
            },
        }
        return self._finish(
            requested_scene_type=requested_scene_type,
            canonical_type="anomaly_bay",
            bounds=(room_min, room_max),
            architecture={
                "kind": "high_containment_chamber",
                "auto_dress": False,
                "dominant_axis": "radial_core",
                "levels": [0.0, 3.8, 5.25],
                "shell_profile": "upper_gantry_and_core_frame",
            },
            modules=modules,
            hero_props=hero_props,
            practicals=practicals,
            foreground=foreground,
            anchors=anchors,
            walk_paths=[
                {
                    "id": "entry_to_core",
                    "from": "entry_threshold",
                    "to": "hero_activity",
                    "points": [[0.0, 4.65], [0.0, 3.0], [0.0, 1.25]],
                    "clearance_m": 1.0,
                },
                {
                    "id": "entry_to_operator",
                    "from": "entry_threshold",
                    "to": "workstation_operator",
                    "points": [[0.0, 4.65], [2.0, 4.0], [3.18, 3.05]],
                    "clearance_m": 0.85,
                },
            ],
            camera_zones=[
                _camera_zone("anomaly_entry_wide", (0.0, 2.1, 4.4), (0.0, 1.45, 1.25), ("establishing", "wide")),
                _camera_zone("anomaly_gantry_angle", (-3.8, 2.25, 3.4), (0.0, 1.45, 1.25), ("wide", "medium")),
                _camera_zone("anomaly_operator", (1.15, 1.55, 4.2), (3.18, 1.42, 3.05), ("over_the_shoulder", "insert")),
            ],
            visual_signature={
                "silhouette": "six-metre containment cathedral centered on an octagonal stepped core and upper gantry",
                "silhouette_key": "radial_octagonal_core",
                "scale_m": [13.0, 6.0, 11.0],
                "palette": [COOL_DARK, MID_STEEL, ALERT_RED if alert_active else NORMAL_CYAN],
                "value_rhythm": "dark cable foreground / luminous core ring / high gantry void",
                "foreground_midground_background": ["cable pillar", "anomaly core", "upper gantry"],
                "states": states,
                "atmosphere": {"description": "thin containment haze", "fog": {"enabled": True, "color": "#141D29" if not alert_active else "#2A1418", "density": 0.016, "energy": 0.16}},
            },
            backdrop={"mode": "procedural", "sky_top": "#080D12", "horizon_color": "#18232C", "star_density": 0.002, "planet": False},
            lighting_profile="red_alert" if alert_active else "cold_industrial",
            door={"id": "containment_entry", "wall": "back", "x": 0.0, "width": 1.9, "height": 2.7, "corridor_depth": 2.6},
            state="alert" if alert_active else "normal",
        )

    def _build_urban_office(
        self, *, requested_scene_type: str, state: str
    ) -> dict[str, Any]:
        room_min, room_max = (-5.0, 0.0, -4.0), (5.0, 3.2, 4.0)
        modules = [
            _module("window_wall", "viewport_window", (1.35, 0.85, -3.85), (5.4, 1.8, 0.3), material="glass", mount="wall"),
            _module("bookcase", "crate_beveled", (-4.5, 0.0, -1.9), (0.75, 2.45, 2.4), material="wood", obstacle=True),
            _module("storage_low", "crate_beveled", (4.35, 0.0, 1.5), (0.9, 0.9, 1.8), material="wood", obstacle=True),
        ]
        chair_asset = self._asset_module(
            "licensed_office_chair",
            ("chair-armrest.glb", "desk_chairarms.glb", "desk_chair.glb"),
            (-0.7, 0.0, -0.55),
            (0.65, 1.0, 0.65),
            yaw_deg=165.0,
            obstacle=False,
            material="fabric",
        )
        if chair_asset:
            modules.append(chair_asset)
        hero_props = [
            _module("executive_desk", "console_desk", (-0.7, 0.0, -1.25), (2.1, 1.02, 0.92), material="wood", obstacle=True, side_screen=False),
            _module("meeting_table", "holo_table", (2.2, 0.0, 0.65), (1.65, 0.82, 1.65), material="wood", obstacle=True),
        ]
        foreground = [
            _module("foreground_partition", "generic_box", (-3.1, 0.0, 2.7), (0.16, 2.6, 1.6), material="glass", obstacle=False)
        ]
        practicals = [
            _fixture("office_pendant", (2.2, 2.85, 0.65), (0.55, 0.18, 0.55), kind="bulb", color="#FFC48A", energy=0.6, range_m=5.0),
            _fixture("window_soft_source", (1.3, 2.4, -3.55), (2.4, 0.05, 0.12), direction=(0.0, -0.25, 1.0), color="#E7EEF1", energy=0.38, range_m=6.0, light_kind="spot"),
        ]
        anchors = {
            "entry_threshold": _anchor("entry_threshold", (0.0, 0.0, 3.15), role="entry", facing_yaw_deg=180.0, zone="entry"),
            "hero_activity": _anchor("hero_activity", (-0.7, 0.0, 0.0), role="executive", facing_yaw_deg=180.0, zone="desk"),
            "workstation_operator": _anchor("workstation_operator", (-0.7, 0.0, -0.1), role="operator", facing_yaw_deg=180.0, zone="desk"),
            "meeting_guest": _anchor("meeting_guest", (2.2, 0.0, 2.0), role="guest", facing_yaw_deg=180.0, zone="meeting"),
        }
        return self._finish(
            requested_scene_type=requested_scene_type,
            canonical_type="urban_office",
            bounds=(room_min, room_max),
            architecture={"kind": "asymmetric_urban_office", "auto_dress": False, "front_window": True, "dominant_axis": "window_to_desk"},
            modules=modules,
            hero_props=hero_props,
            practicals=practicals,
            foreground=foreground,
            anchors=anchors,
            walk_paths=[{"id": "entry_to_desk", "from": "entry_threshold", "to": "hero_activity", "points": [[0.0, 3.15], [-1.8, 1.4], [-0.7, 0.0]], "clearance_m": 0.8}],
            camera_zones=[
                _camera_zone("office_door_wide", (0.0, 1.7, 2.9), (-0.7, 1.4, 0.0), ("establishing", "wide")),
                _camera_zone("office_window_angle", (3.8, 1.55, 2.7), (-0.7, 1.4, 0.0), ("medium", "two_shot")),
                _camera_zone("office_desk_reverse", (-2.7, 1.5, -2.8), (-0.7, 1.4, 0.0), ("close_up", "reaction")),
            ],
            visual_signature={
                "silhouette": "low warm office with an offset window wall and glass entry partition",
                "silhouette_key": "offset_window_office",
                "scale_m": [10.0, 3.2, 8.0],
                "palette": ["#3A2E26", "#6A5E54", "#C6D6DC"],
                "value_rhythm": "bright window / warm desk island / dark shelving",
                "foreground_midground_background": ["glass partition", "desk", "window wall"],
                "atmosphere": {"description": "clear warm interior", "fog": {"enabled": False, "color": "#4A3A30", "density": 0.0, "energy": 0.0}},
            },
            backdrop={"mode": "procedural", "sky_top": "#283342", "horizon_color": "#72818D", "star_density": 0.0, "planet": False},
            lighting_profile="warm_interior",
            door={"id": "office_entry", "wall": "back", "x": 0.0, "width": 1.5, "height": 2.35, "corridor_depth": 1.8},
            state=state,
        )

    def _build_ancient_ruins(
        self, *, requested_scene_type: str, state: str
    ) -> dict[str, Any]:
        room_min, room_max = (-7.0, 0.0, -5.0), (7.0, 5.0, 5.0)
        modules = [
            _module("fallen_lintel", "structural_rib", (0.0, 0.0, -3.9), (8.5, 4.4, 0.7), material="stone", obstacle=False, mount="shell"),
            _module("ruin_column_l", "pillar_beveled", (-4.8, 0.0, -1.5), (1.05, 4.4, 1.05), material="stone", obstacle=True),
            _module("ruin_column_r", "pillar_beveled", (4.6, 0.0, -1.1), (1.15, 3.7, 1.15), material="stone", obstacle=True),
            _module("broken_plinth_l", "crate_beveled", (-5.4, 0.0, 2.7), (1.2, 1.1, 1.4), material="stone", obstacle=True),
            _module("broken_plinth_r", "crate_beveled", (5.3, 0.0, 2.5), (1.25, 0.75, 1.1), material="stone", obstacle=True),
        ]
        rock_asset = self._asset_module(
            "licensed_ruin_rocks",
            ("rocks_smalla.glb", "rocks.glb", "skip-rocks.glb"),
            (-3.2, 0.0, 3.2),
            (1.5, 0.75, 1.2),
            yaw_deg=20.0,
            obstacle=True,
            material="stone",
        )
        if rock_asset:
            modules.append(rock_asset)
        hero_props = [
            _module("ritual_altar", "generic_box", (0.0, 0.0, -1.0), (2.1, 0.82, 1.15), material="stone", obstacle=True, accent=True)
        ]
        foreground = [
            _module("foreground_arch_fragment", "pillar_beveled", (-6.5, 0.0, 3.8), (0.9, 4.7, 1.0), material="stone", obstacle=True)
        ]
        practicals = [
            _fixture("sun_opening", (-1.8, 4.65, -2.8), (1.8, 0.08, 0.4), direction=(0.35, -1.0, 0.3), color="#F4F7F8", energy=0.5, range_m=8.0, light_kind="spot", angle=42.0)
        ]
        anchors = {
            "entry_threshold": _anchor("entry_threshold", (0.0, 0.0, 4.15), role="entry", facing_yaw_deg=180.0, zone="entry"),
            "hero_activity": _anchor("hero_activity", (0.0, 0.0, 0.15), role="archaeologist", facing_yaw_deg=180.0, zone="altar"),
            "workstation_operator": _anchor("workstation_operator", (1.65, 0.0, -1.0), role="operator", facing_yaw_deg=-90.0, zone="altar"),
            "ruin_observer": _anchor("ruin_observer", (-2.0, 0.0, 1.0), role="observer", facing_yaw_deg=135.0, zone="court"),
        }
        return self._finish(
            requested_scene_type=requested_scene_type,
            canonical_type="ancient_ruins",
            bounds=(room_min, room_max),
            architecture={"kind": "broken_ancient_court", "auto_dress": False, "dominant_axis": "altar_to_fallen_lintel", "open_ceiling": True},
            modules=modules,
            hero_props=hero_props,
            practicals=practicals,
            foreground=foreground,
            anchors=anchors,
            walk_paths=[{"id": "entry_to_altar", "from": "entry_threshold", "to": "hero_activity", "points": [[0.0, 4.15], [0.0, 2.0], [0.0, 0.15]], "clearance_m": 1.0}],
            camera_zones=[
                _camera_zone("ruin_court_wide", (0.0, 2.15, 3.8), (0.0, 1.35, 0.15), ("establishing", "wide")),
                _camera_zone("ruin_column_frame", (-4.1, 1.65, 2.0), (0.0, 1.35, 0.15), ("medium", "two_shot")),
                _camera_zone("ruin_altar_reverse", (2.8, 1.55, -3.5), (0.0, 1.35, 0.15), ("close_up", "insert")),
            ],
            visual_signature={
                "silhouette": "open-roof stone court with mismatched broken columns and a fallen lintel",
                "silhouette_key": "broken_column_court",
                "scale_m": [14.0, 5.0, 10.0],
                "palette": ["#5C6B76", "#79858F", "#D5E0E6"],
                "value_rhythm": "sun shaft / matte stone mass / open sky gaps",
                "foreground_midground_background": ["arch fragment", "altar", "fallen lintel"],
                "atmosphere": {"description": "thin daylight dust", "fog": {"enabled": True, "color": "#D5E0E6", "density": 0.006, "energy": 0.2}},
            },
            backdrop={"mode": "procedural", "sky_top": "#7E929E", "horizon_color": "#D5E0E6", "star_density": 0.0, "planet": False},
            lighting_profile="daylight_natural",
            door={"id": "ruin_entry", "wall": "back", "x": 0.0, "width": 2.2, "height": 3.2, "corridor_depth": 0.8},
            state=state,
        )


def _obstacle_from_item(item: Mapping[str, Any]) -> ObstacleAABB | None:
    pos = item.get("pos", item.get("position"))
    size = item.get("obstacle_size", item.get("size"))
    if not isinstance(pos, (list, tuple)) or len(pos) < 3:
        return None
    if not isinstance(size, (list, tuple)) or len(size) < 3:
        return None
    x, y, z = (float(pos[0]), float(pos[1]), float(pos[2]))
    width, height, depth = (float(size[0]), float(size[1]), float(size[2]))
    yaw = float(item.get("yaw_deg", 0.0))
    corners = _oriented_corners_2d(x, z, width, depth, yaw)
    xs, zs = [point[0] for point in corners], [point[1] for point in corners]
    return ObstacleAABB(
        id=str(item.get("id", item.get("kind", "obstacle"))),
        kind=str(item.get("kind", "prop")),
        min_xyz=(min(xs), y, min(zs)),
        max_xyz=(max(xs), y + height, max(zs)),
        footprint_2d=corners,
    )


def _parse_bounds(spec: Mapping[str, Any]) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    bounds = spec.get("bounds") or spec.get("room") or {}
    return (
        tuple(float(value) for value in bounds.get("min", (-6.0, 0.0, -4.5)))[:3],
        tuple(float(value) for value in bounds.get("max", (6.0, 3.4, 4.5)))[:3],
    )


def _obstacles_from_spec(spec: Mapping[str, Any]) -> list[ObstacleAABB]:
    obstacles: list[ObstacleAABB] = []
    raw = spec.get("obstacles", [])
    if isinstance(raw, list) and raw:
        for index, item in enumerate(raw):
            if not isinstance(item, Mapping):
                continue
            lo, hi = item.get("min"), item.get("max")
            if isinstance(lo, (list, tuple)) and isinstance(hi, (list, tuple)) and len(lo) >= 3 and len(hi) >= 3:
                obstacles.append(
                    ObstacleAABB(
                        str(item.get("id", f"obstacle_{index}")),
                        str(item.get("kind", "prop")),
                        tuple(float(value) for value in lo[:3]),
                        tuple(float(value) for value in hi[:3]),
                    )
                )
        return obstacles
    for group_name in ("modules", "hero_props", "foreground_elements"):
        for item in spec.get(group_name, []):
            if isinstance(item, Mapping) and bool(item.get("obstacle", False)) and not item.get("instances"):
                obstacle = _obstacle_from_item(item)
                if obstacle:
                    obstacles.append(obstacle)
    return obstacles


def _point_clear(
    point: tuple[float, float],
    room_min: tuple[float, float, float],
    room_max: tuple[float, float, float],
    obstacles: list[ObstacleAABB],
    radius: float,
) -> bool:
    x, z = point
    if not (
        room_min[0] + radius <= x <= room_max[0] - radius
        and room_min[2] + radius <= z <= room_max[2] - radius
    ):
        return False
    return all(obstacle.distance_2d(x, z) >= radius for obstacle in obstacles)


def _find_walk_path(
    start: tuple[float, float],
    goal: tuple[float, float],
    room_min: tuple[float, float, float],
    room_max: tuple[float, float, float],
    obstacles: list[ObstacleAABB],
    clearance: float = 0.45,
    cell: float = 0.2,
) -> list[tuple[float, float]] | None:
    """A* over SceneLayout's exact obstacle distance representation."""
    nx = max(2, int(math.floor((room_max[0] - room_min[0]) / cell)))
    nz = max(2, int(math.floor((room_max[2] - room_min[2]) / cell)))

    def to_cell(point: tuple[float, float]) -> tuple[int, int]:
        return (
            max(0, min(nx - 1, int((point[0] - room_min[0]) / cell))),
            max(0, min(nz - 1, int((point[1] - room_min[2]) / cell))),
        )

    def to_world(node: tuple[int, int]) -> tuple[float, float]:
        return (
            room_min[0] + (node[0] + 0.5) * cell,
            room_min[2] + (node[1] + 0.5) * cell,
        )

    def nearest_free(node: tuple[int, int]) -> tuple[int, int] | None:
        candidates = [
            (math.hypot(dx, dz), (node[0] + dx, node[1] + dz))
            for dx in range(-4, 5)
            for dz in range(-4, 5)
            if 0 <= node[0] + dx < nx and 0 <= node[1] + dz < nz
        ]
        for _, candidate in sorted(candidates):
            if _point_clear(to_world(candidate), room_min, room_max, obstacles, clearance):
                return candidate
        return None

    start_cell, goal_cell = nearest_free(to_cell(start)), nearest_free(to_cell(goal))
    if start_cell is None or goal_cell is None:
        return None
    frontier: list[tuple[float, tuple[int, int]]] = [(0.0, start_cell)]
    previous: dict[tuple[int, int], tuple[int, int]] = {}
    cost = {start_cell: 0.0}
    while frontier:
        _, current = heapq.heappop(frontier)
        if current == goal_cell:
            path = [to_world(current)]
            while current in previous:
                current = previous[current]
                path.append(to_world(current))
            return list(reversed(path))
        for dx, dz, step in (
            (-1, 0, 1.0),
            (1, 0, 1.0),
            (0, -1, 1.0),
            (0, 1, 1.0),
            (-1, -1, 1.414),
            (-1, 1, 1.414),
            (1, -1, 1.414),
            (1, 1, 1.414),
        ):
            nxt = (current[0] + dx, current[1] + dz)
            if not (0 <= nxt[0] < nx and 0 <= nxt[1] < nz):
                continue
            if not _point_clear(to_world(nxt), room_min, room_max, obstacles, clearance):
                continue
            candidate_cost = cost[current] + step
            if candidate_cost < cost.get(nxt, math.inf):
                cost[nxt] = candidate_cost
                previous[nxt] = current
                heuristic = math.hypot(nxt[0] - goal_cell[0], nxt[1] - goal_cell[1])
                heapq.heappush(frontier, (candidate_cost + heuristic, nxt))
    return None


def _segment_intersects(
    start: tuple[float, float, float],
    end: tuple[float, float, float],
    obstacle: ObstacleAABB,
    *,
    end_trim_m: float = 0.35,
) -> bool:
    delta = tuple(end[index] - start[index] for index in range(3))
    length = math.sqrt(sum(value * value for value in delta))
    if length < 1e-6:
        return False
    t_limit = max(0.0, min(1.0, (length - end_trim_m) / length))
    t_min, t_max = 0.0, t_limit
    for axis in range(3):
        origin, direction = start[axis], delta[axis]
        lo, hi = obstacle.min_xyz[axis], obstacle.max_xyz[axis]
        if abs(direction) < 1e-8:
            if origin < lo or origin > hi:
                return False
            continue
        t1, t2 = (lo - origin) / direction, (hi - origin) / direction
        if t1 > t2:
            t1, t2 = t2, t1
        t_min, t_max = max(t_min, t1), min(t_max, t2)
        if t_min > t_max:
            return False
    return t_max >= 0.0 and t_min <= t_limit


def _as_document(set_spec: CinematicSetSpec | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(set_spec, CinematicSetSpec):
        return set_spec.to_stage3d_set()
    return copy.deepcopy(dict(set_spec))


def validate_set_layout(set_spec: CinematicSetSpec | Mapping[str, Any]) -> dict[str, Any]:
    """Validate grounding, collision, navigation, operator, and camera safety."""
    spec = _as_document(set_spec)
    room_min, room_max = _parse_bounds(spec)
    obstacles = _obstacles_from_spec(spec)
    issues: list[str] = []
    floating_props: list[str] = []
    overlapping_pairs: list[list[str]] = []
    out_of_bounds: list[str] = []
    actor_anchor_collisions: list[str] = []
    blocked_camera_zones: list[str] = []

    for group_name in ("modules", "hero_props", "foreground_elements"):
        for item in spec.get(group_name, []):
            if not isinstance(item, Mapping):
                continue
            pos = item.get("pos", item.get("position", [0.0, 0.0, 0.0]))
            if not isinstance(pos, (list, tuple)) or len(pos) < 3:
                issues.append(f"{group_name} item {item.get('id', '?')} has no 3D pos")
                continue
            mount = str(item.get("mount", "floor"))
            if mount == "floor" and abs(float(pos[1]) - room_min[1]) > 0.03:
                floating_props.append(str(item.get("id", "?")))

    for index, obstacle in enumerate(obstacles):
        if (
            obstacle.min_xyz[0] < room_min[0] - 1e-4
            or obstacle.max_xyz[0] > room_max[0] + 1e-4
            or obstacle.min_xyz[2] < room_min[2] - 1e-4
            or obstacle.max_xyz[2] > room_max[2] + 1e-4
            or obstacle.max_xyz[1] > room_max[1] + 0.05
        ):
            out_of_bounds.append(obstacle.id)
        for other in obstacles[index + 1 :]:
            if _polys_overlap_2d(obstacle.footprint_2d, other.footprint_2d, margin=0.04):
                overlapping_pairs.append([obstacle.id, other.id])

    anchors_raw = spec.get("anchors", {})
    anchors = anchors_raw if isinstance(anchors_raw, Mapping) else {}
    for anchor_id, anchor in anchors.items():
        if not isinstance(anchor, Mapping):
            continue
        pos = anchor.get("pos", [0.0, 0.0, 0.0])
        if not isinstance(pos, (list, tuple)) or len(pos) < 3:
            actor_anchor_collisions.append(str(anchor_id))
            continue
        if abs(float(pos[1]) - room_min[1]) > 0.03 or not _point_clear(
            (float(pos[0]), float(pos[2])),
            room_min,
            room_max,
            obstacles,
            DEFAULT_ACTOR_RADIUS_M,
        ):
            actor_anchor_collisions.append(str(anchor_id))

    entry = anchors.get("entry_threshold")
    hero = anchors.get("hero_activity")
    walk_path: list[tuple[float, float]] | None = None
    if isinstance(entry, Mapping) and isinstance(hero, Mapping):
        ep, hp = entry.get("pos", []), hero.get("pos", [])
        if len(ep) >= 3 and len(hp) >= 3:
            walk_path = _find_walk_path(
                (float(ep[0]), float(ep[2])),
                (float(hp[0]), float(hp[2])),
                room_min,
                room_max,
                obstacles,
            )
    walk_path_exists = walk_path is not None

    operator_anchors = [
        (anchor_id, anchor)
        for anchor_id, anchor in anchors.items()
        if isinstance(anchor, Mapping)
        and (
            str(anchor.get("role", "")).lower() == "operator"
            or "operator" in str(anchor_id).lower()
        )
    ]
    clear_operator_ids = [
        anchor_id for anchor_id, _ in operator_anchors if anchor_id not in actor_anchor_collisions
    ]
    operator_stance_clear = bool(clear_operator_ids)

    for zone in spec.get("camera_zones", []):
        if not isinstance(zone, Mapping):
            continue
        position = zone.get("position", zone.get("center"))
        look_at = zone.get("look_at")
        if not (
            isinstance(position, (list, tuple))
            and len(position) >= 3
            and isinstance(look_at, (list, tuple))
            and len(look_at) >= 3
        ):
            blocked_camera_zones.append(str(zone.get("id", "?")))
            continue
        camera = tuple(float(value) for value in position[:3])
        target = tuple(float(value) for value in look_at[:3])
        camera_clear = _point_clear(
            (camera[0], camera[2]), room_min, room_max, obstacles, 0.2
        )
        sightline_clear = not any(
            _segment_intersects(camera, target, obstacle, end_trim_m=0.45)
            for obstacle in obstacles
        )
        if not camera_clear or not sightline_clear:
            blocked_camera_zones.append(str(zone.get("id", "?")))

    signature = spec.get("visual_signature", {})
    visual_signature_complete = isinstance(signature, Mapping) and all(
        signature.get(key)
        for key in ("silhouette", "silhouette_key", "scale_m", "palette", "value_rhythm")
    )

    if floating_props:
        issues.append("floating props: " + ", ".join(floating_props))
    if overlapping_pairs:
        issues.append("prop overlaps: " + ", ".join("/".join(pair) for pair in overlapping_pairs))
    if out_of_bounds:
        issues.append("out-of-bounds props: " + ", ".join(out_of_bounds))
    if actor_anchor_collisions:
        issues.append("actor anchors collide: " + ", ".join(actor_anchor_collisions))
    if not walk_path_exists:
        issues.append("no clear entry-to-hero walk path")
    if not operator_stance_clear:
        issues.append("no clear operator stance")
    if blocked_camera_zones:
        issues.append("blocked camera sightlines: " + ", ".join(blocked_camera_zones))
    if not visual_signature_complete:
        issues.append("visual signature is incomplete")

    return {
        "valid": not issues,
        "issues": issues,
        "zero_floating_props": not floating_props,
        "floating_props": floating_props,
        "zero_overlaps": not overlapping_pairs,
        "overlapping_pairs": overlapping_pairs,
        "out_of_bounds_props": out_of_bounds,
        "actor_obstacle_clear": not actor_anchor_collisions,
        "actor_anchor_collisions": actor_anchor_collisions,
        "walk_path_exists": walk_path_exists,
        "walk_path_points": [_r3(point) for point in (walk_path or [])],
        "operator_stance_clear": operator_stance_clear,
        "clear_operator_anchors": clear_operator_ids,
        "camera_sightlines_clear": not blocked_camera_zones,
        "blocked_camera_zones": blocked_camera_zones,
        "visual_signature_complete": bool(visual_signature_complete),
        "visual_diversity": bool(visual_signature_complete),
    }


def validate_visual_diversity(
    set_specs: Iterable[CinematicSetSpec | Mapping[str, Any]],
) -> dict[str, Any]:
    """Verify the four core sets do not collapse into one tiled-room template."""
    documents = [_as_document(spec) for spec in set_specs]
    core: dict[str, dict[str, Any]] = {}
    for document in documents:
        canonical = str(
            document.get("set_id")
            or SET_ALIASES.get(str(document.get("scene_type", "")), document.get("scene_type", ""))
        )
        if canonical in CORE_SCIFI_SETS:
            core[canonical] = document
    missing = sorted(set(CORE_SCIFI_SETS) - set(core))
    silhouettes = [
        str(document.get("visual_signature", {}).get("silhouette_key", ""))
        for document in core.values()
    ]
    scales = [
        tuple(float(value) for value in document.get("visual_signature", {}).get("scale_m", []))
        for document in core.values()
    ]
    rhythms = [
        str(document.get("visual_signature", {}).get("value_rhythm", ""))
        for document in core.values()
    ]
    issues: list[str] = []
    if missing:
        issues.append("missing core sets: " + ", ".join(missing))
    if len(set(silhouettes)) != len(silhouettes):
        issues.append("duplicate architectural silhouette keys")
    if len(set(scales)) != len(scales):
        issues.append("duplicate spatial scales")
    if len(set(rhythms)) != len(rhythms):
        issues.append("duplicate value rhythms")
    return {
        "valid": not issues and len(core) == len(CORE_SCIFI_SETS),
        "issues": issues,
        "sets_checked": sorted(core),
        "unique_silhouettes": len(set(silhouettes)),
        "unique_scales": len(set(scales)),
        "unique_value_rhythms": len(set(rhythms)),
    }


def design_set(scene_type: str, *, state: str = "normal") -> CinematicSetSpec:
    return CinematicSetDesigner().design(scene_type, state=state)


build_set = design_set


def to_stage3d_set(
    scene_type: str,
    *,
    state: str = "normal",
    resolve_asset_paths: bool = False,
) -> dict[str, Any]:
    return design_set(scene_type, state=state).to_stage3d_set(resolve_asset_paths)


SetDesigner = CinematicSetDesigner
CinematicSet = CinematicSetSpec

