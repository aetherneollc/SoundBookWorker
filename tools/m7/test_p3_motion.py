"""P3 coverage for semantic performance, golden frames, motion tests, and QC."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from renderer.m7.performance_director import (  # noqa: E402
    PERSONA_IDS,
    PerformanceDirector,
)
from tools.m7.golden_frames import GoldenFrameCompiler  # noqa: E402
from tools.m7.motion_tests import MOTION_TESTS, TEST_IDS, MotionTestCompiler  # noqa: E402
from tools.qc_pipeline import (  # noqa: E402
    CINEMATIC_HAND_CONTACT_M,
    CINEMATIC_SOCKET_ERROR_M,
    CINEMATIC_STANCE_SLIDE_M,
    run_qc,
)


def _check(report: dict, check_id: str) -> dict:
    for check in report["checks"]:
        if check["id"] == check_id:
            return check
    raise AssertionError(check_id)


class PerformanceDirectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.director = PerformanceDirector(fps=24)

    def test_named_personas_have_distinct_acting_defaults(self):
        self.assertTrue(self.director.assert_distinct_lead_personas())
        defaults = [
            self.director.persona_defaults(persona_id)
            for persona_id in PERSONA_IDS
        ]
        self.assertEqual(len({item["stride_speed_m_s"] for item in defaults}), 4)
        self.assertEqual(len({item["posture_signature"] for item in defaults}), 4)
        self.assertEqual(len({item["gesture_cadence_s"] for item in defaults}), 4)
        self.assertEqual(len({item["idle_timing_s"] for item in defaults}), 4)
        self.assertEqual(len({item["runtime_gait"] for item in defaults}), 4)

    def test_major_action_has_anticipation_and_lead_lag_overlap(self):
        plan = self.director.plan(
            "linlan",
            "inspect_console",
            persona_id="linlan",
            duration_s=4,
            prop_id="console",
        )
        self.assertTrue(self.director.validate_plan(plan))
        anticipation = next(
            item
            for item in plan["intent_sequence"]
            if item["intent_id"] == "anticipation"
        )
        frames = round(anticipation["duration_s"] * 24)
        self.assertGreaterEqual(frames, 6)
        self.assertLessEqual(frames, 10)
        starts = {
            item["gesture_id"]: item["start_s"] for item in plan["gestures"]
        }
        self.assertLess(starts["head_lead"], starts["shoulders_overlap"])
        self.assertLess(starts["shoulders_overlap"], starts["arms_overlap"])
        self.assertLess(starts["arms_overlap"], starts["torso_follow"])
        self.assertLessEqual(
            plan["gaze_targets"][0]["start_s"], starts["head_lead"]
        )

    def test_handoff_and_insert_use_eleven_stages(self):
        handoff_plan = self.director.plan(
            "chen",
            "handoff_module",
            persona_id="chen",
            duration_s=5,
            partner_id="dr_su",
            prop_id="spare_sensor",
        )
        self.assertEqual(len(handoff_plan["interaction_phases"]), 11)
        self.assertIn(
            "mutual_contact",
            [item["phase_id"] for item in handoff_plan["interaction_phases"]],
        )
        timeline = self.director.build_handoff_timeline(
            giver_id="chen",
            receiver_id="dr_su",
            prop_id="spare_sensor",
        )
        self.assertEqual(len(timeline["stages"]), 11)
        contact, release = timeline["mutual_contact_window"]
        self.assertGreaterEqual(release - contact, 5)
        self.assertEqual(timeline["prop_timeline"]["contact_frame"], contact)

        install = self.director.build_install_timeline(
            actor_id="linlan", prop_id="spare_sensor"
        )
        self.assertEqual(len(install["stages"]), 11)
        self.assertGreaterEqual(install["online_frame"], install["lock_frame"] + 4)

    def test_combat_is_one_synchronized_nonlooping_exchange(self):
        combat = self.director.build_combat_timeline(
            attacker_id="chen", defender_id="linlan"
        )
        self.assertFalse(combat["loop"])
        self.assertGreaterEqual(combat["minimum_separation_m"], 0.85)
        impact = combat["impact_frame"]
        attacker = {item["phase"]: item for item in combat["attacker"]}
        defender = {item["phase"]: item for item in combat["defender"]}
        self.assertEqual(attacker["strike"]["to"], impact + 1)
        self.assertEqual(defender["dodge_or_block"]["to"], impact + 1)
        self.assertEqual(defender["impact_reaction"]["from"], impact + 1)

    def test_dialogue_listener_is_not_a_static_idle_loop(self):
        plan = self.director.plan(
            "dr_su",
            "dialogue_listen",
            persona_id="dr_su",
            duration_s=6,
            partner_id="chen",
        )
        gesture_ids = {item["gesture_id"] for item in plan["gestures"]}
        self.assertIn("listener_nod", gesture_ids)
        self.assertIn("listener_micro_reaction", gesture_ids)
        self.assertGreaterEqual(len(plan["gaze_targets"]), 3)
        self.assertGreaterEqual(len(plan["expression_keys"]), 3)


class GoldenAndMotionManifestTests(unittest.TestCase):
    def test_all_twelve_golden_manifests_are_cinematic_and_physical(self):
        manifests = GoldenFrameCompiler(
            emit_asset_warnings=False
        ).build_all_manifests()
        self.assertEqual(len(manifests), 12)
        self.assertEqual(manifests[0]["id"], "gf_01_corridor_wide")
        self.assertEqual(manifests[-1]["id"], "gf_12_layered_climax")
        for manifest in manifests:
            stage = manifest["stage3d"]
            self.assertEqual(stage["production_profile"], "cinematic")
            self.assertEqual((stage["width"], stage["height"]), (1920, 1080))
            self.assertEqual(stage["total_frames"], 24)
            self.assertEqual(stage["sample_frames"], [20])
            self.assertEqual(stage["camera_sensor_width_mm"], 36.0)
            shot = stage["shots"][0]
            self.assertEqual(
                shot["focal_length_mm"],
                float(manifest["frame"]["focal_length_mm"]),
            )
            rig = shot["shot_lighting"]
            for role in ("key", "fill", "rim", "practicals", "background", "accent"):
                self.assertIn(role, rig)
            for actor in stage["actors"].values():
                self.assertIn("asset_approved", actor)
                if not actor["asset_approved"]:
                    self.assertTrue(actor["asset_fallback"])
                    self.assertIn("NOT marked approved", actor["asset_warning"])

    def test_all_ten_motion_specs_have_exact_duration_and_contracts(self):
        specs = MotionTestCompiler().build_all_specs()
        self.assertEqual(tuple(specs), TEST_IDS)
        self.assertEqual(set(specs), set(MOTION_TESTS))
        for test_id, spec in specs.items():
            expected_s = MOTION_TESTS[test_id]["duration_s"]
            self.assertEqual(spec["duration_s"], expected_s)
            self.assertEqual(spec["stage3d"]["total_frames"], expected_s * 24)
            self.assertEqual(spec["stage3d"]["production_profile"], "cinematic")
            self.assertTrue(spec["requirements"])
        handoff = specs["TEST_C"]["stage3d"]["motion_test"][
            "interaction_contracts"
        ]["handoff"]
        self.assertEqual(len(handoff["stages"]), 11)
        combat = specs["TEST_G"]["stage3d"]["motion_test"][
            "interaction_contracts"
        ]["combat"]
        self.assertFalse(combat["loop"])
        alert = specs["TEST_H"]["stage3d"]
        self.assertIn("red_alert", [item["type"] for item in alert["events"]])
        self.assertTrue(alert["motion_test"]["sound_cues"])
        continuity = specs["TEST_J"]["stage3d"]["motion_test"]["continuity"]
        self.assertEqual(
            [item["set"] for item in continuity["segments"]],
            ["corridor", "anomaly_bay"],
        )
        self.assertIn("model", continuity["locked_fields"])
        self.assertIn("costume_id", continuity["locked_fields"])
        self.assertEqual(
            [item["set"]["set_id"] for item in specs["TEST_J"]["stage3d"]["set_segments"]],
            ["corridor", "anomaly_bay"],
        )


class CinematicQcThresholdTests(unittest.TestCase):
    def _stage(self) -> dict:
        return {
            "version": 1,
            "renderer": "godot3d",
            "production_profile": "cinematic",
            "fps": 24,
            "total_frames": 3,
            "actors": {},
            "props": {
                "key_module": {
                    "kind": "module",
                    "timeline": [
                        {
                            "from": 0,
                            "to": 3,
                            "action": "held",
                            "actor": "linlan",
                        }
                    ],
                }
            },
            "shots": [],
            "captions": [],
        }

    @staticmethod
    def _rows(
        *,
        hand_gap: float = 0.015,
        slide_step: float = 0.020,
        socket_error: float | None = None,
        orientation: float | None = None,
    ) -> dict:
        rows = []
        for frame in range(3):
            prop = {
                "owner": "linlan",
                "position": [0.0, 1.0, 0.0],
                "hand_gap_m": hand_gap,
                "state": "held",
            }
            if socket_error is not None:
                prop.update(
                    {
                        "owner": "console_socket",
                        "state": "locked",
                        "causal_state": "locked",
                        "socket_err_m": socket_error,
                        "module_to_socket_m": socket_error,
                        "socket_orientation_error_deg": orientation,
                    }
                )
            rows.append(
                {
                    "frame": frame,
                    "actors": {
                        "linlan": {
                            "left_foot": [frame * slide_step, 0.0, 0.0],
                            "right_foot": [0.0, 0.2, 0.1],
                            "clips": ["walk"],
                        }
                    },
                    "props": {"key_module": prop},
                }
            )
        return {"version": 1, "frames": rows}

    def test_cinematic_thresholds_auto_enable_and_accept_boundaries(self):
        report = run_qc(self._stage(), self._rows())
        self.assertTrue(report["inputs"]["cinematic_thresholds"])
        self.assertEqual(
            _check(report, "cinematic_prop_contact")["threshold_m"],
            CINEMATIC_HAND_CONTACT_M,
        )
        self.assertEqual(
            _check(report, "cinematic_stance_slide")["threshold_m_per_frame"],
            CINEMATIC_STANCE_SLIDE_M,
        )
        self.assertEqual(
            _check(report, "cinematic_prop_contact")["status"], "PASS"
        )
        self.assertEqual(
            _check(report, "cinematic_stance_slide")["status"], "PASS"
        )

    def test_15mm_contact_socket_and_20mm_slide_fail_above_boundary(self):
        contact = run_qc(
            self._stage(),
            self._rows(hand_gap=CINEMATIC_HAND_CONTACT_M + 0.0001),
        )
        self.assertEqual(
            _check(contact, "cinematic_prop_contact")["status"], "FAIL"
        )

        socket_stage = self._stage()
        socket_stage["props"]["key_module"]["timeline"] = [
            {
                "from": 0,
                "to": 3,
                "action": "install_into_socket",
                "actor": "linlan",
            }
        ]
        socket = run_qc(
            socket_stage,
            self._rows(
                socket_error=CINEMATIC_SOCKET_ERROR_M + 0.0001,
                orientation=5.1,
            ),
        )
        self.assertEqual(
            _check(socket, "cinematic_socket_insertion")["status"], "FAIL"
        )
        messages = "\n".join(
            item["message"]
            for item in _check(socket, "cinematic_socket_insertion")["issues"]
        )
        self.assertIn("insertion error", messages)
        self.assertIn("orientation error", messages)

        slide = run_qc(
            self._stage(),
            self._rows(slide_step=CINEMATIC_STANCE_SLIDE_M + 0.0001),
        )
        self.assertEqual(
            _check(slide, "cinematic_stance_slide")["status"], "FAIL"
        )

    def test_license_gate_requires_literal_production_allowed_true(self):
        stage = self._stage()
        stage["actors"] = {
            "linlan": {"model": "assets/approved/characters/linlan.glb"}
        }
        with tempfile.TemporaryDirectory() as tmp:
            registry_path = Path(tmp) / "registry.json"
            registry_path.write_text(
                json.dumps(
                    {
                        "assets": [
                            {
                                "asset_id": "linlan",
                                "path": "assets/approved/characters/linlan.glb",
                                "production_allowed": False,
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            report = run_qc(
                stage,
                self._rows(),
                registry=registry_path,
                license_manifest={},
            )
        gate = _check(report, "asset_license_gate")
        self.assertEqual(gate["status"], "FAIL")
        self.assertIn("production_allowed != True", gate["issues"][0]["message"])


if __name__ == "__main__":
    unittest.main()

