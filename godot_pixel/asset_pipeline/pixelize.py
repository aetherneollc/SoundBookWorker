#!/usr/bin/env python3
"""Reduce images to the logical pixel canvas and snap them to a fixed palette."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image


PIPELINE = Path(__file__).resolve().parent
PALETTES = PIPELINE.parent / "palettes"
HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?\Z")
MAX_COLORS = 256
# Oklab distance below which an isolated pixel counts as noise rather than detail.
DESPECKLE_DELTA = 0.12
# Unique colors matched per batch; bounds the distance matrix to a few megabytes.
MATCH_CHUNK = 65_536
VALID_MODES = ("scene", "sprite", "prop")
BAYER_4X4 = np.array([
    [0, 8, 2, 10],
    [12, 4, 14, 6],
    [3, 11, 1, 9],
    [15, 7, 13, 5],
], dtype=np.float64) / 16.0 - 0.5 + (1.0 / 32.0)


def parse_color(text: str) -> tuple[int, ...]:
    """Parse ``#rrggbb`` or ``#rrggbbaa`` into a tuple of 3 or 4 integers."""
    if not isinstance(text, str) or not HEX_COLOR.fullmatch(text):
        raise ValueError(f"invalid color: {text!r}")
    return tuple(int(text[index:index + 2], 16) for index in range(1, len(text), 2))


def srgb_to_oklab(rgb: np.ndarray) -> np.ndarray:
    """Convert ``(..., 3)`` sRGB bytes to Oklab (float64)."""
    encoded = np.asarray(rgb, dtype=np.float64) / 255.0
    linear = np.where(encoded <= 0.04045, encoded / 12.92, ((encoded + 0.055) / 1.055) ** 2.4)
    red, green, blue = linear[..., 0], linear[..., 1], linear[..., 2]
    long = np.cbrt(0.4122214708 * red + 0.5363325363 * green + 0.0514459929 * blue)
    medium = np.cbrt(0.2119034982 * red + 0.6806995451 * green + 0.1073969566 * blue)
    short = np.cbrt(0.0883024619 * red + 0.2817188376 * green + 0.6299787005 * blue)
    return np.stack([
        0.2104542553 * long + 0.7936177850 * medium - 0.0040720468 * short,
        1.9779984951 * long - 2.4285922050 * medium + 0.4505937099 * short,
        0.0259040371 * long + 0.7827717662 * medium - 0.8086757660 * short,
    ], axis=-1)


class Palette:
    """A named, ordered list of opaque colors plus semantic roles."""

    def __init__(self, name: str, colors, roles: dict | None = None, ramps: dict | None = None):
        parsed = []
        for color in colors:
            value = parse_color(color) if isinstance(color, str) else tuple(int(part) for part in color)
            if len(value) != 3 or not all(0 <= part <= 255 for part in value):
                raise ValueError(f"palette colors must be opaque RGB: {color!r}")
            parsed.append(value)
        if not 1 <= len(parsed) <= MAX_COLORS:
            raise ValueError(f"a palette needs 1 to {MAX_COLORS} colors")
        if len(set(parsed)) != len(parsed):
            raise ValueError(f"palette {name!r} repeats a color")
        self.name = str(name)
        self.colors: list[tuple[int, int, int]] = parsed
        self.roles: dict = dict(roles or {})
        # Optional named sub-lists ("sky", "wall", ...) for authoring tools; every entry is in colors.
        self.ramps: dict[str, list[tuple[int, int, int]]] = {
            key: [parse_color(color)[:3] if isinstance(color, str) else tuple(color) for color in values]
            for key, values in (ramps or {}).items()
        }
        self._rgb = np.array(parsed, dtype=np.uint8)
        self._lab = srgb_to_oklab(self._rgb)

    def __len__(self) -> int:
        return len(self.colors)

    def __repr__(self) -> str:
        return f"Palette({self.name!r}, {len(self.colors)} colors)"

    @property
    def hex_colors(self) -> list[str]:
        return ["#%02x%02x%02x" % color for color in self.colors]

    def role(self, name: str, default: str | None = None) -> tuple[int, int, int, int]:
        """Return a role as RGBA; ``#rrggbb`` roles are opaque."""
        text = self.roles.get(name, default)
        if text is None:
            raise KeyError(f"palette {self.name!r} has no role {name!r}")
        value = parse_color(text)
        return value if len(value) == 4 else (*value, 255)

    def nearest(self, color) -> tuple[int, int, int]:
        """Return the palette color perceptually closest to ``color``."""
        value = parse_color(color)[:3] if isinstance(color, str) else tuple(color)[:3]
        return self.colors[int(_match(np.array([value], dtype=np.uint8), self)[0])]


