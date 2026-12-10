"""v1 regression and Godot Pixel v2 stage compiler."""

from __future__ import annotations

import io
import json
import math
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

from renderer.pixel_stage_v2 import compile_stage_v2
from renderer.prepare_pixel_story import build_pixel_stage


REQUIRED_ACTIONS = {
    "idle": {"row": 0, "frames": 2, "fps": 2, "loop": True},
    "walk": {"row": 1, "frames": 6, "fps": 8, "loop": True, "stride_px": 4},
    "reach": {"row": 2, "frames": 2, "fps": 6, "loop": False},
    "use": {"row": 3, "frames": 2, "fps": 6, "loop": False},
    "react": {"row": 4, "frames": 2, "fps": 6, "loop": False},
    "sit": {"row": 5, "frames": 1, "fps": 1, "loop": False},
}

SCENE = {
    "schema_version": 1, "scene_id": "konbini_night", "title": "深夜便利店门口",
    "lanes": {"far": 204, "mid": 222, "near": 240}, "walk_x": [16, 304],
    "camera_default": {"landscape": {"y": 80}, "portrait": {"x": 70}},
    "anchors": {
        "door": {"x": 160, "lane": "far", "desc": "店门口"},
        "curb": {"x": 120, "lane": "mid", "desc": "路牙"},
    },
    "states": {
        "door": {"default": "closed", "values": {"closed": None, "open": {"file": "state_door_open.png"}}},
    },
}


def v1_manifest(root: Path) -> dict:
    (root / "audio").mkdir(exist_ok=True)
    (root / "audio" / "bed.wav").write_bytes(b"RIFF")
    (root / "episode.srt").write_text(
        "1\n00:00:00,000 --> 00:00:01,500\n第七层没有人。\n\n"
        "2\n00:00:01,200 --> 00:00:09,000\n门禁卡在她手里。\n",
        encoding="utf-8",
    )
    return {
        "version": 1, "renderer": "godot_pixel", "pixel_stage_version": 1,
        "orientation": "portrait", "width": 720, "height": 1280, "fps": 24,
        "subtitle": {"file": "episode.srt"},
        "audio_tracks": [{"file": "audio/bed.wav", "volume": 0.4, "loop": True, "fade_in": 1, "fade_out": 99}],
        "shots": [
            {"duration": 2.5, "pixel": {
                "set_id": "duty_station", "focus": "linlan",
                "camera": {"landscape": "establish", "portrait": "action"},
                "actors": [{"id": "linlan", "x_from": 120, "x_to": 300.5, "facing": 1, "action": "walk"}],
                "events": [{"at": 0.75, "op": "radio_call"}, {"at": 0.2, "op": "set_state", "target": "door_A", "state": "closed"}],
            }},
            {"duration": 3, "pixel": {
                "set_id": "service_hall", "focus": "card_reader",
                "camera": {"landscape": "insert", "portrait": "reaction"},
                "actors": [
                    {"id": "linlan", "x_from": 200, "x_to": 200, "facing": 1, "action": "reach"},
                    {"id": "chen", "x_from": 320, "x_to": 320, "facing": -1, "action": "idle"},
                ],
                "events": [
                    {"at": 0.5, "op": "prop_transfer", "prop": "access_card", "from": "linlan", "to": "chen"},
                    {"at": 0.99, "op": "prop_use", "prop": "access_card", "actor": "chen", "target": "card_reader"},
                ],
            }},
        ],
    }


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _character_payload(char_id: str, extra=None, omit=()):
    actions = {key: dict(value) for key, value in REQUIRED_ACTIONS.items() if key not in omit}
    if extra:
        actions.update(extra)
    return {
        "schema_version": 1, "char_id": char_id, "name": char_id,
        "cell": [48, 64], "foot": [24, 60], "actions": actions,
    }


def _write_character(root: Path, char_id: str, extra=None, omit=()):
    folder = root / "characters" / char_id
    _write_json(folder / "character.json", _character_payload(char_id, extra, omit))
    (folder / "sheet.png").write_bytes(b"png")


def _write_scene(root: Path, scene_id="konbini_night", scene=None):
    folder = root / "scenes" / scene_id
    data = dict(SCENE)
    data.update(scene or {})
    data["scene_id"] = scene_id
    _write_json(folder / "scene.json", data)
    (folder / "bg.png").write_bytes(b"png")


def _write_prop(root: Path, prop_id="cardboard_box"):
    folder = root / "props" / prop_id
    _write_json(folder / "prop.json", {
        "schema_version": 1, "prop_id": prop_id, "title": "纸箱",
        "cell": [20, 16], "foot": [10, 15], "holdable": True,
        "states": {"default": {"row": 0, "frames": 1, "fps": 1}, "open": {"row": 1, "frames": 1, "fps": 1}},
    })
    (folder / "sheet.png").write_bytes(b"png")


def _library(root: Path) -> Path:
    lib = root / "library"
    _write_scene(lib)
    _write_character(lib, "office_boss")
    _write_prop(lib)
    fonts = lib / "fonts"
    fonts.mkdir(parents=True)
    (fonts / "default.ttf").write_bytes(b"ttf")
    return lib


