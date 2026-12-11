"""Unit tests for story grammar, pacing rules, drive_fpv validation, causal combat, and mechanical QC."""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from qc.verify_combat_mechanics import verify_combat_stage
from render_pixel_story import validate_stage_v2
from spatial_solver import pose_at_frame
from story_grammar import compile_story, enforce_pacing_rules, load_theme

ROOT = Path(__file__).resolve().parent
if str(ROOT / "asset_pipeline") not in sys.path:
    sys.path.insert(0, str(ROOT / "asset_pipeline"))

from pixelize import load_palette  # noqa: E402
from qc_pixels import qc_scene  # noqa: E402

WEAPON_ACTIONS = ("idle", "walk", "aim", "aim_rifle", "slash", "shoot_rifle")
BAKED_WEAPONS = (
    ("ming_soldier", "ming_saber"),
    ("qing_bannerman", "matchlock_gun"),
    ("apoc_survivor", "assault_rifle"),
    ("apoc_raider", "assault_rifle"),
)


def test_theme_packs_exist_and_valid():
    for tid in ("ming", "apocalypse"):
        theme = load_theme(tid)
        assert theme["theme_id"] == tid
        assert theme["scenes"]
        assert theme["characters"]
        assert theme["props"]


def test_pacing_rules_reject_bad_sequences():
    issues = enforce_pacing_rules([
        {"shot_type": "side_scroll_combat", "duration_s": 2.0},
    ])
    assert any("stillness" in msg for msg in issues)

    issues2 = enforce_pacing_rules([
        {"shot_type": "establish_wide", "duration_s": 5.0},
        {"shot_type": "establish_wide", "duration_s": 5.0},
        {"shot_type": "establish_wide", "duration_s": 5.0},
    ])
    assert any("repeated 3+" in msg for msg in issues2)

    issues3 = enforce_pacing_rules([
        {"shot_type": "establish_wide", "duration_s": 5.0},
        {"shot_type": "side_scroll_combat", "duration_s": 9.0},
    ])
    assert any("action duration" in msg for msg in issues3)


def test_compile_story_with_causal_combat_and_credits(tmp_path):
    spec = {
        "theme_id": "apocalypse",
        "cast": {
            "hero": {"char_id": "apoc_survivor"},
            "raider": {"char_id": "apoc_raider"},
        },
        "props": {
            "rifle": {"prop_id": "assault_rifle"},
            "enemy_rifle": {"prop_id": "assault_rifle"},
            "barrel": {"prop_id": "explosive_barrel"},
        },
        "beats": [
            {
                "shot_type": "establish_wide",
                "duration_s": 4.5,
                "scene_id": "apoc_highway_outpost",
                "actors": [{"id": "hero", "char_id": "apoc_survivor", "x": 100, "y": 268, "action": "idle", "facing": 1}],
                "props": [{"id": "rifle", "prop_id": "assault_rifle", "holder": "hero"}],
                "caption": "高架哨卡。",
            },
            {
                "shot_type": "side_scroll_combat",
                "duration_s": 3.5,
                "scene_id": "apoc_ruined_street",
                "actors": [
                    {"id": "hero", "char_id": "apoc_survivor", "x": 200, "y": 266, "action": "aim", "facing": 1},
                    {"id": "raider", "char_id": "apoc_raider", "x": 360, "y": 266, "action": "aim", "facing": -1},
                ],
                "props": [
                    {"id": "rifle", "prop_id": "assault_rifle", "holder": "hero"},
                    {"id": "enemy_rifle", "prop_id": "assault_rifle", "holder": "raider"},
                    {"id": "barrel", "prop_id": "explosive_barrel", "at": [340, 266]},
                ],
                "attacks": [
                    {"frame_offset": 10, "kind": "gun", "attacker": "hero", "target": "raider", "weapon": "rifle", "has_fire_state": True, "shots": 2, "interval": 8, "kill": True, "barrel": "barrel"},
                ],
            },
        ],
    }
    stage_path = compile_story(spec, tmp_path)
    assert stage_path.is_file()
    assert (tmp_path / "credits.txt").is_file()
    stage = json.loads(stage_path.read_text(encoding="utf-8"))
    validate_stage_v2(stage, tmp_path)
    combat_res = verify_combat_stage(stage, tmp_path)
    assert combat_res["ok"], combat_res["issues"]
    assert combat_res["muzzle_flashes"] >= 2
    assert combat_res["hit_tracks"] >= 2
    assert combat_res["die_tracks"] >= 1
    # Closing credits beat appended automatically
    assert any(
        ev.get("op") == "card" and "Credits" in ev.get("title", "")
        for ev in stage["shots"][-1]["events"]
    )


