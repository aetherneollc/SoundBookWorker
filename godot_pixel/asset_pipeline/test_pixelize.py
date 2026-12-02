from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import pixelize
from pixelize import Palette, load_palette, pixelize as run_pixelize, quantize, remove_background

PIPELINE = Path(__file__).resolve().parent
PALETTES = PIPELINE.parent / "palettes"
SCENE_PALETTES = ("day", "dusk", "night", "snow", "indoor_warm", "indoor_cool")


def test_palette_rejects_duplicates_and_exposes_hex():
    palette = Palette("demo", ["#000000", "#ffffff"], {"outline": "#000000", "shadow": "#00000066"})
    assert len(palette) == 2
    assert palette.hex_colors == ["#000000", "#ffffff"]
    assert palette.nearest("#010101") == (0, 0, 0)
    with pytest.raises(ValueError):
        Palette("bad", ["#111111", "#111111"])


@pytest.mark.parametrize("name", SCENE_PALETTES)
def test_load_scene_palettes(name):
    palette = load_palette(name)
    assert 32 <= len(palette) <= 48
    for role in ("outline", "shadow", "actor_tint"):
        assert role in palette.roles
    from_path = load_palette(PALETTES / f"{name}.json")
    assert from_path.colors == palette.colors
    assert load_palette(palette) is palette


def test_quantize_keeps_size_and_snaps_palette(tmp_path):
    palette = load_palette("night")
    source = Image.new("RGBA", (17, 9), (12, 34, 56, 200))
    source.putpixel((0, 0), (255, 0, 0, 10))
    source.putpixel((3, 4), (40, 80, 200, 255))
    result = quantize(source, palette)
    assert result.size == source.size
    arr = np.asarray(result)
    assert set(np.unique(arr[..., 3]).tolist()) <= {0, 255}
    allowed = set(palette.colors)
    opaque = arr[..., 3] == 255
    for rgb in arr[opaque, :3]:
        assert tuple(int(c) for c in rgb) in allowed


def test_pixelize_resizes_without_off_palette_blend():
    palette = load_palette("night")
    rng = np.random.default_rng(0)
    noise = rng.integers(0, 256, (480, 640, 3), dtype=np.uint8)
    source = Image.fromarray(noise, "RGB")
    result = run_pixelize(source, (320, 320), palette)
    assert result.size == (320, 320)
    arr = np.asarray(result)
    assert set(np.unique(arr[..., 3]).tolist()) <= {0, 255}
    allowed = set(palette.colors)
    for rgb in arr[arr[..., 3] == 255, :3]:
        assert tuple(int(c) for c in rgb) in allowed


def test_despeckle_drops_low_contrast_keeps_highlight():
    palette = load_palette("night")
    dark = palette.colors[1]
    neighbor = palette.colors[2]
    glow = palette.role("glow")[:3]
    canvas = Image.new("RGBA", (32, 32), (*dark, 255))
    canvas.putpixel((8, 8), (*neighbor, 255))
    canvas.putpixel((24, 8), (*glow, 255))
    cleaned = run_pixelize(canvas, (32, 32), palette, despeckle=True)
    raw = run_pixelize(canvas, (32, 32), palette, despeckle=False)
    assert cleaned.getpixel((8, 8))[:3] == dark
    assert cleaned.getpixel((24, 8))[:3] == glow
    assert raw.getpixel((8, 8))[:3] == neighbor


def test_remove_background_keeps_enclosed_key_color():
    image = Image.new("RGBA", (32, 32), (0, 180, 0, 255))
    for x in range(8, 24):
        for y in range(8, 24):
            image.putpixel((x, y), (200, 30, 30, 255))
    image.putpixel((15, 15), (0, 180, 0, 255))
    image.putpixel((16, 15), (0, 180, 0, 255))
    cleared = remove_background(image, "auto", tolerance=40)
    arr = np.asarray(cleared)
    assert arr[0, 0, 3] == 0
    assert arr[15, 15, 3] == 255
    assert tuple(arr[12, 12, :3]) == (200, 30, 30)


def test_pixelize_cli(tmp_path):
    source = tmp_path / "in.png"
    output = tmp_path / "out.png"
    Image.new("RGB", (64, 48), (80, 40, 20)).save(source)
    completed = subprocess.run(
        [sys.executable, str(PIPELINE / "pixelize.py"), str(source), str(output),
         "--size", "32x24", "--palette", "night", "--scale", "2"],
        check=False, capture_output=True, text=True, encoding="utf-8",
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    assert payload["size"] == [64, 48]
    with Image.open(output) as handle:
        assert handle.size == (64, 48)
        arr = np.asarray(handle.convert("RGBA"))
    palette = load_palette("night")
    allowed = set(palette.colors)
    for rgb in arr[arr[..., 3] == 255, :3]:
        assert tuple(int(c) for c in rgb) in allowed
