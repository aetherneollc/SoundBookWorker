"""Regression tests for render-time stage geometry checks."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from director_audit import audit
from qc.auto_qc import strict_offline_qc
from qc.stage_visibility import check_stage_visibility

LIBRARY = ROOT / "library"
ISSUE_KEYS = {"shot_id", "scene_index", "beat_index", "code", "detail"}
POST = {"id": "hitching_post", "pos": [412, 208], "size": [22, 100], "base_y": 308}


def _codes(report, severity="blockers"):
    return [item["code"] for item in report[severity]]


def _assert_issue_shape(item):
    assert set(item) == ISSUE_KEYS
    assert isinstance(item["shot_id"], str)
    assert type(item["scene_index"]) is int
    assert type(item["beat_index"]) is int
    assert item["code"] and item["detail"]


def _actor(actor_id, x, y, action="walk", start=0, end=24):
    return {
        "id": actor_id,
        "char_id": "ming_soldier_v3",
        "tracks": [{
            "start_frame": start,
            "end_frame": end,
            "action": action,
            "facing": 1,
            "from": [x, y],
            "to": [x, y],
        }],
    }


def _shot(shot_id, start=0, end=24, **extra):
    shot = {
        "id": shot_id,
        "start_frame": start,
        "end_frame": end,
        "scene_index": 0,
        "beat_index": start // 24,
        "scene_id": "ming_city_wall_rain",
        "shot_type": "establish_wide",
        "camera": {"landscape": {"zoom": 1, "x": 200, "y": 110}},
        "actors": [],
        "props": [],
        "events": [],
    }
    shot.update(extra)
    return shot


def _stage(shots, **extra):
    stage = {
        "fps": 24,
        "total_frames": shots[-1]["end_frame"],
        "output_mode": "production",
        "cast": {"guard": {"char_id": "ming_soldier_v3"}},
        "shots": shots,
        "captions": [],
    }
    stage.update(extra)
    return stage


def _occluded_stage():
    # Foot on the hitching post. Body is shadow_w*2 by height_px (36x75), so the
    # 22px post covers about 61% and clears the 30% limit.
    shot = _shot("gate", actors=[_actor("guard", 423, 290)])
    return _stage([shot])


def test_hitching_post_blocks_when_it_covers_more_than_30_percent():
    report = check_stage_visibility(_occluded_stage(), library_root=LIBRARY)
    assert report["ok"] is False, report
    hits = [item for item in report["blockers"] if item["code"] == "actor_occluded_by_foreground"]
    assert len(hits) == 1
    _assert_issue_shape(hits[0])
    assert hits[0]["shot_id"] == "gate"
    assert hits[0]["scene_index"] == 0
    assert "hitching_post" in hits[0]["detail"]
    assert report["warnings"] == []


def test_demo_mode_keeps_foreground_occlusion_as_a_warning():
    report = check_stage_visibility(_occluded_stage(), library_root=LIBRARY, output_mode="demo")
    assert report["ok"] is True, report
    assert report["blockers"] == []
    assert _codes(report, "warnings") == ["actor_occluded_by_foreground"]


def test_caption_claim_blocks_when_filter_case_is_on_the_ground():
    shot = _shot(
        "pickup",
        scene_id="yard",
        camera={"landscape": {"zoom": 1, "x": 0, "y": 80}},
        actors=[_actor("hero", 220, 280)],
        props=[{"id": "filter_case", "prop_id": "wasteland_filter_case", "holdable": True, "at": [30, 280]}],
    )
    stage = _stage([shot], cast={"hero": {"char_id": "ming_soldier_v3"}}, captions=[{
        "start_frame": 0,
        "end_frame": 20,
        "text": "滤芯箱在我手上。",
        "claims": {
            "scene_index": 3,
            "beat_index": 7,
            "shot_id": "pickup",
            "speaker": "",
            "visible": [],
            "held": {"hero": "filter_case"},
            "event": "",
        },
    }])
    report = check_stage_visibility(stage, library_root=LIBRARY)
    assert report["ok"] is False, report
    hits = [item for item in report["blockers"] if item["code"] == "caption_claim_not_held"]
    assert len(hits) == 1
    _assert_issue_shape(hits[0])
    assert hits[0]["shot_id"] == "pickup"
    assert hits[0]["scene_index"] == 3
    assert hits[0]["beat_index"] == 7
    assert "filter_case" in hits[0]["detail"]


def test_holdable_prop_cannot_vanish_without_an_event_or_occupy_two_places():
    first = _shot(
        "has_case",
        scene_id="yard",
        props=[
            {"id": "filter_case", "prop_id": "wasteland_filter_case", "holdable": True, "at": [40, 280]},
            {"id": "cargo", "at": [80, 280]},
            {"id": "lantern", "at": [120, 280]},
        ],
    )
    second = _shot("gone", start=24, end=48, scene_id="yard", beat_index=1)
    vanished = check_stage_visibility(_stage([first, second], cast={}), library_root=LIBRARY)
    assert vanished["ok"] is False, vanished
    details = [item["detail"] for item in vanished["blockers"] if item["code"] == "prop_uniqueness"]
    assert any("filter_case" in detail and "disappears" in detail for detail in details)
    assert any("cargo" in detail and "disappears" in detail for detail in details)
    assert not any("lantern" in detail for detail in details)
    second["events"] = [{"frame": 24, "op": "leave", "prop": "filter_case"}]
    # cargo is still unexplained; drop it so the leave excuse can clear the shot.
    first["props"] = [prop for prop in first["props"] if prop["id"] == "filter_case"]
    excused = check_stage_visibility(_stage([first, second], cast={}), library_root=LIBRARY)
    assert excused["ok"] is True, excused

    both = _shot(
        "both",
        scene_id="yard",
        props=[{"id": "filter_case", "holdable": True, "holder": "hero", "at": [40, 280]}],
    )
    dual = check_stage_visibility(_stage([both], cast={}), library_root=LIBRARY)
    assert dual["ok"] is False
    assert any("same frame" in item["detail"] for item in dual["blockers"] if item["code"] == "prop_uniqueness")


def test_mixed_art_family_blocks(tmp_path):
    library = tmp_path / "library"
    for char_id, family in (("blue_armor", "pixel_v3"), ("raider", "pixel_r2")):
        folder = library / "characters" / char_id
        folder.mkdir(parents=True)
        (folder / "character.json").write_text(json.dumps({
            "char_id": char_id,
            "art_family": family,
            "height_px": 75,
            "shadow_w": 18,
        }), encoding="utf-8")
    stage = _stage(
        [_shot("cast", scene_id="studio", actors=[])],
        cast={"guard": {"char_id": "blue_armor"}, "raider": {"char_id": "raider"}},
    )
    report = check_stage_visibility(stage, library_root=library)
    assert report["ok"] is False, report
    hits = [item for item in report["blockers"] if item["code"] == "mixed_art_family"]
    assert len(hits) == 1
    assert "pixel_v3" in hits[0]["detail"] and "pixel_r2" in hits[0]["detail"]

    same = json.loads((library / "characters" / "raider" / "character.json").read_text(encoding="utf-8"))
    same["art_family"] = "pixel_v3"
    (library / "characters" / "raider" / "character.json").write_text(json.dumps(same), encoding="utf-8")
    assert check_stage_visibility(stage, library_root=library)["ok"] is True


def test_pixel_profile_blocks_soft_scale_and_non_closeup_zoom():
    wide = _stage([_shot("wide", shot_type="establish_wide", camera={"landscape": {"zoom": 2, "x": 0, "y": 0}})], cast={})
    zoomed = check_stage_visibility(wide)
    assert zoomed["ok"] is False, zoomed
    assert any("zoom" in item["detail"] for item in zoomed["blockers"] if item["code"] == "invalid_pixel_render_profile")

    soft = _stage([_shot("soft")], cast={}, integer_scale=False)
    assert any(item["code"] == "invalid_pixel_render_profile" for item in check_stage_visibility(soft)["blockers"])
    filtered = check_stage_visibility(_stage([_shot("filtered")], cast={}), qc_report={"zoom_filter": "lanczos"})
    assert any("zoom_filter" in item["detail"] for item in filtered["blockers"] if item["code"] == "invalid_pixel_render_profile")

    close = _stage([_shot(
        "eyes",
        shot_type="closeup_plate",
        closeup_id="ming_soldier_v3_eyes",
        camera={"landscape": {"zoom": 2, "x": 40, "y": 40}},
    )], cast={})
    assert check_stage_visibility(close)["ok"] is True, close

    realism = _stage(
        [_shot("plate", camera={"landscape": {"zoom": 2, "x": 0, "y": 0}})],
        cast={},
        render_mode="realism",
        integer_scale=False,
    )
    assert check_stage_visibility(realism, qc_report={"render_mode": "realism", "zoom_filter": "lanczos"})["ok"] is True


def test_clean_stage_passes(tmp_path):
    library = tmp_path / "library"
    scene = library / "scenes" / "ming_city_wall_rain"
    scene.mkdir(parents=True)
    (scene / "scene.json").write_text(json.dumps({
        "size": [640, 320],
        "occluders": [POST],
    }), encoding="utf-8")
    for char_id in ("blue_armor", "ally"):
        folder = library / "characters" / char_id
        folder.mkdir(parents=True)
        (folder / "character.json").write_text(json.dumps({
            "char_id": char_id,
            "art_family": "pixel_v3",
            "cell": [48, 80],
            "foot": [24, 76],
            "shadow_w": 18,
            "height_px": 75,
        }), encoding="utf-8")
    prop = library / "props" / "wasteland_filter_case"
    prop.mkdir(parents=True)
    (prop / "prop.json").write_text(json.dumps({
        "prop_id": "wasteland_filter_case",
        "holdable": True,
        "cell": [19, 12],
        "foot": [9, 10],
    }), encoding="utf-8")
    shot = _shot(
        "clear",
        camera={"landscape": {"zoom": 1, "x": 0, "y": 80}},
        actors=[_actor("hero", 80, 250)],
        props=[{"id": "filter_case", "prop_id": "wasteland_filter_case", "holder": "hero"}],
    )
    stage = _stage([shot], cast={
        "hero": {"char_id": "blue_armor"},
        "ally": {"char_id": "ally"},
    }, captions=[{
        "start_frame": 0,
        "end_frame": 20,
        "text": "我拿着滤芯箱。",
        "claims": {
            "scene_index": 0,
            "beat_index": 0,
            "shot_id": "clear",
            "speaker": "hero",
            "visible": ["hero", "filter_case"],
            "held": {"hero": "filter_case"},
            "event": "walk",
        },
    }])
    report = check_stage_visibility(stage, library_root=library)
    assert report["ok"] is True, report
    assert report["blockers"] == []
    assert report["warnings"] == []


def test_strict_offline_qc_publishes_structured_visibility_blockers(tmp_path):
    stage = _occluded_stage()
    stage["library"] = str(LIBRARY)
    stage_dir = tmp_path / "stage"
    stage_dir.mkdir()
    (stage_dir / "stage.json").write_text(json.dumps(stage), encoding="utf-8")
    qc_path = stage_dir / "qc.json"
    qc_path.write_text(json.dumps({"decode_ok": True}), encoding="utf-8")
    report = strict_offline_qc(stage_dir, qc_path)
    assert report["ok"] is False, report
    assert "gate" in report["failed_shot_ids"]
    assert any(item["code"] == "actor_occluded_by_foreground" and item["severity"] == "blocker" for item in report["blockers"])
    assert any(item.startswith("actor_occluded_by_foreground:") for item in report["issues"])
    structured = [item for item in report["structured_issues"] if item["code"] == "actor_occluded_by_foreground"]
    assert len(structured) == 1
    _assert_issue_shape(structured[0])
    assert structured[0]["shot_id"] == "gate"
    assert structured[0]["scene_index"] == 0
    assert structured[0]["beat_index"] == 0


def test_declared_production_upgrades_continuity_and_stamps_shot_index():
    camera = {"landscape": {"zoom": 1, "x": 0, "y": 0}}
    actor = {"id": "lin", "tracks": [{"from": [100, 200], "to": [100, 200], "facing": 1, "action": "idle"}]}

    def shot(shot_id, start, **extra):
        row = {
            "id": shot_id,
            "start_frame": start,
            "end_frame": start + 24,
            "scene_id": "yard",
            "camera": camera,
            "actors": [actor],
            "props": [],
            "events": [],
        }
        row.update(extra)
        return row

    same = audit({
        "fps": 24,
        "total_frames": 48,
        "output_mode": "production",
        "shots": [shot("A", 0), shot("B", 24)],
    })
    repeated = [item for item in same["issues"] if item["code"] == "same_camera_consecutive"]
    assert len(repeated) == 1
    assert repeated[0]["severity"] == "blocker"
    assert repeated[0]["scene_index"] == 1
    assert repeated[0]["beat_index"] == 1

    present = shot("A", 0, scene_index=4, beat_index=8)
    missing = shot("B", 24, actors=[], scene_index=4, beat_index=9)
    returned = shot("C", 48, scene_index=4, beat_index=10)
    vanished = audit({
        "fps": 24,
        "total_frames": 72,
        "output_mode": "production",
        "shots": [present, missing, returned],
    })
    gone = [item for item in vanished["issues"] if item["code"] == "actor_vanished"]
    assert len(gone) == 1
    assert gone[0]["severity"] == "blocker"
    assert gone[0]["shot_id"] == "B"
    assert gone[0]["scene_index"] == 4
    assert gone[0]["beat_index"] == 9


def test_semi_transparent_sprite_and_eroded_variant_thighs_block(tmp_path):
    from PIL import Image

    lib = tmp_path / "library"
    char_dir = lib / "characters" / "hero_v3"
    (char_dir / "variants").mkdir(parents=True)
    (char_dir / "character.json").write_text(json.dumps({
        "char_id": "hero_v3",
        "art_family": "pixel_v3",
        "cell": [40, 60],
        "foot": [20, 56],
        "carry_actions": {"crate": ["idle"]},
        "actions": {"idle": {"frames": 1, "fps": 1, "directions": {"side": {"row": 0}}}},
    }), encoding="utf-8")

    # Base sheet has solid opaque torso + thighs (y=12..56)
    base = Image.new("RGBA", (40, 60), (0, 0, 0, 0))
    for y in range(12, 56):
        for x in range(14, 26):
            base.putpixel((x, y), (44, 50, 71, 255))
    base.save(char_dir / "sheet.png")

    # Defective variant: semi-transparent & eroded thighs (y=22..56)
    bad_var = base.copy()
    for y in range(22, 56):
        for x in range(14, 26):
            bad_var.putpixel((x, y), (44, 50, 71, 90 if y < 32 else 0))
    bad_var.save(char_dir / "variants" / "crate.png")

    prop_dir = lib / "props" / "crate"
    prop_dir.mkdir(parents=True)
    (prop_dir / "prop.json").write_text(json.dumps({"prop_id": "crate", "holdable": True}), encoding="utf-8")
    Image.new("RGBA", (12, 12), (120, 100, 60, 255)).save(prop_dir / "sheet.png")

    stage = {
        "output_mode": "production",
        "cast": {"hero": {"char_id": "hero_v3"}},
        "props": {"cargo": {"prop_id": "crate"}},
        "shots": [{
            "id": "s0",
            "start_frame": 0,
            "end_frame": 24,
            "scene_id": "yard",
            "camera": {"landscape": {"zoom": 1, "x": 0, "y": 0}},
            "actors": [{"id": "hero", "tracks": [{"from": [60, 120], "to": [60, 120], "action": "idle"}]}],
            "props": [{"id": "cargo", "prop_id": "crate", "holder": "hero"}],
            "events": [],
        }],
    }
    report = check_stage_visibility(stage, lib)
    codes = {item["code"] for item in report["blockers"]}
    assert "semi_transparent_sprite" in codes
    assert "corrupted_variant_silhouette" in codes

    # Sheared upper/lower body (e.g. bent upper torso shifted 10px ahead of upright legs) blocks too.
    sheared = Image.new("RGBA", (40, 60), (0, 0, 0, 0))
    for y in range(12, 34):
        for x in range(23, 35):
            sheared.putpixel((x, y), (60, 80, 50, 255))
    for y in range(34, 56):
        for x in range(14, 26):
            sheared.putpixel((x, y), (44, 50, 71, 255))
    sheared.save(char_dir / "variants" / "crate.png")
    report2 = check_stage_visibility(stage, lib)
    codes2 = {item["code"] for item in report2["blockers"]}
    assert "disconnected_character_body" in codes2


