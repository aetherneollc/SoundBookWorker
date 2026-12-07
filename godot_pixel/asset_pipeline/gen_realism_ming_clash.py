#!/usr/bin/env python3
"""Phase 2B: photoreal Ming wall, clash actors, and the saber-grip insert.

Photographs come from SiliconFlow Kolors (the wall, free) and fal.ai FLUX.2
Klein (both actors and the wrist). Local code only keys the studio backdrop,
scales helmet-to-sole to 300 px, and composites review sheets. It never draws
a person, a hand, or a weapon with polygons.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

PIPELINE = Path(__file__).resolve().parent
ROOT = PIPELINE.parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

OUT = ROOT / "output" / "stage7" / "realism_pass" / "phase2" / "ming"
RAW = OUT / "raw"
FRAMES = OUT / "frames"
CLOSEUP_DIR = ROOT / "library" / "closeups" / "ming_saber_grip"

# This task's spend is capped on its own ledger so a shared book cannot
# authorize calls past $0.45, and other jobs cannot eat this budget.
os.environ["PIXEL_FAL_LEDGER"] = str(OUT / "fal_ledger.json")
os.environ["PIXEL_FAL_BUDGET_USD"] = "0.45"

from providers.fal_client import FalClientError, klein_edit, klein_t2i, read_ledger  # noqa: E402
from providers.siliconflow_client import kolors, read_sidecar  # noqa: E402

TAG = "s7-ming2b"
TASK_BUDGET_USD = 0.45
TARGET_BODY = 300
PX_PER_M = round(300 / 1.75, 4)
CANVAS_W, CANVAS_H = 1920, 1280
VIEW = (160, 560, 1440, 1280)  # 1280x720 main window
FOOT_Y = 1192
BODY_SIZE = (768, 1344)
GRIP_SIZE = (1280, 720)
KOLORS_SIZE = (1024, 1024)

MING_SEED = 881301
QING_SEED = 881401
GRIP_SEED = 881501
WALL_SEED = 881201
GROUND_SEED = 881211

MING_POSES = (
    ("ming_00_guard", 881311, "both"),
    ("ming_01_raise", 881312, "front"),
    ("ming_02_clash", 881313, "front"),
    ("ming_03_recover", 881314, "both"),
)
QING_POSES = (
    ("qing_00_aim", 881411, "both"),
    ("qing_01_brace", 881412, "back"),
    ("qing_02_lowered", 881413, "back"),
)

MING_LOCK = (
    "Same adult East Asian man, about 32 years old, lean build, real facial features visible "
    "under the helmet brim: brow, eyes, nose, lips, jaw, short black hair. "
    "Ming dynasty white and silver cotton brigandine armor with metal studs, a crimson silk sash, "
    "an iron kettle helmet, dark trousers, black leather war boots. "
    "Right forearm wears one polished silver steel vambrace with exactly two red cord wraps and "
    "exactly three round copper rivets. "
    "Right hand holds one Ming willow-leaf saber: cloth-wrapped wooden grip, one round brass disc guard, "
    "one curved steel blade clearly separate from the arm. "
    "He faces screen-right, toward an off-camera opponent. "
    "Full body from helmet crown to boot soles inside the frame, with a small white margin. "
    "Flat pure white studio background, no floor, no shadow, no scenery, no rain, no text, no second person."
)

QING_LOCK = (
    "Same adult East Asian man, about 35, heavier build, real face visible under the helmet brim. "
    "Dark crimson red armor with a brighter red border trim, a matching iron helmet, dark trousers, "
    "black boots. "
    "He holds one real matchlock arquebus: a brown wooden shoulder stock, a long dark iron barrel, "
    "and a bright metal muzzle band. Stock, barrel, and muzzle band are three separate shapes, not one stick. "
    "He faces screen-left, toward an off-camera opponent. "
    "Full body from helmet crown to boot soles inside the frame, with a small white margin. "
    "Flat pure white studio background, no floor, no shadow, no scenery, no rain, no text, no second person."
)

WALL_PROMPT = (
    "正面平拍，相机与墙面完全平行，不要透视，不要街道。"
    "暴雨夜，青灰砖墙从左到右横贯全幅。墙顶是一排城垛方齿，左上方一座飞檐箭楼。"
    "箭楼屋檐下挂三盏暖琥珀色纸灯笼，灯光从左上方照亮湿砖。"
    "右侧一面破损暗红战旗，旗面是纯色布，上面一个字都没有。"
    "画面最下方约四分之一是完全空着的水平青石板，石缝与底边平行，只有暖色水洼倒影。"
    "没有门，没有拱洞，没有路，没有人，没有汉字，没有字母。"
)

WALL_NEGATIVE = (
    "人, 人物, 士兵, 人脸, 马, 刀, 枪, 文字, 汉字, 字母, 招牌, 水印, "
    "城门, 拱门, 门洞, 隧道, 大路, 道路, 消失点, 对称, 中轴, 透视大道, "
    "台阶, 栏杆, 石堆, 卡通, 动漫, 像素, "
    "person, people, soldier, gate, arch, tunnel, road, vanishing point, text, watermark"
)

GROUND_PROMPT = (
    "正上方俯拍的雨夜青石板铺地，石板铺满整个画面，石缝清晰，表面湿润。"
    "只有石板和水洼，水洼里有暖琥珀色灯光的倒影。画面中不要灯笼本体，不要植物，"
    "不要栏杆，不要台阶，不要人，不要任何立着的物体。"
)

MING_POSES_PROMPT = {
    "ming_00_guard": (
        "Edit the photo. Keep the identical man, armor, crimson sash, helmet, silver right vambrace "
        "with two red cords and three copper rivets, and the same saber. "
        "Change only the pose: a stable guard stance facing screen-right, weight centered, "
        "both boots planted, right hand holding the saber low and ready in front of the body so the "
        "silver vambrace, red cords, brass guard, and steel blade are all clearly visible and separate. "
        "Left arm relaxed. White background, full body, boots and helmet inside the frame."
    ),
    "ming_01_raise": (
        "Edit the photo. Keep the identical man, armor, sash, helmet, silver right vambrace with two red "
        "cords and three copper rivets, and the same saber. "
        "Change only the pose: he steps toward screen-right and leans in, right arm raised high, "
        "the saber points up and forward toward the opponent. The steel blade is a separate shape from "
        "the forearm, not fused to the arm. Front knee soft, weight moving forward. "
        "White background, full body, boots and helmet inside the frame."
    ),
    "ming_02_clash": (
        "Edit the photo. Keep the identical man, armor, sash, helmet, silver right vambrace with two red "
        "cords and three copper rivets, and the same saber. "
        "Change only the pose: the moment of a powerful cut and block. Weight drives forward, front knee "
        "bent, rear heel lifted slightly, torso rotated, right arm extended as the saber chops forward "
        "and down toward screen-right. The blade stays a separate steel shape from the arm. "
        "This is a forceful athletic pose, not a stiff standing pose. "
        "White background, full body, boots and helmet inside the frame."
    ),
    "ming_03_recover": (
        "Edit the photo. Keep the identical man, armor, sash, helmet, silver right vambrace with two red "
        "cords and three copper rivets, and the same saber. "
        "Change only the pose: he has finished the cut and settles back into a stable stance, weight "
        "centered again, both boots planted, saber lowered but still in the right hand, eyes locked "
        "toward screen-right. White background, full body, boots and helmet inside the frame."
    ),
}

QING_POSES_PROMPT = {
    "qing_00_aim": (
        "Edit the photo. Keep the identical man, crimson-trimmed armor, helmet, and the same matchlock: "
        "wooden stock, long iron barrel, metal muzzle band, three separate parts. "
        "Change only the pose: he aims the matchlock level toward screen-left with both hands, "
        "body slightly turned, weight ready. The barrel is horizontal and clearly not a plain pole. "
        "White background, full body, boots and helmet inside the frame."
    ),
    "qing_01_brace": (
        "Edit the photo. Keep the identical man, crimson-trimmed armor, helmet, and the same matchlock "
        "with wooden stock, iron barrel, and metal muzzle band. "
        "Change only the pose: a clash hits him. His torso leans backward, rear leg pushes into the ground, "
        "front foot slides, and the long gun barrel is knocked upward and aside, no longer aimed level. "
        "White background, full body, boots and helmet inside the frame."
    ),
    "qing_02_lowered": (
        "Edit the photo. Keep the identical man, crimson-trimmed armor, helmet, and the same matchlock. "
        "Change only the pose: he has given ground. He stepped half a pace backward, shoulders turned "
        "slightly, and the matchlock now hangs LOW beside his right hip, muzzle pointing at the ground, "
        "not aimed. He looks toward screen-left. White background, full body, boots and helmet inside the frame."
    ),
}

GRIP_PROMPT = (
    "Use the reference only to lock identity. Create a cinematic rainy-night close-up, 16:9, of THIS man's "
    "right hand gripping the same saber. Macro photograph, not a diagram. "
    "Anatomically correct adult right hand: visible skin texture, knuckles, and tendons on the back of the hand. "
    "The thumb wraps naturally over the outside of the index and middle fingers. The web between thumb and "
    "index sits tight under the round brass guard. Four fingers close around the cloth-wrapped wooden grip "
    "with real overlap and perspective, not four parallel flesh-colored tubes. "
    "The curved steel blade leaves the guard and angles up out of the top of the frame. "
    "The sleeve meets the wrist. On the wrist is the same polished silver steel vambrace, exactly two red "
    "cord wraps, and exactly three round copper rivets. "
    "Rain droplets on metal and skin. Warm amber lantern rim light from the upper left, cool blue night fill. "
    "Dark rainy background, no text, no second hand, no extra fingers."
)


def _sidecar(path: Path) -> Path:
    return path.with_suffix(path.suffix + ".json")


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def task_spent() -> float:
    total = 0.0
    for entry in read_ledger().get("entries", []):
        if str(entry.get("tag", "")).startswith(TAG):
            total += float(entry.get("estimated_cost_usd") or 0)
    return total


def _quote(size: tuple[int, int], edit: bool) -> float:
    megapixels = (size[0] * size[1]) / 1_000_000
    return megapixels * (0.010 if edit else 0.005) * 1.08


def _reserve(size: tuple[int, int], edit: bool, label: str) -> None:
    quote = _quote(size, edit)
    spent = task_spent()
    if spent + quote > TASK_BUDGET_USD:
        raise SystemExit(
            f"stop {label}: spent ${spent:.4f} + quote ${quote:.4f} would pass ${TASK_BUDGET_USD:.2f}"
        )
    print(f"[budget] {label} spent ${spent:.4f} quote ${quote:.4f}", flush=True)


def _font(size: int) -> ImageFont.ImageFont:
    for path in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\arial.ttf"):
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _subject_rows(rgb: np.ndarray) -> tuple[int, int] | None:
    sample = rgb.astype(np.float32)
    height, width = sample.shape[:2]
    margin = max(8, min(height, width) // 28)
    corners = np.concatenate([
        sample[:margin, :margin].reshape(-1, 3),
        sample[:margin, -margin:].reshape(-1, 3),
        sample[-margin:, :margin].reshape(-1, 3),
        sample[-margin:, -margin:].reshape(-1, 3),
    ], axis=0)
    background = np.median(corners, axis=0)
    distance = np.linalg.norm(sample - background, axis=-1)
    mask = distance > 26
    rows = np.where(mask.any(axis=1))[0]
    if len(rows) == 0:
        return None
    return int(rows.min()), int(rows.max())


def framing_report(path: Path) -> dict:
    rgb = np.asarray(Image.open(path).convert("RGB"))
    height = rgb.shape[0]
    span = _subject_rows(rgb)
    if span is None:
        return {"ok": False, "reason": "empty"}
    top, bottom = span
    top_gap = top / height
    bot_gap = (height - 1 - bottom) / height
    ok = 0.004 <= top_gap <= 0.16 and 0.004 <= bot_gap <= 0.16
    return {
        "ok": ok,
        "top_gap": round(top_gap, 3),
        "bot_gap": round(bot_gap, 3),
        "reason": "" if ok else "cropped",
    }


def generate_wall(seed: int = WALL_SEED) -> Path:
    RAW.mkdir(parents=True, exist_ok=True)
    dest = RAW / f"kolors_wall_{seed}.png"
    print(f"[kolors] wall seed {seed}", flush=True)
    kolors(
        WALL_PROMPT,
        negative=WALL_NEGATIVE,
        size=KOLORS_SIZE,
        seed=seed,
        steps=30,
        guidance=11.0,
        out=dest,
    )
    return dest


def generate_ground(seed: int = GROUND_SEED) -> Path:
    RAW.mkdir(parents=True, exist_ok=True)
    dest = RAW / f"kolors_ground_{seed}.png"
    print(f"[kolors] ground seed {seed}", flush=True)
    kolors(
        GROUND_PROMPT,
        negative=WALL_NEGATIVE,
        size=KOLORS_SIZE,
        seed=seed,
        steps=24,
        guidance=7.0,
        out=dest,
    )
    return dest


def _unsharp(image: Image.Image, radius: float, percent: int) -> Image.Image:
    return image.filter(ImageFilter.UnsharpMask(radius=radius, percent=percent, threshold=2))


def _scrub_flag_marks(image: Image.Image) -> Image.Image:
    """Cover pale strokes on the red flag so they do not read as writing."""
    arr = np.asarray(image.convert("RGB"))
    red, green, blue = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    cloth = (red > 120) & (red > blue + 30) & (red > green + 15)
    # Pale or gold strokes sit above the cloth. Limit the search to the hoist side of the flag.
    hoist = np.zeros(cloth.shape, dtype=bool)
    hoist[300:470, 780:1000] = True
    marks = cloth & hoist & (green > 55) & (red > 145) & ((green.astype(np.int16) + blue.astype(np.int16)) > 150)
    mask = cv2.dilate(marks.astype(np.uint8) * 255, np.ones((7, 7), np.uint8), iterations=1)
    if int(mask.sum()) < 255:
        return image
    cleaned = cv2.inpaint(cv2.cvtColor(arr, cv2.COLOR_RGB2BGR), mask, 5, cv2.INPAINT_TELEA)
    return Image.fromarray(cv2.cvtColor(cleaned, cv2.COLOR_BGR2RGB), "RGB")


def assemble_flat(wall_path: Path, ground_path: Path) -> Path:
    """Uniform-scale the arch-free parapet, then lay a flat wet pavement under y=1055."""
    wall = _scrub_flag_marks(Image.open(wall_path).convert("RGB"))
    upper_src = wall.crop((0, 0, wall.width, 440))
    scale = CANVAS_W / upper_src.width
    upper = _unsharp(
        upper_src.resize((CANVAS_W, max(1, int(round(upper_src.height * scale)))), Image.Resampling.LANCZOS),
        1.1,
        42,
    )
    upper_h = 1055
    canvas = Image.new("RGB", (CANVAS_W, CANVAS_H))
    sky_h = max(0, upper_h - upper.height)
    if sky_h:
        sky = upper.crop((0, 0, CANVAS_W, 24)).resize((CANVAS_W, sky_h), Image.Resampling.BILINEAR)
        canvas.paste(sky, (0, 0))
    canvas.paste(upper, (0, sky_h))
    # Slide the parapet left so the red flag enters the 1280-wide main window.
    shift = 240
    slid = Image.new("RGB", (CANVAS_W, upper_h))
    slid.paste(canvas.crop((shift, 0, CANVAS_W, upper_h)), (0, 0))
    edge = canvas.crop((CANVAS_W - 28, 0, CANVAS_W, upper_h)).resize((shift, upper_h), Image.Resampling.BILINEAR)
    slid.paste(edge, (CANVAS_W - shift, 0))
    canvas.paste(slid, (0, 0))

    paver = np.asarray(Image.open(ground_path).convert("RGB"))
    ph, pw = paver.shape[:2]
    src_pts = np.float32([[24, int(ph * 0.34)], [pw - 24, int(ph * 0.30)], [pw - 6, ph - 6], [6, ph - 6]])
    dst_pts = np.float32([[0, 0], [pw - 1, 0], [pw - 1, ph - 1], [0, ph - 1]])
    flat = cv2.warpPerspective(paver, cv2.getPerspectiveTransform(src_pts, dst_pts), (pw, ph))
    # Right-of-center band avoids the corner plant and keeps a warm reflection.
    band = Image.fromarray(flat).crop((220, 420, pw - 30, ph - 20))
    pavement = _unsharp(
        band.resize((CANVAS_W, CANVAS_H - upper_h), Image.Resampling.LANCZOS),
        0.5,
        16,
    )
    canvas.paste(pavement, (0, upper_h))
    seam = 22
    upper_edge = np.asarray(canvas.crop((0, upper_h - seam, CANVAS_W, upper_h))).astype(np.float32)
    lower_edge = np.asarray(pavement.crop((0, 0, CANVAS_W, seam))).astype(np.float32)
    ramp = np.linspace(0.0, 1.0, seam, dtype=np.float32)[:, None, None]
    blended = upper_edge * (1.0 - ramp) + lower_edge * ramp
    canvas.paste(Image.fromarray(np.clip(blended, 0, 255).astype(np.uint8), "RGB"), (0, upper_h - seam))

    OUT.mkdir(parents=True, exist_ok=True)
    dest = OUT / "ming_wall_bg_1920x1280.png"
    canvas.save(dest, format="PNG")
    preview = canvas.crop(VIEW)
    preview.save(OUT / "preview_ming_wall_viewport.png", format="PNG")
    side = read_sidecar(wall_path)
    meta = {
        "wall": wall_path.name,
        "ground": ground_path.name,
        "wall_crop_rows": [0, 440],
        "ground_crop": "warped overhead pavers, right-of-center band",
        "seed": side.get("seed"),
        "model": side.get("model"),
        "cost_usd": 0,
        "canvas": [CANVAS_W, CANVAS_H],
        "viewport": list(VIEW),
        "foot_y": FOOT_Y,
        "note": "Arch and receding road cropped off. Flag pale marks inpainted. Pavement is the near strip, stretched flat.",
    }
    (OUT / "ming_wall_bg.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[wall] {dest}", flush=True)
    return dest


def assemble_wall(
    wall_path: Path,
    ground_path: Path | None,
    *,
    wall_band: tuple[int, int] = (280, 860),
    ground_band: tuple[int, int] = (760, 980),
) -> Path:
    """Place architecture in y=0..1054 and a clean wet pavement in y=1055..1280.

    ``wall_band`` and ``ground_band`` are rows of the 1024 source. They are
    chosen after looking at the plate, then passed back in.
    """
    wall = Image.open(wall_path).convert("RGB")
    if wall.size != KOLORS_SIZE:
        wall = wall.resize(KOLORS_SIZE, Image.Resampling.LANCZOS)
    y0, y1 = wall_band
    y0 = max(0, min(y0, 1022))
    y1 = max(y0 + 8, min(y1, 1024))
    upper_h = 1055
    upper = wall.crop((0, y0, 1024, y1)).resize((CANVAS_W, upper_h), Image.Resampling.LANCZOS)
    upper = _unsharp(upper, 1.15, 48)

    if ground_path is not None and ground_path.is_file():
        ground = Image.open(ground_path).convert("RGB")
        gy0, gy1 = ground_band
        gy0 = max(0, min(gy0, ground.height - 8))
        gy1 = max(gy0 + 8, min(gy1, ground.height))
        pavement = ground.crop((0, gy0, ground.width, gy1))
    else:
        gy0, gy1 = ground_band
        pavement = wall.crop((0, gy0, 1024, gy1))
    pavement = pavement.resize((CANVAS_W, CANVAS_H - upper_h), Image.Resampling.LANCZOS)
    pavement = _unsharp(pavement, 0.8, 30)
    # A short blend so the wall base meets the pavement instead of a hard cut.
    canvas = Image.new("RGB", (CANVAS_W, CANVAS_H))
    canvas.paste(upper, (0, 0))
    canvas.paste(pavement, (0, upper_h))
    seam = 18
    upper_edge = np.asarray(upper.crop((0, upper_h - seam, CANVAS_W, upper_h))).astype(np.float32)
    lower_edge = np.asarray(pavement.crop((0, 0, CANVAS_W, seam))).astype(np.float32)
    ramp = np.linspace(0.0, 1.0, seam, dtype=np.float32)[:, None, None]
    blended = upper_edge * (1.0 - ramp) + lower_edge * ramp
    canvas.paste(Image.fromarray(np.clip(blended, 0, 255).astype(np.uint8), "RGB"), (0, upper_h - seam))

    dest = OUT / "ming_wall_bg_1920x1280.png"
    OUT.mkdir(parents=True, exist_ok=True)
    canvas.save(dest, format="PNG")
    preview = canvas.crop(VIEW)
    preview_path = OUT / "preview_ming_wall_viewport.png"
    preview.save(preview_path, format="PNG")
    side = read_sidecar(wall_path)
    meta = {
        "wall": wall_path.name,
        "ground": None if ground_path is None else ground_path.name,
        "wall_band": [y0, y1],
        "ground_band": list(ground_band),
        "seed": side.get("seed"),
        "model": side.get("model"),
        "cost_usd": side.get("cost_usd", 0),
        "canvas": [CANVAS_W, CANVAS_H],
        "viewport": [VIEW[0], VIEW[1], VIEW[2], VIEW[3]],
        "foot_y": FOOT_Y,
    }
    (OUT / "ming_wall_bg.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[wall] {dest} preview {preview_path}", flush=True)
    return dest


def _as_edit_ref(path: Path) -> str:
    """fal's storage initiate endpoint currently rejects uploads, so edits go as data URIs."""
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def _generate_plate(prompt: str, seed: int, dest: Path, *, edit_from: Path | None, label: str) -> Path:
    if dest.is_file() and _sidecar(dest).is_file():
        print(f"[cached] {dest.name}", flush=True)
        return dest
    _reserve(BODY_SIZE if edit_from is None else BODY_SIZE, edit_from is not None, label)
    print(f"[{'klein_edit' if edit_from else 'klein_t2i'}] {label} seed {seed}", flush=True)
    if edit_from is None:
        klein_t2i(prompt, size=BODY_SIZE, seed=seed, out=dest, tag=f"{TAG}-{label}")
    else:
        klein_edit(prompt, [_as_edit_ref(edit_from)], size=BODY_SIZE, seed=seed, out=dest, tag=f"{TAG}-{label}")
    report = framing_report(dest)
    print(f"[frame] {dest.name} {report}", flush=True)
    return dest


