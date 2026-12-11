"""Turn candidate chroma-keyed pose boards into fixed-anchor episode sprite sheets."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
CHARACTERS = ROOT / "library" / "characters"
REFERENCES = ROOT / "asset_pipeline" / "references" / "episode_repair"


def write_json(path: Path, body: dict) -> None:
    path.write_text(json.dumps(body, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def keyed_poses(path: Path, cols: int = 2, rows: int = 3) -> list[Image.Image]:
    board = Image.open(path).convert("RGB")
    poses = []
    for row in range(rows):
        for col in range(cols):
            area = (col * board.width // cols, row * board.height // rows,
                    (col + 1) * board.width // cols, (row + 1) * board.height // rows)
            pixels = np.asarray(board.crop(area), dtype=np.int16)
            red, green, blue = pixels.transpose(2, 0, 1)
            pink = (red > 136) & (blue > 93) & (np.minimum(red, blue) - green > 43)
            _, labels, stats, _ = cv2.connectedComponentsWithStats(np.uint8(~pink), connectivity=8)
            if len(stats) < 2:
                raise ValueError(f"missing foreground in {path.name} cell {row},{col}")
            mask = np.uint8(labels == 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))) * 255
            rgba = Image.fromarray(np.dstack((pixels.astype(np.uint8), mask)))
            bounds = rgba.getbbox()
            if bounds is None or bounds[3] - bounds[1] < board.height / rows * 0.55:
                raise ValueError(f"short or cropped pose in {path.name} cell {row},{col}")
            poses.append(rgba.crop(bounds))
    return poses


def fit(pose: Image.Image, cell: tuple[int, int], foot: tuple[int, int], height: int,
        *, dx: int = 0, dy: int = 0) -> Image.Image:
    width = round(pose.width * height / pose.height)
    art = pose.resize((width, height), Image.Resampling.LANCZOS)
    frame = Image.new("RGBA", cell)
    frame.alpha_composite(art, (foot[0] + dx - width // 2, foot[1] + dy - height + 1))
    return frame


def narrowed(pose: Image.Image, leg_width: float) -> Image.Image:
    """Close a contact pose toward passing while keeping the head and shoulders fixed."""
    src = np.asarray(pose)
    rows, cols = np.indices(src.shape[:2], dtype=np.float32)
    pivot = (pose.width - 1) / 2
    weight = np.clip((rows / pose.height - 0.42) / 0.48, 0, 1)
    factor = 1 - (1 - leg_width) * weight
    xs = (cols - pivot) / factor + pivot
    warped = cv2.remap(src, xs, rows, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
    return Image.fromarray(warped)


def action(row: int, count: int, fps: float, *, stride: float = 0) -> dict:
    entry = {"frames": count, "fps": fps, "loop": True,
             "directions": {name: {"row": row} for name in ("side", "front", "back")}}
    if stride:
        entry["stride_px"] = stride
    return entry


def build_ming(board: Path) -> None:
    poses = keyed_poses(board)
    for col, (asset_id, name, height) in enumerate(
        (("ming_courier_r2", "传令兵阿禾", 75), ("ming_ferryman_r2", "船夫老周", 72))
    ):
        idle, first, other = poses[col], poses[2 + col], poses[4 + col]
        cell, foot = (88, 88), (44, 82)
        walk = [first, narrowed(first, 0.72), idle, narrowed(other, 0.71),
                other, narrowed(other, 0.72), idle, narrowed(first, 0.71)]
        sheet = Image.new("RGBA", (cell[0] * 8, cell[1] * 2))
        sheet.alpha_composite(fit(idle, cell, foot, height), (0, 0))
        for column, pose in enumerate(walk):
            sheet.alpha_composite(fit(pose, cell, foot, height - int(column in (2, 6))),
                                  (column * cell[0], cell[1]))
        dest = CHARACTERS / asset_id
        dest.mkdir(parents=True, exist_ok=True)
        sheet.save(dest / "sheet.png")
        write_json(dest / "character.json", {
            "schema_version": 1, "char_id": asset_id, "name": name, "title": name,
            "world": "ming", "era": "ming_1644", "style_tier": "traced_v1",
            "tags": ["成人", "无武器", "南明"], "persona": {"age": "adult", "gender": "m"},
            "height_px": height, "body_height_px": height, "shadow_w": 15,
            "cell": cell, "foot": foot,
            "actions": {"idle": action(0, 1, 1), "talk": action(0, 1, 1),
                        "walk": action(1, 8, 10, stride=3.2)},
        })
        write_json(dest / "source.json", {
            "origin": "generated_internal", "provider": "OpenAI ImageGen", "license": "generated_internal",
            "source_url": f"godot_pixel/{board.relative_to(ROOT).as_posix()}",
            "source_sha256": hashlib.sha256(board.read_bytes()).hexdigest(),
            "transform": "six authored standing/contact poses; chroma key, consistent standing height, "
                         "fixed foot baseline and compressed passing positions",
        })


def _crouched_carry(base: Image.Image, case: Image.Image, bounds: tuple[int, int, int, int],
                    bottom: int) -> Image.Image:
    x0, top, x1, _ = bounds
    pixels = np.asarray(base, dtype=np.int16)
    red, green, blue, alpha = pixels.transpose(2, 0, 1)
    hand = (alpha > 64) & (red > 72) & (red - green > 7) & (green - blue > 8)
    hand[:top + (bottom - top) // 2] = False
    hand[bottom-8:] = False
    hand[:, :(x0 + x1) // 2] = False
    ys, xs = np.nonzero(hand)
    if not len(xs):
        return base
    front = xs >= xs.max() - 2
    grip_x, grip_y = round(np.median(xs[front])), round(np.median(ys[front]))
    result = base.copy()
    result.alpha_composite(case, (grip_x - 3, grip_y - 7))
    fingers = hand & (abs(np.indices(hand.shape)[0] - grip_y) <= 2)
    fingers &= abs(np.indices(hand.shape)[1] - grip_x) <= 4
    result_array = np.asarray(result).copy()
    result_array[fingers] = pixels[fingers]
    return Image.fromarray(result_array)


def _carry_composite(base: Image.Image, pose: Image.Image, case: Image.Image, bottom: int) -> Image.Image:
    """Retain the actor's face and timed feet while replacing the shoulders-to-hips pose."""
    bounds = base.getbbox()
    x0, top, x1, _ = bounds
    height = bottom - top + 1
    if height < 64:
        return _crouched_carry(base, case, bounds, bottom)
    model = np.asarray(base)
    shoulder = np.nonzero(model[top + 5:top + 12, :, 3] > 80)[1]
    cap = pose.resize((round(pose.width * height / pose.height), height), Image.Resampling.LANCZOS)
    hat = np.asarray(cap)
    image_head = np.nonzero(hat[5:12, :, 3] > 80)[1]
    center_x = round(np.median(shoulder)) if len(shoulder) else (x0 + x1) // 2
    source_x = round(np.median(image_head)) if len(image_head) else cap.width // 2
    art = Image.new("RGBA", base.size)
    art.alpha_composite(cap, (center_x - source_x, top))
    art_rgb = np.asarray(art).copy()
    yy, xx = np.indices(art_rgb.shape[:2])
    red, green, blue, opacity = art_rgb.astype(np.int16).transpose(2, 0, 1)
    jacket = (opacity > 0) & (xx >= center_x-7) & (xx <= center_x+4) & (red < 125)
    jacket &= (yy >= top+13) & (yy < top+48) & (red-green < 31) & (green-blue >= 2)
    art_rgb[jacket, 0] = np.clip(red[jacket] + 1, 0, 255)
    art_rgb[jacket, 1] = np.clip(green[jacket] + 20, 0, 255)
    art_rgb[jacket, 2] = np.clip(blue[jacket] - 3, 0, 255)
    # The source head stays in place. The torso, hands and box come from one pose.
    # A short blend at the hem preserves the original legs and contact frames.
    weight = np.clip((np.arange(base.height) - top - 13) / 3, 0, 1)
    weight *= np.clip((top + height * 0.66 - np.arange(base.height)) / 5, 0, 1)
    model_f = model.astype(np.float32) / 255
    art_f = art_rgb.astype(np.float32) / 255
    t = weight[:, None, None]
    opacity = (1 - t) * model_f[:, :, 3:] + t * art_f[:, :, 3:]
    rgb = (1 - t) * model_f[:, :, :3] * model_f[:, :, 3:] + t * art_f[:, :, :3] * art_f[:, :, 3:]
    rgb = np.divide(rgb, opacity, out=np.zeros_like(rgb), where=opacity > 0)
    return Image.fromarray(np.rint(np.concatenate((rgb, opacity), axis=2) * 255).astype(np.uint8))


