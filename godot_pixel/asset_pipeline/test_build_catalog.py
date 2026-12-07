from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from build_catalog import build_catalog

PIPELINE = Path(__file__).resolve().parent
ROOT = PIPELINE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(PIPELINE) not in sys.path:
    sys.path.insert(0, str(PIPELINE))


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_build_catalog_empty(tmp_path):
    catalog = build_catalog(tmp_path)
    assert catalog["schema_version"] == 1
    assert catalog["canvas"] == {"master": [320, 320], "landscape": [320, 180], "portrait": [180, 320]}
    assert catalog["scenes"] == []
    assert catalog["characters"] == []
    assert catalog["props"] == []
    assert catalog["actions"]["required"] == ["idle", "walk", "reach", "use", "react", "sit"]
    assert catalog["actions"]["optional"] == ["talk", "phone", "drink", "wave", "sad", "run", "ride"]
    assert catalog["effects"] == ["snow", "rain", "petals", "steam", "flicker", "neon_blink", "window_glow"]
    assert catalog["cards"] == ["phone", "sms", "notice", "title"]


def test_build_catalog_aligns_contract_fields(tmp_path):
    library = tmp_path / "library"
    _write(library / "scenes" / "zebra" / "scene.json", {
        "schema_version": 1, "scene_id": "zebra", "title": "Z", "template": "open_street",
        "time_of_day": "day", "tags": ["街"], "lanes": {"far": 204, "mid": 222, "near": 240},
        "walk_x": [16, 304], "anchors": {"door": {"x": 160, "lane": "far", "desc": "门"}},
        "states": {"door": {"default": "closed", "values": {"closed": None, "open": {"file": "x.png"}}}},
    })
    _write(library / "scenes" / "alpha" / "scene.json", {
        "schema_version": 1, "scene_id": "alpha", "title": "A", "template": "office",
        "time_of_day": "night", "tags": [], "lanes": {"far": 200, "mid": 220, "near": 240},
        "walk_x": [10, 300], "anchors": {}, "states": {},
    })
    _write(library / "characters" / "boss" / "character.json", {
        "schema_version": 1, "char_id": "office_boss", "name": "老板", "tags": ["男"],
        "actions": {"idle": {}, "walk": {}},
    })
    _write(library / "props" / "box" / "prop.json", {
        "schema_version": 1, "prop_id": "cardboard_box", "title": "纸箱", "tags": ["办公"],
        "holdable": True, "states": {"default": {}, "open": {}},
    })
    catalog = build_catalog(library)
    assert [item["scene_id"] for item in catalog["scenes"]] == ["alpha", "zebra"]
    zebra = catalog["scenes"][1]
    assert zebra["states"] == {"door": ["closed", "open"]}
    assert zebra["anchors"]["door"]["lane"] == "far"
    assert zebra["lanes"] == {"far": 204, "mid": 222, "near": 240}
    assert catalog["characters"] == [{
        "char_id": "office_boss", "name": "老板", "tags": ["男"], "actions": ["idle", "walk"],
        "era": "modern", "world": "modern", "style_tier": "production_v2",
        "allowed_roles": ["cast"], "deprecated": False,
    }]
    assert catalog["props"] == [{
        "prop_id": "cardboard_box", "title": "纸箱", "tags": ["办公"],
        "states": ["default", "open"], "holdable": True,
        "era": "modern", "world": "modern", "style_tier": "production_v2",
        "allowed_roles": ["prop", "held"], "deprecated": False,
    }]
    assert catalog["scenes"][0]["era"] == "modern"
    assert catalog["scenes"][0]["allowed_roles"] == ["scene"]


