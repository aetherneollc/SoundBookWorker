"""The director (screenplay.py): what it must hold to for any story, checked on the two films."""

from __future__ import annotations

import copy
import json
import wave
from pathlib import Path

import pytest

import screenplay

ROOT = Path(__file__).resolve().parent
PLAYS = ROOT / "screenplays"
FPS = 24


def _play(name: str) -> dict:
    return json.loads((PLAYS / f"{name}.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def apocalypse(tmp_path_factory) -> dict:
    path, _ = screenplay.direct(_play("apocalypse_ch1"), tmp_path_factory.mktemp("apoc"), voice="none")
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def ming(tmp_path_factory) -> dict:
    path, _ = screenplay.direct(_play("ming_ch1"), tmp_path_factory.mktemp("ming"), voice="none")
    return json.loads(path.read_text(encoding="utf-8"))


def _character(char_id: str) -> dict:
    return json.loads((ROOT / "library" / "characters" / char_id / "character.json").read_text(encoding="utf-8"))


def _x_at(actor: dict, frame: int) -> float:
    """Where an actor stands on a frame: the player moves him evenly along each track."""
    track = next(track for track in actor["tracks"] if track["start_frame"] <= frame < track["end_frame"])
    along = (frame - track["start_frame"]) / (track["end_frame"] - track["start_frame"])
    return track["from"][0] + (track["to"][0] - track["from"][0]) * along


def _effects(shot: dict, kind: str) -> list[dict]:
    return [event for event in shot["events"] if event.get("op") == "effect" and event.get("kind") == kind]


def test_a_film_comes_out_of_each_screenplay(apocalypse, ming):
    for stage, least_shots in ((apocalypse, 28), (ming, 26)):
        story_shots = [shot for shot in stage["shots"] if not shot.get("is_credits")]
        assert len(story_shots) >= least_shots
        assert 150 * FPS <= stage["total_frames"] <= 260 * FPS
        assert stage["shots"][-1]["is_credits"]
        assert stage["captions"], "every line of the screenplay is shown as a caption"


def test_every_line_is_on_screen_long_enough_to_be_spoken(apocalypse):
    spoken = [text for sequence in _play("apocalypse_ch1")["sequences"]
              for beat in ([sequence] if sequence.get("type") == "vista" else sequence["beats"])
              for text in ([beat["text"]] if isinstance(beat.get("text"), str) else list(beat.get("text") or []))
              + ([beat["line"]] if beat.get("line") else [])]
    captions = apocalypse["captions"]
    assert [cue["text"] for cue in captions] == spoken
    for cue, later in zip(captions, captions[1:]):
        assert cue["end_frame"] <= later["start_frame"] + 4, "captions do not pile up"
    for cue in captions:
        assert cue["end_frame"] - cue["start_frame"] >= 24


def test_headlamps_are_on_only_where_it_is_dark(apocalypse):
    lit_states = {"headlights_on", "driving_lights"}
    lit_by_scene: dict[str, bool] = {}
    for shot in apocalypse["shots"]:
        states = {event.get("state") for event in shot["events"] if event.get("op") == "prop_state"}
        states |= {prop.get("state") for prop in shot["props"]}
        if states & (lit_states | {"driving", "occupied"}):
            lit_by_scene[shot["scene_id"]] = lit_by_scene.get(shot["scene_id"], False) or bool(states & lit_states)
    assert lit_by_scene["apoc_highway_outpost"] is False     # dusk: nothing to light
    assert lit_by_scene["apoc_ruined_street"] is True        # night


def test_nobody_jumps_between_shots_in_the_same_place(apocalypse, ming):
    for stage in (apocalypse, ming):
        last_seen: dict[str, tuple[str, list[int]]] = {}
        for shot in stage["shots"]:
            if shot.get("closeup_plate"):
                continue
            for actor in shot["actors"]:
                tracks = actor["tracks"]
                for before, after in zip(tracks, tracks[1:]):
                    assert before["end_frame"] == after["start_frame"]
                    assert before["to"] == after["from"]
                assert tracks[0]["start_frame"] == shot["start_frame"]
                assert tracks[-1]["end_frame"] == shot["end_frame"]
                seen = last_seen.get(actor["id"])
                if seen and seen[0] == shot["scene_id"]:
                    assert tracks[0]["from"] == seen[1], f"{actor['id']} jumps at {shot['id']}"
                last_seen[actor["id"]] = (shot["scene_id"], tracks[-1]["to"])
            present = {actor["id"] for actor in shot["actors"]}
            for gone in [name for name in last_seen if name not in present]:
                del last_seen[gone]      # left by car, or the place changed


def test_one_shot_actions_run_exactly_as_long_as_their_animation(apocalypse, ming):
    once = {"hit", "stagger", "draw_weapon", "slash", "parry", "dodge_back", "pickup_low", "kneel_down"}
    checked = 0
    for stage in (apocalypse, ming):
        sheets = {role: _character(entry["char_id"])["actions"] for role, entry in stage["cast"].items()}
        for shot in stage["shots"]:
            for actor in shot["actors"]:
                for track in actor["tracks"]:
                    action = track["action"]
                    if action in once and track["end_frame"] < shot["end_frame"]:
                        spec = sheets[actor["id"]][action]
                        assert track["end_frame"] - track["start_frame"] == round(spec["frames"] * FPS / spec["fps"])
                        checked += 1
    assert checked >= 12


def test_a_gunshot_is_one_frame_flash_sound_and_reaction(apocalypse):
    sounds = {round(track["start_ms"] * FPS / 1000) for track in apocalypse["audio_tracks"]
              if "gunshot" in track["file"] or "rifle_burst" in track["file"]}
    flashes = 0
    for shot in apocalypse["shots"]:
        for flash in _effects(shot, "muzzle_flash"):
            flashes += 1
            assert flash["frame"] in sounds, "every muzzle flash is heard on its own frame"
        for struck in _effects(shot, "hit_flash"):
            victim = next(actor for actor in shot["actors"] if actor["id"] == struck["actor"])
            reaction = next(track for track in victim["tracks"] if track["start_frame"] == struck["frame"])
            assert reaction["action"] in {"hit", "die"}, "the one who is hit reacts on the frame of the hit"
    assert flashes >= 6


def test_a_blade_lands_on_the_frame_the_other_answers(ming):
    clashes = 0
    for shot in ming["shots"]:
        for spark in _effects(shot, "parry_sparks"):
            clashes += 1
            defender = next(actor for actor in shot["actors"] if actor["id"] == spark["target"])
            parry = next(track for track in defender["tracks"] if track["action"] == "parry")
            assert parry["start_frame"] <= spark["frame"] < parry["end_frame"]
            attacker = next(actor for actor in shot["actors"] if actor["id"] != spark["target"])
            slash = next(track for track in attacker["tracks"] if track["action"] == "slash")
            assert slash["start_frame"] < spark["frame"] < slash["end_frame"]
            gap = abs(_x_at(attacker, spark["frame"]) - _x_at(defender, spark["frame"]))
            assert 24 <= gap <= 42, "they are within reach on the frame the blade lands"
    assert clashes >= 2


def test_the_dead_stay_down(ming):
    fallen_at = None
    for index, shot in enumerate(ming["shots"]):
        foe = next((actor for actor in shot["actors"] if actor["id"] == "foe"), None)
        if foe is None:
            continue
        actions = [track["action"] for track in foe["tracks"]]
        if fallen_at is None and "die" in actions:
            fallen_at = index
        elif fallen_at is not None and not shot.get("closeup_plate"):
            assert actions == ["die"] and foe["tracks"][0].get("anim_offset", 0) > 1000
    assert fallen_at is not None


def test_no_shot_type_runs_three_times(apocalypse, ming):
    for stage in (apocalypse, ming):
        kinds = [shot["id"].split("_", 2)[2] for shot in stage["shots"]]
        assert all(not (a == b == c) for a, b, c in zip(kinds, kinds[1:], kinds[2:]))


def test_what_the_place_does_not_have_is_refused(tmp_path):
    play = _play("apocalypse_ch1")
    lost = copy.deepcopy(play)
    lost["sequences"][1]["beats"][1]["to"] = "the_moon"
    with pytest.raises(screenplay.ScreenplayError, match="the_moon"):
        screenplay.direct(lost, tmp_path / "a", voice="none")
    absent = copy.deepcopy(play)
    absent["sequences"][1]["beats"] = [{"do": "look", "who": "raider", "text": "他还没有来。"}]
    with pytest.raises(screenplay.ScreenplayError, match="enter"):
        screenplay.direct(absent, tmp_path / "b", voice="none")


def test_the_render_workflow_takes_a_version_3_manifest(tmp_path):
    import sys
    sys.path.insert(0, str(ROOT.parent / "renderer"))
    import prepare_pixel_story

    play = _play("apocalypse_ch1")
    play["sequences"] = play["sequences"][:1]
    manifest = {"renderer": "godot_pixel", "pixel_stage_version": 3, "screenplay": play}
    stage = prepare_pixel_story.build_pixel_stage(manifest, tmp_path, None, tmp_path / "pixel_stage.json")
    assert stage["renderer"] == "godot_pixel" and stage["voice_engine"] == "none"
    assert (tmp_path / "pixel_library" / "scenes" / "iso_wasteland_stronghold").is_dir()
    with pytest.raises(screenplay.ScreenplayError, match="screenplay"):
        prepare_pixel_story.build_pixel_stage({"pixel_stage_version": 3}, tmp_path, None, tmp_path / "pixel_stage.json")


def test_a_manifest_with_voices_is_cut_to_those_voices(tmp_path):
    play = _play("apocalypse_ch1")
    play["sequences"] = play["sequences"][:2]
    play["sequences"][1]["beats"] = play["sequences"][1]["beats"][:2]
    lines = [play["sequences"][0]["text"]] + [beat["text"] for beat in play["sequences"][1]["beats"]]
    media = tmp_path / "media"
    media.mkdir()
    tracks = []

    def voice(name: str, text: str, seconds: float) -> None:
        with wave.open(str(media / name), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(16000)
            handle.writeframes(b"\0\0" * int(16000 * seconds))
        tracks.append({"tts_text": text, "caption_text": text, "file": f"media/{name}"})

    voice("line-0.wav", lines[0], 3.0)
    voice("line-1.wav", lines[1] + " ", 4.0)                 # the control plane's own spacing
    # It also splits a line into sentences: the two halves of the third line arrive as two tracks.
    first, second = lines[2].split("。", 1)
    voice("line-2a.wav", first + "。", 2.5)
    voice("line-2b.wav", second, 2.38)
    manifest = {"renderer": "godot_pixel", "pixel_stage_version": 3, "tts_engine": "moss", "screenplay": play,
                "audio_tracks": tracks}
    stage = screenplay.stage_from_manifest(manifest, tmp_path, tmp_path / "pixel_stage.json")
    assert stage["voice_engine"] == "manifest"
    voices = [track for track in stage["audio_tracks"] if track["file"].startswith("voice/")]
    assert len(voices) == 3 and all((tmp_path / track["file"]).is_file() for track in voices)
    for cue, seconds in zip(stage["captions"], (3.0, 4.0, 5.0)):
        assert cue["end_frame"] - cue["start_frame"] >= seconds * FPS
    for shot, seconds in zip(stage["shots"], (3.0, 4.0, 5.0)):
        assert shot["end_frame"] - shot["start_frame"] >= seconds * FPS + screenplay.LEAD
