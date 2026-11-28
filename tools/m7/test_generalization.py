"""M7.18 checks: five cinematic suites compile with distinct art, sets, and timing."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from renderer.prepare_stage3d import DEMO_LINES, DEMO_SHOTS
from tools.m7.generalization_suite import SUITE_IDS, TARGET_SECONDS, compile_all, resume_render_plan


class GeneralizationSuiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.suites = compile_all()

    def test_all_five_suites_compile(self) -> None:
        self.assertEqual(list(self.suites), list(SUITE_IDS))
        for suite_id, suite in self.suites.items():
            with self.subTest(suite=suite_id):
                self.assertEqual(suite["renderer"], "godot3d")
                self.assertEqual(suite["production_profile"], "cinematic")
                self.assertEqual(suite["render_tier"], "STANDARD")
                self.assertEqual(suite["style_id"], suite["style_bible"]["style_id"])
                self.assertIn(suite["planner"], {"cinematic_director", "director_ir"})
                self.assertEqual(len(suite["checkpoints"]), len(suite["scenes"]))
                self.assertIsNone(suite["checkpoints"][0]["depends_on"])
                for previous, checkpoint in zip(suite["checkpoints"], suite["checkpoints"][1:]):
                    self.assertEqual(checkpoint["depends_on"], previous["checkpoint_id"])
                for scene in suite["scenes"]:
                    manifest = scene["manifest"]
                    self.assertEqual(manifest["renderer"], "godot3d")
                    self.assertEqual(manifest["production_profile"], "cinematic")
                    self.assertEqual(manifest["style_id"], suite["style_id"])
                    self.assertEqual(manifest["render_tier"], "STANDARD")
                    self.assertTrue(scene["shots"])
                    self.assertIn("director_meta", scene["shots"][0])
                    self.assertTrue(scene["shots"][0].get("cameras") or scene["shots"][0].get("camera"))

    def test_expected_durations(self) -> None:
        for suite_id, target in TARGET_SECONDS.items():
            duration = self.suites[suite_id]["duration_seconds"]
            with self.subTest(suite=suite_id):
                if suite_id == "full_episode_10m":
                    self.assertGreaterEqual(duration, 480.0)
                    self.assertLessEqual(duration, 720.0)
                    self.assertAlmostEqual(duration, target, delta=1.0)
                else:
                    self.assertAlmostEqual(duration, target, delta=1.0)
                self.assertAlmostEqual(
                    duration,
                    sum(scene["duration_seconds"] for scene in self.suites[suite_id]["scenes"]),
                    delta=0.01,
                )

    def test_distinct_style_bibles_and_set_architectures(self) -> None:
        new = self.suites["scifi_new_60s"]
        remake = self.suites["scifi_remake_3m"]
        urban = self.suites["urban_60s"]
        historical = self.suites["historical_60s"]
        full = self.suites["full_episode_10m"]

        self.assertEqual(new["style_id"], "cinematic_scifi")
        self.assertEqual(remake["style_id"], "cinematic_scifi")
        self.assertEqual(full["style_id"], "cinematic_scifi")
        self.assertEqual(urban["style_id"], "stylized_urban")
        self.assertEqual(historical["style_id"], "stylized_historical")
        self.assertIsNot(new["style_bible"], remake["style_bible"])
        signatures = {
            (
                suite["style_bible"]["style_id"],
                suite["style_bible"]["palette"]["primary"],
                suite["style_bible"]["architecture_language"],
            )
            for suite in (new, urban, historical)
        }
        self.assertEqual(len(signatures), 3)
        self.assertNotEqual(new["style_bible"]["genre"], urban["style_bible"]["genre"])
        self.assertNotEqual(urban["style_bible"]["genre"], historical["style_bible"]["genre"])

        self.assertEqual(new["set_ids"], ["corridor", "command_deck", "med_lab"])
        self.assertNotIn("anomaly_bay", new["set_ids"])
        self.assertEqual(remake["set_ids"], ["corridor", "med_lab", "command_deck", "anomaly_bay"])
        self.assertEqual(set(urban["set_ids"]), {"urban_office"})
        self.assertEqual(set(historical["set_ids"]), {"ancient_ruins"})
        self.assertEqual(len(set(new["architectures"])), 3)
        self.assertEqual(len(set(remake["architectures"])), 4)
        self.assertTrue(set(new["architectures"]).isdisjoint(urban["architectures"]))
        self.assertTrue(set(urban["architectures"]).isdisjoint(historical["architectures"]))
        self.assertTrue(set(new["architectures"]).isdisjoint(historical["architectures"]))
        self.assertEqual(
            len(set(new["architectures"]) | set(remake["architectures"]) | set(urban["architectures"]) | set(historical["architectures"])),
            6,
        )
        self.assertIn("soft_dialogue", urban["lighting_presets"])
        self.assertIn("warm_interior", urban["lighting_presets"])
        self.assertIn("daylight_natural", historical["lighting_presets"])
        self.assertIn("backlit_silhouette", historical["lighting_presets"])
        self.assertGreaterEqual(len(set(full["architectures"])), 4)

    def test_no_hardcoded_demo_shot_reuse(self) -> None:
        demo_ids = {shot["id"] for shot in DEMO_SHOTS}
        demo_types = [shot["type"] for shot in DEMO_SHOTS]
        demo_descriptions = {shot["description"] for shot in DEMO_SHOTS}
        demo_lines = {row[4] for row in DEMO_LINES}
        for suite_id, suite in self.suites.items():
            shots = [shot for scene in suite["scenes"] for shot in scene["shots"]]
            beats = [beat for scene in suite["scenes"] for beat in scene["beats"]]
            with self.subTest(suite=suite_id):
                self.assertFalse({shot["id"] for shot in shots} & demo_ids)
                self.assertFalse({beat["beat_id"] for beat in beats} & demo_ids)
                self.assertFalse({shot.get("description") for shot in shots} & demo_descriptions)
                self.assertNotEqual([shot.get("type") for shot in shots], demo_types)
                serialized = json.dumps(suite, ensure_ascii=False)
                for line in demo_lines:
                    self.assertNotIn(line, serialized)
                for shot in shots:
                    self.assertNotIn("locked_camera", shot)

    def test_character_continuity_across_scenes(self) -> None:
        for suite_id, suite in self.suites.items():
            with self.subTest(suite=suite_id):
                self.assertTrue(suite["continuity"]["valid"], suite["continuity"]["issues"])
                self.assertTrue(suite["continuity"]["axis_valid"])
                self.assertTrue(suite["continuity"]["continuing_characters"])
        mei = self.suites["scifi_new_60s"]["characters"]["mei"]
        self.assertEqual(mei["name"], "梅航")
        self.assertEqual(mei["height_m"], 1.70)
        self.assertEqual(mei["scenes"], [1, 2, 3])
        linlan = self.suites["full_episode_10m"]["characters"]["linlan"]
        self.assertEqual(linlan["name"], "林岚")
        self.assertGreaterEqual(len(linlan["scenes"]), 4)
        self.assertEqual(
            self.suites["scifi_remake_3m"]["characters"]["linlan"]["height_m"],
            self.suites["full_episode_10m"]["characters"]["linlan"]["height_m"],
        )

    def test_full_episode_splits_checkpoints_and_estimates_budget(self) -> None:
        full = self.suites["full_episode_10m"]
        self.assertEqual(len(full["scenes"]), 6)
        beats = [beat for scene in full["scenes"] for beat in scene["beats"]]
        speakers = {beat["speaker"] for beat in beats if beat.get("speaker")}
        self.assertGreaterEqual(len(speakers), 4)
        self.assertGreaterEqual(len(full["scenes"][2]["cast"]), 2)
        self.assertTrue(any(beat.get("prop_event") for beat in beats))
        self.assertTrue(any(beat.get("action") in {"walk", "run"} for beat in beats))
        self.assertTrue(any(beat.get("alert") for beat in beats))
        self.assertIn("red_alert", full["lighting_presets"])
        self.assertEqual(full["budget"]["checkpoint_granularity"], "scene")
        self.assertEqual(full["budget"]["paid_api_calls"], 0)
        self.assertLessEqual(full["budget"]["estimated_usd"], full["budget"]["max_usd_per_task"])
        self.assertTrue(full["budget"]["within_task_cap"])
        self.assertEqual(len(full["budget"]["scenes"]), 6)
        self.assertGreater(full["budget"]["frames"], 480 * 24)

        resumed = resume_render_plan(full, completed=[1, 2])
        self.assertEqual(resumed["pending_scenes"], [3, 4, 5, 6])
        self.assertEqual(len(resumed["manifests"]), 4)
        self.assertEqual(resumed["resume_from"], full["checkpoints"][2]["checkpoint_id"])
        self.assertEqual(resumed["budget"]["frames"], sum(scene["frames"] for scene in full["scenes"][2:]))
        self.assertTrue(all(manifest["production_profile"] == "cinematic" for manifest in resumed["manifests"]))


if __name__ == "__main__":
    unittest.main()
