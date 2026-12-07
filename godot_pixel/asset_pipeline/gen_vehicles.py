#!/usr/bin/env python3
"""Generate real-photo-pixelized multi-vehicle cockpits, rear views, and traffic sprites.

Cockpits are cut from the cached raw photos only (every coordinate in ``VEHICLES`` was
measured on those exact files). All raw -> 320x180 mapping goes through ``raw_to_px``.
Coordinates are pixel-index based in both spaces: raw pixel ``i`` has its center at ``i``.
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from pixelize import Palette, pixelize, quantize, remove_background  # noqa: E402
from providers import siliconflow_client  # noqa: E402
from qc_pixels import (  # noqa: E402
    qc_car_roof_enclosed,
    qc_cutout_clean,
    qc_driver_hands,
    qc_moto_cockpit_open_sky,
    qc_rear_single_helmet,
    qc_symmetry,
)

ROOT = PIPELINE.parent
LIBRARY = ROOT / "library" / "vehicles"
DEBUG = ROOT / "output" / "vehicle_debug"
CACHE = PIPELINE / ".cache" / "vehicles_v7"
CREATED_AT = "2026-12-06T00:00:00Z"

OUT_W, OUT_H = 320, 180
WHEEL_ANGLES = (-10.0, -5.0, 0.0, 5.0, 10.0)  # + = clockwise on screen (steer right)
REAR_ANGLES = (-22.0, -15.0, -7.5, 0.0, 7.5, 15.0, 22.0)  # lean about the rear-tire contact
REAR_CELL = (88, 84)
# Screen angles, y-down, 0° = 3 o'clock. 9:30 and 2:30 on the rim; +steer rotates clockwise.
HAND_GRIP_DEG = (195.0, -15.0)
CRUISER_COCKPIT_PROMPT = (
    "Wide-angle GoPro helmet-cam first-person rider POV onboard photograph sitting on a classic "
    "black-and-chrome American cruiser motorcycle looking straight forward at a flat bright #00FF00 green screen wall. "
    "The entire upper 55 percent of the frame is completely empty pure flat solid uniform bright #00FF00 chroma key green screen background with nothing in the top half. "
    "Only the lower 45 percent of the frame shows the motorcycle cockpit: rider brown leather gloved hands and leather jacket sleeves gripping wide low chrome handlebars on left and right, "
    "two symmetrical round chrome analog speedometer and tachometer gauges mounted side by side neatly above the chrome handlebar clamp with dark black dial faces facing the rider, "
    "compact low-profile cruiser bars without tall mirrors, glossy black teardrop fuel tank at the very bottom center with one plain flat chrome gas cap. "
    "Even flat studio daylight, clean #00FF00 green background, no headlight, no front wheel."
)
CRUISER_COCKPIT_NEGATIVE = (
    "tall mirrors, high mirrors, mirrors in upper half, large round mirrors, rabbit-ear mirrors, windshield, windscreen, "
    "headlight, lamp, front forks, front fender, front wheel, facing motorcycle front, side view, 3/4 view, rider helmet, person facing camera, "
    "road, highway, asphalt, sky, clouds, trees, buildings, outdoor, scenery, sunlight bokeh, vignette, "
    "third gauge, clock on tank, speedometer on tank, bare hands, cartoon, illustration, text, watermark"
)
CRUISER_SEEDS = (9683, 9707, 9613, 9661)
REAR_MOTO_SEEDS = {"sport_moto": 9949, "cruiser_moto": 9953}
REAR_MOTO_PROMPTS = {
    "sport_moto": (
        "Back view photograph taken from strictly directly behind (0-degree dead-center rear view) ONE motorcyclist riding a red-and-black supersport motorcycle straight away from camera. "
        "We see ONLY the back of the rider and back of the bike: ONE single centered dark full-face helmet (back of helmet facing camera, no visor), "
        "back of red-and-black leather racing jacket with symmetric shoulders, tucked elbows, sleek pointed red-and-black tail cowl with glowing red LED brake taillight in the exact center, "
        "symmetric black boots, and wide vertical upright rear tire dead-center at bottom. "
        "Isolated completely on pure solid flat uniform bright #00FF00 green screen background.",
        "front view, facing camera, headlight, windshield, visor, face, front wheel, front fork, mirrors facing forward, "
        "side view, 3/4 view, diagonal, leaning, tilted, two heads, twin helmets, second rider, passenger, "
        "road, asphalt, track, ground, floor, shadow, trees, foliage, leaves, buildings, text, number, watermark, cartoon",
    ),
    "cruiser_moto": (
        "Back view photograph taken from strictly directly behind (0-degree dead-center rear view) ONE motorcyclist riding a classic black-and-chrome American cruiser motorcycle straight away from camera. "
        "We see ONLY the back of the rider and back of the bike: ONE single centered matte black full-face helmet rising cleanly above the shoulders (back of helmet facing camera, no visor, no mirrors sticking up), "
        "back of brown leather riding jacket with symmetric shoulders, symmetric black jeans and boots, smooth gloss black rear fender with ONE centered glowing round red taillight, "
        "symmetric twin chrome exhaust pipes low on left and right, and wide vertical upright rear tire dead-center at bottom. "
        "Isolated completely on pure solid flat uniform bright #00FF00 chroma key green screen background.",
        "front view, facing camera, headlight, windshield, visor, face, front wheel, tall mirrors, mirrors, foliage, leaves, plants, "
        "side view, 3/4 view, diagonal, leaning, tilted, two heads, twin helmets, second rider, passenger, "
        "road, asphalt, track, ground, floor, shadow, trees, buildings, text, number, watermark, cartoon",
    ),
}
_CRUISER_REFRESH: dict = {"attempted": False, "api_error": None, "adopted_seed": None, "candidates": []}
DITHER = 0.04


# ---------------------------------------------------------------------------
# Coordinate transform
# ---------------------------------------------------------------------------

def norm_to_raw(nx: float, ny: float, raw_size: tuple[int, int]) -> tuple[float, float]:
    """Map normalized (0..1) photo coordinates to raw pixel-index coordinates."""
    return nx * raw_size[0] - 0.5, ny * raw_size[1] - 0.5


def raw_to_px(x_raw: float, y_raw: float, crop_box, out_size: tuple[int, int] = (OUT_W, OUT_H)) -> tuple[float, float]:
    """Map a raw pixel-index coordinate into the pixel-index space of the 16:9 output frame."""
    x0, y0, x1, y1 = crop_box
    sx = out_size[0] / float(x1 - x0)
    sy = out_size[1] / float(y1 - y0)
    return (x_raw + 0.5 - x0) * sx - 0.5, (y_raw + 0.5 - y0) * sy - 0.5


def px_to_raw(x_px: float, y_px: float, crop_box, out_size: tuple[int, int] = (OUT_W, OUT_H)) -> tuple[float, float]:
    x0, y0, x1, y1 = crop_box
    sx = out_size[0] / float(x1 - x0)
    sy = out_size[1] / float(y1 - y0)
    return (x_px + 0.5) / sx + x0 - 0.5, (y_px + 0.5) / sy + y0 - 0.5


def _px_int(x_raw: float, y_raw: float, crop_box) -> list[int]:
    px, py = raw_to_px(x_raw, y_raw, crop_box)
    return [int(round(px)), int(round(py))]


def _scale(crop_box) -> float:
    return OUT_W / float(crop_box[2] - crop_box[0])


# ---------------------------------------------------------------------------
# Raw loading / generation
# ---------------------------------------------------------------------------

def _load_raw(name: str) -> np.ndarray:
    path = CACHE / f"{name}_raw.png"
    if not path.is_file():
        raise FileNotFoundError(f"missing measured raw photo {path}; cockpit coordinates are tied to it")
    with Image.open(path) as im:
        return np.asarray(im.convert("RGB")).copy()


def _generate_or_load(name: str, prompt: str, negative: str, aspect: str = "16:9", seed: int = 7001, force: bool = False) -> Image.Image:
    CACHE.mkdir(parents=True, exist_ok=True)
    raw_path = CACHE / f"{name}_raw.png"
    if not raw_path.is_file() or force:
        sz = (1024, 576) if aspect == "16:9" else (1024, 1024)
        siliconflow_client.flux_or_kolors(prompt, negative=negative, size=sz, seed=seed, out=raw_path)
    with Image.open(raw_path) as im:
        im.load()
        return im.convert("RGBA")


def _build_adaptive_palette(rgba: Image.Image, name: str, max_colors: int = 56) -> Palette:
    arr = np.asarray(rgba)
    mask = arr[..., 3] >= 128
    if int(mask.sum()) < 16:
        return Palette(name, ["#141822", "#e6ecf2", "#404858"])
    rgb = Image.fromarray(np.where(mask[..., None], arr[..., :3], 0).astype(np.uint8), "RGB")
    q = rgb.quantize(colors=max_colors, method=Image.Quantize.MEDIANCUT)
    raw = q.getpalette() or []
    colors: list[str] = ["#121620"]
    seen = {(0x12, 0x16, 0x20)}
    for i in range(0, min(len(raw), max_colors * 3), 3):
        c = (raw[i], raw[i + 1], raw[i + 2])
        if c not in seen:
            seen.add(c)
            colors.append("#%02x%02x%02x" % c)
    return Palette(name, colors, roles={"outline": "#121620", "shadow": "#00000066", "actor_tint": "#ffffff"})


# ---------------------------------------------------------------------------
# Raster helpers
# ---------------------------------------------------------------------------

def _poly_mask(shape: tuple[int, int], polys) -> np.ndarray:
    m = np.zeros(shape, np.uint8)
    for poly in polys:
        cv2.fillPoly(m, [np.round(np.asarray(poly, np.float64)).astype(np.int32)], 1)
    return m > 0


def _ellipse_mask(shape: tuple[int, int], center, axes) -> np.ndarray:
    yy, xx = np.mgrid[0:shape[0], 0:shape[1]].astype(np.float32)
    return (((xx - center[0]) / axes[0]) ** 2 + ((yy - center[1]) / axes[1]) ** 2) <= 1.0


def _disk(r: int) -> np.ndarray:
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def _dilate(m: np.ndarray, r: int) -> np.ndarray:
    return cv2.dilate(m.astype(np.uint8), _disk(r)) > 0 if r > 0 else m.copy()


def _erode(m: np.ndarray, r: int) -> np.ndarray:
    return cv2.erode(m.astype(np.uint8), _disk(r)) > 0 if r > 0 else m.copy()


def _inpaint(rgb: np.ndarray, mask: np.ndarray, radius: int) -> np.ndarray:
    if not mask.any():
        return rgb.copy()
    return cv2.inpaint(np.ascontiguousarray(rgb), mask.astype(np.uint8) * 255, radius, cv2.INPAINT_TELEA)


def _premul(rgb: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    a = alpha.astype(np.float32)
    if a.max() > 1.0:
        a = a / 255.0
    out = np.empty((*rgb.shape[:2], 4), np.float32)
    out[..., :3] = rgb.astype(np.float32) * a[..., None]
    out[..., 3] = a
    return out


def _area_down(premul: np.ndarray, region, out_size: tuple[int, int]) -> np.ndarray:
    """Exact area-average a premultiplied raw region (x0, y0, x1, y1) down to ``out_size``."""
    x0, y0, x1, y1 = region
    sub = premul[y0:y1, x0:x1]
    return cv2.resize(sub, out_size, interpolation=cv2.INTER_AREA)


def _unpremul(small: np.ndarray, alpha_cut: float = 0.5) -> Image.Image:
    a = small[..., 3]
    safe = np.where(a > 1e-6, a, 1.0)
    rgb = np.clip(np.round(small[..., :3] / safe[..., None]), 0, 255).astype(np.uint8)
    out = np.zeros((*a.shape, 4), np.uint8)
    out[..., :3] = rgb
    out[..., 3] = np.where(a >= alpha_cut, 255, 0)
    return Image.fromarray(out, "RGBA")


def _coverage(mask: np.ndarray, region, out_size: tuple[int, int]) -> np.ndarray:
    x0, y0, x1, y1 = region
    return cv2.resize(mask[y0:y1, x0:x1].astype(np.float32), out_size, interpolation=cv2.INTER_AREA)


def _preframe_16_9(rgb: np.ndarray, alpha: np.ndarray, crop_box, alpha_cut: float = 0.5) -> Image.Image:
    """Crop the raw photo to its 16:9 crop box and area-reduce it to 320x180 (unquantized)."""
    x0, y0, x1, y1 = crop_box
    if abs((x1 - x0) * 9 - (y1 - y0) * 16) > 16:
        raise ValueError(f"crop box {crop_box} is not 16:9")
    return _unpremul(_area_down(_premul(rgb, alpha), crop_box, (OUT_W, OUT_H)), alpha_cut)


def _q(img: Image.Image, pal: Palette, dither: bool = True) -> Image.Image:
    return quantize(img, pal, alpha_threshold=128, dither=dither, dither_strength=DITHER)


def _stylize_pixel_cockpit(img: Image.Image) -> Image.Image:
    """Gentle structured pixel pass for car cabins and motorcycle bars/arms.

    Bilateral smoothing keeps panel edges, luma is snapped onto a few shading
    planes, and strong gradients pick up a dark structural seam. Alpha is left
    untouched so glass, open sky, and the sealed roof stay exactly as segmented.
    The following quantize step clamps the result to a 48-64 color palette.
    """
    rgba = np.asarray(img.convert("RGBA"))
    alpha = rgba[..., 3]
    opaque = alpha >= 128
    if int(opaque.sum()) < 64:
        return img if img.mode == "RGBA" else Image.fromarray(rgba, "RGBA")
    bgr = cv2.cvtColor(rgba[..., :3], cv2.COLOR_RGB2BGR)
    hole = np.where(opaque, 0, 255).astype(np.uint8)
    if int((hole > 0).sum()) > 0:
        bgr = cv2.inpaint(bgr, hole, 3, cv2.INPAINT_TELEA)
    smooth = cv2.cvtColor(cv2.bilateralFilter(bgr, 7, 46, 5), cv2.COLOR_BGR2RGB).astype(np.float32)
    luma = 0.299 * smooth[..., 0] + 0.587 * smooth[..., 1] + 0.114 * smooth[..., 2]
    levels = np.array([18, 42, 68, 96, 128, 164, 204, 236], np.float32)
    plane = levels[np.abs(luma[..., None] - levels).argmin(axis=-1)]
    scale = np.ones_like(luma)
    bright = luma > 6.0
    scale[bright] = plane[bright] / np.maximum(luma[bright], 1.0)
    planar = np.clip(smooth * scale[..., None], 0, 255)
    # Planes dominate so photographic speckle collapses; a little of the bilateral
    # color remains so panels keep their hue before the 48-64 color quantize.
    styled = np.clip(smooth * 0.20 + planar * 0.80, 0, 255)
    gray = cv2.cvtColor(styled.astype(np.uint8), cv2.COLOR_RGB2GRAY).astype(np.float32)
    mag = np.sqrt(cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3) ** 2 + cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3) ** 2)
    ref = mag[opaque]
    if ref.size:
        seam = opaque & (mag >= max(18.0, float(np.percentile(ref, 86))))
        styled[seam] *= 0.78
    out = rgba.copy()
    out[opaque, :3] = np.clip(np.round(styled[opaque]), 0, 255).astype(np.uint8)
    return Image.fromarray(out, "RGBA")


# Glass windows measured on the 320x180 cockpits. Refine snaps each rect to the
# actual glass pixels inside the window; the window itself is the fallback.
_MIRROR_WINDOWS = {
    "jdm_coupe": {
        "rearview_mirror_rect": ([130, 33, 58, 12], "dark"),
        "left_mirror_rect": ([0, 102, 5, 24], "edge"),
    },
    "offroad_suv": {
        "rearview_mirror_rect": ([139, 48, 40, 12], "dark"),
        "left_mirror_rect": ([0, 110, 22, 26], "cool"),
        "right_mirror_rect": ([296, 110, 23, 26], "cool"),
    },
    "sport_moto": {
        "left_mirror_rect": ([62, 81, 38, 20], "cool"),
        "right_mirror_rect": ([220, 81, 38, 20], "cool"),
    },
    "cruiser_moto": {
        "left_mirror_rect": ([29, 50, 32, 24], "grey"),
        "right_mirror_rect": ([249, 53, 36, 23], "grey"),
    },
}


def _refine_mirror_rect(arr: np.ndarray, rect: list[int], kind: str) -> list[int]:
    """Snap a measured mirror window to the glass pixels that sit inside it."""
    height, width = arr.shape[:2]
    x, y, w, h = (int(v) for v in rect)
    x = max(0, min(width - 2, x))
    y = max(0, min(height - 2, y))
    w = max(3, min(width - x, w))
    h = max(3, min(height - y, h))
    if kind == "edge" or w < 8:
        return [x, y, w, h]
    sub = arr[y:y + h, x:x + w]
    rgb = sub[..., :3].astype(np.int16)
    luma = rgb.mean(axis=-1)
    opaque = sub[..., 3] >= 128
    if kind == "dark":
        sel = opaque & (luma < 32)
    elif kind == "cool":
        sel = opaque & (rgb[..., 2] + 8 >= rgb[..., 0]) & (luma > 36) & (luma < 210)
    else:
        sel = opaque & (np.abs(rgb[..., 0] - rgb[..., 2]) < 28) & (luma > 36) & (luma < 170)
    if int(sel.sum()) < max(8, int(0.18 * w * h)):
        return [x, y, w, h]
    ys, xs = np.nonzero(sel)
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    rw, rh = x1 - x0 + 1, y1 - y0 + 1
    if rw >= 8 and rh >= 8:
        x0, y0, rw, rh = x0 + 1, y0 + 1, rw - 2, rh - 2
    if rw < 3 or rh < 3:
        return [x, y, w, h]
    return [x + x0, y + y0, rw, rh]


def _detect_mirror_rects(cockpit: Image.Image, vid: str) -> dict:
    """Interior rearview and wing/bar mirror glass rectangles in cockpit pixels."""
    windows = _MIRROR_WINDOWS.get(vid)
    if not windows:
        return {}
    arr = np.asarray(cockpit.convert("RGBA"))
    found = {}
    for key, (rect, kind) in windows.items():
        snapped = _refine_mirror_rect(arr, rect, kind)
        x, y, w, h = snapped
        if w < 3 or h < 3:
            snapped = [int(v) for v in rect]
        found[key] = [int(v) for v in snapped]
    return found


def _hex(rgb) -> str:
    r, g, b = (int(round(float(v))) for v in rgb[:3])
    return "#%02x%02x%02x" % (r, g, b)


def _pca_tilt_deg(mask: np.ndarray) -> float:
    """Angle (degrees) between the silhouette's principal axis and vertical; + = top leans right."""
    ys, xs = np.nonzero(mask)
    if len(xs) < 3:
        return 0.0
    cov = np.cov(np.stack([xs - xs.mean(), ys - ys.mean()]))
    vals, vecs = np.linalg.eigh(cov)
    vx, vy = vecs[:, int(np.argmax(vals))]
    if vy > 0:
        vx, vy = -vx, -vy
    return float(math.degrees(math.atan2(vx, -vy)))


# ---------------------------------------------------------------------------
# Dial needles / TFT digits
# ---------------------------------------------------------------------------

