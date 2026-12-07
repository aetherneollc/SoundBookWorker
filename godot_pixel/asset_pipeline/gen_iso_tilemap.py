#!/usr/bin/env python3
"""Red Alert isometric wasteland plate and 6-direction unit sheets.

The flat-shaded cube tilemap is gone. ``iso_wasteland_stronghold`` is an
isometric RTS plate from ``siliconflow_client.flux_or_kolors`` (Kolors when
FLUX is unavailable), pixelized onto the apocalypse palette. Convoy routes are
fit to the open asphalt so they never cross buildings.
"""

from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import math
import sys
from collections import deque
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from gen_iso_maps import (  # noqa: E402
    WASTELAND_CANDIDATES,
    WASTELAND_NEGATIVE,
    WASTELAND_PROMPT,
    fetch_iso_raw,
)
from pixelize import Palette, _box_rgba, _fit_cover, load_palette, pixelize, quantize  # noqa: E402

ROOT = PIPELINE.parent
SCENES_LIB = ROOT / "library" / "scenes"
ISO_UNITS_DIR = ROOT / "library" / "vehicles" / "iso_units"
DEBUG_DIR = ROOT / "output" / "iso_debug"
CANDIDATE_DIR = DEBUG_DIR / "candidates"
SCENE_ID = "iso_wasteland_stronghold"
SCENE_SIZE = (640, 360)
CREATED_AT = "2026-12-06T05:10:00Z"

UNIT_CACHE = PIPELINE / ".cache" / "vehicles_v7"
UNIT_DIRS = ("NE", "SE", "SW", "NW", "N", "S")
TANK_CELL = (42, 30)
HUMVEE_CELL = (36, 26)
UNIT_COLORS = 36
UNIT_OUTLINE = "#141820"
UNIT_WORK = 512  # cutouts run at this size; the sprites end up ~40 px wide

_TANK_DESC = "weathered olive-drab heavy main battle tank with twin caterpillar treads, rear engine deck louvers and exhausts, turret cannon"
_HUMVEE_DESC = (
    "weathered sand-tan armored military 4x4 Humvee gun-truck with four big off-road tires, "
    "rear tailgate with spare tire, roof .50 cal machine-gun turret"
)
_DRONE_PROMPT = (
    "High-angle drone photo following directly BEHIND ONE {desc} as it drives straight AWAY from the camera toward the top of the frame, "
    "we only see its rear end and roof, perfectly symmetrical rear view from above, gun pointing forward away from camera. "
    "Isolated on pure solid bright #00FF00 chroma green screen, ZERO ground, ZERO shadow, ZERO text."
)
_ZH_TANK_PROMPT = (
    "红色警戒2即时战略游戏单位渲染图，一辆做旧橄榄绿重型主战坦克，两条履带，车尾发动机散热格栅和排气管，炮塔长炮管，"
    "从车辆正后方45度高角度俯视，车尾朝向镜头，车辆笔直驶向画面上方远离镜头，只看到车尾和车顶，左右完全对称，炮管指向画面上方。"
    "纯亮绿色#00FF00绿幕背景，无地面，无阴影，无文字。"
)
_DRONE_NEGATIVE = (
    "front view, headlights, grille facing camera, gun pointing at camera, side view, landscape, scenery, grass, trees, "
    "cast shadow, text, watermark, multiple vehicles, cropped"
)

# Kolors ignores "green screen" for military vehicles (it paints sand, grass or rubble) and
# refuses true rear views of a tank, so every raw is cut out along a hull polygon measured on
# that exact cached photo (raw 1024 px coordinates). ``facing`` is what the model actually drew.
UNIT_RAWS = {
    "iso_tank_s": {
        "prompt": _ZH_TANK_PROMPT, "negative": _DRONE_NEGATIVE, "seed": 4202,
        "facing": "S",
        "poly": [(289, 47), (735, 47), (782, 125), (782, 391), (821, 469), (821, 813), (188, 813), (184, 625), (211, 469),
                 (250, 391), (250, 125)],
    },
    "iso_tank_sw": {
        "prompt": _DRONE_PROMPT.format(desc=_TANK_DESC), "negative": _DRONE_NEGATIVE, "seed": 4101,
        "facing": "SW",
        "poly": [(102, 625), (109, 578), (188, 500), (320, 391), (336, 313), (399, 188), (516, 156), (704, 149),
                 (813, 211), (915, 297), (922, 414), (883, 469), (594, 813), (469, 782), (235, 711)],
    },
    "iso_humvee_s": {
        "prompt": _DRONE_PROMPT.format(desc=_HUMVEE_DESC), "negative": _DRONE_NEGATIVE, "seed": 4303,
        "facing": "S",
        "poly": [(375, 122), (625, 122), (657, 164), (657, 391), (688, 410), (685, 469), (664, 485), (675, 625),
                 (682, 769), (619, 774), (613, 735), (381, 735), (372, 769), (306, 769), (305, 641), (313, 500),
                 (297, 469), (297, 410), (352, 391), (352, 164)],
    },
    "iso_humvee_ne_rear": {
        "prompt": _DRONE_PROMPT.format(desc=_HUMVEE_DESC), "negative": _DRONE_NEGATIVE, "seed": 4101,
        "facing": "NE",
        "poly": [(125, 555), (125, 469), (164, 403), (281, 356), (313, 281), (399, 195), (469, 161), (641, 166),
                 (735, 200), (821, 242), (875, 297), (879, 383), (857, 438), (857, 516), (829, 563), (735, 602),
                 (722, 704), (625, 735), (618, 836), (563, 863), (500, 844), (477, 782), (375, 750), (203, 688),
                 (149, 649)],
    },
    "iso_humvee_ne": {
        "prompt": (
            "Isometric 45-degree RTS game unit sprite photograph of ONE sand-tan armored tactical 4x4 Humvee turret truck angled away "
            "up-right toward top-right corner (rear spare wheel & pickup bed facing us, pointing NE), crisp top-down isometric perspective "
            "like Red Alert 2. Isolated on pure solid bright #00FF00 green screen, ZERO ground, ZERO shadow, ZERO text."
        ),
        "negative": "ground, road, desert, cast shadow, text, watermark, multiple vehicles", "seed": 9158,
        "facing": "SW", "green_key": True,
        "poly": [(47, 586), (63, 453), (149, 391), (156, 289), (274, 235), (375, 188), (375, 117), (469, 102), (672, 86),
                 (875, 94), (961, 141), (977, 313), (954, 391), (946, 641), (907, 672), (797, 664), (672, 719), (641, 844),
                 (547, 883), (469, 860), (422, 750), (375, 711), (266, 750), (235, 782), (141, 782), (78, 735), (63, 657)],
    },
}

# Column -> (raw, transform). ``rot180`` turns a near-overhead front view into the matching
# rear view; ``sym`` deskews the long axis to vertical and mirrors one half so the unit runs
# dead straight along a vertical highway lane; ``rotN``/``squashF`` turn that overhead view to
# a diagonal heading and foreshorten it to the isometric camera.
UNIT_VIEWS = {
    "tank": {
        "NE": ("iso_tank_s", ("sym", "rot135", "squash0.74")),
        "SE": ("iso_tank_sw", ("flip",)),
        "N": ("iso_tank_s", ("sym", "rot180")),
        "S": ("iso_tank_s", ("sym",)),
    },
    "humvee": {
        "NE": ("iso_humvee_ne_rear", ()),
        "SE": ("iso_humvee_ne", ("flip",)),
        "N": ("iso_humvee_s", ("sym", "rot180")),
        "S": ("iso_humvee_s", ("sym",)),
    },
}

