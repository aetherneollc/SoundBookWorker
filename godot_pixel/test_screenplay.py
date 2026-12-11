"""The director (screenplay.py): what it must hold to for any story, checked on the two films."""

from __future__ import annotations

import copy
import json
import wave
from pathlib import Path

import pytest

import screenplay

ROOT = Path(__file__).resolve().parent
PLAYS = ROOT / "test_fixtures" / "screenplays"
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


def test_generated_wasteland_manifest_preflights_cargo_and_compiles_actions(tmp_path):
    play = {
        "title": "North Station", "theme": "apocalypse", "language": "en",
        "cast": {"driver": {"char": "apoc_survivor_v3", "name": "Mara", "vehicle": "wasteland_suv_side"}},
        "sequences": [
            {"type": "scene", "place": "apoc_highway_outpost", "beats": [
                {"do": "present", "who": "driver", "at": 0.35, "parked": True},
                {"do": "place", "thing": "crate", "asset": "wasteland_filter_case", "at": 0.45},
                {"do": "pickup", "who": "driver", "thing": "crate", "carry": True, "text": "North station is waiting."},
                {"do": "leave", "who": "driver"},
            ]},
            {"type": "scene", "place": "apoc_ruined_street", "beats": [
                {"do": "arrive", "who": "driver", "unload": {"thing": "crate", "asset": "wasteland_filter_case"}},
                {"do": "walk", "who": "driver", "to": 0.66},
                {"do": "wait", "who": "driver", "put_down": "crate", "text": "Keep this safe."},
            ]},
        ],
    }
    doc = {"pixel_stage_version": 3, "screenplay": play}
    stage = screenplay.stage_from_manifest(doc, tmp_path)
    assert stage["asset_profile"] == "wasteland_v7"
    assert stage["props"]["car"]["prop_id"] == "wasteland_suv_side__apoc_survivor_v3"
    ops = [event["op"] for shot in stage["shots"] for event in shot["events"] if event.get("prop") == "crate"]
    assert "prop_take" in ops and "prop_place" in ops
    bad = copy.deepcopy(doc)
    bad["screenplay"]["sequences"][0]["beats"][1]["asset"] = "cardboard_box"
    with pytest.raises(screenplay.ScreenplayError, match="no approved two-handed carry"):
        screenplay.stage_from_manifest(bad, tmp_path / "bad")
    play["sequences"] = [{"type": "drive", "beats": [{"view": "cockpit", "text": "Head north."}]}]
    with pytest.raises(screenplay.ScreenplayError, match="legacy driving views"):
        screenplay.stage_from_manifest(doc, tmp_path / "legacy")


def test_generated_ming_applies_retired_cast_and_requires_departure_motion(tmp_path):
    doc = {"screenplay": {"theme": "ming", "cast": {"guard": {"char": "ming_soldier"}},
                          "sequences": []}}
    with pytest.raises(screenplay.ScreenplayError, match="retired character"):
        screenplay.stage_from_manifest(doc, tmp_path)
    doc["screenplay"]["cast"]["guard"]["char"] = "ming_soldier_v3"
    doc["screenplay"]["sequences"] = [{"type": "scene", "place": "ming_river_dock",
                                      "beats": [{"do": "hold", "text": "渡船缓缓驶离。"}]}]
    with pytest.raises(screenplay.ScreenplayError, match="visible move_prop"):
        screenplay.stage_from_manifest(doc, tmp_path)


def _x_at(actor: dict, frame: int) -> float:
    """Where an actor stands on a frame: the player moves him evenly along each track."""
    track = next(track for track in actor["tracks"] if track["start_frame"] <= frame < track["end_frame"])
    along = (frame - track["start_frame"]) / (track["end_frame"] - track["start_frame"])
    return track["from"][0] + (track["to"][0] - track["from"][0]) * along


def _effects(shot: dict, kind: str) -> list[dict]:
    return [event for event in shot["events"] if event.get("op") == "effect" and event.get("kind") == kind]


def test_current_wasteland_chapter_uses_one_exterior_vehicle_and_restores_the_pump(tmp_path):
    path = ROOT / "screenplays" / "apocalypse_ch1.json"
    play = json.loads(path.read_text(encoding="utf-8"))
    stage_path, summary = screenplay.direct(play, tmp_path / "apoc", voice="none")
    stage = json.loads(stage_path.read_text(encoding="utf-8"))

    assert 60 <= summary["seconds"] <= 90
    assert stage["asset_profile"] == "wasteland_v7"
    assert not any("drive_fpv" in shot or shot["scene_id"].startswith("drive_") for shot in stage["shots"])
    assert stage["props"]["car"]["prop_id"] == "wasteland_suv_side__apoc_survivor_v3"
    car_events = [(event["op"], event.get("state")) for shot in stage["shots"] for event in shot["events"]
                  if event.get("prop") == "car"]
    assert ("prop_state", "enter_seq") in car_events
    assert ("prop_state", "exit_seq") in car_events
    assert car_events.count(("prop_move", None)) == 2
    pickups = [event for shot in stage["shots"] for event in shot["events"]
               if event.get("op") == "prop_take" and event.get("prop") == "cargo"]
    assert len(pickups) == 1 and pickups[0]["actor"] == "hero"
    assert stage["props"]["cargo"]["prop_id"] == "wasteland_filter_case"
    packed = stage_path.parent / stage["library"]
    assert (packed / "characters" / "apoc_survivor_v3" / "variants" / "wasteland_filter_case.png").is_file()
    assert not (packed / "props" / "cardboard_box").exists()
    assert all(not any(prop["id"] == "cargo" for prop in shot["props"]) for shot in stage["shots"]
               if any(event.get("prop") == "car" and event.get("state") == "enter_seq" for event in shot["events"]))
    street = [shot for shot in stage["shots"] if shot["scene_id"] == "apoc_ruined_street"]
    exit_shot = next(i for i, shot in enumerate(street)
                     if any(event.get("state") == "exit_seq" for event in shot["events"]))
    assert any(prop["id"] == "cargo" and prop["holder"] == "hero" for prop in street[exit_shot + 1]["props"])
    assert any(event.get("op") == "prop_place" and event.get("prop") == "cargo"
               for shot in street for event in shot["events"])
    assert any(event.get("prop") == "pump" and event.get("state") == "running"
               for shot in stage["shots"] for event in shot["events"])
    assert any(prop["id"] == "pump" and prop["state"] == "running"
               for shot in stage["shots"] for prop in shot["props"])
    packed_vehicles = packed / "vehicles"
    assert {asset.name for asset in packed_vehicles.iterdir()} == {"iso_units"}


