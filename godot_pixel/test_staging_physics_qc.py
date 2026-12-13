"""Physics QC: wall clipping and body clipping before a video is accepted."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import qc_staging_physics  # noqa: E402
import render_pixel_story  # noqa: E402

LIBRARY = ROOT / "library"


def _actor(actor_id: str, origin, dest, action: str = "idle", **extra) -> dict:
    track = {
        "start_frame": 0,
        "end_frame": 24,
        "action": action,
        "facing": 1,
        "from": list(origin),
        "to": list(dest),
    }
    track.update(extra)
    return {"id": actor_id, "tracks": [track]}


def _stage(scene_id: str, actors: list[dict], shot_id: str = "shot") -> dict:
    return {
        "schema_version": 2,
        "fps": 24,
        "library": "library",
        "shots": [{
            "id": shot_id,
            "scene_id": scene_id,
            "start_frame": 0,
            "end_frame": 24,
            "actors": actors,
            "props": [],
        }],
    }


def _audit(stage: dict) -> dict:
    return qc_staging_physics.audit_stage_physics(stage, LIBRARY)


def test_corridor_walk_through_the_left_wall_fails():
    stage = _stage("corridor_office", [
        _actor("daoist", [-14, 240], [141, 240], action="walk"),
    ])
    report = _audit(stage)
    assert report["ok"] is False
    assert report["wall_clip_count"] >= 1
    clip = next(item for item in report["errors"] if item["kind"] == "wall_clip")
    assert clip["side"] == "left"
    assert clip["shot_id"] == "shot"
    assert clip["actor_id"] == "daoist"
    assert clip["x"] == -14
    assert clip["wall_x"] == 108
    assert clip["action"] == "walk"


def test_corridor_foreground_entry_stays_inside_the_walls():
    stage = _stage("corridor_office", [
        _actor("daoist", [125, 290], [141, 240], action="walk"),
    ])
    report = _audit(stage)
    assert report["ok"] is True
    assert report["wall_clip_count"] == 0
    assert report["body_clip_count"] == 0
    assert report["errors"] == []


def test_armed_standoff_closer_than_68px_fails():
    stage = _stage("urban_konbini_night", [
        _actor("daoist", [173, 298], [173, 298], action="draw_weapon"),
        _actor("clerk_yao", [217, 298], [217, 298], action="aim"),
    ])
    report = _audit(stage)
    assert report["ok"] is False
    assert report["body_clip_count"] >= 1
    clip = next(item for item in report["errors"] if item["kind"] == "body_clip")
    assert clip["shot_id"] == "shot"
    assert set(clip["actors"]) == {"daoist", "clerk_yao"}
    assert clip["dist_px"] == 44
    assert clip["min_px"] == 68
    assert set(clip["actions"]) == {"draw_weapon", "aim"}


def test_armed_standoff_at_82px_passes():
    stage = _stage("urban_konbini_night", [
        _actor("daoist", [135, 298], [135, 298], action="draw_weapon"),
        _actor("clerk_yao", [217, 298], [217, 298], action="aim"),
    ])
    report = _audit(stage)
    assert report["ok"] is True
    assert report["body_clip_count"] == 0
    assert report["wall_clip_count"] == 0
    assert abs(217 - 135) == 82


def test_active_slash_versus_parry_is_not_a_body_clip():
    stage = _stage("urban_konbini_night", [
        _actor("daoist", [180, 298], [180, 298], action="slash"),
        _actor("clerk_yao", [220, 298], [220, 298], action="parry"),
    ])
    report = _audit(stage)
    assert abs(220 - 180) == 40
    assert report["ok"] is True
    assert report["body_clip_count"] == 0
    assert report["wall_clip_count"] == 0


def test_start_end_and_duration_tracks_still_see_the_wall():
    by_start = _stage("corridor_office", [{
        "id": "daoist",
        "tracks": [{
            "start": 0, "end": 12, "action": "walk",
            "from": [-14, 240], "to": [141, 240],
        }],
    }])
    by_duration = _stage("corridor_office", [{
        "id": "daoist",
        "tracks": [{
            "duration": 12, "action": "idle",
            "from": [-14, 240], "to": [-14, 240],
        }],
    }])
    for stage in (by_start, by_duration):
        report = _audit(stage)
        assert report["ok"] is False
        assert any(item["kind"] == "wall_clip" and item["side"] == "left" for item in report["errors"])


def test_render_gate_rejects_a_wall_clip_before_frames(tmp_path):
    stage = _stage("corridor_office", [
        _actor("daoist", [-14, 240], [141, 240], action="walk"),
    ])
    result = _audit(stage)
    qc = tmp_path / "qc.json"
    with pytest.raises(RuntimeError, match="wall_clip"):
        render_pixel_story._reject_staging_physics(result, qc)
    written = qc.read_text(encoding="utf-8")
    assert '"ok": false' in written
    assert "physics_qc" in written


def test_render_gate_accepts_a_clear_stage():
    stage = _stage("corridor_office", [
        _actor("daoist", [125, 290], [141, 240], action="walk"),
    ])
    result = _audit(stage)
    render_pixel_story._reject_staging_physics(result, None)
