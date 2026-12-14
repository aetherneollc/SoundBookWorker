"""Silent action must read through poses, contact timing and recovery alone."""
import json
from pathlib import Path

import screenplay
from spatial_solver import collect_spacing_issues


def test_silent_duel_has_reversal_and_visible_landing(tmp_path):
    source = Path(__file__).parent / "screenplays/urban_pilot_ep1.json"
    play = json.loads(source.read_text(encoding="utf-8"))
    for seq in play["sequences"]:
        for beat in seq.get("beats", []):
            if beat["do"] in ("strike", "duel"):
                beat.pop("text", None)
    path, _ = screenplay.direct(play, tmp_path, voice="none")
    shots = json.loads(path.read_text(encoding="utf-8"))["shots"]
    fights = [s for s in shots if any(e.get("kind") == "slash_arc" for e in s.get("events", []))]
    assert fights
    for shot in fights:
        assert not collect_spacing_issues(shot, melee_lo=24, melee_hi=42)
    assert any(t.get("hop", 0) > 0 and t["action"] == "slash"
               for s in fights for a in s["actors"] for t in a["tracks"])
    final = fights[-1]
    contacts = sorted(e["frame"] for e in final["events"] if e.get("kind") == "hit_stop")
    assert len(contacts) >= 3
    assert contacts[-2] - contacts[-3] <= 14
    assert contacts[-1] - contacts[-2] >= 18
    assert final["end_frame"] - contacts[-1] >= 24
    assert any(a["tracks"][-1]["action"] == "die" for a in final["actors"])
