#!/usr/bin/env python3
"""Bake Stage 7 cinematic adult character packs.

Target: 6–7 head-to-body pixel people on a 64×96 cell, foot locked at (32, 92).
The silhouettes are articulated (head, neck, torso, pelvis, arms, legs, boots)
with 3–4 tone materials, a 1px #1a1024 outline, and binary alpha. This is a
production sprite generator in the spirit of The Last Night / Flashback /
high-detail Metal Slug — tall adults, not 3.5-head LPC chibi sheets.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

from qc_pixels import measure_head_body  # noqa: E402

ROOT = PIPELINE.parent
LIBRARY = ROOT / "library" / "characters"
CONTACT = ROOT / "output" / "stage7" / "m1" / "cinematic_chars_contact.png"
CREATED_AT = "2026-12-07T00:00:00Z"

CELL_W = 64
CELL_H = 96
FOOT_X = 32
FOOT_Y = 92
SOLE_Y = 91  # last fill row; the outline pass plants the sole on row 92
CX = 32.0

GUN_ACTIONS = ("aim", "shoot", "aim_rifle", "shoot_rifle", "reload", "draw_weapon")
OUTLINE = "#1a1024"

# name, frames, fps, loop, stride, contact, transition_from, transition_to
ACTIONS = [
    ("idle", 4, 6, True, None, None, ["walk_stop", "run_stop", "alert_idle", "talk"], ["walk_start", "alert_idle", "talk", "draw_weapon"]),
    # Locomotion runs on ones (24 fps) so a planted foot holds its ground pixel:
    # the body advances stride px per film frame and the stance foot slides back by the same.
    ("walk", 24, 24, True, 2, None, ["walk_start", "idle"], ["walk_stop", "run"]),
    ("run", 16, 24, True, 4, None, ["walk", "walk_start"], ["run_stop"]),
    ("reach", 4, 8, False, None, None, ["idle"], ["use", "idle"]),
    ("use", 4, 8, False, None, None, ["reach", "idle"], ["idle"]),
    ("react", 4, 10, False, None, None, ["idle", "hit"], ["idle", "stagger"]),
    ("sit", 2, 2, True, None, None, ["idle"], ["idle"]),
    ("aim", 2, 6, False, None, None, ["draw_weapon", "alert_idle"], ["shoot", "idle"]),
    ("shoot", 4, 14, True, None, 1, ["aim"], ["aim", "reload"]),
    ("aim_rifle", 2, 6, False, None, None, ["draw_weapon"], ["shoot_rifle"]),
    ("shoot_rifle", 4, 14, True, None, 1, ["aim_rifle"], ["aim_rifle", "reload"]),
    ("slash", 6, 14, False, None, 2, ["draw_weapon", "idle"], ["idle", "parry"]),
    ("hit", 4, 12, False, None, None, ["idle"], ["stagger", "die"]),
    ("die", 6, 8, False, None, None, ["hit", "stagger"], []),
    ("ride", 4, 8, True, 8, None, ["car_enter"], ["car_exit"]),
    ("alert_idle", 4, 6, True, None, None, ["idle", "look_around"], ["draw_weapon", "crouch_cover", "idle"]),
    ("look_around", 6, 6, True, None, None, ["alert_idle", "idle"], ["alert_idle", "turn_side"]),
    ("turn_side", 4, 8, False, None, None, ["idle", "look_around"], ["walk_start", "idle"]),
    ("walk_start", 3, 12, False, 3, None, ["idle", "alert_idle"], ["walk"]),
    ("walk_stop", 3, 12, False, 3, None, ["walk"], ["idle"]),
    ("run_stop", 3, 12, False, 3, None, ["run"], ["idle", "alert_idle"]),
    ("crouch_cover", 3, 6, True, None, None, ["alert_idle", "walk"], ["idle", "aim"]),
    ("talk", 4, 8, True, None, None, ["idle"], ["gesture_point", "idle"]),
    ("gesture_point", 4, 8, False, None, None, ["talk", "idle"], ["idle"]),
    ("pickup_low", 5, 8, False, None, None, ["idle", "crouch_cover"], ["idle"]),
    ("door_open", 5, 8, False, None, None, ["idle", "walk_stop"], ["walk_start", "idle"]),
    ("car_enter", 5, 8, False, None, None, ["walk_stop", "idle"], ["ride"]),
    ("car_exit", 5, 8, False, None, None, ["ride"], ["idle", "walk_start"]),
    ("draw_weapon", 4, 10, False, None, None, ["idle", "alert_idle"], ["aim", "slash", "aim_rifle"]),
    ("reload", 6, 8, False, None, None, ["shoot", "shoot_rifle", "aim"], ["aim", "aim_rifle"]),
    ("probe_step", 4, 8, True, 3, None, ["alert_idle", "crouch_cover"], ["walk", "idle"]),
    ("parry", 5, 12, False, None, 2, ["idle", "alert_idle"], ["slash", "idle"]),
    ("dodge_back", 5, 12, False, 4, None, ["alert_idle", "idle"], ["idle", "parry"]),
    ("slash_heavy", 6, 12, False, None, 3, ["draw_weapon", "slash"], ["idle", "stagger"]),
    ("stagger", 5, 10, False, None, None, ["hit", "shoot"], ["idle", "die"]),
]


def _hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lower()
    return tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]


def _pad4(ramp: list[int]) -> list[int]:
    vals = list(ramp)
    while len(vals) < 4:
        vals.append(vals[-1])
    return vals[:4]


class SpritePalette:
    def __init__(self, name: str, groups: list[list[str] | str]):
        ordered: list[str] = []
        seen: set[str] = set()
        flat: list[str] = []
        for group in groups:
            flat.extend([group] if isinstance(group, str) else list(group))
        for color in flat:
            color = color.lower()
            if color not in seen:
                seen.add(color)
                ordered.append(color)
        if not ordered or ordered[0] != OUTLINE:
            raise RuntimeError(f"{name} palette must start with {OUTLINE}")
        if len(ordered) > 48:
            raise RuntimeError(f"{name} palette has {len(ordered)} colors")
        self.name = name
        self.hexes = ordered
        self.index = {color: i for i, color in enumerate(ordered)}
        self.rgb = [_hex_rgb(color) for color in ordered]

    def i(self, color: str) -> int:
        return self.index[color.lower()]

    def ramp(self, colors: list[str]) -> list[int]:
        return _pad4([self.i(color) for color in colors])

    def as_json(self) -> dict:
        return {
            "name": self.name,
            "colors": self.hexes,
            "roles": {
                "outline": OUTLINE,
                "shadow": "#00000066",
                "actor_tint": "#ffffff",
            },
        }


class Buf:
    """Index canvas. -1 is empty. Fills stay inside x=1..62, y=1..91 so the outline fits."""

    def __init__(self) -> None:
        self.idx = np.full((CELL_H, CELL_W), -1, np.int16)

    def copy(self) -> "Buf":
        other = Buf()
        other.idx = self.idx.copy()
        return other

    def pix(self, x: float, y: float, color: int, *, y_lo: int = 1, y_hi: int = SOLE_Y) -> None:
        xx = int(math.floor(float(x) + 0.5))
        yy = int(math.floor(float(y) + 0.5))
        if 1 <= xx <= 62 and y_lo <= yy <= y_hi and color >= 0:
            self.idx[yy, xx] = color

    def capsule(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        radius: float,
        ramp: list[int],
        *,
        y_lo: int = 1,
        y_hi: int = SOLE_Y,
    ) -> None:
        colors = np.array(_pad4(ramp), dtype=np.int16)
        r = max(0.6, float(radius))
        y_start = max(y_lo, int(math.floor(min(y0, y1) - r - 1)))
        y_end = min(y_hi, int(math.ceil(max(y0, y1) + r + 1)))
        x_start = max(1, int(math.floor(min(x0, x1) - r - 1)))
        x_end = min(62, int(math.ceil(max(x0, x1) + r + 1)))
        if y_end < y_start or x_end < x_start:
            return
        ys = np.arange(y_start, y_end + 1)
        xs = np.arange(x_start, x_end + 1)
        yy, xx = np.meshgrid(ys, xs, indexing="ij")
        dx = float(x1) - float(x0)
        dy = float(y1) - float(y0)
        span = dx * dx + dy * dy
        if span < 1e-6:
            cx = np.full(xx.shape, float(x0))
            cy = np.full(yy.shape, float(y0))
        else:
            t = ((xx - x0) * dx + (yy - y0) * dy) / span
            t = np.clip(t, 0.0, 1.0)
            cx = x0 + t * dx
            cy = y0 + t * dy
        nx = xx - cx
        ny = yy - cy
        dist2 = nx * nx + ny * ny
        mask = dist2 <= r * r
        if not mask.any():
            return
        dist = np.sqrt(np.maximum(dist2, 1e-6))
        light = -0.58 * (nx / dist) - 0.82 * (ny / dist)
        band = np.full(xx.shape, 2, dtype=np.int16)
        band[light > -0.22] = 2
        band[light > 0.08] = 1
        band[light > 0.42] = 0
        band[light <= -0.22] = 3
        patch = self.idx[y_start:y_end + 1, x_start:x_end + 1]
        patch[mask] = colors[band][mask]

    def disc(self, x: float, y: float, radius: float, ramp: list[int], **limits) -> None:
        self.capsule(x, y, x, y, radius, ramp, **limits)

    def column(
        self,
        cx: float,
        y0: int,
        y1: int,
        w0: float,
        w1: float,
        ramp: list[int],
        *,
        y_lo: int = 1,
        y_hi: int = SOLE_Y,
    ) -> None:
        """Vertical tapered slab with left-to-right cel bands (light from the left)."""
        colors = _pad4(ramp)
        top = max(y_lo, int(y0))
        bot = min(y_hi, int(y1))
        if bot < top:
            return
        span_y = max(1, bot - top)
        for y in range(top, bot + 1):
            t = (y - top) / span_y
            half = w0 + (w1 - w0) * t
            left = max(1, int(math.floor(cx - half + 0.5)))
            right = min(62, int(math.floor(cx + half + 0.5)))
            if right < left:
                continue
            width = max(1, right - left)
            row = self.idx[y]
            for x in range(left, right + 1):
                u = (x - left) / width
                if u < 0.18:
                    band = 0
                elif u < 0.46:
                    band = 1
                elif u < 0.78:
                    band = 2
                else:
                    band = 3
                if t > 0.78 and band < 3:
                    band += 1
                row[x] = colors[band]


def _outline(idx: np.ndarray) -> np.ndarray:
    opaque = idx >= 0
    padded = np.pad(opaque, 1, constant_values=False)
    neighbor = (
        padded[:-2, 1:-1]
        | padded[2:, 1:-1]
        | padded[1:-1, :-2]
        | padded[1:-1, 2:]
    )
    out = idx.copy()
    out[(~opaque) & neighbor] = 0
    return out


def _rgba(idx: np.ndarray, palette: SpritePalette) -> np.ndarray:
    outlined = _outline(idx)
    image = np.zeros((CELL_H, CELL_W, 4), dtype=np.uint8)
    opaque = outlined >= 0
    colors = np.array(palette.rgb, dtype=np.uint8)
    image[opaque, :3] = colors[outlined[opaque]]
    image[opaque, 3] = 255
    return image


def _snap(image: np.ndarray, x: float, y: float) -> list[int]:
    height, width = image.shape[:2]
    xx = int(max(0, min(width - 1, math.floor(float(x) + 0.5))))
    yy = int(max(0, min(height - 1, math.floor(float(y) + 0.5))))
    if image[yy, xx, 3] == 255:
        return [xx, yy]
    ys, xs = np.nonzero(image[..., 3] == 255)
    if len(ys) == 0:
        return [xx, yy]
    best = int(np.argmin((xs - xx) ** 2 + (ys - yy) ** 2))
    return [int(xs[best]), int(ys[best])]


def _ik(ax: float, ay: float, tx: float, ty: float, len1: float, len2: float, prefer: tuple[float, float]) -> tuple[float, float]:
    dx = tx - ax
    dy = ty - ay
    dist = math.hypot(dx, dy)
    if dist < 1e-3:
        dx, dy, dist = 1e-3, 0.0, 1e-3
    maxd = max(1.0, len1 + len2 - 0.05)
    mind = abs(len1 - len2) + 0.05
    clamped = min(maxd, max(mind, dist))
    scale = clamped / dist
    dx *= scale
    dy *= scale
    dist = clamped
    cos_a = (len1 * len1 + dist * dist - len2 * len2) / max(1e-4, 2 * len1 * dist)
    cos_a = max(-1.0, min(1.0, cos_a))
    ang = math.atan2(dy, dx)
    delta = math.acos(cos_a)
    best = (ax + dx * 0.5, ay + dy * 0.5)
    best_score = 1e18
    for sign in (1.0, -1.0):
        theta = ang + sign * delta
        jx = ax + math.cos(theta) * len1
        jy = ay + math.sin(theta) * len1
        score = (jx - prefer[0]) ** 2 + (jy - prefer[1]) ** 2
        if score < best_score:
            best_score = score
            best = (jx, jy)
    return best


def _metrics(spec: dict) -> dict:
    body_h = int(spec["body_h"])
    head_h = int(spec["head_h"])
    body_fill = body_h - 2
    # The outline pass spills one pixel off a wide jaw and off wide shoulders,
    # so the fill head is two pixels shorter than the measured head and the
    # neck needs a middle row that those spills cannot reach.
    head_fill = head_h - 2
    neck_len = 4
    top = SOLE_Y - body_fill + 1
    leg_px = int(round(body_h * float(spec["leg_frac"])))
    hip_y = SOLE_Y - leg_px + 1
    head_top = top
    head_bot = top + head_fill - 1
    neck_top = head_bot + 1
    neck_bot = neck_top + neck_len - 1
    shoulder_y = neck_bot + 1
    if hip_y < shoulder_y + 10:
        hip_y = shoulder_y + 10
    boot_h = int(spec["boot_h"])
    ankle_y = SOLE_Y - boot_h + 1
    bone = max(10.0, (ankle_y - hip_y) - 0.5)
    return {
        "head_top": head_top,
        "head_bot": head_bot,
        "head_fill": head_fill,
        "neck_len": neck_len,
        "neck_top": neck_top,
        "neck_bot": neck_bot,
        "shoulder_y": shoulder_y,
        "hip_y": hip_y,
        "torso_len": hip_y - shoulder_y,
        "boot_h": boot_h,
        "ankle_y": ankle_y,
        "thigh": bone * 0.52,
        "shin": bone * 0.495,
        "upper": float(spec["upper"]),
        "fore": float(spec["fore"]),
    }


def _base_pose() -> dict:
    return {
        "shift_x": 0.0,
        "hip_drop": 0.0,
        "hunch": 0.0,
        "lean": 0.0,
        "head_dx": 0.0,
        "head_dy": 0.0,
        "look": 0.0,
        "foot_a": (0.0, 0.0),
        "foot_b": (0.0, 0.0),
        "arm_a": (0.6, 22.0),
        "arm_b": (-0.6, 22.0),
        "prone": 0.0,
        "mouth": 0.0,
        "skirt": 0.0,
        # 1.0 while striding: seen from the front or back the step goes into depth, not sideways.
        "depth_step": 0.0,
        # Side view only: where the knee should sit relative to the hip, for poses the default
        # "knee ahead of the ankle" guess gets wrong (a knee resting on the ground).
        "knee_a": None,
        "knee_b": None,
    }


def _pose(template: dict, **updates) -> dict:
    merged = dict(template)
    merged.update(updates)
    return merged


def _lerp(a: dict, b: dict, t: float) -> dict:
    out = {}
    for key in a:
        va, vb = a[key], b[key]
        if isinstance(va, tuple):
            out[key] = tuple(va[i] + (vb[i] - va[i]) * t for i in range(len(va)))
        elif isinstance(va, (int, float)):
            out[key] = va + (vb - va) * t
        else:
            out[key] = vb if t >= 0.5 else va
    return out


def _keys(frame: int, count: int, keys: list[dict]) -> dict:
    base = _base_pose()
    posed = [_pose(base, **key) for key in keys]
    if len(posed) == 1 or count <= 1:
        return posed[0]
    t = frame / (count - 1)
    scaled = t * (len(posed) - 1)
    index = min(len(posed) - 2, int(math.floor(scaled)))
    return _lerp(posed[index], posed[index + 1], scaled - index)


def _darken_ramp(ramp: list[int]) -> list[int]:
    """Shift a 4-tone ramp one step darker so far-side limbs separate clearly from near-side limbs."""
    vals = _pad4(ramp)
    return [vals[1], vals[2], vals[3], vals[3]]


# Shortest hip-to-ankle span in the cast. Assuming a longer leg than the sprite has makes the
# solver pull a planted foot off its ground pixel; assuming a shorter one only bends the knee a little.
GAIT_LEG = 28.5
# The standing pose keeps the near foot 3.2 px ahead of its hip and the far foot 3.2 px behind.
# A stride is centred on the hips, so the gait takes that split back out.
GAIT_REST = 3.2
GAIT_HALF_STEP = 12.0


def _hip_need(reach: float) -> float:
    """How far the hips must sink for a planted foot `reach` px ahead of or behind the hip."""
    reach = min(GAIT_LEG - 1.0, abs(reach))
    return GAIT_LEG - math.sqrt(GAIT_LEG * GAIT_LEG - reach * reach)


def _stride_foot(p: float, amp: float, lift: float, stance: float) -> tuple[float, float]:
    """One foot across a gait cycle: planted and sliding back at constant speed, then swung forward in the air."""
    p = p % 1.0
    if p < stance:
        return (amp * (1.0 - 2.0 * p / stance), 0.0)
    u = (p - stance) / (1.0 - stance)
    return (-amp * math.cos(math.pi * u), lift * math.sin(math.pi * u))


def _gait(frame: int, count: int, stride: float, lift: float, arm: float, stance: float = 0.5) -> dict:
    """Walk or run cycle. `stride` is the half step; the body must travel 2*stride per stance phase."""
    p = frame / count
    ax, ay = _stride_foot(p, stride, lift, stance)
    bx, by = _stride_foot(p + 0.5, stride, lift, stance)
    swing = ax / stride if stride > 1e-6 else 0.0
    pose = _base_pose()
    pose["foot_a"] = (ax - GAIT_REST, ay)
    pose["foot_b"] = (bx + GAIT_REST, by)
    pose["arm_a"] = (-swing * arm + 1.0, 19.5 - max(0.0, -swing) * 2.8)
    pose["arm_b"] = (swing * arm + 2.5, 19.5 - max(0.0, swing) * 2.4)
    # Hips sink exactly as far as the most stretched planted leg needs. A fixed bob
    # left the leg short, and the solver pulled the foot back off its ground pixel.
    need = 0.0
    for dx, dy in ((ax, ay), (bx, by)):
        if dy <= 0.01:
            need = max(need, _hip_need(dx))
    pose["hip_drop"] = need + 0.2
    pose["skirt"] = swing * 1.8
    pose["head_dy"] = need * 0.15
    pose["depth_step"] = 1.0
    return pose


def pose_at(action: str, frame: int, count: int, view: str) -> dict:
    """Author one pose. Frame 0 of idle is the neutral proportion reference."""
    side = view == "side"
    if action == "idle":
        breath = math.sin(frame / count * math.tau)
        pose = _base_pose()
        pose["head_dy"] = max(0.0, breath) * 0.45
        if side:
            # Heroic 3/4 side stance: relaxed natural hanging near arm with crisp 2px waist gap
            # (not akimbo), far arm slightly forward, grounded weight-bearing stride separation.
            pose["arm_a"] = (-1.4, 22.8 + breath * 0.3)
            pose["arm_b"] = (4.2, 20.8 - breath * 0.25)
            pose["foot_a"] = (0.6, 0.0)
            pose["foot_b"] = (-0.6, 0.0)
        else:
            pose["arm_a"] = (2.8, 21.2 + breath * 0.3)
            pose["arm_b"] = (-2.8, 21.2 - breath * 0.25)
            pose["foot_a"] = (1.0, 0.0)
            pose["foot_b"] = (-1.0, 0.0)
        return pose
    if action == "alert_idle":
        breath = math.sin(frame / count * math.tau)
        pose = _base_pose()
        pose["foot_a"] = (2.2, 0.0)
        pose["foot_b"] = (-2.0, 0.0)
        pose["arm_a"] = (5.5 if side else 3.0, 15.0)
        pose["arm_b"] = (6.8 if side else -2.6, 14.5)
        pose["head_dy"] = -0.2 + breath * 0.3
        pose["lean"] = 1.2 if side else 0.0
        return pose
    if action == "look_around":
        look = math.sin(frame / count * math.tau)
        pose = _base_pose()
        pose["look"] = look
        pose["head_dx"] = look * 1.2
        if side:
            pose["arm_a"] = (-1.8, 20.2)
            pose["arm_b"] = (3.6, 19.2)
        return pose
    if action == "turn_side":
        return _keys(frame, count, [
            {"look": -0.6, "lean": -0.8, "head_dx": -1.2, "arm_a": (-2.5, 20.0), "arm_b": (2.0, 19.5), "foot_a": (-1.5, 0.0), "foot_b": (1.5, 0.0)},
            {"look": 0.2, "lean": 0.6, "head_dx": 0.4, "arm_a": (-1.0, 19.5), "arm_b": (4.0, 19.0), "foot_a": (0.8, 0.8), "foot_b": (-0.6, 0.0)},
            {"look": 1.1, "lean": 1.8, "head_dx": 1.4, "arm_a": (2.5, 18.0), "arm_b": (5.8, 17.5), "foot_a": (2.8, 0.0), "foot_b": (-2.4, 0.0)},
            {"look": 0.4, "lean": 0.6, "head_dx": 0.5, "arm_a": (-1.4, 20.2), "arm_b": (3.8, 19.4), "foot_a": (1.0, 0.0), "foot_b": (-1.0, 0.0)},
        ])
    if action == "walk":
        # 24 frames, 2 px per frame: 12 stance frames cover the 24 px between +12 and -12.
        pose = _gait(frame, count, 12.0, 4.5, 6.2)
        pose["lean"] = 1.2 if side else 0.2
        return pose
    if action == "run":
        # 16 frames, 4 px per frame: 6 stance frames cover 24 px, the other 10 are swing and flight.
        pose = _gait(frame, count, 12.0, 9.0, 8.4, stance=0.375)
        pose["lean"] = 3.4 if side else 0.8
        pose["hip_drop"] += 0.8
        pose["hunch"] = 1.0
        return pose
    if action == "walk_start":
        # Step out of a stand into the walk's first contact pose. The body rolls 9 px over the
        # rear foot (3 frames at stride 3) while the lead foot swings out.
        t = (frame + 1) / count
        gap = GAIT_HALF_STEP - GAIT_REST
        pose = _base_pose()
        pose["foot_a"] = (gap * t, 0.0 if t >= 1.0 else 4.0 * math.sin(math.pi * t))
        pose["foot_b"] = (-gap * t, 0.0)
        pose["arm_a"] = (-6.2 * t + 1.0, 19.5)
        pose["arm_b"] = (6.2 * t + 2.5, 19.5 - 2.4 * t)
        pose["hip_drop"] = 0.2 + _hip_need(GAIT_REST + gap * t)
        pose["lean"] = 1.2 * t if side else 0.0
        pose["depth_step"] = 1.0
        return pose
    if action in ("walk_stop", "run_stop"):
        # Close the step from the walk's contact pose: the rear foot swings up to the lead foot.
        t = (frame + 1) / count
        gap = (GAIT_HALF_STEP - GAIT_REST) * (1.0 - t)
        pose = _base_pose()
        pose["foot_a"] = (gap, 0.0)
        pose["foot_b"] = (-gap, 0.0 if t >= 1.0 else 3.5 * math.sin(math.pi * t))
        pose["arm_a"] = (-6.2 * (1.0 - t) + 1.0, 19.5)
        pose["arm_b"] = (6.2 * (1.0 - t) + 2.5, 19.5)
        pose["hip_drop"] = 0.2 + _hip_need(GAIT_REST + gap)
        brake = 2.4 if action == "run_stop" else 1.2
        pose["lean"] = (brake if side else 0.3) * (1.0 - t) - (0.6 * math.sin(math.pi * t) if side else 0.0)
        pose["depth_step"] = 1.0
        return pose
    if action == "probe_step":
        pose = _gait(frame, count, 3.0, 2.8, 2.4)
        pose["lean"] = 2.2 if side else 0.4
        pose["hunch"] = 1.2
        pose["arm_a"] = (4.5, 11.5)
        return pose
    if action == "reach":
        return _keys(frame, count, [
            {"arm_a": (4.5, 13.0), "arm_b": (3.2, 19.5), "foot_a": (1.2, 0.0), "foot_b": (-1.2, 0.0)},
            {"arm_a": (13.5, 5.5), "arm_b": (3.8, 19.0), "lean": 1.8 if side else 0.2, "foot_a": (2.6, 0.0), "foot_b": (-2.0, 0.0)},
            {"arm_a": (20.5, 2.5), "arm_b": (4.2, 18.5), "lean": 2.8 if side else 0.4, "foot_a": (3.8, 0.0), "foot_b": (-2.8, 0.0), "head_dx": 1.0},
            {"arm_a": (12.5, 7.0), "arm_b": (3.5, 19.2), "lean": 1.4 if side else 0.2, "foot_a": (2.0, 0.0), "foot_b": (-1.6, 0.0)},
        ])
    if action == "use":
        return _keys(frame, count, [
            {"arm_a": (6.0, 6.0)},
            {"arm_a": (11.0, 3.0), "lean": 1.5 if side else 0.3},
            {"arm_a": (12.0, 5.0), "head_dy": 0.4},
            {"arm_a": (7.0, 7.0)},
        ])
    if action == "react":
        return _keys(frame, count, [
            {"lean": -1.0, "arm_a": (2.0, 8.0), "arm_b": (-2.0, 8.0)},
            {"lean": -3.0, "head_dy": 0.8, "arm_a": (-1.0, 4.0), "arm_b": (-4.0, 5.0), "shift_x": -1.0},
            {"lean": -2.0, "head_dy": 0.4, "arm_a": (1.0, 6.0)},
            {},
        ])
    if action == "talk":
        pose = _base_pose()
        phase = frame / count * math.tau
        pose["mouth"] = 1.0 if math.sin(phase) > 0.15 else 0.0
        pose["arm_b"] = (-3.0 + math.sin(phase) * 1.5, 9.0 + math.cos(phase))
        pose["head_dy"] = math.sin(phase) * 0.35
        pose["look"] = math.sin(phase * 0.5) * 0.3
        return pose
    if action == "gesture_point":
        return _keys(frame, count, [
            {"arm_a": (3.0, 8.0)},
            {"arm_a": (10.0, 2.0), "lean": 1.0 if side else 0.0},
            {"arm_a": (14.0, 1.0), "lean": 1.6 if side else 0.3, "look": 0.4},
            {"arm_a": (8.0, 4.0)},
        ])
    if action == "sit":
        bob = 0.4 if frame % 2 else 0.0
        return _pose(_base_pose(), hip_drop=14.0 + bob, hunch=1.0, foot_a=(7.0, 0.0), foot_b=(-1.0, 0.0), arm_a=(3.0, 8.0), arm_b=(-3.0, 8.0))
    if action == "ride":
        bob = math.sin(frame / count * math.tau) * 0.6
        pose = _pose(
            _base_pose(),
            hip_drop=12.5 + max(0.0, bob),
            hunch=1.4,
            lean=4.0 if side else 0.6,
            foot_a=(8.0, 0.0),
            foot_b=(2.5, 0.4),
            arm_a=(11.0, 3.0),
            arm_b=(6.0, 4.0),
        )
        return pose
    if action == "crouch_cover":
        # A held kneel: rear knee on the ground, front shin upright. The loop only breathes.
        breath = 0.4 if frame % 3 == 1 else 0.0
        if side:
            return _pose(
                _base_pose(),
                hip_drop=17.0, hunch=1.6 + breath, lean=3.4, head_dy=0.4,
                foot_a=(11.0, 0.0), foot_b=(-11.3, 0.0), knee_b=(-1.0, 15.0),
                arm_a=(11.5, 4.0), arm_b=(5.5, 6.0),
            )
        # Facing the camera a kneel cannot read at this size; duck instead.
        return _pose(
            _base_pose(),
            hip_drop=6.5, hunch=2.6 + breath, lean=0.4, head_dy=1.0,
            foot_a=(2.0, 0.0), foot_b=(-2.0, 0.0), arm_a=(1.0, 14.0), arm_b=(-1.0, 14.0),
        )
    if action == "pickup_low":
        return _keys(frame, count, [
            {"hip_drop": 2.0, "hunch": 1.0},
            {"hip_drop": 8.0, "hunch": 4.0, "arm_a": (4.0, 16.0), "lean": 1.5 if side else 0.2},
            {"hip_drop": 12.0, "hunch": 6.0, "arm_a": (6.0, 20.0), "head_dy": 2.0},
            {"hip_drop": 7.0, "hunch": 2.0, "arm_a": (3.0, 10.0)},
            {},
        ])
    if action == "door_open":
        # Driver handle is 0.98 m. On this sheet that is 42 px above the sole
        # (75 px = 1.75 m), about 16 px below the shoulder, not at the chest.
        handle_drop = 15.6
        return _keys(frame, count, [
            {"arm_a": (6.0, handle_drop + 1.2)},
            {"arm_a": (11.0, handle_drop), "lean": 1.2 if side else 0.3, "look": 0.2},
            {"arm_a": (13.5, handle_drop), "lean": 1.6 if side else 0.4, "shift_x": 0.8},
            {"arm_a": (11.0, handle_drop + 0.3), "shift_x": 0.6, "foot_a": (2.0, 0.0)},
            {"arm_a": (6.0, handle_drop + 1.0)},
        ])
    if action == "car_enter":
        return _keys(frame, count, [
            {"foot_a": (3.0, 0.0), "lean": 1.0 if side else 0.0},
            {"hip_drop": 6.0, "hunch": 2.0, "foot_a": (6.0, 0.0), "arm_a": (6.0, 6.0), "head_dy": 1.0},
            {"hip_drop": 11.0, "hunch": 3.0, "lean": 2.5 if side else 0.4, "foot_a": (8.0, 0.0), "head_dy": 2.0, "arm_a": (8.0, 5.0)},
            {"hip_drop": 13.0, "hunch": 1.6, "lean": 3.5 if side else 0.5, "foot_a": (8.0, 0.0), "arm_a": (10.0, 4.0), "arm_b": (5.0, 5.0)},
            {"hip_drop": 12.5, "hunch": 1.4, "lean": 4.0 if side else 0.6, "foot_a": (8.0, 0.0), "foot_b": (2.0, 0.2), "arm_a": (11.0, 3.0), "arm_b": (6.0, 4.0)},
        ])
    if action == "car_exit":
        return _keys(frame, count, [
            {"hip_drop": 12.5, "hunch": 1.4, "lean": 4.0 if side else 0.6, "foot_a": (8.0, 0.0), "arm_a": (11.0, 3.0), "arm_b": (6.0, 4.0)},
            {"hip_drop": 10.0, "hunch": 2.5, "head_dy": 1.5, "foot_a": (6.0, 0.0), "arm_a": (7.0, 5.0)},
            {"hip_drop": 6.0, "hunch": 1.0, "foot_a": (3.0, 0.0), "arm_a": (4.0, 8.0)},
            {"hip_drop": 2.0, "foot_a": (1.0, 0.0)},
            {},
        ])
    if action in ("aim", "aim_rifle"):
        rifle = action == "aim_rifle"
        pose = _base_pose()
        pose["lean"] = 1.4 if side else 0.2
        pose["arm_a"] = (13.5, 1.5) if rifle else (12.5, 2.5)
        pose["arm_b"] = (7.0, 3.5) if rifle else (2.0, 8.0)
        pose["head_dy"] = -0.2
        return pose
    if action in ("shoot", "shoot_rifle"):
        rifle = action == "shoot_rifle"
        kick = 1.0 if frame % 4 == 1 else 0.0
        pose = _base_pose()
        pose["lean"] = (1.4 - 2.2 * kick) if side else -0.4 * kick
        pose["shift_x"] = -1.2 * kick
        pose["arm_a"] = (13.5 - 3.0 * kick, 1.5 + kick) if rifle else (12.5 - 2.4 * kick, 2.5 + kick)
        pose["arm_b"] = (7.0 - kick, 3.5) if rifle else (2.0, 8.0)
        return pose
    if action == "draw_weapon":
        return _keys(frame, count, [
            {"arm_a": (2.0, 12.0)},
            {"arm_a": (6.0, 7.0), "arm_b": (-1.0, 9.0)},
            {"arm_a": (10.0, 3.5), "arm_b": (3.0, 6.0), "lean": 0.8 if side else 0.0},
            {"arm_a": (12.0, 2.5), "arm_b": (5.0, 5.0), "lean": 1.2 if side else 0.2},
        ])
    if action == "reload":
        return _keys(frame, count, [
            {"arm_a": (12.0, 2.0), "arm_b": (2.0, 10.0), "lean": 1.0 if side else 0.0},
            {"arm_a": (11.0, 2.5), "arm_b": (6.0, 5.0)},
            {"arm_a": (10.5, 3.0), "arm_b": (8.0, 6.5), "head_dy": 0.6},
            {"arm_a": (10.5, 3.0), "arm_b": (8.5, 7.5), "head_dy": 0.8},
            {"arm_a": (11.5, 2.5), "arm_b": (6.0, 5.0)},
            {"arm_a": (12.5, 2.0), "arm_b": (4.0, 7.0)},
        ])
    if action == "slash":
        wind = -2.2 if side else 0.0
        return _keys(frame, count, [
            {"arm_a": (-3.0, -1.0), "lean": wind, "foot_a": (-1.0, 0.0)},
            {"arm_a": (-1.0, -5.0), "lean": wind - 0.6, "skirt": -1.0},
            {"arm_a": (12.0, 2.0), "lean": 3.0 if side else 0.6, "foot_a": (3.5, 0.0), "skirt": 1.5},
            {"arm_a": (14.0, 7.0), "lean": 3.4 if side else 0.7, "foot_a": (4.0, 0.0)},
            {"arm_a": (8.0, 11.0), "lean": 1.2 if side else 0.2},
            {"arm_a": (2.0, 12.0)},
        ])
    if action == "slash_heavy":
        return _keys(frame, count, [
            {"arm_a": (-4.0, -2.0), "lean": -2.5 if side else -0.4, "hip_drop": 0.5},
            {"arm_a": (-2.0, -7.0), "lean": -3.0 if side else -0.5, "head_dy": -0.4},
            {"arm_a": (4.0, -3.0), "lean": 1.0 if side else 0.2, "foot_a": (2.0, 0.0)},
            {"arm_a": (14.0, 4.0), "lean": 4.0 if side else 0.8, "foot_a": (5.0, 0.0), "hip_drop": 1.0, "skirt": 2.0},
            {"arm_a": (12.0, 10.0), "lean": 2.0 if side else 0.4, "foot_a": (3.0, 0.0)},
            {"arm_a": (3.0, 12.0)},
        ])
    if action == "parry":
        return _keys(frame, count, [
            {"arm_a": (3.0, 8.0)},
            {"arm_a": (5.0, 2.0), "lean": -0.5},
            {"arm_a": (-6.0, 1.0), "lean": -2.2 if side else -0.4, "arm_b": (-2.0, 6.0)},
            {"arm_a": (-3.0, 3.0), "lean": -1.2 if side else -0.2},
            {"arm_a": (1.5, 11.0)},
        ])
    if action == "hit":
        return _keys(frame, count, [
            {"lean": -1.5, "shift_x": -0.5, "head_dy": 0.4},
            {"lean": -4.0 if side else -1.0, "shift_x": -2.0, "hip_drop": 1.5, "arm_a": (4.0, 8.0), "arm_b": (-4.0, 7.0), "head_dy": 1.0},
            {"lean": -2.5 if side else -0.6, "shift_x": -1.2, "hip_drop": 0.8},
            {},
        ])
    if action == "stagger":
        return _keys(frame, count, [
            {"lean": -1.0, "shift_x": -0.5},
            {"lean": -3.5 if side else -0.8, "shift_x": -2.5, "hip_drop": 2.0, "arm_a": (5.0, 6.0), "foot_a": (-1.0, 0.0)},
            {"lean": -4.2 if side else -1.0, "shift_x": -3.2, "hip_drop": 3.0, "head_dy": 1.2, "arm_b": (-5.0, 8.0)},
            {"lean": -2.0 if side else -0.4, "shift_x": -1.5, "hip_drop": 1.2},
            {},
        ])
    if action == "dodge_back":
        return _keys(frame, count, [
            {"shift_x": -0.5, "lean": -0.4},
            {"shift_x": -2.5, "lean": -2.0 if side else -0.4, "foot_b": (-3.0, 0.0), "arm_a": (3.0, 7.0)},
            {"shift_x": -4.5, "lean": -3.0 if side else -0.6, "hip_drop": 1.0, "foot_a": (-2.0, 0.4)},
            {"shift_x": -3.0, "lean": -1.5 if side else -0.3, "hip_drop": 0.4},
            {},
        ])
    if action == "die":
        return _keys(frame, count, [
            {},
            {"lean": -2.0 if side else -0.4, "shift_x": -1.0, "head_dy": 0.6, "arm_a": (3.0, 9.0)},
            {"lean": -3.0 if side else -0.6, "hip_drop": 8.0, "hunch": 2.0, "arm_a": (4.0, 8.0), "foot_a": (2.0, 0.0)},
            {"lean": -2.0, "hip_drop": 16.0, "hunch": 4.0, "head_dy": 2.0, "arm_a": (5.0, 6.0), "foot_a": (4.0, 0.0)},
            {"prone": 0.55, "hip_drop": 18.0, "shift_x": -2.0},
            {"prone": 1.0, "shift_x": -4.0},
        ])
    return _base_pose()


def _layout(spec: dict, pose: dict, view: str) -> dict:
    metrics = spec["metrics"]
    hip_x = CX + pose["shift_x"]
    hip_y = metrics["hip_y"] + pose["hip_drop"]
    shoulder_y = hip_y - metrics["torso_len"] + pose["hunch"]
    shoulder_x = hip_x + (pose["lean"] if view == "side" else pose["lean"] * 0.35)
    head_top = int(round(shoulder_y - metrics["neck_len"] - metrics["head_fill"] + pose["head_dy"]))
    head_bot = head_top + metrics["head_fill"] - 1
    neck_top = head_bot + 1
    neck_bot = int(round(shoulder_y)) - 1
    if neck_bot < neck_top:
        neck_bot = neck_top
    look = pose["look"]
    head_x = shoulder_x + pose["head_dx"] + look * (2.4 if view != "back" else -1.6)
    stance = float(spec["stance"])
    if view == "side":
        # 3/4 heroic side silhouette: clearly separated front weight-bearing foot & rear push foot
        # (10px neutral stance gap so both legs & boots read cleanly at 1x), near shoulder set back
        # with elbow bowing cleanly behind the waist to open a crisp arm-to-torso air gap.
        foot_ax = hip_x + 4.8 + pose["foot_a"][0]
        foot_bx = hip_x - 5.2 + pose["foot_b"][0]
        knee_a = 4.5
        knee_b = 3.0
        shoulder_a = (shoulder_x - 2.6, shoulder_y + 1.4)
        shoulder_b = (shoulder_x + 3.8, shoulder_y + 2.0)
        hand_a = (shoulder_a[0] + pose["arm_a"][0], shoulder_a[1] + pose["arm_a"][1])
        hand_b = (shoulder_b[0] + pose["arm_b"][0] * 0.85, shoulder_b[1] + pose["arm_b"][1])
        # Keep near elbow naturally behind the torso when hanging, and smoothly downward when reaching forward
        elbow_a = -3.4 if pose["arm_a"][0] < 4.0 else 0.5
        elbow_b = 2.2
    elif view == "back":
        spread = 0.45 - 0.37 * float(pose.get("depth_step", 0.0))
        foot_ax = hip_x + stance + pose["foot_a"][0] * spread
        foot_bx = hip_x - stance + pose["foot_b"][0] * spread
        knee_a = 1.1
        knee_b = -1.1
        shoulder_a = (shoulder_x + spec["shoulder_w"], shoulder_y + 1.5)
        shoulder_b = (shoulder_x - spec["shoulder_w"], shoulder_y + 1.5)
        hand_a = (shoulder_a[0] + pose["arm_a"][0], shoulder_a[1] + pose["arm_a"][1])
        hand_b = (shoulder_b[0] + pose["arm_b"][0], shoulder_b[1] + pose["arm_b"][1])
        elbow_a = 3.0
        elbow_b = -3.0
    else:
        spread = 0.42 - 0.34 * float(pose.get("depth_step", 0.0))
        foot_ax = hip_x + stance + pose["foot_a"][0] * spread
        foot_bx = hip_x - stance + pose["foot_b"][0] * spread
        knee_a = 1.2
        knee_b = -1.2
        shoulder_a = (shoulder_x + spec["shoulder_w"], shoulder_y + 1.4)
        shoulder_b = (shoulder_x - spec["shoulder_w"], shoulder_y + 1.4)
        hand_a = (shoulder_a[0] + pose["arm_a"][0], shoulder_a[1] + pose["arm_a"][1])
        hand_b = (shoulder_b[0] + pose["arm_b"][0], shoulder_b[1] + pose["arm_b"][1])
        elbow_a = 3.2
        elbow_b = -3.2

    def _clamp_hand(point: tuple[float, float]) -> tuple[float, float]:
        return (max(6.0, min(58.0, point[0])), max(8.0, min(88.0, point[1])))

    hand_a = _clamp_hand(hand_a)
    hand_b = _clamp_hand(hand_b)

    def _leg(hip: tuple[float, float], foot_x: float, lift: float, knee_forward: float, knee_at=None) -> dict:
        ankle_y = metrics["ankle_y"] + pose["hip_drop"] * 0.0 - lift
        # Planted feet stay on the sole even while the hip drops.
        ankle_y = min(ankle_y, float(SOLE_Y - metrics["boot_h"] + 1))
        ankle = (max(6.0, min(58.0, foot_x)), ankle_y)
        prefer = (ankle[0] + knee_forward, (hip[1] + ankle[1]) * 0.5)
        if knee_at is not None and view == "side":
            prefer = (hip[0] + knee_at[0], hip[1] + knee_at[1])
        knee = _ik(hip[0], hip[1], ankle[0], ankle[1], metrics["thigh"], metrics["shin"], prefer)
        return {"hip": hip, "knee": knee, "ankle": ankle, "lift": lift}

    hip = (hip_x, hip_y)
    if view == "side":
        hip_a = (hip_x + 1.6, hip_y)
        hip_b = (hip_x - 2.0, hip_y + 0.4)
    else:
        hip_a = (hip_x + stance * 0.45, hip_y)
        hip_b = (hip_x - stance * 0.45, hip_y)
    leg_a = _leg(hip_a, foot_ax, pose["foot_a"][1], knee_a, pose.get("knee_a"))
    leg_b = _leg(hip_b, foot_bx, pose["foot_b"][1], knee_b, pose.get("knee_b"))
    elbow_a_pt = _ik(
        shoulder_a[0], shoulder_a[1], hand_a[0], hand_a[1], metrics["upper"], metrics["fore"],
        ((shoulder_a[0] + hand_a[0]) * 0.5 + elbow_a, (shoulder_a[1] + hand_a[1]) * 0.5 + 3.2),
    )
    elbow_b_pt = _ik(
        shoulder_b[0], shoulder_b[1], hand_b[0], hand_b[1], metrics["upper"] * 0.98, metrics["fore"] * 0.98,
        ((shoulder_b[0] + hand_b[0]) * 0.5 + elbow_b, (shoulder_b[1] + hand_b[1]) * 0.5 + 3.2),
    )
    return {
        "hip": hip,
        "shoulder_x": shoulder_x,
        "shoulder_y": shoulder_y,
        "head_x": head_x,
        "head_top": head_top,
        "head_bot": head_bot,
        "neck_top": neck_top,
        "neck_bot": neck_bot,
        "leg_a": leg_a,
        "leg_b": leg_b,
        "shoulder_a": shoulder_a,
        "shoulder_b": shoulder_b,
        "elbow_a": elbow_a_pt,
        "elbow_b": elbow_b_pt,
        "hand_a": hand_a,
        "hand_b": hand_b,
        "view": view,
    }


def _draw_leg(buf: Buf, leg: dict, pants: list[int], boot: list[int], thigh_r: float, shin_r: float, boot_h: int, view: str = "front", accent: list[int] | None = None) -> None:
    hip, knee, ankle = leg["hip"], leg["knee"], leg["ankle"]
    # Tapered athletic thigh -> knee pad -> sculpted calf -> cuffed boot with toe cap.
    buf.capsule(hip[0], hip[1], knee[0], knee[1], thigh_r, pants, y_lo=int(hip[1]) - 1)
    buf.capsule(knee[0], knee[1], ankle[0], ankle[1], shin_r * 0.96, pants, y_lo=int(min(knee[1], ankle[1])) - 1)
    # Sculpted knee highlight & fold shadow
    buf.disc(knee[0] + (0.6 if view == "side" else 0.0), knee[1], shin_r * 0.92, pants)
    buf.pix(knee[0] - 0.5, knee[1] - 0.5, pants[0])
    buf.pix(knee[0] + 0.5, knee[1] + 1.2, pants[3])
    if accent is not None:
        buf.pix(knee[0] + (1.0 if view == "side" else 0.0), knee[1], accent[1])
    lift = float(leg["lift"])
    if lift < 0.75:
        boot_bottom = SOLE_Y
    else:
        boot_bottom = min(SOLE_Y - 1, int(round(ankle[1] + boot_h - 1)))
    top = int(round(ankle[1]))
    # Boot cuff & ankle shaft
    buf.column(ankle[0], top, boot_bottom, shin_r + 0.25, shin_r + 0.95, boot)
    # Boot cuff rim highlight
    buf.pix(ankle[0] - shin_r * 0.6, top, boot[0])
    buf.pix(ankle[0], top, boot[0])
    # Sculpted sole + forward-pointing toe box in side view
    if view == "side":
        buf.column(ankle[0] + 1.6, max(top + 2, boot_bottom - 2), boot_bottom, shin_r + 1.4, shin_r + 2.2, boot)
        buf.column(ankle[0] + 1.4, max(top, boot_bottom - 1), boot_bottom, shin_r + 1.8, shin_r + 2.4, [boot[3], boot[3], boot[2], boot[3]])
        buf.pix(ankle[0] + shin_r + 1.8, max(top, boot_bottom - 2), boot[0])
    else:
        buf.column(ankle[0], max(top, boot_bottom - 1), boot_bottom, shin_r + 1.25, shin_r + 1.55, [boot[3], boot[3], boot[2], boot[3]])
        buf.pix(ankle[0] - 0.6, max(top, boot_bottom - 2), boot[0])


def _draw_arm(buf: Buf, shoulder, elbow, hand, sleeve: list[int], hand_ramp: list[int], radius: float, y_lo: int, *, pauldron: list[int] | None = None, cuff: list[int] | None = None, plate: list[int] | None = None, studs: list[int] | None = None) -> None:
    # Deltoid / shoulder cap gives cinematic heroic silhouette instead of flat tube.
    cap_ramp = pauldron if pauldron is not None else sleeve
    buf.disc(shoulder[0], shoulder[1] + 0.6, radius * 1.28, cap_ramp, y_lo=y_lo)
    buf.capsule(shoulder[0], shoulder[1], elbow[0], elbow[1], radius * 1.02, sleeve, y_lo=y_lo)
    buf.capsule(elbow[0], elbow[1], hand[0], hand[1], radius * 0.86, sleeve, y_lo=y_lo)
    if plate is not None or cuff is not None:
        cx = elbow[0] + (hand[0] - elbow[0]) * 0.72
        cy = elbow[1] + (hand[1] - elbow[1]) * 0.72
        # Steel bracer under a narrow cloth wrap, then the same three studs the wrist insert uses.
        if plate is not None:
            buf.disc(cx, cy, radius * 1.12, plate, y_lo=y_lo)
        if cuff is not None:
            buf.disc(cx, cy, radius * 0.62, cuff, y_lo=y_lo)
        if studs is not None:
            buf.pix(cx - radius * 0.45, cy - radius * 0.2, studs[0], y_lo=y_lo)
            buf.pix(cx + radius * 0.05, cy + radius * 0.05, studs[min(1, len(studs) - 1)], y_lo=y_lo)
            buf.pix(cx + radius * 0.5, cy + radius * 0.22, studs[0], y_lo=y_lo)
    # Expressive hand silhouette with light knuckle highlight
    buf.disc(hand[0], hand[1], radius * 1.05, hand_ramp)
    buf.pix(hand[0] - 0.4, hand[1] - 0.5, hand_ramp[0])


def _draw_torso_sculpted(
    buf: Buf,
    cx: float,
    y0: int,
    y1: int,
    w_top: float,
    w_bot: float,
    ramp: list[int],
    *,
    view: str,
) -> None:
    """Hourglass / heroic V-taper anatomical torso (broad chest, nipped waist, flared hips)."""
    top = max(1, int(y0))
    bot = min(SOLE_Y, int(y1))
    span = max(1, bot - top)
    colors = _pad4(ramp)
    for y in range(top, bot + 1):
        t = (y - top) / span
        # Natural V-taper: broad chest around t=0.18, tapered waist at t=0.72, slight hip flare at t=1.0
        if t < 0.22:
            half = w_top * (0.94 + 0.12 * (t / 0.22))
        elif t < 0.74:
            u = (t - 0.22) / 0.52
            half = w_top * 1.06 * (1.0 - u) + (w_bot * 0.88) * u
        else:
            u = (t - 0.74) / 0.26
            half = (w_bot * 0.88) * (1.0 - u) + (w_bot * 1.04) * u
        if view == "side":
            half *= 0.86
            cx_row = cx + (1.0 if t < 0.45 else -0.4 * (t - 0.45))
        else:
            cx_row = cx
        left = max(1, int(math.floor(cx_row - half + 0.5)))
        right = min(62, int(math.floor(cx_row + half + 0.5)))
        if right < left:
            continue
        width = max(1, right - left)
        row = buf.idx[y]
        for x in range(left, right + 1):
            u = (x - left) / width
            # Key light from upper-left with specular ridge along chest & warm bounce on far edge
            if u < 0.20 and t < 0.65:
                band = 0
            elif u < 0.52:
                band = 1
            elif u < 0.82:
                band = 2
            else:
                band = 3
            # Under-chest pectoral shadow & waist crease
            if 0.36 <= t <= 0.44 and 0.25 <= u <= 0.80 and band < 3:
                band += 1
            elif t > 0.76 and band < 3:
                band += 1
            row[x] = colors[band]


def _draw_head(buf: Buf, joints: dict, skin: list[int], rx: float) -> None:
    top = int(joints["head_top"])
    bot = int(joints["head_bot"])
    cx = joints["head_x"]
    span = max(1, bot - top)
    # Crown starts narrower than the brow so the hairline is an arch, not a flat bar.
    # The top row stays wider than a 4px plume so head-height QC still counts it.
    for y in range(top, bot + 1):
        t = (y - top) / span
        if t < 0.28:
            half = rx * (0.55 + 0.48 * (t / 0.28))
        elif t < 0.78:
            half = rx * 1.02
        else:
            half = rx * (1.02 - 0.30 * ((t - 0.78) / 0.22))
        buf.column(cx, y, y, half, half, skin)


def _draw_neck(buf: Buf, joints: dict, skin: list[int], half: float) -> None:
    buf.column(joints["head_x"], int(joints["neck_top"]), int(joints["neck_bot"]), half, half * 0.92, skin)


def _face(buf: Buf, spec: dict, joints: dict, pose: dict, pal: SpritePalette) -> None:
    view = joints["view"]
    if spec["outfit"] == "moto":
        return
    cx = joints["head_x"]
    top = int(joints["head_top"])
    bot = int(joints["head_bot"])
    eye = pal.i(spec["eye"])
    pupil = 0
    skin = pal.ramp(spec["skin"])
    lip = pal.i(spec["lip"])
    if view == "back":
        return
    if view == "side":
        # Profile stacked down the skull: brow, eye, nose tip, lip, then a separate chin.
        # These used to sit on the same three rows and read as one block.
        helmeted = spec["outfit"] in ("ming_armor", "qing_armor")
        eye_y = top + (5 if helmeted else 3)
        buf.pix(cx + 2.8, eye_y - 1, skin[3])
        buf.pix(cx + 2.4, eye_y, eye)
        buf.pix(cx + 3.3, eye_y, pupil)
        buf.pix(cx + 3.8, eye_y + 1, skin[1])
        buf.pix(cx + 5.2, eye_y + (1 if helmeted else 2), skin[0])
        buf.pix(cx + 4.4, eye_y + (2 if helmeted else 3), skin[2])
        mouth_y = min(bot - 1, eye_y + (3 if helmeted else 5))
        buf.pix(cx + 3.5, mouth_y, lip)
        buf.pix(cx + 2.8, min(bot, mouth_y + 1), skin[3])
        buf.pix(cx - 3.4, eye_y + 1, skin[2])
        buf.pix(cx - 4.2, eye_y + 2, pal.i(spec["hair"][1]))
        if spec["char_id"] == "apoc_survivor":
            goggle = pal.i(spec["strap"])
            buf.pix(cx + 1.6, eye_y - 2, goggle)
            buf.pix(cx + 2.6, eye_y - 2, 0)
            buf.pix(cx - 0.6, eye_y - 2, goggle)
        return
    # Front. Helmeted faces keep the features in the lower half of the head.
    brow = top + (4 if spec["outfit"] in ("ming_armor", "qing_armor") else 4)
    eye_y = brow + 1
    spread = 3.1 if spec["build"] != "stocky" else 3.6
    for sign in (-1, 1):
        ex = cx + sign * spread
        buf.pix(ex - 0.4, brow, skin[3])
        buf.pix(ex + 0.5, brow, skin[3])
        buf.pix(ex, eye_y, eye)
        buf.pix(ex + 0.8, eye_y, pupil)
        if spec["char_id"] == "apoc_survivor":
            buf.pix(ex, eye_y + 1, skin[2])
    buf.pix(cx, eye_y + 2, skin[3])
    mouth_y = min(bot - 1, eye_y + 3)
    if spec["outfit"] == "raider":
        return
    if pose["mouth"] > 0.5:
        buf.pix(cx - 1.0, mouth_y, lip)
        buf.pix(cx, mouth_y, 0)
        buf.pix(cx + 1.0, mouth_y, lip)
    else:
        buf.pix(cx - 0.6, mouth_y, lip)
        buf.pix(cx + 0.8, mouth_y, lip)
    if spec["char_id"] == "apoc_survivor":
        goggle = pal.i(spec["strap"])
        for gx in (-4, -3, -2, 2, 3, 4):
            buf.pix(cx + gx, brow - 1, goggle)
        buf.pix(cx - 1, brow - 1, 0)
        buf.pix(cx, brow - 1, 0)
        buf.pix(cx + 1, brow - 1, 0)
        buf.pix(cx - 2.4, eye_y + 2, pal.i(spec["scar"]))
        buf.pix(cx - 1.6, eye_y + 3, pal.i(spec["scar"]))
    if spec["char_id"] == "qing_bannerman":
        buf.pix(cx - 1.2, mouth_y + 1, skin[3])
        buf.pix(cx + 0.6, mouth_y + 1, skin[3])


def _hair(buf: Buf, spec: dict, joints: dict, pal: SpritePalette) -> None:
    if spec["outfit"] in ("ming_armor", "qing_armor", "moto"):
        return
    hair = pal.ramp(spec["hair"])
    cx = joints["head_x"]
    top = int(joints["head_top"])
    rx = spec["head_rx"]
    buf.column(cx, top, top, rx * 0.48, rx * 0.48, hair, y_hi=top)
    buf.column(cx, top + 1, top + 1, rx * 0.74, rx * 0.74, hair, y_hi=top + 1)
    buf.column(cx, top + 2, top + 3, rx * 0.96, rx * 0.88, hair, y_hi=top + 3)
    if joints["view"] == "side":
        buf.column(cx - 2.2, top + 2, top + 6, rx * 0.32, rx * 0.26, hair, y_hi=int(joints["head_bot"]))
    elif joints["view"] == "back":
        buf.column(cx, top, int(joints["head_bot"]) - 1, rx * 0.95, rx * 0.8, hair)


def _helmet(buf: Buf, spec: dict, joints: dict, pal: SpritePalette) -> None:
    outfit = spec["outfit"]
    cx = joints["head_x"]
    top = int(joints["head_top"])
    bot = int(joints["head_bot"])
    view = joints["view"]
    if outfit == "ming_armor":
        steel = pal.ramp(spec["metal"])
        red = pal.ramp(spec["accent"])
        for dy, color in ((3, red[2]), (2, red[1]), (1, red[0])):
            buf.pix(cx, top - dy, color, y_lo=1)
        # Bowl and brim stop above the jaw so the eyes, nose and chin stay skin.
        buf.column(cx, top, top + 2, 3.4, 5.2, steel, y_hi=top + 2)
        buf.column(cx, top + 3, top + 4, 7.2, 6.6, steel, y_hi=top + 4)
        buf.pix(cx - 3.2, top + 1, steel[0])
    elif outfit == "qing_armor":
        iron = pal.ramp(spec["metal"])
        red = pal.ramp(spec["accent"])
        gold = pal.ramp(spec["trim"])
        buf.pix(cx, top - 2, gold[1], y_lo=1)
        buf.pix(cx, top - 1, gold[0], y_lo=1)
        buf.column(cx, top, top + 5, 5.4, 6.8, iron, y_hi=bot)
        buf.column(cx, top + 5, top + 6, 7.4, 7.0, [red[0], red[1], red[2], red[3]], y_hi=bot)
        buf.pix(cx - 2.8, top + 1, iron[0])
        if view != "front":
            # Neck guard hangs on the back, below the measured neck.
            guard_x = cx - 3.0 if view == "side" else cx
            buf.column(guard_x, int(joints["shoulder_y"]) + 1, int(joints["shoulder_y"]) + 6, 3.2, 3.6, red)
    elif outfit == "moto":
        # High-contrast pearl-silver & racing-crimson aerodynamic full-face helmet + cyan reflective visor
        shell = pal.ramp(spec["metal"])
        red = pal.ramp(spec["accent"])
        visor = pal.ramp(spec["visor"])
        buf.column(cx, top, bot - 1, spec["head_rx"] * 0.88, spec["head_rx"] * 0.98, shell, y_hi=bot)
        # Racing center crimson stripe + rear aero spoiler ridge
        buf.column(cx - (0.8 if view == "side" else 0.0), top, top + 2, 2.0, 3.0, red, y_hi=bot)
        visor_y0 = top + 3
        buf.column(cx + (1.6 if view == "side" else 0.0), visor_y0, visor_y0 + 3, 5.4 if view != "back" else 3.6, 4.8, visor, y_hi=bot)
        # Crisp glossy visor reflection & chin guard
        if view != "back":
            buf.pix(cx - 1.5, visor_y0 + 1, visor[2])
            buf.pix(cx + 0.5, visor_y0, shell[0])
            buf.pix(cx + 1.8, visor_y0 + 1, visor[2])
            buf.column(cx + (1.0 if view == "side" else 0.0), bot - 2, bot - 1, 4.6, 3.6, red, y_hi=bot)
        buf.pix(cx - 2.6, top + 1, shell[0])
        buf.pix(cx - 1.6, top + 1, shell[0])
    elif outfit == "survivor":
        hood = pal.ramp(spec["cloth"])
        rx = spec["head_rx"]
        # Field cap: narrow crown, wider brow. A full-width slab was reading as a straight hat line.
        buf.column(cx, top, top, rx * 0.42, rx * 0.42, hood, y_hi=top)
        buf.column(cx, top + 1, top + 1, rx * 0.70, rx * 0.70, hood, y_hi=top + 1)
        buf.column(cx, top + 2, top + 2, rx * 0.92, rx * 0.86, hood, y_hi=top + 2)
        if view == "side":
            buf.pix(cx + rx * 0.95, top + 2, hood[1], y_hi=bot)
            buf.pix(cx + rx * 1.2, top + 3, hood[2], y_hi=bot)
            buf.column(cx - 3.2, top + 2, top + 5, 1.5, 1.7, hood, y_hi=int(joints["head_bot"]))
        elif view == "back":
            buf.column(cx, top, int(joints["head_bot"]) - 2, rx * 0.72, rx * 0.5, hood)
        buf.column(cx, int(joints["shoulder_y"]), int(joints["shoulder_y"]) + 2, spec["torso_top"] * 0.55, spec["torso_bot"] * 0.8, hood)


def _outfit(buf: Buf, spec: dict, joints: dict, pose: dict, pal: SpritePalette) -> None:
    outfit = spec["outfit"]
    cx = joints["hip"][0]
    shoulder_y = int(round(joints["shoulder_y"]))
    hip_y = int(round(joints["hip"][1]))
    view = joints["view"]
    if outfit == "ming_armor":
        steel = pal.ramp(spec["metal"])
        red = pal.ramp(spec["accent"])
        gold = pal.ramp(spec["trim"])
        w_half = spec["torso_top"] * (0.76 if view == "side" else 0.96)
        # Ming chest mirror plate (护心镜) + staggered lamellar scale glints (clean armor texture, no zebra stripes)
        y = shoulder_y + 3
        row_i = 0
        while y < hip_y - 3:
            for xx in range(int(cx - w_half + 1), int(cx + w_half)):
                if (xx + row_i * 2) % 4 == 0:
                    buf.pix(xx, y, steel[2])
                    buf.pix(xx + 1, y + 1, steel[0])
            y += 3
            row_i += 1
        if view == "front":
            buf.disc(cx, shoulder_y + 7, 2.6, gold)
            buf.pix(cx - 0.8, shoulder_y + 6, steel[0])
        elif view == "side":
            buf.disc(cx + 2.2, shoulder_y + 7, 2.0, gold)
            buf.pix(cx + 2.6, shoulder_y + 6, steel[0])
        # Layered crimson cotton-armor waist tassets (战裙): split open on side view so front/back thighs separate cleanly!
        sway = pose["skirt"]
        tasset_w0 = spec["torso_bot"] * (0.95 if view == "side" else 1.18)
        tasset_w1 = spec["torso_bot"] * (1.08 if view == "side" else 1.42)
        tasset_len = 6 if view == "side" else 9
        buf.column(cx + sway * 0.35, hip_y - 1, hip_y + tasset_len, tasset_w0, tasset_w1, red, y_hi=hip_y + tasset_len + 1)
        for yy in range(hip_y + 1, hip_y + tasset_len):
            buf.pix(cx + sway * 0.35, yy, red[3])  # center tasset pleat
            buf.pix(cx - 2.5 + sway * 0.2, yy, red[0] if yy < hip_y + 4 else red[2])
        # Brass-studded leather waist sash
        buf.column(cx, hip_y - 2, hip_y, spec["torso_bot"] * (0.95 if view == "side" else 1.12), spec["torso_bot"] * (0.92 if view == "side" else 1.08), gold)
        buf.pix(cx, hip_y - 1, steel[0])
        # Flowing rear scarf tail only in back/side without cluttering arm gap
        if view == "back":
            buf.column(cx, shoulder_y + 2, hip_y + 2, 2.2, 3.0, red)
    elif outfit == "qing_armor":
        yellow = pal.ramp(spec["trim"])
        red = pal.ramp(spec["accent"])
        iron = pal.ramp(spec["metal"])
        # Bordered Yellow Banner brass armor studs (棉甲泡钉) in crisp grid + broad yellow trim border
        w_half = spec["torso_top"] * (0.72 if view == "side" else 0.95)
        y = shoulder_y + 3
        while y < hip_y - 2:
            x = int(cx - w_half + 2)
            while x < cx + w_half - 1:
                buf.pix(x, y, yellow[0])
                buf.pix(x + 1, y + 1, red[3])
                x += 4
            y += 3
        # Iconic wide yellow collar & shoulder piping
        buf.column(cx, shoulder_y, shoulder_y + 2, spec["torso_top"] * (0.76 if view == "side" else 1.04), spec["torso_top"] * (0.72 if view == "side" else 0.98), yellow)
        if view == "front":
            buf.disc(cx, shoulder_y + 8, 2.8, iron)
            buf.pix(cx - 0.8, shoulder_y + 7, iron[0])
        # Armored lamellar fauld with bright gold hem
        buf.column(cx, hip_y - 2, hip_y + 9, spec["torso_bot"] + 1.4, spec["torso_bot"] + 2.8, red, y_hi=hip_y + 10)
        buf.column(cx, hip_y + 7, hip_y + 9, spec["torso_bot"] + 2.5, spec["torso_bot"] + 2.7, yellow, y_hi=hip_y + 10)
        buf.column(cx, hip_y - 2, hip_y - 1, spec["torso_bot"] + 1.0, spec["torso_bot"] + 0.8, yellow)
    elif outfit == "survivor":
        cloth = pal.ramp(spec["cloth"])
        dark = pal.ramp(spec["cloth2"])
        strap = pal.i(spec["strap"])
        # Tactical jacket lapel + zipped dark under-shirt + diagonal rifle sling
        if view == "front":
            buf.column(cx, shoulder_y + 2, hip_y - 1, 2.2, 1.8, dark)
        for i in range(11):
            px = cx - spec["torso_top"] * 0.7 + 1 + i * 0.95
            py = shoulder_y + 2 + i * 1.15
            if py < hip_y:
                buf.pix(px, py, strap)
                buf.pix(px + 1, py, strap)
        # Utility belt + ammo pouches at waist
        buf.column(cx, hip_y - 2, hip_y, spec["torso_bot"] + 0.7, spec["torso_bot"] + 0.8, pal.ramp(spec["boot"]))
        buf.pix(cx - 2.5, hip_y - 1, strap)
        buf.pix(cx + 2.5, hip_y - 1, strap)
        # Jacket hem coat-tail flare
        buf.column(cx, hip_y, hip_y + 4, spec["torso_bot"] + 0.9, spec["torso_bot"] + 1.5, cloth, y_hi=hip_y + 5)
        if view != "front":
            pack_x = cx - (12.4 if view == "side" else 0.0)
            buf.column(pack_x, shoulder_y + 4, hip_y - 2, 2.6, 3.0, pal.ramp(spec["pack"]))
            # Strap sits in the gap; it does not weld the pack to the shoulder.
            strap_x = cx - (8.2 if view == "side" else 0.0)
            for i in range(5):
                buf.pix(strap_x, shoulder_y + 3 + i, strap)
        thigh_y = int(joints["leg_a"]["knee"][1]) - 5
        buf.column(joints["leg_a"]["knee"][0], thigh_y, thigh_y + 4, 2.0, 2.2, pal.ramp(spec["pack"]))
    elif outfit == "raider":
        scarf = pal.ramp(spec["accent"])
        vest = pal.ramp(spec["cloth2"])
        metal = pal.ramp(spec["metal"])
        # Rust-red wasteland scarf mask wrapping lower face + flying neck knot
        buf.column(cx + (1.2 if view == "side" else 0.0), int(joints["head_top"]) + 6, int(joints["head_bot"]), 4.4, 3.6, scarf, y_hi=int(joints["head_bot"]))
        buf.column(cx, shoulder_y + 2, hip_y - 1, 1.8, 2.0, scarf)
        # Asymmetric studded leather chest plates & skull belt buckle
        buf.column(cx - 3.6, shoulder_y + 4, shoulder_y + 11, 2.4, 2.6, vest)
        buf.column(cx + 3.6, shoulder_y + 5, shoulder_y + 11, 2.2, 2.4, vest)
        buf.column(cx, hip_y - 2, hip_y + 1, spec["torso_bot"] + 0.9, spec["torso_bot"] + 1.0, pal.ramp(spec["leather"]))
        buf.disc(cx, hip_y - 1, 1.5, metal)
        # Spiked steel pauldron on weapon shoulder
        spike_x = joints["shoulder_a"][0] + (1.6 if view != "side" else 0.5)
        base_y = shoulder_y + 1
        for dx, height in ((-2, 4), (0, 6), (2, 4)):
            for step in range(height):
                buf.pix(spike_x + dx, base_y - step, metal[0] if step == height - 1 else metal[1], y_lo=shoulder_y - 5)
        buf.column(spike_x, base_y, base_y + 3, 3.6, 2.8, metal)
    elif outfit == "moto":
        red = pal.ramp(spec["accent"])
        gloss = pal.ramp(spec["metal"])
        # High-visibility racing jacket: twin crimson speed stripes + bright silver spine/chest trim + red belt
        buf.column(cx, shoulder_y + 1, hip_y - 1, 1.5, 1.7, red)
        if view != "side":
            buf.column(cx - spec["torso_top"] * 0.62, shoulder_y + 2, shoulder_y + 10, 1.2, 1.0, gloss)
            buf.column(cx + spec["torso_top"] * 0.62, shoulder_y + 2, shoulder_y + 10, 1.2, 1.0, gloss)
        else:
            buf.column(cx + 1.2, shoulder_y + 2, shoulder_y + 11, 1.3, 1.1, gloss)
        # Racing shoulder armor blocks in bright crimson
        buf.disc(joints["shoulder_a"][0], shoulder_y + 2, 2.3, red)
        if view != "side":
            buf.disc(joints["shoulder_b"][0], shoulder_y + 2, 2.3, red)
        buf.column(cx, hip_y - 2, hip_y, spec["torso_bot"] + 0.6, spec["torso_bot"] + 0.4, red)
        buf.pix(cx, hip_y - 1, gloss[0])


def _prone(buf: Buf, spec: dict, pose: dict, pal: SpritePalette) -> tuple[tuple[float, float], tuple[float, float]]:
    """Fallen body resting on the sole line, head toward the left."""
    skin = pal.ramp(spec["skin"])
    cloth = pal.ramp(spec["cloth"])
    boot = pal.ramp(spec["boot"])
    shift = pose["shift_x"]
    buf.column(18 + shift, 80, SOLE_Y, 6.5, 5.5, cloth)
    buf.column(30 + shift, 82, SOLE_Y, 7.0, 6.0, cloth)
    buf.column(44 + shift, 84, SOLE_Y, 4.5, 3.5, pal.ramp(spec["pants"]))
    buf.column(54 + shift, 86, SOLE_Y, 3.2, 3.6, boot)
    buf.disc(12 + shift, 84, 5.2, skin, y_hi=SOLE_Y)
    if spec["outfit"] == "moto":
        buf.disc(12 + shift, 84, 5.4, pal.ramp(spec["cloth"]), y_hi=SOLE_Y)
        buf.column(12 + shift, 82, 85, 4.0, 3.5, pal.ramp(spec["visor"]), y_hi=SOLE_Y)
    elif spec["outfit"] in ("ming_armor", "qing_armor"):
        buf.disc(12 + shift, 82, 4.6, pal.ramp(spec["metal"]), y_hi=86)
    buf.column(CX, SOLE_Y - 1, SOLE_Y, 16.0, 18.0, boot)
    return (22 + shift, 84), (16 + shift, 86)


def render_body(spec: dict, action: str, view: str, frame: int, count: int) -> tuple[Buf, dict]:
    return render_pose(spec, pose_at(action, frame, count, view), view, action)


def prepared_spec(char_id: str) -> dict:
    """A character spec with metrics and palette filled in, ready for render_pose."""
    for raw in character_specs():
        if raw["char_id"] == char_id:
            spec = dict(raw)
            spec["metrics"] = _metrics(spec)
            spec["palette"] = SpritePalette(f"{spec['char_id']}_cinematic", spec["palette_groups"])
            return spec
    raise KeyError(char_id)


BODY_PARTS = frozenset({"far_leg", "near_leg", "body"})


def render_pose(spec: dict, pose: dict, view: str, action: str = "", parts="all") -> tuple[Buf, dict]:
    """Draw one authored pose. parts is "all" or any of "far_leg", "near_leg", "body".

    Drawing the legs apart from the body lets a compositor put a car sill or a door between them.
    """
    wanted = BODY_PARTS if parts == "all" else frozenset([parts] if isinstance(parts, str) else parts)
    if not wanted <= BODY_PARTS:
        raise ValueError(f"unknown body parts: {sorted(wanted - BODY_PARTS)}")
    pal: SpritePalette = spec["palette"]
    buf = Buf()
    if pose["prone"] >= 0.72:
        hand_a, hand_b = _prone(buf, spec, pose, pal)
        joints = {"hand_a": hand_a, "hand_b": hand_b, "shoulder_a": hand_a, "view": view, "prone": True}
        return buf, joints
    joints = _layout(spec, pose, view)
    joints["prone"] = False
    pants = pal.ramp(spec["pants"])
    boot = pal.ramp(spec["boot"])
    cloth = pal.ramp(spec["cloth"])
    skin = pal.ramp(spec["skin"])
    glove = spec["outfit"] in ("moto", "raider")
    hand_ramp = pal.ramp(spec["cloth"] if spec["outfit"] == "moto" else spec["skin"])
    if spec["outfit"] == "raider":
        hand_ramp = pal.ramp(spec["leather"])
    # Far / back leg uses darkened ramp so both legs stay unmistakably separate at 1x scale.
    back_leg, front_leg = joints["leg_b"], joints["leg_a"]
    far_pants = _darken_ramp(pants) if view == "side" else pants
    far_boot = _darken_ramp(boot) if view == "side" else boot
    far_cloth = _darken_ramp(cloth) if view == "side" else cloth
    far_hand = _darken_ramp(hand_ramp) if view == "side" else hand_ramp
    if view != "side" and pose["foot_b"][1] > pose["foot_a"][1]:
        back_leg, front_leg = joints["leg_a"], joints["leg_b"]
    knee_acc = pal.ramp(spec["accent"]) if spec["outfit"] == "moto" else (pal.ramp(spec["metal"]) if spec["outfit"] in ("ming_armor", "qing_armor") else None)
    if "far_leg" in wanted:
        _draw_leg(buf, back_leg, far_pants, far_boot, spec["thigh_r"], spec["shin_r"], spec["boot_h"], view=view, accent=knee_acc)
    if "body" not in wanted:
        if "near_leg" in wanted:
            _draw_leg(buf, front_leg, pants, boot, spec["thigh_r"], spec["shin_r"], spec["boot_h"], view=view, accent=knee_acc)
        return buf, joints
    y_arm = int(round(joints["shoulder_y"]))
    pauldron = pal.ramp(spec["metal"]) if spec["outfit"] in ("ming_armor",) else (pal.ramp(spec["trim"]) if spec["outfit"] == "qing_armor" else (pal.ramp(spec["accent"]) if spec["outfit"] == "moto" else None))
    cuff = pal.ramp(spec["accent"]) if spec["outfit"] in ("ming_armor", "moto") else (pal.ramp(spec["trim"]) if spec["outfit"] == "qing_armor" else None)
    plate = pal.ramp(spec["metal"]) if spec["outfit"] == "ming_armor" else None
    studs = pal.ramp(spec["trim"]) if spec["outfit"] == "ming_armor" else None
    if view == "side":
        # Draw far-side arm BEFORE torso so it emerges cleanly in front of the chest with depth shading
        _draw_arm(buf, joints["shoulder_b"], joints["elbow_b"], joints["hand_b"], far_cloth, far_hand, spec["arm_r"] * 0.94, y_arm, pauldron=_darken_ramp(pauldron) if pauldron else None, cuff=_darken_ramp(cuff) if cuff else None, plate=_darken_ramp(plate) if plate else None, studs=_darken_ramp(studs) if studs else None)
    _draw_torso_sculpted(
        buf,
        joints["shoulder_x"],
        int(round(joints["shoulder_y"])),
        int(round(joints["hip"][1])),
        spec["torso_top"],
        spec["torso_bot"],
        cloth,
        view=view,
    )
    _outfit(buf, spec, joints, pose, pal)
    if "near_leg" in wanted:
        _draw_leg(buf, front_leg, pants, boot, spec["thigh_r"], spec["shin_r"], spec["boot_h"], view=view, accent=knee_acc)
    _draw_neck(buf, joints, skin if spec["outfit"] != "moto" else pal.ramp(spec["cloth"]), spec["neck_w"])
    _draw_head(buf, joints, skin if spec["outfit"] != "moto" else pal.ramp(spec["metal"]), spec["head_rx"])
    _hair(buf, spec, joints, pal)
    _helmet(buf, spec, joints, pal)
    _face(buf, spec, joints, pose, pal)
    if view == "side":
        _draw_arm(buf, joints["shoulder_a"], joints["elbow_a"], joints["hand_a"], cloth, hand_ramp, spec["arm_r"], y_arm, pauldron=pauldron, cuff=cuff, plate=plate, studs=studs)
    else:
        _draw_arm(buf, joints["shoulder_b"], joints["elbow_b"], joints["hand_b"], cloth, hand_ramp, spec["arm_r"], y_arm, pauldron=pauldron, cuff=cuff, plate=plate, studs=studs)
        _draw_arm(buf, joints["shoulder_a"], joints["elbow_a"], joints["hand_a"], cloth, hand_ramp, spec["arm_r"], y_arm, pauldron=pauldron, cuff=cuff, plate=plate, studs=studs)
    if glove:
        buf.disc(joints["hand_a"][0], joints["hand_a"][1], spec["arm_r"] * 1.15, hand_ramp)
        buf.disc(joints["hand_b"][0], joints["hand_b"][1], spec["arm_r"] * 1.1, hand_ramp)
    if action == "door_open" and spec["char_id"] == "apoc_survivor" and not joints.get("prone"):
        _draw_door_reach_hand(buf, joints, hand_ramp)
    return buf, joints


def _draw_door_reach_hand(buf: Buf, joints: dict, skin: list[int]) -> None:
    """Palm plus a thumb and three curled fingers, so the door hand is not a cuff blob."""
    hx, hy = joints["hand_a"]
    ex, ey = joints["elbow_a"]
    dx, dy = float(hx) - float(ex), float(hy) - float(ey)
    mag = math.hypot(dx, dy) or 1.0
    ux, uy = dx / mag, dy / mag
    px, py = -uy, ux
    buf.pix(hx + px * 2.8, hy + py * 2.8, skin[0])
    buf.pix(hx + px * 3.4, hy + py * 3.4, skin[1])
    for lateral in (-1.5, 0.0, 1.5):
        fx = hx + ux * 3.6 + px * lateral
        fy = hy + uy * 3.6 + py * lateral
        buf.pix(fx, fy, skin[0])
        buf.pix(fx + ux * 1.1, fy + uy * 1.1, skin[1])


def _fit_tip(x: float, y: float, ux: float, uy: float, length: float) -> tuple[float, float, float]:
    chosen = 4.0
    tip = (x + ux * chosen, y + uy * chosen)
    for test in range(int(length), 3, -1):
        tx = x + ux * test
        ty = y + uy * test
        if 4.0 <= tx <= 60.0 and 6.0 <= ty <= 88.0:
            return tx, ty, float(test)
    return tip[0], tip[1], chosen


def paint_weapon(buf: Buf, spec: dict, weapon: str, joints: dict, action: str, view: str) -> tuple[float, float]:
    """Draw a high-readability cinematic weapon continuing the weapon arm. Returns muzzle/blade tip."""
    pal: SpritePalette = spec["palette"]
    hx, hy = joints["hand_a"]
    if joints.get("prone"):
        sx, sy = hx - 6, hy
    else:
        sx, sy = joints["shoulder_a"]
    dx, dy = hx - sx, hy - sy
    length = math.hypot(dx, dy) or 1.0
    ux, uy = dx / length, dy / length
    # In combat side stance, orient rifles/matchlocks crisply forward and sabers along dramatic diagonal arc
    if view == "side" and weapon in ("matchlock_gun", "assault_rifle") and action in ("aim", "aim_rifle", "shoot", "shoot_rifle", "crouch_cover", "alert_idle"):
        ux, uy = 0.99, -0.10
    elif view == "side" and weapon == "ming_saber" and action == "parry":
        ux, uy = 0.35, -0.94
    elif view == "side" and weapon == "ming_saber" and action in ("slash", "slash_heavy"):
        ux, uy = 0.72, -0.69 if hy < 48 else 0.62
    reach = {"side": 23.0, "front": 11.0, "back": 12.0}[view]
    if action in ("slash", "slash_heavy", "parry") and weapon == "ming_saber":
        reach += 4.0 if view == "side" else 2.0
    if weapon in ("matchlock_gun", "assault_rifle") and view == "side":
        reach = 25.0 if weapon == "matchlock_gun" else 22.0
    tip_x, tip_y, reach = _fit_tip(hx, hy, ux, uy, reach)
    x0, y0 = hx - ux * 4.0, hy - uy * 4.0
    px, py = -uy, ux
    if weapon == "ming_saber":
        steel = pal.ramp(spec["metal"])
        red = pal.ramp(spec["accent"])
        gold = pal.ramp(spec["trim"])
        # Curved Ming Yanlingdao (雁翎腰刀): bright gleaming blade + fuller + brass disc guard + red tassel
        mid_x = (hx + tip_x) * 0.5 + px * 2.2
        mid_y = (hy + tip_y) * 0.5 + py * 2.2
        buf.capsule(x0, y0, hx, hy, 1.1, pal.ramp(spec["boot"]), y_hi=88)  # wrapped hilt
        buf.capsule(hx, hy, mid_x, mid_y, 1.55, steel, y_hi=88)
        buf.capsule(mid_x, mid_y, tip_x, tip_y, 1.25, steel, y_hi=88)
        # Gleaming white-steel cutting edge highlight along convex side
        for s in range(1, 10):
            t = s / 10.0
            bx = (1 - t) * (1 - t) * hx + 2 * (1 - t) * t * mid_x + t * t * tip_x
            by = (1 - t) * (1 - t) * hy + 2 * (1 - t) * t * mid_y + t * t * tip_y
            buf.pix(bx + px * 0.9, by + py * 0.9, steel[0], y_hi=88)
        # Brass disc crossguard & crimson pommel tassel (connected to hilt for single-component QC)
        buf.disc(hx + ux * 1.2, hy + uy * 1.2, 2.0, gold, y_hi=88)
        buf.capsule(x0, y0, x0, y0 + 3.2, 0.9, red, y_hi=88)
        # Connected speed-arc sheen hugging blade back on active slash frames
        if action in ("slash", "slash_heavy") and view == "side":
            buf.capsule(hx + ux * 3.0, hy + uy * 3.0, mid_x - px * 1.3, mid_y - py * 1.3, 1.0, [steel[0], steel[0], red[0], steel[1]], y_hi=88)
        return tip_x, tip_y
    metal = pal.ramp(spec["metal"])
    grip = pal.ramp(spec["boot"] if weapon != "pistol" else spec["cloth"])
    if weapon == "matchlock_gun":
        wood = pal.ramp(spec["wood"])
        gold = pal.ramp(spec["trim"])
        stock_x, stock_y = hx - ux * 9.0, hy - uy * 9.0 + 1.5
        buf.capsule(stock_x, stock_y, hx + ux * 10.0, hy + uy * 10.0, 1.85, wood, y_hi=88)
        buf.capsule(hx - ux * 2.0, hy - uy * 2.0 - 0.8, tip_x, tip_y, 1.25, metal, y_hi=88)
        # Brass barrel bands & glowing matchcord spark
        for frac in (0.35, 0.72):
            bx = hx + (tip_x - hx) * frac
            by = hy + (tip_y - hy) * frac
            buf.pix(bx, by, gold[0], y_hi=88)
            buf.pix(bx, by + 1, gold[1], y_hi=88)
        buf.pix(hx + ux * 2.0, hy + uy * 2.0 - 1.5, pal.ramp(spec["accent"])[0], y_hi=88)
    elif weapon == "assault_rifle":
        body = pal.ramp(spec["cloth2"] if "cloth2" in spec else spec["cloth"])
        stock_x, stock_y = hx - ux * 8.0, hy - uy * 8.0 + 0.8
        # Tactical stock -> receiver -> curved magazine -> handguard -> steel barrel & front sight
        buf.capsule(stock_x, stock_y, hx + ux * 9.0, hy + uy * 9.0, 1.9, body, y_hi=88)
        buf.capsule(hx + ux * 3.0, hy + uy * 3.0 - 0.5, tip_x, tip_y, 1.15, metal, y_hi=88)
        buf.column(hx + ux * 4.5, int(hy + 1), int(hy + 6), 1.4, 1.6, body, y_hi=88)
        buf.pix(tip_x - ux * 2.0, tip_y - 1.2, metal[0], y_hi=88)
    else:
        buf.capsule(hx - ux * 3.0, hy - uy * 3.0, tip_x, tip_y, 1.35, metal, y_hi=88)
        buf.disc(hx, hy, 1.7, grip, y_hi=88)
    return tip_x, tip_y


def _debug_widths(image: np.ndarray) -> str:
    measured = measure_head_body(image)
    mask = image[..., 3] == 255
    ys = np.nonzero(mask)[0]
    if len(ys) == 0:
        return "empty"
    y0, y1 = int(ys.min()), int(ys.max())
    lines = [f"measure={measured} bbox={y0}-{y1}"]
    cx = measured["cx"] if measured else 32
    for y in range(y0, min(y1, y0 + 24) + 1):
        lines.append(f"  y{y}: row {int(mask[y].sum())}")
    lines.append(f"cx={cx}")
    return "\n".join(lines)


def _check_proportions(sheet: np.ndarray, spec: dict) -> dict:
    reports = {}
    for view, row in (("front", 0), ("side", 1), ("back", 2)):
        tile = sheet[row * CELL_H:(row + 1) * CELL_H, 0:CELL_W]
        measured = measure_head_body(tile)
        reports[view] = measured
        if measured is None:
            raise RuntimeError(f"{spec['char_id']} {view} proportion failed\n{_debug_widths(tile)}")
        full = int(np.nonzero(tile[..., 3] == 255)[0].max() - np.nonzero(tile[..., 3] == 255)[0].min() + 1)
        if full > 84:
            raise RuntimeError(f"{spec['char_id']} {view} full height {full} > 84\n{_debug_widths(tile)}")
        if not 5.6 <= measured["head_body_ratio"] <= 7.4:
            raise RuntimeError(f"{spec['char_id']} {view} ratio {measured['head_body_ratio']}\n{_debug_widths(tile)}")
        # The sole outline has to sit on the foot row for the standing reference.
        if int(measured["foot"]) != FOOT_Y:
            raise RuntimeError(f"{spec['char_id']} {view} foot {measured['foot']} != {FOOT_Y}")
    front = reports["front"]
    if not 72 <= front["body_height_px"] <= 78:
        raise RuntimeError(f"{spec['char_id']} body {front['body_height_px']} outside 72-78\n{_debug_widths(sheet[:CELL_H, :CELL_W])}")
    if not 11 <= front["head_height_px"] <= 12:
        raise RuntimeError(f"{spec['char_id']} head {front['head_height_px']} outside 11-12\n{_debug_widths(sheet[:CELL_H, :CELL_W])}")
    if not 6.0 <= front["head_body_ratio"] <= 6.8:
        raise RuntimeError(f"{spec['char_id']} ratio {front['head_body_ratio']} outside 6.0-6.8")
    return front


def build_character(spec: dict) -> dict:
    spec = dict(spec)
    spec["metrics"] = _metrics(spec)
    spec["palette"] = SpritePalette(f"{spec['char_id']}_cinematic", spec["palette_groups"])
    pal: SpritePalette = spec["palette"]
    max_frames = max(item[1] for item in ACTIONS)
    total_rows = len(ACTIONS) * 3
    sheet = np.zeros((total_rows * CELL_H, max_frames * CELL_W, 4), dtype=np.uint8)
    variant_sheets = {
        weapon: np.zeros_like(sheet) for weapon in spec["variants"]
    }
    actions_doc: dict = {}
    row_cursor = 0
    for name, frames, fps, loop, stride, contact, src, dst in ACTIONS:
        directions = {}
        for view in ("front", "side", "back"):
            hands: list[list[int]] = []
            offhands: list[list[int]] = []
            muzzles: list[list[int]] = []
            for frame in range(frames):
                buf, joints = render_body(spec, name, view, frame, frames)
                gun_image = None
                gun_tip = None
                if spec["variants"]:
                    base_image = _rgba(buf.idx, pal)
                    for weapon in spec["variants"]:
                        painted = buf.copy()
                        tip = paint_weapon(painted, spec, weapon, joints, name, view)
                        variant_image = _rgba(painted.idx, pal)
                        x = frame * CELL_W
                        y = row_cursor * CELL_H
                        variant_sheets[weapon][y:y + CELL_H, x:x + CELL_W] = variant_image
                        if weapon == spec.get("muzzle_prop"):
                            gun_image = variant_image
                            gun_tip = tip
                else:
                    if name in GUN_ACTIONS:
                        gun_tip = paint_weapon(buf, spec, "pistol", joints, name, view)
                    base_image = _rgba(buf.idx, pal)
                    if name in GUN_ACTIONS:
                        gun_image = base_image
                x = frame * CELL_W
                y = row_cursor * CELL_H
                sheet[y:y + CELL_H, x:x + CELL_W] = base_image
                hands.append(_snap(base_image, joints["hand_a"][0], joints["hand_a"][1]))
                offhands.append(_snap(base_image, joints["hand_b"][0], joints["hand_b"][1]))
                if view == "side" and name in GUN_ACTIONS and gun_image is not None and gun_tip is not None:
                    muzzles.append(_snap(gun_image, gun_tip[0], gun_tip[1]))
            entry = {"row": row_cursor, "hand": hands, "offhand": offhands}
            if muzzles:
                entry["muzzle"] = muzzles
            directions[view] = entry
            row_cursor += 1
        action_doc = {
            "frames": frames,
            "fps": fps,
            "loop": loop,
            "directions": directions,
            "transition_from": src,
            "transition_to": dst,
            "grounded_frames": list(range(frames)),
        }
        if stride is not None:
            action_doc["stride_px"] = stride
        if contact is not None:
            action_doc["contact_frame"] = contact
        actions_doc[name] = action_doc

    front = _check_proportions(sheet, spec)
    folder = LIBRARY / spec["char_id"]
    folder.mkdir(parents=True, exist_ok=True)
    variant_dir = folder / "variants"
    if spec["variants"]:
        variant_dir.mkdir(parents=True, exist_ok=True)
    sheet_path = folder / "sheet.png"
    Image.fromarray(sheet, "RGBA").save(sheet_path)
    for weapon, image in variant_sheets.items():
        Image.fromarray(image, "RGBA").save(variant_dir / f"{weapon}.png")
    if variant_dir.is_dir():
        for stale in variant_dir.glob("*.png"):
            if stale.stem not in spec["variants"]:
                stale.unlink()
        if not spec["variants"] and not any(variant_dir.iterdir()):
            variant_dir.rmdir()

    full_height = int(front["full_height_px"])
    ratio = float(front["head_body_ratio"])
    char_doc = {
        "schema_version": 1,
        "char_id": spec["char_id"],
        "name": spec["title"],
        "title": spec["title"],
        "cell": [CELL_W, CELL_H],
        "foot": [FOOT_X, FOOT_Y],
        "shadow_w": spec["shadow_w"],
        "height_px": full_height,
        "body_height_px": int(front["body_height_px"]),
        "head_height_px": int(front["head_height_px"]),
        "head_body_ratio": ratio,
        "era": spec["era"],
        "world": spec["world"],
        "style_tier": "production_v2",
        "tags": spec["tags"],
        "persona": spec["persona"],
        "actions": actions_doc,
    }
    if spec["variants"]:
        char_doc["variants"] = list(spec["variants"])
    if spec.get("muzzle_prop"):
        char_doc["muzzle_prop"] = spec["muzzle_prop"]
    (folder / "character.json").write_text(json.dumps(char_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (folder / "palette.json").write_text(json.dumps(pal.as_json(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    digest = hashlib.sha256(sheet_path.read_bytes()).hexdigest()[:16]
    source = {
        "origin": "authored",
        "provider": "godot_pixel",
        "model": "gen_cinematic_characters",
        "prompt": spec["prompt"],
        "seed": int(spec["seed"]),
        "cost_usd": 0.0,
        "license": "CC0-1.0",
        "author": "soundbook_pipeline",
        "source_url": "local://gen_cinematic_characters",
        "input_hash": digest,
        "created_at": CREATED_AT,
        "era": spec["era"],
        "world": spec["world"],
        "style_tier": "production_v2",
        "head_body_ratio": ratio,
        "body_height_px": int(front["body_height_px"]),
        "head_height_px": int(front["head_height_px"]),
    }
    if spec["variants"]:
        source["variants"] = {weapon: f"variants/{weapon}.png" for weapon in spec["variants"]}
    (folder / "source.json").write_text(json.dumps(source, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "char_id": spec["char_id"],
        "height_px": full_height,
        "body_height_px": int(front["body_height_px"]),
        "head_height_px": int(front["head_height_px"]),
        "head_body_ratio": ratio,
        "actions": len(actions_doc),
        "colors": len(pal.hexes),
        "folder": str(folder),
    }


def _palette_of(*groups: list[str] | str) -> list:
    return [OUTLINE, *groups]


def character_specs() -> list[dict]:
    skin_ming = ["#f6d2b2", "#e2b48c", "#c48b62", "#8d5a3c"]
    steel = ["#e7eef5", "#b7c5d2", "#7d8c9b", "#4c5968"]
    red = ["#e4544a", "#c12e32", "#8a1c22", "#541218"]
    return [
        {
            "char_id": "ming_soldier",
            "title": "明末边军",
            "era": "ming_1644",
            "world": "ming",
            "tags": ["明", "边军", "棉甲"],
            "seed": 7016,
            "shadow_w": 16,
            "persona": {"age": "adult", "gender": "m", "build": "lean"},
            "build": "lean",
            "outfit": "ming_armor",
            "body_h": 76,
            "head_h": 12,
            "leg_frac": 0.49,
            "boot_h": 6,
            "stance": 5.2,
            "shoulder_w": 8.0,
            "torso_top": 7.6,
            "torso_bot": 5.8,
            "head_rx": 6.1,
            "neck_w": 2.35,
            "thigh_r": 2.9,
            "shin_r": 2.25,
            "arm_r": 2.05,
            "upper": 12.0,
            "fore": 11.0,
            "skin": skin_ming,
            "hair": ["#3a3028", "#241c16", "#100e0c"],
            "cloth": steel,
            "metal": steel,
            "accent": red,
            "trim": ["#f2d48a", "#d4a84a", "#a67c28"],
            "boot": ["#3a3438", "#241e22", "#141216", "#4a4448"],
            "pants": ["#4a4038", "#322c28", "#221e1c", "#5c534c"],
            "wood": ["#c49a6a", "#8a623c", "#5c4028"],
            "eye": "#f7f3ea",
            "lip": "#b4645c",
            "variants": ["ming_saber", "matchlock_gun"],
            "muzzle_prop": "matchlock_gun",
            "prompt": "lean late-Ming garrison soldier, silver brigandine lamellar, red sash and waist skirt, conical iron helmet with a short red tuft, dark boots, 6-head adult",
            "palette_groups": _palette_of(
                skin_ming, ["#3a3028", "#241c16", "#100e0c"], steel, red,
                ["#f2d48a", "#d4a84a", "#a67c28"],
                ["#3a3438", "#241e22", "#141216", "#4a4448"],
                ["#4a4038", "#322c28", "#221e1c", "#5c534c"],
                ["#c49a6a", "#8a623c", "#5c4028"],
                "#f7f3ea", "#b4645c",
            ),
        },
        {
            "char_id": "qing_bannerman",
            "title": "清初八旗甲兵（镶黄旗）",
            "era": "ming_1644",
            "world": "ming",
            "tags": ["清", "镶黄旗", "甲兵"],
            "seed": 7017,
            "shadow_w": 22,
            "persona": {"age": "adult", "gender": "m", "build": "heavy"},
            "build": "broad",
            "outfit": "qing_armor",
            "body_h": 78,
            "head_h": 12,
            "leg_frac": 0.48,
            "boot_h": 8,
            "stance": 6.6,
            "shoulder_w": 11.0,
            "torso_top": 10.6,
            "torso_bot": 8.6,
            "head_rx": 6.5,
            "neck_w": 2.7,
            "thigh_r": 3.55,
            "shin_r": 2.85,
            "arm_r": 2.65,
            "upper": 12.0,
            "fore": 11.0,
            "skin": ["#f0c8a4", "#d9a784", "#b88864", "#8a6044"],
            "hair": ["#2a2224", "#120e10", "#3c3436"],
            "cloth": ["#d23a38", "#a82428", "#74181c", "#481014"],
            "metal": ["#d5dde6", "#a8b4c0", "#6e7c8a", "#46525e"],
            "accent": ["#d23a38", "#a82428", "#74181c", "#481014"],
            "trim": ["#f2d15e", "#d4a62e", "#a67c14", "#6e5410"],
            "boot": ["#2c2428", "#161216", "#3e3438", "#100c10"],
            "pants": ["#3a3034", "#241c20", "#161214", "#4a4044"],
            "wood": ["#c49668", "#8d6438", "#5e4224"],
            "eye": "#f7f3ea",
            "lip": "#a85a52",
            "variants": ["matchlock_gun", "ming_saber"],
            "muzzle_prop": "matchlock_gun",
            "prompt": "broad Bordered Yellow Banner armored warrior, studded red brigandine with yellow trim, iron helmet, red neck guard, pointed finial, tall riding boots",
            "palette_groups": _palette_of(
                ["#f0c8a4", "#d9a784", "#b88864", "#8a6044"],
                ["#2a2224", "#120e10", "#3c3436"],
                ["#d23a38", "#a82428", "#74181c", "#481014"],
                ["#d5dde6", "#a8b4c0", "#6e7c8a", "#46525e"],
                ["#f2d15e", "#d4a62e", "#a67c14", "#6e5410"],
                ["#2c2428", "#161216", "#3e3438", "#100c10"],
                ["#3a3034", "#241c20", "#161214", "#4a4044"],
                ["#c49668", "#8d6438", "#5e4224"],
                "#f7f3ea", "#a85a52",
            ),
        },
        {
            "char_id": "apoc_survivor",
            "title": "废土幸存者",
            "era": "post_apoc",
            "world": "apocalypse",
            "tags": ["废土", "幸存者"],
            "seed": 7018,
            "shadow_w": 18,
            "persona": {"age": "adult", "gender": "m", "build": "regular"},
            "build": "rugged",
            "outfit": "survivor",
            "body_h": 75,
            "head_h": 12,
            "leg_frac": 0.51,
            "boot_h": 7,
            "stance": 5.4,
            "shoulder_w": 9.0,
            "torso_top": 8.8,
            "torso_bot": 6.8,
            "head_rx": 6.0,
            "neck_w": 2.4,
            "thigh_r": 3.15,
            "shin_r": 2.45,
            "arm_r": 2.25,
            "upper": 11.5,
            "fore": 10.5,
            "skin": ["#efc8a8", "#d4a688", "#b48664", "#7d5840"],
            "hair": ["#2a241c", "#14110e", "#4a4034"],
            "cloth": ["#a8b484", "#7c8a5c", "#526244", "#33402c"],
            "cloth2": ["#8a9098", "#5c646c", "#3a4048", "#22262c"],
            "metal": ["#d0d8e0", "#98a4b0", "#687480", "#46505a"],
            "accent": ["#d0a868", "#a88448", "#7a5c28"],
            "pants": ["#7e9cb8", "#567898", "#3c5874", "#2a3c50"],
            "boot": ["#4a4034", "#2e2820", "#1a1612", "#5c5348"],
            "pack": ["#6e6254", "#4e463c", "#322c26", "#867868"],
            "strap": "#d0a868",
            "scar": "#b06a62",
            "eye": "#f7f3ea",
            "lip": "#b08070",
            "variants": ["assault_rifle"],
            "muzzle_prop": "assault_rifle",
            "prompt": "rugged wasteland drifter, olive-charcoal hooded jacket, sling pack, denim cargo trousers, heavy boots, scarred face and dark hair",
            "palette_groups": _palette_of(
                ["#efc8a8", "#d4a688", "#b48664", "#7d5840"],
                ["#2a241c", "#14110e", "#4a4034"],
                ["#a8b484", "#7c8a5c", "#526244", "#33402c"],
                ["#8a9098", "#5c646c", "#3a4048", "#22262c"],
                ["#d0d8e0", "#98a4b0", "#687480", "#46505a"],
                ["#7e9cb8", "#567898", "#3c5874", "#2a3c50"],
                ["#4a4034", "#2e2820", "#1a1612", "#5c5348"],
                ["#6e6254", "#4e463c", "#322c26", "#867868"],
                "#d0a868", "#b06a62", "#f7f3ea", "#b08070",
            ),
        },
        {
            "char_id": "apoc_raider",
            "title": "废土掠夺者",
            "era": "post_apoc",
            "world": "apocalypse",
            "tags": ["废土", "掠夺者"],
            "seed": 7019,
            "shadow_w": 20,
            "persona": {"age": "adult", "gender": "m", "build": "stocky"},
            "build": "stocky",
            "outfit": "raider",
            "body_h": 73,
            "head_h": 11,
            "leg_frac": 0.49,
            "boot_h": 6,
            "stance": 6.8,
            "shoulder_w": 11.2,
            "torso_top": 10.8,
            "torso_bot": 9.4,
            "head_rx": 6.7,
            "neck_w": 2.65,
            "thigh_r": 3.85,
            "shin_r": 3.05,
            "arm_r": 2.85,
            "upper": 11.0,
            "fore": 10.0,
            "skin": ["#e4bc9c", "#c89878", "#a07858", "#74503c"],
            "hair": ["#1c1612", "#0c0a08", "#3a3028"],
            "cloth": ["#5c5148", "#3e3630", "#26201c", "#6e6258"],
            "cloth2": ["#8a7058", "#66543e", "#403428", "#a08870"],
            "leather": ["#6a5c4c", "#4a4036", "#2e2822", "#1a1614"],
            "metal": ["#c5ced6", "#8e98a2", "#5c666e", "#3e464c"],
            "accent": ["#d15a3c", "#a83822", "#742414", "#e07858"],
            "pants": ["#6a5a48", "#4a3c32", "#2e241e", "#7a6a58"],
            "boot": ["#3e342c", "#261e18", "#14100e", "#52463c"],
            "eye": "#f7f3ea",
            "lip": "#a06048",
            "variants": ["assault_rifle"],
            "muzzle_prop": "assault_rifle",
            "prompt": "stocky wasteland marauder, spiked leather pauldron, rust-red scarf mask, utility vest, worn boots",
            "palette_groups": _palette_of(
                ["#e4bc9c", "#c89878", "#a07858", "#74503c"],
                ["#1c1612", "#0c0a08", "#3a3028"],
                ["#5c5148", "#3e3630", "#26201c", "#6e6258"],
                ["#8a7058", "#66543e", "#403428", "#a08870"],
                ["#6a5c4c", "#4a4036", "#2e2822", "#1a1614"],
                ["#c5ced6", "#8e98a2", "#5c666e", "#3e464c"],
                ["#d15a3c", "#a83822", "#742414", "#e07858"],
                ["#6a5a48", "#4a3c32", "#2e241e", "#7a6a58"],
                ["#3e342c", "#261e18", "#14100e", "#52463c"],
                "#f7f3ea", "#a06048",
            ),
        },
        {
            "char_id": "moto_rider",
            "title": "机车骑手",
            "era": "modern",
            "world": "modern",
            "tags": ["机车", "骑手"],
            "seed": 7020,
            "shadow_w": 16,
            "persona": {"age": "adult", "gender": "f", "build": "slim"},
            "build": "sleek",
            "outfit": "moto",
            "body_h": 76,
            "head_h": 12,
            "leg_frac": 0.51,
            "boot_h": 8,
            "stance": 4.6,
            "shoulder_w": 7.6,
            "torso_top": 7.2,
            "torso_bot": 5.4,
            "head_rx": 6.0,
            "neck_w": 2.2,
            "thigh_r": 2.75,
            "shin_r": 2.15,
            "arm_r": 2.0,
            "upper": 11.5,
            "fore": 10.5,
            "skin": ["#5e6372", "#3e4250", "#262834", "#8a92a4"],
            "hair": ["#262834", "#3e4250", "#5e6372"],
            "cloth": ["#8a92a4", "#5e6372", "#3e4250", "#262834"],
            "metal": ["#f7f9fc", "#d4dce8", "#9ea9bc", "#6d788b"],
            "accent": ["#ff4252", "#d61f32", "#961424", "#5c0f1a"],
            "visor": ["#1b3b4b", "#2d6f88", "#8ae6ff", "#102430"],
            "boot": ["#434652", "#282a34", "#5e6372", "#181a22"],
            "pants": ["#4f5464", "#363a48", "#232632", "#6c7284"],
            "eye": "#8ae6ff",
            "lip": "#961424",
            "variants": [],
            "muzzle_prop": None,
            "prompt": "sleek pearl-silver and racing-crimson armored motorcycle rider, glossy full-face helmet with bright cyan visor, charcoal leather jacket with red speed stripes, riding boots and gloves",
            "palette_groups": _palette_of(
                ["#8a92a4", "#5e6372", "#3e4250", "#262834"],
                ["#f7f9fc", "#d4dce8", "#9ea9bc", "#6d788b"],
                ["#ff4252", "#d61f32", "#961424", "#5c0f1a"],
                ["#1b3b4b", "#2d6f88", "#8ae6ff", "#102430"],
                ["#434652", "#282a34", "#181a22"],
                ["#4f5464", "#363a48", "#232632", "#6c7284"],
            ),
        },
    ]


CONTACT_ROWS = [
    ("stand", "idle", 0, None),
    ("walk", "walk", 2, None),
    ("parry", "parry", 2, "melee"),
    ("slash", "slash", 2, "melee"),
    ("shoot", "shoot", 1, "gun"),
    ("crouch", "crouch_cover", 2, None),
    ("door", "door_open", 2, None),
]


def _weapon_for(meta: dict, kind: str | None) -> str | None:
    variants = meta.get("variants") if isinstance(meta.get("variants"), list) else []
    if kind == "melee":
        if "ming_saber" in variants:
            return "ming_saber"
        return variants[0] if variants else None
    if kind == "gun":
        muzzle = meta.get("muzzle_prop")
        if isinstance(muzzle, str) and muzzle:
            return muzzle
        return None
    return None


def render_contact(path: Path) -> None:
    specs = character_specs()
    scale = 3
    label_w = 78
    gap_dir = 4
    gap_char = 12
    header = 28
    cell_w, cell_h = CELL_W * scale, CELL_H * scale
    block_w = 3 * cell_w + 2 * gap_dir
    width = label_w + len(specs) * block_w + (len(specs) - 1) * gap_char + 10
    row_h = cell_h + 6
    height = header + len(CONTACT_ROWS) * row_h + 8
    canvas = Image.new("RGBA", (width, height), (16, 18, 26, 255))
    draw = ImageDraw.Draw(canvas)
    folders = []
    for index, spec in enumerate(specs):
        folder = LIBRARY / spec["char_id"]
        meta = json.loads((folder / "character.json").read_text(encoding="utf-8"))
        sheets = {"base": Image.open(folder / "sheet.png").convert("RGBA")}
        for weapon in meta.get("variants") or []:
            weapon_path = folder / "variants" / f"{weapon}.png"
            if weapon_path.is_file():
                sheets[weapon] = Image.open(weapon_path).convert("RGBA")
        folders.append((spec, meta, sheets))
        x = label_w + index * (block_w + gap_char)
        draw.text((x, 6), spec["char_id"], fill=(232, 226, 210, 255))
    for row_index, (label, action, frame, kind) in enumerate(CONTACT_ROWS):
        top = header + row_index * row_h
        draw.text((8, top + cell_h // 2 - 8), label, fill=(176, 186, 204, 255))
        for index, (spec, meta, sheets) in enumerate(folders):
            weapon = _weapon_for(meta, kind)
            source = sheets.get(weapon) if weapon else None
            if source is None:
                source = sheets["base"]
            block_x = label_w + index * (block_w + gap_char)
            spec_action = meta["actions"][action]
            use_frame = min(frame, int(spec_action["frames"]) - 1)
            for dir_index, view in enumerate(("front", "side", "back")):
                row = int(spec_action["directions"][view]["row"])
                box = (
                    use_frame * CELL_W,
                    row * CELL_H,
                    (use_frame + 1) * CELL_W,
                    (row + 1) * CELL_H,
                )
                tile = source.crop(box).resize((cell_w, cell_h), Image.Resampling.NEAREST)
                canvas.paste(tile, (block_x + dir_index * (cell_w + gap_dir), top), tile)
    path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(path)
    for _spec, _meta, sheets in folders:
        for image in sheets.values():
            image.close()


# Form-first plates. The 64×96 sheets stay on the library path the player already
# reads; these figures keep nose, chin, bracer and stride when a pixel cell cannot.

REALISM = ROOT / "output" / "stage7" / "realism_pass"
MING_YAW = math.radians(74)
QING_YAW = -MING_YAW


def _ffmpeg_bin() -> str:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return r"C:\Users\Hero1\AppData\Local\Programs\Python\Python312\Lib\site-packages\imageio_ffmpeg\binaries\ffmpeg-win-x86_64-v7.1.exe"


def _rgb(color, alpha=255):
    return (int(color[0]), int(color[1]), int(color[2]), alpha)


def _mix(a, b, t):
    return tuple(max(0, min(255, int(a[i] + (b[i] - a[i]) * t))) for i in range(3))


def _sm(t):
    t = max(0.0, min(1.0, float(t)))
    return t * t * (3.0 - 2.0 * t)


def _unit(x, y):
    mag = math.hypot(x, y) or 1.0
    return x / mag, y / mag


def _rot(x, y, rad):
    c, s = math.cos(rad), math.sin(rad)
    return x * c - y * s, x * s + y * c


def _project(cx, cy, yaw, fx, fy, fz):
    return (
        cx + fx * math.cos(yaw) + fz * math.sin(yaw),
        cy + fy,
        -fx * math.sin(yaw) + fz * math.cos(yaw),
    )


def _ell(draw, box, fill):
    x0, y0, x1, y1 = box
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    if x1 <= x0:
        x1 = x0 + 1
    if y1 <= y0:
        y1 = y0 + 1
    ink = _rgb(fill) if len(fill) == 3 else fill
    draw.ellipse((x0, y0, x1, y1), fill=ink)


def _ln(draw, a, b, width, fill):
    draw.line([a, b], fill=_rgb(fill) if len(fill) == 3 else fill, width=max(1, int(round(width))))


def _save(im: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    im.convert("RGB").save(path)


def _fit(im: Image.Image, w: int, h: int) -> Image.Image:
    im = im.convert("RGB")
    scale = min(w / im.width, h / im.height)
    framed = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (w, h), (14, 16, 20))
    canvas.paste(framed, ((w - framed.width) // 2, (h - framed.height) // 2))
    return canvas


_KIND = {
    "survivor": {
        "skin": ((232, 190, 156), (196, 138, 102), (132, 82, 56)),
        "hair": (36, 28, 24),
        "cloth": ((150, 156, 104), (96, 108, 70), (58, 66, 44)),
        "pants": ((118, 146, 168), (70, 98, 122), (42, 60, 78)),
        "boot": ((86, 68, 50), (46, 36, 28)),
        "pack": ((128, 106, 78), (78, 62, 46)),
        "strap": (188, 146, 86),
        "cap": True,
        "helmet": None,
        "scar": True,
        "beard": False,
        "rx": 27,
        "ry": 34,
        "eye": 11,
        "jaw": 1.0,
    },
    "ming": {
        "skin": ((236, 196, 164), (204, 148, 112), (140, 90, 62)),
        "hair": (42, 32, 28),
        "cloth": ((198, 206, 214), (132, 144, 156), (78, 90, 104)),
        "pants": ((92, 72, 58), (58, 44, 38), (36, 28, 26)),
        "boot": ((62, 48, 42), (32, 24, 22)),
        "pack": None,
        "strap": (168, 48, 44),
        "cap": False,
        "helmet": "ming",
        "scar": False,
        "beard": False,
        "rx": 26,
        "ry": 33,
        "eye": 10,
        "jaw": 0.94,
        "skirt": (156, 36, 40),
    },
    "qing": {
        "skin": ((228, 176, 140), (186, 124, 96), (120, 72, 54)),
        "hair": (28, 22, 22),
        "cloth": ((176, 48, 44), (120, 28, 30), (72, 16, 20)),
        "pants": ((70, 56, 52), (42, 32, 32), (26, 20, 20)),
        "boot": ((48, 36, 34), (24, 18, 18)),
        "pack": None,
        "strap": (214, 176, 72),
        "cap": False,
        "helmet": "qing",
        "scar": False,
        "beard": True,
        "rx": 31,
        "ry": 33,
        "eye": 12,
        "jaw": 1.14,
        "skirt": (120, 28, 30),
    },
}


def _draw_survivor_profile(draw, cx, cy, yaw, spec):
    """Side face with separate forehead, nose, lips, chin, neck and shoulder."""
    facing = 1.0 if math.sin(yaw) >= 0 else -1.0
    skin, skin_hi, skin_sh = spec["skin"]
    cloth = spec["cloth"]
    hair = spec["hair"]

    def P(x, y):
        return (cx + facing * x, cy + y)

    # Neck first, then the jaw overlaps it so the chin is not the same shape as the throat.
    draw.polygon([
        P(-13, 18), P(8, 28), P(6, 52), P(-16, 50),
    ], fill=_rgb(skin_sh))
    draw.polygon([
        P(-4, 26), P(10, 30), P(9, 54), P(0, 52),
    ], fill=_rgb(skin))
    # Shoulder slope, wider than the neck, in the jacket color.
    draw.polygon([
        P(-22, 46), P(16, 44), P(28, 62), P(-30, 64),
    ], fill=_rgb(cloth[1]))
    draw.polygon([
        P(-8, 46), P(14, 45), P(18, 54), P(-4, 54),
    ], fill=_rgb(cloth[0]))
    _ln(draw, P(-14, 48), P(12, 46), 2, cloth[2])

    # Profile skull. The crown is arched; the chin is a separate forward mass under the lip.
    draw.polygon([
        P(-16, -30), P(-2, -36), P(10, -32), P(14, -20),
        P(15, -8), P(20, 0), P(28, 8), P(18, 14),
        P(20, 18), P(15, 22), P(19, 26), P(14, 30),
        P(16, 38), P(4, 42), P(-10, 34), P(-18, 18),
        P(-20, -4), P(-18, -20),
    ], fill=_rgb(skin))
    # Forehead plane, lighter than the cap and clear of the nose.
    draw.polygon([
        P(6, -28), P(13, -24), P(14, -12), P(8, -14),
    ], fill=_rgb(skin_hi))
    # Under-jaw shadow keeps the chin off the neck.
    draw.polygon([
        P(2, 36), P(14, 34), P(10, 42), P(0, 40),
    ], fill=_rgb(skin_sh))
    chin = P(12, 36)
    _ell(draw, (chin[0] - 5, chin[1] - 4, chin[0] + 6, chin[1] + 5), skin_hi)

    # Curved cap. The brim is short and stops above the nose bridge.
    draw.polygon([
        P(-14, -28), P(-4, -38), P(8, -34), P(12, -22),
        P(4, -18), P(-12, -20),
    ], fill=_rgb(cloth[0]))
    draw.polygon([
        P(-6, -36), P(4, -34), P(2, -26), P(-8, -28),
    ], fill=_rgb(cloth[1]))
    # Hairline dips under the cap, so the crown is not one straight edge.
    _ln(draw, P(-2, -24), P(8, -18), 2, hair)
    _ln(draw, P(4, -20), P(12, -14), 2, hair)
    # Brim.
    draw.polygon([
        P(8, -16), P(22, -13), P(20, -9), P(8, -12),
    ], fill=_rgb(cloth[2]))

    # Goggle lens only over the eye. The nose, mouth and chin stay skin.
    eye = P(12, -4)
    _ell(draw, (eye[0] - 7, eye[1] - 5, eye[0] + 7, eye[1] + 5), (42, 32, 26))
    _ell(draw, (eye[0] - 4, eye[1] - 3, eye[0] + 5, eye[1] + 3), (210, 150, 64))
    _ell(draw, (eye[0] - 1, eye[1] - 1, eye[0] + 2, eye[1] + 2), (28, 22, 20))
    _ln(draw, P(-16, -6), P(6, -6), 2, (48, 40, 32))

    # Nose bridge, then a tip that steps forward of the bridge.
    draw.polygon([
        P(16, -6), P(22, 2), P(30, 9), P(20, 12), P(16, 4),
    ], fill=_rgb(skin_hi))
    _ell(draw, (P(27, 8)[0] - 3, P(27, 8)[1] - 3, P(27, 8)[0] + 4, P(27, 8)[1] + 3), skin)
    nostril = P(22, 12)
    _ell(draw, (nostril[0] - 2, nostril[1] - 1, nostril[0] + 3, nostril[1] + 2), skin_sh)

    # Lips are two masses with a dark opening, then a gap, then the chin.
    draw.polygon([P(14, 16), P(22, 17), P(16, 20)], fill=_rgb((196, 120, 108)))
    draw.polygon([P(14, 21), P(21, 22), P(15, 25)], fill=_rgb((176, 100, 96)))
    _ln(draw, P(14, 20), P(21, 20), 2, (110, 58, 58))
    _ln(draw, P(12, 28), P(18, 27), 2, skin_sh)
    return (cx, cy)


def _draw_portrait_head(draw, cx, cy, yaw, kind, light_from, warm=False):
    """One skull, projected by yaw. Cap/helmet rotate with the same yaw as the nose."""
    spec = _KIND[kind]
    if kind == "survivor" and abs(math.sin(yaw)) >= 0.75:
        return _draw_survivor_profile(draw, cx, cy, yaw, spec)
    rx, ry = spec["rx"], spec["ry"]
    skin, skin_hi, skin_sh = spec["skin"]
    if warm:
        skin_hi = _mix(skin_hi, (255, 196, 140), 0.35)
        skin_sh = _mix(skin_sh, (70, 86, 120), 0.28)
    wide = abs(math.cos(yaw)) * rx + abs(math.sin(yaw)) * rx * 0.70
    jaw = spec["jaw"]
    shift = math.sin(yaw) * rx * 0.12
    # One skull: crown, cheeks and chin are the same ellipse, so the jaw cannot float off as a beard.
    _ell(draw, (cx + shift - wide, cy - ry * 0.98, cx + shift + wide * jaw, cy + ry * 0.92), skin)
    _ell(draw, (cx + shift - wide * 0.15, cy + ry * 0.35, cx + shift + wide * 0.55, cy + ry * 0.92), _mix(skin, skin_sh, 0.35))
    hair = spec["hair"]
    for sign in (-1, 1):
        hx, hy, hz = _project(cx, cy, yaw, sign * rx * 0.78, -ry * 0.55, rx * 0.02)
        if hz > -6:
            _ell(draw, (hx - 6, hy - 10, hx + 5, hy + 8), hair)
    _ell(draw, (cx - wide * 0.42, cy - ry * 1.05, cx + wide * 0.15, cy - ry * 0.45), hair)
    if spec["helmet"] == "ming":
        _ell(draw, (cx - 8, cy - ry * 1.55, cx + 8, cy - ry * 1.15), (196, 48, 44))
        draw.polygon(
            [(cx, cy - ry * 1.48), (cx - wide * 0.55, cy - ry * 0.35), (cx + wide * 0.55, cy - ry * 0.35)],
            fill=_rgb((176, 188, 198)),
        )
        _ell(draw, (cx - wide * 0.22, cy - ry * 1.42, cx + wide * 0.18, cy - ry * 0.85), (214, 222, 230))
        _ell(draw, (cx - wide * 1.12, cy - ry * 0.48, cx + wide * 1.12, cy - ry * 0.28), (118, 132, 146))
    elif spec["helmet"] == "qing":
        _ell(draw, (cx - 6, cy - ry * 1.48, cx + 6, cy - ry * 1.12), (214, 176, 72))
        draw.polygon(
            [(cx, cy - ry * 1.32), (cx - wide * 0.62, cy - ry * 0.38), (cx + wide * 0.62, cy - ry * 0.38)],
            fill=_rgb((96, 104, 112)),
        )
        _ell(draw, (cx - wide * 1.05, cy - ry * 0.5, cx + wide * 1.05, cy - ry * 0.30), (140, 36, 36))
    elif spec["cap"]:
        cap_w = wide * 0.74
        _ell(draw, (cx - cap_w, cy - ry * 1.22, cx + cap_w, cy - ry * 0.02), spec["cloth"][0])
        _ell(draw, (cx - cap_w * 0.72, cy - ry * 1.16, cx - cap_w * 0.05, cy - ry * 0.48), spec["cloth"][1])
        bx, by, bz = _project(cx, cy, yaw, 0, -ry * 0.08, rx * 0.95)
        if bz > -4:
            _ell(draw, (bx - 18, by - 4, bx + 16, by + 6), spec["cloth"][2])
        # Goggles sit on the brow, clear of the nose.
        for sign in (-1, 1):
            gx, gy, gz = _project(cx, cy, yaw, sign * spec["eye"] * 0.95, -ry * 0.38, rx * 0.42)
            if gz > -2:
                _ell(draw, (gx - 8, gy - 5, gx + 8, gy + 5), (48, 36, 28))
                _ell(draw, (gx - 5, gy - 3, gx + 5, gy + 3), (196, 140, 64))
    # Features after the brim so the face stays in front of the helmet.
    for sign, name in ((-1, "right"), (1, "left")):
        ex, ey, ez = _project(cx, cy, yaw, sign * spec["eye"], -6, 8)
        if ez < -1:
            continue
        _ell(draw, (ex - 5, ey - 3, ex + 5, ey + 3), (244, 236, 228))
        _ell(draw, (ex - 2.2, ey - 2.2, ex + 2.4, ey + 2.4), (42, 30, 26))
        _ell(draw, (ex - 3.5, ey - 5.5, ex + 3.5, ey - 3), _mix(skin, hair, 0.65))
    nx, ny, nz = _project(cx, cy, yaw, 0, 2, rx * 1.08)
    nbase = _project(cx, cy, yaw, 0, 10, rx * 0.42)
    if nz > -4:
        draw.polygon([(nx, ny - 2), (nx + 5, ny + 4), (nbase[0], nbase[1]), (nx - 4, ny + 3)], fill=_rgb(skin_hi))
        _ell(draw, (nbase[0] - 3, nbase[1] - 1, nbase[0] + 3, nbase[1] + 3), skin_sh)
    mx, my, mz = _project(cx, cy, yaw, 0, ry * 0.42, rx * 0.36)
    if mz > -3:
        mL = _project(cx, cy, yaw, -6, ry * 0.42, rx * 0.3)
        mR = _project(cx, cy, yaw, 6, ry * 0.42, rx * 0.3)
        _ln(draw, mL[:2], mR[:2], 2, (148, 72, 68))
    if spec["scar"]:
        sx, sy, sz = _project(cx, cy, yaw, rx * 0.42, 8, 7)
        if sz > 0:
            _ln(draw, (sx, sy - 5), (sx + 2, sy + 5), 2, (168, 92, 86))
    if spec["beard"]:
        bx, by, bz = _project(cx, cy, yaw, 0, 22, 8)
        if bz > -2:
            _ell(draw, (bx - 10, by - 3, bx + 10, by + 6), hair)
    # Lit cheek toward the lamp, darker cheek on the far side.
    hx = -light_from[0] * wide * 0.42
    hy = -light_from[1] * ry * 0.15
    _ell(draw, (cx + hx - wide * 0.22, cy + hy - ry * 0.2, cx + hx + wide * 0.08, cy + hy + ry * 0.15), _mix(skin_hi, (255, 214, 170) if warm else (255, 244, 230), 0.45))
    _ell(draw, (cx - hx - wide * 0.05, cy + ry * 0.05, cx - hx + wide * 0.28, cy + ry * 0.55), skin_sh)
    return (cx, cy)


def _limb(draw, a, b, width, color, light_from):
    _ln(draw, a, b, width, color[1] if isinstance(color, tuple) and isinstance(color[0], tuple) else color)
    ox, oy = -light_from[0] * 3, -light_from[1] * 2
    hi = color[0] if isinstance(color, tuple) and isinstance(color[0], tuple) else _mix(color, (255, 255, 255), 0.28)
    mid = color[1] if isinstance(color, tuple) and isinstance(color[0], tuple) else color
    _ln(draw, (a[0] + ox, a[1] + oy), (b[0] + ox, b[1] + oy), max(2, width * 0.28), hi if isinstance(color[0], tuple) else hi)
    return mid


def _screen(hip, yaw, forward, up, lateral=0.0):
    return (
        hip[0] + forward * math.sin(yaw) + lateral * math.cos(yaw),
        hip[1] - up,
    )


def _arm_local(ang, elbow, upper=72, fore=64):
    el = (math.sin(ang) * upper, -math.cos(ang) * upper)
    hand = (el[0] + math.sin(ang + elbow) * fore, el[1] - math.cos(ang + elbow) * fore)
    return el, hand


def _shift(p, dx, dy, dist):
    return (p[0] + dx * dist, p[1] + dy * dist)


def _round_line(draw, a, b, width, fill):
    _ln(draw, a, b, width, fill)
    r = max(1.0, width * 0.5)
    _ell(draw, (a[0] - r, a[1] - r, a[0] + r, a[1] + r), fill)
    _ell(draw, (b[0] - r, b[1] - r, b[0] + r, b[1] + r), fill)


def _bracer_and_saber(draw, elbow, wrist):
    """Same right hand as the raised parry: closed grip, not an open palm or a row of blobs."""
    span = math.hypot(wrist[0] - elbow[0], wrist[1] - elbow[1]) or 1.0
    ux, uy = _unit(wrist[0] - elbow[0], wrist[1] - elbow[1])
    sleeve = _shift(elbow, ux, uy, span * 0.06)
    skin_hi, skin_mid, skin_sh = (236, 196, 164), (214, 156, 118), (148, 96, 66)
    # Hilt is long enough that four knuckles stay separate even on the full-body arm.
    hilt_len = max(62.0, span * 0.46)
    bdx, bdy = _rot(ux, uy, -0.95)
    px, py = -bdy, bdx
    hilt_a = wrist
    guard = _shift(wrist, bdx, bdy, hilt_len)
    heel = _shift(wrist, bdx, bdy, hilt_len * 0.02)
    # Bracer stops on the wrist skin so the cuff and the palm heel touch.
    cuff = _shift(heel, -ux, -uy, max(8.0, span * 0.04))
    plate_w = max(18.0, hilt_len * 0.20)
    _round_line(draw, sleeve, cuff, plate_w, (168, 178, 188))
    _round_line(draw, _shift(sleeve, -uy, ux, plate_w * 0.18), _shift(cuff, -uy, ux, plate_w * 0.12), max(4.0, plate_w * 0.28), (224, 230, 236))
    for band in (0.70, 0.88):
        x = elbow[0] + (cuff[0] - elbow[0]) * band
        y = elbow[1] + (cuff[1] - elbow[1]) * band
        _round_line(draw, (x - px * plate_w * 0.55, y - py * plate_w * 0.55), (x + px * plate_w * 0.55, y + py * plate_w * 0.55), max(6.0, plate_w * 0.28), (156, 36, 42))
    for band in (0.46, 0.60, 0.74):
        x = elbow[0] + (cuff[0] - elbow[0]) * band + px * plate_w * 0.12
        y = elbow[1] + (cuff[1] - elbow[1]) * band + py * plate_w * 0.12
        r = max(5.5, plate_w * 0.16)
        _ell(draw, (x - r, y - r, x + r, y + r), (176, 132, 52))
        _ell(draw, (x - r * 0.38, y - r * 0.48, x + r * 0.12, y), (236, 206, 130))

    def at(along, side):
        return _shift(_shift(hilt_a, bdx, bdy, along), px, py, side)

    # Palm heel overlaps the cuff. Rounded, wider than the sleeve.
    _round_line(draw, at(-hilt_len * 0.06, -hilt_len * 0.02), at(hilt_len * 0.10, hilt_len * 0.04), hilt_len * 0.30, skin_mid)
    _round_line(draw, at(-hilt_len * 0.02, hilt_len * 0.02), at(hilt_len * 0.06, hilt_len * 0.08), hilt_len * 0.12, skin_hi)
    # Shared palm so the four fingers grow out of one hand.
    bases = [at(hilt_len * (0.16 + i * 0.16), hilt_len * 0.02) for i in range(4)]
    draw.polygon([at(0.02 * hilt_len, -0.02 * hilt_len), *bases, at(0.78 * hilt_len, 0.02 * hilt_len), at(0.08 * hilt_len, 0.10 * hilt_len)], fill=_rgb(skin_mid))
    # Each finger is two segments: knuckle, then a bend that disappears behind the wrap.
    finger_specs = (
        (0.16, 0.175, 0.22),
        (0.32, 0.165, 0.24),
        (0.48, 0.155, 0.22),
        (0.64, 0.140, 0.18),
    )
    knuckles = []
    for along_k, thick_k, curl_k in finger_specs:
        thick = hilt_len * thick_k
        knuckle = at(hilt_len * along_k, hilt_len * 0.24)
        mid = at(hilt_len * (along_k + 0.015), hilt_len * 0.08)
        tip_f = at(hilt_len * along_k, -hilt_len * 0.02)
        _round_line(draw, knuckle, mid, thick, skin_hi)
        _round_line(draw, mid, tip_f, thick * 0.78, skin_mid)
        _round_line(draw, _shift(mid, -bdx, -bdy, thick * 0.15), _shift(mid, bdx, bdy, thick * 0.1), max(2.0, thick * 0.16), skin_sh)
        knuckles.append(knuckle)
    # Wrap covers the fingertips. Cord lines keep it a handle, not a finger.
    wrap_a = at(hilt_len * 0.08, 0)
    wrap_b = at(hilt_len * 0.90, 0)
    _round_line(draw, wrap_a, wrap_b, max(10.0, hilt_len * 0.09), (78, 52, 36))
    for cord in (0.22, 0.40, 0.58, 0.76):
        c = at(hilt_len * cord, 0)
        _round_line(draw, _shift(c, -px, -py, hilt_len * 0.045), _shift(c, px, py, hilt_len * 0.045), max(2.0, hilt_len * 0.018), (132, 96, 64))
    for i, knuckle in enumerate(knuckles):
        prev = knuckles[i - 1] if i else None
        if prev:
            _round_line(draw, prev, knuckle, max(3.0, hilt_len * 0.028), (96, 58, 42))
        radius = hilt_len * finger_specs[i][1] * 0.42
        _ell(draw, (knuckle[0] - radius, knuckle[1] - radius, knuckle[0] + radius, knuckle[1] + radius), skin_hi)
        _round_line(draw, _shift(knuckle, -px, -py, radius * 0.2), _shift(knuckle, px, py, radius * 0.15), max(2.0, radius * 0.22), skin_sh)
    # Thumb: two joints, tip pressed back onto the wrap. Web sits between thumb base and index knuckle.
    thumb_base = at(hilt_len * 0.04, -hilt_len * 0.02)
    thumb_joint = at(hilt_len * 0.14, -hilt_len * 0.20)
    thumb_tip = at(hilt_len * 0.36, -hilt_len * 0.03)
    draw.polygon([thumb_base, thumb_joint, knuckles[0], at(hilt_len * 0.08, hilt_len * 0.04)], fill=_rgb(skin_mid))
    _round_line(draw, thumb_base, thumb_joint, hilt_len * 0.12, skin_hi)
    _round_line(draw, thumb_joint, thumb_tip, hilt_len * 0.09, skin_mid)
    _round_line(draw, _shift(thumb_joint, -bdx, -bdy, hilt_len * 0.02), _shift(thumb_joint, bdx, bdy, hilt_len * 0.015), max(2.0, hilt_len * 0.02), skin_sh)
    _ell(draw, (thumb_tip[0] - hilt_len * 0.035, thumb_tip[1] - hilt_len * 0.028, thumb_tip[0] + hilt_len * 0.02, thumb_tip[1] + hilt_len * 0.02), (236, 210, 186))
    _round_line(draw, _shift(thumb_base, bdx, bdy, hilt_len * 0.03), _shift(knuckles[0], -px, -py, hilt_len * 0.06), max(2.5, hilt_len * 0.022), (110, 64, 48))
    gr = max(16.0, hilt_len * 0.20)
    _ell(draw, (guard[0] - gr, guard[1] - gr, guard[0] + gr, guard[1] + gr), (196, 154, 64))
    _ell(draw, (guard[0] - gr * 0.35, guard[1] - gr * 0.45, guard[0] + gr * 0.12, guard[1] - gr * 0.05), (236, 210, 140))
    tip = _shift(guard, bdx, bdy, max(90.0, span * 1.15))
    _ln(draw, guard, tip, max(7.0, hilt_len * 0.055), (210, 216, 222))
    _ln(draw, _shift(guard, px, py, 2), _shift(tip, px, py, 2), max(2.0, hilt_len * 0.02), (248, 250, 252))
    _ln(draw, guard, _shift(guard, -bdx + px * 0.15, -bdy + py * 0.15, hilt_len * 0.22), max(2.0, hilt_len * 0.02), (176, 40, 44))
    return tip


def _open_hand(draw, elbow, wrist, skin):
    span = math.hypot(wrist[0] - elbow[0], wrist[1] - elbow[1]) or 1.0
    ux, uy = _unit(wrist[0] - elbow[0], wrist[1] - elbow[1])
    px, py = -uy, ux
    _ell(draw, (wrist[0] - span * 0.07, wrist[1] - span * 0.06, wrist[0] + span * 0.07, wrist[1] + span * 0.06), skin[1])
    for i in range(3):
        x = wrist[0] + ux * span * (0.06 + i * 0.045) + px * span * 0.02
        y = wrist[1] + uy * span * (0.06 + i * 0.045) + py * span * 0.02
        _ell(draw, (x - span * 0.03, y - span * 0.025, x + span * 0.035, y + span * 0.03), skin[0])
    _ell(draw, (wrist[0] + px * span * 0.08 - span * 0.03, wrist[1] + py * span * 0.08 - span * 0.025, wrist[0] + px * span * 0.08 + span * 0.04, wrist[1] + py * span * 0.08 + span * 0.03), skin[0])


def _gun(draw, rear, fore):
    """Matchlock: wood stock drops off the sleeve line, steel barrel ends in a muzzle ring."""
    span = math.hypot(fore[0] - rear[0], fore[1] - rear[1]) or 1.0
    ux, uy = _unit(fore[0] - rear[0], fore[1] - rear[1])
    px, py = -uy, ux
    # Butt sits behind the rear hand and below the forearm, so it is not a continuation of the sleeve.
    butt = (rear[0] - ux * max(36.0, span * 0.55) + px * max(16.0, span * 0.22),
            rear[1] - uy * max(36.0, span * 0.55) + py * max(16.0, span * 0.22))
    _ln(draw, butt, rear, max(16.0, span * 0.18), (122, 84, 48))
    _ell(draw, (butt[0] - 11, butt[1] - 9, butt[0] + 11, butt[1] + 9), (72, 56, 40))
    _ell(draw, (butt[0] - 6, butt[1] - 5, butt[0] + 5, butt[1] + 4), (168, 168, 160))
    barrel_0 = (rear[0] + px * 7, rear[1] + py * 7)
    muzzle = (fore[0] + ux * max(78.0, span * 1.15) + px * 7, fore[1] + uy * max(78.0, span * 1.15) + py * 7)
    _ln(draw, barrel_0, muzzle, max(8.0, span * 0.07), (186, 194, 202))
    _ln(draw, (barrel_0[0] - py * 2, barrel_0[1] + px * 2), (muzzle[0] - py * 2, muzzle[1] + px * 2), 3, (96, 104, 112))
    _ell(draw, (muzzle[0] - 8, muzzle[1] - 8, muzzle[0] + 8, muzzle[1] + 8), (220, 224, 228))
    _ell(draw, (muzzle[0] - 4, muzzle[1] - 4, muzzle[0] + 4, muzzle[1] + 4), (70, 76, 84))
    lock = (rear[0] + ux * 8 + px * 14, rear[1] + uy * 8 + py * 14)
    _ell(draw, (lock[0] - 7, lock[1] - 6, lock[0] + 8, lock[1] + 6), (150, 110, 62))
    return muzzle


def draw_person(draw, kind, pose, light_from, warm=False):
    """pose keys: yaw, head_yaw, hip (x,y), feet/arms in local (forward, lateral, up) or arm angles."""
    spec = _KIND[kind]
    yaw = pose["yaw"]
    hip = pose["hip"]
    ground = pose.get("ground_y", hip[1] + 156)
    cloth = spec["cloth"]
    # Feet and contact shadows on the shared ground line.
    def foot_pt(item):
        forward, lateral, lift = item
        x, y = _screen(hip, yaw, forward, lift - 156, lateral)
        return x, ground - lift if False else y

    # lift is stored as the up offset from the planted sole; recompute y from the ground.
    feet = {}
    for name in ("foot_l", "foot_r"):
        forward, lateral, lift = pose[name]
        sx = hip[0] + forward * math.sin(yaw) + lateral * math.cos(yaw)
        sy = ground - lift
        feet[name] = (sx, sy, forward, lateral, lift)
        if lift < 3:
            _ell(draw, (sx - 22, ground - 4, sx + 26, ground + 9), (0, 0, 0, 90))
    right_near = math.sin(yaw) >= 0
    order = ("foot_l", "foot_r") if right_near else ("foot_r", "foot_l")
    # Far leg first.
    for name in order:
        sx, sy, forward, lateral, lift = feet[name]
        knee = _screen(hip, yaw, forward * 0.46 + 16, -78 + lift * 0.35, lateral)
        hip_pt = _screen(hip, yaw, 0, 0, lateral * 0.85)
        near_leg = name == order[-1]
        _ln(draw, hip_pt, knee, 26 if near_leg else 20, spec["pants"][1 if near_leg else 2])
        _ln(draw, knee, (sx, sy - 10), 20 if near_leg else 16, spec["pants"][1])
        _ell(draw, (knee[0] - 9, knee[1] - 8, knee[0] + 9, knee[1] + 8), spec["pants"][0])
        _ell(draw, (sx - 14, sy - 18, sx + 18, sy + 2), spec["boot"][0])
        _ell(draw, (sx - 12, sy - 6, sx + 20, sy + 4), spec["boot"][1])
    # Pack behind the torso with a gap, then a strap that does not fill the gap.
    side_on = abs(math.sin(yaw)) > 0.45
    if spec["pack"] and kind == "survivor" and side_on:
        pack = _screen(hip, yaw, -48, 62, 0)
        _ell(draw, (pack[0] - 18, pack[1] - 24, pack[0] + 14, pack[1] + 28), spec["pack"][0])
        _ell(draw, (pack[0] - 10, pack[1] - 16, pack[0] + 4, pack[1] - 2), spec["pack"][1])
    lean = pose.get("lean", 0.0)
    shoulder = _screen(hip, yaw, 10 * lean, 98, 0)
    chest = _screen(hip, yaw, 8 * lean, 58, 0)
    half = 40 * abs(math.cos(yaw)) + 24 * abs(math.sin(yaw))
    _ell(draw, (chest[0] - half, min(chest[1], shoulder[1]) - 10, chest[0] + half, max(chest[1], hip[1]) + 8), cloth[1])
    if kind == "ming":
        for i in range(5):
            y = shoulder[1] + 8 + i * 12
            _ln(draw, (chest[0] - half * 0.7, y), (chest[0] + half * 0.7, y), 2, (90, 102, 114))
        draw.polygon([
            (hip[0] - half * 0.7, hip[1] - 6),
            (hip[0] + half * 0.85, hip[1] - 6),
            (hip[0] + half * 1.05, hip[1] + 42),
            (hip[0] - half * 0.85, hip[1] + 42),
        ], fill=_rgb(spec["skirt"]))
    elif kind == "qing":
        for i in range(4):
            for j in range(3):
                _ell(draw, (chest[0] - half * 0.5 + j * 12, shoulder[1] + 6 + i * 14, chest[0] - half * 0.5 + j * 12 + 5, shoulder[1] + 11 + i * 14), spec["strap"])
        _ell(draw, (chest[0] - half * 0.3, shoulder[1] - 6, chest[0] + half * 0.5, shoulder[1] + 8), (214, 176, 72))
    if spec["pack"] and kind == "survivor" and side_on:
        pack = _screen(hip, yaw, -46, 86, 0)
        shoulder_back = _screen(hip, yaw, -6, 100, 8)
        _ln(draw, shoulder_back, pack, 5, spec["strap"])
    head_c = _screen(hip, yaw, 6 * lean, 148, 0)
    profile_face = kind == "survivor" and abs(math.sin(pose.get("head_yaw", yaw))) >= 0.75
    if not profile_face:
        _ell(draw, (head_c[0] - 7, shoulder[1] - 6, head_c[0] + 7, head_c[1] + spec["ry"] * 0.2), spec["skin"][1])
    head = _draw_portrait_head(draw, head_c[0], head_c[1], pose.get("head_yaw", yaw), kind, light_from, warm=warm)
    # Arms. Near arm (weapon side) is drawn last.
    anchors = {"head": head, "tip": None}
    arm_order = (("arm_l", 22), ("arm_r", -22)) if right_near else (("arm_r", -22), ("arm_l", 22))
    wrists = {}
    elbows = {}
    for name, lateral in arm_order:
        ang, elbow_bend = pose[name]
        el_l, hd_l = _arm_local(ang, elbow_bend)
        sh = _screen(hip, yaw, 8 * lean, 96, lateral)
        elbow = _screen(hip, yaw, el_l[0] + 8 * lean, 96 + el_l[1], lateral)
        wrist = _screen(hip, yaw, hd_l[0] + 8 * lean, 96 + hd_l[1], lateral)
        _ell(draw, (sh[0] - 12, sh[1] - 10, sh[0] + 12, sh[1] + 10), cloth[0])
        _ln(draw, sh, elbow, 18, cloth[1])
        wrists[name] = wrist
        elbows[name] = elbow
        if kind == "ming" and name == "arm_r":
            pass
        else:
            _ln(draw, elbow, wrist, 15, cloth[2] if kind == "qing" else cloth[1])
            if not (kind == "qing" and pose.get("gun")):
                _open_hand(draw, elbow, wrist, spec["skin"])
    if kind == "ming":
        anchors["tip"] = _bracer_and_saber(draw, elbows["arm_r"], wrists["arm_r"])
    if kind == "qing" and pose.get("gun"):
        _open_hand(draw, elbows["arm_l"], wrists["arm_l"], spec["skin"])
        _open_hand(draw, elbows["arm_r"], wrists["arm_r"], spec["skin"])
        anchors["tip"] = _gun(draw, wrists["arm_r"], wrists["arm_l"])
    anchors["wrist_r"] = wrists.get("arm_r")
    anchors["elbow_r"] = elbows.get("arm_r")
    return anchors


def _redraw_ming_weapon(draw, anchors):
    if anchors.get("elbow_r") and anchors.get("wrist_r"):
        return _bracer_and_saber(draw, anchors["elbow_r"], anchors["wrist_r"])
    return anchors.get("tip")


def _studio(w=1280, h=720, ground=640):
    im = Image.new("RGBA", (w, h), (196, 198, 194, 255))
    draw = ImageDraw.Draw(im)
    draw.rectangle((0, ground - 8, w, h), fill=(158, 156, 150, 255))
    draw.line([(0, ground), (w, ground)], fill=(110, 106, 100, 255), width=2)
    return im, draw


def _pose_stand(kind, yaw, head_yaw=None, hip=(420, 490), ground=640):
    return {
        "yaw": yaw,
        "head_yaw": yaw if head_yaw is None else head_yaw,
        "hip": hip,
        "ground_y": ground,
        "lean": 0.04,
        "foot_l": (18, 14, 0),
        "foot_r": (-10, -14, 0),
        "arm_l": (0.35, 0.45),
        "arm_r": (0.85, 0.55) if kind == "ming" else (0.25, 0.4),
        "gun": False,
    }


def _bust_sheet(kind, light):
    im, draw = _studio()
    slots = ((200, 0.0, 0.0), (640, math.radians(32), math.radians(32)), (1040, math.radians(90), math.radians(90)))
    for x, yaw, head in slots:
        draw_person(draw, kind, _pose_stand(kind, yaw, head, hip=(x, 500)), light)
    return im


def _pose_sheet(kind, light):
    im, draw = _studio()
    specs = []
    stand = _pose_stand(kind, math.radians(78), math.radians(78), hip=(160, 500))
    reach = _pose_stand(kind, math.radians(78), math.radians(70), hip=(380, 500))
    reach["arm_r"] = (1.7, -0.2)
    reach["lean"] = 0.18
    left_support = _pose_stand(kind, math.radians(90), hip=(600, 500))
    left_support["foot_l"] = (46, 10, 0)
    left_support["foot_r"] = (-20, -10, 22)
    left_support["arm_l"] = (0.7, 0.3)
    left_support["arm_r"] = (0.05, 0.45)
    right_support = _pose_stand(kind, math.radians(90), hip=(820, 500))
    right_support["foot_r"] = (46, -10, 0)
    right_support["foot_l"] = (-18, 10, 20)
    right_support["arm_r"] = (0.7, 0.3)
    right_support["arm_l"] = (0.05, 0.45)
    crouch = _pose_stand(kind, math.radians(78), hip=(180, 560), ground=640)
    crouch["hip"] = (180, 560)
    crouch["lean"] = 0.35
    crouch["foot_l"] = (34, 16, 0)
    crouch["foot_r"] = (-24, -12, 0)
    crouch["arm_r"] = (1.2, 0.8)
    sit = _pose_stand(kind, math.radians(78), hip=(460, 590), ground=640)
    sit["foot_l"] = (70, 12, 0)
    sit["foot_r"] = (24, -12, 0)
    sit["arm_l"] = (0.4, 0.7)
    sit["arm_r"] = (0.5, 0.7)
    turn = _pose_stand(kind, math.radians(70), math.radians(28), hip=(760, 500))
    front = _pose_stand(kind, 0.0, 0.0, hip=(1040, 500))
    for pose in (stand, reach, left_support, right_support, crouch, sit, turn, front):
        draw_person(draw, kind, pose, light)
    return im


def _walk_poses():
    ground = 640
    step = 132
    hip0 = 480
    poses = []
    slides = []

    def push(hip_x, foot_l, foot_r, lift_l, lift_r, arm_l, arm_r, yaw, head, drop):
        poses.append({
            "yaw": yaw,
            "head_yaw": head,
            "hip": (hip_x, ground - 148 + drop),
            "ground_y": ground,
            "lean": 0.08,
            "foot_l": (foot_l - hip_x, 10, lift_l),
            "foot_r": (foot_r - hip_x, -10, lift_r),
            "arm_l": arm_l,
            "arm_r": arm_r,
            "gun": False,
            "_foot_l_world": foot_l,
            "_foot_r_world": foot_r,
            "_lift_l": lift_l,
            "_lift_r": lift_r,
        })

    def step_pair(hip_start, support_world, side, swing_from, swing_to):
        for i in range(12):
            u = i / 11
            hip = hip_start + step * (i / 11)
            lift = 0.0 if i in (0, 11) else math.sin(u * math.pi) * 30
            swing_x = swing_from + (swing_to - swing_from) * _sm(u)
            reach = abs(support_world - hip)
            drop = max(0.0, reach - 34) * 0.28
            if side == "l":
                arm_l = (0.15 + 0.55 * math.sin(u * math.pi), 0.35)
                arm_r = (0.55 - 0.4 * math.sin(u * math.pi), 0.4)
                push(hip, support_world, swing_x, 0, lift, arm_l, arm_r, math.radians(90), math.radians(90), drop)
            else:
                arm_r = (0.15 + 0.55 * math.sin(u * math.pi), 0.35)
                arm_l = (0.55 - 0.4 * math.sin(u * math.pi), 0.4)
                push(hip, swing_x, support_world, lift, 0, arm_l, arm_r, math.radians(90), math.radians(90), drop)

    step_pair(hip0, hip0 + 64, "l", hip0 - 52, hip0 + 64 + step)
    hip1 = hip0 + step
    right_plant = hip0 + 64 + step
    step_pair(hip1, right_plant, "r", hip0 + 64, right_plant + step)
    end = poses[-1]
    for i in range(8):
        t = _sm(i / 7)
        pose = dict(end)
        pose["head_yaw"] = math.radians(90)
        pose["yaw"] = math.radians(90)
        pose["arm_l"] = (0.28, 0.4)
        pose["arm_r"] = (0.32, 0.42)
        pose["lean"] = 0.04 * (1 - t)
        pose["hip"] = (end["hip"][0], end["ground_y"] - 148 + (end["hip"][1] - (end["ground_y"] - 148)) * (1 - t))
        poses.append(pose)
    settled = poses[-1]
    for i in range(16):
        t = _sm(i / 15)
        pose = dict(settled)
        pose["yaw"] = math.radians(90 + (72 - 90) * t)
        pose["head_yaw"] = math.radians(90 + (28 - 90) * t)
        pose["foot_l"] = settled["foot_l"]
        pose["foot_r"] = settled["foot_r"]
        pose["_foot_l_world"] = settled["_foot_l_world"]
        pose["_foot_r_world"] = settled["_foot_r_world"]
        poses.append(pose)
    # Support-foot lock: left foot through the first step, right foot through the second.
    lefts = [p["_foot_l_world"] for p in poses[:12]]
    rights = [p["_foot_r_world"] for p in poses[12:24]]
    slides.append(("step1_left_support_dx", max(lefts) - min(lefts)))
    slides.append(("step2_right_support_dx", max(rights) - min(rights)))
    return poses, slides


def _render_walk(light):
    poses, slides = _walk_poses()
    folder = REALISM / "characters" / "walk_turn"
    folder.mkdir(parents=True, exist_ok=True)
    frames = []
    for index, pose in enumerate(poses):
        im, draw = _studio()
        cam = pose["hip"][0] - 640
        shown = dict(pose)
        shown["hip"] = (pose["hip"][0] - cam, pose["hip"][1])
        shown["foot_l"] = (pose["foot_l"][0], pose["foot_l"][1], pose["foot_l"][2])
        shown["foot_r"] = (pose["foot_r"][0], pose["foot_r"][1], pose["foot_r"][2])
        # Local forwards were hip-relative and do not include camera; hip screen x is shifted,
        # and local forward is unchanged, so the feet stay under the shifted hip.
        draw_person(draw, "survivor", shown, light)
        frames.append(im)
        _save(im, folder / f"f_{index:03d}.png")
    (folder / "foot_lock.txt").write_text("\n".join(f"{name} {dx}" for name, dx in slides) + "\n", encoding="utf-8")
    _encode(frames, folder / "walk_turn.mp4")
    ident = Image.new("RGB", (1280, 360), (190, 190, 186))
    idraw = ImageDraw.Draw(ident)
    cards = []
    for yaw in (0.0, math.radians(28), math.radians(90)):
        card, cdraw = _studio(320, 360, ground=340)
        draw_person(cdraw, "survivor", _pose_stand("survivor", yaw, yaw, hip=(160, 250), ground=340), light)
        cards.append(card)
    turned, tdraw = _studio(320, 360, ground=340)
    draw_person(tdraw, "survivor", _pose_stand("survivor", math.radians(72), math.radians(28), hip=(170, 250), ground=340), light)
    cards.append(turned)
    for i, card in enumerate(cards):
        ident.paste(card.convert("RGB"), (i * 320, 0))
    ident.save(folder / "head_identity.png")
    return slides


def _night_wall(frame, rain=True):
    im = Image.new("RGBA", (1280, 720), (18, 28, 48, 255))
    draw = ImageDraw.Draw(im)
    draw.rectangle((0, 0, 1280, 200), fill=(14, 24, 46, 255))
    draw.rectangle((0, 168, 1280, 520), fill=(92, 58, 46, 255))
    for x in range(0, 1280, 46):
        draw.rectangle((x, 150, x + 28, 188), fill=(74, 48, 40, 255))
    draw.polygon([(80, 210), (640, 120), (1200, 210), (1120, 236), (160, 236)], fill=(48, 32, 30, 255))
    # Lanterns. Warm pools fall straight down the wall and the wet stone, same x.
    lanterns = (240, 520, 800, 1080)
    for lx in lanterns:
        draw.polygon([(lx - 10, 168), (lx, 150), (lx + 10, 168)], fill=(140, 36, 36, 255))
        _ell(draw, (lx - 16, 170, lx + 16, 202), (255, 196, 110))
        _ell(draw, (lx - 7, 178, lx + 7, 194), (255, 236, 190))
        draw.rectangle((lx - 18, 210, lx + 10, 250), fill=(166, 104, 64, 255))
        draw.rectangle((lx - 10, 250, lx + 6, 300), fill=(140, 86, 54, 255))
    draw.rectangle((0, 520, 1280, 720), fill=(18, 26, 36, 255))
    draw.rectangle((0, 520, 1280, 548), fill=(70, 64, 60, 255))
    for lx in lanterns:
        draw.rectangle((lx - 10, 560, lx + 8, 640), fill=(120, 92, 58, 255))
        draw.rectangle((lx - 6, 640, lx + 5, 700), fill=(86, 70, 52, 255))
    if rain:
        for i in range(70):
            x = (i * 91 + frame * 17) % 1280
            y = (i * 47 + frame * 23) % 680
            draw.line([(x, y), (x - 5, y + 12)], fill=(190, 206, 220, 150), width=1)
    return im, draw, lanterns


def _combat_pose(frame):
    """Qing strikes down-left; Ming's right hand rises onto the parry. Wrist uses frame 28."""
    src = frame
    if 44 <= frame <= 59:
        src = 28
    elif frame >= 60:
        src = 38 + (frame - 60) * (43 - 38) / 11
    ming_hip = 430
    qing_hip = 860
    ground = 650
    if src < 12:
        t, phase = 0.0, "ready"
    elif src < 23:
        t, phase = _sm((src - 12) / 11), "wind"
    elif src < 31:
        t, phase = _sm((src - 23) / 8), "strike"
    else:
        t, phase = _sm((src - 31) / 12), "recover"
    if phase == "ready":
        m_ang, m_elb, q_ang, q_elb = 0.7, 0.55, 1.45, -0.15
        m_fwd, q_back, q_head = 0.0, 0.0, QING_YAW
    elif phase == "wind":
        m_ang = 0.7 + (2.55 - 0.7) * t
        m_elb = 0.55 + (0.2 - 0.55) * t
        q_ang = 1.45 + (2.7 - 1.45) * t
        q_elb = -0.15
        m_fwd, q_back, q_head = 8 * t, 0.0, QING_YAW
    elif phase == "strike":
        m_ang = 2.55 + (2.25 - 2.55) * t
        m_elb = 0.2 + (-0.5 - 0.2) * t
        q_ang = 2.7 + (1.15 - 2.7) * t
        q_elb = -0.15 + (-0.35 + 0.15) * t
        m_fwd, q_back, q_head = 8 + 18 * t, 6 * t, QING_YAW
    else:
        m_ang = 2.25 + (1.9 - 2.25) * t
        m_elb = -0.5 + (-0.15 + 0.5) * t
        q_elb = -0.35
        m_fwd, q_back = 26, 6 + 70 * t
        q_head = QING_YAW + math.radians(40) * t
        q_ang = 1.15 + (0.15 - 1.15) * t
    ming = {
        "yaw": MING_YAW, "head_yaw": MING_YAW, "hip": (ming_hip + m_fwd, ground - 150),
        "ground_y": ground, "lean": 0.12 if phase in ("strike", "recover") else 0.04,
        "foot_l": (-16, 12, 0), "foot_r": (28 + m_fwd * 0.15, -12, 0),
        "arm_l": (0.3, 0.5), "arm_r": (m_ang, m_elb), "gun": False,
    }
    qing = {
        "yaw": QING_YAW, "head_yaw": q_head, "hip": (qing_hip + q_back, ground - 156),
        "ground_y": ground, "lean": -0.48 if phase == "recover" else 0.02,
        "foot_l": (20, 14, 0), "foot_r": (-30 - q_back * 0.05, -14, 0),
        "arm_l": (q_ang, q_elb), "arm_r": (q_ang - 0.45, 0.35), "gun": True,
    }
    return ming, qing, phase


