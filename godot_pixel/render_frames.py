#!/usr/bin/env python3
"""Render the fixed pixel-story fixture to deterministic 320x180 PNG frames."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw


WIDTH, HEIGHT, FPS, FRAME_COUNT = 320, 180, 24, 240


def render_frame(frame: int) -> Image.Image:
    image = Image.new("RGBA", (WIDTH, HEIGHT), "#111b26")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 319, 111), fill="#1a2935")
    for x in range(0, WIDTH, 32):
        draw.rectangle((x, 26, x + 28, 27), fill="#273744")
        draw.rectangle((x + 4, 30, x + 5, 103), fill="#24313b")
    draw.rectangle((0, 105, 319, 116), fill="#24323a")
    draw.rectangle((0, 117, 319, 179), fill="#303238")
    for x in range(-4, 324, 24):
        draw.rectangle((x, 151, x + 13, 151), fill="#48454a")

    door_open = frame >= 157
    transferred = frame >= 100
    card_used = frame >= 156
    scale = 1.0 if frame < 80 else 1.25 if frame < 160 else 2.1
    target = (160, 90) if frame < 80 else (153, 94) if frame < 160 else (239, 86)

    layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    art = ImageDraw.Draw(layer)

    def box(rect: tuple[int, int, int, int], color: str) -> None:
        x1, y1, x2, y2 = rect
        points = [
            (round((x - target[0]) * scale + 160), round((y - target[1]) * scale + 90))
            for x, y in ((x1, y1), (x2, y2))
        ]
        art.rectangle((*points[0], *points[1]), fill=color)

    box((247, 43, 300, 116), "#0a1117")
    box((250, 46, 295, 116), "#283940" if door_open else "#4d5559")
    if door_open:
        box((256, 50, 286, 110), "#17272b")
        box((263, 53, 265, 104), "#607364")
    else:
        box((256, 52, 289, 55), "#687378")
        box((256, 60, 259, 107), "#667177")
        box((282, 78, 285, 82), "#e0bd70")
    box((235, 76, 243, 96), "#202b33")
    box((237, 79, 241, 82), "#74e39d" if door_open else "#e1bc62")
    if not card_used and frame >= 32 and (frame // 8) % 2 == 0:
        box((236, 70, 241, 72), "#e1bc62")

    def character(origin_x: int, coat: str, variant: int, walking: bool) -> None:
        bob = frame // 4 % 2 if 42 <= frame < 88 else 0
        x, y = origin_x, 123 - bob
        box((x + 5, y - 38, x + 17, y - 26), "#d1a27d")
        box((x + 4, y - 40, x + 18, y - 35), "#30323b")
        box((x + 3, y - 26, x + 20, y - 5), coat)
        box((x + 1, y - 24, x + 5, y - 10), "#6a91af" if variant == 0 else "#a66148")
        box((x + 19, y - 23, x + 23, y - 8), "#8db3d0" if variant == 0 else "#d08b65")
        step = 2 if walking and frame // 4 % 2 else 0
        box((x + 5, y - 5, x + 10, y + step), "#252936")
        box((x + 13, y - 5, x + 18, y + 2 - step), "#252936")
        if variant == 0 and not transferred:
            box((x + 22, y - 20, x + 33, y - 17), "#d1a27d")
        if variant == 1 and transferred:
            box((x - 7, y - 20, x + 4, y - 17), "#d1a27d")

    character(105, "#79a6c8", 0, 42 <= frame < 88)
    character(216 if frame >= 160 else 162 if transferred else 169, "#c47855", 1, False)
    if not card_used:
        card = (235, 85) if transferred else (137 + (frame // 10 % 3 if frame < 100 else 0), 101)
        box((card[0], card[1], card[0] + 7, card[1] + 5), "#9bc6d2")
        box((card[0] + 1, card[1] + 1, card[0] + 3, card[1] + 2), "#e5e0bd")

    image.alpha_composite(layer)
    draw = ImageDraw.Draw(image)
    draw.rectangle((20, 157, 300, 170), fill="#07090a")
    caption = "RADIO: HELP..." if frame < 75 else "ACCESS LOG: NO OCCUPANCY"
    if frame >= 144:
        caption = "THE CALL CAME FROM INSIDE."
    draw.text((25, 159), caption, fill="#f4ebcf")
    return image.convert("RGB")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("output/frames"))
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    samples: list[Image.Image] = []
    for frame_number in range(FRAME_COUNT):
        frame = render_frame(frame_number)
        frame.save(output / f"frame_{frame_number:08d}.png", optimize=False)
        if frame_number in (0, 40, 79, 80, 120, 159, 160, 200, 239):
            samples.append(frame.resize((640, 360), Image.Resampling.NEAREST))
    contact = Image.new("RGB", (640 * 3, 360 * 3), "#161b22")
    for index, sample in enumerate(samples):
        contact.paste(sample, ((index % 3) * 640, (index // 3) * 360))
    contact.save(output.parent / "contact-sheet.png")
    manifest = {
        "renderer": "offline-pillow-fallback",
        "godot_rendered": False,
        "fps": FPS,
        "frame_count": FRAME_COUNT,
        "width": WIDTH,
        "height": HEIGHT,
        "sequence": str(output),
        "contact_sheet": str(output.parent / "contact-sheet.png"),
    }
    (output.parent / "frame-sequence.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