def _needle_masks(rgb: np.ndarray, center, face_r: float, visible: np.ndarray, *, red: bool) -> tuple[np.ndarray, list[float]]:
    """Find static printed needles as radial high-contrast rays inside a visible dial face."""
    h, w = visible.shape
    f = rgb.astype(np.float32)
    redness = np.clip(f[..., 0] - np.maximum(f[..., 1], f[..., 2]), 0, None)
    if red:
        score = redness * 2.0
    else:
        med = cv2.medianBlur(rgb, 21).astype(np.float32)
        score = np.abs(f - med).sum(axis=-1) + redness
    cx, cy = center
    rho = np.arange(max(3.0, 0.12 * face_r), 0.48 * face_r, 1.0)
    angles = np.arange(0, 360, 2)
    scores = np.zeros(len(angles), np.float32)
    for i, ang in enumerate(angles):
        t = math.radians(float(ang))
        xs = np.clip(np.round(cx + rho * math.cos(t)).astype(int), 0, w - 1)
        ys = np.clip(np.round(cy + rho * math.sin(t)).astype(int), 0, h - 1)
        ok = visible[ys, xs]
        if int(ok.sum()) >= 4:
            scores[i] = float(score[ys[ok], xs[ok]].mean())
    base = float(np.median(scores[scores > 0])) if (scores > 0).any() else 0.0
    thr = max(70.0 if red else 90.0, base * 2.2)
    peaks: list[float] = []
    order = np.argsort(-scores)
    for i in order:
        if scores[i] < thr or len(peaks) >= 2 or (peaks and scores[i] < 0.45 * float(scores[order[0]])):
            break
        a = float(angles[i])
        if all(min(abs(a - p), 360 - abs(a - p)) >= 24 for p in peaks):
            peaks.append(a)
    mask = np.zeros((h, w), bool)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    dx, dy = xx - cx, yy - cy
    for a in peaks:
        t = math.radians(a)
        along = dx * math.cos(t) + dy * math.sin(t)
        perp = np.abs(-dx * math.sin(t) + dy * math.cos(t))
        band = (along > -0.12 * face_r) & (along < 0.9 * face_r) & (perp <= max(4.0, 0.09 * face_r))
        mask |= band & visible & (score > thr * 0.45)
    if red:
        disk = (dx * dx + dy * dy) <= (0.92 * face_r) ** 2
        mask |= disk & visible & (redness > 55)
    return _dilate(mask, 2) & _dilate(visible, 1), peaks


def _sample_color(rgb: np.ndarray, mask: np.ndarray, fallback: str) -> str:
    if int(mask.sum()) < 6:
        return fallback
    px = rgb[mask].astype(np.float32)
    luma = px.mean(axis=1)
    sat = px.max(axis=1) - px.min(axis=1)
    key = sat + luma * 0.5
    top = np.median(px[key >= np.percentile(key, 60)], axis=0)
    if float(top.mean()) < 100.0 and float(top.max() - top.min()) < 60.0:
        return fallback
    return _hex(top)


def _detect_tft(rgb: np.ndarray, roi, hint) -> tuple[tuple[int, int, int, int], np.ndarray, str]:
    """Return (inner LCD rect raw (x0, y0, x1, y1), static big-digit mask, digit color)."""
    x0, y0, x1, y1 = roi
    black = rgb.astype(np.int16).mean(axis=-1) < 22
    hx, hy = hint

    def walk(frac: np.ndarray, start: int, step: int) -> int:
        i = start
        while 0 <= i + step < len(frac) and frac[i + step] < 0.5:
            i += step
        return i

    # the LCD is lit (never pure black) and sits inside a black bezel
    col_frac = black[hy - 30:hy + 12, x0:x1].mean(axis=0)
    cl = walk(col_frac, hx - x0, -1) + x0
    cr = walk(col_frac, hx - x0, 1) + x0
    # rows: the lit panel is distinctly navy (B - R); the bezel margin is not
    navy = rgb[..., 2].astype(np.int16) - rgb[..., 0].astype(np.int16)
    sides = np.concatenate([navy[y0:y1, cl + 8:cl + 48], navy[y0:y1, cr - 48:cr - 8]], axis=1)
    row_frac = (sides.mean(axis=1) < 18).astype(np.float32)
    rt = walk(row_frac, hy - y0, -1) + y0
    rb = walk(row_frac, hy - y0, 1) + y0
    rect = (int(cl), int(rt), int(cr) + 1, int(rb) + 1)
    # big static digits: tall bright blobs near the screen center line
    rx0, ry0, rx1, ry1 = rect
    scr = rgb[ry0:ry1, rx0:rx1].astype(np.int16)
    bright = scr.mean(axis=-1) > 120
    n2, l2, s2, _ = cv2.connectedComponentsWithStats(bright.astype(np.uint8))
    sh, sw = ry1 - ry0, rx1 - rx0
    digits = np.zeros((rgb.shape[0], rgb.shape[1]), bool)
    central = [i for i in range(1, n2)
               if s2[i, cv2.CC_STAT_WIDTH] <= 0.4 * sw and 0.2 * sw < s2[i, cv2.CC_STAT_LEFT] + s2[i, cv2.CC_STAT_WIDTH] / 2 < 0.62 * sw]
    tallest = max((s2[i, cv2.CC_STAT_HEIGHT] for i in central), default=0)
    for i in central:
        if s2[i, cv2.CC_STAT_HEIGHT] >= max(0.7 * tallest, 0.15 * sh):
            digits[ry0:ry1, rx0:rx1] |= (l2 == i)
    color = _sample_color(rgb, digits & (rgb.astype(np.int16).mean(axis=-1) > 150), "#e8f4ff")
    return rect, digits, color


def _sixteen_nine(width: int, height: int) -> tuple[int, int]:
    crop_w = int(width)
    crop_h = crop_w * 9 // 16
    if crop_h > height or crop_h < 16:
        crop_h = max(16, height - (height % 9))
        crop_w = crop_h * 16 // 9
    while crop_h > 16 and abs(crop_w * 9 - crop_h * 16) > 16:
        crop_h -= 1
    return crop_w, crop_h


def _auto_solve_car_crop(rgb: np.ndarray) -> tuple[int, int, int, int]:
    """Pick a full-width 16:9 crop that keeps a dark headliner when the wheel still fits.

    When the headliner and the steering-wheel bottom cannot share one 16:9 window, the
    crop keeps the wheel. ``_seal_car_headliner`` then paints the missing roof band.
    """
    h, w = rgb.shape[:2]
    crop_w, crop_h = _sixteen_nine(w, h)
    x0 = max(0, (w - crop_w) // 2)
    luma = rgb.astype(np.float32).mean(axis=-1)
    cx0, cx1 = int(w * 0.28), int(w * 0.72)
    med = np.median(luma[:, cx0:cx1], axis=1)
    bright = med > 115
    runs: list[tuple[int, int]] = []
    i = 0
    while i < h:
        if bright[i]:
            j = i + 1
            while j < h and bright[j]:
                j += 1
            if j - i >= 28:
                runs.append((i, j))
            i = j
        else:
            i += 1
    windshield_y = runs[0][0] if runs else int(h * 0.2)
    dark = (luma[:, cx0:cx1] < 55).mean(axis=1)
    for start, _end in runs:
        pre = dark[max(0, start - 24):start]
        if start > 36 and (len(pre) == 0 or float(pre.mean()) > 0.28):
            windshield_y = start
            break
    need = int(math.ceil(4 * crop_h / float(OUT_H))) + 1
    wheel_bottom = _detect_wheel_bottom(rgb, windshield_y)
    y0_header = windshield_y - need
    if wheel_bottom is None:
        y0 = int(np.clip(y0_header, 0, h - crop_h))
    else:
        y0_wheel = int(math.ceil(wheel_bottom + 4 - crop_h))
        if y0_wheel <= y0_header:
            y0 = int(np.clip(y0_wheel, 0, y0_header))
        else:
            y0 = int(np.clip(y0_wheel, 0, h - crop_h))
    return (x0, y0, x0 + crop_w, y0 + crop_h)


def _detect_wheel_bottom(rgb: np.ndarray, windshield_y: int) -> float | None:
    """Bottom of the left-side steering wheel (dark rim, below the windshield)."""
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    roi_y = max(0, int(windshield_y) - 10)
    roi = gray[roi_y:, : int(w * 0.62)]
    if roi.shape[0] < 80:
        return None
    blur = cv2.medianBlur(roi, 5)
    circles = cv2.HoughCircles(
        blur, cv2.HOUGH_GRADIENT, dp=1.2, minDist=70, param1=100, param2=38, minRadius=100, maxRadius=160,
    )
    if circles is None:
        return None
    best_y = None
    for x, y, r in circles[0]:
        X, Y, R = float(x), float(y + roi_y), float(r)
        # The wheel is the highest dark rim under the glass, not a shadow in the footwell.
        if X > w * 0.46 or Y < windshield_y + 40 or Y > windshield_y + 0.55 * h:
            continue
        yy, xx = np.ogrid[:h, :w]
        rr = np.sqrt((xx - X) ** 2 + (yy - Y) ** 2)
        rim = (rr > R * 0.72) & (rr < R * 0.98)
        if int(rim.sum()) < 30 or float(gray[rim].mean()) > 88:
            continue
        if best_y is None or Y < best_y[0]:
            best_y = (Y, Y + R)
    return None if best_y is None else float(best_y[1])


def _sample_header_color(rgb: np.ndarray, crop) -> tuple[int, int, int]:
    """Dark A-pillar / headliner color sampled above and beside the windshield."""
    x0, y0, x1, _y1 = crop
    h, _w = rgb.shape[:2]
    y_a, y_b = max(0, y0 - 100), min(h, y0 + 28)
    region = rgb[y_a:y_b, x0:x1]
    if region.size == 0:
        return (16, 16, 20)
    f = region.astype(np.float32)
    luma = f.mean(axis=-1)
    sat = f.max(axis=-1) - f.min(axis=-1)
    dark = (luma < 46) & (sat < 38)
    if int(dark.sum()) < 40:
        dark = luma < 72
    if int(dark.sum()) < 8:
        return (16, 16, 20)
    med = np.median(f[dark], axis=0)
    return tuple(int(np.clip(round(float(v)), 0, 255)) for v in med)


def _seal_car_headliner(base, alpha, glass, crop, rgb):
    """Force a solid dark roof band so windshield glass cannot reach output y=0..3."""
    x0, y0, x1, y1 = crop
    need = int(math.ceil(4 * (y1 - y0) / float(OUT_H))) + 1
    block_a = alpha[y0:y0 + need, x0:x1]
    block = rgb[y0:y0 + need, x0:x1].astype(np.float32)
    luma = block.mean(axis=-1) if block.size else np.zeros((1, 1), np.float32)
    solid_dark = block_a.size and float(np.min(block_a)) >= 0.999 and float(np.median(luma)) <= 70 and float((luma > 90).mean()) <= 0.2
    if solid_dark:
        return base, alpha, glass
    color = _sample_header_color(rgb, crop)
    base = base.copy()
    alpha = alpha.copy()
    glass = glass.copy()
    base[y0:y0 + need, x0:x1] = color
    alpha[y0:y0 + need, x0:x1] = 1.0
    glass[y0:y0 + need, x0:x1] = False
    return base, alpha, glass


def _palette_plus(pal: Palette, hexes: list[str]) -> Palette:
    colors = list(pal.hex_colors)
    have = {c.lower() for c in colors}
    for hx in hexes:
        if hx.lower() not in have:
            colors.append(hx)
            have.add(hx.lower())
    return Palette(pal.name + "_ext", colors, roles=dict(pal.roles))


def _ellipse_point(cx: float, cy: float, ax: float, ay: float, deg: float) -> tuple[float, float]:
    t = math.radians(deg)
    return cx + ax * math.cos(t), cy + ay * math.sin(t)


def _blit_rgba(dst: np.ndarray, src: np.ndarray, x0: int, y0: int) -> None:
    sh, sw = src.shape[:2]
    height, width = dst.shape[:2]
    sx0, sy0 = max(0, -x0), max(0, -y0)
    dx0, dy0 = max(0, x0), max(0, y0)
    dx1, dy1 = min(width, x0 + sw), min(height, y0 + sh)
    if dx1 <= dx0 or dy1 <= dy0:
        return
    patch = src[sy0:sy0 + (dy1 - dy0), sx0:sx0 + (dx1 - dx0)]
    keep = patch[..., 3:4] > 0
    dst[dy0:dy1, dx0:dx1] = np.where(keep, patch, dst[dy0:dy1, dx0:dx1])


def _paint_arm_quad(canvas: np.ndarray, p, q, width_p: float, width_q: float, color) -> None:
    dx, dy = q[0] - p[0], q[1] - p[1]
    length = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / length, dx / length
    pts = np.array([
        [p[0] + nx * width_p, p[1] + ny * width_p],
        [p[0] - nx * width_p, p[1] - ny * width_p],
        [q[0] - nx * width_q, q[1] - ny * width_q],
        [q[0] + nx * width_q, q[1] + ny * width_q],
    ], np.int32)
    cv2.fillConvexPoly(canvas, pts, color)


def _stamp_glove(canvas: np.ndarray, wrist, deg: float) -> None:
    sprite = np.zeros((9, 11, 4), np.uint8)
    sprite[1:8, 1:10] = (74, 52, 36, 255)
    sprite[2:7, 2:9] = (114, 80, 54, 255)
    sprite[3:5, 3:7] = (158, 118, 80, 255)
    turned = Image.fromarray(sprite, "RGBA").rotate(-(deg + 90.0), resample=Image.Resampling.NEAREST, expand=True)
    arr = np.asarray(turned)
    x = int(round(wrist[0])) - arr.shape[1] // 2
    y = int(round(wrist[1])) - arr.shape[0] // 2
    _blit_rgba(canvas, arr, x, y)


def _pack_centered_sheet(frames: list[Image.Image], center) -> tuple[Image.Image, list[int]]:
    wx, wy = int(center[0]), int(center[1])
    boxes = []
    for fr in frames:
        ys, xs = np.nonzero(np.asarray(fr)[..., 3] > 0)
        if len(xs) == 0:
            boxes.append((wx, wy, wx, wy))
        else:
            boxes.append((int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())))
    half_w = int(max(max(wx - b[0], b[2] - wx) for b in boxes)) + 2
    half_h = int(max(max(wy - b[1], b[3] - wy) for b in boxes)) + 2
    half_h = max(half_h, 179 - wy + 2)
    half_w = max(half_w, 8)
    cw, ch = 2 * half_w, 2 * half_h
    sheet = Image.new("RGBA", (cw * len(frames), ch), (0, 0, 0, 0))
    for i, fr in enumerate(frames):
        cell = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        ox, oy = wx - cw // 2, wy - ch // 2
        src = fr.crop((max(0, ox), max(0, oy), min(fr.width, ox + cw), min(fr.height, oy + ch)))
        cell.paste(src, (max(0, ox) - ox, max(0, oy) - oy))
        sheet.paste(cell, (i * cw, 0))
    return sheet, [cw, ch]


def _build_driver_hands_sheet(wheel_cfg, crop_box, wheel_pos, pal):
    """IK gloves on the rim plus forearms pinned to y=179. Not baked into the photo wheel."""
    s = _scale(crop_box)
    cx, cy = float(wheel_pos[0]), float(wheel_pos[1])
    ox, oy = wheel_cfg["outer"]
    ix, iy = wheel_cfg["inner"]
    rx = (ox * 0.64 + ix * 0.36) * s
    ry = (oy * 0.64 + iy * 0.36) * s
    inner = (ix * s, iy * s)
    neutral = [_ellipse_point(cx, cy, rx, ry, deg) for deg in HAND_GRIP_DEG]
    shoulders = (
        (float(np.clip(neutral[0][0] - 16.0, 2, OUT_W - 3)), 179.0),
        (float(np.clip(neutral[1][0] + 16.0, 2, OUT_W - 3)), 179.0),
    )
    jacket = (22, 24, 30, 255)
    cuff = (54, 48, 40, 255)
    frames = []
    for ang in WHEEL_ANGLES:
        canvas = np.zeros((OUT_H, OUT_W, 4), np.uint8)
        for grip_deg, shoulder in zip(HAND_GRIP_DEG, shoulders):
            wrist = _ellipse_point(cx, cy, rx, ry, grip_deg + ang)
            _paint_arm_quad(canvas, wrist, shoulder, 3.3, 5.6, jacket)
            along = ((shoulder[0] - wrist[0]), (shoulder[1] - wrist[1]))
            norm = math.hypot(*along) or 1.0
            cuff_at = (wrist[0] + along[0] / norm * 7.0, wrist[1] + along[1] / norm * 7.0)
            _paint_arm_quad(canvas, wrist, cuff_at, 3.8, 4.4, cuff)
            sx = int(round(shoulder[0]))
            canvas[179, max(0, sx - 4):min(OUT_W, sx + 5)] = jacket
            _stamp_glove(canvas, wrist, grip_deg + ang)
        yy, xx = np.mgrid[0:OUT_H, 0:OUT_W]
        hole = ((xx - cx) / max(inner[0] * 0.90, 1.0)) ** 2 + ((yy - cy) / max(inner[1] * 0.90, 1.0)) ** 2 <= 1.0
        canvas[hole, 3] = 0
        frames.append(Image.fromarray(canvas, "RGBA"))
    sheet, cell = _pack_centered_sheet(frames, wheel_pos)
    ext = _palette_plus(pal, ["#2a2018", "#4a3424", "#725436", "#9e7652", "#16181e", "#36302a"])
    return _q(sheet, ext, dither=False), cell, neutral, (cx, cy), inner


def _is_green_screen_cockpit(rgb: np.ndarray) -> bool:
    """Return True when the upper sky region is a chroma-key green screen backdrop."""
    h, w = rgb.shape[:2]
    mx = max(4, int(w * 0.05))
    top = rgb[int(h * 0.14):int(h * 0.38), mx:w - mx].astype(np.int16)
    if top.size == 0:
        return False
    r, g, b = top[..., 0], top[..., 1], top[..., 2]
    green = (g > 65) & ((g - r) > 14) & ((g - b) > 14)
    return float(green.mean()) >= 0.55