def _paint_combat_frame(frame, sparks):
    im, draw, _lanterns = _night_wall(frame, rain=True)
    light = (-0.45, -0.85)
    ming, qing, phase = _combat_pose(frame)
    mode = "wrist" if 44 <= frame <= 59 else "body"
    if mode == "body":
        draw_person(draw, "qing", qing, light, warm=True)
        anchors = draw_person(draw, "ming", ming, light, warm=True)
        if sparks and phase == "strike":
            tip = anchors.get("tip") or (640, 360)
            for i in range(5):
                ang = i * math.tau / 5 + frame
                _ln(draw, tip, (tip[0] + math.cos(ang) * 14, tip[1] + math.sin(ang) * 14), 2, (255, 214, 140))
            _ell(draw, (tip[0] - 3, tip[1] - 3, tip[0] + 3, tip[1] + 3), (255, 236, 200))
    else:
        # Same right-arm solver as frame 28, scaled so the bracer fills the insert.
        pose28 = _combat_pose(28)[0]
        ghost = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
        gdraw = ImageDraw.Draw(ghost)
        anchors = draw_person(gdraw, "ming", pose28, light, warm=True)
        elbow, wrist = anchors["elbow_r"], anchors["wrist_r"]
        span = math.hypot(wrist[0] - elbow[0], wrist[1] - elbow[1]) or 1.0
        scale = 640 / span
        ox = 520 - wrist[0] * scale
        oy = 430 - wrist[1] * scale
        big_e = (ox + elbow[0] * scale, oy + elbow[1] * scale)
        big_w = (ox + wrist[0] * scale, oy + wrist[1] * scale)
        # Sleeve entering from the shoulder side, then the shared bracer/hand/saber.
        _ln(draw, (big_e[0] - 80, big_e[1] + 40), big_e, 78, (120, 132, 146))
        _bracer_and_saber(draw, big_e, big_w)
        _ell(draw, (150, 70, 230, 150), (255, 196, 120))
    return im


