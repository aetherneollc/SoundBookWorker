#!/usr/bin/env python3
"""Generate 4-layer parallax pixel scenes with Oklab atmospheric perspective."""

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

from pixelize import load_palette, pixelize, quantize, srgb_to_oklab  # noqa: E402

ROOT = PIPELINE.parent
LIBRARY = ROOT / "library" / "scenes"
CREATED_AT = "2026-12-04T00:00:00Z"

PARALLAX_LAYERS = (
    ("sky_far.png", 0.15),
    ("vista_far.png", 0.35),
    ("mid_main.png", 0.72),
    ("near_ground.png", 1.0),
)

SCENE_CONFIGS = {
    "apoc_ruined_street": {
        "title": "末日废墟长街",
        "palette": "apocalypse",
        "template": "open_street",
        "size": [480, 320],
        "lanes": {"far": 268, "mid": 282, "near": 296},
        "walk_x": [24, 456],
        "ambient": [
            {"type": "effect", "kind": "steam", "rect": [140, 224, 36, 26]},
            {"type": "effect", "kind": "dust_haze"},
            {"type": "effect", "kind": "embers"},
        ],
        "kind": "apoc_street",
        "era": "post_apoc",
        "world": "apocalypse",
        "wet_ground": False,
        "iso_anchor": {"map": "iso_wasteland_stronghold", "iso_xy": [355, 220], "scene_xy": [354, 282]},
        "landmarks": [
            {"id": "concrete_cover", "x": 354, "y": 296, "iso_map": "iso_wasteland_stronghold", "iso_xy": [355, 260]},
            {"id": "burned_block", "x": 156, "y": 268, "iso_map": "iso_wasteland_stronghold", "iso_xy": [211, 320]},
        ],
        "point_lights": [
            {"id": "wreck_fire", "x": 156, "y": 214, "radius": 88, "color": "#f38f30", "intensity": 1.05},
            {"id": "ember_barrel", "x": 390, "y": 228, "radius": 64, "color": "#e06028", "intensity": 0.8},
        ],
        "shelter_rects": [[300, 118, 150, 52]],
        "occluder": {
            "id": "concrete_cover_column",
            "file": "occ_cover_column.png",
            "pos": [332, 140],
            "base_y": 308,
            "size": [44, 168],
            "paint": "cover_column",
        },
        "fg_paint": "slab_overhang",
    },
    "apoc_highway_outpost": {
        "title": "末日高架哨站",
        "palette": "apocalypse",
        "template": "waterfront_road",
        "size": [480, 320],
        "lanes": {"far": 274, "mid": 286, "near": 298},
        "walk_x": [24, 456],
        "ambient": [
            {"type": "effect", "kind": "flicker", "rect": [220, 175, 42, 34]},
            {"type": "effect", "kind": "dust_haze"},
            {"type": "effect", "kind": "embers"},
        ],
        "kind": "apoc_outpost",
        "era": "post_apoc",
        "world": "apocalypse",
        "wet_ground": False,
        "iso_anchor": {"map": "iso_wasteland_stronghold", "iso_xy": [290, 120], "scene_xy": [256, 274]},
        "landmarks": [
            {"id": "rusted_fuel_pump", "x": 256, "y": 286, "iso_map": "iso_wasteland_stronghold", "iso_xy": [290, 180]},
            {"id": "highway_bastion", "x": 120, "y": 250, "iso_map": "iso_wasteland_stronghold", "iso_xy": [156, 155]},
        ],
        "point_lights": [
            {"id": "pump_lamp", "x": 256, "y": 204, "radius": 78, "color": "#fbc952", "intensity": 1.0},
            {"id": "guard_lamp", "x": 148, "y": 156, "radius": 70, "color": "#fff2b0", "intensity": 0.85},
        ],
        "shelter_rects": [[180, 132, 150, 48]],
        "occluder": {
            "id": "rusted_fuel_pump",
            "file": "occ_fuel_pump.png",
            "pos": [228, 176],
            "base_y": 308,
            "size": [56, 132],
            "paint": "fuel_pump",
        },
        "fg_paint": "corrugated_awning",
    },
    "ming_city_wall_rain": {
        "title": "南明雨夜城楼",
        "palette": "ming",
        "template": "open_street",
        "size": [480, 320],
        "lanes": {"far": 276, "mid": 286, "near": 298},
        "walk_x": [24, 456],
        "ambient": [{"type": "effect", "kind": "rain"}],
        "kind": "ming_wall",
        "era": "ming_1644",
        "world": "ming",
        "wet_ground": True,
        "iso_anchor": {"map": "iso_ming_walled_city", "iso_xy": [312, 130], "scene_xy": [240, 186]},
        "landmarks": [
            {"id": "city_gate", "x": 240, "y": 186, "iso_map": "iso_ming_walled_city", "iso_xy": [312, 130]},
            {"id": "west_wall", "x": 96, "y": 220, "iso_map": "iso_ming_walled_city", "iso_xy": [220, 145]},
        ],
        "point_lights": [
            {"id": "gate_lantern", "x": 230, "y": 168, "radius": 150, "color": "#fae0a4", "intensity": 1.2},
            {"id": "side_lantern", "x": 148, "y": 174, "radius": 70, "color": "#ebbc76", "intensity": 0.85},
        ],
        "shelter_rects": [[140, 100, 200, 78]],
        "occluder": {
            "id": "city_gate_pillar",
            "file": "occ_gate_pillar.png",
            "pos": [376, 128],
            "base_y": 308,
            "size": [48, 180],
            "paint": "gate_pillar",
        },
        "fg_paint": "gate_eave",
    },
    "ming_river_dock": {
        "title": "南明寒江古渡",
        "palette": "ming",
        "template": "waterfront_road",
        "size": [480, 320],
        "lanes": {"far": 276, "mid": 286, "near": 298},
        "walk_x": [24, 456],
        "ambient": [{"type": "effect", "kind": "rain"}],
        "kind": "ming_dock",
        "era": "ming_1644",
        "world": "ming",
        "wet_ground": True,
        "iso_anchor": {"map": "iso_ming_walled_city", "iso_xy": [120, 300], "scene_xy": [178, 276]},
        "landmarks": [
            {"id": "mooring_post", "x": 178, "y": 286, "iso_map": "iso_ming_walled_city", "iso_xy": [95, 210]},
            {"id": "west_bank_fire", "x": 80, "y": 250, "iso_map": "iso_ming_walled_city", "iso_xy": [98, 208]},
        ],
        "point_lights": [
            {"id": "dock_lantern", "x": 210, "y": 176, "radius": 92, "color": "#fae0a4", "intensity": 1.05},
            {"id": "junk_lantern", "x": 360, "y": 188, "radius": 64, "color": "#ebbc76", "intensity": 0.75},
        ],
        "shelter_rects": [[24, 168, 210, 46]],
        "occluder": {
            "id": "mooring_post",
            "file": "occ_mooring_post.png",
            "pos": [168, 228],
            "base_y": 308,
            "size": [20, 80],
            "paint": "mooring_post",
        },
        "fg_paint": "pier_eave",
    },
    "ming_street_night": {
        "title": "明末江南雨巷",
        "palette": "ming",
        "template": "street_storefront",
        "size": [480, 320],
        "lanes": {"far": 268, "mid": 282, "near": 296},
        "walk_x": [24, 456],
        "ambient": [{"type": "effect", "kind": "rain"}],
        "kind": "ming_street",
        "era": "ming_1644",
        "world": "ming",
        "wet_ground": True,
        "iso_anchor": {"map": "iso_ming_walled_city", "iso_xy": [425, 195], "scene_xy": [300, 220]},
        "landmarks": [
            {"id": "shop_awning", "x": 320, "y": 210, "iso_map": "iso_ming_walled_city", "iso_xy": [425, 195]},
            {"id": "east_court_fire", "x": 420, "y": 250, "iso_map": "iso_ming_walled_city", "iso_xy": [552, 252]},
        ],
        "point_lights": [
            {"id": "shop_lantern", "x": 286, "y": 162, "radius": 96, "color": "#fae0a4", "intensity": 1.1},
            {"id": "brazier", "x": 120, "y": 236, "radius": 72, "color": "#f08768", "intensity": 0.9},
        ],
        "shelter_rects": [[250, 148, 170, 56]],
        "occluder": {
            "id": "shop_awning_pillar",
            "file": "occ_awning_pillar.png",
            "pos": [318, 156],
            "base_y": 308,
            "size": [22, 152],
            "paint": "awning_pillar",
        },
        "fg_paint": "cloth_awning",
    },
    "urban_snow_highway": {
        "title": "雪岭盘山道",
        "palette": "snow",
        "template": "waterfront_road",
        "size": [320, 320],
        "lanes": {"far": 228, "mid": 246, "near": 266},
        "walk_x": [24, 296],
        "ambient": [{"type": "effect", "kind": "snow"}],
        "kind": "urban_snow",
    },
    "urban_konbini_night": {
        "title": "深夜便利店",
        "palette": "night",
        "template": "street_storefront",
        "size": [320, 320],
        "lanes": {"far": 226, "mid": 244, "near": 266},
        "walk_x": [24, 296],
        "ambient": [{"type": "effect", "kind": "window_glow", "rect": [66, 152, 188, 72]}],
        "kind": "urban_konbini",
    },
}


