#!/usr/bin/env python3
"""Finish generated sprites to the Character Material Contract v2.

A finished frame is a binary-alpha cell with a 75px body, feet on row 92, and a
1px outline of ``(24, 18, 30)`` — the same outline, body height, and foot row
``banana_sprites`` and ``gen_traced_character`` already use. v2 cells are
``96×96`` (foot ``48, 92``) or ``128×96`` (foot ``64, 92``).

Grip points are not guessed. The generator paints a pure marker on the fist,
``detect_and_erase_marker`` measures that blob and replaces it with a knuckle
cluster, and ``normalize_cell`` carries the measured point into the cell.
"""

from __future__ import annotations

import re
from collections import deque

import numpy as np
from PIL import Image

SCHEMA_VERSION = 2
STD_CELL = (96, 96)
STD_FOOT = (48, 92)
WIDE_CELL = (128, 96)
WIDE_FOOT = (64, 92)
TARGET_BODY_H = 75
BODY_H_TOLERANCE = 3
GRIP_CLASSES = ("chest", "forward")
GRIP_VARIANTS = ("grip_chest", "grip_forward")
OUTLINE = (24, 18, 30)
OUTLINE_HEX = "#18121e"

# Minimum connected marker pixels. Anything smaller is anti-alias dust.
_MIN_MARKER_PX = 4
_WARM_SKIN = (224, 176, 144)
_HEX_COLOR = re.compile(r"#([0-9a-fA-F]{6})")

# Cascade: cyan, then lime, then yellow, then magenta. Hue windows do not overlap.
_MARKERS = (
    {
        "name": "pure bright cyan",
        "rgb": (0, 255, 255),
        "words": ("cyan", "teal", "aqua", "aquamarine", "turquoise", "青", "蓝绿", "水蓝"),
        "hue": (150.0, 205.0),
    },
    {
        "name": "pure bright lime green",
        "rgb": (0, 255, 0),
        "words": ("lime", "chartreuse", "green", "绿"),
        "hue": (72.0, 145.0),
    },
    {
        "name": "pure bright yellow",
        "rgb": (255, 255, 0),
        "words": ("yellow", "gold", "amber", "黄"),
        "hue": (40.0, 68.0),
    },
    {
        "name": "pure bright magenta",
        "rgb": (255, 0, 255),
        "words": ("magenta", "fuchsia", "品红", "洋红"),
        "hue": (285.0, 330.0),
    },
)

__all__ = [
    "SCHEMA_VERSION",
    "STD_CELL",
    "STD_FOOT",
    "WIDE_CELL",
    "WIDE_FOOT",
    "TARGET_BODY_H",
    "BODY_H_TOLERANCE",
    "GRIP_CLASSES",
    "GRIP_VARIANTS",
    "OUTLINE",
    "OUTLINE_HEX",
    "choose_marker_color",
    "detect_and_erase_marker",
    "normalize_cell",
    "check_body_connectivity",
]


def choose_marker_color(description_or_palette) -> tuple[str, tuple[int, int, int]]:
    """Pick a fist marker that is not already a color of this character.

    The default is pure cyan ``#00FFFF``. Cyan / teal / aqua / turquoise (and
    青 / 蓝绿 / 水蓝) switch the marker to pure lime. If lime clashes as well,
    the marker becomes pure yellow, then pure magenta.
    """
    texts: list[str] = []
    colors: list[tuple[int, int, int]] = []
    _collect_palette(description_or_palette, texts, colors, set())
    scanned = "\n".join(texts)
    last = len(_MARKERS) - 1
    for index, family in enumerate(_MARKERS):
        if index == last or not _family_clashes(scanned, colors, family):
            return family["name"], family["rgb"]
        scanned = _strip_words(scanned, family["words"])
    return _MARKERS[-1]["name"], _MARKERS[-1]["rgb"]