def _outpost_scene():
    im = Image.new("RGBA", (1280, 720), (186, 196, 210, 255))
    draw = ImageDraw.Draw(im)
    draw.rectangle((0, 360, 1280, 720), fill=(54, 56, 60, 255))
    draw.rectangle((0, 430, 1280, 470), fill=(90, 90, 92, 255))
    # Building and a column whose foot is wider than the shaft.
    draw.rectangle((860, 180, 1240, 470), fill=(150, 112, 74, 255))
    draw.rectangle((900, 230, 1100, 340), fill=(255, 196, 110, 255))
    draw.rectangle((1004, 210, 1058, 560), fill=(120, 96, 74, 255))
    draw.rectangle((980, 200, 1082, 230), fill=(150, 122, 90, 255))
    draw.rectangle((948, 548, 1116, 640), fill=(96, 78, 60, 255))
    draw.rectangle((936, 600, 1128, 648), fill=(70, 56, 44, 255))
    _ell(draw, (948, 628, 1136, 668), (0, 0, 0, 90))
    # SUV: roof takes the sky color, the wall-facing side takes the wall color.
    draw.polygon([(470, 470), (860, 450), (900, 520), (500, 545)], fill=(186, 198, 208, 255))
    draw.polygon([(500, 500), (840, 488), (870, 545), (520, 560)], fill=(176, 132, 82, 255))
    draw.rectangle((520, 470, 860, 545), fill=(48, 104, 58, 255))
    draw.rectangle((560, 430, 820, 480), fill=(168, 186, 198, 255))
    for wx in (600, 760):
        _ell(draw, (wx - 28, 530, wx + 28, 590), (32, 32, 34))
        _ell(draw, (wx - 36, 575, wx + 36, 610), (0, 0, 0, 90))
    light = (0.65, -0.55)
    pose = _pose_stand("survivor", math.radians(50), math.radians(36), hip=(280, 500), ground=630)
    draw_person(draw, "survivor", pose, light)
    return im


