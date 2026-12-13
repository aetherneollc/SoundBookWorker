"""Contract v2 sprite providers, offline: measured fists, no fixed hand coordinates."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

PIPELINE = Path(__file__).resolve().parent
sys.path.insert(0, str(PIPELINE))

import banana_sprites as banana  # noqa: E402
import character_contract  # noqa: E402
import gen_traced_character as tracer  # noqa: E402
import make_character  # noqa: E402
import sprite_finish  # noqa: E402

_BODY = (46, 72, 112, 255)
_SKIN = (224, 176, 144, 255)


def _marked(marker_rgb, box, arm: int = 18) -> np.ndarray:
    """A 75px body with an arm and a marker cube sitting on that arm."""
    image = np.zeros((120, 96, 4), dtype=np.uint8)
    image[20:95, 30:50] = _BODY
    image[46:60, 46:46 + arm] = _SKIN
    x0, y0, x1, y1 = box
    image[y0:y1, x0:x1] = (marker_rgb[0], marker_rgb[1], marker_rgb[2], 255)
    return image


def _cyanish(arr: np.ndarray) -> np.ndarray:
    rgb = arr[..., :3].astype(np.int16)
    return (arr[..., 3] == 255) & (rgb[..., 0] < 40) & (rgb[..., 1] > 180) & (rgb[..., 2] > 180)


def _limeish(arr: np.ndarray) -> np.ndarray:
    rgb = arr[..., :3].astype(np.int16)
    return (arr[..., 3] == 255) & (rgb[..., 0] < 40) & (rgb[..., 1] > 200) & (rgb[..., 2] < 40)


def _bottom(arr: np.ndarray) -> int:
    rows = np.nonzero(arr[..., 3] == 255)[0]
    return int(rows.max())


def _height(arr: np.ndarray) -> int:
    rows = np.nonzero(arr[..., 3] == 255)[0]
    return int(rows.max() - rows.min() + 1)


def test_grip_postprocessor_measures_cyan_and_lime_and_passes_contract(tmp_path):
    cyan = (0, 255, 255)
    planted, grip = banana.finish_grip_frame(_marked(cyan, (54, 46, 62, 54), arm=16), cyan)
    assert planted.shape == (96, 96, 4)
    assert grip is not None and len(grip) == 2
    assert not _cyanish(planted).any()
    assert _height(planted) == 75
    assert _bottom(planted) == 92
    assert planted[grip[1], grip[0], 3] == 255

    lime = (0, 255, 0)
    lime_frame, lime_grip = banana.finish_grip_frame(_marked(lime, (58, 44, 66, 52), arm=22), lime)
    assert lime_grip is not None
    assert lime_frame.shape == (96, 96, 4)
    assert not _limeish(lime_frame).any()
    assert _height(lime_frame) == 75 and _bottom(lime_frame) == 92

    boards = {
        "grip_chest": {
            "idle": [_marked(cyan, (54, 46, 62, 54), 16), _marked(cyan, (56, 48, 64, 56), 20)],
            "walk": [_marked(cyan, (52, 44, 60, 52), 14), _marked(cyan, (60, 46, 68, 54), 24)],
        },
        "grip_forward": {
            "idle": [_marked(cyan, (62, 46, 70, 54), 26), _marked(cyan, (64, 44, 72, 52), 28)],
            "walk": [_marked(cyan, (60, 48, 68, 56), 22), _marked(cyan, (66, 46, 74, 54), 30)],
        },
    }
    casting = {
        "char_id": "ada",
        "appearance": "a woman in a brown coat",
        "gender": "f",
        "natural_weapons": ["yao_claw"],
        "grip_variants": {"grip_chest": ["idle", "walk"], "grip_forward": ["idle", "walk"]},
    }
    folder = tmp_path / "ada"
    banana.build_grip_variants(folder, casting, variants=["grip_chest", "grip_forward"], boards=boards)
    document = json.loads((folder / "character.json").read_text(encoding="utf-8"))
    assert document["schema_version"] == 2
    assert document["provider"] == "gemini_banana"
    assert document["cell"] == [96, 96] and document["foot"] == [48, 92]
    assert document["body_height_px"] == 75 and document["height_px"] == 75
    assert document["natural_weapons"] == ["yao_claw"]
    assert "grip_anchors" in document
    chest = document["grip_anchors"]["grip_chest"]["idle"]["side"]
    forward = document["grip_anchors"]["grip_forward"]["walk"]["side"]
    assert all(isinstance(point, list) and len(point) == 2 for point in chest + forward)
    assert chest != forward
    report = character_contract.validate(folder)
    assert report["errors"] == [], report["errors"]
    assert report["contract_ok"] is True
    assert report["provider"] == "gemini_banana"
    assert report["natural_weapons"] == ["yao_claw"]


def test_claw_erasure_is_gone_and_floating_fragments_are_refused():
    source = Path(banana.__file__).read_text(encoding="utf-8")
    assert "out[36:56, 35:] = 0" not in source
    prompt = banana.weapon_prompt("a faceless clerk", "yao_claw", "talons")
    assert "fingertips" in prompt and "never floating" in prompt
    reference = banana.reference_prompt("a clerk", natural=banana._natural_clause(["yao_claw"]))
    assert "fingertips" in reference

    connected = np.zeros((96, 96, 4), dtype=np.uint8)
    connected[18:93, 36:56] = _BODY
    connected[40:48, 56:78] = (230, 220, 200, 255)
    connected[40:44, 74:84] = (230, 32, 54, 255)
    cleaned = banana._clean_detached_fragments(connected)
    assert sprite_finish.check_body_connectivity(cleaned)["connected"] is True

    floating = connected.copy()
    floating[28:38, 84:92] = (230, 32, 54, 255)
    with pytest.raises(banana.BoardError, match="detached"):
        banana._clean_detached_fragments(floating)

    sword = np.zeros((96, 96, 4), dtype=np.uint8)
    sword[18:93, 36:52] = _BODY
    touched = banana.sculpt_peachwood_sword(sword, "slash", 2)
    assert sprite_finish.check_body_connectivity(touched)["connected"] is True
    assert int(np.nonzero(touched[..., 3] == 255)[1].max()) > 52


def test_make_character_plans_grip_clips_and_keeps_the_old_plan():
    soldier = json.loads((PIPELINE / "casting" / "ming_soldier_v3.json").read_text(encoding="utf-8"))
    plain = [job["file"] for job in make_character.wanted_clips(soldier) if job["sheet"] == "base"]
    armed = soldier | {"grip_variants": {"grip_chest": ["idle", "walk"], "grip_forward": ["idle", "use"]}}
    jobs = make_character.wanted_clips(armed)
    assert [job["file"] for job in jobs if job["sheet"] == "base"] == plain
    by_sheet: dict[str, list] = {}
    for job in jobs:
        by_sheet.setdefault(job["sheet"], []).append(job)
    assert set(by_sheet["grip_chest"][0]["actions"]) | set(by_sheet["grip_chest"][-1]["actions"]) >= {"idle", "walk"}
    forward_actions = set()
    for job in by_sheet["grip_forward"]:
        forward_actions |= set(job["actions"])
        assert job["marker_rgb"] == [0, 255, 255]
        assert "cyan" in job["prompt"]
        assert job["sheet"] == "grip_forward"
    assert {"idle", "use"} <= forward_actions
    assert "walk" not in forward_actions

    teal = {
        "char_id": "teal",
        "appearance": "a teal trench coat",
        "gender": "m",
        "unarmed": True,
        "loadouts": [],
        "grip_variants": {"grip_chest": ["walk"]},
    }
    lime_jobs = [job for job in make_character.wanted_clips(teal) if job["sheet"] == "grip_chest"]
    assert len(lime_jobs) == 1
    assert lime_jobs[0]["marker_rgb"] == [0, 255, 0]
    assert "lime" in lime_jobs[0]["prompt"]
    assert "walk" in lime_jobs[0]["actions"]
    assert make_character.wanted_clips(soldier) == make_character.wanted_clips(
        {key: value for key, value in soldier.items() if key != "grip_variants"}
    )


def test_traced_writer_emits_measured_grips_without_a_fixed_hand(tmp_path):
    source = Path(tracer.__file__).read_text(encoding="utf-8")
    assert "foot[0] + 9, foot[1] - 38" not in source
    assert "[[foot[0] + 9" not in source

    def body(arm: int, marker=None):
        image = np.zeros((140, 100, 4), dtype=np.uint8)
        image[30:105, 30:50] = (40, 70, 90, 255)
        image[55:66, 48:48 + arm] = _SKIN
        if marker is not None:
            rgb, box = marker
            x0, y0, x1, y1 = box
            image[y0:y1, x0:x1] = (rgb[0], rgb[1], rgb[2], 255)
        return image

    cyan = (0, 255, 255)
    plain = {
        "idle": {"cells": [body(12), body(18)], "fps": 6.0, "loop": True, "muzzle": False},
        "walk": {"cells": [body(14), body(22)], "fps": 10.0, "loop": True, "muzzle": False, "stride_px": 4},
    }
    chest = {
        "idle": {"cells": [body(16, (cyan, (54, 52, 62, 60))), body(20, (cyan, (58, 50, 66, 58)))],
                 "fps": 6.0, "loop": True, "muzzle": False, "marker_rgb": [0, 255, 255]},
        "walk": {"cells": [body(18, (cyan, (56, 54, 64, 62))), body(24, (cyan, (60, 52, 68, 60)))],
                 "fps": 10.0, "loop": True, "muzzle": False, "marker_rgb": [0, 255, 255]},
    }
    forward = {
        "idle": {"cells": [body(26, (cyan, (64, 52, 72, 60))), body(28, (cyan, (66, 50, 74, 58)))],
                 "fps": 6.0, "loop": True, "muzzle": False, "marker_rgb": [0, 255, 255]},
        "walk": {"cells": [body(24, (cyan, (62, 54, 70, 62))), body(30, (cyan, (68, 52, 76, 60)))],
                 "fps": 10.0, "loop": True, "muzzle": False, "marker_rgb": [0, 255, 255]},
    }
    spec = {
        "char_id": "ada",
        "appearance": "a brown coat",
        "natural_weapons": ["yao_claw"],
        "sheets": {},
    }
    folder = tmp_path / "ada"
    sheets = {"base": plain, "grip_chest": chest, "grip_forward": forward, "yao_claw": plain}
    doc = tracer.write_contract_v2(folder, spec, plain, sheets, ["idle", "walk"])
    assert doc["schema_version"] == 2
    assert doc["provider"] == "fal"
    assert doc["cell"] == [96, 96] and doc["foot"] == [48, 92]
    assert doc["natural_weapons"] == ["yao_claw"]
    stored = json.loads((folder / "character.json").read_text(encoding="utf-8"))
    assert stored["schema_version"] == 2 and stored["provider"] == "fal"
    assert stored["grip_anchors"]["grip_chest"]["idle"]["side"]
    assert all(point is not None for point in stored["grip_anchors"]["grip_forward"]["walk"]["front"])
    assert (folder / "variants" / "yao_claw.png").is_file()
    report = character_contract.validate(folder)
    assert report["errors"] == [], report["errors"]
    assert report["contract_ok"] is True
    assert report["provider"] == "fal"
