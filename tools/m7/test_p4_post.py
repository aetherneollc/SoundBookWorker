"""Post phase: motivated VFX, six-bus sound, editorial cuts, cinematic mux."""
from __future__ import annotations

import json
import math
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from renderer.m7.editor import (  # noqa: E402
    apply_pacing_rules,
    assemble_edit,
    build_assembly_filter,
    cut_timing,
    reject_duplicate_shots,
    resolve_scene_grade,
    scene_color_grade_filter,
)
from renderer.m7.sound_director import (  # noqa: E402
    BUSES,
    SoundDirector,
    build_music_duck_envelope,
    distance_gain,
    envelope_gain_at,
    extract_footstep_events,
    extract_interaction_events,
    room_profile,
)
from renderer.m7.vfx_director import (  # noqa: E402
    ACCENT_ALERT,
    ACCENT_NORMAL,
    PARTICLE_CAPS,
    EquipmentStateMachine,
    VfxDirector,
    validate_vfx_plan,
)
from renderer.mux import (  # noqa: E402
    LOUDNORM_FILTER,
    build_cinematic_mix_plan,
    build_color_grade_filter,
    build_ffmpeg_command,
    build_mix_plan,
    ffmpeg_executable,
    mux,
    parse_mux_args,
    probe_video_duration,
)

GODOT = Path(
    os.environ.get(
        "GODOT_BIN",
        r"C:\Users\Hero1\AppData\Local\Microsoft\WinGet\Packages"
        r"\GodotEngine.GodotEngine_Microsoft.Winget.Source_8wekyb3d8bbwe"
        r"\godot_console.exe",
    )
)


def _tone(path: Path, seconds: float = 0.4, rate: int = 48000, freq: float = 440.0) -> None:
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        frames = bytearray()
        for index in range(int(rate * seconds)):
            sample = int(0.35 * math.sin(2 * math.pi * freq * index / rate) * 32767)
            frames.extend(struct.pack("<h", sample))
        handle.writeframes(frames)