def test_a_film_comes_out_of_each_screenplay(apocalypse, ming):
    for stage, least_shots in ((apocalypse, 22), (ming, 15)):
        story_shots = [shot for shot in stage["shots"] if not shot.get("is_credits")]
        assert len(story_shots) >= least_shots
        assert 75 * FPS <= stage["total_frames"] <= 220 * FPS
        assert stage["shots"][-1]["is_credits"]
        assert stage["captions"], "every line of the screenplay is shown as a caption"


def test_a_film_hooks_the_viewer_in_the_first_three_seconds(apocalypse, ming):
    """Both sample films open in action: gunfire or blade-on-blade within the first three seconds."""
    import music

    for stage in (apocalypse, ming):
        first = stage["shots"][0]
        kind = first["id"].split("_", 2)[2]
        assert music.cue_of(
            "fight" if kind in {"side_scroll_combat", "melee_clash"} else "calm",
            first.get("narrative_role", ""),
        ) == "battle"
        action_frames = [
            event["frame"]
            for event in first["events"]
            if event.get("op") == "effect" and event.get("kind") in {"muzzle_flash", "slash_arc", "screen_shake"}
        ]
        assert action_frames and min(action_frames) < 3 * FPS, "first 3s must hook with real combat action"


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
    """An action may be cut into tracks end to end (the frames it is held on as a blow lands, a
    block that is shoved back half-way through): what is played of it, the held frames apart,
    is its whole animation. A cut or a block may be played in part (broken off early when the
    next move follows at once; in a run of quick cuts only the frames around the one it lands
    on), but always through the frame on which it lands."""
    once = {"hit", "stagger", "draw_weapon", "slash", "parry", "dodge_back", "pickup_low", "kneel_down"}
    checked = 0
    for stage in (apocalypse, ming):
        sheets = {role: _character(entry["char_id"])["actions"] for role, entry in stage["cast"].items()}
        for shot in stage["shots"]:
            for actor in shot["actors"]:
                tracks = actor["tracks"]
                for index, track in enumerate(tracks):
                    action = track["action"]
                    if action not in once or (index and tracks[index - 1]["action"] == action):
                        continue
                    run = [track]
                    while index + len(run) < len(tracks) and tracks[index + len(run)]["action"] == action:
                        run.append(tracks[index + len(run)])
                    if run[-1]["end_frame"] >= shot["end_frame"]:
                        continue
                    spec = sheets[actor["id"]][action]
                    whole = round(spec["frames"] * FPS / spec["fps"])
                    played = sum(part["end_frame"] - part["start_frame"] for part in run if part.get("rate", 1) != 0)
                    if action in {"slash", "parry"} and "contact" in spec:
                        lands = round(spec["contact"] * FPS / spec["fps"])
                        # A part held at rate 0 shows the one frame it is held on.
                        shown = [(part.get("anim_offset", 0), part.get("anim_offset", 0)
                                  + (part["end_frame"] - part["start_frame"] if part.get("rate", 1) != 0 else 1)) for part in run]
                        assert all(0 <= first and last <= whole for first, last in shown), "only frames the sheet has"
                        assert any(first <= lands < last for first, last in shown), "played through the frame it lands on"
                    elif action in {"hit", "stagger"}:
                        # In a combination the next cut lands while he is still reeling from the last.
                        assert 0.4 * whole <= played <= whole
                    else:
                        assert played == whole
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
        # A parried cut names who parried it; sparks without a name are blades grinding in a bind.
        for spark in (event for event in _effects(shot, "parry_sparks") if event.get("target")):
            clashes += 1
            defender = next(actor for actor in shot["actors"] if actor["id"] == spark["target"])
            parry = next(track for track in defender["tracks"] if track["action"] == "parry"
                         and track["start_frame"] <= spark["frame"] < track["end_frame"])
            assert parry["start_frame"] <= spark["frame"] < parry["end_frame"]
            attacker = next(actor for actor in shot["actors"] if actor["id"] != spark["target"])
            slash = next(track for track in attacker["tracks"] if track["action"] == "slash"
                         and track["start_frame"] <= spark["frame"] < track["end_frame"])
            assert slash["start_frame"] <= spark["frame"] < slash["end_frame"]
            arc = next(event for event in _effects(shot, "slash_arc") if 0 <= spark["frame"] - event["frame"] <= 3)
            gap = abs(_x_at(attacker, spark["frame"]) - _x_at(defender, spark["frame"]))
            assert abs(gap - arc["reach"]) <= 12, "the blade reaches the other man on the frame it lands, and no further"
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
            # Lying as the fall left him: the last frame of the fall held, or the cut body at rest.
            held = foe["tracks"][0]
            assert actions == ["die"]
            assert held.get("anim_offset", 0) > 1000 or held.get("gore", {}).get("elapsed", 0) > 1000
    assert fallen_at is not None


