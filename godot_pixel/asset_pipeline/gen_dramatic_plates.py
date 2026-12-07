#!/usr/bin/env python3
"""Generate Douyin-style multi-plane animated dramatic pixel plates & multi-frame props."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from gen_vehicles import _build_adaptive_palette, _chroma_green_key  # noqa: E402
from pixelize import load_palette, pixelize, quantize  # noqa: E402
from providers import siliconflow_client  # noqa: E402

ROOT = PIPELINE.parent
LIBRARY = ROOT / "library" / "scenes"
PROPS_LIB = ROOT / "library" / "props"
CACHE = PIPELINE / ".cache" / "dramatic_plates_v7"
CREATED_AT = "2026-12-06T00:00:00Z"


def _gen_raw(name: str, prompt: str, seed: int, *, aspect: str = "16:9", force: bool = False) -> Image.Image:
    CACHE.mkdir(parents=True, exist_ok=True)
    raw = CACHE / f"{name}_raw.png"
    if not raw.is_file() or force:
        sz = (1024, 576) if aspect == "16:9" else (1024, 1024)
        siliconflow_client.flux_or_kolors(
            prompt,
            negative="text, watermark, comic speech bubble, UI border, frame, blurry, deformed fingers",
            size=sz,
            seed=seed,
            out=raw,
        )
    with Image.open(raw) as im:
        im.load()
        return im.convert("RGBA")


def _preframe_16_9(im: Image.Image) -> Image.Image:
    """Crop 1:1 raw image cleanly to 16:9 (640x360) without vertical distortion."""
    w, h = im.size
    if (w / max(1, h)) >= 1.55:
        return im.resize((640, 360), Image.Resampling.LANCZOS)
    h16 = min(h, int(round(w * 9.0 / 16.0)))
    y0 = min(h - h16, int(h * 0.16))
    return im.crop((0, y0, w, y0 + h16)).resize((640, 360), Image.Resampling.LANCZOS)


def _save_prop_pack(prop_id: str, frames: list[Image.Image], cell_w: int, cell_h: int, foot: tuple[int, int], fps: int, *, seed: int = 9300, prompt: str = "", loop: bool = True) -> None:
    pdir = PROPS_LIB / prop_id
    pdir.mkdir(parents=True, exist_ok=True)
    pal_char = load_palette("character")
    sheet = Image.new("RGBA", (cell_w * len(frames), cell_h), (0, 0, 0, 0))
    for i, fr in enumerate(frames):
        sheet.paste(fr, (i * cell_w, 0))
    sheet = quantize(sheet, pal_char, alpha_threshold=128)
    sheet.save(pdir / "sheet.png")
    meta = {
        "schema_version": 1,
        "prop_id": prop_id,
        "palette": "character",
        "cell": [cell_w, cell_h],
        "foot": [foot[0], foot[1]],
        "shadow_w": 0,
        "states": {
            "default": {"row": 0, "frames": len(frames), "fps": fps, "loop": loop},
        },
    }
    (pdir / "prop.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    (pdir / "source.json").write_text(json.dumps({
        "origin": "dramatic_animated_prop",
        "provider": "siliconflow",
        "model": "Kolors",
        "prompt": prompt or prop_id,
        "seed": seed,
        "cost_usd": 0.0,
        "license": "generated",
        "author": "soundbook_pipeline",
        "source_url": "provider://siliconflow",
        "input_hash": hashlib.sha256((pdir / "sheet.png").read_bytes()).hexdigest()[:16],
        "created_at": CREATED_AT,
    }, indent=2) + "\n", encoding="utf-8")


def _build_hearth_fire_prop(palette) -> None:
    """6-frame animated roaring brick-hearth flame & glowing spark prop (48x44)."""
    cw, ch = 48, 44
    frames: list[Image.Image] = []
    for f_i in range(6):
        fr = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        d = ImageDraw.Draw(fr)
        ph = f_i * math.pi / 3.0
        # Glowing ember coal bed at base
        d.ellipse((6, 33, 42, 42), fill=(116, 32, 18, 255))
        d.ellipse((11, 35, 37, 41), fill=(214, 78, 28, 255))
        # Outer orange flame tongues
        for t_i, bx in enumerate((14, 24, 33)):
            sway = round(math.sin(ph + t_i * 1.4) * 3.0)
            tip_y = 11 + ((f_i + t_i) % 3) * 3
            d.polygon([
                (bx - 7, 37), (bx + 7, 37),
                (bx + 4 + sway // 2, 24), (bx + sway, tip_y), (bx - 4 + sway // 2, 24),
            ], fill=(236, 98, 32, 255))
            # Inner bright amber-gold flame core
            d.polygon([
                (bx - 4, 37), (bx + 4, 37),
                (bx + sway // 2, tip_y + 8),
            ], fill=(252, 184, 62, 255))
        # White-hot center core
        d.ellipse((19, 30, 29, 39), fill=(255, 236, 152, 255))
        # Rising sparks
        for s_i in range(4):
            sx = 12 + ((s_i * 11 + f_i * 3) % 24)
            sy = 30 - ((f_i * 5 + s_i * 7) % 26)
            d.rectangle((sx, sy, sx + 1, sy + 1), fill=(255, 224, 112, 255))
        frames.append(quantize(fr, palette, alpha_threshold=128))
    _save_prop_pack("hearth_fire", frames, cw, ch, (24, 42), fps=10, loop=True)


def _build_hands_reload_prop(palette, force: bool = False) -> None:
    """6-frame animated close-up gloved hands loading brass cartridges into steel magazine (112x52)."""
    cw, ch = 112, 52
    raw = _gen_raw(
        "hands_reload_closeup",
        "Close-up first-person photograph of two weathered dark fingerless-gloved hands resting over a rustic wood table, right hand inserting a gleaming brass bullet cartridge into a curved steel rifle magazine held by left hand, warm orange firelight highlighting knuckles and steel. "
        "Isolated on pure solid bright #00FF00 chroma green screen, ZERO background room, ZERO text.",
        seed=9314,
        aspect="1:1",
        force=force,
    )
    nobg = _chroma_green_key(raw)
    arr = np.asarray(nobg)
    ys, xs = np.nonzero(arr[..., 3] > 0)
    if len(ys) > 20 and len(xs) > 20:
        nobg = nobg.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))
    pal = _build_adaptive_palette(nobg, "hands_reload_pal", max_colors=40)
    base = pixelize(nobg, (cw, ch), pal, mode="prop", dither=False, outline=True, despeckle=True)
    base = quantize(base, pal, alpha_threshold=128)

    # Create 6 subtle mechanical frames: subtle hand/cartridge travel + shimmering amber rim light + brass round snap
    base_arr = np.asarray(base)
    frames: list[Image.Image] = []
    for f_i in range(6):
        fr_arr = np.zeros_like(base_arr)
        # Subtle right-half action bob (-1..+1px mechanical chambering motion)
        dy_r = 0 if f_i in (0, 5) else (-1 if f_i in (1, 2) else 1)
        dx_r = 0 if f_i in (0, 5) else (-1 if f_i in (2, 3) else 0)
        fr_arr[:, : cw // 2] = base_arr[:, : cw // 2]
        for y in range(ch):
            sy = y - dy_r
            if 0 <= sy < ch:
                for x in range(cw // 2, cw):
                    sx = x - dx_r
                    if cw // 2 <= sx < cw:
                        fr_arr[y, x] = base_arr[sy, sx]
        # Dynamic warm amber firelight shimmer across metallic surfaces
        glow = 14 if f_i in (1, 2, 3) else -4
        lit = fr_arr[..., 3] >= 128
        r_v = fr_arr[..., 0].astype(np.int16)
        g_v = fr_arr[..., 1].astype(np.int16)
        b_v = fr_arr[..., 2].astype(np.int16)
        fr_arr[lit, 0] = np.clip(r_v[lit] + glow, 0, 255).astype(np.uint8)
        fr_arr[lit, 1] = np.clip(g_v[lit] + glow // 2, 0, 255).astype(np.uint8)
        fr_arr[lit, 2] = np.clip(b_v[lit] - max(0, glow // 3), 0, 255).astype(np.uint8)
        fr_im = Image.fromarray(fr_arr, "RGBA")
        # Draw gleaming brass cartridge being thumb-fed into center feed lip during frames 1..4
        if 1 <= f_i <= 4:
            dd = ImageDraw.Draw(fr_im)
            cx = 56 + dx_r
            cy = 20 + (f_i - 1) * 2
            dd.rectangle((cx - 2, cy, cx + 2, cy + 5), fill=(242, 198, 72, 255), outline=(24, 18, 14, 255))
            dd.point((cx, cy + 1), fill=(255, 244, 188, 255))
        frames.append(quantize(fr_im, palette, alpha_threshold=128))
    _save_prop_pack("hands_reload_anim", frames, cw, ch, (56, 48), fps=8, loop=True)


def _build_hero_portrait_front_prop(palette, force: bool = False) -> None:
    """4-frame animated defiant front-facing protagonist portrait with wind-blown crimson scarf (56x76)."""
    cw, ch = 56, 76
    raw = _gen_raw(
        "hero_portrait_front",
        "Gritty realistic character portrait photograph of ONE defiant post-apocalyptic lone survivor standing STRAIGHT facing directly toward camera, dark hooded weathered tactical coat, bright crimson red wool scarf wrapped around neck with long scarf tail trailing to the right, stern eyes in dramatic rim light. "
        "Upper body from boots to hood, centered cleanly on pure uniform solid bright #00FF00 chroma green screen, ZERO background scenery, ZERO guns.",
        seed=9321,
        aspect="1:1",
        force=force,
    )
    nobg = _chroma_green_key(raw)
    arr = np.asarray(nobg)
    ys, xs = np.nonzero(arr[..., 3] > 0)
    if len(ys) > 20 and len(xs) > 20:
        nobg = nobg.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))
    pal = _build_adaptive_palette(nobg, "hero_portrait_pal", max_colors=40)
    base = pixelize(nobg, (cw, ch), pal, mode="prop", dither=False, outline=True, despeckle=True)
    base_arr = np.asarray(base)
    frames: list[Image.Image] = []
    for f_i in range(4):
        # 1px chest breathing shift on upper torso y < 44 in frames 1, 2
        fr_arr = np.zeros_like(base_arr)
        dy_chest = -1 if f_i in (1, 2) else 0
        for y in range(ch):
            sy = y - dy_chest if y < 44 else y
            if 0 <= sy < ch:
                fr_arr[y] = base_arr[sy]
        fr_im = Image.fromarray(fr_arr, "RGBA")
        # Animated crimson billowing scarf tail trailing right from collar/neck (x=31..53, y=40..50)
        sd = ImageDraw.Draw(fr_im)
        wave = round(math.sin(f_i * math.pi * 0.5) * 3.0)
        tail_pts = [
            (32, 41 + dy_chest),
            (41, 39 + wave // 2),
            (52, 37 + wave),
            (53, 42 + wave),
            (42, 45 + wave // 2),
            (32, 46 + dy_chest),
        ]
        sd.polygon(tail_pts, fill=(196, 44, 48, 255), outline=(22, 16, 20, 255))
        sd.line([(35, 42 + dy_chest), (50, 39 + wave)], fill=(238, 92, 84, 255))
        frames.append(quantize(fr_im, palette, alpha_threshold=128))
    _save_prop_pack("hero_portrait_front", frames, cw, ch, (28, 72), fps=6, loop=True)


def _draw_shaded_rifle(d: ImageDraw.ImageDraw, x0: int, y0: int, x1: int, y1: int, side: int) -> None:
    """Draw realistic multi-tone pixel rifle stock, bolt receiver, steel barrel & gleaming bayonet."""
    dx, dy = float(x1 - x0), float(y1 - y0)
    length = max(1.0, math.hypot(dx, dy))
    ux, uy = dx / length, dy / length
    nx, ny = -uy * side, ux * side

    def pt(t: float, offset: float = 0.0) -> tuple[int, int]:
        return (int(round(x0 + dx * t + nx * offset)), int(round(y0 + dy * t + ny * offset)))

    outline = (16, 18, 24, 255)
    wood_dk = (74, 46, 28, 255)
    wood_md = (122, 78, 46, 255)
    wood_hi = (176, 122, 74, 255)
    steel_dk = (44, 52, 64, 255)
    steel_md = (98, 112, 128, 255)
    steel_hi = (174, 192, 210, 255)
    blade = (224, 236, 248, 255)

    # Tapered dark outline silhouette
    stock_poly = [pt(0.0, -5.5), pt(0.58, -3.5), pt(0.95, -2.0), pt(0.95, 2.0), pt(0.58, 3.5), pt(0.0, 5.5)]
    d.polygon(stock_poly, fill=outline)
    # Walnut wooden stock & fore-end shading
    d.polygon([pt(0.02, -4.0), pt(0.60, -2.5), pt(0.60, 2.5), pt(0.02, 4.0)], fill=wood_md)
    d.line([pt(0.03, -3.0), pt(0.58, -1.8)], fill=wood_hi, width=2)
    d.line([pt(0.03, 2.8), pt(0.58, 1.8)], fill=wood_dk, width=2)
    # Blued steel receiver, bolt knob & barrel bands
    d.polygon([pt(0.40, -3.2), pt(0.64, -2.6), pt(0.64, 2.6), pt(0.40, 3.2)], fill=steel_dk)
    d.polygon([pt(0.58, -2.0), pt(0.94, -1.4), pt(0.94, 1.4), pt(0.58, 2.0)], fill=steel_md)
    d.line([pt(0.42, -1.4), pt(0.94, -1.0)], fill=steel_hi, width=1)
    # Front blade sight + long triangular steel bayonet glistening under moonlight
    d.polygon([pt(0.86, 1.5), pt(1.16, 0.2), pt(0.86, 3.2)], fill=steel_dk)
    d.polygon([pt(0.88, 1.7), pt(1.15, 0.3), pt(0.90, 2.7)], fill=blade)
    # Gloved soldier fingers wrapping grip near base
    gx, gy = pt(0.24, 1.0)
    d.ellipse((gx - 9, gy - 7, gx + 9, gy + 7), fill=(48, 52, 62, 255), outline=outline)
    d.arc((gx - 7, gy - 5, gx + 7, gy + 5), start=200, end=340, fill=(108, 114, 128, 255), width=2)


def _gunpoint_fg_rifles(palette, force: bool = False) -> Image.Image:
    """Build crisp multi-tone foreground rifles & bayonets converging inward from corners (center wide open!)."""
    fg = Image.new("RGBA", (320, 320), (0, 0, 0, 0))
    d = ImageDraw.Draw(fg)
    # Left converging bayonets aiming inward toward defiant survivor (160, 226)
    _draw_shaded_rifle(d, -6, 322, 118, 240, side=1)
    _draw_shaded_rifle(d, -4, 274, 110, 232, side=1)
    # Right converging bayonets aiming inward toward defiant survivor (160, 226)
    _draw_shaded_rifle(d, 326, 322, 202, 240, side=-1)
    _draw_shaded_rifle(d, 324, 274, 210, 232, side=-1)
    return quantize(fg, palette, alpha_threshold=128)


def build_all(force: bool = False) -> list[str]:
    created: list[str] = []
    pal_a = load_palette("apocalypse")

    # 1. dramatic_gunpoint_standoff (animated hero prop + AI foreground rifles)
    raw_gp = _preframe_16_9(_gen_raw(
        "dramatic_gunpoint_standoff",
        "Gritty atmospheric night city ruin street background photograph seen slightly low-angle: smoking brick ruins and misty silhouettes of armed militia crowd flanking a wide central cobblestone clearing under pale moonlight mist. "
        "Keep the exact center open, ZERO foreground guns, ZERO text, ZERO speech bubbles.",
        seed=9305,
        aspect="16:9",
        force=force,
    ))
    px_gp = pixelize(raw_gp, (320, 180), pal_a, mode="scene", dither=True, dither_strength=0.06, despeckle=True)
    bg_gp = Image.new("RGBA", (320, 320), (*pal_a.colors[0], 255))
    bg_gp.paste(px_gp, (0, 140))
    bg_gp = quantize(bg_gp, pal_a)
    fg_gp = _gunpoint_fg_rifles(pal_a, force=force)
    _build_hero_portrait_front_prop(pal_a, force=force)

    gp_dir = LIBRARY / "dramatic_gunpoint_standoff"
    gp_dir.mkdir(parents=True, exist_ok=True)
    bg_gp.save(gp_dir / "bg.png")
    fg_gp.save(gp_dir / "fg.png")
    (gp_dir / "scene.json").write_text(json.dumps({
        "schema_version": 1,
        "scene_id": "dramatic_gunpoint_standoff",
        "title": "对峙 · 枪口之下",
        "template": "open_street",
        "palette": "apocalypse",
        "size": [320, 320],
        "lanes": {"far": 220, "mid": 266, "near": 298},
        "walk_x": [24, 296],
        "layers": [{"file": "bg.png", "z": "back"}, {"file": "fg.png", "z": "front"}],
        "occluders": [],
        "states": {},
        "ambient": [{"type": "effect", "kind": "steam", "rect": [30, 190, 260, 90]}],
        "light": {"shadow": "#00000066", "actor_tint": "#ffffff", "glow": "#f2b25c"},
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (gp_dir / "source.json").write_text(json.dumps({
        "origin": "dramatic_tableau_plate", "provider": "siliconflow",
        "model": "Kolors", "prompt": "dramatic_gunpoint_standoff", "seed": 9305,
        "cost_usd": 0.0, "license": "generated", "author": "soundbook_pipeline",
        "source_url": "provider://siliconflow",
        "input_hash": hashlib.sha256((gp_dir / "bg.png").read_bytes()).hexdigest()[:16],
        "created_at": CREATED_AT,
    }, indent=2) + "\n", encoding="utf-8")
    created.append("dramatic_gunpoint_standoff")

    # 2. dramatic_firelight_hands (radial hearth flicker + animated flame + animated reload hands)
    raw_fl = _preframe_16_9(_gen_raw(
        "dramatic_firelight_hands",
        "Moody realistic chiaroscuro photograph inside a dark stone bunker at night: left background brick hearth opening glowing warmly in dark shadow, weathered heavy timber table stretching across bottom half. "
        "Keep hearth fireplace interior calm and wood table clear for animated overlays, rich deep shadows, ZERO text.",
        seed=9306,
        aspect="16:9",
        force=force,
    ))
    px_fl = pixelize(raw_fl, (320, 180), pal_a, mode="scene", dither=True, dither_strength=0.06, despeckle=True)
    bg_fl = Image.new("RGBA", (320, 320), (*pal_a.colors[0], 255))
    bg_fl.paste(px_fl, (0, 140))
    bg_fl = quantize(bg_fl, pal_a)
    _build_hearth_fire_prop(pal_a)
    _build_hands_reload_prop(pal_a, force=force)

    fl_dir = LIBRARY / "dramatic_firelight_hands"
    fl_dir.mkdir(parents=True, exist_ok=True)
    bg_fl.save(fl_dir / "bg.png")
    (fl_dir / "scene.json").write_text(json.dumps({
        "schema_version": 1,
        "scene_id": "dramatic_firelight_hands",
        "title": "暗夜炉火 · 整备特写",
        "template": "room_interior",
        "palette": "apocalypse",
        "size": [320, 320],
        "lanes": {"far": 220, "mid": 266, "near": 298},
        "walk_x": [24, 296],
        "layers": [{"file": "bg.png", "z": "back"}],
        "occluders": [],
        "states": {},
        "ambient": [
            {"type": "effect", "kind": "flicker", "rect": [78, 210, 164, 96], "period": [4, 14]},
            {"type": "effect", "kind": "steam", "rect": [134, 214, 48, 42]},
        ],
        "light": {"shadow": "#00000066", "actor_tint": "#ffffff", "glow": "#f2b25c"},
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (fl_dir / "source.json").write_text(json.dumps({
        "origin": "dramatic_tableau_plate", "provider": "siliconflow",
        "model": "Kolors", "prompt": "dramatic_firelight_hands", "seed": 9306,
        "cost_usd": 0.0, "license": "generated", "author": "soundbook_pipeline",
        "source_url": "provider://siliconflow",
        "input_hash": hashlib.sha256((fl_dir / "bg.png").read_bytes()).hexdigest()[:16],
        "created_at": CREATED_AT,
    }, indent=2) + "\n", encoding="utf-8")
    created.append("dramatic_firelight_hands")

    return created


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--force", action="store_true")
    args = p.parse_args()
    print(json.dumps({"dramatic_scenes": build_all(force=args.force)}))
