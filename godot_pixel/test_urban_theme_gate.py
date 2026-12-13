"""Urban legend theme: night scenes, modern-era props, and melee ritual weapons."""

from __future__ import annotations

import json
import sys
from pathlib import Path

PIXEL = Path(__file__).resolve().parent
ROOT = PIXEL.parent
sys.path.insert(0, str(ROOT / "renderer"))
sys.path.insert(0, str(PIXEL))
sys.path.insert(0, str(PIXEL / "asset_pipeline"))

import make_character  # noqa: E402
import pixel_cast  # noqa: E402
import screenplay  # noqa: E402
from asset_era_gate import validate_asset_for_theme, validate_stage_assets  # noqa: E402

LIBRARY = PIXEL / "library"
ALLOWED = (
    ("prop", "peachwood_sword"),
    ("prop", "yao_claw"),
    ("prop", "talisman_paper"),
    ("prop", "luopan"),
    ("prop", "talisman_burst"),
    ("scene", "urban_konbini_night"),
    ("prop", "flashlight"),
)
REJECTED = (
    ("prop", "ming_saber"),
    ("prop", "assault_rifle"),
    ("prop", "explosive_barrel"),
    ("scene", "ming_city_wall_rain"),
)


def _theme() -> dict:
    return json.loads((PIXEL / "themes" / "urban" / "theme.json").read_text(encoding="utf-8"))


def test_urban_theme_loads_with_real_scenes_and_sfx():
    theme = _theme()
    assert theme["theme_id"] == "urban"
    assert theme["world"] == "urban"
    assert theme["era"] == "modern"
    assert theme["allowed_eras"] == ["modern", "universal"]
    assert (PIXEL / "palettes" / f"{theme['palette']}.json").is_file()
    assert theme["scenes"]
    for scene_id in theme["scenes"]:
        assert (LIBRARY / "scenes" / scene_id).is_dir(), scene_id
    for filename in theme["sfx"].values():
        assert (LIBRARY / "sfx" / filename).is_file(), filename


def test_urban_gate_allows_exorcism_kit_and_rejects_other_eras(tmp_path):
    for kind, asset_id in ALLOWED:
        assert validate_asset_for_theme("urban", kind, asset_id) == [], asset_id
    for kind, asset_id in REJECTED:
        issues = validate_asset_for_theme("urban", kind, asset_id)
        assert issues and "era mismatch" in issues[0], asset_id

    allowed_stage = {
        "props": {asset_id: {"prop_id": asset_id} for kind, asset_id in ALLOWED if kind == "prop"},
        "shots": [{
            "id": "konbini",
            "scene_id": "urban_konbini_night",
            "props": [
                {"id": asset_id, "prop_id": asset_id}
                for kind, asset_id in ALLOWED if kind == "prop"
            ],
        }],
    }
    # An empty library keeps the check on the era tables. Prop folders being
    # written alongside this test must not change the result.
    assert validate_stage_assets(allowed_stage, "urban", tmp_path) == []

    rejected_stage = {
        "props": {asset_id: {"prop_id": asset_id} for kind, asset_id in REJECTED if kind == "prop"},
        "shots": [{
            "id": "wrong_era",
            "scene_id": "ming_city_wall_rain",
            "props": [
                {"id": asset_id, "prop_id": asset_id}
                for kind, asset_id in REJECTED if kind == "prop"
            ],
        }],
    }
    issues = validate_stage_assets(rejected_stage, "urban", tmp_path)
    for _kind, asset_id in REJECTED:
        assert any(asset_id in item and "era mismatch" in item for item in issues), asset_id


def test_urban_weapons_are_melee_blades():
    screenplay._ARMS.clear()
    assert screenplay.arms_of("peachwood_sword")["kind"] == "sword"
    assert screenplay.arms_of("yao_claw")["kind"] == "claw"
    for weapon_id in ("peachwood_sword", "yao_claw"):
        assert screenplay.arms_of(weapon_id)["type"] == "blade"
        assert not screenplay.Role.is_gun(weapon_id)


def test_pixel_cast_urban_blades_film_blade_combat():
    for prop_id in ("peachwood_sword", "yao_claw"):
        spec = pixel_cast.WEAPONS[prop_id]
        assert spec["kind"] == "blade"
        assert spec["arm"]
        assert spec["weapon"]
        jobs = make_character.wanted_clips({
            "char_id": "urban_probe",
            "appearance": "a man in a raincoat",
            "gender": "m",
            "grade": "support",
            "unarmed": False,
            "loadouts": [{"prop": prop_id, **spec}],
        })
        actions = {name for job in jobs for name in job["actions"]}
        assert {"draw_weapon", "slash", "parry"} <= actions
        assert all(job["prompt"] for job in jobs)
        assert any(spec["arm"] in job["prompt"] for job in jobs)