class VfxDirectorTests(unittest.TestCase):
    def test_equipment_transitions_emit_one_synchronous_cue(self) -> None:
        machine = EquipmentStateMachine()
        self.assertEqual(machine.state, "normal")
        anomaly = machine.transition("anomaly", frame=12, reason="core_instability")
        alert = machine.transition("alert", frame=40, reason="red_alert")
        self.assertEqual(machine.state, "alert")
        self.assertEqual([item["state"] for item in machine.history], ["anomaly", "alert"])
        self.assertEqual(anomaly["previous"], "normal")
        self.assertEqual(anomaly["emissive"], ACCENT_NORMAL)
        self.assertEqual(alert["previous"], "anomaly")
        self.assertEqual(alert["emissive"], ACCENT_ALERT)
        self.assertEqual(alert["emissive"], "#EF4237")
        for cue in (anomaly, alert):
            self.assertTrue(cue["animation"])
            self.assertIsInstance(cue["sfx"], list)
            self.assertTrue(cue["sfx"])
            self.assertIn("enabled", cue["light_flicker"])
            self.assertIn("screen_mode", cue)
        self.assertTrue(alert["light_flicker"]["enabled"])
        self.assertGreater(alert["light_flicker"]["depth"], anomaly["light_flicker"]["depth"])
        damaged = EquipmentStateMachine().transition("damaged")
        self.assertEqual(damaged["emissive"], ACCENT_NORMAL)
        self.assertTrue(damaged["light_flicker"]["enabled"])
        with self.assertRaises(ValueError):
            machine.transition("banana")

    def test_unmotivated_shot_has_no_particle_spam(self) -> None:
        plan = VfxDirector().plan_shot({"id": "cu", "shot_type": "close_up"})
        self.assertEqual(plan["particle_amount"], 0)
        for kind in ("air_dust", "contact_sparks", "smoke_steam", "rain_snow", "energy_arc"):
            self.assertFalse(plan["effects"][kind]["enabled"], kind)
            self.assertEqual(plan["effects"][kind]["amount"], 0)
        self.assertFalse(plan["effects"]["low_fog"]["enabled"])
        self.assertFalse(plan["spam"])
        report = validate_vfx_plan(plan)
        self.assertTrue(report["valid"], report["issues"])
        self.assertFalse(report["spam"])

        forged = json.loads(json.dumps(plan))
        forged["effects"]["rain_snow"]["enabled"] = True
        forged["effects"]["rain_snow"]["motivated"] = False
        forged["effects"]["rain_snow"]["amount"] = 800
        rejected = validate_vfx_plan(forged)
        self.assertTrue(rejected["spam"])
        self.assertFalse(rejected["valid"])

    def test_motivated_effects_stay_inside_the_cpu_caps(self) -> None:
        director = VfxDirector()
        sparks = director.plan_shot(
            {
                "id": "mod",
                "shot_type": "insert",
                "events": [{"type": "module_install", "from": 10, "to": 22}],
            }
        )
        spec = sparks["effects"]["contact_sparks"]
        self.assertTrue(spec["enabled"])
        self.assertTrue(spec["one_shot"])
        self.assertLessEqual(spec["amount"], PARTICLE_CAPS["contact_sparks"])
        self.assertLessEqual(spec["duration_s"], 0.45)
        self.assertFalse(sparks["effects"]["air_dust"]["enabled"])
        self.assertFalse(sparks["effects"]["rain_snow"]["enabled"])
        self.assertTrue(validate_vfx_plan(sparks)["valid"])

        bare = director.plan_shot(
            {"id": "wide", "shot_type": "wide", "vfx": {"air_dust": {"amount": 4000}}}
        )
        self.assertFalse(bare["effects"]["air_dust"]["enabled"])
        self.assertTrue(any("key light beam" in note for note in bare["warnings"]))

        beam = director.plan_shot(
            {
                "id": "beam",
                "shot_type": "wide",
                "key_beam": True,
                "motivate": ["air_dust"],
                "vfx": {"air_dust": {"amount": 4000}},
            }
        )
        dust = beam["effects"]["air_dust"]
        self.assertTrue(dust["enabled"])
        self.assertTrue(dust["key_beam"])
        self.assertTrue(dust["in_key_beam_only"])
        self.assertEqual(dust["amount"], PARTICLE_CAPS["air_dust"])
        self.assertTrue(validate_vfx_plan(beam)["valid"])

        interior = director.plan_shot(
            {"id": "hall", "shot_type": "wide", "motivate": ["rain"]},
            scene={"scene_type": "corridor", "genre": "science fiction"},
        )
        self.assertFalse(interior["effects"]["rain_snow"]["enabled"])

        exterior = director.plan_shot(
            {"id": "street", "shot_type": "wide", "motivate": ["rain"]},
            scene={"scene_type": "ancient_ruins", "genre": "historical", "exterior": True},
        )
        weather = exterior["effects"]["rain_snow"]
        self.assertTrue(weather["enabled"])
        self.assertLessEqual(weather["amount"], PARTICLE_CAPS["rain_snow"])

        alert = director.plan_shot({"id": "core", "shot_type": "medium", "equipment_state": "alert"})
        self.assertEqual(alert["cue"]["emissive"], ACCENT_ALERT)
        self.assertTrue(alert["effects"]["light_flicker"]["enabled"])
        self.assertTrue(alert["effects"]["energy_arc"]["enabled"])
        self.assertEqual(alert["effects"]["energy_arc"]["emissive"], ACCENT_ALERT)
        self.assertLessEqual(alert["effects"]["energy_arc"]["amount"], PARTICLE_CAPS["energy_arc"])
        anomaly = director.plan_shot({"id": "core2", "shot_type": "medium", "equipment_state": "anomaly"})
        self.assertEqual(anomaly["cue"]["emissive"], ACCENT_NORMAL)
        self.assertTrue(anomaly["effects"]["energy_arc"]["enabled"])
        self.assertFalse(anomaly["effects"]["contact_sparks"]["enabled"])


