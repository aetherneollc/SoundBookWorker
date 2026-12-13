"""Declarative library metadata used by the pixel QC loop."""

import json
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent
LIBRARY = ROOT / "library"

# Traced hard-pixel v3, painted r2 boards, procedural cinematic sheets, LPC, and the
# user-authored raincoat share a family only when the pixels come from the same pipeline.
PIXEL_V3 = "pixel_v3"
PIXEL_R2 = "pixel_r2"


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _iso_scenes():
    return sorted((LIBRARY / "scenes").glob("iso_*/scene.json"))


def _characters():
    return sorted((LIBRARY / "characters").glob("*/character.json"))


def test_iso_maps_declare_nonempty_shows():
    scenes = _iso_scenes()
    assert scenes, "expected iso_* overview maps"
    for path in scenes:
        shows = _load(path).get("shows")
        assert isinstance(shows, list) and shows, path.parent.name
        assert all(isinstance(item, str) and item.strip() for item in shows), path.parent.name


def test_wasteland_and_ming_vistas_name_landmarks_not_closeups():
    wasteland = _load(LIBRARY / "scenes" / "iso_wasteland_stronghold" / "scene.json")
    assert wasteland["shows"] == ["公路", "废土要塞", "装甲车", "沙地", "碉堡"]
    assert "城门正门灯" not in wasteland["shows"]
    assert "西侧墙根红灯" not in wasteland["shows"]

    ming = _load(LIBRARY / "scenes" / "iso_ming_walled_city" / "scene.json")
    assert ming["shows"]
    assert "城门正门灯" not in ming["shows"]
    assert "西侧墙根红灯" not in ming["shows"]
    forbids = ming.get("forbids", [])
    assert "城门正门灯" in forbids
    assert "西侧墙根红灯" in forbids


def test_every_character_declares_an_art_family():
    paths = _characters()
    assert paths, "expected character packages"
    families = {}
    for path in paths:
        family = _load(path).get("art_family")
        assert isinstance(family, str) and family.strip(), path.parent.name
        families[path.parent.name] = family

    assert families["ming_soldier_v3"] == PIXEL_V3
    assert families["ming_courier_r2"] == PIXEL_V3

    v3 = {name: family for name, family in families.items() if name.endswith("_v3")}
    r2 = {name: family for name, family in families.items() if name.endswith("_r2")}
    assert v3 and set(v3.values()) == {PIXEL_V3}
    assert r2 and set(r2.values()) == {PIXEL_V3}

    assert families["ming_raider"] == families["raincoat_biker"] == "pixel_lpc"
    assert families["lin_raincoat"] == families["lin_raincoat_adult"]
    assert families["lin_raincoat"] != families["raincoat_biker"]
    cinematic = {
        "ming_soldier", "qing_bannerman", "apoc_survivor", "apoc_raider", "moto_rider",
    }
    assert len({families[name] for name in cinematic}) == 1
    assert families["ming_soldier"] != families["ming_soldier_v3"]


def test_occluders_have_legal_pos_size_and_base_y():
    seen = 0
    for path in sorted((LIBRARY / "scenes").glob("*/scene.json")):
        occluders = _load(path).get("occluders", [])
        assert isinstance(occluders, list), path.parent.name
        for occ in occluders:
            seen += 1
            assert isinstance(occ, dict), path.parent.name
            pos = occ.get("pos")
            size = occ.get("size")
            base_y = occ.get("base_y")
            assert (
                isinstance(pos, list)
                and len(pos) == 2
                and all(isinstance(number, int) and not isinstance(number, bool) for number in pos)
            ), (path.parent.name, occ.get("id"))
            assert (
                isinstance(size, list)
                and len(size) == 2
                and all(isinstance(number, int) and not isinstance(number, bool) and number > 0 for number in size)
            ), (path.parent.name, occ.get("id"))
            assert isinstance(base_y, int) and not isinstance(base_y, bool), (path.parent.name, occ.get("id"))
            image = Image.open(path.parent / occ["file"])
            assert list(image.size) == size, (path.parent.name, occ.get("file"), image.size, size)
    assert seen >= 1


def _opaque_frame(sheet: Image.Image, cell: list, row: int) -> tuple[int, int] | None:
    width, height = int(cell[0]), int(cell[1])
    crop = sheet.crop((0, row * height, width, (row + 1) * height))
    box = crop.getbbox()
    if box is None:
        return None
    return (box[2] - box[0], box[3] - box[1])


def holdable_state_drifts(limit: float = 0.10) -> dict:
    """First frame of each state, compared in listed order. Ground and held drawing share the sheet."""
    drifts = {}
    for path in sorted((LIBRARY / "props").glob("*/prop.json")):
        data = _load(path)
        if data.get("holdable") is not True:
            continue
        cell = data["cell"]
        states = list(data["states"].items())
        if len(states) < 2:
            continue
        sheet = Image.open(path.parent / "sheet.png").convert("RGBA")
        measured = []
        for name, spec in states:
            size = _opaque_frame(sheet, cell, int(spec["row"]))
            if size is not None:
                measured.append((name, size))
        if len(measured) < 2:
            continue
        (left_name, left), (right_name, right) = measured[0], measured[1]
        width_delta = abs(left[0] - right[0]) / max(left[0], right[0])
        height_delta = abs(left[1] - right[1]) / max(left[1], right[1])
        if width_delta > limit or height_delta > limit:
            drifts[path.parent.name] = {
                "states": (left_name, right_name),
                "opaque": (left, right),
                "width_delta": width_delta,
                "height_delta": height_delta,
            }
    return drifts