def _green_key_cockpit(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, tuple[int, int]]:
    """Key a chroma-key green screen motorcycle cockpit, suppress spill, and strip studio floor/rods."""
    h, w = rgb.shape[:2]
    f = rgb.astype(np.int16)
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    green = (g > 55) & ((g - r) > 14) & ((g - b) > 14)

    # Clean horizontal wall extent in upper green zone (trims narrow studio backdrop poles at edges)
    col_g = green[int(h * 0.16):int(h * 0.38), :].mean(axis=0)
    vc = np.nonzero(col_g > 0.85)[0]
    x_lo, x_hi = (int(vc.min()), int(vc.max()) + 1) if len(vc) > w * 0.70 else (0, w)

    green_soft = green | (_dilate(green, 2) & ((g - np.maximum(r, b)) > 8))
    _n, lbl = cv2.connectedComponents(green_soft.astype(np.uint8), connectivity=4)
    sky_ids = set(np.unique(lbl[int(h * 0.18):int(h * 0.34), x_lo + 10:x_hi - 10]).tolist())
    side_ids = (
        set(np.unique(lbl[:, min(w - 1, x_lo + 4)]).tolist())
        | set(np.unique(lbl[:, max(0, x_hi - 5)]).tolist())
    )

    # Also key enclosed bright or strongly chroma-green pockets (e.g. gaps under arms, between handlebars & tank)
    top_med = np.median(rgb[int(h * 0.18):int(h * 0.36), x_lo + 30:x_hi - 30].reshape(-1, 3), axis=0)
    wall_dist = np.linalg.norm(rgb.astype(np.float32) - top_med[None, None, :], axis=-1)
    strong_green = (g > 45) & ((g - r) > 32) & ((g - b) > 32)
    bright_wall = (green & (wall_dist < 62.0)) | strong_green
    n_bw, lbl_bw, st_bw, _ = cv2.connectedComponentsWithStats(bright_wall.astype(np.uint8))
    pocket_bg = np.zeros((h, w), bool)
    for i in range(1, n_bw):
        if st_bw[i, cv2.CC_STAT_AREA] >= 250:
            pocket_bg |= (lbl_bw == i)
    bg = np.isin(lbl, list((sky_ids | side_ids) - {0})) | pocket_bg

    # Strip studio floor and dark horizontal baseboard crease if green wall ends above bottom of frame
    pure_green = (g > 45) & ((g - r) > 20) & ((g - b) > 20)
    wall_rows = np.nonzero(pure_green[:, x_lo + 20:x_hi - 20].mean(axis=1) > 0.30)[0]
    wall_bot = int(wall_rows.max()) if len(wall_rows) else h
    if wall_bot < h - 12:
        hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
        fl_zone = np.zeros((h, w), bool)
        fl_zone[max(0, wall_bot - 6):, :] = True
        brown = (r > b + 28) & (r > g + 10) & (r > 60)
        fl_cand = fl_zone & (~brown) & (hsv[..., 2] > 120) & (hsv[..., 1] < 95)
        _nf, flbl = cv2.connectedComponents(fl_cand.astype(np.uint8), connectivity=4)
        edge_f = (
            set(np.unique(flbl[min(h - 1, wall_bot + 16):, 0:25]).tolist())
            | set(np.unique(flbl[min(h - 1, wall_bot + 16):, w - 25:w]).tolist())
            | set(np.unique(flbl[h - 1, :int(w * 0.25)]).tolist())
            | set(np.unique(flbl[h - 1, int(w * 0.75):]).tolist())
        ) - {0}
        floor_mask = np.isin(flbl, list(edge_f))
        # Clear dark horizontal baseboard shadow sitting directly above floor_mask around wall_bot
        seam_band = np.zeros((h, w), bool)
        gray_raw = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        y_sa = max(0, wall_bot - 14)
        y_sb = min(h, wall_bot + 42)
        for x in range(w):
            below_idx = np.nonzero(floor_mask[max(0, wall_bot):y_sb, x])[0]
            if not len(below_idx):
                continue
            yb_x = max(0, wall_bot) + int(below_idx.min())
            above_idx = np.nonzero(bg[max(0, wall_bot - 30):min(h, wall_bot + 10), x])[0]
            ya_x = (max(0, wall_bot - 30) + int(above_idx.max())) if len(above_idx) else y_sa
            if 0 <= yb_x - ya_x <= 42:
                col_slice = slice(ya_x, yb_x + 1)
                non_brown_dark = (~brown[col_slice, x]) & (gray_raw[col_slice, x] < 85)
                seam_band[col_slice, x] |= non_brown_dark
        # Also peel any residual thin neutral baseboard shadow touching floor_mask directly
        seam_band |= fl_zone & _dilate(floor_mask, 8) & (~brown) & (gray_raw < 65)
        bg |= floor_mask | seam_band

    bg |= _dilate(bg, 1) & ((g - np.maximum(r, b)) > 10)
    fg = ~bg

    # Connected-component cleanup: drop floating specks, top backdrop bars, and thin side stand rods
    n2, lbl2, st2, _ = cv2.connectedComponentsWithStats(fg.astype(np.uint8))
    fg_clean = np.zeros((h, w), bool)
    for i in range(1, n2):
        area = st2[i, cv2.CC_STAT_AREA]
        top_i = st2[i, cv2.CC_STAT_TOP]
        left_i = st2[i, cv2.CC_STAT_LEFT]
        w_i = st2[i, cv2.CC_STAT_WIDTH]
        bot_i = top_i + st2[i, cv2.CC_STAT_HEIGHT]
        if area < 600 or bot_i < int(h * 0.35):
            continue
        if top_i < 80 and w_i < 55 and (left_i < 24 or left_i + w_i > w - 24):
            continue
        fg_clean |= (lbl2 == i)

    # Suppress green spill on foreground chrome & glossy black paint
    out = rgb.copy()
    fo = out.astype(np.int16)
    ro, go, bo = fo[..., 0], fo[..., 1], fo[..., 2]
    max_rb = np.maximum(ro, bo)
    spill = fg_clean & (go > max_rb + 4)
    out[spill, 1] = np.clip((max_rb[spill] * 3 + np.minimum(ro, bo)[spill]) // 4, 0, 255).astype(np.uint8)
    return out, fg_clean, (x_lo, x_hi)


def _find_handlebar_y(rgb: np.ndarray, fg: np.ndarray | None = None) -> int:
    """Y of the chrome bar under the cluster. Tank caps sit below this line."""
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    h, w = gray.shape
    if fg is not None:
        center_fg = fg[:, int(w * 0.40):int(w * 0.60)]
        fg_rows = np.nonzero(center_fg.any(axis=1))[0]
        if len(fg_rows):
            y_cluster_top = int(fg_rows.min())
            bar_band = (gray > 140) & fg
            ya = min(h - 20, y_cluster_top + 65)
            yb = min(h - 10, y_cluster_top + 175)
            row_score = bar_band[:, int(w * 0.25):int(w * 0.75)].mean(axis=1)
            smooth = np.convolve(row_score, np.ones(11) / 11.0, mode="same")
            seg = smooth[ya:yb]
            if len(seg) and float(seg.max()) > 0.02:
                return int(ya + int(np.argmax(seg)))
    x0, x1 = int(w * 0.12), int(w * 0.88)
    bright_mask = gray > 155
    if fg is not None:
        bright_mask &= fg
    bright = bright_mask[:, x0:x1].mean(axis=1)
    smooth = np.convolve(bright, np.ones(11) / 11.0, mode="same")
    ya, yb = int(h * 0.28), int(h * 0.78)
    segment = smooth[ya:yb]
    peaks = []
    for i in range(3, len(segment) - 3):
        if segment[i] >= segment[i - 1] and segment[i] >= segment[i + 1] and segment[i] > 0.05:
            y = ya + i
            above = gray[max(0, y - 130):max(0, y - 8), int(w * 0.30):int(w * 0.70)]
            dark = float((above < 60).mean()) if above.size else 0.0
            peaks.append((float(segment[i]) * (0.35 + dark), y))
    if not peaks:
        return int(h * 0.48)
    peaks.sort(reverse=True)
    return int(peaks[0][1])


def _detect_chrome_bezel_dials(rgb: np.ndarray, fg: np.ndarray, handlebar_y: int) -> list[dict]:
    """Detect twin side-by-side bright chrome bezel rings at the crown of the central cluster."""
    h, w = rgb.shape[:2]
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    center_fg = fg[:, int(w * 0.40):int(w * 0.60)]
    fg_rows = np.nonzero(center_fg.any(axis=1))[0]
    if not len(fg_rows):
        return []
    y_cluster_top = int(fg_rows.min())
    gx0, gx1 = int(w * 0.34), int(w * 0.66)
    gy0 = max(0, y_cluster_top - 4)
    gy1 = min(h - 1, min(handlebar_y - 8, y_cluster_top + 96))
    if gy1 - gy0 < 32:
        return []
    roi_gray = gray[gy0:gy1, gx0:gx1]
    roi_fg = fg[gy0:gy1, gx0:gx1]
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))

    for thr in (170, 155, 145, 180):
        rim = (roi_gray >= thr) & roi_fg
        rim_c = cv2.morphologyEx(rim.astype(np.uint8), cv2.MORPH_CLOSE, kernel) > 0
        nr, _rlbl, rst, _ = cv2.connectedComponentsWithStats(rim_c.astype(np.uint8), connectivity=8)
        rings = []
        for i in range(1, nr):
            bx = int(rst[i, cv2.CC_STAT_LEFT])
            by = int(rst[i, cv2.CC_STAT_TOP])
            bw = int(rst[i, cv2.CC_STAT_WIDTH])
            bh = int(rst[i, cv2.CC_STAT_HEIGHT])
            area = int(rst[i, cv2.CC_STAT_AREA])
            if bw < 42 or bh < 32 or bw > 160 or bh > 160 or by > 26:
                continue
            aspect = min(bw, bh) / max(1.0, max(bw, bh))
            if aspect < 0.55:
                continue
            cx = float(gx0 + bx + bw * 0.5)
            cy = float(gy0 + by + bh * 0.5)
            if cy >= handlebar_y + 8:
                continue
            rings.append({"x": cx, "y": cy, "rx": float(bw * 0.5), "ry": float(bh * 0.5), "area": area})
        if len(rings) >= 2:
            best = None
            for i in range(len(rings)):
                for j in range(i + 1, len(rings)):
                    a, b = rings[i], rings[j]
                    if abs(a["y"] - b["y"]) > 16:
                        continue
                    if max(a["rx"], b["rx"]) / max(1.0, min(a["rx"], b["rx"])) > 1.28:
                        continue
                    dx = abs(a["x"] - b["x"])
                    avg_rx = 0.5 * (a["rx"] + b["rx"])
                    if dx < 1.65 * avg_rx or dx > 3.1 * avg_rx:
                        continue
                    mid_x = 0.5 * (a["x"] + b["x"])
                    score = a["area"] + b["area"] - abs(a["y"] - b["y"]) * 40.0 - abs(mid_x - w * 0.5) * 4.0
                    if best is None or score > best[0]:
                        best = (score, a, b)
            if best is not None:
                pair = sorted((best[1], best[2]), key=lambda item: item["x"])
                dials = []
                for kind, cand in zip(("rpm", "speed"), pair):
                    rx = float(cand["rx"] * 0.84)
                    ry = float(cand["ry"] * 0.80)
                    dials.append({
                        "kind": kind,
                        "center": (float(cand["x"]), float(cand["y"])),
                        "rx": rx,
                        "ry": ry,
                        "face_r": float(min(rx, ry)),
                        "bezel_r": int(round(max(cand["rx"], cand["ry"]))),
                        "min_deg": 125,
                        "max_deg": 395,
                        "color": "#ff5838" if kind == "rpm" else "#eef6ff",
                        "face_std": 45.0,
                    })
                return dials
    return []


def _auto_detect_cluster_dials(rgb: np.ndarray, fg: np.ndarray | None = None) -> tuple[list[dict], int]:
    """Two mechanical gauges above the bars. Tank caps, badges and highlights are rejected."""
    handlebar_y = _find_handlebar_y(rgb, fg=fg)
    h, w = rgb.shape[:2]
    if fg is not None:
        bezel_dials = _detect_chrome_bezel_dials(rgb, fg, handlebar_y)
        if len(bezel_dials) == 2:
            return bezel_dials, handlebar_y

    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    gray_masked = np.where(fg, gray, 0).astype(np.uint8) if fg is not None else gray
    y0, y1 = int(h * 0.12), min(h - 1, handlebar_y + 8)
    x0, x1 = int(w * 0.18), int(w * 0.82)
    if y1 - y0 < 40:
        return [], handlebar_y
    blur = cv2.medianBlur(gray_masked[y0:y1, x0:x1], 5)
    found: list[dict] = []
    for param2 in (46, 40, 34, 28, 22):
        circles = cv2.HoughCircles(
            blur, cv2.HOUGH_GRADIENT, dp=1.1, minDist=46, param1=90, param2=param2, minRadius=30, maxRadius=96,
        )
        if circles is None:
            continue
        raw = []
        yy, xx = np.ogrid[:h, :w]
        for x, y, r in circles[0]:
            X, Y, R = float(x + x0), float(y + y0), float(r)
            if Y >= handlebar_y + 8 or not (w * 0.22 < X < w * 0.78):
                continue
            if fg is not None and not fg[int(round(Y)), int(round(X))]:
                continue
            rr = np.sqrt((xx - X) ** 2 + (yy - Y) ** 2)
            face = rr < R * 0.62
            if int(face.sum()) < 40:
                continue
            if fg is not None and float(fg[face].mean()) < 0.80:
                continue
            med = float(np.median(gray[face]))
            std = float(gray[face].std())
            if med > 145 or std < 12:
                continue
            raw.append({"x": X, "y": Y, "r": R, "med": med, "std": std})
        kept = []
        for cand in sorted(raw, key=lambda item: -item["r"]):
            if all(math.hypot(cand["x"] - k["x"], cand["y"] - k["y"]) > 0.72 * max(cand["r"], k["r"]) for k in kept):
                kept.append(cand)
        if len(kept) >= 2:
            found = kept
            break
        if kept:
            found = kept
    best = None
    for i in range(len(found)):
        for j in range(i + 1, len(found)):
            a, b = found[i], found[j]
            if abs(a["y"] - b["y"]) > 48:
                continue
            ratio = max(a["r"], b["r"]) / max(1.0, min(a["r"], b["r"]))
            if ratio > 1.65:
                continue
            dx = abs(a["x"] - b["x"])
            if dx < 0.7 * max(a["r"], b["r"]) or dx > 3.4 * max(a["r"], b["r"]):
                continue
            score = a["std"] + b["std"] + a["r"] + b["r"] - abs(a["y"] - b["y"])
            if best is None or score > best[0]:
                best = (score, a, b)
    if best is None:
        return [], handlebar_y
    pair = sorted((best[1], best[2]), key=lambda item: item["x"])
    dials = []
    for kind, cand in zip(("rpm", "speed"), pair):
        if cand["y"] >= handlebar_y + 8:
            continue
        fr = float(cand["r"] * 0.74)
        dials.append({
            "kind": kind,
            "center": (float(cand["x"]), float(cand["y"])),
            "rx": fr,
            "ry": fr,
            "face_r": fr,
            "bezel_r": int(round(cand["r"])),
            "min_deg": 125,
            "max_deg": 395,
            "color": "#ff5838" if kind == "rpm" else "#eef6ff",
            "face_std": float(cand["std"]),
        })
    return dials, handlebar_y


def _paint_clean_raw_dials(rgb: np.ndarray, dials: list[dict]) -> tuple[np.ndarray, np.ndarray]:
    """Replace AI gibberish & baked needles inside each dial face with clean dark charcoal interior."""
    out = rgb.copy()
    h, w = out.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    erased = np.zeros((h, w), bool)
    for d in dials:
        cx, cy = d["center"]
        rx = float(d.get("rx", d["face_r"]))
        ry = float(d.get("ry", d["face_r"]))
        ell = np.sqrt(((xx - cx) / max(rx, 1.0)) ** 2 + ((yy - cy) / max(ry, 1.0)) ** 2)
        face = ell <= 1.0
        shade = 1.0 - 0.35 * (np.clip(ell, 0.0, 1.0) ** 2.2)
        base_col = np.array([24.0, 28.0, 36.0], np.float32)
        fill = np.clip(base_col[None, None, :] * shade[..., None], 10, 40).astype(np.uint8)
        out[face] = fill[face]
        ring = (ell >= 0.86) & (ell <= 1.04)
        out[ring] = (14, 16, 22)
        erased |= face
    return out, erased


def _paint_pixel_dial_ticks(cockpit: Image.Image, dials_px: list[dict]) -> Image.Image:
    """Stamp crisp 1px pixel-art radial tick marks and subtle center cap onto 320x180 analog dials."""
    arr = np.asarray(cockpit).copy()
    h, w = arr.shape[:2]
    for d in dials_px:
        cx, cy = float(d["center_px"][0]), float(d["center_px"][1])
        rx_px = float(d.get("rx_px", d["face_r"]))
        ry_px = float(d.get("ry_px", d["face_r"]))
        n_ticks = 9
        min_d, max_d = float(d["min_deg"]), float(d["max_deg"])
        for i in range(n_ticks):
            ang = math.radians(min_d + (max_d - min_d) * (i / float(n_ticks - 1)))
            major = (i % 2 == 0)
            redline = (d["kind"] == "rpm" and i >= n_ticks - 2)
            col = (212, 68, 56, 255) if redline else ((210, 218, 228, 255) if major else (136, 146, 160, 255))
            t0 = 0.62 if major else 0.72
            for t_s in (t0, 0.88):
                px = int(round(cx + math.cos(ang) * rx_px * t_s))
                py = int(round(cy + math.sin(ang) * ry_px * t_s))
                if 0 <= px < w and 0 <= py < h and arr[py, px, 3] == 255:
                    arr[py, px] = col
        icx, icy = int(round(cx)), int(round(cy))
        if 0 <= icx < w and 0 <= icy < h and arr[icy, icx, 3] == 255:
            arr[icy, icx] = (72, 80, 92, 255)
    return Image.fromarray(arr, "RGBA")


def _segment_cruiser_auto(rgb: np.ndarray, dials: list[dict], handlebar_y: int) -> np.ndarray:
    """Cut the rider's bike out of a non-green-screen road photo (fallback only)."""
    h, w = rgb.shape[:2]
    f = rgb.astype(np.float32)
    red, green, blue = f[..., 0], f[..., 1], f[..., 2]
    luma = f.mean(axis=-1)
    sat = f.max(axis=-1) - f.min(axis=-1)
    yy = np.arange(h)[:, None]
    gauge_top = min(d["center"][1] - d["face_r"] for d in dials)
    road = (yy < gauge_top - 12) & (sat < 48) & (luma > 40) & (luma < 215)
    chrome = (luma > 145) & (sat < 55) & (yy > gauge_top - 70)
    brown = (red > 75) & (red > green + 8) & (green + 5 > blue) & (red < 210) & (yy > gauge_top - 20)
    tank = (luma < 95) & (yy > handlebar_y - 36)
    seed = (chrome | brown | tank).astype(np.uint8)
    for dial in dials:
        cv2.circle(seed, (int(dial["center"][0]), int(dial["center"][1])), int(dial["bezel_r"]), 1, -1)
    road_e = cv2.erode(road.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))) > 0
    seed = cv2.dilate(seed, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))) > 0
    seed &= ~road_e
    mask = np.full((h, w), cv2.GC_PR_BGD, np.uint8)
    mask[road_e] = cv2.GC_BGD
    mask[:max(0, int(gauge_top - 18)), :] = cv2.GC_PR_BGD
    mask[road_e] = cv2.GC_BGD
    mask[seed] = cv2.GC_FGD
    probable = (yy > gauge_top - 16) & ~road_e
    pr = probable & (mask == cv2.GC_PR_BGD)
    mask[pr] = cv2.GC_PR_FGD
    bgm = np.zeros((1, 65), np.float64)
    fgm = np.zeros((1, 65), np.float64)
    cv2.grabCut(np.ascontiguousarray(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)), mask, None, bgm, fgm, 5, cv2.GC_INIT_WITH_MASK)
    out = (mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD)
    inv = (~out).astype(np.uint8)
    n, lbl, st, _ = cv2.connectedComponentsWithStats(inv)
    for i in range(1, n):
        if st[i, cv2.CC_STAT_AREA] < 900 and st[i, cv2.CC_STAT_TOP] > gauge_top - 30:
            out[lbl == i] = True
    return out


