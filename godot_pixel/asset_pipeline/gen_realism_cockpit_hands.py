#!/usr/bin/env python3
"""Phase 2A photoreal left-hand-drive SUV cockpit and a five-frame gripped wheel.

The cabin and the hands are FLUX.2 Klein photographs. Local code only keys the
chroma glass and the studio backdrop, punches the openings inside the rim, and
rotates that one locked master around the rim center. Forearms fade back to the
unrotated sleeves so the cuffs stay planted. Nothing here draws a hand, a rim,
or a gauge with shapes.
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps

PIPELINE = Path(__file__).resolve().parent
ROOT = PIPELINE.parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from providers.fal_client import FalClientError, klein_edit, klein_t2i, read_ledger, redact  # noqa: E402
from providers.siliconflow_client import SiliconFlowError, flux_or_kolors  # noqa: E402

PHASE = ROOT / "output" / "stage7" / "realism_pass" / "phase2" / "cockpit"
RAW = PHASE / "raw"
DEBUG = PHASE / "debug"
LIB = ROOT / "library" / "vehicles" / "offroad_suv"
ACTOR = ROOT / "output" / "stage7" / "realism_pass" / "casting" / "actor" / "raw" / "closeup_face.png"

TAG = "cockpit-hi"
TASK_BUDGET_USD = 0.30
CANVAS = (1280, 720)
HAND_SIZE = (1024, 1024)
FRAME_W_MIN = 580
FRAME_W_MAX = 640
ANGLES = (-12.0, -6.0, 0.0, 6.0, 12.0)

# Rim lock is wide enough to glue thumbs, webs, and knuckles to the leather.
# Unlocked pixels below the wrist fade to zero rotation at the bottom edge.
LOCK_INNER = 0.20
LOCK_OUTER = 0.48
HAND_REACH = 0.62
HAND_Y_END = 0.58
FADE_START = 0.34

COCKPIT_PROMPT = (
    "Photoreal cinematic photograph from the driver's seat of a left-hand-drive rugged "
    "boxy off-road SUV, Land Rover Defender proportions, seated eye height 1.22 meters, "
    "looking straight ahead through the windshield. Matte weathered olive-drab paint on "
    "the exterior A-pillars and on the thin hood lip. The cabin interior is matte black "
    "and dark charcoal worn plastic and metal, not brown, not beige, not wood, not tan. "
    "A thin dark headliner runs along the very top. Below it, a wide windshield fills the "
    "upper half of the 16:9 frame, with the glass bottom edge near the vertical middle so "
    "the view occupies more than the top 45 percent. Seen through the windshield, through "
    "the interior rearview mirror glass, and through both exterior side-mirror glasses is "
    "only a perfectly flat uniform chroma-key green screen, pure #00FF00, with no road, "
    "no sky, no scenery, and no reflection. The rearview mirror is a black rectangular "
    "housing at the top center. Black exterior mirror housings sit at the left edge and "
    "the right edge. All mirror frames and the A-pillars stay solid and opaque. The left "
    "A-pillar is thick and close to the camera. The dashboard spans the lower half. On the "
    "left half of the dashboard a sharp analog instrument cluster shows two round black "
    "gauge faces with white tick marks and thin needles, fully visible. A simple dark "
    "center stack with air vents sits to the right of that cluster. There is no steering "
    "wheel, no rim, no spokes, no hands, no gloves, and no person. Sharp real photograph, "
    "not a cartoon, not pixel art, not an illustration, no text, no logo, no watermark."
)

ERASE_WHEEL_PROMPT = (
    "Remove the steering wheel completely: rim, spokes, hub, and any hands. Rebuild the "
    "dark charcoal dashboard and the sharp analog instrument gauges that sit behind where "
    "the wheel was, with round black faces and white tick marks. Leave no blur, no hole, "
    "and no brown oval. Keep the flat pure #00FF00 green windshield and the flat #00FF00 "
    "mirror glass unchanged. Keep the A-pillars, mirror housings, headliner, and the "
    "center stack on the right. No person, no text."
)

HANDS_PROMPT = (
    "Photoreal close-up photograph on a 50mm lens of one adult man's two bare hands "
    "gripping a thick black leather off-road SUV steering wheel. The wheel is centered "
    "and large in the square frame. Left hand at nine o'clock, right hand at three "
    "o'clock, relaxed driving grip. Each thumb rests on the inner upper edge of the rim. "
    "The web between the thumb and index finger wraps the leather so the rim passes "
    "through that grip. The other four fingers of each hand curl behind the rim and stay "
    "hidden, not spread open and not a flat palm facing the camera. The backs of the "
    "hands show real knuckles, skin pores, creases, and short fingernails. Exactly one "
    "thumb and four fingers on each hand, no extra digit, no fused digit, no missing "
    "thumb. No gloves, no rings, no watch. A narrow band of bare wrist skin, then the "
    "cuff of a weathered matte olive-drab cotton field jacket, grayish military green "
    "with cloth weave and stitching, not brown, not black, not bright lime. The left "
    "forearm enters from the lower left and the right forearm enters from the lower "
    "right. The wheel has a thick padded black leather rim, three dark spokes, and a "
    "simple black center horn pad. Gaps between the spokes show the empty background. "
    "The background is a seamless flat pure white #FFFFFF studio sweep, no floor line, "
    "no gray gradient, no contact shadow, no green. Sharp real photograph, not a 3D "
    "render, not a cartoon, not an illustration, no text, no logo."
)

HANDS_EDIT_PROMPT = (
    "The first image is the steering wheel and hands. The second image is the same "
    "driver, for wardrobe only. Recolor only the jacket sleeves to the reference's "
    "weathered matte olive-drab cotton field jacket, with the same grayish military "
    "green cloth. Keep both bare hands, every finger, both thumbs, and the black leather "
    "wheel exactly as they are. Do not add a face, a cap, or a second person. Keep the "
    "pure white background and the empty gaps inside the wheel."
)

ROAD_PROMPT = (
    "Photoreal cinematic photograph of a straight desert highway at sunset, camera at "
    "a driver eye height of 1.22 meters. Cracked asphalt with a faded yellow center line "
    "runs to a horizon just above the middle of the frame. Amber, rust-orange, and dusty "
    "mauve sky, low mesas, dry scrub on both shoulders. No cars, no people, no text, no "
    "windshield frame, no steering wheel, no mirror."
)

ROAD_NEGATIVE = (
    "car interior, dashboard, steering wheel, hands, people, text, watermark, logo, "
    "cartoon, anime, fisheye, blurry"
)


def _font(size: int) -> ImageFont.ImageFont:
    for path in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\segoeui.ttf"):
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _sidecar(path: Path) -> dict:
    side = Path(str(path) + ".json")
    if not side.is_file():
        side = path.with_suffix(path.suffix + ".json")
    try:
        return json.loads(side.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _sidecar_cost(path: Path) -> float:
    data = _sidecar(path)
    return float(data.get("estimated_cost_usd") or data.get("cost_usd") or 0.0)


def task_spent() -> float:
    total = 0.0
    try:
        entries = read_ledger().get("entries", [])
    except Exception:
        return 0.0
    for entry in entries:
        if isinstance(entry, dict) and str(entry.get("tag", "")).startswith(TAG):
            total += float(entry.get("estimated_cost_usd") or 0.0)
    return total


def _guard(quote: float) -> None:
    spent = task_spent()
    if spent + quote > TASK_BUDGET_USD + 1e-9:
        raise RuntimeError(
            f"cockpit-hi budget ${TASK_BUDGET_USD:.2f} would be exceeded "
            f"(spent ${spent:.4f} + quote ${quote:.4f})"
        )


def _smooth(values: np.ndarray) -> np.ndarray:
    t = np.clip(values, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _load_rgb(path: Path) -> np.ndarray:
    with Image.open(path) as im:
        return np.asarray(im.convert("RGB")).copy()


def _to_canvas(path: Path) -> Image.Image:
    """Cover-scale to 1280×720. A native Klein frame is returned unchanged."""
    with Image.open(path) as im:
        image = im.convert("RGB")
    if image.size == CANVAS:
        return image
    scale = max(CANVAS[0] / image.width, CANVAS[1] / image.height)
    resized = image.resize(
        (max(CANVAS[0], round(image.width * scale)), max(CANVAS[1], round(image.height * scale))),
        Image.Resampling.LANCZOS,
    )
    left = max(0, (resized.width - CANVAS[0]) // 2)
    top = max(0, (resized.height - CANVAS[1]) // 2)
    return resized.crop((left, top, left + CANVAS[0], top + CANVAS[1]))


def _chroma_mask(rgb: np.ndarray) -> np.ndarray:
    """Bright chroma green only. Weathered olive paint stays opaque."""
    r = rgb[..., 0].astype(np.int16)
    g = rgb[..., 1].astype(np.int16)
    b = rgb[..., 2].astype(np.int16)
    return (g > 135) & (g > r + 42) & (g > b + 36) & (r < 175) & (b < 185)


def _components(mask: np.ndarray, min_area: int) -> list[dict]:
    binary = (mask.astype(np.uint8) * 255)
    binary = cv2.morphologyEx(binary, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    count, labels, stats, cents = cv2.connectedComponentsWithStats(binary, connectivity=8)
    found = []
    for index in range(1, count):
        area = int(stats[index, cv2.CC_STAT_AREA])
        if area < min_area:
            continue
        x = int(stats[index, cv2.CC_STAT_LEFT])
        y = int(stats[index, cv2.CC_STAT_TOP])
        w = int(stats[index, cv2.CC_STAT_WIDTH])
        h = int(stats[index, cv2.CC_STAT_HEIGHT])
        found.append({
            "area": area,
            "bbox": [x, y, w, h],
            "cx": float(cents[index][0]),
            "cy": float(cents[index][1]),
            "label": index,
            "labels": labels,
        })
    return found


def _despill_green(rgba: np.ndarray) -> np.ndarray:
    """Pull green spill off wipers and pillar edges without deleting them."""
    rgb = rgba[..., :3].astype(np.int16)
    alpha = rgba[..., 3]
    cap = np.maximum(rgb[..., 0], rgb[..., 2])
    spill = (alpha > 8) & (rgb[..., 1] > cap + 12)
    near = cv2.dilate((alpha < 8).astype(np.uint8), np.ones((7, 7), np.uint8), iterations=1) > 0
    # Leftover chroma on mirror arms and wipers. Olive cloth is not this green.
    strong = (alpha > 8) & (rgb[..., 1] > 150) & (rgb[..., 1] > rgb[..., 0] + 45) & (rgb[..., 1] > rgb[..., 2] + 40)
    out = rgba.copy()
    fix = (spill & near) | strong
    out[fix, 1] = cap[fix].astype(np.uint8)
    return out


def _inset_box(box: list[int], fx: float, fy: float) -> list[int]:
    x, y, bw, bh = box
    dx = max(4, int(round(bw * fx)))
    dy = max(3, int(round(bh * fy)))
    return [x + dx, y + dy, max(1, bw - 2 * dx), max(1, bh - 2 * dy)]


def _punch_mirror_glass(rgba: np.ndarray) -> tuple[np.ndarray, dict]:
    """Open mirror glass that the model painted as a reflection instead of green.

    The rearview bezel is a dark rounded bar floating in the upper windshield.
    Door-mirror glass is the brighter photographic patch on each outer edge.
    """
    alpha = rgba[..., 3]
    h, w = alpha.shape
    luma = rgba[..., :3].astype(np.float32).mean(axis=2)
    out = rgba.copy()
    rects: dict[str, list[int] | None] = {
        "mirror_rect": None,
        "left_mirror_rect": None,
        "right_mirror_rect": None,
    }

    def clear(rect: list[int]) -> None:
        x, y, bw, bh = rect
        x0, y0 = max(0, int(x)), max(0, int(y))
        x1, y1 = min(w, int(x + bw)), min(h, int(y + bh))
        if x1 > x0 and y1 > y0:
            out[y0:y1, x0:x1, 3] = 0

    y0, y1 = int(h * 0.20), int(h * 0.36)
    x0, x1 = int(w * 0.36), int(w * 0.66)
    dark = np.zeros((h, w), bool)
    dark[y0:y1, x0:x1] = luma[y0:y1, x0:x1] < 52
    ys, xs = np.nonzero(dark)
    if len(xs) > 400:
        housing = [int(xs.min()), int(ys.min()), int(xs.max() - xs.min()), int(ys.max() - ys.min())]
        glass = _inset_box(housing, 0.06, 0.12)
        clear(glass)
        hx, hy, hw, hh = housing
        patch = out[hy:hy + hh, hx:hx + hw]
        pr = patch[..., 0].astype(np.int16)
        pg = patch[..., 1].astype(np.int16)
        pb = patch[..., 2].astype(np.int16)
        speck = (patch[..., 3] > 0) & (pg > 140) & (pg > pr + 40) & (pg > pb + 35)
        patch[speck, 3] = 0
        rects["mirror_rect"] = glass

    def side_glass(x_slice: slice, y_slice: slice, outward: str) -> list[int] | None:
        sub = luma[y_slice, x_slice]
        glass = (sub > 96) & (sub < 235)
        count, _labels, stats, cents = cv2.connectedComponentsWithStats(glass.astype(np.uint8), connectivity=8)
        best = None
        best_score = -1.0
        for index in range(1, count):
            x, y, bw, bh, area = (int(stats[index, k]) for k in range(5))
            if area < 700 or bh < 40 or bw < 16:
                continue
            origin_x = 0 if x_slice.start is None else int(x_slice.start)
            origin_y = int(y_slice.start)
            abs_box = [origin_x + x, origin_y + y, bw, bh]
            edge = abs_box[0] if outward == "left" else (w - (abs_box[0] + bw))
            score = area - edge * 20
            if score > best_score:
                best = abs_box
                best_score = score
        return best

    y_band = slice(int(h * 0.42), int(h * 0.70))
    left = side_glass(slice(0, int(w * 0.10)), y_band, "left")
    right = side_glass(slice(int(w * 0.90), w), y_band, "right")
    if left:
        clear(left)
        rects["left_mirror_rect"] = left
    if right:
        clear(right)
        rects["right_mirror_rect"] = right
    return out, rects


def _drop_windshield_specks(rgba: np.ndarray) -> np.ndarray:
    """Remove small opaque stickers inside the glass. Wipers sit on the lower edge and stay."""
    alpha = rgba[..., 3]
    h, w = alpha.shape
    opaque = (alpha > 200).astype(np.uint8)
    count, labels, stats, cents = cv2.connectedComponentsWithStats(opaque, connectivity=8)
    out = rgba.copy()
    for index in range(1, count):
        x, y, bw, bh, area = (int(stats[index, k]) for k in range(5))
        cy = float(cents[index][1])
        if area > 2800 or area < 12:
            continue
        if cy > h * 0.62 or y > h * 0.55:
            continue
        if x < 8 or x + bw > w - 8:
            continue
        # Keep the rearview housing: it is wide and dark.
        if bw > 90 and bh < 90 and cy < h * 0.40:
            continue
        out[labels == index, 3] = 0
    return out


def _eat_green_fringe(rgba: np.ndarray) -> np.ndarray:
    rgb = rgba[..., :3]
    alpha = rgba[..., 3]
    green = _chroma_mask(rgb) & (alpha > 0)
    clear = alpha < 8
    neighbor = cv2.dilate(clear.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=1) > 0
    rgba = rgba.copy()
    rgba[green & neighbor, 3] = 0
    return rgba


def key_cockpit(rgb: np.ndarray) -> tuple[np.ndarray, dict]:
    """Turn large chroma-green glass regions into exact alpha 0."""
    mask = _chroma_mask(rgb)
    parts = _components(mask, min_area=700)
    h, w = mask.shape
    keyed = np.zeros(mask.shape, bool)
    for part in parts:
        keyed |= part["labels"] == part["label"]
    rgba = np.dstack([rgb, np.full((h, w), 255, np.uint8)])
    rgba[keyed, 3] = 0
    rgba = _eat_green_fringe(rgba)
    rgba = _despill_green(rgba)
    rgba, punched = _punch_mirror_glass(rgba)
    rgba = _drop_windshield_specks(rgba)
    meta = _measure_glass(rgba, parts)
    for key, rect in punched.items():
        if rect:
            meta[key] = rect
    meta["green_fraction"] = round(float(keyed.mean()), 4)
    meta["roof_opaque"] = round(float((rgba[:6, :, 3] > 200).mean()), 4)
    meta["sill_opaque"] = round(float((rgba[-6:, :, 3] > 200).mean()), 4)
    return rgba, meta


def _measure_glass(rgba: np.ndarray, parts: list[dict]) -> dict:
    h, w = rgba.shape[:2]
    if not parts:
        return {
            "mirror_rect": None,
            "left_mirror_rect": None,
            "right_mirror_rect": None,
            "windshield_bounds": None,
            "windshield_polygon": [],
        }
    ranked = sorted(parts, key=lambda item: item["area"], reverse=True)
    wind = ranked[0]
    alpha = rgba[..., 3]
    clear = (alpha < 8).astype(np.uint8)
    contours, _ = cv2.findContours(clear, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    polygon: list[list[int]] = []
    if contours:
        contour = max(contours, key=cv2.contourArea)
        epsilon = max(2.0, 0.004 * cv2.arcLength(contour, True))
        approx = cv2.approxPolyDP(contour, epsilon, True)
        polygon = [[int(p[0][0]), int(p[0][1])] for p in approx]

    def is_window(part: dict) -> bool:
        _x, _y, bw, bh = part["bbox"]
        return bh > 170 and bh > bw * 1.35 and part["area"] > 8000

    mirrors = []
    for part in ranked[1:]:
        if is_window(part):
            continue
        if part["area"] > wind["area"] * 0.35:
            continue
        mirrors.append(part)

    def pick_rear(items: list[dict]) -> dict | None:
        best = None
        best_score = -1e9
        for part in items:
            x, y, bw, bh = part["bbox"]
            if not (50 <= bw <= 420 and 24 <= bh <= 180):
                continue
            if part["cy"] > h * 0.34 or abs(part["cx"] - w / 2) > w * 0.22:
                continue
            score = part["area"] - abs(part["cx"] - w / 2) * 4 - part["cy"]
            if score > best_score:
                best, best_score = part, score
        return best

    def pick_side(items: list[dict], side: str) -> dict | None:
        best = None
        best_score = -1e9
        for part in items:
            x, y, bw, bh = part["bbox"]
            if bw < 18 or bh < 16 or bw > 220 or bh > 180:
                continue
            if side == "left" and part["cx"] > w * 0.22:
                continue
            if side == "right" and part["cx"] < w * 0.78:
                continue
            score = part["area"] - (part["cx"] if side == "left" else (w - part["cx"]))
            if score > best_score:
                best, best_score = part, score
        return best

    rear = pick_rear(mirrors)
    used = {id(rear)} if rear else set()
    remain = [part for part in mirrors if id(part) not in used]
    left = pick_side(remain, "left")
    right = pick_side(remain, "right")
    return {
        "mirror_rect": rear["bbox"] if rear else None,
        "left_mirror_rect": left["bbox"] if left else None,
        "right_mirror_rect": right["bbox"] if right else None,
        "windshield_bounds": wind["bbox"],
        "windshield_polygon": polygon,
    }


def _dark_circle(rgb: np.ndarray) -> tuple[float, float, float] | None:
    """A large dark ring in the lower frame is a steering wheel, not a gauge."""
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    gray = cv2.GaussianBlur(gray, (7, 7), 1.4)
    circles = cv2.HoughCircles(
        gray, cv2.HOUGH_GRADIENT, dp=1.2, minDist=240,
        param1=140, param2=52, minRadius=120, maxRadius=380,
    )
    if circles is None:
        return None
    h, w = gray.shape
    best = None
    for cx, cy, radius in circles[0]:
        if cy < h * 0.42:
            continue
        ring = _ring_pixels(rgb, cx, cy, radius)
        if ring is None:
            continue
        luma = float(ring.mean())
        if luma > 110:
            continue
        if best is None or radius > best[2]:
            best = (float(cx), float(cy), float(radius))
    return best


def _ring_pixels(rgb: np.ndarray, cx: float, cy: float, radius: float) -> np.ndarray | None:
    h, w = rgb.shape[:2]
    ys, xs = np.mgrid[0:h, 0:w]
    dist = np.hypot(xs - cx, ys - cy)
    band = (np.abs(dist - radius) <= max(3.0, radius * 0.06))
    if int(band.sum()) < 80:
        return None
    return rgb[band].astype(np.float32)


def cockpit_qc(rgba: np.ndarray, meta: dict, rgb: np.ndarray) -> dict:
    h, w = rgba.shape[:2]
    bounds = meta.get("windshield_bounds") or [0, 0, 0, 0]
    glass_bottom = (bounds[1] + bounds[3]) / h if bounds[2] else 0.0
    wheel = _dark_circle(rgb)
    issues = []
    if meta.get("green_fraction", 0) < 0.22:
        issues.append("windshield green key is too small")
    if meta.get("green_fraction", 0) > 0.68:
        issues.append("green key ate too much of the cabin")
    if meta.get("roof_opaque", 0) < 0.72:
        issues.append("roof header is not opaque")
    if glass_bottom < 0.42:
        issues.append("windshield does not reach the upper 45 percent")
    if meta.get("mirror_rect") is None:
        issues.append("rearview mirror glass was not found")
    if wheel is not None:
        issues.append("a steering wheel is still in the cabin")
    return {
        "ok": not issues,
        "issues": issues,
        "glass_bottom": round(glass_bottom, 3),
        "wheel": None if wheel is None else [round(v, 1) for v in wheel],
    }


def _skin_mask(rgb: np.ndarray, alpha: np.ndarray | None = None) -> np.ndarray:
    r = rgb[..., 0].astype(np.int16)
    g = rgb[..., 1].astype(np.int16)
    b = rgb[..., 2].astype(np.int16)
    mask = (
        (r > 78) & (r < 250) & (g > 40) & (b > 24)
        & (r > g - 2) & (r > b + 8) & ((r - b) > 12) & (g < r + 6)
    )
    if alpha is not None:
        mask &= alpha > 140
    return mask


def _white_mask(rgb: np.ndarray) -> np.ndarray:
    """Near-white studio pixels, plus softer whites that touch the frame edge.

    Spoke holes are enclosed by the rim, so they rely on the strict test. The
    loose test does not flood through the leather into a light horn pad.
    """
    channels = rgb.astype(np.int16)
    luma = channels.mean(axis=2)
    chroma = channels.max(axis=2) - channels.min(axis=2)
    strict = (luma >= 232) & (chroma <= 14)
    # Specular dots on leather and fingernails are tiny. Spoke holes are not.
    count, labels, stats, _cents = cv2.connectedComponentsWithStats(strict.astype(np.uint8), connectivity=8)
    large = np.zeros(strict.shape, bool)
    for index in range(1, count):
        if int(stats[index, cv2.CC_STAT_AREA]) >= 160:
            large |= labels == index
    loose = (luma >= 208) & (chroma <= 18)
    lcount, llabels, lstats, _lc = cv2.connectedComponentsWithStats(loose.astype(np.uint8), connectivity=8)
    on_edge = np.unique(np.concatenate([
        llabels[0, :], llabels[-1, :], llabels[:, 0], llabels[:, -1],
    ]))
    edge_ids = [int(v) for v in on_edge if int(v) != 0]
    border = np.zeros(loose.shape, bool)
    for index in edge_ids:
        if int(lstats[index, cv2.CC_STAT_AREA]) >= 160:
            border |= llabels == index
    skin = _skin_mask(rgb)
    return (large | border) & ~skin


def _repair_skin_nicks(rgba: np.ndarray) -> np.ndarray:
    """Fill fingernail nicks from surrounding skin. A straight silhouette is left alone."""
    out = rgba
    for _ in range(4):
        skin = _skin_mask(out[..., :3], out[..., 3]).astype(np.float32)
        stored = out[..., :3].astype(np.int16)
        luma = stored.mean(axis=2)
        chroma = stored.max(axis=2) - stored.min(axis=2)
        pale = (out[..., 3] > 140) & (luma > 155) & (chroma < 42)
        near = cv2.dilate(skin.astype(np.uint8), np.ones((5, 5), np.uint8), iterations=1) > 0
        flesh = np.maximum(skin, (pale & near).astype(np.float32))
        neighbors = cv2.filter2D(flesh, -1, np.ones((5, 5), np.float32))
        stored = out[..., :3].astype(np.int16)
        luma = stored.mean(axis=2)
        chroma = stored.max(axis=2) - stored.min(axis=2)
        studio = (luma > 228) & (chroma < 16)
        # 12+ skin neighbors is a concavity. Studio white only fills when it is almost enclosed.
        nick = (out[..., 3] < 12) & (((neighbors >= 12) & ~studio) | (neighbors >= 16))
        if not np.any(nick):
            break
        color = out[..., :3].astype(np.float32) * flesh[..., None]
        kernel = np.ones((7, 7), np.float32)
        sum_color = cv2.filter2D(color, -1, kernel)
        sum_weight = cv2.filter2D(flesh, -1, kernel)
        safe = nick & (sum_weight >= 8)
        if not np.any(safe):
            break
        out = out.copy()
        out[safe, :3] = np.clip(sum_color[safe] / sum_weight[safe, None], 0, 255).astype(np.uint8)
        out[safe, 3] = 255
    return out


def _fill_pinholes(rgba: np.ndarray) -> np.ndarray:
    """Restore fingernail and leather highlights that the white key nicked."""
    clear = (rgba[..., 3] < 12).astype(np.uint8)
    count, labels, stats, _cents = cv2.connectedComponentsWithStats(clear, connectivity=8)
    if count <= 1:
        return rgba
    edge_ids = set(int(v) for v in np.unique(np.concatenate([
        labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1],
    ])) if int(v) != 0)
    out = rgba.copy()
    for index in range(1, count):
        if index in edge_ids:
            continue
        if int(stats[index, cv2.CC_STAT_AREA]) <= 70:
            out[labels == index, 3] = 255
    return out


def _kill_white_fringe(rgba: np.ndarray) -> np.ndarray:
    rgb = rgba[..., :3].astype(np.int16)
    luma = rgb.mean(axis=2)
    chroma = rgb.max(axis=2) - rgb.min(axis=2)
    fringe = (rgba[..., 3] > 0) & (luma > 234) & (chroma < 16)
    out = rgba.copy()
    out[fringe, 3] = 0
    return out


def _fit_circle(points: np.ndarray) -> tuple[float, float, float]:
    xs = points[:, 0]
    ys = points[:, 1]
    matrix = np.c_[2 * xs, 2 * ys, np.ones(len(points))]
    target = xs * xs + ys * ys
    cx, cy, see = np.linalg.lstsq(matrix, target, rcond=None)[0]
    radius = math.sqrt(max(1.0, float(see + cx * cx + cy * cy)))
    return float(cx), float(cy), float(radius)


def fit_wheel(rgba: np.ndarray) -> dict | None:
    """Fit the outer leather rim and the inner opening from dark pixels."""
    h, w = rgba.shape[:2]
    alpha = rgba[..., 3]
    rgb16 = rgba[..., :3].astype(np.int16)
    luma = rgb16.astype(np.float32).mean(axis=2)
    chroma = rgb16.max(axis=2) - rgb16.min(axis=2)
    best = None
    # Olive sleeves are dark but green. The rim is neutral black, so chroma stays low.
    for thresh, chroma_max in ((55, 28), (72, 32), (90, 36)):
        dark = (alpha > 180) & (luma < thresh) & (chroma < chroma_max)
        if int(dark.sum()) < 400:
            continue
        ys, xs = np.nonzero(dark)
        cx0 = float(np.median(xs))
        cy0 = float(np.median(ys))
        outer = []
        inner_radii = []
        limit = int(min(cx0, cy0, w - 1 - cx0, h - 1 - cy0) - 2)
        if limit < 40:
            continue
        for deg in range(0, 360, 3):
            theta = math.radians(deg)
            cos_t, sin_t = math.cos(theta), math.sin(theta)
            last = None
            for radius in range(12, limit):
                x = int(round(cx0 + cos_t * radius))
                y = int(round(cy0 + sin_t * radius))
                if dark[y, x]:
                    last = radius
            if last is None:
                continue
            outer.append((cx0 + cos_t * last, cy0 + sin_t * last, last))
            inner = last
            for radius in range(last, 10, -1):
                x = int(round(cx0 + cos_t * radius))
                y = int(round(cy0 + sin_t * radius))
                if not dark[y, x]:
                    inner = radius + 1
                    break
            inner_radii.append(inner)
        if len(outer) < 40:
            continue
        radii = np.array([item[2] for item in outer], np.float64)
        med = float(np.median(radii))
        if med < min(h, w) * 0.16 or med > min(h, w) * 0.48:
            continue
        keep = [item for item in outer if abs(item[2] - med) < med * 0.12]
        if len(keep) < 30:
            continue
        cx, cy, radius = _fit_circle(np.array([(item[0], item[1]) for item in keep], np.float64))
        band = _ring_pixels(rgba[..., :3], cx, cy, radius)
        if band is None:
            continue
        residual = float(np.std([math.hypot(item[0] - cx, item[1] - cy) for item in keep]))
        inner_arr = np.array(inner_radii, np.float64)
        inner_arr = inner_arr[(inner_arr > med * 0.45) & (inner_arr < med * 0.95)]
        inner = float(np.percentile(inner_arr, 72)) if len(inner_arr) else radius * 0.78
        score = len(keep) - residual * 2 - abs(thresh - 80) * 0.2
        cand = {
            "cx": cx, "cy": cy, "radius": radius, "inner": inner,
            "residual": residual, "luma": float(band.mean(axis=0).mean()),
            "rgb": [round(float(v), 1) for v in band.mean(axis=0)],
            "score": score,
        }
        if best is None or score > best["score"]:
            best = cand
    return best


def _punch_openings(rgba: np.ndarray, wheel: dict) -> np.ndarray:
    """Clear leftover white spoke holes. Gray horn plastic and skin stay."""
    h, w = rgba.shape[:2]
    ys, xs = np.mgrid[0:h, 0:w]
    dist = np.hypot(xs - wheel["cx"], ys - wheel["cy"])
    rgb = rgba[..., :3].astype(np.int16)
    luma = rgb.astype(np.float32).mean(axis=2)
    chroma = rgb.max(axis=2) - rgb.min(axis=2)
    alpha = rgba[..., 3]
    skin = _skin_mask(rgba[..., :3], alpha)
    bright = (alpha > 0) & (luma > 214) & (chroma < 16) & ~skin
    inside = dist < (wheel["inner"] - 2.0)
    count, labels, stats, _cents = cv2.connectedComponentsWithStats((bright & inside).astype(np.uint8), connectivity=8)
    punch = np.zeros((h, w), bool)
    for index in range(1, count):
        if int(stats[index, cv2.CC_STAT_AREA]) >= 120:
            punch |= labels == index
    out = rgba.copy()
    out[punch, 3] = 0
    return out


def key_hands(rgb: np.ndarray) -> tuple[np.ndarray, dict | None]:
    h, w = rgb.shape[:2]
    white = _white_mask(rgb)
    skin = _skin_mask(rgb).astype(np.uint8)
    skin_neighbors = cv2.filter2D(skin.astype(np.float32), -1, np.ones((5, 5), np.float32))
    # Keep white fingernail tips that sit in the hand. Background stays keyed.
    white = white & (skin_neighbors < 6)
    rgba = np.dstack([rgb, np.where(white, 0, 255).astype(np.uint8)])
    rgba = _kill_white_fringe(rgba)
    rgba = _fill_pinholes(rgba)
    wheel = fit_wheel(rgba)
    if wheel is not None:
        rgba = _punch_openings(rgba, wheel)
        rgba = _kill_white_fringe(rgba)
        rgba = _fill_pinholes(rgba)
        rgba = _repair_skin_nicks(rgba)
    return rgba, wheel


def _olive_mask(rgba: np.ndarray) -> np.ndarray:
    r = rgba[..., 0].astype(np.int16)
    g = rgba[..., 1].astype(np.int16)
    b = rgba[..., 2].astype(np.int16)
    return (
        (rgba[..., 3] > 160) & (g > 45) & (g < 150) & (r > 28) & (r < 130)
        & (b > 20) & (b < 110) & (g + 8 >= r) & (g > b + 6)
    )


def score_hands(rgba: np.ndarray, wheel: dict | None) -> dict:
    issues = []
    score = 0
    if wheel is None:
        return {"ok": False, "score": -10, "issues": ["no wheel rim found"], "skin": [0, 0]}
    h, w = rgba.shape[:2]
    skin = _skin_mask(rgba[..., :3], rgba[..., 3])
    left = int(skin[:, : int(wheel["cx"])].sum())
    right = int(skin[:, int(wheel["cx"]) :].sum())
    olive = _olive_mask(rgba)
    low = olive[int(h * 0.52) :, :]
    rim = wheel["rgb"]
    brown = rim[0] > rim[1] + 18 and rim[0] > 90
    opaque = float((rgba[..., 3] > 16).mean())
    if left > 1200 and right > 1200:
        score += 4
    else:
        issues.append(f"skin imbalance L{left} R{right}")
    if wheel["luma"] < 95 and not brown:
        score += 3
    else:
        issues.append(f"rim color {rim} luma {wheel['luma']:.0f}")
    if int(low[:, : w // 2].sum()) > 250 and int(low[:, w // 2 :].sum()) > 250:
        score += 2
    else:
        issues.append("olive jacket cuffs are weak")
    if brown:
        score -= 4
        issues.append("brown rim")
    if 0.10 <= opaque <= 0.62:
        score += 1
    else:
        issues.append(f"odd coverage {opaque:.2f}")
    inner = _inner_clear_fraction(rgba, wheel)
    if inner > 0.08:
        score += 2
    else:
        issues.append("spoke openings did not key")
    return {
        "ok": score >= 6 and not brown and left > 800 and right > 800,
        "score": score,
        "issues": issues,
        "skin": [left, right],
        "inner_clear": round(inner, 3),
        "opaque": round(opaque, 3),
        "rim_rgb": rim,
    }


def _inner_clear_fraction(rgba: np.ndarray, wheel: dict) -> float:
    h, w = rgba.shape[:2]
    ys, xs = np.mgrid[0:h, 0:w]
    dist = np.hypot(xs - wheel["cx"], ys - wheel["cy"])
    disk = dist < wheel["inner"] * 0.92
    if not np.any(disk):
        return 0.0
    return float((rgba[..., 3][disk] < 12).mean())


def rotation_weight(h: int, w: int, cx: float, cy: float, radius: float) -> np.ndarray:
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    dist = np.hypot(xs - cx, ys - cy)
    rim_dist = np.abs(dist - radius)
    inner = LOCK_INNER * radius
    outer = LOCK_OUTER * radius
    rim_lock = 1.0 - _smooth((rim_dist - inner) / max(1.0, outer - inner))
    inside = (dist <= radius * 0.98).astype(np.float32)
    hand = (1.0 - _smooth((rim_dist - 0.22 * radius) / max(1.0, HAND_REACH * radius - 0.22 * radius)))
    hand *= 1.0 - _smooth((ys - (cy + 0.28 * radius)) / max(1.0, (HAND_Y_END - 0.28) * radius))
    locked = np.maximum(np.maximum(rim_lock, inside), hand)
    wrist_y = cy + FADE_START * radius
    pin_y = float(h - 1)
    fade = 1.0 - _smooth((ys - wrist_y) / max(1.0, pin_y - wrist_y))
    weight = np.where(locked > 0.82, 1.0, np.minimum(locked, fade))
    # Cuff exits stay put even if a sleeve still clips the lock band.
    fade_row = int(h * 0.90)
    if fade_row < h:
        tail = np.linspace(1.0, 0.0, h - fade_row, dtype=np.float32)[:, None]
        outside = dist > radius * 1.05
        weight[fade_row:, :] = np.where(outside[fade_row:, :], weight[fade_row:, :] * tail, weight[fade_row:, :])
    return weight.astype(np.float32)


def warp_angle(rgba: np.ndarray, cx: float, cy: float, radius: float, angle: float) -> np.ndarray:
    if abs(angle) < 1e-3:
        return rgba.copy()
    h, w = rgba.shape[:2]
    weight = rotation_weight(h, w, cx, cy, radius)
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    dx = xs - np.float32(cx)
    dy = ys - np.float32(cy)
    theta = np.float32(math.radians(angle)) * weight
    cos_t = np.cos(theta)
    sin_t = np.sin(theta)
    src_x = np.float32(cx) + dx * cos_t + dy * sin_t
    src_y = np.float32(cy) - dx * sin_t + dy * cos_t
    return _remap_rgba(rgba, src_x, src_y)


def _remap_rgba(rgba: np.ndarray, map_x: np.ndarray, map_y: np.ndarray) -> np.ndarray:
    color = rgba[..., :3].astype(np.float32)
    alpha = rgba[..., 3].astype(np.float32) / 255.0
    premul = color * alpha[..., None]
    warped = cv2.remap(premul, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    warped_a = cv2.remap(alpha, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    out = np.zeros_like(rgba)
    safe = warped_a > 1e-4
    rgb = np.zeros_like(warped)
    rgb[safe] = np.clip(warped[safe] / warped_a[safe, None], 0, 255)
    out[..., :3] = rgb.astype(np.uint8)
    out[..., 3] = np.clip(warped_a * 255.0, 0, 255).astype(np.uint8)
    return out


def _content_box(rgba: np.ndarray, cx: float, cy: float, radius: float) -> tuple[float, float]:
    ys, xs = np.nonzero(rgba[..., 3] > 16)
    if len(xs) == 0:
        raise RuntimeError("keyed hands are empty")
    pad = radius * 0.26 + 18
    half_w = max(cx - float(xs.min()), float(xs.max()) - cx) + pad
    half_h = max(cy - float(ys.min()), float(ys.max()) - cy) + pad
    return half_w, half_h


def _crop_centered(rgba: np.ndarray, cx: float, cy: float, half_w: float, half_h: float) -> np.ndarray:
    x0 = int(round(cx - half_w))
    y0 = int(round(cy - half_h))
    x1 = int(round(cx + half_w))
    y1 = int(round(cy + half_h))
    out = np.zeros((max(1, y1 - y0), max(1, x1 - x0), 4), np.uint8)
    src_x0 = max(0, x0)
    src_y0 = max(0, y0)
    src_x1 = min(rgba.shape[1], x1)
    src_y1 = min(rgba.shape[0], y1)
    dst_x0 = src_x0 - x0
    dst_y0 = src_y0 - y0
    out[dst_y0:dst_y0 + (src_y1 - src_y0), dst_x0:dst_x0 + (src_x1 - src_x0)] = rgba[src_y0:src_y1, src_x0:src_x1]
    return out


def _fit_frame_width(crop: np.ndarray) -> np.ndarray:
    height, width = crop.shape[:2]
    if width > FRAME_W_MAX:
        scale = FRAME_W_MAX / width
        crop = _resize_rgba(crop, (FRAME_W_MAX, max(1, round(height * scale))))
        width = crop.shape[1]
    if width < FRAME_W_MIN:
        target = 600
        pad = target - width
        left = pad // 2
        canvas = np.zeros((crop.shape[0], target, 4), np.uint8)
        canvas[:, left:left + width] = crop
        crop = canvas
    return crop


def _resize_rgba(rgba: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    width, height = size
    color = rgba[..., :3].astype(np.float32)
    alpha = rgba[..., 3].astype(np.float32) / 255.0
    premul = color * alpha[..., None]
    shrink = width < rgba.shape[1] or height < rgba.shape[0]
    interp = cv2.INTER_AREA if shrink else cv2.INTER_LINEAR
    premul = cv2.resize(premul, (width, height), interpolation=interp)
    alpha = cv2.resize(alpha, (width, height), interpolation=interp)
    out = np.zeros((height, width, 4), np.uint8)
    safe = alpha > 1e-4
    rgb = np.zeros_like(premul)
    rgb[safe] = np.clip(premul[safe] / alpha[safe, None], 0, 255)
    out[..., :3] = rgb.astype(np.uint8)
    out[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return out


def build_sheet(keyed: np.ndarray, wheel: dict) -> tuple[np.ndarray, dict]:
    cx, cy, radius = wheel["cx"], wheel["cy"], wheel["radius"]
    half_w, half_h = _content_box(keyed, cx, cy, radius)
    frames = []
    for angle in ANGLES:
        warped = warp_angle(keyed, cx, cy, radius, angle)
        frames.append(_kill_white_fringe(_crop_centered(warped, cx, cy, half_w, half_h)))
    raw_w = frames[0].shape[1]
    scale = (FRAME_W_MAX / raw_w) if raw_w > FRAME_W_MAX else 1.0
    fitted = [_fit_frame_width(frame) for frame in frames]
    height = max(frame.shape[0] for frame in fitted)
    width = fitted[0].shape[1]
    normalized = []
    for frame in fitted:
        if frame.shape[0] != height or frame.shape[1] != width:
            canvas = np.zeros((height, width, 4), np.uint8)
            y0 = (height - frame.shape[0]) // 2
            x0 = (width - frame.shape[1]) // 2
            canvas[y0:y0 + frame.shape[0], x0:x0 + frame.shape[1]] = frame
            frame = canvas
        normalized.append(frame)
    sheet = np.concatenate(normalized, axis=1)
    info = {
        "frame": [int(width), int(height)],
        "angles": list(ANGLES),
        "wheel_center_in_frame": [width / 2.0, height / 2.0],
        "wheel_radius_in_frame": radius * scale,
        "crop_half": [half_w, half_h],
    }
    return sheet, info


def _place_wheel(rgba: np.ndarray, glass: dict) -> dict:
    """Park the wheel over the left-hand instrument cluster, low in the cabin."""
    h, w = rgba.shape[:2]
    bounds = glass.get("windshield_bounds") or [0, int(h * 0.08), w, int(h * 0.42)]
    dash_y = bounds[1] + bounds[3]
    gray = cv2.cvtColor(rgba[..., :3], cv2.COLOR_RGB2GRAY)
    roi = gray.copy()
    roi[: max(0, dash_y + 8), :] = 255
    roi[:, : int(w * 0.12)] = 255
    roi[:, int(w * 0.52) :] = 255
    blur = cv2.GaussianBlur(roi, (5, 5), 0)
    circles = cv2.HoughCircles(
        blur, cv2.HOUGH_GRADIENT, dp=1.2, minDist=36,
        param1=120, param2=32, minRadius=34, maxRadius=78,
    )
    picks = []
    if circles is not None:
        for cx, cy, radius in circles[0]:
            if w * 0.15 < cx < w * 0.46 and dash_y + 20 < cy < h - 40:
                picks.append((float(cx), float(cy), float(radius)))
    if len(picks) >= 2:
        picks.sort(key=lambda row: row[0])
        # The two dials sit side by side. Use the widest plausible pair.
        left, right = picks[0], picks[-1]
        cx = (left[0] + right[0]) * 0.5
        cy = (left[1] + right[1]) * 0.5 + 28.0
        span = abs(right[0] - left[0])
        radius = max(185.0, min(230.0, span * 0.72 + left[2] + right[2]))
    else:
        cx, cy, radius = w * 0.28, min(h * 0.82, dash_y + (h - dash_y) * 0.48), 205.0
    cy = min(max(cy, dash_y + 40), h - 80)
    return {"cx": round(cx, 1), "cy": round(cy, 1), "radius": round(radius, 1), "dash_y": int(dash_y)}


def _over_magenta(rgba: np.ndarray) -> np.ndarray:
    alpha = rgba[..., 3:4].astype(np.float32) / 255.0
    rgb = rgba[..., :3].astype(np.float32) * alpha + np.array([255, 0, 255], np.float32) * (1.0 - alpha)
    return rgb.astype(np.uint8)


def _save_rgb(path: Path, rgb: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgb, "RGB").save(path)


def _save_rgba(path: Path, rgba: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgba, "RGBA").save(path)


def _crop_box(rgba: np.ndarray, cx: float, cy: float, size: int) -> np.ndarray:
    half = size // 2
    return _crop_centered(rgba, cx, cy, half, half)


def generate_cockpit(seeds: list[int], *, force: bool, erase: bool) -> Path:
    RAW.mkdir(parents=True, exist_ok=True)
    best_path = None
    best_rank = -10_000
    for seed in seeds:
        out = RAW / f"cockpit_{seed}.png"
        if not out.is_file() or force:
            _guard(0.006)
            print(f"klein_t2i cockpit seed={seed} 1280x720", flush=True)
            try:
                klein_t2i(COCKPIT_PROMPT, size=CANVAS, seed=seed, out=out, tag=f"{TAG}-cockpit")
            except FalClientError as exc:
                print(f"  1280x720 rejected ({redact(str(exc))[:180]}); retry 1280x768", flush=True)
                _guard(0.007)
                tmp = RAW / f"cockpit_{seed}_768.png"
                klein_t2i(COCKPIT_PROMPT, size=(1280, 768), seed=seed, out=tmp, tag=f"{TAG}-cockpit")
                _to_canvas(tmp).save(out)
        plate = _to_canvas(out)
        rgb = np.asarray(plate)
        wheel = _dark_circle(rgb)
        used = out
        # Round gauges also return a Hough circle. Only an explicit flag spends an edit.
        if erase:
            edited = RAW / f"cockpit_{seed}_nowheel.png"
            if not edited.is_file() or force:
                _guard(0.012)
                print(f"klein_edit erase wheel seed={seed}", flush=True)
                klein_edit(
                    ERASE_WHEEL_PROMPT, [out], size=CANVAS, seed=seed + 17,
                    out=edited, tag=f"{TAG}-erase",
                )
            plate = _to_canvas(edited)
            rgb = np.asarray(plate)
            used = edited
        rgba, meta = key_cockpit(rgb)
        qc = cockpit_qc(rgba, meta, rgb)
        rank = (0 if qc["ok"] else -5) + int(meta["green_fraction"] * 10) - len(qc["issues"])
        print(f"  cockpit {used.name} cost={_sidecar_cost(used):.4f} qc={qc['issues'] or 'ok'}", flush=True)
        _save_rgb(DEBUG / f"{used.stem}_magenta.png", _over_magenta(rgba))
        _save_rgba(DEBUG / f"{used.stem}_keyed.png", rgba)
        (DEBUG / f"{used.stem}_meta.json").write_text(
            json.dumps({"meta": meta, "qc": qc}, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if rank > best_rank:
            best_rank = rank
            best_path = used
        if qc["ok"] and not erase:
            break
    if best_path is None:
        raise RuntimeError("no cockpit candidate")
    return best_path


def generate_hands(seeds: list[int], *, force: bool, edit_jacket: bool) -> Path:
    RAW.mkdir(parents=True, exist_ok=True)
    best_path = None
    best_score = -10_000
    for seed in seeds:
        out = RAW / f"hands_{seed}.png"
        if not out.is_file() or force:
            _guard(0.008)
            print(f"klein_t2i hands seed={seed} 1024x1024", flush=True)
            klein_t2i(HANDS_PROMPT, size=HAND_SIZE, seed=seed, out=out, tag=f"{TAG}-hands")
        rgb = _load_rgb(out)
        if edit_jacket:
            edited = RAW / f"hands_{seed}_jacket.png"
            if (not edited.is_file() or force) and ACTOR.is_file():
                _guard(0.014)
                print(f"klein_edit jacket seed={seed}", flush=True)
                klein_edit(
                    HANDS_EDIT_PROMPT, [out, ACTOR], size=HAND_SIZE, seed=seed + 9,
                    out=edited, tag=f"{TAG}-jacket",
                )
            if edited.is_file():
                out = edited
                rgb = _load_rgb(out)
        rgba, wheel = key_hands(rgb)
        scored = score_hands(rgba, wheel)
        print(
            f"  hands {out.name} cost={_sidecar_cost(out):.4f} "
            f"score={scored['score']} {scored['issues'] or 'ok'}",
            flush=True,
        )
        _save_rgb(DEBUG / f"{out.stem}_magenta.png", _over_magenta(rgba))
        _save_rgba(DEBUG / f"{out.stem}_keyed.png", rgba)
        if wheel is not None:
            grip = int(wheel["radius"] * 0.15)
            _save_rgb(
                DEBUG / f"{out.stem}_left.png",
                _over_magenta(_crop_box(rgba, wheel["cx"] - wheel["radius"], wheel["cy"], 420)),
            )
            _save_rgb(
                DEBUG / f"{out.stem}_right.png",
                _over_magenta(_crop_box(rgba, wheel["cx"] + wheel["radius"], wheel["cy"], 420)),
            )
            _save_rgb(DEBUG / f"{out.stem}_raw_left.png", _crop_box(
                np.dstack([rgb, np.full(rgb.shape[:2] + (1,), 255, np.uint8)]),
                wheel["cx"] - wheel["radius"], wheel["cy"] - grip, 460,
            )[..., :3])
            _save_rgb(DEBUG / f"{out.stem}_raw_right.png", _crop_box(
                np.dstack([rgb, np.full(rgb.shape[:2] + (1,), 255, np.uint8)]),
                wheel["cx"] + wheel["radius"], wheel["cy"] - grip, 460,
            )[..., :3])
        (DEBUG / f"{out.stem}_score.json").write_text(
            json.dumps({"score": scored, "wheel": _public_wheel(wheel)}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if scored["score"] > best_score:
            best_score = scored["score"]
            best_path = out
    if best_path is None:
        raise RuntimeError("no hands candidate")
    return best_path


def _public_wheel(wheel: dict | None) -> dict | None:
    if wheel is None:
        return None
    return {key: wheel[key] for key in ("cx", "cy", "radius", "inner", "luma", "rgb", "residual")}


def generate_road(*, force: bool) -> Path:
    RAW.mkdir(parents=True, exist_ok=True)
    out = RAW / "desert_highway.png"
    if out.is_file() and not force:
        print(f"cached road {out.name}", flush=True)
        return out
    print("siliconflow desert highway (free)", flush=True)
    try:
        flux_or_kolors(
            ROAD_PROMPT, negative=ROAD_NEGATIVE, size=(1024, 576), seed=91007, out=out,
        )
    except SiliconFlowError as exc:
        print(f"road failed: {exc}", flush=True)
        raise
    return out


def _selection_path() -> Path:
    return PHASE / "selection.json"


def _load_selection() -> dict:
    path = _selection_path()
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _alpha_paste(base: np.ndarray, sprite: np.ndarray, x: int, y: int) -> None:
    h, w = sprite.shape[:2]
    x0 = max(0, x)
    y0 = max(0, y)
    x1 = min(base.shape[1], x + w)
    y1 = min(base.shape[0], y + h)
    if x1 <= x0 or y1 <= y0:
        return
    src = sprite[y0 - y:y1 - y, x0 - x:x1 - x]
    dst = base[y0:y1, x0:x1]
    alpha = src[..., 3:4].astype(np.float32) / 255.0
    dst[..., :3] = np.clip(src[..., :3].astype(np.float32) * alpha + dst[..., :3].astype(np.float32) * (1.0 - alpha), 0, 255).astype(np.uint8)
    dst[..., 3] = np.maximum(dst[..., 3], src[..., 3])


def _reflection(road: Image.Image, rect: list[int]) -> Image.Image:
    """A dim, flipped slice of the highway, taken around the horizon, not the blank sky."""
    _x, _y, w, h = rect
    flipped = ImageOps.mirror(road).resize(road.size, Image.Resampling.LANCZOS)
    flipped = ImageEnhance.Brightness(flipped).enhance(0.78)
    flipped = ImageEnhance.Color(flipped).enhance(0.9)
    horizon = int(flipped.height * 0.46)
    left = max(0, (flipped.width - w) // 2)
    top = max(0, min(flipped.height - h, horizon - h // 2))
    return flipped.crop((left, top, left + w, top + h)).filter(
        __import__("PIL.ImageFilter", fromlist=["GaussianBlur"]).GaussianBlur(radius=1.1)
    )


def _read_overrides(selection: dict) -> dict:
    return selection.get("overrides") or {}


def assemble(selection: dict) -> dict:
    cockpit_path = Path(selection["cockpit"])
    hands_path = Path(selection["hands"])
    road_path = Path(selection["road"])
    overrides = _read_overrides(selection)
    rgb = np.asarray(_to_canvas(cockpit_path))
    rgba, glass = key_cockpit(rgb)
    for key in ("mirror_rect", "left_mirror_rect", "right_mirror_rect", "windshield_bounds"):
        if overrides.get(key):
            glass[key] = [int(v) for v in overrides[key]]
    placement = _place_wheel(rgba, glass)
    if overrides.get("wheel_center"):
        placement["cx"], placement["cy"] = (float(v) for v in overrides["wheel_center"])
    if overrides.get("wheel_radius"):
        placement["radius"] = float(overrides["wheel_radius"])
    hands_rgb = _load_rgb(hands_path)
    keyed, wheel = key_hands(hands_rgb)
    if wheel is None:
        raise RuntimeError(f"hands have no rim: {hands_path.name}")
    if overrides.get("hands_center"):
        wheel["cx"], wheel["cy"] = (float(v) for v in overrides["hands_center"])
    if overrides.get("hands_radius"):
        wheel["radius"] = float(overrides["hands_radius"])
        wheel["inner"] = float(overrides.get("hands_inner") or wheel["radius"] * 0.78)
        keyed = _punch_openings(_kill_white_fringe(np.dstack([
            hands_rgb, np.where(_white_mask(hands_rgb), 0, 255).astype(np.uint8)
        ])), wheel)
    sheet, sheet_info = build_sheet(keyed, wheel)
    _save_rgba(LIB / "cockpit_hi.png", rgba)
    _save_rgba(LIB / "wheel_hands_rot_sheet_hi.png", sheet)
    _save_rgba(PHASE / "cockpit_hi.png", rgba)
    _save_rgba(PHASE / "wheel_hands_rot_sheet_hi.png", sheet)

    road = Image.open(road_path).convert("RGB").resize(CANVAS, Image.Resampling.LANCZOS)
    background = road.copy()
    for key in ("mirror_rect", "left_mirror_rect", "right_mirror_rect"):
        rect = glass.get(key)
        if rect and rect[2] > 4 and rect[3] > 4:
            background.paste(_reflection(road, rect), (rect[0], rect[1]))
    still = np.array(background.convert("RGBA"))
    _alpha_paste(still, rgba, 0, 0)
    frame_w, frame_h = sheet_info["frame"]
    mid = sheet[:, 2 * frame_w:3 * frame_w]
    frame_r = float(sheet_info["wheel_radius_in_frame"])
    scale = float(placement["radius"]) / max(1.0, frame_r)
    scaled = _resize_rgba(mid, (max(1, round(frame_w * scale)), max(1, round(frame_h * scale))))
    paste_x = int(round(placement["cx"] - scaled.shape[1] / 2))
    paste_y = int(round(placement["cy"] - scaled.shape[0] / 2))
    _alpha_paste(still, scaled, paste_x, paste_y)
    _save_rgba(PHASE / "still_B_master.png", still)

    check = _build_check(sheet, sheet_info, still, placement, glass)
    _save_rgb(PHASE / "hands_5gears_check.png", check)
    _write_zooms(sheet, sheet_info, still, placement)

    costs = {
        "cockpit_usd": _sidecar_cost(cockpit_path),
        "hands_usd": _sidecar_cost(hands_path),
        "road_usd": _sidecar_cost(road_path),
        "task_usd": round(task_spent(), 6),
    }
    meta = {
        "size": [rgba.shape[1], rgba.shape[0]],
        "mirror_rect": glass.get("mirror_rect"),
        "left_mirror_rect": glass.get("left_mirror_rect"),
        "right_mirror_rect": glass.get("right_mirror_rect"),
        "wheel_center": [placement["cx"], placement["cy"]],
        "wheel_radius": placement["radius"],
        "windshield_bounds": glass.get("windshield_bounds"),
        "windshield_polygon": glass.get("windshield_polygon") or [],
        "dash_y": placement.get("dash_y"),
        "green_fraction": glass.get("green_fraction"),
        "hands_sheet": [int(sheet.shape[1]), int(sheet.shape[0])],
        "hands_frame": sheet_info["frame"],
        "hands_angles": sheet_info["angles"],
        "hands_wheel_center_in_frame": sheet_info["wheel_center_in_frame"],
        "hands_wheel_radius_in_frame": sheet_info["wheel_radius_in_frame"],
        "sources": {
            "cockpit": str(cockpit_path),
            "hands": str(hands_path),
            "road": str(road_path),
            "actor_reference": str(ACTOR),
            "cockpit_sidecar": _sidecar(cockpit_path),
            "hands_sidecar": _sidecar(hands_path),
            "road_sidecar": _sidecar(road_path),
        },
        "cost": costs,
    }
    (PHASE / "cockpit_hi_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    _write_report(meta, score_hands(keyed, wheel))
    _save_rgb(DEBUG / "placement.png", _placement_preview(rgba, glass, placement))
    print(json.dumps({
        "cockpit": str(LIB / "cockpit_hi.png"),
        "sheet": str(LIB / "wheel_hands_rot_sheet_hi.png"),
        "frame": sheet_info["frame"],
        "wheel_center": meta["wheel_center"],
        "wheel_radius": meta["wheel_radius"],
        "mirrors": {
            "rear": meta["mirror_rect"],
            "left": meta["left_mirror_rect"],
            "right": meta["right_mirror_rect"],
        },
        "cost": costs,
    }, ensure_ascii=False, indent=2), flush=True)
    return meta


def _placement_preview(rgba: np.ndarray, glass: dict, placement: dict) -> np.ndarray:
    preview = _over_magenta(rgba)
    draw = ImageDraw.Draw(Image.fromarray(preview, "RGB"))
    image = Image.fromarray(preview, "RGB")
    draw = ImageDraw.Draw(image)
    cx, cy, radius = placement["cx"], placement["cy"], placement["radius"]
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), outline=(255, 220, 0), width=3)
    for key, color in (
        ("mirror_rect", (255, 80, 40)),
        ("left_mirror_rect", (40, 180, 255)),
        ("right_mirror_rect", (40, 255, 180)),
        ("windshield_bounds", (255, 255, 255)),
    ):
        rect = glass.get(key)
        if rect:
            x, y, w, h = rect
            draw.rectangle((x, y, x + w, y + h), outline=color, width=2)
    return np.asarray(image)


def _build_check(sheet: np.ndarray, info: dict, still: np.ndarray, placement: dict, glass: dict) -> np.ndarray:
    frame_w, frame_h = info["frame"]
    frames = [sheet[:, i * frame_w:(i + 1) * frame_w] for i in range(5)]
    radius = float(info["wheel_radius_in_frame"])
    cx = frame_w / 2.0
    cy = frame_h / 2.0
    zooms = []
    for index in (0, 2, 4):
        frame = frames[index]
        left = _crop_box(frame, cx - radius * 0.98, cy - radius * 0.08, 360)
        right = _crop_box(frame, cx + radius * 0.98, cy - radius * 0.08, 360)
        zooms.append((ANGLES[index], _over_magenta(left), _over_magenta(right)))
    zoom_h = 360
    row_w = sum(image.shape[1] for _angle, image, _right in zooms) + sum(image.shape[1] for _a, _l, image in zooms)
    # Lay frames across the top, shrunk only if absurdly wide, then native zooms.
    top_h = frame_h
    canvas_w = max(sheet.shape[1], 360 * 6)
    canvas_h = top_h + 28 + zoom_h + 28 + 320
    canvas = np.zeros((canvas_h, canvas_w, 3), np.uint8)
    canvas[:] = (18, 18, 20)
    image = Image.fromarray(canvas, "RGB")
    draw = ImageDraw.Draw(image)
    font = _font(22)
    x = 0
    for angle, frame in zip(ANGLES, frames):
        rgb = _over_magenta(frame)
        image.paste(Image.fromarray(rgb, "RGB"), (x, 24))
        draw.text((x + 8, 0), f"{angle:+.0f}°", fill=(255, 220, 80), font=font)
        x += frame_w
    y = top_h + 28
    x = 0
    for angle, left, right in zooms:
        image.paste(Image.fromarray(left, "RGB"), (x, y + 24))
        draw.text((x + 6, y), f"{angle:+.0f}° left grip 1:1", fill=(255, 220, 80), font=font)
        x += left.shape[1] + 8
        image.paste(Image.fromarray(right, "RGB"), (x, y + 24))
        draw.text((x + 6, y), f"{angle:+.0f}° right grip 1:1", fill=(255, 220, 80), font=font)
        x += right.shape[1] + 8
    cluster = _crop_box(still, placement["cx"], placement["cy"], 640)
    image.paste(Image.fromarray(cluster[..., :3], "RGB"), (0, y + zoom_h + 36))
    draw.text((8, y + zoom_h + 8), "still B wheel / gauges 640 crop", fill=(255, 220, 80), font=font)
    return np.asarray(image)


def _write_zooms(sheet: np.ndarray, info: dict, still: np.ndarray, placement: dict) -> None:
    frame_w = info["frame"][0]
    radius = float(info["wheel_radius_in_frame"])
    mid = sheet[:, 2 * frame_w:3 * frame_w]
    cx = frame_w / 2.0
    cy = info["frame"][1] / 2.0
    _save_rgb(PHASE / "zoom_left_grip.png", _over_magenta(_crop_box(mid, cx - radius * 0.98, cy - radius * 0.06, 420)))
    _save_rgb(PHASE / "zoom_right_grip.png", _over_magenta(_crop_box(mid, cx + radius * 0.98, cy - radius * 0.06, 420)))
    for index, tag in ((0, "m12"), (4, "p12")):
        frame = sheet[:, index * frame_w:(index + 1) * frame_w]
        _save_rgb(PHASE / f"zoom_left_grip_{tag}.png", _over_magenta(_crop_box(frame, cx - radius * 0.98, cy - radius * 0.06, 360)))
        _save_rgb(PHASE / f"zoom_right_grip_{tag}.png", _over_magenta(_crop_box(frame, cx + radius * 0.98, cy - radius * 0.06, 360)))
    _save_rgba(PHASE / "zoom_cluster.png", _crop_box(still, placement["cx"], placement["cy"], 560))


def _write_report(meta: dict, hands_score: dict) -> None:
    cost = meta["cost"]
    cockpit_side = meta["sources"]["cockpit_sidecar"]
    hands_side = meta["sources"]["hands_sidecar"]
    lines = [
        "# Phase 2A 写实驾驶舱与握盘双手",
        "",
        "## 交付",
        "",
        f"- 驾驶舱 `library/vehicles/offroad_suv/cockpit_hi.png`：{meta['size'][0]}×{meta['size'][1]} RGBA",
        f"- 五档握盘 `library/vehicles/offroad_suv/wheel_hands_rot_sheet_hi.png`：{meta['hands_sheet'][0]}×{meta['hands_sheet'][1]}，单帧 {meta['hands_frame'][0]}×{meta['hands_frame'][1]}",
        f"- 角度：{meta['hands_angles']}",
        f"- 定帧 `still_B_master.png`，检查图 `hands_5gears_check.png`",
        "",
        "## 坐标（1280×720 驾驶舱像素）",
        "",
        f"- `mirror_rect` 中央后视镜镜面：{meta['mirror_rect']}",
        f"- `left_mirror_rect`：{meta['left_mirror_rect']}",
        f"- `right_mirror_rect`：{meta['right_mirror_rect']}",
        f"- `wheel_center`：{meta['wheel_center']}",
        f"- `wheel_radius`：{meta['wheel_radius']}",
        f"- `windshield_bounds`：{meta['windshield_bounds']}",
        f"- 帧内轮心 / 半径：{meta['hands_wheel_center_in_frame']} / {meta['hands_wheel_radius_in_frame']:.1f}",
        "",
        "## 来源与花费",
        "",
        f"- 驾驶舱 Klein seed `{cockpit_side.get('seed')}`，{cockpit_side.get('size')}，缓存 {cockpit_side.get('cached')}，${cost['cockpit_usd']:.4f}",
        f"- 双手 Klein seed `{hands_side.get('seed')}`，{hands_side.get('size')}，缓存 {hands_side.get('cached')}，${cost['hands_usd']:.4f}",
        f"- 荒漠公路参考（SiliconFlow，不计入 fal）：${cost['road_usd']:.4f}",
        f"- 本任务 fal 台账合计：**${cost['task_usd']:.4f}**（上限 $0.30）",
        f"- 驾驶舱文件：`{meta['sources']['cockpit']}`",
        f"- 双手文件：`{meta['sources']['hands']}`",
        f"- 公路文件：`{meta['sources']['road']}`",
        "",
        "## 自动测量",
        "",
        f"- 绿幕占比 {meta.get('green_fraction')}",
        f"- 双手评分 {hands_score.get('score')}，皮肤像素 {hands_score.get('skin')}，问题 {hands_score.get('issues') or '无'}",
        "- 五档来自同一张母图绕轮心旋转，袖口在画面底部权重降为 0，因此不会换一只手。",
        "",
        "## 目视结论",
        "",
        "（看图后填写：手腕、虎口、拇指、轮缘、仪表、A 柱与路面视野。）",
        "",
    ]
    (PHASE / "cockpit_report.md").write_text("\n".join(lines), encoding="utf-8")


def _parse_seeds(text: str) -> list[int]:
    return [int(part) for part in text.split(",") if part.strip()]


def main() -> None:
    parser = argparse.ArgumentParser(description="Photoreal SUV cockpit and gripped-wheel sheet")
    parser.add_argument("command", choices=["generate", "assemble", "all"])
    parser.add_argument("--cockpit-seeds", default="91021,91022")
    parser.add_argument("--hands-seeds", default="91031,91032")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--erase-wheel", action="store_true")
    parser.add_argument("--edit-jacket", action="store_true")
    parser.add_argument("--cockpit", default="")
    parser.add_argument("--hands", default="")
    parser.add_argument("--only", choices=["cockpit", "hands", "road", "all"], default="all")
    args = parser.parse_args()
    PHASE.mkdir(parents=True, exist_ok=True)
    selection = _load_selection()
    if args.command in {"generate", "all"}:
        cockpit = selection.get("cockpit")
        hands = selection.get("hands")
        road = selection.get("road")
        if args.only in {"cockpit", "all"}:
            cockpit = str(generate_cockpit(_parse_seeds(args.cockpit_seeds), force=args.force, erase=args.erase_wheel))
        if args.only in {"hands", "all"}:
            hands = str(generate_hands(_parse_seeds(args.hands_seeds), force=args.force, edit_jacket=args.edit_jacket))
        if args.only in {"road", "all"}:
            road = str(generate_road(force=args.force))
        selection.update({
            "cockpit": str(cockpit),
            "hands": str(hands),
            "road": str(road),
            "overrides": selection.get("overrides") or {},
        })
        _selection_path().write_text(json.dumps(selection, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(
            f"selected cockpit={Path(str(cockpit)).name if cockpit else '-'} "
            f"hands={Path(str(hands)).name if hands else '-'} spent=${task_spent():.4f}",
            flush=True,
        )
    if args.command in {"assemble", "all"}:
        if args.cockpit:
            selection["cockpit"] = args.cockpit
        if args.hands:
            selection["hands"] = args.hands
        if "cockpit" not in selection or "hands" not in selection:
            raise RuntimeError("run generate first")
        if "road" not in selection:
            selection["road"] = str(generate_road(force=False))
        assemble(selection)


if __name__ == "__main__":
    main()
