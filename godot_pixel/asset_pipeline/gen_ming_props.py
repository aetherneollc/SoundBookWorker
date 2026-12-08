#!/usr/bin/env python3
"""Author the late-Ming pixel props: a wooden cheval de frise, an iron brazier, the bar of a city gate.

Pixels are binary alpha and snapped to the character palette so qc_prop passes.
The 1px contour is the palette outline #1a1024. Wood, iron, and flame ramps are
the closest character-palette cousins of the Ming night bronze and lantern ramps.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

PIPELINE = Path(__file__).resolve().parent
ROOT = PIPELINE.parent
LIBRARY = ROOT / "library" / "props"
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from qc_pixels import qc_prop  # noqa: E402

OUTLINE = (0x1A, 0x10, 0x24)
WOOD_DARK = (0x4E, 0x30, 0x18)
WOOD_MID = (0x6B, 0x3F, 0x22)
WOOD_LIGHT = (0x8D, 0x5A, 0x32)
WOOD_EDGE = (0xA8, 0x6B, 0x42)
ROPE = (0xC8, 0xAA, 0x78)
ROPE_HI = (0xEC, 0xD4, 0xA8)
IRON_DARK = (0x24, 0x1E, 0x2A)
IRON = (0x3A, 0x35, 0x44)
IRON_MID = (0x5C, 0x58, 0x66)
IRON_HI = (0x8E, 0x98, 0xA8)
IRON_RIM = (0xD0, 0xD5, 0xDE)
FIRE_DEEP = (0xA8, 0x28, 0x28)
FIRE_RED = (0xE0, 0x48, 0x48)
FIRE_EMBER = (0xC4, 0x5E, 0x14)
FIRE_ORANGE = (0xF2, 0x8C, 0x30)
FIRE_GOLD = (0xC4, 0x98, 0x20)
FIRE_TIP = (0xF2, 0xD2, 0x4A)
COAL = (0x0E, 0x0A, 0x14)

SOURCE_KEYS = (
    "origin", "provider", "model", "prompt", "seed", "cost_usd", "license",
    "author", "source_url", "input_hash", "created_at",
)


def _blank(width: int, height: int) -> np.ndarray:
    return np.zeros((height, width, 4), dtype=np.uint8)


def _put(buf: np.ndarray, x: int, y: int, rgb: tuple[int, int, int]) -> None:
    height, width = buf.shape[:2]
    if 0 <= x < width and 0 <= y < height:
        buf[y, x, 0] = rgb[0]
        buf[y, x, 1] = rgb[1]
        buf[y, x, 2] = rgb[2]
        buf[y, x, 3] = 255


def _wood(x: int, y: int) -> tuple[int, int, int]:
    band = (x + y * 2) % 6
    if band == 0:
        return WOOD_DARK
    if band == 1:
        return WOOD_LIGHT
    if (x + y) % 9 == 0:
        return WOOD_EDGE
    return WOOD_MID


def _stroke(buf: np.ndarray, x0: int, y0: int, x1: int, y1: int, radius: int, color_at) -> None:
    steps = max(abs(x1 - x0), abs(y1 - y0), 1)
    for index in range(steps + 1):
        mix = index / steps
        cx = int(round(x0 + (x1 - x0) * mix))
        cy = int(round(y0 + (y1 - y0) * mix))
        for oy in range(-radius, radius + 1):
            for ox in range(-radius, radius + 1):
                if max(abs(ox), abs(oy)) > radius:
                    continue
                if radius > 0 and abs(ox) == radius and abs(oy) == radius:
                    continue
                x, y = cx + ox, cy + oy
                color = color_at(x, y) if callable(color_at) else color_at
                _put(buf, x, y, color)


def _apply_outline(buf: np.ndarray) -> None:
    opaque = buf[..., 3] == 255
    # A pixel is an edge when any 4-neighbor is transparent or outside the cell.
    padded = np.pad(opaque, 1, constant_values=False)
    edge = opaque & ~(
        padded[:-2, 1:-1] & padded[2:, 1:-1] & padded[1:-1, :-2] & padded[1:-1, 2:]
    )
    buf[edge, 0] = OUTLINE[0]
    buf[edge, 1] = OUTLINE[1]
    buf[edge, 2] = OUTLINE[2]
    buf[edge, 3] = 255


def _spike(buf: np.ndarray, x: int, top: int, bottom: int) -> None:
    for y in range(top, bottom + 1):
        grown = y - top
        half = 0 if grown < 2 else 1 if grown < 5 else 2
        for dx in range(-half, half + 1):
            _put(buf, x + dx, y, _wood(x + dx, y))
        if half:
            _put(buf, x - half, y, WOOD_EDGE)
            _put(buf, x + half, y, WOOD_DARK)


def _rope(buf: np.ndarray, x: int, y: int) -> None:
    for oy, ox in ((0, 0), (0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (-1, -1), (1, -1), (-1, 1), (0, 2), (0, -2)):
        _put(buf, x + ox, y + oy, ROPE if (ox + oy) % 2 == 0 else ROPE_HI)
    _put(buf, x, y, ROPE_HI)


def _barricade(state: str) -> np.ndarray:
    """Side-view Ming cheval de frise (木拒马) with sharpened stakes and rope."""
    buf = _blank(36, 30)
    if state == "wrecked":
        _stroke(buf, 3, 24, 32, 27, 1, _wood)
        _stroke(buf, 5, 27, 30, 22, 1, _wood)
        _stroke(buf, 8, 26, 27, 28, 1, _wood)
        _spike(buf, 14, 20, 26)
        for x, y in ((6, 21), (22, 19), (28, 20), (11, 18), (19, 22)):
            _put(buf, x, y, WOOD_LIGHT)
            _put(buf, x + 1, y, WOOD_DARK)
        _put(buf, 18, 29, WOOD_DARK)
        _put(buf, 17, 29, WOOD_MID)
        _put(buf, 19, 29, WOOD_MID)
        _apply_outline(buf)
        return buf

    _stroke(buf, 3, 27, 32, 27, 1, _wood)
    _stroke(buf, 4, 24, 31, 10, 1, _wood)
    _stroke(buf, 5, 11, 32, 25, 1, _wood)
    tops = (3, 5, 4, 6)
    stakes = (8, 15, 22, 29)
    for index, (x, top) in enumerate(zip(stakes, tops)):
        bottom = 26
        if state == "damaged" and index == 3:
            top, bottom = 16, 26
        _spike(buf, x, top, bottom)
    if state == "damaged":
        # Open a splinter gap in the rising beam, then scatter chips.
        for y in range(12, 18):
            for x in range(22, 27):
                if buf[y, x, 3] and (x + y) % 2 == 0:
                    buf[y, x] = (0, 0, 0, 0)
        for x, y in ((23, 11), (26, 13), (21, 16), (27, 15), (24, 18)):
            _put(buf, x, y, WOOD_EDGE if y % 2 else WOOD_DARK)
    _rope(buf, 18, 17)
    _rope(buf, 16, 19)
    _put(buf, 18, 29, WOOD_DARK)
    _put(buf, 17, 29, WOOD_MID)
    _put(buf, 19, 29, WOOD_MID)
    _apply_outline(buf)
    return buf


def _iron(x: int, y: int) -> tuple[int, int, int]:
    if y % 4 == 0:
        return IRON_DARK
    if x % 5 == 0:
        return IRON_MID
    return IRON


def _bowl(buf: np.ndarray, shift: int, drop: int) -> None:
    rim_y = 16 + drop
    for x in range(5 + shift, 19 + shift):
        _put(buf, x, rim_y, IRON_RIM if 7 + shift <= x <= 16 + shift else IRON_HI)
        _put(buf, x, rim_y + 1, IRON_HI if x % 2 == 0 else IRON_MID)
    for y in range(rim_y + 2, 23 + drop):
        inset = (y - (rim_y + 2)) // 2
        for x in range(6 + shift + inset, 18 + shift - inset):
            _put(buf, x, y, _iron(x, y))
        _put(buf, 6 + shift + inset, y, IRON_HI)
    # Three short legs. The center leg lands on the foot anchor.
    for x in (7 + shift, 12, 16 + shift):
        for y in range(22 + drop, 30):
            _put(buf, x, y, IRON_DARK if y > 26 else IRON)
            if x != 12:
                _put(buf, x + 1, y, IRON_MID)
    _put(buf, 12, 29, IRON_DARK)
    for x, y in ((8 + shift, rim_y + 1), (15 + shift, rim_y + 1)):
        _put(buf, x, y, IRON_RIM)


def _coals(buf: np.ndarray, y: int, x0: int, x1: int) -> None:
    for x in range(x0, x1 + 1):
        color = FIRE_DEEP if x % 2 == 0 else COAL
        if x % 3 == 0:
            color = FIRE_EMBER
        _put(buf, x, y, color)
        if x % 2 == 0:
            _put(buf, x, y - 1, FIRE_RED if x % 4 else FIRE_EMBER)


def _flame(buf: np.ndarray, frame: int) -> None:
    if frame == 0:
        columns = {
            4: (12,),
            5: (11, 12, 13),
            6: (11, 12, 13),
            7: (10, 11, 12, 13, 14),
            8: (10, 11, 12, 13, 14),
            9: (9, 10, 11, 12, 13, 14, 15),
            10: (9, 10, 11, 12, 13, 14),
            11: (9, 10, 11, 12, 13, 14, 15),
            12: (8, 9, 10, 11, 12, 13, 14, 15),
            13: (8, 9, 10, 11, 12, 13, 14, 15, 16),
            14: (8, 9, 10, 11, 12, 13, 14, 15),
            15: (7, 8, 9, 10, 11, 12, 13, 14, 15, 16),
        }
    else:
        columns = {
            6: (10, 11),
            7: (9, 10, 11, 12),
            8: (9, 10, 11, 12, 13),
            9: (8, 9, 10, 11, 12, 13),
            10: (8, 9, 10, 11, 12, 13, 14),
            11: (8, 9, 10, 11, 12, 13, 14),
            12: (7, 8, 9, 10, 11, 12, 13, 14, 15),
            13: (8, 9, 10, 11, 12, 13, 14, 15),
            14: (8, 9, 10, 11, 12, 13, 14, 15, 16),
            15: (7, 8, 9, 10, 11, 12, 13, 14, 15, 16),
        }
    for y, xs in columns.items():
        span = max(columns) - min(columns)
        heat = (y - min(columns)) / max(1, span)
        for x in xs:
            if heat < 0.25:
                color = FIRE_TIP if x == xs[len(xs) // 2] else FIRE_GOLD
            elif heat < 0.55:
                color = FIRE_ORANGE if (x + y + frame) % 2 == 0 else FIRE_GOLD
            elif heat < 0.8:
                color = FIRE_EMBER if (x + frame) % 2 == 0 else FIRE_ORANGE
            else:
                color = FIRE_RED if (x + y) % 2 == 0 else FIRE_DEEP
            _put(buf, x, y, color)


def _brazier(state: str, frame: int = 0) -> np.ndarray:
    """Side-view Ming wall brazier (城头铁火盆)."""
    buf = _blank(24, 30)
    if state == "wrecked":
        for y in range(22, 28):
            half = 2 if y in (22, 27) else 0
            for x in range(3 + half, 17 - half):
                _put(buf, x, y, _iron(x, y))
        for y in range(23, 27):
            _put(buf, 16, y, IRON_DARK)
            _put(buf, 17, y, COAL)
        for x, y, color in (
            (18, 26, FIRE_EMBER), (20, 27, FIRE_DEEP), (19, 28, FIRE_RED),
            (21, 28, FIRE_GOLD), (15, 28, FIRE_EMBER),
        ):
            _put(buf, x, y, color)
        _stroke(buf, 4, 27, 8, 29, 0, IRON_MID)
        _put(buf, 12, 29, IRON_DARK)
        _put(buf, 11, 29, IRON)
        _put(buf, 13, 29, IRON)
        _apply_outline(buf)
        return buf

    shift = 2 if state == "damaged" else 0
    drop = 1 if state == "damaged" else 0
    _bowl(buf, shift, drop)
    _coals(buf, 18 + drop, 8 + shift, 15 + shift)
    if state == "default":
        _flame(buf, frame)
    else:
        _put(buf, 12, 15, FIRE_EMBER)
        _put(buf, 13, 15, FIRE_DEEP)
        _put(buf, 11, 14, FIRE_RED)
        _put(buf, 14, 13, IRON_MID)
        _put(buf, 13, 12, IRON_HI)
        # A crack down the tilted bowl.
        for y, x in ((19, 14), (20, 15), (21, 15), (22, 16)):
            _put(buf, x, y, IRON_RIM)
    _apply_outline(buf)
    return buf


def _compose(cells: dict[tuple[int, int], np.ndarray], cols: int, rows: int, cell: tuple[int, int]) -> np.ndarray:
    cell_w, cell_h = cell
    sheet = _blank(cols * cell_w, rows * cell_h)
    for (col, row), tile in cells.items():
        y, x = row * cell_h, col * cell_w
        sheet[y:y + cell_h, x:x + cell_w] = tile
    return sheet


def _source(prop_id: str, prompt: str, png_bytes: bytes) -> dict:
    return {
        "origin": "procedural_pixel",
        "provider": "gen_ming_props",
        "model": "authored_pixel",
        "prompt": prompt,
        "seed": 1644,
        "cost_usd": 0.0,
        "license": "CC0-1.0",
        "author": "soundbook_pipeline",
        "source_url": "godot_pixel/asset_pipeline/gen_ming_props.py",
        "input_hash": hashlib.sha256(png_bytes).hexdigest(),
        "created_at": "2026-12-07T00:00:00Z",
    }


def _write_prop(prop_id: str, meta: dict, sheet: np.ndarray, prompt: str) -> Path:
    folder = LIBRARY / prop_id
    folder.mkdir(parents=True, exist_ok=True)
    image = Image.fromarray(sheet, "RGBA")
    image_path = folder / "sheet.png"
    image.save(image_path)
    png_bytes = image_path.read_bytes()
    (folder / "prop.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    source = _source(prop_id, prompt, png_bytes)
    missing = [key for key in SOURCE_KEYS if key not in source]
    if missing:
        raise RuntimeError(f"source.json missing {missing}")
    (folder / "source.json").write_text(json.dumps(source, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    result = qc_prop(folder)
    if not result["ok"]:
        raise RuntimeError(f"{prop_id} failed qc_prop: {result['issues']}")
    return folder


def build_barricade() -> Path:
    cell = (36, 30)
    sheet = _compose(
        {(0, 0): _barricade("default"), (0, 1): _barricade("damaged"), (0, 2): _barricade("wrecked")},
        1, 3, cell,
    )
    meta = {
        "schema_version": 1,
        "prop_id": "ming_wooden_barricade",
        "title": "明代木拒马",
        "role": "prop",
        "era": "ming_1644",
        "world": "ming",
        "style_tier": "production_v2",
        "allowed_roles": ["cover", "obstacle", "destructible"],
        "deprecated": False,
        "tags": ["明代", "拒马", "鹿砦", "城防"],
        "cell": [36, 30],
        "foot": [18, 29],
        "shadow_w": 26,
        "holdable": False,
        "states": {
            "default": {"row": 0, "frames": 1, "fps": 1, "loop": False},
            "damaged": {"row": 1, "frames": 1, "fps": 1, "loop": False},
            "wrecked": {"row": 2, "frames": 1, "fps": 1, "loop": False},
        },
    }
    return _write_prop(
        "ming_wooden_barricade",
        meta,
        sheet,
        "late Ming wooden cheval de frise, sharpened stakes, rope lashings, night pixel art",
    )


def build_brazier() -> Path:
    cell = (24, 30)
    sheet = _compose(
        {
            (0, 0): _brazier("default", 0),
            (1, 0): _brazier("default", 1),
            (0, 1): _brazier("damaged"),
            (0, 2): _brazier("wrecked"),
        },
        2, 3, cell,
    )
    meta = {
        "schema_version": 1,
        "prop_id": "ming_fire_brazier",
        "title": "明代城头铁火盆",
        "role": "prop",
        "era": "ming_1644",
        "world": "ming",
        "style_tier": "production_v2",
        "allowed_roles": ["light_source", "destructible", "prop"],
        "deprecated": False,
        "tags": ["明代", "火盆", "城头"],
        "cell": [24, 30],
        "foot": [12, 29],
        "shadow_w": 16,
        "holdable": False,
        "states": {
            "default": {"row": 0, "frames": 2, "fps": 8, "loop": True},
            "damaged": {"row": 1, "frames": 1, "fps": 1, "loop": False},
            "wrecked": {"row": 2, "frames": 1, "fps": 1, "loop": False},
        },
    }
    return _write_prop(
        "ming_fire_brazier",
        meta,
        sheet,
        "late Ming iron fire brazier on a city wall, animated flame, night pixel art",
    )


GATE_BAR_CELL = (64, 46)
GATE_BAR_UP = 26          # px above the threshold at which the bar lies across the doors


def _gate_bar(state: str) -> np.ndarray:
    """The bar of a city gate. The cell's foot is the middle of the threshold.

    default  across the doors in its two iron brackets, lashed with rope where it had snapped
    fallen   snapped in two on the ground in front of the doors, one half propped on the other
    taken    picked up: the splinters it left
    """
    width, height = GATE_BAR_CELL
    buf = _blank(width, height)
    ground = height - 1
    if state == "default":
        y = ground - GATE_BAR_UP
        for x in range(2, width - 2):
            for dy in range(-3, 4):
                _put(buf, x, y + dy, WOOD_EDGE if dy == -3 else WOOD_DARK if dy == 3 else _wood(x, y + dy))
        for bracket in (8, width - 9):                       # the iron staples on the door leaves
            for dy in range(-5, 7):
                for dx in (-3, -2, -1, 0, 1, 2, 3):
                    if abs(dx) >= 2 or dy in (-5, 6):
                        _put(buf, bracket + dx, y + dy, IRON_HI if dx == -3 or dy == -5 else IRON_MID)
        middle = width // 2
        for dx in range(-3, 4):                              # where it broke: bound round and round
            for dy in range(-4, 5):
                _put(buf, middle + dx, y + dy, ROPE_HI if (dx + dy) % 2 == 0 else ROPE)
        _apply_outline(buf)
        return buf
    if state == "fallen":
        for x in range(5, 31):                               # one half flat on the stones
            for dy in range(0, 6):
                _put(buf, x, ground - 1 - dy, WOOD_EDGE if dy == 5 else WOOD_DARK if dy == 0 else _wood(x, ground - dy))
        _stroke(buf, 30, ground - 6, 55, ground - 14, 3, _wood)      # the other propped across its end
        for x, y in ((31, ground - 5), (32, ground - 7), (30, ground - 6), (56, ground - 14), (57, ground - 12)):
            _put(buf, x, y, WOOD_EDGE)                       # splintered ends
        _apply_outline(buf)
        for x, y in ((36, ground), (40, ground - 1), (27, ground), (59, ground)):
            _put(buf, x, y, WOOD_LIGHT)                      # chips
        return buf
    for x, y in ((36, ground), (40, ground - 1), (27, ground), (59, ground), (18, ground), (45, ground)):
        _put(buf, x, y, WOOD_LIGHT)
        _put(buf, x + 1, y, WOOD_DARK)
    return buf


def build_gate_bar() -> Path:
    states = ("default", "fallen", "taken")
    sheet = _compose({(0, row): _gate_bar(state) for row, state in enumerate(states)}, 1, len(states), GATE_BAR_CELL)
    meta = {
        "schema_version": 1,
        "prop_id": "ming_gate_bar",
        "title": "城门门闩",
        "role": "prop",
        "era": "ming_1644",
        "world": "ming",
        "style_tier": "production_v2",
        "allowed_roles": ["prop"],
        "deprecated": False,
        "tags": ["明代", "门闩", "城门", "城防"],
        "cell": list(GATE_BAR_CELL),
        "foot": [GATE_BAR_CELL[0] // 2, GATE_BAR_CELL[1] - 1],
        "shadow_w": 0,
        "holdable": False,
        # Stands at the foot of the wall, on the gate's threshold, not on the lane people walk.
        "stands": "back",
        # What each state is, in the words the panel shows its writer.
        "state_titles": {"default": "横在门上（门已闩好）", "fallen": "断在门前的地上", "taken": "被人拿在手里"},
        "states": {state: {"row": row, "frames": 1, "fps": 1, "loop": False} for row, state in enumerate(states)},
    }
    return _write_prop(
        "ming_gate_bar",
        meta,
        sheet,
        "the wooden bar of a late Ming city gate: across the doors, snapped on the ground, taken up; night pixel art",
    )


def main() -> int:
    for folder in (build_barricade(), build_brazier(), build_gate_bar()):
        print(f"wrote {folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