def test_two_people_who_pass_each_other_are_not_a_mistake():
    # Two people walking past each other change sides in the picture. The checker reads a change
    # of sides as a mistake, so the shot has to say that the change is the story.
    from spatial_solver import pairs_who_swap_sides

    actors = [
        {"id": "hero", "tracks": [{"start_frame": 0, "end_frame": 96, "action": "walk",
                                   "dir": "side", "facing": 1, "from": [120, 266], "to": [300, 266]}]},
        {"id": "raider", "tracks": [{"start_frame": 0, "end_frame": 96, "action": "walk",
                                    "dir": "side", "facing": -1, "from": [300, 266], "to": [120, 266]}]},
    ]
    shot = {"start_frame": 0, "end_frame": 96, "actors": actors}
    assert pairs_who_swap_sides(actors, shot) == [["hero", "raider"]]

    still = [
        {"id": "hero", "tracks": [{"start_frame": 0, "end_frame": 96, "action": "idle",
                                   "dir": "side", "facing": 1, "from": [120, 266], "to": [120, 266]}]},
        {"id": "raider", "tracks": [{"start_frame": 0, "end_frame": 96, "action": "idle",
                                    "dir": "side", "facing": -1, "from": [300, 266], "to": [300, 266]}]},
    ]
    still_shot = {"start_frame": 0, "end_frame": 96, "actors": still}
    assert pairs_who_swap_sides(still, still_shot) == [], "two people who stay where they are did not cross"


def test_a_pair_that_passes_each_other_is_not_a_mistake_in_the_checker():
    from spatial_solver import collect_spacing_issues

    shot = {
        "id": "beat_01_over_shoulder_back",
        "start_frame": 0,
        "end_frame": 96,
        "actors": [
            {"id": "hero", "tracks": [{"start_frame": 0, "end_frame": 96, "action": "walk",
                                       "dir": "side", "facing": 1, "from": [120, 266], "to": [300, 266]}]},
            {"id": "raider", "tracks": [{"start_frame": 0, "end_frame": 96, "action": "walk",
                                        "dir": "side", "facing": -1, "from": [300, 266], "to": [120, 266]}]},
        ],
    }
    without = collect_spacing_issues(shot)
    assert any(item["code"] == "x_order_flip" for item in without), "without the note it reads as a mistake"
    shot["crossings"] = [["hero", "raider"]]
    with_note = collect_spacing_issues(shot)
    assert not any(item["code"] == "x_order_flip" for item in with_note), "the note says the change is the story"


def test_drive_fpv_contract_forbids_external_actors(tmp_path):
    spec = {
        "theme_id": "apocalypse",
        "cast": {"hero": {"char_id": "apoc_survivor"}},
        "props": {},
        "beats": [
            {"shot_type": "establish_wide", "duration_s": 4.0, "scene_id": "apoc_highway_outpost",
             "actors": [{"id": "hero", "char_id": "apoc_survivor", "x": 100, "y": 268, "action": "idle", "facing": 1}]},
            {"shot_type": "fpv_drive", "duration_s": 3.0, "scene_id": "drive_fpv_test"},
        ],
    }
    sp = compile_story(spec, tmp_path)
    stage = json.loads(sp.read_text(encoding="utf-8"))
    validate_stage_v2(stage, tmp_path)
    stage["shots"][1]["actors"] = [{"id": "hero", "tracks": [
        {"start_frame": 96, "end_frame": 168, "action": "idle", "facing": 1, "from": [100, 268], "to": [100, 268]}
    ]}]
    with pytest.raises(ValueError, match="cockpit shot cannot draw external"):
        validate_stage_v2(stage, tmp_path)


def _track_actions(stage: dict) -> set[str]:
    return {
        track["action"]
        for shot in stage["shots"]
        for actor in shot.get("actors", [])
        for track in actor.get("tracks", [])
        if isinstance(track.get("action"), str)
    }


def test_stage6_ming_and_apocalypse_specs_compile(tmp_path):
    from make_stage6_short_films import apocalypse_story_spec, ming_story_spec

    specs = (
        ("ming", ming_story_spec(), tmp_path / "ming"),
        ("apoc", apocalypse_story_spec(), tmp_path / "apoc"),
    )
    compiled = {}
    for name, spec, dest in specs:
        stage_path = compile_story(spec, dest)
        stage = json.loads(stage_path.read_text(encoding="utf-8"))
        validate_stage_v2(stage, dest)
        combat = verify_combat_stage(stage, dest)
        assert combat["ok"], combat["issues"]
        actions = _track_actions(stage)
        assert "aim_rifle" in actions
        assert "shoot_rifle" in actions
        compiled[name] = stage

    ming_cast = {
        member.get("char_id")
        for member in compiled["ming"]["cast"].values()
        if isinstance(member, dict)
    }
    assert "qing_bannerman" in ming_cast


