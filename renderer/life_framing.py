"""Detect baked-in plate mattes before the portrait composition scales the pixels."""

from pathlib import Path

import numpy as np
from PIL import Image, ImageOps


def _matte_depth(dark: np.ndarray, visible: np.ndarray) -> int:
    depth, span = dark.shape
    middle_x = slice(span // 5, span - span // 5)
    middle = dark[:, middle_x]
    coverage = middle.mean(axis=1)
    boundary = int(np.argmax(coverage < .98))
    if not max(2, round(depth * .012)) <= boundary <= depth * .44:
        return 0
    # A dark subject can touch the edge. Only trim a continuous band with a
    # clear luminance/alpha step into the picture.
    inside = coverage[boundary:boundary + max(3, round(depth * .028))]
    before = visible[max(0, boundary - 3):boundary, middle_x]
    after = visible[boundary:boundary + 3, middle_x]
    jump = float(np.median(after) - np.median(before))
    return boundary if float(inside.mean()) <= .65 and jump >= 15 else 0


def inspect_life_plate(path: Path) -> dict[str, int] | None:
    try:
        with Image.open(path) as raw:
            picture = ImageOps.exif_transpose(raw)
            width, height = picture.size
            picture.thumbnail((512, 512), Image.Resampling.NEAREST)
            rgba = np.array(picture.convert('RGBA'))
    except OSError:
        return None

    peak = rgba[:, :, :3].max(axis=2)
    alpha = rgba[:, :, 3]
    dark = (peak <= 23) | (alpha <= 12)
    visible = peak.astype(np.float32) * (alpha.astype(np.float32) / 255)
    sample_h, sample_w = dark.shape

    def inset(depth: int, source_size: int, sample_size: int) -> int:
        return round((depth + .5) * source_size / sample_size) if depth else 0

    left = inset(_matte_depth(dark.T, visible.T), width, sample_w)
    right = width - inset(_matte_depth(dark.T[::-1], visible.T[::-1]), width, sample_w)
    top = inset(_matte_depth(dark, visible), height, sample_h)
    bottom = height - inset(_matte_depth(dark[::-1], visible[::-1]), height, sample_h)
    if right - left < width * .20 or bottom - top < height * .20:
        left, top, right, bottom = 0, 0, width, height
    return dict(width=width, height=height, left=left, top=top, right=right, bottom=bottom)


def align_life_plate_pair(before: dict[str, int], after: dict[str, int]) -> tuple[dict[str, int], dict[str, int]]:
    """A marked state pair can share one crop when its source framing matches."""
    if (before['width'], before['height']) != (after['width'], after['height']):
        return before, after

    for edge, dimension in [('left', 'width'), ('right', 'width'), ('top', 'height'), ('bottom', 'height')]:
        if abs(before[edge] - after[edge]) > max(3, round(before[dimension] * .02)):
            return before, after

    shared = dict(before, left=max(before['left'], after['left']), top=max(before['top'], after['top']),
                  right=min(before['right'], after['right']), bottom=min(before['bottom'], after['bottom']))
    return shared, shared
