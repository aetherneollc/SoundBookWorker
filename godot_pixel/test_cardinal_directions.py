"""Depth-aware front and back views on a screenplay timeline."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import qc_staging_physics  # noqa: E402
import screenplay  # noqa: E402

LIBRARY = ROOT / "library"


def _sheet(*actions: str, front: int = 3, side: int = 1, back: int = 2) -> screenplay.Role:
    """A character document whose front and back rows are not the side row."""
    doc = {"actions": {}, "cell": [64, 96]}
    for name in actions:
        doc["actions"][name] = {
            "frames": 4,
            "fps": 8,
            "directions": {
                "front": {"row": front},
                "side": {"row": side},
                "back": {"row": back},
            },
        }
    role = screenplay.Role.__new__(screenplay.Role)
    role.doc = doc
    role.actions = doc["actions"]
    role.wounds = []
    role.char_id = "sheet"
    role.id = "hero"
    return role


def _legacy(*actions: str) -> screenplay.Role:
    return _sheet(*actions, front=1, side=1, back=1)


def _play(beats: list[dict]) -> dict:
    return {
        "screenplay_version": 1,
        "title": "朝向",
        "theme": "urban",
        "language": "zh",
        "music": "none",
        "cast": {"lin": {"char": "lin_mo", "name": "林默"}},
        "sequences": [{"type": "scene", "place": "urban_konbini_night", "beats": beats}],
    }


def _patch_rows(monkeypatch, *, distinct: bool) -> None:
    original = screenplay._read

    def wrapped(path: Path):
        doc = original(path)
        if not (isinstance(doc, dict) and path.name == "character.json" and doc.get("char_id") == "lin_mo"):
            return doc
        copied = json.loads(json.dumps(doc))
        for spec in (copied.get("actions") or {}).values():
            if not isinstance(spec, dict):
                continue
            directions = spec.get("directions")
            if not isinstance(directions, dict):
                continue
            side = directions.get("side") if isinstance(directions.get("side"), dict) else {}
            try:
                side_row = int(side.get("row") or 0)
            except (TypeError, ValueError):
                side_row = 0
            for name, delta in (("front", 80), ("back", 160)):
                view = dict(side)
                view["row"] = side_row if not distinct else side_row + delta
                directions[name] = view
            spec["directions"] = directions
        return copied

    monkeypatch.setattr(screenplay, "_read", wrapped)


def _staged(play: dict) -> screenplay.Director:
    """Stage without merging still shots, so each beat keeps the view it asked for."""
    director = screenplay.Director(play)
    spoken = director.collect_lines()
    screenplay.voice_lines.speak(spoken, language=str(play.get("language", "zh")), engine="none")
    director._stage_pass()
    return director


def test_walking_up_the_picture_uses_back():
    role = _sheet("walk")
    assert role.has_distinct_dir("walk", "back") is True
    line = screenplay.Timeline(role, 100, 296, 1, None)
    line._add("walk", 24, to_x=116, to_y=240)
    track = line.tracks[0]
    assert track["to"][1] - track["from"][1] == -56
    assert track["to"][0] - track["from"][0] == 16
    assert track["dir"] == "back"
    assert line.dir == "back"


def test_walking_toward_the_camera_uses_front():
    role = _sheet("walk")
    line = screenplay.Timeline(role, 140, 200, 1, None)
    line._add("walk", 20, to_x=140, to_y=248)
    track = line.tracks[0]
    assert track["to"][1] - track["from"][1] == 48
    assert track["to"][0] == track["from"][0]
    assert track["dir"] == "front"
    assert line.dir == "front"


def test_walking_sideways_stays_in_profile():
    role = _sheet("walk")
    line = screenplay.Timeline(role, 100, 240, -1, None)
    line._add("walk", 16, to_x=180, to_y=240)
    track = line.tracks[0]
    assert track["to"][0] - track["from"][0] == 80
    assert track["to"][1] == track["from"][1]
    assert track["dir"] == "side"


def test_explicit_facing_front_and_back_beats(monkeypatch):
    _patch_rows(monkeypatch, distinct=True)
    director = _staged(_play([
        {"do": "present", "who": "lin", "at": 0.45, "facing": "front"},
        {"do": "hold", "facing": "front", "text": "他转过身来。"},
        {"do": "say", "who": "lin", "facing": "back", "line": "我背过身去。"},
    ]))
    hold, said = director.shots
    assert {track["dir"] for track in hold.actors["lin"].tracks} == {"front"}
    assert {track["dir"] for track in said.actors["lin"].tracks} == {"back"}


def test_legacy_sheet_falls_back_to_side_when_rows_match():
    role = _legacy("walk", "idle")
    assert role.has_distinct_dir("walk", "back") is False
    assert role.has_distinct_dir("walk", "front") is False
    assert role.has_distinct_dir("walk", "side") is True
    line = screenplay.Timeline(role, 100, 296, 1, None, dir_name="back")
    line._add("walk", 24, to_x=116, to_y=240)
    line.hold("idle", 8)
    assert line.tracks[0]["dir"] == "side"
    assert line.tracks[1]["dir"] == "side"
    line._add("walk", 12, to_x=140, to_y=248, dir="front")
    assert line.tracks[-1]["dir"] == "side"


def test_posed_prop_without_a_distinct_grip_row_stays_in_profile():
    role = _sheet("walk")
    role.char_id = "lin_mo"
    role.doc["grip_anchors"] = {
        "grip_chest": {"walk": {"side": [[30, 40], [31, 40]], "front": [[28, 40], [28, 41]]}},
    }
    # Back anchors are missing, and the real grip sheet has no separate back row for this fake index.
    assert role.has_distinct_dir("walk", "back", "phone_handset") is False
    line = screenplay.Timeline(role, 100, 296, 1, "phone_handset")
    line._add("walk", 24, to_x=116, to_y=240)
    assert line.tracks[0]["dir"] == "side"


def test_corridor_entry_walks_up_in_back_when_the_sheet_has_it(tmp_path, monkeypatch):
    _patch_rows(monkeypatch, distinct=True)
    play = _play([])
    play["sequences"] = [{
        "type": "scene",
        "place": "corridor_office",
        "beats": [{
            "do": "enter",
            "who": "lin",
            "from": "left",
            "to": 0.55,
            "facing": "back",
            "pace": "walk",
            "text": "他沿走廊地板走上去。",
        }],
    }]
    director = _staged(play)
    timeline = director.shots[0].actors["lin"]
    climbed = [track for track in timeline.tracks if track["to"][1] < track["from"][1]]
    assert climbed
    assert all(track["dir"] == "back" for track in climbed)
    assert timeline.tracks[-1]["dir"] == "back"


def test_urban_corridor_stays_clear_of_the_walls_and_each_other():
    play = json.loads((ROOT / "screenplays" / "urban_pilot_ep1.json").read_text(encoding="utf-8"))
    play["music"] = "none"
    play["sequences"] = [seq for seq in play["sequences"] if seq.get("place") == "corridor_office"]
    director = _staged(play)
    stage = {"fps": 24, "library": "library", "shots": []}
    for shot in director.shots:
        stage["shots"].append({
            "id": f"beat_{shot.beat_index}",
            "scene_id": "corridor_office",
            "start_frame": 0,
            "end_frame": shot.frames,
            "actors": [{"id": role_id, "tracks": timeline.tracks} for role_id, timeline in shot.actors.items()],
            "props": list(shot.props),
        })
    report = qc_staging_physics.audit_stage_physics(stage, LIBRARY)
    assert report["ok"] is True, report["errors"]
    enters = [shot for shot in director.shots if shot.beat_do == "enter"]
    assert len(enters) == 2
    for shot in enters:
        who = next(role_id for role_id, timeline in shot.actors.items()
                   if any(track["to"][1] < track["from"][1] - 8 for track in timeline.tracks))
        climbed = [track for track in shot.actors[who].tracks if track["to"][1] < track["from"][1] - 8]
        assert climbed
        # Real sheets still share one row per action, so the walk stays in profile
        # until front and back are drawn apart. The feet still climb the floor.
        assert climbed[0]["from"][1] - climbed[0]["to"][1] >= 40
    draw = next(shot for shot in director.shots if shot.beat_do == "draw_blade")
    feet = {role_id: (timeline.x, timeline.y) for role_id, timeline in draw.actors.items()}
    assert abs(feet["daoist"][0] - feet["linmo"][0]) >= 58
    assert abs(feet["daoist"][1] - feet["linmo"][1]) > 14
    for x, _y in feet.values():
        assert x >= 108 and x <= 212
        # The plant occupies x 108-130. Lin Mo may overlap it in x when his lane
        # is deeper than the plant's base. Physics QC already passed above.


def test_turn_resets_front_and_back_to_side():
    """Facing left or right is profile, even after a walk toward or away from the camera."""
    role = _sheet("idle", "walk")
    line = screenplay.Timeline(role, 140, 200, -1, None)
    line._add("walk", 20, to_x=140, to_y=248)
    assert line.tracks[0]["dir"] == "front"
    assert line.dir == "front"
    line.turn(1)
    assert line.facing == 1
    assert line.dir == "side"
    line.hold("idle", 8)
    assert line.tracks[-1]["dir"] == "side"
    line._add("walk", 16, to_x=140, to_y=160)
    assert line.dir == "back"
    line.turn(-1)
    assert line.facing == -1
    assert line.dir == "side"
    line.hold("idle", 6)
    assert line.tracks[-1]["dir"] == "side"


def test_konbini_beat_07_lane_bypass_stays_in_side_profile():
    """Tao's run-in around Lin Mo (filmed as beat_07) is a street sidestep, not a stare at the camera.

    The step from the far lane back to the near lane is a few pixels of depth. On an open
    street that must stay ``side``, and the turn that faces the clerk must not leave ``dir``
    stuck on ``front`` for the shots that follow.
    """
    play = json.loads((ROOT / "screenplays" / "urban_pilot_ep1.json").read_text(encoding="utf-8"))
    play["music"] = "none"
    play["sequences"] = [seq for seq in play["sequences"] if seq.get("place") == "urban_konbini_night"]
    director = _staged(play)
    assert director.shots[7].beat_do == "enter"
    tao = director.shots[7].actors["daoist"]
    drops = [track for track in tao.tracks if track["to"][1] - track["from"][1] >= 8]
    assert drops
    assert all(track["dir"] == "side" for track in drops)
    assert tao.dir == "side"
    for shot in director.shots:
        for role_id, timeline in shot.actors.items():
            bad = [(track["from"], track["to"], track["dir"]) for track in timeline.tracks
                   if track["dir"] in {"front", "back"}]
            assert not bad, (shot.beat_index, shot.beat_do, role_id, bad)
