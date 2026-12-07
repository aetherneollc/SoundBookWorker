#!/usr/bin/env python3
"""Phase 2C photoreal chase assets.

Kolors (free) paints one dusk desert highway. FLUX.2 Klein paints the pursuing
motorcycle from the front — the view a driver actually gets in a rear-view
mirror — and Klein Edit turns that same bike to a rear three-quarter for the
exterior. Klein Edit also turns the approved Phase 1 olive Defender into a
rear three-quarter. No flat color-block vehicles.

Mirror physics: a bike catching up from behind is seen head-on (warm headlights,
white helmet). Red taillights belong only on the exterior rear three-quarter.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

PIPELINE = Path(__file__).resolve().parent
ROOT = PIPELINE.parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from providers.fal_client import (  # noqa: E402
    BudgetExceededError,
    FalClientError,
    klein_edit,
    klein_t2i,
    read_ledger,
    redact,
)
from providers.siliconflow_client import SiliconFlowError, kolors  # noqa: E402

OUT = ROOT / "output" / "stage7" / "realism_pass" / "phase2" / "chase"
RAW = OUT / "raw"
SUV_REF = ROOT / "output" / "stage7" / "realism_pass" / "casting" / "suv" / "suv_hi_closed.png"

PLATE_FWD = OUT / "highway_forward_1280x720.png"
PLATE_REAR = OUT / "highway_rear_mirror_640x240.png"
MOTO_FRONT_CUT = OUT / "moto_front_mirror_cutout.png"
MOTO_REAR_CUT = OUT / "moto_rear3q_cutout.png"
SUV_CUT = OUT / "suv_rear3q_cutout.png"
SHEET = OUT / "chase_assets_sheet.png"
EXTERIOR = OUT / "chase_exterior_check.png"
MIRROR = OUT / "chase_mirror_check.png"
META = OUT / "chase_assets_meta.json"
REPORT = OUT / "chase_report.md"
COMPOSE_QC = RAW / "compose_qc.json"

TAG = "chase-p2c"
TASK_BUDGET = Decimal("0.30")
FWD_SIZE = (1280, 720)
REAR_SIZE = (640, 240)

FORWARD_CANDIDATES = (73035, 73037)
FORWARD_SEED = 73035
REAR_SEED = 73043
MOTO_FRONT_SEED = 73031
MOTO_REAR_SEED = 73041
SUV_SEED = 73051

# Vertical focus of the 16:9 / 8:3 crop inside the square Kolors plate (0 top, 1 bottom).
FORWARD_FOCUS = 0.50
REAR_FOCUS = 0.56

# Exterior placement on the 1280x720 forward plate. Tuned after the plate is inspected.
# ground x,y is the tire contact; h is the opaque sprite height in pixels.
LAYOUT = {
    "horizon_y": 560,
    # Foreground asphalt is the only band wide enough for both vehicles.
    # Trial A put the tires on that band: SUV left lane, motorcycle right and slightly closer.
    "suv": {"x": 630, "y": 708, "h": 175},
    "moto": {"x": 860, "y": 718, "h": 145},
}
# Bike ground point as a fraction of the 640x240 mirror plate, plus opaque height in px.
MIRROR_LAYOUT = {
    "far": {"x": 0.50, "y": 0.72, "h": 58},
    "near": {"x": 0.56, "y": 0.90, "h": 112},
}
GRADE_EXTERIOR = True

FORWARD_PROMPT = (
    "电影级写实远景，不要特写，不要让建筑物贴满画面。黄昏末日荒漠，平视镜头看一条笔直的双向柏油公路。"
    "中景有一座完整入画的锈蚀钢结构公路龙门架，它只占画面宽度的大约一半，左右两边仍能看到天空和沙漠。"
    "锈橙色钢桁架横梁在画面上半部，但不贴着顶边，横梁上方留出大片暮色天空。横梁上没有文字、没有招牌、没有灯箱。"
    "两根带铆钉的锈蚀钢立柱立在左右路肩，柱脚落在路面旁，柱脚下面还有一大块近景沥青，路面延伸到画面底边。"
    "近景左右是清晰的生锈波形护栏，从画面底角伸向立柱。"
    "深灰沥青和磨损的白色车道线通向龙门架正下方的消失点，路上没有车没有人。"
    "远处地平线是层叠的荒漠平顶山，细节变淡。天空是琥珀、铁锈橙和灰紫层云。"
)
REAR_PROMPT = (
    "电影级写实摄影，同一条黄昏末日荒漠公路的后视方向，不要特写，不要空地平线。"
    "双向深灰柏油公路从近处宽阔路面收向画面正中消失点，近处有磨损的白色车道线。"
    "左右是生锈的波形钢护栏，从画面底角向远处延伸。"
    "地平线上必须有清楚的层叠荒漠平顶山：正中一座宽大的平顶山，左侧还有一座平顶山，右侧一座更小，山体随距离变淡。"
    "天空是琥珀、铁锈橙和灰紫暮色层云。"
    "后视方向没有龙门架。路面空无一车无人，没有文字没有水印。"
)
NEGATIVE = (
    "汽车,车辆,卡车,摩托车,自行车,人,行人,人脸,文字,字母,汉字,数字,招牌,水印,车牌,logo,"
    "卡通,动漫,插画,像素,俯视,鱼眼,室内,"
    "car, vehicle, truck, motorcycle, person, human, text, letters, watermark, cartoon, anime, fisheye"
)

MOTO_FRONT_PROMPT = (
    "Photoreal close front view of one matte black and dark blue-gray adventure motorcycle "
    "speeding straight at the camera. Bright warm yellow-white headlights are switched on and face the camera. "
    "The front tire, front forks, front fender, handlebars and both handlebar mirrors are clear. "
    "An adult rider straddles the seat in a forward crouch, both gloved hands gripping the bars, "
    "both boots planted on the footpegs. The rider wears a dark slate-blue wind jacket and a rounded "
    "matte white full-face helmet with a dark visor; the white helmet is unmistakable. "
    "This is the front of the bike: the tail is hidden and there is no red taillight. "
    "The motorcycle and rider fill most of the frame. "
    "Pure flat chroma-key green #00FF00 background, no road, no ground, no shadow, no text, no logo."
)
MOTO_REAR_PROMPT = (
    "Move the camera to a rear three-quarter view of this exact motorcycle and this exact rider. "
    "The bike drives away toward the left of the frame, so the rear and the right side are visible "
    "and the front wheel points up-left. Keep the same matte black and dark blue-gray adventure bike, "
    "the same adult rider in a dark slate-blue wind jacket, and the same rounded matte white full-face "
    "helmet with a dark visor. The rider still straddles the seat, both hands on the handlebars, "
    "both boots on the footpegs, torso leaned forward. Show both rubber tires, a real frame, and a "
    "glowing red taillight, which is the light you see from behind. Do not feature the headlight. "
    "Pure flat chroma-key green #00FF00 background, no road, no ground, no shadow, no text, no logo."
)
SUV_PROMPT = (
    "Move the camera to a rear three-quarter view of this exact vehicle. "
    "Stand behind the SUV's left-rear corner so the rear and the left side are both visible, "
    "and the nose points to the right as the SUV drives away. "
    "Keep the identical matte olive-drab military green body, black roof, black steel wheels, "
    "chunky all-terrain tires, boxy four-door Defender shape, dark windows and black door handles "
    "from the reference. Show the rear door with a mounted spare tire and two glowing red taillights. "
    "Do not turn it into a pickup, van, sedan or a different color. "
    "The whole SUV sits fully inside the frame on a pure flat white background. "
    "No road, no ground, no shadow, no people, no text, no logo, no second vehicle."
)

RUN = {
    "forward_seed": FORWARD_SEED,
    "rear_seed": REAR_SEED,
    "moto_seed": MOTO_FRONT_SEED,
    "moto_rear_seed": MOTO_REAR_SEED,
    "suv_seed": SUV_SEED,
    "force": False,
    "forward_candidates": list(FORWARD_CANDIDATES),
}

VISUAL_START = "<!-- VISUAL_START -->"
VISUAL_END = "<!-- VISUAL_END -->"


def _utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def _font(size: int) -> ImageFont.ImageFont:
    for path in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\segoeui.ttf"):
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def sidecar_path(path: Path) -> Path:
    return path.with_suffix(path.suffix + ".json")


def read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _entry_cost(entry: dict) -> Decimal:
    if entry.get("status") not in (None, "", "COMPLETED"):
        return Decimal("0")
    return Decimal(str(entry.get("estimated_cost_usd") or "0"))


def ledger_entries() -> list[dict]:
    try:
        entries = read_ledger().get("entries", [])
    except Exception as exc:
        print(f"ledger unreadable: {type(exc).__name__}")
        return []
    return [entry for entry in entries if isinstance(entry, dict)]


def task_entries() -> list[dict]:
    return [entry for entry in ledger_entries() if str(entry.get("tag", "")).startswith(TAG)]


def task_spent() -> Decimal:
    return sum((_entry_cost(entry) for entry in task_entries()), Decimal("0"))


def arm_budget() -> Decimal:
    """Cap this process so chase-tagged fal spend cannot pass $0.30."""
    entries = ledger_entries()
    spent = sum((_entry_cost(entry) for entry in entries), Decimal("0"))
    mine = sum(
        (_entry_cost(entry) for entry in entries if str(entry.get("tag", "")).startswith(TAG)),
        Decimal("0"),
    )
    room = TASK_BUDGET - mine
    if room <= Decimal("0.002"):
        raise RuntimeError(f"chase fal budget exhausted (${mine})")
    os.environ["PIXEL_FAL_BUDGET_USD"] = format(spent + room, "f")
    print(f"budget arm all=${spent:.4f} chase=${mine:.4f} room=${room:.4f}")
    return room


def call_paid(fn):
    last: BudgetExceededError | None = None
    for _attempt in range(2):
        arm_budget()
        try:
            return fn()
        except BudgetExceededError as exc:
            last = exc
            print(redact(str(exc))[:300])
            if task_spent() >= TASK_BUDGET - Decimal("0.005"):
                raise
    if last:
        raise last
    raise RuntimeError("paid call failed")


def same_request(dest: Path, prompt: str, seed: int) -> bool:
    if not dest.is_file() or RUN["force"]:
        return False
    side = read_json(sidecar_path(dest))
    try:
        side_seed = int(side.get("seed"))
    except (TypeError, ValueError):
        return False
    return side.get("prompt") == prompt and side_seed == int(seed)


def sidecar_cost(path: Path) -> float:
    return float(read_json(sidecar_path(path)).get("estimated_cost_usd") or read_json(sidecar_path(path)).get("cost_usd") or 0.0)


def generate_kolors(prompt: str, seed: int, dest: Path) -> Path | None:
    if same_request(dest, prompt, seed):
        print(f"cached kolors {dest.name}")
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"kolors seed={seed} -> {dest.name}")
    try:
        kolors(prompt, negative=NEGATIVE, size=(1024, 1024), seed=seed, steps=30, guidance=8.5, out=dest)
    except SiliconFlowError as exc:
        print(f"kolors failed seed={seed}: {exc}")
        return None
    return dest


def focus_crop(image: Image.Image, target: tuple[int, int], focus: float) -> tuple[Image.Image, list[int]]:
    tw, th = target
    aspect = tw / th
    width, height = image.size
    crop_w = width
    crop_h = int(round(crop_w / aspect))
    if crop_h > height:
        crop_h = height
        crop_w = int(round(crop_h * aspect))
    left = max(0, (width - crop_w) // 2)
    top = int(round(float(focus) * height - crop_h / 2))
    top = max(0, min(height - crop_h, top))
    box = [left, top, left + crop_w, top + crop_h]
    cropped = image.crop(tuple(box)).resize(target, Image.Resampling.LANCZOS)
    return cropped.convert("RGB"), box


def _write_plate_sidecar(dest: Path, raw: Path, box: list[int], target: tuple[int, int], focus: float) -> None:
    side = read_json(sidecar_path(raw))
    write_json(sidecar_path(dest), {
        "provider": side.get("provider", "siliconflow"),
        "model": side.get("model"),
        "prompt": side.get("prompt"),
        "negative": side.get("negative", ""),
        "seed": side.get("seed"),
        "source": raw.name,
        "source_size": side.get("size"),
        "crop": box,
        "focus": focus,
        "size": list(target),
        "cost_usd": side.get("cost_usd", 0.0),
        "cached": side.get("cached"),
        "input_hash": side.get("input_hash"),
    })


def export_plates() -> None:
    forward_raw = RAW / f"highway_forward_{RUN['forward_seed']}.png"
    rear_raw = RAW / f"highway_rear_{RUN['rear_seed']}.png"
    if not forward_raw.is_file() or not rear_raw.is_file():
        raise SystemExit(f"missing kolors raw: {forward_raw.name} / {rear_raw.name}")
    with Image.open(forward_raw) as image:
        plate, box = focus_crop(image.convert("RGB"), FWD_SIZE, FORWARD_FOCUS)
    plate.save(PLATE_FWD)
    _write_plate_sidecar(PLATE_FWD, forward_raw, box, FWD_SIZE, FORWARD_FOCUS)
    with Image.open(rear_raw) as image:
        plate, box = focus_crop(image.convert("RGB"), REAR_SIZE, REAR_FOCUS)
    plate.save(PLATE_REAR)
    _write_plate_sidecar(PLATE_REAR, rear_raw, box, REAR_SIZE, REAR_FOCUS)
    print(f"plates {PLATE_FWD.name} {PLATE_REAR.name}")


def stage_bg() -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    seeds = list(RUN["forward_candidates"])
    if RUN["forward_seed"] not in seeds:
        seeds.append(RUN["forward_seed"])
    for seed in seeds:
        generate_kolors(FORWARD_PROMPT, seed, RAW / f"highway_forward_{seed}.png")
    generate_kolors(REAR_PROMPT, RUN["rear_seed"], RAW / f"highway_rear_{RUN['rear_seed']}.png")
    export_plates()


def build_suv_reference() -> Path:
    if not SUV_REF.is_file():
        raise SystemExit(f"missing Phase 1 SUV reference: {SUV_REF}")
    dest = RAW / "suv_ref_white.png"
    RAW.mkdir(parents=True, exist_ok=True)
    with Image.open(SUV_REF) as image:
        suv = image.convert("RGBA")
    scale = 1.35
    resized = _premul_image(suv, (int(round(suv.width * scale)), int(round(suv.height * scale))))
    canvas = Image.new("RGB", (1536, 864), (255, 255, 255))
    x = (canvas.width - resized.width) // 2
    y = (canvas.height - resized.height) // 2
    canvas.paste(resized, (x, y), resized)
    canvas.save(dest)
    return dest


def _as_edit_ref(path: Path) -> str:
    """Data-URL reference. fal's GCS upload currently returns HTTP 400 Invalid storage type."""
    buffer = io.BytesIO()
    with Image.open(path) as image:
        image.convert("RGB").save(buffer, format="JPEG", quality=92)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def stage_moto() -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    seed = RUN["moto_seed"]
    front = RAW / f"moto_front_{seed}.png"
    if not same_request(front, MOTO_FRONT_PROMPT, seed):
        print(f"klein_t2i moto front seed={seed} 1024x1024")
        call_paid(lambda: klein_t2i(
            MOTO_FRONT_PROMPT, size=(1024, 1024), seed=seed, out=front, tag=f"{TAG}-moto-front",
        ))
        print(f"  cost={sidecar_cost(front):.6f} chase=${task_spent():.4f}")
    else:
        print(f"cached {front.name}")
    rear_seed = RUN["moto_rear_seed"]
    rear = RAW / f"moto_rear3q_{rear_seed}_from_{front.stem}.png"
    if not same_request(rear, MOTO_REAR_PROMPT, rear_seed):
        print(f"klein_edit moto rear seed={rear_seed} 1152x768 ref={front.name}")
        reference = _as_edit_ref(front)
        call_paid(lambda: klein_edit(
            MOTO_REAR_PROMPT, [reference], size=(1152, 768), seed=rear_seed, out=rear, tag=f"{TAG}-moto-rear",
        ))
        print(f"  cost={sidecar_cost(rear):.6f} chase=${task_spent():.4f}")
    else:
        print(f"cached {rear.name}")


