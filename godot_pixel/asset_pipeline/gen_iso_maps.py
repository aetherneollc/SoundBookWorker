#!/usr/bin/env python3
"""Generate Red Alert-style 45-degree isometric bird's-eye city & battlefield strategic maps."""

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
CACHE = PIPELINE / ".cache" / "iso_maps"
CREATED_AT = "2026-12-05T00:00:00Z"

# Same sentence shape as the Ming walled-city plate, which Kolors renders as a full-frame isometric RTS map.
WASTELAND_PROMPT = (
    "16-bit Command & Conquer Red Alert 2 style crisp isometric 45-degree birds-eye pixel art strategy game map. "
    "A wide dark-grey asphalt highway with a bright yellow center line clearly circles the outside of a grand fortified square desert stronghold, "
    "same isometric camera as a walled city: tall grey steel battlements with visible wall height, gun turrets on each bastion corner, "
    "front wall and roof both visible, cylindrical rusted fuel silos and corrugated barracks inside the walls, sandy ochre desert beyond the highway. "
    "Rich pixel architectural detail, NO huge characters, NO HUD UI, NO text, NO watermark."
)
WASTELAND_NEGATIVE = (
    "floor plan, blueprint, directly overhead, nadir, roof-only, architectural plan, "
    "side view, ground level, horizon sky, photograph, satellite photo, "
    "huge character portrait, HUD buttons, text, watermark, simple cubes"
)
# Winning plate after comparing seeds 8102/8216/8330 (flat plans), 8444/8558/8671 (isometric forts
# without a continuous highway) and 8780 (horizon shot). 8892 keeps the silos, the ruins, and a
# clear asphalt highway the convoys can actually drive.
WASTELAND_CANDIDATES = (
    {"seed": 8892, "size": (1024, 1024)},
)

ISO_SCENES = {
    "iso_ming_walled_city": {
        "title": "俯瞰 · 南明筑城全景",
        "palette": "ming",
        "size": [640, 360],
        "seed": 9101,
        "prompt": (
            "16-bit Command & Conquer Red Alert 2 style crisp isometric 45-degree bird's-eye pixel art strategy game map. "
            "High-altitude overhead view of a grand fortified late-Ming Dynasty square walled city: grey stone battlements, watchtowers on each bastion corner, surrounding dark blue river moat with arched stone bridges, rows of grey-tiled courtyards inside the walls, and muddy siege dirt roads outside. "
            "Rich pixel architectural detail, NO huge characters, NO HUD UI, NO text, NO watermark."
        ),
        "iso_battlefield": {
            "theme": "ming",
            "convoys": [
                {"from": [240, 250], "to": [365, 290], "count": 3, "period": 180, "kind": "troop"},
                {"from": [330, 175], "to": [495, 220], "count": 3, "period": 160, "kind": "troop"},
                {"from": [20, 325], "to": [210, 345], "count": 2, "period": 220, "kind": "boat"},
            ],
            "salvos": [
                {"from": [220, 145], "to": [95, 210]},
                {"from": [425, 195], "to": [555, 255]},
            ],
            "fires": [[98, 208], [552, 252], [312, 130]],
        },
    },
    "iso_wasteland_stronghold": {
        "title": "俯瞰 · 废土要塞战略图",
        "palette": "apocalypse",
        "template": "open_street",
        "size": [640, 360],
        "seed": 7411,
        "negative": WASTELAND_NEGATIVE,
        "prompt": WASTELAND_PROMPT,
        "iso_battlefield": {
            "theme": "wasteland",
            "convoys": [
                {"from": [318, 25], "to": [318, 340], "count": 4, "period": 170, "kind": "tank"},
                {"from": [140, 165], "to": [290, 165], "count": 2, "period": 160, "kind": "tank"},
            ],
            "salvos": [
                {"from": [265, 95], "to": [110, 155]},
                {"from": [430, 115], "to": [565, 215]},
            ],
            "fires": [[112, 154], [562, 214], [240, 230]],
        },
    },
}


