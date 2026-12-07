"""Paint orthographic side-view vehicles from vehicle_realism_spec and write scale proofs.

No network calls. Every opaque pixel is a character-palette color. Tyre contacts are
stamped from the closed state onto the open, occupied, and lit states so the axle
span does not move when the door or driver changes.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from pixelize import quantize
from vehicle_realism_spec import (
    PERSON_HEIGHT_M,
    PERSON_HEIGHT_PX,
    PERSON_ID,
    MODELS,
    design_height_ratio,
    meters_to_px,
    packed_prop_fields,
    px_per_m,
    px_to_m,
    ratio_error,
    moto_side_layout,
    side_layout,
)

OUTLINE = (0x1A, 0x10, 0x24)
INK = (0x0E, 0x0A, 0x14)
WHITE = (0xFF, 0xFF, 0xFF)
GOLD = (0xF2, 0xD2, 0x4A)
AMBER = (0xF2, 0x8C, 0x30)
BODY = (0x1F, 0x7A, 0x3A)
BODY_HI = (0x3C, 0xB4, 0x5A)
OLIVE = (0x80, 0x8C, 0x3C)
OLIVE_D = (0x52, 0x5E, 0x22)
GLASS = (0x1A, 0x24, 0x44)
GLASS_HI = (0x2A, 0x3A, 0x68)
SKY = (0x4A, 0x96, 0xC4)
RIM = (0x8E, 0x98, 0xA8)
RIM_HI = (0xD0, 0xD5, 0xDE)
TIRE = (0x0E, 0x0A, 0x14)
TIRE_HI = (0x24, 0x1E, 0x2A)
BUMP = (0x8D, 0x5A, 0x32)
BUMP_D = (0x4E, 0x30, 0x18)
METAL = (0xC8, 0xA4, 0x5A)
PEARL = (0xF4, 0xF0, 0xE6)
PEARL_D = (0xD4, 0xCD, 0xC0)
SEAT = (0x8D, 0x5A, 0x32)
SEAT_HI = (0xEC, 0xD4, 0xA8)
SKIN = (0xE0, 0xB1, 0x90)
RED = (0xE0, 0x48, 0x48)
HAIR = (0x3A, 0x35, 0x44)


def _recolor_rect(buf: np.ndarray, x0: int, y0: int, x1: int, y1: int, rgb: tuple[int, int, int]) -> None:
    """Recolor pixels that are already opaque, so glass cannot grow the body."""
    h, w = buf.shape[:2]
    xa, xb = sorted((int(x0), int(x1)))
    ya, yb = sorted((int(y0), int(y1)))
    xa, xb = max(0, xa), min(w - 1, xb)
    ya, yb = max(0, ya), min(h - 1, yb)
    if xa > xb or ya > yb:
        return
    sub = buf[ya:yb + 1, xa:xb + 1]
    mask = sub[..., 3] == 255
    sub[mask, :3] = rgb


def _fill_rect(buf: np.ndarray, x0: int, y0: int, x1: int, y1: int, rgb: tuple[int, int, int]) -> None:
    h, w = buf.shape[:2]
    xa, xb = sorted((int(x0), int(x1)))
    ya, yb = sorted((int(y0), int(y1)))
    xa, xb = max(0, xa), min(w - 1, xb)
    ya, yb = max(0, ya), min(h - 1, yb)
    if xa > xb or ya > yb:
        return
    buf[ya:yb + 1, xa:xb + 1, :3] = rgb
    buf[ya:yb + 1, xa:xb + 1, 3] = 255


def _fill_poly(buf: np.ndarray, points: list[tuple[int, int]], rgb: tuple[int, int, int]) -> None:
    h, w = buf.shape[:2]
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).polygon([(int(x), int(y)) for x, y in points], fill=255)
    sel = np.asarray(mask) == 255
    buf[sel, :3] = rgb
    buf[sel, 3] = 255


def _disc(buf: np.ndarray, cx: int, cy: int, radius: int, rgb: tuple[int, int, int]) -> None:
    h, w = buf.shape[:2]
    r2 = radius * radius
    for y in range(cy - radius, cy + radius + 1):
        for x in range(cx - radius, cx + radius + 1):
            if 0 <= x < w and 0 <= y < h and (x - cx) ** 2 + (y - cy) ** 2 <= r2:
                buf[y, x, :3] = rgb
                buf[y, x, 3] = 255


def _cut_disc(buf: np.ndarray, cx: int, cy: int, radius: int) -> None:
    h, w = buf.shape[:2]
    r2 = radius * radius
    for y in range(cy - radius, cy + radius + 1):
        for x in range(cx - radius, cx + radius + 1):
            if 0 <= x < w and 0 <= y < h and (x - cx) ** 2 + (y - cy) ** 2 <= r2:
                buf[y, x] = 0


def _apply_outline(buf: np.ndarray) -> None:
    opaque = buf[..., 3] == 255
    padded = np.pad(opaque, 1, constant_values=False)
    edge = opaque & ~(padded[:-2, 1:-1] & padded[2:, 1:-1] & padded[1:-1, :-2] & padded[1:-1, 2:])
    buf[edge, 0] = OUTLINE[0]
    buf[edge, 1] = OUTLINE[1]
    buf[edge, 2] = OUTLINE[2]
    buf[edge, 3] = 255
    buf[buf[..., 3] < 128, 3] = 0
    buf[buf[..., 3] >= 128, 3] = 255


def _palette_of(layout: dict) -> tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]:
    if layout["kind"] == "suv":
        return BODY, BODY_HI, OLIVE_D
    return PEARL_D, PEARL, RIM


def _wheels(buf: np.ndarray, layout: dict) -> None:
    radius = int(layout["wheel_radius"])
    cy = int(layout["ground_y"]) - radius
    for axle in (layout["rear_contact"][0], layout["front_contact"][0]):
        _disc(buf, int(axle), cy, radius, TIRE)
        _disc(buf, int(axle), cy, max(2, radius // 2), RIM)
        _disc(buf, int(axle), cy, max(1, radius // 5), TIRE_HI)
        buf[int(layout["ground_y"]), int(axle), :3] = TIRE
        buf[int(layout["ground_y"]), int(axle), 3] = 255


def _body(buf: np.ndarray, layout: dict) -> None:
    body, hi, lo = _palette_of(layout)
    rear, front = int(layout["rear_x"]), int(layout["front_x"])
    roof, ground = int(layout["roof_y"]), int(layout["ground_y"])
    rocker = min(int(layout["sill_y"]) + 2, ground - 8)
    hinge = int(layout["hinge_x"])
    latch = int(layout["latch_x"])
    front_axle = int(layout["front_contact"][0])
    rear_axle = int(layout["rear_contact"][0])
    radius = int(layout["wheel_radius"])
    if layout["kind"] == "suv":
        hood = roof + 16
        _fill_poly(buf, [
            (rear, rocker),
            (rear + 1, rocker - 12),
            (rear + 8, roof + 14),
            (rear + 16, roof + 4),
            (rear + 24, roof),
            (hinge - 4, roof),
            (front_axle - 4, hood),
            (front - 14, hood + 3),
            (front, hood + 7),
            (front, rocker - 3),
            (rear, rocker),
        ], body)
        _fill_rect(buf, rear + 24, roof, hinge - 4, roof + 1, hi)
        _fill_rect(buf, rear, rocker - 10, rear + 4, rocker, BUMP_D)
        _fill_rect(buf, front - 10, hood + 5, front, rocker - 3, BUMP)
    else:
        # Low nose, short cabin, fastback down to the tail. The roof pixel stays at roof_y.
        _fill_poly(buf, [
            (rear, rocker),
            (rear + 1, rocker - 7),
            (rear + 16, roof + 24),
            (rear + 48, roof + 10),
            (latch - 2, roof),
            (hinge + 2, roof),
            (front_axle + 6, roof + 14),
            (front - 6, roof + 17),
            (front, roof + 19),
            (front, rocker - 3),
            (rear, rocker),
        ], body)
        _fill_rect(buf, latch, roof, hinge, roof, hi)
        _fill_rect(buf, rear, rocker - 6, rear + 5, rocker, lo)
        _fill_rect(buf, front - 7, roof + 16, front, rocker - 3, RIM_HI)
    for axle in (rear_axle, front_axle):
        _cut_disc(buf, axle, ground - radius, radius + 3)
    # Skirt between the arches only, so the cut wheels stay round.
    gap = radius + 4
    _fill_rect(buf, rear_axle + gap, rocker - 5, front_axle - gap, rocker, lo)
    buf[roof, (rear + front) // 2, :3] = hi
    buf[roof, (rear + front) // 2, 3] = 255
    buf[rocker, rear, :3] = lo
    buf[rocker, rear, 3] = 255
    buf[rocker, front, :3] = lo
    buf[rocker, front, 3] = 255


def _glass(buf: np.ndarray, layout: dict) -> None:
    roof = int(layout["roof_y"])
    belt = min(int(layout["belt_y"]), int(layout["door_handle"][1]) - 3)
    latch, hinge = int(layout["latch_x"]), int(layout["hinge_x"])
    _recolor_rect(buf, latch + 2, roof + 3, hinge - 3, belt, GLASS)
    _recolor_rect(buf, latch + 2, roof + 3, hinge - 3, roof + 4, GLASS_HI)
    _fill_poly(buf, [
        (hinge - 1, roof + 3),
        (int(layout["front_contact"][0]) + 2, belt - 1),
        (hinge + 4, belt),
        (hinge - 3, belt),
    ], GLASS_HI)
    _fill_rect(buf, latch + 1, belt, hinge - 1, belt + 1, OLIVE if layout["kind"] == "suv" else RIM)


def _closed_details(buf: np.ndarray, layout: dict) -> None:
    hx, hy = layout["door_handle"]
    _fill_rect(buf, hx - 2, hy - 1, hx + 3, hy + 2, METAL)
    buf[hy, hx, :3] = INK
    buf[hy, hx, 3] = 255
    px, py = layout["door_hinge"]
    _fill_rect(buf, px, py, px + 1, py + 3, BUMP_D)
    _fill_rect(buf, int(layout["rear_x"]), int(layout["belt_y"]) + 4, int(layout["rear_x"]) + 2, int(layout["belt_y"]) + 7, RED)
    nose = int(layout["front_x"])
    lamp_y = int(layout["belt_y"]) + (6 if layout["kind"] == "suv" else 2)
    _fill_rect(buf, nose - 5, lamp_y, nose - 1, lamp_y + 3, WHITE)
    _fill_rect(buf, nose - 5, lamp_y + 4, nose - 2, lamp_y + 5, AMBER)


def _open_door(buf: np.ndarray, layout: dict) -> None:
    latch, hinge = int(layout["latch_x"]), int(layout["hinge_x"])
    # Opening runs from just under the roof rail through the sill, so the glass
    # is part of the hole instead of a closed strip above a short black slot.
    top = min(int(layout["frame_top_y"]), int(layout["roof_y"]) + 3)
    sill = int(layout["sill_y"])
    _fill_rect(buf, latch + 1, top, hinge - 1, sill, INK)
    sx, sy = layout["seat"]
    _fill_rect(buf, sx - 6, sy - 16, sx + 3, sy, SEAT)
    _fill_rect(buf, sx - 4, sy - 14, sx + 1, sy - 8, SEAT_HI)
    _fill_rect(buf, latch + 2, sill, hinge - 2, sill + 1, METAL)
    body, hi, _lo = _palette_of(layout)
    _fill_poly(buf, [
        (hinge, top + 1),
        (hinge + 7, top + 5),
        (hinge + 6, sill),
        (hinge, sill - 1),
    ], hi)
    _fill_rect(buf, hinge + 1, top + 6, hinge + 5, (top + sill) // 2, GLASS_HI)
    _fill_rect(buf, hinge, top, hinge + 1, sill, body)


def _driver(buf: np.ndarray, layout: dict) -> None:
    """Full 12 px head in the side glass, eye on the packed driver-eye anchor."""
    ex, ey = int(layout["driver_eye"][0]), int(layout["driver_eye"][1])
    top = ey - 4
    belt = min(int(layout["belt_y"]), int(layout["door_handle"][1]) - 3)
    for dy in range(12):
        y = top + dy
        if y >= belt or y <= int(layout["roof_y"]):
            continue
        half = 5 if 2 <= dy <= 9 else 4
        for dx in range(-half, half + 1):
            color = HAIR if dy < 3 else SKIN
            x = ex + dx
            if 0 <= x < buf.shape[1] and 0 <= y < buf.shape[0] and buf[y, x, 3] == 255:
                buf[y, x, :3] = color
    if 0 <= ey < buf.shape[0] and buf[ey, ex, 3] == 255:
        buf[ey, min(buf.shape[1] - 1, ex + 3), :3] = SKIN
        buf[ey, min(buf.shape[1] - 1, ex + 4), :3] = SKIN
        buf[ey, ex + 1, :3] = INK
        if ey + 1 < belt:
            buf[ey + 1, ex + 1, :3] = INK


def _beam(buf: np.ndarray, layout: dict) -> None:
    nose = int(layout["front_x"])
    lamp_y = int(layout["belt_y"]) + (7 if layout["kind"] == "suv" else 3)
    reach = min(10, buf.shape[1] - nose - 2)
    for step in range(1, reach + 1):
        spread = 1 + step // 4
        for dy in range(-spread, spread + 1):
            color = WHITE if step < 3 and abs(dy) == 0 else (GOLD if abs(dy) < spread else AMBER)
            y = lamp_y + dy
            x = nose + step
            if 0 <= x < buf.shape[1] and 0 <= y < buf.shape[0]:
                buf[y, x, :3] = color
                buf[y, x, 3] = 255


def _blank(layout: dict) -> np.ndarray:
    h, w = int(layout["cell"][1]), int(layout["cell"][0])
    return np.zeros((h, w, 4), dtype=np.uint8)


def _stamp_wheels(states: list[np.ndarray], layout: dict) -> None:
    radius = int(layout["wheel_radius"]) + 3
    ground = int(layout["ground_y"])
    src = states[0]
    for axle in (int(layout["rear_contact"][0]), int(layout["front_contact"][0])):
        x0, x1 = axle - radius, axle + radius + 1
        y0, y1 = ground - (radius * 2) - 2, ground + 1
        x0, y0 = max(0, x0), max(0, y0)
        for state in states[1:]:
            state[y0:y1, x0:x1] = src[y0:y1, x0:x1]


def paint_side_states(layout: dict, pal) -> list[np.ndarray]:
    closed = _blank(layout)
    _body(closed, layout)
    _glass(closed, layout)
    _closed_details(closed, layout)
    _wheels(closed, layout)

    opened = closed.copy()
    _open_door(opened, layout)
    _wheels(opened, layout)

    occupied = closed.copy()
    _driver(occupied, layout)
    _wheels(occupied, layout)

    lit = occupied.copy()
    _beam(lit, layout)
    _wheels(lit, layout)

    finished = []
    for tile in (closed, opened, occupied, lit):
        image = quantize(Image.fromarray(tile, "RGBA"), pal, alpha_threshold=128, dither=False)
        arr = np.asarray(image.convert("RGBA")).copy()
        arr[arr[..., 3] < 128, 3] = 0
        arr[arr[..., 3] >= 128, 3] = 255
        _apply_outline(arr)
        finished.append(arr)
    _stamp_wheels(finished, layout)
    return finished


def side_prop_meta(layout: dict) -> dict:
    tags = ["suv", "side", "post_apoc"] if layout["kind"] == "suv" else ["jdm", "coupe", "side", "modern"]
    meta = {
        "schema_version": 1,
        "prop_id": layout["prop_id"],
        "title": layout["title"],
        "role": "vehicle",
        "era": layout["era"],
        "world": layout["world"],
        "style_tier": "production_v2",
        "allowed_roles": ["vehicle", "prop"],
        "deprecated": False,
        "tags": tags,
        "holdable": False,
        "states": {
            "default": {"row": 0, "frames": 1, "fps": 1, "loop": False},
            "door_open": {"row": 1, "frames": 1, "fps": 1, "loop": False},
            "occupied": {"row": 2, "frames": 1, "fps": 1, "loop": False},
            "headlights_on": {"row": 3, "frames": 1, "fps": 1, "loop": False},
        },
    }
    meta.update(packed_prop_fields(layout))
    return meta


def spec_prompt(layout: dict) -> str:
    design = layout["design_m"]
    return (
        f"Orthographic right-facing side sprite from vehicle_realism_spec {layout['model_id']}. "
        f"length {design['length_m']} m, height {design['height_m']} m, "
        f"wheelbase {design['wheelbase_m']} m, tyre {design['tire_diameter_m']} m. "
        f"Scale {PERSON_HEIGHT_PX} px = {PERSON_HEIGHT_M} m ({px_per_m():.6f} px/m). "
        f"{layout['source']}. Door handle and feet stand are separate anchors."
    )


def _cell(sheet: np.ndarray, layout: dict, row: int) -> np.ndarray:
    _w, h = layout["cell"]
    return sheet[row * h:(row + 1) * h]


def measure_sprite(cell: np.ndarray) -> dict:
    ys, xs = np.nonzero(cell[..., 3] == 255)
    if len(xs) == 0:
        return {"empty": True}
    ground_rows = {}
    bottom = int(ys.max())
    cols = xs[ys == bottom]
    # Split the contact row into rear and front clusters.
    order = np.sort(cols)
    gaps = np.where(np.diff(order) > 6)[0]
    clusters = []
    start = 0
    for gap in list(gaps) + [len(order) - 1]:
        end = int(gap) + 1 if gap != len(order) - 1 else len(order)
        group = order[start:end]
        if len(group):
            clusters.append(int(round(float(group.mean()))))
        start = end
    return {
        "x0": int(xs.min()),
        "x1": int(xs.max()),
        "y0": int(ys.min()),
        "y1": int(ys.max()),
        "width": int(xs.max() - xs.min() + 1),
        "height": int(ys.max() - ys.min() + 1),
        "contacts": clusters,
    }


def _blit(canvas: np.ndarray, sprite: np.ndarray, anchor: tuple[int, int], world: tuple[int, int]) -> None:
    ax, ay = anchor
    wx, wy = world
    sh, sw = sprite.shape[:2]
    x0, y0 = int(wx) - int(ax), int(wy) - int(ay)
    ch, cw = canvas.shape[:2]
    sx0, sy0 = max(0, -x0), max(0, -y0)
    dx0, dy0 = max(0, x0), max(0, y0)
    sx1, sy1 = min(sw, sx0 + cw - dx0), min(sh, sy0 + ch - dy0)
    if sx1 <= sx0 or sy1 <= sy0:
        return
    src = sprite[sy0:sy1, sx0:sx1]
    dst = canvas[dy0:dy0 + (sy1 - sy0), dx0:dx0 + (sx1 - sx0)]
    alpha = src[..., 3:4].astype(np.float32) / 255.0
    dst[..., :3] = (src[..., :3].astype(np.float32) * alpha + dst[..., :3].astype(np.float32) * (1.0 - alpha)).astype(np.uint8)
    dst[..., 3] = np.maximum(dst[..., 3], src[..., 3])


def _nearest(image: Image.Image, scale: int) -> Image.Image:
    return image.resize((image.width * scale, image.height * scale), Image.Resampling.NEAREST)


def _char_frame(root: Path, row: int, col: int) -> np.ndarray:
    sheet = np.asarray(Image.open(root / "library" / "characters" / PERSON_ID / "sheet.png").convert("RGBA"))
    return sheet[row * 96:(row + 1) * 96, col * 64:(col + 1) * 64].copy()


def _measure_actor(frame: np.ndarray) -> dict:
    ys, xs = np.nonzero(frame[..., 3] == 255)
    head = int(ys.min())
    heel = int(ys.max())
    height = heel - head + 1
    # Pupil is the darkest pixel in the upper third, biased toward the face (right side).
    region = frame[head:head + 16]
    dark = np.nonzero((region[..., 3] == 255) & (region[..., 0] < 40) & (region[..., 1] < 40))
    if len(dark[0]):
        eye = (int(dark[1][len(dark[1]) // 2]), head + int(dark[0][len(dark[0]) // 2]))
    else:
        eye = (int(np.median(xs)), head + 6)
    pelvis_y = head + int(round(height * 0.52))
    return {
        "head_top": [int(np.median(xs[ys == head])), head],
        "heel": [32, heel],
        "eye": [eye[0], eye[1]],
        "pelvis": [32, pelvis_y],
        "wrist": [28, 57],
        "height_px": height,
        "space": "cell",
    }


def _road(width: int, height: int, ground_y: int) -> np.ndarray:
    canvas = np.zeros((height, width, 4), dtype=np.uint8)
    canvas[..., 0] = 0x24
    canvas[..., 1] = 0x1E
    canvas[..., 2] = 0x2A
    canvas[..., 3] = 255
    if 0 <= ground_y < height:
        canvas[ground_y, :, :3] = (0x5C, 0x58, 0x66)
    sky = max(0, ground_y - 70)
    canvas[:sky, :, :3] = (0x1A, 0x24, 0x44)
    return canvas


def _save(arr: np.ndarray, path: Path, scale: int = 1) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.fromarray(arr, "RGBA")
    if scale != 1:
        image = _nearest(image, scale)
    image.save(path)


def _mark(draw: ImageDraw.ImageDraw, xy: tuple[int, int], color: tuple[int, int, int], label: str, scale: int) -> None:
    x, y = int(xy[0]) * scale, int(xy[1]) * scale
    arm = 4 * scale
    draw.line((x - arm, y, x + arm, y), fill=color + (255,), width=max(1, scale // 2))
    draw.line((x, y - arm, x, y + arm), fill=color + (255,), width=max(1, scale // 2))
    draw.text((x + arm + 2, y - 6), label, fill=color + (255,))


def write_realism_proofs(root: Path) -> dict:
    """Calibration stills, enter/exit sequence, and the scale table. Reads packed sheets."""
    scale_dir = root / "output" / "stage7" / "realism_pass" / "scale"
    still_dir = root / "output" / "stage7" / "realism_pass" / "stills"
    note_dir = root / "output" / "stage7" / "realism_pass" / "notes"
    char_meta = json.loads((root / "library" / "characters" / PERSON_ID / "character.json").read_text(encoding="utf-8"))
    foot = (int(char_meta["foot"][0]), int(char_meta["foot"][1]))
    idle = _char_frame(root, 1, 0)
    actor_pts = _measure_actor(idle)
    reach = _char_frame(root, 76, 2)
    duck = _char_frame(root, 79, 2)
    hip = _char_frame(root, 79, 4)
    exit_low = _char_frame(root, 82, 0)
    exit_step = _char_frame(root, 82, 2)
    exit_up = _char_frame(root, 82, 4)
    report = {"actor": actor_pts, "vehicles": {}}

    for model_id in ("wasteland_compact_suv", "nissan_silvia_s15"):
        layout = side_layout(model_id)
        sheet = np.asarray(Image.open(root / "library" / "props" / layout["prop_id"] / "sheet.png").convert("RGBA"))
        states = [_cell(sheet, layout, row) for row in range(4)]
        measured = [measure_sprite(tile) for tile in states]
        design_ratio = design_height_ratio(model_id)
        # Same-depth ortho: person and car separated so the bboxes do not merge.
        ground = 130
        canvas = _road(520, 180, ground)
        _blit(canvas, idle, foot, (70, ground))
        car_world_x = 250 + layout["foot"][0]
        _blit(canvas, states[0], tuple(layout["foot"]), (car_world_x, ground))
        person = measure_sprite(canvas[:, :140])
        car = measure_sprite(canvas[:, 160:])
        # measure_sprite on a fully opaque road would see the road. Measure sprites directly.
        person_h = int(actor_pts["height_px"])
        car_h = int(measured[0]["height"])
        image_ratio = person_h / car_h
        error = ratio_error(image_ratio, design_ratio)
        contacts = measured[0]["contacts"]
        axle = abs(contacts[1] - contacts[0]) if len(contacts) >= 2 else None
        length_err = ratio_error(measured[0]["width"], layout["length_px"])
        wb_err = None if axle is None else ratio_error(axle, layout["wheelbase_px"])
        stable = all(item["contacts"] == measured[0]["contacts"] and item["y1"] == measured[0]["y1"] and item["y0"] == measured[0]["y0"] for item in measured)
        entry = {
            "model_id": model_id,
            "design_height_ratio": design_ratio,
            "image_height_ratio": image_ratio,
            "height_ratio_error": error,
            "person_px": person_h,
            "car_height_px": car_h,
            "car_width_px": measured[0]["width"],
            "length_px": layout["length_px"],
            "length_error": length_err,
            "wheelbase_px": axle,
            "wheelbase_design_px": layout["wheelbase_px"],
            "wheelbase_error": wb_err,
            "contacts_stable": stable,
            "pass_5pct": error <= 0.05 and length_err <= 0.05 and (wb_err is not None and wb_err <= 0.05) and stable,
        }
        report["vehicles"][model_id] = entry
        logical = canvas.copy()
        name = "suv" if layout["kind"] == "suv" else "coupe"
        _save(logical, scale_dir / f"ortho_{name}_calibration_logical.png")
        _save(logical, scale_dir / f"ortho_{name}_calibration.png", 4)
        # Unused person/car splits were computed on the road; keep direct sprite measures above.
        del person, car

    suv = side_layout("wasteland_compact_suv")
    suv_sheet = np.asarray(Image.open(root / "library" / "props" / suv["prop_id"] / "sheet.png").convert("RGBA"))
    suv_states = [_cell(suv_sheet, suv, row) for row in range(4)]
    ground = 158
    # Vehicle foot sits so the body is inside a 320-wide master.
    vehicle_x = 150
    car_left = vehicle_x - suv["foot"][0]
    latch_world = car_left + suv["latch_x"]
    # Stand just rearward of the latch so the open door, near wheel, roof and both shoes read together.
    person_x = latch_world - 18

    def scene(car_row: int, actor: np.ndarray | None, actor_x: int) -> np.ndarray:
        frame = _road(320, 180, ground)
        _blit(frame, suv_states[car_row], tuple(suv["foot"]), (vehicle_x, ground))
        if actor is not None:
            _blit(frame, actor, foot, (actor_x, ground))
        return frame

    sequence = [
        ("01_stand", scene(1, idle, person_x)),
        ("02_hand_toward_door", scene(1, reach, person_x)),
        ("03_duck_through_frame", scene(1, duck, person_x + 26)),
        ("04_hip_to_seat", scene(1, hip, person_x + 34)),
        ("05_legs_in", scene(1, hip, person_x + 38)),
        ("06_seated_in_window", scene(2, None, person_x)),
        ("07_exit_feet_at_sill", scene(1, exit_low, person_x + 22)),
        ("08_exit_rear_foot_weights", scene(1, exit_step, person_x + 12)),
        ("09_exit_clear", scene(0, exit_up, person_x - 28)),
    ]
    seq_dir = scale_dir / "enter_sequence"
    for name, frame in sequence:
        _save(frame, seq_dir / f"{name}.png", 4)
        _save(frame, seq_dir / f"{name}_logical.png", 1)

    clean = scene(1, idle, person_x)
    _save(clean, still_dir / "still_A_clean.png", 4)
    _save(clean, scale_dir / "still_A_logical.png", 1)

    overlay = _nearest(Image.fromarray(clean, "RGBA"), 4)
    draw = ImageDraw.Draw(overlay)
    scale = 4

    def world_of(cell_point, origin_world, origin_cell):
        return (
            origin_world[0] - origin_cell[0] + cell_point[0],
            origin_world[1] - origin_cell[1] + cell_point[1],
        )

    car_origin = (vehicle_x, ground)
    car_foot = tuple(suv["foot"])
    marks = {
        "rear tyre": (suv["rear_contact"], (255, 80, 80)),
        "front tyre": (suv["front_contact"], (255, 80, 80)),
        "roof": (suv["roof"], (80, 220, 255)),
        "hinge": (suv["door_hinge"], (255, 210, 60)),
        "handle": (suv["door_handle"], (255, 140, 40)),
        "sill": (suv["sill"], (180, 255, 120)),
        "frame": (suv["door_frame_top"], (180, 255, 120)),
        "seat": (suv["seat"], (255, 120, 220)),
        "eye": (suv["driver_eye"], (255, 255, 255)),
        "wheel": (suv["steering_center"], (160, 160, 255)),
        "stand": (suv["stand_point"], (255, 255, 80)),
    }
    for label, (point, color) in marks.items():
        _mark(draw, world_of(point, car_origin, car_foot), color, label, scale)
    actor_origin = (person_x, ground)
    for label, key, color in (
        ("head", "head_top", (255, 255, 255)),
        ("eye", "eye", (80, 220, 255)),
        ("pelvis", "pelvis", (255, 120, 220)),
        ("wrist", "wrist", (255, 180, 60)),
        ("heel", "heel", (180, 255, 120)),
    ):
        _mark(draw, world_of(actor_pts[key], actor_origin, foot), color, label, scale)
    bar = meters_to_px(1.0) * scale
    draw.line((24, (ground - 8) * scale, 24 + bar, (ground - 8) * scale), fill=(255, 255, 255, 255), width=2)
    draw.text((24, (ground - 18) * scale), "1 m", fill=(255, 255, 255, 255))
    draw.line((0, ground * scale, overlay.width, ground * scale), fill=(90, 220, 140, 255), width=1)
    overlay.save(still_dir / "still_A_overlay.png")

    compare = still_dir / "still_A_compare"
    compare.mkdir(parents=True, exist_ok=True)
    r2 = scale_dir / "r2_ref" / "r2_f72.png"
    if r2.is_file():
        shutil.copyfile(r2, compare / "r2_f72_door.png")
    _save(clean, compare / "master_nearest4x.png", 4)
    _save(clean, compare / "production_logical_320x180.png", 1)
    # Production present is this logical frame scaled 4x with nearest-neighbor, matching
    # render_pixel_story V2_SCALE landscape = 4 and flags=neighbor. No extra quantize.
    _save(clean, compare / "production_nearest4x.png", 4)

    moto_sheet = root / "library" / "props" / "sport_moto" / "sheet.png"
    if moto_sheet.is_file():
        moto_layout = moto_side_layout("honda_cbr600rr_2021")
        moto_measured = measure_sprite(np.asarray(Image.open(moto_sheet).convert("RGBA")))
        moto_ratio = actor_pts["height_px"] / moto_measured["height"]
        report["vehicles"]["honda_cbr600rr_2021"] = {
            "image_height_ratio": moto_ratio,
            "design_height_ratio": design_height_ratio("honda_cbr600rr_2021"),
            "height_ratio_error": ratio_error(moto_ratio, design_height_ratio("honda_cbr600rr_2021")),
            "car_height_px": moto_measured["height"],
        }
    suv_err = report["vehicles"]["wasteland_compact_suv"]
    lines = [
        "# 车辆尺度",
        "",
        f"侧视正交比例：主角 `{PERSON_ID}` 记录身高 {PERSON_HEIGHT_PX} px = {PERSON_HEIGHT_M} m，"
        f"即 {px_per_m():.6f} px/m。同一深度的人和车共用这个比例。驾驶舱透视镜头不套用这个屏上像素比。",
        "",
        "| 模型 | 角色 | 长 m | 宽 m | 高 m | 轴距 m | 近侧轮径 m | 来源 | 侧视高 px | 实测人/车 | 设计人/车 | 高度比误差 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |",
    ]
    role = {
        "wasteland_compact_suv": "末日上下车 SUV",
        "nissan_silvia_s15": "轿跑（影片里的轿车）",
        "honda_cbr600rr_2021": "外景运动摩托",
        "honda_rebel_500": "驾驶舱巡航摩托",
    }
    for model_id, model in MODELS.items():
        height_px = meters_to_px(model["height_m"])
        if model_id in report["vehicles"]:
            got = report["vehicles"][model_id]
            shown = f"{got['image_height_ratio']:.4f}"
            design = f"{got['design_height_ratio']:.4f}"
            err = f"{got['height_ratio_error'] * 100:.2f}%"
            hpx = str(got["car_height_px"])
        else:
            shown, design, err, hpx = "—", f"{design_height_ratio(model_id):.4f}", "无新侧视", str(height_px)
        lines.append(
            f"| {model_id} | {role[model_id]} | {model['length_m']:.3f} | {model['width_m']:.3f} | "
            f"{model['height_m']:.3f} | {model['wheelbase_m']:.3f} | {model['tire_diameter_m']:.3f} | "
            f"{model['source']} | {hpx} | {shown} | {design} | {err} |"
        )
    lines += [
        "",
        f"主角 {PERSON_HEIGHT_M} m / {PERSON_HEIGHT_PX} px，头高记录 {12} px（{px_to_m(12):.3f} m）。",
        "像素由米按四舍五入（0.5 向上）得到。表中的高度比误差是同深度正交图里「成像人高÷成像车高」相对「设定人高÷设定车高」。",
        "",
        "运动摩托侧视按同一比例打包。停着的车没有骑手，也没有骨盆、手把、脚踏锚点。巡航摩托仍然只有驾驶舱。",
        "",
    ]
    (scale_dir / "vehicle_scale_table.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (scale_dir / "measured_ratio.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    note = [
        "# 同深度比例",
        "",
        f"SUV 成像人高 {suv_err['person_px']} px，车高 {suv_err['car_height_px']} px，"
        f"比 {suv_err['image_height_ratio']:.4f}，设计比 {suv_err['design_height_ratio']:.4f}，"
        f"相对误差 {suv_err['height_ratio_error'] * 100:.2f}%。",
        f"SUV 车长像素 {suv_err['car_width_px']} / 设计 {suv_err['length_px']}，相对误差 {suv_err['length_error'] * 100:.2f}%。",
        f"SUV 轴距像素 {suv_err['wheelbase_px']} / 设计 {suv_err['wheelbase_design_px']}，"
        f"相对误差 {0 if suv_err['wheelbase_error'] is None else suv_err['wheelbase_error'] * 100:.2f}%。",
        f"开门、关门、有人、开灯四态的轮胎接地点稳定：{suv_err['contacts_stable']}。",
        "",
        "校准图：`scale/ortho_suv_calibration.png`（逻辑像素最近邻 4 倍）、`scale/ortho_coupe_calibration.png`。",
        "定帧 A 的逻辑分辨率是 320×180，展示文件是同一帧的最近邻 4 倍（1280×720），与 `render_pixel_story` 横屏 `V2_SCALE=4`、`flags=neighbor` 相同。",
        "这一步没有再做色彩量化。母版贴图像素和放大后的像素块是一一对应的，比例没有在放大时变掉。",
        "MP4 的 yuv420 会在编码时抹掉 1 px 色差；对比目录里的生产帧是放大后的 PNG，还没有经过这一步。",
        "",
    ]
    note_dir.mkdir(parents=True, exist_ok=True)
    note_path = note_dir / "scale.md"
    if not (note_path.is_file() and "看图" in note_path.read_text(encoding="utf-8")):
        note_path.write_text("\n".join(note) + "\n", encoding="utf-8")
    return report


def _key_green_rgba(arr: np.ndarray) -> np.ndarray:
    out = arr.copy()
    r = out[..., 0].astype(np.int16)
    g = out[..., 1].astype(np.int16)
    b = out[..., 2].astype(np.int16)
    screen = (g > 110) & ((g - r) > 30) & ((g - b) > 30)
    out[screen, 3] = 0
    return out


def _opaque_crop(arr: np.ndarray) -> np.ndarray:
    ys, xs = np.nonzero(arr[..., 3] > 20)
    if len(xs) == 0:
        raise RuntimeError("sport moto raw has no opaque pixels")
    return arr[int(ys.min()):int(ys.max()) + 1, int(xs.min()):int(xs.max()) + 1]


def _fit_metric_box(crop: np.ndarray, width: int, height: int) -> np.ndarray:
    image = Image.fromarray(crop, "RGBA").resize((width, height), Image.Resampling.BOX)
    fitted = np.asarray(image).copy()
    fitted[..., 3] = np.where(fitted[..., 3] >= 128, 255, 0)
    ys, xs = np.nonzero(fitted[..., 3] == 255)
    if len(xs) == 0:
        raise RuntimeError("resized sport moto is empty")
    body = fitted[int(ys.min()):int(ys.max()) + 1, int(xs.min()):int(xs.max()) + 1]
    if body.shape[0] != height or body.shape[1] != width:
        body = np.asarray(Image.fromarray(body, "RGBA").resize((width, height), Image.Resampling.NEAREST))
        body[..., 3] = np.where(body[..., 3] >= 128, 255, 0)
    return body


def _shift_front_wheel(body: np.ndarray, layout: dict) -> np.ndarray:
    """Slide the front tyre, not the nose, so the contact span matches the wheelbase."""
    measured = measure_sprite(body)
    contacts = measured.get("contacts") or []
    if len(contacts) < 2:
        return body
    ground = int(measured["y1"])
    cols = np.nonzero(body[ground, :, 3] == 255)[0]
    if len(cols) < 2:
        return body
    gaps = np.where(np.diff(cols) > 6)[0]
    if len(gaps) == 0:
        return body
    split = int(gaps[-1]) + 1
    rear_cols = cols[:split]
    front_cols = cols[split:]
    rear = int(round(float(rear_cols.mean())))
    front = int(round(float(front_cols.mean())))
    delta = int(rear + int(layout["wheelbase_px"]) - front)
    if delta == 0:
        return body
    x0 = int(front_cols.min()) - 3
    x1 = int(front_cols.max()) + 3
    y0 = ground - int(layout["tire_diameter_px"]) - 2
    mask = np.zeros(body.shape[:2], dtype=bool)
    mask[max(0, y0):ground + 1, max(0, x0):min(body.shape[1], x1 + 1)] = True
    mask &= body[..., 3] == 255
    saved = body.copy()
    out = body.copy()
    out[mask] = 0
    ys, xs = np.nonzero(mask)
    for y, x in zip(ys, xs):
        nx = int(x) + delta
        if 0 <= nx < out.shape[1]:
            out[int(y), nx] = saved[int(y), int(x)]
    return out


def pack_parked_sport_moto(raw_path: Path, pal=None) -> Path:
    """Repack the parked sportbike side view onto the shared metre scale. No rider pose is invented."""
    import hashlib
    from pixelize import load_palette

    layout = moto_side_layout("honda_cbr600rr_2021")
    raw = np.asarray(Image.open(raw_path).convert("RGBA"))
    body = _fit_metric_box(_opaque_crop(_key_green_rgba(raw)), layout["length_px"], layout["height_px"])
    body = _shift_front_wheel(body, layout)
    cell_w, cell_h = layout["cell"]
    canvas = np.zeros((cell_h, cell_w, 4), dtype=np.uint8)
    canvas[layout["roof_y"]:layout["roof_y"] + body.shape[0], layout["rear_x"]:layout["rear_x"] + body.shape[1]] = body
    if pal is None:
        pal = load_palette(Path(__file__).resolve().parents[1] / "palettes" / "character.json")
    image = quantize(Image.fromarray(canvas, "RGBA"), pal, alpha_threshold=128, dither=False)
    arr = np.asarray(image.convert("RGBA")).copy()
    arr[arr[..., 3] < 128, 3] = 0
    arr[arr[..., 3] >= 128, 3] = 255
    _apply_outline(arr)
    # Keep the two contact pixels on the ground row even if the outline recolored them.
    for axle in (layout["rear_contact"][0], layout["front_contact"][0]):
        if arr[layout["ground_y"], axle, 3] != 255:
            arr[layout["ground_y"], axle] = (14, 10, 20, 255)

    folder = Path(__file__).resolve().parents[1] / "library" / "props" / layout["prop_id"]
    folder.mkdir(parents=True, exist_ok=True)
    Image.fromarray(arr, "RGBA").save(folder / "sheet.png")
    # Previous seat was a cell point on the 68x38 sprite, not a rider rig. Scale that one point
    # with the sprite. Handlebar, footpeg and rider pelvis were never authored.
    old_seat = (31, 14)
    old_size = (68, 38)
    seat = {
        "x": int(layout["rear_x"] + round(old_seat[0] / old_size[0] * layout["length_px"])),
        "y": int(layout["roof_y"] + round(old_seat[1] / old_size[1] * layout["height_px"])),
    }
    meta = {
        "schema_version": 1,
        "prop_id": layout["prop_id"],
        "title": layout["title"],
        "role": "vehicle",
        "era": layout["era"],
        "world": layout["world"],
        "cell": layout["cell"],
        "foot": layout["foot"],
        "shadow_w": layout["shadow_w"],
        "seat_space": "cell",
        "seat": seat,
        "landmarks": {
            "space": "cell",
            "origin": "top_left",
            "y_axis": "down",
            "model_id": layout["model_id"],
            "rear_contact": list(layout["rear_contact"]),
            "front_contact": list(layout["front_contact"]),
            "roof": list(layout["roof"]),
            "seat_note": "scaled from the previous parked-sprite seat; no rider pelvis, handlebar or footpeg anchor exists",
        },
        "realism": {
            "model_id": layout["model_id"],
            "source": layout["source"],
            "person_height_m": PERSON_HEIGHT_M,
            "person_height_px": PERSON_HEIGHT_PX,
            "px_per_m": px_per_m(),
            **layout["design_m"],
            "length_px": layout["length_px"],
            "height_px": layout["height_px"],
            "wheelbase_px": layout["wheelbase_px"],
            "tire_note": layout["tire_note"],
        },
        "states": {"default": {"row": 0, "frames": 1, "fps": 1, "loop": False}},
    }
    (folder / "prop.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    blob = (folder / "sheet.png").read_bytes()
    source = {
        "origin": "ai_pixelized_prop",
        "provider": "gemini_and_siliconflow",
        "model": "gemini-2.5-flash-image / Kolors",
        "prompt": (
            "Parked sport moto side view refit to vehicle_realism_spec "
            f"{layout['model_id']}: length {layout['design_m']['length_m']} m, "
            f"height {layout['design_m']['height_m']} m, wheelbase {layout['design_m']['wheelbase_m']} m. "
            "No rider was added."
        ),
        "seed": 1644,
        "cost_usd": 0.0,
        "license": "generated",
        "author": "soundbook_pipeline",
        "source_url": "godot_pixel/asset_pipeline/gen_moto_rider.py",
        "input_hash": hashlib.sha256(blob).hexdigest()[:16],
        "created_at": "2026-12-07T00:00:00Z",
    }
    (folder / "source.json").write_text(json.dumps(source, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return folder


def _lift_trailing_boot(sprite: np.ndarray, lift: int) -> np.ndarray:
    """Raise the rear boot. The forward boot stays on the ground and takes the weight."""
    arr = sprite.copy()
    if lift <= 0:
        return arr
    boot = np.zeros(arr.shape[:2], dtype=bool)
    boot[84:, :38] = arr[84:, :38, 3] == 255
    saved = arr.copy()
    arr[boot] = 0
    # Drop the shin stub that would otherwise hang below the raised boot.
    stub = np.zeros(arr.shape[:2], dtype=bool)
    stub[78:84, :38] = arr[78:84, :38, 3] == 255
    arr[stub] = 0
    ys, xs = np.nonzero(boot)
    for y, x in zip(ys, xs):
        ny = int(y) - int(lift)
        if 0 <= ny < arr.shape[0]:
            arr[ny, int(x)] = saved[int(y), int(x)]
    jean = np.array([42, 60, 80, 255], dtype=np.uint8)
    boot_xs = {int(x) for x in xs}
    for x in sorted(boot_xs):
        col = np.nonzero(arr[:, x, 3] == 255)[0]
        if len(col) < 2:
            continue
        gaps = np.where(np.diff(col) > 1)[0]
        for gap in gaps:
            y0 = int(col[gap]) + 1
            y1 = int(col[gap + 1])
            if 0 < y1 - y0 <= 10 and y0 > 60:
                arr[y0:y1, x] = jean
    return arr


def write_moto_calibration(root: Path) -> dict:
    layout = moto_side_layout("honda_cbr600rr_2021")
    sheet = np.asarray(Image.open(root / "library" / "props" / "sport_moto" / "sheet.png").convert("RGBA"))
    measured = measure_sprite(sheet)
    char = json.loads((root / "library" / "characters" / PERSON_ID / "character.json").read_text(encoding="utf-8"))
    foot = (int(char["foot"][0]), int(char["foot"][1]))
    idle = _char_frame(root, 1, 0)
    actor = _measure_actor(idle)
    design_ratio = design_height_ratio("honda_cbr600rr_2021")
    image_ratio = actor["height_px"] / measured["height"]
    height_error = ratio_error(image_ratio, design_ratio)
    length_error = ratio_error(measured["width"], layout["length_px"])
    contacts = measured["contacts"]
    wheelbase = abs(contacts[-1] - contacts[0]) if len(contacts) >= 2 else None
    wheel_error = None if wheelbase is None else ratio_error(wheelbase, layout["wheelbase_px"])
    ground = 140
    canvas = _road(420, 200, ground)
    _blit(canvas, idle, foot, (70, ground))
    _blit(canvas, sheet, tuple(layout["foot"]), (230, ground))
    scale_dir = root / "output" / "stage7" / "realism_pass" / "scale"
    _save(canvas, scale_dir / "ortho_moto_calibration_logical.png")
    _save(canvas, scale_dir / "ortho_moto_calibration.png", 4)
    report = {
        "model_id": "honda_cbr600rr_2021",
        "person_px": actor["height_px"],
        "car_height_px": measured["height"],
        "image_height_ratio": image_ratio,
        "design_height_ratio": design_ratio,
        "height_ratio_error": height_error,
        "car_width_px": measured["width"],
        "length_px": layout["length_px"],
        "length_error": length_error,
        "wheelbase_px": wheelbase,
        "wheelbase_design_px": layout["wheelbase_px"],
        "wheelbase_error": wheel_error,
        "rider_anchors": "none; parked sprite has no pelvis, handlebar or footpeg anchor",
    }
    lines = [
        "# 运动摩托同深度校准",
        "",
        f"成像车高 {measured['height']} px，设计 {layout['height_px']} px。",
        f"人高 {actor['height_px']} px，成像人/车 {image_ratio:.4f}，设计 {design_ratio:.4f}，"
        f"高度比相对误差 {height_error * 100:.2f}%。",
        f"成像车长 {measured['width']} px，设计 {layout['length_px']} px，相对误差 {length_error * 100:.2f}%。",
        f"成像轴距 {wheelbase} px，设计 {layout['wheelbase_px']} px，"
        f"相对误差 {0 if wheel_error is None else wheel_error * 100:.2f}%。",
        "",
        "停着的侧视没有骑手。原先的道具也没有骨盆、手把、脚踏锚点，所以这张图只校车，不补骑手动作。",
        "图：`scale/ortho_moto_calibration.png`。",
        "",
    ]
    (scale_dir / "moto_calibration.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def write_exit_sequence(root: Path) -> None:
    """Leading foot bears weight on the ground; the trailing boot is still up on the sill."""
    layout = side_layout("wasteland_compact_suv")
    sheet = np.asarray(Image.open(root / "library" / "props" / layout["prop_id"] / "sheet.png").convert("RGBA"))
    cell_h = layout["cell"][1]
    opened = sheet[cell_h:cell_h * 2]
    char = json.loads((root / "library" / "characters" / PERSON_ID / "character.json").read_text(encoding="utf-8"))
    foot = (int(char["foot"][0]), int(char["foot"][1]))
    exit0 = _char_frame(root, 82, 0)
    exit_stand = _char_frame(root, 82, 4)
    sill_lift = int(layout["ground_y"] - layout["sill_y"])
    planted = _lift_trailing_boot(exit0, sill_lift)
    dropping = _lift_trailing_boot(exit0, max(10, sill_lift - 6))
    ground = 158
    vehicle_x = 150
    car_left = vehicle_x - layout["foot"][0]
    door_left = car_left + layout["latch_x"]
    wheel_left = car_left + layout["front_contact"][0] - layout["wheel_radius"]
    # Forward boot is about 20px to the right of the foot anchor. Keep it off the front tyre.
    person_x = min(door_left + 14, wheel_left - 22)

    def scene(actor: np.ndarray, actor_x: int) -> np.ndarray:
        frame = _road(360, 180, ground)
        _blit(frame, opened, tuple(layout["foot"]), (vehicle_x, ground))
        _blit(frame, actor, foot, (actor_x, ground))
        return frame

    frames = [
        ("01_leading_foot_bears_weight", scene(planted, person_x)),
        ("02_trailing_foot_comes_down", scene(dropping, person_x + 4)),
        ("03_weight_out_and_stand", scene(exit_stand, person_x - 24)),
    ]
    out = root / "output" / "stage7" / "realism_pass" / "scale" / "exit_sequence"
    for name, frame in frames:
        _save(frame, out / f"{name}.png", 4)
        _save(frame, out / f"{name}_logical.png", 1)
