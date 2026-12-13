"""Turn candidate chroma-keyed pose boards into crisp, binary-alpha pixel sprite sheets."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

PIPELINE = Path(__file__).resolve().parent
ROOT = PIPELINE.parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from pixelize import Palette, _compose, _despeckle, _index_map, quantize  # noqa: E402

CHARACTERS = ROOT / "library" / "characters"
REFERENCES = ROOT / "asset_pipeline" / "references" / "episode_repair"
OUTLINE = (24, 18, 30)
CASE_COLORS = ("#3d372d", "#4c483b", "#5b5441", "#786644", "#8d8c79", "#a58955")


def write_json(path: Path, body: dict) -> None:
    path.write_text(json.dumps(body, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _backdrop_of(rgb: np.ndarray) -> np.ndarray:
    pad = min(8, max(2, min(rgb.shape[:2]) // 16))
    edge = np.concatenate([
        rgb[:pad].reshape(-1, 3),
        rgb[-pad:].reshape(-1, 3),
        rgb[:, :pad].reshape(-1, 3),
        rgb[:, -pad:].reshape(-1, 3),
    ])
    return np.median(edge.astype(np.float32), axis=0)


def _despill_and_key(crop_rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Extract binary foreground mask + despilled RGB without eating dark interior clothing."""
    rgb_f = crop_rgb.astype(np.float32)
    backdrop = _backdrop_of(crop_rgb)
    red, green, blue = crop_rgb.astype(np.int16).transpose(2, 0, 1)
    pink = (red > 136) & (blue > 93) & (np.minimum(red, blue) - green > 43)
    dist = np.sqrt(((rgb_f - backdrop) ** 2).sum(axis=-1))
    fg = (~pink) & (dist > 48.0)

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(np.uint8(fg), connectivity=8)
    if num_labels < 2:
        raise ValueError("missing foreground in pose board cell")
    largest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    solid = labels == largest

    # Close interior chroma-key holes inside dark trousers/coats while preserving genuine bright-backdrop gaps.
    padded = np.pad(solid.astype(np.uint8), 1, constant_values=0)
    cv2.floodFill(padded, None, (0, 0), 2)
    enclosed = padded[1:-1, 1:-1] == 0
    if enclosed.any():
        bright_backdrop = (red > 175) & (blue > 145) & (np.minimum(red, blue) - green > 75)
        hole_num, hole_labels, hole_stats, _ = cv2.connectedComponentsWithStats(
            np.uint8(enclosed), connectivity=4
        )
        for idx in range(1, hole_num):
            region = hole_labels == idx
            area = int(hole_stats[idx, cv2.CC_STAT_AREA])
            if area <= 64 or float(bright_backdrop[region].mean()) < 0.5:
                solid |= region

    # Remove magenta rim spill so downscaled edges never turn blurry purple/grey.
    mask_img = Image.fromarray(solid.astype(np.uint8) * 255)
    inner = np.asarray(mask_img.filter(ImageFilter.MinFilter(7))) > 127
    rim = solid & ~inner
    colour = rgb_f.copy()
    if rim.any():
        tint = backdrop - backdrop.mean()
        tint /= max(1e-3, float(np.linalg.norm(tint)))
        offset = colour[rim] - colour[rim].mean(axis=1, keepdims=True)
        along = np.clip(offset @ tint, 0.0, None)
        colour[rim] = np.clip(colour[rim] - along[:, None] * tint[None, :], 0, 255)
    return solid, np.rint(colour).astype(np.uint8)


