#!/usr/bin/env python3
"""Pixel characters traced from action clips, the way rotoscoped game sprites are made.

    python asset_pipeline/gen_traced_character.py asset_pipeline/traced/<char_id>.json [--review PNG]

A character spec names one clip per action. Every clip shows the same person on a flat backdrop,
starts from the same standing reference image and is filmed side-on. For each clip this keys out
the backdrop, lines every frame up on the feet and torso, shrinks it to the 64x96 sprite cell, and
then gives the whole character one shared palette and a dark outline. Walk and run clips are cut
to one gait cycle and their ground speed is measured so feet do not slide.

Output: library/characters/<char_id>/sheet.png, variants/<prop>.png for the armed sheet,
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
from PIL import Image, ImageFilter

PIPELINE = Path(__file__).resolve().parent
ROOT = PIPELINE.parent
sys.path.insert(0, str(ROOT))

from render_night_stop import find_ffmpeg  # noqa: E402

LIBRARY = ROOT / "library" / "characters"
CACHE = PIPELINE / ".cache" / "traced"
CELL_W, CELL_H = 112, 96      # wide enough for a body on the ground or a levelled rifle
FOOT = (56, 92)
BODY_H = 75
OUTLINE = (24, 18, 30)
KEY_DISTANCE = 70.0       # how far from the backdrop colour a pixel must be to count as the actor
FILM_FPS = 24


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


def matte(frame: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(mask, colour): the actor's pixels, with the backdrop's tint taken back out of his edges."""
    backdrop = backdrop_of(frame)
    distance = np.sqrt(((frame - backdrop) ** 2).sum(-1))
    mask = Image.fromarray(((distance > KEY_DISTANCE) * 255).astype(np.uint8))
    mask = mask.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))
    solid = np.asarray(mask) > 127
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
    return solid, colour


class Clip:
    """One action clip reduced to sprite cells (RGBA uint8, before palette and outline)."""

    def __init__(self, path: Path, ffmpeg: str, *, static: bool, every: int = 1) -> None:
        raw = read_frames(path, ffmpeg)
        if not raw:
            raise SystemExit(f"{path}: no frames")
        frames = distinct_frames(raw)
        real_fps = FILM_FPS * len(frames) / len(raw)     # distinct pictures per second of clip time
        mattes = [matte(frame) for frame in frames]
        boxes = []
        for mask, _ in mattes:
            ys, xs = np.nonzero(mask)
            boxes.append((int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())))
        # Frame 0 is the standing reference image: it fixes the scale and the floor for the clip.
        standing = float(boxes[0][3] - boxes[0][1] + 1)
        ground = float(boxes[0][3])
        scale = BODY_H / standing
        top = int(ground - standing)
        centres = []
        for (mask, _), box in zip(mattes, boxes):
            band = mask[top + int(standing * 0.30): top + int(standing * 0.52)]
            xs = np.nonzero(band.any(0))[0]
            centres.append((xs.min() + xs.max()) / 2.0 if len(xs) else (box[0] + box[2]) / 2.0)
        centres = np.asarray(centres, dtype=np.float32)
        if static:
            anchors = np.full_like(centres, centres[0])
        else:
            anchors = np.convolve(np.pad(centres, 2, mode="edge"), np.ones(5, dtype=np.float32) / 5.0, mode="valid")
        src_w, src_h = CELL_W / scale, CELL_H / scale
        # The strip of silhouette that touches the floor, per frame, in source pixels from the body
        # anchor. A planted foot stands still on the ground, so in these body-relative strips it
        # slides back at exactly the speed the body moves forward.
        low, high = int(ground - standing * 0.035), int(ground + standing * 0.012) + 1
        reach = int(src_w / 2)
        self.scale = scale
        self.contact: list[np.ndarray] = []
        for (mask, _), anchor in list(zip(mattes, anchors))[::max(1, every)]:
            strip = np.zeros(2 * reach, dtype=np.float32)
            columns = mask[low:high].sum(0).astype(np.float32)
            start = int(round(anchor)) - reach
            for offset in range(2 * reach):
                if 0 <= start + offset < len(columns):
                    strip[offset] = columns[start + offset]
            self.contact.append(strip)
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

    def gait_cycle(self, shortest: int, longest: int) -> tuple[int, int, float]:
        """(first, last, stride px per sprite frame) of one full stride cycle: a left and a right step.

        shortest..longest is how many frames ONE step may take. Seen from the side the two steps
        look alike, so the best-matching period is a single step; the cycle is two of them.
        """
        legs = [np.asarray(Image.fromarray(cell[44:]).convert("RGBA").resize((16, 13), Image.BOX)).astype(np.float32)
                for cell in self.cells]

        def mismatch(a: int, b: int) -> float:
            return float(np.abs(legs[a] - legs[b]).mean() + np.abs(legs[a + 1] - legs[b + 1]).mean())

        count = len(self.cells)
        begin = min(6, max(0, count - 2 * longest - 3))     # skip the first step out of the stand
        # Frames a few apart always look alike, so the step is not the best match overall: it is
        # the best match after the legs have first moved well away from where they started.
        curve = {period: float(np.mean([mismatch(i, i + period) for i in range(begin, count - period - 1)]))
                 for period in range(1, longest + 1)}
        far = 0.7 * max(curve.values())
        apart = next((period for period in range(1, longest + 1) if curve[period] >= far), shortest)
        step = min(range(max(shortest, apart), longest + 1), key=curve.get)
        best = None
        for first in range(begin, count - 2 * step - 3):
            for length in (2 * step - 1, 2 * step, 2 * step + 1):
                if first + length + 1 >= count:
                    continue
                score = mismatch(first, first + length)
                if best is None or score < best[0]:
                    best = (score, first, first + length)
        if best is None:
            raise SystemExit("clip is too short to hold a full stride cycle")
        _, first, last = best
        # How far the floor-contact strip slides back per frame: the shift that best lines one
        # frame's strip up with the next. The median over the cycle ignores lift-offs and landings.
        # Measured across a few frames at a time so a slow slide is more than a pixel or two.
        lag = max(1, round(step / 5))
        most = int(6.0 * lag / self.scale)
        shifts = []
        for index in range(first, last):
            if index + lag >= count:
                break
            a, b = self.contact[index], self.contact[index + lag]
            if a.sum() < 4 or b.sum() < 4:
                continue
            scores = [float((a[shift:] * b[:len(b) - shift]).sum()) for shift in range(0, most)]
            shifts.append(int(np.argmax(scores)) / lag)
        if len(shifts) < (last - first) // 2:
            raise SystemExit("could not follow a planted foot in the gait cycle")
        return first, last, float(np.median(shifts)) * self.scale