def generate_master(which: str, seed: int, force: bool = False) -> Path:
    RAW.mkdir(parents=True, exist_ok=True)
    if which == "ming":
        prompt = (
            "RAW full-body DSLR photograph, photoreal, not a painting, not anime, not pixel art, "
            "not a 3D mannequin. " + MING_LOCK
        )
        dest = RAW / "ming_master.png"
        label = "ming-master"
    else:
        prompt = (
            "RAW full-body DSLR photograph, photoreal, not a painting, not anime, not pixel art, "
            "not a 3D mannequin. " + QING_LOCK
        )
        dest = RAW / "qing_master.png"
        label = "qing-master"
    if force and dest.is_file():
        dest.unlink()
        side = _sidecar(dest)
        if side.is_file():
            side.unlink()
    return _generate_plate(prompt, seed, dest, edit_from=None, label=label)


def generate_poses(which: str, force: bool = False) -> None:
    if which == "ming":
        master = RAW / "ming_master.png"
        table = MING_POSES_PROMPT
        poses = MING_POSES
    else:
        master = RAW / "qing_master.png"
        table = QING_POSES_PROMPT
        poses = QING_POSES
    if not master.is_file():
        raise SystemExit(f"missing master {master}")
    for name, seed, _support in poses:
        dest = RAW / f"{name}.png"
        if force and dest.is_file():
            dest.unlink()
            side = _sidecar(dest)
            if side.is_file():
                side.unlink()
        _generate_plate(table[name], seed, dest, edit_from=master, label=name)