def keyed_poses(path: Path, cols: int = 2, rows: int = 3) -> list[Image.Image]:
    board = Image.open(path).convert("RGB")
    poses = []
    for row in range(rows):
        for col in range(cols):
            area = (
                col * board.width // cols,
                row * board.height // rows,
                (col + 1) * board.width // cols,
                (row + 1) * board.height // rows,
            )
            crop_rgb = np.asarray(board.crop(area), dtype=np.uint8)
            try:
                solid, clean_rgb = _despill_and_key(crop_rgb)
            except ValueError as exc:
                raise ValueError(f"{exc}: {path.name} cell {row},{col}") from exc
            rgba = Image.fromarray(np.dstack((clean_rgb, solid.astype(np.uint8) * 255)), "RGBA")
            bounds = rgba.getbbox()
            if bounds is None or bounds[3] - bounds[1] < board.height / rows * 0.55:
                raise ValueError(f"short or cropped pose in {path.name} cell {row},{col}")
            poses.append(rgba.crop(bounds))
    return poses


def _fill_pinholes(rgba: np.ndarray) -> np.ndarray:
    """Fill 1-2px enclosed transparent pinholes inside opaque limbs/torso and enforce binary alpha."""
    out = rgba.copy()
    solid = out[:, :, 3] >= 128
    out[:, :, 3] = np.where(solid, 255, 0)
    out[~solid, :3] = 0
    padded = np.pad(solid.astype(np.uint8), 1, constant_values=0)
    cv2.floodFill(padded, None, (0, 0), 2)
    holes = padded[1:-1, 1:-1] == 0
    if not holes.any():
        return out
    num_l, labels, stats, _ = cv2.connectedComponentsWithStats(np.uint8(holes), connectivity=4)
    for idx in range(1, num_l):
        if int(stats[idx, cv2.CC_STAT_AREA]) > 4:
            continue
        region = labels == idx
        dilated = cv2.dilate(np.uint8(region), np.ones((3, 3), np.uint8)) > 0
        ring = dilated & solid & ~((out[:, :, 0] == OUTLINE[0]) & (out[:, :, 1] == OUTLINE[1]) & (out[:, :, 2] == OUTLINE[2]))
        if not ring.any():
            ring = dilated & solid
        if ring.any():
            med = np.median(out[ring, :3], axis=0).astype(np.uint8)
            out[region, :3] = med
            out[region, 3] = 255
    return out


def _box_resize_binary(pose: Image.Image, size: tuple[int, int]) -> np.ndarray:
    """Area-average premultiplied RGBA to target pixel grid, un-premultiply, and binarize alpha."""
    src = np.asarray(pose.convert("RGBA"), dtype=np.float32)
    alpha = src[:, :, 3:4] / 255.0
    premul = np.concatenate([src[:, :, :3] * alpha, src[:, :, 3:4]], axis=2)
    small = np.asarray(
        Image.fromarray(np.clip(np.rint(premul), 0, 255).astype(np.uint8), "RGBA").resize(
            size, Image.Resampling.BOX
        ),
        dtype=np.float32,
    )
    a = small[:, :, 3:4] / 255.0
    rgb = np.where(a > 1e-3, small[:, :, :3] / np.maximum(a, 1e-3), 0.0)
    solid = small[:, :, 3] >= 128.0
    out = np.zeros((size[1], size[0], 4), dtype=np.uint8)
    out[solid, :3] = np.clip(np.rint(rgb[solid]), 0, 255).astype(np.uint8)
    out[solid, 3] = 255
    return _fill_pinholes(out)


def _apply_outline(rgba: np.ndarray, outline: tuple[int, int, int] = OUTLINE) -> np.ndarray:
    """Ensure 4-connected 1px crisp dark outline around opaque silhouette with binary alpha."""
    out = _fill_pinholes(rgba)
    solid = out[:, :, 3] == 255
    if not solid.any():
        return out
    padded = np.pad(solid, 1, constant_values=False)
    near = padded[:-2, 1:-1] | padded[2:, 1:-1] | padded[1:-1, :-2] | padded[1:-1, 2:]
    rim = near & ~solid
    out[rim] = (*outline, 255)
    return out


