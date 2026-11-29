"""P5 coverage for the M7.9 IR pipeline, the 30-second sample, and targeted QC retry."""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from renderer.cinematic_director import CinematicDirector  # noqa: E402
from renderer.m7.director_ir import (  # noqa: E402
    REPAIR_HANDLERS,
    STAGE_FILES,
    EpisodeIR,
    compile_script,
    load_episode,
    schema_errors,
    snap_focal_length,
)
from tools.m7.orchestrator import Orchestrator, narrative_ground_truth  # noqa: E402
from tools.m7.sample_30s import build_script, compile_sample  # noqa: E402
from tools.m7.vision_qc import ARTISTIC_RUBRIC, compare_silent_narrative  # noqa: E402

EXPECTED_SHOTS = {
    "shot_01": {"duration": 3.0, "shot_size": "establishing", "focal": 24, "preset": "cold_industrial"},
    "shot_02": {"duration": 3.0, "shot_size": "full", "focal": 35, "preset": "cold_industrial"},
    "shot_03": {"duration": 3.0, "shot_size": "medium", "focal": 50, "preset": "cold_industrial"},
    "shot_04": {"duration": 3.0, "shot_size": "insert", "focal": 85, "preset": "cold_industrial"},
    "shot_05": {"duration": 5.0, "shot_size": "medium", "focal": 45, "preset": "cold_industrial"},
    "shot_06": {"duration": 4.0, "shot_size": "insert", "focal": 75, "preset": "cold_industrial"},
    "shot_07": {"duration": 3.0, "shot_size": "wide", "focal": 35, "preset": "red_alert"},
    "shot_08": {"duration": 3.0, "shot_size": "close_up", "focal": 85, "preset": "red_alert"},
    "shot_09": {"duration": 3.0, "shot_size": "wide", "focal": 24, "preset": "red_alert"},
}


def _passing_scores() -> dict[str, float]:
    return {name: float(maximum) for name, maximum in ARTISTIC_RUBRIC.items()}


def _technical_pass() -> dict:
    return {
        "status": "PASS",
        "checks": [
            {"id": "grounding", "status": "PASS", "replan_hints": []},
            {"id": "asset_license_gate", "status": "PASS", "replan_hints": []},
        ],
    }


class IRPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.work = Path(cls._tmp.name)
        cls.episode = compile_sample(cls.work)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_all_seven_stages_persist_and_validate(self) -> None:
        ir_dir = self.work / "ir"
        for filename in STAGE_FILES.values():
            path = ir_dir / filename
            self.assertTrue(path.is_file(), filename)
            payload = json.loads(path.read_text(encoding="utf-8"))
            stage = next(name for name, stored in STAGE_FILES.items() if stored == filename)
            reloaded = load_episode(self.work)
            self.assertEqual(reloaded.validate(), [])
            if stage in {"storyboard", "render_plan"}:
                self.assertEqual(schema_errors(stage, payload), [])
            self.assertTrue(payload)
        self.assertTrue(schema_errors("story_beat", {}))
        for beat in self.episode.story_beats:
            self.assertEqual(schema_errors("story_beat", beat), [])
            self.assertEqual(beat["dialogue_lines"], [])
        for plan in self.episode.shot_plans:
            self.assertEqual(schema_errors("shot_plan", plan), [])
        self.assertEqual(self.episode.coordinate_problems(), [])

    def test_sample_is_nine_silent_shots_totaling_thirty_seconds(self) -> None:
        self.assertEqual(snap_focal_length(22), 24)
        shots = self.episode.shot_plans
        self.assertEqual([shot["shot_id"] for shot in shots], list(EXPECTED_SHOTS))
        self.assertEqual(sum(shot["duration"] for shot in shots), 30.0)
        self.assertEqual(sum(shot["duration"] for shot in self.episode.render_plan["shots"]), 30.0)
        self.assertEqual(self.episode.render_plan["fixed_fps"], 24)
        for shot in shots:
            expected = EXPECTED_SHOTS[shot["shot_id"]]
            self.assertEqual(shot["duration"], expected["duration"])
            self.assertEqual(shot["shot_size"], expected["shot_size"])
            self.assertEqual(shot["focal_length_mm"], expected["focal"])
            self.assertEqual(shot["lighting_profile"]["preset_id"], expected["preset"])
            self.assertTrue(shot["lighting_profile"]["inherit_scene_key"])
        self.assertIn("22", self.episode.panel("panel_01")["description"])
        self.assertIn("50", self.episode.panel("panel_06")["description"])
        self.assertIn("75", self.episode.panel("panel_06")["description"])
        stage = json.loads((self.work / "stage3d.json").read_text(encoding="utf-8"))
        scene_stage = json.loads((self.work / "ir" / "scenes" / "anomaly_bay" / "stage3d.json").read_text(encoding="utf-8"))
        self.assertEqual(stage["total_frames"], 30 * 24)
        self.assertEqual(len(stage["shots"]), 9)
        self.assertEqual(sum(shot["frames"] for shot in stage["shots"]), stage["total_frames"])
        self.assertEqual(scene_stage["scene_id"], "anomaly_bay")
        handoff_plans = [plan for plan in self.episode.performance_plans if plan["shot_id"] == "shot_05"]
        self.assertEqual(len(handoff_plans), 2)
        for plan in handoff_plans:
            self.assertEqual(len(plan["interaction_phases"]), 11)
            phase_ids = [phase["phase_id"] for phase in plan["interaction_phases"]]
            self.assertIn("mutual_contact", phase_ids)
            self.assertIn("ownership_transfer", phase_ids)
        handoff = stage["interactions"]["shot_05"]
        self.assertEqual(len(handoff["stages"]), 11)
        self.assertIn("mutual_contact", [item["stage"] for item in handoff["stages"]])
        install = stage["interactions"]["shot_06"]
        self.assertEqual(len(install["stages"]), 11)
        event_types = {event["type"] for event in stage["events"]}
        self.assertTrue({"red_alert", "emissive", "sparks", "alarm_sfx"} <= event_types)
        alert_frame = next(event["from"] for event in stage["events"] if event["type"] == "alarm_sfx")
        self.assertEqual(alert_frame, 21 * 24)
        lighting = self.episode.lighting_plans[0]
        self.assertTrue(lighting["key_direction_locked"]["locked"])
        for rig in lighting["per_shot_rigs"]:
            self.assertTrue(rig["use_locked_key"])
            self.assertNotIn("key_dir_override", rig)
            self.assertEqual(rig["preset_id"], EXPECTED_SHOTS[rig["shot_id"]]["preset"])

    def test_cameras_and_blocking_come_from_solvers(self) -> None:
        director = CinematicDirector(fps=24)
        layout = self.episode.primary_stage()["set"]
        allowed = self.episode.coordinate_problems()
        self.assertEqual(allowed, [])
        for stage_shot in self.episode.ordered_stage_shots():
            solved = director.plan_beat(copy.deepcopy(stage_shot["director_beat"]), start_frame=0, layout=layout)
            plan = self.episode.shot_plan(stage_shot["id"])
            camera = solved["cameras"][0]
            self.assertEqual(
                plan["camera_path"]["start"],
                [round(float(value), 3) for value in camera["pos"]],
            )
            self.assertEqual(
                plan["camera_path"]["look_at_start"],
                [round(float(value), 3) for value in camera["look_at"]],
            )
        forged = self.episode.clone()
        forged.shot_plan("shot_02")["blocking_plan"]["marks"][0]["position"] = [99.0, 0.0, 99.0]
        self.assertTrue(forged.coordinate_problems())

    def test_retry_one_shot_leaves_the_rest_of_the_episode(self) -> None:
        episode = self.episode.clone()
        beats = copy.deepcopy(episode.story_beats)
        other = copy.deepcopy(episode.shot_plan("shot_09"))
        episode.retry_stage("shot_plans", "shot_02")
        self.assertEqual(episode.story_beats, beats)
        self.assertEqual(episode.shot_plan("shot_09"), other)
        self.assertEqual(episode.validate(), [])

    def test_each_defect_tag_repairs_only_the_failed_shot(self) -> None:
        for tag, handler in REPAIR_HANDLERS.items():
            episode = self.episode.clone()
            before_plans = {shot["shot_id"]: json.dumps(shot, sort_keys=True) for shot in episode.shot_plans}
            before_rigs = {
                rig["shot_id"]: json.dumps(rig, sort_keys=True)
                for rig in episode.lighting_plans[0]["per_shot_rigs"]
            }
            before_beats = {beat["beat_id"]: json.dumps(beat, sort_keys=True) for beat in episode.story_beats}
            used = episode.repair(tag, "shot_05", attempt=1)
            self.assertEqual(used, handler)
            after_plans = {shot["shot_id"]: json.dumps(shot, sort_keys=True) for shot in episode.shot_plans}
            after_rigs = {
                rig["shot_id"]: json.dumps(rig, sort_keys=True)
                for rig in episode.lighting_plans[0]["per_shot_rigs"]
            }
            after_beats = {beat["beat_id"]: json.dumps(beat, sort_keys=True) for beat in episode.story_beats}
            self.assertNotEqual(after_plans["shot_05"], before_plans["shot_05"])
            for shot_id, payload in before_plans.items():
                if shot_id != "shot_05":
                    self.assertEqual(after_plans[shot_id], payload, tag)
            for shot_id, payload in before_rigs.items():
                if tag == "lighting_fail" and shot_id == "shot_05":
                    self.assertNotEqual(after_rigs[shot_id], payload)
                else:
                    self.assertEqual(after_rigs[shot_id], payload, tag)
            for beat_id, payload in before_beats.items():
                if tag == "narrative_fail" and beat_id == "beat_05":
                    self.assertNotEqual(after_beats[beat_id], payload)
                else:
                    self.assertEqual(after_beats[beat_id], payload, tag)
            self.assertEqual(episode.validate(), [], tag)


class OrchestratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.episode = IRPipelineTests.episode

    def test_artistic_and_technical_gates(self) -> None:
        passing = _passing_scores()
        orch = Orchestrator(
            technical_reports={"shot_03": _technical_pass()},
            artistic_scores={"shot_03": passing},
            narrative_observations={"shot_03": narrative_ground_truth(self.episode.beat("beat_03"))},
        )
        result = orch.evaluate_tiers(self.episode, "shot_03")
        self.assertTrue(result["passed"])
        self.assertEqual(orch.artistic_calls, 1)
        self.assertEqual(orch.narrative_calls, 1)

        low = dict(passing)
        low["character_design"] = 1
        blocked = Orchestrator(artistic_scores={"shot_03": low}, technical_reports={"shot_03": _technical_pass()})
        failed = blocked.evaluate_tiers(self.episode, "shot_03")
        self.assertFalse(failed["passed"])
        self.assertIn("character_ugly", failed["defect_tags"])
        self.assertEqual(blocked.narrative_calls, 0)

        dim_floor = dict(passing)
        dim_floor["lighting"] = ARTISTIC_RUBRIC["lighting"] * 0.59
        lighting = Orchestrator(artistic_scores={"shot_03": dim_floor}, technical_reports={"shot_03": _technical_pass()})
        lighting_result = lighting.evaluate_tiers(self.episode, "shot_03")
        self.assertIn("lighting_fail", lighting_result["defect_tags"])

        license_fail = {
            "status": "FAIL",
            "checks": [{
                "id": "asset_license_gate",
                "status": "FAIL",
                "replan_hints": ["replace_unlicensed_asset"],
            }],
        }
        hard = Orchestrator(technical_reports={"shot_02": license_fail}, artistic_scores={"shot_02": passing})
        hard_result = hard.evaluate_tiers(self.episode, "shot_02")
        self.assertTrue(hard_result["tiers"]["technical"]["hard_block"])
        self.assertTrue(hard_result["tiers"]["technical"]["license_failure"])
        self.assertIn("character_ugly", hard_result["defect_tags"])
        self.assertEqual(hard.artistic_calls, 0)
        self.assertEqual(hard_result["tiers"]["artistic"]["skipped"], "technical hard block")

        report = {
            "status": "FAIL",
            "checks": [
                {"id": "subject_framing", "status": "FAIL", "frames": [80], "replan_hints": ["widen_shot"]},
                {"id": "grounding", "status": "PASS", "frames": [], "replan_hints": []},
            ],
        }
        scoped = Orchestrator()
        self.assertTrue(scoped.technical_from_report(self.episode, "shot_01", report)["passed"])
        shot_02 = scoped.technical_from_report(self.episode, "shot_02", report)
        self.assertFalse(shot_02["passed"])
        self.assertIn("framing_fail", shot_02["defect_tags"])
        license_report = {
            "status": "FAIL",
            "checks": [{"id": "asset_license_gate", "status": "FAIL", "frames": [], "replan_hints": ["replace_unlicensed_asset"]}],
        }
        self.assertTrue(scoped.technical_from_report(self.episode, "shot_01", license_report)["license_failure"])
        self.assertTrue(scoped.technical_from_report(self.episode, "shot_09", license_report)["license_failure"])

    def test_silent_narrative_uses_the_story_beat(self) -> None:
        beat = self.episode.beat("beat_05")
        truth = narrative_ground_truth(beat)
        covered = compare_silent_narrative(truth, truth)
        self.assertTrue(covered["passed"])
        missed = compare_silent_narrative({"what_happened": "nothing"}, truth)
        self.assertFalse(missed["passed"])
        self.assertIn("narrative_fail", missed["defect_tags"])

    def test_targeted_retry_does_not_rerender_passing_shots(self) -> None:
        rendered: list[str] = []

        def evaluate(shot_id: str, attempt: int) -> dict:
            if shot_id == "shot_05" and attempt == 0:
                return {"passed": False, "defect_tags": ["framing_fail"]}
            return {"passed": True, "defect_tags": []}

        episode = self.episode.clone()
        before = {shot["shot_id"]: json.dumps(shot, sort_keys=True) for shot in episode.shot_plans}
        result = Orchestrator(max_retries=3).run(
            episode,
            evaluate=evaluate,
            render_shot=rendered.append,
        )
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(rendered, ["shot_05"])
        after = {shot["shot_id"]: json.dumps(shot, sort_keys=True) for shot in episode.shot_plans}
        for shot_id, payload in before.items():
            if shot_id != "shot_05":
                self.assertEqual(after[shot_id], payload)
        self.assertNotEqual(after["shot_05"], before["shot_05"])
        self.assertEqual(result["shots"]["shot_05"]["handlers"][0]["handler"], "repair_framing")

    def test_exhausted_retries_return_failed(self) -> None:
        def evaluate(shot_id: str, _attempt: int) -> dict:
            if shot_id == "shot_04":
                return {"passed": False, "defect_tags": ["lighting_fail"]}
            return {"passed": True, "defect_tags": []}

        episode = self.episode.clone()
        rendered: list[str] = []
        result = Orchestrator(max_retries=3).run(
            episode,
            evaluate=evaluate,
            render_shot=rendered.append,
        )
        self.assertEqual(result["status"], "FAILED")
        self.assertFalse(result["passed"])
        shot = result["shots"]["shot_04"]
        self.assertEqual(shot["status"], "FAILED")
        self.assertFalse(shot["passed"])
        self.assertTrue(shot["retries_exhausted"])
        self.assertEqual(shot["attempts"], 4)
        self.assertEqual(len(rendered), 3)
        self.assertTrue(all(item == "shot_04" for item in rendered))
        self.assertIsNotNone(result["failure_report"])
        self.assertNotEqual(result["failure_report"]["status"], "PASS")
        self.assertIn("PASS", shot["failure_report"]["message"])
        self.assertNotEqual(shot["failure_report"]["status"], "PASS")
        self.assertEqual(result["shots"]["shot_01"]["status"], "PASS")
        self.assertEqual(result["shots"]["shot_01"]["attempts"], 1)

    def test_budget_halt_does_not_pass(self) -> None:
        calls = {"count": 0}

        def evaluate(shot_id: str, _attempt: int) -> dict:
            calls["count"] += 1
            return {"passed": True, "defect_tags": []}

        result = Orchestrator(task_spent=100.0).run(self.episode, evaluate=evaluate)
        self.assertEqual(result["status"], "FAILED")
        self.assertFalse(result["passed"])
        self.assertEqual(result["failure_report"]["reason"], "budget")
        self.assertEqual(calls["count"], 0)
        paid = Orchestrator(paid_requested=True).run(self.episode, evaluate=evaluate)
        self.assertEqual(paid["status"], "FAILED")
        self.assertFalse(paid["passed"])

    def test_rendered_frames_are_sent_to_artistic_review(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frame = root / "frames" / "shot_03.jpg"
            frame.parent.mkdir(parents=True)
            frame.write_bytes(b"rendered-frame")
            seen: dict[str, list[Path]] = {}

            def fake_artistic(frames, **_kwargs):
                seen["frames"] = [Path(item) for item in frames]
                return {"status": "PASS", "passed": True, "defect_tags": []}

            truth = narrative_ground_truth(self.episode.beat("beat_03"))
            orch = Orchestrator(
                technical_reports={"shot_03": _technical_pass()},
                narrative_observations={"shot_03": truth},
            )
            with (
                patch("tools.m7.vision_qc.artistic_frame_review", side_effect=fake_artistic),
                patch("tools.m7.orchestrator.subprocess.run", side_effect=AssertionError("ffmpeg should stay unused")),
            ):
                result = orch.evaluate_tiers(
                    self.episode,
                    "shot_03",
                    video_path=root / "sample_30s.mp4",
                    review_dir=root / "review",
                )
            self.assertEqual([path.resolve() for path in seen["frames"]], [frame.resolve()])
            self.assertTrue(result["passed"])
            self.assertEqual(result["tiers"]["technical"]["status"], "PASS")
            self.assertFalse(result["tiers"]["technical"]["hard_block"])
            self.assertEqual(result["tiers"]["artistic"]["status"], "PASS")

    def test_shot_mp4_frames_are_extracted_with_imageio_ffmpeg(self) -> None:
        import imageio_ffmpeg

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "shot_03.mp4"
            video.write_bytes(b"shot-video")
            binary = imageio_ffmpeg.get_ffmpeg_exe()
            commands: list[list[str]] = []

            def fake_run(command, **_kwargs):
                commands.append([str(part) for part in command])
                destination = Path(command[-1])
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(b"extracted-frame")
                return subprocess.CompletedProcess(command, 0)

            seen: dict[str, list[Path]] = {}

            def fake_artistic(frames, **_kwargs):
                seen["frames"] = [Path(item) for item in frames]
                return {"status": "PASS", "passed": True, "defect_tags": []}

            truth = narrative_ground_truth(self.episode.beat("beat_03"))
            orch = Orchestrator(
                technical_reports={"shot_03": _technical_pass()},
                narrative_observations={"shot_03": truth},
            )
            with (
                patch("tools.m7.vision_qc.artistic_frame_review", side_effect=fake_artistic),
                patch("tools.m7.orchestrator.subprocess.run", side_effect=fake_run),
            ):
                result = orch.evaluate_tiers(
                    self.episode,
                    "shot_03",
                    video_path=video,
                    review_dir=root / "review",
                )
            self.assertTrue(commands)
            self.assertTrue(all(Path(command[0]) == Path(binary) for command in commands))
            self.assertTrue(all(str(video) in command for command in commands))
            self.assertTrue(seen["frames"])
            self.assertTrue(all(path.is_file() and path.suffix == ".jpg" for path in seen["frames"]))
            self.assertNotIn(video, seen["frames"])
            self.assertTrue(result["passed"])
            self.assertEqual(result["tiers"]["artistic"]["status"], "PASS")
            self.assertEqual(result["tiers"]["technical"]["status"], "PASS")

    def test_missing_vision_key_is_unavailable_not_a_technical_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            review = Path(tmp) / "review"
            frame = review / "shot_03.jpg"
            frame.parent.mkdir(parents=True)
            frame.write_bytes(b"rendered-frame")
            orch = Orchestrator(technical_reports={"shot_03": _technical_pass()})
            with patch("tools.m7.vision_qc.effective_api_keys", return_value=[]):
                report = orch.run(self.episode, shot_ids=["shot_03"], review_dir=review)
            self.assertEqual(report["status"], "UNAVAILABLE")
            self.assertFalse(report["passed"])
            self.assertNotEqual(report["status"], "PASS")
            self.assertNotEqual(report["status"], "FAILED")
            self.assertEqual(report["failure_report"]["status"], "UNAVAILABLE")
            self.assertFalse(report["failure_report"]["passed"])
            self.assertEqual(report["rendered_shots"], [])
            shot = report["shots"]["shot_03"]
            self.assertEqual(shot["status"], "UNAVAILABLE")
            self.assertFalse(shot["passed"])
            self.assertEqual(shot["attempts"], 1)
            self.assertFalse(shot["retries_exhausted"])
            tiers = shot["attempt_reports"][0]["tiers"]
            self.assertEqual(tiers["technical"]["status"], "PASS")
            self.assertTrue(tiers["technical"]["passed"])
            self.assertFalse(tiers["technical"]["hard_block"])
            self.assertEqual(tiers["artistic"]["status"], "UNAVAILABLE")
            self.assertFalse(tiers["artistic"]["passed"])
            self.assertNotIn("no frames", str(tiers["artistic"].get("error", "")).lower())
            self.assertEqual(tiers["narrative"].get("skipped"), "vision unavailable")

    def test_missing_frames_name_the_expected_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            review = root / "review"
            video = root / "shot_03.mp4"
            expected_frame = review / "shot_03.png"
            orch = Orchestrator(technical_reports={"shot_03": _technical_pass()})
            result = orch.evaluate_tiers(
                self.episode,
                "shot_03",
                video_path=video,
                review_dir=review,
            )
            error = result["tiers"]["artistic"]["error"]
            self.assertEqual(result["tiers"]["artistic"]["status"], "ERROR")
            self.assertIn("artistic QC has no frames", error)
            self.assertIn("expected", error)
            self.assertIn(str(expected_frame), error)
            self.assertIn(str(video), error)
            self.assertFalse(result["passed"])
            self.assertNotEqual(result["tiers"]["artistic"]["status"], "PASS")
            self.assertTrue(result["tiers"]["technical"]["passed"])
            self.assertEqual(result["tiers"]["technical"]["status"], "PASS")
            self.assertFalse(result["tiers"]["technical"]["hard_block"])
            self.assertEqual(result["tiers"]["narrative"].get("skipped"), "artistic gate")

    def test_newer_shot_video_is_sampled_instead_of_stale_stills(self) -> None:
        import imageio_ffmpeg

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stale = root / "frames" / "shot_03.jpg"
            stale.parent.mkdir(parents=True)
            stale.write_bytes(b"stale-still")
            video = root / "retries" / "shot_03" / "silent.mp4"
            video.parent.mkdir(parents=True)
            video.write_bytes(b"newer-shot")
            os.utime(stale, (1, 1))
            os.utime(video, (10_000, 10_000))
            binary = imageio_ffmpeg.get_ffmpeg_exe()
            commands: list[list[str]] = []

            def fake_run(command, **_kwargs):
                commands.append([str(part) for part in command])
                destination = Path(command[-1])
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(b"fresh-frame")
                return subprocess.CompletedProcess(command, 0)

            seen: dict[str, list[Path]] = {}

            def fake_artistic(frames, **_kwargs):
                seen["frames"] = [Path(item) for item in frames]
                return {"status": "PASS", "passed": True, "defect_tags": []}

            truth = narrative_ground_truth(self.episode.beat("beat_03"))
            orch = Orchestrator(
                technical_reports={"shot_03": _technical_pass()},
                narrative_observations={"shot_03": truth},
            )
            with (
                patch("tools.m7.vision_qc.artistic_frame_review", side_effect=fake_artistic),
                patch("tools.m7.orchestrator.subprocess.run", side_effect=fake_run),
            ):
                result = orch.evaluate_tiers(self.episode, "shot_03", review_dir=root / "review")
            self.assertTrue(commands)
            self.assertTrue(all(Path(command[0]) == Path(binary) for command in commands))
            self.assertTrue(all(str(video) in command for command in commands))
            self.assertTrue(seen["frames"])
            self.assertNotIn(stale.resolve(), [path.resolve() for path in seen["frames"]])
            self.assertTrue(result["passed"])


class SampleCliTests(unittest.TestCase):
    def test_compile_only_writes_valid_ir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            completed = subprocess.run(
                [sys.executable, str(ROOT / "tools" / "m7" / "sample_30s.py"), "--compile-only", "--work-dir", tmp],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            episode = load_episode(tmp)
            self.assertEqual(len(episode.shot_plans), 9)
            self.assertEqual(sum(shot["duration"] for shot in episode.shot_plans), 30.0)
            self.assertTrue((Path(tmp) / "stage3d.json").is_file())
            script = build_script()
            self.assertEqual(len(script["shots"]), 9)
            direct = compile_script(script, Path(tmp) / "direct")
            self.assertEqual(direct.render_plan["episode_id"], "sample_30s")


if __name__ == "__main__":
    unittest.main()