# ---------------------------------------------------------------- cells -> sheets

def shared_palette(groups: list[list[np.ndarray]], colours: int) -> list[list[np.ndarray]]:
    """Quantize every cell of the character with one palette so nothing shimmers between frames or actions."""
    cells = [cell for group in groups for cell in group]
    strip = np.concatenate(cells, axis=1)
    opaque = strip[..., 3] > 0
    flat = Image.fromarray(strip[..., :3] * opaque[..., None].astype(np.uint8), "RGB")
    reduced = np.asarray(flat.quantize(colours, method=Image.MEDIANCUT, dither=Image.NONE).convert("RGB"))
    strip = np.dstack([reduced, strip[..., 3]])
    solid = strip[..., 3] > 0
    padded = np.pad(solid, 1)
    near = padded[:-2, 1:-1] | padded[2:, 1:-1] | padded[1:-1, :-2] | padded[1:-1, 2:]
    strip[near & ~solid] = (*OUTLINE, 255)
    out, cursor = [], 0
    for group in groups:
        out.append([strip[:, (cursor + index) * CELL_W:(cursor + index + 1) * CELL_W] for index in range(len(group))])
        cursor += len(group)
    return out


def muzzle_of(cell: np.ndarray) -> list[int]:
    """Front tip of a shouldered weapon: the furthest forward pixel between chest and eye height."""
    band = cell[FOOT[1] - 62:FOOT[1] - 38, :, 3] > 0
    ys, xs = np.nonzero(band)
    if not len(xs):
        return [FOOT[0] + 20, FOOT[1] - 50]
    tip = int(xs.max())
    return [tip, int(np.median(ys[xs == tip])) + FOOT[1] - 62]