def _auto_solve_cruiser_crop(
    rgb: np.ndarray,
    handlebar_y: int,
    dials: list[dict] | None = None,
    clean_x: tuple[int, int] | None = None,
) -> tuple[int, int, int, int]:
    h, w = rgb.shape[:2]
    x_lo, x_hi = clean_x if clean_x is not None else (0, w)
    avail_w = max(64, x_hi - x_lo)
    crop_w = (avail_w // 16) * 16
    crop_h = crop_w * 9 // 16
    if crop_h > h:
        crop_w, crop_h = _sixteen_nine(w, h)
        x0 = max(0, (w - crop_w) // 2)
    else:
        x0 = x_lo + (avail_w - crop_w) // 2
    if dials and len(dials) >= 2:
        avg_dy = 0.5 * (dials[0]["center"][1] + dials[1]["center"][1])
        # Land the twin gauges cleanly at y ≈ 84px (< 90) so the entire upper half stays wide-open sky.
        y0 = int(np.clip(round(avg_dy - 0.468 * crop_h), 0, h - crop_h))
    else:
        y0 = int(np.clip(round(handlebar_y - 0.52 * crop_h), 0, h - crop_h))
    return (x0, y0, x0 + crop_w, y0 + crop_h)


def _evaluate_green_cruiser_candidate(rgb: np.ndarray) -> dict | None:
    """Evaluate a green-screen cruiser candidate using automated keying, dial detection, and open-sky QC."""
    if not _is_green_screen_cockpit(rgb):
        return None
    clean_rgb, fg, clean_x = _green_key_cockpit(rgb)
    dials, handlebar_y = _auto_detect_cluster_dials(clean_rgb, fg=fg)
    if len(dials) != 2 or any(d["center"][1] >= handlebar_y + 8 for d in dials):
        return None
    cb = _auto_solve_cruiser_crop(clean_rgb, handlebar_y, dials=dials, clean_x=clean_x)
    pre = _preframe_16_9(clean_rgb, fg.astype(np.float32), cb, alpha_cut=0.45)
    gauge_top_raw = min(d["center"][1] - float(d.get("ry", d["face_r"])) for d in dials)
    hy = int(round(np.clip(raw_to_px(rgb.shape[1] / 2.0, gauge_top_raw - 16.0, cb)[1], 48.0, 72.0)))
    sky_qc = qc_moto_cockpit_open_sky(pre, hy)
    if not sky_qc["ok"]:
        return None
    return {
        "clean_rgb": clean_rgb,
        "fg": fg,
        "clean_x": clean_x,
        "dials": dials,
        "handlebar_y": handlebar_y,
        "crop_box": cb,
        "horizon_y": hy,
        "sky_qc": sky_qc,
        "green_screen": True,
    }


def _prepare_cruiser_rgb(force: bool = False) -> tuple[np.ndarray, dict]:
    """Load or generate a clean green-screen cruiser cockpit passing automated dial & open-sky QC."""
    raw_path = CACHE / "cruiser_moto_cockpit_raw.png"
    report: dict = {"attempted": False, "api_error": None, "adopted_seed": None, "candidates": []}

    # If the cached raw is already a verified green-screen cockpit passing all automated checks, reuse it.
    if raw_path.is_file() and not force:
        rgb = np.asarray(Image.open(raw_path).convert("RGB"))
        checked = _evaluate_green_cruiser_candidate(rgb)
        if checked is not None:
            sidecar = siliconflow_client.read_sidecar(raw_path)
            report["adopted_seed"] = sidecar.get("seed", CRUISER_SEEDS[0])
            _CRUISER_REFRESH.clear()
            _CRUISER_REFRESH.update(report)
            return rgb, {"adopted": True, **checked}

    report["attempted"] = True
    best = None
    errors: list[str] = []
    for seed in CRUISER_SEEDS:
        out = CACHE / f"cruiser_moto_cockpit_seed{seed}_raw.png"
        try:
            if not out.is_file() or force:
                siliconflow_client.flux_or_kolors(
                    CRUISER_COCKPIT_PROMPT, negative=CRUISER_COCKPIT_NEGATIVE,
                    size=(1024, 1024), seed=int(seed), out=out,
                )
        except Exception as exc:  # noqa: BLE001 - surfaced in build summary
            errors.append(f"seed {seed}: {type(exc).__name__}: {exc}")
            report["candidates"].append({"seed": int(seed), "error": type(exc).__name__})
            continue
        rgb = np.asarray(Image.open(out).convert("RGB"))
        checked = _evaluate_green_cruiser_candidate(rgb)
        if checked is not None:
            sky_clear = float(checked["sky_qc"]["metrics"]["top_sky_clear"])
            corner_pen = float(checked["sky_qc"]["metrics"]["left_corner_opaque"] + checked["sky_qc"]["metrics"]["right_corner_opaque"])
            score = sky_clear * 10.0 - corner_pen * 8.0
            report["candidates"].append({
                "seed": int(seed),
                "ok": True,
                "top_sky_clear": sky_clear,
                "horizon_y": checked["horizon_y"],
                "dials": len(checked["dials"]),
            })
            if best is None or score > best[0]:
                best = (score, int(seed), rgb, checked)
        else:
            report["candidates"].append({"seed": int(seed), "ok": False})
    if errors:
        report["api_error"] = "; ".join(errors)[:500]
    if best is not None:
        _score, seed, rgb, checked = best
        report["adopted_seed"] = seed
        src_seed = CACHE / f"cruiser_moto_cockpit_seed{seed}_raw.png"
        raw_path.write_bytes(src_seed.read_bytes())
        src_json = Path(str(src_seed) + ".json")
        if src_json.is_file():
            Path(str(raw_path) + ".json").write_bytes(src_json.read_bytes())
        _CRUISER_REFRESH.clear()
        _CRUISER_REFRESH.update(report)
        return rgb, {"adopted": True, **checked}
    _CRUISER_REFRESH.clear()
    _CRUISER_REFRESH.update(report)
    raise RuntimeError(f"cruiser green-screen cockpit generation failed QC: {report}")


# ---------------------------------------------------------------------------
# Glass segmentation (car_fpv)
# ---------------------------------------------------------------------------

def _segment_glass(rgb: np.ndarray, crop_box, polys: dict, blockers: list, forbid: np.ndarray) -> np.ndarray:
    h, w = rgb.shape[:2]
    x0, y0, x1, y1 = crop_box
    poly_all = _poly_mask((h, w), polys.values()) & ~forbid
    blk = _poly_mask((h, w), blockers) if blockers else np.zeros((h, w), bool)
    # blockers (mirrors, stems, consoles) are measured tightly: only a 2px rim is left to grabCut
    seed_fg = _erode(poly_all & ~_dilate(forbid, 6), 9) & ~_dilate(blk, 2)
    m = np.full((h, w), cv2.GC_BGD, np.uint8)
    m[_dilate(poly_all, 12)] = cv2.GC_PR_BGD
    m[poly_all] = cv2.GC_PR_FGD
    m[blk] = cv2.GC_PR_BGD
    m[_erode(blk, 2)] = cv2.GC_BGD
    m[forbid] = cv2.GC_BGD
    m[seed_fg] = cv2.GC_FGD
    roi = np.ascontiguousarray(cv2.cvtColor(rgb[y0:y1, x0:x1], cv2.COLOR_RGB2BGR))
    sub = np.ascontiguousarray(m[y0:y1, x0:x1])
    bgm = np.zeros((1, 65), np.float64)
    fgm = np.zeros((1, 65), np.float64)
    cv2.grabCut(roi, sub, None, bgm, fgm, 6, cv2.GC_INIT_WITH_MASK)
    glass = np.zeros((h, w), bool)
    glass[y0:y1, x0:x1] = (sub == cv2.GC_FGD) | (sub == cv2.GC_PR_FGD)
    glass &= _dilate(poly_all, 12)
    # drop specks, close pinholes inside panes
    g8 = glass.astype(np.uint8)
    n, lbl, st, _ = cv2.connectedComponentsWithStats(g8)
    for i in range(1, n):
        if st[i, cv2.CC_STAT_AREA] < 60:
            glass[lbl == i] = False
    inv = (~glass).astype(np.uint8)
    n, lbl, st, _ = cv2.connectedComponentsWithStats(inv)
    for i in range(1, n):
        if st[i, cv2.CC_STAT_AREA] < 90 and (_erode(poly_all, 2) & (lbl == i)).any():
            glass[lbl == i] = True
    return glass


def _mask_polys_px(mask: np.ndarray, region_mask: np.ndarray, crop_box) -> list[list[float]]:
    sub = (mask & region_mask).astype(np.uint8)
    cnts, _ = cv2.findContours(sub, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not cnts:
        return []
    c = max(cnts, key=cv2.contourArea)
    c = cv2.approxPolyDP(c, 2.5, True)
    pts = []
    for (x, y) in c[:, 0, :]:
        px, py = raw_to_px(float(x), float(y), crop_box)
        pts.append([round(min(max(px, -0.5), OUT_W - 0.5), 1), round(min(max(py, -0.5), OUT_H - 0.5), 1)])
    return pts


def _poly_ratio(alpha: np.ndarray, poly_px: list, erode_px: int = 1) -> float:
    m = np.zeros(alpha.shape, np.uint8)
    cv2.fillPoly(m, [np.round(np.asarray(poly_px)).astype(np.int32)], 1)
    m = _erode(m > 0, erode_px)
    if not m.any():
        return 1.0
    return float((alpha[m] == 0).mean())


# ---------------------------------------------------------------------------
# Car cockpit
# ---------------------------------------------------------------------------

def _wheel_masks(shape, wcfg, rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    c = wcfg["center"]
    ax, ay = wcfg["outer"]
    outer = _ellipse_mask(shape, c, (ax, ay))
    # the dark leather rim edge can sit a few px outside the fitted ellipse
    band = _ellipse_mask(shape, c, (ax + 6, ay + 6)) & ~outer
    f = rgb.astype(np.float32)
    dark = (f.mean(axis=-1) < 80) & ((f.max(axis=-1) - f.min(axis=-1)) < 34)
    outer |= band & dark & _dilate(outer, 1)
    for _ in range(5):
        outer |= band & dark & _dilate(outer, 1)
    inner = _ellipse_mask(shape, c, wcfg["inner"])
    line = wcfg["hub_top"]
    poly = [*line, (line[-1][0], c[1] - wcfg["outer"][1] - 4), (line[0][0], c[1] - wcfg["outer"][1] - 4)]
    opening = _poly_mask(shape, [poly]) & inner
    if wcfg.get("see_through_tan"):
        # lower spoke gaps that show the tan knee panel behind the (blue-grey) wheel
        r, g, b = f[..., 0], f[..., 1], f[..., 2]
        tan = inner & (r > b + 14) & (r >= g) & (r > 24)
        yy = np.arange(shape[0])[:, None]
        tan &= yy > c[1]
        tan = cv2.morphologyEx(tan.astype(np.uint8), cv2.MORPH_OPEN, _disk(1)) > 0
        n, lbl, st, _ = cv2.connectedComponentsWithStats(tan.astype(np.uint8))
        keep = np.zeros(shape, bool)
        for i in range(1, n):
            if st[i, cv2.CC_STAT_AREA] >= 40:
                keep |= lbl == i
        opening = opening | keep
    wheel = outer & ~opening
    return wheel, opening, inner


def _render_wheel_frames(rgb: np.ndarray, wheel: np.ndarray, center, crop_box, pal: Palette, wheel_pos) -> tuple[Image.Image, list[int]]:
    x0, y0, x1, y1 = crop_box
    s = _scale(crop_box)
    ext_h_px = int(math.ceil((rgb.shape[0] - y0) * s / 5.0) * 5)
    ext_h_px = min(ext_h_px, 260)
    ext_h_raw = int(round(ext_h_px / s))
    while y0 + ext_h_raw > rgb.shape[0]:
        ext_h_px -= 5
        ext_h_raw = int(round(ext_h_px / s))
    region = (x0, y0, x1, y0 + ext_h_raw)
    layer = _premul(rgb, wheel.astype(np.float32))
    frames = []
    boxes = []
    for ang in WHEEL_ANGLES:
        mat = cv2.getRotationMatrix2D((float(center[0]), float(center[1])), -ang, 1.0)
        rot = cv2.warpAffine(layer, mat, (rgb.shape[1], rgb.shape[0]), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        small = _unpremul(_area_down(rot, region, (OUT_W, ext_h_px)))
        q = _q(small, pal)
        frames.append(q)
        a = np.asarray(q)[..., 3] > 0
        ys, xs = np.nonzero(a)
        boxes.append((xs.min(), ys.min(), xs.max(), ys.max()))
    wx, wy = wheel_pos
    half_w = int(max(max(wx - b[0], b[2] - wx) for b in boxes)) + 2
    half_h = int(max(max(wy - b[1], b[3] - wy) for b in boxes)) + 2
    cw, ch = 2 * half_w, 2 * half_h
    sheet = Image.new("RGBA", (cw * len(frames), ch), (0, 0, 0, 0))
    for i, fr in enumerate(frames):
        cell = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        ox, oy = wx - cw // 2, wy - ch // 2
        src = fr.crop((max(0, ox), max(0, oy), min(fr.width, ox + cw), min(fr.height, oy + ch)))
        cell.paste(src, (max(0, ox) - ox, max(0, oy) - oy))
        sheet.paste(cell, (i * cw, 0))
    return sheet, [cw, ch]


def _build_car(vid: str, cfg: dict) -> dict:
    rgb = _load_raw(f"{vid}_cockpit")
    h, w = rgb.shape[:2]
    cb = _auto_solve_car_crop(rgb)
    s = _scale(cb)
    wheel, opening, inner = _wheel_masks((h, w), cfg["wheel"], rgb)

    # 1. erase static printed needles on the real dial faces
    clean = rgb.copy()
    dial_rows, face_masks, needle_all = [], [], np.zeros((h, w), bool)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    for d in cfg["dials"]:
        (cx, cy), fr = d["center"], d["face_r"]
        face = ((xx - cx) ** 2 + (yy - cy) ** 2 <= fr * fr) & ~wheel
        if "face_clip" in d:
            fx0, fy0, fx1, fy1 = d["face_clip"]
            face &= (xx >= fx0) & (xx < fx1) & (yy >= fy0) & (yy < fy1)
        needle, peaks = _needle_masks(rgb, (cx, cy), fr, face, red=d.get("red_needle", False))
        color = _sample_color(rgb, needle & ~_dilate(~face, 1), d.get("fallback_color", "#ff4838"))
        clean = _inpaint(clean, needle, 5)
        needle_all |= needle
        face_masks.append(face)
        dial_rows.append((d, color, peaks))

    # 2. glass (polygon seeds + grabCut), glass continues behind the wheel rim top
    poly_all = _poly_mask((h, w), cfg["glass_polys"].values())
    forbid = (inner & poly_all) | opening
    glass = _segment_glass(clean, cb, cfg["glass_polys"], cfg.get("glass_blockers", []), forbid | wheel)
    glass_full = glass | (poly_all & _dilate(wheel, 3) & ~inner & ~opening & ~_poly_mask((h, w), cfg.get("glass_blockers", [])))

    # 3. remove the real wheel from the base cockpit (covered by wheel_rot_sheet at runtime)
    base = _inpaint(clean, _dilate(wheel, 4) & ~glass_full & ~_erode(opening, 2), 9)
    alpha = (~glass_full).astype(np.float32)
    base, alpha, glass_full = _seal_car_headliner(base, alpha, glass_full, cb, rgb)

    # Stylize the cabin (not the separate wheel sheet) before the 56-color snap.
    base_frame = _stylize_pixel_cockpit(_preframe_16_9(base, alpha, cb))
    pal = _build_adaptive_palette(base_frame, f"{vid}_cockpit_pal", max_colors=56)
    cockpit = _q(base_frame, pal, dither=False)

    wheel_pos = _px_int(*cfg["wheel"]["center"], cb)
    wheel_sheet, cell = _render_wheel_frames(clean, wheel, cfg["wheel"]["center"], cb, pal, wheel_pos)
    # Car drivers are bare hands with true 3-layer rim-wrapping occlusion (far fingers behind rim,
    # solid rim through thumb-index web, inner-rim thumb & creased knuckles in front of rim).
    from gen_driver_hands import build_realistic_hands_sheet, build_wheel_hands_composite_sheet
    hands_sheet, hands_cell, hand_grips, hand_center, hand_inner = build_realistic_hands_sheet(
        cfg["wheel"], cb, wheel_pos, pal, cockpit_rgb_hint=rgb, style="bare_car",
    )
    wheel_hands_sheet, wheel_hands_cell, grip_contacts_px = build_wheel_hands_composite_sheet(
        wheel_sheet, cell, cfg["wheel"], cb, wheel_pos, pal, cockpit_rgb_hint=rgb, style="bare_car",
    )

    # 4. dial mask + dial records
    dial_cov = np.zeros((OUT_H, OUT_W), np.float32)
    dials = []
    for (d, color, peaks), face in zip(dial_rows, face_masks):
        dial_cov = np.maximum(dial_cov, _coverage(face & ~glass_full, cb, (OUT_W, OUT_H)))
        pcx, pcy = raw_to_px(*d["center"], cb)
        dials.append({
            "kind": d["kind"],
            "cx": int(round(pcx)),
            "cy": int(round(pcy)),
            "r": max(3, int(round(d["face_r"] * s * 0.86))),
            "face_r": round(d["face_r"] * s, 2),
            "center_px": [round(pcx, 2), round(pcy, 2)],
            "color": color,
            "min_deg": d.get("min_deg", 140),
            "max_deg": d.get("max_deg", 400),
            "erased_needle_deg": peaks,
        })
    dial_mask = np.zeros((OUT_H, OUT_W, 4), np.uint8)
    dial_mask[dial_cov >= 0.5] = (255, 255, 255, 255)

    glass_px = {}
    for name, poly in cfg["glass_polys"].items():
        glass_px[name] = _mask_polys_px(glass_full, _dilate(_poly_mask((h, w), [poly]), 12), cb)

    vp = raw_to_px(*cfg["vp_raw"], cb)
    hood_y = int(round(raw_to_px(512, cfg["cowl_y_raw"], cb)[1]))
    pivots = [_px_int(x, y, cb) for (x, y) in cfg["wiper_pivots_raw"]]
    ws = glass_px.get("windshield") or [[0, 0], [OUT_W, 0]]
    ws_w = max(p[0] for p in ws) - min(p[0] for p in ws)
    by_kind = {d["kind"]: d for d in dials}
    meta = {
        "schema_version": 3,
        "vehicle_id": vid,
        "mode": "car_fpv",
        "crop_box": list(cb),
        "raw_size": [w, h],
        "vp": [int(round(vp[0])), int(round(vp[1]))],
        "vp_px": [round(vp[0], 2), round(vp[1], 2)],
        "horizon_y": int(round(vp[1])),
        "camera_height_m": cfg["camera_height_m"],
        "focal_px": 160.0,
        "driver_offset_m": cfg["driver_offset_m"],
        "dash_y": hood_y + 6,
        "hood_y": hood_y,
        "has_wipers": True,
        "wiper_pivots": pivots,
        "wiper_len": int(round(ws_w * 0.27)),
        "glass_polys_px": glass_px,
        "wheel_pos": wheel_pos,
        "wheel_frames": len(WHEEL_ANGLES),
        "wheel_angles": list(WHEEL_ANGLES),
        "wheel_cell": cell,
        "wheel_sheet": "wheel_rot_sheet.png",
        "hands_sheet": "hands_rot_sheet.png",
        "wheel_hands_sheet": "wheel_hands_rot_sheet.png",
        "wheel_hands_pos": list(wheel_pos),
        "wheel_hands_cell": wheel_hands_cell,
        "wheel_hands_frames": len(WHEEL_ANGLES),
        "grip_contacts_px": grip_contacts_px,
        "hands_style": "bare_car",
        "hands_pos": list(wheel_pos),
        "hands_cell": hands_cell,
        "hands_frames": len(WHEEL_ANGLES),
        "hands_angles": list(WHEEL_ANGLES),
        "dials": dials,
        "dial_mask": "dial_mask.png",
        "tacho_dial": [by_kind["rpm"]["cx"], by_kind["rpm"]["cy"], by_kind["rpm"]["r"]],
        "speedo_dial": [by_kind["speed"]["cx"], by_kind["speed"]["cy"], by_kind["speed"]["r"]],
        "cluster_signal_pos": _px_int(*cfg["cluster_signal_raw"], cb),
        "draw_overlay_wheel": False,
    }
    meta.update(_detect_mirror_rects(cockpit, vid))
    return {
        "cockpit": cockpit,
        "wheel_sheet": wheel_sheet,
        "hands_sheet": hands_sheet,
        "wheel_hands_sheet": wheel_hands_sheet,
        "hands_qc": {
            "grips": hand_grips,
            "center": hand_center,
            "inner": hand_inner,
        },
        "dial_mask": Image.fromarray(dial_mask, "RGBA"),
        "meta": meta,
        "raw_debug": _raw_debug(rgb, clean, cb, glass_full, wheel, opening, needle_all, cfg),
        "dial_debug": _dial_debug(rgb, clean, needle_all, [d["center"] for d in cfg["dials"]], [d["face_r"] for d in cfg["dials"]]),
    }


# ---------------------------------------------------------------------------
# Motorcycle cockpits
# ---------------------------------------------------------------------------

def _green_key(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    f = rgb.astype(np.int16)
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    key = (g > 90) & ((g - r) > 28) & ((g - b) > 28)
    spill = (~key) & (g > np.maximum(r, b) + 10)
    out = rgb.copy()
    out[spill, 1] = np.maximum(r, b)[spill].astype(np.uint8)
    keyed = key | (_dilate(key, 1) & ((g - np.maximum(r, b)) > 16))
    return out, ~keyed


def _segment_cruiser(rgb: np.ndarray, cfg: dict) -> np.ndarray:
    h, w = rgb.shape[:2]
    f = rgb.astype(np.float32)
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    luma = f.mean(axis=-1)
    sat = f.max(axis=-1) - f.min(axis=-1)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    mu = cv2.blur(gray, (9, 9))
    sd = np.sqrt(np.maximum(cv2.blur(gray * gray, (9, 9)) - mu * mu, 0))
    tint = (g - r > 5) & (g - r < 30) & (g - b > 5) & (g - b < 40)
    road = (tint & (luma > 70) & (luma < 200) & (sd < 10)) | ((sat < 34) & (luma > 30) & (luma < 200) & (sd < 6.5) & (g >= r) & (g >= b))
    road = cv2.morphologyEx(road.astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8)) > 0
    m = np.full((h, w), cv2.GC_PR_BGD, np.uint8)
    m[_erode(road, 4)] = cv2.GC_BGD
    zone = _poly_mask((h, w), cfg["bg_zones"])
    keep = np.zeros((h, w), np.uint8)
    for (cx, cy, rr) in cfg["keep_circles"]:
        cv2.circle(keep, (cx, cy), rr, 1, -1)
    for (p, q, t) in cfg["keep_lines"]:
        cv2.line(keep, p, q, 1, t)
    m[zone & (keep == 0)] = cv2.GC_BGD
    fg = (luma < 45) | ((r - b > 40) & (r > 90))
    fg = cv2.morphologyEx(fg.astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8)) > 0
    m[fg & (m != cv2.GC_BGD)] = cv2.GC_FGD
    for d in cfg["dials"]:
        cv2.circle(m, (int(d["center"][0]), int(d["center"][1])), int(d["bezel_r"]), int(cv2.GC_FGD), -1)
    m[_poly_mask((h, w), cfg["fg_polys"])] = cv2.GC_FGD
    bgm = np.zeros((1, 65), np.float64)
    fgm = np.zeros((1, 65), np.float64)
    cv2.grabCut(np.ascontiguousarray(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)), m, None, bgm, fgm, 6, cv2.GC_INIT_WITH_MASK)
    alpha = ((m == cv2.GC_FGD) | (m == cv2.GC_PR_FGD)).astype(np.uint8)
    n, lbl, st, _ = cv2.connectedComponentsWithStats(alpha)
    out = np.zeros((h, w), bool)
    for i in range(1, n):
        if st[i, cv2.CC_STAT_AREA] > 400:
            out |= lbl == i
    # fill enclosed pinholes (never inside road pockets: those were BGD seeds)
    inv = (~out).astype(np.uint8)
    n, lbl, st, _ = cv2.connectedComponentsWithStats(inv)
    for i in range(1, n):
        comp = lbl == i
        if st[i, cv2.CC_STAT_AREA] < 120 and not (road & comp).any():
            out |= comp
    return out


def _build_moto(vid: str, cfg: dict, *, force: bool = False) -> dict:
    cruiser_pack = None
    if vid == "cruiser_moto":
        rgb, cruiser_pack = _prepare_cruiser_rgb(force=force)
    else:
        rgb = _load_raw(f"{vid}_cockpit")
    h, w = rgb.shape[:2]
    adopted = bool(cruiser_pack and cruiser_pack.get("adopted"))
    detected = list(cruiser_pack["dials"]) if cruiser_pack else []
    handlebar_y = int(cruiser_pack["handlebar_y"]) if cruiser_pack else 0
    if adopted and cruiser_pack and "crop_box" in cruiser_pack:
        cb = cruiser_pack["crop_box"]
    elif adopted:
        cb = _auto_solve_cruiser_crop(rgb, handlebar_y, dials=detected)
    else:
        cb = cfg["crop_box"]
    s = _scale(cb)
    meta: dict = {
        "schema_version": 3,
        "vehicle_id": vid,
        "mode": "moto_fpv",
        "crop_box": list(cb),
        "raw_size": [w, h],
        "camera_height_m": 1.3,
        "focal_px": 160.0,
        "driver_offset_m": 0.0,
        "has_wipers": False,
        "rear_frames": len(REAR_ANGLES),
        "rear_angles": list(REAR_ANGLES),
        "draw_overlay_wheel": False,
    }
    dbg_needles = np.zeros((h, w), bool)
    dial_centers, dial_rs = [], []
    dial_cov = np.zeros((OUT_H, OUT_W), np.float32)
    dials: list[dict] = []
    if vid == "sport_moto":
        clean, fg = _green_key(rgb)
        rect, digits, digit_color = _detect_tft(clean, cfg["tft_roi"], cfg["tft_hint"])
        erase = _dilate(digits, 2) & _poly_mask((h, w), [[(rect[0], rect[1]), (rect[2], rect[1]), (rect[2], rect[3]), (rect[0], rect[3])]])
        clean = _inpaint(clean, erase, 4)
        dbg_needles = erase
        lx, ty = raw_to_px(rect[0] - 0.5, rect[1] - 0.5, cb)
        rx, by = raw_to_px(rect[2] - 0.5, rect[3] - 0.5, cb)
        tx, tyi = int(round(lx + 0.5)), int(round(ty + 0.5))
        meta["tft_screen_rect"] = [tx, tyi, int(round(rx + 0.5)) - tx, int(round(by + 0.5)) - tyi]
        meta["tft_screen_rect_raw"] = list(rect)
        meta["tft_digit_color"] = digit_color
        meta["tft_digits_rect_px"] = _bbox_px(digits, cb)
        meta["dials"] = []
        alpha = fg.astype(np.float32)
        alpha_cut = 0.34
    else:
        if len(detected) != 2 or any(d["center"][1] >= handlebar_y + 8 for d in detected):
            raise RuntimeError(
                f"cruiser cluster must be exactly 2 gauges above the bars, got {len(detected)} "
                f"(handlebar_y={handlebar_y}, refresh={_CRUISER_REFRESH})"
            )
        if cruiser_pack and cruiser_pack.get("green_screen"):
            clean = cruiser_pack["clean_rgb"].copy()
            fg = cruiser_pack["fg"].copy()
        else:
            fg = _segment_cruiser_auto(rgb, detected, handlebar_y) if adopted else _segment_cruiser(rgb, cfg)
            clean = rgb.copy()

        # Replace AI gibberish & baked needles inside each dial face with clean dark charcoal interior
        clean, dbg_needles = _paint_clean_raw_dials(clean, detected)
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        debug_cfg = dict(cfg)
        debug_cfg["dials"] = detected
        for d in detected:
            cx, cy = d["center"]
            rx = float(d.get("rx", d["face_r"]))
            ry = float(d.get("ry", d["face_r"]))
            fr = float(d["face_r"])
            face = ((((xx - cx) / max(rx, 1.0)) ** 2 + ((yy - cy) / max(ry, 1.0)) ** 2) <= 1.0) & fg
            dial_centers.append((cx, cy))
            dial_rs.append(max(rx, ry))
            dial_cov = np.maximum(dial_cov, _coverage(face, cb, (OUT_W, OUT_H)))
            pcx, pcy = raw_to_px(cx, cy, cb)
            rx_px, ry_px = rx * s, ry * s
            dials.append({
                "kind": d["kind"],
                "cx": int(round(pcx)),
                "cy": int(round(pcy)),
                "r": max(4, int(round(rx_px * 0.88))),
                "face_r": round(fr * s, 2),
                "rx_px": round(rx_px, 2),
                "ry_px": round(ry_px, 2),
                "center_px": [round(pcx, 2), round(pcy, 2)],
                "center_raw": [round(cx, 2), round(cy, 2)],
                "color": d.get("color") or ("#ff5838" if d["kind"] == "rpm" else "#eef6ff"),
                "min_deg": d.get("min_deg", 125),
                "max_deg": d.get("max_deg", 395),
                "erased_needle_deg": [],
            })
        by_kind = {d["kind"]: d for d in dials}
        meta["dials"] = dials
        meta["dial_mask"] = "dial_mask.png"
        meta["tacho_dial"] = [by_kind["rpm"]["cx"], by_kind["rpm"]["cy"], by_kind["rpm"]["r"]]
        meta["speedo_dial"] = [by_kind["speed"]["cx"], by_kind["speed"]["cy"], by_kind["speed"]["r"]]
        meta["handlebar_y_raw"] = handlebar_y
        alpha = fg.astype(np.float32)
        alpha_cut = 0.45
        cfg = debug_cfg

    pre = _stylize_pixel_cockpit(_preframe_16_9(clean, alpha, cb, alpha_cut))
    pal = _build_adaptive_palette(pre, f"{vid}_cockpit_pal", max_colors=48 if vid == "cruiser_moto" else 56)
    if vid == "cruiser_moto":
        pal = _palette_plus(pal, ["#0e1016", "#181c24", "#222834", "#48505c", "#8892a0", "#d2dae4", "#d44438"])
    cockpit = _q(pre, pal, dither=False)
    if vid == "cruiser_moto":
        cockpit = _paint_pixel_dial_ticks(cockpit, dials)
    meta.update(_detect_mirror_rects(cockpit, vid))
    if adopted:
        gauge_top = min(d["center"][1] - float(d.get("ry", d["face_r"])) for d in detected)
        hy = raw_to_px(w / 2.0, max(cb[1] + 6, gauge_top - 16), cb)[1]
        bar = raw_to_px(w / 2.0, handlebar_y, cb)[1]
        horizon_y = int(round(np.clip(hy, 48.0, 72.0)))
        meta["vp"] = [int(round(raw_to_px(w / 2.0, gauge_top, cb)[0])), horizon_y]
        meta["horizon_y"] = horizon_y
        meta["dash_y"] = int(round(bar))
        meta["hood_y"] = max(0, meta["dash_y"] - 14)
        meta["cluster_signal_pos"] = [max(0, dials[0]["cx"] - 18), dials[0]["cy"]]
    else:
        vp = cfg["vp_px"]
        meta["vp"] = list(vp)
        meta["horizon_y"] = vp[1]
        meta["dash_y"] = cfg["dash_y"]
        meta["hood_y"] = cfg["hood_y"]
        meta["cluster_signal_pos"] = _px_int(*cfg["cluster_signal_raw"], cb)
    dial_mask = np.zeros((OUT_H, OUT_W, 4), np.uint8)
    dial_mask[dial_cov >= 0.45] = (255, 255, 255, 255)
    raw_dbg = _raw_debug(rgb, clean, cb, ~fg, None, None, dbg_needles, cfg)
    if vid == "sport_moto":
        dial_dbg = _zoom_pair(rgb, clean, dbg_needles, cfg["tft_roi"], 4)
    else:
        dial_dbg = _dial_debug(rgb, clean, dbg_needles, dial_centers, dial_rs)
    return {
        "cockpit": cockpit,
        "dial_mask": Image.fromarray(dial_mask, "RGBA") if vid != "sport_moto" else None,
        "meta": meta,
        "raw_debug": raw_dbg,
        "dial_debug": dial_dbg,
    }


def _bbox_px(mask: np.ndarray, cb) -> list[int]:
    ys, xs = np.nonzero(mask)
    if not len(xs):
        return [0, 0, 0, 0]
    lx, ty = raw_to_px(xs.min() - 0.5, ys.min() - 0.5, cb)
    rx, by = raw_to_px(xs.max() + 0.5, ys.max() + 0.5, cb)
    x, y = int(math.floor(lx + 0.5)), int(math.floor(ty + 0.5))
    return [x, y, int(math.ceil(rx + 0.5)) - x, int(math.ceil(by + 0.5)) - y]


# ---------------------------------------------------------------------------
# Motorcycle rear-chase sheet
# ---------------------------------------------------------------------------

REAR_SEG = {
    "sport_moto": {
        "rect": (205, 18, 820, 1012),
        "bg": [[(578, 850), (1024, 850), (1024, 1024), (578, 1024)], [(0, 960), (395, 960), (395, 1024), (0, 1024)], [(578, 820), (680, 790), (1024, 790), (1024, 850)]],
        "fg": [[(470, 60), (540, 60), (540, 140), (470, 140)], [(400, 600), (560, 600), (540, 960), (420, 960)], [(330, 230), (690, 230), (690, 420), (330, 420)]],
    },
    "cruiser_moto": {
        "rect": (290, 110, 712, 975),
        "bg": [[(0, 772), (440, 800), (446, 1024), (0, 1024)], [(560, 800), (1024, 800), (1024, 1024), (560, 1024)]],
        "fg": [[(480, 150), (545, 150), (545, 230), (480, 230)], [(455, 560), (535, 560), (530, 900), (465, 900)], [(425, 290), (595, 290), (640, 420), (380, 420)]],
    },
}


def _segment_rear(rgb: np.ndarray, cfg: dict) -> np.ndarray:
    h, w = rgb.shape[:2]
    m = np.full((h, w), cv2.GC_BGD, np.uint8)
    x0, y0, x1, y1 = cfg["rect"]
    m[y0:y1, x0:x1] = cv2.GC_PR_FGD
    m[_poly_mask((h, w), cfg["bg"])] = cv2.GC_BGD
    m[_poly_mask((h, w), cfg["fg"])] = cv2.GC_FGD
    bgm = np.zeros((1, 65), np.float64)
    fgm = np.zeros((1, 65), np.float64)
    cv2.grabCut(np.ascontiguousarray(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)), m, None, bgm, fgm, 6, cv2.GC_INIT_WITH_MASK)
    a = ((m == cv2.GC_FGD) | (m == cv2.GC_PR_FGD)).astype(np.uint8)
    n, lbl, st, _ = cv2.connectedComponentsWithStats(a)
    best = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    out = lbl == best
    inv = (~out).astype(np.uint8)
    n, lbl, st, _ = cv2.connectedComponentsWithStats(inv)
    for i in range(1, n):
        if st[i, cv2.CC_STAT_AREA] < 600:
            out |= lbl == i
    return out


def _rear_spine_tilt(mask: np.ndarray) -> tuple[float, tuple[float, float]]:
    """Tilt of the line from rear-tire ground contact to helmet centroid (+ = top leans right)."""
    ys, xs = np.nonzero(mask)
    top, bot = ys.min(), ys.max()
    hgt = bot - top + 1
    tb = ys >= bot - int(hgt * 0.06)
    contact = (float(xs[tb].mean()), float(bot))
    hb = ys <= top + int(hgt * 0.09)
    helmet = (float(xs[hb].mean()), float(ys[hb].mean()))
    return math.degrees(math.atan2(helmet[0] - contact[0], contact[1] - helmet[1])), contact


def _tire_vertical_tilt(mask: np.ndarray) -> float:
    """Degrees of the rear tire's vertical axis. + means the top of the tire leans right."""
    ys, xs = np.nonzero(mask)
    if len(xs) < 12:
        return 0.0
    top, bot = int(ys.min()), int(ys.max())
    y0 = bot - max(4, int((bot - top + 1) * 0.32))
    mids_y, mids_x = [], []
    for y in range(y0, bot + 1):
        cols = np.nonzero(mask[y])[0]
        if len(cols) >= 4:
            mids_y.append(float(y))
            mids_x.append(float(cols.mean()))
    if len(mids_y) < 4:
        return 0.0
    slope, _intercept = np.polyfit(np.asarray(mids_y), np.asarray(mids_x), 1)
    return float(math.degrees(math.atan2(-float(slope), 1.0)))


def _rear_tire_contact(mask: np.ndarray) -> tuple[float, float]:
    ys, xs = np.nonzero(mask)
    bot = int(ys.max())
    span = bot - int(ys.min()) + 1
    band = ys >= bot - max(2, int(span * 0.05))
    return float(xs[band].mean()), float(bot)


def _rgb_mirror_correlation(rgba: np.ndarray) -> float:
    opaque = rgba[..., 3] >= 128
    ys, xs = np.nonzero(opaque)
    if len(xs) < 8:
        return 0.0
    crop = rgba[int(ys.min()):int(ys.max()) + 1, int(xs.min()):int(xs.max()) + 1]
    flipped = crop[:, ::-1]
    both = (crop[..., 3] >= 128) & (flipped[..., 3] >= 128)
    if int(both.sum()) < 8:
        return 0.0
    left = crop[..., :3][both].astype(np.float64).ravel()
    right = flipped[..., :3][both].astype(np.float64).ravel()
    left -= left.mean()
    right -= right.mean()
    denom = math.sqrt(float((left * left).sum() * (right * right).sum()))
    if denom < 1e-6:
        return 1.0
    return float((left * right).sum() / denom)


def _is_green_screen_rear(rgb: np.ndarray) -> bool:
    """Return True when the rear motorcycle raw photo is isolated on a green screen backdrop."""
    h, w = rgb.shape[:2]
    f = rgb.astype(np.int16)
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    green = (g > 45) & ((g - r) > 12) & ((g - b) > 12)
    upper = green[int(h * 0.05):int(h * 0.55), :]
    sides = np.concatenate([upper[:, :int(w * 0.25)], upper[:, int(w * 0.75):]], axis=1)
    return float(sides.mean()) >= 0.45


def _segment_rear_green(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Key a green-screen rear motorcycle, cleanly strip any studio floor strip, and suppress green spill."""
    h, w = rgb.shape[:2]
    f = rgb.astype(np.int16)
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    green = (g > 42) & ((g - r) > 12) & ((g - b) > 12)
    green |= _dilate(green, 2) & ((g - np.maximum(r, b)) > 7)

    row_g = green.mean(axis=1)
    g_rows = np.nonzero(row_g > 0.35)[0]
    wall_bot = int(g_rows.max()) if len(g_rows) else h
    if wall_bot < h - 8:
        # Measure the rear tire's horizontal corridor where the bike meets the floor line
        # (tire cannot suddenly flare wider into a cast shadow below wall_bot).
        non_green_mid = (~green) & (np.arange(w)[None, :] > w * 0.35) & (np.arange(w)[None, :] < w * 0.65)
        tire_band = non_green_mid[max(0, wall_bot - 12):min(h, wall_bot + 24), :]
        col_cov = tire_band.mean(axis=0)
        tire_cols = np.nonzero(col_cov > 0.45)[0]
        if len(tire_cols) >= 24:
            # Narrowest solid column span near wall_bot gives the true rear tire width
            tire_x0 = max(int(w * 0.35), int(tire_cols.min()) - 8)
            tire_x1 = min(int(w * 0.65), int(tire_cols.max()) + 8)
        else:
            tire_x0, tire_x1 = int(w * 0.40), int(w * 0.60)
        m = np.full((h, w), cv2.GC_PR_FGD, np.uint8)
        m[green] = cv2.GC_BGD
        m[max(0, wall_bot - 25):, :int(w * 0.28)] = cv2.GC_BGD
        m[max(0, wall_bot - 25):, int(w * 0.72):] = cv2.GC_BGD
        # Everything outside the tire corridor below wall_bot + 10 is floor or cast floor shadow
        m[min(h - 1, wall_bot + 10):, :tire_x0] = cv2.GC_BGD
        m[min(h - 1, wall_bot + 10):, tire_x1:] = cv2.GC_BGD
        m[h - 16:, :] = cv2.GC_BGD
        xx = np.arange(w)[None, :]
        yy = np.arange(h)[:, None]
        core = (~green) & (xx > w * 0.44) & (xx < w * 0.56) & (yy > h * 0.14) & (yy < min(h - 40, wall_bot + 55))
        m[core] = cv2.GC_FGD
        bgm = np.zeros((1, 65), np.float64)
        fgm = np.zeros((1, 65), np.float64)
        cv2.grabCut(np.ascontiguousarray(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)), m, None, bgm, fgm, 5, cv2.GC_INIT_WITH_MASK)
        fg = ((m == cv2.GC_FGD) | (m == cv2.GC_PR_FGD)) & ~green
        fg[min(h - 1, wall_bot + 12):, :tire_x0] = False
        fg[min(h - 1, wall_bot + 12):, tire_x1:] = False
    else:
        fg = ~green

    # Keep central bike connected component (rejects outer border foliage/poles)
    n, lbl, st, cen = cv2.connectedComponentsWithStats(fg.astype(np.uint8))
    best_i, best_score = 0, -1e12
    for i in range(1, n):
        area = int(st[i, cv2.CC_STAT_AREA])
        if area < 5000:
            continue
        x0_i, w_i = int(st[i, cv2.CC_STAT_LEFT]), int(st[i, cv2.CC_STAT_WIDTH])
        if (x0_i <= 2 and x0_i + w_i < w * 0.45) or (x0_i + w_i >= w - 2 and x0_i > w * 0.55):
            continue
        cx_i = float(cen[i][0])
        score = area - abs(cx_i - w * 0.5) * 800.0
        if score > best_score:
            best_score, best_i = score, i
    if best_i == 0:
        raise RuntimeError("rear green-screen segmentation found no central motorcycle component")
    fg = lbl == best_i

    # Fill tiny enclosed interior pinholes (< 800px)
    inv = (~fg).astype(np.uint8)
    nh, hlbl, hst, _ = cv2.connectedComponentsWithStats(inv)
    for i in range(1, nh):
        if hst[i, cv2.CC_STAT_AREA] < 800:
            fg |= hlbl == i

    # Suppress green spill on foreground
    desp = rgb.copy()
    fo = desp.astype(np.int16)
    ro, go, bo = fo[..., 0], fo[..., 1], fo[..., 2]
    max_rb = np.maximum(ro, bo)
    spill = fg & (go > max_rb + 4)
    desp[spill, 1] = np.clip((max_rb[spill] * 3 + np.minimum(ro, bo)[spill]) // 4, 0, 255).astype(np.uint8)
    return desp, fg


def _rear_helmet_tire_offset(mask: np.ndarray) -> tuple[float, float, float, float]:
    """Return (helmet_x, tire_x, bbox_w, spine_tilt_deg) for an upright rear motorcycle mask."""
    ys, xs = np.nonzero(mask)
    top, bot = int(ys.min()), int(ys.max())
    span_h = bot - top + 1
    bbox_w = float(int(xs.max()) - int(xs.min()) + 1)
    h_end = top + max(4, int(round(span_h * 0.14)))
    # Restrict initial helmet centroid estimate to central horizontal band in case wide mirrors exist
    x_mid = 0.5 * (float(xs.min()) + float(xs.max()))
    c0 = max(0, int(round(x_mid - bbox_w * 0.30)))
    c1 = min(mask.shape[1], int(round(x_mid + bbox_w * 0.30)))
    hb = mask[top:h_end, c0:c1]
    hb_ys, hb_xs = np.nonzero(hb)
    if len(hb_xs):
        hx = float(hb_xs.mean()) + c0
        hy = float(hb_ys.mean()) + top
    else:
        hb_ys2, hb_xs2 = np.nonzero(mask[top:h_end, :])
        hx = float(hb_xs2.mean())
        hy = float(hb_ys2.mean()) + top
    tb = ys >= bot - max(2, int(round(span_h * 0.06)))
    tx = float(xs[tb].mean())
    spine_tilt = math.degrees(math.atan2(hx - tx, max(1.0, float(bot) - hy)))
    return hx, tx, bbox_w, spine_tilt


def _center_silhouette_gently(rgba: np.ndarray, spine_x: float) -> np.ndarray:
    """Trim tiny asymmetric outer fringe protrusions about a verified aligned spine (no RGB mirror-blending!)."""
    out = rgba.copy()
    opaque = out[..., 3] >= 128
    ys, xs = np.nonzero(opaque)
    if len(xs) < 16:
        return out
    top, bot = int(ys.min()), int(ys.max())
    span_h = bot - top + 1
    helmet_end = top + max(4, int(round(span_h * 0.22)))
    left_ext = spine_x - float(xs.min())
    right_ext = float(xs.max()) - spine_x
    half_lim = min(left_ext, right_ext)
    if abs(left_ext - right_ext) <= 1.0 or half_lim < 8.0:
        return out
    # Only clip outer pixels below the helmet band that protrude past the symmetric half-span
    x_lo = int(math.floor(spine_x - half_lim))
    x_hi = int(math.ceil(spine_x + half_lim))
    yy, xx = np.mgrid[0:out.shape[0], 0:out.shape[1]]
    protruding = (yy >= helmet_end) & ((xx < x_lo) | (xx > x_hi))
    out[protruding, 3] = 0
    return out


def _build_moto_rear_sheet(force: bool = False, vid: str = "sport_moto") -> tuple[Image.Image, Image.Image]:
    """7-frame ±22° rear sheet, green-keyed, spine-deskewed, NEVER mirror-blended, single-helmet QC gated."""
    raw_path = CACHE / f"{vid}_rear_raw.png"
    if (force or not raw_path.is_file()) and vid in REAR_MOTO_PROMPTS:
        prompt, neg = REAR_MOTO_PROMPTS[vid]
        siliconflow_client.flux_or_kolors(
            prompt, negative=neg, size=(1024, 1024), seed=REAR_MOTO_SEEDS[vid], out=raw_path,
        )
    rgb = _load_raw(f"{vid}_rear")
    if _is_green_screen_rear(rgb):
        clean_rgb, fg = _segment_rear_green(rgb)
    else:
        clean_rgb = rgb.copy()
        fg = _segment_rear(rgb, REAR_SEG[vid])

    hx0, tx0, bw0, spine_tilt = _rear_helmet_tire_offset(fg)
    contact0 = _rear_tire_contact(fg)
    pm0 = _premul(clean_rgb, fg.astype(np.float32))

    # Deskew about rear-tire ground contact along the spine axis (refining ±2.5° for minimal vertical tilt)
    best = None
    for delta in np.linspace(-2.5, 2.5, 21):
        ang = float(spine_tilt + delta)
        mat = cv2.getRotationMatrix2D(contact0, ang, 1.0)
        warped = cv2.warpAffine(pm0, mat, (rgb.shape[1], rgb.shape[0]), flags=cv2.INTER_LINEAR, borderValue=0)
        mask = warped[..., 3] > 0.45
        if int(mask.sum()) < 80:
            continue
        hx, tx, bw, _st = _rear_helmet_tire_offset(mask)
        dx_ratio = abs(hx - tx) / max(1.0, bw)
        pca_t = abs(_pca_tilt_deg(mask))
        tire_t = abs(_tire_vertical_tilt(mask))
        cost = pca_t + 0.45 * tire_t + dx_ratio * 40.0
        if best is None or cost < best[0]:
            best = (cost, ang, dx_ratio, pca_t, tire_t, warped)
    if best is None:
        raise RuntimeError(f"{vid} rear: no deskew candidate")
    _cost, chosen, aligned_dx_ratio, pre_pca_tilt, pre_tire_tilt, warped = best
    if aligned_dx_ratio > 0.04:
        raise RuntimeError(
            f"{vid} rear helmet-to-tire alignment failed: |helmet_x - tire_x| / bbox_w = {aligned_dx_ratio:.4f} > 0.04"
        )

    mask = warped[..., 3] > 0.45
    contact = _rear_tire_contact(mask)
    rgba = np.zeros((*mask.shape, 4), np.uint8)
    safe = np.maximum(warped[..., 3], 1e-6)
    rgba[..., :3] = np.clip(np.round(warped[..., :3] / safe[..., None]), 0, 255).astype(np.uint8)
    rgba[..., 3] = np.where(mask, 255, 0)

    ys, xs = np.nonzero(mask)
    dx = float(max(contact[0] - xs.min(), xs.max() - contact[0])) + 2.0
    dy = float(contact[1] - ys.min()) + 2.0
    theta = math.radians(22.0)
    need_w = 2.0 * (dx * math.cos(theta) + dy * math.sin(theta)) + 6.0
    need_h = dy * math.cos(theta) + dx * math.sin(theta) + 6.0
    work = (REAR_CELL[0] * 4, REAR_CELL[1] * 4)
    scale = min((work[0] - 6) / need_w, (work[1] - 6) / need_h)
    small = cv2.resize(rgba, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    sc_contact = (contact[0] * scale, contact[1] * scale)
    pivot = (work[0] // 2, work[1] - 2)
    shift = np.array([
        [1, 0, (pivot[0] + 0.5) - (sc_contact[0] + 0.5)],
        [0, 1, (pivot[1] + 0.5) - (sc_contact[1] + 0.5)],
    ], np.float64)
    placed = cv2.warpAffine(small, shift, work, flags=cv2.INTER_LINEAR, borderValue=0)
    placed_u8 = np.zeros((*placed.shape[:2], 4), np.uint8)
    placed_u8[..., :3] = np.clip(np.round(placed[..., :3]), 0, 255).astype(np.uint8)
    placed_u8[..., 3] = np.where(placed[..., 3] >= 128, 255, 0)

    def _render_7_frames(src_u8: np.ndarray, palette: Palette) -> list[Image.Image]:
        pm = _premul(src_u8[..., :3], src_u8[..., 3].astype(np.float32))
        piv = _rear_tire_contact(src_u8[..., 3] >= 128)
        out_frames: list[Image.Image] = []
        for ang in REAR_ANGLES:
            mat = cv2.getRotationMatrix2D((float(piv[0]), float(piv[1])), -ang, 1.0)
            rot_hi = pm if not ang else cv2.warpAffine(pm, mat, work, flags=cv2.INTER_LINEAR, borderValue=0)
            small_fr = _unpremul(cv2.resize(rot_hi, REAR_CELL, interpolation=cv2.INTER_AREA))
            px = pixelize(small_fr, small_fr.size, palette, mode=None, dither=False, outline=True, despeckle=True)
            arr = np.asarray(px).copy()
            n, lbl, st, _ = cv2.connectedComponentsWithStats((arr[..., 3] > 0).astype(np.uint8))
            if n > 2:
                keep = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
                arr[lbl != keep, 3] = 0
            out_frames.append(Image.fromarray(arr, "RGBA"))
        return out_frames

    base_img = Image.fromarray(placed_u8, "RGBA")
    pal = _build_adaptive_palette(base_img, f"{vid}_rear_pal", max_colors=48)
    frames = _render_7_frames(placed_u8, pal)
    center = frames[len(frames) // 2]

    # Gentle outer silhouette centering ONLY if helmet & tire are already verified aligned (<= 0.04*bbox_w)
    # AND the rendered center frame's bbox symmetry is nudged below 0.86 by a tiny one-sided protrusion.
    # Never mirror-blends RGB or touches the helmet; only kept if it strictly improves symmetry!
    if qc_symmetry(center) < 0.86:
        cand_u8 = _center_silhouette_gently(placed_u8, float(_rear_tire_contact(placed_u8[..., 3] >= 128)[0]))
        cand_frames = _render_7_frames(cand_u8, pal)
        if qc_symmetry(cand_frames[len(cand_frames) // 2]) > qc_symmetry(center):
            frames = cand_frames
            center = frames[len(frames) // 2]

    sheet = Image.new("RGBA", (REAR_CELL[0] * len(frames), REAR_CELL[1]), (0, 0, 0, 0))
    for i, fr in enumerate(frames):
        sheet.paste(fr, (i * REAR_CELL[0], 0))

    helmet_qc = qc_rear_single_helmet(center)
    cutout_qc = qc_cutout_clean(center, max_bottom_width_ratio=0.55)
    _REAR_QC[vid] = {
        "chosen_rotation_deg": round(chosen, 3),
        "spine_tilt_raw_deg": round(spine_tilt, 3),
        "aligned_dx_ratio": round(aligned_dx_ratio, 4),
        "pre_pca_tilt_deg": round(pre_pca_tilt, 3),
        "pre_tire_tilt_deg": round(pre_tire_tilt, 3),
        "tire_tilt_deg": round(_tire_vertical_tilt(np.asarray(center)[..., 3] >= 128), 3),
        "rgb_mirror_corr": round(_rgb_mirror_correlation(np.asarray(center)), 4),
        "symmetry": round(qc_symmetry(center), 4),
        "single_helmet": helmet_qc,
        "cutout_clean": cutout_qc,
    }
    if not helmet_qc["ok"]:
        raise RuntimeError(f"{vid} rear single-helmet QC failed: {helmet_qc}")
    if not cutout_qc["ok"]:
        raise RuntimeError(f"{vid} rear cutout QC failed: {cutout_qc}")
    return sheet, center


_REAR_QC: dict = {}


def _rear_metrics(rear: Image.Image) -> dict:
    arr = np.asarray(rear)
    a = arr[..., 3] > 0
    ys, xs = np.nonzero(a)
    bot = int(ys.max())
    bot_xs = xs[ys == bot]
    clean = qc_cutout_clean(rear, max_bottom_width_ratio=0.50)
    return {
        "symmetry": round(qc_symmetry(rear), 4),
        "pca_tilt_deg": round(_pca_tilt_deg(a), 3),
        "tire_tilt_deg": round(_tire_vertical_tilt(a), 3),
        "rgb_mirror_corr": round(_rgb_mirror_correlation(arr), 4),
        "bottom_row": bot,
        "tire_center_x": round(float(bot_xs.mean()), 2),
        "cutout_clean": clean["ok"],
        "bottom_ratio": clean["metrics"].get("bottom_ratio") if "metrics" in clean else None,
    }


# ---------------------------------------------------------------------------
# Debug overlays
# ---------------------------------------------------------------------------

def _checker(size: tuple[int, int], cell: int = 8) -> Image.Image:
    w, h = size
    yy, xx = np.mgrid[0:h, 0:w]
    c = (((xx // cell) + (yy // cell)) % 2).astype(np.uint8)
    arr = np.where(c[..., None] > 0, np.array([200, 200, 210], np.uint8), np.array([150, 150, 162], np.uint8))
    return Image.fromarray(np.dstack([arr, np.full((h, w), 255, np.uint8)]), "RGBA")


def _raw_debug(rgb, clean, cb, transparent, wheel, opening, needles, cfg) -> Image.Image:
    x0, y0, x1, y1 = cb
    vis = clean.copy().astype(np.float32)
    t = transparent
    vis[t] = vis[t] * 0.35 + np.array([255, 0, 255], np.float32) * 0.65
    out = np.clip(vis, 0, 255).astype(np.uint8)
    if wheel is not None:
        for m, col in ((wheel, (0, 255, 0)), (opening, (0, 255, 255))):
            cnts, _ = cv2.findContours(m.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
            cv2.drawContours(out, cnts, -1, col, 2)
    cnts, _ = cv2.findContours(needles.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    cv2.drawContours(out, cnts, -1, (255, 40, 40), 1)
    for d in cfg.get("dials", []):
        cv2.circle(out, (int(round(d["center"][0])), int(round(d["center"][1]))), int(d["face_r"]), (255, 255, 0), 1)
    for poly in cfg.get("glass_polys", {}).values():
        cv2.polylines(out, [np.asarray(poly, np.int32)], True, (255, 160, 0), 1)
    for poly in cfg.get("glass_blockers", []):
        cv2.polylines(out, [np.asarray(poly, np.int32)], True, (0, 120, 255), 1)
    return Image.fromarray(out[y0:y1, x0:x1])


def _zoom_pair(before, after, mask, roi, z) -> Image.Image:
    x0, y0, x1, y1 = roi
    a = before[y0:y1, x0:x1].copy()
    cnts, _ = cv2.findContours(mask[y0:y1, x0:x1].astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    cv2.drawContours(a, cnts, -1, (255, 0, 255), 1)
    b = after[y0:y1, x0:x1]
    pa = Image.fromarray(a).resize(((x1 - x0) * z, (y1 - y0) * z), Image.Resampling.NEAREST)
    pb = Image.fromarray(b).resize(((x1 - x0) * z, (y1 - y0) * z), Image.Resampling.NEAREST)
    out = Image.new("RGB", (pa.width * 2 + 6, pa.height), (255, 255, 255))
    out.paste(pa, (0, 0))
    out.paste(pb, (pa.width + 6, 0))
    return out


def _dial_debug(before, after, mask, centers, radii) -> Image.Image:
    tiles = []
    for (cx, cy), r in zip(centers, radii):
        pad = int(r * 1.15)
        roi = (max(0, int(cx - pad)), max(0, int(cy - pad)), min(before.shape[1], int(cx + pad)), min(before.shape[0], int(cy + pad)))
        z = max(2, int(220 / (2 * pad)))
        tiles.append(_zoom_pair(before, after, mask, roi, z))
    w = max(t.width for t in tiles)
    out = Image.new("RGB", (w, sum(t.height + 6 for t in tiles)), (255, 255, 255))
    y = 0
    for t in tiles:
        out.paste(t, (0, y))
        y += t.height + 6
    return out


def _composite(cockpit, dial_mask, dials, wheel_sheet, cell, wheel_pos, frame_idx, z) -> Image.Image:
    base = Image.new("RGBA", (OUT_W, OUT_H), (0, 0, 0, 0))
    base.alpha_composite(cockpit)
    if dial_mask is not None:
        tint = np.zeros((OUT_H, OUT_W, 4), np.uint8)
        m = np.asarray(dial_mask)[..., 3] > 0
        tint[m] = (0, 220, 255, 90)
        base.alpha_composite(Image.fromarray(tint, "RGBA"))
    d = ImageDraw.Draw(base)
    for i, dl in enumerate(dials):
        frac = (0.25, 0.6, 0.85)[i % 3]
        ang = math.radians(dl["min_deg"] + (dl["max_deg"] - dl["min_deg"]) * frac)
        cx, cy = dl["center_px"]
        d.line([(cx, cy), (cx + math.cos(ang) * dl["r"], cy + math.sin(ang) * dl["r"])], fill=dl["color"], width=1)
    if wheel_sheet is not None:
        cw, ch = cell
        fr = wheel_sheet.crop((frame_idx * cw, 0, frame_idx * cw + cw, ch))
        tmp = Image.new("RGBA", (OUT_W, OUT_H), (0, 0, 0, 0))
        tmp.paste(fr, (wheel_pos[0] - cw // 2, wheel_pos[1] - ch // 2), fr)
        base.alpha_composite(tmp)
    big = base.resize((OUT_W * z, OUT_H * z), Image.Resampling.NEAREST)
    out = _checker(big.size, 4 * z)
    out.alpha_composite(big)
    return out


def _write_overlay(vid: str, res: dict, rear_sheet: Image.Image | None) -> Path:
    meta = res["meta"]
    z = 4
    cockpit, dial_mask = res["cockpit"], res.get("dial_mask")
    ws, cell = res.get("wheel_sheet"), meta.get("wheel_cell")
    wp = meta.get("wheel_pos")
    main = _composite(cockpit, dial_mask, meta.get("dials", []), ws, cell, wp, 2, z)
    d = ImageDraw.Draw(main)
    for name, poly in meta.get("glass_polys_px", {}).items():
        pts = [((x + 0.5) * z, (y + 0.5) * z) for x, y in poly]
        if len(pts) > 2:
            d.line(pts + [pts[0]], fill=(255, 220, 0, 255), width=2)
            d.text(pts[0], name, fill=(255, 255, 0, 255))
    vx, vy = meta["vp"]
    X, Y = (vx + 0.5) * z, (vy + 0.5) * z
    d.line([(X - 40, Y), (X + 40, Y)], fill=(255, 0, 0, 255), width=2)
    d.line([(X, Y - 40), (X, Y + 40)], fill=(255, 0, 0, 255), width=2)
    d.line([(0, (meta["horizon_y"] + 0.5) * z), (main.width, (meta["horizon_y"] + 0.5) * z)], fill=(255, 0, 0, 120), width=1)
    for dl in meta.get("dials", []):
        cx, cy = dl["center_px"]
        R = dl["face_r"]
        d.ellipse([((cx + 0.5 - R) * z, (cy + 0.5 - R) * z), ((cx + 0.5 + R) * z, (cy + 0.5 + R) * z)], outline=(0, 255, 0, 255), width=1)
        d.line([((cx + 0.5) * z - 6, (cy + 0.5) * z), ((cx + 0.5) * z + 6, (cy + 0.5) * z)], fill=(0, 255, 0, 255))
        d.line([((cx + 0.5) * z, (cy + 0.5) * z - 6), ((cx + 0.5) * z, (cy + 0.5) * z + 6)], fill=(0, 255, 0, 255))
    if "tft_screen_rect" in meta:
        x, y, w, h = meta["tft_screen_rect"]
        d.rectangle([(x * z, y * z), ((x + w) * z - 1, (y + h) * z - 1)], outline=(0, 255, 0, 255), width=2)
    for p in meta.get("wiper_pivots", []):
        d.ellipse([((p[0] + 0.5) * z - 5, (p[1] + 0.5) * z - 5), ((p[0] + 0.5) * z + 5, (p[1] + 0.5) * z + 5)], outline=(255, 128, 0, 255), width=2)
    rows = [main]
    if ws is not None:
        z2 = 2
        a = _composite(cockpit, dial_mask, meta.get("dials", []), ws, cell, wp, 0, z2)
        b = _composite(cockpit, dial_mask, meta.get("dials", []), ws, cell, wp, 4, z2)
        row = Image.new("RGBA", (main.width, a.height), (255, 255, 255, 255))
        row.paste(a, (0, 0))
        row.paste(b, (a.width, 0))
        rows.append(row)
        sh = ws.resize((ws.width * 3, ws.height * 3), Image.Resampling.NEAREST)
        chk = _checker(sh.size, 12)
        chk.alpha_composite(sh)
        sd = ImageDraw.Draw(chk)
        for i in range(len(WHEEL_ANGLES)):
            ox = i * cell[0] * 3
            sd.rectangle([(ox, 0), (ox + cell[0] * 3 - 1, cell[1] * 3 - 1)], outline=(255, 0, 0, 255))
            sd.line([(ox + (cell[0] // 2 + 0.5) * 3, 0), (ox + (cell[0] // 2 + 0.5) * 3, chk.height)], fill=(255, 0, 0, 160))
            sd.line([(ox, (cell[1] // 2 + 0.5) * 3), (ox + cell[0] * 3, (cell[1] // 2 + 0.5) * 3)], fill=(255, 0, 0, 160))
        rows.append(chk)
    if rear_sheet is not None:
        z3 = 3
        rs = rear_sheet.resize((rear_sheet.width * z3, rear_sheet.height * z3), Image.Resampling.NEAREST)
        chk = _checker(rs.size, 6)
        chk.alpha_composite(rs)
        rd = ImageDraw.Draw(chk)
        cw = REAR_CELL[0] * z3
        for i in range(len(REAR_ANGLES)):
            ox = i * cw
            rd.rectangle([(ox, 0), (ox + cw - 1, chk.height - 1)], outline=(255, 0, 0, 255))
            cxl = ox + (REAR_CELL[0] // 2 + 0.5) * z3
            rd.line([(cxl, 0), (cxl, chk.height)], fill=(255, 0, 0, 255))
            for gy in range(0, REAR_CELL[1], 10):
                rd.line([(ox, gy * z3), (ox + cw, gy * z3)], fill=(0, 0, 255, 70))
            rd.line([(ox, 80 * z3), (ox + cw, 80 * z3)], fill=(0, 160, 0, 255))
        rows.append(chk)
    W = max(r.width for r in rows)
    H = sum(r.height + 8 for r in rows)
    out = Image.new("RGBA", (W, H), (255, 255, 255, 255))
    y = 0
    for r in rows:
        out.alpha_composite(r, (0, y))
        y += r.height + 8
    DEBUG.mkdir(parents=True, exist_ok=True)
    path = DEBUG / f"{vid}_overlay.png"
    out.convert("RGB").save(path)
    res["raw_debug"].save(DEBUG / f"{vid}_raw_masks.png")
    res["dial_debug"].save(DEBUG / f"{vid}_dials_zoom.png")
    return path


# ---------------------------------------------------------------------------
# Rear / traffic sprites (cars)
# ---------------------------------------------------------------------------

def _chroma_green_key(rgba: Image.Image) -> Image.Image:
    arr0 = np.asarray(rgba)
    h, w = arr0.shape[:2]
    border = np.concatenate([arr0[0, :, :3], arr0[-1, :, :3], arr0[:, 0, :3], arr0[:, -1, :3]], axis=0).astype(np.int16)
    green_border_ratio = float(((border[:, 1] > 110) & ((border[:, 1] - border[:, 0]) > 25) & ((border[:, 1] - border[:, 2]) > 25)).mean())
    white_border_ratio = float(((border.min(axis=1) >= 210) & ((border.max(axis=1) - border.min(axis=1)) <= 26)).mean())
    if green_border_ratio >= 0.35:
        im = remove_background(rgba, "auto", tolerance=48)
        arr = np.asarray(im).copy()
        r, g, b = arr[..., 0].astype(np.int16), arr[..., 1].astype(np.int16), arr[..., 2].astype(np.int16)
        green_screen = ((g > 95) & ((g - r) > 22) & ((g - b) > 22)) | ((g > 150) & ((g - r) > 12) & ((g - b) > 12))
        arr[green_screen, 3] = 0
        return Image.fromarray(arr, "RGBA")
    if white_border_ratio >= 0.45:
        return remove_background(rgba, "auto", tolerance=36)
    bgr = cv2.cvtColor(arr0[..., :3], cv2.COLOR_RGB2BGR)
    mask = np.full((h, w), cv2.GC_PR_BGD, dtype=np.uint8)
    mask[: max(4, int(h * 0.08)), :] = cv2.GC_BGD
    mask[-max(4, int(h * 0.08)) :, :] = cv2.GC_BGD
    mask[:, : max(4, int(w * 0.08))] = cv2.GC_BGD
    mask[:, -max(4, int(w * 0.08)) :] = cv2.GC_BGD
    cv2.ellipse(mask, (w // 2, int(h * 0.54)), (max(8, int(w * 0.22)), max(8, int(h * 0.20))), 0, 0, 360, int(cv2.GC_FGD), -1)
    bgd_model = np.zeros((1, 65), np.float64)
    fgd_model = np.zeros((1, 65), np.float64)
    rect = (int(w * 0.12), int(h * 0.14), int(w * 0.76), int(h * 0.72))
    cv2.grabCut(bgr, mask, rect, bgd_model, fgd_model, 5, cv2.GC_INIT_WITH_MASK)
    fg = np.where((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(fg)
    if num_labels > 1:
        best_lbl = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        fg = np.where(labels == best_lbl, 255, 0).astype(np.uint8)
    out = arr0.copy()
    out[..., 3] = fg
    return Image.fromarray(out, "RGBA")


def _studio_backdrop_cutout(raw: Image.Image, nobg: Image.Image) -> Image.Image:
    """Re-cut a white-studio raw; other raws pass through unchanged.

    The flat-colour flood in ``_chroma_green_key`` stalls on the backdrop's vignette and leaves
    slabs of grey-white studio around a white vehicle. Here the flood runs through smooth,
    bright, neutral pixels instead, so it stops only at the vehicle's silhouette edge.
    """
    rgb = np.asarray(raw.convert("RGB"))
    border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]]).astype(np.int16)
    white = ((border.min(axis=1) >= 185) & ((border.max(axis=1) - border.min(axis=1)) <= 26)).mean()
    green = ((border[:, 1] > 110) & ((border[:, 1] - border[:, 0]) > 25) & ((border[:, 1] - border[:, 2]) > 25)).mean()
    if white < 0.45 or green >= 0.35:
        return nobg
    h, w = rgb.shape[:2]
    s = 512 / max(h, w)
    small = cv2.resize(rgb, (round(w * s), round(h * s)), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY).astype(np.float32)
    grad = np.hypot(cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3))
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    passable = ((grad < 24) & (hsv[..., 2] > 150) & (hsv[..., 1] < 40)).astype(np.uint8)
    n, lbl = cv2.connectedComponents(passable, connectivity=4)
    edge_lbls = set(np.unique(np.concatenate([lbl[0], lbl[-1], lbl[:, 0], lbl[:, -1]])).tolist()) - {0}
    fg = ~np.isin(lbl, list(edge_lbls))
    fg = _erode(fg, 2)
    # Below the widest row (bumper) only the dark tyres belong to the vehicle, not the lit floor.
    widths = fg.sum(axis=1)
    bumper = int(np.nonzero(widths >= widths.max() * 0.85)[0].max())
    floor = np.zeros_like(fg)
    floor[bumper + 1:] = True
    fg &= ~(floor & (hsv[..., 2] > 70))
    n, lbl, stats, _ = cv2.connectedComponentsWithStats(fg.astype(np.uint8))
    if n > 1:
        big = stats[1:, cv2.CC_STAT_AREA]
        fg = np.isin(lbl, [1 + i for i in range(len(big)) if big[i] >= big.max() * 0.01])
    alpha = cv2.resize(fg.astype(np.uint8) * 255, (w, h), interpolation=cv2.INTER_LINEAR)
    return Image.fromarray(np.dstack([rgb, np.where(alpha >= 128, 255, 0).astype(np.uint8)]), "RGBA")


def _strip_ground_and_foliage(raw: Image.Image, nobg: Image.Image) -> Image.Image:
    """Peel road/paving slabs and roadside foliage that the key left attached to the vehicle.

    Ground is grey (low saturation, not dark); foliage is orange..green. Only regions touching the
    already-transparent outside are peeled, so enclosed chrome, plates and lamps survive. Dark
    paving grout left between peeled bricks is closed away; the vehicle is the largest blob left.
    """
    rgb = np.asarray(raw.convert("RGB"))
    keep = np.asarray(nobg)[..., 3] > 0
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    hue, sat, val = (hsv[..., i].astype(np.int16) for i in range(3))
    ground = (sat < 48) & (val > 58)
    foliage = (hue >= 11) & (hue <= 90) & (sat > 60) & (val > 40)
    bgish = (ground | foliage) & keep
    p = np.pad(~keep, 1, constant_values=True)
    outside_nb = p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:]
    _, lbl = cv2.connectedComponents(bgish.astype(np.uint8), connectivity=4)
    peel_ids = np.setdiff1d(np.unique(lbl[outside_nb & bgish]), [0])
    keep &= ~np.isin(lbl, peel_ids)
    grout = cv2.morphologyEx((~keep).astype(np.uint8), cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))).astype(bool)
    keep &= ~(grout & (sat < 60))
    n, lbl, stats, _ = cv2.connectedComponentsWithStats(keep.astype(np.uint8))
    if n > 1:
        keep = lbl == 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    out = np.asarray(nobg).copy()
    out[..., 3] = np.where(keep, 255, 0).astype(np.uint8)
    return Image.fromarray(out, "RGBA")


def _defringe_bright_edge(arr: np.ndarray, *, luma_min: int = 215, passes: int = 2) -> np.ndarray:
    """Peel near-white backdrop fringe off the silhouette and close it with a 1 px ``#121620`` outline."""
    def _touching(mask: np.ndarray) -> np.ndarray:
        p = np.pad(mask, 1, constant_values=True)
        return p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:]

    rgb = arr[..., :3].astype(np.int16)
    luma = rgb[..., 0] * 0.299 + rgb[..., 1] * 0.587 + rgb[..., 2] * 0.114
    neutral = (rgb.max(axis=2) - rgb.min(axis=2)) < 40
    peeled = False
    for _ in range(passes):
        opaque = arr[..., 3] == 255
        fringe = opaque & _touching(~opaque) & (luma > luma_min) & neutral
        if not fringe.any():
            break
        arr[fringe, 3] = 0
        peeled = True
    if peeled:
        opaque = arr[..., 3] == 255
        bare = opaque & (luma >= 50)
        p = np.pad(bare, 1, constant_values=False)
        ring = ~opaque & (p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:])
        arr[ring, :3] = (0x12, 0x16, 0x20)
        arr[ring, 3] = 255
    return arr


def _clean_vehicle_cutout(spr: Image.Image, *, strip_top_foliage: bool = False, strip_van_wedge: bool = False, defringe_white: bool = False) -> Image.Image:
    """Strip flat ground/road wedges beneath bumpers and any detached roof foliage."""
    arr = np.asarray(spr).copy()
    h, w = arr.shape[:2]
    r, g, b, a = arr[..., 0].astype(np.int16), arr[..., 1].astype(np.int16), arr[..., 2].astype(np.int16), arr[..., 3]

    if strip_top_foliage:
        foliage = (a == 255) & (np.maximum(np.maximum(r, g), b) < 178) & (
            ((g > r) & (g > b))
            | ((r > b + 16) & (g > b + 8))
            | (np.maximum(np.maximum(r, g), b) < 95)
        )
        foliage[int(h * 0.36) :, :] = False
        arr[foliage, 3] = 0

    if strip_van_wedge:
        arr[36:, :, 3] = 0
        for yy in range(30, 36):
            for xx in range(w):
                if arr[yy, xx, 3] == 255 and (xx > int(w * 0.80) or (int(w * 0.34) <= xx <= int(w * 0.64) and yy >= 32)):
                    arr[yy, xx, 3] = 0

    ys, xs_all = np.nonzero(arr[..., 3] == 255)
    if len(ys):
        x0, x1 = int(xs_all.min()), int(xs_all.max())
        bbox_w = max(1, x1 - x0 + 1)
        max_y = int(ys.max())
        xs_bot = np.nonzero(arr[max_y, :, 3] == 255)[0]
        if len(xs_bot) and (int(xs_bot.max() - xs_bot.min() + 1) > int(bbox_w * 0.52)):
            c0 = x0 + int(bbox_w * 0.24)
            c1 = x0 + int(bbox_w * 0.76)
            for yy in range(max(0, max_y - 2), max_y + 1):
                for xx in range(w):
                    if arr[yy, xx, 3] == 255 and (c0 <= xx <= c1 or int(arr[yy, xx, :3].mean()) > 82):
                        arr[yy, xx, 3] = 0

    fg = (arr[..., 3] == 255).astype(np.uint8)
    n_lbl, labels, stats, _ = cv2.connectedComponentsWithStats(fg)
    if n_lbl > 1:
        main_lbl = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        arr[labels != main_lbl, 3] = 0
    if strip_top_foliage:
        fg2 = (arr[..., 3] == 255).astype(np.uint8)
        inv = (1 - fg2).astype(np.uint8)
        nl, lbl2, st2, _ = cv2.connectedComponentsWithStats(inv)
        border_lbls = set(lbl2[0, :]) | set(lbl2[-1, :]) | set(lbl2[:, 0]) | set(lbl2[:, -1])
        for lid in range(1, nl):
            if lid not in border_lbls and st2[lid, cv2.CC_STAT_AREA] < 160:
                hole = lbl2 == lid
                arr[hole, :3] = [168, 178, 192]
                arr[hole, 3] = 255
    if defringe_white:
        arr = _defringe_bright_edge(arr)
    return Image.fromarray(arr, "RGBA")


def _build_sprite(name: str, prompt: str, size_px: tuple[int, int], seed: int, force: bool = False, *, strip_top_foliage: bool = False, strip_van_wedge: bool = False, enforce_sym: bool = False, strip_ground: bool = False) -> Image.Image:
    best_spr: Image.Image | None = None
    best_sym = -1.0
    attempts = 3 if enforce_sym else 1
    for attempt in range(attempts):
        raw = _generate_or_load(
            f"{name}" if attempt == 0 else f"{name}_try{attempt}",
            prompt,
            negative="3/4 view, side view, diagonal angle, road, ground, floor, shadow, text, watermark, multiple cars",
            aspect="1:1",
            seed=seed + attempt * 137,
            force=force,
        )
        keyed = _chroma_green_key(raw)
        nobg = _studio_backdrop_cutout(raw, keyed)
        studio = nobg is not keyed
        if strip_ground and not studio:
            nobg = _strip_ground_and_foliage(raw, nobg)
        arr = np.asarray(nobg)
        ys, xs = np.nonzero(arr[..., 3] > 0)
        if len(ys) > 20 and len(xs) > 20:
            nobg = nobg.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))
        pal = _build_adaptive_palette(nobg, f"{name}_pal", max_colors=48)
        spr = pixelize(nobg, size_px, pal, mode="prop", dither=False, outline=True, despeckle=True)
        spr = _clean_vehicle_cutout(spr, strip_top_foliage=strip_top_foliage, strip_van_wedge=strip_van_wedge, defringe_white=studio)
        s_arr = np.asarray(spr).copy()
        sy = np.nonzero(s_arr[..., 3] == 255)[0]
        if len(sy):
            shift = (size_px[1] - 2) - int(sy.max())
            if shift != 0:
                shifted = np.zeros_like(s_arr)
                for yy in range(size_px[1]):
                    src_y = yy - shift
                    if 0 <= src_y < size_px[1]:
                        shifted[yy] = s_arr[src_y]
                spr = Image.fromarray(shifted, "RGBA")
        if studio:
            # Bottom-aligning can push the roof outline off the top edge; close it again.
            spr = Image.fromarray(_defringe_bright_edge(np.asarray(spr).copy()), "RGBA")
        if strip_ground:
            s_arr = np.asarray(spr).copy()
            opaque = s_arr[..., 3] == 255
            p = np.pad(~opaque, 1, constant_values=True)
            edge = opaque & (p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:])
            s_arr[edge, :3] = (0x12, 0x16, 0x20)
            spr = Image.fromarray(s_arr, "RGBA")
        spr = quantize(spr, pal, alpha_threshold=128)
        if not enforce_sym:
            return spr
        sym = qc_symmetry(spr)
        if sym > best_sym:
            best_sym = sym
            best_spr = spr
        if sym >= 0.75:
            return spr
    assert best_spr is not None
    if best_sym < 0.75:
        arr = np.asarray(best_spr).copy()
        ys, xs = np.nonzero(arr[..., 3] == 255)
        if len(xs) > 4:
            x0, x1 = int(xs.min()), int(xs.max())
            half_w = (x1 - x0 + 1) // 2
            cx = size_px[0] // 2
            sym_arr = np.zeros_like(arr)
            mid = (x0 + x1) // 2
            for y in range(size_px[1]):
                for dx in range(half_w + 1):
                    lx = mid - dx
                    if 0 <= lx < size_px[0] and arr[y, lx, 3] == 255:
                        if 0 <= cx - dx < size_px[0]:
                            sym_arr[y, cx - dx] = arr[y, lx]
                        if 0 <= cx + dx < size_px[0]:
                            sym_arr[y, cx + dx] = arr[y, lx]
            return Image.fromarray(sym_arr, "RGBA")
    return best_spr