def _off_palette_count(rgba: np.ndarray, palette_path: Path) -> int:
    palette = load_palette(palette_path)
    opaque = rgba[..., 3] == 255
    if not opaque.any():
        return 0
    allowed = np.asarray(palette.colors, dtype=np.int16)
    rgb = rgba[opaque, :3].astype(np.int16)
    matched = (rgb[:, None, :] == allowed[None, :, :]).all(axis=2).any(axis=1)
    return int((~matched).sum())


def _weapon_cell_status(base_cell: np.ndarray, var_cell: np.ndarray) -> tuple[int, int]:
    """Return (opaque component count, detached weapon-pixel count)."""
    base_on = base_cell[..., 3] > 0
    var_on = var_cell[..., 3] > 0
    n_labels, _ = cv2.connectedComponents(var_on.astype(np.uint8), connectivity=8)
    diff = (var_cell[..., 3] > 0) & (base_cell[..., 3] == 0)
    if not diff.any():
        return n_labels - 1, 0
    union = (diff | base_on).astype(np.uint8)
    n_union, labels = cv2.connectedComponents(union, connectivity=8)
    detached = 0
    for label in range(1, n_union):
        component = labels == label
        if np.any(component & diff) and not np.any(component & base_on):
            detached += int(np.count_nonzero(component & diff))
    return n_labels - 1, detached


def test_baked_weapon_variants_connected_to_character():
    for char_id, prop_id in BAKED_WEAPONS:
        folder = ROOT / "library" / "characters" / char_id
        meta = json.loads((folder / "character.json").read_text(encoding="utf-8"))
        with Image.open(folder / "sheet.png") as sheet_im, Image.open(folder / "variants" / f"{prop_id}.png") as var_im:
            assert var_im.size == sheet_im.size
            sheet = np.asarray(sheet_im.convert("RGBA"))
            variant = np.asarray(var_im.convert("RGBA"))
        alpha = variant[..., 3]
        assert set(np.unique(alpha).tolist()) <= {0, 255}
        assert _off_palette_count(variant, folder / "palette.json") == 0
        cell_w, cell_h = (int(meta["cell"][0]), int(meta["cell"][1]))
        for action_name in WEAPON_ACTIONS:
            spec = meta["actions"][action_name]
            row = int(spec["directions"]["side"]["row"])
            for col in range(int(spec["frames"])):
                base_cell = sheet[row * cell_h:(row + 1) * cell_h, col * cell_w:(col + 1) * cell_w]
                var_cell = variant[row * cell_h:(row + 1) * cell_h, col * cell_w:(col + 1) * cell_w]
                assert base_cell.shape == (cell_h, cell_w, 4)
                components, detached = _weapon_cell_status(base_cell, var_cell)
                where = f"{char_id}/{prop_id} {action_name} side col {col}"
                assert components >= 1, f"{where} is empty"
                assert components == 1 or detached == 0, f"{where} has {components} components"
                assert detached == 0, f"{where} has {detached} floating weapon pixels"


def _round_half_away(value: float) -> int:
    if value >= 0.0:
        return int(math.floor(value + 0.5))
    return int(math.ceil(value - 0.5))


def _sample_route(waypoints: list, count: int = 100) -> list[tuple[int, int]]:
    """Arc-length samples matching iso_battlefield.gd, 100 points on t in [0, 0.9999)."""
    if len(waypoints) == 1:
        point = (int(waypoints[0][0]), int(waypoints[0][1]))
        return [point] * count
    lengths = []
    total = 0.0
    for start, end in zip(waypoints, waypoints[1:]):
        seg = math.hypot(float(end[0]) - float(start[0]), float(end[1]) - float(start[1]))
        lengths.append(seg)
        total += seg
    samples = []
    for index in range(count):
        target = min(max(index / count, 0.0), 0.9999) * max(1.0, total)
        acc = 0.0
        chosen = (int(waypoints[-1][0]), int(waypoints[-1][1]))
        for seg_index, seg in enumerate(lengths):
            if target <= acc + seg or seg_index == len(lengths) - 1:
                start, end = waypoints[seg_index], waypoints[seg_index + 1]
                u = min(1.0, max(0.0, (target - acc) / max(0.001, seg)))
                x = _round_half_away(float(start[0]) + (float(end[0]) - float(start[0])) * u)
                y = _round_half_away(float(start[1]) + (float(end[1]) - float(start[1])) * u)
                chosen = (x, y)
                break
            acc += seg
        samples.append(chosen)
    return samples


