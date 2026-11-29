#!/usr/bin/env python3
"""M7.17 30-second, nine-shot cinematic sci-fi remake.

The picture tells the story.  Dialogue stays empty.  ``--compile-only`` writes
the M7.9 IR and ``stage3d.json``.  ``--render`` runs Godot, builds the
soundtrack with ``renderer.m7.sound_director``, masters it through
``renderer/mux.py --loudnorm``, writes the nine-shot contact sheet, and hands
the result to the three-tier QC orchestrator.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from renderer.m7.director_ir import compile_script, load_episode

DEFAULT_WORK = ROOT / "outputs" / "cinematic_demo" / "sample_30s"
# UAL walk-clip stride measured on Lin Lan (natural_walk_speed). Cruise speed of a
# ramped path equals this when duration = distance / speed + ramp.
NATURAL_WALK_MPS = 1.01
WALK_RAMP_S = 0.40
# Handoff pair stands inside 0.85–0.95 m, facing each other.
# The inserting actor stands inside 0.55–0.65 m of the chest socket.
HANDOFF_GAP_M = 0.90
SOCKET_STANDOFF_M = 0.55
SOCKET_HEIGHT_M = 1.20


def _walk_duration(distance_m: float, ramp_s: float = WALK_RAMP_S) -> float:
    """Seconds whose ramped cruise speed is exactly ``NATURAL_WALK_MPS``."""
    return round(float(distance_m) / NATURAL_WALK_MPS + float(ramp_s), 3)


def _xz_len(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _xyz(x: float, z: float) -> list[float]:
    return [round(float(x), 3), 0.0, round(float(z), 3)]


# containment_console in set_designer._build_anomaly_bay: center, full size, yaw.
_CONSOLE_CENTER = (3.8, 1.55)
_CONSOLE_HALF = (0.95, 0.45)
_CONSOLE_YAW_DEG = -35.0
_CONSOLE_TOP_Y = 1.05
# Close enough for a standing arm to take the module off the near lip.
_CONSOLE_REACH_M = 0.36


def _console_contact(operator_xz: tuple[float, float]) -> tuple[list[float], list[float]]:
    """Module on the console top nearest the operator, and a stand within arm's reach."""
    yaw = math.radians(_CONSOLE_YAW_DEG)
    cosine, sine = math.cos(yaw), math.sin(yaw)
    dx = operator_xz[0] - _CONSOLE_CENTER[0]
    dz = operator_xz[1] - _CONSOLE_CENTER[1]
    local_x = dx * cosine - dz * sine
    local_z = dx * sine + dz * cosine
    local_x = max(-_CONSOLE_HALF[0], min(_CONSOLE_HALF[0], local_x))
    local_z = max(-_CONSOLE_HALF[1], min(_CONSOLE_HALF[1], local_z))
    inset = 0.07
    if abs(local_x) >= _CONSOLE_HALF[0] - 1e-6:
        local_x = math.copysign(_CONSOLE_HALF[0] - inset, local_x)
    if abs(local_z) >= _CONSOLE_HALF[1] - 1e-6:
        local_z = math.copysign(_CONSOLE_HALF[1] - inset, local_z)
    module_x = _CONSOLE_CENTER[0] + local_x * cosine + local_z * sine
    module_z = _CONSOLE_CENTER[1] - local_x * sine + local_z * cosine
    toward_x = module_x - operator_xz[0]
    toward_z = module_z - operator_xz[1]
    span = math.hypot(toward_x, toward_z) or 1.0
    stand_x = module_x - toward_x / span * _CONSOLE_REACH_M
    stand_z = module_z - toward_z / span * _CONSOLE_REACH_M
    module = [round(module_x, 3), _CONSOLE_TOP_Y, round(module_z, 3)]
    stand = [round(stand_x, 3), 0.0, round(stand_z, 3)]
    return module, stand
SHEET_SHOTS = (
    ("shot_01", "01 Establishing", 0.42),
    ("shot_02", "02 Lin Lan enters", 0.55),
    ("shot_03", "03 Observes", 0.50),
    ("shot_04", "04 Chen holds module", 0.58),
    ("shot_05", "05 Handoff", 0.62),
    ("shot_06", "06 Insert", 0.64),
    ("shot_07", "07 Red alert", 0.70),
    ("shot_08", "08 Startled", 0.46),
    ("shot_09", "09 Suspense wide", 0.55),
)


def _shot(**fields: Any) -> dict[str, Any]:
    return fields


