"""The cell a traced character's sheet is given, and the frames a video model smears."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

PIPELINE = Path(__file__).resolve().parent
sys.path.insert(0, str(PIPELINE))

import gen_traced_character as tracer  # noqa: E402

LIBRARY = PIPELINE.parent / "library" / "characters"


def _standing() -> np.ndarray:
    cell = np.zeros((tracer.CELL_H, tracer.CELL_W, 4), dtype=np.uint8)
    fx, fy = tracer.FOOT
    cell[fy - 75:fy, fx - 8:fx + 8] = (90, 110, 70, 255)
    return cell


def test_someone_with_nothing_long_in_hand_keeps_the_small_cell():
    width, height, foot, clipped = tracer.fit_cell([_standing()])
    assert (width, height) == tracer.MIN_CELL and foot == tracer.MIN_FOOT and not clipped


def test_the_cell_grows_to_hold_a_blade_at_full_stretch_and_one_overhead():
    fx, fy = tracer.FOOT
    lunge = _standing()
    lunge[fy - 50:fy - 48, fx:fx + 90] = (220, 220, 230, 255)
    lunge[fy - 110:fy - 75, fx - 2:fx] = (220, 220, 230, 255)
    width, height, foot, clipped = tracer.fit_cell([_standing(), lunge])
    assert not clipped
    assert foot[0] == tracer.MIN_FOOT[0], "nothing reaches behind him: the cell grows forward only"
    assert width - foot[0] >= 91 and foot[1] >= 111
    assert (width - tracer.MIN_CELL[0]) % 8 == 0 and (foot[1] - tracer.MIN_FOOT[1]) % 8 == 0
    left, upper = fx - foot[0], fy - foot[1]
    cut = lunge[upper:upper + height, left:left + width]
    assert (cut[..., 3] > 0).sum() == (lunge[..., 3] > 0).sum(), "nothing of the sprite is left outside its cell"
    assert tracer.reach_of(cut, foot) == 89


def test_what_reaches_the_edge_of_the_working_cell_is_reported():
    cell = _standing()
    cell[60:62, tracer.FOOT[0]:] = (220, 220, 230, 255)
    assert tracer.fit_cell([cell])[3] == ["front"]


def test_frames_a_video_model_painted_over_are_replaced_by_the_frame_before():
    # Two pictures of a streak (a clip often holds each picture twice), then a blade that comes
    # out and stays, then four frames of something pale between clean ones.
    area = [1.0, 1.0, 1.6, 1.6, 1.0, 1.1, 1.3, 1.3, 1.3, 1.3, 1.3, 1.3, 1.3, 1.3, 1.3]
    foreign = [0.0, 0.0, 0.03, 0.03, 0.0, 0.0, 0.0, 0.0, 0.09, 0.09, 0.08, 0.09, 0.0, 0.0, 0.0]
    bad = tracer.smeared(area, foreign)
    assert list(np.nonzero(bad)[0]) == [2, 3, 8, 9, 10, 11]
    assert not tracer.smeared(area).any() or list(np.nonzero(tracer.smeared(area))[0]) == [2, 3]
    cells = [np.full((2, 2, 4), index, dtype=np.uint8) for index in range(len(area))]
    cleaned = tracer.without_smears(cells, bad)
    assert [int(cell[0, 0, 0]) for cell in cleaned] == [0, 1, 1, 1, 4, 5, 6, 7, 7, 7, 7, 7, 12, 13, 14]
    # Something foreign for the whole clip is not a passing smear: the clip itself is at fault.
    assert not tracer.smeared([1.0] * 12, [0.2] * 12).any()


def test_no_library_sprite_is_cut_off_by_its_cell():
    """A traced character's weapon stays inside its cell in every frame it strikes with: the
    frame a cut or a shot lands on never touches the front edge."""
    checked = 0
    for folder in sorted(LIBRARY.iterdir()):
        doc_path = folder / "character.json"
        if not doc_path.is_file():
            continue
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
        if doc.get("style_tier") != "traced_v1":
            continue
        width, height = doc["cell"]
        sheets = [folder / "sheet.png"] + [folder / "variants" / f"{name}.png" for name in doc.get("variants", [])]
        for name, spec in doc["actions"].items():
            if "contact" not in spec:
                continue
            row, column = spec["directions"]["side"]["row"], spec["contact"]
            for sheet in sheets:
                cell = np.asarray(Image.open(sheet).convert("RGBA").crop(
                    (column * width, row * height, (column + 1) * width, (row + 1) * height)))
                solid = np.nonzero((cell[..., 3] > 0).any(0))[0]
                assert not len(solid) or solid.max() < width - 1, f"{folder.name}/{name} is cut off at the front of its cell"
                checked += 1
            if name == "slash":
                assert spec.get("reach_px", 0) >= 30, f"{folder.name}: the sheet says how far its blade reaches"
    assert checked >= 6
