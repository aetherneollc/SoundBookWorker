"""Nano Banana sprite sheets: keyed cells, traced packs, and the pixel_cast switch."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image, ImageDraw

PIPELINE = Path(__file__).resolve().parent
ROOT = PIPELINE.parents[1]
sys.path.insert(0, str(PIPELINE))
sys.path.insert(0, str(ROOT / "godot_pixel"))
sys.path.insert(0, str(ROOT / "renderer"))

import banana_sprites as banana  # noqa: E402
import pixel_cast  # noqa: E402
from qc_pixels import qc_character  # noqa: E402

FAKE_KEY = "AIzaSyUnitTestSecretKeyShouldNotLeak"


def _figure(width, height, *, legs="apart", sword=False, claws=False, prone=False, marker=False, color=(46, 72, 112)) -> Image.Image:
    image = Image.new("RGBA", (width, height), (255, 0, 255, 255))
    draw = ImageDraw.Draw(image)
    if prone:
        draw.rounded_rectangle((6, height // 2 - 8, width - 6, height // 2 + 8), radius=3, fill=color + (255,))
        return image
    cx, top, bot = width // 2, 8, height - 6
    draw.ellipse((cx - 8, top, cx + 8, top + 16), fill=(36, 28, 32, 255))
    draw.rectangle((cx - 6, top + 14, cx + 6, bot - 22), fill=color + (255,))
    if legs == "cross":
        draw.rectangle((cx - 4, bot - 24, cx + 4, bot), fill=(32, 34, 48, 255))
    elif legs == "left":
        draw.rectangle((cx - 14, bot - 24, cx - 2, bot), fill=(32, 34, 48, 255))
        draw.rectangle((cx + 2, bot - 24, cx + 10, bot), fill=(32, 34, 48, 255))
    else:
        draw.rectangle((cx - 16, bot - 22, cx - 4, bot), fill=(32, 34, 48, 255))
        draw.rectangle((cx + 2, bot - 24, cx + 16, bot), fill=(32, 34, 48, 255))
    if sword:
        draw.rectangle((cx + 4, top + 28, width - 8, top + 34), fill=(142, 64, 42, 255))
        draw.rectangle((width - 14, top + 30, width - 6, top + 36), fill=(176, 36, 40, 255))
    if claws:
        for offset in (-10, 0, 10):
            y = top + 36 + offset
            draw.line((cx + 10, y, width - 6, y), fill=(230, 220, 200, 255), width=3)
            draw.ellipse((width - 12, y - 3, width - 4, y + 3), fill=(186, 48, 96, 255))
    if marker:
        draw.rectangle((cx + 2, top + 24, cx + 14, top + 36), fill=(0, 255, 255, 255))
    return image


def _board(kind: str) -> Image.Image:
    cell_w, cell_h = 110, 180
    board = Image.new("RGBA", (cell_w * 4, cell_h * 2), (255, 0, 255, 255))
    legs = ["apart", "cross", "cross", "left", "apart", "apart", "apart", "apart"]
    for index in range(8):
        col, row = index % 4, index // 4
        if kind == "wide":
            figure = _figure(96, 54)
        elif kind == "combat" and index == 7:
            figure = _figure(cell_w - 16, 36, prone=True)
        elif kind == "combat" and index == 3:
            figure = Image.new("RGBA", (150, 150), (255, 0, 255, 255))
            draw = ImageDraw.Draw(figure)
            draw.rectangle((28, 16, 48, 140), fill=(46, 72, 112, 255))
            draw.rectangle((40, 70, 146, 78), fill=(142, 64, 42, 255))
            draw.rectangle((136, 66, 148, 82), fill=(176, 36, 40, 255))
        elif kind == "combat":
            figure = _figure(cell_w - 18, cell_h - 20, legs=legs[index], sword=True)
        elif kind == "claws" and index == 7:
            figure = _figure(cell_w - 16, 36, prone=True)
        elif kind == "claws":
            figure = _figure(cell_w - 18, cell_h - 20, legs=legs[index], claws=True)
        elif kind == "grip":
            figure = _figure(cell_w - 28, cell_h - 20, legs=legs[index], marker=True)
        else:
            figure = _figure(cell_w - 28, cell_h - 20, legs=legs[index])
        board.alpha_composite(figure, (col * cell_w + 8, row * cell_h + 8))
    return board


def _install_generator(monkeypatch, tmp_path, *, fail_unarmed_once=False):
    monkeypatch.setattr(banana, "CACHE", tmp_path / "banana-cache")
    state = {"unarmed": 0}

    def fake(prompt, out, *, references=None, model, aspect_ratio, seed, tag, meter):
        del references, model, aspect_ratio, seed
        out.parent.mkdir(parents=True, exist_ok=True)
        if "UNARMED SPRITE SHEET" in prompt:
            state["unarmed"] += 1
            image = _board("wide") if fail_unarmed_once and "STRICTER SIDE PROFILE" not in prompt else _board("unarmed")
        elif "COMBAT SPRITE SHEET" in prompt:
            image = _board("claws") if "yao_claw" in tag or "talons" in prompt else _board("combat")
        elif "GRIP SPRITE SHEET" in prompt:
            image = _board("grip")
        elif "WEAPON REFERENCE" in prompt:
            image = _figure(120, 220, claws="talons" in prompt or "yao" in tag, sword="sword" in prompt or "peachwood" in tag)
        elif "PROP" in prompt:
            image = Image.new("RGBA", (64, 64), (255, 0, 255, 255))
            ImageDraw.Draw(image).rectangle((16, 20, 48, 44), fill=(150, 90, 40, 255))
        else:
            image = _figure(120, 220)
        image.convert("RGB").save(out)
        meter.add(cached=False)
        return out

    monkeypatch.setattr(banana, "generate_png", fake)
    return state


def test_magenta_key_keeps_a_binary_figure(tmp_path):
    path = tmp_path / "fig.png"
    _figure(80, 140).convert("RGB").save(path)
    rgb = banana._rgb_of(path)
    mask, _clean = banana.key_rgb(rgb)
    assert not mask[0, 0]
    assert mask.any()
    assert set(np.unique(mask.astype(np.uint8))).issubset({0, 1})


def test_split_finds_eight_side_view_cells(tmp_path):
    path = tmp_path / "board.png"
    _board("unarmed").convert("RGB").save(path)
    poses = banana.split_pose_board(path)
    assert len(poses) == 8
    assert all(banana.figure_aspect(pose) < 0.78 for pose in poses[:7])


def test_a_wide_squat_is_front_facing():
    wide = _figure(90, 50)
    tall = _figure(40, 120)
    assert banana.figure_aspect(wide) > 0.78
    assert banana.figure_aspect(tall) < 0.78


def test_a_club_is_cut_into_separated_talons():
    frame = np.zeros((96, 64, 4), dtype=np.uint8)
    frame[20:92, 22:40] = (40, 50, 80, 255)
    frame[48:66, 40:62] = (20, 20, 24, 255)
    cut, gaps = banana.separate_claws(frame)
    assert gaps
    opened = banana.reopen_gaps(cut, gaps)
    tip = (opened[48:66, 50:62, 3] == 255).astype(np.uint8)
    count, _, stats, _ = cv2.connectedComponentsWithStats(tip, connectivity=8)
    pieces = [i for i in range(1, count) if int(stats[i, cv2.CC_STAT_AREA]) >= 2]
    assert len(pieces) >= 2


def test_front_facing_board_is_retried_once(monkeypatch, tmp_path):
    state = _install_generator(monkeypatch, tmp_path, fail_unarmed_once=True)
    casting = {
        "char_id": "side_retry",
        "appearance": "a tall man in a blue coat",
        "seed": 3,
        "meta": {"name": "侧身", "era": "modern", "world": "urban", "persona": {"age": "adult", "gender": "m"}},
    }
    report = banana.make_banana_character(casting, model="gemini-2.5-flash-image", library=tmp_path)
    assert state["unarmed"] == 2
    assert report["api_calls"] == 3
    meta = json.loads((tmp_path / "side_retry" / "character.json").read_text(encoding="utf-8"))
    assert meta["style_tier"] == "traced_v1"
    assert meta["actions"]["walk"]["frames"] >= 4
    assert meta["actions"]["walk"]["stride_px"] >= 2


def test_traced_pack_passes_qc_and_the_screenplay_walk_rule(monkeypatch, tmp_path):
    _install_generator(monkeypatch, tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)
    report = banana.make_banana_character(
        banana.casting_tao_xuanqing(), model="gemini-2.5-flash-image", library=tmp_path,
    )
    folder = tmp_path / "tao_xuanqing"
    qc = qc_character(folder)
    assert qc["ok"], qc["issues"]
    meta = json.loads((folder / "character.json").read_text(encoding="utf-8"))
    walk = meta["actions"]["walk"]
    assert meta["style_tier"] == "traced_v1"
    assert meta["height_px"] == 75
    assert meta["cell"] == [64, 96] and meta["foot"] == [32, 92]
    assert walk["frames"] >= 4 and walk["stride_px"]
    for name in ("slash", "parry", "dodge_back", "hit", "die"):
        assert name in meta["actions"]
    assert meta["actions"]["slash"]["reach_px"] > meta["actions"]["parry"]["reach_px"]
    assert isinstance(meta["actions"]["slash"]["contact"], int)
    assert meta["actions"]["dodge_back"]["end_shift_px"] < 0
    sheet = Image.open(folder / "sheet.png").convert("RGBA")
    alpha = np.asarray(sheet)[..., 3]
    assert set(np.unique(alpha).tolist()).issubset({0, 255})
    cell_w, cell_h = meta["cell"]
    for spec in meta["actions"].values():
        if spec["frames"] < 2:
            continue
        row = spec["directions"]["side"]["row"]
        cells = [
            sheet.crop((i * cell_w, row * cell_h, (i + 1) * cell_w, (row + 1) * cell_h)).convert("L")
            for i in range(spec["frames"])
        ]
        moved = max(
            int(np.abs(np.asarray(cells[i - 1], dtype=np.int16) - np.asarray(cells[i], dtype=np.int16)).sum())
            for i in range(1, len(cells))
        )
        assert moved > 0
    source = (folder / "source.json").read_text(encoding="utf-8")
    assert "google_gemini_banana" in source
    assert FAKE_KEY not in source
    assert report["api_calls"] == 4
    assert (folder / "reference.peachwood_sword.png").is_file()
    assert (folder / "variants" / "peachwood_sword.png").is_file()


def test_faceless_sheet_claws_are_not_one_club(monkeypatch, tmp_path):
    _install_generator(monkeypatch, tmp_path)
    banana.make_banana_character(banana.casting_faceless_clerk(), model="gemini-2.5-flash-image", library=tmp_path)
    folder = tmp_path / "faceless_clerk"
    qc = qc_character(folder)
    assert qc["ok"], qc["issues"]
    meta = json.loads((folder / "character.json").read_text(encoding="utf-8"))
    sheet = np.asarray(Image.open(folder / "variants" / "yao_claw.png").convert("RGBA"))
    cell_w, cell_h = meta["cell"]
    row = meta["actions"]["aim"]["directions"]["side"]["row"]
    frame = sheet[row * cell_h:(row + 1) * cell_h, :cell_w]
    forward = frame[:, 36:, 3] == 255
    count, _, stats, _ = cv2.connectedComponentsWithStats(forward.astype(np.uint8), connectivity=8)
    pieces = [i for i in range(1, count) if int(stats[i, cv2.CC_STAT_AREA]) >= 2]
    assert len(pieces) >= 2


def test_prop_is_written_outside_the_library(monkeypatch, tmp_path):
    _install_generator(monkeypatch, tmp_path)
    dest = tmp_path / "props" / "peach_charm"
    report = banana.make_banana_prop(
        "peach_charm", "a small carved peachwood charm", [24, 16],
        {"default": {"row": 0, "frames": 1, "fps": 1, "loop": False}},
        model="gemini-2.5-flash-image", dest=dest, title="桃木符",
    )
    sheet = np.asarray(Image.open(dest / "sheet.png").convert("RGBA"))
    assert sheet.shape[:2] == (16, 24)
    assert set(np.unique(sheet[..., 3]).tolist()).issubset({0, 255})
    prop = json.loads((dest / "prop.json").read_text(encoding="utf-8"))
    assert prop["prop_id"] == "peach_charm" and prop["cell"] == [24, 16]
    assert "library" not in Path(report["folder"]).parts or dest == Path(report["folder"])
    assert not (ROOT / "godot_pixel" / "library" / "props" / "peach_charm").exists()


def test_omitted_sprite_provider_stays_on_fal(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)
    monkeypatch.delenv("PIXEL_SPRITE_PROVIDER", raising=False)
    assert pixel_cast.sprite_provider_of({}, {}) == "fal"
    assert pixel_cast.sprite_provider_of({"sprite_provider": "gemini_banana"}, {}) == "gemini_banana"
    assert pixel_cast.banana_model_of({}, {"banana_model": "gemini-3-pro-image-preview"}) == "gemini-3-pro-image-preview"
    monkeypatch.setattr(pixel_cast, "_gemini_configured", lambda: False)
    assert pixel_cast.sprite_provider_of({"sprite_provider": "auto"}, {}) == "fal"
    monkeypatch.setattr(pixel_cast, "_gemini_configured", lambda: True)
    assert pixel_cast.sprite_provider_of({"sprite_provider": "auto"}, {}) == "gemini_banana"


def test_gemini_banana_make_does_not_call_fal(monkeypatch, tmp_path):
    library = tmp_path / "library"
    pipeline = tmp_path / "pipeline"
    (pipeline / "casting").mkdir(parents=True)
    (library / "characters").mkdir(parents=True)
    monkeypatch.setattr(pixel_cast, "LIBRARY", library)
    monkeypatch.setattr(pixel_cast, "PIPELINE", pipeline)
    monkeypatch.setattr(pixel_cast, "gemini_key", lambda: "test-key")
    monkeypatch.setattr(pixel_cast, "fal_key", lambda: pytest.fail("fal was called"))
    monkeypatch.setattr(pixel_cast, "face_closeup", lambda casting: pytest.fail("close-up was filmed"))

    def fake_banana(casting, model=None, library=None):
        folder = Path(library) / casting["char_id"]
        folder.mkdir(parents=True)
        (folder / "character.json").write_text(json.dumps({
            "char_id": casting["char_id"], "art_family": "pixel_v3", "actions": {"idle": {}, "walk": {}},
        }), encoding="utf-8")
        return {"clips_rejected": {}, "api_calls": 4, "estimated_cost_usd": 0.156}

    monkeypatch.setattr(banana, "make_banana_character", fake_banana)
    entry = {
        "char": "tao_xuanqing", "name": "陶玄清", "weapon": "peachwood_sword",
        "sprite_provider": "gemini_banana", "banana_model": "gemini-2.5-flash-image",
        "casting": {"appearance": "a daoist in a slate coat", "age": "42", "gender": "m"},
    }
    told = pixel_cast.make("dao", entry, {"theme": "urban", "sequences": [], "sprite_provider": "gemini_banana"})
    assert told["sprite_provider"] == "gemini_banana"
    assert told["api_calls"] == 4
    assert (library / "characters" / "tao_xuanqing" / "needs.json").is_file()


def test_omitted_provider_still_films_with_fal(monkeypatch, tmp_path):
    library = tmp_path / "library"
    pipeline = tmp_path / "pipeline"
    (pipeline / "casting").mkdir(parents=True)
    (library / "characters").mkdir(parents=True)
    monkeypatch.setattr(pixel_cast, "LIBRARY", library)
    monkeypatch.setattr(pixel_cast, "PIPELINE", pipeline)
    monkeypatch.setattr(pixel_cast, "face_closeup", lambda casting: None)
    called = {}

    def fake_fal():
        called["fal"] = True
        return "fal-key"

    def fake_make(path):
        called["make"] = Path(path).name
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        folder = library / "characters" / data["char_id"]
        folder.mkdir(parents=True)
        (folder / "character.json").write_text(json.dumps({
            "char_id": data["char_id"], "art_family": "pixel_v3", "actions": {},
        }), encoding="utf-8")
        return {"clips_rejected": {}}

    monkeypatch.setattr(pixel_cast, "fal_key", fake_fal)
    import make_character
    monkeypatch.setattr(make_character, "make", fake_make)
    entry = {"char": "plain_man", "name": "路人", "casting": {"appearance": "a man in a grey coat"}}
    pixel_cast.make("extra", entry, {"theme": "urban", "sequences": []})
    assert called == {"fal": True, "make": "plain_man.json"}