def detect_and_erase_marker(
    rgba: np.ndarray,
    marker_rgb: tuple[int, int, int],
    *,
    skin_rgb: tuple[int, int, int] | None = None,
    outline_rgb: tuple[int, int, int] = OUTLINE,
) -> tuple[np.ndarray, list[int] | None]:
    """Measure the fist marker and replace it with a clenched knuckle cluster.

    Detection uses RGB distance plus a tight HSV window so a slightly
    anti-aliased or model-blended marker still counts, while isolated 1px
    noise does not. The returned point is the integer centroid of the largest
    marker component in the upper-body / arm band.

    When no component has at least 4 pixels, the copy is left unchanged and
    the point is ``None`` so the caller can regenerate the frame.
    """
    source = _rgba(rgba)
    mask = _marker_mask(source, marker_rgb)
    chosen = _largest_marker(source, mask)
    if chosen is None:
        return source.copy(), None

    labels, label, ys, xs = chosen
    gx = int(np.rint(float(xs.mean())))
    gy = int(np.rint(float(ys.mean())))
    skin = skin_rgb if skin_rgb is not None else _infer_skin(source, mask, gx, gy, outline_rgb)
    area = int(xs.size)
    bbox_w = int(xs.max() - xs.min()) + 1
    bbox_h = int(ys.max() - ys.min()) + 1
    size = 4 if area >= 16 or (bbox_w >= 4 and bbox_h >= 4) else 3

    out = source.copy()
    out[mask] = 0
    _stamp_fist(out, gx, gy, skin, outline_rgb, size)
    return _binarize(out), [gx, gy]


def normalize_cell(
    rgba: np.ndarray,
    *,
    cell: tuple[int, int] = STD_CELL,
    foot: tuple[int, int] = STD_FOOT,
    target_h: int = TARGET_BODY_H,
    palette=None,
    outline_rgb: tuple[int, int, int] = OUTLINE,
    quantize_fn=None,
    grip_xy: tuple[int, int] | list[int] | None = None,
) -> tuple[np.ndarray, dict]:
    """Crop, scale, and plant a sprite so its feet sit on ``foot``.

    Opaque height becomes ``target_h`` (75 by default) with the aspect ratio
    kept. Downscales use box sampling; upscales and exact copies use nearest.
    The foot column — the median of the lower body, as in ``banana_sprites`` —
    lands on ``foot[0]`` and the lowest opaque row lands on ``foot[1]``.

    ``grip_xy`` is a source-image pixel. Its center is mapped with the same
    scale into the cell:

        local = (source - crop_origin + 0.5) * scaled_size / crop_size - 0.5
        cell_xy = round(paste + local)
    """
    source = _rgba(rgba)
    cell_w, cell_h = int(cell[0]), int(cell[1])
    foot_x, foot_y = int(foot[0]), int(foot[1])
    out = np.zeros((cell_h, cell_w, 4), dtype=np.uint8)
    info = {
        "cell": [cell_w, cell_h],
        "foot": [foot_x, foot_y],
        "body_h": 0,
        "body_top": None,
        "body_bottom": None,
        "anchor_x": foot_x,
        "crop": None,
        "scaled_size": [0, 0],
        "paste": [0, 0],
        "scale": 1.0,
        "grip": None,
    }
    solid = source[..., 3] >= 128
    if not solid.any():
        return out, info

    ys, xs = np.nonzero(solid)
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    crop = _binarize(source[y0:y1 + 1, x0:x1 + 1])
    src_h, src_w = int(crop.shape[0]), int(crop.shape[1])
    out_w, out_h = _scaled_size(src_w, src_h, cell_w, cell_h, foot_y, int(target_h))
    scaled = _resample(crop, out_w, out_h)
    scaled = _apply_palette(scaled, palette, quantize_fn)
    scaled = _recolor_outline(scaled, outline_rgb)

    anchor = _foot_column(scaled)
    span = _opaque_span(scaled)
    if span is None:
        info["crop"] = [x0, y0, x1, y1]
        info["scaled_size"] = [out_w, out_h]
        return out, info
    top, bottom = span
    paste_x = int(foot_x - anchor)
    paste_y = int(foot_y - bottom)
    _blit(out, scaled, paste_x, paste_y)

    placed = _opaque_span(out)
    placed_anchor = _foot_column(out) if placed is not None else foot_x
    if placed is not None:
        nudge_x = int(foot_x - placed_anchor)
        nudge_y = int(foot_y - placed[1])
        if nudge_x or nudge_y:
            out = _shift(out, nudge_x, nudge_y)
            paste_x += nudge_x
            paste_y += nudge_y
    out = _binarize(out)

    placed = _opaque_span(out)
    if placed is not None:
        info["body_top"], info["body_bottom"] = placed
        info["body_h"] = int(placed[1] - placed[0] + 1)
        info["anchor_x"] = int(_foot_column(out))
    info["crop"] = [x0, y0, x1, y1]
    info["scaled_size"] = [int(scaled.shape[1]), int(scaled.shape[0])]
    info["paste"] = [int(paste_x), int(paste_y)]
    info["scale"] = float(info["scaled_size"][1]) / float(src_h) if src_h else 1.0
    if grip_xy is not None:
        info["grip"] = _map_grip(
            grip_xy,
            x0,
            y0,
            src_w,
            src_h,
            info["scaled_size"][0],
            info["scaled_size"][1],
            paste_x,
            paste_y,
        )
    return out, info


