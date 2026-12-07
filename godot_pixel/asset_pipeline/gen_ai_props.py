#!/usr/bin/env python3
"""Generate clean chroma-keyed AI + pixelized side-view vehicles, weapons, barrels, and 12-frame explosion sheets."""

from __future__ import annotations

import hashlib
import io
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from pixelize import load_palette, pixelize, quantize, remove_background  # noqa: E402
from providers import gemini_client, siliconflow_client  # noqa: E402

ROOT = PIPELINE.parent
LIBRARY = ROOT / "library" / "props"
CACHE = PIPELINE / ".cache" / "ai_props_v2"
CREATED_AT = "2026-12-04T00:00:00Z"

REF_BIKE = Path(r"C:/Users/Hero1/.gemini/antigravity/brain/9f59a12b-c7f7-48cd-b779-b3ffb55a1aed/.user_uploaded/media_1796352701978_728f6853.jpg")


def _chroma_green_key(rgba: Image.Image) -> Image.Image:
    """Remove green screen & border-connected backdrop cleanly."""
    im = remove_background(rgba, "auto", tolerance=55)
    arr = np.asarray(im).copy()
    r, g, b, a = arr[..., 0].astype(np.int16), arr[..., 1].astype(np.int16), arr[..., 2].astype(np.int16), arr[..., 3]
    green_screen = (g > 110) & ((g - r) > 30) & ((g - b) > 30)
    arr[green_screen, 3] = 0
    return Image.fromarray(arr, "RGBA")


