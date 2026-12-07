#!/usr/bin/env python3
"""Side-view wasteland SUV whose driver door opens and whose driver climbs in and out.

The body comes from one AI side elevation (.cache/side_vehicles_v2/suv_flat_7702.png):
keyed off its green screen, averaged over 5x5 blocks and snapped to a fitted palette.
The car faces left, so the camera sees the driver's side of a left-hand-drive car.

Door, cabin, driver and wheels are composited per frame at sprite resolution, so only the
moving parts change between frames. The driver is drawn by the character rig
(gen_cinematic_characters.render_pose), which keeps him the same person as the walking sprite.

Run from godot_pixel:
    python asset_pipeline/gen_wasteland_suv_side.py [--review PNG]
    python asset_pipeline/gen_wasteland_suv_side.py --driver <char_id>     # any traced character at the wheel

With --driver the same car is built as library/props/wasteland_suv_side__<char_id>: the driver in
the door sequence and behind the glass is cut from that character's own sprite sheet, so whoever
walks up to the door is the person who gets in.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

import gen_cinematic_characters as rig  # noqa: E402

ROOT = PIPELINE.parent
LIBRARY = ROOT / "library" / "props"
PALETTES = ROOT / "palettes"
RAW = PIPELINE / ".cache" / "side_vehicles_v2" / "suv_flat_7702.png"
PROP_ID = "wasteland_suv_side"
HERO_ID = "apoc_survivor"
CREATED_AT = "2026-12-08T00:00:00Z"

BLOCK = 5                                # raw pixels per sprite pixel
CROP = (25, 415, 965, 865)               # raw box that becomes the sprite, front bumper to spare wheel
SPRITE_W = (CROP[2] - CROP[0]) // BLOCK  # 188
SPRITE_H = (CROP[3] - CROP[1]) // BLOCK  # 90
CELL_W, CELL_H = 224, 96
OFF_X, OFF_Y = 32, 6                     # sprite origin inside the cell; the left margin holds the headlight beam
GROUND = SPRITE_H - 1                    # tyre contact row in sprite space


def _sx(raw_x: float) -> float:
    return (raw_x - CROP[0]) / BLOCK


def _sy(raw_y: float) -> float:
    return (raw_y - CROP[1]) / BLOCK


# Raw-image landmarks, read off a gridded print of the source.
RAW_WHEELS = ((236, 770), (772, 770))
RAW_WHEEL_R = 96
FOOT = (OFF_X + int(round((_sx(RAW_WHEELS[0][0]) + _sx(RAW_WHEELS[1][0])) / 2)), OFF_Y + GROUND)  # mid wheelbase
# Driver door in sprite space: front-hinged at the A pillar (raw x 393), rear edge at the B pillar (raw x 598).
DOOR_X0, DOOR_X1 = int(round(_sx(393))), int(_sx(598))                # 74, 114
DOOR_Y0, DOOR_Y1 = int(round(_sy(465))), int(_sy(706))                # 10, 58
BELT_Y = int(_sy(565))                                                # 30
DOOR_POLY = (
    (DOOR_X0, DOOR_Y1), (DOOR_X0, BELT_Y), (int(round(_sx(440))), DOOR_Y0), (DOOR_X1, DOOR_Y0), (DOOR_X1, DOOR_Y1),
)
SILL_Y = DOOR_Y1 - 1                     # last cabin row a seated leg can show on
HANDLE = (DOOR_X0 + 30, 37)
LAMP = (int(_sx(48)), int(_sy(620)))     # front face of the headlamp
DOOR_OPEN_DEG = 72.0

STAND_X = DOOR_X0 + 39                   # hip column of the driver standing at the door
SEAT_X = DOOR_X0 + 33                    # hip column once seated
SEQ_FPS = 12
DRIVE_FRAMES = 6
WHEEL_STEP_DEG = 15.0

CABIN = (24, 22, 30)
CABIN_FLOOR = (14, 12, 18)
FAR_GLASS = (116, 88, 76)
SEAT = (52, 50, 44)
SEAT_LIT = (80, 76, 62)
DASH = (46, 42, 42)
DASH_LIT = (70, 64, 60)
WHEEL_RIM = (16, 14, 20)
DOOR_EDGE = (40, 38, 38)
GLASS_TINT = (170, 186, 180)
BEAM = (255, 238, 170)
BEAM_CORE = (255, 250, 220)
INSIDE_SHADE = 0.84


def _tint() -> tuple[int, int, int]:
    """The scene tint the player multiplies onto live actors in the apocalypse scenes."""
    doc = json.loads((PALETTES / "apocalypse.json").read_text(encoding="utf-8"))
    text = doc["roles"]["actor_tint"].lstrip("#")
    return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))


# ---------------------------------------------------------------- body

def _key_raw(raw: np.ndarray) -> np.ndarray:
    """True where the raw pixel belongs to the car or its contact shadow."""
    r = raw[..., 0].astype(np.int32)
    g = raw[..., 1].astype(np.int32)
    b = raw[..., 2].astype(np.int32)
    rows = np.arange(raw.shape[0])[:, None]
    green = (np.abs(r - 131) <= 34) & (np.abs(g - 160) <= 34) & (np.abs(b - 100) <= 34)
    sand = (rows >= 800) & (r > 180) & (g > 160) & (b > 100)
    below = rows >= 868
    # fromarray shares the read-only array buffer and floodfill silently does nothing on it, so copy.
    backdrop = Image.fromarray(((green | sand | below) * 255).astype(np.uint8), "L").copy()
    last = raw.shape[0] - 1
    seeds = [(0, 0), (last, 0), (0, last), (last, last), (last // 2, 0), (0, last // 2), (last, last // 2)]
    # The contact shadow walls off the screen and sand under the chassis, so seed that pocket too.
    (front_x, _), (rear_x, _) = RAW_WHEELS
    seeds += [(x, y) for x in range(front_x + RAW_WHEEL_R + 10, rear_x - RAW_WHEEL_R - 10, 16) for y in (792, 832)]
    for seed in seeds:
        if backdrop.getpixel(seed) == 255:
            ImageDraw.floodfill(backdrop, seed, 128)
    alpha = np.asarray(backdrop) != 128
    # A bright green stick under the body is a generator artefact, not part of the car.
    stray = (rows > 730) & (g > r + 60) & (g > b + 60)
    return alpha & ~stray


def _reduce(raw: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """Average opaque raw pixels over BLOCK x BLOCK cells. Returns float RGB plus a bool alpha plane."""
    x0, y0, x1, y1 = CROP
    box = raw[y0:y1, x0:x1].astype(np.float64)
    mask = alpha[y0:y1, x0:x1].astype(np.float64)
    colors = box.reshape(SPRITE_H, BLOCK, SPRITE_W, BLOCK, 3)
    weights = mask.reshape(SPRITE_H, BLOCK, SPRITE_W, BLOCK)
    total = weights.sum(axis=(1, 3))
    mean = (colors * weights[..., None]).sum(axis=(1, 3)) / np.maximum(total, 1.0)[..., None]
    out = np.zeros((SPRITE_H, SPRITE_W, 4), dtype=np.float64)
    out[..., :3] = mean
    out[..., 3] = total >= (BLOCK * BLOCK) / 2
    return out


def _snap(sprite: np.ndarray, colors: int = 30) -> np.ndarray:
    """Median-cut the opaque pixels so the body reads as flat pixel art."""
    opaque = sprite[..., 3] > 0
    rgb = np.clip(sprite[..., :3], 0, 255).astype(np.uint8)
    strip = Image.fromarray(rgb[opaque].reshape(1, -1, 3), "RGB")
    reduced = strip.quantize(colors=colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).convert("RGB")
    out = np.zeros((SPRITE_H, SPRITE_W, 4), dtype=np.uint8)
    out[opaque, :3] = np.asarray(reduced).reshape(-1, 3)
    out[opaque, 3] = 255
    return out


def load_body(raw: np.ndarray | None = None) -> np.ndarray:
    if raw is None:
        with Image.open(RAW) as handle:
            raw = np.asarray(handle.convert("RGB"))
    return _snap(_reduce(raw, _key_raw(raw)))


def _wheel_centers() -> list[tuple[float, float]]:
    return [(_sx(x), _sy(y)) for x, y in RAW_WHEELS]


def wheel_frames() -> list[np.ndarray]:
    """The body re-reduced with both wheels turned, one sprite per rotation step."""
    with Image.open(RAW) as handle:
        source = handle.convert("RGB")
    frames = []
    for step in range(DRIVE_FRAMES):
        turned = source.copy()
        for cx, cy in RAW_WHEELS:
            box = (cx - RAW_WHEEL_R, cy - RAW_WHEEL_R, cx + RAW_WHEEL_R, cy + RAW_WHEEL_R)
            disc = source.crop(box).rotate(step * WHEEL_STEP_DEG, resample=Image.Resampling.BICUBIC)
            hole = Image.new("L", disc.size, 0)
            ImageDraw.Draw(hole).ellipse((4, 4, disc.size[0] - 5, disc.size[1] - 5), fill=255)
            turned.paste(disc, box[:2], hole)
        frames.append(load_body(np.asarray(turned)))
    return frames


def _wheel_mask() -> np.ndarray:
    ys, xs = np.mgrid[0:SPRITE_H, 0:SPRITE_W]
    mask = np.zeros((SPRITE_H, SPRITE_W), dtype=bool)
    radius = RAW_WHEEL_R / BLOCK - 0.8
    for cx, cy in _wheel_centers():
        mask |= (xs + 0.5 - cx) ** 2 + (ys + 0.5 - cy) ** 2 <= radius * radius
    return mask


# ---------------------------------------------------------------- door and cabin

def _poly_mask(points) -> np.ndarray:
    image = Image.new("L", (SPRITE_W, SPRITE_H), 0)
    ImageDraw.Draw(image).polygon(points, fill=255)
    return np.asarray(image) > 0


def _glass_mask(body: np.ndarray, door: np.ndarray) -> np.ndarray:
    """Door glass: the pale, unsaturated panes above the belt line."""
    rgb = body[..., :3].astype(np.int32)
    pale = (rgb.min(axis=2) > 150) & (rgb.max(axis=2) - rgb.min(axis=2) < 44)
    rows = np.arange(SPRITE_H)[:, None]
    return door & pale & (rows < BELT_Y) & (rows > DOOR_Y0 + 1)


def paint_cabin(canvas: np.ndarray, door: np.ndarray) -> None:
    """Fill the door opening with the cabin seen through it."""
    layer = Image.new("RGB", (SPRITE_W, SPRITE_H), CABIN)
    draw = ImageDraw.Draw(layer)
    x = DOOR_X0                                                              # door-local columns below
    draw.rectangle((x + 3, 13, x + 38, 28), fill=FAR_GLASS)                  # far side window
    draw.rectangle((x + 10, 12, x + 11, 29), fill=CABIN)                     # far A pillar
    draw.rectangle((x, 54, x + 40, DOOR_Y1), fill=CABIN_FLOOR)
    draw.polygon(((x, 31), (x + 13, 31), (x + 16, 36), (x + 16, 45), (x, 45)), fill=DASH)
    draw.line(((x, 31), (x + 13, 31)), fill=DASH_LIT)
    draw.line(((x + 17, 30), (x + 20, 41)), fill=WHEEL_RIM, width=2)         # steering wheel, seen edge on
    draw.line(((x + 19, 40), (x + 15, 43)), fill=WHEEL_RIM, width=2)         # steering column
    draw.rectangle((x + 34, 20, x + 38, 51), fill=SEAT)                      # seat back
    draw.line(((x + 34, 20), (x + 34, 51)), fill=SEAT_LIT)
    draw.rectangle((x + 34, 15, x + 38, 19), fill=SEAT)                      # headrest
    draw.line(((x + 34, 15), (x + 38, 15)), fill=SEAT_LIT)
    draw.rectangle((x + 22, 51, x + 38, 54), fill=SEAT)                      # cushion
    draw.line(((x + 22, 51), (x + 37, 51)), fill=SEAT_LIT)
    cabin = np.asarray(layer)
    canvas[door, :3] = cabin[door]
    canvas[door, 3] = 255


def swing_door(door_rgba: np.ndarray, glass: np.ndarray, degrees: float) -> tuple[np.ndarray, np.ndarray, int]:
    """Foreshorten the door about its front hinge. Returns pixels, glass mask and drawn width."""
    full = DOOR_X1 - DOOR_X0 + 1
    cos = math.cos(math.radians(degrees))
    width = full if degrees < 0.5 else max(5, int(round(full * cos)))
    columns = np.minimum(full - 1, ((np.arange(width) + 0.5) * full / width).astype(int))
    panel = door_rgba[:, columns].copy()
    pane = glass[:, columns].copy()
    if degrees >= 0.5:
        shade = 1.0 - 0.3 * math.sin(math.radians(degrees))
        panel[..., :3] = (panel[..., :3].astype(np.float64) * shade).astype(np.uint8)
    if degrees >= 35.0:
        # Free edge of an open door: the thickness of the shell faces the camera.
        edge = panel[:, width - 2:, 3] > 0
        panel[:, width - 2:, :3][edge] = DOOR_EDGE
        pane[:, width - 2:] = False
    return panel, pane, width


def tint_glass(canvas: np.ndarray, pane: np.ndarray) -> None:
    """Lay a pale sheen over whatever shows through the glass."""
    ys, xs = np.nonzero(pane)
    for y, x in zip(ys, xs):
        weight = 0.4 if (x - y) % 9 == 0 else 0.16
        behind = canvas[y, x, :3].astype(np.float64)
        canvas[y, x, :3] = (behind * (1.0 - weight) + np.array(GLASS_TINT) * weight).astype(np.uint8)
        canvas[y, x, 3] = 255


# ---------------------------------------------------------------- driver

def _stand_pose() -> dict:
    return rig.pose_at("idle", 0, 4, "side")


def _keys() -> dict:
    """Authored key poses. Arm tuples are hand offsets from the shoulder (forward, down)."""
    stand = _stand_pose()

    def key(**changes) -> dict:
        pose = dict(stand)
        pose.update(changes)
        return pose

    seated = dict(hip_drop=-2.0, foot_a=(17.0, 22.0), foot_b=(15.0, 21.0), hunch=0.5, head_dy=0.0)
    return {
        "stand": key(),
        # Hand on the handle, 9 px ahead of the hip and 37 px down the door.
        "reach": key(arm_a=(11.6, 5.6), lean=1.2),
        "pull": key(arm_a=(13.2, 5.6), lean=1.8),
        "free": key(arm_a=(5.0, 15.0), lean=0.5),
        # Far foot up onto the sill, near hand reaching into the cabin.
        "leg_in": key(foot_b=(8.0, 24.0), arm_a=(18.0, 4.0), arm_b=(8.0, 14.0), lean=2.5, hunch=1.0),
        # Hips onto the seat, head ducked under the roof rail, near foot leaving the ground.
        "slide": key(hip_drop=-2.0, hunch=2.0, head_dy=1.5, lean=2.0, foot_b=(15.0, 21.0), foot_a=(-2.0, 6.0),
                     arm_a=(18.6, 6.0), arm_b=(14.0, 8.0)),
        "leg_two": key(hip_drop=-2.0, hunch=1.2, head_dy=0.8, lean=1.0, foot_b=(15.0, 21.0), foot_a=(10.0, 26.0),
                       arm_a=(18.6, 7.0), arm_b=(16.0, 7.0)),
        "seat": key(arm_a=(18.6, 7.6), arm_b=(17.0, 6.0), **seated),
        "grab": key(arm_a=(21.0, 8.0), arm_b=(17.0, 6.0), lean=4.5, **seated),
        "shut": key(arm_a=(8.0, 7.0), arm_b=(17.0, 6.0), lean=0.8, **seated),
    }


def _mix(a: dict, b: dict, t: float) -> dict:
    out = {}
    for name, va in a.items():
        vb = b[name]
        if isinstance(va, tuple) and isinstance(vb, tuple):
            out[name] = tuple(va[i] + (vb[i] - va[i]) * t for i in range(len(va)))
        elif isinstance(va, (int, float)) and isinstance(vb, (int, float)):
            out[name] = va + (vb - va) * t
        else:
            out[name] = vb if t >= 0.5 else va   # optional pose entries (None or a knee hint) do not blend
    return out


def _ease(t: float) -> float:
    return t * t * (3.0 - 2.0 * t)


def enter_timeline() -> list[dict]:
    """One entry per 12 fps frame: pose, hip column, door angle and which body parts are already inside."""
    k = _keys()
    frames: list[dict] = []

    def add(pose, x=STAND_X, door=0.0, inside=()):
        frames.append({"pose": pose, "x": float(x), "door": float(door), "inside": frozenset(inside)})

    def blend(a, b, steps, **kw):
        for i in range(1, steps + 1):
            t = _ease(i / steps)
            add(_mix(k[a], k[b], t), **{name: (fn(t) if callable(fn) else fn) for name, fn in kw.items()})

    everything = ("far_leg", "near_leg", "body")
    add(k["stand"])
    add(k["stand"])
    blend("stand", "reach", 3)
    blend("reach", "pull", 2, door=lambda t: 20.0 * t)
    blend("pull", "free", 4, door=lambda t: 20.0 + (DOOR_OPEN_DEG - 20.0) * t)
    blend("free", "leg_in", 2, door=DOOR_OPEN_DEG)
    frames[-1]["inside"] = frozenset(("far_leg",))
    blend("leg_in", "slide", 3, door=DOOR_OPEN_DEG, inside=("far_leg", "body"),
          x=lambda t: STAND_X + (SEAT_X + 1 - STAND_X) * t)
    blend("slide", "leg_two", 2, door=DOOR_OPEN_DEG, inside=("far_leg", "body"),
          x=lambda t: SEAT_X + 1 - t)
    blend("leg_two", "seat", 3, door=DOOR_OPEN_DEG, inside=everything, x=SEAT_X)
    blend("seat", "grab", 3, door=DOOR_OPEN_DEG, inside=everything, x=SEAT_X)
    blend("grab", "shut", 4, door=lambda t: DOOR_OPEN_DEG * (1.0 - t), inside=everything, x=SEAT_X)
    blend("shut", "seat", 4, inside=everything, x=SEAT_X)
    return frames


class Driver:
    """Renders the hero in a pose, facing left, tinted like the live actor."""

    char_id = HERO_ID
    cell_w, cell_h, foot_y = rig.CELL_W, rig.CELL_H, rig.FOOT_Y
    anchor_x = 31           # hip column of the flipped rig cell

    def __init__(self) -> None:
        self.spec = rig.prepared_spec(HERO_ID)
        self.tint = np.array(_tint(), dtype=np.int32)

    def timeline(self) -> list[dict]:
        return enter_timeline()

    def layer(self, pose: dict, parts, shade: float = 1.0) -> np.ndarray:
        buf, _ = rig.render_pose(self.spec, pose, "side", parts=parts)
        image = rig._rgba(buf.idx, self.spec["palette"])[:, ::-1].copy()
        rgb = image[..., :3].astype(np.int32) * self.tint // 255
        image[..., :3] = np.clip(rgb * shade, 0, 255).astype(np.uint8)
        return image


class SheetDriver:
    """A traced character at the wheel: his own sprite cells, facing left, tinted like the live actor.

    A traced character has no rig to pose, so getting in is staged with what the sheet has: he
    stands at the door, reaches for it, steps across into the opening with his upper body first
    and draws his legs in after it. Seated he is at standing height (the cab is that tall), cut
    off by the sill and the door.
    """

    HIP_ABOVE_FEET = 37     # sprite rows from the soles to the hip of a 75 px figure

    def __init__(self, char_id: str) -> None:
        folder = ROOT / "library" / "characters" / char_id
        self.char_id = char_id
        self.doc = json.loads((folder / "character.json").read_text(encoding="utf-8"))
        self.sheet = np.asarray(Image.open(folder / "sheet.png").convert("RGBA"))
        self.cell_w, self.cell_h = (int(value) for value in self.doc["cell"])
        foot_x, self.foot_y = (int(value) for value in self.doc["foot"])
        self.anchor_x = self.cell_w - 1 - foot_x
        self.tint = np.array(_tint(), dtype=np.int32)

    def _cell(self, action: str, index: int) -> np.ndarray:
        spec = self.doc["actions"][action]
        row = int(spec["directions"]["side"]["row"])
        index = min(max(0, index), int(spec["frames"]) - 1)
        cell = self.sheet[row * self.cell_h:(row + 1) * self.cell_h, index * self.cell_w:(index + 1) * self.cell_w]
        return cell[:, ::-1].copy()

    def timeline(self) -> list[dict]:
        """One entry per 12 fps frame, in the shape enter_timeline() gives for the rig."""
        actions = self.doc["actions"]
        stand = ("idle", 0, 1.0)
        reach = ("use", int(actions["use"]["frames"]) - 1, 1.0) if "use" in actions else stand
        frames: list[dict] = []

        def add(pose, x=STAND_X, door=0.0, inside=()):
            frames.append({"pose": pose, "x": float(x), "door": float(door), "inside": frozenset(inside)})

        everything = ("far_leg", "near_leg", "body")
        add(stand)
        add(stand)
        for _ in range(3):
            add(reach)
        for step in (1, 2):
            add(reach, door=20.0 * _ease(step / 2))
        for step in range(1, 5):
            add(stand, door=20.0 + (DOOR_OPEN_DEG - 20.0) * _ease(step / 4))
        for step in range(1, 4):       # the upper body crosses into the opening, the feet come off the ground
            add(("idle", 0, 1.0 - 0.3 * step), x=STAND_X + (SEAT_X - STAND_X) * _ease(step / 3),
                door=DOOR_OPEN_DEG, inside=("body",))
        for _ in range(4):
            add(stand, x=SEAT_X, door=DOOR_OPEN_DEG, inside=everything)
        for step in range(1, 5):
            add(stand, x=SEAT_X, door=DOOR_OPEN_DEG * (1.0 - _ease(step / 4)), inside=everything)
        for _ in range(4):
            add(stand, x=SEAT_X, inside=everything)
        return frames

    def layer(self, pose, parts, shade: float = 1.0) -> np.ndarray:
        action, index, legs = pose
        parts = {parts} if isinstance(parts, str) else set(parts)
        image = self._cell(action, index)
        hip = self.foot_y - self.HIP_ABOVE_FEET
        if "body" not in parts:
            image[:hip] = 0
        if "near_leg" not in parts:
            image[hip:] = 0
        else:
            # A leg being lifted in is shown shorter: its lower part is already out of sight.
            image[hip + int(round(self.HIP_ABOVE_FEET * max(0.0, min(1.0, legs)))) + 1:] = 0
        rgb = image[..., :3].astype(np.int32) * self.tint // 255
        image[..., :3] = np.clip(rgb * shade, 0, 255).astype(np.uint8)
        return image


# ---------------------------------------------------------------- compositing

class Compositor:
    def __init__(self, driver=None) -> None:
        self.body = load_body()
        self.door_mask = _poly_mask(DOOR_POLY)
        self.glass = _glass_mask(self.body, self.door_mask)
        door = self.body.copy()
        door[~self.door_mask] = 0
        door[self.glass] = 0
        self.door_rgba = door[:, DOOR_X0:DOOR_X1 + 1].copy()
        self.door_glass = self.glass[:, DOOR_X0:DOOR_X1 + 1].copy()
        self.driver = driver or Driver()
        self.wheels = wheel_frames()
        self.wheel_mask = _wheel_mask()
        rows = np.arange(SPRITE_H)[:, None]
        self.cabin_clip = self.door_mask & (rows <= SILL_Y)

    def _paste_hero(self, cell: np.ndarray, image: np.ndarray, hip_x: float, clip: np.ndarray | None) -> None:
        """The driver's cell (flipped to face left, anchored on his hip column and soles) onto the vehicle cell."""
        left = OFF_X + int(round(hip_x)) - self.driver.anchor_x
        top = OFF_Y + GROUND - self.driver.foot_y
        for y in range(self.driver.cell_h):
            cy = top + y
            if not 0 <= cy < CELL_H:
                continue
            for x in range(self.driver.cell_w):
                if image[y, x, 3] == 0:
                    continue
                cx = left + x
                if not 0 <= cx < CELL_W:
                    continue
                if clip is not None:
                    sx, sy = cx - OFF_X, cy - OFF_Y
                    if not (0 <= sx < SPRITE_W and 0 <= sy < SPRITE_H and clip[sy, sx]):
                        continue
                cell[cy, cx] = image[y, x]

    def frame(self, *, door: float = 0.0, entry: dict | None = None, wheel: int = 0, lights: bool = False) -> np.ndarray:
        sprite = self.body.copy()
        if wheel:
            sprite[self.wheel_mask] = self.wheels[wheel % DRIVE_FRAMES][self.wheel_mask]
        paint_cabin(sprite, self.door_mask)
        cell = np.zeros((CELL_H, CELL_W, 4), dtype=np.uint8)
        cell[OFF_Y:OFF_Y + SPRITE_H, OFF_X:OFF_X + SPRITE_W] = sprite
        outside = []
        if entry is not None:
            for part in ("far_leg", "body", "near_leg"):
                if part in entry["inside"]:
                    image = self.driver.layer(entry["pose"], part, INSIDE_SHADE)
                    self._paste_hero(cell, image, entry["x"], self.cabin_clip)
                else:
                    outside.append(part)
        panel, pane, width = swing_door(self.door_rgba, self.door_glass, door)
        region = cell[OFF_Y:OFF_Y + SPRITE_H, OFF_X + DOOR_X0:OFF_X + DOOR_X0 + width]
        solid = panel[..., 3] > 0
        region[solid] = panel[solid]
        tint_glass(region, pane)
        if outside:
            image = self.driver.layer(entry["pose"], outside)
            self._paste_hero(cell, image, entry["x"], None)
        if lights:
            self._beam(cell)
        return cell

    def _beam(self, cell: np.ndarray) -> None:
        """A lit headlamp: the lens glows. The beam itself is light, so the player paints it
        over the road from the state's `beam` entry instead of it being pixels of the car."""
        lamp_x, lamp_y = OFF_X + LAMP[0], OFF_Y + LAMP[1]
        cell[lamp_y - 2:lamp_y + 3, lamp_x:lamp_x + 3] = (*BEAM_CORE, 255)
        cell[lamp_y - 1:lamp_y + 2, lamp_x - 1] = (*BEAM, 255)