def _apply_atmospheric_haze(im: Image.Image, palette, strength: float) -> Image.Image:
    """Shift layer colors toward palette fog/sky in sRGB and quantize cleanly."""
    if strength <= 0.0:
        return quantize(im, palette)
    fog_hex = palette.roles.get("fog") or palette.roles.get("sky")
    fog_rgb = np.array(palette.role("fog" if "fog" in palette.roles else "sky")[:3], dtype=np.float32) if fog_hex else np.array(palette.colors[-2], dtype=np.float32)
    arr = np.asarray(im.convert("RGBA")).astype(np.float32)
    opaque = arr[..., 3] >= 128
    arr[opaque, :3] = arr[opaque, :3] * (1.0 - strength) + fog_rgb[None, :] * strength
    blended = Image.fromarray(np.clip(np.round(arr), 0, 255).astype(np.uint8), "RGBA")
    return quantize(blended, palette)


def _draw_ridge(draw: ImageDraw.ImageDraw, w: int, base_y: int, amp: int, freq: float, phase: float, color: tuple[int, int, int], snow_cap: tuple[int, int, int] | None = None) -> None:
    pts = [(0, 320)]
    for x in range(0, w + 8, 8):
        y = base_y - int(amp * (0.5 + 0.5 * math.sin(x * freq + phase)) + (amp * 0.3) * math.cos(x * freq * 2.3 - phase))
        pts.append((x, y))
    pts.append((w, 320))
    draw.polygon(pts, fill=(*color, 255))
    if snow_cap is not None:
        for i in range(1, len(pts) - 2):
            x0, y0 = pts[i]
            x1, y1 = pts[i + 1]
            if y0 < base_y - amp * 0.45:
                draw.line([(x0, y0), (x1, y1)], fill=(*snow_cap, 255), width=3)


