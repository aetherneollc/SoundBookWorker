"""Held props are posed, measured, and small enough to sit in a hand."""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image

import qc_held_props

ROOT = Path(__file__).resolve().parent
PLAYER = ROOT / "v2" / "story_player_v2.gd"

EVERYDAY = {
    "phone_handset": {"grip_class": "chest", "hold_max_px": 10, "max_cell_h": 12},
    "flashlight": {"grip_class": "forward", "hold_max_px": 14, "max_cell_h": None},
    "talisman_paper": {"grip_class": "chest", "hold_max_px": 14, "max_cell_h": None},
    "luopan": {"grip_class": "chest", "hold_max_px": 12, "max_cell_h": None},
}


def _prop(prop_id: str) -> dict:
    path = ROOT / "library" / "props" / prop_id / "prop.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _write_log(path: Path, rows: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    return path


def test_claw_kind_is_natural_and_keeps_its_fight_stats():
    weapons = json.loads((ROOT / "weapons.json").read_text(encoding="utf-8"))
    claw = weapons["kinds"]["claw"]
    assert claw["natural"] is True
    assert claw["type"] == "blade"
    assert claw["material"] == "claw"
    assert claw["reach"] == 30
    assert claw["standoff"] == 28
    assert claw["knock"] == 12
    assert claw["throw"] == 22
    assert weapons["sfx"]["swing"]["claw"] == "claw_slash.wav"
    assert ["claw", "claw"] in weapons["match"]
    spec = qc_held_props.weapon_kind("yao_claw", weapons)
    assert spec is not None and spec["kind"] == "claw" and spec["natural"] is True


def test_everyday_props_declare_a_grip_inside_the_cell():
    for prop_id, expect in EVERYDAY.items():
        data = _prop(prop_id)
        cell_w, cell_h = data["cell"]
        grip = data["grip"]
        assert data["grip_class"] == expect["grip_class"]
        assert data["hold_max_px"] == expect["hold_max_px"]
        assert isinstance(grip, list) and len(grip) == 2
        assert 0 <= int(grip[0]) < cell_w
        assert 0 <= int(grip[1]) < cell_h
        if expect["max_cell_h"] is not None:
            assert cell_h <= expect["max_cell_h"]
        sheet = Image.open(ROOT / "library" / "props" / prop_id / "sheet.png").convert("RGBA")
        pixel = sheet.getpixel((int(grip[0]), int(grip[1])))
        assert pixel[3] == 255, prop_id

    phone = _prop("phone_handset")
    assert phone["cell"] == [8, 12]
    assert phone["foot"] == [4, 11]
    assert phone["grip"] == [4, 7]
    assert phone["states"]["default"] == {"row": 0, "frames": 1, "fps": 1, "loop": False}
    assert phone["states"]["lit"] == {"row": 1, "frames": 2, "fps": 4, "loop": True}
    sheet = Image.open(ROOT / "library" / "props" / "phone_handset" / "sheet.png")
    assert sheet.mode == "RGBA"
    assert sheet.size == (16, 24)
    assert sheet.getpixel((4, 11))[3] == 255


def test_renderer_poses_held_props_instead_of_guessing_a_hand():
    text = PLAYER.read_text(encoding="utf-8")
    assert "_leading_hand_grip" not in text
    assert "DEFAULT_HAND" not in text
    assert "Paint 3x3" not in text
    assert '"saber" in name' not in text
    assert "grip_anchors" in text
    assert "natural_weapons" in text
    assert "variant_actions" in text
    assert "held_props.jsonl" in text
    assert "func _active_grip_variant" in text
    assert "_everyday_handheld" in text and "phone_handset" in text
    baked = text.split("func _baked_prop_id", 1)[1].split("func _variant_prop_center", 1)[0]
    assert "claw" in baked
    assert "_is_melee_weapon" in baked
    assert "_is_natural_weapon" in baked
    assert "grip_" in baked