def build_script(*, render_tier: str = "STANDARD") -> dict[str, Any]:
    """Return the silent nine-shot anomaly-bay script.  Durations sum to 30 seconds."""
    # Lin Lan walks from the entry to a mark beside the bay, last step facing +X
    # so she is already looking at Chen. Chen stops 0.90 m due east, facing her.
    linlan_xz = (1.20, 2.70)
    chen_xz = (linlan_xz[0] + HANDOFF_GAP_M, linlan_xz[1])
    linlan_path = ((0.0, 4.65), (0.70, 2.70), linlan_xz)
    chen_path = ((3.18, 3.05), (chen_xz[0] + 0.55, chen_xz[1]), chen_xz)
    linlan_walk_m = _xz_len(linlan_path[0], linlan_path[1]) + _xz_len(linlan_path[1], linlan_path[2])
    chen_walk_m = _xz_len(chen_path[0], chen_path[1]) + _xz_len(chen_path[1], chen_path[2])
    linlan_walk_s = _walk_duration(linlan_walk_m)
    chen_walk_s = _walk_duration(chen_walk_m)
    module_pos, console_stand = _console_contact((3.18, 3.05))
    console_walk_m = _xz_len((3.18, 3.05), (console_stand[0], console_stand[2]))
    console_walk_s = _walk_duration(console_walk_m)
    # Arrive before the insert, and be back on the workstation mark before the handoff walk.
    console_depart_s = round(3.0 - console_walk_s - 0.16, 3)
    console_return_s = round(3.0 - console_walk_s - 0.18, 3)
    if console_depart_s < 0.4 or console_return_s < 0.5:
        raise RuntimeError(f"console approach {console_walk_s}s does not fit the 3s shots")
    shots = [
        _shot(
            shot_id="shot_01", beat_id="beat_01", panel_id="panel_01", order=0, duration=3.0,
            shot_size="establishing", solver_shot="establishing", requested_focal_mm=22,
            subjects=[], speaker="", listener="", emotion="neutral", action="establish", importance=0.45,
            description="Anomaly bay establishing wide. The requested 22mm view is shot on the 24mm wide-establishing prime, with cold industrial light and a clear foreground, core, and gantry.",
            narrative_purpose="Show the containment bay and the dormant core before anyone enters.",
            emotional_intent="Cold scale and unease.",
            visual_focus_prose="The octagonal core sits in a deep industrial bay.",
            expected_effect="The audience reads the room, the core, and the depth in one wide.",
            character_goal={"character_id": "linlan", "goal": "Reach the anomaly and learn what the core is doing."},
            event_change={"summary": "The bay is revealed with the core still quiet.", "before": "The core is unseen.", "after": "The core is visible, cyan, and dormant."},
            emotional_shift={"character_id": "linlan", "from_emotion": "wary", "to_emotion": "alert", "intensity": 0.35},
            conflict={"kind": "person_vs_environment", "summary": "The bay is vast and the core is unknown.", "stakes": "Walking in blind could wake the device."},
            audience_must_know=["This is a large containment bay.", "The anomaly core is the subject.", "The room is cold and still."],
            visual_must_show=["A wide view of the bay.", "The core in the midground.", "Foreground structure and the far gantry."],
            key_props=[{"prop_id": "anomaly_core", "role": "dormant containment subject"}],
            focus={"kind": "architecture", "target_id": "anomaly_bay", "note": "The bay itself is the establishing subject."},
            focus_target={"kind": "zone", "target_id": "hero_activity"},
            marks=[], moves=[], performances=[],
            lighting_preset="cold_industrial", alert=False,
            ambience="containment bay hum", foley=["room tone"], music="low suspense bed",
            quality_notes="Cold industrial establishing wide with readable depth.",
            blocking_notes="No actors cross the floor. The frame holds on the set.",
            continuity=[],
        ),
        _shot(
            shot_id="shot_02", beat_id="beat_02", panel_id="panel_02", order=1, duration=3.0,
            shot_size="full", solver_shot="tracking", requested_focal_mm=35,
            subjects=["linlan"], speaker="linlan", listener="", emotion="focused", action="walk", importance=0.6,
            description="Lin Lan enters from the shadowed threshold and walks toward the core with her natural gait. The 35mm full shot keeps her silhouette readable against the bay.",
            narrative_purpose="Bring Lin Lan into the bay so the audience knows who will face the core.",
            emotional_intent="Purposeful and wary.",
            visual_focus_prose="Lin Lan's full silhouette enters from shadow.",
            expected_effect="A person arrives, and her walk has weight.",
            character_goal={"character_id": "linlan", "goal": "Cross the bay and reach the core."},
            event_change={"summary": "Lin Lan enters the bay from the shadowed door.", "before": "The bay is empty.", "after": "Lin Lan stands inside, facing the core."},
            emotional_shift={"character_id": "linlan", "from_emotion": "wary", "to_emotion": "focused", "intensity": 0.5},
            conflict={"kind": "person_vs_environment", "summary": "She has to cross the dark bay alone.", "stakes": "The core is still an unknown machine."},
            audience_must_know=["Lin Lan has entered the bay.", "She is moving toward the core under her own power."],
            visual_must_show=["Lin Lan entering from shadow.", "A full-body walk with a readable silhouette.", "The core remaining ahead of her."],
            key_props=[{"prop_id": "anomaly_core", "role": "the destination of the walk"}],
            focus={"kind": "actor", "target_id": "linlan", "note": "Her silhouette and gait carry the shot."},
            focus_target={"kind": "actor", "target_id": "linlan"},
            marks=[
                {"actor_id": "linlan", "at": "start", "anchor_id": "entry_threshold"},
                {"actor_id": "linlan", "at": "end", "anchor_id": "handoff_linlan"},
            ],
            moves=[{
                "actor_id": "linlan",
                "path_id": "linlan_to_handoff",
                "start_s": 0.04,
                "duration_s": linlan_walk_s,
                "ramp_s": WALK_RAMP_S,
            }],
            performances=[{
                "actor_id": "linlan", "intent": "cautiously_approach_device", "target_id": "anomaly_core",
                "prop_id": "anomaly_core", "intensity": 0.55, "gait": "persona",
            }],
            lighting_preset="cold_industrial", alert=False,
            ambience="containment bay hum", foley=["footsteps"], music="low suspense bed",
            quality_notes="Natural gait and a clean silhouette on the 35mm full shot.",
            blocking_notes="Lin Lan walks from the entry to the handoff mark at her natural 1.01 m/s gait.",
            continuity=[{"kind": "screen_direction", "description": "Lin Lan travels from the entry toward the core.", "subject_ids": ["linlan"]}],
        ),
        _shot(
            shot_id="shot_03", beat_id="beat_03", panel_id="panel_03", order=2, duration=3.0,
            shot_size="medium", solver_shot="medium", requested_focal_mm=50,
            subjects=["linlan"], speaker="linlan", listener="", emotion="focused", action="observe", importance=0.62,
            description="Lin Lan studies the anomaly core. The 50mm medium close view holds on her gaze so the audience sees what she has understood.",
            narrative_purpose="Show that Lin Lan has seen the core and is deciding how to approach it.",
            emotional_intent="Concentrated attention.",
            visual_focus_prose="Lin Lan's eyes lock on the core.",
            expected_effect="The look explains that the core is the problem.",
            character_goal={"character_id": "linlan", "goal": "Read the core before anyone touches it."},
            event_change={"summary": "Lin Lan stops and looks at the dormant core.", "before": "She was still arriving.", "after": "She has chosen the core as the thing that matters."},
            emotional_shift={"character_id": "linlan", "from_emotion": "focused", "to_emotion": "intent", "intensity": 0.6},
            conflict={"kind": "person_vs_self", "summary": "She has to trust her read of a silent machine.", "stakes": "A wrong read means the wrong next move."},
            audience_must_know=["Lin Lan is studying the core.", "The core is still quiet."],
            visual_must_show=["Lin Lan's face and gaze.", "The core in her eyeline."],
            key_props=[{"prop_id": "anomaly_core", "role": "the object of her gaze"}],
            focus={"kind": "actor", "target_id": "linlan", "note": "The gaze toward the core is the action."},
            focus_target={"kind": "prop", "target_id": "anomaly_core"},
            prop_focus_id="hero_anomaly_core", prop_event="inspect", prop_event_id="anomaly_core",
            marks=[{"actor_id": "linlan", "at": "hold", "anchor_id": "handoff_linlan"}],
            moves=[{
                "actor_id": "chen",
                "path_id": "chen_to_console",
                "start_s": console_depart_s,
                "duration_s": console_walk_s,
                "ramp_s": WALK_RAMP_S,
            }],
            performances=[{
                "actor_id": "linlan", "intent": "idle_observe", "target_id": "anomaly_core",
                "prop_id": "anomaly_core", "intensity": 0.62, "gait": "stand",
            }],
            lighting_preset="cold_industrial", alert=False,
            ambience="containment bay hum", foley=["cloth shift"], music="low suspense bed",
            quality_notes="Medium close view with a readable eyeline to the core.",
            blocking_notes="Lin Lan holds the handoff mark and looks toward the core. Chen walks to the console behind that look.",
            continuity=[{"kind": "eyeline", "description": "Lin Lan looks from the activity mark toward the core.", "subject_ids": ["linlan", "anomaly_core"]}],
        ),
        _shot(
            shot_id="shot_04", beat_id="beat_04", panel_id="panel_04", order=3, duration=3.0,
            shot_size="insert", solver_shot="insert", requested_focal_mm=85,
            subjects=["chen"], speaker="chen", listener="", emotion="focused", action="inspect", importance=0.7,
            description="Chen takes the key module out of the containment console. The 85mm insert stays on his hands and the module.",
            narrative_purpose="Introduce the key module in Chen's hands before it can change owners.",
            emotional_intent="Practical and careful.",
            visual_focus_prose="Hands lift the key module clear of the console.",
            expected_effect="The audience knows which object will be handed over.",
            character_goal={"character_id": "chen", "goal": "Remove the key module without dropping it."},
            event_change={"summary": "Chen draws the key module out of the console.", "before": "The module is seated in the console.", "after": "The module is in Chen's hand."},
            emotional_shift={"character_id": "chen", "from_emotion": "focused", "to_emotion": "determined", "intensity": 0.65},
            conflict={"kind": "person_vs_time", "summary": "The module has to come free cleanly.", "stakes": "A fumble loses the only key to the core."},
            audience_must_know=["Chen has the key module.", "It came out of the console."],
            visual_must_show=["Chen's hands.", "The key module leaving the console.", "A clear insert of the prop."],
            key_props=[{"prop_id": "key_module", "role": "the module Chen removes from the console"}],
            focus={"kind": "prop", "target_id": "key_module", "note": "Hands and the module fill the insert."},
            focus_target={"kind": "prop", "target_id": "key_module"},
            prop_focus_id="containment_console", prop_event="reveal", prop_event_id="key_module",
            marks=[{"actor_id": "chen", "at": "hold", "anchor_id": "workstation_operator"}],
            moves=[{
                "actor_id": "chen",
                "path_id": "chen_from_console",
                "start_s": console_return_s,
                "duration_s": console_walk_s,
                "ramp_s": WALK_RAMP_S,
            }],
            performances=[{
                "actor_id": "chen", "intent": "operate_device", "target_id": "key_module",
                "prop_id": "key_module", "intensity": 0.7, "gait": "stand",
            }],
            lighting_preset="cold_industrial", alert=False,
            ambience="console ticks", foley=["module pickup"], music="low suspense bed",
            quality_notes="Hands and prop stay sharp in the 85mm insert.",
            blocking_notes="Chen is already at the console. He lifts the module into his hand, then walks back to the operator mark.",
            continuity=[{"kind": "prop_state", "description": "The key module leaves the console in Chen's hand.", "subject_ids": ["chen", "key_module"]}],
        ),
        _shot(
            shot_id="shot_05", beat_id="beat_05", panel_id="panel_05", order=4, duration=5.0,
            shot_size="medium", solver_shot="two_shot", requested_focal_mm=45,
            subjects=["chen", "linlan"], speaker="chen", listener="linlan", emotion="focused", action="handoff", importance=0.86,
            description="Chen brings the key module to Lin Lan. The 45mm two-shot covers the full eleven-stage handoff: shared gaze, mutual contact, and the ownership transfer.",
            narrative_purpose="Transfer the key module from Chen to Lin Lan in clear view.",
            emotional_intent="Shared concentration.",
            visual_focus_prose="Both actors and the module meet in one frame.",
            expected_effect="The audience sees who gives the module and who receives it.",
            character_goal={"character_id": "chen", "goal": "Place the key module in Lin Lan's hand."},
            event_change={"summary": "Chen hands the key module to Lin Lan.", "before": "Chen owns the module.", "after": "Lin Lan owns the module."},
            emotional_shift={"character_id": "chen", "from_emotion": "determined", "to_emotion": "concentrated", "intensity": 0.75},
            conflict={"kind": "person_vs_time", "summary": "The handoff has to complete before the core can be opened.", "stakes": "If the exchange fails, nobody can seat the module."},
            audience_must_know=["Chen gives the module to Lin Lan.", "Both people touch it during the exchange.", "Lin Lan has it at the end."],
            visual_must_show=["Both actors in frame.", "The approach into mutual contact.", "The ownership transfer of the key module."],
            key_props=[{"prop_id": "key_module", "role": "the object whose ownership changes hands"}],
            focus={"kind": "prop", "target_id": "key_module", "note": "The module is the hinge of the two-shot."},
            focus_target={"kind": "prop", "target_id": "key_module"},
            marks=[
                {"actor_id": "linlan", "at": "hold", "anchor_id": "handoff_linlan"},
                {"actor_id": "chen", "at": "start", "anchor_id": "workstation_operator"},
                {"actor_id": "chen", "at": "end", "anchor_id": "handoff_chen"},
            ],
            moves=[{
                "actor_id": "chen",
                "path_id": "chen_to_handoff",
                "start_s": 0.16,
                "duration_s": chen_walk_s,
                "ramp_s": WALK_RAMP_S,
            }],
            performances=[
                {
                    "actor_id": "chen", "intent": "handoff_module", "partner_id": "linlan",
                    "prop_id": "key_module", "target_id": "key_module", "intensity": 0.8, "gait": "persona",
                },
                {
                    "actor_id": "linlan", "intent": "handoff_module", "partner_id": "chen",
                    "prop_id": "key_module", "target_id": "key_module", "intensity": 0.75, "gait": "stand",
                },
            ],
            lighting_preset="cold_industrial", alert=False,
            ambience="containment bay hum", foley=["module handoff"], music="low suspense bed",
            quality_notes="Dual-actor handoff with mutual contact and a visible ownership change.",
            blocking_notes="Chen and Lin Lan face each other 0.90 m apart. Chen arrives at a natural walk before the hands meet.",
            continuity=[{
                "kind": "prop_state",
                "description": "The key module passes from Chen to Lin Lan during mutual contact.",
                "subject_ids": ["chen", "linlan", "key_module"],
            }],
        ),
        _shot(
            shot_id="shot_06", beat_id="beat_06", panel_id="panel_06", order=5, duration=4.0,
            shot_size="insert", solver_shot="insert", requested_focal_mm=75,
            subjects=["linlan"], speaker="linlan", listener="", emotion="focused", action="insert", importance=0.9,
            description="Lin Lan inserts the module into the core socket. The 50mm approach language tightens to the 75mm contact prime so the seat and the state change both read.",
            narrative_purpose="Seat the key module in the core and show the contact that makes the machine respond.",
            emotional_intent="Precise and committed.",
            visual_focus_prose="The module enters the core socket and the contact reads.",
            expected_effect="The audience sees the cause of the coming alarm.",
            character_goal={"character_id": "linlan", "goal": "Lock the key module into the core socket."},
            event_change={"summary": "Lin Lan inserts the module and the socket takes it.", "before": "The module is in her hand and the core is quiet.", "after": "The module is seated and the core can change state."},
            emotional_shift={"character_id": "linlan", "from_emotion": "concentrated", "to_emotion": "precise", "intensity": 0.8},
            conflict={"kind": "person_vs_environment", "summary": "The socket has to accept the module.", "stakes": "A missed seat leaves the core inert."},
            audience_must_know=["Lin Lan puts the module into the core.", "The socket makes contact.", "The core is no longer dormant."],
            visual_must_show=["The module meeting the socket.", "Clear physical contact.", "A state change beginning at the core."],
            key_props=[
                {"prop_id": "key_module", "role": "the module being seated"},
                {"prop_id": "anomaly_core", "role": "the socket that accepts the module"},
            ],
            focus={"kind": "prop", "target_id": "anomaly_core", "note": "Contact between module and socket is the picture."},
            focus_target={"kind": "prop", "target_id": "anomaly_core"},
            prop_focus_id="hero_anomaly_core", prop_event="use", prop_event_id="anomaly_core",
            marks=[{"actor_id": "linlan", "at": "hold", "anchor_id": "insert_stand"}],
            moves=[],
            performances=[{
                "actor_id": "linlan", "intent": "insert_module", "target_id": "anomaly_core",
                "prop_id": "key_module", "intensity": 0.82, "gait": "careful_walk",
            }],
            lighting_preset="cold_industrial", alert=False,
            ambience="core whine", foley=["socket contact"], music="low suspense bed",
            quality_notes="Insert contact and the beginning of the core state change.",
            blocking_notes="Lin Lan stands 0.55 m in front of the chest-height module socket, facing it, and seats the module.",
            continuity=[{"kind": "prop_state", "description": "The module leaves Lin Lan's hand and locks in the core.", "subject_ids": ["linlan", "key_module", "anomaly_core"]}],
        ),
        _shot(
            shot_id="shot_07", beat_id="beat_07", panel_id="panel_07", order=6, duration=3.0,
            shot_size="wide", solver_shot="wide", requested_focal_mm=35,
            subjects=["linlan", "chen"], speaker="linlan", listener="chen", emotion="surprised", action="activate", importance=0.92,
            description="The anomaly wakes. Cold cyan practicals slam into red alert, the core goes emissive, sparks jump, and the alarm sounds. The 35mm wide holds the change in the room.",
            narrative_purpose="Show the core's activation as a visible cyan-to-red state change with sparks and an alarm.",
            emotional_intent="Sudden danger.",
            visual_focus_prose="The core flips from cyan to red while sparks and the alarm hit.",
            expected_effect="The audience understands the insert caused the alarm.",
            character_goal={"character_id": "linlan", "goal": "See what the seated module did to the core."},
            event_change={"summary": "The core activates and the bay flips from cyan to red alert.", "before": "The bay is cold and cyan.", "after": "The core is red, emissive, sparking, and the alarm is on."},
            emotional_shift={"character_id": "linlan", "from_emotion": "precise", "to_emotion": "alarmed", "intensity": 0.9},
            conflict={"kind": "person_vs_system", "summary": "The core answers the module by going critical.", "stakes": "The bay is now an active hazard."},
            audience_must_know=["The core activated because the module was seated.", "The light changed from cyan to red.", "Sparks and an alarm accompany the change."],
            visual_must_show=["The core changing from cyan to red.", "Emissive light and sparks.", "The room reacting at a wide scale."],
            key_props=[{"prop_id": "anomaly_core", "role": "the device that changes from cyan to red"}],
            focus={"kind": "prop", "target_id": "anomaly_core", "note": "The state change of the core is the event."},
            focus_target={"kind": "prop", "target_id": "anomaly_core"},
            prop_focus_id="hero_anomaly_core", prop_event="activate", prop_event_id="anomaly_core",
            marks=[
                {"actor_id": "linlan", "at": "hold", "anchor_id": "insert_stand"},
                {"actor_id": "chen", "at": "hold", "anchor_id": "handoff_chen"},
            ],
            moves=[],
            performances=[
                {"actor_id": "linlan", "intent": "idle_observe", "target_id": "anomaly_core", "prop_id": "anomaly_core", "intensity": 0.9, "gait": "stand"},
                {"actor_id": "chen", "intent": "idle_observe", "target_id": "anomaly_core", "prop_id": "anomaly_core", "intensity": 0.7, "gait": "stand"},
            ],
            lighting_preset="red_alert", alert=True,
            ambience="red alert klaxon", foley=["alarm tone", "sparks"], music="alert stinger",
            quality_notes="Cyan to red alert with emissive core, sparks, and alarm.",
            blocking_notes="Both actors hold their marks while the core changes state.",
            continuity=[{"kind": "time_of_day", "description": "The practicals change from cyan work light to red alert.", "subject_ids": ["anomaly_core"]}],
        ),
        _shot(
            shot_id="shot_08", beat_id="beat_08", panel_id="panel_08", order=7, duration=3.0,
            shot_size="close_up", solver_shot="reaction", requested_focal_mm=85,
            subjects=["linlan"], speaker="linlan", listener="", emotion="surprised", action="react", importance=0.84,
            description="Lin Lan recoils. The 85mm close-up holds the startled tension in her face and shoulders.",
            narrative_purpose="Show Lin Lan's fear response to the activation.",
            emotional_intent="Startled and tense.",
            visual_focus_prose="A close recoil, eyes wide, body flinching back from the core.",
            expected_effect="The audience feels the alarm through her body.",
            character_goal={"character_id": "linlan", "goal": "Get her body clear of the waking core."},
            event_change={"summary": "Lin Lan flinches away from the red core.", "before": "She was still leaning into the socket.", "after": "She has recoiled, startled and tense."},
            emotional_shift={"character_id": "linlan", "from_emotion": "alarmed", "to_emotion": "startled", "intensity": 0.95},
            conflict={"kind": "person_vs_self", "summary": "Her body answers before she can decide.", "stakes": "The reaction tells us the danger is real."},
            audience_must_know=["Lin Lan is startled.", "The red core is what she recoils from."],
            visual_must_show=["A close view of Lin Lan's face.", "A visible recoil or flinch.", "Tension in the shoulders."],
            key_props=[{"prop_id": "anomaly_core", "role": "the threat she recoils from"}],
            focus={"kind": "actor", "target_id": "linlan", "note": "The reaction is the whole shot."},
            focus_target={"kind": "actor", "target_id": "linlan"},
            marks=[{"actor_id": "linlan", "at": "hold", "anchor_id": "insert_stand"}],
            moves=[],
            performances=[{
                "actor_id": "linlan", "intent": "startled_recoil", "target_id": "anomaly_core",
                "prop_id": "anomaly_core", "intensity": 0.92, "gait": "director",
            }],
            lighting_preset="red_alert", alert=True,
            ambience="red alert klaxon", foley=["alarm tone"], music="alert stinger",
            quality_notes="Startled close-up with a readable recoil.",
            blocking_notes="Lin Lan stays on the core-west mark while the recoil plays in her body.",
            continuity=[{"kind": "eyeline", "description": "Lin Lan's recoil is aimed at the core she just woke.", "subject_ids": ["linlan", "anomaly_core"]}],
        ),
        _shot(
            shot_id="shot_09", beat_id="beat_09", panel_id="panel_09", order=8, duration=3.0,
            shot_size="wide", solver_shot="wide", requested_focal_mm=24,
            subjects=["linlan", "chen"], speaker="linlan", listener="chen", emotion="tense", action="hold", importance=0.8,
            description="The closing 24mm wide returns to the whole bay: both actors, the red core, and the scale of the room, held in suspense.",
            narrative_purpose="Leave the audience with both people small against the woken core and the size of the bay.",
            emotional_intent="Suspense.",
            visual_focus_prose="Both actors, the red core, and the full room in one wide.",
            expected_effect="The danger is bigger than the close-up that came before it.",
            character_goal={"character_id": "linlan", "goal": "Hold still long enough to see how bad the bay has become."},
            event_change={"summary": "The bay holds on both people and the red core.", "before": "The reaction was a close-up.", "after": "The whole room is visibly in red alert with both actors inside it."},
            emotional_shift={"character_id": "linlan", "from_emotion": "startled", "to_emotion": "tense", "intensity": 0.85},
            conflict={"kind": "person_vs_environment", "summary": "The woken bay is larger than either person.", "stakes": "They are still inside the hazard."},
            audience_must_know=["Both Lin Lan and Chen are still in the bay.", "The core is red.", "The room's scale makes the alarm feel larger."],
            visual_must_show=["Both actors in a wide frame.", "The red core.", "Enough of the bay to read its scale."],
            key_props=[{"prop_id": "anomaly_core", "role": "the red core that now dominates the room"}],
            focus={"kind": "architecture", "target_id": "anomaly_bay", "note": "Room scale, both actors, and the red core share the frame."},
            focus_target={"kind": "prop", "target_id": "anomaly_core"},
            prop_focus_id="hero_anomaly_core", prop_event="activate", prop_event_id="anomaly_core",
            marks=[
                {"actor_id": "linlan", "at": "hold", "anchor_id": "insert_stand"},
                {"actor_id": "chen", "at": "hold", "anchor_id": "handoff_chen"},
            ],
            moves=[],
            performances=[
                {"actor_id": "linlan", "intent": "idle_observe", "target_id": "anomaly_core", "prop_id": "anomaly_core", "intensity": 0.8, "gait": "stand"},
                {"actor_id": "chen", "intent": "idle_observe", "target_id": "anomaly_core", "prop_id": "anomaly_core", "intensity": 0.66, "gait": "stand"},
            ],
            lighting_preset="red_alert", alert=True,
            ambience="red alert klaxon", foley=["alarm tone"], music="alert stinger",
            quality_notes="Closing wide with both actors, the red core, and the bay's scale.",
            blocking_notes="Lin Lan holds core west and Chen holds the handoff stand-off so the wide can see both.",
            continuity=[{"kind": "screen_position", "description": "Both actors remain inside the bay for the closing wide.", "subject_ids": ["linlan", "chen"]}],
        ),
    ]
    if 0.04 + linlan_walk_s > 3.0 + 1e-6:
        raise RuntimeError(f"shot 02 walk {linlan_walk_s}s does not fit the 3s shot")
    if 0.16 + chen_walk_s > 5.0 + 1e-6:
        raise RuntimeError(f"shot 05 walk {chen_walk_s}s does not fit the 5s shot")
    if abs(_xz_len(linlan_xz, chen_xz) - HANDOFF_GAP_M) > 1e-6:
        raise RuntimeError("handoff pair is not 0.90 m apart")
    total = sum(float(shot["duration"]) for shot in shots)
    if len(shots) != 9 or abs(total - 30.0) > 1e-6:
        raise RuntimeError(f"sample_30s must be 9 shots and 30 seconds, got {len(shots)} shots and {total}s")
    return {
        "episode_id": "sample_30s",
        "title": "Anomaly bay thirty second remake",
        "style_id": "cinematic_scifi",
        "scene_id": "anomaly_bay",
        "scene_type": "anomaly_bay",
        "scene_purpose": "Contain the station anomaly and force a choice at its core.",
        "production_profile": "cinematic",
        "render_tier": render_tier,
        "seed": 3017,
        "anchors": {
            "handoff_linlan": {
                "pos": _xyz(*linlan_xz),
                "facing_yaw_deg": 90.0,
                "role": "handoff",
                "zone": "handoff",
            },
            "handoff_chen": {
                "pos": _xyz(*chen_xz),
                "facing_yaw_deg": -90.0,
                "role": "handoff",
                "zone": "handoff",
            },
            "insert_stand": {
                "pos": _xyz(*linlan_xz),
                "facing_yaw_deg": 180.0,
                "role": "insert",
                "zone": "socket",
            },
            "console_module": {
                "pos": module_pos,
                "facing_yaw_deg": round(math.degrees(math.atan2(3.18 - module_pos[0], 3.05 - module_pos[2])), 2),
                "role": "prop",
                "zone": "console",
            },
            "console_reach": {
                "pos": console_stand,
                "facing_yaw_deg": round(math.degrees(math.atan2(module_pos[0] - console_stand[0], module_pos[2] - console_stand[2])), 2),
                "role": "operator",
                "zone": "console",
            },
        },
        "paths": [
            {
                "path_id": "linlan_to_handoff",
                "from_id": "entry_threshold",
                "to_id": "handoff_linlan",
                "width_m": 0.9,
                "points": [_xyz(*point) for point in linlan_path],
            },
            {
                "path_id": "chen_to_handoff",
                "from_id": "workstation_operator",
                "to_id": "handoff_chen",
                "width_m": 0.9,
                "points": [_xyz(*point) for point in chen_path],
            },
            {
                "path_id": "chen_to_console",
                "from_id": "workstation_operator",
                "to_id": "console_reach",
                "width_m": 0.9,
                "points": [_xyz(3.18, 3.05), [console_stand[0], 0.0, console_stand[2]]],
            },
            {
                "path_id": "chen_from_console",
                "from_id": "console_reach",
                "to_id": "workstation_operator",
                "width_m": 0.9,
                "points": [[console_stand[0], 0.0, console_stand[2]], _xyz(3.18, 3.05)],
            },
        ],
        "continuity_checkpoints": [
            {
                "checkpoint_id": "cp_module",
                "kind": "prop_state",
                "shot_ids": ["shot_04", "shot_05", "shot_06"],
                "expect": "The key module leaves Chen, reaches Lin Lan, and locks into the core socket.",
            },
            {
                "checkpoint_id": "cp_alert",
                "kind": "lighting_key",
                "shot_ids": ["shot_07", "shot_08", "shot_09"],
                "expect": "Red alert keeps the locked scene key while the core, practicals, and alarm go red.",
            },
            {
                "checkpoint_id": "cp_wardrobe",
                "kind": "wardrobe",
                "shot_ids": ["shot_02", "shot_05", "shot_09"],
                "expect": "Lin Lan and Chen keep the same costumes from the entrance through the closing wide.",
            },
            {
                "checkpoint_id": "cp_eyeline",
                "kind": "eyeline",
                "shot_ids": ["shot_03", "shot_06", "shot_08"],
                "expect": "Lin Lan's attention stays on the anomaly core from the look through the recoil.",
            },
        ],
        "shots": shots,
    }