def test_iso_wasteland_routes_stay_on_road_mask():
    scene_dir = ROOT / "library" / "scenes" / "iso_wasteland_stronghold"
    report = qc_scene(scene_dir)
    assert report["ok"] == True, report["issues"]
    scene = json.loads((scene_dir / "scene.json").read_text(encoding="utf-8"))
    road = np.asarray(Image.open(scene_dir / "road_mask.png"))
    if road.ndim == 3:
        road = road[..., 0]
    height, width = road.shape
    routes = scene["iso_battlefield"]["routes"]
    assert routes
    for route in routes:
        samples = _sample_route(route["waypoints"], 100)
        assert len(samples) == 100
        hits = [
            (x, y)
            for x, y in samples
            if 0 <= x < width and 0 <= y < height and int(road[y, x]) > 0
        ]
        assert len(hits) == 100, f"{route.get('kind')} left the road"

    units = ROOT / "library" / "vehicles" / "iso_units"
    for name in ("tank_sheet.png", "humvee_sheet.png"):
        with Image.open(units / name) as sheet:
            assert sheet.size[0] % 6 == 0, (name, sheet.size)


def test_combat_rejects_back_turned_to_gun(tmp_path):
    spec = {
        "theme_id": "apocalypse",
        "cast": {"hero": {"char_id": "apoc_survivor"}, "raider": {"char_id": "apoc_raider"}},
        "props": {"rifle": {"prop_id": "assault_rifle"}},
        "beats": [
            {"shot_type": "establish_wide", "duration_s": 4.0, "scene_id": "apoc_highway_outpost",
             "actors": [{"id": "hero", "char_id": "apoc_survivor", "x": 100, "y": 298, "action": "idle", "facing": 1}]},
            {
                "shot_type": "side_scroll_combat", "duration_s": 3.0, "scene_id": "apoc_ruined_street",
                "actors": [
                    {"id": "hero", "char_id": "apoc_survivor", "x": 150, "facing": 1, "action": "aim"},
                    {"id": "raider", "char_id": "apoc_raider", "x": 310, "facing": 1, "action": "aim"},  # back turned!
                ],
                "props": [{"id": "rifle", "prop_id": "assault_rifle", "holder": "hero"}],
                "attacks": [{"frame_offset": 4, "kind": "gun", "attacker": "hero", "target": "raider", "weapon": "rifle", "shots": 1}],
            },
        ],
    }
    with pytest.raises(ValueError, match="back turned to gun"):
        compile_story(spec, tmp_path)


def _pose_x(tracks: list, frame: int) -> int:
    pose = pose_at_frame(tracks, frame)
    assert pose is not None
    return int(round(pose[0]))


def test_walker_stops_short_of_same_lane_actor(tmp_path):
    spec = {
        "theme_id": "ming",
        "cast": {
            "hero": {"char_id": "ming_soldier"},
            "raider": {"char_id": "qing_bannerman"},
        },
        "props": {},
        "beats": [{
            "shot_type": "standoff_dialogue",
            "duration_s": 5.5,
            "scene_id": "ming_street_night",
            "actors": [
                {"id": "hero", "char_id": "ming_soldier", "x": 140, "action": "walk", "facing": 1},
                {"id": "raider", "char_id": "qing_bannerman", "x": 360, "action": "aim_rifle", "facing": -1},
            ],
        }],
    }
    stage_path = compile_story(spec, tmp_path)
    stage = json.loads(stage_path.read_text(encoding="utf-8"))
    validate_stage_v2(stage, tmp_path)
    shot = stage["shots"][0]
    hero = next(actor for actor in shot["actors"] if actor["id"] == "hero")
    raider = next(actor for actor in shot["actors"] if actor["id"] == "raider")
    assert [track["action"] for track in hero["tracks"]][0] == "walk"
    assert hero["tracks"][-1]["action"] == "idle"
    for track in raider["tracks"]:
        assert track["from"][0] == track["to"][0] == 360
    min_sep = 10**9
    for frame in range(shot["start_frame"], shot["end_frame"] + 1):
        hero_x = _pose_x(hero["tracks"], frame)
        raider_x = _pose_x(raider["tracks"], frame)
        assert hero_x < raider_x
        min_sep = min(min_sep, raider_x - hero_x)
    assert min_sep >= 46