def test_qc_accepts_posed_baked_and_natural_and_rejects_floats(tmp_path):
    good = _write_log(tmp_path / "good.jsonl", [
        {
            "frame": 24, "prop_id": "phone_handset", "mode": "posed_grip",
            "grip_source": "measured", "overlap_px": 8, "natural": False,
        },
        {
            "frame": 30, "prop_id": "peachwood_sword", "mode": "baked_variant",
            "grip_source": "baked", "natural": False,
        },
        {
            "frame": 40, "prop_id": "yao_claw", "mode": "natural_weapon",
            "grip_source": "natural", "natural": True,
        },
    ])
    report = qc_held_props.check_held_props(good)
    assert report["ok"] is True
    assert report["total_records"] == 3
    assert report["visible_posed"] == 1
    assert report["baked"] == 1
    assert report["natural"] == 1
    assert report["unposed_pocketed"] == 0
    assert report["errors"] == []

    gap = qc_held_props.check_held_props(_write_log(tmp_path / "gap.jsonl", [{
        "frame": 24, "prop_id": "phone_handset", "mode": "posed_grip",
        "grip_source": "measured", "overlap_px": 0,
    }]))
    assert gap["ok"] is False
    assert any(item["reason"] == "overlap" for item in gap["errors"])

    guessed = qc_held_props.check_held_props(_write_log(tmp_path / "guess.jsonl", [{
        "frame": 24, "prop_id": "flashlight", "mode": "posed_grip",
        "grip_source": "heuristic", "overlap_px": 6,
    }]))
    assert guessed["ok"] is False
    assert any(item["reason"] == "grip_source" for item in guessed["errors"])
    assert any(item["reason"] == "legacy_overlay" for item in guessed["errors"])

    legacy = qc_held_props.check_held_props(_write_log(tmp_path / "legacy.jsonl", [{
        "frame": 8, "prop_id": "ming_saber", "mode": "overlay_legacy", "grip_source": "default",
    }]))
    assert legacy["ok"] is False

    claw_overlay = qc_held_props.check_held_props(_write_log(tmp_path / "claw.jsonl", [{
        "frame": 12, "prop_id": "yao_claw", "mode": "posed_grip",
        "grip_source": "measured", "overlap_px": 9,
    }]))
    assert claw_overlay["ok"] is False
    assert any(item["reason"] == "natural_weapon_overlay" for item in claw_overlay["errors"])

    marked = qc_held_props.check_held_props(_write_log(tmp_path / "marked.jsonl", [{
        "frame": 12, "prop_id": "custom_fist", "mode": "overlay_legacy",
        "grip_source": "guessed", "natural": True,
    }]))
    assert marked["ok"] is False
    assert any(item["reason"] == "natural_weapon_overlay" for item in marked["errors"])


def test_unposed_props_are_warnings_until_strict_mode(tmp_path):
    path = _write_log(tmp_path / "pocket.jsonl", [{
        "frame": 19, "prop_id": "luopan", "mode": "unposed_pocketed",
        "grip_source": "none", "warning": "prop_unposed",
    }])
    report = qc_held_props.check_held_props(path)
    assert report["ok"] is True
    assert report["unposed_pocketed"] == 1
    assert report["warnings"] and report["warnings"][0]["reason"] == "unposed_pocketed"
    assert report["errors"] == []
    strict = qc_held_props.check_held_props(path, fail_on_unposed=True)
    assert strict["ok"] is False
    assert any(item["reason"] == "unposed_pocketed" for item in strict["errors"])


def test_regression_frames_are_the_one_six_ten_and_nineteen_second_marks(tmp_path):
    rows = [
        {"frame": 24, "prop_id": "phone_handset", "mode": "posed_grip", "grip_source": "measured", "overlap_px": 4},
        {"frame": 144, "prop_id": "flashlight", "mode": "baked_variant", "grip_source": "baked"},
        {"frame": 240, "prop_id": "yao_claw", "mode": "natural_weapon", "grip_source": "natural", "natural": True},
        {"frame": 456, "prop_id": "talisman_paper", "mode": "unposed_pocketed", "grip_source": "none", "warning": "prop_unposed"},
        {"frame": 10, "prop_id": "phone_handset", "mode": "overlay_legacy", "grip_source": "guessed"},
    ]
    log = _write_log(tmp_path / "frames" / "held_props.jsonl", rows)
    clean = qc_held_props.check_regression_frames(log.parent)
    assert clean["frames"] == [24, 144, 240, 456]
    assert clean["ok"] is True
    assert clean["connected"] is True
    assert clean["floating"] == []

    rows[0]["overlap_px"] = 0
    _write_log(log, rows)
    dirty = qc_held_props.check_regression_frames(log, timestamps_s=[1.0, 6.0, 10.0, 19.0], fps=24)
    assert dirty["ok"] is False
    assert dirty["connected"] is False
    assert any(item["frame"] == 24 for item in dirty["floating"])
    # Frame 10 is outside the regression marks, so a float there is not this check.
    assert all(item["frame"] != 10 for item in dirty["floating"])


def test_cli_strict_unposed_exits_nonzero(tmp_path, capsys):
    path = _write_log(tmp_path / "held_props.jsonl", [{
        "mode": "unposed_pocketed", "grip_source": "none", "prop_id": "phone_handset", "warning": "prop_unposed",
    }])
    assert qc_held_props.main([str(path)]) == 0
    assert qc_held_props.main([str(path), "--strict-unposed"]) == 1
    captured = capsys.readouterr()
    assert "unposed_pocketed" in captured.out
