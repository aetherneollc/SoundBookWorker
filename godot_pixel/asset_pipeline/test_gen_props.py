"""Checks for the 22 authored prop packages and the Chinese pixel font."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

PIPELINE = Path(__file__).resolve().parent
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))

import gen_props
from pixelize import load_palette
from qc_pixels import qc_prop


GODOT = PIPELINE.parent
FONT = GODOT / "library" / "fonts" / "default.ttf"
LICENSE = GODOT / "library" / "fonts" / "LICENSE.txt"
NOTICES = GODOT / "library" / "THIRD_PARTY_ASSETS.md"
SAMPLE = "深夜便利店·请于今日办理离职 0123456789"
CJK = "深夜便利店请于今日办理离职"
SOURCE_KEYS = {
    "origin", "provider", "model", "prompt", "seed", "cost_usd",
    "license", "author", "source_url", "input_hash", "created_at",
}

# frames, fps, loop
REQUIRED = {
    "cardboard_box": {"holdable": True, "states": {"default": (1, 1, False), "open": (1, 1, False)}},
    "cat": {"holdable": False, "states": {"default": (4, 2, True), "walk": (4, 8, True)}},
    "access_card": {"holdable": True, "states": {"default": (1, 1, False)}},
    "phone_handset": {"holdable": True, "states": {"default": (1, 1, False), "lit": (2, 4, True)}},
    "coffee_cup": {"holdable": True, "states": {"default": (1, 1, False)}},
    "convenience_bag": {"holdable": True, "states": {"default": (1, 1, False)}},
    "soda_can": {"holdable": True, "states": {"default": (1, 1, False)}},
    "umbrella": {"holdable": True, "states": {"default": (1, 1, False), "open": (1, 1, False)}},
    "briefcase": {"holdable": True, "states": {"default": (1, 1, False)}},
    "laptop": {"holdable": False, "states": {"closed": (1, 1, False), "open": (1, 1, False)}},
    "document_folder": {"holdable": True, "states": {"default": (1, 1, False)}},
    "key_ring": {"holdable": True, "states": {"default": (1, 1, False)}},
    "mug": {"holdable": True, "states": {"default": (1, 1, False)}},
    "flashlight": {"holdable": True, "states": {"off": (1, 1, False), "on": (1, 1, False)}},
    "envelope": {"holdable": True, "states": {"default": (1, 1, False)}},
    "bouquet": {"holdable": True, "states": {"default": (1, 1, False)}},
    "delivery_box": {"holdable": True, "states": {"default": (1, 1, False)}},
    "trash_can": {"holdable": False, "states": {"default": (1, 1, False)}},
    "vending_machine": {"holdable": False, "states": {"default": (2, 2, True)}},
    "street_bench": {"holdable": False, "states": {"default": (1, 1, False)}},
    "scooter": {"holdable": False, "states": {"default": (1, 1, False)}},
    "voice_recorder": {"holdable": True, "states": {"default": (1, 1, False), "recording": (2, 3, True)}},
}
DIFFERENT_STATES = (
    ("cardboard_box", "default", "open"),
    ("umbrella", "default", "open"),
    ("laptop", "closed", "open"),
    ("flashlight", "off", "on"),
    ("phone_handset", "default", "lit"),
    ("voice_recorder", "default", "recording"),
)


def luma(rgb: tuple[int, int, int]) -> float:
    red, green, blue = rgb
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def edge_colors(image: Image.Image) -> set[tuple[int, int, int]]:
    arr = np.array(image.convert("RGBA"))
    alpha = arr[..., 3] == 255
    padded = np.pad(alpha, 1, constant_values=False)
    exposed = (
        ~padded[:-2, 1:-1]
        | ~padded[2:, 1:-1]
        | ~padded[1:-1, :-2]
        | ~padded[1:-1, 2:]
    )
    cols = arr[alpha & exposed][:, :3]
    return {tuple(int(v) for v in row) for row in np.unique(cols, axis=0)}


def frame(arr: np.ndarray, cell: tuple[int, int], row: int, index: int) -> np.ndarray:
    width, height = cell
    return arr[row * height:(row + 1) * height, index * width:(index + 1) * width]


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    root = tmp_path_factory.mktemp("props")
    gen_props.generate_all(root)
    return root


def test_prop_set_is_exact(built):
    assert sorted(path.name for path in (built / "props").iterdir()) == sorted(REQUIRED)


@pytest.mark.parametrize("prop_id", list(REQUIRED))
def test_prop_package(built, prop_id):
    expect = REQUIRED[prop_id]
    directory = built / "props" / prop_id
    meta = json.loads((directory / "prop.json").read_text(encoding="utf-8"))
    assert meta["schema_version"] == 1
    assert meta["prop_id"] == prop_id
    assert isinstance(meta["title"], str) and meta["title"].strip()
    assert isinstance(meta["tags"], list) and meta["tags"]
    assert all(isinstance(tag, str) and tag.strip() for tag in meta["tags"])
    cell_w, cell_h = meta["cell"]
    assert isinstance(cell_w, int) and isinstance(cell_h, int)
    assert cell_w >= 8 and cell_h >= 8
    foot_x, foot_y = meta["foot"]
    assert [foot_x, foot_y] == [int(foot_x), int(foot_y)]
    assert foot_y == cell_h - 1 and 0 <= foot_x < cell_w
    assert meta["holdable"] is expect["holdable"]
    assert isinstance(meta["shadow_w"], int) and 4 <= meta["shadow_w"] <= cell_w
    assert list(meta["states"]) == list(expect["states"])
    for row, (name, (count, fps, loop)) in enumerate(expect["states"].items()):
        state = meta["states"][name]
        assert state == {"row": row, "frames": count, "fps": fps, "loop": loop}

    columns = max(state["frames"] for state in meta["states"].values())
    image = Image.open(directory / "sheet.png")
    assert image.mode == "RGBA"
    assert image.size == (cell_w * columns, cell_h * len(meta["states"]))
    arr = np.array(image)
    assert set(np.unique(arr[..., 3].tolist())).issubset({0, 255})
    opaque = arr[arr[..., 3] == 255][:, :3]
    colors = {tuple(int(v) for v in row) for row in np.unique(opaque, axis=0)}
    assert colors
    if gen_props.PALETTE_PATH.is_file():
        assert colors <= set(load_palette(gen_props.PALETTE_PATH).colors)
    else:
        assert colors <= gen_props.AUTHORED_COLORS
    outline = edge_colors(image)
    assert len(outline) == 1
    assert luma(next(iter(outline))) <= 40
    alpha = arr[..., 3] == 255
    padded = np.pad(alpha, 1, constant_values=False)
    exposed = (
        ~padded[:-2, 1:-1]
        | ~padded[2:, 1:-1]
        | ~padded[1:-1, :-2]
        | ~padded[1:-1, 2:]
    )
    assert int(alpha.sum()) > int((alpha & exposed).sum()) + 8

    for name, state in meta["states"].items():
        blobs = []
        for index in range(state["frames"]):
            crop = frame(arr, (cell_w, cell_h), state["row"], index)
            assert int((crop[..., 3] == 255).sum()) > 12
            if meta["holdable"]:
                assert crop[-1, foot_x, 3] == 255
            blobs.append(crop.tobytes())
        for index in range(state["frames"], columns):
            crop = frame(arr, (cell_w, cell_h), state["row"], index)
            assert not (crop[..., 3] == 255).any()
        if state["frames"] > 1:
            assert len(set(blobs)) == state["frames"]

    source = json.loads((directory / "source.json").read_text(encoding="utf-8"))
    assert set(source) == SOURCE_KEYS
    assert source["origin"] == "authored"
    assert source["provider"] == "gen_props"
    assert source["license"] == "project-original"
    assert source["author"] == "SoundBookWorker"
    assert source["model"] == "" and source["prompt"] == "" and source["source_url"] == ""
    assert source["seed"] == 0 and source["cost_usd"] == 0
    assert source["created_at"] == gen_props.CREATED_AT
    png = (directory / "sheet.png").read_bytes()
    assert source["input_hash"] == hashlib.sha256(png).hexdigest()


@pytest.mark.parametrize("prop_id,first,second", DIFFERENT_STATES)
def test_states_look_different(built, prop_id, first, second):
    meta = json.loads((built / "props" / prop_id / "prop.json").read_text(encoding="utf-8"))
    arr = np.array(Image.open(built / "props" / prop_id / "sheet.png"))
    cell = tuple(meta["cell"])
    left = frame(arr, cell, meta["states"][first]["row"], 0)
    right = frame(arr, cell, meta["states"][second]["row"], 0)
    assert left.tobytes() != right.tobytes()


def test_cat_walk_is_not_the_idle_pose(built):
    meta = json.loads((built / "props" / "cat" / "prop.json").read_text(encoding="utf-8"))
    arr = np.array(Image.open(built / "props" / "cat" / "sheet.png"))
    cell = tuple(meta["cell"])
    idle = frame(arr, cell, meta["states"]["default"]["row"], 0)
    walk = frame(arr, cell, meta["states"]["walk"]["row"], 1)
    assert idle.tobytes() != walk.tobytes()


def test_generator_is_deterministic(built, tmp_path):
    gen_props.generate_all(tmp_path)
    for prop_id in REQUIRED:
        for name in ("prop.json", "sheet.png", "source.json"):
            original = (built / "props" / prop_id / name).read_bytes()
            repeat = (tmp_path / "props" / prop_id / name).read_bytes()
            assert original == repeat


def test_shipped_library_matches_generator(built):
    shipped = GODOT / "library" / "props"
    assert shipped.is_dir()
    for prop_id in REQUIRED:
        for name in ("prop.json", "sheet.png", "source.json"):
            assert (shipped / prop_id / name).read_bytes() == (built / "props" / prop_id / name).read_bytes()


@pytest.mark.parametrize("prop_id", list(REQUIRED))
def test_qc_prop_ok(built, prop_id):
    report = qc_prop(built / "props" / prop_id)
    assert report["ok"], report["issues"]


def test_chinese_pixel_font_renders():
    assert FONT.is_file() and FONT.stat().st_size > 100_000
    assert FONT.read_bytes()[:4] in (b"OTTO", b"\x00\x01\x00\x00", b"true")
    font = ImageFont.truetype(str(FONT), 12)
    family, _style = font.getname()
    assert "Fusion Pixel" in family
    assert "zh_hans" in family
    missing = bytes(font.getmask("\uffff", mode="L"))
    signatures = []
    for char in CJK:
        raw = bytes(font.getmask(char, mode="L"))
        assert sum(raw) > 20
        assert raw != missing
        signatures.append(raw)
    assert len(set(signatures)) == len(CJK)
    digits = [bytes(font.getmask(char, mode="L")) for char in "0123456789"]
    assert len(set(digits)) == 10
    assert sum(bytes(font.getmask("·", mode="L"))) > 0
    bbox = font.getbbox(SAMPLE)
    assert bbox is not None and bbox[2] - bbox[0] > 180

    image = Image.new("L", (bbox[2] + 8, bbox[3] + 8), 0)
    ImageDraw.Draw(image).text((4 - bbox[0], 4 - bbox[1]), SAMPLE, font=font, fill=255)
    assert int(np.array(image).sum()) > 2000

    license_text = LICENSE.read_text(encoding="utf-8")
    assert "SIL Open Font License" in license_text
    assert "TakWolf" in license_text
    assert "Fusion Pixel" in license_text
    notice = NOTICES.read_text(encoding="utf-8")
    assert "https://github.com/TakWolf/fusion-pixel-font" in notice
    assert "https://openfontlicense.org" in notice
    assert "TakWolf" in notice
    assert "OFL" in notice
    assert "fonts/default.ttf" in notice
    assert "msyh" not in notice.lower()
    assert "simhei" not in notice.lower()
