#!/usr/bin/env python3
"""Deterministic pixel characters for the godot_pixel library.

Each character is a 72×96 figure. An adult stands about 90 pixels tall with a
head about 32 pixels high. Hair, eyes (sclera, pupil, catchlight), mouth, and
clothes are painted as separate passes — the face is never a filled ellipse.
Front, right profile, and back are the same person. The ride pose sits astride:
hips drop, knees bend forward, hands reach handlebar height. Colors come only
from the ``character`` palette, alpha is 0 or 255, and the standing foot rests
on the bottom-center anchor ``(36, 95)``. Facing left is the player's mirror.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from pixelize import load_palette  # noqa: E402

CELL_W = 72
CELL_H = 96
FOOT_X = 36
FOOT_Y = 95
SHEET_COLS = 6
CREATED_AT = "2026-12-03T00:00:00Z"

AGES = ("child", "teen", "adult", "senior")
BUILDS = ("slim", "regular", "heavy")
SKINS = ("light", "tan", "dark")
HAIR_STYLES = ("short", "bob", "long", "ponytail", "bun", "spiky", "bald")
TOPS = ("tshirt", "shirt", "hoodie", "jacket", "suit", "coat", "sweater", "uniform", "dress", "vest")
BOTTOMS = ("pants", "jeans", "shorts", "skirt", "long_skirt")
ACCESSORIES = ("none", "glasses", "cap", "scarf", "backpack", "headphones", "mask", "helmet")
COLOR_NAMES = (
    "black", "white", "gray", "navy", "blue", "sky", "teal", "green", "olive",
    "yellow", "orange", "red", "pink", "purple", "brown", "beige", "silver", "blonde",
)
HAND_ACTIONS = ("reach", "use", "phone", "drink")
ACTION_ORDER = (
    "idle", "walk", "reach", "use", "react", "sit",
    "talk", "phone", "drink", "wave", "sad", "run", "ride",
)
VIEWS = ("front", "side", "back")
LONG_SLEEVES = {"shirt", "hoodie", "jacket", "suit", "coat", "sweater", "uniform"}
GENDER_ZH = {"m": "男", "f": "女"}
AGE_ZH = {"child": "儿童", "teen": "少年", "adult": "青年", "senior": "老年"}
TOP_ZH = {
    "tshirt": "体恤", "shirt": "衬衫", "hoodie": "连帽衫", "jacket": "夹克",
    "suit": "西装", "coat": "大衣", "sweater": "毛衣", "uniform": "制服",
    "dress": "连衣裙", "vest": "背心",
}

_YS, _XS = np.mgrid[0:CELL_H, 0:CELL_W]


def character_height(age: str, build: str) -> int:
    """Standing height in pixels, outline included. Feet stay on the same ground row."""
    if age == "child":
        return 68
    if age == "teen":
        return 80
    if age == "senior":
        return 90 if build == "heavy" else 88
    return {"slim": 88, "regular": 90, "heavy": 92}[build]


def _head_height(age: str) -> int:
    return {"child": 24, "teen": 28, "senior": 30}.get(age, 32)


def persona_char_id(persona: dict) -> str:
    """``p_`` plus the first 10 hex chars of SHA-1 over canonical JSON."""
    payload = json.dumps(persona, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "p_" + hashlib.sha1(payload.encode("utf-8")).hexdigest()[:10]


def _canonical_persona(persona: dict) -> tuple[str, dict]:
    payload = json.dumps(persona, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return payload, json.loads(payload)


def _choice(persona: dict, key: str, allowed: tuple[str, ...], default: str | None) -> str:
    if key not in persona or persona[key] in ("", None):
        if default is None:
            raise ValueError(f"persona missing {key}")
        return default
    value = str(persona[key]).strip().lower()
    if value not in allowed:
        raise ValueError(f"invalid {key}: {persona[key]!r}")
    return value


def _color_name(persona: dict, key: str, default: str) -> str:
    raw = persona.get(key, default)
    if raw in ("", None):
        raw = default
    text = str(raw).strip().lower()
    if len(text) == 7 and text[0] == "#" and all(ch in "0123456789abcdef" for ch in text[1:]):
        return text
    if text in COLOR_NAMES:
        return text
    raise ValueError(f"invalid {key}: {raw!r}")


@dataclass(frozen=True)
class Look:
    age: str
    gender: str
    build: str
    hair: str
    top: str
    bottom: str
    accessory: str
    height: int
    top_row: int
    head_h: int
    head_w: int
    eye_w: int
    eye_h: int
    eye_dy: int
    mouth_dy: int
    bridge: int
    outline: int
    pupil: int
    highlight: int
    blush: int
    lip: int
    sclera: int
    skin: tuple[int, int]
    hair_c: tuple[int, int]
    top_c: tuple[int, int]
    bot_c: tuple[int, int]
    shoe_c: tuple[int, int]
    under_c: tuple[int, int]
    tie_c: tuple[int, int]
    accent_c: tuple[int, int]
    head_cx: int
    neck0: int
    neck1: int
    torso0: int
    torso1: int
    shoulder_y: int
    near_hip: int
    far_hip: int
    near_shoulder: int
    far_shoulder: int
    leg0: int
    arm_r: int
    shoe_half: int
    neck_half: int


@dataclass
class Pose:
    near_shoe: tuple[int, int] = (42, 0)
    far_shoe: tuple[int, int] = (28, 0)
    near_hand: tuple[int, int] | None = None
    far_hand: tuple[int, int] | None = None
    arm_swing: int = 0
    eyes: str = "open"
    mouth: str = "closed"
    lean: int = 0
    sit: bool = False
    ride: bool = False
    shoulder_dy: int = 0


def _palette():
    return load_palette("character")


def _index_table(palette) -> dict[tuple[int, int, int], int]:
    return {color: index for index, color in enumerate(palette.colors)}


def _role_index(palette, table: dict, name: str) -> int:
    rgb = palette.role(name)[:3]
    if rgb not in table:
        raise ValueError(f"role {name} is not in the character palette")
    return table[rgb]


def _pair_containing(palette, table: dict, rgb: tuple[int, int, int]) -> tuple[int, int]:
    for values in palette.ramps.values():
        if rgb in values and len(values) >= 2:
            return table[values[0]], table[values[1]]
    index = table.get(rgb)
    if index is None:
        index = table[palette.nearest(rgb)]
    return index, index


def _color_pair(palette, table: dict, name: str) -> tuple[int, int]:
    if name.startswith("#"):
        return _pair_containing(palette, table, palette.nearest(name))
    light, dark = palette.ramps[name]
    return table[light], table[dark]


def _accent_name(name: str) -> str:
    if name.startswith("#") or name in {"red", "orange", "pink", "yellow"}:
        return "navy"
    if name in {"navy", "blue", "black", "purple", "brown"}:
        return "red"
    return "navy"


def _under_name(name: str) -> str:
    if name in {"white", "beige", "yellow", "silver"}:
        return "sky"
    return "white"


def _tie_name(name: str) -> str:
    if name in {"red", "orange", "pink", "purple"}:
        return "navy"
    return "red"


def _eye_metrics(age: str, head_w: int) -> tuple[int, int, int, int, int]:
    """Eye box, vertical offsets from the crown, and the gap between the eyes."""
    if age == "child":
        eye_w, eye_h, eye_dy, mouth_dy = 5, 4, 8, 16
    elif age == "teen":
        eye_w, eye_h, eye_dy, mouth_dy = 6, 4, 9, 19
    elif age == "senior":
        eye_w, eye_h, eye_dy, mouth_dy = 6, 5, 10, 20
    else:
        eye_w, eye_h, eye_dy, mouth_dy = 6, 5, 11, 22
    bridge = 3 if head_w <= 24 else 4
    return eye_w, eye_h, eye_dy, mouth_dy, bridge


def build_look(persona: dict, palette=None) -> Look:
    palette = palette or _palette()
    table = _index_table(palette)
    age = _choice(persona, "age", AGES, None)
    gender = _choice(persona, "gender", ("m", "f"), None)
    build = _choice(persona, "build", BUILDS, "regular")
    skin = _choice(persona, "skin", SKINS, "light")
    hair = _choice(persona, "hair_style", HAIR_STYLES, "short")
    top = _choice(persona, "top", TOPS, "shirt")
    bottom = _choice(persona, "bottom", BOTTOMS, "pants")
    accessory = _choice(persona, "accessory", ACCESSORIES, "none")
    hair_color = _color_name(persona, "hair_color", "black")
    top_color = _color_name(persona, "top_color", "blue")
    bottom_color = _color_name(persona, "bottom_color", "navy")
    shoes_color = _color_name(persona, "shoes_color", "black")

    height = character_height(age, build)
    top_row = FOOT_Y - height + 1
    head_h = _head_height(age)
    neck_h = 3 if age in {"child", "teen"} else 4
    rest = height - head_h - neck_h
    torso_h = max(12, rest * 2 // 5)
    head_w = {"child": 22, "teen": 26, "senior": 28}.get(age, 28)
    if build == "heavy" and age != "child":
        head_w += 2
    if build == "slim" and age != "child":
        head_w -= 2
    eye_w, eye_h, eye_dy, mouth_dy, bridge = _eye_metrics(age, head_w)

    neck0 = top_row + head_h
    neck1 = neck0 + neck_h - 1
    torso0 = neck1 + 1
    torso1 = torso0 + torso_h - 1
    half = {"slim": 12, "regular": 15, "heavy": 19}[build]
    if gender == "m" and age != "child":
        half += 2
    if age == "teen":
        half = max(10, half - 1)
    if age == "child":
        half = max(10, half - 3)
    hip = half - 1 if gender == "m" or age == "child" else half + 1
    head_cx = FOOT_X
    return Look(
        age=age, gender=gender, build=build, hair=hair, top=top, bottom=bottom,
        accessory=accessory, height=height, top_row=top_row, head_h=head_h, head_w=head_w,
        eye_w=eye_w, eye_h=eye_h, eye_dy=eye_dy, mouth_dy=mouth_dy, bridge=bridge,
        outline=_role_index(palette, table, "outline"),
        pupil=_role_index(palette, table, "pupil"),
        highlight=_role_index(palette, table, "highlight"),
        blush=_role_index(palette, table, "blush"),
        lip=_role_index(palette, table, "lip"),
        sclera=_role_index(palette, table, "sclera"),
        skin=_color_pair(palette, table, f"skin_{skin}"),
        hair_c=_color_pair(palette, table, hair_color),
        top_c=_color_pair(palette, table, top_color),
        bot_c=_color_pair(palette, table, bottom_color),
        shoe_c=_color_pair(palette, table, shoes_color),
        under_c=_color_pair(palette, table, _under_name(top_color)),
        tie_c=_color_pair(palette, table, _tie_name(top_color)),
        accent_c=_color_pair(palette, table, _accent_name(top_color)),
        head_cx=head_cx, neck0=neck0, neck1=neck1, torso0=torso0, torso1=torso1,
        shoulder_y=torso0 + 1, near_hip=head_cx + hip, far_hip=head_cx - hip,
        near_shoulder=head_cx + half, far_shoulder=head_cx - half, leg0=torso1 + 1,
        arm_r=2 if age == "child" or build == "slim" else 3,
        shoe_half=3 if age == "child" else 4,
        neck_half=max(3, head_w // 7),
    )


def _disk(cx: float, cy: float, radius: float) -> np.ndarray:
    return (_XS - cx) ** 2 + (_YS - cy) ** 2 <= radius * radius + 0.25


def _rect(x0: int, y0: int, x1: int, y1: int) -> np.ndarray:
    if x1 < x0 or y1 < y0:
        return np.zeros((CELL_H, CELL_W), dtype=bool)
    return (_XS >= x0) & (_XS <= x1) & (_YS >= y0) & (_YS <= y1)


def _segment(x0: float, y0: float, x1: float, y1: float, radius: float) -> np.ndarray:
    vx, vy = float(x1 - x0), float(y1 - y0)
    length2 = vx * vx + vy * vy
    if length2 < 1e-6:
        return _disk(x0, y0, radius)
    tee = np.clip(((_XS - x0) * vx + (_YS - y0) * vy) / length2, 0.0, 1.0)
    px = x0 + tee * vx
    py = y0 + tee * vy
    return (_XS - px) ** 2 + (_YS - py) ** 2 <= radius * radius + 0.35


def _trapezoid(y0: int, y1: int, x0l: int, x0r: int, x1l: int, x1r: int) -> np.ndarray:
    mask = np.zeros((CELL_H, CELL_W), dtype=bool)
    if y1 < y0:
        return mask
    span = max(1, y1 - y0)
    for y in range(max(0, y0), min(CELL_H, y1 + 1)):
        blend = (y - y0) / span
        left = int(round(x0l + (x1l - x0l) * blend))
        right = int(round(x0r + (x1r - x0r) * blend))
        if right < left:
            left, right = right, left
        mask[y, max(0, left):min(CELL_W, right + 1)] = True
    return mask


def _rounded_head(cx: int, top: int, width: int, height: int) -> np.ndarray:
    """Crown and chin taper by cutting corners. This is not an ellipse over the face."""
    mask = np.zeros((CELL_H, CELL_W), dtype=bool)
    left = cx - width // 2
    right = left + width - 1
    last = max(1, height - 1)
    for i in range(height):
        y = top + i
        if y < 0 or y >= CELL_H:
            continue
        taper = 0
        if i < 4:
            taper = 4 - i
        elif i > height - 5:
            taper = i - (height - 5)
        taper = min(taper, max(0, (right - left) // 2 - 1))
        a = left + taper
        b = right - taper
        if a <= b:
            mask[y, max(0, a):min(CELL_W, b + 1)] = True
    del last
    return mask


def _stamp(grid: np.ndarray, mask: np.ndarray, light: int, dark: int, cx: float, cy: float, far: bool = False) -> None:
    if far:
        grid[mask] = dark
        return
    lit = mask & ((_XS - cx) + (cy - _YS) >= 0)
    grid[lit] = light
    grid[mask & ~lit] = dark


def _put(grid: np.ndarray, x: int, y: int, color: int) -> None:
    if 0 <= x < CELL_W and 0 <= y < CELL_H:
        grid[y, x] = color


def _paint_mask(grid: np.ndarray, mask: np.ndarray, color: int) -> None:
    grid[mask] = color


def _edge_mask(opaque: np.ndarray) -> np.ndarray:
    padded = np.pad(opaque, 1, constant_values=False)
    edge = np.zeros_like(opaque)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dx == 0 and dy == 0:
                continue
            neighbor = padded[1 + dy:1 + dy + CELL_H, 1 + dx:1 + dx + CELL_W]
            edge |= ~neighbor
    return opaque & edge


def _clamp_hand(x: int, y: int, top: int) -> tuple[int, int]:
    return max(3, min(CELL_W - 4, int(x))), max(int(top) + 2, min(FOOT_Y - 6, int(y)))


def _body_drop(look: Look, pose: Pose) -> int:
    room = FOOT_Y - look.torso1
    if pose.ride:
        return max(10, min(room - 10, int(round(room * 0.48))))
    if pose.sit:
        return max(8, min(room - 12, int(round(room * 0.40))))
    return 0


def _points(look: Look, pose: Pose) -> dict:
    drop = _body_drop(look, pose)
    lean = pose.lean
    cx = look.head_cx + lean
    head_top = look.top_row + drop
    return {
        "drop": drop,
        "cx": cx,
        "head_top": head_top,
        "head_bot": head_top + look.head_h - 1,
        "neck0": look.neck0 + drop,
        "neck1": look.neck1 + drop,
        "torso0": look.torso0 + drop + pose.shoulder_dy,
        "torso1": look.torso1 + drop,
        "shoulder_y": look.shoulder_y + drop + pose.shoulder_dy,
        "hip_y": look.torso1 + drop,
        "eye_y": head_top + look.eye_dy,
        "mouth_y": head_top + look.mouth_dy,
        "far_shoulder": look.far_shoulder + lean,
        "near_shoulder": look.near_shoulder + lean,
        "far_hip": look.far_hip + lean,
        "near_hip": look.near_hip + lean,
        "head_left": cx - look.head_w // 2,
        "head_right": cx - look.head_w // 2 + look.head_w - 1,
    }


def _cover_anchor(cx: int, half: int) -> int:
    if cx - half > FOOT_X:
        return FOOT_X + half
    if cx + half < FOOT_X:
        return FOOT_X - half
    return cx


def _resolve_shoes(look: Look, pose: Pose) -> tuple[tuple[int, int], tuple[int, int]]:
    near_x, near_lift = int(pose.near_shoe[0]), int(pose.near_shoe[1])
    far_x, far_lift = int(pose.far_shoe[0]), int(pose.far_shoe[1])
    if near_lift > 0 and far_lift > 0:
        near_lift = 0
    half = look.shoe_half
    if near_lift == 0:
        near_x = _cover_anchor(near_x, half)
    else:
        far_x = _cover_anchor(far_x, half)
    return (near_x, near_lift), (far_x, far_lift)


def _hands(look: Look, pose: Pose, pts: dict) -> tuple[tuple[int, int], tuple[int, int]]:
    if pose.near_hand is not None:
        near = _clamp_hand(pose.near_hand[0], pose.near_hand[1], look.top_row)
    else:
        near = _clamp_hand(pts["near_shoulder"] - pose.arm_swing, pts["hip_y"] - 2, look.top_row)
    if pose.far_hand is not None:
        far = _clamp_hand(pose.far_hand[0], pose.far_hand[1], look.top_row)
    else:
        far = _clamp_hand(pts["far_shoulder"] - 1 + pose.arm_swing, pts["hip_y"] - 1, look.top_row)
    return near, far


def _draw_limb(grid, x0, y0, x1, y1, radius, colors, far: bool) -> None:
    mask = _segment(x0, y0, x1, y1, radius)
    _stamp(grid, mask, colors[0], colors[1], (x0 + x1) / 2, (y0 + y1) / 2, far)


def _draw_arm(grid, look: Look, shoulder, hand, far: bool) -> None:
    sx, sy = shoulder
    hx, hy = hand
    cloth = look.under_c if look.top == "vest" else look.top_c
    short = look.top not in LONG_SLEEVES or look.top == "vest"
    if short:
        knot = (sx + (hx - sx) // 3, sy + (hy - sy) // 3)
        _draw_limb(grid, sx, sy, knot[0], knot[1], look.arm_r, cloth, far)
        _draw_limb(grid, knot[0], knot[1], hx, hy, look.arm_r, look.skin, far)
    else:
        elbow = ((sx + hx) // 2 + (-1 if far else 1), (sy + hy) // 2 + (1 if hy > sy else -1))
        _draw_limb(grid, sx, sy, elbow[0], elbow[1], look.arm_r, cloth, far)
        _draw_limb(grid, elbow[0], elbow[1], hx, hy, look.arm_r, cloth, far)
    hand_r = max(2, look.arm_r - 0)
    _stamp(grid, _disk(hx, hy, hand_r), look.skin[0], look.skin[1], hx, hy, far)


def _draw_boot(grid, look: Look, cx: int, lift: int, far: bool) -> None:
    bottom = FOOT_Y - int(lift)
    top = bottom - 4
    half = look.shoe_half
    mask = _rect(cx - half, top, cx + half, bottom)
    _stamp(grid, mask, look.shoe_c[0], look.shoe_c[1], cx, top, far)
    sole = mask & (_YS >= bottom - 1)
    grid[sole] = look.shoe_c[1]


def _draw_stand_legs(grid, look: Look, pts: dict, pose: Pose) -> None:
    near, far = _resolve_shoes(look, pose)
    dress = look.top == "dress"
    shorts = look.bottom == "shorts" and not dress
    pants = look.bottom in {"pants", "jeans"} and not dress
    for is_far, shoe in ((True, far), (False, near)):
        shoe_x, lift = shoe
        ankle = FOOT_Y - lift - 4
        column = _rect(shoe_x - 3, pts["torso1"], shoe_x + 3, ankle)
        if pants:
            _stamp(grid, column, look.bot_c[0], look.bot_c[1], shoe_x, pts["hip_y"], is_far)
        elif shorts:
            cut = pts["hip_y"] + max(6, (ankle - pts["hip_y"]) // 3)
            _stamp(grid, column & (_YS <= cut), look.bot_c[0], look.bot_c[1], shoe_x, pts["hip_y"], is_far)
            _stamp(grid, column & (_YS > cut), look.skin[0], look.skin[1], shoe_x, pts["hip_y"], is_far)
        else:
            _stamp(grid, column, look.skin[0], look.skin[1], shoe_x, pts["hip_y"], is_far)
        _draw_boot(grid, look, shoe_x, lift, is_far)
    if look.bottom == "jeans" and pants:
        seam_x = near[0] + 1
        y0 = min(pts["torso1"] + 2, FOOT_Y - 8)
        y1 = FOOT_Y - 8
        for y in range(y0, y1):
            _put(grid, seam_x, y, look.bot_c[0])


def _draw_front_bent_legs(grid, look: Look, pts: dict, *, ride: bool) -> None:
    """Chair sit or motorcycle straddle. Knees leave the hip line; boots stay on the ground."""
    hip_y = pts["hip_y"]
    knee_y = hip_y + (5 if ride else 2)
    spread = 10 if ride else 8
    far_knee = (pts["far_hip"] - spread, knee_y)
    near_knee = (pts["near_hip"] + spread, knee_y)
    far_foot = FOOT_X - (12 if ride else 10)
    near_foot = _cover_anchor(FOOT_X + (4 if ride else 2), look.shoe_half)
    cloth = look.bot_c if look.bottom in {"pants", "jeans", "shorts"} and look.top != "dress" else look.skin
    skin_shin = look.bottom == "shorts" and look.top != "dress"
    for is_far, hip_x, knee, foot_x in (
        (True, pts["far_hip"], far_knee, far_foot),
        (False, pts["near_hip"], near_knee, near_foot),
    ):
        _draw_limb(grid, hip_x, hip_y, knee[0], knee[1], look.arm_r, cloth, is_far)
        shin = look.skin if skin_shin else cloth
        _draw_limb(grid, knee[0], knee[1], foot_x, FOOT_Y - 4, max(2, look.arm_r - 1), shin, is_far)
        _draw_boot(grid, look, foot_x, 0, is_far)


def _draw_overclothes(grid, look: Look, pts: dict, pose: Pose) -> None:
    dress = look.top == "dress"
    skirt = dress or look.bottom in {"skirt", "long_skirt"}
    if not skirt and look.top != "coat":
        return
    if skirt:
        long = look.bottom == "long_skirt" or (dress and look.bottom != "skirt")
        hem = FOOT_Y - 8 if long else pts["hip_y"] + max(8, (FOOT_Y - pts["hip_y"]) // 3)
        if pose.ride:
            hem = min(hem, pts["hip_y"] + 4)
        elif pose.sit:
            hem = min(hem, pts["hip_y"] + 8)
        hem = min(hem, FOOT_Y - 6)
        color = look.top_c if dress else look.bot_c
        flare = 4 if not long else 3
        if pose.ride or pose.sit:
            flare = 6
        mask = _trapezoid(
            pts["hip_y"], hem,
            pts["far_hip"] - 1, pts["near_hip"] + 1,
            pts["far_hip"] - flare, pts["near_hip"] + flare,
        )
        _stamp(grid, mask, color[0], color[1], pts["cx"], pts["hip_y"])
    if look.top == "coat":
        hem = pts["torso1"] + 1 + max(6, (FOOT_Y - pts["torso1"]) // 3)
        if pose.ride or pose.sit:
            hem = min(hem, pts["hip_y"] + 6)
        mask = _trapezoid(
            pts["torso1"] - 1, hem,
            pts["far_shoulder"], pts["near_shoulder"],
            pts["far_hip"] - 3, pts["near_hip"] + 3,
        )
        _stamp(grid, mask, look.top_c[0], look.top_c[1], pts["cx"], pts["torso1"])


def _draw_torso(grid, look: Look, pts: dict, *, back: bool) -> None:
    cx = pts["cx"]
    cloth = look.under_c if look.top == "vest" else look.top_c
    mask = _trapezoid(
        pts["torso0"], pts["torso1"],
        pts["far_shoulder"], pts["near_shoulder"],
        pts["far_hip"] - 1, pts["near_hip"] + 1,
    )
    _stamp(grid, mask, cloth[0], cloth[1], cx, pts["torso0"])
    cut = pts["far_shoulder"] + 2
    grid[mask & (_XS <= cut)] = cloth[1]
    if look.top == "vest":
        panel = _trapezoid(
            pts["torso0"] + 1, pts["torso1"],
            pts["far_shoulder"] + 3, pts["near_shoulder"] - 3,
            pts["far_hip"] + 1, pts["near_hip"] - 1,
        )
        _stamp(grid, panel, look.top_c[0], look.top_c[1], cx, pts["torso0"])
        mask = panel
        cloth = look.top_c
    hem = pts["torso1"]
    if 0 <= hem < CELL_H:
        grid[hem, mask[hem]] = cloth[1]
    if back:
        return
    if look.top in {"shirt", "suit", "jacket", "coat", "uniform"}:
        collar = look.under_c if look.top in {"suit", "jacket", "coat"} else look.top_c
        for side, color in ((-look.neck_half - 1, collar[1]), (look.neck_half + 1, collar[0])):
            _put(grid, cx + side, pts["neck1"], color)
            _put(grid, cx + side, pts["neck0"], color)
    if look.top == "suit":
        for y in range(pts["neck1"], min(CELL_H, pts["torso0"] + max(6, (pts["torso1"] - pts["torso0"]) // 2))):
            _put(grid, cx, y, look.tie_c[0] if (y - pts["neck1"]) % 3 else look.tie_c[1])
            _put(grid, cx + 1, y, look.tie_c[1])
    if look.top in {"shirt", "uniform", "jacket"}:
        for y in range(pts["torso0"] + 3, pts["torso1"], 4):
            _put(grid, cx + 2, y, cloth[1])
    if look.top == "hoodie":
        pocket_y = pts["torso0"] + max(4, (pts["torso1"] - pts["torso0"]) // 2)
        grid[pocket_y, cx - 4:cx + 5] = look.top_c[1]
        if pocket_y + 1 < CELL_H:
            grid[pocket_y + 1, cx - 4:cx + 5] = look.top_c[1]
    if look.top == "sweater":
        band = _rect(pts["far_hip"], pts["torso1"] - 2, pts["near_hip"], pts["torso1"])
        grid[band] = look.top_c[1]
    if look.top in {"jacket", "coat"}:
        for y in range(pts["torso0"] + 2, pts["torso1"]):
            _put(grid, cx, y, look.under_c[0] if y % 2 == 0 else look.under_c[1])


def _draw_neck(grid, look: Look, pts: dict) -> None:
    cx = pts["cx"]
    half = look.neck_half
    mask = _rect(cx - half, pts["neck0"], cx + half, pts["neck1"])
    _stamp(grid, mask, look.skin[0], look.skin[1], cx - 8, pts["neck0"])


def _eye_origins(look: Look, pts: dict) -> tuple[tuple[int, int], tuple[int, int]]:
    cx = pts["cx"]
    ey = pts["eye_y"]
    left = cx - look.bridge - look.eye_w
    right = cx + look.bridge
    return (left, ey), (right, ey)


def _paint_eye(grid, look: Look, x: int, y: int, pose: Pose) -> None:
    """Sclera, pupil, and catchlight as three separate colors. Blink is a lid line."""
    w, h = look.eye_w, look.eye_h
    if pose.eyes == "blink":
        for i in range(w):
            _put(grid, x + i, y + h // 2, look.pupil)
        return
    for iy in range(h):
        for ix in range(w):
            _put(grid, x + ix, y + iy, look.sclera)
    for ix in range(w):
        _put(grid, x + ix, y, look.outline)
    for iy in range(y + 2, y + h - 1):
        for ix in range(x + 1, x + w - 2):
            _put(grid, ix, iy, look.pupil)
    # Two catchlight pixels so the eye still reads after the 1px outline pass.
    _put(grid, x + 1, y + 1, look.highlight)
    _put(grid, x + 2, min(y + 1, y + h - 2), look.highlight)


def _draw_brows(grid, look: Look, pts: dict, pose: Pose) -> None:
    color = look.hair_c[1] if look.hair != "bald" else look.skin[1]
    for ex, ey in _eye_origins(look, pts):
        brow = ey - 2
        if pose.eyes == "wide":
            brow -= 1
        for i in range(look.eye_w):
            drop = 0
            if pose.eyes == "sad":
                drop = 1 if i < look.eye_w // 2 else 0
            _put(grid, ex + i, brow + drop, color)


def _draw_nose_front(grid, look: Look, pts: dict) -> None:
    cx = pts["cx"]
    y = pts["eye_y"] + look.eye_h + 1
    for dy in range(max(2, pts["mouth_y"] - y - 1)):
        _put(grid, cx, y + dy, look.skin[1])
        _put(grid, cx + 1, y + dy, look.skin[1])


def _draw_mouth(grid, look: Look, pts: dict, pose: Pose, *, x: int | None = None) -> None:
    cx = pts["cx"] if x is None else x
    my = pts["mouth_y"]
    if pose.mouth == "open":
        for px in range(cx - 2, cx + 3):
            _put(grid, px, my, look.lip)
            _put(grid, px, my + 1, look.pupil)
        return
    if pose.mouth == "sad":
        _put(grid, cx - 2, my + 1, look.lip)
        _put(grid, cx - 1, my, look.lip)
        _put(grid, cx, my, look.lip)
        _put(grid, cx + 1, my, look.lip)
        _put(grid, cx + 2, my + 1, look.lip)
        return
    for px in range(cx - 2, cx + 3):
        _put(grid, px, my, look.lip)
    for px in range(cx - 1, cx + 2):
        _put(grid, px, my + 1, look.skin[1])


def _draw_face(grid, look: Look, pts: dict, pose: Pose) -> None:
    _draw_brows(grid, look, pts, pose)
    _draw_nose_front(grid, look, pts)
    _draw_mouth(grid, look, pts, pose)
    for ex, ey in _eye_origins(look, pts):
        _put(grid, ex + 1, ey + look.eye_h, look.blush)
        _put(grid, ex + look.eye_w - 2, ey + look.eye_h, look.blush)
    _paint_eyes(grid, look, pts, pose)


def _paint_eyes(grid, look: Look, pts: dict, pose: Pose) -> None:
    for ex, ey in _eye_origins(look, pts):
        _paint_eye(grid, look, ex, ey, pose)


def _side_hair_rows(look: Look, pts: dict) -> int:
    top = pts["head_top"]
    if look.hair == "bald":
        return top
    if look.hair == "bob":
        return pts["head_bot"] - 1
    if look.hair in {"short", "spiky"}:
        return top + max(8, look.head_h - 12)
    if look.hair == "bun":
        return top + max(8, look.head_h - 10)
    if look.hair == "ponytail":
        return top + max(8, look.head_h - 8)
    return min(pts["hip_y"] + 16, FOOT_Y - 12)


def _draw_hair_front(grid, look: Look, pts: dict) -> None:
    if look.hair == "bald":
        _put(grid, pts["cx"] - 2, pts["head_top"] + 4, look.highlight)
        return
    top = pts["head_top"]
    left, right = pts["head_left"], pts["head_right"]
    bangs_end = top + look.eye_dy - 4
    mask = _rounded_head(pts["cx"], top, look.head_w, look.head_h)
    mask &= _rect(0, top, CELL_W - 1, bangs_end)
    side_end = _side_hair_rows(look, pts)
    lock = 3
    if side_end > bangs_end:
        mask |= _rect(left, top + 2, left + lock - 1, side_end)
        mask |= _rect(right - lock + 1, top + 2, right, side_end)
    for ex, ey in _eye_origins(look, pts):
        mask &= ~_rect(ex - 1, ey - 1, ex + look.eye_w, ey + look.eye_h)
    if look.hair == "long":
        y1 = min(pts["hip_y"] + 16, FOOT_Y - 12)
        for side in (-1, 1):
            x = pts["cx"] + side * (look.head_w // 2 + 1)
            mask |= _rect(x - 1, top + look.head_h // 2, x + 1, y1)
    elif look.hair == "ponytail":
        x = right + 1
        y1 = min(pts["torso0"] + 8, FOOT_Y - 16)
        mask |= _segment(right - 1, top + 4, x + 1, y1, 2.2)
    elif look.hair == "bun":
        bun = _disk(pts["cx"], top + 3, 4.2)
        bun &= _rect(0, top, CELL_W - 1, top + look.eye_dy - 3)
        mask |= bun
    elif look.hair == "spiky":
        for sx in (pts["cx"] - 8, pts["cx"] - 1, pts["cx"] + 6):
            mask |= _rect(sx, top, sx + 1, top + 8)
    _stamp(grid, mask, look.hair_c[0], look.hair_c[1], pts["cx"], top)
    if look.hair == "spiky":
        for gx in (pts["cx"] - 5, pts["cx"] + 3):
            window = _rect(gx, top, gx + 1, top + 3)
            grid[window] = -1
        # Keep the crown on the standing top row after the gaps.
        _put(grid, pts["cx"], top, look.hair_c[0])
        _put(grid, pts["cx"] - 8, top, look.hair_c[1])
    _put(grid, pts["cx"] - 3, top + 4, look.highlight)


def _draw_ears(grid, look: Look, pts: dict) -> None:
    if look.hair in {"long", "bob"}:
        return
    ey = pts["eye_y"]
    h = max(4, look.eye_h + 1)
    for edge, outward in ((pts["head_left"], -1), (pts["head_right"], 1)):
        x0 = edge + (outward * 3 if outward < 0 else 0)
        x1 = edge if outward < 0 else edge + 3
        if outward > 0:
            x0, x1 = edge, edge + 3
        else:
            x0, x1 = edge - 3, edge
        mask = _rect(x0, ey, x1, ey + h)
        _stamp(grid, mask, look.skin[0], look.skin[1], pts["cx"], ey)


def _draw_hood(grid, look: Look, pts: dict) -> None:
    """Hood rim around the hair. The eye and mouth window stays open."""
    cx, top = pts["cx"], pts["head_top"]
    shell = _rounded_head(cx, top, look.head_w + 4, look.head_h)
    face = _rect(pts["head_left"] + 2, pts["eye_y"] - 3, pts["head_right"] - 2, pts["head_bot"] - 1)
    rim = shell & ~face
    # Keep bangs visible: don't paint the inner crown below the hairline.
    rim &= ~_rect(pts["head_left"] + 4, top + 2, pts["head_right"] - 4, pts["eye_y"] - 4)
    _stamp(grid, rim, look.top_c[0], look.top_c[1], cx, top)


def _draw_headwear(grid, look: Look, pts: dict) -> None:
    kind = look.accessory
    cx, top = pts["cx"], pts["head_top"]
    if look.top == "hoodie":
        _draw_hood(grid, look, pts)
    if kind == "cap":
        cap = _rounded_head(cx, top, look.head_w + 2, look.head_h)
        cap &= _rect(0, top, CELL_W - 1, pts["eye_y"] - 3)
        _stamp(grid, cap, look.accent_c[0], look.accent_c[1], cx, top)
        brim_y = pts["eye_y"] - 2
        grid[brim_y, cx:min(CELL_W, pts["head_right"] + 5)] = look.accent_c[1]
    elif kind == "helmet":
        shell = _rounded_head(cx, top, look.head_w + 4, look.head_h)
        _stamp(grid, shell, look.accent_c[0], look.accent_c[1], cx, top)
        opening = _rect(
            cx - look.bridge - look.eye_w - 1, pts["eye_y"] - 2,
            cx + look.bridge + look.eye_w + 1, pts["mouth_y"] + 2,
        )
        _stamp(grid, opening, look.skin[0], look.skin[1], cx - 6, top)
    elif kind == "headphones":
        band = _rounded_head(cx, top, look.head_w + 2, look.head_h // 2)
        band &= _rect(0, top, CELL_W - 1, top + 4)
        grid[band] = look.outline
        _stamp(grid, _disk(pts["head_left"] + 1, pts["eye_y"] + 2, 3.0), look.accent_c[0], look.accent_c[1], cx, top, far=True)
        _stamp(grid, _disk(pts["head_right"] - 1, pts["eye_y"] + 2, 3.0), look.accent_c[0], look.accent_c[1], cx, top)


def _draw_front_accessories(grid, look: Look, pts: dict) -> None:
    kind = look.accessory
    cx = pts["cx"]
    if kind == "scarf":
        wrap = _rect(cx - look.neck_half - 2, pts["neck0"] - 1, cx + look.neck_half + 2, pts["neck1"] + 2)
        _stamp(grid, wrap, look.accent_c[0], look.accent_c[1], cx, pts["neck0"])
        tail = _rect(cx + 2, pts["neck1"], cx + 4, min(CELL_H - 1, pts["torso0"] + 10))
        grid[tail] = look.accent_c[1]
    elif kind == "mask":
        mask = _rect(cx - 6, pts["mouth_y"] - 2, cx + 6, pts["mouth_y"] + 2)
        _stamp(grid, mask, look.under_c[0], look.under_c[1], cx, pts["mouth_y"])
    elif kind == "glasses":
        for ex, ey in _eye_origins(look, pts):
            x0, x1 = ex - 1, ex + look.eye_w
            y0, y1 = ey - 1, ey + look.eye_h
            for x in range(x0, x1 + 1):
                _put(grid, x, y0, look.outline)
                _put(grid, x, y1, look.outline)
            for y in range(y0, y1 + 1):
                _put(grid, x0, y, look.outline)
                _put(grid, x1, y, look.outline)
        left, right = _eye_origins(look, pts)
        for x in range(left[0] + look.eye_w, right[0]):
            _put(grid, x, pts["eye_y"] + 1, look.outline)
    elif kind == "headphones":
        _stamp(grid, _disk(pts["head_right"] - 1, pts["eye_y"] + 2, 2.6), look.accent_c[0], look.accent_c[1], cx, pts["eye_y"])
    elif kind == "backpack":
        for x in (pts["far_shoulder"] + 1, pts["near_shoulder"] - 1):
            for y in range(pts["shoulder_y"], pts["torso1"], 2):
                _put(grid, x, y, look.accent_c[1])


def _draw_backpack(grid, look: Look, pts: dict, *, behind: bool) -> None:
    if look.accessory != "backpack":
        return
    if behind:
        pack = _rect(pts["far_shoulder"] - 8, pts["shoulder_y"], pts["far_shoulder"] - 1, pts["torso1"])
        _stamp(grid, pack, look.accent_c[0], look.accent_c[1], pts["far_shoulder"], pts["shoulder_y"], far=True)
        return
    pack = _rect(pts["cx"] - 8, pts["shoulder_y"] + 1, pts["cx"] + 8, pts["torso1"])
    _stamp(grid, pack, look.accent_c[0], look.accent_c[1], pts["cx"], pts["shoulder_y"])
    for y in range(pts["shoulder_y"], pts["torso0"] + 2):
        _put(grid, pts["far_shoulder"] + 2, y, look.accent_c[1])
        _put(grid, pts["near_shoulder"] - 2, y, look.accent_c[1])


def _paint_back_head(grid, look: Look, pts: dict) -> None:
    """Back of the skull: hair or scalp, ears, a shine. No eyes and no mouth."""
    cx, top = pts["cx"], pts["head_top"]
    mask = _rounded_head(cx, top, look.head_w, look.head_h)
    if look.hair == "bald":
        _stamp(grid, mask, look.skin[0], look.skin[1], cx - 4, top)
    else:
        _stamp(grid, mask, look.hair_c[0], look.hair_c[1], cx, top)
        for y in range(top + 3, pts["head_bot"] - 3):
            _put(grid, cx, y, look.hair_c[1])
        if look.hair == "bun":
            _stamp(grid, _disk(cx, top + 3, 4.0), look.hair_c[0], look.hair_c[1], cx, top)
        elif look.hair == "ponytail":
            _draw_limb(
                grid, cx + 2, top + 6, cx + 4, min(pts["torso1"], FOOT_Y - 16),
                2.4, look.hair_c, True,
            )
        elif look.hair == "long":
            y1 = min(pts["hip_y"] + 14, FOOT_Y - 12)
            tail = _rect(pts["head_left"] - 1, top + look.head_h // 2, pts["head_right"] + 1, y1)
            _stamp(grid, tail, look.hair_c[0], look.hair_c[1], cx, top, far=True)
    if look.hair not in {"long", "bob"}:
        _draw_ears(grid, look, pts)
    if look.accessory == "cap":
        cap = mask & _rect(0, top, CELL_W - 1, pts["eye_y"] - 2)
        _stamp(grid, cap, look.accent_c[0], look.accent_c[1], cx, top)
    elif look.accessory == "helmet":
        _stamp(grid, mask, look.accent_c[0], look.accent_c[1], cx, top)
    elif look.accessory == "headphones":
        grid[mask & _rect(0, top, CELL_W - 1, top + 3)] = look.outline
    _put(grid, cx - 3, top + 5, look.highlight)


def _front_bar_hands(look: Look, pts: dict) -> tuple[tuple[int, int], tuple[int, int]]:
    hand_y = max(pts["head_top"] + look.head_h, pts["shoulder_y"] - 8)
    left = _clamp_hand(pts["far_shoulder"] - 6, hand_y, look.top_row)
    right = _clamp_hand(pts["near_shoulder"] + 6, hand_y, look.top_row)
    return left, right


def _draw_body(look: Look, pose: Pose, back: bool) -> np.ndarray:
    grid = np.full((CELL_H, CELL_W), -1, dtype=np.int16)
    pts = _points(look, pose)
    _draw_backpack(grid, look, pts, behind=True)
    if look.hair == "long" and not back:
        # Tails behind the torso. The cap is painted with the rest of the hair.
        y1 = min(pts["hip_y"] + 16, FOOT_Y - 12)
        for side in (-1, 1):
            x = pts["cx"] + side * (look.head_w // 2 + 1)
            _stamp(
                grid, _rect(x - 1, pts["head_top"] + look.head_h // 2, x + 1, y1),
                look.hair_c[0], look.hair_c[1], pts["cx"], pts["head_top"], far=True,
            )
    near_hand, far_hand = _hands(look, pose, pts)
    if not pose.ride:
        _draw_arm(grid, look, (pts["far_shoulder"], pts["shoulder_y"]), far_hand, True)
    if pose.ride or pose.sit:
        _draw_front_bent_legs(grid, look, pts, ride=pose.ride)
    else:
        _draw_stand_legs(grid, look, pts, pose)
    _draw_overclothes(grid, look, pts, pose)
    _draw_torso(grid, look, pts, back=back)
    _draw_neck(grid, look, pts)
    head = _rounded_head(pts["cx"], pts["head_top"], look.head_w, look.head_h)
    _stamp(grid, head, look.skin[0], look.skin[1], pts["cx"] - 10, pts["head_top"] + look.head_h)
    _draw_ears(grid, look, pts)
    if not back:
        _draw_hair_front(grid, look, pts)
        _draw_headwear(grid, look, pts)
    if pose.ride:
        left, right = _front_bar_hands(look, pts)
        _draw_arm(grid, look, (pts["far_shoulder"], pts["shoulder_y"]), left, True)
        _draw_arm(grid, look, (pts["near_shoulder"], pts["shoulder_y"]), right, False)
    else:
        _draw_arm(grid, look, (pts["near_shoulder"], pts["shoulder_y"]), near_hand, False)
    if back:
        _paint_back_head(grid, look, pts)
        _draw_backpack(grid, look, pts, behind=False)
        if look.accessory == "scarf":
            wrap = _rect(pts["cx"] - look.neck_half - 2, pts["neck0"] - 1, pts["cx"] + look.neck_half + 2, pts["neck1"] + 2)
            _stamp(grid, wrap, look.accent_c[0], look.accent_c[1], pts["cx"], pts["neck0"])
    else:
        _draw_face(grid, look, pts, pose)
        _draw_front_accessories(grid, look, pts)
        _paint_eyes(grid, look, pts, pose)
    return grid


def _side_layout(look: Look, pose: Pose) -> dict:
    pts = _points(look, pose)
    # A rider sits back on the seat so the knee can reach forward of the boot.
    origin = (FOOT_X - 16 if pose.ride else FOOT_X - 4) + pose.lean
    back = origin - 12
    face = origin + 8
    return {
        "pts": pts,
        "origin": origin,
        "back": back,
        "face": face,
        "nose": face + 6,
        "hip": (origin - (2 if pose.ride else 0), pts["hip_y"]),
        "shoulder": (origin + (6 if pose.ride else 2), pts["shoulder_y"]),
    }


def _profile_mask(top: int, height: int, back: int, face: int) -> np.ndarray:
    mask = np.zeros((CELL_H, CELL_W), dtype=bool)
    last = max(1, height - 1)
    for i in range(height):
        y = top + i
        if not 0 <= y < CELL_H:
            continue
        t = i / last
        inset_back = 0
        inset_front = 0
        if t < 0.18:
            inset_back = int(round((0.18 - t) / 0.18 * 5))
            inset_front = int(round((0.18 - t) / 0.18 * 4))
        elif t > 0.8:
            inset_back = int(round((t - 0.8) / 0.2 * 7))
            inset_front = int(round((t - 0.8) / 0.2 * 5))
        x0 = back + inset_back
        x1 = face - inset_front
        if x0 <= x1:
            mask[y, max(0, x0):min(CELL_W, x1 + 1)] = True
    return mask


def _draw_side_nose(grid, look: Look, face: int, eye_y: int, mouth_y: int) -> None:
    y0 = eye_y + look.eye_h - 1
    y1 = max(y0 + 2, mouth_y - 1)
    mid = (y0 + y1) // 2
    reach = max(4, (y1 - y0) // 2 + 2)
    for y in range(y0, y1 + 1):
        bulge = reach - abs(y - mid)
        if bulge <= 0:
            continue
        for x in range(face, face + bulge + 1):
            _put(grid, x, y, look.skin[0] if x < face + bulge else look.skin[1])


def _draw_side_hair(grid, look: Look, lay: dict) -> None:
    pts = lay["pts"]
    top = pts["head_top"]
    if look.hair == "bald":
        _put(grid, (lay["back"] + lay["face"]) // 2, top + 3, look.highlight)
        return
    mask = _profile_mask(top, look.head_h, lay["back"] - 1, lay["face"])
    bangs_end = top + look.eye_dy - 4
    crown = mask & _rect(0, top, CELL_W - 1, bangs_end)
    # Hair stays on the crown and the back of the skull. The profile face is left open.
    back_hair = mask & _rect(0, top, lay["face"] - look.eye_w - 3, pts["head_bot"])
    hair = crown | back_hair
    if look.hair == "bob":
        hair |= _rect(lay["back"] - 2, top + 4, lay["back"] + 2, pts["head_bot"] - 1)
    elif look.hair in {"short", "spiky", "bun"}:
        hair |= _rect(lay["back"] - 1, top + 4, lay["back"] + 2, top + look.head_h - 10)
    elif look.hair == "ponytail":
        y1 = min(pts["torso1"], FOOT_Y - 14)
        hair |= _segment(lay["back"] + 1, top + 5, lay["back"] - 2, y1, 2.3)
    elif look.hair == "long":
        y1 = min(pts["hip_y"] + 14, FOOT_Y - 12)
        hair |= _rect(lay["back"] - 3, top + 6, lay["back"] + 2, y1)
    if look.hair == "bun":
        bun = _disk((lay["back"] + lay["face"]) // 2, top + 3, 4.0)
        bun &= _rect(0, top, CELL_W - 1, top + look.eye_dy - 3)
        hair |= bun
    if look.hair == "spiky":
        for sx in (lay["back"] + 2, (lay["back"] + lay["face"]) // 2, lay["face"] - 4):
            hair |= _rect(sx, top, sx + 1, top + 7)
    # Never let hair replace the eye, the nose, or the mouth.
    hair &= ~_rect(lay["face"] - look.eye_w - 2, pts["eye_y"] - 1, lay["nose"] + 2, pts["mouth_y"] + 2)
    _stamp(grid, hair, look.hair_c[0], look.hair_c[1], lay["back"], top)
    _put(grid, lay["back"] + 4, top + 3, look.highlight)


def _draw_side_legs(grid, look: Look, lay: dict, pose: Pose) -> None:
    pts = lay["pts"]
    origin = lay["origin"]
    cloth = look.bot_c if look.bottom in {"pants", "jeans", "shorts"} and look.top != "dress" else look.skin
    if pose.ride:
        hip_x, hip_y = lay["hip"]
        # Both knees reach forward of the hip. The peg is ahead of the seat, not under it.
        _draw_limb(grid, hip_x, hip_y + 1, hip_x + 22, hip_y + 7, max(2, look.arm_r - 1), cloth, True)
        _draw_limb(grid, hip_x + 22, hip_y + 7, FOOT_X + 2, FOOT_Y - 5, 2, cloth, True)
        knee_x, knee_y = hip_x + 30, hip_y + 4
        _draw_limb(grid, hip_x + 2, hip_y, knee_x, knee_y, look.arm_r, cloth, False)
        _draw_limb(grid, knee_x, knee_y, FOOT_X + 8, FOOT_Y - 5, look.arm_r, cloth, False)
        boot = _rect(FOOT_X - 2, FOOT_Y - 4, FOOT_X + 14, FOOT_Y)
        _stamp(grid, boot, look.shoe_c[0], look.shoe_c[1], FOOT_X + 6, FOOT_Y - 4)
        grid[boot & (_YS >= FOOT_Y - 1)] = look.shoe_c[1]
        return
    front_lift = int(pose.near_shoe[1])
    back_lift = int(pose.far_shoe[1])
    if front_lift > 0 and back_lift > 0:
        front_lift = 0
    if pose.sit:
        hip_x, hip_y = origin - 1, pts["hip_y"]
        _draw_limb(grid, hip_x - 2, hip_y, origin + 8, hip_y + 1, look.arm_r, cloth, True)
        _draw_limb(grid, origin + 8, hip_y + 1, FOOT_X - 6, FOOT_Y - 4, max(2, look.arm_r - 1), cloth, True)
        _draw_boot(grid, look, FOOT_X - 6, 0, True)
        _draw_limb(grid, hip_x, hip_y, origin + 16, hip_y + 1, look.arm_r, cloth, False)
        _draw_limb(grid, origin + 16, hip_y + 1, FOOT_X, FOOT_Y - 4, look.arm_r, cloth, False)
        _draw_boot(grid, look, FOOT_X, 0, False)
        return
    if front_lift == 0:
        front_x, back_x = FOOT_X, origin - 8
    else:
        front_x, back_x = FOOT_X + 8, FOOT_X
    hip_y = pts["hip_y"]
    for is_far, foot_x, lift, hip_x in (
        (True, back_x, back_lift, origin - 3),
        (False, front_x, front_lift, origin + 2),
    ):
        ankle = FOOT_Y - lift - 4
        knee_x = (hip_x + foot_x) // 2 + (2 if not is_far else -1)
        knee_y = (hip_y + ankle) // 2 - int(lift * 0.6)
        color = cloth
        _draw_limb(grid, hip_x, hip_y, knee_x, knee_y, look.arm_r, color, is_far)
        _draw_limb(grid, knee_x, knee_y, foot_x, ankle, max(2, look.arm_r - 1), color, is_far)
        _draw_boot(grid, look, foot_x, lift, is_far)


def _draw_side_torso(grid, look: Look, lay: dict, pose: Pose) -> None:
    pts = lay["pts"]
    origin = lay["origin"]
    cloth = look.under_c if look.top == "vest" else look.top_c
    if pose.ride:
        top_l, top_r = origin - 1, origin + 12
        bot_l, bot_r = origin - 7, origin + 6
    else:
        top_l, top_r = origin - 6, origin + 7
        bot_l, bot_r = origin - 6, origin + 6
    mask = _trapezoid(pts["torso0"], pts["torso1"], top_l, top_r, bot_l, bot_r)
    _stamp(grid, mask, cloth[0], cloth[1], origin + 4, pts["torso0"])
    grid[mask & (_XS <= origin - 2)] = cloth[1]
    if look.top == "vest":
        panel = mask & _rect(origin - 2, pts["torso0"] + 1, origin + 6, pts["torso1"])
        _stamp(grid, panel, look.top_c[0], look.top_c[1], origin, pts["torso0"])
    if look.top == "suit":
        for y in range(pts["neck1"], min(CELL_H, pts["torso0"] + 8)):
            _put(grid, origin + 5, y, look.tie_c[1])
    if look.top in {"shirt", "uniform", "jacket"}:
        for y in range(pts["torso0"] + 3, pts["torso1"], 4):
            _put(grid, origin + 5, y, cloth[1])
    if look.top == "hoodie":
        pocket = pts["torso0"] + max(3, (pts["torso1"] - pts["torso0"]) // 2)
        for x in range(origin - 1, origin + 6):
            _put(grid, x, pocket, look.top_c[1])
    neck = _rect(origin - 1, pts["neck0"], origin + 4, pts["torso0"])
    _stamp(grid, neck, look.skin[0], look.skin[1], origin, pts["neck0"])


def _draw_side_face(grid, look: Look, lay: dict, pose: Pose) -> None:
    pts = lay["pts"]
    eye_x = lay["face"] - look.eye_w - 1
    _draw_side_nose(grid, look, lay["face"], pts["eye_y"], pts["mouth_y"])
    _paint_eye(grid, look, eye_x, pts["eye_y"], pose)
    _put(grid, eye_x + 1, pts["eye_y"] - 2, look.hair_c[1] if look.hair != "bald" else look.skin[1])
    mouth_x = lay["face"] - 3
    saved_cx = pts["cx"]
    pts["cx"] = mouth_x
    _draw_mouth(grid, look, pts, pose, x=mouth_x)
    pts["cx"] = saved_cx
    if look.accessory == "glasses":
        x0, x1 = eye_x - 1, eye_x + look.eye_w
        y0, y1 = pts["eye_y"] - 1, pts["eye_y"] + look.eye_h
        for x in range(x0, x1 + 1):
            _put(grid, x, y0, look.outline)
            _put(grid, x, y1, look.outline)
        for y in range(y0, y1 + 1):
            _put(grid, x0, y, look.outline)
            _put(grid, x1, y, look.outline)
        _paint_eye(grid, look, eye_x, pts["eye_y"], pose)
    elif look.accessory == "mask":
        _stamp(
            grid,
            _rect(lay["face"] - 5, pts["mouth_y"] - 1, lay["face"] + 1, pts["mouth_y"] + 2),
            look.under_c[0], look.under_c[1], lay["face"], pts["mouth_y"],
        )


def _profile_hand(look: Look, pose: Pose, lay: dict) -> tuple[int, int]:
    pts = lay["pts"]
    if pose.ride:
        return min(CELL_W - 8, lay["origin"] + 40), pts["shoulder_y"] - 4
    if pose.near_hand is not None:
        return _clamp_hand(lay["face"] + 4, pose.near_hand[1], look.top_row)
    if pose.sit:
        return _clamp_hand(lay["origin"] + 12, pts["hip_y"] + 2, look.top_row)
    return _clamp_hand(lay["origin"] + 8 - pose.arm_swing, pts["hip_y"] - 2, look.top_row)


def _draw_side(look: Look, pose: Pose) -> np.ndarray:
    grid = np.full((CELL_H, CELL_W), -1, dtype=np.int16)
    lay = _side_layout(look, pose)
    pts = lay["pts"]
    if look.accessory == "backpack":
        pack = _rect(lay["back"] - 8, pts["shoulder_y"], lay["back"] - 1, pts["torso1"])
        _stamp(grid, pack, look.accent_c[0], look.accent_c[1], lay["back"], pts["shoulder_y"], far=True)
    _draw_side_legs(grid, look, lay, pose)
    _draw_side_torso(grid, look, lay, pose)
    if look.bottom in {"skirt", "long_skirt"} or look.top == "dress":
        color = look.top_c if look.top == "dress" else look.bot_c
        hem = pts["hip_y"] + (4 if pose.ride else 8 if pose.sit else max(10, look.head_h // 2))
        if look.bottom == "long_skirt" and not pose.ride and not pose.sit:
            hem = FOOT_Y - 8
        hem = min(hem, FOOT_Y - 6)
        mask = _trapezoid(pts["hip_y"], hem, lay["origin"] - 6, lay["origin"] + 6, lay["origin"] - 8, lay["origin"] + 10)
        _stamp(grid, mask, color[0], color[1], lay["origin"], pts["hip_y"])
        # Boots were painted before the skirt; put them back on top of a long hem.
        if not pose.ride and not pose.sit:
            front_lift = int(pose.near_shoe[1])
            back_lift = int(pose.far_shoe[1])
            if front_lift > 0 and back_lift > 0:
                front_lift = 0
            if front_lift == 0:
                _draw_boot(grid, look, FOOT_X, 0, False)
            else:
                _draw_boot(grid, look, FOOT_X, 0, True)
        elif pose.ride or pose.sit:
            _draw_boot(grid, look, FOOT_X, 0, False)
    if look.top == "coat":
        origin = lay["origin"]
        hem = pts["hip_y"] + 1 + max(6, (FOOT_Y - pts["hip_y"]) // 3)
        if pose.ride or pose.sit:
            hem = min(hem, pts["hip_y"] + 6)
        tail = _trapezoid(pts["hip_y"] - 1, hem, origin - 6, origin + 6, origin - 10, origin + 8)
        _stamp(grid, tail, look.top_c[0], look.top_c[1], origin, pts["hip_y"])
    head = _profile_mask(pts["head_top"], look.head_h, lay["back"], lay["face"])
    _stamp(grid, head, look.skin[0], look.skin[1], lay["face"] - 4, pts["head_top"])
    if look.hair in {"bald", "short", "spiky", "bun"}:
        ear = _rect(lay["back"] - 3, pts["eye_y"], lay["back"] + 1, pts["eye_y"] + look.eye_h + 2)
        _stamp(grid, ear, look.skin[0], look.skin[1], lay["back"], pts["eye_y"])
    _draw_side_hair(grid, look, lay)
    if look.top == "hoodie" or look.accessory in {"cap", "helmet"}:
        shell = _profile_mask(pts["head_top"], look.head_h, lay["back"] - 2, lay["face"] + 1)
        if look.accessory == "helmet":
            _stamp(grid, shell, look.accent_c[0], look.accent_c[1], lay["face"], pts["head_top"])
            opening = _rect(lay["face"] - look.eye_w - 2, pts["eye_y"] - 1, lay["nose"], pts["mouth_y"] + 2)
            _stamp(grid, opening, look.skin[0], look.skin[1], lay["face"], pts["eye_y"])
        elif look.accessory == "cap" or look.top == "hoodie":
            color = look.accent_c if look.accessory == "cap" else look.top_c
            rim = shell & _rect(0, pts["head_top"], CELL_W - 1, pts["eye_y"] - 3)
            _stamp(grid, rim, color[0], color[1], lay["face"], pts["head_top"])
            if look.accessory == "cap":
                brim = pts["eye_y"] - 2
                for x in range(lay["face"] - 1, lay["nose"] + 2):
                    _put(grid, x, brim, look.accent_c[1])
    # Arms reach the bars on a ride; otherwise they hang under the shoulder.
    shoulder = lay["shoulder"]
    if pose.ride:
        hand_y = pts["shoulder_y"] - 4
        _draw_arm(grid, look, (shoulder[0] - 2, shoulder[1] + 2), (lay["origin"] + 24, hand_y + 3), True)
        _draw_arm(grid, look, shoulder, _profile_hand(look, pose, lay), False)
    else:
        _draw_arm(grid, look, shoulder, _profile_hand(look, pose, lay), False)
    _draw_side_nose(grid, look, lay["face"], pts["eye_y"], pts["mouth_y"])
    _draw_side_face(grid, look, lay, pose)
    if look.accessory == "headphones":
        cup_x = lay["back"] + 2
        cup_y = pts["eye_y"] + 3
        _draw_limb(grid, cup_x + 4, pts["head_top"], cup_x, cup_y, 1, look.accent_c, True)
        _stamp(grid, _disk(cup_x, cup_y, 4), *look.accent_c, cup_x, cup_y)
    if look.accessory == "scarf":
        wrap = _rect(lay["origin"] - 2, pts["neck0"] - 1, lay["origin"] + 6, pts["neck1"] + 2)
        _stamp(grid, wrap, look.accent_c[0], look.accent_c[1], lay["origin"], pts["neck0"])
    return grid


def _draw_frame(look: Look, pose: Pose, view: str = "front") -> np.ndarray:
    try:
        grid = _draw_side(look, pose) if view == "side" else _draw_body(look, pose, view == "back")
        return _finalize(grid, look, pose)
    except RuntimeError as exc:
        raise RuntimeError(f"{view} ride={pose.ride} sit={pose.sit} eyes={pose.eyes}: {exc}") from exc


def _finalize(grid: np.ndarray, look: Look, pose: Pose) -> np.ndarray:
    grid[:look.top_row, :] = -1
    if FOOT_Y + 1 < CELL_H:
        grid[FOOT_Y + 1:, :] = -1
    if grid[FOOT_Y, FOOT_X] < 0:
        half = look.shoe_half
        x0 = max(0, FOOT_X - half)
        x1 = min(CELL_W, FOOT_X + half + 1)
        grid[max(0, FOOT_Y - 3):FOOT_Y + 1, x0:x1] = look.shoe_c[1]
    grid[_edge_mask(grid >= 0)] = look.outline
    _check_frame(grid, look, pose)
    return grid


def _check_frame(grid: np.ndarray, look: Look, pose: Pose) -> None:
    opaque = grid >= 0
    ys = np.flatnonzero(opaque.any(axis=1))
    if ys.size == 0 or int(ys.max()) != FOOT_Y:
        raise RuntimeError(f"grounded foot is not on row {FOOT_Y}")
    if grid[FOOT_Y, FOOT_X] < 0:
        raise RuntimeError("foot anchor is empty")
    if not pose.sit and not pose.ride:
        if int(ys.min()) != look.top_row:
            raise RuntimeError(f"height top {int(ys.min())} != {look.top_row}")
    if np.any(grid[_edge_mask(opaque)] != look.outline):
        raise RuntimeError("silhouette is missing the 1px outline")
    if pose.eyes != "blink" and not np.any(grid == look.highlight):
        raise RuntimeError("eye highlight missing")


def _poses(look: Look) -> list[tuple[str, list[Pose]]]:
    near = (look.head_cx + 6, 0)
    far = (look.head_cx - 8, 0)
    stand = {"near_shoe": near, "far_shoe": far}
    idle = [
        Pose(**stand),
        Pose(**stand, eyes="blink", shoulder_dy=-1),
    ]
    walk_feet = [
        (8, 0, -10, 4, -3), (6, 0, -8, 0, -1), (4, 0, -6, 0, 0),
        (-10, 4, 8, 0, 3), (8, 0, -12, 5, 1), (-8, 4, 6, 0, 0),
    ]
    walk = [
        Pose(near_shoe=(look.head_cx + a, b), far_shoe=(look.head_cx + c, d), arm_swing=s)
        for a, b, c, d, s in walk_feet
    ]
    run_feet = [
        (8, 0, -12, 5, -4), (6, 0, -8, 2, -2), (4, 0, -4, 0, 0),
        (-12, 5, 8, 0, 4), (8, 0, -14, 6, 2), (-8, 5, 6, 0, 0),
    ]
    run = [
        Pose(near_shoe=(look.head_cx + a, b), far_shoe=(look.head_cx + c, d), arm_swing=s, lean=1)
        for a, b, c, d, s in run_feet
    ]
    reach = [
        Pose(**stand, near_hand=(look.near_shoulder + 10, look.shoulder_y + 8)),
        Pose(**stand, near_hand=(look.near_shoulder + 14, look.shoulder_y + 2)),
    ]
    use = [
        Pose(**stand, near_hand=(look.near_shoulder + 8, look.shoulder_y + 6)),
        Pose(**stand, near_hand=(look.near_shoulder + 8, look.shoulder_y + 1)),
    ]
    react = [
        Pose(**stand, eyes="wide", lean=-1),
        Pose(**stand, eyes="wide", mouth="open", lean=-1,
             near_hand=(look.head_cx + look.head_w // 2 + 2, look.top_row + 8),
             far_hand=(look.head_cx - look.head_w // 2 - 2, look.top_row + 10)),
    ]
    sit_drop = _body_drop(look, Pose(sit=True))
    lap_y = look.torso1 + sit_drop + 3
    sit = [Pose(
        sit=True, near_shoe=(look.head_cx + 6, 0), far_shoe=(look.head_cx - 8, 0),
        near_hand=(look.head_cx + 8, lap_y), far_hand=(look.head_cx - 8, lap_y),
    )]
    talk = [
        Pose(**stand, mouth="closed"),
        Pose(**stand, mouth="open"),
    ]
    phone = [
        Pose(**stand, near_hand=(look.head_cx + look.head_w // 2 + 3, look.top_row + look.eye_dy + 1)),
        Pose(**stand, near_hand=(look.head_cx + look.head_w // 2 + 3, look.top_row + look.eye_dy)),
    ]
    drink = [
        Pose(**stand, near_hand=(look.head_cx + 8, look.top_row + look.mouth_dy - 1)),
        Pose(**stand, near_hand=(look.head_cx + 7, look.top_row + look.mouth_dy + 1)),
    ]
    wave_x = min(CELL_W - 6, look.head_cx + look.head_w // 2 + 4)
    wave = [
        Pose(**stand, near_hand=(wave_x, look.top_row + 4)),
        Pose(**stand, near_hand=(wave_x + 1, look.top_row + 8)),
    ]
    sad = [
        Pose(**stand, eyes="sad", mouth="sad", shoulder_dy=1),
        Pose(**stand, eyes="sad", mouth="sad", shoulder_dy=2,
             near_hand=(look.head_cx + 6, look.torso1 + 4)),
    ]
    ride = [
        Pose(ride=True, near_shoe=(look.head_cx + 4, 0), far_shoe=(look.head_cx - 8, 0)),
        Pose(ride=True, near_shoe=(look.head_cx + 4, 0), far_shoe=(look.head_cx - 8, 0), shoulder_dy=-1),
    ]
    groups = {
        "idle": idle, "walk": walk, "reach": reach, "use": use, "react": react, "sit": sit,
        "talk": talk, "phone": phone, "drink": drink, "wave": wave, "sad": sad, "run": run, "ride": ride,
    }
    return [(name, groups[name]) for name in ACTION_ORDER]


def _character_hand(look: Look, pose: Pose, view: str) -> tuple[int, int]:
    if view == "side":
        return _profile_hand(look, pose, _side_layout(look, pose))
    pts = _points(look, pose)
    return _front_bar_hands(look, pts)[1] if pose.ride else _hands(look, pose, pts)[0]


def _action_meta(name: str, row: int, poses: list[Pose], look: Look) -> dict:
    spec = {
        "idle": {"frames": 2, "fps": 2, "loop": True},
        "walk": {"frames": 6, "fps": 8, "loop": True, "stride_px": 4},
        "reach": {"frames": 2, "fps": 6, "loop": False},
        "use": {"frames": 2, "fps": 6, "loop": False},
        "react": {"frames": 2, "fps": 6, "loop": False},
        "sit": {"frames": 1, "fps": 1, "loop": False},
        "talk": {"frames": 2, "fps": 6, "loop": True},
        "phone": {"frames": 2, "fps": 4, "loop": True},
        "drink": {"frames": 2, "fps": 6, "loop": False},
        "wave": {"frames": 2, "fps": 6, "loop": True},
        "sad": {"frames": 2, "fps": 2, "loop": True},
        "run": {"frames": 6, "fps": 10, "loop": True, "stride_px": 6},
        "ride": {"frames": 2, "fps": 6, "loop": True, "stride_px": 8},
    }[name]
    meta = {"row": row, **spec}
    meta["hand"] = [list(_character_hand(look, pose, "front")) for pose in poses]
    return meta


def _grid_image(grid: np.ndarray, palette) -> Image.Image:
    rgb = np.array(palette.colors, dtype=np.uint8)
    outline = palette.role("outline")[:3]
    image = np.empty((CELL_H, CELL_W, 4), dtype=np.uint8)
    image[..., 0], image[..., 1], image[..., 2] = outline
    image[..., 3] = 0
    opaque = grid >= 0
    image[opaque, :3] = rgb[grid[opaque]]
    image[opaque, 3] = 255
    return Image.fromarray(image, "RGBA")


def _compose_sheet(frames: list[list[np.ndarray]], palette) -> Image.Image:
    sheet = Image.new("RGBA", (CELL_W * SHEET_COLS, CELL_H * len(frames)), (0, 0, 0, 0))
    outline = palette.role("outline")[:3]
    background = Image.new("RGBA", sheet.size, (*outline, 0))
    sheet = background
    for row, cells in enumerate(frames):
        for column, grid in enumerate(cells):
            sheet.paste(_grid_image(grid, palette), (column * CELL_W, row * CELL_H))
    return sheet


def _shadow_width(grid: np.ndarray) -> int:
    cols = np.flatnonzero((grid[max(0, FOOT_Y - 6):FOOT_Y + 1] >= 0).any(axis=0))
    if cols.size == 0:
        return 24
    return int(max(16, min(48, int(cols[-1] - cols[0] + 1))))


def _default_tags(persona: dict) -> list[str]:
    gender = _choice(persona, "gender", ("m", "f"), None)
    age = _choice(persona, "age", AGES, None)
    top = _choice(persona, "top", TOPS, "shirt")
    return [GENDER_ZH[gender], AGE_ZH[age], TOP_ZH[top]]


def render_frames(persona: dict) -> tuple[Look, list[list[np.ndarray]], dict]:
    """Draw every action in front, side, and back views."""
    palette = _palette()
    look = build_look(persona, palette)
    poses = dict(_poses(look))
    frames: list[list[np.ndarray]] = []
    rows: dict[str, dict[str, int]] = {view: {} for view in VIEWS}
    row = 0
    for view in VIEWS:
        for name in ACTION_ORDER:
            drawn = [_draw_frame(look, pose, view) for pose in poses[name]]
            frames.append(drawn)
            rows[view][name] = row
            row += 1
    actions = {}
    for name in ACTION_ORDER:
        meta = _action_meta(name, rows["front"][name], poses[name], look)
        meta["directions"] = {
            view: {
                "row": rows[view][name],
                "hand": [list(_character_hand(look, pose, view)) for pose in poses[name]],
            }
            for view in VIEWS
        }
        if name == "ride":
            for view, variant in meta["directions"].items():
                variant["saddle"] = [
                    list(_side_layout(look, pose)["hip"]) if view == "side"
                    else [_points(look, pose)["cx"], _points(look, pose)["hip_y"]]
                    for pose in poses[name]
                ]
        actions[name] = meta
    return look, frames, actions


def build_character(persona: dict, out_dir, *, name: str = "", char_id: str | None = None,
                    tags: list[str] | None = None) -> dict:
    """Write one character pack and return its ``character.json`` object."""
    if not isinstance(persona, dict):
        raise TypeError("persona must be a dict")
    payload, stored = _canonical_persona(persona)
    look, frames, actions = render_frames(persona)
    palette = _palette()
    sheet = _compose_sheet(frames, palette)
    preview = sheet.resize((sheet.width * 2, sheet.height * 2), Image.Resampling.NEAREST)
    resolved_id = char_id or persona_char_id(persona)
    resolved_tags = [str(tag) for tag in tags] if tags is not None else _default_tags(persona)
    document = {
        "schema_version": 1,
        "char_id": resolved_id,
        "name": "" if name is None else str(name),
        "tags": resolved_tags,
        "persona": stored,
        "cell": [CELL_W, CELL_H],
        "foot": [FOOT_X, FOOT_Y],
        "height_px": look.height,
        "shadow_w": _shadow_width(frames[0][0]),
        "actions": actions,
    }
    source = {
        "origin": "generated",
        "provider": "",
        "model": "",
        "prompt": "",
        "seed": 0,
        "cost_usd": 0,
        "license": "",
        "author": "",
        "source_url": "",
        "input_hash": hashlib.sha1(payload.encode("utf-8")).hexdigest(),
        "created_at": CREATED_AT,
    }
    destination = Path(out_dir)
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "source.json").write_text(
        json.dumps(source, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    sheet.save(destination / "sheet.png")
    preview.save(destination / "preview.png")
    (destination / "character.json").write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return document


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a deterministic pixel character pack.")
    parser.add_argument("--persona", type=Path, required=True, help="persona JSON file")
    parser.add_argument("--out", type=Path, required=True, help="output directory")
    parser.add_argument("--name", default="", help="display name")
    parser.add_argument("--char-id", default=None, help="override the content hash id")
    parser.add_argument("--tags", default="", help="comma-separated tags")
    args = parser.parse_args(argv)
    persona = json.loads(args.persona.read_text(encoding="utf-8"))
    tags = [part.strip() for part in args.tags.split(",") if part.strip()] or None
    document = build_character(persona, args.out, name=args.name, char_id=args.char_id, tags=tags)
    print(json.dumps({"char_id": document["char_id"], "out": str(args.out), "height_px": document["height_px"]},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
