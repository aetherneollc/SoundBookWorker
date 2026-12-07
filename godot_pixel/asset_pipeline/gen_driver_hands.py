#!/usr/bin/env python3
"""Photo-pixelized realistic bare driver hands + jacket forearms sheet generator.

Generates a high-resolution photographic reference of bare human hands gripping a
steering wheel on a chroma-key green screen via SiliconFlow Kolors, cleanly segments
and isolates the anatomically verified bare hand + matte charcoal jacket forearm,
and applies a 4x-supersampled 2-bone smooth skeletal warp to fit any car cockpit
steering wheel across steering angles (default -10°..+10°).

Car drivers do not wear gloves. ``style="bare_car"`` is the only supported style.
"""

from __future__ import annotations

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

from pixelize import MAX_COLORS, Palette, quantize  # noqa: E402
from providers import siliconflow_client  # noqa: E402

ROOT = PIPELINE.parent
CACHE = PIPELINE / ".cache" / "vehicles_v7"
LIBRARY = ROOT / "library" / "vehicles"
DEBUG = ROOT / "output" / "vehicle_debug"

# Bare-hand cache names. The old glove master stays at driver_hands_master_raw.png.
MASTER_RAW_PATH = CACHE / "driver_hands_bare_master_raw.png"
MASTER_CUTOUT_PATH = CACHE / "driver_hands_bare_left_cutout.png"
STAGE7_M0 = ROOT / "output" / "stage7" / "m0"

# Kolors seed 1103: two smooth bare warm-medium East Asian hands in compact
# closed driving fists on a uniform flat green screen (no wheel slicing the
# palm, no gloves, no jewelry/tattoos, clean matte dark charcoal cotton jacket
# cuffs right at the wrists). The right hand (x >= 512) has clean 5-digit
# anatomy (inner-left thumb + 4 curled fingers) and is horizontally mirrored
# into the canonical left-hand asset.
MASTER_SEED = 1103
MASTER_STEPS = 24
MASTER_GUIDANCE = 8.0
MASTER_PROMPT = (
    "第一人称驾驶视角棚拍照片，纯平#00FF00纯绿幕背景，画面中没有方向盘也没有任何物品。"
    "一双不戴手套的人类裸手从画面左下角和右下角伸出，两只手都紧紧握成实心的驾车握拳姿势"
    "（手背和圆润指节朝向镜头，四根手指完全向内卷曲紧握成拳，看不到手掌心）。"
    "大拇指自然紧贴在食指内侧上方扣合，像抓握方向盘九点钟和三点钟位置一样紧凑实心，没有任何缝隙。"
    "年轻光滑的自然东亚暖色中等肤色，细腻柔和的皮肤和指节立体过渡，无明显青筋、无手毛、无手表无戒指无纹身。"
    "双臂穿着哑光深炭灰色纯棉休闲夹克长袖，平整简洁的深炭灰袖口紧贴手腕（只露出一小段干净手腕），"
    "深炭灰色外套衣袖自然斜向延伸出画面左下角和右下角。柔和均匀棚拍漫射软光，无生硬阴影，锐利实拍，对称。 "
    "First-person POV studio photo on solid flat #00FF00 green screen, no objects. Two bare human hands "
    "extending from bottom corners, both hands tightly clenched into compact closed driving fists as if "
    "gripping an invisible steering wheel at 9 and 3 oclock. Dorsal back-of-hand view facing camera, all "
    "four fingers tightly curled inward into closed fists, thumbs tucked smoothly along the inner-top "
    "side of the index knuckles with zero gap. Smooth youthful warm natural medium East Asian skin, soft "
    "diffused even studio lighting with gentle knuckle shading, no prominent veins, no arm hair, matte "
    "dark charcoal casual cotton jacket long sleeves with clean simple cuffs sitting close to the wrists "
    "extending to bottom corners, no gloves, no jewelry."
)
MASTER_NEGATIVE = (
    "open hand, open palm, flat hand, straight fingers, splayed fingers, spread fingers, waving, pointing, "
    "gloves, leather gloves, fingerless gloves, watch, bracelet, ring, jewelry, tattoo, "
    "bulging veins, prominent veins, veiny hands, hairy arms, hairy wrists, arm hair, elderly, wrinkled, "
    "white sleeves, white shirt, sweater, steering wheel, stick, pole, object, weapon, "
    "harsh shadow, strong contrast, overexposed, blazer buttons, suit buttons, "
    "face, head, hair, portrait, person, torso, extra fingers, deformed, cartoon, anime, blurry, text, watermark"
)
OUTLINE_RGB = (18, 22, 32)

# Screen angles (y-down, 0° = 3 o'clock): 9:15 and 2:45 on the rim.
HAND_GRIP_DEG = (190.0, -10.0)
SUPERSAMPLE = 4


# ---------------------------------------------------------------------------
# Reference generation & bare-skin chroma segmentation
# ---------------------------------------------------------------------------

def _ensure_master_raw(force_regen: bool = False, style: str = "bare_car") -> Path:
    if style != "bare_car":
        raise ValueError(f"unsupported driver hand style: {style}")
    CACHE.mkdir(parents=True, exist_ok=True)
    need_gen = force_regen or not MASTER_RAW_PATH.is_file()
    if not need_gen:
        sidecar = siliconflow_client.read_sidecar(MASTER_RAW_PATH)
        if (
            sidecar.get("seed") != MASTER_SEED
            or sidecar.get("prompt") != MASTER_PROMPT
            or sidecar.get("negative") != MASTER_NEGATIVE
        ):
            need_gen = True
    if need_gen:
        siliconflow_client.kolors(
            MASTER_PROMPT,
            negative=MASTER_NEGATIVE,
            size=(1024, 1024),
            seed=MASTER_SEED,
            steps=MASTER_STEPS,
            guidance=MASTER_GUIDANCE,
            out=MASTER_RAW_PATH,
        )
    return MASTER_RAW_PATH


def _fill_enclosed(fg: np.ndarray, limit: int = 8000) -> np.ndarray:
    """Fill small internal holes that do not touch the frame border."""
    inv = (~fg).astype(np.uint8)
    n_i, lbl_i, st_i, _ = cv2.connectedComponentsWithStats(inv)
    border = set(np.unique(np.concatenate([
        lbl_i[0, :], lbl_i[-1, :], lbl_i[:, 0], lbl_i[:, -1],
    ]))) - {0}
    for idx in range(1, n_i):
        if idx in border or int(st_i[idx, cv2.CC_STAT_AREA]) >= limit:
            continue
        fg = fg | (lbl_i == idx)
    return fg


