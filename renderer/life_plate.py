"""Remove the provider corner mark from a life-film plate before it is shown.

Kolors and DashScope paint a small light ``AI生成`` chip into the bottom-right
after the prompt has already forbidden watermarks. The Remotion life shot
displays that plate full-bleed, so the chip survives onto every frame unless
it is covered here. The detector only accepts a short, low-chroma word sitting
on the corner. A clean plate, a red lamp, or a large bright region is left
alone.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter


def cover_life_provider_mark(rgb: np.ndarray) -> np.ndarray | None:
    """Return a copy with the corner word painted out, or None when no word is there."""
    if rgb.ndim != 3 or rgb.shape[2] < 3:
        return None
    image = np.ascontiguousarray(rgb[:, :, :3])
    height, width = image.shape[:2]
    if height < 48 or width < 48:
        return None
    win_w = min(width, max(72, round(width * 0.22)))
    win_h = min(height // 2, max(28, round(height * 0.16)))
    origin_y, origin_x = height - win_h, width - win_w
    window = image[origin_y:, origin_x:]
    channels = window.astype(np.int16)
    chroma = channels.max(axis=2) - channels.min(axis=2)
    luma = channels.mean(axis=2)
    blur = np.asarray(
        Image.fromarray(np.clip(luma, 0, 255).astype(np.uint8)).filter(ImageFilter.BoxBlur(1.6)),
        dtype=np.float32,
    )
    detail = luma - blur
    mark = (chroma <= 30) & (detail >= 12) & (luma >= 150)
    mark = _keep_dense(mark)
    rows, cols = np.nonzero(mark)
    if rows.size < 16:
        return None
    top, bottom = int(rows.min()), int(rows.max())
    left, right = int(cols.min()), int(cols.max())
    box_w, box_h = right - left + 1, bottom - top + 1
    max_h = max(14, round(height * 0.055))
    max_w = max(48, round(width * 0.18))
    if box_h > max_h or box_w > max_w or box_w < box_h * 1.4:
        return None
    if rows.size < box_w * box_h * 0.08:
        return None
    # The compliance word sits in the corner, with a small margin from the edges.
    if (win_h - 1 - bottom) > max(10, round(height * 0.08)):
        return None
    if (win_w - 1 - right) > max(12, round(width * 0.09)):
        return None
    # Anti-aliased strokes sit a few pixels outside the dense core.
    pad = 8
    y1 = max(0, origin_y + top - pad)
    y2 = min(height, origin_y + bottom + 1 + pad)
    x1 = max(0, origin_x + left - pad)
    x2 = min(width, origin_x + right + 1 + pad)
    return _paint_box(image, y1, y2, x1, x2)


def cover_life_plate_file(source: Path, destination: Path) -> bool:
    """Write ``destination`` with the corner mark covered.

    Returns False when the file is not a readable plate or has no mark, and
    writes nothing in that case. Callers then publish the original file.
    """
    try:
        with Image.open(source) as raw:
            rgba = np.array(raw.convert('RGBA'))
    except OSError:
        return False
    cleaned = cover_life_provider_mark(rgba[:, :, :3])
    if cleaned is None:
        return False
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.suffix.lower() in {'.jpg', '.jpeg'}:
        Image.fromarray(cleaned, 'RGB').save(destination, quality=95)
    else:
        rgba[:, :, :3] = cleaned
        Image.fromarray(rgba, 'RGBA').save(destination)
    return True


def _keep_dense(mask: np.ndarray) -> np.ndarray:
    """Drop isolated specks. A letter has several neighboring mark pixels."""
    height, width = mask.shape
    padded = np.pad(mask.astype(np.uint8), 1)
    count = np.zeros((height, width), dtype=np.uint8)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            count += padded[1 + dy:1 + dy + height, 1 + dx:1 + dx + width]
    # A one-pixel stroke has itself and two neighbors along the letter.
    # An isolated speck has only itself.
    return mask & (count >= 3)


def _paint_box(image: np.ndarray, y1: int, y2: int, x1: int, x2: int) -> np.ndarray:
    box_h, box_w = y2 - y1, x2 - x1
    if box_h < 1 or box_w < 1:
        return image
    donor = _donor(image, y1, y2, x1, x2)
    if donor.shape[0] != box_h or donor.shape[1] != box_w:
        donor = np.asarray(Image.fromarray(donor).resize((box_w, box_h), Image.Resampling.BILINEAR))
    feather = max(1, min(2, box_h // 4, box_w // 6))
    fade_y = np.ones(box_h, dtype=np.float32)
    fade_x = np.ones(box_w, dtype=np.float32)
    ramp = np.linspace(0, 1, feather, dtype=np.float32)
    fade_y[:feather] = ramp
    fade_y[-feather:] = ramp[::-1]
    fade_x[:feather] = ramp
    fade_x[-feather:] = ramp[::-1]
    alpha = (fade_y[:, None] * fade_x[None, :])[:, :, None]
    out = image.copy()
    base = out[y1:y2, x1:x2].astype(np.float32)
    out[y1:y2, x1:x2] = np.clip(base * (1.0 - alpha) + donor.astype(np.float32) * alpha, 0, 255).astype(np.uint8)
    return out


def _donor(image: np.ndarray, y1: int, y2: int, x1: int, x2: int) -> np.ndarray:
    box_h, box_w = y2 - y1, x2 - x1
    left = x1 - box_w
    if left >= 0:
        return image[y1:y2, left:x1]
    above = y1 - box_h
    if above >= 0:
        return image[above:y1, x1:x2]
    return image[y1:y2, max(0, x1 - box_w):x1]