def test_no_shot_type_runs_three_times(apocalypse, ming):
    for stage in (apocalypse, ming):
        kinds = [shot["id"].split("_", 2)[2] for shot in stage["shots"]]
        assert all(not (a == b == c) for a, b, c in zip(kinds, kinds[1:], kinds[2:]))


def test_what_the_place_does_not_have_is_refused(tmp_path):
    play = _play("apocalypse_ch1")
    lost = copy.deepcopy(play)
    scene = next(seq for seq in lost["sequences"] if seq.get("type") == "scene")
    scene["beats"].insert(1, {"do": "walk", "who": "hero", "to": "the_moon", "text": "他走了过去。"})
    with pytest.raises(screenplay.ScreenplayError, match="the_moon"):
        screenplay.direct(lost, tmp_path / "a", voice="none")
    absent = copy.deepcopy(play)
    absent_scene = next(seq for seq in absent["sequences"] if seq.get("type") == "scene")
    absent_scene["beats"] = [{"do": "look", "who": "raider", "text": "他还没有来。"}]
    with pytest.raises(screenplay.ScreenplayError, match="enter"):
        screenplay.direct(absent, tmp_path / "b", voice="none")


def test_the_render_workflow_takes_a_version_3_manifest(tmp_path):
    import sys
    sys.path.insert(0, str(ROOT.parent / "renderer"))
    import prepare_pixel_story

    play = _play("apocalypse_ch1")
    play["sequences"] = [{"type": "vista", "map": "iso_wasteland_stronghold", "weather": ["dust"],
                          "text": "旧纪元第四百一十二天。荒原上，只剩一条公路还通着。"}]
    manifest = {"renderer": "godot_pixel", "pixel_stage_version": 3, "screenplay": play}
    stage = prepare_pixel_story.build_pixel_stage(manifest, tmp_path, None, tmp_path / "pixel_stage.json")
    assert stage["renderer"] == "godot_pixel" and stage["voice_engine"] == "none"
    assert (tmp_path / "pixel_library" / "scenes" / "iso_wasteland_stronghold").is_dir()
    with pytest.raises(screenplay.ScreenplayError, match="screenplay"):
        prepare_pixel_story.build_pixel_stage({"pixel_stage_version": 3}, tmp_path, None, tmp_path / "pixel_stage.json")


def test_a_manifest_with_voices_is_cut_to_those_voices(tmp_path):
    play = _play("apocalypse_ch1")
    play["sequences"] = [
        {"type": "vista", "map": "iso_wasteland_stronghold", "weather": ["dust"],
         "text": "旧纪元第四百一十二天。"},
        {"type": "scene", "place": "apoc_highway_outpost", "beats": [
            {"do": "arrive", "who": "hero", "text": "他停下了车。"},
            {"do": "walk", "who": "hero", "to": 0.68, "text": "哨站的灯还亮着。里面没有人。"},
        ]},
    ]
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


def _role_tracks(stage: dict, role: str) -> list[tuple[dict, dict]]:
    """(shot, track) for every track of one member of the cast, in film order."""
    return [(shot, track) for shot in stage["shots"] for actor in shot["actors"] if actor["id"] == role
            for track in actor["tracks"]]


def test_nobody_stands_in_the_open_under_fire(apocalypse):
    """The first shot fired at the hero sends him at a run behind the car, where he stays low."""
    shot = next(shot for shot in apocalypse["shots"] if _effects(shot, "wall_ricochet")
                and any(actor["id"] == "hero" for actor in shot["actors"]))
    first_flash = min(event["frame"] for event in _effects(shot, "muzzle_flash"))
    hero = next(actor for actor in shot["actors"] if actor["id"] == "hero")
    after = [track for track in hero["tracks"] if track["end_frame"] > first_flash]
    flight = next(track for track in after if track["action"] in {"run", "walk"})
    assert flight["start_frame"] - first_flash <= 8, "he is moving within a third of a second of the shot"
    assert flight["to"][1] < flight["from"][1], "he ends up the picture from his lane: behind the car"
    assert after[-1]["action"] == "crouch_cover"


