#!/usr/bin/env python3
"""Composite open-source LPC layers into 64x76 pixel characters with per-character 48-color palettes.

Armored Ming / Qing soldiers get a deterministic Chinese armor detailing pass (甲钉 stud grid, 镶边 trim,
对襟 seam, 束甲绊带 sash, 护心镜 chest mirror, 铁臂手 banded sleeves) plus a procedurally painted helmet
(明 钵胄 / 清 骁骑胄 with 盔枪 spire, 红缨 tassel and 顿项/护耳 flaps) anchored to the per-frame head box.

Weapons are baked per frame into ``variants/<prop_id>.png`` sheets with the exact grid of ``sheet.png``:
the weapon is placed from the detected hand pixels and the gripping hand is repainted over the grip,
so the saber / rifle is held in every frame. Rifle actions use a shouldered two-handed stance.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from pixelize import Palette, add_outline, quantize  # noqa: E402

ROOT = PIPELINE.parent
CACHE = PIPELINE / ".cache" / "opensource_lpc"
SPRITES = CACHE / "spritesheets"
LIBRARY = ROOT / "library"
DEBUG_DIR = ROOT / "output" / "char_debug"
CREATED_AT = "2026-12-04T00:00:00Z"

CELL_W = 64
CELL_H = 76
SRC_CELL = 64
FOOT_X = 32
FOOT_Y = 72
CONTENT_BOTTOM = FOOT_Y - 1  # raw content bottom; the 1px outline lands on FOOT_Y
CONTENT_TOP_MIN = 6  # idle outline top >= 5 keeps height_px <= 68
OUTLINE_RGB = (0x1A, 0x10, 0x24)
VIEWS = ("front", "side", "back")

# LPC standard rows: 0=up(back), 1=left, 2=down(front), 3=right(side)
LPC_ROW = {"back": 0, "front": 2, "side": 3}

# Shared detail colors (exact values so they survive palette building untouched)
BRASS = (232, 192, 88)
BRASS_DK = (164, 118, 50)
STEEL_HI = (238, 244, 250)  # #eef4fa polished spine
STEEL = (154, 168, 184)  # #9aa8b8 steel belly
STEEL_DK = (96, 104, 120)
IRON = (68, 74, 90)
IRON_DK = (40, 42, 56)
TASSEL = (222, 38, 38)
TASSEL_DK = (138, 22, 32)
WOOD_HI = (178, 118, 64)
WOOD = (128, 80, 44)
WOOD_DK = (82, 50, 30)
POLYMER = (46, 48, 56)
POLYMER_HI = (78, 82, 94)
FLASH_CORE = (255, 250, 214)
FLASH_MID = (255, 206, 74)
FLASH_OUT = (240, 116, 36)
SABER_GUARD = (240, 202, 100)  # #f0ca64 圆盘护手
FIST_KNUCKLE = (232, 184, 138)  # #e8b88a
FIST_SHADE = (201, 147, 102)  # #c99366
FIST_PATTERN = ("KKKK", "KSKS", "KKKK", "SSSS")
OUTLINE_LUM = 38.0  # below this a pixel reads as line art (#1a1024 is ~21), not as armor / cloth

DETAIL_COLORS = [BRASS, BRASS_DK, STEEL_HI, STEEL, STEEL_DK, IRON, IRON_DK, TASSEL, TASSEL_DK]
WEAPON_COLORS = {
    "ming_saber": [STEEL_HI, STEEL, STEEL_DK, BRASS, BRASS_DK, TASSEL, TASSEL_DK, IRON_DK,
                   SABER_GUARD, FIST_KNUCKLE, FIST_SHADE],
    "matchlock_gun": [WOOD_HI, WOOD, WOOD_DK, IRON, IRON_DK, STEEL_DK, STEEL, BRASS, BRASS_DK,
                      FLASH_CORE, FLASH_MID, FLASH_OUT],
    "assault_rifle": [POLYMER, POLYMER_HI, IRON, IRON_DK, STEEL_DK, STEEL, TASSEL, BRASS, BRASS_DK,
                      FLASH_CORE, FLASH_MID, FLASH_OUT],
}
GUN_PROPS = ("assault_rifle", "matchlock_gun")

NAVY = [(24, 26, 44), (38, 42, 68), (56, 62, 94), (80, 88, 124)]
BOOT = [(30, 24, 30), (54, 40, 38), (80, 60, 50), (108, 84, 68)]
IRON_RAMP = [IRON_DK, IRON, STEEL_DK, STEEL]

ARMOR_STYLES = {
    # 明末边军 crimson 布面甲: dark slate edging, navy sash, round 钵胄 with red tassel
    "ming": {
        "cloth": [(92, 16, 26), (150, 28, 36), (196, 46, 46), (226, 92, 76)],
        "trim": NAVY[1],
        "stud": BRASS,
        "sash": NAVY[2],
        "sash_dk": NAVY[0],
        "helmet": "ming",
        "front_flap": False,
    },
    # 镶黄旗: rich yellow satin armor with crimson borders and brass studs
    "qing_yellow": {
        "cloth": [(146, 96, 18), (204, 152, 30), (240, 198, 62), (252, 232, 132)],
        "trim": (196, 30, 36),
        "stud": BRASS_DK,
        "sash": IRON_DK,
        "sash_dk": IRON_DK,
        "helmet": "qing",
        "front_flap": True,
    },
    # 正蓝旗: deep blue armor with black velvet edging and brass studs
    "qing_blue": {
        "cloth": [(18, 24, 58), (32, 48, 106), (52, 78, 148), (94, 124, 190)],
        "trim": (26, 26, 40),
        "stud": BRASS,
        "sash": IRON_DK,
        "sash_dk": IRON_DK,
        "helmet": "qing",
        "front_flap": True,
    },
}

_ARMOR_LAYERS = [
    "body/bodies/male",
    "legs/pants/male",
    "feet/boots/basic/male",
    "torso/clothes/longsleeve/longsleeve/male",
    "legs/skirts/legion/male",
    "torso/armour/plate/male",
]

CHARACTER_RECIPES = {
    "ming_soldier": {
        "title": "明末边军",
        "persona": {"age": "adult", "gender": "m", "build": "regular"},
        "style": "ming",
        "layers": _ARMOR_LAYERS + ["head/heads/human/male"],
        "tint": {
            "torso/clothes/longsleeve/longsleeve/male": IRON_RAMP,
            "legs/skirts/legion/male": ARMOR_STYLES["ming"]["cloth"],
            "torso/armour/plate/male": ARMOR_STYLES["ming"]["cloth"],
            "legs/pants/male": NAVY,
            "feet/boots/basic/male": BOOT,
        },
        "variants": ["ming_saber", "matchlock_gun"],
    },
    "qing_bannerman": {
        "title": "清初八旗甲兵（镶黄旗）",
        "persona": {"age": "adult", "gender": "m", "build": "heavy"},
        "style": "qing_yellow",
        "layers": _ARMOR_LAYERS + ["shoulders/pauldrons/male", "head/heads/human/male"],
        "tint": {
            "torso/clothes/longsleeve/longsleeve/male": IRON_RAMP,
            "legs/skirts/legion/male": ARMOR_STYLES["qing_yellow"]["cloth"],
            "torso/armour/plate/male": ARMOR_STYLES["qing_yellow"]["cloth"],
            "shoulders/pauldrons/male": ARMOR_STYLES["qing_yellow"]["cloth"],
            "legs/pants/male": NAVY,
            "feet/boots/basic/male": BOOT,
        },
        "variants": ["matchlock_gun", "ming_saber"],
    },
    "ming_raider": {
        "title": "清军正蓝旗鸟铳甲兵",
        "persona": {"age": "adult", "gender": "m", "build": "heavy"},
        "style": "qing_blue",
        "layers": _ARMOR_LAYERS + ["shoulders/pauldrons/male", "head/heads/human/male"],
        "tint": {
            "torso/clothes/longsleeve/longsleeve/male": IRON_RAMP,
            "legs/skirts/legion/male": ARMOR_STYLES["qing_blue"]["cloth"],
            "torso/armour/plate/male": ARMOR_STYLES["qing_blue"]["cloth"],
            "shoulders/pauldrons/male": ARMOR_STYLES["qing_blue"]["cloth"],
            "legs/pants/male": NAVY,
            "feet/boots/basic/male": BOOT,
        },
        "variants": ["matchlock_gun", "ming_saber"],
    },
    "apoc_survivor": {
        "title": "废土幸存者",
        "persona": {"age": "adult", "gender": "m", "build": "regular"},
        "layers": [
            "body/bodies/male",
            "legs/pants/male",
            "feet/boots/basic/male",
            "torso/clothes/longsleeve/longsleeve/male",
            "torso/armour/leather/male",
            "head/heads/human/male",
            "hair/parted/adult",
            "facial/glasses/shades/adult",
        ],
        "tint": {
            "torso/clothes/longsleeve/longsleeve/male": (108, 124, 86),
            "torso/armour/leather/male": (146, 102, 66),
            "legs/pants/male": (72, 78, 88),
            "feet/boots/basic/male": BOOT,
            "hair/parted/adult": (110, 74, 48),
        },
        "variants": ["assault_rifle"],
    },
    "apoc_raider": {
        "title": "废土掠夺者",
        "persona": {"age": "adult", "gender": "m", "build": "heavy"},
        "layers": [
            "body/bodies/male",
            "legs/pants/male",
            "feet/boots/basic/male",
            "torso/clothes/longsleeve/longsleeve/male",
            "torso/armour/leather/male",
            "head/heads/human/male",
            "facial/masks/plain/adult",
            "hat/cloth/hood/adult",
        ],
        "tint": {
            "torso/clothes/longsleeve/longsleeve/male": (70, 66, 72),
            "torso/armour/leather/male": (132, 68, 52),
            "hat/cloth/hood/adult": (76, 68, 72),
            "facial/masks/plain/adult": (184, 72, 64),
            "legs/pants/male": (58, 54, 62),
            "feet/boots/basic/male": BOOT,
        },
        "variants": ["assault_rifle"],
    },
    "raincoat_biker": {
        "title": "雨衣机车手",
        "persona": {"age": "adult", "gender": "f", "build": "slim"},
        "layers": [
            "body/bodies/female",
            "legs/pants/thin",
            "feet/boots/basic/thin",
            "torso/clothes/longsleeve/longsleeve/female",
            "head/heads/human/female",
            "hair/bob/adult",
        ],
        "tint": {
            "torso/clothes/longsleeve/longsleeve/female": (232, 186, 68),
            "legs/pants/thin": (48, 58, 86),
            "feet/boots/basic/thin": (56, 46, 48),
            "hair/bob/adult": (44, 40, 52),
        },
    },
}

# Map our contract actions onto LPC animation files + frame indices
ACTION_MAP = [
    # (name, lpc_anim, frame_indices, fps, loop, stride_px, pin_foot)
    ("idle", "idle", [0, 1], 3, True, None, True),
    ("walk", "walk", [1, 2, 3, 4, 5, 6, 7, 8], 10, True, 4, True),
    ("run", "run", [0, 1, 2, 3, 4, 5, 6, 7], 14, True, 6, True),
    ("reach", "thrust", [0, 2, 4], 8, False, None, True),
    ("use", "thrust", [1, 3, 5], 8, False, None, True),
    ("react", "hurt", [0, 1, 0], 8, False, None, True),
    ("sit", "sit", [0, 1], 2, True, None, True),
    # LPC full-draw frames: support arm level at shoulder height, trigger hand tucked at the cheek
    ("aim", "shoot", [5, 6], 6, False, None, True),
    ("shoot", "shoot", [6, 6, 6, 6], 14, True, None, True),
    ("aim_rifle", "shoot", [5, 6], 6, False, None, True),
    ("shoot_rifle", "shoot", [6, 6, 6, 6], 14, True, None, True),
    # 高举过顶 overhead raise (arm up) -> forward-down cut -> low follow-through -> back to forward guard
    ("slash", "slash", [5, 4, 3, 3, 2, 4], 14, False, None, True),
    ("hit", "hurt", [1, 2, 1], 12, False, None, True),
    ("die", "hurt", [0, 1, 2, 3, 4, 5], 10, False, None, True),
    ("ride", "sit", [1, 2], 6, True, 8, False),
]
RIFLE_ACTIONS = ("aim", "shoot", "aim_rifle", "shoot_rifle")
# Side-view slash blade angle per column (deg, screen space, +down) and fit direction if the tip would leave
# the cell: raised over the helmet, cutting forward-down, following through low, back up to guard.
SLASH_SIDE_BLADE = [(-110.0, -1), (58.0, 1), (52.0, 1), (64.0, 1), (42.0, 1), (-60.0, -1)]
ATTACK_ACTIONS = ("slash", "reach", "use")
RECOIL = {"shoot": [0, 2, 0, 0], "shoot_rifle": [0, 2, 0, 0]}  # px the leaning torso + head + rifle kick back
MUZZLE_RISE_DEG = -2.5  # recoil-frame barrel tilt (~1px muzzle rise over the rifle length)
RAIL_FROM_HEAD_TOP = 15  # LPC head: eye occupies head-top +14..+16; the top rail runs on its center row
FLASH_FRAME = 1
BOLT_FRAME = 2

CAT_NONE, CAT_BODY, CAT_HEAD, CAT_HAIR, CAT_CLOTH, CAT_ARMOR, CAT_SKIRT, CAT_LEGS, CAT_FEET, CAT_GLOVE = range(10)

# Rows 0..32 (head) stay 1:1; rows 33..63 stretch to 43px for 64x76 warrior proportions.
_ROW_MAP = np.array([y if y < 33 else min(63, 33 + int((y - 33 + 0.5) * 31 / 43)) for y in range(CELL_H)])


# ----------------------------------------------------------------------------------------------
# Layer loading, ramp tinting, compositing
# ----------------------------------------------------------------------------------------------

def _lum(rgb: np.ndarray) -> np.ndarray:
    rgb = rgb.astype(np.float32)
    return 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]


def _as_ramp(tint) -> list[tuple[int, int, int]]:
    if isinstance(tint, list):
        return [tuple(int(c) for c in rgb) for rgb in tint]
    r, g, b = tint
    shade = lambda k, add=0: tuple(int(min(255, max(0, c * k + add))) for c in (r, g, b))  # noqa: E731
    return [shade(0.42), shade(0.7), shade(1.0), shade(1.16, 14)]


def _load_lpc_anim(layer: str, anim: str) -> Image.Image | None:
    p = SPRITES / layer / f"{anim}.png"
    if not p.is_file():
        # Graceful fallbacks if a specific garment lacks idle/run/sit
        for fb in {"idle": ["walk"], "run": ["walk"], "sit": ["idle", "walk"], "hurt": ["walk"]}.get(anim, ["walk"]):
            p2 = SPRITES / layer / f"{fb}.png"
            if p2.is_file():
                p = p2
                break
        else:
            return None
    with Image.open(p) as im:
        im.load()
        return im.convert("RGBA")


_STATS: dict[str, tuple[float, float]] = {}
_SHEETS: dict[tuple, np.ndarray | None] = {}


def _layer_stats(layer: str) -> tuple[float, float]:
    if layer not in _STATS:
        im = _load_lpc_anim(layer, "walk")
        lo, hi = 60.0, 200.0
        if im is not None:
            arr = np.asarray(im)
            lum = _lum(arr[..., :3])
            sel = (arr[..., 3] > 0) & (lum >= 40)
            if sel.sum() > 20:
                lo, hi = float(np.percentile(lum[sel], 8)), float(np.percentile(lum[sel], 92))
        _STATS[layer] = (lo, max(lo + 1.0, hi))
    return _STATS[layer]


def _ramp_tint(arr: np.ndarray, ramp: list[tuple[int, int, int]], stats: tuple[float, float]) -> np.ndarray:
    """Snap a layer's shading onto a fixed dark->light ramp (clean pixel-art tones, bounded palette)."""
    out = arr.copy()
    mask = arr[..., 3] > 0
    lum = _lum(arr[..., :3])
    lo, hi = stats
    t = np.clip((lum - lo) / (hi - lo), 0.0, 0.999)
    n = len(ramp)
    idx = np.where(lum < 40, 0, 1 + np.minimum((t * (n - 1)).astype(int), n - 2))
    pal = np.array(ramp, dtype=np.uint8)
    out[..., :3] = np.where(mask[..., None], pal[idx], 0)
    return out


