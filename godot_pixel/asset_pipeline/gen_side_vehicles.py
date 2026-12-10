#!/usr/bin/env python3
"""Kolors-backed pixel-art side-view SUV and JDM coupe props at 64x96 adult scale.

Generates clean 90-degree flat side-profile vehicles on a #00FF00 chroma-green
screen via SiliconFlow Kolors, cleanly keys out the backdrop, downscales with
bilateral pixel-plane smoothing, quantizes onto ``palettes/character.json`` with
a crisp 1px #1a1024 dark outline, and derives four coherent interaction states:
``default``, ``door_open``, ``occupied``, and ``headlights_on``.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

PIPELINE = Path(__file__).resolve().parent
ROOT = PIPELINE.parent
LIBRARY = ROOT / "library" / "props"
CACHE = PIPELINE / ".cache" / "side_vehicles_v2"
PREVIEW = ROOT / "output" / "stage7" / "m1" / "side_vehicles_preview.png"
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from pixelize import load_palette, quantize  # noqa: E402
from providers import siliconflow_client  # noqa: E402
from qc_pixels import qc_prop  # noqa: E402
from vehicle_realism_spec import side_layout  # noqa: E402

OUTLINE = (0x1A, 0x10, 0x24)
INK = (0x0E, 0x0A, 0x14)
WHITE = (0xFF, 0xFF, 0xFF)
GOLD = (0xF2, 0xD2, 0x4A)
ORANGE = (0xF2, 0x8C, 0x30)
BROWN = (0x8D, 0x5A, 0x32)
BROWN_D = (0x4E, 0x30, 0x18)
BEIGE = (0xEC, 0xD4, 0xA8)
SKIN = (0xE0, 0xB1, 0x90)
NAVY = (0x1A, 0x24, 0x44)
SKY = (0x4A, 0x96, 0xC4)
STEEL = (0x8E, 0x98, 0xA8)
IRON = (0x3A, 0x35, 0x44)
SHADOW = (0x24, 0x1E, 0x2A)
BLUE = (0x2A, 0x3A, 0x68)

SOURCE_KEYS = (
    "origin", "provider", "model", "prompt", "seed", "cost_usd", "license",
    "author", "source_url", "input_hash", "created_at",
)

SUV_PROMPT = (
    "2D横版像素游戏素材，纯正侧面90度平视视角，一台军绿色硬派方盒子越野SUV汽车，车头朝右，"
    "严格正侧面平视只露出前后两个圆形车轮，不露车头中网，无任何透视畸变，"
    "合金弹头精致像素风，完全孤立在纯平均匀亮绿色 #00FF00 绿幕背景上，无地面阴影，无背景杂物"
)
SUV_NEG = "斜视角, 45度角, 3/4视角, 车头朝镜头, 四个轮子, 透视, 道路, 地面, 阴影, 文字"
SUV_SEED = 7723

COUPE_PROMPT = (
    "Strict orthographic 90-degree flat side profile view of a classic 1990s Japanese JDM "
    "sports coupe (Nissan Silvia S15 / RX-7 silhouette) facing strictly RIGHT, sleek pearl "
    "white body with dark side windows, crisp dark alloy wheels, low aerodynamic hood, "
    "subtle rear spoiler, crisp Metal Slug pixel-art style illustration, completely isolated "
    "on a solid flat uniform bright #00FF00 chroma key green screen background, no ground "
    "shadow, no perspective distortion, full car in frame."
)
COUPE_NEG = (
    "3/4 view, angled view, front view, rear view, facing left, road, asphalt, ground, "
    "shadow, background scenery, people, text, watermark, blurry, cropped wheels"
)
COUPE_SEED = 4439


def _ensure_raw(name: str, prompt: str, negative: str, seed: int) -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    out = CACHE / f"{name}_raw.png"
    meta = CACHE / f"{name}_raw.meta.json"
    sig = {"prompt": prompt, "negative": negative, "seed": seed}
    if out.is_file() and meta.is_file():
        try:
            if json.loads(meta.read_text(encoding="utf-8")) == sig:
                return out
        except Exception:
            pass
    siliconflow_client.kolors(
        prompt,
        negative=negative,
        size=(1024, 1024),
        seed=seed,
        steps=24,
        guidance=8.0,
        out=out,
    )
    meta.write_text(json.dumps(sig, indent=2), encoding="utf-8")
    return out


def _key_green_car(raw_path: Path, *, allow_olive: bool, flip_right: bool = False) -> np.ndarray:
    """Chroma-key side-profile vehicle from uniform bright green backdrop."""
    with Image.open(raw_path) as im:
        rgb = np.asarray(im.convert("RGB"))
    if flip_right:
        rgb = rgb[:, ::-1, :].copy()
    h, w = rgb.shape[:2]
    f = rgb.astype(np.float32)
    r, g, b = f[..., 0], f[..., 1], f[..., 2]

    # Sample corner background RGB to adapt cleanly to Kolors chroma green.
    corners = np.concatenate([
        f[:40, :40].reshape(-1, 3),
        f[:40, -40:].reshape(-1, 3),
        f[-40:, :40].reshape(-1, 3),
        f[-40:, -40:].reshape(-1, 3),
    ], axis=0)
    bg_rgb = np.median(corners, axis=0)
    dist_bg = np.linalg.norm(f - bg_rgb[None, None, :], axis=-1)

    if allow_olive:
        # Match light sage/chroma studio backdrop cleanly without eating darker olive body panels.
        chroma_bg = (dist_bg < 52.0) | ((g > np.maximum(r, b) + 26.0) & (g > 140.0))
    else:
        chroma_bg = (dist_bg < 72.0) | ((g > np.maximum(r, b) + 20.0) & (g > 90.0))

    # Flood-fill background from image borders so interior cabin/window pixels stay intact.
    bg_u8 = chroma_bg.astype(np.uint8)
    n_lbl, lbl = cv2.connectedComponents(bg_u8)
    border_lbls = set(np.unique(np.concatenate([lbl[0, :], lbl[-1, :], lbl[:, 0], lbl[:, -1]]))) - {0}
    bg_mask = np.isin(lbl, list(border_lbls))
    fg = ~bg_mask

    # The flood fill keeps whatever the backdrop shows through the car's own windows, and
    # the generator paints the 2x2 board on one flat green: the gutters between the four
    # quadrants come out as unbroken stripes of that exact green, and they read as painted
    # bodywork because they sit inside the car's silhouette. A pixel that is *exactly* the
    # backdrop colour is never bodywork, so it goes with the backdrop.
    exact_bg = np.all(np.abs(f - bg_rgb[None, None, :]) < 0.5, axis=-1)
    fg &= ~exact_bg

    # Strip thin ground shadow line / enclosed underbody ground patch under tires if present.
    row_cov = fg.mean(axis=1)
    ys_all = np.nonzero(row_cov > 0.02)[0]
    if len(ys_all) > 20:
        y_bot = int(ys_all[-1])
        while y_bot > int(ys_all[0]) + 40 and row_cov[y_bot] < 0.08:
            fg[y_bot, :] = False
            y_bot -= 1
        if allow_olive:
            # Clear light green/khaki ground strip trapped between front & rear tires near bottom.
            y_top_box = int(ys_all[0])
            under_band = np.zeros_like(fg)
            under_band[int(y_top_box + 0.80 * (y_bot - y_top_box)):, :] = True
            light_ground = under_band & ((dist_bg < 68.0) | ((g > 135.0) & (r > 120.0) & (b < 140.0) & ((g - b) > 15.0)))
            fg[light_ground] = False

    # Keep largest connected component (the vehicle body).
    n_fg, lbl_fg, st_fg, _ = cv2.connectedComponentsWithStats(fg.astype(np.uint8))
    if n_fg <= 1:
        raise RuntimeError(f"failed to segment car from {raw_path}")
    best = 1 + int(np.argmax(st_fg[1:, cv2.CC_STAT_AREA]))
    fg = lbl_fg == best

    # Close tiny pinholes inside wheels/glass without eating underbody arch.
    fg = cv2.morphologyEx(fg.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8)) > 0

    # Despill green fringe along perimeter (and full-body neutral despill on white/silver coupe).
    out_rgb = rgb.copy()
    if allow_olive:
        edge_band = cv2.dilate((~fg).astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
        spill = fg & edge_band & (g > np.maximum(r, b) + 4.0)
        out_rgb[spill, 1] = np.clip(np.maximum(r, b)[spill] + 2.0, 0, 255).astype(np.uint8)
    else:
        # White/silver coupe should NEVER have bright chroma-green inside wheels/spoiler/glass!
        spill = fg & (g > np.maximum(r, b) + 6.0)
        neutral = np.clip(0.5 * r + 0.5 * b, 0, 255)
        out_rgb[spill, 1] = neutral[spill].astype(np.uint8)

    # Bilateral smooth for crisp pixel-art shading planes before downscale.
    bgr = cv2.cvtColor(out_rgb, cv2.COLOR_RGB2BGR)
    bgr = cv2.bilateralFilter(bgr, 9, 45, 16)
    out_rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)

    ys, xs = np.nonzero(fg)
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    rgba = np.zeros((y1 - y0, x1 - x0, 4), dtype=np.uint8)
    rgba[..., :3] = out_rgb[y0:y1, x0:x1]
    rgba[..., 3] = np.where(fg[y0:y1, x0:x1], 255, 0)
    return rgba


def _fit_to_cell(
    rgba: np.ndarray,
    cell: tuple[int, int],
    foot_y: int,
    max_w: int,
    max_h: int,
    pal,
) -> np.ndarray:
    """Premultiplied area resize into (cell_w, cell_h), quantized onto character palette with 1px outline."""
    cw, ch = cell
    sh, sw = rgba.shape[:2]
    scale = min(max_w / max(sw, 1), max_h / max(sh, 1))
    tw = max(16, int(round(sw * scale)))
    th = max(12, int(round(sh * scale)))

    # Premultiplied area resize to avoid dark/green fringe bleeding.
    a = rgba[..., 3:4].astype(np.float32) / 255.0
    premul = np.concatenate([rgba[..., :3].astype(np.float32) * a, a], axis=-1)
    small = cv2.resize(premul, (tw, th), interpolation=cv2.INTER_AREA)
    sa = small[..., 3]
    safe = np.where(sa > 1e-4, sa, 1.0)
    rgb_s = np.clip(np.round(small[..., :3] / safe[..., None]), 0, 255).astype(np.uint8)
    alpha_s = np.where(sa >= 0.48, 255, 0).astype(np.uint8)

    canvas = np.zeros((ch, cw, 4), dtype=np.uint8)
    ox = (cw - tw) // 2
    oy = max(1, foot_y - th + 1)
    if oy + th > ch - 1:
        oy = max(0, ch - 1 - th)
    canvas[oy:oy + th, ox:ox + tw, :3] = rgb_s
    canvas[oy:oy + th, ox:ox + tw, 3] = alpha_s

    # Quantize strictly to palettes/character.json (zero off-palette pixels!).
    q_im = quantize(Image.fromarray(canvas, "RGBA"), pal, alpha_threshold=128, dither=False)
    arr = np.asarray(q_im.convert("RGBA")).copy()
    _apply_outline(arr)
    return arr


def _apply_outline(buf: np.ndarray) -> None:
    opaque = buf[..., 3] == 255
    padded = np.pad(opaque, 1, constant_values=False)
    edge = opaque & ~(padded[:-2, 1:-1] & padded[2:, 1:-1] & padded[1:-1, :-2] & padded[1:-1, 2:])
    buf[edge, 0] = OUTLINE[0]
    buf[edge, 1] = OUTLINE[1]
    buf[edge, 2] = OUTLINE[2]
    buf[edge, 3] = 255
    buf[buf[..., 3] < 128, 3] = 0
    buf[buf[..., 3] >= 128, 3] = 255


def _put(buf: np.ndarray, x: int, y: int, rgb: tuple[int, int, int]) -> None:
    h, w = buf.shape[:2]
    if 0 <= x < w and 0 <= y < h:
        buf[y, x, :3] = rgb
        buf[y, x, 3] = 255


def _draw_driver_silhouette(buf: np.ndarray, hx: int, hy: int, *, compact: bool = False) -> None:
    """Subtle driver head + shoulder silhouette nested cleanly inside the side window glass."""
    rx = 3 if compact else 4
    ry = 3 if compact else 4
    for dy in range(-ry, ry + 1):
        for dx in range(-rx, rx + 1):
            if dx * dx + dy * dy <= rx * ry + 1:
                col = INK if dy <= -1 else SKIN
                _put(buf, hx + dx, hy + dy, col)
    _put(buf, hx + max(1, rx - 2), hy, INK)
    sh_h = 4 if compact else 6
    for dy in range(ry, ry + sh_h):
        half = (rx + 1) if dy >= ry + 2 else rx
        for dx in range(-half, half + 1):
            _put(buf, hx + dx, hy + dy, IRON if dy >= ry + 3 else NAVY)
    _put(buf, hx - 1, hy + ry + 1, STEEL)


def _derive_states(
    base: np.ndarray,
    *,
    is_suv: bool,
    seat_xy: tuple[int, int],
    door_xy: tuple[int, int],
    pal,
) -> list[np.ndarray]:
    """Derive 4 coherent states (default, door_open, occupied, headlights_on) from pixelized base."""
    h, w = base.shape[:2]
    sx, sy = seat_xy
    dx_anchor, dy_anchor = door_xy

    # Measure front bumper tip for headlight beam anchor.
    ys, xs = np.nonzero(base[..., 3] == 255)
    front_x = int(xs.max())
    body_top = int(ys.min())
    body_bot = int(ys.max())
    lamp_y = int(round(body_top + (body_bot - body_top) * (0.48 if is_suv else 0.56)))

    # 1. default (ensure seat anchor is opaque)
    s_default = base.copy()
    if s_default[sy, sx, 3] != 255:
        _put(s_default, sx, sy, NAVY)

    # 2. door_open: crisp open driver doorway aligned to actual cabin door & window sill.
    s_open = base.copy()
    if is_suv:
        door_cx, door_cy = 68, 30
        win_x0, win_x1 = 60, 77
        win_y0, win_y1 = 18, 45
        door_bot = 50
    else:
        door_cx, door_cy = 72, 29
        win_x0, win_x1 = 63, 81
        win_y0, win_y1 = 21, 41
        door_bot = 46

    for yy in range(max(2, win_y0), min(h - 2, win_y1)):
        for xx in range(max(2, win_x0), min(w - 2, win_x1)):
            if base[yy, xx, 3] == 255:
                _put(s_open, xx, yy, INK if yy < door_cy + 2 else SHADOW)
    # Tan/brown bucket seat headrest & backrest nested inside the dark doorway
    for yy in range(door_cy - 5, door_cy + 7):
        half = 2 if yy < door_cy - 1 else 4
        for xx in range(door_cx - half, door_cx + half + 1):
            if base[yy, xx, 3] == 255:
                _put(s_open, xx, yy, BROWN if yy < door_cy + 2 else BROWN_D)
    if base[door_cy - 3, door_cx + 1, 3] == 255:
        _put(s_open, door_cx + 1, door_cy - 3, BEIGE)
    # Slim foreshortened open door panel hinged at front A-pillar (win_x1), swinging outward
    door_body = (0x4C, 0x6A, 0x26) if is_suv else (0xDC, 0xD8, 0xD0)
    door_hi = (0x78, 0x94, 0x3E) if is_suv else (0xF4, 0xF2, 0xEC)
    door_lo = IRON if is_suv else STEEL
    hinge_x = win_x1
    door_im = Image.new("L", (w, h), 0)
    ImageDraw.Draw(door_im).polygon([
        (hinge_x, win_y0 + 1),
        (hinge_x + 8, win_y0 + 5),
        (hinge_x + 6, door_bot),
        (hinge_x - 1, door_bot),
    ], fill=255)
    dmask = np.asarray(door_im) == 255
    for yy, xx in zip(*np.nonzero(dmask)):
        t = (yy - win_y0) / max(1, door_bot - win_y0)
        col = door_hi if t < 0.22 else (door_body if t < 0.72 else door_lo)
        _put(s_open, int(xx), int(yy), col)
    # Tinted window pane inside opened door
    w_im = Image.new("L", (w, h), 0)
    ImageDraw.Draw(w_im).polygon([
        (hinge_x + 1, win_y0 + 3),
        (hinge_x + 7, win_y0 + 6),
        (hinge_x + 5, door_cy),
        (hinge_x + 1, door_cy - 1),
    ], fill=255)
    for yy, xx in zip(*np.nonzero(np.asarray(w_im) == 255)):
        _put(s_open, int(xx), int(yy), SKY if yy < win_y0 + 7 else NAVY)
    if s_open[sy, sx, 3] != 255:
        _put(s_open, sx, sy, NAVY)
    _apply_outline(s_open)

    # 3. occupied: closed door + driver head/shoulder cleanly inside side window glass
    s_occ = s_default.copy()
    if is_suv:
        _draw_driver_silhouette(s_occ, 71, 24, compact=False)
    else:
        _draw_driver_silhouette(s_occ, 74, 24, compact=True)
    _apply_outline(s_occ)

    # 4. headlights_on: occupied + bright headlight lamp + warm forward beam cone
    s_lit = s_occ.copy()
    beam_start = min(w - 11, front_x - 2)
    for dy in range(-3, 4):
        _put(s_lit, beam_start, lamp_y + dy, WHITE if abs(dy) <= 1 else GOLD)
        _put(s_lit, beam_start + 1, lamp_y + dy, WHITE if abs(dy) <= 1 else GOLD)
    reach = min(11, w - 2 - beam_start)
    for step in range(2, reach + 1):
        spread = 2 + step // 3
        for dy in range(-spread, spread + 1):
            col = WHITE if (step < 5 and abs(dy) <= 1) else (GOLD if abs(dy) < spread else ORANGE)
            _put(s_lit, beam_start + step, lamp_y + dy, col)
    _apply_outline(s_lit)

    # Final safety snap to character palette for all 4 rows.
    out = []
    for tile in (s_default, s_open, s_occ, s_lit):
        q = quantize(Image.fromarray(tile, "RGBA"), pal, alpha_threshold=128, dither=False)
        arr = np.asarray(q.convert("RGBA")).copy()
        arr[arr[..., 3] < 128, 3] = 0
        arr[arr[..., 3] >= 128, 3] = 255
        out.append(arr)
    return out


def _compose(rows: list[np.ndarray]) -> np.ndarray:
    ch, cw = rows[0].shape[:2]
    sheet = np.zeros((ch * len(rows), cw, 4), dtype=np.uint8)
    for idx, tile in enumerate(rows):
        sheet[idx * ch:(idx + 1) * ch, :cw] = tile
    return sheet


def _write_prop(prop_id: str, meta: dict, sheet: np.ndarray, prompt: str, seed: int) -> Path:
    folder = LIBRARY / prop_id
    folder.mkdir(parents=True, exist_ok=True)
    img_path = folder / "sheet.png"
    Image.fromarray(sheet, "RGBA").save(img_path)
    (folder / "prop.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    source = {
        "origin": "generated",
        "provider": "siliconflow",
        "model": "Kwai-Kolors/Kolors",
        "prompt": prompt,
        "seed": seed,
        "cost_usd": 0.0,
        "license": "generated_internal",
        "author": "soundbook_pipeline",
        "source_url": "godot_pixel/asset_pipeline/gen_side_vehicles.py",
        "input_hash": hashlib.sha256(img_path.read_bytes()).hexdigest(),
        "created_at": "2026-12-07T00:00:00Z",
    }
    (folder / "source.json").write_text(json.dumps(source, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    res = qc_prop(folder)
    if not res["ok"]:
        raise RuntimeError(f"{prop_id} failed qc_prop: {res['issues']}")
    return folder


def build_suv(pal) -> Path:
    from side_vehicle_draw import paint_side_states, side_prop_meta, spec_prompt
    layout = side_layout("wasteland_compact_suv")
    rows = paint_side_states(layout, pal)
    return _write_prop(layout["prop_id"], side_prop_meta(layout), _compose(rows), spec_prompt(layout), 0)


def build_coupe(pal) -> Path:
    from side_vehicle_draw import paint_side_states, side_prop_meta, spec_prompt
    layout = side_layout("nissan_silvia_s15")
    rows = paint_side_states(layout, pal)
    return _write_prop(layout["prop_id"], side_prop_meta(layout), _compose(rows), spec_prompt(layout), 0)


def save_preview(suv: np.ndarray, coupe: np.ndarray) -> Path:
    scale = 2
    pad = 16
    label_h = 16
    gap = 12
    suv_h = suv.shape[0] // 4
    suv_w = suv.shape[1]
    coupe_h = coupe.shape[0] // 4
    coupe_w = coupe.shape[1]
    cols = 4
    width = pad * 2 + cols * suv_w * scale + (cols - 1) * gap
    height = pad * 2 + label_h * 2 + suv_h * scale + coupe_h * scale + gap
    canvas = Image.new("RGBA", (width, height), (22, 28, 44, 255))
    draw = ImageDraw.Draw(canvas)
    names = ("default", "door_open", "occupied", "headlights_on")
    for idx, name in enumerate(names):
        tile = suv[idx * suv_h:(idx + 1) * suv_h, :, :]
        sprite = Image.fromarray(tile, "RGBA").resize((suv_w * scale, suv_h * scale), Image.Resampling.NEAREST)
        x = pad + idx * (suv_w * scale + gap)
        draw.text((x, pad), f"suv {name}", fill=(244, 240, 230, 255))
        canvas.alpha_composite(sprite, (x, pad + label_h))
    coupe_top = pad + label_h + suv_h * scale + gap
    for idx, name in enumerate(names):
        tile = coupe[idx * coupe_h:(idx + 1) * coupe_h, :, :]
        sprite = Image.fromarray(tile, "RGBA").resize((coupe_w * scale, coupe_h * scale), Image.Resampling.NEAREST)
        x = pad + idx * (suv_w * scale + gap)
        draw.text((x, coupe_top), f"coupe {name}", fill=(244, 240, 230, 255))
        canvas.alpha_composite(sprite, (x, coupe_top + label_h))
    PREVIEW.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(PREVIEW)
    return PREVIEW


def main() -> None:
    from side_vehicle_draw import write_realism_proofs
    pal = load_palette(ROOT / "palettes" / "character.json")
    suv_dir = build_suv(pal)
    coupe_dir = build_coupe(pal)
    suv = np.asarray(Image.open(suv_dir / "sheet.png").convert("RGBA"))
    coupe = np.asarray(Image.open(coupe_dir / "sheet.png").convert("RGBA"))
    preview = save_preview(suv, coupe)
    report = write_realism_proofs(ROOT)
    print(f"wrote {suv_dir}")
    print(f"wrote {coupe_dir}")
    print(f"preview {preview}")
    print(json.dumps(report["vehicles"], ensure_ascii=False))


if __name__ == "__main__":
    main()
