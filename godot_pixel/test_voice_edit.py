import pytest
from voice_edit import cut_to_voice, install_opening


def test_pause_cut_keeps_action_and_events():
    track = dict(action="idle",start_frame=0,end_frame=120)
    event = dict(frame=126)
    s = dict(fps=24, shots=[
        dict(start_frame=0,end_frame=120,actors=[dict(tracks=[track])]),
        dict(start_frame=120,end_frame=240,actors=[],events=[event])],
        captions=[dict(start_frame=0),dict(start_frame=120)])
    lines = [dict(seconds=2),dict(seconds=3)]
    assert cut_to_voice(s,lines)==176
    assert track["end_frame"]==56 and event["frame"]==62
    assert lines[1]["start_frame"]==s["captions"][1]["start_frame"]==56


def test_missing_vehicle_is_not_silent():
    with pytest.raises(ValueError,match="cockpit"):
        install_opening(dict(opening="bridge_escape",shots=[]))
    assert not install_opening(dict(shots=[],captions=[{"text":"other"}]))


def test_dont_clip_voice():
    s = dict(fps=24, shots=[dict(id="a",start_frame=0,end_frame=96,actors=[])],
             captions=[dict(start_frame=0)])
    with pytest.raises(ValueError,match="exceeds"):
        cut_to_voice(s,[dict(seconds=4.1)])
