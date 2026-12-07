#!/usr/bin/env python3
"""Generate reference-guided AI pixel art scenes with clean ground lanes and parallax layers."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
from pathlib import Path

from PIL import Image

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from pixelize import load_palette, pixelize, quantize  # noqa: E402
from providers import gemini_client, siliconflow_client  # noqa: E402

ROOT = PIPELINE.parent
LIBRARY = ROOT / "library" / "scenes"
CACHE = PIPELINE / ".cache" / "ai_scenes"
CREATED_AT = "2026-12-04T00:00:00Z"

REF_IMAGES = [
    Path(r"C:/Users/Hero1/.gemini/antigravity/brain/9f59a12b-c7f7-48cd-b779-b3ffb55a1aed/.user_uploaded/media_1796352685994_2e93b61d.jpg"),
    Path(r"C:/Users/Hero1/.gemini/antigravity/brain/9f59a12b-c7f7-48cd-b779-b3ffb55a1aed/.user_uploaded/media_1796352701978_728f6853.jpg"),
]

SCENE_PROMPTS = {
    "ming_river_dock": {
        "title": "南明寒江古渡",
        "palette": "ming",
        "template": "waterfront_road",
        "size": [480, 320],
        "lanes": {"far": 276, "mid": 286, "near": 298},
        "walk_x": [24, 456],
        "ambient": [{"type": "effect", "kind": "rain"}],
        "prompt": (
            "Match the exact crisp 16-bit side-view pixel art aesthetic, pixel grid unity, and atmospheric depth of the reference images. "
            "Side-view orthographic 2D game stage background of a late Ming Dynasty misty rainy river pier at dusk. "
            "Upper third: pale misty distant mountain ridges and overcast twilight clouds. "
            "Midground: weathered timber dockhouse with upturned eaves, glowing warm amber paper lanterns, tattered crimson Ming banners, and a wooden warship junk moored in the misty river. "
            "Bottom third (y 70%-100%): wide, flat, unobstructed wet flagstone pier street running horizontally left-to-right for characters to walk and fight on. "
            "NO characters, NO people, NO text, NO watermarks, NO UI."
        ),
    },
    "ming_city_wall_rain": {
        "title": "南明雨夜城楼",
        "palette": "ming",
        "template": "open_street",
        "size": [480, 320],
        "lanes": {"far": 276, "mid": 286, "near": 298},
        "walk_x": [24, 456],
        "ambient": [{"type": "effect", "kind": "rain"}],
        "prompt": (
            "Match the exact crisp 16-bit side-view pixel art aesthetic and atmospheric perspective of the snow mountain reference image. "
            "Side-view orthographic 2D game stage background of a late Ming Dynasty stone city fortress wall and watchtower gatehouse in a rainy night. "
            "Upper third: dark slate night sky, moonlit storm clouds, and misty distant hills. "
            "Midground: detailed stone brickwork battlements, curved tiled Chinese watchtower roof, warm glowing hanging lanterns illuminating wet stone, crimson tattered Ming war flags. "
            "Bottom third (y 70%-100%): flat horizontal wet cobblestone fortress courtyard street running cleanly across the frame. "
            "NO characters, NO soldiers, NO text, NO watermarks, NO play button icon, NO circular UI symbols."
        ),
    },
    "ming_street_night": {
        "title": "明末江南雨巷",
        "palette": "ming",
        "template": "street_storefront",
        "size": [480, 320],
        "lanes": {"far": 268, "mid": 282, "near": 296},
        "walk_x": [24, 456],
        "ambient": [{"type": "effect", "kind": "rain"}],
        "prompt": (
            "Match the exact crisp 16-bit side-view pixel art aesthetic and warm-vs-cool lighting of the second reference image. "
            "Side-view orthographic 2D game stage background of a late Ming Dynasty Jiangnan rainy night street. "
            "Midground: whitewashed walls with dark tiled horse-head gables, wooden tavern storefronts with warm golden paper windows and glowing red lanterns casting reflections. "
            "Bottom third (y 70%-100%): flat horizontal wet slate cobblestone street with puddles. "
            "NO characters, NO people, NO text, NO watermarks."
        ),
    },
    "apoc_ruined_street": {
        "title": "末日废墟长街",
        "palette": "apocalypse",
        "template": "open_street",
        "size": [480, 320],
        "lanes": {"far": 268, "mid": 282, "near": 296},
        "walk_x": [24, 456],
        "ambient": [{"type": "effect", "kind": "steam", "rect": [140, 224, 36, 26]}],
        "prompt": (
            "Match the exact crisp 16-bit side-view pixel art aesthetic and rich hand-crafted pixel detail of the reference images (Metal Slug / indie pixel art quality). "
            "Side-view orthographic 2D game stage background of a post-apocalyptic ruined city street at fiery dusk. "
            "Upper third: hazy orange-brown twilight sky with broken distant skyscrapers and collapsed highway overpass silhouettes. "
            "Midground: crumbling brick storefronts, rusted neon sign frames, overgrown vines, glowing barrel embers, concrete rubble along the sidewalk. "
            "Bottom third (y 70%-100%): wide, flat, cracked asphalt street running horizontally across the frame for side-scrolling combat. "
            "NO characters, NO vehicles in the center road, NO text, NO watermarks."
        ),
    },
    "apoc_highway_outpost": {
        "title": "末日高架哨站",
        "palette": "apocalypse",
        "template": "waterfront_road",
        "size": [480, 320],
        "lanes": {"far": 274, "mid": 286, "near": 298},
        "walk_x": [24, 456],
        "ambient": [{"type": "effect", "kind": "flicker", "rect": [220, 175, 42, 34]}],
        "prompt": (
            "Pure flat 2D side-scrolling game stage background (like Metal Slug or the second convenience-store reference image). "
            "A post-apocalyptic wasteland roadside gas station outpost at fiery sunset. "
            "ALL buildings, rusted steel canopy, watchtower, and gas pumps sit STRICTLY in the middle band (above 75% height), raised on a concrete curb sidewalk. "
            "The ENTIRE bottom 25% of the image (y 75%-100%) MUST be a wide, completely flat, unobstructed horizontal dark cracked asphalt road running left-to-right across the full width, with NO foreground obstacles and NO receding perspective road. "
            "NO characters, NO vehicles, NO text, NO watermarks, NO play button icon."
        ),
    },
    "urban_konbini_night": {
        "title": "雨夜街角便利店",
        "palette": "night",
        "template": "street_storefront",
        "size": [480, 320],
        "lanes": {"far": 274, "mid": 286, "near": 298},
        "walk_x": [24, 456],
        "ambient": [{"type": "effect", "kind": "window_glow", "rect": [66, 152, 188, 72]}],
        "prompt": (
            "Match the exact crisp 16-bit side-view pixel art layout of the second reference image (convenience store at night). "
            "Side-view orthographic 2D game stage background of an East Asian street corner convenience store at night. "
            "Upper sky: cool twilight indigo sky with muted distant city apartment silhouettes. "
            "Midground (y 25%-74%): glowing convenience store storefront on a raised sidewalk curb with warm-lit glass windows, striped awning, and utility pole. "
            "Bottom 26% (y 74%-100%): wide, completely unobstructed flat dark wet asphalt road running horizontally left-to-right across the entire bottom edge for a motorcycle to ride cleanly along the street. "
            "NO characters, NO motorcycles, NO text, NO watermarks, NO play button icon."
        ),
    },
    "desert_grand_highway": {
        "title": "荒漠大峡谷公路",
        "palette": "apocalypse",
        "template": "waterfront_road",
        "size": [640, 320],
        "lanes": {"far": 226, "mid": 266, "near": 298},
        "walk_x": [24, 616],
        "ambient": [],
        "prompt": (
            "Match the exact crisp 16-bit landscape depth of the first snow-mountain reference image, reimagined in an arid red-rock desert canyon valley. "
            "Scenic side-scrolling pixel art background: monumental red sandstone buttes and mesas stretching across the middle distance under a warm golden desert horizon with sparse desert sagebrush along a sandy embankment. "
            "Bottom 22% (y 78%-100%): flat horizontal cracked desert asphalt highway running left-to-right across the entire width. "
            "NO characters, NO vehicles, NO text, NO watermarks."
        ),
    },
    "mountain_pass_vista": {
        "title": "暮色盘山公路",
        "palette": "night",
        "template": "waterfront_road",
        "size": [640, 320],
        "lanes": {"far": 228, "mid": 266, "near": 298},
        "walk_x": [24, 616],
        "ambient": [],
        "prompt": (
            "Match the exact crisp 16-bit pixel art atmospheric depth of the first snow-mountain reference image. "
            "Ultra-wide panoramic alpine mountain pass overlook at twilight dusk: soaring misty blue-slate peaks with snow ridges, distant winding cliffside valley below, crisp roadside steel guardrail and orange chevron curve signs on the shoulder. "
            "Lower 30% (y 70%-100%): clean flat dark asphalt mountain highway sweeping horizontally left-to-right across the bottom edge. "
            "NO characters, NO motorcycles, NO text, NO watermarks."
        ),
    },
}


def _generate_raw(scene_id: str, cfg: dict, refs: list[Path], force: bool = False) -> tuple[Image.Image, dict]:
    CACHE.mkdir(parents=True, exist_ok=True)
    cached_png = CACHE / f"{scene_id}_raw.png"
    cached_meta = CACHE / f"{scene_id}_raw.json"
    if cached_png.is_file() and cached_meta.is_file() and not force:
        with Image.open(cached_png) as im:
            im.load()
            return im.convert("RGBA"), json.loads(cached_meta.read_text(encoding="utf-8"))

    # Primary: Gemini Image with user's reference images for style consistency
    try:
        png_bytes, meta = gemini_client.generate_image_bytes(
            cfg["prompt"],
            reference_images=refs,
            aspect_ratio="16:9" if cfg["size"][0] > cfg["size"][1] else "1:1",
            temperature=0.6,
        )
        with Image.open(io.BytesIO(png_bytes)) as im:
            im.load()
            rgba = im.convert("RGBA")
        rgba.save(cached_png)
        cached_meta.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return rgba, meta
    except Exception as exc:
        print(f"[warn] Gemini failed for {scene_id}: {exc}; falling back to SiliconFlow Kolors")
        sf_out = CACHE / f"{scene_id}_sf.png"
        siliconflow_client.kolors(
            cfg["prompt"],
            negative="blurry, 3d render, photorealistic, text, watermark, characters, people",
            size=(1024, 1024),
            seed=1644 + abs(hash(scene_id)) % 10000,
            out=sf_out,
        )
        with Image.open(sf_out) as im:
            im.load()
            rgba = im.convert("RGBA")
        meta = {"provider": "siliconflow", "model": "Kwai-Kolors/Kolors", "size": list(rgba.size)}
        rgba.save(cached_png)
        cached_meta.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return rgba, meta


def build_scene(scene_id: str, cfg: dict, out_root: Path, refs: list[Path], force: bool = False) -> Path:
    folder = out_root / scene_id
    folder.mkdir(parents=True, exist_ok=True)
    palette = load_palette(cfg["palette"])
    w, h = cfg["size"]

    raw_img, meta = _generate_raw(scene_id, cfg, refs, force=force)
    # Place 16:9 stage artwork across the active stage window (y=72..320 for 480x320, or y=60..320 for 320x320)
    # and fill top sky smoothly from top pixel band so 320x320 master has seamless sky above landscape viewport.
    stage_h = 248 if w >= 480 else 260
    px_stage = pixelize(raw_img, (w, stage_h), palette, mode="scene", dither=True, dither_strength=0.05, despeckle=True)
    sky_ramp = palette.ramps.get("sky", palette.colors[:4])
    bg = Image.new("RGBA", (w, h), (*sky_ramp[0], 255))
    top_h = h - stage_h
    if scene_id == "urban_konbini_night":
        # Shift storefront up so a clean 48px horizontal wet asphalt road sits at y=272..320
        road_h = 48
        store_y = max(0, h - road_h - stage_h)
        bg.paste(px_stage, (0, store_y))
        from PIL import ImageDraw
        dr = ImageDraw.Draw(bg)
        road_ramp = palette.ramps.get("road", palette.colors[:4])
        sidewalk = palette.ramps.get("sidewalk", road_ramp)
        dr.rectangle((0, h - road_h, w, h - road_h + 6), fill=(*sidewalk[-1], 255))
        dr.rectangle((0, h - road_h + 6, w, h - road_h + 9), fill=(*road_ramp[0], 255))
        dr.rectangle((0, h - road_h + 9, w, h), fill=(*road_ramp[1], 255))
        # Crisp dashed road center line + wet warm storefront puddle glow
        for dx in range(16, w, 40):
            dr.rectangle((dx, h - 18, dx + 18, h - 16), fill=(*palette.role("glow")[:3], 255))
    elif scene_id in ("desert_grand_highway", "mountain_pass_vista"):
        # Frame grand landscape sky/mountains cleanly in landscape window y=140..274 and pave a crisp horizontal road at y=274..320
        from PIL import ImageDraw
        crop_y = 66 if scene_id == "mountain_pass_vista" else 20
        px_grand = pixelize(raw_img, (w, 224), palette, mode="scene", dither=True, dither_strength=0.05, despeckle=True)
        bg.paste(px_grand, (0, crop_y))
        dr = ImageDraw.Draw(bg)
        road_ramp = palette.ramps.get("road", palette.colors[:4])
        ground_ramp = palette.ramps.get("ground", palette.colors[4:8])
        shoulder_c = ground_ramp[min(1, len(ground_ramp) - 1)]
        asphalt_c = road_ramp[min(1, len(road_ramp) - 1)]
        curb_c = road_ramp[0]
        if scene_id == "desert_grand_highway":
            dr.rectangle((0, 260, w, 274), fill=(*shoulder_c, 255))
            # Scattered sandstone pebbles & desert scrub tufts along highway shoulder
            for px in range(12, w - 12, 34):
                dr.rectangle((px, 264 + (px % 5), px + 6, 266 + (px % 5)), fill=(*ground_ramp[0], 255))
                if px % 68 == 12:
                    dr.rectangle((px + 14, 258, px + 20, 262), fill=(*palette.colors[min(18, len(palette.colors) - 1)], 255))
        dr.rectangle((0, 274, w, 277), fill=(*curb_c, 255))
        dr.rectangle((0, 277, w, h), fill=(*asphalt_c, 255))
        # Subtle worn shoulder edge line + dashed yellow highway divider
        line_c = palette.role("glow")[:3]
        dr.rectangle((0, 280, w, 281), fill=(*ground_ramp[-1], 255))
        for dx in range(12, w, 44):
            dr.rectangle((dx, 300, dx + 20, 301), fill=(*line_c, 255))
            dr.rectangle((dx, 303, dx + 20, 304), fill=(*line_c, 255))
    else:
        if top_h > 0:
            from PIL import ImageDraw
            d_sky = ImageDraw.Draw(bg)
            d_sky.rectangle((0, 0, w, top_h // 2), fill=(*sky_ramp[0], 255))
            d_sky.rectangle((0, top_h // 2, w, top_h), fill=(*sky_ramp[min(1, len(sky_ramp) - 1)], 255))
        bg.paste(px_stage, (0, top_h))
    bg = quantize(bg, palette)
    bg.save(folder / "bg.png")

    scene_doc = {
        "schema_version": 1,
        "scene_id": scene_id,
        "title": cfg["title"],
        "template": cfg["template"],
        "palette": cfg["palette"],
        "size": cfg["size"],
        "lanes": cfg["lanes"],
        "walk_x": cfg["walk_x"],
        "layers": [{"file": "bg.png", "z": "back"}],
        "occluders": [],
        "states": {},
        "ambient": cfg["ambient"],
        "light": {
            "shadow": palette.roles.get("shadow", "#00000066"),
            "actor_tint": palette.roles.get("actor_tint", "#ffffff"),
            "glow": palette.roles.get("glow", "#ffffff"),
        },
    }
    (folder / "scene.json").write_text(json.dumps(scene_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    source_doc = {
        "origin": "ai_reference_pixelized",
        "provider": meta.get("provider", "gemini"),
        "model": meta.get("model", "gemini-2.5-flash-image"),
        "prompt": cfg["prompt"][:240],
        "seed": 1644,
        "cost_usd": 0.0,
        "license": "generated",
        "author": "ai_pipeline",
        "source_url": f"provider://{meta.get('provider', 'gemini')}",
        "input_hash": hashlib.sha256((folder / "bg.png").read_bytes()).hexdigest()[:16],
        "created_at": CREATED_AT,
    }
    (folder / "source.json").write_text(json.dumps(source_doc, indent=2) + "\n", encoding="utf-8")
    return folder


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=LIBRARY)
    parser.add_argument("--only", nargs="*", default=None)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    refs = [p for p in REF_IMAGES if p.is_file()]
    selected = {k: v for k, v in SCENE_PROMPTS.items() if not args.only or k in args.only}
    scene_dirs = [build_scene(sid, cfg, args.out, refs, force=args.force) for sid, cfg in selected.items()]

    wall_dir = ROOT / "output" / "stage3_wallpapers"
    wall_dir.mkdir(parents=True, exist_ok=True)
    thumbs: list[Image.Image] = []
    for sdir in scene_dirs:
        bg = Image.open(sdir / "bg.png").convert("RGBA")
        crop = bg.crop((0, 110, 320, 290))
        wall = crop.resize((1280, 720), Image.Resampling.NEAREST)
        wall.save(wall_dir / f"{sdir.name}.png")
        thumbs.append(crop.resize((320, 180), Image.Resampling.NEAREST))

    rows = max(1, (len(thumbs) + 2) // 3)
    sheet = Image.new("RGBA", (320 * 3 + 32, 180 * rows + 8 * (rows + 1)), (16, 18, 24, 255))
    for i, th in enumerate(thumbs):
        c, r = i % 3, i // 3
        sheet.paste(th, (8 + c * 328, 8 + r * 188))
    contact = ROOT / "output" / "stage3_scenes_contact_sheet.png"
    sheet.save(contact)
    print(json.dumps({"scenes": [p.name for p in scene_dirs], "contact_sheet": str(contact)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
