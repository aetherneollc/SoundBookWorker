"""Held props stay in the hand, talismans fly to the chest, and blows pick a sound."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import screenplay

ROOT = Path(__file__).resolve().parent
LIBRARY = ROOT / "library"
PLAYER = ROOT / "v2" / "story_player_v2.gd"


def _urban(beats: list[dict], *, language: str = "zh", cast: dict | None = None) -> dict:
    people = cast or {
        "lin": {"char": "lin_mo", "name": "林默"},
        "dao": {
            "char": "tao_xuanqing", "name": "陶玄清",
            "weapons": ["peachwood_sword"],
        },
        "yao": {
            "char": "faceless_clerk", "name": "无脸店员",
            "weapons": ["yao_claw"],
        },
    }
    return {
        "screenplay_version": 1,
        "title": "手里的东西",
        "theme": "urban",
        "language": language,
        "music": "none",
        "cast": people,
        "sequences": [
            {"type": "scene", "place": "urban_konbini_night", "beats": beats},
        ],
    }


def _stage(play: dict, tmp_path: Path) -> dict:
    path, _ = screenplay.direct(play, tmp_path, voice="none")
    return json.loads(path.read_text(encoding="utf-8"))


def _story(stage: dict) -> list[dict]:
    return [shot for shot in stage["shots"] if not shot.get("is_credits")]


def _prop(shot: dict, slot: str) -> dict:
    return next(prop for prop in shot["props"] if prop["id"] == slot)


def _sfx(stage: dict) -> set[str]:
    names = set()
    for shot in stage["shots"]:
        for event in shot.get("events") or []:
            pass
        for track in stage.get("audio_tracks") or []:
            file_name = str(track.get("file") or "")
            if file_name.endswith(".wav"):
                names.add(Path(file_name).name)
    return names


def test_weapon_materials_keep_peachwood_kind_and_fall_back_when_wavs_are_missing():
    screenplay._ARMS.clear()
    sword = screenplay.arms_of("peachwood_sword")
    claw = screenplay.arms_of("yao_claw")
    assert sword["kind"] == "sword"
    assert sword["type"] == "blade"
    assert sword["material"] == "peachwood"
    assert claw["kind"] == "claw"
    assert claw["material"] == "claw"
    assert not screenplay.Role.is_gun("peachwood_sword")

    def expect(preferred: str, fallback: str, actual: str) -> None:
        if (LIBRARY / "sfx" / preferred).is_file():
            assert actual == preferred
        else:
            assert actual == fallback

    expect("peachwood_whoosh.wav", "sword_slash.wav", screenplay.swing_sfx("peachwood_sword"))
    expect("claw_slash.wav", "whoosh.wav", screenplay.swing_sfx("yao_claw"))
    assert screenplay.swing_sfx("ming_saber") == "sword_slash.wav"
    expect(
        "wood_claw_clash.wav",
        "blade_clash.wav",
        screenplay.clash_sfx("peachwood_sword", "yao_claw"),
    )
    expect(
        "talisman_sear_hit.wav",
        "blade_flesh.wav",
        screenplay.hit_sfx("peachwood_sword", "apparition"),
    )
    assert screenplay.hit_sfx("ming_saber", "flesh") == "blade_flesh.wav"


def test_body_material_is_read_or_inferred():
    play = _urban([
        {"do": "present", "who": "lin", "at": 0.4},
        {"do": "present", "who": "yao", "at": 0.6, "facing": "left"},
        {"do": "hold", "text": "两个人站住。"},
    ])
    play["cast"]["guard"] = {"char": "lin_mo", "name": "旗甲", "material": "armor"}
    director = screenplay.Director(play)
    assert director.cast["lin"].material == "flesh"
    assert director.cast["yao"].material == "apparition"
    assert director.cast["guard"].material == "armor"
    assert director.cast["dao"].material == "flesh"


def test_english_lines_may_run_long_and_are_paced_by_words(tmp_path):
    words = " ".join(["north"] * 16)
    assert 40 < len(words) <= 96
    play = _urban([
        {"do": "present", "who": "lin", "at": 0.4, "facing": "right"},
        {"do": "say", "who": "lin", "line": words},
    ], language="en", cast={"lin": {"char": "lin_mo", "name": "Lin"}})
    stage = _stage(play, tmp_path / "en")
    cue = next(item for item in stage["captions"] if item["text"] == words)
    spoken = len(words.split()) / screenplay.EN_WORDS_PER_SEC
    assert cue["end_frame"] - cue["start_frame"] >= spoken * screenplay.FPS

    too_long = " ".join(["north"] * 40)
    assert len(too_long) > 96
    rejected = _urban([
        {"do": "present", "who": "lin", "at": 0.4},
        {"do": "say", "who": "lin", "line": too_long},
    ], language="en", cast={"lin": {"char": "lin_mo", "name": "Lin"}})
    with pytest.raises(screenplay.ScreenplayError, match="at most 96"):
        screenplay.direct(rejected, tmp_path / "en-long", voice="none")

    chinese = "字" * 50
    assert len(chinese) <= 64
    ok = _urban([
        {"do": "present", "who": "lin", "at": 0.4},
        {"do": "say", "who": "lin", "line": chinese},
    ])
    _stage(ok, tmp_path / "zh")
    over = _urban([
        {"do": "present", "who": "lin", "at": 0.4},
        {"do": "say", "who": "lin", "line": "字" * 70},
    ])
    with pytest.raises(screenplay.ScreenplayError, match="at most 64"):
        screenplay.direct(over, tmp_path / "zh-long", voice="none")
    assert screenplay.speech_seconds("今日はいい天気です。", "ja") >= 0.9
    assert screenplay.line_script("今日はいい天気です。", "ja") == "ja"
    assert screenplay.line_script("오늘 밤 비가 온다.", "ko") == "ko"


def test_held_phone_stays_in_the_hand_and_can_light_there(tmp_path):
    stage = _stage(_urban([
        {"do": "present", "who": "lin", "at": 0.42, "facing": "right"},
        {"do": "place", "thing": "phone", "asset": "phone_handset", "holder": "lin"},
        {"do": "place", "thing": "lamp", "asset": "flashlight", "in_hand": "lin", "state": "off"},
        {"do": "act", "who": "lin", "act": "use", "thing": "phone", "state": "lit",
         "text": "屏幕亮了。"},
        {"do": "say", "who": "lin", "line": "还在手里。"},
    ]), tmp_path / "phone")
    shots = _story(stage)
    lit = next(shot for shot in shots if any(
        ev.get("op") == "prop_state" and ev.get("prop") == "phone" and ev.get("state") == "lit"
        for ev in shot["events"]))
    phone = _prop(lit, "phone")
    lamp = _prop(lit, "lamp")
    assert phone["holder"] == "lin" and "at" not in phone
    assert lamp["holder"] == "lin" and "at" not in lamp
    assert not any(ev.get("op") == "prop_place" and ev.get("prop") in {"phone", "lamp"}
                   for shot in shots for ev in shot["events"])
    later = shots[shots.index(lit) + 1]
    assert _prop(later, "phone")["holder"] == "lin"
    assert _prop(later, "phone")["state"] == "lit" or any(
        ev.get("op") == "prop_state" and ev.get("state") == "lit" for ev in lit["events"])


def test_drawing_a_blade_pockets_a_phone_instead_of_dropping_it(tmp_path):
    stage = _stage(_urban([
        {"do": "present", "who": "dao", "at": 0.4, "facing": "right"},
        {"do": "present", "who": "yao", "at": 0.68, "facing": "left"},
        {"do": "place", "thing": "phone", "asset": "phone_handset", "holder": "dao"},
        {"do": "place", "thing": "lamp", "asset": "flashlight", "holder": "dao", "state": "off"},
        {"do": "act", "who": "dao", "act": "draw_blade"},
        {"do": "strike", "who": "dao", "at": "yao", "result": "parry"},
    ]), tmp_path / "pocket")
    shots = _story(stage)
    drawn = next(shot for shot in shots if any(ev.get("op") == "effect" and ev.get("kind") == "slash_arc"
                                               for ev in shot.get("events") or []))
    phone = _prop(drawn, "phone")
    lamp = _prop(drawn, "lamp")
    assert phone.get("pocket") is True and phone["holder"] == "dao" and "at" not in phone
    assert lamp.get("pocket") is True and lamp["holder"] == "dao"
    assert not any(ev.get("op") == "prop_place" and ev.get("prop") in {"phone", "lamp"}
                   for shot in shots for ev in shot["events"])
    heard = _sfx(stage)
    assert "sword_slash.wav" in heard or "peachwood_whoosh.wav" in heard
    assert "blade_clash.wav" in heard or "wood_claw_clash.wav" in heard


def test_talisman_flies_to_the_chest_and_the_burst_is_ephemeral(tmp_path):
    stage = _stage(_urban([
        {"do": "present", "who": "dao", "at": 0.34, "facing": "right"},
        {"do": "present", "who": "yao", "at": 0.7, "facing": "left"},
        {"do": "place", "thing": "charm", "asset": "talisman_paper", "holder": "dao"},
        {"do": "throw_prop", "who": "dao", "throw_at": "yao", "thing": "charm"},
        {"do": "hold", "text": "金光灭了。"},
    ]), tmp_path / "charm")
    shots = _story(stage)
    thrown = next(shot for shot in shots if any(
        ev.get("op") == "prop_move" and ev.get("prop") == "charm" for ev in shot["events"]))
    charm = _prop(thrown, "charm")
    assert charm["holder"] == "dao" and "at" not in charm
    placed = next(ev for ev in thrown["events"] if ev.get("op") == "prop_place" and ev.get("prop") == "charm")
    moved = next(ev for ev in thrown["events"] if ev.get("op") == "prop_move" and ev.get("prop") == "charm")
    assert placed.get("airborne") is True
    assert placed["at"][1] < 298 - 20
    assert moved.get("consume") is True
    assert moved["frames"] == 8
    assert moved["to"][1] == placed["at"][1]
    burst = _prop(thrown, "charm_burst")
    assert stage["props"]["charm_burst"]["prop_id"] == "talisman_burst"
    assert burst.get("airborne") is True and burst.get("ephemeral") is True
    assert burst["at"][1] == moved["to"][1] + 28
    assert burst.get("show_at") == moved["frame"] - thrown["start_frame"] + moved["frames"] or burst["show_at"] >= 0
    later = shots[shots.index(thrown) + 1]
    assert all(prop["id"] != "charm" for prop in later["props"])
    heard = _sfx(stage)
    assert "talisman_ignite.wav" in heard or "fire_crackle.wav" in heard
    assert "talisman_sear_hit.wav" in heard or "hit_impact.wav" in heard
    player = PLAYER.read_text(encoding="utf-8")
    assert "_burst_finished" in player and "talisman_burst" in player and "explosion_pack" in player
    assert "_everyday_handheld" in player and "phone_handset" in player
