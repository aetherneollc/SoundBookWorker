#!/usr/bin/env python3
"""The director: a screenplay in, a finished pixel film out.

    python screenplay.py screenplays/<name>.json [--out DIR] [--voice moss|edge|none] [--no-render] [--only A-B]

A screenplay says who is in the story, where each sequence plays, and beat by beat what happens
and what is said over it (docs/PIXEL_SCREENPLAY.md). It never gives a pixel position, a frame count, a
camera or a sound. Those are decided here, the same way for every story:

  staging   where people stand comes from the place (landmarks, the parked car) and from each
            other (gun range, blade range, cover behind the car); positions carry over from beat
            to beat, so nobody jumps.
  timing    every action lasts as long as its animation, read from the character's own sheet;
            every shot lasts as long as its action and the line spoken over it.
  framing   a wide shot shows where everyone is, a pan follows a long walk, a tight shot is used
            when two people are close enough to share it, and a volley of shots opens on the
            shooter before it cuts to the whole street.
  light     headlamps are on only where the place is dark; a map shown at night is graded dark.
  fights    a shot, a cut or a blow is built around the frame on which it lands: the flash, the
            sparks, the sound and the other person's reaction all hang on that frame.
  sound     every landed frame gets its sound; the loud moments get a low boom under them.

The result goes through the same compiler, player and encoder as every other pixel film.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import shutil
from pathlib import Path

import music
import voice_lines
from cinematic_camera import direct_shot
from make_stage7_3min_films import _attach_drives, audio_report
from production_screenplay import production_play
from qc.auto_qc import audit_rendered_video
from render_night_stop import find_ffmpeg, find_godot
from render_pixel_story import render, validate_stage_v2
from spatial_solver import pairs_who_swap_sides
from story_grammar import compile_story

ROOT = Path(__file__).resolve().parent
LIBRARY = ROOT / "library"
OUT = ROOT / "output" / "screenplays"
FPS = 24
VIEW_W = 320                # the camera sees 320 scene pixels at zoom 1, 160 at zoom 2
CAR_WORDS = ("越野", "SUV", "suv", "轿跑", "跑车", "机车", "摩托", "皮卡", "卡车", "面包车", "车辆")
MAX_SHOT_SECONDS = 9         # a shot cannot hold the camera for longer than this
VIEW_H = 180                # and 180 down, 90 at zoom 2
CAMERA_Y = 140
HELD = 100000               # an anim_offset past any one-shot action: the track shows its last frame
LEAD, TAIL = 3, 6           # frames of picture before a line starts and after it ends
GUN_RANGE = 220             # how far apart two people with guns stand when the gun's kind does not say (weapons.json)
BLADE_RANGE = 104           # how far apart two people with blades stand before they close
BLADE_REACH = 35            # feet to feet as a blade lands, for a sheet that does not measure its own (reach_px)
DEPTH = 6                   # px the tip of a blade goes into the man it lands on
DASH = 6.0                  # px a frame someone covers lunging into reach or springing out of it
FOLLOW = 8                  # frames a cut is followed through when the next move comes straight after it
PARRY_SLIDE = 16            # px a blow that is blocked still drives the other man back
BLOCK_GAP = 14              # px further off a cut is thrown that is going to be blocked: the blades meet between the two
WIDE_MOST = 250             # the furthest apart two people are staged: both stay inside a wide shot
PORTRAIT_W = 180            # scene pixels the upright frame shows
# What the picture does on the frame a blow lands, by how hard it lands. stop: frames every figure
# is held still (hit-stop). amp, shake: how far the camera is knocked and for how many frames after
# the stop. burst: size of the burst at the point of contact. flash: (strength, frames) of light
# over the whole picture. frame: frames of black-and-white impact frame, with the camera brought
# in, for the blow that ends a fight.
IMPACT = {
    "tick": {"stop": 2, "amp": 2, "shake": 3, "burst": 11, "flash": None, "frame": 0},
    "clash": {"stop": 3, "amp": 3, "shake": 5, "burst": 15, "flash": (0.22, 2), "frame": 0},
    "graze": {"stop": 3, "amp": 3, "shake": 4, "burst": 12, "flash": None, "frame": 0},
    "hit": {"stop": 5, "amp": 5, "shake": 8, "burst": 18, "flash": (0.25, 2), "frame": 0},
    "kill": {"stop": 8, "amp": 8, "shake": 12, "burst": 26, "flash": None, "frame": 3},
    "shot": {"stop": 3, "amp": 4, "shake": 6, "burst": 14, "flash": None, "frame": 0},
    "shot_kill": {"stop": 6, "amp": 6, "shake": 10, "burst": 20, "flash": None, "frame": 2},
}
# A run of quick cuts (Director._string): of each cut only this many frames before and after the
# frame it lands on are played, and with each the attacker comes on a step and the other gives one.
QUICK_IN, QUICK_OUT, STRING_STEP = 4, 3, 16
FINISH_SPAN = 70            # frames the blow that settles a duel takes, about: it is begun this long before the words end
COVER_BEHIND_CAR = 106      # from the middle of the car to the spot behind its tail
COVER_TUCK = 16             # taking cover, he stands this far in from that spot, half behind the car
COVER_DY = -4               # and this far up the picture, so the car is drawn in front of him
HURRY = 1.5                 # a walk played this much faster stands in for a run the sheet does not have
LIMP, LIMP_LEG = 0.85, 0.7  # how much slower a wounded man walks
SHUFFLE = 1.2               # px a frame someone with no walk and no run drawn is moved, standing
PERSONAL = 58               # how far from someone a person stops who is sent to the very spot he stands on
ARMED_STANDOFF = 78         # feet to feet when either holds a weapon or stands ready: a lean and a blade clear the other body
LANE_APART = 14             # two people whose feet are no further apart than this up the picture share a lane
KNOCK = 4                   # px a blow moves a man whose flinch was drawn on the spot
WOUND_UP = {"head": 68, "shoulder": 57, "arm": 54, "chest": 50, "belly": 40, "leg": 22}   # px above the feet
GORE = {"behead": "head", "sever": "arm", "cleave": "waist"}      # result -> where the body is cut
# Voices of the speech engines by language: the narrator's, then the ones handed out to the cast.
VOICES = {
    "zh": {"narrator": "Weiguo", "m": ["Junhao", "Zhiming"], "f": ["Xiaoyu", "Yuewen", "Lingyu"]},
    "en": {"narrator": "Nathan", "m": ["Adam"], "f": ["Ava", "Bella"]},
    "ja": {"narrator": "Saki", "m": ["Saki"], "f": ["Saki"]},
    "ko": {"narrator": "Junhao", "m": ["Junhao"], "f": ["Xiaoyu"]},
}
ENGINE_LOOPS = ("suv_v8_loop", "moto_sport_loop", "moto_cruiser_loop", "jdm_turbo_loop")
ENGINE_UNDER_SCORE = 0.45   # how much of an engine loop's level is left when the film has a score
SOFT_ACTIONS = {"talk", "look_around", "alert_idle", "use", "pickup_low", "kneel_down"}
# Everyday things a person can pocket. Drawing a blade must not drop them on the street.
UTILITY_PROPS = {"phone_handset", "flashlight", "luopan", "talisman_paper"}
LINE_LIMIT = {"en": 96, "zh": 64, "ja": 64, "ko": 64}
EN_WORDS_PER_SEC = 2.8
_APPARITION = re.compile(r"妖|鬼|无脸|邪祟|怨灵|faceless|yao|ghost|demon|apparition|monster", re.I)
_ARMOR = re.compile(r"旗甲|盔甲|士兵|bannerman|armor|robot|仿生", re.I)
SHOT_MAX = 192              # the compiler's limit for the calm shot types
ACTOR_BBOX_W = 32           # horizontal body bounding box width in scene pixels
MAX_OCCLUSION_RATIO = 0.30  # maximum foreground occluder coverage ratio allowed over an actor
DEFAULT_RENDER_CONSTRAINTS = {
    "integer_scale": True,
    "zoom_filter": "nearest",
    "allow_zoom_without_closeup": False,
}
VISTA_MICRO_LANDMARKS = (
    "门灯", "红灯", "绿灯", "路灯", "门闩", "断门闩", "门座", "净水泵", "水泵",
    "滤芯箱", "滤芯", "油桶", "汽油桶", "铁梁", "加油泵", "岗亭", "灯笼",
    "门把手", "仪表盘", "方向盘", "开关", "阀门", "保险箱",
    "water pump", "filter case", "door lamp", "red light", "gate bar",
    "fuel pump", "explosive barrel",
)
STATIC_SHOT_ACTIONS = {"idle", "talk", "look_around", "alert_idle", "aim", "aim_rifle", "crouch_cover", "die"}


class ScreenplayError(ValueError):
    """The screenplay asks for something that cannot be staged."""


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def validate_vista_narration(
    scene_meta: dict,
    lines: list[str],
    other_landmarks: set[str] | None = None,
) -> str | None:
    """Check vista narration against a map's `shows` whitelist (and optional `forbids`).

    Returns an error description if the narration mentions a scene-specific landmark/prop not
    present on the overhead map, or None when valid (or when no `shows`/`forbids` is declared).
    """
    shows_raw = scene_meta.get("shows")
    forbids_raw = scene_meta.get("forbids")
    has_shows = isinstance(shows_raw, list) and any(str(item).strip() for item in shows_raw)
    has_forbids = isinstance(forbids_raw, list) and any(str(item).strip() for item in forbids_raw)
    if not has_shows and not has_forbids:
        return None
    shown_terms = [str(item).strip().lower() for item in (shows_raw or []) if str(item).strip()]
    candidates: set[str] = {str(item).strip() for item in (forbids_raw or []) if str(item).strip()}
    if has_shows:
        candidates.update(VISTA_MICRO_LANDMARKS)
        if other_landmarks:
            candidates.update(str(item).strip() for item in other_landmarks if str(item).strip())
    filtered: list[str] = []
    for kw in candidates:
        kw_l = kw.lower()
        if has_shows and any(kw_l == s or kw_l in s for s in shown_terms):
            continue
        filtered.append(kw)
    filtered.sort(key=len, reverse=True)
    scene_id = str(scene_meta.get("scene_id") or "<vista>")
    for raw_line in lines or []:
        text = str(raw_line or "")
        if not text:
            continue
        for kw in filtered:
            if kw.isascii():
                matched = bool(re.search(rf"\b{re.escape(kw)}\b", text, re.I))
            else:
                matched = kw in text
            if matched:
                return (
                    f"vista map {scene_id!r} does not show landmark/feature {kw!r} "
                    f"(allowed shows: {shows_raw or []})"
                )
    return None


def _extract_prop_state_size(
    prop_dir: Path,
    meta: dict,
    state_names: tuple[str, ...],
    *,
    top_level_keys: tuple[str, ...] = (),
    fallback_cell: bool = False,
) -> tuple[int, int] | None:
    """Read (width, height) for a prop state from prop.json or its image file, if declared."""
    for key in top_level_keys:
        val = meta.get(key)
        if isinstance(val, (list, tuple)) and len(val) >= 2 and int(val[0]) > 0 and int(val[1]) > 0:
            return int(val[0]), int(val[1])
    states = meta.get("states") or {}
    for name in state_names:
        spec = states.get(name)
        if not isinstance(spec, dict):
            continue
        for dim_key in ("size", "cell", "bbox"):
            val = spec.get(dim_key)
            if isinstance(val, (list, tuple)) and len(val) >= 2 and int(val[0]) > 0 and int(val[1]) > 0:
                return int(val[0]), int(val[1])
        img_name = spec.get("file")
        if isinstance(img_name, str) and img_name.strip():
            img_path = prop_dir / img_name
            if img_path.is_file():
                from PIL import Image
                with Image.open(img_path) as img:
                    frames = max(1, int(spec.get("frames", 1)))
                    w = max(1, round(img.width / frames))
                    h = max(1, img.height)
                    return w, h
        if "row" in spec:
            cell = meta.get("cell")
            sheet_path = prop_dir / "sheet.png"
            if (
                sheet_path.is_file()
                and isinstance(cell, (list, tuple))
                and len(cell) >= 2
                and int(cell[0]) > 0
                and int(cell[1]) > 0
            ):
                from PIL import Image
                cw, ch = int(cell[0]), int(cell[1])
                row = int(spec["row"])
                with Image.open(sheet_path) as sheet:
                    rgba = sheet.convert("RGBA")
                    if (row + 1) * ch <= rgba.height and cw <= rgba.width:
                        bbox = rgba.crop((0, row * ch, cw, (row + 1) * ch)).getbbox()
                        if bbox is not None:
                            return bbox[2] - bbox[0], bbox[3] - bbox[1]
    if fallback_cell:
        cell = meta.get("cell")
        if isinstance(cell, (list, tuple)) and len(cell) >= 2 and int(cell[0]) > 0 and int(cell[1]) > 0:
            return int(cell[0]), int(cell[1])
    return None


def validate_holdable_prop_size(
    prop_id: str,
    library: Path = LIBRARY,
    max_diff_ratio: float = 0.10,
) -> None:
    """For holdable props declaring both ground and held/carried image sizes, enforce <=10% diff."""
    prop_dir = Path(library) / "props" / prop_id
    meta_path = prop_dir / "prop.json"
    if not meta_path.is_file():
        return
    meta = _read(meta_path)
    if not meta.get("holdable"):
        return
    held_size = _extract_prop_state_size(
        prop_dir, meta, ("held", "carried"),
        top_level_keys=("held_size", "carried_size"),
        fallback_cell=False,
    )
    if held_size is None:
        return
    ground_size = _extract_prop_state_size(
        prop_dir, meta, ("ground", "default"),
        top_level_keys=("ground_size",),
        fallback_cell=True,
    )
    if ground_size is None:
        return
    gw, gh = ground_size
    hw, hh = held_size
    if gw <= 0 or gh <= 0 or hw <= 0 or hh <= 0:
        return
    if abs(hw - gw) / float(gw) > max_diff_ratio or abs(hh - gh) / float(gh) > max_diff_ratio:
        raise ScreenplayError(
            f"holdable prop {prop_id!r}: ground size {gw}x{gh} vs held size {hw}x{hh} "
            f"differs by more than {int(round(max_diff_ratio * 100))}%"
        )


def validate_cast_art_families(cast: dict[str, "Role"]) -> None:
    """Ensure roles declaring `art_family` in character.json do not mix distinct art families."""
    families: dict[str, list[str]] = {}
    for role_id, role in cast.items():
        family = str(role.doc.get("art_family") or "").strip()
        if not family:
            continue
        families.setdefault(family, []).append(f"{role_id}({role.char_id})")
    if len(families) > 1:
        names = list(families.keys())
        detail = ", ".join(f"{fam}: {', '.join(members)}" for fam, members in families.items())
        raise ScreenplayError(
            f"cast mixes incompatible art_family ({names[0]!r} vs {names[1]!r}): {detail}"
        )


WEAPONS = _read(ROOT / "weapons.json")
_ARMS: dict[str, dict] = {}


def arms_of(weapon: str | None) -> dict:
    """How a weapon is fought with (weapons.json): the values of its kind, with whatever the
    prop's own prop.json changes under "weapon". Nothing in hand is nothing."""
    if not weapon:
        return {}
    if weapon not in _ARMS:
        path = LIBRARY / "props" / weapon / "prop.json"
        own = (_read(path).get("weapon") or {}) if path.is_file() else {}
        kind = own.get("kind") or next((name for pattern, name in WEAPONS["match"] if re.search(pattern, weapon)),
                                       WEAPONS["fallback"])
        merged = {**WEAPONS["kinds"][kind], **own, "kind": kind}
        # A named weapon may set material (peachwood_sword) without changing kind. Kind stays
        # what `match` says, so peachwood_sword remains a sword and still carries peachwood.
        override = (WEAPONS.get("weapons") or {}).get(weapon) or {}
        if isinstance(override, dict):
            for key, value in override.items():
                if key != "kind":
                    merged[key] = value
        _ARMS[weapon] = merged
    return _ARMS[weapon]


def _sfx_exists_or_fallback(preferred: str, fallback: str) -> str:
    """Use the weapon-specific clip when it is already in the library, otherwise the clip fights
    already ship with. Staging must not name a wav that compile cannot copy."""
    preferred = str(preferred or "").strip()
    fallback = str(fallback or "").strip()
    if preferred and (LIBRARY / "sfx" / preferred).is_file():
        return preferred
    if fallback and (LIBRARY / "sfx" / fallback).is_file():
        return fallback
    return fallback or preferred


def _sfx_table() -> dict:
    table = WEAPONS.get("sfx")
    return table if isinstance(table, dict) else {}


def material_of_weapon(weapon: str | None) -> str:
    """peachwood, claw, steel, or blunt. Nothing in hand is a blunt body blow."""
    if not weapon:
        return "blunt"
    arms = arms_of(weapon)
    named = str(arms.get("material") or "").strip().lower()
    if named:
        return named
    if arms.get("blunt"):
        return "blunt"
    kind = str(arms.get("kind") or "")
    if kind in {"claw"}:
        return "claw"
    if kind in {"fist", "club"}:
        return "blunt"
    if kind == "peachwood":
        return "peachwood"
    return "steel"


def swing_sfx(weapon: str | None = None, material: str | None = None) -> str:
    mat = str(material or material_of_weapon(weapon))
    table = _sfx_table().get("swing") or {}
    preferred = table.get(mat) if isinstance(table, dict) else None
    fallback = "whoosh.wav" if mat in {"claw", "blunt"} else "sword_slash.wav"
    return _sfx_exists_or_fallback(str(preferred or fallback), fallback)


def clash_sfx(weapon_a: str | None = None, weapon_b: str | None = None, *,
             material_a: str | None = None, material_b: str | None = None) -> str:
    left = str(material_a or material_of_weapon(weapon_a))
    right = str(material_b or material_of_weapon(weapon_b))
    table = _sfx_table().get("clash") or {}
    preferred = None
    if isinstance(table, dict):
        preferred = table.get(f"{left}+{right}") or table.get(f"{right}+{left}") or table.get("default")
    return _sfx_exists_or_fallback(str(preferred or "blade_clash.wav"), "blade_clash.wav")


def hit_sfx(weapon: str | None, body: str, *, heavy: bool = False, material: str | None = None) -> str:
    mat = str(material or material_of_weapon(weapon))
    body = body if body in {"apparition", "armor", "flesh"} else "flesh"
    table = _sfx_table().get("hit") or {}
    preferred = None
    if isinstance(table, dict):
        row = table.get(mat) or {}
        if isinstance(row, dict):
            preferred = row.get(body) or row.get("flesh")
    if heavy and mat == "blunt":
        fallback = "hit_heavy.wav"
    elif mat in {"steel", "peachwood", "claw"}:
        fallback = "blade_flesh.wav"
    else:
        fallback = "hit_heavy.wav" if heavy else "hit_impact.wav"
    return _sfx_exists_or_fallback(str(preferred or fallback), fallback)


def _is_utility_prop(thing: dict) -> bool:
    return str(thing.get("asset") or "") in UTILITY_PROPS


# Everyday props the hand can show before a prop.json names its own grip_class.
# chest: held in against the body. forward: pointed out in front of the body.
GRIP_CLASS_FALLBACK = {
    "phone_handset": "chest",
    "talisman_paper": "chest",
    "luopan": "chest",
    "flashlight": "forward",
}
# Soft poses that may be swapped for a grip pose the sheet actually measured.
# Walk, run, and combat stay as staged: remapping those would slide the feet or miss a blow.
GRIP_REMAP_FROM = {"look_around", "talk", "react", "alert_idle"}
GRIP_REMAP_ORDER = ("idle", "use", "alert_idle", "talk")
_GRIP_INDEX: dict[int, dict | None] = {}


def grip_class_of(prop_id: str) -> str | None:
    """`chest` or `forward` from prop.json, else the everyday fallback when that file has none."""
    prop_id = str(prop_id or "").strip()
    if not prop_id:
        return None
    path = LIBRARY / "props" / prop_id / "prop.json"
    if path.is_file():
        declared = _read(path).get("grip_class")
        if declared in {"chest", "forward"}:
            return str(declared)
    fallback = GRIP_CLASS_FALLBACK.get(prop_id)
    return fallback if fallback in {"chest", "forward"} else None


def grip_variant_name(grip_class: str) -> str:
    return f"grip_{grip_class}"


def weapon_is_natural(prop_id: str) -> bool:
    """A weapon baked into the body: weapons.json kind `natural`, or a claw.

    Unknown ids are not weapons. This does not call arms_of(), whose fallback would
    record a phone as a sword."""
    prop_id = str(prop_id or "").strip()
    if not prop_id:
        return False
    named = (WEAPONS.get("weapons") or {}).get(prop_id) or {}
    if isinstance(named, dict) and named.get("natural") is True:
        return True
    kind = None
    for pattern, name in WEAPONS.get("match") or []:
        if re.search(pattern, prop_id):
            kind = name
            break
    if not kind:
        return False
    kind_doc = (WEAPONS.get("kinds") or {}).get(kind) or {}
    if isinstance(kind_doc, dict) and kind_doc.get("natural") is True:
        return True
    if isinstance(named, dict) and named.get("kind") == "claw":
        return True
    return kind == "claw"


def _has_grip_variant(doc: dict, grip_class: str | None) -> bool:
    if grip_class not in {"chest", "forward"}:
        return False
    name = grip_variant_name(grip_class)
    if name in (doc.get("variants") or []):
        return True
    if name in (doc.get("variant_actions") or {}):
        return True
    return name in (doc.get("grip_anchors") or {})


def _points_measured(points) -> bool:
    if not isinstance(points, list) or not points:
        return False
    for point in points:
        if not isinstance(point, (list, tuple)) or len(point) < 2:
            return False
        if point[0] is None or point[1] is None:
            return False
    return True


def _anchors_measured(doc: dict, variant: str, action: str) -> bool:
    """True when this action has at least one direction of non-null measured grip points."""
    block = ((doc.get("grip_anchors") or {}).get(variant) or {}).get(action)
    if isinstance(block, list):
        return _points_measured(block)
    if not isinstance(block, dict) or not block:
        return False
    return any(points is not None and _points_measured(points) for points in block.values())


def _dedicated_variant_covers(doc: dict, prop_id: str, action: str) -> bool:
    variants = doc.get("variants") or []
    listed = (doc.get("variant_actions") or {}).get(prop_id)
    if prop_id not in variants and prop_id not in (doc.get("variant_actions") or {}):
        return False
    if listed is None:
        return True
    return action in listed


def _grip_covers(doc: dict, grip_class: str | None, action: str) -> bool:
    if not _has_grip_variant(doc, grip_class):
        return False
    name = grip_variant_name(str(grip_class))
    listed = (doc.get("variant_actions") or {}).get(name)
    if isinstance(listed, list) and action not in listed:
        return False
    return _anchors_measured(doc, name, action)


def _actor_can_show_prop(doc: dict, prop_id: str, action: str, grip: str | None) -> bool:
    """Dedicated prop art, a natural weapon, or a measured grip pose for this action."""
    if _dedicated_variant_covers(doc, prop_id, action):
        return True
    natural = doc.get("natural_weapons") or []
    if prop_id in natural or weapon_is_natural(prop_id):
        return True
    return _grip_covers(doc, grip, action)


def _remap_held_action(doc: dict, action: str, grip: str | None) -> str | None:
    """Swap a soft pose for a grip pose this sheet measured. Locomotion and combat are left alone."""
    if action not in GRIP_REMAP_FROM or not _has_grip_variant(doc, grip):
        return None
    sheet = doc.get("actions") or {}
    for candidate in GRIP_REMAP_ORDER:
        if candidate == action or candidate not in sheet:
            continue
        if _grip_covers(doc, grip, candidate):
            return candidate
    return None


def _catalog_prop_id(stage: dict, prop: dict) -> str:
    """Shot props name a slot. The asset id lives on the prop, or in the stage catalog."""
    named = str(prop.get("prop_id") or "").strip()
    if named:
        return named
    meta = (stage.get("props") or {}).get(str(prop.get("id") or "")) or {}
    if isinstance(meta, dict):
        return str(meta.get("prop_id") or "").strip()
    return ""


def _visible_held_prop(prop: dict) -> bool:
    if not prop.get("holder"):
        return False
    if prop.get("pocket") or prop.get("hidden") or prop.get("hide") or prop.get("mounted") or prop.get("mount"):
        return False
    if prop.get("visible") is False:
        return False
    return True


def _prop_leaves_hand(compiled: dict, prop_key: str) -> bool:
    for event in compiled.get("events") or []:
        if str(event.get("prop") or "") != prop_key:
            continue
        if event.get("op") in {"prop_place", "prop_move", "prop_give"}:
            return True
    return False


def _verify_held_prop_poses(stage: dict, shots: list) -> list[dict]:
    """Gate 2: a held prop is shown only on a pose that can hold it.

    A soft pose (a look, a line, a react) is remapped onto a measured grip pose when the
    actor has one. A legacy sheet with no grip variant for that class pockets the prop
    for the shot, so it cannot float in front of a hand that was never drawn closed on it.
    A prop that leaves the hand in this shot (a throw) is not pocketed.
    """
    warnings: list[dict] = []
    for compiled, shot in zip(stage.get("shots") or [], shots):
        if not isinstance(compiled, dict) or shot is None:
            continue
        roles = {role_id: timeline.role for role_id, timeline in shot.actors.items()}
        actors = {str(actor.get("id") or ""): actor for actor in compiled.get("actors") or []}
        for prop in compiled.get("props") or []:
            if not isinstance(prop, dict) or not _visible_held_prop(prop):
                continue
            holder = str(prop.get("holder") or "")
            role = roles.get(holder)
            actor = actors.get(holder)
            if role is None or not isinstance(actor, dict):
                continue
            prop_id = _catalog_prop_id(stage, prop)
            grip = grip_class_of(prop_id)
            doc = role.doc
            failing: list[str] = []
            for track in actor.get("tracks") or []:
                action = str(track.get("action") or "")
                if not action or _actor_can_show_prop(doc, prop_id, action, grip):
                    continue
                mapped = _remap_held_action(doc, action, grip)
                if mapped:
                    track["action"] = mapped
                    continue
                failing.append(action)
            if not failing or not grip or _has_grip_variant(doc, grip):
                continue
            if _prop_leaves_hand(compiled, str(prop.get("id") or "")):
                continue
            prop["pocket"] = True
            warnings.append({
                "code": "prop_auto_pocketed",
                "shot": str(compiled.get("id") or ""),
                "role": holder,
                "char_id": role.char_id,
                "prop": prop_id,
                "grip_class": grip,
                "action": failing[0],
                "detail": (
                    f"{role.char_id} has no {grip_variant_name(grip)} variant, so {prop_id} "
                    f"cannot be shown during {failing[0]} and was pocketed"
                ),
            })
    return warnings