def stage_suv() -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    ref = build_suv_reference()
    seed = RUN["suv_seed"]
    dest = RAW / f"suv_rear3q_{seed}.png"
    if not same_request(dest, SUV_PROMPT, seed):
        print(f"klein_edit suv rear seed={seed} 1280x768 ref={SUV_REF.name}")
        reference = _as_edit_ref(ref)
        call_paid(lambda: klein_edit(
            SUV_PROMPT, [reference], size=(1280, 768), seed=seed, out=dest, tag=f"{TAG}-suv",
        ))
        print(f"  cost={sidecar_cost(dest):.6f} chase=${task_spent():.4f}")
    else:
        print(f"cached {dest.name}")


def _border_bg(sample: np.ndarray) -> np.ndarray:
    height, width = sample.shape[:2]
    margin = max(8, min(height, width) // 40)
    corners = np.concatenate([
        sample[:margin, :margin].reshape(-1, 3),
        sample[:margin, -margin:].reshape(-1, 3),
        sample[-margin:, :margin].reshape(-1, 3),
        sample[-margin:, -margin:].reshape(-1, 3),
    ], axis=0)
    return np.median(corners, axis=0)


def _flood_borders(loose: np.ndarray) -> np.ndarray:
    count, labels = cv2.connectedComponents(loose.astype(np.uint8), connectivity=4)
    if count <= 1:
        return np.zeros(loose.shape, dtype=bool)
    edges = np.unique(np.concatenate([
        labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1],
    ]))
    border_ids = [int(value) for value in edges.tolist() if int(value) != 0]
    if not border_ids:
        return np.zeros(loose.shape, dtype=bool)
    return np.isin(labels, border_ids)


