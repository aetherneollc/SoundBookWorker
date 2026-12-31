"""QC for the twelve procedural scene packs."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))

import gen_scene
from qc_pixels import qc_scene
from scene_templates import SCENES, TEMPLATES

PIPELINE = Path(__file__).resolve().parent
LIBRARY = PIPELINE.parent / "library" / "scenes"
SOURCE_KEYS = (
    "origin", "provider", "model", "prompt", "seed", "cost_usd", "license",
    "author", "source_url", "input_hash", "created_at",
)
SCENE_IDS = [spec["scene_id"] for spec in SCENES]


def _rgba(path: Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("RGBA"))


def _detail(path: Path) -> tuple[int, float, float]:
    crop = _rgba(path)[80:261, 70:251, :3]
    packed = crop[..., 0].astype(np.uint32) << 16 | crop[..., 1].astype(np.uint32) << 8 | crop[..., 2]
    _unique, counts = np.unique(packed, return_counts=True)
    diff = np.zeros(crop.shape[:2], dtype=bool)
    diff[:, 1:] |= np.any(crop[:, 1:] != crop[:, :-1], axis=-1)
    diff[1:, :] |= np.any(crop[1:, :] != crop[:-1, :], axis=-1)
    return int(counts.size), float(counts.max() / counts.sum()), float(diff.mean())


def _alphas(path: Path) -> set[int]:
    return set(np.unique(_rgba(path)[..., 3]).tolist())


@pytest.mark.parametrize("scene_id", SCENE_IDS)
def test_library_scene_passes_qc_and_is_not_flat(scene_id):
    folder = LIBRARY / scene_id
    report = qc_scene(folder)
    assert report["ok"], report["issues"]
    unique, dominant, edges = _detail(folder / "bg.png")
    assert unique >= 10, (scene_id, unique)
    assert dominant <= 0.45, (scene_id, dominant)
    assert edges >= 0.10, (scene_id, edges)
    assert _alphas(folder / "bg.png") == {255}
    data = json.loads((folder / "scene.json").read_text(encoding="utf-8"))
    assert data["template"] in TEMPLATES
    assert data["size"] == [320, 320]
    source = json.loads((folder / "source.json").read_text(encoding="utf-8"))
    assert set(SOURCE_KEYS) <= set(source)
    assert source["cost_usd"] == 0
    assert "sk-" not in json.dumps(source, ensure_ascii=False)
    for occ in data["occluders"]:
        alphas = _alphas(folder / occ["file"])
        assert alphas <= {0, 255}
        assert 0 in alphas and 255 in alphas
    for state in data["states"].values():
        for payload in state["values"].values():
            if payload:
                assert _alphas(folder / payload["file"]) <= {0, 255}


@pytest.mark.parametrize("scene_id", SCENE_IDS)
def test_procedural_rebuild_passes_qc(scene_id, tmp_path):
    folder = gen_scene.build_scene(scene_id, tmp_path / scene_id, backend="procedural")
    report = qc_scene(folder)
    assert report["ok"], report["issues"]


def test_konbini_night_contract():
    data = json.loads((LIBRARY / "konbini_night" / "scene.json").read_text(encoding="utf-8"))
    assert data["template"] == "street_storefront"
    assert data["palette"] == "night"
    assert data["lanes"] == {"far": 204, "mid": 222, "near": 240}
    assert set(data["anchors"]) >= {
        "door", "window", "curb", "road_center", "sidewalk_left", "sidewalk_right",
    }
    pole = data["occluders"][0]
    assert pole == {"file": "occ_pole.png", "pos": [248, 150], "base_y": 216}
    assert data["states"]["door"]["default"] == "closed"
    assert data["states"]["door"]["values"]["open"]["file"] == "state_door_open.png"
    flicker = data["ambient"][0]
    assert flicker["kind"] == "flicker"
    assert flicker["period"] == [40, 160]
    assert (LIBRARY / "konbini_night" / "state_door_open.png").is_file()


def test_corridor_anchors_and_states():
    data = json.loads((LIBRARY / "corridor_office" / "scene.json").read_text(encoding="utf-8"))
    assert data["template"] == "corridor"
    assert set(data["anchors"]) >= {"elevator", "reader", "hall_left", "hall_right", "center"}
    assert set(data["states"]) >= {"door", "indicator"}
    assert data["states"]["indicator"]["values"]["alert"]["file"] == "state_indicator_alert.png"
    assert (LIBRARY / "corridor_office" / "state_indicator_alert.png").is_file()


def test_ambient_effects_are_attached():
    snow = json.loads((LIBRARY / "snow_street" / "scene.json").read_text(encoding="utf-8"))
    cafe = json.loads((LIBRARY / "cafe_interior" / "scene.json").read_text(encoding="utf-8"))
    night = json.loads((LIBRARY / "office_night" / "scene.json").read_text(encoding="utf-8"))
    assert snow["ambient"][0]["kind"] == "snow"
    assert cafe["ambient"][0]["kind"] == "steam"
    assert night["ambient"][0]["kind"] == "window_glow"
    assert "door" in night["states"] and "window_glow" in night["states"]
    room = json.loads((LIBRARY / "apartment_room_night" / "scene.json").read_text(encoding="utf-8"))
    assert set(room["states"]) >= {"door", "lamp"}
    assert room["occluders"][0]["file"] == "occ_desk.png"


def test_templates_cover_the_twelve_packs():
    assert set(TEMPLATES) == {
        "street_storefront", "room_interior", "office", "corridor", "waterfront_road", "open_street",
    }
    assert len(SCENE_IDS) == 12
    assert {spec["template"] for spec in SCENES} <= set(TEMPLATES)


def test_procedural_backend_does_not_call_kolors(monkeypatch, tmp_path):
    def boom(*_args, **_kwargs):
        raise AssertionError("procedural backend called Kolors")

    monkeypatch.setattr(gen_scene, "_fetch_kolors", boom)
    folder = gen_scene.build_scene("cafe_interior", tmp_path / "cafe", backend="procedural")
    assert qc_scene(folder)["ok"]


def test_hybrid_times_out_into_procedural(monkeypatch, tmp_path):
    monkeypatch.setattr(gen_scene, "_keys_available", lambda: True)

    def slow(*_args, **_kwargs):
        time.sleep(30)
        raise RuntimeError("too late")

    monkeypatch.setattr(gen_scene, "SKY_CACHE", tmp_path / "cache")
    monkeypatch.setattr(gen_scene, "_fetch_kolors", slow)
    started = time.perf_counter()
    folder = gen_scene.build_scene("konbini_night", tmp_path / "k", backend="hybrid", ai_timeout=0.2)
    assert time.perf_counter() - started < 3
    report = qc_scene(folder)
    assert report["ok"], report["issues"]
    source = json.loads((folder / "source.json").read_text(encoding="utf-8"))
    assert source["provider"] == ""
    assert source["cost_usd"] == 0


def test_hybrid_keeps_a_returned_plate(monkeypatch, tmp_path):
    monkeypatch.setattr(gen_scene, "SKY_CACHE", tmp_path / "cache")
    monkeypatch.setattr(gen_scene, "_keys_available", lambda: True)

    def fake(prompt, negative, seed, dest):
        Image.new("RGB", (64, 64), (24, 48, 96)).save(dest)
        return Path(dest)

    monkeypatch.setattr(gen_scene, "_fetch_kolors", fake)
    folder = gen_scene.build_scene("seaside_road_day", tmp_path / "sea", backend="hybrid", ai_timeout=5)
    report = qc_scene(folder)
    assert report["ok"], report["issues"]
    source = json.loads((folder / "source.json").read_text(encoding="utf-8"))
    assert source["provider"] == "modelhub"
    assert source["cost_usd"] == 0
    assert "sk-" not in source["prompt"]
