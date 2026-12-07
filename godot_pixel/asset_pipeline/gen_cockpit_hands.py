#!/usr/bin/env python3
"""Driver's hands for the off-road SUV cockpit: a real 9-and-3 grip, forearms from below.

    python asset_pipeline/gen_cockpit_hands.py [--review PNG]

Source: .cache/vehicles_v7/driver_hands_9and3_raw.png, a fal klein edit of the wheel photo that
adds two hands on the rim in olive sleeves on a green screen (prompt and seed in its sidecar).
The hands and sleeves are keyed out of that image by colour, scaled so its rim matches the
cockpit's wheel sprite, turned with the wheel for each steering frame and laid over the
existing wheel frames. Writes wheel_hands_rot_sheet.png and hands_rot_sheet.png.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
VEHICLE = ROOT / "library" / "vehicles" / "offroad_suv"
RAW = Path(__file__).resolve().parent / ".cache" / "vehicles_v7" / "driver_hands_9and3_raw.png"
CELL = (142, 78)
WHEEL_RADIUS = 34.0      # rim centre-line radius of the wheel sprite, in cockpit pixels
PALETTE_COLOURS = 10     # few flat tones read as drawn hands; more turns into photo noise
EDGE_SHADE = 0.5         # a dark rim keeps skin and sleeve apart from the wheel behind them
OPENING = (16.5, 15.0)   # half-axes of the wheel opening the gauges show through; hands stay out of it
SHADE = 0.86             # the cabin is darker than the studio light the hands were shot in


def _hsv(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    high, low = rgb.max(-1), rgb.min(-1)
    spread = np.maximum(high - low, 1e-6)
    hue = np.where(high == r, ((g - b) / spread) % 6.0,
                   np.where(high == g, (b - r) / spread + 2.0, (r - g) / spread + 4.0)) * 60.0
    sat = np.where(high > 0, (high - low) / np.maximum(high, 1e-6), 0.0)
    return hue, sat, high


def key_hands(image: Image.Image) -> tuple[Image.Image, tuple[float, float], float]:
    """Return the hands-and-sleeves layer (RGBA), the wheel centre and the rim radius in source pixels."""
    rgb = np.asarray(image.convert("RGB")).astype(np.float32) / 255.0
    hue, sat, val = _hsv(rgb)
    height, width = val.shape
    # The screen is pure green in every brightness, lit or in shadow; the sleeves are a yellower
    # olive (hue under ~95) and must survive.
    screen = (hue > 103) & (hue < 175) & (sat > 0.28) & (val > 0.08)
    screen |= (hue > 88) & (hue < 175) & (sat > 0.5) & (val > 0.38)
    rim = (val < 0.2) & ~screen
    # Fit the rim circle on its upper arc only: below the hub the dark pixels are sleeve folds.
    ys, xs = np.nonzero(rim[: int(height * 0.42)])
    xs, ys = xs.astype(np.float64), ys.astype(np.float64)
    design = np.column_stack([xs, ys, np.ones_like(xs)])
    (d_coef, e_coef, f_coef), *_ = np.linalg.lstsq(design, -(xs * xs + ys * ys), rcond=None)
    cx, cy = -d_coef / 2.0, -e_coef / 2.0
    radius = float(np.sqrt(max(1.0, cx * cx + cy * cy - f_coef)))
    yy, xx = np.mgrid[0:height, 0:width]
    dist = np.hypot(xx - cx, yy - cy)
    # The wheel is the black ring on the fitted circle, plus the spokes and hub inside it.
    # Dark pixels anywhere else (below the wheel) are folds in the sleeves.
    ring = ((val < 0.22) | (sat < 0.24)) & (np.abs(dist - radius) < radius * 0.13)
    inside = dist < radius * 0.9
    spokes = inside & (((sat < 0.2) & (val > 0.3)) | (val < 0.2))
    hub = dist < radius * 0.34
    wanted = ~screen & ~ring & ~spokes & ~hub
    mask = Image.fromarray((wanted * 255).astype(np.uint8))
    mask = mask.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.MaxFilter(5))     # drop specks
    mask = mask.filter(ImageFilter.MaxFilter(13)).filter(ImageFilter.MinFilter(13))   # close the folds
    keep = np.asarray(mask) > 127
    keep &= ~screen & ~hub
    tidy = Image.fromarray((keep * 255).astype(np.uint8))
    tidy = tidy.filter(ImageFilter.MinFilter(9)).filter(ImageFilter.MaxFilter(9))     # drop what closing left stranded
    keep &= np.asarray(tidy) > 127
    layer = np.dstack([np.clip(rgb * SHADE, 0, 1), keep.astype(np.float32)])
    return Image.fromarray((layer * 255).astype(np.uint8), "RGBA"), (cx, cy), radius


def hands_cell(layer: Image.Image, centre: tuple[float, float], radius: float, angle: float) -> Image.Image:
    """The hands at one steering angle, in a cockpit cell with the wheel centre in the middle."""
    turned = layer.rotate(-angle, resample=Image.BICUBIC, center=centre)
    scale = WHEEL_RADIUS / radius
    size = (max(1, round(turned.width * scale)), max(1, round(turned.height * scale)))
    premult = np.asarray(turned).astype(np.float32) / 255.0
    premult[..., :3] *= premult[..., 3:4]
    small = Image.fromarray((premult * 255).astype(np.uint8), "RGBA").resize(size, Image.BOX)
    data = np.asarray(small).astype(np.float32) / 255.0
    alpha = data[..., 3]
    colour = np.where(alpha[..., None] > 1e-3, data[..., :3] / np.maximum(alpha[..., None], 1e-3), 0.0)
    solid = alpha >= 0.5
    out = np.dstack([np.clip(colour, 0, 1), solid.astype(np.float32)])
    cell = Image.new("RGBA", CELL, (0, 0, 0, 0))
    left = round(CELL[0] / 2 - centre[0] * scale)
    top = round(CELL[1] / 2 - centre[1] * scale)
    cell.alpha_composite(Image.fromarray((out * 255).astype(np.uint8), "RGBA"), (left, top))
    pixels = np.asarray(cell).copy()
    yy, xx = np.mgrid[0:CELL[1], 0:CELL[0]]
    inside = ((xx - CELL[0] / 2) / OPENING[0]) ** 2 + ((yy - CELL[1] / 2) / OPENING[1]) ** 2 <= 1.0
    pixels[inside] = 0
    return Image.fromarray(pixels, "RGBA")


def quantize(cells: list[Image.Image]) -> list[Image.Image]:
    """One small palette for every frame, so the hands do not shimmer as the wheel turns."""
    strip = Image.new("RGBA", (CELL[0] * len(cells), CELL[1]), (0, 0, 0, 0))
    for index, cell in enumerate(cells):
        strip.paste(cell, (index * CELL[0], 0))
    alpha = strip.split()[3]
    flat = Image.new("RGB", strip.size, (0, 0, 0))
    flat.paste(strip.convert("RGB"), mask=alpha)
    reduced = flat.quantize(PALETTE_COLOURS, method=Image.MEDIANCUT, dither=Image.NONE).convert("RGB")
    result = reduced.convert("RGBA")
    result.putalpha(alpha)
    solid = np.asarray(alpha) > 127
    padded = np.pad(solid, 1, constant_values=True)   # the cell border is not an edge: sleeves run off it
    interior = padded[:-2, 1:-1] & padded[2:, 1:-1] & padded[1:-1, :-2] & padded[1:-1, 2:]
    pixels = np.asarray(result).copy()
    edge = solid & ~interior
    pixels[edge, :3] = (pixels[edge, :3] * EDGE_SHADE).astype(np.uint8)
    result = Image.fromarray(pixels, "RGBA")
    return [result.crop((index * CELL[0], 0, (index + 1) * CELL[0], CELL[1])) for index in range(len(cells))]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--review", help="save a 4x preview of the keyed hands and the finished sheet")
    args = parser.parse_args()
    meta = json.loads((VEHICLE / "vehicle.json").read_text(encoding="utf-8"))
    angles = [float(value) for value in meta["wheel_angles"]]
    wheel_cell = tuple(int(value) for value in meta["wheel_cell"])
    wheels = Image.open(VEHICLE / "wheel_rot_sheet.png").convert("RGBA")
    layer, centre, radius = key_hands(Image.open(RAW))
    hands = quantize([hands_cell(layer, centre, radius, angle) for angle in angles])

    hands_sheet = Image.new("RGBA", (CELL[0] * len(angles), CELL[1]), (0, 0, 0, 0))
    combo_sheet = Image.new("RGBA", hands_sheet.size, (0, 0, 0, 0))
    for index, cell in enumerate(hands):
        wheel = wheels.crop((index * wheel_cell[0], 0, (index + 1) * wheel_cell[0], wheel_cell[1]))
        combo = Image.new("RGBA", CELL, (0, 0, 0, 0))
        combo.alpha_composite(wheel, ((CELL[0] - wheel_cell[0]) // 2, (CELL[1] - wheel_cell[1]) // 2))
        combo.alpha_composite(cell)
        hands_sheet.paste(cell, (index * CELL[0], 0))
        combo_sheet.paste(combo, (index * CELL[0], 0))
    hands_sheet.save(VEHICLE / "hands_rot_sheet.png")
    combo_sheet.save(VEHICLE / "wheel_hands_rot_sheet.png")
    print(f"wheel centre {centre[0]:.0f},{centre[1]:.0f} radius {radius:.0f}px -> {WHEEL_RADIUS}px; wrote 2 sheets")
    if args.review:
        board = Image.new("RGB", (combo_sheet.width, CELL[1] * 2), (70, 120, 160))
        board.paste(combo_sheet, (0, 0), combo_sheet)
        board.paste(hands_sheet, (0, CELL[1]), hands_sheet)
        board.resize((board.width * 2, board.height * 2), Image.NEAREST).save(args.review)


if __name__ == "__main__":
    main()
