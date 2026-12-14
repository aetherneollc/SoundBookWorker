import json
from pathlib import Path

from screenplay import Director


def test_selective_narration_preserves_dialogue_and_overrides():
    play = json.loads((Path(__file__).parent / "screenplays/urban_pilot_ep1.json").read_text(encoding="utf8"))
    beats = [beat for seq in play["sequences"] for beat in seq["beats"]]
    lines = Director(play).collect_lines()
    assert [l["text"] for l in lines if l["kind"] == "dialogue"] == [b["line"] for b in beats if b.get("line")]
    narrated = [l["text"] for l in lines if l["kind"] == "narration"]
    assert beats[-1]["text"] in narrated
    assert all(b["text"] not in narrated for b in beats if b["do"] in ("duel", "strike"))
    play.pop("narration")
    assert any(l["beat_do"] == "duel" for l in Director(play).collect_lines())


def test_end_card_leaves_time_for_scene_signal(tmp_path):
    from screenplay import direct

    play = json.loads((Path(__file__).parent / "screenplays/urban_pilot_ep1.json").read_text(encoding="utf8"))
    play["music"] = "none"
    path, _ = direct(play, tmp_path, voice="none")
    stage = json.loads(path.read_text(encoding="utf8"))
    shot = next(s for s in stage["shots"] if s.get("chapter_end"))
    card = next(e for e in shot["events"] if e["op"] == "card")
    states = [e["state"] for e in shot["events"] if e["op"] == "scene_state" and e["frame"] < card["frame"]]
    assert states[:2] == ["normal", "alert"]
    assert shot["camera"]["landscape"]["y"] == 80
    assert shot["atmosphere"] == "cold_interior"