def line_script(text: str, language: str = "zh") -> str:
    """en when the line is Latin words; otherwise zh, ja, or ko from the letters actually written."""
    letters = [ch for ch in text if ch.isalpha()]
    if letters:
        latin = sum(1 for ch in letters if "a" <= ch.lower() <= "z")
        if language == "en" or latin / len(letters) >= 0.7:
            return "en"
        hangul = sum(1 for ch in text if "\uac00" <= ch <= "\ud7a3")
        kana = sum(1 for ch in text if "\u3040" <= ch <= "\u30ff")
        cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
        if hangul and hangul >= kana and hangul >= cjk:
            return "ko"
        if kana and kana >= hangul and kana >= max(1, cjk // 2):
            return "ja"
    if language in {"en", "zh", "ja", "ko"}:
        return language
    return "zh"


def line_limit(text: str, language: str = "zh") -> int:
    return LINE_LIMIT.get(line_script(text, language), LINE_LIMIT["zh"])


def speech_seconds(text: str, language: str = "zh") -> float:
    """How long a line takes to say when no recording is attached yet.

    English is paced by words (about 2.8 a second). Chinese, Japanese and Korean are paced
    by spoken characters, the rate the voice estimator already uses for those scripts.
    """
    script = line_script(text, language)
    if script == "en":
        words = re.findall(r"[A-Za-z0-9]+(?:'[A-Za-z0-9]+)?", text)
        pauses = sum(text.count(mark) for mark in ",.!?;:")
        spoken = len(words) / EN_WORDS_PER_SEC if words else 0.8
        return max(0.8, spoken + pauses * 0.12)
    spoken = [ch for ch in text if ch.isalnum()]
    pauses = sum(text.count(mark) for mark in "，。！？、；：…,.!?;:")
    per = 0.16 if script in {"ja", "ko"} else 0.17
    return max(0.9, len(spoken) * per + pauses * 0.15)


def body_material_of(entry: dict, doc: dict, char_id: str, name: str) -> str:
    """apparition, armor, or flesh. The cast may say it; otherwise the name and tags do."""
    named = str(entry.get("material") or "").strip().lower()
    if named in {"apparition", "armor", "flesh"}:
        return named
    tags = []
    for source in (entry, doc):
        raw = source.get("tags") if isinstance(source, dict) else None
        if isinstance(raw, (list, tuple)):
            tags.extend(str(item) for item in raw)
    blob = " ".join([
        char_id, name, str(entry.get("appearance") or ""),
        str(doc.get("name") or ""), str(doc.get("title") or ""),
        str((doc.get("persona") or {}).get("appearance") or ""),
        " ".join(tags),
    ])
    if _APPARITION.search(blob):
        return "apparition"
    if _ARMOR.search(blob):
        return "armor"
    return "flesh"


# ---------------------------------------------------------------- the cast

class Role:
    """One member of the cast and what that character's sprite sheet can do."""

    def __init__(self, role_id: str, entry: dict) -> None:
        self.id = role_id
        self.char_id = entry["char"]
        folder = LIBRARY / "characters" / self.char_id
        if not (folder / "character.json").is_file():
            raise ScreenplayError(f"cast {role_id!r}: no character {self.char_id!r} in the library")
        self.doc = _read(folder / "character.json")
        self.actions = self.doc["actions"]
        self.foot = self.doc.get("foot", [32, 92])
        weapons = entry.get("weapons") or ([entry["weapon"]] if entry.get("weapon") else [])
        self.weapons = [str(weapon) for weapon in weapons]
        self.voice = entry.get("voice")
        self.vehicle = entry.get("vehicle")
        self.name = entry.get("name", role_id)
        self.material = body_material_of(entry, self.doc, self.char_id, str(self.name))
        # What kind of gun his gun is fought as, when the cast says ("gun": "sniper"): the sheet
        # draws one long gun, the kind decides how far it carries and how its shot is shown.
        # The cast may name the kind ("assault") or the prop that carries it ("assault_rifle").
        self.gun_kind = str(entry.get("gun") or "")
        if self.gun_kind:
            named = WEAPONS["kinds"].get(self.gun_kind)
            if named is None:
                # Not a kind of its own: it is the prop that carries it, and the prop says.
                arms = arms_of(self.gun_kind)
                if arms.get("type") != "gun":
                    guns = sorted(name for name, kind in WEAPONS["kinds"].items() if kind.get("type") == "gun")
                    raise ScreenplayError(f"cast {role_id!r}: no kind of gun {self.gun_kind!r}; there are {guns}")
                self.gun_kind = str(arms.get("kind") or "")
        # A character drawn with a weapon in every frame is never unarmed, whatever the screenplay says.
        self.always_holds = self.doc.get("always_holds")
        if self.always_holds and self.always_holds not in self.weapons:
            self.weapons.insert(0, self.always_holds)
        self.gender = str((self.doc.get("persona") or {}).get("gender") or entry.get("gender") or "m")[:1].lower()
        # Where he has been hit. It stays with him from place to place: blood on the sprite, a
        # slower walk, no running.
        self.wounds: list[str] = []

    @staticmethod
    def is_gun(weapon: str | None) -> bool:
        return arms_of(weapon).get("type") == "gun"

    def reach(self) -> int:
        """Feet to feet at which this man's blow lands on another: where his sheet has the tip of
        the blade on the frame it lands, less a little so it lands in him and not on his coat. A
        sheet that does not measure it gets the usual reach of what he carries."""
        spec = self.actions.get("slash") or {}
        if "reach_px" in spec:
            return max(24, int(spec["reach_px"]) - DEPTH)
        return int(arms_of(self.weapon_of("blade")).get("reach", BLADE_REACH))

    def arms(self, weapon: str | None) -> dict:
        """How this man's weapon is fought with: weapons.json, his gun as the kind the cast gives it."""
        usual = arms_of(weapon)
        if self.gun_kind and usual.get("type") == "gun":
            return {**WEAPONS["kinds"][self.gun_kind], "kind": self.gun_kind}
        return usual

    def range(self, weapon: str | None) -> tuple[int, int, int]:
        """(nearest, usual, furthest) his gun is fired from. He comes to stand at the usual one,
        which is never further than a wide shot holds; the furthest may be: from there the
        shooting is cut between him and where his shots land.

        The furthest is not held down to the usual one. A rifle carries much further than the
        place where a man chooses to stand, and that is the whole point of a rifle: the shot
        is cut between the man who fires and the place it lands."""
        near, usual, far = self.arms(weapon).get("range") or (60, GUN_RANGE, WIDE_MOST)
        return int(near), min(int(usual), WIDE_MOST), max(int(far), int(near))

    def weapon_of(self, kind: str) -> str | None:
        """The role's gun, or its blade."""
        for weapon in self.weapons:
            if self.is_gun(weapon) == (kind == "gun"):
                return weapon
        return None

    def has(self, action: str) -> bool:
        return action in self.actions

    def shown_armed(self, action: str, holding: str | None) -> bool:
        """Whether this action is drawn with that weapon in hand."""
        drawn = (self.doc.get("variant_actions") or {}).get(holding or "")
        return drawn is None or action in drawn

    def stance(self, holding: str | None) -> str:
        """The ready pose: gun levelled, blade on guard, or simply standing."""
        if holding and self.is_gun(holding) and self.has("aim_rifle"):
            return "aim_rifle"
        if holding and not self.is_gun(holding) and self.has("aim"):
            return "aim"
        return "idle"

    def act(self, action: str, holding: str | None) -> str:
        """The action to really play: the one asked for when the sheet has it and it does not make
        the weapon in his hand vanish, otherwise the nearest pose that is safe."""
        if self.has(action) and not (holding and action in SOFT_ACTIONS and not self.shown_armed(action, holding)):
            return action
        if action == "crouch_cover":
            return self.stance(holding)
        if holding and action in SOFT_ACTIONS | {"alert_idle"}:
            return "idle" if self.shown_armed("idle", holding) else self.stance(holding)
        return "idle"

    def length(self, action: str) -> int:
        """Film frames one play of the action takes."""
        spec = self.actions[action]
        return max(1, round(spec["frames"] * FPS / float(spec["fps"])))

    def landing(self, action: str, default: float) -> int:
        """Film frames from the start of an action to the frame on which it lands."""
        spec = self.actions[action]
        if "contact" in spec:
            return round(spec["contact"] * FPS / float(spec["fps"]))
        return round(self.length(action) * default)

    def speed(self, action: str, holding: str | None) -> float:
        """Scene pixels per film frame the sprite's feet cover, so they do not slide."""
        spec = self.actions[action]
        stride = (spec.get("variant_stride_px") or {}).get(holding or "", spec.get("stride_px", 2.0))
        return float(stride) * float(spec["fps"]) / FPS

    def end_shift(self, action: str) -> int:
        return int(self.actions[action].get("end_shift_px", 0))

    def has_distinct_dir(self, action: str, direction: str, holding: str | None = None) -> bool:
        """Whether this sheet really draws `direction` apart from the side row.

        A legacy sheet stores front, side and back on one row. Those characters stay in
        profile. A posed utility prop (a phone, a compass) may use front or back only when
        that direction has measured grip anchors and the grip sheet has its own row, so the
        prop is never dropped by a view the hand was not drawn for.
        """
        if direction == "side":
            return True
        if direction not in {"front", "back"}:
            return False
        directions = ((self.doc.get("actions") or {}).get(action) or {}).get("directions") or {}
        if not isinstance(directions, dict):
            return False
        side = directions.get("side")
        view = directions.get(direction)
        if not isinstance(side, dict) or not isinstance(view, dict):
            return False
        if "row" not in side or "row" not in view:
            return False
        try:
            if int(view["row"]) == int(side["row"]):
                return False
        except (TypeError, ValueError):
            return False
        if holding and not weapon_is_natural(str(holding)):
            grip = grip_class_of(str(holding))
            if grip and not self._grip_dir_ready(action, direction, grip):
                return False
        return True

    def _grip_dir_ready(self, action: str, direction: str, grip: str) -> bool:
        """Measured anchors for this view, and a grip sheet whose row is not the side row."""
        name = grip_variant_name(grip)
        block = ((self.doc.get("grip_anchors") or {}).get(name) or {}).get(action)
        if not isinstance(block, dict) or not _points_measured(block.get(direction)):
            return False
        return self._grip_sheet_has_distinct_row(name, action, direction)

    def _grip_sheet_has_distinct_row(self, variant: str, action: str, direction: str) -> bool:
        cache = getattr(self, "_grip_row_cache", None)
        if cache is None:
            cache = {}
            self._grip_row_cache = cache
        key = (variant, action, direction)
        if key not in cache:
            cache[key] = self._grip_rows_differ(variant, action, direction)
        return cache[key]

    def _grip_rows_differ(self, variant: str, action: str, direction: str) -> bool:
        directions = ((self.actions.get(action) or {}).get("directions") or {})
        side = directions.get("side") if isinstance(directions.get("side"), dict) else {}
        view = directions.get(direction) if isinstance(directions.get(direction), dict) else {}
        try:
            side_row = int(side.get("row"))
            view_row = int(view.get("row"))
        except (TypeError, ValueError):
            return False
        if view_row == side_row:
            return False
        cell = self.doc.get("cell") or [0, 0]
        try:
            cell_h = int(cell[1])
        except (TypeError, ValueError, IndexError):
            return False
        if cell_h <= 0:
            return False
        path = LIBRARY / "characters" / str(self.char_id) / "variants" / f"{variant}.png"
        if not path.is_file():
            return False
        sheets = getattr(self, "_grip_sheet_cache", None)
        if sheets is None:
            sheets = {}
            self._grip_sheet_cache = sheets
        image = sheets.get(variant)
        if image is None:
            try:
                from PIL import Image
                image = Image.open(path).convert("RGBA")
                image.load()
            except OSError:
                image = None
            sheets[variant] = image
        if image is None:
            return False
        width, height = image.size
        if view_row < 0 or side_row < 0:
            return False
        if (view_row + 1) * cell_h > height or (side_row + 1) * cell_h > height:
            return False
        view_bytes = image.crop((0, view_row * cell_h, width, (view_row + 1) * cell_h)).tobytes()
        side_bytes = image.crop((0, side_row * cell_h, width, (side_row + 1) * cell_h)).tobytes()
        return view_bytes != side_bytes

    def muzzle(self, action: str) -> tuple[int, int]:
        """Muzzle of a levelled gun as (forward, up) from the feet."""
        spec = self.actions.get(action, {})
        points = (spec.get("directions", {}).get("side", {}) or {}).get("muzzle")
        if points:
            x, y = points[min(len(points) - 1, int(spec.get("contact", 0)))]
            return int(x) - int(self.foot[0]), int(self.foot[1]) - int(y)
        return 30, 46


# ---------------------------------------------------------------- one actor in one shot

class Timeline:
    """An actor's tracks for a shot, built step by step; each step starts where the last ended."""

    def __init__(self, role: Role, x: float, y: int, facing: int, holding: str | None,
                 dir_name: str = "side") -> None:
        self.role, self.x, self.y, self.facing, self.holding = role, float(x), y, facing, holding
        self.dir = dir_name if dir_name in {"front", "side", "back"} else "side"
        self.cursor = 0
        self.tracks: list[dict] = []
        self.ground = y                   # the lane he walks on; `y` leaves it when he steps behind cover
        self.wounds = role.wounds         # shown as blood on him from the frame he is hit
        self.gore: dict | None = None     # how the body was cut apart, once it has been
        self.gore_at: int | None = None   # the frame of this shot on which that happened

    def last_action(self) -> str:
        """The action he is in the middle of, if the last step of this shot was one."""
        return self.tracks[-1]["action"] if self.tracks else ""

    def _dir_ok(self, action: str, direction: str) -> bool:
        """Side always plays. Front and back play only when this sheet really has them."""
        if direction == "side":
            return True
        checker = getattr(self.role, "has_distinct_dir", None)
        if checker is None:
            return False
        return bool(checker(action, direction, self.holding))

    def _choose_dir(self, action: str, dx: float, dy: float, explicit) -> str:
        """Profile on a sideways step. Back when walking up the picture, front when walking down.

        An author who names `dir` wins when the sheet has that view. A still pose keeps the
        direction he was already facing. A sheet with one row for every view stays in profile,
        so a posed prop is never asked to sit on a hand that was not drawn.
        """
        if explicit is not None:
            wanted = str(explicit)
            if wanted in {"front", "side", "back"} and self._dir_ok(action, wanted):
                return wanted
            return "side"
        if abs(dy) >= 8 and abs(dy) >= abs(dx) * 0.65:
            desired = "back" if dy < 0 else "front"
            return desired if self._dir_ok(action, desired) else "side"
        if abs(dx) >= 4:
            return "side"
        current = self.dir if self.dir in {"front", "side", "back"} else "side"
        return current if self._dir_ok(action, current) else "side"

    def _add(self, action: str, frames: int, to_x: float | None = None, to_y: int | None = None, **extra) -> None:
        if frames <= 0:
            return
        if self.wounds and "gore" not in extra:
            extra["wounds"] = list(self.wounds)
        end_x = self.x if to_x is None else float(to_x)
        end_y = self.y if to_y is None else int(to_y)
        dx, dy = end_x - self.x, end_y - self.y
        explicit = extra.pop("dir") if "dir" in extra else None
        track_dir = self._choose_dir(action, dx, dy, explicit)
        self.tracks.append({"start_frame": self.cursor, "end_frame": self.cursor + frames, "action": action,
                            "dir": track_dir, "facing": self.facing,
                            "from": [round(self.x), self.y], "to": [round(end_x), end_y], **extra})
        if abs(dx) >= 4 or abs(dy) >= 8:
            self.dir = track_dir
        self.cursor += frames
        self.x, self.y = end_x, end_y

    def hold(self, action: str, frames: int, **extra) -> "Timeline":
        self._add(self.role.act(action, self.holding), frames, **extra)
        return self

    def until(self, frame: int, action: str, **extra) -> "Timeline":
        return self.hold(action, frame - self.cursor, **extra)

    def play(self, action: str, fallback_frames: int = 0) -> "Timeline":
        """A one-shot action for exactly as long as its animation. An action that ends a step away
        from where it began (a stagger, a lunge) carries the actor there: its sprite sheet is
        drawn for a track that covers that step evenly."""
        if not self.role.has(action):
            return self.hold("idle", fallback_frames)
        self._add(action, self.role.length(action), to_x=self.x + self.facing * self.role.end_shift(action))
        return self

    def turn(self, facing: int) -> "Timeline":
        """Face left (-1) or right (1). Turning toward a person or a side of the street is profile.

        A depth view is only for walking up or down the picture. A lane-dodge that glanced
        toward the camera must not leave him staring at it after he turns to face someone.
        """
        self.facing = facing
        self.dir = "side"
        return self

    def reel(self, away: int, knock: int = KNOCK) -> "Timeline":
        """The flinch of someone who is hit; `away` is the way the blow travels. A blow moves a
        man: he is driven back `knock` pixels, or as far as his sheet's own flinch steps when that
        is further."""
        if not self.role.has("hit"):
            return self.hold("idle", 8)
        self._add("hit", self.role.length("hit"), to_x=self.x + away * max(knock, abs(self.role.end_shift("hit")), 2))
        return self

    def dash(self, x: float, pose: str, face: int | None = None) -> "Timeline":
        """A lunge or a spring back: he covers the ground to x in a few frames in the pose he
        holds, with after-images behind him. He faces the way he goes unless `face` says otherwise."""
        distance = abs(x - self.x)
        if distance < 2:
            return self
        self.facing = face if face is not None else (1 if x > self.x else -1)
        self._add(self.role.act(pose, self.holding), max(2, round(distance / DASH)), to_x=x, ghost=3)
        return self

    def struck_play(self, action: str, until_contact: int, slide: float) -> "Timeline":
        """A one-shot action that takes a blow part-way through (a block): up to the frame the
        blow lands he moves only as the action itself does, and over the rest of it the blow
        drives him `slide` pixels further."""
        total = self.role.length(action)
        first = max(1, min(total - 1, until_contact + 1))
        own = self.facing * self.role.end_shift(action)
        start = self.x
        self._add(action, first, to_x=start + own * first / total)
        self._add(action, total - first, to_x=start + own + slide, anim_offset=first)
        return self

    def cut_at(self, frame: int) -> None:
        """Forget what he was going to do from `frame` on: something happens to him first (the
        next cut of a flurry lands while he is still reeling from the last)."""
        if frame >= self.cursor:
            return
        kept = []
        for track in self.tracks:
            if track["end_frame"] <= frame:
                kept.append(track)
                continue
            if track["start_frame"] < frame:
                span = track["end_frame"] - track["start_frame"]
                share = (frame - 1 - track["start_frame"]) / max(1, span - 1)
                here = [round(track["from"][axis] + (track["to"][axis] - track["from"][axis]) * share) for axis in (0, 1)]
                kept.append({**track, "end_frame": frame, "to": here})
            break
        self.tracks = kept
        self.cursor = frame
        if kept:
            self.x, self.y = float(kept[-1]["to"][0]), int(kept[-1]["to"][1])

    def freeze(self, at: int, frames: int) -> None:
        """Hold him exactly as he is on frame `at` for `frames` more frames; everything he does
        after that frame happens that much later. The held frames are a track of the same action
        at rate 0, which the player shows as one still frame. A stride or a leap is not broken
        in the middle: he is held where it ends. A body coming apart is not held at all."""
        for index, track in enumerate(self.tracks):
            if track["start_frame"] <= at < track["end_frame"]:
                break
        else:
            return                  # nothing of his is planned that late: the pose he rests in covers it
        start, end = track["start_frame"], track["end_frame"]
        later = self.tracks[index + 1:]
        if "gore" in track:
            track["end_frame"] += frames
            pieces = [track]
        else:
            rate, offset, span = float(track.get("rate", 1.0)), int(track.get("anim_offset", 0)), end - start
            split = end - 1 if track["action"] in {"walk", "run"} or track.get("hop") else at
            share = 1.0 if span <= 1 else (split - start) / (span - 1)
            here = [round(track["from"][axis] + (track["to"][axis] - track["from"][axis]) * share) for axis in (0, 1)]
            held = {**track, "start_frame": split + 1, "end_frame": split + 1 + frames, "from": list(here),
                    "to": list(here), "rate": 0, "anim_offset": round((split - start) * rate) + offset}
            held.pop("ghost", None)
            held.pop("hop", None)
            pieces = [{**track, "end_frame": split + 1, "to": list(here)}, held]
            if end > split + 1:
                pieces.append({**track, "start_frame": split + 1 + frames, "end_frame": end + frames,
                               "from": list(here), "anim_offset": round((split + 1 - start) * rate) + offset})
        for moved in later:
            moved["start_frame"] += frames
            moved["end_frame"] += frames
        self.tracks[index:] = pieces + later
        self.cursor += frames

    def go(self, x: float, pace: str = "walk", y: int | None = None, *, dir: str | None = None) -> "Timeline":
        """Walk or run to x at the speed the sprites were drawn for. He ends on his lane, or at `y`
        (a few pixels up the picture is behind whatever stands on the lane).

        `dir` forces the view for this step. A street lane-dodge passes ``side`` so the short
        step between lanes is not read as walking toward or away from the camera.
        """
        end_y = self.ground if y is None else int(y)
        view = {} if dir is None else {"dir": dir}
        if abs(x - self.x) < 2 and abs(end_y - self.y) <= 6:
            if end_y != self.y:
                self._add(self.role.act("idle", self.holding), 3, to_y=end_y, **view)
            return self
        # The ground he covers, across the street and up or down the picture: a walk to another
        # lane is as many steps as its slant is long.
        distance = math.hypot(x - self.x, end_y - self.y)
        if self.wounds:
            pace = "walk"        # nobody runs with a bullet or a blade in him
        action = pace if self.role.has(pace) else "walk"
        slow = 1.0
        if not self.role.has(action):
            if not self.role.has("run"):
                # No gait was drawn for him at all: he shifts across as he stands, at a walk's speed.
                self.facing = self.facing if abs(x - self.x) < 1 else 1 if x > self.x else -1
                self._add(self.role.act("idle", self.holding), max(4, round(distance / SHUFFLE)), to_x=x, to_y=end_y, **view)
                return self
            action, slow = "run", 0.6        # no walk drawn: his run, taken slowly
        other = "run" if action == "walk" else "walk"
        if self.holding and not self.role.shown_armed(action, self.holding) and self.role.has(other) \
                and self.role.shown_armed(other, self.holding):
            action = other       # the gait that is drawn with the weapon in hand
        # He faces the way he goes; stepping straight up or down the picture he keeps facing as he was.
        self.facing = self.facing if abs(x - self.x) < 1 else 1 if x > self.x else -1
        # The feet must cover the ground the sprites were drawn for. A long way is exact to within a
        # frame; a few steps are taken at whichever gait fits them; a hand's breadth is a shuffle.
        # The animation's rate scales both: a sheet with no run hurries its walk, a wounded man drags.
        hurry = HURRY if pace == "run" and action == "walk" else 1.0
        if self.wounds:
            hurry = LIMP_LEG if "leg" in self.wounds else LIMP
        hurry *= slow
        gaits = [(action, hurry)] + ([("walk", hurry if action == "walk" else 1.0)] if action != "walk"
                                     and self.role.has("walk")
                                     and (not self.holding or self.role.shown_armed("walk", self.holding)) else [])
        for gait, rate in gaits:
            speed = self.role.speed(gait, self.holding) * rate
            frames = max(3, round(distance / speed))
            extra = dict(view)
            if rate != 1.0:
                extra["rate"] = rate
            if abs(distance - frames * speed) <= 0.2 * frames * speed:
                self._add(gait, frames, to_x=x, to_y=end_y, **extra)
                return self
        self._add(self.role.act("idle", self.holding), 4, to_x=x, to_y=end_y, **view)
        return self


# ---------------------------------------------------------------- a place and who is in it

class Place:
    def __init__(self, scene_id: str) -> None:
        path = LIBRARY / "scenes" / scene_id / "scene.json"
        if not path.is_file():
            raise ScreenplayError(f"no scene {scene_id!r} in the library")
        doc = _read(path)
        self.scene_id = scene_id
        size = doc.get("size") or [640, 320]
        self.width = int(size[0])
        self.height = int(size[1] if len(size) > 1 else 320)
        self.template = str(doc.get("template") or "")
        self.ground = int((doc.get("lanes") or {}).get("near", 296))
        # Further up the picture is further from the camera: the far lane runs along the foot of
        # whatever stands behind the street (a wall, a gate), and `back` is that foot itself.
        self.far = int((doc.get("lanes") or {}).get("far", self.ground))
        self.back = int(doc.get("ground_y", self.far))
        self.walk = tuple(doc.get("walk_x") or (24, self.width - 24))
        self.landmarks = {mark["id"]: int(mark["x"]) for mark in doc.get("landmarks") or []}
        self.occluders: list[dict] = []
        for raw in doc.get("occluders") or []:
            if not isinstance(raw, dict):
                continue
            pos = raw.get("pos") or [0, 0]
            size = raw.get("size") or [0, 0]
            if len(pos) >= 2 and len(size) >= 2 and int(size[0]) > 0 and int(size[1]) > 0:
                self.occluders.append({
                    "id": str(raw.get("id") or ""),
                    "x0": int(pos[0]),
                    "y0": int(pos[1]),
                    "x1": int(pos[0]) + int(size[0]),
                    "y1": int(pos[1]) + int(size[1]),
                    "w": int(size[0]),
                    "h": int(size[1]),
                    "base_y": int(raw.get("base_y", int(pos[1]) + int(size[1]))),
                })
        self.time = str(doc.get("time_of_day") or ("night" if "night" in scene_id else "day"))
        self.spots: dict[str, dict] = {}       # role id -> x, facing, holding, pose
        self.car: dict | None = None           # owner, asset, x
        self.things: dict[str, dict] = {}      # slot id -> asset, x, state
        self.stains: list[dict] = []           # blood left on the ground: x, width
        self.fought = False

    @property
    def dark(self) -> bool:
        return self.time == "night"

    @property
    def left_walled(self) -> bool:
        """The walkable span starts inboard of the picture: a solid wall, not an open street."""
        return self.walk[0] > 32

    @property
    def right_walled(self) -> bool:
        return self.walk[1] < self.width - 32

    @property
    def is_corridor(self) -> bool:
        return self.template == "corridor" or (self.left_walled and self.right_walled)

    def clamp(self, x: float) -> int:
        return int(max(self.walk[0], min(self.walk[1], round(x))))

    def occlusion_ratio(self, x: float, y: int | None = None, actor_w: int = ACTOR_BBOX_W) -> float:
        """Fraction of an actor's horizontal bbox covered by foreground occluders (base_y >= actor_y)."""
        if not self.occluders or actor_w <= 0:
            return 0.0
        actor_y = self.ground if y is None else int(y)
        ax0, ax1 = x - actor_w / 2.0, x + actor_w / 2.0
        spans: list[tuple[float, float]] = []
        for occ in self.occluders:
            if int(occ["base_y"]) < actor_y:
                continue
            lo = max(ax0, float(occ["x0"]))
            hi = min(ax1, float(occ["x1"]))
            if hi > lo:
                spans.append((lo, hi))
        if not spans:
            return 0.0
        spans.sort()
        covered = 0.0
        cur_lo, cur_hi = spans[0]
        for lo, hi in spans[1:]:
            if lo <= cur_hi:
                cur_hi = max(cur_hi, hi)
            else:
                covered += cur_hi - cur_lo
                cur_lo, cur_hi = lo, hi
        covered += cur_hi - cur_lo
        return min(1.0, covered / float(actor_w))

    def avoid_occluders(
        self,
        x: float,
        y: int | None = None,
        *,
        actor_w: int = ACTOR_BBOX_W,
        max_ratio: float = MAX_OCCLUSION_RATIO,
        avoid_xs: list[float] | None = None,
        min_gap: int = 0,
    ) -> int:
        """Return nearest walkable x where foreground occlusion <= max_ratio, or raise ScreenplayError."""
        base = self.clamp(x)
        if not self.occluders:
            return base
        if self.occlusion_ratio(base, y, actor_w) <= max_ratio:
            return base
        lo_x, hi_x = int(self.walk[0]), int(self.walk[1])
        avoid = list(avoid_xs or [])
        best_spaced: int | None = None
        best_any: int | None = None
        span = max(base - lo_x, hi_x - base)
        for delta in range(1, span + 1):
            for cand in (base - delta, base + delta):
                if cand < lo_x or cand > hi_x:
                    continue
                if self.occlusion_ratio(cand, y, actor_w) > max_ratio:
                    continue
                if best_any is None:
                    best_any = cand
                if not avoid or min_gap <= 0 or all(abs(cand - ox) >= min_gap for ox in avoid):
                    best_spaced = cand
                    break
            if best_spaced is not None:
                return best_spaced
        if best_any is not None and not avoid:
            return best_any
        raise ScreenplayError(
            f"scene {self.scene_id!r}: no unoccluded standing position near x={base} "
            f"(foreground occluders block >{int(round(max_ratio * 100))}% of walkable area)"
        )

    def safe_duel_positions(
        self,
        x1: float,
        x2: float,
        y: int | None = None,
        *,
        actor_w: int = ACTOR_BBOX_W,
        max_ratio: float = MAX_OCCLUSION_RATIO,
    ) -> tuple[int, int]:
        """Shift a combat pair away from foreground occluders while preserving separation and visibility."""
        p1, p2 = self.clamp(x1), self.clamp(x2)
        if not self.occluders:
            return p1, p2
        if (
            self.occlusion_ratio(p1, y, actor_w) <= max_ratio
            and self.occlusion_ratio(p2, y, actor_w) <= max_ratio
        ):
            return p1, p2
        lo_x, hi_x = int(self.walk[0]), int(self.walk[1])
        max_shift = max(self.width, hi_x - lo_x)
        for delta in range(2, max_shift + 1, 2):
            for sign in (-1, 1):
                c1, c2 = p1 + sign * delta, p2 + sign * delta
                if c1 < lo_x or c1 > hi_x or c2 < lo_x or c2 > hi_x:
                    continue
                if (
                    self.occlusion_ratio(c1, y, actor_w) <= max_ratio
                    and self.occlusion_ratio(c2, y, actor_w) <= max_ratio
                ):
                    return c1, c2
        safe1 = self.avoid_occluders(p1, y, actor_w=actor_w, max_ratio=max_ratio)
        safe2 = self.avoid_occluders(
            p2, y, actor_w=actor_w, max_ratio=max_ratio, avoid_xs=[safe1], min_gap=PERSONAL
        )
        return safe1, safe2

    def camera_x(self, *points: float, view: int = VIEW_W) -> int:
        """Left edge of a view that centres the points while keeping actor bboxes inside frame."""
        lo, hi = min(points), max(points)
        middle = (lo + hi) / 2.0
        cam = int(max(0, min(self.width - view, round(middle - view / 2))))
        half = ACTOR_BBOX_W // 2
        if hi - lo <= view - ACTOR_BBOX_W:
            if lo - half < cam:
                cam = int(max(0, math.floor(lo - half)))
            if hi + half > cam + view:
                cam = int(min(self.width - view, math.ceil(hi + half - view)))
        return int(max(0, min(self.width - view, cam)))


class Shot:
    """One shot being staged: frames are counted from its own start."""

    def __init__(self, kind: str, mood: str, place: Place | None = None) -> None:
        self.kind, self.mood, self.place = kind, mood, place      # kind: calm, fight, closeup, vista, drive
        self.actors: dict[str, Timeline] = {}
        self.poses: dict[str, str] = {}
        self.props: list[dict] = []
        self.events: list[dict] = []
        self.sfx: list[dict] = []
        self.camera: tuple | None = None
        self.lines: list[dict] = []
        self.least = 0
        self.cut: int | None = None      # end the shot exactly here, whatever is still going on
        self.extra: dict = {}
        self.frames = 0
        self.lasting: list[dict] = []    # effects that stay to the end of the shot
        self.new_stains: list[dict] = [] # blood this shot leaves on the ground for the shots after it
        self.crossings: list[list[str]] = []     # pairs who pass each other on purpose
        self.open_x: dict[str, int] = {}          # where everyone stood when the shot opened
        self.portrait_x: int | None = None       # where the upright frame looks, when not at the middle of the wide one
        self.scene_index: int = 0
        self.beat_index: int = 0
        self.beat_do: str = ""

    def effect(self, at: int, kind: str, frames: int | None, **more) -> None:
        """`frames` None: the effect stays until the shot ends (blood on the ground)."""
        self.events.append({"offset": max(0, at), "op": "effect", "kind": kind,
                            "frames": 1 if frames is None else frames, **more})
        if frames is None:
            self.lasting.append(self.events[-1])

    def sound(self, at: int, file: str, volume: float = 0.85, until: int | None = None) -> None:
        entry = {"file": file, "offset": max(0, at), "volume": volume}
        if until is not None:
            entry.update(loop=True, end_offset=until)
        self.sfx.append(entry)

    def busy_until(self) -> int:
        ends = [timeline.cursor for timeline in self.actors.values()]
        ends += [event["offset"] + int(event.get("frames", 0)) for event in self.events]
        return max(ends + [self.least])


# ---------------------------------------------------------------- the director

class Director:
    def __init__(self, play: dict) -> None:
        self.play = play
        self.cast = {role_id: Role(role_id, entry) for role_id, entry in (play.get("cast") or {}).items()}
        validate_cast_art_families(self.cast)
        # Everyone who speaks gets a voice of their own, apart from the narrator's, unless the cast names one.
        voices = VOICES.get(str(play.get("language", "zh")), VOICES["zh"])
        taken = {"m": 0, "f": 0}
        for role in self.cast.values():
            if not role.voice:
                kind = "f" if role.gender == "f" else "m"
                role.voice = voices[kind][taken[kind] % len(voices[kind])]
                taken[kind] += 1
        # Set for the whole film (the panel's settings): bodies are not cut apart, and how long
        # a duel is fought (its rounds times this). There is no setting below 1: a duel goes on
        # for as long as its narration whatever its rounds, so fewer rounds change next to nothing.
        self.gore = play.get("gore", True) is not False
        self.fight = min(2.0, max(1.0, float(play.get("fight", 1) or 1)))
        self.place: Place | None = None
        self.shots: list[Shot] = []
        self.vistas = 0
        self.spoken: dict[int, list[dict]] = {}     # id(beat) -> its lines, voiced before staging
        # How long the film is meant to be, and how long the scene being staged is meant to be.
        # A shot is only as long as its words need it to be otherwise, and a film of four scenes
        # is five minutes when it was meant to be ten.
        self.target_seconds = float(play.get("target_seconds") or 0)
        self._shot_frames = 0
        self._scene_shots: list[int] = []      # how many shots each scene really has
        self._shot_floors: list[int] = []      # how many frames each shot is given
        self._cur_scene_index: int = 0
        self._cur_beat_index: int = 0
        self._cur_beat_do: str = ""

    def _frames_of(self, sequence: dict, index: int = 0) -> int:
        """How many frames a shot of this scene is given, so that the scene lasts its share.

        The scene's own length is what the film planned for it. Its shots divide it between them,
        and a shot that has more to say than that keeps the length it needs. How many shots the
        scene has is counted in the first pass; before that, the beats are a good enough guess.
        """
        seconds = float(sequence.get("scene_seconds") or 0)
        if seconds <= 0:
            return 0
        count = self._scene_shots[index] if index < len(self._scene_shots) else 0
        if not count:
            beats = [beat for beat in sequence.get("beats") or []
                     if str(beat.get("do", "")) not in {"place", "present"}]
            count = len(beats)
        if not count:
            return 0
        # A shot cannot hold the camera for longer than this: a scene that needs more room than
        # its shots can give has to be given more shots.
        return max(1, min(MAX_SHOT_SECONDS * FPS, int(round(seconds * FPS / count))))

    def _result(self, beat: dict, usual: str) -> str:
        """How a blow ends. In a film without gore a body that would be cut apart just falls."""
        result = str(beat.get("result", usual))
        return "kill" if result in GORE and not self.gore else result

    # ---- words

    def collect_lines(self) -> list[dict]:
        """Every narration and dialogue line of the screenplay, in order, as records the voice
        module fills in with a length (and a file). Staging reads them back beat by beat."""
        every = []
        narrator = self.play.get("narrator_voice") or VOICES.get(str(self.play.get("language", "zh")), VOICES["zh"])["narrator"]
        for seq_idx, sequence in enumerate(self.play["sequences"]):
            seq_beats = [sequence] if sequence.get("type") == "vista" else sequence.get("beats", [])
            for beat_idx, beat in enumerate(seq_beats):
                found = []
                beat_do = str(beat.get("act") or beat.get("do") or sequence.get("type", "scene"))
                texts = beat.get("text")
                # Filter before voice synthesis and timing. Dialogue always survives.
                action_only = beat_do in {"strike", "duel", "throw_prop", "draw_blade", "dodge", "fight"}
                if beat.get("narrate", not (action_only and self.play.get("narration") == "selective")) is False:
                    texts = None
                # Auto only trims redundant prose. Preserve multi-line story
                # beats, narrative reveals, and any explicit author decision.
                if (self.play.get("narration", "auto") == "auto" and "narrate" not in beat
                        and isinstance(texts, str) and action_only and not beat.get("line")
                        and len(texts) <= 24 and not any(mark in texts for mark in "：:？！?！“「")
                        and any(word in texts for word in ("闪开", "撞上", "格出", "扑了", "急退", "躲开", "掣出"))):
                    texts = None
                for text in ([texts] if isinstance(texts, str) else list(texts or [])):
                    found.append({
                        "text": text, "kind": "narration", "voice": narrator,
                        "scene_index": seq_idx, "beat_index": beat_idx, "beat_do": beat_do,
                        "speaker_id": None,
                    })
                if beat.get("line"):
                    who = str(beat.get("who") or "")
                    speaker = self.cast.get(who)
                    found.append({
                        "text": beat["line"], "kind": "dialogue",
                        "speaker": speaker.name if speaker else "",
                        "speaker_id": who if speaker else None,
                        "voice": (speaker.voice if speaker else None) or narrator,
                        "scene_index": seq_idx, "beat_index": beat_idx, "beat_do": beat_do,
                    })
                for line in found:
                    if not line["voice"]:
                        del line["voice"]
                    self._check_line(str(line.get("text") or ""))
                self.spoken[id(beat)] = found
                every += found
        return every

    def _check_line(self, text: str) -> None:
        """A subtitle has to fit the frame. English may run to 96 characters; zh, ja and ko stay
        within a single CJK line that existing films already use (longer than 34, short of a paragraph)."""
        if not text.strip():
            return
        language = str(self.play.get("language", "zh"))
        script = line_script(text, language)
        limit = line_limit(text, language)
        if len(text.strip()) > limit:
            raise ScreenplayError(
                f"line is {len(text.strip())} characters; {script} lines may be at most {limit}"
            )

    def _pace_lines(self) -> None:
        """English lines with no recording yet are timed by words, about 2.8 a second."""
        language = str(self.play.get("language", "zh"))
        for lines in self.spoken.values():
            for line in lines:
                if line.get("file"):
                    continue
                text = str(line.get("text") or "")
                if line_script(text, language) == "en":
                    line["seconds"] = speech_seconds(text, "en")

    def _lines_of(self, beat: dict) -> list[dict]:
        return self.spoken.get(id(beat), [])

    @staticmethod
    def _need(lines: list[dict]) -> int:
        """Frames a shot must last for its lines to be heard."""
        if not lines:
            return 0
        return LEAD + sum(round(line["seconds"] * FPS) + 5 for line in lines) - 5 + TAIL

    # ---- shots

    def _role(self, beat: dict, key: str = "who") -> Role:
        name = beat.get(key)
        if name not in self.cast:
            raise ScreenplayError(f"beat {beat!r}: {key} must name a member of the cast")
        return self.cast[name]

    def _spot(self, role: Role) -> dict:
        if role.id not in self.place.spots:
            raise ScreenplayError(f"{role.id!r} is not in {self.place.scene_id} yet: bring them in with 'enter' or 'arrive'")
        return self.place.spots[role.id]

    def _open(self, kind: str, mood: str) -> Shot:
        """A new shot in the current place with everyone present where the last shot left them."""
        shot = Shot(kind, mood, self.place)
        shot.scene_index = self._cur_scene_index
        shot.beat_index = self._cur_beat_index
        shot.beat_do = self._cur_beat_do
        for role_id, spot in self.place.spots.items():
            timeline = Timeline(self.cast[role_id], spot["x"], self.place.ground + int(spot.get("dy", 0)),
                                spot["facing"], spot["holding"], dir_name=str(spot.get("dir") or "side"))
            timeline.ground = self.place.ground
            timeline.gore = spot.get("gore")
            shot.actors[role_id] = timeline
            shot.poses[role_id] = spot["pose"]
            shot.open_x[role_id] = int(spot["x"])
        return shot

    def _rest(self, role: Role, pose: str, holding: str | None) -> tuple[str, dict]:
        """What someone does while nothing is asked of them, by the state they are in."""
        if pose == "down":
            return "die", {"anim_offset": HELD}
        if pose in {"cover", "kneel"}:
            return "crouch_cover", {}
        if pose == "ready":
            return role.stance(holding), {}
        return "idle", {}

    def _close(self, shot: Shot, lines: list[dict] | None = None) -> Shot:
        """Fix the shot's length, fill everyone's time to its end and remember where they are."""
        if self._shot_frames:
            shot.least = max(shot.least, self._shot_frames)
        if self._shot_floors:
            # The share this shot carries of the scene it belongs to.
            index = len(self.shots)
            if index < len(self._shot_floors):
                shot.least = max(shot.least, self._shot_floors[index])
        shot.lines = list(lines or [])
        if shot.kind == "fight":
            # A lunge in the guard pose still crosses the armed standoff. Those frames are the
            # cut's approach: show them as the slash so a held guard never rests inside a body.
            self._paint_melee_approaches(shot)
        self._hold_blows(shot)
        if shot.cut:
            shot.frames = max([24, shot.cut] + [timeline.cursor for timeline in shot.actors.values()])
        else:
            shot.frames = max(shot.busy_until() + 4, self._need(shot.lines), 32)
        place = self.place
        # Two people who end the shot on the other side of each other have passed each other: one
        # walked round the other, or they closed and crossed. The picture checker reads a change of
        # sides as a mistake, so the shot has to say that the change is the story.
        self._note_crossings(shot)
        for role_id, timeline in shot.actors.items():
            action, extra = self._rest(timeline.role, shot.poses[role_id], timeline.holding)
            if timeline.gore:
                # A body that was cut apart lies as the cut left it, in this shot and every later one.
                since = HELD if timeline.gore_at is None else timeline.cursor - timeline.gore_at
                action, extra = "die", {"gore": {**timeline.gore, "elapsed": since}}
            timeline.until(shot.frames, action, **extra)
            place.spots[role_id].update(x=timeline.x, facing=timeline.facing, holding=timeline.holding,
                                        pose=shot.poses[role_id], dy=timeline.y - place.ground, gore=timeline.gore,
                                        dir=timeline.dir if timeline.dir in {"front", "side", "back"} else "side")
        for event in shot.lasting:
            event["frames"] = max(1, shot.frames - event["offset"])
        if shot.place is not None:
            # Blood spilled here in earlier shots is still on the ground.
            for stain in place.stains if shot.kind != "closeup" else []:
                shot.effect(0, "blood_pool", shot.frames, grown=True,
                            rect=[stain["x"] - stain["w"] // 2, place.ground - 2, stain["w"], 2])
            place.stains += shot.new_stains
            self._dress(shot)
        self.shots.append(shot)
        return shot

    def _note_crossings(self, shot: Shot) -> None:
        """Which pair changed sides while the shot was on.

        The picture checker reads a change of sides as a mistake, so a shot in which two people
        pass each other has to say so. The order is read the way the checker reads it: at every
        moment of the shot, whoever is further left.
        """
        roles = [role_id for role_id, timeline in shot.actors.items() if not timeline.gore]
        for index, first in enumerate(roles):
            for second in roles[index + 1:]:
                if tuple(sorted((first, second))) in {tuple(sorted(p)) for p in shot.crossings}:
                    continue
                left = self._left_of(shot, first, second)
                if left is None:
                    continue
                seen = {left}
                for frame in range(0, max(1, shot.frames), 4):
                    moment = self._left_of(shot, first, second, frame=frame)
                    if moment is None:
                        continue
                    seen.add(moment)
                if len(seen) > 1:
                    shot.crossings.append([first, second])

    @staticmethod
    def _left_of(shot: Shot, first: str, second: str, frame: int | None = None) -> str | None:
        """Whoever is further left at this moment of the shot."""
        def at(role_id: str) -> float | None:
            timeline = shot.actors.get(role_id)
            if timeline is None:
                return None
            if frame is None:
                return float(timeline.x)
            for track in timeline.tracks:
                start = int(track.get("start_frame", 0))
                end = int(track.get("end_frame", start))
                if start <= frame <= end:
                    origin = track.get("from") or [0, 0]
                    target = track.get("to") or origin
                    span = max(1, end - start)
                    ratio = min(1.0, max(0.0, (frame - start) / span))
                    return float(origin[0]) + (float(target[0]) - float(origin[0])) * ratio
            return None
        a = at(first)
        b = at(second)
        if a is None or b is None or a == b:
            return None
        return first if a < b else second

    def _hold_blows(self, shot: Shot) -> None:
        """Every hit-stop of the shot becomes frames that are really held: each figure stays as it
        is on the frame the blow lands, and whatever was to happen after that frame (movement,
        effects, sounds, the end of the shot) happens that many frames later. What starts on the
        frame itself (the burst, the blood, the shaken camera) plays over the held figures."""
        stops: dict[int, int] = {}
        kept = []
        for event in shot.events:
            if event.get("op") == "effect" and event.get("kind") == "hit_stop":
                if event["offset"] in stops:
                    stops[event["offset"]] = max(stops[event["offset"]], int(event["frames"]))
                    continue            # one hold for one frame, the longest asked for
                stops[event["offset"]] = int(event["frames"])
            kept.append(event)
        shot.events[:] = kept
        for at in sorted(stops, reverse=True):
            frames = stops[at]
            for role_id, timeline in shot.actors.items():
                if timeline.cursor <= at and not timeline.gore:
                    # Someone with nothing to do by then is standing as he rests: he is held too.
                    action, extra = self._rest(timeline.role, shot.poses[role_id], timeline.holding)
                    timeline.until(at + 1, action, **extra)
                timeline.freeze(at, frames)
            for event in shot.events:
                if event.get("kind") == "hit_stop" and event["offset"] == at:
                    event["frames"] = frames
                elif event["offset"] > at:
                    event["offset"] += frames
            for sound in shot.sfx:
                if sound["offset"] > at:
                    sound["offset"] += frames
                if sound.get("end_offset") is not None and sound["end_offset"] > at:
                    sound["end_offset"] += frames
            if shot.cut is not None and shot.cut > at:
                shot.cut += frames
            if shot.least > at:
                shot.least += frames

    @staticmethod
    def _spoken_of(shot: Shot, words: tuple[str, ...]) -> bool:
        """Whether the words of this shot name one of the things in `words`.

        A man who says the car is still there has pointed the picture at it: the thing he is
        talking about is in the frame.
        """
        for line in shot.lines:
            text = str(line.get("text") or "")
            if any(word in text for word in words):
                return True
        return False

    def _in_frame(self, shot: Shot, x: float) -> bool:
        """Whether the picture of this shot reaches as far as x.

        A car left at the side of the street is in every one of that street's shots otherwise, and
        a wasteland with a car in every single shot is a wasteland with too many cars. The
        camera decides what is in the picture: what the frame does not reach is not there.
        """
        camera = shot.camera
        if not camera:
            return True
        view = VIEW_W // 2 if camera[0] == "tight" else VIEW_W
        if camera[0] == "pan":
            left = min(camera[1], camera[2])
            right = max(camera[1], camera[2]) + view
        else:
            left, right = camera[1], camera[1] + view
        if left <= x <= right:
            return True
        # Someone standing next to it shares the frame with it: they are both in the picture.
        # Both have to be in the picture for that to be true.
        for timeline in shot.actors.values():
            if left <= timeline.x <= right and abs(timeline.x - x) <= 60:
                return True
        return False

    def _dress(self, shot: Shot) -> None:
        """The props of the shot: the parked car, whatever stands in the street, weapons in hands."""
        place = self.place
        listed = {prop["id"] for prop in shot.props}
        if place.car and "car" not in listed and (self._in_frame(shot, place.car["x"])
                                                 or self._spoken_of(shot, CAR_WORDS)):
            shot.props.append({"id": "car", "prop_id": place.car["asset"], "state": "default",
                               "at": [place.car["x"], place.ground], "exact_y": True})
        for slot, thing in place.things.items():
            if slot in listed:
                continue                 # staged by the beat itself (its state changes in this shot)
            if thing.get("consumed"):
                continue                 # thrown and spent: the previous shot's prop_place explains it
            holder = thing.get("holder")
            if holder:
                if holder in shot.actors:
                    entry = {"id": slot, "prop_id": thing["asset"],
                             "state": thing["state"], "holder": holder}
                    if thing.get("pocket"):
                        entry["pocket"] = True
                    shot.props.append(entry)
                continue
            # What the script puts in the street is part of the set: a brazier, a barricade, a
            # barrel that is about to go off. The set is in the picture even where the camera
            # does not reach it.
            shot.props.append({"id": slot, "prop_id": thing["asset"], "state": thing.get("state", "default"),
                               "at": [thing["x"], thing.get("y", place.ground)], "exact_y": True})
        for role_id, timeline in shot.actors.items():
            if timeline.holding:
                shot.props.append({"id": f"{role_id}_{timeline.holding}", "prop_id": timeline.holding,
                                   "state": "default", "holder": role_id})

    def _frame(self, shot: Shot, *xs: float, tight: bool = False) -> None:
        """Point the camera: wide on the given points; normal landscape shots stay at zoom=1
        unless a dedicated closeup plate / hi-res closeup is supplied."""
        place = self.place
        allow_tight = bool(shot.extra.get("closeup_plate") or shot.extra.get("hi_closeup"))
        if tight and allow_tight and max(xs) - min(xs) <= 96:
            shot.camera = ("tight", place.camera_x(*xs, view=VIEW_W // 2))
        else:
            shot.camera = ("fixed", place.camera_x(*xs))

    def _everyone(self, shot: Shot) -> list[float]:
        return [timeline.x for timeline in shot.actors.values()]

    # ---- the car

    def _car_asset(self, role: Role) -> str:
        if not role.vehicle:
            raise ScreenplayError(f"{role.id!r} has no vehicle in the cast")
        own = f"{role.vehicle}__{role.char_id}"
        return own if (LIBRARY / "props" / own / "prop.json").is_file() else role.vehicle

    @staticmethod
    def _car_meta(asset: str) -> dict:
        return _read(LIBRARY / "props" / asset / "prop.json")

    def _door(self, asset: str) -> tuple[int, int]:
        """(film frames the door sequence runs, offset from the car's middle to where the driver stands)."""
        sequence = self._car_meta(asset)["door_sequence"]
        return round(sequence["frames"] * FPS / sequence["fps"]), int(sequence["stand_offset"][0])

    def arrive(self, beat: dict) -> None:
        """The car rolls in from the right and stops; the driver opens the door and steps down."""
        role, place = self._role(beat), self.place
        asset = self._car_asset(role)
        door, stand = self._door(asset)
        car_x = place.landmarks.get(str(beat.get("at")), round(place.width * 0.42))
        lines = self._lines_of(beat)
        shot = self._open("calm", "vehicle")
        roll = 42
        shot.least = max(roll + 6 + door + 4, self._need(lines))
        out_at = shot.least - door - 2
        lit = place.dark
        shot.props.append({"id": "car", "prop_id": asset, "state": "driving_lights" if lit else "driving",
                           "at": [car_x + 230, place.ground], "exact_y": True})
        shot.events += [
            {"offset": 0, "op": "prop_move", "prop": "car", "to": [car_x, place.ground], "frames": roll, "ease": "out"},
            {"offset": roll, "op": "prop_state", "prop": "car", "state": "headlights_on" if lit else "occupied"},
            {"offset": roll + 4, "op": "prop_state", "prop": "car", "state": "occupied"},
            {"offset": out_at, "op": "prop_state", "prop": "car", "state": "exit_seq"},
        ]
        shot.sound(0, "suv_v8_loop.wav", 0.5, until=roll + 2)
        shot.sound(out_at + door // 3, "door_thunk.wav", 0.6)
        shot.camera = ("fixed", place.camera_x(car_x))
        self._close(shot, lines)
        place.car = {"owner": role.id, "asset": asset, "x": car_x}
        place.spots[role.id] = {"x": car_x + stand, "facing": -1, "dir": "side",
                                "holding": role.always_holds, "pose": "stand"}
        if beat.get("unload"):
            item = beat["unload"]
            slot, cargo = str(item["thing"]), str(item["asset"])
            path = LIBRARY / "props" / cargo / "prop.json"
            if slot in place.things or not path.is_file() or not _read(path).get("holdable"):
                raise ScreenplayError(f"cannot unload {cargo!r} into {slot!r}")
            validate_holdable_prop_size(cargo)
            place.things[slot] = {"asset": cargo, "state": "default", "holder": role.id}

    def leave(self, beat: dict) -> None:
        """The driver walks to the door, opens it on stage, hands off seamlessly to enter_seq,
        closes the door and pulls away to the left."""
        role, place = self._role(beat), self.place
        if not place.car:
            raise ScreenplayError(f"'leave' in {place.scene_id}: no car is parked here")
        asset, car_x = place.car["asset"], place.car["x"]
        car_states = self._car_meta(asset).get("states") or {}
        open_state = "door_open" if "door_open" in car_states else ("open" if "open" in car_states else None)
        door, stand = self._door(asset)
        lines = self._lines_of(beat)
        first, second = (lines[:1], lines[1:]) if len(lines) > 1 else (lines, [])

        walk = self._open("calm", "vehicle")
        me = walk.actors[role.id]
        start_x = me.x
        walk.props.append({"id": "car", "prop_id": asset, "state": "default", "at": [car_x, place.ground],
                           "exact_y": True})
        # He runs for the door when anyone still has a weapon up, or the place has seen a fight.
        rushed = place.fought or any(pose == "ready" for name, pose in walk.poses.items() if name != role.id)
        if me.holding:
            me.hold("idle", 2 if rushed else 6)
            me.holding = role.always_holds      # slung over the shoulder: the way to the door is unarmed
        walk.poses[role.id] = "stand"
        self._walk(walk, role, car_x + stand, "run" if rushed else "walk")
        me.turn(-1)
        door_at = me.cursor
        if open_state:
            walk.events.append({"offset": door_at, "op": "prop_state", "prop": "car", "state": open_state})
            walk.sound(door_at, "door_thunk.wav", 0.45)
            me.hold("idle", 4 if rushed else 6)
        else:
            me.hold("idle", 2 if rushed else 4)
        if abs(start_x - car_x) > VIEW_W // 2 - 40:
            walk.camera = ("pan", place.camera_x(start_x), place.camera_x(car_x))
        else:
            walk.camera = ("fixed", place.camera_x(car_x))
        self._close(walk, first)

        # Seamless handoff: stage actor leaves the ground on the exact frame enter_seq begins from open_state.
        del place.spots[role.id]
        away = self._open("calm", "vehicle")
        lit = place.dark
        lamps, go = door + 4, door + 12
        away.least = max(go + 54, self._need(second))
        away.props.append({"id": "car", "prop_id": asset, "state": open_state or "default",
                           "at": [car_x, place.ground], "exact_y": True})
        away.events += [
            {"offset": 0, "op": "prop_state", "prop": "car", "state": "enter_seq"},
            {"offset": door, "op": "prop_state", "prop": "car", "state": "occupied"},
            {"offset": lamps, "op": "prop_state", "prop": "car", "state": "headlights_on" if lit else "occupied"},
            {"offset": go, "op": "prop_state", "prop": "car", "state": "driving_lights" if lit else "driving"},
            {"offset": go, "op": "prop_move", "prop": "car", "to": [car_x - 420, place.ground], "frames": 52,
             "ease": "in"},
        ]
        away.sound(door * 2 // 3, "door_thunk.wav", 0.6)
        away.sound(lamps, "suv_v8_loop.wav", 0.55, until=go + 54)
        away.camera = ("fixed", place.camera_x(car_x))
        self._close(away, second)
        place.car = None

    # ---- people moving and doing things

    def _target_x(self, role: Role, target, short: int = 0, coming: int | None = None) -> int:
        """Scene x of a walk target: a landmark, the car, another person, or a share of the street.
        `coming`: for someone who is not in the place yet, the side of the frame he comes in from
        (1 the right, -1 the left)."""
        place = self.place
        outside = place.width + 100 if (coming or 0) > 0 else -100
        here = place.spots[role.id]["x"] if role.id in place.spots else outside if coming else 0
        if isinstance(target, (int, float)):
            return self._clear(role, place.clamp(target * place.width if 0 < target <= 1 else target), coming)
        target = str(target)
        if target in place.landmarks:
            x = place.landmarks[target]
        elif target in self.cast and target in place.spots:
            other_spot = place.spots[target]
            other = other_spot["x"]
            min_gap = self._pair_gap_spots(role, target, other_spot)
            goal = place.clamp(other - (1 if other > here else -1) * max(short, min_gap))
            return place.avoid_occluders(goal, y=place.ground, avoid_xs=[other], min_gap=min_gap - 4)
        elif target in {"car_door", "car", "cover", "car_tail"} and place.car:
            _, stand = self._door(place.car["asset"])
            x = place.car["x"] + (stand if target in {"car_door", "car"} else COVER_BEHIND_CAR)
        elif target in place.things:
            x = place.things[target]["x"]
        else:
            raise ScreenplayError(f"'{target}' is not a landmark, a person or a thing in {place.scene_id}; "
                                  f"landmarks here: {sorted(place.landmarks)}")
        return self._clear(role, place.clamp(x - (1 if x > here else -1) * short), coming)

    def _armed_body(self, role: Role | None, holding, pose) -> bool:
        """A drawn weapon, a ready stance, a weapon baked into every frame, or claws."""
        if holding or pose in {"ready", "aim"}:
            return True
        if role is None:
            return False
        if role.always_holds:
            return True
        if any(weapon_is_natural(str(weapon)) for weapon in role.weapons):
            return True
        return any(bool(name) for name in (role.doc.get("natural_weapons") or []))

    def _pair_gap_spots(self, role: Role, other_id: str, other_spot: dict | None) -> int:
        """How far apart these two may be stood. A weapon, a natural weapon, or a ready stance
        needs the armed standoff; otherwise a body's own breadth is enough."""
        mine = self.place.spots.get(role.id) or {}
        other = other_spot or {}
        other_role = self.cast.get(other_id)
        armed = (
            self._armed_body(role, mine.get("holding"), mine.get("pose"))
            or self._armed_body(other_role, other.get("holding"), other.get("pose"))
        )
        return ARMED_STANDOFF if armed else PERSONAL

    def _body_gap(self, role_a: Role | None, holding_a, pose_a, role_b: Role | None, holding_b, pose_b) -> int:
        armed = self._armed_body(role_a, holding_a, pose_a) or self._armed_body(role_b, holding_b, pose_b)
        return ARMED_STANDOFF if armed else PERSONAL

    def _clear(self, role: Role, x: int, coming: int | None = None) -> int:
        """Two people are never stood on one spot. Someone sent to where another already stands
        (the same landmark, the same share of the street) stops a pace short of him, on the side
        he comes from (for someone walking into the place, the side of the frame he enters by);
        the dead are not in anyone's way. A drawn weapon keeps the armed standoff. Also avoids
        foreground occluders (>30% overlap)."""
        place = self.place
        mine = place.spots.get(role.id)
        need = PERSONAL
        for _pass in range(6):
            changed = False
            for other_id, spot in place.spots.items():
                if other_id == role.id or spot.get("pose") == "down":
                    continue
                min_gap = self._pair_gap_spots(role, other_id, spot)
                need = max(need, min_gap)
                if abs(spot["x"] - x) >= min_gap - 4:
                    continue
                if mine is not None and mine["x"] != spot["x"]:
                    side = 1 if mine["x"] > spot["x"] else -1
                elif coming:
                    side = 1 if coming > 0 else -1
                else:
                    side = 1 if spot["x"] < place.width / 2 else -1       # where there is more room
                nudged = place.clamp(spot["x"] + side * min_gap)
                if abs(nudged - spot["x"]) < min_gap - 4:
                    # The wall ate the pace. The other side of him, when it has more room.
                    alt = place.clamp(spot["x"] - side * min_gap)
                    if abs(alt - spot["x"]) > abs(nudged - spot["x"]):
                        nudged = alt
                if nudged != x:
                    x = nudged
                    changed = True
            if not changed:
                break
        living_xs = [spot["x"] for other_id, spot in place.spots.items()
                     if other_id != role.id and spot.get("pose") != "down"]
        return place.avoid_occluders(x, y=place.ground, avoid_xs=living_xs, min_gap=need - 4)

    def _walk(self, shot: Shot, role: Role, goal: float, pace: str = "walk", y: int | None = None) -> None:
        """Walk someone to `goal`, on his own lane or ending on the lane `y`, without walking
        through anybody. People on the street are solid: when someone stands between him and
        where he is going, he goes round behind them, along the far lane, and comes back to his
        lane beyond the last of them. Where the place has no far lane he stops a pace short of
        the first."""
        place = self.place
        me = shot.actors[role.id]
        lane = me.ground if y is None else int(y)
        side = 1 if goal > me.x else -1
        low, high = min(me.x, goal) + 2, max(me.x, goal) - 2
        standing = [(name, other) for name, other in shot.actors.items()
                    if name != role.id and shot.poses.get(name) != "down" and low < other.x < high]
        blocking = sorted(
            ((name, other) for name, other in standing if abs(other.y - me.ground) <= LANE_APART),
            key=lambda item: item[1].x * side,
        )
        if not blocking:
            me.go(goal, pace, y=y)
            return
        first_name, first = blocking[0]
        last_name, last = blocking[-1]
        gap_first = self._body_gap(role, me.holding, shot.poses.get(role.id), first.role, first.holding, shot.poses.get(first_name))
        gap_last = self._body_gap(role, me.holding, shot.poses.get(role.id), last.role, last.holding, shot.poses.get(last_name))
        behind = place.far < me.ground - LANE_APART and not any(abs(other.y - place.far) <= LANE_APART for _, other in standing)
        if not behind:
            me.go(first.x - side * gap_first, pace, y=y)       # nowhere to pass: he comes up to the first and stops
            return
        before, beyond = first.x - side * gap_first, last.x + side * gap_last
        # Onto the far lane by a pace before the first of them (straight up to it when he is nearer than that already).
        # An open street has no depth to walk: stepping behind a bystander and back down to the
        # near lane is a sidestep, and it must stay in profile. A corridor (or a real walk up
        # or down the floor, which does not come through this detour) still picks front or back
        # from the step itself.
        profile = None if place.is_corridor else "side"
        me.go(before if (before - me.x) * side > 2 else me.x, pace, y=place.far, dir=profile)
        if lane == place.far or (goal - beyond) * side <= 2:
            me.go(goal, pace, y=place.far, dir=profile)
            if lane != place.far:
                me.go(goal, pace, y=lane, dir=profile)
        else:
            me.go(beyond, pace, y=place.far, dir=profile)
            me.go(goal, pace, y=lane, dir=profile)

    def _do(self, shot: Shot, role: Role, activity: str, least: int = 0) -> None:
        """Stage one activity for a person who is already where it happens."""
        me = shot.actors[role.id]
        pose = shot.poses[role.id]
        if activity in {"search", "pickup", "take", "use", "work", "refuel", "fix", "kneel"} and me.holding \
                and not role.always_holds and not role.shown_armed("pickup_low", me.holding):
            me.hold("idle", 10)          # the weapon is put away first: both hands are needed
            me.holding, pose = None, "stand"
        if activity in {"look", "watch", "listen"}:
            me.hold("look_around", max(least, role.length("look_around") if role.has("look_around") else 42))
        elif activity == "search":
            me.hold("look_around", 18).play("pickup_low", 24)
        elif activity in {"pickup", "take"}:
            me.play("pickup_low", 24).hold("use", 24)
        elif activity in {"use", "work", "refuel", "fix"}:
            me.hold("use", max(least, 42))
        elif activity == "kneel":
            me.play("kneel_down")
            pose = "kneel"
        elif activity in {"draw", "draw_gun", "draw_blade"}:
            weapon = {"draw_gun": role.weapon_of("gun"), "draw_blade": role.weapon_of("blade")}.get(
                activity, role.weapon_of("gun") or role.weapon_of("blade"))
            if not weapon:
                raise ScreenplayError(f"{role.id!r} has no such weapon to draw")
            if activity != "draw_gun":
                self._pocket_utilities(shot, role)
            if weapon and not Role.is_gun(weapon):
                # The blade comes out only once the point is clear of the other face.
                self._yield_blade_room(shot, role)
            if me.holding != weapon:
                me.holding = weapon
                me.play("draw_weapon", 8)
                shot.sound(max(0, me.cursor - role.length("draw_weapon") if role.has("draw_weapon") else 0),
                           "rifle_click.wav" if Role.is_gun(weapon) else "blade_draw.wav", 0.6)
            pose = "ready"
        elif activity == "holster":
            me.hold("idle", 10)
            me.holding, pose = role.always_holds, "stand"
        elif activity in {"aim", "guard", "ready"}:
            # Pose only. A held guard here would eat the frames a shot or a blow is timed against.
            pose = "ready"
        elif activity in {"stalk", "prowl", "creep", "step_back", "retreat"}:
            pose = self._menace(shot, role, activity, least)
        elif activity in {"cover", "duck"}:
            pose = "cover"
        elif activity in {"stand", "rise", "lower"}:
            pose = "stand"
        elif activity == "turn":
            # An author who names front, back, left or right already set the pose.
            if not getattr(me, "facing_set", False):
                me.turn(-me.facing)
        elif activity in {"wait", "hold", ""}:
            pass
        elif activity == "reel":
            me.play("stagger", 20)
        else:
            raise ScreenplayError(f"unknown activity {activity!r}")
        shot.poses[role.id] = pose

    def _nearest_actor(self, shot: Shot, role_id: str) -> Timeline | None:
        """The closest living person, the one a stalk or a flinch is aimed at."""
        me = shot.actors[role_id]
        others = [other for name, other in shot.actors.items()
                  if name != role_id and shot.poses.get(name) != "down" and not other.gore]
        if not others:
            return None
        return min(others, key=lambda other: abs(other.x - me.x))

    def _menace(self, shot: Shot, role: Role, activity: str, least: int = 0) -> str:
        """A slow step toward someone (`stalk` / `prowl` / `creep`) or a step away
        (`step_back` / `retreat`). A stalk settles into a guard; a retreat keeps facing them."""
        me = shot.actors[role.id]
        pose = shot.poses[role.id]
        back = activity in {"step_back", "retreat"}
        step = {"creep": 18, "prowl": 22, "stalk": 26, "step_back": 20, "retreat": 20}.get(activity, 22)
        other = self._nearest_actor(shot, role.id)
        if other is None:
            me.hold("idle", max(least, 12))
            return pose
        armed = (
            self._armed_body(role, me.holding, pose)
            or self._armed_body(other.role, other.holding, shot.poses.get(other.role.id))
        )
        min_gap = ARMED_STANDOFF if armed else PERSONAL
        gap_now = abs(other.x - me.x)
        toward = 1 if other.x >= me.x else -1
        if back:
            toward = -toward
        elif gap_now < min_gap:
            # Already inside the standoff: do not step closer. Ease back, or hold if the wall is there.
            toward = -toward
            step = int(min_gap - gap_now)
        else:
            step = int(max(0, min(step, gap_now - min_gap)))
        goal = self.place.clamp(me.x + toward * step)
        if not back and gap_now <= min_gap and abs(goal - other.x) + 0.5 < gap_now:
            goal = me.x
        if abs(goal - me.x) >= 8 or (not back and gap_now < min_gap and abs(goal - me.x) >= 2):
            # A drawn blade or a set of claws often has no walk cycle. Slide in the guard
            # those sheets do have, so the weapon stays in the hand.
            if me.holding and not role.shown_armed("walk", me.holding):
                guard = role.stance(me.holding)
                me._add(role.act(guard, me.holding), 14, to_x=goal, ghost=2)
            else:
                me.go(goal, "walk")
        me.turn(1 if other.x >= me.x else -1)
        if not back and me.holding:
            pose = "ready"
        me.hold(role.stance(me.holding) if pose == "ready" else "idle", max(8, least))
        return pose

    def _meanwhile(self, shot: Shot, beat: dict) -> None:
        """What everyone else does during this beat: a look, a guard, a slow stalk, a step back."""
        for name, activity in (beat.get("meanwhile") or {}).items():
            if name not in shot.actors:
                raise ScreenplayError(f"meanwhile: {name!r} is not in this place")
            self._do(shot, self.cast[name], str(activity))

    @staticmethod
    def _carried(role: Role, armed) -> str | None:
        """The weapon in hand as someone comes into a place: named, or `true` for their gun or blade."""
        if armed is True:
            return role.weapon_of("gun") or role.weapon_of("blade")
        if armed:
            if str(armed) not in role.weapons:
                raise ScreenplayError(f"{role.id!r} does not carry {armed!r}")
            return str(armed)
        return role.always_holds

    @staticmethod
    def _read_facing(beat: dict, facing: int) -> tuple[int, str]:
        """`(facing, dir)` from a beat. Front and back keep the left/right he already had.

        `facing` 1 and -1 are which way a profile looks. `dir` is the view: side, or the
        camera-facing front, or the back turned to the camera.
        """
        name = beat.get("facing")
        if name == "right":
            return 1, "side"
        if name == "left":
            return -1, "side"
        if name == "front":
            return facing, "front"
        if name == "back":
            return facing, "back"
        return facing, "side"

    def _apply_facing(self, timeline: Timeline, beat: dict) -> None:
        """Honor an explicit `facing` on this beat. Left and right are profile; front and back are depth."""
        if beat.get("facing") not in {"front", "back", "left", "right"}:
            return
        face, dir_name = self._read_facing(beat, timeline.facing)
        timeline.facing = face
        timeline.dir = dir_name
        timeline.facing_set = True

    def _corridor_depth(self, place: Place, me: Timeline, goal: float, beat: dict) -> int | None:
        """How far up or down the picture a corridor step goes when the beat names front or back.

        The step has to be deep enough that it reads as walking into the hall or out toward
        the camera, not as a crab-walk along the floor.
        """
        if not place.is_corridor:
            return None
        named = beat.get("facing")
        if named not in {"front", "back"}:
            return None
        run = abs(float(goal) - me.x)
        depth = max(16, int(math.ceil(run * 0.65)))
        if named == "back":
            return max(place.far, int(me.y) - depth)
        return min(place.ground + 56, int(me.y) + depth)

    def _settle_corridor_dir(self, shot: Shot, role: Role, beat: dict) -> None:
        """After walking up a corridor, hold the view he arrived in.

        Back when he is still looking up the hall toward the far end. Side when the beat
        turns him toward another person.
        """
        me = shot.actors[role.id]
        action = me.role.act("idle", me.holding)
        named = beat.get("facing")
        if named in {"left", "right"} or beat.get("toward"):
            me.dir = "side"
        elif named in {"front", "back"}:
            me.dir = named if me.role.has_distinct_dir(action, str(named), me.holding) else "side"
        elif me.role.has_distinct_dir(action, "back", me.holding):
            me.dir = "back"
        me.hold("idle", 8)

    def present(self, beat: dict) -> None:
        """Someone is already standing in the place when the sequence opens. Takes no screen time.
        With `parked`, his car is already parked beside him so a cold-open fight has cover and a getaway."""
        role, place = self._role(beat), self.place
        holding = self._carried(role, beat.get("armed"))
        default_at = 0.6
        if beat.get("parked") and role.vehicle and not place.car:
            asset = self._car_asset(role)
            _, stand = self._door(asset)
            car_x = place.landmarks.get(str(beat.get("car_at")), round(place.width * 0.32))
            place.car = {"owner": role.id, "asset": asset, "x": car_x}
            default_at = place.clamp(car_x + stand)
        x = self._target_x(role, beat.get("at", default_at))
        face, dir_name = self._read_facing(beat, -1)
        place.spots[role.id] = {"x": x, "facing": face, "dir": dir_name, "holding": holding,
                                "pose": "ready" if beat.get("aiming") else "stand"}

    def enter(self, beat: dict) -> None:
        """Someone walks into the place from the edge of the frame and stops."""
        role, place = self._role(beat), self.place
        side = 1 if beat.get("from", "right") == "right" else -1
        holding = self._carried(role, beat.get("armed"))
        if beat.get("toward"):
            other = self._spot(self._role(beat, "toward"))["x"]
            # He stops where what he carries is used from: a gun at its range, a blade a few paces off.
            apart = int(beat.get("apart") or (role.range(holding)[1] if Role.is_gun(holding) else BLADE_RANGE))
            stop = place.clamp(other + side * apart)
        elif beat.get("to") is not None:
            stop = self._target_x(role, beat["to"], coming=side)
        else:
            stop = self._clear(role, place.clamp(place.width / 2 + side * 60), side)
        lines = self._lines_of(beat)
        shot = self._open("calm", beat.get("mood", "threat" if holding else "quiet"))
        camera_x = place.camera_x(*(self._everyone(shot) + [stop]))
        # An open street: he comes in from outside the frame, even where the frame ends at the
        # end of the street, so nobody is found standing half in the picture when the shot opens.
        # A corridor or a walled side has no off-screen pavement. He steps in from the near
        # foreground opening, already inside the walkable span, and walks up the floor.
        walled_entry = place.is_corridor or (side < 0 and place.left_walled) or (side > 0 and place.right_walled)
        if not walled_entry:
            start = camera_x + VIEW_W + 14 if side > 0 else camera_x - 14
            start_y = place.ground
        else:
            inner_lo = int(place.walk[0]) + 6
            inner_hi = int(place.walk[1]) - 6
            if inner_lo > inner_hi:
                inner_lo, inner_hi = int(place.walk[0]), int(place.walk[1])
            # side < 0 enters from the left, so he starts a step to the left of where he stops.
            start = int(max(inner_lo, min(inner_hi, round(stop + side * 16))))
            start_y = min(place.height - 8, place.ground + 56)
        face, dir_name = self._read_facing(beat, -side)
        me = Timeline(role, start, start_y, face, holding, dir_name=dir_name)
        me.ground = place.ground
        shot.actors[role.id] = me
        shot.poses[role.id] = "ready" if beat.get("aiming", bool(holding)) else "stand"
        place.spots[role.id] = {"x": start, "facing": face, "dir": dir_name, "holding": holding,
                                "pose": shot.poses[role.id]}
        after = int(beat.get("after", 2))
        me.hold("idle", after)
        pace = beat.get("pace") or ("run" if beat.get("mood") in {"urgent", "alarm", "fight"} or (holding and place.fought) else "walk")
        self._walk(shot, role, stop, pace, y=place.ground)
        if beat.get("facing") in {"front", "back", "left", "right"}:
            self._apply_facing(me, beat)
        else:
            me.turn(-side)
        if place.is_corridor:
            # The walk up the floor (dy about -56) is back when the sheet has that view.
            # Hold it if he is still looking up the hall; turn side when he faces a person.
            self._settle_corridor_dir(shot, role, beat)
        if holding and shot.poses[role.id] == "ready":
            # Someone walks in with a weapon up: whoever is standing about turns to face it.
            for other_id, other in shot.actors.items():
                if other_id == role.id or shot.poses[other_id] != "stand" or other_id in (beat.get("meanwhile") or {}):
                    continue
                other.hold("idle", after + 10).turn(1 if stop > other.x else -1)
        self._meanwhile(shot, beat)
        shot.camera = ("fixed", camera_x)
        self._close(shot, lines)

    def walk(self, beat: dict) -> None:
        """Someone walks to a landmark, the car, another person or a share of the street."""
        role, place = self._role(beat), self.place
        self._spot(role)
        lines = self._lines_of(beat)
        shot = self._open("calm", beat.get("mood", "quiet"))
        me = shot.actors[role.id]
        self._apply_facing(me, beat)
        start = me.x
        if beat.get("by") is not None:
            goal = place.clamp(start + float(beat["by"]))
        else:
            goal = self._target_x(role, beat["to"], int(beat.get("short", 0)))
        if shot.poses[role.id] in {"cover", "kneel", "ready"}:
            shot.poses[role.id] = "stand"
        # With a weapon pointed at him, or when the beat is urgent, he runs.
        hurried = beat.get("mood") in {"urgent", "alarm", "fight"} or any(
            pose == "ready" for name, pose in shot.poses.items() if name != role.id)
        me.hold("idle", 2 if hurried else 4)
        depth_y = self._corridor_depth(place, me, goal, beat)
        self._walk(shot, role, goal, beat.get("pace") or ("run" if hurried else "walk"), y=depth_y)
        if beat.get("then"):
            self._do(shot, role, str(beat["then"]))
        elif beat.get("face"):
            me.turn(1 if beat["face"] == "right" else -1)
        # A spoken line over a walk is a shout on the move: the mouth works once he has covered
        # the ground, and the line itself is heard across the whole shot.
        if beat.get("line") and not me.holding and role.has("talk") and role.shown_armed("talk", me.holding):
            me.hold("talk", 14)
        self._meanwhile(shot, beat)
        others = [x for name, x in ((n, t.x) for n, t in shot.actors.items()) if name != role.id]
        if abs(goal - start) > 110:
            shot.camera = ("pan", place.camera_x(start), place.camera_x(goal, *others) if others and
                           max(abs(goal - x) for x in others) < 230 else place.camera_x(goal))
        else:
            shot.camera = ("fixed", place.camera_x(start, goal))
        self._close(shot, lines)

    def act(self, beat: dict) -> None:
        """Someone does something: look, search, use, kneel, draw, take cover... Where they stand,
        or `at` a landmark, a thing or a person, in which case they go there first: what the words
        say is done at the gate is done at the gate. With `thing` (something placed in the street)
        it is done to that thing, and `state` is how the thing is left: part-way through, when his
        hands are on it, the thing changes (a bar is taken up from the ground). `then` is a second
        activity done straight after the first, and `leaves` the state the thing is in after
        that one (the bar is set across the doors)."""
        role, place = self._role(beat), self.place
        self._spot(role)
        lines = self._lines_of(beat)
        shot = self._open("calm", beat.get("mood", "quiet"))
        activity = str(beat.get("act") or beat["do"])
        me = shot.actors[role.id]
        self._apply_facing(me, beat)
        start = me.x
        slot = beat.get("thing")
        thing = None
        thing_meta = {}
        carry = beat.get("carry", False)
        if slot is not None:
            slot = str(slot)
            if slot not in place.things:
                raise ScreenplayError(f"'{activity}': no thing {slot!r} in {place.scene_id}; put it there with 'place'")
            thing = place.things[slot]
            thing_meta = _read(LIBRARY / "props" / thing["asset"] / "prop.json")
            if thing_meta.get("holdable"):
                validate_holdable_prop_size(thing["asset"])
        if carry and (activity not in {"pickup", "take"} or not thing_meta.get("holdable") or thing.get("holder")):
            raise ScreenplayError(f"'{activity}': carry requires picking up a placed, holdable prop")
        if carry and me.holding and not role.always_holds:
            me.hold("idle", 10)
            me.holding = None
            shot.poses[role.id] = "stand"
        held_by_me = thing is not None and thing.get("holder") == role.id
        if beat.get("throw_at"):
            target = self._role(beat, "throw_at")
            self._spot(target)
            if slot is None or thing is None:
                raise ScreenplayError(f"'{activity}': throw_at needs a thing already placed")
            self._throw_held(shot, role, target, slot, beat.get("state"))
            self._meanwhile(shot, beat)
            self._frame(shot, *self._everyone(shot))
            self._close(shot, lines)
            return
        if beat.get("stow") or beat.get("pocket"):
            self._stow_requested(shot, role, beat)
        # A prop already in this person's hand is not a spot on the road. Do not walk onto
        # thing["x"] (it is None) and do not lay the prop at their feet.
        where = beat.get("at")
        if where is None and slot is not None and not held_by_me:
            where = slot
        if where is not None:
            goal = self._target_x(role, where, int(beat.get("short", 0)))
            thing_y = place.ground
            if thing is not None and thing.get("y") is not None:
                thing_y = int(thing["y"])
            # Something at the foot of the wall is reached from the far lane, right in front of it.
            deep = beat.get("lane") == "far" or (thing is not None and not held_by_me and thing_y < place.far) \
                or (beat.get("lane") is None and where in place.landmarks and place.back < place.far)
            lane = place.far if deep else place.ground
            if abs(goal - me.x) >= 2 or lane != me.y:
                if shot.poses[role.id] in {"cover", "kneel", "ready"}:
                    shot.poses[role.id] = "stand"
                me.hold("idle", 6)
                self._walk(shot, role, goal, beat.get("pace", "walk"), y=lane)
            if thing is not None and not held_by_me and thing.get("x") is not None and abs(thing["x"] - me.x) >= 2:
                me.turn(1 if thing["x"] > me.x else -1)
        if beat.get("put_down"):
            carried_slot = str(beat["put_down"])
            carried = place.things.get(carried_slot, {})
            if carried.get("holder") != role.id:
                raise ScreenplayError(f"{role.id!r} cannot set down {carried_slot!r} without carrying it")
            shot.props.append({"id": carried_slot, "prop_id": carried["asset"],
                               "state": carried["state"], "holder": role.id})
            begins = me.cursor
            me.play("pickup_low", 24)
            contact = begins + max(1, round((me.cursor - begins) * 0.52))
            at = [place.clamp(me.x + me.facing * 18), me.y]
            shot.events.append({"offset": contact, "op": "prop_place", "prop": carried_slot, "at": at})
            carried.update(x=at[0], y=at[1], holder=None)
        if thing is not None:
            # The thing is in this shot as it was; it changes when his hands are on it.
            # Held props stay in the hand (x is None). They are never given a ground point.
            if thing.get("holder"):
                if held_by_me:
                    thing["pocket"] = False
                self._ensure_held_prop(shot, slot, thing)
            elif thing.get("x") is not None:
                shot.props.append({"id": slot, "prop_id": thing["asset"], "state": thing.get("state", "default"),
                                   "at": [thing["x"], thing.get("y", place.ground)], "exact_y": True})
        auto_handoff_slots: list[str] = []
        if thing is not None and not beat.get("put_down") and (
            activity in {"use", "work", "refuel", "fix", "place"} or beat.get("state") or beat.get("leaves")
        ):
            for held_slot, held_thing in place.things.items():
                if held_slot != slot and held_thing.get("holder") == role.id:
                    auto_handoff_slots.append(held_slot)
                    if not any(prop["id"] == held_slot for prop in shot.props):
                        shot.props.append({"id": held_slot, "prop_id": held_thing["asset"],
                                           "state": held_thing.get("state", "default"), "holder": role.id})
        steps = [(activity, beat.get("state"))] + ([(str(beat["then"]), beat.get("leaves"))] if beat.get("then") else [])
        for index, (doing, state) in enumerate(steps):
            begins = me.cursor
            take = bool(carry) and index == 0
            if take and thing is not None:
                carry_acts = list((role.doc.get("carry_actions") or {}).get(thing["asset"]) or [])
                has_variant = (LIBRARY / "characters" / role.char_id / "variants" / f"{thing['asset']}.png").is_file()
                if role.has("pickup_low"):
                    me.play("pickup_low", 24)
                hold_act = "use"
                if carry_acts:
                    hold_act = "use" if "use" in carry_acts else ("idle" if "idle" in carry_acts else carry_acts[0])
                elif role.has("use"):
                    hold_act = "use"
                else:
                    hold_act = "idle"
                me.hold(hold_act, max(24, self._need(lines) - me.cursor if index == len(steps) - 1 else 24))
            else:
                self._do(shot, role, doing, max(0, self._need(lines) - begins) if index == len(steps) - 1 else 0)
            if thing is None or not (state or take):
                continue
            if state and str(state) not in thing_meta.get("states", {}):
                raise ScreenplayError(f"'{doing}': prop {thing['asset']!r} has no state {state!r}")
            # At the lowest point of a stoop; half-way through anything else.
            share = 0.3 if doing in {"pickup", "take", "search"} else 0.5
            moment = begins + max(1, round((me.cursor - begins) * share))
            if state and auto_handoff_slots:
                # A crate has to be set down before both hands work a machine. A phone, a lamp,
                # a compass or a talisman goes into a pocket instead of onto the asphalt, unless
                # the beat asked to put it down.
                dropping = []
                for held_slot in auto_handoff_slots:
                    held_thing = place.things[held_slot]
                    if _is_utility_prop(held_thing) and str(beat.get("put_down") or "") != held_slot:
                        held_thing["pocket"] = True
                        self._ensure_held_prop(shot, held_slot, held_thing)
                    else:
                        dropping.append(held_slot)
                auto_handoff_slots = dropping
                if auto_handoff_slots:
                    # Auto-insert prop placement/transfer into the mechanism before changing its state
                    # so carried props never vanish without an explicit ownership event.
                    drop_pt = [place.clamp(me.x + me.facing * 14), me.y]
                    if thing.get("x") is None:
                        mech_pt = list(drop_pt)
                    else:
                        mech_y = thing.get("y") if thing.get("y") is not None else place.ground
                        mech_pt = [int(thing["x"]), int(mech_y)]
                    place_at = max(begins, moment - 4)
                    for held_slot in auto_handoff_slots:
                        held_thing = place.things[held_slot]
                        shot.events.append({"offset": place_at, "op": "prop_place", "prop": held_slot, "at": drop_pt})
                        if drop_pt != mech_pt and moment - place_at >= 2:
                            shot.events.append({
                                "offset": place_at + 1, "op": "prop_move", "prop": held_slot,
                                "to": mech_pt, "frames": max(1, moment - place_at - 1), "ease": "out",
                            })
                            held_thing.update(x=mech_pt[0], y=mech_pt[1], holder=None, pocket=False)
                        else:
                            held_thing.update(x=drop_pt[0], y=drop_pt[1], holder=None, pocket=False)
                    auto_handoff_slots = []
            if state:
                shot.events.append({"offset": moment, "op": "prop_state", "prop": slot, "state": str(state)})
                thing["state"] = str(state)
                # Holder stays. The prop entry above still names the state the shot opened on;
                # prop_state is what changes it in the hand.
                if thing.get("asset") == "talisman_paper" and str(state) == "burning":
                    shot.sound(moment, _sfx_exists_or_fallback("talisman_ignite.wav", "fire_crackle.wav"), 0.7)
            if take:
                ev: dict = {"offset": moment, "op": "prop_take", "prop": slot, "actor": role.id, "carry": True}
                if (role.doc.get("carry_actions") or {}).get(thing["asset"]) or (
                    LIBRARY / "characters" / role.char_id / "variants" / f"{thing['asset']}.png"
                ).is_file():
                    ev["carry_variant"] = thing["asset"]
                shot.events.append(ev)
                thing["holder"] = role.id
            shot.sound(moment, str(beat.get("sound", "door_thunk.wav")), 0.5)
        self._meanwhile(shot, beat)
        if where is not None:
            # The camera stays with him and what he does it to, whoever else lies about the street.
            if abs(me.x - start) > 110:
                shot.camera = ("pan", place.camera_x(start), place.camera_x(me.x))
            else:
                shot.camera = ("fixed", place.camera_x(start, me.x))
            self._close(shot, lines)
            return
        if beat.get("close"):
            self._frame(shot, *[x for x in self._everyone(shot) if abs(x - me.x) <= 96], tight=True)
        else:
            # Everyone in view; alone, he shares the frame with the car when it is near.
            xs = self._everyone(shot)
            car = self.place.car
            if len(xs) == 1 and car and abs(car["x"] - me.x) < 150:
                xs.append(car["x"])
            self._frame(shot, *xs)
        self._close(shot, lines)

    def say(self, beat: dict) -> None:
        """Someone speaks. A tight two-shot when the listener is near, otherwise everyone in view.

        The picture must keep moving while the words are heard: a figure that stands in one
        pose for the whole line reads as a still photograph. So the line is covered in short
        pieces -- the mouth moves, then the eyes, then the body shifts -- and the pieces are
        put back to back so the shot still lasts exactly as long as the line needs."""
        role = self._role(beat)
        self._spot(role)
        lines = self._lines_of(beat)
        shot = self._open("calm", beat.get("mood", "tense"))
        me = shot.actors[role.id]
        self._apply_facing(me, beat)
        rest, extra = self._rest(role, shot.poses[role.id], me.holding)
        # He gestures as he talks, unless that would mean lowering a weapon he is pointing.
        free = shot.poses[role.id] == "stand" and role.has("talk") and role.shown_armed("talk", me.holding)
        me.hold(rest, LEAD, **extra)
        if free:
            me.hold("talk", max(24, self._need(lines) - LEAD - TAIL), **({} if free else extra))
        else:
            self._speak(me, role, rest, extra, max(24, self._need(lines) - LEAD - TAIL))
        self._meanwhile(shot, beat)
        xs = self._everyone(shot)
        self._frame(shot, *xs, tight=len(xs) > 1 and not beat.get("wide"))
        self._close(shot, lines)

    def _speak(self, me: "Timeline", role: Role, rest: str, extra: dict, frames: int) -> None:
        """Cover a line with a body that keeps moving, for a figure whose sheet has no talking
        pose to play. The pieces are the ones the sheet does have: the eyes go round, the head
        turns, the stance shifts. The weapon stays where it is."""
        pieces = []
        if role.has("look_around") and role.shown_armed("look_around", me.holding):
            pieces.append("look_around")
        if role.has("alert_idle") and role.shown_armed("alert_idle", me.holding):
            pieces.append("alert_idle")
        pieces.append(rest)
        if len(pieces) == 1:
            # Nothing else to fall back on: the figure holds the one pose it has. Splitting
            # it would only restart the same animation, which reads as a stutter.
            me.hold(rest, frames, **extra)
            return
        # The first piece is short: the figure settles into the line, then works through it.
        left = frames
        index = 0
        while left > 0:
            piece = pieces[index % len(pieces)]
            # Each piece is played for one of its own cycles, so the animation never
            # restarts halfway through a movement.
            length = role.length(piece) if role.has(piece) else 24
            take = min(left, length)
            if left - take < 8 and index + 1 < len(pieces):
                take = left - 4
            if take <= 0:
                break
            me.hold(piece, take, **extra)
            left -= take
            index += 1

    def hold(self, beat: dict) -> None:
        """Nobody moves: a standoff, a pause, a look at what is left."""
        lines = self._lines_of(beat)
        shot = self._open("calm", beat.get("mood", "tense"))
        if beat.get("mood") == "aftermath":
            for role_id, pose in shot.poses.items():
                if pose in {"ready", "cover"}:
                    shot.poses[role_id] = "stand"       # it is over: weapons come down
        who = beat.get("who")
        if who in shot.actors:
            self._apply_facing(shot.actors[who], beat)
        elif beat.get("facing") in {"front", "back", "left", "right"}:
            for timeline in shot.actors.values():
                self._apply_facing(timeline, beat)
        self._meanwhile(shot, beat)
        xs = self._everyone(shot) or [self.place.width / 2]
        self._frame(shot, *xs, tight=bool(beat.get("close")))
        shot.least = 40
        self._close(shot, lines)

    def closeup(self, beat: dict) -> None:
        """A full-screen close-up picture: eyes, a hand on a trigger, a grip on a hilt."""
        plate = str(beat.get("plate") or "")
        if not (LIBRARY / "closeups" / plate).is_dir():
            if any(plate == f"{role.char_id}_eyes" for role in self.cast.values()):
                # The face of someone in the cast that nobody has drawn (yet): stay close on the
                # people, with the same words over it.
                stay = {**beat, "do": "hold", "close": True}
                self.spoken[id(stay)] = self._lines_of(beat)
                return self.hold(stay)
            raise ScreenplayError(f"no close-up {plate!r} in the library")
        lines = self._lines_of(beat)
        shot = self._open("closeup", "closeup")
        shot.extra["closeup_plate"] = plate
        shot.least = 48
        if beat.get("sound"):
            shot.sound(8, str(beat["sound"]), 0.3, until=10_000)
        shot.sound(2, "tension_hit.wav", 0.5)
        self._close(shot, lines)

    def place_thing(self, beat: dict) -> None:
        """Something stands in the street from now on (a barrel, a crate), in the `state` given.
        A thing that belongs to what stands behind the street (the bar of a gate; its prop.json
        says "stands": "back") is put at the foot of that, at the landmark itself. Takes no
        screen time."""
        slot, asset = str(beat["thing"]), str(beat["asset"])
        if not (LIBRARY / "props" / asset).is_dir():
            raise ScreenplayError(f"no prop {asset!r} in the library")
        meta = _read(LIBRARY / "props" / asset / "prop.json")
        if meta.get("holdable"):
            validate_holdable_prop_size(asset)
        state = str(beat.get("state", "default"))
        if state not in meta.get("states", {"default": {}}):
            raise ScreenplayError(f"prop {asset!r} has no state {state!r}; it has {sorted(meta.get('states', {}))}")
        holder_name = beat.get("holder") or beat.get("in_hand")
        if holder_name:
            if not meta.get("holdable"):
                raise ScreenplayError(f"place {slot!r}: {asset!r} is not holdable, so it cannot start in a hand")
            if str(holder_name) not in self.cast:
                raise ScreenplayError(f"place {slot!r}: holder {holder_name!r} is not in the cast")
            self.place.things[slot] = {
                "asset": asset, "state": state, "holder": str(holder_name), "x": None, "y": None,
            }
            return
        near = beat.get("near")
        back = meta.get("stands") == "back"
        if near in self.cast and near in self.place.spots:
            x = self.place.spots[near]["x"] + int(beat.get("offset", 34))
        elif back and str(beat.get("at")) in self.place.landmarks:
            x = self.place.landmarks[str(beat["at"])]         # exactly there: nobody walks on that line
        else:
            x = self._target_x(next(iter(self.cast.values())), beat.get("at", 0.8))
        self.place.things[slot] = {"asset": asset, "x": self.place.clamp(x), "state": state}
        if beat.get("y") is not None:
            y = beat["y"]
            if not isinstance(y, (int, float)) or isinstance(y, bool):
                raise ScreenplayError(f"place {slot!r}: y must be an absolute scene coordinate")
            self.place.things[slot]["y"] = int(round(y))
        if back:
            self.place.things[slot]["y"] = int(beat.get("y", self.place.back))

    def move_prop(self, beat: dict) -> None:
        """Move a placed ground prop while the camera holds on its departure or arrival."""
        slot = str(beat.get("thing") or "")
        thing = self.place.things.get(slot)
        if thing is None or thing.get("holder"):
            raise ScreenplayError(f"'move_prop': no ground prop {slot!r} in {self.place.scene_id}; place it first")
        target = beat.get("to")
        if not isinstance(target, (list, tuple)) or len(target) != 2 or any(
                not isinstance(value, (int, float)) or isinstance(value, bool) for value in target):
            raise ScreenplayError("'move_prop': to must be a [x, y] scene point")
        frames = beat.get("frames")
        if not isinstance(frames, int) or isinstance(frames, bool) or frames <= 0:
            raise ScreenplayError("'move_prop': frames must be a positive integer")
        ease = str(beat.get("ease", "linear"))
        if ease not in {"linear", "in", "out", "inout"}:
            raise ScreenplayError("'move_prop': ease must be linear, in, out, or inout")
        lines = self._lines_of(beat)
        shot = self._open("calm", beat.get("mood", "vehicle"))
        start = [int(thing["x"]), int(thing.get("y", self.place.ground))]
        end = [int(round(target[0])), int(round(target[1]))]
        if self.play.get("asset_profile") and start == end:
            raise ScreenplayError(f"'move_prop': {slot!r} needs a destination different from its starting point")
        state = str(beat.get("state", thing.get("state", "default")))
        meta = _read(LIBRARY / "props" / thing["asset"] / "prop.json")
        states = meta.get("states", {})
        if state not in states:
            raise ScreenplayError(f"'move_prop': prop {thing['asset']!r} has no state {state!r}")
        shot.props.append({"id": slot, "prop_id": thing["asset"], "state": thing.get("state", "default"),
                           "at": start, "exact_y": True})
        shot.events.append({"offset": 0, "op": "prop_move", "prop": slot, "to": end,
                            "frames": frames, "ease": ease})
        if state != thing.get("state", "default"):
            shot.events.append({"offset": 0, "op": "prop_state", "prop": slot, "state": state})
        camera_x = beat.get("camera_x")
        if camera_x is None:
            camera_x = self.place.camera_x(start[0])
        if not isinstance(camera_x, (int, float)) or isinstance(camera_x, bool):
            raise ScreenplayError("'move_prop': camera_x must be a scene coordinate")
        top = min(start[1], end[1]) - int(meta.get("cell", [0, 0])[1]) - 10
        camera_y = max(0, min(CAMERA_Y, top))
        shot.camera = ("fixed", max(0, min(self.place.width - VIEW_W, int(round(camera_x)))), camera_y)
        self._close(shot, lines)
        thing.update(x=end[0], y=end[1], state=state)

    def _ensure_held_prop(self, shot: Shot, slot: str, thing: dict) -> None:
        """One entry for a prop that is in someone's hand. Later shots keep it via _dress."""
        entry = {
            "id": slot,
            "prop_id": thing["asset"],
            "state": thing.get("state", "default"),
            "holder": thing.get("holder"),
        }
        if thing.get("pocket"):
            entry["pocket"] = True
        for prop in shot.props:
            if prop.get("id") != slot:
                continue
            prop.pop("at", None)
            prop.pop("exact_y", None)
            prop.update(entry)
            if not thing.get("pocket"):
                prop.pop("pocket", None)
            return
        shot.props.append(entry)

    def _pocket_utilities(self, shot: Shot, role: Role) -> None:
        """A drawn blade leaves phones, lamps, compasses and paper talismans in a pocket.
        They stay held, so the picture checker does not see them vanish, and they are not
        dropped on the street unless the beat says put_down."""
        for slot, thing in self.place.things.items():
            if thing.get("holder") != role.id or thing.get("consumed") or thing.get("pocket"):
                continue
            if not _is_utility_prop(thing):
                continue
            thing["pocket"] = True
            self._ensure_held_prop(shot, slot, thing)

    def _stow_requested(self, shot: Shot, role: Role, beat: dict) -> None:
        token = beat.get("pocket", beat.get("stow"))
        if token is True or str(token).lower() in {"true", "1", "all"}:
            slots = [name for name, thing in self.place.things.items()
                     if thing.get("holder") == role.id and _is_utility_prop(thing)]
        else:
            slots = [str(token)]
        for slot in slots:
            thing = self.place.things.get(slot)
            if thing is None or thing.get("holder") != role.id:
                if token is not True:
                    raise ScreenplayError(f"{role.id!r} cannot pocket {slot!r}")
                continue
            thing["pocket"] = True
            self._ensure_held_prop(shot, slot, thing)

    def throw_prop(self, beat: dict) -> None:
        """Throw the thing in hand. A talisman leaves the hand burning, flies level with the
        chest, and bursts on the target's torso."""
        role, place = self._role(beat), self.place
        self._spot(role)
        target = self._role(beat, "throw_at" if beat.get("throw_at") else "at")
        self._spot(target)
        slot = beat.get("thing")
        if slot is None or str(slot) not in place.things:
            raise ScreenplayError("'throw_prop' needs a thing that was placed")
        lines = self._lines_of(beat)
        shot = self._open("calm", beat.get("mood", "fight"))
        self._throw_held(shot, role, target, str(slot), beat.get("state") or (
            "burning" if place.things[str(slot)].get("asset") == "talisman_paper" else None
        ))
        self._meanwhile(shot, beat)
        self._frame(shot, *self._everyone(shot))
        self._close(shot, lines)

    def _throw_held(self, shot: Shot, role: Role, target: Role, slot: str, state) -> None:
        place = self.place
        thing = place.things[slot]
        meta = _read(LIBRARY / "props" / thing["asset"] / "prop.json")
        if not meta.get("holdable"):
            raise ScreenplayError(f"'{thing['asset']}' cannot be thrown from the hand")
        me, victim = shot.actors[role.id], shot.actors[target.id]
        if thing.get("holder") not in (None, role.id):
            raise ScreenplayError(f"{role.id!r} cannot throw {slot!r}; {thing.get('holder')!r} is holding it")
        if thing.get("holder") != role.id:
            if thing.get("x") is None:
                raise ScreenplayError(f"{role.id!r} is not holding {slot!r}")
            shot.props.append({
                "id": slot, "prop_id": thing["asset"], "state": thing.get("state", "default"),
                "at": [thing["x"], thing.get("y") if thing.get("y") is not None else place.ground],
                "exact_y": True,
            })
            shot.events.append({"offset": me.cursor, "op": "prop_take", "prop": slot, "actor": role.id})
            thing.update(holder=role.id, x=None, y=None, pocket=False)
        thing["pocket"] = False
        thing["holder"] = role.id
        old_state = str(thing.get("state") or "default")
        if not state and thing.get("asset") == "talisman_paper" and old_state != "burning":
            state = "burning"
        self._ensure_held_prop(shot, slot, thing)
        me.turn(1 if victim.x >= me.x else -1)
        if state and str(state) != old_state:
            if str(state) not in meta.get("states", {}):
                raise ScreenplayError(f"throw {slot!r}: prop {thing['asset']!r} has no state {state!r}")
            moment = me.cursor + 1
            shot.events.append({"offset": moment, "op": "prop_state", "prop": slot, "state": str(state)})
            thing["state"] = str(state)
            if thing.get("asset") == "talisman_paper" and str(state) == "burning":
                shot.sound(moment, _sfx_exists_or_fallback("talisman_ignite.wav", "fire_crackle.wav"), 0.75)
        begins = me.cursor
        # A paper talisman (or a phone, a lamp) is posed on the measured grip, not on a sword
        # slash. Slash has no chest grip, so the prop vanished for the windup and the strict
        # held-prop check called it unposed.
        thrown_grip = grip_class_of(str(thing.get("asset") or ""))
        if thrown_grip and role.has("use") and _grip_covers(role.doc, thrown_grip, "use"):
            me._add("use", 16)
        elif role.has("slash"):
            me.play("slash", 12)
        elif role.has("use"):
            me.hold("use", 16)
        else:
            me.hold("idle", 12)
        release = begins + max(2, round((me.cursor - begins) * 0.45))
        origin = [int(round(me.x + me.facing * 14)), int(me.y - 38)]
        dest = [int(round(victim.x)), int(round(victim.y - 38))]
        flight = 8
        shot.events.append({
            "offset": release, "op": "prop_place", "prop": slot, "at": origin, "airborne": True,
        })
        shot.events.append({
            "offset": release, "op": "prop_move", "prop": slot, "to": dest,
            "frames": flight, "ease": "linear", "consume": True,
        })
        impact = release + flight
        if thing.get("asset") == "talisman_paper":
            burst_id = f"{slot}_burst"
            shot.props.append({
                "id": burst_id, "prop_id": "talisman_burst", "state": "default",
                "at": [int(round(victim.x)), int(round(victim.y - 10))],
                "exact_y": True, "airborne": True, "ephemeral": True, "show_at": impact,
            })
            shot.sound(impact, _sfx_exists_or_fallback("talisman_sear_hit.wav", "hit_impact.wav"), 0.9)
        else:
            shot.sound(impact, hit_sfx(None, target.material), 0.8)
        shot.sound(release, "whoosh.wav", 0.45)
        thing.update(x=dest[0], y=dest[1], holder=None, pocket=False, consumed=True, airborne=True)

    # ---- fights

    def _arm(self, shot: Shot, role: Role, kind: str) -> Timeline:
        """Make sure the attacker has the right weapon in hand and is in the ready pose."""
        me = shot.actors[role.id]
        weapon = role.weapon_of(kind)
        if not weapon:
            raise ScreenplayError(f"{role.id!r} has no {kind} in the cast")
        if kind == "blade":
            self._pocket_utilities(shot, role)
        if me.holding != weapon:
            # The draw itself is a still pose. Open the gap before the weapon comes out,
            # or the first frame of draw_weapon is already inside the other body.
            if not Role.is_gun(weapon):
                self._yield_blade_room(shot, role)
            me.holding = weapon
            me.play("draw_weapon", 6)
        if shot.poses[role.id] in {"cover", "kneel"} and kind == "gun":
            me.hold(role.stance(weapon), 8)      # rises out of cover to fire
        shot.poses[role.id] = "ready"
        return me

    def _impact(self, shot: Shot, at: int, x: float, up: int, push: int, power: str, tone: str = "fire") -> None:
        """What the picture itself does on the frame a blow lands (IMPACT): every figure is held
        still for a few frames, the camera is knocked the way the blow travels, a burst is thrown
        from the point of contact; a blow that ends a fight also turns the frame to black and
        white for an instant and brings a wide camera in on it."""
        feel = IMPACT[power]
        ground = self.place.ground
        if feel["frame"]:
            shot.effect(at, "impact_frame", feel["frame"])
            shot.effect(at, "impact_zoom", feel["stop"] + 2, rect=[round(x) - 1, ground - 41, 3, 3])
        if feel["flash"]:
            shot.effect(at, "screen_flash", feel["flash"][1], strength=feel["flash"][0])
        shot.effect(at, "impact_burst", feel["stop"] + 5, rect=[round(x) - 1, ground - up - 1, 3, 3], facing=push,
                    size=feel["burst"], tone=tone)
        shot.effect(at, "hit_stop", feel["stop"])
        shot.effect(at, "screen_shake", feel["stop"] + feel["shake"], amp=feel["amp"], facing=push)

    @staticmethod
    def _fall(victim: Timeline, push: int, rest: str, throw: int = 0) -> None:
        """He goes down dead. With a fall drawn for him he plays it, and a blow with `throw` in it
        carries him that far off his feet first; without one the body goes over as it stands, in
        one piece, and lies there (the player lays it down: gore "none")."""
        role = victim.role
        if role.has("die"):
            length = role.length("die")
            flight = min(12, length // 2)
            if throw and flight >= 4:
                victim._add("die", 1)        # the frame the blow lands on: held, then he flies
                victim._add("die", flight, to_x=victim.x + push * throw, hop=max(3, throw // 4), ghost=2, anim_offset=1)
                victim._add("die", length - flight - 1, anim_offset=flight + 1)
            else:
                victim.play("die", 16)
            return
        pose = role.act(rest, victim.holding)
        victim._add(pose, 1)
        victim.gore = {"cut": "none", "dir": push, "pose": pose, "pose_index": 0}
        victim.gore_at = victim.cursor
        victim._add(pose, 30, gore={**victim.gore, "elapsed": 0})

    def _utility_blocks(self, role: Role, action: str) -> bool:
        """True when a chest or forward prop is in this hand and this action has no measured grip.

        A lamp stays in the fist on idle and use. dodge_back was never drawn closed on it, so
        playing that pose pocketed the prop. A blade whose own sheet includes the action does not
        block: the sword and the claws are part of that pose.
        """
        place = self.place
        if place is None:
            return False
        for thing in place.things.values():
            if not isinstance(thing, dict):
                continue
            if thing.get("holder") != role.id or thing.get("pocket") or thing.get("consumed"):
                continue
            asset = str(thing.get("asset") or "")
            if not asset or weapon_is_natural(asset):
                continue
            if _dedicated_variant_covers(role.doc, asset, action):
                continue
            grip = grip_class_of(asset)
            if grip and not _grip_covers(role.doc, grip, action):
                return True
        return False

    def _struck(self, shot: Shot, target: Role, at: int, outcome: str, push: int, gun: bool,
                where: str | None = None, arms: dict | None = None) -> None:
        """The other person's side of a landed frame: missed, dodging, parrying, hit (wounded: he
        bleeds, is driven back, and is marked and slowed from then on), killed, or cut apart.
        `where` is the part of the body that is hit; `arms` the weapon it is done with
        (weapons.json: how far it knocks a man back, how far it throws one it kills)."""
        victim = shot.actors[target.id]
        place = self.place
        pose = shot.poses[target.id]
        rest, extra = self._rest(target, pose, victim.holding)
        arms = arms or {}
        feet = [round(victim.x) - 8, place.ground - 8, 16, 8]
        if outcome == "miss":
            victim.until(at, rest, **extra)
            behind = round(victim.x) - push * (14 if pose == "cover" else -18)
            shot.effect(at, "wall_ricochet", 6, rect=[behind - 8, place.ground - 44, 16, 16], facing=push)
            shot.effect(at, "dust_puff", 8, rect=[behind - 8, place.ground - 8, 16, 8], facing=push)
            shot.sound(at, "ricochet.wav", 0.6)
            return
        if outcome == "dodge":
            # He is already leaving before the blow arrives: a backward hop, not a slide in place.
            start = max(victim.cursor, at - 6)
            victim.until(start, rest, **extra)
            stood = round(victim.x)
            takeoff = [stood - 8, place.ground - 8, 16, 8]
            shot.effect(start, "dust_puff", 8, rect=takeoff, facing=-push)
            measured = abs(target.end_shift("dodge_back")) * 3 if target.has("dodge_back") else 0
            dodge_dist = max(42, measured)
            # Reserve space for onlookers behind the retreating actor. The
            # scripted landing and its VFX must share the same endpoint.
            for other in shot.actors.values():
                gap = (other.x - victim.x) * push
                if other is not victim and 0 < gap and abs(other.y - victim.y) < 15:
                    dodge_dist = min(dodge_dist, max(0, gap - 68))
            blocked = self._utility_blocks(target, "dodge_back")
            # dodge_back stays in the hand once the grip sheet includes it. Until then a lamp or
            # a phone has no measured fist on that pose, so he hops on the grip pose instead.
            if target.has("dodge_back") and not blocked:
                action = "dodge_back"
            else:
                action = "idle" if blocked else target.act(rest, victim.holding)
            # The sheet's own dodge plays all the way through. A sprung fallback is a short hop.
            frames = target.length("dodge_back") if action == "dodge_back" else 12
            victim._add(action, frames, to_x=place.clamp(victim.x + push * dodge_dist), hop=10, ghost=3)
            landing = [round(victim.x) - 8, place.ground - 8, 16, 8]
            shot.effect(start + frames, "dust_puff", 8, rect=landing, facing=push)
            shot.effect(start, "screen_shake", 5, amp=3, facing=push)
            shot.sound(start, "whoosh.wav", 0.7)
            if gun:
                shot.effect(at, "wall_ricochet", 6, facing=push,
                            rect=[stood + push * 16 - 8, place.ground - 44, 16, 16])
                shot.sound(at, "ricochet.wav", 0.55)
            return
        if outcome == "parry":
            lands = target.landing("parry", 0.35) if target.has("parry") else 0
            victim.until(max(victim.cursor, at - lands), rest, **extra)
            cross = round(victim.x) - push * 22         # where the two blades meet, in front of him
            if target.has("parry"):
                victim.struck_play("parry", at - victim.cursor, push * PARRY_SLIDE)
            else:
                victim._add(target.act(rest, victim.holding), 10, to_x=place.clamp(victim.x + push * PARRY_SLIDE))
            shot.effect(at, "parry_sparks", 6, rect=[cross - 8, place.ground - 58, 16, 16],
                        facing=push, outcome="parry", target=target.id)
            self._impact(shot, at, cross, 50, push, "clash", tone="steel")
            shot.effect(at + 1, "dust_puff", 8, rect=feet, facing=-push)
            atk_mat = str((arms or {}).get("material") or "steel")
            shot.sound(at, clash_sfx(victim.holding, material_a=atk_mat), 0.95)
            shot.sound(at, "impact_boom.wav", 0.35)
            return
        # grazed (a quick cut that opens the way for the next), hit, killed, or cut apart
        low = pose in {"cover", "kneel"}
        graze = outcome == "graze"
        part = str(where or ("arm" if (outcome == "hit" and gun) or graze else "chest"))
        up = round(WOUND_UP.get(part, 50) * (0.62 if low else 1.0))
        heavy = outcome not in {"hit", "graze"}
        victim.until(at, rest, **extra)
        if low:
            shot.poses[target.id] = "ready" if victim.holding else "stand"
        x = round(victim.x)
        shot.effect(at, "blood_burst", None, rect=[x - 2, place.ground - up - 2, 5, 5], facing=push,
                    ground=place.ground, amount=40 if heavy else 26)
        if not gun:
            shot.effect(at, "armor_chips", 8, rect=[x - 8, place.ground - up - 8, 16, 16], facing=push)
        shot.effect(at, "hit_flash", 7 if heavy else 5, actor=target.id)
        self._impact(shot, at, x, up, push,
                     "graze" if graze else ("shot_kill" if gun else "kill") if heavy else ("shot" if gun else "hit"), tone="blood")
        if gun:
            shot.sound(at, "hit_heavy.wav" if heavy else "hit_impact.wav", 0.95)
        else:
            atk_mat = str((arms or {}).get("material") or "steel")
            shot.sound(at, hit_sfx(None, target.material, heavy=heavy, material=atk_mat), 0.95)
        shot.sound(at, "impact_boom.wav", 0.85 if heavy else 0.5)
        shot.new_stains.append({"x": place.clamp(victim.x + push * 20), "w": 10})
        # How far the blow drives him: as the weapon does, and never off the end of the street.
        knock, throw = (round(abs(place.clamp(victim.x + push * int(arms.get(name, usual))) - victim.x))
                        for name, usual in (("knock", 12), ("throw", 24)))
        if outcome in GORE:
            stood = target.act(rest, victim.holding)
            victim._add(stood, 1, **extra)       # the frame the blade goes through: held, then he comes apart
            victim.gore = {"cut": GORE[outcome], "dir": push, "pose": stood, "pose_index": 0}
            victim.gore_at = victim.cursor
            victim._add(target.act("die", victim.holding), 46, gore={**victim.gore, "elapsed": 0})
            shot.poses[target.id] = "down"
            shot.sound(at + 1, swing_sfx(material=str((arms or {}).get("material") or "steel")), 0.7)
            shot.sound(at + 21, "body_fall.wav", 0.8)
        elif outcome == "kill":
            target.wounds.append(part)
            self._fall(victim, push, rest, throw)
            shot.poses[target.id] = "down"
            shot.sound(victim.cursor - 6, "body_fall.wav", 0.8)
            lies = place.clamp(victim.x - victim.facing * 22)
            shot.effect(victim.cursor - 6, "dust_puff", 12, rect=[lies - 8, place.ground - 8, 16, 8], facing=push)
            shot.effect(victim.cursor - 2, "blood_pool", None, rect=[lies - 15, place.ground - 2, 30, 2], grow=60)
            shot.new_stains.append({"x": lies, "w": 30})
        else:
            # Wounded. The blow drives him back; from here on he bleeds, drags himself and cannot
            # run. A bullet takes the fight out of a man: he goes down on a knee if he can.
            target.wounds.append(part)
            victim.reel(push, min(knock, 8) if graze else knock)
            shot.effect(at + 2, "dust_puff", 8, rect=feet, facing=-push)
            victim.play("stagger")
            if gun and target.has("crouch_cover"):
                shot.poses[target.id] = "cover"

    def _cover_spot(self, x: float) -> int | None:
        """Where someone at x can get behind the parked car: its nearer end, tucked half behind it."""
        car = self.place.car
        if not car:
            return None
        reach = COVER_BEHIND_CAR - COVER_TUCK
        spot = min((car["x"] - reach, car["x"] + reach), key=lambda end: abs(end - x))
        return self.place.clamp(spot) if abs(spot - x) <= 220 else None

    def _under_fire(self, shot: Shot, target: Role, shooter_x: float, at: int, how: str = "auto") -> None:
        """What someone does when a shot meant for him misses. Nobody stands in the open waiting
        for the next one: he runs behind the car if one is near, runs off if he has nothing to
        answer with, and otherwise drops low, jumps back or gives ground. `how` forces one of
        "cover", "run", "duck" or "stand"."""
        victim = shot.actors[target.id]
        pose = shot.poses[target.id]
        if how == "stand" or pose in {"cover", "kneel", "down"}:
            return
        place = self.place
        toward = 1 if shooter_x > victim.x else -1
        rest, extra = self._rest(target, pose, victim.holding)
        victim.until(at, rest, **extra)
        spot = self._cover_spot(victim.x) if how in {"auto", "cover"} else None
        if how == "auto" and any(other is not victim and abs(other.y-victim.y)<15
                                 and 0 < (victim.x-other.x)*toward < ARMED_STANDOFF for other in shot.actors.values()):
            victim.turn(toward)
            return
        if spot is not None:
            victim.go(spot, "run", y=place.ground + COVER_DY).turn(toward)
            shot.poses[target.id] = "cover"
        elif how == "run" or (how == "auto" and not victim.holding):
            victim.go(place.clamp(victim.x - toward * 130), "run")
            shot.poses[target.id] = "stand"
        elif how == "duck":
            # He goes down out of the line of fire. Only a man with a way to crouch does it.
            if target.has("crouch_cover"):
                victim.play("crouch_cover", 18)
                shot.poses[target.id] = "cover"
            else:
                victim.go(place.clamp(victim.x - toward * 10), "walk").turn(-toward)
        elif target.has("dodge_back") and not self._utility_blocks(target, "dodge_back"):
            # He throws himself out of the way. That is a dodge, not a wound: he is on his feet
            # again a moment later, and the picture must not read as a man down in the dirt.
            # When the shot that missed him already threw him aside, he does not dodge twice.
            if victim.last_action() != "dodge_back":
                victim.play("dodge_back", 14)
            victim.go(place.clamp(victim.x - toward * 12), "walk")
            shot.poses[target.id] = "stand"
        elif target.has("dodge_back"):
            victim.go(place.clamp(victim.x - toward * 12), "walk")
            shot.poses[target.id] = "stand"
        else:
            victim._add(target.act(target.stance(victim.holding), victim.holding), 6,
                        to_x=place.clamp(victim.x - toward * 14), ghost=2)
            if victim.holding:
                shot.poses[target.id] = "ready"

    def _close_in(self, shot: Shot, role: Role, me: Timeline, aim_x: float, gun: str) -> None:
        """A gun is fired from within its range (weapons.json). Someone further off than his
        weapon carries, or than a wide shot can hold the two of them, comes up to where it is
        fired from before he fires."""
        _, ideal, far = role.range(gun)
        toward = 1 if aim_x > me.x else -1
        if abs(aim_x - me.x) > far + 4:
            me.go(self.place.clamp(aim_x - toward * ideal), "run").turn(toward)
            me.hold(role.stance(gun), 6)

    def shoot(self, beat: dict) -> None:
        """Gunfire: who fires at whom, how many shots, and what comes of it (miss, dodge, hit, kill),
        or at a thing that blows up and takes the people beside it with it. `where` names the part
        of the body a hit lands on; `reaction` what the other does when it misses (_under_fire)."""
        role, place = self._role(beat), self.place
        ducked = self._spot(role)["pose"] in {"cover", "kneel"}     # he fires from cover and goes back to it
        how, where = str(beat.get("reaction", "auto")), beat.get("where")
        outcome = str(beat.get("result", "miss"))
        at_thing = beat.get("at") in place.things
        target = None if at_thing else self._role(beat, "at")
        if target is not None:
            self._spot(target)
        count = int(beat.get("shots", 2 if outcome == "miss" and not at_thing else 1))
        lines = self._lines_of(beat)
        gun = role.weapon_of("gun")
        arms = role.arms(gun)
        fire = "shoot_rifle" if role.has("shoot_rifle") else "shoot"
        report = str(arms.get("sound", "gunshot_heavy.wav"))
        tight_on = lambda actor: ("tight", place.camera_x(actor.x + actor.facing * 28, view=VIEW_W // 2))  # noqa: E731

        def aim_point(shot: Shot) -> float:
            return place.things[beat["at"]]["x"] if at_thing else shot.actors[target.id].x

        # Seen through the sight: always with a gun that is fired through one (a sniper rifle),
        # and when the beat asks with a gun that can carry one. Nobody sights down a matchlock.
        scoped = arms.get("scope") if "scope" not in beat else bool(beat["scope"]) and bool(arms.get("scope") or arms.get("sight"))
        if target is not None and scoped:
            return self._scoped_shot(beat, role, target, outcome, where, how, lines, gun, arms)

        # Once a fight is under way its shots are cut, not just shown. A volley that hits nobody
        # opens on the shooter alone before the street is shown. The one shot that decides the
        # fight stays on the shooter until the flash and cuts to the street on what it does.
        # Shooting from further off than one frame holds (a rifle carries further than a pistol:
        # weapons.json) is always cut that way: the man who fires, then where it lands.
        apart = abs((place.things[beat["at"]]["x"] if at_thing else self._spot(target)["x"]) - self._spot(role)["x"])
        long = VIEW_W - 60 < apart <= role.range(gun)[2] + 4
        cut = place.fought and not beat.get("wide")
        volley = (cut and count >= 2 and outcome in {"miss", "dodge"} and not at_thing) or (long and count >= 2 and not at_thing)
        decisive = (cut and count == 1 and (at_thing or outcome == "kill")) or (long and count == 1)
        owed = 0
        if volley:
            opener = self._open("fight", "fight")
            self._meanwhile(opener, beat)
            me = self._arm(opener, role, "gun")
            self._close_in(opener, role, me, aim_point(opener), gun)
            me.until(max(me.cursor, 6), role.stance(gun))
            flash = self._fire(opener, role, me, fire, (me.x + me.facing * 400, place.ground - 30), arms=arms)
            opener.sound(flash, report, 0.95)
            # Where it lands is out of this frame, but it lands all the same.
            self._struck(opener, target, flash + 1, "miss", me.facing, gun=True)
            self._under_fire(opener, target, me.x, flash + 5, how)
            opener.least = flash + 14
            opener.camera = tight_on(me)
            self._close(opener, lines[:1])
            lines, count = lines[1:], count - 1
        elif decisive:
            opener = self._open("fight", "fight")
            self._meanwhile(opener, beat)
            me = self._arm(opener, role, "gun")
            self._close_in(opener, role, me, aim_point(opener), gun)
            me.until(max(me.cursor, 21), role.stance(gun))       # a held breath on the sights
            flash = self._fire(opener, role, me, fire, (me.x + me.facing * 400, place.ground - 30), until=3, arms=arms)
            opener.sound(flash, report, 1.0)
            opener.sound(flash + 8, "shell_casing.wav", 0.35)
            # The bullet arrives while the camera is still on the shooter; the cut shows it again
            # from the start, the way an editor overlaps an action across a cut.
            if at_thing:
                struck_x = place.things[beat["at"]]["x"]
                opener.effect(flash + 2, "explosion", 20, rect=[struck_x - 34, place.ground - 58, 68, 64])
            elif outcome in {"hit", "kill"}:
                struck_x = round(opener.actors[target.id].x)
                opener.effect(flash + 2, "blood_burst", 8, rect=[struck_x - 2, place.ground - 52, 5, 5],
                              facing=me.facing, ground=place.ground)
            opener.cut = flash + 3
            opener.camera = tight_on(me)
            self._close(opener, lines)
            owed, lines = max(0, self._need(lines) - opener.frames), []

        shot = self._open("fight", "fight")
        if not volley and not decisive:
            self._meanwhile(shot, beat)
        me = self._arm(shot, role, "gun")
        aim_x = aim_point(shot)
        if (aim_x - me.x) * me.facing < 0:
            me.turn(-me.facing)
        if decisive:
            # The bullet is already in the air: this shot opens on where it lands.
            if at_thing:
                self._explode(shot, str(beat["at"]), 2, beat.get("kills") or [], me.facing)
            else:
                self._struck(shot, target, 2, outcome, me.facing, gun=True, where=where, arms=arms)
                if outcome in {"miss", "dodge"}:
                    self._under_fire(shot, target, me.x, 6, how)
            shot.least = owed
            count = 0
        else:
            self._close_in(shot, role, me, aim_x, gun)
            me.until(max(me.cursor, 6), role.stance(gun))
        reload = int(arms.get("reload", 20))
        gap = max(role.length(fire) + 6, min(reload, 28), 22) if role.has(fire) else 26
        for number in range(count):
            last = number == count - 1
            wide_of = outcome in {"miss", "dodge"} or not last
            # The line of the shot ends where it lands: on the part of him it hits, or past him.
            struck_up = 44 if wide_of or at_thing else WOUND_UP.get(str(where or ("arm" if outcome == "hit" else "chest")), 50)
            flash = self._fire(shot, role, me, fire, (aim_x + (me.facing * 30 if wide_of else 0), place.ground - struck_up),
                               arms=arms)
            shot.sound(flash, "rifle_burst.wav" if count > 2 else report, 0.95)
            shot.sound(flash, "shell_casing.wav", 0.35)
            if at_thing:
                if last:
                    self._explode(shot, str(beat["at"]), flash + 2, beat.get("kills") or [], me.facing)
            else:
                landed = outcome if last else "miss"
                self._struck(shot, target, flash + 1, landed, me.facing, gun=True, where=where, arms=arms)
                if landed in {"miss", "dodge"}:
                    self._under_fire(shot, target, me.x, flash + 5, how)
            if not last:
                me.until(flash + gap - role.landing(fire, 0.2) if role.has(fire) else flash + gap, role.stance(gun))
        me.hold(role.stance(gun), 10)
        xs = self._everyone(shot) + ([aim_x] if at_thing else [])
        if abs(aim_x - me.x) > VIEW_W - 60:
            # Too far apart for one frame: the cut before this showed who fires, this one is where it lands.
            shot.camera = ("fixed", place.camera_x(*([x for x in xs if abs(x - aim_x) <= 140] or [aim_x])))
        else:
            shot.camera = ("fixed", place.camera_x(me.x, aim_x) if max(xs) - min(xs) > VIEW_W - 60 else place.camera_x(*xs))
        if abs(aim_x - me.x) > PORTRAIT_W - 40:
            # The upright frame cannot hold both ends of a shot this long: it stays on where it lands.
            shot.portrait_x = place.camera_x(aim_x, view=PORTRAIT_W)
        if ducked and shot.poses[role.id] == "ready":
            shot.poses[role.id] = "cover"
        self._close(shot, lines)
        place.fought = True

    def _scoped_shot(self, beat: dict, role: Role, target: Role, outcome: str, where, how: str, lines: list[dict],
                     gun: str, arms: dict) -> None:
        """A shot through a telescopic sight, from as far off as the rifle carries.

        First the man behind the rifle, settling. Then the shot as he takes it: the picture is
        from his own eyes, looking down the barrel, and the target stands in the middle of it
        magnified. The glass drifts with his breathing and steadies on the part of him it is
        meant for; the rifle fires, the picture jumps, and what the round does is seen in the
        same glass before the sight comes off him.

        It is the shooter's own view. The camera does not stand beside the target and hold a
        circle of him: a man does not watch a target through a telescope from next to it."""
        place = self.place
        fire = "shoot_rifle" if role.has("shoot_rifle") else "shoot"
        ducked = self._spot(role)["pose"] in {"cover", "kneel"}
        opener = self._open("fight", "fight")
        self._meanwhile(opener, beat)
        me = self._arm(opener, role, "gun")
        aim_x = opener.actors[target.id].x
        if (aim_x - me.x) * me.facing < 0:
            me.turn(-me.facing)
        self._close_in(opener, role, me, aim_x, gun)
        settled = max(me.cursor, 8) + 16
        me.until(settled, role.stance(gun))
        opener.sound(max(0, settled - 14), "rifle_click.wav", 0.55)
        opener.camera = ("tight", place.camera_x(me.x + me.facing * 28, view=VIEW_W // 2))
        first = lines[:1] if len(lines) > 1 else []
        self._close(opener, first)

        view = self._open("fight", "fight")
        me, victim = view.actors[role.id], view.actors[target.id]
        low = view.poses[target.id] in {"cover", "kneel"}
        part = str(where or ("chest" if outcome == "kill" else "arm"))
        up = round(WOUND_UP.get(part, 50) * (0.62 if low else 1.0))
        steady = 22                                        # frames the sight takes to come to rest on him
        start = max(0, steady - (role.landing(fire, 0.2) if role.has(fire) else 1))
        me.until(start, role.stance(gun))
        wide_of = outcome in {"miss", "dodge"}
        # Where the sight is on him, in the scene: the part of his body the round is meant for.
        scope_on = [round(victim.x), place.ground - up]
        flash = self._fire(view, role, me, fire, (victim.x + (me.facing * 26 if wide_of else 0), place.ground - up), arms=arms)
        # The glass: the shooter's own view, so it adds the rim and the hairs over the picture
        # that is already his, and it does not drag the scene about under it.
        view.effect(0, "scope", flash + 16, aim=scope_on, fire=flash, sway=3, first_person=True)
        view.sound(flash, str(arms.get("sound", "gunshot_heavy.wav")), 1.0)
        view.sound(flash + 12, "shell_casing.wav", 0.3)
        self._struck(view, target, flash + 2, outcome, me.facing, gun=True, where=where, arms=arms)
        if wide_of:
            self._under_fire(view, target, me.x, flash + 6, how)
        me.hold(role.stance(gun), 10)
        view.least = flash + 20
        # The camera stands where the shooter stands and looks where he looks. The sight magnifies
        # what is there, so the window is drawn about the target's place in the scene.
        eye_x = me.x + me.facing * 16
        view.camera = ("tight", place.camera_x(eye_x, scope_on[0], view=VIEW_W // 2), scope_on[1] - VIEW_H // 4)
        view.portrait_x = place.camera_x(eye_x, scope_on[0], view=PORTRAIT_W)
        if ducked and view.poses[role.id] == "ready":
            view.poses[role.id] = "cover"
        self._close(view, lines[len(first):])
        place.fought = True

    def _fire(self, shot: Shot, role: Role, me: Timeline, fire: str, aim_at: tuple[float, float],
              until: int | None = None, arms: dict | None = None) -> int:
        """One shot from the shooter's gun. Returns the frame of the flash. With `until`, the recoil
        is only followed for that many frames past the flash (the shot is about to be cut)."""
        place = self.place
        arms = arms or {}
        start = me.cursor
        flash = start + (role.landing(fire, 0.2) if role.has(fire) else 1)
        if until is None:
            me.play(fire, 6)
        else:
            me.hold(fire if role.has(fire) else role.stance(me.holding), flash + until - start)
        forward, up = role.muzzle(fire)
        muzzle = [round(me.x) + me.facing * forward, place.ground - up]
        target_pt = [round(aim_at[0]), round(aim_at[1])]
        shot.effect(flash, "muzzle_flash", 3, rect=[muzzle[0] - 4, muzzle[1] - 4, 8, 8], facing=me.facing,
                    target_pt=target_pt)
        if not arms.get("silent"):
            # The whole line of the shot for an instant, light thrown over the street, and the
            # camera kicked back the way the gun is.
            shot.effect(flash, "tracer", 2, rect=[muzzle[0] - 1, muzzle[1] - 1, 3, 3], target_pt=target_pt)
            shot.effect(flash, "screen_flash", 2, strength=0.16)
            if int(arms.get("kick", 2)):
                shot.effect(flash, "screen_shake", 4, amp=int(arms.get("kick", 2)), facing=-me.facing)
        if arms.get("smoke"):
            shot.effect(flash + 1, "dust_puff", 14, rect=[muzzle[0] - 8, muzzle[1] - 4, 16, 8], facing=-me.facing)
        shot.effect(flash, "shell_eject", 14, rect=[round(me.x) + me.facing * 6, muzzle[1], 12, 32], facing=me.facing)
        return flash

    def _explode(self, shot: Shot, slot: str, at: int, kills: list, push: int) -> None:
        place = self.place
        thing = place.things[slot]
        shot.events += [
            {"offset": max(0, at - 4), "op": "prop_state", "prop": slot, "state": "damaged"},
            {"offset": at + 2, "op": "prop_state", "prop": slot, "state": "wrecked"},
        ]
        shot.effect(at, "impact_frame", 2)
        shot.effect(at, "explosion", 20, rect=[thing["x"] - 34, place.ground - 58, 68, 64])
        shot.effect(at, "hit_stop", 4)
        shot.effect(at, "screen_shake", 20, amp=9)
        shot.effect(at + 1, "screen_flash", 4, strength=0.7)
        shot.sound(at, "explosion_big.wav", 1.0)
        shot.sound(at, "impact_boom.wav", 0.9)
        thing["state"] = "wrecked"
        for name in ([kills] if isinstance(kills, str) else list(kills)):
            victim = shot.actors[name]
            rest, extra = self._rest(victim.role, shot.poses[name], victim.holding)
            victim.until(at, rest, **extra)
            # The blast throws him away from where it went off.
            away = 1 if victim.x >= thing["x"] else -1
            self._fall(victim, away, rest, round(abs(place.clamp(victim.x + away * 40) - victim.x)))
            shot.effect(at, "hit_flash", 6, actor=name)
            shot.poses[name] = "down"
            shot.sound(victim.cursor - 6, "body_fall.wav", 0.8)

    def strike(self, beat: dict) -> None:
        """A blow with a blade: the attacker closes to reach, cuts, and the other parries, dodges,
        is hit, or is killed."""
        role, target, place = self._role(beat), self._role(beat, "at"), self.place
        self._spot(role)
        self._spot(target)
        outcome = self._result(beat, "parry")
        lines = self._lines_of(beat)
        shot = self._open("fight", "fight")
        self._meanwhile(shot, beat)
        me = shot.actors[role.id]
        if role.weapon_of("blade"):
            me = self._arm(shot, role, "blade")
        else:
            shot.poses[role.id] = "ready"     # a gun butt swung like a club
        victim = shot.actors[target.id]
        own = target.weapon_of("blade")
        if own and victim.holding != own and outcome in {"parry", "dodge"}:
            victim.holding = own
            victim.play("draw_weapon", 6)
            shot.poses[target.id] = "ready"
        if place.occluders and (
            place.occlusion_ratio(me.x, me.y) > MAX_OCCLUSION_RATIO
            or place.occlusion_ratio(victim.x, victim.y) > MAX_OCCLUSION_RATIO
        ):
            safe_a, safe_d = place.safe_duel_positions(me.x, victim.x, place.ground)
            if abs(safe_a - me.x) >= 2:
                me.go(safe_a, "walk")
            if abs(safe_d - victim.x) >= 2:
                victim.go(safe_d, "walk")
        me.until(max(me.cursor, 4), role.stance(me.holding))
        self._exchange(shot, role, target, outcome, beat.get("where"))
        self._stir_bystanders(shot, role.id, target.id)
        end = max(me.cursor, victim.cursor) + 6
        me.until(end, role.stance(me.holding))
        self._frame_fight(shot, role.id, target.id)
        self._close(shot, lines)
        place.fought = True

    @staticmethod
    def _gives(defender: Role, kind: str) -> float:
        """How far back from where he stands the defender already is on the frame a cut lands:
        he is moving off when he dodges, and his own block rocks him."""
        if kind == "dodge":
            # He is well clear of the spot he stood on. The cut is aimed at that empty ground,
            # so the attacker lunges through where the defender just was.
            return 22.0
        if kind in {"parry", "riposte", "bind", "flurry"} and defender.has("parry"):
            lands = defender.landing("parry", 0.35)
            return -defender.end_shift("parry") * (lands + 1) / defender.length("parry")
        return 0.0

    def _yield_blade_room(self, shot: Shot, role: Role) -> None:
        """Step back to the armed standoff before a blade is drawn, so the point never starts in a face."""
        me = shot.actors[role.id]
        place = self.place
        for _attempt in range(4):
            others = [other for name, other in shot.actors.items()
                      if name != role.id and shot.poses.get(name) != "down" and not other.gore]
            if not others:
                return
            other = min(others, key=lambda item: abs(item.x - me.x))
            gap = abs(other.x - me.x)
            if gap >= ARMED_STANDOFF:
                return
            away = -1 if other.x >= me.x else 1
            safe_x = place.clamp(other.x + away * ARMED_STANDOFF)
            if abs(safe_x - other.x) < ARMED_STANDOFF - 4 or (safe_x - me.x) * away <= 0:
                return
            if abs(safe_x - me.x) < 2:
                return
            me.go(safe_x, "walk")
            me.turn(1 if other.x >= me.x else -1)

    def _actor_x_at(self, timeline: Timeline, frame: int) -> float:
        if not timeline.tracks:
            return timeline.x
        for track in timeline.tracks:
            start, end = track["start_frame"], track["end_frame"]
            if start <= frame < end:
                span = end - start
                along = 0.0 if span <= 0 else (frame - start) / span
                return track["from"][0] + (track["to"][0] - track["from"][0]) * along
        if frame < timeline.tracks[0]["start_frame"]:
            return float(timeline.tracks[0]["from"][0])
        return float(timeline.tracks[-1]["to"][0])

    def _is_melee_threat(self, shot: Shot, name: str, other: Timeline) -> bool:
        if other.holding or other.role.always_holds or shot.poses.get(name) in {"ready", "aim"}:
            return True
        return any(weapon_is_natural(weapon) for weapon in other.role.weapons)

    def _track_at(self, timeline: Timeline, frame: int) -> dict | None:
        for track in timeline.tracks:
            if track["start_frame"] <= frame < track["end_frame"]:
                return track
        if timeline.tracks and frame >= timeline.tracks[-1]["end_frame"]:
            return timeline.tracks[-1]
        return timeline.tracks[0] if timeline.tracks else None

    def _track_crosses_standoff(self, shot: Shot, role_id: str, track: dict) -> bool:
        frames = [int(track["start_frame"])]
        last = int(track["end_frame"]) - 1
        if last > frames[0]:
            frames.append(last)
        me = shot.actors[role_id]
        me_threat = self._is_melee_threat(shot, role_id, me)
        for frame in frames:
            x = self._actor_x_at(me, frame)
            for name, other in shot.actors.items():
                if name == role_id:
                    continue
                # The pose at the end of the shot is not the pose during the approach.
                # A man who falls on the last cut was on his feet for the lunge.
                theirs = self._track_at(other, frame)
                if theirs is None or theirs.get("action") == "die" or theirs.get("gore"):
                    continue
                need = ARMED_STANDOFF if (me_threat or self._is_melee_threat(shot, name, other)) else PERSONAL
                if abs(x - self._actor_x_at(other, frame)) < need - 1:
                    return True
        return False

    def _paint_melee_approaches(self, shot: Shot) -> None:
        """Guard, walk and run tracks that enter the armed standoff just before a cut are the lunge.

        They keep their feet. Only the pose changes to the slash, held, so a stationary guard is
        never the thing overlapping the other body. The real cut still owns the frame it lands on."""
        protected = {"slash", "parry", "hit", "die", "dodge_back", "stagger", "draw_weapon",
                     "kneel_down", "pickup_low", "crouch_cover"}
        for role_id, timeline in shot.actors.items():
            if not timeline.role.has("slash"):
                continue
            tracks = timeline.tracks
            index = 0
            while index < len(tracks):
                if tracks[index].get("action") != "slash" or tracks[index].get("gore"):
                    index += 1
                    continue
                cursor = index - 1
                while cursor >= 0:
                    track = tracks[cursor]
                    action = track.get("action")
                    if action in protected or track.get("gore") or track.get("hop"):
                        break
                    if not self._track_crosses_standoff(shot, role_id, track):
                        break
                    track["action"] = "slash"
                    track["rate"] = 0
                    track["anim_offset"] = 0
                    cursor -= 1
                while index < len(tracks) and tracks[index].get("action") == "slash":
                    index += 1

    def _blade_hold_at(self, me: Timeline) -> int | None:
        if not me.tracks:
            return None
        last = me.tracks[-1]
        action = last.get("action")
        if action not in {"slash", "parry"} or not me.role.has(action):
            return None
        whole = me.role.length(action)
        offset = int(last.get("anim_offset", 0))
        if last.get("rate", 1) == 0:
            return min(max(0, offset), whole - 1)
        played = last["end_frame"] - last["start_frame"]
        return min(whole - 1, max(0, offset + played - 1))

    def _cover_with_blade(self, me: Timeline, until: int, down: bool) -> None:
        if down or me.gore or until <= me.cursor:
            return
        hold_at = self._blade_hold_at(me)
        if hold_at is None:
            return
        me._add(me.tracks[-1]["action"], until - me.cursor, anim_offset=hold_at, rate=0)

    def _combat_shift(self, me: Timeline, dest: float, down: bool) -> None:
        if down or me.gore or abs(dest - me.x) < 2:
            return
        hold_at = self._blade_hold_at(me)
        action = me.tracks[-1]["action"] if hold_at is not None and me.tracks else None
        if action is None and self._armed_body(me.role, me.holding, None):
            # Opening the gap out of a still aim. The slide is the cut's frame, so the feet
            # can cross the old distance without a resting pose sitting inside it.
            # An unarmed man (a lamp in his other hand) walks clear; he does not grow a slash.
            for candidate in ("slash", "parry"):
                if me.role.has(candidate):
                    action = candidate
                    landed = me.role.landing(candidate, 0.4 if candidate == "slash" else 0.35)
                    hold_at = min(max(0, landed), me.role.length(candidate) - 1)
                    break
        if action is None or hold_at is None:
            me.go(dest, "walk")
            return
        frames = max(3, round(abs(dest - me.x) / DASH))
        me._add(action, frames, to_x=dest, anim_offset=hold_at, rate=0)

    def _recover_standoff(self, shot: Shot, *roles: Role) -> None:
        """After the blades have met, open the living fighters back to a standoff.

        The step back rides the cut or the block already playing, so the held frames at the end of
        the shot are clear of each other and the lunge itself is left where the blade lands."""
        found: list[tuple[Timeline, bool]] = []
        for role in roles:
            if role.id not in shot.actors:
                continue
            timeline = shot.actors[role.id]
            down = shot.poses.get(role.id) == "down" or bool(timeline.gore)
            found.append((timeline, down))
        if len(found) < 2:
            return
        (first, first_down), (second, second_down) = found[0], found[1]
        armed = (
            self._armed_body(first.role, first.holding, shot.poses.get(first.role.id))
            or self._armed_body(second.role, second.holding, shot.poses.get(second.role.id))
        )
        need = ARMED_STANDOFF if armed else PERSONAL
        end = max(first.cursor, second.cursor)
        if abs(first.x - second.x) < need - 1:
            place = self.place
            left, left_down = (first, first_down) if first.x <= second.x else (second, second_down)
            right, right_down = (second, second_down) if left is first else (first, first_down)
            short = need - (right.x - left.x)
            move_left, move_right = not left_down, not right_down
            if move_left and move_right:
                left_share = right_share = short / 2
            elif move_left:
                left_share, right_share = short, 0
            else:
                left_share, right_share = 0, short
            left_x = place.clamp(left.x - left_share) if move_left else left.x
            right_x = place.clamp(right.x + right_share) if move_right else right.x
            got = (left.x - left_x) + (right_x - right.x)
            remain = short - got
            if remain > 1 and move_left:
                left_x = place.clamp(left_x - remain)
                remain = short - ((left.x - left_x) + (right_x - right.x))
            if remain > 1 and move_right:
                right_x = place.clamp(right_x + remain)
            self._combat_shift(left, left_x, left_down)
            self._combat_shift(right, right_x, right_down)
            end = max(end, left.cursor, right.cursor)
        self._cover_with_blade(first, end, first_down)
        self._cover_with_blade(second, end, second_down)

    def _exchange(self, shot: Shot, attacker: Role, defender: Role, kind: str, where: str | None = None,
                  depth: int = 0, quick: bool = False, lead_in: int = 0) -> None:
        """One cut and what the other man does about it: "parry", "dodge", "riposte" (he blocks
        and cuts straight back), "flurry" (a second cut on the heels of the first, both blocked),
        "bind" (the blades lock, they strain, he is thrown back), or how it lands ("hit", "kill",
        "behead", "sever", "cleave"). The attacker lunges to where his own blade reaches the
        other man (Role.reach) and no nearer. `quick`: the cut is not followed through, because
        the next move comes straight after it. `lead_in`: so many quick cuts that draw blood come
        first, each landing while he is still reeling from the one before: a combination, with
        this cut as its last blow."""
        place = self.place
        a, d = shot.actors[attacker.id], shot.actors[defender.id]
        for _ in range(lead_in):
            self._exchange(shot, attacker, defender, "graze", depth=depth + 1, quick=True)
            d.cut_at(a.cursor)
        if not quick and abs(a.x - d.x) < ARMED_STANDOFF - 1:
            # The breath before a new exchange is a still guard. Open it out of the blades first.
            self._recover_standoff(shot, attacker, defender)
        side = 1 if d.x > a.x else -1
        guard, ward = attacker.stance(a.holding), defender.stance(d.holding)
        now = max(a.cursor, d.cursor)
        a.turn(side)
        d.turn(-side)
        if abs(a.x - d.x) < ARMED_STANDOFF - 1:
            # Still inside a clash: catch up on the cut, not on a resting aim.
            self._cover_with_blade(a, now, False)
            self._cover_with_blade(d, now, False)
        else:
            a.until(now, guard)
            d.until(now, ward)
        drawn = attacker.has("slash")
        # A cut that lands reaches the man; one that is blocked reaches his blade, a little short of him.
        reach = attacker.reach() + (BLOCK_GAP if kind in {"parry", "riposte", "bind", "flurry"} else 0)
        lead = attacker.landing("slash", 0.4) if drawn else 3        # frames from the start of the cut to where it lands
        whole = attacker.length("slash") if drawn else lead + 1 + FOLLOW
        carry = attacker.end_shift("slash") / whole if drawn else 0.0     # px a frame the cut itself carries him
        stand = d.x + side * (self._gives(defender, kind) - carry * lead - reach)
        if kind == "dodge":
            # Short-reach sprites can finish the dash before the evasion starts.
            # Stop outside the other silhouette even on that first frame.
            stand = d.x - side * max(24, (d.x - stand) * side)
        gap = (stand - a.x) * side
        if gap >= 2:
            if gap > 80:
                a.go(stand - side * 40, "run").turn(side)
            shot.effect(a.cursor, "dust_puff", 8, rect=[round(a.x) - 8, place.ground - 8, 16, 8], facing=side)
            shot.sound(a.cursor, "whoosh.wav", 0.5)
            a.dash(stand, guard)
        elif gap <= -2:
            a.dash(stand, guard, face=side)         # too close to swing: a hop back, still facing him
        if depth == 0 and not quick and abs(a.x - d.x) >= ARMED_STANDOFF - 1:
            a.hold(guard, 2)
        swing = a.cursor
        lands = swing + lead
        shown = min(whole, lead + 1 + FOLLOW) if quick else whole
        if drawn:
            a._add("slash", shown, to_x=a.x + side * carry * shown)
        else:
            a.hold(guard, shown)
        between = round((a.x + d.x) / 2 + side * 8)
        shot.effect(lands - 2, "slash_arc", 7, rect=[between - 26, place.ground - 64, 52, 52], facing=side,
                    reach=reach, **({"tone": "blood"} if kind in GORE or kind == "kill" else {}))
        arms = arms_of(a.holding)
        shot.sound(max(swing, lands - 5), swing_sfx(a.holding), 0.9)
        shot.sound(swing, "whoosh.wav", 0.5)
        if kind == "riposte":
            self._struck(shot, defender, lands, "parry", side, gun=False, arms=arms)
            self._exchange(shot, defender, attacker, "parry" if depth == 0 else "dodge", depth=depth + 1, quick=True)
        elif kind == "flurry":
            self._struck(shot, defender, lands, "parry", side, gun=False, arms=arms)
            self._exchange(shot, attacker, defender, "parry", depth=depth + 1, quick=True)
        else:
            self._struck(shot, defender, lands, kind, side, gun=False, where=where, arms=arms)
        if depth == 0 and not quick:
            self._recover_standoff(shot, attacker, defender)

    def _string(self, shot: Shot, attacker: Role, defender: Role, cuts: int, locked: bool = False) -> None:
        """A run of quick cuts, every one of them blocked: blade on blade about three times a
        second, the attacker coming on a step with each cut and the other man giving ground.
        Of each cut only the middle is played, a few frames either side of the frame it lands on
        (wind-up and follow-through are what make a cut slow); the last of the run is followed
        through. Each meeting of the blades throws sparks, knocks the camera and holds the
        picture for an instant, the last one harder. `locked`: the last cut is not drawn back;
        the run ends on the frame it lands, blade on blade (see _bind)."""
        place = self.place
        a, d = shot.actors[attacker.id], shot.actors[defender.id]
        side = 1 if d.x > a.x else -1
        guard, ward = attacker.stance(a.holding), defender.stance(d.holding)
        now = max(a.cursor, d.cursor)
        a.turn(side).until(now, guard)
        d.turn(-side).until(now, ward)
        drawn, blocks = attacker.has("slash"), defender.has("parry")
        reach = attacker.reach() + BLOCK_GAP
        lead = attacker.landing("slash", 0.4) if drawn else 3
        whole = attacker.length("slash") if drawn else lead + 1 + FOLLOW
        block = defender.landing("parry", 0.35) if blocks else 0
        block_whole = defender.length("parry") if blocks else 0
        quick_in = max(2, min(QUICK_IN, lead))
        # He starts a step short of where his blade meets the other's, and makes the first cut stepping in.
        stand = d.x - side * (reach + STRING_STEP)
        gap = (stand - a.x) * side
        if gap >= 2:
            if gap > 80:
                a.go(stand - side * 40, "run").turn(side)
            shot.effect(a.cursor, "dust_puff", 8, rect=[round(a.x) - 8, place.ground - 8, 16, 8], facing=side)
            shot.effect(a.cursor, "speed_lines", 6, facing=side)
            shot.sound(a.cursor, "whoosh.wav", 0.6)
            a.dash(stand, guard)
        elif gap <= -2:
            a.dash(stand, guard, face=side)
        d.until(a.cursor, ward)
        step = STRING_STEP
        for index in range(cuts):
            final = index == cuts - 1
            # Syncopate the burst. A quick second contact, then a full anticipation
            # pose on the accent. Sample the same authored contact for every tempo.
            before = min(lead, quick_in + 2) if final else quick_in - index % 2
            before = max(2, before)
            lands = a.cursor + before
            after = (0 if locked else min(whole - lead - 1, FOLLOW + 2)) if final else QUICK_OUT
            if drawn:
                a._add("slash", before, to_x=a.x + side * step, anim_offset=max(0, lead - before), ghost=2)
                a._add("slash", 1 + after, anim_offset=lead)
            else:
                a._add(attacker.act(guard, a.holding), before, to_x=a.x + side * step, ghost=2)
                a.hold(guard, 1 + after)
            # The other man: on guard until his block comes up, the block landing on the same
            # frame as the cut, then driven back a step by it (as far as the street lets him go).
            into = max(0, min(QUICK_IN, block, lands - d.cursor))
            d.until(lands - into, ward)
            step = abs(place.clamp(d.x + side * STRING_STEP) - d.x)
            tail = (0 if locked else min(max(1, block_whole - block - 1), FOLLOW + 2)) if final else QUICK_OUT
            cross = round(d.x) - side * 22           # where the blades meet, in front of him
            give = 0 if final and locked else step
            if blocks:
                d._add("parry", into, anim_offset=block - into)
                d._add("parry", 1 + tail, to_x=d.x + side * give, anim_offset=block)
            else:
                d._add(defender.act(ward, d.holding), 1 + tail, to_x=d.x + side * give)
            # High, low, high: the cuts of a run do not all come in on the same line.
            lift = (0, 8, -6)[index % 3]
            # d.x already includes the upcoming slide. Centre the arc on contact,
            # not on the position the defender reaches after the freeze.
            between = cross
            shot.effect(lands - 1, "slash_arc", 6, rect=[between - 26, place.ground - 64 - lift, 52, 52], facing=side,
                        reach=reach)
            shot.effect(lands, "parry_sparks", 6, rect=[cross - 8, place.ground - 58 - lift, 16, 16], facing=side,
                        outcome="parry", target=defender.id)
            self._impact(shot, lands, cross, 50 + lift, side, "clash" if final else "tick", tone="steel")
            shot.sound(lands - before, swing_sfx(a.holding), 0.55)
            shot.sound(lands, clash_sfx(a.holding, d.holding), 0.95 if final else 0.8)
            if final:
                shot.sound(lands, "impact_boom.wav", 0.35)
                shot.effect(lands + 1, "dust_puff", 8, rect=[round(d.x) - 8, place.ground - 8, 16, 8], facing=-side)

    def _bind(self, shot: Shot, attacker: Role, defender: Role) -> None:
        """The blades lock. A short run of cuts, and the last is not drawn back: both men stay as
        they are on the frame it landed, blade against blade, leaning into it (sparks where the
        edges grind, the camera trembling), until the attacker throws the other man off."""
        place = self.place
        self._string(shot, attacker, defender, 3, locked=True)
        a, d = shot.actors[attacker.id], shot.actors[defender.id]
        side = 1 if d.x > a.x else -1
        guard, ward = attacker.stance(a.holding), defender.stance(d.holding)
        lock = max(a.cursor, d.cursor)
        a.until(lock, guard)
        d.until(lock, ward)
        strain = 14
        cross = round(d.x) - side * 22
        # Held on the frame the blades met (rate 0 shows one frame of the action), pressing forward.
        if attacker.has("slash"):
            lead = attacker.landing("slash", 0.4)
            a._add("slash", strain, to_x=a.x + side * 3, anim_offset=lead, rate=0)
        else:
            a.hold(guard, strain)
        if defender.has("parry"):
            d._add("parry", strain, to_x=d.x + side * 3, anim_offset=defender.landing("parry", 0.35), rate=0)
        else:
            d.hold(ward, strain)
        for grind in range(3):
            shot.effect(lock + 1 + grind * 4, "parry_sparks", 4, facing=side, rect=[cross - 8, place.ground - 58, 16, 16])
        shot.effect(lock, "screen_shake", strain, amp=2)
        shot.sound(lock + 1, clash_sfx(a.holding, d.holding), 0.6)
        # Thrown back off the blades.
        off = lock + strain
        self._impact(shot, off, cross + side * 3, 50, side, "clash", tone="steel")
        if attacker.has("slash"):
            a._add("slash", min(8, max(1, attacker.length("slash") - lead - 1)), anim_offset=lead + 1)
        d.reel(side, int(arms_of(a.holding).get("knock", 12)) + 6).play("stagger")
        shot.effect(off + 2, "dust_puff", 10, rect=[round(d.x) - 8, place.ground - 8, 16, 8], facing=side)
        shot.sound(off, "whoosh.wav", 0.6)
        shot.sound(off, "impact_boom.wav", 0.5)

    # ---- the moves of a duel beyond the run of cuts. Each is built from what every traced sheet
    # has (the cut, the block, the guard, the flinch) by where the men are put, how fast, and what
    # the picture does; each falls back to a plain run of cuts where the street leaves no room.

    def _timing(self, attacker: Role, defender: Role) -> dict:
        """Frames of the attacker's cut and the defender's block, as the moves need them."""
        drawn, blocks = attacker.has("slash"), defender.has("parry")
        lead = attacker.landing("slash", 0.4) if drawn else 3
        return {
            "drawn": drawn, "blocks": blocks, "lead": lead,
            "whole": attacker.length("slash") if drawn else lead + 1 + FOLLOW,
            "block": defender.landing("parry", 0.35) if blocks else 0,
            "block_whole": defender.length("parry") if blocks else 0,
        }

    def _face_off(self, shot: Shot, attacker: Role, defender: Role) -> tuple[Timeline, Timeline, int, str, str]:
        """Both men brought to the same frame, facing each other, on guard.

        A guard is a still pose. It is never held inside the armed standoff: they open the gap
        first, and only then stand ready."""
        self._recover_standoff(shot, attacker, defender)
        a, d = shot.actors[attacker.id], shot.actors[defender.id]
        side = 1 if d.x > a.x else -1
        guard, ward = attacker.stance(a.holding), defender.stance(d.holding)
        now = max(a.cursor, d.cursor)
        a.turn(side).until(now, guard)
        d.turn(-side).until(now, ward)
        return a, d, side, guard, ward

    def _room(self, x: float, toward: int, need: float) -> bool:
        """Whether the street goes on `need` pixels from x in that direction."""
        return abs(self.place.clamp(x + toward * need) - x) >= need - 1

    def _take_distance(self, shot: Shot, a: Timeline, d: Timeline, side: int, apart: float, guard: str, ward: str) -> None:
        """The attacker gets to `apart` pixels from the other man: a lunge in, or a spring back."""
        stand = d.x - side * apart
        gap = (stand - a.x) * side
        if gap >= 2:
            shot.effect(a.cursor, "dust_puff", 8, rect=[round(a.x) - 8, self.place.ground - 8, 16, 8], facing=side)
            a.dash(stand, guard)
        elif gap <= -2:
            a.dash(stand, guard, face=side)
        d.until(a.cursor, ward)

    def _blocked(self, shot: Shot, d: Timeline, defender: Role, lands: int, side: int, give: float, timing: dict,
                 ward: str, tail: int = FOLLOW + 2) -> None:
        """The defender's block coming up to land on frame `lands`, and what the blow does to him after."""
        into = max(0, min(QUICK_IN, timing["block"], lands - d.cursor))
        d.until(lands - into, ward)
        if timing["blocks"]:
            tail = min(tail, max(1, timing["block_whole"] - timing["block"] - 1))       # no more of the block than was drawn
            d._add("parry", into, anim_offset=timing["block"] - into)
            d._add("parry", 1 + tail, to_x=self.place.clamp(d.x + side * give), anim_offset=timing["block"])
        else:
            d.until(lands, ward)
            d._add(defender.act(ward, d.holding), 1 + tail, to_x=self.place.clamp(d.x + side * give))

    def _clang(self, shot: Shot, lands: int, cross: float, side: int, defender: Role, power: str = "clash", up: int = 50,
               blocked: bool = True, attack_weapon: str | None = None, defend_weapon: str | None = None) -> None:
        """Blade on blade on frame `lands`: sparks, the knock, the sound. `blocked`: it is the
        defender's block the blade met (the sparks name him), not his own cut."""
        place = self.place
        shot.effect(lands, "parry_sparks", 6, rect=[round(cross) - 8, place.ground - up - 8, 16, 16], facing=side,
                    **({"outcome": "parry", "target": defender.id} if blocked else {}))
        self._impact(shot, lands, cross, up, side, power, tone="steel")
        shot.sound(lands, clash_sfx(attack_weapon, defend_weapon), 0.95)
        shot.sound(lands, "impact_boom.wav", 0.4)

    def _leap(self, shot: Shot, attacker: Role, defender: Role) -> None:
        """He springs back for room, leaps, and brings the blade down from overhead; the other
        gets his own up in time and is driven back across the stones by the weight of it."""
        place = self.place
        a, d, side, guard, ward = self._face_off(shot, attacker, defender)
        timing = self._timing(attacker, defender)
        reach = attacker.reach() + BLOCK_GAP
        run_up, give = 44, 16
        if not (self._room(d.x, -side, reach + run_up) and self._room(d.x, side, give) and timing["drawn"]):
            return self._string(shot, attacker, defender, 3)
        self._take_distance(shot, a, d, side, reach + run_up, guard, ward)
        a.hold(guard, 3)                                   # he gathers himself
        flight = 9
        start = a.cursor
        lands = start + flight
        a._add("slash", flight, to_x=d.x - side * reach, anim_offset=max(0, timing["lead"] - flight), hop=24, ghost=3)
        a._add("slash", 1 + min(timing["whole"] - timing["lead"] - 1, FOLLOW + 4), anim_offset=timing["lead"])
        self._blocked(shot, d, defender, lands, side, give, timing, ward)
        cross = round(d.x) - side * (22 + give)
        shot.effect(start, "speed_lines", flight, facing=side)
        shot.effect(lands - 1, "slash_arc", 7, rect=[round((a.x + d.x) / 2) - 30, place.ground - 76, 60, 60], facing=side, reach=reach)
        self._clang(shot, lands, cross, side, defender, "hit", up=56, attack_weapon=a.holding, defend_weapon=d.holding)
        shot.effect(lands, "dust_puff", 12, rect=[round(a.x) - 10, place.ground - 8, 20, 8], facing=-side)
        shot.effect(lands + 1, "dust_puff", 12, rect=[round(d.x) - 8, place.ground - 8, 16, 8], facing=side)
        shot.sound(start, "whoosh.wav", 0.8)
        shot.sound(lands - 3, swing_sfx(a.holding), 0.9)

    def _thrust(self, shot: Shot, attacker: Role, defender: Role) -> None:
        """A straight lunge, the whole body behind the point; the other slips back from it and,
        while the attacker is still stretched out, comes in with two quick cuts of his own."""
        place = self.place
        a, d, side, guard, ward = self._face_off(shot, attacker, defender)
        timing = self._timing(attacker, defender)
        reach = attacker.reach()
        run_up, slip = 38, 22
        if not (self._room(d.x, -side, reach + run_up) and self._room(d.x, side, slip) and timing["drawn"]):
            return self._string(shot, attacker, defender, 3)
        self._take_distance(shot, a, d, side, reach + run_up, guard, ward)
        a.hold(guard, 2)
        start = a.cursor
        lands = start + 4
        # The frame of the cut on which the blade is furthest out, held through the lunge.
        a._add("slash", 4, to_x=d.x - side * reach, anim_offset=timing["lead"], rate=0, ghost=4)
        a._add("slash", 6, anim_offset=timing["lead"], rate=0)                 # stretched out, the point in the air
        d.until(lands - 1, ward)
        d._add(defender.act(ward, d.holding), 6, to_x=d.x + side * slip, ghost=2)
        shot.effect(start, "speed_lines", 6, facing=side)
        shot.effect(lands, "slash_arc", 5, rect=[round(a.x + side * reach / 2) - 26, place.ground - 62, 52, 40], facing=side, reach=reach)
        shot.effect(lands - 1, "dust_puff", 8, rect=[round(d.x) - 8, place.ground - 8, 16, 8], facing=-side)
        shot.sound(start, "whoosh.wav", 0.9)
        shot.sound(lands, swing_sfx(a.holding), 0.7)
        a.until(max(a.cursor, d.cursor), guard)
        self._string(shot, defender, attacker, 2)

    def _swap(self, shot: Shot, attacker: Role, defender: Role) -> None:
        """He cuts on the run and goes past: steel rings as he passes, and the two have changed
        ends of the street, turned to face each other again."""
        place = self.place
        a, d, side, guard, ward = self._face_off(shot, attacker, defender)
        timing = self._timing(attacker, defender)
        reach = attacker.reach() + BLOCK_GAP
        lead_in, beyond = 20, 48
        if not (self._room(d.x, -side, reach + lead_in) and self._room(d.x, side, beyond) and timing["drawn"]):
            return self._string(shot, attacker, defender, 3)
        self._take_distance(shot, a, d, side, reach + lead_in, guard, ward)
        start = a.cursor
        run, into = 8, 2
        total = reach + lead_in + beyond
        # He is a blade's reach from the man when he has covered the lead-in: that frame is the
        # cut, and the run goes on from it without a check.
        lands = start + into
        a._add("slash", into, to_x=d.x - side * reach, anim_offset=max(0, timing["lead"] - into), ghost=4)
        drawn = max(1, min(run - into, timing["whole"] - timing["lead"]))          # as much of the cut as the sheet has
        end_x = d.x + side * beyond
        a._add("slash", drawn, to_x=a.x + (end_x - a.x) * drawn / (run - into), anim_offset=timing["lead"], ghost=4)
        if drawn < run - into:
            a._add("slash", run - into - drawn, to_x=end_x, anim_offset=timing["whole"] - 1, rate=0, ghost=4)
        shot.crossings.append([attacker.id, defender.id])
        self._blocked(shot, d, defender, lands, side, -4, timing, ward, tail=run - into)
        cross = round(d.x) - side * 20
        shot.effect(start, "speed_lines", run, facing=side)
        shot.effect(lands, "slash_arc", 6, rect=[round(d.x) - side * 24 - 28, place.ground - 66, 56, 56], facing=side, reach=reach)
        self._clang(shot, lands, cross, side, defender, attack_weapon=a.holding, defend_weapon=d.holding)
        shot.effect(start, "dust_puff", 10, rect=[round(a.x) - side * total - 8, place.ground - 8, 16, 8], facing=side)
        shot.sound(start, "whoosh.wav", 0.9)
        shot.sound(lands - 1, swing_sfx(a.holding), 0.8)
        # Beyond him, he checks and turns; the other turns to keep him in front.
        end = max(a.cursor, d.cursor)
        a.until(end, guard).turn(-side).hold(guard, 4)
        d.until(end, ward).turn(side).hold(ward, 4)
        shot.effect(end, "dust_puff", 8, rect=[round(a.x) - 8, place.ground - 8, 16, 8], facing=side)

    def _shove(self, shot: Shot, attacker: Role, defender: Role) -> None:
        """One cut to bring the other's blade up, and he goes in under it with his shoulder: the
        man is thrown back off his balance, and two cuts follow before he has his feet again."""
        place = self.place
        a, d, side, guard, ward = self._face_off(shot, attacker, defender)
        thrown = int(arms_of(a.holding).get("knock", 12)) + 14
        reels = abs(defender.end_shift("stagger")) if defender.has("stagger") else 0       # how far his own stagger carries him
        if not self._room(d.x, side, thrown + reels + 3 * STRING_STEP + 8):
            return self._string(shot, attacker, defender, 3)
        self._string(shot, attacker, defender, 1)
        a, d = shot.actors[attacker.id], shot.actors[defender.id]
        now = max(a.cursor, d.cursor)
        a.until(now, guard)
        d.until(now, ward)
        start = a.cursor
        a._add(attacker.act(guard, a.holding), 3, to_x=d.x - side * 24, ghost=3)       # body first
        hit = a.cursor
        d.until(hit, ward)
        d.reel(side, thrown).play("stagger")
        shot.effect(hit, "impact_burst", 7, rect=[round(d.x) - side * 12 - 1, place.ground - 45, 3, 3], facing=side, size=16, tone="fire")
        shot.effect(hit, "hit_stop", 3)
        shot.effect(hit, "screen_shake", 9, amp=5, facing=side)
        shot.effect(hit + 1, "dust_puff", 10, rect=[round(d.x) - 8, place.ground - 8, 16, 8], facing=side)
        shot.sound(start, "whoosh.wav", 0.7)
        shot.sound(hit, hit_sfx(a.holding, defender.material), 0.8)
        shot.sound(hit, "impact_boom.wav", 0.6)
        a.hold(guard, 4)
        # He is on him again before the man has his feet: the cuts land on a guard thrown up anyhow.
        d.cut_at(max(a.cursor + 4, hit + 8))
        self._string(shot, attacker, defender, 2)

    def _rebound(self, shot: Shot, attacker: Role, defender: Role) -> None:
        """Both cut at once. The blades meet between them with everything each has, and both are
        thrown a step back by it; neither gives the other time, and both come straight in again."""
        place = self.place
        a, d, side, guard, ward = self._face_off(shot, attacker, defender)
        mine, his = self._timing(attacker, defender), self._timing(defender, attacker)
        longer = max(attacker.reach(), defender.reach()) + BLOCK_GAP
        back = 12
        if not (mine["drawn"] and his["drawn"] and self._room(a.x, -side, back + 4) and self._room(d.x, side, back + 4)):
            return self._string(shot, attacker, defender, 3)
        self._take_distance(shot, a, d, side, longer + STRING_STEP, guard, ward)
        before = max(2, min(QUICK_IN + 2, mine["lead"], his["lead"]))
        lands = max(a.cursor, d.cursor) + before
        for me, timing, toward in ((a, mine, side), (d, his, -side)):
            me.until(lands - before, guard if me is a else ward)
            me._add("slash", before, to_x=me.x + toward * STRING_STEP / 2, anim_offset=max(0, timing["lead"] - before), ghost=2)
            me._add("slash", 1, anim_offset=timing["lead"])
            me._add("slash", 6, to_x=place.clamp(me.x - toward * back), anim_offset=timing["lead"], rate=0)       # thrown back as he stands
        cross = round((a.x + d.x) / 2)
        whose = attacker if attacker.reach() >= defender.reach() else defender
        shot.effect(lands - 1, "slash_arc", 6, rect=[cross - 28, place.ground - 66, 56, 56],
                    facing=side if whose is attacker else -side, reach=longer)
        self._clang(shot, lands, cross, side, defender, "hit", up=52, blocked=False,
                    attack_weapon=a.holding, defend_weapon=d.holding)
        shot.effect(lands + 1, "screen_flash", 2, strength=0.3)
        for me, toward in ((a, side), (d, -side)):
            shot.effect(lands + 2, "dust_puff", 10, rect=[round(me.x) - 8, place.ground - 8, 16, 8], facing=toward)
        shot.sound(lands - before, swing_sfx(a.holding), 0.8)
        end = max(a.cursor, d.cursor)
        a.until(end, guard)
        d.until(end, ward)

    def _sweep(self, shot: Shot, attacker: Role, defender: Role) -> None:
        """A cut at the legs. The other man is not there: he has jumped it, and comes down
        cutting."""
        place = self.place
        a, d, side, guard, ward = self._face_off(shot, attacker, defender)
        timing = self._timing(attacker, defender)
        reach = attacker.reach()
        if not (timing["drawn"] and self._room(d.x, side, 10) and self._room(d.x, -side, reach + STRING_STEP)):
            return self._string(shot, attacker, defender, 3)
        self._take_distance(shot, a, d, side, reach + STRING_STEP, guard, ward)
        before = max(2, min(QUICK_IN, timing["lead"]))
        start = a.cursor
        lands = start + before
        a._add("slash", before, to_x=a.x + side * STRING_STEP, anim_offset=max(0, timing["lead"] - before), ghost=2)
        a._add("slash", 1 + min(timing["whole"] - timing["lead"] - 1, FOLLOW + 2), anim_offset=timing["lead"])
        d.until(lands - 2, ward)
        d._add(defender.act(ward, d.holding), 9, to_x=d.x + side * 6, hop=16, ghost=2)        # over the blade
        shot.effect(lands - 1, "slash_arc", 6, rect=[round((a.x + d.x) / 2) - 26, place.ground - 40, 52, 36], facing=side, reach=reach)
        shot.effect(lands - 2, "dust_puff", 8, rect=[round(d.x) - 8, place.ground - 8, 16, 8], facing=side)
        shot.sound(start, swing_sfx(a.holding), 0.8)
        shot.sound(lands - 2, "whoosh.wav", 0.6)
        shot.effect(d.cursor, "dust_puff", 8, rect=[round(d.x) - 8, place.ground - 8, 16, 8], facing=-side)
        a.until(max(a.cursor, d.cursor), guard)
        self._string(shot, defender, attacker, 2)

    # What a round of a duel may be, in the order they are dealt (the screenplay says how many
    # rounds; the director deals the kinds so that no two fights are the same fight).
    PHRASES = ("parry", "leap", "riposte", "swap", "flurry", "sweep", "rebound", "thrust", "shove", "dodge")

    def _phrase(self, shot: Shot, attacker: Role, defender: Role, kind: str) -> None:
        """A few seconds of a duel in which nobody is hurt: "parry" (a run of cuts, all blocked),
        "flurry" (a longer run), "riposte" (a short run, and the other man answers with a run of
        his own, driving him back the way they came), "dodge" (he springs back out of a full cut
        and comes straight in again), "bind" (after a run the blades lock, they strain, one is
        thrown back), "leap" (a jump and a cut from overhead), "thrust" (a lunge that is slipped
        and answered), "swap" (a cut on the run, past the man: they change ends), "shove" (a
        shoulder under the guard, and cuts while he staggers), "rebound" (both cut at once and
        are thrown apart), "sweep" (a cut at the legs, jumped)."""
        if kind == "flurry":
            self._string(shot, attacker, defender, 5)
        elif kind == "riposte":
            self._string(shot, attacker, defender, 2)
            self._string(shot, defender, attacker, 3)
        elif kind == "dodge":
            self._exchange(shot, attacker, defender, "dodge")        # the whole cut, through empty air
            self._string(shot, defender, attacker, 2)
        elif kind == "bind":
            self._bind(shot, attacker, defender)
        elif kind in {"leap", "thrust", "swap", "shove", "rebound", "sweep"}:
            getattr(self, f"_{kind}")(shot, attacker, defender)
        else:
            self._string(shot, attacker, defender, 3)
        self._recover_standoff(shot, attacker, defender)

    def _pass_cut(self, shot: Shot, attacker: Role, defender: Role, result: str, where: str | None = None) -> None:
        """The cut made at a run, past the other man. He measures the distance, goes through in one
        movement and stops beyond; both stand still; then it shows."""
        place = self.place
        a, d = shot.actors[attacker.id], shot.actors[defender.id]
        side = 1 if d.x > a.x else -1
        guard, ward = attacker.stance(a.holding), defender.stance(d.holding)
        now = max(a.cursor, d.cursor)
        a.turn(side).until(now, guard)
        d.turn(-side).until(now, ward)
        length = attacker.length("slash") if attacker.has("slash") else 16
        arc = max(1, (attacker.landing("slash", 0.4) if attacker.has("slash") else 6) - 2)
        share = arc / length
        reach = attacker.reach()
        # On the frame of the arc he is a blade's reach short of the other man; he ends well past him.
        end_x = place.clamp(d.x + side * 50)
        start_x = place.clamp(((d.x - side * reach) - end_x * share) / (1 - share))
        end_x = ((d.x - side * reach) - start_x * (1 - share)) / share
        back = (a.x - start_x) * side
        if back > 3:
            a.dash(start_x, guard, face=side)          # springs back to the run-up
        elif back < -3:
            a.go(start_x, "walk").turn(side)
        a.hold(guard, 8)                              # a held breath
        d.until(a.cursor, ward)
        swing = a.cursor
        a._add(attacker.act("slash", a.holding), length, to_x=end_x, ghost=4)
        shot.crossings.append([attacker.id, defender.id])
        shot.effect(swing, "speed_lines", min(length, 12), facing=side)
        shot.effect(swing, "dust_puff", 10, rect=[round(start_x) - 8, place.ground - 8, 16, 8], facing=side)
        shot.effect(swing + arc, "slash_arc", 8, rect=[round(d.x) - side * 20 - 30, place.ground - 68, 60, 60],
                    facing=side, reach=reach, tone="blood")
        shot.effect(swing + arc, "screen_flash", 2, strength=0.5)
        shot.sound(swing, "whoosh.wav", 0.9)
        shot.sound(swing + arc, swing_sfx(a.holding), 1.0)
        a.hold(guard, 10)                              # his back to the other man: it is already done
        self._struck(shot, defender, swing + length + 6, result, side, gun=False, where=where, arms=arms_of(a.holding))
        if d.gore:
            # He is standing beyond the body now: it falls away from him, not at his feet.
            d.gore["fall"] = -side
            d.tracks[-1]["gore"]["fall"] = -side
        a.until(d.cursor, guard)

    def _close_blades(self, shot: Shot, first: Role, second: Role) -> None:
        """Fighters who open a duel across the street dash in with dust, instead of cutting from
        a standing start. A pair already at a blade's length is left where the phrases put them."""
        a, b = shot.actors[first.id], shot.actors[second.id]
        side = 1 if b.x > a.x else -1
        gap = (b.x - a.x) * side
        reach = max(first.reach(), second.reach())
        if gap < reach + 40:
            return
        stand = b.x - side * (reach + 18)
        place = self.place
        shot.effect(a.cursor, "dust_puff", 8, rect=[round(a.x) - 8, place.ground - 8, 16, 8], facing=side)
        shot.sound(a.cursor, "whoosh.wav", 0.6)
        a.dash(stand, first.stance(a.holding))
        b.turn(-side)

    def _stir_bystanders(self, shot: Shot, *fighters: str) -> None:
        """People watching a fight are not statues. On a heavy clash they flinch or give a step,
        if their sheet has a flinch or a look to play."""
        busy = set(fighters)
        clashes: list[tuple[int, float]] = []
        for event in shot.events:
            if event.get("op") != "effect" or event.get("kind") != "impact_burst":
                continue
            if int(event.get("size") or 0) < 15:
                continue
            rect = event.get("rect") or [0]
            clashes.append((int(event["offset"]), float(rect[0]) if rect else 0.0))
        if not clashes:
            return
        place = self.place
        for name, me in shot.actors.items():
            if name in busy or shot.poses.get(name) == "down" or me.gore:
                continue
            role = me.role
            rest, extra = self._rest(role, shot.poses[name], me.holding)
            chosen: list[tuple[int, float]] = []
            last = -999
            for at, impact_x in clashes:
                if at < me.cursor + 8 or at - last < 22:
                    continue
                if abs(impact_x - me.x) > 170:
                    continue
                chosen.append((at, impact_x))
                last = at
                if len(chosen) >= 2:
                    break
            for at, impact_x in chosen:
                me.until(at, rest, **extra)
                nearest = min((shot.actors[fid].x for fid in busy if fid in shot.actors),
                              key=lambda x: abs(x - me.x), default=impact_x)
                away = -1 if nearest >= me.x else 1
                recoil = place.clamp(me.x + away * 6)
                if any(abs(recoil - shot.actors[fid].x) < 36 for fid in busy if fid in shot.actors):
                    recoil = me.x
                if role.has("react") and not self._utility_blocks(role, "react"):
                    action, frames = "react", max(6, role.length("react"))
                elif role.has("look_around") and not self._utility_blocks(role, "look_around"):
                    action, frames = role.act("look_around", me.holding), 10
                else:
                    action, frames = role.act(rest, me.holding), 6
                me._add(action, frames, to_x=recoil, ghost=1)

    def _frame_fight(self, shot: Shot, *names: str) -> None:
        """A fight is shown whole: the camera stands back far enough to hold everywhere the
        fighters go in the shot, so a man who is driven across the street stays in the picture."""
        xs = [point for name in names for track in shot.actors[name].tracks
              for point in (track["from"][0], track["to"][0])]
        shot.camera = ("fixed", self.place.camera_x(min(xs), max(xs)))
        if max(xs) - min(xs) > PORTRAIT_W - 50:
            last = shot.actors[names[-1]]
            shot.portrait_x = self.place.camera_x(last.x, view=PORTRAIT_W)

    def duel(self, beat: dict) -> None:
        """Blades at length. `who` and `with` trade cuts for `rounds` exchanges and it ends as
        `result` says: "break" (they part unhurt), "hit" (the loser is cut and driven back), "kill",
        or cut apart ("behead", "sever", "cleave"). `winner` lands the last blow (default `who`).
        With "pass" the last blow is delivered at a run, past the other man. The exchanges are cut
        into shots of a few seconds; the last blow has a shot to itself."""
        first, second, place = self._role(beat), self._role(beat, "with"), self.place
        self._spot(first)
        self._spot(second)
        for role in (first, second):
            if not role.weapon_of("blade"):
                raise ScreenplayError(f"{role.id!r} has no blade for a duel")
        winner = self.cast.get(str(beat.get("winner"))) or first
        loser = second if winner is first else first
        result = self._result(beat, "break")
        rounds = max(1, round(int(beat.get("rounds", 4)) * self.fight))
        lines = self._lines_of(beat)
        middle = self.PHRASES[:5] + ("bind",) + self.PHRASES[5:]
        plan = []
        for index in range(rounds):
            last = index == rounds - 1
            attacker = winner if (rounds - 1 - index) % 2 == 0 else loser
            kind = ("bind" if result == "break" else result) if last else middle[(index + len(self.shots)) % len(middle)]
            if not lines and index == rounds - 2 and result != "break" and "leap" in self.PHRASES:
                # Give the eventual loser the high ground just before the reversal.
                # Avoid two jumps if the preceding round already used that pose.
                kind = "rebound" if plan and plan[-1][2] == "leap" and "rebound" in self.PHRASES else "leap"
            plan.append((attacker, loser if attacker is winner else winner, kind, last))
        number = 0
        while plan:
            shot = self._open("fight", "fight")
            if number == 0:
                self._meanwhile(shot, beat)
            for role in (first, second):
                self._arm(shot, role, "blade")
            a, b = shot.actors[first.id], shot.actors[second.id]
            if number == 0 and place.occluders and (
                place.occlusion_ratio(a.x, a.y) > MAX_OCCLUSION_RATIO
                or place.occlusion_ratio(b.x, b.y) > MAX_OCCLUSION_RATIO
            ):
                safe_a, safe_b = place.safe_duel_positions(a.x, b.x, place.ground)
                if abs(safe_a - a.x) >= 2:
                    a.go(safe_a, "walk")
                if abs(safe_b - b.x) >= 2:
                    b.go(safe_b, "walk")
            self._close_blades(shot, first, second)

            def far() -> int:
                """How long the shot is so far: what is staged, and the frames its blows will be held."""
                stops = {event["offset"]: int(event["frames"]) for event in shot.events if event.get("kind") == "hit_stop"}
                return max(a.cursor, b.cursor) + sum(stops.values())

            # A shot holds the exchanges that start in its first four seconds; the last blow has a
            # shot to itself when anything came before it.
            while plan and far() < 100:
                attacker, defender, kind, last = plan[0]
                if last and far() > 40:
                    break
                plan.pop(0)
                if not last:
                    self._phrase(shot, attacker, defender, kind)
                    continue
                # What is said over the last blow may take longer than the blow: the blades go on
                # meeting until it is time for it, so that nobody stands waiting for the narrator.
                turn = 0
                while far() + FINISH_SPAN < self._need(lines):
                    self._string(shot, *((defender, attacker) if turn % 2 == 0 else (attacker, defender)), 3)
                    turn += 1
                if beat.get("pass") and (kind == "kill" or kind in GORE):
                    self._pass_cut(shot, attacker, defender, kind, beat.get("where"))
                elif kind == "bind":
                    self._phrase(shot, attacker, defender, kind)
                elif not lines and (kind == "kill" or kind in GORE):
                    # Silent action can play to the movement alone. Separate the fast
                    # counter from its payoff with a short, visible weight shift.
                    self._string(shot, attacker, defender, 2)
                    self._recover_standoff(shot, attacker, defender)
                    lead, foe = shot.actors[attacker.id], shot.actors[defender.id]
                    start = max(lead.cursor, foe.cursor)
                    lead.until(start, attacker.stance(lead.holding))
                    lead._add(attacker.act("slash", lead.holding), 7,
                              to_x=place.clamp(lead.x - lead.facing * 6), rate=0)
                    foe.until(lead.cursor, defender.stance(foe.holding))
                    self._exchange(shot, attacker, defender, kind, beat.get("where"))
                    # Let the landing read before the next shot, even without a caption.
                    shot.least = max(shot.least, foe.cursor + 10)
                else:
                    # The blow that settles it ends a combination: he beats the other's blade
                    # aside twice, then two quick cuts open the way for a kill, one for a wound.
                    self._string(shot, attacker, defender, 2)
                    opening = 2 if kind == "kill" or kind in GORE else 1 if kind == "hit" else 0
                    self._exchange(shot, attacker, defender, kind, beat.get("where"), lead_in=opening)
            share = lines if not plan else (lines[:1] if len(lines) > 1 else [])
            if plan:
                # More of the duel follows in the next shot: they stay at it for as long as the
                # words over this one last.
                turn = number
                while far() + 28 < self._need(share):
                    self._string(shot, *((first, second) if turn % 2 == 0 else (second, first)), 3)
                    turn += 1
            # The pause between rounds, and the hold after the last clash, is a still aim.
            # It stands at the armed standoff, never at the distance the blade just reached.
            self._recover_standoff(shot, first, second)
            end = max(a.cursor, b.cursor) + 6
            for role, timeline in ((first, a), (second, b)):
                if shot.poses[role.id] == "ready":
                    timeline.until(end, role.stance(timeline.holding))
            self._stir_bystanders(shot, first.id, second.id)
            self._frame_fight(shot, first.id, second.id)
            lines = lines[len(share):]
            self._close(shot, share)
            number += 1
        place.fought = True

    # ---- sequences that are not a place

    def _world_landmarks(self, vista_scene: str, meta: dict) -> set[str]:
        """Collect landmark and prop names from other non-vista scenes of the same world."""
        world = str(meta.get("world") or self.play.get("theme") or "").strip().lower()
        found: set[str] = set()
        scenes_dir = LIBRARY / "scenes"
        if scenes_dir.is_dir():
            for child in scenes_dir.iterdir():
                if child.name == vista_scene or child.name.startswith("iso_"):
                    continue
                smeta_path = child / "scene.json"
                if not smeta_path.is_file():
                    continue
                try:
                    smeta = _read(smeta_path)
                except Exception:
                    continue
                sworld = str(smeta.get("world") or smeta.get("palette") or "").lower()
                if world and world not in sworld and not child.name.startswith(world[:4]):
                    continue
                for mark in smeta.get("landmarks") or []:
                    if not isinstance(mark, dict):
                        continue
                    for key in ("title", "name", "label"):
                        val = str(mark.get(key) or "").strip()
                        if val:
                            found.add(val)
                    mid = str(mark.get("id") or "").strip()
                    if mid:
                        found.add(mid.replace("_", " "))
        for seq in self.play.get("sequences") or []:
            for beat in seq.get("beats") or []:
                for asset in (beat.get("asset"), (beat.get("unload") or {}).get("asset")):
                    if not asset:
                        continue
                    pmeta_path = LIBRARY / "props" / str(asset) / "prop.json"
                    if pmeta_path.is_file():
                        try:
                            title = str(_read(pmeta_path).get("title") or "").strip()
                            if title:
                                found.add(title)
                        except Exception:
                            pass
        return found

    def vista(self, sequence: dict) -> None:
        """The whole city in one frame: where we are, and what time it is."""
        scene = str(sequence["map"])
        scene_path = LIBRARY / "scenes" / scene / "scene.json"
        if not (LIBRARY / "scenes" / scene).is_dir() or not scene_path.is_file():
            raise ScreenplayError(f"no map {scene!r} in the library")
        meta = _read(scene_path)
        lines = self._lines_of(sequence)
        raw_texts = [line["text"] for line in lines] if lines else (
            [sequence["text"]] if isinstance(sequence.get("text"), str) else list(sequence.get("text") or [])
        )
        vista_err = validate_vista_narration(meta, raw_texts, other_landmarks=self._world_landmarks(scene, meta))
        if vista_err:
            raise ScreenplayError(vista_err)
        self.vistas += 1
        # A map shot is a held shot: the grammar asks for three and a half seconds at least,
        # and the words over it may ask for more.
        total = max(90, self._need(lines))
        # A map shot may last eight seconds. A longer line is carried by two pans, end to end.
        parts = [total] if total <= SHOT_MAX else [total // 2, total - total // 2]
        for index, frames in enumerate(parts):
            shot = Shot("vista", "establish")
            shot.scene_index = self._cur_scene_index
            shot.beat_index = 0
            shot.beat_do = "vista"
            shot.extra["scene_id"] = scene
            shot.frames = frames
            # The camera reads the whole map and then closes on it; the map itself is
            # fitted into the frame rather than panned across, so nothing is left out.
            # The move is given in the map's own pixels: it starts on the middle of the
            # city and ends on the place the shot is about.
            focus = sequence.get("focus")
            size = meta.get("size", [320, 320])
            centre = [int(size[0]) // 2, int(size[1]) // 2]
            if focus:
                centre = [int(focus[0]), int(focus[1])]
            shot.extra["fit_pan"] = centre
            shot.extra["pan_from"] = centre
            shot.extra["pan_to"] = centre
            # The whole map in frame, and then a little closer in.
            shot.extra["fit_zoom"] = 1.0
            shot.extra["fit_zoom_to"] = 1.18
            if sequence.get("time") == "night":
                shot.effect(0, "night_grade", frames)
            for weather in sequence.get("weather") or []:
                kind = {"rain": "rain", "dust": "dust_haze", "snow": "snow"}.get(weather)
                if kind:
                    shot.effect(0 if index else 6, kind, frames - (0 if index else 6))
            if sequence.get("sound") and index == 0:
                shot.sound(8, str(sequence["sound"]), 0.5)
            shot.lines = lines if index == 0 else []
            self.shots.append(shot)

    def drive(self, sequence: dict) -> None:
        """Shots from the road: through the windscreen, from the saddle, from behind the bike."""
        # One rider, one machine: seen from behind (pursuer) and from its own saddle, the bike is
        # the same sport bike that passes the car in the brake view.
        views = {
            "cockpit": ("fpv_drive", "suv_yaw"), "mirror": ("fpv_drive", "discover"), "brake": ("fpv_drive", "react"),
            "road": ("fpv_drive", "suv_landmarks"), "pursuer": ("moto_chase", "chase_a"),
            "pursuer_again": ("moto_chase", "chase_b"), "saddle": ("moto_fpv", "chase_b"),
        }
        for beat_idx, beat in enumerate(sequence["beats"]):
            view = str(beat.get("view", "cockpit"))
            if view not in views:
                raise ScreenplayError(f"unknown drive view {view!r}; known: {sorted(views)}")
            lines = self._lines_of(beat)
            shot = Shot("drive", "road")
            shot.scene_index = self._cur_scene_index
            shot.beat_index = beat_idx
            shot.beat_do = f"drive:{view}"
            shot.extra["shot_type"], shot.extra["drive_tag"] = views[view]
            # A drive shot with no words in it is cut short: a row of long shots of the road
            # is where a film stops being watched. The words, when there are any, still set
            # how long it has to be.
            shot.frames = max(60, self._need(lines), self._shot_frames)
            ahead = beat.get("ahead")
            if view in {"pursuer", "pursuer_again"}:
                # The rider's quarry: the hero's car ahead, closing.
                far, near = (36.0, 13.0) if view == "pursuer" else (70.0, 34.0)
                shot.extra["lead"] = ("wasteland_suv_rear", 1.75, [(0, far), (shot.frames - 1, near)])
            elif view == "brake":
                # The bike cannot stop: it comes past on the left and shoots ahead.
                third = max(12, shot.frames // 4)
                shot.extra["lead"] = ("raider_moto_rear", -1.75, [(0, 0.5), (third + 18, 0.5), (third + 20, 2.6),
                                                                (third + 46, 16.0), (shot.frames - 1, 46.0)])
                shot.effect(third, "screen_shake", 18, amp=3)            # the brakes bite
                shot.sound(third + 18, "whoosh.wav", 0.8)                 # and the bike goes by
            elif ahead:
                shot.extra["lead"] = (str(ahead), 1.75, [(0, 40.0), (shot.frames - 1, 30.0)])
            shot.lines = lines
            self.shots.append(shot)

    def tableau(self, beat: dict) -> None:
        """A still picture, taken of one place: the frame holds it and closes in a little.

        A tableau is not a shot of people moving. It is the picture itself -- a street, a
        gate, a room -- framed and held while one line is read over it. It is the shot that
        gives a film its look of a place, and it is the one that must not be a still
        photograph: the frame breathes in, and whatever the place has that moves (fire,
        rain, steam) keeps moving over it.
        """
        lines = self._lines_of(beat)
        place = self.place
        shot = Shot("tableau", str(beat.get("mood", "tense")))
        shot.scene_index = self._cur_scene_index
        shot.beat_index = self._cur_beat_index
        shot.beat_do = "tableau"
        shot.place = place
        # The point of the picture: where the frame is centred, in the place's own pixels.
        focus = beat.get("focus")
        if focus:
            centre = [int(focus[0]), int(focus[1])]
        else:
            centre = [place.width // 2, place.ground - 40]
        # How close the frame is: 1 is the whole place, more is a part of it.
        zoom = float(beat.get("zoom", 1.6))
        if zoom < 1.0:
            zoom = 1.0
        shot.extra["fit_pan"] = centre
        shot.extra["fit_zoom"] = zoom
        shot.extra["fit_zoom_to"] = float(beat.get("zoom_to", zoom * 1.06))
        shot.extra["shot_type"] = "dramatic_tableau"
        # The picture is held for as long as the words over it need, and no longer.
        shot.frames = max(60, self._need(lines), self._shot_frames)
        shot.lines = lines
        # Whatever the place has that moves keeps moving over the still frame.
        for kind in ("rain", "dust_haze", "snow"):
            if kind in (beat.get("weather") or []):
                shot.effect(0, kind, None)
        # "dust" is the name a screenplay uses; "dust_haze" is the effect that draws it.
        if "dust" in (beat.get("weather") or []):
            shot.effect(0, "dust_haze", None)
        self.shots.append(shot)

    # ---- running the screenplay

    BEATS = {
        "arrive": "arrive", "leave": "leave", "enter": "enter", "walk": "walk", "say": "say",
        "hold": "hold", "standoff": "hold", "closeup": "closeup", "shoot": "shoot", "strike": "strike",
        "place": "place_thing", "move_prop": "move_prop", "present": "present", "duel": "duel", "tableau": "tableau",
        "throw_prop": "throw_prop", "cast_talisman": "throw_prop",
    }

    def stage(self) -> None:
        """Walk the screenplay once, with spoken lengths already known, and stage every shot.

        A scene's length is divided between its shots, and how many shots it really has is only
        known once it has been staged: one beat may open several shots. So the film is staged
        twice: the first time to count, the second time to give each shot its share.
        """
        self._pace_lines()
        if self._budgeted():
            self._stage_pass()
            counted = list(self._scene_shots)
            natural = [shot.frames for shot in self.shots]
            self.shots = []
            self.vistas = 0
            self._scene_shots = counted
            self._shot_floors = self._spread(natural)
            self._stage_pass()
            self.shots = merge_static_shots(self.shots)
            return
        self._stage_pass()
        self.shots = merge_static_shots(self.shots)

    def _spread(self, natural: list[int]) -> list[int]:
        """How many frames each shot is given, so that the film comes out the length it was
        planned for.

        A shot that has more to say keeps more of the film: the share is divided in the
        proportion of what the shots had to say in the first place, so no shot is left standing
        still while another talks.
        """
        if not natural:
            return []
        wanted = sum(self._scene_seconds())
        total = sum(natural)
        floors = []
        for frames in natural:
            share = round(wanted * frames / total) if total else 0
            floors.append(max(1, min(MAX_SHOT_SECONDS * FPS, share)))
        return floors

    def _scene_seconds(self) -> list[float]:
        """How many seconds each scene of the film is meant to be."""
        return [float(sequence.get("scene_seconds") or 0) for sequence in self.play["sequences"]]

    def _budgeted(self) -> bool:
        """Whether the film has a length to be divided out."""
        return any(float(sequence.get("scene_seconds") or 0) > 0 for sequence in self.play["sequences"])

    def _stage_pass(self) -> None:
        """One walk through the screenplay."""
        for index, sequence in enumerate(self.play["sequences"]):
            self._cur_scene_index = index
            self._cur_beat_index = 0
            kind = sequence.get("type", "scene")
            if kind == "vista":
                self._cur_beat_do = "vista"
                self._shot_frames = self._frames_of(sequence, index)
                before = len(self.shots)
                self.vista(sequence)
                while len(self._scene_shots) <= index:
                    self._scene_shots.append(0)
                self._scene_shots[index] = len(self.shots) - before
            elif kind == "drive":
                self._cur_beat_do = "drive"
                self._shot_frames = self._frames_of(sequence, index)
                before = len(self.shots)
                self.drive(sequence)
                while len(self._scene_shots) <= index:
                    self._scene_shots.append(0)
                self._scene_shots[index] = len(self.shots) - before
            elif kind == "scene":
                self.place = Place(str(sequence["place"]))
                if sequence.get("time"):
                    self.place.time = str(sequence["time"])
                self._shot_frames = self._frames_of(sequence, index)
                before = len(self.shots)
                for beat_idx, beat in enumerate(sequence["beats"]):
                    self._cur_beat_index = beat_idx
                    verb = str(beat.get("do", ""))
                    self._cur_beat_do = str(beat.get("act") or verb)
                    handler = getattr(self, self.BEATS[verb]) if verb in self.BEATS else self.act
                    handler(beat)
                    if beat.get("offscreen"):
                        # A sound from outside the frame, part-way through the beat's last shot.
                        heard = beat["offscreen"]
                        last = self.shots[-1]
                        last.sound(round(last.frames * float(heard.get("at", 0.5))), str(heard["sound"]),
                                   float(heard.get("volume", 0.55)))
                while len(self._scene_shots) <= index:
                    self._scene_shots.append(0)
                self._scene_shots[index] = len(self.shots) - before
            else:
                raise ScreenplayError(f"unknown sequence type {kind!r}")



# ---------------------------------------------------------------- shots -> story spec -> stage

CALM_LONG = ("establish_wide", "standoff_dialogue", "dramatic_tableau")      # 3.5 to 8 s
CALM_ANY = ("front_approach", "over_shoulder_back")                         # any length
FIGHT = ("side_scroll_combat", "melee_clash")                               # 1 to 8 s
MOODS = {
    "establish": "establish_space", "vehicle": "vehicle_transition", "threat": "reveal_threat",
    "fight": "action_exchange", "closeup": "reaction_closeup", "road": "route_progress",
    "aftermath": "aftermath_payoff", "quiet": "tension_probe", "tense": "tension_probe",
}


def _label(shot: Shot, before: list[str]) -> str:
    """The compiler's shot type: a pacing label. Picked so its length rule holds and no label runs three times."""
    if shot.kind == "vista":
        return "iso_vista"
    if shot.kind == "drive":
        return shot.extra["shot_type"]
    if shot.kind == "closeup":
        return "closeup_plate"
    if shot.kind == "tableau":
        # A still picture: it names itself, and it is not swapped for another label.
        return "dramatic_tableau"
    if shot.kind == "fight" and 24 <= shot.frames <= SHOT_MAX:
        options = FIGHT
    elif 84 <= shot.frames <= SHOT_MAX:
        options = CALM_LONG + CALM_ANY
    else:
        options = CALM_ANY
    return next(option for option in options if not before or before[-1] != option)


def build_spec(director: Director) -> tuple[dict, list[Shot]]:
    """The story spec the compiler takes, one beat per staged shot."""
    play, shots = director.play, director.shots
    if not shots:
        raise ScreenplayError("the screenplay stages no shots")
    theme = _read(ROOT / "themes" / play["theme"] / "theme.json")
    beats, labels = [], []
    props: dict[str, dict] = {}
    for index, shot in enumerate(shots):
        label = _label(shot, labels)
        if labels[-2:] == [label, label]:
            raise ScreenplayError(f"shot {index}: three {label} shots in a row; put a different kind of beat between them")
        labels.append(label)
        beat = {"shot_type": label, "duration_s": shot.frames / FPS,
                "narrative_role": MOODS.get(shot.mood, "tension_probe"), "actors": [], "props": []}
        beat.update({key: value for key, value in shot.extra.items() if key not in {"shot_type", "lead"}})
        if shot.place is not None:
            beat["scene_id"] = shot.place.scene_id
            for role_id, timeline in shot.actors.items():
                first = timeline.tracks[0]
                beat["actors"].append({"id": role_id, "char_id": timeline.role.char_id, "x": first["from"][0],
                                       "y": first["from"][1], "facing": first["facing"], "action": "idle"})
            beat["props"] = shot.props
            for prop in shot.props:
                props[prop["id"]] = {"prop_id": prop["prop_id"]}
        if shot.crossings:
            # Two people who pass each other on purpose may swap sides. The shot has to say so,
            # or the picture checker reads the swap as a mistake and refuses the film.
            beat["crossings"] = [list(pair) for pair in shot.crossings]
        if shot.events:
            beat["events"] = sorted(shot.events, key=lambda event: event["offset"])
        if shot.sfx:
            beat["sfx"] = shot.sfx
        if "lead" in shot.extra:
            beat["lead"] = shot.extra["lead"]
        beats.append(beat)

    first, last = beats[0], beats[-1]
    # The opening card comes after the first moment of the film, not before it: a viewer
    # who is going to swipe away has to be given something to look at in the first quarter
    # of a second, and the picture is worth more than the card.
    first["card"] = {"kind": "title", "title": play["title"], "text": play.get("subtitle", ""),
                     "frames": 16, "at": 6}
    ending = play.get("end_card") or {}
    last["chapter_end"] = True
    last["card"] = {"kind": "title", "title": ending.get("title", play["title"]), "text": ending.get("text", "未完待续"),
                    "frames": 72}
    if ending.get("after_motion"):
        completed = max((event["offset"] + event["frames"] for event in last.get("events", [])
                         if event.get("op") == "prop_move"), default=0)
        start = min(shots[-1].frames - 1, completed)
        last["card"].update(at=start, frames=min(72, shots[-1].frames - start))
    if ending.get("delay_frames"):
        start = min(shots[-1].frames - 1, max(0, int(ending["delay_frames"])))
        last["card"].update(at=start, frames=min(72, shots[-1].frames - start))
    last["narrative_role"] = "aftermath_payoff"
    beats.append({
        "shot_type": "establish_wide", "duration_s": 3.5, "scene_id": theme["scenes"][0], "actors": [], "props": [],
        "is_credits": True, "narrative_role": "credits",
        "card": {"kind": "title", "title": "片尾署名 · Credits",
                 "text": "画面与角色: SoundBook 像素工坊自制\n像素字体: Fusion Pixel Font by TakWolf (OFL-1.1)", "frames": 76},
    })

    # Road shots: mileage, engine sound and dust come from the shared drive presets. The presets
    # replace a beat's events and sounds, so what the director put there is added back after.
    own = [(beat, beat.get("events", []), beat.get("sfx", [])) for beat in beats if "drive_tag" in beat]
    _attach_drives(beats)
    for beat, events, sounds in own:
        beat["events"] = sorted(beat.get("events", []) + events, key=lambda event: event["offset"])
        beat["sfx"] = [sound for sound in beat.get("sfx", []) if sound["file"] != "blinker_tick.wav"] + sounds
    cursor = 0
    for beat in beats:
        frames = max(24, round(float(beat["duration_s"]) * FPS))
        drive = beat.get("drive_fpv")
        if isinstance(drive, dict):
            drive["traffic"] = False            # an empty road; `lead` is the one vehicle a shot is about
            drive["lane_change"] = False        # so nothing to overtake: no weaving, no indicator
            drive["route_segments"] = []        # and the road's own landmarks, not the same three in every shot
            if beat["shot_type"] == "moto_fpv":
                drive["cockpit"] = True
            if drive.get("mode") == "car_fpv" and drive.get("vehicle_id") == "offroad_suv":
                drive["vehicle_id"] = "wasteland_suv"
                drive.pop("camera_height_m", None)
            lead = beat.pop("lead", None)
            if lead:
                sprite, lane_m, keys = lead
                drive["lead_car"] = {"sprite": sprite, "x_m": lane_m, "ahead_keyframes": [
                    {"frame": cursor + offset, "value": metres} for offset, metres in keys]}
        beat.pop("lead", None)
        cursor += frames
    spec = {"theme_id": play["theme"], "strict_director": False, "include_credits": False, "allow_cold_open": True,
            "cast": {role_id: {"char_id": role.char_id} for role_id, role in director.cast.items()},
            "props": props, "beats": beats}
    if play.get("asset_profile"):
        spec["asset_profile"] = play["asset_profile"]
    if play.get("bgm"):
        spec["bgm"] = play["bgm"]
    spec["bgm_volume"] = float(play.get("bgm_volume", 0.2))
    return spec, shots


def _prop_signature(props: list[dict]) -> list[tuple]:
    sig = []
    for prop in props:
        at = prop.get("at")
        sig.append((
            str(prop.get("id") or ""),
            str(prop.get("prop_id") or ""),
            str(prop.get("state") or "default"),
            str(prop.get("holder") or ""),
            bool(prop.get("pocket")),
            tuple(at) if isinstance(at, (list, tuple)) else None,
        ))
    sig.sort()
    return sig


def _is_mergeable_static_shot(shot: Shot) -> bool:
    """True when a shot is a static, non-pan calm standoff/dialogue shot without new key events."""
    if shot.kind != "calm" or shot.place is None or shot.camera is None:
        return False
    if shot.extra.get("is_credits") or shot.extra.get("chapter_end"):
        return False
    if shot.extra.get("closeup_plate") or shot.extra.get("fit_pan"):
        return False
    if shot.camera[0] == "pan":
        return False
    for ev in shot.events:
        if not (ev.get("op") == "effect" and ev.get("kind") == "blood_pool"):
            return False
    for timeline in shot.actors.values():
        if not timeline.tracks:
            return False
        for track in timeline.tracks:
            if track.get("from") != track.get("to"):
                return False
            if track.get("action") not in STATIC_SHOT_ACTIONS:
                return False
    return True


def _can_merge_shots(prev: Shot, curr: Shot) -> bool:
    if not (_is_mergeable_static_shot(prev) and _is_mergeable_static_shot(curr)):
        return False
    if prev.place.scene_id != curr.place.scene_id:
        return False
    if prev.frames + curr.frames > SHOT_MAX:
        return False
    cam_a = _camera(prev.camera, prev.place.ground, prev.portrait_x)["landscape"]
    cam_b = _camera(curr.camera, curr.place.ground, curr.portrait_x)["landscape"]
    if (
        cam_a.get("x") != cam_b.get("x")
        or cam_a.get("y") != cam_b.get("y")
        or cam_a.get("zoom") != cam_b.get("zoom")
        or "pan_from" in cam_a
        or "pan_from" in cam_b
    ):
        return False
    if set(prev.actors) != set(curr.actors):
        return False
    for role_id, tl_a in prev.actors.items():
        tl_b = curr.actors[role_id]
        if tl_a.holding != tl_b.holding:
            return False
        if tl_a.tracks[-1]["to"] != tl_b.tracks[0]["from"]:
            return False
    if _prop_signature(prev.props) != _prop_signature(curr.props):
        return False
    return True


def merge_static_shots(shots: list[Shot]) -> list[Shot]:
    """Merge adjacent static identical-camera calm shots whose combined length stays <= SHOT_MAX."""
    merged: list[Shot] = []
    for shot in shots:
        if not merged or not _can_merge_shots(merged[-1], shot):
            merged.append(shot)
            continue
        prev = merged[-1]
        offset = prev.frames
        for role_id, tl_a in prev.actors.items():
            tl_b = shot.actors[role_id]
            for track in tl_b.tracks:
                tl_a.tracks.append({
                    **track,
                    "start_frame": int(track["start_frame"]) + offset,
                    "end_frame": int(track["end_frame"]) + offset,
                })
            tl_a.cursor = offset + shot.frames
            tl_a.x, tl_a.y, tl_a.facing = tl_b.x, tl_b.y, tl_b.facing
        for ev in prev.events:
            if ev.get("op") == "effect" and ev.get("kind") == "blood_pool":
                ev["frames"] = max(int(ev.get("frames", 1)), offset + shot.frames - int(ev.get("offset", 0)))
        for sound in shot.sfx:
            moved = {**sound, "offset": int(sound["offset"]) + offset}
            if moved.get("end_offset") is not None:
                moved["end_offset"] = int(moved["end_offset"]) + offset
            prev.sfx.append(moved)
        # Merge captions with explicit shot_offset so each line stays aligned with its original shot slice.
        combined_lines: list[dict] = []
        cursor = LEAD
        prev_end = 0
        for line in prev.lines:
            l_off = int(line["shot_offset"]) if "shot_offset" in line else cursor
            frames = round(float(line.get("seconds", 1.0)) * FPS)
            combined_lines.append({**line, "shot_offset": l_off})
            prev_end = max(prev_end, l_off + frames + 4)
            cursor = l_off + frames + 5
        cursor = max(offset + LEAD, prev_end + 1)
        for line in shot.lines:
            l_off = max(cursor, offset + int(line["shot_offset"])) if "shot_offset" in line else cursor
            frames = round(float(line.get("seconds", 1.0)) * FPS)
            combined_lines.append({**line, "shot_offset": l_off})
            cursor = l_off + frames + 5
        prev.lines = combined_lines
        for pair in shot.crossings:
            if tuple(sorted(pair)) not in {tuple(sorted(p)) for p in prev.crossings}:
                prev.crossings.append(list(pair))
        prev.frames = offset + shot.frames
    return merged


def _pick_claim_event(events: list[dict], beat_do: str = "", *, allow_fallback: bool = True) -> str | None:
    beat_do = str(beat_do or "")
    for ev in events:
        if ev.get("op") == "prop_state" and ev.get("state") in {"enter_seq", "exit_seq", "door_open", "open"}:
            return str(ev["state"])
    for ev in events:
        if ev.get("op") in {"prop_take", "prop_place", "prop_move", "prop_give", "vehicle_mount", "vehicle_dismount"}:
            return str(ev["op"])
    if beat_do == "duel" and allow_fallback:
        return "duel"
    for ev in events:
        if ev.get("op") == "effect":
            kind = str(ev.get("kind") or "")
            if kind == "explosion":
                return "explosion"
            if kind == "muzzle_flash":
                return "shoot"
            if kind == "slash_arc":
                return "duel" if beat_do == "duel" else "strike"
    for ev in events:
        if ev.get("op") == "prop_state":
            return f"prop_state:{ev.get('state')}" if ev.get("state") else "prop_state"
    if not allow_fallback:
        return None
    if beat_do in {
        "duel", "shoot", "strike", "arrive", "leave", "enter", "walk",
        "closeup", "vista", "tableau", "pickup", "use", "kneel",
    }:
        return beat_do
    if beat_do.startswith("drive:"):
        return beat_do
    return None


def _build_caption_claims(compiled: dict, shot: Shot, line: dict, cap_start: int, cap_end: int) -> dict:
    """Mechanically derive structured claims for a caption from compiled beat/shot data."""
    scene_index = int(line.get("scene_index", shot.scene_index))
    beat_index = int(line.get("beat_index", shot.beat_index))
    shot_id = str(compiled.get("id") or "")
    speaker = line.get("speaker_id")

    cam = (compiled.get("camera") or {}).get("landscape") or {}
    is_fitted = bool(cam.get("fit")) or shot.kind in {"vista", "closeup", "drive", "tableau"}
    if not is_fitted and cam:
        zoom = max(1, int(cam.get("zoom", 1)))
        view_w = VIEW_W // zoom
        if cam.get("pan_from") and cam.get("pan_to"):
            cam_x0 = min(int(cam["pan_from"][0]), int(cam["pan_to"][0])) - 24
            cam_x1 = max(int(cam["pan_from"][0]), int(cam["pan_to"][0])) + view_w + 24
        else:
            cam_x0 = int(cam.get("x", 0)) - 24
            cam_x1 = int(cam.get("x", 0)) + view_w + 24
    else:
        cam_x0, cam_x1 = -10**9, 10**9

    visible: list[str] = []
    visible_actors: set[str] = set()
    # A tracking close-up promises its subjects throughout the caption. An
    # extra glimpsed at the edge before a pan is not a continuing subject.
    subjects = (compiled.get("coverage") or {}).get("subjects") if cam.get("zoom") == 2 else None
    for actor in compiled.get("actors") or []:
        aid = str(actor.get("id") or "")
        if not aid or (subjects and aid not in subjects):
            continue
        in_view = is_fitted or bool(subjects)
        for track in actor.get("tracks") or []:
            if int(track.get("end_frame", 0)) <= cap_start or int(track.get("start_frame", 0)) >= cap_end:
                continue
            fx, tx = float((track.get("from") or [0])[0]), float((track.get("to") or [0])[0])
            if max(fx, tx) >= cam_x0 and min(fx, tx) <= cam_x1:
                in_view = True
                break
        if in_view:
            visible.append(aid)
            visible_actors.add(aid)

    prop_state: dict[str, dict] = {}
    for prop in compiled.get("props") or []:
        pid = str(prop.get("id") or "")
        if not pid:
            continue
        at = list(prop["at"]) if isinstance(prop.get("at"), (list, tuple)) else None
        in_view_init = bool(at is not None and len(at) >= 1 and (is_fitted or cam_x0 <= float(at[0]) <= cam_x1))
        prop_state[pid] = {
            "holder": prop.get("holder"),
            "at": at,
            "seen_in_view": in_view_init,
        }
    events = list(compiled.get("events") or [])
    state_until = int(compiled.get("end_frame", cap_end)) if len(shot.lines) <= 1 else cap_end
    for ev in events:
        if int(ev.get("frame", 0)) > state_until:
            break
        op = ev.get("op")
        pid = str(ev.get("prop") or "")
        if pid not in prop_state:
            continue
        if op == "prop_take":
            prop_state[pid]["holder"] = ev.get("actor")
            prop_state[pid]["at"] = None
        elif op == "prop_give":
            prop_state[pid]["holder"] = ev.get("to")
            prop_state[pid]["at"] = None
        elif op == "prop_place":
            prop_state[pid]["holder"] = None
            if isinstance(ev.get("at"), (list, tuple)):
                new_at = list(ev["at"])
                prop_state[pid]["at"] = new_at
                if len(new_at) >= 1 and (is_fitted or cam_x0 <= float(new_at[0]) <= cam_x1):
                    prop_state[pid]["seen_in_view"] = True
        elif op == "prop_move":
            if isinstance(ev.get("to"), (list, tuple)):
                old_at = prop_state[pid].get("at")
                new_at = list(ev["to"])
                if old_at and len(old_at) >= 1 and len(new_at) >= 1:
                    lo_x, hi_x = min(float(old_at[0]), float(new_at[0])), max(float(old_at[0]), float(new_at[0]))
                    if is_fitted or (hi_x >= cam_x0 and lo_x <= cam_x1):
                        prop_state[pid]["seen_in_view"] = True
                prop_state[pid]["at"] = new_at
        elif op == "vehicle_mount":
            prop_state[pid]["holder"] = ev.get("actor")
            prop_state[pid]["at"] = None
        elif op == "vehicle_dismount":
            prop_state[pid]["holder"] = None
            if isinstance(ev.get("at"), (list, tuple)):
                new_at = list(ev["at"])
                prop_state[pid]["at"] = new_at
                if len(new_at) >= 1 and (is_fitted or cam_x0 <= float(new_at[0]) <= cam_x1):
                    prop_state[pid]["seen_in_view"] = True

    held: dict[str, str] = {}
    for pid, pinfo in prop_state.items():
        holder = pinfo.get("holder")
        at = pinfo.get("at")
        if holder:
            holder_id = str(holder)
            if holder_id in visible_actors and pid not in visible:
                visible.append(pid)
            prev_held = held.get(holder_id)
            is_auto_weapon = pid.startswith(f"{holder_id}_")
            if prev_held is None or (prev_held.startswith(f"{holder_id}_") and not is_auto_weapon):
                held[holder_id] = pid
        elif pinfo.get("seen_in_view") or (
            at is not None and len(at) >= 1 and (is_fitted or cam_x0 <= float(at[0]) <= cam_x1)
        ):
            if pid not in visible:
                visible.append(pid)

    window_events = [
        ev for ev in events
        if cap_start - LEAD <= int(ev.get("frame", 0)) <= cap_end + TAIL
    ]
    beat_do = str(line.get("beat_do") or shot.beat_do or "")
    event_name = _pick_claim_event(window_events, beat_do, allow_fallback=False)
    if event_name is None:
        event_name = _pick_claim_event(events, beat_do, allow_fallback=True)

    return {
        "scene_index": scene_index,
        "beat_index": beat_index,
        "shot_id": shot_id,
        "speaker": str(speaker) if speaker else None,
        "visible": visible,
        "held": held,
        "event": event_name,
    }


def _camera(kind: tuple, ground: int, portrait_x: int | None = None) -> dict:
    if kind[0] == "tight":
        y = kind[2] if len(kind) > 2 else ground - 82       # a third value is the top of the view (a sight is centred on its mark)
        return {"landscape": {"zoom": 2, "x": kind[1], "y": y}, "portrait": {"zoom": 2, "x": kind[1] + 35, "y": 150}}
    upright = kind[1] + 70 if portrait_x is None or kind[0] == "pan" else portrait_x
    y = kind[2] if kind[0] == "fixed" and len(kind) > 2 else CAMERA_Y
    camera = {"landscape": {"zoom": 1, "x": kind[1], "y": y}, "portrait": {"zoom": 1, "x": upright, "y": 0}}
    if kind[0] == "pan":
        camera["landscape"]["pan_from"] = [kind[1], CAMERA_Y]
        camera["landscape"]["pan_to"] = [kind[2], CAMERA_Y]
        camera["portrait"]["pan_from"] = [kind[1] + 70, 0]      # the upright frame travels the same way
        camera["portrait"]["pan_to"] = [kind[2] + 70, 0]
    return camera


def _carry_prop_flags(compiled: dict, shot: Shot) -> None:
    """story grammar keeps holder and at. Pocket, flight and one-shot bursts are stamped back
    onto the compiled prop so the player can draw them."""
    staged = {str(prop.get("id") or ""): prop for prop in shot.props}
    for item in compiled.get("props") or []:
        src = staged.get(str(item.get("id") or ""))
        if not src:
            continue
        for key in ("pocket", "airborne", "ephemeral", "show_at"):
            if key not in src:
                continue
            value = src[key]
            if value in (None, False, ""):
                continue
            item[key] = value


def finish_stage(stage_path: Path, shots: list[Shot], engine: str, play: dict | None = None) -> dict:
    """Put the staged tracks, cameras, captions, voices and the score into the compiled stage."""
    play = play or {}
    stage = _read(stage_path)
    stage["render_constraints"] = dict(DEFAULT_RENDER_CONSTRAINTS)
    captions, voices = [], []
    voice_dir = stage_path.parent / "voice"
    for compiled, shot in zip(stage["shots"], shots):
        if shot.kind in {"vista", "tableau"}:
            compiled["view_kind"] = shot.kind
        compiled["scene_index"] = int(shot.scene_index)
        compiled["beat_index"] = int(shot.beat_index)
        sequences = play.get("sequences", [])
        if 0 <= shot.scene_index < len(sequences) and not compiled.get("is_credits"):
            seq = sequences[shot.scene_index]
            if seq.get("atmosphere") in ("rain_neon", "cold_interior"):
                compiled["atmosphere"] = seq["atmosphere"]
                compiled["tension"] = shot.mood
        start = compiled["start_frame"]
        if compiled["end_frame"] - start != shot.frames:
            raise ScreenplayError(f"{compiled['id']}: compiled {compiled['end_frame'] - start} frames, staged {shot.frames}")
        listed = {actor["id"]: actor for actor in compiled["actors"]}
        for role_id, timeline in shot.actors.items():
            listed[role_id]["tracks"] = [{**track, "start_frame": start + track["start_frame"],
                                         "end_frame": start + track["end_frame"]} for track in timeline.tracks]
        if shot.camera is not None:
            cam_spec = shot.camera
            # Disallow zoom > 1 on normal calm landscape shots unless a closeup plate/hi-res asset is supplied.
            if (
                cam_spec[0] == "tight"
                and shot.kind == "calm"
                and not shot.extra.get("closeup_plate")
                and not shot.extra.get("hi_closeup")
            ):
                center_x = cam_spec[1] + VIEW_W // 4
                cam_spec = ("fixed", shot.place.camera_x(center_x))
            compiled["camera"] = _camera(cam_spec, shot.place.ground, shot.portrait_x)
            if "pan_to" in compiled["camera"]["landscape"] and shot.kind in {"calm", "fight"}:
                compiled["generated_pan"] = True
            if shot.kind in {"calm", "fight"}:
                direct_shot(compiled, play, (shot.place.width, shot.place.height), lines=shot.lines)
        if 0 <= shot.scene_index < len(sequences) and not compiled.get("is_credits"):
            beats = seq.get("beats", [])
            if 0 <= shot.beat_index < len(beats):
                beat = beats[shot.beat_index]
                states = beat.get("scene_state", {})
                compiled.setdefault("scene_state", {}).update(states)
                pulse = beat.get("pulse_state", {})
                target = pulse.get("target")
                if target in states and pulse.get("off"):
                    period = max(6, int(pulse.get("period", 24)) // 2) * 2
                    for offset in range(period // 2, shot.frames, period // 2):
                        state = pulse["off"] if offset % period else states[target]
                        compiled["events"].append({"frame": start + offset, "op": "scene_state",
                                                   "target": target, "state": state})
                    compiled["events"].sort(key=lambda event: event["frame"])
            wide = compiled.get("camera", {}).get("landscape", {})
            if "wide_y" in seq and wide.get("zoom") == 1 and shot.place:
                wide["y"] = max(0, min(int(seq["wide_y"]), shot.place.height - 180))
        # Two people who change sides in the picture have passed each other: one walked round the
        # other, or they closed and crossed. The picture checker reads a change of sides as a
        # mistake, so the shot has to say that the change is the story. The tracks here are the
        # ones the film is made of, so this is the only place where the answer is the real one.
        crossings = list(shot.crossings)
        for pair in pairs_who_swap_sides(list(compiled.get("actors") or []), compiled):
            if tuple(sorted(pair)) not in {tuple(sorted(c)) for c in crossings}:
                crossings.append(pair)
        if crossings:
            compiled["crossings"] = crossings
        _carry_prop_flags(compiled, shot)
        cursor = start + LEAD
        for line in shot.lines:
            frames = round(line["seconds"] * FPS)
            if "shot_offset" in line:
                cap_start = max(cursor, start + int(line["shot_offset"]))
            else:
                cap_start = cursor
            if captions and cap_start < captions[-1]["end_frame"]:
                cap_start = captions[-1]["end_frame"]
            cap_end = min(stage["total_frames"] - 1, cap_start + frames + 4)
            if cap_end <= cap_start:
                cap_end = min(stage["total_frames"], cap_start + 1)
            claims = _build_caption_claims(compiled, shot, line, cap_start, cap_end)
            captions.append({"start_frame": cap_start, "end_frame": cap_end,
                             "text": line["text"], "kind": line["kind"],
                             **({"speaker": line["speaker"]} if line.get("speaker") else {}),
                             "claims": claims})
            if line.get("file"):
                voice_dir.mkdir(exist_ok=True)
                name = f"line_{len(voices):03d}.wav"
                shutil.copyfile(line["file"], voice_dir / name)
                voices.append({"file": f"voice/{name}", "start_ms": round(cap_start * 1000 / FPS), "volume": 1.0,
                               "role": "speech"})
            cursor = cap_end + 1
    for compiled in stage["shots"]:
        compiled.setdefault("scene_index", -1)
        compiled.setdefault("beat_index", -1)
    stage["captions"] = captions
    stage["audio_tracks"] = stage["audio_tracks"] + voices
    from scene_interactions import compile_interactions
    compile_interactions(stage, play)
    from performance_gate import repair_stage, stage_foreground
    packed = stage_path.parent / stage["library"]
    from map_direction import apply_map_scale
    apply_map_scale(stage, packed)
    layout = stage_foreground(stage, packed)
    report = repair_stage(stage, play, packed)
    report["foreground"] = layout
    from environment_audio import add_environment_audio
    add_environment_audio(stage, stage_path.parent)
    stage["voice_engine"] = engine
    # The score: the world's recorded cues laid under the whole film by what each shot is, in
    # place of the theme's one short loop. A screenplay may name a set ("music"), turn it off
    # ("music": "none") or set how loud it is ("music_level").
    if str(play.get("music", "")) != "none":
        try:
            ffmpeg = find_ffmpeg()
        except Exception:       # no ffmpeg here (a dry run on a bare machine): the film keeps the loop
            ffmpeg = ""
        asked = [(compiled["start_frame"], compiled["end_frame"], music.cue_of(shot.kind, shot.mood),
                  shot.place.scene_id if shot.place is not None else "")
                 for compiled, shot in zip(stage["shots"], shots)]
        scored = music.write(stage_path.parent / "music.wav", str(play.get("theme", "")), asked,
                             [(cue["start_frame"], cue["end_frame"]) for cue in captions], stage["total_frames"],
                             ffmpeg, fps=FPS, level=float(play.get("music_level", 1.0)), named=play.get("music"))
        if scored:
            stage["audio_tracks"] = [track for track in stage["audio_tracks"] if "bgm_" not in str(track.get("file"))]
            for track in stage["audio_tracks"]:
                # An engine at full throttle was the whole sound of the road and louder than the
                # voice. Under a score it is turned down, so the music and the words carry.
                if any(name in str(track.get("file")) for name in ENGINE_LOOPS):
                    track["volume"] = round(float(track.get("volume", 1.0)) * ENGINE_UNDER_SCORE, 3)
            stage["audio_tracks"].append({"file": scored["file"], "start_ms": 0, "volume": 1.0, "role": "music"})
            (stage_path.parent / "music.json").write_text(
                json.dumps(scored["cues"], ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    stage["staging_warnings"] = _verify_held_prop_poses(stage, shots)
    validate_stage_v2(stage, stage_path.parent)
    stage_path.write_text(json.dumps(stage, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return stage


def needs(play: dict, role_id: str) -> set[str]:
    """The engine actions a screenplay asks of one member of its cast beyond standing, walking and
    fighting with what they carry. A character made for the story is filmed doing these and no
    others (asset_pipeline/make_character.py, `needs`): every action left out is a clip not paid for."""
    found: set[str] = set()
    for sequence in play.get("sequences") or []:
        if sequence.get("type", "scene") != "scene":
            continue
        for beat in sequence.get("beats") or []:
            verb, mine = str(beat.get("do", "")), beat.get("who") == role_id
            aside = (beat.get("meanwhile") or {}).get(role_id)
            doing = {str(aside)} if aside else set()
            if mine:
                doing |= {str(beat.get("then") or ""), str(beat.get("act") or ""), verb}
                if beat.get("line"):
                    found.add("talk")
                if beat.get("pace") == "run" or beat.get("mood") in {"urgent", "alarm"} or verb == "leave":
                    found.add("run")
            if doing & {"search", "pickup", "take", "use", "work", "refuel", "fix"}:
                found |= {"pickup_low", "use"}
            if "kneel" in doing:
                found |= {"kneel_down", "crouch_cover"}
            if doing & {"cover", "duck"}:
                found.add("crouch_cover")
            if verb == "shoot" and beat.get("at") == role_id:
                found |= {"crouch_cover", "run"}        # under fire he runs for cover and stays low
            if verb in {"strike", "duel"} and role_id in (beat.get("who"), beat.get("at"), beat.get("with")):
                found.add("dodge_back")
    return found


def _sheet_action_names(play: dict, role_id: str) -> set[str] | None:
    entry = (play.get("cast") or {}).get(role_id) or {}
    char_id = str(entry.get("char") or "")
    path = LIBRARY / "characters" / char_id / "character.json"
    if not char_id or not path.is_file():
        return None
    return set((_read(path).get("actions") or {}))


def _pose_name(sheet: set[str] | None, action: str, fallback: str = "idle") -> str:
    if sheet is None or action in sheet:
        return action
    if fallback in sheet:
        return fallback
    return "idle"


def _activity_actions(activity: str, sheet: set[str] | None) -> set[str]:
    activity = str(activity or "")
    if activity in {"look", "watch", "listen"}:
        return {_pose_name(sheet, "look_around")}
    if activity == "search":
        return {_pose_name(sheet, "look_around"), _pose_name(sheet, "pickup_low")}
    if activity in {"pickup", "take"}:
        return {_pose_name(sheet, "pickup_low"), _pose_name(sheet, "use")}
    if activity in {"use", "work", "refuel", "fix"}:
        return {_pose_name(sheet, "use")}
    if activity == "kneel":
        return {_pose_name(sheet, "kneel_down"), _pose_name(sheet, "crouch_cover")}
    if activity in {"cover", "duck"}:
        return {_pose_name(sheet, "crouch_cover")}
    if activity in {"talk", "say"}:
        return {_pose_name(sheet, "talk", "look_around")}
    return set()


def _grip_place(held: dict[str, dict], beat: dict) -> None:
    holder = beat.get("holder") or beat.get("in_hand")
    asset = str(beat.get("asset") or "")
    slot = str(beat.get("thing") or "")
    if not holder or not asset or not slot:
        return
    held[slot] = {
        "asset": asset,
        "holder": str(holder),
        "pocket": False,
        "grip": grip_class_of(asset),
    }


def _grip_pocket_utilities(held: dict[str, dict], role_id: str, *, keep: str = "") -> None:
    for slot, thing in held.items():
        if slot == keep or thing.get("holder") != role_id or thing.get("pocket"):
            continue
        if thing.get("asset") in UTILITY_PROPS:
            thing["pocket"] = True


def _grip_pocket_before(held: dict[str, dict], beat: dict) -> None:
    who = str(beat.get("who") or "")
    verb = str(beat.get("do") or "")
    activity = str(beat.get("act") or verb)
    token = beat.get("pocket", beat.get("stow"))
    if token is not None and who:
        if token is True or str(token).lower() in {"true", "1", "all"}:
            _grip_pocket_utilities(held, who)
        else:
            slot = str(token)
            thing = held.get(slot)
            if thing is not None and thing.get("holder") == who:
                thing["pocket"] = True
    if who and (verb == "draw_blade" or activity in {"draw", "draw_blade"}):
        _grip_pocket_utilities(held, who)


def _grip_pocket_after(held: dict[str, dict], beat: dict) -> None:
    who = str(beat.get("who") or "")
    verb = str(beat.get("do") or "")
    activity = str(beat.get("act") or verb)
    slot = str(beat.get("thing") or "")
    if who and (beat.get("state") or beat.get("leaves")) and (
        activity in {"use", "work", "refuel", "fix", "place"}
        or verb in {"use", "work", "refuel", "fix"}
    ):
        _grip_pocket_utilities(held, who, keep=slot)
    if verb in {"throw_prop", "cast_talisman"}:
        held.pop(slot, None)
    if beat.get("put_down"):
        held.pop(str(beat["put_down"]), None)


def _grip_gait(beat: dict, verb: str, sheet: set[str] | None) -> set[str]:
    wants_run = (
        beat.get("pace") == "run"
        or beat.get("mood") in {"urgent", "alarm", "fight"}
        or verb == "leave"
    )
    actions: set[str] = set()
    if wants_run and (sheet is None or "run" in sheet):
        actions.add("run")
    if not wants_run or sheet is None or "run" not in sheet:
        actions.add(_pose_name(sheet, "walk"))
    return actions


def _grip_needs_from_beats(play: dict, role_id: str) -> dict[str, set[str]]:
    """Estimate grip actions from the screenplay when the cast cannot be staged yet."""
    found: dict[str, set[str]] = {}
    sheet = _sheet_action_names(play, role_id)
    for sequence in play.get("sequences") or []:
        if not isinstance(sequence, dict) or str(sequence.get("type") or "scene") != "scene":
            continue
        present: set[str] = set()
        held: dict[str, dict] = {}
        for beat in sequence.get("beats") or []:
            if not isinstance(beat, dict):
                continue
            verb = str(beat.get("do") or "")
            activity = str(beat.get("act") or verb)
            if verb == "place":
                _grip_place(held, beat)
                continue
            who = str(beat.get("who") or "")
            if verb == "present":
                if who:
                    present.add(who)
                continue
            if verb in {"enter", "arrive"} and who:
                present.add(who)
            _grip_pocket_before(held, beat)
            actions: set[str] = set()
            if who == role_id:
                if verb == "say" or beat.get("line"):
                    actions.add(_pose_name(sheet, "talk", "look_around"))
                actions |= _activity_actions(activity, sheet)
                if verb in {"walk", "enter", "arrive", "leave"}:
                    actions |= _grip_gait(beat, verb, sheet)
                if verb in {"strike", "duel"} and (sheet is None or "dodge_back" in sheet):
                    actions.add("dodge_back")
            elif role_id in {beat.get("at"), beat.get("with")} and verb in {"strike", "duel"}:
                if sheet is not None and "dodge_back" not in sheet:
                    actions.add(_pose_name(sheet, "idle"))
                else:
                    actions.add("dodge_back")
            aside = (beat.get("meanwhile") or {}).get(role_id)
            if aside:
                actions |= _activity_actions(str(aside), sheet)
            if role_id in present and verb not in {"place", "present"}:
                actions.add(_pose_name(sheet, "idle"))
            if actions:
                for thing in held.values():
                    if thing.get("holder") != role_id or thing.get("pocket") or not thing.get("grip"):
                        continue
                    found.setdefault(f"grip_{thing['grip']}", set()).update(actions)
            _grip_pocket_after(held, beat)
            if verb == "leave" and who:
                present.discard(who)
    return {name: actions for name, actions in found.items() if actions}


def _try_build_grip_index(play: dict) -> dict[str, dict[str, set[str]]] | None:
    """Actions each role actually plays while a grip-class prop is in their hand.

    None when the cast cannot be staged (a character that is about to be made has no sheet).
    """
    cast = play.get("cast") or {}
    if not isinstance(cast, dict) or not cast:
        return None
    for entry in cast.values():
        if not isinstance(entry, dict):
            return None
        char_id = str(entry.get("char") or "")
        if not char_id or not (LIBRARY / "characters" / char_id / "character.json").is_file():
            return None
    try:
        snapshot = json.loads(json.dumps(play))
        director = Director(snapshot)
        for line in director.collect_lines():
            line.setdefault("seconds", 1.2)
        director.stage()
    except (ScreenplayError, KeyError, TypeError, ValueError):
        return None
    index: dict[str, dict[str, set[str]]] = {}
    for shot in director.shots:
        for role_id, timeline in shot.actors.items():
            actions = {str(track.get("action") or "") for track in timeline.tracks if track.get("action")}
            if not actions:
                continue
            for prop in shot.props:
                if str(prop.get("holder") or "") != role_id:
                    continue
                if prop.get("pocket") or prop.get("hidden") or prop.get("mounted") or prop.get("mount"):
                    continue
                grip = grip_class_of(str(prop.get("prop_id") or ""))
                if not grip:
                    continue
                index.setdefault(role_id, {}).setdefault(f"grip_{grip}", set()).update(actions)
    return index


def _grip_index(play: dict) -> dict[str, dict[str, set[str]]] | None:
    key = id(play)
    if key not in _GRIP_INDEX:
        _GRIP_INDEX[key] = _try_build_grip_index(play)
    return _GRIP_INDEX[key]


def grip_needs(play: dict, role_id: str) -> dict[str, set[str]]:
    """Grip variants one role has to be filmed with, and the actions each one covers.

    ``grip_chest`` / ``grip_forward`` collect the actions played while that person is holding
    a prop of that class (a phone against the chest, a flashlight pointed forward). The result
    is empty when they never hold such a prop. ``needs`` is unchanged: callers still get a
    set of extra actions, not grip poses.
    """
    index = _grip_index(play)
    if index is not None:
        return {name: set(actions) for name, actions in (index.get(role_id) or {}).items() if actions}
    return _grip_needs_from_beats(play, role_id)


def natural_weapon_needs(play: dict, role_id: str) -> set[str]:
    """Weapons this role uses that are part of the body (claws, or weapons.json ``natural``)."""
    entry = (play.get("cast") or {}).get(role_id) or {}
    weapons = [str(name) for name in (entry.get("weapons") or ([entry["weapon"]] if entry.get("weapon") else []))]
    found: set[str] = set()
    used = False
    for sequence in play.get("sequences") or []:
        if not isinstance(sequence, dict) or str(sequence.get("type") or "scene") != "scene":
            continue
        for beat in sequence.get("beats") or []:
            if not isinstance(beat, dict):
                continue
            holder = str(beat.get("holder") or beat.get("in_hand") or "")
            asset = str(beat.get("asset") or "")
            if holder == role_id and asset and weapon_is_natural(asset):
                found.add(asset)
            who = str(beat.get("who") or "")
            verb = str(beat.get("do") or "")
            activity = str(beat.get("act") or verb)
            involved = role_id in {who, beat.get("at"), beat.get("with")}
            if who == role_id and beat.get("armed"):
                used = True
            if involved and (
                verb in {"strike", "duel", "shoot"}
                or activity in {"draw", "draw_blade", "draw_gun", "aim", "guard", "ready"}
            ):
                used = True
    if used:
        for weapon in weapons:
            if weapon_is_natural(weapon):
                found.add(weapon)
    return found


def direct(play: dict, out_dir: Path, *, voice: str = "moss", only: tuple[int, int] | None = None,
           voiced: dict[str, Path] | None = None) -> tuple[Path, dict]:
    """Screenplay -> stage.json in out_dir. Returns (stage path, summary).

    `voiced` maps a line's text to a WAV that already exists (the render workflow synthesizes the
    manifest's lines before the stage is prepared); lines found there are not synthesized again.
    """
    out_dir = Path(out_dir).resolve()
    from scene_interactions import prepare_scenes
    play = prepare_scenes(play)
    director = Director(play)
    spoken = director.collect_lines()
    language = str(play.get("language", "zh"))
    ready = [line for line in spoken if (voiced or {}).get(line["text"].strip())]
    for line in ready:
        line["file"] = Path(voiced[line["text"].strip()])
        line["seconds"] = voice_lines.wav_seconds(line["file"])
    engine = voice_lines.speak([line for line in spoken if "file" not in line], language=language, engine=voice)
    if ready:
        engine = "manifest" if len(ready) == len(spoken) else f"manifest+{engine}"
    director.stage()
    if only:
        director.shots = director.shots[only[0]:only[1] + 1]
    spec, shots = build_spec(director)
    out_dir.mkdir(parents=True, exist_ok=True)
    stage_path = compile_story(spec, out_dir, mode="production")
    stage = finish_stage(stage_path, shots, engine, play)
    summary = {"shots": len(shots), "frames": stage["total_frames"], "seconds": round(stage["total_frames"] / FPS, 1),
               "lines": len(spoken), "voice": engine}
    return stage_path, summary


def _spoken(text: str) -> str:
    """A line reduced to what is said aloud: no spaces, no punctuation."""
    return "".join(ch for ch in text if ch.isalnum())


def voices_for_lines(lines: list[str], tracks: list[tuple[str, Path]], join_dir: Path) -> dict[str, Path]:
    """Match every screenplay line, in order, to the voices a manifest already holds.

    The control plane cleans each line for the audience and splits it into sentences before it
    is synthesized, so a line is matched on what is spoken (letters only) and may be made up of
    several tracks in a row; their WAVs are then joined into one.
    """
    spoken = [(_spoken(text), path) for text, path in tracks]
    voiced: dict[str, Path] = {}
    cursor = 0
    for line in lines:
        want = _spoken(line)
        if not want or line in voiced:
            continue
        for start in range(cursor, len(spoken)):
            joined, end = "", start
            while end < len(spoken) and len(joined) < len(want):
                joined += spoken[end][0]
                end += 1
            if joined == want:
                files = [path for _, path in spoken[start:end]]
                voiced[line] = files[0] if len(files) == 1 else voice_lines.join_wavs(
                    files, join_dir / f"line_{len(voiced):03d}.wav")
                cursor = end
                break
    return voiced


def stage_from_manifest(doc: dict, media_root: Path, stage_path: Path | None = None) -> dict:
    """The render workflow's entry: a manifest with pixel_stage_version 3 carries a screenplay.

    The stage, its library and its voices are written next to stage_path; the stage is returned.
    Lines the workflow has already synthesized (audio_tracks with a file) are used as they are.
    """
    play = doc.get("screenplay")
    if not isinstance(play, dict):
        raise ScreenplayError("a pixel_stage_version 3 manifest needs a screenplay")
    try:
        play = production_play(play, LIBRARY, packed=True)
    except ValueError as exc:
        raise ScreenplayError(str(exc)) from exc
    out_dir = Path(stage_path).resolve().parent if stage_path else Path(media_root) / "pixel_stage"
    tracks = []
    for track in doc.get("audio_tracks") or []:
        text = str(track.get("caption_text") or track.get("tts_text") or "").strip()
        if text and track.get("file"):
            path = Path(track["file"])
            path = path if path.is_absolute() else Path(media_root) / path
            if path.is_file():
                tracks.append((text, path))
    lines = [line["text"].strip() for line in Director(play).collect_lines()]
    voiced = voices_for_lines(lines, tracks, out_dir / "voice_joined")
    engine = str(doc.get("tts_engine") or "none").lower()
    path, _ = direct(play, out_dir, voice=engine if engine in {"moss", "edge"} else "none", voiced=voiced)
    return _read(path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("screenplay", type=Path)
    parser.add_argument("--out", type=Path, help="folder for the stage and the film (default output/screenplays/<name>)")
    parser.add_argument("--voice", choices=("moss", "edge", "none"), default="moss")
    parser.add_argument("--only", help="first-last shot index: stage and render only those shots")
    parser.add_argument("--no-render", action="store_true", help="stop after stage.json")
    parser.add_argument("--aspect", choices=("landscape", "portrait"), default="landscape")
    parser.add_argument("--render-mode", choices=("native_720p", "realism", "pixel"), default="pixel")
    parser.add_argument("--godot")
    parser.add_argument("--ffmpeg")
    args = parser.parse_args()
    play = _read(args.screenplay)
    out_dir = args.out or OUT / args.screenplay.stem
    only = None
    if args.only:
        first, _, last = args.only.partition("-")
        only = (int(first), int(last or first))
    stage_path, summary = direct(play, out_dir, voice=args.voice, only=only)
    summary["stage"] = str(stage_path)
    if not args.no_render:
        ffmpeg = args.ffmpeg or find_ffmpeg()
        video = out_dir / (args.screenplay.stem + ("" if args.aspect == "landscape" else "_portrait") + ".mp4")
        render(stage_path, video, args.aspect, args.godot or find_godot(), ffmpeg, out_dir / "render_qc.json",
               output_mode="production", shot_cache_dir=out_dir / "shot_cache", render_mode=args.render_mode)
        picture = audit_rendered_video(video, _read(stage_path), ffmpeg)
        summary.update(video=str(video), frames_ok=picture.get("frames_ok"), corrupt=picture.get("corrupt"),
                       black_frames=picture.get("black_frames") or [], audio=audio_report(ffmpeg, video))
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