PERSONA = {
    "gender": "f", "age": "adult", "hair_style": "long", "hair_color": "black",
    "top": "hoodie", "top_color": "gray", "bottom": "skirt", "bottom_color": "navy",
    "shoes_color": "blue", "accessory": "none",
}


def fake_persona_char_id(persona):
    return "p_generated1"


def fake_build_character(persona, out_dir, name=""):
    folder = Path(out_dir)
    folder.mkdir(parents=True, exist_ok=True)
    data = _character_payload("p_generated1")
    data["name"] = name
    data["persona"] = persona
    _write_json(folder / "character.json", data)
    (folder / "sheet.png").write_bytes(b"png")
    fake_build_character.calls.append((persona, str(folder), name))
    return data


fake_build_character.calls = []


def _base_doc():
    return {
        "renderer": "godot_pixel", "pixel_stage_version": 2,
        "orientation": "portrait", "width": 1080, "height": 1920, "fps": 24,
        "pixel_cast": [
            {"id": "lin", "name": "林岚", "persona": dict(PERSONA)},
            {"id": "boss", "name": "老板", "char_id": "office_boss"},
        ],
        "pixel_props": [{"id": "box", "prop_id": "cardboard_box", "holder": "lin"}],
        "audio_tracks": [],
        "shots": [],
    }


def _idle_actor(actor_id, **kwargs):
    actor = {"id": actor_id, "facing": 1, "action": "idle", "from": {"anchor": "door"}}
    actor.update(kwargs)
    return actor


def _shot(**kwargs):
    duration = kwargs.pop("duration", 2.5)
    intent = {
        "scene_id": "konbini_night",
        "camera": {"landscape": "wide", "portrait": "wide"},
        "focus": "lin",
        "actors": [_idle_actor("lin")],
        "events": [],
    }
    intent.update(kwargs)
    return {"duration": duration, "pixel": intent}