def test_melee_closes_before_slash(tmp_path):
    spec = {
        "theme_id": "ming",
        "cast": {
            "hero": {"char_id": "ming_soldier"},
            "raider": {"char_id": "qing_bannerman"},
        },
        "props": {
            "saber": {"prop_id": "ming_saber"},
            "enemy_gun": {"prop_id": "matchlock_gun"},
        },
        "beats": [
            {
                "shot_type": "establish_wide",
                "duration_s": 4.0,
                "scene_id": "ming_street_night",
                "actors": [{"id": "hero", "char_id": "ming_soldier", "x": 80, "action": "idle", "facing": 1}],
                "props": [{"id": "saber", "prop_id": "ming_saber", "holder": "hero"}],
            },
            {
                "shot_type": "melee_clash",
                "duration_s": 3.5,
                "scene_id": "ming_street_night",
                "actors": [
                    {"id": "hero", "char_id": "ming_soldier", "x": 150, "action": "aim", "facing": 1},
                    {"id": "raider", "char_id": "qing_bannerman", "x": 250, "action": "aim", "facing": -1},
                ],
                "props": [
                    {"id": "saber", "prop_id": "ming_saber", "holder": "hero"},
                    {"id": "enemy_gun", "prop_id": "matchlock_gun", "holder": "raider"},
                ],
                "attacks": [{
                    "frame_offset": 36,
                    "kind": "melee",
                    "attacker": "hero",
                    "target": "raider",
                    "weapon": "saber",
                    "kill": False,
                }],
            },
        ],
    }
    stage_path = compile_story(spec, tmp_path)
    stage = json.loads(stage_path.read_text(encoding="utf-8"))
    validate_stage_v2(stage, tmp_path)
    combat = verify_combat_stage(stage, tmp_path)
    assert combat["ok"], combat["issues"]
    shot = next(item for item in stage["shots"] if any(ev.get("kind") == "slash_arc" for ev in item["events"]))
    hero = next(actor for actor in shot["actors"] if actor["id"] == "hero")
    raider = next(actor for actor in shot["actors"] if actor["id"] == "raider")
    actions = [track["action"] for track in hero["tracks"]]
    assert "slash" in actions
    approach = "run" if "run" in actions else "walk"
    assert approach in actions
    assert actions.index(approach) < actions.index("slash")
    slash_ev = next(ev for ev in shot["events"] if ev.get("kind") == "slash_arc")
    hit_ev = next(
        ev for ev in shot["events"]
        if ev.get("kind") == "hit_sparks" and int(ev["frame"]) >= int(slash_ev["frame"])
    )
    for frame in (int(slash_ev["frame"]), int(hit_ev["frame"])):
        sep = abs(_pose_x(hero["tracks"], frame) - _pose_x(raider["tracks"], frame))
        assert 24 <= sep <= 42, (frame, sep)


def _mode_story_beats(*, trailing_narrative: bool) -> list[dict]:
    beats = [
        {
            "shot_type": "establish_wide",
            "duration_s": 4.0,
            "scene_id": "apoc_highway_outpost",
            "actors": [{"id": "hero", "char_id": "apoc_survivor", "x": 100, "action": "idle", "facing": 1}],
            "caption": "夜色很静。",
            "caption_kind": "narration",
        },
        {
            "shot_type": "standoff_dialogue",
            "duration_s": 4.0,
            "scene_id": "apoc_ruined_street",
            "actors": [{"id": "hero", "char_id": "apoc_survivor", "x": 140, "action": "idle", "facing": 1}],
            "caption": "debug: beat_01 FPS ±10°",
            "caption_kind": "debug",
        },
        {
            "shot_type": "iso_vista",
            "duration_s": 4.0,
            "scene_id": "iso_wasteland_stronghold",
            "actors": [],
            "props": [],
            "caption": "速度数字在原车屏幕里跳动，三窗全透。",
        },
        {
            "shot_type": "closeup_focus",
            "duration_s": 3.0,
            "scene_id": "apoc_highway_outpost",
            "actors": [{"id": "hero", "char_id": "apoc_survivor", "x": 160, "action": "idle", "facing": 1}],
            "caption": "原车方向盘由外道正后方追尾。",
            "caption_kind": "demo_note",
        },
        {
            "shot_type": "establish_wide",
            "duration_s": 4.0,
            "scene_id": "apoc_highway_outpost",
            "actors": [{"id": "hero", "char_id": "apoc_survivor", "x": 180, "action": "idle", "facing": 1}],
            "card": {"kind": "title", "title": "夜尽", "text": "第一章完", "frames": 48},
            "caption": "火种尚存。",
            "caption_kind": "dialogue",
            "chapter_end": True,
        },
    ]
    if trailing_narrative:
        beats.append({
            "shot_type": "standoff_dialogue",
            "duration_s": 4.0,
            "scene_id": "apoc_ruined_street",
            "actors": [{"id": "hero", "char_id": "apoc_survivor", "x": 200, "action": "idle", "facing": 1}],
            "caption": "这句不该出现在章末之后。",
        })
    return beats


def _mode_story_spec(*, trailing_narrative: bool) -> dict:
    return {
        "theme_id": "apocalypse",
        "cast": {"hero": {"char_id": "apoc_survivor"}},
        "props": {},
        "beats": _mode_story_beats(trailing_narrative=trailing_narrative),
    }


