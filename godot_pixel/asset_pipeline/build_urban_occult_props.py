#!/usr/bin/env python3
"""Deterministic urban-occult prop sheets: peachwood sword, yao claw, talisman, luopan, burst.

Pixels are binary alpha on a transparent (0, 0, 0, 0) ground, snapped to the character
palette, and finished with the 1px outline #1a1024. The held talisman is a slender 6x15
yellow slip inside a 14x20 cell, gripped at its midpoint. The luopan is a 14x10 hand
compass inside a 16x12 cell. Yao claws are three separated razor talons. The sword and
the burst stay on the ming_saber (36x20) and explosion_pack (64x64) grids.
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image

PIPELINE = Path(__file__).resolve().parent
ROOT = PIPELINE.parent
LIBRARY = ROOT / "library" / "props"
PALETTE_PATH = ROOT / "palettes" / "character.json"
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from qc_pixels import SOURCE_KEYS, qc_prop  # noqa: E402

# Exact entries from godot_pixel/palettes/character.json.
OUTLINE = (0x1A, 0x10, 0x24)
VOID = (0x0E, 0x0A, 0x14)
WHITE = (0xFF, 0xFF, 0xFF)
CREAM = (0xF4, 0xF0, 0xE6)
MIST = (0xD4, 0xCD, 0xC0)
WOOD_HI = (0xE0, 0xA5, 0x6A)
WOOD_RIDGE = (0xB8, 0x7A, 0x42)
WOOD_LIT = (0xA8, 0x6B, 0x42)
WOOD = (0x8D, 0x5A, 0x32)
WOOD_MID = (0x6B, 0x3F, 0x22)
WOOD_DK = (0x4E, 0x30, 0x18)
BRASS_HI = (0xF2, 0xD2, 0x8A)
BRASS = (0xC8, 0xA4, 0x5A)
GOLD = (0xF2, 0xD2, 0x4A)
GOLD_DK = (0xC4, 0x98, 0x20)
CORD_HI = (0xEC, 0xD4, 0xA8)
CORD = (0xC8, 0xAA, 0x78)
CINNABAR = (0xE0, 0x48, 0x48)
CINNABAR_MID = (0xC4, 0x5A, 0x62)
CINNABAR_DK = (0xA8, 0x28, 0x28)
ORANGE = (0xF2, 0x8C, 0x30)
EMBER = (0xC4, 0x5E, 0x14)
PURPLE = (0x90, 0x60, 0xD8)
PURPLE_DK = (0x64, 0x38, 0xA4)
PINK = (0xF2, 0x8C, 0xB4)
OBSIDIAN = (0x24, 0x1E, 0x2A)
OBSIDIAN_MID = (0x3A, 0x35, 0x44)
CYAN = (0x2A, 0xAF, 0xB8)
CYAN_HI = (0x7E, 0xCA, 0xF2)
TEAL = (0x1A, 0x74, 0x80)

PALETTE = {
    OUTLINE, VOID, WHITE, CREAM, MIST,
    WOOD_HI, WOOD_RIDGE, WOOD_LIT, WOOD, WOOD_MID, WOOD_DK,
    BRASS_HI, BRASS, GOLD, GOLD_DK, CORD_HI, CORD,
    CINNABAR, CINNABAR_MID, CINNABAR_DK, ORANGE, EMBER,
    PURPLE, PURPLE_DK, PINK, OBSIDIAN, OBSIDIAN_MID, CYAN, CYAN_HI, TEAL,
}

CREATED_AT = "2026-12-12T00:00:00Z"
SEED = 1644

# Cinnabar cloud-seal on a 7x13 grid. Vertical spine, three crossing waves, header and base bars.
_SEAL_ROWS = (
    ".#####.",
    "...#...",
    ".#.###.",
    "...#...",
    "##.#.##",
    ".#.#.#.",
    "...#...",
    ".#...#.",
    ".##.##.",
    "...#...",
    "..#.#..",
    "...#...",
    ".#####.",
)
SEAL = [(x, y) for y, row in enumerate(_SEAL_ROWS) for x, ch in enumerate(row) if ch == "#"]


class Pix:
    """One cell. Only fully opaque palette colors are written."""

    def __init__(self, width: int, height: int):
        self.w = width
        self.h = height
        self.buf = np.zeros((height, width, 4), dtype=np.uint8)
        self.cores: list[tuple[int, int, tuple[int, int, int]]] = []

    def put(self, x: int, y: int, color: tuple[int, int, int] | None) -> None:
        if color is None or not (0 <= x < self.w and 0 <= y < self.h):
            return
        self.buf[y, x, 0] = color[0]
        self.buf[y, x, 1] = color[1]
        self.buf[y, x, 2] = color[2]
        self.buf[y, x, 3] = 255

    def fill_rect(self, x0: int, y0: int, x1: int, y1: int, color: tuple[int, int, int]) -> None:
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                self.put(x, y, color)

    def blob(self, x: int, y: int, radius: int, color: tuple[int, int, int]) -> None:
        for oy in range(-radius, radius + 1):
            for ox in range(-radius, radius + 1):
                if max(abs(ox), abs(oy)) <= radius:
                    self.put(x + ox, y + oy, color)

    def disc(self, cx: int, cy: int, rx: int, ry: int, color) -> None:
        for y in range(cy - ry, cy + ry + 1):
            for x in range(cx - rx, cx + rx + 1):
                nx = 0.0 if rx == 0 else (x - cx) / rx
                ny = 0.0 if ry == 0 else (y - cy) / ry
                if nx * nx + ny * ny <= 1.0:
                    chosen = color(x, y, nx, ny) if callable(color) else color
                    self.put(x, y, chosen)

    def stroke(self, points: list[tuple[int, int]], fill: tuple[int, int, int], core_at, radius: int = 1) -> None:
        pts = polyline(points)
        for index, (x, y) in enumerate(pts):
            self.blob(x, y, radius, fill)
            self.cores.append((x, y, core_at(index)))


def polyline(points: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not points:
        return []
    out: list[tuple[int, int]] = []
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        steps = max(abs(x1 - x0), abs(y1 - y0), 1)
        for index in range(steps):
            mix = index / steps
            out.append((int(x0 + (x1 - x0) * mix + 0.5), int(y0 + (y1 - y0) * mix + 0.5)))
    out.append(points[-1])
    dedup = [out[0]]
    for point in out[1:]:
        if point != dedup[-1]:
            dedup.append(point)
    return dedup


def interp_y(poly: list[tuple[int, int]], x: int) -> float | None:
    for (x0, y0), (x1, y1) in zip(poly, poly[1:]):
        if x0 == x1:
            if x == x0:
                return (y0 + y1) / 2
            continue
        lo, hi = (x0, x1) if x0 <= x1 else (x1, x0)
        if lo <= x <= hi:
            mix = (x - x0) / (x1 - x0)
            return y0 + (y1 - y0) * mix
    return None


def outline(pix: Pix) -> None:
    opaque = pix.buf[..., 3] == 255
    padded = np.pad(opaque, 1, constant_values=False)
    edge = opaque & ~(
        padded[:-2, 1:-1] & padded[2:, 1:-1] & padded[1:-1, :-2] & padded[1:-1, 2:]
    )
    pix.buf[edge, 0] = OUTLINE[0]
    pix.buf[edge, 1] = OUTLINE[1]
    pix.buf[edge, 2] = OUTLINE[2]
    pix.buf[edge, 3] = 255


def is_interior(pix: Pix, x: int, y: int) -> bool:
    if not (0 <= x < pix.w and 0 <= y < pix.h) or pix.buf[y, x, 3] != 255:
        return False
    for ox, oy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        nx, ny = x + ox, y + oy
        if not (0 <= nx < pix.w and 0 <= ny < pix.h) or pix.buf[ny, nx, 3] != 255:
            return False
    return True


def paint_cores(pix: Pix) -> None:
    for x, y, color in pix.cores:
        if is_interior(pix, x, y):
            pix.put(x, y, color)


def blit_seal(pix: Pix, ox: int, oy: int, scale: int = 1) -> None:
    last = len(_SEAL_ROWS) - 1
    for x, y in SEAL:
        if y in (0, last):
            color = CINNABAR
        elif (x + y) % 4 == 0:
            color = CINNABAR_DK
        else:
            color = CINNABAR_MID if (x + y) % 3 == 0 else CINNABAR
        for dy in range(scale):
            for dx in range(scale):
                pix.put(ox + x * scale + dx, oy + y * scale + dy, color)


def wood_shade(x: int, y: int, along: float) -> tuple[int, int, int]:
    """Peachwood ramp: lit back, ridge, grain, shaded belly."""
    if along < 0.18:
        return WOOD_HI
    if along < 0.38:
        return WOOD_LIT
    if 0.42 <= along <= 0.58:
        return WOOD_RIDGE if (x + y) % 4 else WOOD_HI
    if (x * 2 + y) % 7 == 0:
        return WOOD_DK
    if along > 0.82:
        return WOOD_MID
    return WOOD


def fill_blade(pix: Pix, upper: list[tuple[int, int]], lower: list[tuple[int, int]]) -> None:
    x_start = min(upper[0][0], lower[0][0])
    x_end = max(upper[-1][0], lower[-1][0])
    for x in range(x_start, x_end + 1):
        top = interp_y(upper, x)
        bot = interp_y(lower, x)
        if top is None or bot is None:
            continue
        y0 = int(round(min(top, bot)))
        y1 = int(round(max(top, bot)))
        span = max(1, y1 - y0)
        for y in range(y0, y1 + 1):
            pix.put(x, y, wood_shade(x, y, (y - y0) / span))


def _ridge(upper, lower, x: int) -> int | None:
    top = interp_y(upper, x)
    bot = interp_y(lower, x)
    if top is None or bot is None:
        return None
    return int(round((top + bot) / 2))


def etch_blade(pix: Pix, upper, lower, glow: bool) -> None:
    """Dark carved groove, a few cinnabar ticks, and seven dipper dots. Wood stays visible."""
    for x in range(17, 33):
        mid = _ridge(upper, lower, x)
        if mid is not None and is_interior(pix, x, mid):
            pix.put(x, mid, WOOD_DK)
    for x in (20, 25, 30):
        mid = _ridge(upper, lower, x)
        if mid is None:
            continue
        for dy, color in ((-1, CINNABAR_DK), (0, CINNABAR), (1, CINNABAR_DK)):
            if is_interior(pix, x, mid + dy):
                pix.put(x, mid + dy, color)
    for x, dy in ((17, 1), (19, 0), (21, 1), (24, 0), (27, -1), (29, 0), (32, -1)):
        mid = _ridge(upper, lower, x)
        if mid is not None and is_interior(pix, x, mid + dy):
            pix.put(x, mid + dy, CINNABAR)
    if not glow:
        return
    for x in (18, 22, 26, 31):
        top = interp_y(upper, x)
        if top is None:
            continue
        y = int(round(min(top, interp_y(lower, x) or top))) + 1
        if is_interior(pix, x, y):
            pix.put(x, y, GOLD)


def draw_guard(pix: Pix) -> None:
    """Brass talisman guard: flared plate with a cinnabar cross seal."""
    pix.fill_rect(8, 8, 14, 9, BRASS_HI)
    pix.fill_rect(8, 15, 14, 16, GOLD_DK)
    pix.fill_rect(9, 10, 13, 14, BRASS)
    pix.fill_rect(10, 10, 12, 10, BRASS_HI)
    pix.put(9, 12, GOLD_DK)
    pix.put(13, 13, GOLD_DK)
    for dx, dy in ((0, 0), (0, -1), (0, 1), (-1, 0), (1, 0)):
        pix.put(11 + dx, 12 + dy, CINNABAR if dx == dy == 0 else CINNABAR_DK)


def draw_grip(pix: Pix) -> None:
    """Cord-wrapped handle. Foot (7, 12) sits on a highlighted wrap."""
    for x in range(4, 11):
        for y in range(11, 15):
            if y == 11:
                color = CORD_HI
            elif x % 2 == 0:
                color = CORD if y != 13 else CORD_HI
            else:
                color = WOOD_DK
            pix.put(x, y, color)
    pix.put(7, 12, CORD_HI)
    pix.blob(3, 14, 1, BRASS)
    pix.put(3, 13, BRASS_HI)
    pix.put(2, 14, GOLD_DK)
    pix.put(4, 14, GOLD)


def draw_tassel(pix: Pix, left: int, short: bool) -> None:
    y0 = 16 if short else 15
    for y in range(y0, 19):
        for x in range(left, left + 5):
            pix.put(x, y, CINNABAR_DK if x in (left, left + 4) or y in (y0, 18) else CINNABAR)
    cleft_x = left + 2
    if is_inside(pix, cleft_x, 17):
        pix.put(cleft_x, 17, CINNABAR_MID)


def is_inside(pix: Pix, x: int, y: int) -> bool:
    return 0 <= x < pix.w and 0 <= y < pix.h


def qi_core(index: int) -> tuple[int, int, int]:
    if index % 5 == 0:
        return CINNABAR
    if index % 5 == 2:
        return ORANGE
    return GOLD


def draw_sword(pose: str) -> Pix:
    pix = Pix(36, 20)
    if pose == "rest":
        upper, lower = [(11, 9), (34, 6)], [(11, 14), (34, 9)]
        tips = ((35, 7),)
        glow, tassel, short = False, 1, False
        arc = None
        sparks: tuple[tuple[int, int], ...] = ()
    elif pose == "rise":
        upper, lower = [(11, 8), (33, 3)], [(11, 13), (33, 7)]
        tips = ((34, 4), (35, 5))
        glow, tassel, short = True, 1, True
        # Trail stays under the raised blade with a clear gap, so it reads as qi and not a second edge.
        arc = [(15, 16), (22, 17), (29, 15)]
        sparks = ((30, 14),)
    else:
        upper, lower = [(11, 10), (34, 9)], [(11, 15), (34, 13)]
        tips = ((35, 11),)
        glow, tassel, short = True, 5, False
        arc = [(16, 5), (23, 2), (30, 4)]
        sparks = ((31, 3),)
    fill_blade(pix, upper, lower)
    for x, y in tips:
        pix.put(x, y, WOOD_LIT)
    draw_grip(pix)
    draw_tassel(pix, tassel, short)
    draw_guard(pix)
    if arc is not None:
        pix.stroke(arc, GOLD_DK, qi_core, 1)
    for x, y in sparks:
        pix.blob(x, y, 1, GOLD)
        pix.cores.append((x, y, WHITE))
    outline(pix)
    etch_blade(pix, upper, lower, glow)
    paint_cores(pix)
    return pix


def draw_palm(pix: Pix) -> None:
    """Compact obsidian grip. Foot (7, 12) is the highlighted knuckle."""
    pix.fill_rect(5, 10, 11, 14, OBSIDIAN)
    pix.put(4, 11, OBSIDIAN)
    pix.put(4, 12, OBSIDIAN_MID)
    pix.put(6, 10, OBSIDIAN_MID)
    pix.put(9, 10, OBSIDIAN_MID)
    pix.put(8, 13, OBSIDIAN_MID)
    pix.put(7, 12, OBSIDIAN_MID)


# Three shallow curves. They share a root at the grip, then fan so the blades
# stay several pixels apart. A steep merge here is what made the old claw a club.
CLAW_POSES = {
    "rest": [
        [(10, 11), (14, 6), (20, 4), (28, 3), (34, 3)],
        [(10, 12), (16, 11), (24, 11), (34, 12)],
        [(10, 13), (14, 16), (20, 17), (28, 17), (34, 16)],
    ],
    "rise": [
        [(10, 11), (14, 5), (20, 2), (28, 2), (34, 3)],
        [(10, 12), (16, 10), (24, 8), (34, 9)],
        [(10, 13), (16, 15), (24, 16), (34, 15)],
    ],
    "follow": [
        [(10, 11), (15, 6), (22, 4), (30, 3), (34, 3)],
        [(10, 12), (18, 11), (26, 11), (34, 11)],
        [(10, 13), (16, 16), (24, 17), (32, 17), (34, 17)],
    ],
}


def lay_ribbon(pix: Pix, points: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """3px ribbon: dark edges, bone core. One sample per column on a shallow curve."""
    centers: list[tuple[int, int]] = []
    for x, y in polyline(points):
        pix.put(x, y - 1, OBSIDIAN)
        pix.put(x, y + 1, OBSIDIAN)
        pix.put(x, y, CREAM)
        if not centers or centers[-1] != (x, y):
            centers.append((x, y))
    return centers


def tint_talon(pix: Pix, centers: list[tuple[int, int]]) -> None:
    """Bone-white shaft, obsidian root and notches, crimson-violet glowing tip."""
    total = max(1, len(centers) - 1)
    last = len(centers) - 1
    for index, (x, y) in enumerate(centers):
        remain = last - index
        if remain == 0:
            color = CINNABAR
        elif remain == 1:
            color = PURPLE
        elif remain == 2:
            color = PINK
        elif remain <= 4:
            color = PURPLE if remain % 2 else CINNABAR_DK
        elif index / total <= 0.14:
            color = OBSIDIAN_MID
        elif index % 4 == 0:
            color = WHITE
        elif index % 4 == 2:
            color = OBSIDIAN_MID
        else:
            color = CREAM
        pix.put(x, y, color)


def draw_claw(pose: str) -> Pix:
    pix = Pix(36, 20)
    draw_palm(pix)
    ribbons = [lay_ribbon(pix, curve) for curve in CLAW_POSES[pose]]
    outline(pix)
    for centers in ribbons:
        tint_talon(pix, centers)
    pix.put(7, 12, OBSIDIAN_MID)
    return pix


def paper_color(x: int, y: int) -> tuple[int, int, int]:
    if x <= 3 or x >= 12:
        return GOLD_DK
    if y >= 17 or x == 4:
        return BRASS
    if y <= 5 or x >= 11:
        return BRASS_HI
    return GOLD


# 6px by 15px slip. Foot (7, 11) is the vertical midpoint of y=4..18.
_TALISMAN_X0 = 4
_TALISMAN_X1 = 9
_TALISMAN_Y0 = 4
_TALISMAN_Y1 = 18
# Vertical cinnabar only. A full-width row here is the lid that read as a bucket.
_RUNE = (
    ".RR.",
    "..R.",
    ".RR.",
    ".R..",
    "DRR.",
    "..R.",
    ".RR.",
    "R.R.",
    ".R..",
    ".RRD",
    "..R.",
    "DRR.",
    ".R..",
)


def _paper_shade(x: int) -> tuple[int, int, int]:
    if x == _TALISMAN_X0 + 1:
        return BRASS_HI
    if x == _TALISMAN_X1 - 1:
        return GOLD_DK
    return GOLD


def _rune_color(ch: str, x: int, y: int) -> tuple[int, int, int]:
    if ch == "D":
        return CINNABAR_DK
    if (x + y) % 2 == 0:
        return CINNABAR
    return CINNABAR_MID


def _paint_strip(pix: Pix) -> None:
    for y in range(_TALISMAN_Y0, _TALISMAN_Y1 + 1):
        for x in range(_TALISMAN_X0, _TALISMAN_X1 + 1):
            pix.put(x, y, _paper_shade(x))
    for row_index, row in enumerate(_RUNE):
        y = _TALISMAN_Y0 + 1 + row_index
        for col_index, ch in enumerate(row):
            if ch == ".":
                continue
            x = _TALISMAN_X0 + 1 + col_index
            pix.put(x, y, _rune_color(ch, x, y))


def _spirit_color(heat: float, frame: int, cyan: bool) -> tuple[int, int, int]:
    flicker = (frame + int(heat * 5)) % 2
    if heat > 0.75:
        if cyan or flicker:
            return CYAN_HI if flicker == 0 else CYAN
        return WHITE if frame % 2 == 0 else GOLD
    if heat > 0.48:
        if cyan and heat > 0.6:
            return CYAN
        return GOLD if flicker == 0 else ORANGE
    if heat > 0.22:
        return ORANGE if flicker == 0 else GOLD
    return EMBER


# (x, top, base, cyan). Flames stay above the grip so the lower slip stays 6px wide.
_FLAMES = (
    (
        (6, 0, 5, True),
        (7, 1, 4, False),
        (3, 3, 5, True),
        (10, 2, 5, False),
        (5, 4, 4, False),
    ),
    (
        (5, 0, 4, True),
        (7, 0, 6, False),
        (8, 1, 5, True),
        (10, 3, 6, False),
        (2, 4, 5, True),
    ),
    (
        (8, 0, 3, True),
        (6, 0, 6, False),
        (4, 2, 5, True),
        (11, 1, 4, True),
        (7, 4, 5, False),
    ),
    (
        (5, 1, 6, False),
        (8, 0, 5, True),
        (9, 2, 5, False),
        (3, 2, 6, True),
        (11, 3, 4, True),
        (6, 0, 2, True),
    ),
)


def _paint_flames(pix: Pix, frame: int) -> None:
    for x, top, base, cyan in _FLAMES[frame]:
        span = max(1, base - top)
        for y in range(top, base + 1):
            heat = (base - y) / span
            pix.put(x, y, _spirit_color(heat, frame, cyan))


def draw_talisman(burning: int | None) -> Pix:
    pix = Pix(14, 20)
    _paint_strip(pix)
    outline(pix)
    if burning is not None:
        _paint_flames(pix, burning)
    return pix


def brass_shade(_x, _y, nx, ny) -> tuple[int, int, int]:
    light = -nx - ny
    if light > 0.45:
        return BRASS_HI
    if light < -0.28:
        return GOLD_DK
    return BRASS


def draw_luopan_body(pix: Pix) -> None:
    """14x10 mahogany case and a small brass dial. Foot (8, 8) sits on the lower rim."""
    for y in range(1, 11):
        for x in range(1, 15):
            if y <= 2:
                color = WOOD_LIT
            elif y == 10:
                color = WOOD_DK
            elif y == 9:
                color = WOOD_MID
            elif x <= 2:
                color = WOOD_LIT
            elif x >= 13:
                color = WOOD_MID
            else:
                color = WOOD
            pix.put(x, y, color)
    for x, y in (
        (1, 1), (2, 1), (1, 2),
        (14, 1), (13, 1), (14, 2),
        (1, 10), (2, 10), (1, 9),
        (14, 10), (13, 10), (14, 9),
    ):
        pix.buf[y, x] = (0, 0, 0, 0)
    pix.disc(8, 5, 4, 2, brass_shade)
    for y in range(3, 8):
        for x in range(4, 13):
            dx = (x - 8) / 4
            dy = (y - 5) / 2
            dist = dx * dx + dy * dy
            if 0.72 <= dist <= 1.0 and pix.buf[y, x, 3] == 255:
                pix.put(x, y, GOLD_DK)
    pix.disc(8, 5, 2, 1, CREAM)
    pix.put(7, 4, WHITE)
    pix.put(8, 4, MIST)
    for x, y in ((8, 3), (12, 5), (8, 7), (4, 5)):
        pix.put(x, y, CINNABAR)
    for x, y in ((3, 3), (12, 3), (3, 8), (12, 8)):
        pix.put(x, y, BRASS_HI)
    pix.put(8, 8, WOOD_LIT)


def draw_needle(pix: Pix, dx: int, dy: int) -> None:
    """Short red needle and a one-pixel gold tail, drawn after the outline."""
    pix.put(8 + dx, 5 + dy, CINNABAR)
    pix.put(8 + 2 * dx, 5 + 2 * dy, CINNABAR_DK)
    pix.put(8 - dx, 5 - dy, GOLD)
    pix.put(8, 5, OUTLINE)


# Active frames step the needle through a full turn: north, east, south, west.
NEEDLE_DIRS = ((0, -1), (1, 0), (0, 1), (-1, 0))
GLINTS = (
    ((9, 3, CYAN_HI), (10, 3, GOLD), (9, 4, CYAN)),
    ((12, 4, CYAN_HI), (12, 6, GOLD), (11, 5, WHITE)),
    ((9, 7, CYAN_HI), (7, 7, GOLD), (9, 6, CYAN)),
    ((4, 4, CYAN_HI), (4, 6, GOLD), (5, 5, WHITE)),
)


def draw_luopan(active: int | None) -> Pix:
    pix = Pix(16, 12)
    draw_luopan_body(pix)
    outline(pix)
    dx, dy = (0, -1) if active is None else NEEDLE_DIRS[active]
    draw_needle(pix, dx, dy)
    if active is not None:
        for x, y, color in GLINTS[active]:
            pix.put(x, y, color)
    pix.put(8, 8, WOOD_LIT)
    return pix


def oct_dist(dx: int, dy: int) -> int:
    ax, ay = abs(dx), abs(dy)
    return max(ax, ay) + min(ax, ay) // 2


def paint_circle_ring(pix: Pix, radius: int, thickness: int, frame: int) -> None:
    inner = radius - thickness
    for y in range(32 - radius - 1, 32 + radius + 2):
        for x in range(32 - radius - 1, 32 + radius + 2):
            dist = math.hypot(x - 32, y - 32)
            if inner < dist <= radius:
                band = (dist - inner) / max(1, thickness)
                if (x + y + frame) % 9 == 0:
                    color = WHITE
                elif band > 0.55:
                    color = GOLD if (x + frame) % 2 == 0 else BRASS_HI
                else:
                    color = ORANGE if (x + y) % 2 == 0 else CINNABAR
                pix.put(x, y, color)


def paint_octagon(pix: Pix, outer: int, thickness: int, frame: int, spread: float | None, spin: float) -> None:
    """Full bagua ring, or eight broken arcs when spread is set."""
    inner = outer - thickness
    for y in range(32 - outer - 2, 32 + outer + 3):
        for x in range(32 - outer - 2, 32 + outer + 3):
            dx, dy = x - 32, y - 32
            dist = oct_dist(dx, dy)
            if not (inner < dist <= outer):
                continue
            angle = math.atan2(dy, dx)
            sector = int((angle + math.pi) / (math.pi / 4)) % 8
            if spread is not None:
                center = spin + sector * math.pi / 4
                delta = (angle - center + math.pi) % (2 * math.pi) - math.pi
                if abs(delta) > spread:
                    continue
            band = dist - inner
            if sector % 2 == 0:
                color = BRASS_HI if band >= thickness - 1 else GOLD
            else:
                color = CINNABAR if band > 1 else CINNABAR_DK
            if band == thickness // 2 and (x * 3 + y + frame) % 8 == 0:
                color = WHITE
            pix.put(x, y, color)


def rune_fragment(pix: Pix, x: int, y: int, turn: int) -> None:
    """Short cinnabar squiggle, thick enough that the outline leaves a red core."""
    path = [(x, y), (x + 2, y + 1), (x + 1, y + 3), (x + 3, y + 4), (x + 2, y + 6)]
    if turn % 2:
        path = [(x, y), (x - 2, y + 1), (x - 1, y + 3), (x - 3, y + 5)]
    pix.stroke(path, CINNABAR_DK, lambda index: CINNABAR if index % 2 == 0 else GOLD, 1)


def draw_burst_core(pix: Pix, frame: int) -> None:
    for y in range(24, 42):
        for x in range(26, 38):
            pix.put(x, y, paper_color(x - 24, y - 20))
    blit_seal(pix, 28, 26, 1)
    if frame == 1:
        # The seal blows out: a white-gold cross eats the middle of the charm.
        for offset in range(-3, 4):
            pix.put(32 + offset, 33, WHITE if abs(offset) < 2 else GOLD)
            pix.put(32, 33 + offset, WHITE if abs(offset) < 2 else BRASS_HI)
        pix.blob(32, 33, 1, WHITE)


def ray_core(index: int) -> tuple[int, int, int]:
    if index > 6:
        return WHITE
    if index % 2 == 0:
        return GOLD
    return ORANGE


def draw_burst(frame: int) -> Pix:
    pix = Pix(64, 64)
    if frame <= 1:
        draw_burst_core(pix, frame)
        paint_circle_ring(pix, 12 + frame * 4, 3 + frame, frame)
        for index in range(8):
            angle = index * math.pi / 4 + frame * 0.2
            length = 8 + frame * 6
            end_x = 32 + int(round(math.cos(angle) * length))
            end_y = 32 + int(round(math.sin(angle) * length))
            pix.stroke([(32, 32), (end_x, end_y)], GOLD_DK, ray_core, 1)
            pix.blob(end_x, end_y, 1, GOLD)
            pix.cores.append((end_x, end_y, WHITE if frame else GOLD))
    elif frame <= 5:
        outer = (0, 0, 14, 18, 23, 28)[frame]
        paint_octagon(pix, outer, 5, frame, None, 0.0)
        if frame <= 3:
            draw_burst_core(pix, 1)
            pix.disc(32, 32, 4, 4, lambda x, y, nx, ny: WHITE if abs(nx) + abs(ny) < 0.8 else GOLD)
        else:
            pix.disc(32, 32, 2, 2, WHITE if frame == 4 else GOLD)
        for index in range(8):
            angle = index * math.pi / 4
            rune_r = outer - 9
            rx = 32 + int(round(math.cos(angle) * rune_r))
            ry = 32 + int(round(math.sin(angle) * rune_r))
            if frame >= 3:
                rune_fragment(pix, rx - 1, ry - 3, index + frame)
            spark_r = outer + 3
            sx = 32 + int(round(math.cos(angle + 0.2) * spark_r))
            sy = 32 + int(round(math.sin(angle + 0.2) * spark_r))
            pix.blob(sx, sy, 1, ORANGE if index % 2 == 0 else GOLD)
            pix.cores.append((sx, sy, WHITE if index % 2 == 0 else CINNABAR))
    elif frame <= 9:
        outer = (0, 0, 0, 0, 0, 0, 16, 20, 24, 27)[frame]
        spread = (0, 0, 0, 0, 0, 0, 0.40, 0.32, 0.26, 0.20)[frame]
        spin = (frame - 6) * 0.28
        paint_octagon(pix, outer, 4, frame, spread, spin)
        if frame <= 7:
            pix.disc(32, 32, 8 - frame, 8 - frame, GOLD if frame == 6 else GOLD_DK)
        for index in range(8):
            angle = spin + index * math.pi / 4
            fx = 32 + int(round(math.cos(angle) * (outer + 4)))
            fy = 32 + int(round(math.sin(angle) * (outer + 4)))
            rune_fragment(pix, fx, fy, index + frame)
            ex = 32 + int(round(math.cos(angle + 0.35) * (outer + 1)))
            ey = 32 + int(round(math.sin(angle + 0.35) * (outer + 1)))
            pix.blob(ex, ey, 1, EMBER if index % 2 else ORANGE)
            pix.cores.append((ex, ey, GOLD if index % 2 == 0 else CINNABAR))
    else:
        count = 16 if frame == 10 else 9
        radius = 18 if frame == 10 else 23
        colors = (
            (GOLD, CINNABAR, CYAN_HI, BRASS_HI, PURPLE, ORANGE, WHITE, CREAM)
            if frame == 10
            else (GOLD_DK, CINNABAR_DK, TEAL, PURPLE_DK, EMBER, BRASS, MIST, WOOD_RIDGE)
        )
        for index in range(count):
            angle = (0.4 if frame == 10 else 0.95) + index * (2 * math.pi / count)
            jitter = (index * 17) % 5 - 2
            x = 32 + int(round(math.cos(angle) * (radius + jitter)))
            y = 32 + int(round(math.sin(angle) * (radius - 2)))
            pix.blob(x, y, 1, colors[index % len(colors)])
        if frame == 10:
            for index, (x, y) in enumerate(((18, 16), (44, 20), (24, 40), (40, 42))):
                rune_fragment(pix, x, y, index)
    outline(pix)
    paint_cores(pix)
    return pix


def compose(tiles: dict[tuple[int, int], Pix], cols: int, rows: int, cell: tuple[int, int]) -> np.ndarray:
    cell_w, cell_h = cell
    sheet = np.zeros((rows * cell_h, cols * cell_w, 4), dtype=np.uint8)
    for (col, row), tile in tiles.items():
        if tile.buf.shape != (cell_h, cell_w, 4):
            raise RuntimeError(f"tile {(col, row)} is {tile.buf.shape}, expected {(cell_h, cell_w, 4)}")
        y, x = row * cell_h, col * cell_w
        sheet[y:y + cell_h, x:x + cell_w] = tile.buf
    return sheet


def write_prop(prop_id: str, meta: dict, sheet: np.ndarray, prompt: str) -> None:
    folder = LIBRARY / prop_id
    folder.mkdir(parents=True, exist_ok=True)
    image = Image.fromarray(sheet, "RGBA")
    image_path = folder / "sheet.png"
    image.save(image_path, format="PNG")
    (folder / "prop.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    source = {
        "origin": "procedural_pixel",
        "provider": "build_urban_occult_props",
        "model": "authored_pixel",
        "prompt": prompt,
        "seed": SEED,
        "cost_usd": 0.0,
        "license": "CC0-1.0",
        "author": "soundbook_pipeline",
        "source_url": "godot_pixel/asset_pipeline/build_urban_occult_props.py",
        "input_hash": hashlib.sha256(image_path.read_bytes()).hexdigest(),
        "created_at": CREATED_AT,
    }
    missing = [key for key in SOURCE_KEYS if key not in source]
    if missing:
        raise RuntimeError(f"source.json missing {missing}")
    (folder / "source.json").write_text(json.dumps(source, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    result = qc_prop(folder)
    if not result["ok"]:
        raise RuntimeError(f"{prop_id} failed qc_prop: {result['issues']}")


def check_sheet(prop_id: str, sheet: np.ndarray, cell: tuple[int, int], grid: tuple[int, int], used: list[tuple[int, int]], foot: tuple[int, int] | None, minimum: int) -> int:
    height, width = sheet.shape[:2]
    cell_w, cell_h = cell
    cols, rows = grid
    if (width, height) != (cell_w * cols, cell_h * rows):
        raise RuntimeError(f"{prop_id} sheet is {width}x{height}, expected {cell_w * cols}x{cell_h * rows}")
    alpha = sheet[..., 3]
    semi = int(np.count_nonzero((alpha != 0) & (alpha != 255)))
    if semi:
        raise RuntimeError(f"{prop_id} has {semi} semi-transparent pixels")
    opaque_rgb = sheet[alpha == 255][:, :3]
    if opaque_rgb.size:
        allowed = np.array(sorted(PALETTE), dtype=np.uint8)
        rgb = opaque_rgb.astype(np.uint8)
        match = (rgb[:, None, :] == allowed[None, :, :]).all(axis=2).any(axis=1)
        off = int((~match).sum())
        if off:
            raise RuntimeError(f"{prop_id} has {off} off-palette pixels")
    for x, y in ((0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1)):
        if tuple(int(v) for v in sheet[y, x]) != (0, 0, 0, 0):
            raise RuntimeError(f"{prop_id} corner {(x, y)} is {tuple(int(v) for v in sheet[y, x])}")
    total = 0
    for col, row in used:
        tile = sheet[row * cell_h:(row + 1) * cell_h, col * cell_w:(col + 1) * cell_w]
        count = int(np.count_nonzero(tile[..., 3] == 255))
        if count < minimum:
            raise RuntimeError(f"{prop_id} frame {(col, row)} only has {count} opaque pixels")
        if foot is not None:
            fx, fy = foot
            if tile[fy, fx, 3] != 255:
                raise RuntimeError(f"{prop_id} foot {foot} is transparent on frame {(col, row)}")
        total += count
    return total


def _bbox(alpha: np.ndarray) -> tuple[int, int, int, int]:
    ys, xs = np.where(alpha)
    return int(xs.min()), int(xs.max()), int(ys.min()), int(ys.max())


def _vertical_runs(column: np.ndarray) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    start = None
    for y, on in enumerate(column.tolist()):
        if on and start is None:
            start = y
        elif not on and start is not None:
            runs.append((start, y - 1))
            start = None
    if start is not None:
        runs.append((start, len(column) - 1))
    return runs


def _colors(tile: np.ndarray) -> set[tuple[int, int, int]]:
    opaque = tile[..., 3] == 255
    return {tuple(int(v) for v in px) for px in tile[opaque][:, :3]}


def assert_talisman(sheet: np.ndarray) -> None:
    cell_w, cell_h = 14, 20
    default = sheet[0:cell_h, 0:cell_w]
    alpha = default[..., 3] == 255
    x0, x1, y0, y1 = _bbox(alpha)
    if (x1 - x0 + 1, y1 - y0 + 1) != (6, 15):
        raise RuntimeError(f"talisman strip is {x1 - x0 + 1}x{y1 - y0 + 1}")
    if (y0 + y1) / 2 != 11 or not (x0 <= 7 <= x1):
        raise RuntimeError(f"talisman grip is not the midpoint of {(x0, y0)}-{(x1, y1)}")
    banned = {ORANGE, EMBER, CYAN, CYAN_HI, WHITE, BRASS}
    hit = _colors(default) & banned
    if hit:
        raise RuntimeError(f"default talisman has lid or flame colors {hit}")
    reds = {CINNABAR, CINNABAR_DK, CINNABAR_MID}
    interior = default[y0 + 1, x0 + 1:x1]
    red_count = sum(1 for px in interior if tuple(int(v) for v in px[:3]) in reds)
    if red_count >= (x1 - x0 - 1):
        raise RuntimeError("talisman top interior is a horizontal bar")
    for col in range(4):
        tile = sheet[cell_h:cell_h * 2, col * cell_w:(col + 1) * cell_w]
        colors = _colors(tile)
        if CYAN not in colors and CYAN_HI not in colors:
            raise RuntimeError(f"burning frame {col} missing cyan flame")
        if ORANGE not in colors and GOLD not in colors:
            raise RuntimeError(f"burning frame {col} missing gold flame")
        lower = tile[8:, :, 3] == 255
        xs = np.where(lower)[1]
        width = int(xs.max() - xs.min() + 1)
        if width != 6:
            raise RuntimeError(f"burning frame {col} lower body is {width}px wide")


def assert_luopan(sheet: np.ndarray) -> None:
    cell_w, cell_h = 16, 12
    frames = [(0, 0)] + [(col, 1) for col in range(4)]
    for col, row in frames:
        tile = sheet[row * cell_h:(row + 1) * cell_h, col * cell_w:(col + 1) * cell_w]
        x0, x1, y0, y1 = _bbox(tile[..., 3] == 255)
        size = (x1 - x0 + 1, y1 - y0 + 1)
        if size != (14, 10):
            raise RuntimeError(f"luopan frame {(col, row)} is {size[0]}x{size[1]}, expected 14x10")
        if tile[8, 8, 3] != 255:
            raise RuntimeError(f"luopan foot transparent on {(col, row)}")


def assert_claw_blades(sheet: np.ndarray) -> None:
    cell_w, cell_h = 36, 20
    for col, row in ((0, 0), (0, 1), (1, 1)):
        tile = sheet[row * cell_h:(row + 1) * cell_h, col * cell_w:(col + 1) * cell_w]
        colors = _colors(tile)
        for needed in (CREAM, CINNABAR, PURPLE):
            if needed not in colors:
                raise RuntimeError(f"claw frame {(col, row)} missing {needed}")
        separated = 0
        for x in range(16, 34):
            runs = _vertical_runs(tile[:, x, 3] == 255)
            if any(b - a + 1 > 4 for a, b in runs):
                raise RuntimeError(f"claw frame {(col, row)} col {x} thickened into {runs}")
            gaps = [a2 - b1 - 1 for (_, b1), (a2, _) in zip(runs, runs[1:])]
            if len(runs) >= 3 and gaps and min(gaps) >= 2:
                separated += 1
        if separated < 10:
            raise RuntimeError(f"claw frame {(col, row)} only {separated} widely separated columns")


def build_all() -> None:
    sword_cell = (36, 20)
    sword = compose(
        {(0, 0): draw_sword("rest"), (0, 1): draw_sword("rise"), (1, 1): draw_sword("follow")},
        2, 2, sword_cell,
    )
    claw = compose(
        {(0, 0): draw_claw("rest"), (0, 1): draw_claw("rise"), (1, 1): draw_claw("follow")},
        2, 2, sword_cell,
    )
    paper_cell = (14, 20)
    paper = compose(
        {(0, 0): draw_talisman(None), **{(col, 1): draw_talisman(col) for col in range(4)}},
        4, 2, paper_cell,
    )
    luopan_cell = (16, 12)
    luopan = compose(
        {(0, 0): draw_luopan(None), **{(col, 1): draw_luopan(col) for col in range(4)}},
        4, 2, luopan_cell,
    )
    burst_cell = (64, 64)
    burst = compose({(col, 0): draw_burst(col) for col in range(12)}, 12, 1, burst_cell)

    sword_used = [(0, 0), (0, 1), (1, 1)]
    claw_used = sword_used
    paper_used = [(0, 0)] + [(col, 1) for col in range(4)]
    luopan_used = [(0, 0)] + [(col, 1) for col in range(4)]
    burst_used = [(col, 0) for col in range(12)]

    reports = []
    for prop_id, sheet, cell, grid, used, foot, minimum in (
        ("peachwood_sword", sword, sword_cell, (2, 2), sword_used, (7, 12), 80),
        ("yao_claw", claw, sword_cell, (2, 2), claw_used, (7, 12), 70),
        ("talisman_paper", paper, paper_cell, (4, 2), paper_used, (7, 11), 70),
        ("luopan", luopan, luopan_cell, (4, 2), luopan_used, (8, 8), 80),
        ("talisman_burst", burst, burst_cell, (12, 1), burst_used, None, 24),
    ):
        opaque = check_sheet(prop_id, sheet, cell, grid, used, foot, minimum)
        reports.append((prop_id, sheet.shape[1], sheet.shape[0], opaque))
    assert_talisman(paper)
    assert_luopan(luopan)
    assert_claw_blades(claw)

    write_prop(
        "peachwood_sword",
        {
            "schema_version": 1,
            "prop_id": "peachwood_sword",
            "title": "桃木剑",
            "world": "modern",
            "era": "modern",
            "role": "weapon",
            "holdable": True,
            "tags": ["法器", "道士", "武器"],
            "cell": [36, 20],
            "foot": [7, 12],
            "states": {
                "default": {"row": 0, "frames": 1, "fps": 1, "loop": False},
                "swing": {"row": 1, "frames": 2, "fps": 12, "loop": False},
            },
        },
        sword,
        "straight peachwood jian with carved cinnabar runes and dipper dots, brass talisman guard, cord-wrapped grip, red silk tassel, and a two-frame golden-cinnabar qi slash",
    )
    write_prop(
        "yao_claw",
        {
            "schema_version": 1,
            "prop_id": "yao_claw",
            "title": "妖爪",
            "world": "modern",
            "era": "modern",
            "role": "weapon",
            "holdable": True,
            "tags": ["妖物", "怪谈", "武器"],
            "cell": [36, 20],
            "foot": [7, 12],
            "states": {
                "default": {"row": 0, "frames": 1, "fps": 1, "loop": False},
                "swing": {"row": 1, "frames": 2, "fps": 12, "loop": False},
            },
        },
        claw,
        "three widely separated razor-thin bone-white and obsidian talons with glowing crimson-violet tips and clear gaps between the blades",
    )
    write_prop(
        "talisman_paper",
        {
            "schema_version": 1,
            "prop_id": "talisman_paper",
            "title": "黄符",
            "world": "modern",
            "era": "modern",
            "role": "prop",
            "holdable": True,
            "tags": ["法器", "道士", "符箓"],
            "cell": [14, 20],
            "foot": [7, 11],
            "shadow_w": 4,
            "state_titles": {"default": "黄纸朱砂符", "burning": "燃起的符火"},
            "states": {
                "default": {"row": 0, "frames": 1, "fps": 1, "loop": False},
                "burning": {"row": 1, "frames": 4, "fps": 10, "loop": True},
            },
        },
        paper,
        "slender 6 by 15 yellow paper talisman with vertical cinnabar runes and no lid bar, gripped at the midpoint, plus four frames of orange-gold and cyan spiritual flame rising from the top and edges",
    )
    write_prop(
        "luopan",
        {
            "schema_version": 1,
            "prop_id": "luopan",
            "title": "风水罗盘",
            "world": "modern",
            "era": "modern",
            "role": "prop",
            "holdable": True,
            "tags": ["法器", "道士", "寻踪"],
            "cell": [16, 12],
            "foot": [8, 8],
            "shadow_w": 10,
            "state_titles": {"default": "铜盘静止", "active": "天池指针急转"},
            "states": {
                "default": {"row": 0, "frames": 1, "fps": 1, "loop": False},
                "active": {"row": 1, "frames": 4, "fps": 8, "loop": True},
            },
        },
        luopan,
        "compact 14 by 10 hand-sized brass and mahogany luopan with a small heaven pool and red needle; four-frame spin with gold-cyan glints",
    )
    write_prop(
        "talisman_burst",
        {
            "schema_version": 1,
            "prop_id": "talisman_burst",
            "title": "符咒金光",
            "world": "universal",
            "era": "universal",
            "role": "prop",
            "holdable": False,
            "stands": "ground",
            "tags": ["特效", "除魔", "符箓"],
            "cell": [64, 64],
            "foot": [32, 62],
            "states": {
                "default": {"row": 0, "frames": 12, "fps": 14, "loop": False},
            },
        },
        burst,
        "twelve-frame talisman burst: cinnabar flash core, expanding golden and cinnabar octagonal bagua shockwave, dispersing rune embers, fading spiritual motes",
    )
    for prop_id, width, height, opaque in reports:
        print(f"{prop_id} {width}x{height} opaque={opaque} corners=0,0,0,0 qc=ok")


if __name__ == "__main__":
    build_all()
