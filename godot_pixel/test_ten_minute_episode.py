"""A ten-minute episode with a voice: the pieces that make it work.

The panel writes the story as a manifest of shots. This covers what turns that manifest
into a film somebody can watch and hear -- the score's cues, the voices' place on the
clock, and the rule that a line of dialogue fits inside the shot it belongs to.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import wave
from pathlib import Path

import pytest

GODOT_PIXEL = Path(__file__).resolve().parent
if str(GODOT_PIXEL) not in sys.path:
    sys.path.insert(0, str(GODOT_PIXEL))

MANIFEST = GODOT_PIXEL / "output" / "stage7" / "m3" / "episode_10min" / "cf_manifest.json"


def _module():
    spec = importlib.util.spec_from_file_location(
        "make_stage7_10min_voiced", GODOT_PIXEL / "make_stage7_10min_voiced.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def voiced():
    return _module()


@pytest.fixture(scope="module")
def manifest():
    if not MANIFEST.is_file():
        pytest.skip("the ten-minute manifest has not been exported")
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def test_the_manifest_is_a_ten_minute_episode(manifest):
    """A ten-minute episode is a hundred and twenty shots and six hundred seconds."""
    assert len(manifest["shots"]) == 120
    assert sum(int(shot["duration"]) for shot in manifest["shots"]) == 600


def test_every_shot_has_something_to_say(manifest):
    """A shot with no line would be ten minutes of silence with a subtitle that is not there."""
    for index, shot in enumerate(manifest["shots"]):
        text = str(shot.get("caption") or "").strip()
        assert text, f"shot {index} has no caption and so nothing to speak"


def test_the_score_follows_the_story(voiced):
    """The cue comes from what a shot is for, not from where it falls on the clock."""
    assert voiced.cue_for({"narrative_role": "vehicle_transition", "focus": "drive"}) == "chase"
    assert voiced.cue_for({"narrative_role": "action_exchange"}) == "battle"
    assert voiced.cue_for({"narrative_role": "aftermath_payoff"}) == "aftermath"
    assert voiced.cue_for({"narrative_role": "reveal_threat"}) == "tension"
    assert voiced.cue_for({"narrative_role": "reaction_closeup"}) == "tension"
    assert voiced.cue_for({"narrative_role": "route_progress"}) == "calm"


def test_a_line_fits_inside_its_shot(voiced, manifest):
    """A spoken line longer than its shot runs into the next one, and two voices talk over
    each other. The text is timed before it is spoken, so the check is on the estimate."""
    from voice_lines import estimate_seconds

    for index, shot in enumerate(manifest["shots"]):
        seconds = estimate_seconds(str(shot.get("caption") or ""), "zh")
        assert seconds <= float(shot["duration"]), (
            f"shot {index} is spoken for {seconds:.1f}s but lasts only {shot['duration']}s"
        )


def test_the_compiled_lines_cover_every_caption(voiced, manifest):
    """One line per caption, each on the frames of the shot it was written for."""
    stage_shots = [{"start_frame": index * 120, "end_frame": (index + 1) * 120}
                   for index in range(len(manifest["shots"]))]
    lines = voiced.compile_lines(manifest, {"shots": stage_shots})
    assert len(lines) == len(manifest["shots"])
    for index, line in enumerate(lines):
        assert line["text"] == str(manifest["shots"][index]["caption"]).strip()
        assert line["start_frame"] == stage_shots[index]["start_frame"]
        assert line["voice"], "a line with no voice would be read in the default voice"


def test_the_speakers_do_not_all_speak_in_one_voice(voiced, manifest):
    """The story has people in it, and they do not all sound the same."""
    stage_shots = [{"start_frame": index * 120, "end_frame": (index + 1) * 120}
                   for index in range(len(manifest["shots"]))]
    lines = voiced.compile_lines(manifest, {"shots": stage_shots})
    assert len({line["voice"] for line in lines}) > 1