def _segment_left_arm_rgba(raw_path: Path) -> tuple[np.ndarray, dict[str, tuple[float, float] | float]]:
    """Extract a solid bare human left hand + matte dark charcoal sleeve as RGBA.

    Uses pure chroma-green keying on the wheel-free Kolors reference (seed 1103):
    the anatomically accurate right hand (``x >= W//2``, inner-left thumb + 4
    tightly curled fingers) is horizontally mirrored into the canonical left
    hand (inner-right thumb + 4 curled fingers wrapping outward). Because no
    steering wheel cuts through the fingers, the silhouette stays completely
    solid and compact with zero fork/split defect.

    Returns ``(rgba, keypoints)`` where ``keypoints`` holds ``grip``, ``wrist``,
    ``elbow``, ``top``, and ``hand_w`` in pixel coordinates of the cropped buffer.
    """
    with Image.open(raw_path) as im:
        rgb = np.asarray(im.convert("RGB"))

    W = rgb.shape[1]
    # Take the anatomically clean right hand (x >= W//2) and mirror to canonical LEFT hand.
    sub = rgb[:, W // 2:].copy()[:, ::-1, :].copy()
    h, w = sub.shape[:2]
    hsv = cv2.cvtColor(sub, cv2.COLOR_RGB2HSV)
    hue, sat, val = [hsv[..., i].astype(np.int16) for i in range(3)]
    f = sub.astype(np.float32)
    r, g, b = f[..., 0], f[..., 1], f[..., 2]

    # Pure uniform chroma-green backdrop (accepts both pure #00FF00 and studio sage green).
    green = (
        (hue >= 34) & (hue <= 96) & (sat >= 24)
        & (g > r + 8.0) & (g > b + 4.0) & (val > 25)
    )
    green |= (
        (hue >= 36) & (hue <= 92) & (sat >= 42)
        & (g > r + 4.0) & (g > b + 2.0) & (val > 15)
    )
    fg = ~green

    n_fg, lbl_fg, st_fg, _ = cv2.connectedComponentsWithStats(fg.astype(np.uint8))
    if n_fg <= 1:
        raise RuntimeError("failed to segment bare driver arm from master photo")
    best_fg = 1 + int(np.argmax(st_fg[1:, cv2.CC_STAT_AREA]))
    fg = lbl_fg == best_fg
    fg = _fill_enclosed(fg, limit=8000)
    fg = cv2.morphologyEx(fg.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8)) > 0

    # Thorough green-screen despill on the perimeter and subtle bounce suppression.
    out_rgb = sub.copy()
    edge_band = fg & (cv2.dilate((~fg).astype(np.uint8), np.ones((11, 11), np.uint8)) > 0)
    spill = (edge_band & (g > np.maximum(r, b))) | (fg & (g > np.maximum(r, b) + 3.0))
    out_rgb[spill, 1] = np.maximum(r, b)[spill].astype(np.uint8)
    sleeve_edge = edge_band & (val < 115) & (out_rgb[..., 1].astype(np.float32) > out_rgb[..., 0].astype(np.float32) + 2.0)
    out_rgb[sleeve_edge, 1] = np.minimum(
        out_rgb[sleeve_edge, 1],
        np.maximum(out_rgb[sleeve_edge, 0], out_rgb[sleeve_edge, 2]),
    )

    dist_in = cv2.distanceTransform(fg.astype(np.uint8), cv2.DIST_L2, 3)
    alpha_u8 = np.clip(np.round(np.minimum(dist_in / 1.5, 1.0) * 255.0), 0, 255).astype(np.uint8)
    alpha_u8[~fg] = 0

    ys_fg, xs_fg = np.nonzero(fg)
    if len(ys_fg) == 0:
        raise RuntimeError("bare hand mask vanished during cleanup")
    pad = 4
    y0 = max(0, int(ys_fg.min()) - pad)
    y1 = min(h, int(ys_fg.max()) + pad + 1)
    x0 = max(0, int(xs_fg.min()) - pad)
    x1 = min(w, int(xs_fg.max()) + pad + 1)
    crop_rgb = out_rgb[y0:y1, x0:x1]
    crop_fg = fg[y0:y1, x0:x1]
    rgba = np.zeros((crop_rgb.shape[0], crop_rgb.shape[1], 4), np.uint8)
    rgba[..., :3] = crop_rgb
    rgba[..., 3] = alpha_u8[y0:y1, x0:x1]

    # Keypoints: grip center across upper curled fist, wrist at sleeve cuff, elbow near bottom.
    ch, cw = crop_fg.shape
    cyy, cxx = np.mgrid[0:ch, 0:cw]
    cr = crop_rgb[..., 0].astype(np.int16)
    cb = crop_rgb[..., 2].astype(np.int16)
    skin_c = crop_fg & (cr > cb + 18) & (cr > 85)
    if int(skin_c.sum()) < 500:
        skin_c = crop_fg & (cyy < int(ch * 0.50))
    ys_s = np.nonzero(skin_c)[0]
    y_top = int(ys_s.min())
    y_cuff = int(np.percentile(ys_s, 97))
    hand_h = max(20, y_cuff - y_top)

    # Rim centerline passes under the curled knuckles & thumb (~38% down from top of fist to cuff).
    y_grip = float(y_top + hand_h * 0.38)
    grip_band = skin_c & (np.abs(cyy - y_grip) <= max(10.0, hand_h * 0.14))
    x_grip = float(np.median(cxx[grip_band])) if grip_band.any() else float(np.median(cxx[skin_c]))

    y_wrist = int(np.clip(y_cuff, 0, ch - 1))
    wrist_cols = np.nonzero(crop_fg[max(0, y_wrist - 6):min(ch, y_wrist + 7)])[1]
    x_wrist = float(np.median(wrist_cols)) if len(wrist_cols) else x_grip

    fg_ys = np.nonzero(crop_fg)[0]
    y_elbow = int(np.clip(round(float(np.percentile(fg_ys, 97))), 0, ch - 1))
    elbow_cols = np.nonzero(crop_fg[max(0, y_elbow - 6):min(ch, y_elbow + 7)])[1]
    x_elbow = float(np.median(elbow_cols)) if len(elbow_cols) else x_wrist

    knuckle_cols = np.nonzero(skin_c & (cyy <= y_top + hand_h * 0.55))[1]
    hand_w = float(np.percentile(knuckle_cols, 97) - np.percentile(knuckle_cols, 3)) if len(knuckle_cols) else 200.0
    top_cols = np.nonzero(crop_fg[y_top:min(ch, y_top + 16)])[1]
    x_top = float(np.median(top_cols)) if len(top_cols) else x_grip

    keypoints: dict[str, tuple[float, float] | float] = {
        "grip": (x_grip, y_grip),
        "wrist": (x_wrist, float(y_wrist)),
        "elbow": (x_elbow, float(y_elbow)),
        "top": (x_top, float(y_top)),
        "hand_w": hand_w,
    }
    return rgba, keypoints


_CACHED_ARM: tuple[np.ndarray, dict[str, tuple[float, float] | float]] | None = None


def _denoise_cutout(rgba: np.ndarray, y_wrist: float | None = None) -> np.ndarray:
    """Edge-preserving smooth + macro studio fill light on bare skin for crisp pixel-art planes."""
    rgb = rgba[..., :3]
    alpha = rgba[..., 3]
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    hole = np.where(alpha == 0, 255, 0).astype(np.uint8)
    if int(hole.sum()) and int((alpha > 0).sum()):
        bgr = cv2.inpaint(bgr, hole, 3, cv2.INPAINT_TELEA)
    # Two-pass bilateral smoothing turns fabric weave & skin micro-texture into sculptural planes.
    smooth = cv2.bilateralFilter(bgr, 9, 44, 14)
    smooth = cv2.bilateralFilter(smooth, 9, 32, 10)
    rgb_f = cv2.cvtColor(smooth, cv2.COLOR_BGR2RGB).astype(np.float32)

    # Macro-illumination warm studio bounce light across the ENTIRE bare hand above the sleeve cuff.
    # Uses a wide mask-normalized Gaussian to equalize Kolors's harsh side shadow on the back of the
    # hand while 100% preserving local knuckle highlights and inter-finger creases.
    ch, cw = alpha.shape
    opaque = (alpha > 0).astype(np.float32)
    yy = np.arange(ch, dtype=np.float32)[:, None]
    if y_wrist is None:
        r_c, b_c = rgb_f[..., 0], rgb_f[..., 2]
        ys_s = np.nonzero((alpha > 0) & (r_c > b_c + 18.0) & (r_c > 85.0))[0]
        y_cut = float(np.percentile(ys_s, 97)) if len(ys_s) else float(ch) * 0.45
    else:
        y_cut = float(y_wrist)

    # Smooth transition strictly at the wrist-to-cuff line so dark sleeve fabric is untouched.
    hand_zone = np.clip((y_cut - 2.0 - yy) / 8.0, 0.0, 1.0) * opaque
    luma = 0.299 * rgb_f[..., 0] + 0.587 * rgb_f[..., 1] + 0.114 * rgb_f[..., 2]
    num = cv2.GaussianBlur(luma * hand_zone, (0, 0), 26.0)
    den = cv2.GaussianBlur(hand_zone, (0, 0), 26.0)
    luma_macro = num / np.maximum(den, 1e-4)

    # Soft studio fill bounce proportional to macro shadow deficit (bright knuckles stay untouched).
    deficit = np.clip((174.0 - luma_macro) / 174.0, 0.0, 1.0)
    local_detail = np.clip(luma / np.maximum(luma_macro, 20.0), 0.58, 1.32)
    bounce_rgb = np.array([196.0, 154.0, 118.0], dtype=np.float32)[None, None, :] * local_detail[..., None]
    fill_w = (0.76 * deficit * hand_zone)[..., None]
    rgb_f = rgb_f * (1.0 - fill_w) + bounce_rgb * fill_w

    # Gently roll off extreme highlight clipping on top knuckles so pixel bands stay smooth.
    luma2 = 0.299 * rgb_f[..., 0] + 0.587 * rgb_f[..., 1] + 0.114 * rgb_f[..., 2]
    hi_scale = np.where(luma2 > 224.0, (224.0 + (luma2 - 224.0) * 0.45) / np.maximum(luma2, 1.0), 1.0)
    rgb_f = np.clip(rgb_f * (1.0 - hand_zone[..., None] + hand_zone[..., None] * hi_scale[..., None]), 0.0, 255.0)

    out = rgba.copy()
    out[..., :3] = np.clip(np.round(rgb_f), 0, 255).astype(np.uint8)
    out[alpha == 0, :3] = 0
    return out


