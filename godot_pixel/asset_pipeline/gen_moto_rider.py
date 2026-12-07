#!/usr/bin/env python3
"""Generate cohesive 96x64 moto_rider character + compact 68x38 parked sport_moto prop."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from pixelize import Palette, add_outline, load_palette, pixelize, quantize, remove_background  # noqa: E402
from providers import gemini_client, siliconflow_client  # noqa: E402

ROOT = PIPELINE.parent
LIBRARY = ROOT / "library"
CACHE = PIPELINE / ".cache" / "ai_props_v2"
CREATED_AT = "2026-12-04T00:00:00Z"

CELL_W = 96
CELL_H = 64
FOOT_X = 48
FOOT_Y = 60

REF_1 = Path(r"C:/Users/Hero1/.gemini/antigravity/brain/9f59a12b-c7f7-48cd-b779-b3ffb55a1aed/.user_uploaded/media_1796352685994_2e93b61d.jpg")
REF_2 = Path(r"C:/Users/Hero1/.gemini/antigravity/brain/9f59a12b-c7f7-48cd-b779-b3ffb55a1aed/.user_uploaded/media_1796352701978_728f6853.jpg")


def _chroma_green_key(rgba: Image.Image) -> Image.Image:
    im = remove_background(rgba, "auto", tolerance=55)
    arr = np.asarray(im).copy()
    r, g, b = arr[..., 0].astype(np.int16), arr[..., 1].astype(np.int16), arr[..., 2].astype(np.int16)
    green_screen = (g > 110) & ((g - r) > 30) & ((g - b) > 30)
    arr[green_screen, 3] = 0
    return Image.fromarray(arr, "RGBA")


def _build_moto_rider_base(force: bool = False) -> Image.Image:
    CACHE.mkdir(parents=True, exist_ok=True)
    raw_path = CACHE / "moto_rider_raw.png"
    prompt = (
        "Pure flat 2D orthographic side-view pixel art game sprite of ONE sleek black-and-red supersport motorcycle "
        "facing RIGHT with a rider wearing a dark full-face visor helmet, bright yellow biker jacket, and dark pants "
        "leaned forward gripping the handlebars with both feet on the footpegs. "
        "Isolated on a completely uniform bright #00FF00 green screen background. "
        "ZERO drop shadow, ZERO road, ZERO floor, crisp 16-bit pixel art matching the reference style."
    )
    if not raw_path.is_file() or force:
        try:
            refs = [p for p in (REF_1, REF_2) if p.is_file()]
            png_bytes, _ = gemini_client.generate_image_bytes(
                prompt,
                reference_images=refs,
                aspect_ratio="16:9",
                temperature=0.4,
            )
            raw_path.write_bytes(png_bytes)
        except Exception as exc:
            print(f"[warn] Gemini moto_rider failed: {exc}; falling back to Kolors")
            siliconflow_client.kolors(
                prompt,
                negative="ground shadow, floor, road, text, watermark, multiple bikes, 3/4 view",
                size=(1024, 1024),
                seed=6011,
                out=raw_path,
            )
    with Image.open(raw_path) as im:
        im.load()
        rgba = im.convert("RGBA")
    nobg = _chroma_green_key(rgba)
    arr = np.asarray(nobg)
    ys, xs = np.nonzero(arr[..., 3] > 0)
    if len(ys) > 20 and len(xs) > 20:
        nobg = nobg.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))

    # Build rich 48-color character palette from rider+bike
    rgb_only = Image.fromarray(np.where((np.asarray(nobg)[..., 3] >= 128)[..., None], np.asarray(nobg)[..., :3], 0), "RGB")
    q = rgb_only.quantize(colors=46, method=Image.Quantize.MEDIANCUT)
    raw_pal = q.getpalette() or []
    colors: list[str] = ["#1a1024"]
    seen = {(0x1A, 0x10, 0x24)}
    for i in range(0, min(len(raw_pal), 46 * 3), 3):
        rgb = (raw_pal[i], raw_pal[i + 1], raw_pal[i + 2])
        if rgb not in seen:
            seen.add(rgb)
            colors.append("#%02x%02x%02x" % rgb)
    palette = Palette("moto_rider_pal", colors, roles={"outline": "#1a1024", "shadow": "#00000066", "actor_tint": "#ffffff"})
    # Pixelize to 82x54 and center-bottom inside 96x64 cell so height is ~52-55px (matches 50px standing chars)
    px_inner = pixelize(nobg, (82, 54), palette, mode="sprite", dither=False, outline=True, despeckle=True)
    px = Image.new("RGBA", (CELL_W, CELL_H), (0, 0, 0, 0))
    px.paste(px_inner, ((CELL_W - 82) // 2, FOOT_Y - 53))
    return px, palette


def _pin_foot(tile: Image.Image) -> Image.Image:
    arr = np.asarray(tile).copy()
    ys = np.nonzero(arr[..., 3] == 255)[0]
    if len(ys):
        shift = FOOT_Y - int(ys.max())
        if shift != 0:
            shifted = np.zeros_like(arr)
            for yy in range(CELL_H):
                sy = yy - shift
                if 0 <= sy < CELL_H:
                    shifted[yy] = arr[sy]
            arr = shifted
    return Image.fromarray(arr, "RGBA")


def _build_angle_tile(cache_name: str, prompt: str, size_px: tuple[int, int], palette: Palette, seed: int, force: bool = False) -> Image.Image:
    CACHE.mkdir(parents=True, exist_ok=True)
    raw_path = CACHE / f"{cache_name}_raw.png"
    if not raw_path.is_file() or force:
        try:
            refs = [p for p in (REF_1, REF_2) if p.is_file()]
            png_bytes, _ = gemini_client.generate_image_bytes(
                prompt,
                reference_images=refs,
                aspect_ratio="1:1",
                temperature=0.4,
            )
            raw_path.write_bytes(png_bytes)
        except Exception as exc:
            print(f"[warn] Gemini {cache_name} failed: {exc}; falling back to Kolors")
            siliconflow_client.kolors(
                prompt,
                negative="ground shadow, floor, road, text, watermark, multiple bikes",
                size=(1024, 1024),
                seed=seed,
                out=raw_path,
            )
    with Image.open(raw_path) as im:
        im.load()
        rgba = im.convert("RGBA")
    nobg = _chroma_green_key(rgba)
    arr = np.asarray(nobg)
    ys, xs = np.nonzero(arr[..., 3] > 0)
    if len(ys) > 20 and len(xs) > 20:
        nobg = nobg.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))
    px_inner = pixelize(nobg, size_px, palette, mode="sprite", dither=False, outline=True, despeckle=True)
    px = Image.new("RGBA", (CELL_W, CELL_H), (0, 0, 0, 0))
    px.paste(px_inner, ((CELL_W - size_px[0]) // 2, FOOT_Y - size_px[1] + 1))
    return _pin_foot(px)


def _shave_ground_plank(tile: Image.Image) -> Image.Image:
    """Remove flat concrete ground planks under wheels so ONLY rounded black tires touch y=60."""
    arr = np.asarray(tile).copy()
    ys = np.nonzero(arr[..., 3] == 255)[0]
    if not len(ys):
        return tile
    bot = int(ys.max())
    for yy in range(max(0, bot - 6), bot + 1):
        row_xs = np.nonzero(arr[yy, :, 3] == 255)[0]
        if len(row_xs) > 22:
            for xx in row_xs:
                lum = int(arr[yy, xx, :3].mean())
                r, g, b = int(arr[yy, xx, 0]), int(arr[yy, xx, 1]), int(arr[yy, xx, 2])
                # Strip flat concrete slabs / horizontal streaks beneath or outside wheels
                if (lum >= 55 and abs(r - b) < 28) or (yy >= bot - 2 and (xx < 34 or xx > 58)):
                    arr[yy, xx, 3] = 0
    return Image.fromarray(arr, "RGBA")


def build_moto_rider(force: bool = False) -> Path:
    base_tile, palette = _build_moto_rider_base(force=force)
    base_tile = _pin_foot(base_tile)
    front_tile = _build_angle_tile(
        "moto_rider_front",
        "Real-style crisp 16-bit pixel art game sprite of ONE sleek black-and-red supersport motorcycle facing FRONT-3/4 TOWARD CAMERA with glowing white twin headlights, ridden by a biker wearing a dark full-face visor helmet and bright yellow racing jacket. Isolated on pure solid bright #00FF00 green screen background, ZERO drop shadow, ZERO road.",
        (56, 54),
        palette,
        seed=6022,
        force=force,
    )
    front_tile = _pin_foot(_shave_ground_plank(front_tile))

    # Use clean, unmistakable rear-chase motorcycle + yellow-jacket rider sprite from gen_vehicles for 'back' view
    from gen_vehicles import _build_moto_rear_sheet
    _, rear_spr = _build_moto_rear_sheet()
    back_tile = Image.new("RGBA", (CELL_W, CELL_H), (0, 0, 0, 0))
    back_tile.paste(rear_spr, ((CELL_W - rear_spr.width) // 2, FOOT_Y - rear_spr.height + 2))
    q_bt = np.asarray(quantize(back_tile, palette, alpha_threshold=128))
    cmap = {c: i for i, c in enumerate(palette.colors)}
    idx = np.full((CELL_H, CELL_W), -1, dtype=np.int16)
    ys_b, xs_b = np.nonzero(q_bt[..., 3] == 255)
    for yy, xx in zip(ys_b, xs_b):
        idx[yy, xx] = cmap[tuple(int(v) for v in q_bt[yy, xx, :3])]
    out_idx = add_outline(idx, palette)
    bt_out = np.zeros((CELL_H, CELL_W, 4), dtype=np.uint8)
    m = out_idx >= 0
    bt_out[m, :3] = palette._rgb[out_idx[m]]
    bt_out[m, 3] = 255
    back_tile = _pin_foot(Image.fromarray(bt_out, "RGBA"))

    folder = LIBRARY / "characters" / "moto_rider"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "palette.json").write_text(json.dumps({
        "name": "moto_rider_pal", "colors": palette.hex_colors, "roles": palette.roles,
    }, indent=2) + "\n", encoding="utf-8")

    def _animate_view(tile: Image.Image, mode_v: str) -> list[Image.Image]:
        frames_out: list[Image.Image] = []
        for f_i in range(4):
            fr = tile.copy()
            d = ImageDraw.Draw(fr)
            if mode_v == "front" and f_i % 2 == 0:
                d.rectangle((46, 40, 50, 42), fill=(235, 245, 255, 255))
            elif mode_v == "back" and f_i % 2 == 0:
                d.rectangle((46, 37, 49, 39), fill=(255, 196, 160, 255))
            fr = quantize(fr, palette, alpha_threshold=128)
            fr = _pin_foot(fr)
            frames_out.append(fr)
        return frames_out

    view_frames = {
        "front": _animate_view(front_tile, "front"),
        "side": _animate_view(base_tile, "side"),
        "back": _animate_view(back_tile, "back"),
    }

    # All contract actions map smoothly onto the multi-angle bike+rider frames
    actions = [
        ("idle", 2, 4, True, None),
        ("walk", 4, 10, True, 8),
        ("run", 4, 12, True, 12),
        ("ride", 4, 12, True, 12),
        ("reach", 2, 6, False, None),
        ("use", 2, 6, False, None),
        ("react", 2, 8, False, None),
        ("sit", 2, 4, True, None),
    ]
    max_cols = 4
    total_rows = len(actions) * 3
    sheet = Image.new("RGBA", (max_cols * CELL_W, total_rows * CELL_H), (0, 0, 0, 0))
    actions_doc: dict = {}
    row_cursor = 0
    for name, fcount, fps, loop, stride in actions:
        dirs_doc: dict = {}
        for view in ("front", "side", "back"):
            hands: list[list[int]] = []
            vf = view_frames[view]
            for col in range(fcount):
                tile = vf[col % len(vf)]
                sheet.paste(tile, (col * CELL_W, row_cursor * CELL_H))
                # Pick opaque anchor near handlebar
                arr_t = np.asarray(tile)
                ys, xs = np.nonzero(arr_t[..., 3] == 255)
                hx, hy = (50 if view != "side" else 58), 30
                if arr_t[hy, hx, 3] != 255 and len(ys):
                    best = int(np.argmin((xs - hx) ** 2 + (ys - hy) ** 2))
                    hx, hy = int(xs[best]), int(ys[best])
                hands.append([hx, hy])
            dirs_doc[view] = {"row": row_cursor, "hand": hands}
            row_cursor += 1
        entry = {"frames": fcount, "fps": fps, "loop": loop, "directions": dirs_doc}
        if stride is not None:
            entry["stride_px"] = stride
        actions_doc[name] = entry

    sheet_path = folder / "sheet.png"
    sheet.save(sheet_path)

    arr0 = np.asarray(view_frames["side"][0])
    ys0 = np.nonzero(arr0[..., 3] == 255)[0]
    measured_h = int(ys0.max() - ys0.min() + 1)

    (folder / "character.json").write_text(json.dumps({
        "schema_version": 1,
        "char_id": "moto_rider",
        "title": "机车骑手",
        "cell": [CELL_W, CELL_H],
        "foot": [FOOT_X, FOOT_Y],
        "shadow_w": 56,
        "height_px": measured_h,
        "persona": {"age": "adult", "gender": "f", "build": "slim"},
        "actions": actions_doc,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    (folder / "source.json").write_text(json.dumps({
        "origin": "ai_pixelized_vehicle_rider",
        "provider": "gemini_and_siliconflow",
        "model": "gemini-2.5-flash-image / Kolors",
        "prompt": "cohesive side-view sportbike with rider",
        "seed": 6011,
        "cost_usd": 0.0,
        "license": "generated",
        "author": "soundbook_pipeline",
        "source_url": "provider://gemini",
        "input_hash": hashlib.sha256(sheet_path.read_bytes()).hexdigest()[:16],
        "created_at": CREATED_AT,
    }, indent=2) + "\n", encoding="utf-8")

    # Parked side view uses the shared metre model (about 49 px tall), not the old 68x38 cell.
    moto_raw = CACHE / "sport_moto_raw.png"
    if moto_raw.is_file():
        from side_vehicle_draw import pack_parked_sport_moto
        pack_parked_sport_moto(moto_raw)

    return folder


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--force", action="store_true")
    args = p.parse_args()
    out = build_moto_rider(force=args.force)
    print(json.dumps({"moto_rider": str(out)}))