class SoundDirectorTests(unittest.TestCase):
    def test_room_profiles_and_distance(self) -> None:
        labels = {
            "corridor": "tight metallic reflection",
            "med_lab": "crisp small clinical room",
            "command_deck": "larger hall tail",
            "anomaly_bay": "deep industrial chamber",
        }
        for scene_type, label in labels.items():
            profile = room_profile(scene_type)
            self.assertEqual(profile["label"], label)
            self.assertIn("aecho=", profile["ffmpeg"])
        self.assertLess(room_profile("med_lab")["reverb_decay"], room_profile("corridor")["reverb_decay"])
        self.assertLess(room_profile("corridor")["reverb_decay"], room_profile("command_deck")["reverb_decay"])
        self.assertLess(room_profile("command_deck")["reverb_decay"], room_profile("anomaly_bay")["reverb_decay"])
        self.assertGreater(distance_gain(0.4), distance_gain(8.0))
        self.assertLessEqual(distance_gain(0.2), 1.0)
        self.assertGreaterEqual(distance_gain(30.0), 0.05)

    def test_footsteps_interactions_and_ducking(self) -> None:
        frames = [
            {"frame": 0, "actors": {"lin": {"foot_contact": {"left": False, "right": False}}}},
            {"frame": 1, "actors": {"lin": {"foot_contact": {"left": True, "right": False}}}},
            {"frame": 2, "actors": {"lin": {"foot_contact": {"left": True, "right": False}}}},
            {"frame": 3, "actors": {"lin": {"foot_contact": {"left": False, "right": False}}}},
            {"frame": 4, "actors": {"lin": {"foot_contact": {"left": False, "right": True}}}},
            {"frame": 5, "actors": {"lin": {"foot_contact": {"left": True, "right": True}}}},
        ]
        steps = extract_footstep_events({"fps": 24, "frames": frames})
        self.assertEqual([(item["frame"], item["foot"]) for item in steps], [(1, "left"), (4, "right"), (5, "left")])
        self.assertTrue(all(item["bus"] == "foley" for item in steps))

        phase_frames = [
            {"frame": 0, "actors": {"lin": {"walk_phase": 0.2}}},
            {"frame": 1, "actors": {"lin": {"walk_phase": 0.4}}},
            {"frame": 2, "actors": {"lin": {"walk_phase": 0.6}}},
            {"frame": 3, "actors": {"lin": {"walk_phase": 0.9}}},
            {"frame": 4, "actors": {"lin": {"walk_phase": 0.05}}},
        ]
        phased = extract_footstep_events({"fps": 24, "frames": phase_frames})
        self.assertEqual([(item["frame"], item["foot"]) for item in phased], [(2, "right"), (4, "left")])

        audit = {
            "props": [
                {
                    "id": "mod",
                    "timeline": [
                        {"action": "pickup", "contact_frame": 12, "position": [1, 1, 1]},
                        {"action": "install_into_socket", "contact_frame": 20, "position": [1.2, 1, 0.4]},
                    ],
                }
            ],
            "sound_cues": [
                {"frame": 20, "id": "module_lock", "pos": [1.2, 1, 0.4]},
                {"frame": 24, "id": "device_beep", "pos": [1.2, 1.1, 0.4]},
            ],
        }
        hits = extract_interaction_events(audit, fps=24)
        self.assertEqual(
            [(item["frame"], item["role"]) for item in hits],
            [(12, "pickup"), (20, "insert"), (24, "beep")],
        )

        telemetry = {
            "fps": 24,
            "frames": [
                {
                    "frame": 0,
                    "camera": {"position": [0, 1.5, 1.2]},
                    "actors": {"lin": {"foot_contact": {"left": False, "right": False}, "left_foot": [0, 0, 0]}},
                },
                {
                    "frame": 1,
                    "camera": {"position": [0, 1.5, 1.2]},
                    "actors": {"lin": {"foot_contact": {"left": True, "right": False}, "left_foot": [0, 0, 0]}},
                },
                {
                    "frame": 2,
                    "camera": {"position": [0, 1.5, 8.0]},
                    "actors": {"lin": {"foot_contact": {"left": False, "right": False}, "left_foot": [0, 0, 0]}},
                },
                {
                    "frame": 3,
                    "camera": {"position": [0, 1.5, 8.0]},
                    "actors": {"lin": {"foot_contact": {"left": True, "right": False}, "left_foot": [0, 0, 0]}},
                },
            ],
        }
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            director = SoundDirector(output_dir=work / "synth")
            door = director.resolve_clip("door_open", frame=0)
            self.assertEqual(door["source"], "kenney")
            self.assertTrue(door["file"].endswith(".ogg"))
            self.assertTrue(Path(door["file"]).is_file())
            missing = SoundDirector(output_dir=work / "fallback", assets_dir=work / "no_library")
            foot = missing.resolve_clip("footstep_heavy", frame=4)
            self.assertEqual(foot["source"], "procedural")
            self.assertTrue(Path(foot["file"]).is_file())
            unknown = missing.resolve_clip("not_a_real_wav", frame=2)
            self.assertTrue(Path(unknown["file"]).is_file())

            plan = director.design(
                {"scene_type": "med_lab", "fps": 24, "duration_s": 4.0},
                telemetry=telemetry,
                interaction_audit=audit,
                dialogue=[{"start_s": 1.0, "end_s": 2.2, "text": "Readings are off."}],
                music={"state": "tension", "volume": 0.42},
            )
            self.assertEqual(set(plan["buses"]), set(BUSES))
            self.assertEqual(plan["room"]["label"], "crisp small clinical room")
            self.assertEqual(plan["ducking"]["method"], "sidechaincompress")
            self.assertIn("sidechaincompress=", plan["ducking"]["ffmpeg_sidechain"])
            self.assertIn("volume=", plan["ducking"]["ffmpeg_volume"])
            for track in plan["tracks"]:
                self.assertTrue(Path(track["file"]).is_file(), track["file"])
            foot_tracks = [track for track in plan["tracks"] if track.get("foot") == "left"]
            self.assertEqual(len(foot_tracks), 2)
            self.assertGreater(foot_tracks[0]["volume"], foot_tracks[1]["volume"])
            roles = {track["role"] for track in plan["tracks"]}
            self.assertIn("pickup", roles)
            self.assertIn("insert", roles)
            self.assertIn("beep", roles)
            gain = lambda time_s: envelope_gain_at(plan["ducking"]["envelope"], time_s)  # noqa: E731
            self.assertGreater(gain(0.2), 0.95)
            self.assertLessEqual(gain(1.1), 0.32)
            self.assertLessEqual(gain(2.0), 0.32)
            self.assertGreater(gain(3.5), 0.95)
            self.assertGreater(gain(0.93), gain(0.98))
            self.assertGreater(gain(0.98), gain(1.0) - 1e-6)
            self.assertLess(gain(2.25), gain(2.5))
            self.assertLess(gain(2.5), gain(3.2) + 1e-6)
            deltas = [
                abs(plan["ducking"]["envelope"][index + 1]["gain"] - plan["ducking"]["envelope"][index]["gain"])
                for index in range(len(plan["ducking"]["envelope"]) - 1)
            ]
            self.assertLess(max(deltas), 0.55)
        quiet = build_music_duck_envelope(2.0, [])
        self.assertTrue(all(point["gain"] == 1.0 for point in quiet))