def test_a_bullet_draws_blood_and_the_wound_stays(apocalypse):
    """A hit is blood on the frame it lands, then a man who is marked, on a knee, and never runs again.

    The blood and the flash of the gun are not always on the same frame: a shot that is cut
    across from the man who fired it shows the landing in the next shot. What matters is that
    the blood is there, and that the man who was hit is marked from it on.
    """
    shots = apocalypse["shots"]
    landed = [(shot, event) for shot in shots for event in _effects(shot, "blood_burst")
              if _effects(shot, "hit_flash") and _effects(shot, "hit_flash")[0].get("actor")]
    assert landed, "somebody is shot in this film"
    shot, blood = next((shot, event) for shot, event in landed
                       if any(actor["id"] == "raider" for actor in shot["actors"])
                       and _effects(shot, "hit_flash")[0]["actor"] == "raider")
    # The shot that landed is the one the bullet was fired into, or the one right after it:
    # the editor cuts from the man who fired to the place it lands.
    fired = [s for s in shots if _effects(s, "muzzle_flash")]
    assert [s for s in fired if s["end_frame"] <= blood["frame"] + 2], "the bullet was fired from somewhere in this film"
    later = [(where, track) for where, track in _role_tracks(apocalypse, "raider") if track["start_frame"] >= blood["frame"]]
    assert later and all(track.get("wounds") for _, track in later), "the wound shows on him from the hit on"
    assert not any(track["action"] == "run" for _, track in later)
    assert any(track["action"] == "crouch_cover" for where, track in later if where is shot), "it puts him on a knee"
    limp = [track for _, track in later if track["action"] == "walk" and track["from"] != track["to"]]
    assert limp and all(track.get("rate", 1.0) < 1.0 for track in limp), "he drags himself after it"


def test_a_duel_is_many_exchanges_not_one_blow(ming):
    fights = [shot for shot in ming["shots"] if _effects(shot, "slash_arc")]
    cuts = sum(len(_effects(shot, "slash_arc")) for shot in fights)
    assert cuts >= 9, "the three duels trade at least nine cuts"
    assert sum(len(_effects(shot, "parry_sparks")) for shot in fights) >= 4
    for shot in fights:
        for arc in _effects(shot, "slash_arc"):
            hero, foe = (next(actor for actor in shot["actors"] if actor["id"] == name) for name in ("hero", "foe"))
            gap = abs(_x_at(hero, arc["frame"]) - _x_at(foe, arc["frame"]))
            assert abs(gap - arc["reach"]) <= 12, "every cut is made from where the attacker's own blade reaches"
            assert gap >= 40, "and the two do not stand in each other"
        assert shot["end_frame"] - shot["start_frame"] <= 200, "a fight is cut into shots, not played in one"


def test_a_beheading_leaves_a_body_that_stays_as_it_fell(ming):
    cut = next((shot, track) for shot, track in _role_tracks(ming, "foe") if track.get("gore"))
    shot, track = cut
    assert track["gore"]["cut"] == "head" and track["action"] == "die"
    assert sorted(shot["crossings"][0]) == ["foe", "hero"], "the cut was made at a run, past him"
    assert _effects(shot, "blood_burst")
    after = [later for where, later in _role_tracks(ming, "foe") if where["start_frame"] > shot["start_frame"]]
    assert after and all(later["action"] == "die" and later["gore"]["elapsed"] >= 1000 for later in after)


def test_everyone_who_speaks_has_a_voice_of_their_own(ming):
    director = screenplay.Director(_play("ming_ch1"))
    lines = director.collect_lines()
    voices = {line.get("speaker", ""): line["voice"] for line in lines}
    assert len(set(voices.values())) == len(voices) == 3, "narrator, defender and bannerman each sound different"
    spoken = [cue for cue in ming["captions"] if cue["kind"] == "dialogue"]
    assert spoken and all(cue.get("speaker") for cue in spoken), "a spoken line is shown with who says it"


def test_a_face_nobody_has_drawn_does_not_stop_the_film(tmp_path):
    play = _play("apocalypse_ch1")
    plate = f"{play['cast']['raider']['char']}_eyes"
    if (ROOT / "library" / "closeups" / plate).is_dir():
        pytest.skip("the raider's face has been drawn since")
    scene = next(seq for seq in play["sequences"]
                 if any(beat.get("do") == "enter" and beat.get("who") == "raider" for beat in seq.get("beats") or []))
    at = next(i for i, beat in enumerate(scene["beats"]) if beat.get("do") == "enter" and beat.get("who") == "raider")
    scene["beats"].insert(at + 1, {"do": "closeup", "plate": plate, "text": "他盯着对面的人。"})
    path, _ = screenplay.direct(play, tmp_path / "a", voice="none")
    stage = json.loads(path.read_text(encoding="utf-8"))
    assert plate not in json.dumps(stage), "the shot stays on the people instead"
    assert any(caption["text"] == "他盯着对面的人。" for caption in stage["captions"]), "and the line is still spoken"
    scene["beats"][at + 1]["plate"] = "nobody_eyes"
    with pytest.raises(screenplay.ScreenplayError, match="nobody_eyes"):
        screenplay.direct(play, tmp_path / "b", voice="none")


def test_two_people_sent_to_one_spot_stand_a_pace_apart(tmp_path):
    play = _play("ming_ch1")
    place = next(seq for seq in play["sequences"] if seq.get("type", "scene") == "scene")["place"]
    first, second = list(play["cast"])[:2]
    play["sequences"] = [{"type": "scene", "place": place, "beats": [
        {"do": "present", "who": first, "at": 0.5},
        {"do": "present", "who": second, "at": 0.5},
        {"do": "hold", "text": "两个人站在城门下。"},
    ]}]
    path, _ = screenplay.direct(play, tmp_path / "a", voice="none")
    shot = json.loads(path.read_text(encoding="utf-8"))["shots"][0]
    xs = [actor["tracks"][0]["from"][0] for actor in shot["actors"]]
    assert len(xs) == 2 and abs(xs[0] - xs[1]) >= 40, "the screenplay named one spot for both; the director keeps them apart"