def compile_sample(work_dir: Path | str = DEFAULT_WORK, *, render_tier: str = "STANDARD"):
    """Compile the sample into ``work_dir`` and return the episode."""
    return compile_script(build_script(render_tier=render_tier), work_dir)


def _interaction_sound_audit(stage: dict[str, Any], godot_audit: dict[str, Any] | None, fps: int) -> dict[str, Any]:
    """Feed SoundDirector the handoff contact and the socket lock, plus Godot cues."""
    cues: list[dict[str, Any]] = []
    for payload in (stage.get("interactions") or {}).values():
        if not isinstance(payload, dict):
            continue
        timeline = payload.get("prop_timeline") if isinstance(payload.get("prop_timeline"), dict) else {}
        prop_id = str(payload.get("prop_id") or "key_module")
        action = str(timeline.get("action") or "")
        if action == "handoff":
            cues.append({
                "frame": int(timeline.get("contact_frame") or timeline.get("from") or 0),
                "id": "handoff",
                "prop_id": prop_id,
            })
        elif action == "install_into_socket":
            cues.append({
                "frame": int(timeline.get("lock_frame") or timeline.get("insert_frame") or timeline.get("from") or 0),
                "id": "module_lock",
                "prop_id": prop_id,
            })
    for cue in (godot_audit or {}).get("sound_cues") or []:
        if isinstance(cue, dict):
            cues.append(cue)
    return {"fps": int(fps), "sound_cues": cues}


