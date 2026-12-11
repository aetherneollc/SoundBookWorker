"""Production checks for the Southern Ming chapter's route, cast and visible ferry departure."""
from __future__ import annotations

import json
from pathlib import Path

import screenplay

ROOT = Path(__file__).resolve().parent
PLAY_PATH = ROOT / "screenplays" / "ming_ch1.json"
DOCK = "ming_river_dock_departure"


def test_ming_chapter_intercuts_four_roles_closes_the_gate_then_sails(tmp_path):
    play = json.loads(PLAY_PATH.read_text(encoding="utf-8"))
    char_ids = {entry["char"] for entry in play["cast"].values()}
    assert len(play["cast"]) == 4
    assert len(char_ids) == 4
    assert [s.get("place") for s in play["sequences"]] == [
        "ming_city_wall_rain", DOCK, "ming_city_wall_rain", DOCK
    ]

    stage_path, summary = screenplay.direct(play, tmp_path / "ming", voice="none")
    stage = json.loads(stage_path.read_text(encoding="utf-8"))
    assert 60 <= summary["seconds"] <= 90
    assert set(stage["cast"]) == {"guard", "bannerman", "courier", "ferryman"}
    assert stage["asset_profile"] == "ming_adult_cast"
    assert stage["cast"]["courier"]["char_id"] == "ming_courier_r2"
    assert stage["cast"]["ferryman"]["char_id"] == "ming_ferryman_r2"
    assert not play["cast"]["courier"].get("weapon")
    assert not play["cast"]["ferryman"].get("weapon")
    packed = stage_path.parent / stage["library"] / "characters"
    assert not (packed / "ming_raider").exists() and not (packed / "ming_soldier").exists()

    gate_states = [prop["state"] for shot in stage["shots"] for prop in shot["props"]
                   if prop["id"] == "bar"]
    assert "fallen" in gate_states
    assert "default" in gate_states

    ferry_shots = [shot for shot in stage["shots"] if shot["scene_id"] == DOCK
                   and any(prop["id"] == "ferry" for prop in shot["props"])]
    assert ferry_shots
    departures = [event for shot in ferry_shots for event in shot.get("events", [])
                  if event.get("op") == "prop_move" and event.get("prop") == "ferry"]
    assert len(departures) == 1
    assert departures[0]["to"] == [20, 222]
    assert departures[0]["frames"] >= 100
    final_shot = ferry_shots[-1]
    camera = final_shot["camera"]["landscape"]
    assert camera["x"] == 0 and camera["y"] <= 222 - 158
    assert any(event.get("prop") == "ferry" and event.get("state") == "departing"
               for event in final_shot["events"])
    end_card = next(event for event in final_shot["events"] if event.get("op") == "card")
    assert end_card["frame"] >= departures[0]["frame"] + departures[0]["frames"]

    captions = [cue["text"] for cue in stage["captions"]]
    assert any("仍系在桩边" in text for text in captions)
    assert any("闩落进门座" in text for text in captions)
    assert any("离岸" in text and "渐渐缩小" in text for text in captions)