def _load_left_arm_asset(
    force_regen: bool = False,
    style: str = "bare_car",
) -> tuple[np.ndarray, dict[str, tuple[float, float] | float]]:
    global _CACHED_ARM
    if style != "bare_car":
        raise ValueError(f"unsupported driver hand style: {style}")
    if _CACHED_ARM is not None and not force_regen:
        return _CACHED_ARM
    raw_path = _ensure_master_raw(force_regen=force_regen, style=style)
    rgba, kpts = _segment_left_arm_rgba(raw_path)
    rgba = _denoise_cutout(rgba, y_wrist=float(kpts["wrist"][1]))
    Image.fromarray(rgba, "RGBA").save(MASTER_CUTOUT_PATH)
    _CACHED_ARM = (rgba, kpts)
    return rgba, kpts


# ---------------------------------------------------------------------------
# Color-temperature / lighting harmonization & palette extension
# ---------------------------------------------------------------------------

def _cabin_lighting_profile(cockpit_rgb_hint: np.ndarray | None, pal: Palette) -> dict[str, np.ndarray | float]:
    """Infer cabin ambient tint and exposure from cockpit pixels or palette."""
    if cockpit_rgb_hint is not None and cockpit_rgb_hint.size >= 30:
        arr = cockpit_rgb_hint.reshape(-1, 3).astype(np.float32)
        luma = 0.299 * arr[:, 0] + 0.587 * arr[:, 1] + 0.114 * arr[:, 2]
        mid = arr[(luma > 28.0) & (luma < 210.0)]
        sample = mid if len(mid) >= 20 else arr
    else:
        sample = pal._rgb.astype(np.float32)
        luma = 0.299 * sample[:, 0] + 0.587 * sample[:, 1] + 0.114 * sample[:, 2]
        mid = sample[(luma > 25.0) & (luma < 220.0)]
        if len(mid) >= 8:
            sample = mid

    mean_rgb = sample.mean(axis=0)
    mean_luma = float(0.299 * mean_rgb[0] + 0.587 * mean_rgb[1] + 0.114 * mean_rgb[2])
    norm_rgb = mean_rgb / max(mean_luma, 1.0)
    warmth = float(norm_rgb[0] - norm_rgb[2])

    # Cool dark cabin (e.g. jdm_coupe) vs warm sunlit cabin (e.g. offroad_suv).
    if warmth <= 0.06:
        tint = np.array([0.95, 0.96, 1.00], dtype=np.float32)
        exposure = float(np.clip(0.92 + (mean_luma - 70.0) / 420.0, 0.86, 1.00))
        sat_scale = 0.88
    else:
        tint = np.array([1.03, 1.00, 0.94], dtype=np.float32)
        exposure = float(np.clip(0.98 + (mean_luma - 90.0) / 380.0, 0.92, 1.08))
        sat_scale = 0.93

    return {
        "tint": tint,
        "exposure": exposure,
        "sat_scale": sat_scale,
        "warmth": warmth,
        "mean_luma": mean_luma,
    }


def _apply_cabin_grading(
    rgba_f: np.ndarray,
    profile: dict[str, np.ndarray | float],
    side: str,
    y_top: float,
    y_bot: float,
) -> np.ndarray:
    """Apply subtle cockpit color-temperature matching & vertical cabin shading."""
    out = rgba_f.copy()
    rgb = out[..., :3]
    luma = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]

    sat_scale = float(profile["sat_scale"])
    rgb = luma[..., None] + (rgb - luma[..., None]) * sat_scale

    tint = profile["tint"]
    exposure = float(profile["exposure"])
    side_gain = 1.03 if side == "right" else 0.97

    h = out.shape[0]
    yy = np.arange(h, dtype=np.float32)[:, None]
    t = np.clip((yy - y_top) / max(1.0, y_bot - y_top), 0.0, 1.0)
    # Windshield light on top knuckles (+10%), subtle footwell falloff toward bottom (-15%).
    vert_shade = (1.10 - 0.25 * (t ** 1.15))[..., None]

    rgb = rgb * tint[None, None, :] * (exposure * side_gain) * vert_shade
    # Mild contrast punch so knuckle planes and sleeve folds stay readable at 320x180.
    rgb = np.clip((rgb - 122.0) * 1.05 + 122.0, 0.0, 255.0)
    out[..., :3] = rgb
    return out


def _extend_palette_adaptive(pal: Palette, images: list[Image.Image], extra_colors: int = 48) -> Palette:
    """Merge an adaptive MEDIANCUT palette of the rendered hands into ``pal``."""
    samples = []
    for im in images:
        arr = np.asarray(im.convert("RGBA"))
        mask = arr[..., 3] >= 128
        if mask.any():
            samples.append(arr[mask, :3])
    if not samples:
        return pal

    pixels = np.concatenate(samples, axis=0)
    n = len(pixels)
    w = min(n, 256)
    h = (n + w - 1) // w
    pad = np.zeros((h * w, 3), dtype=np.uint8)
    pad[:n] = pixels
    pad[n:] = pixels[: (h * w - n)]
    strip = Image.fromarray(pad.reshape(h, w, 3), "RGB")

    room = max(0, MAX_COLORS - len(pal))
    want = min(extra_colors, room)
    if want < 4:
        return pal

    q = strip.quantize(colors=want, method=Image.Quantize.MEDIANCUT)
    raw = q.getpalette() or []

    colors = list(pal.hex_colors)
    seen = {c.lower() for c in colors}
    for i in range(0, min(len(raw), want * 3), 3):
        hx = "#%02x%02x%02x" % (raw[i], raw[i + 1], raw[i + 2])
        if hx.lower() not in seen and len(colors) < MAX_COLORS:
            seen.add(hx.lower())
            colors.append(hx)
    return Palette(pal.name + "_hands", colors, roles=dict(pal.roles))


# ---------------------------------------------------------------------------
# 2-Bone smooth skeletal warp (4x supersampled)
# ---------------------------------------------------------------------------