def _paint_layers(cfg: dict, palette) -> dict[str, Image.Image]:
    w, h = cfg["size"]
    kind = cfg["kind"]
    ramps = palette.ramps

    sky_ramp = ramps.get("sky", palette.colors[:5])
    far_ramp = ramps.get("stone") or ramps.get("ruin") or ramps.get("wall") or sky_ramp
    glow = palette.role("glow")[:3] if "glow" in palette.roles else palette.colors[-1]
    outline = palette.role("outline")[:3] if "outline" in palette.roles else palette.colors[0]

    # Layer 1: Sky gradient + moon/cloud bands (opaque)
    sky = Image.new("RGBA", (w, h), (*sky_ramp[0], 255))
    ds = ImageDraw.Draw(sky)
    bands = max(2, len(sky_ramp))
    for i, c in enumerate(sky_ramp):
        y0 = int(i * 220 / bands)
        y1 = int((i + 1) * 220 / bands) + 4
        ds.rectangle((0, y0, w, y1), fill=(*c, 255))
    # Moon / sun disc + pixel clouds
    ds.ellipse((w - 94, 46, w - 62, 78), fill=(*glow, 255))
    cloud_col = sky_ramp[min(len(sky_ramp) - 1, 3)]
    for cx, cy, cw in ((40, 74, 68), (180, 56, 92), (w - 140, 96, 76)):
        ds.rectangle((cx, cy, cx + cw, cy + 7), fill=(*cloud_col, 255))
        ds.rectangle((cx + 12, cy - 5, cx + cw - 16, cy), fill=(*cloud_col, 255))
    sky_px = pixelize(sky, (w, h), palette, dither=True, despeckle=True)

    # Layer 2: Distant vista (mountains / skyline)
    vista = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    dv = ImageDraw.Draw(vista)
    if kind.startswith("ming") or kind == "urban_snow":
        snow_cap = palette.colors[-1] if kind == "urban_snow" else None
        _draw_ridge(dv, w, 198, 56, 0.015, 0.4, far_ramp[min(2, len(far_ramp) - 1)], snow_cap)
        _draw_ridge(dv, w, 214, 34, 0.028, 1.7, far_ramp[1], snow_cap)
    else:
        for bx in range(12, w - 20, 42):
            bh = 50 + ((bx * 37) % 75)
            bw = 28 + ((bx * 13) % 16)
            dv.rectangle((bx, 224 - bh, bx + bw, 232), fill=(*far_ramp[min(2, len(far_ramp) - 1)], 255))
            # Jagged broken roof / antenna
            dv.polygon([(bx, 224 - bh), (bx + bw // 2, 224 - bh - 10), (bx + bw, 224 - bh + 4)], fill=(*far_ramp[1], 255))
            for wy in range(224 - bh + 10, 216, 12):
                if (bx + wy) % 3 == 0:
                    dv.rectangle((bx + 6, wy, bx + 11, wy + 5), fill=(*glow, 255))
    vista_px = _apply_atmospheric_haze(vista, palette, 0.42)

    # Layer 3: Midground hero architecture
    mid = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    dm = ImageDraw.Draw(mid)
    if kind == "apoc_street":
        fire = ramps.get("fire", [glow])
        # Ruined overpass + burning vehicle wreck + storefront shell
        dm.rectangle((0, 154, w, 174), fill=(*far_ramp[2], 255))
        for px in (46, 196, 356):
            dm.rectangle((px, 174, px + 24, 240), fill=(*far_ramp[1], 255))
            dm.rectangle((px + 4, 176, px + 10, 238), fill=(*far_ramp[3], 255))
        # Wrecked storefront
        dm.rectangle((230, 134, 344, 236), fill=(*far_ramp[1], 255))
        dm.rectangle((240, 152, 334, 214), fill=(*outline, 255))
        dm.rectangle((248, 140, 326, 150), fill=(*fire[min(2, len(fire) - 1)], 255))
        # Distant fire glow
        dm.ellipse((134, 204, 178, 238), fill=(*fire[min(3, len(fire) - 1)], 255))
        dm.ellipse((142, 210, 170, 236), fill=(*glow, 255))
    elif kind == "apoc_outpost":
        rust = ramps.get("rust", far_ramp)
        dm.rectangle((36, 128, 172, 238), fill=(*far_ramp[1], 255))
        dm.rectangle((48, 146, 160, 164), fill=(*rust[-1], 255))
        dm.rectangle((210, 172, 294, 238), fill=(*far_ramp[2], 255))
        dm.rectangle((220, 178, 284, 206), fill=(*glow, 255))
        # Concrete barriers
        for bx in range(28, w - 30, 58):
            dm.polygon([(bx, 236), (bx + 8, 218), (bx + 36, 218), (bx + 44, 236)], fill=(*far_ramp[3], 255))
    elif kind == "ming_wall":
        banner = ramps.get("banner", [glow])
        wood = ramps.get("lantern", far_ramp)
        # Crenellated Ming fortress wall + upturned curved gatehouse eaves
        dm.rectangle((0, 164, w, 234), fill=(*far_ramp[1], 255))
        for cx in range(0, w, 28):
            dm.rectangle((cx, 148, cx + 18, 164), fill=(*far_ramp[2], 255))
        # Gatehouse tower with upturned eaves
        dm.rectangle((164, 96, 316, 234), fill=(*wood[1], 255))
        dm.polygon([(138, 114), (240, 82), (342, 114), (326, 122), (154, 122)], fill=(*far_ramp[0], 255))
        dm.polygon([(148, 144), (240, 120), (332, 144), (320, 152), (160, 152)], fill=(*far_ramp[0], 255))
        # Red Ming war banners + glowing lanterns
        for bx in (122, 350):
            dm.rectangle((bx, 118, bx + 4, 224), fill=(*wood[2], 255))
            dm.polygon([(bx + 4, 122), (bx + 26, 132), (bx + 4, 168)], fill=(*banner[1], 255))
        for lx in (176, 300):
            dm.ellipse((lx - 5, 168, lx + 5, 182), fill=(*glow, 255))
        # Warm wash sits under each lantern, on the wall face that lantern actually lights.
        for light in cfg.get("point_lights") or []:
            lx, ly = int(light["x"]), int(light["y"])
            for step in range(4):
                yy = ly + 16 + step * 12
                if yy < 228:
                    dm.rectangle((lx - 7, yy, lx + 5, yy + 4), fill=(*glow, 255))
    elif kind == "ming_dock":
        water = ramps.get("water", sky_ramp)
        banner = ramps.get("banner", [glow])
        # Misty river + wooden pier + Ming junk silhouette
        dm.rectangle((0, 186, w, 240), fill=(*water[1], 255))
        for wy in range(192, 236, 8):
            dm.line([(16, wy), (160, wy)], fill=(*water[-1], 255), width=1)
        # Warship junk with ribbed sail
        dm.polygon([(266, 198), (410, 198), (390, 222), (282, 222)], fill=(*far_ramp[1], 255))
        dm.polygon([(316, 116), (376, 128), (370, 186), (316, 188)], fill=(*banner[0], 255))
        dm.ellipse((288, 182, 298, 194), fill=(*glow, 255))
        # Wooden dock posts
        dm.rectangle((0, 212, 230, 236), fill=(*far_ramp[2], 255))
    elif kind == "ming_street":
        wood = ramps.get("lantern", far_ramp)
        banner = ramps.get("banner", [glow])
        bronze = ramps.get("bronze", far_ramp)
        # Timber shop row with grey tiles and a cloth awning bay.
        dm.rectangle((36, 118, 200, 236), fill=(*wood[1], 255))
        dm.rectangle((214, 108, 430, 236), fill=(*far_ramp[2], 255))
        dm.polygon([(200, 124), (322, 96), (444, 124), (430, 136), (214, 136)], fill=(*far_ramp[0], 255))
        dm.rectangle((248, 148, 410, 168), fill=(*banner[1], 255))
        dm.rectangle((248, 164, 410, 168), fill=(*banner[3], 255))
        for sx in (70, 128, 250, 320, 380):
            dm.rectangle((sx, 156, sx + 28, 214), fill=(*wood[2], 255))
            dm.rectangle((sx + 6, 164, sx + 22, 190), fill=(*glow, 255))
        dm.rectangle((108, 214, 148, 236), fill=(*bronze[1], 255))
        dm.ellipse((116, 206, 140, 230), fill=(*banner[4], 255))
    elif kind == "urban_snow":
        fol = ramps.get("foliage", far_ramp)
        # Pine silhouettes + snow guardrails matching Reference #1
        for tx in range(18, w - 18, 34):
            th = 36 + ((tx * 19) % 24)
            dm.polygon([(tx, 216 - th), (tx - 14, 218), (tx + 14, 218)], fill=(*fol[1], 255))
        dm.rectangle((0, 214, w, 222), fill=(*palette.colors[-1], 255))
    else:
        # urban_konbini matching Reference #2
        accent = ramps.get("accent", [glow])
        dm.rectangle((38, 108, 282, 228), fill=(*far_ramp[2], 255))
        # Signboard stripes
        dm.rectangle((34, 126, 286, 146), fill=(*palette.colors[-1], 255))
        dm.rectangle((34, 126, 286, 134), fill=(*accent[min(6, len(accent) - 1)], 255))
        dm.rectangle((34, 143, 286, 146), fill=(*accent[min(5, len(accent) - 1)], 255))
        # Warm lit convenience store interior
        dm.rectangle((56, 150, 264, 224), fill=(*glow, 255))
        for sx in range(72, 250, 34):
            dm.rectangle((sx, 174, sx + 22, 216), fill=(*far_ramp[1], 255))
    _paint_practicals(dm, cfg.get("point_lights") or [], palette, kind)
    mid_px = quantize(mid, palette)

    # Layer 4: Near ground (asphalt / wet stone + road markings + curbs)
    ground = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    dg = ImageDraw.Draw(ground)
    road_ramp = ramps.get("road") or ramps.get("stone") or far_ramp
    # Sidewalk / stone ledge
    dg.rectangle((0, 222, w, 244), fill=(*road_ramp[-1], 255))
    dg.rectangle((0, 240, w, 246), fill=(*road_ramp[1], 255))
    # Main road / ground plane. The band under the actors stays flat so wet reflections read.
    dg.rectangle((0, 246, w, h), fill=(*road_ramp[0], 255))
    dg.rectangle((0, 256, w, 276), fill=(*road_ramp[min(1, len(road_ramp) - 1)], 255))
    dash = glow if kind.startswith("urban") else road_ramp[min(len(road_ramp) - 1, 4)]
    for dx in range(18, w, 44):
        dg.rectangle((dx, 268, dx + 20, 271), fill=(*dash, 255))
    if kind.startswith("ming"):
        water = ramps.get("water", road_ramp)
        for px, py in ((64, 292), (210, 300), (340, 288)):
            dg.rectangle((px, py, px + 28, py + 2), fill=(*water[-1], 255))
        if kind == "ming_wall":
            for light in cfg.get("point_lights") or []:
                lx = int(light["x"])
                # Wet reflection keeps the lantern's x and stretches toward the camera.
                dg.rectangle((lx - 5, 286, lx + 7, 304), fill=(*glow, 255))
                dg.rectangle((lx - 3, 304, lx + 5, 318), fill=(*water[-1], 255))
    ground_px = quantize(ground, palette)

    # Composite bg.png for fallback / qc_scene
    comp = sky_px.copy()
    for layer in (vista_px, mid_px, ground_px):
        comp = Image.alpha_composite(comp, layer)
    comp = quantize(comp, palette)

    return {
        "bg.png": comp,
        "sky_far.png": sky_px,
        "vista_far.png": vista_px,
        "mid_main.png": mid_px,
        "near_ground.png": ground_px,
    }


def _ramp(palette, name: str, fallback: str = "stone"):
    ramps = palette.ramps
    if name in ramps and ramps[name]:
        return ramps[name]
    if fallback in ramps and ramps[fallback]:
        return ramps[fallback]
    return palette.colors


def _fill(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], rgb: tuple[int, int, int]) -> None:
    draw.rectangle(box, fill=(*rgb, 255))


def _paint_practicals(draw: ImageDraw.ImageDraw, lights: list, palette, kind: str) -> None:
    """Hang a readable lamp, lantern, or brazier on each authored point light."""
    if not lights:
        return
    glow = palette.role("glow")[:3]
    wood = _ramp(palette, "lantern", "bronze")
    fire = _ramp(palette, "fire", "lantern")
    banner = _ramp(palette, "banner", "fire")
    for light in lights:
        x = int(light["x"])
        y = int(light["y"])
        token = str(light.get("id", ""))
        if "brazier" in token or "fire" in token or "ember" in token:
            _fill(draw, (x - 8, y + 4, x + 8, y + 12), wood[1] if len(wood) > 1 else wood[0])
            draw.ellipse((x - 7, y - 8, x + 7, y + 6), fill=(*fire[min(4, len(fire) - 1)], 255))
            draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=(*glow, 255))
            continue
        if kind.startswith("apoc") or "lamp" in token or "pump" in token:
            _fill(draw, (x - 1, y - 16, x + 1, y - 6), palette.colors[0])
            _fill(draw, (x - 5, y - 6, x + 5, y + 2), glow)
            _fill(draw, (x - 3, y - 4, x + 3, y), fire[min(5, len(fire) - 1)] if "pump" not in token else glow)
            continue
        _fill(draw, (x - 1, y - 16, x + 1, y - 7), wood[min(2, len(wood) - 1)])
        draw.polygon([(x - 7, y - 6), (x, y - 12), (x + 7, y - 6)], fill=(*banner[min(1, len(banner) - 1)], 255))
        draw.ellipse((x - 6, y - 6, x + 6, y + 8), fill=(*glow, 255))
        _fill(draw, (x - 3, y - 2, x + 3, y + 4), wood[min(6, len(wood) - 1)])


def _solid(size: tuple[int, int]) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    return image, ImageDraw.Draw(image)


def _paint_occluder(spec: dict, palette) -> Image.Image:
    kind = spec["paint"]
    w, h = spec["size"]
    image, draw = _solid((w, h))
    outline = palette.role("outline")[:3]
    stone = _ramp(palette, "stone", "ruin")
    ruin = _ramp(palette, "ruin", "stone")
    wood = _ramp(palette, "lantern", "bronze")
    bronze = _ramp(palette, "bronze", "lantern")
    rust = _ramp(palette, "rust", "fire")
    fire = _ramp(palette, "fire", "lantern")
    glow = palette.role("glow")[:3]
    if kind == "gate_pillar":
        _fill(draw, (12, 18, w - 13, h - 30), stone[3])
        _fill(draw, (12, 18, 16, h - 30), stone[1])
        _fill(draw, (w - 17, 18, w - 13, h - 30), stone[5])
        _fill(draw, (1, 0, w - 2, 8), stone[0])
        _fill(draw, (3, 8, w - 4, 18), stone[2])
        _fill(draw, (0, h - 32, w - 1, h - 1), stone[2])
        _fill(draw, (3, h - 18, w - 4, h - 1), stone[4])
        _fill(draw, (8, h - 36, w - 9, h - 28), stone[1])
        for band in (48, 92, 150):
            if 20 < band < h - 40:
                _fill(draw, (8, band, w - 9, band + 4), bronze[2])
        draw.rectangle((12, 18, w - 13, h - 30), outline=(*outline, 255))
        draw.rectangle((0, h - 32, w - 1, h - 1), outline=(*outline, 255))
    elif kind == "awning_pillar":
        _fill(draw, (6, 18, w - 7, h - 1), wood[2])
        _fill(draw, (6, 18, 9, h - 1), wood[0])
        _fill(draw, (0, 0, w - 1, 10), wood[1])
        _fill(draw, (2, 8, w - 3, 20), bronze[3])
        _fill(draw, (4, h - 16, w - 5, h - 1), wood[4])
        draw.rectangle((6, 18, w - 7, h - 1), outline=(*outline, 255))
    elif kind == "mooring_post":
        _fill(draw, (4, 10, w - 5, h - 1), wood[3])
        _fill(draw, (4, 10, 7, h - 1), wood[1])
        _fill(draw, (2, 0, w - 3, 12), wood[5] if len(wood) > 5 else wood[-1])
        _fill(draw, (1, 18, w - 2, 24), bronze[2])
        draw.arc((0, 28, w - 1, 52), 200, 40, fill=(*bronze[4], 255), width=2)
        _fill(draw, (3, h - 10, w - 4, h - 1), wood[1])
    elif kind == "fuel_pump":
        # Shaft is narrower than the plinth so the foot has thickness and meets the ground.
        _fill(draw, (16, 28, w - 17, h - 28), rust[2])
        _fill(draw, (16, 28, 20, h - 28), rust[0])
        _fill(draw, (w - 21, 28, w - 17, h - 28), rust[4] if len(rust) > 4 else rust[-1])
        _fill(draw, (10, 8, w - 11, 30), ruin[3])
        _fill(draw, (14, 12, w - 15, 26), glow)
        _fill(draw, (2, h - 30, w - 3, h - 1), ruin[1])
        _fill(draw, (0, h - 16, w - 1, h - 1), ruin[3])
        _fill(draw, (6, h - 34, w - 7, h - 26), ruin[2])
        draw.rectangle((16, 28, w - 17, h - 28), outline=(*outline, 255))
        _fill(draw, (20, 36, w - 21, 40), fire[min(5, len(fire) - 1)])
    elif kind == "cover_column":
        _fill(draw, (8, 22, w - 9, h - 1), ruin[3])
        _fill(draw, (8, 22, 13, h - 1), ruin[1])
        _fill(draw, (w - 14, 22, w - 9, h - 1), ruin[5])
        draw.polygon([(4, 24), (w // 2, 4), (w - 6, 28), (w - 10, 36), (8, 36)], fill=(*ruin[2], 255))
        _fill(draw, (2, h - 20, w - 3, h - 1), ruin[2])
        _fill(draw, (18, 70, 22, h - 24), rust[3])
        draw.rectangle((8, 22, w - 9, h - 1), outline=(*outline, 255))
    else:
        _fill(draw, (2, 2, w - 3, h - 1), stone[2])
    if image.getpixel((w // 2, min(h - 2, h // 2)))[3] == 0:
        _fill(draw, (2, 2, w - 3, h - 1), stone[3])
    return quantize(image, palette)


def _paint_overhang(kind: str, size: tuple[int, int], palette) -> Image.Image:
    w, h = size
    image, draw = _solid((w, h))
    stone = _ramp(palette, "stone", "ruin")
    wood = _ramp(palette, "lantern", "bronze")
    banner = _ramp(palette, "banner", "fire")
    ruin = _ramp(palette, "ruin", "stone")
    rust = _ramp(palette, "rust", "fire")
    outline = palette.role("outline")[:3]
    if kind == "gate_eave":
        draw.polygon([(120, 128), (250, 86), (380, 128), (360, 140), (140, 140)], fill=(*stone[1], 255))
        draw.polygon([(132, 118), (250, 92), (368, 118), (352, 126), (148, 126)], fill=(*stone[4], 255))
        for tx in range(150, 360, 16):
            draw.polygon([(tx, 112), (tx + 8, 100), (tx + 14, 112)], fill=(*stone[6], 255))
        _fill(draw, (146, 132, 354, 136), outline)
    elif kind == "cloth_awning":
        draw.polygon([(246, 176), (420, 150), (424, 186), (250, 198)], fill=(*banner[1], 255))
        _fill(draw, (250, 168, 418, 174), banner[3])
        for tx in range(262, 410, 22):
            _fill(draw, (tx, 174, tx + 8, 190), banner[0])
        _fill(draw, (248, 192, 422, 196), outline)
    elif kind == "pier_eave":
        draw.polygon([(16, 196), (230, 164), (236, 188), (20, 214)], fill=(*wood[2], 255))
        _fill(draw, (24, 186, 220, 192), wood[5] if len(wood) > 5 else wood[-1])
        for tx in range(36, 210, 18):
            _fill(draw, (tx, 178, tx + 6, 200), wood[1])
    elif kind == "corrugated_awning":
        draw.polygon([(168, 164), (340, 132), (348, 156), (176, 184)], fill=(*rust[3], 255))
        for tx in range(184, 336, 12):
            _fill(draw, (tx, 146, tx + 4, 170), rust[1])
        _fill(draw, (176, 176, 340, 180), outline)
    elif kind == "slab_overhang":
        draw.polygon([(292, 156), (456, 112), (468, 142), (304, 176)], fill=(*ruin[2], 255))
        _fill(draw, (310, 148, 450, 154), ruin[5])
        _fill(draw, (330, 128, 338, 160), rust[2])
        _fill(draw, (400, 122, 408, 150), rust[2])
    return quantize(image, palette)


def build_scene(scene_id: str, cfg: dict, out_root: Path) -> Path:
    folder = out_root / scene_id
    folder.mkdir(parents=True, exist_ok=True)
    palette = load_palette(cfg["palette"])
    images = _paint_layers(cfg, palette)
    occluder = cfg.get("occluder")
    if occluder:
        pos = occluder["pos"]
        size = occluder["size"]
        if pos[1] + size[1] != occluder["base_y"]:
            raise ValueError(f"{scene_id} occluder foot {pos[1] + size[1]} != base_y {occluder['base_y']}")
        images[occluder["file"]] = _paint_occluder(occluder, palette)
    if cfg.get("fg_paint"):
        images["fg.png"] = _paint_overhang(cfg["fg_paint"], tuple(cfg["size"]), palette)
    for name, im in images.items():
        im.save(folder / name)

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
        "parallax_layers": [
            {"file": name, "factor": factor, "y": 0}
            for name, factor in PARALLAX_LAYERS
        ],
        "occluders": [],
        "states": {},
        "ambient": cfg["ambient"],
        "wet_ground": bool(cfg.get("wet_ground", False)),
        "shelter_rects": cfg.get("shelter_rects") or [],
        "point_lights": cfg.get("point_lights") or [],
        "light": {
            "shadow": palette.roles.get("shadow", "#00000066"),
            "actor_tint": palette.roles.get("actor_tint", "#ffffff"),
            "glow": palette.roles.get("glow", "#ffffff"),
        },
    }
    if cfg.get("era"):
        scene_doc["era"] = cfg["era"]
        scene_doc["world"] = cfg.get("world") or "universal"
        scene_doc["style_tier"] = "production_v2"
        scene_doc["allowed_roles"] = ["scene"]
    if cfg.get("iso_anchor"):
        scene_doc["iso_anchor"] = cfg["iso_anchor"]
    if cfg.get("landmarks"):
        scene_doc["landmarks"] = cfg["landmarks"]
    if occluder:
        scene_doc["occluders"] = [{
            "id": occluder["id"],
            "file": occluder["file"],
            "pos": occluder["pos"],
            "base_y": occluder["base_y"],
            "size": occluder["size"],
        }]
    (folder / "scene.json").write_text(json.dumps(scene_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    source_doc = {
        "origin": "parallax_layered",
        "provider": "godot_pixel",
        "model": "gen_parallax_scene",
        "prompt": f"{cfg['title']} {cfg['palette']}",
        "seed": 1644,
        "cost_usd": 0.0,
        "license": "CC0-1.0",
        "author": "soundbook_pipeline",
        "source_url": "local://gen_parallax_scene",
        "input_hash": hashlib.sha256((folder / "bg.png").read_bytes()).hexdigest()[:16],
        "created_at": CREATED_AT,
    }
    (folder / "source.json").write_text(json.dumps(source_doc, indent=2) + "\n", encoding="utf-8")
    return folder


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=LIBRARY)
    parser.add_argument("--scenes", nargs="*", default=None, help="Scene ids to rebuild. Defaults to every config.")
    parser.add_argument("--contact", action="store_true", help="Also write the stage3 wallpaper contact sheet.")
    args = parser.parse_args()

    chosen = SCENE_CONFIGS
    if args.scenes:
        missing = [sid for sid in args.scenes if sid not in SCENE_CONFIGS]
        if missing:
            raise SystemExit(f"unknown scenes: {', '.join(missing)}")
        chosen = {sid: SCENE_CONFIGS[sid] for sid in args.scenes}

    scene_dirs = [build_scene(sid, cfg, args.out) for sid, cfg in chosen.items()]
    from qc_pixels import qc_scene

    reports = {}
    failed = False
    for sdir in scene_dirs:
        report = qc_scene(sdir)
        reports[sdir.name] = {"ok": report["ok"], "issues": report["issues"]}
        failed = failed or not report["ok"]
    if args.contact:
        wall_dir = ROOT / "output" / "stage3_wallpapers"
        wall_dir.mkdir(parents=True, exist_ok=True)
        thumbs: list[Image.Image] = []
        for sdir in scene_dirs:
            bg = Image.open(sdir / "bg.png").convert("RGBA")
            crop = bg.crop((0, 96, min(320, bg.width), 276))
            wall = crop.resize((1280, 720), Image.Resampling.NEAREST)
            wall.save(wall_dir / f"{sdir.name}.png")
            thumbs.append(crop.resize((320, 180), Image.Resampling.NEAREST))
        cols = min(3, max(1, len(thumbs)))
        rows = (len(thumbs) + cols - 1) // cols
        sheet = Image.new("RGBA", (320 * cols + 8 * (cols + 1), 180 * rows + 8 * (rows + 1)), (16, 18, 24, 255))
        for i, th in enumerate(thumbs):
            c, r = i % cols, i // cols
            sheet.paste(th, (8 + c * 328, 8 + r * 188))
        contact = ROOT / "output" / "stage3_scenes_contact_sheet.png"
        sheet.save(contact)
        print(json.dumps({"scenes": [p.name for p in scene_dirs], "qc": reports, "contact_sheet": str(contact)}, ensure_ascii=False))
    else:
        print(json.dumps({"scenes": [p.name for p in scene_dirs], "qc": reports}, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