def test_a_hit_moves_a_man_even_when_his_flinch_is_drawn_on_the_spot():
    class Still:                # a sheet whose flinch has no step in it
        wounds: list = []

        def has(self, action):
            return action == "hit"

        def end_shift(self, action):
            return 0

        def length(self, action):
            return 8

    line = screenplay.Timeline(Still(), 100, 140, 1, None)
    line.reel(-1)
    track = line.tracks[-1]
    assert track["action"] == "hit" and track["from"][0] - track["to"][0] >= 2, "the check on a hit is that it knocks him back"


def test_a_blow_that_lands_holds_everyone_still(apocalypse, ming):
    """Hit-stop is real: for its frames every figure in the shot shows one still frame of what it
    was doing (a track at rate 0), unless it is in the middle of a stride or coming apart."""
    stops = 0
    for stage in (apocalypse, ming):
        for shot in stage["shots"]:
            for stop in _effects(shot, "hit_stop"):
                stops += 1
                held = range(stop["frame"] + 1, stop["frame"] + 1 + stop["frames"])
                for actor in shot["actors"]:
                    during = [track for track in actor["tracks"]
                              if track["start_frame"] < held.stop and track["end_frame"] > held.start]
                    assert all(track.get("rate") == 0 or track["action"] in {"walk", "run"} or track.get("gore")
                               or track.get("hop") for track in during), f"{shot['id']}/{actor['id']} moves through a hold"
                    assert all(track["from"] == track["to"] for track in during if track.get("rate") == 0)
    assert stops >= 8


def test_a_held_blow_carries_on_from_where_it_stopped():
    class Fighter:
        wounds: list = []

        def has(self, action):
            return True

        def end_shift(self, action):
            return 0

        def length(self, action):
            return 20

        def act(self, action, holding):
            return action

    line = screenplay.Timeline(Fighter(), 100, 140, 1, None)
    line.hold("aim", 10)._add("slash", 20, to_x=119)
    line.hold("aim", 6)
    line.freeze(17, 5)
    spans = [(track["start_frame"], track["end_frame"], track["action"], track.get("rate", 1), track.get("anim_offset", 0))
             for track in line.tracks]
    assert spans == [(0, 10, "aim", 1, 0), (10, 18, "slash", 1, 0), (18, 23, "slash", 0, 7), (23, 35, "slash", 1, 8),
                     (35, 41, "aim", 1, 0)]
    assert line.tracks[2]["from"] == line.tracks[2]["to"] == line.tracks[1]["to"] == line.tracks[3]["from"]
    assert line.tracks[3]["to"] == [119, 140] and line.cursor == 41


def test_a_gun_is_fired_from_its_range_and_a_blade_from_its_reach(apocalypse, ming):
    # An assault rifle is its own kind: it carries no sight, so a man with one is never shown
    # looking through a telescopic glass that he does not have.
    assert screenplay.arms_of("assault_rifle")["kind"] == "assault"
    assert screenplay.arms_of("rifle")["kind"] == "rifle"
    assert screenplay.arms_of("matchlock_gun")["kind"] == "musket"
    assert screenplay.arms_of("ming_saber")["kind"] == "sword" and not screenplay.Role.is_gun("ming_saber")
    rifleman = screenplay.Role("raider", _play("apocalypse_ch1")["cast"]["raider"])
    near, usual, far = rifleman.range("assault_rifle")
    # A rifle carries much further than the place where a man chooses to stand: the last
    # distance is not held down to the usual one.
    assert far >= 600, "an assault rifle is fired from far off"
    assert far > usual >= near, "and the three distances are in order"
    shot = next(shot for shot in apocalypse["shots"] if _effects(shot, "muzzle_flash"))
    flash = _effects(shot, "muzzle_flash")[0]["frame"]
    hero, raider = (next(actor for actor in shot["actors"] if actor["id"] == name) for name in ("hero", "raider"))
    gap = abs(_x_at(hero, flash) - _x_at(raider, flash))
    assert near <= gap <= far, "the raider opens fire from within the range of his rifle"
    reaches = {arc["reach"] for shot in ming["shots"] for arc in _effects(shot, "slash_arc")}
    assert len(reaches) >= 2 and min(reaches) >= 50, "each fighter cuts from where his own blade reaches"


def test_the_blow_that_ends_a_fight_stops_the_picture(ming):
    shot = next(shot for shot in ming["shots"] if _effects(shot, "impact_frame"))
    struck = _effects(shot, "impact_frame")[0]["frame"]
    assert any(event["frame"] == struck for event in _effects(shot, "impact_zoom")), "the camera comes in on it"
    stop = next(event for event in _effects(shot, "hit_stop") if event["frame"] == struck)
    shake = next(event for event in _effects(shot, "screen_shake") if event["frame"] == struck)
    assert stop["frames"] >= 6 and shake["amp"] >= 6 and shake["frames"] > stop["frames"]
    assert any(event["frame"] == struck for event in _effects(shot, "hit_flash"))