# ---------------------------------------------------------------------------
# Vehicle configs (all raw coordinates measured on the cached v7 photos)
# ---------------------------------------------------------------------------

VEHICLES = {
    "jdm_coupe": {
        "mode": "car_fpv",
        "seed": 8711,
        "crop_box": (0, 128, 1024, 704),
        "camera_height_m": 1.2,
        "driver_offset_m": -0.4,
        "vp_raw": (500, 360),
        "cowl_y_raw": 452,
        "wiper_pivots_raw": [(300, 452), (650, 452)],
        "cluster_signal_raw": (308, 468),
        "wheel": {
            "center": (275.5, 549.0),
            "outer": (146.0, 151.0),
            "inner": (121.0, 126.0),
            "hub_top": [(138, 518), (158, 509), (188, 512), (205, 507), (230, 503), (260, 499), (300, 500), (320, 504), (345, 509), (365, 515), (380, 518), (396, 521), (412, 530)],
        },
        "dials": [
            {"kind": "rpm", "center": (255.5, 505.5), "face_r": 33.0, "red_needle": True, "min_deg": 140, "max_deg": 400},
            {"kind": "speed", "center": (361.5, 509.5), "face_r": 33.0, "red_needle": True, "min_deg": 140, "max_deg": 400},
        ],
        "glass_polys": {
            "windshield": [(118, 120), (905, 120), (912, 140), (935, 163), (965, 182), (990, 200), (941, 330), (893, 400), (878, 440), (870, 456),
                           (560, 452), (420, 452), (130, 472), (108, 472), (98, 440), (82, 400), (62, 320), (34, 240), (17, 200), (25, 186),
                           (60, 172), (100, 155), (118, 140)],
            "left_window": [(0, 280), (5, 320), (18, 400), (30, 440), (40, 460), (41, 532), (0, 536)],
            "right_window": [(1024, 236), (1000, 320), (975, 400), (960, 440), (948, 460), (947, 530), (1024, 536)],
        },
        "glass_blockers": [
            [(415, 248), (418, 239), (430, 234), (507, 228), (593, 224), (600, 228), (604, 240), (604, 262), (598, 268), (507, 276), (422, 277), (416, 270)],
            [(512, 110), (523, 110), (522, 229), (511, 229)],
            [(507, 274), (519, 274), (518, 292), (508, 292)],
            [(0, 452), (14, 452), (14, 528), (0, 528)],
            [(990, 452), (1024, 452), (1024, 548), (990, 548)],
        ],
        "rear_size": (64, 40),
        "rear_prompt": (
            "Real automotive photograph strictly dead-center 0-degree straight rear view of ONE sleek crimson red 1990s JDM sports coupe (symmetrical rear wing, twin round taillights, bumper). "
            "Isolated on pure solid bright #00FF00 green screen background, ZERO road, ZERO shadow, ZERO text."
        ),
    },
    "offroad_suv": {
        "mode": "car_fpv",
        "seed": 8722,
        "crop_box": (0, 76, 1024, 652),
        "camera_height_m": 1.6,
        "driver_offset_m": -0.4,
        "vp_raw": (520, 322),
        "cowl_y_raw": 424,
        "wiper_pivots_raw": [(300, 424), (640, 426)],
        "cluster_signal_raw": (306, 478),
        "wheel": {
            "center": (256.0, 528.0),
            "outer": (120.0, 118.0),
            "inner": (100.0, 98.0),
            "hub_top": [(145, 524), (157.5, 512), (200, 504), (225, 499), (255, 495), (285, 499), (318, 505), (345, 510), (358, 516), (370, 526)],
            "see_through_tan": True,
        },
        "dials": [
            {"kind": "rpm", "center": (261.5, 501.0), "face_r": 26.0, "min_deg": 140, "max_deg": 400, "fallback_color": "#f0f4f8"},
            {"kind": "speed", "center": (348.5, 497.0), "face_r": 26.0, "min_deg": 140, "max_deg": 400, "fallback_color": "#f0f4f8", "face_clip": (336, 460, 400, 540)},
        ],
        "glass_polys": {
            "windshield": [(122, 236), (135, 222), (415, 219), (600, 216), (888, 218), (898, 232), (897, 245), (878, 300), (859, 352), (840, 400),
                           (824, 435), (700, 428), (560, 425), (400, 421), (330, 421), (170, 423), (162, 408), (140, 340), (124, 262)],
            "left_window": [(0, 222), (24, 240), (45, 290), (70, 350), (95, 400), (121, 460), (124, 500), (70, 512), (0, 524)],
            "right_window": [(1024, 228), (994, 237), (970, 290), (940, 352), (912, 406), (898, 460), (895, 506), (950, 516), (1024, 530)],
        },
        "glass_blockers": [
            [(412, 110), (612, 110), (600, 214), (580, 222), (567, 266), (575, 270), (578, 276), (578, 306), (570, 313), (505, 314), (500, 318), (495, 314), (437, 313), (430, 306), (430, 276), (434, 270), (455, 266), (445, 222), (420, 214)],
            [(0, 424), (40, 421), (68, 434), (75, 470), (73, 532), (0, 537)],
            [(939, 426), (1024, 419), (1024, 552), (944, 547), (936, 500)],
        ],
        "rear_size": (64, 48),
        "rear_prompt": (
            "Real automotive photograph strictly dead-center 0-degree straight rear view of ONE boxy sand-tan rugged 4x4 off-road SUV with spare tire mounted on tailgate, symmetrical taillights. "
            "Isolated on pure solid bright #00FF00 green screen background, ZERO road, ZERO shadow, ZERO text."
        ),
    },
    "sport_moto": {
        "mode": "moto_fpv",
        "seed": 8739,
        "crop_box": (0, 6, 1344, 762),
        "vp_px": [160, 68],
        "dash_y": 124,
        "hood_y": 112,
        "tft_roi": (580, 440, 770, 540),
        "tft_hint": (630, 505),
        "cluster_signal_raw": (672, 455),
    },
    "cruiser_moto": {
        "mode": "moto_fpv",
        "seed": 8744,
        "crop_box": (0, 112, 1024, 688),
        "vp_px": [160, 52],
        "dash_y": 124,
        "hood_y": 110,
        "cluster_signal_raw": (502, 300),
        "dials": [
            {"kind": "rpm", "center": (451.0, 361.0), "face_r": 50.0, "bezel_r": 58, "min_deg": 125, "max_deg": 395},
            {"kind": "speed", "center": (553.0, 359.0), "face_r": 50.0, "bezel_r": 58, "min_deg": 125, "max_deg": 395},
        ],
        "bg_zones": [[(0, 112), (200, 112), (200, 300), (0, 300)]],
        "keep_circles": [(-4, 206, 74)],
        "keep_lines": [((10, 205), (140, 312), 26)],
        "fg_polys": [[(330, 620), (700, 620), (700, 688), (330, 688)]],
    },
}

