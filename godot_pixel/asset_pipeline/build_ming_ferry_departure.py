"""Extract the dock's existing ferry and prepare a matching empty-water plate.

This is a deterministic, zero-cost derivative of the generated Ming dock plate.  The masked
ferry keeps source pixels; the empty background extends adjacent mountains and water into the
area the source ferry occupied.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "library"
SOURCE = LIBRARY / "scenes" / "ming_river_dock"
SCENE_OUT = LIBRARY / "scenes" / "ming_river_dock_departure"
PROP_OUT = LIBRARY / "props" / "ming_ferry_departing"

# Manual pixel-edge traces from the source ship, plus its low-opacity reflection.
SAILS = [
    [(149,137),(151,131),(156,127),(160,130),(165,142),(168,157),(168,168),(156,169),(149,165)],
    [(168,91),(175,98),(181,96),(187,90),(192,83),(199,81),(204,86),(208,102),(213,125),
     (219,148),(226,165),(225,173),(214,176),(200,175),(185,175),(174,176),(172,155),(169,129)],
    [(228,112),(236,117),(242,121),(247,107),(253,109),(258,115),(263,126),(268,142),(271,160),
     (268,172),(253,176),(239,177),(232,174),(230,158),(230,139)],
    [(263,130),(270,133),(276,138),(281,145),(285,156),(286,165),(282,170),(271,169),(267,157)],
    [(204,68),(210,67),(216,70),(222,71),(220,77),(224,79),(215,80),(208,77),(204,76)],
    [(240,112),(246,111),(251,114),(257,115),(256,120),(262,123),(252,121),(246,118),(240,118)],
]
HULL = [(136,165),(145,162),(157,164),(168,167),(182,167),(198,168),(216,168),(232,166),
        (249,164),(265,163),(282,160),(298,155),(305,156),(302,163),(297,168),(293,176),
        (286,182),(278,189),(268,195),(258,201),(247,207),(235,213),(222,217),(207,219),
        (191,217),(177,213),(163,208),(152,203),(145,195),(140,185),(137,176)]
MASTS_AND_RIGGING = [
    ([(156,123),(155,171)],2), ([(202,64),(198,176)],2), ([(241,109),(238,176)],2),
    ([(263,125),(261,174)],2), ([(157,128),(151,169)],1), ([(201,74),(177,171)],1),
    ([(202,77),(226,169)],1), ([(241,116),(230,174)],1), ([(242,116),(267,169)],1),
    ([(263,132),(301,158)],1), ([(202,76),(155,161)],1),
]
REFLECTION = [(150,188),(166,190),(184,194),(205,193),(226,194),(247,191),(268,189),(288,183),
              (283,202),(270,211),(250,217),(228,221),(208,220),(187,216),(168,211),(155,203)]


def boat_sprite(source: Image.Image) -> Image.Image:
    mask = Image.new("L", source.size, 0)
    draw = ImageDraw.Draw(mask)
    for polygon in SAILS:
        draw.polygon(polygon, fill=255)
    draw.polygon(HULL, fill=255)
    for points, width in MASTS_AND_RIGGING:
        draw.line(points, fill=255, width=width)
    reflection = Image.new("L", source.size, 0)
    ImageDraw.Draw(reflection).polygon(REFLECTION, fill=255)
    refl_arr = np.asarray(reflection) > 0
    yy, xx = np.indices(refl_arr.shape)
    # Classic pixel-art horizontal water-ripple scanline dither (binary 0/255 alpha, zero blur).
    dithered_refl = (refl_arr & (((yy % 2) == 0) | (((xx + yy) % 4) == 0))).astype(np.uint8) * 255
    alpha = Image.fromarray(np.maximum(np.asarray(mask), dithered_refl))
    bounds = alpha.getbbox()
    assert bounds is not None
    src_rgba = np.asarray(source.convert("RGBA")).copy()
    water_only = (dithered_refl > 0) & (np.asarray(mask) == 0)
    src_rgba[water_only, :3] = np.clip(src_rgba[water_only, :3].astype(np.int16) * 68 // 100, 0, 255).astype(np.uint8)
    tinted = Image.fromarray(src_rgba, "RGBA")
    return tinted.crop(bounds) if bounds == (0,0,*source.size) else _crop_with_alpha(tinted, alpha, bounds)


def _crop_with_alpha(source: Image.Image, alpha: Image.Image, bounds: tuple[int,int,int,int]) -> Image.Image:
    sprite = source.crop(bounds).convert("RGBA")
    sprite.putalpha(alpha.crop(bounds))
    return sprite


def empty_dock(source: Image.Image) -> Image.Image:
    """Extend the visually matching open river/mountain texture behind the moving ship."""
    original = np.asarray(source.convert("RGB"))
    plate = original.copy()
    left, right = 112, 320
    clear_water = original[:, :left]
    for x in range(left, right):
        offset = (x - left) % (2 * left)
        sample_x = left - 1 - offset if offset < left else offset - left
        plate[:, x] = clear_water[:, sample_x]
    # Blend in empty columns on either side of the full source silhouette.
    # Blending over the boat itself leaves a second sail behind as it moves.
    for index in range(20):
        t = (index + 1) / 21
        x = left + index
        plate[:, x] = np.rint(original[:, x] * (1-t) + plate[:, x] * t).astype(np.uint8)
    for index in range(12):
        t = (index + 1) / 13
        x = right - 12 + index
        plate[:, x] = np.rint(plate[:, x] * (1-t) + original[:, x] * t).astype(np.uint8)
    return Image.fromarray(plate, "RGB").convert("RGBA")


def main() -> None:
    source = Image.open(SOURCE / "bg.png").convert("RGBA")
    ferry = boat_sprite(source)
    cell_w, cell_h = ferry.size
    far = ferry.resize((round(cell_w * 0.62), round(cell_h * 0.62)), Image.Resampling.NEAREST)
    sheet = Image.new("RGBA", (cell_w, cell_h * 3), (0,0,0,0))
    sheet.alpha_composite(ferry, (0,0))
    sheet.alpha_composite(far, ((cell_w-far.width)//2, cell_h-far.height))
    sheet.alpha_composite(ferry.transpose(Image.Transpose.FLIP_LEFT_RIGHT), (0, cell_h * 2))

    SCENE_OUT.mkdir(parents=True, exist_ok=True)
    PROP_OUT.mkdir(parents=True, exist_ok=True)
    empty_dock(source).save(SCENE_OUT / "bg.png")
    sheet.save(PROP_OUT / "sheet.png")

    scene = json.loads((SOURCE / "scene.json").read_text(encoding="utf-8"))
    scene["scene_id"] = "ming_river_dock_departure"
    scene["title"] = "江雾渡口·离岸"
    (SCENE_OUT / "scene.json").write_text(json.dumps(scene, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    scene_source = json.loads((SOURCE / "source.json").read_text(encoding="utf-8"))
    scene_source.update(origin="derived_scene_plate", source_asset="godot_pixel/library/scenes/ming_river_dock/bg.png",
                        operation="repeat and edge-blend adjacent empty mountain-and-water pixels across the source ferry area",
                        cost_usd=0.0)
    (SCENE_OUT / "source.json").write_text(json.dumps(scene_source, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    prop = {
        "schema_version": 1, "prop_id": "ming_ferry_departing", "title": "南明木帆船", "role": "prop",
        "era": "ming_1644", "world": "ming", "style_tier": "production_v2", "allowed_roles": ["prop"],
        "deprecated": False, "tags": ["ming", "ferry", "river", "departing"], "cell": [cell_w, cell_h],
        "foot": [cell_w // 2, cell_h - 1], "shadow_w": 0, "holdable": False, "stands": "ground",
        "states": {
            "default": {"row": 0, "frames": 1, "fps": 1, "loop": False},
            "far": {"row": 1, "frames": 1, "fps": 1, "loop": False},
            "departing": {"row": 2, "frames": 1, "fps": 1, "loop": False},
        },
    }
    (PROP_OUT / "prop.json").write_text(json.dumps(prop, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    prop_source = {
        "origin": "pixel_art_extraction", "provider": "existing_generated_scene_asset",
        "source_asset": "godot_pixel/library/scenes/ming_river_dock/bg.png",
        "source_record": "godot_pixel/library/scenes/ming_river_dock/source.json",
        "source_author": "ai_pipeline", "source_license": "generated", "extraction": "manually traced pixel silhouette and low-opacity reflection",
        "far_state": "nearest-neighbor 62% scale of the same extracted sprite",
        "departing_state": "mirrored source so the bow faces the direction of motion", "cost_usd": 0.0,
    }
    (PROP_OUT / "source.json").write_text(json.dumps(prop_source, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"ferry={cell_w}x{cell_h}; scene={SCENE_OUT.relative_to(ROOT.parent)}; prop={PROP_OUT.relative_to(ROOT.parent)}")


if __name__ == "__main__":
    main()