def test_the_score_follows_the_film():
    import music

    shots = [(0, 240, "calm", "street"), (240, 300, "tension", "street"), (300, 420, "battle", "street"),
             (420, 500, "tension", "street"), (500, 620, "battle", "street"), (620, 760, "calm", "street"),
             (760, 1000, "chase", ""), (1000, 1200, "calm", "town")]
    # The glance of tension before the fight is too short to score; the close-up between the two
    # bouts does not stop the battle; the few seconds after it are not worth a cue of their own.
    assert music.plan(shots) == [(0, 300, "calm"), (300, 760, "battle"), (760, 1000, "chase"), (1000, 1200, "calm")]
    longer = [(0, 240, "calm", "gate"), (240, 360, "tension", "gate"), (360, 600, "battle", "gate"),
              (600, 840, "calm", "gate"), (840, 980, "calm", ""), (980, 1300, "calm", "street")]
    assert music.plan(longer) == [(0, 240, "calm"), (240, 360, "tension"), (360, 600, "battle"),
                                  (600, 980, "aftermath"), (980, 1300, "calm")]
    assert music.cue_of("fight", "fight") == "battle" and music.cue_of("drive", "road") == "chase"
    assert music.cue_of("closeup", "closeup") == "tension" and music.cue_of("calm", "quiet") == "calm"

def test_a_duel_keeps_the_blades_meeting(ming):
    """A duel is runs of quick cuts and moves made at speed: over all the shots it is fought in,
    the still moment before the last blow included, a cut is thrown about once a second and
    most of them meet steel (or flesh), and no run of cuts is fought on the spot."""
    fights = [shot for shot in ming["shots"] if len(_effects(shot, "slash_arc")) >= 3]
    assert fights
    cuts = sum(len(_effects(shot, "slash_arc")) for shot in fights)
    blows = sum(len(_effects(shot, "hit_stop")) for shot in fights)
    seconds = sum(shot["end_frame"] - shot["start_frame"] for shot in fights) / FPS
    assert cuts / seconds >= 0.9
    assert blows / seconds >= 0.8
    for shot in fights:
        stops = sorted(event["frame"] for event in _effects(shot, "hit_stop"))
        assert any(later - earlier <= 14 for earlier, later in zip(stops, stops[1:])), "cuts follow one another at once"
        foe = next(actor for actor in shot["actors"] if actor["id"] == "foe")
        xs = [track["from"][0] for track in foe["tracks"]] + [foe["tracks"][-1]["to"][0]]
        assert max(xs) - min(xs) >= 12, "the fight moves along the street"


def test_what_is_done_at_the_gate_is_done_at_the_gate(ming):
    """The bar lies broken before the gate from the start; the man who bars the gate walks to
    the gate, and the bar changes under his hands: taken up first, across the doors after."""
    gate = next(mark["x"] for mark in json.loads(
        (ROOT / "library" / "scenes" / "ming_city_wall_rain" / "scene.json").read_text(encoding="utf-8"))["landmarks"]
        if mark["id"] == "city_gate")
    seen = [shot for shot in ming["shots"] if any(prop["id"] == "bar" for prop in shot["props"])]
    assert seen and next(prop for prop in seen[0]["props"] if prop["id"] == "bar")["state"] == "fallen"
    assert all(next(prop for prop in shot["props"] if prop["id"] == "bar")["at"][0] == gate for shot in seen)
    shot = next(shot for shot in seen if any(event.get("op") == "prop_state" and event.get("prop") == "bar" for event in shot["events"]))
    changes = [(event["frame"], event["state"]) for event in shot["events"] if event.get("op") == "prop_state" and event.get("prop") == "bar"]
    assert [state for _, state in changes] == ["taken", "default"]
    hero = next(actor for actor in shot["actors"] if actor["id"] == "hero")
    for frame, _ in changes:
        assert abs(_x_at(hero, frame) - gate) <= 24, "he is at the gate when his hands are on the bar"
    assert hero["tracks"][0]["from"][0] != hero["tracks"][-1]["to"][0], "and he walked there"
    later = ming["shots"][ming["shots"].index(shot) + 1]
    assert next(prop for prop in later["props"] if prop["id"] == "bar")["state"] == "default", "the gate stays barred"


def test_the_pursuer_rides_one_machine(apocalypse):
    bikes = {shot["scene_id"].split("_", 3)[-1] for shot in apocalypse["shots"]
             if shot["scene_id"].startswith("drive_fpv_") and "moto" in shot["scene_id"]}
    assert bikes == {"sport_moto"}


def test_a_car_rolls_on_its_wheels():
    """The side-view car's driving states are drawn by the distance rolled: one full turn of the
    wheels in frames, the ground one frame covers, and a blurred set for when it is fast."""
    states = json.loads((ROOT / "library" / "props" / "wasteland_suv_side" / "prop.json").read_text(encoding="utf-8"))["states"]
    for name in ("driving", "driving_lights"):
        state = states[name]
        assert state["frames"] >= 16
        turn = state["roll_px"] * state["frames"]
        assert 100 <= turn <= 140, "a wheel 19 px in radius covers about 120 px in one turn"
        assert states[state["fast"]["state"]]["frames"] == state["frames"]

def _y_at(actor: dict, frame: int) -> float:
    track = next(track for track in actor["tracks"] if track["start_frame"] <= frame < track["end_frame"])
    along = (frame - track["start_frame"]) / (track["end_frame"] - track["start_frame"])
    return track["from"][1] + (track["to"][1] - track["from"][1]) * along