def test_holdable_props_declare_a_cell_and_one_shared_sheet():
    holdable = 0
    for path in sorted((LIBRARY / "props").glob("*/prop.json")):
        data = _load(path)
        if data.get("holdable") is not True:
            continue
        holdable += 1
        cell = data.get("cell")
        assert isinstance(cell, list) and len(cell) == 2, path.parent.name
        assert all(isinstance(number, int) and not isinstance(number, bool) and number > 0 for number in cell)
        sheet = path.parent / "sheet.png"
        assert sheet.is_file(), path.parent.name
        image = Image.open(sheet)
        assert image.size[0] % cell[0] == 0 and image.size[1] % cell[1] == 0, path.parent.name
        assert not (path.parent / "held.png").exists()
        assert not (path.parent / "ground.png").exists()
    assert holdable >= 1
    # Folded vs open canopy, flashlight beam, burning talisman flame, and sword qi swing arc.
    assert set(holdable_state_drifts()) == {"umbrella", "flashlight", "talisman_paper", "peachwood_sword"}


def test_every_pixel_library_sprite_has_binary_alpha():
    """Every pixel-mode character sheet, variant, prop, scene plate, and closeup must use binary alpha (0 or 255)."""
    targets = (
        sorted((LIBRARY / "characters").glob("*/sheet.png"))
        + sorted((LIBRARY / "characters").glob("*/variants/*.png"))
        + sorted((LIBRARY / "props").glob("*/sheet.png"))
        + sorted((LIBRARY / "scenes").glob("*/bg.png"))
        + sorted((LIBRARY / "closeups").rglob("*.png"))
    )
    assert targets
    offenders = {}
    for png in targets:
        with Image.open(png) as im:
            hist = im.convert("RGBA").getchannel("A").histogram()
        semi = int(sum(hist[1:255]))
        if semi:
            offenders[png.relative_to(LIBRARY).as_posix()] = semi
    assert offenders == {}, f"semi-transparent (blurry/cross-faded) pixels in pixel library: {offenders}"


def test_carry_variants_preserve_solid_thighs_and_outline():
    """Regression guard: carry variants must never erode or cross-fade lower-body/thigh pixels."""
    actor = LIBRARY / "characters" / "apoc_survivor_v3"
    meta = _load(actor / "character.json")
    cw, ch = meta["cell"]
    foot_y = meta["foot"][1]
    thigh_top, thigh_bot = foot_y - 34, foot_y

    base = Image.open(actor / "sheet.png").convert("RGBA")
    carry = Image.open(actor / "variants" / "wasteland_filter_case.png").convert("RGBA")
    for act_name in ("idle", "walk", "run", "talk"):
        spec = meta["actions"][act_name]
        row = spec["directions"]["side"]["row"]
        frames = int(spec["frames"])
        box = (0, row * ch + thigh_top, frames * cw, row * ch + thigh_bot)
        base_opaque = base.crop(box).getchannel("A").histogram()[255]
        carry_opaque = carry.crop(box).getchannel("A").histogram()[255]
        assert carry_opaque >= int(base_opaque * 0.80), (act_name, carry_opaque, base_opaque)


def test_every_character_and_variant_has_continuous_unbroken_body():
    """Every frame of every character and variant must keep unbroken neck-to-hip scanline overlap."""
    import numpy as np

    skip_actions = {"die", "fall", "slash", "slash_heavy", "hit", "stagger"}
    for path in _characters():
        meta = _load(path)
        cw, ch = meta["cell"]
        pngs = [path.parent / "sheet.png"]
        vdir = path.parent / "variants"
        if vdir.is_dir():
            pngs.extend(sorted(vdir.glob("*.png")))
        for png in pngs:
            arr = np.asarray(Image.open(png).convert("RGBA"))[:, :, 3] >= 128
            for act_name, spec in (meta.get("actions") or {}).items():
                if act_name in skip_actions:
                    continue
                dirs = spec.get("directions") or {}
                side = dirs.get("side") or dirs.get("front")
                if not isinstance(side, dict) or type(side.get("row")) is not int:
                    continue
                row = side["row"]
                frames = int(spec.get("frames") or 1)
                for f in range(frames):
                    cell = arr[row * ch:(row + 1) * ch, f * cw:(f + 1) * cw]
                    ys = np.nonzero(cell.any(1))[0]
                    if len(ys) < 16:
                        continue
                    top, bot = int(ys.min()), int(ys.max())
                    span = bot - top + 1
                    for y in range(top + 6, top + int(span * 0.72)):
                        xs0 = np.nonzero(cell[y - 1])[0]
                        xs1 = np.nonzero(cell[y])[0]
                        assert len(xs0) and len(xs1), (path.parent.name, png.name, act_name, f, y)
                        ov = max(0, min(int(xs0.max()), int(xs1.max())) - max(int(xs0.min()), int(xs1.min())) + 1)
                        narrow = min(int(xs0.max() - xs0.min() + 1), int(xs1.max() - xs1.min() + 1))
                        assert ov / max(1, narrow) >= 0.60, (path.parent.name, png.name, act_name, f, y, ov, narrow)