def _highway_ref():
    im = Image.new("RGBA", (1280, 720), (0, 0, 0, 255))
    draw = ImageDraw.Draw(im)
    draw.rectangle((0, 0, 1280, 250), fill=(150, 176, 196, 255))
    draw.rectangle((0, 250, 1280, 310), fill=(120, 140, 150, 255))
    # Far ridge: low contrast, no windows.
    draw.polygon([(0, 300), (180, 230), (360, 280), (640, 210), (980, 270), (1280, 240), (1280, 340), (0, 340)], fill=(132, 146, 150, 255))
    # Mid landmark, fewer edges than the foreground rail.
    draw.rectangle((860, 250, 980, 340), fill=(110, 100, 90, 255))
    draw.polygon([(840, 260), (920, 210), (1020, 260)], fill=(90, 82, 74, 255))
    horizon = 340
    for y in range(horizon, 720):
        t = (y - horizon) / (720 - horizon)
        shade = int(70 + 40 * (1 - t))
        draw.line([(0, y), (1280, y)], fill=(shade, shade - 4, shade - 8, 255))
        if y % max(8, int(28 * (1.15 - t))) == 0 and t > 0.15:
            half = int(40 + 520 * t)
            cx = 640 + int((t - 0.2) * 40)
            draw.rectangle((cx - half, y, cx + half, y + 2), fill=(90, 88, 84, 255))
            # Near rail posts get bolts; far ones are only a stroke.
            if t > 0.45:
                for side in (-1, 1):
                    px = cx + side * (half + 16)
                    draw.rectangle((px, y - int(18 * t), px + 6, y + 4), fill=(150, 150, 146, 255))
                    if t > 0.7:
                        draw.rectangle((px + 1, y - int(10 * t), px + 3, y - int(6 * t)), fill=(40, 40, 40, 255))
    pose = _pose_stand("survivor", math.radians(80), hip=(260, 560), ground=680)
    draw_person(draw, "survivor", pose, (-0.4, -0.7))
    return im