def test_nobody_walks_through_anybody(tmp_path):
    """People on the street are solid. Someone sent past a man who stands in his way goes round
    behind him, on the far lane; someone who walks in and is sent to where a man already stands
    stops on the side he came in from."""
    play = {
        "screenplay_version": 1, "title": "\u8fc7\u8def", "theme": "ming", "language": "zh",
        "cast": {"hero": {"char": "ming_soldier_v3", "name": "\u5b88\u95e8\u5175", "weapon": "ming_saber"},
                 "foe": {"char": "qing_bannerman_v3", "name": "\u65d7\u7532", "weapons": ["ming_saber"]}},
        "sequences": [{"type": "scene", "place": "ming_city_wall_rain", "beats": [
            {"do": "present", "who": "foe", "at": 0.5},
            {"do": "enter", "who": "hero", "from": "right", "to": 0.5, "text": "\u4ed6\u4ece\u96e8\u91cc\u8d70\u6765\u3002"},
            {"do": "walk", "who": "hero", "to": 0.2, "text": "\u4ed6\u4ece\u90a3\u4eba\u8eab\u540e\u7ed5\u4e86\u8fc7\u53bb\u3002"},
            {"do": "hold", "text": "\u96e8\u8fd8\u5728\u4e0b\u3002"},
        ]}],
    }
    path, _ = screenplay.direct(play, tmp_path, voice="none")
    stage = json.loads(path.read_text(encoding="utf-8"))
    entered, walked = stage["shots"][0], stage["shots"][1]
    hero, foe = (next(actor for actor in entered["actors"] if actor["id"] == name) for name in ("hero", "foe"))
    stood = foe["tracks"][0]["from"][0]
    assert hero["tracks"][-1]["to"][0] - stood >= 40, "he came from the right and stops to the right of the man"
    hero, foe = (next(actor for actor in walked["actors"] if actor["id"] == name) for name in ("hero", "foe"))
    assert hero["tracks"][-1]["to"][0] < stood < hero["tracks"][0]["from"][0], "the walk does take him past the man"
    lane = foe["tracks"][0]["from"][1]
    for frame in range(walked["start_frame"], walked["end_frame"]):
        if abs(_x_at(hero, frame) - _x_at(foe, frame)) < 20:
            assert lane - _y_at(hero, frame) > 14, "where their paths cross he is on the far lane, behind him"
    assert hero["tracks"][-1]["to"][1] == lane, "and he is back on the street beyond"

@pytest.mark.parametrize("move", ["parry", "flurry", "riposte", "dodge", "leap", "thrust", "swap", "shove", "rebound", "sweep"])
def test_every_move_of_a_duel_keeps_its_distance(move, tmp_path, monkeypatch):
    """Whatever a round of a duel is dealt as, every cut is thrown from where the blade reaches,
    nobody stands in anybody, and nobody passes through anybody except where the move is to go past."""
    from spatial_solver import collect_spacing_issues

    monkeypatch.setattr(screenplay.Director, "PHRASES", (move,))
    path, _ = screenplay.direct(_play("ming_ch1"), tmp_path, voice="none")
    stage = json.loads(path.read_text(encoding="utf-8"))
    problems = [issue["detail"] for shot in stage["shots"] for issue in collect_spacing_issues(shot, melee_lo=24, melee_hi=42)]
    assert not problems
    fights = [shot for shot in stage["shots"] if _effects(shot, "slash_arc")]
    tracks = [track for shot in fights for actor in shot["actors"] for track in actor["tracks"]]
    marks = {
        "leap": any(track["action"] == "slash" and track.get("hop") for track in tracks),
        "sweep": any(track["action"] != "slash" and track.get("hop") for track in tracks),
        "thrust": any(track["action"] == "slash" and track.get("rate") == 0 and track.get("ghost") for track in tracks),
        "swap": any(shot.get("crossings") for shot in fights[:-1]),
    }
    assert marks.get(move, True), f"the film has a {move} in it"