def test_chapter_end_rejects_narrative_and_allows_credits():
    head = {"shot_type": "establish_wide", "duration_s": 4.0}
    ending = {
        "shot_type": "establish_wide",
        "duration_s": 4.0,
        "chapter_end": True,
        "card": {"kind": "title", "title": "夜尽", "text": "第一章完"},
    }
    narrative = {"shot_type": "standoff_dialogue", "duration_s": 4.0}
    credits = {"shot_type": "standoff_dialogue", "duration_s": 4.0, "is_credits": True}
    blocked = enforce_pacing_rules([head, ending, narrative], strict_chapter_end=True)
    assert any("chapter_end" in item for item in blocked)
    allowed = enforce_pacing_rules([head, ending, credits], strict_chapter_end=True)
    assert not any("chapter_end" in item for item in allowed)
    implied = dict(ending)
    implied["chapter_end"] = False
    implied_block = enforce_pacing_rules([head, implied, narrative], strict_chapter_end=True)
    assert any("chapter_end" in item for item in implied_block)
    demo = enforce_pacing_rules([head, ending, narrative], strict_chapter_end=False)
    assert not any("chapter_end" in item for item in demo)


def test_production_compile_strips_demo_captions_and_closes_on_credits(tmp_path):
    stage_path = compile_story(_mode_story_spec(trailing_narrative=False), tmp_path, mode="production")
    stage = json.loads(stage_path.read_text(encoding="utf-8"))
    validate_stage_v2(stage, tmp_path)
    texts = [cue["text"] for cue in stage["captions"]]
    assert "夜色很静。" in texts
    assert "火种尚存。" in texts
    assert any("感谢观看" in text for text in texts)
    assert not any("debug:" in text or "FPS" in text or "速度数字" in text or "原车方向盘" in text for text in texts)
    assert stage["output_mode"] == "production"
    ending = next(shot for shot in stage["shots"] if shot["chapter_end"])
    assert stage["chapter_end_frame"] == ending["end_frame"]
    assert stage["shots"][-1]["is_credits"] is True
    assert stage["shots"][-1]["start_frame"] == ending["end_frame"]
    assert all(
        shot["is_credits"] or shot["start_frame"] < ending["end_frame"]
        for shot in stage["shots"]
    )


def test_demo_and_debug_keep_notes_and_may_continue_after_chapter_end(tmp_path):
    spec = _mode_story_spec(trailing_narrative=True)
    for mode in ("demo", "debug"):
        dest = tmp_path / mode
        stage_path = compile_story(spec, dest, mode=mode)
        stage = json.loads(stage_path.read_text(encoding="utf-8"))
        validate_stage_v2(stage, dest)
        texts = [cue["text"] for cue in stage["captions"]]
        assert any(text.startswith("debug:") for text in texts)
        assert any("速度数字在原车屏幕" in text for text in texts)
        assert any("原车方向盘" in text for text in texts)
        assert any("这句不该出现在章末之后" in text for text in texts)
        assert stage["output_mode"] == mode
        with pytest.raises(ValueError, match="chapter_end"):
            validate_stage_v2(stage, dest, output_mode="production")


def test_production_compile_rejects_narrative_after_chapter_end(tmp_path):
    with pytest.raises(ValueError, match="chapter_end"):
        compile_story(_mode_story_spec(trailing_narrative=True), tmp_path, mode="production")


def test_stage6_specs_end_on_chapter_and_drop_ming_barrel():
    from make_stage6_short_films import apocalypse_story_spec, ming_story_spec

    ming = ming_story_spec()
    assert "explosive_barrel" not in json.dumps(ming, ensure_ascii=False)
    assert ming["beats"][-1]["chapter_end"] is True
    assert "第一章完" in ming["beats"][-1]["card"]["text"]
    apocalypse = apocalypse_story_spec()
    assert apocalypse["beats"][-1]["chapter_end"] is True
    blob = json.dumps(apocalypse, ensure_ascii=False)
    assert "速度数字在原车屏幕" not in blob
    assert "引擎嘶吼，废土公路在视野中急速铺开！" in blob


def test_strict_director_flags_filler_and_accepts_closeup_plate():
    from story_grammar import SHOT_TYPES

    assert "closeup_plate" in SHOT_TYPES
    filler = enforce_pacing_rules([
        {"shot_type": "establish_wide", "duration_s": 4.0, "actors": [{"id": "hero", "action": "idle"}]},
    ], strict_director=True)
    assert any("intentional_hold" in item for item in filler)
    held = enforce_pacing_rules([
        {
            "shot_type": "establish_wide",
            "duration_s": 4.0,
            "intentional_hold": True,
            "actors": [{"id": "hero", "action": "walk"}],
        },
    ], strict_director=True)
    assert not any("intentional_hold" in item for item in held)
    plate = enforce_pacing_rules([
        {
            "shot_type": "closeup_plate",
            "duration_s": 3.0,
            "narrative_role": "reaction_closeup",
            "closeup_plate": "ming_soldier_eyes",
            "caption": "眼神先到。",
        },
    ], strict_director=True)
    assert not any("unknown shot_type" in item or "filler" in item for item in plate)
    long_exchange = enforce_pacing_rules([
        {"shot_type": "establish_wide", "duration_s": 4.0, "caption": "先站住。"},
        {
            "shot_type": "side_scroll_combat",
            "duration_s": 7.0,
            "narrative_role": "action_exchange",
            "caption": "这一刀有来有回。",
        },
    ])
    assert not any("action duration" in item for item in long_exchange)