def test_build_catalog_cli(tmp_path):
    library = tmp_path / "library"
    _write(library / "props" / "cup" / "prop.json", {
        "schema_version": 1, "prop_id": "cup", "title": "杯", "tags": [],
        "holdable": False, "states": {"default": {}},
    })
    out = tmp_path / "catalog.json"
    completed = subprocess.run(
        [sys.executable, str(PIPELINE / "build_catalog.py"), "--library", str(library), "--out", str(out)],
        check=False, capture_output=True, text=True, encoding="utf-8",
    )
    assert completed.returncode == 0, completed.stderr
    saved = json.loads(out.read_text(encoding="utf-8"))
    printed = json.loads(completed.stdout)
    assert saved == printed
    assert saved["props"][0]["prop_id"] == "cup"
    assert saved["props"][0]["era"] == "modern"
    assert saved["schema_version"] == 1


def test_era_gate_isolates_ming_and_apocalypse():
    from asset_era_gate import infer_asset_tags, validate_asset_for_theme, validate_stage_assets

    barrel = infer_asset_tags("prop", "explosive_barrel")
    assert barrel["era"] == "post_apoc"
    assert barrel["era"] != "universal"
    for prop_id in ("explosion_pack", "hearth_fire", "hero_portrait_front"):
        assert infer_asset_tags("prop", prop_id)["era"] == "universal"
    brazier = infer_asset_tags("prop", "ming_fire_brazier")
    assert brazier["era"] == "ming_1644"
    assert brazier["world"] == "ming"
    assert brazier["allowed_roles"] == ["light_source", "destructible", "prop"]
    assert infer_asset_tags("prop", "ming_wooden_barricade")["allowed_roles"] == ["cover", "obstacle", "destructible"]
    assert infer_asset_tags("vehicle", "jdm_coupe")["era"] == "modern"
    assert infer_asset_tags("scene", "urban_konbini_night")["era"] == "modern"
    assert infer_asset_tags("character", "qing_bannerman")["era"] == "ming_1644"
    assert infer_asset_tags("scene", "apoc_ruined_street")["era"] == "post_apoc"

    ming_barrel = validate_asset_for_theme("ming", "prop", "explosive_barrel", shot_id="beat_ming")
    assert ming_barrel
    assert "beat_ming" in ming_barrel[0]
    assert "prop:explosive_barrel" in ming_barrel[0]
    assert "era mismatch" in ming_barrel[0]
    assert validate_asset_for_theme("ming", "prop", "ming_fire_brazier", shot_id="beat_ming") == []
    assert validate_asset_for_theme("apocalypse", "prop", "explosive_barrel", shot_id="beat_apoc") == []
    apoc_saber = validate_asset_for_theme("apocalypse", "prop", "ming_saber", shot_id="beat_apoc")
    assert apoc_saber
    assert "beat_apoc" in apoc_saber[0]
    assert "prop:ming_saber" in apoc_saber[0]
    assert "era mismatch" in apoc_saber[0]
    deprecated = validate_asset_for_theme(
        "apocalypse", "prop", "explosive_barrel", {"deprecated": True}, shot_id="beat_old",
    )
    assert any("beat_old" in item and "prop:explosive_barrel" in item and "deprecated" in item for item in deprecated)
    missing = validate_asset_for_theme("ming", "prop", "", shot_id="beat_blank", mode="production")
    assert any("beat_blank" in item and "missing era tags" in item for item in missing)
    assert validate_asset_for_theme("modern", "prop", "explosive_barrel", shot_id="beat_city")
    assert validate_asset_for_theme("urban", "vehicle", "sport_moto", shot_id="beat_city") == []

    library = ROOT / "library"
    ming_ok = validate_stage_assets({
        "cast": {"hero": {"char_id": "ming_soldier"}},
        "props": {"fire": {"prop_id": "ming_fire_brazier", "holder": "hero"}},
        "shots": [{
            "id": "ming_wall",
            "scene_id": "ming_city_wall_rain",
            "actors": [{"id": "hero", "char_id": "ming_soldier"}],
            "props": [
                {"id": "fire", "prop_id": "ming_fire_brazier", "holder": "hero"},
                {"id": "cover", "prop_id": "ming_wooden_barricade", "at": [80, 296]},
            ],
        }],
    }, "ming", library)
    assert ming_ok == []
    ming_bad = validate_stage_assets({
        "cast": {"hero": {"char_id": "ming_soldier"}},
        "ground_props": {"barrel": {"prop_id": "explosive_barrel"}},
        "shots": [{
            "id": "ming_wall",
            "scene_id": "ming_street_night",
            "props": [{"id": "rifle", "prop_id": "assault_rifle", "holder": "hero"}],
            "drive_fpv": {"vehicle_id": "jdm_coupe"},
        }],
    }, "ming", library)
    assert any("prop:explosive_barrel" in item for item in ming_bad)
    assert any("prop:assault_rifle" in item for item in ming_bad)
    assert any("vehicle:jdm_coupe" in item for item in ming_bad)
    assert any("ming_wall" in item for item in ming_bad)
    apoc_ok = validate_stage_assets({
        "cast": {"hero": {"char_id": "apoc_survivor"}},
        "props": {"barrel": {"prop_id": "explosive_barrel"}},
        "shots": [{
            "id": "wasteland",
            "scene_id": "apoc_ruined_street",
            "props": [{"id": "barrel", "prop_id": "explosive_barrel", "at": [40, 296]}],
            "drive_fpv": {"vehicle_id": "sport_moto"},
        }],
    }, "apocalypse", library)
    assert apoc_ok == []
    apoc_bad = validate_stage_assets({
        "cast": {"guard": {"char_id": "qing_bannerman"}},
        "shots": [{"id": "wasteland", "scene_id": "apoc_highway_outpost", "attacks": [{"weapon": "ming_saber"}]}],
    }, "apocalypse", library)
    assert any("character:qing_bannerman" in item for item in apoc_bad)
    assert any("prop:ming_saber" in item for item in apoc_bad)


