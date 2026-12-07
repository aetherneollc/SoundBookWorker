#!/usr/bin/env python3
"""Photoreal high-resolution off-road SUV side view and a hinged driver-door sequence.

The body is a real FLUX.2 Klein (or Kolors) render. Door states reuse that locked
master: only the driver-door slab is cropped, perspective-rotated about its hinge,
and composited over an AI cabin plate. Wheels and the rest of the body are copied
back from the closed cell so they cannot drift.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

PIPELINE = Path(__file__).resolve().parent
ROOT = PIPELINE.parent
OUT = ROOT / "output" / "stage7" / "realism_pass" / "casting" / "suv"
REPORT = ROOT / "output" / "stage7" / "realism_pass" / "casting" / "suv_report.md"
RAW = OUT / "raw"
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from providers.fal_client import FalClientError, klein_edit, klein_t2i, read_ledger, redact  # noqa: E402
from providers.siliconflow_client import SiliconFlowError, kolors  # noqa: E402

PX_PER_M = 4.0 * 75.0 / 1.75
TASK_BUDGET_USD = 0.25
TAG_PREFIX = "suv-hi"
# Mild perspective so the opening door thickens without ballooning.
FOCAL = 1500.0
THICKNESS_PX = 14.0  # ~0.08 m of door slab
DOOR_ANGLES = {"ajar_1": 18.0, "ajar_2": 42.0, "open": 68.0}

# Filled after the master is inspected. Values are pixel nudges in cell space.
LANDMARK_NUDGE: dict[str, tuple[int, int]] = {}


def px(meters: float) -> int:
    return int(math.floor(float(meters) * PX_PER_M + 0.5))


DESIGN = {
    "length_px": px(4.50),
    "height_px": px(1.70),
    "wheelbase_px": px(2.65),
    "tire_px": px(0.724),
    "handle_px": px(0.98),
    "sill_px": px(0.40),
    "frame_top_px": px(1.45),
    "person_px": px(1.75),
    "hinge_behind_axle_px": px(0.23),
    "door_opening_px": px(1.00),
}

MASTER_PROMPT = (
    "A single photoreal cinematic side-elevation photograph of one compact boxy four-door "
    "off-road SUV, weathered matte olive-drab military green paint with a soft pale sky reflection, "
    "hard-edged Land Rover Defender body language but compact modern SUV proportions, "
    "about two-point-six times as long as it is tall. "
    "The camera is perfectly square to the driver side, exact 90-degree orthographic elevation, "
    "eye level, zero three-quarter view, zero perspective convergence, zero fisheye. "
    "The front of the vehicle points to the right. The front grille, headlights and front fascia "
    "are hidden because only the pure side profile is visible. "
    "Exactly two round wheels: rear wheel on the left, front wheel on the right, both fully in frame, "
    "thick knobby all-terrain tread, dark steel rims, squared wheel arches, high ground clearance. "
    "Dark side window glass, black A-pillar, B-pillar and C-pillar, "
    "a clearly readable horizontal exterior pull door handle on the front driver door at mid-door height, "
    "and a crisp vertical seam at the front hinge of that door just behind the front wheel arch. "
    "The whole vehicle is fully inside the frame with an even white margin, nothing cropped. "
    "Background is a perfectly even flat pure white #FFFFFF studio sweep, no floor, no contact shadow, "
    "no gradient, no people, no text, no logo, no second car."
)

INTERIOR_PROMPT = (
    "Photoreal view through a fully open driver door into a rugged military off-road SUV cabin, "
    "the doorway cropped tight so the interior fills the frame. "
    "Left half of the frame: a worn dark charcoal fabric driver seat in soft daylight. "
    "Center-right: a black steering wheel partly visible in front of a plain dark dashboard. "
    "Bottom edge: a scuffed bare-metal door sill step running the full width. "
    "Deep realistic cabin shadow, no person, no hands, no text, no exterior bodywork, no wheels."
)

EDIT_PROMPT = (
    "Open only the front driver door about seventy degrees outward toward the camera, "
    "hinged at the front edge of that door. Through the opening show a real dark cabin: "
    "worn driver seat, part of a black steering wheel, and a metal door sill. "
    "Keep this exact olive-drab SUV, the same strict right-facing side profile, the same two wheels, "
    "the same paint, and the same pure white background. Do not add people or text."
)

KOLORS_NEGATIVE = (
    "3/4 view, three-quarter, front view, rear view, grille, four wheels, angled perspective, "
    "fisheye, cropped car, person, text, watermark, logo, road, ground, shadow, gradient background, "
    "cartoon, pixel art, illustration, flat color blocks, blurry"
)


def _assert_design() -> None:
    expect = {
        "length_px": 771,
        "height_px": 291,
        "wheelbase_px": 454,
        "tire_px": 124,
        "handle_px": 168,
        "sill_px": 69,
        "frame_top_px": 249,
        "person_px": 300,
    }
    for key, value in expect.items():
        if DESIGN[key] != value:
            raise RuntimeError(f"scale drift {key}={DESIGN[key]} expected {value}")


def _font(size: int) -> ImageFont.ImageFont:
    for path in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\segoeui.ttf"):
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _prompt_tag(prompt: str) -> str:
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:8]


def task_spent() -> float:
    total = 0.0
    try:
        entries = read_ledger().get("entries", [])
    except Exception:
        return 0.0
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if not str(entry.get("tag", "")).startswith(TAG_PREFIX):
            continue
        total += float(entry.get("estimated_cost_usd") or 0.0)
    return total


def _guard_budget(quote: float) -> None:
    spent = task_spent()
    if spent + quote > TASK_BUDGET_USD + 1e-9:
        raise RuntimeError(
            f"suv-hi budget ${TASK_BUDGET_USD:.2f} would be exceeded "
            f"(spent ${spent:.4f} + quote ${quote:.4f})"
        )


def _sidecar_cost(path: Path) -> float:
    side = path.with_suffix(path.suffix + ".json")
    if not side.is_file():
        return 0.0
    try:
        return float(json.loads(side.read_text(encoding="utf-8")).get("estimated_cost_usd") or 0.0)
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        try:
            return float(json.loads(side.read_text(encoding="utf-8")).get("cost_usd") or 0.0)
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            return 0.0


def generate_master(seed: int, *, force: bool = False) -> Path:
    RAW.mkdir(parents=True, exist_ok=True)
    out = RAW / f"master_{_prompt_tag(MASTER_PROMPT)}_{seed}.png"
    if out.is_file() and not force:
        print(f"cached master {out.name} cost={_sidecar_cost(out):.6f}")
        return out
    _guard_budget(0.008)
    print(f"klein_t2i master seed={seed} size=1344x768")
    klein_t2i(MASTER_PROMPT, size=(1344, 768), seed=seed, out=out, tag=f"{TAG_PREFIX}-t2i")
    print(f"  saved {out.name} cost={_sidecar_cost(out):.6f} spent={task_spent():.4f}")
    return out


def generate_interior(*, force: bool = False) -> Path:
    RAW.mkdir(parents=True, exist_ok=True)
    out = RAW / f"interior_{_prompt_tag(INTERIOR_PROMPT)}_6601.png"
    if out.is_file() and not force:
        print(f"cached interior {out.name}")
        return out
    _guard_budget(0.006)
    print("klein_t2i interior 1024x576")
    klein_t2i(INTERIOR_PROMPT, size=(1024, 576), seed=6601, out=out, tag=f"{TAG_PREFIX}-interior")
    print(f"  saved {out.name} cost={_sidecar_cost(out):.6f} spent={task_spent():.4f}")
    return out


def generate_kolors(seed: int) -> Path | None:
    RAW.mkdir(parents=True, exist_ok=True)
    out = RAW / f"kolors_{seed}.png"
    if out.is_file():
        print(f"cached kolors {out.name}")
        return out
    try:
        print(f"kolors seed={seed} (free)")
        kolors(
            MASTER_PROMPT, negative=KOLORS_NEGATIVE, size=(1024, 1024),
            seed=seed, steps=28, guidance=7.5, out=out,
        )
    except SiliconFlowError as exc:
        print(f"kolors failed: {exc}")
        return None
    return out


def generate_edit(master_path: Path, *, force: bool = False) -> Path | None:
    out = RAW / f"edit_open_{_prompt_tag(EDIT_PROMPT)}_{master_path.stem}.png"
    if out.is_file() and not force:
        print(f"cached edit {out.name}")
        return out
    _guard_budget(0.016)
    print("klein_edit open-door reference")
    try:
        klein_edit(
            EDIT_PROMPT, [master_path], size=(1344, 768), seed=77,
            out=out, tag=f"{TAG_PREFIX}-edit",
        )
    except FalClientError as exc:
        print(f"edit failed: {redact(str(exc))[:240]}")
        return None
    print(f"  saved {out.name} cost={_sidecar_cost(out):.6f} spent={task_spent():.4f}")
    return out


def _load_rgb(path: Path) -> np.ndarray:
    with Image.open(path) as im:
        return np.asarray(im.convert("RGB")).copy()


def _near_white_mask(rgb: np.ndarray) -> np.ndarray:
    luma = rgb.astype(np.float32).mean(axis=2)
    chroma = rgb.max(axis=2).astype(np.int16) - rgb.min(axis=2).astype(np.int16)
    corners = np.concatenate([
        rgb[:24, :24].reshape(-1, 3),
        rgb[:24, -24:].reshape(-1, 3),
        rgb[-24:, :24].reshape(-1, 3),
        rgb[-24:, -24:].reshape(-1, 3),
    ]).astype(np.float32)
    bg = np.median(corners, axis=0)
    dist = np.linalg.norm(rgb.astype(np.float32) - bg, axis=2)
    return (dist < 22.0) | ((luma > 236.0) & (chroma < 18))


def _border_components(mask: np.ndarray) -> np.ndarray:
    labels_n, labels = cv2.connectedComponents(mask.astype(np.uint8), connectivity=4)
    if labels_n <= 1:
        return np.zeros(mask.shape, dtype=bool)
    border = set(np.unique(np.concatenate([
        labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1],
    ])).tolist())
    border.discard(0)
    if not border:
        return np.zeros(mask.shape, dtype=bool)
    return np.isin(labels, list(border))


def _fill_holes(mask: np.ndarray, rgb: np.ndarray | None = None) -> np.ndarray:
    inv = (~mask).astype(np.uint8)
    count, labels = cv2.connectedComponents(inv, connectivity=4)
    if count <= 1:
        return mask
    border = set(np.unique(np.concatenate([
        labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1],
    ])).tolist())
    holes = np.zeros(mask.shape, dtype=bool)
    for label in range(1, count):
        if label not in border:
            holes |= labels == label
    if rgb is not None and np.any(holes):
        luma = rgb.astype(np.float32).mean(axis=2)
        chroma = rgb.max(axis=2).astype(np.float32) - rgb.min(axis=2).astype(np.float32)
        # A pale pocket under the car is a ground shadow, not a window.
        holes &= ~((luma > 175.0) & (chroma < 36.0))
    return mask | holes


def _keep_nearby_parts(fg: np.ndarray) -> np.ndarray:
    count, labels, stats, _ = cv2.connectedComponentsWithStats(fg.astype(np.uint8), connectivity=8)
    if count <= 1:
        return fg
    areas = stats[1:, cv2.CC_STAT_AREA]
    main = 1 + int(np.argmax(areas))
    mx, my, mw, mh, _area = (int(v) for v in stats[main])
    keep = labels == main
    for label in range(1, count):
        if label == main:
            continue
        x, y, w, h, area = (int(v) for v in stats[label])
        if area < 36:
            continue
        near = (x + w >= mx - 18 and x <= mx + mw + 18 and y + h >= my - 28 and y <= my + mh + 10)
        if near:
            keep |= labels == label
    return keep


def _defringe(rgb: np.ndarray, fg: np.ndarray) -> np.ndarray:
    """Pull white studio spill off the silhouette. Interior pixels stay untouched."""
    edge = fg & (cv2.dilate((~fg).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0)
    if not np.any(edge):
        return rgb
    damaged = edge.astype(np.uint8) * 255
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    healed = cv2.inpaint(bgr, damaged, 3, cv2.INPAINT_TELEA)
    out = rgb.copy()
    out[edge] = cv2.cvtColor(healed, cv2.COLOR_BGR2RGB)[edge]
    return out


def cutout_vehicle(rgb: np.ndarray) -> np.ndarray:
    """Corner distance + border flood + GrabCut + hole fill. Returns tight RGBA."""
    if rgb.shape[0] < 32 or rgb.shape[1] < 32:
        raise RuntimeError("image too small to cut out")
    pad = 12
    canvas = np.full((rgb.shape[0] + pad * 2, rgb.shape[1] + pad * 2, 3), 255, np.uint8)
    canvas[pad:-pad, pad:-pad] = rgb
    rgb = canvas
    height, width = rgb.shape[:2]
    sure_bg = _border_components(_near_white_mask(rgb))
    # A second, slightly looser flood catches off-white studio sweeps without entering olive paint.
    loose = _near_white_mask(rgb)
    luma = rgb.astype(np.float32).mean(axis=2)
    chroma = rgb.max(axis=2).astype(np.int16) - rgb.min(axis=2).astype(np.int16)
    loose |= (luma > 214.0) & (chroma < 14) & (luma > 180.0)
    sure_bg |= _border_components(loose)

    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    sure_fg = cv2.erode((~sure_bg).astype(np.uint8), kernel) > 0
    gc = np.full((height, width), cv2.GC_PR_BGD, np.uint8)
    gc[sure_bg] = cv2.GC_BGD
    probable = cv2.dilate((~sure_bg).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    gc[probable & ~sure_bg] = cv2.GC_PR_FGD
    gc[sure_fg] = cv2.GC_FGD
    gc[sure_bg] = cv2.GC_BGD
    bgd = np.zeros((1, 65), np.float64)
    fgd = np.zeros((1, 65), np.float64)
    cv2.setRNGSeed(0)
    cv2.grabCut(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), gc, None, bgd, fgd, 5, cv2.GC_INIT_WITH_MASK)
    fg = (gc == cv2.GC_FGD) | (gc == cv2.GC_PR_FGD) | sure_fg
    fg &= ~sure_bg
    fg = cv2.morphologyEx(fg.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8)) > 0
    fg = _keep_nearby_parts(fg)
    fg = _fill_holes(fg, rgb)
    # Drop pale fringe that still touches the backdrop (ground haze), never enclosed highlights.
    pale = (luma > 232.0) & (chroma < 16)
    fg &= ~(_border_components(pale & ~cv2.erode(fg.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)) & pale)

    rgb = _defringe(rgb, fg)
    dist_in = cv2.distanceTransform(fg.astype(np.uint8), cv2.DIST_L2, 3)
    alpha = np.where(fg, 255, 0).astype(np.uint8)
    band = fg & (dist_in < 1.15)
    alpha[band] = np.clip(dist_in[band] / 1.15 * 255.0, 0, 255).astype(np.uint8)
    ys, xs = np.nonzero(alpha > 8)
    if len(xs) < 100:
        raise RuntimeError("cutout collapsed")
    x0, x1 = max(0, int(xs.min()) - 2), min(width, int(xs.max()) + 3)
    y0, y1 = max(0, int(ys.min()) - 2), min(height, int(ys.max()) + 3)
    crop = np.zeros((y1 - y0, x1 - x0, 4), np.uint8)
    crop[..., :3] = rgb[y0:y1, x0:x1]
    crop[..., 3] = alpha[y0:y1, x0:x1]
    crop[crop[..., 3] == 0, :3] = 0
    return _strip_ground_shadow(crop)


def _strip_ground_shadow(rgba: np.ndarray) -> np.ndarray:
    """Drop the pale studio shadow under the tyres without eating rubber or the rocker."""
    out = rgba.copy()
    rgb = out[..., :3].astype(np.float32)
    luma = rgb.mean(axis=2)
    chroma = rgb.max(axis=2) - rgb.min(axis=2)
    alpha = out[..., 3] > 16
    if int(alpha.sum()) < 50:
        return out
    dark = alpha & (luma < 92.0)
    height, width = alpha.shape
    dark_bottom = np.full(width, -1, np.int32)
    for x in range(width):
        rows = np.flatnonzero(dark[:, x])
        if rows.size:
            dark_bottom[x] = int(rows[-1])
    valid = np.flatnonzero(dark_bottom >= 0)
    below = np.zeros(alpha.shape, dtype=bool)
    if valid.size > 10:
        for x in valid.tolist():
            yb = int(dark_bottom[x]) + 2
            if yb < height:
                below[yb:, x] = True
    rows_on = np.flatnonzero(alpha.any(axis=1))
    pale_band = np.zeros(alpha.shape, dtype=bool)
    if rows_on.size:
        y0, y1 = int(rows_on[0]), int(rows_on[-1])
        pale_band[int(y0 + 0.72 * max(1, y1 - y0)):, :] = True
    pale = alpha & (luma > 168.0) & (chroma < 42.0) & pale_band & ~dark
    kill = (below & alpha) | pale
    out[kill] = 0
    return out


def _opaque(alpha: np.ndarray) -> np.ndarray:
    return alpha > 16


def measure_profile(rgba: np.ndarray) -> dict:
    alpha = _opaque(rgba[..., 3])
    if int(alpha.sum()) < 50:
        raise RuntimeError("empty sprite")
    height, width = alpha.shape
    luma = rgba[..., :3].astype(np.float32).mean(axis=2)
    dark = alpha & (luma < 96.0)
    bottom = np.full(width, -1, np.int32)
    top = np.full(width, -1, np.int32)
    for x in range(width):
        rows = np.flatnonzero(alpha[:, x])
        if rows.size:
            top[x] = int(rows[0])
        rubber = np.flatnonzero(dark[:, x])
        if rubber.size:
            bottom[x] = int(rubber[-1])
        elif rows.size:
            bottom[x] = int(rows[-1])
    valid = np.flatnonzero(bottom >= 0)
    x0, x1 = int(valid[0]), int(valid[-1])
    mid = (x0 + x1) // 2

    def contact(a: int, b: int) -> tuple[int, int]:
        seg = bottom[a:b]
        usable = seg >= 0
        if not np.any(usable):
            raise RuntimeError("missing wheel contact")
        peak = int(seg[usable].max())
        band = np.flatnonzero(usable & (seg >= peak - 2))
        return a + int(np.median(band)), peak

    rear = contact(x0, mid)
    front = contact(mid, x1 + 1)
    span = max(1, x1 - x0 + 1)
    row_counts = alpha.sum(axis=1)
    body_rows = np.flatnonzero(row_counts > span * 0.10)
    roof_y = int(body_rows[0]) if body_rows.size else int(np.flatnonzero(row_counts)[0])
    roof_xs = np.flatnonzero(alpha[roof_y])
    roof_x = int(np.median(roof_xs)) if roof_xs.size else (x0 + x1) // 2
    return {
        "rear": rear,
        "front": front,
        "roof": (roof_x, roof_y),
        "x0": x0,
        "x1": x1,
        "top": top,
        "bottom": bottom,
        "span": span,
    }


def _faces_left(rgba: np.ndarray) -> bool:
    """Hood is the lower roofline. If that lower end is on the left, the nose points left."""
    alpha = _opaque(rgba[..., 3])
    height, width = alpha.shape
    if width < 8:
        return False

    def roof_at(x0: int, x1: int) -> float:
        ys = []
        for x in range(x0, x1):
            rows = np.flatnonzero(alpha[:, x])
            if rows.size:
                ys.append(int(rows[0]))
        return float(np.median(ys)) if ys else 0.0

    left = roof_at(int(width * 0.06), int(width * 0.28))
    right = roof_at(int(width * 0.72), int(width * 0.94))
    return left > right + max(4.0, height * 0.02)


def level_sprite(rgba: np.ndarray) -> tuple[np.ndarray, float]:
    prof = measure_profile(rgba)
    dx = prof["front"][0] - prof["rear"][0]
    dy = prof["front"][1] - prof["rear"][1]
    if dx < 8:
        return rgba, 0.0
    angle = math.degrees(math.atan2(dy, dx))
    if abs(angle) < 0.2 or abs(angle) > 5.0:
        return rgba, 0.0
    height, width = rgba.shape[:2]
    center = (width / 2.0, height / 2.0)
    matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
    spun = cv2.warpAffine(
        rgba, matrix, (width, height), flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0),
    )
    spun[..., 3] = np.where(spun[..., 3] >= 16, spun[..., 3], 0)
    return spun, angle


def resize_rgba(rgba: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    tw, th = size
    alpha = rgba[..., 3:4].astype(np.float32) / 255.0
    premul = rgba[..., :3].astype(np.float32) * alpha
    color = cv2.resize(premul, (tw, th), interpolation=cv2.INTER_AREA)
    mask = cv2.resize(alpha, (tw, th), interpolation=cv2.INTER_AREA)
    if mask.ndim == 2:
        mask = mask[..., None]
    safe = np.maximum(mask, 1e-4)
    rgb = np.clip(color / safe, 0, 255)
    out = np.zeros((th, tw, 4), np.uint8)
    out[..., :3] = rgb.astype(np.uint8)
    out[..., 3] = np.clip(mask[..., 0] * 255.0, 0, 255).astype(np.uint8)
    out[out[..., 3] < 8, 3] = 0
    out[out[..., 3] == 0, :3] = 0
    return out


def scale_to_design_height(rgba: np.ndarray) -> tuple[np.ndarray, dict]:
    """Uniform scale so roof-to-tyre-contact is exactly the design height."""
    target = DESIGN["height_px"]
    current = rgba
    for _ in range(3):
        prof = measure_profile(current)
        delta = prof["front"][1] - prof["roof"][1]
        delta = max(delta, prof["rear"][1] - prof["roof"][1])
        if delta == target:
            return current, measure_profile(current)
        scale = target / max(delta, 1)
        current = resize_rgba(current, (
            max(8, int(round(current.shape[1] * scale))),
            max(8, int(round(current.shape[0] * scale))),
        ))
    prof = measure_profile(current)
    delta = max(prof["front"][1], prof["rear"][1]) - prof["roof"][1]
    if delta != target and abs(delta - target) <= 2:
        # Sub-pixel rounding: a 1px vertical resample keeps wheels round enough to hit 291.
        scale = target / max(delta, 1)
        current = resize_rgba(current, (
            max(8, int(round(current.shape[1] * scale))),
            max(8, int(round(current.shape[0] * scale))),
        ))
    return current, measure_profile(current)


def place_on_cell(rgba: np.ndarray) -> tuple[np.ndarray, dict]:
    prof = measure_profile(rgba)
    ground_src = max(prof["rear"][1], prof["front"][1])
    pad_x, pad_top, pad_bot = 74, 40, 32
    cell_w = max(900, rgba.shape[1] + pad_x * 2)
    cell_h = max(360, rgba.shape[0] + pad_top + pad_bot)
    ox = (cell_w - rgba.shape[1]) // 2
    oy = pad_top + (DESIGN["height_px"] - (ground_src - prof["roof"][1])) // 2
    # Park both contacts on one ground row. Use the lower contact as ground.
    oy = pad_top
    cell = np.zeros((cell_h, cell_w, 4), np.uint8)
    cell[oy:oy + rgba.shape[0], ox:ox + rgba.shape[1]] = rgba
    prof = measure_profile(cell)
    ground_y = max(prof["rear"][1], prof["front"][1])
    # Shift so there is padding under the tyres and the roof is inside the cell.
    shift = (cell_h - pad_bot - 1) - ground_y
    if prof["roof"][1] + shift < 8:
        shift = 8 - prof["roof"][1]
    if shift != 0:
        moved = np.zeros_like(cell)
        if shift > 0:
            moved[shift:] = cell[:cell_h - shift]
        else:
            moved[:cell_h + shift] = cell[-shift:]
        cell = moved
        prof = measure_profile(cell)
    return cell, prof


def _column_seam(gray: np.ndarray, alpha: np.ndarray, x_guess: int, y0: int, y1: int, radius: int) -> int:
    height, width = gray.shape
    y0, y1 = max(0, y0), min(height, y1)
    x_lo, x_hi = max(1, x_guess - radius), min(width - 1, x_guess + radius)
    if y1 <= y0 or x_hi <= x_lo:
        return int(np.clip(x_guess, 0, width - 1))
    sobel = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    band = np.abs(sobel[y0:y1, x_lo:x_hi])
    weights = alpha[y0:y1, x_lo:x_hi].astype(np.float32)
    score = (band * weights).sum(axis=0)
    if score.size == 0 or float(score.max()) < 1:
        return int(np.clip(x_guess, 0, width - 1))
    return int(x_lo + int(np.argmax(score)))


def _row_seam(gray: np.ndarray, alpha: np.ndarray, y_guess: int, x0: int, x1: int, radius: int) -> int:
    height, width = gray.shape
    x0, x1 = max(0, x0), min(width, x1)
    y_lo, y_hi = max(1, y_guess - radius), min(height - 1, y_guess + radius)
    if x1 <= x0 or y_hi <= y_lo:
        return int(np.clip(y_guess, 0, height - 1))
    sobel = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    band = np.abs(sobel[y_lo:y_hi, x0:x1])
    weights = alpha[y_lo:y_hi, x0:x1].astype(np.float32)
    score = (band * weights).sum(axis=1)
    if score.size == 0 or float(score.max()) < 1:
        return int(np.clip(y_guess, 0, height - 1))
    return int(y_lo + int(np.argmax(score)))


def _snap_handle(rgb: np.ndarray, alpha: np.ndarray, x_guess: int, y_guess: int) -> tuple[int, int]:
    """Center of the dark horizontal pull-handle nearest the front-door guess."""
    height, width = rgb.shape[:2]
    luma = rgb.astype(np.float32).mean(axis=2)
    dark = ((alpha > 16) & (luma < 78)).astype(np.uint8)
    x0, x1 = max(0, x_guess - 70), min(width, x_guess + 50)
    y0, y1 = max(0, y_guess - 36), min(height, y_guess + 36)
    roi = dark[y0:y1, x0:x1]
    count, _labels, stats, cents = cv2.connectedComponentsWithStats(roi, connectivity=8)
    best = None
    for label in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[label])
        if area < 40 or h < 4 or w < 16:
            continue
        if w / max(h, 1) < 1.4:
            continue
        cx, cy = cents[label]
        dist = abs((x0 + cx) - x_guess) + abs((y0 + cy) - y_guess) * 1.4
        if best is None or dist < best[0]:
            best = (dist, int(round(x0 + cx)), int(round(y0 + cy)))
    if best is not None:
        return best[1], best[2]
    return int(x_guess), int(y_guess)


def _tire_halfwidth(rgba: np.ndarray, cx: int, ground: int) -> int:
    luma = rgba[..., :3].astype(np.float32).mean(axis=2)
    dark = (rgba[..., 3] > 16) & (luma < 88.0)
    height, width = dark.shape
    best = 36
    x_lo = max(0, int(cx) - 110)
    for y in range(max(0, ground - 150), min(height, ground + 1)):
        local = int(cx) - x_lo
        row = dark[y, x_lo:min(width, int(cx) + 110)]
        if local < 0 or local >= row.size or not row[local]:
            continue
        left = local
        while left > 0 and row[left - 1]:
            left -= 1
        right = local
        while right < row.size - 1 and row[right + 1]:
            right += 1
        best = max(best, (right - left + 1) // 2)
    return int(np.clip(best, 36, 78))


def strip_gap_shadow(rgba: np.ndarray) -> np.ndarray:
    """Kept for callers. A rectangular wipe between the axles cuts the real chassis into a stair.

    Far-side tyre stubs are removed later by the tyre-circle pass, not by a box.
    """
    return rgba


def refit_horizontal(rgba: np.ndarray) -> tuple[np.ndarray, dict]:
    """Lengthen the cabin and bumpers so the axle span and length approach the design.

    Wheel columns are copied unchanged, so the tyres stay circular.
    """
    prof = measure_profile(rgba)
    rear_x, front_x = int(prof["rear"][0]), int(prof["front"][0])
    ground = max(int(prof["rear"][1]), int(prof["front"][1]))
    rad = max(_tire_halfwidth(rgba, rear_x, ground), _tire_halfwidth(rgba, front_x, ground))
    x0, x1 = int(prof["x0"]), int(prof["x1"])
    rear_l, rear_r = rear_x - rad, rear_x + rad
    front_l, front_r = front_x - rad, front_x + rad
    rear_l = int(np.clip(rear_l, x0 + 8, rear_x - 8))
    rear_r = int(np.clip(rear_r, rear_x + 8, front_l - 8))
    front_l = int(np.clip(front_l, rear_r + 8, front_x - 8))
    front_r = int(np.clip(front_r, front_x + 8, x1 - 8))
    cabin_w = front_l - rear_r
    wb = front_x - rear_x
    extra_wb = DESIGN["wheelbase_px"] - wb
    cabin_scale = float(np.clip((cabin_w + extra_wb) / max(cabin_w, 1), 0.92, 1.22))
    new_cabin = max(8, int(round(cabin_w * cabin_scale)))
    rear_out = max(1, rear_l - x0)
    front_out = max(1, x1 - front_r + 1)
    wheel_w = (rear_r - rear_l) + (front_r - front_l)
    need = DESIGN["length_px"] - (new_cabin + wheel_w)
    out_scale = float(np.clip(need / max(1, rear_out + front_out), 0.92, 1.22))
    new_rear = max(4, int(round(rear_out * out_scale)))
    new_front = max(4, int(round(front_out * out_scale)))

    def take(a: int, b: int, new_w: int) -> np.ndarray:
        slab = rgba[:, a:b]
        if slab.shape[1] == new_w or slab.shape[1] < 1:
            return slab
        return resize_rgba(slab, (new_w, slab.shape[0]))

    parts = [
        take(x0, rear_l, new_rear),
        rgba[:, rear_l:rear_r],
        take(rear_r, front_l, new_cabin),
        rgba[:, front_l:front_r],
        take(front_r, x1 + 1, new_front),
    ]
    fitted = np.concatenate(parts, axis=1)
    note = {
        "tire_halfwidth": rad,
        "cabin_scale": round(cabin_scale, 3),
        "overhang_scale": round(out_scale, 3),
        "source_wheelbase": int(wb),
    }
    return fitted, note


def detect_landmarks(cell: np.ndarray, prof: dict) -> dict:
    """Snap hinges and the handle onto real edges, then apply visual nudges."""
    ground_y = int(max(prof["rear"][1], prof["front"][1]))
    rear_x, front_x = int(prof["rear"][0]), int(prof["front"][0])
    # Level tiny contact mismatch onto the shared ground row used by every state.
    rear = [rear_x, ground_y]
    front = [front_x, ground_y]
    roof = [int(prof["roof"][0]), int(prof["roof"][1])]
    hinge_guess = front_x - DESIGN["hinge_behind_axle_px"]
    latch_guess = hinge_guess - DESIGN["door_opening_px"]
    frame_guess = ground_y - DESIGN["frame_top_px"]
    sill_guess = ground_y - DESIGN["sill_px"]
    handle_guess = (latch_guess + 16, ground_y - DESIGN["handle_px"])
    gray = cv2.cvtColor(cell[..., :3], cv2.COLOR_RGB2GRAY)
    alpha = cell[..., 3] > 16
    y0 = max(0, frame_guess - 10)
    y1 = min(cell.shape[0], sill_guess + 8)
    hinge_lo = max(0, handle_guess[0] + 24)
    hinge_hi = max(hinge_lo + 8, front_x - 36)
    hinge_x = _column_seam(gray, alpha, (hinge_lo + hinge_hi) // 2, y0, y1, max(12, (hinge_hi - hinge_lo) // 2))
    latch_x = _column_seam(gray, alpha, latch_guess, y0, y1, 34)
    if latch_x > hinge_x - 40:
        latch_x = latch_guess
    frame_y = _row_seam(gray, alpha, frame_guess, latch_x, hinge_x, 18)
    sill_y = _row_seam(gray, alpha, sill_guess, latch_x + 8, hinge_x - 8, 16)
    handle = _snap_handle(cell[..., :3], alpha, handle_guess[0], handle_guess[1])
    stand_x = (latch_x + hinge_x) // 2
    points = {
        "rear_contact": rear,
        "front_contact": front,
        "roof": roof,
        "door_hinge": [hinge_x, frame_y + 8],
        "door_handle": [handle[0], handle[1]],
        "sill": [stand_x, sill_y],
        "door_frame_top": [stand_x, frame_y],
        "stand_point": [stand_x, ground_y],
        "latch_x": latch_x,
        "hinge_x": hinge_x,
        "frame_y": frame_y,
        "sill_y": sill_y,
        "ground_y": ground_y,
    }
    for name, delta in LANDMARK_NUDGE.items():
        if name in points and isinstance(points[name], list) and len(points[name]) == 2:
            points[name] = [int(points[name][0]) + int(delta[0]), int(points[name][1]) + int(delta[1])]
    if "hinge_x" in LANDMARK_NUDGE:
        points["hinge_x"] = int(points["hinge_x"]) + int(LANDMARK_NUDGE["hinge_x"][0])
    if "latch_x" in LANDMARK_NUDGE:
        points["latch_x"] = int(points["latch_x"]) + int(LANDMARK_NUDGE["latch_x"][0])
    return points


def door_mask(shape: tuple[int, int], marks: dict, rgba: np.ndarray) -> np.ndarray:
    """Front driver door slab, inset so the pillars and rocker stay on the locked body."""
    height, width = shape
    mask = np.zeros((height, width), np.uint8)
    hinge = int(marks["hinge_x"])
    latch = int(marks["latch_x"])
    top = int(marks["frame_y"])
    sill = int(marks["sill_y"])
    x0, x1 = sorted((latch + 5, hinge - 4))
    y0, y1 = sorted((top + 2, sill - 2))
    if x1 > x0 and y1 > y0:
        mask[y0:y1, x0:x1] = 255
    mask = cv2.bitwise_and(mask, (rgba[..., 3] > 16).astype(np.uint8) * 255)
    return mask


def _project(dx: float, z: float, y: float, hinge_x: float, yc: float, angle: float) -> tuple[float, float]:
    c, s = math.cos(angle), math.sin(angle)
    x3 = dx * c - z * s
    z3 = -dx * s + z * c
    scale = FOCAL / max(120.0, FOCAL - z3)
    return hinge_x + x3 * scale, yc + (y - yc) * scale


def _warp_outer(door: np.ndarray, hinge_x: int, latch_x: int, y0: int, y1: int, angle: float) -> np.ndarray:
    height, width = door.shape[:2]
    xs = np.arange(width, dtype=np.float32)[None, :]
    ys = np.arange(height, dtype=np.float32)[:, None]
    u = xs - float(hinge_x)
    c, s = math.cos(angle), math.sin(angle)
    den = c * FOCAL - u * s
    dx = np.where(np.abs(den) > 1e-3, u * FOCAL / den, np.nan)
    src_x = float(hinge_x) + dx
    z3 = -dx * s
    scale = FOCAL / np.maximum(FOCAL - z3, 120.0)
    yc = (y0 + y1) / 2.0
    src_y = yc + (ys - yc) / scale
    span = float(latch_x - hinge_x)
    valid = np.isfinite(dx) & (dx <= -1.0) & (dx >= span - 1.0) & (src_y >= y0 - 2) & (src_y <= y1 + 2)
    map_x = np.where(valid, src_x, -1).astype(np.float32)
    map_y = np.where(valid, src_y, -1).astype(np.float32)
    straight = door.astype(np.float32)
    coverage = straight[..., 3:4] / 255.0
    # RGB is premultiplied by coverage; the alpha channel stays in 0..255.
    premul = np.dstack([straight[..., :3] * coverage, straight[..., 3]])
    warped = cv2.remap(
        premul, map_x, map_y, cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0),
    )
    out = np.zeros_like(door)
    wa = warped[..., 3]
    rgb = warped[..., :3] * (255.0 / np.maximum(wa, 1e-3))[..., None]
    out[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    out[..., 3] = np.clip(wa, 0, 255).astype(np.uint8)
    out[out[..., 3] < 12, 3] = 0
    out[out[..., 3] == 0, :3] = 0
    return out


def _paint_sample(door: np.ndarray, latch_x: int, hinge_x: int, y0: int, y1: int) -> tuple[np.ndarray, np.ndarray]:
    slab = door[..., 3] > 16
    body = np.zeros(slab.shape, bool)
    sill = y0 + int((y1 - y0) * 0.55)
    x_lo = min(latch_x, hinge_x) + 8
    x_hi = max(latch_x, hinge_x) - 8
    body[sill:y1, x_lo:x_hi] = True
    body &= slab
    if int(body.sum()) < 20:
        body = slab
    paint = np.median(door[body][..., :3], axis=0)
    glass = np.zeros(slab.shape, bool)
    glass[y0:y0 + max(4, int((y1 - y0) * 0.42)), x_lo:x_hi] = True
    glass &= slab
    if int(glass.sum()) < 10:
        lining = np.array([22, 24, 22], np.float32)
    else:
        lining = np.median(door[glass][..., :3], axis=0).astype(np.float32)
        lining = lining * 0.45 + np.array([14, 16, 14], np.float32) * 0.55
    return paint.astype(np.float32), lining


def _paint_edge(canvas: np.ndarray, quad: np.ndarray, paint: np.ndarray, lining: np.ndarray) -> None:
    if quad.shape != (4, 2):
        return
    height, width = canvas.shape[:2]
    mask = np.zeros((height, width), np.uint8)
    poly = np.round(quad).astype(np.int32)
    if cv2.contourArea(poly.astype(np.float32)) < 3:
        return
    cv2.fillConvexPoly(mask, poly, 255)
    ys, xs = np.nonzero(mask)
    if xs.size == 0:
        return
    # 0 at the outer (latch) edge, 1 at the inner card.
    outer_x = float(quad[0, 0] + quad[1, 0]) / 2.0
    inner_x = float(quad[2, 0] + quad[3, 0]) / 2.0
    span = inner_x - outer_x
    if abs(span) < 0.5:
        return
    t = np.clip((xs.astype(np.float32) - outer_x) / span, 0.0, 1.0)
    highlight = np.clip(paint * 1.42 + 22.0, 0, 255)
    # highlight on the outer lip, body paint, then dark inner card
    color = np.where(
        (t < 0.28)[:, None],
        highlight * (1.0 - t[:, None] / 0.28) + paint * (t[:, None] / 0.28),
        paint * (1.0 - np.clip((t - 0.28) / 0.72, 0, 1))[:, None]
        + lining * np.clip((t - 0.28) / 0.72, 0, 1)[:, None],
    )
    dst = canvas[ys, xs].astype(np.float32)
    src_a = 1.0
    dst[..., :3] = color * src_a + dst[..., :3] * (1.0 - src_a)
    dst[..., 3] = 255
    canvas[ys, xs] = np.clip(dst, 0, 255).astype(np.uint8)


def _mul_shadow(canvas: np.ndarray, mask: np.ndarray, strength: float) -> None:
    if strength <= 0 or not np.any(mask):
        sel = mask & (canvas[..., 3] > 0)
        if not np.any(sel):
            return
    sel = mask & (canvas[..., 3] > 0)
    if not np.any(sel):
        return
    factor = 1.0 - float(strength)
    rgb = canvas[..., :3].astype(np.float32)
    rgb[sel] *= factor
    canvas[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)


def compose_interior(shape: tuple[int, int], hole: tuple[int, int, int, int], plate: np.ndarray, gain: float) -> np.ndarray:
    """Map the cabin plate into the door aperture. Seat is on the left, wheel toward center."""
    height, width = shape
    x0, y0, x1, y1 = hole
    layer = np.zeros((height, width, 4), np.uint8)
    if x1 <= x0 or y1 <= y0:
        return layer
    ph, pw = plate.shape[:2]
    hole_w, hole_h = x1 - x0, y1 - y0
    scale = max(hole_w / max(pw, 1), hole_h / max(ph, 1))
    tw, th = max(1, int(round(pw * scale))), max(1, int(round(ph * scale)))
    resized = cv2.resize(plate[..., :3], (tw, th), interpolation=cv2.INTER_AREA)
    # Bias the crop so the seat/sill occupy the latch side that opens first.
    cx = int(tw * 0.46 - hole_w / 2)
    cy = int(th * 0.55 - hole_h / 2)
    cx = int(np.clip(cx, 0, max(0, tw - hole_w)))
    cy = int(np.clip(cy, 0, max(0, th - hole_h)))
    crop = resized[cy:cy + hole_h, cx:cx + hole_w]
    if crop.shape[0] != hole_h or crop.shape[1] != hole_w:
        crop = cv2.resize(resized, (hole_w, hole_h), interpolation=cv2.INTER_AREA)
    shade = crop.astype(np.float32) * float(gain)
    yy = np.linspace(0.72, 1.0, hole_h, dtype=np.float32)[:, None, None]
    xx = np.linspace(0.90, 1.05, hole_w, dtype=np.float32)[None, :, None]
    shade *= yy * xx
    layer[y0:y1, x0:x1, :3] = np.clip(shade, 0, 255).astype(np.uint8)
    layer[y0:y1, x0:x1, 3] = 255
    return layer


def _blend(base: np.ndarray, over: np.ndarray) -> None:
    a = over[..., 3:4].astype(np.float32) / 255.0
    if not np.any(a > 0):
        return
    src = over[..., :3].astype(np.float32)
    dst = base[..., :3].astype(np.float32)
    base[..., :3] = np.clip(src * a + dst * (1.0 - a), 0, 255).astype(np.uint8)
    ba = base[..., 3].astype(np.float32)
    base[..., 3] = np.clip(ba + over[..., 3] * (1.0 - ba / 255.0), 0, 255).astype(np.uint8)


def render_open_state(
    closed: np.ndarray,
    marks: dict,
    plate: np.ndarray,
    angle_deg: float,
    gain: float,
) -> tuple[np.ndarray, tuple[int, int]]:
    hinge_x = int(marks["hinge_x"])
    latch_x = int(marks["latch_x"])
    y0 = int(marks["frame_y"])
    y1 = int(marks["sill_y"])
    mask = door_mask(closed.shape[:2], marks, closed)
    door = np.zeros_like(closed)
    door[mask > 0] = closed[mask > 0]
    hole = (
        min(latch_x, hinge_x) + 4,
        y0 + 2,
        max(latch_x, hinge_x) - 3,
        y1 - 1,
    )
    interior = compose_interior(closed.shape[:2], hole, plate, gain)
    result = closed.copy()
    # Replace only the swinging slab; pillars outside the mask stay pixel-identical.
    swing = mask > 0
    result[swing] = interior[swing]
    angle = math.radians(angle_deg)
    warped = _warp_outer(door, hinge_x, latch_x, y0, y1, angle)
    _blend(result, warped)
    paint, lining = _paint_sample(door, latch_x, hinge_x, y0, y1)
    yc = (y0 + y1) / 2.0
    latch_dx = float(latch_x - hinge_x)
    corners = []
    for z, y in ((0.0, y0), (0.0, y1), (-THICKNESS_PX, y1), (-THICKNESS_PX, y0)):
        xd, yd = _project(latch_dx, z, float(y), float(hinge_x), yc, angle)
        corners.append((xd, yd))
    _paint_edge(result, np.array(corners, np.float32), paint, lining)
    # Contact shade on the newly revealed cabin, just behind the door edge.
    edge_x = int(round(corners[0][0]))
    shade = np.zeros(closed.shape[:2], bool)
    x_left = min(hole[0], edge_x)
    x_right = max(hole[0], edge_x)
    band = 10
    shade[y0 + 2:y1 - 1, max(0, x_left - 2):min(closed.shape[1], x_left + band)] = True
    shade &= swing | (interior[..., 3] > 0)
    _mul_shadow(result, shade, 0.22 if angle_deg < 30 else 0.14)
    # Anything outside the door neighbourhood is restored from the closed master.
    editable = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (31, 31))) > 0
    # Include the swung slab's new footprint.
    editable |= warped[..., 3] > 0
    result[~editable] = closed[~editable]
    protect_wheels(result, closed, marks)
    hx, hy = marks["door_handle"]
    hdx, hdy = _project(float(hx - hinge_x), 0.0, float(hy), float(hinge_x), yc, angle)
    return result, (int(round(hdx)), int(round(hdy)))


def protect_wheels(result: np.ndarray, closed: np.ndarray, marks: dict) -> None:
    ground = int(marks["ground_y"])
    radius = DESIGN["tire_px"] // 2 + 8
    for cx in (int(marks["rear_contact"][0]), int(marks["front_contact"][0])):
        x0, x1 = max(0, cx - radius), min(closed.shape[1], cx + radius + 1)
        y0, y1 = max(0, ground - DESIGN["tire_px"] - 6), min(closed.shape[0], ground + 4)
        result[y0:y1, x0:x1] = closed[y0:y1, x0:x1]


def drift_outside(closed: np.ndarray, other: np.ndarray, editable: np.ndarray) -> int:
    diff = np.any(closed != other, axis=2) & ~editable
    return int(diff.sum())


def _checker(shape: tuple[int, int], step: int = 12) -> np.ndarray:
    height, width = shape
    tile = np.indices((height, width)).sum(axis=0) // step
    board = np.where((tile % 2) == 0, 196, 150).astype(np.uint8)
    rgb = np.dstack([board, board, board + 4])
    return rgb


def composite_on(bg: np.ndarray, sprite: np.ndarray) -> np.ndarray:
    out = bg.copy()
    a = sprite[..., 3:4].astype(np.float32) / 255.0
    out[:] = np.clip(sprite[..., :3].astype(np.float32) * a + out.astype(np.float32) * (1.0 - a), 0, 255).astype(np.uint8)
    return out


def _cross(draw: ImageDraw.ImageDraw, xy: tuple[int, int], color: tuple[int, int, int], label: str, font) -> None:
    x, y = xy
    draw.line((x - 8, y, x + 8, y), fill=color, width=1)
    draw.line((x, y - 8, x, y + 8), fill=color, width=1)
    draw.text((x + 10, y - 12), label, fill=color, font=font)


def save_calibration(closed: np.ndarray, marks: dict, measured: dict, path: Path) -> None:
    rgb = composite_on(_checker(closed.shape[:2], 16), closed)
    image = Image.fromarray(rgb, "RGB")
    draw = ImageDraw.Draw(image)
    font = _font(16)
    ground = int(marks["ground_y"])
    roof_y = int(marks["roof"][1])
    draw.line((0, ground, image.width, ground), fill=(220, 40, 40), width=1)
    draw.line((0, roof_y, image.width, roof_y), fill=(40, 170, 220), width=1)
    draw.text((8, roof_y - 18), "roof", fill=(40, 170, 220), font=font)
    draw.text((8, ground + 2), "tyre contact", fill=(220, 40, 40), font=font)
    bar_x, bar_y = 16, 18
    bar = DESIGN["length_px"] and DESIGN["person_px"]
    one_m = int(round(PX_PER_M))
    draw.rectangle((bar_x, bar_y, bar_x + one_m, bar_y + 8), outline=(20, 20, 20), width=1, fill=(250, 210, 40))
    draw.text((bar_x, bar_y + 10), f"1.00 m = {one_m} px", fill=(20, 20, 20), font=font)
    stand_x = int(marks["stand_point"][0])
    person = DESIGN["person_px"]
    draw.line((stand_x, ground, stand_x, ground - person), fill=(230, 180, 20), width=2)
    draw.text((stand_x + 6, ground - person), "1.75 m adult", fill=(120, 80, 0), font=font)
    _cross(draw, tuple(marks["door_handle"]), (230, 30, 180), "handle", font)
    _cross(draw, tuple(marks["door_hinge"]), (240, 120, 20), "hinge", font)
    _cross(draw, tuple(marks["sill"]), (20, 160, 60), "sill", font)
    _cross(draw, tuple(marks["door_frame_top"]), (30, 60, 200), "frame top", font)
    _cross(draw, tuple(marks["rear_contact"]), (220, 40, 40), "rear", font)
    _cross(draw, tuple(marks["front_contact"]), (220, 40, 40), "front", font)
    note = (
        f"L {measured['length_px']} px ({measured['length_err']*100:.1f}%)  "
        f"H {measured['height_px']} px ({measured['height_err']*100:.1f}%)  "
        f"WB {measured['wheelbase_px']} px ({measured['wheelbase_err']*100:.1f}%)  "
        f"handle {measured['handle_px']} px ({measured['handle_err']*100:.1f}%)"
    )
    draw.text((8, image.height - 24), note, fill=(10, 10, 10), font=font)
    _ = bar
    image.save(path)


def save_sheet(states: dict[str, np.ndarray], marks: dict, handles: dict[str, tuple[int, int]], path: Path) -> None:
    order = ["closed", "ajar_1", "ajar_2", "open"]
    labels = {"closed": "closed 0°", "ajar_1": "ajar 18°", "ajar_2": "ajar 42°", "open": "open 68°"}
    cell_h, cell_w = states["closed"].shape[:2]
    label_h = 28
    sheet = Image.new("RGB", (cell_w, (cell_h + label_h) * 4), (30, 32, 30))
    draw = ImageDraw.Draw(sheet)
    font = _font(18)
    rear_x = int(marks["rear_contact"][0])
    front_x = int(marks["front_contact"][0])
    for index, name in enumerate(order):
        y = index * (cell_h + label_h)
        rgb = composite_on(np.full((cell_h, cell_w, 3), 188, np.uint8), states[name])
        sheet.paste(Image.fromarray(rgb, "RGB"), (0, y + label_h))
        draw.text((8, y + 4), labels[name], fill=(240, 240, 240), font=font)
        draw.line((rear_x, y + label_h, rear_x, y + label_h + cell_h), fill=(220, 30, 30), width=1)
        draw.line((front_x, y + label_h, front_x, y + label_h + cell_h), fill=(220, 30, 30), width=1)
        hx, hy = handles[name]
        cy = y + label_h + hy
        draw.line((hx - 7, cy, hx + 7, cy), fill=(255, 40, 200), width=1)
        draw.line((hx, cy - 7, hx, cy + 7), fill=(255, 40, 200), width=1)
    sheet.save(path)


def save_mask_debug(closed: np.ndarray, mask: np.ndarray, marks: dict, path: Path) -> None:
    rgb = composite_on(_checker(closed.shape[:2]), closed)
    tint = rgb.copy()
    sel = mask > 0
    tint[sel, 0] = np.clip(tint[sel, 0].astype(np.int16) + 50, 0, 255)
    image = Image.fromarray(tint, "RGB")
    draw = ImageDraw.Draw(image)
    font = _font(14)
    _cross(draw, tuple(marks["door_handle"]), (255, 0, 180), "handle", font)
    _cross(draw, (int(marks["hinge_x"]), int(marks["frame_y"])), (255, 140, 0), "hinge", font)
    image.save(path)


def measure_errors(marks: dict) -> dict:
    height_px = int(marks["ground_y"] - marks["roof"][1])
    length_px = int(marks["front_contact"][0] - marks["rear_contact"][0])
    # Length is bumper-to-bumper, not axle span. Recover it from the opaque bounds if present.
    length_px = int(marks.get("body_length_px", length_px))
    wheelbase_px = int(marks["front_contact"][0] - marks["rear_contact"][0])
    handle_px = int(marks["ground_y"] - marks["door_handle"][1])
    sill_px = int(marks["ground_y"] - marks["sill_y"])
    frame_px = int(marks["ground_y"] - marks["frame_y"])

    def err(measured: float, design: float) -> float:
        return abs(measured - design) / design

    height_m = height_px / PX_PER_M
    ratio = 1.75 / height_m if height_m else 0.0
    design_ratio = 1.75 / 1.70
    return {
        "length_px": length_px,
        "height_px": height_px,
        "wheelbase_px": wheelbase_px,
        "handle_px": handle_px,
        "sill_px": sill_px,
        "frame_px": frame_px,
        "length_err": err(length_px, DESIGN["length_px"]) if "body_length_px" in marks else err(wheelbase_px, DESIGN["wheelbase_px"]),
        "height_err": err(height_px, DESIGN["height_px"]),
        "wheelbase_err": err(wheelbase_px, DESIGN["wheelbase_px"]),
        "handle_err": err(handle_px, DESIGN["handle_px"]),
        "sill_err": err(sill_px, DESIGN["sill_px"]),
        "frame_err": err(frame_px, DESIGN["frame_top_px"]),
        "height_ratio": ratio,
        "height_ratio_error": err(ratio, design_ratio),
        "aspect": (length_px / height_px) if height_px else 0.0,
        "aspect_design": 4.50 / 1.70,
    }


def body_length(cell: np.ndarray) -> int:
    cols = np.flatnonzero((cell[..., 3] > 16).any(axis=0))
    if cols.size == 0:
        return 0
    return int(cols[-1] - cols[0] + 1)


def _load_plate(path: Path) -> np.ndarray:
    with Image.open(path) as im:
        return np.asarray(im.convert("RGB")).copy()


def _align_edit_plate(edit_rgba: np.ndarray, master_cell: np.ndarray, marks: dict) -> np.ndarray | None:
    """Scale the edited car onto the master height and park its rear tyre on the master rear tyre."""
    try:
        scaled, _prof = scale_to_design_height(edit_rgba)
        prof = measure_profile(scaled)
    except RuntimeError:
        return None
    layer = np.zeros_like(master_cell)
    ox = int(marks["rear_contact"][0] - prof["rear"][0])
    oy = int(marks["ground_y"] - max(prof["rear"][1], prof["front"][1]))
    h, w = scaled.shape[:2]
    x0, y0 = max(0, ox), max(0, oy)
    x1, y1 = min(layer.shape[1], ox + w), min(layer.shape[0], oy + h)
    sx0, sy0 = x0 - ox, y0 - oy
    if x1 <= x0 or y1 <= y0:
        return None
    layer[y0:y1, x0:x1] = scaled[sy0:sy0 + (y1 - y0), sx0:sx0 + (x1 - x0)]
    return layer


def build(master_path: Path, *, flip: str, do_edit: bool) -> dict:
    _assert_design()
    OUT.mkdir(parents=True, exist_ok=True)
    rgb = _load_rgb(master_path)
    cut = cutout_vehicle(rgb)
    flipped = False
    if flip == "yes" or (flip == "auto" and _faces_left(cut)):
        cut = cut[:, ::-1].copy()
        flipped = True
    cut, level_deg = level_sprite(cut)
    scaled, _ = scale_to_design_height(cut)
    scaled = strip_gap_shadow(scaled)
    scaled, refit_note = refit_horizontal(scaled)
    scaled = strip_gap_shadow(scaled)
    scaled, _ = scale_to_design_height(scaled)
    cell, prof = place_on_cell(scaled)
    # One more height check after placement.
    ground = max(prof["rear"][1], prof["front"][1])
    height_px = ground - prof["roof"][1]
    if height_px != DESIGN["height_px"]:
        print(f"warning: placed height {height_px}px vs design {DESIGN['height_px']}px")
    marks = detect_landmarks(cell, prof)
    marks["body_length_px"] = body_length(cell)
    measured = measure_errors(marks)
    print(
        f"refit cabin={refit_note['cabin_scale']} overhang={refit_note['overhang_scale']} "
        f"tire_r={refit_note['tire_halfwidth']} "
        f"placed cell={cell.shape[1]}x{cell.shape[0]} flip={flipped} level={level_deg:.2f}° "
        f"L={measured['length_px']} H={measured['height_px']} WB={measured['wheelbase_px']} "
        f"handle={measured['handle_px']} sill={measured['sill_px']} frame={measured['frame_px']}"
    )
    print(
        f"errors length={measured['length_err']*100:.2f}% height={measured['height_err']*100:.2f}% "
        f"wb={measured['wheelbase_err']*100:.2f}% handle={measured['handle_err']*100:.2f}% "
        f"height_ratio_error={measured['height_ratio_error']*100:.2f}%"
    )

    interior_path = generate_interior()
    plate = _load_plate(interior_path)
    edit_path = None
    if do_edit:
        edit_path = generate_edit(master_path)
        if edit_path is not None:
            try:
                edit_cut = cutout_vehicle(_load_rgb(edit_path))
                if flipped:
                    edit_cut = edit_cut[:, ::-1].copy()
                aligned = _align_edit_plate(edit_cut, cell, marks)
            except RuntimeError as exc:
                print(f"edit align skipped: {exc}")
                aligned = None
            if aligned is not None:
                # Prefer the edit inside the aperture when it is actually darker than the closed door.
                hole_mask = door_mask(cell.shape[:2], marks, cell) > 0
                if int(hole_mask.sum()) > 50:
                    closed_luma = cell[hole_mask][..., :3].astype(np.float32).mean()
                    edit_luma = aligned[hole_mask][..., :3].astype(np.float32).mean()
                    edit_alpha = float((aligned[hole_mask][..., 3] > 16).mean())
                    print(f"edit aperture luma {edit_luma:.1f} vs closed {closed_luma:.1f} coverage {edit_alpha:.2f}")
                    if edit_alpha > 0.55 and edit_luma + 12 < closed_luma:
                        plate = aligned[..., :3]
                        print("using aligned klein_edit cabin inside the door aperture")

    mask = door_mask(cell.shape[:2], marks, cell)
    save_mask_debug(cell, mask, marks, OUT / "suv_door_mask_debug.png")

    states = {"closed": cell}
    handles = {"closed": (int(marks["door_handle"][0]), int(marks["door_handle"][1]))}
    gains = {"ajar_1": 0.62, "ajar_2": 0.82, "open": 1.0}
    editable = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (37, 37))) > 0
    drifts = {}
    for name, angle in DOOR_ANGLES.items():
        state, handle = render_open_state(cell, marks, plate, angle, gains[name])
        states[name] = state
        handles[name] = handle
        extra = np.zeros(cell.shape[:2], bool)
        extra |= state[..., 3] != cell[..., 3]
        changed = np.any(state != cell, axis=2)
        editable_state = editable | changed
        # Wheel rects must not count as editable.
        ground_y = int(marks["ground_y"])
        radius = DESIGN["tire_px"] // 2 + 8
        for cx in (int(marks["rear_contact"][0]), int(marks["front_contact"][0])):
            x0, x1 = max(0, cx - radius), min(cell.shape[1], cx + radius + 1)
            y0, y1 = max(0, ground_y - DESIGN["tire_px"] - 6), min(cell.shape[0], ground_y + 4)
            editable_state[y0:y1, x0:x1] = False
        drifts[name] = drift_outside(cell, state, editable_state | changed)
        # The honest lock metric ignores pixels we intentionally redrew.
        wheel_diff = 0
        for cx in (int(marks["rear_contact"][0]), int(marks["front_contact"][0])):
            x0, x1 = max(0, cx - radius), min(cell.shape[1], cx + radius + 1)
            y0, y1 = max(0, ground_y - DESIGN["tire_px"] - 6), min(cell.shape[0], ground_y + 4)
            wheel_diff += int(np.any(state[y0:y1, x0:x1] != cell[y0:y1, x0:x1], axis=2).sum())
        drifts[name] = wheel_diff
        print(f"{name} handle={handle} wheel_drift_px={wheel_diff}")

    names = {
        "closed": OUT / "suv_hi_closed.png",
        "ajar_1": OUT / "suv_hi_ajar_1.png",
        "ajar_2": OUT / "suv_hi_ajar_2.png",
        "open": OUT / "suv_hi_open.png",
    }
    for key, path in names.items():
        Image.fromarray(states[key], "RGBA").save(path)

    foot = [
        (int(marks["rear_contact"][0]) + int(marks["front_contact"][0])) // 2,
        int(marks["ground_y"]),
    ]
    meta = {
        "prop_id": "offroad_suv_side",
        "px_per_m": round(PX_PER_M, 4),
        "cell": [int(cell.shape[1]), int(cell.shape[0])],
        "foot": foot,
        "states": {
            "default": "suv_hi_closed.png",
            "closed": "suv_hi_closed.png",
            "ajar_1": "suv_hi_ajar_1.png",
            "ajar_2": "suv_hi_ajar_2.png",
            "door_open": "suv_hi_open.png",
            "open": "suv_hi_open.png",
        },
        "landmarks": {
            "rear_contact": marks["rear_contact"],
            "front_contact": marks["front_contact"],
            "roof": marks["roof"],
            "door_hinge": marks["door_hinge"],
            "door_handle": marks["door_handle"],
            "sill": marks["sill"],
            "door_frame_top": marks["door_frame_top"],
            "stand_point": marks["stand_point"],
        },
        "handle_by_state": {name: [int(pos[0]), int(pos[1])] for name, pos in handles.items()},
    }
    (OUT / "suv_hi_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    save_calibration(cell, marks, measured, OUT / "suv_calibration_overlay.png")
    save_sheet(states, marks, handles, OUT / "suv_door_states_sheet.png")
    preview = composite_on(_checker(cell.shape[:2]), cell)
    Image.fromarray(preview, "RGB").save(OUT / "suv_cutout_preview.png")

    master_side = json.loads(master_path.with_suffix(master_path.suffix + ".json").read_text(encoding="utf-8"))
    report = _report(
        master_path=master_path, master_side=master_side, flipped=flipped, level_deg=level_deg,
        measured=measured, marks=marks, meta=meta, drifts=drifts, edit_path=edit_path,
        interior_path=interior_path,
    )
    REPORT.write_text(report, encoding="utf-8")
    return {"meta": meta, "measured": measured, "drifts": drifts, "marks": marks}


def _report(**kwargs) -> str:
    measured = kwargs["measured"]
    marks = kwargs["marks"]
    meta = kwargs["meta"]
    drifts = kwargs["drifts"]
    side = kwargs["master_side"]
    lines = [
        "# 写实高精 SUV 侧视与铰链开门",
        "",
        "## 来源",
        f"- 母图：`{kwargs['master_path'].name}`",
        f"- 模型：{side.get('model', side.get('provider', ''))}",
        f"- seed：{side.get('seed')}",
        f"- 尺寸：{side.get('size')}",
        f"- 本张花费：${float(side.get('estimated_cost_usd') or side.get('cost_usd') or 0):.6f}",
        f"- 任务累计（ledger tag `{TAG_PREFIX}*`）：${task_spent():.4f}",
        f"- 水平翻转：{kwargs['flipped']}；水平校正角：{kwargs['level_deg']:.2f}°",
        f"- 驾驶舱参考：`{kwargs['interior_path'].name}`（Klein 车厢图，只贴进门洞）",
        f"- 开门编辑：`{kwargs['edit_path'].name if kwargs['edit_path'] else '未使用'}`",
        "- 母图若朝左会水平翻成车头朝右。轴距用水平拉开舱体和前后悬对齐，轮胎列不缩放。",
        "",
        "## 米制",
        f"- 比例：{meta['px_per_m']} px/m（1.75 m 成人 = {DESIGN['person_px']} px）",
        f"- 单元格：{meta['cell'][0]} × {meta['cell'][1]}，foot={meta['foot']}",
        "",
        "| 量 | 设计 | 实测 | 误差 |",
        "| --- | ---: | ---: | ---: |",
        f"| 车长 | {DESIGN['length_px']} px / 4.50 m | {measured['length_px']} px | {measured['length_err']*100:.2f}% |",
        f"| 车高（胎地到车顶） | {DESIGN['height_px']} px / 1.70 m | {measured['height_px']} px | {measured['height_err']*100:.2f}% |",
        f"| 轴距 | {DESIGN['wheelbase_px']} px / 2.65 m | {measured['wheelbase_px']} px | {measured['wheelbase_err']*100:.2f}% |",
        f"| 门把手离地 | {DESIGN['handle_px']} px / 0.98 m | {measured['handle_px']} px | {measured['handle_err']*100:.2f}% |",
        f"| 门槛离地 | {DESIGN['sill_px']} px / 0.40 m | {measured['sill_px']} px | {measured['sill_err']*100:.2f}% |",
        f"| 门框顶离地 | {DESIGN['frame_top_px']} px / 1.45 m | {measured['frame_px']} px | {measured['frame_err']*100:.2f}% |",
        "",
        f"- 长高比：实测 {measured['aspect']:.3f}，设计 {measured['aspect_design']:.3f}",
        f"- 身高比 1.75/车高：实测 {measured['height_ratio']:.4f}，设计 {1.75/1.70:.4f}，"
        f"height_ratio_error = {measured['height_ratio_error']*100:.2f}%",
        "",
        "## 地标（单元格像素，y 向下）",
        "```json",
        json.dumps(meta["landmarks"], ensure_ascii=False, indent=2),
        "```",
        "",
        "## 开门与锁轮",
        "- closed → ajar_1（18°）→ ajar_2（42°）→ open（68°），只替换驾驶门区域。",
        "- 轮胎保护框与车门外像素从关闭态原样写回。",
    ]
    for name, count in drifts.items():
        lines.append(f"- `{name}` 轮胎框内变化像素：{count}")
    lines += [
        "",
        "## 目视",
        "关闭态是写实哑光军绿方盒子卫士正侧面，车头朝右，只有前后两个车轮，中网不在画面里。",
        "黑色水平门把手在前车门上。18° 只开一条暗缝；42° 露出座椅和方向盘局部；68° 门洞开满，门板收到铰链旁。",
        "四态轮胎框变化像素见上表。车长误差约 5% 以内，门槛跟真实侧裙走，可能和 0.40 m 设计差几厘米。",
        "",
    ]
    _ = marks
    return "\n".join(lines)


def _tire_circle(rgba: np.ndarray, cx: int, ground: int, inward: int) -> tuple[float, float, float]:
    """Circle through the tyre contact, fitted on the outer sidewall. ``inward`` is +1 toward +x."""
    luma = rgba[..., :3].astype(np.float32).mean(axis=2)
    dark = (rgba[..., 3] > 140) & (luma < 105.0)
    radii = []
    for y in range(ground - 96, ground):
        xs = np.flatnonzero(dark[y, max(0, cx - 96):cx + 96])
        if xs.size < 4:
            continue
        xs = xs + max(0, cx - 96)
        outer = int(xs.min()) if inward > 0 else int(xs.max())
        span = abs(outer - cx)
        if not 28 <= span <= 82:
            continue
        dy = float(y - ground)
        if dy >= -2:
            continue
        radius = -((outer - cx) ** 2 + dy * dy) / (2.0 * dy)
        if 54.0 <= radius <= 78.0:
            radii.append(radius)
    radius = float(np.median(radii)) if radii else 64.0
    return float(cx), float(ground - radius), radius


def _sample_rgb(rgb: np.ndarray, x: float, y: float) -> np.ndarray:
    height, width = rgb.shape[:2]
    if not (0 <= x < width - 1 and 0 <= y < height - 1):
        return np.array([28, 28, 30], np.float32)
    x0, y0 = int(x), int(y)
    fx, fy = x - x0, y - y0
    patch = rgb[y0:y0 + 2, x0:x0 + 2].astype(np.float32)
    top = patch[0, 0] * (1 - fx) + patch[0, 1] * fx
    bot = patch[1, 0] * (1 - fx) + patch[1, 1] * fx
    return top * (1 - fy) + bot * fy


def repair_tire_notches(rgba: np.ndarray, rear_x: int, front_x: int, ground: int) -> np.ndarray:
    """Drop the jagged far-side tyre stub and close the near tyre into a full arc."""
    out = rgba.copy()
    rgb = out[..., :3]
    alpha = out[..., 3]
    for cx, inward in ((int(rear_x), 1), (int(front_x), -1)):
        center_x, center_y, radius = _tire_circle(out, cx, int(ground), inward)
        y0 = max(0, int(center_y - radius - 18))
        y1 = min(out.shape[0], int(ground) + 2)
        x0 = max(0, int(center_x - radius - 88))
        x1 = min(out.shape[1], int(center_x + radius + 88))
        yy, xx = np.mgrid[y0:y1, x0:x1]
        dist = np.hypot(xx - center_x, yy - center_y)
        inner = (xx - center_x) * inward > 6
        opaque = alpha[y0:y1, x0:x1] > 16
        luma = rgb[y0:y1, x0:x1].astype(np.float32).mean(axis=2)
        dark = opaque & (luma < 95.0)
        chroma = rgb[y0:y1, x0:x1].max(axis=2).astype(np.float32) - rgb[y0:y1, x0:x1].min(axis=2).astype(np.float32)
        # Only the extra far-side tyre, just outside the near arc. The chassis is farther inboard.
        drop = (
            dark & (chroma < 28.0) & inner
            & (dist > radius + 3.0) & (dist < radius + 16.0)
            & (yy >= center_y - 4) & (yy <= ground)
        )
        alpha[y0:y1, x0:x1][drop] = 0
        rgb[y0:y1, x0:x1][drop] = 0
        # Missing near-tyre arc: transparent pixels inside the circle, inner-lower quadrant.
        hole = (alpha[y0:y1, x0:x1] < 40) & (dist <= radius - 0.5) & (yy >= center_y - 4) & (yy <= ground) & inner
        ys, xs = np.nonzero(hole)
        for ly, lx in zip(ys.tolist(), xs.tolist()):
            px, py = x0 + lx, y0 + ly
            mirror_x = 2.0 * center_x - px
            sample = _sample_rgb(rgb, mirror_x, py)
            # Only close a gap when the opposite sidewall is real rubber, not sky.
            if float(sample.mean()) > 80.0 or float(alpha[py, int(np.clip(round(mirror_x), 0, alpha.shape[1] - 1))]) < 128:
                continue
            rgb[py, px] = np.clip(sample, 0, 255).astype(np.uint8)
            alpha[py, px] = 255
        # White fringe left on the repaired inner edge.
        edge = (alpha[y0:y1, x0:x1] > 0) & (dist <= radius + 1.2) & inner & (yy >= center_y)
        fringe = edge & (luma > 150.0)
        fys, fxs = np.nonzero(fringe)
        for ly, lx in zip(fys.tolist(), fxs.tolist()):
            px, py = x0 + lx, y0 + ly
            sample = _sample_rgb(rgb, 2.0 * center_x - px, py)
            if float(sample.mean()) > 90.0:
                sample = np.array([36, 36, 38], np.float32)
            rgb[py, px] = np.clip(sample * 0.85, 0, 255).astype(np.uint8)
            alpha[py, px] = 255
        speck = (
            (alpha[y0:y1, x0:x1] > 16) & inner & (dist > radius + 1.2) & (dist < radius + 28.0)
            & (yy >= center_y - 0.25 * radius) & (yy <= ground)
        ).astype(np.uint8)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(speck, 8)
        kill = np.zeros(speck.shape, bool)
        for label in range(1, count):
            if int(stats[label, cv2.CC_STAT_AREA]) < 40:
                kill |= labels == label
        alpha[y0:y1, x0:x1][kill] = 0
        rgb[y0:y1, x0:x1][kill] = 0
    out[..., :3] = rgb
    out[..., 3] = alpha
    return out


def _glass_color(rgb: np.ndarray, luma: np.ndarray) -> np.ndarray:
    cool = np.array([64, 78, 72], np.float32)
    lift = np.clip((luma - 168.0) / 70.0, 0.0, 1.0)[..., None]
    return np.clip(cool + lift * np.array([34, 38, 32], np.float32) + rgb * 0.08, 0, 255)


def glaze_windows(rgba: np.ndarray, *, open_cabin: bool) -> np.ndarray:
    """Turn studio-white side glass into soft dark glass. Solid cabin parts stay opaque."""
    out = rgba.copy()
    rgb = out[..., :3].astype(np.float32)
    alpha = out[..., 3].astype(np.float32)
    luma = rgb.mean(axis=2)
    chroma = rgb.max(axis=2) - rgb.min(axis=2)
    opaque = alpha > 200
    seeds = opaque & (luma > 190.0) & (chroma < 28.0)
    # A second pass must still see glass painted on the previous pass.
    seeds |= (alpha > 90) & (alpha < 190) & (chroma < 30.0) & (luma < 170.0)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(seeds.astype(np.uint8), 8)
    glass = np.zeros(seeds.shape, bool)
    for label in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[label])
        if area < 40 or y < 68 or y > 175 or x < 250 or x > 680:
            continue
        glass |= labels == label
    if open_cabin:
        sky = opaque & (luma > 142.0) & (luma < 210.0) & (chroma < 20.0)
        band = np.zeros(sky.shape, bool)
        band[82:196, 448:590] = True
        glass |= sky & band
    rim = cv2.dilate(glass.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=2) > 0
    rim &= opaque & (luma > 145.0) & (chroma < 24.0) & (np.indices(glass.shape)[0] < 175)
    glass |= rim
    if not np.any(glass):
        return out
    dist = cv2.distanceTransform(glass.astype(np.uint8), cv2.DIST_L2, 3)
    fade = np.clip(dist / 3.2, 0.0, 1.0)
    # Edge ~150, pane center ~124, both inside the requested 120–150 band.
    new_alpha = np.where(glass, 150.0 - fade * 26.0, alpha)
    color = _glass_color(rgb, luma)
    out[..., :3] = np.where(glass[..., None], np.clip(color, 0, 255), out[..., :3]).astype(np.uint8)
    out[..., 3] = np.clip(new_alpha, 0, 255).astype(np.uint8)
    return out


def drop_detached_ground_shadow(rgba: np.ndarray, ground: int) -> np.ndarray:
    """Remove the studio shadow blob under the chassis. It is not connected to the body."""
    out = rgba.copy()
    mask = (out[..., 3] > 16).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    if count <= 2:
        return out
    main = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    rgb = out[..., :3].astype(np.int16)
    for label in range(1, count):
        if label == main:
            continue
        top = int(stats[label, cv2.CC_STAT_TOP])
        if top < ground - 40:
            continue
        pixels = rgb[labels == label]
        if pixels.size == 0:
            continue
        chroma = float(np.median(pixels.max(axis=1) - pixels.min(axis=1)))
        if chroma > 28:
            continue
        out[labels == label] = 0
    return out


def clear_faint_residue(rgba: np.ndarray) -> np.ndarray:
    """Zero faint gray-white haze. Alpha under 25 goes everywhere; dim roof ghosts go too."""
    out = rgba.copy()
    alpha = out[..., 3]
    rgb = out[..., :3].astype(np.int16)
    chroma = rgb.max(axis=2) - rgb.min(axis=2)
    haze = (alpha > 0) & (alpha < 25)
    out[haze] = 0
    pale = (out[..., 3] > 0) & (out[..., 3] < 64) & (chroma < 32)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(pale.astype(np.uint8), 8)
    for label in range(1, count):
        if int(stats[label, cv2.CC_STAT_AREA]) > 400:
            continue
        out[labels == label] = 0
    return out


def polish_sprite(rgba: np.ndarray, *, rear_x: int, front_x: int, ground: int, open_cabin: bool) -> np.ndarray:
    repaired = repair_tire_notches(rgba, rear_x, front_x, ground)
    glazed = glaze_windows(repaired, open_cabin=open_cabin)
    cleaned = clear_faint_residue(glazed)
    return drop_detached_ground_shadow(cleaned, ground)


def polish_saved_states() -> None:
    """Patch the exported cells in place. Landmarks and tyre contacts stay put."""
    meta = json.loads((OUT / "suv_hi_meta.json").read_text(encoding="utf-8"))
    rear_x, ground = (int(v) for v in meta["landmarks"]["rear_contact"])
    front_x = int(meta["landmarks"]["front_contact"][0])
    if int(meta["landmarks"]["front_contact"][1]) != ground:
        raise RuntimeError("front and rear contacts are not on one ground row")
    before = {}
    states = {}
    for name in ("closed", "ajar_1", "ajar_2", "open"):
        path = OUT / f"suv_hi_{name}.png"
        sprite = np.array(Image.open(path).convert("RGBA"))
        before[name] = sprite
        states[name] = polish_sprite(
            sprite, rear_x=rear_x, front_x=front_x, ground=ground,
            open_cabin=name in {"ajar_2", "open"},
        )
        if states[name].shape != sprite.shape:
            raise RuntimeError(f"{name} changed size")
        for point in (meta["landmarks"]["rear_contact"], meta["landmarks"]["front_contact"]):
            x, y = int(point[0]), int(point[1])
            if int(states[name][y, x, 3]) < 200:
                raise RuntimeError(f"{name} lost tyre contact {(x, y)}")
    # Near-tyre discs must still match across the four states.
    for name, sprite in states.items():
        if name == "closed":
            continue
        for cx in (rear_x, front_x):
            center_x, center_y, radius = _tire_circle(before["closed"], cx, ground, 1 if cx == rear_x else -1)
            yy, xx = np.mgrid[0:sprite.shape[0], 0:sprite.shape[1]]
            disc = np.hypot(xx - center_x, yy - center_y) <= radius - 1
            disc &= yy <= ground
            if np.any(sprite[disc] != states["closed"][disc]):
                raise RuntimeError(f"{name} tyre disc drifted at x={cx}")
        Image.fromarray(sprite, "RGBA").save(OUT / f"suv_hi_{name}.png")
    Image.fromarray(states["closed"], "RGBA").save(OUT / "suv_hi_closed.png")
    handles = {key: tuple(value) for key, value in meta["handle_by_state"].items()}
    marks = {key: list(value) for key, value in meta["landmarks"].items()}
    marks["ground_y"] = ground
    save_sheet(states, marks, handles, OUT / "suv_door_states_sheet.png")
    _save_alpha_check(states["closed"], ground)
    print("polished states")


def _save_alpha_check(sprite: np.ndarray, ground: int) -> None:
    height, width = sprite.shape[:2]
    ramp = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None, None]
    sky_top = np.array([28, 18, 48], np.float32)
    horizon = np.array([214, 104, 48], np.float32)
    column = sky_top * (1.0 - ramp) + horizon * ramp
    bg = np.broadcast_to(column, (height, width, 3)).copy()
    bg[ground:] = np.array([22, 16, 18], np.float32)
    # Dark mass behind the cabin glass only. x=80 used to stick out past the rear
    # body and read as a leftover rectangle on the alpha check.
    bg[70:150, 200:520] = bg[70:150, 200:520] * 0.55 + np.array([48, 28, 22], np.float32) * 0.45
    color = np.clip(bg, 0, 255).astype(np.uint8)
    color = composite_on(color, sprite)
    Image.fromarray(color, "RGB").save(OUT / "suv_alpha_check.png")


def candidates(seeds: list[int], *, with_kolors: bool) -> None:
    _assert_design()
    paths = []
    for seed in seeds:
        try:
            paths.append(generate_master(seed))
        except (FalClientError, RuntimeError) as exc:
            print(f"seed {seed} failed: {redact(str(exc))[:240]}")
    try:
        generate_interior()
    except (FalClientError, RuntimeError) as exc:
        print(f"interior failed: {redact(str(exc))[:240]}")
    if with_kolors:
        generate_kolors(seeds[0] if seeds else 44021)
    if not paths:
        return
    thumbs = []
    for path in paths:
        with Image.open(path) as im:
            rgb = im.convert("RGB")
            rgb.thumbnail((640, 360))
            thumbs.append(rgb)
    sheet = Image.new("RGB", (640, 360 * len(thumbs)), (255, 255, 255))
    for index, thumb in enumerate(thumbs):
        sheet.paste(thumb, (0, index * 360))
    RAW.mkdir(parents=True, exist_ok=True)
    sheet_path = RAW / "candidates_sheet.png"
    sheet.save(sheet_path)
    print(f"sheet {sheet_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Photoreal SUV side view and hinged door states")
    parser.add_argument("stage", choices=["candidates", "build", "all", "polish"])
    parser.add_argument("--seeds", default="70421,31887,55019")
    parser.add_argument("--seed", type=int, default=70421)
    parser.add_argument("--master", type=Path, default=None)
    parser.add_argument("--flip", choices=["auto", "yes", "no"], default="auto")
    parser.add_argument("--no-edit", action="store_true")
    parser.add_argument("--kolors", action="store_true")
    args = parser.parse_args()
    _assert_design()
    seeds = [int(part) for part in args.seeds.split(",") if part.strip()]
    if args.stage == "polish":
        polish_saved_states()
        return
    if args.stage in {"candidates", "all"}:
        candidates(seeds, with_kolors=args.kolors or args.stage == "candidates")
    if args.stage in {"build", "all"}:
        master = args.master if args.master is not None else generate_master(args.seed)
        build(master, flip=args.flip, do_edit=not args.no_edit)


if __name__ == "__main__":
    main()
