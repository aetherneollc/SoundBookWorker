#!/usr/bin/env python3
"""Dedicated 320x180 cinematic pixel-art character & prop closeup plates (Stage 7 Task 09).

Replaces blurry 2x sprite upscales with high-craft 320x180 head-and-shoulders /
eye / weapon-grip closeup plates, each stored as a 3-frame horizontal strip
(960x180 RGBA8, <=48 colors, binary alpha 255) under ``library/closeups/<id>/``.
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
CLOSEUPS_DIR = ROOT / "library" / "closeups"
CACHE = PIPELINE / ".cache" / "closeups_v2_pixel"
PREVIEW = ROOT / "output" / "stage7" / "m2" / "closeups_preview.png"
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from pixelize import Palette, quantize  # noqa: E402
from providers import siliconflow_client  # noqa: E402

W, H = 320, 180
N_FRAMES = 3

CLOSEUP_SPECS = [
    {
        "closeup_id": "ming_soldier_eyes",
        "char_id": "ming_soldier",
        "era": "ming_1644",
        "world": "ming",
        "title": "明军甲士眼神特写",
        "seed": 8201,
        "anim": "lantern_rain",
        "prompt": (
            "16-bit复古横版像素游戏过场特写立绘，合金弹头与武士零(Katana ZERO)精致硬边像素画风，16:9构图。"
            "一名年轻坚毅的明末边军士兵头部与双肩半身特写，头戴浅银灰色宽沿尖顶明代铁笠盔（盔顶带一撮鲜红红缨，"
            "无护颊铁面甲，完全露出清晰的脸颊与下颌轮廓），身穿亮银色札甲与红色领口。"
            "暖黄色皮肤，左下方暖橙灯笼火光照亮浅银帽沿、坚毅双眼与鼻梁，右侧冷暗雨夜城墙与斜雨丝，清晰像素色块与深色1px轮廓线。"
            "16-bit retro pixel art cutscene portrait, crisp hard-edge pixel clusters like Metal Slug and Katana ZERO, "
            "young Ming garrison soldier wearing a LIGHT SILVER wide-brimmed conical Ming iron helmet with a red top tuft "
            "(open face, NO samurai cheek guards), silver lamellar collar, warm yellow-tan skin lit by warm orange lantern light in dark night rain."
        ),
        "negative": "photorealistic, real photo, 3d render, dark black samurai kabuto, cheek armor, menpo, blue skin, anime chibi, text, watermark, blurry",
    },
    {
        "closeup_id": "ming_saber_grip",
        "char_id": "ming_soldier",
        "era": "ming_1644",
        "world": "ming",
        "title": "手腕紧握雁翎刀特写",
        "seed": 8213,
        "anim": "steel_glint",
        "prompt": (
            "16-bit复古横版像素游戏极近景插镜，合金弹头精致硬边像素画风，16:9构图，画面核心90%聚焦在手腕与刀柄。"
            "明军士兵穿着亮银札甲护腕与鲜红袖口，一只暖黄色皮肤的人类右手紧紧攥住中国明代雁翎腰刀的深色缠绳刀柄，"
            "指节发力紧扣，黄铜圆盘护手与垂落的鲜红刀穗清晰可见，一小段雪亮弧形钢刀刃反射暖橙灯笼高光，背景为深蓝暗夜雨丝。"
            "16-bit pixel art extreme close-up insert focusing ONLY on a Ming soldier's bare hand, crimson sleeve cuff, and steel bracer "
            "tightly gripping the cloth-wrapped hilt and brass disc guard of a curved Chinese saber with red tassel in night rain."
        ),
        "negative": "full body, legs, boots, face, gun, modern tactical glove, photorealistic photo, text, watermark, blurry",
    },
    {
        "closeup_id": "qing_bannerman_glare",
        "char_id": "qing_bannerman",
        "era": "ming_1644",
        "world": "ming",
        "title": "清军甲兵凝视特写",
        "seed": 8229,
        "anim": "torch_rain",
        "prompt": (
            "16-bit复古横版像素游戏过场特写立绘，合金弹头与武士零精致硬边像素画风，16:9构图。"
            "一名凶悍沉稳的清初镶黄旗甲兵半身面部特写，头戴铁盔金顶红沿，身穿鲜红色铜泡钉棉甲配明黄色宽领边，"
            "胡须冷峻、怒目直视前方，左侧火光暖橙映亮红甲金边与眼眸，背景暗夜雨城墙，硬边像素色块。"
            "16-bit retro pixel art cutscene portrait of a stern Qing Bordered Yellow Banner armored warrior, "
            "iron helmet with gold finial and red brim, crimson studded brigandine with bright yellow trim collar, firelight in dark night rain."
        ),
        "negative": "photorealistic photo, 3d render, modern helmet, samurai mask, chibi, cartoon, smiling, text, watermark, blurry",
    },
    {
        "closeup_id": "apoc_survivor_eyes",
        "char_id": "apoc_survivor",
        "era": "post_apoc",
        "world": "apocalypse",
        "title": "末日幸存者风镜眼神特写",
        "seed": 8243,
        "anim": "dust_dusk",
        "prompt": (
            "16-bit复古横版像素游戏过场特写立绘，合金弹头与武士零精致硬边像素画风，16:9构图。"
            "一名废土末日男幸存者的面部与双肩特写：身穿军绿色连帽战术防风夹克，戴着一副厚重做旧的废土防尘护目风镜（反光琥珀橙镜片架在额头眉骨上方或半戴眼眶，清晰可见防尘风镜与坚定目光），"
            "左脸颊有一道浅红旧伤疤，暖橙荒原黄昏逆光与飘浮沙尘，硬边像素色块与清晰轮廓线。"
            "16-bit retro pixel art cutscene portrait of a rugged wasteland male survivor in an olive-green hooded jacket, "
            "wearing weathered amber-tinted desert dust goggles clearly visible on his forehead/eyes, cheek scar, fierce determined gaze, dusty sunset haze."
        ),
        "negative": "photorealistic photo, 3d render, medieval armor, helmet, clean shaven pretty boy, no goggles, chibi, neon cyberpunk, text, watermark, blurry",
    },
    {
        "closeup_id": "apoc_trigger_hand",
        "char_id": "apoc_survivor",
        "era": "post_apoc",
        "world": "apocalypse",
        "title": "食指压上扳机大特写",
        # Kolors answers HTTP 451 (sensitive content) to firearm prompts, so this one is drawn by fal klein.
        "provider": "fal",
        "model": "fal-ai/flux-2/klein/4b",
        "size": (1344, 768),
        "seed": 9202,
        "anim": "dust_dusk",
        "prompt": (
            "Detailed 16-bit pixel art cutscene close-up for a 2D game, wide 16:9 frame, hard-edged pixel clusters, "
            "dark outlines, rich shading. Extreme close-up from the side of a man's right hand in a worn fingerless "
            "glove gripping the pistol grip of a black assault rifle held level and pointing right. The index finger "
            "is curled on the trigger inside the trigger guard; part of the receiver and magazine fill the frame. "
            "An olive-green canvas jacket cuff at the wrist. Warm orange dusk light from the side picks out the "
            "knuckles and the steel; behind, an out-of-focus desert at sunset with drifting dust. One hand only, "
            "no face, no text, no watermark."
        ),
        "negative": "",
    },
    # Close-ups of traced characters are drawn from the character's own reference picture
    # (from_character), so the face in the close-up is the face of the sprite.
    {
        "closeup_id": "ming_soldier_v3_eyes",
        "char_id": "ming_soldier_v3",
        "era": "ming_1644",
        "world": "ming",
        "title": "明军士兵眼神特写",
        "provider": "fal",
        "from_character": "ming_soldier_v3",
        "size": (1344, 768),
        "seed": 9301,
        "anim": "lantern_rain",
        "prompt": (
            "Detailed 16-bit pixel art cutscene close-up for a 2D game, wide 16:9 frame, hard-edged pixel clusters, "
            "dark outlines, rich shading. Extreme close-up of this exact character's face and shoulders in "
            "three-quarter view: the same round iron helmet with its red tassel, the same short black beard, the "
            "same dark red studded coat. His eyes are narrowed and fixed on something ahead. Night rain; warm orange "
            "lantern light from the left on the helmet brim and his cheek, a cold dark wet city wall behind. "
            "No text, no watermark."
        ),
        "negative": "",
    },
    {
        "closeup_id": "qing_bannerman_v3_glare",
        "char_id": "qing_bannerman_v3",
        "era": "ming_1644",
        "world": "ming",
        "title": "清军旗甲凝视特写",
        "provider": "fal",
        "from_character": "qing_bannerman_v3",
        "size": (1344, 768),
        "seed": 9302,
        "anim": "torch_rain",
        "prompt": (
            "Detailed 16-bit pixel art cutscene close-up for a 2D game, wide 16:9 frame, hard-edged pixel clusters, "
            "dark outlines, rich shading. Extreme close-up of this exact character's face and shoulders in "
            "three-quarter view: the same pointed steel helmet with its spike and black plume, the same thin "
            "moustache, the same blue studded coat with wide shoulder guards. He glares straight ahead, jaw set. "
            "Night rain; torchlight from the left on the steel and his face, a dark wet city gate behind. "
            "No text, no watermark."
        ),
        "negative": "",
    },
]


def _reference_uri(char_id: str) -> str:
    """A traced character's reference picture as a data URI for an image edit."""
    import base64
    import io
    reference = PIPELINE / ".cache" / "traced" / char_id / "reference.png"
    if not reference.is_file():
        raise FileNotFoundError(f"{char_id} has no reference picture; make the character first")
    buffer = io.BytesIO()
    Image.open(reference).convert("RGB").save(buffer, format="JPEG", quality=94)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _ensure_raw(spec: dict) -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    cid = spec["closeup_id"]
    out = CACHE / f"{cid}_raw.png"
    meta = CACHE / f"{cid}_raw.meta.json"
    sig = {"prompt": spec["prompt"], "negative": spec["negative"], "seed": spec["seed"]}
    if out.is_file() and meta.is_file():
        try:
            if json.loads(meta.read_text(encoding="utf-8")) == sig:
                return out
        except Exception:
            pass
    if spec.get("provider") == "fal":
        from providers import fal_client
        if spec.get("from_character"):
            fal_client.klein_edit(spec["prompt"], [_reference_uri(spec["from_character"])], size=spec["size"],
                                  seed=spec["seed"], out=out, tag=f"closeup-{cid}")
        else:
            fal_client.klein_t2i(spec["prompt"], size=spec["size"], seed=spec["seed"], out=out, tag=f"closeup-{cid}")
    else:
        siliconflow_client.kolors(
            spec["prompt"],
            negative=spec["negative"],
            size=(1024, 1024),
            seed=spec["seed"],
            steps=24,
            guidance=8.0,
            out=out,
        )
    meta.write_text(json.dumps(sig, indent=2), encoding="utf-8")
    return out