def test_a_gun_carries_as_far_as_its_kind_and_a_long_shot_is_cut_in_two(tmp_path):
    """A rifle is fired from further off than one frame holds without its man walking up: the
    shot is cut between him and where it lands. A pistol does not carry that far: its man
    comes up to where a pistol is fired from."""
    def stage(gun: str) -> dict:
        play = {
            "screenplay_version": 1, "title": "\u8fdc\u5c04", "theme": "apocalypse", "language": "zh",
            "cast": {"hero": {"char": "apoc_survivor_v3", "name": "\u5e78\u5b58\u8005", "weapon": "assault_rifle", "gun": gun},
                     "raider": {"char": "apoc_raider_v3", "name": "\u63a0\u593a\u8005", "weapon": "assault_rifle"}},
            "sequences": [{"type": "scene", "place": "apoc_ruined_street", "beats": [
                {"do": "present", "who": "hero", "at": 0.12, "armed": True, "facing": "right"},
                {"do": "present", "who": "raider", "at": 0.88, "armed": True},
                {"do": "hold", "text": "\u8857\u7684\u4e24\u5934\uff0c\u5404\u7ad9\u7740\u4e00\u4e2a\u4eba\u3002"},
                {"do": "shoot", "who": "hero", "at": "raider", "result": "kill", "text": "\u4ed6\u6263\u4e0b\u4e86\u6273\u673a\u3002"},
                {"do": "hold", "mood": "aftermath", "text": "\u8857\u4e0a\u53c8\u9759\u4e86\u3002"},
            ]}],
        }
        path, _ = screenplay.direct(play, tmp_path / gun, voice="none")
        return json.loads(path.read_text(encoding="utf-8"))

    def hero_of(shot: dict) -> dict:
        return next((actor for actor in shot["actors"] if actor["id"] == "hero"), {"tracks": []})

    rifle = stage("rifle")
    apart = abs(hero_of(rifle["shots"][0])["tracks"][0]["from"][0]
                - next(actor for actor in rifle["shots"][0]["actors"] if actor["id"] == "raider")["tracks"][0]["from"][0])
    assert apart > 320, "the two stand further apart than a frame is wide"
    for shot in rifle["shots"]:
        tracks = hero_of(shot)["tracks"]
        assert not tracks or tracks[0]["from"][0] == tracks[-1]["to"][0], "the rifleman fires from where he stands"
    fired = [index for index, shot in enumerate(rifle["shots"]) if _effects(shot, "muzzle_flash")]
    fell = next(index for index, shot in enumerate(rifle["shots"]) if _effects(shot, "blood_burst") and _effects(shot, "hit_stop"))
    assert fired and fell > fired[0], "first the man who fires, then where it lands"
    assert rifle["shots"][fired[0]]["camera"]["landscape"]["zoom"] == 2, "the shot of the man who fires is close on him"
    assert not any(_effects(shot, "scope") for shot in rifle["shots"])

    pistol = stage("pistol")
    walked = [shot for shot in pistol["shots"] if any(track["action"] in {"walk", "run"} for track in hero_of(shot)["tracks"])]
    assert walked, "a pistol does not carry down the street: he comes up to it"

    sniper = stage("sniper")
    sight = next(shot for shot in sniper["shots"] if _effects(shot, "scope"))
    scope = _effects(sight, "scope")[0]
    flash = _effects(sight, "muzzle_flash")[0]["frame"]
    assert scope["frame"] == sight["start_frame"] and scope["frame"] + scope["fire"] == flash, "the sight is steady on the frame he fires"
    raider = next(actor for actor in sight["actors"] if actor["id"] == "raider")
    assert abs(scope["aim"][0] - _x_at(raider, flash)) <= 2, "and it is on the man"
    assert sight["camera"]["landscape"]["zoom"] == 2
    assert any(event["frame"] > flash for event in _effects(sight, "blood_burst")), "what the round does is seen through it"


def test_the_panels_settings_are_kept_by_the_whole_film(tmp_path, ming):
    """What is set for a film on the panel: no body is cut apart (the man still dies), duels are
    fought for more rounds, and the score is left out."""
    def cuts(stage: dict) -> int:
        return sum(len(_effects(shot, "slash_arc")) for shot in stage["shots"])

    def fought(stage: dict) -> int:
        return sum(shot["end_frame"] - shot["start_frame"] for shot in stage["shots"] if _effects(shot, "slash_arc"))

    assert any(track.get("gore", {}).get("cut") == "head" for _, track in _role_tracks(ming, "foe"))
    play = {**_play("ming_ch1"), "gore": False, "fight": 2, "music": "none"}
    path, _ = screenplay.direct(play, tmp_path, voice="none")
    tame = json.loads(path.read_text(encoding="utf-8"))
    tracks = [track for _, track in _role_tracks(tame, "foe")]
    assert tracks[-1]["action"] == "die", "he is still killed"
    assert not any(track.get("gore", {}).get("cut") in {"head", "arm", "waist"} for track in tracks), "but in one piece"
    assert cuts(tame) >= cuts(ming) * 1.5 and fought(tame) >= fought(ming) * 1.3, "twice the rounds: far more cuts, longer fights"
    assert not any(track.get("role") == "music" for track in tame["audio_tracks"])

def test_only_a_gun_that_can_carry_a_sight_is_fired_through_one(tmp_path):
    """A sniper rifle is always fired through its sight; a rifle when the beat asks; a musket or a
    pistol never, whatever the beat asks."""
    def sighted(gun: str, ask) -> bool:
        shot = {"do": "shoot", "who": "hero", "at": "raider", "result": "kill", "text": "\u4ed6\u6263\u4e0b\u4e86\u6273\u673a\u3002"}
        if ask is not None:
            shot["scope"] = ask
        play = {
            "screenplay_version": 1, "title": "\u7784\u51c6", "theme": "apocalypse", "language": "zh",
            "cast": {"hero": {"char": "apoc_survivor_v3", "name": "\u5e78\u5b58\u8005", "weapon": "assault_rifle", "gun": gun},
                     "raider": {"char": "apoc_raider_v3", "name": "\u63a0\u593a\u8005", "weapon": "assault_rifle"}},
            "sequences": [{"type": "scene", "place": "apoc_ruined_street", "beats": [
                {"do": "present", "who": "hero", "at": 0.3, "armed": True, "facing": "right"},
                {"do": "present", "who": "raider", "at": 0.6, "armed": True},
                {"do": "hold", "text": "\u4e24\u4e2a\u4eba\u9694\u7740\u534a\u6761\u8857\u3002"},
                shot,
            ]}],
        }
        path, _ = screenplay.direct(play, tmp_path / f"{gun}_{ask}", voice="none")
        stage = json.loads(path.read_text(encoding="utf-8"))
        return any(_effects(shot, "scope") for shot in stage["shots"])

    assert sighted("sniper", None) and not sighted("sniper", False)
    # Only a weapon that carries a sight can be fired through one. A plain rifle and an
    # assault rifle carry none, so no beat can put a scope on them.
    assert not sighted("rifle", True) and not sighted("rifle", None)
    assert not sighted("assault_rifle", True) and not sighted("assault_rifle", None)
    assert not sighted("musket", True) and not sighted("pistol", True)