def _encode(frames, path: Path) -> None:
    folder = path.parent / f"_{path.stem}_frames"
    if folder.exists():
        for old in folder.glob("*.png"):
            old.unlink()
    folder.mkdir(parents=True, exist_ok=True)
    for i, frame in enumerate(frames):
        frame.convert("RGB").save(folder / f"f_{i:03d}.png")
    subprocess.run(
        [_ffmpeg_bin(), "-y", "-framerate", "24", "-i", str(folder / "f_%03d.png"),
         "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)],
        check=True, capture_output=True,
    )


def _sprite_compare(kind, char_id):
    meta = json.loads((LIBRARY / char_id / "character.json").read_text(encoding="utf-8"))
    row = int(meta["actions"]["idle"]["directions"]["side"]["row"])
    sheet = Image.open(LIBRARY / char_id / "sheet.png").convert("RGBA")
    cell = sheet.crop((0, row * CELL_H, CELL_W, (row + 1) * CELL_H)).resize((CELL_W * 6, CELL_H * 6), Image.Resampling.NEAREST)
    studio, draw = _studio(640, 576, ground=520)
    draw_person(draw, kind, _pose_stand(kind, math.radians(90), hip=(320, 400), ground=520), (-0.5, -0.8))
    canvas = Image.new("RGB", (640 + cell.width + 24, max(576, cell.height)), (20, 20, 22))
    canvas.paste(studio.convert("RGB"), (0, 0))
    canvas.paste(cell.convert("RGB"), (652, 40))
    return canvas


def export_door_reach(path: Path | None = None) -> dict:
    """Side door-reach for the survivor, measured on the 75 px = 1.75 m scale."""
    from vehicle_realism_spec import meters_to_px, px_to_m

    spec = dict(next(item for item in character_specs() if item["char_id"] == "apoc_survivor"))
    spec["metrics"] = _metrics(spec)
    spec["palette"] = SpritePalette(f"{spec['char_id']}_cinematic", spec["palette_groups"])
    frame, count = 2, 5
    _buf, joints = render_body(spec, "door_open", "side", frame, count)
    rgba = _rgba(_buf.idx, spec["palette"])
    opaque_y = np.nonzero(rgba[..., 3] == 255)[0]
    sole_y = int(opaque_y.max()) if len(opaque_y) else FOOT_Y
    hand_y = float(joints["hand_a"][1])
    hand_px = sole_y - hand_y
    target_px = meters_to_px(0.98)
    delta_px = hand_px - target_px
    hand_m = hand_px * 1.75 / 75.0
    delta_m = hand_m - 0.98
    scale = 8
    cell = Image.fromarray(rgba, "RGBA").resize((CELL_W * scale, CELL_H * scale), Image.Resampling.NEAREST)
    canvas = Image.new("RGB", (cell.width + 420, cell.height + 8), (24, 26, 32))
    canvas.paste(cell.convert("RGB"), (4, 4), cell)
    draw = ImageDraw.Draw(canvas)
    sole_screen = 4 + sole_y * scale
    hand_screen = 4 + hand_y * scale
    draw.line([(4, sole_screen), (4 + CELL_W * scale, sole_screen)], fill=(120, 200, 140), width=2)
    draw.line([(4, hand_screen), (4 + CELL_W * scale, hand_screen)], fill=(240, 180, 80), width=2)
    font_path = Path(r"C:\Windows\Fonts\msyh.ttc")
    font = ImageFont.truetype(str(font_path), 22) if font_path.is_file() else ImageFont.load_default()
    note = (
        f"手高 {hand_m:.3f} m（{hand_px:.1f} px）",
        f"门把 0.98 m（{target_px} px）",
        f"差 {delta_m:+.3f} m（{delta_px:+.1f} px）",
        "75 px = 1.75 m，脚底到掌心",
    )
    y = 24
    for line in note:
        draw.text((cell.width + 16, y), line, fill=(236, 228, 210), font=font)
        y += 36
    out = path or (REALISM / "characters" / "door_reach.png")
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out)
    return {
        "path": str(out),
        "sole_y": sole_y,
        "hand_y": round(hand_y, 2),
        "hand_px": round(hand_px, 2),
        "hand_m": round(hand_m, 3),
        "target_px": target_px,
        "delta_px": round(delta_px, 2),
        "delta_m": round(delta_m, 3),
    }