def _parse_hex_palette(path: Path) -> Palette:
    """Parse a ``.hex`` palette file (one ``RRGGBB`` or ``#RRGGBB`` per line)."""
    colors: list[str] = []
    seen: set[str] = set()
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.split(";", 1)[0].split("//", 1)[0].strip()
        if not line:
            continue
        if not line.startswith("#"):
            line = f"#{line}"
        value = parse_color(line)
        if len(value) != 3:
            raise ValueError(f"hex palette entries must be 6-digit RGB: {raw_line!r}")
        normalized = "#%02x%02x%02x" % value
        if normalized not in seen:
            seen.add(normalized)
            colors.append(normalized)
    if not colors:
        raise ValueError(f"hex palette file is empty: {path}")
    return Palette(path.stem, colors)


def load_palette(name_or_path) -> Palette:
    """Load a palette by name (from ``godot_pixel/palettes``) or by JSON / ``.hex`` path."""
    if isinstance(name_or_path, Palette):
        return name_or_path
    text = os.fspath(name_or_path)
    path = Path(text)
    suffix = path.suffix.lower()
    if suffix not in (".json", ".hex") and len(path.parts) == 1:
        json_path = PALETTES / f"{text}.json"
        hex_path = PALETTES / f"{text}.hex"
        path = json_path if json_path.is_file() or not hex_path.is_file() else hex_path
    elif not path.is_absolute() and not path.exists():
        # Relative paths that miss the working directory are tried next to the palette folder.
        path = PALETTES / path
    if not path.is_file():
        raise FileNotFoundError(f"palette not found: {text!r} ({path})")
    if path.suffix.lower() == ".hex":
        return _parse_hex_palette(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("colors"), list):
        raise ValueError(f"palette file has no color list: {path}")
    return Palette(data.get("name") or path.stem, data["colors"], data.get("roles"), data.get("ramps"))


def _open(image) -> Image.Image:
    if isinstance(image, Image.Image):
        return image
    with Image.open(image) as handle:
        handle.load()
        return handle.copy()


def _rgba(image) -> np.ndarray:
    return np.asarray(_open(image).convert("RGBA"))


def _match(rgb: np.ndarray, palette: Palette) -> np.ndarray:
    """Map ``(N, 3)`` sRGB bytes to palette indices by Oklab distance; ties take the lower index."""
    packed = (rgb[:, 0].astype(np.uint32) << 16) | (rgb[:, 1].astype(np.uint32) << 8) | rgb[:, 2]
    unique, inverse = np.unique(packed, return_inverse=True)
    channels = np.stack([(unique >> 16) & 255, (unique >> 8) & 255, unique & 255], axis=-1)
    found = np.empty(len(unique), dtype=np.int16)
    for start in range(0, len(unique), MATCH_CHUNK):
        lab = srgb_to_oklab(channels[start:start + MATCH_CHUNK])
        distance = ((lab[:, None, :] - palette._lab[None, :, :]) ** 2).sum(axis=2)
        found[start:start + MATCH_CHUNK] = distance.argmin(axis=1)
    return found[inverse.reshape(-1)]