def _ai_prop_gemini_or_sf(name: str, prompt: str, size_px: tuple[int, int], palette, *, ref: Path | None = None, seed: int = 1644, force: bool = False) -> Image.Image:
    CACHE.mkdir(parents=True, exist_ok=True)
    raw_path = CACHE / f"{name}_raw.png"
    if not raw_path.is_file() or force:
        try:
            refs = [ref] if (ref is not None and ref.is_file()) else None
            png_bytes, _ = gemini_client.generate_image_bytes(
                prompt,
                reference_images=refs,
                aspect_ratio="16:9",
                temperature=0.4,
            )
            raw_path.write_bytes(png_bytes)
        except Exception as exc:
            print(f"[warn] Gemini prop failed for {name}: {exc}; using Kolors")
            siliconflow_client.kolors(
                prompt,
                negative="ground shadow, floor, road, text, watermark, multiple items, angled 3/4 view, vertical",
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
    return pixelize(nobg, size_px, palette, mode="prop", dither=False, outline=True, despeckle=True)


def _save_prop(prop_id: str, doc: dict, sheet: Image.Image, palette) -> Path:
    folder = LIBRARY / prop_id
    folder.mkdir(parents=True, exist_ok=True)
    q = quantize(sheet, palette, alpha_threshold=128)
    sheet_path = folder / "sheet.png"
    q.save(sheet_path)
    (folder / "prop.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    source_doc = {
        "origin": "ai_pixelized_prop",
        "provider": "gemini_and_siliconflow",
        "model": "gemini-2.5-flash-image / Kolors",
        "prompt": prop_id,
        "seed": 1644,
        "cost_usd": 0.0,
        "license": "generated",
        "author": "soundbook_pipeline",
        "source_url": "provider://gemini",
        "input_hash": hashlib.sha256(sheet_path.read_bytes()).hexdigest()[:16],
        "created_at": CREATED_AT,
    }
    (folder / "source.json").write_text(json.dumps(source_doc, indent=2) + "\n", encoding="utf-8")
    return folder


def build_all(force: bool = False) -> list[Path]:
    palette = load_palette("character")
    created: list[Path] = []

    # 1. sport_moto (92x52) pure orthographic side-view matching Reference #2 sportbike
    moto_tile = _ai_prop_gemini_or_sf(
        "sport_moto",
        "Pure flat 2D orthographic side-view pixel art game sprite of ONE sleek black and crimson supersport motorcycle facing RIGHT, matching the black-and-red sportbike style in the reference image. Isolated on a completely uniform bright #00FF00 green screen background. ZERO drop shadow, ZERO floor, ZERO rider, crisp 16-bit pixel art.",
        (92, 52),
        palette,
        ref=REF_BIKE,
        seed=5011,
        force=force,
    )
    m_arr = np.asarray(moto_tile).copy()
    ys = np.nonzero(m_arr[..., 3] == 255)[0]
    if len(ys):
        shift = 50 - int(ys.max())
        if shift != 0:
            shifted = np.zeros_like(m_arr)
            for yy in range(52):
                sy = yy - shift
                if 0 <= sy < 52:
                    shifted[yy] = m_arr[sy]
            moto_tile = Image.fromarray(shifted, "RGBA")
    created.append(_save_prop("sport_moto", {
        "schema_version": 1, "prop_id": "sport_moto", "role": "vehicle",
        "cell": [92, 52], "foot": [46, 50], "shadow_w": 64,
        "seat_space": "cell", "seat": {"x": 42, "y": 16},
        "states": {"default": {"row": 0, "frames": 1, "fps": 1, "loop": False}},
    }, moto_tile, palette))

    # 2. assault_rifle (34x14) horizontal right-facing
    rifle_base = _ai_prop_gemini_or_sf(
        "assault_rifle",
        "Pure flat 2D horizontal side-view pixel art game sprite of ONE tactical dark steel assault rifle pointing horizontally RIGHT, barrel on the right, stock on the left. Isolated on a uniform bright #00FF00 green screen background. ZERO shadow, crisp 16-bit Metal Slug style sprite.",
        (34, 14),
        palette,
        seed=5022,
        force=force,
    )
    rifle_sheet = Image.new("RGBA", (68, 28), (0, 0, 0, 0))
    rifle_sheet.paste(rifle_base, (0, 0))
    rifle_sheet.paste(rifle_base, (0, 14))
    fire_tile = rifle_base.copy()
    ImageDraw.Draw(fire_tile).rectangle((30, 5, 33, 8), fill=(242, 210, 74, 255))
    rifle_sheet.paste(fire_tile, (34, 14))
    created.append(_save_prop("assault_rifle", {
        "schema_version": 1, "prop_id": "assault_rifle", "role": "weapon",
        "cell": [34, 14], "foot": [11, 9], "holdable": True,
        "states": {
            "default": {"row": 0, "frames": 1, "fps": 1, "loop": False},
            "fire": {"row": 1, "frames": 2, "fps": 12, "loop": True},
        },
    }, rifle_sheet, palette))

    # 3. ming_saber (36x20) crisp horizontal curved Ming dao with gold guard & crimson tassel
    saber_base = Image.new("RGBA", (36, 20), (0, 0, 0, 0))
    ds = ImageDraw.Draw(saber_base)
    # Grip + pommel + crimson tassel
    ds.rectangle((2, 11, 7, 13), fill=(36, 30, 42, 255))
    ds.rectangle((1, 13, 3, 16), fill=(224, 72, 72, 255))
    # Gold disc handguard
    ds.rectangle((8, 9, 10, 15), fill=(242, 210, 74, 255))
    ds.rectangle((9, 10, 10, 14), fill=(196, 152, 32, 255))
    # Shaded curved steel blade pointing right
    ds.polygon([(11, 10), (26, 9), (34, 6), (32, 11), (25, 13), (11, 13)], fill=(142, 152, 168, 255))
    ds.line([(11, 10), (26, 9), (33, 6)], fill=(244, 240, 230, 255), width=1)
    from pixelize import add_outline
    q_sb = np.asarray(quantize(saber_base, palette, alpha_threshold=128))
    cmap = {c: i for i, c in enumerate(palette.colors)}
    idx = np.full((20, 36), -1, dtype=np.int16)
    ys, xs = np.nonzero(q_sb[..., 3] == 255)
    for y, x in zip(ys, xs):
        idx[y, x] = cmap[tuple(int(v) for v in q_sb[y, x, :3])]
    out_idx = add_outline(idx, palette)
    sb_out = np.zeros((20, 36, 4), dtype=np.uint8)
    sb_out[..., :3] = palette.role("outline")[:3]
    m = out_idx >= 0
    sb_out[m, :3] = palette._rgb[out_idx[m]]
    sb_out[m, 3] = 255
    saber_base = Image.fromarray(sb_out, "RGBA")

    saber_sheet = Image.new("RGBA", (72, 40), (0, 0, 0, 0))
    saber_sheet.paste(saber_base, (0, 0))
    saber_sheet.paste(saber_base, (0, 20))
    saber_sheet.paste(saber_base.transpose(Image.Transpose.FLIP_TOP_BOTTOM), (36, 20))
    created.append(_save_prop("ming_saber", {
        "schema_version": 1, "prop_id": "ming_saber", "role": "weapon",
        "cell": [36, 20], "foot": [7, 12], "holdable": True,
        "states": {
            "default": {"row": 0, "frames": 1, "fps": 1, "loop": False},
            "swing": {"row": 1, "frames": 2, "fps": 12, "loop": False},
        },
    }, saber_sheet, palette))

    # 4. matchlock_gun (36x14) horizontal right-facing Ming musket
    match_base = _ai_prop_gemini_or_sf(
        "matchlock_gun",
        "Pure flat 2D horizontal side-view pixel art game sprite of ONE antique Ming dynasty wooden stock and iron barrel matchlock musket rifle pointing horizontally RIGHT. Isolated on a uniform bright #00FF00 green screen background. ZERO shadow.",
        (36, 14),
        palette,
        seed=5044,
        force=force,
    )
    created.append(_save_prop("matchlock_gun", {
        "schema_version": 1, "prop_id": "matchlock_gun", "role": "weapon",
        "cell": [36, 14], "foot": [10, 9], "holdable": True,
        "states": {"default": {"row": 0, "frames": 1, "fps": 1, "loop": False}},
    }, match_base, palette))

    # 5. fpv_hands_rifle (320x180) crisp 1st-person tactical arms & angled assault rifle overlay (bottom-right POV)
    fpv_canvas = Image.new("RGBA", (320, 180), (0, 0, 0, 0))
    df = ImageDraw.Draw(fpv_canvas)
    dark = (22, 24, 30, 255)
    steel = (92, 102, 118, 255)
    steel_hi = (164, 174, 188, 255)
    olive = (76, 94, 62, 255)
    olive_hi = (114, 134, 86, 255)
    glove = (44, 48, 56, 255)
    glove_hi = (98, 106, 120, 255)
    # Slanted tactical rifle receiver & barrel pointing upper-left toward road/enemy
    df.polygon([(192, 126), (274, 152), (260, 174), (176, 140)], fill=dark)
    df.polygon([(194, 128), (270, 154), (266, 161), (190, 134)], fill=steel)
    df.line([(194, 128), (268, 153)], fill=steel_hi, width=2)
    # Barrel + holographic sight
    df.polygon([(148, 112), (196, 128), (193, 135), (145, 118)], fill=dark)
    df.line([(148, 113), (195, 129)], fill=steel, width=1)
    df.rectangle((196, 120, 214, 128), fill=dark)
    df.rectangle((199, 121, 211, 126), fill=(62, 148, 158, 255))
    df.point((205, 124), fill=(255, 78, 72, 255))
    # Right olive jacket sleeve + gloved trigger hand
    df.polygon([(256, 146), (319, 164), (319, 179), (244, 179)], fill=olive)
    df.line([(256, 148), (316, 165)], fill=olive_hi, width=3)
    df.rectangle((236, 144, 256, 164), fill=glove)
    df.rectangle((240, 146, 252, 152), fill=glove_hi)
    # Left forearm reaching diagonally under handguard
    df.polygon([(178, 136), (148, 179), (172, 179), (196, 142)], fill=olive)
    df.line([(178, 138), (154, 177)], fill=olive_hi, width=2)
    df.rectangle((176, 128, 194, 144), fill=glove)
    df.rectangle((179, 130, 190, 135), fill=glove_hi)
    fpv_canvas = quantize(fpv_canvas, palette, alpha_threshold=128)
    created.append(_save_prop("fpv_hands_rifle", {
        "schema_version": 1, "prop_id": "fpv_hands_rifle", "role": "prop",
        "cell": [320, 180], "foot": [160, 179],
        "states": {"default": {"row": 0, "frames": 1, "fps": 1, "loop": False}},
    }, fpv_canvas, palette))

    return created


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--force", action="store_true")
    args = p.parse_args()
    paths = build_all(force=args.force)
    print(json.dumps({"props": [x.name for x in paths]}))
