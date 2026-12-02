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


def load_palette(name_or_path) -> Palette:
    """Load a palette by name (from ``godot_pixel/palettes``) or by JSON path."""
    if isinstance(name_or_path, Palette):
        return name_or_path
    text = os.fspath(name_or_path)
    path = Path(text)
    if path.suffix.lower() != ".json" and len(path.parts) == 1:
        path = PALETTES / f"{text}.json"
    elif not path.is_absolute() and not path.exists():
        # Relative paths that miss the working directory are tried next to the palette folder.
        path = PALETTES / path
    if not path.is_file():
        raise FileNotFoundError(f"palette not found: {text!r} ({path})")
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


def _index_map(rgba: np.ndarray, palette: Palette) -> np.ndarray:
    height, width = rgba.shape[:2]
    return _match(rgba[..., :3].reshape(-1, 3), palette).reshape(height, width)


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


def quantize(image, palette, *, alpha_threshold: int = 128) -> Image.Image:
    """Snap every pixel to the palette without resizing; alpha becomes 0 or 255."""
    palette = load_palette(palette)
    rgba = _rgba(image)
    indices = _index_map(rgba, palette)
    indices[rgba[..., 3] < alpha_threshold] = -1
    return _compose(indices, palette)


def _box(values: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """Area-average a float plane to ``size``; exact for fractional ratios."""
    plane = Image.fromarray(np.ascontiguousarray(values, dtype=np.float32), "F")
    return np.asarray(plane.resize(size, Image.Resampling.BOX), dtype=np.float32)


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


def pixelize(image, size, palette, *, despeckle: bool = True, alpha_threshold: int = 128) -> Image.Image:
    """Reduce ``image`` to the logical ``size`` and snap it to ``palette``.

    The image is stretched to ``size``; crop to the target aspect ratio beforehand.
    The result is RGBA, alpha is 0 or 255 and every RGB value is a palette color.
    """
    palette = load_palette(palette)
    size = _check_size(size)
    rgba = _rgba(image)
    if (rgba.shape[1], rgba.shape[0]) == size:
        indices = _index_map(rgba, palette)
        indices[rgba[..., 3] < alpha_threshold] = -1
    else:
        indices = _dominant(rgba, size, palette, alpha_threshold)
    if despeckle:
        indices = _despeckle(indices, palette)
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--size", type=_size_argument, help="logical size such as 320x320; omit to keep the size")
    parser.add_argument("--palette", required=True, help="palette name or JSON path")
    parser.add_argument("--remove-bg", nargs="?", const="auto", metavar="KEY",
                        help="clear a flat backdrop first; KEY is auto or #rrggbb")
    parser.add_argument("--tolerance", type=float, default=40)
    parser.add_argument("--alpha-threshold", type=int, default=128)
    parser.add_argument("--no-despeckle", action="store_true")
    parser.add_argument("--scale", type=int, default=1, help="integer nearest-neighbor upscale of the output")
    arguments = parser.parse_args(argv)
    if arguments.scale < 1:
        parser.error("--scale must be a positive integer")

    palette = load_palette(arguments.palette)
    image = _open(arguments.input)
    if arguments.remove_bg:
        image = remove_background(image, arguments.remove_bg, arguments.tolerance)
    if arguments.size:
        result = pixelize(image, arguments.size, palette, despeckle=not arguments.no_despeckle,
                          alpha_threshold=arguments.alpha_threshold)
    else:
        result = quantize(image, palette, alpha_threshold=arguments.alpha_threshold)
    if arguments.scale > 1:
        result = result.resize((result.width * arguments.scale, result.height * arguments.scale),
                               Image.Resampling.NEAREST)
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    result.save(arguments.output)
    print(json.dumps({
        "output": str(arguments.output), "size": [result.width, result.height],
        "palette": palette.name, "colors": len(palette),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