TRAFFIC = {
    "sedan_rear": (
        (56, 36),
        8801,
        "Strictly symmetric DEAD-CENTER 0-degree straight rear view photograph of ONE dark metallic blue modern sedan car, perfectly level bumper, symmetrical left and right red taillights, camera perpendicular to trunk. Isolated on pure solid bright #00FF00 green screen background, ZERO road, ZERO shadow, ZERO 3/4 turn.",
    ),
    "suv_rear": (
        (60, 42),
        8821,
        "Dead-center 0-degree FLAT REAR TAILGATE view photograph directly behind ONE boxy black-and-silver SUV car (symmetric left & right bright red taillights, rear windshield with wiper, license plate in middle, black rear bumper, whole car visible squarely from behind). Isolated on pure solid bright #00FF00 green screen, ZERO 3/4 turn, ZERO side profile, ZERO road.",
    ),
    "van_rear": (
        (60, 46),
        8815,
        "Strictly symmetric DEAD-CENTER 0-degree flat straight-behind photograph of ONE white boxy Sprinter cargo van rear twin doors with vertical left/right taillights and black rear bumper step, camera directly behind center door seam facing straight ahead. Pure solid white studio backdrop, ZERO 3/4 view, ZERO side profile.",
    ),
    "sedan_front": (
        (56, 36),
        8899,
        "Strictly symmetric DEAD-CENTER 0-degree straight front view photograph of ONE silver-blue sports sedan car facing dead ahead toward camera, glowing symmetrical white headlights, center grille, dark windshield. Isolated on pure solid bright #00FF00 green screen background, ZERO road, ZERO shadow, ZERO trees.",
    ),
}


