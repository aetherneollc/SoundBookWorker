"""Automatic contact material inference and three independent screenplay builds."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from scene_interactions import compile_interactions, prepare_scenes
from screenplay import direct


def test_scan_storefront_detects_contact_without_authored_panes():
    seq = {"place": "urban_konbini_night", "atmosphere": "rain_neon"}
    source = {"sequences": [seq, {"place": "corridor_office"}, {"place": "konbini_night"}]}
    play = prepare_scenes(source)
    assert seq == {"place": "urban_konbini_night", "atmosphere": "rain_neon"}
    shop, hall, small = play["sequences"]
    assert any(x <= 244 < x+w and y <= 242 < y+h for x,y,w,h in shop["glass_panels"])
    assert "wet_ground_y" in shop and "wet_ground_y" not in hall
    assert "glass_panels" not in hall
    assert any(o["kind"] == "door" and o["rect"] == [134,98,52,76] for o in hall["scene_obstacles"])
    assert any(x <= 104 < x+w for x,_,w,_ in small["glass_panels"])
    assert prepare_scenes(play) == play


def test_overrides_and_no_inference_for_wrong_space():
    manual = {"place": "urban_konbini_night", "atmosphere": "rain_neon", "glass_panels": [],
              "wet_ground_y": 0, "scene_obstacles": []}
    opt_out = {"place": "ming_city_wall_rain", "auto_environment": False}
    vista = {"place": "ming_city_wall_rain", "type": "vista"}
    play = prepare_scenes({"sequences": [manual, opt_out, vista, {"place": "ming_city_wall_rain"}]})
    assert play["sequences"][:3] == [manual, opt_out, vista]
    stage = {"shots": [{"scene_index": 3, "scene_id": "other"}]}
    compile_interactions(stage, play)
    assert "wet_ground_y" not in stage["shots"][0]


def test_closed_door_protects_glass_and_wet_contacts_respect_shelter():
    play = {"sequences": [{"place": "test", "glass_panels": [[0,0,64,80]], "wet_ground_y": 80,
                           "shelter_rects": [[0,80,20,15]], "beats": [{"result": "dodge"}],
                           "scene_obstacles": [{"kind": "door", "state": "door", "rect": [0,0,64,80]}]}]}
    events = [{"kind": "slash_arc", "rect": [10,20,20,60], "frame": 1},
              {"op": "scene_state", "target": "door", "state": "open", "frame": 5},
              {"kind": "slash_arc", "rect": [10,20,20,60], "frame": 8},
              {"kind": "dust_puff", "rect": [8,82,4,8], "frame": 14},
              {"kind": "dust_puff", "rect": [38,82,4,8], "frame": 16}]
    shot = {"scene_index": 0, "scene_id": "test", "beat_index": 0,
            "start_frame": 0, "end_frame": 24, "events": deepcopy(events)}
    stage = {"shots": [shot]}
    compile_interactions(stage, play)
    assert [(c["kind"], c["frame"]) for c in shot["interactions"]] == [
        ("grit", 3), ("glass_break", 10), ("splash", 16)]
    assert shot["events"] == events[:-1]
    first = deepcopy(stage)
    compile_interactions(stage, play)
    assert first == stage
    play["sequences"][0]["wet_ground_y"] = 0
    compile_interactions(stage, play)
    assert shot["events"] == events


@pytest.mark.parametrize("name,kinds", [
    ("urban_pilot_ep1", {"splash", "glass_break", "flare"}),
    ("ming_ch1", {"splash"}),
    ("apocalypse_ch1", {"grit"}),
])
def test_scene_environment_in_compiled_screenplays(tmp_path, name, kinds):
    script = Path(__file__).parent / "screenplays" / f"{name}.json"
    play = prepare_scenes(json.loads(script.read_text(encoding="utf8")))
    play["music"] = "none"
    path, _ = direct(play, tmp_path, voice="none")
    stage = json.loads(path.read_text(encoding="utf8"))
    cues = [c for s in stage["shots"] for c in s.get("interactions", [])]
    assert {c["kind"] for c in cues} == kinds
    tracks = [t for t in stage["audio_tracks"] if t.get("role") == "environment_foley"]
    assert [t["start_ms"] for t in tracks] == [round(c["frame"] * 1000 / stage["fps"]) for c in cues]
    assert all((tmp_path / t["file"]).is_file() for t in tracks)