def _snap_and_despeckle(rgba: np.ndarray, palette: Palette) -> np.ndarray:
    """Quantize RGBA to palette, despeckle single-pixel painterly noise, and keep binary alpha."""
    indices = _index_map(rgba, palette, dither=False)
    indices[rgba[:, :, 3] < 128] = -1
    indices = _despeckle(indices, palette)
    return np.asarray(_compose(indices, palette), dtype=np.uint8)


def fit(
    pose: Image.Image,
    cell: tuple[int, int],
    foot: tuple[int, int],
    height: int,
    *,
    dx: int = 0,
    dy: int = 0,
) -> np.ndarray:
    inner_h = max(4, height - 2)
    inner_w = max(2, round(pose.width * inner_h / pose.height))
    art = _box_resize_binary(pose, (inner_w, inner_h))
    frame = Image.new("RGBA", cell, (0, 0, 0, 0))
    frame.alpha_composite(
        Image.fromarray(art, "RGBA"),
        (foot[0] + dx - inner_w // 2, foot[1] + dy - inner_h),
    )
    return np.asarray(frame, dtype=np.uint8)


def narrowed(pose: Image.Image, leg_width: float) -> Image.Image:
    """Close a contact pose toward passing at source resolution with un-premultiplied binary mask."""
    src = np.asarray(pose.convert("RGBA"), dtype=np.float32)
    alpha = src[:, :, 3:4] / 255.0
    premul = np.concatenate([src[:, :, :3] * alpha, src[:, :, 3:4]], axis=2)
    rows, cols = np.indices(src.shape[:2], dtype=np.float32)
    pivot = (pose.width - 1) / 2.0
    weight = np.clip((rows / pose.height - 0.42) / 0.48, 0.0, 1.0)
    factor = 1.0 - (1.0 - leg_width) * weight
    xs = (cols - pivot) / factor + pivot
    warped = cv2.remap(premul, xs, rows, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
    a = warped[:, :, 3:4] / 255.0
    rgb = np.where(a > 1e-3, warped[:, :, :3] / np.maximum(a, 1e-3), 0.0)
    solid = warped[:, :, 3] >= 128.0
    out = np.zeros_like(src, dtype=np.uint8)
    out[solid, :3] = np.clip(np.rint(rgb[solid]), 0, 255).astype(np.uint8)
    out[solid, 3] = 255
    return Image.fromarray(_fill_pinholes(out), "RGBA")


def _quantize_character_cells(cells: list[np.ndarray], name: str, colours: int = 16) -> tuple[list[np.ndarray], list[str]]:
    strip = np.concatenate(cells, axis=1)
    opaque = strip[:, :, 3] == 255
    flat = Image.fromarray(strip[:, :, :3] * opaque[:, :, None].astype(np.uint8), "RGB")
    reduced = np.asarray(flat.quantize(colours, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).convert("RGB"))
    raw_colors = sorted({tuple(int(v) for v in px) for px in reduced[opaque]})
    hex_raw = list(dict.fromkeys(["#18121e", *("#%02x%02x%02x" % c for c in raw_colors)]))
    pal = Palette(name, hex_raw, roles={"outline": "#18121e"})

    cell_w = cells[0].shape[1]
    out_cells = []
    for index in range(len(cells)):
        chunk = strip[:, index * cell_w:(index + 1) * cell_w]
        snapped = _snap_and_despeckle(chunk, pal)
        out_cells.append(_apply_outline(snapped, OUTLINE))
    final_strip = np.concatenate(out_cells, axis=1)
    used = sorted({tuple(int(v) for v in px) for px in final_strip[final_strip[:, :, 3] == 255, :3]})
    hex_colors = ["#%02x%02x%02x" % c for c in used]
    return out_cells, hex_colors


def action(row: int, count: int, fps: float, *, stride: float = 0) -> dict:
    entry = {
        "frames": count,
        "fps": fps,
        "loop": True,
        "directions": {name: {"row": row} for name in ("side", "front", "back")},
    }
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
        walk = [
            first,
            narrowed(first, 0.72),
            idle,
            narrowed(other, 0.71),
            other,
            narrowed(other, 0.72),
            idle,
            narrowed(first, 0.71),
        ]
        raw_cells = [fit(idle, cell, foot, height)] + [
            fit(pose, cell, foot, height - int(column in (2, 6)))
            for column, pose in enumerate(walk)
        ]
        crisp_cells, hex_colors = _quantize_character_cells(raw_cells, asset_id, colours=16)
        sheet = Image.new("RGBA", (cell[0] * 8, cell[1] * 2), (0, 0, 0, 0))
        sheet.paste(Image.fromarray(crisp_cells[0], "RGBA"), (0, 0))
        for column, crisp in enumerate(crisp_cells[1:]):
            sheet.paste(Image.fromarray(crisp, "RGBA"), (column * cell[0], cell[1]))
        dest = CHARACTERS / asset_id
        dest.mkdir(parents=True, exist_ok=True)
        sheet.save(dest / "sheet.png")
        write_json(dest / "palette.json", {"name": asset_id, "colors": hex_colors})
        write_json(dest / "character.json", {
            "schema_version": 1,
            "char_id": asset_id,
            "art_family": "pixel_v3",
            "name": name,
            "title": name,
            "world": "ming",
            "era": "ming_1644",
            "style_tier": "traced_v1",
            "tags": ["成人", "无武器", "南明"],
            "persona": {"age": "adult", "gender": "m"},
            "height_px": height,
            "body_height_px": height,
            "shadow_w": 15,
            "cell": list(cell),
            "foot": list(foot),
            "actions": {
                "idle": action(0, 1, 1),
                "talk": action(0, 1, 1),
                "walk": action(1, 8, 10, stride=3.2),
            },
        })
        write_json(dest / "source.json", {
            "origin": "generated_internal",
            "provider": "OpenAI ImageGen",
            "license": "generated_internal",
            "source_url": f"godot_pixel/{board.relative_to(ROOT).as_posix()}",
            "source_sha256": hashlib.sha256(board.read_bytes()).hexdigest(),
            "transform": (
                "six authored standing/contact poses; despilled chroma key, closed dark-fabric interior "
                "pinholes, box-downscaled binary alpha, despeckled 16-colour cel palette and 1px pixel outline"
            ),
        })


def _slide_x(arr: np.ndarray, dx: int) -> np.ndarray:
    if dx == 0:
        return arr
    out = np.zeros_like(arr)
    if dx > 0:
        out[:, dx:] = arr[:, :-dx]
    else:
        out[:, :dx] = arr[:, -dx:]
    return out


def _crouched_carry(
    base: Image.Image,
    case: Image.Image,
    bounds: tuple[int, int, int, int],
    bottom: int,
    palette: Palette,
) -> Image.Image:
    """Place the crisp pixel filter case directly into the actor's reaching/holding hands without splicing the body."""
    x0, top, x1, _ = bounds
    span_h = bottom - top + 1
    pixels = np.asarray(base.convert("RGBA"), dtype=np.int16)
    red, green, blue, alpha = pixels.transpose(2, 0, 1)
    # Exclude head/face above chin (top + 0.34*h) and brown boots near the floor.
    hand = (alpha == 255) & (red > 76) & (red - green > 8) & (green - blue > 8)
    hand[:top + max(14, int(span_h * 0.34))] = False
    boot_guard = 14 if span_h >= 66 else 6
    hand[bottom - boot_guard:] = False
    hand[:, :(x0 + x1) // 2] = False
    ys, xs = np.nonzero(hand)
    if not len(xs):
        return base
    front = xs >= xs.max() - 2
    grip_x, grip_y = round(np.median(xs[front])), round(np.median(ys[front]))
    result = base.copy()
    case_x = max(0, min(base.width - case.width, grip_x - case.width // 2 + 2))
    case_y = max(0, min(base.height - case.height, grip_y - case.height // 2 - 1))
    result.alpha_composite(case, (case_x, case_y))
    fingers = hand & (abs(np.indices(hand.shape)[0] - grip_y) <= 2)
    fingers &= abs(np.indices(hand.shape)[1] - grip_x) <= 4
    result_array = np.asarray(result, dtype=np.uint8).copy()
    result_array[fingers] = pixels[fingers].astype(np.uint8)
    snapped = np.asarray(quantize(Image.fromarray(result_array, "RGBA"), palette, alpha_threshold=128), dtype=np.uint8)
    snapped = _apply_outline(snapped, OUTLINE)
    return Image.fromarray(snapped, "RGBA")


def _clean_armed_lower_body(lower_source: np.ndarray, hem_cut: int, knee_row: int) -> np.ndarray:
    """Keep only lower-body pixels anchored to the legs at knee_row, dropping any detached weapon tip."""
    out = lower_source.copy()
    if knee_row <= hem_cut + 1 or knee_row >= out.shape[0]:
        return out
    band = out[hem_cut:knee_row].copy()
    solid = band[:, :, 3] == 255
    if not solid.any():
        return out
    leg_below = out[knee_row, :, 3] == 255
    if not leg_below.any():
        return out
    seeded = np.vstack([solid, leg_below[None, :]]).astype(np.uint8)
    _, labels = cv2.connectedComponents(seeded, connectivity=8)
    anchored = set(np.unique(labels[-1, leg_below])) - {0}
    keep = np.isin(labels[:-1], list(anchored))
    removed = solid & ~keep
    if removed.any():
        band[~keep] = (0, 0, 0, 0)
        padded = np.pad(keep, 1, constant_values=False)
        near_keep = padded[:-2, 1:-1] | padded[2:, 1:-1] | padded[1:-1, :-2] | padded[1:-1, 2:]
        band[removed & near_keep] = (*OUTLINE, 255)
        out[hem_cut:knee_row] = band
    return out


def _carry_composite(
    base: Image.Image,
    lower_legs: Image.Image,
    pose: Image.Image,
    case: Image.Image,
    bottom: int,
    palette: Palette,
    *,
    action_name: str = "",
) -> Image.Image:
    """Combine original pixel head, crisp pixelized carrying torso + box, and 100% traced solid legs."""
    bounds = base.getbbox()
    if bounds is None:
        return base
    x0, top, x1, _ = bounds
    height = bottom - top + 1
    # Bending/reaching actions keep 100% of their native unbroken body/spine and place the box in hand.
    if action_name in {"pickup_low", "use"} or height < 70:
        return _crouched_carry(base, case, bounds, bottom, palette)

    model = np.asarray(base.convert("RGBA"), dtype=np.uint8)
    legs_arr = np.asarray(lower_legs.convert("RGBA"), dtype=np.uint8)
    shoulder = np.nonzero(model[top + 5:top + 12, :, 3] == 255)[1]
    cap_w = max(4, round(pose.width * height / pose.height))
    cap = _box_resize_binary(pose, (cap_w, height))
    image_head = np.nonzero(cap[5:12, :, 3] == 255)[1]
    center_x = round(np.median(shoulder)) if len(shoulder) else (x0 + x1) // 2
    source_x = round(np.median(image_head)) if len(image_head) else cap_w // 2

    art = Image.new("RGBA", base.size, (0, 0, 0, 0))
    art.alpha_composite(Image.fromarray(cap, "RGBA"), (center_x - source_x, top))
    art_rgb = np.asarray(art, dtype=np.uint8).copy()

    # Match jacket hue to apoc_survivor_v3's olive canvas before snapping to character palette.
    yy, xx = np.indices(art_rgb.shape[:2])
    red, green, blue, opacity = art_rgb.astype(np.int16).transpose(2, 0, 1)
    jacket = (opacity == 255) & (xx >= center_x - 8) & (xx <= center_x + 5) & (red < 130)
    jacket &= (yy >= top + 13) & (yy < top + 42) & (red - green < 31) & (green - blue >= 2)
    art_rgb[jacket, 0] = np.clip(red[jacket] + 1, 0, 255)
    art_rgb[jacket, 1] = np.clip(green[jacket] + 22, 0, 255)
    art_rgb[jacket, 2] = np.clip(blue[jacket] - 3, 0, 255)

    art_snapped = _snap_and_despeckle(art_rgb, palette)
    # Stamp crisp pixel-art filter case at front hands so the held box matches the ground prop cleanly.
    front_band = art_snapped[top + 22:top + 34, :, 3] == 255
    if front_band.any():
        front_x = int(np.nonzero(front_band.any(0))[0].max())
        case_img = Image.fromarray(art_snapped, "RGBA")
        case_x = max(0, front_x - case.width + 2)
        case_y = top + 21
        case_img.alpha_composite(case, (case_x, case_y))
        art_snapped = np.asarray(case_img, dtype=np.uint8)
    art_outlined = _apply_outline(art_snapped, OUTLINE)

    head_cut = top + 13
    hem_cut = top + round(height * 0.52)
    knee_row = min(legs_arr.shape[0] - 1, top + round(height * 0.62))
    clean_legs = _clean_armed_lower_body(legs_arr, hem_cut, knee_row)

    # Lock torso horizontally onto the lower-body hips at hem_cut so waist & legs can NEVER separate!
    legs_xs = np.nonzero(clean_legs[hem_cut, :, 3] == 255)[0]
    hem_xs = np.nonzero(art_outlined[hem_cut - 1, :, 3] == 255)[0]
    if len(legs_xs) and len(hem_xs):
        legs_back = int(legs_xs.min())
        hem_back = int(hem_xs.min())
        dx_torso = (legs_back - 1) - hem_back
        art_outlined = _slide_x(art_outlined, dx_torso)

    # Lock head/neck horizontally onto the aligned collar at head_cut so neck & hood never jut out!
    collar_xs = np.nonzero(art_outlined[head_cut, :, 3] == 255)[0]
    neck_xs = np.nonzero(model[head_cut - 1, :, 3] == 255)[0]
    head_layer = model.copy()
    if len(collar_xs) and len(neck_xs):
        collar_mid = 0.5 * (float(collar_xs.min()) + float(collar_xs.max()))
        neck_mid = 0.5 * (float(neck_xs.min()) + float(neck_xs.max()))
        dx_head = round(collar_mid - neck_mid)
        head_layer = _slide_x(head_layer, dx_head)

    out = head_layer.copy()
    out[head_cut:hem_cut] = art_outlined[head_cut:hem_cut]
    out[hem_cut:] = clean_legs[hem_cut:]
    below_empty = (out[hem_cut - 1, :, 3] == 255) & (out[hem_cut, :, 3] == 0)
    out[hem_cut - 1, below_empty] = (*OUTLINE, 255)
    above_empty = (out[hem_cut, :, 3] == 255) & (out[hem_cut - 1, :, 3] == 0)
    out[hem_cut, above_empty] = (*OUTLINE, 255)
    out = _fill_pinholes(out)
    return Image.fromarray(out, "RGBA")


def _build_case_sprite() -> Image.Image:
    """Author crisp binary-alpha pixel art for wasteland_filter_case."""
    image = Image.new("RGBA", (19, 12), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rectangle((2, 3, 16, 10), fill="#786644")
    draw.rectangle((1, 4, 17, 9), fill="#786644")
    for x in range(2, 17):
        image.putpixel((x, 3), (0x3D, 0x37, 0x2D, 255))
        image.putpixel((x, 10), (0x3D, 0x37, 0x2D, 255))
    for y in range(4, 10):
        image.putpixel((1, y), (0x3D, 0x37, 0x2D, 255))
        image.putpixel((17, y), (0x3D, 0x37, 0x2D, 255))
    draw.line((3, 4, 15, 4), fill="#a58955")
    draw.line((3, 6, 15, 6), fill="#4c483b")
    for x in (4, 13):
        draw.line((x, 5, x, 8), fill="#8d8c79")
    draw.line((7, 2, 11, 2), fill="#5b5441")
    arr = np.asarray(image, dtype=np.uint8).copy()
    arr[:, :, 3] = np.where(arr[:, :, 3] >= 128, 255, 0)
    arr[arr[:, :, 3] == 0, :3] = 0
    return Image.fromarray(arr, "RGBA")


def build_carry(board: Path) -> None:
    poses = keyed_poses(board)
    actor = CHARACTERS / "apoc_survivor_v3"
    meta = json.loads((actor / "character.json").read_text(encoding="utf-8"))
    char_pal = json.loads((actor / "palette.json").read_text(encoding="utf-8"))
    merged_colors = list(dict.fromkeys([*char_pal["colors"], *CASE_COLORS, "#18121e"]))
    carry_palette = Palette("apoc_survivor_v3_carry", merged_colors, roles={"outline": "#18121e"})

    width, height = meta["cell"]
    bottom = meta["foot"][1]
    source = Image.open(actor / "sheet.png").convert("RGBA")
    rifle_sheet = Image.open(actor / "variants" / "assault_rifle.png").convert("RGBA")
    rifle_actions = set((meta.get("variant_actions") or {}).get("assault_rifle") or [])
    idle_spec = meta["actions"]["idle"]
    idle_row = idle_spec["directions"]["side"]["row"]
    idle_count = int(idle_spec["frames"])

    result = source.copy()
    image = _build_case_sprite()

    for name in meta["carry_actions"]["wasteland_filter_case"]:
        spec = meta["actions"][name]
        row = spec["directions"]["side"]["row"]
        for index in range(spec["frames"]):
            x, y = index * width, row * height
            frame = source.crop((x, y, x + width, y + height))
            if name in rifle_actions:
                legs_frame = rifle_sheet.crop((x, y, x + width, y + height))
            else:
                ix = (index % idle_count) * width
                iy = idle_row * height
                legs_frame = rifle_sheet.crop((ix, iy, ix + width, iy + height))
            cargo_pose = poses[index % 2] if name == "talk" else poses[0]
            result.paste(
                _carry_composite(frame, legs_frame, cargo_pose, image, bottom, carry_palette, action_name=name),
                (x, y),
            )
    result.save(actor / "variants" / "wasteland_filter_case.png", optimize=True)

    folder = ROOT / "library" / "props" / "wasteland_filter_case"
    folder.mkdir(parents=True, exist_ok=True)
    image.save(folder / "sheet.png")
    write_json(folder / "prop.json", {
        "schema_version": 1,
        "prop_id": "wasteland_filter_case",
        "title": "净水滤芯工具箱",
        "world": "apocalypse",
        "era": "post_apoc",
        "role": "prop",
        "holdable": True,
        "cell": [19, 12],
        "foot": [9, 10],
        "shadow_w": 12,
        "states": {"default": {"row": 0, "frames": 1, "fps": 1, "loop": False}},
    })
    write_json(folder / "source.json", {
        "origin": "generated_internal",
        "provider": "OpenAI ImageGen",
        "license": "generated_internal",
        "source_url": f"godot_pixel/{board.relative_to(ROOT).as_posix()}",
        "source_sha256": hashlib.sha256(board.read_bytes()).hexdigest(),
        "transform": (
            "despilled box-downscaled pixel carrying torso + crisp pixel case snapped to character "
            "palette with 1px dark outline; authentic traced two-handed jeans/thighs/locomotion preserved"
        ),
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