def _build_clean_sedan_front() -> Image.Image:
    """Crisp symmetric dead-center front view silver-blue sports sedan fallback."""
    w, h = 56, 36
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    outline = (16, 18, 24, 255)
    body = (192, 206, 224, 255)
    body_mid = (138, 156, 178, 255)
    body_sh = (82, 96, 118, 255)
    glass = (34, 48, 68, 255)
    glass_hi = (98, 134, 162, 255)
    tire = (22, 24, 30, 255)
    grille = (26, 30, 38, 255)
    lamp = (255, 250, 212, 255)
    lamp_core = (255, 255, 255, 255)

    d.rectangle((8, 27, 15, 34), fill=tire, outline=outline)
    d.rectangle((40, 27, 47, 34), fill=tire, outline=outline)
    d.polygon([(17, 7), (38, 7), (44, 16), (11, 16)], fill=body_mid, outline=outline)
    d.polygon([(19, 9), (36, 9), (41, 15), (14, 15)], fill=glass)
    d.line([(20, 10), (32, 10)], fill=glass_hi)
    d.rectangle((8, 14, 12, 17), fill=body_sh, outline=outline)
    d.rectangle((43, 14, 47, 17), fill=body_sh, outline=outline)
    d.polygon([(8, 16), (47, 16), (50, 22), (49, 29), (6, 29), (5, 22)], fill=body, outline=outline)
    d.rectangle((7, 23, 48, 28), fill=body_mid)
    d.rectangle((14, 25, 41, 29), fill=grille)
    d.line([(16, 17), (14, 22)], fill=body_sh)
    d.line([(39, 17), (41, 22)], fill=body_sh)
    for lx in (8, 41):
        d.rectangle((lx, 19, lx + 6, 22), fill=lamp, outline=outline)
        d.rectangle((lx + 1, 20, lx + 4, 21), fill=lamp_core)
    return im


