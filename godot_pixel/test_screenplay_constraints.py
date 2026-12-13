"""Tests for Layer-1 pixel film compiler constraints, ghost caps, and caption claims."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest
from PIL import Image

import screenplay

ROOT = Path(__file__).resolve().parent
LIBRARY = ROOT / "library"
PLAYER_GD = ROOT / "v2" / "story_player_v2.gd"


def _base_apoc_play(beats: list[dict], *, extra_cast: dict | None = None, sequences: list[dict] | None = None) -> dict:
    cast = {
        "hero": {"char": "apoc_survivor_v3", "name": "沈砾", "vehicle": "wasteland_suv_side"},
        "keeper": {"char": "apoc_raider_v3", "name": "守卫"},
    }
    if extra_cast:
        cast.update(extra_cast)
    return {
        "screenplay_version": 1,
        "title": "约束测试",
        "theme": "apocalypse",
        "language": "zh",
        "music": "none",
        "cast": cast,
        "sequences": sequences if sequences is not None else [
            {"type": "scene", "place": "apoc_highway_outpost", "beats": beats},
        ],
    }


# ---- 1. Vista whitelist validation ----

def test_vista_narration_validator_enforces_shows_and_forbids():
    meta = {
        "scene_id": "iso_wasteland_stronghold",
        "shows": ["公路", "废土要塞", "装甲车", "沙地", "碉堡"],
        "forbids": ["哨亭窗灯", "油泵灯"],
    }
    # Allowed: time, weather, direction, general people, and items in `shows`.
    assert screenplay.validate_vista_narration(
        meta,
        ["旧纪元第四百一十二天，沙暴席卷废土要塞，只有一条公路向西延伸。"],
        other_landmarks={"净水泵", "铁门"},
    ) is None

    # Rejected: explicit forbids item.
    err_forbid = screenplay.validate_vista_narration(meta, ["哨亭窗灯在风沙中闪烁。"])
    assert err_forbid is not None and "哨亭窗灯" in err_forbid

    # Rejected: scene-specific micro-landmark not in shows.
    err_micro = screenplay.validate_vista_narration(meta, ["西侧的净水泵彻底停转了。"])
    assert err_micro is not None and "净水泵" in err_micro

    # Rejected: caller-supplied other_landmarks item not in shows.
    err_other = screenplay.validate_vista_narration(
        meta, ["远处铁门紧闭。"], other_landmarks={"铁门"}
    )
    assert err_other is not None and "铁门" in err_other

    # Allowed when the landmark IS declared in `shows`.
    meta_with_pump = {**meta, "shows": meta["shows"] + ["净水泵"]}
    assert screenplay.validate_vista_narration(meta_with_pump, ["西侧的净水泵彻底停转了。"]) is None

    # Backward-compatible: no shows/forbids means no false positive.
    assert screenplay.validate_vista_narration({"scene_id": "legacy_map"}, ["门灯和净水泵都在。"]) is None


def test_vista_direct_rejects_unlisted_landmark_in_narration(tmp_path):
    play = _base_apoc_play(
        [],
        sequences=[
            {
                "type": "vista",
                "map": "iso_wasteland_stronghold",
                "weather": ["dust"],
                "text": "远处净水泵已经停转，门灯也灭了。",
            }
        ],
    )
    with pytest.raises(screenplay.ScreenplayError, match="does not show"):
        screenplay.direct(play, tmp_path / "vista_bad", voice="none")


# ---- 2. Holdable prop size, carry binding, and automatic mechanism handoff ----

def test_validate_holdable_prop_size_checks_ground_vs_held_tolerance(tmp_path):
    props_root = tmp_path / "props"

    # (a) Within 10% -> passes.
    ok_dir = props_root / "ok_box"
    ok_dir.mkdir(parents=True)
    (ok_dir / "prop.json").write_text(json.dumps({
        "holdable": True,
        "states": {
            "default": {"size": [20, 20]},
            "held": {"size": [22, 21]},
        },
    }), encoding="utf-8")
    screenplay.validate_holdable_prop_size("ok_box", library=tmp_path)

    # (b) Differs by > 10% via state size -> raises ScreenplayError.
    bad_dir = props_root / "bad_box"
    bad_dir.mkdir(parents=True)
    (bad_dir / "prop.json").write_text(json.dumps({
        "holdable": True,
        "states": {
            "ground": {"size": [20, 20]},
            "carried": {"size": [30, 20]},
        },
    }), encoding="utf-8")
    with pytest.raises(screenplay.ScreenplayError, match="differs by more than 10%"):
        screenplay.validate_holdable_prop_size("bad_box", library=tmp_path)

    # (c) Differs by > 10% via shared sheet.png row opaque bboxes -> raises ScreenplayError.
    sheet_dir = props_root / "sheet_box"
    sheet_dir.mkdir(parents=True)
    sheet = Image.new("RGBA", (32, 64), (0, 0, 0, 0))
    for x in range(4, 24):      # 20x16 opaque on row 0
        for y in range(8, 24):
            sheet.putpixel((x, y), (200, 180, 120, 255))
    for x in range(2, 30):      # 28x16 opaque on row 1 (40% wider)
        for y in range(40, 56):
            sheet.putpixel((x, y), (200, 180, 120, 255))
    sheet.save(sheet_dir / "sheet.png")
    (sheet_dir / "prop.json").write_text(json.dumps({
        "holdable": True,
        "cell": [32, 32],
        "states": {
            "default": {"row": 0, "frames": 1, "fps": 1},
            "held": {"row": 1, "frames": 1, "fps": 1},
        },
    }), encoding="utf-8")
    with pytest.raises(screenplay.ScreenplayError, match="differs by more than 10%"):
        screenplay.validate_holdable_prop_size("sheet_box", library=tmp_path)

    # (d) Missing held state (e.g. real wasteland_filter_case) -> no false positive.
    screenplay.validate_holdable_prop_size("wasteland_filter_case", library=LIBRARY)


def test_carry_records_prop_take_carry_flag_and_auto_handoff_before_mechanism_state(tmp_path):
    play = _base_apoc_play([
        {"do": "present", "who": "hero", "at": 0.30, "facing": "right"},
        {"do": "place", "thing": "cargo", "asset": "wasteland_filter_case", "at": 0.40},
        {"do": "place", "thing": "pump", "asset": "wasteland_water_pump", "at": 0.62},
        {"do": "act", "who": "hero", "act": "pickup", "thing": "cargo", "carry": True,
         "text": "他抱起滤芯箱。"},
        # Intentionally omit `put_down`: compiler must auto-insert prop_place (+ prop_move) before prop_state.
        {"do": "act", "who": "hero", "act": "use", "thing": "pump", "short": 28, "state": "running",
         "text": "他把滤芯装进水泵，启动了机器。"},
    ])
    stage_path, _ = screenplay.direct(play, tmp_path / "carry", voice="none")
    stage = json.loads(stage_path.read_text(encoding="utf-8"))

    take_events = [
        ev for shot in stage["shots"] for ev in shot["events"]
        if ev.get("op") == "prop_take" and ev.get("prop") == "cargo"
    ]
    assert len(take_events) == 1
    assert take_events[0].get("carry") is True
    assert take_events[0].get("carry_variant") == "wasteland_filter_case"

    pump_shot = next(
        shot for shot in stage["shots"]
        if any(ev.get("op") == "prop_state" and ev.get("prop") == "pump" and ev.get("state") == "running"
               for ev in shot["events"])
    )
    place_ev = next(
        (ev for ev in pump_shot["events"] if ev.get("op") == "prop_place" and ev.get("prop") == "cargo"),
        None,
    )
    state_ev = next(
        ev for ev in pump_shot["events"]
        if ev.get("op") == "prop_state" and ev.get("prop") == "pump" and ev.get("state") == "running"
    )
    assert place_ev is not None, "carried prop must be placed/moved before mechanism state changes"
    assert place_ev["frame"] < state_ev["frame"]


# ---- 3. Continuous leave / arrive handoff ----

def test_leave_triggers_door_open_with_actor_present_before_enter_seq(tmp_path):
    play = _base_apoc_play([
        {"do": "present", "who": "hero", "at": 0.55, "facing": "left", "parked": True, "car_at": "rusted_fuel_pump"},
        {"do": "leave", "who": "hero", "text": ["他快步走向驾驶室。", "引擎轰鸣，越野车驶离哨站。"]},
    ])
    stage_path, _ = screenplay.direct(play, tmp_path / "leave", voice="none")
    stage = json.loads(stage_path.read_text(encoding="utf-8"))

    story_shots = [s for s in stage["shots"] if not s.get("is_credits")]
    assert len(story_shots) == 2
    walk_shot, away_shot = story_shots[0], story_shots[1]

    # Walk shot keeps hero on stage while opening the car door.
    assert any(a["id"] == "hero" for a in walk_shot["actors"])
    door_open_events = [
        ev for ev in walk_shot["events"]
        if ev.get("op") == "prop_state" and ev.get("prop") == "car" and ev.get("state") == "door_open"
    ]
    assert len(door_open_events) == 1

    # Away shot opens from door_open into enter_seq on its very first frame, then closes to occupied, then drives.
    car_init = next(p for p in away_shot["props"] if p["id"] == "car")
    assert car_init["state"] == "door_open"
    away_car_ops = [(ev["op"], ev.get("state"), ev["frame"] - away_shot["start_frame"])
                    for ev in away_shot["events"] if ev.get("prop") == "car"]
    assert ("prop_state", "enter_seq", 0) in away_car_ops
    states_in_order = [st for op, st, _ in away_car_ops if op == "prop_state"]
    assert states_in_order[0] == "enter_seq"
    assert "occupied" in states_in_order
    assert states_in_order[-1] in {"driving", "driving_lights"}
    assert any(op == "prop_move" for op, _, _ in away_car_ops)


# ---- 4. Occluder-aware positioning & framing ----

def test_place_occluder_avoidance_and_framing(monkeypatch):
    place = screenplay.Place("ming_city_wall_rain")
    # Foreground hitching_post: pos=[412, 208], size=[22, 100], base_y=308 >= near(296).
    assert place.occlusion_ratio(423, place.ground) > 0.30
    safe_x = place.avoid_occluders(423, place.ground)
    assert place.occlusion_ratio(safe_x, place.ground) <= 0.30

    # Background occluder (base_y < actor_y) does not trigger avoidance.
    place.occluders = [{"id": "bg_pillar", "x0": 290, "y0": 150, "x1": 350, "y1": 250, "w": 60, "h": 100, "base_y": 250}]
    assert place.occlusion_ratio(320, place.ground) == 0.0
    assert place.avoid_occluders(320, place.ground) == 320

    # Full-width foreground occluder leaves no safe spot -> raises ScreenplayError.
    place.occluders = [{"id": "wall", "x0": 0, "y0": 150, "x1": 640, "y1": 320, "w": 640, "h": 170, "base_y": 320}]
    with pytest.raises(screenplay.ScreenplayError, match="no unoccluded"):
        place.avoid_occluders(320, place.ground)


def test_director_shifts_actor_and_duel_out_of_foreground_occluder(tmp_path):
    play = {
        "screenplay_version": 1,
        "title": "遮挡测试",
        "theme": "ming",
        "language": "zh",
        "music": "none",
        "cast": {
            "hero": {"char": "ming_soldier_v3", "name": "守兵", "weapon": "ming_saber"},
            "foe": {"char": "qing_bannerman_v3", "name": "旗甲", "weapon": "ming_saber"},
        },
        "sequences": [
            {
                "type": "scene",
                "place": "ming_city_wall_rain",
                "beats": [
                    # x=423 sits dead-center behind hitching_post [412..434], base_y=308 >= 296.
                    {"do": "present", "who": "hero", "at": 423, "armed": True, "facing": "left"},
                    {"do": "present", "who": "foe", "at": 300, "armed": True, "facing": "right"},
                    {"do": "hold", "text": "雨夜对峙。"},
                ],
            }
        ],
    }
    stage_path, _ = screenplay.direct(play, tmp_path / "occ", voice="none")
    stage = json.loads(stage_path.read_text(encoding="utf-8"))
    place = screenplay.Place("ming_city_wall_rain")
    shot0 = stage["shots"][0]
    hero = next(a for a in shot0["actors"] if a["id"] == "hero")
    hx = hero["tracks"][0]["from"][0]
    assert place.occlusion_ratio(hx, place.ground) <= 0.30
    cam = shot0["camera"]["landscape"]
    assert cam["x"] <= hx - 16 and hx + 16 <= cam["x"] + screenplay.VIEW_W // cam["zoom"]


# ---- 5. Ghost trail limits in story_player_v2.gd ----

def test_story_player_v2_caps_ghost_count_alpha_and_direction():
    src = PLAYER_GD.read_text(encoding="utf-8")
    assert "mini(ghosts, 3)" in src
    assert "mini(ghosts, 4)" not in src
    ghosted_match = re.search(r"func _ghosted\(.*?\n(.*?\n){1,12}", src)
    assert ghosted_match is not None
    block = ghosted_match.group(0)
    assert "150 - k * 34" not in block
    assert "clampi(" in block and ", 145)" in block
    assert "top - Vector2i(ghost_dx, 0)" in src
    assert "max_offset" in src


# ---- 6. Auto-merging adjacent identical-camera static shots ----

def test_adjacent_static_same_camera_shots_auto_merge_and_respect_shot_max(tmp_path):
    play = _base_apoc_play([
        {"do": "present", "who": "hero", "at": 0.40, "facing": "right"},
        {"do": "present", "who": "keeper", "at": 0.56, "facing": "left"},
        {"do": "say", "who": "keeper", "wide": True, "line": "站住。"},
        {"do": "say", "who": "hero", "wide": True, "line": "我只送滤芯。"},
    ])
    stage_path, _ = screenplay.direct(play, tmp_path / "merge", voice="none")
    stage = json.loads(stage_path.read_text(encoding="utf-8"))

    story_shots = [s for s in stage["shots"] if not s.get("is_credits")]
    assert len(story_shots) == 1, "two short static dialogue shots with identical camera should merge into one"
    merged = story_shots[0]
    assert merged["end_frame"] - merged["start_frame"] <= screenplay.SHOT_MAX
    assert [c["text"] for c in stage["captions"]] == ["站住。", "我只送滤芯。"]
    assert stage["captions"][0]["end_frame"] <= stage["captions"][1]["start_frame"]

    # Exceeding SHOT_MAX must NOT merge into an oversized shot.
    long_line = "这一段对白非常非常长，长到合并后会超过单个镜头允许的最大帧数上限，因此编译器必须把它们保持在两个独立镜头里。"
    play_long = _base_apoc_play([
        {"do": "present", "who": "hero", "at": 0.40, "facing": "right"},
        {"do": "present", "who": "keeper", "at": 0.56, "facing": "left"},
        {"do": "say", "who": "keeper", "wide": True, "line": long_line},
        {"do": "say", "who": "hero", "wide": True, "line": long_line},
    ])
    stage_path_long, _ = screenplay.direct(play_long, tmp_path / "nomerge", voice="none")
    stage_long = json.loads(stage_path_long.read_text(encoding="utf-8"))
    story_long = [s for s in stage_long["shots"] if not s.get("is_credits")]
    assert len(story_long) == 2


# ---- 7. Pixel render constraints, no-blur zoom=1, and art_family validation ----

def test_render_constraints_and_calm_landscape_zoom_stays_1(tmp_path):
    play = _base_apoc_play([
        {"do": "present", "who": "hero", "at": 0.44, "facing": "right"},
        {"do": "present", "who": "keeper", "at": 0.54, "facing": "left"},
        {"do": "say", "who": "hero", "line": "离得这么近，也不要放大糊图。"},
        {"do": "hold", "close": True, "text": "风沙从两人之间吹过。"},
    ])
    stage_path, _ = screenplay.direct(play, tmp_path / "zoom", voice="none")
    stage = json.loads(stage_path.read_text(encoding="utf-8"))

    assert stage["render_constraints"] == {
        "integer_scale": True,
        "zoom_filter": "nearest",
        "allow_zoom_without_closeup": False,
    }
    for shot in stage["shots"]:
        if not shot.get("closeup_plate"):
            assert shot["camera"]["landscape"]["zoom"] == 1


def test_cast_art_family_validation_rejects_mixed_and_skips_undeclared(tmp_path):
    # Mixing pixel_v3 (apoc_survivor_v3) and pixel_cinematic (apoc_raider) must fail with both names.
    bad_play = _base_apoc_play(
        [{"do": "present", "who": "hero", "at": 0.4}, {"do": "hold", "text": "测试。"}],
        extra_cast={"keeper": {"char": "apoc_raider", "name": "旧掠夺者"}},
    )
    with pytest.raises(screenplay.ScreenplayError, match=r"pixel_v3.*pixel_cinematic|pixel_cinematic.*pixel_v3"):
        screenplay.Director(bad_play)

    # Legacy roles without art_family are skipped without error.
    class FakeRole:
        def __init__(self, char_id: str, doc: dict):
            self.char_id = char_id
            self.doc = doc

    screenplay.validate_cast_art_families({
        "a": FakeRole("legacy_a", {}),
        "b": FakeRole("modern_b", {"art_family": "pixel_v3"}),
    })
    with pytest.raises(screenplay.ScreenplayError, match="alpha.*beta"):
        screenplay.validate_cast_art_families({
            "a": FakeRole("char_a", {"art_family": "alpha"}),
            "b": FakeRole("char_b", {"art_family": "beta"}),
        })


# ---- 8. Caption structured claims & shot scene_index / beat_index ----

def test_captions_include_mechanically_derived_claims_and_shots_have_indices(tmp_path):
    play = _base_apoc_play([
        {"do": "present", "who": "hero", "at": 0.35, "facing": "right", "parked": True, "car_at": "rusted_fuel_pump"},
        {"do": "present", "who": "keeper", "at": 0.55, "facing": "left"},
        {"do": "place", "thing": "cargo", "asset": "wasteland_filter_case", "at": 0.44},
        {"do": "say", "who": "keeper", "wide": True, "line": "带好箱子，马上出发。"},
        {"do": "act", "who": "hero", "act": "pickup", "thing": "cargo", "carry": True,
         "text": "沈砾抱起滤芯箱。"},
        {"do": "leave", "who": "hero", "text": ["他快步上车。", "越野车驶离哨站。"]},
    ])
    stage_path, _ = screenplay.direct(play, tmp_path / "claims", voice="none")
    stage = json.loads(stage_path.read_text(encoding="utf-8"))

    # Every shot has scene_index and beat_index.
    for shot in stage["shots"]:
        assert isinstance(shot.get("scene_index"), int)
        assert isinstance(shot.get("beat_index"), int)

    captions = stage["captions"]
    assert len(captions) == 4
    required_keys = {"scene_index", "beat_index", "shot_id", "speaker", "visible", "held", "event"}
    for cue in captions:
        assert required_keys.issubset(cue["claims"].keys())

    # Dialogue caption: speaker role id = "keeper", both actors visible.
    c_say = captions[0]["claims"]
    assert c_say["scene_index"] == 0 and c_say["beat_index"] == 3
    assert c_say["speaker"] == "keeper"
    assert "hero" in c_say["visible"] and "keeper" in c_say["visible"]

    # Carry pickup caption: narration (speaker=None), event=prop_take, hero holds cargo.
    c_take = captions[1]["claims"]
    assert c_take["scene_index"] == 0 and c_take["beat_index"] == 4
    assert c_take["speaker"] is None
    assert c_take["event"] == "prop_take"
    assert c_take["held"].get("hero") == "cargo"
    assert "cargo" in c_take["visible"]

    # Leave walk caption: door_open event.
    c_walk = captions[2]["claims"]
    assert c_walk["scene_index"] == 0 and c_walk["beat_index"] == 5
    assert c_walk["event"] == "door_open"

    # Leave away caption: enter_seq event, car visible.
    c_away = captions[3]["claims"]
    assert c_away["scene_index"] == 0 and c_away["beat_index"] == 5
    assert c_away["event"] == "enter_seq"
    assert "car" in c_away["visible"]
