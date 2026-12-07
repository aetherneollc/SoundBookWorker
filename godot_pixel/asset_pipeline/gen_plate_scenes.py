#!/usr/bin/env python3
"""Build the side-view story scenes from painted AI plates.

Each scene is one 16:9 plate (asset_pipeline/.cache/ai_scenes/<raw>) cropped so that
storefronts stand taller than a 75 px actor, box-scaled to the scene size and snapped
to 48 colours fitted to the plate itself (palettes/plate_<scene>.json).

Run from godot_pixel:
    python asset_pipeline/gen_plate_scenes.py [--only ID ...] [--out DIR]
    python asset_pipeline/gen_plate_scenes.py --preview DIR      # review strips only
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from pixelize import Palette, load_palette, quantize, srgb_to_oklab  # noqa: E402

ROOT = PIPELINE.parent
LIBRARY = ROOT / "library" / "scenes"
PALETTES = ROOT / "palettes"
CACHE = PIPELINE / ".cache" / "ai_scenes"
CREATED_AT = "2026-12-08T00:00:00Z"
VIEW_H = 180
PALETTE_SIZE = 48
# Layer files written by the retired block-colour generator.
STALE_FILES = ("sky_far.png", "vista_far.png", "mid_main.png", "near_ground.png", "fg.png")


def _light(light_id: str, x: int, y: int, radius: int, color: str, intensity: float) -> dict:
    return {"id": light_id, "x": x, "y": y, "radius": radius, "color": color, "intensity": intensity}


def _mark(mark_id: str, x: int, y: int, iso_map: str, iso_xy: list[int]) -> dict:
    return {"id": mark_id, "x": x, "y": y, "iso_map": iso_map, "iso_xy": iso_xy}


APOC_MAP = "iso_wasteland_stronghold"
MING_MAP = "iso_ming_walled_city"

# raw_rows / raw_cols: the band of the 1344x768 plate that becomes the scene.
# ground_y: scene row where walls meet the ground. Lanes sit below it.
SCENES = {
    "apoc_highway_outpost": {
        "title": "末日公路哨站",
        "raw": "apoc_highway_outpost_dusk_raw.png",
        "template": "waterfront_road",
        "theme_palette": "apocalypse",
        "size": [640, 320],
        "raw_rows": [0, 672],
        "ground_y": 248,
        "lanes": {"far": 276, "mid": 288, "near": 298},
        "wet_ground": False,
        "ambient": [
            {"type": "effect", "kind": "flicker", "rect": [336, 186, 20, 24]},
            {"type": "effect", "kind": "dust_haze"},
            {"type": "effect", "kind": "embers"},
        ],
        "shelter_rects": [[36, 118, 280, 132]],
        "point_lights": [
            _light("booth_window", 345, 210, 70, "#f8b860", 0.9),
            _light("pump_lamp", 150, 200, 60, "#fbc952", 0.6),
        ],
        "era": "post_apoc",
        "world": "apocalypse",
        "iso_anchor": {"map": APOC_MAP, "iso_xy": [290, 120], "scene_xy": [320, 276]},
        "landmarks": [
            _mark("rusted_fuel_pump", 150, 288, APOC_MAP, [290, 180]),
            _mark("highway_bastion", 345, 276, APOC_MAP, [156, 155]),
        ],
    },
    "apoc_ruined_street": {
        "title": "末日废墟长街",
        "raw": "apoc_ruined_street_raw.png",
        "template": "open_street",
        "theme_palette": "apocalypse",
        "size": [640, 320],
        "raw_rows": [16, 688],
        "ground_y": 240,
        "lanes": {"far": 276, "mid": 288, "near": 298},
        "wet_ground": False,
        "ambient": [
            {"type": "effect", "kind": "flicker", "rect": [204, 214, 22, 18]},
            {"type": "effect", "kind": "flicker", "rect": [420, 214, 20, 18]},
            {"type": "effect", "kind": "dust_haze"},
            {"type": "effect", "kind": "embers"},
        ],
        "shelter_rects": [[255, 150, 150, 90]],
        "point_lights": [
            _light("barrel_fire_west", 213, 226, 64, "#f38f30", 0.9),
            _light("barrel_fire_east", 428, 226, 64, "#f38f30", 0.9),
        ],
        "era": "post_apoc",
        "world": "apocalypse",
        "iso_anchor": {"map": APOC_MAP, "iso_xy": [355, 220], "scene_xy": [320, 288]},
        "landmarks": [
            _mark("concrete_cover", 300, 296, APOC_MAP, [355, 260]),
            _mark("burned_block", 120, 276, APOC_MAP, [211, 320]),
        ],
    },
    "ming_street_night": {
        "title": "明末江南雨巷",
        "raw": "ming_street_night_raw.png",
        "template": "street_storefront",
        "theme_palette": "ming",
        "size": [640, 320],
        "raw_rows": [0, 672],
        "ground_y": 250,
        "lanes": {"far": 274, "mid": 286, "near": 296},
        "wet_ground": True,
        "ambient": [{"type": "effect", "kind": "rain"}],
        "shelter_rects": [[355, 150, 135, 95]],
        "point_lights": [
            _light("shop_lantern", 265, 200, 84, "#fae0a4", 0.9),
            _light("stall_lantern", 425, 200, 76, "#f6c878", 0.8),
        ],
        "era": "ming_1644",
        "world": "ming",
        "iso_anchor": {"map": MING_MAP, "iso_xy": [425, 195], "scene_xy": [320, 286]},
        "landmarks": [
            _mark("shop_awning", 425, 250, MING_MAP, [425, 195]),
            _mark("east_court_fire", 560, 250, MING_MAP, [552, 252]),
        ],
    },
    "ming_city_wall_rain": {
        "title": "南明雨夜城门",
        "raw": "ming_city_wall_rain_raw.png",
        "template": "open_street",
        "theme_palette": "ming",
        "size": [640, 320],
        "raw_rows": [228, 708],
        "raw_cols": [384, 1344],
        "ground_y": 258,
        "lanes": {"far": 272, "mid": 284, "near": 296},
        "wet_ground": True,
        "ambient": [{"type": "effect", "kind": "rain"}],
        "shelter_rects": [[310, 186, 56, 70]],
        "point_lights": [
            _light("gate_lantern", 273, 172, 110, "#fae0a4", 1.2),
            _light("side_lantern", 395, 172, 70, "#ebbc76", 0.7),
        ],
        # A hitching post in front of the walking lanes, so actors pass behind something.
        "posts": [{"id": "hitching_post", "file": "occ_hitching_post.png", "pos": [412, 208], "size": [22, 100]}],
        "era": "ming_1644",
        "world": "ming",
        "iso_anchor": {"map": MING_MAP, "iso_xy": [312, 130], "scene_xy": [338, 258]},
        "landmarks": [
            _mark("city_gate", 338, 258, MING_MAP, [312, 130]),
            _mark("west_wall", 96, 258, MING_MAP, [220, 145]),
        ],
    },
    "ming_river_dock": {
        "title": "南明寒江古渡",
        "raw": "ming_river_dock_raw.png",
        "template": "waterfront_road",
        "theme_palette": "ming",
        "size": [640, 320],
        "raw_rows": [36, 708],
        "ground_y": 258,
        "lanes": {"far": 272, "mid": 284, "near": 296},
        "wet_ground": True,
        "ambient": [{"type": "effect", "kind": "rain"}],
        "shelter_rects": [[400, 150, 240, 95]],
        "point_lights": [
            _light("dock_lantern", 437, 178, 84, "#fae0a4", 0.9),
            _light("house_lantern", 528, 180, 70, "#ebbc76", 0.75),
        ],
        "era": "ming_1644",
        "world": "ming",
        "iso_anchor": {"map": MING_MAP, "iso_xy": [120, 300], "scene_xy": [320, 284]},
        "landmarks": [
            _mark("mooring_post", 345, 258, MING_MAP, [95, 210]),
            _mark("west_bank_fire", 80, 258, MING_MAP, [98, 208]),
        ],
    },
}


def _hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(int(v) for v in rgb)


def palette_name(scene_id: str) -> str:
    return f"plate_{scene_id}"


def load_plate(cfg: dict) -> Image.Image:
    """Crop the configured band and box-scale it to the scene size."""
    with Image.open(CACHE / cfg["raw"]) as handle:
        raw = handle.convert("RGB")
    top, bottom = cfg["raw_rows"]
    left, right = cfg.get("raw_cols", [0, raw.size[0]])
    band = raw.crop((left, top, right, bottom))
    width, height = cfg["size"]
    return band.resize((width, height), Image.BOX)


def fit_palette(name: str, plate: Image.Image, theme: Palette) -> Palette:
    """Median-cut the plate to 48 colours, ordered dark to light."""
    reduced = plate.quantize(colors=PALETTE_SIZE, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    flat = reduced.getpalette()[: PALETTE_SIZE * 3]
    colors = sorted({tuple(flat[i:i + 3]) for i in range(0, len(flat), 3)})
    lab = srgb_to_oklab(np.array(colors, dtype=np.uint8))
    ordered = [colors[int(i)] for i in np.argsort(lab[:, 0])]
    roles = dict(theme.roles)
    roles["outline"] = _hex(ordered[0])
    return Palette(name, ordered, roles, {})


def save_palette(palette: Palette) -> Path:
    path = PALETTES / f"{palette.name}.json"
    doc = {
        "name": palette.name,
        "colors": palette.hex_colors,
        "roles": palette.roles,
        "ramps": {"plate": palette.hex_colors},
    }
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def render_bg(scene_id: str, cfg: dict, mode: str = "plate") -> tuple[Image.Image, Palette]:
    plate = load_plate(cfg)
    theme = load_palette(cfg["theme_palette"])
    palette = theme if mode == "theme" else fit_palette(palette_name(scene_id), plate, theme)
    return quantize(plate, palette).convert("RGBA"), palette


def paint_post(size: tuple[int, int], palette: Palette) -> Image.Image:
    """A weathered timber post with two iron bands, lit from the left."""
    width, height = size
    post = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(post)
    wood = (58, 44, 40, 255)
    wood_lit = (84, 64, 54, 255)
    wood_dark = (34, 27, 30, 255)
    iron = (30, 34, 44, 255)
    cap = (70, 76, 90, 255)
    draw.rectangle((1, 4, width - 2, height - 1), fill=wood)
    draw.rectangle((1, 4, 2, height - 1), fill=wood_lit)
    draw.rectangle((width - 4, 4, width - 2, height - 1), fill=wood_dark)
    draw.rectangle((0, 2, width - 1, 5), fill=cap)
    draw.rectangle((2, 0, width - 3, 2), fill=cap)
    for band_y in (12, height - 16):
        draw.rectangle((0, band_y, width - 1, band_y + 3), fill=iron)
    draw.rectangle((0, height - 4, width - 1, height - 1), fill=wood_dark)
    return quantize(post, palette)


def view_strip(bg: Image.Image) -> Image.Image:
    """The default 180-row camera window, doubled for review."""
    width, height = bg.size
    strip = bg.crop((0, height - VIEW_H, width, height)).convert("RGB")
    return strip.resize((width * 2, VIEW_H * 2), Image.NEAREST)


def scene_doc(scene_id: str, cfg: dict, palette: Palette, occluders: list[dict]) -> dict:
    width, height = cfg["size"]
    theme = load_palette(cfg["theme_palette"])
    return {
        "schema_version": 1,
        "scene_id": scene_id,
        "title": cfg["title"],
        "template": cfg["template"],
        "palette": palette.name,
        "size": [width, height],
        "lanes": cfg["lanes"],
        "walk_x": [24, width - 24],
        "ground_y": cfg["ground_y"],
        "layers": [{"file": "bg.png", "z": "back"}],
        "occluders": occluders,
        "states": {},
        "ambient": cfg["ambient"],
        "wet_ground": cfg["wet_ground"],
        "shelter_rects": cfg["shelter_rects"],
        "point_lights": cfg["point_lights"],
        "light": {
            "shadow": theme.roles.get("shadow", "#00000066"),
            "actor_tint": theme.roles.get("actor_tint", "#ffffff"),
            "glow": theme.roles.get("glow", "#ffffff"),
        },
        "era": cfg["era"],
        "world": cfg["world"],
        "style_tier": "production_v2",
        "allowed_roles": ["scene"],
        "iso_anchor": cfg["iso_anchor"],
        "landmarks": cfg["landmarks"],
    }


def build_scene(scene_id: str, cfg: dict, out_root: Path) -> Path:
    folder = out_root / scene_id
    folder.mkdir(parents=True, exist_ok=True)
    bg, palette = render_bg(scene_id, cfg)
    save_palette(palette)
    bg.save(folder / "bg.png")
    keep = {"bg.png"}
    occluders = []
    for post in cfg.get("posts", []):
        size = (int(post["size"][0]), int(post["size"][1]))
        paint_post(size, palette).save(folder / post["file"])
        keep.add(post["file"])
        occluders.append({
            "id": post["id"],
            "file": post["file"],
            "pos": post["pos"],
            "base_y": int(post["pos"][1]) + size[1],
            "size": [size[0], size[1]],
        })
    for stale in folder.glob("*.png"):
        if stale.name not in keep and (stale.name in STALE_FILES or stale.name.startswith("occ_")):
            stale.unlink()
    doc = scene_doc(scene_id, cfg, palette, occluders)
    (folder / "scene.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (folder / "source.json").write_text(
        json.dumps(source_doc(scene_id, cfg), ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    return folder


def _sidecar(raw_name: str) -> dict:
    """Provider record written next to the raw plate when it was generated."""
    for candidate in (CACHE / f"{raw_name}.json", CACHE / f"{Path(raw_name).stem}.json"):
        if candidate.is_file():
            return json.loads(candidate.read_text(encoding="utf-8"))
    return {}


def source_doc(scene_id: str, cfg: dict) -> dict:
    record = _sidecar(cfg["raw"])
    prompt = str(record.get("prompt") or "")
    seed = record.get("seed")
    if not prompt:
        # The four Gemini plates were made by gen_ai_scenes.py, which keeps the prompt and seed in code.
        from gen_ai_scenes import SCENE_PROMPTS

        prompt = SCENE_PROMPTS[scene_id]["prompt"]
        seed = 1644
    provider = str(record.get("provider") or "cache")
    return {
        "origin": "ai_reference_pixelized",
        "provider": provider,
        "model": str(record.get("model") or "unknown"),
        "prompt": prompt[:240],
        "seed": int(seed or 0),
        "raw": cfg["raw"],
        "raw_rows": cfg["raw_rows"],
        "cost_usd": float(record.get("cost_usd") or 0.0),
        "license": "generated",
        "author": "ai_pipeline",
        "source_url": f"provider://{provider}",
        "input_hash": hashlib.sha256((CACHE / cfg["raw"]).read_bytes()).hexdigest()[:16],
        "created_at": CREATED_AT,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=LIBRARY)
    parser.add_argument("--only", nargs="*", default=None)
    parser.add_argument("--preview", type=Path, default=None,
                        help="Write <id>_plate.png and <id>_theme.png review strips here; the library is not touched.")
    args = parser.parse_args()
    selected = {key: value for key, value in SCENES.items() if not args.only or key in args.only}
    for scene_id, cfg in selected.items():
        if args.preview is not None:
            args.preview.mkdir(parents=True, exist_ok=True)
            for mode in ("plate", "theme"):
                bg, palette = render_bg(scene_id, cfg, mode)
                view_strip(bg).save(args.preview / f"{scene_id}_{mode}.png")
                print(f"preview {scene_id} {mode}: {len(palette)} colours")
            continue
        print(f"built {build_scene(scene_id, cfg, args.out)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
