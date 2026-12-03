from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from build_catalog import build_catalog

PIPELINE = Path(__file__).resolve().parent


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
    assert catalog["characters"] == [{"char_id": "office_boss", "name": "老板", "tags": ["男"], "actions": ["idle", "walk"]}]
    assert catalog["props"] == [{
        "prop_id": "cardboard_box", "title": "纸箱", "tags": ["办公"],
        "states": ["default", "open"], "holdable": True,
    }]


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
    assert saved["schema_version"] == 1