def beam_spec() -> dict:
    """Where the low beam starts, relative to the prop's foot, and how far it reaches."""
    return {
        "from": [OFF_X + LAMP[0] - 1 - FOOT[0], OFF_Y + LAMP[1] - FOOT[1]],
        "dir": -1,
        "reach": 150,
        "alpha": 0.3,
        "color": "#fff0c8",
    }


# ---------------------------------------------------------------- sheet

def build(out_root: Path = LIBRARY, review: Path | None = None, driver_id: str | None = None) -> Path:
    driver = SheetDriver(driver_id) if driver_id else Driver()
    prop_id = f"{PROP_ID}__{driver_id}" if driver_id else PROP_ID
    comp = Compositor(driver)
    timeline = driver.timeline()
    seated = timeline[-1]
    enter = [comp.frame(door=entry["door"], entry=entry) for entry in timeline]
    rows = [
        ("default", [comp.frame()], 1, False),
        ("door_open", [comp.frame(door=DOOR_OPEN_DEG)], 1, False),
        ("occupied", [comp.frame(entry=seated)], 1, False),
        ("headlights_on", [comp.frame(entry=seated, lights=True)], 1, False),
        ("enter_seq", enter, SEQ_FPS, False),
        ("exit_seq", enter[::-1], SEQ_FPS, False),
        ("driving", [comp.frame(entry=seated, wheel=step) for step in range(DRIVE_FRAMES)], 24, True),
        ("driving_lights", [comp.frame(entry=seated, lights=True, wheel=step) for step in range(DRIVE_FRAMES)], 24, True),
    ]
    lit = {"headlights_on", "driving_lights"}
    columns = max(len(frames) for _, frames, _, _ in rows)
    sheet = np.zeros((len(rows) * CELL_H, columns * CELL_W, 4), dtype=np.uint8)
    states = {}
    for row, (name, frames, fps, loop) in enumerate(rows):
        for index, frame in enumerate(frames):
            sheet[row * CELL_H:(row + 1) * CELL_H, index * CELL_W:(index + 1) * CELL_W] = frame
        states[name] = {"row": row, "frames": len(frames), "fps": fps, "loop": loop}
        if name in lit:
            states[name]["beam"] = beam_spec()
    folder = out_root / prop_id
    folder.mkdir(parents=True, exist_ok=True)
    sheet_path = folder / "sheet.png"
    Image.fromarray(sheet, "RGBA").save(sheet_path)

    def cell_point(x: float, y: float) -> list[int]:
        return [int(round(OFF_X + x)), int(round(OFF_Y + y))]

    stand = cell_point(STAND_X, GROUND)
    handle = cell_point(*HANDLE)
    seat = cell_point(SEAT_X, 49)
    wheels = [cell_point(x, GROUND) for x, _ in _wheel_centers()]
    doc = {
        "schema_version": 1,
        "prop_id": prop_id,
        "title": "废土越野车侧视（可开门上下车）",
        "role": "vehicle",
        "era": "post_apoc",
        "world": "apocalypse",
        "style_tier": "production_v2",
        "allowed_roles": ["vehicle", "prop"],
        "deprecated": False,
        "tags": ["suv", "side", "post_apoc", "door_sequence"],
        "holdable": False,
        "states": states,
        "cell": [CELL_W, CELL_H],
        "foot": [FOOT[0], FOOT[1]],
        "shadow_w": 0,
        "facing": -1,
        "seat_space": "cell",
        "seat": {"x": seat[0], "y": seat[1]},
        "door_anchor": {"x": stand[0], "y": stand[1]},
        "door_anchor_role": "feet_beside_driver_door",
        "stand_point": {"x": stand[0], "y": stand[1], "role": "feet_beside_driver_door"},
        "door_handle": {"x": handle[0], "y": handle[1], "role": "hand_on_handle"},
        # The driver in enter_seq / exit_seq is baked from this character's rig. While either
        # state plays, leave the live actor out of the shot; frame 0 of enter_seq is his idle pose.
        "door_sequence": {
            "actor": driver.char_id,
            "enter_state": "enter_seq",
            "exit_state": "exit_seq",
            "frames": len(enter),
            "fps": SEQ_FPS,
            "actor_facing": -1,
            "stand_offset": [stand[0] - FOOT[0], 0],
        },
        "landmarks": {
            "space": "cell",
            "origin": "top_left",
            "y_axis": "down",
            "front_contact": wheels[0],
            "rear_contact": wheels[1],
            "door_hinge": cell_point(DOOR_X0, BELT_Y),
            "door_handle": handle,
            "sill": cell_point(SEAT_X, SILL_Y),
            "seat_surface": cell_point(SEAT_X, 51),
            "stand_point": stand,
        },
    }
    (folder / "prop.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    sidecar = RAW.with_name(RAW.name + ".json")
    record = json.loads(sidecar.read_text(encoding="utf-8")) if sidecar.is_file() else {}
    source = {
        "origin": "ai_reference_pixelized",
        "provider": str(record.get("provider") or "cache"),
        "model": str(record.get("model") or "unknown"),
        "prompt": str(record.get("prompt") or "")[:240],
        "seed": int(record.get("seed") or 0),
        "cost_usd": 0.0,
        "license": "generated_internal",
        "author": "soundbook_pipeline",
        "source_url": "godot_pixel/asset_pipeline/gen_wasteland_suv_side.py",
        "input_hash": hashlib.sha256(RAW.read_bytes()).hexdigest()[:16],
        "created_at": CREATED_AT,
    }
    (folder / "source.json").write_text(json.dumps(source, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if review is not None:
        _write_review(rows, review)
    return folder


def _write_review(rows, path: Path) -> None:
    """Every frame on a neutral ground, tripled, for eyeballing."""
    tiles = []
    for name, frames, _fps, _loop in rows:
        for index, frame in enumerate(frames):
            tile = Image.new("RGB", (CELL_W, CELL_H + 6), (92, 96, 112))
            ImageDraw.Draw(tile).rectangle((0, FOOT[1] + 1, CELL_W, CELL_H + 6), fill=(60, 62, 72))
            tile.paste(Image.fromarray(frame, "RGBA"), (0, 0), Image.fromarray(frame, "RGBA"))
            ImageDraw.Draw(tile).text((2, 0), f"{name} {index}", fill=(255, 255, 0))
            tiles.append(tile)
    columns = 4
    count = len(tiles)
    board = Image.new("RGB", (columns * CELL_W, ((count + columns - 1) // columns) * (CELL_H + 6)), (30, 30, 36))
    for index, tile in enumerate(tiles):
        board.paste(tile, ((index % columns) * CELL_W, (index // columns) * (CELL_H + 6)))
    path.parent.mkdir(parents=True, exist_ok=True)
    board.resize((board.size[0] * 2, board.size[1] * 2), Image.NEAREST).save(path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=LIBRARY)
    parser.add_argument("--review", type=Path, default=None, help="Also write a tripled contact sheet of every frame.")
    parser.add_argument("--driver", help="A traced character to put at the wheel; builds <prop>__<char_id>.")
    args = parser.parse_args()
    print(f"built {build(args.out, args.review, args.driver)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