def _smoothstep(edge0: float, edge1: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - edge0) / max(1e-6, edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _ellipse_point(cx: float, cy: float, ax: float, ay: float, deg: float) -> tuple[float, float]:
    t = math.radians(deg)
    return cx + ax * math.cos(t), cy + ay * math.sin(t)


def _warp_arm_2bone(
    src_rgba: np.ndarray,
    src_kpts: dict[str, tuple[float, float] | float],
    t_grip: tuple[float, float],
    t_wrist: tuple[float, float],
    t_elbow: tuple[float, float],
    hand_scale: float,
    out_hw: tuple[int, int],
    *,
    is_right: bool = False,
    sleeve_widen: float = 0.14,
) -> np.ndarray:
    """Inverse-map a photographic bare hand + forearm using 2-bone smooth skinning."""
    H, W = out_hw

    p_grip = np.array(src_kpts["grip"], dtype=np.float32)
    p_wrist = np.array(src_kpts["wrist"], dtype=np.float32)
    p_elbow = np.array(src_kpts["elbow"], dtype=np.float32)

    tg = np.array(t_grip, dtype=np.float32)
    tw = np.array(t_wrist, dtype=np.float32)
    te = np.array(t_elbow, dtype=np.float32)

    sign = -1.0 if is_right else 1.0

    # Source bone frames
    vh_src = p_grip - p_wrist
    lh_src = float(np.linalg.norm(vh_src)) or 1.0
    uh_src = vh_src / lh_src
    nh_src = np.array([-uh_src[1] * sign, uh_src[0] * sign], dtype=np.float32)

    vf_src = p_elbow - p_wrist
    lf_src = float(np.linalg.norm(vf_src)) or 1.0
    uf_src = vf_src / lf_src
    nf_src = np.array([uf_src[1] * sign, -uf_src[0] * sign], dtype=np.float32)

    # Target bone frames
    vh_tgt = tg - tw
    lh_tgt = float(np.linalg.norm(vh_tgt)) or 1.0
    uh_tgt = vh_tgt / lh_tgt
    nh_tgt = np.array([-uh_tgt[1] * sign, uh_tgt[0] * sign], dtype=np.float32)

    vf_tgt = te - tw
    lf_tgt = float(np.linalg.norm(vf_tgt)) or 1.0
    uf_tgt = vf_tgt / lf_tgt
    nf_tgt = np.array([uf_tgt[1] * sign, -uf_tgt[0] * sign], dtype=np.float32)

    # Tight ROI in target canvas
    max_r = max(lh_tgt, lf_tgt) * 1.5 + 80.0
    pts = np.stack([tg, tw, te], axis=0)
    bx0 = max(0, int(math.floor(float(pts[:, 0].min()) - max_r * 0.6)))
    bx1 = min(W, int(math.ceil(float(pts[:, 0].max()) + max_r * 0.6)))
    by0 = max(0, int(math.floor(float(pts[:, 1].min()) - lh_tgt * 1.4)))
    by1 = min(H, int(math.ceil(float(pts[:, 1].max()) + 32.0)))

    out = np.zeros((H, W, 4), dtype=np.float32)
    if bx1 <= bx0 or by1 <= by0:
        return out

    yy, xx = np.mgrid[by0:by1, bx0:bx1].astype(np.float32)
    dx = xx - tw[0]
    dy = yy - tw[1]

    # Bone 1 (hand): rigid similarity transform at hand_scale
    s1 = (dx * uh_tgt[0] + dy * uh_tgt[1]) / hand_scale
    t1 = (dx * nh_tgt[0] + dy * nh_tgt[1]) / hand_scale
    x1 = p_wrist[0] + s1 * uh_src[0] + t1 * nh_src[0]
    y1 = p_wrist[1] + s1 * uh_src[1] + t1 * nh_src[1]

    # Bone 2 (forearm sleeve): smooth stretch along sleeve axis + natural perspective widening
    tau = (dx * uf_tgt[0] + dy * uf_tgt[1]) / lf_tgt
    s2 = tau * lf_src
    w_scale = hand_scale * (1.0 + sleeve_widen * np.clip(tau, 0.0, 1.35))
    t2 = (dx * nf_tgt[0] + dy * nf_tgt[1]) / w_scale
    x2 = p_wrist[0] + s2 * uf_src[0] + t2 * nf_src[0]
    y2 = p_wrist[1] + s2 * uf_src[1] + t2 * nf_src[1]

    # Tighter C1 blend right across the dark knit cuff so neither the glove strap nor sleeve distorts
    bisect = uh_tgt - uf_tgt
    bn = float(np.linalg.norm(bisect)) or 1.0
    bisect /= bn
    proj = dx * bisect[0] + dy * bisect[1]
    band = max(4.0, lh_tgt * 0.16)
    w_hand = _smoothstep(-band, band, proj)

    map_x = (w_hand * x1 + (1.0 - w_hand) * x2).astype(np.float32)
    map_y = (w_hand * y1 + (1.0 - w_hand) * y2).astype(np.float32)

    src_f = src_rgba.astype(np.float32)
    a_src = src_f[..., 3:4] / 255.0
    premul = np.concatenate([src_f[..., :3] * a_src, src_f[..., 3:4]], axis=-1)

    warped = cv2.remap(
        premul,
        map_x,
        map_y,
        interpolation=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0.0, 0.0, 0.0, 0.0),
    )

    wa = warped[..., 3:4] / 255.0
    safe = np.where(wa > 1e-4, wa, 1.0)
    warped[..., :3] = np.clip(warped[..., :3] / safe, 0.0, 255.0)
    warped[..., 3] = np.clip(warped[..., 3], 0.0, 255.0)
    warped[warped[..., 3] < 1.0, :3] = 0.0

    out[by0:by1, bx0:bx1] = warped
    return out


def _alpha_over(dst: np.ndarray, src: np.ndarray) -> np.ndarray:
    """Porter-Duff source-over composite for float32 RGBA (0..255)."""
    sa = src[..., 3:4] / 255.0
    da = dst[..., 3:4] / 255.0
    oa = sa + da * (1.0 - sa)
    safe = np.where(oa > 1e-5, oa, 1.0)
    out = np.zeros_like(dst)
    out[..., :3] = (src[..., :3] * sa + dst[..., :3] * da * (1.0 - sa)) / safe
    out[..., 3:4] = oa * 255.0
    return out


def _downsample_premul(hi_rgba: np.ndarray, out_size: tuple[int, int], alpha_cut: float = 0.42) -> np.ndarray:
    """Premultiplied area downsample from 4x supersampled float32 RGBA to binary-alpha uint8 RGBA."""
    a = hi_rgba[..., 3:4] / 255.0
    premul = np.concatenate([hi_rgba[..., :3] * a, a], axis=-1).astype(np.float32)
    small = cv2.resize(premul, out_size, interpolation=cv2.INTER_AREA)
    sa = small[..., 3]
    safe = np.where(sa > 1e-5, sa, 1.0)
    rgb = np.clip(np.round(small[..., :3] / safe[..., None]), 0, 255).astype(np.uint8)
    out = np.zeros((out_size[1], out_size[0], 4), dtype=np.uint8)
    out[..., :3] = rgb
    out[..., 3] = np.where(sa >= alpha_cut, 255, 0)
    return out


def _pack_centered_sheet(
    frames: list[Image.Image],
    center: list[int] | tuple[int, int],
    out_h: int = 180,
) -> tuple[Image.Image, list[int]]:
    """Pack centered frames using the exact ``gen_vehicles._pack_centered_sheet`` contract."""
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
    half_h = max(half_h, (out_h - 1) - wy + 2)
    half_w = max(half_w, 8)
    cw, ch = 2 * half_w, 2 * half_h
    sheet = Image.new("RGBA", (cw * len(frames), ch), (0, 0, 0, 0))
    for i, fr in enumerate(frames):
        cell = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        ox, oy = wx - cw // 2, wy - ch // 2
        src = fr.crop((max(0, ox), max(0, oy), min(fr.width, ox + cw), min(fr.height, oy + ch)))
        cell.paste(src, (max(0, ox) - ox, max(0, oy) - oy))
        # Extend bottom sleeve row 2px past y=out_h-1 so ±1..2px cabin vibration never exposes a gap.
        bot_row_cell = (out_h - 1) - oy
        if 0 <= bot_row_cell < ch - 1:
            cell_arr = np.asarray(cell).copy()
            # Sleeve continues through any padding below the frame so a taller
            # cell does not end in a transparent gap under the cuff.
            for extra_y in range(bot_row_cell + 1, ch):
                cell_arr[extra_y] = cell_arr[bot_row_cell]
            cell = Image.fromarray(cell_arr, "RGBA")
        sheet.paste(cell, (i * cw, 0))
    return sheet, [cw, ch]