def check_body_connectivity(rgba: np.ndarray, *, min_fragment_px: int = 3) -> dict:
    """Flag opaque islands that are not part of the main body.

    Components are 8-connected (``cv2.connectedComponents`` when OpenCV is
    installed, otherwise a NumPy BFS). A component other than the largest one
    is detached when it has at least ``min_fragment_px`` pixels — enough to
    catch a floating claw or a weapon tip that never joined the hand.
    """
    source = _rgba(rgba)
    mask = source[..., 3] == 255
    labels = _connected_labels(mask)
    count = int(labels.max()) if labels.size else 0
    if count <= 0:
        return {"connected": True, "component_count": 0, "detached_components": []}

    pieces: list[tuple[int, int]] = []
    for label in range(1, count + 1):
        area = int(np.count_nonzero(labels == label))
        if area:
            pieces.append((area, label))
    if not pieces:
        return {"connected": True, "component_count": 0, "detached_components": []}
    pieces.sort(key=lambda item: item[0], reverse=True)
    main = pieces[0][1]
    detached = []
    for area, label in pieces:
        if label == main or area < int(min_fragment_px):
            continue
        ys, xs = np.nonzero(labels == label)
        x = int(xs.min())
        y = int(ys.min())
        detached.append({
            "area": int(area),
            "bbox": [x, y, int(xs.max() - x + 1), int(ys.max() - y + 1)],
            "centroid": [int(np.rint(float(xs.mean()))), int(np.rint(float(ys.mean())))],
        })
    return {
        "connected": not detached,
        "component_count": int(len(pieces)),
        "detached_components": detached,
    }


# ---------------------------------------------------------------- markers


def _collect_palette(value, texts: list[str], colors: list[tuple[int, int, int]], seen: set[int]) -> None:
    if isinstance(value, str):
        texts.append(value)
        for match in _HEX_COLOR.findall(value):
            colors.append(tuple(int(match[index:index + 2], 16) for index in (0, 2, 4)))
        return
    if value is None or isinstance(value, (bool, int, float)):
        return
    marker = id(value)
    if marker in seen:
        return
    seen.add(marker)
    if _is_rgb(value):
        colors.append((int(value[0]), int(value[1]), int(value[2])))
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str):
                texts.append(key)
            _collect_palette(item, texts, colors, seen)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _collect_palette(item, texts, colors, seen)
        return
    if hasattr(value, "hex_colors"):
        _collect_palette(list(value.hex_colors), texts, colors, seen)
        return
    if hasattr(value, "colors"):
        _collect_palette(list(value.colors), texts, colors, seen)


def _is_rgb(value) -> bool:
    if isinstance(value, (str, bytes)) or not isinstance(value, (list, tuple)) or len(value) < 3:
        return False
    return all(
        isinstance(part, (int, float)) and not isinstance(part, bool) and 0 <= float(part) <= 255
        for part in value[:3]
    )


def _contains_word(text: str, word: str) -> bool:
    if word.isascii():
        return re.search(
            rf"(?<![A-Za-z0-9]){re.escape(word)}(?![A-Za-z0-9])",
            text,
            flags=re.IGNORECASE,
        ) is not None
    return word in text


