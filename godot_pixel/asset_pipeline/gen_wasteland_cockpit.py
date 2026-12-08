#!/usr/bin/env python3
"""Driver's-eye cockpit for the wasteland SUV: left-hand drive, two seats, hands on the wheel at 9 and 3.

    python asset_pipeline/gen_wasteland_cockpit.py [--review PNG]

Two source pictures in .cache/vehicles_v8/ (fal klein edits, prompts in their sidecars):
  wasteland_suv_cockpit_full.png   the cockpit with the steering wheel, hands and sleeves
  wasteland_suv_cockpit_empty.png  the same cockpit with them removed, dashboard painted in
Both have a green screen outside the glass. The empty one becomes cockpit.png (glass keyed out).
What differs between the two is the wheel-and-hands layer; it is turned about the wheel centre
for each steering frame, so the hands move with the wheel instead of sitting on a still plate.
Writes library/vehicles/wasteland_suv/.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

PIPELINE = Path(__file__).resolve().parent
ROOT = PIPELINE.parent
CACHE = PIPELINE / ".cache" / "vehicles_v8"
OUT = ROOT / "library" / "vehicles" / "wasteland_suv"
SIZE = (320, 180)
CELL = (248, 132)                       # the part of the steering layer's cell that is inside the frame
EXTRA = 28                              # rows of it below the frame's bottom edge: the player moves the
                                        # layer a little with the suspension and the driver's head, and
                                        # the wrists must not end in a cut when it moves up
TURNS = (-6.0, -3.0, 0.0, 3.0, 6.0)     # drawn rotation of the five steering frames, degrees
COLOURS = 56
DIFF = 44.0                             # colour distance that counts as "the wheel is here"


def green(rgb: np.ndarray) -> np.ndarray:
    r, g, b = rgb[..., 0].astype(np.int32), rgb[..., 1].astype(np.int32), rgb[..., 2].astype(np.int32)
    return (g > 120) & (g > r * 1.35) & (g > b * 1.35)


def components(mask: np.ndarray, least: int, largest_only: bool = False) -> np.ndarray:
    """Keep 4-connected regions of at least `least` pixels, or just the biggest one."""
    height, width = mask.shape
    seen = np.zeros_like(mask, dtype=bool)
    keep = np.zeros_like(mask, dtype=bool)
    biggest: list = []
    for sy, sx in zip(*np.nonzero(mask)):
        if seen[sy, sx]:
            continue
        stack, region = [(sy, sx)], []
        seen[sy, sx] = True
        while stack:
            y, x = stack.pop()
            region.append((y, x))
            for ny, nx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                if 0 <= ny < height and 0 <= nx < width and mask[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    stack.append((ny, nx))
        if largest_only:
            if len(region) > len(biggest):
                biggest = region
        elif len(region) >= least:
            ys, xs = zip(*region)
            keep[list(ys), list(xs)] = True
    if largest_only and biggest:
        ys, xs = zip(*biggest)
        keep[list(ys), list(xs)] = True
    return keep


def mirror_glass(plate: np.ndarray, rect: list[int], taken: np.ndarray) -> np.ndarray:
    """The glass of one mirror on the plate: the given rect, grown over the light slivers of
    painted glass that touch it (up to three pixels out) and stopping at the dark housing. The
    player shows the road behind through this shape, so nothing of the painted reflection is
    left as a bright edge around the view."""
    x, y, w, h = rect
    light = (plate.astype(np.float32).max(-1) / 255.0 > 0.32) & ~taken
    pane = np.zeros(light.shape, dtype=bool)
    pane[y: y + h, x: x + w] = True
    for _ in range(3):
        grown = pane.copy()
        grown[1:] |= pane[:-1]
        grown[:-1] |= pane[1:]
        grown[:, 1:] |= pane[:, :-1]
        grown[:, :-1] |= pane[:, 1:]
        pane |= grown & light
    return pane


def despill(rgb: np.ndarray) -> np.ndarray:
    """Take the green screen's cast out of pixels that are kept: green is held to the level of
    the stronger of red and blue."""
    out = rgb.astype(np.float32)
    ceiling = np.maximum(out[..., 0], out[..., 2]) * 1.06
    spill = (out[..., 1] > ceiling) & (out[..., 1] > 70)
    out[..., 1] = np.where(spill, ceiling, out[..., 1])
    return np.clip(out, 0, 255).astype(np.uint8)


def build(review: Path | None = None) -> Path:
    full_raw = Image.open(CACHE / "wasteland_suv_cockpit_full.png").convert("RGB")
    empty_raw = Image.open(CACHE / "wasteland_suv_cockpit_empty.png").convert("RGB").resize(full_raw.size)
    ratio = full_raw.width / SIZE[0]
    full = np.asarray(full_raw.resize(SIZE, Image.BOX))
    empty = np.asarray(empty_raw.resize(SIZE, Image.BOX))

    glass = green(empty)
    glass = np.asarray(Image.fromarray((glass * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(3))) > 127
    mirrors = {}
    bezel = np.zeros_like(glass)
    for key, rough in MIRRORS.items():
        pane = mirror_glass(empty, rough, glass)
        rows, columns = np.nonzero(pane)
        mirrors[key] = [int(columns.min()), int(rows.min()), int(columns.max() - columns.min() + 1),
                        int(rows.max() - rows.min() + 1)]
        # A one-pixel frame all the way round the glass. The housing's own outline is thinner than
        # the key's edge in places and would leave the view hanging in the air there.
        ring = np.asarray(Image.fromarray((pane * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(3))) > 127
        bezel |= ring & ~pane
        glass |= pane
    glass &= ~bezel

    # The steering layer: where the two pictures disagree, minus specks from the edit drifting.
    distance = np.sqrt(((full.astype(np.float32) - empty.astype(np.float32)) ** 2).sum(-1))
    layer = (distance > DIFF) & ~green(full)
    layer[: SIZE[1] // 4] = False
    shape = Image.fromarray((layer * 255).astype(np.uint8))
    shape = shape.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))
    shape = shape.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.MinFilter(7))
    # The wheel with the hands and sleeves on it is one connected shape and by far the largest
    # difference; smaller ones are the edit redrawing bits of dashboard.
    layer = components(np.asarray(shape) > 127, 400, largest_only=True)

    # Wheel centre: fit a circle to the rim's upper arc, the top outline of the layer. Lower down
    # the outline belongs to hands and sleeves, so only the first rows under the highest point count.
    ys, xs = np.nonzero(layer)
    top = int(ys.min())
    arc_x, arc_y = [], []
    for x in range(SIZE[0]):
        column = np.nonzero(layer[:, x])[0]
        if len(column) and column[0] < top + 26:
            arc_x.append(float(x))
            arc_y.append(float(column[0]))
    ax, ay = np.asarray(arc_x), np.asarray(arc_y)
    design = np.column_stack([ax, ay, np.ones_like(ax)])
    (d_coef, e_coef, f_coef), *_ = np.linalg.lstsq(design, -(ax * ax + ay * ay), rcond=None)
    cx, cy = float(-d_coef / 2.0), float(-e_coef / 2.0)
    radius = float(np.sqrt(max(1.0, cx * cx + cy * cy - f_coef)))

    # Now that the wheel is located, the steering layer is built from what a steering wheel is,
    # not from everything the two pictures disagree on (the edit that took the wheel out also
    # redrew the gauges a little differently, and gauges must never turn with the wheel):
    #  - the rim: the whole ring, with whatever grips it;
    #  - the hub, and the dark spokes that join it to the rim below the opening;
    #  - the hands: skin, with the outline around it, wherever it is, in or outside the ring;
    #  - the sleeves: what differs between the pictures outside the ring, from the level of the
    #    hands down, as long as it hangs together with a hand.
    # Everything seen through the wheel (dials, column, dashboard) stays on the plate underneath.
    moved = layer
    tone = full.astype(np.float32) / 255.0
    value = tone.max(-1)
    dark = (value < 0.42) & ((value - tone.min(-1)) < 0.16)
    yy, xx = np.mgrid[0:SIZE[1], 0:SIZE[0]]
    reach = np.hypot(xx - cx, yy - cy)
    upward = np.degrees(np.arctan2(xx - cx, cy - yy))          # 0 straight up, +-90 sideways
    rim = (reach >= radius * 0.86) & (reach <= radius * 1.06)
    hub = reach <= radius * 0.42
    spokes = dark & (reach > radius * 0.42) & (reach < radius * 0.86) & (np.abs(upward) >= 62)
    red, grn, blu = (full[..., index].astype(np.int32) for index in range(3))
    skin = (red > 176) & (grn > 118) & (blu > 84) & (red - blu > 42) & (red - grn > 18) & (reach < radius * 1.7)
    skin = components(skin, 12)
    near_skin = np.asarray(Image.fromarray((skin * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(5))) > 127
    hands = skin | (near_skin & moved)
    outside = moved & (reach > radius * 1.06) & (yy > cy - radius * 0.45) & (np.abs(xx - cx) < radius * 2.0)
    held = np.asarray(Image.fromarray(((outside | hands) * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(3))) > 127
    seen = components(held, 30)
    # Keep the pieces of it that a hand is part of: flood from the hands through `seen`.
    front = hands & seen
    for _ in range(SIZE[0]):
        grown = front.copy()
        grown[1:] |= front[:-1]
        grown[:-1] |= front[1:]
        grown[:, 1:] |= front[:, :-1]
        grown[:, :-1] |= front[:, 1:]
        grown &= seen
        if (grown == front).all():
            break
        front = grown
    sleeves = front & (outside | hands)
    layer = rim | hub | spokes | hands | sleeves
    shape = Image.fromarray((layer * 255).astype(np.uint8))
    shape = shape.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.MinFilter(3))
    opening = (reach > radius * 0.42) & (reach < radius * 0.86) & (np.abs(upward) < 62) & ~hands
    layer = components((np.asarray(shape) > 127) & ~opening, 300)

    # One palette for the plate and every steering frame.
    big_mask = Image.fromarray((layer * 255).astype(np.uint8)).resize(full_raw.size, Image.NEAREST)
    pad = 160
    canvas = Image.new("RGBA", (full_raw.width, full_raw.height + pad), (0, 0, 0, 0))
    cut = full_raw.convert("RGBA")
    cut.putalpha(big_mask)
    canvas.paste(cut, (0, 0))
    last_row = cut.crop((0, cut.height - 1, cut.width, cut.height)).resize((cut.width, pad))
    canvas.paste(last_row, (0, cut.height))      # sleeves continue below the frame so a turn opens no gap
    frames = []
    tall = SIZE[1] + EXTRA
    for degrees in TURNS:
        turned = canvas.rotate(-degrees, resample=Image.BICUBIC, center=(cx * ratio, cy * ratio))
        turned = turned.crop((0, 0, full_raw.width, round(tall * ratio)))
        data = np.asarray(turned).astype(np.float32) / 255.0
        data[..., :3] *= data[..., 3:4]
        small = np.asarray(Image.fromarray((data * 255).astype(np.uint8), "RGBA").resize((SIZE[0], tall), Image.BOX)).astype(np.float32)
        alpha = small[..., 3] / 255.0
        colour = np.where(alpha[..., None] > 1e-3, small[..., :3] / np.maximum(alpha[..., None], 1e-3), 0.0)
        frames.append(np.dstack([despill(np.clip(colour, 0, 255)), (alpha >= 0.5) * 255.0]).astype(np.uint8))

    under = np.zeros((tall, SIZE[0], 4), dtype=np.uint8)
    under[:SIZE[1]] = np.dstack([despill(empty), np.where(glass, 0, 255).astype(np.uint8)])
    strip = np.concatenate([under] + frames, axis=1)
    opaque = strip[..., 3] > 0
    flat = Image.fromarray(strip[..., :3] * opaque[..., None].astype(np.uint8), "RGB")
    reduced = np.asarray(flat.quantize(COLOURS, method=Image.MEDIANCUT, dither=Image.NONE).convert("RGB"))
    plate = np.dstack([reduced[:SIZE[1], :SIZE[0]], np.where(glass, 0, 255).astype(np.uint8)])
    plate[bezel] = (16, 20, 22, 255)
    OUT.mkdir(parents=True, exist_ok=True)
    Image.fromarray(plate, "RGBA").save(OUT / "cockpit.png")

    left = int(round(cx)) - CELL[0] // 2
    upper = SIZE[1] - CELL[1]
    cell_h = CELL[1] + EXTRA
    sheet = Image.new("RGBA", (CELL[0] * len(frames), cell_h), (0, 0, 0, 0))
    for index, frame in enumerate(frames):
        coloured = np.dstack([reduced[:, SIZE[0] * (index + 1):SIZE[0] * (index + 2)], frame[..., 3]])
        cell = Image.fromarray(coloured, "RGBA").crop((left, upper, left + CELL[0], upper + cell_h))
        sheet.paste(cell, (index * CELL[0], 0))
    sheet.save(OUT / "wheel_hands_rot_sheet.png")

    # Road geometry read off the glass: the dashboard edge under the driver's line of sight, and a
    # horizon a little above the middle of the windshield so most of the glass shows road.
    column = np.nonzero(glass[:, int(round(cx))])[0]
    glass_top, dash = int(column.min()), int(column.max()) + 1
    horizon = glass_top + int((dash - glass_top) * 0.46)
    doc = {
        "schema_version": 3,
        "vehicle_id": "wasteland_suv",
        "mode": "car_fpv",
        "vp": [int(round(cx)), horizon],
        "vp_px": [round(cx, 2), float(horizon)],
        "horizon_y": horizon,
        "camera_height_m": 1.22,
        "focal_px": 160.0,
        "driver_offset_m": -0.4,
        "dash_y": dash,
        "hood_y": dash - 4,
        "has_wipers": False,
        "wheel_pos": [int(round(cx)), int(round(cy))],
        "wheel_radius_px": round(radius, 1),
        "wheel_angles": [-10.0, -5.0, 0.0, 5.0, 10.0],
        "wheel_hands_sheet": "wheel_hands_rot_sheet.png",
        "wheel_hands_pos": [left + CELL[0] // 2, upper + cell_h // 2],
        "wheel_hands_cell": [CELL[0], cell_h],
        "wheel_hands_frames": len(frames),
        "hands_style": "bare_car",
        "hands_angles": [-10.0, -5.0, 0.0, 5.0, 10.0],
        "dials": [],
        "draw_overlay_wheel": False,
        # The mirrors' glass is cut out of the plate; the player paints the view behind under it.
        "mirror_glass_keyed": True,
        **mirrors,
    }
    (OUT / "vehicle.json").write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    (OUT / "source.json").write_text(json.dumps({
        "origin": "ai_plate_pixelized",
        "source_url": "godot_pixel/asset_pipeline/gen_wasteland_cockpit.py",
        "inputs": ["wasteland_suv_cockpit_full.png", "wasteland_suv_cockpit_empty.png"],
        "license": "generated_internal",
    }, indent=2) + "\n", encoding="utf-8")
    print(f"wheel centre {cx:.0f},{cy:.0f} radius {radius:.0f}; glass {glass_top}..{dash}, horizon {horizon}")
    if review:
        # The plate alone, then the wheel hard left, straight and hard right on it.
        board = Image.new("RGB", (SIZE[0] * 2, SIZE[1] * 2), (90, 140, 200))
        bare = Image.fromarray(plate, "RGBA")
        board.paste(bare, (0, 0), bare)
        for slot, index in enumerate((0, len(frames) // 2, len(frames) - 1), 1):
            both = bare.copy()
            both.alpha_composite(sheet.crop((CELL[0] * index, 0, CELL[0] * (index + 1), CELL[1])), (left, upper))
            board.paste(both, (SIZE[0] * (slot % 2), SIZE[1] * (slot // 2)), both)
        board.resize((SIZE[0] * 4, SIZE[1] * 4), Image.NEAREST).save(review)
    return OUT


# Roughly where each mirror's glass is on the 320x180 plate (x, y, w, h); mirror_glass finds its outline.
MIRRORS = {
    "rearview_mirror_rect": [181, 32, 51, 13],
    "left_mirror_rect": [2, 84, 17, 40],
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--review", type=Path)
    args = parser.parse_args()
    build(args.review)


if __name__ == "__main__":
    main()
