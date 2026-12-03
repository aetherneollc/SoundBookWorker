"""Build raincoat reaction cels from the approved, palette-indexed idle artwork."""

import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw


VIEWS = ("front", "side", "back")
POSES = {
    # Horizontal and vertical head displacement, in native sprite pixels.
    "react": ((-1, -1), (-3, -3), (-1, -2)),
    "sad": ((1, 1), (2, 3), (3, 5)),
}


def lower_eyes(idle, view):
    """Close the visible eye into a small angled lid on the final two cels."""
    if view == "back":
        return idle
    result = idle.copy()
    if view == "front":
        skin, lid = idle.getpixel((41, 17)), idle.getpixel((40, 16))
        result.putpixel((41, 16), skin)
        result.putpixel((41, 17), lid)
        result.putpixel((42, 17), lid)
    else:
        skin, lid = idle.getpixel((42, 17)), idle.getpixel((42, 15))
        result.putpixel((42, 15), skin)
        result.putpixel((41, 16), lid)
        result.putpixel((42, 16), lid)
    return result


def pose(idle, view, dx, dy):
    width, height = idle.size
    result = Image.new("RGBA", idle.size)
    source_rows = range(height)
    # Peak at the jaw and fade to the collar, leaving hands and boots planted.
    mapped_rows = [
        row + round(dy * min(1, max(0, (43 - row) / 22)))
        for row in source_rows
    ]
    for y in range(height):
        sy = min(source_rows, key=lambda row: (abs(mapped_rows[row] - y), abs(row - y)))
        strength = min(1, max(0, (43 - sy) / 23))
        offset = round(dx * strength) if view == "side" else 0
        strip = idle.crop((0, sy, width, sy + 1))
        result.paste(strip, (offset, y))
    return result


def author(pack):
    meta_path = pack / "character.json"
    data = json.loads(meta_path.read_text(encoding="utf-8"))
    actions = data["actions"]
    width, height = data["cell"]
    sheet_path = pack / "sheet.png"
    with Image.open(sheet_path) as source:
        sheet = source.convert("RGBA")

    def source_tile(action, view, frame=0):
        y = actions[action]["directions"][view]["row"] * height
        x = frame * width
        return sheet.crop((x, y, x + width, y + height))

    for action, displacements in POSES.items():
        spec = actions[action]
        spec.update(frames=len(displacements), fps=10 if action == "react" else 5, loop=False)
        for view in VIEWS:
            idle = source_tile("idle", view)
            variant = spec["directions"][view]
            hand = actions["idle"]["directions"][view]["hand"][0]
            variant["hand"] = [hand.copy() for _ in displacements]
            for index, (dx, dy) in enumerate(displacements):
                expression = lower_eyes(idle, view) if action == "sad" and index > 0 else idle
                tile = pose(expression, view, dx, dy)
                sheet.paste(tile, (index * width, variant["row"] * height))
        spec["hand"] = spec["directions"]["front"]["hand"]

    sheet.save(sheet_path)
    meta_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    zoom = 3
    row_height = height * zoom + 23
    preview_actions = ("idle", "walk", "reach", "use", "react", "sad")
    preview = Image.new("RGB", (len(VIEWS) * width * zoom, len(preview_actions) * row_height), (45, 52, 62))
    labels = ImageDraw.Draw(preview)
    for index, action in enumerate(preview_actions):
        frame = 1 if action == "react" else actions[action]["frames"] - 1
        for column, view in enumerate(VIEWS):
            tile = source_tile(action, view, frame).resize((width * zoom, height * zoom), Image.Resampling.NEAREST)
            x, y = column * width * zoom, index * row_height
            preview.paste(tile, (x, y), tile)
            labels.text((x + 6, y + height * zoom + 5), f"{action} / {view}", fill="white")
    preview.save(pack / "preview.png")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("character", type=Path)
    author(parser.parse_args().character)