def _build_adaptive_palette(name: str, rgb: np.ndarray, n_colors: int = 44) -> Palette:
    im = Image.fromarray(rgb, "RGB")
    q = im.quantize(colors=n_colors, method=Image.Quantize.MEDIANCUT)
    raw = q.getpalette() or []
    colors = ["#14101c"]
    seen = {colors[0]}
    for i in range(0, min(len(raw), n_colors * 3), 3):
        hx = "#%02x%02x%02x" % (raw[i], raw[i + 1], raw[i + 2])
        if hx not in seen:
            seen.add(hx)
            colors.append(hx)
    return Palette(name, colors[:48], roles={"outline": "#14101c"})


def _stylize_to_plate(raw_path: Path, cid: str) -> tuple[np.ndarray, Palette]:
    """Crop central 16:9 composition, stylize into crisp 160x90 pixel clusters (2x nearest -> 320x180)
    so pixel density and cel shading match the 64x96 character sprites with zero photographic jump."""
    with Image.open(raw_path) as im:
        rgb = np.asarray(im.convert("RGB"))
    sh, sw = rgb.shape[:2]
    # Center 16:9 crop biased slightly upward (~42%) so eyes/hands sit in the golden upper-middle third.
    crop_h = int(round(sw * 9.0 / 16.0))
    y0 = max(0, min(sh - crop_h, int(round((sh - crop_h) * 0.42))))
    crop = rgb[y0:y0 + crop_h, :, :]

    # Strong bilateral cel-plane smoothing before 160x90 pixel cluster downsample.
    bgr = cv2.cvtColor(crop, cv2.COLOR_RGB2BGR)
    bgr = cv2.bilateralFilter(bgr, 11, 65, 22)
    bgr = cv2.bilateralFilter(bgr, 9, 48, 16)
    smooth = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)

    # Pixel-art grid resolution (160x90) -> 30-color hard cel quantization -> 2x nearest to 320x180
    pw, ph = W // 2, H // 2
    lo = cv2.resize(smooth, (pw, ph), interpolation=cv2.INTER_AREA)
    # Subtle dark ink seam reinforcement on major silhouette/armor edges
    gray = cv2.cvtColor(lo, cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(gray, 55, 130) > 0
    lo_inked = lo.copy()
    lo_inked[edges] = (lo_inked[edges].astype(np.float32) * 0.35 + np.array([20, 16, 28], dtype=np.float32) * 0.65).astype(np.uint8)

    pal = _build_adaptive_palette(f"closeup_{cid}", lo_inked, n_colors=30)
    rgba_lo = np.dstack([lo_inked, np.full((ph, pw), 255, dtype=np.uint8)])
    q_lo = quantize(Image.fromarray(rgba_lo, "RGBA"), pal, alpha_threshold=128, dither=False)
    q_up = q_lo.resize((W, H), Image.Resampling.NEAREST)
    return np.asarray(q_up.convert("RGBA")), pal


def _animate_3_frames(base_rgba: np.ndarray, pal: Palette, anim_kind: str) -> list[np.ndarray]:
    """Build 3 subtle cinematic living frames (flicker, raindrop/glint, dust drift) quantized to the same palette."""
    frames: list[np.ndarray] = []
    f0 = base_rgba[..., :3].astype(np.float32)

    for idx in range(N_FRAMES):
        cur = f0.copy()
        if anim_kind in ("lantern_rain", "torch_rain"):
            # Subtle warm key-light flicker on left half + 1px crisp diagonal rain streaks
            gain = (1.0, 1.07, 0.96)[idx]
            warm_mask = np.linspace(1.0, 0.15, W, dtype=np.float32)[None, :, None]
            cur[..., 0] = np.clip(cur[..., 0] * (1.0 + (gain - 1.0) * 1.15 * warm_mask[..., 0]), 0, 255)
            cur[..., 1] = np.clip(cur[..., 1] * (1.0 + (gain - 1.0) * 0.85 * warm_mask[..., 0]), 0, 255)
            # Deterministic crisp foreground/midground rain streaks
            for k in range(22):
                rx = (k * 43 + idx * 17 + 9) % (W - 4)
                ry = (k * 29 + idx * 31 + 5) % (H - 8)
                cur[ry:ry + 4, rx, :] = [188, 214, 232]
                cur[ry + 4:ry + 6, rx + 1, :] = [132, 166, 192]
        elif anim_kind == "steel_glint":
            # Subtle 1px grip shift on frame 1-2 + traveling specular glint along blade diagonal
            if idx == 1:
                cur = np.roll(cur, shift=1, axis=1)
                cur[:, 0, :] = f0[:, 0, :]
            gx = 90 + idx * 42
            gy = 64 + idx * 16
            for d in range(-10, 11):
                px = min(W - 1, max(0, gx + d))
                py = min(H - 1, max(0, gy - d // 2))
                cur[py, px] = np.clip(cur[py, px] + np.array([75, 70, 55]), 0, 255)
            for k in range(16):
                rx = (k * 53 + idx * 19 + 7) % (W - 3)
                ry = (k * 37 + idx * 27 + 3) % (H - 6)
                cur[ry:ry + 3, rx] = [196, 220, 236]
        else:  # dust_dusk
            # Subtle warm dusk pulse + floating dust motes / heat shimmer
            gain = (1.0, 1.04, 0.98)[idx]
            cur = np.clip(cur * gain, 0, 255)
            if idx == 2:
                cur = np.roll(cur, shift=-1, axis=0)
                cur[-1, :, :] = f0[-1, :, :]
            for k in range(28):
                dx = (k * 37 + idx * 23 + 11) % (W - 2)
                dy = (k * 23 + idx * 7 + 13) % (H - 2)
                cur[dy, dx] = [238, 190, 128]
                if k % 3 == 0:
                    cur[dy, min(W - 1, dx + 1)] = [212, 152, 92]

        rgba = np.dstack([cur.astype(np.uint8), np.full((H, W), 255, dtype=np.uint8)])
        q_im = quantize(Image.fromarray(rgba, "RGBA"), pal, alpha_threshold=128, dither=False)
        frames.append(np.asarray(q_im.convert("RGBA")))
    return frames


# Where the face of a made character is seen: the light and the weather of its world.
FACE_SETTINGS = {
    "ming": ("lantern_rain", "Night rain; warm orange lantern light from the left on {his} face, a cold dark wet "
                             "city wall behind."),
    "apocalypse": ("dust_dusk", "Warm orange dusk light from the side on {his} face, drifting dust, an "
                                "out-of-focus desert at sunset behind."),
}
FACE_SETTING = ("dust_dusk", "Soft warm light from the left on {his} face, a dark out-of-focus background.")


def face_spec(char_id: str, *, title: str, era: str, world: str, appearance: str, gender: str = "m") -> dict:
    """The close-up of a traced character's face, <char_id>_eyes. It is drawn from the character's
    own reference picture, so the face in the close-up is the face of the sprite."""
    his = "her" if str(gender).lower().startswith("f") else "his"
    anim, setting = FACE_SETTINGS.get(world, FACE_SETTING)
    return {
        "closeup_id": f"{char_id}_eyes", "char_id": char_id, "era": era, "world": world, "title": title,
        "provider": "fal", "from_character": char_id, "size": (1344, 768),
        "seed": 9000 + int(hashlib.sha256(char_id.encode("utf-8")).hexdigest()[:6], 16) % 900,
        "anim": anim,
        "prompt": (
            "Detailed 16-bit pixel art cutscene close-up for a 2D game, wide 16:9 frame, hard-edged pixel clusters, "
            "dark outlines, rich shading. Extreme close-up of this exact character's face and shoulders in "
            f"three-quarter view, the same face, hair, headwear and clothes as in the picture: {appearance.strip()} "
            f"{his.capitalize()} eyes are narrowed and fixed on something ahead. {setting.format(his=his)} "
            "No text, no watermark."
        ),
        "negative": "",
    }


def build_plate(spec: dict, into: Path | None = None) -> tuple[dict, np.ndarray]:
    """Build one plate in library/closeups (or `into`). Returns its check figures and its first frame."""
    cid = spec["closeup_id"]
    # Every plate is a generated picture reduced to pixel clusters; none is drawn in code.
    raw = _ensure_raw(spec)
    base, pal = _stylize_to_plate(raw, cid)
    frames = _animate_3_frames(base, pal, spec["anim"])
    strip = np.concatenate(frames, axis=1)  # 960x180

    folder = (into or CLOSEUPS_DIR) / cid
    folder.mkdir(parents=True, exist_ok=True)
    sheet_path = folder / "sheet.png"
    Image.fromarray(strip, "RGBA").save(sheet_path)
    if cid == "ming_saber_grip":
        from gen_cinematic_characters import render_native_saber_grip
        render_native_saber_grip(folder / "sheet_hi.png")

    meta = {
        "schema_version": 1,
        "closeup_id": cid,
        "char_id": spec["char_id"],
        "title": spec["title"],
        "era": spec["era"],
        "world": spec["world"],
        "style_tier": "production_v2",
        "size": [W, H],
        "frames": N_FRAMES,
        "fps": 4,
        "loop": True,
        "file": "sheet.png",
    }
    (folder / "closeup.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if spec.get("model"):
        model = spec["model"]
    elif spec.get("provider") == "fal":
        from providers import fal_client
        model = fal_client.EDIT_MODEL if spec.get("from_character") else fal_client.T2I_MODEL
    else:
        model = "Kwai-Kolors/Kolors"
    source = {
        "origin": "generated",
        "provider": spec.get("provider", "siliconflow"),
        "model": model,
        "prompt": spec["prompt"],
        "seed": spec["seed"],
        "cost_usd": 0.0,
        "license": "generated_internal",
        "author": "soundbook_pipeline",
        "source_url": "godot_pixel/asset_pipeline/gen_character_closeups.py",
        "input_hash": hashlib.sha256(sheet_path.read_bytes()).hexdigest(),
        "created_at": "2026-12-07T00:00:00Z",
    }
    (folder / "source.json").write_text(json.dumps(source, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    n_colors = len(np.unique(strip[..., :3].reshape(-1, 3), axis=0))
    return {
        "closeup_id": cid,
        "sheet_size": [int(strip.shape[1]), int(strip.shape[0])],
        "colors": int(n_colors),
        "alpha_all_255": bool((strip[..., 3] == 255).all()),
    }, frames[0]


def build_all(only: set[str] | None = None) -> list[dict]:
    """Rebuild the close-up plates; `only` limits it to those ids."""
    results = []
    preview_tiles: list[tuple[str, np.ndarray]] = []
    for spec in CLOSEUP_SPECS:
        if only and spec["closeup_id"] not in only:
            continue
        result, first = build_plate(spec)
        results.append(result)
        preview_tiles.append((spec["closeup_id"], first))

    # 2x contact sheet (2 columns x 3 rows)
    scale = 2
    pw, ph = W * scale, H * scale
    pad, lh = 16, 22
    cols, rows = 2, 3
    canvas = Image.new("RGB", (pad * (cols + 1) + cols * pw, pad * (rows + 1) + rows * (ph + lh)), (14, 16, 24))
    draw = ImageDraw.Draw(canvas)
    for i, (cid, f0) in enumerate(preview_tiles):
        r, c = divmod(i, cols)
        x = pad + c * (pw + pad)
        y = pad + r * (ph + lh + pad)
        draw.text((x, y), f"{cid} (320x180 @2x)", fill=(246, 232, 180))
        im2 = Image.fromarray(f0[..., :3], "RGB").resize((pw, ph), Image.Resampling.NEAREST)
        canvas.paste(im2, (x, y + lh))
    PREVIEW.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(PREVIEW)
    return results


if __name__ == "__main__":
    import argparse
    cli = argparse.ArgumentParser(description="Build the close-up plates in library/closeups.")
    cli.add_argument("--only", nargs="*", help="close-up ids to rebuild (default: all)")
    res = build_all(set(cli.parse_args().only or []) or None)
    print(json.dumps(res, ensure_ascii=False, indent=2))
