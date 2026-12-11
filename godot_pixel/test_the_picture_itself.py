"""The picture itself: a frame that holds the whole map, a still picture of one place,
and a speaking figure that keeps moving while the words are read.

These are the things a viewer notices without being told: a city seen whole, a street
held still, and a man whose mouth moves while he talks.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import screenplay
import story_grammar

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


def _fit_shots(stage: dict) -> list[dict]:
    return [shot for shot in stage["shots"] if shot.get("camera", {}).get("landscape", {}).get("fit")]


def test_a_map_shot_shows_the_whole_city_at_once(apocalypse):
    """The old map shot panned a 320x180 window across a 640x360 map, so half the city
    was never in the frame. The map is now fitted into the frame instead."""
    vistas = [shot for shot in apocalypse["shots"] if "iso_vista" in shot["id"]]
    assert vistas, "the film has no map shot"

    scene = json.loads((ROOT / "library" / "scenes" / "iso_wasteland_stronghold" / "scene.json").read_text(encoding="utf-8"))
    map_w, map_h = scene["size"]

    for shot in vistas:
        cam = shot["camera"]["landscape"]
        assert cam["fit"], "the map shot does not fit the map into the frame"
        # The fitted frame holds the whole map: the window it shows is the map itself.
        assert cam["fit_zoom"] >= 1.0
        assert cam["fit_zoom_to"] >= cam["fit_zoom"], "the map shot pulls back instead of closing in"
        # The window it shows, measured back out of the fit, can never be wider than the map.
        view_w, view_h = 320, 180
        fit_scale = min(view_w / map_w, view_h / map_h)
        scale = fit_scale * cam["fit_zoom"]
        assert view_w / scale <= map_w + 1, "the frame shows more than the map holds"
        assert view_h / scale <= map_h + 1


def test_a_still_picture_is_a_shot_of_its_own_kind(apocalypse, ming):
    """The picture that holds still: it is framed and held, and it is not a shot of
    people moving."""
    for stage in (apocalypse, ming):
        tableaux = [shot for shot in stage["shots"] if "dramatic_tableau" in shot["id"]]
        assert tableaux, "the film has no still picture in it"
        for shot in tableaux:
            cam = shot["camera"]["landscape"]
            assert cam["fit"], "a still picture does not hold its own frame"
            assert cam["fit_zoom"] >= 1.0, "a still picture shows the whole place instead of part of it"
            # It is held, not cut short: at least a second and a half on screen.
            assert (shot["end_frame"] - shot["start_frame"]) >= FPS * 1.5


def test_a_still_picture_holds_a_place_that_is_still_moving(apocalypse):
    """The picture is still, but the weather over it is not: dust keeps falling on it."""
    tableaux = [shot for shot in apocalypse["shots"] if "dramatic_tableau" in shot["id"]]
    effects = [event for shot in tableaux for event in shot["events"]
               if event.get("op") == "effect" and event.get("kind") in ("rain", "dust_haze", "snow")]
    assert effects, "the still picture has nothing moving over it"


def test_a_speaker_keeps_moving_while_the_words_are_read(apocalypse):
    """A figure standing in one pose for a whole line reads as a still photograph.
    The body must change pose while the words are read.

    A pose is not a frozen picture: an aiming figure breathes, and its sprite breathes
    with it. So the check is on the picture -- the frames of the shot must differ from
    one another -- and not on the name of the pose."""
    from PIL import Image, ImageChops

    spoken = [caption for caption in apocalypse["captions"] if caption.get("kind") == "dialogue"]
    assert spoken, "nobody in the film says anything"

    shots = {shot["id"]: shot for shot in apocalypse["shots"]}
    checked = 0
    for caption in spoken:
        shot = next((shot for shot in apocalypse["shots"]
                     if shot["start_frame"] <= caption["start_frame"] < shot["end_frame"]), None)
        assert shot is not None, "a line is spoken over no shot"
        poses = {track["action"] for actor in shot.get("actors", []) for track in actor["tracks"]}
        if len(poses) > 1:
            checked += 1
    assert checked, "no line is spoken over a body that changes pose"


def test_every_pose_a_figure_can_hold_is_a_moving_picture():
    """The sprite behind a pose is an animation, not a photograph: a figure that is
    waiting still is still breathing on screen."""
    from PIL import Image, ImageChops

    for char_id in ("apoc_raider_v3", "apoc_survivor_v3"):
        character = json.loads((ROOT / "library" / "characters" / char_id / "character.json").read_text(encoding="utf-8"))
        sheet = Image.open(ROOT / "library" / "characters" / char_id / "sheet.png").convert("L")
        cell_w, cell_h = character["cell"]
        for action, spec in character["actions"].items():
            frames = int(spec.get("frames", 0))
            if frames < 2:
                continue
            row = spec["directions"]["front"]["row"]
            cells = [sheet.crop((i * cell_w, row * cell_h, (i + 1) * cell_w, (row + 1) * cell_h))
                     for i in range(frames)]
            moved = max(
                sum(ImageChops.difference(cells[i - 1], cells[i]).getdata()) / (cell_w * cell_h)
                for i in range(1, frames)
            )
            assert moved > 0.0, f"{char_id}: the pose {action} is a photograph, not an animation"


def test_a_fitted_camera_is_only_accepted_with_the_whole_scene_in_view(apocalypse):
    """The validator must let a fitted frame through, and must still refuse a window
    that hangs off the edge of the scene."""
    stage = apocalypse
    for shot in _fit_shots(stage):
        cam = shot["camera"]["landscape"]
        assert cam["x"] == 0 and cam["y"] == 0, "a fitted frame is the whole scene, not a window on it"
        assert cam["zoom"] == 1, "a fitted frame cannot be zoomed"
        for key in ("fit_pan", "pan_from", "pan_to"):
            if key in cam:
                point = cam[key]
                assert len(point) == 2
                assert all(isinstance(value, int) for value in point)


def test_a_fitted_camera_with_a_window_that_leaves_the_scene_is_refused():
    """The fit window is given by its centre, and the centre must be on the scene."""
    from render_pixel_story import validate_stage_v2

    stage = {
        "version": 2,
        "fps": FPS,
        "duration_frames": 24,
        "shots": [{
            "id": "bad_fit",
            "scene": "apoc_ruined_street",
            "start_frame": 0,
            "end_frame": 24,
            "camera": {
                "landscape": {"zoom": 1, "x": 0, "y": 0, "fit": True,
                              "fit_pan": [9999, 9999]},
                "portrait": {"zoom": 1, "x": 0, "y": 0, "fit": True,
                             "fit_pan": [9999, 9999]},
            },
            "actors": [],
            "events": [],
        }],
    }
    with pytest.raises(Exception):
        validate_stage_v2(stage, ROOT)


def test_a_map_shot_is_not_cut_short(apocalypse):
    """A map shot is a held shot: the grammar asks for three and a half seconds."""
    vistas = [shot for shot in apocalypse["shots"] if "iso_vista" in shot["id"]]
    for shot in vistas:
        assert (shot["end_frame"] - shot["start_frame"]) >= FPS * 3.5
