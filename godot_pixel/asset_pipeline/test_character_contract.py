"""Character Material Contract v2: marker fists, cell planting, and pack validation."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

PIPELINE = Path(__file__).resolve().parent
sys.path.insert(0, str(PIPELINE))

from character_contract import audit_library, main, validate  # noqa: E402
from sprite_finish import (  # noqa: E402
    OUTLINE,
    STD_CELL,
    STD_FOOT,
    WIDE_CELL,
    WIDE_FOOT,
    check_body_connectivity,
    choose_marker_color,
    detect_and_erase_marker,
    normalize_cell,
)

_BODY = (46, 72, 112, 255)
_SKIN = (224, 176, 144, 255)
_FILL = (70, 90, 140)


def test_contract_constants():
    assert STD_CELL == (96, 96) and STD_FOOT == (48, 92)
    assert WIDE_CELL == (128, 96) and WIDE_FOOT == (64, 92)
    assert OUTLINE == (24, 18, 30)


def test_choose_marker_color_default_cyan_and_cyan_outfit_switches_to_lime():
    assert choose_marker_color("brown coat, black hair") == ("pure bright cyan", (0, 255, 255))
    assert choose_marker_color("") == ("pure bright cyan", (0, 255, 255))
    assert choose_marker_color("a teal trench coat") == ("pure bright lime green", (0, 255, 0))
    assert choose_marker_color("他穿青色道袍")[1] == (0, 255, 0)
    assert choose_marker_color("蓝绿斗篷")[1] == (0, 255, 0)
    assert choose_marker_color("水蓝裙")[1] == (0, 255, 0)
    assert choose_marker_color(["#112233", "#00ffff"])[1] == (0, 255, 0)
    assert choose_marker_color({"colors": ["#112244", (0, 128, 128)]})[1] == (0, 255, 0)

    class _Palette:
        hex_colors = ["#223344", "#00FFFF"]

    assert choose_marker_color(_Palette())[1] == (0, 255, 0)
    assert choose_marker_color("cyan lime jacket")[1] == (255, 255, 0)
    assert choose_marker_color("cyan, lime, and yellow silk")[1] == (255, 0, 255)


def test_detect_and_erase_marker_centroid_fist_and_missing():
    image = np.zeros((96, 96, 4), dtype=np.uint8)
    image[20:93, 40:56] = _BODY
    image[36:49, 58:67] = _SKIN
    image[40:45, 70:75] = (0, 230, 240, 255)
    image[41:44, 71:74] = (0, 255, 255, 255)
    image[2, 2] = (0, 255, 255, 255)

    cleaned, grip = detect_and_erase_marker(image, (0, 255, 255))
    assert grip == [72, 42]
    assert isinstance(grip, list)
    assert cleaned is not image
    assert not _cyanish(cleaned).any()
    assert cleaned[2, 2, 3] == 0
    assert tuple(int(channel) for channel in cleaned[42, 72, :3]) == _SKIN[:3]
    assert tuple(int(channel) for channel in cleaned[41, 71, :3]) == OUTLINE
    assert set(np.unique(cleaned[..., 3]).tolist()) <= {0, 255}

    explicit, explicit_grip = detect_and_erase_marker(image, (0, 255, 255), skin_rgb=(210, 120, 90))
    assert explicit_grip == [72, 42]
    assert tuple(int(channel) for channel in explicit[42, 72, :3]) == (210, 120, 90)
    assert not _cyanish(explicit).any()

    lime = np.zeros((96, 96, 4), dtype=np.uint8)
    lime[18:93, 40:56] = _BODY
    lime[30:35, 20:25] = (30, 240, 20, 255)
    lime[31:34, 21:24] = (0, 255, 0, 255)
    lime[90, 90] = (0, 255, 0, 255)
    erased, lime_grip = detect_and_erase_marker(lime, (0, 255, 0), skin_rgb=(210, 160, 130))
    assert lime_grip == [22, 32]
    assert not _limeish(erased).any()
    assert erased[90, 90, 3] == 0
    assert erased[32, 22, 3] == 255

    plain = np.zeros((96, 96, 4), dtype=np.uint8)
    plain[20:93, 40:56] = _BODY
    untouched, missing = detect_and_erase_marker(plain, (0, 255, 255))
    assert missing is None
    assert untouched is not plain
    assert np.array_equal(untouched, plain)

    tiny = plain.copy()
    tiny[4, 4:7] = (0, 255, 255, 255)
    still, still_missing = detect_and_erase_marker(tiny, (0, 255, 255))
    assert still_missing is None
    assert np.array_equal(still, tiny)


def test_normalize_cell_plants_feet_scales_and_maps_grip():
    cell = np.zeros((96, 96, 4), dtype=np.uint8)
    cell[18:93, 36:61, :3] = _FILL
    cell[18:93, 36:61, 3] = 255
    planted, info = normalize_cell(cell, grip_xy=(50, 46))
    assert planted.shape == (96, 96, 4)
    assert info["grip"] == [50, 46]
    assert info["body_h"] == 75
    assert info["body_bottom"] == 92
    assert info["anchor_x"] == 48
    assert _bottom_anchor(planted) == 48
    assert int(np.nonzero(planted[..., 3] == 255)[0].max()) == 92
    assert int(np.nonzero(planted[..., 3] == 255)[0].max() - np.nonzero(planted[..., 3] == 255)[0].min() + 1) == 75
    assert tuple(int(channel) for channel in planted[92, 48, :3]) == OUTLINE
    assert tuple(int(channel) for channel in planted[50, 48, :3]) == _FILL
    assert set(np.unique(planted[..., 3]).tolist()) <= {0, 255}

    big = np.zeros((200, 80, 4), dtype=np.uint8)
    big[20:170, 10:40, :3] = _FILL
    big[20:170, 10:40, 3] = 255
    scaled, scaled_info = normalize_cell(big, grip_xy=(25, 94))
    assert scaled_info["body_h"] == 75
    assert scaled_info["body_bottom"] == 92
    assert scaled_info["anchor_x"] == 48
    assert scaled_info["grip"] == [48, 55]
    assert scaled[55, 48, 3] == 255
    crop = scaled_info["crop"]
    paste = scaled_info["paste"]
    size = scaled_info["scaled_size"]
    src_w = crop[2] - crop[0] + 1
    src_h = crop[3] - crop[1] + 1
    expect_x = int(round(paste[0] + (25 - crop[0] + 0.5) * size[0] / src_w - 0.5))
    expect_y = int(round(paste[1] + (94 - crop[1] + 0.5) * size[1] / src_h - 0.5))
    assert scaled_info["grip"] == [expect_x, expect_y]

    wide, wide_info = normalize_cell(big, cell=WIDE_CELL, foot=WIDE_FOOT, grip_xy=(25, 94))
    assert wide.shape == (WIDE_CELL[1], WIDE_CELL[0], 4)
    assert wide_info["body_bottom"] == 92
    assert wide_info["anchor_x"] == 64
    assert wide_info["grip"] == [64, 55]
    assert _bottom_anchor(wide) == 64

    odd = cell.copy()
    odd[18:93, 36:61, :3] = (80, 100, 150)
    snapped, _snapped_info = normalize_cell(odd, palette=[(70, 90, 140), OUTLINE])
    assert tuple(int(channel) for channel in snapped[50, 48, :3]) == (70, 90, 140)
    assert tuple(int(channel) for channel in snapped[92, 48, :3]) == OUTLINE

    calls = []

    def _quantize(image, palette):
        calls.append(palette)
        return image

    normalize_cell(cell, palette=["#466080"], quantize_fn=_quantize)
    assert calls == [["#466080"]]


def test_check_body_connectivity_passes_solid_and_flags_floating_claw():
    solid = np.zeros((96, 96, 4), dtype=np.uint8)
    solid[20:93, 40:56, :3] = _BODY[:3]
    solid[20:93, 40:56, 3] = 255
    report = check_body_connectivity(solid)
    assert report["connected"] is True
    assert report["component_count"] == 1
    assert report["detached_components"] == []

    diagonal = np.zeros((32, 32, 4), dtype=np.uint8)
    for offset in range(6):
        diagonal[4 + offset, 4 + offset, 3] = 255
    diagonal_report = check_body_connectivity(diagonal, min_fragment_px=1)
    assert diagonal_report["connected"] is True
    assert diagonal_report["component_count"] == 1

    floating = solid.copy()
    floating[30:35, 80:82, :3] = (220, 50, 60)
    floating[30:35, 80:82, 3] = 255
    flagged = check_body_connectivity(floating)
    assert flagged["connected"] is False
    assert flagged["component_count"] == 2
    assert flagged["detached_components"][0]["area"] == 10


@pytest.mark.parametrize("style", ["anchors", "action"])
def test_validate_passes_v2_with_measured_grips(tmp_path, style):
    folder = _pack(tmp_path / "ada", grip_style=style)
    report = validate(folder)
    assert report["errors"] == []
    assert report["ok"] is True
    assert report["contract_ok"] is True
    assert report["schema_version"] == 2
    assert report["legacy_v1"] is False
    assert report["provider"] == "unit_test"
    assert report["char_id"] == "ada"
    assert report["present_grip_variants"] == ["grip_chest", "grip_forward"]
    assert report["missing_grip_variants"] == []
    assert report["natural_weapons"] is None
    assert report["stats"]["min_body_h"] == 75
    assert report["stats"]["max_body_h"] == 75


def test_validate_rejects_hardcoded_hand(tmp_path):
    report = validate(_pack(tmp_path / "stiff", constant_hand=True))
    assert report["ok"] is False
    assert report["contract_ok"] is False
    assert any("hand" in err and "57" in err and "54" in err for err in report["errors"])
    assert any("foot+[9, -38]" in err for err in report["errors"])
    assert not any("grip" in err for err in report["errors"])
    assert not any("detached" in err for err in report["errors"])
    assert not any("body height" in err for err in report["errors"])


def test_validate_rejects_missing_grip_variant(tmp_path):
    report = validate(_pack(tmp_path / "onehand", drop_grips=("grip_forward",)))
    assert report["contract_ok"] is False
    assert report["missing_grip_variants"] == ["grip_forward"]
    assert report["present_grip_variants"] == ["grip_chest"]
    assert any("grip_forward" in err and "missing" in err for err in report["errors"])


def test_validate_rejects_null_grip_anchor(tmp_path):
    report = validate(_pack(tmp_path / "nullg", null_grip=True))
    assert report["contract_ok"] is False
    assert any("grip" in err and "missing" in err for err in report["errors"])


def test_validate_rejects_detached_weapon_fragment(tmp_path):
    report = validate(_pack(tmp_path / "claw", weapon_fragment=True))
    assert report["contract_ok"] is False
    assert report["natural_weapons"] == ["sword"]
    assert any("detached" in err and "sword" in err for err in report["errors"])
    assert not any(err.startswith("sheet ") for err in report["errors"])


@pytest.mark.parametrize("cell,foot", [((64, 96), (32, 92)), ((136, 96), (68, 92))])
def test_validate_rejects_nonstandard_cell(tmp_path, cell, foot):
    report = validate(_pack(tmp_path / "odd", cell=cell, foot=foot))
    assert report["contract_ok"] is False
    assert any("cell" in err and str(cell[0]) in err for err in report["errors"])


def test_validate_rejects_body_height(tmp_path):
    folder = _pack(tmp_path / "short")
    with Image.open(folder / "sheet.png") as image:
        sheet = np.array(image.convert("RGBA"))
    sheet[:] = 0
    cell_w, cell_h = STD_CELL
    for row in range(sheet.shape[0] // cell_h):
        for col in range(sheet.shape[1] // cell_w):
            y0 = row * cell_h + 43
            x0 = col * cell_w + 36
            sheet[y0:y0 + 50, x0:x0 + 25, :3] = _FILL
            sheet[y0:y0 + 50, x0:x0 + 25, 3] = 255
    Image.fromarray(sheet, "RGBA").save(folder / "sheet.png")
    report = validate(folder)
    assert report["contract_ok"] is False
    assert any("body height" in err for err in report["errors"])


def test_validate_reports_legacy_v1(tmp_path):
    report = validate(_pack(tmp_path / "clerk", schema=1))
    assert report["ok"] is True
    assert report["errors"] == []
    assert report["legacy_v1"] is True
    assert report["schema_version"] == 1
    assert report["contract_ok"] is False
    assert set(report["missing_grip_variants"]) == {"grip_chest", "grip_forward"}
    assert any("schema_version 1" in warning for warning in report["warnings"])


def test_audit_library_and_cli(tmp_path, capsys):
    root = tmp_path / "characters"
    _pack(root / "ada")
    _pack(root / "bea", constant_hand=True)
    reports = audit_library(root)
    by_id = {item["char_id"]: item for item in reports}
    assert by_id["ada"]["contract_ok"] is True
    assert by_id["bea"]["ok"] is False
    single = audit_library(root / "ada")
    assert len(single) == 1 and single[0]["contract_ok"] is True

    assert main([str(root / "ada")]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert payload["contract_ok"] is True
    assert payload["results"][0]["char_id"] == "ada"

    assert main([str(root)]) == 1
    summary = json.loads(capsys.readouterr().out)
    assert summary["count"] == 2
    assert summary["ok"] is False

    legacy = _pack(tmp_path / "old", schema=1)
    assert main([str(legacy)]) == 0
    capsys.readouterr()
    assert main([str(legacy), "--strict"]) == 1


def _cyanish(arr: np.ndarray) -> np.ndarray:
    rgb = arr[..., :3].astype(np.int16)
    return (arr[..., 3] == 255) & (rgb[..., 0] < 40) & (rgb[..., 1] > 180) & (rgb[..., 2] > 180)


def _limeish(arr: np.ndarray) -> np.ndarray:
    rgb = arr[..., :3].astype(np.int16)
    return (arr[..., 3] == 255) & (rgb[..., 0] < 40) & (rgb[..., 1] > 200) & (rgb[..., 2] < 40)


def _bottom_anchor(arr: np.ndarray) -> int:
    mask = arr[..., 3] == 255
    ys, xs = np.nonzero(mask)
    top = int(ys.min())
    height = int(ys.max()) - top + 1
    band = ys >= top + int(height * 0.82)
    return int(round(float(np.median(xs[band]))))


def _pack(
    folder: Path,
    *,
    schema: int = 2,
    cell: tuple[int, int] | None = None,
    foot: tuple[int, int] | None = None,
    constant_hand: bool = False,
    drop_grips: tuple[str, ...] = (),
    null_grip: bool = False,
    weapon_fragment: bool = False,
    grip_style: str = "anchors",
) -> Path:
    """Write a tiny character pack. v1 packs use the old 64×96 cell and no grips."""
    if schema == 1 and cell is None:
        cell = (64, 96)
        foot = (32, 92)
    cell = cell or STD_CELL
    foot = foot or STD_FOOT
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "variants").mkdir(exist_ok=True)
    actions = ("idle", "walk")
    frame_count = 2
    rows = {name: index for index, name in enumerate(actions)}
    base_frame = _figure(cell, foot)
    frames = [[base_frame.copy() for _ in range(frame_count)] for _ in actions]
    sheet = _compose(frames, cell)
    Image.fromarray(sheet, "RGBA").save(folder / "sheet.png")

    use_grips = schema >= 2
    grip_names = [name for name in ("grip_chest", "grip_forward") if use_grips and name not in drop_grips]
    for name in grip_names:
        Image.fromarray(sheet, "RGBA").save(folder / "variants" / f"{name}.png")

    if weapon_fragment:
        dirty = [row[:] for row in frames]
        dirty[0][0] = base_frame.copy()
        dirty[0][0][2:4, 2:7, :3] = (200, 40, 40)
        dirty[0][0][2:4, 2:7, 3] = 255
        Image.fromarray(_compose(dirty, cell), "RGBA").save(folder / "variants" / "sword.png")

    hand_series = _series(foot, constant_hand or schema == 1)
    chest_series = [
        (foot[0] + 2, foot[1] - 46),
        (foot[0] + 3, foot[1] - 45),
        (foot[0] + 1, foot[1] - 47),
        (foot[0] + 4, foot[1] - 44),
    ]
    forward_series = [
        (foot[0] + 16, foot[1] - 46),
        (foot[0] + 17, foot[1] - 45),
        (foot[0] + 15, foot[1] - 47),
        (foot[0] + 18, foot[1] - 44),
    ]
    series = {"grip_chest": chest_series, "grip_forward": forward_series}
    doc_actions = {}
    anchors = {}
    for index, name in enumerate(actions):
        start = index * frame_count
        hands = [[hand_series[start + frame][0], hand_series[start + frame][1]] for frame in range(frame_count)]
        view = {"row": rows[name], "hand": hands, "offhand": [[point[0] - 4, point[1]] for point in hands]}
        entry = {
            "frames": frame_count,
            "fps": 6.0 if name == "idle" else 10.0,
            "loop": True,
            "directions": {direction: json.loads(json.dumps(view)) for direction in ("front", "side", "back")},
            "grounded_frames": [0, 1],
        }
        if use_grips and grip_style == "action":
            entry["grip"] = {}
            for grip_name in grip_names:
                entry["grip"][grip_name] = _direction_points(series[grip_name][start:start + frame_count], null_grip and grip_name == "grip_chest" and name == "idle")
        doc_actions[name] = entry
        if use_grips and grip_style == "anchors":
            for grip_name in grip_names:
                anchors.setdefault(grip_name, {})[name] = _direction_points(
                    series[grip_name][start:start + frame_count],
                    null_grip and grip_name == "grip_chest" and name == "idle",
                )

    variants = list(grip_names)
    if weapon_fragment:
        variants.append("sword")
    document = {
        "schema_version": schema,
        "char_id": folder.name,
        "cell": [cell[0], cell[1]],
        "foot": [foot[0], foot[1]],
        "height_px": 75,
        "body_height_px": 75,
        "style_tier": "traced_v1",
        "actions": doc_actions,
        "variants": variants,
        "variant_actions": {name: list(actions) for name in variants},
    }
    if anchors:
        document["grip_anchors"] = anchors
    if weapon_fragment:
        document["natural_weapons"] = ["sword"]
    (folder / "character.json").write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (folder / "source.json").write_text(
        json.dumps({"provider": "unit_test", "origin": "generated_internal"}, indent=2) + "\n",
        encoding="utf-8",
    )
    return folder


def _figure(cell: tuple[int, int], foot: tuple[int, int]) -> np.ndarray:
    frame = np.zeros((cell[1], cell[0], 4), dtype=np.uint8)
    top = foot[1] - 74
    x0, x1 = foot[0] - 12, foot[0] + 12
    frame[top:foot[1] + 1, x0:x1 + 1] = _BODY
    arm_x0 = x1 + 1
    arm_x1 = min(cell[0] - 2, foot[0] + 20)
    arm_y0, arm_y1 = foot[1] - 50, foot[1] - 40
    frame[arm_y0:arm_y1 + 1, arm_x0:arm_x1 + 1] = (186, 150, 124, 255)
    return frame


def _compose(frames: list[list[np.ndarray]], cell: tuple[int, int]) -> np.ndarray:
    height, width = cell[1], cell[0]
    sheet = np.zeros((len(frames) * height, len(frames[0]) * width, 4), dtype=np.uint8)
    for row, cells in enumerate(frames):
        for col, frame in enumerate(cells):
            sheet[row * height:(row + 1) * height, col * width:(col + 1) * width] = frame
    return sheet


def _series(foot: tuple[int, int], constant: bool) -> list[tuple[int, int]]:
    if constant:
        point = (foot[0] + 9, foot[1] - 38)
        return [point, point, point, point]
    return [
        (foot[0] + 6, foot[1] - 42),
        (foot[0] + 7, foot[1] - 41),
        (foot[0] + 5, foot[1] - 43),
        (foot[0] + 8, foot[1] - 40),
    ]


def _direction_points(points: list[tuple[int, int]], null_second: bool) -> dict:
    payload = [[point[0], point[1]] for point in points]
    if null_second and len(payload) > 1:
        payload[1] = None
    return {direction: json.loads(json.dumps(payload)) for direction in ("front", "side", "back")}