def key_rgba(rgb: np.ndarray) -> np.ndarray:
    """Drop a flat green or white studio plate without filling the holes under a vehicle."""
    sample = rgb.astype(np.float32)
    background = _border_bg(sample)
    dist = np.linalg.norm(sample - background, axis=2)
    luma = sample.mean(axis=2)
    chroma = sample.max(axis=2) - sample.min(axis=2)
    red, green, blue = sample[..., 0], sample[..., 1], sample[..., 2]
    green_plate = bool(background[1] > background[0] + 18 and background[1] > background[2] + 18 and background[1] > 70)
    white_plate = bool(float(background.mean()) > 210 and float(background.max() - background.min()) < 28)
    if green_plate:
        strong = (green > red + 22) & (green > blue + 22) & (green > 95)
        loose = strong | (dist < 48)
        # Matte white helmet and pale lamps must survive a bright green screen.
        protect = (luma > 155) & (chroma < 42) & (green <= red + 14) & (green <= blue + 14)
        strong &= ~protect
        loose &= ~protect
    elif white_plate:
        strong = (dist < 16) | ((luma > 246) & (chroma < 12) & (dist < 28))
        loose = strong | (dist < 34) | ((luma > 234) & (chroma < 16) & (dist < 48))
    else:
        strong = dist < 18
        loose = dist < 40
    foreground = ~(strong | _flood_borders(loose))
    foreground = cv2.morphologyEx(foreground.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((2, 2), np.uint8)) > 0
    count, labels, stats, _ = cv2.connectedComponentsWithStats(foreground.astype(np.uint8), 8)
    keep = np.zeros(foreground.shape, dtype=bool)
    for index in range(1, count):
        area = int(stats[index, cv2.CC_STAT_AREA])
        if area < 280:
            continue
        mask = labels == index
        if float(dist[mask].mean()) < 36:
            continue
        keep[mask] = True
    if int(keep.sum()) < 400:
        raise RuntimeError("cutout collapsed")
    coverage = float(keep.mean())
    if coverage > 0.94 or coverage < 0.02:
        raise RuntimeError(f"cutout coverage {coverage:.3f} looks like a failed key")
    dist_in = cv2.distanceTransform(keep.astype(np.uint8), cv2.DIST_L2, 3)
    alpha = np.clip(dist_in / 1.25, 0.0, 1.0)
    alpha[~keep] = 0.0
    rim = keep & (dist_in < 2.0)
    color_alpha = np.clip((dist - 12.0) / 30.0, 0.0, 1.0)
    alpha[rim] = np.minimum(alpha[rim], color_alpha[rim])
    alpha[alpha < 0.04] = 0.0
    coverage_a = alpha[..., None]
    unmixed = (sample - background * (1.0 - coverage_a)) / np.maximum(coverage_a, 1e-3)
    color = sample.copy()
    edge = (alpha > 0.02) & (alpha < 0.92)
    color[edge] = np.clip(unmixed[edge], 0, 255)
    if green_plate:
        spill = (alpha > 0) & (color[..., 1] > color[..., 0] + 4) & (color[..., 1] > color[..., 2] + 4)
        color[spill, 1] = np.maximum(color[..., 0], color[..., 2])[spill]
    if white_plate:
        specks = (alpha > 0) & (luma > 250) & (chroma < 8)
        alpha[specks] = 0.0
    rgba = np.zeros((sample.shape[0], sample.shape[1], 4), np.uint8)
    rgba[..., :3] = np.clip(np.round(color), 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(np.round(alpha * 255), 0, 255).astype(np.uint8)
    rgba[rgba[..., 3] == 0, :3] = 0
    return rgba


def opaque_bbox(alpha: np.ndarray, thresh: int = 16) -> tuple[int, int, int, int] | None:
    ys, xs = np.where(alpha >= thresh)
    if len(ys) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def crop_alpha(rgba: np.ndarray, pad: int = 2) -> np.ndarray:
    box = opaque_bbox(rgba[..., 3], 8)
    if box is None:
        raise RuntimeError("empty alpha")
    x0, y0, x1, y1 = box
    height, width = rgba.shape[:2]
    x0 = max(0, x0 - pad)
    y0 = max(0, y0 - pad)
    x1 = min(width - 1, x1 + pad)
    y1 = min(height - 1, y1 + pad)
    return rgba[y0:y1 + 1, x0:x1 + 1]


def premul_resize(rgba: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    src_h, src_w = rgba.shape[:2]
    interp = cv2.INTER_AREA if size[0] < src_w or size[1] < src_h else cv2.INTER_CUBIC
    alpha = rgba[..., 3:4].astype(np.float32) / 255.0
    straight = rgba[..., :3].astype(np.float32)
    packed = np.concatenate([straight * alpha, rgba[..., 3:4].astype(np.float32)], axis=-1)
    resized = cv2.resize(packed, size, interpolation=interp)
    coverage = resized[..., 3:4] / 255.0
    rgb = np.clip(np.round(resized[..., :3] / np.maximum(coverage, 1e-4)), 0, 255).astype(np.uint8)
    out = np.zeros((size[1], size[0], 4), np.uint8)
    out[..., :3] = rgb
    out[..., 3] = np.clip(np.round(resized[..., 3]), 0, 255).astype(np.uint8)
    out[out[..., 3] < 4] = 0
    out[out[..., 3] == 0, :3] = 0
    return out


def _premul_image(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    return Image.fromarray(premul_resize(np.asarray(image.convert("RGBA")), size), "RGBA")


def _save_cutout(src: Path, dest: Path) -> None:
    with Image.open(src) as image:
        rgb = np.asarray(image.convert("RGB"))
    rgba = crop_alpha(key_rgba(rgb))
    dest.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgba, "RGBA").save(dest)
    stats = qc_cutout(dest)
    print(f"cutout {dest.name} {stats}")
    _warn_cutout(dest.name, stats)


def qc_cutout(path: Path) -> dict:
    arr = np.asarray(Image.open(path).convert("RGBA"))
    alpha = arr[..., 3]
    rgb = arr[..., :3].astype(np.int16)
    red, green, blue = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    luma = rgb.mean(axis=2)
    chroma = rgb.max(axis=2) - rgb.min(axis=2)
    opaque = alpha > 128
    warm = opaque & (red > 190) & (green > 140) & (red > blue + 25)
    tail = opaque & (red > 150) & (red > green + 40) & (red > blue + 40)
    helmet = opaque & (luma > 165) & (chroma < 38)
    olive = opaque & (green + 10 >= red) & (red + 15 >= green) & (green > blue + 12) & (red > 45) & (green < 200)
    edge = (alpha > 8) & (alpha < 250)
    fringe = edge & (green > red + 18) & (green > blue + 18)
    helmet_y = None
    ys = np.where(helmet)[0]
    if len(ys):
        helmet_y = round(float(ys.mean()) / max(1, arr.shape[0]), 3)
    return {
        "size": [int(arr.shape[1]), int(arr.shape[0])],
        "opaque_px": int(opaque.sum()),
        "opaque_frac": round(float(opaque.mean()), 4),
        "warm_px": int(warm.sum()),
        "red_px": int(tail.sum()),
        "helmet_px": int(helmet.sum()),
        "helmet_y": helmet_y,
        "olive_px": int(olive.sum()),
        "green_fringe_px": int(fringe.sum()),
    }


def _warn_cutout(name: str, stats: dict) -> None:
    if "moto_front" in name:
        if stats["warm_px"] < 40:
            print(f"WARNING {name}: warm headlight pixels are scarce")
        if stats["red_px"] > max(80, stats["warm_px"]):
            print(f"WARNING {name}: red pixels dominate — this may be the tail, not the front")
        if stats["helmet_px"] < 50:
            print(f"WARNING {name}: matte white helmet not found")
    elif "moto_rear" in name:
        if stats["red_px"] < 25:
            print(f"WARNING {name}: red taillight is weak")
        if stats["helmet_px"] < 40:
            print(f"WARNING {name}: white helmet not found")
    elif "suv" in name:
        if stats["olive_px"] < 800:
            print(f"WARNING {name}: olive body not detected")
        if stats["red_px"] < 20:
            print(f"WARNING {name}: red taillights are weak")
    if stats["green_fringe_px"] > 400:
        print(f"WARNING {name}: green fringe still on the edge")


def _chosen_raws() -> tuple[Path, Path, Path]:
    front = RAW / f"moto_front_{RUN['moto_seed']}.png"
    rear = RAW / f"moto_rear3q_{RUN['moto_rear_seed']}_from_{front.stem}.png"
    suv = RAW / f"suv_rear3q_{RUN['suv_seed']}.png"
    missing = [path.name for path in (front, rear, suv) if not path.is_file()]
    if missing:
        raise SystemExit(f"missing raw renders: {', '.join(missing)}")
    return front, rear, suv


def stage_cutout() -> None:
    front, rear, suv = _chosen_raws()
    _save_cutout(front, MOTO_FRONT_CUT)
    _save_cutout(rear, MOTO_REAR_CUT)
    _save_cutout(suv, SUV_CUT)
    # Klein returned the Defender nose-left. The chase plate needs it driving away
    # toward screen-right, so the rear three-quarter still shows the tail and spare.
    with Image.open(SUV_CUT) as image:
        image.transpose(Image.Transpose.FLIP_LEFT_RIGHT).save(SUV_CUT)
    print("flipped suv cutout so the nose points right")


def scale_to_height(sprite: Image.Image, height: int) -> Image.Image:
    arr = np.asarray(sprite.convert("RGBA"))
    box = opaque_bbox(arr[..., 3], 16)
    if box is None:
        raise RuntimeError("empty sprite")
    x0, y0, x1, y1 = box
    cropped = arr[y0:y1 + 1, x0:x1 + 1]
    scale = height / max(1, (y1 - y0 + 1))
    size = (max(1, int(round(cropped.shape[1] * scale))), max(1, int(round(cropped.shape[0] * scale))))
    return Image.fromarray(premul_resize(cropped, size), "RGBA")


def fit_sprite(sprite: Image.Image, max_w: int, max_h: int) -> Image.Image:
    arr = np.asarray(sprite.convert("RGBA"))
    box = opaque_bbox(arr[..., 3], 16)
    if box is None:
        raise RuntimeError("empty sprite")
    x0, y0, x1, y1 = box
    cropped = arr[y0:y1 + 1, x0:x1 + 1]
    scale = min(max_w / cropped.shape[1], max_h / cropped.shape[0])
    size = (max(1, int(round(cropped.shape[1] * scale))), max(1, int(round(cropped.shape[0] * scale))))
    return Image.fromarray(premul_resize(cropped, size), "RGBA")


def grade_dusk(sprite: Image.Image) -> Image.Image:
    arr = np.asarray(sprite.convert("RGBA")).astype(np.float32)
    arr[..., 0] *= 1.04
    arr[..., 1] *= 0.99
    arr[..., 2] *= 0.93
    arr[..., :3] = np.clip(arr[..., :3], 0, 255)
    return Image.fromarray(arr.astype(np.uint8), "RGBA")


def paste_at(base: Image.Image, sprite: Image.Image, left: int, top: int) -> None:
    if left >= base.width or top >= base.height:
        return
    source = sprite
    if left < 0 or top < 0:
        source = sprite.crop((max(0, -left), max(0, -top), sprite.width, sprite.height))
        left = max(0, left)
        top = max(0, top)
    if source.width <= 0 or source.height <= 0:
        return
    base.paste(source, (left, top), source)


def draw_shadow(base: Image.Image, cx: int, ground_y: int, width: int) -> Image.Image:
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    half = max(8, width // 2)
    draw.ellipse((cx - half, ground_y - 4, cx + half, ground_y + 6), fill=(0, 0, 0, 120))
    overlay = overlay.filter(ImageFilter.GaussianBlur(radius=5))
    return Image.alpha_composite(base, overlay)


def place_ground(base: Image.Image, sprite: Image.Image, ground: tuple[int, int], height: int, shadow: bool) -> tuple[Image.Image, Image.Image, tuple[int, int]]:
    spr = scale_to_height(sprite, height)
    if GRADE_EXTERIOR and shadow:
        spr = grade_dusk(spr)
    arr = np.asarray(spr)
    box = opaque_bbox(arr[..., 3], 16)
    if box is None:
        raise RuntimeError("scaled sprite is empty")
    x0, _y0, x1, y1 = box
    contact_rows = arr[max(0, y1 - 4):y1 + 1, :, 3] > 16
    contact_xs = np.where(contact_rows.any(axis=0))[0]
    contact_x = int(np.median(contact_xs)) if len(contact_xs) else int((x0 + x1) / 2)
    # Anchor the tire patch, not the bbox center, so the rubber meets the requested point.
    left = int(round(ground[0] - contact_x))
    top = int(round(ground[1] - y1))
    if shadow:
        base = draw_shadow(base, ground[0], ground[1], max(48, int((x1 - x0) * 0.36)))
    paste_at(base, spr, left, top)
    return base, spr, (left, top)


def stamp_alpha(layer: np.ndarray, sprite: Image.Image, left: int, top: int) -> None:
    arr = np.asarray(sprite)
    src_h, src_w = arr.shape[:2]
    height, width = layer.shape
    x0, y0 = max(0, left), max(0, top)
    x1, y1 = min(width, left + src_w), min(height, top + src_h)
    if x1 <= x0 or y1 <= y0:
        return
    sx0, sy0 = x0 - left, y0 - top
    patch = arr[sy0:sy0 + (y1 - y0), sx0:sx0 + (x1 - x0), 3]
    layer[y0:y1, x0:x1] = np.maximum(layer[y0:y1, x0:x1], patch)


def _inside(box: tuple[int, int, int, int], width: int, height: int, margin: int = 2) -> bool:
    return box[0] >= margin and box[1] >= margin and box[2] <= width - margin and box[3] <= height - margin


def compose_exterior() -> dict:
    highway = Image.open(PLATE_FWD).convert("RGBA")
    suv = Image.open(SUV_CUT).convert("RGBA")
    moto = Image.open(MOTO_REAR_CUT).convert("RGBA")
    spec = {"suv": dict(LAYOUT["suv"]), "moto": dict(LAYOUT["moto"])}
    width, height = highway.size
    best = None
    for _step in range(8):
        canvas = highway.copy()
        canvas, suv_spr, suv_origin = place_ground(
            canvas, suv, (int(spec["suv"]["x"]), int(spec["suv"]["y"])), int(spec["suv"]["h"]), True,
        )
        canvas, moto_spr, moto_origin = place_ground(
            canvas, moto, (int(spec["moto"]["x"]), int(spec["moto"]["y"])), int(spec["moto"]["h"]), True,
        )
        suv_layer = np.zeros((height, width), np.uint8)
        moto_layer = np.zeros((height, width), np.uint8)
        stamp_alpha(suv_layer, suv_spr, suv_origin[0], suv_origin[1])
        stamp_alpha(moto_layer, moto_spr, moto_origin[0], moto_origin[1])
        suv_px = int((suv_layer > 16).sum())
        overlap = int(((suv_layer > 16) & (moto_layer > 16)).sum())
        ratio = overlap / max(1, suv_px)
        suv_box = _mask_box(suv_layer)
        moto_box = _mask_box(moto_layer)
        best = {
            "canvas": canvas,
            "occlusion": round(ratio, 4),
            "suv_box": suv_box,
            "moto_box": moto_box,
            "suv": dict(spec["suv"]),
            "moto": dict(spec["moto"]),
            "suv_inside": bool(suv_box) and _inside(tuple(suv_box), width, height),
            "moto_inside": bool(moto_box) and _inside(tuple(moto_box), width, height),
        }
        if ratio <= 0.08:
            break
        if spec["moto"]["x"] > width - 180:
            break
        spec["moto"]["x"] = int(spec["moto"]["x"]) + 32
        spec["moto"]["y"] = min(height - 8, int(spec["moto"]["y"]) + 8)
    if best is None:
        raise RuntimeError("exterior compose failed")
    flat = best["canvas"].convert("RGB")
    if flat.size != FWD_SIZE:
        raise RuntimeError(f"exterior is {flat.size}, expected {FWD_SIZE}")
    flat.save(EXTERIOR)
    payload = {key: value for key, value in best.items() if key != "canvas"}
    payload["horizon_y"] = LAYOUT["horizon_y"]
    print(f"exterior occlusion={payload['occlusion']} suv={payload['suv']} moto={payload['moto']}")
    return payload


def _mask_box(layer: np.ndarray) -> list[int] | None:
    ys, xs = np.where(layer > 16)
    if len(ys) == 0:
        return None
    return [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]


def _mirror_panel(plate: Image.Image, sprite: Image.Image, spec: dict) -> Image.Image:
    canvas = plate.convert("RGBA")
    ground = (int(round(spec["x"] * canvas.width)), int(round(spec["y"] * canvas.height)))
    canvas, _spr, _origin = place_ground(canvas, sprite, ground, int(spec["h"]), shadow=False)
    return canvas.convert("RGB")


def _framed(inner: Image.Image, label: str) -> Image.Image:
    pad = 18
    caption = 36
    width, height = inner.size
    frame = Image.new("RGB", (width + pad * 2, height + pad * 2 + caption), (14, 15, 18))
    draw = ImageDraw.Draw(frame)
    draw.rounded_rectangle(
        (6, 6, width + pad * 2 - 7, height + pad * 2 - 7),
        radius=26, fill=(28, 30, 34), outline=(78, 80, 86), width=3,
    )
    frame.paste(inner, (pad, pad))
    draw.text((pad, height + pad + 8), label, fill=(226, 224, 216), font=_font(20))
    return frame


def compose_mirror() -> None:
    plate = Image.open(PLATE_REAR).convert("RGB")
    sprite = Image.open(MOTO_FRONT_CUT).convert("RGBA")
    far = _framed(_mirror_panel(plate, sprite, MIRROR_LAYOUT["far"]), "远：刚出现")
    near = _framed(_mirror_panel(plate, sprite, MIRROR_LAYOUT["near"]), "近：逼近")
    gap = 28
    canvas = Image.new("RGB", (far.width + near.width + gap * 3, max(far.height, near.height) + gap * 2), (10, 10, 12))
    canvas.paste(far, (gap, gap))
    canvas.paste(near, (gap * 2 + far.width, gap))
    canvas.save(MIRROR)
    print(f"mirror {MIRROR.name} {canvas.size}")


def _checker(width: int, height: int, cell: int = 18) -> Image.Image:
    yy, xx = np.mgrid[0:height, 0:width]
    board = ((xx // cell) + (yy // cell)) % 2
    arr = np.full((height, width, 3), 214, np.uint8)
    arr[board == 1] = (168, 168, 168)
    return Image.fromarray(arr, "RGB")


def _paste_cell(canvas: Image.Image, sprite: Image.Image, box: tuple[int, int, int, int]) -> None:
    x, y, width, height = box
    board = _checker(width, height)
    fitted = fit_sprite(sprite, width - 16, height - 16)
    left = x + (width - fitted.width) // 2
    top = y + (height - fitted.height) // 2
    canvas.paste(board, (x, y))
    canvas.paste(fitted, (left, top), fitted)


def compose_sheet() -> None:
    canvas = Image.new("RGB", (1680, 1040), (18, 20, 24))
    draw = ImageDraw.Draw(canvas)
    font = _font(22)
    forward = Image.open(PLATE_FWD).convert("RGB").resize((900, 506), Image.Resampling.LANCZOS)
    rear = Image.open(PLATE_REAR).convert("RGB")
    canvas.paste(forward, (24, 48))
    canvas.paste(rear, (960, 48))
    draw.text((24, 14), "荒漠公路 · 前方", fill=(236, 232, 220), font=font)
    draw.text((960, 14), "后视镜路段", fill=(236, 232, 220), font=font)
    cells = (
        (24, "镜中正面来车（大灯 + 白盔）", MOTO_FRONT_CUT),
        (580, "外景后 3/4 摩托（尾灯）", MOTO_REAR_CUT),
        (1136, "外景后 3/4 军绿卫士", SUV_CUT),
    )
    for x, label, path in cells:
        draw.text((x, 574), label, fill=(236, 232, 220), font=font)
        _paste_cell(canvas, Image.open(path).convert("RGBA"), (x, 612, 500, 400))
    canvas.save(SHEET)
    print(f"sheet {SHEET.name}")


def stage_compose() -> None:
    for path in (PLATE_FWD, PLATE_REAR, MOTO_FRONT_CUT, MOTO_REAR_CUT, SUV_CUT):
        if not path.is_file():
            raise SystemExit(f"missing {path.name}; run the earlier stages first")
    qc = compose_exterior()
    compose_mirror()
    compose_sheet()
    write_json(COMPOSE_QC, qc)


def _asset_record(path: Path, role: str) -> dict:
    side = read_json(sidecar_path(path))
    record = {
        "role": role,
        "file": path.name,
        "exists": path.is_file(),
    }
    if path.is_file():
        with Image.open(path) as image:
            record["size"] = [image.width, image.height]
            record["mode"] = image.mode
    for key in ("provider", "model", "seed", "prompt", "source", "crop", "focus", "cost_usd", "estimated_cost_usd", "cached", "input_hash"):
        if key in side:
            record[key] = side[key]
    if path.name.endswith("cutout.png"):
        record["cutout_qc"] = qc_cutout(path)
        raw = _raw_for_cutout(path)
        if raw is not None and raw.is_file():
            raw_side = read_json(sidecar_path(raw))
            record["render"] = {
                "file": raw.name,
                "provider": raw_side.get("provider"),
                "model": raw_side.get("model"),
                "seed": raw_side.get("seed"),
                "size": raw_side.get("size"),
                "estimated_cost_usd": raw_side.get("estimated_cost_usd", raw_side.get("cost_usd")),
                "cached": raw_side.get("cached"),
                "input_hash": raw_side.get("input_hash"),
                "prompt": raw_side.get("prompt"),
            }
    return record


def _raw_for_cutout(path: Path) -> Path | None:
    if path == MOTO_FRONT_CUT:
        return RAW / f"moto_front_{RUN['moto_seed']}.png"
    if path == MOTO_REAR_CUT:
        front = RAW / f"moto_front_{RUN['moto_seed']}.png"
        return RAW / f"moto_rear3q_{RUN['moto_rear_seed']}_from_{front.stem}.png"
    if path == SUV_CUT:
        return RAW / f"suv_rear3q_{RUN['suv_seed']}.png"
    return None


def _preserve_visual(text: str) -> str:
    if VISUAL_START in text and VISUAL_END in text:
        return text.split(VISUAL_START, 1)[1].split(VISUAL_END, 1)[0].strip()
    return (
        "待看图后填写：镜中是否能认出白色全盔与前大灯、有没有画成尾灯；"
        "外景军绿 SUV 是否完整、摩托是否在右后车道、轮胎是否贴地、两车是否互相大面积遮挡。"
    )


def stage_report() -> None:
    spent = task_spent()
    visual = _preserve_visual(REPORT.read_text(encoding="utf-8") if REPORT.is_file() else "")
    assets = {
        "highway_forward": _asset_record(PLATE_FWD, "kolors forward desert highway"),
        "highway_rear_mirror": _asset_record(PLATE_REAR, "kolors rear-view mirror road"),
        "moto_front_mirror": _asset_record(MOTO_FRONT_CUT, "klein front view, mirror cutout"),
        "moto_rear3q": _asset_record(MOTO_REAR_CUT, "klein edit rear 3/4 cutout"),
        "suv_rear3q": _asset_record(SUV_CUT, "klein edit of phase1 suv_hi_closed"),
        "sheet": _asset_record(SHEET, "asset sheet"),
        "exterior_check": _asset_record(EXTERIOR, "exterior composite"),
        "mirror_check": _asset_record(MIRROR, "mirror distance composite"),
    }
    ledger = [{
        "time": entry.get("time"),
        "tag": entry.get("tag"),
        "model": entry.get("model"),
        "size": entry.get("size"),
        "estimated_cost_usd": float(_entry_cost(entry)),
    } for entry in task_entries()]
    meta = {
        "task": "phase2c-chase-realism",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "budget_cap_usd": float(TASK_BUDGET),
        "fal_spent_usd": float(spent),
        "kolors_spent_usd": 0.0,
        "physics": {
            "mirror": "A motorcycle catching up from behind is seen from the front: warm headlights, forks, front wheel, white helmet. Not red taillights.",
            "exterior_moto": "Rear three-quarter of the same bike, red taillight visible, nose toward the left-front lane.",
            "suv": "Same matte olive-drab black-roof Defender as casting/suv/suv_hi_closed.png, rear three-quarter, spare tire, red taillights.",
            "road": "Same dusk desert: rusted guardrail, flat-top mesas. The gantry is ahead, so it is in the forward plate and not in the mirror plate.",
        },
        "reference_suv": str(SUV_REF),
        "seeds": {
            "forward": RUN["forward_seed"],
            "rear": RUN["rear_seed"],
            "moto_front": RUN["moto_seed"],
            "moto_rear": RUN["moto_rear_seed"],
            "suv": RUN["suv_seed"],
        },
        "layout": {"exterior": LAYOUT, "mirror": MIRROR_LAYOUT, "compose": read_json(COMPOSE_QC)},
        "assets": assets,
        "fal_ledger": ledger,
        "visual_review": visual,
    }
    write_json(META, meta)
    lines = [
        "# Phase 2C 公路追车写实资产",
        "",
        "镜中追车必须看到**车头**（暖色前大灯、前叉前轮、白盔伏身骑手）。红色尾灯只出现在车外后三分之四视角，因为那才是从后方看见的一面。",
        "",
        f"- fal.ai 花费：**${float(spent):.4f}** / 上限 $0.30（账本标签 `{TAG}`）",
        "- 可图 Kolors：公路底图，费用 $0",
        f"- Phase 1 参考：`casting/suv/suv_hi_closed.png`",
        "",
        "## 文件",
        "",
        "| 文件 | 来源 | 模型 | seed | 费用 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for key in ("highway_forward", "highway_rear_mirror", "moto_front_mirror", "moto_rear3q", "suv_rear3q"):
        item = assets[key]
        render = item.get("render") or item
        cost = render.get("estimated_cost_usd", render.get("cost_usd", 0))
        lines.append(
            f"| `{item.get('file')}` | {item.get('role')} | {render.get('model') or item.get('model')} | {render.get('seed', item.get('seed'))} | {cost} |"
        )
    lines += [
        "",
        "## 外景遮挡",
        "",
        "```json",
        json.dumps(read_json(COMPOSE_QC), ensure_ascii=False, indent=2),
        "```",
        "",
        "## 抠图测量",
        "",
    ]
    for key in ("moto_front_mirror", "moto_rear3q", "suv_rear3q"):
        lines.append(f"- `{assets[key].get('file')}`: `{json.dumps(assets[key].get('cutout_qc'), ensure_ascii=False)}`")
    lines += [
        "",
        "## fal 账本（本任务）",
        "",
    ]
    if ledger:
        for entry in ledger:
            lines.append(f"- {entry['tag']} {entry['model']} {entry['size']} ${entry['estimated_cost_usd']:.6f}")
    else:
        lines.append("- 尚无付费调用")
    lines += [
        "",
        "## 看图结论",
        "",
        VISUAL_START,
        visual,
        VISUAL_END,
        "",
    ]
    REPORT.write_text("\n".join(lines), encoding="utf-8")
    print(f"report {REPORT.name} fal=${float(spent):.4f}")


def main() -> None:
    _utf8_stdio()
    parser = argparse.ArgumentParser(description="Generate Phase 2C photoreal chase assets")
    parser.add_argument("stage", choices=("bg", "plates", "moto", "suv", "cutout", "compose", "report", "all"))
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--forward-seed", type=int)
    parser.add_argument("--rear-seed", type=int)
    parser.add_argument("--extra-forward", type=int, action="append", default=[])
    parser.add_argument("--moto-seed", type=int)
    parser.add_argument("--moto-rear-seed", type=int)
    parser.add_argument("--suv-seed", type=int)
    args = parser.parse_args()
    RUN["force"] = bool(args.force)
    if args.forward_seed:
        RUN["forward_seed"] = args.forward_seed
    if args.rear_seed:
        RUN["rear_seed"] = args.rear_seed
    for seed in args.extra_forward:
        if seed not in RUN["forward_candidates"]:
            RUN["forward_candidates"].append(seed)
    if args.moto_seed:
        RUN["moto_seed"] = args.moto_seed
    if args.moto_rear_seed:
        RUN["moto_rear_seed"] = args.moto_rear_seed
    if args.suv_seed:
        RUN["suv_seed"] = args.suv_seed
    OUT.mkdir(parents=True, exist_ok=True)
    stage = args.stage
    if stage in ("bg", "all"):
        stage_bg()
    elif stage == "plates":
        export_plates()
    if stage in ("moto", "all"):
        stage_moto()
    if stage in ("suv", "all"):
        stage_suv()
    if stage in ("cutout", "all"):
        stage_cutout()
    if stage in ("compose", "all"):
        stage_compose()
    if stage in ("report", "all"):
        stage_report()


if __name__ == "__main__":
    main()
