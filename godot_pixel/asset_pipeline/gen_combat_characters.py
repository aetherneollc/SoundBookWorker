#!/usr/bin/env python3
"""Generate modular layered 72x96 combat characters and weapon/vehicle props."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from pixelize import add_outline, load_palette, quantize  # noqa: E402

ROOT = PIPELINE.parent
LIBRARY = ROOT / "library"
CHAR_SPEC_DIR = ROOT / "characters"
CREATED_AT = "2026-12-04T00:00:00Z"

CELL_W = 72
CELL_H = 96
FOOT_X = 36
FOOT_Y = 95

CHARACTER_SPECS = {
    "ming_soldier": {
        "char_id": "ming_soldier",
        "title": "明末边军",
        "theme": "ming",
        "persona": {"age": "adult", "gender": "m", "build": "regular"},
        "skin": "tan",
        "hair": "black",
        "outfit": "ming_armor",
        "headgear": "bamboo_helmet",
        "primary": "red",
        "secondary": "silver",
        "trim": "gold",
        "weapon": "ming_saber",
    },
    "ming_raider": {
        "char_id": "ming_raider",
        "title": "披甲敌卒",
        "theme": "ming",
        "persona": {"age": "adult", "gender": "m", "build": "heavy"},
        "skin": "tan",
        "hair": "black",
        "outfit": "heavy_brigandine",
        "headgear": "iron_helm",
        "primary": "navy",
        "secondary": "gray",
        "trim": "bronze",
        "weapon": "ming_saber",
    },
    "apoc_survivor": {
        "char_id": "apoc_survivor",
        "title": "废土幸存者",
        "theme": "apocalypse",
        "persona": {"age": "adult", "gender": "m", "build": "regular"},
        "skin": "light",
        "hair": "brown",
        "outfit": "tactical_coat",
        "headgear": "goggles",
        "primary": "olive",
        "secondary": "gray",
        "trim": "orange",
        "weapon": "assault_rifle",
    },
    "apoc_raider": {
        "char_id": "apoc_raider",
        "title": "废土掠夺者",
        "theme": "apocalypse",
        "persona": {"age": "adult", "gender": "m", "build": "heavy"},
        "skin": "tan",
        "hair": "black",
        "outfit": "raider_vest",
        "headgear": "gas_mask",
        "primary": "brown",
        "secondary": "black",
        "trim": "red",
        "weapon": "assault_rifle",
    },
    "raincoat_biker": {
        "char_id": "raincoat_biker",
        "title": "雨衣机车手",
        "theme": "urban",
        "persona": {"age": "adult", "gender": "f", "build": "slim"},
        "skin": "light",
        "hair": "black",
        "outfit": "moto_jacket",
        "headgear": "none",
        "primary": "yellow",
        "secondary": "navy",
        "trim": "white",
        "weapon": "assault_rifle",
    },
}

ACTION_DEFS = [
    ("idle", 4, 4, True, None),
    ("walk", 6, 8, True, 5),
    ("reach", 3, 6, False, None),
    ("use", 3, 6, False, None),
    ("react", 3, 8, False, None),
    ("sit", 2, 2, True, None),
    ("run", 6, 12, True, 8),
    ("aim", 2, 6, False, None),
    ("shoot", 4, 12, True, None),
    ("slash", 5, 12, False, None),
    ("hit", 3, 12, False, None),
    ("die", 5, 10, False, None),
    ("ride", 4, 8, True, 8),
]


def _ramp(palette, key: str) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    ramps = palette.ramps
    if key == "bronze":
        return tuple(ramps["brown"][0]), tuple(ramps["brown"][1])
    if key in ramps and len(ramps[key]) >= 2:
        return tuple(ramps[key][0]), tuple(ramps[key][1])
    return (0x90, 0x8C, 0x98), (0x5C, 0x58, 0x66)


def _draw_rect(arr: np.ndarray, x0: int, y0: int, x1: int, y1: int, rgb: tuple[int, int, int]) -> None:
    h, w = arr.shape[:2]
    ax0, ay0 = max(0, x0), max(0, y0)
    ax1, ay1 = min(w, x1), min(h, y1)
    if ax1 > ax0 and ay1 > ay0:
        arr[ay0:ay1, ax0:ax1, :3] = rgb
        arr[ay0:ay1, ax0:ax1, 3] = 255


def _draw_ellipse(arr: np.ndarray, cx: int, cy: int, rx: float, ry: float, rgb: tuple[int, int, int]) -> None:
    h, w = arr.shape[:2]
    ys, xs = np.ogrid[:h, :w]
    mask = ((xs - cx) / max(1.0, rx)) ** 2 + ((ys - cy) / max(1.0, ry)) ** 2 <= 1.0
    arr[mask, :3] = rgb
    arr[mask, 3] = 255


def _render_pose(
    spec: dict,
    palette,
    action: str,
    view: str,
    frame: int,
) -> tuple[Image.Image, tuple[int, int]]:
    """Render one 72x96 character frame with 1px dark outline and guaranteed hand anchor."""
    arr = np.zeros((CELL_H, CELL_W, 4), dtype=np.uint8)
    outline_rgb = palette.role("outline")[:3]
    skin_hi, skin_lo = _ramp(palette, f"skin_{spec['skin']}")
    hair_hi, hair_lo = _ramp(palette, spec["hair"])
    pri_hi, pri_lo = _ramp(palette, spec["primary"])
    sec_hi, sec_lo = _ramp(palette, spec["secondary"])
    trim_hi, trim_lo = _ramp(palette, spec["trim"])
    boot_hi, boot_lo = _ramp(palette, "black")
    pupil_rgb = palette.role("pupil")[:3]
    sclera_rgb = palette.role("sclera")[:3]
    heavy = spec["persona"]["build"] == "heavy"

    # Compute pose kinematics
    bob = 0
    lean_x = 0
    stride = 0
    arm_lift = 0
    arm_fwd = 0
    collapse = 0

    if action == "idle":
        bob = 1 if frame in (1, 2) else 0
    elif action == "walk":
        bob = -1 if frame in (1, 4) else 0
        stride = (-5, -2, 2, 5, 2, -2)[frame % 6]
        arm_fwd = -stride
    elif action == "run":
        bob = -2 if frame in (1, 4) else (1 if frame in (2, 5) else 0)
        lean_x = 3 if view == "side" else 0
        stride = (-8, -3, 4, 8, 3, -4)[frame % 6]
        arm_fwd = -stride + 2
    elif action == "aim":
        lean_x = 1 if view == "side" else 0
        arm_fwd = 8
        arm_lift = -4
    elif action == "shoot":
        recoil = (-2, 1, 0, -1)[frame % 4]
        lean_x = recoil if view == "side" else 0
        arm_fwd = 9 + recoil
        arm_lift = -4
        bob = 1 if frame == 0 else 0
    elif action == "slash":
        # Windup -> wide strike -> follow-through
        lean_x = (-3, 0, 5, 4, 1)[frame % 5] if view == "side" else 0
        arm_lift = (-10, -6, 2, 6, 2)[frame % 5]
        arm_fwd = (-4, 4, 12, 10, 4)[frame % 5]
        stride = (-2, 0, 5, 4, 1)[frame % 5]
    elif action == "hit":
        lean_x = (-4, -3, -1)[frame % 3] if view == "side" else 0
        bob = (1, 2, 0)[frame % 3]
        arm_lift = -4
    elif action == "die":
        collapse = (0, 8, 22, 40, 52)[min(4, frame)]
        lean_x = (-2, -5, -9, -12, -14)[min(4, frame)]
    elif action == "sit" or action == "ride":
        bob = 8
        lean_x = 3 if (action == "ride" and view == "side") else 0
        arm_fwd = 7 if action == "ride" else 3
        arm_lift = -2 if action == "ride" else 1
    elif action in ("reach", "use"):
        arm_fwd = (3, 7, 5)[frame % 3]
        arm_lift = (-2, -4, -3)[frame % 3]
    elif action == "react":
        bob = (-2, -1, 0)[frame % 3]
        arm_lift = (-5, -3, -1)[frame % 3]

    # Base vertical anchor (total standing height ~90px, feet resting on y=94 inside 1px outline at y=95)
    cx = FOOT_X + lean_x
    hip_y = 66 + bob + (collapse // 2)
    torso_top = 41 + bob + collapse
    head_cy = 23 + bob + collapse

    if collapse >= 40:
        # Fallen horizontal silhouette resting at FOOT_Y - 1
        ground_y = FOOT_Y - 1
        _draw_rect(arr, 12, ground_y - 11, 56, ground_y + 1, pri_lo)
        _draw_rect(arr, 14, ground_y - 10, 42, ground_y - 2, pri_hi)
        _draw_ellipse(arr, 18, ground_y - 8, 9, 7, skin_hi)
        _draw_ellipse(arr, 17, ground_y - 11, 9, 4, hair_lo)
        _draw_rect(arr, 50, ground_y - 9, 60, ground_y + 1, boot_lo)
        hand_pt = (38, ground_y - 5)
    else:
        # 1. Legs & Boots (anchored so bottom pixel before outline touches y=94 -> outline at y=95)
        leg_h = max(6, FOOT_Y - 1 - hip_y)
        if view == "side":
            # Back leg
            bx = cx - stride // 2 - 2
            _draw_rect(arr, bx - 3, hip_y, bx + 3, FOOT_Y - 3, sec_lo)
            _draw_rect(arr, bx - 3, FOOT_Y - 6, bx + 5, FOOT_Y, boot_lo)
            # Front leg
            fx = cx + stride // 2 + 1
            _draw_rect(arr, fx - 3, hip_y, fx + 4, FOOT_Y - 3, sec_hi)
            _draw_rect(arr, fx - 3, FOOT_Y - 6, fx + 6, FOOT_Y, boot_hi)
        else:
            w_leg = 4 if heavy else 3
            _draw_rect(arr, cx - 7, hip_y, cx - 7 + w_leg * 2, FOOT_Y - 3, sec_hi)
            _draw_rect(arr, cx + 1, hip_y, cx + 1 + w_leg * 2, FOOT_Y - 3, sec_lo)
            _draw_rect(arr, cx - 8, FOOT_Y - 6, cx - 1, FOOT_Y, boot_hi)
            _draw_rect(arr, cx + 1, FOOT_Y - 6, cx + 8, FOOT_Y, boot_lo)

        # 2. Torso & Armor / Coat
        tw = (11 if heavy else 9) if view != "side" else (8 if heavy else 7)
        _draw_rect(arr, cx - tw, torso_top, cx + tw, hip_y + 3, pri_lo)
        _draw_rect(arr, cx - tw + 2, torso_top + 1, cx + tw - 1, hip_y + 1, pri_hi)
        # Belt & chest plate / trim
        _draw_rect(arr, cx - tw, hip_y - 3, cx + tw, hip_y, boot_lo)
        _draw_rect(arr, cx - 2, hip_y - 3, cx + 3, hip_y, trim_hi)
        if spec["outfit"] in ("ming_armor", "heavy_brigandine"):
            _draw_rect(arr, cx - tw + 2, torso_top + 3, cx + tw - 2, torso_top + 13, sec_hi)
            _draw_rect(arr, cx - tw + 3, torso_top + 5, cx + tw - 3, torso_top + 7, trim_hi)
            # Skirt plates
            _draw_rect(arr, cx - tw - 1, hip_y, cx + tw + 1, hip_y + 9, pri_lo)
            _draw_rect(arr, cx - tw + 1, hip_y + 1, cx + tw - 1, hip_y + 7, trim_lo)
        elif spec["outfit"] in ("tactical_coat", "moto_jacket"):
            # Coat hem & collar
            _draw_rect(arr, cx - tw - 1, hip_y, cx + tw + 1, hip_y + 11, pri_lo)
            _draw_rect(arr, cx - tw + 1, torso_top + 2, cx - tw + 4, hip_y + 8, trim_hi)
        elif spec["outfit"] == "raider_vest":
            _draw_rect(arr, cx - tw - 2, torso_top, cx - tw + 2, torso_top + 6, sec_hi)
            _draw_rect(arr, cx + tw - 2, torso_top, cx + tw + 2, torso_top + 6, trim_hi)

        # 3. Head & Face (Q-style ~26px head)
        head_rx = 11 if view != "side" else 10
        head_ry = 13
        _draw_ellipse(arr, cx, head_cy, head_rx, head_ry, skin_hi)
        _draw_ellipse(arr, cx + (1 if view == "side" else 0), head_cy + 4, head_rx - 1, head_ry - 4, skin_lo)
        _draw_ellipse(arr, cx, head_cy + 2, head_rx - 2, head_ry - 3, skin_hi)

        if view == "back":
            _draw_ellipse(arr, cx, head_cy - 1, head_rx, head_ry, hair_lo)
            _draw_ellipse(arr, cx, head_cy - 3, head_rx - 2, head_ry - 3, hair_hi)
        elif view == "side":
            _draw_ellipse(arr, cx - 3, head_cy - 4, head_rx - 1, head_ry - 3, hair_lo)
            _draw_rect(arr, cx - 9, head_cy - 12, cx + 6, head_cy - 5, hair_hi)
            # Expressive eye
            ex, ey = cx + 4, head_cy + 1
            _draw_rect(arr, ex - 1, ey - 2, ex + 3, ey + 3, sclera_rgb)
            _draw_rect(arr, ex + 1, ey - 1, ex + 3, ey + 2, pupil_rgb)
        else:
            _draw_ellipse(arr, cx, head_cy - 6, head_rx, 8, hair_lo)
            _draw_rect(arr, cx - 9, head_cy - 12, cx + 9, head_cy - 5, hair_hi)
            # Twin eyes
            for ex in (cx - 4, cx + 3):
                ey = head_cy + 1
                _draw_rect(arr, ex - 1, ey - 2, ex + 2, ey + 3, sclera_rgb)
                _draw_rect(arr, ex, ey - 1, ex + 2, ey + 2, pupil_rgb)

        # 4. Headgear
        hg = spec["headgear"]
        if hg == "bamboo_helmet":
            _draw_rect(arr, cx - 16, head_cy - 11, cx + 16, head_cy - 7, trim_hi)
            _draw_rect(arr, cx - 11, head_cy - 15, cx + 11, head_cy - 10, trim_lo)
            _draw_rect(arr, cx - 4, head_cy - 18, cx + 4, head_cy - 14, pri_hi)
        elif hg == "iron_helm":
            _draw_ellipse(arr, cx, head_cy - 8, 12, 7, sec_hi)
            _draw_rect(arr, cx - 12, head_cy - 7, cx + 12, head_cy - 4, trim_hi)
            _draw_rect(arr, cx - 2, head_cy - 18, cx + 2, head_cy - 13, pri_hi)
        elif hg == "goggles" and view != "back":
            _draw_rect(arr, cx - 9 if view == "front" else cx - 4, head_cy - 8, cx + 9, head_cy - 4, trim_hi)
            _draw_rect(arr, cx + 2 if view == "side" else cx - 6, head_cy - 7, cx + 7, head_cy - 5, sec_hi)
        elif hg == "gas_mask" and view != "back":
            mx = cx + 2 if view == "side" else cx
            _draw_rect(arr, mx - 5, head_cy + 2, mx + 6, head_cy + 10, sec_lo)
            _draw_rect(arr, mx - 3, head_cy + 4, mx + 4, head_cy + 8, trim_hi)

        # 5. Front Arm & Hand anchor
        sh_x = cx + (2 if view == "side" else 8)
        sh_y = torso_top + 4
        hx = clamp_int(sh_x + (arm_fwd if view == "side" else 2), 6, CELL_W - 7)
        hy = clamp_int(sh_y + 10 + arm_lift, 12, CELL_H - 6)
        _draw_rect(arr, min(sh_x, hx) - 2, min(sh_y, hy) - 2, max(sh_x, hx) + 3, max(sh_y, hy) + 3, pri_hi)
        _draw_rect(arr, hx - 2, hy - 2, hx + 3, hy + 3, skin_hi)
        hand_pt = (hx, hy)

    # Quantize & add strict 1px #1a1024 outline
    raw_img = Image.fromarray(arr, "RGBA")
    quantized = quantize(raw_img, palette, alpha_threshold=128)
    q_arr = np.asarray(quantized)
    indices = np.full((CELL_H, CELL_W), -1, dtype=np.int16)
    color_map = {c: i for i, c in enumerate(palette.colors)}
    ys, xs = np.nonzero(q_arr[..., 3] == 255)
    for y, x in zip(ys, xs):
        indices[y, x] = color_map[tuple(int(v) for v in q_arr[y, x, :3])]
    outlined = add_outline(indices, palette)

    # Re-compose with palette
    out = np.zeros((CELL_H, CELL_W, 4), dtype=np.uint8)
    out[..., :3] = outline_rgb
    mask = outlined >= 0
    out[mask, :3] = palette._rgb[outlined[mask]]
    out[mask, 3] = 255

    # Guarantee bottom opaque pixel rests strictly on FOOT_Y (row 95) for standing actions
    if collapse < 40:
        ys_out = np.nonzero(out[..., 3] == 255)[0]
        if len(ys_out):
            shift = FOOT_Y - int(ys_out.max())
            if shift != 0:
                shifted = np.zeros_like(out)
                shifted[..., :3] = outline_rgb
                for y in range(CELL_H):
                    sy = y - shift
                    if 0 <= sy < CELL_H:
                        shifted[y] = out[sy]
                out = shifted
                hand_pt = (hand_pt[0], clamp_int(hand_pt[1] + shift, 0, CELL_H - 1))

    # Guarantee hand anchor sits on an opaque pixel
    if out[hand_pt[1], hand_pt[0], 3] != 255:
        ys_o, xs_o = np.nonzero(out[..., 3] == 255)
        if len(ys_o):
            d2 = (xs_o - hand_pt[0]) ** 2 + (ys_o - hand_pt[1]) ** 2
            best = int(np.argmin(d2))
            hand_pt = (int(xs_o[best]), int(ys_o[best]))

    return Image.fromarray(out, "RGBA"), hand_pt


def clamp_int(v: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(v)))


def build_character(char_id: str, spec: dict, palette, out_root: Path) -> Path:
    folder = out_root / "characters" / char_id
    folder.mkdir(parents=True, exist_ok=True)
    CHAR_SPEC_DIR.mkdir(parents=True, exist_ok=True)

    max_frames = max(f for _, f, _, _, _ in ACTION_DEFS)
    total_rows = len(ACTION_DEFS) * 3
    sheet = Image.new("RGBA", (max_frames * CELL_W, total_rows * CELL_H), (0, 0, 0, 0))

    actions_doc: dict = {}
    row_cursor = 0
    for name, frames, fps, loop, stride_px in ACTION_DEFS:
        dirs_doc: dict = {}
        for view in ("front", "side", "back"):
            hands: list[list[int]] = []
            for f_idx in range(frames):
                tile, hand = _render_pose(spec, palette, name, view, f_idx)
                sheet.paste(tile, (f_idx * CELL_W, row_cursor * CELL_H))
                hands.append([int(hand[0]), int(hand[1])])
            dirs_doc[view] = {"row": row_cursor, "hand": hands}
            row_cursor += 1
        entry = {"frames": frames, "fps": fps, "loop": loop, "directions": dirs_doc}
        if stride_px is not None:
            entry["stride_px"] = stride_px
        actions_doc[name] = entry

    sheet_path = folder / "sheet.png"
    sheet.save(sheet_path)

    # Measure idle height
    idle_tile = np.asarray(sheet.crop((0, 0, CELL_W, CELL_H)))
    ys = np.nonzero(idle_tile[..., 3] == 255)[0]
    measured_h = int(ys.max() - ys.min() + 1)

    char_doc = {
        "schema_version": 1,
        "char_id": char_id,
        "title": spec["title"],
        "cell": [CELL_W, CELL_H],
        "foot": [FOOT_X, FOOT_Y],
        "shadow_w": 22,
        "height_px": measured_h,
        "persona": spec["persona"],
        "actions": actions_doc,
    }
    (folder / "character.json").write_text(json.dumps(char_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    digest = hashlib.sha256(sheet_path.read_bytes()).hexdigest()[:16]
    source_doc = {
        "origin": "modular_layered",
        "provider": "godot_pixel",
        "model": "gen_combat_characters",
        "prompt": f"{spec['theme']} {spec['outfit']} {spec['headgear']}",
        "seed": 1644,
        "cost_usd": 0.0,
        "license": "CC0-1.0",
        "author": "soundbook_pipeline",
        "source_url": "local://gen_combat_characters",
        "input_hash": digest,
        "created_at": CREATED_AT,
    }
    (folder / "source.json").write_text(json.dumps(source_doc, indent=2) + "\n", encoding="utf-8")
    (CHAR_SPEC_DIR / f"{char_id}.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return folder


def _finalize_prop(im: Image.Image, palette) -> Image.Image:
    q = quantize(im, palette, alpha_threshold=128)
    arr = np.asarray(q)
    color_map = {c: i for i, c in enumerate(palette.colors)}
    indices = np.full(arr.shape[:2], -1, dtype=np.int16)
    ys, xs = np.nonzero(arr[..., 3] == 255)
    for y, x in zip(ys, xs):
        indices[y, x] = color_map[tuple(int(v) for v in arr[y, x, :3])]
    outlined = add_outline(indices, palette)
    out = np.zeros((*arr.shape[:2], 4), dtype=np.uint8)
    out[..., :3] = palette.role("outline")[:3]
    mask = outlined >= 0
    out[mask, :3] = palette._rgb[outlined[mask]]
    out[mask, 3] = 255
    return Image.fromarray(out, "RGBA")


def _write_prop(folder: Path, prop_doc: dict, sheet: Image.Image, palette) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    final_sheet = _finalize_prop(sheet, palette)
    sheet_path = folder / "sheet.png"
    final_sheet.save(sheet_path)
    (folder / "prop.json").write_text(json.dumps(prop_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    source_doc = {
        "origin": "authored_prop",
        "provider": "godot_pixel",
        "model": "gen_combat_characters",
        "prompt": prop_doc["prop_id"],
        "seed": 1644,
        "cost_usd": 0.0,
        "license": "CC0-1.0",
        "author": "soundbook_pipeline",
        "source_url": "local://gen_combat_characters",
        "input_hash": hashlib.sha256(sheet_path.read_bytes()).hexdigest()[:16],
        "created_at": CREATED_AT,
    }
    (folder / "source.json").write_text(json.dumps(source_doc, indent=2) + "\n", encoding="utf-8")


def build_props(palette, out_root: Path) -> list[Path]:
    props_dir = out_root / "props"
    created: list[Path] = []

    # 1. assault_rifle (28x14, 2 states)
    sheet = Image.new("RGBA", (56, 28), (0, 0, 0, 0))
    for row, flare in ((0, False), (1, True)):
        for col in range(2):
            tile = Image.new("RGBA", (28, 14), (0, 0, 0, 0))
            d = ImageDraw.Draw(tile)
            d.rectangle((2, 5, 19, 8), fill=(58, 53, 68, 255))
            d.rectangle((14, 6, 25, 7), fill=(144, 140, 152, 255))
            d.rectangle((8, 9, 11, 12), fill=(36, 30, 42, 255))
            d.rectangle((13, 8, 15, 12), fill=(78, 48, 24, 255))
            if flare and col == 1:
                d.rectangle((24, 5, 26, 8), fill=(242, 210, 74, 255))
            sheet.paste(tile, (col * 28, row * 14))
    p_rifle = props_dir / "assault_rifle"
    _write_prop(p_rifle, {
        "schema_version": 1, "prop_id": "assault_rifle", "role": "weapon",
        "cell": [28, 14], "foot": [9, 10], "holdable": True,
        "states": {
            "default": {"row": 0, "frames": 1, "fps": 1, "loop": False},
            "fire": {"row": 1, "frames": 2, "fps": 12, "loop": True},
        },
    }, sheet, palette)
    created.append(p_rifle)

    # 2. ming_saber (28x18, default + swing)
    sheet = Image.new("RGBA", (56, 36), (0, 0, 0, 0))
    d0 = ImageDraw.Draw(sheet)
    d0.rectangle((3, 10, 9, 12), fill=(196, 152, 32, 255))
    d0.line((9, 11, 24, 5), fill=(208, 213, 222, 255), width=2)
    d0.rectangle((3, 26, 9, 28), fill=(196, 152, 32, 255))
    d0.line((9, 27, 25, 29), fill=(244, 240, 230, 255), width=2)
    p_saber = props_dir / "ming_saber"
    _write_prop(p_saber, {
        "schema_version": 1, "prop_id": "ming_saber", "role": "weapon",
        "cell": [28, 18], "foot": [5, 11], "holdable": True,
        "states": {
            "default": {"row": 0, "frames": 1, "fps": 1, "loop": False},
            "swing": {"row": 1, "frames": 2, "fps": 12, "loop": False},
        },
    }, sheet, palette)
    created.append(p_saber)

    # 3. matchlock_gun (30x12)
    sheet = Image.new("RGBA", (30, 12), (0, 0, 0, 0))
    d = ImageDraw.Draw(sheet)
    d.rectangle((2, 6, 14, 9), fill=(141, 90, 50, 255))
    d.rectangle((10, 4, 27, 6), fill=(144, 140, 152, 255))
    p_matchlock = props_dir / "matchlock_gun"
    _write_prop(p_matchlock, {
        "schema_version": 1, "prop_id": "matchlock_gun", "role": "weapon",
        "cell": [30, 12], "foot": [7, 8], "holdable": True,
        "states": {"default": {"row": 0, "frames": 1, "fps": 1, "loop": False}},
    }, sheet, palette)
    created.append(p_matchlock)

    # 4. explosive_barrel (20x26, 3 states)
    sheet = Image.new("RGBA", (20, 78), (0, 0, 0, 0))
    for row, body_rgb in ((0, (224, 72, 72, 255)), (1, (242, 140, 48, 255)), (2, (92, 88, 102, 255))):
        tile = Image.new("RGBA", (20, 26), (0, 0, 0, 0))
        d = ImageDraw.Draw(tile)
        top_y = 4 if row < 2 else 14
        d.rectangle((4, top_y, 15, 24), fill=body_rgb)
        d.rectangle((4, top_y + 3, 15, top_y + 5), fill=(242, 210, 74, 255))
        sheet.paste(tile, (0, row * 26))
    p_barrel = props_dir / "explosive_barrel"
    _write_prop(p_barrel, {
        "schema_version": 1, "prop_id": "explosive_barrel", "role": "prop",
        "cell": [20, 26], "foot": [10, 25], "shadow_w": 16,
        "states": {
            "default": {"row": 0, "frames": 1, "fps": 1, "loop": False},
            "damaged": {"row": 1, "frames": 1, "fps": 1, "loop": False},
            "wrecked": {"row": 2, "frames": 1, "fps": 1, "loop": False},
        },
    }, sheet, palette)
    created.append(p_barrel)

    # 5. sport_moto (64x36, vehicle matching user's reference silhouette)
    sheet = Image.new("RGBA", (64, 36), (0, 0, 0, 0))
    d = ImageDraw.Draw(sheet)
    # Wheels
    for wx in (14, 50):
        d.ellipse((wx - 8, 19, wx + 8, 34), fill=(36, 30, 42, 255))
        d.ellipse((wx - 4, 23, wx + 4, 30), fill=(224, 72, 72, 255))
    # Frame, tank & tail
    d.polygon([(10, 14), (24, 15), (42, 12), (52, 18), (44, 25), (20, 25)], fill=(58, 53, 68, 255))
    d.rectangle((28, 12, 42, 17), fill=(224, 72, 72, 255))
    d.rectangle((46, 13, 52, 16), fill=(126, 202, 242, 255))
    p_moto = props_dir / "sport_moto"
    _write_prop(p_moto, {
        "schema_version": 1, "prop_id": "sport_moto", "role": "vehicle",
        "cell": [64, 36], "foot": [32, 34], "shadow_w": 46,
        "seat_space": "cell", "seat": {"x": 26, "y": 17},
        "states": {"default": {"row": 0, "frames": 1, "fps": 1, "loop": False}},
    }, sheet, palette)
    created.append(p_moto)
    return created


def build_contact_sheet(char_dirs: list[Path], out_path: Path) -> Path:
    actions = ("walk", "run", "shoot", "slash", "hit", "die")
    scale = 3
    cols = len(actions)
    rows = len(char_dirs)
    cw, ch = CELL_W * scale, CELL_H * scale
    sheet = Image.new("RGBA", (cols * cw, rows * ch), (20, 24, 34, 255))
    for r, cdir in enumerate(char_dirs):
        meta = json.loads((cdir / "character.json").read_text(encoding="utf-8"))
        src = Image.open(cdir / "sheet.png").convert("RGBA")
        for c, act in enumerate(actions):
            spec = meta["actions"][act]
            row_idx = spec["directions"]["side"]["row"]
            col_idx = min(1, spec["frames"] - 1)
            tile = src.crop((col_idx * CELL_W, row_idx * CELL_H, (col_idx + 1) * CELL_W, (row_idx + 1) * CELL_H))
            vis = tile.resize((cw, ch), Image.Resampling.NEAREST)
            sheet.paste(vis, (c * cw, r * ch), vis)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)
    return out_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=LIBRARY)
    args = parser.parse_args()
    palette = load_palette("character")
    char_dirs = [build_character(cid, spec, palette, args.out) for cid, spec in CHARACTER_SPECS.items()]
    prop_dirs = build_props(palette, args.out)
    contact = build_contact_sheet(char_dirs[:3], ROOT / "output" / "stage2_characters_contact_sheet.png")
    print(json.dumps({
        "characters": [p.name for p in char_dirs],
        "props": [p.name for p in prop_dirs],
        "contact_sheet": str(contact),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
