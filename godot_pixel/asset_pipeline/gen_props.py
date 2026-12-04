#!/usr/bin/env python3
"""Author the pixel props in godot_pixel/library/props.

Sprites are drawn at logical size, given a 1px dark outline, and snapped to the
character palette when godot_pixel/palettes/character.json is present.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from pixelize import quantize


ROOT = PIPELINE.parent
LIBRARY = ROOT / "library"
PALETTE_PATH = ROOT / "palettes" / "character.json"
CREATED_AT = "2026-12-02T15:00:00Z"

# Fill colors are exact entries from palettes/character.json. Silhouette ink is
# #14121d (contract 1px outline); quantize(..., "character") snaps it to outline.
C = {
    "ink": (0x14, 0x12, 0x1D),
    "white": (0xFF, 0xFF, 0xFF),
    "ice": (0xF4, 0xF0, 0xE6),
    "mist": (0xD4, 0xCD, 0xC0),
    "silver": (0xD0, 0xD5, 0xDE),
    "gray": (0x90, 0x8C, 0x98),
    "steel": (0x8E, 0x98, 0xA8),
    "char": (0x5C, 0x58, 0x66),
    "black": (0x3A, 0x35, 0x44),
    "void": (0x24, 0x1E, 0x2A),
    "paper": (0xF4, 0xF0, 0xE6),
    "cream": (0xEC, 0xD4, 0xA8),
    "sand": (0xC8, 0xAA, 0x78),
    "card": (0xE0, 0xA5, 0x6A),
    "card_dk": (0xB8, 0x7A, 0x42),
    "wood": (0x8D, 0x5A, 0x32),
    "wood_dk": (0x6B, 0x3F, 0x22),
    "coffee": (0x4E, 0x30, 0x18),
    "navy": (0x2A, 0x3A, 0x68),
    "navy_dk": (0x1A, 0x24, 0x44),
    "blue": (0x3C, 0x74, 0xD8),
    "blue_dk": (0x2A, 0x4E, 0x9A),
    "sky": (0x7E, 0xCA, 0xF2),
    "cyan": (0x2A, 0xAF, 0xB8),
    "glow": (0x7E, 0xCA, 0xF2),
    "teal": (0x1A, 0x74, 0x80),
    "green": (0x3C, 0xB4, 0x5A),
    "leaf": (0x3C, 0xB4, 0x5A),
    "leaf_dk": (0x1F, 0x7A, 0x3A),
    "lime": (0x80, 0x8C, 0x3C),
    "yellow": (0xF2, 0xD2, 0x4A),
    "pale": (0xF2, 0xD2, 0x8A),
    "gold": (0xC4, 0x98, 0x20),
    "orange": (0xF2, 0x8C, 0x30),
    "red": (0xE0, 0x48, 0x48),
    "red_dk": (0xA8, 0x28, 0x28),
    "pink": (0xF2, 0x8C, 0xB4),
    "purple": (0x90, 0x60, 0xD8),
}
OUTLINE = C["ink"]
AUTHORED_COLORS = set(C.values())


class Canvas:
    """1x pixel canvas. Only fully opaque palette colors are written."""

    def __init__(self, width: int, height: int):
        self.w = width
        self.h = height
        self.im = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        self.px = self.im.load()

    def put(self, x: int, y: int, color) -> None:
        if color is None or not (0 <= x < self.w and 0 <= y < self.h):
            return
        self.px[x, y] = (color[0], color[1], color[2], 255)

    def erase(self, x: int, y: int, w: int = 1, h: int = 1) -> None:
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                if 0 <= xx < self.w and 0 <= yy < self.h:
                    self.px[xx, yy] = (0, 0, 0, 0)

    def rect(self, x: int, y: int, w: int, h: int, color) -> None:
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                self.put(xx, yy, color)

    def hline(self, x: int, y: int, w: int, color) -> None:
        self.rect(x, y, w, 1, color)

    def vline(self, x: int, y: int, h: int, color) -> None:
        self.rect(x, y, 1, h, color)

    def chamfer(self, x: int, y: int, w: int, h: int, color, radius: int = 1) -> None:
        self.rect(x, y, w, h, color)
        radius = max(0, min(radius, w // 2, h // 2))
        for step in range(radius):
            for dx in range(radius - step):
                self.erase(x + dx, y + step)
                self.erase(x + w - 1 - dx, y + step)
                self.erase(x + dx, y + h - 1 - step)
                self.erase(x + w - 1 - dx, y + h - 1 - step)

    def disc(self, cx: int, cy: int, rx: int, ry: int, color) -> None:
        for y in range(cy - ry, cy + ry + 1):
            for x in range(cx - rx, cx + rx + 1):
                nx = 0 if rx == 0 else (x - cx) / rx
                ny = 0 if ry == 0 else (y - cy) / ry
                if nx * nx + ny * ny <= 1:
                    self.put(x, y, color)

    def erase_disc(self, cx: int, cy: int, rx: int, ry: int) -> None:
        for y in range(cy - ry, cy + ry + 1):
            for x in range(cx - rx, cx + rx + 1):
                nx = 0 if rx == 0 else (x - cx) / rx
                ny = 0 if ry == 0 else (y - cy) / ry
                if nx * nx + ny * ny <= 1:
                    self.erase(x, y)

    def ring(self, cx: int, cy: int, outer: int, inner: int, color) -> None:
        self.disc(cx, cy, outer, outer, color)
        if inner > 0:
            self.erase_disc(cx, cy, inner, inner)

    def line(self, x0: int, y0: int, x1: int, y1: int, color) -> None:
        dx, dy = abs(x1 - x0), abs(y1 - y0)
        sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
        err = dx - dy
        while True:
            self.put(x0, y0, color)
            if x0 == x1 and y0 == y1:
                break
            doubled = 2 * err
            if doubled > -dy:
                err -= dy
                x0 += sx
            if doubled < dx:
                err += dx
                y0 += sy

    def triangle(self, ax, ay, bx, by, cx, cy, color) -> None:
        points = [(int(ax), int(ay)), (int(bx), int(by)), (int(cx), int(cy))]
        for y in range(min(p[1] for p in points), max(p[1] for p in points) + 1):
            xs = []
            for index in range(3):
                x1, y1 = points[index]
                x2, y2 = points[(index + 1) % 3]
                if y1 == y2:
                    if y == y1:
                        xs.extend((x1, x2))
                    continue
                if min(y1, y2) <= y <= max(y1, y2):
                    xs.append(int(round(x1 + (y - y1) * (x2 - x1) / (y2 - y1))))
            if len(xs) >= 2:
                self.hline(min(xs), y, max(xs) - min(xs) + 1, color)

    def finish(self) -> Image.Image:
        return binarize(apply_outline(self.im))


def apply_outline(image: Image.Image) -> Image.Image:
    """Recolor every opaque pixel that touches transparency into the ink outline."""
    arr = np.array(image.convert("RGBA"))
    alpha = arr[..., 3] == 255
    padded = np.pad(alpha, 1, constant_values=False)
    exposed = (
        ~padded[:-2, 1:-1]
        | ~padded[2:, 1:-1]
        | ~padded[1:-1, :-2]
        | ~padded[1:-1, 2:]
    )
    edge = alpha & exposed
    arr[edge, 0] = OUTLINE[0]
    arr[edge, 1] = OUTLINE[1]
    arr[edge, 2] = OUTLINE[2]
    arr[edge, 3] = 255
    return Image.fromarray(arr, "RGBA")


def binarize(image: Image.Image) -> Image.Image:
    arr = np.array(image.convert("RGBA"))
    arr[..., 3] = np.where(arr[..., 3] >= 128, 255, 0).astype(np.uint8)
    return Image.fromarray(arr, "RGBA")


def ink_pixels(image: Image.Image, points) -> Image.Image:
    image = image.copy()
    px = image.load()
    for x, y in points:
        if 0 <= x < image.width and 0 <= y < image.height and px[x, y][3] == 0:
            px[x, y] = (*OUTLINE, 255)
    return image


def maybe_quantize(image: Image.Image) -> Image.Image:
    image = binarize(image)
    if PALETTE_PATH.is_file():
        image = quantize(image, "character")
    return binarize(image)


def _bottom_columns(arr: np.ndarray) -> np.ndarray:
    return np.where(arr[-1, :, 3] == 255)[0]


def measure(frames: list[Image.Image], holdable: bool) -> tuple[list[int], int]:
    arrays = [np.array(frame) for frame in frames]
    height, width = arrays[0].shape[:2]
    for index, arr in enumerate(arrays):
        if arr.shape[:2] != (height, width):
            raise ValueError(f"frame {index} size mismatch")
        if _bottom_columns(arr).size == 0:
            raise ValueError(f"frame {index} does not reach the ground row")
    contact = _bottom_columns(arrays[0])
    foot_x = int(round((int(contact.min()) + int(contact.max())) / 2))
    if holdable and arrays[0][-1, foot_x, 3] != 255:
        foot_x = int(contact[np.argmin(np.abs(contact - foot_x))])
    if holdable:
        for index, arr in enumerate(arrays):
            if arr[-1, foot_x, 3] != 255:
                raise ValueError(f"holdable frame {index} foot is off the sprite")
    band = arrays[0][max(0, height - 4):, :, 3] == 255
    cols = np.where(band.any(axis=0))[0]
    shadow = int(cols.max() - cols.min() + 1) if cols.size else max(4, width // 3)
    return [foot_x, height - 1], max(4, min(width, shadow))


def pack(prop_id: str, title: str, tags: list[str], holdable: bool, states: dict, seat: dict | None = None) -> dict:
    flat = [frame for _fps, _loop, frames in states.values() for frame in frames]
    (foot, shadow) = measure(flat, holdable)
    width, height = flat[0].size
    spec = {
        "prop_id": prop_id,
        "title": title,
        "tags": tags,
        "holdable": holdable,
        "cell": [width, height],
        "foot": foot,
        "shadow_w": shadow,
        "states": [
            {"name": name, "fps": fps, "loop": loop, "frames": frames}
            for name, (fps, loop, frames) in states.items()
        ],
    }
    if seat is not None:
        spec["seat"] = {"x": int(seat["x"]), "y": int(seat["y"])}
    return spec


# --- props -----------------------------------------------------------------


def draw_box(open_box: bool) -> Image.Image:
    c = Canvas(20, 16)
    c.rect(13, 5, 5, 11, C["card_dk"])
    c.rect(2, 6, 12, 10, C["card"])
    c.hline(3, 14, 10, C["wood"])
    c.vline(3, 7, 8, C["sand"])
    if open_box:
        c.rect(1, 2, 6, 4, C["sand"])
        c.rect(11, 1, 6, 4, C["cream"])
        c.rect(4, 5, 9, 4, C["paper"])
        c.hline(5, 6, 7, C["gray"])
        c.hline(5, 8, 6, C["gray"])
        c.rect(10, 6, 2, 2, C["red"])
        c.put(10, 6, C["white"])
        c.rect(2, 9, 12, 7, C["card"])
        c.hline(3, 9, 10, C["wood_dk"])
        c.vline(3, 10, 5, C["sand"])
    else:
        c.rect(4, 3, 11, 3, C["sand"])
        c.rect(6, 2, 7, 2, C["cream"])
        c.rect(7, 3, 2, 11, C["cream"])
        c.rect(3, 8, 11, 2, C["cream"])
        c.hline(3, 8, 10, C["card_dk"])
        c.put(6, 4, C["wood"])
        c.put(10, 4, C["wood"])
    return c.finish()


def draw_cat(phase: int, walk: bool) -> Image.Image:
    c = Canvas(32, 22)
    bob = -1 if walk and phase in (1, 3) else 0
    body, stripe, belly, shade = C["orange"], C["wood"], C["paper"], C["card_dk"]
    curves = [
        [(1, 14), (4, 13), (7, 12), (10, 12)],
        [(1, 11), (4, 11), (7, 12), (10, 12)],
        [(2, 7), (5, 9), (8, 11), (10, 12)],
        [(3, 13), (6, 12), (9, 12), (11, 13)],
    ]
    for x, y in curves[phase]:
        c.chamfer(x, y + bob, 5, 4, body, 1)
    tip_x, tip_y = curves[phase][0]
    c.rect(tip_x, tip_y + bob, 2, 2, stripe)
    c.chamfer(10, 9 + bob, 13, 8, body, 2)
    c.rect(13, 11 + bob, 2, 4, stripe)
    c.rect(17, 11 + bob, 2, 4, stripe)
    c.hline(12, 16 + bob, 9, shade)
    c.chamfer(12, 13 + bob, 8, 3, belly, 1)
    c.chamfer(18, 5 + bob, 11, 11, body, 2)
    c.hline(20, 14 + bob, 8, shade)
    c.triangle(20, 6 + bob, 22, 1 + bob, 25, 6 + bob, body)
    c.triangle(25, 6 + bob, 27, 1 + bob, 30, 6 + bob, body)
    c.triangle(21, 5 + bob, 22, 3 + bob, 24, 5 + bob, C["pink"])
    c.triangle(26, 5 + bob, 27, 3 + bob, 29, 5 + bob, C["pink"])
    c.chamfer(24, 11 + bob, 5, 4, belly, 1)
    c.rect(23, 9 + bob, 2, 2, OUTLINE)
    c.put(24, 9 + bob, C["white"])
    c.put(27, 12 + bob, C["pink"])
    c.put(26, 13 + bob, OUTLINE)
    c.put(21, 7 + bob, C["pale"])
    if walk:
        pairs = [
            [(11, 0), (21, 0)],
            [(14, 0), (18, 1)],
            [(20, 0), (12, 0)],
            [(15, 1), (19, 0)],
        ][phase]
    else:
        pairs = [(12, 0), (19, 0)]
    for x, lift in pairs:
        top = 15 + bob
        bottom = 21 - lift
        c.rect(x, top, 3, bottom - top + 1, body)
        c.rect(x - 1, bottom - 2, 5, 3, belly)
        c.hline(x - 1, bottom - 2, 5, stripe)
    image = c.finish()
    muzzle = 12 + bob
    return ink_pixels(image, [(30, muzzle), (31, muzzle - 1), (31, muzzle + 1)])


def draw_access_card() -> Image.Image:
    c = Canvas(16, 12)
    c.chamfer(1, 1, 14, 11, C["ice"], 1)
    c.rect(1, 1, 14, 3, C["blue"])
    c.hline(2, 2, 4, C["sky"])
    c.rect(2, 5, 4, 6, C["navy"])
    c.disc(4, 7, 1, 1, C["paper"])
    c.rect(3, 8, 2, 2, C["sky"])
    c.rect(7, 6, 3, 2, C["gold"])
    c.vline(8, 6, 2, C["yellow"])
    for index, height in enumerate((4, 2, 5, 3, 4)):
        c.vline(11 + index, 10 - height, height, C["char"])
    return c.finish()


def draw_phone(mode: int) -> Image.Image:
    c = Canvas(12, 18)
    c.chamfer(1, 1, 10, 17, C["black"], 2)
    c.vline(2, 3, 12, C["void"])
    screen = C["char"] if mode == 0 else (C["sky"] if mode == 1 else C["blue"])
    c.rect(3, 3, 6, 11, screen)
    if mode:
        c.rect(4, 5 if mode == 1 else 7, 4, 3, C["green"] if mode == 1 else C["leaf_dk"])
        c.hline(4, 10, 4, C["white"])
        c.hline(4, 12, 3, C["ice"])
        if mode == 2:
            c.put(7, 13, C["pale"])
    else:
        c.rect(5, 7, 2, 3, C["steel"])
    c.hline(4, 2, 4, C["steel"])
    c.hline(4, 15, 4, C["gray"])
    return c.finish()


def draw_coffee() -> Image.Image:
    c = Canvas(14, 16)
    c.chamfer(2, 2, 10, 3, C["white"], 1)
    c.hline(5, 3, 4, C["coffee"])
    for row, y in enumerate(range(5, 16)):
        inset = row // 5
        c.hline(2 + inset, y, 10 - 2 * inset, C["sand"])
    c.rect(3, 8, 8, 3, C["card"])
    c.vline(4, 6, 7, C["cream"])
    c.hline(3, 14, 8, C["card_dk"])
    image = c.finish()
    return ink_pixels(image, [(5, 0), (7, 0), (6, 0)])


def draw_bag() -> Image.Image:
    c = Canvas(16, 18)
    c.chamfer(2, 6, 12, 12, C["white"], 1)
    c.vline(5, 8, 7, C["mist"])
    c.vline(10, 7, 7, C["mist"])
    c.rect(6, 10, 4, 3, C["orange"])
    c.rect(7, 11, 2, 1, C["yellow"])
    c.rect(1, 1, 6, 6, C["white"])
    c.erase(3, 2, 2, 3)
    c.rect(9, 1, 6, 6, C["white"])
    c.erase(11, 2, 2, 3)
    c.hline(3, 7, 10, C["silver"])
    c.hline(3, 16, 10, C["mist"])
    return c.finish()


def draw_can() -> Image.Image:
    c = Canvas(12, 16)
    c.disc(6, 3, 4, 2, C["silver"])
    c.rect(2, 3, 8, 10, C["cyan"])
    c.disc(6, 13, 4, 2, C["steel"])
    c.rect(2, 12, 8, 4, C["teal"])
    c.vline(3, 5, 7, C["sky"])
    c.disc(6, 8, 2, 2, C["yellow"])
    c.rect(5, 1, 2, 2, C["gray"])
    c.hline(2, 14, 8, C["void"])
    return c.finish()


def draw_umbrella(open_umbrella: bool) -> Image.Image:
    c = Canvas(32, 32)
    if open_umbrella:
        widths = (10, 16, 20, 24, 26, 26, 24, 20, 16)
        for index, width in enumerate(widths):
            color = C["navy"] if index < 7 else C["blue"]
            c.hline(16 - width // 2, 3 + index, width, color)
        c.line(16, 6, 6, 10, C["ink"])
        c.line(16, 6, 26, 10, C["ink"])
        c.line(16, 4, 16, 11, C["ink"])
        c.put(16, 2, C["gold"])
        c.rect(15, 11, 3, 16, C["char"])
        c.rect(15, 26, 3, 6, C["wood"])
        c.rect(17, 29, 5, 3, C["wood"])
    else:
        c.chamfer(11, 3, 10, 16, C["navy"], 1)
        c.rect(13, 6, 6, 10, C["blue"])
        c.rect(12, 14, 8, 2, C["gold"])
        c.rect(14, 18, 4, 8, C["char"])
        c.rect(14, 25, 4, 7, C["wood"])
        c.rect(17, 29, 5, 3, C["wood"])
        c.put(16, 4, C["gold"])
    return c.finish()


def draw_briefcase() -> Image.Image:
    c = Canvas(20, 16)
    c.chamfer(2, 5, 16, 11, C["wood_dk"], 1)
    c.rect(6, 1, 8, 5, C["wood"])
    c.erase(8, 2, 4, 2)
    c.hline(4, 7, 12, C["gold"])
    c.rect(5, 10, 2, 2, C["gold"])
    c.rect(13, 10, 2, 2, C["gold"])
    c.rect(9, 9, 2, 3, C["gold"])
    c.hline(4, 13, 12, C["wood"])
    c.vline(3, 7, 7, C["wood"])
    return c.finish()


def draw_laptop(open_laptop: bool) -> Image.Image:
    c = Canvas(22, 18)
    c.chamfer(1, 12, 20, 6, C["silver"], 1)
    c.hline(3, 14, 16, C["char"])
    if open_laptop:
        c.chamfer(3, 1, 16, 12, C["char"], 1)
        c.rect(5, 3, 12, 8, C["navy_dk"])
        c.hline(5, 3, 12, C["cyan"])
        for row in range(3):
            c.hline(6, 5 + row * 2, 8, C["glow"])
        c.rect(13, 8, 3, 2, C["green"])
        for col in range(8):
            c.put(4 + col * 2, 15, C["void"])
    else:
        c.chamfer(2, 13, 18, 4, C["steel"], 1)
        c.rect(9, 15, 4, 1, C["char"])
        c.hline(3, 13, 16, C["white"])
    return c.finish()


def draw_folder() -> Image.Image:
    c = Canvas(16, 14)
    c.chamfer(1, 3, 14, 11, C["sand"], 1)
    c.rect(2, 1, 6, 3, C["card"])
    c.rect(3, 2, 10, 5, C["paper"])
    for row in range(3):
        c.hline(4, 3 + row * 2, 7, C["gray"])
    c.rect(6, 1, 4, 2, C["steel"])
    c.hline(2, 8, 12, C["card_dk"])
    c.vline(2, 4, 8, C["cream"])
    return c.finish()


def draw_keys() -> Image.Image:
    c = Canvas(16, 16)
    c.ring(5, 4, 4, 2, C["steel"])
    c.put(5, 4, C["gold"])
    c.rect(4, 7, 2, 9, C["gold"])
    c.rect(2, 10, 2, 2, C["gold"])
    c.rect(2, 13, 2, 2, C["gold"])
    c.rect(9, 7, 2, 7, C["silver"])
    c.rect(11, 10, 2, 1, C["silver"])
    c.rect(11, 13, 2, 2, C["silver"])
    c.rect(13, 8, 2, 5, C["pale"])
    c.rect(15, 10, 1, 2, C["pale"])
    c.rect(15, 13, 1, 1, C["pale"])
    return c.finish()


def draw_mug() -> Image.Image:
    c = Canvas(14, 14)
    c.chamfer(1, 3, 9, 11, C["ice"], 1)
    c.disc(5, 4, 3, 2, C["coffee"])
    c.hline(3, 3, 5, C["wood"])
    c.vline(2, 6, 6, C["white"])
    c.rect(9, 5, 4, 6, C["ice"])
    c.erase(10, 7, 2, 3)
    c.hline(2, 12, 7, C["mist"])
    return c.finish()


def draw_flashlight(on: bool) -> Image.Image:
    c = Canvas(20, 12)
    c.chamfer(1, 4, 12, 8, C["steel"], 1)
    c.chamfer(11, 3, 6, 9, C["char"], 1)
    c.rect(2, 6, 2, 3, C["red"] if on else C["gray"])
    if on:
        c.rect(14, 5, 4, 5, C["yellow"])
        c.rect(15, 6, 2, 3, C["pale"])
        c.rect(17, 6, 2, 3, C["white"])
    else:
        c.rect(14, 5, 3, 5, C["black"])
        c.vline(15, 6, 3, C["steel"])
    c.hline(3, 5, 8, C["silver"])
    c.hline(3, 10, 8, C["char"])
    return c.finish()


def draw_envelope() -> Image.Image:
    c = Canvas(18, 12)
    c.chamfer(1, 1, 16, 11, C["paper"], 1)
    c.triangle(2, 2, 15, 2, 9, 7, C["cream"])
    c.line(2, 2, 9, 7, C["silver"])
    c.line(15, 2, 9, 7, C["silver"])
    c.disc(9, 7, 2, 2, C["red"])
    c.put(9, 7, C["pale"])
    c.hline(2, 10, 14, C["mist"])
    return c.finish()


def draw_bouquet() -> Image.Image:
    c = Canvas(16, 18)
    c.disc(4, 4, 3, 3, C["pink"])
    c.disc(9, 3, 3, 3, C["gold"])
    c.disc(13, 5, 2, 2, C["red"])
    c.disc(4, 4, 1, 1, C["yellow"])
    c.disc(9, 3, 1, 1, C["orange"])
    c.disc(13, 5, 1, 1, C["pale"])
    c.disc(6, 7, 3, 2, C["leaf"])
    c.disc(11, 8, 2, 2, C["leaf_dk"])
    c.rect(7, 8, 2, 3, C["leaf_dk"])
    for index, y in enumerate(range(10, 18)):
        half = max(1, 5 - index // 2)
        color = C["paper"] if index % 2 == 0 else C["pink"]
        c.hline(8 - half, y, half * 2, color)
    c.vline(7, 12, 4, C["cream"])
    return c.finish()


def draw_delivery() -> Image.Image:
    c = Canvas(18, 18)
    c.chamfer(2, 5, 14, 13, C["teal"], 1)
    c.rect(4, 3, 10, 3, C["cyan"])
    c.rect(5, 1, 8, 4, C["ice"])
    c.erase(7, 2, 4, 2)
    c.rect(4, 8, 10, 5, C["navy"])
    c.rect(5, 9, 4, 3, C["paper"])
    c.hline(6, 10, 2, C["gray"])
    c.rect(12, 10, 2, 4, C["orange"])
    c.hline(4, 15, 10, C["void"])
    c.vline(3, 7, 9, C["cyan"])
    return c.finish()


def draw_trash() -> Image.Image:
    c = Canvas(18, 28)
    c.chamfer(1, 3, 16, 5, C["steel"], 1)
    c.chamfer(2, 7, 14, 21, C["leaf_dk"], 1)
    c.rect(4, 9, 10, 3, C["void"])
    for x in (4, 7, 10, 13):
        c.vline(x, 13, 11, C["leaf"])
    c.rect(3, 24, 12, 3, C["char"])
    c.hline(5, 5, 8, C["silver"])
    c.vline(3, 9, 14, C["lime"])
    return c.finish()


def draw_vending(frame: int) -> Image.Image:
    c = Canvas(28, 44)
    c.chamfer(1, 1, 26, 43, C["navy"], 1)
    c.rect(3, 2, 22, 7, C["blue"])
    c.rect(5, 3, 16, 3, C["yellow"] if frame == 0 else C["pale"])
    c.rect(7, 7, 6, 2, C["ice"])
    c.rect(3, 11, 16, 20, C["void"])
    drinks = [
        C["red"], C["cyan"], C["gold"], C["green"],
        C["orange"], C["sky"], C["pink"], C["purple"],
        C["yellow"], C["leaf"], C["white"], C["orange"],
    ]
    for index, color in enumerate(drinks):
        column, row = index % 4, index // 4
        x = 4 + column * 4
        y = 13 + row * 6 + (1 if frame == 1 and index == 0 else 0)
        c.rect(x, y, 3, 4, color)
        c.hline(x, y, 3, C["white"])
    c.rect(20, 12, 5, 16, C["char"])
    for index in range(4):
        color = C["red"] if frame == 1 and index == 1 else C["gray"]
        c.rect(21, 14 + index * 3, 3, 2, color)
    c.rect(6, 32, 10, 4, C["black"])
    c.rect(7, 35, 8, 2, C["steel"])
    c.rect(4, 39, 6, 4, C["navy_dk"])
    c.rect(16, 39, 6, 4, C["navy_dk"])
    c.vline(2, 4, 36, C["blue_dk"])
    if frame == 1:
        c.hline(8, 33, 6, C["glow"])
        c.rect(5, 3, 16, 3, C["white"])
    return c.finish()


def draw_bench() -> Image.Image:
    c = Canvas(44, 24)
    c.rect(6, 2, 32, 3, C["card"])
    c.rect(6, 6, 32, 3, C["sand"])
    c.rect(2, 11, 40, 3, C["sand"])
    c.rect(2, 15, 40, 3, C["card"])
    for x in (6, 34):
        c.rect(x, 8, 3, 16, C["steel"])
        c.rect(x - 2, 22, 7, 2, C["char"])
    c.rect(4, 9, 8, 2, C["char"])
    c.rect(32, 9, 8, 2, C["char"])
    c.hline(8, 3, 28, C["cream"])
    c.hline(4, 16, 36, C["wood"])
    return c.finish()


def draw_recorder(mode: int) -> Image.Image:
    c = Canvas(12, 16)
    c.chamfer(2, 1, 8, 15, C["char"], 1)
    c.rect(3, 4, 6, 4, C["black"] if mode == 0 else C["navy"])
    if mode == 0:
        c.hline(4, 6, 4, C["steel"])
    else:
        levels = (1, 3, 2, 4, 2, 1) if mode == 1 else (2, 1, 4, 2, 3, 2)
        for index, height in enumerate(levels):
            c.vline(3 + index, 7 - height, height, C["glow"])
    c.rect(5, 2, 2, 2, C["red"] if mode == 1 else C["wood_dk"])
    c.rect(4, 9, 4, 2, C["steel"])
    c.rect(5, 12, 2, 2, C["red"] if mode else C["gray"])
    c.hline(4, 14, 4, C["void"])
    return c.finish()


def prop_cardboard_box():
    return pack("cardboard_box", "离职纸箱", ["办公", "离职", "纸箱"], True, {
        "default": (1, False, [draw_box(False)]),
        "open": (1, False, [draw_box(True)]),
    })


def prop_cat():
    return pack("cat", "街角小猫", ["动物", "街道", "金样"], False, {
        "default": (2, True, [draw_cat(i, False) for i in range(4)]),
        "walk": (8, True, [draw_cat(i, True) for i in range(4)]),
    })


def prop_access_card():
    return pack("access_card", "门禁卡", ["办公", "悬疑", "证件"], True, {
        "default": (1, False, [draw_access_card()]),
    })


def prop_phone():
    return pack("phone_handset", "智能手机", ["通讯", "悬疑"], True, {
        "default": (1, False, [draw_phone(0)]),
        "lit": (4, True, [draw_phone(1), draw_phone(2)]),
    })


def prop_coffee():
    return pack("coffee_cup", "外带咖啡杯", ["饮品", "便利店"], True, {
        "default": (1, False, [draw_coffee()]),
    })


def prop_bag():
    return pack("convenience_bag", "便利店塑料袋", ["便利店", "购物袋"], True, {
        "default": (1, False, [draw_bag()]),
    })


def prop_can():
    return pack("soda_can", "易拉罐", ["饮品", "便利店"], True, {
        "default": (1, False, [draw_can()]),
    })


def prop_umbrella():
    return pack("umbrella", "折叠伞", ["外出", "天气"], True, {
        "default": (1, False, [draw_umbrella(False)]),
        "open": (1, False, [draw_umbrella(True)]),
    })


def prop_briefcase():
    return pack("briefcase", "公文包", ["办公", "通勤"], True, {
        "default": (1, False, [draw_briefcase()]),
    })


def prop_laptop():
    return pack("laptop", "笔记本电脑", ["办公", "电子设备"], False, {
        "closed": (1, False, [draw_laptop(False)]),
        "open": (1, False, [draw_laptop(True)]),
    })


def prop_folder():
    return pack("document_folder", "文件袋", ["办公", "合同"], True, {
        "default": (1, False, [draw_folder()]),
    })


def prop_keys():
    return pack("key_ring", "钥匙串", ["日常", "门禁"], True, {
        "default": (1, False, [draw_keys()]),
    })


def prop_mug():
    return pack("mug", "马克杯", ["饮品", "办公"], True, {
        "default": (1, False, [draw_mug()]),
    })


def prop_flashlight():
    return pack("flashlight", "手电筒", ["工具", "悬疑"], True, {
        "off": (1, False, [draw_flashlight(False)]),
        "on": (1, False, [draw_flashlight(True)]),
    })


def prop_envelope():
    return pack("envelope", "辞退信", ["办公", "离职", "信件"], True, {
        "default": (1, False, [draw_envelope()]),
    })


def prop_bouquet():
    return pack("bouquet", "小花束", ["礼物", "花"], True, {
        "default": (1, False, [draw_bouquet()]),
    })


def prop_delivery():
    return pack("delivery_box", "外卖保温箱", ["外卖", "街道"], True, {
        "default": (1, False, [draw_delivery()]),
    })


def prop_trash():
    return pack("trash_can", "街边垃圾桶", ["街道", "设施"], False, {
        "default": (1, False, [draw_trash()]),
    })


def prop_vending():
    return pack("vending_machine", "自动售货机", ["街道", "便利店"], False, {
        "default": (2, True, [draw_vending(0), draw_vending(1)]),
    })


def prop_bench():
    return pack("street_bench", "路边长椅", ["街道", "休息"], False, {
        "default": (1, False, [draw_bench()]),
    })


def prop_recorder():
    return pack("voice_recorder", "录音笔", ["悬疑", "电子设备"], True, {
        "default": (1, False, [draw_recorder(0)]),
        "recording": (3, True, [draw_recorder(1), draw_recorder(2)]),
    })


BUILDERS = [
    prop_cardboard_box, prop_cat, prop_access_card, prop_phone, prop_coffee, prop_bag,
    prop_can, prop_umbrella, prop_briefcase, prop_laptop, prop_folder, prop_keys,
    prop_mug, prop_flashlight, prop_envelope, prop_bouquet, prop_delivery, prop_trash,
    prop_vending, prop_bench, prop_recorder,
]
PROP_IDS = [
    "cardboard_box", "cat", "access_card", "phone_handset", "coffee_cup", "convenience_bag",
    "soda_can", "umbrella", "briefcase", "laptop", "document_folder", "key_ring",
    "mug", "flashlight", "envelope", "bouquet", "delivery_box", "trash_can",
    "vending_machine", "street_bench", "voice_recorder",
]


def compose_sheet(spec: dict) -> Image.Image:
    width, height = spec["cell"]
    columns = max(len(state["frames"]) for state in spec["states"])
    rows = len(spec["states"])
    sheet = Image.new("RGBA", (width * columns, height * rows), (0, 0, 0, 0))
    for row, state in enumerate(spec["states"]):
        for column, frame in enumerate(state["frames"]):
            sheet.paste(frame, (column * width, row * height), frame)
    return maybe_quantize(sheet)


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build_specs() -> list[dict]:
    specs = [builder() for builder in BUILDERS]
    if [spec["prop_id"] for spec in specs] != PROP_IDS:
        raise RuntimeError("prop id order drifted from PROP_IDS")
    return specs


def generate_all(library: Path | None = None) -> dict:
    """Write every prop package under ``library/props`` and return a short summary."""
    library = Path(library) if library is not None else LIBRARY
    props_root = library / "props"
    palette = "character" if PALETTE_PATH.is_file() else "authored"
    written = []
    for spec in build_specs():
        sheet = compose_sheet(spec)
        buffer = io.BytesIO()
        sheet.save(buffer, format="PNG", compress_level=9)
        png = buffer.getvalue()
        directory = props_root / spec["prop_id"]
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "sheet.png").write_bytes(png)
        states = {
            state["name"]: {
                "row": index,
                "frames": len(state["frames"]),
                "fps": state["fps"],
                "loop": state["loop"],
            }
            for index, state in enumerate(spec["states"])
        }
        payload = {
            "schema_version": 1,
            "prop_id": spec["prop_id"],
            "title": spec["title"],
            "tags": spec["tags"],
            "cell": spec["cell"],
            "foot": spec["foot"],
            "holdable": spec["holdable"],
            "shadow_w": spec["shadow_w"],
        }
        if "seat" in spec:
            payload["seat"] = spec["seat"]
            payload["seat_space"] = "cell"
        payload["states"] = states
        write_json(directory / "prop.json", payload)
        write_json(directory / "source.json", {
            "origin": "authored",
            "provider": "gen_props",
            "model": "",
            "prompt": "",
            "seed": 0,
            "cost_usd": 0,
            "license": "project-original",
            "author": "SoundBookWorker",
            "source_url": "",
            "input_hash": hashlib.sha256(png).hexdigest(),
            "created_at": CREATED_AT,
        })
        written.append(spec["prop_id"])
    return {"props": written, "palette": palette, "dir": str(props_root)}


def generate_role_asset(library: Path, prop_id: str, role: str, description: str,
                        image_provider, *, cell: tuple[int, int], seat: tuple[int, int] | None = None) -> Path:
    """Author one opt-in weapon/vehicle asset using an injected image provider.

    ``image_provider(prompt, size)`` returns an RGBA PIL image; callers own provider
    credentials and costs. This function never invokes a hosted service itself.
    """
    if role not in ("weapon", "vehicle") or not prop_id or not prop_id.replace("_", "").isalnum():
        raise ValueError("role must be weapon/vehicle and prop_id must be an identifier")
    width, height = cell
    if not (8 <= width <= 256 and 8 <= height <= 256):
        raise ValueError("cell must be between 8 and 256 pixels")
    if role == "vehicle" and (seat is None or not (0 <= seat[0] < width and 0 <= seat[1] < height)):
        raise ValueError("vehicle needs a seat anchor inside cell")
    prompt = (f"Pixel art sprite, {role}, {description}. One complete object, transparent background, "
              f"three-quarter rear view for vehicle driving shot" if role == "vehicle" else
              f"Pixel art sprite, weapon, {description}. One complete side-view object, transparent background, grip visible")
    image = image_provider(prompt, cell)
    if not isinstance(image, Image.Image) or image.size != cell:
        raise ValueError("provider must return a PIL image at the requested cell size")
    sheet = maybe_quantize(image.convert("RGBA"))
    if not sheet.getbbox():
        raise ValueError("generated sprite is empty")
    directory = Path(library) / "props" / prop_id
    directory.mkdir(parents=True, exist_ok=True)
    sheet.save(directory / "sheet.png")
    metadata = {"schema_version": 1, "prop_id": prop_id, "role": role,
                "title": description, "cell": list(cell), "foot": [width // 2, height - 1],
                "holdable": role == "weapon", "shadow_w": max(4, width // 2),
                "states": {"default": {"row": 0, "frames": 1, "fps": 1, "loop": False}}}
    if role == "vehicle":
        metadata.update(seat={"x": seat[0], "y": seat[1]}, seat_space="cell")
    write_json(directory / "prop.json", metadata)
    write_json(directory / "source.json", {"origin": "generated", "provider": "injected",
               "model": "", "prompt": prompt, "seed": 0, "cost_usd": 0,
               "license": "caller-supplied", "author": "", "source_url": "",
               "input_hash": hashlib.sha256((directory / "sheet.png").read_bytes()).hexdigest(),
               "created_at": CREATED_AT})
    return directory


def build_preview(library: Path, dest: Path, scale: int = 3) -> None:
    labels_font = ImageFont.load_default()
    tiles = []
    for prop_id in PROP_IDS:
        sheet = Image.open(library / "props" / prop_id / "sheet.png").convert("RGBA")
        big = sheet.resize((sheet.width * scale, sheet.height * scale), Image.Resampling.NEAREST)
        tiles.append((prop_id, big))
    columns = 4
    pad = 8
    label_h = 14
    cell_w = max(tile.width for _name, tile in tiles) + pad * 2
    cell_h = max(tile.height for _name, tile in tiles) + pad * 2 + label_h
    rows = (len(tiles) + columns - 1) // columns
    board = Image.new("RGB", (cell_w * columns, cell_h * rows), (32, 34, 46))
    draw = ImageDraw.Draw(board)
    for index, (name, tile) in enumerate(tiles):
        col, row = index % columns, index // columns
        ox, oy = col * cell_w, row * cell_h
        draw.text((ox + 6, oy + 2), name, fill=(232, 224, 196), font=labels_font)
        board.paste(tile, (ox + pad, oy + label_h), tile)
    dest.parent.mkdir(parents=True, exist_ok=True)
    board.save(dest)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", type=Path, default=LIBRARY)
    parser.add_argument("--preview", type=Path)
    args = parser.parse_args(argv)
    summary = generate_all(args.library)
    if args.preview:
        build_preview(args.library, args.preview)
        summary["preview"] = str(args.preview)
    sys.stdout.buffer.write((json.dumps(summary, ensure_ascii=False) + "\n").encode("utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