def build(spec_path: Path, review: Path | None = None) -> Path:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    char_id = spec["char_id"]
    clips_dir = CACHE / char_id
    ffmpeg = find_ffmpeg()
    loaded: dict[tuple, Clip] = {}

    def clip_for(entry: dict) -> Clip:
        key = (entry["clip"], bool(entry.get("static")), int(entry.get("every", 1)))
        if key not in loaded:
            loaded[key] = Clip(clips_dir / entry["clip"], ffmpeg, static=key[1], every=key[2])
        return loaded[key]

    sheets: dict[str, dict[str, dict]] = {}
    for sheet_name, actions in spec["sheets"].items():
        rows = {}
        for action, entry in actions.items():
            clip = clip_for(entry)
            meta = {"fps": float(entry.get("fps", clip.source_fps)), "loop": bool(entry.get("loop", False))}
            if entry.get("cycle"):
                first, last, stride = clip.gait_cycle(*entry["cycle"])
                meta.update(loop=True, stride_px=round(stride, 2))
            else:
                first, last = entry.get("frames", [0, len(clip.cells)])
                last = min(last, len(clip.cells))
                if "stride_px" in entry:
                    meta["stride_px"] = entry["stride_px"]
            cells = clip.cells[first:last]
            if entry.get("reverse"):
                cells = cells[::-1]
            rows[action] = {"cells": cells, **meta, "muzzle": bool(entry.get("muzzle"))}
        sheets[sheet_name] = rows

    order = [(sheet_name, action) for sheet_name, rows in sheets.items() for action in rows]
    reduced = shared_palette([sheets[s][a]["cells"] for s, a in order], int(spec.get("colours", 32)))
    for (sheet_name, action), cells in zip(order, reduced):
        sheets[sheet_name][action]["cells"] = cells

    folder = LIBRARY / char_id
    (folder / "variants").mkdir(parents=True, exist_ok=True)
    base_actions = list(sheets["base"])
    columns = max(len(row["cells"]) for rows in sheets.values() for row in rows.values())
    doc_actions = {}
    for sheet_name, rows in sheets.items():
        # A variant sheet has the base sheet's rows; an action it does not redraw keeps the base cells.
        image = np.zeros((len(base_actions) * CELL_H, columns * CELL_W, 4), dtype=np.uint8)
        for row_index, action in enumerate(base_actions):
            base_count = len(sheets["base"][action]["cells"])
            cells = (rows.get(action) or sheets["base"][action])["cells"]
            if len(cells) != base_count:
                # The player times a variant by the base action, so it gets the same number of frames.
                cells = [cells[int(index * len(cells) / base_count)] for index in range(base_count)]
            for index, cell in enumerate(cells):
                image[row_index * CELL_H:(row_index + 1) * CELL_H, index * CELL_W:(index + 1) * CELL_W] = cell
        target = folder / "sheet.png" if sheet_name == "base" else folder / "variants" / f"{sheet_name}.png"
        Image.fromarray(image, "RGBA").save(target)
    for row_index, action in enumerate(base_actions):
        row = sheets["base"][action]
        count = len(row["cells"])
        view = {"row": row_index, "hand": [[FOOT[0] + 9, FOOT[1] - 38]] * count,
                "offhand": [[FOOT[0] + 4, FOOT[1] - 40]] * count}
        armed = next((rows[action] for name, rows in sheets.items() if name != "base" and action in rows), None)
        if row["muzzle"]:
            view["muzzle"] = [muzzle_of(cell) for cell in row["cells"]]
        elif armed and armed["muzzle"]:
            tips = [muzzle_of(cell) for cell in armed["cells"]]
            view["muzzle"] = [tips[int(index * len(tips) / count)] for index in range(count)]
        entry = {"frames": count, "fps": row["fps"], "loop": row["loop"],
                 "directions": {"front": dict(view), "side": dict(view), "back": dict(view)},
                 "grounded_frames": list(range(count))}
        if "stride_px" in row:
            entry["stride_px"] = row["stride_px"]
        doc_actions[action] = entry

    doc = {"schema_version": 1, "char_id": char_id, **spec.get("meta", {}),
           "cell": [CELL_W, CELL_H], "foot": list(FOOT), "shadow_w": 18,
           "height_px": BODY_H, "body_height_px": BODY_H, "style_tier": "traced_v1",
           "actions": doc_actions, "variants": [name for name in sheets if name != "base"]}
    if doc["variants"]:
        doc["muzzle_prop"] = doc["variants"][0]
    (folder / "character.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    sheet = Image.open(folder / "sheet.png").convert("RGBA")
    colours = sorted({pixel[:3] for pixel in sheet.getdata() if pixel[3]})
    (folder / "palette.json").write_text(json.dumps(
        {"name": char_id, "colors": ["#%02x%02x%02x" % colour for colour in colours]}, indent=1) + "\n",
        encoding="utf-8")
    (folder / "source.json").write_text(json.dumps({
        "origin": "traced_from_generated_video",
        "source_url": "godot_pixel/asset_pipeline/gen_traced_character.py",
        "spec": spec_path.resolve().relative_to(ROOT).as_posix(),
        "reference": spec.get("reference", {}),
        "license": "generated_internal",
    }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if review:
        image = Image.open(folder / "sheet.png").convert("RGBA")
        board = Image.new("RGB", image.size, (96, 100, 116))
        board.paste(image, (0, 0), image)
        board.save(review)
    summary = {action: (entry["frames"], entry["fps"], entry.get("stride_px")) for action, entry in doc_actions.items()}
    print(json.dumps({"char_id": char_id, "actions": summary, "variants": doc["variants"]}, ensure_ascii=False))
    return folder


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("spec", type=Path)
    parser.add_argument("--review", type=Path)
    args = parser.parse_args()
    build(args.spec, args.review)


if __name__ == "__main__":
    main()
