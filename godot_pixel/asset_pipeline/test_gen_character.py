"""Contract checks for the deterministic character generator."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gen_character as gc
import pixelize

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "library" / "characters"
BASE = {
    "gender": "f",
    "age": "adult",
    "build": "regular",
    "skin": "light",
    "hair_style": "long",
    "hair_color": "black",
    "top": "hoodie",
    "top_color": "gray",
    "bottom": "skirt",
    "bottom_color": "navy",
    "shoes_color": "blue",
    "accessory": "none",
}


def _persona(**overrides) -> dict:
    persona = dict(BASE)
    persona.update(overrides)
    return persona


def _palette():
    return pixelize.load_palette("character")


def _cell(sheet: Image.Image, row: int, column: int) -> np.ndarray:
    x, y = column * 48, row * 64
    return np.asarray(sheet.crop((x, y, x + 48, y + 64)))


def _opaque(image: np.ndarray) -> np.ndarray:
    return image[..., 3] == 255


def _assert_binary_palette(image: Image.Image, palette) -> None:
    pixels = np.asarray(image)
    assert set(np.unique(pixels[..., 3]).tolist()) <= {0, 255}
    allowed = {tuple(int(part) for part in color) for color in palette.colors}
    flat = pixels.reshape(-1, 4)[:, :3]
    unique = {tuple(int(part) for part in color) for color in np.unique(flat, axis=0)}
    assert unique <= allowed


def _assert_outline(cell: np.ndarray, outline: tuple[int, int, int]) -> None:
    opaque = _opaque(cell)
    padded = np.pad(opaque, 1, constant_values=False)
    edge = np.zeros_like(opaque)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dx == dy == 0:
                continue
            edge |= ~padded[1 + dy:1 + dy + opaque.shape[0], 1 + dx:1 + dx + opaque.shape[1]]
    edge &= opaque
    assert edge.any()
    assert np.all(cell[edge][:, :3] == np.array(outline, dtype=np.uint8))


def _lowest_row(cell: np.ndarray) -> int:
    rows = np.flatnonzero(_opaque(cell).any(axis=1))
    assert rows.size
    return int(rows.max())


def test_character_palette_covers_contract_ramps():
    palette = _palette()
    assert palette.name == "character"
    assert 46 <= len(palette) <= 48
    assert len(set(palette.colors)) == len(palette)
    for role in ("outline", "shadow", "actor_tint"):
        assert role in palette.roles
    outline = palette.role("outline")[:3]
    assert outline in palette.colors
    assert outline[2] > outline[0] > outline[1]
    assert max(outline) < 48
    assert palette.roles["actor_tint"].lower() == "#ffffff"
    for skin in ("skin_light", "skin_tan", "skin_dark"):
        assert len(palette.ramps[skin]) == 2
    for name in gc.COLOR_NAMES:
        light, dark = palette.ramps[name]
        assert light in palette.colors and dark in palette.colors
        assert light != dark
    assert len(gc.COLOR_NAMES) == 18


def test_persona_char_id_is_canonical_sha1():
    persona = {"gender": "f", "age": "adult"}
    swapped = {"age": "adult", "gender": "f"}
    canonical = json.dumps(persona, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    expected = "p_" + hashlib.sha1(canonical.encode("utf-8")).hexdigest()[:10]
    assert gc.persona_char_id(persona) == expected
    assert gc.persona_char_id(swapped) == expected
    assert len(expected) == 12
    assert gc.persona_char_id({"gender": "m", "age": "adult"}) != expected


def test_build_character_writes_a_contract_pack(tmp_path: Path):
    persona = _persona()
    document = gc.build_character(persona, tmp_path, name="林岚")
    saved = json.loads((tmp_path / "character.json").read_text(encoding="utf-8"))
    assert document == saved
    assert saved["schema_version"] == 1
    assert saved["char_id"] == gc.persona_char_id(persona)
    assert saved["char_id"] == gc.persona_char_id(saved["persona"])
    assert saved["name"] == "林岚"
    assert saved["tags"] == ["女", "青年", "连帽衫"]
    assert saved["cell"] == [48, 64]
    assert saved["foot"] == [24, 60]
    assert saved["height_px"] == 54
    palette = _palette()
    sheet = Image.open(tmp_path / "sheet.png")
    preview = Image.open(tmp_path / "preview.png")
    assert sheet.size == (48 * 6, 64 * 12)
    assert preview.size == (sheet.width * 2, sheet.height * 2)
    _assert_binary_palette(sheet, palette)
    _assert_binary_palette(preview, palette)
    source = json.loads((tmp_path / "source.json").read_text(encoding="utf-8"))
    payload = json.dumps(persona, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    assert source["origin"] == "generated"
    assert source["input_hash"] == hashlib.sha1(payload.encode("utf-8")).hexdigest()
    assert source["created_at"] == "2026-12-03T00:00:00Z"


def test_actions_and_grounded_feet(tmp_path: Path):
    document = gc.build_character(_persona(), tmp_path)
    expected = {
        "idle": {"row": 0, "frames": 2, "fps": 2, "loop": True},
        "walk": {"row": 1, "frames": 6, "fps": 8, "loop": True, "stride_px": 4},
        "reach": {"row": 2, "frames": 2, "fps": 6, "loop": False},
        "use": {"row": 3, "frames": 2, "fps": 6, "loop": False},
        "react": {"row": 4, "frames": 2, "fps": 6, "loop": False},
        "sit": {"row": 5, "frames": 1, "fps": 1, "loop": False},
        "talk": {"row": 6, "frames": 2, "fps": 6, "loop": True},
        "phone": {"row": 7, "frames": 2, "fps": 4, "loop": True},
        "drink": {"row": 8, "frames": 2, "fps": 6, "loop": False},
        "wave": {"row": 9, "frames": 2, "fps": 6, "loop": True},
        "sad": {"row": 10, "frames": 2, "fps": 2, "loop": True},
        "run": {"row": 11, "frames": 6, "fps": 10, "loop": True, "stride_px": 6},
    }
    sheet = Image.open(tmp_path / "sheet.png")
    outline = _palette().role("outline")[:3]
    highlight = _palette().role("highlight")[:3]
    for name, spec in expected.items():
        action = document["actions"][name]
        for key, value in spec.items():
            assert action[key] == value
        if name in {"reach", "use", "phone", "drink"}:
            assert len(action["hand"]) == spec["frames"]
            assert all(len(point) == 2 and 0 <= point[0] < 48 and 0 <= point[1] < 64 for point in action["hand"])
        for column in range(spec["frames"]):
            cell = _cell(sheet, spec["row"], column)
            assert _opaque(cell).any()
            if name in {"idle", "walk"}:
                assert _lowest_row(cell) == 60
                assert cell[60, 24, 3] == 255
                rows = np.flatnonzero(_opaque(cell).any(axis=1))
                assert int(rows.max() - rows.min() + 1) == document["height_px"]
                _assert_outline(cell, outline)
        if spec["frames"] < 6:
            assert not _opaque(_cell(sheet, spec["row"], spec["frames"])).any()
    idle = _cell(sheet, 0, 0)
    assert np.any(np.all(idle[..., :3] == highlight, axis=-1) & _opaque(idle))
    assert not np.array_equal(_cell(sheet, 0, 0), _cell(sheet, 0, 1))
    assert not np.array_equal(_cell(sheet, 1, 0), _cell(sheet, 1, 3))


def test_heights_follow_age_and_build(tmp_path: Path):
    cases = [
        ({"age": "child", "build": "slim"}, 41),
        ({"age": "child", "build": "heavy"}, 41),
        ({"age": "teen", "build": "regular"}, 49),
        ({"age": "teen", "build": "heavy"}, 49),
        ({"age": "adult", "build": "slim"}, 53),
        ({"age": "adult", "build": "regular"}, 54),
        ({"age": "adult", "build": "heavy"}, 55),
        ({"age": "senior", "build": "slim"}, 53),
        ({"age": "senior", "build": "heavy"}, 54),
    ]
    for overrides, height in cases:
        out = tmp_path / f"{overrides['age']}_{overrides['build']}"
        document = gc.build_character(_persona(**overrides), out)
        assert document["height_px"] == height
        cell = _cell(Image.open(out / "sheet.png"), 0, 0)
        rows = np.flatnonzero(_opaque(cell).any(axis=1))
        assert int(rows.max() - rows.min() + 1) == height


def test_catalog_of_looks_stays_inside_the_palette(tmp_path: Path):
    palette = _palette()
    variants = [_persona()]
    variants += [_persona(hair_style=style) for style in gc.HAIR_STYLES]
    variants += [_persona(top=top, bottom="long_skirt" if top == "dress" else "pants") for top in gc.TOPS]
    variants += [_persona(bottom=bottom) for bottom in gc.BOTTOMS]
    variants += [_persona(accessory=accessory) for accessory in gc.ACCESSORIES]
    variants += [_persona(skin=skin) for skin in gc.SKINS]
    variants += [_persona(build=build) for build in gc.BUILDS]
    variants += [_persona(age=age) for age in gc.AGES]
    variants += [_persona(top_color=color, hair_color=color, bottom_color=color, shoes_color=color) for color in gc.COLOR_NAMES]
    variants.append(_persona(top_color="#12ab34", hair_color="#abcdef", bottom_color="#654321"))
    seen = set()
    for index, persona in enumerate(variants):
        out = tmp_path / str(index)
        gc.build_character(persona, out)
        sheet = Image.open(out / "sheet.png")
        _assert_binary_palette(sheet, palette)
        seen.add(hashlib.sha1(sheet.tobytes()).hexdigest())
    assert len(seen) > 20


def test_two_tone_and_distinct_silhouettes(tmp_path: Path):
    palette = _palette()
    out = tmp_path / "shaded"
    gc.build_character(_persona(top_color="sky", bottom_color="navy"), out)
    pixels = np.asarray(Image.open(out / "sheet.png"))
    opaque = pixels[_opaque(pixels)][:, :3]
    for name in ("sky", "navy"):
        light, dark = palette.ramps[name]
        assert any(np.array_equal(color, light) for color in opaque)
        assert any(np.array_equal(color, dark) for color in opaque)
    short = tmp_path / "short"
    long = tmp_path / "long"
    gc.build_character(_persona(hair_style="short", gender="m"), short)
    gc.build_character(_persona(hair_style="long", gender="f"), long)
    assert Image.open(short / "sheet.png").tobytes() != Image.open(long / "sheet.png").tobytes()


def test_override_id_and_reject_bad_persona(tmp_path: Path):
    document = gc.build_character(_persona(), tmp_path, char_id="office_boss", tags=["老板"])
    assert document["char_id"] == "office_boss"
    assert document["tags"] == ["老板"]
    with pytest.raises(ValueError):
        gc.build_character(_persona(hair_style="mohawk"), tmp_path / "bad")
    with pytest.raises(ValueError):
        gc.build_character(_persona(top_color="crimson"), tmp_path / "bad-color")


def test_repeat_builds_match(tmp_path: Path):
    first = tmp_path / "a"
    second = tmp_path / "b"
    gc.build_character(_persona(gender="m", hair_style="spiky", top="suit"), first, name="甲")
    gc.build_character(_persona(gender="m", hair_style="spiky", top="suit"), second, name="甲")
    for filename in ("character.json", "sheet.png", "preview.png", "source.json"):
        assert (first / filename).read_bytes() == (second / filename).read_bytes()


def test_cli_persona_file(tmp_path: Path):
    persona_path = tmp_path / "persona.json"
    persona_path.write_text(json.dumps(_persona()), encoding="utf-8")
    out = tmp_path / "cli"
    assert gc.main(["--persona", str(persona_path), "--out", str(out), "--name", "林岚"]) == 0
    assert json.loads((out / "character.json").read_text(encoding="utf-8"))["name"] == "林岚"


def test_starter_library_characters():
    expected = {
        "office_worker_m": ("男职员", 54),
        "office_worker_f": ("女职员", 53),
        "office_boss": ("老板", 54),
        "boss_m": ("男老板", 55),
        "student_f": ("女学生", 49),
        "clerk_f": ("女店员", 54),
        "elder_m": ("老人", 53),
    }
    palette = _palette()
    outline = palette.role("outline")[:3]
    for char_id, (name, height) in expected.items():
        folder = LIBRARY / char_id
        document = json.loads((folder / "character.json").read_text(encoding="utf-8"))
        assert document["char_id"] == char_id
        assert document["name"] == name
        assert document["height_px"] == height
        assert document["foot"] == [24, 60]
        assert set(document["actions"]) == set(gc.ACTION_ORDER)
        sheet = Image.open(folder / "sheet.png")
        assert sheet.size == (48 * 6, 64 * 12)
        _assert_binary_palette(sheet, palette)
        _assert_binary_palette(Image.open(folder / "preview.png"), palette)
        for action in ("idle", "walk"):
            spec = document["actions"][action]
            for column in range(spec["frames"]):
                cell = _cell(sheet, spec["row"], column)
                assert _lowest_row(cell) == 60
                assert cell[60, 24, 3] == 255
                _assert_outline(cell, outline)
        source = json.loads((folder / "source.json").read_text(encoding="utf-8"))
        assert source["origin"] == "generated"
