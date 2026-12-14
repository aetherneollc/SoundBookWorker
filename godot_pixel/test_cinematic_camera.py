import copy
import json
from pathlib import Path

import pytest

from cinematic_camera import direct_shot
from qc.stage_visibility import _pose, _window, check_stage_visibility


def _scene():
    actors = [
        {"id": name, "tracks": [{"from": [x, 298], "to": [x + 126, 298],
                                 "start_frame": 10, "end_frame": 70, "facing": 1}]}
        for name, x in (("first", 120), ("second", 200))
    ]
    shot = {"actors": actors, "start_frame": 10, "end_frame": 70,
            "scene_index": 0, "beat_index": 0,
            "camera": {"landscape": {"x": 60, "y": 140, "zoom": 1},
                       "portrait": {"x": 130, "y": 0, "zoom": 1}}}
    play = {"sequences": [{"beats": [{"do": "duel", "who": "first", "with": "second"}]}]}
    return shot, play


def test_tracking_keeps_both_performers_in_frame_and_is_idempotent():
    shot, play = _scene()
    before = copy.deepcopy(shot)
    direct_shot(shot, play, (480, 320))
    assert shot["camera"]["landscape"]["zoom"] == 2
    assert shot["camera"]["portrait"] == before["camera"]["portrait"]
    assert shot["actors"] == before["actors"]
    for frame in range(10, 70):
        poses = {a["id"]: _pose(a, frame, shot) for a in shot["actors"]}
        x, y, w, h = _window(shot, frame, (480, 320), poses)
        for ax, ay, *_ in poses.values():
            assert x + 20 <= ax <= x + w - 20
            assert y + 68 <= ay <= y + h - 6
    once = copy.deepcopy(shot)
    direct_shot(shot, play, (480, 320))
    assert shot == once


@pytest.mark.parametrize("reason", ["wide", "disabled", "crossing", "authored_pan", "title"])
def test_preserve_wide_or_authored_shots(reason):
    shot, play = _scene()
    if reason == "wide":
        play["sequences"][0]["beats"][0]["wide"] = True
    elif reason == "disabled":
        play["cinematic_camera"] = False
    elif reason == "crossing":
        shot["actors"][1]["tracks"][0]["to"] = [65, 298]
    elif reason == "authored_pan":
        shot["camera"]["landscape"]["pan_to"] = [90, 140]
    else:
        shot["events"] = [{"op": "card"}]
    before = copy.deepcopy(shot)
    direct_shot(shot, play, (480, 320))
    assert shot == before


def test_urban_cut_has_motivated_closeups_and_visible_subjects(tmp_path):
    import screenplay

    source = Path(__file__).parent / "screenplays" / "urban_pilot_ep1.json"
    play = json.loads(source.read_text(encoding="utf-8"))
    play["music"] = "none"
    stage_path, _ = screenplay.direct(play, tmp_path, voice="none")
    stage = json.loads(stage_path.read_text(encoding="utf-8"))
    shots = [s for s in stage["shots"] if s.get("coverage")]
    assert {"reveal", "exchange", "gesture", "reaction"} <= {s["coverage"]["purpose"] for s in shots}
    assert any("follow" in s["camera"]["landscape"] for s in shots)
    assert any("pan_to" in s["camera"]["landscape"] for s in shots)
    reveal = next(s for s in shots if s["coverage"]["purpose"] == "reveal")
    target = reveal["coverage"]["subjects"][0]
    tracks = next(a["tracks"] for a in reveal["actors"] if a["id"] == target)
    assert [t["dir"] for t in tracks] == ["side", "front"]
    assert tracks[0]["facing"] == -tracks[1]["facing"]
    insert = reveal["camera"]["landscape"]["face_insert"]
    assert reveal["start_frame"] + insert["offset"] == tracks[0]["end_frame"] == tracks[1]["start_frame"]
    assert tracks[1]["start_frame"] + insert["frames"] <= reveal["end_frame"]
    assert insert["center"][0] == tracks[1]["from"][0]
    ids = {s["id"] for s in shots}
    audit = check_stage_visibility(stage, tmp_path / stage["library"], output_mode="production")
    assert not [item for item in audit["blockers"] if item["shot_id"] in ids]
