import json
from pathlib import Path

from scene_interactions import compile_interactions
from screenplay import direct


def test_pane_has_one_contact_and_persists_until_scene_change():
    play = {"sequences": [{"glass_panels": [[20, 30, 24, 40]], "beats": [{"result": "dodge"}]}, {}]}
    stage = {"shots": [dict(scene_index=i//2, scene_id="hall", beat_index=0, start_frame=20*i,
                           end_frame=20*i+20, events=[dict(kind="slash_arc", frame=20*i, rect=[22,32,20,60])])
                       for i in range(3)]}
    for _ in range(2):
        compile_interactions(stage, play)
        first, second, third = stage["shots"]
        assert first["interactions"][0]["frame"] == 2
        assert second["broken_glass"] == first["interactions"]
        assert "interactions" not in second
        assert "broken_glass" not in third
    play["sequences"][0]["glass_panels"][0][0] = 140
    compile_interactions(stage, play)
    assert not any("interactions" in shot for shot in stage["shots"])


def test_urban_contact_audio_is_timed_to_the_render(tmp_path):
    play = json.loads((Path(__file__).parent/"screenplays/urban_pilot_ep1.json").read_text(encoding="utf8"))
    play["music"] = "none"
    path, _ = direct(play, tmp_path, voice="none")
    stage = json.loads(path.read_text(encoding="utf8"))
    cues = [c for shot in stage["shots"] for c in shot.get("interactions", [])]
    assert {c["kind"] for c in cues} == {"glass_break", "splash", "flare"}
    assert any(c.get("heavy") for c in cues)
    tracks = [a for a in stage["audio_tracks"] if a.get("role") == "environment_foley"]
    assert [a["start_ms"] for a in tracks] == [round(c["frame"]*1000/stage["fps"]) for c in cues]
    assert all((tmp_path/a["file"]).is_file() for a in tracks)


def test_face_insert_matches_renderer_window():
    from qc.stage_visibility import _window

    camera = {"x": 80, "y": 140, "zoom": 2, "face_insert": {"offset": 10, "frames": 22, "center": [355, 237]}}
    shot = {"start_frame": 120, "camera": {"landscape": camera}}
    assert _window(shot, 129, (480, 320), {}) == (80, 140, 160, 90)
    assert _window(shot, 130, (480, 320), {}) == (315, 215, 80, 45)
    assert _window(shot, 152, (480, 320), {}) == (80, 140, 160, 90)