def build_all(force: bool = False, force_enclosed_cabins: bool = False) -> dict:
    del force_enclosed_cabins  # cockpit raws are measured fixtures; never regenerated
    summary: dict = {"vehicles": [], "traffic": [], "qc": {}}
    for vid, cfg in VEHICLES.items():
        vdir = LIBRARY / vid
        vdir.mkdir(parents=True, exist_ok=True)
        stale = vdir / "wheel_sheet.png"
        if stale.is_file():
            stale.unlink()
        rear_sheet = None
        if cfg["mode"] == "car_fpv":
            res = _build_car(vid, cfg)
            res["wheel_sheet"].save(vdir / "wheel_rot_sheet.png")
            res["hands_sheet"].save(vdir / "hands_rot_sheet.png")
            if res.get("wheel_hands_sheet") is not None:
                res["wheel_hands_sheet"].save(vdir / "wheel_hands_rot_sheet.png")
            rear = _build_sprite(f"{vid}_rear", cfg["rear_prompt"], cfg["rear_size"], cfg["seed"] + 50, force=force, enforce_sym=True)
            rear.save(vdir / "rear.png")
        else:
            res = _build_moto(vid, cfg, force=force)
            rear_sheet, rear = _build_moto_rear_sheet(force=force, vid=vid)
            rear_sheet.save(vdir / "rear_sheet.png")
            rear.save(vdir / "rear.png")
        res["cockpit"].save(vdir / "cockpit.png")
        dm_path = vdir / "dial_mask.png"
        if res.get("dial_mask") is not None:
            res["dial_mask"].save(dm_path)
        elif dm_path.is_file():
            dm_path.unlink()
        meta = res["meta"]
        (vdir / "vehicle.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        _write_overlay(vid, res, rear_sheet)

        qc: dict = {}
        alpha = np.asarray(res["cockpit"])[..., 3]
        qc["alpha_binary"] = bool(np.isin(alpha, (0, 255)).all())
        if cfg["mode"] == "car_fpv":
            qc["glass_clear_ratio"] = {k: round(_poly_ratio(alpha, p), 4) for k, p in meta["glass_polys_px"].items() if len(p) > 2}
            qc["glass_seed_clear_ratio"] = {}
            for k, poly in cfg["glass_polys"].items():
                pp = [raw_to_px(x, y, meta["crop_box"]) for x, y in poly]
                qc["glass_seed_clear_ratio"][k] = round(_poly_ratio(alpha, pp, erode_px=3), 4)
            roof = qc_car_roof_enclosed(res["cockpit"])
            qc["roof"] = roof
            if not roof["ok"]:
                raise RuntimeError(f"{vid} roof QC failed: {roof}")
            cw, ch = meta["hands_cell"]
            mid = len(WHEEL_ANGLES) // 2
            neutral = res["hands_sheet"].crop((mid * cw, 0, mid * cw + cw, ch))
            plate = Image.new("RGBA", (OUT_W, OUT_H), (0, 0, 0, 0))
            plate.paste(neutral, (meta["hands_pos"][0] - cw // 2, meta["hands_pos"][1] - ch // 2), neutral)
            grips = res["hands_qc"]["grips"]
            center = res["hands_qc"]["center"]
            inner = res["hands_qc"]["inner"]
            hands = qc_driver_hands(plate, grips, center, inner)
            qc["hands"] = hands
            if not hands["ok"]:
                raise RuntimeError(f"{vid} hands QC failed: {hands}")
        if cfg["mode"] == "moto_fpv":
            open_sky = qc_moto_cockpit_open_sky(res["cockpit"], meta["horizon_y"])
            qc["open_sky"] = open_sky
            if not open_sky["ok"]:
                raise RuntimeError(f"{vid} cockpit open-sky QC failed: {open_sky}")
            qc["rear"] = {**_rear_metrics(rear), **_REAR_QC.get(vid, {})}
        summary["qc"][vid] = qc
        summary["vehicles"].append(vid)

    tdir = LIBRARY / "traffic"
    tdir.mkdir(parents=True, exist_ok=True)
    for tname, (sz, seed, prompt) in TRAFFIC.items():
        spr = _build_sprite(f"traffic_{tname}", prompt, sz, seed, force=force, enforce_sym=True, strip_ground=True)
        if tname == "sedan_front" and not qc_cutout_clean(spr, max_bottom_width_ratio=0.72)["ok"]:
            spr = _build_clean_sedan_front()
        spr.save(tdir / f"{tname}.png")
        summary["traffic"].append(tname)

    (LIBRARY / "source.json").write_text(json.dumps({
        "origin": "real_photo_pixelized_vehicles",
        "provider": "siliconflow_flux_and_kolors",
        "hash": hashlib.sha256((LIBRARY / "jdm_coupe" / "cockpit.png").read_bytes()).hexdigest()[:16],
        "created_at": CREATED_AT,
    }, indent=2) + "\n", encoding="utf-8")
    summary["cruiser_refresh"] = dict(_CRUISER_REFRESH)
    DEBUG.mkdir(parents=True, exist_ok=True)
    (DEBUG / "qc_report.json").write_text(json.dumps(summary["qc"], indent=2) + "\n", encoding="utf-8")
    return summary


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--force", action="store_true")
    p.add_argument("--force-cabins", action="store_true")
    args = p.parse_args()
    res = build_all(force=args.force, force_enclosed_cabins=args.force_cabins)
    print(json.dumps(res, indent=1))