class V1RegressionTests(unittest.TestCase):
    def test_v1_output_matches_snapshot_script(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            stage = build_pixel_stage(v1_manifest(root), root, library_dir=root / "nope", stage_path=root / "stage.json")
        self.assertEqual(stage["schema_version"], 1)
        self.assertEqual(stage["fps"], 24)
        self.assertEqual(stage["total_frames"], 132)
        self.assertEqual(stage["shots"][0]["id"], "S001")
        self.assertEqual(stage["shots"][0]["set_id"], "duty_station")
        self.assertEqual(stage["shots"][0]["start_frame"], 0)
        self.assertEqual(stage["shots"][0]["end_frame"], 60)
        self.assertEqual(stage["shots"][0]["actors"][0]["x_to"], 300.5)
        self.assertEqual([event["frame"] for event in stage["shots"][0]["events"]], [12, 45])
        self.assertEqual(stage["shots"][1]["start_frame"], 60)
        self.assertEqual(stage["shots"][1]["end_frame"], 132)
        self.assertEqual([event["op"] for event in stage["shots"][1]["events"]], ["prop_transfer", "prop_use"])
        self.assertEqual(stage["audio_tracks"][0]["file"], "audio/bed.wav")
        self.assertEqual(stage["audio_tracks"][0]["fade_out"], 5.5)
        self.assertEqual(stage["captions"][0]["text"], "第七层没有人。")
        self.assertEqual(stage["captions"][0]["end_frame"], 36)
        self.assertEqual(stage["captions"][1]["start_frame"], 36)
        self.assertNotIn("library", stage)
        self.assertNotIn("warnings", stage)


class V2CompilerTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name).resolve()
        self.library = _library(self.root)
        self.stage_path = self.root / "out" / "stage.json"
        self.stage_path.parent.mkdir()
        (self.root / "audio").mkdir()
        (self.root / "audio" / "bed.wav").write_bytes(b"RIFF")
        fake_build_character.calls = []

    def compile(self, doc, **kwargs):
        stderr = io.StringIO()
        with mock.patch("renderer.pixel_stage_v2.persona_char_id", fake_persona_char_id), \
             mock.patch("renderer.pixel_stage_v2.build_character", fake_build_character), \
             redirect_stderr(stderr):
            stage = compile_stage_v2(
                doc, self.root, library_dir=kwargs.get("library_dir", self.library),
                stage_path=kwargs.get("stage_path", self.stage_path),
            )
        return stage, stderr.getvalue()

    def test_rejects_v1_canvas_on_v2(self):
        doc = _base_doc()
        doc["width"], doc["height"] = 720, 1280
        doc["shots"] = [_shot()]
        with self.assertRaisesRegex(ValueError, "orientation, size, or frame rate"):
            self.compile(doc)

    def test_landscape_size_and_fps(self):
        doc = _base_doc()
        doc.update({"orientation": "landscape", "width": 1280, "height": 720})
        doc["shots"] = [_shot()]
        stage, _ = self.compile(doc)
        self.assertEqual(stage["schema_version"], 2)
        self.assertEqual(stage["fps"], 24)
        self.assertEqual(stage["total_frames"], 60)

    def test_assembles_pixel_library_and_generates_persona_once(self):
        doc = _base_doc()
        doc["pixel_cast"] = [
            {"id": "lin", "name": "林岚", "persona": dict(PERSONA)},
            {"id": "twin", "name": "分身", "persona": dict(PERSONA)},
            {"id": "boss", "name": "老板", "char_id": "office_boss"},
        ]
        doc["shots"] = [_shot(actors=[
            _idle_actor("lin"),
            {"id": "twin", "facing": -1, "action": "idle", "from": {"x": 40, "lane": "mid"}},
            {"id": "boss", "facing": 1, "action": "idle", "from": {"x": 240, "lane": "near"}},
        ])]
        stage, _ = self.compile(doc)
        lib = self.stage_path.parent / "pixel_library"
        self.assertTrue((lib / "scenes" / "konbini_night" / "scene.json").is_file())
        self.assertTrue((lib / "characters" / "office_boss" / "character.json").is_file())
        self.assertTrue((lib / "characters" / "p_generated1" / "character.json").is_file())
        self.assertTrue((lib / "props" / "cardboard_box" / "prop.json").is_file())
        self.assertTrue((lib / "fonts" / "default.ttf").is_file())
        self.assertEqual(len(fake_build_character.calls), 1)
        self.assertEqual(stage["cast"]["lin"]["char_id"], "p_generated1")
        self.assertEqual(stage["cast"]["twin"]["char_id"], "p_generated1")
        self.assertEqual(stage["library"], "pixel_library")
        self.assertEqual(stage["props"]["box"]["prop_id"], "cardboard_box")

    def test_anchor_lane_clamp_and_spacing(self):
        doc = _base_doc()
        doc["shots"] = [_shot(actors=[
            {"id": "lin", "facing": 1, "action": "idle", "from": {"anchor": "door"}},
            {"id": "boss", "facing": -1, "action": "idle", "from": {"x": 161, "lane": "far"}},
        ])]
        stage, _ = self.compile(doc)
        positions = [actor["tracks"][0]["from"] for actor in stage["shots"][0]["actors"]]
        self.assertEqual(positions[0][1], 204)
        self.assertEqual(positions[1][1], 204)
        self.assertGreaterEqual(abs(positions[0][0] - positions[1][0]), 18)
        self.assertTrue(all(16 <= pos[0] <= 304 for pos in positions))
        doc["shots"] = [_shot(actors=[_idle_actor("lin", **{"from": {"x": -40, "lane": "mid"}})])]
        stage, _ = self.compile(doc)
        self.assertEqual(stage["shots"][0]["actors"][0]["tracks"][0]["from"], [16, 222])

    def test_continuity_and_jump_warning(self):
        walk = {
            "id": "lin", "facing": 1, "action": "walk",
            "from": {"x": 50, "lane": "mid"}, "to": {"x": 140, "lane": "mid"},
        }
        doc = _base_doc()
        doc["shots"] = [
            _shot(actors=[walk], camera={"landscape": "wide", "portrait": "wide"}),
            _shot(actors=[{"id": "lin", "facing": 1, "action": "idle"}], duration=1),
            _shot(actors=[{
                "id": "lin", "facing": 1, "action": "idle", "from": {"x": 300, "lane": "near"},
            }], duration=1),
        ]
        doc["shots"][1]["duration"] = 1
        doc["shots"][2]["duration"] = 1
        stage, err = self.compile(doc)
        first_end = stage["shots"][0]["actors"][0]["tracks"][-1]["to"]
        self.assertEqual(stage["shots"][1]["actors"][0]["tracks"][0]["from"], first_end)
        self.assertTrue(any("跳变" in item for item in stage["warnings"]))
        self.assertIn("跳变", err)

    def test_walk_then_idle_and_facing(self):
        doc = _base_doc()
        doc["shots"] = [_shot(
            duration=5,
            actors=[{
                "id": "lin", "facing": -1, "action": "walk",
                "from": {"x": 50, "lane": "mid"}, "to": {"x": 190, "lane": "mid"}, "then": "sit",
            }],
        )]
        stage, _ = self.compile(doc)
        tracks = stage["shots"][0]["actors"][0]["tracks"]
        self.assertEqual(len(tracks), 2)
        self.assertEqual(tracks[0]["action"], "walk")
        self.assertEqual(tracks[0]["facing"], 1)
        self.assertEqual(tracks[1]["action"], "sit")
        dist = math.hypot(tracks[0]["to"][0] - tracks[0]["from"][0], tracks[0]["to"][1] - tracks[0]["from"][1])
        frames = tracks[0]["end_frame"] - tracks[0]["start_frame"]
        expected = 4 * 8 * frames / 24
        self.assertLessEqual(abs(dist - expected) / expected, 0.25)
        self.assertEqual(tracks[0]["start_frame"], 0)
        self.assertEqual(tracks[1]["end_frame"], 120)
        self.assertEqual(tracks[1]["from"], tracks[0]["to"])

    def test_walk_speedup_and_truncation(self):
        doc = _base_doc()
        doc["shots"] = [_shot(
            duration=5,
            actors=[{
                "id": "lin", "facing": 1, "action": "walk",
                "from": {"x": 16, "lane": "mid"}, "to": {"x": 186, "lane": "mid"},
            }],
        )]
        stage, _ = self.compile(doc)
        tracks = stage["shots"][0]["actors"][0]["tracks"]
        self.assertEqual(len(tracks), 1)
        self.assertEqual(tracks[0]["to"][0], 186)
        dist = tracks[0]["to"][0] - tracks[0]["from"][0]
        expected = 32 * 120 / 24
        self.assertLessEqual(abs(dist - expected) / expected, 0.25)

        doc["shots"] = [_shot(
            duration=5,
            actors=[{
                "id": "lin", "facing": 1, "action": "walk",
                "from": {"x": 16, "lane": "mid"}, "to": {"x": 304, "lane": "mid"},
            }],
        )]
        stage, err = self.compile(doc)
        tracks = stage["shots"][0]["actors"][0]["tracks"]
        dist = abs(tracks[0]["to"][0] - tracks[0]["from"][0])
        self.assertLess(dist, 288)
        expected = 32 * 120 / 24
        self.assertLessEqual(abs(dist - expected) / expected, 0.25)
        self.assertTrue(any("截短" in item for item in stage["warnings"]))
        self.assertIn("截短", err)

    def test_optional_and_required_actions(self):
        doc = _base_doc()
        doc["shots"] = [_shot(actors=[_idle_actor("lin", action="wave")])]
        stage, err = self.compile(doc)
        self.assertEqual(stage["shots"][0]["actors"][0]["tracks"][0]["action"], "idle")
        self.assertTrue(any("wave" in item for item in stage["warnings"]))
        self.assertIn("wave", err)

        _write_character(self.library, "office_boss", omit=("sit",))
        doc["pixel_cast"] = [{"id": "boss", "char_id": "office_boss"}]
        doc["pixel_props"] = []
        doc["shots"] = [_shot(focus="boss", actors=[{
            "id": "boss", "facing": 1, "action": "sit", "from": {"anchor": "curb"},
        }])]
        with self.assertRaisesRegex(ValueError, "必备动作 sit"):
            self.compile(doc)

    def test_run_falls_back_to_walk(self):
        doc = _base_doc()
        doc["shots"] = [_shot(duration=4, actors=[{
            "id": "lin", "facing": 1, "action": "run",
            "from": {"x": 40, "lane": "near"}, "to": {"x": 100, "lane": "near"},
        }])]
        stage, err = self.compile(doc)
        self.assertEqual(stage["shots"][0]["actors"][0]["tracks"][0]["action"], "walk")
        self.assertTrue(any("run" in item for item in stage["warnings"]))
        left = {"id": "lin", "facing": 1, "action": "walk",
                "from": {"x": 180, "lane": "mid"}, "to": {"x": 40, "lane": "mid"}}
        doc["shots"] = [_shot(duration=5, actors=[left])]
        stage, _ = self.compile(doc)
        self.assertEqual(stage["shots"][0]["actors"][0]["tracks"][0]["facing"], -1)

    def test_camera_wide_and_close(self):
        doc = _base_doc()
        doc["shots"] = [_shot(
            camera={"landscape": "wide", "portrait": "wide"},
            actors=[_idle_actor("lin", **{"from": {"x": 160, "lane": "far"}})],
        )]
        stage, _ = self.compile(doc)
        cam = stage["shots"][0]["camera"]
        self.assertEqual(cam["landscape"], {"zoom": 1, "x": 0, "y": 80})
        self.assertEqual(cam["portrait"]["zoom"], 1)
        self.assertEqual(cam["portrait"]["x"], 70)

        doc["shots"] = [_shot(
            camera={"landscape": "wide", "portrait": "wide"},
            actors=[{
                "id": "lin", "facing": 1, "action": "walk",
                "from": {"x": 30, "lane": "mid"}, "to": {"x": 250, "lane": "mid"},
            }],
            duration=5,
        )]
        stage, _ = self.compile(doc)
        portrait = stage["shots"][0]["camera"]["portrait"]
        self.assertEqual(portrait["zoom"], 1)
        self.assertIn("follow", portrait)

        doc["shots"] = [_shot(
            camera={"landscape": "close", "portrait": "close"},
            actors=[_idle_actor("lin", **{"from": {"x": 160, "lane": "far"}})],
        )]
        stage, _ = self.compile(doc)
        close_l = stage["shots"][0]["camera"]["landscape"]
        close_p = stage["shots"][0]["camera"]["portrait"]
        self.assertEqual(close_l["zoom"], 2)
        self.assertEqual(close_p["zoom"], 2)
        self.assertEqual(close_l["x"], 80)
        self.assertEqual(close_l["y"], 129)
        self.assertEqual(close_p["x"], 115)
        self.assertEqual(close_p["y"], 94)
        self.assertGreaterEqual(close_l["x"], 0)
        self.assertLessEqual(close_l["x"] + 160, 320)
        self.assertLessEqual(close_p["y"] + 160, 320)

    def test_directed_camera_preserves_cast_and_composes_each_aspect(self):
        doc = _base_doc()
        doc["shots"] = [_shot(
            camera={
                "landscape": {"framing": "medium", "focus": "lin", "motion": "locked", "lead": 0.2},
                "portrait": {"framing": "insert", "focus": "prop:box", "lift": 0.125},
            },
            actors=[
                _idle_actor("lin", **{"from": {"x": 160, "lane": "far"}}),
                _idle_actor("boss", **{"from": {"x": 240, "lane": "far"}}),
            ],
        )]
        stage, _ = self.compile(doc)
        shot = stage["shots"][0]
        self.assertEqual([actor["id"] for actor in shot["actors"]], ["lin", "boss"])
        self.assertEqual(shot["camera"]["landscape"]["zoom"], 2)
        self.assertEqual(shot["camera"]["landscape"]["x"], 48)
        self.assertNotIn("follow", shot["camera"]["landscape"])
        self.assertEqual(shot["camera"]["portrait"]["zoom"], 4)
        self.assertEqual(shot["camera"]["portrait"]["prop_focus"], "box")
        self.assertEqual(shot["camera"]["portrait"]["focus_offset"], [0, -10])
        doc["shots"][0]["pixel"]["camera"]["portrait"]["focus"] = "prop:missing"
        with self.assertRaisesRegex(ValueError, "missing"):
            self.compile(doc)

    def test_scale_defaults_to_one_and_is_copied_onto_tracks(self):
        doc = _base_doc()
        doc["shots"] = [_shot(duration=4, actors=[
            {
                "id": "lin", "scale": 2, "facing": 1, "action": "walk", "then": "idle",
                "from": {"x": 40, "lane": "near"}, "to": {"x": 120, "lane": "near"},
            },
            _idle_actor("boss", **{"from": {"x": 200, "lane": "far"}}),
        ])]
        stage, _ = self.compile(doc)
        tracks = stage["shots"][0]["actors"][0]["tracks"]
        self.assertEqual(len(tracks), 2)
        self.assertTrue(all(track["scale"] == 2 for track in tracks))
        boss = next(actor for actor in stage["shots"][0]["actors"] if actor["id"] == "boss")
        self.assertEqual(boss["tracks"][0]["scale"], 1)
        actor = doc["shots"][0]["pixel"]["actors"][0]
        for bad in (0, 3, True, 2.0):
            actor["scale"] = bad
            with self.assertRaisesRegex(ValueError, "scale"):
                self.compile(doc)

    def test_wide_master_clamps_camera_inside_scene(self):
        _write_scene(self.library, "field", {"size": [640, 320], "walk_x": [16, 620]})
        doc = _base_doc()
        doc["shots"] = [_shot(
            scene_id="field",
            focus="lin",
            camera={"landscape": "close", "portrait": "wide"},
            actors=[_idle_actor("lin", **{"from": {"x": 500, "lane": "far"}})],
        )]
        stage, _ = self.compile(doc)
        camera = stage["shots"][0]["camera"]
        self.assertEqual(camera["landscape"], {"zoom": 2, "x": 420, "y": 129})
        self.assertEqual(camera["portrait"], {"zoom": 1, "x": 410, "y": 0})
        self.assertLessEqual(camera["landscape"]["x"] + 160, 640)
        self.assertLessEqual(camera["portrait"]["x"] + 180, 640)

    def test_prop_errors_include_shot_index(self):
        doc = _base_doc()
        doc["pixel_props"] = [{"id": "box", "prop_id": "cardboard_box", "holder": "lin"}]
        doc["shots"] = [_shot(events=[{"at": 0.1, "op": "prop_give", "prop": "box", "to": "boss"}])]
        with self.assertRaisesRegex(ValueError, r"镜头 1：.*接收者不在本镜"):
            self.compile(doc)

        doc["shots"] = [_shot(actors=[
            _idle_actor("lin"), _idle_actor("boss", **{"from": {"x": 80, "lane": "near"}}),
        ], events=[{"at": 0.1, "op": "prop_take", "prop": "box", "actor": "boss"}])]
        with self.assertRaisesRegex(ValueError, r"镜头 1：.*不在本场景地面"):
            self.compile(doc)

        doc["pixel_props"] = [{"id": "box", "prop_id": "cardboard_box",
                               "scene_id": "konbini_night", "pos": {"x": 100, "lane": "near"}}]
        doc["shots"] = [_shot(events=[{"at": 0.2, "op": "prop_place", "prop": "box", "pos": {"x": 120, "lane": "near"}}])]
        with self.assertRaisesRegex(ValueError, r"镜头 1：放置者未持有"):
            self.compile(doc)

    def test_prop_flow_scene_state_and_cards(self):
        doc = _base_doc()
        doc["pixel_props"] = [{"id": "box", "prop_id": "cardboard_box", "holder": "lin"}]
        doc["shots"] = [
            _shot(events=[
                {"at": 0.4, "op": "prop_place", "prop": "box", "pos": {"x": 206, "lane": "near"}},
                {"at": 0.5, "op": "prop_state", "prop": "box", "state": "open"},
                {"at": 0.6, "op": "scene_state", "target": "door", "state": "open"},
                {"at": 0.8, "op": "card", "kind": "phone", "title": "人事部", "text": "请于今日办理离职", "seconds": 3},
                {"at": 0.9, "op": "effect", "kind": "flicker", "seconds": 2, "anchor": "door"},
            ]),
            _shot(duration=2, actors=[
                _idle_actor("lin"),
                {"id": "boss", "facing": -1, "action": "idle", "from": {"x": 80, "lane": "near"}},
            ], events=[
                {"at": 0.2, "op": "prop_take", "prop": "box", "actor": "boss"},
                {"at": 0.5, "op": "prop_give", "prop": "box", "to": "lin"},
            ]),
        ]
        stage, _ = self.compile(doc)
        first = stage["shots"][0]
        self.assertEqual(first["scene_state"]["door"], "closed")
        self.assertEqual(first["props"][0]["holder"], "lin")
        ops = [event["op"] for event in first["events"]]
        self.assertEqual(ops, ["prop_place", "prop_state", "scene_state", "card", "effect"])
        place = first["events"][0]
        self.assertEqual(place["at"], [206, 240])
        self.assertEqual(first["events"][3]["frames"], 72)
        self.assertEqual(first["events"][4]["frames"], 48)
        self.assertEqual(first["events"][4]["rect"][0], 160 - 16)
        frames = [event["frame"] for event in first["events"]]
        self.assertEqual(frames, sorted(frames))
        self.assertTrue(all(first["start_frame"] <= f < first["end_frame"] for f in frames))
        second = stage["shots"][1]
        self.assertEqual(second["scene_state"]["door"], "open")
        self.assertEqual(second["props"][0]["at"], [206, 240])
        self.assertEqual(second["events"][0]["op"], "prop_take")
        self.assertEqual(second["events"][1]["op"], "prop_give")

    def test_audio_and_captions_match_v1_rules(self):
        (self.root / "episode.srt").write_text(
            "1\n00:00:00,000 --> 00:00:01,500\n那天晚上很冷。\n",
            encoding="utf-8",
        )
        doc = _base_doc()
        doc["subtitle"] = {"file": "episode.srt"}
        doc["audio_tracks"] = [{"file": "audio/bed.wav", "volume": 0.4, "loop": True, "fade_in": 1, "fade_out": 99}]
        doc["shots"] = [_shot(duration=2.5)]
        stage, _ = self.compile(doc)
        self.assertEqual(stage["audio_tracks"][0]["file"], "audio/bed.wav")
        self.assertEqual(stage["audio_tracks"][0]["fade_out"], 2.5)
        self.assertEqual(stage["captions"][0]["text"], "那天晚上很冷。")
        self.assertEqual(stage["captions"][0]["end_frame"], 36)

    def test_foley_starts_on_the_authored_frame_in_the_second_shot(self):
        import wave

        doc = _base_doc()
        doc["shots"] = [_shot(duration=1.25), _shot(duration=2, sound=[
            {"at": .25, "cue": "recorder_button"}
        ])]
        stage, _ = self.compile(doc)
        self.assertEqual(len(stage["audio_tracks"]), 1)
        track = stage["audio_tracks"][0]
        self.assertEqual(track["start_ms"], 0)
        with wave.open(str(self.root / track["file"]), "rb") as stem:
            onset = round(1.75 * stem.getframerate())
            self.assertEqual(stem.readframes(onset), bytes(onset * 2))
            self.assertTrue(any(stem.readframes(16)))

        doc["shots"][1]["pixel"]["sound"][0]["at"] = 1
        with self.assertRaisesRegex(ValueError, r"shot 2 pixel.sound at"):
            self.compile(doc)

    def test_beat_tracks_keep_authored_cut_points_and_carry_arrival(self):
        doc = _base_doc()
        walking = _idle_actor("lin", **{"from": {"x": 48, "lane": "near"}}, beats=[
            {"at": 0, "action": "walk", "to": {"x": 60, "lane": "near"}},
            {"at": 0.25, "action": "react", "dir": "front"},
            {"at": 0.5, "action": "reach", "facing": -1},
        ])
        doc["shots"] = [_shot(actors=[walking]), _shot(actors=[{"id": "lin", "action": "idle"}])]
        stage, _ = self.compile(doc)
        tracks = stage["shots"][0]["actors"][0]["tracks"]
        self.assertEqual([(t["start_frame"], t["end_frame"], t["action"]) for t in tracks], [
            (0, 9, "walk"), (9, 15, "idle"), (15, 30, "react"), (30, 60, "reach"),
        ])
        self.assertEqual([t["dir"] for t in tracks], ["side", "side", "front", "front"])
        self.assertEqual(tracks[-1]["facing"], -1)
        self.assertEqual(stage["shots"][1]["actors"][0]["tracks"][0]["from"], [60, 240])

    def test_invalid_authored_beats_report_shot_actor_and_beat(self):
        doc = _base_doc()
        for beats, error in [
            ([{"at": 0, "action": "sad"}], "missing action 'sad'"),
            ([{"at": 0, "action": "idle"}, {"at": 0.001, "action": "react"}], "leave at least one frame"),
            ([{"at": 0, "action": "walk", "to": {"x": 280, "lane": "near"}},
              {"at": 0.05, "action": "react"}], "cannot reach its destination"),
        ]:
            with self.subTest(beats=beats):
                doc["shots"] = [_shot(actors=[_idle_actor("lin", beats=beats)])]
                with self.assertRaisesRegex(ValueError, f"shot 1: actor lin beat [12].*{error}"):
                    self.compile(doc)

    def test_build_pixel_stage_routes_v2(self):
        doc = _base_doc()
        doc["shots"] = [_shot()]
        with mock.patch("renderer.pixel_stage_v2.persona_char_id", fake_persona_char_id), \
             mock.patch("renderer.pixel_stage_v2.build_character", fake_build_character):
            stage = build_pixel_stage(doc, self.root, self.library, self.stage_path)
        self.assertEqual(stage["schema_version"], 2)

    def test_drive_shot_copies_vehicle_and_loops_engine_to_shot_end(self):
        vehicle = self.library / "vehicles" / "jdm_coupe"
        vehicle.mkdir(parents=True)
        (vehicle / "vehicle.json").write_text(json.dumps({
            "vehicle_id": "jdm_coupe", "mode": "car_fpv", "horizon_y": 72,
        }), encoding="utf-8")
        (vehicle / "cockpit.png").write_bytes(b"png")
        sfx = self.library / "sfx"
        sfx.mkdir()
        (sfx / "jdm_turbo_loop.wav").write_bytes(b"RIFF")
        (sfx / "wiper_loop.wav").write_bytes(b"RIFF")
        doc = _base_doc()
        doc["pixel_props"] = []
        doc["shots"] = [_shot(actors=[], events=[], focus="drive", drive={
            "vehicle_id": "jdm_coupe", "mode": "car_fpv", "road_env": "urban_night", "speed": 8.5,
        })]
        stage, _stderr = self.compile(doc)
        shot = stage["shots"][0]
        self.assertEqual(shot["actors"], [])
        self.assertEqual(shot["props"], [])
        self.assertEqual(shot["drive_fpv"]["vehicle_id"], "jdm_coupe")
        self.assertEqual(shot["drive_fpv"]["mode"], "car_fpv")
        self.assertEqual(shot["drive_fpv"]["road_env"], "urban_night")
        self.assertEqual(shot["camera"]["landscape"], {"zoom": 1, "x": 0, "y": 120})
        self.assertEqual(shot["camera"]["portrait"]["zoom"], 1)
        library = self.stage_path.parent / "pixel_library"
        self.assertTrue((library / "vehicles" / "jdm_coupe" / "cockpit.png").is_file())
        scene = json.loads((library / "scenes" / shot["scene_id"] / "scene.json").read_text(encoding="utf-8"))
        self.assertEqual(scene["drive_fpv"]["vehicle_id"], "jdm_coupe")
        engine = next(track for track in stage["audio_tracks"] if track["file"].endswith("jdm_turbo_loop.wav"))
        wiper = next(track for track in stage["audio_tracks"] if track["file"].endswith("wiper_loop.wav"))
        self.assertEqual(engine["end_ms"], round(shot["end_frame"] * 1000 / 24))
        self.assertEqual(wiper["end_ms"], engine["end_ms"])
        self.assertTrue(engine["loop"] and wiper["loop"])
        self.assertTrue((library / "sfx" / "jdm_turbo_loop.wav").is_file())

        moto = self.library / "vehicles" / "sport_moto"
        moto.mkdir()
        (moto / "vehicle.json").write_text(json.dumps({
            "vehicle_id": "sport_moto", "mode": "moto_fpv", "horizon_y": 68,
        }), encoding="utf-8")
        doc["shots"] = [_shot(actors=[], events=[], drive={"vehicle_id": "sport_moto", "mode": "moto_fpv"})]
        stage, stderr = self.compile(doc)
        self.assertIn("moto_sport_loop.wav", stderr)
        self.assertEqual(stage["shots"][0]["drive_fpv"]["mode"], "moto_fpv")
        self.assertFalse(any(track["file"].endswith("moto_sport_loop.wav") for track in stage["audio_tracks"]))

    def test_attacks_call_combat_choreo_and_copy_weapon_variants(self):
        variant = self.library / "characters" / "office_boss" / "variants" / "cardboard_box.png"
        variant.parent.mkdir(parents=True)
        variant.write_bytes(b"png")
        doc = _base_doc()
        doc["shots"] = [_shot(
            focus="lin",
            actors=[
                {"id": "lin", "facing": 1, "action": "idle", "from": {"x": 40, "lane": "near"}},
                {"id": "boss", "facing": -1, "action": "idle", "from": {"x": 240, "lane": "near"}},
            ],
            attacks=[{"at": 0.1, "kind": "gun", "attacker": "lin", "target": "boss", "weapon": "cardboard_box", "shots": 1}],
        )]
        stage, _stderr = self.compile(doc)
        shot = stage["shots"][0]
        kinds = [event.get("kind") for event in shot["events"] if event.get("op") == "effect"]
        self.assertIn("muzzle_flash", kinds)
        self.assertIn("hit_sparks", kinds)
        self.assertTrue(any(item.get("holder") == "lin" for item in shot["props"]))
        self.assertTrue(any(item.get("holder") == "boss" for item in shot["props"]))
        copied = self.stage_path.parent / "pixel_library" / "characters" / "office_boss" / "variants" / "cardboard_box.png"
        self.assertTrue(copied.is_file())
        self.assertEqual(stage["props"]["cardboard_box_lin"]["prop_id"], "cardboard_box")

    def test_iso_establish_compiles_without_actors(self):
        _write_scene(self.library, "iso_vista", {
            "size": [640, 360],
            "lanes": {"far": 120, "mid": 200, "near": 290},
            "walk_x": [24, 616],
        })
        doc = _base_doc()
        doc["shots"] = [_shot(scene_id="iso_vista", actors=[], events=[], focus="vista")]
        stage, _stderr = self.compile(doc)
        shot = stage["shots"][0]
        self.assertEqual(shot["actors"], [])
        self.assertEqual(shot["scene_id"], "iso_vista")
        self.assertEqual(shot["camera"]["landscape"]["zoom"], 1)
        self.assertEqual(shot["camera"]["portrait"]["zoom"], 1)

    def test_a_prop_may_name_the_shots_it_is_in(self):
        # A car left at the end of a street is in every one of that street's shots otherwise,
        # and a wasteland with a car in every single shot is a wasteland with too many cars.
        from renderer.pixel_stage_v2 import _visible_props

        world = {
            "moto": {"state": "default", "scene_id": "apoc_ruined_street", "at": [300, 298],
                     "only_shots": {7, 9}},
            "suv": {"state": "default", "scene_id": "apoc_ruined_street", "at": [210, 298]},
        }
        street = "apoc_ruined_street"
        named = {item["id"] for item in _visible_props(world, street, set(), 7)}
        assert "moto" in named, "the shot that names the bike has it"
        elsewhere = {item["id"] for item in _visible_props(world, street, set(), 8)}
        assert "moto" not in elsewhere, "a shot that does not name it does not have it"
        assert "suv" in elsewhere, "a prop that names no shots is in the scene as it always was"

    def test_spatial_solver_live_import_when_the_module_exists(self):
        solver = Path(__file__).resolve().parents[1] / "godot_pixel" / "spatial_solver.py"
        if not solver.is_file():
            import pytest
            pytest.skip("spatial_solver.py is absent; live import test skipped")
        root = str(solver.parent)
        if root not in sys.path:
            sys.path.insert(0, root)
        from spatial_solver import clamp_tracks_against_obstacles
        tracks = {
            "a": [{
                "start_frame": 0, "end_frame": 12, "action": "walk", "dir": "side", "facing": 1,
                "from": [20, 240], "to": [80, 240],
            }],
            "b": [{
                "start_frame": 0, "end_frame": 12, "action": "walk", "dir": "side", "facing": -1,
                "from": [28, 240], "to": [88, 240],
            }],
        }
        clamped = clamp_tracks_against_obstacles(tracks)
        self.assertIn("a", clamped)
        self.assertIn("b", clamped)

    def test_strict_offline_qc_uses_decode_ok_without_a_vision_model(self):
        root = Path(__file__).resolve().parents[1] / "godot_pixel"
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        from qc.auto_qc import strict_offline_qc
        stage_dir = self.stage_path.parent
        stage = {
            "renderer": "godot_pixel", "schema_version": 2, "fps": 24, "total_frames": 24,
            "library": "pixel_library", "cast": {}, "props": {},
            "shots": [{
                "id": "S001", "start_frame": 0, "end_frame": 24, "scene_id": "konbini_night",
                "actors": [], "props": [], "events": [],
            }],
        }
        (stage_dir / "pixel_stage.json").write_text(json.dumps(stage), encoding="utf-8")
        (stage_dir / "pixel_library").mkdir(exist_ok=True)
        missing = strict_offline_qc(stage_dir, stage_dir / "qc.json")
        self.assertTrue(missing["ok"], missing)
        (stage_dir / "qc.json").write_text(json.dumps({"renderer": "godot_pixel", "frames": 24}), encoding="utf-8")
        without_decode = strict_offline_qc(stage_dir, stage_dir / "qc.json")
        self.assertTrue(without_decode["ok"], without_decode)
        (stage_dir / "qc.json").write_text(json.dumps({"decode_ok": False}), encoding="utf-8")
        failed = strict_offline_qc(stage_dir, stage_dir / "qc.json")
        self.assertFalse(failed["ok"])
        self.assertIn("decode_ok is false", failed["issues"])


if __name__ == "__main__":
    unittest.main()
