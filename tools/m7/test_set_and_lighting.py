"""Regression tests for M7 cinematic sets, lighting, and physical lenses."""
from __future__ import annotations

import copy
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from renderer.cinematic_director import (
    CANONICAL_FOCAL_LENGTHS_MM,
    DEFAULT_SENSOR_HEIGHT_MM,
    DEFAULT_SENSOR_WIDTH_MM,
    CinematicDirector,
    check_continuity_180,
    focal_length_to_vfov,
    vfov_to_focal_length,
)
from renderer.m7.lighting_director import (
    AMBIENT_MAX,
    AMBIENT_MIN,
    EXPECTED_PRESET_IDS,
    LightingDirector,
)
from renderer.m7.set_designer import (
    CORE_SCIFI_SETS,
    CinematicSetDesigner,
    validate_set_layout,
    validate_visual_diversity,
)


class CinematicSetDesignerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.designer = CinematicSetDesigner()
        cls.names = CORE_SCIFI_SETS + ("urban_office", "ancient_ruins")
        cls.specs = {
            name: cls.designer.design(name).to_stage3d_set()
            for name in cls.names
        }

    def test_all_sets_emit_exact_assembler_contract_and_validate(self) -> None:
        required = {
            "modules",
            "hero_props",
            "practical_fixtures",
            "foreground_elements",
            "architecture",
            "bounds",
            "camera_bounds",
            "anchors",
            "obstacles",
            "walk_paths",
            "camera_zones",
            "visual_signature",
            "backdrop",
        }
        for name, spec in self.specs.items():
            with self.subTest(set_name=name):
                self.assertTrue(required.issubset(spec))
                report = validate_set_layout(spec)
                self.assertTrue(report["valid"], report["issues"])
                self.assertTrue(report["zero_floating_props"])
                self.assertTrue(report["zero_overlaps"])
                self.assertTrue(report["actor_obstacle_clear"])
                self.assertTrue(report["walk_path_exists"])
                self.assertTrue(report["operator_stance_clear"])
                self.assertTrue(report["camera_sightlines_clear"])

    def test_core_scifi_rooms_have_required_distinct_architecture(self) -> None:
        corridor = self.specs["corridor"]
        cmin, cmax = corridor["bounds"]["min"], corridor["bounds"]["max"]
        self.assertEqual(
            [round(cmax[i] - cmin[i], 1) for i in range(3)],
            [3.8, 3.6, 16.0],
        )
        ribs = next(
            item for item in corridor["modules"] if item["id"] == "heavy_rib_repeat"
        )
        self.assertGreaterEqual(len(ribs["instances"]), 6)

        med = self.specs["med_lab"]
        self.assertIn("#C6D6DC", med["visual_signature"]["palette"])
        self.assertTrue(
            any(item["id"] == "glass_partition" for item in med["foreground_elements"])
        )

        deck = self.specs["command_deck"]
        dmin, dmax = deck["bounds"]["min"], deck["bounds"]["max"]
        self.assertEqual(
            [round(dmax[i] - dmin[i], 1) for i in range(3)],
            [14.0, 5.0, 12.0],
        )
        self.assertTrue(deck["architecture"]["front_window"])

        anomaly = self.specs["anomaly_bay"]
        states = anomaly["visual_signature"]["states"]
        self.assertEqual(states["normal"]["accent"], "#44C8E2")
        self.assertEqual(states["alert"]["accent"], "#EF4237")
        self.assertTrue(
            any(item["kind"] == "anomaly_core" for item in anomaly["hero_props"])
        )

    def test_visual_diversity_alias_and_asset_discovery(self) -> None:
        diversity = validate_visual_diversity(
            [self.designer.design(name) for name in CORE_SCIFI_SETS]
        )
        self.assertTrue(diversity["valid"], diversity["issues"])
        self.assertEqual(diversity["unique_silhouettes"], 4)
        self.assertEqual(diversity["unique_scales"], 4)
        alias = self.designer.design("observation_bay").to_stage3d_set()
        self.assertEqual(alias["set_id"], "anomaly_bay")
        if self.designer.discovered_assets:
            used = sum(
                len(spec["visual_signature"]["licensed_glb_dressing"])
                for spec in self.specs.values()
            )
            self.assertGreater(used, 0)


class LightingDirectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.set_designer = CinematicSetDesigner()
        cls.director = LightingDirector()

    def test_all_nine_presets_load_with_disciplined_ambient(self) -> None:
        self.assertEqual(set(self.director.preset_ids), set(EXPECTED_PRESET_IDS))
        self.assertEqual(len(self.director.presets), 9)
        for preset_id, preset in self.director.presets.items():
            with self.subTest(preset_id=preset_id):
                self.assertGreaterEqual(preset["ambient"]["energy"], AMBIENT_MIN)
                self.assertLessEqual(preset["ambient"]["energy"], AMBIENT_MAX)

    def test_plan_locks_key_aims_rim_and_disables_close_fog(self) -> None:
        scene = self.set_designer.design("corridor")
        shots = [
            {
                "id": "wide",
                "type": "wide",
                "primary_subject_position": [0.0, 1.45, 0.0],
                "cameras": [{"pos": [0.0, 1.7, 6.0], "look_at": [0.0, 1.45, 0.0]}],
            },
            {
                "id": "close",
                "type": "close_up",
                "lighting_preset": "high_contrast_drama",
                "primary_subject_position": [0.0, 1.45, 0.0],
                "cameras": [{"pos": [1.2, 1.5, 2.2], "look_at": [0.0, 1.45, 0.0]}],
            },
            {
                "id": "alarm",
                "type": "medium",
                "alarm": True,
                "primary_subject_position": [0.0, 1.45, 0.0],
                "cameras": [{"pos": [-1.4, 1.6, 2.8], "look_at": [0.0, 1.45, 0.0]}],
            },
        ]
        plan = self.director.plan_scene_lighting(scene, shots, {})
        key_dirs = [tuple(shot["key"]["dir"]) for shot in plan["shots"]]
        self.assertEqual(len(set(key_dirs)), 1)
        self.assertFalse(plan["by_shot"]["close"]["fog"]["enabled"])
        self.assertFalse(plan["by_shot"]["close"]["fog_enabled"])
        self.assertEqual(plan["by_shot"]["alarm"]["preset_id"], "red_alert")
        self.assertTrue(plan["by_shot"]["alarm"]["alert_active"])

        close = plan["by_shot"]["close"]
        to_camera = [
            close["camera"][0] - close["subject"][0],
            -0.2,
            close["camera"][2] - close["subject"][2],
        ]
        norm = math.sqrt(sum(value * value for value in to_camera))
        expected = [value / norm for value in to_camera]
        self.assertGreater(
            sum(close["rim"]["dir"][i] * expected[i] for i in range(3)),
            0.999,
        )
        audit = self.director.audit_lighting_plan(plan)
        self.assertTrue(audit["valid"], audit["issues"])
        self.assertTrue(audit["key_direction_locked"])
        self.assertTrue(audit["close_up_fog_off"])
        self.assertTrue(audit["red_discipline"])


class PhysicalLensAndContinuityTests(unittest.TestCase):
    @staticmethod
    def _base_beat(beat_id: str, preferred_shot: str) -> dict:
        return {
            "beat_id": beat_id,
            "duration": 2.0,
            "speaker": "alice",
            "listener": "bob",
            "preferred_shot": preferred_shot,
            "actor_positions": {
                "alice": [-1.0, 0.0, 0.0],
                "bob": [1.0, 0.0, 0.0],
            },
            "actor_facings": {"alice": [1.0, 0.0], "bob": [-1.0, 0.0]},
            "room_bounds": {"min": [-6.0, 0.0, -5.0], "max": [6.0, 3.6, 5.0]},
            "obstacles": [],
        }

    def test_full_frame_vfov_math_round_trips(self) -> None:
        self.assertEqual(DEFAULT_SENSOR_WIDTH_MM, 36.0)
        self.assertEqual(DEFAULT_SENSOR_HEIGHT_MM, 20.25)
        for focal in (22.0, 30.0, 45.0, 50.0, 85.0, 90.0):
            vfov = focal_length_to_vfov(focal)
            self.assertAlmostEqual(vfov_to_focal_length(vfov), focal, places=9)

    def test_every_shot_and_cut_emits_canonical_physical_lens(self) -> None:
        director = CinematicDirector()
        for shot_type, focal in CANONICAL_FOCAL_LENGTHS_MM.items():
            with self.subTest(shot_type=shot_type):
                director.reset_state()
                beat = self._base_beat(f"lens_{shot_type}", shot_type)
                if shot_type == "tracking":
                    beat["actor_end_positions"] = {"alice": [-0.2, 0.0, 1.8]}
                    beat["action"] = "walk"
                if shot_type == "insert":
                    beat["prop_event"] = {
                        "prop_id": "sensor",
                        "event": "inspect",
                        "position": [0.0, 1.0, 0.0],
                    }
                shot = director.plan_beat(beat)
                self.assertEqual(shot["focal_length_mm"], focal)
                self.assertEqual(shot["sensor_width_mm"], 36.0)
                cut = shot["cameras"][0]
                self.assertEqual(cut["focal_length_mm"], focal)
                self.assertEqual(cut["sensor_width_mm"], 36.0)
                for keyframe in shot["camera"]["keyframes"]:
                    self.assertEqual(keyframe["focal_length_mm"], focal)
                    self.assertEqual(keyframe["sensor_width_mm"], 36.0)
                if focal < 35.0:
                    self.assertFalse(shot["director_meta"]["wide_lens_face_guard"])
                    self.assertGreaterEqual(
                        shot["director_meta"]["wide_lens_face_distance_m"], 1.8
                    )

    def test_180_degree_continuity_checker(self) -> None:
        director = CinematicDirector()
        shots = director.plan_sequence(
            [
                self._base_beat("a", "two_shot"),
                self._base_beat("b", "over_the_shoulder"),
                self._base_beat("c", "close_up"),
            ],
            enable_cutaways=False,
        )
        self.assertTrue(check_continuity_180(shots))
        broken = copy.deepcopy(shots)
        broken[-1]["axis_side"] *= -1
        self.assertFalse(check_continuity_180(broken))


if __name__ == "__main__":
    unittest.main()