def test_stage7_m1_fixtures_keep_exact_frames_and_world_handoff(tmp_path):
    from make_stage7_m1_verify import APOC_FRAMES, MING_FRAMES, apoc_28s_spec, ming_26s_spec

    specs = (
        (ming_26s_spec(), MING_FRAMES, tmp_path / "ming"),
        (apoc_28s_spec(), APOC_FRAMES, tmp_path / "apoc"),
    )
    for spec, frames, dest in specs:
        stage = json.loads(compile_story(spec, dest).read_text(encoding="utf-8"))
        validate_stage_v2(stage, dest)
        assert stage["total_frames"] == frames
        assert stage["chapter_end_frame"] == frames
        assert stage["shots"][-1]["chapter_end"] is True
        assert stage["shots"][-1].get("is_credits") is not True
        previous = None
        for shot in stage["shots"]:
            assert "input_world_snapshot" in shot and "exit_world_snapshot" in shot
            if previous is not None:
                assert shot["input_world_snapshot"] == previous["exit_world_snapshot"]
            previous = shot
    apoc = json.loads((tmp_path / "apoc" / "stage.json").read_text(encoding="utf-8"))
    hero = [shot["exit_world_snapshot"]["actors"]["hero"] for shot in apoc["shots"]]
    assert all(actor["held_prop"] == "rifle" for actor in hero)
    assert hero[1]["seat_id"] == "driver_left"
    assert hero[2]["seat_id"] == "driver_left"
    assert hero[3]["seat_id"] in (None, "")
    enter_actions = [track["action"] for track in apoc["shots"][1]["actors"][0]["tracks"]]
    exit_actions = [track["action"] for track in apoc["shots"][3]["actors"][0]["tracks"]]
    assert len(enter_actions) == 5
    assert len(exit_actions) == 5
    ming = json.loads((tmp_path / "ming" / "stage.json").read_text(encoding="utf-8"))
    assert ming["shots"][2]["closeup_plate"] == "ming_soldier_eyes"
    assert ming["shots"][-1]["exit_world_snapshot"]["actors"]["hero"]["injury"] == "wounded"
    assert ming["shots"][-1]["exit_world_snapshot"]["actors"]["hero"]["held_prop"] == "saber"


def test_era_gate_blocks_production_only(tmp_path, monkeypatch):
    import types

    from render_pixel_story import apply_era_gate

    fake = types.ModuleType("asset_era_gate")

    def validate_stage_assets(story_spec, theme_id, library, mode="production"):
        assert theme_id == "apocalypse"
        assert mode in {"production", "demo", "debug"}
        return ["blocked prop"]

    fake.validate_stage_assets = validate_stage_assets
    monkeypatch.setitem(sys.modules, "asset_era_gate", fake)
    with pytest.raises(ValueError, match="Era asset"):
        apply_era_gate({"theme_id": "apocalypse"}, "apocalypse", ROOT / "library", "production")
    apply_era_gate({"theme_id": "apocalypse"}, "apocalypse", ROOT / "library", "demo")
    spec = {
        "theme_id": "apocalypse",
        "cast": {"hero": {"char_id": "apoc_survivor"}},
        "props": {},
        "beats": [{
            "shot_type": "establish_wide",
            "duration_s": 4.0,
            "scene_id": "apoc_highway_outpost",
            "actors": [{"id": "hero", "char_id": "apoc_survivor", "x": 100, "action": "idle", "facing": 1}],
            "caption": "哨卡还在。",
        }],
    }
    with pytest.raises(ValueError, match="Era asset"):
        compile_story(spec, tmp_path, mode="production")


def test_a_car_out_of_frame_is_not_in_the_picture():
    # A car left at the side of the street is in every one of that street's shots otherwise, and
    # a wasteland with a car in every single shot is a wasteland with too many cars. The camera
    # decides what is in the picture: what the frame does not reach is not there.
    from screenplay import Director, Place, Shot

    director = Director.__new__(Director)
    scene = Place("apoc_ruined_street")
    scene.car = {"owner": "lead", "asset": "wasteland_suv_side", "x": 100}
    director.place = scene
    shot = Shot("calm", "tense", scene)
    shot.camera = ("fixed", 400)          # the frame reaches from 400 to 720
    assert not director._in_frame(shot, 100), "a car the camera never reaches is not in the picture"
    shot.camera = ("fixed", 60)           # the frame reaches from 60 to 380
    assert director._in_frame(shot, 100), "a car the camera reaches is in the picture"


