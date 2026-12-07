#!/usr/bin/env python3
"""World state, vehicle mount choreography, and causal combat outcomes."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "asset_pipeline") not in sys.path:
    sys.path.insert(0, str(ROOT / "asset_pipeline"))

from combat_choreo import compile_combat_beat
from qc.verify_combat_mechanics import verify_combat_stage
from qc_pixels import qc_prop
from spatial_solver import (
    build_vehicle_enter_tracks,
    build_vehicle_exit_tracks,
    clamp_tracks_against_obstacles,
    insert_action_transitions,
    melee_contact_x,
    resolve_vehicle_points,
)
from world_state import (
    ActorState,
    EnvironmentState,
    PropState,
    VehicleState,
    WorldState,
    validate_transition,
)


def _track(start, end, action, x0, x1, facing=1, y=200):
    return {
        "start_frame": start,
        "end_frame": end,
        "action": action,
        "dir": "side",
        "facing": facing,
        "from": [x0, y],
        "to": [x1, y],
    }


def _connected(tracks):
    assert tracks
    for prev, nxt in zip(tracks, tracks[1:]):
        assert prev["end_frame"] == nxt["start_frame"]
        assert prev["to"] == nxt["from"]
        assert prev["start_frame"] < prev["end_frame"]


def _yard_world():
    hero = ActorState("hero", "apoc_survivor", "yard", 120, 200, -1, injury="wounded", held_prop="rifle_1")
    suv = VehicleState(
        "suv", "offroad_suv", "yard", 240, 200, 1,
        door_state="open", occupants={"driver_left": "driver"},
    )
    driver = ActorState(
        "driver", "apoc_survivor", "yard", 240, 200, 1,
        posture="seated", vehicle_id="suv", seat_id="driver_left",
    )
    moto = VehicleState("moto", "sport_moto", "yard", 40, 200, 1)
    return WorldState(
        actors={"hero": hero, "driver": driver},
        vehicles={"suv": suv, "moto": moto},
        props={"rifle_1": PropState("assault_rifle", "rifle_1", owner_actor="hero", location_id="yard")},
        env={"yard": EnvironmentState("yard", time_of_day="dusk", weather="dust", weather_intensity=0.4)},
        frame=24,
    )


def test_world_state_roundtrip():
    state = _yard_world()
    restored = WorldState.from_dict(json.loads(json.dumps(state.to_dict())))
    assert restored.to_dict() == state.to_dict()
    assert restored.actors["hero"].held_prop == "rifle_1"
    assert restored.vehicles["suv"].occupants["driver_left"] == "driver"
    assert restored.vehicles["suv"].s_m == 0.0
    assert restored.env["yard"].weather == "dust"


def test_same_location_cut_carries_actor_and_vehicle():
    prev = _yard_world()
    spec = {
        "location_id": "yard",
        "end_frame": 48,
        "actors": [{
            "actor_id": "hero",
            "x": 0,
            "y": 0,
            "facing": 1,
            "injury": "healthy",
            "held_prop": None,
            "posture": "crouched",
        }],
        "vehicles": [{
            "vehicle_id": "suv",
            "x": 9,
            "y": 9,
            "door_state": "closed",
            "occupants": {},
        }],
    }
    nxt = prev.advance_shot(spec)
    hero = nxt.actors["hero"]
    assert (hero.x, hero.y, hero.facing) == (120, 200, -1)
    assert hero.injury == "wounded"
    assert hero.held_prop == "rifle_1"
    assert hero.posture == "crouched"
    suv = nxt.vehicles["suv"]
    assert (suv.x, suv.y, suv.door_state) == (240, 200, "open")
    assert suv.occupants == {"driver_left": "driver"}
    assert nxt.frame == 48


def test_tracks_commit_the_end_pose_on_a_same_location_cut():
    prev = _yard_world()
    nxt = prev.advance_shot({
        "location_id": "yard",
        "end_frame": 40,
        "actors": [{
            "actor_id": "hero",
            "tracks": [_track(24, 40, "walk", 120, 160, facing=1)],
        }],
    })
    assert (nxt.actors["hero"].x, nxt.actors["hero"].facing) == (160, 1)
    assert nxt.actors["hero"].injury == "wounded"


def test_dead_and_wounded_continuity():
    prev = _yard_world()
    prev.actors["driver"].injury = "dead"
    prev.actors["driver"].posture = "dead"
    spec = {
        "location_id": "yard",
        "actors": [
            {"actor_id": "hero", "injury": "healthy"},
            {"actor_id": "driver", "injury": "healthy", "posture": "standing"},
        ],
    }
    issues = validate_transition(prev, spec, [])
    assert any("hero" in item and "wounded" in item for item in issues)
    assert any("driver" in item and "stay dead" in item for item in issues)
    stuck = prev.advance_shot(spec)
    assert stuck.actors["hero"].injury == "wounded"
    assert stuck.actors["driver"].injury == "dead"
    assert stuck.actors["driver"].posture == "dead"

    healed = prev.advance_shot(spec, [{"kind": "heal", "actor_id": "hero"}])
    assert healed.actors["hero"].injury == "healthy"
    heal_issues = validate_transition(prev, spec, [{"kind": "heal", "actor_id": "hero"}])
    assert not any("hero" in item and "wounded" in item for item in heal_issues)
    assert healed.actors["driver"].injury == "dead"


def test_unique_prop_and_seat_claims_are_rejected():
    prev = _yard_world()
    prop_issues = validate_transition(prev, {
        "location_id": "yard",
        "actors": [
            {"actor_id": "hero", "held_prop": "rifle_1"},
            {"actor_id": "driver", "held_prop": "rifle_1"},
        ],
    }, [])
    assert any("rifle_1" in item and "hero" in item and "driver" in item for item in prop_issues)

    seat_issues = validate_transition(prev, {
        "location_id": "yard",
        "actors": [
            {"actor_id": "hero", "vehicle_id": "suv", "seat_id": "driver_left"},
            {"actor_id": "driver", "vehicle_id": "suv", "seat_id": "driver_left"},
        ],
    }, [])
    assert any("driver_left" in item for item in seat_issues)


def test_fpv_drive_requires_a_seated_driver_in_production():
    prev = _yard_world()
    # The wounded hero is on foot. The existing driver is already in the seat.
    standing = {
        "shot_type": "fpv_drive",
        "mode": "production",
        "location_id": "yard",
        "vehicle_id": "moto",
        "actors": [{"actor_id": "hero", "vehicle_id": "moto", "seat_id": "driver_left"}],
    }
    blocked = validate_transition(prev, standing, [])
    assert any("driver_left" in item for item in blocked)
    assert prev.advance_shot(standing).actors["hero"].seat_id is None

    entered = validate_transition(prev, standing, [{
        "kind": "vehicle_enter", "actor_id": "hero", "vehicle_id": "moto", "seat_id": "driver_left",
    }])
    assert not any("fpv_drive" in item for item in entered)
    seated = prev.advance_shot(standing, [{
        "kind": "vehicle_enter", "actor_id": "hero", "vehicle_id": "moto", "seat_id": "driver_left",
    }])
    assert seated.actors["hero"].seat_id == "driver_left"
    assert seated.vehicles["moto"].occupants["driver_left"] == "hero"

    reasoned = dict(standing)
    reasoned["transition_reason"] = "already at the wheel"
    assert not any("fpv_drive" in item for item in validate_transition(prev, reasoned, []))
    assert prev.advance_shot(reasoned).actors["hero"].seat_id == "driver_left"

    already = {
        "shot_type": "fpv_drive",
        "mode": "production",
        "location_id": "yard",
        "vehicle_id": "suv",
    }
    assert validate_transition(prev, already, []) == [] or not any(
        "fpv_drive" in item for item in validate_transition(prev, already, [])
    )

    demo = dict(standing)
    demo["mode"] = "demo"
    assert not any("fpv_drive" in item for item in validate_transition(prev, demo, []))


def test_suv_to_motorcycle_needs_an_exit_or_handoff():
    prev = _yard_world()
    spec = {
        "location_id": "yard",
        "actors": [{"actor_id": "driver", "vehicle_id": "moto", "seat_id": "saddle"}],
        "vehicles": [{"vehicle_id": "moto", "prop_id": "sport_moto"}],
    }
    blocked = validate_transition(prev, spec, [])
    assert any("motorcycle" in item and "driver" in item for item in blocked)
    assert prev.advance_shot(spec).actors["driver"].vehicle_id == "suv"

    handoff = [{"kind": "handoff", "actor_id": "driver", "vehicle_id": "moto", "seat_id": "saddle"}]
    assert not any("motorcycle" in item for item in validate_transition(prev, spec, handoff))
    moved = prev.advance_shot(spec, handoff)
    assert moved.actors["driver"].vehicle_id == "moto"
    assert moved.actors["driver"].seat_id == "saddle"
    assert "driver_left" not in moved.vehicles["suv"].occupants
    assert moved.vehicles["moto"].occupants["saddle"] == "driver"

    exited = [{"kind": "vehicle_exit", "actor_id": "driver", "vehicle_id": "suv"}]
    assert not any("motorcycle" in item for item in validate_transition(prev, spec, exited))


def test_insert_action_transitions_breaks_up_snaps_and_turns():
    original = [
        _track(0, 24, "walk", 0, 48, facing=1),
        _track(24, 48, "idle", 48, 48, facing=-1),
    ]
    snapshot = json.dumps(original)
    actions = {"walk", "idle", "walk_start", "walk_stop", "run_stop", "turn_side"}
    tracks = insert_action_transitions(original, actions)
    assert json.dumps(original) == snapshot
    names = [track["action"] for track in tracks]
    assert names[0] == "walk"
    assert "walk_stop" in names
    assert "turn_side" in names
    assert names[-1] == "idle"
    assert names.index("walk_stop") < names.index("turn_side") < names.index("idle")
    _connected(tracks)
    turn = next(track for track in tracks if track["action"] == "turn_side")
    assert turn["facing"] == -1
    assert turn["from"] == turn["to"]

    started = insert_action_transitions([
        _track(0, 12, "idle", 0, 0, facing=1),
        _track(12, 36, "run", 0, 40, facing=1),
    ], actions)
    start_names = [track["action"] for track in started]
    assert start_names[0] == "idle"
    assert "walk_start" in start_names
    assert start_names[-1] == "run"
    _connected(started)

    run_stop = insert_action_transitions([
        _track(0, 20, "run", 0, 30),
        _track(20, 40, "aim", 30, 30),
    ], actions)
    assert [track["action"] for track in run_stop].count("run_stop") == 1

    fallback = insert_action_transitions(original, {"walk", "idle"})
    assert "walk_stop" not in [track["action"] for track in fallback]
    assert "turn_side" not in [track["action"] for track in fallback]
    _connected(fallback)


def test_vehicle_enter_and_exit_are_frame_locked():
    meta = {"actions": {"walk": {"stride_px": 5, "fps": 8}}}
    entered = build_vehicle_enter_tracks(40, 220, 120, 90, 0, 48, "offroad_suv_side", "hero", meta)
    names = [track["action"] for track in entered["tracks"]]
    assert names == ["walk", "door_open", "car_enter", "vehicle_mount", "headlights_on"]
    _connected(entered["tracks"])
    assert entered["tracks"][0]["start_frame"] == 0
    assert entered["tracks"][-1]["end_frame"] == 48
    assert entered["tracks"][0]["from"] == [40, 220]
    assert entered["tracks"][0]["to"] == [90, 220]
    by_step = {}
    for event in entered["events"]:
        by_step.setdefault(event["step"], []).append(event)
    door_f = entered["tracks"][1]["start_frame"]
    mount_f = entered["tracks"][3]["start_frame"]
    light_f = entered["tracks"][4]["start_frame"]
    assert by_step["door_open"][0]["frame"] == door_f
    assert by_step["door_open"][0]["state"] == "door_open"
    assert by_step["car_enter"][0]["frame"] == entered["tracks"][2]["start_frame"]
    assert {event["state"] for event in by_step["vehicle_mount"] + by_step["door_close"]} == {"occupied"}
    assert by_step["vehicle_mount"][0]["frame"] == mount_f
    assert by_step["headlights_on"][0]["state"] == "headlights_on"
    assert by_step["headlights_on"][0]["frame"] == light_f

    exited = build_vehicle_exit_tracks(40, 220, 120, 90, 10, 50, "offroad_suv_side", "hero", meta)
    exit_names = [track["action"] for track in exited["tracks"]]
    assert exit_names == ["arrive", "door_open", "car_exit", "door_close", "walk"]
    _connected(exited["tracks"])
    assert exited["tracks"][0]["start_frame"] == 10
    assert exited["tracks"][-1]["end_frame"] == 50
    assert exited["tracks"][-1]["to"][0] == 40
    closed = next(event for event in exited["events"] if event["step"] == "door_close")
    assert closed["state"] == "default"
    assert closed["frame"] == exited["tracks"][3]["start_frame"]
    assert next(event["frame"] for event in exited["events"] if event["step"] == "door_open") == exited["tracks"][1]["start_frame"]
    assert next(event["step"] for event in exited["events"] if event["kind"] == "car_exit")


def test_vehicle_enter_and_exit_have_multiframe_beats_and_no_teleport():
    """Regression test for Stage 7 Visual Repair Plan P0:
    door_open / car_enter / vehicle_mount / car_exit / door_close must never be 1-frame teleports,
    car_enter/exit per-frame dx must stay smooth (<= 4.5 logical px/frame),
    and car_exit dismount must leave the parked vehicle at vehicle_x (never teleported onto door_x)."""
    meta = {
        "actions": {
            "walk": {"stride_px": 5, "fps": 8},
            "door_open": {"frames": 5, "fps": 8},
            "car_enter": {"frames": 5, "fps": 8},
            "car_exit": {"frames": 5, "fps": 8},
        }
    }
    entered = build_vehicle_enter_tracks(70, 286, 224, 188, 0, 144, "offroad_suv_side", "hero", meta)
    enter_lens = {t["action"]: t["end_frame"] - t["start_frame"] for t in entered["tracks"]}
    assert enter_lens["door_open"] >= 10
    assert enter_lens["car_enter"] >= 12
    assert enter_lens["vehicle_mount"] >= 8
    assert enter_lens["headlights_on"] >= 8
    car_enter_t = next(t for t in entered["tracks"] if t["action"] == "car_enter")
    enter_dx_per_frame = abs(car_enter_t["to"][0] - car_enter_t["from"][0]) / max(1, enter_lens["car_enter"])
    assert enter_dx_per_frame <= 4.5

    exited = build_vehicle_exit_tracks(128, 286, 224, 188, 0, 144, "offroad_suv_side", "hero", meta)
    exit_lens = {t["action"]: t["end_frame"] - t["start_frame"] for t in exited["tracks"]}
    assert exit_lens["arrive"] >= 8
    assert exit_lens["door_open"] >= 10
    assert exit_lens["car_exit"] >= 12
    assert exit_lens["door_close"] >= 8
    car_exit_t = next(t for t in exited["tracks"] if t["action"] == "car_exit")
    exit_dx_per_frame = abs(car_exit_t["to"][0] - car_exit_t["from"][0]) / max(1, exit_lens["car_exit"])
    assert exit_dx_per_frame <= 4.5
    dismount = next(ev for ev in exited["events"] if ev.get("op") == "vehicle_dismount")
    assert dismount["at"] == [224, 286]
    assert dismount["dismount_at"] == [188, 286]


def test_existing_spacing_helpers_stay_compatible():
    assert melee_contact_x(100, 180, 1, 36) == 144
    clamped = clamp_tracks_against_obstacles({
        "a": [_track(0, 20, "walk", 0, 80)],
        "b": [_track(0, 20, "idle", 70, 70)],
    })
    assert clamped["b"][0]["from"] == [70, 200]
    assert clamped["a"][-1]["action"] == "idle"
    assert clamped["a"][-1]["to"][0] < 70


def _duel(outcome=None, kind="gun", kill=False, **flags):
    attack = {
        "frame_offset": 8,
        "kind": kind,
        "attacker": "hero",
        "target": "raider",
        "shots": 1,
        "weapon": "rifle" if kind == "gun" else "saber",
        "kill": kill,
    }
    if outcome:
        attack["outcome"] = outcome
    attack.update(flags)
    beat = {
        "actors": [
            {"id": "hero", "char_id": "apoc_survivor", "x": 150 if kind == "melee" else 80, "y": 220, "facing": 1, "action": "aim"},
            {"id": "raider", "char_id": "apoc_raider", "x": 190 if kind == "melee" else 200, "y": 220, "facing": -1, "action": "aim"},
        ],
        "props": [
            {"id": "rifle", "prop_id": "assault_rifle", "holder": "hero"},
            {"id": "saber", "prop_id": "ming_saber", "holder": "raider"},
        ],
        "attacks": [attack],
    }
    cache = {}
    if flags.get("with_stagger"):
        cache = {"apoc_raider": {"actions": {"stagger": {"frames": 2}}}}
        attack.pop("with_stagger", None)
    return compile_combat_beat(beat, 0, 48, cache)


def _actor(actors, aid):
    return next(actor for actor in actors if actor["id"] == aid)


def _dx(track):
    return int(track["to"][0]) - int(track["from"][0])


def test_default_hit_stays_causal_and_records_injury():
    actors, _props, events, sfx = _duel()
    raider = _actor(actors, "raider")
    hit = next(track for track in raider["tracks"] if track["action"] == "hit")
    assert _dx(hit) >= 3
    muzzle = next(event for event in events if event["kind"] == "muzzle_flash")
    sparks = next(event for event in events if event["kind"] == "hit_sparks")
    assert 0 <= sparks["frame"] - muzzle["frame"] <= 2
    assert any(event["kind"] == "armor_chips" and event["frame"] == sparks["frame"] for event in events)
    assert raider["metadata"]["injury"] == "wounded"
    assert any(item["file"] == "hit_impact.wav" for item in sfx)

    killed, _props, kill_events, _sfx = _duel(kill=True)
    assert _actor(killed, "raider")["metadata"]["injury"] == "dead"
    assert any(track["action"] == "die" for track in _actor(killed, "raider")["tracks"])
    assert any(event["kind"] == "explosion" for event in kill_events)


def test_parry_dodge_and_miss_do_not_fake_a_hit():
    actors, _props, events, sfx = _duel("parry")
    raider = _actor(actors, "raider")
    hero = _actor(actors, "hero")
    assert not any(track["action"] == "hit" for track in raider["tracks"])
    assert not any(track["action"] == "die" for track in raider["tracks"])
    parry = next(track for track in raider["tracks"] if track["action"] == "parry")
    assert _dx(parry) == 4
    assert any(_dx(track) == -4 for track in hero["tracks"])
    spark = next(event for event in events if event["kind"] == "parry_sparks")
    assert spark["outcome"] == "parry"
    assert spark["target"] == "raider"
    assert any(event["kind"] == "hit_stop" and event["frames"] == 3 for event in events)
    assert any(event["kind"] == "screen_shake" for event in events)
    assert any(item["file"] == "blade_clash.wav" for item in sfx)
    assert "metadata" not in raider

    actors, _props, events, _sfx = _duel("dodge")
    raider = _actor(actors, "raider")
    dodge = next(track for track in raider["tracks"] if track["action"] == "dodge_back")
    assert _dx(dodge) == 8
    assert not any(track["action"] == "hit" for track in raider["tracks"])
    assert any(event["kind"] == "wall_ricochet" and event["outcome"] == "dodge" for event in events)
    assert not any(event["kind"] == "hit_flash" for event in events)

    actors, _props, events, _sfx = _duel("miss")
    raider = _actor(actors, "raider")
    assert not any(track["action"] in {"hit", "die", "dodge_back", "parry"} for track in raider["tracks"])
    assert any(event["kind"] == "muzzle_flash" for event in events)
    ricochet = next(event for event in events if event["kind"] == "wall_ricochet")
    assert ricochet["outcome"] == "miss"
    assert ricochet["rect"][0] > 200
    assert not any(event["kind"] == "hit_flash" for event in events)


def test_melee_parry_and_dodge_are_causal():
    actors, _props, events, sfx = _duel("parry", kind="melee")
    raider = _actor(actors, "raider")
    assert any(track["action"] == "parry" for track in raider["tracks"])
    assert not any(track["action"] == "hit" for track in raider["tracks"])
    assert any(event.get("kind") == "parry_sparks" for event in events)
    assert any(event.get("kind") == "slash_arc" for event in events)
    assert any(item["file"] == "blade_clash.wav" for item in sfx)

    actors, _props, events, sfx = _duel("dodge", kind="melee")
    dodge = next(track for track in _actor(actors, "raider")["tracks"] if track["action"] == "dodge_back")
    assert 6 <= abs(_dx(dodge)) <= 8
    assert not any(event.get("kind") == "hit_sparks" for event in events)
    assert any(item["file"] == "wind_ambience.wav" for item in sfx)

    _actors, _props, events, _sfx = _duel("miss", kind="melee")
    assert any(event.get("kind") == "slash_arc" for event in events)
    assert any(event.get("kind") == "wall_ricochet" and event.get("outcome") == "miss" for event in events)
    assert not any(event.get("kind") in {"hit_sparks", "hit_flash"} for event in events)


def test_alert_probe_and_stagger_when_requested():
    actors, _props, events, _sfx = _duel(alert_before=True, probe=True)
    hero = _actor(actors, "hero")
    names = [track["action"] for track in hero["tracks"]]
    assert "alert_idle" in names and "probe_step" in names
    assert names.index("alert_idle") < names.index("probe_step")
    assert any(event["kind"] == "alert_idle" for event in events)
    assert any(event["kind"] == "probe_step" for event in events)

    beat_actors = [
        {"id": "hero", "char_id": "apoc_survivor", "x": 80, "y": 220, "facing": 1, "action": "aim"},
        {"id": "raider", "char_id": "apoc_raider", "x": 200, "y": 220, "facing": -1, "action": "aim"},
    ]
    actors, _props, _events, _sfx = compile_combat_beat({
        "actors": beat_actors,
        "props": [{"id": "rifle", "prop_id": "assault_rifle", "holder": "hero"}],
        "attacks": [{"frame_offset": 8, "kind": "gun", "attacker": "hero", "target": "raider", "shots": 1}],
    }, 0, 48, {"apoc_raider": {"actions": {"stagger": {}}}})
    names = [track["action"] for track in _actor(actors, "raider")["tracks"]]
    assert "hit" in names and "stagger" in names
    assert names.index("hit") < names.index("stagger")


def test_verifier_rejects_a_false_hit_and_accepts_parry_sparks(tmp_path):
    actors, props, events, _sfx = _duel("parry")
    stage = {"library": "pixel_library", "cast": {}, "shots": [{
        "id": "parry_shot",
        "start_frame": 0,
        "end_frame": 48,
        "actors": actors,
        "props": props,
        "events": events,
    }]}
    report = verify_combat_stage(stage, tmp_path)
    assert report["ok"], report["issues"]
    assert report["muzzle_flashes"] == 1
    assert report["hit_tracks"] == 0

    events[0] = dict(events[0])
    # Force the defender onto a hit pose at the parry frame.
    frame = next(event["frame"] for event in events if event["kind"] == "parry_sparks")
    actors[1]["tracks"].append({
        "start_frame": frame, "end_frame": frame + 2, "action": "hit",
        "from": [200, 220], "to": [206, 220],
    })
    bad = verify_combat_stage(stage, tmp_path)
    assert any("false hit" in item for item in bad["issues"])

    clean_events = [event for event in events if event["kind"] != "parry_sparks"]
    stage["shots"][0]["events"] = clean_events
    missing = verify_combat_stage(stage, tmp_path)
    assert any("parry_sparks" in item for item in missing["issues"])


def test_side_vehicle_props_pass_qc():
    from vehicle_realism_spec import packed_prop_fields, side_layout
    for model_id in ("wasteland_compact_suv", "nissan_silvia_s15"):
        layout = side_layout(model_id)
        fields = packed_prop_fields(layout)
        folder = ROOT / "library" / "props" / layout["prop_id"]
        report = qc_prop(folder)
        assert report["ok"], report["issues"]
        meta = json.loads((folder / "prop.json").read_text(encoding="utf-8"))
        assert meta["role"] == "vehicle"
        assert meta["cell"] == fields["cell"]
        assert meta["foot"] == fields["foot"]
        assert meta["shadow_w"] == fields["shadow_w"]
        assert meta["seat_space"] == "cell"
        assert meta["seat"] == fields["seat"]
        assert meta["door_anchor"] == fields["door_anchor"]
        assert meta["door_anchor_role"] == "feet_beside_driver_door"
        assert meta["door_handle"]["role"] == "hand_on_handle"
        assert meta["door_handle"]["y"] != meta["stand_point"]["y"]
        assert meta["era"] == layout["era"]
        assert meta["world"] == layout["world"]
        assert set(meta["states"]) == {"default", "door_open", "occupied", "headlights_on"}
        assert (folder / "sheet.png").is_file()
        assert (folder / "source.json").is_file()


def test_same_depth_vehicle_ratio_and_stable_contacts():
    import numpy as np
    from PIL import Image
    from side_vehicle_draw import measure_sprite
    from vehicle_realism_spec import PERSON_HEIGHT_PX, design_height_ratio, ratio_error, side_layout
    for model_id in ("wasteland_compact_suv", "nissan_silvia_s15"):
        layout = side_layout(model_id)
        sheet = np.asarray(Image.open(ROOT / "library" / "props" / layout["prop_id"] / "sheet.png").convert("RGBA"))
        cell_h = layout["cell"][1]
        states = [measure_sprite(sheet[row * cell_h:(row + 1) * cell_h]) for row in range(4)]
        height_error = ratio_error(PERSON_HEIGHT_PX / states[0]["height"], design_height_ratio(model_id))
        length_error = ratio_error(states[0]["width"], layout["length_px"])
        assert len(states[0]["contacts"]) >= 2
        wheelbase = abs(states[0]["contacts"][1] - states[0]["contacts"][0])
        wheel_error = ratio_error(wheelbase, layout["wheelbase_px"])
        assert height_error <= 0.05, (model_id, height_error, states[0])
        assert length_error <= 0.05, (model_id, length_error, states[0])
        assert wheel_error <= 0.05, (model_id, wheel_error, states[0])
        for state in states:
            assert state["contacts"] == states[0]["contacts"]
            assert state["y0"] == states[0]["y0"]
            assert state["y1"] == states[0]["y1"]


def test_handle_projects_above_the_feet_stand():
    from vehicle_realism_spec import side_layout
    layout = side_layout("wasteland_compact_suv")
    anchors = {
        "foot": layout["foot"],
        "stand_point": layout["stand_point"],
        "seat": layout["seat"],
        "door_handle": layout["door_handle"],
    }
    stand_x, seat_x, handle_at = resolve_vehicle_points(176, 298, 152, anchors)
    assert stand_x == 176 - layout["foot"][0] + layout["stand_point"][0]
    assert stand_x != 152
    assert seat_x == 176 - layout["foot"][0] + layout["seat"][0]
    assert handle_at[1] != 298
    assert handle_at[0] != stand_x or handle_at[1] != 298
    stale_stand, stale_seat, stale_handle = resolve_vehicle_points(176, 298, 152, None)
    assert stale_stand == 152
    assert stale_seat == 152 + 24
    assert stale_handle is None


def test_sport_moto_side_matches_shared_scale():
    import numpy as np
    from PIL import Image
    from side_vehicle_draw import measure_sprite
    from vehicle_realism_spec import PERSON_HEIGHT_PX, design_height_ratio, moto_side_layout, ratio_error
    layout = moto_side_layout("honda_cbr600rr_2021")
    sheet = np.asarray(Image.open(ROOT / "library" / "props" / "sport_moto" / "sheet.png").convert("RGBA"))
    measured = measure_sprite(sheet)
    height_error = ratio_error(PERSON_HEIGHT_PX / measured["height"], design_height_ratio("honda_cbr600rr_2021"))
    length_error = ratio_error(measured["width"], layout["length_px"])
    assert len(measured["contacts"]) >= 2
    wheelbase = abs(measured["contacts"][-1] - measured["contacts"][0])
    wheel_error = ratio_error(wheelbase, layout["wheelbase_px"])
    assert height_error <= 0.05, (height_error, measured)
    assert length_error <= 0.05, (length_error, measured)
    assert wheel_error <= 0.05, (wheel_error, measured)
    assert measured["height"] == layout["height_px"]


def test_vehicle_compile_uses_packed_stand_not_stale_door_x():
    from story_grammar import _vehicle_bundle_for
    from vehicle_realism_spec import side_layout
    layout = side_layout("wasteland_compact_suv")
    directive = {
        "asset_id": "offroad_suv_side",
        "actor_x": 86,
        "door_x": 152,
        "vehicle_x": 176,
        "vehicle_prop_id": "suv",
        "vehicle_id": "suv",
    }
    meta = {"actions": {
        "walk": {"stride_px": 5, "fps": 8},
        "door_open": {"frames": 5, "fps": 8},
        "car_enter": {"frames": 5, "fps": 8},
    }}
    bundle = _vehicle_bundle_for("enter", directive, {"id": "hero", "x": 86}, 0, 144, 298, meta)
    expected = 176 - layout["foot"][0] + layout["stand_point"][0]
    assert bundle["tracks"][0]["to"][0] == expected
    door = next(event for event in bundle["events"] if event["step"] == "door_open")
    assert door["handle_at"][1] != 298
    enter = next(track for track in bundle["tracks"] if track["action"] == "car_enter")
    assert abs(enter["to"][0] - enter["from"][0]) / max(1, enter["end_frame"] - enter["start_frame"]) <= 4.5
