#!/usr/bin/env python3
"""Sprite sheets and props from Google Gemini image generation (Nano Banana).

A character is a few reference images on flat magenta, keyed, normalized to a 75px side-view
body planted on foot (48, 92), quantized to one 32-color palette with a 1px outline, and written
as a Character Material Contract v2 pack. Grip fists are measured from a marker cube, never
guessed. Natural weapons such as yao claws are painted as part of the body.

The cell is ``96×96`` (foot ``48, 92``). A weapon that would be wider than that cell at 75px
tall uses ``128×96`` (foot ``64, 92``).
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageFilter

PIPELINE = Path(__file__).resolve().parent
ROOT = PIPELINE.parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

import character_contract  # noqa: E402
import sprite_finish  # noqa: E402
from pixelize import Palette, _compose, _despeckle, _index_map, add_outline, pixelize  # noqa: E402
from providers import gemini_client  # noqa: E402
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from asset_pipeline.providers import fal_client  # noqa: E402
from sprite_finish import (  # noqa: E402
    STD_CELL,
    STD_FOOT,
    WIDE_CELL,
    WIDE_FOOT,
    check_body_connectivity,
    choose_marker_color,
    detect_and_erase_marker,
    normalize_cell,
)

CHARACTERS = ROOT / "library" / "characters"
CACHE = PIPELINE / ".cache" / "banana"
CELL = STD_CELL
FOOT = STD_FOOT
BODY_H = sprite_finish.TARGET_BODY_H
INNER_H = 73
OUTLINE = (24, 18, 30)
OUTLINE_HEX = "#18121e"
MAGENTA = (255, 0, 255)
# Published per-image list prices, used only as an estimate against the Google credit.
IMAGE_PRICE_USD = {
    "gemini-2.5-flash-image": 0.039,
    "gemini-3.1-flash-image-preview": 0.067,
    "gemini-3-pro-image-preview": 0.134,
}
DEFAULT_PRICE = 0.039
MAX_COLORS = 32
SIDE_RATIO = 0.78
CLAW_SOURCES = {"guard", "draw", "slash", "parry", "dodge", "hit"}
ACCENTS = {
    "yao_claw": [
        (196, 188, 178),
        (214, 206, 196),
        (192, 180, 168),
        (242, 234, 222),
        (230, 32, 54),
        (156, 20, 42),
        (140, 52, 168),
        OUTLINE,
    ],
    "peachwood_sword": [
        (182, 84, 52),
        (138, 56, 36),
        (88, 34, 24),
        (238, 202, 106),
        (176, 132, 48),
        (216, 46, 52),
        (146, 26, 32),
        (250, 224, 96),
        OUTLINE,
    ],
}

# Row order is the sheet order. ``source`` is the unarmed pose family the body is traced from.
# Combat rows are then posed in code so a stiff or blocked board cannot collapse back to idle.
# ``contact`` indexes the frame whose forward reach is recorded.
ACTIONS = (
    {"name": "idle", "frames": 6, "fps": 6.0, "loop": True, "source": "idle", "armed": "idle"},
    {"name": "look_around", "frames": 4, "fps": 8.0, "loop": False, "source": "look"},
    {"name": "walk", "frames": 8, "fps": 10.0, "loop": True, "source": "walk", "stride": True},
    {"name": "talk", "frames": 4, "fps": 12.0, "loop": True, "source": "talk"},
    {"name": "pickup_low", "frames": 4, "fps": 12.0, "loop": False, "source": "stoop", "end_shift": 6},
    {"name": "use", "frames": 4, "fps": 8.0, "loop": True, "source": "use"},
    {"name": "reach", "frames": 4, "fps": 12.0, "loop": False, "source": "use"},
    {"name": "react", "frames": 4, "fps": 12.0, "loop": False, "source": "react"},
    {"name": "sit", "frames": 4, "fps": 6.0, "loop": True, "source": "sit"},
    {"name": "draw_weapon", "frames": 4, "fps": 12.0, "loop": False, "source": "idle", "armed": "draw"},
    {"name": "aim", "frames": 6, "fps": 6.0, "loop": True, "source": "idle", "armed": "guard"},
    {"name": "slash", "frames": 8, "fps": 12.0, "loop": False, "source": "idle", "armed": "slash", "contact": 3},
    {"name": "parry", "frames": 6, "fps": 12.0, "loop": False, "source": "idle", "armed": "parry", "contact": 2},
    {"name": "dodge_back", "frames": 6, "fps": 12.0, "loop": False, "source": "idle", "armed": "dodge", "end_shift": -12},
    {"name": "hit", "frames": 4, "fps": 12.0, "loop": False, "source": "react", "armed": "hit", "end_shift": -6},
    {"name": "stagger", "frames": 4, "fps": 12.0, "loop": False, "source": "react", "armed": "hit", "end_shift": -8},
    {"name": "die", "frames": 6, "fps": 8.0, "loop": False, "source": "idle", "armed": "die"},
)
ARMED_ACTIONS = (
    "aim", "die", "dodge_back", "draw_weapon", "hit", "idle", "parry", "slash", "stagger",
)


class BoardError(RuntimeError):
    """A generated board could not be cut into usable side-view poses."""


class CallMeter:
    """Counts billable image responses separately from cache hits."""

    def __init__(self) -> None:
        self.live = 0
        self.cached = 0

    def add(self, *, cached: bool) -> None:
        if cached:
            self.cached += 1
        else:
            self.live += 1


def _write_json(path: Path, body: dict) -> None:
    path.write_text(json.dumps(body, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def _rgb_of(path: Path) -> np.ndarray:
    with Image.open(path) as im:
        im.load()
        if im.mode == "RGBA":
            base = Image.new("RGB", im.size, MAGENTA)
            base.paste(im, mask=im.getchannel("A"))
            return np.asarray(base, dtype=np.uint8)
        return np.asarray(im.convert("RGB"), dtype=np.uint8)


def key_rgb(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Binary foreground mask and despilled RGB. Magenta gaps between claws are kept."""
    rgb_f = rgb.astype(np.float32)
    pad = min(8, max(2, min(rgb.shape[:2]) // 16))
    edge = np.concatenate([
        rgb[:pad].reshape(-1, 3),
        rgb[-pad:].reshape(-1, 3),
        rgb[:, :pad].reshape(-1, 3),
        rgb[:, -pad:].reshape(-1, 3),
    ])
    backdrop = np.median(edge.astype(np.float32), axis=0)
    red, green, blue = rgb.astype(np.int16).transpose(2, 0, 1)
    pink = (red > 136) & (blue > 93) & (np.minimum(red, blue) - green > 43)
    dist = np.sqrt(((rgb_f - backdrop) ** 2).sum(axis=-1))
    solid = (~pink) & (dist > 42.0)
    num, labels, stats, _ = cv2.connectedComponentsWithStats(solid.astype(np.uint8), connectivity=8)
    if num > 1:
        keep = np.zeros(num, dtype=bool)
        for idx in range(1, num):
            if int(stats[idx, cv2.CC_STAT_AREA]) >= 40:
                keep[idx] = True
        solid = keep[labels]

    padded = np.pad(solid.astype(np.uint8), 1, constant_values=0)
    cv2.floodFill(padded, None, (0, 0), 2)
    enclosed = padded[1:-1, 1:-1] == 0
    if enclosed.any():
        bright = (red > 175) & (blue > 145) & (np.minimum(red, blue) - green > 75)
        hole_n, hole_labels, hole_stats, _ = cv2.connectedComponentsWithStats(enclosed.astype(np.uint8), connectivity=4)
        for idx in range(1, hole_n):
            region = hole_labels == idx
            area = int(hole_stats[idx, cv2.CC_STAT_AREA])
            # Tiny non-magenta pinholes only. Wide claw gaps stay open.
            if area <= 36 and float(bright[region].mean()) < 0.35:
                solid[region] = True

    mask_img = Image.fromarray(solid.astype(np.uint8) * 255)
    kernel = 3 if min(rgb.shape[:2]) < 80 else 5
    inner = np.asarray(mask_img.filter(ImageFilter.MinFilter(kernel))) > 127
    rim = solid & ~inner
    colour = rgb_f.copy()
    if rim.any():
        tint = backdrop - backdrop.mean()
        norm = float(np.linalg.norm(tint))
        if norm > 1e-3:
            tint /= norm
            offset = colour[rim] - colour[rim].mean(axis=1, keepdims=True)
            along = np.clip(offset @ tint, 0.0, None)
            colour[rim] = np.clip(colour[rim] - along[:, None] * tint[None, :], 0, 255)
    return solid, np.rint(colour).astype(np.uint8)


def _crop_labels(clean: np.ndarray, labels: np.ndarray, ids: set[int], box: tuple[int, int, int, int]) -> Image.Image:
    x, y, w, h = box
    view = labels[y:y + h, x:x + w]
    mask = np.isin(view, list(ids))
    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[..., :3] = clean[y:y + h, x:x + w]
    rgba[..., 3] = np.where(mask, 255, 0)
    image = Image.fromarray(rgba, "RGBA")
    bounds = image.getbbox()
    if bounds is None:
        raise BoardError("empty pose crop")
    return image.crop(bounds)


def split_pose_board(path: Path, cols: int = 4, rows: int = 2) -> list[Image.Image]:
    """Cut a magenta pose board into row-major cells without assuming a perfect grid."""
    rgb = _rgb_of(path)
    mask, clean = key_rgb(rgb)
    num, labels, stats, centroids = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    comps = []
    for idx in range(1, num):
        area = int(stats[idx, cv2.CC_STAT_AREA])
        if area < 40:
            continue
        x, y, w, h = (int(stats[idx, k]) for k in (
            cv2.CC_STAT_LEFT, cv2.CC_STAT_TOP, cv2.CC_STAT_WIDTH, cv2.CC_STAT_HEIGHT,
        ))
        comps.append({
            "id": idx, "area": area, "x": x, "y": y, "w": w, "h": h,
            "cx": float(centroids[idx, 0]), "cy": float(centroids[idx, 1]),
        })
    need = cols * rows
    poses = _poses_from_components(clean, labels, comps, cols, rows) if len(comps) >= need else []
    if len(poses) != need:
        poses = _poses_from_bands(clean, mask, cols, rows)
    if len(poses) != need:
        poses = _poses_from_grid(clean, mask, cols, rows)
    if len(poses) != need:
        raise BoardError(f"expected {need} poses, found {len(poses)}")
    return poses


def _poses_from_components(clean, labels, comps, cols: int, rows: int) -> list[Image.Image]:
    need = cols * rows
    ordered = sorted(comps, key=lambda item: item["area"], reverse=True)
    median_area = float(np.median([item["area"] for item in ordered[:need]]))
    major = [dict(item) for item in ordered if item["area"] >= median_area * 0.35]
    minor = [item for item in ordered if item["area"] < median_area * 0.35]
    if len(major) < need:
        major = [dict(item) for item in ordered[:need]]
        minor = ordered[need:]
    raw_groups = _cluster_rows(major, rows)
    groups: list[list[dict]] = []
    for group in raw_groups:
        by_x = sorted(group, key=lambda item: item["cx"])
        if len(by_x) < cols:
            return []
        if len(by_x) > cols:
            indices = [int(round(i * (len(by_x) - 1) / max(1, cols - 1))) for i in range(cols)]
            by_x = [by_x[idx] for idx in indices]
        groups.append(by_x)
    bodies = [body for group in groups for body in group]
    for extra in minor:
        host = min(bodies, key=lambda body: (body["cx"] - extra["cx"]) ** 2 + (body["cy"] - extra["cy"]) ** 2)
        if extra["area"] > host["area"] * 0.28 or extra["h"] > host["h"] * 0.55:
            continue
        if abs(extra["cx"] - host["cx"]) > host["w"] * 1.1:
            continue
        host.setdefault("extra", []).append(extra["id"])
        right = max(host["x"] + host["w"], extra["x"] + extra["w"])
        bottom = max(host["y"] + host["h"], extra["y"] + extra["h"])
        host["x"] = min(host["x"], extra["x"])
        host["y"] = min(host["y"], extra["y"])
        host["w"] = right - host["x"]
        host["h"] = bottom - host["y"]
    poses = []
    for group in groups:
        for body in sorted(group, key=lambda item: item["cx"]):
            ids = {body["id"], *body.get("extra", [])}
            poses.append(_crop_labels(clean, labels, ids, (body["x"], body["y"], body["w"], body["h"])))
    return poses


def _cluster_rows(bodies: list[dict], rows: int) -> list[list[dict]]:
    ordered = sorted(bodies, key=lambda item: item["cy"])
    if rows <= 1:
        return [ordered]
    gaps = [(ordered[i + 1]["cy"] - ordered[i]["cy"], i) for i in range(len(ordered) - 1)]
    cuts = sorted(index for _, index in sorted(gaps, reverse=True)[:rows - 1])
    groups, start = [], 0
    for cut in cuts:
        groups.append(ordered[start:cut + 1])
        start = cut + 1
    groups.append(ordered[start:])
    return groups


def _runs(flags: np.ndarray) -> list[tuple[int, int]]:
    runs, start = [], None
    for index, value in enumerate(flags.tolist()):
        if value and start is None:
            start = index
        elif not value and start is not None:
            runs.append((start, index))
            start = None
    if start is not None:
        runs.append((start, len(flags)))
    return runs


def _merge_runs(runs: list[tuple[int, int]], count: int) -> list[tuple[int, int]]:
    runs = list(runs)
    while len(runs) > count:
        gaps = [(runs[i + 1][0] - runs[i][1], i) for i in range(len(runs) - 1)]
        _, index = min(gaps)
        runs[index:index + 2] = [(runs[index][0], runs[index + 1][1])]
    return runs


def _poses_from_bands(clean: np.ndarray, mask: np.ndarray, cols: int, rows: int) -> list[Image.Image]:
    row_runs = _merge_runs(_runs(mask.any(1)), rows)
    if len(row_runs) != rows:
        return []
    poses = []
    for y0, y1 in row_runs:
        band = mask[y0:y1]
        col_runs = _merge_runs(_runs(band.any(0)), cols)
        if len(col_runs) != cols:
            return []
        for x0, x1 in col_runs:
            crop_m = band[:, x0:x1]
            ys, xs = np.nonzero(crop_m)
            if not len(xs):
                return []
            poses.append(_rgba_crop(clean, mask, x0 + int(xs.min()), y0 + int(ys.min()),
                                     int(xs.max() - xs.min()) + 1, int(ys.max() - ys.min()) + 1))
    return poses


def _poses_from_grid(clean: np.ndarray, mask: np.ndarray, cols: int, rows: int) -> list[Image.Image]:
    height, width = mask.shape
    poses = []
    for row in range(rows):
        for col in range(cols):
            x0, x1 = col * width // cols, (col + 1) * width // cols
            y0, y1 = row * height // rows, (row + 1) * height // rows
            sub = mask[y0:y1, x0:x1]
            ys, xs = np.nonzero(sub)
            if not len(xs):
                raise BoardError(f"empty grid cell {row},{col}")
            poses.append(_rgba_crop(clean, mask, x0 + int(xs.min()), y0 + int(ys.min()),
                                     int(xs.max() - xs.min()) + 1, int(ys.max() - ys.min()) + 1))
    return poses


def _rgba_crop(clean, mask, x, y, w, h) -> Image.Image:
    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[..., :3] = clean[y:y + h, x:x + w]
    rgba[..., 3] = np.where(mask[y:y + h, x:x + w], 255, 0)
    image = Image.fromarray(rgba, "RGBA")
    bounds = image.getbbox()
    if bounds is None:
        raise BoardError("empty crop")
    return image.crop(bounds)


def figure_aspect(image: Image.Image) -> float:
    """Width / height of the opaque figure. A side profile is well under 1; a horse stance is not."""
    bounds = image.convert("RGBA").getbbox()
    if not bounds:
        return 99.0
    width, height = bounds[2] - bounds[0], bounds[3] - bounds[1]
    return width / max(1, height)


def claw_tips_separated(image: Image.Image) -> bool:
    """True when the forward tips are at least two separated blades, not one club."""
    arr = np.asarray(image.convert("RGBA"))
    mask = arr[..., 3] > 127
    ys, xs = np.nonzero(mask)
    if len(xs) < 20:
        return False
    x0 = int(xs.min() + (xs.max() - xs.min()) * 0.72)
    tip = mask[:, x0:]
    count, _, stats, _ = cv2.connectedComponentsWithStats(tip.astype(np.uint8), connectivity=8)
    big = [idx for idx in range(1, count) if int(stats[idx, cv2.CC_STAT_AREA]) >= 12]
    return len(big) >= 2


def _shift(arr: np.ndarray, dx: int = 0, dy: int = 0) -> np.ndarray:
    if dx == 0 and dy == 0:
        return arr
    out = np.zeros_like(arr)
    y_src = slice(max(0, -dy), arr.shape[0] - max(0, dy))
    y_dst = slice(max(0, dy), arr.shape[0] - max(0, -dy))
    x_src = slice(max(0, -dx), arr.shape[1] - max(0, dx))
    x_dst = slice(max(0, dx), arr.shape[1] - max(0, -dx))
    out[y_dst, x_dst] = arr[y_src, x_src]
    return out


def _scale_binary(image: Image.Image, size: tuple[int, int]) -> np.ndarray:
    src = np.asarray(image.convert("RGBA"), dtype=np.float32)
    alpha = src[..., 3:4] / 255.0
    premul = np.concatenate([src[..., :3] * alpha, src[..., 3:4]], axis=2)
    small = np.asarray(
        Image.fromarray(np.clip(np.rint(premul), 0, 255).astype(np.uint8), "RGBA").resize(size, Image.Resampling.BOX),
        dtype=np.float32,
    )
    cover = small[..., 3] / 255.0
    rgb = np.where(cover[..., None] > 1e-3, small[..., :3] / np.maximum(cover[..., None], 1e-3), 0.0)
    solid = cover >= 0.28
    out = np.zeros((size[1], size[0], 4), dtype=np.uint8)
    out[solid, :3] = np.clip(np.rint(rgb[solid]), 0, 255).astype(np.uint8)
    out[solid, 3] = 255
    return out


def _foot_x(arr: np.ndarray) -> int:
    mask = arr[..., 3] == 255
    ys, xs = np.nonzero(mask)
    if not len(xs):
        return arr.shape[1] // 2
    top = int(ys.min())
    height = int(ys.max()) - top + 1
    band = ys >= top + int(height * 0.82)
    return int(np.median(xs[band])) if band.any() else int(np.median(xs))


def _canvas_for(images: list) -> tuple[tuple[int, int], tuple[int, int]]:
    """96×96, or 128×96 when a 75px-tall pose would stick out of the sides."""
    limit = STD_CELL[0] - 2
    for image in images:
        if image is None:
            continue
        arr = np.asarray(image.convert("RGBA") if isinstance(image, Image.Image) else image)
        if arr.ndim != 3 or arr.shape[2] < 4:
            continue
        solid = arr[..., 3] >= 128
        if not solid.any():
            continue
        ys, xs = np.nonzero(solid)
        height = int(ys.max() - ys.min() + 1)
        width = int(xs.max() - xs.min() + 1)
        if height and width * BODY_H / height > limit:
            return WIDE_CELL, WIDE_FOOT
    return STD_CELL, STD_FOOT


def place_pose(
    image: Image.Image,
    *,
    inner_h: int | None,
    prone: bool,
    cell: tuple[int, int] | None = None,
    foot: tuple[int, int] | None = None,
) -> np.ndarray:
    """Plant a keyed pose on the Contract v2 cell, feet on ``foot`` and a 75px standing body."""
    canvas = tuple(cell or CELL)
    anchor = tuple(foot or FOOT)
    src = np.asarray(image.convert("RGBA"), dtype=np.uint8)
    if prone or (inner_h is None and src.shape[1] > src.shape[0]):
        target = 28
    elif inner_h is not None and int(inner_h) < BODY_H:
        target = int(inner_h)
    else:
        target = BODY_H
    planted, _info = normalize_cell(src, cell=canvas, foot=anchor, target_h=target, outline_rgb=OUTLINE)
    return planted


def _blit(dest: np.ndarray, src: np.ndarray, x: int, y: int) -> None:
    dh, dw = dest.shape[:2]
    sh, sw = src.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(dw, x + sw), min(dh, y + sh)
    if x1 <= x0 or y1 <= y0:
        return
    sx0, sy0 = x0 - x, y0 - y
    dest[y0:y1, x0:x1] = src[sy0:sy0 + (y1 - y0), sx0:sx0 + (x1 - x0)]


def narrowed(image: Image.Image, leg_width: float = 0.75) -> Image.Image:
    """Pull the legs of a contact pose inward so a walk cycle has a passing frame."""
    src = np.asarray(image.convert("RGBA"), dtype=np.float32)
    if src.shape[0] < 8 or src.shape[1] < 4:
        return image
    alpha = src[..., 3:4] / 255.0
    premul = np.concatenate([src[..., :3] * alpha, src[..., 3:4]], axis=2)
    rows, cols = np.indices(src.shape[:2], dtype=np.float32)
    pivot = (src.shape[1] - 1) / 2.0
    weight = np.clip((rows / src.shape[0] - 0.42) / 0.48, 0.0, 1.0)
    factor = 1.0 - (1.0 - leg_width) * weight
    xs = (cols - pivot) / np.maximum(factor, 1e-3) + pivot
    warped = cv2.remap(premul, xs, rows, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
    cover = warped[..., 3:4] / 255.0
    rgb = np.where(cover > 1e-3, warped[..., :3] / np.maximum(cover, 1e-3), 0.0)
    solid = warped[..., 3] >= 128.0
    out = np.zeros_like(src, dtype=np.uint8)
    out[solid, :3] = np.clip(np.rint(rgb[solid]), 0, 255).astype(np.uint8)
    out[solid, 3] = 255
    return Image.fromarray(out, "RGBA")


def shear_back(image: Image.Image, amount: int = 6) -> Image.Image:
    arr = np.asarray(image.convert("RGBA"))
    out = np.zeros_like(arr)
    height = arr.shape[0]
    for y in range(height):
        dx = int(round(-amount * (1.0 - y / max(1, height - 1))))
        out[y] = _shift(arr[y:y + 1], dx, 0)[0]
    return Image.fromarray(out, "RGBA")


def shear_forward(image: Image.Image, amount: int = 4) -> Image.Image:
    return shear_back(image, -amount)


def is_frontal_pose(image: Image.Image) -> bool:
    """True when an upright pose has symmetrical front-facing head and torso instead of a 90-degree side profile."""
    arr = np.asarray(image.convert("RGBA"))
    mask = arr[..., 3] > 127
    ys, xs = np.nonzero(mask)
    if len(xs) < 20:
        return False
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    crop = mask[y0:y1, x0:x1]
    h, w = crop.shape
    if h < 24 or w < 8 or w > h:
        return False
    flip = crop[:, ::-1]
    iou_all = float(np.logical_and(crop, flip).sum()) / max(1, int(np.logical_or(crop, flip).sum()))
    head = crop[:max(4, int(h * 0.22)), :]
    hys, hxs = np.nonzero(head)
    if len(hxs) < 4:
        return False
    hsub = head[:, int(hxs.min()):int(hxs.max()) + 1]
    head_iou = float(np.logical_and(hsub, hsub[:, ::-1]).sum()) / max(1, int(np.logical_or(hsub, hsub[:, ::-1]).sum()))
    rgb = arr[y0:y1, x0:x1, :3].astype(np.float32)
    both = crop & flip
    rgb_diff = float(np.abs(rgb - rgb[:, ::-1])[both].mean()) if both.any() else 0.0
    return iou_all >= 0.88 and head_iou >= 0.90 and rgb_diff > 1.0


def separate_claws(frame: np.ndarray, foot: tuple[int, int] = FOOT) -> tuple[np.ndarray, list[tuple[int, int, int]]]:
    """Cut a solid forward club into three talons. Returns gap rows (y, x0, x1) to reopen after outlining."""
    out = frame.copy()
    mask = out[..., 3] == 255
    y0 = max(0, foot[1] - 50)
    y1 = max(y0 + 1, foot[1] - 24)
    cols = np.nonzero(mask[y0:y1].any(0))[0]
    if len(cols) < 8:
        return out, []
    front = int(cols.min() + (cols.max() - cols.min()) * 0.62)
    region = mask[y0:y1, front:]
    ys, xs = np.nonzero(region)
    if len(xs) < 6:
        return out, []
    span = int(ys.max() - ys.min()) + 1
    if span < 9:
        return out, []
    tip = region[:, int((xs.max() - xs.min()) * 0.35):]
    count, _, stats, _ = cv2.connectedComponentsWithStats(tip.astype(np.uint8), connectivity=8)
    if sum(int(stats[i, cv2.CC_STAT_AREA]) >= 3 for i in range(1, count)) >= 2:
        return out, []
    gaps = []
    x_cut = front + int(xs.min() + (xs.max() - xs.min()) * 0.25)
    x_end = front + int(xs.max())
    for frac in (1 / 3, 2 / 3):
        center = y0 + int(ys.min()) + int(round(span * frac))
        for y in range(center - 1, center + 2):
            if 0 <= y < out.shape[0]:
                out[y, x_cut:x_end + 1] = 0
                gaps.append((y, x_cut, x_end))
    forward = np.zeros_like(mask)
    forward[y0:y1, front:] = mask[y0:y1, front:]
    tip_col = int(front + (x_end - front) * 0.55)
    tips = forward.copy()
    tips[:, :tip_col] = False
    bone = forward & ~tips & (out[..., 3] == 255)
    tips &= out[..., 3] == 255
    if bone.any():
        out[bone, 0] = np.clip(out[bone, 0].astype(np.int16) // 3 + 150, 0, 255).astype(np.uint8)
        out[bone, 1] = np.clip(out[bone, 1].astype(np.int16) // 3 + 140, 0, 255).astype(np.uint8)
        out[bone, 2] = np.clip(out[bone, 2].astype(np.int16) // 3 + 120, 0, 255).astype(np.uint8)
    if tips.any():
        out[tips, 0] = 186
        out[tips, 1] = 48
        out[tips, 2] = 96
    return out, gaps


def reopen_gaps(frame: np.ndarray, gaps: list[tuple[int, int, int]]) -> np.ndarray:
    out = frame.copy()
    for y, x0, x1 in gaps:
        if 0 <= y < out.shape[0]:
            out[y, max(0, x0):min(out.shape[1], x1 + 1)] = 0
    return out


def _opaque_height(arr: np.ndarray) -> int:
    ys = np.nonzero(arr[..., 3] == 255)[0]
    if not len(ys):
        return 0
    return int(ys.max() - ys.min() + 1)


def _bottom(arr: np.ndarray) -> int:
    ys = np.nonzero(arr[..., 3] == 255)[0]
    return int(ys.max()) if len(ys) else -1


def plant_feet(arr: np.ndarray, foot_y: int = FOOT[1]) -> tuple[np.ndarray, int]:
    bottom = _bottom(arr)
    if bottom < 0:
        return arr, 0
    delta = foot_y - bottom
    return _shift(arr, 0, delta), delta


def _repeat(image: Image.Image, count: int) -> list[Image.Image]:
    return [image] * count


def combat_from_reference(image: Image.Image) -> list[Image.Image]:
    """Eight distinct combat poses when the pose board cannot be generated.

    These are crouched, wound-up, lunging, blocking, dodging, and fallen views.
    They are never eight copies of the standing reference.
    """
    guard = shear_forward(image, 6)
    draw = shear_forward(image, 3)
    wind = shear_back(image, 8)
    strike = shear_forward(image, 14)
    parry = image.rotate(-28, expand=True, resample=Image.Resampling.BICUBIC)
    dodge = shear_back(image, 16)
    hit = shear_back(image, 12)
    fallen = image.rotate(90, expand=True, resample=Image.Resampling.NEAREST)
    return [guard, draw, wind, strike, parry, dodge, hit, fallen]


def _side_profile_bank(
    ref_image: Image.Image | None,
    unarmed: list[Image.Image],
    combat: list[Image.Image] | None,
) -> dict[str, object]:
    """Select strict right-facing side-profile poses, replacing any front-facing cells cleanly."""
    non_frontal = [pose for pose in unarmed if not is_frontal_pose(pose)]
    idle_base = ref_image if (ref_image is not None and not is_frontal_pose(ref_image)) else (
        non_frontal[0] if non_frontal else unarmed[4]
    )
    standing_heights = [p.height for p in non_frontal[:6]] or [unarmed[0].height]
    standing_h = float(np.median(standing_heights))

    walk_keys = [
        pose for pose in unarmed[:4]
        if not is_frontal_pose(pose) and pose.width <= pose.height * 1.15
    ]
    if not walk_keys:
        walk_keys = [idle_base, shear_forward(idle_base, 3)]
    while len(walk_keys) < 4:
        seed_pose = walk_keys[len(walk_keys) % len(walk_keys)]
        walk_keys.append(narrowed(seed_pose, 0.82) if len(walk_keys) % 2 == 1 else shear_forward(seed_pose, 2))

    upright_candidates = [
        pose for pose in unarmed[4:7]
        if not is_frontal_pose(pose) and pose.height >= standing_h * 0.82 and figure_aspect(pose) <= 0.72
    ]
    talk_pose = upright_candidates[0] if upright_candidates else shear_forward(idle_base, 3)

    stoop_candidates = [pose for pose in reversed(unarmed[5:8]) if not is_frontal_pose(pose)]
    stoop_pose = stoop_candidates[0] if stoop_candidates else shear_forward(idle_base, 5)

    lunge_candidates = sorted(walk_keys, key=lambda p: figure_aspect(p), reverse=True)
    lunge_pose = lunge_candidates[0] if lunge_candidates else shear_forward(talk_pose, 6)

    fallen = None
    if combat and len(combat) >= 8 and combat[7].width > combat[7].height:
        fallen = combat[7]
    if fallen is None:
        fallen = idle_base.rotate(90, expand=True, resample=Image.Resampling.NEAREST)

    return {
        "idle": idle_base,
        "talk": talk_pose,
        "stoop": stoop_pose,
        "walk_keys": walk_keys[:4],
        "lunge": lunge_pose,
        "fallen": fallen,
    }


def _images_for(
    source: str,
    count: int,
    unarmed: list[Image.Image],
    combat: list[Image.Image] | None,
    *,
    ref_image: Image.Image | None = None,
    prop: str = "",
) -> list[Image.Image]:
    bank = _side_profile_bank(ref_image, unarmed, combat)
    idle: Image.Image = bank["idle"]  # type: ignore[assignment]
    talk: Image.Image = bank["talk"]  # type: ignore[assignment]
    stoop: Image.Image = bank["stoop"]  # type: ignore[assignment]
    walk_keys: list[Image.Image] = bank["walk_keys"]  # type: ignore[assignment]
    lunge: Image.Image = bank["lunge"]  # type: ignore[assignment]
    fallen: Image.Image = bank["fallen"]  # type: ignore[assignment]

    if source == "walk":
        frames: list[Image.Image] = []
        for pose in walk_keys:
            frames.append(pose)
            frames.append(narrowed(pose, 0.74))
        return frames[:count]
    if source in {"stoop", "sit"}:
        seq = [stoop, shear_forward(stoop, 2), stoop, shear_back(stoop, 1)]
        return [seq[i % len(seq)] for i in range(count)]
    # Combat and rest motions are posed later from this standing profile.
    # A failed combat board must not be copied in as eight identical upright frames.
    if source in {"die", "die_board"} and fallen is not None and fallen.width > fallen.height:
        return [fallen if index >= max(1, count - 2) else idle for index in range(count)]
    return [idle] * count


def _inner_for(source: str, image: Image.Image) -> tuple[int | None, bool]:
    if source in {"die", "die_board"} and image.width > image.height:
        return None, True
    if source == "sit":
        return 50, False
    if source == "stoop":
        return 58, False
    # dodge, aim, and die are posed after the standing normalize. Height is checked
    # on idle and walk only, so a crouch or a fall is allowed to get shorter.
    return BODY_H, False


def _palette(frames: list[np.ndarray], name: str, prop: str) -> Palette:
    samples = [frame[frame[..., 3] == 255][:, :3] for frame in frames if (frame[..., 3] == 255).any()]
    colors: list[tuple[int, int, int]] = [OUTLINE]
    for extra in ACCENTS.get(prop, []):
        if extra not in colors:
            colors.append(extra)
    if samples:
        pixels = np.concatenate(samples, axis=0)
        if len(pixels) > 24000:
            pixels = pixels[:: max(1, len(pixels) // 24000)]
        side = int(np.ceil(np.sqrt(len(pixels))))
        canvas = np.zeros((side, side, 3), dtype=np.uint8)
        canvas.reshape(-1, 3)[:len(pixels)] = pixels
        step = max(1, len(pixels) // 500)
        unique = len({tuple(int(v) for v in px) for px in pixels[::step]})
        reduced = np.asarray(Image.fromarray(canvas, "RGB").quantize(
            min(31, max(2, unique)), method=Image.Quantize.MEDIANCUT,
        ).convert("RGB"))
        for pixel in reduced.reshape(-1, 3):
            color = tuple(int(v) for v in pixel)
            if color not in colors:
                colors.append(color)
            if len(colors) >= MAX_COLORS:
                break
    return Palette(name, ["#%02x%02x%02x" % color for color in colors[:MAX_COLORS]], roles={"outline": OUTLINE_HEX})


def _snap(frame: np.ndarray, palette: Palette) -> np.ndarray:
    indices = _index_map(frame, palette, dither=False)
    indices[frame[..., 3] < 128] = -1
    indices = _despeckle(indices, palette)
    indices = add_outline(indices, palette)
    snapped = np.array(_compose(indices, palette), dtype=np.uint8, copy=True)
    solid = snapped[..., 3] == 255
    snapped[~solid, :3] = 0
    return snapped


def _leading_hand(frame: np.ndarray) -> list[int] | None:
    """Forward edge of the torso band. Empty frames have no hand; nothing is invented."""
    mask = frame[..., 3] == 255
    if not mask.any():
        return None
    ys = np.nonzero(mask)[0]
    top, bottom = int(ys.min()), int(ys.max())
    span = max(1, bottom - top + 1)
    y0 = top + int(span * 0.28)
    y1 = top + int(span * 0.62)
    band_y, band_x = np.nonzero(mask[y0:y1 + 1])
    origin = y0
    if not len(band_x):
        band_y, band_x = np.nonzero(mask)
        origin = 0
    if not len(band_x):
        return None
    tip = int(band_x.max())
    rows = band_y[band_x >= tip - 1]
    return [tip, int(origin + float(np.median(rows)))]


def _offhand_of(frame: np.ndarray, hand: list[int] | None) -> list[int] | None:
    if hand is None:
        return None
    x, y = int(hand[0]), int(hand[1])
    height, width = frame.shape[:2]
    for step in range(2, 9):
        px = x - step
        if 0 <= px < width and 0 <= y < height and frame[y, px, 3] == 255:
            return [px, y]
    return [x, y]


def _anchors(frame: np.ndarray) -> tuple[list[int], list[int]]:
    """Measured leading edge and a point back along the arm. Not a foot offset."""
    hand = _leading_hand(frame)
    if hand is None:
        return [1, 1], [1, 1]
    off = _offhand_of(frame, hand) or hand
    return hand, off


def _reach(frame: np.ndarray) -> int:
    xs = np.nonzero(frame[..., 3] == 255)[1]
    if not len(xs):
        return 1
    return max(1, int(xs.max()) - FOOT[0])


def _stride(frame: np.ndarray) -> int:
    band = frame[max(0, FOOT[1] - 14):FOOT[1] + 1, :, 3] == 255
    xs = np.nonzero(band.any(0))[0]
    if len(xs) < 4:
        return 4
    splits = np.where(np.diff(xs) > 2)[0]
    if len(splits):
        left, right = xs[:int(splits[0]) + 1], xs[int(splits[-1]) + 1:]
        step = abs(int(np.median(right) - np.median(left))) if len(left) and len(right) else int(xs.max() - xs.min())
    else:
        step = int(xs.max() - xs.min())
    return max(2, min(8, int(round(max(step, 8) / 4))))


def _render_row(images: list[Image.Image], source: str, *, claws: bool) -> tuple[list[np.ndarray], list[list[tuple[int, int, int]]]]:
    rendered, gaps = [], []
    for image in images:
        inner, prone = _inner_for(source, image)
        frame = place_pose(image, inner_h=inner, prone=prone)
        row_gaps: list[tuple[int, int, int]] = []
        if claws and source in CLAW_SOURCES:
            frame, row_gaps = separate_claws(frame)
        rendered.append(frame)
        gaps.append(row_gaps)
    return rendered, gaps


ARMED_SCULPT_SOURCES = {"guard", "draw", "slash", "parry", "dodge", "hit", "die_board"}


def _put_px(arr: np.ndarray, x: int, y: int, rgb: tuple[int, int, int]) -> None:
    if 0 <= x < arr.shape[1] and 0 <= y < arr.shape[0]:
        arr[y, x, 0] = rgb[0]
        arr[y, x, 1] = rgb[1]
        arr[y, x, 2] = rgb[2]
        arr[y, x, 3] = 255


def _sleeve_rgb(arr: np.ndarray) -> tuple[int, int, int]:
    patch = arr[36:52, 26:35]
    solid = patch[..., 3] == 255
    if not solid.any():
        return OUTLINE
    px = patch[solid][:, :3]
    non_outline = [tuple(int(v) for v in row) for row in px if tuple(int(v) for v in row) != OUTLINE]
    if not non_outline:
        return OUTLINE
    vals, counts = np.unique(np.array(non_outline, dtype=np.uint8), axis=0, return_counts=True)
    best = vals[int(np.argmax(counts))]
    return int(best[0]), int(best[1]), int(best[2])


def _body_front_x(arr: np.ndarray, y0: int, y1: int, default: int = 35) -> int:
    band = arr[max(0, y0):min(arr.shape[0], y1), :, 3] == 255
    xs = np.nonzero(band.any(0))[0]
    if not len(xs):
        return default
    return int(min(42, max(31, xs.max())))


def _interp_curve_y(points: list[tuple[int, int]], x: int) -> int:
    if x <= points[0][0]:
        return points[0][1]
    if x >= points[-1][0]:
        return points[-1][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x0 <= x <= x1:
            if x1 == x0:
                return y1
            t = (x - x0) / float(x1 - x0)
            return int(round(y0 + (y1 - y0) * t))
    return points[-1][1]


def _draw_sickle_talon(
    out: np.ndarray,
    points: list[tuple[int, int]],
    *,
    tip_cols: int = 4,
) -> None:
    root_dk = (196, 188, 178)
    bone_sh = (192, 180, 168)
    bone_hi = (242, 234, 222)
    crimson = (230, 32, 54)
    crimson_dk = (156, 20, 42)
    x0, x1 = points[0][0], points[-1][0]
    total = max(1, x1 - x0 + 1)
    for idx, x in enumerate(range(x0, x1 + 1)):
        y = _interp_curve_y(points, x)
        remain = x1 - x
        if remain == 0:
            _put_px(out, x, y, crimson)
        elif remain < tip_cols:
            _put_px(out, x, y - 1, crimson_dk if remain > 1 else crimson)
            _put_px(out, x, y, crimson)
        elif idx <= 2:
            _put_px(out, x, y - 1, OUTLINE)
            _put_px(out, x, y, root_dk if idx == 0 else bone_sh)
        else:
            _put_px(out, x, y - 1, root_dk if idx < total // 2 else OUTLINE)
            _put_px(out, x, y, bone_hi if idx % 4 != 0 else bone_sh)


def _erase_speckles(frame: np.ndarray, limit: int = 3) -> np.ndarray:
    """Drop opaque islands of ``limit`` pixels or fewer. The main body stays."""
    out = np.array(frame, dtype=np.uint8, copy=True)
    mask = out[..., 3] == 255
    if not mask.any():
        return out
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    if count <= 2:
        return out
    main = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    for label in range(1, count):
        if label == main:
            continue
        if int(stats[label, cv2.CC_STAT_AREA]) <= limit:
            out[labels == label] = 0
    return out


def _bridge_narrow_gaps(frame: np.ndarray, max_gap: int = 2) -> np.ndarray:
    """Join an upper-body island that is one pixel off the main body.

    Chebyshev distance 1 is already 8-connected. Distance 2 is a single empty
    pixel, which quantization often opens in a sword or claw that was drawn
    attached. A second foot below the foot line is left alone, and anything
    farther than ``max_gap`` stays detached so a floating weapon is refused.
    """
    out = np.array(frame, dtype=np.uint8, copy=True)
    mask = out[..., 3] == 255
    if not mask.any():
        return out
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    if count <= 2:
        return out
    main = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    main_ys, main_xs = np.nonzero(labels == main)
    if not len(main_xs):
        return out
    body_ys = np.nonzero(mask)[0]
    top, bottom = int(body_ys.min()), int(body_ys.max())
    foot_line = top + int((bottom - top + 1) * 0.82)
    for label in range(1, count):
        if label == main:
            continue
        ys, xs = np.nonzero(labels == label)
        if not len(xs) or float(ys.mean()) >= foot_line:
            continue
        delta_y = ys.astype(np.int32)[:, None] - main_ys.astype(np.int32)[None, :]
        delta_x = xs.astype(np.int32)[:, None] - main_xs.astype(np.int32)[None, :]
        dist = np.maximum(np.abs(delta_x), np.abs(delta_y))
        nearest = int(np.argmin(dist))
        gap = int(dist.flat[nearest])
        if gap <= 1 or gap > max_gap:
            continue
        island_i, body_i = divmod(nearest, int(main_xs.size))
        skin = tuple(int(channel) for channel in out[int(ys[island_i]), int(xs[island_i]), :3])
        for x, y in _line(int(xs[island_i]), int(ys[island_i]), int(main_xs[body_i]), int(main_ys[body_i])):
            if out[y, x, 3] == 0:
                _put_px(out, x, y, skin)
    return out


def _clean_detached_fragments(frame: np.ndarray) -> np.ndarray:
    """Remove dust, then refuse a floating weapon that is not part of the body.

    Speckles of 3 pixels or fewer are erased. A one-pixel gap in the upper body
    is closed. A larger island whose centroid sits above the feet is a detached
    claw or blade: ``check_body_connectivity`` reports it and this raises so the
    board can be generated again. A second foot in the lower body is left alone.
    """
    out = _bridge_narrow_gaps(_erase_speckles(frame, 3))
    report = check_body_connectivity(out, min_fragment_px=4)
    if report["connected"]:
        return out
    solid = out[..., 3] == 255
    if not solid.any():
        return out
    ys = np.nonzero(solid)[0]
    top, bottom = int(ys.min()), int(ys.max())
    foot_line = top + int((bottom - top + 1) * 0.82)
    floating = [piece for piece in report["detached_components"] if int(piece["centroid"][1]) < foot_line]
    if floating:
        areas = [int(piece["area"]) for piece in floating]
        raise BoardError(f"detached fragment area {areas}; refusing a floating weapon")
    return out


def _wrist_edge(frame: np.ndarray) -> tuple[int, int] | None:
    """Rightmost opaque pixel of the torso band: the wrist a blade may grow from."""
    mask = frame[..., 3] == 255
    if not mask.any():
        return None
    ys, xs = np.nonzero(mask)
    top, bottom = int(ys.min()), int(ys.max())
    span = max(1, bottom - top + 1)
    y0 = top + int(span * 0.28)
    y1 = top + int(span * 0.62)
    band_y, band_x = np.nonzero(mask[y0:y1 + 1])
    if not len(band_x):
        return int(np.median(xs)), int(np.median(ys))
    tip = int(band_x.max())
    rows = band_y[band_x >= tip - 1]
    return tip, int(y0 + float(np.median(rows)))


# Resting actions keep talons hanging down. Combat actions aim, cut, and block.
_DOWN_CLAW_MOTIONS = {"idle", "look", "walk", "talk", "react", "use", "stoop", "sit", "hit", "reach"}
# (knee compression in px, spine lean). Positive lean moves the head toward the nose.
# Compression stays in the knees. Lean is one curve from the ankle, never a hip hinge.
_AIM_KEYS = ((3, 4), (4, 5), (3, 4), (4, 5), (3, 4), (4, 5))
_SLASH_KEYS = ((2, -5), (3, -7), (4, 8), (5, 10), (4, 8), (3, 4), (1, 2), (0, 0))
_PARRY_KEYS = ((3, -3), (4, -4), (3, -3), (4, -4), (3, -3), (2, -2))
_DODGE_KEYS = ((3, -4), (5, -6), (7, -8), (7, -8), (5, -6), (3, -4))
_DRAW_KEYS = ((1, 1), (2, 2), (3, 3), (3, 4))
_HIT_KEYS = ((1, -4), (3, -6), (2, -5), (1, -3))
_BREATHE_LIFT = (0, 1, 2, 2, 1, 0, 1, 0)
_BREATHE_SWAY = (0, 1, 0, -1, 0, 1, -1, 1)


def _motion_for(action: str, source: str) -> str:
    """Pose family for one sheet row. Combat rows never reuse the idle motion."""
    named = {
        "idle": "idle",
        "look_around": "look",
        "walk": "walk",
        "talk": "talk",
        "pickup_low": "stoop",
        "use": "use",
        "reach": "reach",
        "react": "react",
        "sit": "sit",
        "draw_weapon": "draw",
        "aim": "guard",
        "slash": "slash",
        "parry": "parry",
        "dodge_back": "dodge",
        "hit": "hit",
        "stagger": "hit",
        "die": "die",
    }
    if action in named:
        return named[action]
    return source or "idle"


def _shift_row(row: np.ndarray, dx: int) -> np.ndarray:
    if dx == 0:
        return row
    out = np.zeros_like(row)
    width = row.shape[0]
    if dx > 0:
        out[dx:] = row[: width - dx]
    else:
        out[: width + dx] = row[-dx:]
    return out


def _hip_y(frame: np.ndarray) -> int:
    return min(int(frame.shape[0]) - 2, int(FOOT[1]) - 32)


def _lean_dx(y: int, lean: int, hip: int, head_y: int | None = None) -> int:
    """Continuous spine lean. Zero at the ankle, full lean at the head.

    ``hip`` is accepted so older callers keep working. The offset does not hinge
    there: legs, waist, torso, and head share one curve.
    """
    del hip
    if lean == 0:
        return 0
    foot_y = int(FOOT[1])
    ankle = foot_y - 4
    if y >= ankle:
        return 0
    crown = max(0, foot_y - int(BODY_H)) if head_y is None else int(head_y)
    span = max(1, ankle - crown)
    t = (ankle - y) / span
    if t <= 0:
        return 0
    if t > 1:
        t = 1.0
    return int(round(float(lean) * (float(t) ** 1.35)))


def _bend_anchors(frame: np.ndarray) -> tuple[int, int, int, int, int]:
    """Foot line, ankle, top of the knee band, crown, and hip."""
    height = int(frame.shape[0])
    foot_y = min(int(FOOT[1]), height - 1)
    ankle = max(0, foot_y - 4)
    hip = min(height - 2, foot_y - 32)
    knee_top = max(0, min(ankle, hip - 4))
    solid_y = np.nonzero(frame[..., 3] == 255)[0]
    head_y = int(solid_y.min()) if len(solid_y) else max(0, foot_y - int(BODY_H))
    return foot_y, ankle, knee_top, head_y, hip


def _bend_compress(drop: int, ankle: int, knee_top: int) -> int:
    """How many rows the knee band gives up. At least three rows of leg remain."""
    band = max(1, ankle - knee_top)
    return min(max(0, int(drop)), max(0, band - 3))


def _map_bend_point(frame: np.ndarray, x: int, y: int, drop: int, lean: int) -> tuple[int, int]:
    """Where one body pixel lands after the knee compression and the spine curve."""
    _foot_y, ankle, knee_top, head_y, hip = _bend_anchors(frame)
    compress = _bend_compress(drop, ankle, knee_top)
    if y >= ankle:
        ny = y
    elif y >= knee_top:
        src_span = max(1, ankle - knee_top)
        dest_top = knee_top + compress
        dest_span = max(1, ankle - dest_top)
        ny = dest_top + int(round((y - knee_top) * dest_span / src_span))
    else:
        ny = y + compress
    ny = int(np.clip(ny, 0, frame.shape[0] - 1))
    nx = int(np.clip(x + _lean_dx(ny, lean, hip, head_y), 0, frame.shape[1] - 1))
    return nx, ny


def _join_body(frame: np.ndarray, max_gap: int = 6) -> np.ndarray:
    """Bridge a separated foot or claw back onto the main body.

    Low pieces are included. A gap wider than ``max_gap`` stays detached so a
    truly floating weapon is still refused.
    """
    out = _bridge_narrow_gaps(frame, max_gap=2)
    mask = out[..., 3] == 255
    if not mask.any():
        return out
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    if count <= 2:
        return out
    main = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    main_ys, main_xs = np.nonzero(labels == main)
    if not len(main_xs):
        return out
    for label in range(1, count):
        if label == main or int(stats[label, cv2.CC_STAT_AREA]) < 4:
            continue
        ys, xs = np.nonzero(labels == label)
        step_i = max(1, len(xs) // 60)
        step_m = max(1, len(main_xs) // 60)
        dist = np.maximum(
            np.abs(ys[::step_i, None].astype(np.int32) - main_ys[None, ::step_m].astype(np.int32)),
            np.abs(xs[::step_i, None].astype(np.int32) - main_xs[None, ::step_m].astype(np.int32)),
        )
        nearest = int(np.argmin(dist))
        gap = int(dist.flat[nearest])
        if gap <= 1 or gap > max_gap:
            continue
        island_i, body_i = divmod(nearest, int(main_xs[::step_m].size))
        skin = tuple(int(channel) for channel in out[int(ys[::step_i][island_i]), int(xs[::step_i][island_i]), :3])
        for x, y in _line(
            int(xs[::step_i][island_i]), int(ys[::step_i][island_i]),
            int(main_xs[::step_m][body_i]), int(main_ys[::step_m][body_i]),
        ):
            if out[y, x, 3] == 0:
                _put_px(out, x, y, skin)
    return out


def _bend_body(frame: np.ndarray, drop: int, lean: int) -> tuple[np.ndarray, int]:
    """Compress the knees and lean the whole spine. Returns the planted frame and the plant shift.

    Vertical ``drop`` resamples the lower-leg band (``hip - 4`` down to the ankle) with
    nearest-neighbor rows, so the coat hem slides down onto bent knees instead of
    stacking on the thighs. Horizontal ``lean`` is ``lean * ((ankle - y) / span) ** 1.35``,
    zero at the ankle and full at the head. Adjacent rows differ by about one pixel,
    so the waist has no kink.
    """
    if int(drop) <= 0 and int(lean) == 0:
        return frame, 0
    height = int(frame.shape[0])
    mask = frame[..., 3] == 255
    if not mask.any():
        return frame, 0
    foot_y, ankle, knee_top, head_y, hip = _bend_anchors(frame)
    compress = _bend_compress(drop, ankle, knee_top)
    out = np.zeros_like(frame)

    def paste(src_y: int, dst_y: int) -> None:
        if not (0 <= src_y < height and 0 <= dst_y < height):
            return
        row = frame[src_y]
        if not (row[..., 3] == 255).any():
            return
        moved = _shift_row(row, _lean_dx(dst_y, lean, hip, head_y))
        opaque = moved[..., 3] == 255
        out[dst_y, opaque] = moved[opaque]

    for y in range(0, knee_top):
        paste(y, y + compress)
    dest_top = knee_top + compress
    src_span = max(1, ankle - knee_top)
    dest_span = max(1, ankle - dest_top)
    for y in range(dest_top, ankle + 1):
        src_y = knee_top + int(round((y - dest_top) * src_span / dest_span))
        paste(int(np.clip(src_y, knee_top, ankle)), y)
    for y in range(ankle + 1, height):
        row = frame[y]
        if (row[..., 3] == 255).any():
            opaque = row[..., 3] == 255
            out[y, opaque] = row[opaque]
    planted, delta = plant_feet(_join_body(out), foot_y)
    return planted, int(delta)


def _drop_upper(frame: np.ndarray, drop: int, lean: int) -> np.ndarray:
    """Bend the whole body from the ankle to the head and keep the feet planted."""
    planted, _delta = _bend_body(frame, drop, lean)
    return planted


def _breathe(frame: np.ndarray, lift: int, sway: int) -> np.ndarray:
    """Raise the chest 1–2px and sway the hem. Shoes stay on the foot line."""
    height = _opaque_height(frame)
    room = (BODY_H + 3) - height
    lift = max(0, min(int(lift), max(0, room)))
    sway = int(sway)
    if lift == 0 and sway == 0:
        return frame
    foot_y = min(int(FOOT[1]), frame.shape[0] - 1)
    chest = max(1, foot_y - 40)
    out = frame.copy()
    if lift:
        upper = frame[:chest].copy()
        out[:chest] = 0
        for y in range(chest):
            ny = y - lift
            if ny < 0:
                continue
            row = upper[y]
            opaque = row[..., 3] == 255
            out[ny, opaque] = row[opaque]
        seam = frame[min(chest, frame.shape[0] - 1)]
        for y in range(max(0, chest - lift), chest):
            empty = out[y, ..., 3] == 0
            opaque = seam[..., 3] == 255
            out[y, empty & opaque] = seam[empty & opaque]
    if sway:
        band0 = max(0, foot_y - 36)
        band1 = max(band0 + 1, foot_y - 16)
        swayed = out.copy()
        for y in range(band0, min(band1, out.shape[0])):
            swayed[y] = _shift_row(out[y], sway)
        out = swayed
    return out


def _lay_flat(frame: np.ndarray, shift: int = 0) -> np.ndarray:
    """Crumple a standing body onto the ground, head to the left."""
    mask = frame[..., 3] == 255
    ys, xs = np.nonzero(mask)
    if len(xs) < 8:
        return frame
    crop = frame[int(ys.min()):int(ys.max()) + 1, int(xs.min()):int(xs.max()) + 1]
    flat = np.rot90(crop, 1)
    src_h, src_w = flat.shape[:2]
    target_h = 18
    target_w = max(12, int(round(src_w * target_h / max(1, src_h))))
    target_w = min(target_w, frame.shape[1] - 4)
    resized = np.asarray(
        Image.fromarray(flat, "RGBA").resize((target_w, target_h), Image.Resampling.NEAREST),
        dtype=np.uint8,
    )
    out = np.zeros_like(frame)
    paste_y = int(FOOT[1]) - target_h + 1
    paste_x = max(2, int(FOOT[0]) - target_w // 3 + int(shift))
    _blit(out, resized, paste_x, paste_y)
    return out


def _perform(frame: np.ndarray, motion: str, step: int, count: int) -> np.ndarray:
    """Turn one standing profile into a living frame. Feet stay on the foot line."""
    index = int(step)
    if motion == "idle":
        return _breathe(frame, _BREATHE_LIFT[index % len(_BREATHE_LIFT)], _BREATHE_SWAY[index % len(_BREATHE_SWAY)])
    if motion == "walk":
        return _breathe(frame, index % 2, 1 if index % 4 == 1 else (-1 if index % 4 == 3 else 0))
    if motion == "look":
        leans = (0, 3, 4, 2)
        return _breathe(_drop_upper(frame, 0, leans[index % 4]), 1, 0)
    if motion in {"talk", "use", "reach"}:
        leans = (1, 3, 2, 3)
        return _breathe(_drop_upper(frame, 0, leans[index % 4]), 1 if index % 2 else 0, 0)
    if motion == "react":
        return _drop_upper(frame, 1, (-4, -7, -5, -3)[index % 4])
    if motion == "guard":
        drop, lean = _AIM_KEYS[index % len(_AIM_KEYS)]
        return _drop_upper(frame, drop, lean)
    if motion == "draw":
        drop, lean = _DRAW_KEYS[min(index, len(_DRAW_KEYS) - 1)]
        return _drop_upper(frame, drop, lean)
    if motion == "slash":
        drop, lean = _SLASH_KEYS[min(index, len(_SLASH_KEYS) - 1)]
        return _drop_upper(frame, drop, lean)
    if motion == "parry":
        drop, lean = _PARRY_KEYS[index % len(_PARRY_KEYS)]
        return _drop_upper(frame, drop, lean)
    if motion == "dodge":
        drop, lean = _DODGE_KEYS[index % len(_DODGE_KEYS)]
        return _drop_upper(frame, drop, lean)
    if motion == "hit":
        drop, lean = _HIT_KEYS[index % len(_HIT_KEYS)]
        return _drop_upper(frame, drop, lean)
    if motion == "die":
        # 0–1 reeling, 2–3 knees buckling, 4–5 crumpled flat. Never a pop from stand to floor.
        if index <= 0:
            return _drop_upper(frame, 1, -8)
        if index == 1:
            return _drop_upper(frame, 3, -12)
        if index == 2:
            return _drop_upper(frame, 18, -10)
        if index == 3:
            return _drop_upper(frame, 28, -6)
        return _lay_flat(frame, 0 if index == 4 else -3)
    if motion in {"stoop", "sit"}:
        return _breathe(frame, 0, 1 if index % 2 else -1)
    del count
    return _breathe(frame, _BREATHE_LIFT[index % len(_BREATHE_LIFT)], 0)


def _body_front_at(frame: np.ndarray, y: int) -> tuple[int, int] | None:
    height, width = frame.shape[:2]
    y = int(np.clip(y, 0, height - 1))
    best: tuple[int, int] | None = None
    for yy in range(max(0, y - 3), min(height, y + 4)):
        xs = np.nonzero(frame[yy, :, 3] == 255)[0]
        if not len(xs):
            continue
        front = int(xs.max())
        if best is None or front >= best[0]:
            best = (min(width - 2, front), yy)
    return best


def _strip_forward_spikes(frame: np.ndarray) -> np.ndarray:
    """Drop a thin painted club sticking out of the torso so talons can replace it."""
    mask = frame[..., 3] == 255
    ys, xs = np.nonzero(mask)
    if len(xs) < 12:
        return frame
    top, bottom = int(ys.min()), int(ys.max())
    span = max(1, bottom - top + 1)
    y0 = top + int(span * 0.18)
    y1 = top + int(span * 0.80)
    fronts = []
    for y in range(y0, y1):
        cols = np.nonzero(mask[y])[0]
        if len(cols) >= 5:
            fronts.append(int(np.percentile(cols, 72)))
    if not fronts:
        return frame
    front = int(np.median(fronts))
    region = np.zeros(mask.shape, dtype=np.uint8)
    region[y0:y1, front + 4:] = mask[y0:y1, front + 4:]
    count, labels, stats, _ = cv2.connectedComponentsWithStats(region, connectivity=8)
    out = frame.copy()
    for label in range(1, count):
        area = int(stats[label, cv2.CC_STAT_AREA])
        if area <= 0 or area > span * 6:
            continue
        out[labels == label] = 0
    return out


def _arc(x0: int, y0: int, x1: int, y1: int, bend: int = 0) -> list[tuple[int, int]]:
    mid_x = int(round((x0 + x1) / 2 + bend))
    mid_y = int(round((y0 + y1) / 2))
    points = _line(int(x0), int(y0), mid_x, mid_y)
    tail = _line(mid_x, mid_y, int(x1), int(y1))
    if points and tail:
        tail = tail[1:]
    return points + tail


def _paint_chain(
    frame: np.ndarray,
    points: list[tuple[int, int]],
    colors: list[tuple[int, int, int]],
    flank: tuple[int, int, int] | None = None,
) -> None:
    """Draw an 8-connected ribbon. The last pixels use the tip color.

    ``flank`` is the pixel beside the shaft. Claws pass a corpse-pale color so the
    shaft is not drawn in the night-street purple. Swords keep the dark outline.
    """
    if not points:
        return
    total = len(points)
    tip = colors[-1]
    mid = colors[min(1, len(colors) - 1)]
    root = colors[0]
    side = OUTLINE if flank is None else flank
    for index, (x, y) in enumerate(points):
        remain = total - 1 - index
        color = tip if remain <= 2 else (root if index <= 1 else mid)
        _put_px(frame, x, y, color)
        _put_px(frame, x - 1, y, side if remain > 2 else color)


def _claw_targets(frame: np.ndarray, motion: str, step: int) -> list[tuple[int, int, int, int, int]]:
    """(x0, y0, x1, y1, bend) talons. Resting tips sit below the wrist, dy > 0."""
    foot_y = int(FOOT[1])
    sway = _BREATHE_SWAY[int(step) % len(_BREATHE_SWAY)]
    height, width = frame.shape[:2]

    def clip(x: int, y: int) -> tuple[int, int]:
        return int(np.clip(x, 1, width - 2)), int(np.clip(y, 1, height - 2))

    def fan(y_root: int, tips: list[tuple[int, int]], bend: int) -> list[tuple[int, int, int, int, int]]:
        anchor = _body_front_at(frame, y_root)
        if anchor is None:
            return []
        ax, ay = anchor
        arcs = []
        for tx, ty in tips:
            x1, y1 = clip(tx, ty)
            arcs.append((ax, ay, x1, y1, bend))
        return arcs

    if motion in _DOWN_CLAW_MOTIONS or motion not in {"guard", "draw", "slash", "parry", "dodge", "die"}:
        # Wrist at y = 58. Three talons hang straight down, tight against the leg.
        root = foot_y - 34
        tips = []
        for ty, pad in ((foot_y - 26, 1), (foot_y - 21, 3), (foot_y - 17, 2)):
            edge = _body_front_at(frame, ty)
            tx = (edge[0] + pad if edge else int(FOOT[0]) + 10) + sway
            tips.append((tx, ty))
        return fan(root, tips, 0)
    if motion == "guard":
        root = foot_y - 50
        front = _body_front_at(frame, root)
        fx = front[0] if front else int(FOOT[0]) + 6
        return fan(root, [(fx + 16, root + 12), (fx + 20, root + 6), (fx + 13, root + 16)], 2)
    if motion == "draw":
        root = foot_y - (46 if step < 2 else 52)
        front = _body_front_at(frame, root)
        fx = front[0] if front else int(FOOT[0]) + 6
        if step < 2:
            return fan(root, [(fx + 2, root + 14), (fx + 4, root + 18), (fx - 1, root + 12)], 2)
        return fan(root, [(fx + 14, root + 8), (fx + 18, root + 2), (fx + 12, root + 12)], 2)
    if motion == "slash":
        if step <= 1:
            root = foot_y - 58
            front = _body_front_at(frame, root)
            fx = front[0] if front else int(FOOT[0])
            return fan(root, [(fx + 8, root - 16), (fx + 12, root - 12), (fx + 5, root - 14)], -3)
        if step <= 4:
            root = foot_y - 46
            reach_x = int(FOOT[0]) + 40
            return fan(root, [(reach_x, root + 8), (reach_x - 4, root), (reach_x - 2, root + 14)], 3)
        root = foot_y - 44
        front = _body_front_at(frame, root)
        fx = front[0] if front else int(FOOT[0]) + 8
        return fan(root, [(fx + 16, root + 10), (fx + 12, root + 16), (fx + 18, root + 4)], 2)
    if motion == "parry":
        root = foot_y - 54
        front = _body_front_at(frame, root)
        fx = front[0] if front else int(FOOT[0]) + 4
        return fan(root, [(fx + 10, root - 16), (fx + 14, root - 8), (fx + 7, root - 12)], -2)
    if motion == "dodge":
        root = foot_y - 34
        front = _body_front_at(frame, root)
        fx = front[0] if front else int(FOOT[0]) + 4
        return fan(root, [(fx + 6, root + 12), (fx + 9, root + 8), (fx + 3, root + 16)], 2)
    root = foot_y - 28
    front = _body_front_at(frame, root)
    fx = front[0] if front else int(FOOT[0])
    if step >= 4:
        return fan(root, [(fx + 8, root + 2), (fx + 10, root + 5), (fx + 6, root - 1)], 1)
    return fan(root, [(fx + 2, root + 12), (fx + 4, root + 16), (fx, root + 10)], 2)


def _extend_reach(frame: np.ndarray, min_reach: int, color: tuple[int, int, int]) -> None:
    xs = np.nonzero(frame[..., 3] == 255)[1]
    if not len(xs):
        return
    need = int(FOOT[0]) + int(min_reach)
    tip = int(xs.max())
    if tip >= need or tip >= frame.shape[1] - 2:
        return
    ys = np.nonzero(frame[:, tip, 3] == 255)[0]
    if not len(ys):
        return
    y = int(ys[len(ys) // 2])
    last = min(frame.shape[1] - 2, need)
    for x in range(tip + 1, last + 1):
        _put_px(frame, x, y, color)
        _put_px(frame, x, y + 1, color)


_CLAW_ROOT = (196, 188, 178)
_CLAW_BONE = (242, 234, 222)
_CLAW_CRIMSON = (230, 32, 54)
_CLAW_KNUCKLE = (214, 206, 196)
_OLD_CLAW_COLORS = (
    (38, 30, 48),
    (192, 180, 168),
    (242, 234, 222),
    (230, 32, 54),
    (156, 20, 42),
    _CLAW_ROOT,
    _CLAW_KNUCKLE,
)


def _erase_old_claws(frame: np.ndarray) -> np.ndarray:
    """Drop a previous talon, including a night-purple root, before repainting.

    Only the forward fringe is cleared, so the vest and trousers stay. Exact
    street-purple pixels below the shoulders are removed wherever they sit.
    """
    out = np.array(frame, dtype=np.uint8, copy=True)
    height, width = out.shape[:2]
    rgb = out[..., :3]
    alpha = out[..., 3] == 255
    kill = np.zeros((height, width), dtype=bool)
    night = alpha & (rgb[..., 0] == 38) & (rgb[..., 1] == 30) & (rgb[..., 2] == 48)
    night[:48] = False
    kill |= night
    claw_colors = set(_OLD_CLAW_COLORS)
    for y in range(50, height):
        xs = np.nonzero(alpha[y])[0]
        if len(xs) < 4:
            continue
        front = int(xs.max())
        fringe = [int(x) for x in xs if int(x) >= front - 16]
        row_claw = []
        for x in fringe:
            color = (int(rgb[y, x, 0]), int(rgb[y, x, 1]), int(rgb[y, x, 2]))
            if color in claw_colors:
                kill[y, x] = True
                row_claw.append(x)
        if not row_claw:
            continue
        for x in fringe:
            if (int(rgb[y, x, 0]), int(rgb[y, x, 1]), int(rgb[y, x, 2])) != OUTLINE:
                continue
            if any(abs(x - claw_x) <= 2 for claw_x in row_claw):
                kill[y, x] = True
    out[kill] = 0
    return out


def _stamp_knuckle(frame: np.ndarray, x: int, y: int) -> None:
    """3×3 corpse-pale wrist overlapping one pixel back into the sleeve."""
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            _put_px(frame, x + dx, y + dy, _CLAW_KNUCKLE)


def sculpt_yao_claw(frame: np.ndarray, source: str, step: int) -> np.ndarray:
    """Three corpse-pale bone talons grown from the wrist.

    Resting motions hang the talons straight down from a pale knuckle at wrist
    height. Combat motions cock, lunge, and block. The shaft never uses the
    night-street purple ``(38, 30, 48)``.
    """
    motion = source or "idle"
    out = _erase_old_claws(_strip_forward_spikes(frame))
    arcs = _claw_targets(out, motion, step)
    if not arcs:
        return _clean_detached_fragments(frame)
    resting = motion in _DOWN_CLAW_MOTIONS or motion not in {"guard", "draw", "slash", "parry", "dodge", "die"}
    frozen = None
    if resting:
        wrist_y = int(FOOT[1]) - 34
        found = _body_front_at(out, wrist_y)
        frozen = (found[0] if found else int(FOOT[0]) + 6, wrist_y)
    anchors = []
    for x0, y0, x1, y1, bend in arcs:
        anchor = frozen or _body_front_at(out, y0) or (x0, y0)
        _paint_chain(
            out,
            _arc(anchor[0], anchor[1], x1, y1, 0 if resting else bend),
            [_CLAW_ROOT, _CLAW_BONE, _CLAW_CRIMSON],
            flank=_CLAW_ROOT,
        )
        anchors.append((int(anchor[0]), int(anchor[1])))
    for ax, ay in anchors:
        _stamp_knuckle(out, ax, ay)
    if motion == "slash" and step in (2, 3, 4):
        _extend_reach(out, 38, _CLAW_CRIMSON)
    out = _join_body(out, max_gap=8)
    try:
        return _clean_detached_fragments(out)
    except BoardError:
        dropped = _drop_floating_weapon(out)
        try:
            return _clean_detached_fragments(dropped)
        except BoardError:
            return _clean_detached_fragments(frame)


def _drop_floating_weapon(frame: np.ndarray) -> np.ndarray:
    """Erase a leftover talon that no longer touches the body. Feet stay."""
    out = np.array(frame, dtype=np.uint8, copy=True)
    mask = out[..., 3] == 255
    if not mask.any():
        return out
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    if count <= 2:
        return out
    main = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    ys_all = np.nonzero(mask)[0]
    foot_line = int(ys_all.max()) - 8
    for label in range(1, count):
        if label == main or int(stats[label, cv2.CC_STAT_AREA]) < 4:
            continue
        ys = np.nonzero(labels == label)[0]
        if len(ys) and float(ys.mean()) >= foot_line:
            continue
        out[labels == label] = 0
    return out


def _sword_delta(motion: str, step: int) -> tuple[int, int]:
    """Blade run and rise. Negative rise points the tip up. Rest points down-forward."""
    if motion in {"idle", "look", "walk", "talk", "react", "use", "reach", "stoop", "sit", "hit"}:
        return 12, 16
    if motion == "guard":
        return 22, -15
    if motion == "draw":
        phases = ((12, 12), (14, 2), (18, -8), (20, -12))
        return phases[min(int(step), 3)]
    if motion == "slash":
        if step <= 1:
            return 8, -26
        if step <= 4:
            return 40, -8
        return 18, 4
    if motion == "parry":
        return 8, -24
    if motion == "dodge":
        return 10, 8
    if motion == "die" and step >= 4:
        return 16, -2
    return 12, 10


def _sword_anchor_y(motion: str, step: int) -> int:
    foot_y = int(FOOT[1])
    if motion == "guard":
        return foot_y - 48
    if motion == "slash" and step <= 1:
        return foot_y - 58
    if motion == "slash":
        return foot_y - 44
    if motion == "parry":
        return foot_y - 52
    if motion in {"idle", "look", "walk", "talk", "react", "use", "reach", "hit"}:
        return foot_y - 34
    if motion == "dodge":
        return foot_y - 36
    return foot_y - 42


def sculpt_peachwood_sword(frame: np.ndarray, source: str, step: int) -> np.ndarray:
    """Mahogany blade grown from the body, one pixel at a time.

    Idle and walk hold it angled down beside the leg. The guard rises to about
    35 degrees. The slash contact frames reach at least 42px past the foot.
    """
    motion = source or "idle"
    anchor = _body_front_at(frame, _sword_anchor_y(motion, step))
    if anchor is None:
        wrist = _wrist_edge(frame)
        if wrist is None:
            return frame.copy()
        anchor = wrist
    hx, hy = anchor
    run, rise = _sword_delta(motion, step)
    tip_x = int(np.clip(hx + run, 1, frame.shape[1] - 2))
    tip_y = int(np.clip(hy + rise, 1, frame.shape[0] - 2))
    mahog_hi = (182, 84, 52)
    mahog = (138, 56, 36)
    brass = (238, 202, 106)
    cinnabar = (216, 46, 52)
    gold = (250, 224, 96)
    out = frame.copy()
    blade = _arc(hx, hy, tip_x, tip_y, 0)
    _paint_chain(out, blade, [mahog, mahog_hi, brass])
    for x, y in blade:
        _put_px(out, x, y + 1, mahog)
    # Red silk tassel at the hand, touching the grip.
    for extra in range(1, 4):
        _put_px(out, hx, hy + extra, cinnabar)
        _put_px(out, hx - 1, hy + extra, (146, 26, 32))
    if motion == "slash" and step in (2, 3, 4):
        trail = []
        for x, y in blade[2:]:
            trail.append((x, y - 1))
        for index, (x, y) in enumerate(trail):
            _put_px(out, x, y, gold if index % 2 == 0 else cinnabar)
        _extend_reach(out, 42, brass)
    try:
        cleaned = _clean_detached_fragments(out)
    except BoardError:
        return frame.copy()
    return cleaned


def _finish(
    frames: list[np.ndarray],
    gaps: list[list[tuple[int, int, int]]],
    palette: Palette,
    *,
    sculpt_prop: str = "",
    source: str = "",
    action: str = "",
) -> list[np.ndarray]:
    finished = []
    motion = _motion_for(action, source)
    for index, (frame, row_gaps) in enumerate(zip(frames, gaps)):
        snapped = _snap(frame, palette)
        snapped = reopen_gaps(snapped, row_gaps)
        planted, delta = plant_feet(snapped)
        if delta:
            planted = reopen_gaps(planted, [(y + delta, x0, x1) for y, x0, x1 in row_gaps])
        # Stand the body up first. Crouch, dodge, and die are applied after this,
        # and are not stretched back to 75px.
        if _opaque_height(planted) >= 60 and motion not in {"stoop", "sit"}:
            planted, _info = normalize_cell(
                planted, cell=CELL, foot=FOOT, target_h=BODY_H, outline_rgb=OUTLINE,
            )
        standing = planted
        try:
            planted = _perform(standing, motion, index, len(frames))
            planted, _shift = plant_feet(planted)
            if sculpt_prop == "peachwood_sword":
                planted = sculpt_peachwood_sword(planted, motion, index)
            if sculpt_prop == "yao_claw":
                planted = sculpt_yao_claw(planted, motion, index)
            planted, _shift = plant_feet(planted)
            planted = _join_body(planted)
            planted = _clean_detached_fragments(planted)
        except BoardError as exc:
            print(f"banana pose {action or motion} frame {index} kept standing: {exc}", flush=True)
            planted = standing
            try:
                if sculpt_prop == "peachwood_sword":
                    planted = sculpt_peachwood_sword(planted, "idle", index)
                elif sculpt_prop == "yao_claw":
                    planted = sculpt_yao_claw(planted, "idle", index)
                planted, _shift = plant_feet(planted)
                planted = _clean_detached_fragments(planted)
            except BoardError:
                planted = standing
        solid = planted[..., 3] == 255
        planted[~solid, :3] = 0
        planted[..., 3] = np.where(solid, 255, 0)
        finished.append(planted)
    return finished


def _sheet(rows: list[list[np.ndarray]]) -> Image.Image:
    width = CELL[0] * max(len(row) for row in rows)
    image = Image.new("RGBA", (width, CELL[1] * len(rows)), (0, 0, 0, 0))
    for r, row in enumerate(rows):
        for c, frame in enumerate(row):
            image.paste(Image.fromarray(frame, "RGBA"), (c * CELL[0], r * CELL[1]))
    return image


def _action_doc(spec: dict, frames: list[np.ndarray], *, reach_frame: np.ndarray | None) -> dict:
    count = len(frames)
    hands, offhands = [], []
    for frame in frames:
        hand = _leading_hand(frame)
        hands.append(hand)
        offhands.append(_offhand_of(frame, hand))
    view = {"row": 0, "hand": hands, "offhand": offhands}
    entry = {
        "frames": count,
        "fps": spec["fps"],
        "loop": spec["loop"],
        "directions": {"front": view, "side": json.loads(json.dumps(view)), "back": json.loads(json.dumps(view))},
        "grounded_frames": list(range(count)),
    }
    if spec.get("stride"):
        entry["stride_px"] = _stride(frames[0])
    if "end_shift" in spec:
        entry["end_shift_px"] = int(spec["end_shift"])
    if "contact" in spec:
        contact = min(int(spec["contact"]), count - 1)
        entry["contact"] = contact
        entry["reach_px"] = _reach(reach_frame if reach_frame is not None else frames[contact])
    return entry


def _validate_board(poses: list[Image.Image], kind: str) -> None:
    if len(poses) != 8:
        raise BoardError(f"{kind} board has {len(poses)} poses")
    for index, pose in enumerate(poses):
        if min(pose.size) < 8:
            raise BoardError(f"{kind} cell {index} is empty")
        if kind == "combat" and index == 7:
            continue
        limit = SIDE_RATIO
        # A side-view stride or a deep bow is wider than a standing profile, and is not a horse stance.
        if kind == "unarmed" and index <= 3:
            limit = 1.45
        # A low gesture or a turned head can push a true side profile just past 0.78.
        if kind == "unarmed" and index in (4, 5, 6):
            limit = 0.95
        if kind == "unarmed" and index == 7:
            limit = 1.25
        # A full side-view slash is wide because of the blade, not because the body turned front.
        if kind == "combat" and index == 2:
            limit = 1.9
        if kind == "combat" and index == 3:
            limit = 2.4
        aspect = figure_aspect(pose)
        if aspect > limit:
            raise BoardError(f"{kind} cell {index} is front-facing (width/height {aspect:.2f})")


def _soften_words(text: str) -> str:
    """Swap graphic words for a clean martial-arts retry after a safety block."""
    swaps = (
        ("blood", "pigment"),
        ("gore", "motion"),
        ("gory", "dynamic"),
        ("killing", "finishing"),
        ("kill", "finish"),
        ("corpse", "figure"),
        ("wound", "impact"),
        ("ripping", "sweeping"),
        ("rending", "sweeping"),
        ("horror", "costume"),
        ("monster", "figure"),
        ("eerie", "stylized"),
        ("uncanny", "stylized"),
        ("flesh", "form"),
        ("violent", "athletic"),
        ("crimson", "red"),
        ("talons", "fingers"),
        ("talon", "finger"),
        ("claws", "hands"),
        ("claw", "hand"),
        ("bone", "pale"),
    )
    cleaned = text
    for src, dst in swaps:
        cleaned = cleaned.replace(src, dst).replace(src.title(), dst.title()).replace(src.upper(), dst.upper())
    return cleaned


def _strict(prompt: str, strict: bool) -> str:
    if not strict:
        return prompt
    return (
        "STRICTER SIDE PROFILE. Orthographic 90-degree side view facing right only. "
        "NOT a front view. NOT a three-quarter view. NOT a horse stance. NOT a squat facing the camera. "
        "Feet one in front of the other. Only one eye visible.\n" + prompt
    )


def _style() -> str:
    return (
        "Crisp cel-shaded game sprite, flat colors, bold dark outline, no gradients, no blur, "
        "no texture noise, natural adult proportions, not chibi. "
        "Background is completely flat pure magenta #FF00FF. No floor, no shadow, no scenery, "
        "no text, no labels, no numbers, no watermark, no border, no frame, no grid lines."
    )


def _view() -> str:
    return (
        "VIEW: strict orthographic 90-degree side profile facing RIGHT. The nose points to the right edge. "
        "Only one eye and one side of the torso are visible. Feet stand one ahead of the other along the "
        "horizontal axis, never spread toward the camera. Forbidden: front view, horse stance, ma bu, "
        "squat facing the viewer, both shoulders square to the camera."
    )


NATURAL_CLAW = (
    "long curved pale bone talons with crimson tips growing DIRECTLY and SEAMLESSLY "
    "out of his fingertips and wrists as one connected body with the hand, "
    "side profile facing right, never floating or detached, zero gaps, zero separate fragments. "
    "At rest the long arms hang down beside the thighs and the three talons point downward "
    "toward the ground, never sticking straight out from the waist. "
    "The talons rise and swing forward only in a crouch, a slash, or a parry"
)


def _natural_ids(casting: dict) -> list[str]:
    """Prop ids that are part of the body: explicit natural weapons, and yao claws."""
    found: list[str] = []

    def add(value) -> None:
        if isinstance(value, str) and value.strip() and value.strip() not in found:
            found.append(value.strip())
        elif isinstance(value, (list, tuple)):
            for item in value:
                add(item)

    add(casting.get("natural_weapons"))
    for loadout in _loadouts_of(casting):
        prop = str(loadout.get("prop") or "")
        if loadout.get("natural") or prop == "yao_claw":
            add(prop)
    return found


def _natural_clause(prop_ids: list[str]) -> str:
    if "yao_claw" not in prop_ids:
        return ""
    return f"NATURAL WEAPON: {NATURAL_CLAW}."


def reference_prompt(appearance: str, *, strict: bool = False, natural: str = "") -> str:
    text = (
        f"REFERENCE PORTRAIT. One full-body standing person, centered, head to shoes, about 70% of the image height.\n"
        f"SUBJECT: {appearance}\n{_view()}\nRelaxed arms at the sides.\n"
        + (natural + "\n" if natural else "")
        + _style()
    )
    return _strict(text, strict)


def sheet_prompt(kind: str, appearance: str, weapon: str, *, strict: bool = False, natural: str = "", soften: bool = False) -> str:
    if kind == "unarmed":
        cells = [
            "1 walk contact, right leg forward and left leg back, arms hanging down",
            "2 walk down, both legs under the body, arms hanging down",
            "3 walk passing, legs crossing, arms hanging down",
            "4 walk high point, left leg forward and right leg back, arms hanging down",
            "5 relaxed idle, breathing, arms hanging down at the sides",
            "6 alert look, head slightly raised, arms hanging down",
            "7 speaking, right hand gesturing a little, elbow still low",
            "8 stooping, knees bent, right hand reaching down and forward",
        ]
        title = "UNARMED SPRITE SHEET"
        if natural:
            extra = (
                "No held object. Natural claws grow DIRECTLY and SEAMLESSLY out of the fingers "
                "and wrists and stay one connected body in every cell. The arms hang down and "
                "the talons point downward toward the ground in every cell. Zero floating claws, "
                "zero detached fragments, zero gaps between bone and skin, zero horizontal claws at the waist."
            )
        else:
            extra = "No weapon, no claws, no held object."
    else:
        if soften:
            cells = [
                "1 athletic guard, knees bent, torso leaning forward, weapon angled up",
                "2 moving from a standing rest into that bent-knee guard",
                "3 windup, weapon raised overhead, body leaning back",
                "4 deep forward lunge, weapon sweeping far ahead",
                "5 bent-knee block, weapon held diagonally upright across the chest",
                "6 backward dodge, knees deeply bent, torso leaning back",
                "7 leaning back off balance",
                "8 figure lying flat, head to the left and feet to the right",
            ]
            title = "MARTIAL ARTS ACTION POSE SHEET, clean pixel art game character"
            extra = (
                f"HELD ITEM, same design in every standing cell: {weapon}. "
                "Athletic game poses only. No injury, no blood, no gore."
            )
        else:
            cells = [
                "1 deep bent-knee guard, torso leaning forward, weapon angled forward-up",
                "2 snapping from a slouch into that hunched guard, weapon rising",
                "3 slash windup, weapon raised high overhead, body leaning back",
                "4 deep lunging forward cut, torso diving ahead, weapon sweeping far to the right",
                "5 bent-knee parry, weapon held diagonally upright across the chest and head",
                "6 urgent backward dodge, knees deeply bent, torso leaning back",
                "7 recoiling backward",
                "8 collapsed flat on the ground, head to the left and feet to the right",
            ]
            title = "COMBAT SPRITE SHEET"
            extra = f"WEAPON, identical in every standing cell: {weapon}"
        if natural and not soften:
            extra += (
                " The weapon is part of the hand. Even in the collapsed cell the claws stay "
                "attached to the fingers. One connected silhouette per cell. No floating claw, "
                "no detached chest bar, no gap between bone and skin. "
                "In the guard the talons angle forward and down. In the lunge they reach far ahead. "
                "In the block they cross high in front of the chest."
            )
    subject = _soften_words(appearance) if soften else appearance
    held = _soften_words(extra) if soften else extra
    natural_line = "" if soften else (natural + "\n" if natural else "")
    text = (
        f"{title}. Draw exactly 4 columns and 2 rows, read left to right, top to bottom. "
        f"Eight full-body views of the SAME person, same outfit, same height, evenly spaced, not touching, "
        f"generous magenta gaps, each figure fully inside its cell.\n"
        f"SUBJECT: {subject}\n{held}\n{_view()}\n"
        + natural_line
        + " ".join(cells) + "\n" + _style()
    )
    return _strict(text, strict)


def grip_prompt(
    kind: str,
    appearance: str,
    marker_name: str,
    *,
    strict: bool = False,
    natural: str = "",
    marker_hex: str = "",
) -> str:
    """Side-view pose board. Every cell holds one small marker cube so the fist can be measured."""
    swatch = f" ({marker_hex})" if marker_hex else ""
    cube = (
        f"small solid {marker_name} cube{swatch}, flat and unshaded, clearly visible, "
        "not blending into the clothes or the skin"
    )
    if kind == "grip_forward":
        hold = (
            "ARM POSE, identical in all eight cells, strict right-facing side view. "
            "Right upper arm hangs down from the shoulder. "
            "The elbow is a sharp corner bent beside the hip and the lower ribs. "
            "The closed fist sits at WAIST / LOWER-RIB height, beside the belt, NOT up by the face and NOT at the chin. "
            "The forearm points slightly forward from that low elbow. "
            "There is empty background between the apron and the fist. "
            "Shoulder, elbow, and wrist are NOT one straight horizontal line. "
            f"The right hand is a closed ball of a fist. Fingers curl over the top and around ONE {cube}. "
            "The cube is buried in the fist, only a small face showing between the knuckles, out in the air to the right of the waist. "
            "The other hand stays empty at the side. "
            "FORBIDDEN: fist in front of the face, phone-at-the-eyes pose, zombie-straight arm, locked elbow, open hand, flat palm facing up, cube balanced on a palm like a tray, a second cube, a front view."
        )
        cells = [
            "1 idle, elbow bent at the hip, closed fist at waist height on the cube",
            "2 idle breathe, same low bent elbow and closed fist at the waist",
            "3 walk contact, same waist-height bent elbow and closed fist",
            "4 walk passing, same waist-height bent elbow and closed fist",
            "5 talking, fist stays at the waist, not up by the face",
            "6 looking ahead, fist stays at the waist",
            "7 using the cube, elbow stays bent at the hip, fist stays at waist height",
            "8 walk high point, same waist-height bent elbow and closed fist",
        ]
        title = "FORWARD GRIP SPRITE SHEET"
    else:
        hold = (
            "ARM POSE, identical in all eight cells. The right elbow is tucked against the ribcage. "
            "The upper arm hangs down. The forearm angles up only a little so the closed fist sits "
            "just above the waist, at the lower chest, as if looking down at a phone. "
            "The fist is NOT up in front of the eyes. "
            f"The hand is a closed ball of a fist. Fingers curl over the top and around a {cube}. "
            "The cube is buried in the fist, only a small face showing between the knuckles. "
            "FORBIDDEN: fist at the eyes, straight horizontal arm, outstretched arm, open hand, flat palm facing up, cube balanced on a palm like a tray."
        )
        cells = [
            "1 idle, elbow tucked at the ribs, closed fist just above the waist around the cube",
            "2 idle breathe, same tucked elbow and closed fist",
            "3 walk contact, same tucked elbow and closed fist",
            "4 walk passing, same tucked elbow and closed fist",
            "5 talking, looking slightly down toward the fist, elbow stays tucked",
            "6 looking ahead, same tucked elbow and closed fist",
            "7 using the cube, elbow stays tucked, fist stays closed",
            "8 walk high point, same tucked elbow and closed fist",
        ]
        title = "CHEST GRIP SPRITE SHEET"
    # A strict retry drops the claw sentence so a missed cube is not hidden by bone.
    natural_line = ""
    if natural and not strict:
        natural_line = (
            natural + " The marker cube is not a claw and is not bone. It stays a separate solid cube "
            "gripped in the fist while any claws remain attached to the fingers.\n"
        )
    text = (
        f"{hold}\n"
        f"{title}. Draw exactly 4 columns and 2 rows, read left to right, top to bottom. "
        f"Eight full-body views of the SAME person, same outfit, same height, evenly spaced, not touching, "
        f"generous magenta gaps, each figure fully inside its cell. Copy the arm pose above into every cell.\n"
        f"SUBJECT: {appearance}\n"
        "The cube is a grip marker, not a weapon, and the fist clenches around its center in every cell. "
        "Fingers wrap the cube. Never an open palm and never a tray.\n"
        f"{_view()}\n"
        + natural_line
        + " ".join(cells) + "\n" + _style()
    )
    if strict:
        text = (
            f"MANDATORY MARKER: every one of the eight cells shows one flat unshaded {marker_name} cube{swatch} "
            "in the fist, large enough to see, not a weapon and not a claw.\n" + text
        )
    return _strict(text, strict)


def weapon_prompt(appearance: str, prop: str, weapon: str, *, strict: bool = False) -> str:
    if prop == "yao_claw":
        detail = (
            f"{NATURAL_CLAW}. Exactly three talons on the right hand. They are part of the fingers and the wrist, "
            "one connected body, not a club, stick, or a weapon gripped in the fist. "
            "FORBIDDEN: wooden club, baton, stick, staff, baseball bat, pole, a floating claw, a detached blade."
        )
    else:
        detail = (
            f"He holds {weapon} in the right hand. The blade angles downward and forward beside his leg, "
            "not a stiff horizontal stick poking out of the stomach. "
            "Warm reddish mahogany, carved, with a red silk tassel at the pommel. "
            "It is a sword, not a stick, club, or baton."
        )
    text = (
        f"WEAPON REFERENCE. Edit the reference person. Keep the same outfit, age, and strict right-facing side profile. "
        f"Full body, head to shoes, flat magenta background.\nSUBJECT: {appearance}\n{detail}\n{_view()}\n{_style()}"
    )
    if strict and prop == "yao_claw":
        text = "THREE SEPARATED TALONS, NOT A CLUB. " + text
    return _strict(text, strict)


def generate_png(
    prompt: str,
    out: Path,
    *,
    references: list | None = None,
    model: str,
    aspect_ratio: str,
    seed: int | None,
    tag: str,
    meter: CallMeter,
) -> Path:
    """One Nano Banana image. Tests replace this. The API key is never printed."""
    out.parent.mkdir(parents=True, exist_ok=True)
    saved = None
    for attempt in range(3):
        try:
            if references:
                saved = gemini_client.gemini_edit(
                    prompt, references, model=model, aspect_ratio=aspect_ratio, seed=seed, out=out, tag=tag,
                )
            else:
                saved = gemini_client.gemini_t2i(
                    prompt, model=model, aspect_ratio=aspect_ratio, seed=seed, out=out, tag=tag,
                )
            break
        except gemini_client.GeminiClientError as exc:
            billing = "billing" in str(exc).lower() or "paid billing" in str(exc).lower()
            if billing or exc.status_code not in (403, 429) or attempt == 2:
                raise
            time.sleep(12 * (attempt + 1))
    meter.add(cached=bool(gemini_client.read_sidecar(saved).get("cached")))
    return saved


def _is_billing_block(exc: BaseException) -> bool:
    """True when Gemini refused the call and a saved board should be reused.

    Billing errors and any HTTP 403 take this path. The exception text is not
    logged, so a key inside a provider message cannot leak.
    """
    text = str(exc).lower()
    status = getattr(exc, "status_code", None)
    return status == 403 or "billing" in text or "paid billing" in text or "http 403" in text


def _attempt_or_saved(prompt_of, validate, dest: Path, *, references, model, aspect, seed, tag, meter) -> tuple[Path, object]:
    """Generate a board. On a billing 403, reuse the last accepted file so poses can still rebuild."""
    try:
        return _attempt(
            prompt_of, validate, dest, references=references, model=model, aspect=aspect,
            seed=seed, tag=tag, meter=meter,
        )
    except gemini_client.GeminiClientError as exc:
        if not _is_billing_block(exc):
            raise
        last = "no saved board"
        for path in (dest, dest.with_name(f"{dest.stem}-1{dest.suffix}")):
            if not path.is_file():
                continue
            try:
                value = validate(path)
            except BoardError as board_exc:
                last = str(board_exc)
                continue
            print(f"banana {tag} billing block; reusing saved {path.name}", flush=True)
            if path != dest:
                dest.write_bytes(path.read_bytes())
            return dest, value
        raise BoardError(f"{tag} billing block and no saved board ({last})") from exc


def _attempt(prompt_of, validate, dest: Path, *, references, model, aspect, seed, tag, meter) -> tuple[Path, object]:
    last = "no attempt"
    for attempt in (1, 2):
        prompt = prompt_of(strict=attempt == 2)
        path = dest.with_name(f"{dest.stem}-{attempt}{dest.suffix}")
        generate_png(
            prompt, path, references=references, model=model, aspect_ratio=aspect,
            seed=seed, tag=f"{tag}-{attempt}", meter=meter,
        )
        try:
            value = validate(path)
        except BoardError as exc:
            last = str(exc)
            print(f"banana {tag} attempt {attempt} rejected: {exc}", flush=True)
            continue
        path.replace(dest)
        return dest, value
    raise BoardError(f"{tag} failed after one retry: {last}")


def _load_combat_board(char_id, appearance, weapon, clause, cache, weapon_path, weapon_image, *, model, seed, meter):
    """Combat board, then a clean martial-arts retry on a safety block, then dynamic poses.

    A failed board never becomes eight copies of the standing idle.
    """
    def _run(*, soften: bool):
        return _attempt(
            lambda strict: sheet_prompt(
                "combat", appearance, weapon, strict=strict, natural=clause, soften=soften,
            ),
            lambda path: _board_ok(path, "combat"),
            cache / "board_combat.png",
            references=[weapon_path], model=model, aspect="16:9", seed=seed + 2, tag=f"{char_id}-combat", meter=meter,
        )

    try:
        _combat_path, combat = _run(soften=False)
        return combat
    except gemini_client.GeminiClientError as exc:
        if getattr(exc, "status_code", None) == 403:
            print(
                f"banana {char_id} combat board safety block; retrying as a clean martial-arts pose sheet",
                flush=True,
            )
            try:
                _combat_path, combat = _run(soften=True)
                return combat
            except (BoardError, gemini_client.GeminiClientError) as retry_exc:
                print(f"banana {char_id} softened combat board unavailable: {retry_exc}", flush=True)
        else:
            print(f"banana {char_id} combat board unavailable: {exc}", flush=True)
    except BoardError as exc:
        print(f"banana {char_id} combat board rejected: {exc}", flush=True)
    print(f"banana {char_id} using dynamic combat poses from the weapon reference", flush=True)
    return combat_from_reference(weapon_image)


def _reference_ok(path: Path, *, claws: bool) -> Image.Image:
    rgb = _rgb_of(path)
    mask, clean = key_rgb(rgb)
    ys, xs = np.nonzero(mask)
    if len(xs) < 80:
        raise BoardError("reference has no figure")
    image = _rgba_crop(clean, mask, int(xs.min()), int(ys.min()), int(xs.max() - xs.min()) + 1, int(ys.max() - ys.min()) + 1)
    aspect = figure_aspect(image)
    if aspect > SIDE_RATIO:
        raise BoardError(f"reference is front-facing (width/height {aspect:.2f})")
    if claws and not claw_tips_separated(image):
        raise BoardError("claws are one solid mass, not separated talons")
    return image


def _board_ok(path: Path, kind: str) -> list[Image.Image]:
    poses = split_pose_board(path)
    _validate_board(poses, kind)
    return poses


def _meta_of(casting: dict) -> dict:
    meta = dict(casting.get("meta") or {})
    meta.setdefault("name", casting.get("name") or casting["char_id"])
    meta.setdefault("title", casting.get("title") or meta["name"])
    meta.setdefault("art_family", "pixel_v3")
    meta.setdefault("era", casting.get("era") or "modern")
    meta.setdefault("world", casting.get("world") or "urban")
    meta.setdefault("tags", list(casting.get("tags") or []))
    persona = dict(meta.get("persona") or {})
    persona.setdefault("age", str(casting.get("age") or "adult"))
    persona.setdefault("gender", casting.get("gender") or "m")
    persona.setdefault("build", casting.get("build") or "average")
    meta["persona"] = persona
    return meta


def _loadouts_of(casting: dict) -> list[dict]:
    if casting.get("loadouts"):
        return [dict(item) for item in casting["loadouts"]]
    if casting.get("weapon"):
        return [{"prop": str(casting["weapon"]), "weapon": str(casting.get("weapon_prompt") or casting["weapon"])}]
    return []


def _price(model: str) -> float:
    return float(IMAGE_PRICE_USD.get(model, DEFAULT_PRICE))


CARDINAL_SIZE = (768, 1024)
_FRONT_PROMPT = (
    "Keep the exact same character, exact same 16-bit pixel art style, exact same palette, face, hair, "
    "and outfit from the reference image. Rotate the character to a direct straight-on FRONT VIEW facing "
    "directly toward the camera. Full body head to shoes, standing upright in a relaxed neutral pose, "
    "arms hanging naturally at sides, feet slightly apart, crisp dark pixel outline, flat solid pure "
    "magenta #FF00FF background, no shadow, no text, no props."
)
_BACK_PROMPT = (
    "Keep the exact same character, exact same 16-bit pixel art style, exact same palette, hair, and "
    "outfit from the reference image. Rotate the character to a direct straight-on BACK VIEW facing "
    "directly away from the camera, showing the back of the head, hair, shoulders, coat/hoodie back, "
    "pants, and boots. Full body head to shoes, standing upright in a relaxed neutral pose, arms hanging "
    "naturally at sides, crisp dark pixel outline, flat solid pure magenta #FF00FF background, no shadow, "
    "no text, no props."
)
_WALK_BOB = (0, 1, 1, 0, 0, 1, 1, 0)
_LEFT_LIFT = (0, 2, 3, 0, 0, 0, 0, 0)
_RIGHT_LIFT = (0, 0, 0, 0, 0, 2, 3, 0)
_VIEW_PHRASES = (
    "uncanny hunched side-profile posture",
    "hunched side-profile posture",
    "side profile facing right",
    "side-profile posture",
    "side profile",
    "side-profile",
    "facing right",
)


def _rgb_for_cutout(source) -> np.ndarray:
    """RGB with transparency flattened onto pure magenta, matching the side-profile key."""
    if isinstance(source, (str, Path)):
        return _rgb_of(Path(source))
    if isinstance(source, Image.Image):
        rgba = source.convert("RGBA")
        base = Image.new("RGB", rgba.size, MAGENTA)
        base.paste(rgba, mask=rgba.getchannel("A"))
        return np.asarray(base, dtype=np.uint8)
    arr = np.asarray(source)
    if arr.ndim != 3 or arr.shape[2] < 3:
        raise BoardError("cutout expected an image")
    if arr.shape[2] == 3:
        return np.array(arr[..., :3], dtype=np.uint8, copy=True)
    rgb = np.array(arr[..., :3], dtype=np.uint8, copy=True)
    rgb[arr[..., 3] < 128] = MAGENTA
    return rgb


def cutout(source) -> Image.Image:
    """Key the magenta backdrop and return one cropped RGBA figure.

    Same chroma key as the side-profile reference (``key_rgb`` plus a tight crop).
    Nearby pieces such as hair stay; a distant shadow does not.
    """
    rgb = _rgb_for_cutout(source)
    mask, clean = key_rgb(rgb)
    count, labels, stats, _centroids = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    if count > 2:
        main = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        mx, my, mw, mh = (int(stats[main, cv2.CC_STAT_LEFT]), int(stats[main, cv2.CC_STAT_TOP]),
                          int(stats[main, cv2.CC_STAT_WIDTH]), int(stats[main, cv2.CC_STAT_HEIGHT]))
        keep = np.zeros(count, dtype=bool)
        keep[main] = True
        pad = 12
        for idx in range(1, count):
            if idx == main or int(stats[idx, cv2.CC_STAT_AREA]) < 24:
                continue
            x = int(stats[idx, cv2.CC_STAT_LEFT])
            y = int(stats[idx, cv2.CC_STAT_TOP])
            w = int(stats[idx, cv2.CC_STAT_WIDTH])
            h = int(stats[idx, cv2.CC_STAT_HEIGHT])
            separated = x > mx + mw + pad or mx > x + w + pad or y > my + mh + pad or my > y + h + pad
            if not separated:
                keep[idx] = True
        mask = keep[labels]
    ys, xs = np.nonzero(mask)
    if len(xs) < 40:
        raise BoardError("cutout has no figure")
    return _rgba_crop(
        clean, mask,
        int(xs.min()), int(ys.min()),
        int(xs.max() - xs.min()) + 1, int(ys.max() - ys.min()) + 1,
    )


def _magenta_data_uri(path: Path) -> str:
    """``reference.png`` flattened onto ``#FF00FF`` as a PNG data URI. The URI is never logged."""
    rgba = Image.open(path).convert("RGBA")
    canvas = Image.new("RGB", rgba.size, MAGENTA)
    canvas.paste(rgba, mask=rgba.getchannel("A"))
    buffer = io.BytesIO()
    canvas.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return "data:image/png;base64," + encoded


def _sanitized_appearance(casting: dict | None) -> str:
    text = " ".join(str((casting or {}).get("appearance") or "").split())
    for phrase in _VIEW_PHRASES:
        text = text.replace(phrase, " ")
    return " ".join(text.split()).strip(" ,.;")


def _hairpin_back(casting: dict | None) -> bool:
    casting = casting or {}
    meta = casting.get("meta") if isinstance(casting.get("meta"), dict) else {}
    blob = " ".join([
        str(casting.get("char_id") or ""),
        str(casting.get("appearance") or ""),
        str(meta.get("name") or ""),
        str(meta.get("title") or ""),
        " ".join(str(tag) for tag in (meta.get("tags") or [])),
    ]).lower()
    return any(token in blob for token in ("hairpin", "daoist", "tao_xuanqing", "tao xuanqing", "道", "簪"))


def _cardinal_suffix(casting: dict | None, view: str) -> str:
    """Character-specific appearance appended after the shared turnaround prompt."""
    casting = casting or {}
    bits: list[str] = []
    appearance = _sanitized_appearance(casting)
    if appearance:
        bits.append(appearance)
    natural = set(_natural_ids(casting))
    if "yao_claw" in natural and view == "front":
        bits.append(
            "completely smooth blank pale faceless head with zero eyes or facial features, "
            "pale bony red-tipped claws hanging straight down at sides"
        )
    if view == "back" and _hairpin_back(casting):
        bits.append("small wooden hairpin at the back of the hair")
    if "yao_claw" in natural and view == "back":
        bits.append("long pale red-tipped claws hanging straight down at sides")
    unique: list[str] = []
    for bit in bits:
        if bit and bit not in unique:
            unique.append(bit)
    return " ".join(unique)


def _cardinal_prompt(view: str, casting: dict | None) -> str:
    base = _FRONT_PROMPT if view == "front" else _BACK_PROMPT
    extra = _cardinal_suffix(casting, view)
    if not extra:
        return base
    return base + " " + extra


def _casting_for_folder(folder: Path, casting: dict | None) -> dict:
    if casting:
        return casting
    factory = CASTINGS.get(folder.name)
    if factory is not None:
        return factory()
    appearance = ""
    natural: list[str] = []
    seed = 7000
    document_path = folder / "character.json"
    if document_path.is_file():
        try:
            document = json.loads(document_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            document = {}
        if isinstance(document, dict):
            natural = [str(item) for item in (document.get("natural_weapons") or [])]
    source_path = folder / "source.json"
    if source_path.is_file():
        try:
            source = json.loads(source_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            source = {}
        if isinstance(source, dict):
            appearance = str(source.get("prompt") or "")
            try:
                seed = int(source.get("seed") or seed)
            except (TypeError, ValueError):
                seed = 7000
    return {
        "char_id": folder.name,
        "appearance": appearance,
        "natural_weapons": natural,
        "seed": seed,
    }


def _cardinal_reference_valid(path: Path) -> bool:
    """True when a cached turnaround still keys into one standing full-body figure."""
    if not path.is_file() or path.stat().st_size < 4096:
        return False
    try:
        rgb = _rgb_of(path)
    except Exception:
        return False
    edge = np.concatenate([
        rgb[:4].reshape(-1, 3),
        rgb[-4:].reshape(-1, 3),
        rgb[:, :4].reshape(-1, 3),
        rgb[:, -4:].reshape(-1, 3),
    ])
    if float(edge.astype(np.float32).std(axis=0).max()) > 36.0:
        return False
    try:
        figure = cutout(path)
    except BoardError:
        return False
    if figure.height < 200 or figure.height < figure.width * 1.15:
        return False
    if figure.height < rgb.shape[0] * 0.42:
        return False
    return True


def generate_cardinal_references(
    folder: Path,
    casting: dict | None = None,
    *,
    force: bool = False,
    seed: int | None = None,
) -> dict[str, Path]:
    """Image-to-image front and back turnarounds anchored on ``reference.png``.

    Writes ``reference_front.png`` and ``reference_back.png`` beside the reference.
    A valid cached file skips the edit unless ``force`` is set.
    """
    folder = Path(folder)
    reference = folder / "reference.png"
    if not reference.is_file():
        raise BoardError(f"{folder.name} is missing reference.png")
    casting = _casting_for_folder(folder, casting)
    base_seed = int(casting.get("seed") if seed is None else seed)
    uri = None
    written: dict[str, Path] = {}
    for index, view in enumerate(("front", "back")):
        dest = folder / f"reference_{view}.png"
        if not force and _cardinal_reference_valid(dest):
            print(f"cardinal {folder.name} {view} cached", flush=True)
            written[view] = dest
            continue
        if uri is None:
            uri = _magenta_data_uri(reference)
        prompt = _cardinal_prompt(view, casting)
        saved = False
        last = "no figure"
        for attempt in range(2):
            print(
                f"cardinal {folder.name} {view} klein_edit {CARDINAL_SIZE[0]}x{CARDINAL_SIZE[1]}",
                flush=True,
            )
            try:
                fal_client.klein_edit(
                    prompt,
                    [uri],
                    size=CARDINAL_SIZE,
                    seed=base_seed + index * 20 + attempt,
                    out=dest,
                    tag=f"{folder.name}-cardinal-{view}",
                )
            except Exception as exc:
                status = getattr(exc, "status_code", None)
                detail = f" HTTP {status}" if status else ""
                print(
                    f"cardinal {folder.name} {view} attempt {attempt + 1} failed: {type(exc).__name__}{detail}",
                    flush=True,
                )
                last = type(exc).__name__
                continue
            if _cardinal_reference_valid(dest):
                saved = True
                break
            last = "cutout rejected the image"
            print(f"cardinal {folder.name} {view} attempt {attempt + 1} rejected", flush=True)
        if not saved:
            raise BoardError(f"{folder.name} {view} turnaround failed ({last})")
        written[view] = dest
    return written


def _keep_largest(frame: np.ndarray) -> np.ndarray:
    mask = frame[..., 3] == 255
    if not mask.any():
        return frame
    count, labels, stats, _centroids = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    if count <= 2:
        return frame
    main = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    out = frame.copy()
    out[(labels != 0) & (labels != main)] = 0
    return out


def _seal_frame(frame: np.ndarray, foot_y: int) -> np.ndarray:
    """Plant, bridge, and keep one outlined component."""
    planted, _delta = plant_feet(frame, foot_y)
    planted = _join_body(planted, max_gap=6)
    try:
        planted = _clean_detached_fragments(planted)
    except BoardError:
        planted = _keep_largest(_join_body(planted, max_gap=12))
    planted = _keep_largest(planted)
    planted, _delta = plant_feet(planted, foot_y)
    _ink_outline(planted)
    solid = planted[..., 3] == 255
    planted[~solid, :3] = 0
    planted[..., 3] = np.where(solid, 255, 0)
    return planted


def _ink_outline(frame: np.ndarray) -> None:
    mask = frame[..., 3] == 255
    if not mask.any():
        return
    padded = np.pad(mask, 1, constant_values=False)
    edge = mask & ~(
        padded[0:-2, 1:-1] & padded[2:, 1:-1] & padded[1:-1, 0:-2] & padded[1:-1, 2:]
    )
    frame[edge, 0] = OUTLINE[0]
    frame[edge, 1] = OUTLINE[1]
    frame[edge, 2] = OUTLINE[2]


def _cardinal_base(path: Path, palette: Palette) -> np.ndarray:
    """Cut out one AI turnaround and plant it on the same cell as the side profile."""
    keyed = cutout(path)
    rgba = np.asarray(keyed.convert("RGBA"), dtype=np.uint8)
    cell = (int(CELL[0]), int(CELL[1]))
    foot = (int(FOOT[0]), int(FOOT[1]))
    planted, _info = normalize_cell(rgba, cell=cell, foot=foot, target_h=BODY_H, outline_rgb=OUTLINE)
    if palette is not None:
        planted, _info = normalize_cell(
            _snap(planted, palette), cell=cell, foot=foot, target_h=BODY_H, outline_rgb=OUTLINE,
        )
    planted = _seal_frame(planted, foot[1])
    height = _opaque_height(planted)
    print(f"cardinal {Path(path).name} body {height}px", flush=True)
    if abs(int(height) - int(BODY_H)) > 2:
        raise BoardError(f"{Path(path).name} body height {height}px outside {BODY_H}±2")
    report = check_body_connectivity(planted, min_fragment_px=4)
    if not report["connected"]:
        raise BoardError(f"{Path(path).name} cardinal base is detached")
    return planted


def _paint_lifted_sole(frame: np.ndarray, lifted: np.ndarray | None) -> None:
    """Darken the sole of a raised foot and leave a 1px contact shadow under it."""
    if lifted is None or not np.any(lifted):
        return
    ys, xs = np.nonzero(lifted)
    bottom = int(ys.max())
    for x in xs[ys == bottom]:
        x = int(x)
        if frame[bottom, x, 3] != 255:
            continue
        rgb = tuple(int(channel) for channel in frame[bottom, x, :3])
        dark = tuple(max(0, channel - 36) for channel in rgb)
        frame[bottom, x, 0] = dark[0]
        frame[bottom, x, 1] = dark[1]
        frame[bottom, x, 2] = dark[2]
        shadow_y = bottom + 1
        if shadow_y < frame.shape[0] and frame[shadow_y, x, 3] == 0:
            shadow = tuple(max(0, channel - 52) for channel in rgb)
            _put_px(frame, x, shadow_y, shadow)


def _shift_masked(base: np.ndarray, mask: np.ndarray, dy: int) -> np.ndarray | None:
    if dy == 0 or not mask.any():
        return None
    piece = np.zeros_like(base)
    piece[mask] = base[mask]
    moved = _shift(piece, 0, dy)
    return moved[..., 3] == 255


def _cardinal_walk_frame(base: np.ndarray, foot_x: int, foot_y: int, left_px: int, right_px: int, bob: int) -> np.ndarray:
    """Lift one foot of the AI turnaround without cutting the body in half.

    Only the shin/foot band moves (``foot_y - 12`` and below). The coat, waist,
    thighs, head, and face stay the original AI pixels. A one-pixel breathe bob
    is applied to the whole figure so the walk never opens a black seam at the hip.
    """
    shin = max(0, int(foot_y) - 12)
    opaque = base[..., 3] == 255
    left = np.zeros(opaque.shape, dtype=bool)
    right = np.zeros(opaque.shape, dtype=bool)
    if shin < opaque.shape[0]:
        left[shin:, :int(foot_x)] = opaque[shin:, :int(foot_x)]
        right[shin:, int(foot_x):] = opaque[shin:, int(foot_x):]

    # Soft whole-body bob first so the silhouette stays continuous.
    out = _breathe(base, max(0, int(bob)), 0)
    if not left_px and not right_px:
        return _seal_frame(out, int(foot_y))

    def lift_foot(mask: np.ndarray, dy: int) -> np.ndarray | None:
        if dy <= 0 or not mask.any():
            return None
        # Erase the planted foot, then paste it higher. Bridge the small gap at the shin.
        out[mask] = 0
        piece = np.zeros_like(base)
        piece[mask] = base[mask]
        moved = _shift(piece, 0, -int(dy))
        solid = moved[..., 3] == 255
        out[solid] = moved[solid]
        # Fill any 1–2px shin gap left by the lift with the nearest opaque coat/pants pixel.
        for y in range(max(0, shin - 2), min(out.shape[0] - 1, shin + 3)):
            for x in range(out.shape[1]):
                if out[y, x, 3] != 0:
                    continue
                above = out[max(0, y - 1), x]
                below = out[min(out.shape[0] - 1, y + 1), x]
                if above[3] == 255 and below[3] == 255:
                    out[y, x] = above
        return solid

    left_solid = lift_foot(left, int(left_px)) if left_px else None
    right_solid = lift_foot(right, int(right_px)) if right_px else None
    if left_px:
        _paint_lifted_sole(out, left_solid)
    if right_px:
        _paint_lifted_sole(out, right_solid)
    return _seal_frame(out, int(foot_y))


def _cardinal_idle_frames(base: np.ndarray, foot_y: int, count: int) -> list[np.ndarray]:
    frames = []
    for index in range(count):
        lift = int(_BREATHE_LIFT[index % len(_BREATHE_LIFT)])
        frames.append(_seal_frame(_breathe(base, lift, 0), foot_y))
    return frames


def _cardinal_walk_frames(base: np.ndarray, foot_x: int, foot_y: int) -> list[np.ndarray]:
    frames = []
    for index in range(8):
        frames.append(_cardinal_walk_frame(
            base, foot_x, foot_y,
            int(_LEFT_LIFT[index]), int(_RIGHT_LIFT[index]), int(_WALK_BOB[index]),
        ))
    return frames


def _animate_cardinal_views(front_base: np.ndarray, back_base: np.ndarray) -> dict[str, list[np.ndarray]]:
    foot_x, foot_y = int(FOOT[0]), int(FOOT[1])
    return {
        "idle_front": _cardinal_idle_frames(front_base, foot_y, 6),
        "idle_back": _cardinal_idle_frames(back_base, foot_y, 6),
        "walk_front": _cardinal_walk_frames(front_base, foot_x, foot_y),
        "walk_back": _cardinal_walk_frames(back_base, foot_x, foot_y),
    }


_CARDINAL_ORDER = ("idle_front", "idle_back", "walk_front", "walk_back")


def _measured_view(frames: list[np.ndarray], row: int) -> dict:
    hands, offhands = [], []
    for frame in frames:
        hand = _leading_hand(frame)
        if hand is None:
            mask = frame[..., 3] == 255
            ys, xs = np.nonzero(mask)
            hand = [int(xs.max()), int(np.median(ys))] if len(xs) else [1, 1]
        else:
            hand = [int(hand[0]), int(hand[1])]
        off = _offhand_of(frame, hand)
        offhands.append([int(off[0]), int(off[1])] if off is not None else [int(hand[0]), int(hand[1])])
        hands.append(hand)
    return {"row": int(row), "hand": hands, "offhand": offhands}


def _append_cardinal_rows(
    action_rows: list[list[np.ndarray]],
    front_base: np.ndarray,
    back_base: np.ndarray,
) -> tuple[list[list[np.ndarray]], dict[str, int]]:
    """Append AI front/back idle and walk under the side rows. Side indices stay put."""
    built = _animate_cardinal_views(front_base, back_base)
    rows = [list(row) for row in action_rows]
    index: dict[str, int] = {}
    for key in _CARDINAL_ORDER:
        index[key] = len(rows)
        rows.append([np.array(frame, copy=True) for frame in built[key]])
    return rows, index



def _pad_grip_cardinal_rows(rows: list[list[np.ndarray]], actions: dict) -> list[list[np.ndarray]]:
    """Copy side idle/walk onto front/back rows of a grip sheet so the measured fist still lands."""
    padded = [[np.array(frame, copy=True) for frame in row] for row in rows]
    if not isinstance(actions, dict):
        return padded
    targets: list[tuple[int, list[np.ndarray]]] = []
    action_count = len(rows)
    for action_name in ("idle", "walk"):
        entry = actions.get(action_name)
        if not isinstance(entry, dict):
            continue
        directions = entry.get("directions") if isinstance(entry.get("directions"), dict) else {}
        side = directions.get("side") if isinstance(directions.get("side"), dict) else {}
        try:
            side_row = int(side.get("row") or 0)
        except (TypeError, ValueError):
            continue
        if not (0 <= side_row < len(padded)) or not padded[side_row]:
            continue
        donor = padded[side_row]
        for view_name in ("front", "back"):
            view = directions.get(view_name) if isinstance(directions.get(view_name), dict) else {}
            try:
                row_index = int(view.get("row") or 0)
            except (TypeError, ValueError):
                continue
            if row_index == side_row or row_index < action_count:
                continue
            targets.append((row_index, donor))
    for row_index, donor in sorted(targets, key=lambda item: item[0]):
        blank = [np.zeros_like(donor[0]) for _ in donor]
        while len(padded) < row_index:
            padded.append([np.array(frame, copy=True) for frame in blank])
        copy = [np.array(frame, copy=True) for frame in donor]
        if len(padded) == row_index:
            padded.append(copy)
        else:
            padded[row_index] = copy
    return padded


def _clear_constant_hands(actions: dict) -> None:
    """A single repeated hand point is the hardcoded anchor Contract v2 rejects."""
    points = []
    for entry in actions.values():
        directions = entry.get("directions") if isinstance(entry, dict) else None
        if not isinstance(directions, dict):
            continue
        for view in directions.values():
            if not isinstance(view, dict):
                continue
            for point in view.get("hand") or []:
                if isinstance(point, (list, tuple)) and len(point) == 2 and point[0] is not None and point[1] is not None:
                    points.append((int(point[0]), int(point[1])))
    if len(points) < 2 or len(set(points)) != 1:
        return
    for entry in actions.values():
        for view in (entry.get("directions") or {}).values():
            if not isinstance(view, dict) or "hand" not in view:
                continue
            count = len(view.get("hand") or [])
            view["hand"] = [None] * count
            if "offhand" in view:
                view["offhand"] = [None] * count


def _assemble(folder: Path, casting: dict, meta: dict, unarmed: list[Image.Image], combat: list[Image.Image] | None,
              prop: str, model: str, meter: CallMeter, seed: int, *, ref_image: Image.Image | None = None,
              cardinal_refs: dict | None = None) -> dict:
    global CELL, FOOT
    CELL, FOOT = _canvas_for([*unarmed, *(combat or []), *([ref_image] if ref_image is not None else [])])
    natural_ids = _natural_ids(casting)
    sculpt_sword = prop == "peachwood_sword" and prop not in natural_ids
    sculpt_claws = "yao_claw" in natural_ids
    raw_base, raw_armed = [], []
    gaps_base, gaps_armed = [], []
    for spec in ACTIONS:
        source = spec["source"]
        # One standing body for both sheets. Combat poses are performed in ``_finish``
        # so a blocked combat board cannot fall back to copied idle frames.
        base_images = _images_for(source, spec["frames"], unarmed, combat, ref_image=ref_image, prop="")
        armed_images = base_images
        base_row, base_gaps = _render_row(base_images, source, claws=False)
        armed_row, armed_gaps = _render_row(armed_images, source, claws=False)
        raw_base.append(base_row)
        raw_armed.append(armed_row)
        gaps_base.append(base_gaps)
        gaps_armed.append(armed_gaps)
    flat = [frame for row in raw_base + (raw_armed if combat else []) for frame in row]
    palette = _palette(flat, casting["char_id"], prop)
    base_done = [
        _finish(
            row, gaps, palette,
            sculpt_prop="yao_claw" if sculpt_claws else "",
            source=spec["source"],
            action=spec["name"],
        )
        for row, gaps, spec in zip(raw_base, gaps_base, ACTIONS)
    ]
    armed_done = (
        [
            _finish(
                row, gaps, palette,
                sculpt_prop="peachwood_sword" if sculpt_sword else ("yao_claw" if sculpt_claws else ""),
                source=spec["source"],
                action=spec["name"],
            )
            for row, gaps, spec in zip(raw_armed, gaps_armed, ACTIONS)
        ]
        if combat else None
    )
    if not cardinal_refs or not cardinal_refs.get("front") or not cardinal_refs.get("back"):
        raise BoardError(f"{casting.get('char_id')} is missing AI front/back turnarounds")
    front_base = _cardinal_base(Path(cardinal_refs["front"]), palette)
    back_base = _cardinal_base(Path(cardinal_refs["back"]), palette)
    base_done, cardinal_index = _append_cardinal_rows(base_done, front_base, back_base)
    if armed_done is not None:
        armed_done, _armed_index = _append_cardinal_rows(armed_done, front_base, back_base)
    else:
        armed_done = base_done

    folder.mkdir(parents=True, exist_ok=True)
    variants = folder / "variants"
    variants.mkdir(parents=True, exist_ok=True)
    sheet = _sheet(base_done)
    sheet.save(folder / "sheet.png")
    variant_name = ""
    if combat and prop:
        variant_name = prop
        _sheet(armed_done).save(variants / f"{prop}.png")
        for old in variants.glob("*.png"):
            if old.stem != prop and old.stem not in sprite_finish.GRIP_VARIANTS:
                old.unlink()

    actions = {}
    for index, spec in enumerate(ACTIONS):
        reach_frame = None
        if "contact" in spec and combat:
            contact = min(int(spec["contact"]), len(armed_done[index]) - 1)
            reach_frame = armed_done[index][contact]
        entry = _action_doc(spec, base_done[index], reach_frame=reach_frame)
        for direction in entry["directions"].values():
            direction["row"] = index
        if spec["name"] in {"idle", "walk"}:
            for facing, key in (("front", f"{spec['name']}_front"), ("back", f"{spec['name']}_back")):
                row_index = int(cardinal_index[key])
                entry["directions"][facing] = _measured_view(base_done[row_index], row_index)
        actions[spec["name"]] = entry
    _clear_constant_hands(actions)

    document = {
        "schema_version": sprite_finish.SCHEMA_VERSION,
        "provider": "gemini_banana",
        "char_id": casting["char_id"],
        "art_family": meta.get("art_family") or "pixel_v3",
        "name": meta.get("name"),
        "title": meta.get("title") or meta.get("name"),
        "era": meta.get("era") or "modern",
        "world": meta.get("world") or "urban",
        "tags": list(meta.get("tags") or []),
        "persona": meta.get("persona") or {"age": "adult", "gender": "m"},
        "cell": [CELL[0], CELL[1]],
        "foot": [FOOT[0], FOOT[1]],
        "shadow_w": 12,
        "height_px": BODY_H,
        "body_height_px": BODY_H,
        "style_tier": "traced_v1",
        "actions": actions,
        "variants": [],
        "variant_actions": {},
        "grip_anchors": {},
    }
    if natural_ids:
        document["natural_weapons"] = list(natural_ids)
    if variant_name:
        document["variants"] = [variant_name]
        document["muzzle_prop"] = variant_name
        document["variant_actions"] = {variant_name: list(ARMED_ACTIONS)}
    _write_json(folder / "character.json", document)
    _write_json(folder / "palette.json", {"name": casting["char_id"], "colors": palette.hex_colors, "roles": {"outline": OUTLINE_HEX}})
    appearance = str(casting.get("appearance") or "")
    digest = hashlib.sha256(f"{casting['char_id']}|{model}|{prop}|{appearance}".encode("utf-8")).hexdigest()
    _write_json(folder / "source.json", {
        "origin": "generated_internal",
        "provider": "google_gemini_banana",
        "model": model,
        "prompt": appearance[:500],
        "seed": int(seed),
        "cost_usd": round(meter.live * _price(model), 4),
        "license": "generated_internal",
        "author": "banana_sprites",
        "source_url": "godot_pixel/asset_pipeline/banana_sprites.py",
        "input_hash": digest,
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "api_calls": meter.live,
        "cached_reads": meter.cached,
        "style_tier": "traced_v1",
    })
    _save_review(folder, sheet, armed_done if combat else None)
    return document


def _save_review(folder: Path, sheet: Image.Image, armed_rows: list[list[np.ndarray]] | None) -> None:
    images = [sheet]
    variant = next(folder.joinpath("variants").glob("*.png"), None) if (folder / "variants").is_dir() else None
    if variant and variant.is_file():
        images.append(Image.open(variant).convert("RGBA"))
    board = Image.new("RGB", (max(im.width for im in images), sum(im.height + 8 for im in images)), (96, 100, 116))
    y = 0
    for image in images:
        board.paste(image, (0, y), image)
        y += image.height + 8
    zoom = board.resize((board.width * 2, board.height * 2), Image.Resampling.NEAREST)
    zoom.save(folder / "review.png")
    spec_by_row = list(ACTIONS)
    picks = []
    source_rows = armed_rows or []
    for spec in spec_by_row:
        if spec["name"] in {"idle", "walk", "aim", "slash", "parry", "dodge_back", "die"} and source_rows:
            row = source_rows[ACTIONS.index(spec)]
            pick = int(spec.get("contact") or 0)
            if spec["name"] == "die":
                pick = len(row) - 1
            elif spec["name"] == "dodge_back":
                pick = min(3, len(row) - 1)
            frame = row[min(pick, len(row) - 1)]
            picks.append(Image.fromarray(frame, "RGBA").resize((CELL[0] * 4, CELL[1] * 4), Image.Resampling.NEAREST))
    if not picks:
        picks = [sheet.crop((0, 0, CELL[0], CELL[1])).resize((CELL[0] * 4, CELL[1] * 4), Image.Resampling.NEAREST)]
    contact = Image.new("RGB", (sum(im.width + 6 for im in picks), picks[0].height), (96, 100, 116))
    x = 0
    for image in picks:
        contact.paste(image, (x, 0), image)
        x += image.width + 6
    contact.save(folder / "review_contact.png")


GRIP_ACTIONS_COVERED = {
    "grip_chest": ["idle", "walk", "talk", "look_around", "use", "dodge_back"],
    "grip_forward": ["idle", "walk", "talk", "look_around", "use", "dodge_back"],
}


def _rgba_array(image) -> np.ndarray:
    if isinstance(image, Image.Image):
        return np.asarray(image.convert("RGBA"), dtype=np.uint8)
    arr = np.asarray(image)
    if arr.ndim != 3 or arr.shape[2] < 4:
        raise ValueError("expected an RGBA image")
    return np.array(arr[..., :4], dtype=np.uint8, copy=True)


def _line(x0: int, y0: int, x1: int, y1: int) -> list[tuple[int, int]]:
    points = []
    dx, dy = abs(x1 - x0), abs(y1 - y0)
    sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
    err = dx - dy
    x, y = x0, y0
    while True:
        points.append((x, y))
        if x == x1 and y == y1:
            break
        doubled = 2 * err
        if doubled > -dy:
            err -= dy
            x += sx
        if doubled < dx:
            err += dx
            y += sy
    return points


def _anchor_fist(frame: np.ndarray, grip: list[int] | None) -> np.ndarray:
    """Keep the measured fist on the body when erasing the cube left a one-pixel gap."""
    if not grip:
        return frame
    out = np.array(frame, dtype=np.uint8, copy=True)
    gx, gy = int(grip[0]), int(grip[1])
    height, width = out.shape[:2]
    if not (0 <= gx < width and 0 <= gy < height):
        return out
    if out[gy, gx, 3] != 255:
        _put_px(out, gx, gy, (224, 176, 144))
    skin = tuple(int(channel) for channel in out[gy, gx, :3])
    mask = out[..., 3] == 255
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    if count <= 2:
        return out
    here = int(labels[gy, gx])
    main = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    if here == main:
        return out
    ys, xs = np.nonzero(labels == main)
    if not len(xs):
        return out
    nearest = int(np.argmin((xs.astype(np.int32) - gx) ** 2 + (ys.astype(np.int32) - gy) ** 2))
    for x, y in _line(gx, gy, int(xs[nearest]), int(ys[nearest])):
        if out[y, x, 3] == 0:
            _put_px(out, x, y, skin)
    return out


def finish_grip_frame(
    image,
    marker_rgb,
    *,
    cell: tuple[int, int] | None = None,
    foot: tuple[int, int] | None = None,
    skin_rgb: tuple[int, int, int] | None = None,
) -> tuple[np.ndarray, list[int] | None]:
    """Measure a marker cube, erase it into a fist, and plant the frame on the v2 cell.

    The returned point is the cube's center in cell pixels. It is ``None`` when the
    cube cannot be seen — callers retry or report that, and never invent a coordinate.
    """
    canvas = tuple(cell or CELL)
    anchor = tuple(foot or FOOT)
    rgb = tuple(int(channel) for channel in marker_rgb)
    erased, found = detect_and_erase_marker(_rgba_array(image), rgb, skin_rgb=skin_rgb)
    if found is None:
        return erased, None
    planted, info = normalize_cell(erased, cell=canvas, foot=anchor, outline_rgb=OUTLINE, grip_xy=found)
    grip = info.get("grip")
    planted = _anchor_fist(planted, grip)
    planted = _clean_detached_fragments(planted)
    return planted, grip


def _pose_has_marker(pose: Image.Image, marker_rgb) -> bool:
    _erased, found = detect_and_erase_marker(_rgba_array(pose), tuple(int(channel) for channel in marker_rgb))
    return found is not None


def _marker_is_forward(pose: Image.Image, marker_rgb) -> bool:
    """True when the cube sits in front of the torso, not inside the apron or at the hip."""
    arr = _rgba_array(pose)
    _erased, found = detect_and_erase_marker(arr, tuple(int(channel) for channel in marker_rgb))
    if found is None:
        return False
    solid = arr[..., 3] >= 128
    xs = np.nonzero(solid)[1]
    if xs.size == 0:
        return False
    return int(found[0]) >= int(np.median(xs)) + 8


def _shear_keeping_marker(pose: Image.Image, amount: int, marker_rgb) -> Image.Image:
    """Shear a pose, but keep the original when the shear wipes out the measured cube."""
    sheared = shear_forward(pose, amount) if amount >= 0 else shear_back(pose, -amount)
    if marker_rgb is None or _pose_has_marker(sheared, marker_rgb):
        return sheared
    return pose


def _grip_action_frames(
    poses: list[Image.Image],
    action: str,
    count: int,
    marker_rgb=None,
) -> list[Image.Image]:
    """Nearest-neighbor shears only, so a solid marker cube survives into every frame.

    Walk prefers the first four cells. When the model leaves the cube off those
    steps, frames come from the cells that actually show the cube.
    """
    if not poses:
        raise BoardError(f"{action} grip board is empty")
    if action == "dodge_back":
        index = 4
        base = poses[min(index, len(poses) - 1)]
        if marker_rgb is not None and not _pose_has_marker(base, marker_rgb):
            marked = [pose for pose in poses if _pose_has_marker(pose, marker_rgb)]
            if marked:
                base = marked[0]
        return [base] * count
    if action == "walk":
        keys = list(poses[:4]) if len(poses) >= 4 else list(poses)
        if marker_rgb is not None:
            forward = [pose for pose in poses if _marker_is_forward(pose, marker_rgb)]
            if len(forward) >= 2:
                keys = [forward[index % len(forward)] for index in range(min(4, len(forward)))]
            else:
                marked_keys = [pose for pose in keys if _pose_has_marker(pose, marker_rgb)]
                if len(marked_keys) < len(keys):
                    marked = [pose for pose in poses if _pose_has_marker(pose, marker_rgb)]
                    if marked:
                        keys = [marked[index % len(marked)] for index in range(min(4, len(marked)))]
        frames: list[Image.Image] = []
        for pose in keys:
            frames.append(pose)
            frames.append(_shear_keeping_marker(pose, 2, marker_rgb))
        while len(frames) < count:
            frames.append(frames[len(frames) % max(1, len(keys))])
        return frames[:count]
    index = {"idle": 4, "look_around": 5, "talk": 6, "use": 6}.get(action, 4)
    base = poses[min(index, len(poses) - 1)]
    if marker_rgb is not None and not _pose_has_marker(base, marker_rgb):
        marked = [pose for pose in poses if _pose_has_marker(pose, marker_rgb)]
        if marked:
            base = marked[min(index, len(marked) - 1)]
    if action == "use":
        seq = [
            _shear_keeping_marker(base, 3, marker_rgb),
            _shear_keeping_marker(base, 4, marker_rgb),
            _shear_keeping_marker(base, 3, marker_rgb),
            base,
        ]
    elif action == "look_around":
        seq = [base, _shear_keeping_marker(base, 2, marker_rgb), base, _shear_keeping_marker(base, -1, marker_rgb)]
    elif action == "talk":
        seq = [base, _shear_keeping_marker(base, 2, marker_rgb), base, _shear_keeping_marker(base, -1, marker_rgb)]
    else:
        seq = [base, _shear_keeping_marker(base, 1, marker_rgb), base, _shear_keeping_marker(base, -1, marker_rgb)]
    return [seq[i % len(seq)] for i in range(count)]


def _finish_grip_action(images, marker_rgb, cell, foot) -> dict:
    frames, grips = [], []
    for image in images:
        planted, grip = finish_grip_frame(image, marker_rgb, cell=cell, foot=foot)
        if grip is None:
            return {"frames": [], "grips": [], "missing": True}
        frames.append(planted)
        grips.append([int(grip[0]), int(grip[1])])
    return {"frames": frames, "grips": grips, "missing": False}


def _assert_forward_reach(derived: dict) -> None:
    """A forward fist has to sit in the air in front of the chest, not inside the apron."""
    for action, block in derived.items():
        grips = [grip for grip in (block.get("grips") or []) if grip]
        if not grips:
            raise BoardError(f"grip_forward {action} has no measured fist")
        front = [grip for grip in grips if int(grip[0]) >= 60 and 28 <= int(grip[1]) <= 64]
        if len(front) < max(1, (len(grips) + 1) // 2):
            raise BoardError(
                f"grip_forward {action} fist {grips[0]} is not in front of the chest"
            )


def _poses_to_grip(poses: list[Image.Image], kind: str, marker_rgb, actions: list[str], cell, foot) -> dict:
    derived = {}
    for action in actions:
        spec = next((item for item in ACTIONS if item["name"] == action), None)
        count = int(spec["frames"]) if spec else 4
        block = _finish_grip_action(
            _grip_action_frames(poses, action, count, marker_rgb), marker_rgb, cell, foot,
        )
        if block["missing"]:
            raise BoardError(f"{kind} {action} marker was not detected")
        derived[action] = block
    return derived


def _ordered_action_names(names: list[str]) -> list[str]:
    preferred = [spec["name"] for spec in ACTIONS]
    return [name for name in preferred if name in names] + [name for name in names if name not in preferred]


def _compose_frames(rows: list[list[np.ndarray]], cell: tuple[int, int]) -> np.ndarray:
    height, width = int(cell[1]), int(cell[0])
    columns = max((len(row) for row in rows), default=1)
    sheet = np.zeros((len(rows) * height, columns * width, 4), dtype=np.uint8)
    for row_index, row in enumerate(rows):
        for col, frame in enumerate(row):
            sheet[row_index * height:(row_index + 1) * height, col * width:(col + 1) * width] = frame
    return sheet


def _direction_grips(points: list) -> dict:
    copied = [None if point is None else [int(point[0]), int(point[1])] for point in points]
    return {direction: json.loads(json.dumps(copied)) for direction in ("front", "side", "back")}


def _resample_block(block: dict, count: int) -> dict:
    frames, grips = block["frames"], block["grips"]
    if len(frames) == count:
        return block
    chosen = [int(index * len(frames) / count) for index in range(count)] if frames else []
    return {
        "frames": [frames[index] for index in chosen],
        "grips": [grips[index] for index in chosen],
        "missing": False,
    }


def _grip_names(casting: dict, flag: str | None, *, apply_default: bool) -> list[str]:
    if flag is not None:
        text = str(flag).strip().lower()
        if text in {"", "none", "off", "0"}:
            return []
        names = []
        for part in str(flag).split(","):
            name = part.strip()
            if name in sprite_finish.GRIP_VARIANTS and name not in names:
                names.append(name)
        return names
    raw = casting.get("grip_variants")
    if isinstance(raw, dict):
        return [name for name in sprite_finish.GRIP_VARIANTS if name in raw]
    if isinstance(raw, (list, tuple)):
        return [str(name) for name in raw if str(name) in sprite_finish.GRIP_VARIANTS]
    if raw is False or not apply_default:
        return []
    lead = str(casting.get("grade") or "") == "lead"
    if lead or not _loadouts_of(casting):
        return list(sprite_finish.GRIP_VARIANTS)
    return []


def _wanted_grip_actions(casting: dict, variant: str) -> list[str]:
    raw = casting.get("grip_variants")
    if isinstance(raw, dict) and isinstance(raw.get(variant), (list, tuple)) and raw[variant]:
        return [str(name) for name in raw[variant]]
    return list(GRIP_ACTIONS_COVERED.get(variant, ["idle", "walk"]))


def _nudge_grip_y(frame: np.ndarray, grip: list[int], target: int) -> tuple[np.ndarray, list[int]]:
    """Slide the fist vertically and bridge it back to the arm. Falls back if it detaches."""
    gx, gy = int(grip[0]), int(grip[1])
    dy = int(np.clip(int(target) - gy, -16, 16))
    if dy == 0:
        return frame, [gx, gy]
    out = frame.copy()
    radius = 5
    y0, y1 = max(0, gy - radius), min(out.shape[0] - 1, gy + radius)
    x0, x1 = max(0, gx - radius), min(out.shape[1] - 1, gx + radius)
    blob = out[y0:y1 + 1, x0:x1 + 1].copy()
    out[y0:y1 + 1, x0:x1 + 1] = 0
    _blit(out, blob, x0, y0 + dy)
    moved = [gx, int(np.clip(gy + dy, 0, out.shape[0] - 1))]
    sleeve = _sleeve_rgb(out)
    for x, y in _line(max(0, gx - 8), gy, gx, gy + dy):
        _put_px(out, x, y, sleeve)
        _put_px(out, x, min(out.shape[0] - 1, y + 1), (224, 176, 144))
    out = _anchor_fist(out, moved)
    try:
        return _clean_detached_fragments(out), moved
    except BoardError:
        return frame, [gx, gy]


def _settle_grip_block(block: dict, low: int, high: int, prefer: int) -> dict:
    """Keep the fist in a height band and give idle/walk a small breath so frames differ."""
    frames, grips = [], []
    for index, (frame, grip) in enumerate(zip(block["frames"], block["grips"])):
        posed, moved = frame, grip
        if grip and not (low <= int(grip[1]) <= high):
            posed, moved = _nudge_grip_y(frame, grip, prefer)
        lift = _BREATHE_LIFT[index % len(_BREATHE_LIFT)]
        if moved:
            lift = min(lift, max(0, int(moved[1]) - low))
        sway = _BREATHE_SWAY[index % len(_BREATHE_SWAY)]
        breathed = _breathe(posed, lift, sway)
        if moved and lift and int(moved[1]) < int(FOOT[1]) - 40:
            moved = [int(moved[0]), int(moved[1]) - lift]
        breathed, _shift = plant_feet(breathed)
        if moved:
            moved = [int(np.clip(moved[0], 0, breathed.shape[1] - 1)), int(np.clip(moved[1], 0, breathed.shape[0] - 1))]
            breathed = _anchor_fist(breathed, moved)
        try:
            breathed = _clean_detached_fragments(breathed)
        except BoardError:
            breathed, moved = frame, grip
        frames.append(breathed)
        grips.append(moved)
    return {"frames": frames, "grips": grips, "missing": False}


def _grip_dodge(block: dict) -> dict:
    """Crouched lean-back dodge. Peak frames compress to about 64–68px. The fist travels with the torso."""
    frames, grips = [], []
    base_frames = list(block.get("frames") or [])
    base_grips = list(block.get("grips") or [])
    if not base_frames:
        return block
    for index, (drop, lean) in enumerate(_DODGE_KEYS):
        frame = base_frames[min(index, len(base_frames) - 1)]
        grip = base_grips[min(index, len(base_grips) - 1)] if base_grips else None
        posed, delta = _bend_body(np.array(frame, copy=True), drop, lean)
        posed, delta2 = plant_feet(posed)
        moved = grip
        if grip:
            gx, gy = int(grip[0]), int(grip[1])
            nx, ny = _map_bend_point(frame, gx, gy, drop, lean)
            nx = int(np.clip(nx, 0, posed.shape[1] - 1))
            ny = int(np.clip(ny + int(delta) + int(delta2), 0, posed.shape[0] - 1))
            moved = [nx, ny]
            if posed[ny, nx, 3] != 255 or not _is_skin_pixel(tuple(int(channel) for channel in posed[ny, nx, :3])):
                _stamp_fist(posed, nx, ny)
            posed = _anchor_fist(posed, moved)
        try:
            posed = _clean_detached_fragments(posed)
        except BoardError:
            posed, moved = frame, grip
        frames.append(posed)
        grips.append(moved)
    return {"frames": frames, "grips": grips, "missing": False}


_FIST_BASE = (228, 180, 146)
_FIST_HI = (244, 200, 168)
_FIST_LO = (196, 148, 116)
_SLEEVE_RIM = (112, 122, 142)
# Dodge crouch stays inside the brief: chest y=51..54, forward y=55..58.
_GRIP_DODGE = ((4, -6), (5, -9), (7, -12), (7, -12), (6, -9), (4, -5))


def _luma601(rgb: tuple[int, int, int]) -> float:
    return 0.299 * float(rgb[0]) + 0.587 * float(rgb[1]) + 0.114 * float(rgb[2])


def _clamp_sleeve(rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    """Lift a sleeve until its darkest channel is at least 68 so it survives a night street."""
    red, green, blue = (int(rgb[0]), int(rgb[1]), int(rgb[2]))
    if (red, green, blue) == OUTLINE or max(red, green, blue) < 16:
        red, green, blue = 72, 80, 96
    low = min(red, green, blue)
    if low < 68:
        bump = 68 - low
        red, green, blue = red + bump, green + bump, blue + bump
    return (min(255, red), min(255, green), min(255, blue))


def _torso_front_x(frame: np.ndarray, foot_x: int) -> int:
    """Median front of the body core in the chest band, ignoring an outstretched arm."""
    fronts = []
    height = frame.shape[0]
    limit = int(foot_x) + 7
    for y in range(38, min(57, height)):
        xs = np.nonzero(frame[y, :, 3] == 255)[0]
        xs = xs[xs <= limit]
        if len(xs):
            fronts.append(int(xs.max()))
    if not fronts:
        return int(foot_x) + 5
    return int(np.median(fronts))


def _is_skin_pixel(color: tuple[int, int, int]) -> bool:
    return color[0] > 160 and color[0] > color[1] + 18 and color[0] > color[2] + 18


def _sample_sleeve(frame: np.ndarray, torso_x: int) -> tuple[int, int, int]:
    """Dominant non-skin cloth color on the old forearm, else the chest, clamped bright enough."""
    height, width = frame.shape[:2]
    y0, y1 = 40, min(56, height - 1)

    def collect(x_start: int, x_end: int) -> list[tuple[int, int, int]]:
        if x_end < x_start or y1 < y0:
            return []
        patch = frame[y0:y1 + 1, x_start:x_end + 1]
        solid = patch[..., 3] == 255
        found = []
        for color in patch[solid][:, :3]:
            item = (int(color[0]), int(color[1]), int(color[2]))
            if item == OUTLINE or _is_skin_pixel(item):
                continue
            found.append(item)
        return found

    pixels = collect(min(width - 1, torso_x + 1), min(width - 1, torso_x + 14))
    if not pixels:
        pixels = collect(max(0, torso_x - 12), max(0, torso_x - 2))
    if not pixels:
        return _clamp_sleeve((72, 80, 96))
    values, counts = np.unique(np.asarray(pixels, dtype=np.uint8), axis=0, return_counts=True)
    best = tuple(int(channel) for channel in values[int(np.argmax(counts))])
    return _clamp_sleeve(best)


def _erase_protruding_limb(frame: np.ndarray, torso_x: int) -> None:
    """Remove an old arm, fist, or marker in front of the chest. The torso column stays."""
    height, width = frame.shape[:2]
    x0 = int(torso_x) + 1
    if x0 >= width:
        return
    y1 = min(63, height - 1)
    if y1 >= 33:
        frame[33:y1 + 1, x0:] = 0


def _reclose_torso_edge(frame: np.ndarray, torso_x: int) -> None:
    """Fill a 1–4px hole on the chest's front column after the old arm is erased."""
    height, width = frame.shape[:2]
    edge = int(np.clip(torso_x, 0, width - 1))
    for y in range(38, min(57, height)):
        if frame[y, edge, 3] == 255:
            continue
        for back in range(1, 5):
            px = edge - back
            if px < 0:
                break
            if frame[y, px, 3] != 255:
                continue
            color = frame[y, px].copy()
            for fill in range(px + 1, edge + 1):
                if frame[y, fill, 3] == 0:
                    frame[y, fill] = color
            break


def _paint_forearm(
    frame: np.ndarray,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    sleeve: tuple[int, int, int],
) -> None:
    """4px-thick forearm. The top row is a lighter rim so the sleeve reads on a black street."""
    for x, y in _line(int(x0), int(y0), int(x1), int(y1)):
        for dy in range(4):
            _put_px(frame, x, y + dy, _SLEEVE_RIM if dy == 0 else sleeve)


def _stamp_fist(frame: np.ndarray, gx: int, gy: int) -> None:
    """5×5 clenched fist. The center pixel is warm skin with red above 200."""
    for dy in range(-2, 3):
        for dx in range(-2, 3):
            if dy == -2 or (dx == 2 and dy < 2):
                color = _FIST_HI
            elif dy == 2:
                color = _FIST_LO
            else:
                color = _FIST_BASE
            _put_px(frame, gx + dx, gy + dy, color)


def _seal_grip(frame: np.ndarray, grip: list[int]) -> np.ndarray:
    """Join the fist to the torso and drop any other floating scrap."""
    out = _anchor_fist(frame, grip)
    out = _join_body(out, max_gap=12)
    out = _drop_floating_weapon(out)
    try:
        return _clean_detached_fragments(out)
    except BoardError:
        return _erase_speckles(_anchor_fist(out, grip), 3)


def _grip_pose(frame: np.ndarray, action: str, index: int) -> tuple[np.ndarray, int, int]:
    """Crouch a dodge frame. Returns the posed body, vertical plant shift, and breath lift."""
    out = np.array(frame, dtype=np.uint8, copy=True)
    foot_y = int(FOOT[1])
    if action == "dodge_back":
        drop, lean = _GRIP_DODGE[int(index) % len(_GRIP_DODGE)]
        out = _drop_upper(out, drop, lean)
        out, planted = plant_feet(out, foot_y)
        return out, int(drop) + int(planted), 0
    lift = min(1, int(_BREATHE_LIFT[int(index) % len(_BREATHE_LIFT)])) if action in {"idle", "walk"} else 0
    return out, 0, lift


def _sculpt_grip_frame(
    frame: np.ndarray,
    kind: str,
    action: str,
    index: int,
    locked_torso: int | None = None,
) -> tuple[np.ndarray, list[int]]:
    """Replace the outstretched arm with a tucked fist that stays on the torso.

    ``grip_chest`` sits on the ribs. ``grip_forward`` sits at the waist. Idle and
    walk breathe by at most one pixel. Dodge crouches and leans. ``locked_torso``
    keeps a walk cycle from sliding the fist sideways when one pose is placed
    a few pixels off the others.
    """
    out, crouch_drop, lift = _grip_pose(frame, action, index)
    foot_x = int(out.shape[1] // 2)
    foot_y = int(FOOT[1])
    torso_x = _torso_front_x(out, foot_x)
    sleeve = _sample_sleeve(out, torso_x)
    _erase_protruding_limb(out, torso_x)
    _reclose_torso_edge(out, torso_x)
    reach = 4 if kind == "grip_chest" else 8
    grip_torso = torso_x if locked_torso is None else int(locked_torso)
    gx = int(grip_torso) + reach
    base_y = 47 if kind == "grip_chest" else 51
    gy = int(base_y - lift + crouch_drop)
    shoulder_y = gy + (3 if kind == "grip_chest" else 1)
    _paint_forearm(out, torso_x - 2, shoulder_y, gx - 2, gy, sleeve)
    _stamp_fist(out, gx, gy)
    out = _anchor_fist(out, [gx, gy])
    out, shift = plant_feet(out, foot_y)
    gy = int(np.clip(gy + int(shift), 2, out.shape[0] - 3))
    gx = int(np.clip(gx, 2, out.shape[1] - 3))
    out = _seal_grip(out, [gx, gy])
    if int(out[gy, gx, 0]) <= 200 or out[gy, gx, 3] != 255:
        _stamp_fist(out, gx, gy)
        out = _seal_grip(out, [gx, gy])
    return out, [gx, gy]


def _restage_grip_block(kind: str, action: str, block: dict, *, dodge: bool = False) -> dict:
    frames_in = list(block.get("frames") or [])
    if not frames_in:
        return {"frames": [], "grips": [], "missing": True}
    count = len(_GRIP_DODGE) if dodge else len(frames_in)
    name = "dodge_back" if dodge else action
    sources = [frames_in[min(index, len(frames_in) - 1)] for index in range(count)]
    locked = None
    if not dodge:
        torsos = []
        for index, source in enumerate(sources):
            posed, _drop, _lift = _grip_pose(source, name, index)
            torsos.append(_torso_front_x(posed, int(posed.shape[1] // 2)))
        locked = int(np.median(torsos))
    frames, grips = [], []
    for index, source in enumerate(sources):
        posed, grip = _sculpt_grip_frame(source, kind, name, index, locked_torso=locked)
        frames.append(posed)
        grips.append(grip)
    return {"frames": frames, "grips": grips, "missing": False}


def _stage_grip_motion(kind: str, derived: dict) -> dict:
    """Tuck every grip_chest and grip_forward frame onto the chest or the waist.

    The fist coordinate is measured from the torso, so a walk cycle cannot jump
    the hand forward by several pixels. Dodge is a crouch of that same hold.
    """
    staged = {}
    for action, block in derived.items():
        if action == "dodge_back":
            continue
        staged[action] = _restage_grip_block(kind, action, block)
    if "dodge_back" in derived:
        donor = derived.get("idle") or derived["dodge_back"]
        staged["dodge_back"] = _restage_grip_block(kind, "dodge_back", donor, dodge=True)
    return staged


def build_grip_variants(
    char_folder: Path,
    casting: dict,
    *,
    variants: list[str] | None = None,
    boards: dict | None = None,
    marker_rgb: tuple[int, int, int] | None = None,
    model: str | None = None,
    meter: CallMeter | None = None,
    seed: int | None = None,
) -> dict:
    """Add measured ``grip_chest`` / ``grip_forward`` sheets to a character folder.

    ``boards`` skips image generation. Pass ``{variant: {action: [rgba, ...]}}`` or a list of
    eight pose cells. A frame whose marker cannot be measured is reported and not given a
    stand-in coordinate.
    """
    global CELL, FOOT
    folder = Path(char_folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "variants").mkdir(parents=True, exist_ok=True)
    names = [name for name in (variants or list(sprite_finish.GRIP_VARIANTS)) if name in sprite_finish.GRIP_VARIANTS]
    if not names:
        raise BoardError("no grip variants requested")
    marker_name, chosen_rgb = choose_marker_color(casting.get("appearance") or "")
    rgb = tuple(int(channel) for channel in (marker_rgb or chosen_rgb))
    cell, foot = CELL, FOOT
    existing = folder / "character.json"
    document = {}
    if existing.is_file():
        try:
            loaded = json.loads(existing.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            loaded = {}
        if isinstance(loaded, dict):
            document = loaded
            pair_cell = document.get("cell")
            pair_foot = document.get("foot")
            if (
                isinstance(pair_cell, (list, tuple)) and isinstance(pair_foot, (list, tuple))
                and len(pair_cell) == 2 and len(pair_foot) == 2
                and tuple(int(v) for v in pair_cell) in {STD_CELL, WIDE_CELL}
            ):
                cell = (int(pair_cell[0]), int(pair_cell[1]))
                foot = (int(pair_foot[0]), int(pair_foot[1]))
    CELL, FOOT = cell, foot

    processed: dict[str, dict] = {}
    if boards is not None:
        sources = []
        for name in names:
            raw = boards.get(name)
            if isinstance(raw, dict):
                sources.extend(image for images in raw.values() for image in images)
            elif isinstance(raw, (list, tuple)):
                sources.extend(raw)
        if sources:
            board_cell, board_foot = _canvas_for(sources)
            # Grip poses are often narrower than the weapon sheet. Never shrink the
            # cell already written into sheet.png, or the contract slices the wrong tiles.
            if board_cell[0] > cell[0]:
                cell, foot = board_cell, board_foot
            CELL, FOOT = cell, foot
        for name in names:
            raw = boards.get(name) if isinstance(boards, dict) else None
            if raw is None:
                raise BoardError(f"{name} board was not provided")
            if isinstance(raw, dict):
                derived = {}
                for action, images in raw.items():
                    block = _finish_grip_action(list(images), rgb, cell, foot)
                    if block["missing"]:
                        raise BoardError(f"{name} {action} marker was not detected; not inventing a grip")
                    derived[str(action)] = block
                processed[name] = derived
            else:
                poses = [image if isinstance(image, Image.Image) else Image.fromarray(_rgba_array(image), "RGBA") for image in raw]
                processed[name] = _poses_to_grip(poses, name, rgb, _wanted_grip_actions(casting, name), cell, foot)
    else:
        meter = meter or CallMeter()
        model = gemini_client.resolve_image_model(model)
        appearance = str(casting.get("appearance") or "")
        clause = _natural_clause(_natural_ids(casting))
        seed = int(casting.get("seed") if seed is None else seed or 0)
        cache = CACHE / str(casting.get("char_id") or folder.name)
        cache.mkdir(parents=True, exist_ok=True)
        reference = folder / "reference.png"
        references = [reference] if reference.is_file() else None
        for name in names:
            actions = _wanted_grip_actions(casting, name)

            def _validate(path, *, kind=name, actions=actions):
                poses = _board_ok(path, "unarmed")
                derived = _poses_to_grip(poses, kind, rgb, actions, cell, foot)
                if kind == "grip_forward":
                    _assert_forward_reach(derived)
                return derived

            marker_hex = "#{:02X}{:02X}{:02X}".format(*rgb)
            _path, derived = _attempt_or_saved(
                lambda strict, kind=name: grip_prompt(
                    kind, appearance, marker_name, strict=strict, natural=clause, marker_hex=marker_hex,
                ),
                _validate,
                cache / f"board_{name}.png",
                references=references, model=model, aspect="16:9", seed=seed, tag=f"{folder.name}-{name}", meter=meter,
            )
            processed[name] = derived

    if boards is None:
        for name in list(processed):
            processed[name] = _stage_grip_motion(name, processed[name])

    if not document.get("actions"):
        order = _ordered_action_names(list({action for derived in processed.values() for action in derived}))
        base_rows = []
        actions_doc = {}
        donor = processed[names[0]]
        for index, action in enumerate(order):
            block = donor.get(action)
            if block is None:
                block = next(derived[action] for derived in processed.values() if action in derived)
            spec = next((dict(item) for item in ACTIONS if item["name"] == action), {"name": action, "fps": 8.0, "loop": True})
            entry = _action_doc(spec, block["frames"], reach_frame=None)
            for view in entry["directions"].values():
                view["row"] = index
            actions_doc[action] = entry
            base_rows.append(block["frames"])
        _clear_constant_hands(actions_doc)
        sheet = _compose_frames(base_rows, cell)
        Image.fromarray(sheet, "RGBA").save(folder / "sheet.png")
        meta = _meta_of(casting) if casting.get("char_id") else {}
        document = {
            "schema_version": sprite_finish.SCHEMA_VERSION,
            "provider": "gemini_banana",
            "char_id": str(casting.get("char_id") or folder.name),
            "art_family": meta.get("art_family") or "pixel_v3",
            "name": meta.get("name") or folder.name,
            "title": meta.get("title") or meta.get("name") or folder.name,
            "era": meta.get("era") or "modern",
            "world": meta.get("world") or "urban",
            "tags": list(meta.get("tags") or []),
            "persona": meta.get("persona") or {"age": "adult", "gender": casting.get("gender") or "m"},
            "cell": [cell[0], cell[1]],
            "foot": [foot[0], foot[1]],
            "shadow_w": 12,
            "height_px": BODY_H,
            "body_height_px": BODY_H,
            "style_tier": "traced_v1",
            "actions": actions_doc,
            "variants": [],
            "variant_actions": {},
            "grip_anchors": {},
        }
    else:
        document["schema_version"] = sprite_finish.SCHEMA_VERSION
        document["provider"] = "gemini_banana"
        document["cell"] = [cell[0], cell[1]]
        document["foot"] = [foot[0], foot[1]]
        document["height_px"] = BODY_H
        document["body_height_px"] = BODY_H
        document.setdefault("variants", [])
        document.setdefault("variant_actions", {})
        document.setdefault("grip_anchors", {})
        order = sorted(
            document["actions"],
            key=lambda name: int(((document["actions"][name].get("directions") or {}).get("side") or {}).get("row") or 0),
        )

    grip_anchors = dict(document.get("grip_anchors") or {})
    variant_actions = dict(document.get("variant_actions") or {})
    variants = [str(name) for name in (document.get("variants") or [])]
    for name in names:
        derived = processed[name]
        rows = []
        covered = []
        anchors = {}
        for action in order:
            entry = document["actions"][action]
            count = int(entry.get("frames") or 1)
            if action in derived:
                block = _resample_block(derived[action], count)
                rows.append(block["frames"])
                anchors[action] = _direction_grips(block["grips"])
                covered.append(action)
            else:
                base = _sheet_action_frames(folder / "sheet.png", entry, cell)
                if len(base) != count:
                    base = _resample_block({"frames": base, "grips": [None] * len(base), "missing": False}, count)["frames"]
                rows.append(base)
        rows = _pad_grip_cardinal_rows(rows, document.get("actions") or {})
        Image.fromarray(_compose_frames(rows, cell), "RGBA").save(folder / "variants" / f"{name}.png")
        grip_anchors[name] = anchors
        variant_actions[name] = covered
        if name not in variants:
            variants.append(name)

    natural_ids = _natural_ids(casting)
    if natural_ids:
        document["natural_weapons"] = natural_ids
        sheet_bytes = (folder / "sheet.png").read_bytes()
        for prop_id in natural_ids:
            dest = folder / "variants" / f"{prop_id}.png"
            if not dest.is_file():
                dest.write_bytes(sheet_bytes)
            if prop_id not in variants:
                variants.append(prop_id)
            variant_actions.setdefault(prop_id, list(document["actions"]))
    document["variants"] = variants
    document["variant_actions"] = variant_actions
    document["grip_anchors"] = grip_anchors
    document["schema_version"] = sprite_finish.SCHEMA_VERSION
    document["provider"] = "gemini_banana"
    _write_json(folder / "character.json", document)
    return {"folder": str(folder), "variants": names, "marker_rgb": list(rgb), "cell": list(cell), "foot": list(foot)}


def _sheet_action_frames(path: Path, entry: dict, cell: tuple[int, int]) -> list[np.ndarray]:
    if not path.is_file():
        return []
    sheet = np.asarray(Image.open(path).convert("RGBA"))
    view = ((entry.get("directions") or {}).get("side") or {})
    row = int(view.get("row") or 0)
    count = int(entry.get("frames") or 1)
    height, width = int(cell[1]), int(cell[0])
    frames = []
    for col in range(count):
        y0, x0 = row * height, col * width
        if y0 + height <= sheet.shape[0] and x0 + width <= sheet.shape[1]:
            frames.append(sheet[y0:y0 + height, x0:x0 + width].copy())
        else:
            frames.append(np.zeros((height, width, 4), dtype=np.uint8))
    return frames


def build_character(
    casting: dict,
    model: str | None = None,
    *,
    library: Path | None = None,
    grip_variants: str | None = None,
    apply_grip_default: bool = False,
    force_cardinal: bool = False,
) -> dict:
    """Generate one traced character. ``library`` is the characters directory, not the character folder."""
    model = gemini_client.resolve_image_model(model)
    meter = CallMeter()
    char_id = str(casting["char_id"])
    appearance = str(casting.get("appearance") or "").strip()
    if not appearance:
        raise ValueError("casting has no appearance")
    meta = _meta_of(casting)
    loadouts = _loadouts_of(casting)
    prop = str(loadouts[0]["prop"]) if loadouts else ""
    weapon = str(loadouts[0].get("weapon") or prop) if loadouts else ""
    seed = int(casting.get("seed") or 0)
    cache = CACHE / char_id
    cache.mkdir(parents=True, exist_ok=True)
    library_root = Path(library) if library else CHARACTERS
    folder = library_root / char_id

    natural_ids = _natural_ids(casting)
    clause = _natural_clause(natural_ids)
    ref_path, _ref_image = _attempt_or_saved(
        lambda strict: reference_prompt(appearance, strict=strict, natural=clause),
        lambda path: _reference_ok(path, claws=False),
        cache / "reference.png",
        references=None, model=model, aspect="3:4", seed=seed, tag=f"{char_id}-reference", meter=meter,
    )
    _unarmed_path, unarmed = _attempt_or_saved(
        lambda strict: sheet_prompt("unarmed", appearance, "", strict=strict, natural=clause),
        lambda path: _board_ok(path, "unarmed"),
        cache / "board_unarmed.png",
        references=[ref_path], model=model, aspect="16:9", seed=seed, tag=f"{char_id}-unarmed", meter=meter,
    )
    combat = None
    weapon_path = None
    if prop:
        weapon_path, _weapon_image = _attempt_or_saved(
            lambda strict: weapon_prompt(appearance, prop, weapon, strict=strict),
            lambda path: _reference_ok(path, claws=False),
            cache / f"reference.{prop}.png",
            references=[ref_path], model=model, aspect="3:4", seed=seed + 1, tag=f"{char_id}-{prop}", meter=meter,
        )
        combat = _load_combat_board(
            char_id, appearance, weapon, clause, cache, weapon_path, _weapon_image,
            model=model, seed=seed, meter=meter,
        )
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "reference.png").write_bytes(ref_path.read_bytes())
    cardinal_refs = generate_cardinal_references(folder, casting, force=force_cardinal, seed=seed)
    document = _assemble(
        folder, casting, meta, unarmed, combat, prop, model, meter, seed,
        ref_image=_ref_image, cardinal_refs=cardinal_refs,
    )
    for name in ("reference.png", "board_unarmed.png", "board_combat.png"):
        src = cache / name
        if src.is_file():
            (folder / name).write_bytes(src.read_bytes())
    if weapon_path and weapon_path.is_file():
        (folder / f"reference.{prop}.png").write_bytes(weapon_path.read_bytes())
    names = _grip_names(casting, grip_variants, apply_default=apply_grip_default)
    if names:
        build_grip_variants(folder, casting, variants=names, model=model, meter=meter, seed=seed)
    report = character_contract.validate(folder)
    if report["errors"]:
        print("character contract: " + "; ".join(str(item) for item in report["errors"]), flush=True)
    cost = round(meter.live * _price(model), 4)
    summary = {
        "char_id": char_id,
        "folder": str(folder),
        "model": model,
        "api_calls": meter.live,
        "cached_reads": meter.cached,
        "estimated_cost_usd": cost,
        "review": str(folder / "review.png"),
        "clips_rejected": {},
        "contract_ok": bool(report["contract_ok"]),
        "contract_errors": list(report["errors"]),
    }
    print(json.dumps({
        "char_id": char_id, "model": model, "api_calls": meter.live, "cached_reads": meter.cached,
        "estimated_cost_usd": cost, "review": str(folder / "review.png"),
        "actions": sorted(document["actions"]), "contract_ok": summary["contract_ok"],
    }, ensure_ascii=False), flush=True)
    return summary


def make_banana_character(
    casting: dict,
    model: str | None = None,
    *,
    library: Path | None = None,
    grip_variants: str | None = None,
) -> dict:
    """Library entry. Grip sheets are added when ``grip_variants`` or the casting asks for them."""
    return build_character(casting, model, library=library, grip_variants=grip_variants, apply_grip_default=False)


def make_banana_prop(
    prop_id: str,
    prompt: str,
    cell: tuple[int, int] | list[int],
    states: dict,
    *,
    model: str | None = None,
    dest: Path | None = None,
    title: str = "",
    world: str = "urban",
    seed: int = 1,
) -> dict:
    """Generate one prop sheet with Nano Banana, chroma key, and pixelize. Does not touch ``library/props`` unless ``dest`` says so."""
    model = gemini_client.resolve_image_model(model)
    meter = CallMeter()
    cell_w, cell_h = int(cell[0]), int(cell[1])
    states = dict(states or {"default": {"row": 0, "frames": 1, "fps": 1, "loop": False}})
    folder = Path(dest) if dest else CACHE / "props" / prop_id
    folder.mkdir(parents=True, exist_ok=True)
    raw = folder / "reference.png"
    generate_png(
        f"PROP. {prompt}\nOne object, centered, flat pure magenta #FF00FF background, no shadow, no text.\n{_style()}",
        raw, references=None, model=model, aspect_ratio="1:1", seed=seed, tag=prop_id, meter=meter,
    )
    rgb = _rgb_of(raw)
    mask, clean = key_rgb(rgb)
    ys, xs = np.nonzero(mask)
    if len(xs) < 8:
        raise BoardError(f"prop {prop_id} has no foreground")
    keyed = _rgba_crop(clean, mask, int(xs.min()), int(ys.min()), int(xs.max() - xs.min()) + 1, int(ys.max() - ys.min()) + 1)
    palette = _palette([np.asarray(keyed)], prop_id, "")
    sheet = pixelize(keyed, (cell_w, cell_h), palette, mode="prop", dither=False, outline=True, despeckle=True)
    arr = np.array(sheet.convert("RGBA"), dtype=np.uint8, copy=True)
    solid = arr[..., 3] >= 128
    arr[..., 3] = np.where(solid, 255, 0)
    arr[~solid, :3] = 0
    Image.fromarray(arr, "RGBA").save(folder / "sheet.png")
    _write_json(folder / "prop.json", {
        "schema_version": 1,
        "prop_id": prop_id,
        "title": title or prop_id,
        "world": world,
        "role": "prop",
        "holdable": True,
        "cell": [cell_w, cell_h],
        "foot": [cell_w // 2, max(0, cell_h - 2)],
        "shadow_w": max(4, cell_w // 2),
        "states": states,
    })
    _write_json(folder / "palette.json", {"name": prop_id, "colors": palette.hex_colors, "roles": {"outline": OUTLINE_HEX}})
    digest = hashlib.sha256(f"{prop_id}|{prompt}|{model}".encode("utf-8")).hexdigest()
    _write_json(folder / "source.json", {
        "origin": "generated_internal",
        "provider": "google_gemini_banana",
        "model": model,
        "prompt": prompt[:500],
        "seed": int(seed),
        "cost_usd": round(meter.live * _price(model), 4),
        "license": "generated_internal",
        "author": "banana_sprites",
        "source_url": "godot_pixel/asset_pipeline/banana_sprites.py",
        "input_hash": digest,
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    })
    return {"prop_id": prop_id, "folder": str(folder), "api_calls": meter.live, "estimated_cost_usd": round(meter.live * _price(model), 4)}


def casting_lin_mo() -> dict:
    return {
        "char_id": "lin_mo",
        "grade": "lead",
        "seed": 7068,
        "appearance": (
            "24-year-old lean Chinese convenience store night-shift clerk, neat short black hair, "
            "tired alert eyes, dark charcoal zip hoodie under a forest-green convenience store apron, "
            "dark blue jeans, white sneakers, side profile facing right"
        ),
        "meta": {
            "name": "林默",
            "title": "林默",
            "era": "modern",
            "world": "urban",
            "art_family": "pixel_v3",
            "tags": ["都市怪谈", "林默", "主角", "lead"],
            "persona": {"age": "24", "gender": "m", "build": "lean"},
        },
        "loadouts": [],
        "grip_variants": ["grip_chest", "grip_forward"],
    }


def casting_tao_xuanqing() -> dict:
    return {
        "char_id": "tao_xuanqing",
        "grade": "lead",
        "seed": 7472,
        "grip_variants": ["grip_chest", "grip_forward"],
        "appearance": (
            "42-year-old wiry Chinese Daoist scholar-exorcist, dark slate-blue modern Daoist robe-coat "
            "over dark stand-collar tunic with subtle brass bagua buckle, wire-rimmed glasses, neat short "
            "dark hair with a small wooden hairpin at the crown, calm sharp eyes, dark trousers and cloth-soled boots, "
            "side profile facing right"
        ),
        "meta": {
            "name": "陶玄清",
            "title": "道长陶玄清",
            "era": "modern",
            "world": "urban",
            "art_family": "pixel_v3",
            "tags": ["都市怪谈", "陶玄清", "道长", "主角", "lead"],
            "persona": {"age": "42", "gender": "m", "build": "wiry"},
        },
        "loadouts": [{
            "prop": "peachwood_sword",
            "kind": "blade",
            "weapon": "a reddish-mahogany carved Daoist peachwood ritual sword with cinnabar dipper runes and a red silk tassel",
        }],
    }


def casting_faceless_clerk() -> dict:
    return {
        "char_id": "faceless_clerk",
        "seed": 7071,
        # Contract v2 errors when grip_chest.png or grip_forward.png is missing, for every character.
        "grip_variants": ["grip_chest", "grip_forward"],
        "natural_weapons": ["yao_claw"],
        "appearance": (
            "tall lanky eerie urban legend monster wearing a crooked green-and-white striped convenience store "
            "clerk vest over pale grey shirt and dark slacks, completely smooth blank pale faceless head with "
            "zero facial features, uncanny hunched side-profile posture, "
            "long curved pale bone claws with crimson tips growing DIRECTLY and SEAMLESSLY from his fingers "
            "and wrists, zero floating claws, zero detached fragments"
        ),
        "meta": {
            "name": "无脸店员",
            "title": "无脸店员",
            "era": "modern",
            "world": "urban",
            "art_family": "pixel_v3",
            "tags": ["都市怪谈", "无脸店员"],
            "persona": {"age": "adult", "gender": "m", "build": "lanky"},
        },
        "loadouts": [{
            "prop": "yao_claw",
            "kind": "claw",
            "natural": True,
            "weapon": (
                "three long curved pale bone claws with crimson tips growing DIRECTLY and SEAMLESSLY "
                "from his fingers and wrists, bone continuous with the skin, zero floating claws, "
                "zero detached fragments, not a club, stick, or a weapon gripped in the fist"
            ),
        }],
    }


CASTINGS = {
    "lin_mo": casting_lin_mo,
    "tao_xuanqing": casting_tao_xuanqing,
    "faceless_clerk": casting_faceless_clerk,
}


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="Generate traced sprite sheets with Gemini Nano Banana")
    parser.add_argument("char_id", nargs="*", default=["tao_xuanqing", "faceless_clerk"])
    parser.add_argument("--model", default=None)
    parser.add_argument("--library", type=Path, default=None)
    parser.add_argument(
        "--grip-variants",
        default=None,
        help="grip_chest,grip_forward or off. Default: both for leads and unarmed roles",
    )
    parser.add_argument(
        "--force-cardinal",
        action="store_true",
        help="Regenerate reference_front.png and reference_back.png even when a valid cache exists",
    )
    args = parser.parse_args()
    reports = []
    for char_id in args.char_id:
        if char_id not in CASTINGS:
            raise SystemExit(f"unknown character {char_id}; known: {sorted(CASTINGS)}")
        reports.append(build_character(
            CASTINGS[char_id](), model=args.model, library=args.library,
            grip_variants=args.grip_variants, apply_grip_default=True,
            force_cardinal=args.force_cardinal,
        ))
    print(json.dumps({"characters": reports}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