# Luma -> paint ramp (dark to light) and how much of it replaces the photo colour, so every
# facing of a unit wears the same paint whatever camo the model happened to draw.
UNIT_PAINT = {
    "tank": ([(20, 24, 18), (48, 56, 32), (86, 98, 52), (132, 140, 82), (198, 198, 144)], 0.82),
    "humvee": ([(28, 24, 20), (90, 70, 44), (160, 128, 82), (214, 184, 130), (246, 232, 192)], 0.6),
}


def _unit_raw(name: str, force: bool = False) -> np.ndarray:
    from providers import siliconflow_client

    spec = UNIT_RAWS[name]
    path = UNIT_CACHE / f"{name}_raw.png"
    if force or not path.is_file():
        siliconflow_client.flux_or_kolors(spec["prompt"], negative=spec["negative"], size=(1024, 1024), seed=spec["seed"], out=path)
    with Image.open(path) as im:
        return np.asarray(im.convert("RGB")).copy()


def _fill_holes(mask: np.ndarray) -> np.ndarray:
    inv = (~mask).astype(np.uint8)
    n, labels = cv2.connectedComponents(inv, connectivity=4)
    border = set(np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]])).tolist())
    holes = np.isin(labels, [i for i in range(1, n) if i not in border])
    return mask | holes


def _unit_cutout(rgb: np.ndarray, poly, green_key: bool = False) -> np.ndarray:
    """GrabCut seeded by the measured hull polygon; returns RGBA at ``UNIT_WORK`` px."""
    h, w = rgb.shape[:2]
    scale = UNIT_WORK / max(h, w)
    small = cv2.resize(rgb, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    sh, sw = small.shape[:2]
    hull = np.zeros((sh, sw), np.uint8)
    cv2.fillPoly(hull, [np.round(np.asarray(poly, np.float32) * scale).astype(np.int32)], 1)
    band = max(3, round(UNIT_WORK * 0.018))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * band + 1, 2 * band + 1))
    gc = np.full((sh, sw), cv2.GC_BGD, np.uint8)
    gc[cv2.dilate(hull, kernel) > 0] = cv2.GC_PR_BGD
    gc[hull > 0] = cv2.GC_PR_FGD
    gc[cv2.erode(hull, kernel) > 0] = cv2.GC_FGD
    bgd, fgd = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
    cv2.setRNGSeed(0)
    cv2.grabCut(cv2.cvtColor(small, cv2.COLOR_RGB2BGR), gc, None, bgd, fgd, 6, cv2.GC_INIT_WITH_MASK)
    fg = ((gc == cv2.GC_FGD) | (gc == cv2.GC_PR_FGD)).astype(np.uint8)
    if green_key:
        r, g, b = (small[..., i].astype(np.int16) for i in range(3))
        fg[(g > 90) & (g - r > 24) & (g - b > 24)] = 0
    fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(fg)
    if n > 1:
        fg = (labels == 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))).astype(np.uint8)
    keep = _fill_holes(fg > 0)
    rgba = np.zeros((sh, sw, 4), np.uint8)
    rgba[..., :3] = small
    rgba[..., 3] = np.where(keep, 255, 0)
    return rgba


def _crop_alpha(rgba: np.ndarray) -> np.ndarray:
    ys, xs = np.nonzero(rgba[..., 3] > 0)
    return rgba[ys.min(): ys.max() + 1, xs.min(): xs.max() + 1]


def _deskew_vertical(rgba: np.ndarray) -> np.ndarray:
    """Rotate so the mask's long axis is exactly vertical, then mirror the left half onto the right."""
    alpha = rgba[..., 3] > 0
    ys, xs = np.nonzero(alpha)
    cov = np.cov(np.stack([xs, ys]).astype(np.float64))
    vals, vecs = np.linalg.eigh(cov)
    vx, vy = vecs[:, int(np.argmax(vals))]
    tilt = math.degrees(math.atan2(vx, vy))
    if tilt > 90:
        tilt -= 180
    elif tilt < -90:
        tilt += 180
    pad = max(rgba.shape[:2]) // 4
    padded = np.pad(rgba, ((pad, pad), (pad, pad), (0, 0)))
    cx, cy = float(xs.mean() + pad), float(ys.mean() + pad)
    rot = cv2.getRotationMatrix2D((cx, cy), -tilt, 1.0)
    turned = cv2.warpAffine(padded, rot, (padded.shape[1], padded.shape[0]), flags=cv2.INTER_LINEAR, borderValue=(0, 0, 0, 0))
    turned[..., 3] = np.where(turned[..., 3] >= 128, 255, 0)
    turned = _crop_alpha(turned)
    w = turned.shape[1]
    half = (w + 1) // 2
    out = turned.copy()
    out[:, w - half:] = turned[:, :half][:, ::-1]
    return out


def _rotate_squash(rgba: np.ndarray, degrees: float, squash: float) -> np.ndarray:
    """Rotate counter-clockwise on screen, then shrink vertically for the isometric camera."""
    h, w = rgba.shape[:2]
    side = int(math.ceil(math.hypot(h, w))) + 4
    canvas = np.zeros((side, side, 4), np.uint8)
    y0, x0 = (side - h) // 2, (side - w) // 2
    canvas[y0:y0 + h, x0:x0 + w] = rgba
    rot = cv2.getRotationMatrix2D((side / 2, side / 2), degrees, 1.0)
    rot[1] *= squash
    turned = cv2.warpAffine(canvas, rot, (side, side), flags=cv2.INTER_LINEAR, borderValue=(0, 0, 0, 0))
    turned[..., 3] = np.where(turned[..., 3] >= 128, 255, 0)
    return _crop_alpha(turned)


def _paint(rgba: np.ndarray, kind: str) -> np.ndarray:
    """Gradient-map luma onto the unit's paint ramp, stretched to the 2-98% luma range."""
    stops, mix = UNIT_PAINT[kind]
    rgb = rgba[..., :3].astype(np.float32)
    luma = rgb @ np.array([0.299, 0.587, 0.114], np.float32)
    opaque = rgba[..., 3] > 0
    lo, hi = np.percentile(luma[opaque], [2, 98])
    t = np.clip((luma - lo) / max(1.0, hi - lo), 0.0, 1.0) * (len(stops) - 1)
    ramp = np.asarray(stops, np.float32)
    i0 = np.minimum(t.astype(np.int32), len(stops) - 2)
    frac = (t - i0)[..., None]
    mapped = ramp[i0] * (1.0 - frac) + ramp[i0 + 1] * frac
    out = rgba.copy()
    out[..., :3] = np.clip(mapped * mix + rgb * (1.0 - mix) + 0.5, 0, 255).astype(np.uint8)
    return out


def _unit_views(kind: str, force: bool = False) -> dict[str, np.ndarray]:
    cutouts: dict[str, np.ndarray] = {}
    views: dict[str, np.ndarray] = {}
    for direction, (raw_name, ops) in UNIT_VIEWS[kind].items():
        spec = UNIT_RAWS[raw_name]
        if raw_name not in cutouts:
            cutouts[raw_name] = _paint(_unit_cutout(_unit_raw(raw_name, force=force), spec["poly"], spec.get("green_key", False)), kind)
        rgba = _crop_alpha(cutouts[raw_name])
        for op in ops:
            if op == "flip":
                rgba = rgba[:, ::-1]
            elif op == "rot180":
                rgba = rgba[::-1, ::-1]
            elif op == "sym":
                rgba = _deskew_vertical(rgba)
            elif op.startswith("rot"):
                rgba = _rotate_squash(np.ascontiguousarray(rgba), float(op[3:]), 1.0)
            elif op.startswith("squash"):
                rgba = _rotate_squash(np.ascontiguousarray(rgba), 0.0, float(op[6:]))
        views[direction] = np.ascontiguousarray(rgba)
    views["SW"] = np.ascontiguousarray(views["SE"][:, ::-1])
    views["NW"] = np.ascontiguousarray(views["NE"][:, ::-1])
    return views


