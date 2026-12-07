#!/usr/bin/env python3
"""Kolors hero plate for the realism highway-outpost background.

The player's realism canvas is the 480x320 logical scene scaled by 4, so the
native background is 1920x1280. Kolors only emits square plates. The chosen
plate is scaled uniformly to 1920 wide; the island lip is aligned to the player
curb and a clean asphalt band from the same plate fills the foreground.

Pixel output is a 2px grid with a light tonal step, not a low-res block mosaic.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from providers import siliconflow_client  # noqa: E402

ROOT = PIPELINE.parent
BG_DIR = ROOT / "output" / "stage7" / "realism_pass" / "casting" / "bg"
CANDIDATE_DIR = BG_DIR / "candidates"

CANVAS_W, CANVAS_H = 1920, 1280
SOURCE = 1024
# Bottom-aligned crop: scaled plate is 1920 tall, canvas keeps y=640..1920.
DEFAULT_CROP_TOP = CANVAS_W - CANVAS_H
VIEW = (160, 560, 1440, 1280)  # 1280x720 main window
GROUND_TOP, GROUND_BOTTOM = 1144, 1192
ACTOR_H = 300
SUV_H = 291
# 1.75 m actor -> 300 px, so 1.70 m SUV length ~4.6 m shares that scale.
SUV_W = int(round(SUV_H * (4.6 / 1.70)))
ACTOR_W = int(round(ACTOR_H * (0.52 / 1.75)))

# Winning plate prompt (seed 81207). Later English band prompts were rejected after review.
PROMPT = (
    "写实电影感末日废土摄影，横版游戏场景原画，平视微仰，镜头正对建筑物立面，不要俯视。"
    "主体必须沉在画面下半部，不要居中，不要留大片前景空地。"
    "从上到下：上方是大面积黄昏层云，琥珀、铁锈橙和深紫，带沙尘。"
    "画面下部、紧贴底边之上，才是废弃公路加油站哨站，所有建筑都退在一条水平水泥路缘后面。"
    "路缘几乎贴着画面底边，路缘下面只有一条很窄的深灰色沥青，高度约为整张图的百分之十二，水平横穿全幅。"
    "这条前景沥青完全空着：没有车、没有人、没有柱子、没有油桶、没有杂物，路面不冲向镜头，画面里没有公路消失点。"
    "路缘后方：生锈波纹钢雨棚，雨棚有真实厚度；几根粗混凝土立柱有体积、有基座，柱脚落在路缘上。"
    "路缘后左侧一间破败值班室，破玻璃窗透出温暖昏黄灯光。"
    "路缘后有沙袋垛和铁丝网，两台生锈空加油机也在路缘后的泵岛上。"
    "远处地平线是荒漠和一座坍塌的混凝土高架桥剪影。"
    "左右边缘只留天空、地平线和同一条空沥青，方便向两侧延续。"
    "真实钢锈、坑洼混凝土、积尘玻璃，窗内暖光对比室外冷暮色。没有文字，没有招牌字母，没有水印，没有车辆，没有人物。"
)

NEGATIVE = (
    "人, 人物, 脸, 行人, 士兵, 剪影人物, 汽车, 车辆, 卡车, 摩托车, 自行车, 停放的车, "
    "文字, 字母, 数字, 招牌, 水印, 车牌, 大片前景, 干涸湖床, 主体居中, 俯视, "
    "公路消失点, 冲向镜头的路, 前景柱子, 路上的障碍, "
    "person, people, human, car, vehicle, truck, motorcycle, text, letters, logo, watermark, "
    "vanishing point, large foreground, dry lake, centered subject, fisheye, cartoon, anime, blurry"
)


def candidate_path(seed: int) -> Path:
    return CANDIDATE_DIR / f"kolors_{seed}.png"


def generate(seed: int, guidance: float = 7.5, prompt: str = PROMPT) -> Path:
    """Call Kolors once and store the plate plus the client sidecar."""
    dest = candidate_path(seed)
    siliconflow_client.kolors(
        prompt,
        negative=NEGATIVE,
        size=(SOURCE, SOURCE),
        seed=seed,
        steps=24,
        guidance=guidance,
        out=dest,
    )
    sidecar = siliconflow_client.read_sidecar(dest)
    review = dest.with_name(dest.stem + "_guides.png")
    _save_guide(Image.open(dest).convert("RGB"), review)
    print(json.dumps({
        "raw": str(dest),
        "review": str(review),
        "seed": sidecar.get("seed", seed),
        "input_hash": sidecar.get("input_hash"),
        "model": sidecar.get("model"),
        "cached": sidecar.get("cached"),
        "size": sidecar.get("size"),
    }, ensure_ascii=False))
    return dest


def _save_guide(image: Image.Image, dest: Path) -> None:
    """Overlay the crop fractions used by the 1920x1280 bottom-aligned fit."""
    guide = image.copy()
    draw = ImageDraw.Draw(guide)
    marks = {
        341: (80, 180, 255),    # top of the kept canvas (extra sky above)
        640: (255, 210, 60),    # main viewport top / outpost should begin
        896: (255, 90, 40),      # curb
    }
    for y, color in marks.items():
        draw.line((0, y, image.width, y), fill=color, width=2)
    dest.parent.mkdir(parents=True, exist_ok=True)
    guide.save(dest)


def reflow_canvas(
    source: Image.Image,
    curb_y: int,
    road_y0: int,
    road_y1: int,
    curb_canvas: int = 1044,
) -> Image.Image:
    """Place the Kolors plate so the island lip lands on the player curb.

    The plate is scaled uniformly to the canvas width. Rows above ``curb_y``
    keep that scale, with spare sky cropped from the top. Rows in
    ``road_y0:road_y1`` become the empty foreground asphalt, because the raw
    apron was too deep and would have pushed the outpost into the sky band.
    """
    plate = source.convert("RGB")
    scale = CANVAS_W / plate.width
    scaled_h = int(round(plate.height * scale))
    scaled = plate.resize((CANVAS_W, scaled_h), Image.Resampling.LANCZOS)
    curb_up = int(round(curb_y * scale))
    top = curb_up - curb_canvas
    if top < 0 or curb_up > scaled_h:
        raise SystemExit(f"curb_y {curb_y} does not leave {curb_canvas}px above it")
    station = scaled.crop((0, top, CANVAS_W, curb_up))
    station = station.filter(ImageFilter.UnsharpMask(radius=1.15, percent=50, threshold=3))
    road_h = CANVAS_H - curb_canvas
    road = plate.crop((0, road_y0, plate.width, road_y1)).resize((CANVAS_W, road_h), Image.Resampling.LANCZOS)
    road = road.filter(ImageFilter.UnsharpMask(radius=0.7, percent=28, threshold=2))
    road = _contact_shadow(road)
    canvas = Image.new("RGB", (CANVAS_W, CANVAS_H))
    canvas.paste(station, (0, 0))
    canvas.paste(road, (0, curb_canvas))
    return canvas


def _contact_shadow(road: Image.Image, pixels: int = 28) -> Image.Image:
    """Darken the asphalt where it meets the curb so tires have a contact edge."""
    arr = np.asarray(road).astype(np.float32)
    span = min(pixels, arr.shape[0])
    ramp = np.linspace(0.74, 1.0, span, dtype=np.float32)[:, None, None]
    arr[:span] *= ramp
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")


def fit_canvas(source: Image.Image, crop_top: int = DEFAULT_CROP_TOP) -> Image.Image:
    """Uniformly scale the square plate to the canvas width and crop 1280 rows."""
    plate = source.convert("RGB")
    if plate.size != (SOURCE, SOURCE):
        plate = plate.resize((SOURCE, SOURCE), Image.Resampling.LANCZOS)
    scaled = plate.resize((CANVAS_W, CANVAS_W), Image.Resampling.LANCZOS)
    scaled = scaled.filter(ImageFilter.UnsharpMask(radius=1.3, percent=65, threshold=3))
    top = max(0, min(CANVAS_W - CANVAS_H, int(crop_top)))
    return scaled.crop((0, top, CANVAS_W, top + CANVAS_H))


def fine_pixelize(image: Image.Image, cell: int = 2, levels: int = 48) -> Image.Image:
    """2px grid plus a light Bayer step. Spatial detail stays at cell size, not 8px blocks."""
    rgb = image.convert("RGB")
    small = rgb.resize((rgb.width // cell, rgb.height // cell), Image.Resampling.BOX)
    arr = np.asarray(small).astype(np.float32)
    step = 255.0 / float(levels - 1)
    bayer = np.array(
        [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]],
        dtype=np.float32,
    )
    tile = np.tile(bayer, (arr.shape[0] // 4 + 1, arr.shape[1] // 4 + 1))
    # Light dither only: the 2px lattice comes from the nearest upscale, not from heavy banding.
    thresh = (tile[: arr.shape[0], : arr.shape[1]] / 16.0 - 0.5) * (step * 0.18)
    stepped = np.clip(np.round((arr + thresh[..., None]) / step) * step, 0, 255).astype(np.uint8)
    return Image.fromarray(stepped, "RGB").resize(rgb.size, Image.Resampling.NEAREST)


def viewport(image: Image.Image) -> Image.Image:
    x0, y0, x1, y1 = VIEW
    return image.crop((x0, y0, x1, y1))


def _font(size: int) -> ImageFont.ImageFont:
    for path in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\arial.ttf"):
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def lane_check(canvas: Image.Image) -> Image.Image:
    """Main window with the ground band and the actor / SUV height boxes."""
    preview = viewport(canvas).convert("RGBA")
    overlay = Image.new("RGBA", preview.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    x0, y0, _, _ = VIEW

    def local_y(canvas_y: int) -> int:
        return canvas_y - y0

    band_top = local_y(GROUND_TOP)
    band_bot = local_y(GROUND_BOTTOM)
    draw.rectangle((0, band_top, preview.width, band_bot), fill=(40, 220, 120, 46))
    draw.line((0, band_top, preview.width, band_top), fill=(40, 230, 130, 230), width=2)
    draw.line((0, band_bot, preview.width, band_bot), fill=(255, 70, 90, 230), width=3)

    # Soles / tires sit on the near lane (logical y=298 -> canvas 1192).
    foot = band_bot
    actor_x = 70
    draw.rectangle(
        (actor_x, foot - ACTOR_H, actor_x + ACTOR_W, foot),
        outline=(255, 196, 40, 255),
        width=3,
    )
    suv_x = 240
    draw.rectangle(
        (suv_x, foot - SUV_H, suv_x + SUV_W, foot),
        outline=(80, 170, 255, 255),
        width=3,
    )
    font = _font(22)
    draw.text((8, 8), "视窗 x160-1440  y560-1280", fill=(255, 255, 255, 230), font=font)
    draw.text((8, band_top - 26), "y=1144 中景接地", fill=(170, 255, 200, 240), font=font)
    draw.text((8, band_bot + 6), "y=1192 近景鞋底/轮胎", fill=(255, 170, 180, 240), font=font)
    draw.text((actor_x, foot - ACTOR_H - 26), f"人高 {ACTOR_H}px", fill=(255, 210, 80, 255), font=font)
    draw.text((suv_x, foot - SUV_H - 26), f"SUV {SUV_H}px × {SUV_W}px", fill=(140, 200, 255, 255), font=font)
    preview = Image.alpha_composite(preview, overlay)
    return preview.convert("RGB")


def assemble(seed: int, crop_top: int = DEFAULT_CROP_TOP, curb_y: int | None = None,
             road_y0: int = 848, road_y1: int = 976, curb_canvas: int = 1044) -> dict:
    raw_path = candidate_path(seed)
    if not raw_path.is_file():
        raise SystemExit(f"missing Kolors plate: {raw_path}")
    sidecar = siliconflow_client.read_sidecar(raw_path)
    with Image.open(raw_path) as raw:
        if curb_y is None:
            canvas = fit_canvas(raw, crop_top=crop_top)
        else:
            canvas = reflow_canvas(raw, curb_y, road_y0, road_y1, curb_canvas=curb_canvas)
    pixel = fine_pixelize(canvas)
    BG_DIR.mkdir(parents=True, exist_ok=True)
    realistic_path = BG_DIR / "outpost_bg_1920x1280.png"
    pixel_path = BG_DIR / "outpost_bg_pixelized_1920x1280.png"
    view_real = BG_DIR / "preview_viewport_realistic.png"
    view_pixel = BG_DIR / "preview_viewport_pixelized.png"
    lane_path = BG_DIR / "preview_lane_check.png"
    source_copy = BG_DIR / "kolors_source.png"
    canvas.save(realistic_path, format="PNG")
    pixel.save(pixel_path, format="PNG")
    viewport(canvas).save(view_real, format="PNG")
    viewport(pixel).save(view_pixel, format="PNG")
    lane_check(canvas).save(lane_path, format="PNG")
    with Image.open(raw_path) as raw:
        raw.convert("RGB").save(source_copy, format="PNG")
    # Keep the Kolors sidecar beside the archived source plate.
    source_copy.with_suffix(source_copy.suffix + ".json").write_text(
        json.dumps(sidecar, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    manifest = {
        "provider": sidecar.get("provider"),
        "model": sidecar.get("model"),
        "prompt": sidecar.get("prompt"),
        "negative": sidecar.get("negative"),
        "seed": sidecar.get("seed"),
        "steps": sidecar.get("steps"),
        "guidance": sidecar.get("guidance"),
        "input_hash": sidecar.get("input_hash"),
        "source_size": sidecar.get("size"),
        "crop_top_on_1920_square": None if curb_y is not None else crop_top,
        "reflow": None if curb_y is None else {
            "curb_y_source": curb_y,
            "road_band_source": [road_y0, road_y1],
            "curb_canvas_y": curb_canvas,
            "scale_x": CANVAS_W / SOURCE,
        },
        "canvas": [CANVAS_W, CANVAS_H],
        "viewport": {"x": [VIEW[0], VIEW[2]], "y": [VIEW[1], VIEW[3]]},
        "ground_band": [GROUND_TOP, GROUND_BOTTOM],
        "files": {
            "realistic": realistic_path.name,
            "pixelized": pixel_path.name,
            "viewport_realistic": view_real.name,
            "viewport_pixelized": view_pixel.name,
            "lane_check": lane_path.name,
            "kolors_source": source_copy.name,
        },
    }
    (BG_DIR / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"assembled": True, "seed": manifest["seed"], "dir": str(BG_DIR)}, ensure_ascii=False))
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Kolors realism outpost background")
    sub = parser.add_subparsers(dest="cmd", required=True)
    gen = sub.add_parser("generate")
    gen.add_argument("--seed", type=int, required=True)
    gen.add_argument("--guidance", type=float, default=7.5)
    asm = sub.add_parser("assemble")
    asm.add_argument("--seed", type=int, required=True)
    asm.add_argument("--crop-top", type=int, default=DEFAULT_CROP_TOP)
    asm.add_argument("--curb-y", type=int, default=None)
    asm.add_argument("--road-y0", type=int, default=848)
    asm.add_argument("--road-y1", type=int, default=976)
    asm.add_argument("--curb-canvas", type=int, default=1044)
    args = parser.parse_args()
    if args.cmd == "generate":
        generate(args.seed, guidance=args.guidance)
    else:
        assemble(
            args.seed,
            crop_top=args.crop_top,
            curb_y=args.curb_y,
            road_y0=args.road_y0,
            road_y1=args.road_y1,
            curb_canvas=args.curb_canvas,
        )


if __name__ == "__main__":
    main()