def fetch_iso_raw(prompt: str, negative: str, seed: int, size: tuple[int, int], out: Path) -> dict:
    """Generate one isometric plate with FLUX.1-schnell, falling back to Kolors inside flux_or_kolors.

    Square outputs are center-cropped to 16:9 later. They are never stretched.
    """
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    siliconflow_client.flux_or_kolors(
        prompt,
        negative=negative,
        size=(int(size[0]), int(size[1])),
        seed=int(seed),
        out=out,
    )
    meta = siliconflow_client.read_sidecar(out)
    meta.setdefault("provider", "siliconflow")
    meta.setdefault("seed", int(seed))
    meta.setdefault("model", "black-forest-labs/FLUX.1-schnell")
    return meta


def build_iso_scene(scene_id: str, cfg: dict, force: bool = False) -> Path:
    if scene_id == "iso_wasteland_stronghold":
        from gen_iso_tilemap import build_wasteland_scene

        return build_wasteland_scene(force=force)
    folder = LIBRARY / scene_id
    if (folder / "bg.png").is_file() and not force:
        return folder
    CACHE.mkdir(parents=True, exist_ok=True)
    raw_path = CACHE / f"{scene_id}_raw.png"
    meta = {"provider": "siliconflow", "model": "Kwai-Kolors/Kolors"}
    if not raw_path.is_file() or force:
        try:
            png_bytes, g_meta = gemini_client.generate_image_bytes(cfg["prompt"], aspect_ratio="16:9", temperature=0.55)
            raw_path.write_bytes(png_bytes)
            meta = g_meta
        except Exception as exc:
            print(f"[warn] Gemini iso failed for {scene_id}: {exc}; using Kolors")
            siliconflow_client.kolors(
                cfg["prompt"],
                negative="side view, ground level, horizon sky, huge character portrait, HUD buttons, text, watermark",
                size=(1024, 1024),
                seed=cfg["seed"],
                out=raw_path,
            )

    with Image.open(raw_path) as im:
        im.load()
        rgba = im.convert("RGBA")

    palette = load_palette(cfg["palette"])
    w, h = cfg["size"]
    bg = pixelize(rgba, (w, h), palette, mode="scene", dither=True, dither_strength=0.05, despeckle=True)
    bg = quantize(bg, palette)

    folder = LIBRARY / scene_id
    folder.mkdir(parents=True, exist_ok=True)
    bg.save(folder / "bg.png")

    doc = {
        "schema_version": 1,
        "scene_id": scene_id,
        "title": cfg["title"],
        "template": cfg.get("template", "waterfront_road"),
        "palette": cfg["palette"],
        "size": cfg["size"],
        "lanes": {"far": 120, "mid": 200, "near": 290},
        "walk_x": [24, w - 24],
        "layers": [{"file": "bg.png", "z": "back"}],
        "occluders": [],
        "states": {},
        "ambient": [],
        "iso_battlefield": cfg["iso_battlefield"],
        "light": {
            "shadow": palette.roles.get("shadow", "#00000066"),
            "actor_tint": palette.roles.get("actor_tint", "#ffffff"),
            "glow": palette.roles.get("glow", "#ffffff"),
        },
    }
    (folder / "scene.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (folder / "source.json").write_text(json.dumps({
        "origin": "ai_isometric_rts_map",
        "provider": meta.get("provider", "siliconflow"),
        "model": meta.get("model", "Kwai-Kolors/Kolors"),
        "prompt": cfg["prompt"][:240],
        "seed": cfg["seed"],
        "cost_usd": 0.0,
        "license": "generated",
        "author": "soundbook_pipeline",
        "source_url": f"provider://{meta.get('provider', 'siliconflow')}",
        "input_hash": hashlib.sha256((folder / "bg.png").read_bytes()).hexdigest()[:16],
        "created_at": CREATED_AT,
    }, indent=2) + "\n", encoding="utf-8")
    return folder


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--force", action="store_true")
    p.add_argument("--scene", default="", help="Generate one scene id instead of every iso map")
    args = p.parse_args()
    chosen = {args.scene: ISO_SCENES[args.scene]} if args.scene else ISO_SCENES
    out = [str(build_iso_scene(sid, cfg, force=args.force).name) for sid, cfg in chosen.items()]
    print(json.dumps({"iso_scenes": out}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
