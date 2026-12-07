#!/usr/bin/env python3
"""Rear views for the road chase: the hero's SUV as the pursuer sees it, and the pursuer's bike.

    python asset_pipeline/gen_chase_targets.py [--review PNG]

Writes library/vehicles/chase/wasteland_suv_rear.png (drawn here, in the colours of the
wasteland_suv_side prop) and raider_moto_rear.png (the sport_moto chase sprite, so a car's
cockpit view can show that same bike ahead). drive_fpv draws either one as `lead_car`.
They live apart from vehicles/traffic, which is the fixed set of four civilian cars.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
CHASE = ROOT / "library" / "vehicles" / "chase"
MOTO_REAR = ROOT / "library" / "vehicles" / "sport_moto" / "rear.png"

W, H = 64, 58
LINE = (20, 14, 27)
BODY_HI = (235, 221, 162)
BODY = (208, 176, 95)
BODY_LOW = (188, 156, 89)
OLIVE = (124, 118, 61)
OLIVE_LOW = (87, 70, 39)
ROOF = (41, 47, 50)
ROOF_HI = (59, 72, 76)
GLASS = (62, 86, 96)
GLASS_HI = (80, 106, 110)
GLINT = (137, 150, 127)
TYRE = (22, 26, 30)
TREAD = (46, 61, 68)
STEEL = (58, 44, 40)
STEEL_HI = (124, 103, 92)
LAMP = (176, 52, 40)
LAMP_HI = (236, 120, 72)
PLATE = (192, 199, 185)
UNDER = (18, 14, 25)


def suv_rear() -> Image.Image:
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    def box(x0: int, y0: int, x1: int, y1: int, colour: tuple) -> None:
        d.rectangle([x0, y0, x1, y1], fill=colour + (255,))

    # wheels first, the body sits between them
    for x0 in (4, 48):
        box(x0, 40, x0 + 11, 56, TYRE)
        for y in range(42, 56, 3):
            box(x0 + 1, y, x0 + 10, y, TREAD)
    box(16, 44, 47, 51, UNDER)
    box(27, 45, 36, 51, STEEL)          # differential
    box(17, 47, 46, 47, STEEL)          # axle

    box(13, 2, 50, 3, TYRE)             # roof rack
    for x in (15, 26, 37, 48):
        box(x, 3, x, 4, TYRE)
    box(10, 5, 53, 8, ROOF)
    box(11, 5, 52, 5, ROOF_HI)

    box(9, 9, 54, 23, OLIVE)            # window band
    box(9, 9, 54, 9, BODY_LOW)
    box(14, 11, 49, 21, GLASS)
    for i in range(7):                  # a slanted reflection
        box(18 + i, 20 - i * 1, 19 + i, 20 - i * 1, GLASS_HI)
        box(24 + i, 20 - i * 1, 24 + i, 20 - i * 1, GLASS_HI)
    box(15, 11, 21, 11, GLINT)
    box(52, 10, 54, 23, OLIVE_LOW)

    box(8, 24, 55, 41, BODY)            # tailgate
    box(8, 24, 55, 24, BODY_HI)
    box(8, 37, 55, 41, BODY_LOW)
    box(53, 25, 55, 41, OLIVE)
    box(31, 25, 31, 41, BODY_LOW)       # door seam
    for x0 in (9, 51):                  # tail lamps
        box(x0, 26, x0 + 3, 33, LAMP)
        box(x0 + 1, 27, x0 + 2, 29, LAMP_HI)

    d.ellipse([22, 20, 42, 40], fill=TYRE + (255,))        # spare wheel
    d.ellipse([24, 22, 40, 38], outline=TREAD + (255,))
    d.ellipse([27, 25, 37, 35], fill=BODY_LOW + (255,))
    d.ellipse([29, 27, 35, 33], fill=OLIVE + (255,))
    box(31, 29, 33, 31, STEEL)

    box(6, 42, 57, 45, STEEL)           # bumper
    box(6, 42, 57, 42, STEEL_HI)
    box(27, 43, 36, 44, PLATE)

    # one-pixel outline around the whole silhouette
    mask = im.split()[3]
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    px, src = out.load(), mask.load()
    for y in range(H):
        for x in range(W):
            if src[x, y]:
                continue
            if any(0 <= x + dx < W and 0 <= y + dy < H and src[x + dx, y + dy]
                   for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))):
                px[x, y] = LINE + (255,)
    out.alpha_composite(im)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--review", help="also save a 6x preview of both sprites")
    args = parser.parse_args()
    CHASE.mkdir(parents=True, exist_ok=True)
    suv = suv_rear()
    suv.save(CHASE / "wasteland_suv_rear.png")
    moto = Image.open(MOTO_REAR).convert("RGBA")
    moto.save(CHASE / "raider_moto_rear.png")
    (CHASE / "source.json").write_text(json.dumps({
        "origin": "authored",
        "source_url": "godot_pixel/asset_pipeline/gen_chase_targets.py",
        "license": "generated_internal",
        "files": {
            "wasteland_suv_rear.png": "drawn procedurally to match props/wasteland_suv_side",
            "raider_moto_rear.png": "copy of vehicles/sport_moto/rear.png",
        },
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.review:
        sheet = Image.new("RGB", ((W + moto.width + 12) * 6, max(H, moto.height) * 6), (150, 104, 70))
        for x, sprite in ((4, suv), (W + 8, moto)):
            big = sprite.resize((sprite.width * 6, sprite.height * 6), Image.NEAREST)
            sheet.paste(big, (x * 6, sheet.height - big.height), big)
        sheet.save(args.review)
    print("wrote", CHASE / "wasteland_suv_rear.png", suv.size, "and raider_moto_rear.png", moto.size)


if __name__ == "__main__":
    main()