def _strip_words(text: str, words: tuple[str, ...]) -> str:
    out = text
    for word in sorted(words, key=len, reverse=True):
        if word.isascii():
            out = re.sub(
                rf"(?<![A-Za-z0-9]){re.escape(word)}(?![A-Za-z0-9])",
                " ",
                out,
                flags=re.IGNORECASE,
            )
        else:
            out = out.replace(word, " ")
    return out


def _hsv_pixel(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
    red, green, blue = (channel / 255.0 for channel in rgb)
    peak = max(red, green, blue)
    floor = min(red, green, blue)
    span = peak - floor
    if span <= 1e-6:
        hue = 0.0
    elif peak == red:
        hue = 60.0 * (((green - blue) / span) % 6.0)
    elif peak == green:
        hue = 60.0 * (((blue - red) / span) + 2.0)
    else:
        hue = 60.0 * (((red - green) / span) + 4.0)
    saturation = 0.0 if peak <= 1e-6 else span / peak
    return hue % 360.0, saturation, peak


def _family_hit_by_color(rgb: tuple[int, int, int], family: dict) -> bool:
    hue, saturation, value = _hsv_pixel(rgb)
    low, high = family["hue"]
    if saturation >= 0.28 and value >= 0.22 and low <= hue <= high:
        return True
    target = family["rgb"]
    distance = sum((int(channel) - int(goal)) ** 2 for channel, goal in zip(rgb, target))
    return distance <= 70 * 70


def _family_clashes(text: str, colors: list[tuple[int, int, int]], family: dict) -> bool:
    if any(_contains_word(text, word) for word in family["words"]):
        return True
    return any(_family_hit_by_color(color, family) for color in colors)


def _marker_mask(rgba: np.ndarray, marker_rgb: tuple[int, int, int]) -> np.ndarray:
    """True on visible pixels that read as the marker, including soft edges."""
    rgb = rgba[..., :3].astype(np.int32)
    target = np.array(marker_rgb, dtype=np.int32)
    distance = np.sqrt(np.sum((rgb - target) ** 2, axis=-1))
    hue, saturation, value = _hsv_image(rgba[..., :3])
    marker_hue = _hsv_pixel(tuple(int(channel) for channel in marker_rgb))[0]
    delta = np.abs(hue - marker_hue)
    delta = np.minimum(delta, 360.0 - delta)
    color_hit = (distance <= 88.0) | ((delta <= 24.0) & (saturation >= 0.32) & (value >= 0.26))
    return (rgba[..., 3] > 0) & color_hit


def _hsv_image(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    arr = rgb.astype(np.float32) / 255.0
    red, green, blue = arr[..., 0], arr[..., 1], arr[..., 2]
    peak = np.maximum(np.maximum(red, green), blue)
    floor = np.minimum(np.minimum(red, green), blue)
    span = peak - floor
    hue = np.zeros_like(peak)
    usable = span > 1e-6
    red_peak = usable & (peak == red)
    hue[red_peak] = np.mod((green[red_peak] - blue[red_peak]) / span[red_peak], 6.0) * 60.0
    green_peak = usable & (peak == green) & ~red_peak
    hue[green_peak] = ((blue[green_peak] - red[green_peak]) / span[green_peak] + 2.0) * 60.0
    blue_peak = usable & ~red_peak & ~(peak == green)
    hue[blue_peak] = ((red[blue_peak] - green[blue_peak]) / span[blue_peak] + 4.0) * 60.0
    saturation = np.where(peak <= 1e-6, 0.0, span / np.maximum(peak, 1e-6))
    return np.mod(hue, 360.0), saturation, peak


def _largest_marker(rgba: np.ndarray, mask: np.ndarray):
    """Largest 8-connected marker blob of at least 4px whose centroid is in the upper body."""
    labels = _connected_labels(mask)
    count = int(labels.max()) if labels.size else 0
    if count <= 0:
        return None
    body = (rgba[..., 3] > 0) & ~mask
    if body.any():
        rows = np.nonzero(body)[0]
        top, bottom = int(rows.min()), int(rows.max())
    else:
        top, bottom = 0, rgba.shape[0] - 1
    band_limit = top + int(round((bottom - top + 1) * 0.75))
    best = None
    best_area = 0
    for label in range(1, count + 1):
        ys, xs = np.nonzero(labels == label)
        area = int(xs.size)
        if area < _MIN_MARKER_PX:
            continue
        centroid_y = float(ys.mean())
        if centroid_y > band_limit:
            continue
        if area > best_area:
            best_area = area
            best = (labels, label, ys, xs)
    return best


def _infer_skin(
    rgba: np.ndarray,
    marker_mask: np.ndarray,
    gx: int,
    gy: int,
    outline_rgb: tuple[int, int, int],
) -> tuple[int, int, int]:
    """Median warm color next to the fist, or a fallback peach."""
    rgb = rgba[..., :3].astype(np.int32)
    outline = np.array(outline_rgb, dtype=np.int32)
    outline_distance = np.sqrt(np.sum((rgb - outline) ** 2, axis=-1))
    red, green, blue = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    warm = (
        (rgba[..., 3] == 255)
        & ~marker_mask
        & (outline_distance > 28)
        & (red > 120)
        & (red + 8 >= green)
        & (green + 8 >= blue)
        & ((red - blue) > 20)
    )
    height, width = rgba.shape[:2]
    local = np.zeros_like(warm)
    y0, y1 = max(0, gy - 16), min(height, gy + 17)
    x0, x1 = max(0, gx - 20), min(width, gx + 21)
    local[y0:y1, x0:x1] = warm[y0:y1, x0:x1]
    chosen = local if local.any() else warm
    if not chosen.any():
        return _WARM_SKIN
    median = np.median(rgba[chosen][:, :3], axis=0)
    return tuple(int(channel) for channel in median)


def _stamp_fist(
    arr: np.ndarray,
    gx: int,
    gy: int,
    skin: tuple[int, int, int],
    outline: tuple[int, int, int],
    size: int,
) -> None:
    """A 3×3 or 4×4 knuckle cluster centered so ``(gx, gy)`` is skin."""
    if size >= 4:
        origin_x, origin_y = gx - 1, gy - 1
        for dy in range(4):
            for dx in range(4):
                edge = dx in (0, 3) or dy in (0, 3)
                _put(arr, origin_x + dx, origin_y + dy, outline if edge else skin)
        return
    for dy in range(-1, 2):
        for dx in range(-1, 2):
            skin_pixel = (dx, dy) in {(0, 0), (1, 0)}
            _put(arr, gx + dx, gy + dy, skin if skin_pixel else outline)


def _put(arr: np.ndarray, x: int, y: int, rgb: tuple[int, int, int]) -> None:
    if 0 <= x < arr.shape[1] and 0 <= y < arr.shape[0]:
        arr[y, x, 0] = int(rgb[0])
        arr[y, x, 1] = int(rgb[1])
        arr[y, x, 2] = int(rgb[2])
        arr[y, x, 3] = 255


# ---------------------------------------------------------------- planting


def _scaled_size(src_w: int, src_h: int, cell_w: int, cell_h: int, foot_y: int, target_h: int) -> tuple[int, int]:
    max_w = max(1, cell_w - 2)
    max_h = max(1, min(int(target_h), foot_y + 1, cell_h))
    out_h = max(1, min(int(target_h), max_h))
    out_w = max(1, int(round(src_w * out_h / max(1, src_h))))
    if out_w > max_w:
        out_w = max_w
        out_h = max(1, int(round(src_h * out_w / max(1, src_w))))
    if out_h > max_h:
        out_h = max_h
        out_w = max(1, min(max_w, int(round(src_w * out_h / max(1, src_h)))))
    return out_w, out_h


def _resample(crop: np.ndarray, out_w: int, out_h: int) -> np.ndarray:
    src_h, src_w = crop.shape[:2]
    if out_w == src_w and out_h == src_h:
        return _binarize(crop)
    if out_w <= src_w and out_h <= src_h:
        scaled = _scale_box(crop, (out_w, out_h))
        if _opaque_height(scaled) == out_h:
            return scaled
    return _scale_nearest(crop, (out_w, out_h))


def _scale_box(rgba: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """Area-average like ``banana_sprites._scale_binary``, then force binary alpha."""
    width, height = size
    src = rgba.astype(np.float32)
    alpha = src[..., 3:4] / 255.0
    premul = np.concatenate([src[..., :3] * alpha, src[..., 3:4]], axis=2)
    small = np.asarray(
        Image.fromarray(np.clip(np.rint(premul), 0, 255).astype(np.uint8), "RGBA").resize(
            (width, height),
            Image.Resampling.BOX,
        ),
        dtype=np.float32,
    )
    cover = small[..., 3] / 255.0
    rgb = np.where(cover[..., None] > 1e-3, small[..., :3] / np.maximum(cover[..., None], 1e-3), 0.0)
    solid = cover >= 0.28
    out = np.zeros((height, width, 4), dtype=np.uint8)
    out[solid, :3] = np.clip(np.rint(rgb[solid]), 0, 255).astype(np.uint8)
    out[solid, 3] = 255
    return out


def _scale_nearest(rgba: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    width, height = size
    src_h, src_w = rgba.shape[:2]
    rows = np.clip(np.floor((np.arange(height) + 0.5) * src_h / height).astype(np.int32), 0, src_h - 1)
    cols = np.clip(np.floor((np.arange(width) + 0.5) * src_w / width).astype(np.int32), 0, src_w - 1)
    return _binarize(rgba[rows][:, cols])


def _apply_palette(arr: np.ndarray, palette, quantize_fn) -> np.ndarray:
    if quantize_fn is None and palette is None:
        return arr
    if quantize_fn is not None:
        if palette is not None:
            try:
                result = quantize_fn(arr, palette)
            except TypeError:
                result = quantize_fn(arr)
        else:
            result = quantize_fn(arr)
        result = np.asarray(result)
        if result.shape[:2] != arr.shape[:2]:
            raise ValueError("quantize_fn must keep the sprite width and height")
        out = np.zeros_like(arr)
        if result.ndim >= 3 and result.shape[-1] >= 4:
            out[..., :4] = result[..., :4]
        elif result.ndim >= 3 and result.shape[-1] >= 3:
            out[..., :3] = result[..., :3]
            out[..., 3] = arr[..., 3]
        else:
            raise ValueError("quantize_fn must return an RGB or RGBA image")
        return _binarize(out)
    colors = _palette_colors(palette)
    if not colors:
        return arr
    return _snap_nearest(arr, colors)


def _palette_colors(palette) -> list[tuple[int, int, int]]:
    texts: list[str] = []
    colors: list[tuple[int, int, int]] = []
    _collect_palette(palette, texts, colors, set())
    unique: list[tuple[int, int, int]] = []
    for color in colors:
        if color not in unique:
            unique.append(color)
    return unique


def _snap_nearest(arr: np.ndarray, colors: list[tuple[int, int, int]]) -> np.ndarray:
    out = arr.copy()
    solid = out[..., 3] == 255
    if not solid.any():
        return out
    table = np.array(colors, dtype=np.int32)
    flat = out[..., :3].astype(np.int32)[solid]
    distance = ((flat[:, None, :] - table[None, :, :]) ** 2).sum(axis=2)
    picked = table[distance.argmin(axis=1)]
    out[solid, :3] = picked.astype(np.uint8)
    return out


def _recolor_outline(arr: np.ndarray, outline_rgb: tuple[int, int, int]) -> np.ndarray:
    """Paint a 1px 4-connected silhouette without changing the alpha mask."""
    solid = arr[..., 3] == 255
    if not solid.any():
        return arr
    padded = np.pad(solid, 1, constant_values=False)
    enclosed = padded[:-2, 1:-1] & padded[2:, 1:-1] & padded[1:-1, :-2] & padded[1:-1, 2:]
    boundary = solid & ~enclosed
    out = arr.copy()
    out[boundary, 0] = int(outline_rgb[0])
    out[boundary, 1] = int(outline_rgb[1])
    out[boundary, 2] = int(outline_rgb[2])
    out[boundary, 3] = 255
    return out


def _map_grip(grip_xy, x0, y0, src_w, src_h, scaled_w, scaled_h, paste_x, paste_y) -> list[int]:
    gx = int(round(paste_x + (float(grip_xy[0]) - x0 + 0.5) * scaled_w / src_w - 0.5))
    gy = int(round(paste_y + (float(grip_xy[1]) - y0 + 0.5) * scaled_h / src_h - 0.5))
    return [gx, gy]


def _foot_column(arr: np.ndarray) -> int:
    """Median x of the lower 18% of the body — the feet, not a forward weapon."""
    mask = arr[..., 3] == 255
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return int(arr.shape[1] // 2)
    top = int(ys.min())
    height = int(ys.max()) - top + 1
    band = ys >= top + int(height * 0.82)
    chosen = xs[band] if band.any() else xs
    return int(round(float(np.median(chosen))))


def _opaque_span(arr: np.ndarray) -> tuple[int, int] | None:
    ys = np.nonzero(arr[..., 3] == 255)[0]
    if len(ys) == 0:
        return None
    return int(ys.min()), int(ys.max())


def _opaque_height(arr: np.ndarray) -> int:
    span = _opaque_span(arr)
    if span is None:
        return 0
    return int(span[1] - span[0] + 1)


def _blit(dest: np.ndarray, src: np.ndarray, x: int, y: int) -> None:
    dest_h, dest_w = dest.shape[:2]
    src_h, src_w = src.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(dest_w, x + src_w), min(dest_h, y + src_h)
    if x1 <= x0 or y1 <= y0:
        return
    dest[y0:y1, x0:x1] = src[y0 - y:y0 - y + (y1 - y0), x0 - x:x0 - x + (x1 - x0)]


def _shift(arr: np.ndarray, dx: int, dy: int) -> np.ndarray:
    if dx == 0 and dy == 0:
        return arr
    out = np.zeros_like(arr)
    y_src = slice(max(0, -dy), arr.shape[0] - max(0, dy))
    y_dst = slice(max(0, dy), arr.shape[0] - max(0, -dy))
    x_src = slice(max(0, -dx), arr.shape[1] - max(0, dx))
    x_dst = slice(max(0, dx), arr.shape[1] - max(0, -dx))
    out[y_dst, x_dst] = arr[y_src, x_src]
    return out


def _rgba(image: np.ndarray) -> np.ndarray:
    arr = np.asarray(image)
    if arr.ndim != 3 or arr.shape[2] < 4:
        raise ValueError("expected an RGBA image")
    return np.array(arr[..., :4], dtype=np.uint8, copy=True)


def _binarize(arr: np.ndarray) -> np.ndarray:
    out = np.array(arr[..., :4], dtype=np.uint8, copy=True)
    solid = out[..., 3] >= 128
    alpha = np.zeros(out.shape[:2], dtype=np.uint8)
    alpha[solid] = 255
    out[..., 3] = alpha
    out[~solid, :3] = 0
    return out


# ---------------------------------------------------------------- components


def _connected_labels(mask: np.ndarray) -> np.ndarray:
    """8-connected labels. Background is 0. Falls back to BFS without OpenCV."""
    binary = np.ascontiguousarray(mask, dtype=np.uint8)
    try:
        import cv2
        _count, labels = cv2.connectedComponents(binary, connectivity=8)
        return labels
    except ImportError:
        return _bfs_labels(binary.astype(bool))


def _bfs_labels(mask: np.ndarray) -> np.ndarray:
    height, width = mask.shape
    labels = np.zeros((height, width), dtype=np.int32)
    current = 0
    ys, xs = np.nonzero(mask)
    unseen = mask.copy()
    for y, x in zip(ys.tolist(), xs.tolist()):
        if not unseen[y, x]:
            continue
        current += 1
        queue: deque[tuple[int, int]] = deque([(y, x)])
        unseen[y, x] = False
        labels[y, x] = current
        while queue:
            cy, cx = queue.popleft()
            for ny in range(max(0, cy - 1), min(height, cy + 2)):
                for nx in range(max(0, cx - 1), min(width, cx + 2)):
                    if unseen[ny, nx]:
                        unseen[ny, nx] = False
                        labels[ny, nx] = current
                        queue.append((ny, nx))
    return labels