def export_realism_pass() -> dict:
    REALISM.mkdir(parents=True, exist_ok=True)
    light = (-0.55, -0.8)
    chars = REALISM / "characters"
    _save(_bust_sheet("survivor", light), chars / "apoc_survivor_turnaround.png")
    _save(_bust_sheet("ming", light), chars / "ming_soldier_turnaround.png")
    _save(_pose_sheet("survivor", light), chars / "apoc_survivor_poses.png")
    _save(_pose_sheet("ming", light), chars / "ming_soldier_poses.png")
    for label, yaw in (("front", 0.0), ("three_quarter", math.radians(32)), ("side", math.radians(90))):
        im, draw = _studio()
        draw_person(draw, "survivor", _pose_stand("survivor", yaw, yaw, hip=(640, 500)), light)
        _save(im, chars / f"apoc_survivor_{label}.png")
        im, draw = _studio()
        draw_person(draw, "ming", _pose_stand("ming", yaw, yaw, hip=(640, 500)), light)
        _save(im, chars / f"ming_soldier_{label}.png")
    slides = _render_walk(light)
    _save(_sprite_compare("survivor", "apoc_survivor"), chars / "apoc_survivor_sprite_vs_real.png")
    _save(_sprite_compare("ming", "ming_soldier"), chars / "ming_soldier_sprite_vs_real.png")
    scenes = REALISM / "scenes"
    _save(_outpost_scene(), scenes / "apoc_outpost_with_actor.png")
    _save(_highway_ref(), scenes / "highway_offline_ref.png")
    wall, _draw, lanterns = _night_wall(0, rain=True)
    ming, qing, _phase = _combat_pose(0)
    draw_person(_draw, "qing", qing, (-0.45, -0.85), warm=True)
    draw_person(_draw, "ming", ming, (-0.45, -0.85), warm=True)
    _save(wall, scenes / "ming_wall_with_actors.png")
    (scenes / "layer_ids.json").write_text(json.dumps({
        "apoc_highway_outpost": {
            "scene_id": "apoc_highway_outpost",
            "parallax_layers": ["sky_far.png", "vista_far.png", "mid_main.png", "near_ground.png"],
            "fallback": "bg.png",
            "foreground": "fg.png",
            "occluder_id": "rusted_fuel_pump",
            "occluder_file": "occ_fuel_pump.png",
            "point_lights": ["pump_lamp", "guard_lamp"],
            "note": "Runtime highway chase is painted by v2/road_art.gd, not these parallax layers.",
        },
        "ming_city_wall_rain": {
            "scene_id": "ming_city_wall_rain",
            "parallax_layers": ["sky_far.png", "vista_far.png", "mid_main.png", "near_ground.png"],
            "fallback": "bg.png",
            "foreground": "fg.png",
            "occluder_id": "city_gate_pillar",
            "occluder_file": "occ_gate_pillar.png",
            "point_lights": ["gate_lantern", "side_lantern"],
            "master_lantern_x": list(lanterns),
        },
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    combat = REALISM / "combat"
    normal, nofx = [], []
    key_ids = (0, 18, 28, 40, 52, 66)
    for frame in range(72):
        a = _paint_combat_frame(frame, sparks=True)
        b = _paint_combat_frame(frame, sparks=False)
        normal.append(a)
        nofx.append(b)
        if frame in key_ids:
            _save(a, combat / "keys_normal" / f"f_{frame:03d}.png")
            _save(b, combat / "keys_nofx" / f"f_{frame:03d}.png")
    _encode(normal, combat / "ming_clash_normal.mp4")
    _encode(nofx, combat / "ming_clash_nofx.mp4")
    native_wrist = render_native_saber_grip(combat / "ming_saber_grip_native.png")
    render_hi_body(chars / "ming_soldier_body_hi.png")
    pair = Image.new("RGB", (1280, 720), (12, 14, 18))
    pair.paste(_fit(nofx[28], 640, 720), (0, 0))
    pair.paste(_fit(native_wrist, 640, 720), (640, 0))
    pair.save(combat / "full_vs_wrist.png")
    strip = Image.new("RGB", (1280, 360), (12, 14, 18))
    for i, frame in enumerate((0, 18, 28, 66)):
        strip.paste(_fit(nofx[frame], 320, 360), (i * 320, 0))
    strip.save(combat / "nofx_beats.png")
    return {"foot_lock": slides, "frames": 72}


def render_native_saber_grip(path: Path | None = None) -> Image.Image:
    """1280×720 wrist. Same solver as combat frame 28, large enough to read knuckles."""
    im = Image.new("RGBA", (1280, 720), (16, 26, 44, 255))
    draw = ImageDraw.Draw(im)
    light = (-0.5, -0.85)
    pose = _combat_pose(28)[0]
    ghost = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
    anchors = draw_person(ImageDraw.Draw(ghost), "ming", pose, light, warm=True)
    elbow, wrist = anchors["elbow_r"], anchors["wrist_r"]
    ux, uy = _unit(wrist[0] - elbow[0], wrist[1] - elbow[1])
    big_w = (560, 430)
    big_e = (big_w[0] - ux * 620, big_w[1] - uy * 620)
    _ell(draw, (70, 36, 190, 160), (255, 196, 120))
    _ln(draw, (big_e[0] - ux * 80, big_e[1] - uy * 80), big_e, 70, (120, 132, 146))
    _bracer_and_saber(draw, big_e, big_w)
    if path is not None:
        _save(im, path)
    return im


def render_hi_body(path: Path) -> Image.Image:
    """Full-body parry large enough that the same grip is readable without the 64×96 sheet."""
    im = Image.new("RGBA", (1280, 1440), (18, 28, 48, 255))
    draw = ImageDraw.Draw(im)
    draw.rectangle((0, 980, 1280, 1440), fill=(28, 32, 40, 255))

    class _Zoom:
        def __init__(self, target, anchor, scale, dest):
            self.target = target
            self.anchor = anchor
            self.scale = scale
            self.dest = dest

        def _xy(self, x, y):
            return (self.dest[0] + (x - self.anchor[0]) * self.scale, self.dest[1] + (y - self.anchor[1]) * self.scale)

        def line(self, xy, fill=None, width=1):
            self.target.line([self._xy(*xy[0]), self._xy(*xy[1])], fill=fill, width=max(1, int(round(width * self.scale))))

        def ellipse(self, xy, fill=None, outline=None):
            x0, y0, x1, y1 = xy
            self.target.ellipse((*self._xy(x0, y0), *self._xy(x1, y1)), fill=fill, outline=outline)

        def polygon(self, xy, fill=None):
            self.target.polygon([self._xy(x, y) for x, y in xy], fill=fill)

        def rectangle(self, xy, fill=None, outline=None):
            x0, y0, x1, y1 = xy
            self.target.rectangle((*self._xy(x0, y0), *self._xy(x1, y1)), fill=fill, outline=outline)

    ming, qing, _phase = _combat_pose(28)
    anchor = ming["hip"]
    zoom = _Zoom(draw, anchor, 2.15, (460, 860))
    draw_person(zoom, "qing", qing, (-0.45, -0.85), warm=True)
    draw_person(zoom, "ming", ming, (-0.45, -0.85), warm=True)
    _save(im, path)
    return im


def paint_closeup_frames(closeup_id: str) -> list[Image.Image]:
    """320×180 plates sharing the master head or the ming right-hand bracer."""
    frames = []
    light = (-0.5, -0.85)
    for gain in (1.0, 1.05, 0.96):
        im = Image.new("RGBA", (640, 360), (16, 26, 44, 255))
        draw = ImageDraw.Draw(im)
        if closeup_id == "ming_saber_grip":
            im = render_native_saber_grip()
        elif closeup_id == "apoc_survivor_eyes":
            draw.rectangle((0, 0, 640, 360), fill=(120, 96, 70, 255))
            _draw_portrait_head(draw, 320, 190, math.radians(24), "survivor", (0.4, -0.7), warm=False)
        elif closeup_id == "qing_bannerman_glare":
            _ell(draw, (70, 30, 150, 120), (255, 170, 90))
            _draw_portrait_head(draw, 340, 188, math.radians(-18), "qing", (-0.5, -0.8), warm=True)
        else:
            _ell(draw, (60, 24, 140, 110), (255, 186, 110))
            _draw_portrait_head(draw, 330, 190, math.radians(22), "ming", (-0.55, -0.8), warm=True)
        if gain != 1.0:
            arr = np.asarray(im).astype(np.float32)
            arr[..., :3] *= gain
            im = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGBA")
        frames.append(im.resize((320, 180), Image.Resampling.LANCZOS))
    return frames


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bake 64x96 cinematic character packs")
    parser.add_argument("--only", default="", help="comma-separated char ids")
    parser.add_argument("--contact", default=str(CONTACT))
    parser.add_argument("--skip-contact", action="store_true")
    parser.add_argument("--realism-pass", action="store_true", help="Write realism_pass character, scene, and combat plates")
    args = parser.parse_args(argv)
    wanted = {item.strip() for item in args.only.split(",") if item.strip()}
    reports = []
    for spec in character_specs():
        if wanted and spec["char_id"] not in wanted:
            continue
        report = build_character(spec)
        reports.append(report)
        print(
            f"{report['char_id']}: body {report['body_height_px']}px head {report['head_height_px']}px "
            f"ratio {report['head_body_ratio']} full {report['height_px']}px "
            f"actions {report['actions']} colors {report['colors']}"
        )
    if args.realism_pass:
        print(json.dumps(export_realism_pass(), ensure_ascii=False))
    if not args.skip_contact and (not wanted or wanted >= {spec["char_id"] for spec in character_specs()}):
        render_contact(Path(args.contact))
        print(f"contact {args.contact}")
    elif not args.skip_contact and not wanted:
        render_contact(Path(args.contact))
    return 0


if __name__ == "__main__":
    sys.exit(main())