class EditorTests(unittest.TestCase):
    def test_j_cut_and_l_cut_timing(self) -> None:
        prelap = cut_timing(48, j_cut_frames=8, fps=24)
        self.assertEqual(prelap["picture_cut_frame"], 48)
        self.assertEqual(prelap["incoming_audio_start_frame"], 40)
        self.assertEqual(prelap["outgoing_audio_end_frame"], 48)
        self.assertAlmostEqual(prelap["audio_prelap_s"], 8 / 24)
        carry = cut_timing(48, l_cut_frames=12, fps=24)
        self.assertEqual(carry["outgoing_audio_end_frame"], 60)
        self.assertEqual(carry["incoming_audio_start_frame"], 48)
        self.assertAlmostEqual(carry["audio_carry_s"], 0.5)
        both = cut_timing(48, j_cut_frames=8, l_cut_frames=12, fps=24)
        self.assertEqual(both["incoming_audio_start_frame"], 40)
        self.assertEqual(both["outgoing_audio_end_frame"], 60)

        built = build_assembly_filter(
            [
                {"file": "a.mp4", "in_frame": 0, "out_frame": 48},
                {"file": "b.mp4", "in_frame": 0, "out_frame": 36},
            ],
            [cut_timing(48, j_cut_frames=8, fps=24)],
            fps=24,
            grade_filter="eq=contrast=1.08:saturation=0.78",
        )
        self.assertEqual(built["timeline"][1]["picture_start_frame"], 48)
        self.assertEqual(built["timeline"][1]["audio_start_frame"], 40)
        self.assertIn("adelay=1667", built["filter_complex"])
        self.assertEqual(built["filter_complex"].count("eq=contrast=1.08:saturation=0.78"), 1)
        carried = build_assembly_filter(
            [
                {"file": "a.mp4", "in_frame": 0, "out_frame": 48},
                {"file": "b.mp4", "in_frame": 0, "out_frame": 36},
            ],
            [cut_timing(48, l_cut_frames=12, fps=24)],
            fps=24,
        )
        self.assertEqual(carried["timeline"][0]["audio_end_frame"], 60)
        self.assertIn("end=2.500000", carried["filter_complex"])

    def test_duplicate_shots_and_pacing(self) -> None:
        decision = reject_duplicate_shots(
            [
                {"id": "a", "shot_type": "insert", "equipment_id": "console_a"},
                {"id": "b", "shot_type": "insert", "equipment_id": "console_a"},
                {"id": "c", "shot_type": "close_up", "equipment_id": "console_a"},
            ]
        )
        self.assertEqual([shot["id"] for shot in decision["kept"]], ["a", "c"])
        self.assertEqual(decision["rejected"][0]["id"], "b")
        self.assertEqual(decision["rejected"][0]["reason"], "repetitive_equipment_cut")

        dialogue = apply_pacing_rules(
            [{
                "shot_id": "d",
                "shot_type": "medium",
                "intent": "dialogue",
                "in_frame": 20,
                "out_frame": 50,
                "line_in": 20,
                "line_out": 50,
            }]
        )
        self.assertEqual(dialogue[0]["in_frame"], 12)
        self.assertEqual(dialogue[0]["out_frame"], 60)
        held = apply_pacing_rules(
            [{
                "shot_id": "hit",
                "in_frame": 0,
                "out_frame": 30,
                "event": "module_install",
                "event_frame": 24,
            }]
        )
        self.assertEqual(held[0]["out_frame"], 36)
        self.assertTrue(held[0]["hold"])
        entered = apply_pacing_rules(
            [{
                "in_frame": 14,
                "out_frame": 40,
                "action_start_frame": 10,
                "action_phase": "initiate",
                "initiation_frames": 8,
            }]
        )
        self.assertEqual(entered[0]["in_frame"], 10)
        self.assertEqual(entered[0]["out_frame"], 40)
        left = apply_pacing_rules(
            [{
                "in_frame": 0,
                "out_frame": 12,
                "action_start_frame": 10,
                "action_phase": "initiate",
                "initiation_frames": 8,
            }]
        )
        self.assertEqual(left[0]["out_frame"], 18)

    def test_scene_grade_is_shared_by_every_shot(self) -> None:
        scene = {
            "scene_type": "command_deck",
            "style_id": "cinematic_scifi",
            "lighting_preset": "cold_industrial",
        }
        grade = resolve_scene_grade(scene)
        self.assertEqual(grade["style_id"], "cinematic_scifi")
        self.assertEqual(grade["preset_id"], "cold_industrial")
        filt = scene_color_grade_filter(scene)
        self.assertIn("contrast=1.08", filt)
        self.assertIn("saturation=0.78", filt)
        self.assertIn("colortemperature=temperature=5730", filt)
        self.assertIn("vignette=", filt)
        self.assertIn("exposure=exposure=", filt)
        direct = build_color_grade_filter(
            {
                "exposure": 0.92,
                "contrast": 1.08,
                "temperature": -0.35,
                "saturation": 0.78,
                "vignette": 0.18,
                "lut": "D:/grades/look.cube",
            }
        )
        self.assertIn("lut3d=file=", direct)
        self.assertIn("contrast=1.08", direct)
        edit = assemble_edit(
            [
                {
                    "shot_id": "wide",
                    "shot_type": "wide",
                    "intent": "establish",
                    "in_frame": 0,
                    "out_frame": 48,
                },
                {
                    "shot_id": "line",
                    "shot_type": "close_up",
                    "intent": "dialogue",
                    "in_frame": 0,
                    "out_frame": 36,
                    "line_in": 8,
                    "line_out": 28,
                    "listener": "chen",
                },
            ],
            scene=scene,
            fps=24,
        )
        self.assertEqual(edit["grade_filter"], filt)
        self.assertGreaterEqual(len(edit["shots"]), 2)
        self.assertEqual({shot["grade_filter"] for shot in edit["shots"]}, {filt})
        self.assertTrue(any(shot.get("role") == "reaction" for shot in edit["shots"]))
        rejected = assemble_edit(
            [
                {"shot_id": "a", "shot_type": "insert", "equipment_id": "console", "in_frame": 0, "out_frame": 24, "intent": "insert"},
                {"shot_id": "b", "shot_type": "insert", "equipment_id": "console", "in_frame": 0, "out_frame": 24, "intent": "insert"},
            ],
            scene=scene,
            fps=24,
        )
        self.assertTrue(any(item["shot_id"] == "b" for item in rejected["rejected"]))
        self.assertTrue(all(shot["grade_filter"] == rejected["grade_filter"] for shot in rejected["shots"]))