def _unit_palette(views: dict[str, np.ndarray], cell: tuple[int, int], name: str) -> Palette:
    """One adaptive palette per unit so every facing shares the same paint."""
    samples = []
    for rgba in views.values():
        h, w = rgba.shape[:2]
        s = min(cell[0] * 3 / w, cell[1] * 3 / h)
        small = _box_rgba(rgba, (max(1, round(w * s)), max(1, round(h * s))))
        samples.append(small[small[..., 3] >= 128, :3])
    pixels = np.concatenate(samples)[None, :, :]
    q = Image.fromarray(pixels.astype(np.uint8), "RGB").quantize(colors=UNIT_COLORS - 1, method=Image.Quantize.MEDIANCUT)
    raw = q.getpalette() or []
    colors = [UNIT_OUTLINE]
    for i in range(0, (UNIT_COLORS - 1) * 3, 3):
        hexed = "#%02x%02x%02x" % tuple(raw[i:i + 3])
        if hexed not in colors:
            colors.append(hexed)
    return Palette(name, colors, roles={"outline": UNIT_OUTLINE})


def _thicken_thin(rgba: np.ndarray, px: float) -> np.ndarray:
    """Widen barrels and gun mounts narrower than one output pixel (``px`` work px) so they survive."""
    grow = max(1, round(px * 0.3))
    rgba = np.pad(rgba, ((grow, grow), (grow, grow), (0, 0)))
    alpha = (rgba[..., 3] > 0).astype(np.uint8)
    r = max(2, round(px * 0.6))
    body = cv2.morphologyEx(alpha, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1)))
    thin = (alpha > 0) & (body == 0)
    if int(thin.sum()) < 4:
        return _crop_alpha(rgba)
    ring = (cv2.dilate(thin.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * grow + 1, 2 * grow + 1))) > 0) & (alpha == 0)
    out = rgba.copy()
    out[ring, :3] = np.median(rgba[thin, :3], axis=0).astype(np.uint8)
    out[ring, 3] = 255
    return _crop_alpha(out)