def test_stage_ambient_prop_uses_scene_library(tmp_path):
    from asset_era_gate import validate_stage_assets

    scene = tmp_path / "scenes" / "ming_street_night"
    scene.mkdir(parents=True)
    (scene / "scene.json").write_text(json.dumps({
        "scene_id": "ming_street_night",
        "ambient": [{"type": "prop", "prop_id": "explosive_barrel"}],
    }), encoding="utf-8")
    errors = validate_stage_assets({
        "shots": [{"id": "lane", "scene_id": "ming_street_night"}],
    }, "ming", tmp_path)
    assert any("lane" in item and "prop:explosive_barrel" in item and "era mismatch" in item for item in errors)


def test_ming_props_pass_qc_and_catalog():
    from qc_pixels import qc_prop

    library = ROOT / "library"
    for prop_id in ("ming_wooden_barricade", "ming_fire_brazier"):
        result = qc_prop(library / "props" / prop_id)
        assert result["ok"], result["issues"]
        meta = json.loads((library / "props" / prop_id / "prop.json").read_text(encoding="utf-8"))
        assert meta["era"] == "ming_1644"
        assert meta["world"] == "ming"
        assert meta["style_tier"] == "production_v2"
        assert set(meta["states"]) == {"default", "damaged", "wrecked"}
    catalog = build_catalog(library)
    props = {item["prop_id"]: item for item in catalog["props"]}
    assert props["ming_fire_brazier"]["era"] == "ming_1644"
    assert props["ming_fire_brazier"]["states"] == ["default", "damaged", "wrecked"]
    assert props["explosive_barrel"]["era"] == "post_apoc"
    assert props["explosion_pack"]["era"] == "universal"
    scenes = {item["scene_id"]: item for item in catalog["scenes"]}
    assert scenes["iso_ming_walled_city"]["era"] == "ming_1644"
    assert scenes["iso_wasteland_stronghold"]["era"] == "post_apoc"
    characters = {item["char_id"]: item for item in catalog["characters"]}
    assert characters["ming_soldier"]["world"] == "ming"
    assert characters["apoc_raider"]["era"] == "post_apoc"
    vehicles = {item["vehicle_id"]: item for item in catalog["vehicles"]}
    assert vehicles["offroad_suv"]["era"] == "modern"
    assert vehicles["sport_moto"]["deprecated"] is False