def _layer_sheet(layer: str, anim: str, tint) -> np.ndarray | None:
    key = (layer, anim, None if tint is None else tuple(_as_ramp(tint)))
    if key not in _SHEETS:
        im = _load_lpc_anim(layer, anim)
        if im is None:
            _SHEETS[key] = None
        else:
            arr = np.asarray(im).copy()
            # Binary alpha up front so tint ramps never blend with transparency
            arr[..., 3] = np.where(arr[..., 3] >= 128, 255, 0)
            if tint is not None:
                arr = _ramp_tint(arr, _as_ramp(tint), _layer_stats(layer))
            _SHEETS[key] = arr
    return _SHEETS[key]


def _layer_category(layer: str) -> int:
    if layer.startswith("body/"):
        return CAT_BODY
    if layer.startswith("head/"):
        return CAT_HEAD
    if layer.startswith(("hair/", "facial/", "hat/")):
        return CAT_HAIR
    if layer.startswith("arms/hands"):
        return CAT_GLOVE
    if layer.startswith("legs/skirts"):
        return CAT_SKIRT
    if layer.startswith(("torso/armour", "shoulders/", "arms/")):
        return CAT_ARMOR
    if layer.startswith("torso/"):
        return CAT_CLOTH
    if layer.startswith("legs/"):
        return CAT_LEGS
    if layer.startswith("feet/"):
        return CAT_FEET
    return CAT_HAIR


def _shift(a: np.ndarray, dx: int, dy: int) -> np.ndarray:
    out = np.zeros_like(a)
    h, w = a.shape[:2]
    if abs(dx) >= w or abs(dy) >= h:
        return out
    out[max(0, dy):h + min(0, dy), max(0, dx):w + min(0, dx)] = a[max(0, -dy):h - max(0, dy), max(0, -dx):w - max(0, dx)]
    return out


@dataclass
class Cell:
    rgba: np.ndarray  # (76, 64, 4) uint8
    cat: np.ndarray  # (76, 64) int8 top-layer category
    head: np.ndarray  # (76, 64) bool raw head layer coverage
    body_lum: np.ndarray  # (76, 64) float32 luminance of the untinted body layer

    def shift(self, dx: int, dy: int, rows: slice | None = None) -> None:
        for name in ("rgba", "cat", "head", "body_lum"):
            arr = getattr(self, name)
            if rows is None:
                setattr(self, name, _shift(arr, dx, dy))
            else:
                part = arr.copy()
                part[rows] = _shift(arr[rows], dx, dy)
                setattr(self, name, part)

    def alpha(self) -> np.ndarray:
        return self.rgba[..., 3] >= 128

    def head_bbox(self) -> tuple[int, int, int, int] | None:
        ys, xs = np.nonzero(self.head)
        if not len(ys):
            return None
        return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())

    def pin_feet(self) -> None:
        ys = np.nonzero(self.alpha())[0]
        if len(ys):
            self.shift(0, CONTENT_BOTTOM - int(ys.max()))

    def waist_y(self) -> int:
        hb = self.head_bbox()
        cx = (hb[0] + hb[2]) // 2 if hb else FOOT_X
        band = np.isin(self.cat[:, max(0, cx - 4):cx + 5], (CAT_LEGS, CAT_SKIRT))
        ys = np.nonzero(band.any(axis=1))[0]
        if len(ys):
            return int(ys.min())
        return (hb[3] + 12) if hb else 46