def _pixel_unit(rgba: np.ndarray, cell: tuple[int, int], palette: Palette, mirror: bool) -> Image.Image:
    """Fit inside the cell with a 1 px border for the outline, then pixelize.

    Edge-preserving smoothing flattens camo speckle, the area downscale keeps the shading
    ramps, and a light unsharp restores panel edges before the palette snap.
    """
    cw, ch = cell
    h, w = rgba.shape[:2]
    rgba = _thicken_thin(rgba, max(w / (cw - 2), h / (ch - 2)))
    rgba = np.dstack([cv2.bilateralFilter(np.ascontiguousarray(rgba[..., :3]), 9, 36, 7), rgba[..., 3]])
    h, w = rgba.shape[:2]
    s = min((cw - 2) / w, (ch - 2) / h)
    fw, fh = max(1, round(w * s)), max(1, round(h * s))
    small = _box_rgba(np.ascontiguousarray(rgba), (fw, fh))
    shade = small[..., :3].astype(np.float32)
    small[..., :3] = np.clip(shade + 0.6 * (shade - cv2.GaussianBlur(shade, (0, 0), 0.8)), 0, 255).astype(np.uint8)
    canvas = np.zeros((ch, cw, 4), np.uint8)
    x0, y0 = (cw - fw) // 2, (ch - fh) // 2
    canvas[y0:y0 + fh, x0:x0 + fw] = small
    sprite = pixelize(
        Image.fromarray(canvas, "RGBA"), cell, palette, mode="prop", dither=False, outline=True, despeckle=True, alpha_threshold=72
    )
    if mirror:
        arr = np.asarray(sprite).copy()
        arr[:, cw - cw // 2:] = arr[:, : cw // 2][:, ::-1]
        sprite = Image.fromarray(arr, "RGBA")
    return sprite


def _make_iso_unit_sheet(kind: str, cell_w: int, cell_h: int, force: bool = False) -> Image.Image:
    """6-direction sheet [NE, SE, SW, NW, N, S] photo-pixelized from Kolors renders.

    Columns 0-3 are the 45-degree views (SW/NW are mirrors of SE/NE). Column 4 is
    straight north (barrel up) and column 5 straight south (barrel down), deskewed and
    mirrored so a vertical highway convoy does not slide on a diagonal sprite.
    """
    cell = (cell_w, cell_h)
    views = _unit_views(kind, force=force)
    palette = _unit_palette(views, cell, f"iso_{kind}")
    sheet = Image.new("RGBA", (cell_w * 6, cell_h), (0, 0, 0, 0))
    for i, direction in enumerate(UNIT_DIRS):
        frame = _pixel_unit(views[direction], cell, palette, mirror=direction in ("N", "S"))
        sheet.paste(frame, (i * cell_w, 0), frame)
    return sheet


def _roundi(value: float) -> int:
    return int(math.floor(value + 0.5)) if value >= 0 else int(math.ceil(value - 0.5))


def _trim_bars(rgba: np.ndarray) -> np.ndarray:
    """Drop a sky band or flat letterbox so the map fills the 16:9 crop."""
    rgb = rgba[..., :3]
    height, width = rgb.shape[:2]
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    sky = (hsv[:, :, 0] > 90) & (hsv[:, :, 0] < 140) & (hsv[:, :, 1] > 35) & (hsv[:, :, 2] > 70)
    row = sky.mean(axis=1)
    y0, y1 = 0, height
    if row[: max(1, height // 5)].mean() > 0.35:
        hits = np.nonzero(row < 0.22)[0]
        if len(hits):
            y0 = int(hits[0])
    if row[-max(1, height // 8) :].mean() > 0.35:
        hits = np.nonzero(row < 0.22)[0]
        if len(hits):
            y1 = int(hits[-1]) + 1
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)

    def _uniform(start: int, step: int, limit: int) -> int:
        count = 0
        index = start
        while 0 <= index < height and count < limit:
            line = gray[index]
            mean = float(line.mean())
            if float(line.std()) < 8 and (mean < 18 or mean > 235):
                count += 1
                index += step
            else:
                break
        return count

    y0 = max(y0, _uniform(0, 1, height // 3))
    y1 = min(y1, height - _uniform(height - 1, -1, height // 3))
    if y1 - y0 < int(height * 0.55) or y0 >= y1:
        return rgba
    return rgba[y0:y1, :]


def _frame_rgb(image: Image.Image) -> np.ndarray:
    rgba = _trim_bars(np.asarray(image.convert("RGBA")))
    covered = _fit_cover(rgba, SCENE_SIZE)
    boxed = _box_rgba(covered, SCENE_SIZE)
    return boxed[..., :3]


def _pixelize_plate(image: Image.Image, palette) -> Image.Image:
    rgba = _trim_bars(np.asarray(image.convert("RGBA")))
    bg = pixelize(
        Image.fromarray(rgba, "RGBA"),
        SCENE_SIZE,
        palette,
        mode="scene",
        dither=True,
        dither_strength=0.05,
        despeckle=True,
    )
    bg = quantize(bg, palette, dither=False)
    arr = np.array(bg)
    arr[..., 3] = 255
    return Image.fromarray(arr, "RGBA")


def _hex_rgb(value) -> tuple[int, int, int]:
    if isinstance(value, tuple):
        return tuple(int(part) for part in value[:3])
    text = str(value).lstrip("#")
    return tuple(int(text[i : i + 2], 16) for i in (0, 2, 4))


def _remove_small(mask: np.ndarray, min_area: int) -> np.ndarray:
    img = mask.astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(img, 8)
    keep = np.zeros_like(mask)
    for index in range(1, count):
        if int(stats[index, cv2.CC_STAT_AREA]) >= min_area:
            keep[labels == index] = True
    return keep


def _close(mask: np.ndarray, radius: int) -> np.ndarray:
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (radius * 2 + 1, radius * 2 + 1))
    return cv2.morphologyEx(mask.astype(np.uint8) * 255, cv2.MORPH_CLOSE, kernel) > 0


def _open(mask: np.ndarray, radius: int) -> np.ndarray:
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (radius * 2 + 1, radius * 2 + 1))
    return cv2.morphologyEx(mask.astype(np.uint8) * 255, cv2.MORPH_OPEN, kernel) > 0


def _dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return mask
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (radius * 2 + 1, radius * 2 + 1))
    return cv2.dilate(mask.astype(np.uint8) * 255, kernel) > 0


def _erode(mask: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return mask
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (radius * 2 + 1, radius * 2 + 1))
    return cv2.erode(mask.astype(np.uint8) * 255, kernel) > 0


def _dist(mask: np.ndarray) -> np.ndarray:
    return cv2.distanceTransform(mask.astype(np.uint8) * 255, cv2.DIST_L2, 5)


def _structures(rgb: np.ndarray, road: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(gray, 46, 130) > 0
    density = cv2.boxFilter(edges.astype(np.float32), -1, (7, 7))
    building = (density > 0.18) & ~_dilate(road, 3)
    building = _close(building, 2)
    building = _remove_small(building, 50)
    return building


def _road_from_centerline(rgb: np.ndarray) -> np.ndarray | None:
    """Asphalt ribbon around a long yellow center line. Shadows and silo roofs are not roads."""
    red = rgb[:, :, 0].astype(np.int16)
    green = rgb[:, :, 1].astype(np.int16)
    blue = rgb[:, :, 2].astype(np.int16)
    value = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.int16)
    paint = (red > 160) & (green > 135) & (blue < 135) & (green > red - 60) & ((red - blue) > 50) & (green > blue + 35)
    if int(paint.sum()) < 40:
        return None
    bridged = cv2.morphologyEx(
        paint.astype(np.uint8) * 255,
        cv2.MORPH_CLOSE,
        cv2.getStructuringElement(cv2.MORPH_RECT, (3, 25)),
    ) > 0
    count, labels, stats, _ = cv2.connectedComponentsWithStats(bridged.astype(np.uint8), 8)
    line = np.zeros(paint.shape, dtype=bool)
    for index in range(1, count):
        width = int(stats[index, cv2.CC_STAT_WIDTH])
        height = int(stats[index, cv2.CC_STAT_HEIGHT])
        area = int(stats[index, cv2.CC_STAT_AREA])
        if height >= 120 and width <= 30 and area >= 40:
            line[labels == index] = True
    if int(line.sum()) < 80:
        return None
    band = cv2.dilate(line.astype(np.uint8) * 255, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (72, 11))) > 0
    sand = (red > blue + 22) & (blue > 120) & (value > 100)
    road = _close(band & ~sand, 2)
    road = _largest_component(road)
    if int(road.sum()) < 2500:
        return None
    return road


def _segment_ground(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Split a desert RTS plate into asphalt, buildings, and open sand."""
    road = _road_from_centerline(rgb)
    if road is None:
        red = rgb[:, :, 0].astype(np.int16)
        blue = rgb[:, :, 2].astype(np.int16)
        value = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        edges = cv2.Canny(value, 40, 130) > 0
        density = cv2.boxFilter(edges.astype(np.float32), -1, (9, 9))
        hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
        sat = hsv[:, :, 1].astype(np.int16)
        val = hsv[:, :, 2].astype(np.int16)
        warm = (red > blue + 8) & (sat > 20) & (val > 50)
        sand_open = warm & (density < 0.18) & (val > 70)
        rough = (density > 0.16) | ((~warm) & (val > 30))
        sand_open = _remove_small(sand_open & ~_dilate(_close(rough, 2), 3), 1500)
        road = _largest_component(sand_open) if sand_open.any() else sand_open
    building = _structures(rgb, road)
    red = rgb[:, :, 0].astype(np.int16)
    blue = rgb[:, :, 2].astype(np.int16)
    sand = (red > blue + 12) & ~road & ~building
    return road, building, sand


def _bfs_farthest(mask: np.ndarray, start: tuple[int, int]) -> tuple[tuple[int, int], np.ndarray]:
    height, width = mask.shape
    dist = -np.ones((height, width), dtype=np.int32)
    parent = np.full((height, width, 2), -1, dtype=np.int16)
    queue: deque[tuple[int, int]] = deque([start])
    dist[start] = 0
    far = start
    while queue:
        y, x = queue.popleft()
        if dist[y, x] > dist[far]:
            far = (y, x)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == 0 and dx == 0:
                    continue
                ny, nx = y + dy, x + dx
                if ny < 0 or nx < 0 or ny >= height or nx >= width:
                    continue
                if not mask[ny, nx] or dist[ny, nx] >= 0:
                    continue
                dist[ny, nx] = dist[y, x] + 1
                parent[ny, nx] = (y, x)
                queue.append((ny, nx))
    return far, parent


def _reconstruct(parent: np.ndarray, start: tuple[int, int], end: tuple[int, int]) -> list[tuple[int, int]] | None:
    path = [end]
    cursor = end
    guard = 0
    while cursor != start and guard < parent.shape[0] * parent.shape[1]:
        y, x = cursor
        py, px = int(parent[y, x, 0]), int(parent[y, x, 1])
        if py < 0:
            return None
        cursor = (py, px)
        path.append(cursor)
        guard += 1
    if cursor != start:
        return None
    path.reverse()
    return path


def _diameter(mask: np.ndarray) -> list[tuple[int, int]] | None:
    ys, xs = np.nonzero(mask)
    if len(xs) < 20:
        return None
    start = (int(ys[len(ys) // 2]), int(xs[len(xs) // 2]))
    far, _ = _bfs_farthest(mask, start)
    other, parent = _bfs_farthest(mask, far)
    return _reconstruct(parent, far, other)


def _centerline(mask: np.ndarray, start: tuple[int, int], goal: tuple[int, int], road_dist: np.ndarray, block_dist: np.ndarray) -> list[tuple[int, int]] | None:
    """A* that prefers the middle of the road and stays away from buildings. Points are (y, x)."""
    height, width = mask.shape
    sy, sx = start
    gy, gx = goal
    if not mask[sy, sx] or not mask[gy, gx]:
        return None

    def snap(y: int, x: int) -> tuple[int, int]:
        best = (y, x)
        best_score = -1.0
        for dy in range(-8, 9):
            for dx in range(-8, 9):
                ny, nx = y + dy, x + dx
                if 0 <= ny < height and 0 <= nx < width and mask[ny, nx]:
                    score = float(road_dist[ny, nx]) + 0.15 * float(block_dist[ny, nx])
                    if score > best_score:
                        best_score = score
                        best = (ny, nx)
        return best

    sy, sx = snap(sy, sx)
    gy, gx = snap(gy, gx)
    heuristic = lambda y, x: math.hypot(y - gy, x - gx)
    open_heap: list[tuple[float, float, int, int]] = []
    heapq.heappush(open_heap, (heuristic(sy, sx), 0.0, sy, sx))
    came = np.full((height, width, 2), -1, dtype=np.int16)
    cost = np.full((height, width), np.inf, dtype=np.float32)
    cost[sy, sx] = 0.0
    seen = np.zeros((height, width), dtype=bool)
    while open_heap:
        _, gscore, y, x = heapq.heappop(open_heap)
        if seen[y, x]:
            continue
        seen[y, x] = True
        if (y, x) == (gy, gx):
            return _reconstruct(came, (sy, sx), (gy, gx))
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == 0 and dx == 0:
                    continue
                ny, nx = y + dy, x + dx
                if ny < 0 or nx < 0 or ny >= height or nx >= width or not mask[ny, nx]:
                    continue
                step = 1.4142 if dy and dx else 1.0
                center_penalty = 1.0 + 5.5 / (float(road_dist[ny, nx]) + 0.8)
                wall_penalty = 1.0 + 3.0 / (float(block_dist[ny, nx]) + 1.0)
                next_cost = gscore + step * center_penalty * wall_penalty
                if next_cost < cost[ny, nx]:
                    cost[ny, nx] = next_cost
                    came[ny, nx] = (y, x)
                    heapq.heappush(open_heap, (next_cost + heuristic(ny, nx), next_cost, ny, nx))
    return None


def _bresenham(x0: int, y0: int, x1: int, y1: int) -> list[tuple[int, int]]:
    points: list[tuple[int, int]] = []
    dx, dy = abs(x1 - x0), abs(y1 - y0)
    sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
    err = dx - dy
    while True:
        points.append((x0, y0))
        if x0 == x1 and y0 == y1:
            break
        doubled = 2 * err
        if doubled > -dy:
            err -= dy
            x0 += sx
        if doubled < dx:
            err += dx
            y0 += sy
    return points


def _line_inside(mask: np.ndarray, a: tuple[int, int], b: tuple[int, int]) -> bool:
    height, width = mask.shape
    for x, y in _bresenham(a[0], a[1], b[0], b[1]):
        if x < 0 or y < 0 or x >= width or y >= height or not mask[y, x]:
            return False
    return True


def _simplify(path_xy: list[tuple[int, int]], mask: np.ndarray) -> list[list[int]]:
    if len(path_xy) < 2:
        return [list(p) for p in path_xy]
    waypoints = [path_xy[0]]
    index = 0
    last = len(path_xy) - 1
    while index < last:
        best = index + 1
        lo, hi = index + 1, last
        while lo <= hi:
            mid = (lo + hi) // 2
            if _line_inside(mask, path_xy[index], path_xy[mid]):
                best = mid
                lo = mid + 1
            else:
                hi = mid - 1
        waypoints.append(path_xy[best])
        index = best
    cleaned: list[list[int]] = []
    for x, y in waypoints:
        point = [int(x), int(y)]
        if not cleaned or cleaned[-1] != point:
            cleaned.append(point)
    if len(cleaned) == 2:
        mid = [
            _roundi((cleaned[0][0] + cleaned[1][0]) / 2),
            _roundi((cleaned[0][1] + cleaned[1][1]) / 2),
        ]
        if _line_inside(mask, tuple(cleaned[0]), tuple(mid)) and _line_inside(mask, tuple(mid), tuple(cleaned[1])):
            cleaned = [cleaned[0], mid, cleaned[1]]
    return cleaned


def _to_xy(path_yx: list[tuple[int, int]]) -> list[tuple[int, int]]:
    return [(int(x), int(y)) for y, x in path_yx]


def _path_length(path_xy: list[tuple[int, int]]) -> float:
    total = 0.0
    for (x0, y0), (x1, y1) in zip(path_xy, path_xy[1:]):
        total += math.hypot(x1 - x0, y1 - y0)
    return total


def _route_sample(waypoints: list[list[int]], t_norm: float) -> tuple[int, int]:
    """Match ``iso_battlefield.gd`` arc-length sampling, including round-half-away-from-zero."""
    if len(waypoints) == 1:
        return int(waypoints[0][0]), int(waypoints[0][1])
    lengths: list[float] = []
    total = 0.0
    for a, b in zip(waypoints, waypoints[1:]):
        seg = math.hypot(float(b[0]) - float(a[0]), float(b[1]) - float(a[1]))
        lengths.append(seg)
        total += seg
    target = min(max(t_norm, 0.0), 0.9999) * max(1.0, total)
    acc = 0.0
    for index, seg in enumerate(lengths):
        if target <= acc + seg or index == len(lengths) - 1:
            a, b = waypoints[index], waypoints[index + 1]
            u = min(1.0, max(0.0, (target - acc) / max(0.001, seg)))
            x = _roundi(float(a[0]) + (float(b[0]) - float(a[0])) * u)
            y = _roundi(float(a[1]) + (float(b[1]) - float(a[1])) * u)
            return x, y
        acc += seg
    return int(waypoints[-1][0]), int(waypoints[-1][1])


def _sample_hits(waypoints: list[list[int]], mask: np.ndarray, count: int = 100) -> tuple[int, int]:
    height, width = mask.shape
    inside = 0
    for index in range(count):
        x, y = _route_sample(waypoints, index / count)
        if 0 <= x < width and 0 <= y < height and mask[y, x]:
            inside += 1
    return inside, count


def _paint_disk(mask: np.ndarray, x: int, y: int, radius: int) -> None:
    cv2.circle(mask, (int(x), int(y)), int(radius), 255, -1)


def _reinforce_road(bg: Image.Image, road: np.ndarray, building: np.ndarray, palette) -> tuple[Image.Image, np.ndarray]:
    """Widen a thin asphalt ribbon with palette greys and yellow dashes. Buildings stay untouched."""
    dist = _dist(road)
    if float(np.median(dist[road])) >= 6.5 and int(road.sum()) > 2500:
        return bg, road
    colors = [_hex_rgb(item) for item in palette.ramps.get("road", [])]
    if len(colors) < 3 or not road.any():
        return bg, road
    yellow = _hex_rgb("#fbc952")
    arr = np.array(bg)
    stamped = np.zeros(road.shape, dtype=np.uint8)
    ridge = dist >= max(1.5, float(np.percentile(dist[road], 55)))
    ys, xs = np.nonzero(road & ridge)
    if len(xs) < 30:
        ys, xs = np.nonzero(road)
    step = max(1, len(xs) // 2500)
    for y, x in zip(ys[::step], xs[::step]):
        _paint_disk(stamped, int(x), int(y), 8)
    stamped_bool = (stamped > 0) & ~_dilate(building, 2)
    stamped_bool = _close(stamped_bool, 1)
    if not stamped_bool.any():
        return bg, road
    shade = np.zeros(road.shape, dtype=np.int16)
    yy, xx = np.nonzero(stamped_bool)
    shade[yy, xx] = ((xx * 3 + yy * 5) % (len(colors) - 1)) + 1
    edge = stamped_bool & ~_erode(stamped_bool, 1)
    body = stamped_bool & ~edge
    body_idx = shade[body]
    arr[body, 0] = np.take([c[0] for c in colors], body_idx)
    arr[body, 1] = np.take([c[1] for c in colors], body_idx)
    arr[body, 2] = np.take([c[2] for c in colors], body_idx)
    arr[edge, :3] = colors[0]
    # Dashes along a thinned center.
    center = road & (dist >= max(1.0, float(np.percentile(dist[road], 60)) if road.any() else 1))
    cys, cxs = np.nonzero(center)
    for i, (y, x) in enumerate(zip(cys, cxs)):
        if (int(x) + int(y)) % 14 < 4 and stamped_bool[y, x]:
            arr[y, x, :3] = yellow
    arr[..., 3] = 255
    painted = Image.fromarray(arr, "RGBA")
    painted = quantize(painted, palette, dither=False)
    out = np.array(painted)
    out[..., 3] = 255
    merged = road | stamped_bool
    return Image.fromarray(out, "RGBA"), merged


def _largest_component(mask: np.ndarray) -> np.ndarray:
    if not mask.any():
        return mask
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    if count <= 1:
        return mask
    index = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    return labels == index


def _ribbon_lanes(road: np.ndarray) -> tuple[list[tuple[int, int]], list[tuple[int, int]]] | None:
    """Two lanes inside a single wide highway, 26% and 74% across its local width."""
    left: list[tuple[int, int]] = []
    right: list[tuple[int, int]] = []
    widths: list[int] = []
    for y in range(road.shape[0]):
        xs = np.nonzero(road[y])[0]
        if len(xs) < 12:
            continue
        lo, hi = int(xs[0]), int(xs[-1])
        width = hi - lo
        if width < 28:
            continue
        widths.append(width)
        left.append((int(round(lo + width * 0.26)), y))
        right.append((int(round(lo + width * 0.74)), y))
    if len(left) < int(road.shape[0] * 0.75) or not widths or float(np.median(widths)) < 36:
        return None
    return left, right


def _fit_routes(road: np.ndarray, building: np.ndarray) -> tuple[list[list[int]], list[list[int]], np.ndarray]:
    """Return tank waypoints, humvee waypoints, and the mask those polylines were checked against."""
    travel = _largest_component(_close(road, 2))
    if int(travel.sum()) < 400:
        raise RuntimeError("drivable road mask is too small to fit a convoy")
    lanes = _ribbon_lanes(travel)
    if lanes is not None:
        tank_wps = _simplify(lanes[0], travel)
        humvee_wps = _simplify(lanes[1], travel)
        for label, wps in (("tank", tank_wps), ("humvee", humvee_wps)):
            hits, total = _sample_hits(wps, travel)
            if hits != total:
                break
        else:
            return tank_wps, humvee_wps, travel
    block = _dist(~_dilate(building, 1))
    road_dist = _dist(travel)
    # Plan on a slightly eroded ribbon so rounding cannot step off the saved corridor.
    plan = travel
    for radius in (3, 2, 1):
        eroded = _erode(travel, radius)
        if int(eroded.sum()) > 500 and _diameter(eroded):
            plan = _largest_component(eroded)
            break
    spine = _diameter(plan)
    if not spine or len(spine) < 30:
        raise RuntimeError("could not trace a road centerline")
    plan_dist = _dist(plan)
    center = _centerline(plan, spine[0], spine[-1], plan_dist, block)
    if not center or len(center) < 20:
        center = spine
    tank_xy = _to_xy(center)
    tank_wps = _simplify(tank_xy, plan)

    def _offset_lane(distance: float) -> list[tuple[int, int]]:
        points: list[tuple[int, int]] = []
        for index, (y, x) in enumerate(center):
            prev = center[max(0, index - 4)]
            nxt = center[min(len(center) - 1, index + 4)]
            tangent_y, tangent_x = nxt[0] - prev[0], nxt[1] - prev[1]
            norm = math.hypot(tangent_x, tangent_y) or 1.0
            normal_x, normal_y = -tangent_y / norm, tangent_x / norm
            px = int(round(x + normal_x * distance))
            py = int(round(y + normal_y * distance))
            if 0 <= py < travel.shape[0] and 0 <= px < travel.shape[1] and travel[py, px]:
                points.append((px, py))
        return points

    humvee_xy: list[tuple[int, int]] | None = None
    for distance in (16, -16, 12, -12, 8, -8):
        shifted = _offset_lane(distance)
        if len(shifted) > len(center) * 0.9 and _path_length(shifted) > 100:
            humvee_xy = shifted
            break
    if humvee_xy is None:
        # Same open highway, reversed, so the second convoy still never leaves the asphalt.
        humvee_xy = list(reversed(tank_xy[len(tank_xy) // 5 : -max(1, len(tank_xy) // 5)]))
    humvee_wps = _simplify(humvee_xy, travel)
    for label, wps in (("tank", tank_wps), ("humvee", humvee_wps)):
        hits, total = _sample_hits(wps, travel)
        if hits != total:
            raise RuntimeError(f"{label} route left the road mask ({hits}/{total})")
    return tank_wps, humvee_wps, travel


def _component_centroids(mask: np.ndarray, min_area: int, max_area: int) -> list[tuple[int, int, int]]:
    count, labels, stats, cents = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    found: list[tuple[int, int, int]] = []
    for index in range(1, count):
        area = int(stats[index, cv2.CC_STAT_AREA])
        if min_area <= area <= max_area:
            found.append((int(round(cents[index][0])), int(round(cents[index][1])), area))
    return found


def _dome_turrets(rgb: np.ndarray, road: np.ndarray) -> list[tuple[int, int]]:
    """Centroids of the rust-orange silo domes on each side of the highway."""
    red = rgb[:, :, 0].astype(np.int16)
    green = rgb[:, :, 1].astype(np.int16)
    blue = rgb[:, :, 2].astype(np.int16)
    domes = (red > 170) & (red > green + 35) & (green > 70) & (blue < 150) & (red > blue + 50)
    domes = _remove_small(_open(domes, 1), 25)
    count, _labels, stats, cents = cv2.connectedComponentsWithStats(domes.astype(np.uint8), 8)
    road_x = float(np.median(np.nonzero(road)[1])) if road.any() else rgb.shape[1] / 2
    left: list[tuple[int, int, int]] = []
    right: list[tuple[int, int, int]] = []
    for index in range(1, count):
        area = int(stats[index, cv2.CC_STAT_AREA])
        if area < 25:
            continue
        x, y = int(round(cents[index][0])), int(round(cents[index][1]))
        if x < road_x - 30:
            left.append((area, x, y))
        elif x > road_x + 30:
            right.append((area, x, y))
    turrets: list[tuple[int, int]] = []
    for side in (left, right):
        if side:
            _area, x, y = max(side)
            turrets.append((x, y))
    return turrets


def _sand_centroid(sand: np.ndarray, box: tuple[int, int, int, int]) -> list[int] | None:
    x0, y0, x1, y1 = box
    patch = sand[y0:y1, x0:x1]
    ys, xs = np.nonzero(patch)
    if len(xs) < 30:
        return None
    return [int(round(xs.mean() + x0)), int(round(ys.mean() + y0))]


def _landmarks(rgb: np.ndarray, road: np.ndarray, building: np.ndarray) -> tuple[list[dict], list[list[int]]]:
    red = rgb[:, :, 0].astype(np.int16)
    blue = rgb[:, :, 2].astype(np.int16)
    value = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    sand = (red > blue + 18) & (value > 120) & ~_dilate(road, 10) & ~_dilate(building, 2)
    sand[:24, :] = False
    sand[-24:, :] = False
    sand[:, :24] = False
    sand[:, -24:] = False
    height, width = sand.shape
    fires: list[list[int]] = []
    for box in (
        (24, height - 80, 140, height - 16),
        (150, height - 70, 250, height - 16),
        (width - 120, 140, width - 24, 250),
    ):
        point = _sand_centroid(sand, box)
        if point is not None:
            fires.append(point)
    if len(fires) < 3:
        ys, xs = np.nonzero(sand)
        if len(xs):
            fires.append([int(xs[len(xs) // 2]), int(ys[len(ys) // 2])])
    fires = fires[:3] or [[48, 320], [200, 330], [600, 190]]
    turrets = _dome_turrets(rgb, road)
    while len(turrets) < 2:
        turrets.append((120 if len(turrets) == 0 else 520, 80))
    road_x = float(np.median(np.nonzero(road)[1])) if road.any() else width / 2
    left_src = min(turrets, key=lambda point: point[0])
    right_src = max(turrets, key=lambda point: point[0])
    left_dst = min(fires, key=lambda point: point[0])
    right_dst = max(fires, key=lambda point: point[0])
    # Keep each shell on its own side of the highway, aimed into open sand.
    if left_dst[0] > road_x:
        left_dst = fires[0]
    if right_dst[0] < road_x:
        right_dst = fires[-1]
    salvos = [
        {"from": [int(left_src[0]), int(left_src[1])], "to": [int(left_dst[0]), int(left_dst[1])]},
        {"from": [int(right_src[0]), int(right_src[1])], "to": [int(right_dst[0]), int(right_dst[1])]},
    ]
    return salvos, fires


def _score_plate(rgb: np.ndarray, road: np.ndarray) -> dict:
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.sqrt(gx * gx + gy * gy)
    ang = np.degrees(np.arctan2(np.abs(gy), np.abs(gx) + 1e-3))
    strong = mag > 28
    diag = strong & ((np.abs(ang - 27) < 14) | (np.abs(ang - 63) < 14))
    strong_count = int(strong.sum()) or 1
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    sky = (hsv[:, :, 0] > 90) & (hsv[:, :, 0] < 140) & (hsv[:, :, 1] > 40)
    spine = _diameter(_erode(road, 1) if int(road.sum()) > 800 else road)
    length = _path_length(_to_xy(spine)) if spine else 0.0
    frac = float(road.mean())
    score = (diag.sum() / strong_count) * 90 + min(length, 1100) / 8
    score += 25 if 0.04 < frac < 0.34 else 0
    score -= float(sky.mean()) * 120
    return {
        "score": round(float(score), 2),
        "road_fraction": round(frac, 4),
        "centerline_px": round(length, 1),
        "diagonal_edge_ratio": round(float(diag.sum() / strong_count), 3),
        "sky_fraction": round(float(sky.mean()), 4),
    }


def _load_candidates(force: bool) -> list[dict]:
    CANDIDATE_DIR.mkdir(parents=True, exist_ok=True)
    loaded = []
    for job in WASTELAND_CANDIDATES:
        seed = int(job["seed"])
        size = tuple(job["size"])
        dest = CANDIDATE_DIR / f"raw_{seed}_{size[0]}x{size[1]}.png"
        if force or not dest.is_file():
            print(f"[iso] generating seed {seed} {size[0]}x{size[1]}", flush=True)
            fetch_iso_raw(WASTELAND_PROMPT, WASTELAND_NEGATIVE, seed, size, dest)
        with Image.open(dest) as handle:
            handle.load()
            image = handle.convert("RGB")
        sidecar = dest.with_suffix(dest.suffix + ".json")
        meta = json.loads(sidecar.read_text(encoding="utf-8")) if sidecar.is_file() else {}
        meta.setdefault("seed", seed)
        meta.setdefault("model", "Kwai-Kolors/Kolors")
        meta.setdefault("provider", "siliconflow")
        loaded.append({"seed": seed, "size": size, "path": dest, "image": image, "meta": meta})
    return loaded


def _paste_sprite(base: Image.Image, sprite: Image.Image, x: int, y: int) -> None:
    left, top = int(x - sprite.width / 2), int(y - sprite.height / 2)
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    layer.paste(sprite, (left, top), sprite)
    base.alpha_composite(layer)


def _draw_preview(bg: Image.Image, tank_wps, humvee_wps, salvos, fires, tank_sheet, humvee_sheet) -> Image.Image:
    preview = bg.copy()
    draw = ImageDraw.Draw(preview)
    for wps, color in ((tank_wps, (255, 210, 64, 255)), (humvee_wps, (64, 220, 255, 255))):
        if len(wps) >= 2:
            draw.line([tuple(p) for p in wps], fill=color, width=1)
        for point in wps:
            draw.ellipse((point[0] - 2, point[1] - 2, point[0] + 2, point[1] + 2), fill=color)
    def _sheet_cell(sheet: Image.Image) -> tuple[int, int, int]:
        n_dirs = 6 if sheet.width % 6 == 0 and sheet.width // 6 >= sheet.height else 4
        return n_dirs, sheet.width // n_dirs, sheet.height

    tn, tw, th = _sheet_cell(tank_sheet)
    hn, hw, hh = _sheet_cell(humvee_sheet)
    for t_norm, sheet, cw, ch in (
        (0.15, tank_sheet, tw, th),
        (0.55, tank_sheet, tw, th),
        (0.82, tank_sheet, tw, th),
        (0.2, humvee_sheet, hw, hh),
        (0.7, humvee_sheet, hw, hh),
    ):
        wps = tank_wps if sheet is tank_sheet else humvee_wps
        x, y = _route_sample(wps, t_norm)
        # Pick the cell whose facing matches the local segment.
        x2, y2 = _route_sample(wps, min(0.99, t_norm + 0.04))
        dx, dy = x2 - x, y2 - y
        n_dirs = tn if sheet is tank_sheet else hn
        if n_dirs >= 6 and abs(dx) < abs(dy) * 0.38:
            facing = 5 if dy >= 0 else 4
        elif dx >= 0:
            facing = 0 if dy <= 0 else 1
        else:
            facing = 2 if dy >= 0 else 3
        cell = sheet.crop((facing * cw, 0, facing * cw + cw, ch))
        _paste_sprite(preview, cell, x, y)
    for salvo in salvos:
        draw.line([tuple(salvo["from"]), tuple(salvo["to"])], fill=(255, 80, 48, 255), width=1)
        fx, fy = salvo["from"]
        draw.rectangle((fx - 2, fy - 2, fx + 2, fy + 2), outline=(255, 220, 120, 255))
    for x, y in fires:
        draw.ellipse((x - 3, y - 2, x + 3, y + 2), fill=(240, 96, 32, 255))
    return preview


def _off_palette(image: Image.Image, palette) -> int:
    rgba = np.asarray(image)
    opaque = rgba[..., 3] == 255
    allowed = np.array(palette.colors, dtype=np.int16)
    rgb = rgba[opaque, :3].astype(np.int16)
    match = (rgb[:, None, :] == allowed[None, :, :]).all(axis=2).any(axis=1)
    return int((~match).sum())


def build_wasteland_scene(force: bool = False, seed: int | None = None) -> Path:
    palette = load_palette("apocalypse")
    if not 32 <= len(palette) <= 48:
        raise RuntimeError(f"apocalypse palette has {len(palette)} colors")
    candidates = _load_candidates(force=force)
    ranked = []
    for item in candidates:
        rgb = _frame_rgb(item["image"])
        road, building, _sand = _segment_ground(rgb)
        metrics = _score_plate(rgb, road)
        item["rgb"] = rgb
        item["road"] = road
        item["building"] = building
        item["metrics"] = metrics
        ranked.append(item)
        print(f"[iso] seed {item['seed']} {item['meta'].get('model')} {metrics}", flush=True)
    ranked.sort(key=lambda item: item["metrics"]["score"], reverse=True)
    chosen = ranked[0]
    if seed:
        for item in ranked:
            if item["seed"] == seed:
                chosen = item
                break
    print(f"[iso] using seed {chosen['seed']}", flush=True)
    bg = _pixelize_plate(chosen["image"], palette)
    # Re-segment from the same framed RGB the plate was cropped from, then widen if the ribbon is a hairline.
    road, building = chosen["road"], chosen["building"]
    bg, road = _reinforce_road(bg, road, building, palette)
    if _off_palette(bg, palette) or int((np.asarray(bg)[..., 3] != 255).sum()):
        raise RuntimeError("pixelized plate is not an opaque on-palette image")
    tank_wps, humvee_wps, travel = _fit_routes(road, building)
    salvos, fires = _landmarks(chosen["rgb"], travel, building)
    folder = SCENES_LIB / SCENE_ID
    folder.mkdir(parents=True, exist_ok=True)
    bg.save(folder / "bg.png")
    mask_img = Image.fromarray(np.where(travel, 255, 0).astype(np.uint8), "L")
    mask_img.save(folder / "road_mask.png")
    DEBUG_DIR.mkdir(parents=True, exist_ok=True)
    mask_img.save(DEBUG_DIR / "wasteland_road_mask.png")

    tank_hits, tank_n = _sample_hits(tank_wps, travel)
    humvee_hits, humvee_n = _sample_hits(humvee_wps, travel)
    report = {
        "seed": chosen["seed"],
        "model": chosen["meta"].get("model"),
        "metrics": chosen["metrics"],
        "road_pixels": int(travel.sum()),
        "tank_waypoints": tank_wps,
        "humvee_waypoints": humvee_wps,
        "tank_inside": [tank_hits, tank_n],
        "humvee_inside": [humvee_hits, humvee_n],
        "salvos": salvos,
        "fires": fires,
    }
    (DEBUG_DIR / "wasteland_routes.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if tank_hits != tank_n or humvee_hits != humvee_n:
        raise RuntimeError(f"route verification failed: {report['tank_inside']} {report['humvee_inside']}")

    scene = {
        "schema_version": 1,
        "scene_id": SCENE_ID,
        "title": "俯瞰 · 废土要塞全景",
        "template": "open_street",
        "palette": "apocalypse",
        "size": [640, 360],
        "lanes": {"far": 120, "mid": 200, "near": 290},
        "walk_x": [24, 616],
        "layers": [{"file": "bg.png", "z": "back"}],
        "occluders": [],
        "states": {},
        "ambient": [],
        "iso_battlefield": {
            "theme": "apocalypse",
            "routes": [
                {"waypoints": tank_wps, "count": 3, "period": 240, "kind": "tank"},
                {"waypoints": humvee_wps, "count": 2, "period": 180, "kind": "humvee"},
            ],
            "salvos": salvos,
            "fires": fires,
        },
        "light": {"shadow": "#100c0866", "actor_tint": "#f0d4b0", "glow": "#ffbc64"},
    }
    (folder / "scene.json").write_text(json.dumps(scene, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (folder / "source.json").write_text(json.dumps({
        "origin": "ai_isometric_rts_map",
        "provider": chosen["meta"].get("provider", "siliconflow"),
        "model": chosen["meta"].get("model", "Kwai-Kolors/Kolors"),
        "prompt": WASTELAND_PROMPT[:240],
        "seed": int(chosen["seed"]),
        "cost_usd": float(chosen["meta"].get("cost_usd", 0.0) or 0.0),
        "license": "generated",
        "author": "soundbook_pipeline",
        "source_url": f"provider://{chosen['meta'].get('provider', 'siliconflow')}",
        "input_hash": hashlib.sha256((folder / "bg.png").read_bytes()).hexdigest()[:16],
        "created_at": CREATED_AT,
    }, indent=2) + "\n", encoding="utf-8")

    # Contact sheet of every candidate plate, plus the chosen routes.
    for item in ranked:
        plate = _pixelize_plate(item["image"], palette)
        plate.save(CANDIDATE_DIR / f"plate_{item['seed']}.png")
    tank_sheet = _make_iso_unit_sheet("tank", *TANK_CELL)
    humvee_sheet = _make_iso_unit_sheet("humvee", *HUMVEE_CELL)
    preview = _draw_preview(bg, tank_wps, humvee_wps, salvos, fires, tank_sheet, humvee_sheet)
    preview.save(DEBUG_DIR / "wasteland_preview.png")
    overlay = bg.copy()
    ov = np.array(overlay)
    tint = travel.astype(bool)
    ov[tint, 0] = (ov[tint, 0].astype(np.int16) * 0.45 + 40).clip(0, 255).astype(np.uint8)
    ov[tint, 2] = (ov[tint, 2].astype(np.int16) * 0.45 + 180).clip(0, 255).astype(np.uint8)
    Image.fromarray(ov, "RGBA").save(DEBUG_DIR / "wasteland_mask_overlay.png")
    print(json.dumps({"road_check": {"tank": [tank_hits, tank_n], "humvee": [humvee_hits, humvee_n]}}))
    return folder


def _write_units(force: bool = False) -> dict:
    ISO_UNITS_DIR.mkdir(parents=True, exist_ok=True)
    tank = _make_iso_unit_sheet("tank", *TANK_CELL, force=force)
    humvee = _make_iso_unit_sheet("humvee", *HUMVEE_CELL, force=force)
    tank.save(ISO_UNITS_DIR / "tank_sheet.png")
    humvee.save(ISO_UNITS_DIR / "humvee_sheet.png")
    raws = sorted({raw for views in UNIT_VIEWS.values() for raw, _ops in views.values()})
    (ISO_UNITS_DIR / "source.json").write_text(json.dumps({
        "origin": "ai_photo_pixelized_iso_units",
        "provider": "siliconflow",
        "model": "Kwai-Kolors/Kolors",
        "raws": {name: {"seed": UNIT_RAWS[name]["seed"], "facing": UNIT_RAWS[name]["facing"]} for name in raws},
        "views": {kind: {d: [raw, list(ops)] for d, (raw, ops) in views.items()} for kind, views in UNIT_VIEWS.items()},
        "tank_cell": list(TANK_CELL),
        "humvee_cell": list(HUMVEE_CELL),
        "dirs": list(UNIT_DIRS),
        "colors": UNIT_COLORS,
        "outline": UNIT_OUTLINE,
        "license": "generated",
        "hash": hashlib.sha256(tank.tobytes() + humvee.tobytes()).hexdigest()[:16],
        "created_at": CREATED_AT,
    }, indent=2) + "\n", encoding="utf-8")
    return {"tank_sheet": [tank.width, tank.height], "humvee_sheet": [humvee.width, humvee.height]}


def build_all(force: bool = False, seed: int | None = None) -> dict:
    folder = build_wasteland_scene(force=force, seed=seed)
    units = _write_units()
    return {"wasteland_bg": str(folder / "bg.png"), **units}


def _sprite_preview(force: bool = False) -> None:
    DEBUG_DIR.mkdir(parents=True, exist_ok=True)
    units = _write_units(force=force)
    rows = []
    for name, scale in (("tank_sheet", 6), ("humvee_sheet", 6)):
        im = Image.open(ISO_UNITS_DIR / f"{name}.png").convert("RGBA")
        big = im.resize((im.width * scale, im.height * scale), Image.Resampling.NEAREST)
        bg = Image.new("RGBA", big.size, (120, 96, 68, 255))
        bg.alpha_composite(big)
        bg.save(DEBUG_DIR / f"{name}_preview.png")
        rows.append(im.resize((im.width * 4, im.height * 4), Image.Resampling.NEAREST))
    sheet = Image.new("RGBA", (max(r.width for r in rows) + 16, sum(r.height for r in rows) + 8 * (len(rows) + 1)), (92, 86, 78, 255))
    y = 8
    for row in rows:
        sheet.alpha_composite(row, (8, y))
        y += row.height + 8
    sheet.save(DEBUG_DIR / "units_6dir_preview.png")
    print(json.dumps(units))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--sprites-only", action="store_true")
    args = parser.parse_args()
    if args.sprites_only:
        _sprite_preview(force=args.force)
    else:
        print(json.dumps(build_all(force=args.force, seed=args.seed or None), ensure_ascii=False))