def test_two_people_who_change_sides_are_found_in_the_final_tracks():
    # The detector asks the checker the same question, on the same tracks, with the same rules.
    from spatial_solver import collect_spacing_issues, pairs_who_swap_sides

    actors = [
        {"id": "lead", "tracks": [{"start_frame": 0, "end_frame": 96, "action": "walk",
                                   "dir": "side", "facing": 1, "from": [120, 266], "to": [300, 266]}]},
        {"id": "role2", "tracks": [{"start_frame": 0, "end_frame": 96, "action": "walk",
                                    "dir": "side", "facing": -1, "from": [300, 266], "to": [120, 266]}]},
    ]
    shot = {"id": "beat_05", "start_frame": 0, "end_frame": 96, "actors": actors}
    assert pairs_who_swap_sides(actors, shot) == [["lead", "role2"]]
    assert any(item["code"] == "x_order_flip" for item in collect_spacing_issues(shot))
    shot["crossings"] = pairs_who_swap_sides(actors, shot)
    assert not any(item["code"] == "x_order_flip" for item in collect_spacing_issues(shot))


def test_what_the_script_puts_in_the_street_is_part_of_the_set():
    # A brazier, a barricade, a barrel that is about to go off: the set is in the picture even
    # where the camera does not reach it. Only what merely stands there is left to the camera.
    from screenplay import Director, Place, Shot

    director = Director.__new__(Director)
    scene = Place("ming_city_wall_rain")
    scene.car = {"owner": "lead", "asset": "wasteland_suv_side", "x": 100}
    scene.things = {"bar": {"asset": "ming_gate_bar", "x": 300, "state": "default"}}
    director.place = scene
    shot = Shot("calm", "tense", scene)
    shot.camera = ("fixed", 400)          # the frame reaches from 400 to 720
    director._dress(shot)
    listed = {prop["id"] for prop in shot.props}
    assert "bar" in listed, "the set is in the picture even where the camera does not reach it"
    assert "car" not in listed, "a car the camera never reaches is not in the picture"


def test_a_scene_lasts_the_share_of_the_film_it_was_given():
    # A shot is only as long as its words need it to be otherwise, and a film of four scenes is
    # five minutes when it was meant to be ten. The scene's share is divided between its shots.
    import json as _json

    from screenplay import Director

    play = _json.loads((ROOT / "test_fixtures" / "screenplays" / "apocalypse_ch1.json").read_text(encoding="utf-8"))
    plain = Director(play)
    plain.stage()
    plain_seconds = sum(shot.frames for shot in plain.shots) / 24

    budgeted = _json.loads(_json.dumps(play))
    budgeted["target_seconds"] = 600
    for sequence in budgeted["sequences"]:
        sequence["scene_seconds"] = 600 / len(budgeted["sequences"])
    timed = Director(budgeted)
    timed.stage()
    timed_seconds = sum(shot.frames for shot in timed.shots) / 24

    assert timed_seconds > plain_seconds, "the film was not made the length it was planned for"
    # A shot cannot hold the camera for longer than nine seconds, so a film with too few shots
    # cannot reach the length it was planned for: it has to be given more shots instead.
    assert timed_seconds <= 600 * 1.15, f"the film is {timed_seconds:.0f}s of the 600s planned"
    # The share of the film a scene is given is divided between its shots, and no shot is given
    # more than nine seconds of it: a shot that has more to say than that keeps what it needs.
    assert all(timed._frames_of(sequence, index) <= 9 * 24
               for index, sequence in enumerate(budgeted["sequences"]))


def test_a_film_without_a_length_is_left_alone():
    import json as _json

    from screenplay import Director

    play = _json.loads((ROOT / "test_fixtures" / "screenplays" / "apocalypse_ch1.json").read_text(encoding="utf-8"))
    director = Director(play)
    director.stage()
    assert director._budgeted() is False
    assert director._frames_of(play["sequences"][0]) == 0


def test_a_shot_is_not_left_standing_still_after_it_has_spoken():
    # The share of the film was divided evenly between the shots of a scene, so a shot with two
    # words to say stood still for three seconds after it had said them. The share is now
    # divided in the proportion of what the shots had to say.
    import json as _json

    from screenplay import Director

    play = _json.loads((ROOT / "test_fixtures" / "screenplays" / "apocalypse_ch1.json").read_text(encoding="utf-8"))
    budgeted = _json.loads(_json.dumps(play))
    budgeted["target_seconds"] = 600
    for sequence in budgeted["sequences"]:
        sequence["scene_seconds"] = 600 / len(budgeted["sequences"])

    director = Director(budgeted)
    director._stage_pass()
    natural = [shot.frames for shot in director.shots]
    director.shots = []
    director.vistas = 0
    director._shot_floors = director._spread(natural)
    director._stage_pass()
    spoken = [shot for shot in director.shots if shot.lines]

    for shot, frames in zip(director.shots, natural):
        idle = (shot.frames - frames) / 24
        assert idle <= 1.5, f"a shot stands still for {idle:.1f}s after it has spoken"