class MuxTests(unittest.TestCase):
    def test_classic_plan_is_unchanged_and_cinematic_targets_broadcast_loudness(self) -> None:
        classic = build_mix_plan(
            [{"file": "voice.wav", "start_ms": 0, "volume": 1, "loop": False}],
            1.0,
        )
        self.assertNotIn("loudnorm", classic.filter_complex)
        self.assertNotIn("amix", classic.filter_complex)
        self.assertNotIn("sidechaincompress", classic.filter_complex)
        self.assertIn("volume=1.000", classic.filter_complex)
        command = build_ffmpeg_command("ffmpeg", Path("in.avi"), classic, Path("out.mp4"))
        self.assertNotIn("-vf", command)
        parsed = parse_mux_args(["take.avi", "stage.json", "out.mp4"])
        self.assertFalse(parsed["loudnorm"])
        flagged = parse_mux_args(["--loudnorm", "take.avi", "stage.json", "out.mp4"])
        self.assertTrue(flagged["loudnorm"])
        with self.assertRaises(SystemExit) as raised:
            parse_mux_args(["take.avi", "out.mp4"])
        self.assertIn("<video.avi> <stage.json> <output.mp4>", str(raised.exception))

        grade = {
            "exposure": 0.92,
            "contrast": 1.08,
            "temperature": -0.35,
            "saturation": 0.78,
            "vignette": 0.18,
        }
        plan = build_cinematic_mix_plan(
            [
                {"file": "dlg.wav", "start_ms": 200, "volume": 1, "loop": False, "bus": "dialogue", "kind": "dialogue"},
                {"file": "mus.wav", "start_ms": 0, "volume": 0.4, "loop": False, "bus": "music", "kind": "tension"},
            ],
            2.0,
            grade,
        )
        self.assertIn(LOUDNORM_FILTER, plan.filter_complex)
        self.assertIn("loudnorm=I=-14:TP=-1:LRA=11", plan.filter_complex)
        self.assertIn("TP=-1", plan.filter_complex)
        self.assertIn("LRA=11", plan.filter_complex)
        self.assertIn("sidechaincompress=", plan.filter_complex)
        self.assertIn("equalizer=", plan.filter_complex)
        self.assertIn("acompressor=", plan.filter_complex)
        self.assertTrue(any("anoisesrc" in part for part in plan.input_args))
        self.assertIn("contrast=1.08", plan.video_filters)
        self.assertIn("saturation=0.78", plan.video_filters)
        self.assertIn("colortemperature=temperature=5730", plan.video_filters)

    def test_ffmpeg_classic_and_cinematic_smoke(self) -> None:
        binary = ffmpeg_executable()
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            avi = work / "tiny.avi"
            voice = work / "voice.wav"
            music = work / "music.wav"
            stage_path = work / "stage.json"
            classic = work / "classic.mp4"
            cinematic = work / "cinematic.mp4"
            _tone(voice, 0.35, freq=440.0)
            _tone(music, 0.6, freq=110.0)
            source = subprocess.run(
                [
                    binary, "-y", "-nostdin", "-f", "lavfi", "-i",
                    "color=c=0x203040:s=160x120:r=24:d=0.5",
                    "-c:v", "mpeg4", "-q:v", "3", "-an", str(avi),
                ],
                text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
            )
            self.assertEqual(source.returncode, 0, source.stderr[-1500:])
            picture = probe_video_duration(binary, avi)
            stage_path.write_text(json.dumps({
                "fps": 24,
                "total_frames": 12,
                "audio": [
                    {"file": str(voice), "start_ms": 80, "volume": 1.0, "loop": False},
                    {"file": str(music), "start_ms": 0, "volume": 0.35, "loop": False},
                ],
            }), encoding="utf-8")
            mux(avi, stage_path, classic, binary)
            self._assert_playable(binary, classic, picture)
            stage_path.write_text(json.dumps({
                "fps": 24,
                "total_frames": 12,
                "audio": [
                    {"file": str(voice), "start_ms": 80, "volume": 1.0, "loop": False, "bus": "dialogue", "kind": "dialogue"},
                    {"file": str(music), "start_ms": 0, "volume": 0.45, "loop": False, "bus": "music", "kind": "tension"},
                ],
            }), encoding="utf-8")
            mux(
                avi,
                stage_path,
                cinematic,
                binary,
                cinematic_mix=True,
                grade={
                    "exposure": 0.92,
                    "contrast": 1.08,
                    "temperature": -0.35,
                    "saturation": 0.78,
                    "vignette": 0.12,
                },
            )
            self._assert_playable(binary, cinematic, picture)

    def _assert_playable(self, binary: str, path: Path, picture: float) -> None:
        self.assertTrue(path.is_file())
        self.assertGreater(path.stat().st_size, 500)
        info = subprocess.run(
            [binary, "-hide_banner", "-nostdin", "-i", str(path)],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        text = info.stderr
        self.assertIn("Video: h264", text)
        self.assertIn("Audio: aac", text)
        self.assertIn("48000 Hz", text)
        duration = probe_video_duration(binary, path)
        self.assertAlmostEqual(duration, picture, delta=0.08)


class GodotVfxLibraryTests(unittest.TestCase):
    def test_vfx_library_parses_in_headless_godot(self) -> None:
        self.assertTrue(GODOT.is_file(), f"godot console not found: {GODOT}")
        script = ROOT / "godot3d" / "player" / "cinematic" / "vfx_library.gd"
        self.assertTrue(script.is_file())
        checked = subprocess.run(
            [
                str(GODOT),
                "--path", str(ROOT / "godot3d"),
                "--headless",
                "--check-only",
                "--script", "res://player/cinematic/vfx_library.gd",
            ],
            text=True, encoding="utf-8", errors="replace",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        output = (checked.stdout or "") + (checked.stderr or "")
        self.assertEqual(checked.returncode, 0, output[-2500:])
        self.assertNotIn("Parse Error", output)
        self.assertNotIn("SCRIPT ERROR", output)
        with tempfile.TemporaryDirectory() as temporary:
            probe = Path(temporary) / "probe_vfx.gd"
            probe.write_text(
                "\n".join([
                    "extends SceneTree",
                    "func _init() -> void:",
                    "\tvar lib = load(\"res://player/cinematic/vfx_library.gd\").new()",
                    "\tlib.setup_rig()",
                    "\tvar anomaly: Dictionary = lib.transition_equipment(\"anomaly\", 8, \"pulse\")",
                    "\tvar alert: Dictionary = lib.transition_equipment(\"alert\", 16, \"alarm\")",
                    "\tif str(anomaly[\"emissive\"]) != \"#44C8E2\":",
                    "\t\tpush_error(\"anomaly color\")",
                    "\t\tquit(2)",
                    "\tif str(alert[\"emissive\"]) != \"#EF4237\":",
                    "\t\tpush_error(\"alert color\")",
                    "\t\tquit(3)",
                    "\tif int(lib.active_particle_amount()) != 0:",
                    "\t\tpush_error(\"unsolicited particles\")",
                    "\t\tquit(4)",
                    "\tlib.apply_plan({",
                    "\t\t\"equipment_state\": \"alert\",",
                    "\t\t\"effects\": {",
                    "\t\t\t\"contact_sparks\": {\"enabled\": true, \"motivated\": true, \"amount\": 8, \"one_shot\": true},",
                    "\t\t\t\"air_dust\": {\"enabled\": true, \"motivated\": false, \"amount\": 40},",
                    "\t\t\t\"energy_arc\": {\"enabled\": true, \"motivated\": true, \"amount\": 6, \"emissive\": \"#EF4237\"},",
                    "\t\t},",
                    "\t})",
                    "\tif lib.get_node(\"air_dust\").emitting:",
                    "\t\tpush_error(\"dust without motivation\")",
                    "\t\tquit(5)",
                    "\tif not lib.get_node(\"energy_arc\").emitting:",
                    "\t\tpush_error(\"arc stayed off\")",
                    "\t\tquit(6)",
                    "\tlib.free()",
                    "\tquit(0)",
                    "",
                ]),
                encoding="utf-8",
            )
            ran = subprocess.run(
                [str(GODOT), "--path", str(ROOT / "godot3d"), "--headless", "--script", str(probe)],
                text=True, encoding="utf-8", errors="replace",
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
            )
        runtime = (ran.stdout or "") + (ran.stderr or "")
        self.assertEqual(ran.returncode, 0, runtime[-2500:])
        self.assertNotIn("Parse Error", runtime)
        self.assertNotIn("SCRIPT ERROR", runtime)


if __name__ == "__main__":
    unittest.main()
