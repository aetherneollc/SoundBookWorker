from __future__ import annotations

import sys
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from asset_era_gate import validate_stage_assets


def test_wasteland_v7_production_profile_rejects_historical_assets_only_when_opted_in(tmp_path):
    stage = {"cast": {"lead": {"char_id": "apoc_survivor"}}}
    assert validate_stage_assets(stage, "apocalypse", tmp_path, mode="production") == []

    stage["asset_profile"] = "wasteland_v7"
    issues = validate_stage_assets(stage, "apocalypse", tmp_path, mode="production")
    assert any("character:apoc_survivor" in issue and "wasteland_v7" in issue for issue in issues)


def test_wasteland_v7_profile_does_not_reject_historical_assets_in_preview(tmp_path):
    stage = {
        "asset_profile": "wasteland_v7",
        "cast": {"lead": {"char_id": "apoc_survivor"}},
    }
    assert validate_stage_assets(stage, "apocalypse", tmp_path, mode="preview") == []


def test_wasteland_v7_production_profile_rejects_legacy_image_fingerprint_under_alias(tmp_path):
    source = ROOT / "library" / "characters" / "apoc_survivor" / "sheet.png"
    alias_dir = tmp_path / "characters" / "renamed_asset"
    alias_dir.mkdir(parents=True)
    shutil.copyfile(source, alias_dir / "sheet.png")
    stage = {
        "asset_profile": "wasteland_v7",
        "cast": {"lead": {"char_id": "renamed_asset"}},
    }

    issues = validate_stage_assets(stage, "apocalypse", tmp_path, mode="production")
    assert any("cast" in issue and "character:renamed_asset" in issue and "source fingerprint" in issue for issue in issues)
