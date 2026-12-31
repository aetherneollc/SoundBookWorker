#!/usr/bin/env python3
"""Build pixel scene packs for the twelve story locations.

The master is 320×320. Street grounds keep three depth bands (sidewalk at
far y=204, a lit curb face at mid y=222, grained asphalt at near y=240).
``--backend hybrid`` may ask the free Kolors model for a distant sky plate on
three exteriors; any miss, rate limit or wait past ``--ai-timeout`` drops back
to the procedural plate. Every color is snapped with ``quantize``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
from pathlib import Path

import numpy as np
from PIL import Image

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

import pixelize as pixelize_mod  # noqa: E402
from scene_templates import (  # noqa: E402
    AI_NEGATIVE,
    AI_PLATES,
    GROUND,
    SCENES,
    get_scene,
    scene_document,
)

ROOT = PIPELINE.parent
LIBRARY = ROOT / "library" / "scenes"
SKY_CACHE = PIPELINE / ".cache" / "scene_plates"
CREATED_AT = "2026-12-03T00:00:00Z"
MASTER = 320

BAYER = np.array(
    [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]],
    dtype=np.int32,
)

GLYPHS = {
    "0": (" ###", "#  #", "#  #", "#  #", " ###"),
    "1": (" #  ", "##  ", " #  ", " #  ", "####"),
    "2": ("####", "   #", "####", "#   ", "####"),
    "4": ("#  #", "#  #", "####", "   #", "   #"),
    "7": ("####", "   #", "  # ", " #  ", " #  "),
    "H": ("#  #", "#  #", "####", "#  #", "#  #"),
    "!": (" #  ", " #  ", " #  ", "    ", " #  "),
}


class Canvas:
    """Integer pixel buffer. Alpha is only ever 0 or 255."""

    def __init__(self, w: int = MASTER, h: int = MASTER, color=None):
        self.w = int(w)
        self.h = int(h)
        self.rgb = np.zeros((self.h, self.w, 3), dtype=np.uint8)
        self.a = np.zeros((self.h, self.w), dtype=np.uint8)
        self.under = np.zeros((self.h, self.w), dtype=bool)
        if color is not None:
            self.clear(color)

    def clear(self, color) -> None:
        self.rgb[:] = tuple(color[:3])
        self.a[:] = 255
        self.under[:] = False

    def _box(self, x, y, w, h):
        if w <= 0 or h <= 0:
            return None
        x0, y0 = max(0, int(x)), max(0, int(y))
        x1, y1 = min(self.w, int(x) + int(w)), min(self.h, int(y) + int(h))
        if x0 >= x1 or y0 >= y1:
            return None
        return x0, y0, x1, y1

    def fill(self, x, y, w, h, color, under: bool = False) -> None:
        box = self._box(x, y, w, h)
        if box is None or color is None:
            return
        x0, y0, x1, y1 = box
        self.rgb[y0:y1, x0:x1] = tuple(color[:3])
        self.a[y0:y1, x0:x1] = 255
        self.under[y0:y1, x0:x1] = under

    def put(self, x, y, color, under: bool = False) -> None:
        if color is None:
            return
        x, y = int(x), int(y)
        if 0 <= x < self.w and 0 <= y < self.h:
            self.rgb[y, x] = tuple(color[:3])
            self.a[y, x] = 255
            self.under[y, x] = under

    def hline(self, x, y, w, color, under: bool = False) -> None:
        self.fill(x, y, w, 1, color, under)

    def vline(self, x, y, h, color, under: bool = False) -> None:
        self.fill(x, y, 1, h, color, under)

    def rect(self, x, y, w, h, fill, edge=None, under: bool = False) -> None:
        if edge is None:
            self.fill(x, y, w, h, fill, under)
            return
        self.fill(x, y, w, h, edge, under)
        if w > 2 and h > 2:
            self.fill(x + 1, y + 1, w - 2, h - 2, fill, under)

    def _paint_mask(self, x, y, mask, color, under: bool = False) -> None:
        h, w = mask.shape
        x0, y0 = max(0, int(x)), max(0, int(y))
        x1, y1 = min(self.w, int(x) + w), min(self.h, int(y) + h)
        if x0 >= x1 or y0 >= y1:
            return
        sx0, sy0 = x0 - int(x), y0 - int(y)
        sub = mask[sy0:sy0 + (y1 - y0), sx0:sx0 + (x1 - x0)]
        view = self.rgb[y0:y1, x0:x1]
        view[sub] = tuple(color[:3])
        self.a[y0:y1, x0:x1][sub] = 255
        self.under[y0:y1, x0:x1][sub] = under

    def _stamp(self, x, y, pix, under: bool = False, mask=None) -> None:
        h, w = pix.shape[:2]
        x0, y0 = max(0, int(x)), max(0, int(y))
        x1, y1 = min(self.w, int(x) + w), min(self.h, int(y) + h)
        if x0 >= x1 or y0 >= y1:
            return
        sx0, sy0 = x0 - int(x), y0 - int(y)
        src = pix[sy0:sy0 + (y1 - y0), sx0:sx0 + (x1 - x0)]
        if mask is None:
            self.rgb[y0:y1, x0:x1] = src
            self.a[y0:y1, x0:x1] = 255
            self.under[y0:y1, x0:x1] = under
            return
        sub = mask[sy0:sy0 + (y1 - y0), sx0:sx0 + (x1 - x0)]
        self.rgb[y0:y1, x0:x1][sub] = src[sub]
        self.a[y0:y1, x0:x1][sub] = 255
        self.under[y0:y1, x0:x1][sub] = under

    def vgrad(self, x, y, w, h, colors, under: bool = False) -> None:
        colors = [tuple(c[:3]) for c in colors if c is not None]
        if w <= 0 or h <= 0 or not colors:
            return
        if len(colors) == 1 or int(h) == 1:
            self.fill(x, y, w, h, colors[0], under)
            return
        cols = np.asarray(colors, dtype=np.uint8)
        hh, ww = int(h), int(w)
        ys = np.arange(hh)
        xs = np.arange(ww)
        span = max(1, hh - 1)
        t = ys * (len(cols) - 1) / span
        i0 = np.clip(np.floor(t).astype(np.int32), 0, len(cols) - 2)
        frac = (t - i0) * 16.0
        bayer = BAYER[np.ix_(ys % 4, xs % 4)]
        hi = bayer < frac[:, None]
        pix = np.where(hi[..., None], cols[i0 + 1][:, None, :], cols[i0][:, None, :])
        self._stamp(x, y, pix, under)

    def hgrad(self, x, y, w, h, colors, under: bool = False) -> None:
        colors = [tuple(c[:3]) for c in colors if c is not None]
        if w <= 0 or h <= 0 or not colors:
            return
        if len(colors) == 1 or int(w) == 1:
            self.fill(x, y, w, h, colors[0], under)
            return
        cols = np.asarray(colors, dtype=np.uint8)
        hh, ww = int(h), int(w)
        ys = np.arange(hh)
        xs = np.arange(ww)
        t = xs * (len(cols) - 1) / max(1, ww - 1)
        i0 = np.clip(np.floor(t).astype(np.int32), 0, len(cols) - 2)
        frac = (t - i0) * 16.0
        bayer = BAYER[np.ix_(ys % 4, xs % 4)]
        hi = bayer < frac[None, :]
        pix = np.where(hi[..., None], cols[i0 + 1][None, :, :], cols[i0][None, :, :])
        self._stamp(x, y, pix, under)

    def speckle(self, x, y, w, h, color, chance, seed, under: bool = False) -> None:
        w, h = int(w), int(h)
        if w <= 0 or h <= 0 or chance <= 0 or color is None:
            return
        mask = np.random.default_rng(int(seed) & 0xFFFFFFFF).random((h, w)) < float(chance)
        self._paint_mask(x, y, mask, color, under)

    def disc(self, cx, cy, rx, ry, color, under: bool = False) -> None:
        rx, ry = int(rx), int(ry)
        if color is None:
            return
        if rx < 1 or ry < 1:
            self.put(cx, cy, color, under)
            return
        x0, y0 = int(cx) - rx, int(cy) - ry
        xs = np.arange(x0, int(cx) + rx + 1)
        ys = np.arange(y0, int(cy) + ry + 1)
        yy, xx = np.meshgrid(ys, xs, indexing="ij")
        mask = ((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2 <= 1.0
        self._paint_mask(x0, y0, mask, color, under)

    def light_pool(self, cx, cy, rx, ry, colors, seed, under: bool = False) -> None:
        colors = [tuple(c[:3]) for c in colors]
        rx, ry = int(rx), int(ry)
        if rx < 1 or ry < 1 or not colors:
            return
        x0, y0 = int(cx) - rx, int(cy) - ry
        xs = np.arange(x0, int(cx) + rx + 1)
        ys = np.arange(y0, int(cy) + ry + 1)
        yy, xx = np.meshgrid(ys, xs, indexing="ij")
        d = ((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2
        inside = d <= 1.0
        strength = np.clip(1.0 - np.sqrt(np.clip(d, 0, 1)), 0, 1)
        noise = np.random.default_rng(int(seed) & 0xFFFFFFFF).random(d.shape)
        cols = np.asarray(colors, dtype=np.uint8)
        band = np.clip((strength * (len(cols) - 1)).astype(np.int32), 0, len(cols) - 1)
        self._stamp(x0, y0, cols[band], under, inside & (noise < 0.08 + strength * 0.28))

    def line(self, x0, y0, x1, y1, color, under: bool = False) -> None:
        x0, y0, x1, y1 = int(x0), int(y0), int(x1), int(y1)
        dx, dy = abs(x1 - x0), abs(y1 - y0)
        sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
        err = dx - dy
        while True:
            self.put(x0, y0, color, under)
            if x0 == x1 and y0 == y1:
                break
            doubled = 2 * err
            if doubled > -dy:
                err -= dy
                x0 += sx
            if doubled < dx:
                err += dx
                y0 += sy

    def dashed_hline(self, x, y, w, color, dash=6, gap=4, phase=0, under: bool = False) -> None:
        period = max(1, int(dash) + int(gap))
        for i in range(max(0, int(w))):
            if (i + int(phase)) % period < int(dash):
                self.put(int(x) + i, y, color, under)

    def force_opaque(self, color) -> None:
        holes = self.a != 255
        if holes.any():
            self.rgb[holes] = tuple(color[:3])
        self.a[:] = 255

    def blend_under(self, image) -> bool:
        if image is None:
            return False
        arr = np.asarray(image.convert("RGBA"))
        if arr.shape[0] != self.h or arr.shape[1] != self.w:
            return False
        mask = self.under & (arr[..., 3] == 255)
        if not bool(mask.any()):
            return False
        self.rgb[mask] = arr[..., :3][mask]
        self.a[mask] = 255
        return True

    def image(self) -> Image.Image:
        out = np.zeros((self.h, self.w, 4), dtype=np.uint8)
        out[..., :3] = self.rgb
        out[..., 3] = self.a
        return Image.fromarray(out, "RGBA")


class Ink:
    def __init__(self, palette):
        self.palette = palette
        self.outline = self.tone("outline", 0)

    def tones(self, name: str) -> list:
        ramp = self.palette.ramps.get(name)
        if ramp:
            return list(ramp)
        return list(self.palette.colors)

    def tone(self, name: str, index: int = 0):
        cols = self.tones(name)
        if index < 0:
            index += len(cols)
        return cols[max(0, min(len(cols) - 1, index))]

    def has(self, name: str) -> bool:
        return bool(self.palette.ramps.get(name))

    def ramp(self, *names: str) -> list:
        for name in names:
            if self.has(name):
                return self.tones(name)
        return self.tones("wall")

    def brightest(self):
        return max(self.palette.colors, key=lambda c: c[0] + c[1] + 2 * c[2])


def outline_sprite(cv: Canvas, color) -> None:
    alpha = cv.a == 255
    if not bool(alpha.any()):
        return
    padded = np.pad(alpha, 1, constant_values=False)
    exposed = ~(padded[:-2, 1:-1] & padded[2:, 1:-1] & padded[1:-1, :-2] & padded[1:-1, 2:])
    cv.rgb[alpha & exposed] = tuple(color[:3])


def finish(cv: Canvas, palette, *, opaque: bool = False) -> Image.Image:
    if opaque:
        cv.force_opaque(palette.colors[0])
    return pixelize_mod.quantize(cv.image(), palette)


def blit_text(cv, x, y, text, color, scale: int = 1, gap: int = 1, under: bool = False) -> None:
    cursor = int(x)
    for ch in text:
        rows = GLYPHS.get(ch)
        if not rows:
            cursor += 4 * scale
            continue
        for ry, row in enumerate(rows):
            for rx, bit in enumerate(row):
                if bit == "#":
                    cv.fill(cursor + rx * scale, int(y) + ry * scale, scale, scale, color, under)
        cursor += len(rows[0]) * scale + gap


def spark(cv, x, y, color) -> None:
    """Five-point pixel star. A plus-shape would read as a medical cross."""
    cv.put(x + 4, y, color)
    cv.put(x + 4, y + 1, color)
    cv.fill(x + 1, y + 2, 7, 1, color)
    cv.fill(x + 2, y + 3, 5, 1, color)
    cv.put(x + 4, y + 4, color)
    for dx, dy in ((1, 5), (2, 5), (3, 6), (6, 5), (7, 5), (5, 6)):
        cv.put(x + dx, y + dy, color)


def crescent(cv, cx, cy, ink) -> None:
    color = ink.brightest()
    dim = ink.tone("light", -2)
    for y in range(cy - 8, cy + 9):
        for x in range(cx - 8, cx + 9):
            if (x - cx) ** 2 + (y - cy) ** 2 <= 56 and (x - cx - 4) ** 2 + (y - cy + 1) ** 2 >= 34:
                cv.put(x, y, color if (x + y) % 5 else dim)


def stars(cv, ink, seed: int, y1: int) -> None:
    rng = np.random.default_rng(seed)
    paper, warm = ink.brightest(), ink.tone("light", -1)
    for i in range(42):
        x = int(rng.integers(2, 318))
        y = int(rng.integers(2, max(3, y1)))
        cv.put(x, y, paper if i % 3 else warm)
        if i % 8 == 0:
            cv.put(x + 1, y, paper)


def puff(cv, ink, seed: int, y: int, count: int, scale: int) -> None:
    cols = ink.ramp("cloud", "snow", "sky")
    rng = np.random.default_rng(seed)
    for _ in range(count):
        cx = int(rng.integers(16, 304))
        cy = int(y + rng.integers(0, 18))
        rx = int(rng.integers(8, 8 + scale))
        ry = int(rng.integers(3, 4 + max(1, scale // 4)))
        cv.disc(cx, cy, rx, ry, cols[-1])
        cv.disc(cx - rx // 3, cy + 1, max(3, rx - 5), max(2, ry - 1), cols[0])
        cv.speckle(cx - rx, cy - ry, rx * 2, ry * 2, cols[min(1, len(cols) - 1)], 0.15, seed + cx)


def paint_sky(cv: Canvas, ink: Ink, mood: str, seed: int) -> None:
    sky = ink.tones("sky")
    if mood == "night":
        cv.vgrad(0, 0, 320, 176, sky[: min(4, len(sky))], under=True)
        cv.vgrad(0, 150, 320, 46, [sky[min(2, len(sky) - 1)], sky[min(3, len(sky) - 1)], ink.tone("light", 0)], under=True)
        crescent(cv, 168, 26, ink)
        stars(cv, ink, seed, 72)
    elif mood == "dusk":
        cv.vgrad(0, 0, 320, 210, sky, under=True)
        cv.disc(168, 40, 12, 12, ink.tone("light", -2))
        cv.disc(168, 40, 7, 7, ink.tone("light", -1))
        puff(cv, ink, seed, 16, 4, 14)
    elif mood == "snow":
        cv.vgrad(0, 0, 320, 170, sky, under=True)
        puff(cv, ink, seed, 10, 5, 20)
    else:
        cv.vgrad(0, 0, 320, 190, sky, under=True)
        cv.disc(168, 30, 8, 8, ink.tone("light", -1))
        cv.disc(168, 30, 4, 4, ink.brightest())
        puff(cv, ink, seed, 18, 5, 16)


def skyline(cv: Canvas, ink: Ink, seed: int, ground_y: int = 188, under: bool = True) -> None:
    wall = ink.tones("wall")
    rng = np.random.default_rng(seed)
    x = 0
    while x < MASTER:
        bw = int(rng.integers(18, 34))
        roof = int(rng.integers(34, 72))
        shade = wall[int(rng.integers(0, max(1, len(wall) // 2)))]
        cv.fill(x, roof, bw, ground_y - roof, shade, under=under)
        cv.hline(x, roof, bw, ink.outline)
        cv.hline(x, roof + 1, bw, wall[min(len(wall) - 1, 2)])
        cv.vline(x + bw // 2, roof - 7, 7, ink.outline)
        cv.hline(x + bw // 2 - 3, roof - 7, 7, ink.outline)
        lit = ink.tone("light", -2)
        wy = roof + 6
        while wy < min(ground_y - 6, roof + 48):
            wx = x + 3
            while wx < x + bw - 6:
                on = rng.random() < (0.55 if ink.palette.name in ("night", "dusk") else 0.2)
                cv.rect(wx, wy, 3, 4, lit if on else wall[0], ink.outline)
                wx += 7
            wy += 9
        x += bw


def brick_wall(cv, x, y, w, h, mortar, shades, seed, bw=9, bh=5) -> None:
    if w <= 0 or h <= 0:
        return
    shades = list(shades) or [mortar]
    cv.fill(x, y, w, h, mortar)
    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    row = 0
    yy = 0
    while yy < h - 1:
        off = 0 if row % 2 == 0 else bw // 2
        xx = -off
        col = 0
        while xx < w:
            shade = shades[(col + row) % len(shades)]
            if rng.random() < 0.16:
                shade = shades[int(rng.integers(0, len(shades)))]
            bx0 = max(xx + 1, 0)
            by0 = yy + 1
            bx1 = min(xx + bw - 1, w)
            by1 = min(yy + bh - 1, h)
            if bx1 > bx0 and by1 > by0:
                cv.fill(x + bx0, y + by0, bx1 - bx0, by1 - by0, shade)
                if (col + row) % 5 == 0 and by1 - by0 > 2:
                    cv.hline(x + bx0, y + by0, max(1, (bx1 - bx0) // 2), shades[-1])
            xx += bw
            col += 1
        yy += bh
        row += 1


def brick_band(cv, x, y, w, h, mortar, shades, seed) -> None:
    """Ground tiles whose courses grow toward the camera."""
    if w <= 0 or h <= 1:
        return
    shades = list(shades) or [mortar]
    cv.fill(x, y, w, h, mortar)
    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)
    yy = 0
    row = 0
    while yy < h - 1:
        t = yy / max(1, h - 1)
        bh = 4 + int(t * 3)
        bw = 8 + int(t * 6)
        if yy + bh > h:
            bh = h - yy
        off = (bw // 2) if row % 2 else 0
        xx = -off
        col = 0
        while xx < w:
            shade = shades[(col + row) % len(shades)]
            if rng.random() < 0.14:
                shade = shades[int(rng.integers(0, len(shades)))]
            bx0, by0 = max(xx + 1, 0), yy + 1
            bx1, by1 = min(xx + bw - 1, w), min(yy + bh - 1, h)
            if bx1 > bx0 and by1 > by0:
                cv.fill(x + bx0, y + by0, bx1 - bx0, by1 - by0, shade)
            xx += bw
            col += 1
        yy += bh
        row += 1


def asphalt(cv, y0, y1, colors, seed, snow=None) -> None:
    h = int(y1) - int(y0)
    if h <= 0:
        return
    cv.fill(0, y0, MASTER, h, colors[0])
    if len(colors) > 1:
        cv.speckle(0, y0, MASTER, h, colors[1], 0.18, seed)
    if len(colors) > 2:
        cv.speckle(0, y0, MASTER, h, colors[2], 0.06, seed + 1)
    if len(colors) > 3:
        cv.speckle(0, y0, MASTER, h, colors[3], 0.02, seed + 2)
    if snow:
        cv.speckle(0, y0, MASTER, h, snow[-1], 0.07, seed + 4)
        cv.speckle(0, y0, MASTER, h, snow[max(0, len(snow) - 2)], 0.04, seed + 5)


def lane_dashes(cv, x, y0, y1, color) -> None:
    y = int(y0)
    draw = True
    while y < int(y1):
        t = (y - y0) / max(1, y1 - y0)
        length = int(5 + t * 12)
        thick = 1 + int(t * 2)
        if draw:
            cv.fill(int(x) - thick // 2, y, thick, min(length, int(y1) - y), color)
        draw = not draw
        y += max(3, length)


def street_ground(cv: Canvas, ink: Ink, seed: int, *, snow: bool = False) -> None:
    sw0, sw1 = GROUND["sidewalk"]
    c0, c1 = GROUND["curb"]
    r0, r1 = GROUND["road"]
    if snow:
        mortar, shades = ink.tone("sidewalk", 0), ink.tones("snow")[1:] or ink.tones("snow")
        lip = ink.tone("snow", -1)
        mark = ink.brightest()
    else:
        walk = ink.tones("sidewalk")
        mortar, shades = walk[0], walk[1:] or walk
        lip = walk[-1]
        mark = ink.brightest()
    brick_band(cv, 0, sw0, MASTER, sw1 - sw0, mortar, shades, seed)
    # Tactile paving just before the curb, and a few damp joints.
    for x in range(6, MASTER, 8):
        cv.fill(x, sw1 - 5, 2, 2, shades[-1] if shades else lip)
    cv.speckle(0, sw0, MASTER, sw1 - sw0, mortar, 0.04, seed + 9)
    face = ink.tone("road", min(1, len(ink.tones("road")) - 1))
    seam = ink.tone("road", 0)
    cv.fill(0, c0, MASTER, 3, lip)
    cv.hline(0, c0, MASTER, mark)
    cv.hline(0, c0 + 2, MASTER, shades[0] if shades else face)
    cv.fill(0, c0 + 3, MASTER, c1 - (c0 + 3), face)
    for x in range(0, MASTER, 18):
        cv.vline(x, c0 + 3, c1 - (c0 + 3), seam)
        cv.fill(x + 1, c0 + 4, 2, 2, lip)
    cv.hline(0, c0 + 3, MASTER, ink.tone("sidewalk", min(1, len(ink.tones("sidewalk")) - 1)))
    cv.speckle(0, c0 + 3, MASTER, c1 - (c0 + 3), seam, 0.12, seed + 11)
    asphalt(cv, r0, r1, ink.tones("road"), seed + 3, ink.tones("snow") if snow else None)
    cv.fill(0, r0, MASTER, 3, ink.tone("road", 0))
    lane_dashes(cv, 160, r0 + 8, r1 - 2, mark)
    edge = ink.tone("road", -1)
    cv.line(70, r0 + 4, 28, r1 - 2, edge)
    cv.line(250, r0 + 4, 292, r1 - 2, edge)
    # Perspective crosswalk: broken stripes, thicker toward the camera.
    bands = ((250, 4, 96, 224), (262, 5, 78, 242), (276, 6, 58, 262), (294, 8, 36, 284))
    for y, thick, x0, x1 in bands:
        span = 7 + y // 40
        toggle = True
        x = x0
        while x < x1:
            if toggle:
                cv.fill(x, y, min(span, x1 - x), thick, mark)
            toggle = not toggle
            x += span + 3
    # Manhole on the near asphalt, inside the portrait crop.
    cv.disc(214, 286, 12, 5, ink.tone("road", 0))
    cv.disc(214, 286, 9, 3, ink.tone("road", min(2, len(ink.tones("road")) - 1)))
    cv.disc(214, 286, 2, 1, seam)


def wire(cv, x0, y0, x1, y1, sag, color) -> None:
    if x1 < x0:
        x0, x1, y0, y1 = x1, x0, y1, y0
    span = max(1, x1 - x0)
    for i, x in enumerate(range(int(x0), int(x1) + 1)):
        t = i / span
        y = int(round(y0 + (y1 - y0) * t + sag * 4 * t * (1 - t)))
        cv.put(x, y, color)


def glass_shop(cv, x, y, w, h, ink: Ink, kind: str, seed: int, lit: bool = True) -> None:
    outline = ink.outline
    cv.rect(x, y, w, h, ink.tone("wall", 1), outline)
    if w < 10 or h < 12:
        return
    ix, iy, iw, ih = x + 2, y + 2, w - 4, h - 4
    light = ink.tones("light")
    if not lit:
        cv.fill(ix, iy, iw, ih, ink.tone("wall", 0))
        for k in range(1, ih, 4):
            cv.put(ix + 2, iy + k, ink.tone("wall", 3))
        return
    cv.vgrad(ix, iy, iw, ih, [light[0], light[min(2, len(light) - 1)], light[min(3, len(light) - 1)]])
    for lx in (ix + iw // 3, ix + (2 * iw) // 3):
        cv.vline(lx, iy, 3, outline)
        cv.fill(lx - 1, iy + 3, 3, 2, light[-1])
    wood = ink.ramp("wood", "plaster", "wall")
    accent = ink.tones("accent")
    foliage = ink.ramp("foliage", "accent")
    shelves = 3 if ih >= 40 else 2
    top, bottom = iy + 9, iy + ih - 11
    for s in range(shelves):
        sy = top + (bottom - top) * s // max(1, shelves - 1 if shelves > 1 else 1)
        cv.hline(ix + 1, sy, iw - 2, wood[min(len(wood) - 1, 2)])
        px = ix + 2
        i = 0
        while px < ix + iw - 4:
            if kind == "books":
                cv.fill(px, sy - 8, 2, 8, accent[(i + s) % len(accent)])
                cv.put(px, sy - 8, light[-1])
                px += 3
            elif kind == "bakery":
                cv.disc(px + 2, sy - 3, 2, 2, light[max(0, len(light) - 2)])
                cv.put(px + 1, sy - 4, ink.brightest())
                px += 6
            elif kind == "florist":
                cv.disc(px + 2, sy - 5, 2, 2, foliage[i % len(foliage)])
                cv.vline(px + 2, sy - 3, 3, wood[0])
                cv.fill(px + 1, sy - 1, 3, 2, wood[min(1, len(wood) - 1)])
                px += 6
            else:
                bw = 3 + (i % 2)
                cv.fill(px, sy - 6, bw, 6, accent[(i + s) % len(accent)])
                cv.put(px, sy - 6, light[-1])
                cv.put(px, sy - 1, wood[0])
                px += bw + 1
            i += 1
    counter = iy + ih - 7
    cv.fill(ix + 1, counter, iw - 2, 6, wood[len(wood) // 2])
    cv.hline(ix + 1, counter, iw - 2, wood[-1])
    if iw > 22:
        cv.rect(ix + iw - 12, counter - 6, 8, 5, ink.tone("wall", 2), outline)
        cool = ink.tone("cool_light", -1) if ink.has("cool_light") else ink.tone("accent", min(4, len(accent) - 1))
        cv.fill(ix + iw - 11, counter - 5, 6, 3, cool)
    streak = ink.tone("cool_light", -1) if ink.has("cool_light") else ink.brightest()
    for k in range(2, ih - 2, 4):
        cv.put(ix + 2, iy + k, streak)
    cv.fill(ix, iy, iw, 2, ink.tone("wall", 0))


def _cool_glass(ink: Ink):
    if ink.has("cool_light"):
        return ink.tone("cool_light", 0)
    return ink.tone("accent", min(4, len(ink.tones("accent")) - 1))


def _shop_bottle(cv, x, y, ink: Ink, body) -> None:
    """One 8×20 bottle. Large enough to read as a bottle, not a color tick."""
    outline = ink.outline
    cv.rect(x + 2, y, 4, 4, ink.tone("light", -1), outline)
    cv.rect(x, y + 3, 8, 17, body, outline)
    cv.fill(x + 2, y + 8, 4, 4, ink.brightest())


def _shop_can(cv, x, y, ink: Ink) -> None:
    cv.rect(x, y, 8, 16, _cool_glass(ink), ink.outline)
    cv.fill(x + 1, y + 1, 6, 2, ink.brightest())
    cv.fill(x + 1, y + 6, 6, 3, ink.tone("accent", 0))


def _shop_onigiri(cv, x, y, ink: Ink) -> None:
    """A triangular rice ball with a nori band, about 15×12."""
    outline = ink.outline
    paper = ink.brightest()
    nori = ink.tone("foliage", min(1, len(ink.ramp("foliage")) - 1)) if ink.has("foliage") else ink.tone("accent", min(5, len(ink.tones("accent")) - 1))
    for index, width in enumerate((5, 7, 9, 11, 13, 15)):
        cv.fill(x + (15 - width) // 2, y + index * 2, width, 2, outline)
    for index, width in enumerate((3, 5, 7, 9, 11, 13)):
        cv.fill(x + 1 + (13 - width) // 2, y + 1 + index * 2, width, 2, paper)
    cv.fill(x + 3, y + 7, 9, 3, nori)


def _warm_room(cv, x, y, w, h, ink: Ink) -> None:
    """Flat warm bands. A dithered gradient reads as noise behind a few products."""
    light = ink.tones("light")
    top = light[min(len(light) - 1, 4)]
    mid = light[min(len(light) - 1, 3)]
    low = light[min(len(light) - 1, 1)]
    cv.fill(x, y, w, h, mid)
    cv.fill(x, y, w, max(3, h // 5), top)
    cv.fill(x, y + (2 * h) // 3, w, h - (2 * h) // 3, low)


def _shop_bento(cv, x, y, ink: Ink) -> None:
    wood = ink.ramp("wood", "wall")
    topping = ink.tone("foliage", 0) if ink.has("foliage") else ink.tone("accent", min(5, len(ink.tones("accent")) - 1))
    cv.rect(x, y, 14, 10, wood[min(1, len(wood) - 1)], ink.outline)
    cv.fill(x + 2, y + 2, 10, 3, ink.tone("light", -1))
    cv.fill(x + 3, y + 6, 3, 2, ink.tone("accent", 0))
    cv.fill(x + 8, y + 6, 3, 2, topping)


def _shop_bag(cv, x, y, ink: Ink) -> None:
    cv.rect(x, y, 10, 14, ink.tone("accent", 1), ink.outline)
    cv.fill(x + 2, y + 3, 6, 5, ink.tone("light", -1))
    cv.hline(x + 2, y + 9, 6, ink.outline)


def _shop_shelf(cv, x, y, w, ink: Ink) -> None:
    wood = ink.ramp("wood", "wall")
    cv.fill(x, y, w, 3, wood[min(len(wood) - 1, 1)])
    cv.hline(x, y, w, ink.outline)
    cv.vline(x + 2, y, 8, wood[0])
    cv.vline(x + w - 3, y, 8, wood[0])


def paint_konbini_window(cv, x, y, w, h, ink: Ink, kind: str) -> None:
    """A lit pane with a handful of distinct goods, not a wall of color bars."""
    outline = ink.outline
    cv.rect(x, y, w, h, ink.tone("wall", 0), outline)
    ix, iy, iw, ih = x + 3, y + 3, w - 6, h - 6
    if iw < 20 or ih < 24:
        return
    _warm_room(cv, ix, iy, iw, ih, ink)
    cv.fill(ix + 8, iy + 2, max(8, iw - 16), 2, ink.brightest())
    shelf = iy + 34
    _shop_shelf(cv, ix + 2, shelf, iw - 4, ink)
    if kind == "drinks":
        _shop_bottle(cv, ix + 4, shelf - 22, ink, _cool_glass(ink))
        _shop_can(cv, ix + 18, shelf - 16, ink)
        _shop_bottle(cv, ix + 32, shelf - 22, ink, ink.tone("accent", min(5, len(ink.tones("accent")) - 1)))
    else:
        _shop_onigiri(cv, ix + 1, shelf - 12, ink)
        _shop_bento(cv, ix + 18, shelf - 11, ink)
        _shop_bag(cv, ix + 34, shelf - 14, ink)
    counter = iy + ih - 8
    wood = ink.ramp("wood", "wall")
    cv.fill(ix + 2, counter, iw - 4, 6, wood[0])
    cv.hline(ix + 2, counter, iw - 4, outline)
    cv.vline(ix + 1, iy + 4, 8, ink.brightest())
    cv.hline(ix + 1, iy + 4, 6, ink.brightest())


def paint_konbini_door(cv, x, y, w, h, ink: Ink) -> None:
    """Glass door: a counter and one bottle, not another product wall."""
    outline = ink.outline
    cv.rect(x, y, w, h, ink.tone("wall", 0), outline)
    ix, iy, iw, ih = x + 2, y + 2, w - 4, h - 4
    _warm_room(cv, ix, iy, iw, ih, ink)
    cv.vline(x + w // 2, iy, 8, outline)
    cv.fill(x + w // 2 - 4, iy + 8, 8, 3, ink.brightest())
    wood = ink.ramp("wood", "wall")
    counter = iy + ih - 18
    cv.fill(ix, counter, iw, 12, wood[min(1, len(wood) - 1)])
    cv.hline(ix, counter, iw, outline)
    cv.rect(ix + 3, counter - 9, 12, 9, ink.tone("wall", 1), outline)
    cv.fill(ix + 4, counter - 7, 10, 4, _cool_glass(ink))
    _shop_bottle(cv, ix + iw - 11, counter - 22, ink, ink.tone("accent", 0))
    cv.vline(x + w // 2, y, h, outline)
    cv.rect(x + w // 2 - 5, y + 2, 10, 3, ink.tone("wall", min(3, len(ink.tones("wall")) - 1)), outline)
    cv.fill(x + 3, y + h // 2, 2, 6, ink.tone("light", -1))
    cv.fill(x + w - 5, y + h // 2, 2, 6, ink.tone("light", -1))


def paint_auto_door(cv, x, y, w, h, ink, seed) -> None:
    del seed
    paint_konbini_door(cv, x, y, w, h, ink)


def paint_leaf_door(cv, x, y, w, h, ink, glass: bool = True) -> None:
    wood = ink.ramp("wood", "plaster", "wall")
    cv.rect(x, y, w, h, wood[min(2, len(wood) - 1)], ink.outline)
    if glass and h > 24 and w > 14:
        pane = ink.tone("sky", min(1, len(ink.tones("sky")) - 1))
        cv.rect(x + 3, y + 3, w - 6, max(6, h // 2 - 6), pane, ink.outline)
        cv.vline(x + w // 2, y + 4, max(4, h // 2 - 8), ink.outline)
        cv.rect(x + 3, y + h // 2 + 1, w - 6, max(4, h // 2 - 6), wood[0], ink.outline)
    else:
        cv.rect(x + 3, y + 4, w - 6, max(4, h // 3), wood[0], ink.outline)
        cv.rect(x + 3, y + h // 2, w - 6, max(4, h // 3 - 2), wood[0], ink.outline)
    cv.fill(x + w - 6, y + int(h * 0.55), 2, 2, ink.tone("light", -1))


def awning(cv, x, y, w, h, c1, c2, shadow) -> None:
    stripe = 8
    i = 0
    xx = x
    while xx < x + w:
        cw = min(stripe, x + w - xx)
        cv.fill(xx, y, cw, max(1, h - 3), c1 if i % 2 == 0 else c2)
        cv.put(xx + cw // 2, y + h - 3, shadow)
        xx += stripe
        i += 1
    cv.fill(x, y + max(0, h - 2), w, min(2, h), shadow)


def sign_24h(cv, rect, ink: Ink) -> None:
    x, y, w, h = rect
    paper = ink.tone("light", max(0, len(ink.tones("light")) - 2))
    cv.rect(x, y, w, h, paper, ink.outline)
    cv.hline(x + 1, y + 1, w - 2, ink.tone("light", -1))
    cv.hline(x + 1, y + h - 2, w - 2, ink.tone("light", 1))
    lx = x + (w - 52) // 2
    ly = y + max(2, (h - 10) // 2)
    spark(cv, lx, ly, ink.tone("accent", 0))
    blit_text(cv, lx + 12, ly, "24H", ink.outline, scale=2, gap=1)
    crescent(cv, lx + 46, ly + 4, ink)


def icon_sign(cv, x, y, w, h, ink, kind: str) -> None:
    cv.rect(x, y, w, h, ink.tone("light", max(0, len(ink.tones("light")) - 2)), ink.outline)
    cx, cy = x + w // 2, y + h // 2
    if kind == "bakery":
        cv.disc(cx, cy + 1, 4, 3, ink.tone("light", -1))
        cv.hline(cx - 3, cy - 2, 6, ink.tone("accent", 1))
    elif kind == "books":
        for i, color_i in enumerate((0, 4, 2)):
            cv.fill(cx - 6 + i * 4, cy - 4, 3, 8, ink.tone("accent", color_i))
    else:
        cv.vline(cx, cy - 1, 6, ink.tone("foliage", 0) if ink.has("foliage") else ink.tone("accent", -1))
        cv.disc(cx, cy - 2, 3, 3, ink.tone("accent", 0))
        cv.disc(cx - 3, cy, 2, 2, ink.tone("accent", min(2, len(ink.tones("accent")) - 1)))


def ac_unit(cv, x, y, ink) -> None:
    cv.rect(x, y, 16, 8, ink.tone("wall", min(3, len(ink.tones("wall")) - 1)), ink.outline)
    for i in range(3):
        cv.hline(x + 2, y + 2 + i * 2, 12, ink.tone("wall", 0))
    cv.fill(x + 1, y + 8, 14, 2, ink.tone("wall", 0))


def doormat(cv, x, ink) -> None:
    cv.rect(x, 192, 18, 6, ink.tone("accent", 0), ink.outline)
    cv.hline(x + 2, 194, 14, ink.tone("accent", min(1, len(ink.tones("accent")) - 1)))


def puddle(cv, cx, cy, ink) -> None:
    cv.disc(cx, cy, 16, 4, ink.tone("sidewalk", 0))
    cv.dashed_hline(cx - 8, cy, 12, ink.tone("light", -1), dash=2, gap=2)
    cv.put(cx - 3, cy - 1, ink.brightest())
    cv.put(cx + 2, cy, ink.tone("light", -2))


def bollard(cv, x, ink) -> None:
    cv.rect(x, 196, 3, 12, ink.tone("wall", 2), ink.outline)
    cv.hline(x, 196, 3, ink.tone("accent", min(1, len(ink.tones("accent")) - 1)))


def props_on_walk(cv, ink, door_x) -> None:
    doormat(cv, door_x - 2, ink)
    puddle(cv, door_x + 28, 202, ink)
    bollard(cv, door_x - 22, ink)
    bollard(cv, door_x + 40, ink)
    cv.rect(door_x + 52, 190, 8, 12, ink.tone("wall", 1), ink.outline)
    cv.hline(door_x + 52, 190, 8, ink.tone("wall", min(4, len(ink.tones("wall")) - 1)))


def paint_konbini(cv, ink: Ink, spec: dict) -> dict:
    layout = spec["layout"]
    night = spec["time_of_day"] == "night"
    paint_sky(cv, ink, "night" if night else "dusk", spec["seed"])
    skyline(cv, ink, spec["seed"], under=False)
    x, y, w, h = layout["store"]
    wall = ink.tones("wall")
    brick_wall(cv, x, y, w, h, wall[0], wall[1:], spec["seed"], bw=8, bh=4)
    cv.fill(x - 2, y, w + 4, 3, ink.outline)
    cv.fill(x - 1, y + 3, w + 2, 2, wall[0])
    sign_24h(cv, layout["sign"], ink)
    awning(
        cv, layout["awning"][0], layout["awning"][1], layout["awning"][2], layout["awning"][3],
        ink.tone("accent", 0), ink.tone("accent", min(1, len(ink.tones("accent")) - 1)), wall[0],
    )
    paint_konbini_window(cv, *layout["window_l"], ink, "drinks")
    paint_konbini_window(cv, *layout["window_r"], ink, "food")
    dx, dy, dw, dh = layout["door"]
    paint_auto_door(cv, dx, dy, dw, dh, ink, spec["seed"])
    ac_unit(cv, *layout["ac"], ink)
    cv.vline(x + 6, y + 8, 28, wall[0])
    wire(cv, 8, 70, x + 8, 76, 5, ink.outline)
    wire(cv, x + w - 4, 74, 316, 58, 4, ink.outline)
    street_ground(cv, ink, spec["seed"], snow=False)
    props_on_walk(cv, ink, dx + 6)
    # Warm spill from the glass onto the mat.
    cv.light_pool(dx + dw // 2, 198, 34, 8, ink.tones("light")[-3:], spec["seed"] + 4)
    pole = draw_pole(ink, *layout["pole"]["size"])
    opened = open_auto_door(layout["door"][2], layout["door"][3], ink, spec["seed"])
    return {"occ": {layout["pole"]["file"]: pole}, "state": {"state_door_open.png": opened}}


def paint_shops(cv, ink: Ink, spec: dict) -> dict:
    layout = spec["layout"]
    paint_sky(cv, ink, "day", spec["seed"])
    skyline(cv, ink, spec["seed"] + 3, under=False)
    door = layout["door"]
    for index, shop in enumerate(layout["shops"]):
        paint_shop_bay(cv, ink, shop, spec["seed"] + index, door if shop["kind"] == "books" else None)
    street_ground(cv, ink, spec["seed"])
    props_on_walk(cv, ink, door[0])
    # Flower crates in front of the florist.
    cv.rect(250, 178, 10, 10, ink.tone("foliage", 0), ink.outline)
    cv.disc(255, 176, 4, 3, ink.tone("accent", 0))
    cv.rect(264, 180, 10, 8, ink.tone("foliage", min(1, len(ink.ramp("foliage")) - 1)), ink.outline)
    tree = draw_tree(ink, *layout["tree"]["size"])
    opened = open_room_door(door[2], door[3], ink)
    return {"occ": {layout["tree"]["file"]: tree}, "state": {"state_door_open.png": opened}}


def paint_shop_bay(cv, ink, shop, seed, state_door) -> None:
    x, w, kind = shop["x"], shop["w"], shop["kind"]
    colors = ink.tones("plaster") if kind == "bakery" and ink.has("plaster") else ink.tones("wall")
    brick_wall(cv, x, 74, w, 114, colors[0], colors[1:] or colors, seed, bw=8, bh=4)
    cv.fill(x, 72, w, 3, ink.outline)
    cv.fill(x, 75, w, 2, colors[0])
    icon_sign(cv, x + 10, 86, w - 20, 14, ink, kind)
    accents = ink.tones("accent")
    awning(cv, x + 2, 104, w - 4, 12, accents[shop["awning"] % len(accents)], ink.tone("light", -1), colors[0])
    if state_door and x <= state_door[0] < x + w:
        win_w = max(12, state_door[0] - x - 8)
        glass_shop(cv, x + 4, 120, win_w, 52, ink, kind, seed, lit=True)
        paint_leaf_door(cv, *state_door, ink, glass=True)
    else:
        glass_shop(cv, x + 4, 120, w - 30, 52, ink, kind, seed, lit=True)
        paint_leaf_door(cv, x + w - 24, 126, 18, 62, ink, glass=False)


def paint_snow(cv, ink: Ink, spec: dict) -> dict:
    layout = spec["layout"]
    paint_sky(cv, ink, "snow", spec["seed"])
    canyon = layout["canyon"]
    wall, snow, road, light = ink.tones("wall"), ink.tones("snow"), ink.tones("road"), ink.tones("light")
    y0, y1 = canyon["y0"], canyon["y1"]
    rng = np.random.default_rng(spec["seed"])

    def canyon_edges(y: int) -> tuple[int, int, float]:
        t = (y - y0) / max(1, (y1 - y0 - 1))
        left = int(canyon["far_left"] + (canyon["near_left"] - canyon["far_left"]) * t)
        right = int(canyon["far_right"] + (canyon["near_right"] - canyon["far_right"]) * t)
        return left, right, t

    for y in range(y0, y1):
        left, right, t = canyon_edges(y)
        facade = wall[2 if t < 0.55 else min(4, len(wall) - 1)]
        cv.hline(0, y, left, facade)
        cv.hline(right, y, MASTER - right, facade)
        cv.hline(left, y, max(1, right - left), road[0])
        span = max(1, right - left)
        cv.put(left + (y * 5) % span, y, road[1])
        if span > 8:
            cv.put(left + (y * 11) % span, y, road[min(2, len(road) - 1)])
        cv.put(max(0, left - 1), y, snow[-1])
        cv.put(max(0, left - 2), y, snow[max(0, len(snow) - 2)])
        cv.put(min(MASTER - 1, right), y, snow[-1])
        cv.put(min(MASTER - 1, right + 1), y, snow[max(0, len(snow) - 2)])
        if y % 9 == 0:
            cv.put(int(left * 0.45), y, wall[0])
            cv.put(int(right + (MASTER - right) * 0.45), y, wall[0])
    y = y0 + 6
    while y < y1 - 2:
        left, right, t = canyon_edges(y)
        length = int(3 + t * 7)
        cx = (left + right) // 2
        cv.fill(cx - 1, y, 2, min(length, y1 - y), ink.brightest())
        y += length + int(5 + t * 7)
    y = y0 + 10
    while y < y1 - 16:
        t = (y - y0) / max(1, y1 - y0)
        left = int(canyon["far_left"] + (canyon["near_left"] - canyon["far_left"]) * t)
        right = int(canyon["far_right"] + (canyon["near_right"] - canyon["far_right"]) * t)
        if left > 18:
            on = rng.random() < 0.6
            cv.rect(left - 16, y, 9, 7, light[-1] if on else wall[0], ink.outline)
        if right < 300:
            on = rng.random() < 0.5
            cv.rect(right + 6, y, 9, 7, light[-2] if on else wall[0], ink.outline)
        y += 16
    cv.hline(0, y0, canyon["far_left"], snow[-1])
    cv.hline(canyon["far_right"], y0, MASTER - canyon["far_right"], snow[-1])
    snow_shop(cv, ink, 4, 124, 84, 64, spec["seed"])
    snow_shop(cv, ink, 232, 118, 84, 70, spec["seed"] + 2)
    street_ground(cv, ink, spec["seed"], snow=True)
    cv.line(146, 192, 118, 316, ink.tone("road", 0))
    cv.line(178, 192, 206, 316, ink.tone("road", 0))
    cv.light_pool(96, 150, 26, 18, light[-3:], spec["seed"] + 6)
    lamp = draw_lamp(ink, *layout["lamp"]["size"])
    return {"occ": {layout["lamp"]["file"]: lamp}, "state": {}}


def snow_shop(cv, ink, x, y, w, h, seed) -> None:
    wall = ink.tones("wall")
    snow = ink.tones("snow")
    brick_wall(cv, x, y + 6, w, h - 6, wall[0], wall[2:], seed, bw=7, bh=4)
    cv.fill(x, y, w, 4, snow[-1])
    cv.fill(x, y + 4, w, 2, snow[max(0, len(snow) - 3)])
    cv.hline(x, y, w, ink.outline)
    glass_shop(cv, x + 8, y + 16, w // 2, h - 28, ink, "mart", seed, lit=True)
    paint_leaf_door(cv, x + w - 22, y + 18, 16, h - 24, ink, glass=True)
    cv.fill(x + 4, y + h - 4, w - 8, 3, snow[-2])


def paint_sea(cv, ink: Ink, spec: dict) -> dict:
    sky = ink.tones("sky")
    paint_sky(cv, ink, "day", spec["seed"])
    cool = max(ink.tones("accent") + sky, key=lambda c: c[1] + c[2] - c[0])
    cv.vgrad(0, 46, MASTER, 66, [sky[1], sky[min(2, len(sky) - 1)], cool, sky[min(4, len(sky) - 1)]], under=True)
    cv.disc(236, 52, 16, 4, ink.tone("foliage", 0) if ink.has("foliage") else ink.tone("wall", 2))
    cv.disc(246, 50, 7, 3, ink.tone("foliage", min(1, len(ink.ramp("foliage")) - 1)))
    cv.hline(0, 108, MASTER, ink.tone("wall", 2))
    cv.fill(52, 102, 16, 3, ink.tone("wall", 1))
    cv.line(54, 102, 60, 88, ink.brightest())
    cv.line(66, 102, 60, 88, ink.brightest())
    cv.hline(54, 102, 12, ink.tone("wall", 0))
    paper = ink.brightest()
    for i, y in enumerate(range(60, 106, 5)):
        cv.dashed_hline(0, y, MASTER, paper if i % 2 == 0 else sky[-2], dash=4 + i, gap=8, phase=i * 3)
    # Seawall courses down to the promenade.
    wall = ink.tones("wall")
    yy, row = 112, 0
    while yy < 188:
        bh = 8 + (row % 3)
        xx = -8 if row % 2 else 0
        while xx < MASTER:
            bw = 16 + ((xx + row * 4) % 11)
            tone = wall[(row + abs(xx) // 9) % len(wall)]
            cv.rect(xx, yy, bw, min(bh, 188 - yy), tone, ink.outline)
            cv.hline(xx + 1, yy + 1, max(1, bw - 4), wall[-1])
            xx += bw
        yy += bh
        row += 1
    for x in range(4, MASTER, 14):
        cv.vline(x, 162, 14, ink.tone("wall", 1))
        cv.fill(x - 1, 160, 5, 2, wall[-2])
    cv.hline(0, 166, MASTER, wall[-1])
    cv.hline(0, 174, MASTER, wall[min(2, len(wall) - 1)])
    street_ground(cv, ink, spec["seed"])
    rail = draw_rail(ink, *spec["layout"]["rail"]["size"])
    return {"occ": {spec["layout"]["rail"]["file"]: rail}, "state": {}}


def paint_floor(cv, ink: Ink, y0: int, kind: str, seed: int) -> None:
    if kind == "carpet":
        colors = ink.ramp("ground", "wall")
    elif kind == "wood":
        colors = ink.ramp("wood", "plaster", "wall")
    else:
        colors = ink.ramp("plaster", "wood", "sidewalk", "wall")
    mortar = colors[0]
    y = int(y0)
    row = 0
    limit = MASTER
    while y < limit:
        t = (y - y0) / max(1, limit - y0 - 1)
        bh = 4 + int(t * (5 if kind == "carpet" else 7))
        bh = min(bh, limit - y)
        i = min(len(colors) - 1, 1 + int(t * max(0, len(colors) - 2)))
        shade = colors[i if row % 2 == 0 else max(0, i - 1)]
        cv.fill(0, y, MASTER, bh, shade)
        cv.hline(0, y, MASTER, mortar)
        gap = (18 if kind == "carpet" else 22) + int(t * (14 if kind == "carpet" else 20))
        off = (gap // 2) if row % 2 else 0
        x = -off
        while x < MASTER:
            cv.vline(x, y, bh, mortar)
            x += gap
        cv.speckle(0, y, MASTER, bh, colors[min(len(colors) - 1, i + 1)], 0.05, seed + row)
        y += bh
        row += 1


def baseboard(cv, ink, wall_y: int) -> None:
    wood = ink.ramp("wood", "plaster", "wall")
    cv.fill(0, wall_y - 8, MASTER, 5, wood[min(3, len(wood) - 1)])
    cv.hline(0, wall_y - 8, MASTER, wood[-1])
    cv.fill(0, wall_y - 3, MASTER, 3, wood[0])


def room_shell(cv, ink: Ink, ceiling: int, wall_y: int, floor_kind: str, seed: int, lights=True) -> None:
    wall = ink.tones("wall")
    cv.vgrad(0, 0, MASTER, ceiling, [wall[0], wall[min(1, len(wall) - 1)]])
    body = wall[1:5] if len(wall) >= 5 else wall
    cv.vgrad(0, ceiling, MASTER, max(1, wall_y - ceiling - 8), body)
    cv.speckle(0, ceiling, 16, wall_y - ceiling, wall[0], 0.5, seed)
    cv.speckle(MASTER - 16, ceiling, 16, wall_y - ceiling, wall[0], 0.5, seed + 1)
    if lights:
        for x in (48, 146, 244):
            cv.rect(x, 8, 32, 8, ink.tone("wall", 1), ink.outline)
            cv.fill(x + 2, 10, 28, 4, ink.tone("light", -1))
            cv.hline(x + 4, 11, 24, ink.brightest())
    baseboard(cv, ink, wall_y)
    paint_floor(cv, ink, wall_y, floor_kind, seed)


def room_window(cv, rect, ink: Ink, night: bool) -> None:
    x, y, w, h = rect
    cv.rect(x, y, w, h, ink.outline, ink.outline)
    ix, iy, iw, ih = x + 3, y + 3, w - 6, h - 6
    sky = ink.tones("sky")
    if night:
        cv.vgrad(ix, iy, iw, ih, sky[: max(2, len(sky))])
        rng = np.random.default_rng(9)
        bx = ix + 1
        base = iy + ih - 2
        while bx < ix + iw - 4:
            bw = int(rng.integers(7, 13))
            bh = int(rng.integers(10, 20))
            cv.fill(bx, base - bh, min(bw, ix + iw - bx), bh, ink.tone("wall", 0))
            for col in range(2):
                for row in range(2):
                    if rng.random() < 0.65:
                        cv.fill(bx + 1 + col * 3, base - bh + 2 + row * 4, 2, 2, ink.tone("light", -1 if row == 0 else -2))
            bx += bw
    else:
        pale = sky[-3:] if len(sky) >= 3 else sky
        cv.vgrad(ix, iy, iw, ih, pale)
        cv.fill(ix, iy + ih // 2, iw // 2, ih - ih // 2, ink.tone("wall", 2))
        cv.rect(ix + 3, iy + ih // 2 + 4, 8, 8, ink.tone("sky", min(2, len(sky) - 1)), ink.outline)
        cv.disc(ix + iw - 10, iy + 8, 3, 3, ink.brightest())
    cv.vline(x + w // 2, y, h, ink.outline)
    cv.hline(x, y + 2 + ih // 2, w, ink.outline)
    cloth = ink.tone("accent", min(1, len(ink.tones("accent")) - 1))
    cv.fill(x, y, 5, h, cloth)
    cv.fill(x + w - 5, y, 5, h, cloth)
    cv.fill(x, y, w, 4, cloth)
    cv.fill(x - 1, y + h, w + 2, 3, ink.tone("wall", -1))
    cv.hline(x - 1, y + h, w + 2, ink.outline)


def rug(cv, rect, ink: Ink) -> None:
    x, y, w, h = rect
    accent = ink.tones("accent")
    cv.rect(x, y, w, h, accent[min(1, len(accent) - 1)], accent[0])
    cv.rect(x + 3, y + 3, w - 6, h - 6, ink.tone("wall", min(4, len(ink.tones("wall")) - 1)), accent[min(2, len(accent) - 1)])
    for i in range(x + 8, x + w - 8, 10):
        cv.fill(i, y + h // 2 - 1, 3, 3, accent[i // 10 % len(accent)])
    cv.hline(x + 4, y + 5, w - 8, accent[0])
    cv.hline(x + 4, y + h - 6, w - 8, accent[0])


def paint_bed(cv, rect, ink: Ink) -> None:
    x, y, w, h = rect
    wood = ink.ramp("wood", "plaster", "wall")
    accent = ink.tones("accent")
    cv.rect(x, y + 6, w, h - 6, wood[min(1, len(wood) - 1)], ink.outline)
    cv.rect(x, y, 8, h, wood[0], ink.outline)
    cv.rect(x + 10, y + 8, 16, max(8, h // 2), ink.brightest(), ink.outline)
    cv.hline(x + 12, y + 10, 10, ink.tone("light", -1))
    blanket_a = accent[min(1, len(accent) - 1)]
    blanket_b = accent[min(5, len(accent) - 1)]
    bx, bw = x + 28, max(8, w - 32)
    for row in range((h - 12) // 3):
        cv.fill(bx, y + 8 + row * 3, bw, 3, blanket_a if row % 2 == 0 else blanket_b)
    cv.hline(bx, y + h // 2 + 2, bw, wood[0])
    cv.hline(bx, y + h - 4, bw, wood[0])


def wall_frame(cv, x, y, w, h, ink, fill) -> None:
    cv.rect(x, y, w, h, fill, ink.outline)
    cv.rect(x + 2, y + 2, w - 4, h - 4, fill, ink.tone("light", -1))


def paint_apartment(cv, ink: Ink, spec: dict) -> dict:
    layout = spec["layout"]
    night = spec["time_of_day"] == "night"
    room_shell(cv, ink, layout["ceiling"], layout["wall"], "wood" if ink.has("wood") else "plaster", spec["seed"], lights=not night)
    room_window(cv, layout["window"], ink, night=night)
    paint_leaf_door(cv, *layout["door"], ink, glass=False)
    paint_bed(cv, layout["bed"], ink)
    wall_frame(cv, 96, 86, 22, 16, ink, ink.tone("accent", 3))
    cv.vline(108, 102, 8, ink.outline)
    # Shelf with books beside the window, clear of the lamp.
    cv.fill(232, 90, 22, 3, ink.ramp("wood", "wall")[1])
    for i in range(4):
        cv.fill(234 + i * 5, 82, 3, 8, ink.tone("accent", i))
    rug(cv, layout["rug"], ink)
    if night:
        lx, ly, lw, lh = layout["lamp"]
        cv.vline(lx + lw // 2, ly - 16, 16, ink.outline)
        cv.rect(lx, ly, lw, 10, ink.tone("light", -2), ink.outline)
        cv.fill(lx + 2, ly + 2, lw - 4, 6, ink.tone("light", -1))
        cv.light_pool(lx + lw // 2, ly + 8, max(4, lw // 2 - 1), 8, ink.tones("light")[-3:], spec["seed"])
        cv.light_pool(lx + lw // 2, 210, 36, 14, ink.tones("light")[-3:], spec["seed"] + 2)
    else:
        cv.light_pool(200, 230, 48, 16, ink.tones("light")[-3:], spec["seed"])
        cv.disc(40, 120, 6, 8, ink.tone("foliage", 0) if ink.has("foliage") else ink.tone("accent", -1))
        cv.rect(36, 128, 8, 8, ink.ramp("plaster", "wall")[0], ink.outline)
    desk = draw_desk(ink, *layout["desk"]["size"], lit=False)
    states = {"state_door_open.png": open_room_door(layout["door"][2], layout["door"][3], ink)}
    if night:
        states["state_lamp_off.png"] = lamp_off(layout["lamp"][2], layout["lamp"][3], ink)
    return {"occ": {layout["desk"]["file"]: desk}, "state": states}


def paint_cafe(cv, ink: Ink, spec: dict) -> dict:
    layout = spec["layout"]
    room_shell(cv, ink, layout["ceiling"], layout["wall"], "wood", spec["seed"], lights=True)
    # Extra pendants over the counter.
    for x in (140, 188):
        cv.vline(x, layout["ceiling"], 10, ink.outline)
        cv.disc(x, layout["ceiling"] + 14, 6, 4, ink.tone("light", -1))
        cv.disc(x, layout["ceiling"] + 14, 3, 2, ink.brightest())
    room_window(cv, layout["window"], ink, night=False)
    paint_leaf_door(cv, *layout["door"], ink, glass=True)
    cx, cy, cw, ch = layout["counter"]
    wood = ink.tones("wood")
    cv.rect(cx, cy, cw, ch, wood[min(2, len(wood) - 1)], ink.outline)
    cv.fill(cx + 2, cy + 2, cw - 4, 4, wood[-1])
    # Espresso machine, cups, pastry dots. No brand marks.
    cv.rect(cx + 18, cy - 16, 22, 16, ink.tone("wall", 2), ink.outline)
    cv.fill(cx + 22, cy - 12, 6, 5, ink.tone("light", -1))
    cv.fill(cx + 30, cy - 10, 6, 4, ink.tone("accent", 0))
    cv.rect(cx + 46, cy - 8, 8, 8, ink.brightest(), ink.outline)
    cv.rect(cx + 56, cy - 8, 8, 8, ink.tone("accent", min(4, len(ink.tones("accent")) - 1)), ink.outline)
    for i, color_i in enumerate((1, 0, 3, 5)):
        cv.disc(cx + 78 + i * 8, cy - 4, 3, 2, ink.tone("light", -2) if i % 2 == 0 else ink.tone("accent", color_i % len(ink.tones("accent"))))
    # Menu board: cup icon and chalk ticks, not words.
    cv.rect(cx + cw - 28, cy - 34, 24, 28, ink.tone("wall", 0), ink.outline)
    cv.rect(cx + cw - 22, cy - 28, 6, 5, ink.brightest(), ink.outline)
    for i, length in enumerate((14, 10, 12, 8)):
        cv.hline(cx + cw - 24, cy - 20 + i * 3, length, ink.tone("light", -1))
    # Bar stools.
    for sx in (cx + 16, cx + 40, cx + 64):
        cv.rect(sx, cy + ch - 2, 10, 8, wood[1], ink.outline)
        cv.hline(sx, cy + ch - 2, 10, wood[-1])
    rug(cv, layout["rug"], ink)
    cv.light_pool(cx + 28, cy + 8, 20, 10, ink.tones("light")[-3:], spec["seed"])
    table = draw_table(ink, *layout["table"]["size"])
    return {
        "occ": {layout["table"]["file"]: table},
        "state": {"state_door_open.png": open_room_door(layout["door"][2], layout["door"][3], ink)},
    }


def monitor(cv, rect, ink: Ink, on: bool = True) -> None:
    x, y, w, h = rect
    bezel = ink.tone("wall", 0)
    cv.rect(x, y, w, h, bezel, ink.outline)
    if w < 8 or h < 8:
        return
    if not on:
        cv.fill(x + 1, y + 1, w - 2, h - 2, ink.tone("wall", min(1, len(ink.tones("wall")) - 1)))
        cv.put(x + 2, y + 2, ink.tone("wall", min(3, len(ink.tones("wall")) - 1)))
        cv.vline(x + w // 2, y + h, 4, ink.outline)
        return
    bg = ink.tone("sky", min(1, len(ink.tones("sky")) - 1)) if ink.palette.name != "night" else ink.tone("cool_light", 0) if ink.has("cool_light") else ink.tone("wall", 2)
    cv.fill(x + 1, y + 1, w - 2, h - 2, bg)
    cv.hline(x + 1, y + 1, w - 2, ink.tone("accent", min(4, len(ink.tones("accent")) - 1)))
    for i, width in enumerate((max(3, w // 2), max(3, w // 3), max(3, w - 8))):
        if 4 + i * 3 < h - 4:
            cv.hline(x + 3, y + 4 + i * 3, min(width, w - 6), ink.brightest())
    if w >= 18 and h >= 14:
        for i, bh in enumerate((3, 6, 4, 7)):
            cv.fill(x + w - 12 + i * 3, y + h - 3 - bh, 2, bh, ink.tone("accent", i))
    cv.vline(x + w // 2, y + h, 4, ink.outline)
    cv.hline(x + w // 2 - 4, y + h + 4, 8, ink.outline)


def workstation(cv, rect, ink: Ink, on: bool = True) -> None:
    x, y, w, h = rect
    monitor(cv, rect, ink, on=on)
    wood = ink.ramp("wood", "wall")
    dw = w + 18
    dx = x - 8
    dy = y + h + 6
    cv.rect(dx, dy, dw, 7, wood[min(2, len(wood) - 1)], ink.outline)
    cv.hline(dx + 1, dy, dw - 2, wood[-1])
    cv.fill(dx + 4, dy + 2, max(4, dw // 2), 2, ink.tone("wall", 1))
    cv.fill(dx + 3, dy + 7, dw - 6, 4, wood[0])


def paint_office(cv, ink: Ink, spec: dict) -> dict:
    layout = spec["layout"]
    room_shell(cv, ink, layout["ceiling"], layout["wall"], "carpet", spec["seed"], lights=True)
    wx, wy, ww, wh = layout["windows"]
    # A run of office windows, each with a mullion and a slice of sky.
    pane = 28
    cursor = wx
    while cursor < wx + ww - 8:
        pw = min(pane, wx + ww - cursor)
        room_window(cv, (cursor, wy, pw, wh), ink, night=False)
        cursor += pw + 2
    paint_leaf_door(cv, *layout["door"], ink, glass=True)
    for rect in layout["monitors"]:
        workstation(cv, rect, ink, on=True)
    # A low planter and a pinned note so the back wall is not empty.
    cv.rect(104, layout["wall"] - 16, 12, 10, ink.tone("foliage", 0) if ink.has("foliage") else ink.tone("accent", -1), ink.outline)
    cv.rect(40, 78, 18, 14, ink.tone("accent", 3), ink.outline)
    part = draw_partition(ink, *layout["partition"]["size"])
    off = screens_off(layout["monitors"], ink)
    return {
        "occ": {layout["partition"]["file"]: part},
        "state": {
            "state_door_open.png": open_room_door(layout["door"][2], layout["door"][3], ink),
            "state_screen_off.png": off,
        },
    }


def paint_office_night(cv, ink: Ink, spec: dict) -> dict:
    layout = spec["layout"]
    room_shell(cv, ink, layout["ceiling"], layout["wall"], "carpet", spec["seed"], lights=False)
    # One cold ceiling tube, mostly dark.
    cv.rect(48, 10, 26, 5, ink.tone("wall", 1), ink.outline)
    cv.fill(50, 11, 22, 3, ink.tone("wall", 3))
    room_window(cv, layout["windows"], ink, night=True)
    paint_leaf_door(cv, *layout["door"], ink, glass=False)
    # Dark row, one living screen.
    dark = ((40, 120, 24, 14), (78, 150, 28, 16), (230, 124, 26, 14), (236, 168, 30, 16))
    for rect in dark:
        workstation(cv, rect, ink, on=False)
    workstation(cv, (168, 156, 34, 18), ink, on=True)
    cv.light_pool(186, 186, 42, 22, ink.tones("light"), spec["seed"])
    cv.light_pool(176, 168, 10, 8, ink.tones("light")[-3:], spec["seed"] + 1)
    desk = draw_desk(ink, *layout["desk"]["size"], lit=True)
    return {
        "occ": {layout["desk"]["file"]: desk},
        "state": {
            "state_door_open.png": open_room_door(layout["door"][2], layout["door"][3], ink),
            "state_window_dim.png": window_dim(layout["windows"][2], layout["windows"][3], ink),
        },
    }


def paint_classroom(cv, ink: Ink, spec: dict) -> dict:
    layout = spec["layout"]
    room_shell(cv, ink, layout["ceiling"], layout["wall"], "plaster", spec["seed"], lights=True)
    room_window(cv, layout["windows"], ink, night=False)
    bx, by, bw, bh = layout["board"]
    board = ink.tone("road", 0) if ink.has("road") else ink.outline
    cv.rect(bx, by, bw, bh, board, ink.outline)
    cv.fill(bx, by + bh, bw, 3, ink.ramp("plaster", "wall")[min(1, len(ink.ramp("plaster", "wall")) - 1)])
    chalk = ink.brightest()
    cv.disc(bx + 28, by + 24, 10, 8, chalk)
    cv.disc(bx + 28, by + 24, 7, 5, board)
    cv.line(bx + 48, by + 18, bx + 90, by + 18, chalk)
    cv.line(bx + 48, by + 18, bx + 70, by + 36, chalk)
    cv.line(bx + 70, by + 36, bx + 96, by + 22, chalk)
    cv.dashed_hline(bx + 16, by + bh - 10, bw - 32, chalk, dash=3, gap=4)
    # Podium.
    wood = ink.ramp("plaster", "wall")
    cv.rect(bx + bw // 2 - 16, by + bh + 6, 32, 16, wood[min(1, len(wood) - 1)], ink.outline)
    cv.fill(bx + bw // 2 - 8, by + bh + 2, 10, 4, ink.tone("accent", 4))
    # Desk rows receding. The front row is also an occluder.
    for row, (y, dw, n, gap) in enumerate(((148, 28, 4, 8), (176, 34, 3, 12))):
        for i in range(n):
            x = 78 + i * (dw + gap)
            if row == 1 and i == 1:
                continue
            cv.rect(x, y, dw, 8, wood[0], ink.outline)
            cv.hline(x, y, dw, wood[-1] if len(wood) > 1 else ink.brightest())
            cv.fill(x + 4, y - 6, dw - 10, 4, ink.tone("accent", (i + row) % len(ink.tones("accent"))))
            cv.vline(x + dw // 2, y + 8, 6, ink.outline)
    paint_leaf_door(cv, *layout["door"], ink, glass=True)
    cv.disc(bx + bw + 16, 96, 8, 8, ink.tone("wall", -1))
    cv.line(bx + bw + 16, 96, bx + bw + 16, 90, ink.outline)
    cv.line(bx + bw + 16, 96, bx + bw + 22, 98, ink.outline)
    desk = draw_desk(ink, *layout["desk"]["size"], lit=False)
    return {
        "occ": {layout["desk"]["file"]: desk},
        "state": {"state_door_open.png": open_room_door(layout["door"][2], layout["door"][3], ink)},
    }


def hall_bounds(y: int, layout: dict):
    back_y = layout["back_y"]
    back_top = 78
    if y < back_top:
        t = y / max(1, back_top)
        left = int(20 + (layout["back_l"] - 20) * t)
        right = int(300 + (layout["back_r"] - 300) * t)
        return left, right, "ceiling"
    if y < back_y:
        return layout["back_l"], layout["back_r"], "back"
    t = (y - back_y) / max(1, 319 - back_y)
    left = int(round(layout["back_l"] + (layout["front_l"] - layout["back_l"]) * t))
    right = int(round(layout["back_r"] + (layout["front_r"] - layout["back_r"]) * t))
    return left, right, "floor"


def paint_corridor(cv, ink: Ink, spec: dict) -> dict:
    layout = spec["layout"]
    wall = ink.tones("wall")
    ground = ink.ramp("ground", "wall")
    for y in range(MASTER):
        left, right, zone = hall_bounds(y, layout)
        left = max(0, min(MASTER - 2, left))
        right = max(left + 1, min(MASTER, right))
        if zone == "ceiling":
            t = y / 78
            ceiling = wall[min(len(wall) - 1, 1 + int(t * 2))]
            side = wall[min(len(wall) - 1, int(t * 3))]
            cv.hline(0, y, left, side)
            cv.hline(right, y, MASTER - right, side)
            cv.hline(left, y, right - left, ceiling)
        elif zone == "back":
            t = (y - 78) / max(1, layout["back_y"] - 78)
            side = wall[min(len(wall) - 1, 2 + int(t))]
            cv.hline(0, y, left, side)
            cv.hline(right, y, MASTER - right, side)
            cv.hline(left, y, right - left, wall[min(4, len(wall) - 1)])
        else:
            t = (y - layout["back_y"]) / max(1, 319 - layout["back_y"])
            side = wall[min(len(wall) - 1, 3 + int(t * (len(wall) - 4)))]
            gi = min(len(ground) - 1, int(t * (len(ground) - 1)))
            cv.hline(0, y, left, side)
            cv.hline(right, y, MASTER - right, side)
            cv.hline(left, y, right - left, ground[gi])
    grout = ground[0]
    for frac in (0.22, 0.4, 0.6, 0.78):
        for y in range(layout["back_y"], MASTER):
            left, right, _zone = hall_bounds(y, layout)
            cv.put(int(left + (right - left) * frac), y, grout)
    for y in (186, 198, 212, 228, 246, 266, 288, 310):
        left, right, _zone = hall_bounds(y, layout)
        cv.hline(left, y, max(1, right - left), grout)
    runner = wall[min(5, len(wall) - 1)]
    for y in range(layout["back_y"] + 2, MASTER - 1):
        left, right, _zone = hall_bounds(y, layout)
        span = right - left
        cv.hline(int(left + span * 0.4), y, max(1, int(span * 0.2)), runner)
    for x in (16, 48, 80, 248, 280, 304):
        for y in range(86, 300):
            left, right, _zone = hall_bounds(y, layout)
            if x < left - 1 or x > right:
                cv.put(x, y, wall[0])
                if y % 22 == 0:
                    cv.fill(x - 6, y, 12, 10, wall[min(3, len(wall) - 1)])
    for y in range(layout["back_y"], MASTER):
        left, right, _zone = hall_bounds(y, layout)
        cv.put(left, y, wall[-1])
        cv.put(right - 1, y, wall[-1])
    # Ceiling lamps, wider when nearer (higher on the screen).
    for y, half in ((8, 58), (26, 40), (44, 24), (60, 14)):
        cv.rect(160 - half, y, half * 2, 5 if half > 20 else 4, ink.tone("light", -1), ink.outline)
        cv.fill(160 - half + 2, y + 1, half * 2 - 4, 2, ink.brightest())
    # Side-wall joints and a service door.
    for y in range(88, 300, 16):
        left, right, zone = hall_bounds(y, layout)
        if zone != "floor":
            cv.hline(4, y, max(0, left - 8), wall[0])
            cv.hline(right + 4, y, max(0, MASTER - right - 8), wall[0])
    paint_leaf_door(cv, 22, 108, 34, 64, ink, glass=False)
    cv.rect(18, 120, 26, 32, ink.tone("accent", 3), ink.outline)
    for i, length in enumerate((16, 12, 18, 10)):
        cv.hline(22, 126 + i * 5, length, ink.brightest())
    ex, ey, ew, eh = layout["elevator"]
    metal = wall[min(len(wall) - 2, 4)]
    cv.rect(ex, ey, ew, eh, metal, ink.outline)
    cv.vline(ex + ew // 2, ey, eh, ink.outline)
    cv.vline(ex + 4, ey + 3, eh - 8, wall[-1])
    cv.vline(ex + ew // 2 + 3, ey + 3, eh - 8, wall[-1])
    cv.hline(ex + 3, ey + eh - 4, ew - 6, wall[0])
    ix, iy, iw, ih = layout["indicator"]
    cv.rect(ix, iy, iw, ih, wall[0], ink.outline)
    cv.fill(ix + 2, iy + 2, iw - 4, ih - 4, ink.tone("accent", -1))
    blit_text(cv, ix + 4, iy + 3, "07", ink.outline, scale=1)
    rx, ry, rw, rh = layout["reader"]
    cv.rect(rx, ry, rw, rh, wall[min(3, len(wall) - 1)], ink.outline)
    cv.fill(rx + 2, ry + 4, rw - 4, 3, wall[0])
    cv.fill(rx + rw // 2 - 1, ry + rh - 5, 3, 2, ink.tone("accent", -1))
    cv.rect(rx - 1, ry + rh, rw + 2, 3, wall[2], ink.outline)
    plant = draw_plant(ink, *layout["plant"]["size"])
    return {
        "occ": {layout["plant"]["file"]: plant},
        "state": {
            "state_door_open.png": open_elevator(ew, eh, ink),
            "state_indicator_alert.png": indicator_alert(iw, ih, ink),
        },
    }


def draw_pole(ink: Ink, w: int, h: int) -> Image.Image:
    cv = Canvas(w, h)
    shaft = ink.tone("road", 1) if ink.has("road") else ink.tone("wall", 0)
    cv.fill(w // 2 - 2, 8, 4, h - 8, shaft)
    cv.vline(w // 2 - 2, 8, h - 8, ink.outline)
    cv.vline(w // 2 + 1, 8, h - 8, ink.tone("road", 0) if ink.has("road") else ink.outline)
    cv.fill(0, 5, w, 3, shaft)
    cv.hline(0, 5, w, ink.outline)
    cv.hline(0, 7, w, ink.tone("wall", min(4, len(ink.tones("wall")) - 1)))
    for x in (1, w // 2 - 1, w - 3):
        cv.fill(x, 2, 2, 3, ink.tone("light", -1))
    cv.rect(w // 2 - 5, 16, 10, 9, ink.tone("wall", 2), ink.outline)
    for yy in (18, 20, 22):
        cv.hline(w // 2 - 4, yy, 8, ink.tone("wall", 0))
    cv.fill(w // 2 - 5, h - 5, 10, 5, ink.tone("road", 0) if ink.has("road") else shaft)
    outline_sprite(cv, ink.outline)
    return cv.image()


def draw_tree(ink: Ink, w: int, h: int) -> Image.Image:
    cv = Canvas(w, h)
    foliage = ink.ramp("foliage", "accent")
    wood = ink.ramp("wood", "plaster", "wall")
    cx = w // 2
    cv.disc(cx, 18, 14, 12, foliage[0])
    cv.disc(cx - 4, 16, 8, 7, foliage[min(1, len(foliage) - 1)])
    cv.disc(cx + 3, 12, 5, 4, foliage[-1])
    cv.put(cx + 2, 10, ink.brightest())
    cv.fill(cx - 2, 28, 4, h - 28, wood[0])
    cv.vline(cx - 2, 28, h - 28, ink.outline)
    outline_sprite(cv, ink.outline)
    return cv.image()


def draw_lamp(ink: Ink, w: int, h: int) -> Image.Image:
    cv = Canvas(w, h)
    wall = ink.tones("wall")
    cv.fill(6, 18, 3, h - 18, wall[min(2, len(wall) - 1)])
    cv.vline(6, 18, h - 18, ink.outline)
    cv.fill(6, 14, w - 8, 3, wall[1])
    cv.rect(w - 10, 6, 8, 10, wall[min(3, len(wall) - 1)], ink.outline)
    cv.fill(w - 8, 8, 4, 5, ink.tone("light", -1))
    cv.fill(4, h - 4, 8, 4, wall[0])
    outline_sprite(cv, ink.outline)
    return cv.image()


def draw_rail(ink: Ink, w: int, h: int) -> Image.Image:
    cv = Canvas(w, h)
    wall = ink.tones("wall")
    for x in range(3, w - 2, 14):
        cv.fill(x, 6, 3, h - 6, wall[min(2, len(wall) - 1)])
    cv.fill(0, 10, w, 3, wall[-2] if len(wall) > 2 else wall[-1])
    cv.fill(0, 22, w, 3, wall[min(1, len(wall) - 1)])
    cv.hline(0, 10, w, ink.outline)
    cv.hline(0, 22, w, ink.outline)
    outline_sprite(cv, ink.outline)
    return cv.image()


def draw_desk(ink: Ink, w: int, h: int, lit: bool = False) -> Image.Image:
    cv = Canvas(w, h)
    wood = ink.ramp("wood", "plaster", "wall")
    top = max(12, h // 5)
    cv.rect(2, 8, w - 4, top, wood[-1], ink.outline)
    cv.hline(3, 9, w - 6, ink.tone("light", -1) if lit else wood[max(0, len(wood) - 2)])
    cv.rect(6, 8 + top, w - 12, h - top - 14, wood[len(wood) // 2], ink.outline)
    cv.hline(8, 8 + top + 8, w - 16, wood[0])
    cv.fill(w // 2, 8 + top + 10, 2, 3, ink.outline)
    cv.fill(8, 2, 5, 7, ink.tone("accent", 0))
    cv.fill(14, 3, 4, 6, ink.tone("accent", min(2, len(ink.tones("accent")) - 1)))
    cv.rect(w - 18, 3, 6, 6, ink.tone("accent", min(4, len(ink.tones("accent")) - 1)), ink.outline)
    if lit:
        cv.vline(w - 28, 0, 8, ink.outline)
        cv.rect(w - 34, 0, 12, 6, ink.tone("light", -2), ink.outline)
        cv.fill(w - 32, 1, 8, 3, ink.tone("light", -1))
    foot_w = max(4, w // 8)
    cv.fill(4, h - 4, foot_w, 4, wood[0])
    cv.fill(w - 4 - foot_w, h - 4, foot_w, 4, wood[0])
    outline_sprite(cv, ink.outline)
    return cv.image()


def draw_table(ink: Ink, w: int, h: int) -> Image.Image:
    cv = Canvas(w, h)
    wood = ink.ramp("wood", "wall")
    cx = w // 2
    cv.disc(cx, 14, max(8, w // 2 - 4), 8, wood[-1])
    cv.disc(cx, 13, max(5, w // 2 - 8), 5, wood[len(wood) // 2])
    cv.fill(cx - 3, 18, 6, h - 24, wood[min(1, len(wood) - 1)])
    cv.fill(cx - 12, h - 4, 24, 4, wood[0])
    cv.rect(cx - 16, 8, 6, 5, ink.tone("accent", 0), ink.outline)
    cv.rect(cx + 8, 9, 6, 5, ink.brightest(), ink.outline)
    cv.disc(cx + 11, 8, 2, 1, ink.tone("light", -1))
    outline_sprite(cv, ink.outline)
    return cv.image()


def draw_partition(ink: Ink, w: int, h: int) -> Image.Image:
    cv = Canvas(w, h)
    wall = ink.tones("wall")
    cv.rect(1, 0, w - 2, h - 3, wall[min(4, len(wall) - 1)], ink.outline)
    for i, y in enumerate(range(6, h // 2, 9)):
        cv.fill(3, y, w - 6, 5, ink.tone("accent", i % len(ink.tones("accent"))))
    cv.fill(0, h - 3, w, 3, wall[1])
    outline_sprite(cv, ink.outline)
    return cv.image()


def draw_plant(ink: Ink, w: int, h: int) -> Image.Image:
    cv = Canvas(w, h)
    foliage = ink.ramp("foliage", "accent")
    cv.disc(w // 2, h // 3, max(4, w // 2 - 1), max(4, h // 4), foliage[0])
    cv.disc(w // 2 - 1, h // 3 - 2, max(3, w // 3), max(3, h // 5), foliage[-1])
    pot = ink.ramp("wood", "wall")
    cv.rect(w // 2 - 4, h // 2, 8, h // 2 - 2, pot[min(1, len(pot) - 1)], ink.outline)
    cv.fill(w // 2 - 5, h - 4, 10, 4, pot[0])
    outline_sprite(cv, ink.outline)
    return cv.image()


def open_auto_door(w, h, ink, seed) -> Image.Image:
    """Door slid open: the same counter, plus two goods on one shelf."""
    del seed
    cv = Canvas(w, h)
    wall = ink.tones("wall")
    _warm_room(cv, 0, 0, w, h, ink)
    cv.vline(w // 2, 2, 6, ink.outline)
    cv.fill(w // 2 - 4, 8, 8, 3, ink.brightest())
    _shop_shelf(cv, 6, 36, w - 12, ink)
    _shop_can(cv, 8, 20, ink)
    _shop_bottle(cv, 18, 16, ink, ink.tone("accent", min(5, len(ink.tones("accent")) - 1)))
    wood = ink.ramp("wood", "wall")
    cv.fill(6, h - 16, w - 12, 14, wood[0])
    cv.hline(6, h - 16, w - 12, ink.outline)
    cv.rect(8, h - 26, 12, 10, wall[min(1, len(wall) - 1)], ink.outline)
    cv.fill(9, h - 24, 10, 4, _cool_glass(ink))
    cv.fill(0, 0, 5, h, wall[min(3, len(wall) - 1)])
    cv.fill(w - 5, 0, 5, h, wall[min(3, len(wall) - 1)])
    cv.vline(5, 0, h, ink.outline)
    cv.vline(w - 6, 0, h, ink.outline)
    cv.hline(0, 0, w, ink.outline)
    cv.hline(0, h - 1, w, ink.outline)
    return cv.image()


def open_room_door(w, h, ink) -> Image.Image:
    cv = Canvas(w, h)
    wall = ink.tones("wall")
    cv.fill(0, 0, w, h, wall[0])
    cv.vgrad(3, 2, max(1, w - 6), max(1, h - 8), [wall[min(2, len(wall) - 1)], wall[0]])
    floor = ink.ramp("wood", "plaster", "ground", "wall")
    cv.fill(3, h - 10, max(1, w - 6), 8, floor[min(2, len(floor) - 1)])
    cv.hline(3, h - 10, max(1, w - 6), floor[0])
    cv.fill(2, 2, 4, h - 4, ink.ramp("wood", "wall")[min(2, len(ink.ramp("wood", "wall")) - 1)])
    cv.fill(w - 6, 2, 4, h - 4, ink.ramp("wood", "wall")[min(2, len(ink.ramp("wood", "wall")) - 1)])
    cv.hline(0, 0, w, ink.outline)
    cv.hline(0, h - 1, w, ink.outline)
    cv.vline(0, 0, h, ink.outline)
    cv.vline(w - 1, 0, h, ink.outline)
    return cv.image()


def open_elevator(w, h, ink) -> Image.Image:
    cv = Canvas(w, h)
    wall = ink.tones("wall")
    cv.fill(0, 0, w, h, wall[min(2, len(wall) - 1)])
    cv.fill(0, h - 12, w, 12, ink.ramp("ground", "wall")[min(1, len(ink.ramp("ground", "wall")) - 1)])
    cv.hline(4, h // 2, w - 8, wall[-1])
    cv.fill(w // 2 - 8, 3, 16, 3, ink.tone("light", -1))
    cv.fill(0, 0, 5, h, wall[min(4, len(wall) - 1)])
    cv.fill(w - 5, 0, 5, h, wall[min(4, len(wall) - 1)])
    cv.vline(5, 0, h, ink.outline)
    cv.vline(w - 6, 0, h, ink.outline)
    cv.hline(0, 0, w, ink.outline)
    cv.hline(0, h - 1, w, ink.outline)
    return cv.image()


def indicator_alert(w, h, ink) -> Image.Image:
    cv = Canvas(w, h)
    cv.rect(0, 0, w, h, ink.tone("accent", 0), ink.outline)
    blit_text(cv, max(1, w // 2 - 2), max(1, h // 2 - 3), "!", ink.outline, scale=1)
    return cv.image()


def lamp_off(w, h, ink) -> Image.Image:
    cv = Canvas(w, h)
    cv.rect(0, 0, w, h, ink.tone("wall", min(2, len(ink.tones("wall")) - 1)), ink.outline)
    cv.fill(2, 2, max(1, w - 4), max(1, h // 3), ink.tone("wall", 0))
    return cv.image()


def window_dim(w, h, ink) -> Image.Image:
    cv = Canvas(w, h)
    sky = ink.tones("sky")
    cv.vgrad(0, 0, w, h, sky[: max(2, min(3, len(sky)))])
    cv.vline(w // 2, 0, h, ink.outline)
    cv.hline(0, h // 2, w, ink.outline)
    cv.hline(0, 0, w, ink.outline)
    cv.hline(0, h - 1, w, ink.outline)
    cv.vline(0, 0, h, ink.outline)
    cv.vline(w - 1, 0, h, ink.outline)
    return cv.image()


def screens_off(monitors, ink) -> Image.Image:
    cv = Canvas(MASTER, MASTER)
    dark = ink.tone("wall", 0)
    for x, y, w, h in monitors:
        cv.fill(x + 1, y + 1, max(1, w - 2), max(1, h - 2), dark)
    return cv.image()


PAINTERS = {
    "konbini": paint_konbini,
    "shops": paint_shops,
    "snow": paint_snow,
    "sea": paint_sea,
    "apartment": paint_apartment,
    "cafe": paint_cafe,
    "office": paint_office,
    "office_night": paint_office_night,
    "classroom": paint_classroom,
    "corridor": paint_corridor,
}


def _keys_available() -> bool:
    try:
        from providers.siliconflow_client import load_keys
        return bool(load_keys())
    except Exception:
        return False


def _fetch_kolors(prompt: str, negative: str, seed: int, dest: Path) -> Path:
    from providers.siliconflow_client import kolors
    return kolors(
        prompt, negative=negative, size=(1024, 1024), seed=int(seed),
        steps=16, guidance=7.0, out=dest,
    )


def _try_plate(scene_id: str, palette, timeout: float):
    plate = AI_PLATES.get(scene_id)
    if plate is None or timeout <= 0 or not _keys_available():
        return None, {}
    dest = SKY_CACHE / f"{scene_id}.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    box: dict = {}

    def run() -> None:
        try:
            box["path"] = _fetch_kolors(plate["prompt"], AI_NEGATIVE, int(plate["seed"]), dest)
        except Exception as exc:  # noqa: BLE001 - fallback is the procedural plate
            box["error"] = type(exc).__name__

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(timeout)
    if "path" not in box:
        return None, {}
    try:
        image = pixelize_mod.pixelize(box["path"], (MASTER, MASTER), palette)
    except Exception:
        return None, {}
    meta: dict = {}
    try:
        from providers.siliconflow_client import read_sidecar
        meta = read_sidecar(box["path"]) or {}
    except Exception:
        meta = {}
    return image, meta


def _source(spec: dict, *, used_ai: bool, meta: dict) -> dict:
    if used_ai:
        prompt = str(meta.get("prompt") or AI_PLATES[spec["scene_id"]]["prompt"])
        seed = int(meta.get("seed", AI_PLATES[spec["scene_id"]]["seed"]))
        digest = str(meta.get("input_hash") or hashlib.sha256(f"{spec['scene_id']}|kolors|{seed}".encode()).hexdigest())
        origin, provider, model = "generated", str(meta.get("provider") or "modelhub"), str(meta.get("model") or "auto/image-free")
    else:
        prompt = f"procedural pixel scene {spec['scene_id']} palette {spec['palette']}"
        seed = int(spec["seed"])
        digest = hashlib.sha256(f"{spec['scene_id']}|{spec['variant']}|procedural-v1".encode()).hexdigest()
        origin, provider, model = "authored", "", ""
    return {
        "origin": origin,
        "provider": provider,
        "model": model,
        "prompt": prompt,
        "seed": seed,
        "cost_usd": 0,
        "license": "project-original",
        "author": "soundbook-pixel",
        "source_url": "",
        "input_hash": digest,
        "created_at": CREATED_AT,
    }


def _save(image: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="PNG")


def build_scene(scene_id: str, out_dir, *, backend: str = "procedural", ai_timeout: float = 36) -> Path:
    """Write one scene pack. ``backend`` is ``hybrid`` or ``procedural``."""
    if backend not in ("hybrid", "procedural"):
        raise ValueError(f"backend must be hybrid or procedural, got {backend!r}")
    spec = get_scene(scene_id)
    palette = pixelize_mod.load_palette(spec["palette"])
    underlay, meta = (None, {})
    if backend == "hybrid" and scene_id in AI_PLATES:
        underlay, meta = _try_plate(scene_id, palette, float(ai_timeout))
    cv = Canvas(MASTER, MASTER, palette.colors[0])
    painted = PAINTERS[spec["variant"]](cv, Ink(palette), spec)
    for occ in spec["occluders"]:
        if occ["file"] not in painted["occ"]:
            raise RuntimeError(f"{scene_id} missing occluder {occ['file']}")
    for state in spec["states"]:
        for filename in state["values"].values():
            if filename and filename not in painted["state"]:
                raise RuntimeError(f"{scene_id} missing state {filename}")
    used_ai = bool(underlay is not None and cv.blend_under(underlay))
    bg = finish(cv, palette, opaque=True)
    destination = Path(out_dir)
    destination.mkdir(parents=True, exist_ok=True)
    _save(bg, destination / "bg.png")
    preview = bg.copy()
    for occ in spec["occluders"]:
        sprite = pixelize_mod.quantize(painted["occ"][occ["file"]], palette)
        _save(sprite, destination / occ["file"])
        preview.paste(sprite, tuple(occ["pos"]), sprite)
    for state in spec["states"]:
        for filename in state["values"].values():
            if not filename:
                continue
            layer = pixelize_mod.quantize(painted["state"][filename], palette)
            _save(layer, destination / filename)
    preview = preview.resize((MASTER * 2, MASTER * 2), Image.Resampling.NEAREST)
    preview = pixelize_mod.quantize(preview, palette)
    _save(preview, destination / "preview.png")
    document = scene_document(spec, palette.roles)
    _write_json(destination / "scene.json", document)
    _write_json(destination / "source.json", _source(spec, used_ai=used_ai, meta=meta if used_ai else {}))
    return destination


def _write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_all(parent=None, *, backend: str = "procedural", ai_timeout: float = 36) -> list[Path]:
    root = Path(parent) if parent else LIBRARY
    return [
        build_scene(spec["scene_id"], root / spec["scene_id"], backend=backend, ai_timeout=ai_timeout)
        for spec in SCENES
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate godot_pixel scene packs.")
    parser.add_argument("--scene", default="", help="one scene id; default builds all twelve")
    parser.add_argument("--all", action="store_true", help="build every scene")
    parser.add_argument("--backend", choices=("hybrid", "procedural"), default="hybrid")
    parser.add_argument("--out", type=Path, default=None, help="scene directory, or the parent when building many")
    parser.add_argument("--ai-timeout", type=float, default=36)
    args = parser.parse_args(argv)
    ids = [args.scene] if args.scene and not args.all else [spec["scene_id"] for spec in SCENES]
    from qc_pixels import qc_scene

    failed = 0
    for scene_id in ids:
        if len(ids) == 1 and args.out is not None:
            dest = args.out
        else:
            dest = (args.out or LIBRARY) / scene_id
        build_scene(scene_id, dest, backend=args.backend, ai_timeout=args.ai_timeout)
        report = qc_scene(dest)
        print(f"{scene_id}: {'ok' if report['ok'] else report['issues']}")
        failed += not report["ok"]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