def _composite_cell(recipe: dict, anim: str, view: str, frame_idx: int) -> Cell:
    canvas = Image.new("RGBA", (SRC_CELL, SRC_CELL), (0, 0, 0, 0))
    cat = np.zeros((SRC_CELL, SRC_CELL), dtype=np.int8)
    head = np.zeros((SRC_CELL, SRC_CELL), dtype=bool)
    body_lum = np.zeros((SRC_CELL, SRC_CELL), dtype=np.float32)
    row_idx = 0 if anim == "hurt" else LPC_ROW[view]
    for layer in recipe["layers"]:
        sheet = _layer_sheet(layer, anim, recipe.get("tint", {}).get(layer))
        if sheet is None:
            continue
        max_cols = max(1, sheet.shape[1] // SRC_CELL)
        col = min(frame_idx, max_cols - 1)
        row = min(row_idx, max(1, sheet.shape[0] // SRC_CELL) - 1)
        tile = sheet[row * SRC_CELL:(row + 1) * SRC_CELL, col * SRC_CELL:(col + 1) * SRC_CELL]
        opaque = tile[..., 3] >= 128
        c = _layer_category(layer)
        cat[opaque] = c
        if c == CAT_HEAD:
            head |= opaque
        if c == CAT_BODY:
            body_lum = np.where(opaque, _lum(tile[..., :3]), body_lum)
        canvas = Image.alpha_composite(canvas, Image.fromarray(tile, "RGBA"))
    rgba = np.asarray(canvas).copy()
    cat[rgba[..., 3] < 128] = CAT_NONE
    return Cell(rgba[_ROW_MAP].copy(), cat[_ROW_MAP].copy(), head[_ROW_MAP].copy(), body_lum[_ROW_MAP].copy())


# ----------------------------------------------------------------------------------------------
# Chinese armor detailing + helmets
# ----------------------------------------------------------------------------------------------

def _edges(mask: np.ndarray) -> np.ndarray:
    p = np.pad(mask, 1, constant_values=False)
    inner = p[:-2, 1:-1] & p[2:, 1:-1] & p[1:-1, :-2] & p[1:-1, 2:]
    return mask & ~inner


def _put(tile: np.ndarray, x: int, y: int, rgb, painted: np.ndarray | None = None) -> None:
    if 0 <= x < tile.shape[1] and 1 <= y < tile.shape[0]:
        tile[y, x, :3] = rgb
        tile[y, x, 3] = 255
        if painted is not None:
            painted[y, x] = True


def _apply_chinese_armor_details(
    tile: np.ndarray,
    head_bbox: tuple[int, int, int, int],
    armor_mask: np.ndarray,
    style: str = "ming",
    view: str = "front",
    *,
    cat: np.ndarray | None = None,
) -> np.ndarray:
    """Paint stud grid, trim, seam, sash, 护心镜 and 铁臂手 bands on a 64x76 RGBA tile (in place).

    ``cat`` (per-pixel layer category) lets the pass extend the armored skirts over the legs and band the
    sleeves; returns the final armor mask (coat + pauldrons + skirts).
    """
    st = ARMOR_STYLES[style]
    cloth, trim = st["cloth"], st["trim"]
    h, w = armor_mask.shape
    hx0, hy0, hx1, hy1 = head_bbox
    cx = (hx0 + hx1) // 2
    skirt = (cat == CAT_SKIRT) if cat is not None else np.zeros_like(armor_mask)
    legs = (cat == CAT_LEGS) if cat is not None else np.zeros_like(armor_mask)
    feet = (cat == CAT_FEET) if cat is not None else np.zeros_like(armor_mask)
    sleeve = (cat == CAT_CLOTH) if cat is not None else np.zeros_like(armor_mask)

    # 1. Split knee-length skirts: extend each skirt column down its own leg to mid-shin
    feet_rows = np.nonzero(feet.any(axis=1))[0]
    hem = int(feet_rows.min()) - 3 if len(feet_rows) else h - 10
    for x in range(w):
        col = np.nonzero(skirt[:, x])[0]
        if not len(col):
            continue
        for y in range(int(col.max()) + 1, hem + 1):
            if not legs[y, x]:
                break
            edge_col = not (legs[y, max(0, x - 1)] and legs[y, min(w - 1, x + 1)])
            tile[y, x, :3] = cloth[1] if edge_col else cloth[2]
            skirt[y, x] = True
            if cat is not None:
                cat[y, x] = CAT_SKIRT

    armor = armor_mask | skirt
    if not armor.any():
        return armor
    edge = _edges(armor)

    # 2. Waist line = top of the visible skirt under the coat
    sk_rows = np.nonzero(skirt[:, max(0, cx - 4):cx + 5].any(axis=1))[0]
    waist = int(sk_rows.min()) if len(sk_rows) else hy1 + 12

    # 3. 镶边 trim on every armor border, 对襟 center seam (front) / split back skirt (back)
    tile[edge, :3] = trim
    seam = np.zeros_like(armor)
    if view == "front":
        seam[hy1 + 1:, cx] = True
    elif view == "back":
        seam[waist:, cx] = True
    seam &= armor
    tile[seam, :3] = trim

    # 4. 甲钉 brass stud grid (inset 1px, never on trim/seam), anchored to the head so studs ride the body
    interior = armor & ~edge & ~seam
    p = np.pad(interior, 1, constant_values=False)
    inset = interior & p[:-2, 1:-1] & p[2:, 1:-1] & p[1:-1, :-2] & p[1:-1, 2:]
    ys, xs = np.mgrid[0:h, 0:w]
    grid = ((xs - cx) % 3 == 1) & ((ys - hy1) % 3 == 1)
    tile[inset & grid, :3] = st["stud"]

    # 5. 束甲绊带 sash / Qing belt with brass buckle
    torso_cols = np.nonzero(armor[max(0, waist - 2):waist + 2].any(axis=0))[0]
    if len(torso_cols) and 1 <= waist < h - 6 and 3 <= cx < w - 4:
        for y, col in ((waist - 1, st["sash"]), (waist, st["sash_dk"])):
            if 0 <= y < h:
                row = armor[y] & ((cat[y] != CAT_BODY) if cat is not None else True)
                tile[y, row, :3] = col
        if view == "front":
            if style == "ming":
                for y in range(waist + 1, waist + 5):
                    for x, col in ((cx + 2, st["sash"]), (cx + 3, st["sash_dk"])):
                        if armor[y, x] and not edge[y, x]:
                            tile[y, x, :3] = col
            else:
                for x in (cx - 1, cx, cx + 1):
                    if armor[waist - 1, x]:
                        tile[waist - 1, x, :3] = BRASS
                    if armor[waist, x]:
                        tile[waist, x, :3] = BRASS_DK
        elif view == "side":
            front_x = int(np.nonzero(armor[waist - 1])[0].max()) if armor[waist - 1].any() else cx
            for y in range(waist + 1, waist + 4):
                x = front_x - 2
                if armor[y, x] and not edge[y, x]:
                    tile[y, x, :3] = st["sash"] if style == "ming" else BRASS_DK

    # 6. Qing 前裆 groin flap between the skirt halves (front view)
    if st["front_flap"] and view == "front" and waist + 9 < h and 2 <= cx < w - 3:
        x0, x1, y0, y1 = cx - 2, cx + 2, waist + 1, min(hem, waist + 8)
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                if tile[y, x, 3] >= 128:
                    border = x in (x0, x1) or y == y1
                    tile[y, x, :3] = trim if border else cloth[2]
                    armor[y, x] = True
        _put(tile, cx, (y0 + y1) // 2, st["stud"])

    # 7. 护心镜 polished round chest mirror
    my0 = hy1 + 2
    if my0 + 4 >= h:
        pattern = []
        mx0 = cx
    elif view == "front":
        pattern = [".RR.", "RHSR", "RSSR", ".RR."]
        mx0 = cx - 2 + (1 if (hx1 - hx0) % 2 else 0)
    elif view == "side":
        rows_x = [np.nonzero(armor[y])[0] for y in range(my0, my0 + 4)]
        front = min((int(r.max()) for r in rows_x if len(r)), default=cx + 4)
        pattern = [".R.", "RHR", "RSR", ".R."]
        mx0 = front - 3
    else:
        pattern = []
        mx0 = cx
    cover = sum(1 for j, line in enumerate(pattern) for i, ch in enumerate(line)
                if ch != "." and 0 <= my0 + j < h and 0 <= mx0 + i < w and armor[my0 + j, mx0 + i])
    need = sum(1 for line in pattern for ch in line if ch != ".")
    if pattern and cover >= need - 2:
        cmap = {"R": BRASS_DK, "H": STEEL_HI, "S": STEEL}
        for j, line in enumerate(pattern):
            for i, ch in enumerate(line):
                if ch != "." and 0 <= mx0 + i < w and armor[my0 + j, mx0 + i]:
                    tile[my0 + j, mx0 + i, :3] = cmap[ch]

    # 8. 铁臂手 segmented iron arm guards on the sleeves
    bands = sleeve & ((ys - hy1) % 3 == 0)
    tile[bands, :3] = IRON_DK
    return armor


def _paint_helmet(
    tile: np.ndarray,
    head_mask: np.ndarray,
    head_bbox: tuple[int, int, int, int],
    style: str,
    view: str,
    spire_len: int,
    top_min: int = 1,
) -> np.ndarray:
    """Paint a Ming 钵胄 or Qing 骁骑胄 over the head box; returns the painted mask."""
    st = ARMOR_STYLES[style]
    qing = st["helmet"] == "qing"
    cloth, trim = st["cloth"], st["trim"]
    h, w = head_mask.shape
    hx0, hy0, hx1, hy1 = head_bbox
    hh = hy1 - hy0 + 1
    brow = hy0 + max(5, int(round(hh * 0.43)))
    cx = (hx0 + hx1) // 2
    painted = np.zeros((h, w), dtype=bool)

    def row_span(y: int) -> tuple[int, int]:
        xs = np.nonzero(head_mask[min(max(y, hy0), hy1)])[0]
        return (int(xs.min()), int(xs.max())) if len(xs) else (hx0, hx1)

    # 顿项 / 护耳 / 护项: studded cloth flaps from the helmet rim down to the collar (face left visible)
    flap = np.zeros((h, w), dtype=bool)
    ear_x = hx0 + int(round((hx1 - hx0) * 0.45))
    for y in range(brow + 1, min(h, hy1 + 3)):
        xl, xr = row_span(y)
        flare = 1 if y >= hy1 - 1 else 0
        if view == "side":
            flap[y, max(0, xl - 1 - flare):ear_x + 1] = True
        elif view == "front":
            flap[y, max(0, xl - 1 - flare):xl + 3] = True
            flap[y, xr - 2:min(w, xr + 2 + flare)] = True
        else:
            flap[y, max(0, xl - flare):min(w, xr + 1 + flare)] = True
    fedge = _edges(flap)
    if view == "back":
        # 3-piece 顿项: two split seams divide the neck guard into center + left/right panels
        third = max(2, (hx1 - hx0) // 3)
        for sxp in (hx0 + third, hx1 - third):
            fedge[brow + 2:, sxp] |= flap[brow + 2:, sxp]
    ys, xs = np.mgrid[0:h, 0:w]
    studs = flap & ~fedge & ((xs - cx) % 3 == 1) & ((ys - brow) % 3 == 2)
    for y, x in zip(*np.nonzero(flap)):
        col = trim if fedge[y, x] else (st["stud"] if studs[y, x] else cloth[2] if (x + y) % 5 else cloth[1])
        _put(tile, int(x), int(y), col, painted)

    # 钵 bowl: skull rows down to the brow, dilated 1px, plus a cap above (taller cone for Qing)
    dome = np.zeros((h, w), dtype=bool)
    for y in range(hy0, brow + 1):
        if head_mask[y].any():
            xl, xr = row_span(y)
            dome[y, max(0, xl - 1):min(w, xr + 2)] = True
    xl0, xr0 = row_span(hy0)
    for k, shrink in ((1, 1), (2, 3)) if qing else ((1, 2),):
        if hy0 - k >= 1:
            dome[hy0 - k, max(0, xl0 - 1 + shrink):min(w, xr0 + 2 - shrink)] = True
    dys = np.nonzero(dome.any(axis=1))[0]
    top = int(dys.min())
    dedge = _edges(dome)
    left = int(np.nonzero(dome[top + 1] if top + 1 < h else dome[top])[0].min())
    # Ming: polished steel bowl; Qing: dark lacquered bowl with gilt ribs
    base, shine, rim_edge = (IRON, STEEL_DK, IRON_DK) if qing else (STEEL_DK, STEEL, IRON)
    for y, x in zip(*np.nonzero(dome)):
        if dedge[y, x]:
            col = rim_edge
        elif y <= top + 2 and left + 1 <= x <= cx - 1:
            col = shine
        else:
            col = base
        _put(tile, int(x), int(y), col, painted)
    _put(tile, cx - 3, top + 1, STEEL_HI if not qing else STEEL, painted)
    # Rim band, 四瓣 riveted seams (Ming) / three gilt ribs (Qing)
    for x in np.nonzero(dome[brow])[0]:
        _put(tile, int(x), brow, BRASS, painted)
    if qing:
        ribs = (cx - 4, cx, cx + 4) if view != "side" else (cx - 3, cx + 1, cx + 5)
        for rx in ribs:
            for y in range(top + 1, brow):
                if dome[y, rx] and not dedge[y, rx]:
                    _put(tile, rx, y, BRASS_DK, painted)
    else:
        seam_x = cx if view != "side" else cx + 1
        for y in range(top + 1, brow):
            if dome[y, seam_x] and (y - top) % 2 == 1:
                _put(tile, seam_x, y, BRASS, painted)

    # 眉庇 brim (Ming) / 护额 brow guard with 舞擎 center ornament (Qing)
    if view == "side":
        for x in range(cx, hx1 + (4 if qing else 2)):
            _put(tile, x, brow + 1, BRASS_DK if qing else IRON, painted)
        if qing:
            for x in range(hx1 + 1, hx1 + 4):
                _put(tile, x, brow, BRASS, painted)
        else:
            _put(tile, hx1 + 1, brow, IRON, painted)
    elif view == "front":
        for x in range(hx0 + (0 if qing else 1), hx1 + (1 if qing else 0)):
            _put(tile, x, brow + 1, BRASS_DK if qing else IRON, painted)
        if qing:
            _put(tile, cx, brow + 2, BRASS, painted)
            _put(tile, cx - 1, brow + 1, BRASS, painted)
            _put(tile, cx + 1, brow + 1, BRASS, painted)

    # 盔盘 cup + 盔枪 spire (length fixed per character so it never jitters between frames)
    sx = cx
    cup = top - 1
    for x in (sx - 1, sx, sx + 1):
        _put(tile, x, cup, BRASS, painted)
    length = max(1, min(spire_len, cup - top_min))
    tip = cup - length
    for i in range(1, length + 1):
        y = cup - i
        if i == length:
            col = STEEL_HI
        elif qing:
            col = BRASS if i % 2 else BRASS_DK
        else:
            col = BRASS_DK if i == 1 else STEEL
        _put(tile, sx, y, col, painted)
    if qing and length >= 4:
        knob = cup - length // 2
        _put(tile, sx - 1, knob, BRASS_DK, painted)
        _put(tile, sx + 1, knob, BRASS_DK, painted)

    # 红缨 tassel (Ming: tuft under the tip flowing back) / 盔缨 plume (Qing: draping over the crown)
    back = -1 if view == "side" else 0
    if not qing:
        tuft = [(-1, 2), (0, 2), (1, 2), (-1, 3), (0, 3), (1, 3), (-1, 4), (1, 4)]
        if back:
            tuft += [(-2, 3), (-2, 4), (-3, 4), (-2, 5), (-3, 5), (-4, 6), (-3, 6)]
        else:
            tuft += [(-2, 3), (2, 3), (-2, 4), (2, 4), (-2, 5), (2, 5)]
    else:
        if back:
            tuft = [(-1, 1), (-1, 2), (-1, 3), (-2, 2), (-2, 3), (-2, 4), (-2, 5), (-3, 4), (-3, 5),
                    (-3, 6), (-4, 6), (-4, 7), (-3, 7)]
        else:
            tuft = [(-1, 1), (1, 1), (-1, 2), (1, 2), (-1, 3), (1, 3), (-2, 3), (2, 3), (-2, 4), (2, 4),
                    (-2, 5), (2, 5)]
    for dx, dy in tuft:
        y = tip + dy
        if y >= top_min:
            _put(tile, sx + dx, y, TASSEL_DK if (dy >= (4 if qing else 5) or dx <= -3) else TASSEL, painted)
    return painted


# ----------------------------------------------------------------------------------------------
# Hand detection
# ----------------------------------------------------------------------------------------------

@dataclass
class Blob:
    ys: np.ndarray
    xs: np.ndarray
    lum: float

    @property
    def x0(self) -> int:
        return int(self.xs.min())

    @property
    def x1(self) -> int:
        return int(self.xs.max())

    @property
    def y0(self) -> int:
        return int(self.ys.min())

    @property
    def y1(self) -> int:
        return int(self.ys.max())

    @property
    def cx(self) -> float:
        return float(self.xs.mean())

    @property
    def cy(self) -> float:
        return float(self.ys.mean())

    def snap(self, x: float, y: float) -> tuple[int, int]:
        d = (self.xs - x) ** 2 + (self.ys - y) ** 2
        i = int(np.argmin(d))
        return int(self.xs[i]), int(self.ys[i])


def _hand_blobs(cell: Cell) -> list[Blob]:
    """Exposed skin / glove pixels outside the head are hands (sleeves, pants and boots cover the rest)."""
    mask = np.isin(cell.cat, (CAT_BODY, CAT_GLOVE))
    lab, n = ndimage.label(mask, structure=np.ones((3, 3), dtype=int))
    blobs = []
    for i in range(1, n + 1):
        ys, xs = np.nonzero(lab == i)
        lum = float(cell.body_lum[ys, xs].mean())
        # Drop outline-only slivers (boot gaps, hidden-hand edges)
        if len(ys) >= 6 or (len(ys) >= 3 and lum >= 60):
            blobs.append(Blob(ys, xs, lum))
    return blobs


def _hand_pose(cell: Cell, action: str, view: str) -> dict:
    blobs = _hand_blobs(cell)
    hb = cell.head_bbox() or (FOOT_X - 9, 14, FOOT_X + 9, 34)
    hcx = (hb[0] + hb[2]) / 2.0
    pose: dict = {"blobs": blobs, "head": hb}
    if not blobs:
        return pose
    # LPC slash/thrust swing the right-most hand in every view; it is hidden behind the torso if it
    # sits left of the head center in front/back views
    swing = max(blobs, key=lambda b: b.cx)
    if view != "back" or swing.cx > hcx - 2:
        pose["swing"] = swing
    if view == "side":
        pose["near"] = max(blobs, key=lambda b: (b.lum, len(b.xs)))
        pose["attack"] = swing
        front = max(blobs, key=lambda b: b.x1)
        if front.x1 > hcx + 6:
            pose["front"] = front
        rest = [b for b in blobs if b is not pose.get("front")]
        if rest:
            rear = min(rest, key=lambda b: (b.cx - hcx) ** 2 + (b.cy - hb[3]) ** 2)
            if (rear.cx - hcx) ** 2 + (rear.cy - hb[3]) ** 2 <= 14 ** 2:
                pose["rear"] = rear
    else:
        right = min(blobs, key=lambda b: b.cx) if view == "front" else max(blobs, key=lambda b: b.cx)
        pose["right"] = right
        pose["trigger"] = min(blobs, key=lambda b: (b.cx - hcx) ** 2 + (b.cy - hb[3]) ** 2)
    return pose


def _fallback_point(cell: Cell) -> tuple[int, int]:
    ys, xs = np.nonzero(cell.alpha())
    if not len(ys):
        return FOOT_X, FOOT_Y - 20
    tx, ty = FOOT_X + 8, FOOT_Y - 22
    i = int(np.argmin((xs - tx) ** 2 + (ys - ty) ** 2))
    return int(xs[i]), int(ys[i])


# ----------------------------------------------------------------------------------------------
# Weapons (inverse-mapped u/v profiles: crisp 8-connected pixel lines at any angle)
# ----------------------------------------------------------------------------------------------

def _unit(dx: float, dy: float) -> tuple[float, float]:
    n = math.hypot(dx, dy) or 1.0
    return dx / n, dy / n


def _angle(deg: float) -> tuple[float, float]:
    return math.cos(math.radians(deg)), math.sin(math.radians(deg))


def _uv(origin: tuple[float, float], d: tuple[float, float], flip: int = 1) -> tuple[np.ndarray, np.ndarray]:
    ys, xs = np.mgrid[0:CELL_H, 0:CELL_W].astype(np.float32)
    rx, ry = xs - origin[0], ys - origin[1]
    u = rx * d[0] + ry * d[1]
    v = (-rx * d[1] + ry * d[0]) * flip  # v > 0 is "below" the barrel / the cutting edge side
    return u, v


def _paint_layers(layers: list[tuple[np.ndarray, tuple[int, int, int]]]) -> np.ndarray:
    over = np.zeros((CELL_H, CELL_W, 4), dtype=np.uint8)
    for mask, rgb in layers:
        over[mask, :3] = rgb
        over[mask, 3] = 255
    return over


def _paint_points(over: np.ndarray, origin, d, pts, flip: int = 1) -> None:
    n = (-d[1] * flip, d[0] * flip)
    for u, v, rgb in pts:
        x = int(round(origin[0] + u * d[0] + v * n[0]))
        y = int(round(origin[1] + u * d[1] + v * n[1]))
        if 0 <= x < CELL_W and 0 <= y < CELL_H:
            over[y, x, :3] = rgb
            over[y, x, 3] = 255


SABER_GUARD_U = 2.0  # disc guard starts here (origin = fist center); the 4x4 fist covers |u| < ~2
SABER_BLADE_U = 3.0
SABER_POMMEL_U = (-4.6, -2.6)


def _draw_saber(origin, d, flip: int = 1) -> np.ndarray:
    """明 雁翎刀 centered on the fist: 刀首 pommel behind -> crimson cord grip -> 4px 圆盘护手 -> curved blade."""
    u, v = _uv(origin, d, flip)
    length = SABER_BLADE_U + 17.0
    vc = -0.035 * np.clip(u - (SABER_BLADE_U + 7.0), 0, None) ** 2
    vb = v - vc
    taper = np.clip((length - u) / 4.0, 0.0, 1.0)
    blade = (u >= SABER_BLADE_U) & (u <= length) & (vb >= -1.0) & (vb <= 0.45 + 0.6 * taper)
    spine = blade & (vb < -0.3)
    guard = (u >= SABER_GUARD_U) & (u < SABER_BLADE_U) & (v >= -2.0) & (v <= 1.5)
    grip = (u >= SABER_POMMEL_U[1]) & (u < SABER_GUARD_U) & (np.abs(v) <= 0.55)
    wrap = grip & (np.floor(u) % 2 == 0)
    pommel = (u >= SABER_POMMEL_U[0]) & (u < SABER_POMMEL_U[1]) & (v >= -1.0) & (v <= 0.95)
    tip = blade & (u > length - 1.5)
    return _paint_layers([
        (blade, STEEL), (spine, STEEL_HI), (tip, STEEL_HI),
        (guard, SABER_GUARD), (grip, TASSEL_DK), (wrap, TASSEL), (pommel, BRASS),
    ])


MUZZLE_MAX_X = 58.0  # leaves ~5px inside the cell for the baked muzzle flash
GUN_SPEC = {
    # hg_end: default end of the hand-guard / forestock (u, px from the grip); tail: barrel past it
    "assault_rifle": {"hg_end": 19.0, "tail": 8.5, "bore_v": 0.0, "stock": -10.0},
    "matchlock_gun": {"hg_end": 22.0, "tail": 9.0, "bore_v": -0.5, "stock": -9.5},
}


def _draw_gun_side(pid: str, origin, d, hg_end: float, muzzle_u: float, *, flash=False, bolt=False) -> np.ndarray:
    u, v = _uv(origin, d)
    layers: list = []
    if pid == "assault_rifle":
        stock = (u >= -10) & (u < -1.5) & (v >= -1.5) & (v <= 2.2 - 0.17 * (u + 10))
        layers += [(stock, POLYMER), (stock & (v < -0.5), POLYMER_HI), (stock & (u < -8.8), IRON_DK)]
        gs = u - 0.45 * (v - 0.5)
        layers.append(((v >= 0.5) & (v <= 4.5) & (gs >= -1.0) & (gs <= 0.6), POLYMER))
        recv = (u >= -1.5) & (u < 8.0) & (v >= -1.5) & (v <= 1.2)
        layers += [(recv, IRON), (recv & (v < -0.5), STEEL_DK), (recv & (u > 4.5) & (u < 6.5) & (np.abs(v) < 0.5), IRON_DK)]
        ms = u - 0.32 * (v - 1.2)
        mag = (v > 1.2) & (v <= 6.0) & (ms >= 3.5) & (ms <= 6.0)
        layers += [(mag, IRON_DK), (mag & (ms > 5.2), STEEL_DK)]
        tg = (u >= 1.0) & (u <= 3.2) & (v > 1.2) & (v <= 2.6) & ~((u > 1.6) & (u < 2.6) & (v < 2.0))
        layers.append((tg, IRON_DK))
        optic = (u >= 1.0) & (u <= 5.5) & (v >= -3.6) & (v < -1.5)
        layers += [(optic, IRON_DK), (optic & (u > 4.6) & (v < -2.5), TASSEL)]
        hg = (u >= 8.0) & (u < hg_end) & (np.abs(v) <= 1.4)
        layers += [(hg, POLYMER), (hg & (v < -0.5) & (np.floor(u) % 2 == 0), STEEL_DK)]
        layers.append(((u >= hg_end) & (u <= muzzle_u - 2.0) & (np.abs(v) <= 0.5), IRON))
        layers.append(((u >= hg_end - 1.5) & (u < hg_end - 0.5) & (v >= -2.8) & (v < -1.4), IRON_DK))
        layers.append(((u > muzzle_u - 2.0) & (u <= muzzle_u) & (np.abs(v) <= 1.0), IRON_DK))
    else:
        drop = 0.13 * np.clip(-u, 0, None)
        stock = (u >= -9.5) & (u < 0.5) & (v >= -0.5) & (v <= 1.4 + drop)
        layers += [(stock, WOOD), (stock & (v < 0.5), WOOD_HI), (stock & (v > 0.5 + drop), WOOD_DK),
                   (stock & (u < -8.5), WOOD_DK)]
        layers.append(((u >= 0.5) & (u < hg_end) & (v >= 0.5) & (v <= 1.5), WOOD))
        layers.append(((u >= 2.0) & (u < 5.0) & (v >= 0.5) & (v <= 1.5), IRON_DK))  # lock plate
        barrel = (u >= -1.5) & (u <= muzzle_u) & (v >= -1.5) & (v < 0.5)
        layers += [(barrel, IRON), (barrel & (v < -0.5), STEEL_DK)]
        for b in (hg_end * 0.45, hg_end - 1.0):
            layers.append(((np.abs(u - b) < 0.5) & (v >= -1.5) & (v <= 1.5), BRASS))
        layers.append(((u > muzzle_u - 1.5) & (u <= muzzle_u) & (v >= -2.0) & (v < 0.5), IRON_DK))
        layers.append(((np.abs(u - (muzzle_u - 3.5)) < 0.5) & (v >= -2.5) & (v < -1.5), BRASS))
    bore_v = GUN_SPEC[pid]["bore_v"]
    if flash:
        du, av = u - muzzle_u, np.abs(v - bore_v)
        outer = (du > 0.5) & (du < 7.5) & (av <= 2.8 - 0.35 * du)
        spikes = (du > 0.5) & (du < 4.0) & (np.abs(av - 0.9 * du) <= 0.5)
        mid = (du > 0.5) & (du < 6.0) & (av <= 1.8 - 0.25 * du)
        core = (du > 0.5) & (du < 4.5) & (av <= 0.6)
        layers += [(outer | spikes, FLASH_OUT), (mid, FLASH_MID), (core, FLASH_CORE)]
    over = _paint_layers(layers)
    if pid == "matchlock_gun":
        # 龙头 serpentine holding the glowing slow-match over the pan, match cord looping under the wrist
        _paint_points(over, origin, d, [
            (1, -2, BRASS_DK), (2, -3, BRASS_DK), (3, -3, BRASS), (4, -2, BRASS),
            (5, -3, FLASH_OUT), (5, -4, FLASH_MID), (4.6, -1, BRASS),
            (0, 2, WOOD_DK), (0, 3, WOOD_DK), (1, 4, WOOD_DK), (2, 4, WOOD_DK), (3, 3, WOOD_DK),
            (1.5, 2, IRON_DK),
        ])
    if bolt:
        if pid == "assault_rifle":
            _paint_points(over, origin, d, [(3, -4.5, BRASS), (2, -5.5, BRASS_DK),
                                            (muzzle_u + 1.5, -1.5, STEEL), (muzzle_u + 2.5, -2.5, STEEL_DK)])
        else:
            _paint_points(over, origin, d, [(4.5, -4.5, STEEL), (3.5, -5.5, STEEL_DK),
                                            (muzzle_u + 1.5, -1.5, STEEL), (muzzle_u + 2.5, -2.5, STEEL_DK)])
    return over


def _foreshort_axis(pose: dict, view: str) -> tuple[tuple[float, float], tuple[float, float], float]:
    """Stock-at-cheek -> support-hand axis for rifles aimed at (front) or away from (back) the camera."""
    hb = pose["head"]
    blobs = pose["blobs"]
    if view == "front" and blobs:
        ys = np.concatenate([b.ys for b in blobs])
        xs = np.concatenate([b.xs for b in blobs])
        near = (ys >= hb[3] - 8) & (ys <= hb[3] + 18)
        if near.sum() >= 4:
            ys, xs = ys[near], xs[near]
            top, bot = int(np.argmin(ys)), int(np.argmax(ys))
            start = (float(xs[top]), float(ys[top]) + 1.0)
            end = (float(xs[bot]), float(ys[bot]))
            dist = math.hypot(end[0] - start[0], end[1] - start[1])
            if dist >= 5:
                return start, _unit(end[0] - start[0], end[1] - start[1]), dist
    if view == "front":
        return (hb[0] + 4.0, float(hb[3])), _unit(0.35, 1.0), 8.0
    return (hb[2] + 2.0, hb[3] - 3.0), _unit(0.25, -1.0), 8.0


def _draw_gun_foreshort(pid: str, origin, d, length: float, *, flash=False) -> np.ndarray:
    """Rifle pointed toward (front view) or away from (back view) the camera."""
    u, v = _uv(origin, d)
    wood = pid == "matchlock_gun"
    body, body_hi = (WOOD, WOOD_HI) if wood else (IRON, STEEL_DK)
    fore = WOOD if wood else POLYMER
    L = length
    layers = [
        ((u >= -2.5) & (u < 0) & (np.abs(v) <= 1.5), WOOD_DK if wood else POLYMER),
        ((u >= 0) & (u < L * 0.5) & (np.abs(v) <= 1.2), body),
        ((u >= 0) & (u < L * 0.5) & (v < -0.5) & (v >= -1.2), body_hi),
        ((u >= L * 0.5) & (u < L) & (np.abs(v) <= 1.0), fore),
        ((u >= L * 0.5) & (u < L + 3.5) & (np.abs(v) <= 0.55), IRON),
        ((u >= L + 3.5) & (u <= L + 5.0) & (np.abs(v) <= 1.3), IRON_DK),
    ]
    if not wood:
        layers.append(((u >= L * 0.2) & (u < L * 0.45) & (v > 1.2) & (v <= 3.6), IRON_DK))
    else:
        layers.append(((u >= 1) & (u < 2) & (v < -1.2) & (v >= -2.6), FLASH_OUT))
    if flash:
        mx, my = origin[0] + (L + 5.5) * d[0], origin[1] + (L + 5.5) * d[1]
        ys, xs = np.mgrid[0:CELL_H, 0:CELL_W].astype(np.float32)
        dx, dy = np.abs(xs - mx), np.abs(ys - my)
        r = np.hypot(dx, dy)
        star = (r <= 4.2) & ((dx <= 0.6) | (dy <= 0.6) | (np.abs(dx - dy) <= 0.6))
        layers += [((r <= 2.6) | star, FLASH_OUT), (r <= 1.9, FLASH_MID), (r <= 1.1, FLASH_CORE)]
    return _paint_layers(layers)


def _clip_weapon(over: np.ndarray) -> np.ndarray:
    over[CONTENT_BOTTOM + 1:] = 0
    over[:1] = 0
    over[:, :1] = 0
    over[:, CELL_W - 1:] = 0
    return over


def _composite_over(tile: np.ndarray, over: np.ndarray) -> None:
    m = over[..., 3] == 255
    # 1px dark rim where the weapon crosses the body so it reads against armor/cloth
    p = np.pad(m, 1, constant_values=False)
    ring = (p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:]) & ~m & (tile[..., 3] >= 128)
    tile[ring, :3] = OUTLINE_RGB
    tile[m] = over[m]


def _composite_under(tile: np.ndarray, over: np.ndarray) -> None:
    m = (over[..., 3] == 255) & (tile[..., 3] < 128)
    tile[m] = over[m]


def _repaint(tile: np.ndarray, src: np.ndarray, blob: Blob | None, min_y: int | None = None) -> None:
    if blob is None:
        return
    sel = np.ones(len(blob.ys), dtype=bool) if min_y is None else blob.ys >= min_y
    tile[blob.ys[sel], blob.xs[sel]] = src[blob.ys[sel], blob.xs[sel]]


def _skin_color(src: np.ndarray, blob: Blob) -> tuple[int, int, int]:
    cols = src[blob.ys, blob.xs, :3]
    lum = _lum(cols)
    pick = cols[lum >= np.percentile(lum, 60)]
    vals, counts = np.unique(pick.reshape(-1, 3), axis=0, return_counts=True)
    return tuple(int(c) for c in vals[int(np.argmax(counts))])


def _rifle_side_geometry(pid: str, pose: dict) -> dict:
    spec = GUN_SPEC[pid]
    hb = pose["head"]
    front, rear = pose.get("front"), pose.get("rear")
    # Cheek weld: the top rail (receiver / barrel top row = bore - 1) runs exactly along the eye row
    bore = hb[1] + RAIL_FROM_HEAD_TOP + 1
    gx = rear.cx if rear is not None else (hb[0] + hb[2]) / 2.0
    hg_end = spec["hg_end"]
    if front is not None:
        hg_end = max(hg_end, front.cx - gx + 2.5)
    # Cap from the un-kicked grip so recoil frames visibly pull the muzzle back
    muzzle_u = min(hg_end + spec["tail"], MUZZLE_MAX_X - (gx + pose.get("recoil", 0)))
    hg_end = min(hg_end, muzzle_u - 3.0)
    d = _angle(MUZZLE_RISE_DEG) if pose.get("recoil", 0) >= 2 else (1.0, 0.0)
    g = {
        "origin": (gx, float(bore)),
        "d": d,
        "hg_end": hg_end,
        "muzzle_u": muzzle_u,
        "grip": (gx, float(rear.cy if rear is not None else bore)),
    }
    g["muzzle"] = _muzzle_pixel(pid, g)
    return g


def _muzzle_pixel(pid: str, g: dict) -> list[int]:
    """Exact barrel-tip pixel: right-most rendered pixel on the bore center line."""
    over = _clip_weapon(_draw_gun_side(pid, g["origin"], g["d"], g["hg_end"], g["muzzle_u"]))
    u, v = _uv(g["origin"], g["d"])
    line = (over[..., 3] == 255) & (np.abs(v - GUN_SPEC[pid]["bore_v"]) <= 0.6) & (u > g["muzzle_u"] - 3)
    ys, xs = np.nonzero(line)
    if not len(xs):
        return [int(math.floor(g["origin"][0] + g["muzzle_u"])), int(g["origin"][1])]
    i = int(np.argmax(xs * 100 - ys))
    return [int(xs[i]), int(ys[i])]


def _fit_blade(origin: tuple[float, float], d: tuple[float, float], reach: float = 19.0,
               prefer: int | None = None) -> tuple[float, float]:
    """Rotate the blade the minimum amount so its full length stays inside the cell (never truncated)."""
    base = math.degrees(math.atan2(d[1], d[0]))
    sign = 1.0 if 0.0 <= base <= 180.0 else -1.0
    if abs(base) > 90.0:
        sign = -sign
    if prefer is not None:
        sign = float(prefer)
    for step in range(0, 19):
        ang = base + sign * step * 5.0
        tx = origin[0] + reach * math.cos(math.radians(ang))
        ty = origin[1] + reach * math.sin(math.radians(ang))
        if 1.0 <= tx <= CELL_W - 2.0 and 1.0 <= ty <= CONTENT_BOTTOM:
            return _angle(ang)
    return d


GRIP_LOG: list[tuple[str, str, int, bool]] = []  # (action, view, col, arm->fist->guard->blade connected)
READY_ACTIONS = ("idle", "walk", "run")


def _skin_shades(src: np.ndarray, blob: Blob) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    cols = src[blob.ys, blob.xs, :3]
    lum = _lum(cols)
    light = _skin_color(src, blob)
    mid = cols[(lum > 70) & (lum < np.percentile(lum, 45) + 1)]
    dark = tuple(int(c) for c in mid[0]) if len(mid) else light
    return light, dark


def _ready_fist(tile: np.ndarray, cell: Cell, pose: dict, view: str) -> tuple[tuple[float, float] | None, np.ndarray]:
    """Raise the sword hand to chest height (side: armored forearm reaching out past the torso front;
    front: lifted beside the body) and return the fist center. The LPC hand it replaces is removed."""
    hb = pose["head"]
    hcx = (hb[0] + hb[2]) / 2.0
    blobs = pose["blobs"]
    ref = pose.get("near") if view == "side" else pose.get("right")
    if ref is None and blobs:
        ref = blobs[0]
    if ref is None:
        return None, tile
    sleeve_px = cell.rgba[cell.cat == CAT_CLOTH][:, :3]
    sleeve = tuple(int(c) for c in np.median(sleeve_px, axis=0)) if len(sleeve_px) else STEEL_DK
    if view == "side":
        # Armored forearm reaching OUT past the chest; the fist hangs in open space in front of the body
        yf = hb[3] + 4
        torso = np.isin(cell.cat, (CAT_ARMOR, CAT_CLOTH, CAT_SKIRT))
        cols = np.nonzero(torso[yf - 1:yf + 2].any(axis=0))[0]
        if not len(cols):
            return None, tile
        fx = int(cols.max())
        for b in blobs:
            if b is not ref and b.cx > hcx + 2:
                tile[b.ys, b.xs, 3] = 0
        arm = [(x, y) for x in range(fx - 5, fx + 2) for y in (yf - 1, yf, yf + 1)]
        for x, y in arm:
            _put(tile, x, y, IRON_DK if (fx - x) % 3 == 0 else sleeve)
        for x in range(fx - 5, fx + 2):
            for y in (yf - 2, yf + 2):
                if tile[y, x, 3] >= 128:
                    _put(tile, x, y, OUTLINE_RGB)
        # The fist (painted by _grip_saber) starts right where the forearm ends: arm x..fx+1, fist fx+2..fx+5
        return (fx + 3.5, yf - 0.5), tile.copy()
    tile[ref.ys, ref.xs, 3] = 0
    return (round(ref.cx) + 2.5, round(ref.cy) - 6.5), tile.copy()


def _hand_center(hand: Blob, probe: tuple[float, float]) -> tuple[float, float]:
    """Center of the fist at the end of the arm (ignores exposed wrist/forearm skin farther back)."""
    proj = (hand.xs - hand.cx) * probe[0] + (hand.ys - hand.cy) * probe[1]
    sel = proj >= proj.max() - 3.5
    return float(hand.xs[sel].mean()), float(hand.ys[sel].mean())


def _grip_saber(tile: np.ndarray, src: np.ndarray, hand: Blob | None, d: tuple[float, float], flip: int, under: bool,
                arm_dir: tuple[float, float] | None, tag: tuple[str, str, int], prefer: int | None = None,
                center: tuple[float, float] | None = None) -> np.ndarray:
    """Saber centered ON the hand: pommel behind, guard in front, 4x4 skin fist painted over the grip.

    The dark weapon rim is only drawn around the blade; any dark pixel left touching the fist (LPC wrist
    outline, sleeve band, blade rim) is recolored so nothing walls the fist off from the guard or forearm.
    """
    if center is None:
        probe = _unit(arm_dir[0] + d[0], arm_dir[1] + d[1]) if arm_dir else d
        center = _hand_center(hand, probe)
    fx0, fy0 = int(round(center[0] - 1.5)), int(round(center[1] - 1.5))
    origin = (fx0 + 1.5, fy0 + 1.5)
    d = _fit_blade(origin, d, reach=SABER_BLADE_U + 18.0, prefer=prefer)
    over = _clip_weapon(_draw_saber(origin, d, flip))
    u, v = _uv(origin, d, flip)
    weapon = over[..., 3] == 255
    hilt = weapon & (u < SABER_BLADE_U)
    blade_only = over.copy()
    blade_only[hilt] = 0
    if under:
        _composite_under(tile, over)
    else:
        _composite_over(tile, blade_only)
        tile[hilt] = over[hilt]

    fist = np.zeros((CELL_H, CELL_W), dtype=bool)
    for j, row in enumerate(FIST_PATTERN):
        for i, ch in enumerate(row):
            x, y = fx0 + i, fy0 + j
            if 0 <= x < CELL_W and 1 <= y <= CONTENT_BOTTOM:
                _put(tile, x, y, FIST_KNUCKLE if ch == "K" else FIST_SHADE)
                fist[y, x] = True

    # No dark wall / hole may separate the fist from the guard, pommel or forearm: any dark or transparent pixel
    # sandwiched between a fist pixel and an opaque non-dark pixel takes that neighbor's color. The final
    # outline pass then only outlines the fist where it faces open background.
    p = np.pad(fist, 1, constant_values=False)
    ring = (p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:]) & ~fist & ~hilt
    _seal_fist(tile, fist, ring)
    alpha = tile[..., 3] >= 128
    pa = np.pad(alpha, 1, constant_values=False)
    interior = pa[:-2, 1:-1] & pa[2:, 1:-1] & pa[1:-1, :-2] & pa[1:-1, 2:]
    dark = _lum(tile[..., :3]) < 64
    for y, x in zip(*np.nonzero(ring & dark & interior)):
        cands = [tuple(int(c) for c in tile[ny, nx, :3]) for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1))
                 if 0 <= ny < CELL_H and 0 <= nx < CELL_W and not fist[ny, nx] and not dark[ny, nx] and alpha[ny, nx]]
        tile[y, x, :3] = max(set(cands), key=cands.count) if cands else FIST_SHADE

    # Checks: pommel behind + guard in front stay visible, one connected chain, zero sandwiched walls
    shown = weapon & (np.abs(tile[..., :3].astype(int) - over[..., :3]).sum(axis=2) == 0)
    pommel_vis = bool((shown & (u < SABER_POMMEL_U[1])).any())
    guard_vis = bool((shown & (u >= SABER_GUARD_U) & (u < SABER_BLADE_U)).any())
    chain = fist | (shown & (u >= SABER_GUARD_U)) | (shown & (u < 0))
    _, n = ndimage.label(chain, structure=np.ones((3, 3), dtype=int))
    walls = _seal_fist(tile, fist, ring, dry_run=True)
    GRIP_LOG.append((*tag, n == 1 and pommel_vis and guard_vis and walls == 0))
    return tile


def _seal_fist(tile: np.ndarray, fist: np.ndarray, ring: np.ndarray, dry_run: bool = False) -> int:
    """Fill (or with ``dry_run`` count) dark/transparent pixels sitting between the fist and a solid neighbor."""
    count = 0
    for y, x in zip(*np.nonzero(ring)):
        px = tile[y, x]
        # Outline-dark (~#1a1024 / LPC line art) counts as a wall; iron bands, navy trim, crimson cord are solid
        gap = px[3] < 128 or _lum(px[:3][None])[0] < OUTLINE_LUM
        if not gap:
            continue
        for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            fy, fx, oy, ox = y + dy, x + dx, y - dy, x - dx
            if not (0 <= fy < CELL_H and 0 <= fx < CELL_W and 0 <= oy < CELL_H and 0 <= ox < CELL_W):
                continue
            opp = tile[oy, ox]
            if fist[fy, fx] and not fist[oy, ox] and opp[3] >= 128 and _lum(opp[:3][None])[0] >= OUTLINE_LUM:
                count += 1
                if not dry_run:
                    tile[y, x, :3] = opp[:3]
                    tile[y, x, 3] = 255
                break
    return count


def _bake_weapon(cell: Cell, pose: dict, pid: str, action: str, view: str, col: int) -> np.ndarray:
    tile = cell.rgba.copy()
    src = cell.rgba
    hb = pose["head"]
    blobs = pose["blobs"]
    hcx = (hb[0] + hb[2]) / 2.0
    under = view == "back"

    if pid in GUN_PROPS:
        shooting = action in ("shoot", "shoot_rifle")
        flash = shooting and col == FLASH_FRAME
        bolt = shooting and col == BOLT_FRAME
        if action in RIFLE_ACTIONS and view == "side":
            g = _rifle_side_geometry(pid, pose)
            over = _clip_weapon(_draw_gun_side(pid, g["origin"], g["d"], g["hg_end"], g["muzzle_u"], flash=flash, bolt=bolt))
            _composite_over(tile, over)
            _repaint(tile, src, pose.get("rear"))
            front = pose.get("front")
            if front is not None:
                fcx = int(round(front.cx))
                gd = g["d"]
                bore = int(round(g["origin"][1] + (fcx - g["origin"][0]) * gd[1] / gd[0]))
                _repaint(tile, src, front, min_y=bore + 2)
                skin = _skin_color(src, front)
                for fx in (fcx - 1, fcx + 1):
                    for fy in (bore, bore + 1):
                        if front.x0 <= fx <= front.x1:
                            _put(tile, fx, fy, skin)
            return tile
        if action in RIFLE_ACTIONS:
            start, d, length = _foreshort_axis(pose, view)
            over = _clip_weapon(_draw_gun_foreshort(pid, start, d, length, flash=flash))
            if under:
                _composite_under(tile, over)
            else:
                _composite_over(tile, over)
                for b in blobs:
                    # Hands/forearms stay visible around the barrel axis, the rifle core stays on top
                    u, v = _uv(start, d)
                    keep = np.abs(v[b.ys, b.xs]) > 1.6
                    tile[b.ys[keep], b.xs[keep]] = src[b.ys[keep], b.xs[keep]]
            return tile
        # Ready carry (port arms): grip in the weapon hand, muzzle angled up-forward
        hand = pose.get("near") if view == "side" else pose.get("right")
        if view == "side":
            d = _angle(-32)
        elif view == "front":
            d = _unit(-0.25, -1.0)
        else:
            d = _unit(0.25, -1.0)
        spec = GUN_SPEC[pid]
        if hand is None:
            hidden = pose.get("right_hidden") if view == "back" else None
            if hidden is None:
                return tile
            d = _poke_out(hidden, d, src[..., 3] >= 128, u0=4.0, u1=spec["hg_end"] + spec["tail"])
            _composite_under(tile, _clip_weapon(_draw_gun_side(pid, hidden, d, spec["hg_end"], spec["hg_end"] + spec["tail"])))
            return tile
        if under:
            d = _poke_out((hand.cx, hand.cy), d, src[..., 3] >= 128, u0=4.0, u1=spec["hg_end"] + spec["tail"])
        over = _clip_weapon(_draw_gun_side(pid, (hand.cx, hand.cy), d, spec["hg_end"], spec["hg_end"] + spec["tail"]))
        if under:
            _composite_under(tile, over)
        else:
            _composite_over(tile, over)
            _repaint(tile, src, hand)
        return tile

    # ming_saber
    flip = 1
    arm_dir = None
    if action in ATTACK_ACTIONS:
        # The saber rides the swinging arm in every view (LPC swings the right-most hand)
        hand = pose.get("swing")
        shoulder = (hcx, hb[3] + 2.0) if view == "side" else (hb[2] - 3.0, hb[3] + 3.0)
        hx, hy = (hand.cx, hand.cy) if hand is not None else pose.get("swing_hidden", (None, None))
        if hx is None:
            return tile
        ax, ay = hx - shoulder[0], hy - shoulder[1]
        arm_dir = _unit(ax, ay)
        prefer = None
        if view == "side" and action == "slash" and col < len(SLASH_SIDE_BLADE):
            ang, prefer = SLASH_SIDE_BLADE[col]
            d = _angle(ang)
        elif view == "side":
            d = _angle(math.degrees(math.atan2(ay, ax)) - 30.0)
        else:
            d = _unit(ax, ay - 1.4 * math.hypot(ax, ay))
        if hand is None:
            # Swinging hand hidden behind the torso (back view): blade emerges from behind the body
            d = _fit_blade((hx, hy), _poke_out((hx, hy), d, src[..., 3] >= 128))
            _composite_under(tile, _clip_weapon(_draw_saber((hx, hy), d, flip)))
            return tile
        return _grip_saber(tile, src, hand, d, flip, False, arm_dir, (action, view, col), prefer)
    if action in READY_ACTIONS and view in ("side", "front"):
        # Drawn 雁翎刀 held forward-up out of a fist raised to chest height (never hanging at the hip)
        center, painted = _ready_fist(tile, cell, pose, view)
        if center is not None:
            d = _angle(-47.0) if view == "side" else _unit(-0.7, -0.75)
            return _grip_saber(tile, painted, None, d, -1 if view == "front" else 1, False, None, (action, view, col),
                               center=center)
    if view == "side":
        if action in RIFLE_ACTIONS:
            # 举刀迎敌 forward combat guard: sword fist raised before the chin, off-hand extended forward
            hand = pose.get("rear") or pose.get("front") or pose.get("near")
            d = _angle(-25.0)
        else:
            hand = pose.get("near")
            d = _angle(-55.0)
    elif action in RIFLE_ACTIONS and view == "front" and pose.get("trigger") is not None:
        hand = pose["trigger"]
        d = _unit(-0.75, -0.65)
        flip = -1
    else:
        hand = pose.get("right")
        d = _unit(-0.45, -1.0) if view == "front" else _unit(0.45, -1.0)
        flip = -1 if view == "front" else 1
    if hand is None:
        hidden = pose.get("right_hidden")
        if hidden is None:
            return tile
        d = _fit_blade(hidden, _poke_out(hidden, d, src[..., 3] >= 128))
        _composite_under(tile, _clip_weapon(_draw_saber(hidden, d, flip)))
        return tile
    return _grip_saber(tile, src, hand, d, flip, False, None, (action, view, col))


# ----------------------------------------------------------------------------------------------
# Frame rendering
# ----------------------------------------------------------------------------------------------

def _helmet_spire_len(recipe: dict) -> int:
    style = recipe.get("style")
    if not style:
        return 0
    desired = 6 if ARMOR_STYLES[style]["helmet"] == "qing" else 4
    cell = _composite_cell(recipe, "idle", "front", 0)
    cell.pin_feet()
    hb = cell.head_bbox()
    if hb is None:
        return desired
    extra = 2 if ARMOR_STYLES[style]["helmet"] == "qing" else 1
    cup = hb[1] - extra - 1
    return max(2, min(desired, cup - CONTENT_TOP_MIN))


def _snap_inside(alpha: np.ndarray, x: float, y: float) -> tuple[float, float]:
    ys, xs = np.nonzero(alpha)
    if not len(ys):
        return x, y
    i = int(np.argmin((xs - x) ** 2 + (ys - y) ** 2))
    return float(xs[i]), float(ys[i])


def _poke_out(origin: tuple[float, float], d: tuple[float, float], alpha: np.ndarray,
              u0: float = 3.0, u1: float = 18.0, need: int = 7) -> tuple[float, float]:
    """Rotate a hidden-hand weapon until enough of it emerges past the body silhouette to read clearly."""
    base = math.degrees(math.atan2(d[1], d[0]))
    for step in (0, 1, -1, 2, -2, 3, -3, 4, -4, 5, -5, 6, -6, 8, -8, 10, -10, 12, -12):
        dd = _angle(base + step * 10.0)
        out = 0
        for u in np.arange(u0, u1, 1.0):
            x, y = int(round(origin[0] + u * dd[0])), int(round(origin[1] + u * dd[1]))
            if 1 <= x < CELL_W - 1 and 1 <= y <= CONTENT_BOTTOM and not alpha[y, x]:
                out += 1
        if out >= need:
            return dd
    return d


def _restore_face(cell: Cell, recipe: dict) -> None:
    """LPC shoot frames draw the trigger arm across the face and cut the head layer behind it; put the full
    idle head (head + hair/hat/mask layers) back so the cheek weld shows a real face behind the stock."""
    hb = cell.head_bbox()
    ref = _composite_cell(recipe, "idle", "side", 0)
    ref.pin_feet()
    rb = ref.head_bbox()
    if hb is None or rb is None:
        return
    dx, dy = hb[0] - rb[0], hb[1] - rb[1]
    sel = np.isin(ref.cat, (CAT_HEAD, CAT_HAIR))
    sel = _shift(sel, dx, dy)
    for name in ("rgba", "cat", "head", "body_lum"):
        arr = getattr(cell, name)
        arr[sel] = _shift(getattr(ref, name), dx, dy)[sel]


def _paint_rear_arm(cell: Cell) -> Blob | None:
    """Raised trigger elbow + fist on the pistol grip, just under the cheek (shared by base + variants)."""
    hb = cell.head_bbox()
    if hb is None:
        return None
    bore = hb[1] + RAIL_FROM_HEAD_TOP + 1
    gx = hb[2] - 4
    blobs = _hand_blobs(cell)
    ref = max(blobs, key=lambda b: b.x1) if blobs else None
    light, dark = _skin_shades(cell.rgba, ref) if ref is not None else ((236, 188, 150), (190, 130, 100))
    sleeve_px = cell.rgba[cell.cat == CAT_CLOTH][:, :3]
    sleeve = tuple(int(c) for c in np.median(sleeve_px, axis=0)) if len(sleeve_px) else STEEL_DK
    arm = [(x, y) for y, x0, x1 in ((bore + 2, gx - 4, gx - 2), (bore + 3, gx - 6, gx - 2),
                                     (bore + 4, gx - 8, gx - 3), (bore + 5, gx - 8, gx - 5))
           for x in range(x0, x1 + 1)]
    fist = [(x, y) for x in range(gx - 1, gx + 2) for y in range(bore + 1, bore + 4)]
    shape = set(arm) | set(fist)
    for x, y in arm:
        _put(cell.rgba, x, y, IRON_DK if (x - gx) % 3 == 0 else sleeve)
        cell.cat[y, x] = CAT_ARMOR
    for x, y in fist:
        _put(cell.rgba, x, y, dark if (y == bore + 3 or x == gx - 1) else light)
        cell.cat[y, x] = CAT_BODY
        cell.body_lum[y, x] = 220.0
    for x, y in shape:
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if (nx, ny) not in shape and 0 <= nx < CELL_W and 0 <= ny < CELL_H and cell.rgba[ny, nx, 3] >= 128:
                _put(cell.rgba, nx, ny, OUTLINE_RGB)
                if cell.cat[ny, nx] == CAT_BODY:
                    cell.cat[ny, nx] = CAT_ARMOR
    return Blob(np.array([p[1] for p in fist]), np.array([p[0] for p in fist]), 220.0)


def _brace_stance(cell: Cell, crouch: int = 3, front_step: float = 4.0, back_step: float = 3.0,
                  torso_lean: int = 2, head_drop: int = 1, head_fwd: int = 3) -> None:
    """Athletic shooting crouch (side view, facing +x).

    Legs: compressed ``crouch`` px (rows resampled, foot row fixed) with a wide stride - the front foot steps
    forward along a bent-knee (sqrt) profile, the rear foot slides back linearly. Torso: resampled between the
    lowered neck and the crouched hips and sheared forward (0px at the waist -> ``torso_lean`` at the
    shoulders). Head (+ arms at cheek height): dropped only ``head_drop`` and pushed ``head_fwd`` forward so
    the eye line stays high and the cheek lands on the stock.
    """
    alpha = cell.alpha()
    rows = np.nonzero(alpha.any(axis=1))[0]
    hb = cell.head_bbox()
    if not len(rows) or hb is None:
        return
    top, bottom = int(rows.min()), int(rows.max())
    waist = cell.waist_y()
    neck = hb[3]
    if not top <= neck < waist < bottom - crouch - 2:
        return
    fxs = np.nonzero(alpha[max(waist, bottom - 7):bottom + 1])[1]
    split = float(fxs.mean()) if len(fxs) else float(FOOT_X)
    names = ("rgba", "cat", "head", "body_lum")
    src = {n: getattr(cell, n) for n in names}
    out = {n: np.zeros_like(a) for n, a in src.items()}
    xs = np.arange(CELL_W)

    def blit(y_src: int, y_dst: int, mask: np.ndarray, dx: int) -> None:
        sx = xs[mask & alpha[y_src]]
        tx = sx + dx
        ok = (tx >= 0) & (tx < CELL_W)
        if 0 <= y_dst < CELL_H:
            for n in names:
                out[n][y_dst, tx[ok]] = src[n][y_src, sx[ok]]

    leg_top = waist + crouch
    span = bottom - waist
    for yo in range(leg_top, bottom + 1):
        t = (yo - leg_top) / max(1, bottom - leg_top)
        ys = waist + int(round(t * span))
        blit(ys, yo, xs <= split, -int(round(back_step * t)))
        blit(ys, yo, xs > split, int(round(front_step * math.sqrt(t))))
    out_top, out_bot = neck + head_drop + 1, waist + crouch - 1
    src_top, src_bot = neck + 1, waist - 1
    for yo in range(out_top, out_bot + 1):
        f = (yo - out_top) / max(1, out_bot - out_top)
        ys = src_top + int(round(f * (src_bot - src_top)))
        s = (waist - ys) / max(1, waist - neck - 1)
        blit(ys, yo, np.ones(CELL_W, dtype=bool), int(round(torso_lean * s)))
    for y in range(top, neck + 1):
        blit(y, y + head_drop, np.ones(CELL_W, dtype=bool), head_fwd)
    for n in names:
        setattr(cell, n, out[n])


def _render_frame(recipe: dict, action: str, anim: str, view: str, col: int, lpc_f: int, pin: bool,
                  spire_len: int, muzzle_prop: str) -> dict:
    cell = _composite_cell(recipe, anim, view, lpc_f)
    if pin:
        cell.pin_feet()
    rifle_side = view == "side" and action in RIFLE_ACTIONS
    if rifle_side:
        _restore_face(cell, recipe)
    style = recipe.get("style")
    hb = cell.head_bbox()
    if style and hb is not None:
        _apply_chinese_armor_details(cell.rgba, hb, cell.cat == CAT_ARMOR, style=style, view=view, cat=cell.cat)
        helm = _paint_helmet(cell.rgba, cell.head, hb, style, view, spire_len)
        cell.cat[helm] = CAT_HAIR
    if rifle_side:
        _brace_stance(cell)
    recoil = RECOIL.get(action, [0] * 16)[col] if view == "side" else 0
    if recoil:
        cell.shift(-recoil, 0, rows=slice(0, cell.waist_y()))
    grip_fist = _paint_rear_arm(cell) if rifle_side else None
    pose = _hand_pose(cell, action, view)
    pose["recoil"] = recoil
    if grip_fist is not None:
        pose["rear"] = grip_fist
    if view == "back" and ("swing" not in pose or "right" not in pose):
        # Hand hidden behind the torso: estimate it from the same LPC frame seen from the front
        ref = _composite_cell(recipe, anim, "front", lpc_f)
        if pin:
            ref.pin_feet()
        ref_pose = _hand_pose(ref, action, "front")
        alpha = cell.alpha()
        if "swing" not in pose and "swing" in ref_pose:
            pose["swing_hidden"] = _snap_inside(alpha, ref_pose["swing"].cx, ref_pose["swing"].cy)
        if "right" not in pose and "right" in ref_pose:
            rhb = ref_pose["head"]
            mirror = (rhb[0] + rhb[2]) - ref_pose["right"].cx
            pose["right_hidden"] = _snap_inside(alpha, mirror, ref_pose["right"].cy)

    tiles = {"base": cell.rgba.copy()}
    for pid in recipe.get("variants", []):
        tiles[pid] = _bake_weapon(cell, pose, pid, action, view, col)

    hand = None
    muzzle = None
    if view == "side" and action in RIFLE_ACTIONS:
        g = _rifle_side_geometry(muzzle_prop, pose)
        muzzle = g["muzzle"]
        if pose.get("rear") is not None:
            hand = pose["rear"].snap(*g["grip"])
        elif pose.get("front") is not None:
            hand = pose["front"].snap(pose["front"].cx, pose["front"].cy)
    if hand is None:
        if action in ATTACK_ACTIONS:
            b = pose.get("swing")
        elif view == "side":
            b = pose.get("near")
        else:
            b = pose.get("trigger") if action in RIFLE_ACTIONS else pose.get("right")
        hand = b.snap(b.cx, b.cy) if b is not None else _fallback_point(cell)
    return {"tiles": tiles, "hand": hand, "muzzle": muzzle}


def _lay_down(frames: dict[str, np.ndarray], hand: tuple[int, int]) -> tuple[dict[str, np.ndarray], tuple[int, int]]:
    """Rotate a standing frame 90° onto the ground (same transform for base + every variant)."""
    alpha = np.zeros((CELL_H, CELL_W), dtype=bool)
    for arr in frames.values():
        alpha |= arr[..., 3] >= 128
    ys, xs = np.nonzero(alpha)
    if not len(ys):
        return frames, hand
    x0, y0, x1, y1 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
    cw = x1 - x0
    rot = {k: np.rot90(a[y0:y1, x0:x1], k=1) for k, a in frames.items()}
    rh, rw = rot["base"].shape[:2]
    scale = 1.0
    if rw > CELL_W - 4:
        scale = (CELL_W - 4) / rw
        nw, nh = CELL_W - 4, max(8, int(rh * scale))
        rot = {k: np.asarray(Image.fromarray(np.ascontiguousarray(a), "RGBA").resize((nw, nh), Image.Resampling.NEAREST))
               for k, a in rot.items()}
        rh, rw = nh, nw
    bys = np.nonzero(rot["base"][..., 3] >= 128)[0]
    oy = CONTENT_BOTTOM - (int(bys.max()) if len(bys) else rh - 1)
    ox = (CELL_W - rw) // 2
    out = {}
    for k, a in rot.items():
        canvas = np.zeros((CELL_H, CELL_W, 4), dtype=np.uint8)
        for yy in range(rh):
            ty = yy + oy
            if 1 <= ty <= CONTENT_BOTTOM:
                canvas[ty, ox:ox + rw] = a[yy]
        out[k] = canvas
    hx, hy = hand[0] - x0, hand[1] - y0
    rx, ry = hy, cw - 1 - hx
    return out, (int(rx * scale) + ox, int(ry * scale) + oy)


# ----------------------------------------------------------------------------------------------
# Palette + quantization
# ----------------------------------------------------------------------------------------------

def _pack(rgb: np.ndarray) -> np.ndarray:
    rgb = rgb.astype(np.uint32)
    return (rgb[..., 0] << 16) | (rgb[..., 1] << 8) | rgb[..., 2]


def _protected_colors(recipe: dict) -> list[tuple[int, int, int]]:
    cols: list[tuple[int, int, int]] = []
    for tint in recipe.get("tint", {}).values():
        cols += _as_ramp(tint)
    style = recipe.get("style")
    if style:
        st = ARMOR_STYLES[style]
        cols += list(st["cloth"]) + [st["trim"], st["sash"], st["sash_dk"]] + DETAIL_COLORS
    for pid in recipe.get("variants", []):
        cols += WEAPON_COLORS[pid]
    seen, out = {OUTLINE_RGB}, []
    for c in cols:
        c = tuple(int(v) for v in c)
        if c not in seen:
            seen.add(c)
            out.append(c)
    return out


def _build_palette(sheets: list[Image.Image], protected: list[tuple[int, int, int]]) -> Palette:
    """Outline + exact procedural colors + median-cut of the remaining LPC colors (<= 48 total)."""
    pix = []
    for sh in sheets:
        arr = np.asarray(sh)
        pix.append(arr[arr[..., 3] >= 128][:, :3])
    allpix = np.concatenate(pix, axis=0) if pix else np.zeros((0, 3), np.uint8)
    packed = _pack(allpix)
    present = set(np.unique(packed).tolist())
    prot = [c for c in protected if int(_pack(np.array(c))) in present]
    prot_set = {int(_pack(np.array(c))) for c in prot} | {int(_pack(np.array(OUTLINE_RGB)))}
    colors = [OUTLINE_RGB] + prot[:47]
    slots = 48 - len(colors)
    rest = allpix[~np.isin(packed, list(prot_set))]
    if slots > 0 and len(rest):
        uniq = np.unique(rest, axis=0)
        if len(uniq) <= slots:
            extra = [tuple(int(v) for v in c) for c in uniq]
        else:
            img = Image.fromarray(rest.reshape(1, -1, 3).astype(np.uint8), "RGB")
            q = img.quantize(colors=slots, method=Image.Quantize.MEDIANCUT)
            raw = q.getpalette() or []
            extra = [tuple(raw[i:i + 3]) for i in range(0, slots * 3, 3)]
        for c in extra:
            if c not in colors and len(colors) < 48:
                colors.append(c)
    hexes = ["#%02x%02x%02x" % c for c in colors]
    return Palette("lpc_char", hexes, roles={"outline": "#1a1024", "shadow": "#00000066", "actor_tint": "#ffffff"})


def _finalize_sheet(raw: Image.Image, palette: Palette, rows: int, cols: int) -> np.ndarray:
    """Quantize every cell + 1px #1a1024 outline + binary alpha."""
    out_sheet = np.zeros((rows * CELL_H, cols * CELL_W, 4), dtype=np.uint8)
    out_sheet[..., :3] = OUTLINE_RGB
    color_map = {c: i for i, c in enumerate(palette.colors)}
    raw_arr = np.asarray(raw)
    for r in range(rows):
        for c in range(cols):
            cell_arr = raw_arr[r * CELL_H:(r + 1) * CELL_H, c * CELL_W:(c + 1) * CELL_W]
            if not (cell_arr[..., 3] >= 128).any():
                continue
            q_arr = np.asarray(quantize(Image.fromarray(cell_arr, "RGBA"), palette, alpha_threshold=128))
            indices = np.full((CELL_H, CELL_W), -1, dtype=np.int16)
            ys, xs = np.nonzero(q_arr[..., 3] == 255)
            for y, x in zip(ys, xs):
                indices[y, x] = color_map[tuple(int(v) for v in q_arr[y, x, :3])]
            outlined = add_outline(indices, palette)
            mask = outlined >= 0
            block = out_sheet[r * CELL_H:(r + 1) * CELL_H, c * CELL_W:(c + 1) * CELL_W]
            block[mask, :3] = palette._rgb[outlined[mask]]
            block[mask, 3] = 255
    return out_sheet


# ----------------------------------------------------------------------------------------------
# Character build
# ----------------------------------------------------------------------------------------------

def build_character(char_id: str, recipe: dict, out_root: Path) -> Path:
    folder = out_root / "characters" / char_id
    folder.mkdir(parents=True, exist_ok=True)
    variants = list(recipe.get("variants", []))
    muzzle_prop = next((p for p in variants if p in GUN_PROPS), "assault_rifle")
    spire_len = _helmet_spire_len(recipe)

    max_cols = max(len(f) for _, _, f, _, _, _, _ in ACTION_MAP)
    total_rows = len(ACTION_MAP) * 3
    size = (max_cols * CELL_W, total_rows * CELL_H)
    raw = {k: Image.new("RGBA", size, (0, 0, 0, 0)) for k in ["base"] + variants}

    actions_doc: dict = {}
    row_cursor = 0
    for name, lpc_anim, frame_list, fps, loop, stride_px, pin_foot in ACTION_MAP:
        dirs_doc: dict = {}
        for view in VIEWS:
            hands: list[list[int]] = []
            muzzles: list[list[int]] = []
            for col_idx, lpc_f in enumerate(frame_list):
                fr = _render_frame(recipe, name, lpc_anim, view, col_idx, lpc_f, pin_foot, spire_len, muzzle_prop)
                tiles, hand = fr["tiles"], fr["hand"]
                if name == "die" and col_idx >= 4:
                    tiles, hand = _lay_down(tiles, hand)
                for k, arr in tiles.items():
                    raw[k].paste(Image.fromarray(arr, "RGBA"), (col_idx * CELL_W, row_cursor * CELL_H))
                hands.append([int(hand[0]), int(hand[1])])
                if fr["muzzle"] is not None:
                    muzzles.append(fr["muzzle"])
            dirs_doc[view] = {"row": row_cursor, "hand": hands}
            if muzzles:
                dirs_doc[view]["muzzle"] = muzzles
            row_cursor += 1
        entry = {"frames": len(frame_list), "fps": fps, "loop": loop, "directions": dirs_doc}
        if stride_px is not None:
            entry["stride_px"] = stride_px
        actions_doc[name] = entry

    palette = _build_palette(list(raw.values()), _protected_colors(recipe))
    pal_doc = {"name": f"{char_id}_lpc", "colors": palette.hex_colors, "roles": palette.roles}
    (folder / "palette.json").write_text(json.dumps(pal_doc, indent=2) + "\n", encoding="utf-8")

    finals = {k: _finalize_sheet(im, palette, total_rows, max_cols) for k, im in raw.items()}
    final_arr = finals["base"]

    # Hand anchors must sit on opaque base pixels after quantization + outline
    for name, _, frame_list, *_ in ACTION_MAP:
        for view in VIEWS:
            spec = actions_doc[name]["directions"][view]
            r = spec["row"]
            for col_idx in range(len(frame_list)):
                sub = final_arr[r * CELL_H:(r + 1) * CELL_H, col_idx * CELL_W:(col_idx + 1) * CELL_W]
                hx, hy = spec["hand"][col_idx]
                hx, hy = max(0, min(CELL_W - 1, hx)), max(0, min(CELL_H - 1, hy))
                if sub[hy, hx, 3] != 255:
                    ys, xs = np.nonzero(sub[..., 3] == 255)
                    best = int(np.argmin((xs - hx) ** 2 + (ys - hy) ** 2))
                    hx, hy = int(xs[best]), int(ys[best])
                spec["hand"][col_idx] = [hx, hy]

    sheet_path = folder / "sheet.png"
    Image.fromarray(final_arr, "RGBA").save(sheet_path)
    vdir = folder / "variants"
    if variants:
        vdir.mkdir(exist_ok=True)
        for pid in variants:
            Image.fromarray(finals[pid], "RGBA").save(vdir / f"{pid}.png")
    if vdir.is_dir():
        for stale in vdir.glob("*.png"):
            if stale.stem not in variants:
                stale.unlink()

    idle_tile = final_arr[0:CELL_H, 0:CELL_W]
    ys_idle = np.nonzero(idle_tile[..., 3] == 255)[0]
    measured_h = int(ys_idle.max() - ys_idle.min() + 1)

    char_doc = {
        "schema_version": 1,
        "char_id": char_id,
        "title": recipe["title"],
        "cell": [CELL_W, CELL_H],
        "foot": [FOOT_X, FOOT_Y],
        "shadow_w": 18,
        "height_px": measured_h,
        "persona": recipe["persona"],
        "variants": variants,
        "muzzle_prop": muzzle_prop,
        "actions": actions_doc,
    }
    (folder / "character.json").write_text(json.dumps(char_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    source_doc = {
        "origin": "opensource_lpc",
        "provider": "LiberatedPixelCup",
        "model": "Universal-LPC-Spritesheet-Character-Generator",
        "prompt": ", ".join(recipe["layers"]),
        "seed": 0,
        "cost_usd": 0.0,
        "license": "OGA-BY 3.0 / CC-BY-SA 3.0 / GPL 3.0",
        "author": "LPC Contributors (see library/THIRD_PARTY_ASSETS.md); armor details + weapons procedural",
        "source_url": "https://github.com/LiberatedPixelCup/Universal-LPC-Spritesheet-Character-Generator",
        "input_hash": hashlib.sha256(sheet_path.read_bytes()).hexdigest()[:16],
        "created_at": CREATED_AT,
    }
    if variants:
        source_doc["variants"] = {pid: f"variants/{pid}.png" for pid in variants}
    (folder / "source.json").write_text(json.dumps(source_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return folder


def _sheet_for(cdir: Path, meta: dict) -> Image.Image:
    for pid in meta.get("variants", []):
        p = cdir / "variants" / f"{pid}.png"
        if p.is_file():
            return Image.open(p).convert("RGBA")
    return Image.open(cdir / "sheet.png").convert("RGBA")


def build_contact_sheet(char_dirs: list[Path], out_path: Path) -> Path:
    actions = ("idle", "walk", "run", "aim_rifle", "shoot_rifle", "slash", "hit", "die")
    scale = 3
    cw, ch = CELL_W * scale, CELL_H * scale
    sheet = Image.new("RGBA", (len(actions) * cw, len(char_dirs) * ch), (20, 24, 34, 255))
    for r, cdir in enumerate(char_dirs):
        meta = json.loads((cdir / "character.json").read_text(encoding="utf-8"))
        src = _sheet_for(cdir, meta)
        for c, act in enumerate(actions):
            spec = meta["actions"][act]
            row_idx = spec["directions"]["side"]["row"]
            col_idx = spec["frames"] - 1 if act == "die" else min(2 if act != "shoot_rifle" else 1, spec["frames"] - 1)
            tile = src.crop((col_idx * CELL_W, row_idx * CELL_H, (col_idx + 1) * CELL_W, (row_idx + 1) * CELL_H))
            vis = tile.resize((cw, ch), Image.Resampling.NEAREST)
            sheet.paste(vis, (c * cw, r * ch), vis)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)
    return out_path


def build_preview_sheet(out_path: Path) -> Path:
    """3x inspection sheet: armor (front/side/back) + weapons gripped across key actions."""
    plan = [
        ("ming_soldier", "ming_saber", [("idle", "front", 0), ("idle", "side", 0), ("idle", "back", 0),
                                        ("walk", "side", 1), ("walk", "side", 4), ("aim", "side", 1),
                                        ("slash", "side", 2), ("slash", "side", 3), ("slash", "side", 4),
                                        ("slash", "side", 5)]),
        ("qing_bannerman", "matchlock_gun", [("idle", "front", 0), ("idle", "side", 0), ("idle", "back", 0),
                                             ("walk", "side", 3), ("aim_rifle", "side", 1),
                                             ("shoot_rifle", "side", 0), ("shoot_rifle", "side", 1),
                                             ("shoot_rifle", "side", 2), ("aim_rifle", "front", 1),
                                             ("aim_rifle", "back", 1)]),
        ("ming_raider", "matchlock_gun", [("idle", "front", 0), ("idle", "side", 0), ("idle", "back", 0),
                                          ("run", "side", 2), ("aim_rifle", "side", 1),
                                          ("shoot_rifle", "side", 1), ("slash", "side", 4)]),
        ("apoc_survivor", "assault_rifle", [("idle", "front", 0), ("idle", "side", 0), ("walk", "side", 2),
                                            ("aim_rifle", "side", 0), ("aim_rifle", "side", 1),
                                            ("shoot_rifle", "side", 0), ("shoot_rifle", "side", 1),
                                            ("shoot_rifle", "side", 2), ("aim_rifle", "front", 1)]),
        ("apoc_raider", "assault_rifle", [("idle", "front", 0), ("idle", "side", 0), ("walk", "side", 5),
                                          ("aim_rifle", "side", 0), ("aim_rifle", "side", 1),
                                          ("shoot_rifle", "side", 0), ("shoot_rifle", "side", 1),
                                          ("shoot_rifle", "side", 2), ("aim_rifle", "back", 1)]),
    ]
    scale = 3
    cw, ch = CELL_W * scale, CELL_H * scale
    label_h = 14
    ncols = max(len(p[2]) for p in plan)
    img = Image.new("RGBA", (ncols * cw, len(plan) * (ch + label_h)), (34, 40, 52, 255))
    draw = ImageDraw.Draw(img)
    for r, (cid, pid, cells) in enumerate(plan):
        cdir = LIBRARY / "characters" / cid
        meta = json.loads((cdir / "character.json").read_text(encoding="utf-8"))
        src = Image.open(cdir / "variants" / f"{pid}.png").convert("RGBA")
        y0 = r * (ch + label_h)
        for c, (act, view, f) in enumerate(cells):
            spec = meta["actions"][act]
            row_idx = spec["directions"][view]["row"]
            f = min(f, spec["frames"] - 1)
            tile = src.crop((f * CELL_W, row_idx * CELL_H, (f + 1) * CELL_W, (row_idx + 1) * CELL_H))
            vis = tile.resize((cw, ch), Image.Resampling.NEAREST)
            img.paste(vis, (c * cw, y0 + label_h), vis)
            draw.text((c * cw + 3, y0 + 1), f"{cid[:10]} {act}:{view[:2]}{f}", fill=(255, 236, 140, 255))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path)
    return out_path


def build_variant_strips(char_dirs: list[Path]) -> list[Path]:
    """Debug strips: every side-view frame of every variant (2x) for frame-by-frame grip inspection."""
    out = []
    for cdir in char_dirs:
        meta = json.loads((cdir / "character.json").read_text(encoding="utf-8"))
        for pid in meta.get("variants", []):
            src = Image.open(cdir / "variants" / f"{pid}.png").convert("RGBA")
            rows = [(name, meta["actions"][name]) for name, *_ in ACTION_MAP]
            scale = 2
            img = Image.new("RGBA", (8 * CELL_W * scale, len(rows) * CELL_H * scale), (40, 46, 58, 255))
            for r, (name, spec) in enumerate(rows):
                ri = spec["directions"]["side"]["row"]
                for f in range(spec["frames"]):
                    tile = src.crop((f * CELL_W, ri * CELL_H, (f + 1) * CELL_W, (ri + 1) * CELL_H))
                    vis = tile.resize((CELL_W * scale, CELL_H * scale), Image.Resampling.NEAREST)
                    img.paste(vis, (f * CELL_W * scale, r * CELL_H * scale), vis)
            p = DEBUG_DIR / f"{cdir.name}__{pid}__side.png"
            p.parent.mkdir(parents=True, exist_ok=True)
            img.save(p)
            out.append(p)
    return out


def write_third_party_credits() -> list[str]:
    credits_csv = CACHE / "CREDITS.csv"
    authors_by_layer: dict[str, tuple[str, str]] = {}
    if credits_csv.is_file():
        with credits_csv.open(encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                fn = row["filename"]
                if fn.endswith("walk.png") or fn.endswith("hurt.png"):
                    layer = "/".join(fn.split("/")[:-1])
                    if layer not in authors_by_layer:
                        authors_by_layer[layer] = (row.get("authors", ""), row.get("licenses", ""))

    used_layers = sorted({l for r in CHARACTER_RECIPES.values() for l in r["layers"]})
    all_authors: set[str] = set()
    md_lines = [
        "# 第三方素材登记",
        "",
        "## 字体",
        "- Fusion Pixel 12px Proportional zh_hans（OFL-1.1，https://openfontlicense.org），作者 TakWolf（https://github.com/TakWolf/fusion-pixel-font），文件 `fonts/default.ttf`",
        "",
        "## 开源像素角色图层（Universal LPC Spritesheet Generator）",
        "- 仓库：https://github.com/LiberatedPixelCup/Universal-LPC-Spritesheet-Character-Generator",
        "- 商业许可：OGA-BY 3.0 / CC-BY-SA 3.0 / CC0 / GPL（仅使用 CREDITS.csv 中提供上述商业友好许可的图层）",
        "- 二次加工：明/清甲胄细节（甲钉、镶边、护心镜、铁臂手、钵胄/骁骑胄、盔枪、红缨、顿项/护耳）与武器（雁翎刀、鸟铳、突击步枪）均为本项目程序化逐帧绘制，叠加在下列 LPC 图层之上；衍生作品按 CC-BY-SA 3.0 / OGA-BY 3.0 署名",
        "",
    ]
    for layer in used_layers:
        auth, lic = authors_by_layer.get(layer, ("LPC Contributors", "OGA-BY 3.0, CC-BY-SA 3.0"))
        for a in auth.split(","):
            if a.strip():
                all_authors.add(a.strip())
        md_lines.append(f"- `{layer}` | 许可：{lic} | 作者：{auth}")

    (LIBRARY / "THIRD_PARTY_ASSETS.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return sorted(all_authors)


def main() -> int:
    char_dirs = []
    grip_report = {}
    for cid, rec in CHARACTER_RECIPES.items():
        start = len(GRIP_LOG)
        char_dirs.append(build_character(cid, rec, LIBRARY))
        seg = GRIP_LOG[start:]
        if seg:
            grip_report[cid] = {"saber_frames": len(seg), "gaps": [f"{a}.{v}.{c}" for a, v, c, ok in seg if not ok]}
    contact = build_contact_sheet(char_dirs, ROOT / "output" / "stage2_characters_contact_sheet.png")
    preview = build_preview_sheet(DEBUG_DIR / "armor_and_weapons_preview.png")
    strips = build_variant_strips(char_dirs)
    authors = write_third_party_credits()
    print(json.dumps({
        "characters": [p.name for p in char_dirs],
        "contact_sheet": str(contact),
        "preview": str(preview),
        "debug_strips": len(strips),
        "saber_grip": grip_report,
        "authors_count": len(authors),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