def _alert_start_ms(stage: dict[str, Any]) -> int:
    fps = float(stage.get("fps") or 24)
    for shot in stage.get("shots") or []:
        if shot.get("id") != "shot_07":
            continue
        meta = shot.get("compile_meta") if isinstance(shot.get("compile_meta"), dict) else {}
        frame = int(meta.get("alert_onset_frame", shot.get("from", 0)))
        return int(round(frame * 1000.0 / fps))
    return int(round(21.0 * 1000.0))


def _master_soundtrack(
    root: Path,
    stage: dict[str, Any],
    movie: Path,
    telemetry: dict[str, Any],
    audit: dict[str, Any] | None,
) -> dict[str, Any]:
    """Build the six-bus bed with SoundDirector and master it through mux --loudnorm."""
    from renderer.m7.sound_director import SoundDirector
    from renderer.mux import ffmpeg_executable

    fps = int(stage.get("fps") or 24)
    duration = float(stage["total_frames"]) / float(fps)
    director = SoundDirector(output_dir=root / "audio_clips")
    plan = director.design(
        {
            "scene_type": stage.get("scene_type") or "anomaly_bay",
            "fps": fps,
            "duration_s": duration,
        },
        telemetry=telemetry,
        interaction_audit=_interaction_sound_audit(stage, audit, fps),
        dialogue=[],
        music="tension",
        duration_s=duration,
        fps=fps,
        seed=3017,
    )
    alert_ms = _alert_start_ms(stage)
    room_fx = str((plan.get("room") or {}).get("ffmpeg") or "")
    for role, volume, kind in (
        ("alarm", 0.62, "alarm_klaxon"),
        ("energy", 0.26, "alert_energy"),
    ):
        clip = director.resolve_clip(role, frame=0, seed=3017)
        item = {
            "bus": "sfx",
            "file": str(clip["file"]),
            "source": clip.get("source", "procedural"),
            "start_ms": alert_ms,
            "volume": volume,
            "loop": True,
            "kind": kind,
            "role": clip.get("role", role),
        }
        if room_fx:
            item["fx"] = room_fx
        plan["buses"]["sfx"]["tracks"].append(item)
        plan["tracks"].append(item)
    (root / "sound_plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    mix_stage = {
        "fps": fps,
        "total_frames": int(stage["total_frames"]),
        "duration_s": duration,
        "audio": plan["tracks"],
    }
    mix_path = root / "audio_stage.json"
    mix_path.write_text(json.dumps(mix_stage, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    mp4 = root / "sample_30s.mp4"
    completed = subprocess.run(
        [
            sys.executable,
            str(ROOT / "renderer" / "mux.py"),
            str(movie),
            str(mix_path),
            str(mp4),
            "--loudnorm",
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode != 0 or not mp4.is_file():
        tail = (completed.stderr or completed.stdout or "")[-800:]
        raise RuntimeError(f"renderer/mux.py --loudnorm failed: {tail}")
    binary = ffmpeg_executable()
    loudness = _measure_loudness(mp4, binary)
    picture = _probe_picture(mp4, binary)
    conformed = _conform_delivery(mp4, binary, loudness, picture)
    summary = {
        "mp4": mp4.as_posix(),
        "mux": "python renderer/mux.py silent.avi audio_stage.json sample_30s.mp4 --loudnorm",
        "loudnorm": "I=-14:TP=-1:LRA=11",
        "alert_start_ms": alert_ms,
        "tracks": len(plan["tracks"]),
        "kenney_tracks": sum(1 for track in plan["tracks"] if track.get("source") == "kenney"),
        "footsteps": len(plan.get("footsteps") or []),
        "interactions": len(plan.get("interactions") or []),
        "loudness": conformed.get("loudness") or loudness,
        "picture": conformed.get("picture") or picture,
        "conform": conformed,
        "mux_log": (completed.stdout or "").strip(),
    }
    (root / "audio_master.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def _measure_loudness(path: Path, ffmpeg: str) -> dict[str, Any]:
    completed = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-nostats",
            "-i",
            str(path),
            "-af",
            "loudnorm=I=-14:TP=-1:LRA=11:print_format=json",
            "-f",
            "null",
            "-",
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    text = completed.stderr or ""
    start = text.rfind("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return {"error": "loudnorm measurement missing", "stderr_tail": text[-400:]}
    stats = json.loads(text[start:end + 1])
    return {
        "integrated_lufs": float(stats["input_i"]),
        "true_peak_dbtp": float(stats["input_tp"]),
        "lra": float(stats["input_lra"]),
        "threshold_lufs": float(stats["input_thresh"]),
    }


def _conform_delivery(path: Path, ffmpeg: str, loudness: dict[str, Any], picture: dict[str, Any]) -> dict[str, Any]:
    """Trim Godot's extra frame and pull AAC peaks back under -1 dBTP.

    ``mux.py --loudnorm`` is the master. A 30.04s file is one frame long, and
    AAC can sit a few tenths over the true-peak cap. This pass only runs when
    that file misses 720 frames, -14 LUFS, or -1 dBTP.
    """
    lufs = loudness.get("integrated_lufs")
    peak = loudness.get("true_peak_dbtp")
    frames = picture.get("frames")
    needs_trim = frames not in {720, None} or abs(float(picture.get("duration_s") or 0.0) - 30.0) > 0.02
    needs_level = not isinstance(lufs, float) or abs(lufs - (-14.0)) > 0.4 or not isinstance(peak, float) or peak > -1.0
    if not needs_trim and not needs_level:
        return {"adjusted": False, "loudness": loudness, "picture": picture}
    measure = subprocess.run(
        [
            ffmpeg, "-hide_banner", "-nostats", "-i", str(path), "-t", "30",
            "-af", "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json",
            "-f", "null", "-",
        ],
        cwd=ROOT, check=False, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    text = measure.stderr or ""
    start = text.rfind("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return {"adjusted": False, "loudness": loudness, "picture": picture, "error": "conform measure failed"}
    stats = json.loads(text[start:end + 1])
    loudnorm = (
        "loudnorm=I=-14:TP=-1.5:LRA=11:"
        f"measured_I={stats['input_i']}:measured_LRA={stats['input_lra']}:"
        f"measured_TP={stats['input_tp']}:measured_thresh={stats['input_thresh']}:"
        f"offset={stats['target_offset']}:linear=true"
    )
    temporary = path.with_name(path.stem + "_conform.mp4")
    encoded = subprocess.run(
        [
            ffmpeg, "-y", "-i", str(path), "-t", "30", "-r", "24",
            "-vf", "fps=24", "-frames:v", "720",
            "-af", loudnorm,
            "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            "-movflags", "+faststart",
            str(temporary),
        ],
        cwd=ROOT, check=False, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if encoded.returncode != 0 or not temporary.is_file():
        temporary.unlink(missing_ok=True)
        return {
            "adjusted": False,
            "loudness": loudness,
            "picture": picture,
            "error": (encoded.stderr or "")[-400:],
        }
    temporary.replace(path)
    final_loudness = _measure_loudness(path, ffmpeg)
    final_picture = _probe_picture(path, ffmpeg)
    return {
        "adjusted": True,
        "reason": {"trim": needs_trim, "level": needs_level},
        "mux_loudness": loudness,
        "mux_picture": picture,
        "loudness": final_loudness,
        "picture": final_picture,
    }


def _probe_picture(path: Path, ffmpeg: str) -> dict[str, Any]:
    completed = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(path), "-f", "null", "-"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    text = completed.stderr or ""
    video = re.search(r"Video:.*?(\d{3,4})x(\d{3,4}).*?(\d+(?:\.\d+)?)\s+fps", text)
    duration = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    frames = re.search(r"frame=\s*(\d+)", text)
    seconds = 0.0
    if duration:
        hours, minutes, secs = duration.groups()
        seconds = int(hours) * 3600 + int(minutes) * 60 + float(secs)
    return {
        "width": int(video.group(1)) if video else None,
        "height": int(video.group(2)) if video else None,
        "fps": float(video.group(3)) if video else None,
        "duration_s": round(seconds, 3),
        "frames": int(frames.group(1)) if frames else None,
    }


def _shot_time(stage: dict[str, Any], shot_id: str, bias: float) -> float:
    shot = next(item for item in stage["shots"] if item.get("id") == shot_id)
    fps = float(stage["fps"])
    frame = int(shot["from"]) + int(round((int(shot["frames"]) - 1) * bias))
    return frame / fps


def _extract_frame(ffmpeg: str, mp4: Path, time_s: float, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    completed = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-ss",
            f"{time_s:.3f}",
            "-i",
            str(mp4),
            "-frames:v",
            "1",
            str(destination),
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if completed.returncode != 0 or not destination.is_file():
        raise RuntimeError(f"frame extract failed at {time_s:.3f}s: {(completed.stderr or '')[-400:]}")


def _write_contact_sheet(root: Path, stage: dict[str, Any], mp4: Path) -> Path:
    """One labeled frame per shot, taken from the mastered MP4."""
    import imageio_ffmpeg
    from PIL import Image, ImageDraw, ImageFont

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    frame_dir = root / "frames"
    cell = (400, 225)
    label_h = 32
    pad = 10
    columns = 3
    rows = 3
    sheet = Image.new("RGB", (columns * cell[0] + pad * (columns + 1), rows * (cell[1] + label_h) + pad * (rows + 1)), "#070B10")
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 18)
    except OSError:
        font = ImageFont.load_default()
    for index, (shot_id, label, bias) in enumerate(SHEET_SHOTS):
        time_s = _shot_time(stage, shot_id, bias)
        frame_path = frame_dir / f"{shot_id}.jpg"
        _extract_frame(ffmpeg, mp4, time_s, frame_path)
        column = index % columns
        row = index // columns
        x = pad + column * (cell[0] + pad)
        y = pad + row * (cell[1] + label_h + pad)
        with Image.open(frame_path) as opened:
            image = opened.convert("RGB").resize(cell, Image.Resampling.LANCZOS)
        sheet.paste(image, (x, y + label_h))
        draw.rectangle((x, y, x + cell[0], y + label_h), fill="#101820")
        draw.text((x + 10, y + 6), label, fill="#F2F6F8", font=font)
    destination = root / "SAMPLE_30S_SHEET.jpg"
    sheet.save(destination, "JPEG", quality=90)
    onset = _alert_start_ms(stage) / 1000.0
    if onset > 0.15:
        _extract_frame(ffmpeg, mp4, max(0.0, onset - 0.25), frame_dir / "shot_07_cyan.jpg")
        _extract_frame(ffmpeg, mp4, onset + 0.45, frame_dir / "shot_07_red.jpg")
    return destination


def render_sample(work_dir: Path | str = DEFAULT_WORK, *, godot: Path | str | None = None, max_retries: int = 3) -> dict[str, Any]:
    """Render the compiled stage with Godot, master audio, and run three-tier QC."""
    from tools.m7.golden_frames import assert_godot_version, resolve_godot
    from tools.m7.motion_tests import _render_stage_movie
    from tools.m7.orchestrator import Orchestrator

    root = Path(work_dir)
    episode = load_episode(root)
    stage_path = root / "stage3d.json"
    stage = json.loads(stage_path.read_text(encoding="utf-8"))
    executable = resolve_godot(None if godot is None else Path(godot))
    assert_godot_version(executable)
    movie = root / "silent.avi"
    _result, telemetry, audit, wall = _render_stage_movie(
        stage,
        stage_path=stage_path,
        out_dir=root,
        movie=movie,
        executable=executable,
    )
    (root / "render_timing.json").write_text(
        json.dumps(
            {
                "godot_wall_s": round(float(wall), 3),
                "frames": int(stage["total_frames"]),
                "render_fps": round(float(stage["total_frames"]) / max(float(wall), 0.001), 3),
                "delivery_fps": int(stage["fps"]),
                "width": int(stage["width"]),
                "height": int(stage["height"]),
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    master = _master_soundtrack(root, stage, movie, telemetry, audit if isinstance(audit, dict) else None)
    mp4 = root / "sample_30s.mp4"
    _write_contact_sheet(root, stage, mp4)
    print(json.dumps({"audio": master.get("loudness"), "picture": master.get("picture")}, ensure_ascii=False))
    latest: dict[str, Any] = {}

    def render_shot(shot_id: str) -> None:
        single = episode.single_shot_stage(shot_id)
        shot_dir = root / "retries" / shot_id
        shot_dir.mkdir(parents=True, exist_ok=True)
        _shot_result, shot_telemetry, _shot_audit, _shot_wall = _render_stage_movie(
            single,
            stage_path=shot_dir / "stage3d.json",
            out_dir=shot_dir,
            movie=shot_dir / "silent.avi",
            executable=executable,
        )
        latest[shot_id] = shot_telemetry

    def evaluate(shot_id: str, attempt: int) -> dict[str, Any]:
        orch_local = Orchestrator(max_retries=max_retries)
        return orch_local.evaluate_tiers(
            episode,
            shot_id,
            telemetry=latest.get(shot_id, telemetry),
            video_path=None if attempt else mp4,
            review_dir=root / "review",
        )

    report = Orchestrator(max_retries=max_retries).run(
        episode,
        evaluate=evaluate,
        render_shot=render_shot,
    )
    (root / "qc_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compile or render the 30-second anomaly bay remake.")
    parser.add_argument("--compile-only", action="store_true", help="Write IR JSON and stage3d.json without rendering.")
    parser.add_argument("--render", action="store_true", help="Compile, then run Godot, mux, and QC.")
    parser.add_argument("--work-dir", type=Path, default=DEFAULT_WORK)
    parser.add_argument("--tier", default="STANDARD", choices=("PREVIEW", "STANDARD", "HIGH"))
    parser.add_argument("--max-retries", type=int, default=3)
    parser.add_argument("--godot", type=Path, default=None)
    args = parser.parse_args(argv)
    episode = compile_sample(args.work_dir, render_tier=args.tier)
    durations = [shot["duration"] for shot in episode.render_plan["shots"]]
    print(
        f"Compiled {episode.render_plan['episode_id']}: {len(durations)} shots, "
        f"{sum(durations):.1f}s, ir -> {episode.work_dir / 'ir'}"
    )
    if not args.render:
        return 0
    try:
        report = render_sample(args.work_dir, godot=args.godot, max_retries=args.max_retries)
    except Exception as exc:
        print(f"Render failed: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"status": report["status"], "passed": report["passed"]}, ensure_ascii=False))
    return 0 if report.get("status") == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