def _index_map(rgba: np.ndarray, palette: Palette, *, dither: bool = False, dither_strength: float = 0.08) -> np.ndarray:
    height, width = rgba.shape[:2]
    if not dither:
        return _match(rgba[..., :3].reshape(-1, 3), palette).reshape(height, width)
    lab = srgb_to_oklab(rgba[..., :3])
    bayer = np.tile(BAYER_4X4, ((height + 3) // 4, (width + 3) // 4))[:height, :width]
    lab[..., 0] = np.clip(lab[..., 0] + bayer * dither_strength, 0.0, 1.0)
    flat_lab = lab.reshape(-1, 3)
    found = np.empty(len(flat_lab), dtype=np.int16)
    for start in range(0, len(flat_lab), MATCH_CHUNK):
        chunk = flat_lab[start:start + MATCH_CHUNK]
        distance = ((chunk[:, None, :] - palette._lab[None, :, :]) ** 2).sum(axis=2)
        found[start:start + MATCH_CHUNK] = distance.argmin(axis=1)
    return found.reshape(height, width)


def _compose(indices: np.ndarray, palette: Palette) -> Image.Image:
    """Turn an index map (``-1`` is transparent) into RGBA with binary alpha."""
    opaque = indices >= 0
    output = np.zeros((*indices.shape, 4), dtype=np.uint8)
    # Transparent pixels still carry a palette color so that no off-palette RGB can leak out.
    output[..., :3] = palette._rgb[_transparent_index(palette)]
    output[opaque, :3] = palette._rgb[indices[opaque]]
    output[..., 3] = np.where(opaque, 255, 0)
    return Image.fromarray(output, "RGBA")


def _transparent_index(palette: Palette) -> int:
    outline = palette.roles.get("outline")
    if isinstance(outline, str) and HEX_COLOR.fullmatch(outline):
        value = parse_color(outline)[:3]
        if value in palette.colors:
            return palette.colors.index(value)
    return int(palette._lab[:, 0].argmin())


def quantize(
    image,
    palette,
    *,
    alpha_threshold: int = 128,
    dither: bool = False,
    dither_strength: float = 0.08,
) -> Image.Image:
    """Snap every pixel to the palette without resizing; alpha becomes 0 or 255."""
    palette = load_palette(palette)
    rgba = _rgba(image)
    indices = _index_map(rgba, palette, dither=dither, dither_strength=dither_strength)
    indices[rgba[..., 3] < alpha_threshold] = -1
    return _compose(indices, palette)


def _box(values: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """Area-average a float plane to ``size``; exact for fractional ratios."""
    plane = Image.fromarray(np.ascontiguousarray(values, dtype=np.float32), "F")
    return np.asarray(plane.resize(size, Image.Resampling.BOX), dtype=np.float32)


def _box_rgba(rgba: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """Area-average RGBA to ``size`` using premultiplied alpha to avoid dark edge fringes."""
    alpha = rgba[..., 3].astype(np.float32) / 255.0
    avg_a = _box(alpha, size)
    out = np.zeros((size[1], size[0], 4), dtype=np.uint8)
    safe_a = np.where(avg_a > 1e-6, avg_a, 1.0)
    for ch in range(3):
        premul = _box(rgba[..., ch].astype(np.float32) * alpha, size)
        out[..., ch] = np.clip(np.round(np.where(avg_a > 1e-6, premul / safe_a, 0.0)), 0, 255).astype(np.uint8)
    out[..., 3] = np.clip(np.round(avg_a * 255.0), 0, 255).astype(np.uint8)
    return out


def _fit_cover(rgba: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """Center-crop ``rgba`` to match ``size``'s aspect ratio before downscaling."""
    sh, sw = rgba.shape[:2]
    tw, th = size
    target_ratio = tw / th
    src_ratio = sw / sh
    if abs(src_ratio - target_ratio) < 1e-6:
        return rgba
    if src_ratio > target_ratio:
        crop_w = max(1, int(round(sh * target_ratio)))
        x0 = (sw - crop_w) // 2
        return rgba[:, x0:x0 + crop_w]
    crop_h = max(1, int(round(sw / target_ratio)))
    y0 = (sh - crop_h) // 2
    return rgba[y0:y0 + crop_h, :]


def _fit_contain_size(src_size: tuple[int, int], target_size: tuple[int, int]) -> tuple[int, int]:
    sw, sh = src_size
    tw, th = target_size
    scale = min(tw / sw, th / sh)
    return max(1, int(round(sw * scale))), max(1, int(round(sh * scale)))


def add_outline(indices: np.ndarray, palette: Palette) -> np.ndarray:
    """Add a 1px 4-connected outline around opaque pixels using the palette's outline color."""
    opaque = indices >= 0
    if not opaque.any():
        return indices
    padded = np.pad(opaque, 1, constant_values=False)
    neighbor = (
        padded[:-2, 1:-1]
        | padded[2:, 1:-1]
        | padded[1:-1, :-2]
        | padded[1:-1, 2:]
    )
    outline_mask = (~opaque) & neighbor
    if not outline_mask.any():
        return indices
    result = indices.copy()
    result[outline_mask] = _transparent_index(palette)
    return result


def _dominant(rgba: np.ndarray, size: tuple[int, int], palette: Palette, alpha_threshold: int) -> np.ndarray:
    """Downscale by letting each cell take the palette color that covers most of its area.

    Quantizing before the reduction means a cell never receives a blend of two source colors,
    which is what makes averaged downscales look soft along edges.
    """
    width, height = size
    weight = rgba[..., 3].astype(np.float32) / 255.0
    source = _index_map(rgba, palette)
    best = np.zeros((height, width), dtype=np.int16)
    score = np.full((height, width), -1.0, dtype=np.float32)
    for index in np.unique(source):
        share = _box(np.where(source == index, weight, 0.0), size)
        better = share > score
        best[better] = index
        score[better] = share[better]
    best[_box(weight, size) * 255.0 < alpha_threshold] = -1
    return best


def _despeckle(indices: np.ndarray, palette: Palette) -> np.ndarray:
    """Recolor single pixels that share no color with any of their eight neighbors.

    Only low-contrast outliers are touched: a pixel is replaced by the perceptually closest
    color that appears at least twice around it, and only when that color is within
    ``DESPECKLE_DELTA``. Stars, eye highlights and other deliberate dots stay.
    """
    height, width = indices.shape
    padded = np.pad(indices, 1, constant_values=-2)
    around = np.stack([
        padded[row:row + height, column:column + width]
        for row in range(3) for column in range(3) if (row, column) != (1, 1)
    ])
    real = around != -2
    isolated = (around != indices).all(axis=0)
    result = indices.copy()

    # Lone opaque dust on transparency goes away, pinholes inside a shape are filled below.
    result[(indices >= 0) & ((around == -1) | ~real).all(axis=0)] = -1

    lab = palette._lab
    center = lab[np.clip(indices, 0, None)]
    choice = np.full(indices.shape, -1, dtype=indices.dtype)
    nearest = np.full(indices.shape, np.inf)
    filler = np.full(indices.shape, -1, dtype=indices.dtype)
    most = np.zeros(indices.shape, dtype=np.int16)
    for position in range(8):
        candidate = around[position]
        count = (around == candidate).sum(axis=0)
        usable = (candidate >= 0) & (count >= 2)
        delta = np.sqrt(((lab[np.clip(candidate, 0, None)] - center) ** 2).sum(axis=-1))
        closer = usable & (delta < nearest)
        choice[closer] = candidate[closer]
        nearest[closer] = delta[closer]
        fuller = (candidate >= 0) & (count > most)
        filler[fuller] = candidate[fuller]
        most[fuller] = count[fuller]

    noise = isolated & (indices >= 0) & (choice >= 0) & (nearest <= DESPECKLE_DELTA)
    result[noise] = choice[noise]
    pinhole = (indices == -1) & ((around >= 0) | ~real).all(axis=0) & (filler >= 0)
    result[pinhole] = filler[pinhole]
    return result


def _check_size(size) -> tuple[int, int]:
    width, height = (int(part) for part in size)
    if width < 1 or height < 1:
        raise ValueError(f"invalid size: {size!r}")
    return width, height


def _reduce_to_indices(
    rgba: np.ndarray,
    target_size: tuple[int, int],
    palette: Palette,
    alpha_threshold: int,
    *,
    dither: bool,
    dither_strength: float,
) -> np.ndarray:
    """Downscale/resample ``rgba`` to ``target_size`` and return palette indices."""
    sh, sw = rgba.shape[:2]
    if (sw, sh) == target_size:
        indices = _index_map(rgba, palette, dither=dither, dither_strength=dither_strength)
        indices[rgba[..., 3] < alpha_threshold] = -1
        return indices
    if dither:
        if sw >= target_size[0] and sh >= target_size[1]:
            resized = _box_rgba(rgba, target_size)
        else:
            resized = np.asarray(
                Image.fromarray(rgba, "RGBA").resize(target_size, Image.Resampling.BILINEAR)
            )
        indices = _index_map(resized, palette, dither=True, dither_strength=dither_strength)
        indices[resized[..., 3] < alpha_threshold] = -1
        return indices
    if sw >= target_size[0] and sh >= target_size[1]:
        return _dominant(rgba, target_size, palette, alpha_threshold)
    nearest = np.asarray(
        Image.fromarray(rgba, "RGBA").resize(target_size, Image.Resampling.NEAREST)
    )
    indices = _index_map(nearest, palette)
    indices[nearest[..., 3] < alpha_threshold] = -1
    return indices


def pixelize(
    image,
    size,
    palette,
    *,
    despeckle: bool = True,
    alpha_threshold: int = 128,
    mode: str | None = None,
    dither: bool | None = None,
    dither_strength: float = 0.08,
    outline: bool | None = None,
) -> Image.Image:
    """Reduce ``image`` to the logical ``size`` and snap it to ``palette``.

    When ``mode`` is ``None`` (legacy), the image is stretched to ``size``.
    With ``mode="scene"``, it center-crops to aspect ratio and enables Bayer 4x4 dithering.
    With ``mode="sprite"`` or ``"prop"``, it aspect-fits inside ``size`` (bottom-aligned for
    sprites, centered for props) and adds a 1px dark outline by default.
    """
    if mode is not None and mode not in VALID_MODES:
        raise ValueError(f"invalid mode {mode!r}; expected one of {VALID_MODES}")
    palette = load_palette(palette)
    size = _check_size(size)
    use_dither = (mode == "scene") if dither is None else bool(dither)
    use_outline = (mode in ("sprite", "prop")) if outline is None else bool(outline)

    rgba = _rgba(image)
    if mode == "scene":
        rgba = _fit_cover(rgba, size)
        indices = _reduce_to_indices(
            rgba, size, palette, alpha_threshold, dither=use_dither, dither_strength=dither_strength
        )
    elif mode in ("sprite", "prop"):
        fit_size = _fit_contain_size((rgba.shape[1], rgba.shape[0]), size)
        fitted = _reduce_to_indices(
            rgba, fit_size, palette, alpha_threshold, dither=use_dither, dither_strength=dither_strength
        )
        indices = np.full((size[1], size[0]), -1, dtype=np.int16)
        x0 = (size[0] - fit_size[0]) // 2
        y0 = (size[1] - fit_size[1]) if mode == "sprite" else (size[1] - fit_size[1]) // 2
        indices[y0:y0 + fit_size[1], x0:x0 + fit_size[0]] = fitted
    else:
        indices = _reduce_to_indices(
            rgba, size, palette, alpha_threshold, dither=use_dither, dither_strength=dither_strength
        )

    if despeckle:
        indices = _despeckle(indices, palette)
    if use_outline:
        indices = add_outline(indices, palette)
    return _compose(indices, palette)


def _corner_key(rgba: np.ndarray, tolerance: float) -> tuple[int, int, int]:
    """Pick the backdrop color the four corners agree on most."""
    height, width = rgba.shape[:2]
    patch = max(1, min(4, height // 8, width // 8))
    corners = [
        np.median(rgba[rows, columns, :3].reshape(-1, 3).astype(np.float64), axis=0)
        for rows in (slice(0, patch), slice(height - patch, height))
        for columns in (slice(0, patch), slice(width - patch, width))
    ]
    groups = [
        [other for other in corners if np.sqrt(((corner - other) ** 2).sum()) <= tolerance]
        for corner in corners
    ]
    largest = max(groups, key=len)  # max() keeps the first of equally large groups
    return tuple(int(round(float(part))) for part in np.mean(largest, axis=0))


def _flood(passable: np.ndarray, reached: np.ndarray) -> np.ndarray:
    """Grow ``reached`` through 4-connected ``passable`` pixels until nothing changes."""
    reached = reached & passable
    while True:
        before = int(reached.sum())
        for axis in (1, 0):
            # Pixels between two blockers share a run number, so a whole run fills at once.
            runs = np.cumsum(~passable, axis=axis, dtype=np.int64)
            runs += np.arange(passable.shape[1 - axis], dtype=np.int64).reshape(
                (-1, 1) if axis == 1 else (1, -1)
            ) * (passable.shape[axis] + 1)
            touched = np.zeros(int(runs.max()) + 1, dtype=bool)
            touched[runs[reached]] = True
            reached = passable & touched[runs]
        if int(reached.sum()) == before:
            return reached


def remove_background(image, key="auto", tolerance: float = 40) -> Image.Image:
    """Make a flat backdrop transparent.

    ``key`` is ``"auto"`` (taken from the corners), ``#rrggbb`` or an RGB tuple. Only pixels
    within ``tolerance`` (Euclidean sRGB distance) that connect to the image border are cleared,
    so matching colors enclosed by the subject survive.
    """
    rgba = _rgba(image).copy()
    if key == "auto":
        color = _corner_key(rgba, tolerance)
    else:
        color = parse_color(key)[:3] if isinstance(key, str) else tuple(int(part) for part in key)[:3]
    distance = np.sqrt(((rgba[..., :3].astype(np.float64) - np.array(color, dtype=np.float64)) ** 2).sum(axis=-1))
    backdrop = (distance <= tolerance) | (rgba[..., 3] == 0)
    border = np.zeros(backdrop.shape, dtype=bool)
    border[0, :] = border[-1, :] = border[:, 0] = border[:, -1] = True
    rgba[_flood(backdrop, border), 3] = 0
    return Image.fromarray(rgba, "RGBA")


def _size_argument(text: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d+)[xX×](\d+)", text)
    if not match:
        raise argparse.ArgumentTypeError("size must look like 320x320")
    return int(match.group(1)), int(match.group(2))


def _run_qc(image: Image.Image, palette: Palette) -> dict:
    """Run palette, alpha, and isolated-pixel checks on a pixelized output."""
    rgba = np.asarray(image.convert("RGBA"))
    alpha = rgba[..., 3]
    semi_transparent = int(np.count_nonzero((alpha != 0) & (alpha != 255)))
    opaque = alpha == 255
    opaque_count = int(np.count_nonzero(opaque))
    off_palette = 0
    unique_colors = 0
    isolated_ratio = 0.0
    if opaque_count:
        rgb = rgba[opaque, :3]
        packed = (
            rgb[:, 0].astype(np.uint32) << 16
            | rgb[:, 1].astype(np.uint32) << 8
            | rgb[:, 2].astype(np.uint32)
        )
        unique_colors = int(np.unique(packed).size)
        allowed = np.array(palette.colors, dtype=np.int16)
        match = (rgb.astype(np.int16)[:, None, :] == allowed[None, :, :]).all(axis=2).any(axis=1)
        off_palette = int((~match).sum())

        full_packed = (
            rgba[..., 0].astype(np.int64) << 16
            | rgba[..., 1].astype(np.int64) << 8
            | rgba[..., 2].astype(np.int64)
        )
        full_packed = np.where(opaque, full_packed, -1)
        padded = np.pad(full_packed, 1, constant_values=-2)
        h, w = full_packed.shape
        around = np.stack([
            padded[r:r + h, c:c + w]
            for r in range(3) for c in range(3) if (r, c) != (1, 1)
        ])
        isolated = opaque & (around != full_packed).all(axis=0)
        isolated_ratio = round(float(np.count_nonzero(isolated)) / opaque_count, 4)

    issues: list[str] = []
    if semi_transparent:
        issues.append(f"semi-transparent pixels: {semi_transparent}")
    if off_palette:
        issues.append(f"off-palette pixels: {off_palette}")
    if unique_colors > len(palette):
        issues.append(f"colors {unique_colors} exceed palette size {len(palette)}")
    return {
        "ok": not issues,
        "issues": issues,
        "unique_colors": unique_colors,
        "semi_transparent": semi_transparent,
        "off_palette": off_palette,
        "isolated_ratio": isolated_ratio,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", nargs="?", type=Path, help="output path (or pass --out)")
    parser.add_argument("--out", dest="out_opt", type=Path, help="output path")
    parser.add_argument("--size", type=_size_argument, help="logical size such as 320x180; omit to keep the size")
    parser.add_argument("--palette", required=True, help="palette name or JSON/.hex path")
    parser.add_argument("--mode", choices=VALID_MODES, help="processing mode: scene, sprite, or prop")
    parser.add_argument("--dither", dest="dither", action="store_true", default=None, help="enable Bayer 4x4 dithering")
    parser.add_argument("--no-dither", dest="dither", action="store_false", help="disable dithering")
    parser.add_argument("--outline", dest="outline", action="store_true", default=None, help="add 1px dark outline")
    parser.add_argument("--no-outline", dest="outline", action="store_false", help="disable 1px outline")
    parser.add_argument("--remove-bg", nargs="?", const="auto", metavar="KEY",
                        help="clear a flat backdrop first; KEY is auto or #rrggbb")
    parser.add_argument("--tolerance", type=float, default=40)
    parser.add_argument("--alpha-threshold", type=int, default=128)
    parser.add_argument("--no-despeckle", action="store_true")
    parser.add_argument("--scale", type=int, default=1, help="integer nearest-neighbor upscale of the output")
    parser.add_argument("--qc", action="store_true", help="include pixel QC report in output JSON")
    arguments = parser.parse_args(argv)
    out_path = arguments.out_opt or arguments.output
    if out_path is None:
        parser.error("output path is required (positional or --out)")
    if arguments.scale < 1:
        parser.error("--scale must be a positive integer")

    palette = load_palette(arguments.palette)
    image = _open(arguments.input)
    if arguments.remove_bg or arguments.mode in ("sprite", "prop"):
        bg_key = arguments.remove_bg or "auto"
        # Only auto-key opaque corners when alpha is not already present.
        rgba_check = _rgba(image)
        if arguments.remove_bg or int(np.count_nonzero(rgba_check[..., 3] < 255)) == 0:
            image = remove_background(image, bg_key, arguments.tolerance)
    if arguments.size:
        result = pixelize(
            image,
            arguments.size,
            palette,
            despeckle=not arguments.no_despeckle,
            alpha_threshold=arguments.alpha_threshold,
            mode=arguments.mode,
            dither=arguments.dither,
            outline=arguments.outline,
        )
    else:
        use_dither = bool(arguments.dither) if arguments.dither is not None else False
        result = quantize(image, palette, alpha_threshold=arguments.alpha_threshold, dither=use_dither)
    if arguments.scale > 1:
        result = result.resize((result.width * arguments.scale, result.height * arguments.scale),
                               Image.Resampling.NEAREST)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    result.save(out_path)
    report = {
        "output": str(out_path),
        "size": [result.width, result.height],
        "palette": palette.name,
        "colors": len(palette),
    }
    if arguments.qc:
        report["qc"] = _run_qc(result, palette)
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
