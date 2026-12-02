#!/usr/bin/env python3
"""Deterministic pixel characters for the godot_pixel library.

Each character is a 48×64 right-facing three-quarter figure. Colors come only
from the ``character`` palette, alpha is 0 or 255, and the standing foot rests
on row 60 at the anchor ``(24, 60)``.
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

ROOT = PIPELINE.parent
LIBRARY_DIR = ROOT / "library" / "characters"
CELL_W = 48
CELL_H = 64
FOOT_X = 24
FOOT_Y = 60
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
    "talk", "phone", "drink", "wave", "sad", "run",
)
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
    """Standing height in pixels, outline included."""
    if age == "child":
        return 41
    if age == "teen":
        return 49
    if age == "senior":
        return 54 if build == "heavy" else 53
    return {"slim": 53, "regular": 54, "heavy": 55}[build]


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
    head_cy: int
    head_rx: int
    head_ry: int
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


@dataclass
class Pose:
    near_shoe: tuple[int, int] = (24, 0)
    far_shoe: tuple[int, int] = (17, 0)
    near_hand: tuple[int, int] | None = None
    far_hand: tuple[int, int] | None = None
    arm_swing: int = 0
    eyes: str = "open"
    mouth: str = "closed"
    lean: int = 0
    sit: bool = False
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
    if age == "child":
        head_ry, neck_h, torso_h = 6, 2, 10
    elif age == "teen":
        head_ry, neck_h, torso_h = 7, 2, 13
    else:
        head_ry, neck_h = 7, 2
        torso_h = 14 + (height - 53)
    head_h = head_ry * 2 + 1
    cursor = top_row
    head_cy = cursor + head_ry
    cursor += head_h
    neck0 = cursor
    neck1 = cursor + neck_h - 1
    cursor += neck_h
    torso0 = cursor
    torso1 = cursor + torso_h - 1
    cursor += torso_h
    leg0 = cursor

    # Three-quarter view facing right: a narrow side plane on the left, the chest
    # and the near leg on the right. Heavy and male figures are wider.
    spread = {"slim": 0, "regular": 1, "heavy": 2}[build]
    if gender == "m":
        spread += 1
    if age == "child":
        spread = max(0, spread - 1)
    near_hip = 26
    far_hip = 19 - spread
    near_shoulder = 28 + spread
    far_shoulder = 16 - spread
    if age == "senior":
        near_shoulder -= 1
        far_shoulder += 1
    head_rx = 5 if age == "child" else 6
    if build == "heavy" and age != "child":
        head_rx += 1
    head_cx = 23 if age == "senior" else 22
    left = min(far_shoulder - 3, head_cx - head_rx)
    if left < 3:
        shift = 3 - left
        far_shoulder += shift
        near_shoulder += shift
        far_hip += shift
        near_hip += shift
        head_cx += shift
    right = max(near_shoulder + 8, head_cx + head_rx + 2)
    if right > 44:
        shift = right - 44
        far_shoulder -= shift
        near_shoulder -= shift
        far_hip -= shift
        near_hip -= shift
        head_cx -= shift

    return Look(
        age=age, gender=gender, build=build, hair=hair, top=top, bottom=bottom,
        accessory=accessory, height=height, top_row=top_row,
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
        head_cx=head_cx, head_cy=head_cy, head_rx=head_rx, head_ry=head_ry,
        neck0=neck0, neck1=neck1, torso0=torso0, torso1=torso1,
        shoulder_y=torso0 + 1, near_hip=near_hip, far_hip=far_hip,
        near_shoulder=near_shoulder, far_shoulder=far_shoulder, leg0=leg0,
        arm_r=2,
    )


def _ellipse(cx: float, cy: float, rx: float, ry: float) -> np.ndarray:
    if rx <= 0 or ry <= 0:
        return np.zeros((CELL_H, CELL_W), dtype=bool)
    return ((_XS - cx) / rx) ** 2 + ((_YS - cy) / ry) ** 2 <= 1.0


def _disk(cx: float, cy: float, radius: float) -> np.ndarray:
    return (_XS - cx) ** 2 + (_YS - cy) ** 2 <= radius * radius + 0.25


def _rect(x0: int, y0: int, x1: int, y1: int) -> np.ndarray:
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
    return max(4, min(43, int(x))), max(int(top) + 3, min(54, int(y)))


def _points(look: Look, pose: Pose) -> dict:
    drop = 0
    if pose.sit:
        target = 53 if look.age == "child" else 50
        drop = max(0, target - look.torso1)
    lean = pose.lean
    return {
        "drop": drop,
        "head_cx": look.head_cx + lean,
        "head_cy": look.head_cy + drop,
        "neck0": look.neck0 + drop,
        "neck1": look.neck1 + drop,
        "torso0": look.torso0 + drop + pose.shoulder_dy,
        "torso1": look.torso1 + drop,
        "shoulder_y": look.shoulder_y + drop + pose.shoulder_dy,
        "near_hip": look.near_hip + lean,
        "far_hip": look.far_hip + lean,
        "near_shoulder": look.near_shoulder + lean,
        "far_shoulder": look.far_shoulder + lean,
        "hip_y": look.torso1 + drop,
        "leg0": look.leg0 + drop,
    }


def _hands(look: Look, pose: Pose, pts: dict) -> tuple[tuple[int, int], tuple[int, int]]:
    if pose.near_hand is not None:
        near = _clamp_hand(*pose.near_hand, look.top_row)
    else:
        near = _clamp_hand(pts["near_shoulder"] - pose.arm_swing, pts["torso1"] + 1, look.top_row)
    if pose.far_hand is not None:
        far = _clamp_hand(*pose.far_hand, look.top_row)
    else:
        far = _clamp_hand(pts["far_shoulder"] - 1 + pose.arm_swing, pts["torso1"] + 2, look.top_row)
    return near, far


def _draw_arm(grid, look: Look, shoulder, hand, far: bool, cloth) -> None:
    sx, sy = shoulder
    hx, hy = hand
    short = look.top not in LONG_SLEEVES or look.top == "vest"
    if look.top == "vest":
        cloth = look.under_c
        short = True
    masks: list[tuple[np.ndarray, tuple[int, int], bool]] = []
    if short:
        knot = (sx + (hx - sx) // 3, sy + (hy - sy) // 3)
        masks.append((_segment(sx, sy, knot[0], knot[1], look.arm_r), cloth, far))
        masks.append((_segment(knot[0], knot[1], hx, hy, look.arm_r), look.skin, far))
    else:
        elbow = ((sx + hx) // 2 + (-1 if far else 1), (sy + hy) // 2)
        masks.append((_segment(sx, sy, elbow[0], elbow[1], look.arm_r), cloth, far))
        masks.append((_segment(elbow[0], elbow[1], hx, hy, look.arm_r), cloth, far))
    for mask, colors, is_far in masks:
        # Hanging arms stay under the shoulder so they don't poke into the head.
        if hy >= sy - 1:
            mask = mask & (_YS >= sy)
        mask = mask & (_YS <= FOOT_Y - 4) & (_YS >= look.top_row)
        _stamp(grid, mask, colors[0], colors[1], (sx + hx) / 2, (sy + hy) / 2, is_far)
    hand_mask = _disk(hx, hy, look.arm_r) & (_YS <= FOOT_Y - 4) & (_YS >= look.top_row)
    _stamp(grid, hand_mask, look.skin[0], look.skin[1], hx, hy, far)


def _shoe_span(cx: int, far: bool) -> tuple[int, int]:
    """Side-view shoe. The near foot points right; the far foot stays behind it."""
    if far:
        return cx - 4, cx + 1
    return cx - 2, cx + 5


def _draw_shoe(grid, look: Look, cx: int, lift: int, far: bool) -> None:
    bottom = FOOT_Y - lift
    top = bottom - 3
    x0, x1 = _shoe_span(cx, far)
    mask = _rect(x0, top, x1, bottom)
    mask &= ~_rect(x0, top, x0, top)
    light, dark = look.shoe_c
    _stamp(grid, mask, light, dark, cx, top, far)
    grid[mask & (_YS >= bottom - 1)] = dark


def _cover_anchor(cx: int, lift: int, far: bool = False) -> int:
    if lift > 0:
        return cx
    left, right = _shoe_span(0, far)
    if cx + left > FOOT_X:
        return FOOT_X - left
    if cx + right < FOOT_X:
        return FOOT_X - right
    return cx


def _resolve_shoes(pose: Pose) -> tuple[tuple[int, int], tuple[int, int]]:
    near_x, near_lift = pose.near_shoe
    far_x, far_lift = pose.far_shoe
    if near_lift > 0 and far_lift > 0:
        near_lift = 0
    if near_lift == 0:
        near_x = _cover_anchor(near_x, 0, False)
    else:
        far_x = _cover_anchor(far_x, 0, True)
    return (near_x, near_lift), (far_x, far_lift)


def _draw_hair(grid, look: Look, pts: dict) -> None:
    cx, cy, rx, ry = pts["head_cx"], pts["head_cy"], look.head_rx, look.head_ry
    light, dark = look.hair_c
    cap_y = cy - ry
    if look.hair == "bald":
        _stamp(grid, _rect(cx - 3, cap_y, cx + 3, cap_y + 1), look.skin[0], look.skin[1], cx, cy)
        _put(grid, cx, cy - 2, look.highlight)
        return
    if look.hair == "spiky":
        _stamp(grid, _ellipse(cx, cy, rx, ry) & (_YS >= cap_y + 3), light, dark, cx, cy)
        for sx in (cx - 3, cx, cx + 3):
            for y in range(cap_y, cap_y + 6):
                half = 0 if y <= cap_y + 1 else 1
                for x in range(sx - half, sx + half + 1):
                    _put(grid, x, y, light if x >= cx else dark)
        return
    if look.hair == "short":
        mask = _ellipse(cx, cy - 1, rx + 0.4, ry)
        # Crown plus the back of the head, leaving the right side of the face bare.
        mask &= (_YS <= cy - 1) | (_XS <= cx)
        mask &= _YS <= cy + 1
    elif look.hair == "bob":
        mask = _ellipse(cx - 1, cy + 2, rx + 1.2, ry + 2)
    elif look.hair == "bun":
        mask = _ellipse(cx, cy - 1, rx + 0.3, ry) & (_YS <= cy + 1)
        _stamp(grid, mask, light, dark, cx, cy)
        _stamp(grid, _disk(cx - rx + 2, cap_y + 3, 2.6), light, dark, cx - rx, cap_y)
        return
    else:
        mask = _ellipse(cx, cy - 1, rx + 0.4, ry) & ((_YS <= cy + 1) | (_XS <= cx - 1))
    _stamp(grid, mask, light, dark, cx, cy)
    _stamp(grid, _rect(cx - 3, cap_y, cx + 3, cap_y + 1), light, dark, cx, cy)
    if look.hair == "long":
        x0 = pts["far_shoulder"] - 4
        y1 = min(FOOT_Y - 6, pts["torso1"] + 4)
        tail = np.zeros((CELL_H, CELL_W), dtype=bool)
        for y in range(cy, y1 + 1):
            shift = 1 if (y // 3) % 2 else 0
            left = max(0, x0 + shift)
            right = min(CELL_W, pts["far_shoulder"] + 2 + shift)
            tail[y, left:right] = True
        _stamp(grid, tail, light, dark, cx, cy, far=True)
    elif look.hair == "ponytail":
        end_x = max(3, cx - rx - 5)
        end_y = min(FOOT_Y - 8, cy + ry + 7)
        _stamp(grid, _segment(cx - rx + 1, cy, end_x, end_y, 2.1), light, dark, end_x, end_y)


def _eye_xy(pts: dict, pose: Pose) -> tuple[int, int]:
    ex = pts["head_cx"] if pose.eyes == "wide" else pts["head_cx"] + 1
    return ex, pts["head_cy"]


def _paint_eyes(grid, look: Look, pts: dict, pose: Pose, *, interior_only: bool = False) -> None:
    """Eye, brow and highlight. Interior pixels stay off the silhouette."""
    ex, ey = _eye_xy(pts, pose)
    if not (0 <= ey < CELL_H and 0 <= ex < CELL_W):
        return
    if not interior_only:
        _stamp(grid, _rect(ex - 1, ey - 1, ex + 3, ey + 2), look.skin[0], look.skin[1], ex, ey)
    brow = look.hair_c[1] if look.hair != "bald" else look.outline
    if pose.eyes == "blink":
        for x in range(ex, ex + 3):
            _put(grid, x, ey + 1, look.pupil)
        return
    if not interior_only and pose.eyes == "sad":
        for x in range(ex, ex + 3):
            _put(grid, x, ey - 1, brow)
        _put(grid, ex, ey - 2, brow)
    if pose.eyes == "sad":
        for x in range(ex, ex + 3):
            _put(grid, x, ey + 1, look.sclera)
        _put(grid, ex + 1, ey + 1, look.pupil)
        _put(grid, ex, ey + 1, look.highlight)
        return
    if not interior_only:
        for x in range(ex, ex + 3):
            _put(grid, x, ey - 2, brow)
    for x in range(ex, ex + 3):
        _put(grid, x, ey, look.sclera)
        _put(grid, x, ey + 1, look.sclera)
    _put(grid, ex + 1, ey + 1, look.pupil)
    _put(grid, ex + 2, ey + 1, look.pupil)
    if pose.eyes != "wide":
        _put(grid, ex + 1, ey, look.pupil)
    _put(grid, ex, ey, look.highlight)


def _draw_face(grid, look: Look, pts: dict, pose: Pose) -> None:
    cx, cy = pts["head_cx"], pts["head_cy"]
    face = _ellipse(cx + 2, cy + 1, max(3, look.head_rx - 2), max(3, look.head_ry - 2))
    face &= (_YS >= cy - 1) & (_XS >= cx - 1)
    _stamp(grid, face, look.skin[0], look.skin[1], cx + 2, cy)
    if look.hair in {"bald", "short", "spiky"}:
        _stamp(grid, _disk(cx - look.head_rx + 1, cy, 1.6), look.skin[0], look.skin[1], cx, cy)
    _paint_eyes(grid, look, pts, pose)
    ex, ey = _eye_xy(pts, pose)
    _put(grid, ex + 2, ey + 2, look.skin[1])
    mouth_y = ey + 4
    if pose.mouth == "open":
        _put(grid, ex, mouth_y, look.lip)
        _put(grid, ex + 1, mouth_y, look.lip)
        _put(grid, ex, mouth_y + 1, look.pupil)
        _put(grid, ex + 1, mouth_y + 1, look.pupil)
    elif pose.mouth == "sad":
        _put(grid, ex, mouth_y, look.lip)
        _put(grid, ex + 1, mouth_y + 1, look.lip)
    else:
        _put(grid, ex, mouth_y, look.lip)
        _put(grid, ex + 1, mouth_y, look.lip)
    _put(grid, ex, ey + 3, look.blush)


def _draw_clothes(grid, look: Look, pts: dict) -> None:
    cx = pts["head_cx"]
    cloth = look.under_c if look.top == "vest" else look.top_c
    torso = _trapezoid(
        pts["torso0"], pts["torso1"],
        pts["far_shoulder"] - 1, pts["near_shoulder"] + 1,
        pts["far_hip"] - 2, pts["near_hip"] + 2,
    )
    _stamp(grid, torso, cloth[0], cloth[1], cx, pts["torso0"])
    # The left strip is the far side plane, kept in the shadow tone.
    side = torso & (_XS <= pts["far_shoulder"] + 2)
    grid[side] = cloth[1]
    if look.top == "vest":
        vest = _trapezoid(
            pts["torso0"] + 1, pts["torso1"],
            pts["far_shoulder"] + 1, pts["near_shoulder"] - 1,
            pts["far_hip"], pts["near_hip"],
        )
        _stamp(grid, vest, look.top_c[0], look.top_c[1], cx, pts["torso0"])
    hem = pts["torso1"]
    if 0 <= hem < CELL_H:
        width = torso[hem]
        grid[hem, width] = look.top_c[1]
    if look.top in {"shirt", "suit", "jacket", "coat", "uniform"}:
        collar = look.under_c if look.top in {"suit", "jacket", "coat"} else look.top_c
        for side in (-2, 2):
            _put(grid, cx + side, pts["neck1"], collar[0])
            _put(grid, cx + side, pts["neck1"] - 1, collar[1])
    if look.top == "suit":
        for y in range(pts["neck1"], min(CELL_H, pts["torso0"] + max(4, (pts["torso1"] - pts["torso0"]) // 2))):
            _put(grid, cx + 1, y, look.tie_c[1] if y > pts["neck1"] + 1 else look.tie_c[0])
            _put(grid, cx + 2, y, look.tie_c[1])
    if look.top in {"shirt", "uniform", "jacket"}:
        for y in range(pts["torso0"] + 2, pts["torso1"], 3):
            _put(grid, cx + 2, y, look.top_c[1])
    if look.top == "hoodie":
        cowl = _rect(cx - 3, pts["neck0"], cx + 4, pts["neck1"] + 1)
        _stamp(grid, cowl, look.top_c[0], look.top_c[1], cx, pts["neck0"])
        pocket_y = (pts["torso0"] + pts["torso1"]) // 2
        grid[pocket_y, cx - 1:cx + 4] = look.top_c[1]
    if look.top == "sweater":
        band = _rect(pts["far_hip"], pts["torso1"] - 1, pts["near_hip"], pts["torso1"])
        grid[band] = look.top_c[1]


def _leg_mask(hip_x: int, hip_y: int, shoe_x: int, lift: int) -> np.ndarray:
    ankle_y = FOOT_Y - lift - 1
    knee_x = (hip_x + shoe_x) // 2 + (1 if shoe_x >= hip_x else -1)
    knee_y = (hip_y + ankle_y) // 2 - int(lift * 0.85)
    knee_y = min(ankle_y - 1, max(hip_y + 2, knee_y))
    return _segment(hip_x, hip_y, knee_x, knee_y, 2) | _segment(knee_x, knee_y, shoe_x, ankle_y, 2)


def _draw_lower(grid, look: Look, pts: dict, near_shoe, far_shoe, pose: Pose) -> None:
    dress = look.top == "dress"
    pants = look.bottom in {"pants", "jeans"} and not dress
    shorts = look.bottom == "shorts" and not dress
    skirt = (look.bottom in {"skirt", "long_skirt"} or dress) and not pants and not shorts
    for far, hip, shoe in ((True, pts["far_hip"], far_shoe), (False, pts["near_hip"], near_shoe)):
        if pose.sit:
            knee_x = hip + (4 if far else 7)
            knee_y = min(FOOT_Y - 8, pts["hip_y"] + 2)
            mask = _segment(hip, pts["hip_y"], knee_x, knee_y, 2) | _segment(knee_x, knee_y, shoe[0], FOOT_Y - 2, 2)
            cloth = look.skin if not pants else look.bot_c
            _stamp(grid, mask, cloth[0], cloth[1], hip, pts["hip_y"], far)
            continue
        mask = _leg_mask(hip, pts["hip_y"], shoe[0], shoe[1])
        if pants:
            _stamp(grid, mask, look.bot_c[0], look.bot_c[1], hip, pts["hip_y"], far)
        elif shorts:
            cut = pts["hip_y"] + max(3, (FOOT_Y - shoe[1] - pts["hip_y"]) // 3)
            _stamp(grid, mask & (_YS <= cut), look.bot_c[0], look.bot_c[1], hip, pts["hip_y"], far)
            _stamp(grid, mask & (_YS > cut), look.skin[0], look.skin[1], hip, pts["hip_y"], far)
        else:
            _stamp(grid, mask, look.skin[0], look.skin[1], hip, pts["hip_y"], far)
    if look.bottom == "jeans" and pants:
        seam_x = pts["near_hip"]
        for y in range(pts["leg0"], FOOT_Y - 4):
            _put(grid, seam_x, y, look.bot_c[0])
    if skirt or dress:
        hem = FOOT_Y - 5 if (dress and look.bottom == "long_skirt") or look.bottom == "long_skirt" else (
            pts["leg0"] + max(4, (FOOT_Y - 4 - pts["leg0"]) // 2)
        )
        color = look.top_c if dress else look.bot_c
        flare = 3 if look.bottom != "long_skirt" else 2
        mask = _trapezoid(pts["hip_y"], hem, pts["far_hip"] - 1, pts["near_hip"] + 1,
                          pts["far_hip"] - flare, pts["near_hip"] + flare)
        _stamp(grid, mask, color[0], color[1], pts["head_cx"], pts["hip_y"])
    if look.top == "coat":
        hem = pts["leg0"] + max(3, (FOOT_Y - pts["leg0"]) // 3)
        mask = _trapezoid(pts["torso1"] - 1, hem, pts["far_shoulder"], pts["near_shoulder"],
                          pts["far_hip"] - 2, pts["near_hip"] + 2)
        _stamp(grid, mask, look.top_c[0], look.top_c[1], pts["head_cx"], pts["torso1"])
    _draw_shoe(grid, look, far_shoe[0], far_shoe[1], True)
    _draw_shoe(grid, look, near_shoe[0], near_shoe[1], False)


def _draw_accessory(grid, look: Look, pts: dict, pose: Pose, phase: str) -> None:
    kind = look.accessory
    cx, cy, rx = pts["head_cx"], pts["head_cy"], look.head_rx
    if phase == "back" and kind == "backpack":
        pack = _rect(pts["far_shoulder"] - 6, pts["shoulder_y"], pts["far_shoulder"] - 1, pts["torso1"])
        _stamp(grid, pack, look.accent_c[0], look.accent_c[1], pts["far_shoulder"], pts["shoulder_y"], far=True)
        for y in range(pts["shoulder_y"], pts["torso1"], 2):
            _put(grid, pts["near_shoulder"] - 1, y, look.accent_c[1])
        return
    if phase == "head" and kind == "cap":
        crown = _ellipse(cx, cy - 2, rx + 0.4, look.head_ry) & (_YS <= cy - 1)
        _stamp(grid, crown, look.accent_c[0], look.accent_c[1], cx, cy)
        return
    if phase == "head" and kind == "helmet":
        shell = _ellipse(cx, cy, rx + 1.3, look.head_ry + 0.6)
        _stamp(grid, shell, look.accent_c[0], look.accent_c[1], cx, cy)
        opening = _ellipse(cx + 2, cy + 1, max(2, rx - 2), max(2, look.head_ry - 3)) & (_YS >= cy - 1)
        _stamp(grid, opening, look.skin[0], look.skin[1], cx, cy)
        return
    if phase == "head" and kind == "headphones":
        band = _ellipse(cx, cy - 1, rx + 0.8, look.head_ry) & (_YS <= cy - 3)
        grid[band] = look.outline
        _stamp(grid, _disk(cx - rx + 1, cy + 1, 2.0), look.accent_c[1], look.accent_c[1], cx, cy, far=True)
        return
    if phase == "front" and kind == "scarf":
        wrap = _rect(cx - 3, pts["neck0"] - 1, cx + 4, pts["neck1"] + 2)
        _stamp(grid, wrap, look.accent_c[0], look.accent_c[1], cx, pts["neck0"])
        tail = _rect(cx + 2, pts["neck1"], cx + 3, min(CELL_H - 1, pts["torso0"] + 6))
        grid[tail] = look.accent_c[1]
        return
    if phase == "front" and kind == "cap":
        brim = cy - 2
        grid[brim, cx + 2:min(CELL_W, cx + rx + 4)] = look.accent_c[1]
        return
    if phase == "front" and kind == "headphones":
        _stamp(grid, _disk(cx + rx - 1, cy + 2, 2.0), look.accent_c[0], look.accent_c[1], cx, cy)
        return
    if phase == "front" and kind == "mask":
        ex, ey = _eye_xy(pts, pose)
        mask = _rect(ex, ey + 3, ex + 3, min(CELL_H - 1, ey + look.head_ry - 1))
        _stamp(grid, mask, look.under_c[0], look.under_c[1], cx, cy)
        return
    if phase == "front" and kind == "glasses":
        ex, ey = _eye_xy(pts, pose)
        for x in range(ex - 1, ex + 4):
            _put(grid, x, ey - 1, look.outline)
            _put(grid, x, ey + 2, look.outline)
        for y in (ey, ey + 1):
            _put(grid, ex - 1, y, look.outline)
            _put(grid, ex + 3, y, look.outline)


def _draw_frame(look: Look, pose: Pose) -> np.ndarray:
    grid = np.full((CELL_H, CELL_W), -1, dtype=np.int16)
    pts = _points(look, pose)
    near_shoe, far_shoe = _resolve_shoes(pose)
    if pose.sit:
        near_shoe = (_cover_anchor(pts["near_hip"] + 1, 0, False), 0)
        far_shoe = (min(pts["far_hip"] + 1, near_shoe[0] - 6), 0)
    _draw_accessory(grid, look, pts, pose, "back")
    near_hand, far_hand = _hands(look, pose, pts)
    _draw_arm(grid, look, (pts["far_shoulder"], pts["shoulder_y"]), far_hand, True, look.top_c)
    if look.hair == "long":
        _draw_hair_back_only(grid, look, pts)
    _draw_lower(grid, look, pts, near_shoe, far_shoe, pose)
    _draw_clothes(grid, look, pts)
    cx, cy = pts["head_cx"], pts["head_cy"]
    _stamp(
        grid,
        _rect(cx - 2, cy + look.head_ry - 3, cx + 3, pts["torso0"] + 1),
        look.skin[0], look.skin[1], cx, cy,
    )
    if look.top == "hoodie":
        cowl = _rect(cx - 3, pts["neck0"], cx + 4, pts["neck1"] + 2)
        _stamp(grid, cowl, look.top_c[0], look.top_c[1], cx, pts["neck0"])
    _stamp(grid, _ellipse(cx, cy, look.head_rx, look.head_ry), look.skin[0], look.skin[1], cx, cy)
    if look.hair != "long":
        _draw_hair(grid, look, pts)
    else:
        _draw_hair_front(grid, look, pts)
    _draw_accessory(grid, look, pts, pose, "head")
    _draw_arm(grid, look, (pts["near_shoulder"], pts["shoulder_y"]), near_hand, False, look.top_c)
    _draw_face(grid, look, pts, pose)
    _draw_accessory(grid, look, pts, pose, "front")
    # Keep the highlight in front of glasses without repainting the frame.
    _paint_eyes(grid, look, pts, pose, interior_only=True)
    return _finalize(grid, look, pose)


def _draw_hair_back_only(grid, look: Look, pts: dict) -> None:
    """Long hair behind the torso. The front cap is drawn later."""
    saved = look.hair
    # Draw only the tail here by calling the long branch's tail through a narrowed path.
    cx, cy = pts["head_cx"], pts["head_cy"]
    light, dark = look.hair_c
    x0 = pts["far_shoulder"] - 4
    y1 = min(FOOT_Y - 6, pts["torso1"] + 4)
    tail = np.zeros((CELL_H, CELL_W), dtype=bool)
    for y in range(cy, y1 + 1):
        shift = 1 if (y // 3) % 2 else 0
        tail[y, max(0, x0 + shift):min(CELL_W, pts["far_shoulder"] + 2 + shift)] = True
    _stamp(grid, tail, light, dark, cx, cy, far=True)
    del saved


def _draw_hair_front(grid, look: Look, pts: dict) -> None:
    cx, cy, rx, ry = pts["head_cx"], pts["head_cy"], look.head_rx, look.head_ry
    light, dark = look.hair_c
    mask = _ellipse(cx, cy - 1, rx + 0.4, ry) & ((_YS <= cy + 1) | (_XS <= cx - 1))
    _stamp(grid, mask, light, dark, cx, cy)
    cap_y = cy - ry
    _stamp(grid, _rect(cx - 3, cap_y, cx + 3, cap_y + 1), light, dark, cx, cy)


def _finalize(grid: np.ndarray, look: Look, pose: Pose) -> np.ndarray:
    grid[:look.top_row, :] = -1
    grid[FOOT_Y + 1:, :] = -1
    if not pose.sit and not np.any(grid[look.top_row] >= 0):
        color = look.skin[0] if look.hair == "bald" else look.hair_c[0]
        x = look.head_cx
        grid[look.top_row, max(0, x - 2):min(CELL_W, x + 3)] = color
    if grid[FOOT_Y, FOOT_X] < 0:
        grid[FOOT_Y, FOOT_X - 2:FOOT_X + 3] = look.shoe_c[1]
        grid[FOOT_Y - 1, FOOT_X - 1:FOOT_X + 2] = look.shoe_c[1]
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
    if not pose.sit:
        if int(ys.min()) != look.top_row:
            raise RuntimeError(f"height top {int(ys.min())} != {look.top_row}")
    if np.any(grid[_edge_mask(opaque)] != look.outline):
        raise RuntimeError("silhouette is missing the 1px outline")
    if pose.eyes != "blink" and not np.any(grid == look.highlight):
        raise RuntimeError("eye highlight missing")


def _poses(look: Look) -> list[tuple[str, list[Pose]]]:
    far = look.far_hip
    idle = [
        Pose(near_shoe=(24, 0), far_shoe=(far, 0)),
        Pose(near_shoe=(24, 0), far_shoe=(far, 0), eyes="blink", shoulder_dy=-1),
    ]
    walk_feet = [(27, 0, 16, 0, -2), (25, 0, 18, 2, -1), (24, 0, 22, 3, 0),
                 (21, 0, 30, 0, 2), (28, 3, 24, 0, 1), (22, 3, 24, 0, 0)]
    walk = [
        Pose(near_shoe=(a, b), far_shoe=(c, d), arm_swing=s)
        for a, b, c, d, s in walk_feet
    ]
    run_feet = [(27, 0, 13, 2, -3), (25, 0, 16, 4, -2), (24, 0, 28, 5, 0),
                (21, 0, 32, 2, 3), (30, 4, 24, 0, 2), (18, 5, 24, 0, 0)]
    run = [
        Pose(near_shoe=(a, b), far_shoe=(c, d), arm_swing=s, lean=2)
        for a, b, c, d, s in run_feet
    ]
    reach = [
        Pose(near_shoe=(24, 0), far_shoe=(far, 0),
             near_hand=(look.near_shoulder + 9, look.shoulder_y + 7), lean=1),
        Pose(near_shoe=(24, 0), far_shoe=(far, 0),
             near_hand=(look.near_shoulder + 12, look.shoulder_y + 4), lean=1),
    ]
    use = [
        Pose(near_shoe=(24, 0), far_shoe=(far, 0),
             near_hand=(look.near_shoulder + 11, look.shoulder_y + 6), lean=1),
        Pose(near_shoe=(24, 0), far_shoe=(far, 0),
             near_hand=(look.near_shoulder + 11, look.shoulder_y + 3), lean=1),
    ]
    react = [
        Pose(near_shoe=(24, 0), far_shoe=(far, 0), eyes="wide", lean=-1),
        Pose(near_shoe=(24, 0), far_shoe=(far, 0), eyes="wide", mouth="open", lean=-1,
             near_hand=(look.near_shoulder + 2, look.shoulder_y - 4),
             far_hand=(look.far_shoulder - 2, look.shoulder_y - 3)),
    ]
    sit = [Pose(sit=True, near_shoe=(24, 0), far_shoe=(far, 0),
                near_hand=(look.near_hip + 4, 52), far_hand=(look.far_hip, 53))]
    talk = [
        Pose(near_shoe=(24, 0), far_shoe=(far, 0), mouth="closed"),
        Pose(near_shoe=(24, 0), far_shoe=(far, 0), mouth="open"),
    ]
    phone = [
        Pose(near_shoe=(24, 0), far_shoe=(far, 0),
             near_hand=(look.head_cx + look.head_rx + 1, look.head_cy + 1)),
        Pose(near_shoe=(24, 0), far_shoe=(far, 0),
             near_hand=(look.head_cx + look.head_rx + 1, look.head_cy)),
    ]
    drink = [
        Pose(near_shoe=(24, 0), far_shoe=(far, 0),
             near_hand=(look.near_shoulder + 4, look.shoulder_y + 8)),
        Pose(near_shoe=(24, 0), far_shoe=(far, 0),
             near_hand=(look.head_cx + look.head_rx - 1, look.head_cy + 4)),
    ]
    wave_x = look.head_cx + look.head_rx + 2
    wave = [
        Pose(near_shoe=(24, 0), far_shoe=(far, 0),
             near_hand=(wave_x, look.head_cy - 2)),
        Pose(near_shoe=(24, 0), far_shoe=(far, 0),
             near_hand=(wave_x + 1, look.head_cy + 2)),
    ]
    sad = [
        Pose(near_shoe=(24, 0), far_shoe=(far, 0), eyes="sad", mouth="sad", shoulder_dy=1),
        Pose(near_shoe=(24, 0), far_shoe=(far, 0), eyes="sad", mouth="sad", shoulder_dy=2,
             near_hand=(look.near_shoulder - 1, look.torso1 + 4)),
    ]
    groups = {
        "idle": idle, "walk": walk, "reach": reach, "use": use, "react": react, "sit": sit,
        "talk": talk, "phone": phone, "drink": drink, "wave": wave, "sad": sad, "run": run,
    }
    return [(name, groups[name]) for name in ACTION_ORDER]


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
    }[name]
    meta = {"row": row, **spec}
    if name in HAND_ACTIONS:
        hands = []
        for pose in poses:
            target = pose.near_hand if pose.near_hand is not None else (look.near_shoulder, look.torso1)
            hands.append(list(_clamp_hand(target[0], target[1], look.top_row)))
        meta["hand"] = hands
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
    sheet = Image.new("RGBA", (CELL_W * SHEET_COLS, CELL_H * len(ACTION_ORDER)), (0, 0, 0, 0))
    outline = palette.role("outline")[:3]
    background = Image.new("RGBA", sheet.size, (*outline, 0))
    sheet = background
    for row, cells in enumerate(frames):
        for column, grid in enumerate(cells):
            sheet.paste(_grid_image(grid, palette), (column * CELL_W, row * CELL_H))
    return sheet


def _shadow_width(grid: np.ndarray) -> int:
    cols = np.flatnonzero((grid[FOOT_Y - 4:FOOT_Y + 1] >= 0).any(axis=0))
    if cols.size == 0:
        return 20
    return int(max(12, min(32, int(cols[-1] - cols[0] + 1))))


def _default_tags(persona: dict) -> list[str]:
    gender = _choice(persona, "gender", ("m", "f"), None)
    age = _choice(persona, "age", AGES, None)
    top = _choice(persona, "top", TOPS, "shirt")
    return [GENDER_ZH[gender], AGE_ZH[age], TOP_ZH[top]]


def render_frames(persona: dict) -> tuple[Look, list[list[np.ndarray]], dict]:
    """Draw every action. Used by ``build_character`` and the tests."""
    palette = _palette()
    look = build_look(persona, palette)
    frames: list[list[np.ndarray]] = []
    actions = {}
    for row, (name, poses) in enumerate(_poses(look)):
        drawn = [_draw_frame(look, pose) for pose in poses]
        frames.append(drawn)
        actions[name] = _action_meta(name, row, poses, look)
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
    (destination / "character.json").write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (destination / "source.json").write_text(
        json.dumps(source, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    sheet.save(destination / "sheet.png")
    preview.save(destination / "preview.png")
    return document


LIBRARY_CHARACTERS = (
    {
        "char_id": "office_worker_m",
        "name": "男职员",
        "tags": ["男", "青年", "衬衫"],
        "persona": {
            "gender": "m", "age": "adult", "build": "regular", "skin": "light",
            "hair_style": "short", "hair_color": "black",
            "top": "shirt", "top_color": "sky", "bottom": "pants", "bottom_color": "navy",
            "shoes_color": "black", "accessory": "none",
        },
    },
    {
        "char_id": "office_worker_f",
        "name": "女职员",
        "tags": ["女", "青年", "衬衫"],
        "persona": {
            "gender": "f", "age": "adult", "build": "slim", "skin": "light",
            "hair_style": "bob", "hair_color": "black",
            "top": "shirt", "top_color": "white", "bottom": "skirt", "bottom_color": "navy",
            "shoes_color": "black", "accessory": "none",
        },
    },
    {
        "char_id": "office_boss",
        "name": "老板",
        "tags": ["男", "青年", "西装"],
        "persona": {
            "gender": "m", "age": "adult", "build": "regular", "skin": "light",
            "hair_style": "short", "hair_color": "black",
            "top": "suit", "top_color": "navy", "bottom": "pants", "bottom_color": "navy",
            "shoes_color": "black", "accessory": "glasses",
        },
    },
    {
        "char_id": "boss_m",
        "name": "男老板",
        "tags": ["男", "壮", "西装"],
        "persona": {
            "gender": "m", "age": "adult", "build": "heavy", "skin": "tan",
            "hair_style": "short", "hair_color": "brown",
            "top": "suit", "top_color": "black", "bottom": "pants", "bottom_color": "black",
            "shoes_color": "brown", "accessory": "none",
        },
    },
    {
        "char_id": "student_f",
        "name": "女学生",
        "tags": ["女", "少年", "制服"],
        "persona": {
            "gender": "f", "age": "teen", "build": "slim", "skin": "light",
            "hair_style": "ponytail", "hair_color": "black",
            "top": "uniform", "top_color": "white", "bottom": "skirt", "bottom_color": "navy",
            "shoes_color": "brown", "accessory": "backpack",
        },
    },
    {
        "char_id": "clerk_f",
        "name": "女店员",
        "tags": ["女", "青年", "背心"],
        "persona": {
            "gender": "f", "age": "adult", "build": "regular", "skin": "light",
            "hair_style": "bun", "hair_color": "brown",
            "top": "vest", "top_color": "red", "bottom": "pants", "bottom_color": "beige",
            "shoes_color": "white", "accessory": "none",
        },
    },
    {
        "char_id": "elder_m",
        "name": "老人",
        "tags": ["男", "老年", "毛衣"],
        "persona": {
            "gender": "m", "age": "senior", "build": "slim", "skin": "tan",
            "hair_style": "bald", "hair_color": "silver",
            "top": "sweater", "top_color": "brown", "bottom": "pants", "bottom_color": "gray",
            "shoes_color": "brown", "accessory": "glasses",
        },
    },
)


def build_library(library_dir: Path | None = None) -> list[dict]:
    """Write the seven starter characters under ``library/characters``."""
    root = Path(library_dir) if library_dir is not None else LIBRARY_DIR
    written = []
    for entry in LIBRARY_CHARACTERS:
        document = build_character(
            entry["persona"], root / entry["char_id"],
            name=entry["name"], char_id=entry["char_id"], tags=list(entry["tags"]),
        )
        written.append(document)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a deterministic pixel character pack.")
    parser.add_argument("--persona", type=Path, help="persona JSON file")
    parser.add_argument("--out", type=Path, help="output directory")
    parser.add_argument("--name", default="", help="display name")
    parser.add_argument("--char-id", default=None, help="override the content hash id")
    parser.add_argument("--tags", default="", help="comma-separated tags")
    parser.add_argument("--library", action="store_true", help="write the seven starter characters")
    args = parser.parse_args(argv)
    if args.library:
        written = build_library()
        print(json.dumps(
            [{"char_id": item["char_id"], "name": item["name"], "height_px": item["height_px"]} for item in written],
            ensure_ascii=False,
        ))
        return 0
    if args.persona is None or args.out is None:
        parser.error("--persona and --out are required unless --library is set")
    persona = json.loads(args.persona.read_text(encoding="utf-8"))
    tags = [part.strip() for part in args.tags.split(",") if part.strip()] or None
    document = build_character(persona, args.out, name=args.name, char_id=args.char_id, tags=tags)
    print(json.dumps({"char_id": document["char_id"], "out": str(args.out), "height_px": document["height_px"]},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
