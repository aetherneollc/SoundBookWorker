"""Gate 2: a held prop is shown only on a pose that can hold it."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent / "renderer"))

import pixel_cast  # noqa: E402
import render_pixel_story  # noqa: E402
import screenplay  # noqa: E402

URBAN = ROOT / "screenplays" / "urban_pilot_ep1_en.json"
LIN_POSES = ("idle", "look_around", "walk", "talk", "pickup_low", "use", "hit", "stagger", "die")


def _anchors(*actions: str) -> dict:
    return {action: {"side": [[30, 48], [31, 47]], "front": [[28, 46]]} for action in actions}


def _patch_character(monkeypatch, char_id: str, **fields) -> None:
    original = screenplay._read

    def wrapped(path: Path):
        doc = original(path)
        if isinstance(doc, dict) and path.name == "character.json" and doc.get("char_id") == char_id:
            merged = dict(doc)
            merged.update(fields)
            return merged
        return doc

    monkeypatch.setattr(screenplay, "_read", wrapped)


def _urban(beats: list[dict], cast: dict | None = None) -> dict:
    people = cast or {
        "lin": {"char": "lin_mo", "name": "林默"},
        "yao": {"char": "faceless_clerk", "name": "无脸店员", "weapons": ["yao_claw"]},
    }
    return {
        "screenplay_version": 1,
        "title": "手里的东西",
        "theme": "urban",
        "language": "zh",
        "music": "none",
        "cast": people,
        "sequences": [{"type": "scene", "place": "urban_konbini_night", "beats": beats}],
    }


def _stage(play: dict, tmp_path: Path) -> dict:
    path, _ = screenplay.direct(play, tmp_path, voice="none")
    return json.loads(path.read_text(encoding="utf-8"))


def _story(stage: dict) -> list[dict]:
    return [shot for shot in stage["shots"] if not shot.get("is_credits")]


def _actions(stage: dict, role_id: str) -> set[str]:
    found = set()
    for shot in _story(stage):
        for actor in shot.get("actors") or []:
            if actor.get("id") != role_id:
                continue
            found.update(str(track.get("action") or "") for track in actor.get("tracks") or [])
    found.discard("")
    return found


def _asset(stage: dict, prop: dict) -> str:
    if prop.get("prop_id"):
        return str(prop["prop_id"])
    meta = (stage.get("props") or {}).get(str(prop.get("id") or "")) or {}
    return str(meta.get("prop_id") or "")


def _props(stage: dict, prop_id: str) -> list[dict]:
    return [prop for shot in _story(stage) for prop in shot.get("props") or [] if _asset(stage, prop) == prop_id]


def test_measured_grip_chest_keeps_the_phone_visible(tmp_path, monkeypatch):
    _patch_character(
        monkeypatch, "lin_mo",
        variants=["grip_chest"],
        variant_actions={"grip_chest": list(LIN_POSES)},
        grip_anchors={"grip_chest": _anchors(*LIN_POSES)},
    )
    stage = _stage(_urban([
        {"do": "present", "who": "lin", "at": 0.42, "facing": "right"},
        {"do": "place", "thing": "phone", "asset": "phone_handset", "holder": "lin"},
        {"do": "use", "who": "lin", "thing": "phone", "state": "lit", "text": "屏幕亮了。"},
        {"do": "say", "who": "lin", "line": "还在手里。"},
    ], cast={"lin": {"char": "lin_mo", "name": "林默"}}), tmp_path)
    phones = _props(stage, "phone_handset")
    assert phones
    assert all(prop.get("holder") == "lin" and prop.get("pocket") is not True and "at" not in prop for prop in phones)
    assert stage["staging_warnings"] == []
    assert {"use", "talk", "idle"} <= _actions(stage, "lin")


def test_legacy_actor_without_grip_chest_pockets_the_phone(tmp_path):
    # elias_dao is a real schema_version 1 sheet: peachwood poses, no grip_chest.
    stage = _stage(_urban([
        {"do": "present", "who": "dao", "at": 0.42, "facing": "right"},
        {"do": "place", "thing": "phone", "asset": "phone_handset", "holder": "dao"},
        {"do": "use", "who": "dao", "thing": "phone", "state": "lit", "text": "屏幕亮了。"},
        {"do": "say", "who": "dao", "line": "还在手里。"},
    ], cast={"dao": {"char": "elias_dao", "name": "伊莱亚斯·陶"}}), tmp_path)
    phones = _props(stage, "phone_handset")
    assert phones
    assert all(prop.get("pocket") is True and prop.get("holder") == "dao" for prop in phones)
    warnings = [item for item in stage["staging_warnings"] if item.get("code") == "prop_auto_pocketed"]
    assert warnings
    warning = warnings[0]
    assert warning["prop"] == "phone_handset"
    assert warning["grip_class"] == "chest"
    assert warning["role"] == "dao"
    assert warning["char_id"] == "elias_dao"
    assert warning["shot"]
    assert warning["action"]
    assert "grip_chest" in warning["detail"]


def test_v2_lin_mo_keeps_the_phone_in_hand(tmp_path):
    stage = _stage(_urban([
        {"do": "present", "who": "lin", "at": 0.42, "facing": "right"},
        {"do": "place", "thing": "phone", "asset": "phone_handset", "holder": "lin"},
        {"do": "use", "who": "lin", "thing": "phone", "state": "lit", "text": "屏幕亮了。"},
        {"do": "say", "who": "lin", "line": "还在手里。"},
    ], cast={"lin": {"char": "lin_mo", "name": "林默"}}), tmp_path)
    phones = _props(stage, "phone_handset")
    assert phones
    assert all(prop.get("holder") == "lin" and prop.get("pocket") is not True for prop in phones)
    assert stage["staging_warnings"] == []


def test_grip_forward_remaps_look_around_to_idle(tmp_path, monkeypatch):
    _patch_character(
        monkeypatch, "lin_mo",
        variants=["grip_forward"],
        variant_actions={"grip_forward": ["idle", "use"]},
        grip_anchors={"grip_forward": _anchors("idle", "use")},
    )
    stage = _stage(_urban([
        {"do": "present", "who": "lin", "at": 0.42, "facing": "right"},
        {"do": "place", "thing": "lamp", "asset": "flashlight", "holder": "lin", "state": "off"},
        {"do": "look", "who": "lin", "text": "光扫过玻璃。"},
    ], cast={"lin": {"char": "lin_mo", "name": "林默"}}), tmp_path)
    lamps = _props(stage, "flashlight")
    assert lamps
    assert all(prop.get("pocket") is not True and prop.get("holder") == "lin" for prop in lamps)
    assert "look_around" not in _actions(stage, "lin")
    assert "idle" in _actions(stage, "lin")
    assert stage["staging_warnings"] == []


def test_walk_stays_walk_when_the_grip_pose_has_no_walk(tmp_path, monkeypatch):
    _patch_character(
        monkeypatch, "lin_mo",
        variants=["grip_forward"],
        variant_actions={"grip_forward": ["idle", "use"]},
        grip_anchors={"grip_forward": _anchors("idle", "use")},
    )
    stage = _stage(_urban([
        {"do": "present", "who": "lin", "at": 0.72, "facing": "right"},
        {"do": "place", "thing": "lamp", "asset": "flashlight", "holder": "lin", "state": "off"},
        {"do": "walk", "who": "lin", "to": 0.28, "text": "他拿着灯走过去。"},
    ], cast={"lin": {"char": "lin_mo", "name": "林默"}}), tmp_path)
    assert "walk" in _actions(stage, "lin")
    assert all(prop.get("pocket") is not True for prop in _props(stage, "flashlight"))


def test_natural_weapon_stays_in_the_hand(tmp_path, monkeypatch):
    _patch_character(monkeypatch, "faceless_clerk", natural_weapons=["yao_claw"])
    original = screenplay.grip_class_of
    monkeypatch.setattr(screenplay, "weapon_is_natural", lambda prop_id: False)

    def gripped(prop_id: str):
        if prop_id == "yao_claw":
            return "chest"
        return original(prop_id)

    monkeypatch.setattr(screenplay, "grip_class_of", gripped)
    stage = _stage(_urban([
        {"do": "present", "who": "yao", "at": 0.72, "facing": "left", "armed": "yao_claw"},
        {"do": "walk", "who": "yao", "to": 0.28, "text": "它走过来。"},
    ]), tmp_path)
    claws = _props(stage, "yao_claw")
    assert claws
    assert "walk" in _actions(stage, "yao")
    assert all(prop.get("pocket") is not True and prop.get("holder") == "yao" for prop in claws)
    assert not any(
        item.get("code") == "prop_auto_pocketed" and item.get("prop") == "yao_claw"
        for item in stage["staging_warnings"]
    )


def test_grip_needs_from_the_urban_pilot():
    play = json.loads(URBAN.read_text(encoding="utf-8"))
    lin = screenplay.grip_needs(play, "linmo")
    assert lin["grip_chest"] == {"idle", "look_around", "use", "walk"}
    assert lin["grip_forward"] == {"dodge_back", "idle", "look_around", "talk", "use", "walk"}
    dao = screenplay.grip_needs(play, "daoist")
    assert "grip_forward" not in dao
    assert {"idle", "use", "talk", "walk"} <= dao["grip_chest"]
    assert screenplay.natural_weapon_needs(play, "clerk_yao") == {"yao_claw"}
    assert screenplay.natural_weapon_needs(play, "linmo") == set()
    assert isinstance(screenplay.needs(play, "linmo"), set)


def test_casting_records_grip_variants_and_natural_claws():
    play = json.loads(URBAN.read_text(encoding="utf-8"))
    lin = pixel_cast.casting_for("linmo", play["cast"]["linmo"], play)
    assert lin["grip_variants"]["grip_chest"] == ["idle", "look_around", "use", "walk"]
    assert lin["grip_variants"]["grip_forward"] == ["dodge_back", "idle", "look_around", "talk", "use", "walk"]
    assert "natural_weapons" not in lin
    assert "sprite_provider" not in lin
    assert isinstance(lin["needs"], list)
    clerk = pixel_cast.casting_for("clerk_yao", play["cast"]["clerk_yao"], play)
    assert clerk["natural_weapons"] == ["yao_claw"]
    claw = next(item for item in clerk["loadouts"] if item["prop"] == "yao_claw")
    assert claw["natural"] is True
    assert claw["arm"] == "claw"
    assert "grip_variants" not in clerk


def test_missing_held_prop_log_skips_the_render_gate(tmp_path):
    render_pixel_story._enforce_held_prop_qc(tmp_path / "episode.mp4")


def test_absent_checker_does_not_block_delivery(tmp_path, monkeypatch):
    (tmp_path / "held_props.jsonl").write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(render_pixel_story, "_load_qc_held_props", lambda: None)
    render_pixel_story._enforce_held_prop_qc(tmp_path / "episode.mp4")


def test_floating_prop_frames_fail_the_render_gate(tmp_path, monkeypatch):
    (tmp_path / "held_props.jsonl").write_text('{"frame": 12}\n', encoding="utf-8")

    class Checker:
        @staticmethod
        def check_held_props(path):
            assert Path(path).name == "held_props.jsonl"
            return {
                "ok": False,
                "errors": ["frame 12 phone_handset is floating"],
                "frames": [{"frame": 12, "prop": "phone_handset", "shot": "shot_02"}],
            }

    monkeypatch.setattr(render_pixel_story, "_load_qc_held_props", lambda: Checker)
    with pytest.raises(RuntimeError, match="phone_handset") as caught:
        render_pixel_story._enforce_held_prop_qc(tmp_path / "episode.mp4")
    message = str(caught.value)
    assert "12" in message
    assert "shot_02" in message
