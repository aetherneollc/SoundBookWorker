#!/usr/bin/env python3
"""Pixel characters traced from action clips, the way rotoscoped game sprites are made.

    python asset_pipeline/gen_traced_character.py asset_pipeline/traced/<char_id>.json [--review PNG]
    python asset_pipeline/gen_traced_character.py --probe CLIP.mp4 [--moving]

A character spec names one clip per action. Every clip shows the same person on a flat backdrop,
starts from the same standing reference image and is filmed side-on. For each clip this keys out
the backdrop, lines every frame up on the feet and torso, shrinks it to the sprite cell, and then
gives the whole character one shared palette and a dark outline. Walk and run clips are cut to one
gait cycle and their ground speed is measured so feet do not slide.

Which frames of a clip make an action is either written in the spec ("frames", "cycle") or found
here from how the silhouette moves ("pick", "gait"); make_character.py writes specs of the second
kind, so a new character needs no hand-picked numbers.

Output: library/characters/<char_id>/sheet.png, variants/<prop>.png for each armed sheet,
character.json, palette.json and source.json. Clips live in asset_pipeline/.cache/traced/<char_id>/.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

PIPELINE = Path(__file__).resolve().parent
ROOT = PIPELINE.parent
sys.path.insert(0, str(PIPELINE))
sys.path.insert(0, str(ROOT))

import character_contract  # noqa: E402
import sprite_finish  # noqa: E402
from render_night_stop import find_ffmpeg  # noqa: E402

LIBRARY = ROOT / "library" / "characters"
CACHE = PIPELINE / ".cache" / "traced"
# A clip is traced into a working cell with room for a blade at full stretch, one raised overhead
# and a body lying flat. The sheet is then given the smallest cell that holds every frame of the
# character (fit_cell), never smaller than MIN_CELL, so nothing a sprite holds is cut off at the
# edge of its cell and a character with nothing long in hand keeps a small sheet.
CELL_W, CELL_H = 240, 140
FOOT = (120, 136)
MIN_CELL, MIN_FOOT = (112, 96), (56, 92)
BODY_H = 75
OUTLINE = (24, 18, 30)
KEY_DISTANCE = 70.0       # how far from the backdrop colour a pixel must be to count as the actor
FILM_FPS = 24
# One step of a gait, in seconds: the range searched in a clip, and the range that looks natural.
# Video models like slow motion; a step outside the natural range is replayed at a natural pace.
GAIT_STEP_S = {
    "walk": {"search": (0.30, 1.10), "natural": (0.40, 0.50)},
    "run": {"search": (0.18, 0.50), "natural": (0.26, 0.42)},
}
# Ground speed of a gait in sprite pixels a second (the body is 75 px tall): what it usually is,
# and the range in which a measured one is believed.
GAIT_SPEED = {"walk": (44.0, 22.0, 85.0), "run": (86.0, 55.0, 190.0)}
# Light or colour that is not the actor's own, as a share of his body, past which a frame counts
# as painted over (Clip.foreign). Clean clips stay under 0.09; a burst or a beam is 0.1 to 0.5.
FOREIGN_SHARE = 0.10


class ClipError(Exception):
    """The clip cannot give the action asked of it."""


# ---------------------------------------------------------------- clip -> cells

def read_frames(clip: Path, ffmpeg: str) -> list[np.ndarray]:
    with tempfile.TemporaryDirectory() as tmp:
        # Half size is still about nine source pixels per sprite pixel and four times less work.
        subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(clip),
                        "-vf", "scale=iw/2:ih/2:flags=area", str(Path(tmp) / "f%04d.png")], check=True)
        return [np.asarray(Image.open(path).convert("RGB")).astype(np.float32)
                for path in sorted(Path(tmp).glob("f*.png"))]


def distinct_frames(frames: list[np.ndarray]) -> list[np.ndarray]:
    """Drop repeated frames. Video models often deliver 12 pictures a second in a 24 fps file,
    each one twice; left in, they halve the measured speed and stutter every animation."""
    if len(frames) < 6:
        return frames
    small = [frame[::8, ::8].mean(-1) for frame in frames]
    change = np.array([float(np.abs(small[i + 1] - small[i]).mean()) for i in range(len(small) - 1)])
    # The doubling is strictly every other frame, so compare the two alternating sets of steps:
    # in a doubled clip one set barely changes whatever the action is doing.
    even, odd = float(change[0::2].mean()), float(change[1::2].mean())
    if even * 3.0 < odd:
        return frames[0::2]                 # frames 0 and 1 are the same picture, then 2 and 3
    if odd * 3.0 < even:
        return frames[:1] + frames[1::2]    # frames 1 and 2 are the same picture, then 3 and 4
    return frames


def backdrop_of(frame: np.ndarray) -> np.ndarray:
    edge = np.concatenate([frame[:12].reshape(-1, 3), frame[-12:].reshape(-1, 3),
                           frame[:, :12].reshape(-1, 3), frame[:, -12:].reshape(-1, 3)])
    return np.median(edge, axis=0)


def body_blob(solid: np.ndarray, near: tuple[float, float] | None) -> tuple[np.ndarray, tuple[float, float]]:
    """The one blob that is the actor: the blob at the place where he was a frame ago.
    Shell casings, sparks, smoke puffs and a weapon lying on the ground are left out."""
    ys, xs = np.nonzero(solid)
    if not len(xs):
        return solid, near or (0.0, 0.0)
    if near is None:
        near = (float(xs.mean()), float(ys.mean()))
    pick = int(np.argmin((xs - near[0]) ** 2 + (ys - near[1]) ** 2))
    # Filled on a quarter-size mask: sixteen times less work, and anything within a few pixels
    # of the body belongs to it anyway.
    rows, columns = -(-solid.shape[0] // 4), -(-solid.shape[1] // 4)
    padded = np.zeros((rows * 4, columns * 4), dtype=bool)
    padded[:solid.shape[0], :solid.shape[1]] = solid
    coarse = Image.fromarray(padded.reshape(rows, 4, columns, 4).any(axis=(1, 3)).astype(np.uint8) * 255).copy()
    ImageDraw.floodfill(coarse, (int(xs[pick]) // 4, int(ys[pick]) // 4), 128)
    filled = np.repeat(np.repeat(np.asarray(coarse) == 128, 4, axis=0), 4, axis=1)
    body = solid & filled[:solid.shape[0], :solid.shape[1]]
    by, bx = np.nonzero(body)
    return body, (float(bx.mean()), float(by.mean()))


def _close_dark_holes(solid: np.ndarray, frame: np.ndarray, distance: np.ndarray) -> np.ndarray:
    """Heal enclosed interior holes inside the body silhouette that come from dark/shadow fabric
    falling near KEY_DISTANCE, while keeping genuine bright-backdrop gaps between limbs."""
    padded = np.zeros((solid.shape[0] + 2, solid.shape[1] + 2), dtype=np.uint8)
    padded[1:-1, 1:-1] = solid.astype(np.uint8) * 255
    ext = Image.fromarray(padded).copy()
    ImageDraw.floodfill(ext, (0, 0), 128)
    enclosed = np.asarray(ext)[1:-1, 1:-1] == 0
    if not enclosed.any():
        return solid
    # Genuine negative-space gaps show bright, pure backdrop; dark clothes/shadows do not.
    not_pure_backdrop = (distance > KEY_DISTANCE * 0.45) | (frame.max(-1) < 135.0)
    return solid | (enclosed & not_pure_backdrop)


def matte(frame: np.ndarray, near: tuple[float, float] | None = None):
    """(mask, colour, centre): the actor's pixels, with the backdrop's tint taken back out of his edges."""
    backdrop = backdrop_of(frame)
    distance = np.sqrt(((frame - backdrop) ** 2).sum(-1))
    mask = Image.fromarray(((distance > KEY_DISTANCE) * 255).astype(np.uint8))
    mask = mask.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))
    solid, near = body_blob(np.asarray(mask) > 127, near)
    solid = _close_dark_holes(solid, frame, distance)
    mask = Image.fromarray(solid.astype(np.uint8) * 255)
    # Spill: near the silhouette the backdrop bleeds into the actor. Pull those pixels towards
    # their own grey along the backdrop's colour direction; deep inside nothing changes.
    inner = np.asarray(mask.filter(ImageFilter.MinFilter(7))) > 127
    rim = solid & ~inner
    tint = backdrop - backdrop.mean()
    tint /= max(1e-3, float(np.linalg.norm(tint)))
    colour = frame.copy()
    offset = colour[rim] - colour[rim].mean(axis=1, keepdims=True)
    along = np.clip(offset @ tint, 0.0, None)
    colour[rim] = np.clip(colour[rim] - along[:, None] * tint[None, :], 0, 255)
    return solid, colour, near


def muzzle_limit(masks: list[np.ndarray], frames: list[np.ndarray]) -> int | None:
    """The column the muzzle of a levelled gun reaches to (the actor faces right). The actor and
    his gun are inked with dark outlines and gunfire is painted pale, so in most frames the
    foremost inked column is the muzzle; the middle value over the frames with the gun raised
    is not thrown by the few in which the video model outlines a puff of smoke as well. None
    when the gun is never raised."""
    tips = []
    for mask, frame in zip(masks, frames):
        inked = np.nonzero((mask & (frame.mean(-1) < 100.0)).sum(0) >= 2)[0]
        tips.append(int(inked.max()) if len(inked) else 0)
    tips = np.array(tips)
    tall = int(masks[0].any(1).sum())
    rest = float(np.median(tips[:max(3, len(tips) // 20)]))
    raised = tips[tips > rest + 0.06 * tall]
    if len(raised) < 6:
        return None
    return int(np.median(raised)) + max(2, round(0.008 * tall))


def strip_gunfire(solid: np.ndarray, frame: np.ndarray, limit: int | None = None) -> tuple[np.ndarray, int]:
    """Take a muzzle flash, its smoke and the bullet's streak out of the silhouette of an actor who
    faces right. Everything ahead of the muzzle (`limit`, from muzzle_limit) is gunfire. Without a
    limit the muzzle is taken to be the foremost column inked with a dark outline: the video model
    paints gunfire as pale shapes. The flash also burns back over the muzzle's end, and those pale
    pixels go with it. Returns the silhouette without them and how many pixels went."""
    light = frame.mean(-1)
    if limit is not None:
        # While the gun is being raised it swings out further than it is held at the shoulder.
        # What lies past the limit then is the gun itself, dark like the rest of it, not pale.
        ahead = solid[:, limit + 1:]
        if ahead.any() and float((ahead & (light[:, limit + 1:] > 170.0)).sum()) < 0.5 * float(ahead.sum()):
            limit = None
    if limit is None:
        inked = np.nonzero((solid & (light < 100.0)).sum(0) >= 2)[0]
        if not len(inked):
            return solid, 0
        tip = int(inked.max()) + 1
    else:
        tip = int(limit)
    gone = np.zeros_like(solid)
    gone[:, tip + 1:] = solid[:, tip + 1:]
    if not gone.any():
        return solid, 0
    reach = max(4, round(0.05 * int(solid.any(1).sum())))
    # With gunfire in the frame, nothing pale at the muzzle's end is the gun's own.
    gone[:, max(0, tip - reach):tip + 1] |= (solid & (light > 170.0))[:, max(0, tip - reach):tip + 1]
    pale = solid & (light > 140.0)
    pale[:, :max(0, tip - 2 * reach)] = False
    for _ in range(reach + 2):
        grown = gone.copy()
        grown[1:] |= gone[:-1]
        grown[:-1] |= gone[1:]
        grown[:, 1:] |= gone[:, :-1]
        grown[:, :-1] |= gone[:, 1:]
        grown &= pale | gone
        if (grown == gone).all():
            break
        gone = grown
    return solid & ~gone, int(gone.sum())


def _runs(flags: np.ndarray, gap: int) -> list[tuple[int, int]]:
    """[first, last) stretches of set flags; stretches less than `gap` apart count as one."""
    runs: list[list[int]] = []
    for index in np.nonzero(flags)[0]:
        if runs and index - runs[-1][1] < gap:
            runs[-1][1] = int(index) + 1
        else:
            runs.append([int(index), int(index) + 1])
    return [(a, b) for a, b in runs]


class Clip:
    """One action clip reduced to sprite cells (RGBA uint8, before palette and outline)."""

    def __init__(self, path: Path, ffmpeg: str, *, static: bool, every: int = 1, gun: bool = False,
                 frames: list[np.ndarray] | None = None) -> None:
        """`gun`: the actor fires a gun in this clip; the gunfire is kept out of his sprite cells
        (the player draws its own) and only measured, to tell when he fires. `frames`: pictures
        to use instead of reading a clip (still_row)."""
        if frames is None:
            raw = read_frames(path, ffmpeg)
            if not raw:
                raise ClipError(f"{path.name}: no frames")
            frames = distinct_frames(raw)
            real_fps = FILM_FPS * len(frames) / len(raw)     # distinct pictures per second of clip time
        else:
            real_fps = float(FILM_FPS)
        mattes, near = [], None
        first_backdrop = backdrop_of(frames[0])
        drift = 0.0
        for frame in frames:
            mask, colour, near = matte(frame, near)
            mattes.append((mask, colour))
            drift = max(drift, float(np.linalg.norm(backdrop_of(frame) - first_backdrop)))
        gunfire = []
        if gun:
            limit = muzzle_limit([mask for mask, _ in mattes], frames)
            for index, frame in enumerate(frames):
                mask, burnt = strip_gunfire(mattes[index][0], frame, limit)
                mattes[index] = (mask, mattes[index][1])
                gunfire.append(burnt)
        self.backdrop_drift = drift
        boxes = []
        for mask, _ in mattes:
            ys, xs = np.nonzero(mask)
            if not len(xs):
                raise ClipError(f"{path.name}: the actor is missing from a frame")
            boxes.append((int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())))
        width = frames[0].shape[1]
        self.at_edge = sum(1 for box in boxes if box[0] <= 1 or box[2] >= width - 2) / len(boxes)
        # Frame 0 is the standing reference image: it fixes the scale and the floor for the clip.
        standing = float(boxes[0][3] - boxes[0][1] + 1)
        ground = float(boxes[0][3])
        scale = BODY_H / standing
        src_w, src_h = CELL_W / scale, CELL_H / scale
        # The strip of silhouette that touches the floor, per frame, in source pixels from the body
        # anchor. A planted foot stands still on the ground, so in these body-relative strips it
        # slides back at exactly the speed the body moves forward.
        low, high = int(ground - standing * 0.035), int(ground + standing * 0.012) + 1
        reach = int(src_w / 2)
        # The anchor is the spot on the floor the actor stands on. In the reference pose that is
        # the middle of his feet, whatever he carries, so armed and unarmed sheets line up. A
        # standing clip keeps that spot; in a walk or run it travels with the head, the one part
        # that neither swings nor holds a weapon.
        floor = mattes[0][0][low:high].sum(0).astype(np.float32)
        if floor.sum() >= 4:
            feet = float((floor * np.arange(len(floor))).sum() / floor.sum())
        else:
            feet = (boxes[0][0] + boxes[0][2]) / 2.0
        if static:
            anchors = np.full(len(mattes), feet, dtype=np.float32)
        else:
            heads = []
            for (mask, _), box in zip(mattes, boxes):
                xs = np.nonzero(mask[box[1]: box[1] + max(2, int(standing * 0.10))].any(0))[0]
                heads.append((xs.min() + xs.max()) / 2.0)
            heads = np.asarray(heads, dtype=np.float32)
            smooth = np.convolve(np.pad(heads, 2, mode="edge"), np.ones(5, dtype=np.float32) / 5.0, mode="valid")
            anchors = smooth - (heads[0] - feet)
        self.scale = scale
        self.static = static
        self.gun = gun
        # Gunfire taken out of each kept frame, in sprite pixels.
        self.fire = np.asarray(gunfire[::max(1, every)], dtype=np.float32) * scale * scale
        self.contact: list[np.ndarray] = []       # floor contact around the anchor
        self.floor: list[np.ndarray] = []         # floor contact across the whole picture
        self.anchor_px = [float(anchor) for anchor in anchors[::max(1, every)]]
        for (mask, _), anchor in list(zip(mattes, anchors))[::max(1, every)]:
            strip = np.zeros(2 * reach, dtype=np.float32)
            columns = mask[low:high].sum(0).astype(np.float32)
            start = int(round(anchor)) - reach
            for offset in range(2 * reach):
                if 0 <= start + offset < len(columns):
                    strip[offset] = columns[start + offset]
            self.contact.append(strip)
            self.floor.append(columns)
        self.cells: list[np.ndarray] = []
        for (mask, colour), anchor in list(zip(mattes, anchors))[::max(1, every)]:
            left, upper = anchor - FOOT[0] / scale, ground - FOOT[1] / scale
            rgba = np.dstack([colour * mask[..., None], mask.astype(np.float32) * 255.0]).astype(np.uint8)
            crop = Image.fromarray(rgba, "RGBA").crop(
                (round(left), round(upper), round(left + src_w), round(upper + src_h)))
            small = np.asarray(crop.resize((CELL_W, CELL_H), Image.BOX)).astype(np.float32)
            alpha = small[..., 3] / 255.0
            flat = np.where(alpha[..., None] > 1e-3, small[..., :3] / np.maximum(alpha[..., None], 1e-3), 0.0)
            self.cells.append(np.dstack([np.clip(flat, 0, 255), (alpha >= 0.5) * 255.0]).astype(np.uint8))
        self.source_fps = round(real_fps / max(1, every), 2)
        self._measure()

    # ------------------------------------------------------------ what the silhouette does

    def _measure(self) -> None:
        masks = [cell[..., 3] > 0 for cell in self.cells]
        body = max(1.0, float(masks[0].sum()))
        self.area = np.array([float(mask.sum()) / body for mask in masks])
        # Share of the body that changes from one frame to the next, and against the first frame.
        self.motion = np.array([float((a ^ b).sum()) / body for a, b in zip(masks, masks[1:])] + [0.0])
        self.away = np.array([float((mask ^ masks[0]).sum()) / body for mask in masks])
        self.top = np.array([int(np.argmax(mask.any(1))) if mask.any() else CELL_H for mask in masks])
        self.front = np.array([int(np.nonzero(mask.any(0))[0].max()) if mask.any() else 0 for mask in masks])
        # How high the foremost tip of the silhouette is: a levelled gun puts it at the shoulder.
        self.tip = np.array([float(np.median(np.nonzero(mask[:, max(0, front - 2):front + 1].any(1))[0]))
                             if mask.any() else float(CELL_H) for mask, front in zip(masks, self.front)])
        # Where he stands: the middle of what touches the floor, in sprite pixels from the anchor.
        stand = []
        for strip in self.contact:
            if strip.sum() < 4:
                stand.append(np.nan)
            else:
                columns = np.arange(len(strip), dtype=np.float32) - len(strip) / 2.0
                stand.append(float((strip * columns).sum() / strip.sum()) * self.scale)
        self.stand = np.array(stand)
        flash = []
        for cell in self.cells:
            r, g, b, a = (cell[..., index].astype(np.int32) for index in range(4))
            flash.append(int(((r > 232) & (g > 196) & (b < 190) & (a > 0)).sum()))
        self.gun = getattr(self, "gun", False)
        self.flash = self.fire if self.gun else np.array(flash)
        # What is in the picture that is not the actor's own, as a share of his body: colours his
        # first frames do not have (a pink beam, a yellow flare) and near-white beyond what he
        # starts with (a burst, sparks). A video model asked for someone being hit paints these.
        own = np.zeros((8, 8, 8), dtype=bool)
        for cell in self.cells[:4]:
            shades = cell[..., :3][cell[..., 3] > 0] // 32
            own[shades[:, 0], shades[:, 1], shades[:, 2]] = True
        near = own.copy()                # a shade next to one of his is his too
        for axis in range(3):
            his, grown = np.swapaxes(own, 0, axis), np.swapaxes(near, 0, axis)
            grown[1:] |= his[:-1]
            grown[:-1] |= his[1:]
        strange, pale = [], []
        for cell in self.cells:
            colours = cell[..., :3][cell[..., 3] > 0]
            shades = colours // 32
            strange.append(float((~near[shades[:, 0], shades[:, 1], shades[:, 2]]).sum()) / body)
            pale.append(float((colours.min(-1) > 205).sum()) / body)
        usual = float(np.median(pale[:6])) if pale else 0.0
        self.foreign = np.maximum(np.array(strange), np.array(pale) - usual)

    def problems(self) -> list[str]:
        """Reasons this clip should be made again rather than traced."""
        found = []
        if self.backdrop_drift > 45.0:
            found.append(f"backdrop colour changes ({self.backdrop_drift:.0f})")
        if self.at_edge > 0.2:
            found.append(f"actor touches the frame edge in {self.at_edge:.0%} of frames")
        if float(self.area.min()) < 0.3:
            found.append("actor leaves the picture")
        if not self.static and float(self.area.max()) > 1.9:
            found.append("actor grows: the camera zooms")
        # No pose of someone who stays on his spot doubles his silhouette: that is another figure
        # or a weapon the model added.
        if self.static and float(self.area.max()) > 2.1:
            found.append("something else is in the picture")
        if self.static and not self.gun and int((self.foreign > FOREIGN_SHARE).sum()) >= 2:
            found.append("a flash, sparks or a beam is painted over the actor")
        if len(self.cells) < 24:
            found.append(f"only {len(self.cells)} distinct frames")
        return found

    def _level(self) -> float:
        """How much of the body must change between two frames for them to count as movement."""
        return max(0.25 * float(np.percentile(self.motion, 95)), 0.012)

    def _active(self) -> np.ndarray:
        return self.motion >= self._level()

    def burst(self, whole: bool = True) -> tuple[int, int]:
        """The movement in the clip, from the frame before it starts to where it settles. A blow
        is struck, held and drawn back with pauses between: `whole` takes it through to where the
        last part settles, without it only the first part is taken."""
        count = len(self.cells)
        runs = _runs(self._active(), max(3, round(0.4 * self.source_fps)))
        if not runs:
            return 0, count
        energy = [float(self.motion[a:b].sum()) for a, b in runs]
        real = [run for run, e in zip(runs, energy) if e >= 0.3 * max(energy)]
        first, last = real[0][0], (real[-1][1] if whole else real[0][1])
        return max(0, first - 1), min(count, last + 2)

    def settled(self, most: int) -> tuple[int, int]:
        """The pose held at the end of the clip."""
        count = len(self.cells)
        active = self._active()
        first = count
        while first > 0 and not active[first - 1]:
            first -= 1
        if count - first < 4:
            first = count - min(count, most)
        return max(first, count - most), count

    def pick(self, rule: str, entry: dict) -> tuple[int, int]:
        """[first, last) of the frames one action takes from this clip."""
        count = len(self.cells)
        first, last = self.burst()
        length = last - first
        if rule == "burst":
            return first, last
        if rule == "rest":              # the reference pose, breathing, before anything happens
            return 0, max(4, min(10, round(0.42 * self.source_fps)))
        if rule == "collapse":          # everything from the first jolt to lying still
            return first, last
        if rule in {"flinch", "recover"}:
            # A hit is cut in two where the sharp jolt gives way to reeling and steadying.
            turn = first + max(4, min(round(length * 0.3), round(0.6 * self.source_fps)))
            return (first, turn) if rule == "flinch" else (turn, last)
        if rule == "settled":
            return self.settled(int(entry.get("count", 12)))
        if rule in {"dip", "after_dip"}:
            # Bending down to the ground and coming back up, read off the height of the head.
            stand, low = int(self.top[0]), int(self.top.max())
            if low - stand < 8:
                raise ClipError("the actor never bends down")
            down = int(np.argmax(self.top > stand + 3))
            bottom = int(np.argmax(self.top))
            risen = [index for index in range(bottom, count) if self.top[index] <= stand + 3]
            up = (risen[0] + 1) if risen else count
            if rule == "dip":
                return max(0, down - 1), up
            if count - up < 4:
                raise ClipError("nothing happens after the actor stands back up")
            return up, min(count, up + int(entry.get("count", 16)))
        if rule in {"raise", "aim", "fire"}:
            # A gun is levelled when it is fired, so the shot gives the aim away: the shot is the
            # first frame with a bright flash, and aiming is the still frames just before it.
            calm = float(np.percentile(self.flash, 10)) if self.gun else float(np.median(self.flash))
            shots = [index for index in range(first + 2, count) if self.flash[index] > calm + 5]
            if shots:
                shot, level = shots[0], self._level()
                start = shot - 1
                while start - 1 > first and shot - start < 9 and self.motion[start - 1] < level:
                    start -= 1
                aim = (start, shot - 1) if shot - 1 - start >= 3 else (max(first + 1, shot - 4), shot - 1)
                width = min(6, count - 2 - shot)
                if self.gun and shot - 1 - start < 3 and width >= 3:
                    # He fires the moment the gun is up. The gunfire is out of the cells, so the
                    # aim is the steadiest stretch with the gun levelled, wherever it comes; the
                    # weapon is raised by the frame of the first shot.
                    level_tip = float(np.median(self.tip[shot:shot + 3]))
                    level_front = float(np.median(self.front[shot:shot + 3]))
                    up = [abs(float(self.tip[at]) - level_tip) <= 3 and self.front[at] >= level_front - 4
                          for at in range(count)]
                    sums = [(float(self.motion[at:at + width - 1].sum()), at)
                            for at in range(max(first + 1, shot - 3), count - 1 - width) if all(up[at:at + width])]
                    steady = min(sums)[1] if sums else shot
                    if rule == "raise":
                        return first, shot
                    aim = (steady, steady + width)
            else:
                # No flash to go by: the gun is up once its muzzle, the foremost tip of the
                # silhouette, has risen from hip height to shoulder height.
                height = np.convolve(np.pad(self.tip, 1, mode="edge"), np.ones(3) / 3.0, mode="valid")
                rest, full = float(height[first]), float(np.percentile(height, 15))
                if rest - full < 6:
                    raise ClipError("the weapon is never levelled")
                level = rest - 0.85 * (rest - full)
                raised = next((index for index in range(first, count) if height[index] <= level), None)
                if raised is None:
                    raise ClipError("the weapon is never levelled")
                aim = (raised, min(count - 6, raised + 8))
                shot = aim[1] + 1
            if aim[1] - aim[0] < 2:
                raise ClipError("the weapon is fired before it is aimed")
            if rule == "raise":
                return first, aim[0] + 1
            if rule == "aim":
                return aim
            return shot - 1, min(count, shot + 5)
        raise ClipError(f"unknown pick rule {rule!r}")

    def gait_cycle(self, shortest: int, longest: int) -> tuple[int, int, float, float]:
        """(first, last, stride px per sprite frame, frames per step) of one full stride cycle:
        a left and a right step.

        shortest..longest is how many frames ONE step may take. The near and the far leg are
        drawn differently, so the pictures only truly repeat after two steps: the cycle is found
        directly as that repeat, and a step is half of it.
        """
        legs = [np.asarray(Image.fromarray(cell[FOOT[1] - 48:FOOT[1] + 4]).convert("RGBA")
                           .resize((CELL_W // 7, 13), Image.BOX)).astype(np.float32) for cell in self.cells]

        def mismatch(a: int, b: int) -> float:
            return float(np.abs(legs[a] - legs[b]).mean() + np.abs(legs[a + 1] - legs[b + 1]).mean())

        def level(period: int) -> float:
            begin = min(6, max(0, count - period - 8))      # skip the first step out of the stand
            return float(np.mean([mismatch(i, i + period) for i in range(begin, count - period - 1)]))

        count = len(self.cells)
        low, high = 2 * shortest, min(2 * longest, count - 8)
        if high < low:
            raise ClipError("clip is too short to hold a full stride cycle")
        curve = {period: level(period) for period in range(1, high + 2)}
        floor = min(curve[period] for period in range(low, high + 1))
        if floor > 0.6 * max(curve.values()):
            raise ClipError("the legs never repeat: this is not a steady gait")
        # A clip can hold two cycles; the shortest repeat that matches about as well as the best is one.
        period = next((p for p in range(low, high + 1)
                       if curve[p] <= 1.3 * floor and curve[p] <= curve[p - 1] and curve[p] <= curve[p + 1]),
                      min(range(low, high + 1), key=curve.get))
        step = period / 2.0
        best = None
        for first in range(min(6, max(0, count - period - 8)), count - period - 2):
            for length in (period - 1, period, period + 1):
                if first + length + 1 >= count:
                    continue
                score = mismatch(first, first + length)
                if best is None or score < best[0]:
                    best = (score, first, first + length)
        if best is None:
            raise ClipError("clip is too short to hold a full stride cycle")
        _, first, last = best
        # Ground speed is how fast the body passes a planted foot. In the picture the foot slides
        # back while the camera follows the body: the slide is the shift that best lines one
        # frame's floor contact up with a later frame's (the median over the cycle ignores
        # lift-offs and landings), and whatever the body drifts in the picture over the same
        # cycle is added. Measured across a few frames at a time so a slow slide is more than a
        # pixel or two.
        lag = max(1, round(step / 5))
        most = int(6.0 * lag / self.scale)
        shifts = []
        for index in range(first, last):
            if index + lag >= count:
                break
            a, b = self.floor[index], self.floor[index + lag]
            if a.sum() < 4 or b.sum() < 4:
                continue
            scores = [float((a[shift:] * b[:len(b) - shift]).sum()) for shift in range(0, most)]
            shifts.append(int(np.argmax(scores)) / lag)
        if len(shifts) < (last - first) // 2:
            raise ClipError("could not follow a planted foot in the gait cycle")
        drift = (self.anchor_px[last] - self.anchor_px[first]) / (last - first)
        return first, last, (float(np.median(shifts)) + drift) * self.scale, step


# ---------------------------------------------------------------- one action out of a clip

def _slide(cell: np.ndarray, dx: int) -> np.ndarray:
    if dx == 0:
        return cell
    moved = np.zeros_like(cell)
    if dx > 0:
        moved[:, dx:] = cell[:, :-dx]
    else:
        moved[:, :dx] = cell[:, -dx:]
    return moved


def smeared(area, foreign=None) -> np.ndarray:
    """Which frames of a clip a video model painted over, from each frame's silhouette area and
    (when given) the share of it that is not the actor's own colours (Clip.area, Clip.foreign).

    A fast move is now and then drawn for a picture or two as a smear: the blade pulled out into
    a long streak, a burst of light at the hand. Those frames have a quarter more silhouette
    than the frames on both sides of them; no real pose comes and goes like that. And a blow
    may be given a few frames of something pale that is not there before or after (a flare, a
    scrap of white): a short run of foreign colour between clean frames."""
    area = np.asarray(area, dtype=np.float64)
    count = len(area)
    bad = np.zeros(count, dtype=bool)
    for length in (1, 2, 3):
        for first in range(1, count - length):
            around = max(area[first - 1], area[first + length], 1e-9)
            if float(area[first:first + length].min()) > 1.25 * around:
                bad[first:first + length] = True
    if foreign is not None:
        foreign = np.asarray(foreign, dtype=np.float64)
        first = 0
        while first < count:
            if foreign[first] <= 0.05:
                first += 1
                continue
            last = first
            while last < count and foreign[last] > 0.05:
                last += 1
            clean_before = first == 0 or foreign[first - 1] < 0.03
            clean_after = last == count or foreign[last] < 0.03
            if last - first <= 6 and clean_before and clean_after:
                bad[first:last] = True
            first = last
    return bad


def without_smears(cells: list[np.ndarray], bad) -> list[np.ndarray]:
    """The cells with every painted-over one replaced by the nearest good frame before it (or,
    at the very start, after it)."""
    good = [index for index in range(len(cells)) if not bad[index]]
    if not good or len(good) == len(cells):
        return cells
    out = []
    for index, cell in enumerate(cells):
        if not bad[index]:
            out.append(cell)
            continue
        earlier = [at for at in good if at < index]
        out.append(cells[earlier[-1] if earlier else good[0]])
    return out


def cut_action(clip: Clip, entry: dict) -> dict:
    """The cells and timing of one action, as its spec entry describes it."""
    count = len(clip.cells)
    fps = float(entry.get("fps", clip.source_fps))
    row: dict = {"loop": bool(entry.get("loop", False)), "muzzle": bool(entry.get("muzzle"))}
    stride = None
    if entry.get("cycle") or entry.get("gait"):
        if entry.get("gait"):
            low, high = GAIT_STEP_S[entry["gait"]]["search"]
            bounds = (max(2, round(low * clip.source_fps)), max(3, round(high * clip.source_fps)))
        else:
            bounds = tuple(entry["cycle"])
        first, last, stride, step = clip.gait_cycle(*bounds)
        row["loop"] = True
        if entry.get("gait") and "fps" not in entry:
            low, high = GAIT_STEP_S[entry["gait"]]["natural"]
            seconds = step / fps
            fps = step / min(max(seconds, low), high)
            row["pace_corrected"] = not low <= seconds <= high
    elif entry.get("pick"):
        first, last = clip.pick(entry["pick"], entry)
    else:
        first, last = entry.get("frames", [0, count])
    last = min(int(last), count)
    first = max(0, min(int(first), last - 1))
    cells = clip.cells[first:last]
    if clip.static:
        # Gunfire is foreign colour that belongs in a gun clip (and is cut out of it elsewhere).
        bad = smeared(clip.area, None if clip.gun else clip.foreign)
        cells = without_smears(cells, bad[first:last])
    if entry.get("pick") and clip.static:
        # Each action starts on the spot where the reference pose stands, and says how far from
        # it the actor has stepped by its end, so the next action can carry on from there.
        here, home = clip.stand[first], clip.stand[0]
        if np.isfinite(here) and np.isfinite(home) and abs(here - home) <= 24:
            cells = [_slide(cell, -int(round(here - home))) for cell in cells]
            end = clip.stand[last - 1]
            upright = abs(int(clip.top[last - 1]) - int(clip.top[first])) <= 8
            if not row["loop"] and np.isfinite(end) and upright and abs(end - here) >= 2:
                row["end_shift_px"] = int(round(end - here))
    if entry.get("reverse"):
        cells = cells[::-1]
    if entry.get("pingpong") and len(cells) > 2:
        cells = cells + cells[-2:0:-1]
    if entry.get("max_s") and len(cells) / fps > float(entry["max_s"]):
        fps = len(cells) / float(entry["max_s"])
    # The film has 24 frames a second, and a sheet row should stay a sensible length: past
    # either limit cells are dropped evenly and the rest play slower, so the action lasts as long.
    keep = min(len(cells), int(entry.get("most", 40)), max(2, round(len(cells) * FILM_FPS / max(fps, FILM_FPS))))
    if keep < len(cells):
        chosen = [int(index * len(cells) / keep) for index in range(keep)]
        fps *= keep / len(cells)
        if stride is not None:
            stride *= len(cells) / keep
        cells = [cells[index] for index in chosen]
    if row.get("end_shift_px") and len(cells) > 1:
        # The player moves an actor evenly along his track. So the step he takes is handed to
        # the track (end_shift_px, covered evenly over the action) and taken out of the cells by
        # the same even amount: together they put every frame where the clip had it, and the
        # next action starts where this one ended without a jump.
        step = row["end_shift_px"] / (len(cells) - 1)
        cells = [_slide(cell, -int(round(step * index))) for index, cell in enumerate(cells)]
    if stride is not None and entry.get("gait"):
        usual, slowest, fastest = GAIT_SPEED[entry["gait"]]
        if not slowest <= stride * fps <= fastest:
            # The legs keep a steady step (gait_cycle found it) but the planted foot could not be
            # followed: dark legs against each other, feet that hardly leave the floor. He is
            # given the ground speed such a gait usually has rather than none.
            stride = usual / fps
            row["stride_estimated"] = True
    row.update(cells=cells, fps=round(fps, 2))
    if stride is not None:
        row["stride_px"] = round(stride, 2)
    elif "stride_px" in entry:
        row["stride_px"] = entry["stride_px"]
    if entry.get("contact"):
        row["contact_rule"] = entry["contact"]
    return row


def still_problems(clip: Clip) -> list[str]:
    """Why a still picture of a held pose cannot be used. clip.cells are the standing picture it
    was drawn from and the pose."""
    stand, pose = (cell[..., 3] > 0 for cell in clip.cells[:2])
    if not pose.any():
        return ["no figure in the still"]

    def tall(mask: np.ndarray) -> float:
        rows = np.nonzero(mask.any(1))[0]
        return float(rows.max() - rows.min() + 1)

    def crown(mask: np.ndarray) -> float:
        """Width of the top of the head: it does not change when a figure kneels."""
        top = int(np.nonzero(mask.any(1))[0].min())
        columns = np.nonzero(mask[top: top + max(3, round(tall(stand) * 0.08))].any(0))[0]
        return float(columns.max() - columns.min() + 1)

    found = []
    share = tall(pose) / max(1.0, tall(stand))
    if not 0.45 <= share <= 0.92:
        found.append(f"the figure is {share:.0%} of its standing height")
    if not 0.6 <= crown(pose) / max(1.0, crown(stand)) <= 1.6:
        found.append("the figure changed size")
    if clip.backdrop_drift > 45.0:
        found.append("the backdrop changed colour")
    if clip.at_edge > 0:
        found.append("the figure touches the edge of the picture")
    if not np.isfinite(clip.stand[1]):
        found.append("the figure does not touch the floor")
    return found


def still_row(start: Path, still: Path, entry: dict) -> dict:
    """A held pose from one picture instead of a clip. `start` is the standing picture the still
    was drawn from: it fixes the scale, the floor and where he stands, as a clip's first frame
    does. The pose gets four cells that breathe: the upper body sinks a pixel and comes back."""
    frames = [np.asarray(Image.open(path).convert("RGB")).astype(np.float32) for path in (start, still)]
    if frames[0].shape != frames[1].shape:
        raise ClipError(f"{still.name} is not the size of the picture it was drawn from")
    # The picture model keeps the figure's size but not where it stands: the lowest point of the
    # pose is put on the floor the standing figure stands on.
    lows = []
    for frame in frames:
        rows = np.nonzero(matte(frame)[0].any(1))[0]
        if not len(rows):
            raise ClipError(f"{still.name}: no figure in the picture")
        lows.append(int(rows.max()))
    drop = lows[0] - lows[1]
    if drop:
        moved = np.empty_like(frames[1])
        moved[:] = backdrop_of(frames[1])
        if drop > 0:
            moved[drop:] = frames[1][:-drop]
        else:
            moved[:drop] = frames[1][-drop:]
        frames[1] = moved
    clip = Clip(still, "", static=True, gun=bool(entry.get("muzzle")), frames=frames)
    found = still_problems(clip)
    if found:
        raise ClipError(f"{still.name}: " + "; ".join(found))
    cell = _slide(clip.cells[1], -int(round(clip.stand[1] - clip.stand[0]))) if np.isfinite(clip.stand[0]) \
        else clip.cells[1]
    rows = np.nonzero((cell[..., 3] > 0).any(1))[0]
    top, bottom = int(rows.min()), int(rows.max())
    waist = top + int((bottom - top) * 0.55)
    sunk = cell.copy()
    sunk[top + 1:waist + 1] = cell[top:waist]
    sunk[top] = 0
    return {"loop": True, "muzzle": bool(entry.get("muzzle")), "cells": [cell, cell, sunk, sunk],
            "fps": round(float(entry.get("fps", 3)), 2)}


def contact_frame(cells: list[np.ndarray], rule: str) -> int:
    """The frame of an action on which it lands: "front" is where the silhouette reaches furthest
    forward (a blade at full stretch, a muzzle flash), "away" where it differs most from its start."""
    masks = [cell[..., 3] > 0 for cell in cells]
    if rule == "front":
        scores = [int(np.nonzero(mask.any(0))[0].max()) if mask.any() else 0 for mask in masks]
    elif rule == "away":
        scores = [int((mask ^ masks[0]).sum()) for mask in masks]
    else:
        raise ClipError(f"unknown contact rule {rule!r}")
    return int(np.argmax(scores))


# ---------------------------------------------------------------- cells -> sheets

def shared_palette(groups: list[list[np.ndarray]], colours: int) -> list[list[np.ndarray]]:
    """Quantize every cell of the character with one palette so nothing shimmers between frames or actions."""
    cells = [cell for group in groups for cell in group]
    strip = np.concatenate(cells, axis=1)
    opaque = strip[..., 3] > 0
    flat = Image.fromarray(strip[..., :3] * opaque[..., None].astype(np.uint8), "RGB")
    reduced = np.asarray(flat.quantize(colours, method=Image.MEDIANCUT, dither=Image.NONE).convert("RGB"))
    binary_alpha = np.where(strip[..., 3] >= 128, 255, 0).astype(np.uint8)
    strip = np.dstack([reduced, binary_alpha])
    solid = strip[..., 3] == 255
    padded = np.pad(solid, 1)
    # Fill isolated 1px interior pinholes inside limbs/torso before drawing the 1px dark outline.
    pinhole = ~solid & padded[:-2, 1:-1] & padded[2:, 1:-1] & padded[1:-1, :-2] & padded[1:-1, 2:]
    if pinhole.any():
        above_rgb = np.vstack([strip[:1, :, :3], strip[:-1, :, :3]])
        strip[pinhole, :3] = above_rgb[pinhole]
        strip[pinhole, 3] = 255
        solid = strip[..., 3] == 255
        padded = np.pad(solid, 1)
    near = padded[:-2, 1:-1] | padded[2:, 1:-1] | padded[1:-1, :-2] | padded[1:-1, 2:]
    strip[near & ~solid] = (*OUTLINE, 255)
    strip[strip[..., 3] == 0, :3] = 0
    out, cursor = [], 0
    for group in groups:
        out.append([strip[:, (cursor + index) * CELL_W:(cursor + index + 1) * CELL_W] for index in range(len(group))])
        cursor += len(group)
    return out


def muzzle_of(cell: np.ndarray, foot: tuple[int, int] = FOOT) -> list[int]:
    """Front tip of a shouldered weapon: the furthest forward pixel between chest and eye height."""
    band = cell[foot[1] - 62:foot[1] - 38, :, 3] > 0
    ys, xs = np.nonzero(band)
    if not len(xs):
        return [foot[0] + 20, foot[1] - 50]
    tip = int(xs.max())
    return [tip, int(np.median(ys[xs == tip])) + foot[1] - 62]


def fit_cell(cells: list[np.ndarray]) -> tuple[int, int, tuple[int, int], list[str]]:
    """(width, height, foot, clipped) of the sheet cell that holds every one of these working
    cells' pixels with the feet on one spot. It grows from MIN_CELL in steps of 8 pixels. `clipped`
    lists the sides on which something still reaches the edge of the working cell itself."""
    least = (MIN_FOOT[0], MIN_CELL[0] - MIN_FOOT[0], MIN_FOOT[1])
    back, front, up = least
    clipped: set[str] = set()
    for cell in cells:
        solid = cell[..., 3] > 0
        columns, rows = np.nonzero(solid.any(0))[0], np.nonzero(solid.any(1))[0]
        if not len(columns):
            continue
        back = max(back, FOOT[0] - int(columns.min()) + 1)
        front = max(front, int(columns.max()) - FOOT[0] + 2)
        up = max(up, FOOT[1] - int(rows.min()) + 1)
        clipped |= {side for side, at_edge in (
            ("back", columns.min() == 0), ("front", columns.max() == CELL_W - 1), ("top", rows.min() == 0)) if at_edge}
    back, front, up = (floor + -(-(value - floor) // 8) * 8 for value, floor in zip((back, front, up), least))
    back, front, up = min(back, FOOT[0]), min(front, CELL_W - FOOT[0]), min(up, FOOT[1])
    return back + front, up + MIN_CELL[1] - MIN_FOOT[1], (back, up), sorted(clipped)


def reach_of(cell: np.ndarray, foot: tuple[int, int]) -> int:
    """How far ahead of the feet the sprite reaches in this frame: the tip of a blade, a muzzle."""
    columns = np.nonzero((cell[..., 3] > 0).any(0))[0]
    return int(columns.max()) - foot[0] if len(columns) else 0


def _resample(cells: list, count: int) -> list:
    return cells if len(cells) == count else [cells[int(index * len(cells) / count)] for index in range(count)]


def _v2_canvas(cells: list[np.ndarray]) -> tuple[tuple[int, int], tuple[int, int]]:
    """Standard 96×96, or 128×96 when a 75px-tall sprite would leave the cell."""
    limit = sprite_finish.STD_CELL[0] - 2
    for cell in cells:
        solid = cell[..., 3] > 0
        ys, xs = np.nonzero(solid)
        if not len(xs):
            continue
        height = int(ys.max() - ys.min() + 1)
        width = int(xs.max() - xs.min() + 1)
        if height and width * sprite_finish.TARGET_BODY_H / height > limit:
            return sprite_finish.WIDE_CELL, sprite_finish.WIDE_FOOT
    return sprite_finish.STD_CELL, sprite_finish.STD_FOOT


def _marker_rgb_of(spec: dict, entry: dict | None) -> tuple[int, int, int]:
    raw = entry.get("marker_rgb") if isinstance(entry, dict) else None
    if raw is None and isinstance(spec, dict):
        raw = spec.get("marker_rgb")
    if isinstance(raw, (list, tuple)) and len(raw) >= 3:
        try:
            return int(raw[0]), int(raw[1]), int(raw[2])
        except (TypeError, ValueError):
            pass
    appearance = ""
    if isinstance(spec, dict):
        appearance = str(spec.get("appearance") or "")
        reference = spec.get("reference")
        if not appearance and isinstance(reference, dict):
            appearance = str(reference.get("appearance") or reference.get("prompt") or "")
    _name, rgb = sprite_finish.choose_marker_color(appearance)
    return rgb


def _spec_marker(spec: dict, sheet_name: str, action: str, row: dict) -> tuple[int, int, int]:
    if isinstance(row, dict) and row.get("marker_rgb") is not None:
        return _marker_rgb_of(spec, row)
    sheet = (spec.get("sheets") or {}).get(sheet_name) if isinstance(spec, dict) else None
    entry = sheet.get(action) if isinstance(sheet, dict) else None
    return _marker_rgb_of(spec, entry if isinstance(entry, dict) else None)


def _plant_traced(cell: np.ndarray, canvas, foot, marker_rgb=None):
    """Normalize one traced cell. Grip sheets are measured, then the cube is erased."""
    source = np.asarray(cell)
    grip_xy = None
    if marker_rgb is not None:
        source, found = sprite_finish.detect_and_erase_marker(source, marker_rgb)
        if found is None:
            planted, _info = sprite_finish.normalize_cell(source, cell=canvas, foot=foot, outline_rgb=OUTLINE)
            return planted, None
        grip_xy = found
    planted, info = sprite_finish.normalize_cell(
        source, cell=canvas, foot=foot, outline_rgb=OUTLINE, grip_xy=grip_xy,
    )
    return planted, info.get("grip")


def _leading_point(cell: np.ndarray) -> list[int] | None:
    mask = cell[..., 3] == 255
    if not mask.any():
        return None
    ys = np.nonzero(mask)[0]
    top, bottom = int(ys.min()), int(ys.max())
    span = max(1, bottom - top + 1)
    y0 = top + int(span * 0.28)
    y1 = top + int(span * 0.62)
    band_y, band_x = np.nonzero(mask[y0:y1 + 1])
    origin = y0
    if not len(band_x):
        band_y, band_x = np.nonzero(mask)
        origin = 0
    if not len(band_x):
        return None
    tip = int(band_x.max())
    rows = band_y[band_x >= tip - 1]
    return [tip, int(origin + float(np.median(rows)))]


def _off_point(cell: np.ndarray, hand: list[int] | None) -> list[int] | None:
    if hand is None:
        return None
    x, y = int(hand[0]), int(hand[1])
    height, width = cell.shape[:2]
    for step in range(2, 9):
        px = x - step
        if 0 <= px < width and 0 <= y < height and cell[y, px, 3] == 255:
            return [px, y]
    return [x, y]


def _null_constant_hands(hands_by_action: dict[str, tuple[list, list]]) -> None:
    points = []
    for hands, _offs in hands_by_action.values():
        for point in hands:
            if isinstance(point, (list, tuple)) and len(point) == 2 and point[0] is not None:
                points.append((int(point[0]), int(point[1])))
    if len(points) < 2 or len(set(points)) != 1:
        return
    for action, (hands, offs) in hands_by_action.items():
        hands_by_action[action] = ([None] * len(hands), [None] * len(offs))


def write_contract_v2(folder: Path, spec: dict, plain: dict, sheets: dict, actions_in_order: list[str]) -> dict:
    """Plant traced frames on the shared v2 cell and write ``character.json``.

    ``grip_chest`` and ``grip_forward`` sheets are measured with
    ``detect_and_erase_marker``. Hand anchors are the leading edge of each frame.
    A missing marker is stored as null — it is never replaced with ``foot + (9, -38)``.
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "variants").mkdir(parents=True, exist_ok=True)
    pool = [cell for row in plain.values() for cell in row.get("cells") or []]
    canvas, foot = _v2_canvas(pool)
    cell_w, cell_h = int(canvas[0]), int(canvas[1])
    foot_xy = (int(foot[0]), int(foot[1]))
    columns = max(len(row["cells"]) for row in plain.values())
    grip_anchors: dict = {}
    normalized: dict[str, list[np.ndarray]] = {}
    planted_sheets: dict[tuple[str, str], list[np.ndarray]] = {}

    for sheet_name, rows in sheets.items():
        image = np.zeros((len(actions_in_order) * cell_h, columns * cell_w, 4), dtype=np.uint8)
        if sheet_name in sprite_finish.GRIP_VARIANTS:
            grip_anchors[sheet_name] = {}
        for row_index, action in enumerate(actions_in_order):
            source_row = (rows.get(action) if sheet_name != "base" else plain[action]) or plain[action]
            count = len(plain[action]["cells"])
            cells = _resample(source_row["cells"], count)
            measure = sheet_name in sprite_finish.GRIP_VARIANTS and action in rows
            marker = _spec_marker(spec, sheet_name, action, source_row) if measure else None
            planted_row = []
            grips = []
            for cell in cells:
                planted, grip = _plant_traced(cell, canvas, foot_xy, marker if measure else None)
                planted_row.append(planted)
                if measure:
                    grips.append(None if grip is None else [int(grip[0]), int(grip[1])])
            planted_sheets[(sheet_name, action)] = planted_row
            if sheet_name == "base":
                normalized[action] = planted_row
            elif action not in normalized:
                normalized.setdefault(action, planted_row)
            for index, planted in enumerate(planted_row):
                image[row_index * cell_h:(row_index + 1) * cell_h, index * cell_w:(index + 1) * cell_w] = planted
            if measure:
                payload = [None if point is None else [int(point[0]), int(point[1])] for point in grips]
                grip_anchors[sheet_name][action] = {
                    direction: json.loads(json.dumps(payload)) for direction in ("front", "side", "back")
                }
        target = folder / "sheet.png" if sheet_name == "base" else folder / "variants" / f"{sheet_name}.png"
        Image.fromarray(image, "RGBA").save(target)

    if "base" in sheets:
        for action in actions_in_order:
            normalized[action] = normalized.get(action) or []
    hands_by_action = {}
    for action in actions_in_order:
        cells = normalized.get(action) or []
        hands = [_leading_point(cell) for cell in cells]
        offs = [_off_point(cell, hand) for cell, hand in zip(cells, hands)]
        hands_by_action[action] = (hands, offs)
    _null_constant_hands(hands_by_action)

    doc_actions = {}
    for row_index, action in enumerate(actions_in_order):
        row = plain[action]
        cells = normalized.get(action) or row["cells"]
        count = len(cells)
        hands, offs = hands_by_action.get(action, ([None] * count, [None] * count))
        view = {"row": row_index, "hand": hands, "offhand": offs}
        armed = [(name, rows[action]) for name, rows in sheets.items() if name != "base" and action in rows]
        aimed = next((other for _, other in armed if other.get("muzzle")), None)
        if row.get("muzzle"):
            view["muzzle"] = [muzzle_of(cell, foot_xy) for cell in cells]
        elif aimed:
            aimed_name = next(name for name, other in armed if other is aimed)
            aimed_cells = planted_sheets.get((aimed_name, action)) or aimed["cells"]
            view["muzzle"] = _resample([muzzle_of(cell, foot_xy) for cell in aimed_cells], count)
        entry = {"frames": count, "fps": row["fps"], "loop": row["loop"],
                 "directions": {"front": dict(view), "side": dict(view), "back": dict(view)},
                 "grounded_frames": list(range(count))}
        if "stride_px" in row:
            entry["stride_px"] = row["stride_px"]
            strides = {name: round(other["stride_px"] * len(other["cells"]) / count, 2)
                       for name, other in armed if "stride_px" in other and other is not row}
            if strides:
                entry["variant_stride_px"] = strides
        if "end_shift_px" in row:
            entry["end_shift_px"] = row["end_shift_px"]
        if row.get("contact_rule"):
            entry["contact"] = contact_frame(cells, row["contact_rule"])
            entry["reach_px"] = reach_of(cells[entry["contact"]], foot_xy)
        doc_actions[action] = entry

    variants = [name for name in sheets if name != "base"]
    meta_in = dict(spec.get("meta") or {})
    meta_in.setdefault("art_family", "pixel_v3")
    natural = spec.get("natural_weapons") or []
    if isinstance(natural, str):
        natural = [natural] if natural.strip() else []
    doc = {
        "char_id": spec["char_id"],
        **meta_in,
        "schema_version": sprite_finish.SCHEMA_VERSION,
        "provider": "fal",
        "cell": [cell_w, cell_h],
        "foot": [foot_xy[0], foot_xy[1]],
        "shadow_w": 18,
        "height_px": BODY_H,
        "body_height_px": BODY_H,
        "style_tier": "traced_v1",
        "actions": doc_actions,
        "variants": variants,
    }
    if grip_anchors:
        doc["grip_anchors"] = grip_anchors
    if natural:
        doc["natural_weapons"] = [str(item) for item in natural if str(item).strip()]
    if variants:
        guns = [name for name in variants if any(row.get("muzzle") for row in sheets[name].values())]
        doc["muzzle_prop"] = spec.get("muzzle_prop") or (guns[0] if guns else variants[0])
        doc["variant_actions"] = {name: sorted(sheets[name]) or sorted(sheets.get("base") or plain) for name in variants}
    if spec.get("always_holds"):
        doc["always_holds"] = spec["always_holds"]
    (folder / "character.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    report = character_contract.validate(folder)
    if report["errors"]:
        print("character contract: " + "; ".join(str(item) for item in report["errors"]), file=sys.stderr)
    doc["contract_ok"] = bool(report["contract_ok"])
    return doc


def build(spec_path: Path, review: Path | None = None) -> Path:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    char_id = spec["char_id"]
    clips_dir = CACHE / char_id
    ffmpeg = find_ffmpeg()
    loaded: dict[tuple, Clip] = {}

    # A clip any gun action is cut from has gunfire in it, whichever action is being cut.
    fired = {entry["clip"] for actions in spec["sheets"].values() for entry in actions.values()
             if entry.get("muzzle") and entry.get("clip")}

    def clip_for(entry: dict) -> Clip:
        key = (entry["clip"], bool(entry.get("static")), int(entry.get("every", 1)))
        if key not in loaded:
            loaded[key] = Clip(clips_dir / entry["clip"], ffmpeg, static=key[1], every=key[2],
                               gun=entry["clip"] in fired)
        return loaded[key]

    sheets: dict[str, dict[str, dict]] = {}
    for sheet_name, actions in spec["sheets"].items():
        rows = {}
        for action, entry in actions.items():
            try:
                if entry.get("still"):
                    # A held pose drawn as one picture (make_character) instead of filmed.
                    rows[action] = still_row(clips_dir / entry["start"], clips_dir / entry["still"], entry)
                else:
                    rows[action] = cut_action(clip_for(entry), entry)
            except ClipError as exc:
                if not entry.get("optional"):
                    raise SystemExit(f"{char_id}: {sheet_name}/{action} from {entry['clip']}: {exc}")
                print(f"skipped {sheet_name}/{action}: {exc}", file=sys.stderr)
        sheets[sheet_name] = rows

    order = [(sheet_name, action) for sheet_name, rows in sheets.items() for action in rows]
    reduced = shared_palette([sheets[s][a]["cells"] for s, a in order], int(spec.get("colours", 32)))
    # Every sheet of the character gets one cell, cut out of the working cell around the feet.
    cell_w, cell_h, foot, clipped = fit_cell([cell for cells in reduced for cell in cells])
    if clipped:
        print(f"{char_id}: something still reaches the {', '.join(clipped)} edge of the working cell", file=sys.stderr)
    left, upper = FOOT[0] - foot[0], FOOT[1] - foot[1]
    for (sheet_name, action), cells in zip(order, reduced):
        sheets[sheet_name][action]["cells"] = [cell[upper:upper + cell_h, left:left + cell_w] for cell in cells]

    # The plain sheet has a row for every action of the character. An action that only an armed
    # sheet draws (a slash, an aimed rifle) borrows that sheet's cells for its row.
    plain: dict[str, dict] = dict(sheets["base"])
    for sheet_name, rows in sheets.items():
        for action, row in rows.items():
            plain.setdefault(action, row)
    # The player gives a weapon sheet the plain action's frame count and rate. When the plain
    # gait is one whose pace had to be corrected (the clip shuffled or crawled) and a weapon
    # sheet has the same gait at a natural pace, the plain row takes that one's timing instead,
    # so the good cycle is shown as filmed.
    for action, row in list(plain.items()):
        if not row.get("pace_corrected"):
            continue
        steady = next((rows[action] for name, rows in sheets.items() if name != "base" and action in rows
                       and "stride_px" in rows[action] and not rows[action].get("pace_corrected")), None)
        if steady is not None:
            count = len(steady["cells"])
            plain[action] = sheets["base"][action] = {
                **row, "cells": _resample(row["cells"], count), "fps": steady["fps"], "pace_corrected": False,
                "stride_px": round(row["stride_px"] * len(row["cells"]) / count, 2)}
    actions_in_order = list(plain)
    folder = LIBRARY / char_id
    doc = write_contract_v2(folder, spec, plain, sheets, actions_in_order)
    doc_actions = doc["actions"]
    sheet = Image.open(folder / "sheet.png").convert("RGBA")
    colours = sorted({pixel[:3] for pixel in sheet.getdata() if pixel[3]})
    (folder / "palette.json").write_text(json.dumps(
        {"name": char_id, "colors": ["#%02x%02x%02x" % colour for colour in colours]}, indent=1) + "\n",
        encoding="utf-8")
    (folder / "source.json").write_text(json.dumps({
        "origin": "traced_from_generated_video",
        "provider": "fal",
        "source_url": "godot_pixel/asset_pipeline/gen_traced_character.py",
        "spec": spec_path.resolve().relative_to(ROOT).as_posix(),
        "reference": spec.get("reference", {}),
        "license": "generated_internal",
    }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if review:
        review_sheet(folder, review)
    summary = {action: [entry["frames"], entry["fps"]]
               + [entry[key] for key in ("stride_px", "contact", "end_shift_px") if key in entry]
               for action, entry in doc_actions.items()}
    print(json.dumps({"char_id": char_id, "actions": summary, "variants": doc["variants"]}, ensure_ascii=False))
    return folder


def review_sheet(folder: Path, out: Path) -> None:
    """Every sheet of the character on a grey board, one under the other, for a human to look over."""
    names = [folder / "sheet.png"] + sorted((folder / "variants").glob("*.png"))
    images = [Image.open(path).convert("RGBA") for path in names]
    board = Image.new("RGB", (max(image.width for image in images), sum(image.height + 6 for image in images)),
                      (96, 100, 116))
    y = 0
    for image in images:
        board.paste(image, (0, y), image)
        y += image.height + 6
    out.parent.mkdir(parents=True, exist_ok=True)
    board.save(out)


def probe(path: Path, static: bool, gun: bool = False) -> None:
    """Print what every pick rule would take from one clip."""
    clip = Clip(path, find_ffmpeg(), static=static, gun=gun)
    report: dict = {"frames": len(clip.cells), "fps": clip.source_fps, "problems": clip.problems()}
    if gun:
        report["gunfire"] = [int(round(float(value))) for value in clip.fire]
    if static:
        for rule in ("rest", "burst", "flinch", "recover", "collapse", "settled", "dip", "after_dip", "raise", "aim", "fire"):
            try:
                report[rule] = list(clip.pick(rule, {}))
            except ClipError as exc:
                report[rule] = f"- {exc}"
    else:
        for gait, steps in GAIT_STEP_S.items():
            low, high = steps["search"]
            try:
                first, last, stride, step = clip.gait_cycle(max(2, round(low * clip.source_fps)),
                                                            max(3, round(high * clip.source_fps)))
                report[gait] = {"cycle": [first, last], "stride_px": round(stride, 2), "step_frames": step,
                                "step_s": round(step / clip.source_fps, 2)}
            except ClipError as exc:
                report[gait] = f"- {exc}"
    print(json.dumps(report, ensure_ascii=False))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("spec", type=Path, nargs="?")
    parser.add_argument("--review", type=Path)
    parser.add_argument("--probe", type=Path, help="print the automatic frame picks for one clip")
    parser.add_argument("--moving", action="store_true", help="with --probe: the clip is a walk or run")
    parser.add_argument("--gun", action="store_true", help="with --probe: a gun is fired in the clip")
    args = parser.parse_args()
    if args.probe:
        probe(args.probe, static=not args.moving, gun=args.gun)
    elif args.spec:
        build(args.spec, args.review)
    else:
        parser.error("give a spec or --probe")


if __name__ == "__main__":
    main()