def build_carry(board: Path) -> None:
    poses = keyed_poses(board)
    actor = CHARACTERS / "apoc_survivor_v3"
    meta = json.loads((actor / "character.json").read_text(encoding="utf-8"))
    width, height = meta["cell"]
    bottom = meta["foot"][1]
    source = Image.open(actor / "sheet.png").convert("RGBA")
    result = source.copy()
    image = Image.new("RGBA", (19, 12))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((1, 3, 17, 10), 2, fill="#786644", outline="#3d372d")
    draw.line((3, 4, 15, 4), fill="#a58955")
    draw.line((3, 6, 15, 6), fill="#4c483b")
    for x in (4, 13):
        draw.line((x, 5, x, 8), fill="#8d8c79")
    draw.line((7, 2, 11, 2), fill="#5b5441")
    for name in meta["carry_actions"]["wasteland_filter_case"]:
        spec = meta["actions"][name]
        row = spec["directions"]["side"]["row"]
        for index in range(spec["frames"]):
            x, y = index * width, row * height
            frame = source.crop((x, y, x + width, y + height))
            cargo_pose = poses[index % 2] if name == "talk" else poses[0]
            result.paste(_carry_composite(frame, cargo_pose, image, bottom), (x, y))
    result.save(actor / "variants" / "wasteland_filter_case.png", optimize=True)

    folder = ROOT / "library" / "props" / "wasteland_filter_case"
    folder.mkdir(parents=True, exist_ok=True)
    image.save(folder / "sheet.png")
    write_json(folder / "prop.json", {
        "schema_version": 1, "prop_id": "wasteland_filter_case", "title": "净水滤芯工具箱",
        "world": "apocalypse", "era": "post_apoc", "role": "prop", "holdable": True,
        "cell": [19, 12], "foot": [9, 10], "shadow_w": 12,
        "states": {"default": {"row": 0, "frames": 1, "fps": 1, "loop": False}},
    })
    write_json(folder / "source.json", {
        "origin": "generated_internal", "provider": "OpenAI ImageGen", "license": "generated_internal",
        "source_url": f"godot_pixel/{board.relative_to(ROOT).as_posix()}",
        "source_sha256": hashlib.sha256(board.read_bytes()).hexdigest(),
        "transform": "generated mutually occluding arms/case and original character head and locomotion; "
                     "matching ground shell authored from the carrying reference",
    })


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ming", action="store_true")
    parser.add_argument("--carry", action="store_true")
    args = parser.parse_args()
    if args.ming or not args.carry:
        build_ming(REFERENCES / "ming_support.png")
    if args.carry or not args.ming:
        build_carry(REFERENCES / "wasteland_carry.png")


if __name__ == "__main__":
    main()