def _crisp_pixel_hand(rgba: np.ndarray, outline: tuple[int, int, int] = OUTLINE_RGB) -> np.ndarray:
    """Cluster shading into crisp tonal bands and apply a subtle 1px outer contour."""
    out = rgba.copy()
    opaque = out[..., 3] == 255
    if not opaque.any():
        return out
    rgb = out[..., :3].astype(np.int16)
    spill = opaque & (rgb[..., 1] > rgb[..., 0] + 6) & (rgb[..., 1] > rgb[..., 2] + 3)
    rgb[spill, 1] = np.maximum(rgb[..., 0], rgb[..., 2])[spill]
    f = rgb.astype(np.float32)
    luma = 0.299 * f[..., 0] + 0.587 * f[..., 1] + 0.114 * f[..., 2]
    bands = np.array([30, 50, 74, 102, 132, 162, 190, 214, 234], dtype=np.float32)
    snapped = bands[np.abs(luma[..., None] - bands).argmin(axis=-1)]
    target_luma = luma * 0.30 + snapped * 0.70
    f = np.clip(f * (target_luma / np.maximum(luma, 1.0))[..., None], 0, 255)
    eroded = cv2.erode(opaque.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    edge = opaque & ~eroded
    ol = np.array(outline, dtype=np.float32)
    f[edge] = f[edge] * 0.45 + ol * 0.55
    out[..., :3] = np.clip(np.round(f), 0, 255).astype(np.uint8)
    out[~opaque, :3] = 0
    return out


# ---------------------------------------------------------------------------
# True 3-layer rim-wrapping pixel hand + wheel compositor (Stage 7 Repair R1-B)
# ---------------------------------------------------------------------------

def _rgba_u8(r: float, g: float, b: float, a: int = 255) -> tuple[int, int, int, int]:
    return (
        int(max(0, min(255, round(r)))),
        int(max(0, min(255, round(g)))),
        int(max(0, min(255, round(b)))),
        int(a),
    )


def _hand_ramps(profile: dict) -> dict[str, tuple[int, int, int, int]]:
    """Cabin-lit warm natural bare skin + matte dark charcoal sleeve ramps."""
    w_warm = float(profile.get("warmth", 0.0))
    luma = float(profile.get("luma", 110.0))
    gain = float(np.clip(0.86 + (luma - 80.0) * 0.0018, 0.80, 1.06))
    r_shift = 1.0 + 0.06 * w_warm
    b_shift = 1.0 - 0.08 * w_warm

    def sk(r: float, g: float, b: float) -> tuple[int, int, int, int]:
        return _rgba_u8(r * gain * r_shift, g * gain, b * gain * b_shift, 255)

    return {
        "ink": (18, 16, 26, 255),
        "skin_hi": sk(238, 192, 152),
        "skin_mid": sk(208, 154, 114),
        "skin_lo": sk(164, 112, 78),
        "skin_crease": sk(98, 58, 38),
        "skin_far": sk(116, 74, 52),
        "sleeve_hi": _rgba_u8(84 * gain, 88 * gain, 98 * gain, 255),
        "sleeve_mid": _rgba_u8(54 * gain, 58 * gain, 66 * gain, 255),
        "sleeve_lo": _rgba_u8(32 * gain, 36 * gain, 44 * gain, 255),
    }


def _capsule_poly(
    p0: tuple[float, float],
    p1: tuple[float, float],
    r0: float,
    r1: float,
    steps: int = 12,
) -> list[tuple[float, float]]:
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    base = math.atan2(dy, dx)
    pts: list[tuple[float, float]] = []
    for i in range(steps + 1):
        a = base + math.pi * 0.5 + math.pi * (i / steps)
        pts.append((p0[0] + math.cos(a) * r0, p0[1] + math.sin(a) * r0))
    for i in range(steps + 1):
        a = base - math.pi * 0.5 + math.pi * (i / steps)
        pts.append((p1[0] + math.cos(a) * r1, p1[1] + math.sin(a) * r1))
    return pts


def _draw_wrapped_hand_pair_hi(
    cx: float,
    cy: float,
    ox_px: float,
    oy_px: float,
    ix_px: float,
    iy_px: float,
    ang_deg: float,
    out_w: int,
    out_h: int,
    ramps: dict[str, tuple[int, int, int, int]],
    *,
    ss: int = SUPERSAMPLE,
) -> tuple[np.ndarray, np.ndarray, list[tuple[float, float]]]:
    """Draw layered bare hands wrapping an elliptical steering wheel at 4x supersample.

    Returns ``(back_hi_rgba, front_hi_rgba, grip_contacts_px)`` where:
    - ``back_hi_rgba`` is the curled fingers and palm pad BEHIND the rim
    - ``front_hi_rgba`` is the dorsal hand, thumb, bare wrist and sleeve IN FRONT of the rim
    The rim stays visible through the thumb web. Fingers stay curled; the palm is not opened.
    Forearms enter from below, outboard of each grip, the way the driver's elbows sit.
    """
    hi_w, hi_h = out_w * ss, out_h * ss
    back_im = Image.new("RGBA", (hi_w, hi_h), (0, 0, 0, 0))
    front_im = Image.new("RGBA", (hi_w, hi_h), (0, 0, 0, 0))
    db = ImageDraw.Draw(back_im)
    df = ImageDraw.Draw(front_im)

    rx = 0.5 * (ox_px + ix_px)
    ry = 0.5 * (oy_px + iy_px)
    rim_t = max(4.8, 0.5 * ((ox_px - ix_px) + (oy_px - iy_px)))
    f_scale = float(np.clip(rim_t / 6.4, 0.88, 1.28))

    ink = ramps["ink"]
    sk_hi = ramps["skin_hi"]
    sk_mid = ramps["skin_mid"]
    sk_lo = ramps["skin_lo"]
    sk_cr = ramps["skin_crease"]
    sk_far = ramps["skin_far"]
    sl_hi = ramps["sleeve_hi"]
    sl_mid = ramps["sleeve_mid"]
    sl_lo = ramps["sleeve_lo"]

    # 9 o'clock and 3 o'clock, shifted with the wheel. Thumbs point toward 12.
    grip_degs = (186.0 + ang_deg, -6.0 + ang_deg)
    contacts: list[tuple[float, float]] = []

    def _keep_out_of_hole(px: float, py: float) -> tuple[float, float]:
        hn = math.hypot((px - cx) / max(ix_px, 1.0), (py - cy) / max(iy_px, 1.0))
        if 1e-4 < hn < 0.93:
            push = 0.93 / hn
            return cx + (px - cx) * push, cy + (py - cy) * push
        return px, py

    for side_idx, g_deg in enumerate(grip_degs):
        is_right = side_idx == 1
        rad = math.radians(g_deg)
        gx = cx + rx * math.cos(rad)
        gy = cy + ry * math.sin(rad)
        contacts.append((gx, gy))

        nx_raw = math.cos(rad) / max(rx, 1.0)
        ny_raw = math.sin(rad) / max(ry, 1.0)
        n_len = math.hypot(nx_raw, ny_raw) or 1.0
        nx, ny = nx_raw / n_len, ny_raw / n_len
        tx, ty = -ny, nx
        if ty > 0:
            tx, ty = -tx, -ty

        scale = f_scale
        # +1 walks the left hand toward 12 o'clock; the right hand walks the other way.
        # A straight tangent leaves the circle, which is why a thumb drawn that way
        # sticks out past the rim instead of crossing it.
        sign = -1.0 if is_right else 1.0

        def arc(deg: float, u_rim: float) -> tuple[float, float]:
            ra = math.radians(deg)
            bx = cx + rx * math.cos(ra)
            by = cy + ry * math.sin(ra)
            nxa = math.cos(ra) / max(rx, 1.0)
            nya = math.sin(ra) / max(ry, 1.0)
            nl = math.hypot(nxa, nya) or 1.0
            px, py = _keep_out_of_hole(bx + (nxa / nl) * u_rim, by + (nya / nl) * u_rim)
            return (px * ss, py * ss)

        # Curled fingers sit on the inner face. The opaque rim covers their middle.
        db.polygon(_capsule_poly(
            arc(g_deg + sign * -12.0, -0.62 * rim_t),
            arc(g_deg + sign * 8.0, -0.50 * rim_t),
            2.3 * scale * ss, 2.0 * scale * ss,
        ), fill=sk_far, outline=ink)
        for crease_deg in (-4.0, 4.0):
            db.line([
                arc(g_deg + sign * crease_deg, -0.85 * rim_t),
                arc(g_deg + sign * crease_deg, -0.28 * rim_t),
            ], fill=sk_cr, width=max(1, int(round(0.8 * ss))))

        # Wrist is outside the rim; the elbow is below the frame and outboard.
        cuff = arc(g_deg + sign * -16.0, 2.15 * rim_t)
        wrist = arc(g_deg + sign * -8.0, 1.45 * rim_t)
        elbow_x = float(np.clip(gx + (28.0 if is_right else -28.0), 8.0, out_w - 9.0))
        elbow = (elbow_x * ss, (out_h + 6.0) * ss)
        sleeve_r0 = 4.8 * scale * ss
        sleeve_r1 = 8.8 * scale * ss
        df.polygon(_capsule_poly(cuff, elbow, sleeve_r0, sleeve_r1), fill=sl_mid, outline=ink)
        df.polygon(_capsule_poly(
            (cuff[0] - nx * 1.4 * ss, cuff[1] - ny * 1.4 * ss),
            (elbow[0] - (2.6 if is_right else -2.6) * ss, elbow[1] - 2.0 * ss),
            sleeve_r0 * 0.40, sleeve_r1 * 0.34,
        ), fill=sl_hi)
        df.polygon(_capsule_poly(
            (cuff[0] + nx * 1.6 * ss, cuff[1] + ny * 1.6 * ss),
            (elbow[0] + (2.8 if is_right else -2.8) * ss, elbow[1] + 1.5 * ss),
            sleeve_r0 * 0.32, sleeve_r1 * 0.36,
        ), fill=sl_lo)
        df.line([
            arc(g_deg + sign * -16.0, 2.15 * rim_t - 5.2 * scale),
            arc(g_deg + sign * -16.0, 2.15 * rim_t + 5.2 * scale),
        ], fill=ink, width=max(2, int(round(1.6 * ss))))

        # Palm heel (toward 6 o'clock) into the back of the hand on the outer rim.
        heel = arc(g_deg + sign * -10.0, 0.95 * rim_t)
        dorsal = arc(g_deg + sign * -1.0, 0.72 * rim_t)
        knuckles = arc(g_deg + sign * 7.0, 0.88 * rim_t)
        df.polygon(_capsule_poly(cuff, wrist, 3.6 * scale * ss, 3.5 * scale * ss), fill=sk_lo, outline=ink)
        df.polygon(_capsule_poly(wrist, heel, 3.6 * scale * ss, 4.4 * scale * ss), fill=sk_lo, outline=ink)
        df.polygon(_capsule_poly(heel, dorsal, 4.5 * scale * ss, 4.6 * scale * ss), fill=sk_mid, outline=ink)
        df.polygon(_capsule_poly(dorsal, knuckles, 4.4 * scale * ss, 3.3 * scale * ss), fill=sk_mid, outline=ink)
        df.polygon(_capsule_poly(
            arc(g_deg + sign * -6.0, 1.15 * rim_t),
            arc(g_deg + sign * 2.0, 1.05 * rim_t),
            1.55 * scale * ss, 1.3 * scale * ss,
        ), fill=sk_hi)
        for knot_deg in (-6.0, 0.0, 5.0):
            knot = arc(g_deg + sign * knot_deg, 0.35 * rim_t)
            kr = 1.2 * scale * ss
            df.ellipse((knot[0] - kr, knot[1] - kr, knot[0] + kr, knot[1] + kr), fill=sk_hi)

        # Thumb metacarpal stays outside the leather. The thumb then crosses the rim.
        meta_a = arc(g_deg + sign * 8.0, 1.15 * rim_t)
        meta_b = arc(g_deg + sign * 14.0, 0.95 * rim_t)
        thumb_cross = arc(g_deg + sign * 20.0, 0.0)
        thumb_tip = arc(g_deg + sign * 28.0, -0.48 * rim_t)
        df.polygon(_capsule_poly(meta_a, meta_b, 2.3 * scale * ss, 2.35 * scale * ss), fill=sk_mid, outline=ink)
        df.polygon(_capsule_poly(meta_b, thumb_cross, 2.35 * scale * ss, 2.15 * scale * ss), fill=sk_lo, outline=ink)
        df.polygon(_capsule_poly(thumb_cross, thumb_tip, 2.15 * scale * ss, 1.65 * scale * ss), fill=sk_hi, outline=ink)
        pad = 1.2 * scale * ss
        df.ellipse((
            thumb_cross[0] - pad, thumb_cross[1] - pad,
            thumb_cross[0] + pad, thumb_cross[1] + pad,
        ), fill=sk_hi)
        # Crease on the outer side of the web only, so the rim gap stays empty.
        df.line([
            arc(g_deg + sign * 6.0, 0.95 * rim_t),
            arc(g_deg + sign * 12.0, 1.15 * rim_t),
        ], fill=sk_cr, width=max(2, int(round(1.0 * ss))))

    return (
        np.asarray(back_im, dtype=np.float32),
        np.asarray(front_im, dtype=np.float32),
        contacts,
    )


def _alpha_over_u8(bottom: np.ndarray, top: np.ndarray) -> np.ndarray:
    """Binary-alpha uint8 over-compositing."""
    out = bottom.copy()
    mask = top[..., 3] >= 128
    out[mask] = top[mask]
    return out


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def build_realistic_hands_sheet(
    wheel_cfg: dict,
    crop_box: tuple[int, int, int, int],
    wheel_pos: list[int],
    pal: Palette,
    wheel_angles: tuple[float, ...] = (-10.0, -5.0, 0.0, 5.0, 10.0),
    out_size: tuple[int, int] = (320, 180),
    cockpit_rgb_hint: np.ndarray | None = None,
    force_regen: bool = False,
    style: str = "bare_car",
    wheel_sheet: Image.Image | None = None,
    wheel_cell: list[int] | None = None,
) -> tuple[Image.Image, list[int], list[tuple[float, float]], tuple[float, float], tuple[float, float]]:
    """Build pixel-crafted bare driver hands wrapping the actual vehicle wheel rim.

    Matches the exact 5-tuple contract of ``gen_vehicles._build_driver_hands_sheet``:
    ``(sheet, cell, neutral_grips, wheel_center, inner_axes)``.
    """
    del force_regen
    if style != "bare_car":
        raise ValueError(f"unsupported driver hand style: {style}")

    out_w, out_h = int(out_size[0]), int(out_size[1])
    s = out_w / float(crop_box[2] - crop_box[0])
    cx, cy = float(wheel_pos[0]), float(wheel_pos[1])
    ox_px, oy_px = wheel_cfg["outer"][0] * s, wheel_cfg["outer"][1] * s
    ix_px, iy_px = wheel_cfg["inner"][0] * s, wheel_cfg["inner"][1] * s
    inner = (ix_px, iy_px)

    profile = _cabin_lighting_profile(cockpit_rgb_hint, pal)
    ramps = _hand_ramps(profile)

    yy_out, xx_out = np.mgrid[0:out_h, 0:out_w]
    # Keep inner wheel opening clear of qc_driver_hands hole_scale=0.88 (0.895 margin).
    hole_mask = (
        ((xx_out - cx) / max(inner[0] * 0.895, 1.0)) ** 2
        + ((yy_out - cy) / max(inner[1] * 0.895, 1.0)) ** 2
    ) <= 1.0

    raw_frames: list[Image.Image] = []
    neutral_contacts: list[tuple[float, float]] = []
    mid_idx = len(wheel_angles) // 2

    for idx, ang in enumerate(wheel_angles):
        back_hi, front_hi, contacts = _draw_wrapped_hand_pair_hi(
            cx, cy, ox_px, oy_px, ix_px, iy_px, float(ang), out_w, out_h, ramps, ss=SUPERSAMPLE,
        )
        if idx == mid_idx:
            neutral_contacts = contacts

        back_lo = _downsample_premul(back_hi, (out_w, out_h), alpha_cut=0.42)
        front_lo = _downsample_premul(front_hi, (out_w, out_h), alpha_cut=0.40)
        back_lo[hole_mask, 3] = 0
        front_lo[hole_mask, 3] = 0
        back_lo = _crisp_pixel_hand(back_lo)
        front_lo = _crisp_pixel_hand(front_lo)

        if wheel_sheet is not None and wheel_cell is not None:
            # True 3-layer composite: back curled tips -> solid wheel rim -> front thumb/knuckles/arms!
            wc_w, wc_h = int(wheel_cell[0]), int(wheel_cell[1])
            w_tile = wheel_sheet.crop((idx * wc_w, 0, (idx + 1) * wc_w, wc_h))
            w_plate = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
            w_plate.paste(w_tile, (int(wheel_pos[0]) - wc_w // 2, int(wheel_pos[1]) - wc_h // 2), w_tile)
            w_arr = np.asarray(w_plate)
            comp = _alpha_over_u8(back_lo, w_arr)
            comp = _alpha_over_u8(comp, front_lo)
            raw_frames.append(Image.fromarray(comp, "RGBA"))
        else:
            combined = _alpha_over_u8(back_lo, front_lo)
            raw_frames.append(Image.fromarray(combined, "RGBA"))

    ext_pal = _extend_palette_adaptive(pal, raw_frames, extra_colors=28)
    sheet, cell = _pack_centered_sheet(raw_frames, wheel_pos, out_h=out_h)
    q_sheet = quantize(sheet, ext_pal, alpha_threshold=128, dither=False, dither_strength=0.0)
    return q_sheet, cell, neutral_contacts, (cx, cy), inner


def _nearest_wheel_plate(
    wheel_sheet: Image.Image,
    wheel_cell: list[int],
    frame_index: int,
    wheel_pos: list[int],
    out_size: tuple[int, int],
    ss: int,
) -> np.ndarray:
    """Place one wheel frame on the supersampled canvas with nearest-neighbor pixels."""
    wc_w, wc_h = int(wheel_cell[0]), int(wheel_cell[1])
    tile = wheel_sheet.crop((frame_index * wc_w, 0, (frame_index + 1) * wc_w, wc_h))
    tile_hi = tile.resize((wc_w * ss, wc_h * ss), Image.Resampling.NEAREST)
    plate = Image.new("RGBA", (out_size[0] * ss, out_size[1] * ss), (0, 0, 0, 0))
    origin = (
        (int(wheel_pos[0]) - wc_w // 2) * ss,
        (int(wheel_pos[1]) - wc_h // 2) * ss,
    )
    plate.paste(tile_hi, origin, tile_hi)
    return np.asarray(plate, dtype=np.float32)


def _clear_hi_hole(rgba: np.ndarray, cx: float, cy: float, ix: float, iy: float, ss: int) -> np.ndarray:
    out = rgba.copy()
    height, width = out.shape[:2]
    yy, xx = np.mgrid[0:height, 0:width]
    hole = (
        ((xx - cx * ss) / max(ix * ss * 0.895, 1.0)) ** 2
        + ((yy - cy * ss) / max(iy * ss * 0.895, 1.0)) ** 2
    ) <= 1.0
    out[hole, 3] = 0
    return out


def build_wheel_hands_hi_sheet(
    wheel_sheet: Image.Image,
    wheel_cell: list[int],
    wheel_cfg: dict,
    crop_box: tuple[int, int, int, int],
    wheel_pos: list[int],
    pal: Palette,
    wheel_angles: tuple[float, ...] = (-10.0, -5.0, 0.0, 5.0, 10.0),
    out_size: tuple[int, int] = (320, 180),
    cockpit_rgb_hint: np.ndarray | None = None,
    style: str = "bare_car",
    ss: int = SUPERSAMPLE,
) -> tuple[Image.Image, list[int]]:
    """Five supersampled wheel+hand frames, saved before ``_downsample_premul``.

    The player splits the strip by ``wheel_hands_frames`` and centers each frame on
    ``wheel_hands_pos``. A frame therefore has to be wider than 320 and keep the
    wheel center at the cell center. This is the same grip as the 320 sheet.
    """
    if style != "bare_car":
        raise ValueError(f"unsupported driver hand style: {style}")
    out_w, out_h = int(out_size[0]), int(out_size[1])
    scale = out_w / float(crop_box[2] - crop_box[0])
    cx, cy = float(wheel_pos[0]), float(wheel_pos[1])
    ox_px, oy_px = wheel_cfg["outer"][0] * scale, wheel_cfg["outer"][1] * scale
    ix_px, iy_px = wheel_cfg["inner"][0] * scale, wheel_cfg["inner"][1] * scale
    ramps = _hand_ramps(_cabin_lighting_profile(cockpit_rgb_hint, pal))
    frames: list[Image.Image] = []
    for idx, ang in enumerate(wheel_angles):
        back_hi, front_hi, _contacts = _draw_wrapped_hand_pair_hi(
            cx, cy, ox_px, oy_px, ix_px, iy_px, float(ang), out_w, out_h, ramps, ss=ss,
        )
        back_hi = _clear_hi_hole(back_hi, cx, cy, ix_px, iy_px, ss)
        front_hi = _clear_hi_hole(front_hi, cx, cy, ix_px, iy_px, ss)
        wheel_hi = _nearest_wheel_plate(wheel_sheet, wheel_cell, idx, wheel_pos, (out_w, out_h), ss)
        stacked = _alpha_over(back_hi, wheel_hi)
        stacked = _alpha_over(stacked, front_hi)
        frames.append(Image.fromarray(np.clip(np.round(stacked), 0, 255).astype(np.uint8), "RGBA"))
    sheet, cell = _pack_centered_sheet(frames, (int(round(cx * ss)), int(round(cy * ss))), out_h=out_h * ss)
    if cell[0] <= 320:
        pad = 321 - cell[0]
        widened = Image.new("RGBA", (sheet.width + pad * len(frames), sheet.height), (0, 0, 0, 0))
        left = pad // 2
        for idx, _ang in enumerate(wheel_angles):
            frame = sheet.crop((idx * cell[0], 0, (idx + 1) * cell[0], cell[1]))
            widened.paste(frame, (idx * (cell[0] + pad) + left, 0))
        cell = [cell[0] + pad, cell[1]]
        sheet = widened
    return sheet, cell


def export_wheel_hands_hi_sheet(
    vid: str = "offroad_suv",
    wheel_cfg: dict | None = None,
) -> tuple[Path, list[int]]:
    """Write ``library/vehicles/<vid>/wheel_hands_rot_sheet_hi.png`` and leave the 320 strip."""
    vdir = LIBRARY / vid
    meta = json.loads((vdir / "vehicle.json").read_text(encoding="utf-8"))
    cockpit = Image.open(vdir / "cockpit.png").convert("RGBA")
    wheel_sheet = Image.open(vdir / "wheel_rot_sheet.png").convert("RGBA")
    arr = np.asarray(cockpit)
    opaque = arr[arr[..., 3] >= 128][:, :3]
    rgb_im = Image.fromarray(np.where(arr[..., 3:4] >= 128, arr[..., :3], 0).astype(np.uint8), "RGB")
    q96 = rgb_im.quantize(colors=96, method=Image.Quantize.MEDIANCUT)
    raw_p = q96.getpalette() or []
    colors = ["#121620"]
    seen = {(0x12, 0x16, 0x20)}
    for i in range(0, min(len(raw_p), 96 * 3), 3):
        color = (raw_p[i], raw_p[i + 1], raw_p[i + 2])
        if color not in seen:
            seen.add(color)
            colors.append("#%02x%02x%02x" % color)
    pal = Palette(f"{vid}_hi_hands", colors, roles={"outline": "#121620"})
    if wheel_cfg is None:
        wheel_cfg = {
            "outer": (120.0, 118.0) if vid == "offroad_suv" else (146.0, 151.0),
            "inner": (100.0, 98.0) if vid == "offroad_suv" else (121.0, 126.0),
        }
    angles = tuple(float(a) for a in meta.get("wheel_angles", (-10.0, -5.0, 0.0, 5.0, 10.0)))
    sheet, cell = build_wheel_hands_hi_sheet(
        wheel_sheet=wheel_sheet,
        wheel_cell=meta["wheel_cell"],
        wheel_cfg=wheel_cfg,
        crop_box=tuple(meta["crop_box"]),
        wheel_pos=meta["wheel_pos"],
        pal=pal,
        wheel_angles=angles,
        out_size=(320, 180),
        cockpit_rgb_hint=opaque,
    )
    dest = vdir / "wheel_hands_rot_sheet_hi.png"
    sheet.save(dest)
    return dest, cell


def build_wheel_hands_composite_sheet(
    wheel_sheet: Image.Image,
    wheel_cell: list[int],
    wheel_cfg: dict,
    crop_box: tuple[int, int, int, int],
    wheel_pos: list[int],
    pal: Palette,
    wheel_angles: tuple[float, ...] = (-10.0, -5.0, 0.0, 5.0, 10.0),
    out_size: tuple[int, int] = (320, 180),
    cockpit_rgb_hint: np.ndarray | None = None,
    style: str = "bare_car",
) -> tuple[Image.Image, list[int], list[list[list[float]]]]:
    """Build the 5-angle fused wheel+hands sprite sheet with true behind/over rim occlusion
    plus per-angle annotated grip contact coordinates for drift verification (<= 1px)."""
    sheet, cell, _neutral, (cx, cy), _inner = build_realistic_hands_sheet(
        wheel_cfg=wheel_cfg,
        crop_box=crop_box,
        wheel_pos=wheel_pos,
        pal=pal,
        wheel_angles=wheel_angles,
        out_size=out_size,
        cockpit_rgb_hint=cockpit_rgb_hint,
        style=style,
        wheel_sheet=wheel_sheet,
        wheel_cell=wheel_cell,
    )
    out_w = int(out_size[0])
    s = out_w / float(crop_box[2] - crop_box[0])
    rx = 0.5 * (wheel_cfg["outer"][0] + wheel_cfg["inner"][0]) * s
    ry = 0.5 * (wheel_cfg["outer"][1] + wheel_cfg["inner"][1]) * s
    per_angle_contacts: list[list[list[float]]] = []
    for ang in wheel_angles:
        pair = []
        for g_deg in (186.0 + float(ang), -6.0 + float(ang)):
            rad = math.radians(g_deg)
            pair.append([round(cx + rx * math.cos(rad), 2), round(cy + ry * math.sin(rad), 2)])
        per_angle_contacts.append(pair)
    return sheet, cell, per_angle_contacts


# ---------------------------------------------------------------------------
# Self-test & visual verification previews
# ---------------------------------------------------------------------------

def _render_preview_for_vehicle(vid: str, wheel_cfg: dict, preview_path: Path) -> dict:
    from qc_pixels import qc_driver_hands  # noqa: E402

    vdir = LIBRARY / vid
    meta = json.loads((vdir / "vehicle.json").read_text(encoding="utf-8"))
    cockpit = Image.open(vdir / "cockpit.png").convert("RGBA")
    wheel_sheet = Image.open(vdir / "wheel_rot_sheet.png").convert("RGBA")

    comp0 = cockpit.copy()
    wc_w, wc_h = meta["wheel_cell"]
    wx, wy = meta["wheel_pos"]
    w_mid = wheel_sheet.crop((2 * wc_w, 0, 3 * wc_w, wc_h))
    comp0.paste(w_mid, (wx - wc_w // 2, wy - wc_h // 2), w_mid)
    arr0 = np.asarray(comp0)
    opaque_rgb = arr0[arr0[..., 3] >= 128, :3]

    rgb_im = Image.fromarray(np.where(arr0[..., 3:4] >= 128, arr0[..., :3], 0).astype(np.uint8), "RGB")
    q96 = rgb_im.quantize(colors=96, method=Image.Quantize.MEDIANCUT)
    raw_p = q96.getpalette() or []
    colors = ["#121620"]
    seen = {(0x12, 0x16, 0x20)}
    for i in range(0, min(len(raw_p), 96 * 3), 3):
        c = (raw_p[i], raw_p[i + 1], raw_p[i + 2])
        if c not in seen:
            seen.add(c)
            colors.append("#%02x%02x%02x" % c)
    pal = Palette(f"{vid}_test_pal", colors, roles={"outline": "#121620"})

    angles = tuple(float(a) for a in meta.get("wheel_angles", (-10.0, -5.0, 0.0, 5.0, 10.0)))
    sheet, cell, grips, center, inner = build_realistic_hands_sheet(
        wheel_cfg=wheel_cfg,
        crop_box=tuple(meta["crop_box"]),
        wheel_pos=meta["wheel_pos"],
        pal=pal,
        wheel_angles=angles,
        out_size=(320, 180),
        cockpit_rgb_hint=opaque_rgb,
        force_regen=False,
    )

    cw, ch = cell
    mid_idx = len(angles) // 2
    mid_cell = sheet.crop((mid_idx * cw, 0, (mid_idx + 1) * cw, ch))
    plate = Image.new("RGBA", (320, 180), (0, 0, 0, 0))
    plate.paste(mid_cell, (wx - cw // 2, wy - ch // 2), mid_cell)
    qc = qc_driver_hands(plate, grips, center, inner)
    bot_px = int((np.asarray(plate)[179, :, 3] == 255).sum())
    alpha_vals = set(np.unique(np.asarray(sheet)[..., 3]).tolist())

    bg_color = (18, 26, 44, 255) if vid == "jdm_coupe" else (150, 178, 205, 255)
    panels = []
    for idx in (0, mid_idx, len(angles) - 1):
        frame = Image.new("RGBA", (320, 180), bg_color)
        frame = Image.alpha_composite(frame, cockpit)
        w_cell = wheel_sheet.crop((idx * wc_w, 0, (idx + 1) * wc_w, wc_h))
        w_layer = Image.new("RGBA", (320, 180), (0, 0, 0, 0))
        w_layer.paste(w_cell, (wx - wc_w // 2, wy - wc_h // 2), w_cell)
        frame = Image.alpha_composite(frame, w_layer)
        h_cell = sheet.crop((idx * cw, 0, (idx + 1) * cw, ch))
        h_layer = Image.new("RGBA", (320, 180), (0, 0, 0, 0))
        h_layer.paste(h_cell, (wx - cw // 2, wy - ch // 2), h_cell)
        frame = Image.alpha_composite(frame, h_layer)
        panels.append((angles[idx], frame))

    pw = 640
    top_h = 360
    bot_h = 440
    out_img = Image.new("RGB", (pw * 3, top_h + bot_h), (12, 14, 18))
    draw = ImageDraw.Draw(out_img)
    for col, (ang, fr) in enumerate(panels):
        full_2x = fr.convert("RGB").resize((pw, top_h), Image.Resampling.NEAREST)
        out_img.paste(full_2x, (col * pw, 0))
        zx0 = max(0, min(320 - 160, wx - 80))
        zy0 = 70
        crop = fr.convert("RGB").crop((zx0, zy0, zx0 + 160, zy0 + 110))
        zoom_4x = crop.resize((pw, bot_h), Image.Resampling.NEAREST)
        out_img.paste(zoom_4x, (col * pw, top_h))
        draw.rectangle([col * pw + 4, 4, col * pw + 170, 24], fill=(0, 0, 0))
        draw.text((col * pw + 10, 8), f"{vid} steer {ang:+.0f} deg", fill=(255, 240, 120))
        draw.rectangle([col * pw + 4, top_h + 4, col * pw + 220, top_h + 24], fill=(0, 0, 0))
        draw.text((col * pw + 10, top_h + 8), f"4x ZOOM wheel+hands ({ang:+.0f} deg)", fill=(120, 240, 255))

    preview_path.parent.mkdir(parents=True, exist_ok=True)
    out_img.save(preview_path)
    return {
        "vehicle": vid,
        "sheet_size": list(sheet.size),
        "cell": cell,
        "alpha_binary": alpha_vals <= {0, 255},
        "bottom_row_px": bot_px,
        "qc": qc,
        "preview": str(preview_path),
        "seed": MASTER_SEED,
        "style": "bare_car",
    }


if __name__ == "__main__":
    WHEEL_CFGS = {
        "jdm_coupe": {
            "center": (275.5, 549.0),
            "outer": (146.0, 151.0),
            "inner": (121.0, 126.0),
        },
        "offroad_suv": {
            "center": (256.0, 528.0),
            "outer": (120.0, 118.0),
            "inner": (100.0, 98.0),
        },
    }
    STAGE7_M0.mkdir(parents=True, exist_ok=True)
    hi_path, hi_cell = export_wheel_hands_hi_sheet("offroad_suv")
    print(json.dumps({"hi": str(hi_path), "cell": hi_cell}, indent=2))
    results = [
        _render_preview_for_vehicle("jdm_coupe", WHEEL_CFGS["jdm_coupe"], STAGE7_M0 / "hands_bare_jdm.png"),
        _render_preview_for_vehicle("offroad_suv", WHEEL_CFGS["offroad_suv"], STAGE7_M0 / "hands_bare_suv.png"),
    ]
    print(json.dumps(results, indent=2))
    for r in results:
        assert r["alpha_binary"], f"non-binary alpha: {r}"
        assert r["bottom_row_px"] >= 12, f"bottom row gap: {r}"
        assert r["qc"]["ok"], f"qc_driver_hands failed: {r}"
        assert r["qc"]["metrics"]["hole_px"] == 0, f"wheel hole leak: {r}"