def generate_grip(seed: int = GRIP_SEED, force: bool = False) -> Path:
    master = RAW / "ming_master.png"
    if not master.is_file():
        raise SystemExit("missing ming master")
    dest = OUT / "ming_saber_grip_hi.png"
    if force and dest.is_file():
        dest.unlink()
        side = _sidecar(dest)
        if side.is_file():
            side.unlink()
    if not (dest.is_file() and _sidecar(dest).is_file()):
        _reserve(GRIP_SIZE, True, f"grip {seed}")
        print(f"[klein_edit] grip seed {seed}", flush=True)
        refs = [_as_edit_ref(master)]
        raised = RAW / "ming_01_raise.png"
        if raised.is_file():
            refs.append(_as_edit_ref(raised))
        klein_edit(GRIP_PROMPT, refs, size=GRIP_SIZE, seed=seed, out=dest, tag=f"{TAG}-grip-{seed}")
    CLOSEUP_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(dest, CLOSEUP_DIR / "sheet_hi.png")
    side = _sidecar(dest)
    if side.is_file():
        shutil.copyfile(side, CLOSEUP_DIR / "sheet_hi.png.json")
    image = Image.open(dest)
    print(f"[grip] {dest} {image.size}", flush=True)
    return dest


def _background_color(sample: np.ndarray) -> np.ndarray:
    height, width = sample.shape[:2]
    margin = max(8, min(height, width) // 36)
    corners = np.concatenate([
        sample[:margin, :margin].reshape(-1, 3),
        sample[:margin, -margin:].reshape(-1, 3),
        sample[-margin:, :margin].reshape(-1, 3),
        sample[-margin:, -margin:].reshape(-1, 3),
    ], axis=0)
    return np.median(corners, axis=0)


def matte_rgba(rgb: np.ndarray) -> np.ndarray:
    """Key a flat studio plate and keep the weapon if it nearly touches the body."""
    height, width = rgb.shape[:2]
    sample = rgb.astype(np.float32)
    background = _background_color(sample)
    distance = np.linalg.norm(sample - background[None, None, :], axis=-1)
    luminance = sample.mean(axis=-1)
    saturation = sample.max(axis=-1) - sample.min(axis=-1)
    white_plate = float(background.mean()) > 188 and float(background.max() - background.min()) < 36
    if white_plate:
        sure_bg = (distance < 16) | ((luminance > 236) & (saturation < 18) & (distance < 40))
        sure_fg = (distance > 46) & (luminance < 242)
    else:
        red, green, blue = sample[..., 0], sample[..., 1], sample[..., 2]
        chroma = (green > red + 22) & (green > blue + 22) & (green > 110)
        sure_bg = (distance < 22) | chroma
        sure_fg = distance > 58

    sure_bg_u8 = sure_bg.astype(np.uint8)
    count, labels = cv2.connectedComponents(sure_bg_u8, connectivity=4)
    border_ids = set(int(v) for v in np.unique(np.concatenate([
        labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1],
    ])) if int(v) != 0)
    flood = np.isin(labels, list(border_ids)) if border_ids else np.zeros((height, width), dtype=bool)

    mask = np.full((height, width), cv2.GC_PR_FGD, np.uint8)
    mask[sure_bg] = cv2.GC_PR_BGD
    mask[flood] = cv2.GC_BGD
    mask[sure_fg & ~flood] = cv2.GC_FGD
    mask[:2, :] = cv2.GC_BGD
    mask[-2:, :] = cv2.GC_BGD
    mask[:, :2] = cv2.GC_BGD
    mask[:, -2:] = cv2.GC_BGD
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    try:
        cv2.grabCut(bgr, mask, None, np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64), 4, cv2.GC_INIT_WITH_MASK)
        foreground = (mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD)
    except cv2.error:
        foreground = ~flood & (distance > 30)

    count, labels, stats, _ = cv2.connectedComponentsWithStats(foreground.astype(np.uint8), 8)
    if count <= 1:
        raise RuntimeError("matte found no subject")
    order = np.argsort(stats[1:, cv2.CC_STAT_AREA])[::-1] + 1
    main = int(order[0])
    if int(stats[main, cv2.CC_STAT_AREA]) < (height * width) * 0.02:
        raise RuntimeError("matte subject is too small")
    keep = labels == main
    main_area = int(stats[main, cv2.CC_STAT_AREA])
    near = cv2.dilate(keep.astype(np.uint8), np.ones((31, 31), np.uint8)) > 0
    for index in order[1:]:
        area = int(stats[index, cv2.CC_STAT_AREA])
        if area < max(80, int(main_area * 0.004)):
            continue
        piece = labels == int(index)
        if (piece & near).any() or area > main_area * 0.08:
            keep[piece] = True

    inverse = (~keep).astype(np.uint8)
    hcount, hlabels = cv2.connectedComponents(inverse, 4)
    hborders = set(int(v) for v in np.unique(np.concatenate([
        hlabels[0, :], hlabels[-1, :], hlabels[:, 0], hlabels[:, -1],
    ])) if int(v) != 0)
    for index in range(1, hcount):
        if index not in hborders:
            keep[hlabels == index] = True
    keep = cv2.morphologyEx(keep.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8)) > 0

    ys_fg = np.where(keep)[0]
    if len(ys_fg):
        y_floor = int(ys_fg.min() + 0.72 * (int(ys_fg.max()) - int(ys_fg.min())))
        neutral_floor = (luminance > 206) & (saturation < 18) & (distance < 78)
        keep[y_floor:, :] &= ~neutral_floor[y_floor:, :]

    dist_in = cv2.distanceTransform(keep.astype(np.uint8), cv2.DIST_L2, 3)
    alpha = np.clip(dist_in / 1.15, 0.0, 1.0)
    color_alpha = np.clip((distance - 10.0) / 24.0, 0.0, 1.0)
    rim = dist_in < 1.6
    alpha[rim] = np.minimum(alpha[rim], color_alpha[rim])
    coverage = alpha[..., None]
    unmixed = np.clip((sample - background * (1.0 - coverage)) / np.maximum(coverage, 1e-3), 0, 255)
    mixed = sample.copy()
    blend = (alpha > 0.02) & (alpha < 0.98)
    mixed[blend] = unmixed[blend]
    rgba = np.zeros((height, width, 4), np.uint8)
    rgba[..., :3] = np.clip(np.round(mixed), 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(np.round(alpha * 255), 0, 255).astype(np.uint8)
    rgba[rgba[..., 3] == 0, :3] = 0
    return rgba


def _opaque_bounds(alpha: np.ndarray, thresh: int = 24) -> tuple[int, int, int, int] | None:
    ys, xs = np.where(alpha >= thresh)
    if len(ys) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def body_span(alpha: np.ndarray) -> tuple[int, int]:
    """Helmet crown to boot sole, ignoring a thin blade above the head or a gun below the boots."""
    opaque = alpha >= 28
    widths = opaque.sum(axis=1)
    present = np.where(widths > 0)[0]
    if len(present) == 0:
        raise RuntimeError("empty cutout")
    core = widths[widths >= np.percentile(widths[widths > 0], 55)]
    body_w = float(np.median(core)) if len(core) else float(np.median(widths[widths > 0]))
    head_need = max(16, int(round(body_w * 0.34)))
    sole_need = max(12, int(round(body_w * 0.22)))
    head_rows = np.where(widths >= head_need)[0]
    sole_rows = np.where(widths >= sole_need)[0]
    head = int(head_rows.min()) if len(head_rows) else int(present.min())
    sole = int(sole_rows.max()) if len(sole_rows) else int(present.max())
    if sole <= head + 20:
        head, sole = int(present.min()), int(present.max())
    return head, sole


def _premul_resize(rgba: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    alpha = rgba[..., 3:4].astype(np.float32) / 255.0
    premultiplied = np.concatenate(
        [rgba[..., :3].astype(np.float32) * alpha, rgba[..., 3:4].astype(np.float32)],
        axis=-1,
    )
    resized = cv2.resize(premultiplied, size, interpolation=cv2.INTER_AREA if size[0] < rgba.shape[1] else cv2.INTER_CUBIC)
    coverage = resized[..., 3:4] / 255.0
    rgb = np.clip(np.round(resized[..., :3] / np.maximum(coverage, 1e-4)), 0, 255).astype(np.uint8)
    out = np.zeros((size[1], size[0], 4), np.uint8)
    out[..., :3] = rgb
    out[..., 3] = np.clip(np.round(resized[..., 3]), 0, 255).astype(np.uint8)
    out[out[..., 3] < 4] = 0
    out[out[..., 3] == 0, :3] = 0
    return out


def scale_body(rgba: np.ndarray, target: int = TARGET_BODY) -> tuple[np.ndarray, int]:
    """Scale so helmet-to-sole is ``target`` px. Returns the sprite and the sole row."""
    current = rgba
    sole_row = current.shape[0] - 1
    for _ in range(4):
        alpha = current[..., 3]
        head, sole = body_span(alpha)
        span = max(1, sole - head + 1)
        scale = target / span
        new_w = max(1, int(round(current.shape[1] * scale)))
        new_h = max(1, int(round(current.shape[0] * scale)))
        current = _premul_resize(current, (new_w, new_h))
        head, sole_row = body_span(current[..., 3])
        if abs((sole_row - head + 1) - target) <= 1:
            break
    return current, sole_row


def _clusters(xs: np.ndarray, gap: int = 14) -> list[np.ndarray]:
    if len(xs) == 0:
        return []
    ordered = np.sort(xs.astype(np.int32))
    groups: list[list[int]] = [[int(ordered[0])]]
    for value in ordered[1:]:
        if int(value) - groups[-1][-1] > gap:
            groups.append([int(value)])
        else:
            groups[-1].append(int(value))
    return [np.asarray(group, dtype=np.int32) for group in groups]


def foot_point(alpha: np.ndarray, support: str, sole_hint: int) -> tuple[int, int]:
    opaque = alpha >= 32
    y_sole = int(min(max(sole_hint, 0), alpha.shape[0] - 1))
    band = opaque[max(0, y_sole - 3): y_sole + 1]
    row_xs = np.where(band.any(axis=0))[0]
    groups = _clusters(row_xs, gap=16)
    if not groups:
        ys, xs = np.where(opaque)
        if len(xs) == 0:
            raise RuntimeError("no foot")
        return int(np.median(xs)), int(ys.max())
    if support == "front":
        chosen = max(groups, key=lambda group: int(group.max()))
    elif support == "back":
        chosen = min(groups, key=lambda group: int(group.min()))
    else:
        chosen = np.concatenate(groups) if False else row_xs
        return int(np.median(chosen)), y_sole
    return int(np.median(chosen)), y_sole


def halo_stats(rgba: np.ndarray) -> dict:
    alpha = rgba[..., 3]
    rgb = rgba[..., :3].astype(np.float32)
    transparent = (alpha < 12).astype(np.uint8)
    near = cv2.dilate(transparent, np.ones((3, 3), np.uint8)) > 0
    edge = (alpha >= 16) & near
    count = int(edge.sum())
    if count == 0:
        return {"edge_px": 0, "white_edge": 0.0, "green_edge": 0.0}
    luminance = rgb.mean(axis=-1)
    saturation = rgb.max(axis=-1) - rgb.min(axis=-1)
    white = edge & (luminance > 228) & (saturation < 18)
    green = edge & (rgb[..., 1] > rgb[..., 0] + 16) & (rgb[..., 1] > rgb[..., 2] + 16)
    return {
        "edge_px": count,
        "white_edge": round(float(white.sum()) / count, 4),
        "green_edge": round(float(green.sum()) / count, 4),
    }


def _blit(canvas: np.ndarray, sprite: np.ndarray, x: int, y: int) -> None:
    sh, sw = sprite.shape[:2]
    ch, cw = canvas.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(cw, x + sw), min(ch, y + sh)
    if x1 <= x0 or y1 <= y0:
        raise RuntimeError("sprite missed the canvas")
    canvas[y0:y1, x0:x1] = sprite[y0 - y:y0 - y + (y1 - y0), x0 - x:x0 - x + (x1 - x0)]


def build_actor(which: str) -> dict:
    poses = MING_POSES if which == "ming" else QING_POSES
    char_id = "ming_soldier" if which == "ming" else "qing_bannerman"
    FRAMES.mkdir(parents=True, exist_ok=True)
    scaled = []
    for name, _seed, support in poses:
        src = RAW / f"{name}.png"
        if not src.is_file():
            raise SystemExit(f"missing pose {src}")
        rgb = np.asarray(Image.open(src).convert("RGB"))
        print(f"[matte] {name} {rgb.shape[1]}x{rgb.shape[0]}", flush=True)
        cut = matte_rgba(rgb)
        Image.fromarray(cut, "RGBA").save(RAW / f"cut_{name}.png")
        sprite, sole = scale_body(cut, TARGET_BODY)
        head, sole = body_span(sprite[..., 3])
        fx, fy = foot_point(sprite[..., 3], support, sole)
        scaled.append({
            "name": name,
            "sprite": sprite,
            "fx": fx,
            "fy": fy,
            "head": head,
            "body": sole - head + 1,
            "support": support,
        })
        print(f"[scale] {name} body={sole - head + 1}px foot=({fx},{fy}) sprite={sprite.shape[1]}x{sprite.shape[0]}", flush=True)

    margin_x = 12
    top_pad = 8
    bottom_pad = 10
    foot_x = margin_x + max(item["fx"] for item in scaled)
    above = max(item["fy"] - int(np.where(item["sprite"][..., 3] >= 24)[0].min()) for item in scaled)
    foot_y = top_pad + above
    canvas_w = max(foot_x + (item["sprite"].shape[1] - item["fx"]) + margin_x for item in scaled)
    canvas_h = foot_y + bottom_pad + 1
    print(f"[canvas] {which} {canvas_w}x{canvas_h} foot_y={foot_y}", flush=True)

    frames = []
    for item in scaled:
        canvas = np.zeros((canvas_h, canvas_w, 4), np.uint8)
        _blit(canvas, item["sprite"], foot_x - item["fx"], foot_y - item["fy"])
        fx, fy = foot_point(canvas[..., 3], item["support"], foot_y)
        shift_x, shift_y = foot_x - fx, foot_y - fy
        if shift_x or shift_y:
            moved = np.zeros_like(canvas)
            _blit(moved, canvas, shift_x, shift_y)
            canvas = moved
            fx, fy = foot_point(canvas[..., 3], item["support"], foot_y)
        out = FRAMES / f"{item['name']}.png"
        Image.fromarray(canvas, "RGBA").save(out)
        head, sole = body_span(canvas[..., 3])
        entry = {
            "name": item["name"],
            "file": f"frames/{item['name']}.png",
            "foot": [int(fx), int(fy)],
            "body_px": int(sole - head + 1),
            "head_top": int(head),
            "support": item["support"],
            "halo": halo_stats(canvas),
        }
        frames.append(entry)
        print(
            f"[frame-out] {item['name']} body={entry['body_px']} foot={entry['foot']} "
            f"white={entry['halo']['white_edge']} green={entry['halo']['green_edge']}",
            flush=True,
        )

    def pack(name: str) -> dict:
        found = next(item for item in frames if item["name"] == name)
        return {"file": found["file"], "foot": found["foot"]}

    if which == "ming":
        actions = {
            "idle": {"fps": 2, "loop": True, "frames": [pack("ming_00_guard")]},
            "alert_idle": {"fps": 4, "loop": True, "frames": [pack("ming_00_guard")]},
            "draw_weapon": {"fps": 8, "loop": False, "frames": [pack("ming_00_guard"), pack("ming_01_raise")]},
            "slash": {
                "fps": 8,
                "loop": False,
                "contact_frame": 2,
                "frames": [pack(name) for name, _seed, _support in MING_POSES],
            },
            "parry": {
                "fps": 8,
                "loop": False,
                "contact_frame": 2,
                "frames": [pack(name) for name, _seed, _support in MING_POSES],
            },
        }
        dirs = {"side": pack("ming_00_guard"), "front": pack("ming_00_guard")}
        json_name = "ming_actor_frames.json"
        alias = "ming_soldier_frames.json"
    else:
        actions = {
            "idle": {"fps": 2, "loop": True, "frames": [pack("qing_00_aim")]},
            "aim": {"fps": 4, "loop": False, "frames": [pack("qing_00_aim")]},
            "aim_rifle": {"fps": 4, "loop": False, "frames": [pack("qing_00_aim")]},
            "hit": {"fps": 8, "loop": False, "frames": [pack("qing_01_brace"), pack("qing_02_lowered")]},
            "stagger": {"fps": 8, "loop": False, "frames": [pack("qing_01_brace"), pack("qing_02_lowered")]},
            "react": {
                "fps": 8,
                "loop": False,
                "frames": [pack(name) for name, _seed, _support in QING_POSES],
            },
        }
        dirs = {"side": pack("qing_00_aim"), "front": pack("qing_00_aim")}
        json_name = "qing_actor_frames.json"
        alias = "qing_bannerman_frames.json"

    contract = {
        "char_id": char_id,
        "target_height_px": int(canvas_h),
        "body_height_px": TARGET_BODY,
        "px_per_m": PX_PER_M,
        "canvas": [int(canvas_w), int(canvas_h)],
        "actions": actions,
        "dirs": dirs,
        "frames": frames,
    }
    text = json.dumps(contract, ensure_ascii=False, indent=2) + "\n"
    (OUT / json_name).write_text(text, encoding="utf-8")
    (OUT / alias).write_text(text, encoding="utf-8")
    print(f"[json] {json_name} target_height_px={canvas_h} body={TARGET_BODY}", flush=True)
    return contract


def _fit(image: Image.Image, height: int) -> Image.Image:
    scale = height / max(image.height, 1)
    width = max(1, int(round(image.width * scale)))
    return image.resize((width, height), Image.Resampling.LANCZOS)


def _checker(size: tuple[int, int], cell: int = 12) -> Image.Image:
    board = Image.new("RGB", size, (214, 214, 214))
    draw = ImageDraw.Draw(board)
    for y in range(0, size[1], cell):
        for x in range(0, size[0], cell):
            if ((x // cell) + (y // cell)) % 2 == 0:
                draw.rectangle((x, y, x + cell, y + cell), fill=(176, 176, 176))
    return board


def _paste_rgba(base: Image.Image, sprite: Image.Image, xy: tuple[int, int]) -> None:
    base.paste(sprite, xy, sprite)


def build_contact(ming: dict, qing: dict) -> Path:
    font = _font(22)
    thumb_h = 420
    rows = []
    for title, contract in (("南明士兵", ming), ("红甲对手", qing)):
        thumbs = []
        for frame in contract["frames"]:
            sprite = Image.open(FRAMES / Path(frame["file"]).name).convert("RGBA")
            fitted = _fit(sprite, thumb_h)
            plate = _checker(fitted.size)
            plate.paste(fitted, (0, 0), fitted)
            thumbs.append((frame["name"], plate, frame["body_px"]))
        rows.append((title, thumbs))
    gap = 10
    label_h = 36
    width = gap + max(sum(item[1].width + gap for item in thumbs) for _title, thumbs in rows)
    height = gap + sum(label_h + thumb_h + gap for _title, _thumbs in rows)
    sheet = Image.new("RGB", (width, height), (16, 16, 16))
    draw = ImageDraw.Draw(sheet)
    y = gap
    for title, thumbs in rows:
        draw.text((gap, y), title, fill=(235, 235, 235), font=font)
        y += label_h
        x = gap
        for name, plate, body in thumbs:
            sheet.paste(plate, (x, y))
            draw.text((x + 4, y + 4), f"{name}  {body}px", fill=(255, 220, 120), font=font)
            x += plate.width + gap
        y += thumb_h + gap
    dest = OUT / "ming_contact_sheet.png"
    sheet.save(dest, format="PNG")
    print(f"[sheet] {dest} {sheet.size}", flush=True)
    return dest


def _place_on_wall(wall: Image.Image, sprite_path: Path, foot_canvas: tuple[int, int]) -> Image.Image:
    scene = wall.convert("RGBA")
    sprite = Image.open(sprite_path).convert("RGBA")
    data = None
    # foot is inside the sprite; caller passes the sprite path's contract foot via the image json sibling? 
    return scene


def _foot_of(contract: dict, name: str) -> list[int]:
    for frame in contract["frames"]:
        if frame["name"] == name:
            return frame["foot"]
    raise KeyError(name)


def composite_actors(wall: Image.Image, ming: dict, qing: dict, ming_name: str, qing_name: str,
                     ming_x: int, qing_x: int) -> Image.Image:
    scene = wall.convert("RGBA")
    for contract, name, world_x in ((ming, ming_name, ming_x), (qing, qing_name, qing_x)):
        if not name:
            continue
        foot = _foot_of(contract, name)
        sprite = Image.open(FRAMES / f"{name}.png").convert("RGBA")
        _paste_rgba(scene, sprite, (world_x - foot[0], FOOT_Y - foot[1]))
    return scene


def build_storyboards(ming: dict, qing: dict) -> None:
    wall_path = OUT / "ming_wall_bg_1920x1280.png"
    wall = Image.open(wall_path).convert("RGB")
    grip = Image.open(OUT / "ming_saber_grip_hi.png").convert("RGB")
    if grip.size != (1280, 720):
        grip = grip.resize((1280, 720), Image.Resampling.LANCZOS)

    panels = [
        ("对峙", composite_actors(wall, ming, qing, "ming_00_guard", "qing_00_aim", 430, 1280)),
        ("抬刀交锋", composite_actors(wall, ming, qing, "ming_02_clash", "qing_01_brace", 700, 1040)),
        ("腕部特写", None),
        ("红甲垂枪", composite_actors(wall, ming, qing, "ming_03_recover", "qing_02_lowered", 400, 1320)),
    ]
    font = _font(36)
    tiles = []
    for title, scene in panels:
        if scene is None:
            tile = grip.copy()
        else:
            tile = scene.crop(VIEW).convert("RGB")
        draw = ImageDraw.Draw(tile)
        draw.rectangle((0, 0, 280, 52), fill=(0, 0, 0))
        draw.text((12, 8), title, fill=(255, 236, 200), font=font)
        tiles.append(tile)
    strip = Image.new("RGB", (1280 * 2, 720 * 2), (0, 0, 0))
    strip.paste(tiles[0], (0, 0))
    strip.paste(tiles[1], (1280, 0))
    strip.paste(tiles[2], (0, 720))
    strip.paste(tiles[3], (1280, 720))
    strip_path = OUT / "ming_nofx_storystrip.png"
    strip.save(strip_path, format="PNG")
    print(f"[strip] {strip_path} {strip.size}", flush=True)

    raise_sprite = Image.open(FRAMES / "ming_01_raise.png").convert("RGBA")
    low_sprite = Image.open(FRAMES / "qing_02_lowered.png").convert("RGBA")
    left = _fit(raise_sprite, 720)
    right = _fit(low_sprite, 720)
    board_w = left.width + 1280 + right.width + 24
    board = _checker((board_w, 760))
    draw = ImageDraw.Draw(board)
    draw.rectangle((0, 0, board_w, 36), fill=(20, 20, 20))
    small = _font(22)
    x = 8
    board.paste(left, (x, 40), left)
    draw.text((x, 6), "全身抬右手", fill=(255, 230, 180), font=small)
    x += left.width + 8
    board.paste(grip, (x, 40))
    draw.text((x, 6), "腕部特写 1280x720", fill=(255, 230, 180), font=small)
    x += 1280 + 8
    board.paste(right, (x, 40), right)
    draw.text((x, 6), "红甲垂枪", fill=(255, 230, 180), font=small)
    compare = OUT / "ming_full_vs_wrist.png"
    board.convert("RGB").save(compare, format="PNG")
    print(f"[compare] {compare} {board.size}", flush=True)


def _source_rows() -> list[dict]:
    rows = []
    names = [
        "ming_master.png",
        "qing_master.png",
        *[f"{name}.png" for name, _seed, _support in MING_POSES],
        *[f"{name}.png" for name, _seed, _support in QING_POSES],
    ]
    for name in names:
        path = RAW / name
        side = _read_json(_sidecar(path))
        if not path.is_file() and not side:
            continue
        rows.append({"file": f"raw/{name}", **_side_fields(side)})
    grip = OUT / "ming_saber_grip_hi.png"
    side = _read_json(_sidecar(grip))
    if grip.is_file() or side:
        rows.append({"file": "ming_saber_grip_hi.png", **_side_fields(side)})
    wall = RAW / f"kolors_wall_{WALL_SEED}.png"
    for path in sorted(RAW.glob("kolors_*.png")):
        side = read_sidecar(path)
        rows.append({"file": f"raw/{path.name}", **_side_fields(side)})
    return rows


def _side_fields(side: dict) -> dict:
    return {
        "provider": side.get("provider", ""),
        "model": side.get("model", ""),
        "seed": side.get("seed", ""),
        "size": side.get("size", ""),
        "cost_usd": side.get("estimated_cost_usd", side.get("cost_usd", 0)),
        "cached": side.get("cached", ""),
        "input_hash": side.get("input_hash", ""),
    }


def write_report(visual: str) -> None:
    sources = _source_rows()
    spent = round(sum(float(row["cost_usd"] or 0) for row in sources), 6)
    ledger = round(task_spent(), 6)
    lines = [
        "# 南明交锋写实重建",
        "",
        "城墙来自 SiliconFlow Kolors。两名演员与腕部特写来自 fal.ai FLUX.2 Klein。",
        "本地只做白底抠图、盔顶到鞋底 300px 对齐、以及把人物贴到城墙预览上。没有用色块或几何图形画人。",
        "",
        "## 花费",
        "",
        f"- 本目录 sidecar 合计：${spent:.4f}",
        f"- 本任务账本 `{TAG}*`：${ledger:.4f}",
        f"- 上限：$0.45（Kolors 为 $0）",
        "",
        "## 来源",
        "",
        "| 文件 | provider | model | seed | size | cost_usd | cached |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in sources:
        size = row["size"]
        size_text = "x".join(str(v) for v in size) if isinstance(size, list) else str(size)
        lines.append(
            f"| `{row['file']}` | {row['provider']} | {row['model']} | {row['seed']} | {size_text} | {row['cost_usd']} | {row['cached']} |"
        )
    lines += [
        "",
        "## 播放",
        "",
        f"- 盔顶到鞋底：{TARGET_BODY} px = 1.75 m（{PX_PER_M} px/m）。",
        "- `target_height_px` 写成每张透明帧的实际高度，使播放器按 1:1 贴上，不会把伸出的刀枪连人一起缩小。",
        "- 动作名对齐现有交锋：明兵 `slash` / `parry` 为警戒、抬刀、接触、收势；红甲 `aim` 平端，`hit` / `stagger` 为受震后垂枪。",
        "",
        "## 目视",
        "",
        visual.strip(),
        "",
    ]
    path = OUT / "ming_report.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    print(f"[report] {path}", flush=True)


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Photoreal Ming clash assets")
    parser.add_argument(
        "--phase",
        choices=(
            "wall", "ground", "assemble", "stage", "ming-master", "qing-master",
            "ming-poses", "qing-poses", "grip", "cutout", "sheets", "report",
        ),
        required=True,
    )
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--wall-band", default="280,860")
    parser.add_argument("--ground-band", default="760,980")
    parser.add_argument("--ground", default="")
    parser.add_argument("--visual", default="待看图后填写。")
    args = parser.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    try:
        if args.phase == "wall":
            generate_wall(args.seed or WALL_SEED)
        elif args.phase == "ground":
            generate_ground(args.seed or GROUND_SEED)
        elif args.phase == "stage":
            assemble_flat(RAW / "kolors_wall_881203.png", RAW / "kolors_ground_881212.png")
        elif args.phase == "assemble":
            wall = RAW / f"kolors_wall_{args.seed or WALL_SEED}.png"
            ground = Path(args.ground) if args.ground else RAW / f"kolors_ground_{GROUND_SEED}.png"
            wy = tuple(int(part) for part in args.wall_band.split(","))
            gy = tuple(int(part) for part in args.ground_band.split(","))
            assemble_wall(wall, ground if ground.is_file() else None, wall_band=wy, ground_band=gy)  # type: ignore[arg-type]
        elif args.phase == "ming-master":
            generate_master("ming", args.seed or MING_SEED, args.force)
        elif args.phase == "qing-master":
            generate_master("qing", args.seed or QING_SEED, args.force)
        elif args.phase == "ming-poses":
            generate_poses("ming", args.force)
        elif args.phase == "qing-poses":
            generate_poses("qing", args.force)
        elif args.phase == "grip":
            generate_grip(args.seed or GRIP_SEED, args.force)
        elif args.phase == "cutout":
            build_actor("ming")
            build_actor("qing")
        elif args.phase == "sheets":
            ming = json.loads((OUT / "ming_actor_frames.json").read_text(encoding="utf-8"))
            qing = json.loads((OUT / "qing_actor_frames.json").read_text(encoding="utf-8"))
            build_contact(ming, qing)
            build_storyboards(ming, qing)
        elif args.phase == "report":
            write_report(args.visual)
    except (FalClientError, SystemExit) as exc:
        print(f"[stop] {exc}", flush=True)
        raise
    print(f"[spent] ${task_spent():.4f}", flush=True)


if __name__ == "__main__":
    main()
